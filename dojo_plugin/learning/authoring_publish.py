"""Package writing and publication for validated drafts."""

import ast
import copy
import datetime
import hashlib
import json
import logging
import math
import os
import pathlib
import re
import shutil
import sys
from sqlalchemy import or_
from sqlalchemy.exc import OperationalError
from CTFd.models import Challenges, Flags, db
from ..config import (
    DOJO_AI_AUTHORING_BUILD_MODEL,
    DOJO_AI_AUTHORING_PLAN_MODEL,
    DOJO_AI_AUTHORING_VALIDATE_MODEL,
    DOJOS_DIR,
)
from ..models import (
    DojoChallenges,
    LearningAttempts,
    LearningAuthoringJobs,
    LearningAuditEvents,
    LearningChallengeProfiles,
    LearningDrafts,
    LearningRecommendations,
    LearningSolutionRuns,
)
from .challenge_corpus import search_corpus
from .intelligence import model_json as _model_json
from ..runtime_profiles import authoring_runtime_constraints, runtime_profile, normalize_runtime_environment, valid_windows_course_paths
from .runtime_package import install_runtime_package
from .legacy_runtime import linked_runtime_challenge, reject_runtime_authoring, runtime_spec
from .simulation import (
    DOMAIN_SCENARIO_PRESETS,
    SimulationError,
    challenge_scenario,
    default_domain_scenario,
    default_security_scenario,
    default_wireless_scenario,
    normalize_exercise_mode,
    prepare_scenario,
    scenario_diagnostics,
    scenario_digest,
    verify_scenario_reachability,
)
from .standards import DEFAULT_HINT_POLICY, DEFAULT_RUBRIC
from ..authoring_standards.runtime import draft_checks, lock_coding_publication
from ..authoring_standards import bind_constraints, model_guidance, provenance, validate_spec

from .authoring_specs import (
    DraftPublishBusy,
    _audit,
    _source_for_spec,
    _starter_files,
)
from .authoring_contracts import (
    _normalize_oracle_contract,
    _normalize_runtime_contract,
)
from .authoring_drafts import (
    _generated_package_path,
)
from .authoring_validation import (
    _publish_validation_is_current,
    validate_draft,
)

def _prepare_package_path(draft, challenge_id, version):
    package_path = _generated_package_path(draft, challenge_id, version)
    shutil.rmtree(package_path, ignore_errors=True)
    package_path.mkdir(parents=True, exist_ok=False)
    return package_path


def _write_custom_package(draft, challenge_id, version):
    spec = draft.spec
    package_path = _prepare_package_path(draft, challenge_id, version)
    oracle_contract = (
        _normalize_oracle_contract(
            spec.get("oracleContract"), spec.get("oracleContract")
        )
        if spec.get("oracleContract")
        else None
    )
    runtime_contract = _normalize_runtime_contract(spec.get("runtimeContract"))
    starter_file_contents = {
        str(item["path"]): str(item.get("content") or "")
        for item in _starter_files(spec)
        if isinstance(item, dict) and item.get("path")
    }
    integrity_hashes = {
        path: hashlib.sha256(starter_file_contents[path].encode()).hexdigest()
        for path in (oracle_contract or {}).get("integrityFiles") or []
        if path in starter_file_contents
    }
    (package_path / "DESCRIPTION.md").write_text(
        str(spec["description"]), encoding="utf-8"
    )
    (package_path / "evidence.log").write_text(
        "\n".join(
            [
                "component=workspace status=starting",
                "component=flag-gate status=ready contract=flag-gate-v1",
                "component=telemetry status=ready",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    check_client = """#!/usr/local/bin/python3
import socket
import sys

client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
client.connect("/run/dojo-learning-check.sock")
client.sendall("\\0".join(sys.argv[1:]).encode())
client.shutdown(socket.SHUT_WR)
response = b""
while block := client.recv(4096):
    response += block
success = response[:1] == b"\\0"
print(response[1:].decode(), end="", file=sys.stdout if success else sys.stderr)
raise SystemExit(0 if success else 1)
"""
    if oracle_contract:
        check_server = """#!/usr/local/bin/python3
import hashlib
import http.client
import json
import os
import pathlib
import pwd
import re
import socket

contract = __ORACLE_CONTRACT__
services_by_name = {
    service["name"]: service for service in __RUNTIME_SERVICES__
}
integrity_hashes = __INTEGRITY_HASHES__
missing = object()
max_response_bytes = 65536

def field_value(document, dotted):
    value = document
    if dotted.startswith("$"):
        position = 1
        while position < len(dotted):
            if dotted[position] == ".":
                match = re.match(r"\\.([A-Za-z][A-Za-z0-9_-]{0,63})", dotted[position:])
                if not match or not isinstance(value, dict):
                    return missing
                key = match.group(1)
                if key not in value:
                    return missing
                value = value[key]
                position += len(match.group(0))
                continue
            if dotted[position] == "[":
                match = re.match(r"\\[(0|[1-9][0-9]{0,2})\\]", dotted[position:])
                if not match or not isinstance(value, list):
                    return missing
                index = int(match.group(1))
                if index >= len(value):
                    return missing
                value = value[index]
                position += len(match.group(0))
                continue
            return missing
        return value
    for part in dotted.split("."):
        if not isinstance(value, dict) or part not in value:
            return missing
        value = value[part]
    return value

def set_field(document, dotted, value):
    target = document
    parts = dotted.split(".")
    for part in parts[:-1]:
        child = target.get(part)
        if child is None:
            child = {}
            target[part] = child
        elif not isinstance(child, dict):
            return False
        target = child
    target[parts[-1]] = value
    return True

def assertion_passes(document, assertion):
    actual = field_value(document, assertion["field"])
    operator = assertion["operator"]
    expected = assertion.get("value")
    if operator == "exists":
        return actual is not missing
    if actual is missing:
        return False
    if operator == "equals":
        return actual == expected
    if operator == "not_equals":
        return actual != expected
    if operator == "contains":
        if isinstance(actual, str):
            return str(expected) in actual
        if isinstance(actual, list):
            return expected in actual
        return False
    if operator == "one_of":
        return isinstance(expected, list) and actual in expected
    return False

def validate_integrity():
    challenge_root = pathlib.Path("/challenge").resolve()
    for relative, expected in integrity_hashes.items():
        target = pathlib.Path("/challenge", relative)
        try:
            if target.is_symlink() or not target.is_file():
                return False
            resolved = target.resolve(strict=True)
            if challenge_root not in resolved.parents:
                return False
            digest = hashlib.sha256(target.read_bytes()).hexdigest()
        except OSError:
            return False
        if digest != expected:
            return False
    return True

def process_start_time(pid):
    try:
        fields = open(f"/proc/{pid}/stat", encoding="utf-8").read().split()
        return fields[21]
    except (OSError, IndexError):
        return None

def original_service_running(service):
    try:
        with open(
            "/run/dojo-learning-service-pids.json", encoding="utf-8"
        ) as record_file:
            records = json.load(record_file)
        record = records.get(service["name"])
        pid = record.get("pid") if isinstance(record, dict) else None
        if (
            not isinstance(pid, int)
            or record.get("entrypoint") != service["entrypoint"]
            or process_start_time(pid) != record.get("startTime")
        ):
            return False
        with open(f"/proc/{pid}/status", encoding="utf-8") as status_file:
            uid_line = next(
                line for line in status_file if line.startswith("Uid:")
            )
        real_uid = int(uid_line.split()[1])
        if real_uid != pwd.getpwnam("hacker").pw_uid:
            return False
        command = open(f"/proc/{pid}/cmdline", "rb").read().split(b"\\0")
    except (OSError, StopIteration, TypeError, ValueError):
        return False
    expected_entrypoint = (
        "/challenge/" + service["entrypoint"]
    ).encode()
    return expected_entrypoint in command

def live_binding_value(binding):
    service = services_by_name.get(binding["service"])
    if (
        not service
        or not service.get("port")
        or not original_service_running(service)
    ):
        return missing
    connection = http.client.HTTPConnection(
        "127.0.0.1", service["port"], timeout=3
    )
    try:
        connection.request(
            binding["method"],
            binding["path"],
            headers=binding.get("headers") or {},
        )
        response = connection.getresponse()
        status = response.status
        body = response.read(max_response_bytes + 1)
    except (OSError, http.client.HTTPException):
        return missing
    finally:
        connection.close()
    if len(body) > max_response_bytes:
        return missing
    capture = binding["capture"]
    if capture == "status":
        return status
    if capture == "body_sha256":
        return hashlib.sha256(body).hexdigest()
    if capture == "json_field":
        try:
            response_document = json.loads(body.decode("utf-8"))
        except (UnicodeError, json.JSONDecodeError):
            return missing
        return field_value(response_document, binding["selector"])
    return missing

def validate_goal(arguments):
    if arguments or not validate_integrity():
        return False
    document = {}
    for binding in contract.get("liveBindings") or []:
        observed = live_binding_value(binding)
        if observed is missing or not set_field(document, binding["field"], observed):
            return False
    return (
        all(
            field_value(document, field) is not missing
            for field in contract["requiredFields"]
        )
        and all(
            assertion_passes(document, assertion)
            for assertion in contract["assertions"]
        )
    )

path = "/run/dojo-learning-check.sock"
try:
    os.unlink(path)
except FileNotFoundError:
    pass
server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
server.bind(path)
os.chmod(path, 0o666)
server.listen()
while True:
    connection, _ = server.accept()
    with connection:
        request = b""
        while block := connection.recv(4096):
            request += block
        arguments = request.decode().split("\\0") if request else []
        valid = validate_goal(arguments)
        if valid:
            message = open("/flag").read().strip() + "\\n"
            status = b"\\0"
        else:
            message = "尚未满足本题的 Flag 获取条件，请继续完成题目目标。\\n"
            status = b"\\1"
        connection.sendall(status + message.encode())
"""
        check_server = (
            check_server.replace("__ORACLE_CONTRACT__", repr(oracle_contract))
            .replace(
                "__RUNTIME_SERVICES__",
                repr(runtime_contract["services"]),
            )
            .replace("__INTEGRITY_HASHES__", repr(integrity_hashes))
        )
    else:
        answer = str(spec["verificationAnswer"])
        expected_hash = hashlib.sha256(answer.encode()).hexdigest()
        check_server = f"""#!/usr/local/bin/python3
import hashlib
import os
import socket

path = "/run/dojo-learning-check.sock"
try:
    os.unlink(path)
except FileNotFoundError:
    pass
server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
server.bind(path)
os.chmod(path, 0o666)
server.listen()
while True:
    connection, _ = server.accept()
    with connection:
        request = b""
        while block := connection.recv(4096):
            request += block
        arguments = request.decode().split("\\0") if request else []
        valid = len(arguments) == 1 and hashlib.sha256(arguments[0].encode()).hexdigest() == "{expected_hash}"
        if valid:
            message = open("/flag").read().strip() + "\\n"
            status = b"\\0"
        else:
            message = "验证值不正确，请重新检查证据。\\n"
            status = b"\\1"
        connection.sendall(status + message.encode())
"""
    runtime_launcher = """#!/usr/local/bin/python3
import json
import os
import pwd
import subprocess

services = __RUNTIME_SERVICES__
hacker = pwd.getpwnam("hacker")

def demote():
    os.setgroups([])
    os.setgid(hacker.pw_gid)
    os.setuid(hacker.pw_uid)

environment = {
    "HOME": hacker.pw_dir,
    "USER": "hacker",
    "LOGNAME": "hacker",
    "PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
    "LANG": "C.UTF-8",
    "PYTHONUNBUFFERED": "1",
}
records = {}
for index, service in enumerate(services, 1):
    command = [
        service["interpreter"],
        "/challenge/" + service["entrypoint"],
        *service.get("arguments", []),
    ]
    log = open(f"/tmp/dojo-learning-service-{index}.log", "ab", buffering=0)
    process = subprocess.Popen(
        command,
        cwd="/challenge",
        env=environment,
        stdin=subprocess.DEVNULL,
        stdout=log,
        stderr=subprocess.STDOUT,
        preexec_fn=demote,
    )
    try:
        start_time = open(
            f"/proc/{process.pid}/stat", encoding="utf-8"
        ).read().split()[21]
    except (OSError, IndexError):
        start_time = None
    records[service["name"]] = {
        "pid": process.pid,
        "entrypoint": service["entrypoint"],
        "startTime": start_time,
    }

record_path = "/run/dojo-learning-service-pids.json"
temporary_path = record_path + ".tmp"
with open(temporary_path, "w", encoding="utf-8") as record_file:
    json.dump(records, record_file, sort_keys=True)
    record_file.flush()
    os.fsync(record_file.fileno())
os.chmod(temporary_path, 0o600)
os.replace(temporary_path, record_path)
"""
    runtime_launcher = runtime_launcher.replace(
        "__RUNTIME_SERVICES__", repr(runtime_contract["services"])
    )
    init_script = """#!/bin/bash
set -euo pipefail
if [[ "$(id -u)" != 0 ]]; then
    echo "玄甲 private Flag gate initialization requires root" >&2
    exit 1
fi
chown root:root /challenge/check-server.py /challenge/runtime-launcher.py
chmod 0700 /challenge/check-server.py /challenge/runtime-launcher.py
python3 /challenge/check-server.py >/tmp/dojo-learning-check.log 2>&1 &
python3 /challenge/runtime-launcher.py
for _ in {1..100}; do
    [[ -S /run/dojo-learning-check.sock ]] && exit 0
    sleep 0.05
done
exit 1
"""
    files = {
        "check": check_client,
        "check-server.py": check_server,
        "runtime-launcher.py": runtime_launcher,
        ".init": init_script,
    }
    for item in _starter_files(spec):
        files[str(item["path"])] = str(item.get("content") or "")
    for relative, content in files.items():
        target = package_path / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    for relative in ("check", "runtime-launcher.py", ".init"):
        os.chmod(package_path / relative, 0o755)
    os.chmod(package_path / "check-server.py", 0o700)
    install_runtime_package(package_path, spec)
    return package_path


def _write_simulation_package(draft, challenge_id, version):
    spec = draft.spec
    package_path = _prepare_package_path(draft, challenge_id, version)
    scenario = prepare_scenario(
        spec["simulation"],
        title=spec.get("name"),
        description=spec.get("description"),
    )
    scenario["version"] = version
    (package_path / "DESCRIPTION.md").write_text(
        str(spec["description"]),
        encoding="utf-8",
    )
    simulation_path = package_path / "SIMULATION.json"
    simulation_path.write_text(
        json.dumps(
            scenario,
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
    )
    # SIMULATION.json contains server-only state and objective conditions. Keep
    # it out of learner-readable package paths even if the host umask is loose.
    os.chmod(simulation_path, 0o600)
    return package_path


def _snapshot_source_package(draft, challenge_id, version, source):
    package_path = _prepare_package_path(draft, challenge_id, version)
    shutil.copytree(source.path, package_path, dirs_exist_ok=True)
    return package_path


def publish_draft(draft, actor):
    reject_runtime_authoring(draft)
    try:
        draft = (
            db.session.query(LearningDrafts)
            .filter_by(id=draft.id)
            .with_for_update(nowait=True)
            .populate_existing()
            .one()
        )
    except OperationalError as error:
        original = getattr(error, "orig", None)
        sqlstate = getattr(original, "sqlstate", None) or getattr(
            original,
            "pgcode",
            None,
        )
        if sqlstate != "55P03":
            raise
        raise DraftPublishBusy(
            "该题正在发布，请勿重复提交；页面会自动刷新发布状态。"
        ) from error
    if draft.status == "PUBLISHED":
        return DojoChallenges.query.filter_by(
            dojo_id=draft.dojo_id,
            challenge_id=draft.published_challenge_id,
        ).first()
    if (draft.spec or {}).get("preparedRuntime"):
        from .prepared_drafts import promote_prepared
        return promote_prepared(draft, actor)
    release_gate = (draft.spec or {}).get("releaseGate")
    if isinstance(release_gate, dict) and str(
        release_gate.get("status") or ""
    ).upper() != "APPROVED":
        requirements = release_gate.get("requirements") or []
        summary = str(release_gate.get("summary") or "发布准备尚未完成").strip()
        pending = [
            str(item.get("label") or item.get("name") or item)
            for item in requirements
            if isinstance(item, dict)
            and str(item.get("status") or "PENDING").upper()
            not in {"PASS", "PASSED", "APPROVED"}
        ]
        if pending:
            summary = f"{summary}（待完成：{'、'.join(pending[:4])}）"
        raise ValueError("此草稿尚未满足发布准备条件：" + summary)
    current_standards = bind_constraints(draft.dojo, draft.constraints, assignment_id=(draft.spec or {}).get("id"), spec=draft.spec)["authoringStandards"]
    lock_coding_publication(draft, current_standards)
    if (draft.validation or {}).get("authoringStandards", {}).get("digest") != current_standards["digest"]:
        raise ValueError("出题规范已更新或尚未校验，请重新运行发布检查。")
    if not _publish_validation_is_current(draft):
        raise ValueError("发布检查已过期，请重新运行发布检查后再发布。")
    report = validate_draft(
        draft,
        allow_agent_repair=False,
        reuse_attested_review=True,
        reuse_current_pass=True,
    )
    if report["status"] != "PASS":
        raise ValueError("草稿尚未通过发布门禁")
    spec = draft.spec
    module = draft.dojo.modules[draft.module_index]
    source = _source_for_spec(spec)
    dojo_challenge = None
    if draft.published_challenge_id:
        dojo_challenge = DojoChallenges.query.filter_by(
            dojo_id=draft.dojo_id,
            module_index=draft.module_index,
            challenge_id=draft.published_challenge_id,
        ).first()
        if not dojo_challenge:
            raise ValueError("已发布题目的稳定身份不存在")
        challenge_model = dojo_challenge.challenge
    else:
        challenge_model = Challenges(
            type="dojo",
            category=draft.dojo.hex_dojo_id,
            name=f"{module.id}:{spec['id']}",
            flags=[Flags(type="dojo")],
        )
        db.session.add(challenge_model)
        db.session.flush()
    profile = LearningChallengeProfiles.query.get(challenge_model.id)
    version = (profile.version or 0) + 1 if profile and profile.published else 1
    exercise_mode = normalize_exercise_mode(spec.get("exerciseMode"))
    simulation = (
        prepare_scenario(
            spec.get("simulation"),
            title=spec.get("name"),
            description=spec.get("description"),
        )
        if exercise_mode in {"SIMULATION", "HYBRID"}
        else None
    )
    if simulation is not None:
        simulation["version"] = version
    runtime_environment = normalize_runtime_environment(spec.get("runtimeEnvironment"))
    if source:
        package_path = _snapshot_source_package(
            draft,
            challenge_model.id,
            version,
            source,
        )
        image = source.image
        runtime_environment = source.runtime_environment
        privileged = source.privileged
        allow_privileged = source.allow_privileged
        interfaces = source.interfaces
    elif exercise_mode == "SIMULATION":
        package_path = _write_simulation_package(
            draft,
            challenge_model.id,
            version,
        )
        image = spec["image"]
        privileged = False
        allow_privileged = False
        interfaces = [{"name": "Simulation"}]
    else:
        package_path = _write_custom_package(draft, challenge_model.id, version)
        image = spec["image"]
        privileged = bool(spec.get("privileged"))
        allow_privileged = bool(spec.get("allowPrivileged", True))
        interfaces = spec.get("interfaces")
    if dojo_challenge is None:
        challenge_index = (
            max([item.challenge_index for item in module.challenges] or [-1]) + 1
        )
        dojo_challenge = DojoChallenges(
            dojo_id=draft.dojo_id,
            module_index=draft.module_index,
            challenge_index=challenge_index,
            challenge=challenge_model,
            id=spec["id"],
            name=spec["name"],
            description=spec["description"],
            required=bool(draft.constraints.get("required", True)),
            image=image,
            runtime_environment=runtime_environment,
            privileged=privileged,
            allow_privileged=allow_privileged,
            interfaces=interfaces,
            exercise_mode=exercise_mode,
            coding_workspace=spec.get("coding_workspace"),
            workspace_layout=spec.get("workspaceLayout"),
            simulation=simulation,
            path_override=str(package_path),
            importable=True,
        )
        db.session.add(dojo_challenge)
    else:
        dojo_challenge.name = spec["name"]
        dojo_challenge.description = spec["description"]
        dojo_challenge.required = bool(draft.constraints.get("required", True))
        dojo_challenge.data = {
            **(dojo_challenge.data or {}),
            "image": image,
            "runtime_environment": runtime_environment,
            "privileged": privileged,
            "allow_privileged": allow_privileged,
            "interfaces": interfaces,
            "exercise_mode": exercise_mode,
            "simulation": simulation,
            "path_override": str(package_path),
            "coding_workspace": spec.get("coding_workspace"),
            "workspace_layout": spec.get("workspaceLayout"),
            "importable": True,
        }
    challenge_model.name = f"{module.id}:{spec['id']}"
    challenge_model.category = draft.dojo.hex_dojo_id
    db.session.flush()
    if not profile:
        profile = LearningChallengeProfiles(challenge_id=challenge_model.id)
        db.session.add(profile)
    previous_package = profile.package or {}
    history = list(previous_package.get("history") or [])
    if profile.published:
        history.append(
            {
                "version": profile.version,
                "packageDigest": profile.package_digest,
                "mode": previous_package.get("mode"),
                "exerciseMode": previous_package.get(
                    "exerciseMode",
                    "CONTAINER",
                ),
                "simulation": copy.deepcopy(previous_package.get("simulation")),
                "simulationDigest": previous_package.get("simulationDigest"),
                "publishedAt": profile.published.isoformat() + "Z",
                "packagePath": previous_package.get("packagePath"),
                "authoringPlan": copy.deepcopy(
                    previous_package.get("authoringPlan") or {}
                ),
                "implementation": copy.deepcopy(
                    previous_package.get("implementation") or {}
                ),
                "privateSolution": copy.deepcopy(
                    previous_package.get("privateSolution") or {}
                ),
                "oracleContract": copy.deepcopy(
                    previous_package.get("oracleContract") or {}
                ),
                "runtimeContract": copy.deepcopy(
                    previous_package.get("runtimeContract") or {}
                ),
            }
        )
    profile.author_id = actor.id
    profile.status = "PUBLISHED"
    profile.version = version
    profile.category = spec["category"]
    profile.difficulty = spec["difficulty"]
    profile.objectives = spec["objectives"]
    profile.tags = spec["tags"]
    profile.rubric = spec["rubric"]
    profile.hint_policy = spec["hintPolicy"]
    profile.package = {
        "schemaVersion": "dojo-learning-package/1.3",
        "version": version,
        "mode": spec["mode"],
        "exerciseMode": exercise_mode,
        "simulation": copy.deepcopy(simulation),
        "simulationDigest": (scenario_digest(simulation) if simulation else None),
        "sourceReferenceId": spec.get("sourceReferenceId"),
        "sourceSnapshot": bool(source),
        "runtimePolicy": (
            "PRESERVE_SOURCE_NATIVE"
            if source
            else "STRUCTURED_SIMULATION_DSL"
            if exercise_mode == "SIMULATION"
            else "HYBRID_CONTAINER_SIMULATION"
            if exercise_mode == "HYBRID"
            else "GENERATED_FLAG_GATE_V1"
        ),
        "packagePath": str(package_path),
        "image": image,
        "runtimeEnvironment": runtime_environment,
        "interfaces": interfaces,
        "generatedFiles": sorted(
            [
                str(path.relative_to(package_path))
                for path in package_path.rglob("*")
                if path.is_file()
            ]
        )[:1000],
        "history": history,
        "authoringPlan": copy.deepcopy(spec.get("authoringPlan") or {}),
        "privateSolution": copy.deepcopy(spec.get("privateSolution") or {}),
        "implementation": copy.deepcopy(spec.get("implementation") or {}),
        "oracleContract": copy.deepcopy(spec.get("oracleContract") or {}),
        "runtimeContract": copy.deepcopy(spec.get("runtimeContract") or {}),
    }
    profile.validation = draft.validation
    profile.package_digest = draft.validation["packageDigest"]
    profile.published = datetime.datetime.utcnow()
    draft.status = "PUBLISHED"
    draft.published_challenge_id = challenge_model.id
    _audit(
        actor.id,
        "authoring.publish",
        "dojo_challenge",
        dojo_challenge.reference_id,
        "ALLOW",
        {
            "draftId": draft.id,
            "packageDigest": profile.package_digest,
            "mode": spec["mode"],
            "exerciseMode": exercise_mode,
            "version": version,
        },
    )
    return dojo_challenge
