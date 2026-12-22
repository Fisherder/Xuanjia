import ast
import pathlib
import re
import subprocess
import sys
import types
from types import SimpleNamespace

import pytest


ROOT = pathlib.Path(__file__).resolve().parent.parent
COURSES_PY = ROOT / "dojo_plugin" / "api" / "v1" / "teaching_routes" / "courses.py"
ADMIN_PRODUCT_PY = ROOT / "dojo_plugin" / "pages" / "admin_product.py"
PLUGIN_INIT_PY = ROOT / "dojo_plugin" / "__init__.py"
TEMPLATES_DIR = ROOT / "dojo_theme" / "templates"
STATIC_DIR = ROOT / "dojo_theme" / "static"


def _extract_functions_from_courses(*names):
    source = COURSES_PY.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(COURSES_PY))
    selected = []
    wanted = set(names)
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name in wanted:
            selected.append(node)
    mod = ast.Module(body=selected, type_ignores=[])
    ast.fix_missing_locations(mod)
    return compile(mod, str(COURSES_PY), "exec")


def _module_slug(value, fallback):
    slug = re.sub(r"[^a-z0-9]+", "-", str(value or "").lower()).strip("-")
    return (slug or fallback)[:32].rstrip("-")


def test_resolve_module_order_accepts_ids_indices_and_dicts():
    code = _extract_functions_from_courses("_resolve_module_order")
    ns = {}
    exec(code, ns)
    resolve = ns["_resolve_module_order"]

    m0 = SimpleNamespace(module_index=0, id="reverse-debugging", name="逆向调试")
    m1 = SimpleNamespace(module_index=1, id="secure-coding", name="安全编码")
    m2 = SimpleNamespace(module_index=2, id="memory-safety", name="内存安全")
    modules = [m0, m1, m2]

    assert [m.id for m in resolve(modules, ["secure-coding", "memory-safety", "reverse-debugging"])] == [
        "secure-coding",
        "memory-safety",
        "reverse-debugging",
    ]
    assert [m.id for m in resolve(modules, [2, 0, 1])] == [
        "memory-safety",
        "reverse-debugging",
        "secure-coding",
    ]
    assert [m.id for m in resolve(modules, [{"id": "memory-safety"}, {"index": 1}, {"moduleIndex": 0}])] == [
        "memory-safety",
        "secure-coding",
        "reverse-debugging",
    ]


def test_resolve_module_order_rejects_invalid_permutations():
    code = _extract_functions_from_courses("_resolve_module_order")
    ns = {}
    exec(code, ns)
    resolve = ns["_resolve_module_order"]

    m0 = SimpleNamespace(module_index=0, id="mod-a")
    m1 = SimpleNamespace(module_index=1, id="mod-b")

    with pytest.raises(ValueError):
        resolve([m0, m1], [])
    with pytest.raises(ValueError):
        resolve([m0, m1], ["mod-a"])
    with pytest.raises(ValueError):
        resolve([m0, m1], ["mod-a", "mod-a"])
    with pytest.raises(ValueError):
        resolve([m0, m1], ["mod-a", "non-existent"])
    with pytest.raises(ValueError):
        resolve([m0, m1], [True, False])


def test_unique_module_id_generates_and_deduplicates():
    code = _extract_functions_from_courses("_unique_module_id")

    class FakeQuery:
        def __init__(self, rows):
            self._rows = rows

        def filter_by(self, **_kwargs):
            return self

        def options(self, *_args):
            return self

        def all(self):
            return self._rows

    existing = [SimpleNamespace(id="chapter-1"), SimpleNamespace(id="secure-coding")]
    fake_modules = SimpleNamespace(id="id", query=FakeQuery(existing))
    ns = {
        "re": re,
        "DojoModules": fake_modules,
        "load_only": lambda *_args: None,
        "_module_slug": _module_slug,
    }
    exec(code, ns)
    unique_id = ns["_unique_module_id"]
    dojo = SimpleNamespace(dojo_id=42)

    assert unique_id(dojo, "Secure Coding") == "secure-coding-2"
    assert unique_id(dojo, "第一章 概述") == "chapter-3"
    assert unique_id(dojo, "Custom", "custom-slug") == "custom-slug"
    with pytest.raises(ValueError):
        unique_id(dojo, "Dup", "secure-coding")
    with pytest.raises(ValueError):
        unique_id(dojo, "Bad", "INVALID_ID!")


def test_apply_module_reorder_stages_temp_indices_and_remaps_all_tables():
    code = _extract_functions_from_courses("_remap_module_index_tables", "_apply_module_reorder")

    class FakeCol:
        def __init__(self, name):
            self.name = name

        def __eq__(self, other):
            return (self.name, other)

    class FakeColumns:
        def __getattr__(self, name):
            return FakeCol(name)

        def __getitem__(self, name):
            return FakeCol(name)

    class FakeStmt:
        def __init__(self, op, table):
            self.op = op
            self.table = table
            self.wheres = []
            self.vals = {}

        def where(self, cond):
            self.wheres.append(cond)
            return self

        def values(self, **kwargs):
            self.vals.update(kwargs)
            return self

    class FakeTable:
        def __init__(self, name):
            self.name = name
            self.c = FakeColumns()

        def insert(self):
            return FakeStmt("insert", self.name)

        def update(self):
            return FakeStmt("update", self.name)

        def delete(self):
            return FakeStmt("delete", self.name)

    class FakeModel:
        def __init__(self, name, rows=None):
            self.__table__ = FakeTable(name)
            self._rows = rows or []
            self.module_index = "module_index"
            self.challenge_index = "challenge_index"
            self.resource_index = "resource_index"

        @property
        def query(self):
            rows = self._rows

            class Q:
                def filter_by(self, **_kw):
                    return self

                def order_by(self, *_a):
                    return self

                def all(self):
                    return rows

            return Q()

    executed = []

    class FakeSession:
        def execute(self, stmt, params=None):
            executed.append((stmt.op, stmt.table, stmt.wheres, stmt.vals, params))

    from collections import defaultdict

    challenges = [
        SimpleNamespace(
            module_index=0,
            challenge_index=0,
            challenge_id=101,
            id="ch-a",
            name="Ch A",
            description="desc",
            required=True,
            data={},
        ),
    ]
    resources = [
        SimpleNamespace(
            module_index=1,
            resource_index=0,
            type="markdown",
            name="Res B",
            data={"content": "hello"},
        ),
    ]
    ns = {
        "defaultdict": defaultdict,
        "db": SimpleNamespace(session=FakeSession()),
        "DojoModules": FakeModel("dojo_modules"),
        "DojoChallenges": FakeModel("dojo_challenges", challenges),
        "DojoResources": FakeModel("dojo_resources", resources),
        "DojoModuleVisibilities": FakeModel("dojo_module_visibilities"),
        "DojoChallengeVisibilities": FakeModel("dojo_challenge_visibilities"),
        "DojoResourceVisibilities": FakeModel("dojo_resource_visibilities"),
        "LearningAttempts": FakeModel("learning_attempts"),
        "LearningSolutionRuns": FakeModel("learning_solution_runs"),
        "LearningSimulationRuns": FakeModel("learning_simulation_runs"),
        "LearningDrafts": FakeModel("learning_drafts"),
        "LearningAuthoringJobs": FakeModel("learning_authoring_jobs"),
        "TeachingArtifacts": FakeModel("teaching_artifacts"),
        "TeachingAssignments": FakeModel("teaching_assignments"),
        "TeachingAgentThreads": FakeModel("teaching_agent_threads"),
        "TeachingJobs": FakeModel("teaching_jobs"),
        "TeachingGenerationBatches": FakeModel("teaching_generation_batches"),
        "TeachingCandidateSets": FakeModel("teaching_candidate_sets"),
        "TeachingSessions": FakeModel("teaching_sessions"),
        "SelfLearningWorkspaces": FakeModel("self_learning_workspaces"),
        "ObjectiveMappings": FakeModel("objective_mappings"),
        "LearningItemProgress": FakeModel("learning_item_progress"),
        "StudentCourseNotes": FakeModel("student_course_notes"),
        "LessonCheckpoints": FakeModel("lesson_checkpoints"),
        "LessonAnchorDiscussions": FakeModel("lesson_anchor_discussions"),
        "MaterialLibraryImports": FakeModel("material_library_imports"),
    }
    exec(code, ns)
    apply_reorder = ns["_apply_module_reorder"]

    dojo = SimpleNamespace(dojo_id=99)
    m0 = SimpleNamespace(module_index=0, id="mod-a", name="A", description=None, data={})
    m1 = SimpleNamespace(module_index=1, id="mod-b", name="B", description=None, data={})

    assert apply_reorder(dojo, [m0, m1]) is False
    assert executed == []

    assert apply_reorder(dojo, [m1, m0]) is True
    module_inserts = [params for op, table, _w, _v, params in executed if op == "insert" and table == "dojo_modules"]
    assert len(module_inserts) == 2
    assert all(row["id"].startswith("__reord_") for row in module_inserts[0])
    assert [(row["module_index"], row["id"]) for row in module_inserts[1]] == [
        (0, "mod-b"),
        (1, "mod-a"),
    ]
    updated_tables = {table for op, table, _w, _v, _p in executed if op == "update"}
    assert "dojo_challenge_visibilities" in updated_tables
    assert "learning_item_progress" in updated_tables
    assert "teaching_artifacts" in updated_tables
    assert "material_library_imports" in updated_tables


def test_courses_py_exposes_module_create_and_reorder_routes():
    text = COURSES_PY.read_text(encoding="utf-8")
    assert '@teaching_namespace.route("/courses/<string:dojo_id>/modules")' in text
    assert '@teaching_namespace.route("/courses/<string:dojo_id>/modules/reorder")' in text
    assert '@teaching_namespace.route("/courses/<string:dojo_id>/catalog/order")' in text
    assert '@teaching_namespace.route("/courses/<string:dojo_id>/modules/<int:module_index>")' in text


def test_admin_new_routes_registered_and_crash_free_templates():
    admin_py = ADMIN_PRODUCT_PY.read_text(encoding="utf-8")
    init_py = PLUGIN_INIT_PY.read_text(encoding="utf-8")
    assert "def admin_users_new():" in admin_py
    assert "def admin_challenges_new():" in admin_py
    assert 'app.view_functions["admin.users_new"] = admin_users_new' in init_py
    assert 'app.view_functions["admin.challenges_new"] = admin_challenges_new' in init_py

    user_new_html = (TEMPLATES_DIR / "admin_user_new_product.html").read_text(encoding="utf-8")
    challenge_new_html = (TEMPLATES_DIR / "admin_challenge_new_product.html").read_text(encoding="utf-8")
    assert "user.min.js" not in user_new_html
    assert "/api/v1/users" in user_new_html
    assert "<select" not in user_new_html
    assert "/api/v1/challenges" in challenge_new_html
    assert "<select" not in challenge_new_html


def test_base_html_restores_fontawesome_and_loads_v4_compat_css():
    base_html = (TEMPLATES_DIR / "base.html").read_text(encoding="utf-8")
    v4_section = base_html.split("{% if is_v4 %}", 1)[1].split("{% else %}", 1)[0]
    assert "css/fonts.css" in v4_section
    assert "layer(legacy-quarantine)" in v4_section
    build_mjs = (ROOT / "services" / "platform-shell" / "build.mjs").read_text(encoding="utf-8")
    assert "v4-compat-views.css" in build_mjs


def test_teacher_courses_chapter_management_controls_and_v4_buttons():
    html = (TEMPLATES_DIR / "teacher_courses.html").read_text(encoding="utf-8")
    js = (STATIC_DIR / "js" / "dojo" / "teacher-courses.js").read_text(encoding="utf-8")

    assert 'id="cs-new-module"' in html
    assert 'id="cs-module-dialog"' in html
    assert 'data-module-manage-toggle' in html
    assert "/modules/reorder" in js
    assert "data-module-move" in js
    assert "data-module-edit" in js
    assert "data-module-add-courseware" in js
    assert '["cs-overview-studio"' not in js
    assert "hub-button is-danger" not in js
    assert "hub-button is-primary" not in js


def test_teaching_artifact_preview_uses_direct_html_endpoint_and_srcdoc_fallback():
    js = (STATIC_DIR / "js" / "dojo" / "teaching-artifact.js").read_text(encoding="utf-8")
    assert "/pwncollege_api/v1/teaching/artifacts/" in js
    assert "/preview" in js
    assert "extractInlineArtifactHtml" in js
    assert "iframe.srcdoc" in js


def test_v4_compat_views_css_covers_all_broken_pages_and_passes_readability():
    css = (STATIC_DIR / "css" / "v4-compat-views.css").read_text(encoding="utf-8")
    required_selectors = [
        ".teaching-thread-open",
        ".teaching-thread-more",
        ".student-agent-overview",
        ".teaching-empty-capabilities",
        ".student-reference-option",
        ".artifact-revision-panel",
        ".artifact-inspector-backdrop",
        ".artifact-inspector-tabs button",
        ".cs-module-row",
        ".cs-module-actions",
        ".grid-container",
        ".activity-cell.level-4",
        ".profile-activity-summary",
        ".sl-stale-context",
        ".admin-overview-main-grid",
        ".ae-data-table-sort",
        ".admin-config-panel",
        ".workspace-control",
        ".learning-recommendation",
    ]
    for selector in required_selectors:
        assert selector in css, f"Missing selector {selector} in v4-compat-views.css"

    subprocess.run(
        [sys.executable, str(ROOT / "ops" / "verify-ui-readability.py")],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    )


def test_zero_os_emoji_in_modified_frontend_files():
    emoji_re = re.compile(r"[\U0001F300-\U0001FAFF\u2600-\u27BF]")
    checked = [
        TEMPLATES_DIR / "base.html",
        TEMPLATES_DIR / "teacher_courses.html",
        TEMPLATES_DIR / "teaching_artifact.html",
        TEMPLATES_DIR / "admin_design_system.html",
        TEMPLATES_DIR / "admin_user_new_product.html",
        TEMPLATES_DIR / "admin_challenge_new_product.html",
        STATIC_DIR / "css" / "v4-compat-views.css",
        STATIC_DIR / "js" / "dojo" / "teacher-courses.js",
        STATIC_DIR / "js" / "dojo" / "teaching-artifact.js",
    ]
    for path in checked:
        text = path.read_text(encoding="utf-8")
        assert not emoji_re.search(text), f"OS emoji found in {path.name}"
