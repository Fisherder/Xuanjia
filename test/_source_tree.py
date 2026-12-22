"""Helpers for tests that inspect source text or AST across split modules."""

import ast
import pathlib


ROOT = pathlib.Path(__file__).resolve().parents[1]

# Mapping from facade module path (relative to ROOT) to its ordered implementation submodules.
SPLIT_MODULES: dict[str, list[str]] = {
    "dojo_plugin/learning/simulation.py": [
        "dojo_plugin/learning/simulation_presets_catalog.py",
        "dojo_plugin/learning/simulation_presets_blueprints.py",
        "dojo_plugin/learning/simulation_core.py",
        "dojo_plugin/learning/simulation_engine.py",
        "dojo_plugin/learning/simulation_runtime.py",
        "dojo_plugin/learning/simulation_presets_scenarios.py",
        "dojo_plugin/learning/simulation_presets_domain.py",
    ],
    "dojo_plugin/agent_runtime/jobs.py": [
        "dojo_plugin/agent_runtime/jobs_common.py",
        "dojo_plugin/agent_runtime/jobs_views.py",
        "dojo_plugin/agent_runtime/jobs_payloads.py",
        "dojo_plugin/agent_runtime/jobs_queue.py",
        "dojo_plugin/agent_runtime/jobs_persistence.py",
        "dojo_plugin/agent_runtime/jobs_worker.py",
    ],
    "dojo_plugin/api/v1/learning.py": [
        "dojo_plugin/api/v1/learning_routes/_namespace.py",
        "dojo_plugin/api/v1/learning_routes/common.py",
        "dojo_plugin/api/v1/learning_routes/catalog.py",
        "dojo_plugin/api/v1/learning_routes/authoring.py",
        "dojo_plugin/api/v1/learning_routes/student_and_tutor.py",
    ],
    "dojo_plugin/learning/authoring.py": [
        "dojo_plugin/learning/authoring_specs.py",
        "dojo_plugin/learning/authoring_contracts.py",
        "dojo_plugin/learning/authoring_static_checks.py",
        "dojo_plugin/learning/authoring_diagnostics.py",
        "dojo_plugin/learning/authoring_build.py",
        "dojo_plugin/learning/authoring_closures.py",
        "dojo_plugin/learning/authoring_repair.py",
        "dojo_plugin/learning/authoring_drafts.py",
        "dojo_plugin/learning/authoring_validation.py",
        "dojo_plugin/learning/authoring_publish.py",
    ],
    "dojo_plugin/api/v1/teaching.py": [
        "dojo_plugin/api/v1/teaching_routes/_namespace.py",
        "dojo_plugin/api/v1/teaching_routes/helpers_attachments.py",
        "dojo_plugin/api/v1/teaching_routes/helpers_core.py",
        "dojo_plugin/api/v1/teaching_routes/helpers_context.py",
        "dojo_plugin/api/v1/teaching_routes/helpers_dashboard.py",
        "dojo_plugin/api/v1/teaching_routes/dashboard.py",
        "dojo_plugin/api/v1/teaching_routes/courses.py",
        "dojo_plugin/api/v1/teaching_routes/skills_and_threads.py",
        "dojo_plugin/api/v1/teaching_routes/thread_options.py",
        "dojo_plugin/api/v1/teaching_routes/teacher_tools.py",
        "dojo_plugin/api/v1/teaching_routes/thread_messages.py",
        "dojo_plugin/api/v1/teaching_routes/candidates.py",
        "dojo_plugin/api/v1/teaching_routes/artifacts.py",
        "dojo_plugin/api/v1/teaching_routes/jobs_and_actions.py",
        "dojo_plugin/api/v1/teaching_routes/materials.py",
        "dojo_plugin/api/v1/teaching_routes/insights_and_self_learning.py",
        "dojo_plugin/api/v1/teaching_routes/runtime_host.py",
        "dojo_plugin/api/v1/teaching_routes/runtime_client.py",
    ],
}


def iter_module_tree_paths(rel_path: str, *, include_facade: bool = True) -> list[pathlib.Path]:
    """Return concrete filesystem paths backing *rel_path*."""

    submodules = SPLIT_MODULES.get(rel_path, [])
    paths: list[pathlib.Path] = []
    if include_facade or not submodules:
        facade = ROOT / rel_path
        if facade.exists():
            paths.append(facade)
    for sub in submodules:
        sub_path = ROOT / sub
        if sub_path.exists():
            paths.append(sub_path)
    return paths


def read_module_tree(rel_path: str, *, encoding: str = "utf-8") -> str:
    """Read combined source text for *rel_path* and all its split submodules."""

    parts = [path.read_text(encoding=encoding) for path in iter_module_tree_paths(rel_path, include_facade=True)]
    return "\n\n".join(parts)


def parse_module_tree(
    rel_path: str,
    *,
    include_facade: bool = False,
    strip_imports: bool = False,
) -> ast.Module:
    """Parse *rel_path* and its split submodules into one combined AST Module."""

    body: list[ast.stmt] = []
    for path in iter_module_tree_paths(rel_path, include_facade=include_facade):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in tree.body:
            if strip_imports and isinstance(node, (ast.Import, ast.ImportFrom)):
                continue
            body.append(node)
    return ast.fix_missing_locations(ast.Module(body=body, type_ignores=[]))


def get_definition_source(rel_path: str, name: str, *, encoding: str = "utf-8") -> str:
    """Return the exact original source text of top-level definition *name* across *rel_path*."""

    for path in iter_module_tree_paths(rel_path, include_facade=False):
        source = path.read_text(encoding=encoding)
        tree = ast.parse(source, filename=str(path))
        for node in tree.body:
            if getattr(node, "name", None) == name:
                segment = ast.get_source_segment(source, node)
                if segment is not None:
                    return segment
    raise LookupError(f"{name!r} not found in module tree {rel_path!r}")
