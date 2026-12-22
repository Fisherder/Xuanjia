import io
import os
import re
import subprocess
import sys
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

import requests

from utils import file_lock


STORAGE_ROOT = Path(os.environ.get("STORAGE_ROOT", "/data"))
VOLUME_SIZE = os.environ.get("VOLUME_SIZE", "1G")
STORAGE_CONNECT_TIMEOUT = float(os.environ.get("STORAGE_CONNECT_TIMEOUT", "5"))
STORAGE_READ_TIMEOUT = float(os.environ.get("STORAGE_READ_TIMEOUT", "60"))
STORAGE_TIMEOUT = (STORAGE_CONNECT_TIMEOUT, STORAGE_READ_TIMEOUT)
TEMPLATE_HOME_NAME = ".template-home"

_local_host_lock = threading.Lock()
_local_host_cache = {}
_fallback_node_id = uuid.uuid4().hex


def btrfs(*args, **kwargs):
    kwargs.setdefault("check", True)
    return subprocess.run(["btrfs", *args], **kwargs)


def get_local_node_id():
    marker = STORAGE_ROOT / ".homefs-node-id"
    try:
        if marker.exists():
            value = marker.read_text().strip()
            if value:
                return value
        STORAGE_ROOT.mkdir(parents=True, exist_ok=True)
        with file_lock(STORAGE_ROOT / ".homefs-node-id.lock"):
            if marker.exists():
                value = marker.read_text().strip()
                if value:
                    return value
            node_id = uuid.uuid4().hex
            marker.write_text(node_id)
            return node_id
    except OSError:
        return _fallback_node_id


def is_local_storage_host(host):
    if not host:
        return True
    normalized = str(host).strip().lower()
    if normalized in {"localhost", "127.0.0.1", "::1"}:
        return True

    override = os.environ.get("HOMEFS_LOCAL_BYPASS")
    if override is not None:
        return override.strip().lower() in {"1", "true", "yes", "on"}

    workspace_node = os.environ.get("WORKSPACE_NODE")
    if workspace_node is not None and workspace_node != "":
        return workspace_node == "0" and normalized == "192.168.42.1"

    with _local_host_lock:
        cached = _local_host_cache.get(normalized)
    if cached is not None:
        return cached

    local = False
    try:
        response = requests.get(
            f"http://{host}:4201/.homefs-node-id",
            timeout=(1.0, 1.0),
        )
        if response.status_code == 200 and response.text.strip() == get_local_node_id():
            local = True
    except requests.RequestException:
        local = False

    with _local_host_lock:
        _local_host_cache[normalized] = local
    return local


def reset_local_host_cache():
    with _local_host_lock:
        _local_host_cache.clear()


def ensure_template_home():
    template_path = STORAGE_ROOT / TEMPLATE_HOME_NAME
    if template_path.exists():
        return template_path
    STORAGE_ROOT.mkdir(parents=True, exist_ok=True)
    with file_lock(STORAGE_ROOT / f"{TEMPLATE_HOME_NAME}.lock"):
        if not template_path.exists():
            btrfs("subvolume", "create", template_path)
            btrfs("property", "set", template_path, "ro", "true")
    return template_path


def check_volume_storage():
    mounts = Path("/proc/mounts").read_text().splitlines()
    for mount in reversed(mounts):
        _, mount_point, fs_type, *__ = mount.split()
        if mount_point == str(STORAGE_ROOT):
            if fs_type != "btrfs":
                print(f"Error: mount point {STORAGE_ROOT} is not a btrfs filesystem", file=sys.stderr)
                exit(1)
            break
    else:
        print(f"Error: mount point {STORAGE_ROOT} does not exist", file=sys.stderr)
        exit(1)


class BTRFSVolume:
    def __init__(self, name, *, create_dirs=True):
        self.name = name
        if create_dirs:
            self.path.mkdir(parents=True, exist_ok=True)

    def _ensure_snapshots_path(self):
        if not self.snapshots_path.exists():
            self.path.mkdir(parents=True, exist_ok=True)
            btrfs("subvolume", "create", self.snapshots_path)

    def _ensure_overlays_path(self):
        if not self.overlays_path.exists():
            self.path.mkdir(parents=True, exist_ok=True)
            btrfs("subvolume", "create", self.overlays_path)

    @contextmanager
    def active_lock(self, *, blocking=True):
        self.path.mkdir(parents=True, exist_ok=True)
        with file_lock(self.path / ".active.lock", blocking=blocking):
            yield

    def activate(self, host, *, locked=False, skip_remote_activate=False):
        if not locked:
            with self.active_lock():
                return self.activate(host, locked=True, skip_remote_activate=skip_remote_activate)

        if self.active:
            return

        if is_local_storage_host(host):
            snapshot_path = self.latest_snapshot_path or ensure_template_home()
        else:
            snapshot_path = self.fetch(host)

        if not skip_remote_activate:
            response = requests.post(
                f"http://{host}:4201/volume/{self.name}/activate",
                timeout=STORAGE_TIMEOUT,
            )
            try:
                response.raise_for_status()
            except requests.exceptions.HTTPError:
                raise RuntimeError("Failed to activate")

        btrfs("subvolume", "snapshot", snapshot_path, self.active_path)
        btrfs("qgroup", "limit", VOLUME_SIZE, self.active_path)
        return snapshot_path

    def deactivate(self, *, locked=False):
        if not locked:
            with self.active_lock():
                return self.deactivate(locked=True)

        if not self.active:
            return

        snapshot_path = self.snapshot(locked=True)
        btrfs("subvolume", "delete", self.active_path)
        return snapshot_path

    def snapshot(self, *, locked=False):
        self._ensure_snapshots_path()
        now_id = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        snapshot_path = self.snapshots_path / now_id

        def active_snapshot():
            prev_snapshot_path = self.latest_snapshot_path
            btrfs("subvolume", "snapshot", "-r", self.active_path, snapshot_path)
            if prev_snapshot_path is not None:
                diff = self.diff(prev_snapshot_path, snapshot_path)
                if len(diff) == 1:
                    btrfs("subvolume", "delete", snapshot_path)
                    return prev_snapshot_path
            return snapshot_path

        if self.active:
            if locked:
                return active_snapshot()
            try:
                with self.active_lock(blocking=False):
                    return active_snapshot()
            except BlockingIOError:
                pass

        if not self.latest_snapshot_path:
            btrfs("subvolume", "create", snapshot_path)
            btrfs("property", "set", snapshot_path, "ro", "true")

        return self.latest_snapshot_path

    def overlay(self, overlay_name, snapshot_path=None):
        self._ensure_overlays_path()
        snapshot_path = snapshot_path or self.snapshot()
        self.remove_overlay(overlay_name)
        overlay_path = self.overlays_path / overlay_name
        btrfs("subvolume", "snapshot", snapshot_path, overlay_path)
        return overlay_path

    def remove_overlay(self, overlay_name):
        overlay_path = self.overlays_path / overlay_name
        if not overlay_path.exists():
            return
        btrfs("subvolume", "delete", overlay_path)

    def diff(self, snapshot_a, snapshot_b):
        stream_process = subprocess.Popen(
            ["btrfs", "send", "--no-data", "-p", snapshot_a, snapshot_b],
            stdout=subprocess.PIPE,
        )
        try:
            return subprocess.check_output(
                ["btrfs", "receive", "--dump"],
                stdin=stream_process.stdout,
                text=True,
            ).strip().splitlines()
        finally:
            stream_process.wait()

    def send(self, snapshot_path=None, incremental_from=None):
        snapshot_path = snapshot_path or self.snapshot()
        btrfs_send_args = ["btrfs", "send"]
        if incremental_from and (incremental_from_path := self.snapshots_path / incremental_from).exists():
            btrfs_send_args.extend(["-p", incremental_from_path])
        btrfs_send_args.append(snapshot_path)
        return subprocess.check_output(btrfs_send_args)

    def receive(self, stream):
        self._ensure_snapshots_path()
        receive_process = subprocess.Popen(
            ["btrfs", "receive", str(self.snapshots_path)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        while True:
            chunk = stream.read(0x1000)
            if not chunk:
                break
            receive_process.stdin.write(chunk)
        stdout, stderr = receive_process.communicate()
        if receive_process.returncode != 0:
            raise RuntimeError(stderr.decode())
        if match := re.match(r"At subvol (?P<subvol>\S+)", stderr.decode()):
            return self.snapshots_path / match["subvol"]

    def fetch(self, host):
        self._ensure_snapshots_path()
        headers = {}
        if self.latest_snapshot_path:
            headers["If-None-Match"] = self.latest_snapshot_path.name
        response = requests.get(
            f"http://{host}:4201/volume/{self.name}",
            headers=headers,
            timeout=STORAGE_TIMEOUT,
        )
        etag_path = self.snapshots_path / response.headers["ETag"]
        if response.status_code == 304 or etag_path.exists():
            return etag_path
        elif response.status_code == 200:
            return self.receive(io.BytesIO(response.content))
        else:
            raise RuntimeError(f"Failed to get snapshot: {response.status_code}")

    @property
    def path(self):
        return STORAGE_ROOT / self.name

    @property
    def active_path(self):
        return self.path / "active"

    @property
    def active(self):
        return self.active_path.exists()

    @property
    def snapshots_path(self):
        return self.path / "snapshots"

    @property
    def overlays_path(self):
        return self.path / "overlays"

    @property
    def latest_snapshot_path(self):
        if not self.snapshots_path.exists():
            return None
        try:
            return next(reversed(sorted(self.snapshots_path.iterdir())))
        except StopIteration:
            return None
