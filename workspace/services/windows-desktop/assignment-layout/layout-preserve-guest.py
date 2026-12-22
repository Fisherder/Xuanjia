# coding: utf-8
import os
import sys
import json
import ctypes
import hashlib
import shutil
import struct
import subprocess
import traceback
import _winreg

VERSION = '20261110-preserve-depends-v1'
SUPPORT = u'C:/Lab/Environment'
COURSES = u'C:/Courses/software-security'
TASKS = {
    'ollydbg': (1, COURSES + u'/lab01-auth-analysis'),
    'stack-lab2': (2, u'C:/Lab/StackLab2'),
    'lab03-shellcode': (3, COURSES + u'/lab03-shellcode'),
    'lab04-fuzzing': (4, COURSES + u'/lab04-fuzzing'),
    'lab05-seh-virtual': (5, COURSES + u'/lab05-seh-virtual'),
    'lab06-format-string': (6, COURSES + u'/lab06-format-string'),
    'lab07-webgoat': (7, COURSES + u'/lab07-webgoat'),
}
kernel = ctypes.windll.kernel32
kernel.GetFileAttributesW.argtypes = [ctypes.c_wchar_p]
kernel.GetFileAttributesW.restype = ctypes.c_ulong
kernel.SetFileAttributesW.argtypes = [ctypes.c_wchar_p, ctypes.c_ulong]
kernel.SetFileAttributesW.restype = ctypes.c_int


def digest(path):
    h = hashlib.sha256()
    with open(path, 'rb') as stream:
        while True:
            block = stream.read(65536)
            if not block:
                break
            h.update(block)
    return h.hexdigest()


def shell_folder(hive, name):
    key = _winreg.OpenKey(hive, r'Software\Microsoft\Windows\CurrentVersion\Explorer\Shell Folders')
    try:
        return _winreg.QueryValueEx(key, name)[0]
    finally:
        _winreg.CloseKey(key)


def desktops():
    result = set()
    for hive, name in [(_winreg.HKEY_CURRENT_USER, 'Desktop'), (_winreg.HKEY_LOCAL_MACHINE, 'Common Desktop')]:
        try:
            result.add(shell_folder(hive, name))
        except WindowsError:
            pass
    for root in [u'C:/Documents and Settings', u'C:/WINNT/Profiles']:
        if os.path.isdir(root):
            for profile in os.listdir(root):
                for name in [u'Desktop', u'\u684c\u9762']:
                    path = os.path.join(root, profile, name)
                    if os.path.isdir(path):
                        result.add(os.path.normpath(path))
    return sorted(result)


def attributes(path, hidden, report):
    if not os.path.exists(path):
        return
    old = kernel.GetFileAttributesW(path)
    if old == 0xffffffff:
        raise WindowsError('Cannot read attributes: ' + path)
    new = old | 2 if hidden else old & ~2
    if new != old:
        if not kernel.SetFileAttributesW(path, new):
            raise WindowsError('Cannot update attributes: ' + path)
        report['attributes'].append({'path': path, 'before': old, 'after': new})


def copy_missing(source, target, report):
    if os.path.exists(target) or not os.path.isfile(source):
        return
    parent = os.path.dirname(target)
    if not os.path.isdir(parent):
        os.makedirs(parent)
    shutil.copy2(source, target)
    if digest(source) != digest(target):
        raise RuntimeError('Copy verification failed: ' + target)
    report['created'].append(target)


def tree_missing(source, target, report):
    if not os.path.isdir(source):
        return
    for directory, folders, files in os.walk(source):
        destination = os.path.join(target, os.path.relpath(directory, source))
        if not os.path.isdir(destination):
            os.makedirs(destination)
        for name in files:
            copy_missing(os.path.join(directory, name), os.path.join(destination, name), report)


def provision(mode, report):
    number, task = TASKS[mode]
    if number == 3:
        old = u'C:/Lab/Lab3'
        for name in [u'StackOverrun.exe', u'StackOverrun.cpp', u'shellcode.txt']:
            copy_missing(os.path.join(old, name), os.path.join(task, u'materials', name), report)
        for name in [u'README.txt', u'lab.json', u'check.cmd', u'edit-payload.cmd', u'\u5341\u516d\u8fdb\u5236\u7f16\u8f91\u8bf4\u660e.txt']:
            copy_missing(os.path.join(old, name), os.path.join(task, name), report)
        for name in [u'check.py', u'check_bar.exe']:
            copy_missing(os.path.join(old, name), os.path.join(SUPPORT, u'graders', u'lab03-shellcode', name), report)
        copy_missing(old + u'/payload.txt', task + u'/work/payload.txt', report)
        if not os.path.isdir(task + u'/work'):
            os.makedirs(task + u'/work')
    elif number == 4:
        old = u'C:/Lab/Lab4'
        for drive in 'DEFGHIJ':
            root = unicode(drive) + u':/'
            if os.path.isfile(root + u'lab04-fuzz.marker'):
                tree_missing(root, old, report)
                break
        for source, target in [(u'source/QuickFTP', u'materials/QuickFTP'), (u'source/HomeFTP', u'materials/HomeFTP'), (u'source/FTPFuzz', u'materials/FTPFuzz'), (u'materials', u'materials/docs')]:
            tree_missing(os.path.join(old, source), os.path.join(task, target), report)
        for source, target in [(u'source/FTPFuzz/fuzz.py', u'work/fuzz.py'), (u'crash-notes.txt', u'work/crash-notes.txt'), (u'fuzz-output.txt', u'work/fuzz-output.txt'), (u'README.txt', u'README.txt'), (u'lab.json', u'lab.json'), (u'check.cmd', u'check.cmd')]:
            copy_missing(os.path.join(old, source), os.path.join(task, target), report)
        copy_missing(old + u'/check.py', SUPPORT + u'/graders/lab04-fuzzing/check.py', report)


def protected_snapshot(task, desktop_paths):
    result = {}
    roots = [task]
    if os.path.isdir(u'C:/Lab'):
        roots.extend([u'C:/Lab/Lab3', u'C:/Lab/Lab4', u'C:/Lab/StackLab2'])
        for name in os.listdir(u'C:/Lab'):
            path = os.path.join(u'C:/Lab', name)
            if os.path.isfile(path):
                result[path] = digest(path)
    for root in roots:
        if os.path.isdir(root):
            for directory, folders, files in os.walk(root):
                for name in files:
                    path = os.path.join(directory, name)
                    result[path] = digest(path)
    for desktop in desktop_paths:
        for directory, folders, files in os.walk(desktop):
            for name in files:
                path = os.path.join(directory, name)
                result[path] = digest(path)
    return result


def restore_depends(desktop_paths, report):
    target_root = u'C:/Tools/Depends'
    candidates = [target_root]
    candidates.extend(desktop_paths)
    for root in [SUPPORT + u'/DesktopArchive', u'C:/Lab/Desktop-archive']:
        if os.path.isdir(root):
            candidates.extend(directory for directory, folders, files in os.walk(root))
    for name in [u'depends.exe', u'depends.dll']:
        target = os.path.join(target_root, name)
        for directory in candidates:
            source = os.path.join(directory, name)
            if os.path.isfile(source):
                copy_missing(source, target, report)
                break
        if not os.path.isfile(target):
            raise RuntimeError('Required Dependency Walker file is missing: ' + target)
        attributes(target, False, report)
    attributes(target_root, False, report)
    return target_root + u'/depends.exe'


def create_shortcuts(mode, depends, report):
    number, task = TASKS[mode]
    desktop = shell_folder(_winreg.HKEY_CURRENT_USER, 'Desktop')
    entries = [(u'lab%d \u9898\u76ee\u76ee\u5f55' % number, task, u'')]
    entries.append((u'OllyDbg', u'C:/OllyDBG_1.10_cao_cong/Ollydbg.exe', u''))
    if not os.path.isfile(os.path.join(desktop, u'Depends.exe')):
        entries.append((u'Depends', depends, u''))
    edit = task + (u'/work/payload.txt' if number == 3 else u'/work/fuzz.py' if number == 4 else u'/main.cpp')
    if os.path.isfile(u'C:/Tools/Notepad++/notepad++.exe'):
        entries.append((u'Notepad++', u'C:/Tools/Notepad++/notepad++.exe', u'"' + os.path.normpath(edit) + u'"'))
    else:
        entries.append((u'Notepad', u'C:/WINNT/notepad.exe', u'"' + os.path.normpath(edit) + u'"'))
    if number == 1:
        input_helper = SUPPORT + u'/set-input-layout.py'
        if os.path.isfile(input_helper):
            entries.append((u'\u5207\u6362\u82f1\u6587\u8f93\u5165', u'C:/Python27/pythonw.exe', u'"' + os.path.normpath(input_helper) + u'"'))
    if number == 4:
        entries.extend([(u'Home FTP - lab4', task + u'/materials/HomeFTP/HomeFtpServer.exe', u''), (u'Quick FTP - lab4', task + u"/materials/QuickFTP/Quick 'n Easy FTP Server.exe", u'')])
    def quote(value):
        return u'"' + value.replace(u'"', u'""') + u'"'
    lines = [u'Set s = CreateObject("WScript.Shell")']
    pending = []
    for label, target, arguments in entries:
        path = os.path.join(desktop, label + u'.lnk')
        if not os.path.exists(target):
            continue
        if not os.path.exists(path):
            working = os.path.dirname(target) if os.path.isfile(target) else task
            lines.extend([u'Set l = s.CreateShortcut(' + quote(os.path.normpath(path)) + u')', u'l.TargetPath = ' + quote(os.path.normpath(target)), u'l.WorkingDirectory = ' + quote(os.path.normpath(working)), u'l.Arguments = ' + quote(arguments), u'l.Save'])
            pending.append(path)
        attributes(path, False, report)
    script = SUPPORT + u'/layout-shortcuts-20261110.vbs'
    with open(script, 'wb') as stream:
        stream.write((u'\r\n'.join(lines) + u'\r\n').encode('utf-16'))
    code = subprocess.call([r'C:\WINNT\system32\cscript.exe', '//B', '//NoLogo', script], creationflags=0x08000000)
    if code:
        raise RuntimeError('Shortcut creation failed: ' + str(code))
    for path in pending:
        if not os.path.isfile(path):
            raise RuntimeError('Shortcut missing: ' + path)
        report['created'].append(path)


def visible(path):
    if not os.path.isdir(path):
        return []
    return sorted(name for name in os.listdir(path) if not kernel.GetFileAttributesW(os.path.join(path, name)) & 2)


def maintain(mode):
    number, task = TASKS[mode]
    report = {'version': VERSION, 'mode': mode, 'root': task, 'attributes': [], 'created': []}
    desktop_paths = desktops()
    before = protected_snapshot(task, desktop_paths)
    provision(mode, report)
    depends = restore_depends(desktop_paths, report)
    required = []
    if number == 3:
        required = [u'check.cmd', u'materials/StackOverrun.exe', u'materials/StackOverrun.cpp', u'materials/shellcode.txt']
    elif number == 4:
        required = [u'check.cmd', u'materials/HomeFTP/HomeFtpServer.exe', u"materials/QuickFTP/Quick 'n Easy FTP Server.exe", u'materials/FTPFuzz/ftpfuzz.exe', u'work/fuzz.py']
    for relative in required:
        if not os.path.isfile(os.path.join(task, relative)):
            raise RuntimeError('Required lab file is missing: ' + os.path.join(task, relative))
    root_clutter = [u'.idlerc', u'idlerc', u'432.winwmiex', u'432.winwmiex.rar', u'5.addusers.rar', u'Before.txt', u'DebPloit-test', u'DebPlot-test', u'ERunAsX.dll', u'ERunAsX.exe', u'Perl', u'Ruby191', u'UltraEdit', u'addusers.exe', u'logon.log', u'metasploit-latest-windows-installer.exe', u'test', u'test.txt']
    root_clutter.extend(name for name in os.listdir(u'C:/') if name.upper().startswith(u'FOUND.'))
    for name in root_clutter:
        attributes(u'C:/' + name, True, report)
    for path in [u'C:/Tools/setup', u'C:/Tools/synflood.exe', SUPPORT, u'C:/Lab/Optional', u'C:/Lab/Desktop-archive']:
        attributes(path, True, report)
    attributes(u'C:/Lab', number != 2, report)
    if number == 2:
        for name in [u'README.txt', u'compile.bat', u'crackme-original.exe', u'demo-original.exe', u'demo.exe', u'main.c', u'main.cpp', u'method1.exe', u'method2.exe', u'submit.bat', u'submit.exe', u'Lab3', u'Lab4']:
            attributes(u'C:/Lab/' + name, True, report)
        for name in [u'Originals', u'Materials', u'Practice', u'README.txt', u'edit-input.bat', u'editor.py', u'inspect.bat', u'inspect.exe', u'overflow_exe.dsp', u'overflow_exe.dsw', u'run.bat', u'run.py', u'submit.exe', u'submit.py']:
            attributes(os.path.join(task, name), True, report)
    if number in [3, 4]:
        for name in [u'check.py', u'check_bar.exe', u'layout.bat', u'lab04-layout.bat', u'setup.bat', u'lab4-desktop-cleanup.py', u'lab04-fuzz.marker', u'start.marker']:
            attributes(os.path.join(task, name), True, report)
        for name in [u'overflow_exe.exe', u'main.cpp']:
            attributes(os.path.join(task, u'materials', name), True, report)
    obsolete = set([u'fuzz', u'python-2.7.1.msi', u'rubyinstaller-1.9.1-p430.exe', u'ue_chinese.exe', u'vc6.lnk', u'\u5feb\u6377\u65b9\u5f0f Ollydbg.exe.lnk', u'\u5feb\u6377\u65b9\u5f0f Uedit32.exe.lnk', u'OllyDbg\u8c03\u8bd5\u5668.bat', u'VC6\u5f00\u53d1\u73af\u5883.bat', u'\u68c0\u67e5\u5e76\u83b7\u53d6Flag.bat', u'01 \u9898\u76ee\u76ee\u5f55.lnk', u'02 OllyDbg.lnk', u'03 \u68c0\u67e5\u7ed3\u679c.lnk', u'04 \u4ee3\u7801\u7f16\u8f91.lnk', u'04 \u4ee3\u7801\u7f16\u8f91\u5668.lnk', u'\u68c0\u67e5\u7ed3\u679c.lnk', u'\u8fde\u63a5\u5230 Internet.LNK'])
    for i in range(1, 8):
        if i != number:
            obsolete.add(u'lab%d \u9898\u76ee\u76ee\u5f55.lnk' % i)
    obsolete.add(u'Home Ftp Server.lnk')
    if number == 4:
        obsolete.discard(u'fuzz')
        obsolete.update([u'\u7b2c\u56db\u6b21\u5b9e\u9a8c - OllyDbg.lnk', u'\u7b2c\u56db\u6b21\u5b9e\u9a8c - Home Ftp Server.lnk'])
    personal = os.path.normcase(os.path.normpath(shell_folder(_winreg.HKEY_CURRENT_USER, 'Desktop')))
    for desktop in desktop_paths:
        for name in os.listdir(desktop):
            path = os.path.join(desktop, name)
            fallback_editor = name == u'Notepad.lnk' and os.path.isfile(u'C:/Tools/Notepad++/notepad++.exe')
            if name in obsolete or name.lower() == 'depends.dll' or fallback_editor or (name == u'Notepad++.lnk' and os.path.normcase(os.path.normpath(desktop)) != personal):
                attributes(path, True, report)
            elif name.lower() in ['depends.exe', 'depends.lnk']:
                attributes(path, False, report)
            elif number == 4 and name == u'fuzz':
                attributes(path, False, report)
    create_shortcuts(mode, depends, report)
    key = _winreg.CreateKey(_winreg.HKEY_CURRENT_USER, r'Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced')
    try:
        for name, value in [('Hidden', 2), ('ShowSuperHidden', 0), ('HideFileExt', 0)]:
            _winreg.SetValueEx(key, name, 0, _winreg.REG_DWORD, value)
    finally:
        _winreg.CloseKey(key)
    shell = ctypes.windll.shell32
    state = (ctypes.c_ulong * 16)()
    settings = shell[68]
    settings.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int]
    settings.restype = None
    mask = 0x00000001 | 0x00000002 | 0x00020000 | 0x00040000
    settings(ctypes.byref(state), mask, 0)
    state[0] = (state[0] | 2) & ~((1 << 0) | (1 << 13) | (1 << 15))
    settings(ctypes.byref(state), mask, 1)
    shell.SHChangeNotify(0x08000000, 0, None, None)
    changed = [path for path, fingerprint in before.items() if not os.path.isfile(path) or digest(path) != fingerprint]
    if changed:
        raise RuntimeError('Existing file changed: ' + repr(changed))
    report['protectedFileCount'] = len(before)
    report['originalFilesUnchanged'] = True
    report['depends'] = {'exe': depends, 'sha256': digest(depends), 'dll': os.path.dirname(depends) + u'/depends.dll'}
    report['visibleRoot'] = visible(u'C:/')
    report['visibleTaskFiles'] = visible(task)
    report['visibleDesktopFiles'] = dict((path, visible(path)) for path in desktop_paths)
    report['status'] = 'READY'
    return report


def emit(report):
    raw = json.dumps(report, ensure_ascii=True)
    if len(raw) >= 262000:
        raise RuntimeError('Layout receipt exceeds shared disk area')
    block = struct.pack('<8sI', 'AISELAYP', len(raw)) + raw
    block += '\0' * ((-len(block)) % 512)
    with open(r'\\.\PhysicalDrive1', 'r+b', 0) as disk:
        disk.seek(393216)
        disk.write(block)
        disk.flush()


if __name__ == '__main__':
    try:
        result = maintain(sys.argv[1])
    except Exception:
        result = {'status': 'FAILED', 'version': VERSION, 'error': traceback.format_exc()}
    result['runId'] = sys.argv[2] if len(sys.argv) > 2 else None
    with open(SUPPORT + u'/layout-preserve-20261110.json', 'wb') as stream:
        stream.write(json.dumps(result, ensure_ascii=True, indent=2))
    emit(result)
    sys.exit(0 if result['status'] == 'READY' else 1)
