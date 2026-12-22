from collections import OrderedDict
import datetime
import hashlib
import io
import logging
import os
import pathlib
import shutil
import tarfile
import threading

import docker.errors
import redis
from flask import current_app, has_app_context

logger = logging.getLogger(__name__)

PREWARM_TTL_SECONDS = max(60, int(os.getenv("DOJO_WORKSPACE_PREWARM_TTL_SECONDS", "1200")))
PREWARM_MAX_CPU_RATIO = min(0.95, max(0.1, float(os.getenv("DOJO_PREWARM_MAX_CPU_RATIO", "0.65"))))
PREWARM_MAX_RAM_RATIO = min(0.95, max(0.1, float(os.getenv("DOJO_PREWARM_MAX_RAM_RATIO", "0.75"))))
PREWARM_MIN_DISK_FREE_RATIO = min(0.8, max(0.05, float(os.getenv("DOJO_PREWARM_MIN_DISK_FREE_RATIO", "0.20"))))
WINDOWS_GOLDEN_DIR = os.getenv("DOJO_WINDOWS_GOLDEN_DIR", "/opt/windows/golden")
L1_ZYGOTE_PREFIX = "warm_zygote_"
L1_MOUNTS_ROOT = os.getenv("DOJO_L1_MOUNTS_ROOT", "/run/dojo/mounts")
TAR_CACHE_MAX_BYTES = max(16 * 1024 * 1024, int(os.getenv("DOJO_CHALLENGE_TAR_CACHE_BYTES", str(256 * 1024 * 1024))))
TAR_CACHE_MAX_ENTRIES = max(16, int(os.getenv("DOJO_CHALLENGE_TAR_CACHE_ENTRIES", "512")))

_pool_lock = threading.Lock()
_redis_pools = {}
_tar_cache_lock = threading.Lock()
_tar_cache = OrderedDict()
_tar_cache_bytes = 0


def reset_redis_pools():
    with _pool_lock:
        for pool in _redis_pools.values():
            try:
                pool.disconnect()
            except Exception:
                pass
        _redis_pools.clear()


def get_workspace_redis(*, decode_responses=True, url=None):
    try:
        from .utils.redis_pool import get_redis

        return get_redis(decode_responses=decode_responses, redis_url=url)
    except (ImportError, TypeError):
        pass

    redis_url = url
    if not redis_url and has_app_context():
        redis_url = current_app.config.get("REDIS_URL")
    if not redis_url:
        redis_url = os.environ.get("REDIS_URL")
    if not redis_url:
        raise RuntimeError("REDIS_URL is not configured")

    key = (os.getpid(), redis_url, bool(decode_responses))
    pool = _redis_pools.get(key)
    if pool is None:
        with _pool_lock:
            pool = _redis_pools.get(key)
            if pool is None:
                pool = redis.ConnectionPool.from_url(
                    redis_url,
                    decode_responses=decode_responses,
                    max_connections=int(os.getenv("DOJO_REDIS_MAX_CONNECTIONS", "64")),
                )
                _redis_pools[key] = pool
    return redis.Redis(connection_pool=pool)


def _parse_float_env(name):
    raw = os.getenv(name)
    if raw is None or not str(raw).strip():
        return None
    try:
        return float(raw)
    except ValueError:
        return None


def collect_host_resource_metrics(disk_path=None):
    cpu_ratio = _parse_float_env("DOJO_HOST_CPU_RATIO")
    if cpu_ratio is None and os.path.isfile("/proc/loadavg"):
        try:
            load_1m = float(pathlib.Path("/proc/loadavg").read_text(encoding="utf-8").split()[0])
            cpu_ratio = load_1m / float(max(1, os.cpu_count() or 1))
        except (OSError, ValueError, IndexError):
            cpu_ratio = None

    ram_ratio = _parse_float_env("DOJO_HOST_RAM_RATIO")
    if ram_ratio is None and os.path.isfile("/proc/meminfo"):
        try:
            mem = {}
            for line in pathlib.Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
                parts = line.split(":")
                if len(parts) == 2:
                    key = parts[0].strip()
                    val = parts[1].strip().split()[0]
                    if key in {"MemTotal", "MemAvailable"} and val.isdigit():
                        mem[key] = int(val)
            if mem.get("MemTotal", 0) > 0 and "MemAvailable" in mem:
                ram_ratio = max(0.0, min(1.0, 1.0 - (mem["MemAvailable"] / float(mem["MemTotal"]))))
        except (OSError, ValueError, IndexError):
            ram_ratio = None

    disk_free_ratio = _parse_float_env("DOJO_HOST_DISK_FREE_RATIO")
    if disk_free_ratio is None:
        target = disk_path or ("/data" if os.path.exists("/data") else "/")
        try:
            usage = shutil.disk_usage(target)
            if usage.total > 0:
                disk_free_ratio = usage.free / float(usage.total)
        except OSError:
            disk_free_ratio = None

    return {
        "cpuRatio": round(cpu_ratio, 4) if cpu_ratio is not None else None,
        "ramRatio": round(ram_ratio, 4) if ram_ratio is not None else None,
        "diskFreeRatio": round(disk_free_ratio, 4) if disk_free_ratio is not None else None,
    }


def host_resources_allow_prewarm(
    metrics=None,
    *,
    max_cpu_ratio=None,
    max_ram_ratio=None,
    min_disk_free_ratio=None,
):
    observed = dict(metrics) if isinstance(metrics, dict) else collect_host_resource_metrics()
    cpu_limit = PREWARM_MAX_CPU_RATIO if max_cpu_ratio is None else float(max_cpu_ratio)
    ram_limit = PREWARM_MAX_RAM_RATIO if max_ram_ratio is None else float(max_ram_ratio)
    disk_floor = PREWARM_MIN_DISK_FREE_RATIO if min_disk_free_ratio is None else float(min_disk_free_ratio)

    cpu = observed.get("cpuRatio")
    if cpu is not None and float(cpu) >= cpu_limit:
        return False, {"reason": "CPU_HIGH", "metrics": observed, "limit": cpu_limit}
    ram = observed.get("ramRatio")
    if ram is not None and float(ram) >= ram_limit:
        return False, {"reason": "RAM_HIGH", "metrics": observed, "limit": ram_limit}
    disk_free = observed.get("diskFreeRatio")
    if disk_free is not None and float(disk_free) <= disk_floor:
        return False, {"reason": "DISK_LOW", "metrics": observed, "limit": disk_floor}
    return True, {"reason": "OK", "metrics": observed}


def prewarm_enabled(*, check_resources=True, metrics=None):
    raw = str(os.getenv("DOJO_WORKSPACE_PREWARM_ENABLED", "1")).strip().lower()
    if raw not in {"1", "true", "yes", "on"}:
        return False
    if check_resources:
        allowed, _ = host_resources_allow_prewarm(metrics=metrics)
        return allowed
    return True


def prewarm_windows_golden_cache(runtime_env="windows11", *, golden_root=None):
    root = pathlib.Path(golden_root or os.getenv("DOJO_WINDOWS_GOLDEN_DIR", WINDOWS_GOLDEN_DIR))
    env_name = str(runtime_env or "windows11").strip().lower()
    candidate_dirs = [root / env_name, root]
    seen = set()
    advised_files = []
    warmed_bytes = 0
    fadvise_fn = getattr(os, "posix_fadvise", None)
    willneed = getattr(os, "POSIX_FADV_WILLNEED", None)
    method = "posix_fadvise" if (fadvise_fn is not None and willneed is not None) else "degraded"

    for directory in candidate_dirs:
        if not directory.is_dir():
            continue
        for filename in ("vm.ram", "course-seed.qcow2", "vars.fd"):
            path = directory / filename
            resolved = str(path.resolve()) if path.exists() else str(path)
            if resolved in seen or not path.is_file():
                continue
            seen.add(resolved)
            size = path.stat().st_size
            advised = False
            if fadvise_fn is not None and willneed is not None and size > 0:
                fd = os.open(str(path), os.O_RDONLY)
                try:
                    fadvise_fn(fd, 0, size, willneed)
                    advised = True
                    warmed_bytes += size
                except OSError:
                    method = "degraded"
                finally:
                    os.close(fd)
            advised_files.append({"path": str(path), "sizeBytes": size, "advised": advised})

    return {
        "ok": True,
        "runtimeEnv": env_name,
        "method": method,
        "warmedBytes": warmed_bytes,
        "files": advised_files,
    }


def l1_zygote_mount_propagation_supported(mounts_root=None):
    if str(os.getenv("DOJO_L1_ZYGOTE_ENABLED", "1")).strip().lower() in {"0", "false", "no", "off"}:
        return False
    root = pathlib.Path(mounts_root or os.getenv("DOJO_L1_MOUNTS_ROOT", L1_MOUNTS_ROOT))
    return root.is_dir() and os.access(str(root), os.W_OK)


def claim_l1_zygote_or_fallback(
    docker_client,
    user,
    dojo_challenge,
    practice,
    *,
    start_fn,
    mounts_root=None,
    expected_image=None,
):
    warm = claim_warm_container(docker_client, user, dojo_challenge, practice)
    if warm is not None:
        return warm, "warm_user"

    if prewarm_enabled() and l1_zygote_mount_propagation_supported(mounts_root=mounts_root):
        try:
            candidates = docker_client.containers.list(
                all=True,
                filters={"label": "dojo.warm_pool=l1_zygote"},
            )
        except Exception:
            candidates = []
        target_name = f"user_{int(user.id)}"
        for candidate in candidates:
            labels = getattr(candidate, "labels", None) or {}
            if labels.get("dojo.warm_claimed") == "1":
                continue
            if expected_image and labels.get("dojo.warm_image") not in {None, expected_image}:
                continue
            if is_prewarm_expired(candidate):
                try:
                    candidate.remove(force=True)
                except Exception:
                    pass
                continue
            try:
                candidate.rename(target_name)
                if getattr(candidate, "status", None) == "paused":
                    candidate.unpause()
                return candidate, "l1_zygote"
            except Exception as exc:
                logger.debug("L1 zygote claim failed, falling back: %s", exc)

    container = start_fn(user, dojo_challenge, practice)
    return container, "degraded_cold"


def warm_container_name(user):
    user_id = int(user.id if hasattr(user, "id") else user)
    return f"warm_user_{user_id}"


def prewarm_expires_at(now=None, ttl_seconds=None):
    base = now or datetime.datetime.now(datetime.timezone.utc)
    ttl = PREWARM_TTL_SECONDS if ttl_seconds is None else max(60, int(ttl_seconds))
    expires = base + datetime.timedelta(seconds=ttl)
    return expires.isoformat().replace("+00:00", "Z")


def parse_utc_timestamp(value):
    if not value:
        return None
    raw = str(value).strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        parsed = datetime.datetime.fromisoformat(raw)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=datetime.timezone.utc)
    return parsed


def is_prewarm_expired(container, now=None):
    labels = container.labels or {}
    expires = parse_utc_timestamp(labels.get("dojo.prewarm_expires_at"))
    if expires is None:
        return True
    current = now or datetime.datetime.now(datetime.timezone.utc)
    return current >= expires


def is_prewarm_match(container, user, dojo_challenge, practice, *, as_user=None, now=None):
    if container is None:
        return False
    status = getattr(container, "status", None)
    paused = bool((getattr(container, "attrs", None) or {}).get("State", {}).get("Paused"))
    if status != "paused" and not paused:
        return False
    if is_prewarm_expired(container, now=now):
        return False
    labels = container.labels or {}
    expected_mode = "privileged" if practice else "standard"
    expected_as_user = str((as_user or user).id)
    return (
        labels.get("dojo.user_id") == str(user.id)
        and labels.get("dojo.as_user_id") == expected_as_user
        and labels.get("dojo.dojo_id") == dojo_challenge.dojo.reference_id
        and labels.get("dojo.module_id") == dojo_challenge.module.id
        and labels.get("dojo.challenge_id") == dojo_challenge.id
        and labels.get("dojo.mode") == expected_mode
    )


def remove_warm_container(docker_client, user):
    try:
        warm = docker_client.containers.get(warm_container_name(user))
    except docker.errors.NotFound:
        return False
    except docker.errors.DockerException:
        return False
    try:
        warm.remove(force=True)
    except docker.errors.NotFound:
        return False
    except docker.errors.DockerException as error:
        logger.warning("Failed to remove warm container for user %s: %s", getattr(user, "id", user), error)
    return True


def claim_warm_container(docker_client, user, dojo_challenge, practice, *, as_user=None, now=None):
    if not prewarm_enabled():
        return None
    if as_user is not None and getattr(as_user, "id", None) != getattr(user, "id", None):
        return None
    warm_name = warm_container_name(user)
    try:
        warm = docker_client.containers.get(warm_name)
    except docker.errors.NotFound:
        return None
    except docker.errors.DockerException:
        return None

    if not is_prewarm_match(warm, user, dojo_challenge, practice, as_user=as_user, now=now):
        try:
            warm.remove(force=True)
        except docker.errors.DockerException:
            pass
        return None

    target_name = f"user_{int(user.id)}"
    try:
        warm.rename(target_name)
        warm.unpause()
    except docker.errors.DockerException as error:
        logger.warning("Failed to claim warm container %s: %s", warm_name, error)
        try:
            warm.remove(force=True)
        except docker.errors.DockerException:
            pass
        return None
    return warm


def _challenge_is_windows(dojo_challenge):
    image = str(getattr(dojo_challenge, "image", "") or "").lower()
    data = getattr(dojo_challenge, "data", None) or {}
    runtime_env = str(data.get("runtimeEnvironment") or data.get("runtime_environment") or "").lower()
    return (
        "windows" in runtime_env
        or "win2000" in runtime_env
        or "win11" in runtime_env
        or "windows" in image
    )


def create_warm_container(docker_client, user, dojo_challenge, practice, *, start_fn, ttl_seconds=None):
    if not prewarm_enabled():
        return None
    if _challenge_is_windows(dojo_challenge):
        data = getattr(dojo_challenge, "data", None) or {}
        runtime_env = str(data.get("runtimeEnvironment") or data.get("runtime_environment") or "windows11").lower()
        prewarm_windows_golden_cache(runtime_env="windows2000" if "2000" in runtime_env else "windows11")
        return None
    try:
        docker_client.containers.get(f"user_{int(user.id)}")
        return None
    except docker.errors.NotFound:
        pass
    try:
        docker_client.containers.get(warm_container_name(user))
        return None
    except docker.errors.NotFound:
        pass

    extra_labels = {"dojo.prewarm_expires_at": prewarm_expires_at(ttl_seconds=ttl_seconds)}
    container = start_fn(
        user,
        dojo_challenge,
        practice,
        container_name_override=warm_container_name(user),
        extra_labels=extra_labels,
    )
    container.pause()
    return container


def is_legacy_tar_challenge(dojo_challenge, resolved_image=None):
    image = resolved_image
    if image is None:
        resolved = dojo_challenge.resolve()
        image = getattr(resolved, "image", "")
    path = getattr(dojo_challenge, "path", None)
    return bool(path is not None and path.exists() and not str(image or "").startswith("challenges.pwn.college/"))


def _legacy_tar_signature(directory, root_dir, file_filter=None):
    resolved_root = root_dir.resolve()
    digest = hashlib.sha256()
    entries = []
    for path in sorted(directory.rglob("*")):
        if file_filter is not None and not file_filter(path):
            continue
        relative_path = path.relative_to(directory)
        if path.is_symlink():
            resolved_path = path.resolve()
            assert resolved_path.is_relative_to(
                resolved_root
            ), f"The symlink {path} points outside of the root directory"
            st = resolved_path.stat()
            entries.append((relative_path, resolved_path, True))
            digest.update(f"L:{relative_path}:{resolved_path}:{st.st_mtime_ns}:{st.st_size}\0".encode())
            if resolved_path.is_dir():
                for child in sorted(resolved_path.rglob("*")):
                    cst = child.stat()
                    digest.update(
                        f"LC:{relative_path}/{child.relative_to(resolved_path)}:{cst.st_mtime_ns}:{cst.st_size}\0".encode()
                    )
        else:
            st = path.stat()
            entries.append((relative_path, path, False))
            digest.update(f"F:{relative_path}:{st.st_mtime_ns}:{st.st_size}:{st.st_mode}\0".encode())
    return digest.hexdigest(), entries


def _normalize_legacy_tarinfo(tarinfo):
    tarinfo.uid = 0
    tarinfo.gid = 0
    tarinfo.uname = "root"
    tarinfo.gname = "root"
    tarinfo.mode = (tarinfo.mode & ~0o7777) | 0o4755
    return tarinfo


def cached_legacy_challenge_tar(directory, *, root_dir, filter=None, filter_key=""):
    global _tar_cache_bytes
    signature, entries = _legacy_tar_signature(directory, root_dir, file_filter=filter)
    cache_key = (str(directory.resolve()), str(root_dir.resolve()), str(filter_key), signature)

    with _tar_cache_lock:
        cached = _tar_cache.get(cache_key)
        if cached is not None:
            _tar_cache.move_to_end(cache_key)
            return io.BytesIO(cached)

    tar_buffer = io.BytesIO()
    with tarfile.open(fileobj=tar_buffer, mode="w") as tar:
        for relative_path, source_path, is_symlink in entries:
            tar.add(
                source_path,
                arcname=str(relative_path),
                recursive=is_symlink,
                filter=_normalize_legacy_tarinfo,
            )
    payload = tar_buffer.getvalue()

    if len(payload) <= TAR_CACHE_MAX_BYTES:
        with _tar_cache_lock:
            existing = _tar_cache.pop(cache_key, None)
            if existing is not None:
                _tar_cache_bytes -= len(existing)
            while _tar_cache and (
                _tar_cache_bytes + len(payload) > TAR_CACHE_MAX_BYTES
                or len(_tar_cache) >= TAR_CACHE_MAX_ENTRIES
            ):
                _, evicted = _tar_cache.popitem(last=False)
                _tar_cache_bytes -= len(evicted)
            _tar_cache[cache_key] = payload
            _tar_cache_bytes += len(payload)

    return io.BytesIO(payload)


def clear_tar_cache():
    global _tar_cache_bytes
    with _tar_cache_lock:
        _tar_cache.clear()
        _tar_cache_bytes = 0
