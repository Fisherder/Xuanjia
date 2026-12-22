import datetime
import json
import math
import os
import re

from types import SimpleNamespace

from CTFd.models import Solves, db

from .config import (
    DOJO_AI_API_KEY,
    DOJO_AI_AUTHORING_PLAN_MODEL,
    DOJO_AI_ENABLED,
    DOJO_AI_GRADER_MODEL,
    DOJO_ORDINARY_GRADING_COURSE_IDS,
    DOJO_ORDINARY_GRADING_HARNESS_TOKEN,
    DOJO_ORDINARY_GRADING_HARNESS_URL,
    DOJO_ORDINARY_GRADING_MODE,
)
from .agent_runtime.upstream_turn import (
    invoke_turn,
    ordinary_grading_connection,
    ordinary_teaching_course,
    request_body,
    result_object,
)
from .learning.intelligence import model_json
from .learning.grading import build_open_grade_questions, map_open_grade_rows
from .learning.private_grading import (
    ASSIGNMENT_PROVENANCE_FIELDS, ORDINARY_GRADING_PROOF, grade_with_private_harness,
    ordinary_assignment_grading_proof, selected_private_grading_assignment,
)
from .models import (
    DojoAdmins,
    DojoChallenges,
    DojoUsers,
    Dojos,
    LearningAuditEvents,
    LearningDrafts,
    TeachingArtifacts,
    TeachingAssignmentItems,
    TeachingAssignments,
    TeachingAssignmentSubmissions,
)
from .agent_runtime.scope import ScopeError, dojo_for_user, validate_module
from .learning.student_experience import activity_state, assessment_state
from .coursework_answers import resolve_boolean_answer, resolve_choice_answer
from .coursework_ordinary import (
    LEGACY_ASSIGNMENT_ROUTE, ORDINARY_ASSIGNMENT_ROUTE, ORDINARY_ASSIGNMENT_SOURCE, ORDINARY_DRAFT_ROLE,
    normalize_ordinary_item, ordinary_assignment_turn,
    use_ordinary_assignment,
)
from .coursework_quality import review_generated_assignment
from .courseware_quiz import CoursewareQuizError, generate_courseware_quiz, items_fingerprint, mark_review_stale, validate_source_refs
from .agent_runtime.materials import build_course_material_context
from .authoring_standards import resolve as resolve_standards, prompt as standards_prompt, provenance as standards_provenance


ASSIGNMENT_KINDS = {"HOMEWORK", "QUIZ", "PRACTICE", "LAB", "DEBATE"}
ASSIGNMENT_STATUSES = {"DRAFT", "PUBLISHED", "CLOSED", "ARCHIVED"}
ITEM_TYPES = {
    "CHALLENGE",
    "MULTIPLE_CHOICE",
    "TRUE_FALSE",
    "SHORT_ANSWER",
    "DEBATE",
    "ARTIFACT",
}


def utcnow():
    return datetime.datetime.utcnow()


def parse_datetime(value, *, field="date"):
    if value in {None, ""}:
        return None
    if isinstance(value, datetime.datetime):
        parsed = value
    else:
        text = str(value).strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            parsed = datetime.datetime.fromisoformat(text)
        except ValueError as exc:
            raise ValueError(f"{field} must be an ISO-8601 date") from exc
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    return parsed


def timestamp(value):
    return value.isoformat() + "Z" if value else None


def is_teacher(user, dojo_id):
    return bool(
        user
        and (
            getattr(user, "type", None) == "admin"
            or DojoAdmins.query.filter_by(dojo_id=dojo_id, user_id=user.id).first()
            is not None
        )
    )


def student_dojo(user, dojo_id):
    dojo = dojo_for_user(user, dojo_id, teacher=False)
    if getattr(user, "type", None) == "admin":
        return dojo
    membership = DojoUsers.query.filter_by(dojo_id=dojo.dojo_id, user_id=user.id).first()
    if membership is None:
        raise ScopeError("Course assignment not found")
    return dojo


def assignment_for_teacher(assignment_id, user, *, lock=False):
    query = TeachingAssignments.query.filter_by(id=str(assignment_id))
    if lock:
        query = query.with_for_update()
    assignment = query.first()
    if assignment is None:
        raise ScopeError("Assignment not found")
    dojo_for_user(user, assignment.dojo_id, teacher=True)
    return assignment


def assignment_for_student(assignment_id, user, *, lock=False):
    query = TeachingAssignments.query.filter(
        TeachingAssignments.id == str(assignment_id),
        TeachingAssignments.status.in_(["PUBLISHED", "CLOSED"]),
    )
    if lock:
        query = query.with_for_update()
    assignment = query.first()
    if assignment is None:
        raise ScopeError("Assignment not found")
    student_dojo(user, assignment.dojo_id)
    return assignment


def normalize_kind(value):
    result = str(value or "HOMEWORK").strip().upper().replace("-", "_")
    if result not in ASSIGNMENT_KINDS:
        raise ValueError("Unsupported assignment kind")
    return result


def normalize_item_type(value):
    result = str(value or "SHORT_ANSWER").strip().upper().replace("-", "_")
    if result not in ITEM_TYPES:
        raise ValueError("Unsupported assignment item type")
    return result


def _bounded_text(value, limit, field):
    result = str(value or "").strip()
    if len(result) > limit:
        raise ValueError(f"{field} exceeds {limit} characters")
    return result


def _challenge_link(assignment, item):
    if not item.challenge_id:
        return None
    row = DojoChallenges.query.filter_by(
        dojo_id=assignment.dojo_id,
        challenge_id=item.challenge_id,
    ).first()
    if row is None:
        return None
    return {
        "id": row.challenge_id,
        "name": row.name or row.id,
        "moduleIndex": row.module_index,
        "challengeIndex": row.challenge_index,
        "url": f"/{assignment.dojo.reference_id}/{row.module.id}/{row.id}",
    }


def _item_view(
    assignment,
    item,
    *,
    teacher=False,
    result=None,
    expose_answer=False,
    challenge_solved_at=None,
):
    config = item.config if isinstance(item.config, dict) else {}
    public_config = {
        key: config[key]
        for key in ("choices", "allowMultiple", "placeholder", "minLength", "maxLength")
        if key in config
    }
    if teacher or expose_answer:
        public_config.update(
            {
                key: config[key]
                for key in ("referenceAnswer", "correctAnswer", "keywords", "rubric", "explanation")
                if key in config
            }
        )
    view = {
        "id": item.id,
        "position": item.position,
        "type": item.item_type,
        "title": item.title,
        "prompt": item.prompt,
        "points": float(item.points),
        "required": bool(item.required),
        "challenge": _challenge_link(assignment, item),
        "artifactId": item.artifact_id,
        "config": public_config,
    }
    if teacher:
        view["editConfig"] = dict(config)
        view["challengeId"] = item.challenge_id
    if result is not None:
        view["result"] = result
    if item.item_type == "CHALLENGE":
        view["challengeCompleted"] = challenge_solved_at is not None
        view["challengeSolvedAt"] = timestamp(challenge_solved_at)
    return view


def _submission_status(status, *, submitted):
    if status in {"SUBMITTED", "GRADED"} and not submitted:
        return "IN_PROGRESS"
    return status


def _submission_view(submission, *, include_answers=False, teacher=False, expose_answer=False):
    if submission is None:
        return None
    status = _submission_status(submission.status, submitted=submission.submitted_at is not None)
    normalized_activity = activity_state(status)
    normalized_assessment = assessment_state(
        "READY" if status == "GRADED" else None,
        activity=normalized_activity,
    )
    score_ready = normalized_assessment == "READY"
    grading = submission.grading if isinstance(submission.grading, dict) else {}
    override = grading.get("teacherOverride")
    if not isinstance(override, dict):
        override = {}
    show_item_feedback = score_ready and expose_answer
    show_summary = teacher or show_item_feedback or (score_ready and override.get("explicitFeedback") is True)
    feedback = submission.feedback if show_summary else ""
    result = {
        "id": submission.id,
        "studentId": submission.student_id,
        "studentName": submission.student.name if submission.student else str(submission.student_id),
        "status": status,
        "activityState": normalized_activity,
        "assessmentState": normalized_assessment,
        "objectiveScore": float(submission.objective_score) if teacher or score_ready else 0.0,
        "aiScore": float(submission.ai_score) if teacher or score_ready else 0.0,
        "score": float(submission.total_score) if score_ready else None,
        "maxScore": float(submission.max_score),
        "percent": (
            round(100 * submission.total_score / submission.max_score, 1)
            if score_ready and submission.max_score
            else None
        ),
        "trustScore": float(submission.trust_score) if teacher or score_ready else 1.0,
        "feedback": feedback,
        "submittedAt": timestamp(submission.submitted_at),
        "gradedAt": timestamp(submission.graded_at) if teacher or score_ready else None,
        "started": timestamp(submission.started),
        "updated": timestamp(submission.updated),
    }
    if include_answers:
        result["answers"] = submission.answers or {}
        item_results = submission.item_results or []
        if teacher:
            result["itemResults"] = item_results
            result["grading"] = grading
        else:
            result["itemResults"] = [
                {
                    **{key: row[key] for key in ("itemId", "score", "maxScore", "source", "needsReview") if key in row},
                    "feedback": row.get("feedback", "") if show_item_feedback else "",
                }
                for row in item_results if score_ready and isinstance(row, dict)
            ]
            result["grading"] = {
                "teacherOverride": {key: override[key] for key in ("score", "at") if key in override},
            } if score_ready and override else {}
    return result


def assignment_view(
    assignment,
    *,
    user=None,
    teacher=False,
    include_items=True,
    preloaded_submission=None,
    submission_preloaded=False,
    preloaded_items=None,
    preloaded_dojo=None,
):
    now = utcnow()
    submission = None
    if submission_preloaded:
        submission = preloaded_submission
    elif user is not None and not teacher:
        submission = TeachingAssignmentSubmissions.query.filter_by(
            assignment_id=assignment.id,
            student_id=user.id,
        ).first()
    items_list = list(preloaded_items) if preloaded_items is not None else list(assignment.items)
    dojo_obj = preloaded_dojo if preloaded_dojo is not None else assignment.dojo
    counts = {}
    if teacher:
        has_submitted_at = TeachingAssignmentSubmissions.submitted_at.isnot(None)
        rows = (
            db.session.query(
                TeachingAssignmentSubmissions.status,
                has_submitted_at,
                db.func.count(TeachingAssignmentSubmissions.id),
            )
            .filter_by(assignment_id=assignment.id)
            .group_by(TeachingAssignmentSubmissions.status, has_submitted_at)
            .all()
        )
        for status, submitted, count in rows:
            status = _submission_status(status, submitted=submitted)
            counts[status] = counts.get(status, 0) + int(count)
        roster = DojoUsers.query.filter(
            DojoUsers.dojo_id == assignment.dojo_id,
            DojoUsers.type != "admin",
        ).count()
        started = sum(counts.values())
        counts["TOTAL"] = roster
        counts["NOT_STARTED"] = max(0, roster - started)
    submission_status = (
        _submission_status(submission.status, submitted=submission.submitted_at is not None)
        if submission else None
    )
    settings = assignment.settings if isinstance(assignment.settings, dict) else {}
    answer_policy = str(settings.get("answerPolicy") or "AFTER_SUBMISSION").upper()
    if answer_policy not in {"NEVER", "AFTER_SUBMISSION", "AFTER_DUE", "IMMEDIATE"}:
        answer_policy = "AFTER_SUBMISSION"
    expose_answer = bool(
        teacher
        or answer_policy == "IMMEDIATE"
        or answer_policy == "AFTER_SUBMISSION"
        and submission_status in {"SUBMITTED", "GRADED"}
        or answer_policy == "AFTER_DUE"
        and assignment.due_at is not None
        and assignment.due_at <= now
    )
    submission_view = _submission_view(
        submission, include_answers=True, teacher=teacher, expose_answer=expose_answer,
    )
    result_by_item = {
        str(row["itemId"]): row
        for row in (submission_view["itemResults"] if submission_view else [])
        if isinstance(row, dict) and row.get("itemId")
    }
    description = assignment.description
    if not teacher:
        generation = settings.get("generation")
        generation_prompt = generation.get("prompt") if isinstance(generation, dict) else None
        # Historical generation could use the prompt as the description, but retained only its first 4,000 chars.
        if isinstance(generation_prompt, str) and generation_prompt and (
            description == generation_prompt
            or len(generation_prompt) == 4000 and (description or "").startswith(generation_prompt)
        ):
            description = ""
    view = {
        "id": assignment.id,
        "dojoId": assignment.dojo_id,
        "dojoReferenceId": dojo_obj.reference_id,
        "courseName": dojo_obj.name or dojo_obj.id,
        "moduleIndex": assignment.module_index,
        "title": assignment.title,
        "kind": assignment.kind,
        "status": assignment.status,
        "description": description,
        "instructions": assignment.instructions,
        "settings": settings if teacher else {
            key: settings[key]
            for key in ("allowLate", "allowResubmit", "passPercent", "answerPolicy")
            if key in settings and type(settings[key]) in (str, bool, int, float)
        },
        "answerPolicy": {
            "mode": answer_policy,
            "answersVisible": expose_answer,
            "label": {
                "NEVER": "不公布参考答案",
                "AFTER_SUBMISSION": "提交后公布参考答案",
                "AFTER_DUE": "截止后公布参考答案",
                "IMMEDIATE": "作答后立即反馈",
            }[answer_policy],
        },
        "availableFrom": timestamp(assignment.available_from),
        "dueAt": timestamp(assignment.due_at),
        "publishedAt": timestamp(assignment.published_at),
        "closedAt": timestamp(assignment.closed_at),
        "created": timestamp(assignment.created),
        "updated": timestamp(assignment.updated),
        "maxScore": round(sum(float(item.points) for item in items_list), 2),
        "itemCount": len(items_list),
        "isAvailable": assignment.available_from is None or assignment.available_from <= now,
        "isOverdue": bool(assignment.due_at and assignment.due_at < now),
        "activityState": activity_state(
            submission_status,
            completed=submission_status == "GRADED",
        ),
        "assessmentState": (
            submission_view.get("assessmentState")
            if submission_view
            else "NOT_APPLICABLE"
        ),
        "submission": submission_view,
        "submissionCounts": counts if teacher else None,
    }
    if include_items:
        challenge_ids = [item.challenge_id for item in items_list if item.item_type == "CHALLENGE" and item.challenge_id]
        challenge_solves = {
            row.challenge_id: row.date
            for row in Solves.query.filter(Solves.user_id == user.id, Solves.challenge_id.in_(challenge_ids)).all()
        } if user is not None and not teacher and challenge_ids else {}
        view["items"] = [
            _item_view(
                assignment,
                item,
                teacher=teacher,
                result=result_by_item.get(item.id) if submission_status == "GRADED" else None,
                expose_answer=expose_answer,
                challenge_solved_at=challenge_solves.get(item.challenge_id),
            )
            for item in items_list
        ]
    return view


def batch_student_assignment_views(rows, user):
    if not rows:
        return []
    ids = [r.id for r in rows]
    dids = list({r.dojo_id for r in rows})
    subs = {s.assignment_id: s for s in TeachingAssignmentSubmissions.query.filter(
        TeachingAssignmentSubmissions.student_id == user.id,
        TeachingAssignmentSubmissions.assignment_id.in_(ids),
    ).all()}
    by_aid = {aid: [] for aid in ids}
    for it in TeachingAssignmentItems.query.filter(
        TeachingAssignmentItems.assignment_id.in_(ids)
    ).order_by(TeachingAssignmentItems.position.asc()).all():
        by_aid.setdefault(it.assignment_id, []).append(it)
    dojos = {d.dojo_id: d for d in Dojos.query.filter(Dojos.dojo_id.in_(dids)).all()}
    return [assignment_view(r, user=user, include_items=False, preloaded_submission=subs.get(r.id),
                            submission_preloaded=True, preloaded_items=by_aid.get(r.id, []),
                            preloaded_dojo=dojos.get(r.dojo_id))
            for r in rows]


def validate_item(assignment, raw, position):
    if not isinstance(raw, dict):
        raise ValueError("Assignment items must be objects")
    item_type = normalize_item_type(raw.get("type") or raw.get("itemType"))
    config = dict(raw.get("config")) if isinstance(raw.get("config"), dict) else {}
    linked_draft = None
    if config.get("libraryPracticeDraftId"):
        linked_draft = LearningDrafts.query.filter_by(id=config["libraryPracticeDraftId"], dojo_id=assignment.dojo_id).first()
        if linked_draft is None:
            raise ValueError("配套实践题不属于当前课程。")
    if config.get("libraryArtifactDependency"):
        linked_artifact = TeachingArtifacts.query.filter_by(id=config["libraryArtifactDependency"], dojo_id=assignment.dojo_id).first()
        if linked_artifact is None or str(raw.get("artifactId")) != linked_artifact.id:
            raise ValueError("配套教学内容不属于当前课程或引用不一致。")
    challenge_id = raw.get("challengeId")
    if challenge_id not in {None, ""}:
        try:
            challenge_id = int(challenge_id)
        except (TypeError, ValueError) as exc:
            raise ValueError("challengeId must be an integer") from exc
        if not DojoChallenges.query.filter_by(
            dojo_id=assignment.dojo_id,
            challenge_id=challenge_id,
        ).first():
            raise ValueError("Challenge does not belong to the assignment course")
    elif item_type == "CHALLENGE" and linked_draft is None:
        raise ValueError("Challenge items require challengeId")
    points = float(raw.get("points") or 10)
    if not math.isfinite(points) or points <= 0 or points > 1000:
        raise ValueError("points must be between 0 and 1000")
    choices = config.get("choices")
    if item_type == "MULTIPLE_CHOICE":
        if not isinstance(choices, list) or not 2 <= len(choices) <= 12:
            raise ValueError("Multiple choice items require 2 to 12 choices")
        config["choices"] = [_bounded_text(choice, 1000, "choice") for choice in choices]
        config["correctAnswer"] = resolve_choice_answer(config.get("correctAnswer"), config["choices"])
    if item_type == "TRUE_FALSE":
        config["correctAnswer"] = resolve_boolean_answer(config.get("correctAnswer"))
    return TeachingAssignmentItems(
        assignment_id=assignment.id,
        position=position,
        item_type=item_type,
        title=_bounded_text(raw.get("title") or f"题目 {position + 1}", 240, "item title"),
        prompt=_bounded_text(raw.get("prompt"), 16000, "item prompt"),
        points=points,
        required=bool(raw.get("required", True)),
        challenge_id=challenge_id,
        artifact_id=str(raw.get("artifactId"))[:48] if raw.get("artifactId") else None,
        config=config,
    )


def replace_items(assignment, raw_items):
    if not isinstance(raw_items, list) or not raw_items:
        raise ValueError("At least one assignment item is required")
    if len(raw_items) > 100:
        raise ValueError("An assignment may contain at most 100 items")
    new_items = [validate_item(assignment, raw, position) for position, raw in enumerate(raw_items)]
    assignment.items[:] = []
    db.session.flush()
    assignment.items.extend(new_items)


def create_assignment(user, dojo, body, *, generated=False):
    module_index = validate_module(dojo, body.get("moduleIndex"))
    standards = resolve_standards(course_id=dojo.dojo_id, question_type="quiz" if any(item.get("type") != "CHALLENGE" for item in body.get("items", []) if isinstance(item, dict)) else "practice")
    settings = body.get("settings") if isinstance(body.get("settings"), dict) else {}
    permitted_source_fields = {"generation"} if generated else set()
    if settings.keys() & (ASSIGNMENT_PROVENANCE_FIELDS - permitted_source_fields):
        raise ValueError("作业来源由服务端记录。")
    assignment = TeachingAssignments(
        dojo_id=dojo.dojo_id,
        module_index=module_index,
        owner_id=user.id,
        title=_bounded_text(body.get("title") or "未命名作业", 240, "title"),
        kind=normalize_kind(body.get("kind")),
        description=_bounded_text(body.get("description"), 16000, "description"),
        instructions=_bounded_text(body.get("instructions"), 16000, "instructions"),
        settings={**settings, "authoringStandards": standards},
        available_from=parse_datetime(body.get("availableFrom"), field="availableFrom"),
        due_at=parse_datetime(body.get("dueAt"), field="dueAt"),
    )
    if assignment.available_from and assignment.due_at and assignment.available_from >= assignment.due_at:
        raise ValueError("dueAt must be later than availableFrom")
    db.session.add(assignment)
    db.session.flush()
    generation = settings.get("generation")
    if generated and isinstance(generation, dict) and generation.get("source") == ORDINARY_ASSIGNMENT_SOURCE:
        proof = ordinary_assignment_grading_proof(assignment)
        if proof:
            assignment.settings = {**assignment.settings, ORDINARY_GRADING_PROOF: proof}
    replace_items(assignment, body.get("items") or [])
    db.session.add(
        LearningAuditEvents(
            actor_id=user.id,
            action="assignment.create",
            resource_type="teaching_assignment",
            resource_id=assignment.id,
            outcome="ALLOW",
            details={"dojoId": dojo.dojo_id, "kind": assignment.kind, "itemCount": len(assignment.items)},
        )
    )
    return assignment


def _keyword_seed(prompt):
    words = re.findall(r"[A-Za-z][A-Za-z0-9_.+-]{2,}|[\u4e00-\u9fff]{2,8}", prompt or "")
    ignored = {"请生成", "面向学生", "知识测试", "课程内容", "相关内容", "作业题目"}
    result = []
    for word in words:
        normalized = word.casefold()
        if normalized in ignored or normalized in result:
            continue
        result.append(normalized)
    return result[:8]


def _fallback_generated_items(prompt, count):
    keywords = _keyword_seed(prompt)
    focus = "、".join(keywords[:3]) or "本章节核心概念"
    templates = [
        {
            "type": "SHORT_ANSWER",
            "title": "概念与机制",
            "prompt": f"请解释 {focus} 的核心机制，并说明它在网络安全场景中的影响。",
            "points": 20,
            "config": {
                "keywords": keywords,
                "rubric": "机制准确、影响清楚、至少给出一个安全场景。",
                "placeholder": "用自己的语言说明原理与影响…",
            },
        },
        {
            "type": "SHORT_ANSWER",
            "title": "检测思路",
            "prompt": f"针对 {focus}，设计一个最小、可复核的检测步骤，并说明预期证据。",
            "points": 20,
            "config": {
                "keywords": [*keywords, "证据", "验证"],
                "rubric": "步骤可执行、证据可观察、结论可复核。",
            },
        },
        {
            "type": "SHORT_ANSWER",
            "title": "防御与权衡",
            "prompt": f"为 {focus} 提出防御方案，并分析至少一项实施成本或副作用。",
            "points": 20,
            "config": {
                "keywords": [*keywords, "防御", "成本"],
                "rubric": "措施有效、边界明确、包含工程权衡。",
            },
        },
    ]
    return [
        {
            **templates[index % len(templates)],
            "title": f"{index + 1}. {templates[index % len(templates)]['title']}",
        }
        for index in range(count)
    ]


def _generated_item(raw, position):
    """Normalize untrusted model output into the strict coursework schema."""

    if not isinstance(raw, dict):
        return None
    raw_type = str(raw.get("type") or "SHORT_ANSWER").strip().upper().replace("-", "_")
    item_type = raw_type if raw_type in {"MULTIPLE_CHOICE", "TRUE_FALSE", "SHORT_ANSWER", "DEBATE"} else "SHORT_ANSWER"
    title = str(raw.get("title") or f"题目 {position + 1}").strip()[:240]
    prompt = str(raw.get("prompt") or raw.get("question") or "").strip()[:16000]
    if not prompt:
        return None
    try:
        points = float(raw.get("points") or 20)
    except (TypeError, ValueError):
        points = 20.0
    points = max(1.0, min(1000.0, points if math.isfinite(points) else 20.0))
    config = dict(raw.get("config")) if isinstance(raw.get("config"), dict) else {}
    for key in ("referenceAnswer", "rubric", "explanation", "placeholder"):
        if key in raw and key not in config:
            config[key] = raw[key]
    if "keywords" in raw and "keywords" not in config:
        config["keywords"] = raw["keywords"]
    if item_type == "MULTIPLE_CHOICE":
        choices = config.get("choices") or raw.get("choices")
        choices = [str(choice).strip()[:1000] for choice in choices] if isinstance(choices, list) else []
        choices = [choice for choice in choices if choice][:12]
        if len(choices) < 2:
            item_type = "SHORT_ANSWER"
            config.pop("choices", None)
            config.pop("correctAnswer", None)
        else:
            config["choices"] = choices
            answer = config.get("correctAnswer", raw.get("correctAnswer"))
            config["correctAnswer"] = resolve_choice_answer(answer, choices)
    if item_type == "TRUE_FALSE":
        answer = config.get("correctAnswer", raw.get("correctAnswer"))
        config["correctAnswer"] = resolve_boolean_answer(answer)
    if item_type in {"SHORT_ANSWER", "DEBATE"}:
        keywords = config.get("keywords")
        if not isinstance(keywords, list):
            keywords = []
        config["keywords"] = [str(value).strip()[:240] for value in keywords if str(value).strip()][:30]
        if not config.get("rubric"):
            config["rubric"] = "概念准确、论证清楚，并能结合网络安全场景给出可复核依据。"
    return {
        "type": item_type,
        "title": title or f"题目 {position + 1}",
        "prompt": prompt,
        "points": points,
        "config": config,
    }


def _courseware_model_caller(dojo_id):
    """Select the scoped model caller for courseware quiz generation.

    Uses native ``model_json`` when direct AI credentials are enabled, otherwise
    routes allowed ordinary teaching courses with ``AISECEDU_TEACHER_DSH_TEXT=true``
    through the local DeepSeek Harness ``/v1/turn`` endpoint so copied snapshot
    courses fail closed as ``MODEL_UNAVAILABLE``.
    """
    model_state = {"model": DOJO_AI_AUTHORING_PLAN_MODEL}
    if DOJO_AI_ENABLED and DOJO_AI_API_KEY:
        return model_json, model_state
    base_url = (os.environ.get("HARNESS_INTERNAL_URL") or "").strip()
    secret = os.environ.get("HARNESS_SERVICE_SECRET") or ""
    teacher_dsh_text = (os.environ.get("AISECEDU_TEACHER_DSH_TEXT") or "").strip().lower() == "true"
    if ordinary_teaching_course(dojo_id) and teacher_dsh_text and base_url and secret:
        def call_dsh(system, payload, **kwargs):
            turn = invoke_turn(request_body(system, payload))
            model_state["model"] = turn["model"]
            text = turn["text"].strip()
            try:
                return result_object(text)
            except ValueError:
                match = re.search(r"```(?:json)?\s*([\s\S]*?)\s*```", text, re.IGNORECASE)
                if match:
                    try:
                        parsed = json.loads(match.group(1).strip())
                        if isinstance(parsed, dict):
                            return parsed
                    except ValueError:
                        pass
                start, end = text.find("{"), text.rfind("}")
                if 0 <= start < end:
                    try:
                        parsed = json.loads(text[start:end + 1])
                        if isinstance(parsed, dict):
                            return parsed
                    except ValueError:
                        pass
                return {}
        return call_dsh, model_state
    return model_json, model_state


def _generate_courseware_payload(body, dojo, user, count, kind, pass_percent, standards):
    if user is None:
        raise ScopeError("Courseware generation requires an authenticated teacher")
    dojo_for_user(user, dojo.dojo_id, teacher=True)
    module_index = validate_module(dojo, body.get("moduleIndex"))
    refs = validate_source_refs(body["sourceRefs"])
    if body.get("challengeIds"):
        raise CoursewareQuizError("INVALID_TYPES", "课件模式仅生成知识测验，配套实践题请单独添加。")
    prompt = str(body.get("prompt") or body.get("description") or "").strip()[:12000]
    materials = build_course_material_context(owner_id=user.id, dojo_id=dojo.dojo_id,
                                              prompt=prompt, source_refs=refs, require_complete=True)
    if (
        not (DOJO_AI_ENABLED and DOJO_AI_API_KEY)
        and not (
            (os.environ.get("HARNESS_INTERNAL_URL") or "").strip()
            and (os.environ.get("HARNESS_SERVICE_SECRET") or "")
        )
        and os.environ.get("AISECEDU_ORDINARY_PROJECTS") == "true"
        and ordinary_teaching_course(dojo.dojo_id)
    ):
        from .agent_runtime.jobs import run_courseware_quiz_job

        return run_courseware_quiz_job(body, dojo, user)
    dojo_id = dojo.dojo_id
    course_label = dojo.name or dojo.id
    call_model, model_state = _courseware_model_caller(dojo_id)
    from .learning.ai_cache import in_nested_transaction, release_db_session
    if not in_nested_transaction(db.session):
        release_db_session(db.session, commit=False)
    result = generate_courseware_quiz(
        material_context=materials,
        context={"course": course_label, "moduleIndex": module_index, "difficulty": body.get("difficulty") or "INTERMEDIATE"},
        count=count, prompt=prompt, model=model_state["model"],
        call_model=call_model, normalize_item=_generated_item, review_assignment=review_generated_assignment,
        standards_text=standards_prompt(standards),
        **({"question_types": body["questionTypes"]} if "questionTypes" in body else {}),
    )
    return {
        "title": (result.get("title") or str(body.get("title") or "") or f"{course_label} · 课件测验")[:240],
        "kind": kind, "moduleIndex": module_index,
        "description": result.get("description") or "基于所选课程材料的知识测验。",
        "instructions": result.get("instructions") or "按题目要求作答；单选和判断仅需选择答案，简答按题目评分细则作答。",
        "availableFrom": body.get("availableFrom"), "dueAt": body.get("dueAt"),
        "settings": {
            "allowLate": bool(body.get("allowLate", True)), "allowResubmit": bool(body.get("allowResubmit", True)),
            "passPercent": max(0, min(100, pass_percent)), "authoringStandards": standards,
            "generation": {
                "mode": "COURSEWARE", "model": model_state["model"], "fallback": False,
                "requestedQuestionCount": count, "generatedQuestionCount": len(result["items"]),
                "modelGeneratedQuestionCount": len(result["items"]), "sourceRefs": result["sourceRefs"],
                "qualityReview": result["qualityReview"], "groundingAudit": result["groundingAudit"],
            },
        },
        "items": result["items"],
    }


def assignment_authoring_route(dojo_id, body, *, source_refs=None):
    if "sourceRefs" in body or "questionTypes" in body or any(
        isinstance(ref, dict) and ref.get("type") == "material" for ref in (source_refs or [])
    ):
        return LEGACY_ASSIGNMENT_ROUTE
    try:
        kind = normalize_kind(body.get("kind") or "QUIZ")
    except ValueError:
        return LEGACY_ASSIGNMENT_ROUTE
    if use_ordinary_assignment(dojo_id, kind, body.get("challengeIds")):
        return ORDINARY_ASSIGNMENT_ROUTE
    return LEGACY_ASSIGNMENT_ROUTE


def generate_assignment_payload(body, dojo, *, user=None, authoring_route=None):
    """Generate one assignment draft; explicit materials require reviewed evidence."""

    prompt = str(body.get("prompt") or body.get("description") or "").strip()
    if not prompt:
        raise ValueError("prompt is required")
    raw_question_count = (
        5 if body.get("questionCount") is None else body.get("questionCount")
    )
    try:
        if isinstance(raw_question_count, bool):
            raise ValueError
        count = int(raw_question_count)
        if isinstance(raw_question_count, float) and not raw_question_count.is_integer():
            raise ValueError
        if isinstance(raw_question_count, str) and not raw_question_count.strip().isdigit():
            raise ValueError
    except (TypeError, ValueError) as exc:
        raise ValueError("questionCount must be an integer from 1 to 20") from exc
    if count < 1 or count > 20:
        raise ValueError("questionCount must be an integer from 1 to 20")
    try:
        pass_percent = int(body.get("passPercent") or 60)
    except (TypeError, ValueError):
        pass_percent = 60
    kind = normalize_kind(body.get("kind") or "QUIZ")
    challenge_ids = []
    raw_challenge_ids = body.get("challengeIds") or []
    if not isinstance(raw_challenge_ids, list):
        raise ValueError("challengeIds must be an array")
    for value in raw_challenge_ids:
        try:
            challenge_id = int(value)
        except (TypeError, ValueError):
            continue
        if DojoChallenges.query.filter_by(dojo_id=dojo.dojo_id, challenge_id=challenge_id).first():
            challenge_ids.append(challenge_id)
    standards = resolve_standards(course_id=dojo.dojo_id, question_type="quiz")
    if authoring_route is None:
        authoring_route = assignment_authoring_route(dojo.dojo_id, body)
    if authoring_route not in {LEGACY_ASSIGNMENT_ROUTE, ORDINARY_ASSIGNMENT_ROUTE}:
        raise ValueError("未知的作业生成服务")
    if "sourceRefs" in body:
        if authoring_route == ORDINARY_ASSIGNMENT_ROUTE:
            raise CoursewareQuizError("INVALID_SOURCES", "课件出题不能使用普通作业生成路由。")
        return _generate_courseware_payload(body, dojo, user, count, kind, pass_percent, standards)
    if "questionTypes" in body:
        raise CoursewareQuizError("INVALID_SOURCES", "指定课件题型时必须同时选择 sourceRefs 材料。")
    ordinary = authoring_route == ORDINARY_ASSIGNMENT_ROUTE
    if ordinary and not use_ordinary_assignment(dojo.dojo_id, kind, raw_challenge_ids):
        raise ValueError("当前课程或作业已不符合普通作业生成条件，请重新确认")
    module_index = validate_module(dojo, body.get("moduleIndex")) if ordinary else body.get("moduleIndex")
    generation_prompt = (
        (ORDINARY_DRAFT_ROLE if ordinary else "你是网络安全课程作业设计专家。根据课程上下文生成可直接发布的结构化作业。")
        + "返回 JSON：{title,description,instructions,items:[{type,title,prompt,points,config}]}。"
        "items 的长度必须与输入 questionCount 完全相等；每个数组元素是一道独立题，"
        "不得把多道题合并为一道含多个小问的综合题。"
        "type 只能是 MULTIPLE_CHOICE、TRUE_FALSE、SHORT_ANSWER 或 DEBATE；"
        "选择题 config 必须有 choices、correctAnswer、explanation；判断题必须有 correctAnswer、explanation；"
        "选择题 correctAnswer 必须与正确选项的完整字符串完全一致；判断题 correctAnswer 必须为 JSON 布尔值。"
        "每题 points 必须等于题干各小问和 rubric 各得分点之和，解析必须与正确答案一致。"
        "平台的单选与判断题只支持选择答案，不能要求另交文字理由或为理由单独计分；论证放在解析或简答题。"
        "instructions只写学生如何作答，不包含给生成器的出题规则。明确每个算例的输入、单位和假设，"
        "不要把某种模式或特定平台的条件说成普遍保证；题干、图示、答案和解析必须相互一致。"
        "简答和辩论必须有 referenceAnswer、keywords、rubric。不要输出 Markdown。"
        + "\n\n" + standards_prompt(standards)
    )
    dojo_id = dojo.dojo_id
    course_label = dojo.name or dojo.id
    generation_context = {
        "course": course_label,
        "moduleIndex": module_index,
        "kind": kind,
        "difficulty": body.get("difficulty") or "INTERMEDIATE",
        "questionCount": count,
        "authoringStandards": standards_provenance(standards),
        "prompt": prompt[:12000],
    }
    from .learning.ai_cache import in_nested_transaction, release_db_session
    if not in_nested_transaction(db.session):
        release_db_session(db.session, commit=False)
    draft_model = None
    normalize_item = _generated_item
    if ordinary:
        generated, draft_model = ordinary_assignment_turn(generation_prompt, generation_context)
        for field, limit in (("title", 240), ("description", 16000), ("instructions", 16000)):
            if field in generated and (not isinstance(generated[field], str) or len(generated[field]) > limit):
                raise ValueError("普通作业生成结果包含无效的标题或说明，请重试")

        def normalize_item(raw, index):
            return normalize_ordinary_item(raw, index, _generated_item)
    else:
        try:
            generated = model_json(
                generation_prompt, generation_context, model=DOJO_AI_AUTHORING_PLAN_MODEL,
                thinking=False, temperature=0.25, max_tokens=7000, attempts=2,
            )
        except Exception:
            generated = None
    raw_items = generated.get("items") if isinstance(generated, dict) else None
    normalized = [
        item
        for index, raw in enumerate(raw_items[:count] if isinstance(raw_items, list) else [])
        if (item := normalize_item(raw, index)) is not None
    ]
    model_generated_count = len(normalized)
    if ordinary and (not isinstance(raw_items, list) or len(raw_items) != count or model_generated_count != count):
        raise ValueError(f"普通作业生成结果必须包含 {count} 道有效文字题，请调整要求后重试")
    review_models = []

    def call_review(system, payload, **kwargs):
        system += "\n\n" + standards_prompt(standards)
        if ordinary:
            response, model = ordinary_assignment_turn(system, payload)
            review_models.append(model)
            return response
        return model_json(system, payload, **kwargs)

    quality_review = {"status": "NOT_REVIEWED", "humanReviewed": False}
    if generated is not None and model_generated_count == count:
        reviewed, quality_review = review_generated_assignment(
            {"title": generated.get("title") or "", "description": generated.get("description") or "", "instructions": generated.get("instructions") or "", "items": normalized},
            context={"course": course_label, "moduleIndex": module_index, "prompt": prompt[:12000]},
            model=DOJO_AI_AUTHORING_PLAN_MODEL,
            call_model=call_review,
            normalize_item=normalize_item,
            include_security_examples=not ordinary,
        )
        if ordinary:
            quality_review.update(
                model=review_models[-1], provider="deepseek", source=ORDINARY_ASSIGNMENT_SOURCE, roundModels=review_models,
            )
        generated = {**generated, **reviewed}
        normalized = reviewed["items"]
    if not ordinary and len(normalized) < count:
        fallbacks = _fallback_generated_items(prompt, count)
        normalized.extend(fallbacks[len(normalized):count])
    if len(normalized) != count:
        raise RuntimeError(
            f"Assignment generation produced {len(normalized)} of {count} requested questions"
        )
    challenges = [] if ordinary else (
        DojoChallenges.query.filter(
            DojoChallenges.dojo_id == dojo_id,
            DojoChallenges.challenge_id.in_(challenge_ids or [-1]),
        )
        .order_by(DojoChallenges.module_index, DojoChallenges.challenge_index)
        .all()
    )
    items = [
        {
            "type": "CHALLENGE",
            "title": row.name or row.id,
            "prompt": "完成对应的玄甲隔离实验，并通过真实判题。",
            "challengeId": row.challenge_id,
            "points": 30,
            "config": {},
        }
        for row in challenges
    ]
    items.extend(normalized[:count])
    meta = generated.get("_agentMeta") if not ordinary and isinstance(generated, dict) else None
    generated_title = str((generated or {}).get("title") or "").strip()
    return {
        "title": (generated_title or str(body.get("title") or "").strip() or f"{course_label} · 智能作业")[:240],
        "kind": kind,
        "moduleIndex": module_index,
        "description": str((generated or {}).get("description") or "")[:16000],
        "instructions": str(
            (generated or {}).get("instructions")
            or (
                "按题目要求作答。" if ordinary
                else "按顺序完成题目；实验题以真实 Dojo 判题为准，主观题由受限评分标准智能批改。"
            )
        )[:16000],
        "availableFrom": body.get("availableFrom"),
        "dueAt": body.get("dueAt"),
        "settings": {
            "allowLate": bool(body.get("allowLate", True)),
            "allowResubmit": bool(body.get("allowResubmit", True)),
            "passPercent": max(0, min(100, pass_percent)),
            "authoringStandards": standards,
            "generation": {
                "prompt": prompt[:4000],
                "model": draft_model if ordinary else (meta or {}).get("model"),
                "provider": "deepseek" if ordinary else (meta or {}).get("provider"),
                "fallback": not ordinary and meta is None,
                **({"source": ORDINARY_ASSIGNMENT_SOURCE} if ordinary else {}),
                "requestedQuestionCount": count,
                "generatedQuestionCount": len(normalized),
                "modelGeneratedQuestionCount": model_generated_count,
                "qualityReview": quality_review,
            },
        },
        "items": items,
    }


def publish_assignment(assignment, user):
    if not assignment.items:
        raise ValueError("Cannot publish an empty assignment")
    for item in assignment.items:
        config = item.config or {}
        if config.get("libraryPracticeDraftId"):
            draft = LearningDrafts.query.filter_by(id=config["libraryPracticeDraftId"], dojo_id=assignment.dojo_id).first()
            if draft is None or draft.status != "PUBLISHED" or not draft.published_challenge_id:
                raise ValueError(f"请先检查并发布素材中配套的实践题：{item.title}")
            linked = DojoChallenges.query.filter_by(dojo_id=assignment.dojo_id, challenge_id=draft.published_challenge_id).first()
            if linked is None:
                raise ValueError("配套实践题不属于当前课程，暂不能发布作业。")
            item.challenge_id = linked.challenge_id
        if config.get("libraryArtifactDependency"):
            artifact = TeachingArtifacts.query.filter_by(id=config["libraryArtifactDependency"], dojo_id=assignment.dojo_id).first()
            if artifact is None or artifact.status != "PUBLISHED":
                raise ValueError(f"请先检查并发布素材中配套的教学内容：{item.title}")
    standards = resolve_standards(course_id=assignment.dojo_id, question_type="quiz" if any(item.item_type != "CHALLENGE" for item in assignment.items) else "practice")
    assignment.settings = {**(assignment.settings or {}), "publishedStandards": standards_provenance(standards)}
    assignment.status = "PUBLISHED"
    assignment.published_at = assignment.published_at or utcnow()
    assignment.closed_at = None
    db.session.add(
        LearningAuditEvents(
            actor_id=user.id,
            action="assignment.publish",
            resource_type="teaching_assignment",
            resource_id=assignment.id,
            outcome="ALLOW",
            details={"dojoId": assignment.dojo_id},
        )
    )


def close_assignment(assignment, user):
    if assignment.status != "PUBLISHED":
        raise ValueError("Only a published assignment can be closed")
    assignment.status = "CLOSED"
    assignment.closed_at = utcnow()
    db.session.add(
        LearningAuditEvents(
            actor_id=user.id,
            action="assignment.close",
            resource_type="teaching_assignment",
            resource_id=assignment.id,
            outcome="ALLOW",
            details={"dojoId": assignment.dojo_id},
        )
    )


def delete_assignment(assignment, user):
    if assignment.status != "DRAFT" or TeachingAssignmentSubmissions.query.filter_by(
        assignment_id=assignment.id
    ).count():
        raise ValueError("Only an unused draft assignment can be deleted")
    db.session.add(
        LearningAuditEvents(
            actor_id=user.id,
            action="assignment.delete",
            resource_type="teaching_assignment",
            resource_id=assignment.id,
            outcome="ALLOW",
            details={"dojoId": assignment.dojo_id, "title": assignment.title},
        )
    )
    db.session.delete(assignment)


def update_assignment(assignment, body, user):
    if "expectedUpdated" in body and body["expectedUpdated"] != timestamp(assignment.updated):
        raise ValueError("内容已在其他页面更新，请刷新后再修改，避免覆盖他人的改动。")
    generation = (assignment.settings or {}).get("generation") or {}
    grounded = generation.get("mode") == "COURSEWARE"
    instructions_changed = grounded and any(field in body and body[field] != getattr(assignment, field)
                                           for field in ("title", "description", "instructions"))
    if grounded and isinstance(body.get("settings"), dict) and "generation" in body["settings"]:
        raise ValueError("生成审查记录由服务端维护，不能通过编辑设置替换。")
    if "title" in body:
        title = str(body.get("title") or "").strip()
        if not title or len(title) > 240:
            raise ValueError("title is required and must be at most 240 characters")
        assignment.title = title
    if "kind" in body:
        assignment.kind = normalize_kind(body.get("kind"))
    for field in ("description", "instructions"):
        if field in body:
            value = str(body.get(field) or "")
            if len(value) > 16000:
                raise ValueError(f"{field} exceeds 16000 characters")
            setattr(assignment, field, value)
    if "moduleIndex" in body:
        assignment.module_index = validate_module(assignment.dojo, body.get("moduleIndex"))
    if "availableFrom" in body:
        assignment.available_from = parse_datetime(body.get("availableFrom"), field="availableFrom")
    if "dueAt" in body:
        assignment.due_at = parse_datetime(body.get("dueAt"), field="dueAt")
    if assignment.available_from and assignment.due_at and assignment.available_from >= assignment.due_at:
        raise ValueError("dueAt must be later than availableFrom")
    if "settings" in body:
        changes = body["settings"]
        if not isinstance(changes, dict):
            raise ValueError("settings must be an object")
        settings = assignment.settings if isinstance(assignment.settings, dict) else {}
        if any(key not in settings or changes[key] != settings[key] for key in ASSIGNMENT_PROVENANCE_FIELDS & changes.keys()):
            raise ValueError("作业来源由服务端记录。")
        assignment.settings = {**settings, **changes}
    if "items" in body:
        if TeachingAssignmentSubmissions.query.filter_by(assignment_id=assignment.id).count():
            raise ValueError("Items cannot be replaced after students have started the assignment")
        replace_items(assignment, body.get("items"))
    if grounded and ("items" in body or instructions_changed):
        items = [{"type": item.item_type, "title": item.title, "prompt": item.prompt,
                  "points": float(item.points), "config": item.config} for item in assignment.items]
        if instructions_changed or items_fingerprint(items) != (generation.get("groundingAudit") or {}).get("reviewedItemsSha256"):
            assignment.settings = {**assignment.settings, "generation": mark_review_stale(generation)}
    assignment.updated = utcnow()
    db.session.add(
        LearningAuditEvents(
            actor_id=user.id,
            action="assignment.update",
            resource_type="teaching_assignment",
            resource_id=assignment.id,
            outcome="ALLOW",
            details={"fields": sorted(body.keys())},
        )
    )
    return assignment


def _normalize_answer(value):
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, list):
        normalized = sorted(str(item).strip().casefold() for item in value)
        return normalized if any(normalized) else ""
    return "" if value is None else str(value).strip().casefold()


def _fallback_open_grade(item, answer):
    config = item.config if isinstance(item.config, dict) else {}
    reference = str(config.get("referenceAnswer") or "")
    stored_keywords = config.get("keywords")
    if not isinstance(stored_keywords, (list, dict, str)):
        stored_keywords = []
    keywords = [str(value).strip().casefold() for value in stored_keywords if str(value).strip()]
    answer_text = "" if answer is None else str(answer).strip()
    answer_lower = answer_text.casefold()
    if not answer_text:
        return 0.0, "未作答。", True
    if keywords:
        matched = sum(1 for keyword in keywords if keyword in answer_lower)
        ratio = matched / len(keywords)
        score = float(item.points) * (0.35 + 0.65 * ratio)
        return min(float(item.points), score), f"已覆盖 {matched}/{len(keywords)} 个关键评分点。", True
    if reference:
        reference_tokens = set(re.findall(r"[\w\u4e00-\u9fff]+", reference.casefold()))
        answer_tokens = set(re.findall(r"[\w\u4e00-\u9fff]+", answer_lower))
        overlap = len(reference_tokens & answer_tokens) / max(1, len(reference_tokens))
        score = float(item.points) * min(1.0, 0.25 + overlap)
        return score, "已按参考要点覆盖度完成初步评分。", True
    completeness = min(0.8, len(answer_text) / 240)
    return float(item.points) * completeness, "缺少明确评分要点，当前为完整度初评，建议教师复核。", True


def _ai_open_grades(assignment, items, answers):
    mode = DOJO_ORDINARY_GRADING_MODE
    if not items or mode not in {"", "private-harness", "private-harness-selected"}:
        return {}, None
    if mode:
        selected = mode == "private-harness-selected"
        if selected and not selected_private_grading_assignment(assignment, DOJO_ORDINARY_GRADING_COURSE_IDS):
            return {}, None
        connection = ordinary_grading_connection(
            DOJO_ORDINARY_GRADING_HARNESS_URL, DOJO_ORDINARY_GRADING_HARNESS_TOKEN,
        )
        return grade_with_private_harness(items, answers, connection, ordinary_assignment=selected)
    payload = {
        "questions": build_open_grade_questions(items, answers)
    }
    try:
        result = model_json(
            "你是网络安全课程智能批改器。只能依据题面、参考答案和评分标准评分；不得补造学生行为。"
            "返回 JSON：{grades:[{itemIndex,itemId,score,feedback,confidence}]}。"
            "必须为每道题返回恰好一行，保持输入顺序，并原样复制 itemIndex 与 itemId。"
            "score 必须在 0 到该题 points 之间，"
            "feedback 用中文指出已做到的部分和下一步改进。",
            payload,
            model=DOJO_AI_GRADER_MODEL,
            thinking=True,
            reasoning_effort="medium",
            max_tokens=5000,
            attempts=2,
            response_validator=lambda value: isinstance(value.get("grades"), list)
            and len(value["grades"]) == len(items),
        )
    except Exception:
        result = None
    rows = result.get("grades") if isinstance(result, dict) else None
    if not isinstance(rows, list):
        return {}, None
    by_id = map_open_grade_rows(rows, items)
    return by_id, result.get("_agentMeta") if isinstance(result, dict) else None


def snapshot_open_grade_inputs(assignment, answers):
    answers_copy = dict(answers or {})
    open_items = [
        SimpleNamespace(
            id=i.id, position=i.position, item_type=i.item_type, title=i.title,
            prompt=i.prompt, points=float(i.points),
            config=dict(i.config) if isinstance(i.config, dict) else {},
        )
        for i in assignment.items
        if i.item_type in {"SHORT_ANSWER", "DEBATE"} and _normalize_answer(answers_copy.get(i.id))
    ]
    stub = SimpleNamespace(
        id=assignment.id, dojo_id=assignment.dojo_id,
        settings=dict(assignment.settings) if isinstance(assignment.settings, dict) else {},
    )
    return stub, open_items, answers_copy


def grade_submission(submission, *, grader_id=None, precomputed_ai=None):
    assignment = submission.assignment
    answers = submission.answers or {}
    if precomputed_ai is not None:
        ai_grades, agent_meta = precomputed_ai
    else:
        open_items = [
            item for item in assignment.items
            if item.item_type in {"SHORT_ANSWER", "DEBATE"} and _normalize_answer(answers.get(item.id))
        ]
        ai_grades, agent_meta = _ai_open_grades(assignment, open_items, answers)
    challenge_ids = [item.challenge_id for item in assignment.items if item.challenge_id]
    solved_ids = {
        row.challenge_id
        for row in Solves.query.filter(
            Solves.user_id == submission.student_id,
            Solves.challenge_id.in_(challenge_ids or [-1]),
        ).all()
    }
    item_results = []
    objective_score = 0.0
    ai_score = 0.0
    confidence_values = []
    for item in assignment.items:
        answer = answers.get(item.id)
        score = 0.0
        feedback = ""
        source = "DETERMINISTIC"
        needs_review = False
        if item.item_type == "CHALLENGE":
            solved = item.challenge_id in solved_ids
            score = float(item.points) if solved else 0.0
            feedback = "已通过真实 Dojo 判题。" if solved else "尚未通过对应 Dojo 题目。"
        elif item.item_type in {"MULTIPLE_CHOICE", "TRUE_FALSE"}:
            config = item.config if isinstance(item.config, dict) else {}
            correct = _normalize_answer(config.get("correctAnswer"))
            submitted = _normalize_answer(answer)
            if not correct:
                feedback = "此题缺少有效的正确答案，等待教师复核。"
                needs_review = True
            elif not submitted:
                feedback = "未作答。"
            else:
                is_correct = submitted == correct
                score = float(item.points) if is_correct else 0.0
                feedback = config.get("explanation") or ("回答正确。" if is_correct else "回答不正确，请复习相关知识点。")
        elif item.item_type in {"SHORT_ANSWER", "DEBATE"}:
            ai_grade = ai_grades.get(item.id)
            if not _normalize_answer(answer):
                feedback = "未作答。"
            elif ai_grade:
                source = "AI"
                score = ai_grade["score"]
                feedback = ai_grade["feedback"]
                confidence_values.append(ai_grade["confidence"])
            else:
                score, feedback, needs_review = _fallback_open_grade(item, answer)
                source = "FALLBACK"
                confidence_values.append(0.45)
        elif item.item_type == "ARTIFACT":
            present = bool(answer)
            score = float(item.points) if present else 0.0
            feedback = "已提交产物引用，等待教师复核。" if present else "尚未提交产物。"
            source = "PRESENCE"
            needs_review = present
        score = round(max(0.0, min(float(item.points), float(score))), 2)
        if source == "DETERMINISTIC":
            objective_score += score
        else:
            ai_score += score
        item_results.append(
            {
                "itemId": item.id,
                "score": score,
                "maxScore": float(item.points),
                "feedback": str(feedback)[:4000],
                "source": source,
                "needsReview": needs_review,
            }
        )
    submission.objective_score = round(objective_score, 2)
    submission.ai_score = round(ai_score, 2)
    submission.total_score = round(objective_score + ai_score, 2)
    submission.max_score = round(sum(float(item.points) for item in assignment.items), 2)
    submission.trust_score = round(sum(confidence_values) / len(confidence_values), 3) if confidence_values else 1.0
    submission.item_results = item_results
    submission.feedback = "；".join(
        row["feedback"] for row in item_results if row.get("feedback")
    )[:16000]
    submission.grading = {
        "version": 1,
        "agent": agent_meta or {},
        "sourceOfTruth": ["Solves", "server-side answer keys", "bounded AI rubric"],
    }
    submission.status = "GRADED"
    submission.grader_id = grader_id
    submission.graded_at = utcnow()
    return submission


def grade_submission_by_id(submission_id, *, grader_id=None):
    from .learning.ai_cache import release_db_session
    sub = TeachingAssignmentSubmissions.query.filter_by(id=str(submission_id)).first()
    if sub is None or sub.submitted_at is None:
        return None
    if sub.status == "GRADED":
        return {"submissionId": sub.id, "status": "GRADED"}
    stub, open_items, answers_copy = snapshot_open_grade_inputs(sub.assignment, sub.answers or {})
    release_db_session(db.session, commit=False)
    precomputed = _ai_open_grades(stub, open_items, answers_copy) if open_items else ({}, None)
    locked = TeachingAssignmentSubmissions.query.filter_by(id=str(submission_id)).with_for_update().first()
    if locked is None:
        return None
    if locked.status != "GRADED":
        grade_submission(locked, grader_id=grader_id, precomputed_ai=precomputed)
        db.session.commit()
    return {"submissionId": locked.id, "status": locked.status, "score": float(locked.total_score or 0.0)}


def save_submission(assignment, user, answers, *, submit=False, defer_open_grading=False):
    if not isinstance(answers, dict):
        raise ValueError("作答内容格式不正确，请刷新页面后重试。")
    now = utcnow()
    if assignment.status != "PUBLISHED":
        raise ValueError("这项任务已经关闭，当前答案仍保留在本机。")
    if assignment.available_from and assignment.available_from > now:
        raise ValueError("这项任务尚未开放，请在开放时间后再试。")
    settings = assignment.settings if isinstance(assignment.settings, dict) else {}
    if assignment.due_at and assignment.due_at < now and not settings.get("allowLate", True):
        raise ValueError("这项任务已经截止，教师未开放迟交。")
    submission = TeachingAssignmentSubmissions.query.filter_by(
        assignment_id=assignment.id,
        student_id=user.id,
    ).with_for_update().first()
    if submission is None:
        submission = TeachingAssignmentSubmissions(
            assignment_id=assignment.id,
            student_id=user.id,
            status="IN_PROGRESS",
        )
        db.session.add(submission)
    elif not settings.get("allowResubmit", True) and submission.submitted_at is not None:
        raise ValueError("这项任务不允许重新提交。")
    items_by_id = {item.id: item for item in assignment.items}
    normalized_answers = {}
    for key, value in answers.items():
        item_id = str(key)
        if item_id not in items_by_id:
            continue
        if isinstance(value, str):
            if len(value) > 16000:
                raise ValueError("单题答案不能超过 16,000 个字符。")
            normalized_answers[item_id] = value
        elif isinstance(value, bool) or value is None:
            normalized_answers[item_id] = value
        elif isinstance(value, list):
            if len(value) > 50 or any(not isinstance(entry, (str, bool, int, float)) for entry in value):
                raise ValueError("多选答案格式不正确，请重新选择。")
            normalized_answers[item_id] = [str(entry)[:1000] for entry in value]
        elif isinstance(value, (int, float)) and math.isfinite(float(value)):
            normalized_answers[item_id] = value
        else:
            raise ValueError("答案格式暂不支持，请修改后重试。")
    if submit:
        missing = []
        for item in assignment.items:
            if not item.required or item.item_type == "CHALLENGE":
                continue
            if not _normalize_answer(normalized_answers.get(item.id)):
                missing.append(item.position + 1)
        if missing:
            joined = "、".join(str(value) for value in missing[:12])
            raise ValueError(f"请先完成必答题：第 {joined} 题。")
    submission.answers = normalized_answers
    submission.status = "SUBMITTED" if submit else "IN_PROGRESS"
    if submit:
        submission.submitted_at = now
        if submission.id is None:
            db.session.flush()
        has_open_answers = any(
            item.item_type in {"SHORT_ANSWER", "DEBATE"} and _normalize_answer(normalized_answers.get(item.id))
            for item in assignment.items
        )
        if not defer_open_grading or not has_open_answers:
            grade_submission(submission)
        db.session.add(
            LearningAuditEvents(
                actor_id=user.id,
                action="assignment.submit",
                resource_type="teaching_assignment_submission",
                resource_id=submission.id,
                outcome="ALLOW",
                details={"assignmentId": assignment.id, "dojoId": assignment.dojo_id},
            )
        )
    return submission


def override_submission_grade(assignment, submission_id, user, score, feedback=None):
    submission = TeachingAssignmentSubmissions.query.filter_by(
        id=str(submission_id),
        assignment_id=assignment.id,
    ).with_for_update().first()
    if submission is None:
        raise ScopeError("Submission not found")
    if submission.status not in {"SUBMITTED", "GRADED"} or submission.submitted_at is None:
        raise ValueError("学生交卷后才能改分。")
    try:
        numeric_score = float(score)
    except (TypeError, ValueError) as exc:
        raise ValueError("score must be a number") from exc
    maximum = float(submission.max_score or sum(float(item.points) for item in assignment.items))
    if not math.isfinite(numeric_score) or numeric_score < 0 or numeric_score > maximum:
        raise ValueError("score must be between 0 and maxScore")
    submission.max_score = maximum
    submission.total_score = round(numeric_score, 2)
    if feedback is not None:
        submission.feedback = _bounded_text(feedback, 16000, "feedback")
    submission.status = "GRADED"
    submission.grader_id = user.id
    submission.graded_at = utcnow()
    grading = submission.grading if isinstance(submission.grading, dict) else {}
    previous_override = grading.get("teacherOverride")
    explicit_feedback = feedback is not None or (
        isinstance(previous_override, dict) and previous_override.get("explicitFeedback") is True
    )
    submission.grading = {
        **grading,
        "teacherOverride": {
            "explicitFeedback": explicit_feedback,
            "graderId": user.id,
            "score": submission.total_score,
            "at": timestamp(submission.graded_at),
        },
    }
    db.session.add(
        LearningAuditEvents(
            actor_id=user.id,
            action="assignment.grade.override",
            resource_type="teaching_assignment_submission",
            resource_id=submission.id,
            outcome="ALLOW",
            details={"assignmentId": assignment.id, "score": submission.total_score},
        )
    )
    return submission


def roster_submissions(assignment):
    submissions = {
        row.student_id: row
        for row in TeachingAssignmentSubmissions.query.filter_by(assignment_id=assignment.id).all()
    }
    members = DojoUsers.query.filter(
        DojoUsers.dojo_id == assignment.dojo_id,
        DojoUsers.type != "admin",
    ).order_by(DojoUsers.user_id).all()
    rows = []
    for member in members:
        submission_view = _submission_view(submissions.get(member.user_id), include_answers=True, teacher=True)
        rows.append({
            "studentId": member.user_id,
            "studentName": member.user.name if member.user else str(member.user_id),
            "status": submission_view["status"] if submission_view else "NOT_STARTED",
            "submission": submission_view,
        })
    return rows
