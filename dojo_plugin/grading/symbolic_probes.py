from __future__ import annotations

import hashlib
import hmac
import re
import struct
from typing import Any


FORBIDDEN_ELF_SECTIONS = frozenset({".init_array", ".ctors", ".fini_array", ".dtors", ".preinit_array"})
FORBIDDEN_ELF_SYMBOLS = frozenset({
    "open", "open64", "openat", "openat64", "creat",
    "execve", "execveat", "execl", "execlp", "execv", "execvp",
    "socket", "connect", "bind", "listen", "accept",
    "fork", "vfork", "clone", "dlopen", "dlsym",
    "syscall", "system", "popen", "ptrace",
})
BANNED_C_APIS = ("strcpy", "strcat", "sprintf", "vsprintf", "gets")
DANGEROUS_C_API_RE = re.compile(r"\b(strcpy|strcat|sprintf|vsprintf|gets)\s*\(")
NON_LITERAL_FMT_RE = re.compile(r"\b(?:printf|fprintf|snprintf|sprintf)\s*\(\s*(?:[^,\"'\)]+,\s*){0,2}([A-Za-z_][A-Za-z0-9_]*)\s*\)")


def check_elf_static_gate(elf_bytes: bytes) -> dict[str, Any]:
    """Static ELF32/ELF64 gate blocking constructor sections and dangerous undefined symbols."""
    if not isinstance(elf_bytes, (bytes, bytearray)) or len(elf_bytes) < 52 or elf_bytes[:4] != b"\x7fELF":
        return {"passed": False, "reason": "INVALID_ELF_MAGIC", "forbiddenSections": [], "forbiddenSymbols": []}

    ei_class = elf_bytes[4]
    ei_data = elf_bytes[5]
    endian = "<" if ei_data == 1 else ">"

    try:
        if ei_class == 2:
            shoff, shentsize, shnum, shstrndx = struct.unpack_from(f"{endian}Q10xHHH", elf_bytes, 40)
            sh_fmt = f"{endian}IIQQQQIIQQ"
        elif ei_class == 1:
            shoff, shentsize, shnum, shstrndx = struct.unpack_from(f"{endian}I10xHHH", elf_bytes, 32)
            sh_fmt = f"{endian}IIIIIIIIII"
        else:
            return {"passed": False, "reason": "UNSUPPORTED_ELF_CLASS", "forbiddenSections": [], "forbiddenSymbols": []}

        if shoff == 0 or shnum == 0 or shstrndx >= shnum:
            return {"passed": True, "reason": "NO_SECTIONS", "forbiddenSections": [], "forbiddenSymbols": []}

        sections: list[tuple[int, int, int, int, int, int]] = []
        for idx in range(shnum):
            off = shoff + idx * shentsize
            if off + struct.calcsize(sh_fmt) > len(elf_bytes):
                break
            fields = struct.unpack_from(sh_fmt, elf_bytes, off)
            sh_name, sh_type, _flags, _addr, sh_offset, sh_size, sh_link, _info, _align, sh_entsize = fields
            sections.append((sh_name, sh_type, sh_offset, sh_size, sh_link, sh_entsize))

        shstr_off, shstr_size = sections[shstrndx][2], sections[shstrndx][3]
        shstrtab = elf_bytes[shstr_off : shstr_off + shstr_size]

        def _cstr(table: bytes, offset: int) -> str:
            if offset < 0 or offset >= len(table):
                return ""
            end = table.find(b"\x00", offset)
            raw = table[offset:] if end == -1 else table[offset:end]
            return raw.decode("utf-8", errors="ignore")

        forbidden_sections: list[str] = []
        forbidden_symbols: list[str] = []

        for sh_name, sh_type, sh_offset, sh_size, sh_link, sh_entsize in sections:
            sec_name = _cstr(shstrtab, sh_name)
            if sec_name in FORBIDDEN_ELF_SECTIONS or any(sec_name.startswith(p + ".") for p in FORBIDDEN_ELF_SECTIONS):
                forbidden_sections.append(sec_name)
            if sh_type in (2, 11) and sh_entsize > 0 and 0 <= sh_link < len(sections):
                str_off, str_size = sections[sh_link][2], sections[sh_link][3]
                strtab = elf_bytes[str_off : str_off + str_size]
                count = sh_size // sh_entsize
                for i in range(count):
                    ent_off = sh_offset + i * sh_entsize
                    if ent_off + sh_entsize > len(elf_bytes):
                        break
                    if ei_class == 2:
                        st_name, _st_info, _st_other, st_shndx = struct.unpack_from(f"{endian}IBBH", elf_bytes, ent_off)
                    else:
                        st_name, _val, _sz, _info, _other, st_shndx = struct.unpack_from(f"{endian}IIIBBH", elf_bytes, ent_off)
                    if st_shndx == 0:
                        sym = _cstr(strtab, st_name).split("@", 1)[0]
                        if sym in FORBIDDEN_ELF_SYMBOLS and sym not in forbidden_symbols:
                            forbidden_symbols.append(sym)
    except struct.error:
        return {"passed": False, "reason": "MALFORMED_ELF", "forbiddenSections": [], "forbiddenSymbols": []}

    passed = not forbidden_sections and not forbidden_symbols
    return {
        "passed": passed,
        "reason": "OK" if passed else "FORBIDDEN_ELF_CONSTRUCT",
        "forbiddenSections": sorted(set(forbidden_sections)),
        "forbiddenSymbols": sorted(set(forbidden_symbols)),
    }


def _classify_x86_patch(orig_bytes: bytes, patched_bytes: bytes) -> str:
    if not patched_bytes:
        return "UNKNOWN_PATCH"
    if all(b == 0x90 for b in patched_bytes):
        return "COND_BRANCH_NOP_FALLTHROUGH"
    if len(orig_bytes) >= 1 and len(patched_bytes) >= 1:
        o0, p0 = orig_bytes[0], patched_bytes[0]
        if (0x70 <= o0 <= 0x7F and 0x70 <= p0 <= 0x7F and (o0 ^ p0) == 1) or (
            len(orig_bytes) >= 2 and o0 == 0x0F and patched_bytes[0] == 0x0F and (orig_bytes[1] ^ patched_bytes[1]) == 1
        ):
            return "COND_BRANCH_INVERT"
        if p0 in (0xEB, 0xE9):
            return "UNCOND_JUMP_BYPASS"
        if p0 in (0xB8, 0x31, 0x33) or patched_bytes[:2] in (b"\x31\xc0", b"\x33\xc0"):
            return "RETVAL_OR_FLAG_MUTATION"
        if o0 == 0xE8 and all(b == 0x90 for b in patched_bytes):
            return "CALL_SITE_SKIP_OR_STUB"
    return "IAT_OR_DATA_TABLE_PATCH"


def _extract_effective_patches(baseline: bytes, candidate: bytes) -> list[dict[str, Any]]:
    """Extract functionally relevant byte patches while ignoring PE timestamp/checksum & padding."""
    limit = min(len(baseline), len(candidate))
    ignored_offsets: set[int] = set()
    if baseline[:2] == b"MZ" and len(baseline) > 0x40:
        pe_off = struct.unpack_from("<I", baseline, 0x3C)[0]
        if pe_off + 0x60 < limit:
            ignored_offsets.update(range(pe_off + 8, pe_off + 12))
            ignored_offsets.update(range(pe_off + 0x58, pe_off + 0x5C))

    patches: list[dict[str, Any]] = []
    i = 0
    while i < limit:
        if baseline[i] != candidate[i] and i not in ignored_offsets:
            start = i
            while i < limit and baseline[i] != candidate[i] and i not in ignored_offsets:
                i += 1
            orig = baseline[start:i]
            new = candidate[start:i]
            if all(b in (0x00, 0x90, 0xCC) for b in orig) and all(b in (0x00, 0x90, 0xCC) for b in new):
                continue
            patches.append({
                "offset": hex(start),
                "origHex": orig.hex(),
                "newHex": new.hex(),
                "length": len(new),
                "strategyClass": _classify_x86_patch(orig, new),
            })
        else:
            i += 1
    return patches


def probe_binary_re(
    baseline_bytes: bytes,
    method1_bytes: bytes,
    method2_bytes: bytes | None = None,
    *,
    dynamic_m1_passed: bool = True,
    dynamic_m2_passed: bool = True,
) -> dict[str, Any]:
    """Binary RE probe (Lab 1): code retention, 6-class strategy classification, pseudo-dual-method detection."""
    m1_patches = _extract_effective_patches(baseline_bytes, method1_bytes)
    changed_m1 = sum(p["length"] for p in m1_patches)
    retention_m1 = round(max(0.0, 1.0 - changed_m1 / max(1, len(baseline_bytes))), 4)
    m1_classes = sorted({p["strategyClass"] for p in m1_patches})
    m1_valid = bool(dynamic_m1_passed and m1_patches and retention_m1 >= 0.95)

    result: dict[str, Any] = {
        "probe_id": "binary_cfg_diff",
        "m1_passed": m1_valid,
        "m1_retention": retention_m1,
        "m1_classes": m1_classes,
        "m1_patches": m1_patches,
        "distinct_methods": False,
        "pseudo_dual_detected": False,
        "novel_solution_detected": False,
    }
    if method2_bytes is not None:
        m2_patches = _extract_effective_patches(baseline_bytes, method2_bytes)
        changed_m2 = sum(p["length"] for p in m2_patches)
        retention_m2 = round(max(0.0, 1.0 - changed_m2 / max(1, len(baseline_bytes))), 4)
        m2_classes = sorted({p["strategyClass"] for p in m2_patches})
        m2_valid = bool(dynamic_m2_passed and m2_patches and retention_m2 >= 0.95)
        m1_offsets = {p["offset"] for p in m1_patches}
        m2_offsets = {p["offset"] for p in m2_patches}
        distinct = bool(
            m1_valid and m2_valid
            and (set(m1_classes) != set(m2_classes) or m1_offsets.isdisjoint(m2_offsets))
        )
        result.update({
            "m2_passed": m2_valid,
            "m2_retention": retention_m2,
            "m2_classes": m2_classes,
            "m2_patches": m2_patches,
            "distinct_methods": distinct,
            "pseudo_dual_detected": bool(m1_valid and m2_valid and not distinct),
            "novel_solution_detected": bool(
                m1_valid and any(c in {"RETVAL_OR_FLAG_MUTATION", "IAT_OR_DATA_TABLE_PATCH"} for c in m1_classes + m2_classes)
            ),
        })
    return result


def probe_exploit_fmtstr(
    payload_bytes: bytes,
    *,
    expected_target_addr: int | None = None,
    expected_offset: int | None = None,
    check6_receipt: dict[str, Any] | None = None,
    target_sha256: str | None = None,
    actual_target_sha256: str | None = None,
) -> dict[str, Any]:
    """Exploit & format-string probe (Lab 2/3/5/6) with target SHA-256 lock and error vectorization."""
    tampered = bool(target_sha256 and actual_target_sha256 and target_sha256.lower() != actual_target_sha256.lower())
    errors: list[str] = []
    if tampered:
        errors.append("TARGET_BINARY_TAMPERED")
    if any(b in (0x00, 0x0A, 0x0D) for b in payload_bytes):
        errors.append("NUL_BYTE_TRUNCATION")

    if expected_target_addr is not None and len(payload_bytes) >= 4:
        le_addr = struct.pack("<I", expected_target_addr)
        be_addr = struct.pack(">I", expected_target_addr)
        if be_addr in payload_bytes and le_addr not in payload_bytes:
            errors.append("ENDIANNESS_REVERSED")
        elif le_addr not in payload_bytes:
            errors.append("WRONG_SYMBOL_OFFSET")

    text_view = payload_bytes.decode("latin1", errors="ignore")
    offsets = [int(m) for m in re.findall(r"%(\d+)\$[hln]+", text_view)]
    if expected_offset is not None and offsets:
        closest = min(abs(o - expected_offset) for o in offsets)
        if 1 <= closest <= 4:
            errors.append(f"STACK_OFFSET_OFF_BY_{closest}")

    receipt = check6_receipt or {}
    stage1_hit = bool(receipt.get("STAGE1_HIT") or receipt.get("FOO_HIT")) and not tampered
    in_stack = bool(receipt.get("IN_STACK_BUF")) and not tampered
    api_hit = bool(receipt.get("API_HIT")) and not tampered

    return {
        "probe_id": "fmtstr_error_vectorizer",
        "target_tampered": tampered,
        "stage1_hit": stage1_hit,
        "in_stack_buf": in_stack,
        "api_hit": api_hit,
        "error_vectors": errors,
        "payload_length": len(payload_bytes),
    }


def probe_secure_coding(
    sources_by_path: dict[str, str],
    *,
    baseline_hashes: dict[str, str] | None = None,
    receipt: dict[str, Any] | None = None,
) -> dict[str, Any]:
    banned_hits: list[dict[str, Any]] = []
    non_literal_fmt_hits: list[dict[str, Any]] = []
    unmodified_files: list[str] = []
    defensive_signals: dict[str, bool] = {"nullGuard": False, "capZeroGuard": False, "nulTermination": False}

    for path, code in (sources_by_path or {}).items():
        sha = hashlib.sha256(code.encode("utf-8")).hexdigest()
        if baseline_hashes and baseline_hashes.get(path) == sha:
            unmodified_files.append(path)
        for lineno, line in enumerate(code.splitlines(), 1):
            stripped = re.sub(r"//.*", "", line)
            for m in DANGEROUS_C_API_RE.finditer(stripped):
                banned_hits.append({"file": path, "line": lineno, "api": m.group(1)})
            if NON_LITERAL_FMT_RE.search(stripped) and '"%' not in stripped:
                non_literal_fmt_hits.append({"file": path, "line": lineno, "snippet": stripped.strip()[:120]})
        if re.search(r"==\s*NULL|!\s*(?:dst|s1|src|s2)\b", code):
            defensive_signals["nullGuard"] = True
        if re.search(r"(?:cap|size|dst_size|dmax|s1max)\s*(?:==\s*0|<=\s*0)", code):
            defensive_signals["capZeroGuard"] = True
        if r"'\0'" in code or "= 0;" in code:
            defensive_signals["nulTermination"] = True

    rec = receipt or {}
    summary = rec.get("summary") or {}
    total_tests = int(summary.get("total") or 0)
    passed_tests = int(summary.get("passed") or 0)
    return {
        "probe_id": "ast_security_linter",
        "passed": not banned_hits and not non_literal_fmt_hits and not unmodified_files,
        "banned_api_hits": banned_hits,
        "non_literal_fmt_hits": non_literal_fmt_hits,
        "unmodified_files": unmodified_files,
        "defensive_signals": defensive_signals,
        "tests_passed": passed_tests,
        "tests_total": total_tests,
        "pass_ratio": round(passed_tests / total_tests, 4) if total_tests > 0 else 0.0,
    }


def probe_web_sqli(
    mysql_log_text: str,
    *,
    submitted_answers: str = "",
    flag_secret: bytes | None = None,
    php_patch_source: str | None = None,
) -> dict[str, Any]:
    log_lower = (mysql_log_text or "").lower()
    low_sqli = bool(re.search(r"'\s*(?:or|union\s+(?:all\s+)?select)", log_lower))
    medium_sqli = bool(re.search(r"\bwhere\s+user_id\s*=\s*\d+\s+(?:or|union\s+(?:all\s+)?select)", log_lower))
    schema_enum = "information_schema" in log_lower

    expected_token = None
    token_matched = False
    if flag_secret:
        digest = hmac.new(flag_secret, b"lab7-guestbook-token", hashlib.sha256).hexdigest()[:12].upper()
        expected_token = f"DEMO-LAB7-{digest}"
        token_matched = expected_token in (submitted_answers or "")

    prepared_stmt = False
    blacklist_only = False
    if php_patch_source:
        prepared_stmt = bool(re.search(r"\b(prepare|bind_param|bindValue|bindParam|PDO::prepare|mysqli_prepare)\b", php_patch_source))
        blacklist_only = not prepared_stmt and bool(re.search(r"\b(str_replace|preg_replace|addslashes)\b", php_patch_source))

    score_sym = (25 if low_sqli else 0) + (25 if medium_sqli else 0) + (20 if schema_enum else 0) + (20 if token_matched else 0)
    return {
        "probe_id": "web_sqli_forensics",
        "low_sqli_verified": low_sqli,
        "medium_sqli_verified": medium_sqli,
        "schema_enum_verified": schema_enum,
        "guestbook_token_verified": token_matched,
        "prepared_stmt_verified": prepared_stmt,
        "blacklist_only_penalty": blacklist_only,
        "sym_score": score_sym,
    }


class LegacyCodingRubricAdapter:
    """Bridges existing hw01/hw02/hw03 formal-receipt.json & Lab 1-7 JSON receipts into unified DEB format."""

    @staticmethod
    def from_coding_receipt(receipt_envelope: dict[str, Any]) -> dict[str, Any]:
        payload = receipt_envelope.get("payload") if isinstance(receipt_envelope.get("payload"), dict) else receipt_envelope
        results = payload.get("results") or []
        passed = sum(1 for r in results if isinstance(r, dict) and r.get("passed") is True)
        total = len(results)
        repairs = {}
        for r in results:
            if not isinstance(r, dict):
                continue
            comp = str(r.get("component") or "")
            if comp.startswith("repair."):
                key = comp.split(".", 1)[1]
                repairs[key] = repairs.get(key, True) and bool(r.get("passed"))
        basic_ratio = (passed / total) if total else 0.0
        return {
            "probe_id": "legacy_coding_adapter",
            "task_id": str(payload.get("task") or ""),
            "test_version": str(payload.get("testVersion") or ""),
            "verified_receipt": bool(receipt_envelope.get("signature") or payload.get("verifiedReceipt")),
            "tests_passed": passed,
            "tests_total": total,
            "basic_score_sym": round(80.0 * basic_ratio, 2),
            "repair_passes": repairs,
            "repair_passed_count": sum(1 for ok in repairs.values() if ok),
        }

    @staticmethod
    def from_windows_guest_progress(guest_progress: dict[str, Any] | None, verified_receipts: dict[str, Any] | None = None) -> dict[str, Any]:
        gp = guest_progress or {}
        receipts = verified_receipts or {}
        work = gp.get("workCopies") if isinstance(gp.get("workCopies"), dict) else {}
        verified = any(
            isinstance(v, dict) and (v.get("passed") is True or v.get("verified") is True or v.get("ok") is True)
            for v in receipts.values()
        )
        return {
            "probe_id": "signed_receipt_verifier",
            "ready": bool(gp.get("ready")),
            "verified": verified or bool(work.get("flagFilePresent")),
            "method1_patched": bool(work.get("method1Patched")),
            "method2_patched": bool(work.get("method2Patched")),
            "receipt_files": sorted(receipts.keys()),
        }
