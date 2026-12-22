from __future__ import annotations

import datetime
from collections import defaultdict
from urllib.parse import quote, urlencode

from flask_restx import Resource
from sqlalchemy import func

from CTFd.models import db
from CTFd.utils.decorators import authed_only

from ....agent_runtime.scope import ScopeError

from ....models import (
    DojoChallenges,
    DojoModules,
    DojoResources,
    Dojos,
    LearningAssessments,
    LearningAttempts,
    LearningChallengeProfiles,
    LearningItemProgress,
    LessonCheckpointResponses,
    LessonCheckpoints,
    TeachingAssignments,
)
from ....utils.redis_pool import singleflight_swr
from ._namespace import teaching_namespace
from .helpers_core import _current_user, _require_teacher


def _resolve_teacher_dojo(dojo_ref: str, user):
    dojo = Dojos.from_id(dojo_ref).first() or Dojos.query.filter_by(id=dojo_ref).first()
    if dojo is None and str(dojo_ref).lstrip("-").isdigit():
        dojo = Dojos.query.filter_by(dojo_id=int(dojo_ref)).first()
    if dojo is None:
        return None
    if getattr(user, "type", None) != "admin" and not dojo.is_admin(user):
        return False
    return dojo


def _build_l13_deep_link(dojo_ref: str, module_index: int, cluster_id: str, title: str, weak_dim: str) -> str:
    prompt = f"针对本课程模块 #{module_index + 1} 的高频卡点簇「{title}」（薄弱维度：{weak_dim}），请生成分层补救练习与针对性讲义微调方案。"
    query = urlencode(
        {
            "dojo": dojo_ref,
            "module": str(module_index),
            "intent": "remediate_cluster",
            "target_id": cluster_id,
            "bottleneck": cluster_id,
            "prompt": prompt,
        }
    )
    return f"/teacher?{query}"


def _compute_cohort_bottlenecks(dojo: Dojos) -> dict:
    modules = {
        m.module_index: m
        for m in DojoModules.query.filter_by(dojo_id=dojo.dojo_id).order_by(DojoModules.module_index).all()
    }
    stuck_users_by_mod: dict[int, set[int]] = defaultdict(set)
    dwell_sec_by_mod: dict[int, list[int]] = defaultdict(list)
    dim_scores_by_mod: dict[int, dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))
    misconceptions_by_mod: dict[int, list[str]] = defaultdict(list)

    for row in (
        LearningItemProgress.query.filter(
            LearningItemProgress.dojo_id == dojo.dojo_id,
            LearningItemProgress.status.in_(["IN_PROGRESS", "NOT_STARTED"]),
        )
        .limit(2000)
        .all()
    ):
        dwell = int(row.time_spent_sec or 0)
        dwell_sec_by_mod[row.module_index].append(dwell)
        if dwell >= 600 or int(row.progress_pct or 0) < 50:
            stuck_users_by_mod[row.module_index].add(row.user_id)

    for resp, chk in (
        db.session.query(LessonCheckpointResponses, LessonCheckpoints)
        .join(LessonCheckpoints, LessonCheckpoints.id == LessonCheckpointResponses.checkpoint_id)
        .filter(
            LessonCheckpoints.dojo_id == dojo.dojo_id,
            LessonCheckpointResponses.is_correct.is_(False),
        )
        .limit(2000)
        .all()
    ):
        stuck_users_by_mod[chk.module_index].add(resp.user_id)
        q_title = str((chk.question_json or {}).get("prompt") or chk.item_id or "微测验概念偏差")[:64]
        if q_title not in misconceptions_by_mod[chk.module_index] and len(misconceptions_by_mod[chk.module_index]) < 3:
            misconceptions_by_mod[chk.module_index].append(q_title)

    for assessment, attempt in (
        db.session.query(LearningAssessments, LearningAttempts)
        .join(LearningAttempts, LearningAttempts.id == LearningAssessments.attempt_id)
        .filter(LearningAttempts.dojo_id == dojo.dojo_id)
        .limit(2000)
        .all()
    ):
        if float(assessment.total_score or 0) < 60.0:
            stuck_users_by_mod[attempt.module_index].add(attempt.user_id)
        abilities = assessment.abilities if isinstance(assessment.abilities, dict) else {}
        for dim, score in abilities.items():
            try:
                dim_scores_by_mod[attempt.module_index][str(dim)].append(float(score))
            except (TypeError, ValueError):
                pass

    clusters = []
    candidate_mods = set(stuck_users_by_mod.keys()) | set(dim_scores_by_mod.keys())
    for mod_idx in candidate_mods:
        stuck_count = len(stuck_users_by_mod.get(mod_idx, set()))
        dim_map = dim_scores_by_mod.get(mod_idx, {})
        weak_dim = "evidence_verification"
        weak_avg = 100.0
        for dim, vals in dim_map.items():
            if not vals:
                continue
            avg = sum(vals) / len(vals)
            if avg < weak_avg:
                weak_avg = avg
                weak_dim = dim
        if stuck_count == 0 and weak_avg >= 75.0:
            continue
        mod = modules.get(mod_idx)
        title = (mod.name if mod else f"模块 {mod_idx + 1}") + " · 核心卡点簇"
        cluster_id = f"bn-{dojo.dojo_id}-m{mod_idx}"
        dwell_vals = dwell_sec_by_mod.get(mod_idx, [])
        avg_dwell_min = round((sum(dwell_vals) / len(dwell_vals)) / 60.0, 1) if dwell_vals else 0.0
        clusters.append(
            {
                "clusterId": cluster_id,
                "moduleIndex": mod_idx,
                "moduleId": mod.id if mod else str(mod_idx),
                "title": title,
                "stuckStudentCount": stuck_count,
                "avgDwellMinutes": avg_dwell_min,
                "avgRubricWeakDimension": weak_dim,
                "avgWeakScore": round(weak_avg, 1) if dim_map else None,
                "sampleMisconceptions": misconceptions_by_mod.get(mod_idx, [])[:3] or ["概念理解与实训验证断层"],
                "deepLinkToTeacher": _build_l13_deep_link(dojo.reference_id, mod_idx, cluster_id, title, weak_dim),
            }
        )

    clusters.sort(key=lambda item: (-item["stuckStudentCount"], item["avgWeakScore"] if item["avgWeakScore"] is not None else 100.0, item["moduleIndex"]))
    return {
        "success": True,
        "dojo": dojo.reference_id,
        "anonymized": True,
        "clusters": clusters[:5],
    }


def _compute_course_health(dojo: Dojos) -> dict:
    modules = DojoModules.query.filter_by(dojo_id=dojo.dojo_id).order_by(DojoModules.module_index).all()
    challenges = DojoChallenges.query.filter_by(dojo_id=dojo.dojo_id).all()
    resources = DojoResources.query.filter_by(dojo_id=dojo.dojo_id).all()
    checkpoints_count = int(db.session.query(func.count(LessonCheckpoints.id)).filter_by(dojo_id=dojo.dojo_id).scalar() or 0)
    assignments = TeachingAssignments.query.filter_by(dojo_id=dojo.dojo_id).all()
    profile_count = (
        int(
            db.session.query(func.count(LearningChallengeProfiles.challenge_id))
            .filter(LearningChallengeProfiles.challenge_id.in_([c.challenge_id for c in challenges]))
            .scalar()
            or 0
        )
        if challenges
        else 0
    )
    total_progress = int(db.session.query(func.count(LearningItemProgress.id)).filter_by(dojo_id=dojo.dojo_id).scalar() or 0)
    done_progress = int(
        db.session.query(func.count(LearningItemProgress.id))
        .filter(
            LearningItemProgress.dojo_id == dojo.dojo_id,
            LearningItemProgress.status.in_(["COMPLETED", "MASTERED"]),
        )
        .scalar()
        or 0
    )

    mod_with_content = {r.module_index for r in resources} | {c.module_index for c in challenges}
    empty_mods = max(0, len(modules) - len(mod_with_content))
    draft_chals = sum(1 for c in challenges if (c.data or {}).get("publication_state") == "DRAFT")
    overdue_open = sum(
        1
        for a in assignments
        if a.status == "PUBLISHED" and a.due_at is not None and a.due_at < datetime.datetime.utcnow() - datetime.timedelta(days=30)
    )

    checks = [
        {
            "id": "syllabus_coverage",
            "title": "大纲章节内容覆盖",
            "status": "PASS" if modules and empty_mods == 0 else ("WARN" if modules else "FAIL"),
            "score": 100 if (modules and empty_mods == 0) else (70 if modules else 20),
            "detail": f"共 {len(modules)} 个模块，{empty_mods} 个空模块。",
            "actionHref": f"/teacher/courses?dojo={quote(dojo.reference_id)}",
        },
        {
            "id": "challenge_readiness",
            "title": "实训题画像与核验就绪度",
            "status": "PASS" if challenges and profile_count >= len(challenges) else ("WARN" if challenges else "WARN"),
            "score": round((profile_count / len(challenges)) * 100) if challenges else 60,
            "detail": f"已配置教学画像 {profile_count}/{len(challenges)} 道实训题。",
            "actionHref": f"/teacher/courses?dojo={quote(dojo.reference_id)}&tab=questions",
        },
        {
            "id": "checkpoint_density",
            "title": "随堂形成性微测验密度",
            "status": "PASS" if modules and checkpoints_count >= len(modules) else "WARN",
            "score": min(100, round((checkpoints_count / max(1, len(modules))) * 100)),
            "detail": f"当前已配置 {checkpoints_count} 个嵌入式微测验（建议每模块 >=1）。",
            "actionHref": f"/teacher?dojo={quote(dojo.reference_id)}&intent=create_lab",
        },
        {
            "id": "publication_hygiene",
            "title": "发布状态与可见性体检",
            "status": "PASS" if draft_chals == 0 else "WARN",
            "score": 100 if draft_chals == 0 else max(40, 100 - draft_chals * 15),
            "detail": f"未发布草稿题 {draft_chals} 道。",
            "actionHref": f"/teacher/courses?dojo={quote(dojo.reference_id)}&tab=questions",
        },
        {
            "id": "cohort_completion",
            "title": "学习者活跃完成健康度",
            "status": "PASS" if total_progress == 0 or (done_progress / total_progress) >= 0.5 else "WARN",
            "score": round((done_progress / total_progress) * 100) if total_progress else 85,
            "detail": f"累计记录 {total_progress} 条学习轨迹，已完成 {done_progress} 条。",
            "actionHref": f"/teacher/courses?dojo={quote(dojo.reference_id)}",
        },
        {
            "id": "assignment_hygiene",
            "title": "作业截期与批改卫生",
            "status": "PASS" if overdue_open == 0 else "WARN",
            "score": 100 if overdue_open == 0 else 65,
            "detail": f"共 {len(assignments)} 项作业，超期未关闭 {overdue_open} 项。",
            "actionHref": f"/teacher/courses?dojo={quote(dojo.reference_id)}&tab=assignments",
        },
    ]
    overall_score = round(sum(c["score"] for c in checks) / len(checks))
    overall_status = "PASS" if all(c["status"] == "PASS" for c in checks) else ("FAIL" if any(c["status"] == "FAIL" for c in checks) else "WARN")
    return {
        "success": True,
        "dojo": dojo.reference_id,
        "overallScore": overall_score,
        "status": overall_status,
        "checks": checks,
    }


@teaching_namespace.route("/cohort-bottlenecks/<string:dojo>")
class TeachingCohortBottlenecks(Resource):
    @authed_only
    def get(self, dojo):
        user = _current_user()
        try:
            _require_teacher(user)
        except ScopeError as exc:
            return {"success": False, "error": str(exc)}, 403
        dojo_obj = _resolve_teacher_dojo(dojo, user)
        if dojo_obj is None:
            return {"success": False, "error": "课程不存在"}, 404
        if dojo_obj is False:
            return {"success": False, "error": "无权查看该课程学情"}, 403
        return singleflight_swr(
            f"xj:bottlenecks:{dojo_obj.dojo_id}",
            120,
            lambda: _compute_cohort_bottlenecks(dojo_obj),
        )


@teaching_namespace.route("/course-health/<string:dojo>")
class TeachingCourseHealth(Resource):
    @authed_only
    def get(self, dojo):
        user = _current_user()
        try:
            _require_teacher(user)
        except ScopeError as exc:
            return {"success": False, "error": str(exc)}, 403
        dojo_obj = _resolve_teacher_dojo(dojo, user)
        if dojo_obj is None:
            return {"success": False, "error": "课程不存在"}, 404
        if dojo_obj is False:
            return {"success": False, "error": "无权查看该课程体检"}, 403
        return _compute_course_health(dojo_obj)
