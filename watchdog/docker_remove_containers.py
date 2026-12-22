#!/usr/local/bin/python3

import json
import logging
import os
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import docker

OLD_CONTAINER_AGE = timedelta(hours=6)
PREWARM_DEFAULT_AGE = timedelta(minutes=20)
DRYRUN_MAX_AGE = timedelta(seconds=150)
LOCAL_DOCKER_URL = "unix:///var/run/docker.sock"

GUEST_SHUTDOWN_COMMAND = ["/usr/bin/timeout", "45", "python3", "-c", r'''
import pathlib,sys
sys.path.insert(0, '/usr/local/lib/windows-lab')
import start

def running_guest():
    for process in pathlib.Path('/proc').iterdir():
        if not process.name.isdigit():
            continue
        try:
            args = (process / 'cmdline').read_bytes().split(b'\0')
        except OSError:
            continue
        if args and pathlib.PurePosixPath(args[0].decode('utf-8', 'replace')).name.startswith('qemu-system-') and any(b'/var/lib/windows-lab/student.qcow2' in arg for arg in args[1:]):
            return True
    return False

if not running_guest():
    sys.exit(0)
try:
    start.qmp('query-status')
except Exception:
    sys.exit(75)
start.shutdown_guest()
if not running_guest():
    sys.exit(0)
try:
    state = start.qmp('query-status')
except Exception:
    sys.exit(0 if not running_guest() else 75)
sys.exit(0 if state.get('status') == 'shutdown' else 75)
''']


def load_workspace_nodes(path="/var/workspace_nodes.json"):
    try:
        with open(path) as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def target_docker_urls(workspace_nodes):
    if workspace_nodes:
        return [f"tcp://192.168.42.{int(node_id) + 1}:2375" for node_id in workspace_nodes]
    return [LOCAL_DOCKER_URL]


def parse_timestamp(value):
    if not value:
        return None
    normalized = re.sub(r"(\.\d{0,6})\d*Z$", r"\1+00:00", str(value).strip())
    if normalized.endswith("Z"):
        normalized = normalized[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def is_warm_container(container):
    labels = container.labels or {}
    name = getattr(container, "name", "") or ""
    return bool(labels.get("dojo.prewarm_expires_at")) or name.startswith("warm_user_")


def is_warm_expired(container, now):
    labels = container.labels or {}
    expires = parse_timestamp(labels.get("dojo.prewarm_expires_at"))
    if expires is not None:
        return now >= expires
    created = parse_timestamp((container.attrs or {}).get("Created"))
    return created is not None and (now - created) > PREWARM_DEFAULT_AGE


def is_container_expired(container, now):
    labels = container.labels or {}
    expires = parse_timestamp(labels.get("dojo.expires_at"))
    if expires is not None:
        return now >= expires
    created = parse_timestamp((container.attrs or {}).get("Created"))
    return created is not None and (now - created) > OLD_CONTAINER_AGE


def is_dryrun_expired(container, now):
    labels = container.labels or {}
    raw_expires = labels.get("dojo.expires_at")
    if raw_expires is not None:
        text = str(raw_expires).strip()
        if re.fullmatch(r"\d+(?:\.\d+)?", text):
            try:
                return int(float(text)) < int(now.timestamp())
            except (TypeError, ValueError):
                pass
        parsed = parse_timestamp(text)
        if parsed is not None:
            return now >= parsed
    created = parse_timestamp((container.attrs or {}).get("Created"))
    return created is not None and (now - created) > DRYRUN_MAX_AGE


def _cleanup_user_volumes(docker_client, user_id, *, skip_if_active_exists=False):
    if not user_id:
        return
    if skip_if_active_exists:
        try:
            docker_client.containers.get(f"user_{user_id}")
            return
        except docker.errors.NotFound:
            pass
        except docker.errors.DockerException:
            return
    for volume in (str(user_id), f"{user_id}-overlay"):
        try:
            docker_client.volumes.get(volume).remove()
        except (docker.errors.NotFound, docker.errors.APIError):
            pass


def remove_workspace(container, *, docker_client=None, clean_volumes=True):
    labels = container.labels or {}
    is_warm_fn = globals().get("is_warm_container")
    warm = (
        is_warm_fn(container)
        if callable(is_warm_fn)
        else bool(labels.get("dojo.prewarm_expires_at")) or (getattr(container, "name", "") or "").startswith("warm_user_")
    )
    if labels.get("dojo.runtime_environment") == "windows2000" and not warm:
        try:
            code, _ = container.exec_run(GUEST_SHUTDOWN_COMMAND, user="0", demux=False)
            if code:
                logging.warning("Windows guest shutdown did not complete; retaining workspace: %s", container.id)
                return False
        except docker.errors.DockerException as error:
            logging.warning("Windows guest shutdown unavailable; retaining workspace: %s", type(error).__name__)
            return False
        try:
            container.stop(timeout=25)
        except docker.errors.DockerException:
            pass
    try:
        container.remove(force=True)
    except docker.errors.NotFound:
        pass
    cleanup_fn = globals().get("_cleanup_user_volumes")
    if clean_volumes and docker_client is not None and callable(cleanup_fn):
        cleanup_fn(
            docker_client,
            labels.get("dojo.user_id"),
            skip_if_active_exists=warm,
        )
    return True


def remove_old_containers(docker_url, *, now=None, client_factory=None):
    current = now or datetime.now(timezone.utc)
    docker_client = (client_factory or docker.DockerClient)(base_url=docker_url)

    try:
        logging.info("Removing expired docker containers on %s", docker_client.api.base_url)
        containers = docker_client.containers.list(
            all=True,
            filters={"label": "dojo.user_id"},
            ignore_removed=True,
        )

        expired_warm = [c for c in containers if is_warm_container(c) and is_warm_expired(c, current)]
        for container in expired_warm:
            user_id = (container.labels or {}).get("dojo.user_id")
            logging.info(
                "Removing expired warm container %s (user %s) on %s",
                container.id,
                user_id,
                docker_client.api.base_url,
            )
            remove_workspace(container, docker_client=docker_client, clean_volumes=True)

        expired_active = [
            c for c in containers
            if not is_warm_container(c) and is_container_expired(c, current)
        ]
        for container in expired_active:
            user_id = (container.labels or {}).get("dojo.user_id")
            logging.info(
                "Removing expired docker container %s (user %s) on %s",
                container.id,
                user_id,
                docker_client.api.base_url,
            )
            remove_workspace(container, docker_client=docker_client, clean_volumes=True)

        dryrun_containers = docker_client.containers.list(
            all=True,
            filters={"label": "dojo.mode=sandbox_dryrun"},
            ignore_removed=True,
        )
        for container in dryrun_containers:
            if not is_dryrun_expired(container, current):
                continue
            owner_id = (container.labels or {}).get("dojo.owner_id")
            logging.info(
                "Removing expired sandbox dry-run container %s (owner %s) on %s",
                container.id,
                owner_id,
                docker_client.api.base_url,
            )
            try:
                container.remove(force=True)
            except docker.errors.NotFound:
                pass
            except docker.errors.DockerException:
                logging.warning("Failed to remove expired dry-run container %s", container.id)

        logging.info("Finished container sweep on %s", docker_client.api.base_url)
    finally:
        close_fn = getattr(docker_client, "close", None)
        if callable(close_fn):
            close_fn()


def main():
    logging.basicConfig(
        level=logging.INFO,
        format=f"%(asctime)s [{os.path.basename(__file__)}] [%(levelname)s] %(message)s",
    )
    logging.info("Starting")
    urls = target_docker_urls(load_workspace_nodes())
    now = datetime.now(timezone.utc)
    with ThreadPoolExecutor() as executor:
        logging.info("Removing docker containers across %d target(s)", len(urls))
        list(executor.map(lambda url: remove_old_containers(url, now=now), urls))
        logging.info("Removed docker containers")
    logging.info("Finished")


if __name__ == "__main__":
    main()
