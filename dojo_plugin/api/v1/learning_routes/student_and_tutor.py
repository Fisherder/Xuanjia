"""Student overview, attempt, tutor, guide, and appeal routes."""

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

from ._namespace import (
    learning_namespace,
    logger,
)
from .common import (
    _appeal_view,
    _attempt_or_404,
    _attempt_view,
    _course_view,
    _dojo_challenge_for_attempt,
    _learning_profile_summary,
    _student_assignments,
    _student_next_action,
)

@learning_namespace.route("/overview")
class LearningOverview(Resource):
    @authed_only
    def get(self):
        user = get_current_user()
        from ....models import Dojos

        view_mode = str(request.args.get("view") or "full").lower()
        if view_mode not in {"full", "home", "today", "navigation"}:
            view_mode = "full"
        compact = view_mode != "full"
        membership_rows = DojoUsers.query.filter_by(user_id=user.id).all()
        membership_by_dojo = {row.dojo_id: row for row in membership_rows}
        viewable = Dojos.viewable(user=user).options(
            selectinload(Dojos.modules).selectinload(DojoModules.challenges)
        )
        if compact and membership_by_dojo:
            dojos = viewable.filter(
                Dojos.dojo_id.in_(list(membership_by_dojo))
            ).all()
        elif compact and getattr(user, "type", None) != "admin":
            dojos = []
        elif compact:
            dojos = viewable.limit(30).all()
        else:
            dojos = viewable.all()
        dojo_ids = [dojo.dojo_id for dojo in dojos]
        memberships = {
            dojo_id: membership_by_dojo[dojo_id]
            for dojo_id in dojo_ids
            if dojo_id in membership_by_dojo
        }
        solved_by_dojo = {dojo_id: set() for dojo_id in dojo_ids}
        for dojo_id, challenge_id in (
            db.session.query(DojoChallenges.dojo_id, Solves.challenge_id)
            .join(Solves, Solves.challenge_id == DojoChallenges.challenge_id)
            .filter(
                Solves.user_id == user.id,
                Solves.type == Solves.__mapper__.polymorphic_identity,
                DojoChallenges.dojo_id.in_(dojo_ids),
            )
            .all()
        ):
            solved_by_dojo[dojo_id].add(challenge_id)
        submissions_by_dojo = dict(
            db.session.query(DojoChallenges.dojo_id, func.count(Submissions.id))
            .join(
                Submissions,
                Submissions.challenge_id == DojoChallenges.challenge_id,
            )
            .filter(
                Submissions.user_id == user.id,
                DojoChallenges.dojo_id.in_(dojo_ids),
            )
            .group_by(DojoChallenges.dojo_id)
            .all()
        )
        courses = [
            _course_view(
                dojo,
                user,
                memberships.get(dojo.dojo_id),
                solved_by_dojo[dojo.dojo_id],
                submissions_by_dojo.get(dojo.dojo_id, 0),
                include_modules=view_mode not in {"home", "today"},
                compact=view_mode == "home",
            )
            for dojo in dojos
        ]
        enrolled_courses = [course for course in courses if course["enrolled"]]
        available_courses = [course for course in courses if not course["enrolled"]]
        presented_enrolled_courses = (
            enrolled_courses[:12] if view_mode == "home" else enrolled_courses
        )
        if view_mode == "navigation":
            return {
                "success": True,
                "state": "READY" if enrolled_courses else "EMPTY",
                "membershipStatus": "ENROLLED" if enrolled_courses else "NOT_ENROLLED",
                "courses": enrolled_courses,
            }
        component_status = {
            "courses": "READY",
            "assignments": "READY",
            "profile": "READY",
            "workspace": "READY",
        }
        try:
            assignments = _student_assignments(
                user,
                list(memberships),
                limit=30 if view_mode in {"home", "today"} else 100,
            )
        except Exception:
            logger.exception("Unable to load student assignments")
            assignments = []
            component_status["assignments"] = "DEGRADED"
        raw_active = active_attempt(user.id)
        active = None
        stale_context = None
        if raw_active is not None:
            challenge = raw_active.dojo_challenge
            if (
                raw_active.dojo_id in memberships
                and challenge is not None
                and challenge.visible()
            ):
                active = raw_active
            else:
                stale_context = {
                    "state": "STALE",
                    "message": "上一次实验所属课程已不可用，已停止把它作为今天的下一步。",
                    "recovery": {
                        "label": "清除旧记录并重新计算",
                        "method": "DELETE",
                        "href": "/learning/attempts/current",
                    },
                }
        active_view = _attempt_view(active) if active else None
        try:
            profile = (
                _learning_profile_summary(user, dojos)
                if view_mode in {"home", "today"}
                else learning_profile_context(user)
            )
        except Exception:
            logger.exception("Unable to load student learning profile")
            profile = {"summary": {}, "skills": [], "recommendations": [], "recentAttempts": []}
            component_status["profile"] = "DEGRADED"
        skills = profile.get("skills") or []
        normalized_skills = [
            {
                **item,
                "masteryState": mastery_state(
                    item.get("mastery"),
                    evidence_count=item.get("evidenceCount"),
                ),
            }
            for item in skills
        ]
        try:
            workspace = (
                {
                    "count": SelfLearningWorkspaces.query.filter(
                        SelfLearningWorkspaces.student_id == user.id,
                        SelfLearningWorkspaces.status != "ARCHIVED",
                    ).count()
                }
                if view_mode in {"home", "today"}
                else student_agent_snapshot(user)
            )
        except Exception:
            logger.exception("Unable to load student agent snapshot")
            workspace = {
                "memory": [],
                "workspaces": [],
                "courses": [],
                "courseMaterials": [],
                "assignments": [],
                "publishedArtifacts": [],
                "personalArtifacts": [],
                "policy": {"role": "student"},
            }
            component_status["workspace"] = "DEGRADED"
        recommendations = (profile.get("recommendations") or [])[:6]
        next_action = _student_next_action(
            active=active_view,
            assignments=assignments,
            courses=enrolled_courses,
            recommendations=recommendations,
        )
        degraded = any(value == "DEGRADED" for value in component_status.values())
        state = (
            "DEGRADED"
            if degraded
            else "ONBOARDING"
            if not enrolled_courses
            else "EMPTY"
            if not any(course["publishedItemCount"] for course in enrolled_courses)
            and not assignments
            else "READY"
        )
        evidence_values = [
            item["masteryState"]
            for item in normalized_skills
            if item["masteryState"]["state"] != "UNKNOWN"
        ]
        return {
            "success": True,
            "state": state,
            "experience": student_ux_rollout(user.id),
            "components": component_status,
            "membershipStatus": "ENROLLED" if enrolled_courses else "NOT_ENROLLED",
            "nextAction": next_action,
            "currentItem": active_view or next_action.get("context"),
            "courses": [] if view_mode == "home" else courses,
            "enrolledCourses": presented_enrolled_courses,
            "availableCourses": [] if view_mode == "home" else available_courses,
            "summary": {
                "enrolledCourses": len(enrolled_courses),
                "availableCourses": len(available_courses),
                "modules": sum(course["moduleCount"] for course in enrolled_courses),
                "publishedItems": sum(
                    course["publishedItemCount"] for course in enrolled_courses
                ),
                "completedItems": sum(
                    course["solveCount"] for course in enrolled_courses
                ),
                "submissions": sum(
                    course["submissionCount"] for course in enrolled_courses
                ),
            },
            "activeAttempt": active_view,
            "staleContext": stale_context,
            "assignments": assignments,
            "masterySummary": {
                "state": "AVAILABLE" if evidence_values else "UNKNOWN",
                "label": "已有可核验学习证据" if evidence_values else "完成一次实训后形成能力判断",
                "evidencedSkills": len(evidence_values),
                "totalSkills": len(normalized_skills),
            },
            "profile": {
                "summary": profile.get("summary") or {},
                "weakestSkills": sorted(
                    normalized_skills,
                    key=lambda item: (
                        item["masteryState"]["value"] is None,
                        item["masteryState"]["value"] or 0,
                        -item.get("evidenceCount", 0),
                    ),
                )[:5],
                "strongestSkills": sorted(
                    normalized_skills,
                    key=lambda item: (
                        item["masteryState"]["value"] is None,
                        -(item["masteryState"]["value"] or 0),
                        -item.get("evidenceCount", 0),
                    ),
                )[:3],
                "recommendations": recommendations,
                "recentAttempts": (profile.get("recentAttempts") or [])[:8],
            },
            "workspace": workspace,
        }


@learning_namespace.route("/telemetry")
class LearningExperienceTelemetry(Resource):
    @authed_only
    def post(self):
        user = get_current_user()
        body = request.get_json(silent=True) or {}
        try:
            properties = sanitize_telemetry(body.get("event"), body.get("properties"))
        except ValueError as exc:
            return error_contract(
                "INVALID_TELEMETRY",
                exc,
                label="返回今天",
                href="/student",
                request_id=request.headers.get("X-Request-ID"),
            ), 400
        db.session.add(
            LearningAuditEvents(
                actor_id=user.id,
                action=f"student.telemetry.{body['event']}",
                resource_type="student_experience",
                resource_id=str(user.id),
                outcome="ALLOW",
                details=properties,
            )
        )
        db.session.commit()
        return {"success": True, "data": {"accepted": True}}, 202


@learning_namespace.route("/attempts/current")
class CurrentLearningAttempt(Resource):
    @authed_only
    def get(self):
        user = get_current_user()
        challenge = get_current_dojo_challenge(user)
        attempt = active_attempt(user.id, challenge) if challenge else active_attempt(user.id)
        if attempt is not None:
            sync_live_progress(attempt, get_current_container(user))
            db.session.commit()
        return {
            "success": True,
            "active": bool(attempt),
            "attempt": _attempt_view(attempt, include_evidence=True) if attempt else None,
        }

    @authed_only
    def delete(self):
        user = get_current_user()
        attempt = active_attempt(user.id)
        if attempt is None:
            return {"success": True, "data": {"cleared": False, "href": "/student"}}
        append_evidence(
            attempt,
            "lab.interrupted",
            {"reason": "student-cleared-stale-context"},
            trust_level=3,
        )
        attempt.status = "INTERRUPTED"
        attempt.completed = datetime.datetime.utcnow()
        db.session.commit()
        return {"success": True, "data": {"cleared": True, "href": "/student"}}


@learning_namespace.route("/attempts/<attempt_id>")
class LearningAttemptDetail(Resource):
    @authed_only
    def get(self, attempt_id):
        return {"success": True, "attempt": _attempt_view(_attempt_or_404(attempt_id), include_evidence=True)}

    @authed_only
    def post(self, attempt_id):
        attempt = _attempt_or_404(attempt_id)
        if attempt.user_id != get_current_user().id:
            abort(403)
        data = request.get_json(silent=True) or {}
        reflection = str(data.get("reflection") or "").strip()
        if reflection:
            save_reflection(attempt, reflection)
        if data.get("submit"):
            append_evidence(
                attempt,
                "attempt.submitted",
                {"reflectionCharacters": len(attempt.reflection or "")},
                trust_level=3,
            )
            attempt.submitted = datetime.datetime.utcnow()
            assessment = assess_attempt(attempt, release_db=True)
            attempt = _attempt_or_404(attempt_id)
        else:
            assessment = None
        db.session.commit()
        return {
            "success": True,
            "attempt": _attempt_view(attempt, include_evidence=True),
            "assessment": assessment_view(assessment) if assessment else None,
        }


@learning_namespace.route("/attempts/<attempt_id>/assess")
class LearningAttemptAssessment(Resource):
    @authed_only
    def post(self, attempt_id):
        attempt = _attempt_or_404(attempt_id)
        if attempt.user_id != get_current_user().id and not _dojo_challenge_for_attempt(attempt).dojo.is_admin():
            abort(403)
        assessment = assess_attempt(
            attempt,
            reviewer_id=(get_current_user().id if attempt.user_id != get_current_user().id else None),
            source=("TEACHER_REVIEW" if attempt.user_id != get_current_user().id else "DETERMINISTIC"),
            release_db=True,
        )
        db.session.commit()
        return {"success": True, "assessment": assessment_view(assessment)}


def _current_tutor_attempt(user):
    attempt = active_attempt(user.id)
    challenge = attempt.dojo_challenge if attempt is not None else None
    if challenge is None or challenge.challenge_id != attempt.challenge_id or not is_supported_exercise(challenge):
        return None
    if challenge.dojo.is_admin(user):
        return attempt
    if not challenge.module.visible() or not challenge.visible():
        return None
    course = Dojos.viewable(user=user).filter(Dojos.dojo_id == attempt.dojo_id).first()
    return attempt if course is not None else None


@learning_namespace.route("/tutor/context")
class LearningTutorContext(Resource):
    @authed_only
    def get(self):
        user = get_current_user()
        attempt = _current_tutor_attempt(user)
        if attempt is None:
            return {"success": True, "attempt": None, "illustrations": []}
        challenge = attempt.dojo_challenge
        history = (
            LearningTutorMessages.query.filter_by(attempt_id=attempt.id, user_id=user.id)
            .with_entities(LearningTutorMessages.role, LearningTutorMessages.content)
            .order_by(LearningTutorMessages.id.desc()).limit(100).all()
        )
        return {
            "success": True,
            "attempt": {
                "id": attempt.id, "epoch": attempt.epoch, "dojoId": challenge.dojo.reference_id,
                "moduleId": challenge.module.id, "challengeId": challenge.id,
                "tutorMessages": [{"role": role, "content": content} for role, content in reversed(history)],
            },
            "illustrations": available_tutor_illustrations(user, attempt),
        }


@learning_namespace.route("/tutor")
class LearningTutor(Resource):
    @authed_only
    def post(self):
        started = time.monotonic()
        stage_started = started
        timings = {}

        def mark(name):
            nonlocal stage_started
            now = time.monotonic()
            timings[name] = round((now - stage_started) * 1000, 1)
            stage_started = now

        user = get_current_user()
        data = request.get_json(silent=True)
        if not isinstance(data, dict) or not isinstance(data.get("question"), str):
            return {"success": False, "error": "请输入本轮的教学问题"}, 400
        allowed_keys = {
            "question",
            "attemptId",
            "teachingImage",
            "hintLevel",
            "guidanceLevel",
            "dojo",
            "moduleIndex",
            "itemId",
            "itemTitle",
            "socraticNoAnswerLeak",
        }
        if set(data) - allowed_keys:
            return {"success": False, "error": "本轮仅支持文字问题和所选课程插图"}, 400
        question = data["question"].strip()
        if re.search(r"data\s*:\s*image/|[A-Za-z0-9+/]{256,}", question, re.IGNORECASE):
            return {"success": False, "error": "请从当前课堂的插图列表选择图片"}, 400
        attempt = _current_tutor_attempt(user)
        mark("attemptLookup")
        if attempt is None or ("attemptId" in data and data["attemptId"] != attempt.id):
            return {"success": False, "error": "当前题目会话已变化，请重新打开学习助手"}, 409
        if not question:
            return {"success": False, "error": "问题不能为空"}, 400
        image = None
        if "teachingImage" in data:
            if "attemptId" not in data:
                return {"success": False, "error": "请选择当前练习的教学插图"}, 400
            try:
                image = resolve_tutor_illustration(user, attempt, data["teachingImage"])
            except PermissionError as error:
                return {"success": False, "error": str(error)}, 403
            except ValueError as error:
                return {"success": False, "error": str(error)}, 400
        attempt_id = attempt.id
        user_id = user.id
        if "__name__" in globals():
            from ....learning.ai_cache import check_ai_rate_limit, redis_lease

            allowed, limit_error = check_ai_rate_limit("tutor", user_id)
            if not allowed:
                return {"success": False, "error": limit_error}, 429
            with redis_lease(f"lock:ai_turn:{user_id}:tutor:{attempt_id}", ttl_seconds=100) as acquired:
                if not acquired:
                    return {"success": False, "error": "上一轮提问正在处理中，请稍候片刻"}, 409
                profile = LearningChallengeProfiles.query.get(attempt.challenge_id)
                reply = tutor_reply(attempt, user, question, profile, teaching_image=image, release_db=True)
                mark("tutor")
                db.session.commit()
                mark("commit")
        else:
            profile = LearningChallengeProfiles.query.get(attempt.challenge_id)
            reply = tutor_reply(attempt, user, question, profile, teaching_image=image)
            mark("tutor")
            db.session.commit()
            mark("commit")
        timings["total"] = round((time.monotonic() - started) * 1000, 1)
        logger.info(
            "tutor route timings user=%s attempt=%s stages=%s",
            user_id,
            attempt_id,
            json.dumps(timings, ensure_ascii=False, sort_keys=True),
        )
        return {"success": True, "reply": reply, "timings": timings}


def _guide_thread_or_404(thread_id, user):
    thread = LearningGuideThreads.query.get_or_404(thread_id)
    if thread.user_id != user.id:
        abort(403)
    return thread


@learning_namespace.route("/guide")
class LearningGuide(Resource):
    @authed_only
    def get(self):
        user = get_current_user()
        view = str(request.args.get("view") or "active").strip().lower()
        if view not in {"active", "archived", "all"}:
            return {"success": False, "error": "对话视图无效"}, 400
        query = LearningGuideThreads.query.filter_by(user_id=user.id)
        if view == "active":
            query = query.filter_by(status="ACTIVE")
        elif view == "archived":
            query = query.filter_by(status="ARCHIVED")
        rows = (
            query
            .order_by(LearningGuideThreads.updated.desc())
            .limit(120)
            .all()
        )
        text_query = str(request.args.get("q") or "").strip().casefold()
        if text_query:
            rows = [
                thread
                for thread in rows
                if text_query in str(thread.title or "").casefold()
                or any(
                    text_query in str(message.content or "").casefold()
                    for message in thread.messages[-12:]
                )
            ]
        threads = sorted(
            rows,
            key=lambda thread: (
                not bool((thread.context or {}).get("pinned")),
                -(thread.updated.timestamp() if thread.updated else 0),
            ),
        )[:60]
        requested = str(request.args.get("threadId") or "").strip()
        selected = _guide_thread_or_404(requested, user) if requested else None
        if selected is None and threads:
            selected = threads[0]
        profile = learning_profile_context(user)
        selected_view = guide_thread_view(selected, include_messages=True) if selected else None
        reference_options = guide_reference_options(
            user, profile, selected_view["referenceIds"] if selected_view else (),
        )
        visible_reference_ids = {item["id"] for item in reference_options}
        if selected_view:
            selected_view["referenceIds"] = [
                reference_id for reference_id in selected_view["referenceIds"]
                if reference_id in visible_reference_ids
            ]
        guide_skills = [
            {
                **item,
                "masteryState": mastery_state(
                    item.get("mastery"),
                    evidence_count=item.get("evidenceCount"),
                ),
            }
            for item in profile.get("skills") or []
        ]
        active = next(
            (
                attempt
                for attempt in profile.get("recentAttempts") or []
                if attempt.get("status") == "ACTIVE" and attempt.get("referenceId") in visible_reference_ids
            ),
            None,
        )
        quick_prompts = [
            "根据我最近的学习情况，帮我安排下一次 45 分钟练习。",
            "我目前最薄弱的能力是什么？应该怎样补强？",
            "总结我最近几次练习的进步和重复出现的问题。",
        ]
        if upstream_enabled():
            quick_prompts.insert(0, "帮我生成一份关于怎样用证据支持结论的个人学习包。")
        if active:
            quick_prompts.insert(
                0,
                f"我正在做“{active.get('exercise')}”，帮我梳理当前思路，但不要直接给答案。",
            )
        return {
            "success": True,
            "threads": [guide_thread_view(thread) for thread in threads],
            "thread": selected_view,
            "profile": {
                "summary": profile.get("summary") or {},
                "activeAttempt": active,
                "weakestSkills": sorted(
                    guide_skills,
                    key=lambda item: (
                        item["masteryState"]["value"] is None,
                        item["masteryState"]["value"] or 0,
                    ),
                )[:3],
                "recommendations": (profile.get("recommendations") or [])[:4],
            },
            "referenceOptions": reference_options,
            "quickPrompts": quick_prompts,
            "workspace": student_agent_snapshot(user),
        }

    @authed_only
    def post(self):
        user = get_current_user()
        data = request.get_json(silent=True) or {}
        question = str(data.get("question") or "").strip()
        if not question:
            return {"success": False, "error": "问题不能为空"}, 400
        thread_id = str(data.get("threadId") or "").strip()
        thread = _guide_thread_or_404(thread_id, user) if thread_id else None
        if thread is not None and thread.status == "ARCHIVED":
            return {
                "success": False,
                "error": "该对话已归档，请恢复后再发送消息。",
            }, 409
        user_id = user.id
        if "__name__" in globals():
            from ....learning.ai_cache import check_ai_rate_limit, redis_lease

            allowed, limit_error = check_ai_rate_limit("guide", user_id)
            if not allowed:
                return {"success": False, "error": limit_error}, 429
            lease_cm = redis_lease(f"lock:ai_turn:{user_id}:guide:{thread_id or 'new'}", ttl_seconds=100)
            release_flag = True
        else:
            from contextlib import nullcontext
            lease_cm = nullcontext(True)
            release_flag = False
        try:
            with lease_cm as acquired:
                if not acquired:
                    return {"success": False, "error": "上一轮对话正在处理中，请稍候片刻"}, 409
                study_package_requested = personal_study_package_requested(question)
                snapshot = student_agent_snapshot(user)
                guide_kwargs = {
                    "references": data.get("references") if "references" in data else None,
                    "agent_context": snapshot,
                    "skip_model": study_package_requested,
                }
                if release_flag:
                    guide_kwargs["release_db"] = True
                result = guide_reply(user, question, thread, **guide_kwargs)
                user = get_current_user()
                tool_calls = [
                    call for call in resolve_tool_calls(question, result.get("toolCalls"))
                    if call["tool"] in {"remember", "forget"}
                ]
                resolved_thread = LearningGuideThreads.query.filter_by(
                    id=result["thread"]["id"],
                    user_id=user.id,
                ).first()
                agent_actions, tool_errors = execute_student_tools(
                    user,
                    resolved_thread,
                    question,
                    tool_calls,
                    snapshot,
                )
                study_package_reply = None
                if bool(study_package_requested):
                    db.session.commit()
                if study_package_requested:
                    try:
                        with db.session.begin_nested():
                            package = create_personal_study_package(user, resolved_thread, question)
                        agent_actions.append(package)
                        study_package_reply = {
                            "package": "个人学习包已生成。打开下方卡片即可阅读讲解和完成文字自检。",
                            "handout": "学习讲义已生成。打开下方卡片即可阅读。",
                            "self_check": "概念自检已生成。打开下方卡片即可作答。",
                        }.get(
                            package.get("studyProduct"),
                            "个人学习包已生成。打开下方卡片即可阅读讲解和完成文字自检。",
                        )
                    except UpstreamTurnError:
                        study_package_reply = "学习包服务暂时不可用。请求已保存在对话中，请稍后重试。"
                    except (ScopeError, ValueError):
                        study_package_reply = "本次个人学习包未能生成。个人学习包仅支持普通概念讲解和文字自检。"
                assistant = LearningGuideMessages.query.filter_by(
                    id=result["message"]["id"],
                    thread_id=resolved_thread.id,
                    user_id=user.id,
                    role="assistant",
                ).first()
                if assistant is not None:
                    if study_package_reply is not None:
                        assistant.content = study_package_reply
                        result["message"]["content"] = study_package_reply
                    assistant.metadata_json = {
                        **(assistant.metadata_json or {}),
                        "agentActions": agent_actions,
                        "toolErrors": tool_errors,
                    }
                    result["message"]["metadata"] = assistant.metadata_json
                resolved_thread.context = {
                    **(resolved_thread.context or {}),
                    "lastAgentActions": [
                        {key: action.get(key) for key in ("type", "id", "title", "url")}
                        for action in agent_actions
                    ],
                }
                result["agentActions"] = agent_actions
                result["toolErrors"] = tool_errors
                result["workspace"] = student_agent_snapshot(user) if agent_actions else snapshot
        except GuideReferenceSelectionError as exception:
            return {"success": False, "error": str(exception)}, 400
        except (ScopeError, ValueError) as exception:
            db.session.rollback()
            return {"success": False, "error": str(exception)}, 400
        db.session.commit()
        return {"success": True, **result}


@learning_namespace.route("/guide/threads")
class LearningGuideThreadCollection(Resource):
    @authed_only
    def post(self):
        thread = new_guide_thread(get_current_user())
        db.session.commit()
        return {
            "success": True,
            "thread": guide_thread_view(thread, include_messages=True),
        }, 201


@learning_namespace.route("/guide/threads/<thread_id>")
class LearningGuideThreadDetail(Resource):
    @authed_only
    def patch(self, thread_id):
        thread = _guide_thread_or_404(thread_id, get_current_user())
        data = request.get_json(silent=True) or {}
        action = str(data.get("action") or "").strip().lower()
        if action == "rename":
            title = str(data.get("title") or "").strip()
            if not title:
                return {"success": False, "error": "对话名称不能为空"}, 400
            thread.title = title[:160]
        elif action in {"pin", "unpin"}:
            thread.context = {
                **(thread.context or {}),
                "pinned": action == "pin",
            }
        elif action == "archive":
            thread.status = "ARCHIVED"
            thread.context = {**(thread.context or {}), "pinned": False}
        elif action == "restore":
            thread.status = "ACTIVE"
        else:
            return {"success": False, "error": "不支持的对话操作"}, 400
        db.session.commit()
        return {
            "success": True,
            "thread": guide_thread_view(thread, include_messages=True),
        }

    @authed_only
    def delete(self, thread_id):
        thread = _guide_thread_or_404(thread_id, get_current_user())
        db.session.delete(thread)
        db.session.commit()
        return {"success": True}


@learning_namespace.route("/guide/memory/<memory_id>")
class LearningGuideMemoryDetail(Resource):
    @authed_only
    def delete(self, memory_id):
        user = get_current_user()
        try:
            row = forget_memory(user, memory_id)
            db.session.commit()
            return {"success": True, "memory": memory_view(row)}
        except ScopeError as exception:
            db.session.rollback()
            return {"success": False, "error": str(exception)}, 404


@learning_namespace.route("/evidence")
class LearningEvidenceIngest(Resource):
    @authed_only_cli
    @authed_only
    def post(self):
        user = get_current_user()
        challenge = get_current_dojo_challenge(user)
        attempt = active_attempt(user.id, challenge) if challenge else None
        if not attempt:
            return {"success": False, "error": "当前 workspace 没有活动 attempt"}, 409
        data = request.get_json(silent=True) or {}
        event_type = str(data.get("type") or "")
        if event_type not in ALLOWED_WORKSPACE_EVENTS:
            return {"success": False, "error": "不允许的 workspace 证据类型"}, 400
        event = append_evidence(
            attempt,
            event_type,
            data.get("payload") if isinstance(data.get("payload"), dict) else {},
            source="WORKSPACE",
            trust_level=2,
        )
        db.session.commit()
        return {"success": True, "event": event_view(event)}


@learning_namespace.route("/assessments/<assessment_id>/appeals")
class LearningAssessmentAppeal(Resource):
    @authed_only
    def post(self, assessment_id):
        assessment = LearningAssessments.query.get_or_404(assessment_id)
        attempt = _attempt_or_404(assessment.attempt_id)
        user = get_current_user()
        if attempt.user_id != user.id:
            abort(403)
        reason = str((request.get_json(silent=True) or {}).get("reason") or "").strip()
        if len(reason) < 10:
            return {"success": False, "error": "申诉理由至少需要 10 个字符"}, 400
        appeal = LearningAppeals(assessment_id=assessment.id, user_id=user.id, reason=reason[:12000])
        db.session.add(appeal)
        db.session.commit()
        return {"success": True, "appeal": _appeal_view(appeal)}, 201


@learning_namespace.route("/dojos/<dojo>/appeals")
class LearningDojoAppeals(Resource):
    @authed_only
    @dojo_route
    @dojo_admins_only
    def get(self, dojo):
        appeals = (
            LearningAppeals.query.join(LearningAssessments)
            .join(LearningAttempts)
            .filter(LearningAttempts.dojo_id == dojo.dojo_id)
            .order_by(LearningAppeals.created.desc())
            .all()
        )
        return {"success": True, "appeals": [_appeal_view(appeal) for appeal in appeals]}


@learning_namespace.route("/appeals/<appeal_id>")
class LearningAppealDetail(Resource):
    @authed_only
    def patch(self, appeal_id):
        appeal = LearningAppeals.query.get_or_404(appeal_id)
        attempt = appeal.assessment.attempt
        challenge = _dojo_challenge_for_attempt(attempt)
        if not challenge.dojo.is_admin(get_current_user()):
            abort(403)
        data = request.get_json(silent=True) or {}
        status = str(data.get("status") or "RESOLVED").upper()
        if status not in {"RESOLVED", "REJECTED"}:
            return {"success": False, "error": "状态必须是 RESOLVED 或 REJECTED"}, 400
        reviewer_id = get_current_user().id
        appeal.status = status
        appeal.resolution = str(data.get("resolution") or "")[:12000]
        appeal.reviewer_id = reviewer_id
        appeal.resolved = datetime.datetime.utcnow()
        resolution_text = appeal.resolution
        if status == "RESOLVED" and data.get("reassess", True):
            assessment = assess_attempt(attempt, reviewer_id=reviewer_id, source="APPEAL_REVIEW", release_db=True)
            appeal = LearningAppeals.query.get_or_404(appeal_id)
            if resolution_text:
                assessment.feedback = resolution_text
        db.session.add(
            LearningAuditEvents(
                actor_id=reviewer_id,
                action="appeal.resolve",
                resource_type="learning_appeal",
                resource_id=appeal.id,
                outcome="ALLOW",
                details={"status": status},
            )
        )
        db.session.commit()
        return {"success": True, "appeal": _appeal_view(appeal)}
