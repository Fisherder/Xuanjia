"""Shared student/attempt/course helper functions for learning API."""

import copy
import datetime
import json
import logging
import re
import time
import uuid
from urllib.parse import parse_qs, quote, unquote, urlencode, urlsplit
from flask import abort, current_app, request
from flask_restx import Namespace, Resource
from sqlalchemy import func
from sqlalchemy.orm import selectinload
from CTFd.cache import clear_challenges, clear_standings
from CTFd.models import Solves, Submissions, Users, db
from CTFd.utils.decorators import authed_only
from CTFd.utils.user import get_current_user
from ....agent_runtime.scope import ScopeError
from ....learning.assessment import (
    assess_attempt,
    assessment_view,
    build_recommendations,
    rebuild_skill_states,
    skill_states,
)
from ....learning.authoring import (
    DraftPublishBusy,
    autonomously_validate_draft,
    catalog_item_view,
    create_draft,
    create_manual_draft,
    delete_draft,
    delete_published_challenge,
    draft_student_preview_view,
    draft_view,
    publish_draft,
    remove_generated_package_assets,
    revise_draft,
)
from ....learning.legacy_runtime import linked_runtime_challenge, runtime_url
from ....learning.evidence import (
    ALLOWED_WORKSPACE_EVENTS,
    active_attempt,
    append_evidence,
    event_view,
    save_reflection,
    verify_evidence_chain,
)
from ....learning.container_progress import (
    cached_live_progress,
    sync_live_progress,
)
from ....learning.exercise_modes import (
    exercise_mode,
    is_retired_exercise,
    is_supported_exercise,
)
from ....learning.context import guide_reference_options, learning_profile_context
from ....learning.tutor_illustrations import available_tutor_illustrations, resolve_tutor_illustration
from ....learning.standards import ABILITY_LABELS
from ....learning.student_experience import (
    activity_state,
    assessment_state,
    evidence_state,
    error_contract,
    mastery_state,
    progress_contract,
    sanitize_telemetry,
    student_ux_rollout,
)
from ....learning.intelligence import (
    GuideReferenceSelectionError,
    guide_reply,
    guide_thread_view,
    new_guide_thread,
    tutor_reply,
)
from ....agent_runtime.upstream_turn import UpstreamTurnError, upstream_enabled
from ....learning.student_agent import (
    create_personal_study_package,
    personal_study_package_requested,
    execute_student_tools,
    forget_memory,
    memory_view,
    resolve_tool_calls,
    student_agent_snapshot,
    student_resource_url_key,
)
from ....learning.solution_agent import (
    enqueue_solution_run,
    latest_solution_run,
    solution_run_view,
)
from ....models import (
    DojoAdmins,
    DojoChallengeVisibilities,
    DojoChallenges,
    DojoModules,
    DojoUsers,
    Dojos,
    LearningAppeals,
    LearningAssessments,
    LearningAttempts,
    LearningAuthoringJobs,
    LearningAuditEvents,
    LearningChallengeProfiles,
    LearningDrafts,
    LearningEvidenceEvents,
    LearningGuideThreads,
    LearningGuideMessages,
    LearningRecommendations,
    LearningSimulationRuns,
    LearningSkillStates,
    LearningSolutionRuns,
    LearningTutorMessages,
    SelfLearningWorkspaces,
    TeachingArtifacts,
    TeachingAssignments,
    TeachingAssignmentSubmissions,
)
from ....coursework import assignment_view
from ....utils import get_all_containers, get_current_container
from ....utils.dojo import dojo_admins_only, dojo_route, get_current_dojo_challenge
from ....utils.image_pulls import publish_image_pull
from ..user import authed_only_cli
from ..docker import docker_locked as _draft_docker_locked


def _dojo_challenge_for_attempt(attempt):
    challenge = DojoChallenges.query.filter_by(
        dojo_id=attempt.dojo_id,
        module_index=attempt.module_index,
        challenge_index=attempt.challenge_index,
    ).first()
    return challenge if challenge and is_supported_exercise(challenge) else None


def _can_access_attempt(attempt, user):
    challenge = _dojo_challenge_for_attempt(attempt)
    return challenge is not None and (attempt.user_id == user.id or challenge.dojo.is_admin(user))


def _course_challenge(dojo, module_id, challenge_id):
    return next(
        (
            challenge
            for module in dojo.modules
            if module.id == module_id
            for challenge in module.challenges
            if challenge.id == challenge_id and is_supported_exercise(challenge)
        ),
        None,
    )


def _attempt_or_404(attempt_id):
    attempt = LearningAttempts.query.get_or_404(attempt_id)
    if not _can_access_attempt(attempt, get_current_user()):
        abort(403)
    return attempt


def _attempt_view(attempt, *, include_evidence=False):
    challenge = _dojo_challenge_for_attempt(attempt)
    runtime = ((attempt.data or {}).get("runtime") or {})
    latest = (
        LearningAssessments.query.filter_by(attempt_id=attempt.id)
        .order_by(LearningAssessments.revision.desc())
        .first()
    )
    event_count = LearningEvidenceEvents.query.filter_by(attempt_id=attempt.id).count()
    chain = verify_evidence_chain(attempt.id) if include_evidence else None
    normalized_activity = activity_state(attempt.status)
    normalized_assessment = assessment_state(
        assessment_view(latest) if latest else None,
        activity=normalized_activity,
    )
    result = {
        "id": attempt.id,
        "userId": attempt.user_id,
        "dojoId": challenge.dojo.reference_id,
        "dojoName": challenge.dojo.name,
        "moduleId": challenge.module.id,
        "moduleName": challenge.module.name,
        "challengeId": challenge.id,
        "challengeDatabaseId": challenge.challenge_id,
        "challengeName": challenge.name,
        "exerciseMode": challenge.exercise_mode,
        "challengeUrl": (
            f"/{challenge.dojo.reference_id}/{challenge.module.id}/{challenge.id}"
        ),
        "courseLearningUrl": f"/dojo/{challenge.dojo.reference_id}/learning",
        "scoreUrl": f"/learning/attempts/{attempt.id}/score",
        "challengeVersion": runtime.get("challengeVersion", 1),
        "simulationRunId": runtime.get("simulationRunId"),
        "epoch": attempt.epoch,
        "mode": attempt.mode,
        "status": attempt.status,
        "activityState": normalized_activity,
        "assessmentState": normalized_assessment,
        "evidenceState": evidence_state(
            count=event_count,
            valid=chain.get("valid") if chain else None,
            complete=normalized_activity == "COMPLETED" and bool(latest),
        ),
        "evidenceCount": event_count,
        "reflection": attempt.reflection,
        "objectiveScore": attempt.objective_score,
        "processScore": attempt.process_score,
        "totalScore": attempt.total_score,
        "trustScore": attempt.trust_score,
        "started": attempt.started.isoformat() + "Z",
        "submitted": attempt.submitted.isoformat() + "Z" if attempt.submitted else None,
        "completed": attempt.completed.isoformat() + "Z" if attempt.completed else None,
        "assessment": assessment_view(latest) if latest else None,
        "liveProgress": cached_live_progress(attempt),
    }
    if include_evidence:
        events = (
            LearningEvidenceEvents.query.filter_by(attempt_id=attempt.id)
            .order_by(LearningEvidenceEvents.sequence)
            .all()
        )
        result["evidence"] = [event_view(event) for event in events]
        result["evidenceChain"] = chain
        result["tutorMessages"] = [
            {
                "id": message.id,
                "role": message.role,
                "content": message.content,
                "metadata": message.metadata_json,
                "created": message.created.isoformat() + "Z",
            }
            for message in LearningTutorMessages.query.filter_by(attempt_id=attempt.id)
            .order_by(LearningTutorMessages.id)
            .all()
        ]
    return result


def _course_progress(dojo, user, solved_challenge_ids=None):
    is_teacher = dojo.is_admin(user)
    required = [
        challenge
        for module in dojo.modules
        if is_teacher or module.visible()
        for challenge in (module.challenges if is_teacher else module.visible_challenges())
        if challenge.required and is_supported_exercise(challenge)
    ]
    solved = solved_challenge_ids
    if solved is None:
        solved = {
            solve.challenge_id
            for solve in dojo.solves(
                user=user, ignore_visibility=True, ignore_admins=False
            ).all()
        }
    completed = sum(1 for challenge in required if challenge.challenge_id in solved)
    return progress_contract(completed, len(required))


def _course_view(
    dojo,
    user,
    membership,
    solved_challenge_ids,
    submission_count,
    *,
    include_modules=True,
    compact=False,
):
    is_teacher = user.type == "admin" or bool(
        membership and membership.type == "admin"
    )
    if compact:
        module_count = 0
        published_count = 0
        solved_count = 0
        required_count = 0
        required_completed = 0
        next_required = None
        next_available = None
        for module in dojo.modules:
            if not is_teacher and not module.visible():
                continue
            module_count += 1
            challenges = [
                challenge
                for challenge in (
                    module.challenges if is_teacher else module.visible_challenges()
                )
                if is_supported_exercise(challenge)
            ]
            for position, challenge in enumerate(challenges):
                completed = challenge.challenge_id in solved_challenge_ids
                published_count += 1
                solved_count += int(completed)
                if challenge.required:
                    required_count += 1
                    required_completed += int(completed)
                if completed:
                    continue
                previous_completed = (
                    position > 0
                    and challenges[position - 1].challenge_id
                    in solved_challenge_ids
                )
                item = {
                    "id": challenge.id,
                    "name": challenge.name,
                    "required": challenge.required,
                    "completed": False,
                    "locked": bool(
                        challenge.progression_locked
                        and position > 0
                        and not is_teacher
                        and not previous_completed
                    ),
                    "allowPrivileged": challenge.allow_privileged,
                    "exerciseMode": challenge.exercise_mode,
                    "workspaceUrl": (
                        f"/{dojo.reference_id}/{module.id}/{challenge.id}"
                    ),
                }
                if next_available is None:
                    next_available = item
                if challenge.required and next_required is None:
                    next_required = item
        enrolled = membership is not None or user.type == "admin"
        return {
            "id": dojo.reference_id,
            "name": dojo.name,
            "description": dojo.description,
            "role": "teacher" if is_teacher else "student",
            "enrolled": enrolled,
            "membershipStatus": "ENROLLED" if enrolled else "AVAILABLE",
            "moduleCount": module_count,
            "publishedItemCount": published_count,
            "progress": progress_contract(required_completed, required_count),
            "submissionCount": submission_count,
            "solveCount": solved_count,
            "nextItem": next_required or next_available,
            "modules": [],
            "courseUrl": f"/{dojo.reference_id}",
            "learningUrl": f"/dojo/{dojo.reference_id}/learning",
            "studioUrl": (
                f"/teacher/courses?{urlencode({'dojo': dojo.reference_id, 'tab': 'questions'})}"
                if is_teacher
                else None
            ),
        }
    modules = []
    all_items = []
    module_count = 0
    for module in dojo.modules:
        if not is_teacher and not module.visible():
            continue
        module_count += 1
        challenges = [
            challenge
            for challenge in (
                module.challenges if is_teacher else module.visible_challenges()
            )
            if is_supported_exercise(challenge)
        ]
        published_items = []
        for position, challenge in enumerate(challenges):
            completed = challenge.challenge_id in solved_challenge_ids
            previous_completed = (
                position > 0
                and challenges[position - 1].challenge_id in solved_challenge_ids
            )
            published_items.append({
                "id": challenge.id,
                "name": challenge.name,
                "required": challenge.required,
                "completed": completed,
                "locked": bool(
                    challenge.progression_locked
                    and position > 0
                    and not is_teacher
                    and not completed
                    and not previous_completed
                ),
                "allowPrivileged": challenge.allow_privileged,
                "exerciseMode": challenge.exercise_mode,
                "workspaceUrl": (
                    f"/{dojo.reference_id}/{module.id}/{challenge.id}"
                ),
            })
        all_items.extend(published_items)
        required_items = [item for item in published_items if item["required"]]
        completed = sum(item["completed"] for item in required_items)
        if include_modules:
            modules.append({
                "id": module.id,
                "name": module.name,
                "description": module.description,
                "publishedItems": published_items,
                "progress": progress_contract(completed, len(required_items)),
            })

    next_item = next(
        (
            item
            for item in all_items
            if item["required"] and not item["completed"]
        ),
        None,
    ) or next((item for item in all_items if not item["completed"]), None)
    enrolled = membership is not None or user.type == "admin"
    return {
        "id": dojo.reference_id,
        "name": dojo.name,
        "description": dojo.description,
        "role": "teacher" if is_teacher else "student",
        "enrolled": enrolled,
        "membershipStatus": "ENROLLED" if enrolled else "AVAILABLE",
        "moduleCount": module_count,
        "publishedItemCount": len(all_items),
        "progress": progress_contract(
            sum(item["completed"] for item in all_items if item["required"]),
            sum(1 for item in all_items if item["required"]),
        ),
        "submissionCount": submission_count,
        "solveCount": sum(item["completed"] for item in all_items),
        "nextItem": next_item,
        "modules": modules,
        "courseUrl": f"/{dojo.reference_id}",
        "learningUrl": f"/dojo/{dojo.reference_id}/learning",
        "studioUrl": (
            f"/teacher/courses?{urlencode({'dojo': dojo.reference_id, 'tab': 'questions'})}"
            if is_teacher
            else None
        ),
    }


def _student_assignments(user, dojo_ids, *, limit=100):
    rows = (
        TeachingAssignments.query.filter(
            TeachingAssignments.status.in_(("PUBLISHED", "CLOSED")),
            TeachingAssignments.dojo_id.in_(dojo_ids or [-1]),
        )
        .order_by(
            TeachingAssignments.due_at.asc().nullslast(),
            TeachingAssignments.created.desc(),
        )
        .limit(limit)
        .all()
    )
    return [assignment_view(row, user=user, include_items=False) for row in rows]


def _learning_profile_summary(user, dojos):
    dojo_ids = [dojo.dojo_id for dojo in dojos]
    dojo_by_id = {dojo.dojo_id: dojo for dojo in dojos}
    skill_rows = (
        LearningSkillStates.query.filter(
            LearningSkillStates.user_id == user.id,
            LearningSkillStates.dojo_id.in_(dojo_ids or [-1]),
        )
        .order_by(LearningSkillStates.updated.desc())
        .limit(80)
        .all()
    )
    skills = [
        {
            "courseId": dojo_by_id[row.dojo_id].reference_id,
            "course": dojo_by_id[row.dojo_id].name,
            "dimension": row.dimension,
            "label": ABILITY_LABELS.get(row.dimension, row.dimension),
            "mastery": round(row.mastery, 1),
            "confidence": row.confidence,
            "evidenceCount": row.evidence_count,
        }
        for row in skill_rows
        if row.dojo_id in dojo_by_id
    ]
    recommendation_rows = (
        LearningRecommendations.query.filter(
            LearningRecommendations.user_id == user.id,
            LearningRecommendations.status == "ACTIVE",
            LearningRecommendations.dojo_id.in_(dojo_ids or [-1]),
        )
        .order_by(LearningRecommendations.created.desc(), LearningRecommendations.rank)
        .limit(6)
        .all()
    )
    challenge_ids = {row.challenge_id for row in recommendation_rows}
    positions = (
        DojoChallenges.query.filter(
            DojoChallenges.dojo_id.in_(dojo_ids or [-1]),
            DojoChallenges.challenge_id.in_(challenge_ids or [-1]),
            DojoChallenges.supported(),
        ).all()
    )
    position_by_key = {}
    for position in positions:
        position_by_key.setdefault((position.dojo_id, position.challenge_id), position)
    recommendations = []
    for row in recommendation_rows:
        dojo = dojo_by_id.get(row.dojo_id)
        position = position_by_key.get((row.dojo_id, row.challenge_id))
        if dojo is None or position is None:
            continue
        recommendations.append(
            {
                "courseId": dojo.reference_id,
                "course": dojo.name,
                "exercise": position.name,
                "rank": row.rank,
                "reason": row.reason,
                "url": f"/{dojo.reference_id}/{position.module.id}/{position.id}",
            }
        )
    return {
        "summary": {
            "averageMastery": (
                round(sum(item["mastery"] for item in skills) / len(skills), 1)
                if skills
                else None
            ),
            "evidencedSkills": sum(item["evidenceCount"] > 0 for item in skills),
        },
        "skills": skills,
        "recommendations": recommendations,
        "recentAttempts": [],
    }


def _student_next_action(*, active, assignments, courses, recommendations):
    now = datetime.datetime.utcnow()
    if active:
        return {
            "type": "CONTINUE_ATTEMPT",
            "label": "继续实验",
            "title": active["challengeName"],
            "reason": "实验进行中，已保留当前环境。",
            "reasonCode": "ACTIVE_LAB_SAVED",
            "estimatedMinutes": 20,
            "saved": True,
            "savedState": "实验进行中 · 已保留环境",
            "dueAt": None,
            "href": active["challengeUrl"],
            "state": active["activityState"],
            "context": {
                "courseId": active["dojoId"],
                "courseName": active["dojoName"],
                "moduleId": active["moduleId"],
                "moduleName": active["moduleName"],
                "challengeId": active["challengeId"],
            },
        }
    pending = [
        item
        for item in assignments
        if item.get("status") == "PUBLISHED"
        and not (
            item.get("submission")
            and item["submission"].get("status") == "GRADED"
        )
    ]
    if pending:
        item = pending[0]
        submission = item.get("submission") or {}
        due = item.get("dueAt")
        minutes = 15
        if due:
            try:
                deadline = datetime.datetime.fromisoformat(due.replace("Z", "+00:00"))
                if deadline.tzinfo:
                    deadline = deadline.astimezone(datetime.timezone.utc).replace(tzinfo=None)
                remaining_hours = max(0, int((deadline - now).total_seconds() // 3600))
                minutes = 10 if remaining_hours < 24 else 20
            except ValueError:
                pass
        return {
            "type": "ASSIGNMENT",
            "label": "继续作业" if submission else "开始作业",
            "title": item.get("title") or "课程作业",
            "reason": "这项教师任务最接近截止时间，应优先完成。",
            "reasonCode": "NEAREST_ASSIGNMENT_DUE",
            "estimatedMinutes": minutes,
            "saved": bool(submission),
            "savedState": "作答草稿已保存" if submission else "尚未开始作答",
            "dueAt": due,
            "href": f"/learning/assignments/{item['id']}",
            "state": activity_state(submission.get("status")),
            "context": {
                "courseId": item.get("dojoReferenceId"),
                "courseName": item.get("courseName"),
                "assignmentId": item.get("id"),
                "dueAt": due,
            },
        }
    if recommendations:
        item = recommendations[0]
        return {
            "type": "PRACTICE",
            "label": "开始巩固",
            "title": item.get("exercise") or "能力巩固练习",
            "reason": item.get("reason") or "已有学习证据表明这项练习适合作为下一步。",
            "reasonCode": "EVIDENCE_BASED_RECOMMENDATION",
            "estimatedMinutes": 15,
            "saved": False,
            "savedState": "尚未开始",
            "dueAt": None,
            "href": item.get("url") or "/guide",
            "state": "NOT_STARTED",
            "context": {
                "courseId": item.get("courseId"),
                "courseName": item.get("course"),
            },
        }
    course = next((item for item in courses if item.get("nextItem")), None)
    if course:
        item = course["nextItem"]
        return {
            "type": "COURSE_ITEM",
            "label": "继续课程",
            "title": item.get("name") or "下一项课程内容",
            "reason": "这是课程路径中下一项尚未完成的必修内容。",
            "reasonCode": "COURSE_SEQUENCE_NEXT",
            "estimatedMinutes": 20,
            "saved": False,
            "savedState": "尚未开始",
            "dueAt": None,
            "href": item.get("workspaceUrl") or course["learningUrl"],
            "state": "NOT_STARTED",
            "context": {
                "courseId": course["id"],
                "courseName": course["name"],
                "challengeId": item.get("id"),
            },
        }
    if courses:
        course = courses[0]
        return {
            "type": "COURSE_REVIEW",
            "label": "查看学习进展",
            "title": course["name"],
            "reason": "当前课程没有待完成的必修实验，可以复盘证据或选择选修内容。",
            "reasonCode": "COURSE_REQUIRED_ITEMS_COMPLETE",
            "estimatedMinutes": 5,
            "saved": True,
            "savedState": "课程必修内容已完成",
            "dueAt": None,
            "href": course["learningUrl"],
            "state": "COMPLETED",
            "context": {"courseId": course["id"], "courseName": course["name"]},
        }
    return {
        "type": "JOIN_COURSE",
        "label": "加入第一门课程",
        "title": "使用课程码进入教师的课程",
        "reason": "加入课程后，这里会根据截止时间、进度和已保存状态给出唯一下一步。",
        "reasonCode": "NO_ENROLLMENT",
        "estimatedMinutes": 1,
        "saved": False,
        "savedState": "加入后自动建立学习路径",
        "dueAt": None,
        "href": "/student#join-course",
        "state": "NOT_STARTED",
        "context": {},
    }


def _student_course_access(dojo, user):
    if dojo is None or user is None:
        return False
    if getattr(user, "type", None) == "admin":
        return True
    if dojo.official or (dojo.type == "public" and dojo.password is None):
        return True
    return DojoUsers.query.filter_by(
        dojo_id=dojo.dojo_id,
        user_id=user.id,
    ).first() is not None


def _student_course_manage(dojo, user):
    if dojo is None or user is None:
        return False
    if getattr(user, "type", None) == "admin":
        return True
    return DojoAdmins.query.filter_by(
        dojo_id=dojo.dojo_id,
        user_id=user.id,
    ).first() is not None


def _resource_reference_parts(value, expected):
    value = str(value or "").strip().strip("/")
    if not value:
        return None
    parts = value.split(":")
    if len(parts) != expected:
        parts = value.split("/")
    if len(parts) != expected or not all(parts):
        return None
    return parts


def _student_historical_resource(user, object_type, object_id):
    """Resolve old agent cards without relying on bounded snapshot lists.

    Guide messages are durable, while the model snapshot is intentionally bounded.
    A valid older item must therefore be checked against its authoritative table and
    current visibility rules before it is described as missing.
    """

    kind = str(object_type or "").strip().lower()
    reference = str(object_id or "").strip()
    result = {
        "status": "UNRESOLVED",
        "href": None,
        "reasonCode": "REFERENCE_NOT_RESOLVED",
        "title": None,
    }

    def course_from_reference(value):
        if re.fullmatch(r"-?\d+", str(value or "")):
            return Dojos.query.filter_by(dojo_id=int(value)).first()
        try:
            return Dojos.from_id(value).first()
        except (TypeError, ValueError):
            return None

    if kind == "course":
        dojo = course_from_reference(reference)
        if dojo is None:
            return {**result, "status": "DELETED", "reasonCode": "COURSE_NOT_FOUND"}
        if not _student_course_access(dojo, user):
            return {**result, "status": "FORBIDDEN", "reasonCode": "COURSE_ACCESS_REQUIRED"}
        if isinstance(dojo.data, dict) and dojo.data.get("archived"):
            return {**result, "status": "ARCHIVED", "reasonCode": "COURSE_ARCHIVED", "title": dojo.name}
        return {
            **result,
            "status": "AVAILABLE",
            "href": f"/{quote(dojo.reference_id, safe='~')}",
            "reasonCode": None,
            "title": dojo.name,
        }

    if kind in {"module", "challenge", "simulation", "course_material"}:
        expected = 2 if kind == "module" else 3
        parts = _resource_reference_parts(reference, expected)
        if parts is None:
            return {**result, "status": "INVALID", "reasonCode": "INVALID_RESOURCE_ID"}
        dojo = course_from_reference(parts[0])
        if dojo is None:
            return {**result, "status": "DELETED", "reasonCode": "COURSE_NOT_FOUND"}
        if not _student_course_access(dojo, user):
            return {**result, "status": "FORBIDDEN", "reasonCode": "COURSE_ACCESS_REQUIRED"}
        if isinstance(dojo.data, dict) and dojo.data.get("archived"):
            return {**result, "status": "ARCHIVED", "reasonCode": "COURSE_ARCHIVED", "title": dojo.name}

        module = None
        if kind == "course_material":
            try:
                module_index = int(parts[1])
                resource_index = int(parts[2])
            except (TypeError, ValueError):
                return {**result, "status": "INVALID", "reasonCode": "INVALID_RESOURCE_ID"}
            module = next(
                (item for item in dojo.modules if item.module_index == module_index),
                None,
            )
        else:
            module = next((item for item in dojo.modules if item.id == parts[1]), None)
        if module is None:
            return {**result, "status": "DELETED", "reasonCode": "MODULE_NOT_FOUND"}
        can_manage_course = _student_course_manage(dojo, user)
        if not can_manage_course and not module.visible():
            return {**result, "status": "FORBIDDEN", "reasonCode": "MODULE_NOT_AVAILABLE", "title": module.name}

        module_href = (
            f"/{quote(dojo.reference_id, safe='~')}/{quote(module.id, safe='')}"
        )
        if kind == "module":
            return {
                **result,
                "status": "AVAILABLE",
                "href": module_href,
                "reasonCode": None,
                "title": module.name,
            }
        if kind == "course_material":
            resource = next(
                (
                    item
                    for item in module.resources
                    if item.resource_index == resource_index
                ),
                None,
            )
            if resource is None:
                return {**result, "status": "DELETED", "reasonCode": "MATERIAL_NOT_FOUND"}
            if not can_manage_course and not resource.visible:
                return {**result, "status": "FORBIDDEN", "reasonCode": "MATERIAL_NOT_AVAILABLE", "title": resource.name}
            return {
                **result,
                "status": "AVAILABLE",
                "href": f"{module_href}#resource-{resource.resource_index}",
                "reasonCode": None,
                "title": resource.name,
            }

        challenge = next(
            (item for item in module.challenges if item.id == parts[2]),
            None,
        )
        if challenge is None or not is_supported_exercise(challenge):
            return {**result, "status": "DELETED", "reasonCode": "CHALLENGE_NOT_FOUND"}
        if not can_manage_course and not challenge.visible():
            return {**result, "status": "FORBIDDEN", "reasonCode": "CHALLENGE_NOT_AVAILABLE", "title": challenge.name}
        return {
            **result,
            "status": "AVAILABLE",
            "href": f"{module_href}/{quote(challenge.id, safe='')}",
            "reasonCode": None,
            "title": challenge.name,
        }

    if kind == "artifact":
        artifact = TeachingArtifacts.query.filter_by(id=reference).first()
        if artifact is None:
            return {**result, "status": "DELETED", "reasonCode": "ARTIFACT_NOT_FOUND"}
        status = str(artifact.status or "").upper()
        if status == "DELETED":
            return {**result, "status": "DELETED", "reasonCode": "ARTIFACT_DELETED", "title": artifact.title}
        if status == "ARCHIVED":
            state = "ARCHIVED" if artifact.owner_id == user.id else "FORBIDDEN"
            reason = "ARTIFACT_ARCHIVED" if state == "ARCHIVED" else "ARTIFACT_ACCESS_REQUIRED"
            return {**result, "status": state, "reasonCode": reason, "title": artifact.title}
        permitted = artifact.owner_id == user.id
        if not permitted and status == "PUBLISHED" and artifact.dojo is not None:
            permitted = _student_course_access(artifact.dojo, user)
        if not permitted:
            return {**result, "status": "FORBIDDEN", "reasonCode": "ARTIFACT_ACCESS_REQUIRED", "title": artifact.title}
        return {
            **result,
            "status": "AVAILABLE",
            "href": f"/learning/artifacts/{quote(artifact.id, safe='')}",
            "reasonCode": None,
            "title": artifact.title,
        }

    if kind == "assignment":
        assignment = TeachingAssignments.query.filter_by(id=reference).first()
        if assignment is None:
            return {**result, "status": "DELETED", "reasonCode": "ASSIGNMENT_NOT_FOUND"}
        permitted = (
            str(assignment.status or "").upper() in {"PUBLISHED", "CLOSED"}
            and _student_course_access(assignment.dojo, user)
        )
        if not permitted:
            return {**result, "status": "FORBIDDEN", "reasonCode": "ASSIGNMENT_NOT_AVAILABLE", "title": assignment.title}
        return {
            **result,
            "status": "AVAILABLE",
            "href": f"/learning/assignments/{quote(assignment.id, safe='')}",
            "reasonCode": None,
            "title": assignment.title,
        }

    if kind == "workspace":
        workspace = SelfLearningWorkspaces.query.filter_by(id=reference).first()
        if workspace is None:
            return {**result, "status": "DELETED", "reasonCode": "WORKSPACE_NOT_FOUND"}
        if workspace.student_id != user.id:
            return {**result, "status": "FORBIDDEN", "reasonCode": "WORKSPACE_ACCESS_REQUIRED", "title": workspace.title}
        if str(workspace.status or "").upper() == "ARCHIVED":
            return {**result, "status": "ARCHIVED", "reasonCode": "WORKSPACE_ARCHIVED", "title": workspace.title}
        return {
            **result,
            "status": "AVAILABLE",
            "href": f"/learning/extend?workspace={quote(workspace.id, safe='')}",
            "reasonCode": None,
            "title": workspace.title,
        }

    if kind in {"", "resource", "link"}:
        return result
    return {**result, "status": "INVALID", "reasonCode": "UNSUPPORTED_RESOURCE_TYPE"}


def _legacy_resource_reference_from_url(value):
    """Recover a structured reference from URLs written by older guide replies."""

    normalized = student_resource_url_key(value)
    if not normalized:
        return None
    parsed = urlsplit(normalized)
    segments = [unquote(item) for item in parsed.path.split("/") if item]
    if len(segments) == 3 and segments[:2] == ["learning", "artifacts"]:
        return "artifact", segments[2]
    if len(segments) == 3 and segments[:2] == ["learning", "assignments"]:
        return "assignment", segments[2]
    if segments == ["learning", "extend"]:
        workspace_id = (parse_qs(parsed.query).get("workspace") or [""])[0]
        return ("workspace", workspace_id) if workspace_id else None
    if len(segments) == 3 and segments[0] == "dojo" and segments[2] == "learning":
        return "course", segments[1]
    reserved = {
        "admin",
        "api",
        "dojos",
        "guide",
        "hacker",
        "learning",
        "pwncollege_api",
        "settings",
        "student",
        "teacher",
        "workspace",
    }
    if len(segments) == 3 and segments[0] not in reserved:
        return "challenge", ":".join(segments)
    if len(segments) == 2 and segments[0] not in reserved:
        return "module", ":".join(segments)
    if len(segments) == 1 and segments[0] not in reserved:
        return "course", segments[0]
    return None


def _student_resource_recovery(object_type, status):
    kind = str(object_type or "").lower()
    if kind in {"workspace", "artifact"}:
        return {"label": "查看我的学习内容", "href": "/learning/extend"}
    if kind == "assignment":
        return {"label": "查看今日任务", "href": "/student"}
    if kind in {"course", "module", "challenge", "simulation", "course_material"}:
        return {"label": "查看我的课程", "href": "/dojos?tab=mine"}
    label = "返回学习首页" if status in {"INVALID", "UNRESOLVED"} else "查看我的课程"
    return {"label": label, "href": "/student" if label == "返回学习首页" else "/dojos?tab=mine"}


def _appeal_view(appeal):
    return {
        "id": appeal.id,
        "assessmentId": appeal.assessment_id,
        "attemptId": appeal.assessment.attempt_id,
        "userId": appeal.user_id,
        "username": appeal.user.name,
        "reason": appeal.reason,
        "status": appeal.status,
        "resolution": appeal.resolution,
        "reviewerId": appeal.reviewer_id,
        "created": appeal.created.isoformat() + "Z",
        "resolved": appeal.resolved.isoformat() + "Z" if appeal.resolved else None,
    }
