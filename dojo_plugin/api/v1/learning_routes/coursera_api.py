from __future__ import annotations

import datetime
import hashlib
import json
import re
from urllib.parse import quote

from flask import abort, request
from flask_restx import Resource
from sqlalchemy import func, or_, text

from CTFd.models import Solves, Users, db
from CTFd.utils.decorators import authed_only
from CTFd.utils.user import get_current_user

from ....learning.evidence import redact_text, scrub_payload
from ....learning.exercise_modes import is_supported_exercise
from ....models import (
    DojoAdmins,
    DojoChallenges,
    DojoModules,
    DojoResources,
    DojoUsers,
    Dojos,
    LearningEvidenceEvents,
    LearningItemProgress,
    LearningWeeklyGoals,
    LessonAnchorDiscussions,
    LessonCheckpointResponses,
    LessonCheckpoints,
    StudentCourseNotes,
)
from ....product.preview_guard import is_preview_student_active, preview_write_payload
from ....utils import get_current_container
from ....utils.redis_pool import get_redis, singleflight_swr
from ._namespace import learning_namespace

_VALID_ITEM_TYPES = frozenset({"resource", "slide", "simulation", "checkpoint", "challenge", "coding", "debate", "rainier"})
_VALID_STATUSES = frozenset({"NOT_STARTED", "IN_PROGRESS", "COMPLETED", "MASTERED"})
_RESUME_CACHE_TTL = 10
_RES_CANONICAL_RE = re.compile(r"^res-(\d+)$")
_RES_LEGACY_RE = re.compile(r"^resource-(\d+)$")


def _canonical_resource_id(res) -> str:
    return str(getattr(res, "id", None) or f"res-{res.resource_index}")


def _resolve_module_resource(dojo_id: int, module_index: int, raw_item_id: str):
    item_id = str(raw_item_id or "").strip()
    if not item_id:
        return None, item_id
    try:
        resources = (
            DojoResources.query.filter_by(dojo_id=dojo_id, module_index=module_index)
            .order_by(DojoResources.resource_index)
            .all()
        )
    except Exception:
        resources = []

    for res in resources:
        if _canonical_resource_id(res) == item_id:
            return res, _canonical_resource_id(res)

    canon_match = _RES_CANONICAL_RE.match(item_id)
    if canon_match:
        target_idx = int(canon_match.group(1))
        for res in resources:
            if int(getattr(res, "resource_index", -1)) == target_idx:
                return res, _canonical_resource_id(res)
        return None, item_id

    legacy_match = _RES_LEGACY_RE.match(item_id)
    if legacy_match:
        pos_1based = int(legacy_match.group(1))
        non_header = [res for res in resources if getattr(res, "type", None) != "header"]
        if 1 <= pos_1based <= len(non_header):
            res = non_header[pos_1based - 1]
            return res, _canonical_resource_id(res)
        fallback_idx = max(0, pos_1based - 1)
        for res in resources:
            if int(getattr(res, "resource_index", -1)) == fallback_idx:
                return res, _canonical_resource_id(res)
        return None, f"res-{fallback_idx}"

    return None, item_id

_SPOILER_PATTERNS = (
    re.compile(r"pwn\.college\{[^}\r\n]{2,}\}", re.IGNORECASE),
    re.compile(r"\b(?:flag|ctf)\{[^}\r\n]{4,}\}", re.IGNORECASE),
    re.compile(r"(?:from\s+pwn\s+import|import\s+pwntools).*?(?:sendline|interactive|remote\s*\()", re.IGNORECASE | re.DOTALL),
    re.compile(r"(?:\\x[0-9a-f]{2}){12,}", re.IGNORECASE),
)


def _resume_cache_key(user_id: int) -> str:
    return f"xj:resume:{int(user_id)}"


def _invalidate_resume_cache(user_id: int) -> None:
    try:
        get_redis(decode_responses=True).delete(_resume_cache_key(user_id))
    except Exception:
        pass


def _parse_json_or_beacon() -> dict:
    parsed = request.get_json(silent=True)
    if isinstance(parsed, dict):
        return parsed
    raw = request.get_data(as_text=True) or ""
    if not raw.strip():
        return {}
    try:
        loaded = json.loads(raw)
        return loaded if isinstance(loaded, dict) else {}
    except ValueError:
        return {}


def _resolve_dojo(ref_or_id, user=None, *, require_viewable: bool = True):
    if ref_or_id is None or str(ref_or_id).strip() == "":
        return None
    raw = str(ref_or_id).strip()
    dojo = None
    if raw.lstrip("-").isdigit():
        dojo = Dojos.query.filter_by(dojo_id=int(raw)).first()
    if dojo is None:
        dojo = Dojos.from_id(raw).first()
    if dojo is None:
        dojo = Dojos.query.filter_by(id=raw).first()
    if dojo is None:
        return None
    if not require_viewable or user is None:
        return dojo
    if getattr(user, "type", None) == "admin" or dojo.is_admin(user):
        return dojo
    if dojo.official or ((dojo.data or {}).get("type") == "public" and not dojo.password):
        return dojo
    member = DojoUsers.query.filter_by(dojo_id=dojo.dojo_id, user_id=user.id).first()
    return dojo if member is not None else None


def _iso(dt: datetime.datetime | None) -> str | None:
    if dt is None:
        return None
    return dt.isoformat() + ("Z" if dt.tzinfo is None else "")


def _contains_spoiler(text_value: str) -> bool:
    raw = str(text_value or "")
    return any(pattern.search(raw) for pattern in _SPOILER_PATTERNS)


def _sm2_step(ease_factor: float, interval_days: int, repetitions: int, quality: int) -> tuple[float, int, int]:
    q = max(0, min(5, int(quality)))
    ef = float(ease_factor or 2.5)
    reps = max(0, int(repetitions or 0))
    interval = max(0, int(interval_days or 0))
    if q < 3:
        reps = 0
        interval = 1
    else:
        if reps == 0:
            interval = 1
        elif reps == 1:
            interval = 6
        else:
            interval = max(1, round(interval * ef))
        reps += 1
    ef = max(1.3, round(ef + (0.1 - (5 - q) * (0.08 + (5 - q) * 0.02)), 3))
    return ef, interval, reps


def _build_resume_state(user) -> dict:
    recent = (
        LearningItemProgress.query.filter_by(user_id=user.id)
        .order_by(LearningItemProgress.last_accessed_at.desc())
        .first()
    )
    active_course = None
    next_item = None
    if recent is not None:
        dojo = Dojos.query.filter_by(dojo_id=recent.dojo_id).first()
        module = (
            DojoModules.query.filter_by(dojo_id=recent.dojo_id, module_index=recent.module_index).first()
            if dojo is not None
            else None
        )
        dojo_ref = dojo.reference_id if dojo is not None else str(recent.dojo_id)
        module_id = module.id if module is not None else str(recent.module_index)
        dojo_name = (dojo.name if dojo else "") or dojo_ref
        item_title = None
        resolved_item_id = str(recent.item_id or "")
        if recent.item_type in ("challenge", "coding", "rainier", "simulation"):
            challenge = DojoChallenges.query.filter_by(
                dojo_id=recent.dojo_id,
                module_index=recent.module_index,
                id=resolved_item_id,
            ).first()
            if challenge is not None and challenge.name:
                item_title = challenge.name
        elif recent.item_type in ("resource", "slide"):
            resource, resolved_item_id = _resolve_module_resource(
                recent.dojo_id,
                recent.module_index,
                resolved_item_id,
            )
            if resource is not None and getattr(resource, "name", None):
                item_title = resource.name
        active_course = {
            "dojoId": recent.dojo_id,
            "dojoRef": dojo_ref,
            "name": dojo_name,
            "title": dojo_name,
        }
        next_item = {
            "dojoRef": dojo_ref,
            "moduleId": module_id,
            "moduleIndex": recent.module_index,
            "moduleName": module.name if module else None,
            "itemType": recent.item_type,
            "itemId": resolved_item_id,
            "title": item_title or f"{module.name if module else module_id} · {resolved_item_id}",
            "status": recent.status,
            "progressPct": int(recent.progress_pct or 0),
            "estMinutes": 15,
            "resumeCursor": recent.resume_cursor_json or {},
            "href": f"/learn/{quote(str(dojo_ref))}/{quote(str(module_id))}/{quote(str(recent.item_type))}/{quote(str(resolved_item_id))}",
            "lastAccessedAt": _iso(recent.last_accessed_at),
        }

    active_runtime = {"running": False, "challengeId": None, "expiresAt": None, "serviceHref": None}
    try:
        container = get_current_container(user)
        if container is not None and getattr(container, "status", None) == "running":
            labels = container.labels or {}
            active_runtime = {
                "running": True,
                "challengeId": labels.get("dojo.challenge_id"),
                "expiresAt": labels.get("dojo.expires_at"),
                "serviceHref": "/workspace",
            }
    except Exception:
        pass

    goal = (
        LearningWeeklyGoals.query.filter(
            LearningWeeklyGoals.user_id == user.id,
            LearningWeeklyGoals.dojo_id.is_(None),
        ).first()
        or LearningWeeklyGoals.query.filter_by(user_id=user.id).first()
    )
    week_ago = datetime.datetime.utcnow() - datetime.timedelta(days=7)
    sec_done = (
        db.session.query(func.coalesce(func.sum(LearningItemProgress.time_spent_sec), 0))
        .filter(
            LearningItemProgress.user_id == user.id,
            LearningItemProgress.last_accessed_at >= week_ago,
        )
        .scalar()
        or 0
    )
    weekly_goal = {
        "minutesDone": int(sec_done) // 60,
        "targetMinutes": int(goal.target_minutes_per_week) if goal else 180,
        "targetDays": int(goal.target_days_per_week) if goal else 3,
        "streakDays": int(goal.streak_days) if goal else 0,
    }
    return {
        "success": True,
        "activeCourse": active_course,
        "nextItem": next_item,
        "activeRuntime": active_runtime,
        "weeklyGoal": weekly_goal,
    }


@learning_namespace.route("/resume-state")
class LearningResumeState(Resource):
    @authed_only
    def get(self):
        user = get_current_user()
        cache_key = _resume_cache_key(user.id)
        try:
            cached = get_redis(decode_responses=True).get(cache_key)
            if cached:
                parsed = json.loads(cached)
                if isinstance(parsed, dict):
                    return parsed
        except Exception:
            pass
        payload = _build_resume_state(user)
        try:
            get_redis(decode_responses=True).set(cache_key, json.dumps(payload, ensure_ascii=False), ex=_RESUME_CACHE_TTL)
        except Exception:
            pass
        return payload

    @authed_only
    def post(self):
        return self.patch()

    @authed_only
    def patch(self):
        user = get_current_user()
        if is_preview_student_active():
            db.session.rollback()
            return preview_write_payload({"state": "SKIPPED_PREVIEW"})

        data = _parse_json_or_beacon()
        dojo = _resolve_dojo(data.get("dojoId") or data.get("dojo") or data.get("dojoRef"), user=user)
        if dojo is None:
            return {"success": False, "error": "课程不存在或无权访问"}, 404

        item_type = str(data.get("itemType") or "resource").strip().lower()
        if item_type not in _VALID_ITEM_TYPES:
            return {"success": False, "error": "无效的学习项类型"}, 400
        item_id = str(data.get("itemId") or "").strip()[:128]
        if not item_id:
            return {"success": False, "error": "缺少 itemId"}, 400
        try:
            module_index = max(0, int(data.get("moduleIndex") or 0))
        except (TypeError, ValueError):
            return {"success": False, "error": "无效的 moduleIndex"}, 400

        if item_type in {"resource", "slide"}:
            _, item_id = _resolve_module_resource(dojo.dojo_id, module_index, item_id)

        status = str(data.get("status") or "IN_PROGRESS").strip().upper()
        if status not in _VALID_STATUSES:
            status = "IN_PROGRESS"
        try:
            progress_pct = max(0, min(100, int(data.get("progressPct") or 0)))
        except (TypeError, ValueError):
            progress_pct = 0
        if item_type in {"challenge", "coding", "simulation"}:
            chal = DojoChallenges.query.filter_by(
                dojo_id=dojo.dojo_id,
                module_index=module_index,
                id=item_id,
            ).first()
            if chal is not None:
                has_solve = (
                    Solves.query.filter_by(user_id=user.id, challenge_id=chal.challenge_id).first()
                    is not None
                )
                if has_solve:
                    status = "MASTERED"
                    progress_pct = 100
                else:
                    if status in {"COMPLETED", "MASTERED"}:
                        status = "IN_PROGRESS"
                    progress_pct = min(progress_pct, 90)
        try:
            delta_sec = max(0, min(7200, int(data.get("timeSpentDeltaSec") or data.get("deltaSec") or 0)))
        except (TypeError, ValueError):
            delta_sec = 0
        cursor = scrub_payload(data.get("resumeCursor") or {}) if isinstance(data.get("resumeCursor"), dict) else {}

        now = datetime.datetime.utcnow()
        row = LearningItemProgress.query.filter_by(
            user_id=user.id,
            dojo_id=dojo.dojo_id,
            module_index=module_index,
            item_type=item_type,
            item_id=item_id,
        ).first()
        if row is None:
            row = LearningItemProgress(
                user_id=user.id,
                dojo_id=dojo.dojo_id,
                module_index=module_index,
                item_type=item_type,
                item_id=item_id,
                status=status,
                progress_pct=progress_pct,
                resume_cursor_json=cursor,
                time_spent_sec=delta_sec,
                completed_at=now if status in {"COMPLETED", "MASTERED"} else None,
                last_accessed_at=now,
                updated_at=now,
            )
            db.session.add(row)
        else:
            rank = {"NOT_STARTED": 0, "IN_PROGRESS": 1, "COMPLETED": 2, "MASTERED": 3}
            if rank.get(status, 1) >= rank.get(row.status, 0):
                row.status = status
            row.progress_pct = max(int(row.progress_pct or 0), progress_pct)
            if cursor:
                row.resume_cursor_json = {**(row.resume_cursor_json or {}), **cursor}
            row.time_spent_sec = int(row.time_spent_sec or 0) + delta_sec
            if row.status in {"COMPLETED", "MASTERED"} and row.completed_at is None:
                row.completed_at = now
            row.last_accessed_at = now
            row.updated_at = now

        db.session.commit()
        _invalidate_resume_cache(user.id)
        return {
            "success": True,
            "item": {
                "id": row.id,
                "dojoRef": dojo.reference_id,
                "moduleIndex": row.module_index,
                "itemType": row.item_type,
                "itemId": row.item_id,
                "status": row.status,
                "progressPct": int(row.progress_pct or 0),
                "timeSpentSec": int(row.time_spent_sec or 0),
                "resumeCursor": row.resume_cursor_json or {},
                "lastAccessedAt": _iso(row.last_accessed_at),
            },
        }


def _compute_static_syllabus(dojo: Dojos) -> dict:
    modules_out = []
    modules = DojoModules.query.filter_by(dojo_id=dojo.dojo_id).order_by(DojoModules.module_index).all()
    resources = (
        DojoResources.query.filter_by(dojo_id=dojo.dojo_id)
        .order_by(DojoResources.module_index, DojoResources.resource_index)
        .all()
    )
    challenges = (
        DojoChallenges.query.filter_by(dojo_id=dojo.dojo_id)
        .order_by(DojoChallenges.module_index, DojoChallenges.challenge_index)
        .all()
    )
    res_by_mod: dict[int, list] = {}
    for res in resources:
        res_by_mod.setdefault(res.module_index, []).append(res)
    chal_by_mod: dict[int, list] = {}
    for chal in challenges:
        if is_supported_exercise(chal):
            chal_by_mod.setdefault(chal.module_index, []).append(chal)

    for mod in modules:
        items = []
        res_pos = 0
        for res in res_by_mod.get(mod.module_index, []):
            if getattr(res, "type", None) == "header":
                continue
            res_pos += 1
            res_id = _canonical_resource_id(res)
            items.append(
                {
                    "itemType": "resource",
                    "itemId": res_id,
                    "legacyItemIds": [f"resource-{res_pos}", f"resource-{res.resource_index + 1}"],
                    "title": res.name or f"课件 {res.resource_index + 1}",
                    "estMinutes": 10,
                    "challengeId": None,
                    "required": False,
                }
            )
        for chal in chal_by_mod.get(mod.module_index, []):
            items.append(
                {
                    "itemType": "challenge",
                    "itemId": chal.id,
                    "title": chal.name or chal.id,
                    "estMinutes": 25,
                    "challengeId": chal.challenge_id,
                    "required": bool(getattr(chal, "required", True)),
                }
            )
        modules_out.append(
            {
                "moduleIndex": mod.module_index,
                "id": mod.id,
                "title": mod.name or f"模块 {mod.module_index + 1}",
                "estMinutes": sum(i["estMinutes"] for i in items) or 15,
                "items": items,
            }
        )
    return {
        "dojoId": dojo.dojo_id,
        "dojoRef": dojo.reference_id,
        "title": dojo.name or dojo.reference_id,
        "modules": modules_out,
    }


@learning_namespace.route("/syllabus-progress/<string:dojo>")
class LearningSyllabusProgress(Resource):
    def get(self, dojo):
        user = get_current_user()
        dojo_obj = _resolve_dojo(dojo, user=user)
        if dojo_obj is None:
            return {"success": False, "error": "课程不存在或无权查看"}, 404

        struct = singleflight_swr(
            f"xj:syllabus:struct:{dojo_obj.dojo_id}",
            60,
            lambda: _compute_static_syllabus(dojo_obj),
        )

        progress_map: dict[tuple[int, str, str], LearningItemProgress] = {}
        solved_challenge_ids: set[int] = set()
        note_counts: dict[tuple[int, str], int] = {}
        chk_counts: dict[tuple[int, str], int] = {}

        for mod_idx, it_id, cnt in (
            db.session.query(LessonCheckpoints.module_index, LessonCheckpoints.item_id, func.count(LessonCheckpoints.id))
            .filter(LessonCheckpoints.dojo_id == dojo_obj.dojo_id)
            .group_by(LessonCheckpoints.module_index, LessonCheckpoints.item_id)
            .all()
        ):
            chk_counts[(int(mod_idx), str(it_id))] = int(cnt)

        if user is not None:
            for row in LearningItemProgress.query.filter_by(user_id=user.id, dojo_id=dojo_obj.dojo_id).all():
                progress_map[(row.module_index, row.item_type, row.item_id)] = row
            chal_ids = [
                item["challengeId"]
                for mod in struct["modules"]
                for item in mod["items"]
                if item.get("challengeId") is not None
            ]
            if chal_ids:
                solved_challenge_ids = {
                    int(cid)
                    for (cid,) in db.session.query(Solves.challenge_id)
                    .filter(Solves.user_id == user.id, Solves.challenge_id.in_(chal_ids))
                    .all()
                }
            for mod_idx, it_id, cnt in (
                db.session.query(StudentCourseNotes.module_index, StudentCourseNotes.item_id, func.count(StudentCourseNotes.id))
                .filter(
                    StudentCourseNotes.user_id == user.id,
                    StudentCourseNotes.dojo_id == dojo_obj.dojo_id,
                    StudentCourseNotes.archived_at.is_(None),
                )
                .group_by(StudentCourseNotes.module_index, StudentCourseNotes.item_id)
                .all()
            ):
                note_counts[(int(mod_idx), str(it_id))] = int(cnt)

        total_items = 0
        completed_items = 0
        gaps = []
        enriched_modules = []
        for mod in struct["modules"]:
            mod_items = []
            mod_done = 0
            for item in mod["items"]:
                total_items += 1
                prog = progress_map.get((mod["moduleIndex"], item["itemType"], item["itemId"]))
                is_challenge_item = item["itemType"] == "challenge" or item.get("challengeId") is not None
                if not is_challenge_item:
                    rank = {"NOT_STARTED": 0, "IN_PROGRESS": 1, "COMPLETED": 2, "MASTERED": 3}
                    candidate_ids = [item["itemId"], *(item.get("legacyItemIds") or [])]
                    for cand_type in ("resource", "slide"):
                        for cand_id in candidate_ids:
                            cand = progress_map.get((mod["moduleIndex"], cand_type, cand_id))
                            if cand is not None and (
                                prog is None
                                or rank.get(str(cand.status or "NOT_STARTED").upper(), 0)
                                > rank.get(str(prog.status or "NOT_STARTED").upper(), 0)
                            ):
                                prog = cand
                solved = bool(item.get("challengeId") and item["challengeId"] in solved_challenge_ids)
                if is_challenge_item:
                    if solved:
                        status = "MASTERED"
                        score_pct = 100
                    else:
                        status = "IN_PROGRESS" if (prog and prog.status != "NOT_STARTED") else "NOT_STARTED"
                        score_pct = min(90, int(prog.progress_pct or 0) if prog else 0)
                else:
                    status = prog.status if prog else "NOT_STARTED"
                    score_pct = 100 if status in {"COMPLETED", "MASTERED"} else (int(prog.progress_pct or 0) if prog else 0)
                if status in {"COMPLETED", "MASTERED"}:
                    mod_done += 1
                    completed_items += 1
                elif item.get("required") and len(gaps) < 6:
                    gaps.append(
                        {
                            "moduleIndex": mod["moduleIndex"],
                            "moduleTitle": mod["title"],
                            "itemType": item["itemType"],
                            "itemId": item["itemId"],
                            "title": item["title"],
                            "reason": "必修实训尚未完成" if item["itemType"] == "challenge" else "课程核心环节尚未完成",
                            "href": f"/learn/{quote(struct['dojoRef'])}/{quote(mod['id'])}/{quote(item['itemType'])}/{quote(item['itemId'])}",
                        }
                    )
                mod_items.append(
                    {
                        "itemType": item["itemType"],
                        "itemId": item["itemId"],
                        "title": item["title"],
                        "estMinutes": item["estMinutes"],
                        "status": status,
                        "scorePct": score_pct,
                        "checkpointCount": chk_counts.get((mod["moduleIndex"], item["itemId"]), 0),
                        "noteCount": note_counts.get((mod["moduleIndex"], item["itemId"]), 0),
                        "resumeCursor": (prog.resume_cursor_json or {}) if prog else {},
                        "href": f"/learn/{quote(struct['dojoRef'])}/{quote(mod['id'])}/{quote(item['itemType'])}/{quote(item['itemId'])}",
                    }
                )
            mod_total = len(mod_items)
            mod_status = "COMPLETED" if mod_total and mod_done == mod_total else ("IN_PROGRESS" if mod_done > 0 else "NOT_STARTED")
            enriched_modules.append(
                {
                    "moduleIndex": mod["moduleIndex"],
                    "id": mod["id"],
                    "title": mod["title"],
                    "estMinutes": mod["estMinutes"],
                    "completedCount": mod_done,
                    "totalCount": mod_total,
                    "status": mod_status,
                    "items": mod_items,
                }
            )

        overall_pct = round((completed_items / total_items) * 100) if total_items else 0
        mastery_band = (
            "MASTERED" if overall_pct >= 90 else "PROFICIENT" if overall_pct >= 70 else "DEVELOPING" if overall_pct >= 30 else "NOVICE"
        )
        return {
            "success": True,
            "dojo": {"id": struct["dojoId"], "ref": struct["dojoRef"], "title": struct["title"]},
            "overallPct": overall_pct,
            "masteryBand": mastery_band,
            "completedCount": completed_items,
            "totalCount": total_items,
            "gaps": gaps,
            "modules": enriched_modules,
        }


def _note_view(note: StudentCourseNotes) -> dict:
    return {
        "id": note.id,
        "dojoId": note.dojo_id,
        "moduleIndex": note.module_index,
        "itemType": note.item_type,
        "itemId": note.item_id,
        "anchorRef": note.anchor_ref,
        "quotedText": note.quoted_text,
        "noteMarkdown": note.note_markdown,
        "linkedTutorMessageId": note.linked_tutor_message_id,
        "isFlashcard": bool(note.is_flashcard),
        "srsNextReviewAt": _iso(note.srs_next_review_at),
        "srsEaseFactor": float(note.srs_ease_factor or 2.5),
        "srsIntervalDays": int(note.srs_interval_days or 0),
        "srsRepetitions": int(note.srs_repetitions or 0),
        "tags": note.tags_json or [],
        "createdAt": _iso(note.created_at),
        "updatedAt": _iso(note.updated_at),
    }


@learning_namespace.route("/notes")
class LearningNotesCollection(Resource):
    @authed_only
    def get(self):
        user = get_current_user()
        query = StudentCourseNotes.query.filter(
            StudentCourseNotes.user_id == user.id,
            StudentCourseNotes.archived_at.is_(None),
        )
        dojo_param = request.args.get("dojo") or request.args.get("dojoId")
        if dojo_param:
            dojo = _resolve_dojo(dojo_param, user=user)
            if dojo is None:
                return {"success": True, "notes": []}
            query = query.filter(StudentCourseNotes.dojo_id == dojo.dojo_id)
        if request.args.get("moduleIndex") not in {None, ""}:
            try:
                query = query.filter(StudentCourseNotes.module_index == int(request.args.get("moduleIndex")))
            except ValueError:
                pass
        if request.args.get("itemId"):
            query = query.filter(StudentCourseNotes.item_id == str(request.args.get("itemId")).strip())
        if str(request.args.get("flashcardsOnly") or "").strip().lower() in {"1", "true", "yes"}:
            query = query.filter(StudentCourseNotes.is_flashcard.is_(True))
        q = str(request.args.get("q") or "").strip()[:120]
        if q:
            if db.engine.dialect.name == "postgresql":
                query = query.filter(text("student_course_notes.search_tsv @@ plainto_tsquery('simple', :q)").bindparams(q=q))
            else:
                like = f"%{q}%"
                query = query.filter(
                    or_(
                        StudentCourseNotes.quoted_text.ilike(like),
                        StudentCourseNotes.note_markdown.ilike(like),
                    )
                )
        rows = query.order_by(StudentCourseNotes.updated_at.desc()).limit(100).all()
        return {"success": True, "notes": [_note_view(r) for r in rows]}

    @authed_only
    def post(self):
        user = get_current_user()
        if is_preview_student_active():
            db.session.rollback()
            return preview_write_payload({"note": {"id": "preview-note"}})

        data = request.get_json(silent=True) or {}
        dojo = _resolve_dojo(data.get("dojoId") or data.get("dojo") or data.get("dojoRef"), user=user)
        if dojo is None:
            return {"success": False, "error": "课程不存在或无权访问"}, 404
        note_md = redact_text(str(data.get("noteMarkdown") or data.get("content") or "").strip(), limit=8000)
        quoted = redact_text(str(data.get("quotedText") or "").strip(), limit=1500)
        if not note_md and not quoted:
            return {"success": False, "error": "笔记内容或引用片段不能为空"}, 400
        is_card = bool(data.get("isFlashcard"))
        now = datetime.datetime.utcnow()
        try:
            module_index = max(0, int(data.get("moduleIndex") or 0))
        except (TypeError, ValueError):
            return {"success": False, "error": "无效的 moduleIndex"}, 400
        note = StudentCourseNotes(
            user_id=user.id,
            dojo_id=dojo.dojo_id,
            module_index=module_index,
            item_type=str(data.get("itemType") or "resource").strip()[:24],
            item_id=str(data.get("itemId") or "").strip()[:128],
            anchor_ref=str(data.get("anchorRef") or "").strip()[:160],
            quoted_text=quoted,
            note_markdown=note_md,
            linked_tutor_message_id=data.get("linkedTutorMessageId"),
            is_flashcard=is_card,
            srs_next_review_at=now if is_card else None,
            tags_json=[str(t).strip()[:32] for t in (data.get("tags") or [])[:12] if str(t).strip()],
        )
        db.session.add(note)
        db.session.commit()
        return {"success": True, "note": _note_view(note)}, 201


@learning_namespace.route("/notes/<string:note_id>")
class LearningNoteItem(Resource):
    @authed_only
    def patch(self, note_id):
        user = get_current_user()
        if is_preview_student_active():
            db.session.rollback()
            return preview_write_payload({"noteId": note_id})
        note = StudentCourseNotes.query.filter_by(id=note_id, user_id=user.id).first()
        if note is None or note.archived_at is not None:
            return {"success": False, "error": "笔记不存在"}, 404
        data = request.get_json(silent=True) or {}
        if "noteMarkdown" in data:
            note.note_markdown = redact_text(str(data["noteMarkdown"] or "").strip(), limit=8000)
        if "quotedText" in data:
            note.quoted_text = redact_text(str(data["quotedText"] or "").strip(), limit=1500)
        if "anchorRef" in data:
            note.anchor_ref = str(data["anchorRef"] or "").strip()[:160]
        if "isFlashcard" in data:
            note.is_flashcard = bool(data["isFlashcard"])
            if note.is_flashcard and note.srs_next_review_at is None:
                note.srs_next_review_at = datetime.datetime.utcnow()
        if isinstance(data.get("tags"), list):
            note.tags_json = [str(t).strip()[:32] for t in data["tags"][:12] if str(t).strip()]
        note.updated_at = datetime.datetime.utcnow()
        db.session.commit()
        return {"success": True, "note": _note_view(note)}

    @authed_only
    def delete(self, note_id):
        user = get_current_user()
        if is_preview_student_active():
            db.session.rollback()
            return preview_write_payload({"noteId": note_id})
        note = StudentCourseNotes.query.filter_by(id=note_id, user_id=user.id).first()
        if note is None or note.archived_at is not None:
            return {"success": False, "error": "笔记不存在"}, 404
        note.archived_at = datetime.datetime.utcnow()
        db.session.commit()
        return {"success": True, "deleted": True, "id": note_id}


@learning_namespace.route("/notes/<string:note_id>/review")
class LearningNoteReview(Resource):
    @authed_only
    def post(self, note_id):
        user = get_current_user()
        if is_preview_student_active():
            db.session.rollback()
            return preview_write_payload({"noteId": note_id})
        note = StudentCourseNotes.query.filter_by(id=note_id, user_id=user.id).first()
        if note is None or note.archived_at is not None:
            return {"success": False, "error": "闪卡笔记不存在"}, 404
        data = request.get_json(silent=True) or {}
        try:
            quality = int(data.get("quality", 4))
        except (TypeError, ValueError):
            return {"success": False, "error": "无效的复习评分 quality(0-5)"}, 400
        ef, interval, reps = _sm2_step(note.srs_ease_factor, note.srs_interval_days, note.srs_repetitions, quality)
        note.is_flashcard = True
        note.srs_ease_factor = ef
        note.srs_interval_days = interval
        note.srs_repetitions = reps
        note.srs_next_review_at = datetime.datetime.utcnow() + datetime.timedelta(days=interval)
        note.updated_at = datetime.datetime.utcnow()
        db.session.commit()
        return {"success": True, "note": _note_view(note)}


def _evaluate_checkpoint(question_json: dict, answer_json: dict) -> tuple[bool, str]:
    q = question_json if isinstance(question_json, dict) else {}
    correct = q.get("correctOption") if "correctOption" in q else q.get("answer")
    submitted = answer_json.get("selectedOption") if "selectedOption" in answer_json else answer_json.get("answer")
    is_correct = str(submitted).strip().lower() == str(correct).strip().lower() if correct is not None else False
    explanation = str(q.get("explanation") or ("回答正确，已掌握该知识点。" if is_correct else "答案存在偏差，请回看对应课件锚点并重试。"))
    return is_correct, explanation


@learning_namespace.route("/checkpoints/<string:checkpoint_id>/submit")
class LearningCheckpointSubmit(Resource):
    @authed_only
    def get(self, checkpoint_id):
        user = get_current_user()
        chk = LessonCheckpoints.query.get(checkpoint_id)
        if chk is None:
            return {"success": False, "error": "随堂微测验不存在"}, 404
        if _resolve_dojo(chk.dojo_id, user=user) is None:
            return {"success": False, "error": "无权访问该课程的微测验"}, 403
        resp = LessonCheckpointResponses.query.filter_by(checkpoint_id=chk.id, user_id=user.id).first()
        q = dict(chk.question_json or {})
        q.pop("correctOption", None)
        q.pop("answer", None)
        return {
            "success": True,
            "checkpoint": {
                "id": chk.id,
                "dojoId": chk.dojo_id,
                "moduleIndex": chk.module_index,
                "itemId": chk.item_id,
                "anchorRef": chk.anchor_ref,
                "question": q,
                "skillTags": chk.rubric_skill_tags_json or [],
            },
            "response": (
                {
                    "isCorrect": bool(resp.is_correct),
                    "attemptsCount": int(resp.attempts_count or 1),
                    "answeredAt": _iso(resp.answered_at),
                }
                if resp
                else None
            ),
        }

    @authed_only
    def post(self, checkpoint_id):
        user = get_current_user()
        chk = LessonCheckpoints.query.get(checkpoint_id)
        if chk is None:
            return {"success": False, "error": "随堂微测验不存在"}, 404
        if _resolve_dojo(chk.dojo_id, user=user) is None:
            return {"success": False, "error": "无权访问该课程的微测验"}, 403
        data = request.get_json(silent=True) or {}
        answer_json = scrub_payload(data if isinstance(data, dict) else {})
        is_correct, explanation = _evaluate_checkpoint(chk.question_json or {}, answer_json)

        if is_preview_student_active():
            db.session.rollback()
            return preview_write_payload({"isCorrect": is_correct, "explanation": explanation})

        now = datetime.datetime.utcnow()
        resp = LessonCheckpointResponses.query.filter_by(checkpoint_id=chk.id, user_id=user.id).first()
        if resp is None:
            resp = LessonCheckpointResponses(
                checkpoint_id=chk.id,
                user_id=user.id,
                answer_json=answer_json,
                is_correct=is_correct,
                attempts_count=1,
                answered_at=now,
            )
            db.session.add(resp)
        else:
            resp.answer_json = answer_json
            resp.is_correct = is_correct
            resp.attempts_count = int(resp.attempts_count or 0) + 1
            resp.answered_at = now

        if is_correct and chk.item_id:
            prog = LearningItemProgress.query.filter_by(
                user_id=user.id,
                dojo_id=chk.dojo_id,
                module_index=chk.module_index,
                item_type="checkpoint",
                item_id=chk.item_id,
            ).first()
            if prog is None:
                db.session.add(
                    LearningItemProgress(
                        user_id=user.id,
                        dojo_id=chk.dojo_id,
                        module_index=chk.module_index,
                        item_type="checkpoint",
                        item_id=chk.item_id,
                        status="COMPLETED",
                        progress_pct=100,
                        completed_at=now,
                        last_accessed_at=now,
                        updated_at=now,
                    )
                )
            else:
                prog.status = "COMPLETED"
                prog.progress_pct = 100
                prog.completed_at = prog.completed_at or now
                prog.last_accessed_at = now
                prog.updated_at = now

        db.session.commit()
        _invalidate_resume_cache(user.id)
        return {
            "success": True,
            "isCorrect": is_correct,
            "attemptsCount": int(resp.attempts_count or 1),
            "explanation": explanation,
            "remediationHint": "" if is_correct else f"建议回顾锚点 {chk.anchor_ref or chk.item_id} 并向 AI 助教提问。",
        }


def _shift_soft_deadlines(soft_deadlines: dict, shift_days: int) -> dict:
    updated = {}
    delta = datetime.timedelta(days=max(1, min(30, int(shift_days))))
    for key, val in (soft_deadlines or {}).items():
        if isinstance(val, str):
            try:
                parsed = datetime.datetime.fromisoformat(val.replace("Z", "+00:00"))
                shifted = parsed + delta
                updated[key] = shifted.isoformat().replace("+00:00", "Z")
                continue
            except ValueError:
                pass
        updated[key] = val
    return updated


@learning_namespace.route("/weekly-goals")
class LearningWeeklyGoalsEndpoint(Resource):
    @authed_only
    def get(self):
        user = get_current_user()
        dojo_param = request.args.get("dojo") or request.args.get("dojoId")
        dojo = _resolve_dojo(dojo_param, user=user) if dojo_param else None
        if dojo is not None:
            goal = LearningWeeklyGoals.query.filter_by(user_id=user.id, dojo_id=dojo.dojo_id).first()
        else:
            goal = LearningWeeklyGoals.query.filter(
                LearningWeeklyGoals.user_id == user.id,
                LearningWeeklyGoals.dojo_id.is_(None),
            ).first()
        return {
            "success": True,
            "goal": {
                "id": goal.id if goal else None,
                "dojoId": goal.dojo_id if goal else (dojo.dojo_id if dojo else None),
                "targetMinutesPerWeek": int(goal.target_minutes_per_week) if goal else 180,
                "targetDaysPerWeek": int(goal.target_days_per_week) if goal else 3,
                "preferredWeekdays": (goal.preferred_weekdays_json or [1, 3, 5]) if goal else [1, 3, 5],
                "streakDays": int(goal.streak_days) if goal else 0,
                "softDeadlines": (goal.soft_deadlines_json or {}) if goal else {},
                "updatedAt": _iso(goal.updated_at) if goal else None,
            },
        }

    @authed_only
    def put(self):
        user = get_current_user()
        if is_preview_student_active():
            db.session.rollback()
            return preview_write_payload({"goal": {"preview": True}})
        data = request.get_json(silent=True) or {}
        dojo_param = data.get("dojoId") or data.get("dojo") or data.get("dojoRef")
        dojo = _resolve_dojo(dojo_param, user=user) if dojo_param else None
        if dojo is not None:
            goal = LearningWeeklyGoals.query.filter_by(user_id=user.id, dojo_id=dojo.dojo_id).first()
        else:
            goal = LearningWeeklyGoals.query.filter(
                LearningWeeklyGoals.user_id == user.id,
                LearningWeeklyGoals.dojo_id.is_(None),
            ).first()

        now = datetime.datetime.utcnow()
        if goal is None:
            goal = LearningWeeklyGoals(
                user_id=user.id,
                dojo_id=dojo.dojo_id if dojo else None,
                target_minutes_per_week=180,
                target_days_per_week=3,
                preferred_weekdays_json=[1, 3, 5],
                streak_days=0,
                soft_deadlines_json={},
                updated_at=now,
            )
            db.session.add(goal)

        try:
            if "targetMinutesPerWeek" in data:
                goal.target_minutes_per_week = max(30, min(2400, int(data["targetMinutesPerWeek"])))
            if "targetDaysPerWeek" in data:
                goal.target_days_per_week = max(1, min(7, int(data["targetDaysPerWeek"])))
            if isinstance(data.get("preferredWeekdays"), list):
                goal.preferred_weekdays_json = [int(d) for d in data["preferredWeekdays"] if isinstance(d, int) and 0 <= d <= 6][:7]
            if isinstance(data.get("softDeadlines"), dict):
                goal.soft_deadlines_json = scrub_payload(data["softDeadlines"])
            if data.get("resetDeadlines"):
                goal.soft_deadlines_json = _shift_soft_deadlines(goal.soft_deadlines_json or {}, int(data.get("shiftDays") or 7))
        except (TypeError, ValueError):
            db.session.rollback()
            return {"success": False, "error": "学习目标参数格式无效"}, 400
        goal.updated_at = now
        db.session.commit()
        _invalidate_resume_cache(user.id)
        return {
            "success": True,
            "softDeadlinesOnly": True,
            "goal": {
                "id": goal.id,
                "dojoId": goal.dojo_id,
                "targetMinutesPerWeek": int(goal.target_minutes_per_week),
                "targetDaysPerWeek": int(goal.target_days_per_week),
                "preferredWeekdays": goal.preferred_weekdays_json or [],
                "streakDays": int(goal.streak_days),
                "softDeadlines": goal.soft_deadlines_json or {},
                "updatedAt": _iso(goal.updated_at),
            },
        }


def _discussion_view(row: LessonAnchorDiscussions) -> dict:
    return {
        "id": row.id,
        "dojoId": row.dojo_id,
        "moduleIndex": row.module_index,
        "itemId": row.item_id,
        "anchorRef": row.anchor_ref,
        "parentId": row.parent_id,
        "authorId": row.author_id,
        "authorRole": row.author_role,
        "bodyMarkdown": row.body_markdown,
        "isPinnedByTeacher": bool(row.is_pinned_by_teacher),
        "isResolved": bool(row.is_resolved),
        "upvotesCount": int(row.upvotes_count or 0),
        "createdAt": _iso(row.created_at),
        "updatedAt": _iso(row.updated_at),
    }


@learning_namespace.route("/discussions")
class LearningDiscussionsCollection(Resource):
    @authed_only
    def get(self):
        user = get_current_user()
        dojo = _resolve_dojo(request.args.get("dojo") or request.args.get("dojoId"), user=user)
        if dojo is None:
            return {"success": False, "error": "课程不存在或无权查看"}, 404
        query = LessonAnchorDiscussions.query.filter_by(dojo_id=dojo.dojo_id)
        if request.args.get("moduleIndex") not in {None, ""}:
            try:
                query = query.filter_by(module_index=int(request.args.get("moduleIndex")))
            except (TypeError, ValueError):
                return {"success": False, "error": "无效的 moduleIndex"}, 400
        if request.args.get("itemId"):
            query = query.filter_by(item_id=str(request.args.get("itemId")).strip())
        rows = (
            query.order_by(
                LessonAnchorDiscussions.is_pinned_by_teacher.desc(),
                LessonAnchorDiscussions.upvotes_count.desc(),
                LessonAnchorDiscussions.created_at.desc(),
            )
            .limit(100)
            .all()
        )
        return {"success": True, "discussions": [_discussion_view(r) for r in rows]}

    @authed_only
    def post(self):
        user = get_current_user()
        if is_preview_student_active():
            db.session.rollback()
            return preview_write_payload({"discussion": {"id": "preview-disc"}})
        data = request.get_json(silent=True) or {}
        dojo = _resolve_dojo(data.get("dojoId") or data.get("dojo") or data.get("dojoRef"), user=user)
        if dojo is None:
            return {"success": False, "error": "课程不存在或无权访问"}, 404
        body = str(data.get("bodyMarkdown") or data.get("body") or "").strip()
        if not body:
            return {"success": False, "error": "讨论内容不能为空"}, 400
        if _contains_spoiler(body):
            return {
                "success": False,
                "errorCode": "SPOILER_BLOCKED",
                "error": "检测到疑似 Flag 或完整利用脚本，为防止泄题已拦截发布，请改用思路描述。",
            }, 422
        try:
            module_index = max(0, int(data.get("moduleIndex") or 0))
        except (TypeError, ValueError):
            return {"success": False, "error": "无效的 moduleIndex"}, 400
        is_teacher = getattr(user, "type", None) == "admin" or dojo.is_admin(user)
        row = LessonAnchorDiscussions(
            dojo_id=dojo.dojo_id,
            module_index=module_index,
            item_id=str(data.get("itemId") or "").strip()[:128],
            anchor_ref=str(data.get("anchorRef") or "").strip()[:160],
            parent_id=str(data.get("parentId")).strip() if data.get("parentId") else None,
            author_id=user.id,
            author_role="teacher" if is_teacher else "student",
            body_markdown=body[:4000],
        )
        db.session.add(row)
        db.session.commit()
        return {"success": True, "discussion": _discussion_view(row)}, 201


@learning_namespace.route("/discussions/<string:discussion_id>")
class LearningDiscussionItem(Resource):
    @authed_only
    def patch(self, discussion_id):
        user = get_current_user()
        if is_preview_student_active():
            db.session.rollback()
            return preview_write_payload({"id": discussion_id})
        row = LessonAnchorDiscussions.query.get(discussion_id)
        if row is None:
            return {"success": False, "error": "讨论不存在"}, 404
        dojo = _resolve_dojo(row.dojo_id, user=user)
        if dojo is None:
            return {"success": False, "error": "无权访问该课程的讨论"}, 403
        is_teacher = getattr(user, "type", None) == "admin" or dojo.is_admin(user)
        data = request.get_json(silent=True) or {}
        if data.get("action") == "upvote":
            row.upvotes_count = int(row.upvotes_count or 0) + 1
        if "bodyMarkdown" in data:
            if row.author_id != user.id and not is_teacher:
                return {"success": False, "error": "无权编辑他人讨论"}, 403
            body = str(data["bodyMarkdown"] or "").strip()
            if _contains_spoiler(body):
                return {"success": False, "errorCode": "SPOILER_BLOCKED", "error": "检测到疑似泄题内容，已拦截保存。"}, 422
            row.body_markdown = body[:4000]
        if "isPinnedByTeacher" in data or "isResolved" in data:
            if not is_teacher:
                return {"success": False, "error": "仅课程教师可执行置顶或标记已解决"}, 403
            if "isPinnedByTeacher" in data:
                row.is_pinned_by_teacher = bool(data["isPinnedByTeacher"])
            if "isResolved" in data:
                row.is_resolved = bool(data["isResolved"])
        row.updated_at = datetime.datetime.utcnow()
        db.session.commit()
        return {"success": True, "discussion": _discussion_view(row)}


@learning_namespace.route("/portfolio/<int:user_id>")
class LearningPortfolio(Resource):
    def get(self, user_id):
        viewer = get_current_user()
        target = Users.query.get(user_id)
        if target is None:
            return {"success": False, "error": "用户不存在"}, 404
        if getattr(target, "hidden", False) and (viewer is None or (viewer.id != target.id and getattr(viewer, "type", None) != "admin")):
            return {"success": False, "error": "该学习者档案未公开"}, 403

        solves_count = int(db.session.query(func.count(Solves.id)).filter(Solves.user_id == target.id).scalar() or 0)
        completed_items_count = int(
            db.session.query(func.count(LearningItemProgress.id))
            .filter(
                LearningItemProgress.user_id == target.id,
                LearningItemProgress.status.in_(["COMPLETED", "MASTERED"]),
            )
            .scalar()
            or 0
        )
        from ....models import LearningAttempts

        verified_events = int(
            db.session.query(func.count(LearningEvidenceEvents.id))
            .join(LearningAttempts, LearningAttempts.id == LearningEvidenceEvents.attempt_id)
            .filter(
                LearningAttempts.user_id == target.id,
                LearningEvidenceEvents.trust_level >= 2,
            )
            .scalar()
            or 0
        )

        badges = []
        if solves_count >= 1 or verified_events >= 1:
            badges.append({"tier": "Bronze", "code": "verified_practitioner", "label": "青铜 · 实训核验者", "criteria": ">=1 次真实夺旗或可信证据链"})
        if solves_count >= 5 and verified_events >= 5:
            badges.append({"tier": "Silver", "code": "security_analyst", "label": "白银 · 安全攻防实践者", "criteria": ">=5 次真实夺旗且证据链完整"})
        if solves_count >= 15 and verified_events >= 15:
            badges.append({"tier": "Gold", "code": "master_defender", "label": "黄金 · 综合攻防大师", "criteria": ">=15 次真实夺旗与深度过程证据"})

        digest_src = f"xj-portfolio:v1:{target.id}:{solves_count}:{verified_events}:{len(badges)}"
        return {
            "success": True,
            "portfolio": {
                "userId": target.id,
                "name": target.name,
                "solvesCount": solves_count,
                "completedItemsCount": completed_items_count,
                "verifiedEvidenceCount": verified_events,
                "badges": badges,
                "verificationDigest": hashlib.sha256(digest_src.encode("utf-8")).hexdigest()[:24],
                "readOnly": True,
            },
        }
