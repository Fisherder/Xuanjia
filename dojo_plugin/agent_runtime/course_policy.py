"""Unified course-scope policy, skill/intent dispatcher, and job classification."""

import os
import re

from .teacher_documents import (
    requests_debate_candidates,
    requests_explicit_file_delivery,
    requests_lesson_plan_candidates,
)
from .upstream_turn import ordinary_teaching_course

ACTION_PIN = "approvedOrdinaryAction"
SCOPED_ACTIONS = frozenset({
    "publish-teaching-artifact",
    "publish-question-artifact",
    "prepare-classroom",
    "apply-material-chapters",
})
COURSEWARE_REASON = "teacher_requested_native_courseware"
ROUTES = frozenset({
    "upstream-lesson-plan-candidate",
    "upstream-lesson-plan-materialize",
    "upstream-ordinary-debate-candidate",
    "ordinary-debate-harness",
    "upstream-ordinary-lesson-plan-revise",
})
PLATFORM_WORKER_JOB_KINDS = frozenset({
    "coursework.grade",
    "coding.review",
    "learning.solution_prefetch",
    "learning.tutor.stream",
    "learning.guide.stream",
    "rainier.submit",
    "artifact.sandbox_verify",
    "learning.authoring",
})
VALID_SOURCE_REF_TYPES = frozenset({"material", "library-item"})

SKILL_PIPELINE_MAP = {
    "slide-deck": ("ordinary_courseware", "teaching:jobs", "slide-deck"),
    "interactive-lesson": ("ordinary_courseware", "teaching:jobs", "interactive-lesson"),
    "teaching-slide-deck": ("ordinary_courseware", "teaching:jobs", "slide-deck"),
    "课件": ("ordinary_courseware", "teaching:jobs", "slide-deck"),
    "simulation": ("teaching_workshop", "teaching:jobs", "simulation"),
    "attack-defense-scene": ("teaching_workshop", "teaching:jobs", "attack-defense-scene"),
    "cyber-lab-simulation": ("teaching_workshop", "teaching:jobs", "simulation"),
    "interactive-demo": ("teaching_workshop", "teaching:jobs", "simulation"),
    "3d-demo": ("teaching_workshop", "teaching:jobs", "simulation"),
    "仿真演示": ("teaching_workshop", "teaching:jobs", "simulation"),
    "互动演示": ("teaching_workshop", "teaching:jobs", "simulation"),
    "三维演示": ("teaching_workshop", "teaching:jobs", "simulation"),
    "process-inquiry": ("teaching_workshop", "teaching:jobs", "learning-flow"),
    "learning-flow": ("teaching_workshop", "teaching:jobs", "learning-flow"),
    "探究学习": ("teaching_workshop", "teaching:jobs", "learning-flow"),
    "lesson-plan": ("ordinary_courseware", "teaching:jobs", "lesson-plan"),
    "教案": ("ordinary_courseware", "teaching:jobs", "lesson-plan"),
    "debate": ("ordinary_courseware", "teaching:jobs", "debate"),
    "课堂辩论": ("ordinary_courseware", "teaching:jobs", "debate"),
    "quiz": ("coursework", "coursework", "quiz"),
    "assessment": ("coursework", "coursework", "assessment"),
    "retrieval-practice-generator": ("coursework", "coursework", "quiz"),
    "测验": ("coursework", "coursework", "quiz"),
    "coding": ("teaching:authoring", "teaching:authoring", "coding"),
    "编程题": ("teaching:authoring", "teaching:authoring", "coding"),
    "ctf": ("teaching:authoring", "teaching:authoring", "practice"),
    "ctf-challenge": ("teaching:authoring", "teaching:authoring", "practice"),
    "ctf-flag-challenge": ("teaching:authoring", "teaching:authoring", "practice"),
    "practice": ("teaching:authoring", "teaching:authoring", "practice"),
    "question-set": ("teaching:authoring", "teaching:authoring", "question-set"),
    "challenge": ("teaching:authoring", "teaching:authoring", "practice"),
    "靶机题": ("teaching:authoring", "teaching:authoring", "practice"),
    "verify": ("sandbox_verify", "teaching:jobs", "verify"),
    "sandbox-verify": ("sandbox_verify", "teaching:jobs", "verify"),
    "验题": ("sandbox_verify", "teaching:jobs", "verify"),
    "analytics-adapt": ("ordinary_courseware", "teaching:jobs", "auto"),
    "learning-evidence-analysis": ("ordinary_courseware", "teaching:jobs", "auto"),
    "学情改编": ("ordinary_courseware", "teaching:jobs", "auto"),
    "ask": ("ask", "teaching:jobs", "auto"),
    "问答": ("ask", "teaching:jobs", "auto"),
    "grade-sheet": ("grading", "teaching:jobs", "grade-sheet"),
    "grading": ("grading", "teaching:jobs", "grade-sheet"),
    "批改作业": ("grading", "teaching:jobs", "grade-sheet"),
}


class WorkerUnavailable(RuntimeError):
    """The current deployment has no consumer for this task."""


def configured():
    return os.environ.get("AISECEDU_ORDINARY_PROJECTS") == "true"


def enabled(dojo_id):
    return configured() and ordinary_teaching_course(dojo_id)


def creation_subject(prompt):
    command = re.match(
        r"^(?:请(?:你)?\s*)?(?:(?:能不能|可以|我想)\s*)?(?:(?:帮我|给我|为我)\s*)?"
        r"(?:生成|制作|写|设计|做|创建|出|编写)\s*([^，。！？；：:!?;,\n]{0,80})",
        str(prompt or "").strip(),
    )
    return command[1] if command else ""


def names_cinematic_object(subject):
    return bool(
        re.search(r"三维|(?<![a-z0-9])3D(?![a-z0-9])", subject, re.I)
        and not re.search(r"教案|辩论|作业|测验|题库|题组|流程探究|实验工作区|文章|论文|报告|说明书|图纸", subject)
    )


def requested_kind(prompt):
    if not isinstance(prompt, str):
        return None
    prompt = prompt.strip()
    if requests_lesson_plan_candidates(prompt):
        return "lesson-plan"
    if requests_debate_candidates(prompt):
        return "debate"
    subject = creation_subject(prompt)
    if not subject:
        return None
    if re.search(
        r"课件|幻灯片|演示文稿|PPT|三维(?:动画|仿真|演示|模型|场景)|3D\s*(?:动画|仿真|演示|模型|场景)|仿真|动态模拟|模拟演示|动态演示|交互动画|交互演示|互动演示",
        subject,
        re.I,
    ):
        return "slide-deck"
    if requests_explicit_file_delivery(prompt):
        return None
    if names_cinematic_object(subject):
        return "slide-deck"
    if re.search(r"(?:课堂辩论|辩论方案|的辩论|一场辩论)", subject):
        return "debate"
    if "教案" in subject:
        return "lesson-plan"
    return None


DEMO_SKILLS = frozenset({
    "simulation",
    "attack-defense-scene",
    "cyber-lab-simulation",
    "interactive-demo",
    "3d-demo",
    "仿真演示",
    "互动演示",
    "三维演示",
})
DEMO_PROMPT_RE = re.compile(
    r"生成演示|互动演示|交互演示|交互式演示|可交互.{0,8}(?:演示|仿真|动画|模拟)|三维演示|3D\s*演示|二维演示|2D\s*演示|三维仿真|3D\s*仿真|三维动画|3D\s*动画|"
    r"动态模拟|动态演示|模拟演示|仿真演示|交互动画|攻防演示|攻防仿真|可视化演示|互动动画|"
    r"(?:生成|制作|做|写|创建|构建).{0,24}(?:Three\.js|HTML5?|WebGL|Canvas).{0,16}(?:演示|仿真|动画|模拟)",
    re.I,
)
DEMO_PLAN_ONLY_RE = re.compile(
    r"先给(?:一个|个|我)?(?:生成)?方案|先出(?:一个|个)?方案|先列(?:出)?方案|先设计(?:一个|个)?方案|"
    r"先讨论方案|先不要生成|暂不生成|只给方案|只要方案",
    re.I,
)
DEMO_CONFIRMATION_RE = re.compile(
    r"^(?:好的?[，,、\s]*)?(?:可以[，,、\s]*)?(?:就)?(?:按(?:这个|此|上面|上述|该)(?:方案)?(?:执行|生成|做|开始|来)|"
    r"开始(?:生成|执行|制作)?|确认(?:执行|生成|开始)|直接(?:生成|执行)|执行吧|开始吧|就这么(?:做|生成|执行))[。！!~～\s]*$",
    re.I,
)
DEMO_PLAN_CONTEXT_RE = re.compile(
    r"Three\.js|WebGL|HTML5?|Canvas|单文件\s*HTML|三维|(?<![a-z0-9])[23]D(?![a-z0-9])|"
    r"可交互.{0,8}(?:演示|仿真|动画|模拟|课件)|二维.{0,6}(?:演示|仿真|动画|模拟|画布)|"
    r"交互式?演示|互动演示|动态模拟|动态演示|仿真演示|模拟演示|攻防演示|可视化演示|导演演示|分镜|时间轴|交互控件",
    re.I,
)


def is_demo_plan_only(prompt, execution_mode=None):
    if str(execution_mode or "").strip().lower() == "plan":
        return True
    return bool(isinstance(prompt, str) and DEMO_PLAN_ONLY_RE.search(prompt.strip()))


def is_plan_confirmation(prompt):
    if not isinstance(prompt, str):
        return False
    text = prompt.strip()
    if not text or len(text) > 64:
        return False
    return bool(DEMO_CONFIRMATION_RE.fullmatch(text))


def looks_like_demo_plan(text):
    return bool(isinstance(text, str) and DEMO_PLAN_CONTEXT_RE.search(text))


def _normalize_prior_messages(prior_messages):
    normalized = []
    for item in prior_messages or ():
        if isinstance(item, dict):
            role = str(item.get("role") or "").strip().lower()
            content = str(item.get("content") or "").strip()
        elif isinstance(item, (tuple, list)) and len(item) >= 2:
            role = str(item[0] or "").strip().lower()
            content = str(item[1] or "").strip()
        else:
            role = str(getattr(item, "role", "") or "").strip().lower()
            content = str(getattr(item, "content", "") or "").strip()
        if role in {"user", "assistant"} and content:
            normalized.append({"role": role, "content": content})
    return normalized


def prior_demo_plan_context(prior_messages):
    messages = _normalize_prior_messages(prior_messages)
    if not messages:
        return None
    recent_assistant = None
    assistant_idx = -1
    for idx in range(len(messages) - 1, -1, -1):
        if messages[idx]["role"] == "assistant":
            recent_assistant = messages[idx]["content"]
            assistant_idx = idx
            break
    if not recent_assistant:
        return None
    prior_user = ""
    for idx in range(assistant_idx - 1, -1, -1):
        if messages[idx]["role"] == "user":
            prior_user = messages[idx]["content"]
            break
    if not (looks_like_demo_plan(recent_assistant) or looks_like_demo_plan(prior_user)):
        return None
    return {
        "originalPrompt": prior_user[:4000],
        "planText": recent_assistant[:10000],
    }


def _skill_names_from_inputs(prompt, skill=None, skills=None):
    names = []
    slash = _extract_slash_skill(prompt)
    if slash:
        names.append(slash)
    if skill:
        names.append(str(skill).strip().lstrip("/").lower())
    for item in skills or ():
        if isinstance(item, str):
            val = item.strip().lstrip("/").lower()
        elif isinstance(item, dict):
            val = str(item.get("id") or item.get("name") or item.get("slug") or "").strip().lstrip("/").lower()
        else:
            val = ""
        if val:
            names.append(val)
    return names


def detect_interactive_demo_request(
    prompt="",
    *,
    artifact_type=None,
    skill=None,
    skills=None,
    learning_pattern=None,
    execution_mode=None,
    prior_messages=None,
):
    text = str(prompt or "").strip()
    if not text:
        return None
    if str(execution_mode or "").strip().lower() == "plan":
        return None

    if is_plan_confirmation(text):
        plan_ctx = prior_demo_plan_context(prior_messages)
        if plan_ctx is not None:
            combined_parts = []
            if plan_ctx["originalPrompt"]:
                combined_parts.append(f"原始需求：{plan_ctx['originalPrompt']}")
            combined_parts.append(f"已确认的生成方案：\n{plan_ctx['planText']}")
            combined_parts.append(f"教师确认指令：{text}")
            return {
                "matchedBy": "planConfirmation",
                "artifactType": "simulation",
                "prompt": "\n\n".join(combined_parts),
                "originalPrompt": plan_ctx["originalPrompt"],
                "planText": plan_ctx["planText"],
                "fromConfirmation": True,
            }
        return None

    if is_demo_plan_only(text, execution_mode=execution_mode):
        return None

    resolved_type = str(artifact_type or "").strip().lower()
    skill_names = _skill_names_from_inputs(text, skill=skill, skills=skills)
    matched_skill = next((name for name in skill_names if name in DEMO_SKILLS), None)
    if matched_skill is not None:
        target_type = "attack-defense-scene" if matched_skill == "attack-defense-scene" else "simulation"
        clean_prompt = re.sub(r"^\s*/[a-zA-Z0-9_\u4e00-\u9fa5-]{1,48}\s*", "", text).strip() or text
        return {
            "matchedBy": "skill",
            "skill": matched_skill,
            "artifactType": target_type,
            "prompt": clean_prompt,
            "originalPrompt": clean_prompt,
            "planText": None,
            "fromConfirmation": False,
        }

    if resolved_type in {"simulation", "attack-defense-scene"}:
        return {
            "matchedBy": "artifactType",
            "artifactType": resolved_type,
            "prompt": text,
            "originalPrompt": text,
            "planText": None,
            "fromConfirmation": False,
        }

    if (
        DEMO_PROMPT_RE.search(text)
        and not re.search(r"课件|幻灯片|演示文稿|PPT|教案|辩论|批改|成绩单", text, re.I)
    ):
        target_type = "attack-defense-scene" if re.search(r"攻防演示|攻防仿真", text) else "simulation"
        return {
            "matchedBy": "naturalLanguage",
            "artifactType": target_type,
            "prompt": text,
            "originalPrompt": text,
            "planText": None,
            "fromConfirmation": False,
        }

    return None


def _extract_slash_skill(prompt):
    if not isinstance(prompt, str):
        return None
    match = re.match(r"^\s*/([a-zA-Z0-9_\u4e00-\u9fa5-]{1,48})(?:\s|$)", prompt)
    return match.group(1).lower() if match else None


def dispatch_intent(prompt="", *, artifact_type=None, skill=None, learning_pattern=None):
    explicit_skill = str(skill or "").strip().lstrip("/").lower() or _extract_slash_skill(prompt)
    if explicit_skill and explicit_skill in SKILL_PIPELINE_MAP:
        pipeline, queue_name, resolved_type = SKILL_PIPELINE_MAP[explicit_skill]
        return {
            "pipeline": pipeline,
            "queue": queue_name,
            "artifactType": resolved_type,
            "matchedBy": "skill",
            "skill": explicit_skill,
        }
    normalized_pattern = str(learning_pattern or "").strip().lower()
    if normalized_pattern in SKILL_PIPELINE_MAP:
        pipeline, queue_name, resolved_type = SKILL_PIPELINE_MAP[normalized_pattern]
        return {
            "pipeline": pipeline,
            "queue": queue_name,
            "artifactType": resolved_type,
            "matchedBy": "learningPattern",
            "learningPattern": normalized_pattern,
        }
    normalized_type = str(artifact_type or "").strip().lower()
    if normalized_type and normalized_type != "auto" and normalized_type in SKILL_PIPELINE_MAP:
        pipeline, queue_name, resolved_type = SKILL_PIPELINE_MAP[normalized_type]
        return {
            "pipeline": pipeline,
            "queue": queue_name,
            "artifactType": resolved_type,
            "matchedBy": "artifactType",
        }
    text = str(prompt or "").strip()
    kind = requested_kind(text)
    if kind == "slide-deck":
        subject = creation_subject(text)
        is_workshop = bool(re.search(r"三维|3D|仿真|动态模拟|模拟演示|动态演示|交互动画|交互演示|互动演示", subject, re.I))
        return {
            "pipeline": "teaching_workshop" if is_workshop else "ordinary_courseware",
            "queue": "teaching:jobs",
            "artifactType": "simulation" if is_workshop and "课件" not in subject else "slide-deck",
            "matchedBy": "naturalLanguage",
        }
    if kind in {"lesson-plan", "debate"}:
        return {
            "pipeline": "ordinary_courseware",
            "queue": "teaching:jobs",
            "artifactType": kind,
            "matchedBy": "naturalLanguage",
        }
    subject = creation_subject(text) or text
    if re.search(r"流程探究|探究式学习|探究流程", subject, re.I):
        return {
            "pipeline": "teaching_workshop",
            "queue": "teaching:jobs",
            "artifactType": "learning-flow",
            "matchedBy": "naturalLanguage",
            "learningPattern": "process-inquiry",
        }
    if re.search(r"安全编程|编程题|编码题|编码作业|Makefile|strcpy_s", subject, re.I):
        return {
            "pipeline": "teaching:authoring",
            "queue": "teaching:authoring",
            "artifactType": "coding",
            "questionType": "coding",
            "exerciseMode": "CONTAINER",
            "matchedBy": "naturalLanguage",
        }
    if re.search(r"靶机|夺旗|CTF|题库|题组|实训题|实验工作区|漏洞利用", subject, re.I):
        return {
            "pipeline": "teaching:authoring",
            "queue": "teaching:authoring",
            "artifactType": "practice",
            "questionType": "practice",
            "exerciseMode": "CONTAINER",
            "matchedBy": "naturalLanguage",
        }
    if re.search(r"批改|评阅|改作业|成绩单", text, re.I):
        return {
            "pipeline": "grading",
            "queue": "teaching:jobs",
            "artifactType": "grade-sheet",
            "matchedBy": "naturalLanguage",
        }
    if re.search(r"测验|小测|作业|试卷|选择题|判断题", subject, re.I):
        return {
            "pipeline": "coursework",
            "queue": "coursework",
            "artifactType": "quiz",
            "matchedBy": "naturalLanguage",
        }
    return {
        "pipeline": "chat",
        "queue": "teaching:jobs",
        "artifactType": "auto",
        "matchedBy": "default",
    }


def unsupported_creation(prompt, artifact_type=None):
    return False


def classify(kind, payload):
    payload = payload or {}
    if kind == "agent.chat":
        if payload.get("gradingTurn"):
            return "grading-turn"
        if payload.get("interactiveDemo"):
            return "interactive-demo"
        if payload.get("teachingWorkshop"):
            return "workshop"
        if payload.get("ordinaryMaterialQuestion"):
            return "material-question"
        if payload.get("chatBackend") == "upstream" or payload.get("v4UnifiedDispatch"):
            return "upstream-chat"
    if kind == "artifact.revise" and payload.get("teachingWorkshopRevision") is True and payload.get("artifactType") == "simulation":
        return "workshop-revision"
    if kind == "artifact.revise" and (payload.get("selectionAnchor") or payload.get("directCanvasSave")):
        return "canvas-revision"
    if kind in {"agent.command", "agent.command.publish"} and payload.get(ACTION_PIN) in SCOPED_ACTIONS:
        return "approved-action"
    if kind == "artifact.sandbox_verify":
        return "sandbox-verify"
    if kind == "learning.authoring":
        return "learning-authoring"
    if payload.get("artifactType") == "slide-deck" and (
        (kind == "candidate.generate" and payload.get("generationReason") == COURSEWARE_REASON)
        or (kind == "artifact.materialize" and payload.get("ordinaryCourseware"))
    ):
        return "slide-deck"
    if kind == "candidate.generate" and payload.get("v4UnifiedDispatch"):
        return str(payload.get("artifactType") or "unified-candidate")
    if kind == "candidate.generate" and payload.get("ordinaryCandidateModel"):
        if payload.get("artifactType") in {"lesson-plan", "debate"}:
            return payload["artifactType"]
    if kind == "artifact.materialize" and payload.get("artifactType") == "lesson-plan" and payload.get("ordinaryLessonPlan"):
        return "lesson-plan"
    if kind == "artifact.revise" and payload.get("artifactType") == "lesson-plan" and payload.get("ordinaryLessonPlanRevisionModel"):
        return "lesson-plan"
    if kind in {"artifact.materialize", "artifact.revise"} and payload.get("artifactType") == "debate" and payload.get("ordinaryDebate"):
        return "debate"
    if kind == "material.analyze" and payload.get("localExtraction") is True:
        return "material-index"
    if (
        kind == "courseware.quiz.generate"
        and isinstance(payload.get("coursewareQuizRequest"), dict)
        and payload["coursewareQuizRequest"].get("sourceRefs") is not None
    ):
        return "courseware-quiz"
    return None


def _valid_dual_source_refs(source_refs):
    if not isinstance(source_refs, list):
        return False
    for ref in source_refs:
        if (
            not isinstance(ref, dict)
            or ref.get("type") not in VALID_SOURCE_REF_TYPES
            or not isinstance(ref.get("id"), str)
            or not ref["id"].strip()
        ):
            return False
    return True


def require_inputs(payload):
    if payload.get("workspaceId"):
        raise ValueError("课程级共创任务不支持绑定学生个人自习工作区。")
    source_refs = payload.get("sourceRefs")
    if source_refs is not None and source_refs != [] and not _valid_dual_source_refs(source_refs):
        raise ValueError("所选资料引用必须明确指定 material 或 library-item 来源类型。")
    pattern = payload.get("learningPattern")
    if pattern not in (None, "") and not isinstance(pattern, str):
        raise ValueError("学习模式参数格式无效。")


def admit_inputs(kind, payload, dojo_id):
    clean = dict(payload or {})
    project = classify(kind, clean)
    if project and enabled(dojo_id):
        require_inputs(clean)
    return clean


def valid(job):
    payload = job.payload or {}
    project = classify(job.kind, payload)
    if project == "interactive-demo" and configured() and job.thread_id and not job.action_id:
        return job.dojo_id is None or enabled(job.dojo_id)
    return (
        enabled(job.dojo_id)
        and (
            job.thread_id
            or job.kind == "artifact.revise"
            or project in {"material-index", "courseware-quiz", "sandbox-verify", "canvas-revision", "learning-authoring"}
        )
        and bool(job.action_id) == (project == "approved-action")
        and project is not None
    )


def require_consumer(job, teacher_pin):
    if not configured():
        return
    if job.kind in PLATFORM_WORKER_JOB_KINDS:
        return
    payload = job.payload or {}
    if valid(job) or (
        job.kind == "agent.chat"
        and (
            payload.get(teacher_pin)
            or payload.get("gradingTurn")
            or payload.get("interactiveDemo")
            or payload.get("teachingWorkshop")
            or payload.get("chatBackend") == "upstream"
            or payload.get("v4UnifiedDispatch")
            or payload.get("ordinaryMaterialQuestion")
        )
    ):
        return
    raise WorkerUnavailable("开发站当前没有该操作的后台服务，任务未提交。")


def require_approved_action(action, prepared):
    args = action.request_json or {}
    dojo_id = args.get("dojoId")
    if not enabled(dojo_id):
        raise WorkerUnavailable("当前课程未开启共创审批执行服务。")
    if action.action_type == "publish-teaching-artifact":
        artifact = (prepared or {}).get("artifact")
        if (
            artifact is not None
            and type(args.get("moduleIndex")) is int
            and artifact.module_index == args["moduleIndex"]
            and artifact.self_workspace_id is None
            and artifact.artifact_type in {
                "lesson-plan",
                "debate",
                "slide-deck",
                "interactive-lesson",
                "learning-flow",
                "simulation",
                "attack-defense-scene",
                "quiz",
                "assessment",
            }
        ):
            if artifact.artifact_type != "simulation":
                return
            from .artifacts import current_artifact_revision
            from .teaching_workshop import is_simulation

            revision = current_artifact_revision(artifact)
            if revision is not None and (is_simulation(revision.content) or isinstance(revision.content, dict)):
                return
    elif action.action_type == "publish-question-artifact":
        draft = (prepared or {}).get("draft")
        artifact = (prepared or {}).get("artifact")
        if draft is not None and (draft.validation or {}).get("status") == "PASS":
            return
        if artifact is not None and artifact.self_workspace_id is None:
            return
    elif action.action_type == "prepare-classroom":
        artifact = (prepared or {}).get("artifact")
        if artifact is None or artifact.self_workspace_id is None:
            return
    elif action.action_type in {"apply-material-chapters", "sandbox-verify", "artifact.sandbox_verify"}:
        return
    raise WorkerUnavailable("当前审批操作不在该课程已启用的发布或课堂准备范围内。")
