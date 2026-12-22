#!/usr/bin/env python3

import json
import os
import pathlib
import re
import shlex
import signal
import sys
import threading
import time

import docker
import redis

from mac_docker import MacDockerClient

_workspace_nodes = None
_redis_client = None


def get_workspace_nodes():
    global _workspace_nodes
    if _workspace_nodes is None:
        try:
            data = json.load(pathlib.Path("/var/workspace_nodes.json").open())
            _workspace_nodes = {int(node_id): node_key for node_id, node_key in data.items()}
        except (OSError, ValueError):
            _workspace_nodes = {}
    return _workspace_nodes


def get_redis_client():
    global _redis_client
    if _redis_client is None:
        redis_url = os.environ.get("REDIS_URL")
        if redis_url:
            _redis_client = redis.from_url(redis_url, socket_connect_timeout=2, socket_timeout=2)
    return _redis_client


def get_docker_client(user_id):
    client = get_redis_client()
    image_name = None
    if client is not None:
        try:
            image_name = client.get(f"flask_cache_user_{user_id}-running-image")
        except Exception:
            image_name = None
    workspace_nodes = get_workspace_nodes()
    node_id = list(workspace_nodes.keys())[user_id % len(workspace_nodes)] if workspace_nodes else None
    docker_host = f"tcp://192.168.42.{node_id + 1}:2375" if node_id is not None else "unix:///var/run/docker.sock"

    is_mac = False
    if image_name and b"mac:" in image_name:
        docker_client = MacDockerClient(
            hostname=os.getenv("MAC_HOSTNAME"),
            username=os.getenv("MAC_USERNAME"),
            key_path="/home/hacker/.ssh/key",
        )
        is_mac = True
    else:
        docker_client = docker.DockerClient(base_url=docker_host, tls=False)
    return docker_host, docker_client, is_mac


def is_container_ready(container, *, is_mac=False):
    if not is_mac:
        client = get_redis_client()
        if client is not None:
            try:
                cached = client.get(f"workspace:readiness:{container.id}")
                if cached in (b"1", "1"):
                    return True
            except Exception:
                pass
    try:
        stream, _ = container.get_archive("/run/dojo/var/ready")
    except docker.errors.NotFound:
        return False
    close_fn = getattr(stream, "close", None)
    if callable(close_fn):
        close_fn()
    return True


def kill_exec_on_container_death(container, exec_pid):
    container.wait(condition="not-running")
    try:
        os.kill(exec_pid, signal.SIGTERM)
        time.sleep(0.5)
    except ProcessLookupError:
        pass


def exec_into_container(container, docker_host, execution_target, original_command, tty, *, is_mac=False):
    ssh_entrypoint = "/run/dojo/bin/ssh-entrypoint"
    if is_mac:
        cmd = f"/bin/bash -c {shlex.quote(original_command)}" if original_command else "zsh -i"
        container.execve_shell(cmd, user="1000", use_tty=tty)
        return
    command = [ssh_entrypoint, "-c", original_command] if original_command else [ssh_entrypoint]
    environ = [] if "TERM" not in os.environ else [f"--env=TERM={os.environ['TERM']}"]
    os.execve(
        "/usr/bin/docker",
        [
            "docker",
            "exec",
            "-it" if tty else "-i",
            "--user=1000",
            "--workdir=/challenge",
            "--detach-keys=ctrl-q,ctrl-q",
            *environ,
            execution_target,
            *command,
        ],
        {
            "HOME": os.environ["HOME"],
            "DOCKER_HOST": docker_host,
        },
    )


def main():
    original_command = os.getenv("SSH_ORIGINAL_COMMAND")
    tty = os.getenv("SSH_TTY") is not None
    simple = bool(not tty or original_command)

    def print(*args, **kwargs):
        if simple:
            return
        kwargs.update(file=sys.stderr)
        return __builtins__.print(*args, **kwargs)

    if len(sys.argv) != 2:
        print(f"{sys.argv[0]} <container_name>")
        sys.exit(1)
    container_name = sys.argv[1]
    if not re.fullmatch(r"user_[1-9][0-9]*", container_name):
        __builtins__.print("Invalid workspace identity.", file=sys.stderr)
        return 1
    user_id = int(container_name.split("_")[1])

    docker_host, docker_client, is_mac = get_docker_client(user_id)

    container = None
    try:
        container = docker_client.containers.get(container_name)
    except docker.errors.NotFound:
        pass

    if container is None:
        if not simple and os.environ.get("DOJO_SSH_SERVICE_KEY"):
            try:
                from tui import run_challenge_tui

                if run_challenge_tui(user_id):
                    os.execv(sys.executable, [sys.executable, __file__, container_name])
            except Exception:
                print("Failed to launch challenge tui")
        __builtins__.print("当前没有运行中的题目环境。请在玄甲启动题目后重新连接。", file=sys.stderr)
        return 1

    attempts = 0
    while attempts < 30:
        if attempts != 0:
            docker_host, docker_client, is_mac = get_docker_client(user_id)
            try:
                container = docker_client.containers.get(container_name)
            except docker.errors.NotFound:
                container = None
        status = container.status if container is not None else "uninitialized"

        if status == "running":
            if not is_container_ready(container, is_mac=is_mac):
                status = "initializing"

        if status != "running":
            attempts += 1
            print("\r", " " * 80, f"\rConnecting -- instance status: {status}", end="")
            time.sleep(1)
            continue

        if not is_mac and str(container.labels.get("dojo.user_id")) != str(user_id):
            __builtins__.print("Workspace ownership mismatch; connection refused.", file=sys.stderr)
            return 1
        execution_target = container.id if not is_mac else container_name
        print("\r", " " * 80, "\r已连接你的当前题目环境。")

        runtime = (container.attrs or {}).get("HostConfig", {}).get("Runtime")
        is_kata = (not is_mac) and (runtime == "io.containerd.run.kata.v2")

        if not is_kata:
            close_fn = getattr(docker_client, "close", None)
            if callable(close_fn):
                close_fn()
            exec_into_container(container, docker_host, execution_target, original_command, tty, is_mac=is_mac)
            return 0

        child_pid = os.fork()
        if not child_pid:
            exec_into_container(container, docker_host, execution_target, original_command, tty, is_mac=is_mac)
        else:
            # `docker exec` can hang due to a bug in kata, see https://github.com/pwncollege/dojo/issues/810
            monitor_thread = threading.Thread(
                target=kill_exec_on_container_death,
                args=(container, child_pid),
                daemon=True,
            )
            monitor_thread.start()
            _, exit_status = os.wait()
            return os.waitstatus_to_exitcode(exit_status)
    else:
        __builtins__.print("题目环境尚未准备好。请等待页面显示就绪后重新连接。", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main() or 0)
