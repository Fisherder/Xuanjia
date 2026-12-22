import datetime
import uuid

from sqlalchemy import false
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR

from CTFd.models import db

JSON_VARIANT = JSONB().with_variant(db.JSON(), "sqlite")
TSVECTOR_VARIANT = TSVECTOR().with_variant(db.Text(), "sqlite")
BIGINT_VARIANT = db.BigInteger().with_variant(db.Integer(), "sqlite")


def coursera_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex}"


class LearningItemProgress(db.Model):
    __tablename__ = "learning_item_progress"
    __table_args__ = (
        db.UniqueConstraint(
            "user_id",
            "dojo_id",
            "module_index",
            "item_type",
            "item_id",
            name="uq_lip_user_item",
        ),
        db.Index("ix_lip_user_recent", "user_id", "last_accessed_at"),
        db.Index("ix_lip_user_dojo", "user_id", "dojo_id", "status"),
    )

    id = db.Column(db.String(48), primary_key=True, default=lambda: coursera_id("lip"))
    user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    dojo_id = db.Column(
        db.Integer,
        db.ForeignKey("dojos.dojo_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    module_index = db.Column(db.Integer, nullable=False, default=0)
    item_type = db.Column(db.String(24), nullable=False)
    item_id = db.Column(db.String(128), nullable=False)
    status = db.Column(db.String(16), nullable=False, default="NOT_STARTED")
    progress_pct = db.Column(db.SmallInteger, nullable=False, default=0)
    resume_cursor_json = db.Column(JSON_VARIANT, default=dict, nullable=False)
    time_spent_sec = db.Column(db.Integer, nullable=False, default=0)
    completed_at = db.Column(db.DateTime)
    last_accessed_at = db.Column(
        db.DateTime,
        default=datetime.datetime.utcnow,
        nullable=False,
    )
    updated_at = db.Column(
        db.DateTime,
        default=datetime.datetime.utcnow,
        onupdate=datetime.datetime.utcnow,
        nullable=False,
    )

    user = db.relationship("Users")
    dojo = db.relationship("Dojos")


class StudentCourseNotes(db.Model):
    __tablename__ = "student_course_notes"
    __table_args__ = (
        db.Index("ix_scn_user_dojo_item", "user_id", "dojo_id", "module_index", "item_id"),
        db.Index("ix_scn_user_srs", "user_id", "is_flashcard", "srs_next_review_at"),
    )

    id = db.Column(db.String(48), primary_key=True, default=lambda: coursera_id("note"))
    user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    dojo_id = db.Column(
        db.Integer,
        db.ForeignKey("dojos.dojo_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    module_index = db.Column(db.Integer, nullable=False, default=0)
    item_type = db.Column(db.String(24), nullable=False, default="resource")
    item_id = db.Column(db.String(128), nullable=False, default="")
    anchor_ref = db.Column(db.String(160), nullable=False, default="")
    quoted_text = db.Column(db.Text, nullable=False, default="")
    note_markdown = db.Column(db.Text, nullable=False, default="")
    linked_tutor_message_id = db.Column(BIGINT_VARIANT)
    is_flashcard = db.Column(db.Boolean, default=False, server_default=false(), nullable=False)
    srs_next_review_at = db.Column(db.DateTime)
    srs_ease_factor = db.Column(db.Float, nullable=False, default=2.5)
    srs_interval_days = db.Column(db.Integer, nullable=False, default=0)
    srs_repetitions = db.Column(db.Integer, nullable=False, default=0)
    tags_json = db.Column(JSON_VARIANT, default=list, nullable=False)
    search_tsv = db.Column(TSVECTOR_VARIANT)
    archived_at = db.Column(db.DateTime)
    created_at = db.Column(db.DateTime, default=datetime.datetime.utcnow, nullable=False)
    updated_at = db.Column(
        db.DateTime,
        default=datetime.datetime.utcnow,
        onupdate=datetime.datetime.utcnow,
        nullable=False,
    )

    user = db.relationship("Users")
    dojo = db.relationship("Dojos")


class LessonCheckpoints(db.Model):
    __tablename__ = "lesson_checkpoints"
    __table_args__ = (
        db.Index("ix_lc_scope", "dojo_id", "module_index", "item_id"),
    )

    id = db.Column(db.String(48), primary_key=True, default=lambda: coursera_id("chk"))
    dojo_id = db.Column(
        db.Integer,
        db.ForeignKey("dojos.dojo_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    module_index = db.Column(db.Integer, nullable=False, default=0)
    item_id = db.Column(db.String(128), nullable=False, default="")
    anchor_ref = db.Column(db.String(160), nullable=False, default="")
    question_json = db.Column(JSON_VARIANT, default=dict, nullable=False)
    rubric_skill_tags_json = db.Column(JSON_VARIANT, default=list, nullable=False)
    author_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"))
    created_at = db.Column(db.DateTime, default=datetime.datetime.utcnow, nullable=False)

    dojo = db.relationship("Dojos")
    author = db.relationship("Users")


class LessonCheckpointResponses(db.Model):
    __tablename__ = "lesson_checkpoint_responses"
    __table_args__ = (
        db.UniqueConstraint("checkpoint_id", "user_id", name="uq_lcr_checkpoint_user"),
    )

    id = db.Column(db.String(48), primary_key=True, default=lambda: coursera_id("chkr"))
    checkpoint_id = db.Column(
        db.String(48),
        db.ForeignKey("lesson_checkpoints.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    answer_json = db.Column(JSON_VARIANT, default=dict, nullable=False)
    is_correct = db.Column(db.Boolean, default=False, server_default=false(), nullable=False)
    attempts_count = db.Column(db.Integer, nullable=False, default=1)
    answered_at = db.Column(db.DateTime, default=datetime.datetime.utcnow, nullable=False)

    checkpoint = db.relationship("LessonCheckpoints")
    user = db.relationship("Users")


class LearningWeeklyGoals(db.Model):
    __tablename__ = "learning_weekly_goals"
    __table_args__ = (
        db.Index(
            "uq_lwg_user_dojo",
            "user_id",
            "dojo_id",
            unique=True,
            sqlite_where=db.text("dojo_id IS NOT NULL"),
            postgresql_where=db.text("dojo_id IS NOT NULL"),
        ),
        db.Index(
            "uq_lwg_user_global",
            "user_id",
            unique=True,
            sqlite_where=db.text("dojo_id IS NULL"),
            postgresql_where=db.text("dojo_id IS NULL"),
        ),
    )

    id = db.Column(db.String(48), primary_key=True, default=lambda: coursera_id("goal"))
    user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    dojo_id = db.Column(
        db.Integer,
        db.ForeignKey("dojos.dojo_id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    target_minutes_per_week = db.Column(db.Integer, nullable=False, default=180)
    target_days_per_week = db.Column(db.SmallInteger, nullable=False, default=3)
    preferred_weekdays_json = db.Column(JSON_VARIANT, default=list, nullable=False)
    streak_days = db.Column(db.Integer, nullable=False, default=0)
    soft_deadlines_json = db.Column(JSON_VARIANT, default=dict, nullable=False)
    updated_at = db.Column(
        db.DateTime,
        default=datetime.datetime.utcnow,
        onupdate=datetime.datetime.utcnow,
        nullable=False,
    )

    user = db.relationship("Users")
    dojo = db.relationship("Dojos")


class LessonAnchorDiscussions(db.Model):
    __tablename__ = "lesson_anchor_discussions"
    __table_args__ = (
        db.Index("ix_lad_scope", "dojo_id", "module_index", "item_id", "created_at"),
    )

    id = db.Column(db.String(48), primary_key=True, default=lambda: coursera_id("disc"))
    dojo_id = db.Column(
        db.Integer,
        db.ForeignKey("dojos.dojo_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    module_index = db.Column(db.Integer, nullable=False, default=0)
    item_id = db.Column(db.String(128), nullable=False, default="")
    anchor_ref = db.Column(db.String(160), nullable=False, default="")
    parent_id = db.Column(
        db.String(48),
        db.ForeignKey("lesson_anchor_discussions.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    author_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    author_role = db.Column(db.String(16), nullable=False, default="student")
    body_markdown = db.Column(db.Text, nullable=False, default="")
    is_pinned_by_teacher = db.Column(db.Boolean, default=False, server_default=false(), nullable=False)
    is_resolved = db.Column(db.Boolean, default=False, server_default=false(), nullable=False)
    upvotes_count = db.Column(db.Integer, nullable=False, default=0)
    search_tsv = db.Column(TSVECTOR_VARIANT)
    created_at = db.Column(db.DateTime, default=datetime.datetime.utcnow, nullable=False)
    updated_at = db.Column(
        db.DateTime,
        default=datetime.datetime.utcnow,
        onupdate=datetime.datetime.utcnow,
        nullable=False,
    )

    dojo = db.relationship("Dojos")
    author = db.relationship("Users")
