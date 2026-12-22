"""Draft authoring, job execution, validation, and publishing routes."""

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
    AUTHORING_JOB_STEPS,
    AuthoringJobCanceled,
    learning_namespace,
    logger,
)

def _draft_or_404(draft_id):
    draft = LearningDrafts.query.get_or_404(draft_id)
    if draft.status == "DELETED" or is_retired_exercise(
        (draft.spec or {}).get("exerciseMode")
    ):
        abort(404)
    if not draft.dojo.is_admin(get_current_user()):
        abort(403)
    return draft


def _runtime_draft_conflict(draft):
    challenge = linked_runtime_challenge(draft)
    return {
        "success": False,
        "code": "EXISTING_RUNTIME",
        "error": "此记录对应现有 Windows 实验，请打开实验并使用原有 check.cmd 核验，不适用 Linux 新题生成检查。",
        "runtimeUrl": runtime_url(challenge),
    }, 409


def _authoring_job_or_404(job_id):
    job = LearningAuthoringJobs.query.get_or_404(job_id)
    if not job.dojo.is_admin(get_current_user()):
        abort(403)
    if not _supported_authoring_job(job):
        abort(404)
    return job


def _supported_authoring_job(job):
    if job.draft is not None:
        return is_supported_exercise((job.draft.spec or {}).get("exerciseMode"))
    request_json = job.request_json if isinstance(job.request_json, dict) else {}
    constraints = request_json.get("constraints")
    constraints = constraints if isinstance(constraints, dict) else {}
    return is_supported_exercise(
        constraints.get("exerciseMode") or constraints.get("exercise_mode")
    )


def _container_authoring_constraints(value):
    constraints = dict(value) if isinstance(value, dict) else {}
    requested = exercise_mode(constraints.get("exerciseMode") or constraints.get("exercise_mode"))
    constraints["exerciseMode"] = requested if is_supported_exercise(requested) else "CONTAINER"
    constraints.pop("exercise_mode", None)
    if constraints["exerciseMode"] == "CONTAINER":
        constraints.pop("simulation", None)
    return constraints


def _authoring_batch_view(request_json):
    request_json = request_json if isinstance(request_json, dict) else {}
    constraints = request_json.get("constraints")
    if not isinstance(constraints, dict):
        constraints = {}
    raw_batch = request_json.get("batch")
    if not isinstance(raw_batch, dict):
        raw_batch = {}
    batch_id = str(raw_batch.get("id") or constraints.get("batchId") or "").strip()
    try:
        batch_index = int(raw_batch.get("index") or constraints.get("batchIndex") or 1)
    except (TypeError, ValueError):
        batch_index = 1
    try:
        batch_count = int(raw_batch.get("count") or constraints.get("batchCount") or 1)
    except (TypeError, ValueError):
        batch_count = 1
    batch_index = max(1, min(5, batch_index))
    batch_count = max(batch_index, min(5, max(1, batch_count)))
    batch_topic = str(constraints.get("batchTopic") or "").strip()
    if not batch_id:
        return None
    return {
        "id": batch_id,
        "index": batch_index,
        "count": batch_count,
        "topic": batch_topic or None,
    }


def _authoring_job_view(job):
    module = DojoModules.query.filter_by(
        dojo_id=job.dojo_id,
        module_index=job.module_index,
    ).first()
    return {
        "id": job.id,
        "dojoId": job.dojo.reference_id,
        "moduleId": module.id if module else None,
        "authorId": job.author_id,
        "draftId": job.draft_id,
        "kind": job.kind,
        "status": job.status,
        "stage": job.stage,
        "progress": max(0, min(100, int(job.progress or 0))),
        "title": job.title,
        "steps": job.steps or [],
        "error": job.error,
        "created": job.created.isoformat() + "Z",
        "updated": job.updated.isoformat() + "Z",
        "completed": job.completed.isoformat() + "Z" if job.completed else None,
        "batch": _authoring_batch_view(job.request_json),
    }


def _authoring_retryable_model_error(report, spec):
    """Return the first model fallback error that can benefit from a job retry."""

    errors = []

    def collect(value):
        if isinstance(value, dict):
            provider = str(value.get("provider") or "").upper()
            error = str(value.get("error") or "").strip()
            if provider == "MODEL_FALLBACK" and error and error not in errors:
                errors.append(error)
            for child in value.values():
                collect(child)
        elif isinstance(value, list):
            for child in value:
                collect(child)

    collect(report)
    if isinstance(spec, dict):
        collect(spec.get("authoringPipeline") or {})
    if not errors:
        return None
    return "；".join(errors)[:2000]


def _update_authoring_job(
    job_id,
    *,
    stage,
    status,
    message,
    progress,
    label=None,
    details=None,
):
    job = LearningAuthoringJobs.query.get(job_id)
    if not job or job.status in {"COMPLETED", "FAILED", "CANCELED"}:
        return
    steps = [dict(item) for item in (job.steps or [])]
    target = None
    for step in steps:
        if step.get("id") != stage:
            continue
        target = step
        break
    if target is None:
        target = {
            "id": str(stage)[:80],
            "label": str(label or stage)[:240],
            "status": "PENDING",
            "message": "",
        }
        ready_index = next(
            (
                index
                for index, step in enumerate(steps)
                if step.get("id") == "ready"
            ),
            len(steps),
        )
        steps.insert(ready_index, target)
    if label:
        target["label"] = str(label)[:240]
    target["status"] = status
    target["message"] = str(message or "")[:1000]
    target["details"] = details if isinstance(details, dict) else {}
    target["updated"] = datetime.datetime.utcnow().isoformat() + "Z"
    job.status = "RUNNING"
    job.stage = stage
    job.progress = max(job.progress or 0, max(0, min(100, int(progress))))
    job.steps = steps
    db.session.commit()


def _run_authoring_job(app, job_id, progress_observer=None):
    with app.app_context():
        try:
            job = LearningAuthoringJobs.query.get(job_id)
            if not job or job.status != "QUEUED":
                return
            job.status = "RUNNING"
            job.stage = "catalog"
            job.progress = 1
            db.session.commit()

            dojo = job.dojo
            module = DojoModules.query.filter_by(
                dojo_id=job.dojo_id,
                module_index=job.module_index,
            ).one()
            author = Users.query.get(job.author_id)
            payload = dict(job.request_json or {})

            def progress_callback(**progress):
                _update_authoring_job(job_id, **progress)
                if progress_observer is not None:
                    try:
                        progress_observer(**progress)
                    except AuthoringJobCanceled:
                        raise
                    except Exception:
                        db.session.rollback()
                        logger.warning(
                            "Unable to report native authoring progress to durable worker",
                            exc_info=True,
                        )

            if job.kind in {"REVISE", "VALIDATE"}:
                draft = LearningDrafts.query.get(job.draft_id)
                if not draft:
                    raise ValueError("要处理的草稿不存在。")
                if job.kind == "REVISE":
                    revise_draft(
                        draft,
                        str(payload.get("message") or ""),
                        progress_callback=progress_callback,
                    )
            else:
                draft = create_draft(
                    dojo,
                    module,
                    author,
                    str(payload.get("brief") or ""),
                    level=payload.get("level"),
                    constraints=payload.get("constraints"),
                    progress_callback=progress_callback,
                )
            job = LearningAuthoringJobs.query.get(job_id)
            job.draft_id = draft.id
            db.session.commit()
            report = autonomously_validate_draft(
                draft,
                progress_callback=progress_callback,
            )
            blocked = int((report.get("summary") or {}).get("blocked") or 0)
            if report.get("status") != "PASS":
                retryable_model_error = _authoring_retryable_model_error(
                    report,
                    draft.spec,
                )
                if retryable_model_error:
                    _update_authoring_job(
                        job_id,
                        stage="ready",
                        status="RUNNING",
                        message=(
                            "模型服务在构建或复验期间暂时不可用，"
                            "持久任务队列将保留草稿并自动重试。"
                        ),
                        progress=98,
                        details={
                            "blocked": blocked,
                            "retryable": True,
                        },
                    )
                    raise RuntimeError(
                        "Transient authoring model failure: "
                        f"{retryable_model_error}"
                    )
                _update_authoring_job(
                    job_id,
                    stage="ready",
                    status="FAILED",
                    message=(
                        "自主验证已达到安全轮次上限，"
                        f"仍有 {blocked} 项发布门阻断。"
                    ),
                    progress=99,
                    details={
                        "blocked": blocked,
                        "rounds": len(
                            (report.get("autonomousLoop") or {}).get(
                                "rounds"
                            )
                            or []
                        ),
                    },
                )
                job = LearningAuthoringJobs.query.get(job_id)
                job.status = "FAILED"
                job.stage = "ready"
                job.progress = 99
                job.error = (
                    "Agent 已自主执行验证、修改和复验，但在安全轮次上限内"
                    f"仍有 {blocked} 项阻断。草稿和完整轮次记录已保留。"
                )
                job.completed = datetime.datetime.utcnow()
                db.session.commit()
                return
            _update_authoring_job(
                job_id,
                stage="ready",
                status="COMPLETED",
                message=(
                    "全部模型复核和确定性发布门已通过，草稿可由教师审阅并发布。"
                ),
                progress=100,
                details={
                    "rounds": len(
                        (report.get("autonomousLoop") or {}).get("rounds")
                        or []
                    ),
                    "warnings": int(
                        (report.get("summary") or {}).get("warnings") or 0
                    ),
                },
            )
            job = LearningAuthoringJobs.query.get(job_id)
            job.status = "COMPLETED"
            job.stage = "complete"
            job.progress = 100
            job.completed = datetime.datetime.utcnow()
            job.error = None
            db.session.commit()
        except Exception as exception:
            canceled = isinstance(exception, AuthoringJobCanceled)
            if canceled:
                logger.info("Background authoring job %s was canceled", job_id)
            else:
                logger.exception("Background authoring job %s failed", job_id)
            db.session.rollback()
            job = LearningAuthoringJobs.query.get(job_id)
            if job:
                steps = [dict(item) for item in (job.steps or [])]
                for step in steps:
                    if step.get("id") == job.stage or step.get("status") == "RUNNING":
                        step["status"] = "CANCELED" if canceled else "FAILED"
                        step["message"] = (
                            "任务已取消。"
                            if canceled
                            else "该阶段执行失败，已保留此前的完整进度。"
                        )
                        break
                job.steps = steps
                job.status = "CANCELED" if canceled else "FAILED"
                job.stage = "canceled" if canceled else job.stage
                job.error = None if canceled else str(exception)[:4000]
                job.completed = datetime.datetime.utcnow()
                if job.draft_id:
                    draft = LearningDrafts.query.get(job.draft_id)
                    if draft and draft.status == "BUILDING":
                        draft.status = "DRAFT"
                db.session.commit()
            if canceled:
                raise
            raise
        finally:
            db.session.remove()


def _queue_authoring_job(
    *,
    dojo,
    module,
    author,
    title,
    request_json,
    kind="CREATE",
    draft_id=None,
    durable_payload=None,
    action_id=None,
    thread_id=None,
    publish=True,
    commit=True,
):
    steps = [
        {
            "id": step_id,
            "label": label,
            "status": "PENDING",
            "message": "",
        }
        for step_id, label in AUTHORING_JOB_STEPS
    ]
    job = LearningAuthoringJobs(
        dojo_id=dojo.dojo_id,
        module_index=module.module_index,
        author_id=author.id,
        draft_id=draft_id,
        kind=kind,
        title=str(title or "题目生成")[:240],
        request_json=request_json,
        steps=steps,
    )
    db.session.add(job)
    if commit:
        db.session.commit()
    else:
        db.session.flush()
    try:
        # Keep the established authoring API and progress record, but execute
        # the expensive create/revise/validate pipeline in the durable
        # PostgreSQL + Redis Streams worker.  A web-process executor loses work
        # on reload and cannot be recovered after a crash.
        from ....agent_runtime.jobs import enqueue_job

        enqueue_job(
            owner_id=author.id,
            dojo_id=dojo.dojo_id,
            module_index=module.module_index,
            kind="learning.authoring",
            idempotency_key=f"learning-authoring:{job.id}",
            payload={
                **(durable_payload or {}),
                "legacyJobId": job.id,
                "title": job.title,
            },
            thread_id=thread_id,
            action_id=action_id,
            priority=15,
            max_attempts=2,
            publish=publish,
            commit=commit,
        )
    except Exception as exception:
        if commit:
            job.status = "FAILED"
            job.error = str(exception)[:4000]
            job.completed = datetime.datetime.utcnow()
            db.session.commit()
        return job, exception
    return job, None


@learning_namespace.route("/dojos/<dojo>/manual-drafts")
class LearningManualDrafts(Resource):
    @authed_only
    @dojo_route
    @dojo_admins_only
    def post(self, dojo):
        data = request.get_json(silent=True) or {}
        module_id = str(data.get("moduleId") or "").strip()
        module = next((item for item in dojo.modules if item.id == module_id), None)
        if module is None:
            return {"success": False, "error": "请选择有效的目标章节。"}, 400
        try:
            draft = create_manual_draft(
                dojo,
                module,
                get_current_user(),
                data,
            )
            db.session.commit()
        except ValueError as error:
            db.session.rollback()
            return {"success": False, "error": str(error)}, 400
        if data.get("runValidation") is False:
            return {
                "success": True,
                "draft": draft_view(draft),
                "job": None,
            }, 201
        job, error = _queue_authoring_job(
            dojo=dojo,
            module=module,
            author=get_current_user(),
            title=f"检查：{(draft.spec or {}).get('name') or draft.brief}",
            kind="VALIDATE",
            draft_id=draft.id,
            request_json={},
        )
        if error:
            return {
                "success": False,
                "error": "题目草稿已保存，但安全检查暂时无法启动。",
                "draft": draft_view(draft),
                "job": _authoring_job_view(job),
            }, 503
        return {
            "success": True,
            "draft": draft_view(draft),
            "job": _authoring_job_view(job),
        }, 202


@learning_namespace.route("/dojos/<dojo>/authoring")
class LearningAuthoring(Resource):
    @authed_only
    @dojo_route
    @dojo_admins_only
    def get(self, dojo):
        drafts = [
            draft
            for draft in (
            LearningDrafts.query.filter_by(dojo_id=dojo.dojo_id)
            .filter(LearningDrafts.status != "DELETED")
            .order_by(LearningDrafts.updated.desc())
            .limit(300)
            .all()
            )
            if is_supported_exercise((draft.spec or {}).get("exerciseMode"))
        ][:100]
        return {"success": True, "drafts": [draft_view(draft) for draft in drafts]}

    @authed_only
    @dojo_route
    @dojo_admins_only
    def post(self, dojo):
        data = request.get_json(silent=True) or {}
        brief = str(data.get("brief") or "").strip()
        module_id = str(data.get("moduleId") or "")
        if len(brief) < 12:
            return {"success": False, "error": "题目需求至少需要 12 个字符"}, 400
        module = next((item for item in dojo.modules if item.id == module_id), None)
        if not module:
            return {"success": False, "error": "目标模块不存在"}, 404
        constraints = _container_authoring_constraints(data.get("constraints"))
        title = next((line.strip() for line in brief.splitlines() if line.strip()), brief)
        job, error = _queue_authoring_job(
            dojo=dojo,
            module=module,
            author=get_current_user(),
            title=title,
            request_json={
                "brief": brief[:24000],
                "constraints": constraints,
            },
        )
        if error:
            return {
                "success": False,
                "error": "无法启动出题后台任务。",
                "job": _authoring_job_view(job),
            }, 503
        return {
            "success": True,
            "job": _authoring_job_view(job),
        }, 202


@learning_namespace.route("/dojos/<dojo>/authoring/jobs")
class LearningAuthoringJobCollection(Resource):
    @authed_only
    @dojo_route
    @dojo_admins_only
    def get(self, dojo):
        jobs = (
            LearningAuthoringJobs.query.filter_by(dojo_id=dojo.dojo_id)
            .order_by(LearningAuthoringJobs.created.desc())
            .limit(300)
            .all()
        )
        return {
            "success": True,
            "jobs": [
                _authoring_job_view(job)
                for job in jobs
                if _supported_authoring_job(job)
            ][:100],
        }

    @authed_only
    @dojo_route
    @dojo_admins_only
    def post(self, dojo):
        data = request.get_json(silent=True) or {}
        brief = str(data.get("brief") or "").strip()
        module_id = str(data.get("moduleId") or "")
        if len(brief) < 12:
            return {"success": False, "error": "题目需求至少需要 12 个字符"}, 400
        module = next((item for item in dojo.modules if item.id == module_id), None)
        if not module:
            return {"success": False, "error": "目标模块不存在"}, 404
        constraints = _container_authoring_constraints(data.get("constraints"))
        title = next((line.strip() for line in brief.splitlines() if line.strip()), brief)
        job, error = _queue_authoring_job(
            dojo=dojo,
            module=module,
            author=get_current_user(),
            title=title,
            request_json={
                "brief": brief[:24000],
                "constraints": constraints,
            },
        )
        if error:
            return {
                "success": False,
                "error": "无法启动出题后台任务。",
                "job": _authoring_job_view(job),
            }, 503
        return {
            "success": True,
            "job": _authoring_job_view(job),
        }, 202


@learning_namespace.route("/authoring/jobs/<job_id>")
class LearningAuthoringJobDetail(Resource):
    @authed_only
    def get(self, job_id):
        return {
            "success": True,
            "job": _authoring_job_view(_authoring_job_or_404(job_id)),
        }

    @authed_only
    def delete(self, job_id):
        job = _authoring_job_or_404(job_id)
        if job.status not in {"COMPLETED", "FAILED", "CANCELED"}:
            return {
                "success": False,
                "error": "生成任务仍在运行，请等待任务结束后再删除。",
            }, 409
        actor = get_current_user()
        deleted_draft = None
        try:
            if job.draft_id:
                draft = LearningDrafts.query.get(job.draft_id)
                if draft is not None:
                    deleted_draft = delete_draft(draft, actor)
            db.session.add(
                LearningAuditEvents(
                    actor_id=actor.id,
                    action="authoring.job.delete",
                    resource_type="learning_authoring_job",
                    resource_id=job.id,
                    outcome="ALLOW",
                    details={
                        "dojoId": job.dojo.reference_id,
                        "status": job.status,
                        "draftId": (
                            deleted_draft.get("draftId")
                            if deleted_draft
                            else None
                        ),
                    },
                )
            )
            db.session.delete(job)
            db.session.commit()
        except (PermissionError, ValueError) as error:
            db.session.rollback()
            return {
                "success": False,
                "error": str(error),
            }, 403 if isinstance(error, PermissionError) else 409
        return {
            "success": True,
            "deleted": {
                "jobId": job_id,
                "draft": deleted_draft,
            },
            "message": (
                "生成失败的题目已删除。"
                if deleted_draft
                else "失败任务记录已删除。"
            ),
        }


@learning_namespace.route("/drafts/<draft_id>/authoring/jobs")
class LearningDraftRevisionJob(Resource):
    @authed_only
    def post(self, draft_id):
        draft = _draft_or_404(draft_id)
        if linked_runtime_challenge(draft):
            return _runtime_draft_conflict(draft)
        active_job = LearningAuthoringJobs.query.filter(
            LearningAuthoringJobs.draft_id == draft.id,
            LearningAuthoringJobs.status.in_(("QUEUED", "RUNNING")),
        ).first()
        if active_job:
            return {
                "success": False,
                "error": "该草稿已有自主修订任务正在进行。",
                "job": _authoring_job_view(active_job),
            }, 409
        data = request.get_json(silent=True) or {}
        message = str(data.get("message") or "").strip()
        if not message:
            return {"success": False, "error": "修订要求不能为空。"}, 400
        prior_status = draft.status
        prior_validation = draft.validation
        draft.status = "BUILDING"
        draft.validation = {}
        db.session.commit()
        module = DojoModules.query.filter_by(
            dojo_id=draft.dojo_id,
            module_index=draft.module_index,
        ).one()
        job, error = _queue_authoring_job(
            dojo=draft.dojo,
            module=module,
            author=get_current_user(),
            title=f"修订：{(draft.spec or {}).get('name') or draft.brief}",
            kind="REVISE",
            draft_id=draft.id,
            request_json={"message": message[:12000]},
        )
        if error:
            draft.status = prior_status
            draft.validation = prior_validation
            db.session.commit()
            return {
                "success": False,
                "error": "无法启动自主修订任务。",
                "job": _authoring_job_view(job),
            }, 503
        return {"success": True, "job": _authoring_job_view(job)}, 202


@learning_namespace.route("/dojos/<dojo>/imports")
class LearningPackageImport(Resource):
    @authed_only
    @dojo_route
    @dojo_admins_only
    def post(self, dojo):
        data = request.get_json(silent=True) or {}
        package = data.get("package")
        module_id = str(data.get("moduleId") or "")
        module = next((item for item in dojo.modules if item.id == module_id), None)
        if not module or not isinstance(package, dict):
            return {"success": False, "error": "需要有效的 moduleId 和 package 对象"}, 400
        metadata = package.get("metadata") if isinstance(package.get("metadata"), dict) else {}
        spec = package.get("spec") if isinstance(package.get("spec"), dict) else package
        runtime = spec.get("runtime") if isinstance(spec.get("runtime"), dict) else {}
        constraints = {
            "id": metadata.get("slug") or metadata.get("name") or spec.get("id"),
            "title": metadata.get("title") or spec.get("title") or spec.get("name"),
            "description": spec.get("description") or package.get("description"),
            "category": spec.get("category"),
            "difficulty": spec.get("difficulty"),
            "objectives": spec.get("objectives") or spec.get("learningObjectives"),
            "tags": metadata.get("tags") or spec.get("tags"),
            "image": runtime.get("image") or spec.get("image"),
            "runtimeEnvironment": runtime.get("environment") or spec.get("runtimeEnvironment") or spec.get("runtime_environment"),
            "interfaces": runtime.get("interfaces") or spec.get("interfaces"),
            "exerciseMode": (
                spec.get("exerciseMode")
                or runtime.get("mode")
            ),
            "simulation": spec.get("simulation"),
            "starterFiles": spec.get("starterFiles") or [],
            "verificationAnswer": spec.get("verificationAnswer"),
            "externalPackage": {
                "apiVersion": package.get("apiVersion"),
                "kind": package.get("kind"),
            },
        }
        requested_mode = str(constraints.get("exerciseMode") or "CONTAINER").upper()
        if not is_supported_exercise(requested_mode):
            return {
                "success": False,
                "error": "题目包的 exerciseMode 无效。",
                "code": "INVALID_EXERCISE_MODE",
            }, 400
        brief = str(
            data.get("brief")
            or constraints["description"]
            or constraints["title"]
            or "Imported security challenge package"
        )
        normalized_constraints = {
            key: value for key, value in constraints.items() if value is not None
        }
        job, error = _queue_authoring_job(
            dojo=dojo,
            module=module,
            author=get_current_user(),
            title=str(normalized_constraints.get("title") or "导入题目包")[:240],
            request_json={
                "brief": brief[:24000],
                "constraints": normalized_constraints,
                "level": "L3",
            },
        )
        if error:
            return {
                "success": False,
                "error": "无法启动题目包导入任务。",
                "job": _authoring_job_view(job),
            }, 503
        return {"success": True, "job": _authoring_job_view(job)}, 202


@learning_namespace.route("/drafts/<draft_id>")
class LearningDraftDetail(Resource):
    @authed_only
    def get(self, draft_id):
        return {"success": True, "draft": draft_view(_draft_or_404(draft_id))}

    @authed_only
    def patch(self, draft_id):
        draft = _draft_or_404(draft_id)
        if linked_runtime_challenge(draft):
            return _runtime_draft_conflict(draft)
        if draft.published_challenge_id is not None or draft.status == "PUBLISHED":
            return {
                "success": False,
                "error": "已发布题目请在课程题目管理中修改名称。",
            }, 409
        active_job = LearningAuthoringJobs.query.filter(
            LearningAuthoringJobs.draft_id == draft.id,
            LearningAuthoringJobs.status.in_(("QUEUED", "RUNNING")),
        ).first()
        if active_job:
            return {
                "success": False,
                "error": "该草稿仍在生成或检查，完成后才能修改或移动。",
            }, 409
        body = request.get_json(silent=True)
        body = body if isinstance(body, dict) else {}
        has_name = "name" in body
        has_module = "moduleIndex" in body
        if not has_name and not has_module:
            return {"success": False, "error": "没有可保存的题目变更。"}, 400
        name = str(body.get("name") or "").strip()
        if has_name:
            if not 1 <= len(name) <= 128:
                return {"success": False, "error": "题目名称需包含 1-128 个字符。"}, 400
            spec = copy.deepcopy(draft.spec or {})
            spec["name"] = name
            draft.spec = spec
        previous_module_index = draft.module_index
        if has_module:
            try:
                module_index = int(body.get("moduleIndex"))
            except (TypeError, ValueError):
                return {"success": False, "error": "目标章节无效。"}, 400
            module = DojoModules.query.filter_by(
                dojo_id=draft.dojo_id,
                module_index=module_index,
            ).first()
            if module is None:
                return {"success": False, "error": "目标章节不存在，请刷新页面后重试。"}, 404
            draft.module_index = module_index
        draft.updated = datetime.datetime.utcnow()
        db.session.add(
            LearningAuditEvents(
                actor_id=get_current_user().id,
                action="authoring.draft.update",
                resource_type="learning_draft",
                resource_id=draft.id,
                outcome="ALLOW",
                details={
                    "dojoId": draft.dojo_id,
                    "moduleIndex": draft.module_index,
                    "previousModuleIndex": previous_module_index,
                    "revision": draft.revision,
                    "changedFields": [
                        key
                        for key, changed in (("name", has_name), ("moduleIndex", has_module))
                        if changed
                    ],
                },
            )
        )
        db.session.commit()
        return {
            "success": True,
            "data": {"draft": draft_view(draft, include_private=False)},
        }

    @authed_only
    def delete(self, draft_id):
        draft = _draft_or_404(draft_id)
        try:
            deleted = delete_draft(draft, get_current_user())
            db.session.commit()
        except (PermissionError, ValueError) as error:
            db.session.rollback()
            return {
                "success": False,
                "error": str(error),
            }, 403 if isinstance(error, PermissionError) else 409
        return {
            "success": True,
            "deleted": deleted,
            "message": "未发布题目已删除。",
        }

    @authed_only
    def post(self, draft_id):
        draft = _draft_or_404(draft_id)
        if linked_runtime_challenge(draft):
            return _runtime_draft_conflict(draft)
        active_job = LearningAuthoringJobs.query.filter(
            LearningAuthoringJobs.draft_id == draft.id,
            LearningAuthoringJobs.status.in_(("QUEUED", "RUNNING")),
        ).first()
        if active_job:
            return {
                "success": False,
                "error": "该草稿已有自主任务正在进行。",
                "job": _authoring_job_view(active_job),
            }, 409
        data = request.get_json(silent=True) or {}
        message = str(data.get("message") or "").strip()
        if not message:
            return {"success": False, "error": "教师消息不能为空"}, 400
        prior_status = draft.status
        prior_validation = draft.validation
        draft.status = "BUILDING"
        draft.validation = {}
        db.session.commit()
        module = DojoModules.query.filter_by(
            dojo_id=draft.dojo_id,
            module_index=draft.module_index,
        ).one()
        job, error = _queue_authoring_job(
            dojo=draft.dojo,
            module=module,
            author=get_current_user(),
            title=f"修订：{(draft.spec or {}).get('name') or draft.brief}",
            kind="REVISE",
            draft_id=draft.id,
            request_json={"message": message[:12000]},
        )
        if error:
            draft.status = prior_status
            draft.validation = prior_validation
            db.session.commit()
            return {
                "success": False,
                "error": "无法启动自主修订任务。",
                "job": _authoring_job_view(job),
            }, 503
        return {"success": True, "job": _authoring_job_view(job)}, 202


@learning_namespace.route("/drafts/<draft_id>/student-preview")
class LearningDraftStudentPreview(Resource):
    @authed_only
    def get(self, draft_id):
        return {
            "success": True,
            "data": {
                "preview": draft_student_preview_view(_draft_or_404(draft_id)),
            },
        }


@learning_namespace.route("/drafts/<draft_id>/validate")
class LearningDraftValidation(Resource):
    @authed_only
    def post(self, draft_id):
        draft = _draft_or_404(draft_id)
        if linked_runtime_challenge(draft):
            return _runtime_draft_conflict(draft)
        if draft.status == "PUBLISHED":
            return {"success": False, "error": "已发布草稿无需重复验证。"}, 409
        if (draft.spec or {}).get("preparedRuntime"):
            from ....learning.prepared_drafts import validate_prepared
            try:
                report = validate_prepared(draft, get_current_user())
                db.session.commit()
            except (ValueError, OSError) as error:
                db.session.rollback()
                return {"success": False, "error": str(error)}, 409
            return {"success": True, "validation": report, "completed": True}
        active_job = LearningAuthoringJobs.query.filter(
            LearningAuthoringJobs.draft_id == draft.id,
            LearningAuthoringJobs.status.in_(("QUEUED", "RUNNING")),
        ).first()
        if active_job:
            return {
                "success": False,
                "error": "该草稿已有自主任务正在进行。",
                "job": _authoring_job_view(active_job),
            }, 409
        module = DojoModules.query.filter_by(
            dojo_id=draft.dojo_id,
            module_index=draft.module_index,
        ).one()
        job, error = _queue_authoring_job(
            dojo=draft.dojo,
            module=module,
            author=get_current_user(),
            title=f"复验：{(draft.spec or {}).get('name') or draft.brief}",
            kind="VALIDATE",
            draft_id=draft.id,
            request_json={},
        )
        if error:
            return {
                "success": False,
                "error": "无法启动自主复验任务。",
                "job": _authoring_job_view(job),
            }, 503
        return {"success": True, "job": _authoring_job_view(job)}, 202


@learning_namespace.route("/drafts/<draft_id>/publish")
class LearningDraftPublish(Resource):
    @authed_only
    def post(self, draft_id):
        draft = _draft_or_404(draft_id)
        if linked_runtime_challenge(draft):
            return _runtime_draft_conflict(draft)
        actor = get_current_user()
        try:
            challenge = publish_draft(draft, actor)
            db.session.commit()
        except DraftPublishBusy as error:
            db.session.rollback()
            return {
                "success": False,
                "error": str(error),
                "code": "PUBLISH_IN_PROGRESS",
                "retryAfterMs": 1200,
            }, 409
        except ValueError as error:
            db.session.rollback()
            return {"success": False, "error": str(error), "validation": draft.validation}, 400
        if not (challenge.image or "").startswith(
                (
                    "mac:",
                    "pwncollege-",
                    "pwncollege/",
                    "challenges.pwn.college/",
                )
            ):
            publish_image_pull(challenge.image, dojo_reference_id=challenge.dojo.reference_id)
        solution_run = (
            enqueue_solution_run(
                challenge,
                actor,
                app=current_app._get_current_object(),
            )
            if exercise_mode(challenge) != "SIMULATION"
            else None
        )
        return {
            "success": True,
            "challenge": catalog_item_view(challenge, include_private=True),
            "solutionRun": solution_run_view(solution_run) if solution_run else None,
            "workspaceUrl": (
                f"/{challenge.dojo.reference_id}/{challenge.module.id}/{challenge.id}"
            ),
        }


@learning_namespace.route('/drafts/<draft_id>/runtime')
class LearningDraftRuntime(Resource):
    @authed_only
    def get(self, draft_id):
        from ....learning.prepared_drafts import runtime_view
        return {'success': True, 'runtime': runtime_view(_draft_or_404(draft_id))}

    @authed_only
    @_draft_docker_locked
    def post(self, draft_id):
        draft = _draft_or_404(draft_id)
        from ....learning.prepared_drafts import validate_prepared, runtime_challenge
        try:
            validate_prepared(draft, get_current_user())
            challenge = runtime_challenge(draft)
            from ..docker import start_challenge_session
            start_challenge_session(get_current_user(), challenge, False)
            db.session.commit()
        except (ValueError, OSError) as error:
            db.session.rollback()
            return {'success': False, 'error': str(error)}, 409
        return {'success': True, 'workspaceUrl': '/workspace?service=code'}


@learning_namespace.route('/drafts/<draft_id>/tutor-preview')
class LearningDraftTutorPreview(Resource):
    @authed_only
    def post(self, draft_id):
        draft = _draft_or_404(draft_id)
        body = request.get_json(silent=True) or {}
        if not isinstance(body, dict):
            return {'success': False, 'error': 'Invalid JSON payload'}, 400
        spec = draft.spec if isinstance(draft.spec, dict) else {}
        lesson_spec = {
            'course': (draft.dojo.name or draft.dojo.id) if draft.dojo is not None else '',
            'unit': str(spec.get('module') or ''),
            'exercise': str(spec.get('name') or draft.brief or ''),
            'objectives': spec.get('objectives') or spec.get('learningObjectives') or [],
            'publicHints': spec.get('publicHints') or spec.get('hints') or [],
        }
        from ..teaching_routes.artifacts import evaluate_stateless_tutor_preview

        try:
            preview = evaluate_stateless_tutor_preview(
                body.get('question') or body.get('message') or body.get('prompt'),
                lesson_spec,
                history=body.get('history'),
                hint_policy=spec.get('hintPolicy'),
            )
        except ValueError as exc:
            return {'success': False, 'error': str(exc)}, 400
        return {
            'success': True,
            'stateless': True,
            'draftId': draft.id,
            **preview,
        }


@learning_namespace.route('/drafts/<draft_id>/source-materials/<int:index>')
class LearningDraftSourceMaterial(Resource):
    @authed_only
    def get(self, draft_id, index):
        draft = _draft_or_404(draft_id)
        from ....learning.prepared_sources import source_material_path
        from flask import send_file
        import pathlib
        try:
            path, material = source_material_path(draft, index)
        except (ValueError, OSError, KeyError):
            abort(404)
        is_pdf = material['mimeType'] == 'application/pdf'
        response = send_file(path, mimetype=material['mimeType'] if is_pdf else 'application/octet-stream', as_attachment=not is_pdf, download_name=pathlib.Path(material['name']).name)
        response.headers['Cache-Control'] = 'private, no-store'
        response.headers['X-Content-Type-Options'] = 'nosniff'
        return response
