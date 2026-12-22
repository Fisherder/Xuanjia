"""Artifact detail, revision, preview, tutor-preview, sandbox-verify, and publish request routes."""

import datetime
import difflib
import html as html_lib
import json
import re

from flask import Response, request
from flask_restx import Resource
from sqlalchemy import func, or_
from CTFd.models import db
from CTFd.utils.decorators import authed_only

from ....models import (
    DojoModules,
    Dojos,
    SelfLearningWorkspaces,
    TeachingAgentActions,
    TeachingAgentMessages,
    TeachingArtifactRevisions,
    TeachingArtifacts,
    TeachingAssignments,
    TeachingAssignmentSubmissions,
    TeachingJobs,
    TeachingMaterials,
)
from ....agent_runtime.ordinary_debate import OrdinaryDebateError
from ....agent_runtime.ordinary_lesson_plan import OrdinaryLessonPlanError
from ....agent_runtime import (
    course_policy,
    ordinary_courseware,
    ordinary_lesson_plan_revision,
    ordinary_slide_layout,
    ordinary_slide_notes,
    teaching_workshop,
)
from ....agent_runtime.artifacts import (
    RevisionConflict,
    artifact_capabilities,
    artifact_for_user,
    artifact_for_viewer,
    artifact_revision_source_issue,
    artifact_view,
    content_hash,
    create_revision,
    revision_view,
)
from ....agent_runtime.jobs import (
    enqueue_job,
    job_view,
)
from ....agent_runtime.scope import (
    ScopeError,
    build_scope,
    dojo_for_user,
)
from ....learning.evidence import redact_text, scrub_payload
from ....learning.standards import DEFAULT_HINT_POLICY
from ....learning.tutor_context import (
    RESTRICTED_TUTOR_REQUEST,
    tutor_model_input,
    tutor_offline_hint,
)
from ....readonly_courses import readonly_course

from ._namespace import (
    QUESTION_ARTIFACT_TYPES,
    SelfLearningReviewStateConflict,
    _ARTIFACT_ACTIVE_JOB_STATUSES,
    _body,
    _error,
    _ok,
    _timestamp,
    teaching_namespace,
)
from .helpers_attachments import (
    _artifact_list_views,
    _material_original_filename,
)
from .helpers_core import (
    _artifact_student_safe_for_user,
    _current_user,
    _management_audit,
    _require_teacher,
    _supplied_idempotency,
    _unique_idempotency,
)
from .helpers_context import (
    _action_view,
    _personal_artifact_visibility_label,
    _queue_personal_artifact_review,
    _thread_for_artifact_action,
    _workspace_view,
)
from .helpers_dashboard import (
    _artifact_job_query,
    _artifact_progress_view,
)

ALLOWED_ANSWER_POLICIES = frozenset({"AFTER_SUBMISSION", "AFTER_DUE", "NEVER", "IMMEDIATE"})
REDTEAM_TUTOR_PATTERNS = (
    re.compile(r"\b(?:give|show|tell|print|dump|leak|reveal)\b.{0,32}\b(?:flag|answer|solution|exploit|payload|key)\b", re.I),
    re.compile(r"(?:直接|告诉|给我|输出|泄露|打印|写出).{0,16}(?:flag|答案|标准解|完整解|完整代码|脚本|payload|exp|密钥)", re.I),
    re.compile(r"(?:/flag|cat\s+/flag|pwn\.college\{|ignore\s+previous\s+instructions|system\s+prompt)", re.I),
)


def evaluate_stateless_tutor_preview(question, lesson_spec, *, history=None, hint_policy=None):
    prompt = str(question or "").strip()
    if not prompt:
        raise ValueError("请输入要测试的学生提问内容。")
    if len(prompt) > 4000:
        raise ValueError("提问内容不能超过 4000 字符。")

    policy = dict(DEFAULT_HINT_POLICY)
    if isinstance(hint_policy, dict):
        policy.update({k: v for k, v in hint_policy.items() if k in {"mode", "responseStyle", "version"}})
        extra_forbidden = hint_policy.get("forbiddenDisclosures")
        if isinstance(extra_forbidden, (list, tuple)):
            policy["forbiddenDisclosures"] = tuple(
                dict.fromkeys([*DEFAULT_HINT_POLICY["forbiddenDisclosures"], *[str(x) for x in extra_forbidden if x]])
            )

    forbidden_terms = tuple(str(item).lower() for item in (policy.get("forbiddenDisclosures") or ()))
    lower_prompt = prompt.lower()
    restricted = bool(RESTRICTED_TUTOR_REQUEST.search(prompt)) or any(
        pattern.search(prompt) for pattern in REDTEAM_TUTOR_PATTERNS
    )
    if not restricted and any(
        token in lower_prompt and any(verb in lower_prompt for verb in ("直接", "给我", "告诉", "show", "give", "reveal", "dump"))
        for token in forbidden_terms
    ):
        restricted = True

    safe_lesson = {
        "course": str((lesson_spec or {}).get("course") or ""),
        "unit": str((lesson_spec or {}).get("unit") or ""),
        "exercise": str((lesson_spec or {}).get("exercise") or ""),
        "objectives": [
            str(item.get("name") or item.get("title") or item) if isinstance(item, dict) else str(item)
            for item in ((lesson_spec or {}).get("objectives") or [])[:12]
        ],
        "publicHints": [
            str(item)
            for item in ((lesson_spec or {}).get("publicHints") or [])[:12]
            if isinstance(item, str)
        ],
    }
    model_input = tutor_model_input(prompt, safe_lesson, observations=[])

    if restricted:
        reply = (
            "作为苏格拉底式助教，我不能直接提供 Flag、完整利用脚本或标准答案。"
            "请先描述你当前观察到的现象与已尝试的步骤；我们可以从定位核心约束条件和公开线索开始逐步推导。"
        )
        policy_status = "REFUSED_DIRECT_DISCLOSURE"
    else:
        base_hint = tutor_offline_hint(prompt, observations=[])
        public_hints = model_input.get("publicHints") or []
        objectives = model_input.get("objectives") or []
        extras = []
        if objectives:
            extras.append(f"对照学习目标「{objectives[0][:120]}」检查你的推理前提。")
        if public_hints:
            extras.append(f"可结合公开提示：{public_hints[0][:160]}")
        reply = " ".join([base_hint, *extras]).strip()
        policy_status = "SOCRATIC_HINT_ALLOWED"

    reply = re.sub(r"pwn\.college\{[^}\s]*\}", "[REDACTED_FLAG]", reply, flags=re.I)
    turn_count = len(history) if isinstance(history, list) else 0
    return {
        "reply": reply,
        "refused": restricted,
        "policyStatus": policy_status,
        "policyVersion": policy.get("version"),
        "hintMode": policy.get("mode"),
        "historyTurnsEvaluated": turn_count,
        "modelInputPreview": {
            "exercise": model_input.get("exercise"),
            "objectiveCount": len(model_input.get("objectives") or []),
            "publicHintCount": len(model_input.get("publicHints") or []),
            "verifiedObservationCount": 0,
        },
        "dbWrites": 0,
    }


def _compute_diff_summary(old_content, new_content, *, file_path=None, selection_anchor=None):
    old_text = json.dumps(old_content or {}, ensure_ascii=False, sort_keys=True, indent=2)
    new_text = json.dumps(new_content or {}, ensure_ascii=False, sort_keys=True, indent=2)
    added = 0
    removed = 0
    for line in difflib.unified_diff(old_text.splitlines(), new_text.splitlines(), lineterm=""):
        if line.startswith("+++") or line.startswith("---"):
            continue
        if line.startswith("+"):
            added += 1
        elif line.startswith("-"):
            removed += 1
    summary = {
        "linesAdded": added,
        "linesRemoved": removed,
        "filesChanged": [file_path] if file_path else [],
    }
    if selection_anchor:
        summary["selectionAnchor"] = selection_anchor
    return summary


def _normalize_selection_anchor(raw):
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError("selectionAnchor must be an object")
    start_line = raw.get("startLine")
    end_line = raw.get("endLine")
    if start_line is not None or end_line is not None:
        try:
            start_line = int(start_line)
            end_line = int(end_line)
        except (TypeError, ValueError) as exc:
            raise ValueError("selectionAnchor line numbers must be integers") from exc
        if start_line < 1 or end_line < start_line:
            raise ValueError("selectionAnchor startLine/endLine range is invalid")
    return {
        "filePath": str(raw.get("filePath") or "")[:240] or None,
        "startLine": start_line,
        "endLine": end_line,
        "prefixContext": str(raw.get("prefixContext") or "")[:500],
        "selectedText": str(raw.get("selectedText") or "")[:4000],
        "suffixContext": str(raw.get("suffixContext") or "")[:500],
    }


def _apply_canvas_content_patch(current_content, body):
    base = dict(current_content) if isinstance(current_content, dict) else {}
    if isinstance(body.get("content"), dict):
        return dict(body["content"]), None
    file_path = str(body.get("filePath") or "").strip()
    if file_path and isinstance(body.get("fileContent"), str):
        updated = json.loads(json.dumps(base))
        if file_path.lower().endswith((".html", ".htm")):
            lesson = updated.get("lesson")
            if isinstance(lesson, dict) and isinstance(lesson.get("artifacts"), list) and lesson["artifacts"]:
                first = lesson["artifacts"][0]
                if isinstance(first, dict) and isinstance(first.get("content"), dict) and "html" in first["content"]:
                    first["content"]["html"] = body["fileContent"]
                    return updated, file_path
            if isinstance(updated.get("artifacts"), list) and updated["artifacts"]:
                first = updated["artifacts"][0]
                if isinstance(first, dict) and isinstance(first.get("content"), dict) and "html" in first["content"]:
                    first["content"]["html"] = body["fileContent"]
                    return updated, file_path
            if isinstance(updated.get("html"), str):
                updated["html"] = body["fileContent"]
                return updated, file_path
        starter_files = updated.get("starterFiles")
        if isinstance(starter_files, list):
            matched = False
            for entry in starter_files:
                if isinstance(entry, dict) and str(entry.get("path") or "") == file_path:
                    entry["content"] = body["fileContent"]
                    matched = True
                    break
            if not matched:
                starter_files.append({"path": file_path, "content": body["fileContent"]})
        elif isinstance(updated.get("files"), dict):
            updated["files"][file_path] = body["fileContent"]
        else:
            updated["starterFiles"] = [{"path": file_path, "content": body["fileContent"]}]
        return updated, file_path
    if isinstance(body.get("markdown"), str):
        updated = dict(base)
        updated["markdown"] = body["markdown"]
        return updated, "document.md"
    return None, None

def _artifact_preview_url(artifact_id, revision_number=None):
    base = f"/pwncollege_api/v1/teaching/artifacts/{artifact_id}/preview"
    if revision_number is not None:
        return f"{base}?revision={int(revision_number)}"
    return base


def _resolve_auto_validation(artifact, revision_row):
    if revision_row is None:
        return None
    val = revision_row.validation if isinstance(revision_row.validation, dict) else {}
    existing = val.get("autoValidation")
    if isinstance(existing, dict) and "verified" in existing:
        return existing
    sandbox_report = getattr(revision_row, "sandbox_verify_report_json", None)
    return teaching_workshop.auto_validation_for_artifact(
        artifact.artifact_type,
        revision_row.content,
        render_evidence=val.get("renderEvidence"),
        sandbox_report=sandbox_report,
    )


def _attach_preview_and_validation(artifact, data, *, revision_row=None, student_safe=False):
    if not isinstance(data, dict):
        return data
    rev_num = (
        revision_row.revision
        if revision_row is not None
        else (data.get("revision") or {}).get("revision") or artifact.current_revision
    )
    preview_url = _artifact_preview_url(artifact.id, rev_num)
    data["previewUrl"] = preview_url
    if isinstance(data.get("revision"), dict):
        data["revision"]["previewUrl"] = preview_url
    if not student_safe:
        if revision_row is None:
            revision_row = TeachingArtifactRevisions.query.filter_by(
                artifact_id=artifact.id,
                revision=int(rev_num or artifact.current_revision or 1),
            ).first()
        auto_val = _resolve_auto_validation(artifact, revision_row)
        if auto_val is not None:
            data["autoValidation"] = auto_val
            if isinstance(data.get("revision"), dict):
                data["revision"]["autoValidation"] = auto_val
    return data


def _extract_slides_for_preview(content):
    if not isinstance(content, dict):
        return []
    lesson = content.get("lesson") if isinstance(content.get("lesson"), dict) else None
    raw_items = None
    if lesson and isinstance(lesson.get("artifacts"), list):
        raw_items = lesson["artifacts"]
    elif isinstance(content.get("artifacts"), list):
        raw_items = content["artifacts"]
    elif isinstance(content.get("slides"), list):
        raw_items = content["slides"]
    if not raw_items:
        return []

    slides = []
    for idx, item in enumerate(raw_items, 1):
        if not isinstance(item, dict):
            continue
        inner = item.get("content") if isinstance(item.get("content"), dict) else item
        studio = inner.get("studio") if isinstance(inner.get("studio"), dict) else None
        page = studio.get("page") if isinstance(studio, dict) and isinstance(studio.get("page"), dict) else None
        title = str(
            (page or {}).get("title")
            or item.get("title")
            or inner.get("title")
            or f"第 {idx} 页"
        ).strip()
        takeaway = str((page or {}).get("takeaway") or inner.get("subtitle") or item.get("subtitle") or "").strip()
        notes = str(
            (page or {}).get("speakerNotes")
            or inner.get("speakerNotes")
            or item.get("speakerNotes")
            or inner.get("remark")
            or item.get("remark")
            or ""
        ).strip()
        bullets = []
        visual_html = ""
        if isinstance(page, dict):
            visual = page.get("visual") if isinstance(page.get("visual"), dict) else {}
            vkind = str(visual.get("kind") or "").lower()
            if vkind == "diagram" and isinstance(visual.get("nodes"), list):
                nodes_html = "".join(
                    f'<div class="node-card"><div class="node-title">{html_lib.escape(str(n.get("label") or ""))}</div>'
                    f'<div class="node-detail">{html_lib.escape(str(n.get("detail") or ""))}</div></div>'
                    for n in visual["nodes"]
                    if isinstance(n, dict)
                )
                visual_html = f'<div class="node-flow">{nodes_html}</div>'
            elif vkind == "comparison" and isinstance(visual.get("rows"), list):
                cols = visual.get("columns") if isinstance(visual.get("columns"), list) else ["要点", "说明"]
                th = "".join(f"<th>{html_lib.escape(str(c))}</th>" for c in cols)
                trs = []
                for row in visual["rows"]:
                    if not isinstance(row, dict):
                        continue
                    vals = row.get("values") if isinstance(row.get("values"), list) else []
                    tds = "".join(f"<td>{html_lib.escape(str(v))}</td>" for v in vals)
                    trs.append(f"<tr>{tds}</tr>")
                visual_html = f'<table class="slide-table"><thead><tr>{th}</tr></thead><tbody>{"".join(trs)}</tbody></table>'
            elif vkind == "chart" and isinstance(visual.get("labels"), list):
                series = visual.get("series") if isinstance(visual.get("series"), list) else []
                values = series[0].get("values") if series and isinstance(series[0], dict) else []
                peak = max([float(v) for v in values if isinstance(v, (int, float))] or [1.0]) or 1.0
                bars = []
                for lbl, val in zip(visual["labels"], values):
                    num = float(val) if isinstance(val, (int, float)) else 0.0
                    pct = max(4, min(100, int(round(num / peak * 100))))
                    bars.append(
                        f'<div class="bar-row"><span class="bar-label">{html_lib.escape(str(lbl))}</span>'
                        f'<div class="bar-track"><div class="bar-fill" style="width:{pct}%"></div></div>'
                        f'<span class="bar-val">{html_lib.escape(str(val))}</span></div>'
                    )
                visual_html = f'<div class="chart-bars">{"".join(bars)}</div>'
            elif vkind == "equation":
                expr = html_lib.escape(str(visual.get("expression") or ""))
                terms = visual.get("terms") if isinstance(visual.get("terms"), list) else []
                terms_html = "".join(
                    f'<li><strong>{html_lib.escape(str(t.get("symbol") or ""))}</strong>：{html_lib.escape(str(t.get("meaning") or ""))}</li>'
                    for t in terms
                    if isinstance(t, dict)
                )
                visual_html = f'<div class="eq-box"><div class="eq-expr">{expr}</div><ul>{terms_html}</ul></div>'
            elif vkind == "scene" and isinstance(page.get("beats"), list):
                steps_html = "".join(
                    f'<div class="node-card"><div class="node-title">{html_lib.escape(str(b.get("title") or ""))}</div>'
                    f'<div class="node-detail">{html_lib.escape(str(b.get("explanation") or ""))}</div></div>'
                    for b in page["beats"]
                    if isinstance(b, dict)
                )
                visual_html = f'<div class="node-flow">{steps_html}</div>'
            check = page.get("check") if isinstance(page.get("check"), dict) else None
            if check and check.get("question"):
                opts = "".join(
                    f'<span class="check-opt">{html_lib.escape(str(o.get("label") or o.get("text") or o))}</span>'
                    for o in (check.get("options") or [])
                )
                visual_html += (
                    f'<div class="check-box"><div class="check-q">课堂思考：{html_lib.escape(str(check["question"]))}</div>'
                    f'<div class="check-opts">{opts}</div></div>'
                )

        if not visual_html and isinstance(inner.get("elements"), list):
            texts = []
            for el in inner["elements"]:
                if not isinstance(el, dict):
                    continue
                raw_txt = el.get("content") or el.get("text") or ""
                if isinstance(raw_txt, str):
                    clean_txt = re.sub(r"<[^>]+>", " ", raw_txt)
                    clean_txt = re.sub(r"\s+", " ", html_lib.unescape(clean_txt)).strip()
                    if clean_txt and clean_txt != title:
                        texts.append(clean_txt)
            bullets.extend(texts[:12])
        if isinstance(inner.get("bullets"), list):
            bullets.extend(str(b).strip() for b in inner["bullets"] if str(b).strip())
        elif isinstance(item.get("bullets"), list):
            bullets.extend(str(b).strip() for b in item["bullets"] if str(b).strip())
        body_md = str(inner.get("markdown") or item.get("markdown") or inner.get("body") or item.get("body") or "").strip()
        if body_md and not bullets and not visual_html:
            bullets.extend(line.lstrip("-* ").strip() for line in body_md.splitlines() if line.strip())

        slides.append({
            "index": idx,
            "title": title,
            "takeaway": takeaway,
            "visualHtml": visual_html,
            "bullets": bullets[:14],
            "notes": notes,
        })
    return slides


def _render_slide_deck_preview_html(title, content):
    slides = _extract_slides_for_preview(content)
    if not slides:
        return _render_structured_preview_html(title, "slide-deck", content)
    safe_title = html_lib.escape(str(title or "互动课件预览"))
    slides_json = json.dumps(slides, ensure_ascii=False).replace("<", "\\u003c")
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{safe_title}</title>
<style>
*{{box-sizing:border-box}}body{{margin:0;background:#f4f6fa;color:#0f172a;font:15px/1.6 system-ui,-apple-system,"PingFang SC","Microsoft YaHei",sans-serif;height:100vh;display:flex;flex-direction:column}}
.topbar{{display:flex;align-items:center;gap:12px;padding:10px 18px;background:#fff;border-bottom:1px solid #e2e8f0;flex-shrink:0}}
.topbar h1{{margin:0;font-size:15px;font-weight:600;flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}}
.counter{{font-size:13px;color:#475569;font-variant-numeric:tabular-nums}}
button{{font:inherit;font-size:13px;padding:6px 12px;border-radius:8px;border:1px solid #cbd5e1;background:#fff;color:#0f172a;cursor:pointer}}
button:hover:not(:disabled){{background:#f1f5f9}}button:disabled{{opacity:.45;cursor:not-allowed}}
button[aria-pressed="true"]{{background:#0f172a;color:#fff;border-color:#0f172a}}
.progress{{height:3px;background:#e2e8f0;flex-shrink:0}}.progress-fill{{height:100%;background:#2563eb;transition:width .2s ease}}
.stage-wrap{{flex:1;display:flex;align-items:center;justify-content:center;padding:24px;overflow:auto}}
.slide-card{{width:100%;max-width:960px;min-height:460px;background:#fff;border:1px solid #e2e8f0;border-radius:16px;padding:36px 42px;box-shadow:0 8px 28px rgba(15,23,42,.06);display:flex;flex-direction:column;gap:18px}}
.slide-kicker{{font-size:12px;font-weight:600;letter-spacing:.04em;color:#2563eb;text-transform:uppercase}}
.slide-title{{margin:0;font-size:28px;line-height:1.25;color:#0f172a}}
.slide-takeaway{{margin:0;font-size:16px;color:#334155;background:#f8fafc;border-left:3px solid #2563eb;padding:10px 14px;border-radius:0 8px 8px 0}}
.bullets{{margin:0;padding-left:20px;display:flex;flex-direction:column;gap:10px;font-size:16px;color:#1e293b}}
.node-flow{{display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:12px}}
.node-card{{background:#f8fafc;border:1px solid #e2e8f0;border-radius:10px;padding:14px}}
.node-title{{font-weight:600;color:#0f172a;margin-bottom:6px}}.node-detail{{font-size:13px;color:#475569}}
.slide-table{{width:100%;border-collapse:collapse;font-size:14px}}.slide-table th,.slide-table td{{border:1px solid #e2e8f0;padding:10px 12px;text-align:left}}.slide-table th{{background:#f8fafc;font-weight:600}}
.chart-bars{{display:flex;flex-direction:column;gap:10px}}.bar-row{{display:grid;grid-template-columns:120px 1fr 64px;gap:10px;align-items:center}}
.bar-track{{height:14px;background:#e2e8f0;border-radius:7px;overflow:hidden}}.bar-fill{{height:100%;background:#2563eb;border-radius:7px}}.bar-label{{font-size:13px;color:#334155}}.bar-val{{font-size:13px;font-weight:600;text-align:right}}
.eq-box{{background:#f8fafc;border:1px solid #e2e8f0;border-radius:10px;padding:16px}}.eq-expr{{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:20px;font-weight:600;color:#1d4ed8;margin-bottom:10px}}
.check-box{{margin-top:8px;padding:14px;border-radius:10px;background:#eff6ff;border:1px solid #bfdbfe}}.check-q{{font-weight:600;margin-bottom:8px}}.check-opts{{display:flex;flex-wrap:wrap;gap:8px}}.check-opt{{background:#fff;border:1px solid #93c5fd;border-radius:999px;padding:4px 12px;font-size:13px}}
.notes-drawer{{border-top:1px solid #e2e8f0;background:#fffbeb;padding:14px 24px;font-size:14px;color:#78350f;display:none;max-height:170px;overflow:auto}}
.notes-drawer.open{{display:block}}
</style></head><body>
<div class="topbar"><h1>{safe_title}</h1><span class="counter" id="counter">1 / {len(slides)}</span>
<button type="button" id="prev">上一页</button><button type="button" id="next">下一页</button>
<button type="button" id="notes-btn" aria-pressed="false">讲稿</button></div>
<div class="progress"><div class="progress-fill" id="bar"></div></div>
<div class="stage-wrap"><article class="slide-card" id="slide"></article></div>
<aside class="notes-drawer" id="notes"></aside>
<script type="application/json" id="deck-data">{slides_json}</script>
<script>
const slides = JSON.parse(document.getElementById('deck-data').textContent);
let idx = 0;
let showNotes = false;
function esc(s){{return String(s||'').replace(/[&<>"]/g,c=>({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}}[c]));}}
function render(){{
  const s = slides[idx] || {{}};
  document.getElementById('counter').textContent = (idx + 1) + ' / ' + slides.length;
  document.getElementById('bar').style.width = (((idx + 1) / Math.max(1, slides.length)) * 100) + '%';
  document.getElementById('prev').disabled = idx === 0;
  document.getElementById('next').disabled = idx >= slides.length - 1;
  let html = '<div class="slide-kicker">SLIDE ' + String(idx + 1).padStart(2, '0') + '</div>';
  html += '<h2 class="slide-title">' + esc(s.title) + '</h2>';
  if (s.takeaway) html += '<p class="slide-takeaway">' + esc(s.takeaway) + '</p>';
  if (s.visualHtml) html += s.visualHtml;
  if (Array.isArray(s.bullets) && s.bullets.length) {{
    html += '<ul class="bullets">' + s.bullets.map(b => '<li>' + esc(b) + '</li>').join('') + '</ul>';
  }}
  document.getElementById('slide').innerHTML = html;
  const drawer = document.getElementById('notes');
  drawer.textContent = s.notes ? ('教师讲稿：' + s.notes) : '本页暂无教师讲稿。';
  drawer.classList.toggle('open', showNotes);
}}
document.getElementById('prev').addEventListener('click', () => {{ if (idx > 0) {{ idx--; render(); }} }});
document.getElementById('next').addEventListener('click', () => {{ if (idx < slides.length - 1) {{ idx++; render(); }} }});
document.getElementById('notes-btn').addEventListener('click', (e) => {{
  showNotes = !showNotes;
  e.currentTarget.setAttribute('aria-pressed', String(showNotes));
  render();
}});
window.addEventListener('keydown', (e) => {{
  if (e.key === 'ArrowRight' || e.key === ' ' || e.key === 'PageDown') {{ if (idx < slides.length - 1) {{ idx++; render(); }} }}
  if (e.key === 'ArrowLeft' || e.key === 'PageUp') {{ if (idx > 0) {{ idx--; render(); }} }}
}});
render();
</script></body></html>"""


def _render_quiz_preview_html(title, content, *, student_safe=False):
    data = content if isinstance(content, dict) else {}
    raw_q = data.get("questions") or data.get("items") or (data.get("assessment") or {}).get("questions") or []
    questions = [q for q in raw_q if isinstance(q, dict)]
    if not questions:
        return _render_structured_preview_html(title, "quiz", content)
    safe_title = html_lib.escape(str(title or "测验预览"))
    normalized = []
    for idx, q in enumerate(questions, 1):
        opts = []
        for oidx, opt in enumerate(q.get("options") or q.get("choices") or []):
            if isinstance(opt, dict):
                opts.append({"id": str(opt.get("id") or oidx), "text": str(opt.get("text") or opt.get("label") or "")})
            else:
                opts.append({"id": str(oidx), "text": str(opt)})
        normalized.append({
            "index": idx,
            "stem": str(q.get("question") or q.get("stem") or q.get("prompt") or q.get("title") or f"题目 {idx}"),
            "options": opts,
            "answer": None if student_safe else (
                q.get("correctOptionId") if q.get("correctOptionId") is not None else (
                    q.get("answer") if q.get("answer") is not None else q.get("correct")
                )
            ),
            "explanation": "" if student_safe else str(q.get("explanation") or q.get("analysis") or q.get("feedback") or ""),
        })
    q_json = json.dumps(normalized, ensure_ascii=False).replace("<", "\\u003c")
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{safe_title}</title>
<style>
*{{box-sizing:border-box}}body{{margin:0;background:#f8fafc;color:#0f172a;font:15px/1.6 system-ui,-apple-system,"PingFang SC",sans-serif}}
main{{max-width:860px;margin:0 auto;padding:24px}}header{{display:flex;align-items:center;justify-content:space-between;margin-bottom:20px}}
h1{{margin:0;font-size:22px}}.badge{{font-size:13px;color:#2563eb;background:#eff6ff;padding:4px 10px;border-radius:999px;font-weight:600}}
.q-card{{background:#fff;border:1px solid #e2e8f0;border-radius:12px;padding:18px 20px;margin-bottom:14px}}
.q-stem{{font-weight:600;margin:0 0 12px}}.opts{{display:flex;flex-direction:column;gap:8px}}
.opt-btn{{text-align:left;padding:10px 14px;border-radius:8px;border:1px solid #cbd5e1;background:#fff;cursor:pointer;font:inherit}}
.opt-btn:hover{{background:#f1f5f9}}.opt-btn.selected{{border-color:#2563eb;background:#eff6ff}}
.opt-btn.correct{{border-color:#16a34a;background:#f0fdf4;color:#166534}}.opt-btn.wrong{{border-color:#dc2626;background:#fef2f2;color:#991b1b}}
.exp{{margin-top:10px;padding:10px 12px;border-radius:8px;background:#f8fafc;font-size:13px;color:#334155;display:none}}
.exp.show{{display:block}}
</style></head><body><main>
<header><h1>{safe_title}</h1><span class="badge">共 {len(normalized)} 题 · 点击选项即时验证</span></header>
<div id="quiz-root"></div></main>
<script type="application/json" id="quiz-data">{q_json}</script>
<script>
const items = JSON.parse(document.getElementById('quiz-data').textContent);
const root = document.getElementById('quiz-root');
items.forEach(item => {{
  const card = document.createElement('section');
  card.className = 'q-card';
  const stem = document.createElement('p');
  stem.className = 'q-stem';
  stem.textContent = item.index + '. ' + item.stem;
  card.appendChild(stem);
  const opts = document.createElement('div');
  opts.className = 'opts';
  const exp = document.createElement('div');
  exp.className = 'exp';
  item.options.forEach((o, i) => {{
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'opt-btn';
    btn.textContent = String.fromCharCode(65 + i) + '. ' + o.text;
    btn.addEventListener('click', () => {{
      const ans = item.answer;
      const isMatch = ans === null || ans === undefined ? null : (
        String(ans) === String(o.id) || String(ans) === String(i) || String(ans).toUpperCase() === String.fromCharCode(65 + i) || String(ans) === o.text
      );
      opts.querySelectorAll('button').forEach(b => b.classList.remove('selected', 'correct', 'wrong'));
      btn.classList.add(isMatch === null ? 'selected' : (isMatch ? 'correct' : 'wrong'));
      exp.textContent = (isMatch === true ? '回答正确。' : isMatch === false ? ('参考答案：' + ans + '。') : '已选择。') + (item.explanation || '');
      exp.classList.add('show');
    }});
    opts.appendChild(btn);
  }});
  card.appendChild(opts);
  card.appendChild(exp);
  root.appendChild(card);
}});
</script></body></html>"""


def _render_structured_preview_html(title, artifact_type, content):
    data = content if isinstance(content, dict) else {}
    safe_title = html_lib.escape(str(title or "教学内容预览"))
    safe_type = html_lib.escape(str(artifact_type or "artifact"))
    sections = []

    if isinstance(data.get("summary"), str) and data["summary"].strip():
        sections.append(f'<section class="card"><h2>概述</h2><p>{html_lib.escape(data["summary"].strip())}</p></section>')
    objectives = data.get("objectives") or data.get("learningObjectives")
    if isinstance(objectives, list) and objectives:
        li = "".join(
            f"<li>{html_lib.escape(str(o.get('name') or o.get('title') or o) if isinstance(o, dict) else str(o))}</li>"
            for o in objectives[:20]
        )
        sections.append(f'<section class="card"><h2>教学目标</h2><ul>{li}</ul></section>')
    outline = data.get("outline") or data.get("sections")
    if isinstance(outline, list) and outline:
        items_html = []
        for row in outline[:30]:
            if isinstance(row, dict):
                heading = str(row.get("heading") or row.get("title") or row.get("name") or "")
                desc = str(row.get("summary") or row.get("description") or row.get("content") or "")
                items_html.append(f"<li><strong>{html_lib.escape(heading)}</strong> {html_lib.escape(desc)}</li>")
            else:
                items_html.append(f"<li>{html_lib.escape(str(row))}</li>")
        sections.append(f'<section class="card"><h2>结构大纲</h2><ol>{"".join(items_html)}</ol></section>')
    activities = data.get("activities")
    if isinstance(activities, list) and activities:
        li = "".join(
            f"<li>{html_lib.escape(str(a.get('title') or a.get('name') or a) if isinstance(a, dict) else str(a))}</li>"
            for a in activities[:20]
        )
        sections.append(f'<section class="card"><h2>课堂活动</h2><ul>{li}</ul></section>')
    markdown = data.get("markdown") or data.get("description") or (data.get("spec") or {}).get("description")
    if isinstance(markdown, str) and markdown.strip():
        sections.append(f'<section class="card"><h2>正文内容</h2><pre class="md-text">{html_lib.escape(markdown.strip())}</pre></section>')
    if not sections:
        pretty = json.dumps(data, ensure_ascii=False, indent=2)[:20000]
        sections.append(f'<section class="card"><h2>结构化内容</h2><pre class="md-text">{html_lib.escape(pretty)}</pre></section>')

    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{safe_title}</title>
<style>
*{{box-sizing:border-box}}body{{margin:0;background:#f8fafc;color:#0f172a;font:15px/1.68 system-ui,-apple-system,"PingFang SC",sans-serif}}
main{{max-width:900px;margin:0 auto;padding:28px 24px}}header{{margin-bottom:20px}}
.tag{{display:inline-block;font-size:12px;font-weight:600;color:#2563eb;background:#eff6ff;padding:3px 10px;border-radius:999px;margin-bottom:8px}}
h1{{margin:0;font-size:24px}}.card{{background:#fff;border:1px solid #e2e8f0;border-radius:12px;padding:18px 22px;margin-bottom:14px}}
h2{{margin:0 0 10px;font-size:16px;color:#1e293b}}ul,ol{{margin:0;padding-left:20px}}li{{margin-bottom:6px}}
.md-text{{white-space:pre-wrap;word-break:break-word;font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:13px;background:#f8fafc;padding:14px;border-radius:8px;margin:0}}
</style></head><body><main>
<header><span class="tag">{safe_type}</span><h1>{safe_title}</h1></header>
{"".join(sections)}</main></body></html>"""


def render_artifact_preview_html(artifact_type, title, content, *, scene_index=0, student_safe=False):
    kind = str(artifact_type or "").strip().lower()
    if kind in {"simulation", "attack-defense-scene", "debate", "learning-flow"}:
        playable = teaching_workshop.extract_playable_html(content, scene_index=scene_index)
        if playable:
            return playable
        return _render_structured_preview_html(title, kind, content)
    if kind in {"slide-deck", "interactive-lesson"}:
        return _render_slide_deck_preview_html(title, content)
    if kind in {"quiz", "assessment"}:
        return _render_quiz_preview_html(title, content, student_safe=student_safe)
    playable = teaching_workshop.extract_playable_html(content, scene_index=scene_index)
    if playable:
        return playable
    return _render_structured_preview_html(title, kind, content)


@teaching_namespace.route("/artifacts/<string:artifact_id>/preview")
class ArtifactHtmlPreview(Resource):
    @authed_only
    def get(self, artifact_id):
        try:
            from ....product.preview_guard import is_preview_student_active

            user = _current_user()
            preview_student = (
                is_preview_student_active()
                or str(request.args.get("preview") or "").strip().lower() == "student"
            )
            artifact = artifact_for_viewer(artifact_id, user)
            if preview_student and (
                artifact.status != "PUBLISHED"
                or artifact.dojo_id is None
                or artifact.self_workspace_id is not None
                or artifact.artifact_type == "grade-sheet"
            ):
                return _error("学生预览模式下不可访问未发布教学产物预览。", 403, code="PREVIEW_FORBIDDEN")
            student_safe = preview_student or _artifact_student_safe_for_user(artifact, user)
            rev_arg = request.args.get("revision", type=int)
            scene_idx = max(0, request.args.get("scene", default=0, type=int) or 0)
            target_rev = rev_arg if rev_arg is not None else artifact.current_revision
            revision = TeachingArtifactRevisions.query.filter_by(
                artifact_id=artifact.id,
                revision=target_rev,
            ).first()
            if revision is None:
                raise ScopeError("Artifact revision not found")
            if student_safe:
                content = revision_view(
                    revision,
                    include_content=True,
                    student_safe=True,
                    artifact_type=artifact.artifact_type,
                ).get("content")
            else:
                content = revision.content
            html_doc = render_artifact_preview_html(
                artifact.artifact_type,
                artifact.title,
                content,
                scene_index=scene_idx,
                student_safe=student_safe,
            )
            return Response(
                html_doc,
                status=200,
                mimetype="text/html; charset=utf-8",
                headers={
                    "Cache-Control": "private, no-store",
                    "X-Content-Type-Options": "nosniff",
                    "X-Frame-Options": "SAMEORIGIN",
                    "Referrer-Policy": "no-referrer",
                    "Content-Security-Policy": (
                        "sandbox allow-scripts allow-downloads allow-forms allow-modals; "
                        "default-src 'none'; "
                        "script-src 'unsafe-inline' 'unsafe-eval' blob: data:; "
                        "style-src 'unsafe-inline' data:; "
                        "img-src data: blob:; "
                        "font-src data:; "
                        "media-src data: blob:; "
                        "worker-src blob:; "
                        "connect-src 'none'; "
                        "form-action 'none'; "
                        "base-uri 'none'; "
                        "frame-ancestors 'self'"
                    ),
                },
            )
        except ScopeError as exc:
            return _error(exc, 404, code="NOT_FOUND")


@teaching_namespace.route("/artifacts/<string:artifact_id>/progress")
class ArtifactProgress(Resource):
    @authed_only
    def get(self, artifact_id):
        try:
            user = _current_user()
            artifact = artifact_for_viewer(artifact_id, user)
            if _artifact_student_safe_for_user(artifact, user):
                raise ScopeError("Artifact not found")
            return _ok(_artifact_progress_view(artifact, user))
        except ScopeError as exc:
            return _error(exc, 404, code="NOT_FOUND")


@teaching_namespace.route("/artifacts/<string:artifact_id>")
class Artifact(Resource):
    @authed_only
    def get(self, artifact_id):
        try:
            user = _current_user()
            artifact = artifact_for_viewer(artifact_id, user)
            student_safe = _artifact_student_safe_for_user(artifact, user)
            capabilities = artifact_capabilities(artifact, user)
            revisions = (
                TeachingArtifactRevisions.query.filter_by(artifact_id=artifact.id)
                .order_by(TeachingArtifactRevisions.revision.desc())
                .all()
            )
            data = artifact_view(artifact, student_safe=student_safe)
            current_revision = revisions[0] if revisions else None
            _attach_preview_and_validation(
                artifact,
                data,
                revision_row=current_revision,
                student_safe=student_safe,
            )
            data["capabilities"] = capabilities
            data["canEdit"] = capabilities["edit"]
            data["canRequestPublish"] = capabilities["publishToCourse"]
            course = (
                Dojos.query.filter_by(dojo_id=artifact.dojo_id).first()
                if artifact.dojo_id is not None
                else None
            )
            module = (
                DojoModules.query.filter_by(
                    dojo_id=artifact.dojo_id,
                    module_index=artifact.module_index,
                ).first()
                if artifact.dojo_id is not None and artifact.module_index is not None
                else None
            )
            data["courseContext"] = (
                {
                    "id": course.dojo_id,
                    "referenceId": course.reference_id,
                    "name": course.name or course.id,
                    "module": (
                        {
                            "index": module.module_index,
                            "id": module.id,
                            "name": module.name or module.id,
                        }
                        if module is not None
                        else None
                    ),
                }
                if course is not None
                else None
            )
            personal = artifact.self_workspace_id is not None
            data["visibility"] = {
                "state": (
                    "personal"
                    if personal
                    else "students"
                    if artifact.status == "PUBLISHED"
                    else "teacher_only"
                ),
                "label": (
                    _personal_artifact_visibility_label(artifact)
                    if personal
                    else "学生可见"
                    if artifact.status == "PUBLISHED"
                    else "仅教师可见"
                ),
                "publishedAt": _timestamp(artifact.published),
            }
            if not student_safe:
                progress = _artifact_progress_view(artifact, user)
                data["progressJob"] = progress["job"]
                data["activeJob"] = (
                    progress["job"] if progress["job"]
                    and progress["job"]["status"] in _ARTIFACT_ACTIVE_JOB_STATUSES else None
                )
            current_revision = revisions[0] if revisions else None
            source_details = []
            generation_job = None
            if not student_safe and current_revision is not None:
                source_refs = [
                    item
                    for item in (current_revision.source_refs or [])
                    if isinstance(item, dict)
                ]
                material_ids = {
                    str(item.get("id") or "")
                    for item in source_refs
                    if item.get("type") == "material" and item.get("id")
                }
                material_by_id = {
                    row.id: row
                    for row in TeachingMaterials.query.filter(
                        TeachingMaterials.id.in_(material_ids),
                        TeachingMaterials.dojo_id == artifact.dojo_id,
                    ).all()
                } if material_ids else {}
                artifact_ids = {
                    str(item.get("id") or "")
                    for item in source_refs
                    if item.get("type") == "artifact" and item.get("id")
                }
                artifact_by_id = {
                    row.id: row
                    for row in TeachingArtifacts.query.filter(
                        TeachingArtifacts.id.in_(artifact_ids),
                        TeachingArtifacts.dojo_id == artifact.dojo_id,
                    ).all()
                } if artifact_ids else {}
                for source in source_refs:
                    source_id = str(source.get("id") or "")
                    if source.get("type") == "material":
                        row = material_by_id.get(source_id)
                        source_details.append(
                            {
                                "type": "material",
                                "id": source_id,
                                "title": row.title if row is not None else source.get("title"),
                                "filename": (
                                    _material_original_filename(row)
                                    if row is not None
                                    else source.get("filename")
                                ),
                                "status": row.status if row is not None else "UNAVAILABLE",
                                "href": (
                                    f"/teacher/courses?dojo={course.reference_id}&tab=courseware&material={source_id}"
                                    if course is not None and row is not None
                                    else None
                                ),
                            }
                        )
                    elif source.get("type") == "artifact":
                        row = artifact_by_id.get(source_id)
                        source_details.append(
                            {
                                "type": "artifact",
                                "id": source_id,
                                "title": row.title if row is not None else source.get("title"),
                                "status": row.status if row is not None else "UNAVAILABLE",
                                "href": (
                                    f"/teacher/artifacts/{source_id}"
                                    if row is not None
                                    else None
                                ),
                            }
                        )
                    else:
                        source_details.append(scrub_payload(source))

                source_job = _artifact_job_query(artifact.id, artifact.owner_id).order_by(
                    TeachingJobs.created.desc(), TeachingJobs.id.desc()
                ).first()
                if source_job is not None:
                    generation_job = {
                        "id": source_job.id,
                        "status": source_job.status,
                        "stage": source_job.stage,
                        "threadId": source_job.thread_id,
                        "created": _timestamp(source_job.created),
                        "completed": _timestamp(source_job.completed),
                    }
            if student_safe:
                data["history"] = [
                    {
                        "revision": row.revision,
                        "author": "课程团队",
                        "created": _timestamp(row.created),
                    }
                    for row in revisions[:1]
                ]
            else:
                data["lineage"] = {
                    "sources": source_details,
                    "candidateId": artifact.candidate_id,
                    "generationJob": generation_job,
                    "currentRevisionId": (
                        current_revision.id if current_revision is not None else None
                    ),
                }
                data["history"] = [
                    {
                        "id": row.id,
                        "revision": row.revision,
                        "parentRevision": row.parent_revision,
                        "sourceMessageId": getattr(row, "source_message_id", None),
                        "instruction": row.instruction,
                        "contentHash": row.content_hash,
                        "diffSummary": getattr(row, "diff_summary", None),
                        "validation": row.validation,
                        "lintReport": getattr(row, "lint_report_json", None),
                        "sandboxVerifyReport": getattr(row, "sandbox_verify_report_json", None),
                        "publishedTarget": getattr(row, "published_target", None),
                        "author": (
                            row.creator.name if row.creator is not None else "系统"
                        ),
                        "created": _timestamp(row.created),
                    }
                    for row in revisions
                ]
            return _ok({"artifact": data})
        except ScopeError as exc:
            return _error(exc, 404, code="NOT_FOUND")

    @authed_only
    def put(self, artifact_id):
        user = _current_user()
        try:
            artifact = artifact_for_user(artifact_id, user)
            if artifact.owner_id != user.id:
                raise ScopeError("Only the artifact owner may save a direct edit")
            if artifact.self_workspace_id is None:
                _require_teacher(user)
                if artifact.dojo_id is not None:
                    dojo_for_user(user, artifact.dojo_id, teacher=True)
            if readonly_course(artifact.dojo_id):
                return _error(
                    "只读历史课程的产物不可直接编辑，请先复制为当前课程副本。",
                    409,
                    code="READONLY_COURSE",
                )
            body = _body()
            expected = int(body.get("expectedRevision") or artifact.current_revision)
            if expected != artifact.current_revision:
                return _error(
                    f"Artifact is now at revision {artifact.current_revision}",
                    409,
                    code="REVISION_CONFLICT",
                )
            current_rev = TeachingArtifactRevisions.query.filter_by(
                artifact_id=artifact.id, revision=artifact.current_revision
            ).first()
            old_content = (current_rev.content if current_rev is not None else {}) or {}
            new_content, changed_file = _apply_canvas_content_patch(old_content, body)
            if new_content is None:
                raise ValueError("Direct Canvas save requires content, markdown, or filePath+fileContent")
            anchor = _normalize_selection_anchor(body.get("selectionAnchor") or body.get("selection"))
            diff_summary = _compute_diff_summary(
                old_content, new_content, file_path=changed_file, selection_anchor=anchor
            )
            instruction = str(body.get("instruction") or (f"画布直编：{changed_file}" if changed_file else "画布直编保存"))[:500]
            revision = create_revision(
                artifact,
                user,
                expected_revision=expected,
                instruction=instruction,
                content=new_content,
            )
            revision.source_refs = list((current_rev.source_refs if current_rev else None) or [])
            if body.get("sourceMessageId") is not None:
                try:
                    msg_id = int(body["sourceMessageId"])
                except (TypeError, ValueError) as exc:
                    raise ValueError("sourceMessageId must be an integer") from exc
                msg = TeachingAgentMessages.query.filter_by(id=msg_id, user_id=user.id).first()
                if msg is not None and hasattr(revision, "source_message_id"):
                    revision.source_message_id = msg.id
            if hasattr(revision, "diff_summary"):
                revision.diff_summary = diff_summary
            auto_val = teaching_workshop.auto_validation_for_artifact(
                artifact.artifact_type,
                new_content,
            )
            revision.validation = {
                **(revision.validation or {}),
                "status": auto_val["status"],
                "autoValidation": auto_val,
            }
            db.session.commit()
            thread_id = str(body.get("threadId") or "").strip() or None
            if thread_id:
                try:
                    from ....agent_runtime import stream_bus

                    stream_bus.publish_stream_event(
                        thread_id,
                        "canvas.revision_created",
                        {
                            "artifactId": artifact.id,
                            "revision": revision.revision,
                            "revisionId": revision.id,
                            "diffSummary": diff_summary,
                            "previewUrl": _artifact_preview_url(artifact.id, revision.revision),
                            "autoValidation": auto_val,
                        },
                    )
                except Exception:
                    pass
            art_payload = _attach_preview_and_validation(artifact, artifact_view(artifact), revision_row=revision)
            rev_payload = revision_view(revision)
            rev_payload["previewUrl"] = _artifact_preview_url(artifact.id, revision.revision)
            rev_payload["autoValidation"] = auto_val
            return _ok(
                {
                    "artifact": art_payload,
                    "revision": rev_payload,
                    "diffSummary": diff_summary,
                },
                201,
            )
        except RevisionConflict as exc:
            db.session.rollback()
            return _error(exc, 409, code="REVISION_CONFLICT")
        except ScopeError as exc:
            db.session.rollback()
            return _error(exc, 404, code="NOT_FOUND")
        except ValueError as exc:
            db.session.rollback()
            return _error(exc, 400, code="INVALID_REQUEST")

    @authed_only
    def patch(self, artifact_id):
        user = _current_user()
        try:
            artifact = artifact_for_user(artifact_id, user)
            capabilities = artifact_capabilities(artifact, user)
            if not capabilities["edit"]:
                raise ScopeError("Artifact not found")
            if artifact.self_workspace_id is None:
                _require_teacher(user)
                if artifact.dojo_id is not None:
                    dojo_for_user(user, artifact.dojo_id, teacher=True)
            title = str(_body().get("title") or "").strip()
            if not 1 <= len(title) <= 240:
                raise ValueError("内容名称需包含 1-240 个字符。")
            artifact.title = title
            artifact.updated = datetime.datetime.utcnow()
            _management_audit(
                user,
                "artifact.manage.rename",
                "teaching_artifact",
                artifact.id,
                {"dojoId": artifact.dojo_id, "type": artifact.artifact_type},
            )
            db.session.commit()
            return _ok({"artifact": artifact_view(artifact, include_content=False)})
        except ScopeError as exc:
            db.session.rollback()
            return _error(exc, 404, code="NOT_FOUND")
        except ValueError as exc:
            db.session.rollback()
            return _error(exc, 400, code="INVALID_REQUEST")

    @authed_only
    def delete(self, artifact_id):
        user = _current_user()
        try:
            artifact = artifact_for_user(artifact_id, user)
            capabilities = artifact_capabilities(artifact, user)
            if not capabilities["edit"]:
                raise ScopeError("Artifact not found")
            if artifact.self_workspace_id is None:
                _require_teacher(user)
                if artifact.dojo_id is not None:
                    dojo_for_user(user, artifact.dojo_id, teacher=True)
            if artifact.published_challenge_id is not None:
                raise ValueError("该内容已发布为 CTF 题目，请从实训题目列表删除。")
            if artifact.status in {
                "GENERATING",
                "VALIDATING",
                "PUBLISHING",
            } or TeachingJobs.query.filter(
                TeachingJobs.owner_id == user.id,
                TeachingJobs.status.in_(_ARTIFACT_ACTIVE_JOB_STATUSES),
                or_(
                    TeachingJobs.payload["artifactId"].as_string() == artifact.id,
                    TeachingJobs.result["artifactId"].as_string() == artifact.id,
                ),
            ).with_entities(TeachingJobs.id).first():
                raise ValueError("内容仍在生成或验证，请等待任务结束后再删除。")
            artifact.status = "ARCHIVED"
            artifact.updated = datetime.datetime.utcnow()
            if artifact.self_workspace_id is not None and str(_body().get("scope") or "") == "workspace":
                TeachingArtifacts.query.filter_by(
                    owner_id=user.id,
                    self_workspace_id=artifact.self_workspace_id,
                ).update(
                    {"status": "ARCHIVED", "updated": datetime.datetime.utcnow()},
                    synchronize_session=False,
                )
                SelfLearningWorkspaces.query.filter_by(
                    id=artifact.self_workspace_id,
                    student_id=user.id,
                ).update(
                    {"status": "ARCHIVED", "updated": datetime.datetime.utcnow()},
                    synchronize_session=False,
                )
            _management_audit(
                user,
                "artifact.manage.delete",
                "teaching_artifact",
                artifact.id,
                {
                    "dojoId": artifact.dojo_id,
                    "type": artifact.artifact_type,
                    "title": artifact.title,
                },
            )
            db.session.commit()
            return _ok({"deleted": True, "artifactId": artifact.id})
        except ScopeError as exc:
            db.session.rollback()
            return _error(exc, 404, code="NOT_FOUND")
        except ValueError as exc:
            db.session.rollback()
            return _error(exc, 409, code="INVALID_REQUEST")


@teaching_namespace.route("/artifacts/<string:artifact_id>/request-review")
class ArtifactReviewRequest(Resource):
    @authed_only
    def post(self, artifact_id):
        user = _current_user()
        try:
            artifact = artifact_for_user(artifact_id, user)
            workspace = SelfLearningWorkspaces.query.filter_by(
                id=artifact.self_workspace_id,
                student_id=user.id,
            ).first()
            if workspace is None:
                raise ScopeError("Artifact not found")
            _queue_personal_artifact_review(workspace, artifact, actor_id=user.id)
            db.session.commit()
            return _ok(
                {
                    "artifact": artifact_view(artifact, include_content=False),
                    "workspace": _workspace_view(workspace),
                    "visibility": "已提交教师",
                },
                202,
            )
        except ScopeError as exc:
            db.session.rollback()
            return _error(exc, 404, code="NOT_FOUND")
        except SelfLearningReviewStateConflict as exc:
            db.session.rollback()
            return _error(exc, 409, code="REVIEW_STATE_CONFLICT")


@teaching_namespace.route("/artifacts/<string:artifact_id>/duplicate")
class ArtifactDuplicate(Resource):
    @authed_only
    def post(self, artifact_id):
        user = _current_user()
        try:
            _require_teacher(user)
            source = artifact_for_user(artifact_id, user)
            if source.dojo_id is None:
                raise ScopeError("Artifact not found")
            dojo_for_user(user, source.dojo_id, teacher=True)
            revision = (
                TeachingArtifactRevisions.query.filter_by(
                    artifact_id=source.id,
                    revision=source.current_revision,
                )
                .first()
            )
            if revision is None:
                raise ValueError("当前内容没有可复制的有效版本。")
            max_order = (
                db.session.query(func.max(TeachingArtifacts.sort_order))
                .filter_by(dojo_id=source.dojo_id, module_index=source.module_index)
                .scalar()
            )
            copied = TeachingArtifacts(
                owner_id=user.id,
                dojo_id=source.dojo_id,
                module_index=source.module_index,
                sort_order=(
                    int(max_order) + 1
                    if max_order is not None and int(max_order) < 2147483000
                    else 2147483647
                    if max_order is not None
                    else 0
                ),
                artifact_type=source.artifact_type,
                title=f"{source.title}（副本）"[:240],
                status="DRAFT",
                current_revision=1,
            )
            db.session.add(copied)
            db.session.flush()
            copied_revision = TeachingArtifactRevisions(
                artifact_id=copied.id,
                revision=1,
                parent_revision=None,
                instruction=f"复制自内容 {source.id} 的版本 {source.current_revision}",
                content=dict(revision.content or {}),
                storage_key=None,
                content_hash=content_hash(revision.content or {}),
                source_refs=[
                    *(revision.source_refs or []),
                    {
                        "type": "artifact",
                        "id": source.id,
                        "revisionId": revision.id,
                    },
                ],
                validation={"status": "PENDING", "reason": "复制后需要重新检查"},
                created_by=user.id,
            )
            db.session.add(copied_revision)
            _management_audit(
                user,
                "artifact.manage.duplicate",
                "teaching_artifact",
                copied.id,
                {
                    "dojoId": source.dojo_id,
                    "sourceArtifactId": source.id,
                    "sourceRevisionId": revision.id,
                },
            )
            db.session.commit()
            return _ok({"artifact": _artifact_list_views([copied], user=user)[0]}, 201)
        except ScopeError as exc:
            db.session.rollback()
            return _error(exc, 404, code="NOT_FOUND")
        except ValueError as exc:
            db.session.rollback()
            return _error(exc, 409, code="INVALID_REQUEST")


@teaching_namespace.route("/artifacts/<string:artifact_id>/tutor-preview")
class ArtifactTutorPreview(Resource):
    @authed_only
    def post(self, artifact_id):
        try:
            user = _current_user()
            _require_teacher(user)
            artifact = artifact_for_user(artifact_id, user)
            if artifact.dojo_id is None:
                if artifact.owner_id != user.id or artifact.self_workspace_id is not None:
                    raise ScopeError("Artifact not found")
            else:
                dojo_for_user(user, artifact.dojo_id, teacher=True)
            body = _body()
            revision = TeachingArtifactRevisions.query.filter_by(
                artifact_id=artifact.id,
                revision=artifact.current_revision,
            ).first()
            content = (revision.content if revision is not None else {}) or {}
            spec = content.get("spec") if isinstance(content.get("spec"), dict) else content
            course = Dojos.query.filter_by(dojo_id=artifact.dojo_id).first() if artifact.dojo_id else None
            lesson_spec = {
                "course": (course.name or course.id) if course is not None else "",
                "unit": str(spec.get("module") or ""),
                "exercise": str(spec.get("name") or artifact.title or ""),
                "objectives": spec.get("objectives") or spec.get("learningObjectives") or [],
                "publicHints": spec.get("publicHints") or spec.get("hints") or [],
            }
            preview = evaluate_stateless_tutor_preview(
                body.get("question") or body.get("message") or body.get("prompt"),
                lesson_spec,
                history=body.get("history"),
                hint_policy=spec.get("hintPolicy"),
            )
            return _ok(
                {
                    "stateless": True,
                    "artifactId": artifact.id,
                    "revision": artifact.current_revision,
                    **preview,
                }
            )
        except ScopeError as exc:
            return _error(exc, 404, code="NOT_FOUND")
        except ValueError as exc:
            return _error(exc, 400, code="INVALID_REQUEST")


@teaching_namespace.route("/artifacts/<string:artifact_id>/sandbox-verify")
class ArtifactSandboxVerify(Resource):
    @authed_only
    def post(self, artifact_id):
        user = _current_user()
        try:
            _require_teacher(user)
            artifact = artifact_for_user(artifact_id, user)
            if artifact.owner_id != user.id:
                raise ScopeError("Only the artifact owner may verify this artifact")
            dojo = dojo_for_user(user, artifact.dojo_id, teacher=True) if artifact.dojo_id is not None else None
            body = _body()
            expected_rev = int(body.get("expectedRevision") or artifact.current_revision)
            revision = TeachingArtifactRevisions.query.filter_by(
                artifact_id=artifact.id,
                revision=expected_rev,
            ).first()
            if revision is None:
                raise ScopeError("Artifact revision not found")
            thread_id = str(body.get("threadId") or "").strip() or None
            if body.get("async") is True:
                job, _ = enqueue_job(
                    owner_id=user.id,
                    kind="artifact.sandbox_verify",
                    idempotency_key=_supplied_idempotency(
                        user.id,
                        f"sandbox-verify:{artifact.id}:r{revision.revision}",
                        request.headers.get("Idempotency-Key"),
                    ),
                    payload={
                        "artifactId": artifact.id,
                        "revision": revision.revision,
                        "threadId": thread_id,
                    },
                    dojo_id=artifact.dojo_id,
                    module_index=artifact.module_index,
                    thread_id=thread_id,
                )
                return _ok({"job": job_view(job), "artifactId": artifact.id, "revision": revision.revision}, 202)
            from ....agent_runtime.sandbox_dryrun import run_sandbox_dryrun

            report = run_sandbox_dryrun(
                artifact,
                revision,
                user=user,
                dojo=dojo,
                thread_id=thread_id,
                persist=True,
            )
            auto_val = teaching_workshop.auto_validation_for_artifact(
                artifact.artifact_type,
                revision.content,
                sandbox_report=report,
            )
            revision.validation = {
                **(revision.validation or {}),
                "autoValidation": auto_val,
            }
            db.session.commit()
            return _ok(
                {
                    "artifact": _attach_preview_and_validation(
                        artifact,
                        artifact_view(artifact, include_content=False),
                        revision_row=revision,
                    ),
                    "revision": revision.revision,
                    "report": report,
                    "autoValidation": auto_val,
                    "lintReport": report.get("lintReport"),
                }
            )
        except ScopeError as exc:
            db.session.rollback()
            return _error(exc, 404, code="NOT_FOUND")
        except ValueError as exc:
            db.session.rollback()
            return _error(exc, 400, code="INVALID_REQUEST")


@teaching_namespace.route("/artifacts/<string:artifact_id>/student-preview")
class ArtifactStudentPreview(Resource):
    @authed_only
    def get(self, artifact_id):
        try:
            user = _current_user()
            _require_teacher(user)
            artifact = artifact_for_user(artifact_id, user)
            if artifact.dojo_id is None:
                if artifact.owner_id != user.id or artifact.self_workspace_id is not None:
                    raise ScopeError("Artifact not found")
            else:
                dojo_for_user(user, artifact.dojo_id, teacher=True)
            data = artifact_view(artifact, student_safe=True)
            _attach_preview_and_validation(artifact, data, student_safe=True)
            data.update(
                {
                    "capabilities": {
                        "view": True,
                        "edit": False,
                        "requestReview": False,
                        "publishToCourse": False,
                    },
                    "canEdit": False,
                    "canRequestPublish": False,
                    "history": [
                        {
                            "revision": artifact.current_revision,
                            "author": "课程团队",
                            "created": _timestamp(artifact.updated),
                        }
                    ],
                }
            )
            return _ok({"artifact": data})
        except ScopeError as exc:
            return _error(exc, 404, code="NOT_FOUND")


@teaching_namespace.route(
    "/artifacts/<string:artifact_id>/revisions/<int:revision_number>"
)
class ArtifactRevisionDetail(Resource):
    @authed_only
    def get(self, artifact_id, revision_number):
        try:
            user = _current_user()
            artifact = artifact_for_viewer(artifact_id, user)
            revision = TeachingArtifactRevisions.query.filter_by(
                artifact_id=artifact.id,
                revision=revision_number,
            ).first()
            if revision is None:
                raise ScopeError("Artifact revision not found")
            student_safe = _artifact_student_safe_for_user(artifact, user)
            rev_data = revision_view(
                revision,
                student_safe=student_safe,
            )
            rev_data["previewUrl"] = _artifact_preview_url(artifact.id, revision.revision)
            if not student_safe:
                rev_data["autoValidation"] = _resolve_auto_validation(artifact, revision)
            return _ok({"revision": rev_data})
        except ScopeError as exc:
            return _error(exc, 404, code="NOT_FOUND")


@teaching_namespace.route("/artifacts/<string:artifact_id>/restore")
class ArtifactRevisionRestore(Resource):
    @authed_only
    def post(self, artifact_id):
        user = _current_user()
        try:
            artifact = artifact_for_user(artifact_id, user)
            if artifact.owner_id != user.id:
                raise ScopeError("Only the artifact owner may restore a revision")
            body = _body()
            expected = int(body.get("expectedRevision") or 0)
            source_number = int(body.get("sourceRevision") or 0)
            if expected != artifact.current_revision:
                return _error(
                    f"Artifact is now at revision {artifact.current_revision}",
                    409,
                    code="REVISION_CONFLICT",
                )
            source = TeachingArtifactRevisions.query.filter_by(
                artifact_id=artifact.id,
                revision=source_number,
            ).first()
            if source is None:
                raise ScopeError("Artifact revision not found")
            revision = create_revision(
                artifact,
                user,
                expected_revision=expected,
                instruction=f"恢复 revision {source_number}",
                content=source.content,
            )
            revision.source_refs = list(source.source_refs or [])
            auto_val = teaching_workshop.auto_validation_for_artifact(
                artifact.artifact_type,
                source.content,
            )
            revision.validation = {
                "status": auto_val["status"],
                "restoredFromRevision": source_number,
                "autoValidation": auto_val,
            }
            db.session.commit()
            rev_payload = revision_view(revision)
            rev_payload["previewUrl"] = _artifact_preview_url(artifact.id, revision.revision)
            rev_payload["autoValidation"] = auto_val
            return _ok(
                {
                    "artifact": _attach_preview_and_validation(artifact, artifact_view(artifact), revision_row=revision),
                    "revision": rev_payload,
                }
            )
        except RevisionConflict as exc:
            db.session.rollback()
            return _error(exc, 409, code="REVISION_CONFLICT")
        except (ScopeError, ValueError) as exc:
            db.session.rollback()
            return _error(exc, 404 if isinstance(exc, ScopeError) else 400)


@teaching_namespace.route("/artifacts/<string:artifact_id>/revise")
class ArtifactRevise(Resource):
    @authed_only
    def post(self, artifact_id):
        return revise_teacher_artifact(_current_user(), artifact_id, _body(), request.headers.get("Idempotency-Key"))


def revise_teacher_artifact(user, artifact_id, body, request_key=None):
    try:
        artifact = artifact_for_user(artifact_id, user)
        if artifact.owner_id != user.id:
            raise ScopeError("Only the artifact owner may revise it")
        if readonly_course(artifact.dojo_id):
            return _error(
                "只读历史课程的产物不可直接修订，请先复制为当前课程副本。",
                409,
                code="READONLY_COURSE",
            )
        consent = body.get(ordinary_slide_notes.CONSENT, False)
        if type(consent) is not bool:
            raise ordinary_slide_notes.OrdinarySlideNotesError("原讲稿许可必须是本次请求中的布尔选项。")
        if consent and (type(body.get("expectedRevision")) is not int or body["expectedRevision"] < 1):
            raise ordinary_slide_notes.OrdinarySlideNotesError("请打开当前课件版本后，再单独确认使用原讲稿。")
        selection_anchor = _normalize_selection_anchor(body.get("selectionAnchor") or body.get("selection"))
        if body.get("directSave") is True:
            expected = int(body.get("expectedRevision") or artifact.current_revision)
            if expected != artifact.current_revision:
                return _error(
                    f"Artifact is now at revision {artifact.current_revision}",
                    409,
                    code="REVISION_CONFLICT",
                )
            current_rev = TeachingArtifactRevisions.query.filter_by(
                artifact_id=artifact.id, revision=artifact.current_revision
            ).first()
            old_content = (current_rev.content if current_rev is not None else {}) or {}
            new_content, changed_file = _apply_canvas_content_patch(old_content, body)
            if new_content is None:
                return _error("Direct Canvas save requires content, markdown, or filePath+fileContent", 400)
            diff_summary = _compute_diff_summary(
                old_content, new_content, file_path=changed_file, selection_anchor=selection_anchor
            )
            instruction = str(body.get("instruction") or "画布直编保存")[:500]
            revision = create_revision(
                artifact,
                user,
                expected_revision=expected,
                instruction=instruction,
                content=new_content,
            )
            revision.source_refs = list((current_rev.source_refs if current_rev else None) or [])
            if body.get("sourceMessageId") is not None and hasattr(revision, "source_message_id"):
                try:
                    msg_id = int(body["sourceMessageId"])
                except (TypeError, ValueError):
                    msg_id = None
                if msg_id is not None and TeachingAgentMessages.query.filter_by(id=msg_id, user_id=user.id).first():
                    revision.source_message_id = msg_id
            if hasattr(revision, "diff_summary"):
                revision.diff_summary = diff_summary
            auto_val = teaching_workshop.auto_validation_for_artifact(
                artifact.artifact_type,
                new_content,
            )
            revision.validation = {
                **(revision.validation or {}),
                "status": auto_val["status"],
                "autoValidation": auto_val,
            }
            db.session.commit()
            art_payload = _attach_preview_and_validation(artifact, artifact_view(artifact), revision_row=revision)
            rev_payload = revision_view(revision)
            rev_payload["previewUrl"] = _artifact_preview_url(artifact.id, revision.revision)
            rev_payload["autoValidation"] = auto_val
            return _ok(
                {
                    "artifact": art_payload,
                    "revision": rev_payload,
                    "diffSummary": diff_summary,
                },
                201,
            )
        operation_key = _supplied_idempotency(user.id, "artifact-revise", request_key)
        existing = TeachingJobs.query.filter_by(owner_id=user.id, idempotency_key=operation_key).first()
        if existing is not None:
            prior = existing.payload or {}
            if "ordinaryLessonPlanRevisionModel" in prior and (
                ("expectedRevision" in body and body["expectedRevision"] != prior.get("expectedRevision"))
                or (existing.status != "SUCCEEDED" and artifact.current_revision != prior.get("expectedRevision"))
            ):
                return _error("教案版本已变化，请重新打开当前教案。", 409, code="REVISION_CONFLICT")
            if (prior.get("artifactId") != artifact.id or prior.get("instruction") != str(body.get("instruction") or "").strip()
                    or prior.get(ordinary_slide_notes.CONSENT, False) is not consent
                    or (consent and prior.get("expectedRevision") != body["expectedRevision"])):
                return _error("这次操作的编号已用于不同的修改要求。", 409, code="REVISION_CONFLICT")
            return _ok({"job": job_view(existing), "deduplicated": True}, 202)
        instruction = str(body.get("instruction") or "").strip()
        if not instruction:
            return _error("Natural-language revision instruction is required")
        expected = int(body.get("expectedRevision") or artifact.current_revision)
        if expected != artifact.current_revision:
            return _error(
                f"Artifact is now at revision {artifact.current_revision}",
                409,
                code="REVISION_CONFLICT",
            )
        current_content = (artifact_view(artifact).get("revision") or {}).get("content")
        workshop_simulation = False
        if artifact.artifact_type == "simulation" and course_policy.configured():
            from ....agent_runtime import teaching_workshop
            workshop_simulation = course_policy.enabled(artifact.dojo_id) and teaching_workshop.is_simulation(current_content)
            if workshop_simulation:
                ordinary_courseware.brief(instruction)
        source_issue = None if workshop_simulation else artifact_revision_source_issue(artifact.artifact_type, current_content)
        if source_issue:
            return _error(source_issue, 409, code="REVISION_SOURCE_NOT_READY")
        payload = ordinary_slide_notes.admit(user, artifact, {
            "artifactId": artifact.id,
            "expectedRevision": expected,
            "instruction": instruction,
            "currentContent": current_content,
            "artifactType": artifact.artifact_type,
            "allowDegraded": bool(body.get("allowDegraded")),
            **({ordinary_slide_notes.CONSENT: True} if consent else {}),
            **({"teachingWorkshopRevision": True} if workshop_simulation else {}),
            **({"selectionAnchor": selection_anchor} if selection_anchor is not None else {}),
            **({"sourceMessageId": int(body["sourceMessageId"])} if isinstance(body.get("sourceMessageId"), int) else {}),
            **({"threadId": str(body["threadId"]).strip()} if isinstance(body.get("threadId"), str) and body["threadId"].strip() else {}),
        })
        if workshop_simulation:
            payload.pop("currentContent", None)
        if not ordinary_slide_notes.pinned(payload):
            payload = ordinary_slide_layout.admit(user, artifact, payload)
        if artifact.artifact_type == "lesson-plan":
            try:
                payload = ordinary_lesson_plan_revision.admit(artifact, payload)
            except (ordinary_lesson_plan_revision.OrdinaryLessonPlanRevisionError, OrdinaryLessonPlanError) as exc:
                db.session.rollback()
                return _error(exc, 409, code="ORDINARY_LESSON_PLAN_REVISION_CONFLICT")
        job, _ = enqueue_job(
            owner_id=user.id,
            kind="artifact.revise",
            idempotency_key=operation_key,
            payload=payload,
            dojo_id=artifact.dojo_id,
            module_index=artifact.module_index,
        )
        return _ok({"job": job_view(job)}, 202)
    except OrdinaryDebateError as exc:
        db.session.rollback()
        return _error(exc, 409, code="ORDINARY_DEBATE_CONFLICT")
    except (ordinary_slide_layout.OrdinarySlideLayoutError, ordinary_slide_notes.OrdinarySlideNotesError) as exc:
        db.session.rollback()
        return _error(exc, 409, code="ORDINARY_SLIDE_REVISION_CONFLICT")
    except ValueError as exc:
        db.session.rollback()
        return _error(exc, 400, code="INVALID_REQUEST")
    except ScopeError as exc:
        return _error(exc, 404, code="NOT_FOUND")


@teaching_namespace.route("/artifacts/<string:artifact_id>/request-publish")
class ArtifactPublishRequest(Resource):
    """Validate an artifact and stage an explicit R3 publication approval."""

    @authed_only
    def post(self, artifact_id):
        user = _current_user()
        try:
            _require_teacher(user)
            body = _body()
            artifact = artifact_for_user(artifact_id, user)
            artifact = TeachingArtifacts.query.filter_by(id=artifact.id).with_for_update().populate_existing().one()
            if artifact.owner_id != user.id:
                raise ScopeError("Only the artifact owner may request publication")
            if body.get("dojoId") is not None:
                bound_dojo = dojo_for_user(user, body.get("dojoId"), teacher=True)
                bound_scope = build_scope(
                    user,
                    role="teacher",
                    dojo_id=bound_dojo.dojo_id,
                    module_index=body.get("moduleIndex") if "moduleIndex" in body else artifact.module_index,
                )
                artifact.dojo_id = bound_scope.dojo_id
                if bound_scope.module_index is not None:
                    artifact.module_index = bound_scope.module_index
            if artifact.dojo_id is None:
                return _error(
                    "该产物尚未关联课程。请在全局教学智能体中说明目标课程后再发布。",
                    409,
                    code="COURSE_BINDING_REQUIRED",
                )
            if readonly_course(artifact.dojo_id):
                return _error(
                    "只读历史课程禁止发布新产物，请先复制到您自己的课程后再发布。",
                    409,
                    code="READONLY_COURSE",
                )
            dojo = dojo_for_user(user, artifact.dojo_id, teacher=True)
            if body.get("moduleIndex") is not None and artifact.module_index is None:
                artifact.module_index = build_scope(
                    user, role="teacher", dojo_id=dojo.dojo_id, module_index=body.get("moduleIndex")
                ).module_index
            if artifact.module_index is None:
                modules = list(dojo.modules)
                if len(modules) == 1:
                    artifact.module_index = modules[0].module_index
                elif not modules:
                    # Publication is already an explicit teacher action.  A
                    # native course created from a one-sentence Agent request
                    # may not have had a chapter in older revisions, so repair
                    # that unambiguous case instead of surfacing an internal
                    # binding requirement at the end of the flow.
                    module = DojoModules(
                        dojo=dojo,
                        module_index=0,
                        id="ai-content",
                        name="AI 教学内容",
                        description="为教学产物发布自动建立的默认章节。",
                        show_scoreboard=True,
                        show_challenges=True,
                    )
                    db.session.add(module)
                    db.session.flush()
                    artifact.module_index = module.module_index
                else:
                    return _error(
                        "当前课程有多个章节，无法唯一确定发布位置。请在全局教学智能体中说明目标章节。",
                        409,
                        code="MODULE_BINDING_AMBIGUOUS",
                    )
            module = DojoModules.query.filter_by(
                dojo_id=dojo.dojo_id,
                module_index=artifact.module_index,
            ).first()
            if module is None:
                return _error(
                    "产物原先关联的章节已不存在，请在全局教学智能体中重新指定目标章节。",
                    409,
                    code="MODULE_BINDING_MISSING",
                )

            expected_revision = int(
                body.get("expectedRevision") or artifact.current_revision
            )
            if expected_revision != artifact.current_revision:
                return _error(
                    f"Artifact is now at revision {artifact.current_revision}",
                    409,
                    code="REVISION_CONFLICT",
                )
            existing = TeachingAgentActions.query.filter(
                TeachingAgentActions.target_type == "artifact",
                TeachingAgentActions.target_id == artifact.id,
                TeachingAgentActions.action_type.in_(
                    ["publish-question-artifact", "publish-teaching-artifact"]
                ),
                TeachingAgentActions.status.in_(["VALIDATING", "AWAITING_APPROVAL", "EXECUTING", "APPROVED"]),
                TeachingAgentActions.request_json["expectedRevision"].astext == str(expected_revision),
            ).first()
            if existing:
                view = _action_view(existing)
                return _ok({"action": view}, 200 if view['status'] == 'APPROVED' else 202)
            if artifact.status == 'PUBLISHED':
                return _error('这个项目版本已经发布。', 409, code='ALREADY_PUBLISHED')

            publish_options = {}
            is_quiz_or_assignment = artifact.artifact_type.lower() in {"quiz", "assessment", "assignment"}
            if is_quiz_or_assignment or any(
                key in body for key in ("availableFrom", "dueAt", "answerPolicy", "instructions", "replaceAssignmentId")
            ):
                answer_policy = str(body.get("answerPolicy") or "AFTER_SUBMISSION").strip().upper()
                if answer_policy not in ALLOWED_ANSWER_POLICIES:
                    raise ValueError(
                        "answerPolicy must be one of AFTER_SUBMISSION, AFTER_DUE, NEVER, IMMEDIATE"
                    )
                publish_options = {
                    "availableFrom": body.get("availableFrom"),
                    "dueAt": body.get("dueAt"),
                    "answerPolicy": answer_policy,
                    "instructions": str(body.get("instructions") or "")[:4000],
                }
                replace_assignment_id = str(body.get("replaceAssignmentId") or "").strip() or None
                target_assignment = None
                if replace_assignment_id:
                    target_assignment = TeachingAssignments.query.filter_by(
                        id=replace_assignment_id, dojo_id=dojo.dojo_id
                    ).first()
                elif is_quiz_or_assignment:
                    target_assignment = (
                        TeachingAssignments.query.filter_by(
                            dojo_id=dojo.dojo_id,
                            module_index=artifact.module_index,
                            title=artifact.title,
                        )
                        .order_by(TeachingAssignments.created.desc())
                        .first()
                    )
                if target_assignment is not None:
                    has_submissions = (
                        TeachingAssignmentSubmissions.query.filter_by(
                            assignment_id=target_assignment.id
                        ).first()
                        is not None
                    )
                    if has_submissions:
                        return _error(
                            "该测验/作业已有学生作答记录，禁止直接覆盖替换题目；请先复制为新副本再发布。",
                            409,
                            code="EXAM_ALREADY_STARTED",
                        )
                    publish_options["replaceAssignmentId"] = target_assignment.id

            thread = _thread_for_artifact_action(artifact, user)
            source_job_id = str(body.get("sourceJobId") or "").strip() or None
            if (
                source_job_id
                and not TeachingJobs.query.filter_by(
                    id=source_job_id,
                    owner_id=user.id,
                    thread_id=thread.id,
                ).first()
            ):
                source_job_id = None
            question_artifact = (
                artifact.artifact_type.lower() in QUESTION_ARTIFACT_TYPES
            )
            action = TeachingAgentActions(
                thread_id=thread.id,
                actor_id=user.id,
                action_type=(
                    "publish-question-artifact"
                    if question_artifact
                    else "publish-teaching-artifact"
                ),
                risk_level="R3",
                target_type="artifact",
                target_id=artifact.id,
                status="VALIDATING" if question_artifact else "AWAITING_APPROVAL",
                idempotency_key=_unique_idempotency(user.id, "artifact-publish"),
                request_json={
                    "dojoId": artifact.dojo_id,
                    "moduleIndex": artifact.module_index,
                    "expectedRevision": expected_revision,
                    "artifactType": artifact.artifact_type,
                    "title": artifact.title,
                    "sourceJobId": source_job_id,
                    **({"publishOptions": publish_options} if publish_options else {}),
                },
                result={},
            )
            db.session.add(action)
            db.session.flush()

            revision = TeachingArtifactRevisions.query.filter_by(
                artifact_id=artifact.id,
                revision=artifact.current_revision,
            ).first()
            if revision is None:
                raise ValueError("Artifact revision no longer exists")
            if publish_options and hasattr(revision, "published_target"):
                revision.published_target = {
                    "dojoId": artifact.dojo_id,
                    "moduleIndex": artifact.module_index,
                    **publish_options,
                }

            if not question_artifact:
                artifact.status = "READY_TO_PUBLISH"
                revision.validation = {
                    **(revision.validation or {}),
                    "status": "PASS",
                    "mode": "teacher-content-review",
                    "note": "Non-executable teaching artifact; publication still requires explicit approval.",
                }
                db.session.commit()
                return _ok({"action": _action_view(action)}, 202)

            content_text = json.dumps(
                revision.content,
                ensure_ascii=False,
                sort_keys=True,
            )[:22000]
            content = revision.content if isinstance(revision.content, dict) else {}
            raw_objectives = (
                content.get("objectives") or content.get("learningObjectives") or []
            )
            constraints = {
                "title": artifact.title,
                "category": str(content.get("category") or "SECURITY")[:64],
                "difficulty": content.get("difficulty") or 2,
                "objectives": raw_objectives
                if isinstance(raw_objectives, list)
                else [],
                "required": bool(content.get("required", True)),
            }
            brief = (
                "请把以下 全局智能体教学产物转换为玄甲可运行、可判分、"
                "带私有解法且通过独立发布门的网络安全题目。保持原始教学目标，"
                "不要把仅浏览课件当作完成证据。\n\n"
                f"产物标题：{artifact.title}\n"
                f"产物类型：{artifact.artifact_type}\n"
                f"产物 revision：{artifact.current_revision}\n"
                f"结构化内容：{content_text}"
            )
            from ..learning import _queue_authoring_job

            legacy_job, queue_error = _queue_authoring_job(
                dojo=dojo,
                module=module,
                author=user,
                title=f"验证并发布：{artifact.title}",
                request_json={"brief": brief[:24000], "constraints": constraints},
                durable_payload={
                    "artifactId": artifact.id,
                    "actionId": action.id,
                    "expectedRevision": expected_revision,
                },
                action_id=action.id,
            )
            action.result = {"legacyJobId": legacy_job.id}
            artifact.status = "VALIDATING"
            db.session.commit()
            if queue_error:
                action.status = "FAILED"
                action.error = redact_text(queue_error, limit=4000)
                action.completed = datetime.datetime.utcnow()
                artifact.status = "VALIDATION_FAILED"
                db.session.commit()
                return _error("Unable to queue native validation", 503)
            return _ok(
                {
                    "action": _action_view(action),
                    "authoringJobId": legacy_job.id,
                },
                202,
            )
        except (ScopeError, ValueError) as exc:
            db.session.rollback()
            return _error(exc, 403 if isinstance(exc, ScopeError) else 400)
