from __future__ import annotations

import datetime
import json
from typing import Any

from sqlalchemy import inspect as sa_inspect, text

from .gradebook_roundtrip import DEFAULT_DUAL_TRACK_SLOTS


LEGACY_ASSIGNMENT_TITLES = {
    "lab1": "第 1 次实验", "lab2": "第 2 次实验", "lab3": "第 3 次实验",
    "lab4": "第 4 次实验", "lab5": "第 5 次实验", "lab6": "第 6 次实验", "lab7": "第 7 次实验",
    "hw1": "第 1 次平时作业", "hw2": "第 2 次平时作业", "hw3": "第 3 次平时作业",
}
LEGACY_ATTENTION_MESSAGES = {
    "PLATFORM_CLAIM_MISMATCH": ("PLATFORM_MISMATCH", "报告提及已完成实验，但平台暂无本题通关记录，请复核"),
    "CLAIMED_PASS_NO_SOLVE": ("PLATFORM_MISMATCH", "报告提及已完成实验，但平台暂无本题通关记录，请复核"),
    "ASSIGNMENT_MISMATCH": ("WRONG_ARCHIVE", "提交内容与本次作业主题不一致，请复核"),
    "RAW_TEMPLATE_ONLY": ("RAW_TEMPLATE", "提交文件疑似为空白模板，请复核"),
    "LOW_TEXT_SCAN_PDF": ("LOW_TEXT_SCAN", "提交文档以扫描图片为主，正文文字较少，请复核"),
    "EXEMPT_ALTERNATIVE_PROJECT": ("EXEMPT", "学生提交了替代项目说明，请复核"),
    "EXEMPT_APPROVED": ("EXEMPT", "已按替代项目核定"),
}


def _utcnow() -> datetime.datetime:
    return datetime.datetime.now(datetime.UTC).replace(tzinfo=None)


def _iso_utc(value) -> str | None:
    if value is None:
        return None
    return (value.isoformat() if value.isoformat().endswith("Z") else value.isoformat() + "Z") if hasattr(value, "isoformat") else str(value)


def _as_json(value, default):
    if isinstance(value, (dict, list)):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
            return parsed if isinstance(parsed, type(default)) else default
        except ValueError:
            return default
    return default


def _normalize_status(raw_status: str | None, score: float | None) -> str:
    upper = str(raw_status or "").strip().upper()
    if upper in {"MISSING", "ABSENT"}:
        return "MISSING"
    if upper in {"CONFIRMED", "TEACHER_OVERRIDDEN", "FINAL", "APPROVED"}:
        return "CONFIRMED"
    return "DRAFT" if upper == "DRAFT" else ("MISSING" if score is None else "DRAFT")


def _roster_status(source: str | None) -> str:
    upper = str(source or "").strip().upper()
    return "ARCHIVE_ORPHAN" if upper == "ARCHIVE_ORPHAN" else ("PLATFORM_MEMBER" if upper == "PLATFORM_MEMBER" else "IN_ROSTER")


def _serialize_column(col) -> dict[str, Any]:
    return {
        "id": col.id, "groupKey": col.group_key or col.column_key, "groupTitle": col.group_title or col.title,
        "columnKey": col.column_key, "title": col.title,
        "minScore": float(col.min_score if col.min_score is not None else 0.0),
        "maxScore": float(col.max_score if col.max_score is not None else 100.0),
        "weight": float(col.weight if col.weight is not None else 1.0),
        "linkedChallengeId": int(col.linked_challenge_id) if col.linked_challenge_id is not None else None,
        "qdbColIndex": int(col.qdb_col_index) if col.qdb_col_index is not None else None,
        "sortOrder": int(col.sort_order or 0), "publishedToStudents": bool(col.published_to_students),
        "publishedAt": _iso_utc(col.published_at), "sourceArtifactId": col.source_artifact_id,
    }


def _group_columns(serialized: list[dict[str, Any]]) -> list[dict[str, Any]]:
    groups, by_key = [], {}
    for col in serialized:
        gkey = col["groupKey"] or col["columnKey"]
        grp = by_key.get(gkey)
        if grp is None:
            grp = {"groupKey": gkey, "groupTitle": col["groupTitle"] or col["title"], "publishedToStudents": False, "partiallyPublished": False, "columnIds": [], "columns": []}
            by_key[gkey] = grp
            groups.append(grp)
        grp["columnIds"].append(col["id"])
        grp["columns"].append(col)
    for grp in groups:
        pub_n = sum(1 for c in grp["columns"] if c["publishedToStudents"])
        grp["publishedToStudents"], grp["partiallyPublished"] = (bool(grp["columns"]) and pub_n == len(grp["columns"])), (0 < pub_n < len(grp["columns"]))
    return groups


def _fetch_course_solve_counts(session, dojo_id: int, tables: set[str]) -> tuple[int, dict[int, int]]:
    if "dojo_challenges" not in tables:
        return 0, {}
    cids = [int(r[0]) for r in session.execute(text("SELECT DISTINCT challenge_id FROM dojo_challenges WHERE dojo_id = :d"), {"d": int(dojo_id)}).fetchall() if r[0] is not None]
    if not cids or "submissions" not in tables:
        return len(cids), {}
    ph = ", ".join(f":c{i}" for i in range(len(cids)))
    rows = session.execute(text(f"SELECT user_id, COUNT(DISTINCT challenge_id) FROM submissions WHERE type = 'correct' AND challenge_id IN ({ph}) GROUP BY user_id"), {f"c{i}": cid for i, cid in enumerate(cids)}).fetchall()
    return len(cids), {int(uid): int(cnt or 0) for uid, cnt in rows if uid is not None}


def fetch_course_gradebook(session, dojo_id: int) -> dict[str, Any]:
    from .models import CourseGradeColumns, CourseGradeEntries, CourseRosterStudents, GradingGradebookTemplates, fetch_platform_student_roster

    tables = set(sa_inspect(session.connection()).get_table_names())
    plat_roster = fetch_platform_student_roster(session, dojo_id) if {"dojo_users", "users"} <= tables else {}
    plat_by_uid = {int(v["userId"]): v for v in plat_roster.values()}
    total_ch, solved_by_uid = _fetch_course_solve_counts(session, dojo_id, tables)
    cols = [_serialize_column(c) for c in session.query(CourseGradeColumns).filter(CourseGradeColumns.dojo_id == int(dojo_id)).order_by(CourseGradeColumns.sort_order.asc(), CourseGradeColumns.id.asc()).all()]
    groups = _group_columns(cols)
    roster_rows = session.query(CourseRosterStudents).filter(CourseRosterStudents.dojo_id == int(dojo_id)).order_by(CourseRosterStudents.seq_no.asc(), CourseRosterStudents.student_number.asc()).all()
    entry_rows = session.query(CourseGradeEntries).filter(CourseGradeEntries.dojo_id == int(dojo_id)).all()

    entries_by_sid, name_by_sid, uid_by_sid = {}, {}, {}
    for ent in entry_rows:
        sid = str(ent.student_number)
        entries_by_sid.setdefault(sid, {})[ent.column_id] = ent
        if ent.student_name:
            name_by_sid.setdefault(sid, ent.student_name)
        if ent.user_id is not None:
            uid_by_sid.setdefault(sid, int(ent.user_id))

    merged, seen = [], set()
    for r in roster_rows:
        sid = str(r.student_number)
        seen.add(sid)
        plat = plat_roster.get(sid) or (plat_by_uid.get(int(r.matched_user_id)) if r.matched_user_id else None)
        uid = int(r.matched_user_id) if r.matched_user_id is not None else (int(plat["userId"]) if plat else uid_by_sid.get(sid))
        merged.append({"seqNo": r.seq_no, "studentNumber": sid, "studentName": r.student_name or name_by_sid.get(sid) or (plat["username"] if plat else ""), "userId": uid, "username": plat["username"] if plat else None, "rosterSource": r.roster_source or "GRADEBOOK_IMPORT"})
    for sid, plat in sorted(plat_roster.items()):
        if sid not in seen:
            seen.add(sid)
            merged.append({"seqNo": None, "studentNumber": sid, "studentName": name_by_sid.get(sid) or plat["username"], "userId": int(plat["userId"]), "username": plat["username"], "rosterSource": "PLATFORM_MEMBER"})
    for sid in sorted(entries_by_sid):
        if sid not in seen:
            seen.add(sid)
            plat = plat_roster.get(sid)
            merged.append({"seqNo": None, "studentNumber": sid, "studentName": name_by_sid.get(sid) or (plat["username"] if plat else ""), "userId": uid_by_sid.get(sid) or (int(plat["userId"]) if plat else None), "username": plat["username"] if plat else None, "rosterSource": "ARCHIVE_ORPHAN"})

    students, solved_samples, miss_stu, att_stu, unconf_stu = [], [], 0, 0, 0
    for idx, stu in enumerate(merged, 1):
        sid, uid = stu["studentNumber"], stu["userId"]
        scnt = solved_by_uid.get(uid, 0) if uid is not None else 0
        if uid is not None:
            solved_samples.append(scnt)
        progress = {"solved": scnt, "total": total_ch, "ratio": round(scnt / total_ch, 4) if (uid is not None and total_ch > 0) else 0.0, "linked": uid is not None, "label": f"{scnt} / {total_ch} 题解出" if uid is not None else "未关联账号"}
        raw_ents, scores, ents_out, nums, miss_n, unconf_n, att_n = entries_by_sid.get(sid, {}), {}, {}, [], 0, 0, 0
        for col in cols:
            cid, ent = col["id"], raw_ents.get(col["id"])
            if ent is None:
                scores[cid], miss_n = None, miss_n + 1
                continue
            val = float(ent.score) if ent.score is not None else None
            st = _normalize_status(ent.status, val)
            scores[cid] = val
            if val is not None and st != "MISSING":
                nums.append(val)
            miss_n += int(st == "MISSING" or val is None)
            unconf_n += int(st == "DRAFT")
            att_n += int(bool(ent.attention_flag or ent.attention_note))
            ents_out[cid] = {"id": ent.id, "columnId": cid, "columnKey": col["columnKey"], "score": val, "status": st, "attentionFlag": ent.attention_flag or "", "attentionNote": ent.attention_note or "", "comment": ent.comment or "", "submissionFiles": _as_json(ent.submission_files_json, []), "platformSnapshot": _as_json(ent.platform_snapshot_json, {}), "updatedAt": _iso_utc(ent.updated_at), "updatedBy": ent.updated_by}
        rstatus = _roster_status(stu["rosterSource"])
        is_orphan = rstatus == "ARCHIVE_ORPHAN"
        att_n += int(is_orphan)
        has_miss, has_unconf, has_att = (miss_n > 0 and bool(cols)), (unconf_n > 0), (att_n > 0)
        miss_stu, att_stu, unconf_stu = miss_stu + int(has_miss), att_stu + int(has_att), unconf_stu + int(has_unconf)
        students.append({"seqNo": stu["seqNo"] if stu["seqNo"] is not None else idx, "studentNumber": sid, "studentName": stu["studentName"], "userId": uid, "username": stu["username"], "rosterSource": stu["rosterSource"], "rosterStatus": rstatus, "isOrphan": is_orphan, "platformProgress": progress, "scores": scores, "entries": ents_out, "averageScore": round(sum(nums) / len(nums), 1) if nums else None, "missingCount": miss_n, "unconfirmedCount": unconf_n, "attentionCount": att_n, "hasMissing": has_miss, "hasUnconfirmed": has_unconf, "hasAttention": has_att})

    tpl_meta = None
    if "grading_gradebook_templates" in tables:
        tpl = session.query(GradingGradebookTemplates).filter(GradingGradebookTemplates.dojo_id == int(dojo_id)).order_by(GradingGradebookTemplates.created_at.desc()).first()
        if tpl is not None:
            meta = _as_json(tpl.parsed_meta_json, {})
            tpl_meta = {"gradebookId": tpl.id, "filename": tpl.filename, "format": tpl.file_format, "studentCount": int(meta.get("studentCount") or len(_as_json(tpl.roster_json, []))), "hasOriginalXls": bool(tpl.file_format == "excel_html" and tpl.raw_content_b64), "courseMeta": meta.get("courseMeta") or {}}

    return {
        "dojoId": int(dojo_id), "columns": cols, "columnGroups": groups, "students": students, "gradebookTemplate": tpl_meta,
        "stats": {"studentCount": len(students), "inRosterCount": sum(1 for s in students if not s["isOrphan"]), "orphanCount": sum(1 for s in students if s["isOrphan"]), "columnCount": len(cols), "groupCount": len(groups), "publishedColumnCount": sum(1 for c in cols if c["publishedToStudents"]), "missingStudentCount": miss_stu, "attentionStudentCount": att_stu, "unconfirmedStudentCount": unconf_stu, "avgPlatformSolved": round(sum(solved_samples) / len(solved_samples), 2) if solved_samples else 0.0, "totalChallenges": total_ch},
    }


def commit_grade_sheet_to_ledger(session, *, dojo_id: int, sheet_data: dict[str, Any], artifact_id: str | None = None, revision_id: str | None = None, updated_by: int | None = None) -> dict[str, Any]:
    from .models import CourseGradeColumns, CourseGradeEntries, CourseRosterStudents, fetch_platform_student_roster, grading_id

    now = _utcnow()
    tables = set(sa_inspect(session.connection()).get_table_names())
    plat_roster = fetch_platform_student_roster(session, dojo_id) if {"dojo_users", "users"} <= tables else {}
    existing_cols = {c.column_key: c for c in session.query(CourseGradeColumns).filter(CourseGradeColumns.dojo_id == int(dojo_id)).all()}
    max_sort = max((int(c.sort_order or 0) for c in existing_cols.values()), default=-1)
    col_map: dict[str, Any] = {}

    for idx, spec in enumerate(sheet_data.get("columns") or []):
        if not isinstance(spec, dict):
            continue
        ckey = str(spec.get("key") or spec.get("columnKey") or f"col_{idx + 1}").strip()[:128]
        if not ckey:
            continue
        gkey, title = str(spec.get("groupKey") or ckey.split(":", 1)[0]).strip()[:64], str(spec.get("title") or ckey).strip()[:160]
        gtitle = str(spec.get("groupTitle") or title).strip()[:160]
        min_s, max_s, weight = float(spec.get("minScore") if spec.get("minScore") is not None else 0.0), float(spec.get("maxScore") if spec.get("maxScore") is not None else 100.0), float(spec.get("weight") if spec.get("weight") is not None else 1.0)
        lcid = int(spec["linkedChallengeId"]) if spec.get("linkedChallengeId") is not None else None
        qidx = int(spec["qdbColIndex"]) if spec.get("qdbColIndex") is not None else None
        col = existing_cols.get(ckey)
        if col is None:
            max_sort += 1
            col = CourseGradeColumns(id=grading_id("gcol"), dojo_id=int(dojo_id), group_key=gkey, group_title=gtitle, column_key=ckey, title=title, min_score=min_s, max_score=max_s, weight=weight, linked_challenge_id=lcid, qdb_col_index=qidx, sort_order=int(spec["sortOrder"]) if spec.get("sortOrder") is not None else max_sort, published_to_students=False, published_at=None, source_artifact_id=artifact_id, created_at=now, updated_at=now)
            session.add(col)
            existing_cols[ckey] = col
        else:
            col.group_key, col.group_title, col.title, col.min_score, col.max_score, col.weight, col.updated_at = gkey, gtitle, title, min_s, max_s, weight, now
            col.linked_challenge_id = lcid if lcid is not None else col.linked_challenge_id
            col.qdb_col_index = qidx if qidx is not None else col.qdb_col_index
            col.source_artifact_id = artifact_id or col.source_artifact_id
        col_map[ckey] = col

    session.flush()
    existing_roster = {r.student_number: r for r in session.query(CourseRosterStudents).filter(CourseRosterStudents.dojo_id == int(dojo_id)).all()}
    col_ids = [c.id for c in col_map.values()]
    existing_ents = {(e.column_id, e.student_number): e for e in (session.query(CourseGradeEntries).filter(CourseGradeEntries.dojo_id == int(dojo_id), CourseGradeEntries.column_id.in_(col_ids)).all() if col_ids else [])}
    stu_n = ent_n = 0

    for row_idx, row in enumerate(sheet_data.get("rows") or [], 1):
        if not isinstance(row, dict):
            continue
        sid = str(row.get("studentNumber") or row.get("studentId") or "").strip()[:64]
        if not sid:
            continue
        sname, plat = str(row.get("studentName") or row.get("name") or "").strip()[:128], plat_roster.get(sid)
        uid = int(row["userId"]) if row.get("userId") is not None else (int(plat["userId"]) if plat else None)
        raw_rs = str(row.get("rosterStatus") or "").strip().upper()
        src = "ARCHIVE_ORPHAN" if raw_rs in {"ROSTER_UNMATCHED_ORPHAN", "ARCHIVE_ORPHAN", "ORPHAN"} else ("GRADEBOOK_IMPORT" if raw_rs in {"IN_ROSTER", "IN_ROSTER_ABSENT", "GRADEBOOK_IMPORT"} else ("PLATFORM_MEMBER" if uid is not None else "ARCHIVE_ORPHAN"))
        robj = existing_roster.get(sid)
        if robj is None:
            robj = CourseRosterStudents(dojo_id=int(dojo_id), seq_no=int(row["seqNo"]) if row.get("seqNo") is not None else row_idx, student_number=sid, student_name=sname, matched_user_id=uid, roster_source=src, extra_meta_json={}, created_at=now, updated_at=now)
            session.add(robj)
            existing_roster[sid] = robj
        else:
            robj.student_name = robj.student_name or sname
            robj.matched_user_id = robj.matched_user_id if robj.matched_user_id is not None else uid
            robj.roster_source = "GRADEBOOK_IMPORT" if (robj.roster_source == "ARCHIVE_ORPHAN" and src == "GRADEBOOK_IMPORT") else robj.roster_source
            robj.updated_at = now
        stu_n += 1

        r_scores, r_statuses, r_comments, r_atts = (row.get("scores") or {}), (row.get("statuses") or {}), (row.get("comments") or {}), (row.get("attentions") or {})
        def_comment, def_att = str(row.get("comment") or ""), (row.get("attention") if isinstance(row.get("attention"), dict) else {})
        r_files, r_plat = (row.get("files") if isinstance(row.get("files"), list) else []), (row.get("platformProgress") if isinstance(row.get("platformProgress"), dict) else {})

        for ckey, col in col_map.items():
            raw_s = r_scores.get(ckey) if ckey in r_scores else r_scores.get(col.id)
            sval = None if (raw_s is None or raw_s == "") else float(raw_s)
            st = _normalize_status(r_statuses.get(ckey), sval)
            sval = None if st == "MISSING" else sval
            att = r_atts.get(ckey) if isinstance(r_atts.get(ckey), dict) else def_att
            aflag, anote, cval = str((att or {}).get("flag") or "")[:64], str((att or {}).get("note") or ""), str(r_comments[ckey] if ckey in r_comments else def_comment)
            ekey = (col.id, sid)
            ent = existing_ents.get(ekey)
            if ent is None:
                ent = CourseGradeEntries(id=grading_id("gent"), dojo_id=int(dojo_id), column_id=col.id, student_number=sid, student_name=sname or robj.student_name, user_id=uid, score=sval, status=st, attention_flag=aflag, attention_note=anote, comment=cval, submission_files_json=r_files, platform_snapshot_json=r_plat, source_artifact_revision_id=revision_id, updated_by=updated_by, created_at=now, updated_at=now)
                session.add(ent)
                existing_ents[ekey] = ent
            else:
                ent.student_name, ent.user_id = (sname or ent.student_name), (uid if uid is not None else ent.user_id)
                ent.score, ent.status, ent.attention_flag, ent.attention_note, ent.comment, ent.updated_by, ent.updated_at = sval, st, aflag, anote, cval, updated_by, now
                ent.submission_files_json = r_files or ent.submission_files_json
                ent.platform_snapshot_json = r_plat or ent.platform_snapshot_json
                ent.source_artifact_revision_id = revision_id or ent.source_artifact_revision_id
            ent_n += 1

    session.flush()
    return {"dojoId": int(dojo_id), "columnsUpserted": len(col_map), "studentsUpserted": stu_n, "entriesUpserted": ent_n, "columnIds": [c.id for c in col_map.values()], "publishedColumnCount": sum(1 for c in col_map.values() if bool(c.published_to_students))}


def backfill_legacy_batch_to_ledger(session, dojo_id: int, *, batch_ids: list[str] | None = None, updated_by: int | None = None) -> dict[str, Any]:
    from .models import CourseRosterStudents, GradingBatchImports, GradingBatchItems, GradingGradebookTemplates, fetch_platform_student_roster

    now = _utcnow()
    tables = set(sa_inspect(session.connection()).get_table_names())
    plat_roster = fetch_platform_student_roster(session, dojo_id) if {"dojo_users", "users"} <= tables else {}
    slot_idx = {(str(s["assignmentKey"]).lower(), str(s["track"]).lower()): int(s["colIndex"]) for s in DEFAULT_DUAL_TRACK_SLOTS}
    existing_roster = {r.student_number: r for r in session.query(CourseRosterStudents).filter(CourseRosterStudents.dojo_id == int(dojo_id)).all()}
    stu_n = col_n = ent_n = 0

    if "grading_gradebook_templates" in tables:
        tpl = session.query(GradingGradebookTemplates).filter(GradingGradebookTemplates.dojo_id == int(dojo_id)).order_by(GradingGradebookTemplates.created_at.desc()).first()
        if tpl is not None:
            for slot in (_as_json(tpl.column_mapping_json, {}).get("slots") or []):
                if isinstance(slot, dict) and slot.get("assignmentKey") and slot.get("track") and slot.get("colIndex"):
                    slot_idx[(str(slot["assignmentKey"]).lower(), str(slot["track"]).lower())] = int(slot["colIndex"])
            for stu in _as_json(tpl.roster_json, []):
                sid = str((stu or {}).get("studentId") or "").strip()[:64]
                if not sid:
                    continue
                sname, plat = str(stu.get("name") or "").strip()[:128], plat_roster.get(sid)
                uid = int(plat["userId"]) if plat else None
                robj = existing_roster.get(sid)
                if robj is None:
                    robj = CourseRosterStudents(dojo_id=int(dojo_id), seq_no=int(stu["seq"]) if stu.get("seq") is not None else None, student_number=sid, student_name=sname, matched_user_id=uid, roster_source="GRADEBOOK_IMPORT", extra_meta_json={}, created_at=now, updated_at=now)
                    session.add(robj)
                    existing_roster[sid] = robj
                else:
                    robj.seq_no = int(stu["seq"]) if stu.get("seq") is not None else robj.seq_no
                    robj.student_name = sname or robj.student_name
                    robj.matched_user_id = uid if uid is not None else robj.matched_user_id
                    robj.roster_source, robj.updated_at = "GRADEBOOK_IMPORT", now
                stu_n += 1
            session.flush()

    q = session.query(GradingBatchImports).filter(GradingBatchImports.dojo_id == int(dojo_id))
    batches = (q.filter(GradingBatchImports.id.in_(list(batch_ids))) if batch_ids else q).order_by(GradingBatchImports.created_at.asc()).all()

    for batch in batches:
        akey = str(batch.assignment_key or "lab1").strip().lower()
        gtitle = LEGACY_ASSIGNMENT_TITLES.get(akey, akey.upper())
        base_key, think_key = f"{akey}:base", f"{akey}:thinking"
        columns = [
            {"key": base_key, "groupKey": akey, "groupTitle": gtitle, "title": "基础题", "minScore": 70.0, "maxScore": 100.0, "weight": 0.6, "linkedChallengeId": batch.challenge_id, "qdbColIndex": slot_idx.get((akey, "base")), "sortOrder": slot_idx.get((akey, "base"))},
            {"key": think_key, "groupKey": akey, "groupTitle": gtitle, "title": "思考题", "minScore": 0.0, "maxScore": 100.0, "weight": 0.4, "linkedChallengeId": batch.challenge_id, "qdbColIndex": slot_idx.get((akey, "thinking")), "sortOrder": slot_idx.get((akey, "thinking"))},
        ]
        rows = []
        for it in session.query(GradingBatchItems).filter(GradingBatchItems.batch_id == batch.id).order_by(GradingBatchItems.student_id_str.asc()).all():
            sid = str(it.student_id_str or "").strip()[:64]
            if not sid:
                continue
            sname = str(it.student_name or "").strip()[:128]
            man, pev = _as_json(it.extracted_manifest_json, {}), _as_json(it.platform_evidence_json, {})
            fnames = man.get("filenames") if isinstance(man.get("filenames"), list) else []
            files = [{"name": str(fn), "words": int(man.get("wordCount") or 0), "images": int(man.get("totalImagesCount") or 0), "excerpt": ""} for fn in fnames[:30]] if fnames else ([{"name": f"{sid}-{sname or '提交包'} ({int(man.get('fileCount') or 0)} 个文件)", "words": int(man.get("wordCount") or 0), "images": int(man.get("totalImagesCount") or 0), "excerpt": ""}] if int(man.get("fileCount") or 0) > 0 else [])
            absent = it.roster_status == "IN_ROSTER_ABSENT" or it.base_status == "ABSENT" or it.preflight_flag == "ABSENT"
            pf = str(it.preflight_flag or "").strip().upper()
            aflag, anote = LEGACY_ATTENTION_MESSAGES.get(pf, ("ORPHAN", "册外提交（未在导入名单中），请核实补录") if it.roster_status == "ROSTER_UNMATCHED_ORPHAN" else ("", ""))
            if it.reconcile_note:
                anote = f"{anote}（{it.reconcile_note}）" if anote else str(it.reconcile_note)
            comment = f"{it.ai_summary}；教师备注：{it.reconcile_note}" if (it.ai_summary and it.reconcile_note and it.reconcile_note not in it.ai_summary) else str(it.ai_summary or it.reconcile_note or "")
            bscore = None if absent else (float(it.base_score) if it.base_score is not None else None)
            traw = float(it.thinking_score) if it.thinking_score is not None else None
            tscore = None if (absent and not (bool(pev.get("platformSolved")) and traw and traw > 0)) else traw
            rows.append({
                "studentNumber": sid, "studentName": sname, "userId": it.matched_user_id,
                "rosterStatus": it.roster_status,
                "scores": {base_key: bscore, think_key: tscore},
                "statuses": {base_key: "MISSING" if absent else it.base_status, think_key: "MISSING" if tscore is None else it.thinking_status},
                "attention": {"flag": aflag, "note": anote},
                "comment": comment, "files": files, "platformProgress": pev,
            })
        res = commit_grade_sheet_to_ledger(session, dojo_id=dojo_id, sheet_data={"columns": columns, "rows": rows}, updated_by=updated_by)
        col_n += res["columnsUpserted"]
        ent_n += res["entriesUpserted"]
        stu_n = max(stu_n, res["studentsUpserted"])

    return {"dojoId": int(dojo_id), "batchesProcessed": len(batches), "studentsUpserted": stu_n, "columnsUpserted": col_n, "entriesUpserted": ent_n}


def fetch_student_published_grades(session, dojo_id: int, *, user_id: int, username: str = "", email: str = "") -> dict[str, Any]:
    from .models import CourseGradeColumns, CourseGradeEntries, CourseRosterStudents, STUDENT_SID_RE

    # Physically filter published_to_students == True at query time so unpublished
    # columns and scores can never leak to student callers.
    pub_cols = session.query(CourseGradeColumns).filter(CourseGradeColumns.dojo_id == int(dojo_id), CourseGradeColumns.published_to_students.is_(True)).order_by(CourseGradeColumns.sort_order.asc(), CourseGradeColumns.id.asc()).all()
    cands: set[str] = {s for s in (str(username or "").strip(),) if s}
    eprefix = str(email or "").split("@", 1)[0].strip()
    if STUDENT_SID_RE.fullmatch(eprefix):
        cands.add(eprefix)
    roster = session.query(CourseRosterStudents).filter(CourseRosterStudents.dojo_id == int(dojo_id), CourseRosterStudents.matched_user_id == int(user_id)).first()
    if roster is None and cands:
        roster = session.query(CourseRosterStudents).filter(CourseRosterStudents.dojo_id == int(dojo_id), CourseRosterStudents.matched_user_id.is_(None), CourseRosterStudents.student_number.in_(list(cands))).first()
    if roster is not None:
        cands.add(str(roster.student_number))

    student_info = {"studentNumber": roster.student_number if roster else str(username or "").strip(), "studentName": roster.student_name if roster else str(username or "").strip(), "userId": int(user_id)}
    if not pub_cols:
        return {"student": student_info, "columns": [], "columnGroups": [], "entries": [], "averageScore": None}

    q = session.query(CourseGradeEntries).filter(CourseGradeEntries.dojo_id == int(dojo_id), CourseGradeEntries.column_id.in_([c.id for c in pub_cols]))
    q = q.filter((CourseGradeEntries.user_id == int(user_id)) | (CourseGradeEntries.user_id.is_(None) & CourseGradeEntries.student_number.in_(list(cands)))) if cands else q.filter(CourseGradeEntries.user_id == int(user_id))
    by_col: dict[str, Any] = {}
    for ent in q.all():
        if ent.user_id == int(user_id) or (ent.user_id is None and ent.student_number in cands):
            prev = by_col.get(ent.column_id)
            if prev is None or (ent.user_id == int(user_id) and prev.user_id != int(user_id)):
                by_col[ent.column_id] = ent

    cols_out, groups_out, entries_out, nums = [], [], [], []
    g_by_key: dict[str, dict[str, Any]] = {}
    for col in pub_cols:
        gkey, gtitle = col.group_key or col.column_key, col.group_title or col.title
        cd = {"id": col.id, "groupKey": gkey, "groupTitle": gtitle, "columnKey": col.column_key, "title": col.title, "minScore": float(col.min_score or 0.0), "maxScore": float(col.max_score or 100.0), "publishedAt": _iso_utc(col.published_at)}
        cols_out.append(cd)
        grp = g_by_key.setdefault(gkey, {"groupKey": gkey, "groupTitle": gtitle, "columns": []})
        if not grp["columns"]:
            groups_out.append(grp)
        grp["columns"].append(cd)
        ent = by_col.get(col.id)
        sval = float(ent.score) if (ent is not None and ent.score is not None and ent.status != "MISSING") else None
        if sval is not None:
            nums.append(sval)
        entries_out.append({"columnId": col.id, "groupKey": gkey, "groupTitle": gtitle, "columnKey": col.column_key, "title": col.title, "score": sval, "maxScore": float(col.max_score or 100.0), "status": "MISSING" if sval is None else "CONFIRMED", "comment": (ent.comment or "") if ent is not None else "", "publishedAt": _iso_utc(col.published_at)})
    return {"student": student_info, "columns": cols_out, "columnGroups": groups_out, "entries": entries_out, "averageScore": round(sum(nums) / len(nums), 1) if nums else None}
