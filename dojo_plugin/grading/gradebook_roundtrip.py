from __future__ import annotations

import csv
import hashlib
import html
import io
import re
import xml.etree.ElementTree as ET
import zipfile
from typing import Any


TR_RE = re.compile(r"<tr\b[^>]*>.*?</tr>", re.I | re.S)
TD_RE = re.compile(r"(<td\b[^>]*>)(.*?)(</td>)", re.I | re.S)
TAG_RE = re.compile(r"<[^>]+>")
SID_RE = re.compile(r"^20\d{8}$")
INDEX_RE = re.compile(r"^\d{1,4}$")

DEFAULT_DUAL_TRACK_SLOTS = (
    {"colIndex": 3, "slotOffset": 0, "label": "实1基", "assignmentKey": "lab1", "track": "base"},
    {"colIndex": 4, "slotOffset": 1, "label": "实1思", "assignmentKey": "lab1", "track": "thinking"},
    {"colIndex": 5, "slotOffset": 2, "label": "实2基", "assignmentKey": "lab2", "track": "base"},
    {"colIndex": 6, "slotOffset": 3, "label": "实2思", "assignmentKey": "lab2", "track": "thinking"},
    {"colIndex": 7, "slotOffset": 4, "label": "实3基", "assignmentKey": "lab3", "track": "base"},
    {"colIndex": 8, "slotOffset": 5, "label": "实3思", "assignmentKey": "lab3", "track": "thinking"},
    {"colIndex": 9, "slotOffset": 6, "label": "平1基", "assignmentKey": "hw1", "track": "base"},
    {"colIndex": 10, "slotOffset": 7, "label": "平1思", "assignmentKey": "hw1", "track": "thinking"},
    {"colIndex": 11, "slotOffset": 8, "label": "平2基", "assignmentKey": "hw2", "track": "base"},
    {"colIndex": 12, "slotOffset": 9, "label": "平2思", "assignmentKey": "hw2", "track": "thinking"},
)


def detect_gradebook_format(raw_bytes: bytes, filename: str = "") -> str:
    head = raw_bytes[:512].lstrip()
    if head.startswith(b"PK\x03\x04"):
        return "xlsx"
    if head.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
        return "biff8_xls"
    lower_head = head.lower()
    if b"<html" in lower_head or b"<table" in lower_head or b"xmlns:x=\"urn:schemas-microsoft-com:office:excel\"" in lower_head:
        return "excel_html"
    if filename.lower().endswith(".csv"):
        return "csv"
    return "excel_html" if b"<tr" in raw_bytes[:4096].lower() else "csv"


def _strip_cell(raw_inner: str) -> str:
    cleaned = html.unescape(TAG_RE.sub("", raw_inner or ""))
    return cleaned.replace("\u3000", "").replace("\xa0", " ").strip()


def _format_score(val: Any) -> str:
    if val is None or val == "":
        return "\u3000"
    num = float(val)
    return str(int(round(num))) if abs(num - round(num)) < 1e-6 else f"{num:.1f}"


def parse_qdb_html(raw_bytes: bytes) -> dict[str, Any]:
    """Lossless DOM span parser for Standard Excel 11 printQdb HTML gradebook (dual-page repeated headers)."""
    text = raw_bytes.decode("utf-8", errors="replace")
    tr_matches = list(TR_RE.finditer(text))
    course_meta = {"term": "", "course": "", "teacher": "", "classes": ""}
    page_header_rows, students, summary_value_row = [], [], None
    for tr_idx, tr_m in enumerate(tr_matches):
        tr_start = tr_m.start()
        tds = list(TD_RE.finditer(tr_m.group(0)))
        texts = [_strip_cell(td.group(2)) for td in tds]
        if tr_idx == 2 and len(texts) >= 8:
            course_meta = {"term": texts[1], "course": texts[3], "teacher": texts[5], "classes": texts[7]}
        if len(tds) == 13 and len(texts) >= 11 and "折合" in texts[10]:
            page_header_rows.append({"trIndex": tr_idx, "slotSpans": [(tr_start + td.start(2), tr_start + td.end(2)) for td in tds[:10]], "labels": texts[:10]})
            continue
        if len(tds) >= 20 and INDEX_RE.fullmatch(texts[0]) and SID_RE.fullmatch(texts[1]):
            students.append({"seq": int(texts[0]), "studentId": texts[1], "name": texts[2], "trIndex": tr_idx, "cellSpans": {i: (tr_start + tds[i].start(2), tr_start + tds[i].end(2)) for i in range(3, 20)}})
            continue
        if len(tds) == 8 and tr_idx > 0:
            prev_texts = [_strip_cell(td.group(2)) for td in TD_RE.finditer(tr_matches[tr_idx - 1].group(0))]
            if prev_texts and "应考人数" in prev_texts[0]:
                summary_value_row = {"trIndex": tr_idx, "spans": [(tr_start + td.start(2), tr_start + td.end(2)) for td in tds]}
    return {
        "format": "excel_html", "sha256": hashlib.sha256(raw_bytes).hexdigest(), "courseMeta": course_meta,
        "trCount": len(tr_matches), "pageHeaderRows": [r["trIndex"] for r in page_header_rows], "_pageHeaderSpans": page_header_rows,
        "studentCount": len(students), "students": students, "availableScoreSlots": [dict(s) for s in DEFAULT_DUAL_TRACK_SLOTS],
        "summaryRowIndex": summary_value_row["trIndex"] if summary_value_row else None, "_summaryValueRow": summary_value_row,
    }


def _parse_xlsx_rows(raw_bytes: bytes) -> list[list[str]]:
    ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    shared: list[str] = []
    out: list[list[str]] = []
    try:
        with zipfile.ZipFile(io.BytesIO(raw_bytes)) as zf:
            names = set(zf.namelist())
            if "xl/sharedStrings.xml" in names:
                shared = ["".join(t.text or "" for t in si.iter(ns + "t")) for si in ET.fromstring(zf.read("xl/sharedStrings.xml")).iter(ns + "si")]
            sheets = [n for n in sorted(names) if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", n)]
            if not sheets:
                return []
            for row_el in ET.fromstring(zf.read(sheets[0])).iter(ns + "row"):
                cells, cursor = {}, 0
                for c_el in row_el.findall(ns + "c"):
                    m_col = re.match(r"([A-Za-z]+)", c_el.attrib.get("r", ""))
                    if m_col:
                        cursor = sum((ord(ch) - 64) * (26 ** i) for i, ch in enumerate(reversed(m_col.group(1).upper()))) - 1
                    ctype, v_el = c_el.attrib.get("t", ""), c_el.find(ns + "v")
                    if ctype == "s" and v_el is not None and v_el.text and v_el.text.isdigit() and int(v_el.text) < len(shared):
                        val = shared[int(v_el.text)]
                    elif ctype == "inlineStr":
                        val = "".join(t.text or "" for t in c_el.iter(ns + "t"))
                    else:
                        val = (v_el.text or "") if v_el is not None else ""
                        if re.fullmatch(r"20\d{8}\.0+", val):
                            val = val.split(".", 1)[0]
                    cells[cursor] = val.strip()
                    cursor += 1
                if cells:
                    out.append([cells.get(i, "") for i in range(max(cells) + 1)])
    except (zipfile.BadZipFile, ET.ParseError):
        return []
    return out


def _extract_students_from_tabular_rows(rows: list[list[str]]) -> list[dict[str, Any]]:
    students, seen = [], set()
    for row in rows:
        cleaned = [str(cell or "").strip().lstrip('="').rstrip('"') for cell in row]
        sid_idx = next((i for i, val in enumerate(cleaned) if SID_RE.fullmatch(val)), None)
        if sid_idx is None or cleaned[sid_idx] in seen:
            continue
        seen.add(cleaned[sid_idx])
        seq = int(cleaned[sid_idx - 1]) if sid_idx > 0 and INDEX_RE.fullmatch(cleaned[sid_idx - 1]) else len(students) + 1
        students.append({"seq": seq, "studentId": cleaned[sid_idx], "name": cleaned[sid_idx + 1] if sid_idx + 1 < len(cleaned) else ""})
    return students


def parse_gradebook(raw_bytes: bytes, filename: str = "qdb.xls") -> dict[str, Any]:
    fmt = detect_gradebook_format(raw_bytes, filename)
    if fmt == "excel_html":
        return parse_qdb_html(raw_bytes)
    if fmt in {"csv", "xlsx"}:
        rows = list(csv.reader(io.StringIO(raw_bytes.decode("utf-8-sig", errors="replace")))) if fmt == "csv" else _parse_xlsx_rows(raw_bytes)
        students = _extract_students_from_tabular_rows(rows)
        return {"format": fmt, "sha256": hashlib.sha256(raw_bytes).hexdigest(), "courseMeta": {}, "pageHeaderRows": [0] if rows else [], "studentCount": len(students), "students": students, "availableScoreSlots": [dict(slot) for slot in DEFAULT_DUAL_TRACK_SLOTS]}
    return {"format": fmt, "sha256": hashlib.sha256(raw_bytes).hexdigest(), "courseMeta": {}, "pageHeaderRows": [], "studentCount": 0, "students": [], "availableScoreSlots": [dict(slot) for slot in DEFAULT_DUAL_TRACK_SLOTS]}


def writeback_qdb_html(raw_bytes: bytes, student_scores: dict[str, dict[str, dict[str, Any]]], *, column_mapping: list[dict[str, Any]] | None = None, fill_summary: bool = False) -> bytes:
    """Losslessly write dual-track scores back into original qdb.xls HTML DOM preserving dual headers & print footer."""
    parsed = parse_qdb_html(raw_bytes)
    text, slots, replacements = raw_bytes.decode("utf-8", errors="replace"), column_mapping or [dict(s) for s in DEFAULT_DUAL_TRACK_SLOTS], []
    for header in parsed["_pageHeaderSpans"]:
        for slot in slots:
            offset = int(slot.get("slotOffset", int(slot["colIndex"]) - 3))
            if 0 <= offset < len(header["slotSpans"]):
                replacements.append((*header["slotSpans"][offset], html.escape(str(slot.get("label") or "")) or "\u3000"))
    summary_values, absent_count = [], 0
    for stu in parsed["students"]:
        per_assign, row_scores = student_scores.get(stu["studentId"]) or {}, []
        for slot in slots:
            col_idx = int(slot["colIndex"])
            if col_idx not in stu["cellSpans"]:
                continue
            val = (per_assign.get(str(slot["assignmentKey"])) or {}).get(str(slot["track"]))
            if val is not None and val != "":
                replacements.append((*stu["cellSpans"][col_idx], _format_score(val)))
                row_scores.append(float(val))
        if row_scores:
            avg_val = sum(row_scores) / len(row_scores)
            summary_values.append(avg_val)
            if 13 in stu["cellSpans"] and fill_summary:
                replacements.append((*stu["cellSpans"][13], _format_score(round(avg_val, 1))))
        else:
            absent_count += 1
    if fill_summary and parsed.get("_summaryValueRow"):
        mean_val = round(sum(summary_values) / len(summary_values), 1) if summary_values else 0.0
        vals = [
            str(len(parsed["students"])), str(absent_count),
            str(sum(1 for v in summary_values if v >= 90)), str(sum(1 for v in summary_values if 80 <= v < 90)),
            str(sum(1 for v in summary_values if 70 <= v < 80)), str(sum(1 for v in summary_values if 60 <= v < 70)),
            str(sum(1 for v in summary_values if v < 60)), f"{mean_val:.1f}",
        ]
        replacements.extend((s, e, txt) for (s, e), txt in zip(parsed["_summaryValueRow"]["spans"], vals))
    out = text
    for start, end, new_val in sorted(replacements, key=lambda item: item[0], reverse=True):
        out = out[:start] + new_val + out[end:]
    return out.encode("utf-8")


def export_utf8_bom_csv(parsed: dict[str, Any], student_scores: dict[str, dict[str, dict[str, Any]]], *, column_mapping: list[dict[str, Any]] | None = None, include_comments: bool = False, details: dict[str, dict[str, Any]] | None = None) -> bytes:
    slots = column_mapping or [dict(s) for s in DEFAULT_DUAL_TRACK_SLOTS]
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["序号", "学号", "姓名"] + [str(s["label"]) for s in slots] + (["AI简评"] if include_comments else []))
    for stu in parsed.get("students", []):
        sid, per = stu["studentId"], student_scores.get(stu["studentId"]) or {}
        row = [stu["seq"], sid, stu["name"]] + [("" if (v := (per.get(str(s["assignmentKey"])) or {}).get(str(s["track"]))) is None else _format_score(v)) for s in slots]
        if include_comments:
            row.append(str(((details or {}).get(sid) or {}).get("aiSummary") or ""))
        writer.writerow(row)
    return ("\ufeff" + buf.getvalue()).encode("utf-8")


def _col_letter(idx: int) -> str:
    res, n = "", idx + 1
    while n > 0:
        n, rem = divmod(n - 1, 26)
        res = chr(65 + rem) + res
    return res


def _build_sheet_xml(rows: list[list[Any]]) -> str:
    lines = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>', '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>']
    for r_idx, row in enumerate(rows, 1):
        cells = [
            f'<c r="{_col_letter(c_idx)}{r_idx}"><v>{val}</v></c>'
            if isinstance(val, (int, float)) and not isinstance(val, bool)
            else f'<c r="{_col_letter(c_idx)}{r_idx}" t="inlineStr"><is><t>{html.escape(str("" if val is None else val))}</t></is></c>'
            for c_idx, val in enumerate(row)
        ]
        lines.append(f'<row r="{r_idx}">{"".join(cells)}</row>')
    lines.append("</sheetData></worksheet>")
    return "".join(lines)


def export_enhanced_xlsx(parsed: dict[str, Any], student_scores: dict[str, dict[str, dict[str, Any]]], *, column_mapping: list[dict[str, Any]] | None = None, details: dict[str, dict[str, Any]] | None = None, orphans: list[dict[str, Any]] | None = None) -> bytes:
    """Export 3-sheet enhanced .xlsx (Gradebook / Dual-Track AI Details / Orphans & Anomalies)."""
    slots = column_mapping or [dict(s) for s in DEFAULT_DUAL_TRACK_SLOTS]
    sheet1 = [["序号", "学号", "姓名"] + [str(s["label"]) for s in slots]]
    sheet2 = [["学号", "姓名", "作业", "基础分(70-100)", "思考分(0-100)", "平台核验", "异常标记", "AI简评"]]
    sheet3 = [["学号", "姓名", "状态", "基础分", "思考分", "说明"]]
    for stu in parsed.get("students", []):
        sid, per = stu["studentId"], student_scores.get(stu["studentId"]) or {}
        sheet1.append([stu["seq"], str(sid), stu["name"]] + [("" if (v := (per.get(str(s["assignmentKey"])) or {}).get(str(s["track"]))) is None else float(v)) for s in slots])
        for akey, tm in per.items():
            det = ((details or {}).get(sid) or {}).get(akey) or (details or {}).get(sid) or {}
            sheet2.append([str(sid), stu["name"], akey, tm.get("base", ""), tm.get("thinking", ""), "已核验" if det.get("platformVerified") else "未核验", det.get("preflightFlag", "OK"), det.get("aiSummary", "")])
    for orph in orphans or []:
        sheet3.append([str(orph.get("studentId") or ""), str(orph.get("studentName") or ""), str(orph.get("rosterStatus") or "ROSTER_UNMATCHED_ORPHAN"), orph.get("baseScore", ""), orph.get("thinkingScore", ""), str(orph.get("aiSummary") or orph.get("preflightFlag") or "")])
    return _pack_xlsx_sheets([("成绩总表", sheet1), ("双轨与AI明细", sheet2), ("册外生与异常", sheet3)])


def _pack_xlsx_sheets(sheets: list[tuple[str, list[list[Any]]]]) -> bytes:
    buf = io.BytesIO()
    overrides = "".join(f'<Override PartName="/xl/worksheets/sheet{i}.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>' for i in range(1, len(sheets) + 1))
    wb_sheets = "".join(f'<sheet name="{html.escape(name)}" sheetId="{i}" r:id="rId{i}"/>' for i, (name, _) in enumerate(sheets, 1))
    rels = "".join(f'<Relationship Id="rId{i}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet{i}.xml"/>' for i in range(1, len(sheets) + 1))
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", f'<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>{overrides}</Types>')
        zf.writestr("_rels/.rels", '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>')
        zf.writestr("xl/workbook.xml", f'<?xml version="1.0" encoding="UTF-8"?><workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets>{wb_sheets}</sheets></workbook>')
        zf.writestr("xl/_rels/workbook.xml.rels", f'<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">{rels}</Relationships>')
        for i, (_, rows) in enumerate(sheets, 1):
            zf.writestr(f"xl/worksheets/sheet{i}.xml", _build_sheet_xml(rows))
    return buf.getvalue()


def _col_header(col: dict[str, Any], gcounts: dict[str, int]) -> str:
    gkey = str(col.get("groupKey") or col.get("columnKey") or col.get("key") or "")
    gtitle, title = str(col.get("groupTitle") or "").strip(), str(col.get("title") or gkey).strip()
    if gtitle and gtitle != title and gcounts.get(gkey, 1) > 1:
        return f"{gtitle}-{title}"
    return gtitle if (gtitle and title in {"成绩", "总分", gtitle}) else (f"{gtitle}-{title}" if (gtitle and gtitle != title) else title)


def _compact_qdb_label(col: dict[str, Any], gcounts: dict[str, int]) -> str:
    ckey = str(col.get("columnKey") or col.get("key") or "").lower()
    for slot in DEFAULT_DUAL_TRACK_SLOTS:
        if f"{slot['assignmentKey']}:{slot['track']}" == ckey:
            return str(slot["label"])
    gkey = str(col.get("groupKey") or ckey)
    gtitle, title = str(col.get("groupTitle") or "").strip(), str(col.get("title") or gkey).strip()
    if gtitle and gtitle != title and gcounts.get(gkey, 1) > 1:
        sg = gtitle.replace("第一次", "1").replace("第二次", "2").replace("第三次", "3").replace("第 ", "").replace(" 次", "").replace("平时作业", "平").replace("实验", "实")
        st = title.replace("基础题", "基").replace("思考题", "思")
        return f"{sg}{st}"[:8]
    return (gtitle or title)[:8]


def _row_cell(row: dict[str, Any], col: dict[str, Any]) -> tuple[float | None, dict[str, Any]]:
    cid, ckey = str(col.get("id") or ""), str(col.get("columnKey") or col.get("key") or col.get("id") or "")
    smap, emap = (row.get("scores") or {}), (row.get("entries") or {})
    ent = emap.get(cid) or emap.get(ckey) or {}
    raw = smap[cid] if (cid and cid in smap) else (smap[ckey] if ckey in smap else (ent.get("score") if isinstance(ent, dict) else None))
    val = None if (raw is None or raw == "") else float(raw)
    if isinstance(ent, dict) and ent:
        return val, ent
    att = (row.get("attentions") or {}).get(ckey) or row.get("attention") or {}
    return val, {"score": val, "status": str((row.get("statuses") or {}).get(ckey) or ("MISSING" if val is None else "DRAFT")), "comment": str((row.get("comments") or {}).get(ckey, row.get("comment") or "")), "attentionFlag": str((att or {}).get("flag") or ""), "attentionNote": str((att or {}).get("note") or "")}


def _row_avg(row: dict[str, Any], columns: list[dict[str, Any]]) -> float | None:
    if row.get("averageScore") is not None:
        return float(row["averageScore"])
    vals = [v for col in columns for v, e in [_row_cell(row, col)] if v is not None and str(e.get("status") or "").upper() != "MISSING"]
    return round(sum(vals) / len(vals), 1) if vals else None


def _platform_label(row: dict[str, Any]) -> str:
    pp = row.get("platformProgress")
    return str(pp["label"]) if isinstance(pp, dict) and pp.get("label") else (f"{pp['solved']} / {pp['total']} 题解出" if isinstance(pp, dict) and "solved" in pp and "total" in pp else "未关联账号")


def export_ledger_csv(columns: list[dict[str, Any]], rows: list[dict[str, Any]], *, include_comments: bool = True) -> bytes:
    gcounts: dict[str, int] = {}
    for col in columns:
        gk = str(col.get("groupKey") or col.get("columnKey") or col.get("key") or "")
        gcounts[gk] = gcounts.get(gk, 0) + 1
    buf = io.StringIO()
    writer = csv.writer(buf)
    header = ["序号", "学号", "姓名", "平台做题进度"] + [_col_header(c, gcounts) for c in columns] + ["综合均分"] + (["评语摘要"] if include_comments else [])
    writer.writerow(header)
    for idx, row in enumerate(rows, 1):
        sid, sname = str(row.get("studentNumber") or row.get("studentId") or ""), str(row.get("studentName") or row.get("name") or "")
        out: list[Any] = [row.get("seqNo") if row.get("seqNo") is not None else idx, sid, sname, _platform_label(row)]
        comments: list[str] = []
        for col in columns:
            val, ent = _row_cell(row, col)
            out.append("" if val is None else _format_score(val))
            ct = str(ent.get("comment") or "").strip()
            if ct and ct not in comments:
                comments.append(ct)
        avg = _row_avg(row, columns)
        out.append("" if avg is None else f"{avg:.1f}")
        if include_comments:
            out.append("；".join(comments))
        writer.writerow(out)
    return ("\ufeff" + buf.getvalue()).encode("utf-8")


def export_ledger_xlsx(columns: list[dict[str, Any]], rows: list[dict[str, Any]], *, course_name: str = "") -> bytes:
    gcounts: dict[str, int] = {}
    for col in columns:
        gk = str(col.get("groupKey") or col.get("columnKey") or col.get("key") or "")
        gcounts[gk] = gcounts.get(gk, 0) + 1
    headers = [_col_header(c, gcounts) for c in columns]
    s1: list[list[Any]] = [["序号", "学号", "姓名", "平台做题进度", *headers, "综合均分"]]
    s2: list[list[Any]] = [["学号", "姓名", "作业分组", "成绩项", "分数", "状态", "需关注提醒", "评语与依据"]]
    s3: list[list[Any]] = [["学号", "姓名", "名册状态", "作业项", "提醒类型", "说明"]]
    st_map = {"CONFIRMED": "已确认", "DRAFT": "待确认", "MISSING": "未交"}
    for idx, row in enumerate(rows, 1):
        sid, sname = str(row.get("studentNumber") or row.get("studentId") or ""), str(row.get("studentName") or row.get("name") or "")
        is_orphan = bool(row.get("isOrphan")) or str(row.get("rosterStatus") or row.get("rosterSource") or "") in {"ARCHIVE_ORPHAN", "ROSTER_UNMATCHED_ORPHAN"}
        cells: list[Any] = [row.get("seqNo") if row.get("seqNo") is not None else idx, sid, sname, _platform_label(row)]
        orphan_logged = False
        for col, hdr in zip(columns, headers):
            val, ent = _row_cell(row, col)
            cells.append("" if val is None else float(val))
            st_raw = str(ent.get("status") or ("MISSING" if val is None else "DRAFT")).upper()
            af, an, cm = str(ent.get("attentionFlag") or "").strip(), str(ent.get("attentionNote") or "").strip(), str(ent.get("comment") or "").strip()
            s2.append([sid, sname, str(col.get("groupTitle") or col.get("title") or ""), str(col.get("title") or ""), "" if val is None else float(val), st_map.get(st_raw, st_raw), an, cm])
            if af or an:
                s3.append([sid, sname, "册外提交" if is_orphan else "在册", hdr, af or "需关注", an or cm])
                orphan_logged = orphan_logged or is_orphan
        if is_orphan and not orphan_logged:
            s3.append([sid, sname, "册外提交", course_name or "课程名单", "ORPHAN", "未在导入名单中，请核实补录"])
        avg = _row_avg(row, columns)
        cells.append("" if avg is None else float(avg))
        s1.append(cells)
    return _pack_xlsx_sheets([("成绩总表", s1), ("各次作业分项与评语明细", s2), ("册外与需关注记录", s3)])


def writeback_qdb_from_ledger(raw_bytes: bytes, columns: list[dict[str, Any]], rows: list[dict[str, Any]], *, fill_summary: bool = False) -> bytes:
    gcounts: dict[str, int] = {}
    for col in columns:
        gk = str(col.get("groupKey") or col.get("columnKey") or col.get("key") or "")
        gcounts[gk] = gcounts.get(gk, 0) + 1
    assigned, used, pending = [], set(), []
    for col in columns:
        ridx = col.get("qdbColIndex")
        if ridx is not None and 3 <= int(ridx) <= 12 and int(ridx) not in used:
            used.add(int(ridx))
            assigned.append((int(ridx), col))
        else:
            pending.append(col)
    for col, idx in zip(pending, [i for i in range(3, 13) if i not in used]):
        assigned.append((idx, col))
    assigned.sort(key=lambda item: item[0])
    slots = [{"colIndex": idx, "slotOffset": idx - 3, "label": _compact_qdb_label(col, gcounts), "assignmentKey": f"c{idx}", "track": "v"} for idx, col in assigned]
    score_map: dict[str, dict[str, dict[str, Any]]] = {}
    for row in rows:
        sid = str(row.get("studentNumber") or row.get("studentId") or "")
        if not sid:
            continue
        per = score_map.setdefault(sid, {})
        for idx, col in assigned:
            val, ent = _row_cell(row, col)
            per[f"c{idx}"] = {"v": None if (val is None or str(ent.get("status") or "").upper() == "MISSING") else val}
    return writeback_qdb_html(raw_bytes, score_map, column_mapping=slots, fill_summary=fill_summary)
