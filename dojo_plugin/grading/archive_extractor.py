from __future__ import annotations

import datetime
import hashlib
import io
import os
import pathlib
import re
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET
import zipfile
import zlib
from typing import Any


MAX_RECURSION_DEPTH = 4
MAX_STUDENT_BYTES = 120 * 1024 * 1024
MAX_STUDENT_FILES = 300
MAX_COMPRESSION_RATIO = 100
FUZZ_CORPUS_FOLD_THRESHOLD = 50

L1_UNIT_RE = re.compile(r"^(?P<sid>20\d{8})[-_+ ]+(?P<name>[^./\\]+?)(?:\.(?P<ext>zip|rar|7z|docx|docm|doc|pdf))?$", re.I)
SID_RE = re.compile(r"(?<!\d)(20\d{8})(?!\d)")
FLAG_RE = re.compile(r"pwn\.college\{[^}\r\n]{4,256}\}", re.I)

JUNK_DIR_PARTS = frozenset({"__macosx", "node_modules", ".git", ".vs", ".idea", "ipch"})
JUNK_EXTS = frozenset({".pch", ".pdb", ".ilk", ".idb", ".ncb", ".opt", ".obj", ".sdf", ".suo", ".ipch", ".tlog", ".res", ".bsc", ".sbr"})
CODE_EXTS = frozenset({".c", ".cpp", ".cc", ".h", ".hpp", ".py", ".php", ".asm", ".s", ".sh", ".ps1"})
IMAGE_EXTS = frozenset({".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp"})
ALTERNATIVE_PROJECT_KEYWORDS = ("智慧课程建设", "知点工坊", "替代项目", "智慧课程")
THINKING_MARKERS = ("思考题", "thinking", "method2", "repairs", "poc_exploit", "stackoverrun", "overflow_exe", "pwn.college", "玄甲")
PLATFORM_CLAIM_PATTERNS = (re.compile(r"(?:获取|拿到|通过).{0,12}(?:flag|核验|校验|平台)", re.I), re.compile(r"\[REDACTED_FLAG\]", re.I))
ASSIGNMENT_SIGNATURES = {
    "lab1": ("实验一", "第一次实验", "ollydbg", "crackme", "1234567"),
    "lab2": ("实验二", "第二次实验", "stackvar", "stackover_ret", "弧注入", "messageboxa", "authenticated"),
    "lab3": ("实验三", "第三次实验", "shellcode", "stackoverrun", "jmp esp", "winexec", "notepad"),
    "hw1": ("第一次平时", "strcpy_s", "safe-copy", "unbounded", "termination", "truncation"),
    "hw2": ("第二次平时", "专题", "研究报告", "差一", "off-by-one", "auth_manager", "poc_exploit"),
}


def decode_zip_filename(info: zipfile.ZipInfo) -> str:
    """4-step lossless decoder handling UTF-8(flag), Info-ZIP 0x7075, UTF-8(no-flag), and GB18030/CP437."""
    name = info.filename
    if info.flag_bits & 0x800:
        return name
    try:
        raw = name.encode("cp437")
    except UnicodeEncodeError:
        return name
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("gb18030", errors="replace")


def sniff_archive_kind(raw: bytes) -> str | None:
    if len(raw) < 4:
        return None
    if raw.startswith(b"Rar!\x1a\x07\x01\x00"):
        return "rar5"
    if raw.startswith(b"Rar!\x1a\x07\x00"):
        return "rar4"
    if raw.startswith((b"PK\x03\x04", b"PK\x05\x06")):
        return "zip"
    if raw.startswith(b"7z\xbc\xaf\x27\x1c"):
        return "7z"
    return None


def is_junk_or_bloat_path(rel_path: str) -> bool:
    parts = [p for p in str(rel_path or "").replace("\\", "/").split("/") if p]
    if not parts:
        return True
    base = parts[-1]
    if base.startswith(("._", "~$", ".DS_Store")) or base == "Thumbs.db":
        return True
    if any(p.lower() in JUNK_DIR_PARTS for p in parts[:-1]):
        return True
    return pathlib.Path(base).suffix.lower() in JUNK_EXTS


def redact_and_fingerprint_flags(text_val: str) -> tuple[str, list[str]]:
    fingerprints: list[str] = []

    def _repl(match: re.Match) -> str:
        fp = hashlib.sha256(match.group(0).encode("utf-8")).hexdigest()[:16]
        if fp not in fingerprints:
            fingerprints.append(fp)
        return "[REDACTED_FLAG]"

    return FLAG_RE.sub(_repl, text_val or ""), fingerprints


def _extract_docx_xml_fallback(raw: bytes) -> tuple[str, int]:
    """Direct word/document.xml extraction immune to WPS Target='NULL' KeyError and .docm MIME mismatches."""
    ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    lines: list[str] = []
    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        names = zf.namelist()
        media_count = sum(1 for n in names if n.startswith("word/media/") and not n.endswith("/"))
        targets = [n for n in names if n == "word/document.xml" or re.fullmatch(r"word/(?:header|footer|footnotes)\d*\.xml", n)]
        for target in sorted(targets):
            try:
                root = ET.fromstring(zf.read(target))
            except ET.ParseError:
                continue
            for para in root.iter(ns + "p"):
                text = "".join(el.text or "" if el.tag == ns + "t" else ("\t" if el.tag == ns + "tab" else "") for el in para.iter()).strip()
                if text:
                    lines.append(text)
    return "\n".join(lines), media_count


def _extract_docx_with_fallback(raw: bytes) -> tuple[str, int, str]:
    try:
        import docx
        doc = docx.Document(io.BytesIO(raw))
        parts = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
        for tbl in doc.tables:
            for row in tbl.rows:
                row_txt = " | ".join(cell.text.strip() for cell in row.cells if cell.text.strip())
                if row_txt:
                    parts.append(row_txt)
        with zipfile.ZipFile(io.BytesIO(raw)) as zf:
            media_count = sum(1 for n in zf.namelist() if n.startswith("word/media/") and not n.endswith("/"))
        return "\n".join(parts), media_count, "python-docx"
    except Exception:
        text, media_count = _extract_docx_xml_fallback(raw)
        return text, media_count, "xml-direct-fallback"


def _extract_legacy_doc(raw: bytes) -> tuple[str, int, str]:
    with tempfile.TemporaryDirectory(prefix="aisecedu-doc-") as tmp:
        src = pathlib.Path(tmp) / "input.doc"
        src.write_bytes(raw)
        if shutil.which("textutil"):
            proc = subprocess.run(["textutil", "-convert", "txt", "-stdout", str(src)], capture_output=True, timeout=20, check=False)
            if proc.returncode == 0 and proc.stdout.strip():
                return proc.stdout.decode("utf-8", errors="replace"), 0, "textutil"
        if shutil.which("soffice"):
            proc = subprocess.run(["soffice", "--headless", "--convert-to", "txt:Text", "--outdir", tmp, str(src)], capture_output=True, timeout=45, check=False)
            out_txt = pathlib.Path(tmp) / "input.txt"
            if proc.returncode == 0 and out_txt.is_file():
                return out_txt.read_text(encoding="utf-8", errors="replace"), 0, "soffice"
    cleaned = "".join(ch for ch in raw.decode("utf-16le", errors="ignore") if ch.isprintable() or ch in "\n\t ")
    return cleaned[:40000], 0, "binary-fallback"


def _pdf_stdlib_flate_extract(raw: bytes) -> str:
    """Pure-stdlib PDF FlateDecode stream & BT..ET Tj/TJ text fallback."""
    parts: list[str] = []
    for m in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", raw, re.S):
        try:
            data = zlib.decompress(m.group(1))
        except Exception:
            data = m.group(1)
        for bt in re.finditer(rb"BT(.*?)ET", data, re.S):
            toks = re.findall(rb"\(([^()\\]*(?:\\.[^()\\]*)*)\)\s*Tj", bt.group(1))
            for arr in re.findall(rb"\[(.*?)\]\s*TJ", bt.group(1), re.S):
                toks.extend(re.findall(rb"\(([^()\\]*(?:\\.[^()\\]*)*)\)", arr))
            parts.extend(t.decode("utf-16be", errors="ignore") if t.startswith(b"\xfe\xff") else t.decode("latin1", errors="ignore") for t in toks if t.strip())
    return "\n".join(parts)[:30000]


def _extract_pdf(raw: bytes) -> tuple[str, int, int, str]:
    raw_imgs = len(re.findall(rb"/Subtype\s*/Image\b", raw))
    try:
        import pypdf
        reader = pypdf.PdfReader(io.BytesIO(raw))
        chunks, img_count = [], 0
        for idx, page in enumerate(reader.pages, 1):
            chunks.append(f"第 {idx} 页\n{(page.extract_text() or '').strip()}")
            img_count += len(getattr(page, "images", ()) or ())
        return "\n\n".join(chunks), max(img_count, raw_imgs), len(reader.pages), "pypdf"
    except Exception:
        pass
    if shutil.which("pdftotext"):
        with tempfile.TemporaryDirectory(prefix="aisecedu-pdf-") as tmp:
            src = pathlib.Path(tmp) / "in.pdf"
            src.write_bytes(raw)
            proc = subprocess.run(["pdftotext", "-layout", str(src), "-"], capture_output=True, timeout=30, check=False)
            if proc.returncode == 0:
                txt = proc.stdout.decode("utf-8", errors="replace")
                return txt, raw_imgs, max(1, txt.count("\f")), "pdftotext"
    return _pdf_stdlib_flate_extract(raw), raw_imgs, max(1, raw.count(b"/Type /Page")), "pdf-stdlib-flate"


def extract_document_content(filename: str, raw: bytes) -> dict[str, Any]:
    """Magic-byte driven document extractor (never trusts extension alone)."""
    ext = pathlib.Path(filename).suffix.lower()
    if raw.startswith(b"PK\x03\x04"):
        with zipfile.ZipFile(io.BytesIO(raw)) as zf:
            if "word/document.xml" in zf.namelist():
                text, images, engine = _extract_docx_with_fallback(raw)
                return {"text": text, "embeddedImages": images, "pages": max(1, len(text) // 1500), "engine": engine, "lowTextScan": len(text.strip()) < 40 and images > 0}
    if raw.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
        text, images, engine = _extract_legacy_doc(raw)
        return {"text": text, "embeddedImages": images, "pages": max(1, len(text) // 1500), "engine": engine, "lowTextScan": False}
    if raw.startswith(b"%PDF-"):
        text, images, pages, engine = _extract_pdf(raw)
        return {"text": text, "embeddedImages": images, "pages": pages, "engine": engine, "lowTextScan": len(re.sub(r"\s+", "", text)) < max(40, pages * 25)}
    if ext in CODE_EXTS or ext in {".md", ".txt", ".csv", ".json", ".log", ".hex"}:
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            text = raw.decode("gb18030", errors="replace")
        return {"text": text, "embeddedImages": 0, "pages": 1, "engine": "text", "lowTextScan": False}
    return {"text": "", "embeddedImages": 0, "pages": 0, "engine": "binary", "lowTextScan": False}


def extract_rar_bytes(raw: bytes, dest_dir: pathlib.Path, *, tool_runner=None) -> tuple[list[tuple[str, bytes, int | None]], str]:
    """Extract RAR4/RAR5 strictly via unrar/unar or SHA-256 verified pre-unpacked mirror (never 7zz on RAR5)."""
    rar_bin = shutil.which("unrar") or shutil.which("unar")
    if tool_runner is None and not rar_bin:
        mirror_root = pathlib.Path(os.environ.get("AISECEDU_PREUNPACKED_RAR_DIR", "/var/uploads/preunpacked-rar"))
        mirror_dir = mirror_root / hashlib.sha256(raw).hexdigest()
        if mirror_dir.is_dir():
            extracted = [(p.relative_to(mirror_dir).as_posix(), p.read_bytes(), int(p.stat().st_mtime)) for p in sorted(mirror_dir.rglob("*")) if p.is_file() and not p.is_symlink()]
            if extracted:
                return extracted, "extracted_via_sha256_mirror"
        return [], "RAR_TOOL_UNAVAILABLE"
    src = dest_dir / "nested.rar"
    out_dir = dest_dir / "rar_out"
    out_dir.mkdir(parents=True, exist_ok=True)
    src.write_bytes(raw)
    if tool_runner is not None:
        return tool_runner(src, out_dir)
    cmd = (
        [rar_bin, "x", "-o+", "-inul", str(src), str(out_dir) + "/"]
        if pathlib.Path(rar_bin).name == "unrar"
        else [rar_bin, "-force-overwrite", "-quiet", "-output-directory", str(out_dir), str(src)]
    )
    proc = subprocess.run(cmd, capture_output=True, timeout=45, check=False)
    extracted: list[tuple[str, bytes, int | None]] = []
    for path in sorted(out_dir.rglob("*")):
        if path.is_file() and not path.is_symlink():
            data = path.read_bytes()
            if len(data) == 0 and proc.returncode != 0:
                return [], "RAR_ZERO_BYTE_ERROR"
            extracted.append((path.relative_to(out_dir).as_posix(), data, int(path.stat().st_mtime)))
    return (extracted, f"extracted_via_{pathlib.Path(rar_bin).name}") if extracted else ([], "RAR_EMPTY_OR_FAILED")


def _recursively_unpack_entries(entries: list[tuple[str, bytes, int | None]], *, max_depth: int = MAX_RECURSION_DEPTH, rar_runner=None) -> tuple[list[tuple[str, bytes, int | None]], dict[str, Any]]:
    flat: list[tuple[str, bytes, int | None]] = []
    stats = {"nestedDepth": 0, "junkFiltered": 0, "rarRouted": 0, "rarErrors": [], "zipBombBlocked": False, "fuzzCorpusFolded": 0}
    total_bytes = 0

    def _walk(items: list[tuple[str, bytes, int | None]], depth: int) -> None:
        nonlocal total_bytes
        stats["nestedDepth"] = max(stats["nestedDepth"], depth)
        for rel, data, mtime in items:
            if is_junk_or_bloat_path(rel):
                stats["junkFiltered"] += 1
                continue
            if len(flat) >= MAX_STUDENT_FILES or total_bytes + len(data) > MAX_STUDENT_BYTES:
                stats["zipBombBlocked"] = True
                continue
            kind = sniff_archive_kind(data)
            is_office_zip = kind == "zip" and pathlib.Path(rel).suffix.lower() in {".docx", ".docm", ".pptx", ".xlsx"}
            if kind == "zip" and not is_office_zip and depth < max_depth:
                try:
                    sub_entries: list[tuple[str, bytes, int | None]] = []
                    with zipfile.ZipFile(io.BytesIO(data)) as zf:
                        znames = set(zf.namelist())
                        if znames & {"word/document.xml", "ppt/presentation.xml", "xl/workbook.xml"}:
                            total_bytes += len(data)
                            flat.append((rel, data, mtime))
                            continue
                        for info in zf.infolist():
                            if info.is_dir():
                                continue
                            if info.compress_size > 0 and (info.file_size / info.compress_size) > MAX_COMPRESSION_RATIO and info.file_size > 2 * 1024 * 1024:
                                stats["zipBombBlocked"] = True
                                continue
                            sub_mtime = int(datetime.datetime(*info.date_time).timestamp()) if info.date_time[0] >= 1980 else mtime
                            sub_entries.append((f"{rel}/{decode_zip_filename(info)}", zf.read(info), sub_mtime))
                    _walk(sub_entries, depth + 1)
                    continue
                except zipfile.BadZipFile:
                    pass
            if kind in {"rar4", "rar5"} and depth < max_depth:
                stats["rarRouted"] += 1
                with tempfile.TemporaryDirectory(prefix="aisecedu-rar-") as tmp:
                    rar_items, note = extract_rar_bytes(data, pathlib.Path(tmp), tool_runner=rar_runner)
                    if rar_items:
                        _walk([(f"{rel}/{r_name}", r_data, r_mt) for r_name, r_data, r_mt in rar_items], depth + 1)
                    else:
                        stats["rarErrors"].append(f"{rel}:{note}")
                continue
            total_bytes += len(data)
            flat.append((rel, data, mtime))

    _walk(entries, 0)
    by_dir: dict[str, list[tuple[str, bytes, int | None]]] = {}
    for item in flat:
        by_dir.setdefault(str(pathlib.PurePosixPath(item[0]).parent), []).append(item)

    compacted: list[tuple[str, bytes, int | None]] = []
    for parent, items in by_dir.items():
        corpus_like = [it for it in items if pathlib.Path(it[0]).suffix.lower() in {"", ".bin", ".raw", ".dat", ".fuzz"}]
        if len(corpus_like) >= FUZZ_CORPUS_FOLD_THRESHOLD:
            stats["fuzzCorpusFolded"] += len(corpus_like)
            compacted.extend(it for it in items if it not in corpus_like)
            summary = f"[FOLDED_FUZZ_CORPUS dir={parent} count={len(corpus_like)} bytes={sum(len(x[1]) for x in corpus_like)}]".encode("utf-8")
            compacted.append((f"{parent}/_corpus_summary.txt", summary, corpus_like[0][2]))
        else:
            compacted.extend(items)
    return compacted, stats


def classify_preflight_anomaly(assignment_key: str, combined_text: str, filenames: list[str], mtimes: list[int], *, has_low_text_scan: bool = False) -> str:
    joined = (combined_text + "\n" + " ".join(filenames)).lower()
    if any(kw in joined for kw in ALTERNATIVE_PROJECT_KEYWORDS):
        return "EXEMPT_ALTERNATIVE_PROJECT"
    if not filenames:
        return "ABSENT"
    if mtimes and max(mtimes) < int(datetime.datetime(2016, 1, 1).timestamp()) and len(combined_text.strip()) < 1500:
        return "RAW_TEMPLATE_ONLY"
    if assignment_key in ASSIGNMENT_SIGNATURES:
        own_hits = sum(1 for kw in ASSIGNMENT_SIGNATURES[assignment_key] if kw in joined)
        other_best = max((sum(1 for kw in kws if kw in joined) for k, kws in ASSIGNMENT_SIGNATURES.items() if k != assignment_key), default=0)
        if own_hits == 0 and other_best >= 2:
            return "ASSIGNMENT_MISMATCH"
    if has_low_text_scan and len(re.sub(r"\s+", "", combined_text)) < 120:
        return "LOW_TEXT_SCAN_PDF"
    return "OK"


def extract_student_unit(student_id: str, student_name: str, raw_entries: list[tuple[str, bytes, int | None]], *, assignment_key: str = "lab1", rar_runner=None) -> dict[str, Any]:
    files, unpack_stats = _recursively_unpack_entries(raw_entries, rar_runner=rar_runner)
    texts, sources, flag_fingerprints, mtimes, parse_engines, filenames = [], {}, [], [], [], []
    embedded_images = scattered_images = 0
    has_low_text_scan = False

    for rel, data, mtime in files:
        filenames.append(rel)
        if mtime:
            mtimes.append(mtime)
        ext = pathlib.Path(rel).suffix.lower()
        if ext in IMAGE_EXTS:
            scattered_images += 1
            continue
        parsed = extract_document_content(rel, data)
        if parsed["engine"] != "binary":
            parse_engines.append(parsed["engine"])
        embedded_images += int(parsed.get("embeddedImages") or 0)
        has_low_text_scan = has_low_text_scan or bool(parsed.get("lowTextScan"))
        redacted, fps = redact_and_fingerprint_flags(parsed.get("text") or "")
        for fp in fps:
            if fp not in flag_fingerprints:
                flag_fingerprints.append(fp)
        if redacted.strip():
            texts.append(f"=== {rel} ===\n{redacted}")
            if ext in CODE_EXTS:
                sources[rel] = redacted

    combined_text = "\n\n".join(texts)
    lower_all = (combined_text + " " + " ".join(filenames)).lower()
    return {
        "studentId": student_id,
        "studentName": student_name,
        "assignmentKey": assignment_key,
        "preflightFlag": classify_preflight_anomaly(assignment_key, combined_text, filenames, mtimes, has_low_text_scan=has_low_text_scan),
        "fileCount": len(files),
        "filenames": filenames,
        "wordCount": len(re.sub(r"\s+", "", combined_text)),
        "embeddedImagesCount": embedded_images,
        "scatteredImagesCount": scattered_images,
        "totalImagesCount": embedded_images + scattered_images,
        "hasCode": bool(sources),
        "codeFiles": list(sources.keys()),
        "sources": sources,
        "redactedText": combined_text[:80000],
        "flagFingerprints": flag_fingerprints,
        "thinkingSubmitted": any(m in lower_all for m in THINKING_MARKERS),
        "claimedPlatformPass": bool(flag_fingerprints) or any(p.search(combined_text) for p in PLATFORM_CLAIM_PATTERNS),
        "latestContentMtime": max(mtimes) if mtimes else None,
        "parseEngines": sorted(set(parse_engines)),
        "unpackStats": unpack_stats,
    }


def extract_course_zip_archive(archive_source: bytes | str | pathlib.Path, *, assignment_key: str = "lab1", rar_runner=None) -> dict[str, Any]:
    raw_bytes = pathlib.Path(archive_source).read_bytes() if isinstance(archive_source, (str, pathlib.Path)) else archive_source
    grouped: dict[str, dict[str, Any]] = {}
    with zipfile.ZipFile(io.BytesIO(raw_bytes)) as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            decoded = decode_zip_filename(info)
            if is_junk_or_bloat_path(decoded):
                continue
            parts = [p for p in decoded.replace("\\", "/").split("/") if p]
            top = parts[0]
            m = L1_UNIT_RE.match(top)
            if m:
                sid, sname = m.group("sid"), m.group("name").strip()
            else:
                sid_m = SID_RE.search(decoded)
                sid, sname = (sid_m.group(1) if sid_m else f"unknown_{hashlib.md5(top.encode()).hexdigest()[:8]}"), top
            bucket = grouped.setdefault(sid, {"name": sname, "entries": []})
            dt = info.date_time
            mtime = int(datetime.datetime(*dt).timestamp()) if (dt[0] >= 1980 and 1 <= dt[1] <= 12 and 1 <= dt[2] <= 31) else None
            bucket["entries"].append(("/".join(parts[1:]) if len(parts) > 1 else top, zf.read(info), mtime))

    units = [extract_student_unit(sid, info["name"], info["entries"], assignment_key=assignment_key, rar_runner=rar_runner) for sid, info in sorted(grouped.items())]
    return {
        "assignmentKey": assignment_key,
        "archiveSha256": hashlib.sha256(raw_bytes).hexdigest(),
        "archiveSizeBytes": len(raw_bytes),
        "unitCount": len(units),
        "units": units,
    }
