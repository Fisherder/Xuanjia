from __future__ import annotations

import logging
import os
import threading
import time

import docker.errors
from flask import request
from flask_restx import Resource

from CTFd.utils.decorators import authed_only
from CTFd.utils.user import get_current_user

from ...models import DojoChallenges, DojoModules, Dojos
from ...product.preview_guard import is_preview_student_active, preview_write_payload
from ...utils import get_all_containers, get_current_container, user_docker_client
from ...utils.redis_pool import get_redis
from ...workspace_prewarm import (
    PREWARM_TTL_SECONDS,
    create_warm_container,
    host_resources_allow_prewarm,
    is_prewarm_match,
    prewarm_enabled,
    prewarm_windows_golden_cache,
    remove_warm_container,
    warm_container_name,
)

logger = logging.getLogger(__name__)

PREWARM_USER_COOLDOWN_SECONDS = 180
PREWARM_MAX_LOAD_RATIO = 0.75
_LOCAL_RL_LOCK = threading.Lock()
_LOCAL_RL_EXPIRES: dict[int, float] = {}


def reset_local_prewarm_rate_limits() -> None:
    with _LOCAL_RL_LOCK:
        _LOCAL_RL_EXPIRES.clear()


def _acquire_user_prewarm_token(user_id: int) -> tuple[bool, int]:
    key = f"xj:prewarm:rl:{int(user_id)}"
    try:
        client = get_redis(decode_responses=True)
        acquired = bool(client.set(key, "1", nx=True, ex=PREWARM_USER_COOLDOWN_SECONDS))
        if acquired:
            return True, 0
        ttl = client.ttl(key)
        return False, max(1, int(ttl if ttl and ttl > 0 else PREWARM_USER_COOLDOWN_SECONDS))
    except Exception:
        now = time.monotonic()
        with _LOCAL_RL_LOCK:
            exp = _LOCAL_RL_EXPIRES.get(int(user_id), 0.0)
            if now < exp:
                return False, max(1, int(exp - now))
            _LOCAL_RL_EXPIRES[int(user_id)] = now + PREWARM_USER_COOLDOWN_SECONDS
            return True, 0


def _cluster_load_ratio(active_count_fn=None) -> float:
    override = os.getenv("DOJO_CLUSTER_LOAD_RATIO")
    if override is not None and str(override).strip() != "":
        try:
            return max(0.0, float(override))
        except ValueError:
            pass
    max_containers = max(1, int(os.getenv("DOJO_WORKSPACE_MAX_CONTAINERS", "64")))
    try:
        if active_count_fn is not None:
            active = int(active_count_fn())
        else:
            active = len(list(get_all_containers() or []))
        return active / float(max_containers)
    except Exception:
        return 0.0


def _resolve_target_challenge(data: dict):
    dojo_ref = str(data.get("dojo") or data.get("dojoId") or "").strip()
    mod_id = str(data.get("module") or data.get("moduleId") or "").strip()
    chal_raw = data.get("challenge") if data.get("challenge") not in (None, "") else data.get("challengeId")
    chal_id = str(chal_raw if chal_raw is not None else "").strip()
    if not chal_id:
        return None
    if dojo_ref:
        dojo = Dojos.from_id(dojo_ref).first() or Dojos.query.filter_by(id=dojo_ref).first()
        if dojo is None:
            return None
        if mod_id:
            module = DojoModules.query.filter_by(dojo_id=dojo.dojo_id, id=mod_id).first()
            if module is not None:
                found = DojoChallenges.query.filter_by(
                    dojo_id=dojo.dojo_id,
                    module_index=module.module_index,
                    id=chal_id,
                ).first()
                if found is not None:
                    return found
                if chal_id.isdigit():
                    found = DojoChallenges.query.filter_by(
                        dojo_id=dojo.dojo_id,
                        module_index=module.module_index,
                        challenge_id=int(chal_id),
                    ).first()
                    if found is not None:
                        return found
        if chal_id.isdigit():
            found = DojoChallenges.query.filter_by(
                dojo_id=dojo.dojo_id,
                challenge_id=int(chal_id),
            ).first()
            if found is not None:
                return found
        if not mod_id:
            return DojoChallenges.query.filter_by(dojo_id=dojo.dojo_id, id=chal_id).first()
        return None
    if chal_id.isdigit():
        return DojoChallenges.query.filter_by(challenge_id=int(chal_id)).first()
    return None


def _is_windows_challenge(dojo_challenge) -> bool:
    data = getattr(dojo_challenge, "data", None) or {}
    runtime_env = str(data.get("runtimeEnvironment") or data.get("runtime_environment") or "").lower()
    image = str(getattr(dojo_challenge, "image", "") or "").lower()
    return "windows" in runtime_env or "win2000" in runtime_env or "win11" in runtime_env or "windows" in image


def _spawn_prewarm_async(docker_client, user, dojo_challenge, practice: bool, start_fn) -> None:
    def _runner():
        try:
            create_warm_container(
                docker_client,
                user,
                dojo_challenge,
                practice,
                start_fn=start_fn,
                ttl_seconds=PREWARM_TTL_SECONDS,
            )
        except Exception as exc:
            logger.warning("Background workspace prewarm skipped for user %s: %s", getattr(user, "id", None), exc)

    threading.Thread(target=_runner, name=f"prewarm-{getattr(user, 'id', 0)}", daemon=True).start()


def register_workspace_prewarm_route(workspace_ns):
    @workspace_ns.route("/prewarm")
    class WorkspacePrewarm(Resource):
        @authed_only
        def post(self):
            user = get_current_user()
            if is_preview_student_active():
                return preview_write_payload({"state": "SKIPPED_PREVIEW"}), 200

            if not prewarm_enabled():
                return {"success": True, "state": "DISABLED", "ttlSeconds": 0}, 200

            data = request.get_json(silent=True) or {}
            dojo_challenge = _resolve_target_challenge(data)
            if dojo_challenge is None:
                return {"success": False, "error": "目标实训题目不存在"}, 404
            practice = bool(data.get("practice"))

            if _cluster_load_ratio() > PREWARM_MAX_LOAD_RATIO:
                return {"success": True, "state": "SKIPPED_LOAD", "ttlSeconds": 0}, 202

            resource_guard = globals().get("host_resources_allow_prewarm")
            if callable(resource_guard):
                resources_ok, resource_detail = resource_guard()
                if not resources_ok:
                    return {
                        "success": True,
                        "state": "SKIPPED_LOAD",
                        "reason": resource_detail.get("reason"),
                        "ttlSeconds": 0,
                    }, 202

            running = None
            try:
                running = get_current_container(user)
            except Exception:
                running = None
            if running is not None and getattr(running, "status", None) == "running":
                labels = running.labels or {}
                if labels.get("dojo.challenge_id") == dojo_challenge.id:
                    return {"success": True, "state": "READY", "ttlSeconds": PREWARM_TTL_SECONDS}, 200

            if _is_windows_challenge(dojo_challenge):
                allowed, retry_after = _acquire_user_prewarm_token(user.id)
                if not allowed:
                    return {
                        "success": True,
                        "state": "RATE_LIMITED",
                        "retryAfterSeconds": retry_after,
                        "ttlSeconds": 0,
                    }, 200
                fadvise_hook = globals().get("prewarm_windows_golden_cache")
                data_cfg = getattr(dojo_challenge, "data", None) or {}
                raw_env = str(data_cfg.get("runtimeEnvironment") or data_cfg.get("runtime_environment") or "windows11").lower()
                win_env = "windows2000" if "2000" in raw_env else "windows11"
                result = fadvise_hook(runtime_env=win_env) if callable(fadvise_hook) else {"ok": True, "method": "degraded"}
                return {
                    "success": True,
                    "state": "PREWARMING",
                    "strategy": "windows_golden_fadvise",
                    "golden": result,
                    "ttlSeconds": PREWARM_TTL_SECONDS,
                }, 202

            docker_client = user_docker_client(user)
            try:
                existing_warm = docker_client.containers.get(warm_container_name(user))
            except (docker.errors.NotFound, docker.errors.DockerException):
                existing_warm = None

            if existing_warm is not None:
                if is_prewarm_match(existing_warm, user, dojo_challenge, practice):
                    return {"success": True, "state": "READY", "ttlSeconds": PREWARM_TTL_SECONDS}, 200
                remove_warm_container(docker_client, user)

            allowed, retry_after = _acquire_user_prewarm_token(user.id)
            if not allowed:
                return {
                    "success": True,
                    "state": "RATE_LIMITED",
                    "retryAfterSeconds": retry_after,
                    "ttlSeconds": 0,
                }, 200

            from .docker import start_challenge

            _spawn_prewarm_async(docker_client, user, dojo_challenge, practice, start_challenge)
            return {"success": True, "state": "PREWARMING", "ttlSeconds": PREWARM_TTL_SECONDS}, 202

    return workspace_ns
