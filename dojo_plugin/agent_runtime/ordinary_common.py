"""Shared scope, artifact revision, and material reference validation for ordinary flows."""

import re

from CTFd.models import Users

from ..models import TeachingAgentThreads, TeachingArtifactRevisions, TeachingArtifacts
from .artifacts import content_hash
from .scope import ScopeError, build_scope
from .upstream_turn import ordinary_teaching_course


_IDENTITY_RE = re.compile(r"[A-Za-z0-9_-]{1,128}")
_HASH_RE = re.compile(r"[a-f0-9]{64}")


def require_ordinary_teacher_scope(
    owner_id,
    dojo_id,
    module_index,
    thread_id=None,
    *,
    owner=None,
    error_cls=ValueError,
    error_message="课程权限或会话范围已变化。",
    require_active_thread=True,
    populate_existing=True,
):
    """Verify owner existence, ordinary teaching course scope, and optional active thread."""
    if not ordinary_teaching_course(dojo_id):
        raise error_cls(error_message)
    if owner is None:
        user_query = Users.query.filter_by(id=owner_id)
        if populate_existing:
            user_query = user_query.populate_existing()
        owner = user_query.first()
    if owner is None:
        raise error_cls(error_message)
    try:
        build_scope(owner, role="teacher", dojo_id=dojo_id, module_index=module_index)
    except ScopeError as exc:
        raise error_cls(error_message) from exc
    if require_active_thread and thread_id is not None:
        thread_query = TeachingAgentThreads.query.filter_by(
            id=thread_id,
            user_id=owner_id,
            dojo_id=dojo_id,
            module_index=module_index,
            status="ACTIVE",
        )
        if populate_existing:
            thread_query = thread_query.populate_existing()
        if thread_query.first() is None:
            raise error_cls(error_message)
    return owner


def load_verified_artifact_revision(
    artifact_id,
    artifact_type,
    owner_id,
    dojo_id,
    module_index,
    expected_revision,
    *,
    error_cls=ValueError,
    error_message="作品版本或来源已变化。",
    lock=False,
    check_owner_created=True,
):
    """Load an artifact and its expected revision after verifying revision integrity."""
    if type(expected_revision) is not int or expected_revision <= 0:
        raise error_cls(error_message)
    query = TeachingArtifacts.query.filter_by(
        id=artifact_id,
        owner_id=owner_id,
        dojo_id=dojo_id,
        module_index=module_index,
        artifact_type=artifact_type,
        self_workspace_id=None,
    )
    if lock:
        query = query.with_for_update()
    artifact = query.populate_existing().first()
    if artifact is None or artifact.current_revision != expected_revision:
        raise error_cls(error_message)
    rev_filter = {"artifact_id": artifact.id, "revision": expected_revision}
    if check_owner_created:
        rev_filter["created_by"] = owner_id
    revision = TeachingArtifactRevisions.query.filter_by(**rev_filter).populate_existing().first()
    if (
        revision is None
        or not isinstance(revision.content, dict)
        or revision.content_hash != content_hash(revision.content)
    ):
        raise error_cls(error_message)
    return artifact, revision


def validate_material_source_refs(
    source_refs,
    *,
    max_refs=80,
    error_cls=ValueError,
    error_message="引用资料列表无效。",
):
    """Validate and normalize bounded material source references with deduplication."""
    if not isinstance(source_refs, list) or len(source_refs) > max_refs:
        raise error_cls(error_message)
    refs = []
    seen_ids = set()
    for source in source_refs:
        if not isinstance(source, dict) or source.get("type") != "material":
            raise error_cls(error_message)
        source_id = source.get("id")
        revision_id = source.get("revisionId")
        digest = source.get("sha256")
        if (
            not isinstance(source_id, str)
            or not _IDENTITY_RE.fullmatch(source_id)
            or source_id in seen_ids
            or not isinstance(revision_id, str)
            or not _IDENTITY_RE.fullmatch(revision_id)
            or not isinstance(digest, str)
            or not _HASH_RE.fullmatch(digest)
        ):
            raise error_cls(error_message)
        refs.append({key: source[key] for key in ("type", "id", "revisionId", "sha256")})
        seen_ids.add(source_id)
    return refs
