#!/usr/bin/python3
"""Adapt Windows 2000 guest display resolution to the browser viewport."""

import argparse
import contextlib
import fcntl
import importlib.util
import json
import pathlib
import struct
import sys
import time
import uuid

STATE = pathlib.Path("/var/lib/windows-lab")
DISK = STATE / "clipboard.img"
LAYOUT_STATUS = STATE / "desktop-layout-status.json"
DISPLAY_STATUS = STATE / "display-status.json"
CLIPBOARD_HELPER = pathlib.Path("/usr/local/lib/windows-lab/clipboard.py")
GUEST_PYTHON = "C:\\Python27\\python.exe"
GUEST_SCRIPT = "C:\\Lab\\Environment\\display-adapt.py"
MAGIC = b"AISEDISP"
OFFSET = 786432
MAX_BYTES = 65536

GUEST_ADAPT = r"""# coding: utf-8
import ctypes
import json
import math
import os
import struct
import sys
import traceback
import _winreg

MAGIC = 'AISEDISP'
OFFSET = 786432
MIN_W = 1024
MIN_H = 720
MAX_W = 1920
MAX_H = 1440
SHELL_CLASSES = set(['Progman', 'WorkerW', 'Shell_TrayWnd', 'Button', 'DV2ControlHost', 'tooltips_class32'])

user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32


class DEVMODEA(ctypes.Structure):
    _fields_ = [
        ('dmDeviceName', ctypes.c_char * 32),
        ('dmSpecVersion', ctypes.c_ushort),
        ('dmDriverVersion', ctypes.c_ushort),
        ('dmSize', ctypes.c_ushort),
        ('dmDriverExtra', ctypes.c_ushort),
        ('dmFields', ctypes.c_ulong),
        ('dmPositionX', ctypes.c_long),
        ('dmPositionY', ctypes.c_long),
        ('dmDisplayOrientation', ctypes.c_ulong),
        ('dmDisplayFixedOutput', ctypes.c_ulong),
        ('dmColor', ctypes.c_short),
        ('dmDuplex', ctypes.c_short),
        ('dmYResolution', ctypes.c_short),
        ('dmTTOption', ctypes.c_short),
        ('dmCollate', ctypes.c_short),
        ('dmFormName', ctypes.c_char * 32),
        ('dmLogPixels', ctypes.c_ushort),
        ('dmBitsPerPel', ctypes.c_ulong),
        ('dmPelsWidth', ctypes.c_ulong),
        ('dmPelsHeight', ctypes.c_ulong),
        ('dmDisplayFlags', ctypes.c_ulong),
        ('dmDisplayFrequency', ctypes.c_ulong),
        ('dmICMMethod', ctypes.c_ulong),
        ('dmICMIntent', ctypes.c_ulong),
        ('dmMediaType', ctypes.c_ulong),
        ('dmDitherType', ctypes.c_ulong),
        ('dmReserved1', ctypes.c_ulong),
        ('dmReserved2', ctypes.c_ulong),
        ('dmPanningWidth', ctypes.c_ulong),
        ('dmPanningHeight', ctypes.c_ulong),
    ]


class RECT(ctypes.Structure):
    _fields_ = [
        ('left', ctypes.c_long),
        ('top', ctypes.c_long),
        ('right', ctypes.c_long),
        ('bottom', ctypes.c_long),
    ]


def current_metrics():
    dc = user32.GetDC(0)
    bpp = int(gdi32.GetDeviceCaps(dc, 12))
    user32.ReleaseDC(0, dc)
    work = RECT()
    user32.SystemParametersInfoA(0x0030, 0, ctypes.byref(work), 0)
    return {
        'width': int(user32.GetSystemMetrics(0)),
        'height': int(user32.GetSystemMetrics(1)),
        'bpp': bpp,
        'workArea': [int(work.left), int(work.top), int(work.right), int(work.bottom)],
    }


def active_video0():
    try:
        key = _winreg.OpenKey(_winreg.HKEY_LOCAL_MACHINE, r'HARDWARE\DEVICEMAP\VIDEO')
    except WindowsError:
        return ''
    try:
        value, _ = _winreg.QueryValueEx(key, r'\Device\Video0')
        return unicode(value)
    except WindowsError:
        return ''
    finally:
        _winreg.CloseKey(key)


def enumerate_safe_modes():
    best = {}
    idx = 0
    while idx < 512:
        dm = DEVMODEA()
        dm.dmSize = ctypes.sizeof(DEVMODEA)
        if not user32.EnumDisplaySettingsA(None, idx, ctypes.byref(dm)):
            break
        w = int(dm.dmPelsWidth)
        h = int(dm.dmPelsHeight)
        bpp = int(dm.dmBitsPerPel)
        if bpp >= 16 and MIN_W <= w <= MAX_W and MIN_H <= h <= MAX_H:
            prev = best.get((w, h), 0)
            if bpp > prev:
                best[(w, h)] = bpp
        idx += 1
    modes = [(w, h, bpp) for (w, h), bpp in best.items()]
    modes.sort(key=lambda item: (item[0] * item[1], item[0], item[2]))
    return modes


def score_mode(w, h, vw, vh):
    s = min(float(vw) / float(w), float(vh) / float(h))
    fill = (float(w) * s * float(h) * s) / float(vw * vh)
    scale_pen = abs(math.log(max(s, 0.01)))
    tiny_pen = max(0.0, 0.85 - s)
    return fill - 0.35 * scale_pen - 0.25 * tiny_pen


def select_mode(modes, target_w, target_h, exact):
    if exact:
        for w, h, bpp in modes:
            if w == target_w and h == target_h:
                return (w, h, bpp)
        return None
    best_item = None
    best_score = None
    vw = max(320, int(target_w))
    vh = max(240, int(target_h))
    for w, h, bpp in modes:
        sc = score_mode(w, h, vw, vh)
        if best_score is None or sc > best_score:
            best_score = sc
            best_item = (w, h, bpp)
    return best_item


def set_mode(w, h, bpp):
    dm = DEVMODEA()
    dm.dmSize = ctypes.sizeof(DEVMODEA)
    dm.dmFields = 0x00040000 | 0x00080000 | 0x00100000
    dm.dmBitsPerPel = bpp
    dm.dmPelsWidth = w
    dm.dmPelsHeight = h
    return int(user32.ChangeDisplaySettingsA(ctypes.byref(dm), 1))


def clamp_windows_to_work_area(work):
    wl, wt, wr, wb = work
    work_w = wr - wl
    work_h = wb - wt
    if work_w <= 0 or work_h <= 0:
        return 0
    moved = [0]
    WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    cls_buf = ctypes.create_unicode_buffer(128)
    rc = RECT()

    def cb(hwnd, lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        if user32.IsIconic(hwnd) or user32.IsZoomed(hwnd):
            return True
        user32.GetClassNameW(hwnd, cls_buf, 128)
        if cls_buf.value in SHELL_CLASSES:
            return True
        if not user32.GetWindowRect(hwnd, ctypes.byref(rc)):
            return True
        ww = rc.right - rc.left
        wh = rc.bottom - rc.top
        if ww <= 0 or wh <= 0:
            return True
        nx = rc.left
        ny = rc.top
        if ww > work_w:
            nx = wl
        else:
            nx = max(wl, min(rc.left, wr - ww))
        if wh > work_h:
            ny = wt
        else:
            ny = max(wt, min(rc.top, wb - wh))
        if nx != rc.left or ny != rc.top:
            if user32.SetWindowPos(hwnd, 0, int(nx), int(ny), 0, 0, 0x0001 | 0x0004 | 0x0010):
                moved[0] += 1
        return True

    user32.EnumWindows(WNDENUMPROC(cb), 0)
    return moved[0]


def emit(report):
    raw = json.dumps(report, ensure_ascii=True)
    if len(raw) >= 65536:
        raise RuntimeError('Display receipt exceeds shared disk area')
    block = struct.pack('<8sI', MAGIC, len(raw)) + raw
    block += '\0' * ((-len(block)) % 512)
    disk = open(r'\\.\PhysicalDrive1', 'r+b', 0)
    try:
        disk.seek(OFFSET)
        disk.write(block)
        disk.flush()
    finally:
        disk.close()


def run(run_id, target_w, target_h, exact):
    cur = current_metrics()
    video0 = active_video0()
    if 'vgasave' in video0.lower():
        return {
            'runId': run_id,
            'supported': False,
            'reason': 'VGASAVE',
            'changed': False,
            'width': cur['width'],
            'height': cur['height'],
            'bpp': cur['bpp'],
            'workArea': cur['workArea'],
            'clampedWindows': 0,
            'availableModes': [],
        }

    modes = enumerate_safe_modes()
    mode_list = [[w, h] for w, h, _ in modes]
    target = select_mode(modes, target_w, target_h, exact)
    if target is None:
        clamped = clamp_windows_to_work_area(cur['workArea'])
        return {
            'runId': run_id,
            'supported': True,
            'changed': False,
            'reason': 'MODE_UNSUPPORTED',
            'width': cur['width'],
            'height': cur['height'],
            'bpp': cur['bpp'],
            'workArea': cur['workArea'],
            'clampedWindows': clamped,
            'availableModes': mode_list,
        }

    best_w, best_h, best_bpp = target
    changed = False
    rc = 0
    if (cur['width'], cur['height'], cur['bpp']) != (best_w, best_h, best_bpp):
        rc = set_mode(best_w, best_h, best_bpp)
        if rc == 0:
            changed = True
            cur = current_metrics()

    clamped = clamp_windows_to_work_area(cur['workArea'])
    return {
        'runId': run_id,
        'supported': True,
        'changed': changed,
        'changeRc': rc,
        'width': cur['width'],
        'height': cur['height'],
        'bpp': cur['bpp'],
        'workArea': cur['workArea'],
        'clampedWindows': clamped,
        'availableModes': mode_list,
    }


if __name__ == '__main__':
    run_id = sys.argv[1] if len(sys.argv) > 1 else ''
    target_w = int(sys.argv[2]) if len(sys.argv) > 2 else 1280
    target_h = int(sys.argv[3]) if len(sys.argv) > 3 else 800
    exact = (sys.argv[4] == '1') if len(sys.argv) > 4 else False
    try:
        result = run(run_id, target_w, target_h, exact)
    except Exception:
        result = {'runId': run_id, 'supported': False, 'error': traceback.format_exc()}
    emit(result)
    sys.exit(0 if 'error' not in result else 1)
"""


def _load_transport():
    spec = importlib.util.spec_from_file_location("display_transport", CLIPBOARD_HELPER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _acquire_nonblocking(path, deadline):
    handle = path.open("a")
    while True:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return handle
        except BlockingIOError:
            if time.monotonic() >= deadline:
                handle.close()
                return None
            time.sleep(0.05)


@contextlib.contextmanager
def _display_lock():
    # Always acquire in fixed order (code-editor.lock -> clipboard-transfer.lock) to prevent deadlock.
    editor_lock = _acquire_nonblocking(STATE / "code-editor.lock", time.monotonic() + 2.0)
    if editor_lock is None:
        yield False
        return
    try:
        transfer_lock = _acquire_nonblocking(STATE / "clipboard-transfer.lock", time.monotonic() + 4.0)
        if transfer_lock is None:
            yield False
            return
        try:
            yield True
        finally:
            fcntl.flock(transfer_lock, fcntl.LOCK_UN)
            transfer_lock.close()
    finally:
        fcntl.flock(editor_lock, fcntl.LOCK_UN)
        editor_lock.close()


def _layout_ready():
    if not LAYOUT_STATUS.is_file():
        return False
    try:
        payload = json.loads(LAYOUT_STATUS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return payload.get("status") == "READY"


def _read_receipt(expected_run_id):
    with DISK.open("rb") as disk:
        disk.seek(OFFSET)
        magic, length = struct.unpack("<8sI", disk.read(12))
        if magic != MAGIC or length >= MAX_BYTES:
            raise RuntimeError("Invalid display configuration receipt")
        report = json.loads(disk.read(length).decode("utf-8"))
    if report.get("runId") != expected_run_id:
        raise RuntimeError("Stale display configuration receipt")
    return report


def resize(width, height, exact=False):
    if not _layout_ready():
        return {"supported": True, "pending": True, "reason": "PROVISIONING"}
    with _display_lock() as acquired:
        if not acquired:
            return {"supported": True, "pending": True, "reason": "BUSY"}
        if not _layout_ready():
            return {"supported": True, "pending": True, "reason": "PROVISIONING"}
        transport = _load_transport()
        agent = transport.Agent()
        if not agent.connect(6.0):
            raise RuntimeError("guest agent is unavailable")
        agent._resync()
        agent.request("PING", timeout=3, attempts=2)
        try:
            agent.write(GUEST_SCRIPT, GUEST_ADAPT, chunk=512)
            run_id = uuid.uuid4().hex
            exact_flag = "1" if exact else "0"
            result = agent.run(
                f"{GUEST_PYTHON} {GUEST_SCRIPT} {run_id} {int(width)} {int(height)} {exact_flag}",
                timeout=15,
            )
            report = _read_receipt(run_id)
        finally:
            transport.close_agent(agent)
        if int(result.get("exitCode") or 0) != 0 or "error" in report:
            raise RuntimeError(report.get("error") or "Guest display resize failed")
        if report.get("supported"):
            DISPLAY_STATUS.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
            DISPLAY_STATUS.chmod(0o600)
        return report


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("resize",))
    parser.add_argument("--width", type=int, required=True)
    parser.add_argument("--height", type=int, required=True)
    parser.add_argument("--exact", action="store_true")
    args = parser.parse_args()
    try:
        result = resize(args.width, args.height, exact=args.exact)
    except Exception as error:  # noqa: BLE001
        print(json.dumps({"supported": False, "reason": str(error)[:200]}, ensure_ascii=False))
        return 1
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
