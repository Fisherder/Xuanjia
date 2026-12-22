from __future__ import annotations

import base64
import datetime
import hashlib
import io
import os
import pathlib
import re
import stat
import tarfile
import tempfile
import zipfile
from typing import Any

from flask import request, send_file
from flask_restx import Resource
from sqlalchemy import func, text
from sqlalchemy.orm.attributes import flag_modified
from CTFd.models import db
from CTFd.utils.decorators import authed_only
from CTFd.utils.user import get_current_user

from .... import config
from ....grading.archive_extractor import (
    L1_UNIT_RE,
    SID_RE,
    decode_zip_filename,
    is_junk_or_bloat_path,
    sniff_archive_kind,
)
from ....grading.gradebook_roundtrip import (
    DEFAULT_DUAL_TRACK_SLOTS,
    export_ledger_csv,
    export_ledger_xlsx,
    parse_gradebook,
    writeback_qdb_from_ledger,
)
from ....grading.models import (
    CourseGradeColumns,
    CourseGradeEntries,
    CourseRosterStudents,
    GradingGradebookTemplates,
    commit_grade_sheet_to_ledger,
    fetch_course_gradebook,
    fetch_platform_student_roster,
    grading_id,
)
from ....models import (
    DojoAdmins,
    DojoChallenges,
    DojoModules,
    DojoUsers,
    Dojos,
    TeachingArtifactRevisions,
    TeachingArtifacts,
    TeachingMaterials,
)
from ....product.preview_guard import is_preview_student_active
from ._namespace import teaching_namespace
from .helpers_core import _safe_material_filename, _teacher_dojos


MAX_STAGED_UPLOAD_BYTES = 512 * 1024 * 1024
MAX_STAGED_COMPRESSION_RATIO = 100
STAGE_ALLOWED_SUFFIXES = frozenset({".zip", ".tgz", ".7z", ".rar", ".xls", ".xlsx", ".csv"})
SPREADSHEET_SUFFIXES = frozenset({".xls", ".xlsx", ".csv"})
CTF_MARKER_FILENAMES = frozenset({
    "dockerfile",
    "makefile",
    "cmakelists.txt",
    "challenge.yml",
    "challenge.yaml",
    "docker-compose.yml",
    "docker-compose.yaml",
    "module.yml",
    "dojo.yml",
})
ASSIGNMENT_INFER_PATTERNS = (
    ("lab1", re.compile(r"(?:第[一1]次?实验|实验[一1]|lab[-_\s]*0?1\b)", re.I)),
    ("lab2", re.compile(r"(?:第[二2]次?实验|实验[二2]|lab[-_\s]*0?2\b)", re.I)),
    ("lab3", re.compile(r"(?:第[三3]次?实验|实验[三3]|lab[-_\s]*0?3\b)", re.I)),
    ("lab4", re.compile(r"(?:第[四4]次?实验|实验[四4]|lab[-_\s]*0?4\b)", re.I)),
    ("lab5", re.compile(r"(?:第[五5]次?实验|实验[五5]|lab[-_\s]*0?5\b)", re.I)),
    ("lab6", re.compile(r"(?:第[六6]次?实验|实验[六6]|lab[-_\s]*0?6\b)", re.I)),
    ("lab7", re.compile(r"(?:第[七7]次?实验|实验[七7]|lab[-_\s]*0?7\b)", re.I)),
    ("hw1", re.compile(r"(?:第[一1]次?平时|平时[一1]|hw[-_\s]*0?1\b)", re.I)),
    ("hw2", re.compile(r"(?:第[二2]次?平时|平时[二2]|hw[-_\s]*0?2\b)", re.I)),
    ("hw3", re.compile(r"(?:第[三3]次?平时|平时[三3]|hw[-_\s]*0?3\b)", re.I)),
)
SUBMISSION_FILENAME_HINT_RE = re.compile(r"(?:作业|实验|提交|报告|平时|lab\d|hw\d)", re.I)


class StagedUploadError(ValueError):
    def __init__(self, message: str, *, status: int = 400, code: str = "INVALID_UPLOAD"):
        super().__init__(message)
        self.status = status
        self.code = code


def _utcnow() -> datetime.datetime:
    return datetime.datetime.now(datetime.UTC).replace(tzinfo=None)


def _iso_utc(value) -> str | None:
    if value is None:
        return None
    if hasattr(value, "isoformat"):
        text_val = value.isoformat()
        return text_val if text_val.endswith("Z") else text_val + "Z"
    return str(value)


def _is_preview_student_request() -> bool:
    if is_preview_student_active():
        return True
    if str(request.args.get("preview") or "").strip().lower() == "student":
        return True
    if str(request.form.get("preview") or "").strip().lower() == "student":
        return True
    return False


def _require_gradebook_teacher(dojo_id: int | None = None):
    user = get_current_user()
    if user is None:
        return None, ({"success": False, "error": "Authentication required"}, 401)
    if _is_preview_student_request():
        return None, ({"success": False, "error": "Forbidden in student preview mode"}, 403)
    if getattr(user, "type", None) == "admin":
        return user, None
    query = DojoAdmins.query.filter_by(user_id=user.id)
    if dojo_id is not None:
        query = query.filter_by(dojo_id=int(dojo_id))
    if query.first() is None:
        return None, ({"success": False, "error": "Teacher privileges required"}, 403)
    return user, None


def _resolve_dojo(*candidates) -> Dojos | None:
    for raw in candidates:
        s = str(raw or "").strip()
        if not s:
            continue
        if s.lstrip("-").isdigit():
            dojo = Dojos.query.filter_by(dojo_id=int(s)).first()
            if dojo is not None:
                return dojo
        if "~" in s:
            try:
                dojo = Dojos.from_id(s).first()
                if dojo is not None:
                    return dojo
            except (ValueError, TypeError):
                pass
        dojo = Dojos.query.filter_by(id=s).first()
        if dojo is not None:
            return dojo
    return None


def _pick_default_teacher_dojo(user) -> Dojos | None:
    dojos = _teacher_dojos(user)
    if not dojos:
        return None
    dojo_ids = [d.dojo_id for d in dojos]
    col_counts = dict(
        db.session.query(CourseGradeColumns.dojo_id, func.count(CourseGradeColumns.id))
        .filter(CourseGradeColumns.dojo_id.in_(dojo_ids))
        .group_by(CourseGradeColumns.dojo_id)
        .all()
    )
    roster_counts = dict(
        db.session.query(CourseRosterStudents.dojo_id, func.count(CourseRosterStudents.id))
        .filter(CourseRosterStudents.dojo_id.in_(dojo_ids))
        .group_by(CourseRosterStudents.dojo_id)
        .all()
    )
    ranked = sorted(
        dojos,
        key=lambda d: (col_counts.get(d.dojo_id, 0) > 0, roster_counts.get(d.dojo_id, 0) > 0, col_counts.get(d.dojo_id, 0), roster_counts.get(d.dojo_id, 0)),
        reverse=True,
    )
    return ranked[0]


def _dojo_brief(dojo: Dojos) -> dict[str, Any]:
    return {
        "dojoId": int(dojo.dojo_id),
        "referenceId": dojo.reference_id,
        "name": dojo.name or dojo.id,
    }


def _infer_assignment_key(*texts: str) -> str:
    combined = " ".join(str(t or "") for t in texts)
    for key, pattern in ASSIGNMENT_INFER_PATTERNS:
        if pattern.search(combined):
            return key
    return ""


def _validate_archive_entry_path(raw_name: str) -> str:
    name = str(raw_name or "").replace("\x00", "")
    if not name or "\x00" in raw_name:
        raise StagedUploadError("压缩包内存在非法文件名。", code="ARCHIVE_PATH_INVALID")
    normalized = name.replace("\\", "/")
    if normalized.startswith("/") or re.match(r"^[A-Za-z]:/", normalized):
        raise StagedUploadError("压缩包包含不安全的绝对路径，已安全拦截。", code="ARCHIVE_ZIP_SLIP")
    parts = pathlib.PurePosixPath(normalized).parts
    if ".." in parts:
        raise StagedUploadError("压缩包包含路径穿越（Zip Slip），已安全拦截。", code="ARCHIVE_ZIP_SLIP")
    return normalized


def _extract_unit_identity(rel_path: str) -> tuple[str, str] | None:
    parts = [p for p in rel_path.replace("\\", "/").split("/") if p]
    if not parts:
        return None
    for candidate in parts[:2]:
        match = L1_UNIT_RE.match(candidate)
        if match:
            return match.group("sid"), match.group("name").strip()
    sid_match = SID_RE.search(rel_path)
    if sid_match:
        sid = sid_match.group(1)
        leaf = parts[0] if len(parts) > 1 else pathlib.Path(parts[-1]).stem
        name = re.sub(r"[-_+\s]*" + re.escape(sid) + r"[-_+\s]*", "", leaf).strip()
        return sid, name[:64]
    return None


def fast_scan_staged_upload(staged_path: pathlib.Path, original_filename: str) -> dict[str, Any]:
    lower_name = str(original_filename or staged_path.name).strip().lower()
    is_targz = lower_name.endswith((".tar.gz", ".tgz"))
    suffix = ".tar.gz" if lower_name.endswith(".tar.gz") else pathlib.Path(lower_name).suffix.lower()
    size = staged_path.stat().st_size

    if suffix in SPREADSHEET_SUFFIXES:
        raw = staged_path.read_bytes()
        parsed = parse_gradebook(raw, original_filename)
        students = parsed.get("students") or []
        preview = [{"studentId": s["studentId"], "name": s["name"]} for s in students[:10]]
        slot_count = len(parsed.get("availableScoreSlots") or [])
        summary_label = (
            f"识别 {len(students)} 人名单" + (f"（{slot_count} 个成绩空列）" if parsed.get("format") == "excel_html" else "")
        )
        return {
            "kind": "gradebook_sheet",
            "format": parsed.get("format") or suffix.lstrip("."),
            "studentCount": len(students),
            "unitCount": 0,
            "fileCount": 1,
            "inferredAssignmentKey": "",
            "summaryLabel": summary_label,
            "rosterPreview": preview,
            "courseMeta": parsed.get("courseMeta") or {},
        }

    file_count = 0
    student_map: dict[str, str] = {}
    ctf_markers: set[str] = set()
    top_names: list[str] = []

    if suffix == ".zip":
        try:
            with zipfile.ZipFile(staged_path, "r") as zf:
                for info in zf.infolist():
                    unix_mode = (info.external_attr >> 16) & 0xFFFF
                    if unix_mode and (
                        stat.S_ISLNK(unix_mode)
                        or stat.S_ISFIFO(unix_mode)
                        or stat.S_ISBLK(unix_mode)
                        or stat.S_ISCHR(unix_mode)
                        or stat.S_ISSOCK(unix_mode)
                    ):
                        raise StagedUploadError("压缩包包含符号链接或特殊文件，已安全拦截。", code="ARCHIVE_SYMLINK_FORBIDDEN")
                    decoded = decode_zip_filename(info)
                    clean_path = _validate_archive_entry_path(decoded)
                    if info.is_dir() or clean_path.endswith("/"):
                        continue
                    if (
                        info.compress_size > 0
                        and info.file_size > 2 * 1024 * 1024
                        and (info.file_size / info.compress_size) > MAX_STAGED_COMPRESSION_RATIO
                    ):
                        raise StagedUploadError("压缩包解压膨胀比异常，疑似压缩炸弹已拦截。", status=413, code="ARCHIVE_BOMB_DETECTED")
                    if is_junk_or_bloat_path(clean_path):
                        continue
                    file_count += 1
                    parts = [p for p in clean_path.split("/") if p]
                    if parts and len(top_names) < 20 and parts[0] not in top_names:
                        top_names.append(parts[0])
                    if parts[-1].lower() in CTF_MARKER_FILENAMES:
                        ctf_markers.add(parts[-1].lower())
                    ident = _extract_unit_identity(clean_path)
                    if ident is not None:
                        sid, sname = ident
                        if sid not in student_map or (not student_map[sid] and sname):
                            student_map[sid] = sname
        except zipfile.BadZipFile as exc:
            raise StagedUploadError("ZIP 压缩包损坏或格式无效。", code="BAD_ARCHIVE") from exc
    elif is_targz:
        try:
            with tarfile.open(staged_path, mode="r:gz") as tf:
                for member in tf.getmembers():
                    if member.issym() or member.islnk():
                        raise StagedUploadError("压缩包包含符号链接或硬链接，已安全拦截。", code="ARCHIVE_SYMLINK_FORBIDDEN")
                    if not (member.isfile() or member.isdir()):
                        raise StagedUploadError("压缩包包含不允许的特殊文件类型。", code="ARCHIVE_SPECIAL_FILE_FORBIDDEN")
                    clean_path = _validate_archive_entry_path(member.name)
                    if member.isdir():
                        continue
                    if is_junk_or_bloat_path(clean_path):
                        continue
                    file_count += 1
                    parts = [p for p in clean_path.split("/") if p]
                    if parts and len(top_names) < 20 and parts[0] not in top_names:
                        top_names.append(parts[0])
                    if parts[-1].lower() in CTF_MARKER_FILENAMES:
                        ctf_markers.add(parts[-1].lower())
                    ident = _extract_unit_identity(clean_path)
                    if ident is not None:
                        sid, sname = ident
                        if sid not in student_map or (not student_map[sid] and sname):
                            student_map[sid] = sname
        except (tarfile.TarError, OSError, EOFError) as exc:
            raise StagedUploadError("TAR.GZ 压缩包损坏或格式无效。", code="BAD_ARCHIVE") from exc
    elif suffix in {".7z", ".rar"}:
        with staged_path.open("rb") as fh:
            head = fh.read(16)
        kind_sniffed = sniff_archive_kind(head)
        if suffix == ".7z" and kind_sniffed != "7z":
            raise StagedUploadError("7z 压缩包文件头无效。", code="BAD_ARCHIVE")
        if suffix == ".rar" and kind_sniffed not in {"rar4", "rar5"}:
            raise StagedUploadError("RAR 压缩包文件头无效。", code="BAD_ARCHIVE")
        ident = _extract_unit_identity(original_filename)
        if ident is not None:
            student_map[ident[0]] = ident[1]
        file_count = 1
    else:
        raise StagedUploadError("不支持的文件格式。", status=415, code="UNSUPPORTED_FORMAT")

    unit_count = len(student_map)
    inferred_key = _infer_assignment_key(original_filename, *top_names[:10])
    has_ctf_markers = bool(ctf_markers & {"dockerfile", "challenge.yml", "challenge.yaml", "docker-compose.yml", "docker-compose.yaml", "module.yml", "dojo.yml"})

    if unit_count >= 2 or (unit_count >= 1 and not has_ctf_markers):
        kind = "student_submissions_archive"
    elif has_ctf_markers or (ctf_markers and unit_count == 0 and not SUBMISSION_FILENAME_HINT_RE.search(original_filename)):
        kind = "ctf_package"
    elif SUBMISSION_FILENAME_HINT_RE.search(original_filename) or suffix in {".7z", ".rar"}:
        kind = "student_submissions_archive"
    else:
        kind = "ctf_package"

    roster_preview = [{"studentId": sid, "name": sname} for sid, sname in sorted(student_map.items())[:10]]
    if kind == "student_submissions_archive":
        summary_label = f"识别 {unit_count} 份学生提交" if unit_count > 0 else f"学生作业压缩包（{file_count} 个文件）"
    else:
        summary_label = f"识别为实践题包（{file_count} 个文件）"

    return {
        "kind": kind,
        "format": suffix.lstrip("."),
        "studentCount": unit_count,
        "unitCount": unit_count,
        "fileCount": file_count,
        "size": size,
        "inferredAssignmentKey": inferred_key,
        "summaryLabel": summary_label,
        "rosterPreview": roster_preview,
        "ctfMarkers": sorted(ctf_markers),
    }


def _fetch_student_platform_challenges(session, dojo_id: int, user_id: int | None) -> list[dict[str, Any]]:
    modules = {
        m.module_index: (m.name or m.id or f"章节 {m.module_index + 1}")
        for m in DojoModules.query.filter_by(dojo_id=int(dojo_id)).all()
    }
    challenges = (
        DojoChallenges.query.filter_by(dojo_id=int(dojo_id))
        .order_by(DojoChallenges.module_index.asc(), DojoChallenges.challenge_index.asc())
        .all()
    )
    if not challenges:
        return []

    challenge_ids = [int(c.challenge_id) for c in challenges if c.challenge_id is not None]
    sub_stats: dict[int, dict[str, Any]] = {}
    attempts_by_cid: dict[int, list[dict[str, Any]]] = {}
    assessments_by_aid: dict[str, list[dict[str, Any]]] = {}

    if user_id is not None and challenge_ids:
        placeholders = ", ".join(f":c{i}" for i in range(len(challenge_ids)))
        params = {"uid": int(user_id), **{f"c{i}": cid for i, cid in enumerate(challenge_ids)}}
        sub_rows = session.execute(
            text(
                f"SELECT challenge_id, type, date FROM submissions "
                f"WHERE user_id = :uid AND challenge_id IN ({placeholders}) ORDER BY date ASC"
            ),
            params,
        ).fetchall()
        for cid, stype, dt in sub_rows:
            rec = sub_stats.setdefault(int(cid), {"correct": 0, "incorrect": 0, "firstSolvedAt": None})
            if stype == "correct":
                rec["correct"] += 1
                if rec["firstSolvedAt"] is None:
                    rec["firstSolvedAt"] = _iso_utc(dt)
            else:
                rec["incorrect"] += 1

        attempt_rows = session.execute(
            text(
                f"SELECT id, challenge_id, status, objective_score, process_score, total_score, started, submitted, completed "
                f"FROM learning_attempts WHERE user_id = :uid AND challenge_id IN ({placeholders}) "
                f"ORDER BY started DESC"
            ),
            params,
        ).fetchall()
        attempt_ids: list[str] = []
        for aid, cid, st, obj_s, proc_s, tot_s, started, submitted, completed in attempt_rows:
            aid_s = str(aid)
            attempt_ids.append(aid_s)
            bucket = attempts_by_cid.setdefault(int(cid), [])
            if len(bucket) < 5:
                bucket.append({
                    "id": aid_s,
                    "status": str(st or ""),
                    "objectiveScore": float(obj_s) if obj_s is not None else None,
                    "processScore": float(proc_s) if proc_s is not None else None,
                    "totalScore": float(tot_s) if tot_s is not None else None,
                    "started": _iso_utc(started),
                    "submitted": _iso_utc(submitted),
                    "completed": _iso_utc(completed),
                })

        if attempt_ids:
            a_placeholders = ", ".join(f":a{i}" for i in range(len(attempt_ids)))
            a_params = {f"a{i}": aid for i, aid in enumerate(attempt_ids)}
            ass_rows = session.execute(
                text(
                    f"SELECT id, attempt_id, revision, total_score, source, status, created "
                    f"FROM learning_assessments WHERE attempt_id IN ({a_placeholders}) ORDER BY created DESC"
                ),
                a_params,
            ).fetchall()
            for ass_id, aid, rev, tot_s, src, st, created in ass_rows:
                assessments_by_aid.setdefault(str(aid), []).append({
                    "id": str(ass_id),
                    "attemptId": str(aid),
                    "revision": int(rev or 1),
                    "totalScore": float(tot_s) if tot_s is not None else None,
                    "source": str(src or ""),
                    "status": str(st or ""),
                    "created": _iso_utc(created),
                })

    result: list[dict[str, Any]] = []
    for ch in challenges:
        cid = int(ch.challenge_id)
        st = sub_stats.get(cid, {"correct": 0, "incorrect": 0, "firstSolvedAt": None})
        atts = attempts_by_cid.get(cid, [])
        ass_list: list[dict[str, Any]] = []
        for a in atts:
            ass_list.extend(assessments_by_aid.get(a["id"], []))
        solved = st["correct"] > 0
        if solved:
            status_label = "已解出"
        elif st["incorrect"] > 0 or atts:
            status_label = "尝试中"
        else:
            status_label = "未开始"
        result.append({
            "challengeId": cid,
            "id": ch.id,
            "name": ch.name or ch.id,
            "moduleIndex": int(ch.module_index or 0),
            "moduleName": modules.get(ch.module_index, "未分配章节"),
            "solved": solved,
            "status": status_label,
            "correctSubmissions": st["correct"],
            "incorrectSubmissions": st["incorrect"],
            "firstSolvedAt": st["firstSolvedAt"],
            "attempts": atts,
            "assessments": ass_list[:10],
        })
    return result


def _serialize_entry(ent: CourseGradeEntries, column_key: str = "") -> dict[str, Any]:
    return {
        "id": ent.id,
        "columnId": ent.column_id,
        "columnKey": column_key,
        "studentNumber": ent.student_number,
        "studentName": ent.student_name,
        "score": float(ent.score) if ent.score is not None else None,
        "status": ent.status,
        "attentionFlag": ent.attention_flag or "",
        "attentionNote": ent.attention_note or "",
        "comment": ent.comment or "",
        "submissionFiles": ent.submission_files_json if isinstance(ent.submission_files_json, list) else [],
        "platformSnapshot": ent.platform_snapshot_json if isinstance(ent.platform_snapshot_json, dict) else {},
        "updatedAt": _iso_utc(ent.updated_at),
        "updatedBy": ent.updated_by,
    }


@teaching_namespace.route("/gradebook/courses")
class TeachingGradebookCourses(Resource):
    @authed_only
    def get(self):
        user, err = _require_gradebook_teacher()
        if err:
            return err
        dojos = _teacher_dojos(user)
        if not dojos:
            return {"success": True, "courses": []}

        dojo_ids = [int(d.dojo_id) for d in dojos]
        roster_counts = dict(
            db.session.query(CourseRosterStudents.dojo_id, func.count(CourseRosterStudents.id))
            .filter(CourseRosterStudents.dojo_id.in_(dojo_ids))
            .group_by(CourseRosterStudents.dojo_id)
            .all()
        )
        platform_member_counts = dict(
            db.session.query(DojoUsers.dojo_id, func.count(DojoUsers.user_id))
            .filter(DojoUsers.dojo_id.in_(dojo_ids), DojoUsers.type.in_(("member", "student")))
            .group_by(DojoUsers.dojo_id)
            .all()
        )
        col_totals = dict(
            db.session.query(CourseGradeColumns.dojo_id, func.count(CourseGradeColumns.id))
            .filter(CourseGradeColumns.dojo_id.in_(dojo_ids))
            .group_by(CourseGradeColumns.dojo_id)
            .all()
        )
        col_published = dict(
            db.session.query(CourseGradeColumns.dojo_id, func.count(CourseGradeColumns.id))
            .filter(CourseGradeColumns.dojo_id.in_(dojo_ids), CourseGradeColumns.published_to_students.is_(True))
            .group_by(CourseGradeColumns.dojo_id)
            .all()
        )
        tpl_dojos = {
            int(row[0])
            for row in db.session.query(GradingGradebookTemplates.dojo_id)
            .filter(GradingGradebookTemplates.dojo_id.in_(dojo_ids))
            .distinct()
            .all()
        }

        challenge_rows = (
            db.session.query(DojoChallenges.dojo_id, DojoChallenges.challenge_id)
            .filter(DojoChallenges.dojo_id.in_(dojo_ids))
            .all()
        )
        cids_by_dojo: dict[int, set[int]] = {}
        all_cids: set[int] = set()
        for did, cid in challenge_rows:
            if cid is not None:
                cids_by_dojo.setdefault(int(did), set()).add(int(cid))
                all_cids.add(int(cid))

        solved_pairs_by_cid: dict[int, set[int]] = {}
        if all_cids:
            c_list = sorted(all_cids)
            placeholders = ", ".join(f":c{i}" for i in range(len(c_list)))
            params = {f"c{i}": cid for i, cid in enumerate(c_list)}
            sub_rows = db.session.execute(
                text(
                    f"SELECT DISTINCT challenge_id, user_id FROM submissions "
                    f"WHERE type = 'correct' AND challenge_id IN ({placeholders})"
                ),
                params,
            ).fetchall()
            for cid, uid in sub_rows:
                if cid is not None and uid is not None:
                    solved_pairs_by_cid.setdefault(int(cid), set()).add(int(uid))

        member_uids_by_dojo: dict[int, set[int]] = {}
        for did, uid in (
            db.session.query(DojoUsers.dojo_id, DojoUsers.user_id)
            .filter(DojoUsers.dojo_id.in_(dojo_ids), DojoUsers.type.in_(("member", "student")))
            .all()
        ):
            member_uids_by_dojo.setdefault(int(did), set()).add(int(uid))

        courses: list[dict[str, Any]] = []
        for dojo in dojos:
            did = int(dojo.dojo_id)
            members = member_uids_by_dojo.get(did, set())
            cids = cids_by_dojo.get(did, set())
            if members and cids:
                total_solves = sum(len(solved_pairs_by_cid.get(cid, set()) & members) for cid in cids)
                avg_solved = round(total_solves / len(members), 2)
            else:
                avg_solved = 0.0
            courses.append({
                "dojoId": did,
                "referenceId": dojo.reference_id,
                "name": dojo.name or dojo.id,
                "studentCount": max(int(roster_counts.get(did, 0)), int(platform_member_counts.get(did, 0))),
                "columnCount": int(col_totals.get(did, 0)),
                "publishedColumnCount": int(col_published.get(did, 0)),
                "avgPlatformSolved": avg_solved,
                "totalChallenges": len(cids),
                "hasTemplate": did in tpl_dojos,
            })

        courses.sort(key=lambda c: (c["columnCount"] > 0, c["studentCount"] > 0, c["columnCount"], c["studentCount"]), reverse=True)
        return {"success": True, "courses": courses}


@teaching_namespace.route("/gradebook")
class TeachingGradebookOverview(Resource):
    @authed_only
    def get(self):
        user, err = _require_gradebook_teacher()
        if err:
            return err
        raw_dojo = request.args.get("dojo") or request.args.get("dojoId") or request.args.get("dojoRef")
        dojo = _resolve_dojo(raw_dojo) if raw_dojo else _pick_default_teacher_dojo(user)
        if dojo is None:
            return {"success": False, "error": "Course not found"}, 404
        _user, err = _require_gradebook_teacher(dojo.dojo_id)
        if err:
            return err
        ledger = fetch_course_gradebook(db.session, dojo.dojo_id)
        return {
            "success": True,
            "dojo": _dojo_brief(dojo),
            **ledger,
        }


@teaching_namespace.route("/gradebook/students/<string:student_number>")
class TeachingGradebookStudentDetail(Resource):
    @authed_only
    def get(self, student_number):
        user, err = _require_gradebook_teacher()
        if err:
            return err
        raw_dojo = request.args.get("dojo") or request.args.get("dojoId") or request.args.get("dojoRef")
        dojo = _resolve_dojo(raw_dojo) if raw_dojo else _pick_default_teacher_dojo(user)
        if dojo is None:
            return {"success": False, "error": "Course not found"}, 404
        _user, err = _require_gradebook_teacher(dojo.dojo_id)
        if err:
            return err

        ledger = fetch_course_gradebook(db.session, dojo.dojo_id)
        sid = str(student_number or "").strip()
        student_row = next((s for s in ledger["students"] if s["studentNumber"] == sid), None)
        if student_row is None:
            return {"success": False, "error": "Student not found in course gradebook"}, 404

        published_scores: list[float] = []
        assignments: list[dict[str, Any]] = []
        flat_entries: list[dict[str, Any]] = []

        for grp in ledger["columnGroups"]:
            grp_cols: list[dict[str, Any]] = []
            for col in grp["columns"]:
                cid = col["id"]
                ent = student_row["entries"].get(cid)
                score_val = ent["score"] if ent else None
                if col["publishedToStudents"] and score_val is not None and (ent or {}).get("status") != "MISSING":
                    published_scores.append(float(score_val))
                item = {
                    "entryId": ent["id"] if ent else None,
                    "columnId": cid,
                    "columnKey": col["columnKey"],
                    "title": col["title"],
                    "minScore": col["minScore"],
                    "maxScore": col["maxScore"],
                    "publishedToStudents": col["publishedToStudents"],
                    "score": score_val,
                    "status": ent["status"] if ent else "MISSING",
                    "comment": ent["comment"] if ent else "",
                    "attentionFlag": ent["attentionFlag"] if ent else "",
                    "attentionNote": ent["attentionNote"] if ent else "",
                    "submissionFiles": ent["submissionFiles"] if ent else [],
                    "platformSnapshot": ent["platformSnapshot"] if ent else {},
                    "updatedAt": ent["updatedAt"] if ent else None,
                }
                grp_cols.append(item)
                flat_entries.append({**item, "groupKey": grp["groupKey"], "groupTitle": grp["groupTitle"]})
            assignments.append({
                "groupKey": grp["groupKey"],
                "groupTitle": grp["groupTitle"],
                "publishedToStudents": grp["publishedToStudents"],
                "columns": grp_cols,
            })

        student_summary = {
            "seqNo": student_row["seqNo"],
            "studentNumber": student_row["studentNumber"],
            "studentName": student_row["studentName"],
            "userId": student_row["userId"],
            "username": student_row["username"],
            "rosterSource": student_row["rosterSource"],
            "rosterStatus": student_row["rosterStatus"],
            "isOrphan": student_row["isOrphan"],
            "averageScore": student_row["averageScore"],
            "publishedAverageScore": round(sum(published_scores) / len(published_scores), 1) if published_scores else None,
            "platformProgress": student_row["platformProgress"],
        }
        platform_challenges = _fetch_student_platform_challenges(db.session, dojo.dojo_id, student_row["userId"])
        return {
            "success": True,
            "dojo": _dojo_brief(dojo),
            "student": student_summary,
            "assignments": assignments,
            "entries": flat_entries,
            "platformChallenges": platform_challenges,
        }


@teaching_namespace.route("/gradebook/entries")
class TeachingGradebookEntriesPatch(Resource):
    @authed_only
    def patch(self):
        user, err = _require_gradebook_teacher()
        if err:
            return err
        body = request.get_json(silent=True) or {}
        raw_dojo = body.get("dojo") or body.get("dojoId") or body.get("dojoRef")
        scoped_dojo = _resolve_dojo(raw_dojo) if raw_dojo else None
        if scoped_dojo is not None:
            _user, err = _require_gradebook_teacher(scoped_dojo.dojo_id)
            if err:
                return err

        raw_updates = body.get("updates") if isinstance(body.get("updates"), list) else (
            body.get("entries") if isinstance(body.get("entries"), list) else [body]
        )
        now = _utcnow()
        updated_payloads: list[dict[str, Any]] = []

        for upd in raw_updates:
            if not isinstance(upd, dict):
                continue
            entry_id = str(upd.get("entryId") or upd.get("id") or "").strip()
            col_id = str(upd.get("columnId") or "").strip()
            sid = str(upd.get("studentNumber") or upd.get("studentId") or "").strip()

            ent = CourseGradeEntries.query.filter_by(id=entry_id).first() if entry_id else None
            if ent is None and col_id and sid:
                ent = CourseGradeEntries.query.filter_by(column_id=col_id, student_number=sid).first()

            col = None
            if ent is not None:
                col = CourseGradeColumns.query.filter_by(id=ent.column_id).first()
                target_dojo_id = int(ent.dojo_id)
            elif col_id and sid:
                col = CourseGradeColumns.query.filter_by(id=col_id).first()
                if col is None:
                    return {"success": False, "error": f"Column not found: {col_id}"}, 404
                target_dojo_id = int(col.dojo_id)
            else:
                return {"success": False, "error": "entryId or (columnId, studentNumber) is required"}, 400

            if scoped_dojo is not None and target_dojo_id != int(scoped_dojo.dojo_id):
                return {"success": False, "error": "Entry does not belong to specified course"}, 403
            _u, perm_err = _require_gradebook_teacher(target_dojo_id)
            if perm_err:
                return perm_err

            if ent is None:
                roster = CourseRosterStudents.query.filter_by(dojo_id=target_dojo_id, student_number=sid).first()
                ent = CourseGradeEntries(
                    id=grading_id("gent"),
                    dojo_id=target_dojo_id,
                    column_id=col.id,
                    student_number=sid,
                    student_name=(roster.student_name if roster else str(upd.get("studentName") or "")),
                    user_id=roster.matched_user_id if roster else None,
                    status="CONFIRMED",
                    created_at=now,
                    updated_at=now,
                )
                db.session.add(ent)

            score_touched = "score" in upd
            if score_touched:
                raw_score = upd["score"]
                if raw_score is None or raw_score == "":
                    ent.score = None
                else:
                    try:
                        val = float(raw_score)
                    except (TypeError, ValueError):
                        return {"success": False, "error": "Invalid numeric score"}, 400
                    if col is not None:
                        val = max(0.0, min(float(col.max_score or 100.0), val))
                    ent.score = val

            if "comment" in upd and upd["comment"] is not None:
                ent.comment = str(upd["comment"])[:4000]
            if "attentionFlag" in upd and upd["attentionFlag"] is not None:
                ent.attention_flag = str(upd["attentionFlag"])[:64]
            if "attentionNote" in upd and upd["attentionNote"] is not None:
                ent.attention_note = str(upd["attentionNote"])[:1000]

            if upd.get("status"):
                explicit_status = str(upd["status"]).strip().upper()
                if explicit_status in {"MISSING", "DRAFT", "CONFIRMED"}:
                    ent.status = explicit_status
                    if explicit_status == "MISSING":
                        ent.score = None
            elif score_touched and ent.score is None:
                ent.status = "MISSING"
            else:
                ent.status = "CONFIRMED"

            ent.updated_by = user.id
            ent.updated_at = now
            updated_payloads.append(_serialize_entry(ent, col.column_key if col else ""))

        db.session.commit()
        return {"success": True, "updatedCount": len(updated_payloads), "entries": updated_payloads}


@teaching_namespace.route("/gradebook/publish")
class TeachingGradebookPublish(Resource):
    @authed_only
    def post(self):
        user, err = _require_gradebook_teacher()
        if err:
            return err
        body = request.get_json(silent=True) or {}
        raw_dojo = body.get("dojo") or body.get("dojoId") or body.get("dojoRef")
        dojo = _resolve_dojo(raw_dojo)
        if dojo is None:
            return {"success": False, "error": "Course not found"}, 404
        _user, err = _require_gradebook_teacher(dojo.dojo_id)
        if err:
            return err

        if "published" not in body:
            return {"success": False, "error": "published boolean is required"}, 400
        published = bool(body["published"])
        publish_all = bool(body.get("all"))
        col_ids = [str(x) for x in (body.get("columnIds") or []) if x]
        group_keys = [str(x) for x in (body.get("groupKeys") or []) if x]

        query = CourseGradeColumns.query.filter_by(dojo_id=dojo.dojo_id)
        if not publish_all:
            if not col_ids and not group_keys:
                return {"success": False, "error": "Specify all=true, columnIds, or groupKeys"}, 400
            all_cols = query.all()
            targets = [
                c for c in all_cols
                if c.id in col_ids or (c.group_key in group_keys) or (c.column_key in group_keys)
            ]
        else:
            targets = query.all()

        now = _utcnow()
        for col in targets:
            col.published_to_students = published
            col.published_at = now if published else None
            col.updated_at = now

        db.session.commit()
        return {
            "success": True,
            "dojoId": int(dojo.dojo_id),
            "published": published,
            "updatedCount": len(targets),
            "columns": [
                {
                    "id": c.id,
                    "columnKey": c.column_key,
                    "groupKey": c.group_key,
                    "publishedToStudents": bool(c.published_to_students),
                    "publishedAt": _iso_utc(c.published_at),
                }
                for c in targets
            ],
        }


@teaching_namespace.route("/gradebook/import-roster")
class TeachingGradebookImportRoster(Resource):
    @authed_only
    def post(self):
        user, err = _require_gradebook_teacher()
        if err:
            return err
        raw_dojo = (
            request.form.get("dojo")
            or request.form.get("dojoId")
            or request.form.get("dojoRef")
            or request.args.get("dojo")
        )
        dojo = _resolve_dojo(raw_dojo)
        if dojo is None:
            return {"success": False, "error": "Course not found"}, 404
        _user, err = _require_gradebook_teacher(dojo.dojo_id)
        if err:
            return err

        uploaded = request.files.get("file")
        if uploaded is None or not uploaded.filename:
            return {"success": False, "error": "file is required"}, 400
        filename = uploaded.filename
        suffix = pathlib.Path(filename).suffix.lower()
        if suffix not in SPREADSHEET_SUFFIXES:
            return {"success": False, "error": "仅支持导入 .xls / .xlsx / .csv 名单或成绩模板"}, 415
        raw = uploaded.read()
        if not raw:
            return {"success": False, "error": "上传文件为空"}, 400

        parsed = parse_gradebook(raw, filename)
        public_students = [
            {"seq": s["seq"], "studentId": s["studentId"], "name": s["name"]}
            for s in parsed.get("students", [])
        ]
        now = _utcnow()
        tpl = GradingGradebookTemplates(
            id=grading_id("gbk"),
            dojo_id=dojo.dojo_id,
            filename=filename[:256],
            file_format=parsed["format"],
            raw_sha256=hashlib.sha256(raw).hexdigest(),
            raw_content_b64=base64.b64encode(raw).decode("ascii"),
            parsed_meta_json={
                "courseMeta": parsed.get("courseMeta") or {},
                "pageHeaderRows": parsed.get("pageHeaderRows") or [],
                "studentCount": len(public_students),
                "availableScoreSlots": parsed.get("availableScoreSlots") or [dict(s) for s in DEFAULT_DUAL_TRACK_SLOTS],
            },
            roster_json=public_students,
            column_mapping_json={"slots": [dict(s) for s in DEFAULT_DUAL_TRACK_SLOTS]},
            created_by=user.id,
            created_at=now,
            updated_at=now,
        )
        db.session.add(tpl)

        platform_roster = fetch_platform_student_roster(db.session, dojo.dojo_id)
        existing_roster = {
            r.student_number: r
            for r in CourseRosterStudents.query.filter_by(dojo_id=dojo.dojo_id).all()
        }
        matched_count = 0
        matched_uid_by_sid: dict[str, int] = {}

        for stu in public_students:
            sid = str(stu["studentId"]).strip()[:64]
            sname = str(stu["name"]).strip()[:128]
            plat = platform_roster.get(sid)
            uid = int(plat["userId"]) if plat else None
            if uid is not None:
                matched_count += 1
                matched_uid_by_sid[sid] = uid
            row = existing_roster.get(sid)
            if row is None:
                row = CourseRosterStudents(
                    dojo_id=dojo.dojo_id,
                    seq_no=int(stu["seq"]),
                    student_number=sid,
                    student_name=sname,
                    matched_user_id=uid,
                    roster_source="GRADEBOOK_IMPORT",
                    extra_meta_json={},
                    created_at=now,
                    updated_at=now,
                )
                db.session.add(row)
                existing_roster[sid] = row
            else:
                row.seq_no = int(stu["seq"])
                if sname:
                    row.student_name = sname
                if uid is not None:
                    row.matched_user_id = uid
                row.roster_source = "GRADEBOOK_IMPORT"
                row.updated_at = now

        if matched_uid_by_sid:
            entries_to_backfill = CourseGradeEntries.query.filter(
                CourseGradeEntries.dojo_id == dojo.dojo_id,
                CourseGradeEntries.student_number.in_(list(matched_uid_by_sid.keys())),
            ).all()
            for ent in entries_to_backfill:
                if ent.user_id is None:
                    ent.user_id = matched_uid_by_sid[ent.student_number]

        db.session.commit()
        return {
            "success": True,
            "dojoId": int(dojo.dojo_id),
            "gradebookId": tpl.id,
            "filename": tpl.filename,
            "format": tpl.file_format,
            "studentCount": len(public_students),
            "matchedPlatformCount": matched_count,
            "courseMeta": parsed.get("courseMeta") or {},
        }


def _load_artifact_revision_for_teacher(user, artifact_id: str, revision_num: int | None):
    artifact = TeachingArtifacts.query.filter_by(id=artifact_id).first()
    if artifact is None:
        return None, None, ({"success": False, "error": "Artifact not found"}, 404)
    is_admin = getattr(user, "type", None) == "admin"
    is_owner = artifact.owner_id == user.id
    is_dojo_admin = (
        artifact.dojo_id is not None
        and DojoAdmins.query.filter_by(dojo_id=artifact.dojo_id, user_id=user.id).first() is not None
    )
    if not (is_admin or is_owner or is_dojo_admin):
        return None, None, ({"success": False, "error": "Forbidden"}, 403)
    target_rev = int(revision_num) if revision_num is not None else int(artifact.current_revision or 1)
    rev = TeachingArtifactRevisions.query.filter_by(artifact_id=artifact.id, revision=target_rev).first()
    if rev is None:
        return None, None, ({"success": False, "error": "Artifact revision not found"}, 404)
    return artifact, rev, None


@teaching_namespace.route("/gradebook/export")
class TeachingGradebookExport(Resource):
    @authed_only
    def get(self):
        user, err = _require_gradebook_teacher()
        if err:
            return err

        fmt = str(request.args.get("format") or "xlsx").strip().lower()
        artifact_id = str(request.args.get("artifactId") or "").strip()
        revision_raw = request.args.get("revision", type=int)
        fill_summary = str(request.args.get("fillSummary") or request.args.get("fill_summary") or "0").lower() in {"1", "true", "yes"}
        include_comments = str(request.args.get("includeComments") or request.args.get("include_comments") or "1").lower() not in {"0", "false", "no"}

        dojo_id: int | None = None
        course_name = ""
        gradebook_id: str | None = None

        if artifact_id:
            artifact, rev, art_err = _load_artifact_revision_for_teacher(user, artifact_id, revision_raw)
            if art_err:
                return art_err
            content = rev.content if isinstance(rev.content, dict) else {}
            columns = content.get("columns") if isinstance(content.get("columns"), list) else []
            rows = content.get("rows") if isinstance(content.get("rows"), list) else []
            req_dojo = request.args.get("dojo") or request.args.get("dojoId") or request.args.get("dojoRef")
            if req_dojo:
                dojo = _resolve_dojo(req_dojo)
                if dojo is None:
                    return {"success": False, "error": "Course not found"}, 404
            else:
                raw_dojo = content.get("dojoId") or content.get("dojoRef") or artifact.dojo_id
                dojo = _resolve_dojo(raw_dojo)
            dojo_id = int(dojo.dojo_id) if dojo is not None else (int(artifact.dojo_id) if artifact.dojo_id else None)
            if dojo_id is not None:
                _u, err = _require_gradebook_teacher(dojo_id)
                if err:
                    return err
            course_name = str(content.get("dojoName") or (dojo.name if dojo else artifact.title) or "")
            gradebook_id = str(content.get("gradebookId") or "").strip() or None
        else:
            raw_dojo = request.args.get("dojo") or request.args.get("dojoId") or request.args.get("dojoRef")
            dojo = _resolve_dojo(raw_dojo) if raw_dojo else _pick_default_teacher_dojo(user)
            if dojo is None:
                return {"success": False, "error": "Course not found"}, 404
            _user, err = _require_gradebook_teacher(dojo.dojo_id)
            if err:
                return err
            dojo_id = int(dojo.dojo_id)
            course_name = dojo.name or dojo.id
            ledger = fetch_course_gradebook(db.session, dojo_id)
            columns = ledger["columns"]
            rows = ledger["students"]

        if fmt == "xls":
            tpl = None
            if gradebook_id:
                tpl = GradingGradebookTemplates.query.filter_by(id=gradebook_id).first()
                if tpl is not None:
                    if dojo_id is not None and int(tpl.dojo_id) != int(dojo_id):
                        return {"success": False, "error": "Gradebook template does not belong to specified course"}, 403
                    _u, tpl_err = _require_gradebook_teacher(tpl.dojo_id)
                    if tpl_err:
                        return tpl_err
            if tpl is None and dojo_id is not None:
                tpl = (
                    GradingGradebookTemplates.query.filter_by(dojo_id=dojo_id)
                    .order_by(GradingGradebookTemplates.created_at.desc())
                    .first()
                )
            if tpl is not None and tpl.file_format == "excel_html" and tpl.raw_content_b64:
                raw_tpl = base64.b64decode(tpl.raw_content_b64)
                out = writeback_qdb_from_ledger(raw_tpl, columns, rows, fill_summary=fill_summary)
                return send_file(
                    io.BytesIO(out),
                    mimetype="application/vnd.ms-excel",
                    as_attachment=True,
                    download_name="qdb-graded.xls",
                )
            out = export_ledger_xlsx(columns, rows, course_name=course_name)
            return send_file(
                io.BytesIO(out),
                mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                as_attachment=True,
                download_name="gradebook.xlsx",
            )

        if fmt == "csv":
            out = export_ledger_csv(columns, rows, include_comments=include_comments)
            return send_file(
                io.BytesIO(out),
                mimetype="text/csv; charset=utf-8",
                as_attachment=True,
                download_name="gradebook.csv",
            )

        out = export_ledger_xlsx(columns, rows, course_name=course_name)
        return send_file(
            io.BytesIO(out),
            mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            as_attachment=True,
            download_name="gradebook.xlsx",
        )


@teaching_namespace.route("/gradebook/commit-artifact")
class TeachingGradebookCommitArtifact(Resource):
    @authed_only
    def post(self):
        user, err = _require_gradebook_teacher()
        if err:
            return err
        body = request.get_json(silent=True) or {}
        artifact_id = str(body.get("artifactId") or "").strip()
        if not artifact_id:
            return {"success": False, "error": "artifactId is required"}, 400
        revision_raw = body.get("revision")
        revision_num = int(revision_raw) if revision_raw is not None else None

        artifact, rev, art_err = _load_artifact_revision_for_teacher(user, artifact_id, revision_num)
        if art_err:
            return art_err
        content = dict(rev.content) if isinstance(rev.content, dict) else {}

        raw_dojo = body.get("dojo") or body.get("dojoId") or body.get("dojoRef") or content.get("dojoId") or content.get("dojoRef") or artifact.dojo_id
        dojo = _resolve_dojo(raw_dojo)
        if dojo is None:
            return {"success": False, "error": "Target course not found"}, 404
        _user, err = _require_gradebook_teacher(dojo.dojo_id)
        if err:
            return err

        summary = commit_grade_sheet_to_ledger(
            db.session,
            dojo_id=dojo.dojo_id,
            sheet_data=content,
            artifact_id=artifact.id,
            revision_id=rev.id,
            updated_by=user.id,
        )
        now = _utcnow()
        content["savedToGradebook"] = True
        content["savedAt"] = _iso_utc(now)
        content["dojoId"] = int(dojo.dojo_id)
        content["dojoRef"] = dojo.reference_id
        content["dojoName"] = dojo.name or dojo.id
        content["publishedToStudents"] = bool(summary["publishedColumnCount"] > 0 and summary["publishedColumnCount"] == summary["columnsUpserted"])
        rev.content = content
        flag_modified(rev, "content")
        if artifact.dojo_id is None:
            artifact.dojo_id = dojo.dojo_id
        artifact.updated = now
        db.session.commit()
        return {
            "success": True,
            "artifactId": artifact.id,
            "revision": int(rev.revision),
            "savedToGradebook": True,
            "dojoId": int(dojo.dojo_id),
            "dojoRef": dojo.reference_id,
            **summary,
        }


@teaching_namespace.route("/grading/uploads/stage")
class TeachingGradingUploadStage(Resource):
    @authed_only
    def post(self):
        user, err = _require_gradebook_teacher()
        if err:
            return err
        raw_dojo = request.form.get("dojoId") or request.form.get("dojo") or request.form.get("dojoRef")
        dojo = _resolve_dojo(raw_dojo) if raw_dojo else None
        if dojo is not None:
            _user, err = _require_gradebook_teacher(dojo.dojo_id)
            if err:
                return err

        uploaded = request.files.get("file")
        if uploaded is None or not uploaded.filename:
            return {"success": False, "error": "file is required"}, 400
        original_filename = str(uploaded.filename).strip()
        lower_name = original_filename.lower()
        is_targz = lower_name.endswith(".tar.gz")
        suffix = ".tar.gz" if is_targz else pathlib.Path(lower_name).suffix.lower()
        if not is_targz and suffix not in STAGE_ALLOWED_SUFFIXES:
            return {"success": False, "error": "仅支持上传 .zip / .tar.gz / .tgz / .7z / .rar / .xls / .xlsx / .csv 文件"}, 415

        storage_root = pathlib.Path(config.AGENT_RUNTIME_STORAGE_ROOT)
        staged_dir = storage_root / "grading_staged" / str(user.id)
        staged_dir.mkdir(mode=0o700, parents=True, exist_ok=True)

        safe_leaf = _safe_material_filename(original_filename)
        fd, tmp_name = tempfile.mkstemp(prefix="stage-", suffix=".upload", dir=str(staged_dir))
        tmp_path = pathlib.Path(tmp_name)
        hasher = hashlib.sha256()
        total_size = 0

        try:
            with os.fdopen(fd, "wb") as handle:
                while True:
                    chunk = uploaded.stream.read(256 * 1024)
                    if not chunk:
                        break
                    total_size += len(chunk)
                    if total_size > MAX_STAGED_UPLOAD_BYTES:
                        raise StagedUploadError("文件超过 512 MB 上传上限。", status=413, code="UPLOAD_TOO_LARGE")
                    hasher.update(chunk)
                    handle.write(chunk)
            if total_size == 0:
                raise StagedUploadError("上传的文件为空。", status=400, code="EMPTY_UPLOAD")

            digest = hasher.hexdigest()
            dojo_id = int(dojo.dojo_id) if dojo is not None else None
            scope_key = str(dojo_id) if dojo_id is not None else "global"
            stored_name = f"{scope_key}-{digest[:16]}-{safe_leaf}"
            dest_path = staged_dir / stored_name
            os.chmod(tmp_path, 0o600)
            tmp_path.replace(dest_path)
            tmp_path = None

            try:
                scan = fast_scan_staged_upload(dest_path, original_filename)
            except StagedUploadError:
                dest_path.unlink(missing_ok=True)
                raise

            storage_key = f"grading_staged/{user.id}/{stored_name}"
            existing = TeachingMaterials.query.filter(
                TeachingMaterials.owner_id == user.id,
                TeachingMaterials.dojo_id == dojo_id,
                TeachingMaterials.sha256 == digest,
            ).first()

            meta_patch = {
                "gradingUploadKind": scan["kind"],
                "stagedPath": str(dest_path),
                "scanSummary": scan,
                "originalFilename": original_filename,
            }
            if existing is not None:
                merged_meta = dict(existing.metadata_json or {})
                merged_meta.update(meta_patch)
                existing.metadata_json = merged_meta
                flag_modified(existing, "metadata_json")
                existing.status = "READY"
                existing.size = total_size
                existing.updated = _utcnow()
                material = existing
            else:
                material = TeachingMaterials(
                    owner_id=user.id,
                    dojo_id=dojo_id,
                    title=original_filename[:240],
                    filename=safe_leaf,
                    mime_type=uploaded.mimetype or "application/octet-stream",
                    size=total_size,
                    sha256=digest,
                    storage_key=storage_key,
                    status="READY",
                    metadata_json=meta_patch,
                )
                db.session.add(material)
            db.session.commit()

            return {
                "success": True,
                "materialId": material.id,
                "kind": scan["kind"],
                "filename": original_filename,
                "size": total_size,
                "sha256": digest,
                "summaryLabel": scan["summaryLabel"],
                "studentCount": int(scan["studentCount"]),
                "unitCount": int(scan["unitCount"]),
                "inferredAssignmentKey": scan["inferredAssignmentKey"],
                "rosterPreview": scan["rosterPreview"],
            }
        except StagedUploadError as exc:
            if tmp_path is not None:
                tmp_path.unlink(missing_ok=True)
            db.session.rollback()
            return {"success": False, "error": str(exc), "errorCode": exc.code}, exc.status
        except Exception:
            if tmp_path is not None:
                tmp_path.unlink(missing_ok=True)
            db.session.rollback()
            raise
