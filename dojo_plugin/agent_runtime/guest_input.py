import base64
import json

import docker


GUEST_TYPING_SCRIPT = r'''import ctypes
import struct
import sys
import time

user32 = ctypes.windll.user32
INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004
VK_RETURN = 0x0D
ULONG_PTR = ctypes.c_ulonglong if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_ulong


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", ctypes.c_ushort),
        ("wScan", ctypes.c_ushort),
        ("dwFlags", ctypes.c_ulong),
        ("time", ctypes.c_ulong),
        ("dwExtraInfo", ULONG_PTR),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", ctypes.c_ulong),
        ("wParamL", ctypes.c_ushort),
        ("wParamH", ctypes.c_ushort),
    ]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", ctypes.c_long),
        ("dy", ctypes.c_long),
        ("mouseData", ctypes.c_ulong),
        ("dwFlags", ctypes.c_ulong),
        ("time", ctypes.c_ulong),
        ("dwExtraInfo", ULONG_PTR),
    ]


class INPUT_UNION(ctypes.Union):
    _fields_ = [
        ("ki", KEYBDINPUT),
        ("mi", MOUSEINPUT),
        ("hi", HARDWAREINPUT),
    ]


class INPUT(ctypes.Structure):
    _fields_ = [
        ("type", ctypes.c_ulong),
        ("union", INPUT_UNION),
    ]


def send_input_pair(vk, scan, flags):
    arr = (INPUT * 2)()
    arr[0].type = INPUT_KEYBOARD
    arr[0].union.ki = KEYBDINPUT(vk, scan, flags, 0, 0)
    arr[1].type = INPUT_KEYBOARD
    arr[1].union.ki = KEYBDINPUT(vk, scan, flags | KEYEVENTF_KEYUP, 0, 0)
    user32.SendInput(2, ctypes.byref(arr), ctypes.sizeof(INPUT))


raw = sys.argv[1].decode("hex") if hasattr(sys.argv[1], "decode") else bytes.fromhex(sys.argv[1])
text = raw.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")
for ch in text:
    if ch == "\n":
        send_input_pair(VK_RETURN, 0, 0)
    else:
        utf16 = ch.encode("utf-16-le")
        units = struct.unpack("<" + "H" * (len(utf16) // 2), utf16)
        for code_unit in units:
            send_input_pair(0, code_unit, KEYEVENTF_UNICODE)
    time.sleep(0.01)
'''

GUEST_SCRIPT_PATH = "C:\\Lab\\Environment\\type-text.py"
GUEST_PYTHON = "C:\\Python27\\python.exe"
AGENT_SOCKET = "/var/lib/windows-lab/environment.sock"
WIN11_AGENT_SOCKET = "/var/lib/windows-lab/agent.sock"
MAX_TEXT_LENGTH = 4096

WIN11_TYPING_CLIENT = r'''
import base64,json,socket,sys,uuid
payload=json.loads(base64.b64decode(sys.argv[1]).decode("utf-8"))
req={"id":uuid.uuid4().hex,"operation":"type-text","text":payload.get("text") or "","mode":"sendinput_unicode"}
try:
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(30)
        sock.connect("/var/lib/windows-lab/agent.sock")
        sock.sendall(json.dumps(req).encode("utf-8")+b"\n")
        with sock.makefile("rb") as stream:
            line=stream.readline(65536)
            if not line:
                raise RuntimeError("empty response")
            resp=json.loads(line.decode("utf-8","replace"))
            print(json.dumps({"ok":bool(resp.get("ok")),"exitCode":resp.get("exitCode",0),"error":resp.get("error")}))
except Exception as exc:
    print(json.dumps({"ok":False,"error":str(exc)[:200]}))
'''

LINUX_TYPING_CLIENT = r'''
import base64,json,os,shutil,subprocess,sys
text=base64.b64decode(sys.argv[1]).decode("utf-8")
env={**os.environ,"DISPLAY":":0"}
xdotool=shutil.which("xdotool") or ("/run/dojo/bin/xdotool" if os.access("/run/dojo/bin/xdotool",os.X_OK) else None)
if not xdotool:
    print(json.dumps({"ok":False,"error":"Linux 逐键注入工具 xdotool 不可用"}))
    sys.exit(1)
proc=subprocess.run([xdotool,"type","--clearmodifiers","--delay","12","--",text],env=env,capture_output=True,text=True)
if proc.returncode!=0:
    print(json.dumps({"ok":False,"exitCode":proc.returncode,"error":(proc.stderr or "xdotool failed")[:200]}))
    sys.exit(proc.returncode)
print(json.dumps({"ok":True,"exitCode":0}))
'''

CLIENT_SOURCE = r'''
import base64
import json
import socket
import sys
import time

AGENT_SOCKET = %(socket)r
SCRIPT_PATH = %(script_path)r
PYTHON = %(python)r


def connect(deadline):
    while time.monotonic() < deadline:
        try:
            channel = socket.socket(socket.AF_UNIX)
            channel.settimeout(30)
            channel.connect(AGENT_SOCKET)
            return channel
        except OSError:
            time.sleep(0.5)
    return None


def read_reply(channel, timeout=30):
    channel.settimeout(timeout)
    stream = channel.makefile("rb")
    line = stream.readline(65536)
    if not line:
        raise TimeoutError("agent closed")
    text = line.decode("utf-8", "replace").strip()
    if not text.startswith("OK "):
        raise ValueError(text[:200] or "empty")
    return json.loads(text[3:])


def resync(channel):
    try:
        channel.sendall(b"\n\n\n\n")
    except OSError:
        return
    deadline = time.monotonic() + 1.5
    while time.monotonic() < deadline:
        try:
            read_reply(channel, 0.3)
        except Exception:
            return


def request(channel, payload, timeout=30, attempts=4):
    last = None
    for _ in range(attempts):
        try:
            channel.sendall(payload.encode() + b"\n")
            return read_reply(channel, timeout)
        except Exception as error:
            last = error
            resync(channel)
            time.sleep(0.3)
    raise RuntimeError(str(last))


def write_script(channel, source):
    data = source.encode("utf-8")
    encoded = SCRIPT_PATH.encode("utf-8").hex()
    for offset in range(0, len(data), 256):
        block = data[offset:offset + 256]
        request(channel, "WRITE %%s %%d %%s" %% (encoded, offset, block.hex()))
        time.sleep(0.002)


def main():
    global SCRIPT_PATH
    payload = json.loads(base64.b64decode(sys.argv[1]).decode("utf-8"))
    SCRIPT_PATH = payload.get("scriptPath") or SCRIPT_PATH
    script = base64.b64decode(payload.get("script") or "").decode("utf-8")
    text = payload.get("text") or ""
    channel = connect(time.monotonic() + 30)
    if channel is None:
        print(json.dumps({"ok": False, "error": "guest agent unavailable"}))
        return
    try:
        resync(channel)
        request(channel, "PING")
        write_script(channel, script)
        command = "%%s %%s %%s" %% (PYTHON, SCRIPT_PATH, text.encode("utf-8").hex())
        result = request(channel, "RUN " + command.encode("utf-8").hex(), timeout=90)
        print(json.dumps({"ok": True, "exitCode": result.get("exitCode")}))
    except Exception as error:
        print(json.dumps({"ok": False, "error": str(error)[:200]}))
    finally:
        resync(channel)
        try:
            channel.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        channel.close()


main()
''' % {"socket": AGENT_SOCKET, "script_path": GUEST_SCRIPT_PATH, "python": GUEST_PYTHON}


GUEST_FLUSH_SCRIPT = r'''import ctypes
import sys
import _winreg

kernel32 = ctypes.windll.kernel32
GENERIC_READ = 0x80000000
GENERIC_WRITE = 0x40000000
OPEN_EXISTING = 3
INVALID_HANDLE_VALUE = -1

_winreg.FlushKey(_winreg.HKEY_CURRENT_USER)
_winreg.FlushKey(_winreg.HKEY_LOCAL_MACHINE)
for volume in (u"\\\\.\\C:",):
    handle = kernel32.CreateFileW(volume, GENERIC_READ | GENERIC_WRITE, 3, None, OPEN_EXISTING, 0, None)
    if handle in (INVALID_HANDLE_VALUE, 0):
        sys.exit(1)
    flushed = kernel32.FlushFileBuffers(handle)
    kernel32.CloseHandle(handle)
    if not flushed:
        sys.exit(2)
sys.exit(0)
'''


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


def shutdown_guest(container):
    labels = container.labels or {}
    if labels.get('dojo.runtime_environment') != 'windows2000':
        return False
    try:
        exit_code, _ = container.exec_run(GUEST_SHUTDOWN_COMMAND, user='0', demux=False)
    except (docker.errors.DockerException, AttributeError, OSError):
        return False
    return exit_code == 0


def flush_guest_disk(container):
    if not guest_agent_available(container):
        return False
    payload = base64.b64encode(
        json.dumps(
            {
                "script": base64.b64encode(GUEST_FLUSH_SCRIPT.encode("utf-8")).decode("ascii"),
                "text": "",
                "scriptPath": "C:\\Lab\\Environment\\flush-disk.py",
            },
            ensure_ascii=False,
        ).encode("utf-8")
    ).decode("ascii")
    try:
        exit_code, output = container.exec_run(
            ["python3", "-c", CLIENT_SOURCE, payload], user="0", demux=False
        )
    except (docker.errors.DockerException, AttributeError, OSError):
        return False
    raw = (output or b"").decode("utf-8", errors="replace").strip().splitlines()
    for line in reversed(raw):
        try:
            result = json.loads(line)
        except ValueError:
            continue
        return bool(result.get("ok")) and result.get("exitCode") == 0
    return False


def _resolve_input_policy(container, clipboard_policy=None):
    if clipboard_policy is not None:
        return str(clipboard_policy).strip().lower()
    labels = getattr(container, "labels", None) or {}
    raw = str(labels.get("dojo.clipboard_policy") or "").strip().lower()
    if raw in {"bidirectional", "guest_to_host_only", "flag_only", "locked"}:
        return raw
    if str(labels.get("dojo.exam_mode") or "").strip().lower() in {"1", "true", "yes", "on"}:
        return "locked"
    return "bidirectional"


def _parse_json_tail(output):
    raw = (output or b"").decode("utf-8", errors="replace").strip().splitlines()
    for line in reversed(raw):
        try:
            parsed = json.loads(line)
            if isinstance(parsed, dict):
                return parsed
        except ValueError:
            continue
    return {}


def guest_agent_available(container):
    try:
        exit_code, _ = container.exec_run(
            ["/bin/sh", "-c", f"test -S {AGENT_SOCKET} -o -S {WIN11_AGENT_SOCKET}"],
            user="0",
            demux=False,
        )
    except (docker.errors.DockerException, AttributeError, OSError):
        return False
    return exit_code == 0


def _detect_input_backend(container):
    try:
        code, out = container.exec_run(
            [
                "/bin/sh",
                "-c",
                (
                    f"if test -S {WIN11_AGENT_SOCKET}; then echo win11; "
                    f"elif test -S {AGENT_SOCKET}; then echo win2k; "
                    f"elif test -S /tmp/.X11-unix/X0; then echo linux; "
                    f"else echo none; fi"
                ),
            ],
            user="0",
            demux=False,
        )
    except (docker.errors.DockerException, AttributeError, OSError):
        return "none"
    if code != 0:
        return "none"
    return (out or b"").decode("utf-8", errors="replace").strip().splitlines()[-1]


def type_text_in_guest(container, text, *, clipboard_policy=None):
    policy = _resolve_input_policy(container, clipboard_policy=clipboard_policy)
    if policy != "bidirectional":
        raise PermissionError(f"当前剪贴板策略（{policy}）禁止逐键文本注入")
    if not isinstance(text, str):
        raise ValueError("请输入要发送的文本")
    value = text
    if not value:
        raise ValueError("请输入要发送的文本")
    if "\x00" in value:
        raise ValueError("文本不能包含空字符 (NUL)")
    if len(value) > MAX_TEXT_LENGTH:
        raise ValueError(f"一次最多发送 {MAX_TEXT_LENGTH} 个字符")

    backend = _detect_input_backend(container)
    if backend == "linux":
        encoded = base64.b64encode(value.encode("utf-8")).decode("ascii")
        try:
            exit_code, output = container.exec_run(
                ["python3", "-c", LINUX_TYPING_CLIENT, encoded],
                user="1000",
                demux=False,
            )
        except (docker.errors.DockerException, AttributeError, OSError) as error:
            raise ValueError(f"无法连接实验环境：{str(error)[:120]}")
        result = _parse_json_tail(output)
        if exit_code != 0 or not result.get("ok"):
            raise ValueError(result.get("error") or "Linux 逐键文本注入失败")
        return {**result, "backend": "linux-xdotool", "unicode": True}

    if backend == "win11":
        encoded = base64.b64encode(json.dumps({"text": value}, ensure_ascii=False).encode("utf-8")).decode("ascii")
        try:
            exit_code, output = container.exec_run(
                ["python3", "-c", WIN11_TYPING_CLIENT, encoded],
                user="0",
                demux=False,
            )
        except (docker.errors.DockerException, AttributeError, OSError) as error:
            raise ValueError(f"无法连接实验环境：{str(error)[:120]}")
        result = _parse_json_tail(output)
        if exit_code != 0 or not result.get("ok"):
            raise ValueError(result.get("error") or "Windows 11 文本发送失败")
        return {**result, "backend": "win11-sendinput-unicode", "unicode": True}

    if backend != "win2k":
        raise ValueError("当前实验环境不支持文本直发")

    payload = base64.b64encode(
        json.dumps(
            {
                "script": base64.b64encode(GUEST_TYPING_SCRIPT.encode("utf-8")).decode("ascii"),
                "text": value,
            },
            ensure_ascii=False,
        ).encode("utf-8")
    ).decode("ascii")
    try:
        exit_code, output = container.exec_run(
            ["python3", "-c", CLIENT_SOURCE, payload], user="0", demux=False
        )
    except (docker.errors.DockerException, AttributeError, OSError) as error:
        raise ValueError(f"无法连接实验环境：{str(error)[:120]}")
    result = _parse_json_tail(output)
    if exit_code != 0 or not result.get("ok"):
        raise ValueError(result.get("error") or "文本发送失败")
    return {**result, "backend": "win2k-sendinput-unicode", "unicode": True}
