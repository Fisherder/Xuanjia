import base64
import datetime
import json
import os
import time
from collections import namedtuple

BoundedExecResult = namedtuple("BoundedExecResult", ["exit_code", "output", "truncated", "timed_out"])

OUTPUT_LIMIT_MARKER = b"\n[OUTPUT_LIMIT_EXCEEDED]\n"
DEFAULT_MAX_OUTPUT_BYTES = 2 * 1024 * 1024


def _kill_exec_process_group(container, exec_id):
    try:
        info = container.client.api.exec_inspect(exec_id)
        pid = info.get("Pid") if isinstance(info, dict) else None
        if not pid or not info.get("Running"):
            return
        # Kill the container-side process group to reap runaway child trees
        container.client.api.exec_start(
            container.client.api.exec_create(
                container.id,
                cmd=[
                    "/bin/sh",
                    "-c",
                    f"pgid=$(ps -o pgid= -p {int(pid)} 2>/dev/null | tr -d ' '); "
                    f"if [ -n \"$pgid\" ] && [ \"$pgid\" -gt 1 ]; then "
                    f"kill -TERM -\"$pgid\" 2>/dev/null; sleep 0.1; kill -KILL -\"$pgid\" 2>/dev/null; "
                    f"else kill -KILL {int(pid)} 2>/dev/null; fi",
                ],
                user="0",
            )["Id"],
            detach=True,
        )
    except Exception:
        pass


def bounded_exec_run(
    container,
    command,
    *,
    user="0",
    workdir=None,
    environment=None,
    max_output_bytes=DEFAULT_MAX_OUTPUT_BYTES,
    wall_timeout=None,
):
    client = getattr(container, "client", None)
    api = getattr(client, "api", None)
    if api is None or not hasattr(api, "exec_create") or not hasattr(api, "exec_start"):
        kwargs = {"user": user, "demux": False}
        if workdir is not None:
            kwargs["workdir"] = workdir
        if environment is not None:
            kwargs["environment"] = environment
        res = container.exec_run(command, **kwargs)
        exit_code = getattr(res, "exit_code", None)
        raw = getattr(res, "output", None)
        if exit_code is None and isinstance(res, tuple) and len(res) == 2:
            exit_code, raw = res
        if isinstance(raw, tuple):
            raw = b"".join(part or b"" for part in raw)
        raw = bytes(raw or b"")
        truncated = len(raw) > max_output_bytes
        if truncated:
            raw = raw[:max_output_bytes] + OUTPUT_LIMIT_MARKER
        return BoundedExecResult(exit_code=exit_code, output=raw, truncated=truncated, timed_out=False)

    create_kwargs = {
        "cmd": command,
        "stdout": True,
        "stderr": True,
        "stdin": False,
        "tty": False,
        "user": user,
    }
    if workdir is not None:
        create_kwargs["workdir"] = workdir
    if environment is not None:
        create_kwargs["environment"] = environment

    exec_obj = api.exec_create(container.id, **create_kwargs)
    exec_id = exec_obj["Id"]
    stream = api.exec_start(exec_id, stream=True, demux=False)

    buf = bytearray()
    truncated = False
    timed_out = False
    deadline = (time.monotonic() + float(wall_timeout)) if wall_timeout else None

    try:
        for chunk in stream:
            if not chunk:
                continue
            if deadline is not None and time.monotonic() >= deadline:
                timed_out = True
                break
            remaining = max_output_bytes - len(buf)
            if len(chunk) > remaining:
                if remaining > 0:
                    buf.extend(chunk[:remaining])
                buf.extend(OUTPUT_LIMIT_MARKER)
                truncated = True
                break
            buf.extend(chunk)
    finally:
        close_fn = getattr(stream, "close", None)
        if callable(close_fn):
            try:
                close_fn()
            except Exception:
                pass
        if truncated or timed_out:
            _kill_exec_process_group(container, exec_id)

    if timed_out:
        exit_code = 124
    else:
        try:
            inspect = api.exec_inspect(exec_id)
            exit_code = inspect.get("ExitCode")
            if exit_code is None and truncated:
                exit_code = 137
        except Exception:
            exit_code = 137 if truncated else None

    return BoundedExecResult(
        exit_code=exit_code,
        output=bytes(buf),
        truncated=truncated,
        timed_out=timed_out,
    )


_PYTHON_SNAPSHOT_SCRIPT = r"""
import base64, datetime, json, os, stat, subprocess, sys

include_files = sys.argv[1] == "1"
max_entries = int(sys.argv[2])
max_content_files = int(sys.argv[3])
max_file_chars = int(sys.argv[4])
content_budget = int(sys.argv[5])

def run_cmd(cmd, as_learner=False, limit=24000, timeout=8):
    def demote():
        os.setgroups([])
        os.setgid(1000)
        os.setuid(1000)
    try:
        proc = subprocess.run(
            ["/bin/sh", "-c", cmd],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=timeout,
            preexec_fn=demote if as_learner else None,
        )
        return {"exitCode": proc.returncode, "output": proc.stdout.decode("utf-8", "replace")[:limit]}
    except Exception as exc:
        return {"exitCode": None, "output": "", "error": str(exc)[:300]}

out = {
    "format": "python-json",
    "identity": run_cmd("printf 'pwd='; pwd; id; uname -a", as_learner=True),
    "processes": run_cmd("ps -eo pid,ppid,user,stat,etime,args --sort=pid 2>/dev/null || true"),
    "ports": run_cmd("ss -lntup 2>/dev/null || netstat -lntup 2>/dev/null || true"),
    "resources": run_cmd("df -h /challenge /home/hacker 2>/dev/null; ulimit -a 2>/dev/null || true", as_learner=True),
    "workspaceChanges": run_cmd("git -C /challenge status --short --untracked-files=all 2>/dev/null || true", as_learner=True),
    "guestProgressRaw": "",
}
try:
    with open("/var/lib/windows-lab/guest-progress.json", "rb") as fh:
        out["guestProgressRaw"] = fh.read(4000).decode("utf-8", "replace")
except OSError:
    pass

if include_files:
    skip_mounts = set()
    try:
        with open("/proc/mounts", "r", encoding="utf-8", errors="replace") as mh:
            for line in mh:
                parts = line.split()
                if len(parts) >= 3 and parts[2] in {"proc", "sysfs", "devtmpfs", "devpts", "cgroup", "cgroup2"}:
                    skip_mounts.add(parts[1])
    except OSError:
        pass

    files_out = []
    symlinks_out = []
    omitted = 0
    used_bytes = 0
    content_count = 0
    available = os.path.isdir("/challenge")
    if available:
        stack = [("/challenge", 0)]
        while stack:
            current_dir, depth = stack.pop()
            if depth > 16 or current_dir in skip_mounts:
                continue
            try:
                entries = sorted(os.scandir(current_dir), key=lambda e: e.name)
            except OSError:
                continue
            subdirs = []
            for entry in entries:
                full_path = entry.path
                if full_path in skip_mounts:
                    continue
                try:
                    lstat_res = entry.stat(follow_symlinks=False)
                except OSError:
                    continue
                mode = lstat_res.st_mode
                mtime_iso = datetime.datetime.utcfromtimestamp(lstat_res.st_mtime).isoformat() + "Z"
                if stat.S_ISLNK(mode):
                    try:
                        target = os.readlink(full_path)[:1000]
                    except OSError:
                        target = ""
                    rel = "." if full_path == "/challenge" else full_path[len("/challenge/"):] if full_path.startswith("/challenge/") else None
                    if rel is not None:
                        symlinks_out.append({"path": rel, "modified": mtime_iso, "target": target})
                elif stat.S_ISDIR(mode):
                    if depth < 16:
                        subdirs.append((full_path, depth + 1))
                elif stat.S_ISREG(mode):
                    if not full_path.startswith("/challenge/"):
                        continue
                    rel = full_path[len("/challenge/"):]
                    if len(files_out) >= max_entries:
                        omitted += 1
                        continue
                    size = int(lstat_res.st_size)
                    item = {"path": rel, "size": size, "modified": mtime_iso, "b64": None}
                    if size <= max_file_chars and content_count < max_content_files and used_bytes + size <= content_budget:
                        try:
                            resolved = os.path.realpath(full_path)
                            if resolved.startswith("/challenge/") and os.path.isfile(resolved):
                                with open(resolved, "rb") as fh:
                                    raw = fh.read(max_file_chars)
                                item["b64"] = base64.b64encode(raw).decode("ascii")
                                used_bytes += len(raw)
                                content_count += 1
                        except OSError:
                            item["unreadable"] = True
                    files_out.append(item)
            for subdir in reversed(subdirs):
                stack.append(subdir)
    out["tree"] = {
        "available": available,
        "files": files_out,
        "symlinks": symlinks_out[:max_entries],
        "omittedFiles": omitted,
    }

sys.stdout.write(json.dumps(out, ensure_ascii=False))
"""

_POSIX_FALLBACK_SCRIPT = r"""
INC="$1"; MAX_E="$2"; MAX_CF="$3"; MAX_FC="$4"; BUDGET="$5"
for py in /run/dojo/bin/python3 /usr/local/bin/python3 /usr/bin/python3; do
  if [ -x "$py" ]; then
    exec "$py" -I -c "$SNAP_PY" "$INC" "$MAX_E" "$MAX_CF" "$MAX_FC" "$BUDGET"
  fi
done
SEP="<<<AISECEDU_SNAP_9f4b2c>>>"
find_bin=/run/dojo/bin/find; [ -x "$find_bin" ] || find_bin=/usr/bin/find
readlink_bin=/run/dojo/bin/readlink; [ -x "$readlink_bin" ] || readlink_bin=/usr/bin/readlink
head_bin=/run/dojo/bin/head; [ -x "$head_bin" ] || head_bin=/usr/bin/head
b64_bin=/run/dojo/bin/base64; [ -x "$b64_bin" ] || b64_bin=/usr/bin/base64
printf '%sIDENTITY\n' "$SEP"
printf 'pwd='; pwd; id; uname -a
printf '\n%sPROCESSES\n' "$SEP"
ps -eo pid,ppid,user,stat,etime,args --sort=pid 2>/dev/null || true
printf '\n%sPORTS\n' "$SEP"
ss -lntup 2>/dev/null || netstat -lntup 2>/dev/null || true
printf '\n%sRESOURCES\n' "$SEP"
df -h /challenge /home/hacker 2>/dev/null; ulimit -a 2>/dev/null || true
printf '\n%sWORKSPACE\n' "$SEP"
git -C /challenge status --short --untracked-files=all 2>/dev/null || true
printf '\n%sGUEST\n' "$SEP"
"$head_bin" -c 4000 /var/lib/windows-lab/guest-progress.json 2>/dev/null || true
if [ "$INC" = "1" ] && [ -d /challenge ]; then
  printf '\n%sFILES\n' "$SEP"
  used=0; cf=0; cnt=0
  "$find_bin" /challenge -maxdepth 16 \( -fstype proc -o -fstype sysfs -o -fstype devtmpfs -o -fstype devpts -o -fstype cgroup -o -fstype cgroup2 \) -prune -o -type f -printf '%s\t%T@\t%p\n' 2>/dev/null | "$head_bin" -n "$MAX_E" | while IFS="$(printf '\t')" read -r fsize fmtime fpath; do
    resolved="$("$readlink_bin" -f -- "$fpath" 2>/dev/null)" || continue
    case "$resolved" in /challenge/*) ;; *) continue ;; esac
    [ -f "$resolved" ] || continue
    b64=""
    if [ "$fsize" -le "$MAX_FC" ] && [ "$cf" -lt "$MAX_CF" ] && [ $((used + fsize)) -le "$BUDGET" ] && [ -x "$b64_bin" ]; then
      b64="$("$head_bin" -c "$MAX_FC" -- "$resolved" 2>/dev/null | "$b64_bin" | tr -d '\n')"
      used=$((used + fsize))
      cf=$((cf + 1))
    fi
    printf '%s\t%s\t%s\t%s\n' "$fsize" "$fmtime" "$fpath" "$b64"
  done
  printf '\n%sSYMLINKS\n' "$SEP"
  "$find_bin" /challenge -maxdepth 16 \( -fstype proc -o -fstype sysfs -o -fstype devtmpfs -o -fstype devpts -o -fstype cgroup -o -fstype cgroup2 \) -prune -o -type l -printf '%T@\t%p\t%l\n' 2>/dev/null | "$head_bin" -n "$MAX_E"
fi
"""

_POSIX_SEP = "<<<AISECEDU_SNAP_9f4b2c>>>"


def _parse_posix_fallback(raw_text, include_files):
    sections = {}
    parts = raw_text.split(_POSIX_SEP)
    for part in parts[1:]:
        header, _, body = part.partition("\n")
        sections[header.strip()] = body

    def _sec(key, limit=24000):
        return {"exitCode": 0, "output": sections.get(key, "")[:limit]}

    parsed = {
        "format": "posix-sh",
        "identity": _sec("IDENTITY"),
        "processes": _sec("PROCESSES"),
        "ports": _sec("PORTS"),
        "resources": _sec("RESOURCES"),
        "workspaceChanges": _sec("WORKSPACE"),
        "guestProgressRaw": sections.get("GUEST", "")[:4000],
    }
    if include_files:
        files_out = []
        for line in sections.get("FILES", "").splitlines():
            if not line:
                continue
            cols = line.split("\t", 3)
            if len(cols) < 3:
                continue
            try:
                size = int(cols[0])
                modified = datetime.datetime.fromtimestamp(float(cols[1]), datetime.timezone.utc).replace(tzinfo=None).isoformat() + "Z"
            except (TypeError, ValueError):
                continue
            absolute = cols[2]
            if not absolute.startswith("/challenge/"):
                continue
            rel = absolute.removeprefix("/challenge/")
            b64_val = cols[3].strip() if len(cols) == 4 and cols[3].strip() else None
            files_out.append({"path": rel, "size": size, "modified": modified, "b64": b64_val})
        symlinks_out = []
        for line in sections.get("SYMLINKS", "").splitlines():
            if not line:
                continue
            cols = line.split("\t", 2)
            if len(cols) < 3:
                continue
            try:
                modified = datetime.datetime.fromtimestamp(float(cols[0]), datetime.timezone.utc).replace(tzinfo=None).isoformat() + "Z"
            except (TypeError, ValueError):
                continue
            absolute = cols[1]
            rel = "." if absolute == "/challenge" else absolute.removeprefix("/challenge/") if absolute.startswith("/challenge/") else None
            if rel is not None:
                symlinks_out.append({"path": rel, "modified": modified, "target": cols[2][:1000]})
        parsed["tree"] = {
            "available": "FILES" in sections,
            "files": files_out,
            "symlinks": symlinks_out,
            "omittedFiles": 0,
        }
    return parsed


def single_shot_container_snapshot(
    container,
    *,
    include_files=True,
    content_budget=80000,
    max_file_chars=24000,
    max_file_entries=500,
    max_content_files=160,
):
    if os.getenv("DOJO_SNAPSHOT_SINGLE_EXEC", "1") == "0":
        return None
    max_bytes = max(DEFAULT_MAX_OUTPUT_BYTES, int(content_budget * 2) + 512 * 1024)
    try:
        res = bounded_exec_run(
            container,
            [
                "/bin/sh",
                "-c",
                _POSIX_FALLBACK_SCRIPT,
                "snapshot-exec",
                "1" if include_files else "0",
                str(int(max_file_entries)),
                str(int(max_content_files)),
                str(int(max_file_chars)),
                str(int(content_budget)),
            ],
            user="0",
            environment={"SNAP_PY": _PYTHON_SNAPSHOT_SCRIPT},
            max_output_bytes=max_bytes,
            wall_timeout=15,
        )
    except Exception:
        return None
    if res.exit_code != 0 or not res.output:
        return None
    text = res.output.decode("utf-8", errors="replace")
    if text.startswith("{"):
        try:
            data = json.loads(text)
            if isinstance(data, dict) and data.get("format") == "python-json":
                return data
        except ValueError:
            pass
    if _POSIX_SEP in text:
        return _parse_posix_fallback(text, include_files)
    return None


def decode_snapshot_tree(tree_payload, *, content_budget, file_view_fn, max_file_entries=500):
    if not isinstance(tree_payload, dict) or not tree_payload.get("available"):
        return {"available": False, "root": "/challenge", "files": [], "omittedFiles": 0, "contentBudget": content_budget}
    result = {
        "available": True,
        "root": "/challenge",
        "files": [],
        "omittedFiles": int(tree_payload.get("omittedFiles") or 0),
        "contentBudget": content_budget,
    }
    used = 0
    for item in tree_payload.get("files") or []:
        if len(result["files"]) >= max_file_entries:
            result["omittedFiles"] += 1
            continue
        rel = str(item.get("path") or "")
        size = int(item.get("size") or 0)
        modified = item.get("modified")
        if item.get("unreadable"):
            result["files"].append({"path": rel, "size": size, "modified": modified, "kind": "unreadable", "content": None})
            continue
        b64 = item.get("b64")
        if isinstance(b64, str):
            try:
                raw = base64.b64decode(b64.encode("ascii"))
                view = file_view_fn(rel, raw, size=size, modified=modified)
                used += len(view.get("content") or "")
                result["files"].append(view)
                continue
            except Exception:
                pass
        result["files"].append({"path": rel, "size": size, "modified": modified, "kind": "unread", "content": None})
    for sym in tree_payload.get("symlinks") or []:
        if len(result["files"]) >= max_file_entries:
            result["omittedFiles"] += 1
            continue
        result["files"].append(
            {
                "path": sym.get("path"),
                "modified": sym.get("modified"),
                "kind": "symlink",
                "target": str(sym.get("target") or "")[:1000],
                "content": None,
            }
        )
    result["includedContentChars"] = used
    return result
