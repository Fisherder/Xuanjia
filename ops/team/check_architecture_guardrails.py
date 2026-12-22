#!/usr/bin/env python3
"""Enforce file-size ratchets, relative-import integrity, retired surface removal, and DSH boundaries."""

import ast
import json
from pathlib import Path
import re
import sys


ROOT = Path(__file__).resolve().parents[2]
RATCHET_PATH = Path(__file__).with_name("file-size-ratchet.json")

RETIRED_RUNTIME_ROOTS = (
    "dojo_plugin",
    "dojo_theme",
    "services/deepseek-harness",
    "services/agent-runtime/app",
    "services/agent-runtime/lib",
    "services/agent-runtime/components",
)
RETIRED_PATTERNS = (
    re.compile(r"ordinary-classroom-contract"),
    re.compile(r"js/dojo/teaching-agent\.js"),
    re.compile(r"css/teaching-agent\.css"),
    re.compile(r"dojo_plugin\.utils\.(?:belts|discord)"),
    re.compile(r"from\s+\.*utils\.(?:belts|discord)\b"),
    re.compile(r"/pbl/v2/"),
    re.compile(r"live-classroom"),
)
DSH_ENDPOINT_PATTERN = re.compile(r"/v1/(?:profile-turn|plugins)\b")


def check_file_size_ratchet(repo_root: Path = ROOT, config_path: Path = RATCHET_PATH) -> list[str]:
    cfg = json.loads(config_path.read_text(encoding="utf-8"))
    max_lines = int(cfg["maxLines"])
    extensions = set(cfg["extensions"])
    exceptions = {str(k): int(v) for k, v in (cfg.get("exceptions") or {}).items()}
    failures: list[str] = []
    seen_exceptions: set[str] = set()

    for root_rel in cfg["roots"]:
        base = repo_root / root_rel
        if not base.exists():
            continue
        for path in sorted(base.rglob("*")):
            if any(part in {"__pycache__", "node_modules", ".next", ".next-verify"} for part in path.parts):
                continue
            if not path.is_file() or path.suffix not in extensions:
                continue
            rel = path.relative_to(repo_root).as_posix()
            line_count = len(path.read_text(encoding="utf-8").splitlines())
            if rel in exceptions:
                seen_exceptions.add(rel)
                limit = exceptions[rel]
                if line_count > limit:
                    failures.append(f"file-size ratchet regressed for {rel}: {line_count} > {limit} lines")
            elif line_count > max_lines:
                failures.append(f"file exceeds {max_lines}-line ceiling: {rel} ({line_count} lines)")

    for rel in sorted(set(exceptions) - seen_exceptions):
        failures.append(f"stale file-size ratchet exception does not exist: {rel}")
    return failures


def check_relative_imports(plugin_root: Path) -> list[str]:
    failures: list[str] = []
    if not plugin_root.exists():
        return failures
    resolved_root = plugin_root.resolve()
    for path in sorted(resolved_root.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        pkg_dir = path.parent
        for node in ast.walk(tree):
            if not (isinstance(node, ast.ImportFrom) and node.level >= 1):
                continue
            base = pkg_dir
            for _ in range(node.level - 1):
                base = base.parent
            if base == resolved_root.parent and (node.module or "").startswith("dojo_plugin"):
                base = resolved_root.parent
            elif not str(base).startswith(str(resolved_root)):
                failures.append(
                    f"relative import escapes dojo_plugin at {path.relative_to(resolved_root.parent)}:{node.lineno}"
                )
                continue
            target = base
            if node.module:
                for part in node.module.split("."):
                    target = target / part
                if target.with_suffix(".py").is_file() or (target / "__init__.py").is_file():
                    continue
                if target.is_dir() and all(
                    (target / alias.name).with_suffix(".py").is_file()
                    or (target / alias.name / "__init__.py").is_file()
                    for alias in node.names
                ):
                    continue
                failures.append(
                    f"unresolved relative import at {path.relative_to(resolved_root.parent)}:{node.lineno}: {ast.unparse(node)}"
                )
            else:
                for alias in node.names:
                    cand = target / alias.name
                    if not (
                        cand.with_suffix(".py").is_file()
                        or (cand / "__init__.py").is_file()
                        or (target / "__init__.py").is_file()
                    ):
                        failures.append(
                            f"unresolved relative import at {path.relative_to(resolved_root.parent)}:{node.lineno}: {ast.unparse(node)}"
                        )
    return failures


def check_retired_references(repo_root: Path = ROOT) -> list[str]:
    failures: list[str] = []
    exts = {".py", ".ts", ".tsx", ".mjs", ".js", ".css", ".html"}
    for root_rel in RETIRED_RUNTIME_ROOTS:
        base = repo_root / root_rel
        if not base.exists():
            continue
        for path in sorted(base.rglob("*")):
            if any(part in {"__pycache__", "node_modules", ".next", ".next-verify"} for part in path.parts):
                continue
            if not path.is_file() or path.suffix not in exts:
                continue
            text = path.read_text(encoding="utf-8")
            rel = path.relative_to(repo_root).as_posix()
            for pattern in RETIRED_PATTERNS:
                if pattern.search(text):
                    failures.append(f"retired runtime reference ({pattern.pattern}) found in {rel}")
    return failures


def check_dsh_transport_boundary(repo_root: Path = ROOT) -> list[str]:
    failures: list[str] = []
    plugin_root = repo_root / "dojo_plugin"
    if not plugin_root.exists():
        return failures
    allowed = "dojo_plugin/agent_runtime/dsh_client.py"
    for path in sorted(plugin_root.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        rel = path.relative_to(repo_root).as_posix()
        if rel == allowed:
            continue
        text = path.read_text(encoding="utf-8")
        if DSH_ENDPOINT_PATTERN.search(text):
            failures.append(f"direct DSH endpoint path outside dsh_client.py in {rel}")
    return failures


def run_all(repo_root: Path = ROOT, config_path: Path = RATCHET_PATH) -> list[str]:
    return [
        *check_file_size_ratchet(repo_root, config_path),
        *check_relative_imports(repo_root / "dojo_plugin"),
        *check_retired_references(repo_root),
        *check_dsh_transport_boundary(repo_root),
    ]


def main() -> int:
    failures = run_all()
    print(
        json.dumps(
            {"status": "FAIL" if failures else "PASS", "failures": failures},
            ensure_ascii=False,
        )
    )
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
