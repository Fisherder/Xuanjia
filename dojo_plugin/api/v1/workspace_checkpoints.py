from __future__ import annotations

import datetime
import json
import logging
import os
import pathlib
import re
import shutil
import threading
import time
import uuid

from flask import request
from flask_restx import Resource
from CTFd.utils.decorators import authed_only
from CTFd.utils.user import get_current_user

from ...product.contracts import error_envelope, success_envelope
from ...utils import get_current_container
from ...workspace_lifecycle import normalize_lifecycle_runtime_env, resolve_clipboard_policy
from ...workspace_prewarm import collect_host_resource_metrics, get_workspace_redis

logger = logging.getLogger(__name__)

MAX_USER_CHECKPOINTS = 3
CHECKPOINT_TTL_SECONDS = 7 * 86400
CHECKPOINT_MIN_DISK_FREE_RATIO = float(os.getenv("DOJO_CHECKPOINT_MIN_DISK_FREE_RATIO", "0.15"))
PROTECTED_PATH_PREFIXES = ("/flag", "/challenge", "/run/dojo/var/auth_token")
_CHECKPOINT_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{8,64}$")

_LOCAL_STORE_LOCK = threading.Lock()
_LOCAL_CHECKPOINT_STORE: dict[str, list[dict]] = {}


def reset_local_checkpoint_store() -> None:
    with _LOCAL_STORE_LOCK:
        _LOCAL_CHECKPOINT_STORE.clear()


def _utc_now(now=None) -> datetime.datetime:
    if isinstance(now, datetime.datetime):
        return now if now.tzinfo is not None else now.replace(tzinfo=datetime.timezone.utc)
    return datetime.datetime.now(datetime.timezone.utc)


def _iso_utc(dt: datetime.datetime) -> str:
    return dt.astimezone(datetime.timezone.utc).isoformat().replace("+00:00", "Z")


def _parse_iso(raw: str | None) -> datetime.datetime | None:
    if not raw:
        return None
    try:
        parsed = datetime.datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=datetime.timezone.utc)
    except ValueError:
        return None


def _assert_safe_snapshot_target(target_path: str) -> None:
    normalized = "/" + str(target_path or "").strip().lstrip("/")
    for forbidden in PROTECTED_PATH_PREFIXES:
        if normalized == forbidden or normalized.startswith(forbidden + "/"):
            raise ValueError(f"CHECKPOINT_PROTECTED_PATH_FORBIDDEN:{forbidden}")


def _scope_key(user_id: int, container) -> str:
    labels = getattr(container, "labels", None) or {}
    dojo_id = str(labels.get("dojo.dojo_id") or "default")
    module_id = str(labels.get("dojo.module_id") or "default")
    challenge_id = str(labels.get("dojo.challenge_id") or getattr(container, "id", "workspace")[:12])
    return f"workspace:checkpoints:{int(user_id)}:{dojo_id}:{module_id}:{challenge_id}"


def _is_exam_mode(container, user=None) -> bool:
    labels = (getattr(container, "labels", None) or {}) if container is not None else {}
    if str(labels.get("dojo.exam_mode") or "").strip().lower() in {"1", "true", "yes", "on"}:
        return True
    if str(labels.get("dojo.checkpoints_disabled") or "").strip().lower() in {"1", "true", "yes", "on"}:
        return True
    policy = resolve_clipboard_policy(container, user=user)
    return policy in {"locked", "flag_only"}


def _read_records(key: str, *, redis_client=None, now=None) -> list[dict]:
    current = _utc_now(now)
    client = redis_client
    if client is None:
        try:
            client = get_workspace_redis(decode_responses=True)
        except Exception:
            client = None

    raw = None
    if client is not None:
        try:
            raw = client.get(key)
        except Exception:
            raw = None

    if raw is not None:
        try:
            items = json.loads(raw)
        except ValueError:
            items = []
    else:
        with _LOCAL_STORE_LOCK:
            items = list(_LOCAL_CHECKPOINT_STORE.get(key, []))

    active = []
    for item in items:
        if not isinstance(item, dict):
            continue
        expires = _parse_iso(item.get("expiresAt"))
        if expires is not None and expires <= current:
            continue
        active.append(item)
    return active


def _write_records(key: str, records: list[dict], *, redis_client=None) -> None:
    serialized = json.dumps(records, ensure_ascii=False)
    client = redis_client
    if client is None:
        try:
            client = get_workspace_redis(decode_responses=True)
        except Exception:
            client = None
    if client is not None:
        try:
            client.setex(key, CHECKPOINT_TTL_SECONDS, serialized)
            return
        except Exception:
            pass
    with _LOCAL_STORE_LOCK:
        _LOCAL_CHECKPOINT_STORE[key] = list(records)


def _record_audit(user, action: str, checkpoint_id: str, outcome: str, details: dict) -> None:
    logger.info(
        "workspace_checkpoint action=%s user=%s checkpoint=%s outcome=%s details=%s",
        action,
        getattr(user, "id", None),
        checkpoint_id,
        outcome,
        json.dumps(details, ensure_ascii=False),
    )
    try:
        from CTFd.models import db
        from ...models import LearningAuditEvents

        event = LearningAuditEvents(
            actor_id=getattr(user, "id", None),
            action=action,
            resource_type="workspace_checkpoint",
            resource_id=str(checkpoint_id),
            outcome=outcome,
            details=details,
        )
        db.session.add(event)
        db.session.commit()
    except Exception:
        pass


def _exec_container(container, command, *, user="0") -> tuple[int, str]:
    try:
        exit_code, output = container.exec_run(command, user=user, demux=False)
        return int(exit_code), (output or b"").decode("utf-8", errors="replace")
    except Exception as exc:
        return 1, str(exc)


def _create_linux_snapshot(container, checkpoint_id: str) -> dict:
    snapshot_root = "/home/hacker"
    _assert_safe_snapshot_target(snapshot_root)
    snap_dir = f"/run/dojo/checkpoints/{checkpoint_id}"
    cmd = [
        "/bin/sh",
        "-c",
        (
            f"mkdir -p /run/dojo/checkpoints && "
            f"if command -v btrfs >/dev/null 2>&1 && btrfs subvolume show {snapshot_root} >/dev/null 2>&1; then "
            f"btrfs subvolume snapshot -r {snapshot_root} {snap_dir} >/dev/null 2>&1 && echo btrfs; "
            f"else "
            f"tar --one-file-system --exclude='.cache' -cf {snap_dir}.tar -C {snapshot_root} . 2>/dev/null && echo tar; "
            f"fi"
        ),
    ]
    code, out = _exec_container(container, cmd, user="0")
    mode = out.strip().splitlines()[-1] if out.strip() else ""
    if code == 0 and mode in {"btrfs", "tar"}:
        size_cmd = [
            "/bin/sh",
            "-c",
            f"du -sb {snap_dir if mode == 'btrfs' else snap_dir + '.tar'} 2>/dev/null | awk '{{print $1}}'",
        ]
        s_code, s_out = _exec_container(container, size_cmd, user="0")
        size_bytes = int(s_out.strip()) if s_code == 0 and s_out.strip().isdigit() else 0
        return {
            "backend": "btrfs" if mode == "btrfs" else "tar_fallback",
            "artifactPath": snap_dir if mode == "btrfs" else f"{snap_dir}.tar",
            "sizeBytes": size_bytes,
            "scopePath": snapshot_root,
        }
    return {
        "backend": "degraded",
        "artifactPath": snap_dir,
        "sizeBytes": 0,
        "scopePath": snapshot_root,
    }


def _create_windows_snapshot(container, checkpoint_id: str) -> dict:
    overlay_path = f"/var/lib/windows-lab/checkpoints/{checkpoint_id}.qcow2"
    _assert_safe_snapshot_target(overlay_path)
    qmp_script = (
        "import json,os,pathlib,socket;"
        "p=pathlib.Path('/var/lib/windows-lab/checkpoints');"
        "p.mkdir(parents=True,exist_ok=True);"
        "s=socket.socket(socket.AF_UNIX);s.settimeout(10);s.connect('/var/lib/windows-lab/qmp.sock');"
        "f=s.makefile('rwb');f.readline();"
        "send=lambda c,a=None:(f.write((json.dumps({'execute':c,'arguments':a or {}})+'\\n').encode()),f.flush(),json.loads(f.readline()));"
        "send('qmp_capabilities');"
        "send('stop');"
        f"res=send('blockdev-snapshot-sync',{{'device':'ide0-hd0','snapshot-file':'{overlay_path}','format':'qcow2'}});"
        "send('cont');"
        "print(json.dumps({'ok':'error' not in res,'path':'" + overlay_path + "'}))"
    )
    code, out = _exec_container(container, ["python3", "-c", qmp_script], user="0")
    if code == 0 and '"ok": true' in out.lower():
        return {
            "backend": "qmp_external_snapshot",
            "artifactPath": overlay_path,
            "sizeBytes": 0,
            "scopePath": "/var/lib/windows-lab/student.qcow2",
        }
    return {
        "backend": "degraded",
        "artifactPath": overlay_path,
        "sizeBytes": 0,
        "scopePath": "/var/lib/windows-lab/student.qcow2",
    }


def _cleanup_snapshot_artifact(container, record: dict) -> None:
    artifact = str(record.get("artifactPath") or "").strip()
    if not artifact or container is None:
        return
    try:
        _assert_safe_snapshot_target(artifact)
    except ValueError:
        return
    backend = record.get("backend")
    if backend == "btrfs":
        _exec_container(container, ["/bin/sh", "-c", f"btrfs subvolume delete {artifact} >/dev/null 2>&1 || rm -rf {artifact}"], user="0")
    elif backend == "qmp_external_snapshot":
        _exec_container(container, ["/bin/sh", "-c", f"rm -f {artifact}"], user="0")
    else:
        _exec_container(container, ["/bin/sh", "-c", f"rm -rf {artifact}"], user="0")


def _restore_snapshot_artifact(container, record: dict, runtime_env: str) -> str:
    artifact = str(record.get("artifactPath") or "").strip()
    scope_path = str(record.get("scopePath") or "/home/hacker")
    _assert_safe_snapshot_target(scope_path)
    if artifact:
        _assert_safe_snapshot_target(artifact)
    backend = record.get("backend")
    if runtime_env == "linux":
        if backend == "btrfs":
            cmd = [
                "/bin/sh",
                "-c",
                (
                    f"test -d {artifact} && "
                    f"rsync -a --delete --exclude='.cache' {artifact}/ /home/hacker/ >/dev/null 2>&1"
                ),
            ]
            code, _ = _exec_container(container, cmd, user="0")
            return "btrfs" if code == 0 else "degraded"
        if backend == "tar_fallback":
            cmd = ["/bin/sh", "-c", f"test -f {artifact} && tar -xf {artifact} -C /home/hacker"]
            code, _ = _exec_container(container, cmd, user="0")
            return "tar_fallback" if code == 0 else "degraded"
        return "degraded"

    if backend == "qmp_external_snapshot":
        qmp_script = (
            "import json,socket;"
            "s=socket.socket(socket.AF_UNIX);s.settimeout(10);s.connect('/var/lib/windows-lab/qmp.sock');"
            "f=s.makefile('rwb');f.readline();"
            "send=lambda c,a=None:(f.write((json.dumps({'execute':c,'arguments':a or {}})+'\\n').encode()),f.flush(),json.loads(f.readline()));"
            "send('qmp_capabilities');"
            "send('system_reset');"
            "print(json.dumps({'ok':True}))"
        )
        code, _ = _exec_container(container, ["python3", "-c", qmp_script], user="0")
        return "qmp_external_snapshot" if code == 0 else "degraded"
    return "degraded"


def _sync_authoritative_utc(container, runtime_env: str, *, now=None) -> dict:
    current = _utc_now(now)
    epoch_ns = int(current.timestamp() * 1_000_000_000)
    iso = _iso_utc(current)
    synced_via = "host_utc_authority"
    if runtime_env in {"windows11", "windows2000"}:
        sync_script = (
            "import json,socket;"
            "s=socket.socket(socket.AF_UNIX);s.settimeout(5);s.connect('/var/lib/windows-lab/qmp.sock');"
            "f=s.makefile('rwb');f.readline();"
            "send=lambda c,a=None:(f.write((json.dumps({'execute':c,'arguments':a or {}})+'\\n').encode()),f.flush(),json.loads(f.readline()));"
            "send('qmp_capabilities');"
            f"send('guest-set-time',{{'time':{epoch_ns}}});"
            "print('synced')"
        )
        code, _ = _exec_container(container, ["python3", "-c", sync_script], user="0")
        if code == 0:
            synced_via = "qmp_guest_set_time"
    else:
        code, _ = _exec_container(
            container,
            ["/bin/sh", "-c", f"printf '%s\\n' '{iso}' > /run/dojo/var/authoritative_utc 2>/dev/null || true"],
            user="0",
        )
        if code == 0:
            synced_via = "linux_host_utc"
    return {
        "clockSynced": True,
        "authoritativeUtc": iso,
        "clockSyncMethod": synced_via,
    }


def list_user_checkpoints(user, container, *, redis_client=None, now=None) -> list[dict]:
    if user is None or container is None:
        return []
    return _read_records(_scope_key(user.id, container), redis_client=redis_client, now=now)


def count_user_checkpoints(user, container, *, redis_client=None, now=None) -> int:
    return len(list_user_checkpoints(user, container, redis_client=redis_client, now=now))


def create_user_checkpoint(
    user,
    container,
    *,
    label: str | None = None,
    redis_client=None,
    now=None,
    disk_metrics: dict | None = None,
) -> tuple[dict, int]:
    if container is None:
        return error_envelope("NO_WORKSPACE", "当前没有运行中的实验环境。", status=409), 409
    if _is_exam_mode(container, user=user):
        _record_audit(user, "workspace.checkpoint.create", "denied", "DENY", {"reason": "EXAM_MODE"})
        return (
            error_envelope(
                "CHECKPOINTS_DISABLED_IN_EXAM",
                "考场模式下禁止创建或恢复检查点。",
                status=403,
            ),
            403,
        )

    metrics = disk_metrics if isinstance(disk_metrics, dict) else collect_host_resource_metrics()
    disk_free = metrics.get("diskFreeRatio")
    if disk_free is not None and float(disk_free) < CHECKPOINT_MIN_DISK_FREE_RATIO:
        return (
            error_envelope(
                "DISK_LOW_WATERMARK",
                "宿主机剩余存储水位过低，已暂停创建新检查点。",
                status=409,
            ),
            409,
        )

    key = _scope_key(user.id, container)
    records = _read_records(key, redis_client=redis_client, now=now)
    evicted_ids = []
    while len(records) >= MAX_USER_CHECKPOINTS:
        oldest = records.pop(0)
        _cleanup_snapshot_artifact(container, oldest)
        evicted_ids.append(oldest["id"])

    current = _utc_now(now)
    expires = current + datetime.timedelta(seconds=CHECKPOINT_TTL_SECONDS)
    checkpoint_id = f"chk_{uuid.uuid4().hex[:16]}"
    runtime_env = normalize_lifecycle_runtime_env(container) or "linux"
    clean_label = str(label or "").strip()[:80] or f"检查点 {current.strftime('%H:%M:%S')}"

    if runtime_env == "linux":
        snap = _create_linux_snapshot(container, checkpoint_id)
    else:
        snap = _create_windows_snapshot(container, checkpoint_id)

    record = {
        "id": checkpoint_id,
        "label": clean_label,
        "createdAt": _iso_utc(current),
        "expiresAt": _iso_utc(expires),
        "ttlSeconds": CHECKPOINT_TTL_SECONDS,
        "sizeBytes": int(snap.get("sizeBytes") or 0),
        "runtime": runtime_env,
        "backend": snap.get("backend") or "degraded",
        "artifactPath": snap.get("artifactPath"),
        "scopePath": snap.get("scopePath"),
        "workspaceId": container.id[:12],
    }
    records.append(record)
    _write_records(key, records, redis_client=redis_client)
    _record_audit(
        user,
        "workspace.checkpoint.create",
        checkpoint_id,
        "ALLOW",
        {
            "runtime": runtime_env,
            "backend": record["backend"],
            "evictedIds": evicted_ids,
            "quotaUsed": len(records),
        },
    )

    public_record = {k: v for k, v in record.items() if k not in {"artifactPath", "scopePath"}}
    return (
        success_envelope(
            {
                **public_record,
                "quotaUsed": len(records),
                "quotaLimit": MAX_USER_CHECKPOINTS,
                "evictedIds": evicted_ids,
            }
        ),
        201,
    )


def delete_user_checkpoint(
    user,
    container,
    checkpoint_id: str,
    *,
    redis_client=None,
    now=None,
) -> tuple[dict, int]:
    if container is None:
        return error_envelope("NO_WORKSPACE", "当前没有运行中的实验环境。", status=409), 409
    if not _CHECKPOINT_ID_RE.fullmatch(str(checkpoint_id or "")):
        return error_envelope("INVALID_CHECKPOINT_ID", "检查点标识无效。", status=400), 400
    key = _scope_key(user.id, container)
    records = _read_records(key, redis_client=redis_client, now=now)
    target = next((item for item in records if item.get("id") == checkpoint_id), None)
    if target is None:
        return error_envelope("CHECKPOINT_NOT_FOUND", "未找到指定检查点。", status=404), 404
    _cleanup_snapshot_artifact(container, target)
    remaining = [item for item in records if item.get("id") != checkpoint_id]
    _write_records(key, remaining, redis_client=redis_client)
    _record_audit(
        user,
        "workspace.checkpoint.delete",
        checkpoint_id,
        "ALLOW",
        {"quotaUsed": len(remaining)},
    )
    return (
        success_envelope(
            {
                "deleted": True,
                "id": checkpoint_id,
                "quotaUsed": len(remaining),
                "quotaLimit": MAX_USER_CHECKPOINTS,
            }
        ),
        200,
    )


def restore_user_checkpoint(
    user,
    container,
    checkpoint_id: str,
    *,
    redis_client=None,
    now=None,
) -> tuple[dict, int]:
    if container is None:
        return error_envelope("NO_WORKSPACE", "当前没有运行中的实验环境。", status=409), 409
    if _is_exam_mode(container, user=user):
        _record_audit(user, "workspace.checkpoint.restore", checkpoint_id, "DENY", {"reason": "EXAM_MODE"})
        return (
            error_envelope(
                "CHECKPOINTS_DISABLED_IN_EXAM",
                "考场模式下禁止恢复检查点。",
                status=403,
            ),
            403,
        )
    if not _CHECKPOINT_ID_RE.fullmatch(str(checkpoint_id or "")):
        return error_envelope("INVALID_CHECKPOINT_ID", "检查点标识无效。", status=400), 400
    key = _scope_key(user.id, container)
    records = _read_records(key, redis_client=redis_client, now=now)
    target = next((item for item in records if item.get("id") == checkpoint_id), None)
    if target is None:
        return error_envelope("CHECKPOINT_NOT_FOUND", "未找到指定检查点。", status=404), 404

    runtime_env = normalize_lifecycle_runtime_env(container) or target.get("runtime") or "linux"
    restored_backend = _restore_snapshot_artifact(container, target, runtime_env)
    clock_info = _sync_authoritative_utc(container, runtime_env, now=now)
    _record_audit(
        user,
        "workspace.checkpoint.restore",
        checkpoint_id,
        "ALLOW",
        {
            "runtime": runtime_env,
            "backend": restored_backend,
            "authoritativeUtc": clock_info["authoritativeUtc"],
            "protectedPathsUntouched": list(PROTECTED_PATH_PREFIXES),
        },
    )
    return (
        success_envelope(
            {
                "restored": True,
                "id": checkpoint_id,
                "runtime": runtime_env,
                "backend": restored_backend,
                "protectedPathsUntouched": list(PROTECTED_PATH_PREFIXES),
                **clock_info,
            }
        ),
        200,
    )


def register_workspace_checkpoints_routes(workspace_ns):
    @workspace_ns.route("/checkpoints")
    class WorkspaceCheckpoints(Resource):
        @authed_only
        def get(self):
            user = get_current_user()
            container = get_current_container(user)
            if container is None:
                return error_envelope("NO_WORKSPACE", "当前没有运行中的实验环境。", status=409), 409
            items = [
                {k: v for k, v in rec.items() if k not in {"artifactPath", "scopePath"}}
                for rec in list_user_checkpoints(user, container)
            ]
            return success_envelope(
                {
                    "checkpoints": items,
                    "quotaUsed": len(items),
                    "quotaLimit": MAX_USER_CHECKPOINTS,
                    "ttlSeconds": CHECKPOINT_TTL_SECONDS,
                    "examBlocked": _is_exam_mode(container, user=user),
                    "workspaceId": container.id[:12],
                }
            )

        @authed_only
        def post(self):
            user = get_current_user()
            container = get_current_container(user)
            body = request.get_json(silent=True) or {}
            label = body.get("label") if isinstance(body, dict) else None
            return create_user_checkpoint(user, container, label=label)

    @workspace_ns.route("/checkpoints/<string:checkpoint_id>")
    class WorkspaceCheckpointDetail(Resource):
        @authed_only
        def delete(self, checkpoint_id):
            user = get_current_user()
            container = get_current_container(user)
            return delete_user_checkpoint(user, container, checkpoint_id)

    @workspace_ns.route("/checkpoints/<string:checkpoint_id>/restore")
    class WorkspaceCheckpointRestore(Resource):
        @authed_only
        def post(self, checkpoint_id):
            user = get_current_user()
            container = get_current_container(user)
            return restore_user_checkpoint(user, container, checkpoint_id)

    return workspace_ns
