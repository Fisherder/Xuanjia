"""Adapter from durable teacher input to the official native workshop tools."""

import hashlib
import json
import os
import re
from concurrent.futures import ThreadPoolExecutor

import requests

from .. import config
from . import ordinary_courseware, teacher_dsh_chat
from .course_policy import creation_subject, names_cinematic_object

PIN = "teachingWorkshop"
CONTRACT = "teaching-workshop-v1"
DEMO_PIN = "interactiveDemo"
DEMO_CONTRACT = "interactive-demo-v1"
_MAX_ROUNDS = 2
_PAGE_COUNT = re.compile(r"(?:共|制作|做|生成|设计|写|要|用|一份|一套|[约为：，, ])?\s*([0-9]{1,3}|二十[一二三四五六七八九]?|十[一二三四五六七八九]?|[一二三四五六七八九两])\s*(?:页|张)(?=课件|幻灯片|演示稿|介绍|讲|[，。！？、\s]|$)")
_DIGITS = "一二三四五六七八九"
_PAGE_NUMBERS = {"两": 2, "十": 10, "二十": 20} | {
    prefix + word: base + value
    for prefix, base in (("", 0), ("十", 10), ("二十", 20))
    for value, word in enumerate(_DIGITS, 1)
}
_CINEMATIC_REQUEST = re.compile(r"(?:三维|3D)\s*(?:动画|仿真|演示|模型|场景)|(?:动画|仿真|演示|模型|场景).{0,18}(?:三维|3D)", re.I)
_CINEMATIC_TOPICS = {
    "gate-valve": re.compile(r"闸阀|闸板阀|gate valve", re.I),
    "processor-package": re.compile(r"处理器封装|芯片封装|CPU封装|processor package", re.I),
    "earth-moon": re.compile(r"地月系统|地月运动|月球.{0,10}(?:公转|绕地)|(?:公转|绕地).{0,10}月球"),
    "stuxnet-cascade": re.compile(r"震网|stuxnet|离心机.{0,10}(?:攻击|级联)|工控.{0,8}级联", re.I),
}
_VISUAL_WORDS = {
    "chart": r"图表|柱状图|折线图|统计图|条形图",
    "diagram": r"关系图|流程图|结构图|概念图",
    "comparison": r"对比表|比较表",
    "scene": r"逐步动画|分步动画|场景动画",
    "equation": r"公式|算式|方程",
}


def _requested_visuals(texts):
    requested = set()
    for text in texts:
        for clause in re.split(r"[。！？，、；\n]", text):
            for kind, pattern in _VISUAL_WORDS.items():
                if re.search(pattern, clause):
                    if re.search(r"不(?:要|需要|使用)|无需|去掉|移除", clause):
                        requested.discard(kind)
                    else:
                        requested.add(kind)
    return sorted(requested)


def intake(brief, context=None):
    style, clean = ordinary_courseware.brief(brief)
    answer_rows = (context or {}).get("answers") or []
    round_number = (context or {}).get("round", 0)
    if not 0 <= round_number <= _MAX_ROUNDS or len(answer_rows) > 6:
        raise ValueError("这项课件需求已完成澄清，请从新对话开始新的项目。")
    questions = [{"question": ordinary_courseware.brief(row["question"])[1][:180],
                  "answer": ordinary_courseware.brief(row["answer"])[1][:750]} for row in answer_rows]
    texts = [clean, *(row["answer"] for row in questions)]
    if (not re.search(r"课件|幻灯片|演示文稿|PPT", clean, re.I)
            and (_CINEMATIC_REQUEST.search(clean) or names_cinematic_object(creation_subject(clean)))):
        profile = next((key for key, topic in _CINEMATIC_TOPICS.items() if topic.search(clean)), "primitives")
        return {"phase": "intake", "kind": "cinematic", "profile": profile, "brief": clean,
                "answers": questions, "round": round_number, "pageCount": 0}
    page_count = 0
    visual_requirements = []
    if style == "slides":
        visual_requirements = _requested_visuals(texts)
        for text in texts:
            for match in _PAGE_COUNT.finditer(text):
                token = match[1]
                page_count = int(token) if token.isdecimal() else _PAGE_NUMBERS[token]
                if not 2 <= page_count <= 24:
                    raise ValueError("请选择 2 至 24 页的课件，可分成多份保存。")
        if page_count and page_count < len(visual_requirements):
            raise ValueError("请增加页数，以便每一种指定的图形都有独立的说明页。")
    return {"phase": "intake", "kind": {"slides": "deck", "demo": "simulation", "stack-capacity": "stack"}[style],
            "brief": clean, "answers": questions, "round": round_number, "pageCount": page_count,
            "requiredVisuals": visual_requirements}


def _turn(root, secret, model, payload):
    from .jobs import PermanentJobError, RuntimeJobError

    try:
        with requests.Session() as client:
            client.trust_env = False
            response = client.post(root + "/v1/teaching-workshop", json=payload,
                                   headers={"Authorization": f"Bearer {secret}"},
                                   allow_redirects=False, timeout=(5, 215))
            if response.status_code == 400:
                raise PermanentJobError("创作要求未通过教学内容校验，请调整要求后重试。")
            if response.status_code == 502:
                reason = response.json().get("errorCode")
                if reason in {"QUESTION_SHAPE", "OUTPUT_SHAPE", "MODEL_CONSISTENCY", "TOOL_RESULT", "RUN_INCOMPLETE"}:
                    raise RuntimeJobError(f"智能体没有交付有效的教学内容（{reason}）。", category="quality")
            response.raise_for_status()
            receipt = response.json()
    except (requests.RequestException, ValueError):
        raise RuntimeJobError("智能体没有交付有效的教学内容，请重试。", category="service") from None
    usage = receipt.get("usage") or {}
    if (receipt.get("model") != model or not isinstance(receipt.get("submission"), dict)
            or any(type(usage.get(key)) is not int or usage[key] <= 0
                   for key in ("prompt_tokens", "completion_tokens", "total_tokens"))
            or usage["prompt_tokens"] + usage["completion_tokens"] != usage["total_tokens"]):
        raise PermanentJobError("教学创作缺少有效的模型执行回执。")
    return receipt["submission"], usage


def _ordered_nodes(rows):
    positions = ((0.18, 0.27), (0.50, 0.27), (0.82, 0.27),
                 (0.82, 0.74), (0.50, 0.74))
    nodes = [{"id": f"node-{index}", "label": row["label"], "x": x, "y": y,
              "detail": (row["detail"] + "。观察它与下一环节的关系。")[:100]}
             for index, (row, (x, y)) in enumerate(zip(rows, positions), 1)]
    edges = [{"id": f"edge-{index}", "from": left["id"], "to": right["id"]}
             for index, (left, right) in enumerate(zip(nodes, nodes[1:]), 1)]
    return {"kind": "diagram", "nodes": nodes, "edges": edges, "relationship": "按箭头说明各环节如何相互影响。"}, []


def _animated_grid(steps):
    objects, beats = [], []
    for index, step in enumerate(steps):
        left, top = (index % 2) * 456, 12 + (index // 2) * 160
        prefix = f"step-{index + 1}"
        stems = ("card", "number", "title", "explanation")
        card, number, title, explanation = (f"{prefix}-{stem}" for stem in stems)
        objects.extend([
            ordinary_courseware._object(card, "rect", left, top, 440, 148, "surface", visible=False, stroke="accent"),
            ordinary_courseware._object(number, "text", left + 17, top + 21, 32, 31, "accent",
                                        text=f"{index + 1:02d}", fontSize=19, weight="bold", visible=False),
            ordinary_courseware._object(title, "text", left + 64, top + 16, 356, 48, "foreground",
                                        text=step["label"], fontSize=23, weight="bold", visible=False),
            ordinary_courseware._object(explanation, "text", left + 17, top + 74, 403, 60, "muted",
                                        text=step["detail"], fontSize=18, visible=False),
        ])
        beats.append({"id": prefix, "title": step["label"], "explanation": step["detail"],
                      "objectStates": [{"id": entry, "visible": True} for entry in (card, number, title, explanation)]})
    return objects, beats


def _visual(page, chosen):
    rows = page["rows"]
    if chosen == "diagram":
        return _ordered_nodes(rows)
    if chosen == "chart":
        return {"kind": "chart", "chartType": "column", "labels": [row["label"] for row in rows],
                "series": [{"name": page["chartUnit"], "values": [row["value"] for row in rows]}],
                "unit": page["chartUnit"], "basis": "课堂示例，用于观察数值的相对变化。", "illustrative": True}, []
    if chosen == "equation":
        return {"kind": "equation", "expression": page["expression"],
                "terms": [{"symbol": row["label"], "meaning": row["detail"]} for row in rows],
                "example": page["example"]}, []
    if chosen == "scene":
        steps = [{"label": row["label"], "detail": row["detail"]} for row in rows[:4]]
        shapes, beats = _animated_grid(steps)
        return {"kind": "scene", "description": "逐步呈现各环节的概念和关系。", "objects": shapes}, beats
    return {"kind": "comparison", "columns": ["要点", "说明"],
            "rows": [{"label": str(index), "values": [row["label"], row["detail"]]}
                     for index, row in enumerate(rows, 1)]}, []


def _slide(page, design, index):
    page_id = f"page-{index + 1}"
    kind = design["pages"][index]["visual"]
    visual, beats = _visual(page, kind)
    layout = {
        "title": {"box": {"left": 52, "top": 28, "width": 896, "height": 60}, "fontSize": 38},
        "takeaway": {"box": {"left": 52, "top": 94, "width": 896, "height": 66}, "fontSize": 22},
        "visual": {"left": 52, "top": 171, "width": 896, "height": 342}, "supporting": [],
    }
    composition = "wide"
    if kind in {"chart", "equation"}:
        composition = "centerpiece"
        layout["visual"].update(top=100, height=333)
        layout["takeaway"]["box"].update(top=449, height=69)
    check = page.get("check")
    role = ("practice" if check else "opening" if index == 0 else "closing" if index == len(design["pages"]) - 1
            else "worked-example" if kind in {"equation", "chart"} else "explanation")
    studio = {"theme": ordinary_courseware.THEME, "assets": [], "page": {
        "schema": "courseware-page-v2", "id": page_id, "title": page["title"],
        "objective": design["objective"], "takeaway": page["takeaway"], "composition": composition,
        "role": role,
        "speakerNotes": page["notes"], "durationSeconds": 90, "visual": visual, "beats": beats, "layout": layout,
    }}
    if check:
        options = [{"id": f"answer-{number}", **option} for number, option in enumerate(check["options"])]
        studio["page"]["check"] = {"question": check["question"], "options": options,
                                   "correctOptionId": options[check["correct"]]["id"]}
    return {"id": page_id, "type": "slide", "title": page["title"], "order": index,
            "outline": {"id": page_id, "type": "slide", "title": page["title"], "order": index},
            "content": {"studio": studio}}


def _verify_slide_render(slide):
    from .jobs import PermanentJobError, RuntimeJobError

    origin = os.getenv("AISECEDU_TEACHING_WORKSHOP_INSPECTOR_URL", "").rstrip("/")
    secret = config.AGENT_RUNTIME_SERVICE_SECRET
    if not origin or not secret:
        raise RuntimeJobError("课件的浏览器校验服务尚未接入，请稍后重试。", category="service")
    studio = slide["content"]["studio"]
    wire = json.dumps(studio, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
    try:
        with requests.Session() as client:
            client.trust_env = False
            response = client.post(origin + "/inspect", data=wire, headers={
                "Content-Type": "application/json",
                "X-AISecEdu-Service-Token": secret,
            }, timeout=(5, 85), allow_redirects=False)
            response.raise_for_status()
            inspected = response.json()
    except (requests.RequestException, ValueError):
        raise RuntimeJobError("浏览器校验未完成，重新执行时会沿用已生成内容。", category="service") from None
    evidence = inspected.get("evidence") or {}
    frames = evidence.get("frames")
    if (not isinstance(inspected.get("issues"), list) or not isinstance(frames, list)
            or len(frames) != len(studio["page"]["beats"]) + 1
            or evidence.get("sourceSha256") != hashlib.sha256(wire).hexdigest()
            or any(not isinstance(frame, dict) or frame.get("step") != index - 1
                   or not re.fullmatch(r"[a-f0-9]{64}", frame.get("screenshotSha256") or "")
                   for index, frame in enumerate(frames))):
        raise RuntimeJobError("课件缺少完整的逐帧校验回执。", category="service")
    if inspected["issues"]:
        raise PermanentJobError(f"第 {slide['order'] + 1} 页排版未通过校验，未发布可预览成品。")
    return {"page": slide["id"], "sourceSha256": evidence["sourceSha256"],
            "frames": [{key: frame[key] for key in ("step", "screenshotSha256")} for frame in frames]}


def _cinematic_artifact(root, secret, profile, draft):
    from .jobs import RuntimeJobError

    inspector = os.getenv("AISECEDU_TEACHING_WORKSHOP_INSPECTOR_URL", "").rstrip("/")
    inspector_secret = config.AGENT_RUNTIME_SERVICE_SECRET
    if not inspector or not inspector_secret:
        raise RuntimeJobError("三维演示的浏览器校验服务尚未接入。", category="service")
    harness_headers = {"Authorization": f"Bearer {secret}"}
    try:
        with requests.Session() as client:
            client.trust_env = False

            def harness(operation, body):
                response = client.post(f"{root}/v1/cinematic-{operation}", json=body, headers=harness_headers,
                                       timeout=(5, 35), allow_redirects=False)
                if response.status_code == 422:
                    raise RuntimeJobError("三维模型或播放证据未通过校验，尚未生成可预览成品。", category="quality")
                response.raise_for_status()
                return response.json()

            compiled = harness("compile", {"profile": profile, "copy": draft})
            scene_wire = compiled["sceneWire"]
            response = client.post(inspector + "/inspect-cinematic", data=scene_wire.encode("utf-8"), headers={
                "Content-Type": "application/json",
                "X-AISecEdu-Service-Token": inspector_secret,
            }, timeout=(5, 155), allow_redirects=False)
            response.raise_for_status()
            receipt = harness("proof", {"sceneWire": scene_wire, "receipt": response.json()})
            checked = receipt["evidence"]
            if receipt["issues"]:
                codes = list(dict.fromkeys(item["code"] for item in receipt["issues"]))[:4]
                raise RuntimeJobError("三维镜头未通过浏览器校验（" + "、".join(codes) + "）。", category="quality")
    except (requests.RequestException, KeyError, ValueError, TypeError):
        raise RuntimeJobError("三维演示的浏览器校验没有完成，可以重新执行任务。", category="service") from None
    evidence = {key: compiled[key] for key in ("runtime", "geometrySha256")}
    if compiled.get("referenceGeometrySha256"):
        evidence["referenceGeometrySha256"] = compiled["referenceGeometrySha256"]
    evidence.update({key: checked[key] for key in ("mode", "sourceSha256", "controls")})
    evidence["frames"] = [{key: frame[key] for key in ("at", "width", "screenshotSha256", "canvasSha256")}
                          for frame in checked["frames"]]
    title = compiled["title"]
    return {"id": "cinematic-main", "type": "simulation", "title": title, "order": 0,
            "outline": {"id": "cinematic-main", "type": "simulation", "title": title, "order": 0},
            "content": {"height": 720, "html": compiled["html"], "widgetType": "visualization3d",
                        "renderingMode": "cinematic-v1", "cinematicProfile": profile, "cinematicDraft": draft}}, evidence


def _simulation_html(data):
    document = json.dumps(data, ensure_ascii=False).replace("<", "\\u003c")
    return SIMULATION_TEMPLATE.replace("__TEACHING_DATA__", document, 1)


def _simulation_artifact(data):
    return {
        "id": "simulation-main", "type": "simulation", "title": data["title"], "order": 0,
        "outline": {"id": "simulation-main", "type": "simulation", "title": data["title"], "order": 0},
        "content": {"height": 640, "html": _simulation_html(data), "widgetType": "teaching-workshop",
                    "widgetConfig": data},
    }


def is_simulation(content):
    return isinstance(content, dict) and content.get(PIN) == CONTRACT and content.get("artifactType") == "simulation"


def revise_simulation(job, revision):
    from .jobs import PermanentJobError, heartbeat

    root, secret, model = teacher_dsh_chat._connection()
    original = revision.content
    if revision.source_refs or not is_simulation(original):
        raise PermanentJobError("这份模拟没有可继续修改的创作模型。")
    design = original["coursewareDesign"]
    current = original["lesson"]["artifacts"][0]["content"]
    instruction = ordinary_courseware.brief(job.payload["instruction"])[1]
    if current.get("renderingMode") == "cinematic-v1":
        previous = original["lesson"]
        body = {"phase": "cinematic", "kind": "cinematic", "profile": current["cinematicProfile"],
                "brief": f"当前演示为《{previous['title']}》，修改要求：{instruction}",
                "answers": [], "round": 2, "pageCount": 0, "plan": design,
                "previous": current["cinematicDraft"]}
        job = heartbeat(job, stage="authoring", progress=38, message="正在修改三维讲解并重新核验镜头")
        result, usage = _turn(root, secret, model, body)
        artifact, evidence = _cinematic_artifact(root, secret, body["profile"], result["cinematic"])
        lesson = {**previous, "title": artifact["title"], "artifacts": [artifact]}
        return {**original, "lesson": lesson}, usage, [evidence]
    current = current["widgetConfig"]
    prompt = (f"当前模拟：{current['title']}。调节 {current['parameter']}，观察 {current['measure']}。"
              f"{current['modelNote']}。教师修改要求：{instruction}。保留没有要求修改的教学机制，交付完整的新版本。")
    body = intake(prompt)
    body.update(phase="simulation", kind=original.get("teachingWorkshopKind", "simulation"), plan=design)
    job = heartbeat(job, stage="authoring", progress=38, message="正在修改模拟的输入、可见反馈和课堂检测")
    submitted, usage = _turn(root, secret, model, body)
    updated = submitted["simulation"]
    return {**original, "lesson": {**original["lesson"], "title": updated["title"],
                                   "description": updated["objective"], "artifacts": [_simulation_artifact(updated)]}}, usage, []


def invoke(job, payload):
    from .jobs import PermanentJobError, RuntimeJobError, heartbeat

    root, secret, model = teacher_dsh_chat._connection()
    body = payload[PIN]
    expected = intake(payload["prompt"], (payload.get("context") or {}).get("questionReply"))
    if "requiredVisuals" not in body:
        expected.pop("requiredVisuals", None)
    if not model or body != expected:
        raise PermanentJobError("任务要求已变化，请重新发起教学创作。")
    checkpoint = (job.result or {}).get("_workshop")
    if checkpoint and checkpoint.get("input") != body:
        raise PermanentJobError("任务恢复时发现教学要求与已核验内容不一致。")
    plan = checkpoint["plan"] if checkpoint else None
    usage = dict(checkpoint["usage"]) if checkpoint else {}
    parts = list(checkpoint["parts"]) if checkpoint else []
    if not plan:
        job = heartbeat(job, stage="understanding", progress=18, message="理解教学目标与学生要完成的操作")
        result, usage = _turn(root, secret, model, body)
        if result.get("questions"):
            return {"answer": "我需要确认一个会影响成品的选择。", "executionMode": "ask",
                    "questions": result["questions"]}, usage
        plan = result.get("plan")
        if not plan:
            raise PermanentJobError("未能形成可执行的教学设计，请补充细节后重试。")
    stage = {"deck": "deck-page", "cinematic": "cinematic"}.get(body["kind"], "simulation")
    total = len(plan["pages"]) if stage == "deck-page" else 1
    while len(parts) < total:
        offset = len(parts)
        calls = [{**body, "phase": stage, "plan": plan, **({"page": i} if stage == "deck-page" else {})}
                 for i in range(offset, min(offset + 3, total))]
        job = heartbeat(job, stage="authoring", progress=32 + 48 * offset // total,
                        message=f"正在制作课件（{offset}/{total} 页已完成）" if stage == "deck-page" else "正在实现可操作的模拟和课堂检测")
        with ThreadPoolExecutor(max_workers=3) as pool:
            responses = list(pool.map(lambda request: _turn(root, secret, model, request), calls))
        for submission, counters in responses:
            parts.append(submission["page" if stage == "deck-page" else stage])
            for key, count in counters.items():
                if type(count) is int:
                    usage[key] = usage.get(key, 0) + count
        job = heartbeat(job, stage="authoring", progress=32 + 48 * len(parts) // total,
                        message=f"已完成 {len(parts)}/{total} 项内容")
        job.result = {**(job.result or {}), "_workshop": {"input": body, "plan": plan, "parts": parts, "usage": usage}}
        from CTFd.models import db
        db.session.commit()
    job = heartbeat(job, stage="validating", progress=88, message="校验播放结构、内容与成品版本")
    artifact_type = "slide-deck" if stage == "deck-page" else "simulation"
    evidence = []
    if stage == "deck-page":
        slides = [_slide(page, plan, index) for index, page in enumerate(parts)]
        artifacts = ordinary_courseware._compile_slides(root, secret, slides)
        job = heartbeat(job, stage="render-review", progress=91, message="正在浏览器中逐页检查播放画面")
        with ThreadPoolExecutor(max_workers=2) as pool:
            for offset in range(0, len(artifacts), 4):
                job = heartbeat(job, stage="render-review", progress=91 + 7 * offset // len(artifacts),
                                message=f"已校验 {offset}/{len(artifacts)} 页的播放画面")
                evidence.extend(pool.map(_verify_slide_render, artifacts[offset:offset + 4]))
        title = plan["title"]
    elif stage == "cinematic":
        job = heartbeat(job, stage="render-review", progress=91, message="正在校验三维镜头与播放操作")
        try:
            artifact, check = _cinematic_artifact(root, secret, body["profile"], parts[0])
        except RuntimeJobError as exc:
            if exc.category == "quality":
                # A render or contract failure needs a fresh scene on retry.
                from CTFd.models import db

                job.result = {**job.result, "_workshop": {**job.result["_workshop"], "parts": []}}
                db.session.commit()
            raise
        artifacts, evidence, title = [artifact], [check], artifact["title"]
    else:
        sim_artifact = _simulation_artifact(parts[0])
        sim_validation = validate_simulation_html(sim_artifact["content"]["html"])
        if not sim_validation["verified"]:
            raise RuntimeJobError("生成的教学模拟未通过 HTML 与脚本完整性校验。", category="quality")
        artifacts = [sim_artifact]
        title = parts[0]["title"]
    auto_validation = auto_validation_for_artifact(
        artifact_type,
        {"lesson": {"title": title, "artifacts": artifacts}},
        render_evidence=evidence,
    )
    return {"answer": "成品已生成，可以打开预览和继续修改。", "executionMode": "execute",
            "workshopArtifact": {"type": artifact_type, "title": title, "objective": plan["objective"],
                                 "artifacts": artifacts, "design": plan, "kind": body["kind"],
                                 "renderEvidence": evidence, "autoValidation": auto_validation}}, usage


SIMULATION_TEMPLATE = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<style>
*{box-sizing:border-box}body{margin:0;background:#edf2f8;color:#17243a;font:16px/1.58 system-ui,sans-serif}
main{max-width:980px;margin:auto;padding:24px}h1,h2,p{margin:0}h1{font-size:27px;line-height:1.22}h2{font-size:17px}
header p,.muted{color:#53657b}header p{margin-top:6px}.grid{display:grid;grid-template-columns:1fr 1fr;gap:14px;margin:17px 0}
section{border:1px solid #ced9e6;background:white;padding:16px;border-radius:12px;min-width:0}
.readout{color:#214d9a;font-size:25px;font-weight:690}.bar{height:12px;margin:11px 0;background:#e5edf8;border-radius:6px;overflow:hidden}
#meter{height:100%;background:#2b64bf;width:0;transition:width .22s ease}input{width:100%;accent-color:#285dac}
.visual{margin:8px 0;background:#f4f7fc;border:1px solid #dbe5f2;border-radius:12px;width:100%;height:145px}
.visual line{stroke:#a7bad2;stroke-width:2}.visual path{stroke:#2b64bf;stroke-width:3;fill:none}
.visual circle{fill:#2b64bf}#pendulum line{stroke:#315882;stroke-width:3}
button{font:inherit;padding:6px 10px;background:#fff;border:1px solid #9db0c6;color:#193a63;border-radius:6px;cursor:pointer}
button:hover,button[aria-pressed=true]{background:#eaf2ff}button:focus-visible,input:focus-visible{outline:2px solid #2458a6;outline-offset:2px}
.row{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-top:10px}.row output{margin-left:auto}
#effects,#feedback,#comparison{margin-top:8px}.check h2{margin-bottom:3px}footer{margin-top:12px;font-size:13px;color:#53657b}
@media(max-width:620px){main{padding:14px}.grid{grid-template-columns:1fr}}@media(prefers-reduced-motion:reduce){*{transition:none!important}}
</style></head><body><main>
<header><h1 id="title"></h1><p id="objective"></p></header><div class="grid">
<section><h2><label for="setting" id="parameter"></label></h2><output class="readout" id="param-value" for="setting"></output>
<input id="setting" type="range" min="0" step="1" value="0">
<div class="row"><button type="button" id="previous">上一步</button><button type="button" id="next">下一步</button>
<button type="button" id="reset">重置</button><output id="position" for="setting"></output></div>
<p class="muted" id="observation"></p><div class="row"><button type="button" id="remember" aria-pressed="false">标记为基准</button></div></section>
<section><h2 id="measure"></h2><p class="readout" id="measurement"></p><div class="bar" aria-hidden="true"><div id="meter"></div></div>
<svg class="visual" id="chart" viewBox="0 0 320 160" role="img" aria-label="输入与观测量变化图">
<line x1="24" y1="133" x2="296" y2="133"></line><line x1="24" y1="133" x2="24" y2="16"></line>
<path id="trace"></path><circle id="point" r="6"></circle></svg>
<svg class="visual" id="pendulum" viewBox="0 0 320 160" role="img" aria-label="单摆运动示意" style="display:none">
<line x1="111" y1="17" x2="209" y2="17"></line><g id="swing"><line id="cord" x1="160" y1="19" x2="160" y2="104"></line>
<circle id="bob" cx="160" cy="104" r="10"></circle></g><circle cx="160" cy="19" r="4"></circle></svg>
<button type="button" id="motion" style="display:none" aria-pressed="false">播放摆动</button>
<h2 id="state-title"></h2><p id="effects"></p><p class="muted" id="comparison" aria-live="polite"></p></section></div>
<section class="check"><h2>检验你的判断</h2><p id="question"></p><div class="row" id="choices"></div><p id="feedback" role="status"></p></section>
<footer id="note"></footer></main>
<script type="application/json" id="teaching-data">__TEACHING_DATA__</script>
<script>
const get = id => document.getElementById(id);
const set = (id, value) => { get(id).textContent = value; };
const data = JSON.parse(get('teaching-data').textContent);
const slider = get('setting');
const last = data.states.length - 1;
const peak = Math.max(1, ...data.states.map(state => state.measurement));
let baseline;
let motionStart;
let animation;
slider.max = last;
const fmt = value => new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 3 }).format(value);
const physics = data.visualization === 'pendulum';
const x = i => 24 + 272 * (data.states[i].setting - data.states[0].setting) /
  (data.states[last].setting - data.states[0].setting);
const y = i => 133 - 105 * data.states[i].measurement / peak;
const attr = (id, name, value) => get(id).setAttribute(name, value);
attr('trace', 'd', data.states.map((_, i) => (i ? 'L' : 'M') + x(i) + ' ' + y(i)).join(' '));
function pause() {
  if (animation !== undefined) cancelAnimationFrame(animation);
  animation = undefined;
  motionStart = undefined;
  attr('motion', 'aria-pressed', 'false');
  attr('swing', 'transform', 'rotate(15 160 19)');
  set('motion', '播放摆动');
}
function frame(time) {
  motionStart ??= time;
  const period = Math.max(0.2, data.states[Number(slider.value)].measurement);
  const angle = 15 * Math.cos((time - motionStart) / (1000 * period) * 2 * Math.PI);
  attr('swing', 'transform', 'rotate(' + angle + ' 160 19)');
  animation = requestAnimationFrame(frame);
}
if (physics) {
  get('chart').style.display = 'none';
  get('pendulum').style.display = '';
  get('motion').style.display = '';
  get('motion').addEventListener('click', () => {
    if (animation !== undefined) return pause();
    attr('motion', 'aria-pressed', 'true');
    set('motion', '停止摆动');
    animation = requestAnimationFrame(frame);
  });
}
function update(index) {
  index = Math.max(0, Math.min(last, index));
  slider.value = index;
  const item = data.states[index];
  slider.setAttribute('aria-valuetext', fmt(item.setting) + data.unit);
  set('param-value', fmt(item.setting) + ' ' + data.unit);
  set('measurement', fmt(item.measurement) + ' ' + data.measureUnit);
  set('observation', item.observation);
  set('state-title', item.title);
  set('effects', item.explanation);
  set('position', (index + 1) + '/' + (last + 1));
  set('comparison', baseline == null ? '' : '与基准的变化 ' + fmt(item.measurement - baseline) + ' ' + data.measureUnit);
  get('meter').style.width = (100 * item.measurement / peak) + '%';
  attr('point', 'cx', x(index));
  attr('point', 'cy', y(index));
  const cord = 44 + 66 * item.setting / data.states[last].setting;
  if (physics) {
    attr('cord', 'y2', 19 + cord);
    attr('bob', 'cy', 19 + cord);
    motionStart = undefined;
  }
  get('previous').disabled = index === 0;
  get('next').disabled = index === last;
}
set('title', data.title);
set('objective', data.objective);
set('parameter', data.parameter);
set('measure', data.measure);
set('question', data.question);
set('note', data.modelNote);
slider.addEventListener('input', () => update(Number(slider.value)));
get('previous').addEventListener('click', () => update(Number(slider.value) - 1));
get('next').addEventListener('click', () => update(Number(slider.value) + 1));
get('reset').addEventListener('click', () => {
  if (physics) pause();
  baseline = undefined;
  get('remember').setAttribute('aria-pressed', 'false');
  document.querySelectorAll('#choices button').forEach(button => button.setAttribute('aria-pressed', 'false'));
  set('feedback', '');
  update(0);
});
get('remember').addEventListener('click', () => {
  baseline = data.states[Number(slider.value)].measurement;
  get('remember').setAttribute('aria-pressed', 'true');
  update(Number(slider.value));
});
data.choices.forEach((label, index) => {
  const option = document.createElement('button');
  option.type = 'button';
  option.textContent = label;
  option.setAttribute('aria-pressed', 'false');
  option.addEventListener('click', () => {
    document.querySelectorAll('#choices button').forEach(button => button.setAttribute('aria-pressed', String(option === button)));
    set('feedback', (index === data.correct ? '判断正确。' : '请结合不同输入下的观测再判断。') + data.feedback);
  });
  get('choices').append(option);
});
if (physics) pause();
update(0);
</script></body></html>"""


def _utc_now_iso():
    import datetime as _dt

    return _dt.datetime.now(_dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def extract_playable_html(content, *, scene_index=0):
    if isinstance(content, str):
        stripped = content.strip()
        return stripped if re.search(r"<!doctype\s+html|<html\b", stripped, re.I) else None
    if not isinstance(content, dict):
        return None
    lesson = content.get("lesson")
    if isinstance(lesson, dict) and isinstance(lesson.get("artifacts"), list):
        items = lesson["artifacts"]
        if items:
            ordered = []
            if 0 <= scene_index < len(items):
                ordered.append(items[scene_index])
            ordered.extend(item for idx, item in enumerate(items) if idx != scene_index)
            for item in ordered:
                if not isinstance(item, dict):
                    continue
                inner = item.get("content")
                if isinstance(inner, dict):
                    for key in ("html", "bundleHtml", "documentHtml"):
                        val = inner.get(key)
                        if isinstance(val, str) and val.strip():
                            return val.strip()
    if isinstance(content.get("artifacts"), list):
        items = content["artifacts"]
        if items:
            ordered = []
            if 0 <= scene_index < len(items):
                ordered.append(items[scene_index])
            ordered.extend(item for idx, item in enumerate(items) if idx != scene_index)
            for item in ordered:
                if not isinstance(item, dict):
                    continue
                inner = item.get("content")
                if isinstance(inner, dict):
                    for key in ("html", "bundleHtml", "documentHtml"):
                        val = inner.get(key)
                        if isinstance(val, str) and val.strip():
                            return val.strip()
    for key in ("html", "bundleHtml", "documentHtml"):
        val = content.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    files = content.get("files")
    if isinstance(files, dict):
        if isinstance(files.get("index.html"), str) and files["index.html"].strip():
            return files["index.html"].strip()
        for name, val in files.items():
            if str(name).lower().endswith((".html", ".htm")) and isinstance(val, str) and val.strip():
                return val.strip()
    starter_files = content.get("starterFiles")
    if isinstance(starter_files, list):
        for entry in starter_files:
            if not isinstance(entry, dict):
                continue
            path = str(entry.get("path") or "").lower()
            val = entry.get("content")
            if path.endswith((".html", ".htm")) and isinstance(val, str) and val.strip():
                return val.strip()
    return None


def _find_js_regex_end(code, start_idx):
    n = len(code)
    j = start_idx + 1
    in_class = False
    if j >= n or code[j] in {"\n", "\r", "/", "*"}:
        return -1
    while j < n:
        c = code[j]
        if c == "\\":
            j += 2
            continue
        if c in {"\n", "\r"}:
            return -1
        if c == "[":
            in_class = True
        elif c == "]":
            in_class = False
        elif c == "/" and not in_class:
            k = j + 1
            while k < n and code[k].isalpha():
                k += 1
            return k
        j += 1
    return -1


def _check_js_balanced(code):
    stack = []
    pairs = {"}": "{", ")": "(", "]": "["}
    opening = set(pairs.values())
    i = 0
    n = len(code)
    in_single = False
    in_double = False
    in_template = False
    in_line_comment = False
    in_block_comment = False
    template_expr_depth = []
    last_sig_ch = ""
    prev_sig_ch = ""
    last_word = ""
    regex_prefix_chars = set("([{:;,=!?&|^~+-*%<>\n")
    regex_prefix_words = {"return", "case", "throw", "in", "of", "typeof", "void", "delete", "new", "else", "do"}

    while i < n:
        ch = code[i]
        nxt = code[i + 1] if i + 1 < n else ""
        if in_line_comment:
            if ch == "\n":
                in_line_comment = False
            i += 1
            continue
        if in_block_comment:
            if ch == "*" and nxt == "/":
                in_block_comment = False
                i += 2
                continue
            i += 1
            continue
        if in_single:
            if ch == "\\":
                i += 2
                continue
            if ch == "'":
                in_single = False
                prev_sig_ch, last_sig_ch = last_sig_ch, "'"
                last_word = ""
            elif ch == "\n":
                return False, "单引号字符串未闭合"
            i += 1
            continue
        if in_double:
            if ch == "\\":
                i += 2
                continue
            if ch == '"':
                in_double = False
                prev_sig_ch, last_sig_ch = last_sig_ch, '"'
                last_word = ""
            elif ch == "\n":
                return False, "双引号字符串未闭合"
            i += 1
            continue
        if in_template:
            if ch == "\\":
                i += 2
                continue
            if ch == "`":
                in_template = False
                prev_sig_ch, last_sig_ch = last_sig_ch, "`"
                last_word = ""
                i += 1
                continue
            if ch == "$" and nxt == "{":
                stack.append("{")
                template_expr_depth.append(len(stack))
                in_template = False
                prev_sig_ch, last_sig_ch = last_sig_ch, "{"
                last_word = ""
                i += 2
                continue
            i += 1
            continue
        if ch == "/" and nxt == "/":
            in_line_comment = True
            i += 2
            continue
        if ch == "/" and nxt == "*":
            in_block_comment = True
            i += 2
            continue
        is_postfix_inc_dec = (last_sig_ch == "+" and prev_sig_ch == "+") or (last_sig_ch == "-" and prev_sig_ch == "-")
        if ch == "/" and not is_postfix_inc_dec and (
            not last_sig_ch or last_sig_ch in regex_prefix_chars or last_word in regex_prefix_words
        ):
            regex_end = _find_js_regex_end(code, i)
            if regex_end > i:
                prev_sig_ch, last_sig_ch = last_sig_ch, ")"
                last_word = ""
                i = regex_end
                continue
        if ch == "'":
            in_single = True
            i += 1
            continue
        if ch == '"':
            in_double = True
            i += 1
            continue
        if ch == "`":
            in_template = True
            i += 1
            continue
        if ch in opening:
            stack.append(ch)
            prev_sig_ch, last_sig_ch = last_sig_ch, ch
            last_word = ""
        elif ch in pairs:
            if not stack or stack[-1] != pairs[ch]:
                return False, f"发现未匹配的符号 `{ch}`"
            if ch == "}" and template_expr_depth and template_expr_depth[-1] == len(stack):
                template_expr_depth.pop()
                stack.pop()
                in_template = True
                prev_sig_ch, last_sig_ch = "", ""
                last_word = ""
                i += 1
                continue
            stack.pop()
            prev_sig_ch, last_sig_ch = last_sig_ch, ch
            last_word = ""
        elif ch.isalnum() or ch in {"_", "$"}:
            if last_sig_ch and (last_sig_ch.isalnum() or last_sig_ch in {"_", "$"}):
                last_word += ch
            else:
                last_word = ch
            prev_sig_ch, last_sig_ch = last_sig_ch, ch
        elif not ch.isspace():
            prev_sig_ch, last_sig_ch = last_sig_ch, ch
            last_word = ""
        i += 1

    if in_single or in_double or in_template:
        return False, "脚本存在未闭合的字符串字面量"
    if in_block_comment:
        return False, "脚本存在未闭合的块注释"
    if stack:
        return False, f"脚本存在 {len(stack)} 处未闭合的括号（最后为 `{stack[-1]}`）"
    return True, "脚本括号与字符串配对完整"


def validate_simulation_html(html_text):
    import time as _time

    started = _time.monotonic()
    text = str(html_text or "").strip()
    checks = []

    has_doc = bool(
        text
        and len(text) >= 200
        and re.search(r"<!doctype\s+html|<html\b", text, re.I)
        and re.search(r"</html\s*>", text, re.I)
        and re.search(r"<body\b", text, re.I)
        and re.search(r"</body\s*>", text, re.I)
    )
    checks.append({
        "name": "html_document",
        "label": "HTML 文档完整性",
        "passed": has_doc,
        "detail": f"文档大小 {len(text)} 字符" if has_doc else "缺少完整的 <html>/<body> 闭合结构或内容过短",
    })

    script_matches = list(
        re.finditer(r"<script(?P<attrs>[^>]*)>(?P<body>[\s\S]*?)</script\s*>", text, re.I)
    )
    executable_scripts = []
    external_srcs = []
    for match in script_matches:
        attrs = match.group("attrs") or ""
        body = (match.group("body") or "").strip()
        src_match = re.search(r"""\bsrc\s*=\s*["']([^"']+)["']""", attrs, re.I)
        if src_match:
            external_srcs.append(src_match.group(1).strip())
        type_match = re.search(r"""\btype\s*=\s*["']([^"']+)["']""", attrs, re.I)
        script_type = (type_match.group(1).strip().lower() if type_match else "")
        if script_type in {"application/json", "importmap", "text/plain", "text/template"}:
            continue
        if body:
            executable_scripts.append(body)

    has_script = bool(executable_scripts)
    checks.append({
        "name": "script_presence",
        "label": "交互脚本存在性",
        "passed": has_script,
        "detail": f"检测到 {len(executable_scripts)} 段内联交互脚本" if has_script else "未检测到可执行的内联 <script> 脚本",
    })

    syntax_ok = has_script
    syntax_detail = "未检测到可执行脚本"
    if executable_scripts:
        for idx, script_body in enumerate(executable_scripts, 1):
            ok, msg = _check_js_balanced(script_body)
            if not ok:
                syntax_ok = False
                syntax_detail = f"第 {idx} 段脚本语法异常：{msg}"
                break
        if syntax_ok:
            syntax_detail = f"已核验 {len(executable_scripts)} 段脚本的括号与字符串完整性"
    checks.append({
        "name": "script_syntax",
        "label": "脚本语法与括号配对",
        "passed": syntax_ok,
        "detail": syntax_detail,
    })

    has_visual = bool(re.search(r"<canvas\b|<svg\b|WebGLRenderer|THREE\.|getContext\s*\(", text, re.I))
    has_controls = bool(
        re.search(r"<button\b|<input\b|<select\b|addEventListener\s*\(|onclick\s*=", text, re.I)
    )
    interactive_ok = has_visual and has_controls
    checks.append({
        "name": "interactive_controls",
        "label": "可视化画布与交互控件",
        "passed": interactive_ok,
        "detail": (
            "包含画布/SVG 渲染与可操作控件"
            if interactive_ok
            else ("缺少可视化画布（Canvas/SVG/Three.js）" if not has_visual else "缺少交互控件或事件绑定")
        ),
    })

    duration_ms = max(1, int((_time.monotonic() - started) * 1000))
    verified = all(item["passed"] for item in checks)
    failed_labels = [item["label"] for item in checks if not item["passed"]]
    return {
        "verified": verified,
        "status": "PASS" if verified else "FAIL",
        "checkedAt": _utc_now_iso(),
        "durationMs": duration_ms,
        "externalScripts": external_srcs[:8],
        "summary": (
            "已自动校验 HTML 结构、交互控件与脚本语法"
            if verified
            else "自动校验未通过：" + "、".join(failed_labels)
        ),
        "checks": checks,
    }


def auto_validation_for_artifact(artifact_type, content, *, render_evidence=None, sandbox_report=None):
    import time as _time

    started = _time.monotonic()
    kind = str(artifact_type or "").strip().lower()
    data = content if isinstance(content, dict) else {}

    if kind in {"simulation", "attack-defense-scene", "debate", "learning-flow"}:
        html_doc = extract_playable_html(data)
        if html_doc:
            result = validate_simulation_html(html_doc)
            if render_evidence:
                result["checks"].append({
                    "name": "browser_render",
                    "label": "无头浏览器逐帧校验",
                    "passed": True,
                    "detail": f"已完成 {len(render_evidence)} 项浏览器渲染核验",
                })
                result["summary"] = "已自动校验 HTML 结构、脚本语法与浏览器渲染"
            return result
        has_plan = bool(data.get("outline") or data.get("activities") or data.get("objectives"))
        return {
            "verified": False,
            "status": "UNVERIFIED",
            "checkedAt": _utc_now_iso(),
            "durationMs": max(1, int((_time.monotonic() - started) * 1000)),
            "summary": "当前仅包含结构化方案，尚未生成可交互 HTML 成品" if has_plan else "尚未包含可预览内容",
            "checks": [
                {
                    "name": "playable_html",
                    "label": "可交互 HTML 内容",
                    "passed": False,
                    "detail": "未提取到可运行的 HTML 文档",
                }
            ],
        }

    if kind in {"slide-deck", "interactive-lesson"}:
        lesson = data.get("lesson") if isinstance(data.get("lesson"), dict) else data
        raw_slides = lesson.get("artifacts") if isinstance(lesson.get("artifacts"), list) else data.get("slides")
        slides = [s for s in (raw_slides or []) if isinstance(s, dict)]
        has_slides = len(slides) > 0
        populated = 0
        for slide in slides:
            inner = slide.get("content") if isinstance(slide.get("content"), dict) else slide
            studio_page = (inner.get("studio") or {}).get("page") if isinstance(inner.get("studio"), dict) else None
            if (
                (isinstance(studio_page, dict) and (studio_page.get("title") or studio_page.get("takeaway")))
                or (isinstance(inner.get("elements"), list) and len(inner["elements"]) > 0)
                or (isinstance(inner.get("html"), str) and inner["html"].strip())
                or slide.get("title")
                or slide.get("markdown")
                or slide.get("bullets")
            ):
                populated += 1
        checks = [
            {
                "name": "slide_count",
                "label": "页面数量校验",
                "passed": has_slides,
                "detail": f"共 {len(slides)} 页" if has_slides else "未检测到课件页面",
            },
            {
                "name": "slide_content",
                "label": "页面结构完整性",
                "passed": has_slides and populated == len(slides),
                "detail": f"{populated}/{len(slides)} 页包含有效标题或版面元素",
            },
        ]
        if render_evidence:
            checks.append({
                "name": "browser_render",
                "label": "浏览器排版核验",
                "passed": True,
                "detail": f"已通过 {len(render_evidence)} 页逐帧渲染检查",
            })
        verified = all(c["passed"] for c in checks)
        return {
            "verified": verified,
            "status": "PASS" if verified else "FAIL",
            "checkedAt": _utc_now_iso(),
            "durationMs": max(1, int((_time.monotonic() - started) * 1000)),
            "summary": "已自动校验课件结构与页面完整性" if verified else "课件存在空页或结构缺失",
            "checks": checks,
        }

    if kind in {"quiz", "assessment"}:
        questions = data.get("questions") or data.get("items") or (data.get("assessment") or {}).get("questions") or []
        questions = [q for q in questions if isinstance(q, dict)]
        valid_q = sum(
            1
            for q in questions
            if (q.get("question") or q.get("stem") or q.get("prompt") or q.get("title"))
            and (
                q.get("answer") is not None
                or q.get("correct") is not None
                or q.get("correctOptionId") is not None
                or q.get("referenceAnswer")
                or q.get("options")
            )
        )
        checks = [
            {
                "name": "question_count",
                "label": "题目数量校验",
                "passed": len(questions) > 0,
                "detail": f"共 {len(questions)} 道题" if questions else "未包含有效题目",
            },
            {
                "name": "answer_schema",
                "label": "题干与答案完整性",
                "passed": len(questions) > 0 and valid_q == len(questions),
                "detail": f"{valid_q}/{len(questions)} 道题结构完整",
            },
        ]
        verified = all(c["passed"] for c in checks)
        return {
            "verified": verified,
            "status": "PASS" if verified else "FAIL",
            "checkedAt": _utc_now_iso(),
            "durationMs": max(1, int((_time.monotonic() - started) * 1000)),
            "summary": "已自动校验测验题目与答案结构" if verified else "测验题目缺少题干或答案定义",
            "checks": checks,
        }

    if kind in {"coding", "practice", "ctf-challenge", "question-set"}:
        if isinstance(sandbox_report, dict) and sandbox_report.get("overallStatus"):
            overall = str(sandbox_report.get("overallStatus") or "").upper()
            env_status = str(sandbox_report.get("environmentStatus") or "")
            raw_stages = sandbox_report.get("stages")
            checks = []
            if isinstance(raw_stages, dict):
                for stage_key, stage_val in raw_stages.items():
                    if not isinstance(stage_val, dict):
                        continue
                    st = str(stage_val.get("status") or "").upper()
                    checks.append({
                        "name": str(stage_val.get("stage") or stage_key),
                        "label": str(stage_val.get("stage") or stage_key),
                        "passed": st == "PASS",
                        "detail": str(stage_val.get("message") or st),
                    })
            verified = overall == "PASS"
            status_val = "PASS" if verified else ("WARN" if overall == "ENVIRONMENT_UNAVAILABLE" else "FAIL")
            return {
                "verified": verified,
                "status": status_val,
                "checkedAt": str(sandbox_report.get("verifiedAt") or _utc_now_iso()),
                "durationMs": int(sandbox_report.get("durationMs") or 0),
                "environmentStatus": env_status,
                "summary": (
                    "已自动通过沙箱校验"
                    if verified
                    else f"沙箱校验状态：{overall}"
                ),
                "checks": checks,
            }
        spec = data.get("spec") if isinstance(data.get("spec"), dict) else data
        has_prompt = bool(spec.get("description") or spec.get("prompt") or spec.get("markdown") or spec.get("statement"))
        has_files = bool(spec.get("starterFiles") or spec.get("files") or spec.get("tests") or spec.get("checker"))
        checks = [
            {
                "name": "problem_spec",
                "label": "题面与要求完整性",
                "passed": has_prompt,
                "detail": "包含题面说明" if has_prompt else "缺少题面描述",
            },
            {
                "name": "starter_and_tests",
                "label": "工程文件与评测定义",
                "passed": has_files,
                "detail": "包含代码文件或评测配置" if has_files else "缺少代码或评测文件",
            },
        ]
        verified = all(c["passed"] for c in checks)
        return {
            "verified": verified,
            "status": "PASS" if verified else "FAIL",
            "checkedAt": _utc_now_iso(),
            "durationMs": max(1, int((_time.monotonic() - started) * 1000)),
            "summary": "已自动完成题目静态结构校验" if verified else "题目缺少题面或评测文件",
            "checks": checks,
        }

    has_body = bool(
        data.get("markdown")
        or data.get("sections")
        or data.get("outline")
        or data.get("objectives")
        or data.get("rows")
        or data.get("lesson")
        or data
    )
    return {
        "verified": has_body,
        "status": "PASS" if has_body else "UNVERIFIED",
        "checkedAt": _utc_now_iso(),
        "durationMs": max(1, int((_time.monotonic() - started) * 1000)),
        "summary": "已自动校验结构化内容完整性" if has_body else "产物内容为空",
        "checks": [
            {
                "name": "content_non_empty",
                "label": "内容完整性",
                "passed": has_body,
                "detail": "包含有效教学内容" if has_body else "未检测到结构化内容",
            }
        ],
    }


def _extract_demo_title(prompt, plan_text=None):
    for text in (prompt or "", plan_text or ""):
        quoted = re.search(r"《([^》]{2,80})》", text)
        if quoted:
            return quoted.group(1).strip()[:120]
    first_line = str(prompt or "").strip().splitlines()[0] if str(prompt or "").strip() else ""
    first_line = re.sub(r"^(?:原始需求：|请(?:帮我|给我)?(?:制作|生成|设计|做|创建)(?:一个|一份|一套)?)", "", first_line).strip()
    clause = re.split(r"[，。！？；;\n]", first_line)[0].strip()
    return (clause or "交互式教学演示")[:120]


def admit_interactive_demo(
    prompt,
    *,
    artifact_type="simulation",
    title=None,
    plan_text=None,
    original_prompt=None,
    from_confirmation=False,
    dojo_id=None,
    module_index=None,
):
    clean_prompt = str(prompt or "").strip()[:14000]
    if not clean_prompt:
        raise ValueError("请输入交互演示的主题或设计方案。")
    resolved_type = "attack-defense-scene" if str(artifact_type or "").strip().lower() == "attack-defense-scene" else "simulation"
    resolved_title = str(title or "").strip()[:120] or _extract_demo_title(original_prompt or clean_prompt, plan_text)
    return {
        "contract": DEMO_CONTRACT,
        "artifactType": resolved_type,
        "title": resolved_title,
        "brief": clean_prompt,
        "originalPrompt": str(original_prompt or clean_prompt)[:4000],
        "planText": str(plan_text or "")[:10000] or None,
        "fromConfirmation": bool(from_confirmation),
        "dojoId": dojo_id,
        "moduleIndex": module_index,
    }


_DEMO_SYSTEM_PROMPT = (
    "你是世界顶级的交互式教学可视化与三维/动态演示工程师。"
    "你的任务是根据教师的教学需求或已确认方案，直接生成一个**完整、独立、开箱即玩、零外部依赖崩溃风险**的单文件 HTML5 交互演示页面。"
    "\n核心要求："
    "\n1. 只输出完整 HTML 文档（以 `<!DOCTYPE html>` 开头，以 `</html>` 结束），不要输出多余解释。"
    "\n2. 严禁依赖可能加载失败的外部 CDN 脚本（如需三维立体透视效果，使用原生 HTML5 `<canvas>` 2D/WebGL 或内置 3D 透视投影引擎实现，保证 100% 离线可运行、丝滑 60fps、拖拽旋转/缩放或分镜切换流畅！如果使用了 `<canvas>`，必须自动适配容器尺寸 `ResizeObserver` / `window.resize` 并支持高分屏 `devicePixelRatio`）。"
    "\n3. 界面必须包含："
    "\n   - 顶部紧凑标题栏与播放/暂停、上一步/下一步、重置、时间轴/进度滑块与分镜切换；"
    "\n   - 中央主可视化舞台（动态内存/数据结构/网络攻防/物理过程实时动画 + 清晰中文标注与高亮效果）；"
    "\n   - 右侧或底部交互控制与代码/数据实时联动面板（参数调节、漏洞/安全模式切换、关键代码行高亮与原理解说）；"
    "\n   - 现代专业深色或浅色高对比配色、清晰可读的中文排版（使用系统无衬线+等宽字体，绝不使用外部字体请求）。"
    "\n4. 所有 JavaScript 必须语法严格正确、无未闭合括号/字符串、无未定义变量，页面加载后立即渲染首帧并可直接交互。"
    "\n5. 代码务必精炼高效（控制在约 140–240 行内，结构紧凑、避免冗长样板与重复注释），保证响应迅速且一次性完整输出。"
)


def _extract_html_from_llm_output(raw_text):
    text = str(raw_text or "").strip()
    if not text:
        return ""
    if text.startswith("{"):
        try:
            parsed = json.loads(text)
            if isinstance(parsed, dict) and isinstance(parsed.get("html"), str):
                text = parsed["html"].strip()
        except ValueError:
            pass
    fenced = re.search(r"```(?:html)?\s*([\s\S]*?)```", text, re.I)
    if fenced:
        candidate = fenced.group(1).strip()
        if re.search(r"<!doctype\s+html|<html\b", candidate, re.I):
            text = candidate
    doc_match = re.search(r"(?:<!doctype\s+html[^>]*>\s*)?<html\b[\s\S]*?</html\s*>", text, re.I)
    if doc_match:
        return doc_match.group(0).strip()
    return text


def _call_demo_llm(messages, *, job=None, timeout=(10, 180)):
    from .jobs import JobCanceled, PermanentJobError, RuntimeJobError
    from .stream_bus import (
        FastCancelTriggered,
        force_close_http_response,
        is_fast_job_canceled,
        watch_fast_cancel,
    )

    if job is not None and is_fast_job_canceled(job.id):
        raise JobCanceled("Task cancellation requested")

    api_key = (os.getenv("DEEPSEEK_API_KEY") or os.getenv("DOJO_AI_API_KEY") or getattr(config, "DOJO_AI_API_KEY", None) or "").strip()
    base_url = (os.getenv("DOJO_AI_BASE_URL") or getattr(config, "DOJO_AI_BASE_URL", None) or "https://api.deepseek.com").strip().rstrip("/")
    candidate_models = []
    for raw_model in (
        os.getenv("DOJO_AI_AUTHORING_BUILD_MODEL"),
        getattr(config, "DOJO_AI_AUTHORING_BUILD_MODEL", None),
        os.getenv("DOJO_AI_TUTOR_MODEL"),
        getattr(config, "DOJO_AI_TUTOR_MODEL", None),
        os.getenv("DOJO_AI_SIMULATION_MODEL"),
        getattr(config, "DOJO_AI_SIMULATION_MODEL", None),
        os.getenv("DOJO_AI_COMPLEX_SCENE_MODEL"),
        getattr(config, "DOJO_AI_COMPLEX_SCENE_MODEL", None),
        "deepseek-chat",
    ):
        name = str(raw_model or "").strip()
        if name and name not in candidate_models:
            candidate_models.append(name)

    if api_key and base_url:
        endpoint = f"{base_url}/chat/completions" if base_url.endswith("/v1") else f"{base_url}/v1/chat/completions"
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "Accept": "text/event-stream, application/json",
        }
        last_empty_error = None
        for direct_model in candidate_models[:2]:
            req_body = {
                "model": direct_model,
                "messages": messages,
                "temperature": 0.35,
                "max_tokens": 6144,
                "stream": True,
            }
            try:
                with requests.Session() as session:
                    session.trust_env = False
                    with session.post(endpoint, json=req_body, headers=headers, timeout=timeout, stream=True) as resp:
                        if resp.status_code == 429 or resp.status_code >= 500:
                            raise RuntimeJobError(f"演示生成模型暂时繁忙（HTTP {resp.status_code}）。", category="service")
                        if resp.status_code >= 400:
                            raise PermanentJobError(f"演示生成模型拒绝了请求（HTTP {resp.status_code}）。")
                        ctype = (resp.headers.get("Content-Type") or "").lower()
                        resp.encoding = "utf-8"
                        chunks = []
                        usage = {}
                        actual_model = direct_model
                        with watch_fast_cancel(getattr(job, "id", None), lambda: force_close_http_response(resp)) as canceled:
                            if "text/event-stream" in ctype:
                                for raw_line in resp.iter_lines(decode_unicode=True):
                                    if canceled is not None and canceled.is_set():
                                        raise FastCancelTriggered("Task cancellation requested")
                                    if not raw_line:
                                        continue
                                    line = raw_line.strip()
                                    if not line.startswith("data:"):
                                        continue
                                    data_str = line[5:].strip()
                                    if data_str == "[DONE]":
                                        break
                                    try:
                                        evt = json.loads(data_str)
                                    except ValueError:
                                        continue
                                    if isinstance(evt.get("model"), str) and evt["model"]:
                                        actual_model = evt["model"]
                                    if isinstance(evt.get("usage"), dict):
                                        usage = evt["usage"]
                                    for choice in evt.get("choices") or ():
                                        delta = (choice or {}).get("delta") or {}
                                        piece = delta.get("content")
                                        if isinstance(piece, str) and piece:
                                            chunks.append(piece)
                            else:
                                payload_json = resp.json()
                                actual_model = str(payload_json.get("model") or direct_model)
                                usage = payload_json.get("usage") or {}
                                choices = payload_json.get("choices") or []
                                if choices:
                                    content = ((choices[0] or {}).get("message") or {}).get("content") or ""
                                    chunks.append(str(content))
                        full_text = "".join(chunks).strip()
                        if full_text:
                            return full_text, actual_model, "deepseek-direct", usage
                        last_empty_error = RuntimeJobError("演示生成模型返回了空内容，请重试。", category="quality")
            except FastCancelTriggered:
                raise JobCanceled("Task cancellation requested") from None
            except (requests.Timeout, requests.ConnectionError):
                raise RuntimeJobError("连接演示生成模型超时，正在等待自动重试。", category="service") from None
            except (RuntimeJobError, PermanentJobError, JobCanceled):
                raise
            except (requests.RequestException, ValueError) as exc:
                raise RuntimeJobError(f"调用演示生成模型失败：{exc}", category="service") from None
        if last_empty_error is not None:
            raise last_empty_error

    origin, token, dsh_model = teacher_dsh_chat._connection()
    try:
        status, _, result, json_error = teacher_dsh_chat.stream_dsh_turn(
            origin,
            token,
            json_body={"messages": messages},
            timeout=timeout,
            job=job,
        )
        if status == 429 or status >= 500:
            raise RuntimeJobError("DSH 暂时无法完成交互演示生成。", category="service")
        if status != 200 or json_error or not isinstance(result, dict):
            raise RuntimeJobError("交互演示生成收到无效的 DSH 响应。", category="service")
        text = str(result.get("text") or "").strip()
        if not text:
            raise RuntimeJobError("交互演示生成返回了空内容。", category="quality")
        return text, str(result.get("model") or dsh_model), "official-dsh", result.get("usage") or {}
    except FastCancelTriggered:
        raise JobCanceled("Task cancellation requested") from None
    except (requests.Timeout, requests.ConnectionError):
        raise RuntimeJobError("连接 DSH 生成服务超时。", category="service") from None


def _emit_demo_progress(job, *, stage, step_index, step_total, progress, message, title, artifact_type):
    from .jobs_views import heartbeat

    return heartbeat(
        job,
        stage=stage,
        progress=progress,
        message=message,
        step_index=step_index,
        step_total=step_total,
        artifact_type=artifact_type,
        title=title,
    )


def execute_interactive_demo_turn(job):
    import datetime as _dt
    import time as _time
    from CTFd.models import db
    from ..models import TeachingArtifactRevisions, TeachingArtifacts, TeachingAgentThreads
    from .artifacts import add_card, content_hash
    from .files import persist_agent_deliverables, public_agent_file
    from .jobs import JobCanceled, PermanentJobError, RuntimeJobError
    from .jobs_common import _agent_message_for_job, _job_cancellation_requested, assert_job_lease
    from .jobs_payloads import _record_invocation

    payload = dict(job.payload or {})
    spec = payload.get(DEMO_PIN)
    if not isinstance(spec, dict) or not spec.get("brief"):
        raise PermanentJobError("缺少有效的交互演示生成参数。")

    artifact_type = str(spec.get("artifactType") or "simulation")
    title = str(spec.get("title") or _extract_demo_title(spec.get("brief"), spec.get("planText")))[:240]
    brief = str(spec["brief"]).strip()

    job = _emit_demo_progress(
        job,
        stage="designing",
        step_index=1,
        step_total=4,
        progress=15,
        message="1/4 梳理演示脚本与交互设计",
        title=title,
        artifact_type=artifact_type,
    )

    user_prompt = (
        f"请为以下教学需求生成完整的单文件交互演示 HTML 页面：\n\n"
        f"演示标题：{title}\n"
        f"演示类型：{artifact_type}\n"
        f"详细要求与确认方案：\n{brief}\n\n"
        "请直接输出完整的 `<!DOCTYPE html>...</html>` 代码。"
    )
    messages = [
        {"role": "system", "content": _DEMO_SYSTEM_PROMPT},
        {"role": "user", "content": user_prompt},
    ]

    job = _emit_demo_progress(
        job,
        stage="generating",
        step_index=2,
        step_total=4,
        progress=45,
        message="2/4 生成三维/交互演示页面",
        title=title,
        artifact_type=artifact_type,
    )

    started = _time.monotonic()
    raw_output, actual_model, provider, usage = _call_demo_llm(messages, job=job)
    html_doc = _extract_html_from_llm_output(raw_output)

    job = _emit_demo_progress(
        job,
        stage="validating",
        step_index=3,
        step_total=4,
        progress=80,
        message="3/4 自动校验代码与渲染完整性",
        title=title,
        artifact_type=artifact_type,
    )

    auto_validation = validate_simulation_html(html_doc)
    if not auto_validation["verified"]:
        issues = "；".join(
            f"{item['label']}（{item['detail']}）"
            for item in auto_validation["checks"]
            if not item["passed"]
        )
        job = _emit_demo_progress(
            job,
            stage="repairing",
            step_index=3,
            step_total=4,
            progress=86,
            message="3/4 自动修复演示页面问题并重新校验",
            title=title,
            artifact_type=artifact_type,
        )
        repair_messages = [
            {"role": "system", "content": _DEMO_SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
            {"role": "assistant", "content": html_doc[:12000]},
            {
                "role": "user",
                "content": (
                    f"自动校验发现以下问题：{issues}。\n"
                    "请输出修复后的完整、闭合的 `<!DOCTYPE html>...</html>` 单文件交互演示代码，确保所有标签与脚本括号完整闭合，包含可视化画布与交互按钮。"
                ),
            },
        ]
        repaired_output, actual_model, provider, repair_usage = _call_demo_llm(repair_messages, job=job)
        html_doc = _extract_html_from_llm_output(repaired_output)
        if isinstance(repair_usage, dict):
            merged_usage = dict(usage or {})
            for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
                if isinstance(repair_usage.get(key), int):
                    merged_usage[key] = int(merged_usage.get(key) or 0) + repair_usage[key]
            usage = merged_usage
        auto_validation = validate_simulation_html(html_doc)
        if not auto_validation["verified"]:
            final_issues = "；".join(
                f"{item['label']}（{item['detail']}）"
                for item in auto_validation["checks"]
                if not item["passed"]
            )
            raise RuntimeJobError(
                f"交互演示自动校验未通过：{auto_validation['summary']}"
                + (f"（{final_issues}）" if final_issues else ""),
                category="quality",
            )

    job = assert_job_lease(job)
    if _job_cancellation_requested(job):
        raise JobCanceled("交互演示生成已取消。")

    now_ms = int(_dt.datetime.now(_dt.timezone.utc).timestamp() * 1000)
    artifact_id = "artifact_" + str(job.id).removeprefix("job_")
    existing_artifact = TeachingArtifacts.query.filter_by(id=artifact_id, owner_id=job.owner_id).first()
    if existing_artifact is not None:
        artifact = existing_artifact
        artifact.title = title
        artifact.status = "READY"
        artifact.updated = _dt.datetime.utcnow()
        rev_num = int(artifact.current_revision or 1) + 1
        artifact.current_revision = rev_num
    else:
        rev_num = 1
        artifact = TeachingArtifacts(
            id=artifact_id,
            owner_id=job.owner_id,
            dojo_id=job.dojo_id,
            module_index=job.module_index,
            artifact_type=artifact_type,
            title=title,
            status="READY",
            current_revision=1,
        )
        db.session.add(artifact)
        db.session.flush()

    summary_text = f"《{title}》交互式教学演示已生成并通过自动校验，可直接展开预览或下载独立 HTML 文件。"
    content = {
        "schema": "aisecedu.global-agent.artifact.v1",
        "artifactType": artifact_type,
        "renderer": "interactive-html-v1",
        "interactiveDemo": True,
        "lesson": {
            "id": artifact.id,
            "title": title,
            "description": summary_text,
            "createdAt": now_ms,
            "updatedAt": now_ms,
            "artifacts": [
                {
                    "id": "demo-main",
                    "type": "simulation",
                    "title": title,
                    "order": 0,
                    "outline": {"id": "demo-main", "type": "simulation", "title": title, "order": 0},
                    "content": {
                        "html": html_doc,
                        "format": "html",
                        "height": 680,
                        "widgetType": "interactive-demo",
                    },
                }
            ],
        },
    }

    revision = TeachingArtifactRevisions(
        artifact_id=artifact.id,
        revision=rev_num,
        parent_revision=(rev_num - 1) if rev_num > 1 else None,
        created_by=job.owner_id,
        instruction=brief[:16000],
        content=content,
        content_hash=content_hash(content),
        source_refs=[],
        validation={
            "status": auto_validation["status"],
            "autoValidation": auto_validation,
            "actualModel": actual_model,
            "provider": provider,
            "degraded": False,
        },
    )
    db.session.add(revision)
    db.session.flush()

    try:
        invocation = _record_invocation(
            job,
            {
                "route": "interactive-demo-generator",
                "provider": provider,
                "actual_model": actual_model,
                "required_model": actual_model,
                "request_hash": content_hash({"brief": brief, "title": title}),
                "degraded": False,
            },
            {
                "actualModel": actual_model,
                "modelVersion": f"{provider}:{actual_model}",
                "usage": usage or {},
                "latencyMs": int((_time.monotonic() - started) * 1000),
                "parameters": {"artifactType": artifact_type, "fromConfirmation": bool(spec.get("fromConfirmation"))},
            },
            status="SUCCEEDED",
        )
        invocation.artifact_revision_id = revision.id
    except Exception:
        pass

    stored_files = []
    public_files = []
    try:
        stored_files = persist_agent_deliverables(
            job,
            [{"format": "html", "filename": f"{title}.html", "title": title, "content": html_doc}],
        )
        public_files = [
            pub for item in stored_files if (pub := public_agent_file(item)) is not None
        ]
    except Exception:
        stored_files = []
        public_files = []

    preview_url = f"/pwncollege_api/v1/teaching/artifacts/{artifact.id}/preview?revision={rev_num}"
    download_url = public_files[0]["downloadUrl"] if public_files else None
    binding = {
        "artifactId": artifact.id,
        "revisionId": str(revision.id),
        "revisionNumber": rev_num,
        "artifactType": artifact_type,
        "title": title,
        "previewUrl": preview_url,
        "autoOpenCanvas": False,
        "autoValidation": auto_validation,
    }
    if download_url:
        binding["downloadUrl"] = download_url

    message = _agent_message_for_job(job)
    if message is not None:
        message.content = summary_text
        message.artifact_revision_id = str(revision.id)
        if hasattr(revision, "source_message_id") and revision.source_message_id is None:
            revision.source_message_id = message.id
        message.metadata_json = {
            **(message.metadata_json or {}),
            "pending": False,
            "presentation": "answer",
            "jobId": job.id,
            "jobKind": job.kind,
            "jobStatus": "SUCCEEDED",
            "executionMode": "execute",
            "files": public_files,
            "artifactBindings": [binding],
            "autoOpenCanvas": False,
            "previewUrl": preview_url,
            "autoValidation": auto_validation,
        }
        add_card(
            message,
            card_type="artifact",
            object_type="artifact",
            object_id=artifact.id,
            revision_id=revision.id,
            state={
                "status": "READY",
                "artifactType": artifact_type,
                "title": title,
                "revision": rev_num,
                "previewUrl": preview_url,
                "downloadUrl": download_url,
                "autoValidation": auto_validation,
            },
            actions=["open", "revise", "request-publish"],
        )

    if job.thread_id:
        thread = TeachingAgentThreads.query.filter_by(id=job.thread_id).first()
        if thread is not None:
            thread.active_artifact_id = artifact.id
            thread.active_artifact_revision = rev_num

    db.session.flush()
    _emit_demo_progress(
        job,
        stage="complete",
        step_index=4,
        step_total=4,
        progress=100,
        message="4/4 演示已生成，可直接预览",
        title=title,
        artifact_type=artifact_type,
    )

    return {
        "answer": summary_text,
        "executionMode": "execute",
        "artifactId": artifact.id,
        "revisionId": str(revision.id),
        "revision": rev_num,
        "artifactType": artifact_type,
        "title": title,
        "previewUrl": preview_url,
        "downloadUrl": download_url,
        "autoOpenCanvas": False,
        "autoValidation": auto_validation,
        "files": stored_files,
        "deliverableFiles": public_files,
    }
