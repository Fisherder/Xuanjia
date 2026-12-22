import ast
import base64
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
from _source_tree import parse_module_tree


ROOT = Path(__file__).resolve().parents[1]
PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16
PNG_DATA_URL = "data:image/png;base64," + base64.b64encode(PNG_BYTES).decode("ascii")


class _Predicate(tuple):
    def __new__(cls, *items):
        return super().__new__(cls, items)

    def __and__(self, other):
        return _Predicate("and", self, other)


class _Column:
    def __init__(self, name):
        self.name = name

    def __eq__(self, other):
        return _Predicate(self.name, "==", other)

    def is_(self, other):
        return _Predicate(self.name, "is", other)

    def desc(self):
        return _Predicate(self.name, "desc")


class _Query:
    def __init__(self, *, exists_value=True, first_value=None, rows=None):
        self._exists_value = exists_value
        self._first_value = first_value
        self._rows = list(rows or [])
        self.entities = []
        self.filters = []

    def join(self, *_args, **_kwargs):
        return self

    def filter(self, *predicates):
        self.filters.extend(predicates)
        return self

    def filter_by(self, **kwargs):
        self.filters.append(kwargs)
        return self

    def with_entities(self, *entities):
        self.entities.append(entities)
        return self

    def order_by(self, *_args):
        return self

    def limit(self, value):
        self._limit = value
        return self

    def populate_existing(self):
        return self

    def exists(self):
        return ("exists", self._exists_value)

    def first(self):
        return self._first_value

    def all(self):
        limit = getattr(self, "_limit", None)
        return self._rows[:limit] if limit is not None else self._rows


def _load_definitions(path, namespace, names=None):
    tree = ast.parse((ROOT / path).read_text())
    tree.body = [
        node for node in tree.body
        if not isinstance(node, (ast.Import, ast.ImportFrom))
        and (names is None or (
            isinstance(node, (ast.FunctionDef, ast.ClassDef)) and node.name in names
        ) or (
            isinstance(node, ast.Assign)
            and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Name)
            and node.targets[0].id in names
        ))
    ]
    exec(compile(tree, path, "exec"), namespace)


def _deck_content(*, image_title="SQL 注入原理图", extra_chart=True, image_src=PNG_DATA_URL):
    artifacts = [
        {
            "type": "slide",
            "outline": {"type": "slide", "title": image_title},
            "content": {
                "elements": [],
                "speakerNotes": "教师备注：不要泄露给学生",
                "studio": {
                    "page": {
                        "id": "slide_img_1",
                        "schema": "courseware-page-v2",
                        "title": image_title,
                        "beats": [],
                        "layout": {"kind": "split"},
                        "visual": {"kind": "image", "assetId": "asset_1"},
                    },
                    "assets": [{"id": "asset_1", "src": image_src}],
                },
            },
        }
    ]
    if extra_chart:
        artifacts.append({
            "type": "slide",
            "outline": {"type": "slide", "title": "Chart slide"},
            "content": {
                "elements": [],
                "studio": {
                    "page": {
                        "id": "slide_chart_2",
                        "schema": "courseware-page-v2",
                        "title": "非图片图表页",
                        "beats": [],
                        "layout": {"kind": "grid"},
                        "visual": {"kind": "chart"},
                    },
                    "assets": [],
                },
            },
        })
    return {"lesson": {"title": "SQL 注入静态课件", "artifacts": artifacts}}


def _build_env(
    *,
    image_enabled=True,
    ordinary=True,
    attempt_row=True,
    enrolled=True,
    challenge_visible=True,
    module_visible=True,
    deck_rows=None,
    resolve_revision=None,
):
    import base64 as base64_mod
    import binascii
    import hashlib
    import json
    import re

    attempt = SimpleNamespace(
        id="att_1", user_id=7, status="ACTIVE", dojo_id=101, module_index=2, challenge_index=3, challenge_id=99,
    )
    user = SimpleNamespace(id=7)
    challenge = SimpleNamespace(
        challenge_id=99,
        module=SimpleNamespace(visible=lambda: module_visible),
        visible=lambda: challenge_visible,
    )

    artifacts_query = _Query(rows=deck_rows or [], first_value=resolve_revision)

    teaching_artifacts_cls = SimpleNamespace(
        id=_Column("TeachingArtifacts.id"),
        owner_id=_Column("TeachingArtifacts.owner_id"),
        dojo_id=_Column("TeachingArtifacts.dojo_id"),
        module_index=_Column("TeachingArtifacts.module_index"),
        artifact_type=_Column("TeachingArtifacts.artifact_type"),
        status=_Column("TeachingArtifacts.status"),
        self_workspace_id=_Column("TeachingArtifacts.self_workspace_id"),
        current_revision=_Column("TeachingArtifacts.current_revision"),
        updated=_Column("TeachingArtifacts.updated"),
        query=artifacts_query,
    )
    teaching_revisions_cls = SimpleNamespace(
        artifact_id=_Column("TeachingArtifactRevisions.artifact_id"),
        revision=_Column("TeachingArtifactRevisions.revision"),
    )
    users_cls = SimpleNamespace(id=_Column("Users.id"), type=_Column("Users.type"))
    dojo_admins_cls = SimpleNamespace(
        user_id=_Column("DojoAdmins.user_id"),
        dojo_id=_Column("DojoAdmins.dojo_id"),
        query=_Query(exists_value=True),
    )

    namespace = {
        "base64": base64_mod,
        "binascii": binascii,
        "hashlib": hashlib,
        "json": json,
        "re": re,
        "or_": lambda *args: ("or", *args),
        "Users": users_cls,
        "TeachingArtifacts": teaching_artifacts_cls,
        "TeachingArtifactRevisions": teaching_revisions_cls,
        "DojoAdmins": dojo_admins_cls,
        "DojoUsers": SimpleNamespace(query=_Query(first_value=SimpleNamespace(user_id=7) if enrolled else None)),
        "DojoChallenges": SimpleNamespace(query=_Query(first_value=challenge)),
        "LearningAttempts": SimpleNamespace(query=_Query(first_value=attempt if attempt_row else None)),
        "ordinary_teaching_course": Mock(return_value=ordinary),
        "teaching_image_enabled": Mock(return_value=image_enabled),
        "redact_text": lambda text, limit=240: str(text or "")[:limit],
        "RESTRICTED_TUTOR_REQUEST": re.compile(r"$^"),
    }
    _load_definitions("dojo_plugin/agent_runtime/artifacts.py", namespace, {"content_hash"})
    _load_definitions("dojo_plugin/agent_runtime/static_slide_deck.py", namespace, {
        "_STATIC_VISUALS", "_STATIC_ELEMENTS", "_CONTENT_FIELDS", "_UNSAFE_MARKUP",
        "_RASTER_IMAGE", "ordinary_static_lesson", "_static_element",
    })
    _load_definitions("dojo_plugin/learning/guide_model_context.py", namespace, {
        "RAW_TECHNICAL_TEXT", "guide_teaching_text",
    })
    _load_definitions("dojo_plugin/learning/tutor_illustrations.py", namespace)
    return SimpleNamespace(
        attempt=attempt,
        user=user,
        query=artifacts_query,
        **namespace,
    )


def test_published_slide_deck_queries_avoid_retired_sessions_and_project_minimal_entities():
    src = (ROOT / "dojo_plugin/learning/tutor_illustrations.py").read_text()
    assert "TeachingSessions" not in src
    assert "classroom_preparation" not in src
    assert "static_slide_deck" in src

    tree = ast.parse(src)
    with_entities_calls = [
        node for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "with_entities"
    ]
    assert len(with_entities_calls) == 2

    defined_classes = {
        node.name for node in parse_module_tree("dojo_plugin/api/v1/teaching.py").body
        if isinstance(node, ast.ClassDef)
    }
    assert {
        "TeachingSessionCollection",
        "TeachingSessionDetail",
        "TeachingSessionControl",
        "TeachingToolPrepareClassroom",
    }.isdisjoint(defined_classes)


def test_available_tutor_illustrations_lists_verified_image_slides_only():
    good_deck = _deck_content(image_title="预处理语句结构", extra_chart=True)
    unsafe_label_deck = _deck_content(image_title="教师备注：内部答案", extra_chart=False)
    tampered_deck = _deck_content(image_title="被篡改哈希的图", extra_chart=False)

    hash_env = _build_env()
    good_rev = SimpleNamespace(
        revision=3,
        content=good_deck,
        content_hash=hash_env.content_hash(good_deck),
    )
    unsafe_rev = SimpleNamespace(
        revision=1,
        content=unsafe_label_deck,
        content_hash=hash_env.content_hash(unsafe_label_deck),
    )
    tampered_rev = SimpleNamespace(
        revision=2,
        content=tampered_deck,
        content_hash="0" * 64,
    )

    env = _build_env(deck_rows=[
        ("art_good", good_rev),
        ("art_unsafe", unsafe_rev),
        ("art_tampered", tampered_rev),
        ("../bad", good_rev),
    ])
    items = env.available_tutor_illustrations(env.user, env.attempt)
    assert items == [{
        "artifactId": "art_good",
        "classroomId": "art_good",
        "revision": 3,
        "pageId": "slide_img_1",
        "label": "预处理语句结构",
    }]
    assert env.query.entities == [(env.TeachingArtifacts.id, env.TeachingArtifactRevisions)]
    assert any(pred == ("TeachingArtifacts.artifact_type", "==", "slide-deck") for pred in env.query.filters)
    assert any(pred == ("TeachingArtifacts.status", "==", "PUBLISHED") for pred in env.query.filters)
    assert any(pred == ("TeachingArtifacts.self_workspace_id", "is", None) for pred in env.query.filters)


def test_resolve_tutor_illustration_accepts_artifact_id_or_classroom_id_with_consent():
    deck = _deck_content(image_title="执行流程图", extra_chart=False)
    helper = _build_env()
    revision = SimpleNamespace(
        revision=4,
        content=deck,
        content_hash=helper.content_hash(deck),
    )
    env = _build_env(resolve_revision=revision)

    resolved_by_artifact = env.resolve_tutor_illustration(env.user, env.attempt, {
        "artifactId": "art_42",
        "revision": 4,
        "pageId": "slide_img_1",
        "consent": True,
    })
    assert resolved_by_artifact == {
        "mediaType": "image/png",
        "data": base64.b64encode(PNG_BYTES).decode("ascii"),
    }

    resolved_by_classroom = env.resolve_tutor_illustration(env.user, env.attempt, {
        "classroomId": "art_42",
        "revision": 4,
        "pageId": "slide_img_1",
        "consent": True,
    })
    assert resolved_by_classroom == resolved_by_artifact

    resolved_both = env.resolve_tutor_illustration(env.user, env.attempt, {
        "artifactId": "art_42",
        "classroomId": "art_42",
        "revision": 4,
        "pageId": "slide_img_1",
        "consent": True,
    })
    assert resolved_both == resolved_by_artifact

    invalid_payloads = [
        None,
        {"artifactId": "art_42", "revision": 4, "pageId": "slide_img_1", "consent": False},
        {"artifactId": "art_42", "classroomId": "art_other", "revision": 4, "pageId": "slide_img_1", "consent": True},
        {"artifactId": "../escape", "revision": 4, "pageId": "slide_img_1", "consent": True},
        {"artifactId": "art_42", "revision": True, "pageId": "slide_img_1", "consent": True},
        {"artifactId": "art_42", "revision": 0, "pageId": "slide_img_1", "consent": True},
        {"artifactId": "art_42", "revision": 4, "pageId": "slide_img_1", "consent": True, "extra": 1},
    ]
    for bad in invalid_payloads:
        with pytest.raises(ValueError):
            env.resolve_tutor_illustration(env.user, env.attempt, bad)


def test_resolve_tutor_illustration_enforces_scope_hash_and_published_visibility():
    deck = _deck_content(image_title="合法图页", extra_chart=True)
    helper = _build_env()
    valid_hash = helper.content_hash(deck)
    revision = SimpleNamespace(revision=2, content=deck, content_hash=valid_hash)
    selection = {"artifactId": "art_9", "revision": 2, "pageId": "slide_img_1", "consent": True}

    for env in (
        _build_env(image_enabled=False, resolve_revision=revision),
        _build_env(ordinary=False, resolve_revision=revision),
        _build_env(attempt_row=False, resolve_revision=revision),
        _build_env(enrolled=False, resolve_revision=revision),
        _build_env(challenge_visible=False, resolve_revision=revision),
        _build_env(module_visible=False, resolve_revision=revision),
        _build_env(resolve_revision=None),
        _build_env(resolve_revision=SimpleNamespace(revision=2, content=deck, content_hash="tampered")),
    ):
        with pytest.raises(PermissionError):
            env.resolve_tutor_illustration(env.user, env.attempt, selection)

    env = _build_env(resolve_revision=revision)
    with pytest.raises(PermissionError):
        env.resolve_tutor_illustration(env.user, env.attempt, {
            "artifactId": "art_9", "revision": 2, "pageId": "slide_chart_2", "consent": True,
        })
