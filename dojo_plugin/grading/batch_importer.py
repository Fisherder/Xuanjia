from __future__ import annotations

import pathlib
import re
from typing import Any, Callable

from .archive_extractor import extract_course_zip_archive
from .gradebook_roundtrip import parse_gradebook
from .models import fetch_correct_submissions_map, fetch_platform_student_roster, fetch_student_platform_evidence
from .rubric_dsl import score_dual_track


ASSIGNMENT_CHALLENGE_MAP = {
    "lab1": 1459,
    "lab2": 1507,
    "lab3": 1526,
    "lab4": 1530,
    "lab5": 1527,
    "lab6": 1528,
    "lab7": 1529,
    "hw1": 1508,
    "hw2": 1518,
    "hw3": 1519,
}
NAME_STRIP_RE = re.compile(r"[\s·•・．.·\-_]+")


def normalize_student_name(name: str) -> str:
    return NAME_STRIP_RE.sub("", str(name or "").strip())


def resolve_challenge_id(assignment_key: str, explicit_challenge_id: int | None = None) -> int | None:
    if explicit_challenge_id is not None:
        return int(explicit_challenge_id)
    return ASSIGNMENT_CHALLENGE_MAP.get(str(assignment_key or "").strip().lower())


def _resolve_identity(
    sid: str,
    sname: str,
    roster_by_sid: dict[str, dict],
    roster_by_name: dict[str, dict],
    platform_by_sid: dict[str, dict],
) -> tuple[str, int | None, str]:
    in_roster = sid in roster_by_sid
    if not in_roster and sname:
        norm = normalize_student_name(sname)
        if norm in roster_by_name:
            sid = roster_by_name[norm]["studentId"]
            in_roster = True
    roster_status = "IN_ROSTER" if in_roster else "ROSTER_UNMATCHED_ORPHAN"

    platform_rec = platform_by_sid.get(sid)
    if platform_rec is not None:
        return roster_status, int(platform_rec["userId"]), "EXACT_SID"
    return roster_status, None, "UNMATCHED_PLATFORM"


def fuse_and_grade_batch(
    *,
    assignment_key: str,
    archive_source: bytes | str | pathlib.Path,
    dojo_id: int = 3839952,
    challenge_id: int | None = None,
    gradebook_bytes: bytes | None = None,
    gradebook_filename: str = "qdb.xls",
    db_session=None,
    platform_roster_override: dict[str, dict] | None = None,
    platform_solved_override: dict[int, dict] | None = None,
    ai_scorer: Callable[[dict[str, Any], dict[str, Any]], dict[str, Any]] | None = None,
    base_weight: float = 0.6,
    thinking_weight: float = 0.4,
    rar_runner=None,
) -> dict[str, Any]:
    """Fuse offline student ZIP + qdb.xls roster + real platform submissions/evidence and run dual-track grading."""
    resolved_cid = resolve_challenge_id(assignment_key, challenge_id)
    extracted = extract_course_zip_archive(archive_source, assignment_key=assignment_key, rar_runner=rar_runner)

    parsed_gb = parse_gradebook(gradebook_bytes, gradebook_filename) if gradebook_bytes else None
    roster_students = parsed_gb.get("students", []) if parsed_gb else []
    roster_by_sid = {s["studentId"]: s for s in roster_students}
    roster_by_name = {normalize_student_name(s["name"]): s for s in roster_students if s.get("name")}

    if platform_roster_override is not None:
        platform_by_sid = platform_roster_override
    elif db_session is not None:
        platform_by_sid = fetch_platform_student_roster(db_session, dojo_id)
    else:
        platform_by_sid = {}

    if platform_solved_override is not None:
        solved_map = platform_solved_override
    elif db_session is not None and resolved_cid is not None:
        solved_map = fetch_correct_submissions_map(db_session, resolved_cid)
    else:
        solved_map = {}

    items: list[dict[str, Any]] = []
    seen_roster_sids: set[str] = set()
    trap_summary: dict[str, int] = {}

    for unit in extracted["units"]:
        sid = unit["studentId"]
        sname = unit["studentName"]
        roster_status, user_id, match_conf = _resolve_identity(sid, sname, roster_by_sid, roster_by_name, platform_by_sid)
        if roster_status == "IN_ROSTER":
            seen_roster_sids.add(sid)

        plat_evidence: dict[str, Any] = {
            "platformSolved": False,
            "correctSubmissions": 0,
            "evidenceEventCount": 0,
            "assessments": [],
        }
        if user_id is not None:
            if db_session is not None and resolved_cid is not None:
                plat_evidence = fetch_student_platform_evidence(db_session, user_id, resolved_cid)
            elif user_id in solved_map:
                plat_evidence = {
                    "userId": user_id,
                    "challengeId": resolved_cid,
                    "platformSolved": bool(solved_map[user_id].get("solved")),
                    "correctSubmissions": int(solved_map[user_id].get("correctCount") or 0),
                    "evidenceEventCount": 0,
                    "assessments": [],
                }

        ai_hint = ai_scorer(unit, plat_evidence) if ai_scorer is not None else {}
        thinking_adv = bool(
            assignment_key == "lab3"
            and any(kw in unit["redactedText"].lower() for kw in ("winexec", "notepad", "jmp esp", "opcode2"))
        )
        has_diagrams = unit["totalImagesCount"] >= 10 or any(k in unit["redactedText"] for k in ("流程图", "原理图", "栈帧"))
        has_debug = any(k in unit["redactedText"].lower() for k in ("ollydbg", "gdb", "asan", "报错", "调试", "踩坑", "补码"))

        dual = score_dual_track(
            assignment_key=assignment_key,
            preflight_flag=unit["preflightFlag"],
            base_submitted=unit["fileCount"] > 0,
            base_metrics={
                "wordCount": unit["wordCount"],
                "imageCount": unit["totalImagesCount"],
                "hasCode": unit["hasCode"],
                "hasDiagrams": has_diagrams,
                "hasDebugNotes": has_debug,
            },
            base_ai_delta=ai_hint.get("baseAiDelta"),
            thinking_submitted=unit["thinkingSubmitted"],
            platform_solved=bool(plat_evidence.get("platformSolved")),
            thinking_advanced_done=thinking_adv,
            thinking_ai_score=ai_hint.get("thinkingAiScore"),
            claimed_platform_pass=unit["claimedPlatformPass"],
            flag_verified=bool(plat_evidence.get("platformSolved")),
            base_weight=base_weight,
            thinking_weight=thinking_weight,
        )

        if unit["preflightFlag"] != "OK":
            trap_summary[unit["preflightFlag"]] = trap_summary.get(unit["preflightFlag"], 0) + 1
        for fl in dual["flags"]:
            trap_summary[fl] = trap_summary.get(fl, 0) + 1

        summary_text = ai_hint.get("summary") or (
            f"基础题 {dual['base']['score']}分({dual['base']['tier']}档, {unit['wordCount']}字/{unit['totalImagesCount']}图)；"
            f"思考题 {dual['thinking']['score']}分({'平台已验' if dual['thinking']['platformVerified'] else dual['thinking']['status']})"
        )
        items.append({
            "studentId": sid,
            "studentName": roster_by_sid.get(sid, {}).get("name") or sname,
            "matchedUserId": user_id,
            "identityMatchConfidence": match_conf,
            "rosterStatus": roster_status,
            "preflightFlag": unit["preflightFlag"],
            "baseScore": dual["base"]["score"],
            "baseStatus": dual["base"]["status"],
            "baseTier": dual["base"]["tier"],
            "thinkingScore": dual["thinking"]["score"],
            "thinkingStatus": dual["thinking"]["status"],
            "platformVerified": dual["thinking"]["platformVerified"],
            "weightedTotal": dual["weightedTotal"],
            "flags": dual["flags"],
            "needsTeacherReview": dual["needsTeacherReview"] or roster_status != "IN_ROSTER",
            "aiSummary": summary_text,
            "extractedManifest": {
                "fileCount": unit["fileCount"],
                "wordCount": unit["wordCount"],
                "totalImagesCount": unit["totalImagesCount"],
                "hasCode": unit["hasCode"],
                "flagFingerprints": unit["flagFingerprints"],
                "parseEngines": unit["parseEngines"],
                "unpackStats": unit["unpackStats"],
            },
            "platformEvidence": plat_evidence,
        })

    for stu in roster_students:
        sid = stu["studentId"]
        if sid in seen_roster_sids:
            continue
        plat_rec = platform_by_sid.get(sid)
        uid = int(plat_rec["userId"]) if plat_rec else None
        plat_solved = bool(uid is not None and (solved_map.get(uid) or {}).get("solved"))
        dual = score_dual_track(
            assignment_key=assignment_key,
            preflight_flag="ABSENT",
            base_submitted=False,
            thinking_submitted=False,
            platform_solved=plat_solved,
            base_weight=base_weight,
            thinking_weight=thinking_weight,
        )
        trap_summary["ABSENT"] = trap_summary.get("ABSENT", 0) + 1
        items.append({
            "studentId": sid,
            "studentName": stu["name"],
            "matchedUserId": uid,
            "identityMatchConfidence": "EXACT_SID" if uid else "UNMATCHED_PLATFORM",
            "rosterStatus": "IN_ROSTER_ABSENT",
            "preflightFlag": "ABSENT",
            "baseScore": 0.0,
            "baseStatus": "ABSENT",
            "baseTier": "N/A",
            "thinkingScore": dual["thinking"]["score"],
            "thinkingStatus": dual["thinking"]["status"],
            "platformVerified": plat_solved,
            "weightedTotal": dual["weightedTotal"],
            "flags": ["ABSENT"],
            "needsTeacherReview": True,
            "aiSummary": "离线包缺交" + ("（平台已有通关记录）" if plat_solved else "，待教师核实"),
            "extractedManifest": {"fileCount": 0},
            "platformEvidence": {"platformSolved": plat_solved},
        })

    orphans = [it for it in items if it["rosterStatus"] == "ROSTER_UNMATCHED_ORPHAN"]
    graded_base = [it["baseScore"] for it in items if it["baseStatus"] == "GRADED"]
    graded_think = [it["thinkingScore"] for it in items if it["rosterStatus"] != "IN_ROSTER_ABSENT"]

    return {
        "assignmentKey": assignment_key,
        "dojoId": dojo_id,
        "challengeId": resolved_cid,
        "archiveSha256": extracted["archiveSha256"],
        "archiveSizeBytes": extracted["archiveSizeBytes"],
        "stats": {
            "submittedUnits": extracted["unitCount"],
            "rosterMatched": len(seen_roster_sids),
            "rosterTotal": len(roster_students),
            "absentCount": len(roster_students) - len(seen_roster_sids),
            "orphanCount": len(orphans),
            "avgBaseScore": round(sum(graded_base) / len(graded_base), 2) if graded_base else 0.0,
            "avgThinkingScore": round(sum(graded_think) / len(graded_think), 2) if graded_think else 0.0,
            "traps": trap_summary,
        },
        "items": items,
        "orphans": orphans,
    }


def build_gradebook_score_map(batches_by_assignment: dict[str, list[dict[str, Any]]]) -> tuple[dict[str, dict[str, dict[str, float | None]]], dict[str, dict[str, Any]]]:
    score_map: dict[str, dict[str, dict[str, float | None]]] = {}
    details_map: dict[str, dict[str, Any]] = {}
    for akey, items in batches_by_assignment.items():
        for it in items:
            sid = str(it["studentId"])
            is_absent = it.get("rosterStatus") == "IN_ROSTER_ABSENT" or it.get("baseStatus") == "ABSENT" or it.get("preflightFlag") == "ABSENT"
            base_val = None if is_absent else (float(it["baseScore"]) if it.get("baseScore") is not None else None)
            think_raw = it.get("thinkingScore")
            think_val = (
                (float(think_raw) if (it.get("platformVerified") and think_raw is not None and float(think_raw) > 0) else None)
                if is_absent
                else (float(think_raw) if think_raw is not None else 0.0)
            )
            score_map.setdefault(sid, {})[akey] = {
                "base": base_val,
                "thinking": think_val,
            }
            details_map.setdefault(sid, {})[akey] = {
                "platformVerified": bool(it.get("platformVerified")),
                "preflightFlag": it.get("preflightFlag", "OK"),
                "aiSummary": it.get("aiSummary", ""),
            }
    return score_map, details_map
