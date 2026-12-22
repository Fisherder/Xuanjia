import base64
import io
import hashlib
from pathlib import Path
import json
import re
import tarfile
import threading
import time
import uuid

import docker


AGENT_SOCKET = "/var/lib/windows-lab/environment.sock"
WIN11_AGENT_SOCKET = "/var/lib/windows-lab/agent.sock"
WIN2K_C_AGENT_MARKER = "/var/lib/windows-lab/c-agent.ready"
KASMVNC_CLIPBOARD_SOCKET = "/run/dojo/var/kasmvnc-clipboard.sock"
ACTIVE_WINDOW_CACHE_FILE = "/run/dojo/var/active-window.json"
CLIPBOARD_HELPER = "/usr/local/lib/windows-lab/clipboard.py"
MANAGED_HELPER = "/usr/local/lib/windows-lab/clipboard-console.py"
HELPER_SOURCE = Path(__file__).with_name("assets") / "windows2000-clipboard.py"
RESULT_JSON = "/usr/share/novnc/lab-result.json"
MAX_TEXT_BYTES = 262144
LINUX_XCLIP = "/run/dojo/bin/xclip"
VALID_CLIPBOARD_POLICIES = ("bidirectional", "guest_to_host_only", "flag_only", "locked")

_KEYMAP_CACHE_LOCK = threading.Lock()
_KEYMAP_CACHE = {}
_KEYMAP_CACHE_TTL_SECONDS = 2.0

WIN11_CLIPBOARD_CLIENT = r'''
import base64,json,socket,sys,uuid
req=json.loads(base64.b64decode(sys.argv[1]).decode("utf-8"))
req["id"]=uuid.uuid4().hex
try:
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(15)
        sock.connect("/var/lib/windows-lab/agent.sock")
        sock.sendall(json.dumps(req).encode("utf-8")+b"\n")
        with sock.makefile("rb") as stream:
            line=stream.readline(524288)
            if not line:
                raise RuntimeError("empty response")
            resp=json.loads(line.decode("utf-8","replace"))
            print(json.dumps(resp))
except Exception as exc:
    print(json.dumps({"ok":False,"available":False,"reason":str(exc)[:200]}))
'''

WIN2K_C_AGENT_CLIPBOARD_CLIENT = r'''
import base64,json,socket,sys
req=json.loads(base64.b64decode(sys.argv[1]).decode("utf-8"))
op=req.get("op")
try:
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(15)
        sock.connect("/var/lib/windows-lab/environment.sock")
        if op=="get":
            sock.sendall(b"CLIP_GET\n")
        else:
            b64=base64.b64encode((req.get("text") or "").encode("utf-8")).decode("ascii")
            sock.sendall(("CLIP_SET "+b64+"\n").encode("ascii"))
        with sock.makefile("rb") as stream:
            line=stream.readline(524288)
            raw=line.decode("utf-8","replace").strip()
            if raw.startswith("OK "):
                print(raw[3:])
            else:
                print(json.dumps({"ok":False,"available":False,"reason":raw[:200] or "CLIPBOARD_UNAVAILABLE"}))
except Exception as exc:
    print(json.dumps({"ok":False,"available":False,"reason":str(exc)[:200]}))
'''

KASMVNC_CLIPBOARD_CLIENT = r'''
import base64,json,socket,sys
req=json.loads(base64.b64decode(sys.argv[1]).decode("utf-8"))
try:
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(5)
        sock.connect("/run/dojo/var/kasmvnc-clipboard.sock")
        sock.sendall(json.dumps(req).encode("utf-8")+b"\n")
        with sock.makefile("rb") as stream:
            line=stream.readline(524288)
            print(line.decode("utf-8","replace").strip() or json.dumps({"ok":False,"available":False}))
except Exception as exc:
    print(json.dumps({"ok":False,"available":False,"reason":str(exc)[:200]}))
'''


def _exec(container, command, user="0"):
    try:
        exit_code, output = container.exec_run(command, user=user, demux=False)
    except (docker.errors.DockerException, AttributeError, OSError) as error:
        raise ValueError(f"无法连接实验环境：{str(error)[:120]}")
    return exit_code, (output or b"").decode("utf-8", errors="replace")


def _payload(output):
    for line in reversed(output.strip().splitlines()):
        try:
            value = json.loads(line)
        except ValueError:
            continue
        if isinstance(value, dict):
            return value
    return {}


def _resolve_policy(container, clipboard_policy=None):
    if clipboard_policy is not None:
        normalized = str(clipboard_policy).strip().lower()
        if normalized in VALID_CLIPBOARD_POLICIES:
            return normalized
    labels = getattr(container, "labels", None) or {}
    raw = str(labels.get("dojo.clipboard_policy") or "").strip().lower()
    if raw in VALID_CLIPBOARD_POLICIES:
        return raw
    if str(labels.get("dojo.exam_mode") or "").strip().lower() in {"1", "true", "yes", "on"}:
        return "locked"
    return "bidirectional"


def guest_clipboard_available(container):
    caps = clipboard_capabilities(container)
    return bool(caps.get("available")) and str(caps.get("backend") or "").startswith("win")


def clipboard_capabilities(container):
    probe_cmd = [
        "/bin/sh",
        "-c",
        (
            f"if test -S {WIN11_AGENT_SOCKET}; then echo win11-agent; "
            f"elif test -S {AGENT_SOCKET} && test -f {WIN2K_C_AGENT_MARKER}; then echo win2k-c-agent; "
            f"elif test -f {CLIPBOARD_HELPER} && test -S {AGENT_SOCKET}; then echo windows-agent; "
            f"elif test -S {KASMVNC_CLIPBOARD_SOCKET}; then echo kasmvnc; "
            f"elif test -x {LINUX_XCLIP} && test -S /tmp/.X11-unix/X0; then echo x11; "
            f"else echo none; fi"
        ),
    ]
    code, out = _exec(container, probe_cmd)
    backend = out.strip().splitlines()[-1] if code == 0 and out.strip() else "none"
    if backend == "none":
        return {"available": False, "backend": None, "maxBytes": MAX_TEXT_BYTES}
    return {"available": True, "backend": backend, "maxBytes": MAX_TEXT_BYTES}


def clipboard_keymap(container, backend):
    keys = {"copyChord": "copy", "pasteChord": "paste"}
    if backend not in {"x11", "kasmvnc"}:
        return keys
    cid = str(getattr(container, "id", "") or "")[:12]
    now = time.monotonic()
    with _KEYMAP_CACHE_LOCK:
        cached = _KEYMAP_CACHE.get(cid)
        if cached and cached[0] > now:
            return dict(cached[1])
    cmd = [
        "/bin/sh",
        "-c",
        (
            f"if test -f {ACTIVE_WINDOW_CACHE_FILE}; then cat {ACTIVE_WINDOW_CACHE_FILE}; "
            f"else "
            f"WID=$(DISPLAY=:0 /run/dojo/bin/xprop -root _NET_ACTIVE_WINDOW 2>/dev/null | grep -oE '0x[0-9a-fA-F]+' | head -n1); "
            f"if [ -n \"$WID\" ]; then DISPLAY=:0 /run/dojo/bin/xprop -id \"$WID\" WM_CLASS 2>/dev/null; fi; "
            f"fi"
        ),
    ]
    code, output = _exec(container, cmd, user="1000")
    lowered = (output or "").lower()
    if code == 0 and any(name in lowered for name in ("terminal", "xterm", "konsole", "kitty", "alacritty")):
        keys = {"copyChord": "copy-terminal", "pasteChord": "paste-terminal"}
    if cid:
        with _KEYMAP_CACHE_LOCK:
            _KEYMAP_CACHE[cid] = (now + _KEYMAP_CACHE_TTL_SECONDS, keys)
    return keys


def validate_text(text):
    if not isinstance(text, str):
        raise ValueError("剪贴板只接受文本")
    if "\x00" in text:
        raise ValueError("文本含有不能放入剪贴板的空字符")
    try:
        payload = text.encode("utf-8")
    except UnicodeError as error:
        raise ValueError("文本包含无法编码的字符") from error
    if len(payload) > MAX_TEXT_BYTES:
        raise ValueError("文本超过 256 KB，请分段粘贴或通过文件管理传输")
    return payload


def _text_file(container, payload):
    name = "aisecedu-clipboard-" + uuid.uuid4().hex + ".txt"
    archive = io.BytesIO()
    with tarfile.open(fileobj=archive, mode="w") as bundle:
        info = tarfile.TarInfo(name)
        info.size, info.mode, info.uid, info.gid = len(payload), 0o600, 1000, 1000
        bundle.addfile(info, io.BytesIO(payload))
    try:
        if not container.put_archive("/tmp", archive.getvalue()):
            raise ValueError("无法准备剪贴板文本")
    except docker.errors.DockerException as error:
        raise ValueError("无法连接实验环境") from error
    return "/tmp/" + name


def _ensure_helper(container):
    data = HELPER_SOURCE.read_bytes()
    expected = hashlib.sha256(data).hexdigest()
    code, current = _exec(container, ["sha256sum", MANAGED_HELPER])
    if code == 0 and current.split() and current.split()[0] == expected:
        return
    archive = io.BytesIO()
    with tarfile.open(fileobj=archive, mode="w") as bundle:
        info = tarfile.TarInfo("clipboard-console.py")
        info.size, info.mode, info.uid, info.gid = len(data), 0o644, 0, 0
        bundle.addfile(info, io.BytesIO(data))
    if not container.put_archive("/usr/local/lib/windows-lab", archive.getvalue()):
        raise ValueError("无法准备剪贴板连接，请稍后重试")


def read_guest_clipboard(container, *, clipboard_policy=None):
    policy = _resolve_policy(container, clipboard_policy=clipboard_policy)
    if policy in {"locked", "flag_only"}:
        raise PermissionError(f"当前剪贴板策略（{policy}）禁止读取实验环境剪贴板")
    capabilities = clipboard_capabilities(container)
    if not capabilities["available"]:
        return {"available": False, "reason": "RUNTIME_UNSUPPORTED"}
    backend = capabilities["backend"]

    if backend == "win11-agent":
        req = base64.b64encode(json.dumps({"operation": "clipboard-get"}).encode("utf-8")).decode("ascii")
        exit_code, output = _exec(container, ["python3", "-c", WIN11_CLIPBOARD_CLIENT, req])
        result = _payload(output)
        if exit_code != 0 or not (result.get("ok") or result.get("available")):
            return {"available": False, "reason": result.get("reason") or "CLIPBOARD_UNAVAILABLE", "backend": backend}
        text = str(result.get("text") or "").replace("\r\n", "\n")
        validate_text(text)
        return {"available": True, "text": text, "backend": backend}

    if backend == "win2k-c-agent":
        req = base64.b64encode(json.dumps({"op": "get"}).encode("utf-8")).decode("ascii")
        exit_code, output = _exec(container, ["python3", "-c", WIN2K_C_AGENT_CLIPBOARD_CLIENT, req])
        result = _payload(output)
        if exit_code != 0 or not result.get("available"):
            return {"available": False, "reason": result.get("reason") or "CLIPBOARD_UNAVAILABLE", "backend": backend}
        text = str(result.get("text") or "").replace("\r\n", "\n")
        validate_text(text)
        return {"available": True, "text": text, "backend": backend}

    if backend == "kasmvnc":
        req = base64.b64encode(json.dumps({"op": "get"}).encode("utf-8")).decode("ascii")
        exit_code, output = _exec(container, ["python3", "-c", KASMVNC_CLIPBOARD_CLIENT, req], user="1000")
        result = _payload(output)
        if exit_code != 0 or not result.get("available"):
            return {"available": False, "reason": result.get("reason") or "CLIPBOARD_EMPTY_OR_BUSY", "backend": backend}
        text = str(result.get("text") or "")
        validate_text(text)
        return {"available": True, "text": text, "backend": backend}

    if backend == "x11":
        code, text = _exec(container, ["/usr/bin/timeout", "5", "/usr/bin/env", "DISPLAY=:0", LINUX_XCLIP, "-selection", "clipboard", "-out"], user="1000")
        if code != 0:
            return {"available": False, "reason": "CLIPBOARD_EMPTY_OR_BUSY", "backend": "x11"}
        validate_text(text)
        return {"available": True, "text": text, "backend": "x11"}

    _ensure_helper(container)
    exit_code, output = _exec(container, ["python3", MANAGED_HELPER, "get"])
    result = _payload(output)
    if exit_code != 0 or not result.get("available"):
        return {"available": False, "reason": result.get("reason") or "CLIPBOARD_UNAVAILABLE"}
    text = str(result.get("text") or "").replace("\r\n", "\n")
    validate_text(text)
    return {"available": True, "text": text, "backend": "windows-agent"}


def write_guest_clipboard(container, text, *, clipboard_policy=None):
    policy = _resolve_policy(container, clipboard_policy=clipboard_policy)
    if policy != "bidirectional":
        raise PermissionError(f"当前剪贴板策略（{policy}）禁止向实验环境写入剪贴板")
    payload = validate_text(text)
    capabilities = clipboard_capabilities(container)
    if not capabilities["available"]:
        raise ValueError("当前实验环境不支持剪贴板直通")
    backend = capabilities["backend"]

    if backend == "win11-agent":
        crlf = text.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\r\n")
        payload = validate_text(crlf)
        req = base64.b64encode(json.dumps({"operation": "clipboard-set", "text": crlf}, ensure_ascii=False).encode("utf-8")).decode("ascii")
        exit_code, output = _exec(container, ["python3", "-c", WIN11_CLIPBOARD_CLIENT, req])
        result = _payload(output)
        if exit_code != 0 or not result.get("ok"):
            raise ValueError(result.get("reason") or "写入 Windows 11 剪贴板失败")
        return {"ok": True, "exitCode": 0, "backend": backend, "bytes": len(payload), "pasteChord": "paste", "copyChord": "copy"}

    if backend == "win2k-c-agent":
        crlf = text.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\r\n")
        payload = validate_text(crlf)
        req = base64.b64encode(json.dumps({"op": "set", "text": crlf}, ensure_ascii=False).encode("utf-8")).decode("ascii")
        exit_code, output = _exec(container, ["python3", "-c", WIN2K_C_AGENT_CLIPBOARD_CLIENT, req])
        result = _payload(output)
        if exit_code != 0 or not result.get("ok"):
            raise ValueError(result.get("reason") or "写入 Windows 2000 剪贴板失败")
        return {"ok": True, "exitCode": 0, "backend": backend, "bytes": len(payload), "pasteChord": "paste", "copyChord": "copy"}

    if backend == "kasmvnc":
        req = base64.b64encode(json.dumps({"op": "set", "text": text}, ensure_ascii=False).encode("utf-8")).decode("ascii")
        exit_code, output = _exec(container, ["python3", "-c", KASMVNC_CLIPBOARD_CLIENT, req], user="1000")
        result = _payload(output)
        if exit_code != 0 or not result.get("ok"):
            raise ValueError(result.get("reason") or "写入 KasmVNC 剪贴板失败")
        return {"ok": True, "exitCode": 0, "backend": backend, "bytes": len(payload), **clipboard_keymap(container, backend)}

    if backend == "windows-agent":
        payload = validate_text(text.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\r\n"))
    path = _text_file(container, payload)
    try:
        if backend == "x11":
            code, _ = _exec(container, ["/usr/bin/timeout", "5", "/usr/bin/env", "DISPLAY=:0", LINUX_XCLIP, "-selection", "clipboard", "-in", path], user="1000")
            if code != 0:
                raise ValueError("远程桌面剪贴板暂忙，请重试")
            return {"ok": True, "exitCode": 0, "backend": "x11", "bytes": len(payload), **clipboard_keymap(container, "x11")}
        _ensure_helper(container)
        exit_code, output = _exec(container, ["python3", MANAGED_HELPER, "set", "--text-file", path])
    finally:
        try:
            _exec(container, ["/bin/rm", "-f", path])
        except ValueError:
            pass
    result = _payload(output)
    if exit_code != 0 or not result.get("ok"):
        raise ValueError(result.get("reason") or "写入客户机剪贴板失败")
    return {**result, "backend": "windows-agent", "bytes": len(payload), "pasteChord": "paste", "copyChord": "copy"}


def verified_flag(container):
    exit_code, output = _exec(
        container, ["/bin/sh", "-c", f"cat {RESULT_JSON} 2>/dev/null || true"]
    )
    if exit_code != 0 or not output.strip():
        return None
    try:
        payload = json.loads(output.strip())
    except ValueError:
        return None
    flag = str((payload or {}).get("flag") or "").strip()
    return flag or None
