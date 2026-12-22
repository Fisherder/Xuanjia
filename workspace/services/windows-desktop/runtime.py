#!/usr/bin/python3
import ctypes
import datetime
import fcntl
import hashlib
import hmac
import json
import os
import pathlib
import re
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import time


STATE = pathlib.Path("/var/lib/windows-lab")
ROOT = pathlib.Path("/usr/local/lib/windows-runtime")
GOLDEN_DIR = pathlib.Path(os.environ.get("WINDOWS_SNAPSHOT_DIR", "/opt/windows/golden"))
FILEBRIDGE_SCRIPT = pathlib.Path(os.environ.get("AISECEDU_FILEBRIDGE_SCRIPT", "/usr/local/lib/windows-runtime/filebridge/server.py"))
EDGE_BRIDGE_SCRIPT = ROOT / "edge-stream-bridge" / "bridge.py"
UID = 60000
DEFAULT_UUID = "51dc9b66-281d-42f1-9bfb-344489e36424"
EVIDENCE_SCHEMA_VERSION = "aisecedu.windows-lab-evidence/1.0"
MAX_EVIDENCE_JSON_BYTES = 2 * 1024 * 1024
MAX_COURSEWORK_ARTIFACT_BYTES = 16 * 1024 * 1024
FORBIDDEN_EVIDENCE_NAMES = frozenset({"flag", "flag.txt", ".flag", ".ssh"})
RUNTIME_META_JSON_NAMES = frozenset({"ready.json", "failed.json", "guest-progress.json"})
_FLAG_TOKEN_RE = re.compile(r"pwn\.college\{[^}\s]{1,256}\}")


def atomic_write_json(path: pathlib.Path, payload: dict, mode: int = 0o644) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, separators=(",", ":"))
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp_name, mode)
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def sha256_file(path: pathlib.Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def private_copy(source: pathlib.Path, destination: pathlib.Path) -> None:
    if destination.exists():
        if destination.is_dir():
            shutil.rmtree(destination)
        else:
            destination.unlink()
    if source.is_dir():
        shutil.copytree(source, destination)
        entries = [destination, *destination.rglob("*")]
    else:
        shutil.copyfile(source, destination)
        entries = [destination]
    for entry in entries:
        os.chown(entry, UID, UID)
        entry.chmod(0o700 if entry.is_dir() else 0o600)


def qmp(command: str, arguments: dict | None = None, timeout: float = 15.0):
    with socket.socket(socket.AF_UNIX) as connection:
        connection.settimeout(timeout)
        connection.connect(str(STATE / "qmp.sock"))
        with connection.makefile("rwb") as stream:
            stream.readline()
            for request in (
                {"execute": "qmp_capabilities"},
                {"execute": command, "arguments": arguments or {}},
            ):
                stream.write(json.dumps(request).encode() + b"\n")
                stream.flush()
                while True:
                    raw = stream.readline()
                    if not raw:
                        raise RuntimeError(f"QMP connection closed during {command}")
                    response = json.loads(raw)
                    if "error" in response:
                        raise RuntimeError(response["error"])
                    if "return" in response:
                        break
            return response["return"]


def detect_qemu_capabilities() -> dict:
    caps = {
        "major": 8,
        "minor": 2,
        "version_str": "8.2",
        "dbus_display": False,
        "mapped_ram": False,
        "userfaultfd": False,
        "virtiofsd": shutil.which("virtiofsd") or ("/usr/libexec/virtiofsd" if pathlib.Path("/usr/libexec/virtiofsd").exists() else None),
        "dbus_daemon": shutil.which("dbus-daemon"),
        "zstd": shutil.which("zstd"),
    }
    try:
        out = subprocess.check_output(["/usr/bin/qemu-system-x86_64", "--version"], text=True, timeout=5)
        match = re.search(r"version\s+(\d+)\.(\d+)(?:\.(\d+))?", out)
        if match:
            caps["major"] = int(match.group(1))
            caps["minor"] = int(match.group(2))
            caps["version_str"] = f"{caps['major']}.{caps['minor']}"
            caps["mapped_ram"] = caps["major"] >= 9
    except Exception:
        pass
    try:
        disp = subprocess.check_output(["/usr/bin/qemu-system-x86_64", "-display", "help"], text=True, stderr=subprocess.STDOUT, timeout=5)
        caps["dbus_display"] = bool(re.search(r"(?m)^\s*dbus\b", disp))
    except Exception:
        pass
    caps["userfaultfd"] = probe_userfaultfd()
    return caps


def probe_userfaultfd() -> bool:
    sysctl = pathlib.Path("/proc/sys/vm/unprivileged_userfaultfd")
    if sysctl.exists():
        try:
            if sysctl.read_text().strip() == "0" and os.geteuid() != 0:
                return False
        except OSError:
            return False
    try:
        libc = ctypes.CDLL(None, use_errno=True)
        # x86_64 Linux __NR_userfaultfd = 323; O_CLOEXEC | O_NONBLOCK
        fd = libc.syscall(323, os.O_CLOEXEC | os.O_NONBLOCK)
        if fd >= 0:
            os.close(fd)
            return True
    except Exception:
        pass
    return False


def feature_enabled(env_name: str, marker_name: str, default: bool = False) -> bool:
    raw = os.environ.get(env_name, "auto").strip().lower()
    if raw in {"1", "true", "yes", "on"}:
        return True
    if raw in {"0", "false", "no", "off"}:
        return False
    if (pathlib.Path("/opt/windows") / marker_name).exists():
        return True
    return default


def resolve_golden_snapshot(caps: dict) -> dict | None:
    if os.environ.get("WINDOWS_GOLDEN_SNAPSHOT", "auto").strip().lower() in {"0", "false", "off"}:
        return None
    manifest_path = GOLDEN_DIR / "manifest.json"
    if not manifest_path.is_file():
        return None
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        seed_path = GOLDEN_DIR / manifest.get("disk", "course-seed.qcow2")
        vars_path = GOLDEN_DIR / manifest.get("vars", "vars.fd")
        tpm_path = GOLDEN_DIR / manifest.get("tpm_dir", "swtpm-state")
        ram_name = manifest.get("ram", "vm.ram")
        ram_path = GOLDEN_DIR / ram_name
        zst_path = GOLDEN_DIR / manifest.get("ram_zst", "vm.ram.zst")
        if not (seed_path.is_file() and vars_path.is_file() and tpm_path.is_dir()):
            return None
        expected_hashes = manifest.get("sha256") or {}
        for key, target in (("disk", seed_path), ("vars", vars_path)):
            if key in expected_hashes and sha256_file(target) != expected_hashes[key]:
                sys.stderr.write(f"Golden snapshot SHA-256 mismatch for {key}; falling back to cold boot\n")
                return None
        if caps["mapped_ram"] and ram_path.is_file():
            if "ram" in expected_hashes and sha256_file(ram_path) != expected_hashes["ram"]:
                sys.stderr.write("Golden snapshot SHA-256 mismatch for vm.ram; falling back to cold boot\n")
                return None
            return {
                "mode": "mapped-ram-uffd" if caps["userfaultfd"] else "mapped-ram-multifd",
                "seed": seed_path,
                "vars": vars_path,
                "tpm": tpm_path,
                "ram": ram_path,
                "machine": manifest.get("machine"),
                "uuid": manifest.get("uuid", DEFAULT_UUID),
                "memory_mb": int(manifest.get("memory_mb", 4096)),
                "smp": int(manifest.get("smp", 4)),
            }
        if zst_path.is_file() and caps["zstd"]:
            if "ram_zst" in expected_hashes and sha256_file(zst_path) != expected_hashes["ram_zst"]:
                sys.stderr.write("Golden snapshot SHA-256 mismatch for vm.ram.zst; falling back to cold boot\n")
                return None
            return {
                "mode": "qemu82-zstd",
                "seed": seed_path,
                "vars": vars_path,
                "tpm": tpm_path,
                "ram": zst_path,
                "machine": manifest.get("machine"),
                "uuid": manifest.get("uuid", DEFAULT_UUID),
                "memory_mb": int(manifest.get("memory_mb", 4096)),
                "smp": int(manifest.get("smp", 4)),
            }
        if ram_path.is_file():
            return {
                "mode": "qemu82-file",
                "seed": seed_path,
                "vars": vars_path,
                "tpm": tpm_path,
                "ram": ram_path,
                "machine": manifest.get("machine"),
                "uuid": manifest.get("uuid", DEFAULT_UUID),
                "memory_mb": int(manifest.get("memory_mb", 4096)),
                "smp": int(manifest.get("smp", 4)),
            }
    except Exception as exc:
        sys.stderr.write(f"Golden snapshot resolution failed ({exc}); falling back to cold boot\n")
    return None


def restore_incoming_snapshot(snapshot: dict, caps: dict) -> None:
    mode = snapshot["mode"]
    ram_path = str(snapshot["ram"])
    if mode.startswith("mapped-ram"):
        cap_list = [{"capability": "mapped-ram", "state": True}]
        if mode == "mapped-ram-multifd":
            cap_list.append({"capability": "multifd", "state": True})
            qmp("migrate-set-capabilities", {"capabilities": cap_list})
            qmp("migrate-set-parameters", {"multifd-channels": 4})
        else:
            qmp("migrate-set-capabilities", {"capabilities": cap_list})
        qmp("migrate-incoming", {"uri": f"file:{ram_path}"})
    elif mode == "qemu82-zstd":
        qmp("migrate-incoming", {"uri": f"exec:zstd -dc {ram_path}"})
    else:
        qmp("migrate-incoming", {"uri": f"file:{ram_path}"})

    deadline = time.monotonic() + 20.0
    while time.monotonic() < deadline:
        status = qmp("query-status")
        if status.get("status") in {"paused", "running"}:
            mig = qmp("query-migrate")
            mstate = mig.get("status")
            if mstate == "completed":
                break
            if mstate == "failed":
                raise RuntimeError(f"Incoming snapshot restore failed: {mig}")
        time.sleep(0.05)
    else:
        raise RuntimeError("Incoming snapshot restore timed out")

    qmp("cont")
    try:
        qmp("guest-set-time", {"time": int(time.time() * 1_000_000_000)})
    except Exception:
        pass


def workspace_commands():
    default = pathlib.Path("/nix/var/nix/profiles/dojo-workspace")
    profile = pathlib.Path("/run/windows-workspace")
    (profile / "bin").mkdir(parents=True, exist_ok=True)
    for entry in default.iterdir():
        if entry.name != "bin":
            target = profile / entry.name
            if not target.exists() and not target.is_symlink():
                target.symlink_to(entry)
    for entry in (default / "bin").iterdir():
        target = profile / "bin" / entry.name
        if not target.exists() and not target.is_symlink():
            target.symlink_to(entry)
    for name, target in {
        "dojo-desktop": "/usr/local/bin/windows-desktop",
        "windows-exec": "/usr/local/bin/windows-exec",
        "windows-request": "/usr/local/bin/windows-request",
    }.items():
        link = profile / "bin" / name
        link.unlink(missing_ok=True)
        link.symlink_to(target)
    system = pathlib.Path("/run/current-system/sw")
    system.unlink(missing_ok=True)
    system.symlink_to(profile)


def write_dbus_session_config(path: pathlib.Path, sock_path: pathlib.Path) -> None:
    content = (
        '<!DOCTYPE busconfig PUBLIC "-//freedesktop//DTD D-Bus Bus Configuration 1.0//EN"\n'
        ' "http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd">\n'
        "<busconfig>\n"
        "  <type>session</type>\n"
        f"  <listen>unix:path={sock_path}</listen>\n"
        "  <auth>EXTERNAL</auth>\n"
        "  <policy context=\"default\">\n"
        "    <allow send_destination=\"*\" eavesdrop=\"true\"/>\n"
        "    <allow eavesdrop=\"true\"/>\n"
        "    <allow own=\"*\"/>\n"
        "  </policy>\n"
        "</busconfig>\n"
    )
    path.write_text(content, encoding="utf-8")
    os.chown(path, UID, UID)
    path.chmod(0o600)


def build_qemu_command(
    caps: dict,
    tpm_sock: pathlib.Path,
    dbus_sock: pathlib.Path | None,
    virtiofs_sock: pathlib.Path | None,
    snapshot: dict | None,
) -> tuple[list[str], dict]:
    use_virtio_gpu = feature_enabled("WINDOWS_VIRTIO_GPU", "virtio-gpu-enabled", default=False)
    use_virtio_scsi = feature_enabled("WINDOWS_VIRTIO_SCSI", "virtio-scsi-enabled", default=False)
    use_virtio_serial = feature_enabled("WINDOWS_VIRTIO_SERIAL", "virtio-serial-enabled", default=True)
    use_dbus_display = dbus_sock is not None and caps["dbus_display"]

    default_machine = f"pc-q35-{caps['major']}.{caps['minor']},smm=on" if caps["major"] >= 9 else "pc-q35-8.2,smm=on"
    machine = (snapshot or {}).get("machine") or os.environ.get("WINDOWS_QEMU_MACHINE") or default_machine
    uuid_val = (snapshot or {}).get("uuid") or DEFAULT_UUID
    memory_mb = str((snapshot or {}).get("memory_mb") or os.environ.get("WINDOWS_MEMORY_MB", "4096"))
    smp = str((snapshot or {}).get("smp") or os.environ.get("WINDOWS_SMP", "4"))

    cmd = [
        "/usr/bin/qemu-system-x86_64",
        "-name", "AISecEdu-Windows-Workspace",
        "-enable-kvm",
        "-machine", machine,
        "-cpu", "host",
        "-m", memory_mb,
        "-smp", smp,
        "-uuid", uuid_val,
        "-global", "driver=cfi.pflash01,property=secure,value=on",
        "-drive", "if=pflash,format=raw,unit=0,readonly=on,file=/opt/windows/firmware.fd",
        "-drive", f"if=pflash,format=raw,unit=1,file={STATE}/vars.fd",
        "-chardev", f"socket,id=chrtpm,path={tpm_sock}",
        "-tpmdev", "emulator,id=tpm0,chardev=chrtpm",
        "-device", "tpm-tis,tpmdev=tpm0",
    ]

    if use_virtio_scsi:
        aio_mode = "io_uring" if os.environ.get("WINDOWS_AIO_MODE", "threads") == "io_uring" else "threads"
        cmd.extend([
            "-device", "virtio-scsi-pci,id=scsi0",
            "-drive", f"file={STATE}/student.qcow2,format=qcow2,if=none,id=hd0,aio={aio_mode},cache=writeback,discard=unmap",
            "-device", "scsi-hd,bus=scsi0.0,drive=hd0",
        ])
    else:
        cmd.extend(["-drive", f"file={STATE}/student.qcow2,format=qcow2,if=ide,cache=writeback"])

    # Mandatory air-gap: Windows guests never receive a virtual NIC.
    cmd.extend(["-nic", "none"])

    if use_virtio_gpu:
        cmd.extend(["-device", "virtio-gpu-pci,edid=on,xres=1440,yres=900"])
    else:
        cmd.extend(["-vga", "std"])

    if use_dbus_display:
        cmd.extend(["-display", f"dbus,addr=unix:path={dbus_sock},gl=off"])
    else:
        cmd.extend(["-display", "none"])

    cmd.extend([
        "-vnc", f"unix:{STATE}/vnc.sock,password=on",
        "-qmp", f"unix:{STATE}/qmp.sock,server=on,wait=off",
        "-chardev", f"socket,id=check,path={STATE}/check.sock,server=on,wait=off",
        "-serial", "chardev:check",
        "-chardev", f"socket,id=agent,path={STATE}/agent.sock,server=on,wait=off",
        "-serial", "chardev:agent",
    ])

    if use_virtio_serial:
        cmd.extend([
            "-device", "virtio-serial-pci,id=vser0",
            "-chardev", f"socket,id=vagent,path={STATE}/virtio-agent.sock,server=on,wait=off",
            "-device", "virtserialport,bus=vser0.0,chardev=vagent,name=org.aisecedu.agent.0",
        ])

    if virtiofs_sock is not None:
        cmd.extend([
            "-object", f"memory-backend-memfd,id=mem,size={memory_mb}M,share=on",
            "-numa", "node,memdev=mem",
            "-chardev", f"socket,id=charfs,path={virtiofs_sock}",
            "-device", "vhost-user-fs-pci,queue-size=1024,chardev=charfs,tag=coursework",
        ])

    cmd.extend([
        "-drive", "if=none,id=environment-tools,media=cdrom,readonly=on",
        "-device", "ide-cd,drive=environment-tools,bus=ide.1",
        "-usb", "-device", "usb-tablet",
        "-rtc", "base=utc",
    ])

    if snapshot is not None:
        cmd.extend(["-incoming", "defer"])

    meta = {
        "machine": machine,
        "virtio_gpu": use_virtio_gpu,
        "virtio_scsi": use_virtio_scsi,
        "virtio_serial": use_virtio_serial,
        "virtiofs": virtiofs_sock is not None,
        "display_mode": "dbus" if use_dbus_display else "local-rfb",
        "snapshot_mode": snapshot["mode"] if snapshot else "cold-boot",
    }
    return cmd, meta


def supervise():
    os.umask(0o077)
    started_at = time.time()
    children = []
    caps = detect_qemu_capabilities()
    snapshot = resolve_golden_snapshot(caps)
    tpm_root = pathlib.Path(tempfile.mkdtemp(prefix="aisecedu-windows-tpm-"))
    os.chown(tpm_root, UID, UID)
    private_copy(STATE / "tpm", tpm_root / "state")
    coursework_dir = STATE / "coursework"
    coursework_dir.mkdir(parents=True, exist_ok=True)
    os.chown(coursework_dir, UID, UID)
    coursework_dir.chmod(0o755)

    identity = [
        "/usr/bin/setpriv",
        f"--reuid={UID}",
        f"--regid={UID}",
        "--groups=" + str(os.stat("/dev/kvm").st_gid),
        "--no-new-privs",
    ]

    def launch(command, *, guest_user=False, env=None):
        child = subprocess.Popen((identity if guest_user else []) + command, stdin=subprocess.DEVNULL, env=env)
        children.append(child)
        return child

    def wait_socket(path: pathlib.Path, child, timeout: float = 12.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if child.poll() is not None:
                raise RuntimeError(f"Runtime process exited: {child.returncode}")
            if path.exists():
                return
            time.sleep(0.05)
        raise RuntimeError(f"Timed out waiting for {path.name}")

    def stop(signum, frame):
        raise SystemExit(128 + signum)

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)

    boot_record = {
        "pid": os.getpid(),
        "started_at": started_at,
        "ok": False,
        "ready": False,
        "status": "BOOTING",
        "runtime": "windows11",
        "qemu_version": caps["version_str"],
        "snapshot_mode": snapshot["mode"] if snapshot else "cold-boot",
    }
    atomic_write_json(STATE / "started", boot_record)
    atomic_write_json(STATE / "ready.json", boot_record)

    try:
        tpm = launch(
            [
                "/usr/bin/swtpm", "socket", "--tpm2",
                "--tpmstate", f"dir={tpm_root}/state",
                "--ctrl", f"type=unixio,path={tpm_root}/tpm.sock",
            ],
            guest_user=True,
        )
        wait_socket(tpm_root / "tpm.sock", tpm)

        dbus_sock = None
        if caps["dbus_display"] and caps["dbus_daemon"] and os.environ.get("WINDOWS_DBUS_DISPLAY", "auto") != "0":
            dbus_cfg = STATE / "dbus-session.conf"
            dbus_sock = STATE / "dbus.sock"
            dbus_sock.unlink(missing_ok=True)
            write_dbus_session_config(dbus_cfg, dbus_sock)
            dbus_proc = launch([caps["dbus_daemon"], "--nofork", f"--config-file={dbus_cfg}"], guest_user=True)
            try:
                wait_socket(dbus_sock, dbus_proc, timeout=5.0)
            except Exception as exc:
                sys.stderr.write(f"Private dbus-daemon unavailable ({exc}); degrading to Local RFB\n")
                dbus_sock = None

        virtiofs_sock = None
        if caps["virtiofsd"] and feature_enabled("WINDOWS_VIRTIOFS", "virtiofs-enabled", default=False):
            candidate_sock = STATE / "virtiofs.sock"
            candidate_sock.unlink(missing_ok=True)
            vfs_proc = launch(
                [
                    caps["virtiofsd"],
                    f"--socket-path={candidate_sock}",
                    f"--shared-dir={coursework_dir}",
                    "--sandbox=namespace",
                    "--seccomp=kill",
                ],
                guest_user=False,
            )
            try:
                wait_socket(candidate_sock, vfs_proc, timeout=4.0)
                os.chown(candidate_sock, UID, UID)
                virtiofs_sock = candidate_sock
            except Exception as exc:
                # Nested DinD containers may disallow user namespaces; fall back cleanly to virtio-serial.
                sys.stderr.write(f"virtiofsd namespace sandbox unavailable ({exc}); degrading to virtio-serial\n")
                if vfs_proc.poll() is None:
                    vfs_proc.terminate()
                children.remove(vfs_proc)

        qemu_cmd, qemu_meta = build_qemu_command(caps, tpm_root / "tpm.sock", dbus_sock, virtiofs_sock, snapshot)
        guest_env = os.environ.copy()
        if dbus_sock is not None:
            guest_env["DBUS_SESSION_BUS_ADDRESS"] = f"unix:path={dbus_sock}"

        guest = launch(qemu_cmd, guest_user=True, env=guest_env)
        wait_socket(STATE / "qmp.sock", guest)

        auth = pathlib.Path("/run/dojo/var/auth_token").read_text().strip().encode()
        password = hmac.new(auth, b"desktop-interact", hashlib.sha256).hexdigest()[:8]
        qmp("set_password", {"protocol": "vnc", "password": password})

        if snapshot is not None:
            try:
                restore_incoming_snapshot(snapshot, caps)
            except Exception as exc:
                sys.stderr.write(f"Golden snapshot restore failed ({exc}); restarting cold boot\n")
                guest.terminate()
                try:
                    guest.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    guest.kill()
                    guest.wait()
                children.remove(guest)
                snapshot = None
                qemu_cmd, qemu_meta = build_qemu_command(caps, tpm_root / "tpm.sock", dbus_sock, virtiofs_sock, None)
                guest = launch(qemu_cmd, guest_user=True, env=guest_env)
                wait_socket(STATE / "qmp.sock", guest)
                qmp("set_password", {"protocol": "vnc", "password": password})

        stream_engine = os.environ.get("WINDOWS_STREAM_ENGINE", "auto").strip().lower()
        use_edge_bridge = (
            EDGE_BRIDGE_SCRIPT.is_file()
            and (stream_engine == "edge-bridge" or (stream_engine == "auto" and dbus_sock is not None))
        )
        if use_edge_bridge:
            bridge_cmd = [
                "/usr/bin/python3",
                str(EDGE_BRIDGE_SCRIPT),
                "--listen", "0.0.0.0:6080",
                "--rfb-socket", str(STATE / "vnc.sock"),
                "--web-root", "/usr/share/novnc",
            ]
            if dbus_sock is not None:
                bridge_cmd.extend(["--dbus-socket", str(dbus_sock)])
            web = launch(bridge_cmd, guest_user=True, env=guest_env)
        else:
            web = launch(
                ["/usr/bin/websockify", "--web=/usr/share/novnc", f"--unix-target={STATE}/vnc.sock", "0.0.0.0:6080"],
                guest_user=True,
            )

        launch(["/usr/bin/python3", str(ROOT / "gateway.py")])

        if FILEBRIDGE_SCRIPT.is_file():
            launch([
                "/usr/bin/python3",
                str(FILEBRIDGE_SCRIPT),
                "--root", str(coursework_dir),
                "--filebridge-port", "6085",
                "--telemetry-port", "6086",
                "--runtime", "windows11",
            ])

        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            try:
                with socket.create_connection(("127.0.0.1", 6080), timeout=1):
                    break
            except OSError:
                if web.poll() is not None:
                    raise RuntimeError("Windows desktop service exited")
                time.sleep(0.1)
        else:
            raise RuntimeError("Windows desktop service did not become ready")

        ready_payload = {
            "pid": os.getpid(),
            "started_at": started_at,
            "ready_at": time.time(),
            "ok": True,
            "ready": True,
            "status": "READY",
            "runtime": "windows11",
            "qemu_version": caps["version_str"],
            "stream_engine": "edge-bridge" if use_edge_bridge else "websockify",
            "stream_port": 6080,
            "filebridge_port": 6085,
            "telemetry_port": 6086,
            **qemu_meta,
        }
        atomic_write_json(STATE / "started", ready_payload)
        atomic_write_json(STATE / "ready.json", ready_payload)

        while True:
            for child in children:
                if child.poll() is not None:
                    raise RuntimeError(f"Runtime process exited: {child.args[0]} ({child.returncode})")
            time.sleep(2)
    finally:
        (STATE / "started").unlink(missing_ok=True)
        (STATE / "ready.json").unlink(missing_ok=True)
        for child in reversed(children):
            if child.poll() is None:
                child.terminate()
                try:
                    child.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()
        shutil.rmtree(tpm_root, ignore_errors=True)


def initialize():
    if os.geteuid() != 0:
        raise RuntimeError("The platform must initialize the Windows runtime")
    with open("/run/windows-runtime-init.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if (STATE / "started").exists():
            return
        if not os.access("/dev/kvm", os.R_OK | os.W_OK):
            raise RuntimeError("The Windows profile requires a KVM-enabled workspace node")
        STATE.mkdir(mode=0o700, exist_ok=True)
        os.chown(STATE, UID, UID)

        caps = detect_qemu_capabilities()
        snapshot = resolve_golden_snapshot(caps)
        seed_disk = str(snapshot["seed"]) if snapshot else "/opt/windows/course-seed.qcow2"
        vars_source = snapshot["vars"] if snapshot else pathlib.Path("/opt/windows/firmware-vars.fd")
        tpm_source = snapshot["tpm"] if snapshot else pathlib.Path("/opt/windows/tpm-base")

        subprocess.run(
            [
                "/usr/bin/qemu-img", "create",
                "-f", "qcow2",
                "-F", "qcow2",
                "-o", "preallocation=metadata",
                "-b", seed_disk,
                str(STATE / "student.qcow2"),
            ],
            check=True,
        )
        os.chown(STATE / "student.qcow2", UID, UID)
        (STATE / "student.qcow2").chmod(0o600)
        private_copy(vars_source, STATE / "vars.fd")
        private_copy(tpm_source, STATE / "tpm")
        pathlib.Path("/usr/share/novnc/lab-result.json").unlink(missing_ok=True)
        workspace_commands()
        log_path = pathlib.Path("/run/dojo/var/root/windows-runtime.log")
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with open(log_path, "ab") as output:
            os.chmod(output.name, 0o600)
            child = subprocess.Popen(
                ["/usr/bin/python3", str(ROOT / "runtime.py"), "--supervisor"],
                stdin=subprocess.DEVNULL,
                stdout=output,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
        deadline = time.monotonic() + 25
        while time.monotonic() < deadline:
            ready_file = STATE / "ready.json"
            if ready_file.exists():
                try:
                    data = json.loads(ready_file.read_text(encoding="utf-8"))
                    if data.get("ready") is True:
                        print("Windows is ready. Open Desktop; course files will appear in C:\\Course.")
                        return
                except Exception:
                    pass
            if child.poll() is not None:
                raise RuntimeError("Windows initialization failed; see the platform runtime log")
            time.sleep(0.1)
        child.terminate()
        raise RuntimeError("Windows initialization timed out")


def _redact_flag_tokens(value, seen_prefixes: set[str]):
    if isinstance(value, str):
        def _replace(match: re.Match[str]) -> str:
            token = match.group(0)
            seen_prefixes.add(hashlib.sha256(token.encode("utf-8")).hexdigest()[:16])
            return "[REDACTED_FLAG]"
        return _FLAG_TOKEN_RE.sub(_replace, value)
    if isinstance(value, list):
        return [_redact_flag_tokens(item, seen_prefixes) for item in value]
    if isinstance(value, dict):
        return {str(k): _redact_flag_tokens(v, seen_prefixes) for k, v in value.items()}
    return value


def _is_safe_regular_child(path: pathlib.Path, root: pathlib.Path) -> bool:
    try:
        root_real = os.path.realpath(str(root))
        rel = path.relative_to(root)
    except ValueError:
        return False
    cur = root
    for seg in rel.parts:
        if seg in {"", ".", ".."} or seg.lower() in FORBIDDEN_EVIDENCE_NAMES or seg.startswith(".aisecedu-tmp-"):
            return False
        cur = cur / seg
        try:
            st = cur.lstat()
        except OSError:
            return False
        if stat.S_ISLNK(st.st_mode):
            return False
    try:
        final_st = path.lstat()
        if not stat.S_ISREG(final_st.st_mode):
            return False
        target_real = os.path.realpath(str(path))
    except OSError:
        return False
    return target_real == root_real or target_real.startswith(root_real + os.sep)


def _normalize_guest_progress(raw_data: dict | None, *, sha256_hex: str | None = None) -> dict:
    if not isinstance(raw_data, dict):
        return {
            "present": False,
            "ready": False,
            "os": None,
            "updatedAt": None,
            "summary": None,
            "workCopies": {
                "demoPatched": False,
                "method1Patched": False,
                "method2Patched": False,
            },
            "flagFilePresent": False,
            "studentHasStarted": False,
            "observations": [],
            "probeMask": None,
            "error": None,
            "sha256": sha256_hex,
            "raw": None,
        }
    raw_copies = raw_data.get("workCopies")
    work_copies = dict(raw_copies) if isinstance(raw_copies, dict) else {}
    work_copies["demoPatched"] = bool(work_copies.get("demoPatched"))
    work_copies["method1Patched"] = bool(work_copies.get("method1Patched"))
    work_copies["method2Patched"] = bool(work_copies.get("method2Patched"))
    observations = raw_data.get("observations")
    return {
        "present": True,
        "ready": bool(raw_data.get("ready")),
        "os": raw_data.get("os"),
        "updatedAt": raw_data.get("updatedAt"),
        "summary": raw_data.get("summary"),
        "workCopies": work_copies,
        "flagFilePresent": bool(raw_data.get("flagFilePresent")),
        "studentHasStarted": bool(raw_data.get("studentHasStarted")),
        "observations": list(observations) if isinstance(observations, list) else [],
        "probeMask": raw_data.get("probeMask"),
        "error": raw_data.get("error"),
        "sha256": sha256_hex,
        "raw": raw_data,
    }


def _collect_coursework_artifacts(
    coursework_dir: pathlib.Path,
    *,
    max_bytes: int = MAX_COURSEWORK_ARTIFACT_BYTES,
    max_files: int = 256,
) -> list[dict]:
    if not coursework_dir.is_dir() or coursework_dir.is_symlink():
        return []
    artifacts: list[dict] = []
    for root_dir, dirs, files in os.walk(coursework_dir, followlinks=False):
        dirs[:] = sorted(
            d for d in dirs
            if d not in FORBIDDEN_EVIDENCE_NAMES
            and not d.startswith(".aisecedu-tmp-")
            and not (pathlib.Path(root_dir) / d).is_symlink()
        )
        for fname in sorted(files):
            if len(artifacts) >= max_files:
                return artifacts
            full = pathlib.Path(root_dir) / fname
            if not _is_safe_regular_child(full, coursework_dir):
                continue
            try:
                st = full.lstat()
                rel_posix = full.relative_to(coursework_dir).as_posix()
                if st.st_size > max_bytes:
                    artifacts.append({
                        "relativePath": rel_posix,
                        "sizeBytes": st.st_size,
                        "mtime": st.st_mtime,
                        "sha256": None,
                        "sha256Short": None,
                        "tooLarge": True,
                    })
                    continue
                digest = sha256_file(full)
                artifacts.append({
                    "relativePath": rel_posix,
                    "sizeBytes": st.st_size,
                    "mtime": st.st_mtime,
                    "sha256": digest,
                    "sha256Short": digest[:16],
                    "tooLarge": False,
                })
            except OSError:
                continue
    return artifacts


def _canonical_evidence_bytes(bundle: dict) -> bytes:
    unsigned = {k: v for k, v in bundle.items() if k not in {"bundleSha256", "bundleHmac"}}
    return json.dumps(unsigned, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def collect_windows_lab_evidence(
    state_dir: pathlib.Path | None = None,
    *,
    coursework_dir: pathlib.Path | None = None,
    lab_root: str | None = None,
    max_json_bytes: int = MAX_EVIDENCE_JSON_BYTES,
    max_artifact_bytes: int = MAX_COURSEWORK_ARTIFACT_BYTES,
    hmac_secret: str | bytes | None = None,
) -> dict:
    resolved_state = pathlib.Path(state_dir) if state_dir is not None else STATE
    resolved_coursework = (
        pathlib.Path(coursework_dir)
        if coursework_dir is not None
        else (resolved_state / "coursework")
    )
    flag_prefixes: set[str] = set()
    state_json_files: dict[str, dict] = {}
    verifier_evidence: list[dict] = []
    errors: list[dict] = []
    guest_progress_raw: dict | None = None
    guest_progress_sha: str | None = None
    ready_state: dict | None = None
    failed_state: dict | None = None

    if resolved_state.is_dir() and not resolved_state.is_symlink():
        for entry in sorted(resolved_state.iterdir(), key=lambda p: p.name):
            if entry.suffix.lower() != ".json":
                continue
            if not _is_safe_regular_child(entry, resolved_state):
                errors.append({"file": entry.name, "error": "unsafe_or_symlink_skipped"})
                continue
            try:
                st = entry.lstat()
            except OSError as exc:
                errors.append({"file": entry.name, "error": str(exc)})
                continue
            if st.st_size > max_json_bytes:
                errors.append({"file": entry.name, "error": f"exceeds_max_json_bytes:{max_json_bytes}"})
                state_json_files[entry.name] = {
                    "path": entry.name,
                    "sizeBytes": st.st_size,
                    "mtime": st.st_mtime,
                    "sha256": None,
                    "parsed": False,
                    "data": None,
                    "error": "too_large",
                }
                continue
            try:
                raw_bytes = entry.read_bytes()
                digest = hashlib.sha256(raw_bytes).hexdigest()
                parsed_obj = json.loads(raw_bytes.decode("utf-8"))
                sanitized = _redact_flag_tokens(parsed_obj, flag_prefixes)
                state_json_files[entry.name] = {
                    "path": entry.name,
                    "sizeBytes": st.st_size,
                    "mtime": st.st_mtime,
                    "sha256": digest,
                    "parsed": True,
                    "data": sanitized,
                    "error": None,
                }
                if entry.name == "guest-progress.json" and isinstance(sanitized, dict):
                    guest_progress_raw = sanitized
                    guest_progress_sha = digest
                elif entry.name == "ready.json" and isinstance(sanitized, dict):
                    ready_state = sanitized
                elif entry.name == "failed.json" and isinstance(sanitized, dict):
                    failed_state = sanitized
                elif entry.name not in RUNTIME_META_JSON_NAMES:
                    ok_val = sanitized.get("ok") if isinstance(sanitized, dict) else None
                    if ok_val is None and isinstance(sanitized, dict) and "passed" in sanitized:
                        ok_val = bool(sanitized.get("passed"))
                    verifier_evidence.append({
                        "source": entry.name,
                        "trustLevel": 4,
                        "ok": bool(ok_val) if ok_val is not None else None,
                        "sha256": digest,
                        "mtime": st.st_mtime,
                        "payload": sanitized,
                    })
            except (OSError, UnicodeDecodeError, ValueError) as exc:
                errors.append({"file": entry.name, "error": f"invalid_json:{exc}"})
                state_json_files[entry.name] = {
                    "path": entry.name,
                    "sizeBytes": st.st_size,
                    "mtime": st.st_mtime,
                    "sha256": None,
                    "parsed": False,
                    "data": None,
                    "error": "invalid_json",
                }

    guest_progress = _normalize_guest_progress(guest_progress_raw, sha256_hex=guest_progress_sha)
    coursework_artifacts = _collect_coursework_artifacts(
        resolved_coursework,
        max_bytes=max_artifact_bytes,
    )
    runtime_name = (
        (ready_state or {}).get("runtime")
        or guest_progress.get("os")
        or "windows11"
    )
    active_lab_root = lab_root or os.environ.get("AISECEDU_LAB_ROOT") or "C:\\CourseWork"
    collected_at = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    bundle = {
        "schemaVersion": EVIDENCE_SCHEMA_VERSION,
        "collectedAt": collected_at,
        "stateDir": str(resolved_state),
        "runtime": runtime_name,
        "labRoot": active_lab_root,
        "trustLevels": {
            "guestProgress": 2,
            "verifierRecords": 4,
            "courseworkArtifacts": 3,
        },
        "guestProgress": guest_progress,
        "runtimeState": {
            "ready": ready_state,
            "failed": failed_state,
        },
        "stateJsonFiles": state_json_files,
        "verifierEvidence": verifier_evidence,
        "courseworkArtifacts": coursework_artifacts,
        "summary": {
            "jsonFileCount": len(state_json_files),
            "verifierRecordCount": len(verifier_evidence),
            "courseworkArtifactCount": len(coursework_artifacts),
            "flagDetected": bool(flag_prefixes) or bool(guest_progress.get("flagFilePresent")),
            "flagSha256Prefixes": sorted(flag_prefixes),
            "hasGuestProgress": bool(guest_progress.get("present")),
            "studentHasStarted": bool(guest_progress.get("studentHasStarted")),
        },
        "errors": errors,
    }

    canonical = _canonical_evidence_bytes(bundle)
    bundle["bundleSha256"] = hashlib.sha256(canonical).hexdigest()
    if hmac_secret is not None:
        secret_bytes = hmac_secret.encode("utf-8") if isinstance(hmac_secret, str) else bytes(hmac_secret)
        bundle["bundleHmac"] = hmac.new(secret_bytes, canonical, hashlib.sha256).hexdigest()
    else:
        bundle["bundleHmac"] = None
    return bundle


def verify_windows_lab_evidence_bundle(bundle: dict, *, hmac_secret: str | bytes | None = None) -> bool:
    if not isinstance(bundle, dict):
        return False
    expected_sha = bundle.get("bundleSha256")
    if not isinstance(expected_sha, str) or len(expected_sha) != 64:
        return False
    canonical = _canonical_evidence_bytes(bundle)
    if not hmac.compare_digest(hashlib.sha256(canonical).hexdigest(), expected_sha):
        return False
    if hmac_secret is not None:
        expected_hmac = bundle.get("bundleHmac")
        if not isinstance(expected_hmac, str) or len(expected_hmac) != 64:
            return False
        secret_bytes = hmac_secret.encode("utf-8") if isinstance(hmac_secret, str) else bytes(hmac_secret)
        actual_hmac = hmac.new(secret_bytes, canonical, hashlib.sha256).hexdigest()
        return hmac.compare_digest(actual_hmac, expected_hmac)
    return True


def export_windows_lab_evidence_snapshot(
    output_path: pathlib.Path | None = None,
    *,
    state_dir: pathlib.Path | None = None,
    coursework_dir: pathlib.Path | None = None,
    lab_root: str | None = None,
    hmac_secret: str | bytes | None = None,
    mode: int = 0o640,
) -> dict:
    snapshot = collect_windows_lab_evidence(
        state_dir=state_dir,
        coursework_dir=coursework_dir,
        lab_root=lab_root,
        hmac_secret=hmac_secret,
    )
    if output_path is not None:
        atomic_write_json(pathlib.Path(output_path), snapshot, mode=mode)
    return snapshot


def _cli_export_evidence(argv: list[str]) -> None:
    state_dir = None
    coursework_dir = None
    output_path = None
    lab_root = None
    idx = 0
    while idx < len(argv):
        arg = argv[idx]
        if arg == "--state-dir" and idx + 1 < len(argv):
            state_dir = pathlib.Path(argv[idx + 1])
            idx += 2
        elif arg == "--coursework-dir" and idx + 1 < len(argv):
            coursework_dir = pathlib.Path(argv[idx + 1])
            idx += 2
        elif arg == "--output" and idx + 1 < len(argv):
            output_path = pathlib.Path(argv[idx + 1])
            idx += 2
        elif arg == "--lab-root" and idx + 1 < len(argv):
            lab_root = argv[idx + 1]
            idx += 2
        else:
            idx += 1
    snapshot = export_windows_lab_evidence_snapshot(
        output_path=output_path,
        state_dir=state_dir,
        coursework_dir=coursework_dir,
        lab_root=lab_root,
    )
    if output_path is None:
        sys.stdout.write(json.dumps(snapshot, separators=(",", ":"), ensure_ascii=False) + "\n")


if __name__ == "__main__":
    if "--export-evidence" in sys.argv:
        _cli_export_evidence(sys.argv[1:])
    elif "--supervisor" in sys.argv:
        supervise()
    else:
        initialize()
