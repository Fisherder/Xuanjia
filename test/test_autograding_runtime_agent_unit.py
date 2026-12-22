from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import pathlib
import shutil
import subprocess
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
AGENT_C_PATH = ROOT / "workspace/services/windows-desktop/win2k-c-agent/aisecedu_agent.c"
RUNTIME_PY_PATH = ROOT / "workspace/services/windows-desktop/runtime.py"
FILEBRIDGE_PY_PATH = ROOT / "workspace/services/filebridge/server.py"


def _load_module(name: str, path: pathlib.Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_win2k_c_agent_source_contracts_and_dynamic_root():
    src = AGENT_C_PATH.read_text(encoding="utf-8")
    assert 'wcsncpy(g_state.coursework_root, L"C:\\\\CourseWork"' not in src
    assert '"AISECEDU_LAB_ROOT"' in src
    assert '"AISECEDU_LAB_MANIFEST"' in src
    assert "#define AISE_MSG_FILE_PULL_REQ 0x16" in src
    assert "#define AISE_MSG_FILE_PULL_CHUNK 0x17" in src
    assert "#define AISE_MAX_FILE_PULL_BYTES (16U * 1024U * 1024U)" in src
    assert "FILE_ATTRIBUTE_REPARSE_POINT" in src
    assert "GetFileType(fh) != FILE_TYPE_DISK" in src
    assert "GetFullPathNameW" in src
    assert "sha256_final" in src
    assert "handle_file_pull_req" in src


def test_win2k_c_agent_compiled_portable_core_paths_and_sha256(tmp_path):
    compiler = shutil.which("clang") or shutil.which("gcc")
    if not compiler:
        pytest.skip("C compiler unavailable")

    expected_empty = hashlib.sha256(b"").hexdigest()
    expected_abc = hashlib.sha256(b"abc").hexdigest()
    binary_blob = bytes([0x4D, 0x5A, 0x00, 0x90] * 50)
    expected_blob = hashlib.sha256(binary_blob).hexdigest()

    harness = tmp_path / "agent_core_harness.c"
    harness.write_text(
        f"""
#define AISE_PORTABLE_CORE_ONLY 1
#include "{AGENT_C_PATH.as_posix()}"

static int check_sha256(const uint8_t *data, size_t len, const char *expected) {{
    sha256_ctx_t ctx;
    uint8_t digest[32];
    char hex[65];
    sha256_init(&ctx);
    sha256_update(&ctx, data, len);
    sha256_final(&ctx, digest);
    sha256_to_hex(digest, hex);
    if (strcmp(hex, expected) != 0) {{
        fprintf(stderr, "sha256 mismatch: got=%s expected=%s\\n", hex, expected);
        return 0;
    }}
    return 1;
}}

int main(void) {{
    char out[AISE_MAX_PATH_UTF8];
    uint8_t blob[200];
    size_t i;

    if (!normalize_and_validate_lab_root_utf8("C:\\\\CourseWork", out, sizeof(out)) ||
        strcmp(out, "C:\\\\CourseWork") != 0) return 10;
    if (!normalize_and_validate_lab_root_utf8("C:/Courses/software-security/lab01-auth-analysis/", out, sizeof(out)) ||
        strcmp(out, "C:\\\\Courses\\\\software-security\\\\lab01-auth-analysis") != 0) return 11;
    if (!normalize_and_validate_lab_root_utf8("c:\\\\Lab\\\\StackLab2", out, sizeof(out)) ||
        strcmp(out, "C:\\\\Lab\\\\StackLab2") != 0) return 12;
    if (!normalize_and_validate_lab_root_utf8("C:\\\\Course\\\\unit1", out, sizeof(out)) ||
        strcmp(out, "C:\\\\Course\\\\unit1") != 0) return 13;

    if (normalize_and_validate_lab_root_utf8("D:\\\\Courses\\\\lab01", out, sizeof(out))) return 20;
    if (normalize_and_validate_lab_root_utf8("\\\\\\\\evil-host\\\\share\\\\CourseWork", out, sizeof(out))) return 21;
    if (normalize_and_validate_lab_root_utf8("C:\\\\Windows\\\\System32", out, sizeof(out))) return 22;
    if (normalize_and_validate_lab_root_utf8("C:\\\\Courses\\\\..\\\\Windows", out, sizeof(out))) return 23;
    if (normalize_and_validate_lab_root_utf8("C:\\\\Courses\\\\software-security\\\\private", out, sizeof(out))) return 24;
    if (normalize_and_validate_lab_root_utf8("C:\\\\Courses\\\\lab1:ads", out, sizeof(out))) return 25;
    if (normalize_and_validate_lab_root_utf8("CourseWork\\\\lab1", out, sizeof(out))) return 26;
    if (normalize_and_validate_lab_root_utf8("", out, sizeof(out))) return 27;

    if (!extract_manifest_root_utf8("  C:\\\\Courses\\\\software-security\\\\lab06-format-string\\r\\n", out, sizeof(out)) ||
        strcmp(out, "C:\\\\Courses\\\\software-security\\\\lab06-format-string") != 0) return 30;
    if (!extract_manifest_root_utf8("{{\\"studentRoot\\":\\"C:\\\\\\\\Lab\\\\\\\\StackLab2\\"}}", out, sizeof(out)) ||
        strcmp(out, "C:\\\\Lab\\\\StackLab2") != 0) return 31;
    if (!extract_manifest_root_utf8("{{\\"AISECEDU_LAB_ROOT\\":\\"C:\\\\\\\\Courses\\\\\\\\software-security\\\\\\\\lab01-auth-analysis\\"}}", out, sizeof(out)) ||
        strcmp(out, "C:\\\\Courses\\\\software-security\\\\lab01-auth-analysis") != 0) return 32;
    if (extract_manifest_root_utf8("{{\\"studentRoot\\":\\"C:\\\\\\\\Windows\\\\\\\\System32\\"}}", out, sizeof(out))) return 33;

    if (!validate_rel_path_utf8("work/method1.exe", out, sizeof(out)) ||
        strcmp(out, "work\\\\method1.exe") != 0) return 40;
    if (!validate_rel_path_utf8("work\\\\stage1_foo.hex", out, sizeof(out)) ||
        strcmp(out, "work\\\\stage1_foo.hex") != 0) return 41;
    if (!validate_rel_path_utf8("password.txt", out, sizeof(out)) ||
        strcmp(out, "password.txt") != 0) return 42;

    if (validate_rel_path_utf8("../secret.txt", out, sizeof(out))) return 50;
    if (validate_rel_path_utf8("work/../../Windows/win.ini", out, sizeof(out))) return 51;
    if (validate_rel_path_utf8("C:\\\\CourseWork\\\\method1.exe", out, sizeof(out))) return 52;
    if (validate_rel_path_utf8("/etc/passwd", out, sizeof(out))) return 53;
    if (validate_rel_path_utf8("\\\\\\\\server\\\\share\\\\file", out, sizeof(out))) return 54;
    if (validate_rel_path_utf8("work/a.exe:hidden", out, sizeof(out))) return 55;
    if (validate_rel_path_utf8("work/flag", out, sizeof(out))) return 56;
    if (validate_rel_path_utf8("work/flag.txt", out, sizeof(out))) return 57;
    if (validate_rel_path_utf8("work/check6.exe", out, sizeof(out))) return 58;
    if (validate_rel_path_utf8("work/verifier.py", out, sizeof(out))) return 59;
    if (validate_rel_path_utf8("private/key.pem", out, sizeof(out))) return 60;
    if (validate_rel_path_utf8("work/CON.txt", out, sizeof(out))) return 61;
    if (validate_rel_path_utf8("work/NUL", out, sizeof(out))) return 62;
    if (validate_rel_path_utf8("work/method1.exe.", out, sizeof(out))) return 63;
    if (validate_rel_path_utf8("work/a*b.exe", out, sizeof(out))) return 64;
    if (validate_rel_path_utf8("work/", out, sizeof(out))) return 65;

    if (!check_sha256((const uint8_t *)"", 0, "{expected_empty}")) return 70;
    if (!check_sha256((const uint8_t *)"abc", 3, "{expected_abc}")) return 71;
    for (i = 0; i < 50; i++) {{
        blob[i * 4] = 0x4DU;
        blob[i * 4 + 1] = 0x5AU;
        blob[i * 4 + 2] = 0x00U;
        blob[i * 4 + 3] = 0x90U;
    }}
    if (!check_sha256(blob, sizeof(blob), "{expected_blob}")) return 72;

    crc32_init();
    if (crc32_compute((const uint8_t *)"123456789", 9) != 0xCBF43926U) return 73;

    return 0;
}}
""",
        encoding="utf-8",
    )

    binary = tmp_path / "agent_core_harness"
    compile_res = subprocess.run(
        [compiler, "-std=c99", "-Wall", "-Wextra", "-Werror", "-Wno-unused-function", str(harness), "-o", str(binary)],
        capture_output=True,
        text=True,
    )
    assert compile_res.returncode == 0, compile_res.stderr

    run_res = subprocess.run([str(binary)], capture_output=True, text=True)
    assert run_res.returncode == 0, f"harness failed with code {run_res.returncode}: {run_res.stderr}"


def test_windows_runtime_evidence_export_redaction_and_hmac(tmp_path):
    rt = _load_module("test_windows_runtime_ag", RUNTIME_PY_PATH)

    state_dir = tmp_path / "windows-lab"
    coursework_dir = state_dir / "coursework"
    outside_dir = tmp_path / "outside"
    (coursework_dir / "work").mkdir(parents=True)
    outside_dir.mkdir()

    secret_flag = "pwn.college{win2k_secret_flag_token_123}"
    expected_flag_prefix = hashlib.sha256(secret_flag.encode("utf-8")).hexdigest()[:16]

    (state_dir / "ready.json").write_text(
        json.dumps({"ok": True, "ready": True, "status": "READY", "runtime": "windows2000"}),
        encoding="utf-8",
    )
    (state_dir / "guest-progress.json").write_text(
        json.dumps({
            "ready": True,
            "os": "windows2000",
            "updatedAt": "2026-12-20T18:00:00Z",
            "summary": "2 methods modified",
            "workCopies": {"demoPatched": False, "method1Patched": True, "method2Patched": True},
            "flagFilePresent": True,
            "studentHasStarted": True,
            "observations": ["work/method1.exe", "work/method2.exe"],
            "probeMask": 6,
            "error": None,
        }),
        encoding="utf-8",
    )
    (state_dir / "verifier.json").write_text(
        json.dumps({
            "ok": True,
            "methods": ["COND_BRANCH_INVERT", "COND_BRANCH_NOP_FALLTHROUGH"],
            "rawOutput": f"PASS {secret_flag}",
        }),
        encoding="utf-8",
    )
    (state_dir / "check6-result.json").write_text(
        json.dumps({
            "passed": True,
            "FOO_ADDR": "0x004010A0",
            "CALL_TARGET": "0x004010A0",
            "IN_STACK_BUF": False,
        }),
        encoding="utf-8",
    )
    (state_dir / "corrupt.json").write_text("{not valid json", encoding="utf-8")

    outside_secret = outside_dir / "host_secret.json"
    outside_secret.write_text(json.dumps({"secret": "TOP_SECRET_OUTSIDE"}), encoding="utf-8")
    (state_dir / "escape.json").symlink_to(outside_secret)

    method1_bytes = b"MZ\x90\x00patched-method-1"
    (coursework_dir / "work" / "method1.exe").write_bytes(method1_bytes)
    (coursework_dir / "work" / "big.bin").write_bytes(b"A" * 64)
    (coursework_dir / "work" / "evil_link.exe").symlink_to(outside_secret)

    out_file = tmp_path / "exported" / "evidence.json"
    hmac_key = "host-evidence-signing-key"
    snapshot = rt.export_windows_lab_evidence_snapshot(
        output_path=out_file,
        state_dir=state_dir,
        coursework_dir=coursework_dir,
        lab_root=r"C:\Courses\software-security\lab01-auth-analysis",
        hmac_secret=hmac_key,
    )

    assert out_file.is_file()
    raw_exported = out_file.read_text(encoding="utf-8")
    assert secret_flag not in raw_exported
    assert "TOP_SECRET_OUTSIDE" not in raw_exported
    assert "[REDACTED_FLAG]" in raw_exported

    assert snapshot["schemaVersion"] == "aisecedu.windows-lab-evidence/1.0"
    assert snapshot["runtime"] == "windows2000"
    assert snapshot["labRoot"] == r"C:\Courses\software-security\lab01-auth-analysis"
    assert snapshot["trustLevels"] == {"guestProgress": 2, "verifierRecords": 4, "courseworkArtifacts": 3}

    gp = snapshot["guestProgress"]
    assert gp["present"] is True
    assert gp["ready"] is True
    assert gp["flagFilePresent"] is True
    assert gp["studentHasStarted"] is True
    assert gp["workCopies"]["method1Patched"] is True
    assert gp["workCopies"]["method2Patched"] is True
    assert gp["workCopies"]["demoPatched"] is False
    assert gp["probeMask"] == 6

    verifier_sources = {item["source"]: item for item in snapshot["verifierEvidence"]}
    assert set(verifier_sources) == {"verifier.json", "check6-result.json"}
    assert verifier_sources["verifier.json"]["trustLevel"] == 4
    assert verifier_sources["verifier.json"]["ok"] is True
    assert verifier_sources["verifier.json"]["payload"]["rawOutput"] == "PASS [REDACTED_FLAG]"
    assert verifier_sources["check6-result.json"]["ok"] is True

    artifacts = {item["relativePath"]: item for item in snapshot["courseworkArtifacts"]}
    assert "work/method1.exe" in artifacts
    assert "work/evil_link.exe" not in artifacts
    assert artifacts["work/method1.exe"]["sha256"] == hashlib.sha256(method1_bytes).hexdigest()
    assert artifacts["work/method1.exe"]["sizeBytes"] == len(method1_bytes)

    assert snapshot["summary"]["flagDetected"] is True
    assert expected_flag_prefix in snapshot["summary"]["flagSha256Prefixes"]
    assert snapshot["summary"]["verifierRecordCount"] == 2
    assert any(err["file"] == "corrupt.json" for err in snapshot["errors"])
    assert any(err["file"] == "escape.json" for err in snapshot["errors"])

    assert rt.verify_windows_lab_evidence_bundle(snapshot, hmac_secret=hmac_key) is True
    assert rt.verify_windows_lab_evidence_bundle(snapshot, hmac_secret="wrong-key") is False
    tampered = json.loads(raw_exported)
    tampered["summary"]["flagDetected"] = False
    assert rt.verify_windows_lab_evidence_bundle(tampered, hmac_secret=hmac_key) is False

    capped = rt.collect_windows_lab_evidence(
        state_dir=state_dir,
        coursework_dir=coursework_dir,
        max_artifact_bytes=32,
    )
    capped_map = {item["relativePath"]: item for item in capped["courseworkArtifacts"]}
    assert capped_map["work/big.bin"]["tooLarge"] is True
    assert capped_map["work/big.bin"]["sha256"] is None
    assert capped_map["work/method1.exe"]["tooLarge"] is False

    cli_proc = subprocess.run(
        [
            sys.executable,
            str(RUNTIME_PY_PATH),
            "--export-evidence",
            "--state-dir",
            str(state_dir),
            "--coursework-dir",
            str(coursework_dir),
            "--lab-root",
            r"C:\Courses\software-security\lab01-auth-analysis",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    cli_payload = json.loads(cli_proc.stdout)
    assert cli_payload["schemaVersion"] == "aisecedu.windows-lab-evidence/1.0"
    assert secret_flag not in cli_proc.stdout
    assert rt.verify_windows_lab_evidence_bundle(cli_payload) is True


def test_windows_runtime_qemu_82_90_compatibility_no_regression(monkeypatch, tmp_path):
    rt = _load_module("test_windows_runtime_qemu", RUNTIME_PY_PATH)
    monkeypatch.setattr(rt, "STATE", tmp_path / "state")
    monkeypatch.delenv("WINDOWS_QEMU_MACHINE", raising=False)
    monkeypatch.delenv("WINDOWS_VIRTIO_GPU", raising=False)
    monkeypatch.delenv("WINDOWS_VIRTIO_SCSI", raising=False)
    monkeypatch.delenv("WINDOWS_VIRTIO_SERIAL", raising=False)

    caps_82 = {"major": 8, "minor": 2, "version_str": "8.2", "dbus_display": False, "mapped_ram": False, "userfaultfd": False, "zstd": "/usr/bin/zstd"}
    cmd_82, meta_82 = rt.build_qemu_command(caps_82, tmp_path / "tpm.sock", None, None, None)
    assert meta_82["machine"] == "pc-q35-8.2,smm=on"
    assert meta_82["display_mode"] == "local-rfb"
    assert meta_82["snapshot_mode"] == "cold-boot"
    assert "-nic" in cmd_82 and cmd_82[cmd_82.index("-nic") + 1] == "none"
    assert "-incoming" not in cmd_82

    caps_90 = {"major": 9, "minor": 0, "version_str": "9.0", "dbus_display": True, "mapped_ram": True, "userfaultfd": True, "zstd": "/usr/bin/zstd"}
    snap = {"mode": "mapped-ram-uffd", "ram": tmp_path / "vm.ram", "memory_mb": 4096, "smp": 4}
    cmd_90, meta_90 = rt.build_qemu_command(caps_90, tmp_path / "tpm.sock", tmp_path / "dbus.sock", None, snap)
    assert meta_90["machine"] == "pc-q35-9.0,smm=on"
    assert meta_90["display_mode"] == "dbus"
    assert meta_90["snapshot_mode"] == "mapped-ram-uffd"
    assert "-incoming" in cmd_90 and cmd_90[cmd_90.index("-incoming") + 1] == "defer"
    assert "-nic" in cmd_90 and cmd_90[cmd_90.index("-nic") + 1] == "none"

    golden = tmp_path / "golden"
    golden.mkdir()
    (golden / "course-seed.qcow2").write_bytes(b"seed")
    (golden / "vars.fd").write_bytes(b"vars")
    (golden / "swtpm-state").mkdir()
    (golden / "vm.ram").write_bytes(b"ram-image")
    (golden / "vm.ram.zst").write_bytes(b"zst-image")
    (golden / "manifest.json").write_text(
        json.dumps({
            "disk": "course-seed.qcow2",
            "vars": "vars.fd",
            "tpm_dir": "swtpm-state",
            "ram": "vm.ram",
            "ram_zst": "vm.ram.zst",
        }),
        encoding="utf-8",
    )
    monkeypatch.setattr(rt, "GOLDEN_DIR", golden)
    assert rt.resolve_golden_snapshot(caps_90)["mode"] == "mapped-ram-uffd"
    assert rt.resolve_golden_snapshot(caps_82)["mode"] == "qemu82-zstd"


def _http_json(url: str) -> tuple[int, dict]:
    try:
        with urllib.request.urlopen(url, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def test_filebridge_preflight_endpoint_symlinks_flag_and_exam_dlp(tmp_path, monkeypatch):
    fb = _load_module("test_filebridge_server_ag", FILEBRIDGE_PY_PATH)

    ws_root = tmp_path / "workspace"
    outside_dir = tmp_path / "outside"
    (ws_root / "work" / "nested").mkdir(parents=True)
    (ws_root / "work" / "subdir").mkdir(parents=True)
    outside_dir.mkdir()

    c_bytes = b'#include <stdio.h>\nint safe_copy(char *d, size_t n, const char *s){return 0;}\n'
    py_bytes = b'print("poc")\n'
    (ws_root / "work" / "safe_copy.c").write_bytes(c_bytes)
    (ws_root / "work" / "nested" / "poc.py").write_bytes(py_bytes)

    outside_flag = outside_dir / "flag"
    outside_flag.write_text("pwn.college{must_never_leak_via_symlink}", encoding="utf-8")
    outside_secret = outside_dir / "outside_secret.txt"
    outside_secret.write_text("OUTSIDE_HOST_SECRET_CONTENT", encoding="utf-8")
    (ws_root / "work" / "link_to_flag.c").symlink_to(outside_flag)
    (ws_root / "work" / "dir_escape").symlink_to(outside_dir)

    policy_file = tmp_path / "workspace_policy.json"
    policy_file.write_text(json.dumps({"examMode": False, "filebridgePolicy": "allowed"}), encoding="utf-8")
    monkeypatch.delenv("AISECEDU_EXAM_MODE", raising=False)
    monkeypatch.delenv("AISECEDU_FILEBRIDGE_BLOCKED", raising=False)

    policy = fb.PolicyGuard(policy_file)
    fs = fb.SafeWorkspaceFS(ws_root, io_uid=1000, io_gid=1000)
    broker = fb.TelemetryBroker(ws_root, "linux", policy)

    server = fb.ThreadingHTTPServer(("127.0.0.1", 0), fb.make_filebridge_handler(fs, policy, broker))
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{port}"
        query = urllib.parse.urlencode({
            "paths": ",".join([
                "work/safe_copy.c",
                "work/nested/poc.py",
                "work/missing.c",
                "work/link_to_flag.c",
                "work/dir_escape/outside_secret.txt",
                "work/subdir",
            ])
        })
        code, body = _http_json(f"{base}/preflight?{query}")
        assert code == 200
        assert body["ok"] is True
        by_path = {item["path"]: item for item in body["files"]}

        assert by_path["work/safe_copy.c"]["exists"] is True
        assert by_path["work/safe_copy.c"]["status"] == "ready"
        assert by_path["work/safe_copy.c"]["sizeBytes"] == len(c_bytes)
        assert isinstance(by_path["work/safe_copy.c"]["mtime"], float)
        assert by_path["work/safe_copy.c"]["sha256"] == hashlib.sha256(c_bytes).hexdigest()
        assert by_path["work/safe_copy.c"]["sha256Short"] == hashlib.sha256(c_bytes).hexdigest()[:16]

        assert by_path["work/nested/poc.py"]["exists"] is True
        assert by_path["work/nested/poc.py"]["sha256"] == hashlib.sha256(py_bytes).hexdigest()

        assert by_path["work/missing.c"]["exists"] is False
        assert by_path["work/missing.c"]["status"] == "missing"
        assert by_path["work/missing.c"]["sha256"] is None

        assert by_path["work/link_to_flag.c"]["exists"] is False
        assert by_path["work/link_to_flag.c"]["status"] == "forbidden"
        assert by_path["work/link_to_flag.c"]["isSymlink"] is True
        assert by_path["work/link_to_flag.c"]["sha256"] is None
        assert by_path["work/link_to_flag.c"]["sizeBytes"] is None
        assert "must_never_leak_via_symlink" not in json.dumps(body)
        assert "OUTSIDE_HOST_SECRET_CONTENT" not in json.dumps(body)

        assert by_path["work/dir_escape/outside_secret.txt"]["exists"] is False
        assert by_path["work/dir_escape/outside_secret.txt"]["status"] == "forbidden"
        assert by_path["work/dir_escape/outside_secret.txt"]["isSymlink"] is True
        assert by_path["work/dir_escape/outside_secret.txt"]["sha256"] is None

        assert by_path["work/subdir"]["exists"] is True
        assert by_path["work/subdir"]["status"] == "not_regular_file"
        assert by_path["work/subdir"]["sha256"] is None

        assert body["summary"] == {
            "total": 6,
            "existing": 2,
            "missing": 1,
            "forbidden": 2,
            "tooLarge": 0,
        }

        for forbidden_target in ("/flag", "flag", "work/dir_escape/flag", "../outside/flag", "work/../outside/flag", "work/.ssh/id_rsa", ".ssh/id_rsa"):
            f_code, f_body = _http_json(f"{base}/preflight?{urllib.parse.urlencode({'paths': forbidden_target})}")
            assert f_code == 403, f"expected 403 for {forbidden_target}, got {f_code}: {f_body}"

        bad_code, _ = _http_json(f"{base}/preflight")
        assert bad_code == 400

        rep_code, rep_body = _http_json(f"{base}/preflight?paths=work/safe_copy.c&paths=work/nested/poc.py")
        assert rep_code == 200
        assert [f["path"] for f in rep_body["files"]] == ["work/safe_copy.c", "work/nested/poc.py"]

        many_q = urllib.parse.urlencode({"paths": ",".join(f"work/f{i}.c" for i in range(fb.MAX_PREFLIGHT_PATHS + 1))})
        many_code, _ = _http_json(f"{base}/preflight?{many_q}")
        assert many_code == 400

        oversized = fs.preflight_path("work/safe_copy.c", max_hash_bytes=8)
        assert oversized["exists"] is True
        assert oversized["status"] == "too_large"
        assert oversized["sha256"] is None

        policy_file.write_text(json.dumps({"examMode": True, "filebridgePolicy": "locked"}), encoding="utf-8")
        os.utime(policy_file, (policy_file.stat().st_atime + 2, policy_file.stat().st_mtime + 2))
        ex_code, ex_body = _http_json(f"{base}/preflight?paths=work/safe_copy.c")
        assert ex_code == 403
        assert ex_body["error"] == "FILE_BRIDGE_BLOCKED_BY_EXAM_POLICY"

        tree_code, tree_body = _http_json(f"{base}/files/tree?path=work")
        assert tree_code == 403
        assert tree_body["error"] == "FILE_BRIDGE_BLOCKED_BY_EXAM_POLICY"

        hz_code, hz_body = _http_json(f"{base}/healthz")
        assert hz_code == 200
        assert hz_body["blocked"] is True
    finally:
        server.shutdown()
        server.server_close()


def test_filebridge_preflight_drops_root_privileges_under_privilege_lock(tmp_path, monkeypatch):
    fb = _load_module("test_filebridge_priv_ag", FILEBRIDGE_PY_PATH)
    (tmp_path / "work").mkdir()
    (tmp_path / "work" / "hw.c").write_text("int main(){return 0;}\n", encoding="utf-8")

    priv_ops: list[tuple[str, int]] = []
    monkeypatch.setattr(fb.os, "geteuid", lambda: 0)
    monkeypatch.setattr(fb.os, "getegid", lambda: 0)
    monkeypatch.setattr(fb.os, "setegid", lambda gid: priv_ops.append(("setegid", gid)))
    monkeypatch.setattr(fb.os, "seteuid", lambda uid: priv_ops.append(("seteuid", uid)))

    fs = fb.SafeWorkspaceFS(tmp_path, io_uid=1000, io_gid=1000)
    res = fs.preflight_paths(["work/hw.c"])
    assert res["files"][0]["status"] == "ready"
    assert priv_ops == [
        ("setegid", 1000),
        ("seteuid", 1000),
        ("seteuid", 0),
        ("setegid", 0),
    ]
