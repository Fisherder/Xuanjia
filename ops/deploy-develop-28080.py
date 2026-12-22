#!/usr/bin/env python3
"""Deploy the consolidated develop stack onto Server 10 (:28080)."""

import argparse
import hashlib
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[1]
INSTANCE = pathlib.Path("/srv/aisecedu-develop-instance")
DEFAULT_COMPOSE = ROOT / "ops" / "compose" / "develop-28080.compose.yml"
DSH_FILES = (
    "courseware.mjs",
    "courseware-compiler.mjs",
    "engine.mjs",
    "plugin-host.mjs",
    "server.mjs",
    "teaching-material.mjs",
    "teaching-workshop.mjs",
)
WORKSPACE_CONFIG_FILES = (
    ("workspace-dind-entrypoint.sh", 0o755),
    ("workspace-proxy.conf.template", 0o644),
)
ALL_WORKER_STREAMS = ",".join((
    "teaching:jobs",
    "teaching:coding-review",
    "teaching:authoring",
    "teaching:material-index",
    "teaching:materials",
))


def _copy_with_metadata(src, dst):
    src_path = pathlib.Path(src)
    dst_path = pathlib.Path(dst)
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    if src_path.is_dir():
        if dst_path.exists():
            shutil.rmtree(dst_path)
        shutil.copytree(src_path, dst_path)
        for root, dirs, files in os.walk(dst_path):
            os.chmod(root, 0o755)
            for name in files:
                os.chmod(pathlib.Path(root) / name, 0o644)
        return
    st = src_path.stat()
    with tempfile.NamedTemporaryFile(dir=dst_path.parent, delete=False) as tmp:
        tmp.write(src_path.read_bytes())
        tmp.flush()
        os.fsync(tmp.fileno())
    os.chown(tmp.name, st.st_uid, st.st_gid)
    os.chmod(tmp.name, st.st_mode & 0o777)
    os.replace(tmp.name, dst_path)


def _bootstrap_config(inst):
    cfg_dir = inst / "config"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(cfg_dir, 0o755)
    if (inst / "compose.yml").is_file() and (cfg_dir / "worker-env.json").is_file():
        return
    legacy = json.loads((inst / "compose.json").read_text()) if (inst / "compose.json").is_file() else None
    if legacy is None:
        return
    backup = inst / "compose.json.before-unified"
    if not backup.exists():
        _copy_with_metadata(inst / "compose.json", backup)
    services = legacy["services"]

    def _find_vol(service_name, mount_target):
        for entry in services[service_name].get("volumes", []):
            host, container = entry.split(":", 1)[:2]
            if container == mount_target or container.startswith(mount_target + ":"):
                return pathlib.Path(host)
        return None

    file_mappings = [
        (_find_vol("app", "/etc/aisecedu/app-env.json"), cfg_dir / "app-env.json"),
        (_find_vol("edge", "/etc/nginx/nginx.conf"), cfg_dir / "edge-nginx.conf"),
        (_find_vol("edge", "/etc/aisecedu/release-header.js"), cfg_dir / "release-header.js"),
        (_find_vol("edge", "/etc/aisecedu/dsh"), cfg_dir / "dsh-public"),
        (pathlib.Path(services["deepseek-harness"]["env_file"][0]["path"]), cfg_dir / "dsh-harness.env"),
        (pathlib.Path(services["agent-runtime"]["env_file"][0]["path"]), cfg_dir / "classroom-auth.env"),
        (pathlib.Path(services["agent-runtime"]["env_file"][1]["path"]), cfg_dir / "classroom-base.env"),
        (pathlib.Path(services["agent-runtime"]["env_file"][2]["path"]), cfg_dir / "projects.env"),
    ]
    for name in DSH_FILES:
        src = _find_vol("deepseek-harness", f"/service/{name}")
        if src:
            file_mappings.append((src, cfg_dir / "dsh-source" / name))

    for src, dst in file_mappings:
        if src and src.exists() and not dst.exists():
            _copy_with_metadata(src, dst)

    worker_dst = cfg_dir / "worker-env.json"
    worker_src = None
    if "teacher-chat" in services:
        worker_src = _find_vol("teacher-chat", "/etc/aisecedu/app-env.json")
    elif (cfg_dir / "worker-env.json").is_file():
        worker_src = worker_dst
    if worker_src and worker_src.is_file():
        st = worker_src.stat()
        worker_env = json.loads(worker_src.read_text())
        worker_env["TEACHING_WORKER_STREAMS"] = ALL_WORKER_STREAMS
        worker_env.pop("TEACHING_WORKER_STREAM", None)
        with tempfile.NamedTemporaryFile(dir=cfg_dir, delete=False) as tmp:
            tmp.write((json.dumps(worker_env, indent=2) + "\n").encode())
            tmp.flush()
            os.fsync(tmp.fileno())
        os.chown(tmp.name, st.st_uid, st.st_gid)
        os.chmod(tmp.name, st.st_mode & 0o777)
        os.replace(tmp.name, worker_dst)


def _sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else None


def _sync_dsh_source(inst, dsh_archive_path):
    if not dsh_archive_path:
        return False
    dsh_dir = inst / "config" / "dsh-source"
    dsh_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(dsh_dir, 0o755)
    changed = False
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = pathlib.Path(tmpdir)
        with tarfile.open(dsh_archive_path, "r:gz") as tf:
            tf.extractall(tmp)
        for name in DSH_FILES:
            src = tmp / name
            if not src.is_file():
                continue
            dst = dsh_dir / name
            if _sha256(src) != _sha256(dst):
                changed = True
            with tempfile.NamedTemporaryFile(dir=dsh_dir, delete=False) as out:
                out.write(src.read_bytes())
                out.flush()
                os.fsync(out.fileno())
            os.chmod(out.name, 0o644)
            os.replace(out.name, dst)
    return changed


def _rewrite_json_url(path, keys, old_url, new_url):
    if not path.is_file():
        return False
    st = path.stat()
    data = json.loads(path.read_text())
    changed = False
    for key in keys:
        if data.get(key) == old_url:
            data[key] = new_url
            changed = True
    if not changed:
        return False
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
        out.write((json.dumps(data, indent=2) + "\n").encode())
        out.flush()
        os.fsync(out.fileno())
    os.chown(out.name, st.st_uid, st.st_gid)
    os.chmod(out.name, st.st_mode & 0o777)
    os.replace(out.name, path)
    return True


def _prune_old_releases(inst, keep_names):
    for child in sorted(inst.glob("release-develop-web-*")):
        if child.name not in keep_names:
            shutil.rmtree(child)


def _sync_workspace_config(inst, workspace_archive_path):
    cfg_dir = inst / "config"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    changed = False
    if workspace_archive_path and pathlib.Path(workspace_archive_path).is_file():
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = pathlib.Path(tmpdir)
            with tarfile.open(workspace_archive_path, "r:gz") as tf:
                tf.extractall(tmp)
            for name, mode in WORKSPACE_CONFIG_FILES:
                src = tmp / name
                if not src.is_file():
                    continue
                dst = cfg_dir / name
                if _sha256(src) != _sha256(dst):
                    changed = True
                with tempfile.NamedTemporaryFile(dir=cfg_dir, delete=False) as out:
                    out.write(src.read_bytes())
                    out.flush()
                    os.fsync(out.fileno())
                os.chmod(out.name, mode)
                os.replace(out.name, dst)

    app_env_path = cfg_dir / "app-env.json"
    if app_env_path.is_file():
        app_env = json.loads(app_env_path.read_text())
        ws_secret = str(app_env.get("WORKSPACE_SECRET") or "").strip()
        if ws_secret:
            secret_path = cfg_dir / "workspace-secret.env"
            expected = f"WORKSPACE_SECRET={ws_secret}\n".encode()
            if not secret_path.is_file() or secret_path.read_bytes() != expected:
                changed = True
                with tempfile.NamedTemporaryFile(dir=cfg_dir, delete=False) as out:
                    out.write(expected)
                    out.flush()
                    os.fsync(out.fileno())
                os.chmod(out.name, 0o600)
                os.replace(out.name, secret_path)
    return changed


def apply_local(archive_path, compose_path, sha8, dsh_archive_path=None, workspace_archive_path=None):
    inst = INSTANCE
    _bootstrap_config(inst)
    dsh_changed = _sync_dsh_source(inst, dsh_archive_path)
    workspace_changed = _sync_workspace_config(inst, workspace_archive_path)
    cfg_dir = inst / "config"
    _rewrite_json_url(
        cfg_dir / "worker-env.json",
        ("GLOBAL_AGENT_RUNTIME_INTERNAL_URL",),
        "http://teaching-projects:3000/agent-runtime",
        "http://agent-runtime:3000/agent-runtime",
    )
    _rewrite_json_url(
        cfg_dir / "app-env.json",
        ("AISECEDU_ORDINARY_PROJECT_RUNTIME_URL",),
        "http://teaching-projects:3000/agent-runtime",
        "http://agent-runtime:3000/agent-runtime",
    )

    prev_current = None
    current_link = inst / "current"
    if current_link.is_symlink():
        prev_current = os.path.basename(os.readlink(current_link))

    rel_dir = inst / f"release-develop-web-{sha8}"
    if rel_dir.exists():
        shutil.rmtree(rel_dir)
    source_dir = rel_dir / "source"
    source_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(rel_dir, 0o755)
    subprocess.run(["tar", "-xzf", str(archive_path), "-C", str(source_dir)], check=True)
    subprocess.run(["chmod", "-R", "a+rX", str(source_dir)], check=True)

    staging_link = inst / f".current-{sha8}"
    if staging_link.exists() or staging_link.is_symlink():
        staging_link.unlink()
    staging_link.symlink_to(rel_dir.name)
    os.replace(staging_link, current_link)

    compose_dst = inst / "compose.yml"
    compose_dst.write_bytes(pathlib.Path(compose_path).read_bytes())

    base_cmd = [
        "docker",
        "compose",
        "-p",
        "aisecedu-develop",
        "--project-directory",
        str(inst),
        "-f",
        str(compose_dst),
    ]
    subprocess.run([*base_cmd, "config", "--quiet"], check=True)
    subprocess.run([*base_cmd, "up", "-d", "--remove-orphans"], check=True)
    recreate = ["app", "teaching-worker"]
    if dsh_changed:
        recreate.append("deepseek-harness")
    if workspace_changed:
        recreate.append("workspace-dind")
    subprocess.run([*base_cmd, "up", "-d", "--force-recreate", *recreate], check=True)

    for probe in ("/login", "/_aisecedu/dsh/health", "/agent-runtime/api/health"):
        for _ in range(30):
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:28080{probe}", timeout=4) as resp:
                    if resp.status == 200:
                        break
            except (urllib.error.URLError, OSError):
                pass
            import time
            time.sleep(1)
        else:
            raise RuntimeError(f"Timed out waiting for http://127.0.0.1:28080{probe}")

    keep = {rel_dir.name, "release-develop-web-65f07e9e"}
    if prev_current:
        keep.add(prev_current)
    _prune_old_releases(inst, keep)
    print(json.dumps({"deployed": sha8, "dshUpdated": dsh_changed, "kept": sorted(keep)}))


def deploy_remote(host, commit, compose_file):
    sha8 = subprocess.check_output(["git", "rev-parse", "--short=8", commit], cwd=ROOT, text=True).strip()
    full_sha = subprocess.check_output(["git", "rev-parse", commit], cwd=ROOT, text=True).strip()
    dsh_dir = ROOT / "services" / "deepseek-harness"
    compiler_out = dsh_dir / "courseware-compiler.mjs"
    compiler_existed = compiler_out.exists()
    node_bin = shutil.which("node") or "/opt/homebrew/opt/node@22/bin/node"
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = pathlib.Path(tmpdir)
        archive = tmp / f"stage-{sha8}.tar.gz"
        dsh_archive = tmp / f"dsh-{sha8}.tar.gz"
        ws_archive = tmp / f"workspace-{sha8}.tar.gz"
        subprocess.run(
            ["git", "archive", "--format=tar.gz", "-o", str(archive), full_sha, "dojo_plugin", "dojo_theme", "agent_skills"],
            cwd=ROOT,
            check=True,
        )
        compose_dir = ROOT / "ops" / "compose"
        with tarfile.open(ws_archive, "w:gz") as tf:
            for name, _ in WORKSPACE_CONFIG_FILES:
                src = compose_dir / name
                if src.is_file():
                    tf.add(src, arcname=name)
        try:
            subprocess.run([node_bin, str(dsh_dir / "build-courseware-compiler.mjs")], cwd=ROOT, check=True)
            with tarfile.open(dsh_archive, "w:gz") as tf:
                for name in DSH_FILES:
                    tf.add(dsh_dir / name, arcname=name)
        finally:
            if not compiler_existed and compiler_out.exists():
                compiler_out.unlink()

        remote_dir = f"/tmp/deploy-28080-{sha8}"
        subprocess.run(["ssh", host, f"rm -rf {remote_dir} && mkdir -p {remote_dir}"], check=True)
        subprocess.run(
            ["scp", "-q", str(archive), str(dsh_archive), str(ws_archive), str(compose_file), str(pathlib.Path(__file__).resolve()), f"{host}:{remote_dir}/"],
            check=True,
        )
        remote_cmd = (
            f"sudo python3 {remote_dir}/deploy-develop-28080.py --local-apply "
            f"--archive {remote_dir}/{archive.name} "
            f"--dsh-archive {remote_dir}/{dsh_archive.name} "
            f"--workspace-archive {remote_dir}/{ws_archive.name} "
            f"--compose {remote_dir}/{pathlib.Path(compose_file).name} "
            f"--sha8 {sha8} && rm -rf {remote_dir}"
        )
        subprocess.run(["ssh", host, remote_cmd], check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="dsh-remote")
    parser.add_argument("--commit", default="HEAD")
    parser.add_argument("--compose", default=str(DEFAULT_COMPOSE))
    parser.add_argument("--local-apply", action="store_true")
    parser.add_argument("--archive")
    parser.add_argument("--dsh-archive")
    parser.add_argument("--workspace-archive")
    parser.add_argument("--sha8")
    args = parser.parse_args()

    if args.local_apply:
        if not args.archive or not args.sha8:
            raise SystemExit("--local-apply requires --archive and --sha8")
        apply_local(args.archive, args.compose, args.sha8, args.dsh_archive, args.workspace_archive)
        return
    deploy_remote(args.host, args.commit, args.compose)


if __name__ == "__main__":
    main()
