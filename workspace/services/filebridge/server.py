#!/usr/bin/python3
from __future__ import annotations

import argparse
import contextlib
import ctypes
import errno
import hashlib
import http.server
import json
import os
import pathlib
import queue
import select
import socketserver
import stat
import struct
import sys
import tempfile
import threading
import time
import urllib.parse
from typing import Any, Iterator

MAX_UPLOAD_BYTES = 50 * 1024 * 1024
MAX_PREFLIGHT_HASH_BYTES = 16 * 1024 * 1024
MAX_PREFLIGHT_PATHS = 64
STREAM_CHUNK_BYTES = 65536
SSE_HEARTBEAT_SECONDS = 15
FORBIDDEN_SEGMENTS = frozenset({"flag", ".ssh"})
PRIVILEGE_LOCK = threading.Lock()

IN_CLOSE_WRITE = 0x00000008
IN_MOVED_TO = 0x00000080
IN_CREATE = 0x00000100
IN_DELETE = 0x00000200
IN_NONBLOCK = 0x00000800
IN_CLOEXEC = 0x00080000


class PolicyGuard:
    def __init__(self, policy_path: pathlib.Path) -> None:
        self.policy_path = policy_path
        self._mtime = -1.0
        self._cached: dict[str, Any] = {}

    def load(self) -> dict[str, Any]:
        try:
            st = self.policy_path.stat()
            if st.st_mtime != self._mtime:
                self._cached = json.loads(self.policy_path.read_text(encoding="utf-8"))
                self._mtime = st.st_mtime
        except OSError:
            return {}
        except (ValueError, TypeError):
            return {"examMode": True, "clipboardPolicy": "locked", "filebridgePolicy": "locked"}
        return self._cached

    def filebridge_blocked(self) -> bool:
        if os.environ.get("AISECEDU_EXAM_MODE", "0") == "1":
            return True
        if os.environ.get("AISECEDU_FILEBRIDGE_BLOCKED", "0") == "1":
            return True
        data = self.load()
        if data.get("examMode") is True or data.get("isHighStakesExam") is True:
            return True
        fb_policy = str(data.get("filebridgePolicy") or "").strip().lower()
        clip_policy = str(data.get("clipboardPolicy") or data.get("clipboard_policy") or "").strip().lower()
        return fb_policy in {"locked", "disabled", "blocked"} or clip_policy == "locked"


@contextlib.contextmanager
def dropped_io_privileges(target_uid: int | None, target_gid: int | None) -> Iterator[None]:
    if target_uid is None or target_gid is None or os.geteuid() != 0:
        yield
        return
    with PRIVILEGE_LOCK:
        orig_uid = os.geteuid()
        orig_gid = os.getegid()
        try:
            os.setegid(target_gid)
            os.seteuid(target_uid)
            yield
        finally:
            os.seteuid(orig_uid)
            os.setegid(orig_gid)


class SafeWorkspaceFS:
    def __init__(self, root: pathlib.Path, io_uid: int | None = None, io_gid: int | None = None) -> None:
        self.root = pathlib.Path(os.path.realpath(str(root)))
        self.io_uid = io_uid
        self.io_gid = io_gid

    def _validate_rel_parts(self, rel_path: str) -> list[str]:
        if "\x00" in rel_path:
            raise PermissionError("NUL byte not permitted in path")
        normalized = rel_path.replace("\\", "/").strip()
        if normalized in {"", ".", "/"}:
            return []
        if normalized.startswith("/") or normalized.startswith("~"):
            normalized = normalized.lstrip("/")
        if normalized == "flag" or normalized.startswith("flag/") or "/flag" in f"/{normalized}":
            raise PermissionError("Access to /flag is strictly prohibited")
        parts: list[str] = []
        for seg in normalized.split("/"):
            if seg in {"", "."}:
                continue
            if seg == "..":
                raise PermissionError("Path traversal is not allowed")
            if seg in FORBIDDEN_SEGMENTS and not parts:
                raise PermissionError("Access to restricted path is not allowed")
            parts.append(seg)
        return parts

    def _open_parent_dir_fd(self, dir_parts: list[str]) -> int:
        flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
        cur_fd = os.open(str(self.root), flags)
        try:
            for seg in dir_parts:
                next_fd = os.open(seg, flags, dir_fd=cur_fd)
                os.close(cur_fd)
                cur_fd = next_fd
            return cur_fd
        except Exception:
            os.close(cur_fd)
            raise

    def _assert_within_root(self, candidate: pathlib.Path) -> pathlib.Path:
        resolved = pathlib.Path(os.path.realpath(str(candidate)))
        root_str = str(self.root)
        res_str = str(resolved)
        if res_str != root_str and not res_str.startswith(root_str + os.sep):
            raise PermissionError("Resolved path escaped workspace root")
        return resolved

    def list_tree(self, rel_path: str) -> list[dict[str, Any]]:
        parts = self._validate_rel_parts(rel_path)
        with dropped_io_privileges(self.io_uid, self.io_gid):
            dir_fd = self._open_parent_dir_fd(parts)
            try:
                target = self.root.joinpath(*parts) if parts else self.root
                self._assert_within_root(target)
                entries: list[dict[str, Any]] = []
                for name in sorted(os.listdir(dir_fd)):
                    if name.startswith(".aisecedu-tmp-"):
                        continue
                    try:
                        st = os.lstat(name, dir_fd=dir_fd)
                    except OSError:
                        continue
                    is_link = stat.S_ISLNK(st.st_mode)
                    is_dir = stat.S_ISDIR(st.st_mode)
                    rel_child = "/".join([*parts, name])
                    entries.append({
                        "name": name,
                        "path": rel_child,
                        "type": "symlink" if is_link else ("dir" if is_dir else "file"),
                        "size": st.st_size,
                        "mtime": st.st_mtime,
                        "isSymlink": is_link,
                    })
                return entries
            finally:
                os.close(dir_fd)

    def write_file_atomic(self, rel_path: str, stream, content_length: int) -> dict[str, Any]:
        if content_length < 0 or content_length > MAX_UPLOAD_BYTES:
            raise ValueError(f"Upload size exceeds limit ({MAX_UPLOAD_BYTES} bytes)")
        parts = self._validate_rel_parts(rel_path)
        if not parts:
            raise ValueError("Target file path is required")
        filename = parts[-1]
        parent_parts = parts[:-1]
        with dropped_io_privileges(self.io_uid, self.io_gid):
            parent_dir = self.root.joinpath(*parent_parts) if parent_parts else self.root
            if parent_parts:
                cur = self.root
                for seg in parent_parts:
                    cur = cur / seg
                    if cur.is_symlink():
                        raise PermissionError("Symlink directory component rejected")
                    cur.mkdir(exist_ok=True)
            self._assert_within_root(parent_dir)
            dir_fd = self._open_parent_dir_fd(parent_parts)
            tmp_name = f".aisecedu-tmp-{os.getpid()}-{threading.get_ident()}-{time.time_ns()}"
            tmp_fd = -1
            try:
                try:
                    existing_st = os.lstat(filename, dir_fd=dir_fd)
                    if stat.S_ISLNK(existing_st.st_mode) or stat.S_ISDIR(existing_st.st_mode):
                        raise PermissionError("Cannot overwrite symlink or directory")
                except FileNotFoundError:
                    pass

                open_flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0)
                tmp_fd = os.open(tmp_name, open_flags, 0o644, dir_fd=dir_fd)
                digest = hashlib.sha256()
                written = 0
                remaining = content_length
                while remaining > 0:
                    chunk = stream.read(min(STREAM_CHUNK_BYTES, remaining))
                    if not chunk:
                        break
                    written += len(chunk)
                    if written > MAX_UPLOAD_BYTES:
                        raise ValueError("Upload exceeded maximum allowed size")
                    digest.update(chunk)
                    view = memoryview(chunk)
                    while view:
                        n = os.write(tmp_fd, view)
                        view = view[n:]
                    remaining -= len(chunk)
                os.fsync(tmp_fd)
                os.close(tmp_fd)
                tmp_fd = -1
                os.replace(tmp_name, filename, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
                return {
                    "ok": True,
                    "path": "/".join(parts),
                    "size": written,
                    "sha256": digest.hexdigest(),
                }
            except Exception:
                if tmp_fd >= 0:
                    os.close(tmp_fd)
                try:
                    os.unlink(tmp_name, dir_fd=dir_fd)
                except OSError:
                    pass
                raise
            finally:
                os.close(dir_fd)

    def open_file_for_download(self, rel_path: str) -> tuple[int, int, str, str]:
        parts = self._validate_rel_parts(rel_path)
        if not parts:
            raise ValueError("Target file path is required")
        filename = parts[-1]
        parent_parts = parts[:-1]
        with dropped_io_privileges(self.io_uid, self.io_gid):
            dir_fd = self._open_parent_dir_fd(parent_parts)
            try:
                self._assert_within_root(self.root.joinpath(*parent_parts) if parent_parts else self.root)
                flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
                fd = os.open(filename, flags, dir_fd=dir_fd)
                st = os.fstat(fd)
                if not stat.S_ISREG(st.st_mode):
                    os.close(fd)
                    raise PermissionError("Only regular files can be downloaded")
                digest = hashlib.sha256()
                with os.fdopen(os.dup(fd), "rb") as reader:
                    while True:
                        blk = reader.read(STREAM_CHUNK_BYTES)
                        if not blk:
                            break
                        digest.update(blk)
                os.lseek(fd, 0, os.SEEK_SET)
                return fd, st.st_size, filename, digest.hexdigest()
            finally:
                os.close(dir_fd)

    def _has_symlink_ancestor(self, dir_parts: list[str]) -> bool:
        cur = self.root
        for seg in dir_parts:
            cur = cur / seg
            try:
                st = cur.lstat()
            except OSError:
                return False
            if stat.S_ISLNK(st.st_mode):
                return True
        return False

    def preflight_path(
        self,
        rel_path: str,
        *,
        max_hash_bytes: int = MAX_PREFLIGHT_HASH_BYTES,
    ) -> dict[str, Any]:
        parts = self._validate_rel_parts(rel_path)
        if not parts:
            raise ValueError("Target file path is required")
        if any(seg.lower() in FORBIDDEN_SEGMENTS for seg in parts):
            raise PermissionError("Access to restricted path is not allowed")
        clean_path = "/".join(parts)
        filename = parts[-1]
        parent_parts = parts[:-1]

        def _entry(
            *,
            exists: bool,
            status: str,
            size_bytes: int | None = None,
            mtime: float | None = None,
            sha256_hex: str | None = None,
            is_symlink: bool = False,
            error: str | None = None,
        ) -> dict[str, Any]:
            return {
                "path": clean_path,
                "exists": exists,
                "status": status,
                "sizeBytes": size_bytes,
                "mtime": mtime,
                "sha256": sha256_hex,
                "sha256Short": sha256_hex[:16] if sha256_hex else None,
                "isSymlink": is_symlink,
                "error": error,
            }

        with dropped_io_privileges(self.io_uid, self.io_gid):
            try:
                dir_fd = self._open_parent_dir_fd(parent_parts)
            except FileNotFoundError:
                return _entry(exists=False, status="missing")
            except OSError as exc:
                if exc.errno in {errno.ELOOP, errno.ENOTDIR}:
                    if self._has_symlink_ancestor(parent_parts):
                        return _entry(exists=False, status="forbidden", is_symlink=True, error="symlink_not_allowed")
                    return _entry(exists=False, status="missing")
                if exc.errno in {errno.EACCES, errno.EPERM}:
                    return _entry(exists=False, status="forbidden", error="permission_denied")
                raise

            try:
                self._assert_within_root(self.root.joinpath(*parent_parts) if parent_parts else self.root)
                try:
                    lst = os.lstat(filename, dir_fd=dir_fd)
                except FileNotFoundError:
                    return _entry(exists=False, status="missing")
                if stat.S_ISLNK(lst.st_mode):
                    return _entry(exists=False, status="forbidden", is_symlink=True, error="symlink_not_allowed")
                if stat.S_ISDIR(lst.st_mode):
                    return _entry(exists=True, status="not_regular_file", mtime=lst.st_mtime, error="target_is_directory")
                if not stat.S_ISREG(lst.st_mode):
                    return _entry(exists=False, status="forbidden", error="not_regular_file")

                open_flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
                try:
                    fd = os.open(filename, open_flags, dir_fd=dir_fd)
                except FileNotFoundError:
                    return _entry(exists=False, status="missing")
                except OSError as exc:
                    if exc.errno == errno.ELOOP:
                        return _entry(exists=False, status="forbidden", is_symlink=True, error="symlink_not_allowed")
                    if exc.errno in {errno.EACCES, errno.EPERM}:
                        return _entry(exists=False, status="forbidden", error="permission_denied")
                    raise

                try:
                    fst = os.fstat(fd)
                    if not stat.S_ISREG(fst.st_mode):
                        return _entry(exists=False, status="forbidden", error="not_regular_file")
                    if fst.st_size > max_hash_bytes:
                        return _entry(
                            exists=True,
                            status="too_large",
                            size_bytes=fst.st_size,
                            mtime=fst.st_mtime,
                            error=f"file_exceeds_max_bytes:{max_hash_bytes}",
                        )
                    digest = hashlib.sha256()
                    total_bytes = 0
                    with os.fdopen(fd, "rb") as reader:
                        fd = -1
                        while True:
                            chunk = reader.read(STREAM_CHUNK_BYTES)
                            if not chunk:
                                break
                            total_bytes += len(chunk)
                            if total_bytes > max_hash_bytes:
                                return _entry(
                                    exists=True,
                                    status="too_large",
                                    size_bytes=total_bytes,
                                    mtime=fst.st_mtime,
                                    error=f"file_exceeds_max_bytes:{max_hash_bytes}",
                                )
                            digest.update(chunk)
                    return _entry(
                        exists=True,
                        status="ready",
                        size_bytes=total_bytes,
                        mtime=fst.st_mtime,
                        sha256_hex=digest.hexdigest(),
                    )
                finally:
                    if fd >= 0:
                        os.close(fd)
            finally:
                os.close(dir_fd)

    def preflight_paths(
        self,
        rel_paths: list[str],
        *,
        max_hash_bytes: int = MAX_PREFLIGHT_HASH_BYTES,
    ) -> dict[str, Any]:
        if not rel_paths:
            raise ValueError("At least one target path is required")
        if len(rel_paths) > MAX_PREFLIGHT_PATHS:
            raise ValueError(f"Too many preflight paths (max {MAX_PREFLIGHT_PATHS})")
        items = [self.preflight_path(p, max_hash_bytes=max_hash_bytes) for p in rel_paths]
        return {
            "ok": True,
            "root": str(self.root),
            "files": items,
            "summary": {
                "total": len(items),
                "existing": sum(1 for item in items if item["status"] == "ready"),
                "missing": sum(1 for item in items if item["status"] == "missing"),
                "forbidden": sum(1 for item in items if item["status"] == "forbidden"),
                "tooLarge": sum(1 for item in items if item["status"] == "too_large"),
            },
        }

    def delete_file(self, rel_path: str) -> dict[str, Any]:
        parts = self._validate_rel_parts(rel_path)
        if not parts:
            raise ValueError("Target file path is required")
        filename = parts[-1]
        parent_parts = parts[:-1]
        with dropped_io_privileges(self.io_uid, self.io_gid):
            dir_fd = self._open_parent_dir_fd(parent_parts)
            try:
                st = os.lstat(filename, dir_fd=dir_fd)
                if stat.S_ISLNK(st.st_mode) or stat.S_ISDIR(st.st_mode):
                    raise PermissionError("Refusing to delete symlink or directory")
                os.unlink(filename, dir_fd=dir_fd)
                return {"ok": True, "path": "/".join(parts)}
            finally:
                os.close(dir_fd)


class TelemetryBroker:
    """Trust Level 1 UI-guidance broker. Never reads /flag and never scores submissions."""

    def __init__(self, watch_root: pathlib.Path, runtime_name: str, policy_guard: PolicyGuard) -> None:
        self.watch_root = pathlib.Path(os.path.realpath(str(watch_root)))
        self.runtime_name = runtime_name
        self.policy_guard = policy_guard
        self._subscribers: list[queue.Queue[tuple[str, dict[str, Any]]]] = []
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._known_files: dict[str, tuple[int, float]] = {}

    def subscribe(self) -> queue.Queue[tuple[str, dict[str, Any]]]:
        q: queue.Queue[tuple[str, dict[str, Any]]] = queue.Queue(maxsize=128)
        with self._lock:
            self._subscribers.append(q)
        return q

    def unsubscribe(self, q: queue.Queue[tuple[str, dict[str, Any]]]) -> None:
        with self._lock:
            if q in self._subscribers:
                self._subscribers.remove(q)

    def publish(self, event_name: str, payload: dict[str, Any]) -> None:
        enriched = {
            "trustLevel": 1,
            "uiGuidanceOnly": True,
            "runtime": self.runtime_name,
            "ts": time.time(),
            **payload,
        }
        with self._lock:
            targets = list(self._subscribers)
        for q in targets:
            try:
                q.put_nowait((event_name, enriched))
            except queue.Full:
                try:
                    q.get_nowait()
                    q.put_nowait((event_name, enriched))
                except queue.Empty:
                    pass

    def _emit_file_event(self, rel_path: str, action: str) -> None:
        norm = rel_path.replace("\\", "/").lstrip("/")
        if not norm or norm == "flag" or norm.startswith("flag/") or "/flag" in f"/{norm}":
            return
        full = self.watch_root / norm
        size = 0
        sha256_prefix = ""
        try:
            st = full.lstat()
            if stat.S_ISREG(st.st_mode) and not stat.S_ISLNK(st.st_mode):
                size = st.st_size
                if size <= 16 * 1024 * 1024:
                    h = hashlib.sha256()
                    with full.open("rb") as fh:
                        while True:
                            chunk = fh.read(STREAM_CHUNK_BYTES)
                            if not chunk:
                                break
                            h.update(chunk)
                    sha256_prefix = h.hexdigest()[:16]
        except OSError:
            pass
        self.publish(
            "stage.evidence",
            {
                "kind": action,
                "path": norm,
                "sizeBytes": size,
                "sha256Prefix": sha256_prefix,
                "state": "evidence_detected",
            },
        )

    def _run_inotify_loop(self) -> bool:
        if not sys.platform.startswith("linux"):
            return False
        try:
            libc = ctypes.CDLL("libc.so.6", use_errno=True)
            inotify_fd = libc.inotify_init1(IN_NONBLOCK | IN_CLOEXEC)
            if inotify_fd < 0:
                return False
        except Exception:
            return False

        watches: dict[int, pathlib.Path] = {}
        mask = IN_CLOSE_WRITE | IN_MOVED_TO | IN_CREATE | IN_DELETE

        def add_watch_tree(base: pathlib.Path) -> None:
            for root_dir, dirs, _ in os.walk(base, followlinks=False):
                dirs[:] = [d for d in dirs if not d.startswith(".") and d not in FORBIDDEN_SEGMENTS]
                p = pathlib.Path(root_dir)
                wd = libc.inotify_add_watch(inotify_fd, os.fsencode(str(p)), mask)
                if wd >= 0:
                    watches[wd] = p

        try:
            add_watch_tree(self.watch_root)
            while not self._stop.is_set():
                readable, _, _ = select.select([inotify_fd], [], [], 1.0)
                if not readable:
                    continue
                data = os.read(inotify_fd, 8192)
                offset = 0
                while offset + 16 <= len(data):
                    wd, ev_mask, _, name_len = struct.unpack_from("iIII", data, offset)
                    offset += 16
                    raw_name = data[offset : offset + name_len].rstrip(b"\x00")
                    offset += name_len
                    if not raw_name:
                        continue
                    name = raw_name.decode("utf-8", errors="ignore")
                    if name.startswith(".aisecedu-tmp-"):
                        continue
                    base = watches.get(wd)
                    if base is None:
                        continue
                    full = base / name
                    try:
                        rel = str(full.relative_to(self.watch_root))
                    except ValueError:
                        continue
                    if full.is_dir() and not full.is_symlink():
                        add_watch_tree(full)
                        continue
                    action = "file_deleted" if (ev_mask & IN_DELETE) else "file_hash_changed"
                    self._emit_file_event(rel, action)
            return True
        except Exception:
            return False
        finally:
            os.close(inotify_fd)

    def _run_poll_loop(self) -> None:
        while not self._stop.is_set():
            current: dict[str, tuple[int, float]] = {}
            try:
                for root_dir, dirs, files in os.walk(self.watch_root, followlinks=False):
                    dirs[:] = [d for d in dirs if not d.startswith(".") and d not in FORBIDDEN_SEGMENTS]
                    for fname in files:
                        if fname.startswith(".aisecedu-tmp-"):
                            continue
                        full = pathlib.Path(root_dir) / fname
                        try:
                            st = full.lstat()
                            if not stat.S_ISREG(st.st_mode):
                                continue
                            rel = str(full.relative_to(self.watch_root))
                            sig = (st.st_size, st.st_mtime)
                            current[rel] = sig
                            if rel not in self._known_files:
                                self._emit_file_event(rel, "file_exists")
                            elif self._known_files[rel] != sig:
                                self._emit_file_event(rel, "file_hash_changed")
                        except OSError:
                            continue
            except OSError:
                pass
            self._known_files = current
            self._stop.wait(1.0)

    def start(self) -> threading.Thread:
        def runner() -> None:
            if not self._run_inotify_loop():
                self._run_poll_loop()

        t = threading.Thread(target=runner, name="aisecedu-telemetry-watcher", daemon=True)
        t.start()
        return t

    def stop(self) -> None:
        self._stop.set()


class ThreadingHTTPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def parse_preflight_paths(params: dict[str, list[str]]) -> list[str]:
    raw_values = params.get("paths") or params.get("path") or []
    result: list[str] = []
    seen: set[str] = set()
    for raw in raw_values:
        for part in str(raw).split(","):
            cleaned = part.strip()
            if cleaned and cleaned not in seen:
                seen.add(cleaned)
                result.append(cleaned)
    return result


def make_filebridge_handler(fs: SafeWorkspaceFS, policy: PolicyGuard, broker: TelemetryBroker):
    class FileBridgeHandler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt: str, *args: Any) -> None:
            return

        def _send_json(self, code: int, payload: dict[str, Any]) -> None:
            body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)

        def _reject_if_blocked(self) -> bool:
            if policy.filebridge_blocked():
                self._send_json(403, {"error": "FILE_BRIDGE_BLOCKED_BY_EXAM_POLICY"})
                return True
            return False

        def do_GET(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path == "/healthz":
                self._send_json(200, {"ok": True, "service": "filebridge", "blocked": policy.filebridge_blocked()})
                return
            if self._reject_if_blocked():
                return
            params = urllib.parse.parse_qs(parsed.query)
            rel_path = (params.get("path") or [""])[0]
            try:
                if parsed.path == "/preflight":
                    target_paths = parse_preflight_paths(params)
                    self._send_json(200, fs.preflight_paths(target_paths))
                    return
                if parsed.path == "/files/tree":
                    self._send_json(200, {"ok": True, "path": rel_path, "entries": fs.list_tree(rel_path)})
                    return
                if parsed.path == "/files/download":
                    fd, size, filename, sha256_hex = fs.open_file_for_download(rel_path)
                    try:
                        self.send_response(200)
                        self.send_header("Content-Type", "application/octet-stream")
                        self.send_header("Content-Length", str(size))
                        self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
                        self.send_header("X-Content-Type-Options", "nosniff")
                        self.send_header("X-File-SHA256", sha256_hex)
                        self.send_header("Cache-Control", "no-store")
                        self.end_headers()
                        with os.fdopen(fd, "rb") as reader:
                            fd = -1
                            while True:
                                chunk = reader.read(STREAM_CHUNK_BYTES)
                                if not chunk:
                                    break
                                self.wfile.write(chunk)
                    finally:
                        if fd >= 0:
                            os.close(fd)
                    return
                self._send_json(404, {"error": "not_found"})
            except PermissionError as exc:
                self._send_json(403, {"error": str(exc)})
            except FileNotFoundError:
                self._send_json(404, {"error": "file_not_found"})
            except ValueError as exc:
                self._send_json(400, {"error": str(exc)})
            except OSError as exc:
                if exc.errno in {errno.ELOOP, errno.EACCES, errno.EPERM}:
                    self._send_json(403, {"error": str(exc)})
                else:
                    raise

        def _handle_upload(self) -> None:
            if self._reject_if_blocked():
                return
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path != "/files/upload":
                self._send_json(404, {"error": "not_found"})
                return
            params = urllib.parse.parse_qs(parsed.query)
            rel_path = (params.get("path") or [""])[0]
            try:
                length = int(self.headers.get("Content-Length") or "0")
                result = fs.write_file_atomic(rel_path, self.rfile, length)
                broker.publish("stage.evidence", {"kind": "file_uploaded", "path": result["path"], "sizeBytes": result["size"], "state": "evidence_detected"})
                self._send_json(200, result)
            except PermissionError as exc:
                self._send_json(403, {"error": str(exc)})
            except ValueError as exc:
                self._send_json(413 if "size" in str(exc).lower() else 400, {"error": str(exc)})

        def do_PUT(self) -> None:
            self._handle_upload()

        def do_POST(self) -> None:
            self._handle_upload()

        def do_DELETE(self) -> None:
            if self._reject_if_blocked():
                return
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path != "/files/delete":
                self._send_json(404, {"error": "not_found"})
                return
            params = urllib.parse.parse_qs(parsed.query)
            rel_path = (params.get("path") or [""])[0]
            try:
                self._send_json(200, fs.delete_file(rel_path))
            except PermissionError as exc:
                self._send_json(403, {"error": str(exc)})
            except FileNotFoundError:
                self._send_json(404, {"error": "file_not_found"})
            except ValueError as exc:
                self._send_json(400, {"error": str(exc)})

    return FileBridgeHandler


def make_telemetry_handler(broker: TelemetryBroker):
    class TelemetrySSEHandler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt: str, *args: Any) -> None:
            return

        def do_GET(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path == "/healthz":
                body = json.dumps({"ok": True, "service": "telemetry-sse", "trustLevel": 1}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return

            if parsed.path != "/telemetry/stream":
                self.send_response(404)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return

            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache, no-store")
            self.send_header("Connection", "keep-alive")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()

            q = broker.subscribe()
            try:
                hello = json.dumps({"trustLevel": 1, "uiGuidanceOnly": True, "runtime": broker.runtime_name, "ts": time.time()})
                self.wfile.write(f"event: telemetry.hello\ndata: {hello}\n\n".encode("utf-8"))
                self.wfile.flush()
                while True:
                    try:
                        event_name, payload = q.get(timeout=SSE_HEARTBEAT_SECONDS)
                        encoded = json.dumps(payload, separators=(",", ":"))
                        self.wfile.write(f"event: {event_name}\ndata: {encoded}\n\n".encode("utf-8"))
                        self.wfile.flush()
                    except queue.Empty:
                        self.wfile.write(b": ping\n\n")
                        self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass
            finally:
                broker.unsubscribe(q)

    return TelemetrySSEHandler


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="AISecEdu Unified FileBridge (:6085) & Trust L1 Telemetry SSE (:6086)")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--root", default="/home/hacker")
    parser.add_argument("--filebridge-port", type=int, default=6085)
    parser.add_argument("--telemetry-port", type=int, default=6086)
    parser.add_argument("--io-uid", type=int, default=1000)
    parser.add_argument("--io-gid", type=int, default=1000)
    parser.add_argument("--policy-file", default="/run/dojo/var/workspace_policy.json")
    parser.add_argument("--runtime", default="linux")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    root_path = pathlib.Path(args.root)
    root_path.mkdir(parents=True, exist_ok=True)
    io_uid = args.io_uid if args.runtime == "linux" else None
    io_gid = args.io_gid if args.runtime == "linux" else None

    policy = PolicyGuard(pathlib.Path(args.policy_file))
    fs = SafeWorkspaceFS(root_path, io_uid=io_uid, io_gid=io_gid)
    broker = TelemetryBroker(root_path, args.runtime, policy)
    broker.start()

    fb_server = ThreadingHTTPServer((args.host, args.filebridge_port), make_filebridge_handler(fs, policy, broker))
    sse_server = ThreadingHTTPServer((args.host, args.telemetry_port), make_telemetry_handler(broker))

    fb_thread = threading.Thread(target=fb_server.serve_forever, name="filebridge-6085", daemon=True)
    fb_thread.start()
    try:
        sse_server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        broker.stop()
        fb_server.shutdown()
        sse_server.shutdown()


if __name__ == "__main__":
    main()
