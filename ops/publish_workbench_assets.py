import argparse
import hashlib
import json
import re
from pathlib import Path

REQUIRED_DIST_ASSETS = (
    "platform-tokens.css",
    "platform-shell.css",
    "platform-primitives.css",
    "platform-archetypes.css",
    "platform-shell.js",
    "learning-player.js",
)


def verify_platform_shell_manifest(root):
    dist_dir = root / "dojo_theme/static/dist"
    manifest_path = dist_dir / "manifest.json"
    if not manifest_path.exists():
        raise SystemExit(f"Missing platform shell manifest: {manifest_path}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(manifest, dict):
        raise SystemExit("Invalid platform shell manifest format")
    for logical in REQUIRED_DIST_ASSETS:
        rel = manifest.get(logical)
        if not isinstance(rel, str) or not rel.startswith("dist/"):
            raise SystemExit(f"Manifest missing entry for {logical}")
        asset_path = root / "dojo_theme/static" / rel
        if not asset_path.exists():
            raise SystemExit(f"Missing dist asset referenced by manifest: {asset_path}")
        digest = hashlib.sha256(asset_path.read_bytes()).hexdigest()[:12]
        if digest not in asset_path.name:
            raise SystemExit(f"Hash mismatch for {asset_path}: expected {digest}")
    print(f"platform-shell manifest: {len(REQUIRED_DIST_ASSETS)} assets verified")


def publish(root, check=False):
    assets = root / "dojo_theme/static/js/dojo/workbench-v3"
    template = root / "dojo_theme/templates/teacher_workbench.html"
    bundle = (assets / "app.js").read_bytes()
    digest = hashlib.sha256(bundle).hexdigest()
    filename = f"app-{digest[:12]}.js"
    source = template.read_text()
    pattern = r"url_for\('views\.themes(?:_beta)?', path='js/dojo/workbench-v3/[^']+', v='[^']+'\)"
    target = f"url_for('views.themes_beta', path='js/dojo/workbench-v3/{filename}', v='{digest[:12]}')"
    updated, count = re.subn(pattern, target, source)
    if count != 1:
        raise SystemExit("Expected exactly one workbench script in the template")
    destinations = [assets / filename]
    if check:
        for path in destinations:
            if not path.exists() or path.read_bytes() != bundle:
                raise SystemExit(f"Outdated workbench asset: {path}")
        if source != updated:
            raise SystemExit("Workbench template does not reference the current fingerprint")
    else:
        for old in assets.glob("app-*.js"):
            if old.name != filename:
                old.unlink()
        for legacy_alias in ("app.dev.js", "app.min.js"):
            alias_path = assets / legacy_alias
            if alias_path.exists():
                alias_path.unlink()
        for path in destinations:
            path.write_bytes(bundle)
        template.write_text(updated)
    verify_platform_shell_manifest(root)
    print(f"workbench asset: {filename}")
    print(f"sha256: {digest}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    publish(args.root, args.check)
