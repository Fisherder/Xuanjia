from __future__ import annotations

import datetime
import re
import uuid

from sqlalchemy import BigInteger, Boolean, Column, DateTime, Float, Integer, LargeBinary, String, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.types import JSON

try:
    from CTFd.models import db as _ctfd_db
except ImportError:
    _ctfd_db = None

if _ctfd_db is not None:
    BaseModel = _ctfd_db.Model
else:
    from sqlalchemy.orm import declarative_base

    BaseModel = declarative_base()

JSON_VARIANT = JSONB().with_variant(JSON(), "sqlite")
BIGINT_PK = BigInteger().with_variant(Integer(), "sqlite")
STUDENT_SID_RE = re.compile(r"^[0-9]{10}$")


def _utcnow() -> datetime.datetime:
    return datetime.datetime.now(datetime.UTC).replace(tzinfo=None)


def grading_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:20]}"


class GradingMaterialAnchors(BaseModel):
    __tablename__ = "grading_material_anchors"

    id = Column(String(32), primary_key=True)
    material_id = Column(String(48), nullable=False, index=True)
    revision_id = Column(String(48), nullable=False, index=True)
    dojo_id = Column(Integer, index=True)
    locator_key = Column(String(96), nullable=False, index=True)
    block_type = Column(String(32), nullable=False, default="paragraph")
    page_number = Column(Integer)
    section_path = Column(JSON_VARIANT, nullable=False, default=list)
    source_locator = Column(JSON_VARIANT, nullable=False, default=dict)
    content = Column(Text, nullable=False)
    content_sha256 = Column(String(64), nullable=False)
    student_disclosable = Column(Boolean, nullable=False, default=True)
    embedding_fp16 = Column(LargeBinary)
    created = Column(DateTime, nullable=False, default=_utcnow)


class GradingConceptNodes(BaseModel):
    __tablename__ = "grading_concept_nodes"

    id = Column(String(48), primary_key=True, default=lambda: grading_id("cnode"))
    dojo_id = Column(Integer, nullable=False, index=True)
    node_type = Column(String(32), nullable=False)
    code = Column(String(96), nullable=False)
    title = Column(String(240), nullable=False)
    description = Column(Text, nullable=False, default="")
    metadata_json = Column("metadata", JSON_VARIANT, nullable=False, default=dict)
    created = Column(DateTime, nullable=False, default=_utcnow)


class GradingConceptEdges(BaseModel):
    __tablename__ = "grading_concept_edges"

    id = Column(BIGINT_PK, primary_key=True, autoincrement=True)
    dojo_id = Column(Integer, nullable=False, index=True)
    source_node_id = Column(String(48), nullable=False)
    target_node_id = Column(String(48))
    target_anchor_id = Column(String(32))
    target_probe_id = Column(String(96))
    edge_type = Column(String(32), nullable=False)
    weight = Column(Float, nullable=False, default=1.0)
    created = Column(DateTime, nullable=False, default=_utcnow)


class GradingRubricVersions(BaseModel):
    __tablename__ = "grading_rubric_versions"

    id = Column(String(48), primary_key=True, default=lambda: grading_id("rubv"))
    rubric_id = Column(String(64), nullable=False, index=True)
    dojo_id = Column(Integer, nullable=False, index=True)
    challenge_id = Column(Integer, nullable=False, index=True)
    version = Column(Integer, nullable=False, default=1)
    status = Column(String(24), nullable=False, default="DRAFT")
    scoring_mode = Column(String(24), nullable=False, default="SINGLE_TRACK")
    disclosure_mode = Column(String(32), nullable=False, default="IMMEDIATE_COACHING")
    dsl_json = Column(JSON_VARIANT, nullable=False, default=dict)
    dsl_sha256 = Column(String(64), nullable=False)
    standards_digest = Column(String(64), nullable=False)
    calibration_report = Column(JSON_VARIANT)
    calibration_passed = Column(Boolean, nullable=False, default=False)
    created_by = Column(Integer)
    created_at = Column(DateTime, nullable=False, default=_utcnow)
    published_at = Column(DateTime)


class GradingRuns(BaseModel):
    __tablename__ = "grading_runs"

    id = Column(String(48), primary_key=True, default=lambda: grading_id("grun"))
    dojo_id = Column(Integer, nullable=False, index=True)
    challenge_id = Column(Integer, nullable=False, index=True)
    user_id = Column(Integer, nullable=False, index=True)
    attempt_id = Column(String(48))
    rubric_version_id = Column(String(48))
    job_id = Column(String(48))
    assessment_id = Column(String(48))
    trigger_kind = Column(String(32), nullable=False, default="workspace_snapshot")
    idempotency_key = Column(String(128), index=True)
    fsm_state = Column(String(32), nullable=False, default="QUEUED")
    disclosure_mode = Column(String(32), nullable=False, default="IMMEDIATE_COACHING")
    scoring_mode = Column(String(24), nullable=False, default="SINGLE_TRACK")
    track_scores = Column(JSON_VARIANT)
    batch_item_id = Column(BigInteger)
    snapshot_bundle_sha256 = Column(String(64))
    snapshot_storage_key = Column(String(256))
    sym_evidence_bundle = Column(JSON_VARIANT)
    sym_bundle_hmac = Column(String(64))
    process_timeline = Column(JSON_VARIANT)
    corridor_summary = Column(JSON_VARIANT)
    ai_judge_output = Column(JSON_VARIANT)
    grounded_anchors = Column(JSON_VARIANT)
    confidence_score = Column(Float, nullable=False, default=0.0)
    max_divergence = Column(Float, nullable=False, default=0.0)
    triage_status = Column(String(32), nullable=False, default="NEEDS_TEACHER_REVIEW")
    security_flags = Column(JSON_VARIANT, nullable=False, default=list)
    total_score = Column(Float, nullable=False, default=0.0)
    max_score = Column(Float, nullable=False, default=100.0)
    degraded_sym_only = Column(Boolean, nullable=False, default=False)
    teacher_override_json = Column(JSON_VARIANT)
    latency_ms_breakdown = Column(JSON_VARIANT)
    token_usage = Column(JSON_VARIANT)
    created_at = Column(DateTime, nullable=False, default=_utcnow)
    updated_at = Column(DateTime, nullable=False, default=_utcnow, onupdate=_utcnow)
    published_at = Column(DateTime)


class GradingSolutionClusters(BaseModel):
    __tablename__ = "grading_solution_clusters"

    id = Column(String(48), primary_key=True, default=lambda: grading_id("clus"))
    dojo_id = Column(Integer, nullable=False, index=True)
    challenge_id = Column(Integer, nullable=False, index=True)
    rubric_version_id = Column(String(48))
    cluster_key = Column(String(128), nullable=False)
    strategy_label = Column(String(160), nullable=False)
    representative_run_id = Column(String(48))
    representative_diff = Column(JSON_VARIANT)
    member_count = Column(Integer, nullable=False, default=0)
    probe_pass_count = Column(Integer, nullable=False, default=0)
    avg_confidence = Column(Float, nullable=False, default=0.0)
    teacher_verified = Column(Boolean, nullable=False, default=False)
    verified_override_json = Column(JSON_VARIANT)
    created_at = Column(DateTime, nullable=False, default=_utcnow)
    updated_at = Column(DateTime, nullable=False, default=_utcnow, onupdate=_utcnow)


class GradingClusterMemberships(BaseModel):
    __tablename__ = "grading_cluster_memberships"

    id = Column(BIGINT_PK, primary_key=True, autoincrement=True)
    cluster_id = Column(String(48), nullable=False, index=True)
    run_id = Column(String(48), nullable=False, index=True)
    user_id = Column(Integer, nullable=False)
    similarity = Column(Float, nullable=False, default=1.0)
    created_at = Column(DateTime, nullable=False, default=_utcnow)


class GradingCollusionEdges(BaseModel):
    __tablename__ = "grading_collusion_edges"

    id = Column(BIGINT_PK, primary_key=True, autoincrement=True)
    dojo_id = Column(Integer, nullable=False, index=True)
    challenge_id = Column(Integer, nullable=False, index=True)
    run_a_id = Column(String(48), nullable=False)
    run_b_id = Column(String(48), nullable=False)
    user_a_id = Column(Integer, nullable=False)
    user_b_id = Column(Integer, nullable=False)
    structural_similarity = Column(Float, nullable=False)
    rarity_idf = Column(Float, nullable=False)
    collusion_score = Column(Float, nullable=False)
    signals_json = Column(JSON_VARIANT, nullable=False, default=dict)
    review_status = Column(String(24), nullable=False, default="OPEN")
    reviewed_by = Column(Integer)
    created_at = Column(DateTime, nullable=False, default=_utcnow)


class GradingBatchImports(BaseModel):
    __tablename__ = "grading_batch_imports"

    id = Column(String(48), primary_key=True, default=lambda: grading_id("gbatch"))
    dojo_id = Column(Integer, nullable=False, index=True)
    assignment_key = Column(String(64), nullable=False)
    challenge_id = Column(Integer)
    archive_filename = Column(String(256), nullable=False)
    archive_sha256 = Column(String(64), nullable=False)
    archive_size_bytes = Column(BigInteger, nullable=False, default=0)
    rubric_version_id = Column(String(48))
    gradebook_id = Column(String(48))
    status = Column(String(24), nullable=False, default="QUEUED")
    stats_json = Column(JSON_VARIANT, nullable=False, default=dict)
    created_by = Column(Integer)
    created_at = Column(DateTime, nullable=False, default=_utcnow)
    updated_at = Column(DateTime, nullable=False, default=_utcnow, onupdate=_utcnow)


class GradingBatchItems(BaseModel):
    __tablename__ = "grading_batch_items"

    id = Column(BIGINT_PK, primary_key=True, autoincrement=True)
    batch_id = Column(String(48), nullable=False, index=True)
    student_id_str = Column(String(32), nullable=False)
    student_name = Column(String(128), nullable=False, default="")
    matched_user_id = Column(Integer)
    identity_match_confidence = Column(String(32), nullable=False, default="UNMATCHED_PLATFORM")
    roster_status = Column(String(32), nullable=False, default="IN_ROSTER")
    preflight_flag = Column(String(48), nullable=False, default="OK")
    extracted_manifest_json = Column(JSON_VARIANT, nullable=False, default=dict)
    platform_evidence_json = Column(JSON_VARIANT, nullable=False, default=dict)
    grading_run_id = Column(String(48))
    base_score = Column(Float)
    base_status = Column(String(24), nullable=False, default="PENDING")
    thinking_score = Column(Float)
    thinking_status = Column(String(24), nullable=False, default="PENDING")
    weighted_total = Column(Float)
    ai_summary = Column(Text, nullable=False, default="")
    reconcile_note = Column(Text, nullable=False, default="")
    created_at = Column(DateTime, nullable=False, default=_utcnow)
    updated_at = Column(DateTime, nullable=False, default=_utcnow, onupdate=_utcnow)


class GradingGradebookTemplates(BaseModel):
    __tablename__ = "grading_gradebook_templates"

    id = Column(String(48), primary_key=True, default=lambda: grading_id("gbk"))
    dojo_id = Column(Integer, nullable=False, index=True)
    filename = Column(String(256), nullable=False)
    file_format = Column(String(32), nullable=False)
    raw_storage_key = Column(String(256), nullable=False, default="")
    raw_sha256 = Column(String(64), nullable=False)
    raw_content_b64 = Column(Text, nullable=False, default="")
    parsed_meta_json = Column(JSON_VARIANT, nullable=False, default=dict)
    roster_json = Column(JSON_VARIANT, nullable=False, default=list)
    column_mapping_json = Column(JSON_VARIANT, nullable=False, default=dict)
    created_by = Column(Integer)
    created_at = Column(DateTime, nullable=False, default=_utcnow)
    updated_at = Column(DateTime, nullable=False, default=_utcnow, onupdate=_utcnow)


class CourseRosterStudents(BaseModel):
    __tablename__ = "course_roster_students"
    __table_args__ = (UniqueConstraint("dojo_id", "student_number", name="uq_crs_dojo_sid"),)
    id = Column(BIGINT_PK, primary_key=True, autoincrement=True)
    dojo_id, seq_no = Column(Integer, nullable=False, index=True), Column(Integer)
    student_number = Column(String(64), nullable=False, index=True)
    student_name = Column(String(128), nullable=False, default="")
    matched_user_id = Column(Integer, index=True)
    roster_source = Column(String(32), nullable=False, default="GRADEBOOK_IMPORT")
    extra_meta_json = Column(JSON_VARIANT, nullable=False, default=dict)
    created_at, updated_at = Column(DateTime, nullable=False, default=_utcnow), Column(DateTime, nullable=False, default=_utcnow, onupdate=_utcnow)


class CourseGradeColumns(BaseModel):
    __tablename__ = "course_grade_columns"
    __table_args__ = (UniqueConstraint("dojo_id", "column_key", name="uq_cgc_dojo_colkey"),)
    id = Column(String(48), primary_key=True, default=lambda: grading_id("gcol"))
    dojo_id = Column(Integer, nullable=False, index=True)
    group_key, group_title = Column(String(64), nullable=False, default=""), Column(String(160), nullable=False, default="")
    column_key, title = Column(String(128), nullable=False), Column(String(160), nullable=False)
    min_score, max_score, weight = Column(Float, nullable=False, default=0.0), Column(Float, nullable=False, default=100.0), Column(Float, nullable=False, default=1.0)
    linked_challenge_id, qdb_col_index, sort_order = Column(Integer), Column(Integer), Column(Integer, nullable=False, default=0)
    published_to_students, published_at = Column(Boolean, nullable=False, default=False), Column(DateTime)
    source_artifact_id = Column(String(48))
    created_at, updated_at = Column(DateTime, nullable=False, default=_utcnow), Column(DateTime, nullable=False, default=_utcnow, onupdate=_utcnow)


class CourseGradeEntries(BaseModel):
    __tablename__ = "course_grade_entries"
    __table_args__ = (UniqueConstraint("column_id", "student_number", name="uq_cge_col_sid"),)
    id = Column(String(48), primary_key=True, default=lambda: grading_id("gent"))
    dojo_id, column_id = Column(Integer, nullable=False, index=True), Column(String(48), nullable=False, index=True)
    student_number, student_name = Column(String(64), nullable=False, index=True), Column(String(128), nullable=False, default="")
    user_id, score = Column(Integer, index=True), Column(Float)
    status = Column(String(24), nullable=False, default="DRAFT")
    attention_flag, attention_note, comment = Column(String(64), nullable=False, default=""), Column(Text, nullable=False, default=""), Column(Text, nullable=False, default="")
    submission_files_json, platform_snapshot_json = Column(JSON_VARIANT, nullable=False, default=list), Column(JSON_VARIANT, nullable=False, default=dict)
    source_artifact_revision_id, updated_by = Column(String(48)), Column(Integer)
    created_at, updated_at = Column(DateTime, nullable=False, default=_utcnow), Column(DateTime, nullable=False, default=_utcnow, onupdate=_utcnow)


def fetch_platform_student_roster(session, dojo_id: int) -> dict[str, dict]:
    """Query dojo_users + users using real repo schema (dojo_students does not exist)."""
    rows = session.execute(
        text(
            "SELECT u.id, u.name, u.email, du.type "
            "FROM dojo_users du JOIN users u ON u.id = du.user_id "
            "WHERE du.dojo_id = :dojo_id AND du.type IN ('member', 'student')"
        ),
        {"dojo_id": int(dojo_id)},
    ).fetchall()
    roster: dict[str, dict] = {}
    for uid, name, email, role in rows:
        sid = str(name or "").strip()
        email_prefix = str(email or "").split("@", 1)[0].strip()
        canonical_sid = sid if STUDENT_SID_RE.fullmatch(sid) else (email_prefix if STUDENT_SID_RE.fullmatch(email_prefix) else sid)
        roster[canonical_sid] = {
            "userId": int(uid),
            "studentId": canonical_sid,
            "username": sid,
            "email": str(email or ""),
            "role": str(role or "member"),
            "isRealStudent": bool(STUDENT_SID_RE.fullmatch(canonical_sid)),
        }
    return roster


def fetch_correct_submissions_map(session, challenge_id: int, user_ids: list[int] | None = None) -> dict[int, dict]:
    """Query submissions(type='correct'); solves table is empty in AISecEdu prod/dev."""
    params: dict = {"cid": int(challenge_id)}
    sql = (
        "SELECT user_id, COUNT(*) AS cnt, MIN(date) AS first_date, MAX(date) AS last_date "
        "FROM submissions WHERE challenge_id = :cid AND type = 'correct'"
    )
    if user_ids:
        placeholders = ", ".join(f":u{i}" for i in range(len(user_ids)))
        sql += f" AND user_id IN ({placeholders})"
        for i, uid in enumerate(user_ids):
            params[f"u{i}"] = int(uid)
    sql += " GROUP BY user_id"
    rows = session.execute(text(sql), params).fetchall()
    return {
        int(uid): {
            "solved": int(cnt or 0) > 0,
            "correctCount": int(cnt or 0),
            "firstSolvedAt": first_dt.isoformat() if hasattr(first_dt, "isoformat") else (str(first_dt) if first_dt else None),
            "lastSolvedAt": last_dt.isoformat() if hasattr(last_dt, "isoformat") else (str(last_dt) if last_dt else None),
        }
        for uid, cnt, first_dt, last_dt in rows
    }


def fetch_student_platform_evidence(session, user_id: int, challenge_id: int) -> dict:
    sub_rows = session.execute(
        text(
            "SELECT type, date FROM submissions "
            "WHERE user_id = :uid AND challenge_id = :cid ORDER BY date ASC"
        ),
        {"uid": int(user_id), "cid": int(challenge_id)},
    ).fetchall()
    correct_count = sum(1 for row_type, _ in sub_rows if row_type == "correct")
    incorrect_count = sum(1 for row_type, _ in sub_rows if row_type != "correct")
    attempts = session.execute(
        text(
            "SELECT id, status, objective_score, process_score, total_score, started, submitted, completed "
            "FROM learning_attempts WHERE user_id = :uid AND challenge_id = :cid ORDER BY started DESC LIMIT 5"
        ),
        {"uid": int(user_id), "cid": int(challenge_id)},
    ).fetchall()
    attempt_ids = [str(row[0]) for row in attempts]
    assessments: list[dict] = []
    evidence_count = 0
    if attempt_ids:
        placeholders = ", ".join(f":a{i}" for i in range(len(attempt_ids)))
        params = {f"a{i}": aid for i, aid in enumerate(attempt_ids)}
        for row in session.execute(
            text(
                f"SELECT id, attempt_id, revision, total_score, source, status, created "
                f"FROM learning_assessments WHERE attempt_id IN ({placeholders}) ORDER BY created DESC LIMIT 10"
            ),
            params,
        ).fetchall():
            assessments.append({
                "id": str(row[0]),
                "attemptId": str(row[1]),
                "revision": int(row[2]),
                "totalScore": float(row[3]),
                "source": str(row[4]),
                "status": str(row[5]),
                "created": row[6].isoformat() if hasattr(row[6], "isoformat") else str(row[6]),
            })
        cnt_row = session.execute(
            text(f"SELECT COUNT(*) FROM learning_evidence_events WHERE attempt_id IN ({placeholders})"),
            params,
        ).fetchone()
        evidence_count = int(cnt_row[0] or 0) if cnt_row else 0
    return {
        "userId": int(user_id),
        "challengeId": int(challenge_id),
        "platformSolved": correct_count > 0,
        "correctSubmissions": correct_count,
        "incorrectSubmissions": incorrect_count,
        "attemptIds": attempt_ids,
        "assessments": assessments,
        "evidenceEventCount": evidence_count,
    }


from .ledger import backfill_legacy_batch_to_ledger, commit_grade_sheet_to_ledger, fetch_course_gradebook, fetch_student_published_grades  # noqa: E402
