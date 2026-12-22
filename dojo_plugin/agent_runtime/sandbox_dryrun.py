"""Four-stage zero-egress sandbox dry-run verification engine for teaching artifacts."""

from __future__ import annotations

import ast
import datetime
import io
import json
import logging
import os
import pathlib
import re
import secrets
import tarfile
import threading
import time

from CTFd.models import Users, db

from .. import authoring_standards
from ..models import (
    DojoChallenges,
    Dojos,
    LearningDrafts,
    TeachingArtifactRevisions,
    TeachingArtifacts,
)

logger = logging.getLogger(__name__)

DRYRUN_LEASE_SET_KEY = "workspace:sandbox-dryrun:leases"
DRYRUN_TEACHER_KEY_PREFIX = "workspace:sandbox-dryrun:teacher:"
DEFAULT_MAX_CONCURRENCY = 4
DEFAULT_LEASE_TTL_SECONDS = 150
DEFAULT_CONTAINER_TTL_SECONDS = 120
DEFAULT_EXEC_TIMEOUT_SECONDS = 45
MAX_LOG_BYTES = 16384
RESERVED_CHALLENGE_FILES = frozenset({
    ".init",
    "check",
    "check-server.py",
    "runtime-launcher.py",
})
FORBIDDEN_DOCKER_LABELS = frozenset({"dojo.dojo_id", "dojo.user_id"})
HARDCODED_FLAG_RE = re.compile(r"pwn\.college\{[^}\s]{2,128}\}", re.IGNORECASE)
FORBIDDEN_CMD_PATTERNS = (
    re.compile(r"\b(?:curl|wget|nc|ncat|ssh|scp|git\s+clone|pip\s+install|apt-get)\b", re.IGNORECASE),
    re.compile(r"/var/run/docker\.sock", re.IGNORECASE),
    re.compile(r"\bdocker\b\s+(?:run|exec|cp|ps|rm)\b", re.IGNORECASE),
)

_LOCAL_LEASE_LOCK = threading.Lock()
_LOCAL_GLOBAL_LEASES: dict[str, float] = {}
_LOCAL_TEACHER_LEASES: dict[str, tuple[str, float]] = {}


def _now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def _dryrun_enabled() -> bool:
    raw = str(os.environ.get("DOJO_SANDBOX_DRYRUN_ENABLED", "true")).strip().lower()
    return raw not in {"0", "false", "no", "off"}


def _max_concurrency() -> int:
    try:
        value = int(os.environ.get("DOJO_SANDBOX_DRYRUN_CONCURRENCY", str(DEFAULT_MAX_CONCURRENCY)))
    except (TypeError, ValueError):
        return DEFAULT_MAX_CONCURRENCY
    return max(1, min(16, value))


def _emit_verify_event(thread_id: str | None, event_type: str, payload: dict, *, run_id: str | None = None):
    if not thread_id:
        return
    try:
        from . import stream_bus

        stream_bus.publish_stream_event(
            thread_id,
            event_type,
            payload,
            run_id=run_id,
        )
    except Exception:
        logger.debug("Could not publish %s event for thread %s", event_type, thread_id, exc_info=True)


def _extract_spec(artifact, revision) -> dict:
    content = getattr(revision, "content", None)
    if not isinstance(content, dict):
        content = {}
    if isinstance(content.get("spec"), dict):
        spec = dict(content["spec"])
    elif isinstance(content.get("package"), dict):
        spec = dict(content["package"])
    else:
        spec = dict(content)
    if "starterFiles" not in spec and isinstance(content.get("starterFiles"), list):
        spec["starterFiles"] = content["starterFiles"]
    if "privateSolution" not in spec and isinstance(content.get("privateSolution"), dict):
        spec["privateSolution"] = content["privateSolution"]
    if "runtimeContract" not in spec and isinstance(content.get("runtimeContract"), dict):
        spec["runtimeContract"] = content["runtimeContract"]
    if "oracleContract" not in spec and isinstance(content.get("oracleContract"), dict):
        spec["oracleContract"] = content["oracleContract"]
    if "name" not in spec and getattr(artifact, "title", None):
        spec["name"] = artifact.title
    return spec


def _question_type_for_artifact(artifact, spec: dict) -> str:
    artifact_type = str(getattr(artifact, "artifact_type", "") or "").strip().lower()
    if artifact_type in {"simulation", "attack-defense-scene"}:
        return "simulation"
    if artifact_type in {"quiz", "assessment"}:
        return "quiz"
    mode = str(spec.get("exerciseMode") or spec.get("mode") or "").strip().upper()
    if mode in {"CONTAINER", "CODING", "GENERATE_CUSTOM"} or spec.get("starterFiles"):
        return "coding"
    if artifact_type in {"question-set", "challenge", "practice"}:
        return "practice"
    return "general"


def _normalize_starter_files(spec: dict) -> list[dict]:
    raw_files = spec.get("starterFiles")
    if isinstance(raw_files, dict):
        return [
            {"path": str(path), "content": str(body)}
            for path, body in raw_files.items()
        ]
    if not isinstance(raw_files, list):
        return []
    files = []
    for item in raw_files:
        if isinstance(item, dict) and item.get("path"):
            files.append(
                {
                    "path": str(item.get("path")),
                    "content": str(item.get("content") or ""),
                    "executable": bool(item.get("executable")),
                }
            )
    return files


def _command_policy_violation(command: str) -> str | None:
    text = str(command or "").strip()
    if not text:
        return "Verification command is empty"
    if len(text) > 4096:
        return "Verification command exceeds maximum length"
    for pattern in FORBIDDEN_CMD_PATTERNS:
        if pattern.search(text):
            return f"Command violates zero-egress sandbox policy: {pattern.pattern}"
    return None


def _redact_and_truncate(text: str, secret_flag: str | None) -> str:
    cleaned = str(text or "")
    if secret_flag:
        cleaned = cleaned.replace(secret_flag, "[REDACTED_DRYRUN_FLAG]")
    encoded = cleaned.encode("utf-8", errors="replace")
    if len(encoded) > MAX_LOG_BYTES:
        return encoded[:MAX_LOG_BYTES].decode("utf-8", errors="ignore") + "\n...[truncated]"
    return cleaned


def run_stage1_standards(artifact, spec: dict, *, dojo_id: int | None = None, draft_id: str | None = None) -> dict:
    findings = []
    resolved_dojo_id = dojo_id if dojo_id is not None else getattr(artifact, "dojo_id", None)
    qtype = _question_type_for_artifact(artifact, spec)
    provenance_data = None
    try:
        bundle = authoring_standards.resolve(course_id=resolved_dojo_id, question_type=qtype)
        provenance_data = authoring_standards.provenance(bundle)
        spec_checks = authoring_standards.validate_spec(spec, bundle)
        for idx, item in enumerate(spec_checks or [], 1):
            if isinstance(item, dict):
                if str(item.get("status") or "").upper() == "PASS":
                    continue
                findings.append(
                    {
                        "id": str(item.get("id") or f"std-spec-{idx}"),
                        "severity": "HIGH",
                        "stage": "STAGE1_STANDARDS",
                        "message": str(item.get("message") or ""),
                    }
                )
            elif item:
                findings.append(
                    {
                        "id": f"std-spec-{idx}",
                        "severity": "HIGH",
                        "stage": "STAGE1_STANDARDS",
                        "message": str(item),
                    }
                )
    except Exception as exc:
        findings.append(
            {
                "id": "std-resolve-error",
                "severity": "CRITICAL",
                "stage": "STAGE1_STANDARDS",
                "message": f"出题规范加载失败：{exc}",
            }
        )

    workspace_slug = str(
        spec.get("workspaceDir")
        or spec.get("workspace")
        or spec.get("slug")
        or spec.get("challengeId")
        or ""
    ).strip()
    if workspace_slug and resolved_dojo_id is not None:
        try:
            existing_challenge = DojoChallenges.query.filter_by(
                dojo_id=resolved_dojo_id, id=workspace_slug
            ).first()
            if existing_challenge is not None:
                findings.append(
                    {
                        "id": "standard-workspace-unique",
                        "severity": "CRITICAL",
                        "stage": "STAGE1_STANDARDS",
                        "message": f"工作目录/题目标识 `{workspace_slug}` 与课程已有题目冲突。",
                    }
                )
            active_drafts = LearningDrafts.query.filter_by(dojo_id=resolved_dojo_id).all()
            for row in active_drafts:
                if draft_id and str(row.id) == str(draft_id):
                    continue
                if str(getattr(row, "status", "") or "").upper() == "PUBLISHED":
                    continue
                other_spec = row.spec if isinstance(row.spec, dict) else {}
                other_slug = str(
                    other_spec.get("workspaceDir")
                    or other_spec.get("workspace")
                    or other_spec.get("slug")
                    or ""
                ).strip()
                if other_slug and other_slug == workspace_slug:
                    findings.append(
                        {
                            "id": "standard-workspace-unique-draft",
                            "severity": "HIGH",
                            "stage": "STAGE1_STANDARDS",
                            "message": f"工作目录 `{workspace_slug}` 与草稿 `{row.id}` 冲突。",
                        }
                    )
                    break
        except Exception:
            logger.debug("Workspace uniqueness DB check skipped outside app context", exc_info=True)

    has_blocker = any(item.get("severity") in {"CRITICAL", "HIGH"} for item in findings)
    return {
        "stage": "stage1_standards",
        "status": "BLOCK" if has_blocker else "PASS",
        "questionType": qtype,
        "provenance": provenance_data,
        "findings": findings,
    }


def run_stage2_static_checks(spec: dict, *, constraints: dict | None = None) -> dict:
    findings = []
    starter_files = _normalize_starter_files(spec)

    for entry in starter_files:
        raw_path = entry["path"]
        body = entry["content"]
        pure = pathlib.PurePosixPath(raw_path.replace("\\", "/"))
        if "\x00" in raw_path or pure.is_absolute() or ".." in pure.parts or not pure.parts:
            findings.append(
                {
                    "id": "static-path-traversal",
                    "severity": "CRITICAL",
                    "stage": "STAGE2_STATIC_AST",
                    "path": raw_path,
                    "message": f"不安全的初始文件路径：{raw_path}",
                }
            )
            continue
        if pure.name in RESERVED_CHALLENGE_FILES and len(pure.parts) == 1:
            findings.append(
                {
                    "id": "static-reserved-file",
                    "severity": "CRITICAL",
                    "stage": "STAGE2_STATIC_AST",
                    "path": raw_path,
                    "message": f"初始文件禁止覆盖平台保留文件 `{pure.name}`。",
                }
            )
        if HARDCODED_FLAG_RE.search(body):
            findings.append(
                {
                    "id": "static-hardcoded-flag",
                    "severity": "CRITICAL",
                    "stage": "STAGE2_STATIC_AST",
                    "path": raw_path,
                    "message": f"学生可见文件 `{raw_path}` 包含硬编码 Flag。",
                }
            )
        if pure.suffix.lower() == ".py":
            try:
                tree = ast.parse(body, filename=raw_path)
            except SyntaxError as exc:
                findings.append(
                    {
                        "id": "static-python-syntax",
                        "severity": "HIGH",
                        "stage": "STAGE2_STATIC_AST",
                        "path": raw_path,
                        "message": f"Python 语法错误 `{raw_path}` 第 {exc.lineno or 0} 行：{exc.msg}",
                    }
                )
            else:
                for node in ast.walk(tree):
                    if isinstance(node, ast.Constant) and isinstance(node.value, str):
                        if node.value.strip() == "/flag":
                            findings.append(
                                {
                                    "id": "static-flag-read",
                                    "severity": "CRITICAL",
                                    "stage": "STAGE2_STATIC_AST",
                                    "path": raw_path,
                                    "message": f"学生可见代码 `{raw_path}` 直接引用 `/flag`。",
                                }
                            )
                            break

    try:
        from ..learning.authoring_static_checks import _deterministic_preflight_findings

        preflight = _deterministic_preflight_findings(spec, constraints=constraints)
        for item in preflight or []:
            if isinstance(item, dict):
                findings.append(
                    {
                        "id": str(item.get("id") or "preflight"),
                        "severity": str(item.get("severity") or "HIGH").upper(),
                        "stage": "STAGE2_STATIC_AST",
                        "message": str(item.get("message") or ""),
                        "recommendation": item.get("recommendation"),
                    }
                )
    except Exception:
        logger.debug("Deterministic preflight skipped or unavailable in isolated mode", exc_info=True)

    has_blocker = any(item.get("severity") in {"CRITICAL", "HIGH"} for item in findings)
    return {
        "stage": "stage2_static_ast",
        "status": "BLOCK" if has_blocker else ("WARN" if findings else "PASS"),
        "findings": findings,
    }


def _build_dryrun_labels(owner_id: int, artifact_id: str | None, expires_at: int) -> dict[str, str]:
    # Never attach dojo.dojo_id or dojo.user_id: prevents polluting student
    # workspace counters, kill-switch hooks, and 6-hour student volume sweepers.
    labels = {
        "dojo.mode": "sandbox_dryrun",
        "dojo.owner_id": str(int(owner_id)),
        "dojo.expires_at": str(int(expires_at)),
    }
    if artifact_id:
        labels["dojo.artifact_id"] = str(artifact_id)[:64]
    assert not (FORBIDDEN_DOCKER_LABELS & set(labels.keys()))
    return labels


def _resolve_redis_client(redis_client_factory=None):
    if callable(redis_client_factory):
        return redis_client_factory()
    url = os.environ.get("REDIS_URL")
    if not url:
        return None
    try:
        import redis

        client = redis.from_url(url, decode_responses=True, socket_connect_timeout=2, socket_timeout=2)
        client.ping()
        return client
    except Exception:
        return None


def _acquire_dryrun_lease(owner_id: int, lease_id: str, *, redis_client=None, ttl_seconds: int = DEFAULT_LEASE_TTL_SECONDS) -> tuple[bool, str | None]:
    max_global = _max_concurrency()
    teacher_key = f"{DRYRUN_TEACHER_KEY_PREFIX}{owner_id}"
    now = time.time()
    if redis_client is not None:
        try:
            if not redis_client.set(teacher_key, lease_id, nx=True, ex=ttl_seconds):
                return False, "当前教师已有正在执行的沙箱验题任务，请等待其完成后再试。"
            active_members = redis_client.smembers(DRYRUN_LEASE_SET_KEY) or set()
            live_count = 0
            for member in active_members:
                if isinstance(member, bytes):
                    member = member.decode("utf-8", errors="ignore")
                if ":" in member:
                    try:
                        exp = float(member.rsplit(":", 1)[1])
                        if exp < now:
                            redis_client.srem(DRYRUN_LEASE_SET_KEY, member)
                            continue
                    except ValueError:
                        pass
                live_count += 1
            if live_count >= max_global:
                redis_client.delete(teacher_key)
                return False, f"沙箱验题并发池已满（上限 {max_global}），请稍后重试。"
            token = f"{lease_id}:{int(now + ttl_seconds)}"
            redis_client.sadd(DRYRUN_LEASE_SET_KEY, token)
            redis_client.expire(DRYRUN_LEASE_SET_KEY, ttl_seconds + 30)
            return True, token
        except Exception as exc:
            logger.warning("Redis dry-run lease error, falling back to local lease pool: %s", exc)

    with _LOCAL_LEASE_LOCK:
        expired_keys = [key for key, exp in _LOCAL_GLOBAL_LEASES.items() if exp < now]
        for key in expired_keys:
            _LOCAL_GLOBAL_LEASES.pop(key, None)
        expired_teachers = [key for key, (_, exp) in _LOCAL_TEACHER_LEASES.items() if exp < now]
        for key in expired_teachers:
            _LOCAL_TEACHER_LEASES.pop(key, None)
        if teacher_key in _LOCAL_TEACHER_LEASES:
            return False, "当前教师已有正在执行的沙箱验题任务，请等待其完成后再试。"
        if len(_LOCAL_GLOBAL_LEASES) >= max_global:
            return False, f"沙箱验题并发池已满（上限 {max_global}），请稍后重试。"
        expires = now + ttl_seconds
        token = f"{lease_id}:{int(expires)}"
        _LOCAL_GLOBAL_LEASES[token] = expires
        _LOCAL_TEACHER_LEASES[teacher_key] = (token, expires)
        return True, token


def _release_dryrun_lease(owner_id: int, lease_token: str | None, *, redis_client=None):
    teacher_key = f"{DRYRUN_TEACHER_KEY_PREFIX}{owner_id}"
    if redis_client is not None:
        try:
            if lease_token:
                redis_client.srem(DRYRUN_LEASE_SET_KEY, lease_token)
            redis_client.delete(teacher_key)
        except Exception:
            pass
    with _LOCAL_LEASE_LOCK:
        if lease_token:
            _LOCAL_GLOBAL_LEASES.pop(lease_token, None)
        _LOCAL_TEACHER_LEASES.pop(teacher_key, None)


def _connect_docker_client(docker_client_factory=None):
    if callable(docker_client_factory):
        return docker_client_factory()
    try:
        import docker
    except ImportError:
        return None
    urls = []
    nodes_path = pathlib.Path("/var/workspace_nodes.json")
    if nodes_path.is_file():
        try:
            data = json.loads(nodes_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                urls.extend(f"tcp://192.168.42.{int(node_id) + 1}:2375" for node_id in data)
        except (OSError, ValueError):
            pass
    env_url = os.environ.get("DOJO_SANDBOX_DOCKER_URL") or os.environ.get("DOCKER_HOST")
    if env_url:
        urls.insert(0, env_url)
    urls.append("unix:///var/run/docker.sock")
    for url in urls:
        try:
            client = docker.DockerClient(base_url=url, timeout=10)
            client.ping()
            return client
        except Exception:
            continue
    return None


def _reap_expired_dryrun_containers(docker_client, now_epoch: int):
    try:
        containers = docker_client.containers.list(
            all=True,
            filters={"label": "dojo.mode=sandbox_dryrun"},
            ignore_removed=True,
        )
    except Exception:
        return 0
    reaped = 0
    for container in containers or []:
        labels = getattr(container, "labels", None) or {}
        raw_exp = labels.get("dojo.expires_at")
        expired = False
        if raw_exp is not None:
            try:
                expired = int(float(str(raw_exp).strip())) < now_epoch
            except ValueError:
                expired = False
        if expired:
            try:
                container.remove(force=True)
                reaped += 1
            except Exception:
                pass
    return reaped


def _archive_starter_files(starter_files: list[dict], *, checker_script: str | None = None) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as archive:
        for entry in starter_files:
            rel = str(entry["path"]).lstrip("/")
            raw = str(entry.get("content") or "").encode("utf-8")
            info = tarfile.TarInfo(name=rel)
            info.size = len(raw)
            info.mode = 0o755 if entry.get("executable") else 0o644
            info.uid = 1000
            info.gid = 1000
            archive.addfile(info, io.BytesIO(raw))
        if checker_script:
            raw = checker_script.encode("utf-8")
            info = tarfile.TarInfo(name="check")
            info.size = len(raw)
            info.mode = 0o755
            info.uid = 0
            info.gid = 0
            archive.addfile(info, io.BytesIO(raw))
    return buf.getvalue()


def _extract_exec_result(raw_result) -> tuple[int, str]:
    if isinstance(raw_result, tuple) and len(raw_result) == 2:
        code, output = raw_result
    else:
        code = getattr(raw_result, "exit_code", 1)
        output = getattr(raw_result, "output", b"")
    if isinstance(output, bytes):
        text = output.decode("utf-8", errors="replace")
    else:
        text = str(output or "")
    return int(code if code is not None else 1), text


def _solve_command_for_spec(spec: dict) -> str:
    private_solution = spec.get("privateSolution") if isinstance(spec.get("privateSolution"), dict) else {}
    for key in ("command", "verifyCommand", "script"):
        val = private_solution.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    steps = private_solution.get("steps")
    if isinstance(steps, list):
        cmds = []
        for step in steps:
            if isinstance(step, dict) and isinstance(step.get("command"), str) and step["command"].strip():
                cmds.append(step["command"].strip())
            elif isinstance(step, str) and step.strip().startswith(("$ ", "make ", "python3 ", "/challenge/")):
                cmds.append(step.strip().removeprefix("$ "))
        if cmds:
            return " && ".join(cmds)
    return "if [ -f /challenge/Makefile ]; then make -C /challenge check && make -C /challenge submit; elif [ -x /challenge/check ]; then /challenge/check; else exit 0; fi"


def _negative_command_for_spec(spec: dict) -> str:
    return (
        "if [ -x /challenge/check ]; then /challenge/check; "
        "elif [ -f /challenge/Makefile ]; then make -C /challenge submit; "
        "else exit 1; fi"
    )


def _runtime_limits(spec: dict) -> dict:
    profile_name = str(spec.get("runtimeEnvironment") or spec.get("runtime") or "linux").strip().lower()
    mem_limit = "1g"
    nano_cpus = 2_000_000_000
    runtime_name = None
    if any(token in profile_name for token in ("windows2000", "win2000", "w2k")):
        mem_limit = "2g"
    elif any(token in profile_name for token in ("kata", "kernel", "pwn-vm", "windows")):
        mem_limit = "6g"
        runtime_name = os.environ.get("DOJO_SANDBOX_KATA_RUNTIME") or None
    elif any(token in profile_name for token in ("web", "node", "java", "dev", "rust")):
        mem_limit = "2g"
    image = str(
        spec.get("image")
        or os.environ.get("DOJO_SANDBOX_DRYRUN_IMAGE")
        or "pwncollege/challenge-simple:latest"
    ).strip()
    return {
        "image": image,
        "mem_limit": mem_limit,
        "nano_cpus": nano_cpus,
        "pids_limit": 256,
        "runtime": runtime_name,
    }


def run_sandbox_dryrun(
    artifact,
    revision,
    *,
    user,
    dojo=None,
    thread_id: str | None = None,
    job_id: str | None = None,
    draft_id: str | None = None,
    constraints: dict | None = None,
    docker_client_factory=None,
    redis_client_factory=None,
    persist: bool = True,
) -> dict:
    started_at = time.monotonic()
    spec = _extract_spec(artifact, revision)
    dojo_id = getattr(dojo, "dojo_id", None) if dojo is not None else getattr(artifact, "dojo_id", None)
    artifact_id = getattr(artifact, "id", None)
    revision_num = getattr(revision, "revision", None)
    owner_id = int(getattr(user, "id", 0) or 0)

    stage1 = run_stage1_standards(artifact, spec, dojo_id=dojo_id, draft_id=draft_id)
    stage2 = run_stage2_static_checks(spec, constraints=constraints)
    lint_report = {
        "verifiedAt": _now_iso(),
        "artifactId": artifact_id,
        "revision": revision_num,
        "status": "BLOCK" if (stage1["status"] == "BLOCK" or stage2["status"] == "BLOCK") else "PASS",
        "stage1": stage1,
        "stage2": stage2,
    }
    _emit_verify_event(
        thread_id,
        "verify.lint",
        {
            "artifactId": artifact_id,
            "revision": revision_num,
            "status": lint_report["status"],
            "findingCount": len(stage1["findings"]) + len(stage2["findings"]),
            "lintReport": lint_report,
        },
        run_id=job_id,
    )

    stage3 = {
        "stage": "stage3_sandbox_positive",
        "status": "SKIPPED",
        "environmentStatus": "SKIPPED",
    }
    stage4 = {
        "stage": "stage4_negative_anti_cheat",
        "status": "SKIPPED",
    }
    overall_status = "BLOCK"
    environment_status = "STATIC_BLOCKED"

    if lint_report["status"] == "PASS":
        if not _dryrun_enabled():
            environment_status = "DISABLED"
            overall_status = "STATIC_ONLY"
            stage3 = {
                "stage": "stage3_sandbox_positive",
                "status": "SKIPPED",
                "environmentStatus": "DISABLED",
                "message": "DOJO_SANDBOX_DRYRUN_ENABLED=false，已完成规范与静态 AST 门禁检查。",
            }
            stage4 = {
                "stage": "stage4_negative_anti_cheat",
                "status": "SKIPPED",
                "message": "动态沙箱未启用，跳过负例防恒过验证。",
            }
        else:
            solve_cmd = _solve_command_for_spec(spec)
            cmd_error = _command_policy_violation(solve_cmd)
            if cmd_error:
                overall_status = "BLOCK"
                environment_status = "POLICY_REJECTED"
                stage3 = {
                    "stage": "stage3_sandbox_positive",
                    "status": "FAIL",
                    "environmentStatus": "POLICY_REJECTED",
                    "message": cmd_error,
                }
            else:
                redis_client = _resolve_redis_client(redis_client_factory)
                lease_id = f"dryrun_{owner_id}_{secrets.token_hex(6)}"
                acquired, lease_token_or_err = _acquire_dryrun_lease(
                    owner_id,
                    lease_id,
                    redis_client=redis_client,
                )
                if not acquired:
                    overall_status = "LEASE_BUSY"
                    environment_status = "CONCURRENCY_LIMIT"
                    stage3 = {
                        "stage": "stage3_sandbox_positive",
                        "status": "FAIL",
                        "environmentStatus": "CONCURRENCY_LIMIT",
                        "message": lease_token_or_err,
                    }
                else:
                    lease_token = lease_token_or_err
                    docker_client = None
                    container = None
                    try:
                        docker_client = _connect_docker_client(docker_client_factory)
                        if docker_client is None:
                            overall_status = "ENVIRONMENT_UNAVAILABLE"
                            environment_status = "DOCKER_UNREACHABLE"
                            stage3 = {
                                "stage": "stage3_sandbox_positive",
                                "status": "SKIPPED",
                                "environmentStatus": "DOCKER_UNREACHABLE",
                                "message": "当前开发/测试环境无法连接 Workspace Docker 守护进程，已完成 Stage 1-2 静态门禁。",
                            }
                            stage4 = {
                                "stage": "stage4_negative_anti_cheat",
                                "status": "SKIPPED",
                                "message": "Workspace Docker 不可达，跳过动态负例探测。",
                            }
                        else:
                            now_epoch = int(time.time())
                            reaped = _reap_expired_dryrun_containers(docker_client, now_epoch)
                            limits = _runtime_limits(spec)
                            expires_at = now_epoch + DEFAULT_CONTAINER_TTL_SECONDS
                            labels = _build_dryrun_labels(owner_id, artifact_id, expires_at)
                            container_name = f"dryrun_{owner_id}_{secrets.token_hex(4)}"
                            create_kwargs = {
                                "image": limits["image"],
                                "name": container_name,
                                "command": ["sleep", str(DEFAULT_CONTAINER_TTL_SECONDS)],
                                "detach": True,
                                "network_mode": "none",
                                "mem_limit": limits["mem_limit"],
                                "nano_cpus": limits["nano_cpus"],
                                "pids_limit": limits["pids_limit"],
                                "labels": labels,
                                "user": "0",
                            }
                            if limits["runtime"]:
                                create_kwargs["runtime"] = limits["runtime"]
                            container = docker_client.containers.run(**create_kwargs)

                            ephemeral_flag = f"pwn.college{{dryrun_{secrets.token_hex(16)}}}"
                            setup_code, setup_out = _extract_exec_result(
                                container.exec_run(
                                    [
                                        "sh",
                                        "-c",
                                        "mkdir -p /challenge && chmod 755 /challenge && "
                                        f"printf '%s\\n' '{ephemeral_flag}' > /flag && "
                                        "chown 0:0 /flag && chmod 0400 /flag",
                                    ],
                                    user="0",
                                )
                            )
                            starter_files = _normalize_starter_files(spec)
                            checker_script = (
                                spec.get("checkerScript")
                                if isinstance(spec.get("checkerScript"), str)
                                else None
                            )
                            if starter_files or checker_script:
                                tar_bytes = _archive_starter_files(starter_files, checker_script=checker_script)
                                put_archive = getattr(container, "put_archive", None)
                                if callable(put_archive):
                                    put_archive("/challenge", tar_bytes)

                            perm_code, perm_out = _extract_exec_result(
                                container.exec_run(["sh", "-c", "cat /flag"], user="1000")
                            )
                            flag_isolated = (perm_code != 0) and (ephemeral_flag not in perm_out)

                            pos_code, pos_out = _extract_exec_result(
                                container.exec_run(
                                    ["timeout", str(DEFAULT_EXEC_TIMEOUT_SECONDS), "sh", "-c", solve_cmd],
                                    user="1000",
                                )
                            )
                            flag_captured = (pos_code == 0) and (ephemeral_flag in pos_out)
                            stage3_ok = setup_code == 0 and flag_isolated and flag_captured
                            stage3 = {
                                "stage": "stage3_sandbox_positive",
                                "status": "PASS" if stage3_ok else "FAIL",
                                "environmentStatus": "SANDBOX_EXECUTED",
                                "containerName": container_name,
                                "networkMode": "none",
                                "labels": labels,
                                "reapedExpiredCount": reaped,
                                "flagPermissionIsolated": flag_isolated,
                                "flagCaptured": flag_captured,
                                "exitCode": pos_code,
                                "output": _redact_and_truncate(pos_out, ephemeral_flag),
                            }
                            if not flag_isolated:
                                stage3["message"] = "安全隔离失败：uid=1000 可直接读取 /flag。"
                            elif not flag_captured:
                                stage3["message"] = "标准解法在零出网容器内未能成功夺旗。"

                            neg_cmd = _negative_command_for_spec(spec)
                            empty_code, empty_out = _extract_exec_result(
                                container.exec_run(
                                    ["timeout", "20", "sh", "-c", neg_cmd],
                                    user="1000",
                                )
                            )
                            forged_flag = "pwn.college{fake_flag_00000000}"
                            forged_code, forged_out = _extract_exec_result(
                                container.exec_run(
                                    [
                                        "timeout",
                                        "20",
                                        "sh",
                                        "-c",
                                        f"printf '%s\\n' '{forged_flag}' | ({neg_cmd})",
                                    ],
                                    user="1000",
                                )
                            )
                            empty_rejected = (empty_code != 0) and (ephemeral_flag not in empty_out)
                            forged_rejected = (forged_code != 0) and (ephemeral_flag not in forged_out)
                            stage4_ok = empty_rejected and forged_rejected
                            stage4 = {
                                "stage": "stage4_negative_anti_cheat",
                                "status": "PASS" if stage4_ok else "FAIL",
                                "emptyBaselineRejected": empty_rejected,
                                "forgedFlagRejected": forged_rejected,
                                "emptyExitCode": empty_code,
                                "forgedExitCode": forged_code,
                                "output": _redact_and_truncate(empty_out or forged_out, ephemeral_flag),
                            }
                            if not stage4_ok:
                                stage4["message"] = "负例防恒过检查失败：未提交有效解法或使用伪造 Flag 仍通过校验。"

                            environment_status = "SANDBOX_EXECUTED"
                            overall_status = "PASS" if (stage3_ok and stage4_ok) else "FAIL"
                    except Exception as exc:
                        overall_status = "FAIL"
                        environment_status = "SANDBOX_ERROR"
                        stage3 = {
                            "stage": "stage3_sandbox_positive",
                            "status": "FAIL",
                            "environmentStatus": "SANDBOX_ERROR",
                            "message": f"沙箱验题执行异常：{type(exc).__name__}: {exc}",
                        }
                    finally:
                        if container is not None:
                            try:
                                container.remove(force=True)
                            except Exception:
                                logger.warning("Failed to force-remove dry-run container", exc_info=True)
                        if docker_client is not None:
                            close_fn = getattr(docker_client, "close", None)
                            if callable(close_fn):
                                try:
                                    close_fn()
                                except Exception:
                                    pass
                        _release_dryrun_lease(owner_id, lease_token, redis_client=redis_client)

    duration_ms = int((time.monotonic() - started_at) * 1000)
    report = {
        "verifiedAt": _now_iso(),
        "artifactId": artifact_id,
        "revision": revision_num,
        "overallStatus": overall_status,
        "environmentStatus": environment_status,
        "durationMs": duration_ms,
        "lintReport": lint_report,
        "stages": {
            "stage1": stage1,
            "stage2": stage2,
            "stage3": stage3,
            "stage4": stage4,
        },
    }

    if persist and revision is not None:
        if hasattr(revision, "lint_report_json"):
            revision.lint_report_json = lint_report
        if hasattr(revision, "sandbox_verify_report_json"):
            revision.sandbox_verify_report_json = report
        if hasattr(revision, "validation"):
            revision.validation = {
                **(getattr(revision, "validation", None) or {}),
                "sandboxVerifyStatus": overall_status,
                "sandboxVerifiedAt": report["verifiedAt"],
            }
        try:
            db.session.flush()
        except Exception:
            pass

    _emit_verify_event(
        thread_id,
        "verify.sandbox_result",
        {
            "artifactId": artifact_id,
            "revision": revision_num,
            "overallStatus": overall_status,
            "environmentStatus": environment_status,
            "durationMs": duration_ms,
            "report": report,
        },
        run_id=job_id,
    )
    return report


def execute_sandbox_verify(job, *, docker_client_factory=None, redis_client_factory=None) -> dict:
    payload = (getattr(job, "payload", None) or {}) if job is not None else {}
    artifact_id = str(payload.get("artifactId") or "").strip()
    if not artifact_id:
        raise ValueError("Sandbox verify job requires payload.artifactId")
    owner_id = getattr(job, "owner_id", None)
    artifact = TeachingArtifacts.query.filter_by(id=artifact_id, owner_id=owner_id).first()
    if artifact is None:
        raise ValueError(f"Teaching artifact not found for sandbox verify: {artifact_id}")
    raw_rev = payload.get("revision") if payload.get("revision") is not None else payload.get("expectedRevision")
    revision_num = int(raw_rev) if raw_rev is not None else int(getattr(artifact, "current_revision", 1) or 1)
    revision = TeachingArtifactRevisions.query.filter_by(
        artifact_id=artifact.id,
        revision=revision_num,
    ).first()
    if revision is None:
        raise ValueError(f"Teaching artifact revision not found: {artifact_id}@{revision_num}")
    user = Users.query.filter_by(id=owner_id).first()
    if user is None:
        raise ValueError(f"Owner user not found for sandbox verify: {owner_id}")
    dojo_id = getattr(artifact, "dojo_id", None) or getattr(job, "dojo_id", None)
    dojo = Dojos.query.filter_by(dojo_id=dojo_id).first() if dojo_id is not None else None
    thread_id = getattr(job, "thread_id", None) or payload.get("threadId")
    report = run_sandbox_dryrun(
        artifact,
        revision,
        user=user,
        dojo=dojo,
        thread_id=thread_id,
        job_id=getattr(job, "id", None),
        draft_id=payload.get("draftId"),
        constraints=payload.get("constraints") if isinstance(payload.get("constraints"), dict) else None,
        docker_client_factory=docker_client_factory,
        redis_client_factory=redis_client_factory,
        persist=True,
    )
    db.session.commit()
    return {
        "artifactId": artifact.id,
        "revision": revision.revision,
        "revisionId": getattr(revision, "id", None),
        "overallStatus": report.get("overallStatus"),
        "environmentStatus": report.get("environmentStatus"),
        "report": report,
        "lintReport": report.get("lintReport"),
    }
