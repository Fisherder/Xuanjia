"""Course material upload, preview, download, archive inspection, and chapter routes."""

import codecs
import datetime
import hashlib
import io
import mimetypes
import os
import pathlib
import re
import secrets
import stat
import tarfile
import tempfile
import uuid
import zipfile

from flask import request, send_file
from flask_restx import Resource
from CTFd.models import db
from CTFd.utils.decorators import authed_only

from .... import config
from ....models import (
    DojoAdmins,
    DojoResources,
    TeachingAgentActions,
    TeachingAgentMessages,
    TeachingAgentThreads,
    TeachingMaterialChunks,
    TeachingMaterialRevisions,
    TeachingMaterials,
    TeachingJobs,
)
from ....agent_runtime.artifacts import content_hash
from ....agent_runtime.local_extract import locally_extractable
from ....agent_runtime.jobs import enqueue_job, job_view, retry_job
from ....agent_runtime import course_policy
from ....agent_runtime.scope import ScopeError, dojo_for_user

from ._namespace import (
    ALLOWED_MATERIAL_FILENAMES,
    ALLOWED_MATERIAL_SUFFIXES,
    ALLOWED_MIME_PREFIXES,
    DEFAULT_THREAD_TITLES,
    MAX_UPLOAD_BYTES,
    _body,
    _error,
    _ok,
    _timestamp,
    teaching_namespace,
)
from .helpers_attachments import (
    _lock_material_digest,
    _material_attachment_view,
    _material_jobs,
    _material_lineage_impact,
    _material_original_filename,
    _material_preview_mode,
    _remember_thread_attachment,
)
from .helpers_core import (
    _active_resource_job,
    _current_user,
    _is_plain_text_source_material,
    _management_audit,
    _material_leaf_name,
    _require_teacher,
    _safe_material_filename,
    _scan_material_security,
    _supplied_idempotency,
    _valid_material_signature,
)
from .helpers_context import (
    _action_view,
    _thread_for_dojo_action,
    _thread_for_owner,
    _thread_view,
)

MAX_ARCHIVE_COMPRESSED_BYTES = 25 * 1024 * 1024
MAX_ARCHIVE_UNCOMPRESSED_BYTES = 16 * 1024 * 1024
MAX_ARCHIVE_SINGLE_FILE_BYTES = 2 * 1024 * 1024
MAX_ARCHIVE_STARTER_FILE_BYTES = 256 * 1024
MAX_ARCHIVE_ENTRIES = 256
MAX_ARCHIVE_COMPRESSION_RATIO = 100

def _record_conversation_upload(thread, user, material, job, *, ask_intent):
    _remember_thread_attachment(
        thread,
        material,
        job,
        status="AWAITING_INTENT" if ask_intent else "ACTIVE",
    )
    if ask_intent:
        attachment = _material_attachment_view(material, job=job)
        db.session.add(
            TeachingAgentMessages(
                thread_id=thread.id,
                user_id=user.id,
                role="user",
                content=f"上传文件《{material.title}》",
                metadata_json={
                    "client": "teacher-global-upload",
                    "attachments": [attachment],
                    "uploadOnly": True,
                },
            )
        )
        db.session.add(
            TeachingAgentMessages(
                thread_id=thread.id,
                user_id=user.id,
                role="assistant",
                content=(
                    f"已收到《{material.title}》。你希望我如何处理这份文件？"
                    "可以把它添加到某门课程的某个章节资料中，也可以根据它创建课件、"
                    "CTF 实践题或模拟演示。请直接告诉我选择，以及目标课程和章节"
                    "（如适用）。"
                ),
                metadata_json={
                    "pending": False,
                    "presentation": "answer",
                    "attachmentRequest": {
                        "materialId": material.id,
                        "status": "AWAITING_INTENT",
                    },
                    "suggestions": [
                        "帮我把这份文件添加到课程“课程名称”的章节“章节名称”资料中。",
                        "帮我根据这份文件为课程“课程名称”的章节“章节名称”创建一份课件。",
                        "帮我根据这份文件为课程“课程名称”的章节“章节名称”创建 CTF 实践题。",
                        "帮我根据这份文件为课程“课程名称”的章节“章节名称”创建一个模拟演示。",
                    ],
                },
            )
        )
        if thread.title in DEFAULT_THREAD_TITLES:
            thread.title = f"处理《{material.title}》"[:240]
    thread.updated = datetime.datetime.utcnow()
    db.session.commit()


@teaching_namespace.route("/materials")
class Materials(Resource):
    @authed_only
    def get(self):
        user = _current_user()
        try:
            _require_teacher(user)
        except ScopeError as exc:
            return _error(exc, 403, code="FORBIDDEN")
        query = TeachingMaterials.query.filter(
            TeachingMaterials.owner_id == user.id,
            TeachingMaterials.status != "ARCHIVED",
        )
        dojo_id = request.args.get("dojoId", type=int)
        if dojo_id is not None:
            dojo_for_user(user, dojo_id, teacher=True)
            query = query.filter_by(dojo_id=dojo_id)
        rows = query.order_by(TeachingMaterials.updated.desc()).limit(200).all()
        material_ids = [row.id for row in rows]
        latest_revisions = {}
        if material_ids:
            revisions = (
                TeachingMaterialRevisions.query.filter(
                    TeachingMaterialRevisions.material_id.in_(material_ids)
                )
                .order_by(
                    TeachingMaterialRevisions.material_id,
                    TeachingMaterialRevisions.revision.desc(),
                )
                .all()
            )
            for revision in revisions:
                latest_revisions.setdefault(revision.material_id, revision)
        return _ok(
            {
                "materials": [
                    {
                        "id": row.id,
                        "dojoId": row.dojo_id,
                        "title": row.title,
                        "filename": _material_original_filename(row),
                        "mimeType": row.mime_type,
                        "size": row.size,
                        "sha256": row.sha256,
                        "status": row.status,
                        "metadata": row.metadata_json,
                        "analysis": (
                            (latest_revisions[row.id].metadata_json or {}).get(
                                "analysis"
                            )
                            if row.id in latest_revisions
                            else None
                        ),
                        "created": _timestamp(row.created),
                    }
                    for row in rows
                ]
            }
        )

    @authed_only
    def post(self):
        user = _current_user()
        try:
            _require_teacher(user)
            upload = request.files.get("file")
            raw_dojo_id = str(request.form.get("dojoId") or "").strip()
            thread_id = str(request.form.get("threadId") or "").strip() or None
            conversation_upload = str(
                request.form.get("conversationUpload") or ""
            ).lower() in {"1", "true", "yes"}
            stage_only = conversation_upload and str(
                request.form.get("stageOnly") or ""
            ).lower() in {"1", "true", "yes"}
            ask_intent = conversation_upload and (
                str(request.form.get("askIntent") or "").strip().lower()
                not in {"0", "false", "no"}
            )
            if upload is None or not upload.filename:
                return _error("请选择要上传的课程资料。")
            thread = _thread_for_owner(thread_id, user) if thread_id else None
            if conversation_upload and thread is None:
                thread = TeachingAgentThreads(
                    user_id=user.id,
                    title="新教学对话",
                    phase="COURSE_SETUP",
                    context={},
                )
                db.session.add(thread)
                db.session.flush()
            if thread is not None and thread.status != "ACTIVE":
                return _error("请先恢复这个对话，再上传文件。", 409, code="THREAD_ARCHIVED")
            dojo = (
                dojo_for_user(user, raw_dojo_id, teacher=True)
                if raw_dojo_id
                else None
            )
            if dojo is None and thread is not None and thread.dojo_id is not None:
                dojo = dojo_for_user(user, thread.dojo_id, teacher=True)
            if not conversation_upload and dojo is None:
                raise ValueError("课程中心上传必须指定目标课程。")
            if thread and dojo and thread.dojo_id not in {None, dojo.dojo_id}:
                raise ScopeError("Thread and material course scopes differ")
            if thread and dojo and thread.dojo_id is None:
                thread.dojo_id = dojo.dojo_id
            raw = upload.stream.read(MAX_UPLOAD_BYTES + 1)
            if len(raw) > MAX_UPLOAD_BYTES:
                return _error("文件超过 50 MB，请压缩或拆分后再上传。", 413)
            suffix = pathlib.Path(upload.filename).suffix.lower()
            leaf_name = _material_leaf_name(upload.filename)
            if suffix not in ALLOWED_MATERIAL_SUFFIXES and leaf_name not in ALLOWED_MATERIAL_FILENAMES:
                return _error("不支持这种文件格式。", 415)
            is_plain_text = _is_plain_text_source_material(suffix, upload.filename)
            can_extract_locally = locally_extractable(upload.filename) or is_plain_text
            if course_policy.configured() and not can_extract_locally:
                return _error(
                    "当前开发站暂不支持该文件格式的本地索引。",
                    503,
                    code="TASK_UNAVAILABLE",
                )
            if not raw or not _valid_material_signature(suffix, raw, filename=upload.filename):
                return _error("文件内容与扩展名不一致，请检查文件后重试。", 415)
            security_scan = _scan_material_security(suffix, raw, filename=upload.filename)
            mime_type = (
                "text/plain"
                if is_plain_text
                else (
                    mimetypes.guess_type(upload.filename)[0]
                    or upload.mimetype
                    or "application/octet-stream"
                )
            )
            if not any(
                mime_type.startswith(prefix) for prefix in ALLOWED_MIME_PREFIXES
            ):
                return _error("不支持这种课程资料类型。", 415)
            digest = hashlib.sha256(raw).hexdigest()
            _lock_material_digest(user.id, digest)
            existing = TeachingMaterials.query.filter(
                TeachingMaterials.owner_id == user.id,
                TeachingMaterials.dojo_id
                == (dojo.dojo_id if dojo is not None else None),
                TeachingMaterials.sha256 == digest,
            ).first()
            if existing:
                restored = existing.status == "ARCHIVED"
                revision = (
                    TeachingMaterialRevisions.query.filter_by(
                        material_id=existing.id
                    )
                    .order_by(TeachingMaterialRevisions.revision.desc())
                    .first()
                )
                if restored:
                    existing.status = (
                        "READY" if revision and revision.status == "READY" else "UPLOADED"
                    )
                    existing.title = str(request.form.get("title") or upload.filename)[
                        :240
                    ]
                job = _material_jobs(user.id, [existing.id]).get(existing.id)
                if job is not None and job.status in {"FAILED", "CANCELED"}:
                    job, _ = retry_job(
                        job,
                        user.id,
                        f"upload-{uuid.uuid4().hex}",
                    )
                elif job is None and revision is not None and revision.status != "READY":
                    revision.status = "PENDING"
                    existing.status = "UPLOADED"
                    job, _ = enqueue_job(
                        owner_id=user.id,
                        kind="material.analyze",
                        idempotency_key=(
                            f"material-analyze:{user.id}:{existing.id}:"
                            f"{revision.id}:{uuid.uuid4().hex}"
                        ),
                        payload={
                            "materialId": existing.id,
                            "revisionId": revision.id,
                            "filename": existing.filename if locally_extractable(existing.filename) else f"{existing.filename}.txt",
                            "mimeType": "text/plain" if can_extract_locally else existing.mime_type,
                            "sourceMimeType": existing.mime_type,
                            "localExtraction": can_extract_locally,
                            "size": existing.size,
                            "storageKey": existing.storage_key,
                        },
                        dojo_id=existing.dojo_id,
                        module_index=(
                            thread.module_index
                            if thread is not None and existing.dojo_id is not None
                            else None
                        ),
                        thread_id=thread.id if thread and not stage_only else None,
                        priority=20,
                    )
                if conversation_upload and not stage_only:
                    _record_conversation_upload(
                        thread,
                        user,
                        existing,
                        job,
                        ask_intent=ask_intent,
                    )
                else:
                    db.session.commit()
                return _ok(
                    {
                        "materialId": existing.id,
                        "deduplicated": True,
                        "restored": restored,
                        "job": job_view(job) if job is not None else None,
                        "thread": (
                            _thread_view(thread, include_messages=True)
                            if conversation_upload
                            else None
                        ),
                        "questionAsked": bool(ask_intent and not stage_only),
                    }
                )

            filename = _safe_material_filename(upload.filename)
            storage_root = pathlib.Path(config.AGENT_RUNTIME_STORAGE_ROOT)
            storage_user_dir = storage_root / str(user.id)
            scope_key = str(dojo.dojo_id) if dojo is not None else "unassigned"
            storage_dir = storage_user_dir / scope_key
            storage_root.mkdir(mode=0o700, parents=True, exist_ok=True)
            os.chmod(storage_root, 0o700)
            storage_user_dir.mkdir(mode=0o700, exist_ok=True)
            os.chmod(storage_user_dir, 0o700)
            storage_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
            os.chmod(storage_dir, 0o700)
            storage_key = f"{user.id}/{scope_key}/{secrets.token_hex(16)}-{filename}"
            destination = pathlib.Path(config.AGENT_RUNTIME_STORAGE_ROOT) / storage_key
            temporary = destination.with_suffix(destination.suffix + ".upload")
            with temporary.open("xb") as handle:
                handle.write(raw)
                handle.flush()
                os.fsync(handle.fileno())
            os.chmod(temporary, 0o600)
            temporary.replace(destination)

            material = TeachingMaterials(
                owner_id=user.id,
                dojo_id=dojo.dojo_id if dojo is not None else None,
                title=str(request.form.get("title") or upload.filename)[:240],
                filename=filename,
                mime_type=mime_type,
                size=len(raw),
                sha256=digest,
                storage_key=storage_key,
                status="UPLOADED",
                metadata_json={
                    "originalFilename": upload.filename,
                    "securityScan": security_scan,
                    "placements": [],
                },
            )
            db.session.add(material)
            db.session.flush()
            revision = TeachingMaterialRevisions(
                material_id=material.id,
                revision=1,
                storage_key=storage_key,
                sha256=digest,
                status="PENDING",
                metadata_json={},
            )
            db.session.add(revision)
            db.session.commit()
            job, _ = enqueue_job(
                owner_id=user.id,
                kind="material.analyze",
                idempotency_key=(
                    f"material-analyze:{user.id}:{material.id}:{revision.id}"
                ),
                payload={
                    "materialId": material.id,
                    "revisionId": revision.id,
                    "filename": filename if locally_extractable(filename) else f"{filename}.txt",
                    "mimeType": "text/plain" if can_extract_locally else mime_type,
                    "sourceMimeType": mime_type,
                    "localExtraction": can_extract_locally,
                    "size": len(raw),
                    "storageKey": storage_key,
                },
                dojo_id=dojo.dojo_id if dojo is not None else None,
                module_index=(
                    thread.module_index
                    if thread is not None and dojo is not None
                    else None
                ),
                thread_id=thread.id if thread and not stage_only else None,
                priority=20,
            )
            if conversation_upload and not stage_only:
                _record_conversation_upload(
                    thread,
                    user,
                    material,
                    job,
                    ask_intent=ask_intent,
                )
            else:
                db.session.commit()
            return _ok(
                {
                    "materialId": material.id,
                    "job": job_view(job),
                    "thread": (
                        _thread_view(thread, include_messages=True)
                        if conversation_upload
                        else None
                    ),
                    "questionAsked": bool(ask_intent and not stage_only),
                },
                202,
            )
        except (ScopeError, OSError, ValueError) as exc:
            db.session.rollback()
            return _error(exc, 403 if isinstance(exc, ScopeError) else 400)


def _material_for_teacher(material_id, user, *, lock=False):
    query = TeachingMaterials.query.filter_by(id=material_id)
    if lock:
        query = query.with_for_update()
    material = query.first()
    if material is None:
        raise ScopeError("Material not found")
    if material.owner_id != user.id:
        raise ScopeError("Material not found")
    if material.dojo_id is not None:
        dojo_for_user(user, material.dojo_id, teacher=True)
    return material


def _material_source_path(material):
    root = pathlib.Path(config.AGENT_RUNTIME_STORAGE_ROOT).resolve()
    source = (root / material.storage_key).resolve()
    if root not in source.parents or not source.is_file():
        raise ValueError("Material source file is unavailable")
    return source


def _material_for_viewer(material_id, user):
    material = TeachingMaterials.query.filter_by(id=material_id).first()
    if material is None or material.status == "ARCHIVED":
        raise ScopeError("Material not found")
    if material.owner_id == user.id:
        return material
    if material.dojo_id is None:
        raise ScopeError("Material not found")
    course_admin = getattr(user, "type", None) == "admin" or bool(
        DojoAdmins.query.filter_by(
            dojo_id=material.dojo_id,
            user_id=user.id,
        ).first()
    )
    dojo_for_user(user, material.dojo_id, teacher=course_admin)
    resources = DojoResources.query.filter_by(dojo_id=material.dojo_id).all()
    matching_resources = [
        resource
        for resource in resources
        if str((resource.data or {}).get("materialId") or "") == material.id
    ]
    if not matching_resources:
        raise ScopeError("Material not found")
    if not course_admin and not any(
        bool(resource.visible)
        and resource.module is not None
        and resource.module.visible()
        for resource in matching_resources
    ):
        raise ScopeError("Material not found")
    return material


@teaching_namespace.route("/materials/<string:material_id>/download")
class MaterialDownload(Resource):
    @authed_only
    def get(self, material_id):
        try:
            material = _material_for_viewer(material_id, _current_user())
            response = send_file(
                _material_source_path(material),
                mimetype=material.mime_type,
                as_attachment=True,
                download_name=_material_original_filename(material),
                conditional=True,
                max_age=0,
            )
            response.headers["Cache-Control"] = "private, no-store"
            response.headers["X-Content-Type-Options"] = "nosniff"
            return response
        except (ScopeError, ValueError):
            return _error("Material not found", 404, code="NOT_FOUND")


@teaching_namespace.route("/materials/<string:material_id>/preview")
class MaterialPreview(Resource):
    @authed_only
    def get(self, material_id):
        try:
            material = _material_for_viewer(material_id, _current_user())
            preview_mode = _material_preview_mode(material)
            if preview_mode == "extracted":
                return _error(
                    "该格式使用已提取内容预览。",
                    415,
                    code="PREVIEW_UNSUPPORTED",
                )
            response = send_file(
                _material_source_path(material),
                mimetype=(
                    "text/plain"
                    if preview_mode == "text"
                    else material.mime_type
                ),
                as_attachment=False,
                download_name=_material_original_filename(material),
                conditional=True,
                max_age=0,
            )
            response.headers["Cache-Control"] = "private, no-store"
            response.headers["X-Frame-Options"] = "SAMEORIGIN"
            response.headers["X-Content-Type-Options"] = "nosniff"
            return response
        except (ScopeError, ValueError):
            return _error("Material not found", 404, code="NOT_FOUND")


@teaching_namespace.route("/materials/<string:material_id>")
class MaterialDetail(Resource):
    @authed_only
    def get(self, material_id):
        user = _current_user()
        try:
            _require_teacher(user)
            material = _material_for_teacher(material_id, user)
            revision = (
                TeachingMaterialRevisions.query.filter_by(material_id=material.id)
                .order_by(TeachingMaterialRevisions.revision.desc())
                .first()
            )
            chunks = (
                TeachingMaterialChunks.query.filter_by(revision_id=revision.id)
                .order_by(TeachingMaterialChunks.ordinal)
                .limit(500)
                .all()
                if revision
                else []
            )
            return _ok(
                {
                    "material": {
                        "id": material.id,
                        "dojoId": material.dojo_id,
                        "title": material.title,
                        "filename": _material_original_filename(material),
                        "mimeType": material.mime_type,
                        "size": material.size,
                        "sha256": material.sha256,
                        "status": material.status,
                        "downloadUrl": (
                            f"/pwncollege_api/v1/teaching/materials/{material.id}/download"
                        ),
                        "previewUrl": (
                            f"/pwncollege_api/v1/teaching/materials/{material.id}/preview"
                        ),
                        "previewMode": _material_preview_mode(material),
                        "metadata": material.metadata_json,
                        "analysis": (
                            (revision.metadata_json or {}).get("analysis") or {}
                            if revision
                            else {}
                        ),
                        "created": _timestamp(material.created),
                        "updated": _timestamp(material.updated),
                        "revision": (
                            {
                                "id": revision.id,
                                "revision": revision.revision,
                                "status": revision.status,
                                "sha256": revision.sha256,
                                "analysis": (revision.metadata_json or {}).get(
                                    "analysis"
                                )
                                or {},
                                "created": _timestamp(revision.created),
                            }
                            if revision
                            else None
                        ),
                        "sources": [
                            {
                                "ordinal": chunk.ordinal,
                                "type": chunk.source_type,
                                "locator": chunk.source_locator,
                                "excerpt": chunk.content[:800],
                                "metadata": chunk.metadata_json,
                            }
                            for chunk in chunks
                        ],
                        "impact": _material_lineage_impact(material),
                    }
                }
            )
        except ScopeError as exc:
            return _error(exc, 404, code="NOT_FOUND")

    @authed_only
    def patch(self, material_id):
        user = _current_user()
        try:
            _require_teacher(user)
            material = _material_for_teacher(material_id, user, lock=True)
            title = str(_body().get("title") or "").strip()
            if not 1 <= len(title) <= 240:
                raise ValueError("课件名称需包含 1-240 个字符。")
            material.title = title
            _management_audit(
                user,
                "material.manage.rename",
                "teaching_material",
                material.id,
                {"dojoId": material.dojo_id, "filename": material.filename},
            )
            db.session.commit()
            return _ok(
                {
                    "material": {
                        "id": material.id,
                        "title": material.title,
                        "filename": _material_original_filename(material),
                        "status": material.status,
                    }
                }
            )
        except ScopeError as exc:
            db.session.rollback()
            return _error(exc, 404, code="NOT_FOUND")
        except ValueError as exc:
            db.session.rollback()
            return _error(exc, 400, code="INVALID_REQUEST")

    @authed_only
    def delete(self, material_id):
        user = _current_user()
        try:
            _require_teacher(user)
            material = _material_for_teacher(material_id, user, lock=True)
            if _active_resource_job(
                user,
                resource_key="materialId",
                resource_id=material.id,
            ):
                raise ValueError("课件仍在分析，请等待任务结束后再删除。")
            impact = _material_lineage_impact(material)
            material.status = "ARCHIVED"
            _management_audit(
                user,
                "material.manage.delete",
                "teaching_material",
                material.id,
                {
                    "dojoId": material.dojo_id,
                    "title": material.title,
                    "filename": material.filename,
                },
            )
            db.session.commit()
            return _ok(
                {
                    "deleted": False,
                    "archived": True,
                    "materialId": material.id,
                    "impact": impact,
                    "message": (
                        "资料已归档；已发布内容和历史版本仍保留来源记录。"
                        if impact["publishedCount"]
                        else "资料已从当前资料库归档，关联内容的来源记录仍保留。"
                    ),
                }
            )
        except ScopeError as exc:
            db.session.rollback()
            return _error(exc, 404, code="NOT_FOUND")
        except ValueError as exc:
            db.session.rollback()
            return _error(exc, 409, code="INVALID_REQUEST")


@teaching_namespace.route("/materials/<string:material_id>/analyze")
class MaterialAnalysis(Resource):
    """Create a durable new analysis revision for an existing material."""

    @authed_only
    def post(self, material_id):
        return analyze_teacher_material(_current_user(), material_id, _body(), request.headers.get("Idempotency-Key"))


def analyze_teacher_material(user, material_id, body, request_key=None):
    try:
        _require_teacher(user)
        material = _material_for_teacher(material_id, user, lock=True)
        thread_id = str(body.get("threadId") or "").strip() or None
        thread = _thread_for_owner(thread_id, user) if thread_id else None
        if thread and thread.dojo_id not in {None, material.dojo_id}:
            raise ScopeError("Thread and material course scopes differ")
        operation_key = _supplied_idempotency(user.id, "material-analyze", request_key) if request_key else None
        if operation_key:
            existing = TeachingJobs.query.filter_by(owner_id=user.id, idempotency_key=operation_key).first()
            if existing is not None:
                if (existing.payload or {}).get("materialId") != material.id:
                    return _error("这次操作的编号已用于另一份材料。", 409)
                return _ok({"materialId": material.id, "job": job_view(existing), "deduplicated": True}, 202)

        latest = (
            TeachingMaterialRevisions.query.filter_by(material_id=material.id)
            .order_by(TeachingMaterialRevisions.revision.desc())
            .first()
        )
        if latest is not None and latest.status == "PENDING":
            active_jobs = (
                TeachingJobs.query.filter(
                    TeachingJobs.owner_id == user.id,
                    TeachingJobs.kind == "material.analyze",
                    TeachingJobs.status.in_(
                        ["QUEUED", "RUNNING", "CANCEL_REQUESTED"]
                    ),
                )
                .order_by(TeachingJobs.created.desc())
                .limit(100)
                .all()
            )
            active = next(
                (
                    job
                    for job in active_jobs
                    if (job.payload or {}).get("revisionId") == latest.id
                    and (job.payload or {}).get("materialId") == material.id
                ),
                None,
            )
            if active is not None:
                db.session.rollback()
                return _ok(
                    {
                        "materialId": material.id,
                        "job": job_view(active),
                        "deduplicated": True,
                    },
                    202,
                )

        source = _material_source_path(material)
        with source.open("rb") as handle:
            if os.fstat(handle.fileno()).st_size != material.size:
                db.session.rollback()
                return _error(
                    "Material source size no longer matches the uploaded revision",
                    409,
                    code="MATERIAL_INTEGRITY_ERROR",
                )
            digest = hashlib.file_digest(handle, "sha256").hexdigest()
        if digest != material.sha256:
            db.session.rollback()
            return _error(
                "Material source hash no longer matches the uploaded revision",
                409,
                code="MATERIAL_INTEGRITY_ERROR",
            )

        revision_number = (latest.revision if latest is not None else 0) + 1
        revision = TeachingMaterialRevisions(
            material_id=material.id,
            revision=revision_number,
            storage_key=material.storage_key,
            sha256=material.sha256,
            status="PENDING",
            metadata_json={
                "reprocessed": True,
                "reason": str(body.get("reason") or "")[:2000],
                "parentRevisionId": latest.id if latest is not None else None,
            },
        )
        material.status = "UPLOADED"
        db.session.add(revision)
        db.session.flush()
        job, _ = enqueue_job(
            owner_id=user.id,
            kind="material.analyze",
            idempotency_key=operation_key or f"material-analyze:{user.id}:{material.id}:{revision.id}",
            payload={
                "materialId": material.id,
                "revisionId": revision.id,
                "filename": material.filename,
                "mimeType": "text/plain" if locally_extractable(material.filename) else material.mime_type,
                "sourceMimeType": material.mime_type,
                "localExtraction": locally_extractable(material.filename),
                "size": material.size,
                "storageKey": material.storage_key,
            },
            dojo_id=material.dojo_id,
            module_index=thread.module_index if thread else None,
            thread_id=thread.id if thread else None,
            priority=20,
        )
        return _ok(
            {
                "materialId": material.id,
                "materialRevisionId": revision.id,
                "revision": revision.revision,
                "job": job_view(job),
            },
            202,
        )
    except ScopeError as exc:
        db.session.rollback()
        return _error(exc, 404, code="NOT_FOUND")
    except (OSError, ValueError) as exc:
        db.session.rollback()
        return _error(exc, 409, code="MATERIAL_UNAVAILABLE")


def _material_chapter_title_key(value):
    return re.sub(r"\s+", " ", str(value or "").strip()).casefold()


def _validate_material_chapter_candidate(candidate, *, seen_titles):
    """Return a durable chapter payload or reject an unusable analysis row."""

    title = str(candidate.get("title") or "").strip()
    title_key = _material_chapter_title_key(title)
    compact_title = re.sub(r"\s+", "", title)
    if len(compact_title) < 2 or len(title) > 128:
        raise ValueError("Chapter title must contain 2-128 meaningful characters")
    if re.fullmatch(
        r"(?:第?\d+(?:章|节|部分)?|(?:章节|章|节|部分)\s*\d+|(?:chapter|section)\s*\d+)",
        title,
        flags=re.IGNORECASE,
    ):
        raise ValueError("Chapter title must describe a topic, not only an ordinal")
    if title_key in seen_titles:
        raise ValueError("Selected material chapter titles must be distinct")

    description = str(
        candidate.get("description") or candidate.get("summary") or ""
    ).strip()
    objectives = candidate.get("objectives") or []
    has_objective = isinstance(objectives, list) and any(
        len(re.sub(r"\s+", "", str(objective or ""))) >= 4 for objective in objectives
    )
    if not has_objective and len(re.sub(r"\s+", "", description)) < 12:
        raise ValueError(
            "Each material chapter needs a learning objective or teaching description"
        )
    seen_titles.add(title_key)
    return {
        "title": title,
        "description": description[:8000],
        "objectives": list(objectives)[:20] if isinstance(objectives, list) else [],
        "sourceLocators": list(candidate.get("sourceLocators") or [])[:100],
    }


@teaching_namespace.route("/materials/<string:material_id>/apply-chapters")
class MaterialChapterApplication(Resource):
    @authed_only
    def post(self, material_id):
        user = _current_user()
        try:
            _require_teacher(user)
            material = _material_for_teacher(material_id, user)
            revision = (
                TeachingMaterialRevisions.query.filter_by(material_id=material.id)
                .order_by(TeachingMaterialRevisions.revision.desc())
                .first()
            )
            analysis = (
                (revision.metadata_json or {}).get("analysis") if revision else None
            )
            candidates = (analysis or {}).get("chapterCandidates")
            if (
                revision is None
                or revision.status != "READY"
                or not isinstance(candidates, list)
            ):
                return _error(
                    "Material analysis is not ready", 409, code="ANALYSIS_REQUIRED"
                )
            indexes = _body().get("chapterIndexes")
            if not isinstance(indexes, list) or not indexes:
                return _error("Select at least one chapter candidate")
            selected = []
            seen_indexes = set()
            seen_titles = set()
            for raw_index in indexes[:50]:
                index = int(raw_index)
                if (
                    index < 0
                    or index >= len(candidates)
                    or not isinstance(candidates[index], dict)
                ):
                    raise ValueError("Invalid chapter candidate selection")
                if index in seen_indexes:
                    raise ValueError("Each material chapter can only be selected once")
                seen_indexes.add(index)
                candidate = candidates[index]
                selected.append(
                    {
                        "sourceIndex": index,
                        **_validate_material_chapter_candidate(
                            candidate,
                            seen_titles=seen_titles,
                        ),
                    }
                )
            digest = content_hash(selected)
            # TeachingAgentActions.idempotency_key is limited to 128 bytes.
            # Material and revision IDs are already long, so hash the scoped
            # identity rather than concatenating all three values verbatim.
            identity = f"{material.id}:{revision.id}:{digest}".encode("utf-8")
            key = f"material-chapters:{hashlib.sha256(identity).hexdigest()}"
            action = TeachingAgentActions.query.filter_by(idempotency_key=key).first()
            if action is None:
                thread = _thread_for_dojo_action(
                    user,
                    material.dojo_id,
                    title=f"章节确认：{material.title}",
                )
                action = TeachingAgentActions(
                    thread_id=thread.id,
                    actor_id=user.id,
                    action_type="apply-material-chapters",
                    risk_level="R3",
                    target_type="material",
                    target_id=material.id,
                    status="AWAITING_APPROVAL",
                    idempotency_key=key,
                    request_json={
                        "dojoId": material.dojo_id,
                        "materialRevisionId": revision.id,
                        "chaptersHash": digest,
                        "chapters": selected,
                    },
                    result={},
                )
                db.session.add(action)
                db.session.commit()
            return _ok({"action": _action_view(action)}, 202)
        except (ScopeError, ValueError, TypeError) as exc:
            db.session.rollback()
            return _error(exc, 403 if isinstance(exc, ScopeError) else 400)


class ArchiveInspectionError(ValueError):
    def __init__(self, message, *, code="INVALID_ARCHIVE", status=400):
        super().__init__(message)
        self.code = code
        self.status = status


def _validate_archive_member_path(sandbox_root, raw_member_name):
    name = str(raw_member_name or "").strip()
    if not name or "\x00" in name:
        raise ArchiveInspectionError("压缩包内存在空白或非法文件名。", code="ARCHIVE_PATH_INVALID")
    if "\\" in name or ":" in name or name.startswith("/"):
        raise ArchiveInspectionError("压缩包包含不安全的绝对路径或跨目录跳转。", code="ARCHIVE_ZIP_SLIP")
    posix_path = pathlib.PurePosixPath(name)
    if posix_path.is_absolute() or ".." in posix_path.parts or not posix_path.parts:
        raise ArchiveInspectionError("压缩包包含路径穿越（Zip Slip），已安全拦截。", code="ARCHIVE_ZIP_SLIP")
    clean_parts = [part for part in posix_path.parts if part not in {"", "."}]
    if not clean_parts:
        return None
    for idx in range(1, len(clean_parts) + 1):
        prefix = sandbox_root.joinpath(*clean_parts[:idx])
        if prefix.exists() and prefix.is_symlink():
            raise ArchiveInspectionError("压缩包不能包含符号链接路径。", code="ARCHIVE_SYMLINK_FORBIDDEN")
    resolved = sandbox_root.joinpath(*clean_parts).resolve()
    if resolved == sandbox_root or sandbox_root not in resolved.parents:
        raise ArchiveInspectionError("压缩包解压路径越出隔离沙箱边界。", code="ARCHIVE_ZIP_SLIP")
    return resolved, "/".join(clean_parts)


def _stream_extract_bounded(source_stream, target_path, *, compressed_size, total_tracker):
    written = 0
    target_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with target_path.open("xb") as out_handle:
        while True:
            chunk = source_stream.read(65536)
            if not chunk:
                break
            written += len(chunk)
            total_tracker["bytes"] += len(chunk)
            if written > MAX_ARCHIVE_SINGLE_FILE_BYTES:
                raise ArchiveInspectionError(
                    "压缩包内单文件超过 2 MiB 安全检视上限。",
                    code="ARCHIVE_FILE_TOO_LARGE",
                    status=413,
                )
            if total_tracker["bytes"] > MAX_ARCHIVE_UNCOMPRESSED_BYTES:
                raise ArchiveInspectionError(
                    "压缩包总解压体积超过 16 MiB 安全上限。",
                    code="ARCHIVE_BOMB_DETECTED",
                    status=413,
                )
            if compressed_size > 0 and total_tracker["bytes"] > max(
                65536, compressed_size * MAX_ARCHIVE_COMPRESSION_RATIO
            ):
                raise ArchiveInspectionError(
                    "压缩包解压膨胀比异常，疑似压缩炸弹已拦截。",
                    code="ARCHIVE_BOMB_DETECTED",
                    status=413,
                )
            out_handle.write(chunk)
    os.chmod(target_path, 0o600)
    return written


def _should_skip_archive_noise(rel_path):
    parts = pathlib.PurePosixPath(rel_path).parts
    if any(part in {"__MACOSX", ".git", "__pycache__", "node_modules"} for part in parts):
        return True
    leaf = parts[-1]
    return leaf in {".DS_Store", "Thumbs.db"} or leaf.endswith((".pyc", ".pyo"))


def inspect_archive_bytes(filename, raw_bytes):
    lower_name = str(filename or "").strip().lower()
    is_zip = lower_name.endswith(".zip")
    is_targz = lower_name.endswith((".tar.gz", ".tgz"))
    if not (is_zip or is_targz):
        raise ArchiveInspectionError("仅支持检视 .zip 或 .tar.gz / .tgz 题目源码包。", code="UNSUPPORTED_ARCHIVE", status=415)
    if not raw_bytes:
        raise ArchiveInspectionError("上传的压缩包为空。", code="EMPTY_ARCHIVE")
    if len(raw_bytes) > MAX_ARCHIVE_COMPRESSED_BYTES:
        raise ArchiveInspectionError("压缩包超过 25 MiB 检视上限。", code="ARCHIVE_TOO_LARGE", status=413)

    archive_sha256 = hashlib.sha256(raw_bytes).hexdigest()
    extracted_records = []
    total_tracker = {"bytes": 0}

    with tempfile.TemporaryDirectory(prefix="aisecedu-archive-inspect-") as temp_dir:
        sandbox_root = pathlib.Path(temp_dir).resolve()
        if is_zip:
            try:
                zf = zipfile.ZipFile(io.BytesIO(raw_bytes))
            except zipfile.BadZipFile as exc:
                raise ArchiveInspectionError("ZIP 压缩包损坏或格式无效。", code="BAD_ARCHIVE") from exc
            with zf:
                infos = zf.infolist()
                if len(infos) > MAX_ARCHIVE_ENTRIES:
                    raise ArchiveInspectionError("压缩包条目数量超过 256 个安全上限。", code="ARCHIVE_TOO_MANY_FILES", status=413)
                for info in infos:
                    unix_mode = (info.external_attr >> 16) & 0xFFFF
                    if unix_mode and (
                        stat.S_ISLNK(unix_mode)
                        or stat.S_ISFIFO(unix_mode)
                        or stat.S_ISBLK(unix_mode)
                        or stat.S_ISCHR(unix_mode)
                        or stat.S_ISSOCK(unix_mode)
                    ):
                        raise ArchiveInspectionError(
                            "压缩包包含符号链接或特殊设备文件，已拒绝拆解。",
                            code="ARCHIVE_SYMLINK_FORBIDDEN",
                        )
                    validated = _validate_archive_member_path(sandbox_root, info.filename)
                    if validated is None or info.is_dir() or info.filename.endswith("/"):
                        continue
                    target_path, rel_path = validated
                    if _should_skip_archive_noise(rel_path):
                        continue
                    if info.file_size > MAX_ARCHIVE_SINGLE_FILE_BYTES:
                        raise ArchiveInspectionError(
                            "压缩包内单文件超过 2 MiB 安全检视上限。",
                            code="ARCHIVE_FILE_TOO_LARGE",
                            status=413,
                        )
                    if target_path.exists():
                        raise ArchiveInspectionError("压缩包内存在重复冲突路径。", code="ARCHIVE_DUPLICATE_PATH")
                    with zf.open(info, "r") as member_stream:
                        size_written = _stream_extract_bounded(
                            member_stream,
                            target_path,
                            compressed_size=len(raw_bytes),
                            total_tracker=total_tracker,
                        )
                    is_exec = bool(unix_mode & 0o111)
                    extracted_records.append((rel_path, target_path, size_written, is_exec))
        else:
            try:
                tf = tarfile.open(fileobj=io.BytesIO(raw_bytes), mode="r:gz")
            except (tarfile.TarError, OSError, EOFError) as exc:
                raise ArchiveInspectionError("TAR.GZ 压缩包损坏或格式无效。", code="BAD_ARCHIVE") from exc
            with tf:
                members = tf.getmembers()
                if len(members) > MAX_ARCHIVE_ENTRIES:
                    raise ArchiveInspectionError("压缩包条目数量超过 256 个安全上限。", code="ARCHIVE_TOO_MANY_FILES", status=413)
                for member in members:
                    if member.issym() or member.islnk():
                        raise ArchiveInspectionError(
                            "压缩包包含符号链接或硬链接，已拒绝拆解。",
                            code="ARCHIVE_SYMLINK_FORBIDDEN",
                        )
                    if not (member.isfile() or member.isdir()):
                        raise ArchiveInspectionError(
                            "压缩包包含不允许的特殊文件类型。",
                            code="ARCHIVE_SPECIAL_FILE_FORBIDDEN",
                        )
                    validated = _validate_archive_member_path(sandbox_root, member.name)
                    if validated is None or member.isdir():
                        continue
                    target_path, rel_path = validated
                    if _should_skip_archive_noise(rel_path):
                        continue
                    if member.size > MAX_ARCHIVE_SINGLE_FILE_BYTES:
                        raise ArchiveInspectionError(
                            "压缩包内单文件超过 2 MiB 安全检视上限。",
                            code="ARCHIVE_FILE_TOO_LARGE",
                            status=413,
                        )
                    if target_path.exists():
                        raise ArchiveInspectionError("压缩包内存在重复冲突路径。", code="ARCHIVE_DUPLICATE_PATH")
                    member_stream = tf.extractfile(member)
                    if member_stream is None:
                        continue
                    with member_stream:
                        size_written = _stream_extract_bounded(
                            member_stream,
                            target_path,
                            compressed_size=len(raw_bytes),
                            total_tracker=total_tracker,
                        )
                    is_exec = bool(member.mode & 0o111)
                    extracted_records.append((rel_path, target_path, size_written, is_exec))

        for walked in sandbox_root.rglob("*"):
            if walked.is_symlink():
                raise ArchiveInspectionError("压缩包包含符号链接，已拒绝拆解。", code="ARCHIVE_SYMLINK_FORBIDDEN")
            if walked.is_file() and walked.stat().st_nlink > 1:
                raise ArchiveInspectionError("压缩包包含硬链接，已拒绝拆解。", code="ARCHIVE_SYMLINK_FORBIDDEN")

        top_roots = {pathlib.PurePosixPath(rel).parts[0] for rel, *_ in extracted_records if len(pathlib.PurePosixPath(rel).parts) > 1}
        has_root_files = any(len(pathlib.PurePosixPath(rel).parts) == 1 for rel, *_ in extracted_records)
        strip_prefix = next(iter(top_roots)) + "/" if len(top_roots) == 1 and not has_root_files else ""

        tree = []
        starter_files = []
        languages = set()
        has_dockerfile = False
        has_makefile = False
        has_cmake = False
        static_flag_files = []
        entrypoints = []

        lang_map = {
            ".c": "c",
            ".h": "c",
            ".cpp": "cpp",
            ".hpp": "cpp",
            ".py": "python",
            ".rs": "rust",
            ".go": "go",
            ".js": "javascript",
            ".ts": "typescript",
            ".sh": "shell",
            ".sql": "sql",
        }

        for raw_rel, disk_path, file_bytes, is_exec in sorted(extracted_records, key=lambda item: item[0]):
            norm_rel = raw_rel[len(strip_prefix):] if strip_prefix and raw_rel.startswith(strip_prefix) else raw_rel
            leaf = pathlib.PurePosixPath(norm_rel).name
            leaf_lower = leaf.lower()
            ext = pathlib.PurePosixPath(norm_rel).suffix.lower()
            if leaf_lower == "dockerfile" or leaf_lower.startswith("dockerfile."):
                has_dockerfile = True
            if leaf_lower in {"makefile", "gnumakefile"}:
                has_makefile = True
            if leaf_lower == "cmakelists.txt":
                has_cmake = True
            if ext in lang_map:
                languages.add(lang_map[ext])
            if leaf_lower in {"flag", "flag.txt", ".flag"}:
                static_flag_files.append(norm_rel)
            if leaf_lower in {".init", "init", "check", "app.py", "server.py", "main.py", "main.c", "vuln.c"}:
                entrypoints.append(norm_rel)

            content_bytes = disk_path.read_bytes()
            is_text = b"\x00" not in content_bytes[:8192]
            decoded_text = None
            if is_text and file_bytes <= MAX_ARCHIVE_STARTER_FILE_BYTES:
                try:
                    decoded_text = codecs.decode(content_bytes, "utf-8", "strict")
                except UnicodeDecodeError:
                    is_text = False

            tree.append(
                {
                    "path": norm_rel,
                    "size": file_bytes,
                    "kind": "text" if is_text else "binary",
                    "executable": is_exec,
                    "isStaticFlag": norm_rel in static_flag_files,
                }
            )
            if decoded_text is not None and norm_rel not in static_flag_files:
                starter_files.append(
                    {
                        "path": norm_rel,
                        "content": decoded_text,
                        "executable": is_exec,
                    }
                )

    stem = re.sub(r"\.(?:tar\.gz|tgz|zip)$", "", pathlib.PurePosixPath(str(filename)).name, flags=re.IGNORECASE)
    slug = re.sub(r"[^a-z0-9]+", "-", stem.lower()).strip("-")[:40] or "imported-lab"
    question_type = "coding" if (has_makefile and not has_dockerfile and languages & {"c", "cpp", "python", "rust", "go"}) else "practice"
    package = {
        "apiVersion": "xuanjia.package/v1",
        "kind": "ChallengePackage",
        "exerciseMode": "CONTAINER",
        "metadata": {
            "slug": slug,
            "name": slug,
            "title": stem[:120] or "导入实验题包",
            "sourceArchive": pathlib.PurePosixPath(str(filename)).name,
            "archiveSha256": archive_sha256,
            "tags": sorted(languages),
        },
        "spec": {
            "id": slug,
            "name": stem[:120] or "导入实验题包",
            "title": stem[:120] or "导入实验题包",
            "description": f"由源码压缩包 {pathlib.PurePosixPath(str(filename)).name} 安全拆解生成的标准实训题包。",
            "category": "CODING" if question_type == "coding" else "SECURITY",
            "exerciseMode": "CONTAINER",
            "questionType": question_type,
            "runtimeEnvironment": "linux",
            "runtime": {
                "mode": "CONTAINER",
                "environment": "linux",
            },
            "starterFiles": starter_files,
        },
    }
    return {
        "archive": {
            "filename": pathlib.PurePosixPath(str(filename)).name,
            "sha256": archive_sha256,
            "compressedBytes": len(raw_bytes),
            "uncompressedBytes": total_tracker["bytes"],
            "fileCount": len(tree),
        },
        "tree": tree,
        "detectedComponents": {
            "hasDockerfile": has_dockerfile,
            "hasMakefile": has_makefile,
            "hasCmake": has_cmake,
            "languages": sorted(languages),
            "entrypoints": entrypoints,
            "staticFlagFiles": static_flag_files,
            "recommendedQuestionType": question_type,
        },
        "starterFiles": starter_files,
        "package": package,
        "suggestedActions": [
            {
                "id": "standardize-container-lab",
                "label": "标准化为玄甲动态 /flag 靶机包并沙箱验题",
                "skill": "/靶机题",
                "exerciseMode": "CONTAINER",
            },
            {
                "id": "convert-coding-assignment",
                "label": "改造为符合 authoring_standards 的 make check 编程题",
                "skill": "/编程题",
                "exerciseMode": "CONTAINER",
            },
            {
                "id": "audit-unintended-solutions",
                "label": "审计此题源码是否存在非预期解漏洞",
                "skill": "/验题",
                "exerciseMode": "CONTAINER",
            },
        ],
    }


@teaching_namespace.route("/materials/archive-inspect")
class MaterialArchiveInspect(Resource):
    @authed_only
    def post(self):
        user = _current_user()
        try:
            _require_teacher(user)
            raw_dojo_id = str(request.form.get("dojoId") or "").strip()
            if raw_dojo_id:
                dojo_for_user(user, raw_dojo_id, teacher=True)
            upload = request.files.get("file")
            if upload is None or not upload.filename:
                return _error("请选择要检视的 .zip 或 .tar.gz 源码压缩包。", 400)
            raw = upload.stream.read(MAX_ARCHIVE_COMPRESSED_BYTES + 1)
            result = inspect_archive_bytes(upload.filename, raw)
            return _ok(result, 200)
        except ArchiveInspectionError as exc:
            return _error(str(exc), exc.status, code=exc.code)
        except ScopeError as exc:
            return _error(exc, 403, code="FORBIDDEN")
