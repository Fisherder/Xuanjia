"""Catalog browsing, ordering, analytics, and resource resolution routes."""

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
    CatalogOrderError,
    UNIT_ID_PATTERN,
    learning_namespace,
    logger,
)
from .common import (
    _attempt_view,
    _course_challenge,
    _course_progress,
    _dojo_challenge_for_attempt,
    _legacy_resource_reference_from_url,
    _student_historical_resource,
    _student_resource_recovery,
)

def _generated_unit_id(dojo, name):
    existing_ids = {str(module.id) for module in dojo.modules}
    base = re.sub(r"[^a-z0-9]+", "-", str(name or "").lower()).strip("-")
    base = base[:32].rstrip("-") or f"chapter-{len(existing_ids) + 1}"
    candidate = base
    suffix = 2
    while candidate in existing_ids:
        marker = f"-{suffix}"
        candidate = f"{base[:32 - len(marker)].rstrip('-')}{marker}"
        suffix += 1
    return candidate


def _stop_deleted_challenge_workspaces(dojo, module_id, challenge_id):
    stopped = 0
    try:
        containers = get_all_containers(dojo)
    except Exception:
        logger.warning(
            "Unable to enumerate workspaces while deleting %s/%s/%s",
            dojo.reference_id,
            module_id,
            challenge_id,
            exc_info=True,
        )
        return stopped
    for container in containers:
        labels = container.labels or {}
        if (
            labels.get("dojo.module_id") != module_id
            or labels.get("dojo.challenge_id") != challenge_id
        ):
            continue
        try:
            container.remove(force=True)
            stopped += 1
        except Exception:
            logger.warning(
                "Unable to stop workspace %s for deleted challenge",
                getattr(container, "id", "unknown"),
                exc_info=True,
            )
    return stopped


def _catalog_order_plan(modules, challenges, body):
    """Validate a complete visible-question layout and assign safe DB positions.

    The browser sends the current composite location of every supported question.
    Those locations, rather than the shared CTF challenge id, distinguish the same
    imported challenge when it appears in more than one chapter.
    """

    if not isinstance(body, dict) or not isinstance(body.get("modules"), list):
        raise CatalogOrderError("题目顺序数据格式不正确。")
    requested_modules = body["modules"]
    if len(requested_modules) > 200:
        raise CatalogOrderError("一次最多管理 200 个章节。")

    module_by_id = {str(module.id): module for module in modules}
    module_by_index = {int(module.module_index): module for module in modules}
    layout_by_id = {}
    for requested in requested_modules:
        if not isinstance(requested, dict):
            raise CatalogOrderError("章节顺序数据格式不正确。")
        module_id = str(requested.get("moduleId") or "").strip()
        items = requested.get("items")
        if module_id not in module_by_id or module_id in layout_by_id:
            raise CatalogOrderError("章节列表已变化，请刷新页面后再试。", 409)
        if not isinstance(items, list):
            raise CatalogOrderError("章节中的题目顺序数据格式不正确。")
        layout_by_id[module_id] = items

    if set(layout_by_id) != set(module_by_id):
        raise CatalogOrderError("章节列表已变化，请刷新页面后再试。", 409)

    supported = {
        (int(challenge.module_index), int(challenge.challenge_index)): challenge
        for challenge in challenges
        if is_supported_exercise(challenge)
    }
    if len(supported) > 1000:
        raise CatalogOrderError("一次最多管理 1,000 道题目。")

    requested_keys = []
    requested_by_module = {}
    for module_id, items in layout_by_id.items():
        keys = []
        for item in items:
            if not isinstance(item, dict):
                raise CatalogOrderError("题目顺序数据格式不正确。")
            try:
                key = (int(item["moduleIndex"]), int(item["challengeIndex"]))
            except (KeyError, TypeError, ValueError):
                raise CatalogOrderError("题目位置数据格式不正确。") from None
            keys.append(key)
            requested_keys.append(key)
        requested_by_module[module_id] = keys

    if len(requested_keys) != len(set(requested_keys)):
        raise CatalogOrderError("同一道题目不能重复出现。")
    if set(requested_keys) != set(supported):
        raise CatalogOrderError("题目列表已变化，请刷新页面后再试。", 409)

    unsupported_by_module = {
        int(module.module_index): [
            challenge
            for challenge in challenges
            if int(challenge.module_index) == int(module.module_index)
            and not is_supported_exercise(challenge)
        ]
        for module in modules
    }
    positions = []
    for module_id, source_keys in requested_by_module.items():
        target_module = module_by_id[module_id]
        target_index = int(target_module.module_index)
        module_challenges = [
            challenge for challenge in challenges
            if int(challenge.module_index) == target_index
        ]
        unified_slots = sorted(
            int(challenge.unified_index) if getattr(challenge, "unified_index", None) is not None
            else 1000 + int(challenge.challenge_index)
            for challenge in module_challenges if is_supported_exercise(challenge)
        )
        next_unified = max(
            [0, *unified_slots]
            + [resource.resource_index for resource in getattr(target_module, "resources", [])]
            + [int(challenge.unified_index) if getattr(challenge, "unified_index", None) is not None
               else 1000 + int(challenge.challenge_index)
               for challenge in module_challenges]
        ) + 1
        while len(unified_slots) < len(source_keys):
            unified_slots.append(next_unified)
            next_unified += 1
        reserved_indices = {
            int(challenge.challenge_index)
            for challenge in unsupported_by_module[target_index]
        }
        used_slugs = {
            str(challenge.id) for challenge in unsupported_by_module[target_index]
        }
        next_index = 0
        for source_key, unified_index in zip(source_keys, unified_slots):
            challenge = supported[source_key]
            slug = str(challenge.id)
            if slug in used_slugs:
                raise CatalogOrderError(
                    f"章节“{target_module.name or target_module.id}”中已有同标识题目“{slug}”，无法移动。",
                    409,
                )
            used_slugs.add(slug)
            while next_index in reserved_indices:
                next_index += 1
            positions.append(
                {
                    "challenge": challenge,
                    "source": source_key,
                    "sourceModule": module_by_index[source_key[0]],
                    "targetModule": target_module,
                    "target": (target_index, next_index),
                    "unifiedIndex": unified_index,
                }
            )
            next_index += 1

    return {
        "positions": positions,
        "changed": [item for item in positions if item["source"] != item["target"]],
    }


def _catalog_order_busy_reason(dojo, plan):
    for item in plan["changed"]:
        challenge = item["challenge"]
        active_solution = LearningSolutionRuns.query.filter(
            LearningSolutionRuns.dojo_id == dojo.dojo_id,
            LearningSolutionRuns.module_index == item["source"][0],
            LearningSolutionRuns.challenge_index == item["source"][1],
            LearningSolutionRuns.status.in_(("QUEUED", "RUNNING")),
        ).first()
        if active_solution:
            return f"题目“{challenge.name or challenge.id}”正在生成解题验证，暂不能调整顺序。"

    cross_module = [
        item
        for item in plan["changed"]
        if item["source"][0] != item["target"][0]
    ]
    if not cross_module:
        return None

    for item in cross_module:
        challenge = item["challenge"]
        draft_ids = [
            row.id
            for row in LearningDrafts.query.filter_by(
                dojo_id=dojo.dojo_id,
                module_index=item["source"][0],
                published_challenge_id=challenge.challenge_id,
            ).all()
        ]
        if draft_ids and LearningAuthoringJobs.query.filter(
            LearningAuthoringJobs.draft_id.in_(draft_ids),
            LearningAuthoringJobs.status.in_(("QUEUED", "RUNNING")),
        ).first():
            return f"题目“{challenge.name or challenge.id}”正在生成或修订，暂不能移动章节。"

    try:
        containers = get_all_containers(dojo)
    except Exception:
        logger.warning(
            "Unable to inspect active workspaces before reordering %s",
            dojo.reference_id,
            exc_info=True,
        )
        containers = []
    moving_references = {
        (str(item["sourceModule"].id), str(item["challenge"].id)):
        item["challenge"].name or item["challenge"].id
        for item in cross_module
    }
    for container in containers:
        labels = container.labels or {}
        name = moving_references.get(
            (labels.get("dojo.module_id"), labels.get("dojo.challenge_id"))
        )
        if name:
            return f"题目“{name}”仍有学员工作区在运行，停止作答后才能移动章节。"
    return None


def _relocate_catalog_child(table, dojo_id, source, target):
    db.session.execute(
        table.update()
        .where(table.c.dojo_id == dojo_id)
        .where(table.c.module_index == source[0])
        .where(table.c.challenge_index == source[1])
        .values(module_index=target[0], challenge_index=target[1])
    )


def _apply_catalog_order(dojo, plan):
    """Move changed composite-PK rows without relying on schema migrations.

    Learning attempts and visibility windows reference the three-part catalog key.
    A transaction-local module gives every child a valid parent throughout the
    move, so the operation remains atomic even with immediate foreign keys.
    """

    changed = plan["changed"]
    if not changed:
        return

    module_indices = [int(module.module_index) for module in dojo.modules]
    temp_module_index = max(module_indices or [-1]) + 1
    temp_module_id = f"order-{uuid.uuid4().hex[:12]}"
    module_table = DojoModules.__table__
    challenge_table = DojoChallenges.__table__
    db.session.execute(
        module_table.insert().values(
            dojo_id=dojo.dojo_id,
            module_index=temp_module_index,
            id=temp_module_id,
            name="题目排序临时章节",
            description=None,
            data={},
        )
    )

    records = []
    for ordinal, item in enumerate(changed):
        challenge = item["challenge"]
        data = copy.deepcopy(challenge.data or {})
        data["unified_index"] = item["unifiedIndex"]
        if (
            item["source"][0] != item["target"][0]
            and not data.get("path_override")
        ):
            data["path_override"] = str(challenge.path)
        record = {
            "dojo_id": dojo.dojo_id,
            "module_index": item["target"][0],
            "challenge_index": item["target"][1],
            "challenge_id": challenge.challenge_id,
            "id": challenge.id,
            "name": challenge.name,
            "description": challenge.description,
            "required": bool(challenge.required),
            "data": data,
        }
        temp_key = (temp_module_index, ordinal)
        records.append((item, record, temp_key))
        db.session.execute(
            challenge_table.insert().values(
                **{
                    **record,
                    "module_index": temp_key[0],
                    "challenge_index": temp_key[1],
                    "id": f"tmp-{ordinal}-{uuid.uuid4().hex[:8]}",
                }
            )
        )

    for item, _record, temp_key in records:
        _relocate_catalog_child(
            DojoChallengeVisibilities.__table__,
            dojo.dojo_id,
            item["source"],
            temp_key,
        )
        _relocate_catalog_child(
            LearningAttempts.__table__,
            dojo.dojo_id,
            item["source"],
            temp_key,
        )
        for table in (LearningSolutionRuns.__table__, LearningSimulationRuns.__table__):
            db.session.execute(
                table.update()
                .where(table.c.dojo_id == dojo.dojo_id)
                .where(table.c.module_index == item["source"][0])
                .where(table.c.challenge_index == item["source"][1])
                .where(table.c.challenge_id == item["challenge"].challenge_id)
                .values(
                    module_index=temp_key[0],
                    challenge_index=temp_key[1],
                )
            )

        if item["source"][0] != item["target"][0]:
            drafts = LearningDrafts.query.filter_by(
                dojo_id=dojo.dojo_id,
                module_index=item["source"][0],
                published_challenge_id=item["challenge"].challenge_id,
            ).all()
            draft_ids = [draft.id for draft in drafts]
            if draft_ids:
                db.session.execute(
                    LearningDrafts.__table__.update()
                    .where(LearningDrafts.__table__.c.id.in_(draft_ids))
                    .values(module_index=item["target"][0])
                )
                db.session.execute(
                    LearningAuthoringJobs.__table__.update()
                    .where(LearningAuthoringJobs.__table__.c.draft_id.in_(draft_ids))
                    .values(module_index=item["target"][0])
                )
            db.session.execute(
                TeachingArtifacts.__table__.update()
                .where(TeachingArtifacts.__table__.c.dojo_id == dojo.dojo_id)
                .where(TeachingArtifacts.__table__.c.module_index == item["source"][0])
                .where(
                    TeachingArtifacts.__table__.c.published_challenge_id
                    == item["challenge"].challenge_id
                )
                .values(module_index=item["target"][0])
            )

    for item, _record, _temp_key in records:
        db.session.execute(
            challenge_table.delete()
            .where(challenge_table.c.dojo_id == dojo.dojo_id)
            .where(challenge_table.c.module_index == item["source"][0])
            .where(challenge_table.c.challenge_index == item["source"][1])
        )
    db.session.execute(challenge_table.insert(), [record for _item, record, _temp in records])

    for item, _record, temp_key in records:
        _relocate_catalog_child(
            DojoChallengeVisibilities.__table__,
            dojo.dojo_id,
            temp_key,
            item["target"],
        )
        _relocate_catalog_child(
            LearningAttempts.__table__,
            dojo.dojo_id,
            temp_key,
            item["target"],
        )
        for table in (LearningSolutionRuns.__table__, LearningSimulationRuns.__table__):
            db.session.execute(
                table.update()
                .where(table.c.dojo_id == dojo.dojo_id)
                .where(table.c.module_index == temp_key[0])
                .where(table.c.challenge_index == temp_key[1])
                .where(table.c.challenge_id == item["challenge"].challenge_id)
                .values(
                    module_index=item["target"][0],
                    challenge_index=item["target"][1],
                )
            )
        db.session.execute(
            challenge_table.delete()
            .where(challenge_table.c.dojo_id == dojo.dojo_id)
            .where(challenge_table.c.module_index == temp_key[0])
            .where(challenge_table.c.challenge_index == temp_key[1])
        )
    db.session.execute(
        module_table.delete()
        .where(module_table.c.dojo_id == dojo.dojo_id)
        .where(module_table.c.module_index == temp_module_index)
    )


@learning_namespace.route("/resources/resolve")
class LearningResourceResolver(Resource):
    @authed_only
    def post(self):
        user = get_current_user()
        body = request.get_json(silent=True) or {}
        resources = body.get("resources")
        if not isinstance(resources, list) or not resources or len(resources) > 50:
            return error_contract(
                "INVALID_RESOURCE_REFS",
                "请选择 1 至 50 项学习内容后重试。",
                request_id=request.headers.get("X-Request-ID"),
            ), 400
        resolved = []
        for index, source in enumerate(resources):
            source = source if isinstance(source, dict) else {}
            object_type = str(source.get("objectType") or "").strip().lower()[:48]
            object_id = str(source.get("objectId") or "").strip()[:128]
            cached_url = str(source.get("url") or "").strip()[:1000]
            cached_url_key = student_resource_url_key(cached_url)
            inferred = False
            if object_type in {"", "resource", "link"} and not object_id:
                legacy_reference = _legacy_resource_reference_from_url(cached_url)
                if legacy_reference is not None:
                    object_type, object_id = legacy_reference
                    inferred = True
            historical = _student_historical_resource(
                user,
                object_type,
                object_id,
            )
            status = historical["status"]
            href = historical["href"]
            reason_code = historical["reasonCode"]
            title = historical.get("title")
            if inferred and status == "DELETED":
                # A route-shaped old URL is not proof that an object was deleted.
                status = "UNRESOLVED"
                reason_code = "REFERENCE_NOT_RESOLVED"
            if status == "AVAILABLE" and cached_url_key:
                target_key = student_resource_url_key(href)
                if target_key and target_key != cached_url_key:
                    status = "MOVED"
                    reason_code = "RESOURCE_MOVED"
            recovery = _student_resource_recovery(object_type, status)
            resolved.append(
                {
                    "key": str(source.get("key") or index)[:128],
                    "objectType": object_type or "link",
                    "objectId": object_id,
                    "status": status,
                    "href": href if status in {"AVAILABLE", "MOVED"} else None,
                    "title": title,
                    "reasonCode": reason_code,
                    "recovery": recovery,
                }
            )
        return {"success": True, "data": {"resources": resolved}}


@learning_namespace.route("/dojos/<dojo>/dashboard")
class LearningDashboard(Resource):
    @authed_only
    @dojo_route
    def get(self, dojo):
        user = get_current_user()
        recommendations = build_recommendations(user, dojo, persist=True)
        container = get_current_container(user)
        if container is not None:
            for candidate in (
                LearningAttempts.query.filter_by(
                    user_id=user.id, dojo_id=dojo.dojo_id, status="ACTIVE"
                )
                .order_by(LearningAttempts.started.desc())
                .limit(3)
                .all()
            ):
                sync_live_progress(candidate, container)
        attempts = (
            LearningAttempts.query.filter_by(user_id=user.id, dojo_id=dojo.dojo_id)
            .order_by(LearningAttempts.started.desc())
            .limit(20)
            .all()
        )
        attempts = [
            attempt
            for attempt in attempts
            if _dojo_challenge_for_attempt(attempt) is not None
        ]
        db.session.commit()
        return {
            "success": True,
            "dojo": {
                "id": dojo.reference_id,
                "name": dojo.name,
                "description": dojo.description,
            },
            "role": "teacher" if dojo.is_admin(user) else "student",
            "progress": _course_progress(dojo, user),
            "skills": skill_states(user.id, dojo.dojo_id),
            "recommendations": recommendations,
            "attempts": [_attempt_view(attempt) for attempt in attempts],
            "standards": {
                "assessment": "客观结果与过程表现分别计分",
                "evidence": "过程记录可复核",
                "tutor": "提示优先，不直接泄露答案",
            },
        }


@learning_namespace.route("/dojos/<dojo>/catalog")
class LearningCatalog(Resource):
    @authed_only
    @dojo_route
    def get(self, dojo):
        include_private = dojo.is_admin(get_current_user())
        items = []
        for challenge in dojo.challenges:
            if not is_supported_exercise(challenge):
                continue
            if not include_private and not challenge.visible():
                continue
            item = catalog_item_view(challenge, include_private=include_private)
            if include_private:
                run = latest_solution_run(challenge)
                item["solutionRun"] = (
                    solution_run_view(run, include_trace=True) if run else None
                )
            items.append(item)
        return {
            "success": True,
            "items": items,
        }


@learning_namespace.route("/dojos/<dojo>/catalog/order")
class LearningCatalogOrder(Resource):
    @authed_only
    @dojo_route
    @dojo_admins_only
    def patch(self, dojo):
        actor = get_current_user()
        body = request.get_json(silent=True)
        try:
            modules = (
                DojoModules.query.filter_by(dojo_id=dojo.dojo_id)
                .order_by(DojoModules.module_index)
                .with_for_update()
                .all()
            )
            challenges = (
                DojoChallenges.query.filter_by(dojo_id=dojo.dojo_id)
                .order_by(
                    DojoChallenges.module_index,
                    DojoChallenges.challenge_index,
                )
                .with_for_update()
                .all()
            )
            plan = _catalog_order_plan(modules, challenges, body)
            busy_reason = _catalog_order_busy_reason(dojo, plan)
            if busy_reason:
                raise CatalogOrderError(busy_reason, 409)

            response_positions = [
                {
                    "source": {
                        "moduleIndex": item["source"][0],
                        "challengeIndex": item["source"][1],
                    },
                    "target": {
                        "moduleId": item["targetModule"].id,
                        "moduleIndex": item["target"][0],
                        "challengeIndex": item["target"][1],
                    },
                }
                for item in plan["positions"]
            ]
            _apply_catalog_order(dojo, plan)
            db.session.add(
                LearningAuditEvents(
                    actor_id=actor.id,
                    action="challenge.manage.reorder",
                    resource_type="dojo",
                    resource_id=dojo.reference_id,
                    outcome="ALLOW",
                    details={
                        "dojoId": dojo.dojo_id,
                        "changedCount": len(plan["changed"]),
                        "positions": response_positions[:200],
                    },
                )
            )
            db.session.commit()
        except CatalogOrderError as error:
            db.session.rollback()
            return {"success": False, "error": str(error)}, error.status_code
        except Exception:
            db.session.rollback()
            logger.exception(
                "Failed to reorder course questions for %s",
                dojo.reference_id,
            )
            return {
                "success": False,
                "error": "保存题目顺序失败，现有章节和题目顺序未发生变化。",
            }, 500

        clear_challenges()
        return {
            "success": True,
            "data": {
                "changedCount": len(plan["changed"]),
                "positions": response_positions,
            },
        }


@learning_namespace.route(
    "/dojos/<dojo>/catalog/<module_id>/<challenge_id>"
)
class LearningCatalogItem(Resource):
    @authed_only
    @dojo_route
    @dojo_admins_only
    def patch(self, dojo, module_id, challenge_id):
        challenge = _course_challenge(dojo, module_id, challenge_id)
        if not challenge:
            return {"success": False, "error": "未找到要编辑的题目。"}, 404
        body = request.get_json(silent=True)
        body = body if isinstance(body, dict) else {}
        name = str(body.get("name") or "").strip()
        if not 1 <= len(name) <= 128:
            return {
                "success": False,
                "error": "题目名称需包含 1-128 个字符。",
            }, 400
        description = challenge.description
        if "description" in body:
            description = str(body.get("description") or "").strip() or None
            if description and len(description) > 24000:
                return {
                    "success": False,
                    "error": "题目简介不能超过 24,000 个字符。",
                }, 400
        challenge.name = name
        challenge.description = description
        db.session.add(
            LearningAuditEvents(
                actor_id=get_current_user().id,
                action="challenge.manage.update",
                resource_type="dojo_challenge",
                resource_id=f"{dojo.reference_id}/{module_id}/{challenge_id}",
                outcome="ALLOW",
                details={
                    "dojoId": dojo.dojo_id,
                    "moduleIndex": challenge.module_index,
                    "challengeId": challenge.id,
                },
            )
        )
        db.session.commit()
        clear_challenges()
        return {
            "success": True,
            "data": {
                "challenge": {
                    "id": challenge.id,
                    "name": challenge.name,
                    "description": challenge.description,
                    "moduleId": module_id,
                }
            },
        }

    @authed_only
    @dojo_route
    @dojo_admins_only
    def delete(self, dojo, module_id, challenge_id):
        challenge = _course_challenge(dojo, module_id, challenge_id)
        if not challenge:
            return {"success": False, "error": "未找到要删除的题目。"}, 404
        actor = get_current_user()
        try:
            result = delete_published_challenge(challenge, actor)
            rebuild_skill_states(
                dojo.dojo_id,
                result.pop("_affectedUserIds", []),
            )
            package_root = result.pop("_packageRoot", None)
            db.session.commit()
        except PermissionError as error:
            db.session.rollback()
            return {"success": False, "error": str(error)}, 403
        except ValueError as error:
            db.session.rollback()
            return {"success": False, "error": str(error)}, 409
        except Exception:
            db.session.rollback()
            logger.exception(
                "Failed to delete course challenge %s/%s/%s",
                dojo.reference_id,
                module_id,
                challenge_id,
            )
            return {
                "success": False,
                "error": "删除题目失败，现有题目和学习记录未发生变化。",
            }, 500

        assets_removed = False
        try:
            assets_removed = remove_generated_package_assets(package_root)
        except (OSError, ValueError):
            logger.warning(
                "Challenge deleted but generated assets could not be removed: %s",
                package_root,
                exc_info=True,
            )
        stopped_workspaces = _stop_deleted_challenge_workspaces(
            dojo,
            module_id,
            challenge_id,
        )
        clear_challenges()
        clear_standings()
        return {
            "success": True,
            "message": (
                f"题目“{result['challengeId']}”及关联草稿已永久删除。"
                if result.get("draftsDeleted")
                else f"题目“{result['challengeId']}”已永久删除。"
            ),
            "deleted": {
                **result,
                "assetsRemoved": assets_removed,
                "workspacesStopped": stopped_workspaces,
            },
        }


@learning_namespace.route(
    "/dojos/<dojo>/solutions/<module_id>/<challenge_id>"
)
class LearningVerifiedSolution(Resource):
    @authed_only
    @dojo_route
    @dojo_admins_only
    def get(self, dojo, module_id, challenge_id):
        challenge = _course_challenge(dojo, module_id, challenge_id)
        if not challenge:
            return {"success": False, "error": "未找到题目。"}, 404
        run = latest_solution_run(challenge)
        return {
            "success": True,
            "solutionRun": solution_run_view(run) if run else None,
        }

    @authed_only
    @dojo_route
    @dojo_admins_only
    def post(self, dojo, module_id, challenge_id):
        challenge = _course_challenge(dojo, module_id, challenge_id)
        if not challenge:
            return {"success": False, "error": "未找到题目。"}, 404
        data = request.get_json(silent=True) or {}
        run = enqueue_solution_run(
            challenge,
            get_current_user(),
            app=current_app._get_current_object(),
            force=bool(data.get("force")),
        )
        return {
            "success": True,
            "solutionRun": solution_run_view(run),
        }, 202


@learning_namespace.route("/dojos/<dojo>/units")
class LearningUnits(Resource):
    @authed_only
    @dojo_route
    @dojo_admins_only
    def post(self, dojo):
        data = request.get_json(silent=True) or {}
        requested_unit_id = str(data.get("id") or "").strip().lower()
        name = str(data.get("name") or "").strip()
        description = str(data.get("description") or "").strip()

        if not 1 <= len(name) <= 128:
            return {
                "success": False,
                "error": "单元名称必须包含 1–128 个字符。",
            }, 400
        if requested_unit_id and not UNIT_ID_PATTERN.fullmatch(requested_unit_id):
            return {
                "success": False,
                "error": "单元 ID 必须由 1–32 个小写字母、数字或连字符组成。",
            }, 400
        if len(description) > 24000:
            return {
                "success": False,
                "error": "单元简介不能超过 24,000 个字符。",
            }, 400
        unit_id = requested_unit_id or _generated_unit_id(dojo, name)
        if DojoModules.query.filter_by(dojo_id=dojo.dojo_id, id=unit_id).first():
            return {
                "success": False,
                "error": "课程中已存在使用该 ID 的单元。",
            }, 409

        last_index = (
            db.session.query(func.max(DojoModules.module_index))
            .filter(DojoModules.dojo_id == dojo.dojo_id)
            .scalar()
        )
        unit = DojoModules(
            dojo=dojo,
            module_index=(last_index + 1) if last_index is not None else 0,
            id=unit_id,
            name=name,
            description=description or None,
            show_scoreboard=True,
            show_challenges=True,
        )
        db.session.add(unit)
        db.session.commit()
        return {
            "success": True,
            "unit": {
                "id": unit.id,
                "name": unit.name,
                "description": unit.description,
                "url": f"/{dojo.reference_id}/{unit.id}",
            },
        }, 201


@learning_namespace.route("/dojos/<dojo>/analytics")
class LearningAnalytics(Resource):
    @authed_only
    @dojo_route
    @dojo_admins_only
    def get(self, dojo):
        attempts = [
            attempt
            for attempt in LearningAttempts.query.filter_by(dojo_id=dojo.dojo_id).all()
            if _dojo_challenge_for_attempt(attempt) is not None
        ]
        participant_ids = sorted({attempt.user_id for attempt in attempts})
        attempt_ids = {attempt.id for attempt in attempts}
        users = {user.id: user for user in Users.query.filter(Users.id.in_(participant_ids)).all()} if participant_ids else {}
        latest_by_attempt = {}
        if attempt_ids:
            for assessment in (
                LearningAssessments.query.filter(
                    LearningAssessments.attempt_id.in_(attempt_ids)
                ).order_by(
                    LearningAssessments.attempt_id,
                    LearningAssessments.revision.desc(),
                )
            ):
                latest_by_attempt.setdefault(assessment.attempt_id, assessment)
        scores = [assessment.total_score for assessment in latest_by_attempt.values()]
        open_appeals = (
            LearningAppeals.query.join(LearningAssessments)
            .filter(
                LearningAssessments.attempt_id.in_(attempt_ids),
                LearningAppeals.status == "OPEN",
            )
            .count()
            if attempt_ids
            else 0
        )
        return {
            "success": True,
            "summary": {
                "participants": len(participant_ids),
                "attempts": len(attempts),
                "activeAttempts": sum(1 for attempt in attempts if attempt.status == "ACTIVE"),
                "averageScore": round(sum(scores) / len(scores), 1) if scores else 0,
                "openAppeals": open_appeals,
                "drafts": sum(
                    1
                    for draft in LearningDrafts.query.filter_by(
                        dojo_id=dojo.dojo_id
                    ).filter(LearningDrafts.status != "DELETED")
                    if is_supported_exercise(
                        (draft.spec or {}).get("exerciseMode")
                    )
                ),
            },
            "students": [
                {
                    "id": user_id,
                    "name": users[user_id].name if user_id in users else str(user_id),
                    "attempts": sum(1 for attempt in attempts if attempt.user_id == user_id),
                    "progress": _course_progress(dojo, users[user_id]) if user_id in users else None,
                    "skills": skill_states(user_id, dojo.dojo_id),
                }
                for user_id in participant_ids
            ],
            "recentAttempts": [
                _attempt_view(attempt)
                for attempt in sorted(attempts, key=lambda item: item.started, reverse=True)[:30]
            ],
        }
