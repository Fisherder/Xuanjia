import fcntl
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import sys
import tempfile
import uuid


def directory(path):
    if path.is_symlink():
        raise ValueError('重置路径包含符号链接，未更改文件。')
    path.mkdir(exist_ok=True)
    if not path.is_dir():
        raise ValueError('重置路径不是目录。')


def safe_file(root, relative):
    parts = PurePosixPath(relative)
    if parts.is_absolute() or not parts.parts or any(p in {'..', '.'} for p in parts.parts):
        raise ValueError('重置文件路径无效。')
    target = root
    for part in parts.parts:
        target = target / part
        if target.is_symlink():
            raise ValueError('重置文件不能是符号链接。')
    return target


def atomic_write(target, data):
    descriptor, temporary = tempfile.mkstemp(prefix='.reset-', dir=target.parent)
    try:
        with os.fdopen(descriptor, 'wb') as output:
            output.write(data)
            output.flush()
            os.fsync(output.fileno())
        os.chmod(temporary, 0o644)
        os.replace(temporary, target)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def reset(config, home=Path('/home/hacker'), starter=Path('/challenge/starter')):
    for key in ['course', 'assignment']:
        if not re.fullmatch(r'[a-z0-9][a-z0-9-]{0,79}', str(config.get(key, ''))):
            raise ValueError('缺少有效的本题工程目录配置。')
    root = home / 'courses' / config['course'] / config['assignment']
    current = home
    for part in root.relative_to(home).parts:
        current = current / part
        if current.is_symlink() or not current.is_dir():
            raise ValueError('本题工程目录尚未准备好。')
    names = list(dict.fromkeys(config.get('files') or [config['source']]))
    if not names or len(names) > 100:
        raise ValueError('本题重置文件清单无效。')
    for name in names:
        safe_file(root, name)
        source = safe_file(starter, name)
        if not source.is_file():
            raise ValueError('缺少本题起始文件：' + name)
    if not config.get('apply'):
        return {'files': names, 'workspace': str(root), 'preservesHome': True}
    snapshots = home
    for part in ['.local', 'share', 'aisecedu', 'question-resets', config['course'], config['assignment']]:
        snapshots = snapshots / part
        directory(snapshots)
    lock_path = snapshots / '.reset.lock'
    descriptor = os.open(lock_path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, 'w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        restore_id = config.get('restoreId')
        restored = None
        if restore_id:
            if not re.fullmatch(r'generic-[a-f0-9]{32}', str(restore_id)):
                raise ValueError('本题恢复点标识无效。')
            restored = safe_file(snapshots, restore_id)
            manifest = json.loads(safe_file(restored, 'manifest.json').read_text())
            if set(manifest['files']) != set(names):
                raise ValueError('恢复点与本题重置范围不一致。')
        backup_id = 'generic-' + uuid.uuid4().hex
        backup = snapshots / backup_id
        directory(backup)
        saved = {}
        for name in names:
            target = safe_file(root, name)
            saved[name] = None
            if target.exists():
                if not target.is_file():
                    raise ValueError('本题工作文件不是普通文件：' + name)
                data = target.read_bytes()
                saved[name] = hashlib.sha256(data).hexdigest()
                destination = safe_file(backup, name)
                destination.parent.mkdir(parents=True, exist_ok=True)
                atomic_write(destination, data)
        atomic_write(backup / 'manifest.json', json.dumps({'files': saved}, ensure_ascii=False).encode())
        for name in names:
            target = safe_file(root, name)
            if restored:
                expected = manifest['files'][name]
                if expected is None:
                    if target.exists():
                        target.unlink()
                    continue
                data = safe_file(restored, name).read_bytes()
                if hashlib.sha256(data).hexdigest() != expected:
                    raise ValueError('恢复点文件校验失败：' + name)
            else:
                data = safe_file(starter, name).read_bytes()
            target.parent.mkdir(parents=True, exist_ok=True)
            atomic_write(target, data)
        return {'files': names, 'workspace': str(root), 'backup': {'id': backup_id}, 'restoredFrom': restore_id, 'preservesHome': True}


if __name__ == '__main__':
    try:
        print(json.dumps({'success': True, 'result': reset(json.loads(sys.argv[1]))}, ensure_ascii=False))
    except (OSError, ValueError, KeyError) as error:
        print(json.dumps({'success': False, 'error': str(error)}, ensure_ascii=False))
        raise SystemExit(1)
