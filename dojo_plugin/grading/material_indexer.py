from __future__ import annotations

import hashlib
import io
import math
import pathlib
import re
import shutil
import struct
import subprocess
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from typing import Any


SECRET_FILENAME_PATTERNS = (
    re.compile(r"(?:^|[/_.-])(answer|solution|ref|reference|teacher[_-]?only|secret|hidden[_-]?test)", re.I),
    re.compile(r"(?:^|[/_.-])(check\d*|verify|verifier|grader)\.(py|c|cpp|sh|exe)$", re.I),
)
SECRET_BLOCK_TYPES = frozenset({"ref_code_invariant", "ref_edge_case", "ref_binary_patch", "probe_contract"})
CODE_SUFFIXES = frozenset({".c", ".h", ".cpp", ".py", ".php", ".js", ".ts", ".s", ".asm"})
TOKEN_RE = re.compile(r"[A-Za-z0-9_.$%]+|[\u4e00-\u9fff]{1,4}")

MISCONCEPTION_RULES = (
    ("MISCON_STRNCPY_NO_NUL", "strncpy 截断不补 NUL 结尾", ("strncpy", "nul", "'\\0'", "终止符", "截断"), "c_sandbox_pytest_asan"),
    ("MISCON_FMT_WRONG_ENDIAN", "格式化字符串地址字节序或偏移错误", ("%n", "printf", "格式化", "小端", "偏移"), "fmtstr_error_vectorizer"),
    ("MISCON_COSMETIC_SECOND_PATCH", "逆向多解法伪多样性补丁", ("ollydbg", "jz", "jnz", "nop", "method2", "zf"), "binary_cfg_diff"),
    ("MISCON_OFF_BY_ONE_BOUND", "差一错误循环上界越界写", ("off-by-one", "差一", "<=", "sizeof", "watch"), "ast_security_linter"),
    ("MISCON_SQLI_BLACKLIST_ONLY", "SQL 注入仅用黑名单替代参数化查询", ("sql", "注入", "prepare", "参数化", "str_replace", "union"), "web_sqli_forensics"),
)


def compute_anchor_id(revision_id: str, locator_canonical: str, content_sha256: str) -> str:
    return f"anc_{hashlib.sha256(f'{revision_id}|{locator_canonical}|{content_sha256}'.encode('utf-8')).hexdigest()[:16]}"


def format_locator_key(material_id: str, page_number: int, ordinal: int) -> str:
    clean_id = re.sub(r"[^A-Za-z0-9_-]", "", str(material_id or "0"))[:32]
    return f"mat_{clean_id}:p{max(1, int(page_number))}:c{max(1, int(ordinal))}"


def classify_student_disclosable(filename: str, block_type: str = "paragraph", *, is_teacher_secret: bool = False) -> bool:
    if is_teacher_secret or block_type in SECRET_BLOCK_TYPES:
        return False
    norm = str(filename or "").replace("\\", "/")
    return not any(pat.search(norm) for pat in SECRET_FILENAME_PATTERNS)


def _hashed_embedding_fp16(text_val: str, dims: int = 64) -> bytes:
    vec = [0.0] * dims
    for tok in TOKEN_RE.findall(text_val.lower()):
        h = int(hashlib.md5(tok.encode("utf-8")).hexdigest()[:8], 16)
        vec[h % dims] += 1.0 if ((h >> 8) & 1) == 0 else -1.0
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return struct.pack(f"<{dims}e", *(v / norm for v in vec))


def _cosine_fp16(a: bytes | None, b: bytes | None) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dims = len(a) // 2
    return max(0.0, min(1.0, float(sum(x * y for x, y in zip(struct.unpack(f"<{dims}e", a), struct.unpack(f"<{dims}e", b))))))


def _parse_pptx_blocks(raw: bytes) -> list[dict[str, Any]]:
    blocks: list[dict[str, Any]] = []
    ns = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        slides = sorted((n for n in zf.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)), key=lambda n: int(re.search(r"slide(\d+)", n).group(1)))
        for slide_no, name in enumerate(slides, 1):
            paras = [line for p in ET.fromstring(zf.read(name)).iter(ns + "p") if (line := "".join(t.text or "" for t in p.iter(ns + "t")).strip())]
            title = paras[0][:120] if paras else f"Slide {slide_no}"
            if paras:
                blocks.append({"page": slide_no, "block_type": "slide_body", "section_path": [title], "source_locator": {"slide": slide_no, "region": "body", "title": title}, "content": "\n".join(paras)})
            notes_name = f"ppt/notesSlides/notesSlide{slide_no}.xml"
            if notes_name in zf.namelist():
                notes = "\n".join(line for p in ET.fromstring(zf.read(notes_name)).iter(ns + "p") if (line := "".join(t.text or "" for t in p.iter(ns + "t")).strip()))
                if notes:
                    blocks.append({"page": slide_no, "block_type": "slide_notes", "section_path": [title, "讲稿备注"], "source_locator": {"slide": slide_no, "region": "notes", "title": title}, "content": notes})
    return blocks


def _parse_docx_blocks(raw: bytes) -> list[dict[str, Any]]:
    ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    blocks, section_stack, buf = [], [], []
    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        if "word/document.xml" not in zf.namelist():
            return blocks
        root = ET.fromstring(zf.read("word/document.xml"))
    page_est, chars_on_page = 1, 0

    def _flush() -> None:
        if buf:
            blocks.append({"page": page_est, "block_type": "paragraph", "section_path": list(section_stack) or ["正文"], "source_locator": {"page": page_est, "section_path": list(section_stack)}, "content": "\n".join(buf)})
            buf.clear()

    for p in root.iter(ns + "p"):
        line = "".join(el.text or "" if el.tag == ns + "t" else ("\t" if el.tag == ns + "tab" else "") for el in p.iter()).strip()
        if not line:
            continue
        pstyle = p.find(f".//{ns}pStyle")
        if re.match(r"Heading\d+|标题\s*\d+", pstyle.attrib.get(f"{ns}val", "") if pstyle is not None else "", re.I):
            _flush()
            section_stack = [line[:120]]
            blocks.append({"page": page_est, "block_type": "heading", "section_path": list(section_stack), "source_locator": {"page": page_est, "section_path": list(section_stack)}, "content": line})
        else:
            buf.append(line)
            chars_on_page += len(line)
            if chars_on_page >= 1400:
                _flush()
                page_est, chars_on_page = page_est + 1, 0
    _flush()
    return blocks


def _parse_markdown_blocks(text_val: str, filename: str) -> list[dict[str, Any]]:
    lines = text_val.splitlines()
    blocks, headings, buf = [], [], []
    start_line, in_code = 1, False

    def _flush(end_line: int, btype: str = "paragraph") -> None:
        if not buf:
            return
        content = "\n".join(buf).strip()
        if content:
            blocks.append({
                "page": max(1, (start_line - 1) // 45 + 1),
                "block_type": btype,
                "section_path": list(headings) or [filename],
                "source_locator": {"filename": filename, "section_path": list(headings), "line_start": start_line, "line_end": end_line},
                "content": content,
            })
        buf.clear()

    for idx, line in enumerate(lines, 1):
        if line.strip().startswith("```"):
            if in_code:
                buf.append(line)
                _flush(idx, "code_block")
                in_code, start_line = False, idx + 1
            else:
                _flush(idx - 1)
                in_code, start_line = True, idx
                buf.append(line)
            continue
        if not in_code and re.match(r"^#{1,4}\s+\S", line):
            _flush(idx - 1)
            level = len(line) - len(line.lstrip("#"))
            headings = headings[: max(0, level - 1)] + [line.lstrip("#").strip()[:120]]
            start_line = idx
            buf.append(line)
        else:
            start_line = start_line if buf else idx
            buf.append(line)
            if not in_code and sum(len(x) for x in buf) >= 1800:
                _flush(idx)
                start_line = idx + 1
    _flush(len(lines), "code_block" if in_code else "paragraph")
    return blocks


def _parse_code_blocks(text_val: str, filename: str, *, is_secret: bool) -> list[dict[str, Any]]:
    lines, blocks, step = text_val.splitlines(), [], 60
    btype = "ref_code_invariant" if is_secret else "code_block"
    for start in range(0, max(1, len(lines)), step):
        chunk = "\n".join(lines[start : start + step]).strip()
        if chunk:
            end_ln = min(len(lines), start + step)
            blocks.append({"page": start // step + 1, "block_type": btype, "section_path": [filename, f"L{start + 1}-L{end_ln}"], "source_locator": {"file": filename, "line_start": start + 1, "line_end": end_ln}, "content": chunk})
    return blocks


def _parse_paged_text_blocks(text_val: str, filename: str) -> list[dict[str, Any]]:
    pages = re.split(r"(?m)^第\s*(\d+)\s*页\s*$", text_val)
    if len(pages) < 3:
        return _parse_markdown_blocks(text_val, filename)
    blocks = []
    for i in range(1, len(pages), 2):
        page_no = int(pages[i])
        body = pages[i + 1].strip() if i + 1 < len(pages) else ""
        if body:
            blocks.append({"page": page_no, "block_type": "paragraph", "section_path": [filename, body.splitlines()[0][:100]], "source_locator": {"filename": filename, "page": page_no}, "content": body})
    return blocks


def parse_material_to_anchors(
    material_id: str,
    revision_id: str,
    filename: str,
    raw_bytes: bytes,
    *,
    material_title: str | None = None,
    dojo_id: int | None = None,
    is_teacher_secret: bool = False,
) -> list[dict[str, Any]]:
    suffix = pathlib.Path(filename).suffix.lower()
    is_secret_file = not classify_student_disclosable(filename, is_teacher_secret=is_teacher_secret)
    if suffix == ".pptx":
        blocks = _parse_pptx_blocks(raw_bytes)
    elif suffix in {".docx", ".docm"}:
        blocks = _parse_docx_blocks(raw_bytes)
    elif suffix == ".pdf":
        text_val = ""
        try:
            import pypdf
            reader = pypdf.PdfReader(io.BytesIO(raw_bytes))
            text_val = "\n\n".join(f"第 {i} 页\n{(p.extract_text() or '').strip()}" for i, p in enumerate(reader.pages, 1))
        except Exception:
            if raw_bytes.startswith(b"%PDF-") and shutil.which("pdftotext"):
                with tempfile.TemporaryDirectory(prefix="aisecedu-matpdf-") as tmp:
                    src = pathlib.Path(tmp) / "in.pdf"
                    src.write_bytes(raw_bytes)
                    proc = subprocess.run(["pdftotext", "-layout", str(src), "-"], capture_output=True, timeout=30, check=False)
                    if proc.returncode == 0:
                        pages = proc.stdout.decode("utf-8", errors="replace").split("\f")
                        text_val = "\n\n".join(f"第 {i} 页\n{pg.strip()}" for i, pg in enumerate(pages, 1) if pg.strip())
            if not text_val:
                text_val = raw_bytes.decode("utf-8", errors="ignore")
        blocks = _parse_paged_text_blocks(text_val, filename)
    elif suffix in CODE_SUFFIXES:
        blocks = _parse_code_blocks(raw_bytes.decode("utf-8", errors="replace"), filename, is_secret=is_secret_file)
    else:
        blocks = _parse_paged_text_blocks(raw_bytes.decode("utf-8", errors="replace"), filename)

    anchors: list[dict[str, Any]] = []
    page_ordinals: dict[int, int] = {}
    for blk in blocks:
        content = str(blk.get("content") or "").strip()
        if not content:
            continue
        page_no = max(1, int(blk.get("page") or 1))
        page_ordinals[page_no] = page_ordinals.get(page_no, 0) + 1
        ordinal = page_ordinals[page_no]
        btype = str(blk.get("block_type") or "paragraph")
        content_sha = hashlib.sha256(content.encode("utf-8")).hexdigest()
        locator_key = format_locator_key(material_id, page_no, ordinal)
        anchors.append({
            "anchorId": compute_anchor_id(revision_id, locator_key, content_sha),
            "locatorKey": locator_key,
            "materialId": str(material_id),
            "revisionId": str(revision_id),
            "dojoId": dojo_id,
            "materialTitle": str(material_title or filename),
            "pageNumber": page_no,
            "sectionHeading": " / ".join(blk.get("section_path") or [filename]),
            "sectionPath": list(blk.get("section_path") or [filename]),
            "sourceLocator": {**(blk.get("source_locator") or {}), "page": page_no, "ordinal": ordinal},
            "blockType": btype,
            "studentDisclosable": classify_student_disclosable(filename, btype, is_teacher_secret=is_teacher_secret),
            "excerptMarkdown": content[:600],
            "content": content,
            "contentSha256": content_sha,
            "embeddingFp16": _hashed_embedding_fp16(content),
        })
    return anchors


def extract_concept_graph(dojo_id: int, anchors: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    nodes: dict[str, dict[str, Any]] = {}
    edges: list[dict[str, Any]] = []
    for code, title, keywords, probe_id in MISCONCEPTION_RULES:
        matched = [anc for anc in anchors if anc.get("studentDisclosable", True) and any(kw in anc.get("content", "").lower() for kw in keywords)]
        if not matched:
            continue
        node_id = f"cnode_{hashlib.sha256(f'{dojo_id}:{code}'.encode()).hexdigest()[:16]}"
        nodes[code] = {"id": node_id, "dojoId": int(dojo_id), "nodeType": "CommonMisconception", "code": code, "title": title, "description": f"Linked to probe {probe_id}"}
        edges.append({"dojoId": int(dojo_id), "sourceNodeId": node_id, "targetProbeId": probe_id, "edgeType": "TESTED_BY", "weight": 1.0})
        for anc in matched[:4]:
            edges.append({"dojoId": int(dojo_id), "sourceNodeId": node_id, "targetAnchorId": anc["anchorId"], "edgeType": "EXPLAINED_AT", "weight": 1.0})
    return list(nodes.values()), edges


def retrieve_grounded_anchors(
    anchors: list[dict[str, Any]],
    query: str,
    *,
    probe_ids: list[str] | None = None,
    misconception_tags: list[str] | None = None,
    concept_edges: list[dict[str, Any]] | None = None,
    top_k: int = 8,
    include_secret: bool = False,
) -> list[dict[str, Any]]:
    pool = [a for a in anchors if include_secret or a.get("studentDisclosable", False) is True]
    if not pool:
        return []
    q_tokens, q_vec = set(TOKEN_RE.findall(str(query or "").lower())), _hashed_embedding_fp16(str(query or ""))
    lex_ranked = sorted(pool, key=lambda a: sum(1 for t in q_tokens if t in (a.get("content", "") + " " + a.get("locatorKey", "")).lower()), reverse=True)
    vec_ranked = sorted(pool, key=lambda a: _cosine_fp16(q_vec, a.get("embeddingFp16") or _hashed_embedding_fp16(a.get("content", ""))), reverse=True)

    graph_boost: set[str] = set()
    wanted_probes, wanted_tags = set(probe_ids or []), set(misconception_tags or [])
    if concept_edges and (wanted_probes or wanted_tags):
        matched_nodes = {e["sourceNodeId"] for e in concept_edges if e.get("targetProbeId") in wanted_probes or any(tag in str(e.get("sourceNodeId", "")) for tag in wanted_tags)}
        graph_boost = {str(e["targetAnchorId"]) for e in concept_edges if e.get("sourceNodeId") in matched_nodes and e.get("targetAnchorId")}

    scores: dict[str, float] = {}
    for rank, anc in enumerate(lex_ranked, 1):
        scores[anc["anchorId"]] = scores.get(anc["anchorId"], 0.0) + 1.0 / (60.0 + rank)
    for rank, anc in enumerate(vec_ranked, 1):
        scores[anc["anchorId"]] = scores.get(anc["anchorId"], 0.0) + 0.8 / (60.0 + rank)
    for aid in graph_boost:
        scores[aid] = scores.get(aid, 0.0) + 0.08

    by_id = {a["anchorId"]: a for a in pool}
    return [by_id[aid] for aid in sorted(scores, key=lambda k: scores[k], reverse=True)[: max(1, int(top_k))] if aid in by_id]


def hydrate_material_anchors(requested_anchor_ids: list[str], allowed_anchors: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[str]]:
    """Server-side hydration guarantees 0% hallucinated page numbers or secret anchor leaks."""
    whitelist = {str(a["anchorId"]): a for a in allowed_anchors if a.get("studentDisclosable", False) is True}
    hydrated, invalid, seen = [], [], set()
    for aid in requested_anchor_ids or []:
        key = str(aid or "").strip()
        if not key or key in seen:
            continue
        seen.add(key)
        anchor = whitelist.get(key)
        if anchor is None:
            invalid.append(key)
            continue
        hydrated.append({
            "anchorId": anchor["anchorId"],
            "locatorKey": anchor["locatorKey"],
            "materialId": anchor["materialId"],
            "materialTitle": anchor.get("materialTitle", ""),
            "pageNumber": int(anchor.get("pageNumber") or 1),
            "sectionHeading": anchor.get("sectionHeading", ""),
            "blockType": anchor.get("blockType", "paragraph"),
            "studentDisclosable": True,
            "excerptMarkdown": anchor.get("excerptMarkdown") or str(anchor.get("content", ""))[:400],
        })
    return hydrated, invalid
