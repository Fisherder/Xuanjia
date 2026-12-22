import argparse
import json
import os
import signal
import sys
import tempfile
import time
from pathlib import Path

RUN_DIR = Path("/run/dojo/var")


def atomic_write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def write_state(service_name: str, status: str, pid: int | None = None) -> None:
    state_file = RUN_DIR / f"{service_name}.state.json"
    payload = {
        "service": str(service_name),
        "status": status,
        "pid": pid,
        "updated_at": time.time(),
    }
    atomic_write_text(state_file, json.dumps(payload, separators=(",", ":")))


def daemonize(service_name, exec_command):
    try:
        pid = os.fork()
        if pid > 0:
            sys.exit(0)
    except OSError as e:
        sys.stderr.write(f"Fork #1 failed: {e.errno} ({e.strerror})\n")
        sys.exit(1)

    os.setsid()

    try:
        pid = os.fork()
        if pid > 0:
            sys.exit(0)
    except OSError as e:
        sys.stderr.write(f"Fork #2 failed: {e.errno} ({e.strerror})\n")
        sys.exit(1)

    sys.stdout.flush()
    sys.stderr.flush()

    log_file = RUN_DIR / f"{service_name}.log"
    with open("/dev/null", "r") as f:
        os.dup2(f.fileno(), sys.stdin.fileno())
    with open(log_file, "a+") as f:
        os.dup2(f.fileno(), sys.stdout.fileno())
        os.dup2(f.fileno(), sys.stderr.fileno())

    current_pid = os.getpid()
    pid_file = RUN_DIR / f"{service_name}.pid"
    atomic_write_text(pid_file, str(current_pid))
    write_state(service_name, "running", pid=current_pid)

    os.execve(exec_command[0], exec_command, os.environ)


def start_service(service_name, exec_command):
    pid_file = RUN_DIR / f"{service_name}.pid"
    if pid_file.exists():
        try:
            pid = int(pid_file.read_text().strip())
            os.kill(pid, 0)
        except (OSError, ValueError):
            pass
        else:
            print(f"Service {service_name} is already running.")
            return

    service_dir = (RUN_DIR / service_name).parent
    service_dir.mkdir(parents=True, exist_ok=True)

    daemonize(service_name, exec_command)
    print(f"Service {service_name} started.")


def terminate_service(service_name, sig):
    pid_file = RUN_DIR / f"{service_name}.pid"
    if not pid_file.exists():
        print(f"Service {service_name} is not running.")
        return

    try:
        pid = int(pid_file.read_text().strip())
        os.kill(pid, sig)
    except (OSError, ValueError, ProcessLookupError):
        pass

    pid_file.unlink(missing_ok=True)
    write_state(service_name, "stopped", pid=None)
    print(f"Service {service_name} stopped.")


def stop_service(service_name):
    return terminate_service(service_name, signal.SIGTERM)


def kill_service(service_name):
    return terminate_service(service_name, signal.SIGKILL)


def status_service(service_name):
    if (RUN_DIR / service_name).is_dir():
        for pid_file in RUN_DIR.rglob("*.pid"):
            child_name = pid_file.relative_to(RUN_DIR).with_suffix("")
            status_service(child_name)
        return

    pid_file = RUN_DIR / f"{service_name}.pid"
    if pid_file.exists():
        try:
            with pid_file.open("r", encoding="utf-8") as f:
                pid = int(f.read().strip())
            os.kill(pid, 0)
            print(f"Service {service_name} is running with PID {pid}.")
        except (OSError, ValueError):
            print(f"Service {service_name} PID file found, but process is not running.")
    else:
        print(f"Service {service_name} is not running.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Python start-stop-daemon")
    parser.add_argument("command", choices=["start", "stop", "kill", "status"], help="Command to run")
    parser.add_argument("service_name", help="Name of the service")
    parser.add_argument("exec_command", help="Command to execute for the service", nargs=argparse.REMAINDER)
    args = parser.parse_args()

    if args.command == "start":
        start_service(args.service_name, args.exec_command)
    elif args.command == "stop":
        stop_service(args.service_name)
    elif args.command == "kill":
        kill_service(args.service_name)
    elif args.command == "status":
        status_service(args.service_name)
