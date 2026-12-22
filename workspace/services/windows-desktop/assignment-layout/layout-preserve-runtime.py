import argparse
import fcntl
import importlib.util
import json
import os
from pathlib import Path
import struct
import subprocess
import time
import uuid

ROOT = Path('/usr/local/lib/windows-lab')
STATE = Path('/var/lib/windows-lab')
VERSION = '20261110-preserve-depends-v1'


def mode_name(mode):
    return os.environ.get('DOJO_LAYOUT_MODE', mode)


def wait_tools(mode):
    deadline = time.monotonic() + 900
    while True:
        editor = not (ROOT / 'code-editor').is_dir() or (STATE / 'code-editor.json').is_file()
        hexd = not (ROOT / 'hex-editor').is_dir() or (STATE / 'hex-editor.json').is_file()
        if editor and hexd:
            return
        if time.monotonic() >= deadline:
            raise RuntimeError('Waiting for course editor installation before final desktop cleanup')
        time.sleep(2)


def apply_layout(mode, after_tools=False):
    if after_tools:
        wait_tools(mode)
    spec = importlib.util.spec_from_file_location('layout_transport', ROOT / 'clipboard.py')
    transport = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(transport)
    lock = (STATE / 'code-editor.lock').open('a')
    guest = None
    deadline = time.monotonic() + 300
    try:
        while True:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise RuntimeError('Directory maintenance is waiting for the guest channel')
                time.sleep(1)
        guest = transport.agent_session(30)
        if mode == 'ollydbg':
            found = guest.run(r'cmd /c if exist C:\Courses\software-security\lab01-auth-analysis (exit 0) else (exit 9)')
            if found.get('exitCode') != 0:
                transport.close_agent(guest)
                guest = None
                fcntl.flock(lock, fcntl.LOCK_UN)
                subprocess.run(['/usr/bin/python3', str(ROOT / 'tidy-runtime-legacy.py'), 'ollydbg'], check=True, timeout=660)
                fcntl.flock(lock, fcntl.LOCK_EX)
                guest = transport.agent_session(30)
        if mode == 'lab03-shellcode':
            assets = ROOT / 'lab3-assets'
            names = ['StackOverrun.exe', 'StackOverrun.cpp', 'shellcode.txt', 'README.txt', 'lab.json', 'check.cmd', 'check.py', 'check_bar.exe', 'payload.txt', 'edit-payload.cmd', '\u5341\u516d\u8fdb\u5236\u7f16\u8f91\u8bf4\u660e.txt']
            result = guest.run(r'cmd /c if not exist C:\Lab\Lab3 mkdir C:\Lab\Lab3')
            if result.get('exitCode') != 0:
                raise RuntimeError('Cannot create the Lab 3 support directory')
            for name in names:
                source = assets / name
                if not source.is_file():
                    continue
                target = 'C:\\Lab\\Lab3\\'.replace('\\\\', '\\') + name
                result = guest.run('cmd /c if exist "' + target + '" (exit 0) else (exit 9)')
                if result.get('exitCode') == 0:
                    continue
                guest.write(target, source.read_bytes(), chunk=1024)
        guest.write(r'C:\Lab\Environment\layout-preserve-20261110.py', (ROOT / 'layout-preserve-guest.py').read_bytes(), chunk=1024)
        token = uuid.uuid4().hex
        result = guest.run(r'C:\Python27\python.exe C:\Lab\Environment\layout-preserve-20261110.py ' + mode + ' ' + token, timeout=300)
        with (STATE / 'clipboard.img').open('rb') as disk:
            disk.seek(393216)
            magic, length = struct.unpack('<8sI', disk.read(12))
            if magic != b'AISELAYP' or length >= 262000:
                raise RuntimeError('Invalid directory maintenance receipt')
            report = json.loads(disk.read(length))
        if report.get('runId') != token:
            raise RuntimeError('Stale directory maintenance receipt')
        if result.get('exitCode') != 0 or report.get('status') != 'READY':
            raise RuntimeError(report.get('error', 'Guest maintenance failed'))
        status = STATE / 'layout-preserve-20261110.json'
        status.write_text(json.dumps(report, ensure_ascii=False, indent=2))
        status.chmod(0o600)
        report['toolsReady'] = after_tools
        (STATE / 'desktop-layout.json').write_text(json.dumps(report, ensure_ascii=False, indent=2))
        (STATE / 'desktop-layout-status.json').write_text(json.dumps({'status':'READY','version':VERSION,'mode':mode,'root':report['root']}))
        (STATE / 'layout-preserve-status.json').write_text(json.dumps({'status':'READY','version':VERSION,'mode':mode,'root':report['root']}))
        status.write_text(json.dumps(report, ensure_ascii=False, indent=2))
        print(json.dumps({'status': 'READY', 'mode': mode, 'protectedFileCount': report['protectedFileCount'], 'originalFilesUnchanged': report['originalFilesUnchanged'], 'created': len(report['created']), 'depends': report['depends']}, ensure_ascii=True), flush=True)
        return report
    finally:
        if guest is not None:
            transport.close_agent(guest)
        fcntl.flock(lock, fcntl.LOCK_UN)
        lock.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('mode')
    parser.add_argument('--wait-tools',action='store_true')
    args = parser.parse_args()
    mode = mode_name(args.mode)
    deadline = time.monotonic() + 900
    while True:
        try:
            return apply_layout(mode, args.wait_tools or mode in ['ollydbg','stack-lab2'])
        except Exception as error:
            status = {'status': 'FAILED', 'mode': mode, 'version': VERSION, 'error': str(error), 'retrying': time.monotonic() < deadline}
            path = STATE / 'layout-preserve-status.json'
            path.write_text(json.dumps(status))
            path.chmod(0o600)
            print(json.dumps(status), flush=True)
            if time.monotonic() >= deadline:
                raise
            time.sleep(10)


if __name__ == '__main__':
    main()
