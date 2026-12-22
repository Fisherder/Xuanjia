from __future__ import annotations

import base64
import datetime
import hashlib
import io
import pathlib

from flask import request, send_file
from flask_restx import Resource
from CTFd.models import db
from CTFd.utils.decorators import authed_only
from CTFd.utils.user import get_current_user

from ....grading.batch_importer import build_gradebook_score_map, fuse_and_grade_batch
from ....grading.gradebook_roundtrip import (
    DEFAULT_DUAL_TRACK_SLOTS,
    export_enhanced_xlsx,
    export_utf8_bom_csv,
    parse_gradebook,
    writeback_qdb_html,
)
from ....grading.models import (
    GradingBatchImports,
    GradingBatchItems,
    GradingGradebookTemplates,
    grading_id,
)
from ....models import DojoAdmins, Dojos
from ....product.preview_guard import is_preview_student_active
from ._namespace import teaching_namespace


def _require_batch_teacher(dojo_id: int | None = None):
    user = get_current_user()
    if user is None:
        return None, ({"success": False, "error": "Authentication required"}, 401)
    if is_preview_student_active() or str(request.args.get("preview") or "").lower() == "student":
        return None, ({"success": False, "error": "Forbidden in student preview mode"}, 403)
    if getattr(user, "type", None) == "admin":
        return user, None
    query = DojoAdmins.query.filter_by(user_id=user.id)
    if dojo_id is not None:
        query = query.filter_by(dojo_id=int(dojo_id))
    if query.first() is None:
        return None, ({"success": False, "error": "Teacher privileges required"}, 403)
    return user, None


def _resolve_dojo_id(raw_id, raw_ref, default_id: int = 3839952) -> int:
    for candidate in (raw_id, raw_ref):
        s = str(candidate or "").strip()
        if not s:
            continue
        if s.lstrip("-").isdigit():
            return int(s)
        dojo = Dojos.query.filter_by(id=s).first()
        if dojo is not None:
            return int(dojo.dojo_id)
    return default_id


@teaching_namespace.route("/grading/gradebooks/upload")
class TeachingGradingGradebookUpload(Resource):
    @authed_only
    def post(self):
        dojo_id = _resolve_dojo_id(
            request.form.get("dojoId") or request.args.get("dojoId"),
            request.form.get("dojoRef") or request.args.get("dojoRef"),
        )
        user, err = _require_batch_teacher(dojo_id)
        if err:
            return err
        uploaded = request.files.get("file")
        if uploaded is None:
            return {"success": False, "error": "file is required"}, 400
        raw = uploaded.read()
        filename = uploaded.filename or "qdb.xls"
        parsed = parse_gradebook(raw, filename)
        public_students = [
            {"seq": s["seq"], "studentId": s["studentId"], "name": s["name"]}
            for s in parsed.get("students", [])
        ]
        tpl = GradingGradebookTemplates(
            id=grading_id("gbk"),
            dojo_id=dojo_id,
            filename=filename[:256],
            file_format=parsed["format"],
            raw_sha256=hashlib.sha256(raw).hexdigest(),
            raw_content_b64=base64.b64encode(raw).decode("ascii"),
            parsed_meta_json={
                "courseMeta": parsed.get("courseMeta") or {},
                "pageHeaderRows": parsed.get("pageHeaderRows") or [],
                "studentCount": parsed.get("studentCount", 0),
                "availableScoreSlots": parsed.get("availableScoreSlots") or [dict(s) for s in DEFAULT_DUAL_TRACK_SLOTS],
            },
            roster_json=public_students,
            column_mapping_json={"slots": [dict(s) for s in DEFAULT_DUAL_TRACK_SLOTS], "weights": {"base": 0.6, "thinking": 0.4}},
            created_by=user.id,
        )
        db.session.add(tpl)
        db.session.commit()
        return {
            "success": True,
            "gradebookId": tpl.id,
            "filename": tpl.filename,
            "format": tpl.file_format,
            "courseMeta": parsed.get("courseMeta") or {},
            "pageHeaderRows": parsed.get("pageHeaderRows") or [],
            "studentCount": len(public_students),
            "availableScoreSlots": parsed.get("availableScoreSlots"),
            "columnMapping": tpl.column_mapping_json,
        }


@teaching_namespace.route("/grading/gradebooks/<string:gradebook_id>/mapping")
class TeachingGradingGradebookMapping(Resource):
    @authed_only
    def patch(self, gradebook_id):
        tpl = GradingGradebookTemplates.query.filter_by(id=gradebook_id).first()
        _user, err = _require_batch_teacher(tpl.dojo_id if tpl else None)
        if err:
            return err
        if tpl is None:
            return {"success": False, "error": "Gradebook template not found"}, 404
        body = request.get_json(silent=True) or {}
        current = dict(tpl.column_mapping_json or {})
        if isinstance(body.get("slots"), list):
            current["slots"] = body["slots"]
        elif isinstance(body.get("mappings"), list):
            current["slots"] = body["mappings"]
        if isinstance(body.get("weights"), dict):
            current["weights"] = body["weights"]
        tpl.column_mapping_json = current
        tpl.updated_at = datetime.datetime.utcnow()
        db.session.commit()
        return {"success": True, "gradebookId": tpl.id, "columnMapping": tpl.column_mapping_json}


@teaching_namespace.route("/grading/gradebooks")
class TeachingGradingGradebookList(Resource):
    @authed_only
    def get(self):
        dojo_id = _resolve_dojo_id(request.args.get("dojoId"), request.args.get("dojoRef") or request.args.get("dojo"))
        _user, err = _require_batch_teacher(dojo_id)
        if err:
            return err
        tpl = GradingGradebookTemplates.query.filter_by(dojo_id=dojo_id).order_by(GradingGradebookTemplates.created_at.desc()).first()
        if tpl is None:
            return {"success": True, "gradebook": None}
        meta = tpl.parsed_meta_json or {}
        return {
            "success": True,
            "gradebook": {
                "gradebookId": tpl.id, "filename": tpl.filename, "format": tpl.file_format,
                "courseMeta": meta.get("courseMeta") or {}, "pageHeaderRows": meta.get("pageHeaderRows") or [],
                "studentCount": meta.get("studentCount", len(tpl.roster_json or [])),
                "availableScoreSlots": meta.get("availableScoreSlots") or [dict(s) for s in DEFAULT_DUAL_TRACK_SLOTS],
                "columnMapping": tpl.column_mapping_json,
            },
        }


@teaching_namespace.route("/grading/batches")
class TeachingGradingBatchList(Resource):
    @authed_only
    def get(self):
        dojo_id = _resolve_dojo_id(request.args.get("dojoId"), request.args.get("dojoRef") or request.args.get("dojo"))
        _user, err = _require_batch_teacher(dojo_id)
        if err:
            return err
        akey = str(request.args.get("assignmentKey") or "").strip().lower()
        q = GradingBatchImports.query.filter_by(dojo_id=dojo_id)
        if akey:
            q = q.filter_by(assignment_key=akey)
        rows = q.order_by(GradingBatchImports.created_at.desc()).limit(20).all()
        return {"success": True, "batches": [{"batchId": b.id, "assignmentKey": b.assignment_key, "challengeId": b.challenge_id, "filename": b.archive_filename, "status": b.status, "stats": b.stats_json} for b in rows]}


@teaching_namespace.route("/grading/batches/import")
class TeachingGradingBatchImport(Resource):
    @authed_only
    def post(self):
        body = request.get_json(silent=True) or {}
        dojo_id = _resolve_dojo_id(request.form.get("dojoId") or body.get("dojoId"), request.form.get("dojoRef") or body.get("dojoRef"))
        user, err = _require_batch_teacher(dojo_id)
        if err:
            return err
        uploaded = request.files.get("file")
        archive_path_raw = str(request.form.get("archivePath") or body.get("archivePath") or "").strip()
        if uploaded is not None:
            raw_zip, archive_name = uploaded.read(), (uploaded.filename or "batch.zip")
        elif archive_path_raw:
            p = pathlib.Path(archive_path_raw).resolve()
            if not str(p).startswith("/var/uploads/") or not p.is_file():
                return {"success": False, "error": "Invalid archivePath"}, 400
            raw_zip, archive_name = p.read_bytes(), p.name
        else:
            return {"success": False, "error": "Archive zip file is required"}, 400
        assignment_key = str(request.form.get("assignmentKey") or body.get("assignmentKey") or "lab1").strip().lower()
        cid_raw = request.form.get("challengeId") or body.get("challengeId")
        challenge_id = int(cid_raw) if cid_raw and str(cid_raw).isdigit() else None
        gradebook_id = str(request.form.get("gradebookId") or body.get("gradebookId") or "").strip() or None
        gb_bytes = None
        gb_filename = "qdb.xls"
        if gradebook_id:
            tpl = GradingGradebookTemplates.query.filter_by(id=gradebook_id).first()
            if tpl and tpl.raw_content_b64:
                gb_bytes = base64.b64decode(tpl.raw_content_b64)
                gb_filename = tpl.filename

        result = fuse_and_grade_batch(
            assignment_key=assignment_key,
            archive_source=raw_zip,
            dojo_id=dojo_id,
            challenge_id=challenge_id,
            gradebook_bytes=gb_bytes,
            gradebook_filename=gb_filename,
            db_session=db.session,
        )
        batch = GradingBatchImports(
            id=grading_id("gbatch"),
            dojo_id=dojo_id,
            assignment_key=assignment_key,
            challenge_id=result["challengeId"],
            archive_filename=(archive_name or f"{assignment_key}.zip")[:256],
            archive_sha256=result["archiveSha256"],
            archive_size_bytes=result["archiveSizeBytes"],
            gradebook_id=gradebook_id,
            status="COMPLETED",
            stats_json=result["stats"],
            created_by=user.id,
        )
        db.session.add(batch)
        db.session.flush()
        for it in result["items"]:
            db.session.add(GradingBatchItems(
                batch_id=batch.id,
                student_id_str=it["studentId"],
                student_name=it["studentName"],
                matched_user_id=it["matchedUserId"],
                identity_match_confidence=it["identityMatchConfidence"],
                roster_status=it["rosterStatus"],
                preflight_flag=it["preflightFlag"],
                extracted_manifest_json=it["extractedManifest"],
                platform_evidence_json=it["platformEvidence"],
                base_score=it["baseScore"],
                base_status=it["baseStatus"],
                thinking_score=it["thinkingScore"],
                thinking_status=it["thinkingStatus"],
                weighted_total=it["weightedTotal"],
                ai_summary=it["aiSummary"],
            ))
        db.session.commit()
        return {
            "success": True,
            "batchId": batch.id,
            "status": batch.status,
            "assignmentKey": assignment_key,
            "challengeId": batch.challenge_id,
            "stats": result["stats"],
            "orphanCount": len(result["orphans"]),
        }


@teaching_namespace.route("/grading/batches/<string:batch_id>")
class TeachingGradingBatchDetail(Resource):
    @authed_only
    def get(self, batch_id):
        batch = GradingBatchImports.query.filter_by(id=batch_id).first()
        _user, err = _require_batch_teacher(batch.dojo_id if batch else None)
        if err:
            return err
        if batch is None:
            return {"success": False, "error": "Batch not found"}, 404
        items = GradingBatchItems.query.filter_by(batch_id=batch.id).order_by(GradingBatchItems.student_id_str.asc()).all()
        serialized = [
            {
                "id": it.id,
                "studentId": it.student_id_str,
                "studentName": it.student_name,
                "matchedUserId": it.matched_user_id,
                "identityMatchConfidence": it.identity_match_confidence,
                "rosterStatus": it.roster_status,
                "preflightFlag": it.preflight_flag,
                "baseScore": it.base_score,
                "baseStatus": it.base_status,
                "thinkingScore": it.thinking_score,
                "thinkingStatus": it.thinking_status,
                "weightedTotal": it.weighted_total,
                "aiSummary": it.ai_summary,
                "reconcileNote": it.reconcile_note,
                "platformEvidence": it.platform_evidence_json,
                "extractedManifest": it.extracted_manifest_json,
            }
            for it in items
        ]
        return {
            "success": True,
            "batchId": batch.id,
            "assignmentKey": batch.assignment_key,
            "challengeId": batch.challenge_id,
            "status": batch.status,
            "stats": batch.stats_json,
            "items": serialized,
            "orphans": [x for x in serialized if x["rosterStatus"] == "ROSTER_UNMATCHED_ORPHAN"],
        }


@teaching_namespace.route("/grading/batches/<string:batch_id>/reconcile")
class TeachingGradingBatchReconcile(Resource):
    @authed_only
    def post(self, batch_id):
        batch = GradingBatchImports.query.filter_by(id=batch_id).first()
        _user, err = _require_batch_teacher(batch.dojo_id if batch else None)
        if err:
            return err
        if batch is None:
            return {"success": False, "error": "Batch not found"}, 404
        body = request.get_json(silent=True) or {}
        decisions = body.get("decisions") if isinstance(body.get("decisions"), list) else [body]
        updated = 0
        for dec in decisions:
            sid = str(dec.get("studentId") or "").strip()
            item_id = dec.get("itemId")
            row = (
                GradingBatchItems.query.filter_by(batch_id=batch.id, id=int(item_id)).first()
                if item_id is not None
                else GradingBatchItems.query.filter_by(batch_id=batch.id, student_id_str=sid).first()
            )
            if row is None:
                continue
            if "baseScore" in dec and dec["baseScore"] is not None:
                row.base_score = max(0.0, min(100.0, float(dec["baseScore"])))
                row.base_status = "TEACHER_OVERRIDDEN"
            if "thinkingScore" in dec and dec["thinkingScore"] is not None:
                row.thinking_score = max(0.0, min(100.0, float(dec["thinkingScore"])))
                row.thinking_status = "TEACHER_OVERRIDDEN"
            if dec.get("resolution") == "APPROVE_EXEMPT":
                row.preflight_flag = "EXEMPT_APPROVED"
                row.base_status = "EXEMPT_ALTERNATIVE_PROJECT"
                if row.base_score == 0:
                    row.base_score = 85.0
            elif dec.get("resolution") == "KEEP_ZERO":
                row.preflight_flag = "CONFIRMED_ZERO"
                row.base_score = 0.0
            elif dec.get("resolution") == "BIND_ROSTER":
                row.roster_status = "MATCHED_MANUAL"
            if dec.get("rosterStatus"):
                row.roster_status = str(dec["rosterStatus"])
            if dec.get("preflightFlag"):
                row.preflight_flag = str(dec["preflightFlag"])
            if dec.get("note") is not None:
                row.reconcile_note = str(dec["note"])[:1000]
            row.weighted_total = round(0.6 * float(row.base_score or 0.0) + 0.4 * float(row.thinking_score or 0.0), 2)
            row.updated_at = datetime.datetime.utcnow()
            updated += 1
        db.session.commit()
        return {"success": True, "batchId": batch.id, "updatedCount": updated}


@teaching_namespace.route("/grading/gradebooks/<string:gradebook_id>/export")
class TeachingGradingGradebookExport(Resource):
    @authed_only
    def get(self, gradebook_id):
        if gradebook_id == "latest":
            dojo_id = _resolve_dojo_id(request.args.get("dojoId"), request.args.get("dojoRef") or request.args.get("dojo"))
            tpl = GradingGradebookTemplates.query.filter_by(dojo_id=dojo_id).order_by(GradingGradebookTemplates.created_at.desc()).first()
        else:
            tpl = GradingGradebookTemplates.query.filter_by(id=gradebook_id).first()
        _user, err = _require_batch_teacher(tpl.dojo_id if tpl else None)
        if err:
            return err
        if tpl is None:
            return {"success": False, "error": "Gradebook template not found"}, 404

        fmt = str(request.args.get("format") or "xls").strip().lower()
        include_comments = str(request.args.get("include_comments") or "0") in {"1", "true", "yes"}
        fill_summary = str(request.args.get("fill_summary") or "0") in {"1", "true", "yes"}
        raw = base64.b64decode(tpl.raw_content_b64) if tpl.raw_content_b64 else b""
        slots = (tpl.column_mapping_json or {}).get("slots") or [dict(s) for s in DEFAULT_DUAL_TRACK_SLOTS]

        batches = GradingBatchImports.query.filter_by(dojo_id=tpl.dojo_id).order_by(GradingBatchImports.created_at.asc()).all()
        by_assign: dict[str, list[dict]] = {}
        orphans: list[dict] = []
        for batch in batches:
            items = GradingBatchItems.query.filter_by(batch_id=batch.id).all()
            entry_list = []
            for it in items:
                rec = {
                    "studentId": it.student_id_str,
                    "studentName": it.student_name,
                    "rosterStatus": it.roster_status,
                    "preflightFlag": it.preflight_flag,
                    "baseScore": it.base_score,
                    "baseStatus": it.base_status,
                    "thinkingScore": it.thinking_score,
                    "thinkingStatus": it.thinking_status,
                    "platformVerified": bool((it.platform_evidence_json or {}).get("platformSolved")),
                    "aiSummary": it.ai_summary,
                }
                entry_list.append(rec)
                if it.roster_status == "ROSTER_UNMATCHED_ORPHAN":
                    orphans.append(rec)
            by_assign[batch.assignment_key] = entry_list

        score_map, details_map = build_gradebook_score_map(by_assign)
        parsed = parse_gradebook(raw, tpl.filename)
        if fmt == "xls" and parsed["format"] == "excel_html":
            out = writeback_qdb_html(raw, score_map, column_mapping=slots, fill_summary=fill_summary)
            return send_file(io.BytesIO(out), mimetype="application/vnd.ms-excel", as_attachment=True, download_name="qdb-graded.xls")
        if fmt == "xlsx":
            out = export_enhanced_xlsx(parsed, score_map, column_mapping=slots, details=details_map, orphans=orphans)
            return send_file(io.BytesIO(out), mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", as_attachment=True, download_name="qdb-graded-enhanced.xlsx")
        out = export_utf8_bom_csv(parsed, score_map, column_mapping=slots, include_comments=include_comments, details=details_map)
        return send_file(io.BytesIO(out), mimetype="text/csv; charset=utf-8", as_attachment=True, download_name="qdb-graded.csv")
