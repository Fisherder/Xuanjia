from __future__ import annotations

from urllib.parse import quote

from flask import request
from flask_restx import Namespace, Resource
from sqlalchemy import or_, text

from CTFd.models import db
from CTFd.utils.decorators import authed_only
from CTFd.utils.user import get_current_user

from ...learning.exercise_modes import is_retired_exercise
from ...models import (
    DojoAdmins,
    DojoChallenges,
    DojoModules,
    DojoUsers,
    Dojos,
    StudentCourseNotes,
    TeachingAgentThreads,
    TeachingCourseProjects,
    TeachingMaterials,
)
from ...product.capabilities import teacher_mode_available

omnibox_namespace = Namespace("omnibox", description="Role-scoped universal Cmd+K search")

_ADMIN_QUICK_JUMPS = (
    ("admin-overview", "平台概览", "管理员全局监控与指标", "/admin"),
    ("admin-users", "用户与权限", "管理账号角色与教师授权", "/admin/users"),
    ("admin-dojos", "课程治理", "公开课程与目录审核", "/admin/dojos"),
    ("admin-desktops", "运行环境", "活跃容器与远程桌面治理", "/admin/desktops"),
    ("admin-challenges", "内容与评测", "全局题目与评测健康", "/admin/challenges"),
    ("admin-config", "平台设置", "全局系统与安全配置", "/admin/config"),
    ("admin-submissions", "提交审计", "提交与安全日志审查", "/admin/submissions"),
)


def _clean_text(value) -> str:
    return " ".join(str(value or "").split())


def _authorized_dojo_ids(user, *, is_admin_user: bool) -> set[int]:
    dojo_ids = {row.dojo_id for row in DojoUsers.query.filter_by(user_id=user.id).all()}
    if is_admin_user:
        dojo_ids.update(row.dojo_id for row in Dojos.query.with_entities(Dojos.dojo_id).all())
    else:
        dojo_ids.update(row.dojo_id for row in DojoAdmins.query.filter_by(user_id=user.id).all())
        dojo_ids.update(row.dojo_id for row in Dojos.query.filter(Dojos.official.is_(True)).with_entities(Dojos.dojo_id).all())
    return dojo_ids


@omnibox_namespace.route("/search")
class OmniboxSearch(Resource):
    @authed_only
    def get(self):
        user = get_current_user()
        raw_q = _clean_text(request.args.get("q"))[:120]
        scope = str(request.args.get("scope") or "all").strip().lower()
        if scope not in {"all", "courses", "items", "notes", "threads", "admin"}:
            scope = "all"

        is_admin_user = getattr(user, "type", None) == "admin"
        is_teacher = is_admin_user or bool(teacher_mode_available(user))
        like_q = f"%{raw_q}%" if raw_q else "%"
        dojo_ids = _authorized_dojo_ids(user, is_admin_user=is_admin_user)
        groups: list[dict] = []

        if scope in {"all", "courses"} and dojo_ids:
            q_courses = Dojos.query.filter(Dojos.dojo_id.in_(dojo_ids))
            if raw_q:
                q_courses = q_courses.filter(or_(Dojos.name.ilike(like_q), Dojos.description.ilike(like_q), Dojos.id.ilike(like_q)))
            rows = q_courses.order_by(Dojos.name).limit(8).all()
            if rows:
                groups.append(
                    {
                        "kind": "courses",
                        "label": "课程",
                        "items": [
                            {
                                "id": row.reference_id,
                                "title": row.name or row.reference_id,
                                "subtitle": _clean_text(row.description)[:90],
                                "badge": "课程",
                                "href": f"/{quote(row.reference_id)}",
                                "shortcut": "",
                            }
                            for row in rows
                        ],
                    }
                )

        if scope in {"all", "items"} and dojo_ids:
            q_mods = DojoModules.query.filter(DojoModules.dojo_id.in_(dojo_ids))
            q_chals = DojoChallenges.query.filter(DojoChallenges.dojo_id.in_(dojo_ids))
            if raw_q:
                q_mods = q_mods.filter(or_(DojoModules.name.ilike(like_q), DojoModules.description.ilike(like_q)))
                q_chals = q_chals.filter(or_(DojoChallenges.name.ilike(like_q), DojoChallenges.description.ilike(like_q)))
            mod_rows = q_mods.order_by(DojoModules.dojo_id, DojoModules.module_index).limit(4).all()
            chal_rows = [
                row
                for row in q_chals.order_by(DojoChallenges.dojo_id, DojoChallenges.module_index, DojoChallenges.challenge_index).limit(16).all()
                if row.visible() and not is_retired_exercise(row)
            ][:4]
            items = [
                {
                    "id": f"{m.dojo.reference_id}:{m.id}",
                    "title": m.name or m.id,
                    "subtitle": m.dojo.name or m.dojo.reference_id,
                    "badge": "章节",
                    "href": f"/learn/{quote(m.dojo.reference_id)}/{quote(m.id)}",
                    "shortcut": "",
                }
                for m in mod_rows
            ] + [
                {
                    "id": f"{c.dojo.reference_id}:{c.module.id}:{c.id}",
                    "title": c.name or c.id,
                    "subtitle": f"{c.dojo.name or c.dojo.reference_id} / {c.module.name or c.module.id}",
                    "badge": "实训",
                    "href": f"/learn/{quote(c.dojo.reference_id)}/{quote(c.module.id)}/challenge/{quote(c.id)}",
                    "shortcut": "",
                }
                for c in chal_rows
            ]
            if items:
                groups.append({"kind": "items", "label": "章节与实训", "items": items[:8]})

        if scope in {"all", "notes"}:
            q_notes = StudentCourseNotes.query.filter(
                StudentCourseNotes.user_id == user.id,
                StudentCourseNotes.archived_at.is_(None),
            )
            if raw_q:
                if db.engine.dialect.name == "postgresql":
                    q_notes = q_notes.filter(text("student_course_notes.search_tsv @@ plainto_tsquery('simple', :q)").bindparams(q=raw_q))
                else:
                    q_notes = q_notes.filter(
                        or_(
                            StudentCourseNotes.note_markdown.ilike(like_q),
                            StudentCourseNotes.quoted_text.ilike(like_q),
                        )
                    )
            note_rows = q_notes.order_by(StudentCourseNotes.updated_at.desc()).limit(8).all()
            if note_rows:
                groups.append(
                    {
                        "kind": "notes",
                        "label": "我的笔记与闪卡",
                        "items": [
                            {
                                "id": n.id,
                                "title": _clean_text(n.note_markdown or n.quoted_text)[:64] or "锚点笔记",
                                "subtitle": n.anchor_ref or n.item_id,
                                "badge": "闪卡" if n.is_flashcard else "笔记",
                                "href": f"/student#xj:panel=notes&note={quote(n.id)}",
                                "shortcut": "",
                            }
                            for n in note_rows
                        ],
                    }
                )

        if is_teacher and scope in {"all", "threads"}:
            q_threads = TeachingAgentThreads.query.filter_by(user_id=user.id)
            q_projects = TeachingCourseProjects.query.filter_by(owner_id=user.id)
            q_materials = TeachingMaterials.query.filter_by(owner_id=user.id)
            if raw_q:
                q_threads = q_threads.filter(TeachingAgentThreads.title.ilike(like_q))
                q_projects = q_projects.filter(TeachingCourseProjects.title.ilike(like_q))
                q_materials = q_materials.filter(TeachingMaterials.title.ilike(like_q))
            t_items = [
                {
                    "id": t.id,
                    "title": t.title or "教学共创对话",
                    "subtitle": "AI 教学共创会话",
                    "badge": "共创会话",
                    "href": f"/teacher?thread={quote(t.id)}",
                    "shortcut": "",
                }
                for t in q_threads.order_by(TeachingAgentThreads.updated.desc()).limit(4).all()
            ] + [
                {
                    "id": p.id,
                    "title": p.title or "课程项目",
                    "subtitle": "教学共创项目",
                    "badge": "教研项目",
                    "href": f"/teacher?project={quote(p.id)}",
                    "shortcut": "",
                }
                for p in q_projects.order_by(TeachingCourseProjects.updated.desc()).limit(2).all()
            ] + [
                {
                    "id": m.id,
                    "title": m.title or "教研素材",
                    "subtitle": "教师素材库",
                    "badge": "素材",
                    "href": f"/teacher/library?material={quote(m.id)}",
                    "shortcut": "",
                }
                for m in q_materials.order_by(TeachingMaterials.updated.desc()).limit(2).all()
            ]
            if t_items:
                groups.append({"kind": "threads", "label": "教学共创与教研素材", "items": t_items[:8]})

        if is_admin_user and scope in {"all", "admin"}:
            needle = raw_q.casefold()
            matched = [
                {
                    "id": jid,
                    "title": title,
                    "subtitle": desc,
                    "badge": "治理",
                    "href": href,
                    "shortcut": "",
                }
                for jid, title, desc, href in _ADMIN_QUICK_JUMPS
                if not needle or needle in title.casefold() or needle in desc.casefold() or needle in href.casefold()
            ][:8]
            if matched:
                groups.append({"kind": "admin", "label": "平台治理", "items": matched})

        return {
            "success": True,
            "query": raw_q,
            "role": "admin" if is_admin_user else ("teacher" if is_teacher else "student"),
            "groups": groups,
        }
