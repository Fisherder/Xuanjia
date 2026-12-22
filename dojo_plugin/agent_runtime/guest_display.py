import base64
import hashlib
import io
import json
from pathlib import Path
import tarfile

import docker


AGENT_SOCKET = "/var/lib/windows-lab/environment.sock"
WIN11_AGENT_SOCKET = "/var/lib/windows-lab/agent.sock"
CLIPBOARD_HELPER = "/usr/local/lib/windows-lab/clipboard.py"
MANAGED_HELPER = "/usr/local/lib/windows-lab/display-console.py"
HELPER_SOURCE = Path(__file__).with_name("assets") / "windows2000-display.py"

WIN11_DISPLAY_CLIENT = r'''
import base64,json,socket,sys,uuid
req=json.loads(base64.b64decode(sys.argv[1]).decode("utf-8"))
req["id"]=uuid.uuid4().hex
try:
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(15)
        sock.connect("/var/lib/windows-lab/agent.sock")
        sock.sendall(json.dumps(req).encode("utf-8")+b"\n")
        with sock.makefile("rb") as stream:
            line=stream.readline(65536)
            if not line:
                raise RuntimeError("empty response")
            resp=json.loads(line.decode("utf-8","replace"))
            print(json.dumps({"ok":bool(resp.get("ok",True)),"width":resp.get("width",req["width"]),"height":resp.get("height",req["height"]),"dpi":resp.get("dpi",req["dpi"]),"reason":resp.get("error")}))
except Exception as exc:
    print(json.dumps({"ok":False,"reason":str(exc)[:200]}))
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


def _ensure_helper(container):
    data = HELPER_SOURCE.read_bytes()
    expected = hashlib.sha256(data).hexdigest()
    code, current = _exec(container, ["sha256sum", MANAGED_HELPER])
    if code == 0 and current.split() and current.split()[0] == expected:
        return
    archive = io.BytesIO()
    with tarfile.open(fileobj=archive, mode="w") as bundle:
        info = tarfile.TarInfo("display-console.py")
        info.size, info.mode, info.uid, info.gid = len(data), 0o644, 0, 0
        bundle.addfile(info, io.BytesIO(data))
    if not container.put_archive("/usr/local/lib/windows-lab", archive.getvalue()):
        raise ValueError("无法准备显示适配服务，请稍后重试")


def _detect_runtime_env(container):
    labels = getattr(container, "labels", None) or {}
    raw = str(labels.get("dojo.runtime_environment") or "").strip().lower()
    if raw in {"windows2000", "win2000", "w2k"}:
        return "windows2000"
    if raw in {"windows", "windows11", "win11", "win10", "windows10"}:
        return "windows11"
    return "linux"


def _even_dim(value, low, high):
    clamped = max(low, min(high, int(value)))
    return clamped - (clamped % 2)


def _resize_linux_display(container, width, height, *, scale_factor=1.0, dpi=None):
    code, _ = _exec(container, ["/bin/sh", "-c", "test -S /tmp/.X11-unix/X0"])
    if code != 0:
        return {"supported": True, "pending": True, "reason": "BOOTING", "backend": "linux-xrandr"}

    scale = max(1.0, min(3.0, float(scale_factor or 1.0)))
    resolved_dpi = max(72, min(288, int(dpi if dpi is not None else round(96 * scale))))
    mode_name = f"{width}x{height}"
    script = (
        f"export DISPLAY=:0; "
        f"OUT=$(xrandr --query 2>/dev/null | awk '/ connected/{{print $1; exit}}'); "
        f"if [ -n \"$OUT\" ]; then "
        f"  xrandr --output \"$OUT\" --mode {mode_name} >/dev/null 2>&1 || ("
        f"    MODELINE=$(cvt {width} {height} 60 2>/dev/null | awk '/Modeline/{{$1=\"\"; sub(/^ /,\"\"); print}}'); "
        f"    if [ -n \"$MODELINE\" ]; then "
        f"      MNAME=$(echo \"$MODELINE\" | awk '{{print $1}}' | tr -d '\"'); "
        f"      xrandr --newmode $MODELINE >/dev/null 2>&1 || true; "
        f"      xrandr --addmode \"$OUT\" \"$MNAME\" >/dev/null 2>&1 || true; "
        f"      xrandr --output \"$OUT\" --mode \"$MNAME\" >/dev/null 2>&1 || xrandr --fb {mode_name} >/dev/null 2>&1; "
        f"    else "
        f"      xrandr --fb {mode_name} >/dev/null 2>&1; "
        f"    fi"
        f"  ); "
        f"fi; "
        f"printf 'Xft.dpi: %d\\n' {resolved_dpi} | xrdb -merge >/dev/null 2>&1 || true; "
        f"xfconf-query -c xsettings -p /Xft/DPI -s {resolved_dpi} >/dev/null 2>&1 || true; "
        f"echo '{{\"applied\":true,\"width\":{width},\"height\":{height},\"dpi\":{resolved_dpi}}}'"
    )
    exit_code, output = _exec(container, ["/bin/sh", "-c", script], user="1000")
    result = _payload(output)
    if exit_code != 0 and not result:
        raise ValueError("调整 Linux 桌面分辨率失败")
    return {
        "supported": True,
        "applied": bool(result.get("applied", True)),
        "width": int(result.get("width") or width),
        "height": int(result.get("height") or height),
        "dpi": int(result.get("dpi") or resolved_dpi),
        "scaleFactor": scale,
        "backend": "linux-xrandr",
    }


def _resize_win11_display(container, width, height, *, scale_factor=1.0, dpi=None):
    code, _ = _exec(container, ["/bin/sh", "-c", f"test -S {WIN11_AGENT_SOCKET}"])
    if code != 0:
        return {"supported": True, "pending": True, "reason": "BOOTING", "backend": "win11-virtio-gpu"}
    scale = max(1.0, min(3.0, float(scale_factor or 1.0)))
    resolved_dpi = max(72, min(288, int(dpi if dpi is not None else round(96 * scale))))
    req = base64.b64encode(
        json.dumps(
            {
                "operation": "display",
                "width": width,
                "height": height,
                "dpi": resolved_dpi,
                "scaleFactor": scale,
            }
        ).encode("utf-8")
    ).decode("ascii")
    exit_code, output = _exec(container, ["python3", "-c", WIN11_DISPLAY_CLIENT, req])
    result = _payload(output)
    if exit_code != 0 or not result.get("ok"):
        raise ValueError(result.get("reason") or "调整 Windows 11 桌面分辨率失败")
    return {
        "supported": True,
        "applied": True,
        "width": int(result.get("width") or width),
        "height": int(result.get("height") or height),
        "dpi": int(result.get("dpi") or resolved_dpi),
        "scaleFactor": scale,
        "backend": "win11-virtio-gpu",
    }


def resize_guest_display(container, width, height, *, exact=False, scale_factor=1.0, dpi=None):
    target_w = _even_dim(width, 320, 3840)
    target_h = _even_dim(height, 240, 2160)
    runtime_env = _detect_runtime_env(container)

    if runtime_env == "linux":
        return _resize_linux_display(container, target_w, target_h, scale_factor=scale_factor, dpi=dpi)
    if runtime_env == "windows11":
        return _resize_win11_display(container, target_w, target_h, scale_factor=scale_factor, dpi=dpi)

    code, _ = _exec(
        container,
        ["/bin/sh", "-c", f"test -f {CLIPBOARD_HELPER} && test -S {AGENT_SOCKET}"],
    )
    if code != 0:
        return {"supported": True, "pending": True, "reason": "BOOTING", "backend": "windows-agent"}
    _ensure_helper(container)
    command = [
        "python3",
        MANAGED_HELPER,
        "resize",
        "--width",
        str(target_w),
        "--height",
        str(target_h),
    ]
    if exact:
        command.append("--exact")
    exit_code, output = _exec(container, command)
    result = _payload(output)
    if exit_code != 0 or not result:
        raise ValueError(result.get("reason") or "调整实验桌面分辨率失败")
    return {**result, "supported": True, "backend": "windows-agent"}
