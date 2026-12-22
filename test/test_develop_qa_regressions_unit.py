import ast
from pathlib import Path
from types import SimpleNamespace


REPO_ROOT = Path(__file__).resolve().parents[1]


def test_dojo_challenge_defines_view_template_and_script():
    source = (REPO_ROOT / "dojo_plugin/__init__.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    cls = next(
        node
        for node in tree.body
        if isinstance(node, ast.ClassDef) and node.name == "DojoChallenge"
    )
    assigned = {}
    for stmt in cls.body:
        if (
            isinstance(stmt, ast.Assign)
            and len(stmt.targets) == 1
            and isinstance(stmt.targets[0], ast.Name)
            and stmt.targets[0].id in {"templates", "scripts"}
        ):
            assigned[stmt.targets[0].id] = ast.literal_eval(stmt.value)
    assert assigned["templates"]["view"] == "/plugins/challenges/assets/view.html"
    assert assigned["scripts"]["view"] == "/plugins/challenges/assets/view.js"


def test_custom_css_does_not_reference_missing_bullet_png():
    css = (REPO_ROOT / "dojo_theme/static/css/custom.css").read_text(encoding="utf-8")
    assert "bullet.png" not in css


def test_teaching_worker_releases_session_after_sweep_and_task():
    source = (REPO_ROOT / "dojo_plugin/agent_runtime/jobs_worker.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    consume_fn = next(
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "consume_jobs"
    )
    remove_finally_blocks = 0
    for node in ast.walk(consume_fn):
        if isinstance(node, ast.Try) and node.finalbody:
            if any(
                isinstance(call, ast.Call)
                and isinstance(call.func, ast.Attribute)
                and call.func.attr == "remove"
                for stmt in node.finalbody
                for call in ast.walk(stmt)
            ):
                remove_finally_blocks += 1
    assert remove_finally_blocks >= 3


def test_get_scoreboard_for_computes_and_caches_on_cold_miss():
    source = (REPO_ROOT / "dojo_plugin/api/v1/scoreboard.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    fn = next(
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "get_scoreboard_for"
    )
    cache = {}
    computed = []

    def fake_calculate(model, duration):
        computed.append((model.dojo_id, duration))
        return [{"rank": 1, "solves": 8, "user_id": 7085, "name": "2024211562", "email": "s@edu.cn"}]

    def fake_member_challenges(model, duration, scoreboard):
        return {}

    def fake_set_scoreboard_cache(cache_key, scoreboard, member_challenges):
        cache[cache_key] = scoreboard

    import sys
    from types import ModuleType

    pkg_root = ModuleType("_sb_pkg")
    pkg_api = ModuleType("_sb_pkg.api")
    pkg_v1 = ModuleType("_sb_pkg.api.v1")
    pkg_worker = ModuleType("_sb_pkg.worker")
    pkg_handlers = ModuleType("_sb_pkg.worker.handlers")
    mod_sb = ModuleType("_sb_pkg.worker.handlers.scoreboard")
    mod_sb.calculate_scoreboard = fake_calculate
    mod_sb.calculate_member_challenges = fake_member_challenges
    mod_sb.set_scoreboard_cache = fake_set_scoreboard_cache

    saved = {}
    injected = {
        "_sb_pkg": pkg_root,
        "_sb_pkg.api": pkg_api,
        "_sb_pkg.api.v1": pkg_v1,
        "_sb_pkg.worker": pkg_worker,
        "_sb_pkg.worker.handlers": pkg_handlers,
        "_sb_pkg.worker.handlers.scoreboard": mod_sb,
    }
    for name, mod in injected.items():
        saved[name] = sys.modules.get(name)
        sys.modules[name] = mod
    try:
        ns = {
            "__package__": "_sb_pkg.api.v1",
            "model_cache_key": lambda model, kind, duration: f"stats:{kind}:dojo:{model.dojo_id}:{duration}",
            "get_cached_stat": lambda key: cache.get(key),
        }
        exec(compile(ast.Module(body=[fn], type_ignores=[]), "scoreboard.py", "exec"), ns)
        model = SimpleNamespace(dojo_id=3839952)
        first = ns["get_scoreboard_for"](model, 0)
        assert len(first) == 1 and first[0]["user_id"] == 7085
        assert computed == [(3839952, 0)]
        second = ns["get_scoreboard_for"](model, 0)
        assert second == first
        assert computed == [(3839952, 0)]
    finally:
        for name, old in saved.items():
            if old is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = old


def test_in_nested_transaction_handles_sqlalchemy14_scoped_session():
    source = (REPO_ROOT / "dojo_plugin/learning/ai_cache.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    fn = next(
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "in_nested_transaction"
    )
    ns = {}
    exec(compile(ast.Module(body=[fn], type_ignores=[]), "ai_cache.py", "exec"), ns)
    helper = ns["in_nested_transaction"]

    class ScopedNoDirect:
        def __init__(self, nested):
            self._inner = SimpleNamespace(in_nested_transaction=lambda: nested)

        def __call__(self):
            return self._inner

    assert helper(ScopedNoDirect(False)) is False
    assert helper(ScopedNoDirect(True)) is True
    assert helper(SimpleNamespace(in_nested_transaction=lambda: True)) is True
    assert helper(SimpleNamespace(transaction=SimpleNamespace(nested=True))) is True
    assert helper(SimpleNamespace(transaction=SimpleNamespace(nested=False))) is False


def test_no_direct_db_session_in_nested_transaction_calls_remain():
    for rel in (
        "dojo_plugin/learning/assessment.py",
        "dojo_plugin/coding_grading.py",
        "dojo_plugin/learning/intelligence.py",
    ):
        text = (REPO_ROOT / rel).read_text(encoding="utf-8")
        assert "db.session.in_nested_transaction" not in text, rel


def test_teaching_threads_post_catches_scope_error_on_dojo_and_module():
    source = (REPO_ROOT / "dojo_plugin/api/v1/teaching_routes/skills_and_threads.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    cls = next(
        node
        for node in tree.body
        if isinstance(node, ast.ClassDef) and node.name == "TeachingThreads"
    )
    post_fn = next(
        node
        for node in cls.body
        if isinstance(node, ast.FunctionDef) and node.name == "post"
    )
    wrapped_build_scope = False
    for node in ast.walk(post_fn):
        if isinstance(node, ast.Try):
            has_build_scope = any(
                isinstance(call, ast.Call)
                and isinstance(call.func, ast.Name)
                and call.func.id == "build_scope"
                for stmt in node.body
                for call in ast.walk(stmt)
            )
            catches_scope = any(
                isinstance(handler.type, ast.Name) and handler.type.id == "ScopeError"
                for handler in node.handlers
            )
            if has_build_scope and catches_scope:
                wrapped_build_scope = True
    assert wrapped_build_scope


def test_course_policy_allows_platform_worker_job_kinds():
    source = (REPO_ROOT / "dojo_plugin/agent_runtime/course_policy.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    selected = [
        node
        for node in tree.body
        if (isinstance(node, ast.Assign) and getattr(node.targets[0], "id", None) == "PLATFORM_WORKER_JOB_KINDS")
        or (isinstance(node, ast.ClassDef) and node.name == "WorkerUnavailable")
        or (isinstance(node, ast.FunctionDef) and node.name == "require_consumer")
    ]
    ns = {"configured": lambda: True, "valid": lambda _job: False}
    exec(compile(ast.Module(body=selected, type_ignores=[]), "course_policy.py", "exec"), ns)
    for kind in ("coursework.grade", "coding.review", "learning.solution_prefetch", "rainier.submit"):
        ns["require_consumer"](SimpleNamespace(kind=kind, payload={}), "teacherDshText")
    try:
        ns["require_consumer"](SimpleNamespace(kind="unknown.job", payload={}), "teacherDshText")
        raise AssertionError("expected WorkerUnavailable")
    except ns["WorkerUnavailable"]:
        pass


def test_course_assignment_generation_does_not_close_session_before_payload():
    source = (REPO_ROOT / "dojo_plugin/api/v1/coursework.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    cls = next(
        node
        for node in tree.body
        if isinstance(node, ast.ClassDef) and node.name == "CourseAssignmentGeneration"
    )
    post_fn = next(
        node
        for node in cls.body
        if isinstance(node, ast.FunctionDef) and node.name == "post"
    )
    segment = ast.get_source_segment(source, post_fn)
    assert "db.session.close()" not in segment


def test_teaching_workshop_mjs_validates_parent_and_gives_field_diagnostics():
    js = (REPO_ROOT / "services/deepseek-harness/teaching-workshop.mjs").read_text(encoding="utf-8")
    assert "function firstValidationError(" in js
    assert "function cinematicCopyError(" in js
    assert "cycle detected involving" in js
    assert "compileTeachingCinematic" in js
    assert "const maxAttempts = 4;" in js


def test_course_assignment_generation_rebinds_user_after_payload():
    source = (REPO_ROOT / "dojo_plugin/api/v1/coursework.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    cls = next(
        node
        for node in tree.body
        if isinstance(node, ast.ClassDef) and node.name == "CourseAssignmentGeneration"
    )
    post_fn = next(
        node
        for node in cls.body
        if isinstance(node, ast.FunctionDef) and node.name == "post"
    )
    segment = ast.get_source_segment(source, post_fn)
    assert "user_id = user.id" in segment
    assert "db.session.get(Users, user_id)" in segment


def test_rainier_usage_scope_uses_short_lived_engine_connection_not_orm_session():
    source = (REPO_ROOT / "dojo_plugin/rainier/__init__.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    fn = next(
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "usage_scope"
    )
    segment = ast.get_source_segment(source, fn)
    assert "db.engine.connect()" in segment
    assert ".query." not in segment
    assert "db.session" not in segment


def test_sync_grader_and_solution_ref_bound_total_timeout_under_nginx_limit():
    assess_src = (REPO_ROOT / "dojo_plugin/learning/assessment.py").read_text(encoding="utf-8")
    intel_src = (REPO_ROOT / "dojo_plugin/learning/intelligence.py").read_text(encoding="utf-8")
    assert "total_timeout_seconds=45" in assess_src
    assert 'reasoning_effort="max"' not in assess_src
    assert "total_timeout_seconds=35" in intel_src
    assert 'reasoning_effort="max"' not in intel_src





