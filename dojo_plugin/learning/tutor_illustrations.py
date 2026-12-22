"""Resolve only verified raster illustrations from published static slide decks."""

import base64
import binascii
import re

from sqlalchemy import or_
from CTFd.models import Users

from ..agent_runtime.artifacts import content_hash
from ..agent_runtime.static_slide_deck import ordinary_static_lesson
from ..agent_runtime.upstream_turn import ordinary_teaching_course, teaching_image_enabled
from .guide_model_context import guide_teaching_text
from ..models import (
    DojoAdmins,
    DojoChallenges,
    DojoUsers,
    LearningAttempts,
    TeachingArtifacts,
    TeachingArtifactRevisions,
)


_ARTIFACT_ID = re.compile(r"[A-Za-z0-9_-]{1,48}")
_PAGE = re.compile(r"[a-zA-Z][a-zA-Z0-9_-]{0,47}")
_IMAGE_URL = re.compile(r"data:(image/(?:png|jpeg|webp));base64,([A-Za-z0-9+/]+={0,2})")
_MAX_RASTER = 2 * 1024 * 1024
_MAX_CATALOG = 12
_DENIED = "这张教学插图已不可用，请重新选择。"


def _eligible_scope(user, attempt):
    if not teaching_image_enabled() or user is None or attempt is None:
        return None
    current = LearningAttempts.query.filter_by(
        id=attempt.id, user_id=user.id, status="ACTIVE",
    ).populate_existing().first()
    if current is None or not ordinary_teaching_course(current.dojo_id):
        return None
    if DojoUsers.query.filter_by(dojo_id=current.dojo_id, user_id=user.id).first() is None:
        return None
    challenge = DojoChallenges.query.filter_by(
        dojo_id=current.dojo_id, module_index=current.module_index, challenge_index=current.challenge_index,
    ).populate_existing().first()
    if (
        challenge is None or challenge.challenge_id != current.challenge_id
        or not challenge.module.visible() or not challenge.visible()
    ):
        return None
    return current.dojo_id, current.module_index


def _published_slide_decks(dojo_id, module_index):
    teacher_membership = DojoAdmins.query.filter(
        DojoAdmins.user_id == TeachingArtifacts.owner_id,
        DojoAdmins.dojo_id == dojo_id,
    ).exists()
    return (
        TeachingArtifacts.query
        .join(TeachingArtifactRevisions, (
            (TeachingArtifactRevisions.artifact_id == TeachingArtifacts.id)
            & (TeachingArtifactRevisions.revision == TeachingArtifacts.current_revision)
        ))
        .join(Users, Users.id == TeachingArtifacts.owner_id)
        .filter(
            TeachingArtifacts.dojo_id == dojo_id,
            TeachingArtifacts.module_index == module_index,
            TeachingArtifacts.artifact_type == "slide-deck",
            TeachingArtifacts.status == "PUBLISHED",
            TeachingArtifacts.self_workspace_id.is_(None),
            or_(Users.type == "admin", teacher_membership),
        )
    )


def _safe_label(value):
    if not isinstance(value, str):
        return ""
    label = " ".join(value.split())
    if re.search(r"[<>@]|(?:https?|data|file|javascript):|//|教师备注|私有答案|学生姓名", label, re.I):
        return ""
    visible_label = guide_teaching_text(label, 80)
    if not visible_label or "[REDACTED]" in visible_label:
        return ""
    return visible_label


def _data_image(source):
    if not isinstance(source, str) or len(source) > (_MAX_RASTER + 2) // 3 * 4 + 32:
        return None
    match = _IMAGE_URL.fullmatch(source)
    if not match:
        return None
    media_type, encoded = match.groups()
    try:
        data = base64.b64decode(encoded, validate=True)
    except (ValueError, binascii.Error):
        return None
    if len(data) > _MAX_RASTER or base64.b64encode(data).decode("ascii") != encoded:
        return None
    matches_format = {
        "image/png": data.startswith(b"\x89PNG\r\n\x1a\n"),
        "image/jpeg": data.startswith(b"\xff\xd8\xff"),
        "image/webp": data.startswith(b"RIFF") and data[8:12] == b"WEBP",
    }
    return {"mediaType": media_type, "data": encoded} if matches_format[media_type] else None


def _verified_deck_illustrations(revision):
    if content_hash(revision.content) != revision.content_hash:
        return {}
    lesson = ordinary_static_lesson(revision.content)
    if lesson is None:
        return {}
    illustrations = {}
    for slide in lesson["artifacts"]:
        studio = slide["content"]["studio"]
        page = studio["page"]
        page_id = page.get("id")
        if not isinstance(page_id, str) or not _PAGE.fullmatch(page_id):
            continue
        visual = page.get("visual") or {}
        assets = studio.get("assets") or []
        if visual.get("kind") != "image" or len(assets) != 1 or assets[0].get("id") != visual.get("assetId"):
            continue
        image = _data_image(assets[0].get("src"))
        if image is None:
            continue
        raw_label = page.get("title") or (slide.get("outline") or {}).get("title") or ""
        label = _safe_label(raw_label)
        if not label:
            continue
        illustrations[page_id] = (label, image)
    return illustrations


def available_tutor_illustrations(user, attempt):
    """List verified illustrations in published static slide decks for this learner's module."""
    scope = _eligible_scope(user, attempt)
    if scope is None:
        return []
    rows = (
        _published_slide_decks(*scope)
        .with_entities(TeachingArtifacts.id, TeachingArtifactRevisions)
        .order_by(TeachingArtifacts.updated.desc(), TeachingArtifacts.id.desc())
        .limit(_MAX_CATALOG)
        .all()
    )
    options = []
    for artifact_id, revision in rows:
        if not _ARTIFACT_ID.fullmatch(str(artifact_id)):
            continue
        for page_id, (label, _image) in _verified_deck_illustrations(revision).items():
            options.append({
                "artifactId": artifact_id,
                "classroomId": artifact_id,
                "revision": revision.revision,
                "pageId": page_id,
                "label": label,
            })
            if len(options) >= _MAX_CATALOG:
                return options
    return options


def resolve_tutor_illustration(user, attempt, selection):
    if not isinstance(selection, dict):
        raise ValueError("请明确选择一张已发布的教学插图并确认本轮发送。")
    allowed_keys = {"classroomId", "artifactId", "revision", "pageId", "consent"}
    if not set(selection).issubset(allowed_keys) or not {"revision", "pageId", "consent"}.issubset(selection):
        raise ValueError("请明确选择一张已发布的教学插图并确认本轮发送。")
    classroom_id = selection.get("classroomId")
    artifact_id = selection.get("artifactId")
    if classroom_id is not None and artifact_id is not None and classroom_id != artifact_id:
        raise ValueError("教学插图的选择或本轮确认无效。")
    target_id = artifact_id if artifact_id is not None else classroom_id
    revision_number = selection["revision"]
    page_id = selection["pageId"]
    if (
        selection["consent"] is not True or not isinstance(target_id, str) or not _ARTIFACT_ID.fullmatch(target_id)
        or type(revision_number) is not int or revision_number < 1
        or not isinstance(page_id, str) or not _PAGE.fullmatch(page_id)
    ):
        raise ValueError("教学插图的选择或本轮确认无效。")
    scope = _eligible_scope(user, attempt)
    if scope is None:
        raise PermissionError(_DENIED)
    revision = (
        _published_slide_decks(*scope)
        .with_entities(TeachingArtifactRevisions)
        .filter(
            TeachingArtifacts.id == target_id,
            TeachingArtifactRevisions.revision == revision_number,
        )
        .populate_existing()
        .first()
    )
    if revision is None:
        raise PermissionError(_DENIED)
    verified = _verified_deck_illustrations(revision)
    if page_id not in verified:
        raise PermissionError(_DENIED)
    return verified[page_id][1]
