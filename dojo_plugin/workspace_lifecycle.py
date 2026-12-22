import json
import logging
import os
import re
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

import redis
from flask import current_app, g, has_app_context, request, session

from .workspace_prewarm import (
    create_warm_container,
    get_workspace_redis,
    prewarm_enabled,
)

logger = logging.getLogger(__name__)
LIFECYCLE_MAX_WORKERS = max(4, int(os.getenv("DOJO_WORKSPACE_LIFECYCLE_WORKERS", "16")))
executor = ThreadPoolExecutor(max_workers=LIFECYCLE_MAX_WORKERS, thread_name_prefix="workspace-lifecycle")
_executor_pid = os.getpid()
_executor_lock = threading.Lock()
TTL = 3600
ACTIVE_TTL = 1800
READINESS_READY_TTL = max(60, int(os.getenv("DOJO_WORKSPACE_READINESS_TTL", "3600")))
READINESS_BOOTING_TTL = 1
PROCESS_ID = uuid.uuid4().hex
heartbeats = {}
heartbeat_lock = threading.Lock()


def _get_executor():
    global executor, _executor_pid
    pid = os.getpid()
    if _executor_pid != pid:
        with _executor_lock:
            if _executor_pid != pid:
                executor = ThreadPoolExecutor(
                    max_workers=LIFECYCLE_MAX_WORKERS,
                    thread_name_prefix="workspace-lifecycle",
                )
                _executor_pid = pid
    return executor


def client():
    return get_workspace_redis(decode_responses=True)


def operation_key(operation_id):
    return "workspace:operation:" + operation_id


def operation_done_key(operation_id):
    return "workspace:operation:done:" + operation_id


def readiness_key(container_id):
    return "workspace:readiness:" + str(container_id)


def mark_container_ready(container_id, ready=True):
    if not container_id:
        return
    ttl = READINESS_READY_TTL if ready else READINESS_BOOTING_TTL
    try:
        client().setex(readiness_key(container_id), ttl, "1" if ready else "0")
    except (redis.RedisError, RuntimeError):
        logger.debug("Unable to update readiness cache for container %s", str(container_id)[:12])


def _operation_target(action, body):
    if not isinstance(body, dict):
        body = {}
    if action == "stop":
        return {"action": "stop"}
    if action == "reset":
        return {
            "action": "reset",
            "dojoId": body.get("dojoId"),
            "challengeId": body.get("challengeId"),
            "containerId": body.get("containerId"),
            "scope": body.get("scope"),
            "restoreId": body.get("restoreId"),
        }
    return {
        "action": action,
        "dojo": body.get("dojo"),
        "module": body.get("module"),
        "challenge": body.get("challenge"),
        "practice": bool(body.get("practice")),
        "as_user": body.get("as_user"),
    }


def worker_lease():
    store = client()
    key = f"workspace:operation:worker:{os.getpid()}:{PROCESS_ID}"
    with heartbeat_lock:
        if key not in heartbeats or not heartbeats[key].is_alive():
            store.setex(key, 60, "alive")

            def heartbeat():
                while True:
                    time.sleep(15)
                    try:
                        store.setex(key, 60, "alive")
                    except redis.RedisError:
                        logger.warning("Workspace operation heartbeat is temporarily unavailable")

            thread = threading.Thread(target=heartbeat, daemon=True, name="workspace-operation-heartbeat")
            heartbeats[key] = thread
            thread.start()
    return key


def read_operation(operation_id, user_id):
    if not re.fullmatch(r"[a-f0-9]{32}", str(operation_id or "")):
        return None
    store = client()
    raw = store.get(operation_key(operation_id))
    job = json.loads(raw) if raw else None
    if not job or job.get("userId") != user_id:
        return None
    interrupted = job.get("workerLease") and time.time() - job["startedAt"] > 60 and not store.exists(job["workerLease"])
    if job["status"] == "running" and (interrupted or time.time() - job["updatedAt"] > ACTIVE_TTL):
        job.update(status="failed", phase="failed", error="环境操作已中断，请重新操作。", updatedAt=time.time())
        store.setex(operation_key(operation_id), TTL, json.dumps(job, ensure_ascii=False))
        store.eval(
            "if redis.call('get',KEYS[1]) == ARGV[1] then return redis.call('del',KEYS[1]) else return 0 end",
            1,
            f"workspace:operation:active:{user_id}",
            operation_id,
        )
    return job


def active_operation(user_id):
    operation_id = client().get(f"workspace:operation:active:{user_id}")
    return read_operation(operation_id, user_id) if operation_id else None


def progress(phase, message):
    if not has_app_context():
        return
    operation_id = getattr(g, "workspace_operation_id", None)
    if not operation_id:
        return
    store = client()
    raw = store.get(operation_key(operation_id))
    if raw:
        job = json.loads(raw)
        job.update(phase=phase, message=message, updatedAt=time.time())
        store.setex(operation_key(operation_id), TTL, json.dumps(job, ensure_ascii=False))


def wait_for_operation(operation_id, user_id, timeout=180):
    store = client()
    done_key = operation_done_key(operation_id)
    deadline = time.monotonic() + max(1, float(timeout))
    while True:
        job = read_operation(operation_id, user_id)
        if not job or job.get("status") != "running":
            return job
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return job
        wait_slice = max(1, min(5, int(remaining)))
        try:
            store.blpop(done_key, timeout=wait_slice)
        except redis.RedisError:
            time.sleep(0.25)


def enqueue(callback, user, args, kwargs):
    app = current_app._get_current_object()
    store = client()
    user_id = int(user.id)
    request_id = str(request.headers.get("Idempotency-Key") or uuid.uuid4().hex)
    if not re.fullmatch(r"[a-zA-Z0-9._:-]{8,128}", request_id):
        return {"success": False, "error": "环境操作请求标识无效。"}, 400
    request_key = f"workspace:operation:request:{user_id}:{request_id}"
    replay = store.get(request_key)
    if replay and read_operation(replay, user_id):
        return {"success": True, "accepted": True, "operationId": replay, "replayed": True}, 202

    body = request.get_json(silent=True) or {}
    action = "reset" if request.path.endswith("/reset") else "stop" if request.method == "DELETE" else "restart"
    target = _operation_target(action, body)
    active_key = f"workspace:operation:active:{user_id}"
    operation_id = uuid.uuid4().hex
    if not store.set(active_key, operation_id, nx=True, ex=ACTIVE_TTL):
        existing = active_operation(user_id)
        if existing and existing["status"] == "running":
            if existing.get("target") == target:
                return {
                    "success": True,
                    "accepted": True,
                    "operationId": existing["id"],
                    "phase": existing.get("phase", "queued"),
                    "message": existing.get("message", "请求已接收，正在准备操作…"),
                    "replayed": True,
                }, 202
            return {
                "success": False,
                "error": "已有环境操作正在执行，请等待当前操作完成。",
                "operationId": existing["id"],
            }, 409
        return {"success": False, "error": "环境操作正在收尾，请稍后重试。"}, 409

    job = {
        "id": operation_id,
        "userId": user_id,
        "action": action,
        "target": target,
        "status": "running",
        "phase": "queued",
        "message": "请求已接收，正在准备操作…",
        "startedAt": time.time(),
        "updatedAt": time.time(),
        "workerLease": worker_lease(),
    }
    store.setex(operation_key(operation_id), TTL, json.dumps(job, ensure_ascii=False))
    store.setex(request_key, TTL, operation_id)
    snapshot = dict(session)
    path, method = request.path, request.method

    def run():
        with app.test_request_context(path, method=method, json=body):
            session.update(snapshot)
            g.workspace_operation_id = operation_id
            try:
                value = callback(*args, **kwargs)
                payload, status = value if isinstance(value, tuple) else (value, 200)
                if not isinstance(payload, dict):
                    raise RuntimeError("环境操作返回了无效结果。")
                success = status < 400 and payload.get("success") is True
                job.update(
                    status="succeeded" if success else "failed",
                    phase="completed" if success else "failed",
                    message=payload.get("message")
                    or ("操作完成" if success else payload.get("error") or "环境操作未完成"),
                    result=payload,
                    httpStatus=status,
                    updatedAt=time.time(),
                )
                if not success:
                    job["error"] = payload.get("error") or "环境操作未完成。"
            except Exception:
                logger.exception("Workspace operation failed id=%s user=%s", operation_id, user_id)
                from CTFd.models import db

                db.session.rollback()
                job.update(status="failed", phase="failed", error="环境操作未完成，请稍后重试。", updatedAt=time.time())
            finally:
                try:
                    from CTFd.models import db

                    db.session.remove()
                except Exception:
                    pass
                store.setex(operation_key(operation_id), TTL, json.dumps(job, ensure_ascii=False))
                store.eval(
                    "if redis.call('get',KEYS[1]) == ARGV[1] then return redis.call('del',KEYS[1]) else return 0 end",
                    1,
                    active_key,
                    operation_id,
                )
                try:
                    done_key = operation_done_key(operation_id)
                    store.rpush(done_key, job["status"])
                    store.expire(done_key, 60)
                except redis.RedisError:
                    pass

    try:
        _get_executor().submit(run)
    except Exception:
        store.delete(active_key)
        store.delete(operation_key(operation_id))
        raise
    return {"success": True, "accepted": True, "operationId": operation_id, "phase": "queued", "message": job["message"]}, 202


def schedule_prewarm(user, dojo_challenge, practice=False):
    if not prewarm_enabled():
        return False
    if active_operation(int(user.id)):
        return False
    app = current_app._get_current_object()
    user_id = int(user.id)
    dojo_id = dojo_challenge.dojo_id
    module_index = dojo_challenge.module_index
    challenge_index = dojo_challenge.challenge_index

    def _run_prewarm():
        with app.app_context():
            from CTFd.models import Users, db
            from .api.v1.docker import start_challenge
            from .models import DojoChallenges
            from .utils import user_docker_client

            try:
                target_user = Users.query.get(user_id)
                target_challenge = DojoChallenges.query.filter_by(
                    dojo_id=dojo_id,
                    module_index=module_index,
                    challenge_index=challenge_index,
                ).first()
                if not target_user or not target_challenge:
                    return
                docker_client = user_docker_client(target_user, image_name=target_challenge.image)
                create_warm_container(
                    docker_client,
                    target_user,
                    target_challenge,
                    practice,
                    start_fn=start_challenge,
                )
            except Exception:
                logger.debug("Prewarm skipped for user %s", user_id, exc_info=True)
            finally:
                db.session.remove()

    try:
        _get_executor().submit(_run_prewarm)
        return True
    except Exception:
        return False


PROBE = r'''
import json,pathlib
state=pathlib.Path('/var/lib/windows-lab')
try:
 started_path=state/'started'
 raw=started_path.read_text().strip()
 pid=''
 boot=0.0
 try:
  parsed=json.loads(raw)
 except ValueError:
  parsed=raw
 if isinstance(parsed,dict):
  pid=str(parsed.get('pid') or '').strip()
  boot=float(parsed.get('started_at') or 0) or started_path.stat().st_mtime
 elif isinstance(parsed,int) or (isinstance(parsed,str) and parsed.isdigit()):
  pid=str(parsed).strip()
  boot=started_path.stat().st_mtime
 if not pid.isdigit() or not pathlib.Path('/proc/'+pid).exists():raise ValueError('not running')
 candidates=[state/'ready.json']
 if pathlib.Path('/usr/local/lib/windows-lab/layout-preserve-guest.py').is_file():
  candidates.append(state/'layout-preserve-20261110.json')
 else:
  candidates.append(pathlib.Path('/run/dojo/var/environment-check/result.json'))
 ready=False
 for p in candidates:
  if p.is_file() and p.stat().st_mtime>=boot-1.0:
   try:
    data=json.loads(p.read_text())
   except Exception:
    continue
   if isinstance(data,dict) and (data.get('ready') is True or data.get('ok') is True or str(data.get('status') or '').upper()=='READY'):
    ready=True
    break
 print(json.dumps({'ready':ready}))
except Exception:print(json.dumps({'ready':False}))
'''

VALID_CLIPBOARD_POLICIES = ("bidirectional", "guest_to_host_only", "flag_only", "locked")


def normalize_lifecycle_runtime_env(container):
    if container is None:
        return None
    profile_id = None
    try:
        from .runtime_profiles import container_runtime_profile

        profile_id = container_runtime_profile(container).id
    except Exception:
        labels = getattr(container, "labels", None) or {}
        profile_id = str(labels.get("dojo.runtime_environment") or "").strip().lower()
    if profile_id in {"windows", "windows11", "win11", "win10", "windows10"}:
        return "windows11"
    if profile_id in {"windows2000", "win2000", "w2k"}:
        return "windows2000"
    return "linux"


def resolve_clipboard_policy(container, user=None):
    labels = (getattr(container, "labels", None) or {}) if container is not None else {}
    raw_policy = str(labels.get("dojo.clipboard_policy") or "").strip().lower()
    if raw_policy in VALID_CLIPBOARD_POLICIES:
        return raw_policy
    if str(labels.get("dojo.exam_mode") or "").strip().lower() in {"1", "true", "yes", "on"}:
        return "locked"
    if user is not None:
        try:
            from .models import LearningAttempts, LearningChallengeProfiles

            attempt = (
                LearningAttempts.query.filter_by(user_id=user.id)
                .filter(LearningAttempts.status.in_(["ACTIVE", "RUNNING", "PROVISIONING"]))
                .order_by(LearningAttempts.started.desc())
                .first()
            )
            if attempt is not None:
                mode = str(getattr(attempt, "mode", "") or "").strip().upper()
                data = getattr(attempt, "data", None) or {}
                profile = LearningChallengeProfiles.query.get(attempt.challenge_id)
                hint_policy = (getattr(profile, "hint_policy", None) or {}) if profile is not None else {}
                explicit = str(
                    data.get("clipboardPolicy")
                    or hint_policy.get("clipboardPolicy")
                    or ""
                ).strip().lower()
                if explicit in VALID_CLIPBOARD_POLICIES:
                    return explicit
                if (
                    mode in {"EXAM", "HIGH_STAKES", "GRADED_EXAM"}
                    or data.get("examMode")
                    or data.get("highStakes")
                    or hint_policy.get("examMode")
                    or hint_policy.get("highStakes")
                ):
                    return "locked"
        except Exception:
            pass
    return "bidirectional"


def _checkpoint_count(user, container):
    if container is None or user is None:
        return 0
    try:
        from .api.v1.workspace_checkpoints import count_user_checkpoints

        return int(count_user_checkpoints(user, container))
    except Exception:
        return 0


def runtime_status(user):
    from .utils import get_current_container
    from .runtime_profiles import container_runtime_profile

    operation = active_operation(user.id)
    container = get_current_container(user)
    result = {
        "phase": "stopped",
        "message": "环境已停止，已保存的文件保留",
        "state": "none",
        "workspaceId": None,
        "runtimeEnv": None,
        "clipboardPolicy": "bidirectional",
        "checkpointCount": 0,
        "operation": operation,
    }
    if container is not None:
        labels = container.labels or {}
        result.update(
            workspaceId=container.id[:12],
            state=container.status,
            challengeId=labels.get("dojo.challenge_id"),
            dojoId=labels.get("dojo.dojo_id"),
            moduleId=labels.get("dojo.module_id"),
            expiresAt=labels.get("dojo.expires_at"),
            runtimeEnv=normalize_lifecycle_runtime_env(container),
            clipboardPolicy=resolve_clipboard_policy(container, user=user),
            checkpointCount=_checkpoint_count(user, container),
        )
        if container.status in {"dead", "exited"}:
            result.update(phase="failed", message="环境已退出，请重新启动")
        elif container.status == "running":
            cache_key = readiness_key(container.id)
            store = client()
            cached = store.get(cache_key)
            if cached is None:
                try:
                    if container_runtime_profile(container).family == "windows":
                        probe = container.exec_run(["python3", "-c", PROBE], user="0")
                        ready = probe.exit_code == 0 and json.loads(probe.output).get("ready") is True
                    else:
                        probe = container.exec_run(
                            ["/bin/sh", "-c", "test -f /run/dojo/var/ready -o -f /run/dojo/var/init_ready"],
                            user="0",
                        )
                        ready = probe.exit_code == 0
                except Exception:
                    ready = False
                store.setex(cache_key, READINESS_READY_TTL if ready else READINESS_BOOTING_TTL, "1" if ready else "0")
            else:
                ready = cached == "1"
            result.update(
                phase="ready" if ready else "booting",
                message="环境已就绪" if ready else "客户机正在启动与准备实验文件，请稍候…",
            )
        else:
            result.update(phase="creating", message="正在创建环境…")
    if operation and operation["status"] == "running":
        result.update(phase=operation["phase"], message=operation["message"])
    return result
