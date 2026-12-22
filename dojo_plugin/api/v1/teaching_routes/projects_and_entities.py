"""Course Projects, @ entity suggestions, and Cmd+K full-text conversation search routes."""

import datetime
import html
import re

from flask import request
from flask_restx import Resource
from sqlalchemy import func, or_, text

from CTFd.models import db
from CTFd.utils.decorators import authed_only

from ....agent_runtime.scope import ScopeError, dojo_for_user
from ....authoring_standards import (
    PROFILES as STANDARD_PROFILES,
    StandardsError,
    provenance as standards_provenance,
    resolve as resolve_standards,
)
from ....course_codes import course_join_code
from ....models import (
    ConversationCards,
    DojoChallenges,
    DojoModules,
    LearningAuthoringJobs,
    MaterialLibraryItems,
    TeachingAgentMessages,
    TeachingAgentThreads,
    TeachingArtifacts,
    TeachingCourseProjects,
    TeachingGenerationBatches,
    TeachingJobs,
    TeachingMaterialRevisions,
    TeachingMaterials,
)
from ....readonly_courses import readonly_course
from ....runtime_profiles import RUNTIME_PROFILES

from ._namespace import _body, _error, _ok, _timestamp
from .helpers_attachments import _material_original_filename, _material_preview_mode
from .helpers_context import _thread_list_views
from .helpers_core import _current_user, _require_teacher, _teacher_dojos

ACTIVE_JOB_STATUSES = ("QUEUED", "RUNNING", "CANCEL_REQUESTED")
ACTIVE_BATCH_STATUSES = ("QUEUED", "GENERATING", "VALIDATING")
ALLOWED_PROJECT_COLORS = frozenset(
    {"emerald", "blue", "amber", "violet", "rose", "slate", "teal", "indigo"}
)
HEX_PROJECT_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


def _normalize_project_color(raw):
    if not isinstance(raw, str):
        raise ValueError("项目主题色无效。")
    cleaned = raw.strip().lower()
    if cleaned in ALLOWED_PROJECT_COLORS or HEX_PROJECT_COLOR_RE.fullmatch(cleaned):
        return cleaned
    raise ValueError("项目主题色无效。")
ENTITY_DIMENSIONS = frozenset(
    {
        "course",
        "module",
        "material",
        "library-item",
        "artifact",
        "challenge",
        "standard",
        "analytics",
        "runtime",
    }
)


def _highlight_escaped_snippet(raw_text, query, *, radius=64):
    clean = re.sub(r"\s+", " ", str(raw_text or "")).strip()
    if not clean:
        return ""
    terms = [
        term
        for term in re.split(r"\s+", str(query or "").strip())
        if term
    ]
    if not terms:
        return html.escape(clean[: radius * 2])
    lower_clean = clean.lower()
    first_pos = min(
        (pos for term in terms if (pos := lower_clean.find(term.lower())) >= 0),
        default=0,
    )
    start = max(0, first_pos - radius)
    end = min(len(clean), first_pos + radius + max(len(t) for t in terms))
    window = clean[start:end]
    prefix = "…" if start > 0 else ""
    suffix = "…" if end < len(clean) else ""
    pattern = re.compile(
        "|".join(re.escape(term) for term in sorted(set(terms), key=len, reverse=True)),
        re.IGNORECASE,
    )
    parts = []
    cursor = 0
    for match in pattern.finditer(window):
        parts.append(html.escape(window[cursor : match.start()]))
        parts.append(f"<mark>{html.escape(match.group(0))}</mark>")
        cursor = match.end()
    parts.append(html.escape(window[cursor:]))
    return f"{prefix}{''.join(parts)}{suffix}"


def _sanitize_ts_headline(raw_headline):
    placeholder_open = "\x01MARK_OPEN\x01"
    placeholder_close = "\x01MARK_CLOSE\x01"
    staged = (
        str(raw_headline or "")
        .replace("<mark>", placeholder_open)
        .replace("</mark>", placeholder_close)
    )
    escaped = html.escape(staged)
    return escaped.replace(placeholder_open, "<mark>").replace(placeholder_close, "</mark>")


def _ensure_course_project(user, dojo, existing_by_dojo=None):
    if existing_by_dojo is not None and dojo.dojo_id in existing_by_dojo:
        return existing_by_dojo[dojo.dojo_id]
    project = TeachingCourseProjects.query.filter_by(
        owner_id=user.id,
        dojo_id=dojo.dojo_id,
    ).first()
    if project is None:
        project = TeachingCourseProjects(
            owner_id=user.id,
            dojo_id=dojo.dojo_id,
            title=str(dojo.name or dojo.id)[:240],
            icon="graduation-cap",
            icon_color="emerald",
            custom_instructions="",
            pinned_material_ids=[],
        )
        db.session.add(project)
        db.session.flush()
    if existing_by_dojo is not None:
        existing_by_dojo[dojo.dojo_id] = project
    return project


def _active_course_activity(user, dojo_ids):
    live_by_dojo = {
        dojo_id: {"liveDot": False, "activeRunCount": 0, "activeThreadIds": []}
        for dojo_id in dojo_ids
    }
    if not dojo_ids:
        return live_by_dojo
    jobs = (
        TeachingJobs.query.filter(
            TeachingJobs.owner_id == user.id,
            TeachingJobs.dojo_id.in_(dojo_ids),
            TeachingJobs.status.in_(ACTIVE_JOB_STATUSES),
            TeachingJobs.kind.notin_(("material.analyze", "material.enrich")),
        )
        .all()
    )
    for job in jobs:
        if bool((job.payload or {}).get("harnessInternal")):
            continue
        bucket = live_by_dojo.get(job.dojo_id)
        if bucket is None:
            continue
        bucket["liveDot"] = True
        bucket["activeRunCount"] += 1
        if job.thread_id and job.thread_id not in bucket["activeThreadIds"]:
            bucket["activeThreadIds"].append(job.thread_id)

    authoring_jobs = (
        LearningAuthoringJobs.query.filter(
            LearningAuthoringJobs.author_id == user.id,
            LearningAuthoringJobs.dojo_id.in_(dojo_ids),
            LearningAuthoringJobs.status.in_(("QUEUED", "RUNNING")),
        )
        .all()
    )
    for ajob in authoring_jobs:
        bucket = live_by_dojo.get(ajob.dojo_id)
        if bucket is not None:
            bucket["liveDot"] = True
            bucket["activeRunCount"] += 1

    batches = (
        TeachingGenerationBatches.query.filter(
            TeachingGenerationBatches.owner_id == user.id,
            TeachingGenerationBatches.dojo_id.in_(dojo_ids),
            TeachingGenerationBatches.status.in_(ACTIVE_BATCH_STATUSES),
        )
        .all()
    )
    for batch in batches:
        bucket = live_by_dojo.get(batch.dojo_id)
        if bucket is not None:
            bucket["liveDot"] = True
            bucket["activeRunCount"] += 1
            if batch.thread_id and batch.thread_id not in bucket["activeThreadIds"]:
                bucket["activeThreadIds"].append(batch.thread_id)
    return live_by_dojo


def _resolve_project_standards(dojo_id, requested_type="general"):
    qtype = requested_type if requested_type in STANDARD_PROFILES else "general"
    try:
        primary = resolve_standards(course_id=dojo_id, question_type=qtype)
    except StandardsError as exc:
        return {
            "status": "unavailable",
            "error": str(exc),
            "locked": [],
            "layers": [],
            "requirements": {},
            "defaults": {},
            "provenance": None,
            "profiles": {},
        }
    profiles = {}
    for profile_name in ("general", "coding", "practice", "quiz", "simulation"):
        try:
            bundle = (
                primary
                if profile_name == qtype
                else resolve_standards(course_id=dojo_id, question_type=profile_name)
            )
            profiles[profile_name] = {
                "digest": bundle["digest"],
                "locked": bundle["locked"],
                "requirements": bundle["requirements"],
                "layerIds": [f"{layer['id']}@{layer['version']}" for layer in bundle["layers"]],
            }
        except StandardsError:
            continue
    return {
        "status": "ready",
        "schemaVersion": primary["schemaVersion"],
        "digest": primary["digest"],
        "provenance": standards_provenance(primary),
        "locked": primary["locked"],
        "requirements": primary["requirements"],
        "defaults": primary["defaults"],
        "origins": primary["origins"],
        "layers": [
            {
                "id": layer["id"],
                "level": layer["level"],
                "version": layer["version"],
                "digest": layer["digest"],
                "questionType": layer.get("questionType"),
                "locked": layer.get("locked") or [],
                "requirements": layer.get("requirements") or {},
                "content": layer.get("content") or "",
            }
            for layer in primary["layers"]
        ],
        "profiles": profiles,
    }


def _serialize_project(project, dojo, *, live_info=None, material_count=0, thread_count=0, include_modules=False):
    live_info = live_info or {"liveDot": False, "activeRunCount": 0, "activeThreadIds": []}
    is_ro = bool(dojo and readonly_course(dojo.dojo_id))
    modules = []
    if dojo is not None and include_modules:
        modules = [
            {
                "moduleIndex": mod.module_index,
                "id": mod.id,
                "name": mod.name or mod.id,
                "description": mod.description or "",
            }
            for mod in dojo.modules
        ]
    return {
        "id": project.id,
        "dojoId": dojo.dojo_id if dojo is not None else project.dojo_id,
        "referenceId": dojo.reference_id if dojo is not None else project.id,
        "title": (project.title or (dojo.name if dojo is not None else "")) or "未命名课程项目",
        "dojoName": (dojo.name or dojo.id) if dojo is not None else None,
        "customTitle": project.title,
        "description": (dojo.description or "") if dojo is not None else "",
        "icon": project.icon or "graduation-cap",
        "iconColor": project.icon_color or "emerald",
        "accentColor": project.icon_color or "emerald",
        "customInstructions": project.custom_instructions or "",
        "defaultSkill": project.default_skill,
        "pinnedMaterialIds": list(project.pinned_material_ids or []),
        "pinned": bool(project.pinned),
        "readonlyCourse": is_ro,
        "joinCode": course_join_code(dojo) if dojo is not None else None,
        "liveDot": bool(live_info.get("liveDot")),
        "activeRunCount": int(live_info.get("activeRunCount") or 0),
        "activeThreadIds": list(live_info.get("activeThreadIds") or []),
        "materialCount": int(material_count),
        "threadCount": int(thread_count),
        "modules": modules,
        "urls": (
            {
                "courseCenter": f"/teacher/courses?dojo={dojo.reference_id}",
                "studentHome": f"/{dojo.reference_id}",
            }
            if dojo is not None
            else {}
        ),
        "created": _timestamp(project.created),
        "updated": _timestamp(project.updated),
    }


def _resolve_project_and_dojo(user, dojo_ref):
    ref = str(dojo_ref or "").strip()
    if not ref:
        raise ScopeError("Course project not found")
    if ref.startswith("proj_"):
        project = TeachingCourseProjects.query.filter_by(id=ref, owner_id=user.id).first()
        if project is None or project.archived_at is not None:
            raise ScopeError("Course project not found")
        dojo = dojo_for_user(user, project.dojo_id, teacher=True) if project.dojo_id is not None else None
        return project, dojo
    dojo = dojo_for_user(user, int(ref) if ref.lstrip("-").isdigit() else ref, teacher=True)
    project = _ensure_course_project(user, dojo)
    return project, dojo


def _project_materials_view(user, dojo_id, pinned_ids):
    if dojo_id is None:
        return []
    pinned_set = set(pinned_ids or [])
    rows = (
        TeachingMaterials.query.filter(
            TeachingMaterials.owner_id == user.id,
            TeachingMaterials.dojo_id == dojo_id,
            TeachingMaterials.status != "ARCHIVED",
        )
        .order_by(TeachingMaterials.updated.desc())
        .limit(200)
        .all()
    )
    material_ids = [row.id for row in rows]
    latest_rev = {}
    if material_ids:
        for rev in (
            TeachingMaterialRevisions.query.filter(
                TeachingMaterialRevisions.material_id.in_(material_ids)
            )
            .order_by(
                TeachingMaterialRevisions.material_id,
                TeachingMaterialRevisions.revision.desc(),
            )
            .all()
        ):
            latest_rev.setdefault(rev.material_id, rev)
    views = []
    for row in rows:
        rev = latest_rev.get(row.id)
        analysis = ((rev.metadata_json or {}).get("analysis") or {}) if rev else {}
        coverage = analysis.get("coverage") or {}
        views.append(
            {
                "id": row.id,
                "dojoId": row.dojo_id,
                "title": row.title,
                "filename": _material_original_filename(row),
                "mimeType": row.mime_type,
                "size": row.size,
                "sha256": row.sha256,
                "status": row.status,
                "analysisStatus": rev.status if rev else None,
                "extractedCharacters": coverage.get("indexedCharacters") or coverage.get("extractedCharacters") or 0,
                "pinned": row.id in pinned_set,
                "previewMode": _material_preview_mode(row),
                "previewUrl": f"/pwncollege_api/v1/teaching/materials/{row.id}/preview",
                "downloadUrl": f"/pwncollege_api/v1/teaching/materials/{row.id}/download",
                "sourceRef": {"type": "material", "id": row.id},
                "created": _timestamp(row.created),
                "updated": _timestamp(row.updated),
            }
        )
    views.sort(key=lambda item: (not item["pinned"], item["updated"] or ""), reverse=False)
    return views


def _project_threads_view(user, project, dojo):
    filters = [TeachingAgentThreads.project_id == project.id]
    if dojo is not None:
        filters.append(TeachingAgentThreads.dojo_id == dojo.dojo_id)
    rows = (
        TeachingAgentThreads.query.filter(
            TeachingAgentThreads.user_id == user.id,
            TeachingAgentThreads.status == "ACTIVE",
            TeachingAgentThreads.phase != "SELF_LEARNING",
            or_(*filters),
        )
        .order_by(TeachingAgentThreads.pinned.desc(), TeachingAgentThreads.updated.desc())
        .limit(100)
        .all()
    )
    base_views = _thread_list_views(rows)
    thread_ids = [row.id for row in rows]
    active_threads = set()
    artifact_by_thread = {}
    if thread_ids:
        for job in TeachingJobs.query.filter(
            TeachingJobs.owner_id == user.id,
            TeachingJobs.thread_id.in_(thread_ids),
            TeachingJobs.status.in_(ACTIVE_JOB_STATUSES),
            TeachingJobs.kind.notin_(("material.analyze", "material.enrich")),
        ).all():
            if not bool((job.payload or {}).get("harnessInternal")):
                active_threads.add(job.thread_id)
        card_rows = (
            db.session.query(TeachingAgentMessages.thread_id, ConversationCards.object_id)
            .join(ConversationCards, ConversationCards.message_id == TeachingAgentMessages.id)
            .filter(
                TeachingAgentMessages.thread_id.in_(thread_ids),
                ConversationCards.object_type == "artifact",
            )
            .order_by(ConversationCards.created.desc())
            .all()
        )
        for tid, art_id in card_rows:
            artifact_by_thread.setdefault(tid, art_id)
    by_row = {row.id: row for row in rows}
    enriched = []
    for item in base_views:
        row = by_row.get(item["id"])
        active_art = (row.active_artifact_id if row else None) or artifact_by_thread.get(item["id"])
        enriched.append(
            {
                **item,
                "projectId": (row.project_id if row and row.project_id else project.id),
                "liveDot": item["id"] in active_threads,
                "hasCanvasArtifact": bool(active_art),
                "activeArtifactId": active_art,
                "activeArtifactRevision": row.active_artifact_revision if row else None,
            }
        )
    return enriched


def register_project_and_entity_routes(teaching_ns):
    @teaching_ns.route("/projects")
    class TeachingCourseProjectsCollection(Resource):
        @authed_only
        def get(self):
            user = _current_user()
            try:
                _require_teacher(user)
            except ScopeError as exc:
                return _error(exc, 403, code="FORBIDDEN")
            dojos = _teacher_dojos(user, include_modules=True)
            dojo_ids = [dojo.dojo_id for dojo in dojos]
            existing = {
                row.dojo_id: row
                for row in TeachingCourseProjects.query.filter(
                    TeachingCourseProjects.owner_id == user.id,
                    TeachingCourseProjects.dojo_id.in_(dojo_ids) if dojo_ids else False,
                ).all()
            }
            created_new = False
            for dojo in dojos:
                if dojo.dojo_id not in existing:
                    created_new = True
                _ensure_course_project(user, dojo, existing)
            if created_new:
                db.session.commit()

            live_map = _active_course_activity(user, dojo_ids)
            mat_counts = dict(
                db.session.query(TeachingMaterials.dojo_id, func.count(TeachingMaterials.id))
                .filter(
                    TeachingMaterials.owner_id == user.id,
                    TeachingMaterials.dojo_id.in_(dojo_ids),
                    TeachingMaterials.status != "ARCHIVED",
                )
                .group_by(TeachingMaterials.dojo_id)
                .all()
            ) if dojo_ids else {}
            thr_counts = dict(
                db.session.query(TeachingAgentThreads.dojo_id, func.count(TeachingAgentThreads.id))
                .filter(
                    TeachingAgentThreads.user_id == user.id,
                    TeachingAgentThreads.dojo_id.in_(dojo_ids),
                    TeachingAgentThreads.status == "ACTIVE",
                    TeachingAgentThreads.phase != "SELF_LEARNING",
                )
                .group_by(TeachingAgentThreads.dojo_id)
                .all()
            ) if dojo_ids else {}

            projects = [
                _serialize_project(
                    existing[dojo.dojo_id],
                    dojo,
                    live_info=live_map.get(dojo.dojo_id),
                    material_count=mat_counts.get(dojo.dojo_id, 0),
                    thread_count=thr_counts.get(dojo.dojo_id, 0),
                    include_modules=True,
                )
                for dojo in dojos
            ]
            personal_projects = (
                TeachingCourseProjects.query.filter(
                    TeachingCourseProjects.owner_id == user.id,
                    TeachingCourseProjects.dojo_id.is_(None),
                    TeachingCourseProjects.archived_at.is_(None),
                )
                .order_by(TeachingCourseProjects.pinned.desc(), TeachingCourseProjects.updated.desc())
                .all()
            )
            if personal_projects:
                personal_ids = [row.id for row in personal_projects]
                personal_thr_counts = dict(
                    db.session.query(TeachingAgentThreads.project_id, func.count(TeachingAgentThreads.id))
                    .filter(
                        TeachingAgentThreads.user_id == user.id,
                        TeachingAgentThreads.project_id.in_(personal_ids),
                        TeachingAgentThreads.status == "ACTIVE",
                        TeachingAgentThreads.phase != "SELF_LEARNING",
                    )
                    .group_by(TeachingAgentThreads.project_id)
                    .all()
                )
                personal_live_ids = {
                    pid
                    for (pid,) in db.session.query(TeachingAgentThreads.project_id)
                    .join(TeachingJobs, TeachingJobs.thread_id == TeachingAgentThreads.id)
                    .filter(
                        TeachingAgentThreads.user_id == user.id,
                        TeachingAgentThreads.project_id.in_(personal_ids),
                        TeachingJobs.status.in_(ACTIVE_JOB_STATUSES),
                    )
                    .distinct()
                    .all()
                }
                for row in personal_projects:
                    projects.append(
                        _serialize_project(
                            row,
                            None,
                            live_info={"activeCount": 1 if row.id in personal_live_ids else 0, "liveDot": row.id in personal_live_ids},
                            material_count=0,
                            thread_count=personal_thr_counts.get(row.id, 0),
                            include_modules=True,
                        )
                    )
            projects.sort(
                key=lambda item: (
                    not item["pinned"],
                    not item["liveDot"],
                    item["title"],
                )
            )
            return _ok({"projects": projects})

        @authed_only
        def post(self):
            user = _current_user()
            try:
                _require_teacher(user)
            except ScopeError as exc:
                return _error(exc, 403, code="FORBIDDEN")
            body = _body()
            raw_title = body.get("title")
            if raw_title is not None and not isinstance(raw_title, str):
                return _error("title 必须是字符串。")
            clean_title = str(raw_title or "").strip()[:240]

            raw_icon = body.get("icon")
            clean_icon = str(raw_icon or "folder").strip()[:32] or "folder"

            raw_color = body.get("iconColor") or body.get("accentColor")
            if raw_color is not None:
                try:
                    clean_color = _normalize_project_color(raw_color)
                except ValueError as exc:
                    return _error(exc)
            else:
                clean_color = "emerald"

            raw_inst = body.get("customInstructions")
            if raw_inst is not None and not isinstance(raw_inst, str):
                return _error("customInstructions 必须是字符串。")
            if len(str(raw_inst or "")) > 16000:
                return _error("课程自定义教学偏好不能超过 16000 字。", 413)
            clean_inst = str(raw_inst or "").strip()

            raw_skill = body.get("defaultSkill")
            if raw_skill not in (None, "") and (not isinstance(raw_skill, str) or len(raw_skill) > 64):
                return _error("defaultSkill 格式无效。")
            clean_skill = raw_skill.strip() if isinstance(raw_skill, str) and raw_skill.strip() else None

            raw_pinned = body.get("pinned", False)
            if not isinstance(raw_pinned, bool):
                return _error("pinned 必须是布尔值。")

            raw_dojo = body.get("dojoId")
            dojo = None
            if raw_dojo is not None and str(raw_dojo).strip() != "":
                try:
                    dojo = dojo_for_user(user, raw_dojo, teacher=True)
                except ScopeError as exc:
                    return _error(exc, 404, code="NOT_FOUND")
                project = TeachingCourseProjects.query.filter_by(
                    owner_id=user.id,
                    dojo_id=dojo.dojo_id,
                ).first()
                created = project is None
                if project is None:
                    project = TeachingCourseProjects(
                        owner_id=user.id,
                        dojo_id=dojo.dojo_id,
                        title=(clean_title or dojo.name or dojo.id or f"课程 {dojo.dojo_id}")[:240],
                        icon=clean_icon,
                        icon_color=clean_color,
                        custom_instructions=clean_inst,
                        default_skill=clean_skill,
                        pinned=raw_pinned,
                        pinned_material_ids=[],
                        metadata_json={"dojoReferenceId": dojo.reference_id},
                    )
                    db.session.add(project)
                else:
                    if clean_title:
                        project.title = clean_title
                    if raw_icon is not None:
                        project.icon = clean_icon
                    if raw_color is not None:
                        project.icon_color = clean_color
                    if "customInstructions" in body:
                        project.custom_instructions = clean_inst
                    if "defaultSkill" in body:
                        project.default_skill = clean_skill
                    if "pinned" in body:
                        project.pinned = raw_pinned
                    project.archived_at = None
                    project.updated = datetime.datetime.utcnow()
                db.session.commit()
                return _ok(
                    {
                        "project": _serialize_project(project, dojo, include_modules=True),
                        "authoringStandards": _resolve_project_standards(dojo.dojo_id, "general"),
                    },
                    201 if created else 200,
                )

            if not clean_title:
                return _error("项目名称不能为空。")
            project = TeachingCourseProjects(
                owner_id=user.id,
                dojo_id=None,
                title=clean_title,
                icon=clean_icon,
                icon_color=clean_color,
                custom_instructions=clean_inst,
                default_skill=clean_skill,
                pinned=raw_pinned,
                pinned_material_ids=[],
                metadata_json={"standalone": True},
            )
            db.session.add(project)
            db.session.commit()
            return _ok(
                {
                    "project": _serialize_project(project, None, include_modules=True),
                    "authoringStandards": _resolve_project_standards(None, "general"),
                },
                201,
            )

    @teaching_ns.route("/projects/<string:dojo_ref>")
    class TeachingCourseProjectDetail(Resource):
        @authed_only
        def get(self, dojo_ref):
            user = _current_user()
            try:
                _require_teacher(user)
                project, dojo = _resolve_project_and_dojo(user, dojo_ref)
                db.session.commit()
            except ScopeError as exc:
                db.session.rollback()
                return _error(exc, 404, code="NOT_FOUND")
            requested_type = str(request.args.get("type") or "general").strip().lower()
            dojo_id = dojo.dojo_id if dojo is not None else project.dojo_id
            live_map = _active_course_activity(user, [dojo_id] if dojo_id is not None else [])
            materials = _project_materials_view(user, dojo_id, project.pinned_material_ids)
            threads = _project_threads_view(user, project, dojo)
            standards = _resolve_project_standards(dojo_id, requested_type)
            return _ok(
                {
                    "project": _serialize_project(
                        project,
                        dojo,
                        live_info=live_map.get(dojo_id),
                        material_count=len(materials),
                        thread_count=len(threads),
                        include_modules=True,
                    ),
                    "authoringStandards": standards,
                    "materials": materials,
                    "threads": threads,
                }
            )

        @authed_only
        def patch(self, dojo_ref):
            user = _current_user()
            try:
                _require_teacher(user)
                project, dojo = _resolve_project_and_dojo(user, dojo_ref)
            except ScopeError as exc:
                db.session.rollback()
                return _error(exc, 404, code="NOT_FOUND")
            body = _body()
            if "customInstructions" in body:
                raw_inst = body.get("customInstructions")
                if raw_inst is not None and not isinstance(raw_inst, str):
                    return _error("customInstructions 必须是字符串。")
                if len(str(raw_inst or "")) > 16000:
                    return _error("课程自定义教学偏好不能超过 16000 字。", 413)
                project.custom_instructions = str(raw_inst or "").strip()
            if "title" in body and isinstance(body["title"], str) and body["title"].strip():
                project.title = body["title"].strip()[:240]
            if "icon" in body and isinstance(body["icon"], str) and body["icon"].strip():
                project.icon = body["icon"].strip()[:32]
            color = body.get("iconColor") or body.get("accentColor")
            if color is not None:
                try:
                    project.icon_color = _normalize_project_color(color)
                except ValueError as exc:
                    return _error(exc)
            if "defaultSkill" in body:
                skill = body.get("defaultSkill")
                if skill not in (None, "") and (not isinstance(skill, str) or len(skill) > 64):
                    return _error("defaultSkill 格式无效。")
                project.default_skill = skill.strip() if isinstance(skill, str) and skill.strip() else None
            if "pinned" in body:
                if not isinstance(body["pinned"], bool):
                    return _error("pinned 必须是布尔值。")
                project.pinned = body["pinned"]
            if "pinnedMaterialIds" in body:
                raw_pins = body.get("pinnedMaterialIds")
                if not isinstance(raw_pins, list) or len(raw_pins) > 50:
                    return _error("置顶资料列表无效。")
                clean_pins = [str(item).strip() for item in raw_pins if isinstance(item, str) and item.strip()]
                if clean_pins and dojo is not None:
                    owned_ids = {
                        row.id
                        for row in TeachingMaterials.query.filter(
                            TeachingMaterials.id.in_(clean_pins),
                            TeachingMaterials.owner_id == user.id,
                            TeachingMaterials.dojo_id == dojo.dojo_id,
                            TeachingMaterials.status != "ARCHIVED",
                        ).all()
                    }
                    clean_pins = [mid for mid in clean_pins if mid in owned_ids]
                project.pinned_material_ids = clean_pins
            project.updated = datetime.datetime.utcnow()
            db.session.commit()
            dojo_id = dojo.dojo_id if dojo is not None else project.dojo_id
            standards = _resolve_project_standards(dojo_id, "general")
            return _ok(
                {
                    "project": _serialize_project(project, dojo, include_modules=True),
                    "authoringStandards": standards,
                }
            )

    @teaching_ns.route("/entities/suggest", "/entities")
    class TeachingEntitySuggest(Resource):
        @authed_only
        def get(self):
            user = _current_user()
            try:
                _require_teacher(user)
            except ScopeError as exc:
                return _error(exc, 403, code="FORBIDDEN")

            query_text = str(request.args.get("q") or "").strip()
            needle = query_text.lower()
            raw_dojo = str(request.args.get("dojo") or request.args.get("dojoId") or "").strip()
            raw_types = str(request.args.get("types") or "").strip()
            requested_types = (
                {part.strip().lower() for part in raw_types.split(",") if part.strip()} & ENTITY_DIMENSIONS
                if raw_types
                else set(ENTITY_DIMENSIONS)
            )
            limit = max(1, min(60, request.args.get("limit", default=30, type=int) or 30))

            if raw_dojo:
                try:
                    scoped_dojo = dojo_for_user(
                        user,
                        int(raw_dojo) if raw_dojo.lstrip("-").isdigit() else raw_dojo,
                        teacher=True,
                    )
                except ScopeError as exc:
                    return _error(exc, 404, code="NOT_FOUND")
                authorized_dojos = [scoped_dojo]
            else:
                authorized_dojos = _teacher_dojos(user, include_modules=True)

            dojo_ids = [d.dojo_id for d in authorized_dojos]
            dojos_by_id = {d.dojo_id: d for d in authorized_dojos}

            def matches(*fields):
                if not needle:
                    return True
                return any(needle in str(field or "").lower() for field in fields)

            entities = []

            if "course" in requested_types:
                for dojo in authorized_dojos:
                    if matches(dojo.name, dojo.id, dojo.reference_id):
                        entities.append(
                            {
                                "type": "course",
                                "kind": "course",
                                "id": dojo.reference_id,
                                "dojoId": dojo.dojo_id,
                                "label": dojo.name or dojo.id,
                                "subtitle": f"课程 · {dojo.reference_id}",
                            }
                        )

            if "module" in requested_types and dojo_ids:
                mod_rows = (
                    DojoModules.query.filter(DojoModules.dojo_id.in_(dojo_ids))
                    .order_by(DojoModules.dojo_id, DojoModules.module_index)
                    .limit(120)
                    .all()
                )
                for mod in mod_rows:
                    parent = dojos_by_id.get(mod.dojo_id)
                    course_name = (parent.name or parent.id) if parent else str(mod.dojo_id)
                    label = f"{course_name} / {mod.name or mod.id}"
                    if matches(label, mod.id, mod.description):
                        entities.append(
                            {
                                "type": "module",
                                "kind": "module",
                                "id": f"{parent.reference_id if parent else mod.dojo_id}:{mod.module_index}",
                                "dojoId": mod.dojo_id,
                                "moduleIndex": mod.module_index,
                                "label": mod.name or mod.id,
                                "subtitle": f"章节 · {course_name}",
                            }
                        )

            if "material" in requested_types:
                mat_query = TeachingMaterials.query.filter(
                    TeachingMaterials.owner_id == user.id,
                    TeachingMaterials.status != "ARCHIVED",
                )
                if raw_dojo and dojo_ids:
                    mat_query = mat_query.filter(
                        or_(
                            TeachingMaterials.dojo_id.in_(dojo_ids),
                            TeachingMaterials.dojo_id.is_(None),
                        )
                    )
                for mat in mat_query.order_by(TeachingMaterials.updated.desc()).limit(60).all():
                    fname = _material_original_filename(mat)
                    if matches(mat.title, fname):
                        entities.append(
                            {
                                "type": "material",
                                "kind": "material",
                                "id": mat.id,
                                "dojoId": mat.dojo_id,
                                "label": mat.title or fname,
                                "subtitle": f"课程资料 · {mat.status}",
                                "status": mat.status,
                                "sourceRef": {"type": "material", "id": mat.id},
                            }
                        )

            if "library-item" in requested_types:
                lib_rows = (
                    MaterialLibraryItems.query.filter(
                        MaterialLibraryItems.archived.is_(False),
                        or_(
                            MaterialLibraryItems.owner_id == user.id,
                            MaterialLibraryItems.visibility != "private",
                        ),
                    )
                    .order_by(MaterialLibraryItems.updated.desc())
                    .limit(60)
                    .all()
                )
                for item in lib_rows:
                    if matches(item.title, item.description, item.content_type):
                        entities.append(
                            {
                                "type": "library-item",
                                "kind": "library-item",
                                "id": item.id,
                                "version": item.version,
                                "label": item.title,
                                "subtitle": f"跨课素材库 · v{item.version} · {item.content_type}",
                                "sourceRef": {
                                    "type": "library-item",
                                    "id": item.id,
                                    "version": item.version,
                                },
                            }
                        )

            if ("artifact" in requested_types or "challenge" in requested_types) and dojo_ids:
                if "challenge" in requested_types:
                    ch_rows = (
                        DojoChallenges.query.filter(DojoChallenges.dojo_id.in_(dojo_ids))
                        .order_by(DojoChallenges.dojo_id, DojoChallenges.module_index, DojoChallenges.challenge_index)
                        .limit(80)
                        .all()
                    )
                    for ch in ch_rows:
                        if matches(ch.name, ch.id):
                            parent = dojos_by_id.get(ch.dojo_id)
                            entities.append(
                                {
                                    "type": "challenge",
                                    "kind": "challenge",
                                    "id": f"{ch.dojo_id}:{ch.challenge_id or ch.id}",
                                    "challengeId": ch.challenge_id,
                                    "dojoId": ch.dojo_id,
                                    "moduleIndex": ch.module_index,
                                    "label": ch.name or ch.id,
                                    "subtitle": f"既有题目 · {(parent.name if parent else ch.dojo_id)}",
                                }
                            )
                if "artifact" in requested_types:
                    art_query = TeachingArtifacts.query.filter(
                        TeachingArtifacts.owner_id == user.id,
                        TeachingArtifacts.status != "ARCHIVED",
                        TeachingArtifacts.self_workspace_id.is_(None),
                    )
                    if raw_dojo:
                        art_query = art_query.filter(TeachingArtifacts.dojo_id.in_(dojo_ids))
                    for art in art_query.order_by(TeachingArtifacts.updated.desc()).limit(60).all():
                        if matches(art.title, art.artifact_type):
                            entities.append(
                                {
                                    "type": "artifact",
                                    "kind": "artifact",
                                    "id": art.id,
                                    "dojoId": art.dojo_id,
                                    "moduleIndex": art.module_index,
                                    "artifactType": art.artifact_type,
                                    "revision": art.current_revision,
                                    "label": f"{art.title} v{art.current_revision}",
                                    "subtitle": f"教学产物 · {art.artifact_type}",
                                }
                            )

            if "standard" in requested_types:
                target_course_id = dojo_ids[0] if len(dojo_ids) == 1 else None
                seen_layers = set()
                for qtype in ("general", "coding", "practice", "quiz", "simulation"):
                    try:
                        bundle = resolve_standards(course_id=target_course_id, question_type=qtype)
                    except StandardsError:
                        continue
                    for layer in bundle["layers"]:
                        if layer["id"] in seen_layers:
                            continue
                        seen_layers.add(layer["id"])
                        label = f"{layer['id']} v{layer['version']}"
                        if matches(label, layer.get("questionType"), layer.get("level")):
                            entities.append(
                                {
                                    "type": "standard",
                                    "kind": "standard",
                                    "id": layer["id"],
                                    "version": layer["version"],
                                    "digest": layer["digest"],
                                    "locked": bool(layer.get("locked")),
                                    "dojoId": target_course_id,
                                    "label": label,
                                    "subtitle": "🔒 平台锁定出题规范" if layer.get("locked") else "分层出题规范",
                                }
                            )

            if "analytics" in requested_types:
                for dojo in authorized_dojos[:12]:
                    label = f"{dojo.name or dojo.id} 班级学情快照"
                    if matches(label, "学情", "薄弱点", "通过率", dojo.name):
                        entities.append(
                            {
                                "type": "analytics",
                                "kind": "analytics",
                                "id": f"analytics:{dojo.dojo_id}",
                                "dojoId": dojo.dojo_id,
                                "label": label,
                                "subtitle": "班级高频卡点与通过率摘要",
                            }
                        )

            if "runtime" in requested_types:
                for runtime_id, profile in RUNTIME_PROFILES.items():
                    if isinstance(profile, dict):
                        title = profile.get("label") or profile.get("name") or runtime_id
                        description = profile.get("description")
                    else:
                        title = getattr(profile, "label", None) or getattr(profile, "name", None) or runtime_id
                        description = getattr(profile, "description", None)
                    if matches(runtime_id, title, description, "环境", "ollydbg"):
                        entities.append(
                            {
                                "type": "runtime",
                                "kind": "environment",
                                "id": runtime_id,
                                "runtimeEnvironment": runtime_id,
                                "label": str(title),
                                "subtitle": f"实训客户机环境 · {runtime_id}",
                            }
                        )

            return _ok({"entities": entities[:limit], "query": query_text})

    @teaching_ns.route("/threads/search", "/search")
    class TeachingThreadsFullTextSearch(Resource):
        @authed_only
        def get(self):
            user = _current_user()
            try:
                _require_teacher(user)
            except ScopeError as exc:
                return _error(exc, 403, code="FORBIDDEN")

            query_text = re.sub(r"\s+", " ", str(request.args.get("q") or "")).strip()[:160]
            include_archived = str(request.args.get("includeArchived") or "").strip().lower() in {
                "1",
                "true",
                "yes",
            }
            active_runs_only = str(request.args.get("activeOnly") or "").strip().lower() in {
                "1",
                "true",
                "yes",
            }
            limit = max(1, min(50, request.args.get("limit", default=20, type=int) or 20))
            allowed_statuses = ("ACTIVE", "ARCHIVED") if include_archived else ("ACTIVE",)

            active_job_threads = {
                tid
                for (tid,) in db.session.query(TeachingJobs.thread_id)
                .filter(
                    TeachingJobs.owner_id == user.id,
                    TeachingJobs.thread_id.isnot(None),
                    TeachingJobs.status.in_(ACTIVE_JOB_STATUSES),
                    TeachingJobs.kind.notin_(("material.analyze", "material.enrich")),
                )
                .all()
                if tid
            }

            if not query_text:
                base_q = TeachingAgentThreads.query.filter(
                    TeachingAgentThreads.user_id == user.id,
                    TeachingAgentThreads.phase != "SELF_LEARNING",
                    TeachingAgentThreads.status.in_(allowed_statuses),
                )
                if active_runs_only:
                    if not active_job_threads:
                        return _ok({"results": [], "query": "", "engine": "recent"})
                    base_q = base_q.filter(TeachingAgentThreads.id.in_(active_job_threads))
                recent = (
                    base_q.order_by(TeachingAgentThreads.pinned.desc(), TeachingAgentThreads.updated.desc())
                    .limit(limit)
                    .all()
                )
                views = _thread_list_views(recent)
                return _ok(
                    {
                        "results": [
                            {
                                "threadId": item["id"],
                                "title": item["title"],
                                "titleHighlight": html.escape(item["title"]),
                                "snippet": html.escape(item.get("latestMessage") or ""),
                                "matchedMessageId": None,
                                "dojoId": item["dojoId"],
                                "status": item["status"],
                                "pinned": item["pinned"],
                                "liveDot": item["id"] in active_job_threads,
                                "updated": item["updated"],
                            }
                            for item in views
                        ],
                        "query": "",
                        "engine": "recent",
                    }
                )

            results = []
            seen_thread_ids = set()
            dialect = db.engine.dialect.name

            if dialect == "postgresql":
                fts_sql = text(
                    """
                    WITH q AS (SELECT websearch_to_tsquery('simple', :query) AS tsq)
                    SELECT
                        t.id AS thread_id,
                        t.title AS title,
                        t.dojo_id AS dojo_id,
                        t.project_id AS project_id,
                        t.status AS status,
                        t.pinned AS pinned,
                        t.updated AS updated,
                        m.msg_id AS message_id,
                        ts_headline(
                            'simple',
                            coalesce(t.title, ''),
                            q.tsq,
                            'StartSel=<mark>, StopSel=</mark>, HighlightAll=TRUE'
                        ) AS title_hl,
                        CASE
                            WHEN m.msg_content IS NOT NULL THEN ts_headline(
                                'simple',
                                left(m.msg_content, 8000),
                                q.tsq,
                                'StartSel=<mark>, StopSel=</mark>, MaxFragments=2, MaxWords=22, MinWords=6'
                            )
                            ELSE ''
                        END AS snippet_hl,
                        (
                            CASE WHEN t.search_tsv @@ q.tsq THEN ts_rank_cd(t.search_tsv, q.tsq) * 2.0 ELSE 0.0 END
                            + COALESCE(m.msg_rank, 0.0)
                        ) AS score
                    FROM teaching_agent_threads t
                    CROSS JOIN q
                    LEFT JOIN LATERAL (
                        SELECT
                            msg.id AS msg_id,
                            msg.content AS msg_content,
                            ts_rank_cd(msg.search_tsv, q.tsq) AS msg_rank
                        FROM teaching_agent_messages msg
                        WHERE msg.thread_id = t.id
                          AND msg.user_id = :uid
                          AND msg.search_tsv @@ q.tsq
                        ORDER BY ts_rank_cd(msg.search_tsv, q.tsq) DESC, msg.id DESC
                        LIMIT 1
                    ) m ON TRUE
                    WHERE t.user_id = :uid
                      AND t.phase != 'SELF_LEARNING'
                      AND t.status = ANY(:statuses)
                      AND (t.search_tsv @@ q.tsq OR m.msg_id IS NOT NULL)
                    ORDER BY score DESC, t.updated DESC
                    LIMIT :lim
                    """
                )
                rows = db.session.execute(
                    fts_sql,
                    {
                        "query": query_text,
                        "uid": user.id,
                        "statuses": list(allowed_statuses),
                        "lim": limit,
                    },
                ).fetchall()
                for row in rows:
                    if active_runs_only and row.thread_id not in active_job_threads:
                        continue
                    seen_thread_ids.add(row.thread_id)
                    results.append(
                        {
                            "threadId": row.thread_id,
                            "title": row.title,
                            "titleHighlight": _sanitize_ts_headline(row.title_hl or row.title),
                            "snippet": _sanitize_ts_headline(row.snippet_hl or ""),
                            "matchedMessageId": row.message_id,
                            "dojoId": row.dojo_id,
                            "projectId": row.project_id,
                            "status": row.status,
                            "pinned": bool(row.pinned),
                            "liveDot": row.thread_id in active_job_threads,
                            "updated": _timestamp(row.updated),
                        }
                    )

            remaining = limit - len(results)
            if remaining > 0:
                pattern = f"%{query_text}%"
                matched_msgs = (
                    TeachingAgentMessages.query.join(
                        TeachingAgentThreads,
                        TeachingAgentThreads.id == TeachingAgentMessages.thread_id,
                    )
                    .filter(
                        TeachingAgentThreads.user_id == user.id,
                        TeachingAgentThreads.phase != "SELF_LEARNING",
                        TeachingAgentThreads.status.in_(allowed_statuses),
                        TeachingAgentMessages.content.ilike(pattern),
                    )
                    .order_by(TeachingAgentMessages.id.desc())
                    .limit(remaining * 4)
                    .all()
                )
                msg_by_thread = {}
                for msg in matched_msgs:
                    msg_by_thread.setdefault(msg.thread_id, msg)

                thread_q = TeachingAgentThreads.query.filter(
                    TeachingAgentThreads.user_id == user.id,
                    TeachingAgentThreads.phase != "SELF_LEARNING",
                    TeachingAgentThreads.status.in_(allowed_statuses),
                    or_(
                        TeachingAgentThreads.title.ilike(pattern),
                        TeachingAgentThreads.id.in_(list(msg_by_thread.keys())) if msg_by_thread else False,
                    ),
                )
                if seen_thread_ids:
                    thread_q = thread_q.filter(~TeachingAgentThreads.id.in_(seen_thread_ids))
                fallback_threads = (
                    thread_q.order_by(TeachingAgentThreads.pinned.desc(), TeachingAgentThreads.updated.desc())
                    .limit(remaining)
                    .all()
                )
                for thr in fallback_threads:
                    if active_runs_only and thr.id not in active_job_threads:
                        continue
                    hit_msg = msg_by_thread.get(thr.id)
                    results.append(
                        {
                            "threadId": thr.id,
                            "title": thr.title,
                            "titleHighlight": _highlight_escaped_snippet(thr.title, query_text, radius=120),
                            "snippet": (
                                _highlight_escaped_snippet(hit_msg.content, query_text)
                                if hit_msg is not None
                                else _highlight_escaped_snippet(thr.title, query_text)
                            ),
                            "matchedMessageId": hit_msg.id if hit_msg is not None else None,
                            "dojoId": thr.dojo_id,
                            "projectId": getattr(thr, "project_id", None),
                            "status": thr.status,
                            "pinned": bool(thr.pinned),
                            "liveDot": thr.id in active_job_threads,
                            "updated": _timestamp(thr.updated),
                        }
                    )

            return _ok(
                {
                    "results": results[:limit],
                    "query": query_text,
                    "engine": "postgresql-fts" if dialect == "postgresql" else "ilike-fallback",
                }
            )
