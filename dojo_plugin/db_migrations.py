"""Additive, idempotent database schema governance for dojo_plugin.

All plugin schema evolutions after initial table creation must go through
``ADDITIVE_MIGRATIONS`` so existing production and development data is never
dropped or mutated destructively.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import re
from typing import Callable

from sqlalchemy import inspect, text


MIGRATIONS_TABLE = "aisecedu_schema_migrations"

_LINE_COMMENT_RE = re.compile(r"--[^\n]*")
_BLOCK_COMMENT_RE = re.compile(r"/\*.*?\*/", re.DOTALL)
_FORBIDDEN_DDL_PATTERNS = (
    re.compile(r"\bDROP\s+(?:TABLE|DATABASE|SCHEMA|VIEW|INDEX|COLUMN)\b", re.IGNORECASE),
    re.compile(r"\bTRUNCATE\b", re.IGNORECASE),
    re.compile(r"\bALTER\s+TABLE\s+\S+\s+DROP\b", re.IGNORECASE),
)


class UnsafeMigrationError(ValueError):
    """Raised when a migration statement attempts destructive DDL."""


@dataclass(frozen=True)
class AdditiveMigration:
    """Structured definition of a single idempotent, additive schema change."""

    version: str
    name: str
    postgres_only: bool
    target_table: str
    canonical_spec: str
    statements_fn: Callable[[object, object, str], list[str]]

    @property
    def checksum(self) -> str:
        payload = f"{self.version}:{self.name}:{self.canonical_spec}"
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _normalize_sql_for_check(sql: str) -> str:
    stripped = _BLOCK_COMMENT_RE.sub(" ", _LINE_COMMENT_RE.sub(" ", sql or ""))
    return re.sub(r"\s+", " ", stripped).strip()


def assert_additive_sql(sql: str) -> str:
    """Validate that a DDL statement is additive-only and safe to execute."""

    if not isinstance(sql, str) or not sql.strip():
        raise UnsafeMigrationError("Migration SQL statement cannot be empty.")
    normalized = _normalize_sql_for_check(sql)
    if not normalized:
        raise UnsafeMigrationError("Migration SQL statement contains only comments.")
    for pattern in _FORBIDDEN_DDL_PATTERNS:
        if pattern.search(normalized):
            raise UnsafeMigrationError(
                f"Destructive DDL statement rejected by additive schema guard: {normalized}"
            )
    return sql.strip()


def _column_names(inspector, table_name: str) -> set[str]:
    return {column["name"] for column in inspector.get_columns(table_name)}


def _migrate_thread_pin_archive(_session, inspector, _dialect: str) -> list[str]:
    columns = _column_names(inspector, "teaching_agent_threads")
    statements: list[str] = []
    if "pinned" not in columns:
        statements.append(
            "ALTER TABLE teaching_agent_threads "
            "ADD COLUMN pinned BOOLEAN NOT NULL DEFAULT FALSE"
        )
    if "archived_at" not in columns:
        statements.append(
            "ALTER TABLE teaching_agent_threads "
            "ADD COLUMN archived_at TIMESTAMP"
        )
    statements.append(
        "CREATE INDEX IF NOT EXISTS ix_teaching_agent_threads_pinned "
        "ON teaching_agent_threads (pinned)"
    )
    statements.append(
        "CREATE INDEX IF NOT EXISTS ix_teaching_agent_threads_archived_at "
        "ON teaching_agent_threads (archived_at)"
    )
    return statements


def _migrate_artifact_sort_order(_session, inspector, _dialect: str) -> list[str]:
    columns = _column_names(inspector, "teaching_artifacts")
    statements: list[str] = []
    if "sort_order" not in columns:
        statements.append(
            "ALTER TABLE teaching_artifacts "
            "ADD COLUMN sort_order INTEGER NOT NULL DEFAULT 2147483647"
        )
    statements.append(
        "CREATE INDEX IF NOT EXISTS ix_teaching_artifacts_course_order "
        "ON teaching_artifacts (dojo_id, module_index, sort_order)"
    )
    return statements


def _migrate_materials_nullable_dojo_id(_session, inspector, _dialect: str) -> list[str]:
    columns = {col["name"]: col for col in inspector.get_columns("teaching_materials")}
    if columns.get("dojo_id", {}).get("nullable") is False:
        return [
            "ALTER TABLE teaching_materials "
            "ALTER COLUMN dojo_id DROP NOT NULL"
        ]
    return []


def _migrate_skills_invocable_flags(_session, inspector, _dialect: str) -> list[str]:
    columns = _column_names(inspector, "teaching_agent_skills")
    statements: list[str] = []
    if "model_invocable" not in columns:
        statements.append(
            "ALTER TABLE teaching_agent_skills "
            "ADD COLUMN model_invocable BOOLEAN NOT NULL DEFAULT TRUE"
        )
    if "user_invocable" not in columns:
        statements.append(
            "ALTER TABLE teaching_agent_skills "
            "ADD COLUMN user_invocable BOOLEAN NOT NULL DEFAULT TRUE"
        )
    return statements


def _migrate_model_invocations_deferrable_fk(session, _inspector, _dialect: str) -> list[str]:
    exists = session.execute(
        text(
            "SELECT 1 FROM pg_constraint "
            "WHERE conname = 'model_invocations_artifact_revision_id_fkey'"
        )
    ).first()
    if exists is None:
        return []
    return [
        "ALTER TABLE model_invocations "
        "ALTER CONSTRAINT model_invocations_artifact_revision_id_fkey "
        "DEFERRABLE INITIALLY DEFERRED"
    ]


def _json_ddl_tokens(dialect: str) -> tuple[str, str, str, str]:
    if dialect == "postgresql":
        return "JSONB", "'{}'::jsonb", "'[]'::jsonb", "timezone('UTC', now())"
    return "JSON", "'{}'", "'[]'", "CURRENT_TIMESTAMP"


def _migrate_threads_project_and_dag_pointers(_session, inspector, dialect: str) -> list[str]:
    json_type, json_obj, json_arr, now_expr = _json_ddl_tokens(dialect)
    existing_tables = set(inspector.get_table_names())
    statements: list[str] = [
        "CREATE TABLE IF NOT EXISTS teaching_course_projects ("
        "id VARCHAR(48) PRIMARY KEY, "
        "owner_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, "
        "dojo_id INTEGER REFERENCES dojos(dojo_id) ON DELETE CASCADE, "
        "title VARCHAR(240) NOT NULL DEFAULT '', "
        "icon VARCHAR(32) NOT NULL DEFAULT 'graduation-cap', "
        "icon_color VARCHAR(32) NOT NULL DEFAULT 'emerald', "
        "custom_instructions TEXT NOT NULL DEFAULT '', "
        "default_skill VARCHAR(64), "
        f"pinned_material_ids {json_type} NOT NULL DEFAULT {json_arr}, "
        "pinned BOOLEAN NOT NULL DEFAULT FALSE, "
        "archived_at TIMESTAMP, "
        f"metadata {json_type} NOT NULL DEFAULT {json_obj}, "
        f"created TIMESTAMP NOT NULL DEFAULT {now_expr}, "
        f"updated TIMESTAMP NOT NULL DEFAULT {now_expr}"
        ")",
    ]
    if "teaching_course_projects" in existing_tables:
        proj_cols = _column_names(inspector, "teaching_course_projects")
        for col_name, col_ddl in (
            ("title", "VARCHAR(240) NOT NULL DEFAULT ''"),
            ("icon", "VARCHAR(32) NOT NULL DEFAULT 'graduation-cap'"),
            ("icon_color", "VARCHAR(32) NOT NULL DEFAULT 'emerald'"),
            ("custom_instructions", "TEXT NOT NULL DEFAULT ''"),
            ("default_skill", "VARCHAR(64)"),
            ("pinned_material_ids", f"{json_type} NOT NULL DEFAULT {json_arr}"),
            ("pinned", "BOOLEAN NOT NULL DEFAULT FALSE"),
            ("archived_at", "TIMESTAMP"),
            ("metadata", f"{json_type} NOT NULL DEFAULT {json_obj}"),
        ):
            if col_name not in proj_cols:
                statements.append(
                    f"ALTER TABLE teaching_course_projects ADD COLUMN {col_name} {col_ddl}"
                )
    statements.append(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_teaching_course_projects_owner_dojo "
        "ON teaching_course_projects (owner_id, dojo_id)"
    )
    statements.append(
        "CREATE INDEX IF NOT EXISTS ix_teaching_course_projects_owner_updated "
        "ON teaching_course_projects (owner_id, pinned, updated)"
    )

    columns = _column_names(inspector, "teaching_agent_threads")
    if "project_id" not in columns:
        statements.append(
            "ALTER TABLE teaching_agent_threads ADD COLUMN project_id VARCHAR(48)"
        )
    if "active_leaf_message_id" not in columns:
        statements.append(
            "ALTER TABLE teaching_agent_threads ADD COLUMN active_leaf_message_id BIGINT"
        )
    if "active_artifact_id" not in columns:
        statements.append(
            "ALTER TABLE teaching_agent_threads ADD COLUMN active_artifact_id VARCHAR(48)"
        )
    if "active_artifact_revision" not in columns:
        statements.append(
            "ALTER TABLE teaching_agent_threads ADD COLUMN active_artifact_revision INTEGER"
        )
    project_idx_cols = "project_id, updated" if "updated" in columns else "project_id"
    statements.append(
        "CREATE INDEX IF NOT EXISTS ix_teaching_agent_threads_project "
        f"ON teaching_agent_threads ({project_idx_cols})"
    )
    return statements


def _migrate_artifact_revisions_cocreate_v4(_session, inspector, dialect: str) -> list[str]:
    json_type, json_obj, _, _ = _json_ddl_tokens(dialect)
    columns = _column_names(inspector, "teaching_artifact_revisions")
    statements: list[str] = []
    if "source_message_id" not in columns:
        statements.append(
            "ALTER TABLE teaching_artifact_revisions ADD COLUMN source_message_id BIGINT"
        )
    for col_name in (
        "diff_summary",
        "lint_report_json",
        "sandbox_verify_report_json",
        "published_target",
    ):
        if col_name not in columns:
            statements.append(
                f"ALTER TABLE teaching_artifact_revisions "
                f"ADD COLUMN {col_name} {json_type} NOT NULL DEFAULT {json_obj}"
            )
    statements.append(
        "CREATE INDEX IF NOT EXISTS ix_teaching_artifact_revisions_source_msg "
        "ON teaching_artifact_revisions (source_message_id)"
    )
    return statements


def _migrate_messages_dag_columns(_session, inspector, dialect: str) -> list[str]:
    json_type, json_obj, json_arr, _ = _json_ddl_tokens(dialect)
    columns = _column_names(inspector, "teaching_agent_messages")
    statements: list[str] = []
    if "parent_message_id" not in columns:
        statements.append(
            "ALTER TABLE teaching_agent_messages ADD COLUMN parent_message_id BIGINT"
        )
    if "branch_index" not in columns:
        statements.append(
            "ALTER TABLE teaching_agent_messages "
            "ADD COLUMN branch_index INTEGER NOT NULL DEFAULT 0"
        )
    if "status" not in columns:
        statements.append(
            "ALTER TABLE teaching_agent_messages "
            "ADD COLUMN status VARCHAR(24) NOT NULL DEFAULT 'COMPLETED'"
        )
    if "reasoning_trace_json" not in columns:
        statements.append(
            "ALTER TABLE teaching_agent_messages "
            f"ADD COLUMN reasoning_trace_json {json_type} NOT NULL DEFAULT {json_obj}"
        )
    if "tool_calls_json" not in columns:
        statements.append(
            "ALTER TABLE teaching_agent_messages "
            f"ADD COLUMN tool_calls_json {json_type} NOT NULL DEFAULT {json_arr}"
        )
    if "context_pills_json" not in columns:
        statements.append(
            "ALTER TABLE teaching_agent_messages "
            f"ADD COLUMN context_pills_json {json_type} NOT NULL DEFAULT {json_arr}"
        )
    if "artifact_revision_id" not in columns:
        statements.append(
            "ALTER TABLE teaching_agent_messages "
            "ADD COLUMN artifact_revision_id VARCHAR(48)"
        )
    dag_idx_cols = (
        "thread_id, parent_message_id, branch_index, id"
        if "thread_id" in columns
        else "parent_message_id, branch_index, id"
    )
    statements.append(
        "CREATE INDEX IF NOT EXISTS ix_teaching_messages_dag_children "
        f"ON teaching_agent_messages ({dag_idx_cols})"
    )
    return statements


def _migrate_user_preferences_shortcuts(_session, inspector, dialect: str) -> list[str]:
    json_type, json_obj, _, _ = _json_ddl_tokens(dialect)
    columns = _column_names(inspector, "user_account_preferences")
    if "shortcuts_json" not in columns:
        return [
            "ALTER TABLE user_account_preferences "
            f"ADD COLUMN shortcuts_json {json_type} NOT NULL DEFAULT {json_obj}"
        ]
    return []


def _deferrable_artifact_source_message_fk_statements(session, existing_tables: set[str]) -> list[str]:
    if not {"teaching_artifact_revisions", "teaching_agent_messages"} <= existing_tables:
        return []
    row = session.execute(
        text(
            "SELECT condeferrable, condeferred FROM pg_constraint "
            "WHERE conname = 'fk_artifact_rev_source_message'"
        )
    ).first()
    if row is None:
        return [
            "ALTER TABLE teaching_artifact_revisions "
            "ADD CONSTRAINT fk_artifact_rev_source_message "
            "FOREIGN KEY (source_message_id) REFERENCES teaching_agent_messages(id) "
            "ON DELETE SET NULL DEFERRABLE INITIALLY DEFERRED"
        ]
    if not (bool(row[0]) and bool(row[1])):
        return [
            "ALTER TABLE teaching_artifact_revisions "
            "ALTER CONSTRAINT fk_artifact_rev_source_message "
            "DEFERRABLE INITIALLY DEFERRED"
        ]
    return []


def _migrate_postgres_cocreate_fts_and_deferrable_fk(
    session,
    inspector,
    dialect: str,
    *,
    include_postgres_fk: bool = True,
) -> list[str]:
    if dialect != "postgresql":
        return []
    existing_tables = set(inspector.get_table_names())
    statements: list[str] = []
    if "teaching_agent_threads" in existing_tables:
        thread_cols = _column_names(inspector, "teaching_agent_threads")
        if "search_tsv" not in thread_cols:
            statements.append(
                "ALTER TABLE teaching_agent_threads ADD COLUMN search_tsv TSVECTOR"
            )
        statements.append(
            "CREATE INDEX IF NOT EXISTS ix_teaching_agent_threads_search_tsv "
            "ON teaching_agent_threads USING GIN (search_tsv)"
        )
        statements.append(
            "CREATE OR REPLACE FUNCTION aisecedu_update_thread_search_tsv() "
            "RETURNS trigger LANGUAGE plpgsql AS $fn$ "
            "BEGIN "
            "NEW.search_tsv := to_tsvector('simple', coalesce(NEW.title, '')); "
            "RETURN NEW; "
            "END "
            "$fn$"
        )
        trg_exists = session.execute(
            text(
                "SELECT 1 FROM pg_trigger "
                "WHERE tgname = 'trg_teaching_threads_search_tsv' "
                "AND tgrelid = to_regclass('teaching_agent_threads') "
                "AND NOT tgisinternal"
            )
        ).first()
        if trg_exists is None:
            statements.append(
                "CREATE TRIGGER trg_teaching_threads_search_tsv "
                "BEFORE INSERT OR UPDATE OF title ON teaching_agent_threads "
                "FOR EACH ROW EXECUTE FUNCTION aisecedu_update_thread_search_tsv()"
            )

    if "teaching_agent_messages" in existing_tables:
        msg_cols = _column_names(inspector, "teaching_agent_messages")
        if "search_tsv" not in msg_cols:
            statements.append(
                "ALTER TABLE teaching_agent_messages ADD COLUMN search_tsv TSVECTOR"
            )
        statements.append(
            "CREATE INDEX IF NOT EXISTS ix_teaching_messages_search_tsv "
            "ON teaching_agent_messages USING GIN (search_tsv)"
        )
        statements.append(
            "CREATE OR REPLACE FUNCTION aisecedu_update_message_search_tsv() "
            "RETURNS trigger LANGUAGE plpgsql AS $fn$ "
            "BEGIN "
            "NEW.search_tsv := to_tsvector('simple', left(coalesce(NEW.content, ''), 32768)); "
            "RETURN NEW; "
            "END "
            "$fn$"
        )
        msg_trg_exists = session.execute(
            text(
                "SELECT 1 FROM pg_trigger "
                "WHERE tgname = 'trg_teaching_messages_search_tsv' "
                "AND tgrelid = to_regclass('teaching_agent_messages') "
                "AND NOT tgisinternal"
            )
        ).first()
        if msg_trg_exists is None:
            statements.append(
                "CREATE TRIGGER trg_teaching_messages_search_tsv "
                "BEFORE INSERT OR UPDATE OF content ON teaching_agent_messages "
                "FOR EACH ROW EXECUTE FUNCTION aisecedu_update_message_search_tsv()"
            )

    if include_postgres_fk:
        statements.extend(
            _deferrable_artifact_source_message_fk_statements(session, existing_tables)
        )
    return statements


def _migrate_learning_item_progress(_session, inspector, dialect: str) -> list[str]:
    json_type, json_obj, _, now_expr = _json_ddl_tokens(dialect)
    existing_tables = set(inspector.get_table_names())
    statements = [
        "CREATE TABLE IF NOT EXISTS learning_item_progress ("
        "id VARCHAR(48) PRIMARY KEY, "
        "user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, "
        "dojo_id INTEGER NOT NULL REFERENCES dojos(dojo_id) ON DELETE CASCADE, "
        "module_index INTEGER NOT NULL DEFAULT 0, "
        "item_type VARCHAR(24) NOT NULL, "
        "item_id VARCHAR(128) NOT NULL, "
        "status VARCHAR(16) NOT NULL DEFAULT 'NOT_STARTED', "
        "progress_pct SMALLINT NOT NULL DEFAULT 0, "
        f"resume_cursor_json {json_type} NOT NULL DEFAULT {json_obj}, "
        "time_spent_sec INTEGER NOT NULL DEFAULT 0, "
        "completed_at TIMESTAMP, "
        f"last_accessed_at TIMESTAMP NOT NULL DEFAULT {now_expr}, "
        f"updated_at TIMESTAMP NOT NULL DEFAULT {now_expr}"
        ")",
    ]
    if "learning_item_progress" in existing_tables:
        cols = _column_names(inspector, "learning_item_progress")
        for col_name, col_ddl in (
            ("progress_pct", "SMALLINT NOT NULL DEFAULT 0"),
            ("resume_cursor_json", f"{json_type} NOT NULL DEFAULT {json_obj}"),
            ("time_spent_sec", "INTEGER NOT NULL DEFAULT 0"),
            ("completed_at", "TIMESTAMP"),
            ("last_accessed_at", f"TIMESTAMP NOT NULL DEFAULT {now_expr}"),
            ("updated_at", f"TIMESTAMP NOT NULL DEFAULT {now_expr}"),
        ):
            if col_name not in cols:
                statements.append(f"ALTER TABLE learning_item_progress ADD COLUMN {col_name} {col_ddl}")
    statements.extend(
        [
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_lip_user_item "
            "ON learning_item_progress (user_id, dojo_id, module_index, item_type, item_id)",
            "CREATE INDEX IF NOT EXISTS ix_lip_user_recent "
            "ON learning_item_progress (user_id, last_accessed_at DESC)",
            "CREATE INDEX IF NOT EXISTS ix_lip_user_dojo "
            "ON learning_item_progress (user_id, dojo_id, status)",
        ]
    )
    return statements


def _migrate_student_course_notes(_session, inspector, dialect: str) -> list[str]:
    json_type, _, json_arr, now_expr = _json_ddl_tokens(dialect)
    existing_tables = set(inspector.get_table_names())
    statements = [
        "CREATE TABLE IF NOT EXISTS student_course_notes ("
        "id VARCHAR(48) PRIMARY KEY, "
        "user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, "
        "dojo_id INTEGER NOT NULL REFERENCES dojos(dojo_id) ON DELETE CASCADE, "
        "module_index INTEGER NOT NULL DEFAULT 0, "
        "item_type VARCHAR(24) NOT NULL DEFAULT 'resource', "
        "item_id VARCHAR(128) NOT NULL DEFAULT '', "
        "anchor_ref VARCHAR(160) NOT NULL DEFAULT '', "
        "quoted_text TEXT NOT NULL DEFAULT '', "
        "note_markdown TEXT NOT NULL DEFAULT '', "
        "linked_tutor_message_id BIGINT, "
        "is_flashcard BOOLEAN NOT NULL DEFAULT FALSE, "
        "srs_next_review_at TIMESTAMP, "
        "srs_ease_factor REAL NOT NULL DEFAULT 2.5, "
        "srs_interval_days INTEGER NOT NULL DEFAULT 0, "
        "srs_repetitions INTEGER NOT NULL DEFAULT 0, "
        f"tags_json {json_type} NOT NULL DEFAULT {json_arr}, "
        "archived_at TIMESTAMP, "
        f"created_at TIMESTAMP NOT NULL DEFAULT {now_expr}, "
        f"updated_at TIMESTAMP NOT NULL DEFAULT {now_expr}"
        ")",
    ]
    if "student_course_notes" in existing_tables:
        cols = _column_names(inspector, "student_course_notes")
        for col_name, col_ddl in (
            ("srs_interval_days", "INTEGER NOT NULL DEFAULT 0"),
            ("srs_repetitions", "INTEGER NOT NULL DEFAULT 0"),
            ("tags_json", f"{json_type} NOT NULL DEFAULT {json_arr}"),
            ("archived_at", "TIMESTAMP"),
        ):
            if col_name not in cols:
                statements.append(f"ALTER TABLE student_course_notes ADD COLUMN {col_name} {col_ddl}")
    statements.extend(
        [
            "CREATE INDEX IF NOT EXISTS ix_scn_user_dojo_item "
            "ON student_course_notes (user_id, dojo_id, module_index, item_id)",
            "CREATE INDEX IF NOT EXISTS ix_scn_user_srs "
            "ON student_course_notes (user_id, is_flashcard, srs_next_review_at)",
        ]
    )
    return statements


def _migrate_checkpoints_and_weekly_goals(_session, _inspector, dialect: str) -> list[str]:
    json_type, json_obj, json_arr, now_expr = _json_ddl_tokens(dialect)
    return [
        "CREATE TABLE IF NOT EXISTS lesson_checkpoints ("
        "id VARCHAR(48) PRIMARY KEY, "
        "dojo_id INTEGER NOT NULL REFERENCES dojos(dojo_id) ON DELETE CASCADE, "
        "module_index INTEGER NOT NULL DEFAULT 0, "
        "item_id VARCHAR(128) NOT NULL DEFAULT '', "
        "anchor_ref VARCHAR(160) NOT NULL DEFAULT '', "
        f"question_json {json_type} NOT NULL DEFAULT {json_obj}, "
        f"rubric_skill_tags_json {json_type} NOT NULL DEFAULT {json_arr}, "
        "author_id INTEGER REFERENCES users(id) ON DELETE SET NULL, "
        f"created_at TIMESTAMP NOT NULL DEFAULT {now_expr}"
        ")",
        "CREATE INDEX IF NOT EXISTS ix_lc_scope "
        "ON lesson_checkpoints (dojo_id, module_index, item_id)",
        "CREATE TABLE IF NOT EXISTS lesson_checkpoint_responses ("
        "id VARCHAR(48) PRIMARY KEY, "
        "checkpoint_id VARCHAR(48) NOT NULL REFERENCES lesson_checkpoints(id) ON DELETE CASCADE, "
        "user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, "
        f"answer_json {json_type} NOT NULL DEFAULT {json_obj}, "
        "is_correct BOOLEAN NOT NULL DEFAULT FALSE, "
        "attempts_count INTEGER NOT NULL DEFAULT 1, "
        f"answered_at TIMESTAMP NOT NULL DEFAULT {now_expr}"
        ")",
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_lcr_checkpoint_user "
        "ON lesson_checkpoint_responses (checkpoint_id, user_id)",
        "CREATE TABLE IF NOT EXISTS learning_weekly_goals ("
        "id VARCHAR(48) PRIMARY KEY, "
        "user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, "
        "dojo_id INTEGER REFERENCES dojos(dojo_id) ON DELETE CASCADE, "
        "target_minutes_per_week INTEGER NOT NULL DEFAULT 180, "
        "target_days_per_week SMALLINT NOT NULL DEFAULT 3, "
        f"preferred_weekdays_json {json_type} NOT NULL DEFAULT {json_arr}, "
        "streak_days INTEGER NOT NULL DEFAULT 0, "
        f"soft_deadlines_json {json_type} NOT NULL DEFAULT {json_obj}, "
        f"updated_at TIMESTAMP NOT NULL DEFAULT {now_expr}"
        ")",
        # Dual partial unique indexes prevent duplicate global (dojo_id IS NULL) rows under PG NULL != NULL semantics.
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_lwg_user_dojo "
        "ON learning_weekly_goals (user_id, dojo_id) WHERE dojo_id IS NOT NULL",
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_lwg_user_global "
        "ON learning_weekly_goals (user_id) WHERE dojo_id IS NULL",
    ]


def _migrate_lesson_anchor_discussions(_session, _inspector, dialect: str) -> list[str]:
    _, _, _, now_expr = _json_ddl_tokens(dialect)
    return [
        "CREATE TABLE IF NOT EXISTS lesson_anchor_discussions ("
        "id VARCHAR(48) PRIMARY KEY, "
        "dojo_id INTEGER NOT NULL REFERENCES dojos(dojo_id) ON DELETE CASCADE, "
        "module_index INTEGER NOT NULL DEFAULT 0, "
        "item_id VARCHAR(128) NOT NULL DEFAULT '', "
        "anchor_ref VARCHAR(160) NOT NULL DEFAULT '', "
        "parent_id VARCHAR(48) REFERENCES lesson_anchor_discussions(id) ON DELETE CASCADE, "
        "author_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, "
        "author_role VARCHAR(16) NOT NULL DEFAULT 'student', "
        "body_markdown TEXT NOT NULL DEFAULT '', "
        "is_pinned_by_teacher BOOLEAN NOT NULL DEFAULT FALSE, "
        "is_resolved BOOLEAN NOT NULL DEFAULT FALSE, "
        "upvotes_count INTEGER NOT NULL DEFAULT 0, "
        f"created_at TIMESTAMP NOT NULL DEFAULT {now_expr}, "
        f"updated_at TIMESTAMP NOT NULL DEFAULT {now_expr}"
        ")",
        "CREATE INDEX IF NOT EXISTS ix_lad_scope "
        "ON lesson_anchor_discussions (dojo_id, module_index, item_id, created_at DESC)",
    ]


def _migrate_postgres_coursera_fts_and_perf_indexes(session, inspector, dialect: str) -> list[str]:
    if dialect != "postgresql":
        return []
    existing_tables = set(inspector.get_table_names())
    statements: list[str] = []
    if "student_course_notes" in existing_tables:
        note_cols = _column_names(inspector, "student_course_notes")
        if "search_tsv" not in note_cols:
            statements.append("ALTER TABLE student_course_notes ADD COLUMN search_tsv TSVECTOR")
        statements.append(
            "CREATE INDEX IF NOT EXISTS ix_student_course_notes_search_tsv "
            "ON student_course_notes USING GIN (search_tsv)"
        )
        statements.append(
            "CREATE OR REPLACE FUNCTION aisecedu_update_student_notes_search_tsv() "
            "RETURNS trigger LANGUAGE plpgsql AS $fn$ "
            "BEGIN "
            "NEW.search_tsv := to_tsvector('simple', left(coalesce(NEW.quoted_text, '') || ' ' || coalesce(NEW.note_markdown, ''), 32768)); "
            "RETURN NEW; "
            "END "
            "$fn$"
        )
        trg_exists = session.execute(
            text(
                "SELECT 1 FROM pg_trigger "
                "WHERE tgname = 'trg_student_course_notes_search_tsv' "
                "AND tgrelid = to_regclass('student_course_notes') "
                "AND NOT tgisinternal"
            )
        ).first()
        if trg_exists is None:
            statements.append(
                "CREATE TRIGGER trg_student_course_notes_search_tsv "
                "BEFORE INSERT OR UPDATE OF quoted_text, note_markdown ON student_course_notes "
                "FOR EACH ROW EXECUTE FUNCTION aisecedu_update_student_notes_search_tsv()"
            )
    if "lesson_anchor_discussions" in existing_tables:
        disc_cols = _column_names(inspector, "lesson_anchor_discussions")
        if "search_tsv" not in disc_cols:
            statements.append("ALTER TABLE lesson_anchor_discussions ADD COLUMN search_tsv TSVECTOR")
        statements.append(
            "CREATE INDEX IF NOT EXISTS ix_lesson_anchor_discussions_search_tsv "
            "ON lesson_anchor_discussions USING GIN (search_tsv)"
        )
        statements.append(
            "CREATE OR REPLACE FUNCTION aisecedu_update_lesson_discussions_search_tsv() "
            "RETURNS trigger LANGUAGE plpgsql AS $fn$ "
            "BEGIN "
            "NEW.search_tsv := to_tsvector('simple', left(coalesce(NEW.body_markdown, ''), 32768)); "
            "RETURN NEW; "
            "END "
            "$fn$"
        )
        disc_trg_exists = session.execute(
            text(
                "SELECT 1 FROM pg_trigger "
                "WHERE tgname = 'trg_lesson_anchor_discussions_search_tsv' "
                "AND tgrelid = to_regclass('lesson_anchor_discussions') "
                "AND NOT tgisinternal"
            )
        ).first()
        if disc_trg_exists is None:
            statements.append(
                "CREATE TRIGGER trg_lesson_anchor_discussions_search_tsv "
                "BEFORE INSERT OR UPDATE OF body_markdown ON lesson_anchor_discussions "
                "FOR EACH ROW EXECUTE FUNCTION aisecedu_update_lesson_discussions_search_tsv()"
            )
    return statements


PERFORMANCE_INDEX_DEFINITIONS: tuple[tuple[str, str, str], ...] = (
    (
        "submissions",
        "ix_submissions_user_correct_date_chal",
        "ON submissions (user_id, date DESC) INCLUDE (challenge_id) "
        "WHERE type = 'correct' AND user_id IS NOT NULL",
    ),
    (
        "submissions",
        "ix_submissions_date_desc",
        "ON submissions (date DESC)",
    ),
    (
        "submissions",
        "ix_submissions_user_challenge",
        "ON submissions (user_id, challenge_id)",
    ),
    (
        "learning_attempts",
        "ix_learning_attempts_user_started_desc",
        "ON learning_attempts (user_id, started DESC)",
    ),
    (
        "learning_attempts",
        "ix_learning_attempts_user_active_started",
        "ON learning_attempts (user_id, started DESC) WHERE status = 'ACTIVE'",
    ),
    (
        "learning_attempts",
        "ix_learning_attempts_dojo_status_started",
        "ON learning_attempts (dojo_id, status, started DESC)",
    ),
    (
        "model_invocations",
        "ix_model_invocations_created_desc",
        "ON model_invocations (created DESC)",
    ),
    (
        "teaching_job_outbox",
        "ix_teaching_job_outbox_unpublished_created",
        "ON teaching_job_outbox (created ASC) WHERE published IS NULL",
    ),
    (
        "teaching_jobs",
        "ix_teaching_jobs_owner_active_updated",
        "ON teaching_jobs (owner_id, status, updated DESC) "
        "WHERE status IN ('QUEUED', 'RUNNING', 'RETRYING', 'CANCEL_REQUESTED')",
    ),
    (
        "teaching_jobs",
        "ix_teaching_jobs_failed_completed",
        "ON teaching_jobs (completed DESC) WHERE status = 'FAILED'",
    ),
    (
        "teaching_agent_actions",
        "ix_teaching_agent_actions_actor_pending",
        "ON teaching_agent_actions (actor_id, status) "
        "WHERE status IN ('PLANNED', 'PENDING', 'WAITING_APPROVAL')",
    ),
    (
        "teaching_agent_threads",
        "ix_teaching_agent_threads_user_active_updated",
        "ON teaching_agent_threads (user_id, updated DESC) WHERE status = 'ACTIVE'",
    ),
    (
        "teaching_agent_messages",
        "ix_teaching_agent_messages_thread_assistant_created",
        "ON teaching_agent_messages (thread_id, created DESC) WHERE role = 'assistant'",
    ),
    (
        "teaching_agent_messages",
        "ix_teaching_agent_messages_user_assistant_created",
        "ON teaching_agent_messages (user_id, created DESC) WHERE role = 'assistant'",
    ),
    (
        "teaching_agent_event_outbox",
        "ix_agent_event_outbox_thread_type_call",
        "ON teaching_agent_event_outbox (thread_id, event_type, ((payload->>'callId')))",
    ),
    (
        "learning_audit_events",
        "ix_learning_audit_events_actor_action_created",
        "ON learning_audit_events (actor_id, action, created DESC)",
    ),
    (
        "dojos",
        "ix_dojos_data_type",
        "ON dojos ((data->>'type'))",
    ),
    (
        "dojos",
        "ix_dojos_data_join_code",
        "ON dojos ((data->>'join_code')) WHERE data ? 'join_code'",
    ),
    (
        "workspace_tokens",
        "ix_workspace_tokens_user_id",
        "ON workspace_tokens (user_id)",
    ),
    (
        "material_asset_copies",
        "ix_material_asset_copies_owner_id",
        "ON material_asset_copies (owner_id)",
    ),
    (
        "rainier_identities",
        "ix_rainier_identities_user_id",
        "ON rainier_identities (user_id)",
    ),
    (
        "rainier_submissions",
        "ix_rainier_submissions_assessment_id",
        "ON rainier_submissions (assessment_id)",
    ),
    (
        "teaching_session_events",
        "ix_teaching_session_events_actor_id",
        "ON teaching_session_events (actor_id) WHERE actor_id IS NOT NULL",
    ),
    (
        "learning_appeals",
        "ix_learning_appeals_reviewer_id",
        "ON learning_appeals (reviewer_id) WHERE reviewer_id IS NOT NULL",
    ),
    (
        "survey_responses",
        "ix_survey_responses_dojo_user",
        "ON survey_responses (dojo_id, user_id)",
    ),
)


def performance_index_statements(
    *,
    concurrent: bool = True,
    existing_tables: set[str] | None = None,
) -> list[str]:
    modifier = "CONCURRENTLY " if concurrent else ""
    statements: list[str] = []
    for table_name, index_name, clause in PERFORMANCE_INDEX_DEFINITIONS:
        if existing_tables is not None and table_name not in existing_tables:
            continue
        statements.append(f"CREATE INDEX {modifier}IF NOT EXISTS {index_name} {clause}")
    return statements


def _migrate_performance_indexes(_session, inspector, _dialect: str) -> list[str]:
    existing_tables = set(inspector.get_table_names())
    return performance_index_statements(concurrent=False, existing_tables=existing_tables)


COURSERA_CONCURRENT_INDEX_DEFINITIONS: tuple[tuple[str, str, str], ...] = (
    (
        "student_course_notes",
        "ix_student_course_notes_search_tsv",
        "ON student_course_notes USING GIN (search_tsv)",
    ),
    (
        "lesson_anchor_discussions",
        "ix_lesson_anchor_discussions_search_tsv",
        "ON lesson_anchor_discussions USING GIN (search_tsv)",
    ),
)


def apply_concurrent_indexes(engine) -> list[str]:
    """Execute performance indexes outside a transaction using AUTOCOMMIT."""

    if engine.dialect.name != "postgresql":
        return []
    inspector = inspect(engine)
    existing_tables = set(inspector.get_table_names())
    statements = performance_index_statements(
        concurrent=True,
        existing_tables=existing_tables,
    )
    for table_name, index_name, clause in COURSERA_CONCURRENT_INDEX_DEFINITIONS:
        if table_name in existing_tables:
            statements.append(f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {index_name} {clause}")
    executed: list[str] = []
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        for stmt in statements:
            validated = assert_additive_sql(stmt)
            conn.execute(text(validated))
            executed.append(validated)
    return executed


ADDITIVE_MIGRATIONS: tuple[AdditiveMigration, ...] = (
    AdditiveMigration(
        version="0001_teaching_agent_threads_pin_archive",
        name="Add pinned and archived_at columns and indexes to teaching_agent_threads",
        postgres_only=False,
        target_table="teaching_agent_threads",
        canonical_spec=(
            "teaching_agent_threads:+pinned,+archived_at,"
            "+ix_teaching_agent_threads_pinned,+ix_teaching_agent_threads_archived_at"
        ),
        statements_fn=_migrate_thread_pin_archive,
    ),
    AdditiveMigration(
        version="0002_teaching_artifacts_sort_order",
        name="Add sort_order column and composite course index to teaching_artifacts",
        postgres_only=False,
        target_table="teaching_artifacts",
        canonical_spec="teaching_artifacts:+sort_order,+ix_teaching_artifacts_course_order",
        statements_fn=_migrate_artifact_sort_order,
    ),
    AdditiveMigration(
        version="0003_teaching_materials_nullable_dojo_id",
        name="Allow nullable dojo_id on teaching_materials in PostgreSQL",
        postgres_only=True,
        target_table="teaching_materials",
        canonical_spec="teaching_materials:dojo_id:drop_not_null",
        statements_fn=_migrate_materials_nullable_dojo_id,
    ),
    AdditiveMigration(
        version="0004_teaching_agent_skills_invocable_flags",
        name="Add model_invocable and user_invocable columns to teaching_agent_skills",
        postgres_only=False,
        target_table="teaching_agent_skills",
        canonical_spec="teaching_agent_skills:+model_invocable,+user_invocable",
        statements_fn=_migrate_skills_invocable_flags,
    ),
    AdditiveMigration(
        version="0005_model_invocations_deferrable_fk",
        name="Mark model_invocations_artifact_revision_id_fkey deferrable initially deferred",
        postgres_only=True,
        target_table="model_invocations",
        canonical_spec="model_invocations:artifact_revision_id_fkey:deferrable_initially_deferred",
        statements_fn=_migrate_model_invocations_deferrable_fk,
    ),
    AdditiveMigration(
        version="0006_performance_covering_and_fk_indexes",
        name="Add 25 covering, partial, JSONB, and FK performance indexes",
        postgres_only=True,
        target_table="submissions",
        canonical_spec=",".join(
            f"{table}:{name}" for table, name, _ in PERFORMANCE_INDEX_DEFINITIONS
        ),
        statements_fn=_migrate_performance_indexes,
    ),
    AdditiveMigration(
        version="0006_teaching_threads_project_and_dag_pointers",
        name="Create teaching_course_projects and add project/DAG/canvas pointers to threads",
        postgres_only=False,
        target_table="teaching_agent_threads",
        canonical_spec=(
            "teaching_course_projects:+table;teaching_agent_threads:"
            "+project_id,+active_leaf_message_id,+active_artifact_id,+active_artifact_revision"
        ),
        statements_fn=_migrate_threads_project_and_dag_pointers,
    ),
    AdditiveMigration(
        version="0007_teaching_artifact_revisions_cocreate_v4",
        name="Add source_message_id, diff_summary, lint/sandbox reports, and published_target",
        postgres_only=False,
        target_table="teaching_artifact_revisions",
        canonical_spec=(
            "teaching_artifact_revisions:+source_message_id,+diff_summary,"
            "+lint_report_json,+sandbox_verify_report_json,+published_target"
        ),
        statements_fn=_migrate_artifact_revisions_cocreate_v4,
    ),
    AdditiveMigration(
        version="0008_teaching_messages_dag_columns",
        name="Add DAG tree columns, reasoning/tool/pill JSON columns, and artifact pointer",
        postgres_only=False,
        target_table="teaching_agent_messages",
        canonical_spec=(
            "teaching_agent_messages:+parent_message_id,+branch_index,+status,"
            "+reasoning_trace_json,+tool_calls_json,+context_pills_json,+artifact_revision_id"
        ),
        statements_fn=_migrate_messages_dag_columns,
    ),
    AdditiveMigration(
        version="0009_user_preferences_shortcuts",
        name="Add shortcuts_json column to user_account_preferences",
        postgres_only=False,
        target_table="user_account_preferences",
        canonical_spec="user_account_preferences:+shortcuts_json",
        statements_fn=_migrate_user_preferences_shortcuts,
    ),
    AdditiveMigration(
        version="0010_postgres_cocreate_fts_and_deferrable_fk",
        name="Add PostgreSQL TSVECTOR GIN indexes, FTS triggers, and deferrable revision FK",
        postgres_only=True,
        target_table="teaching_agent_messages",
        canonical_spec=(
            "teaching_agent_threads:+search_tsv;teaching_agent_messages:+search_tsv;"
            "teaching_artifact_revisions:+fk_artifact_rev_source_message"
        ),
        statements_fn=_migrate_postgres_cocreate_fts_and_deferrable_fk,
    ),
    AdditiveMigration(
        version="0011_learning_item_progress_and_resume",
        name="Create learning_item_progress table and resume indexes",
        postgres_only=False,
        target_table="users",
        canonical_spec="learning_item_progress:+table,+uq_lip_user_item,+ix_lip_user_recent,+ix_lip_user_dojo",
        statements_fn=_migrate_learning_item_progress,
    ),
    AdditiveMigration(
        version="0012_student_course_notes_and_flashcards",
        name="Create student_course_notes table and SRS flashcard indexes",
        postgres_only=False,
        target_table="users",
        canonical_spec="student_course_notes:+table,+ix_scn_user_dojo_item,+ix_scn_user_srs",
        statements_fn=_migrate_student_course_notes,
    ),
    AdditiveMigration(
        version="0013_lesson_checkpoints_and_weekly_goals",
        name="Create lesson_checkpoints, responses, and learning_weekly_goals with dual partial unique indexes",
        postgres_only=False,
        target_table="users",
        canonical_spec=(
            "lesson_checkpoints:+table;lesson_checkpoint_responses:+table,+uq_lcr_checkpoint_user;"
            "learning_weekly_goals:+table,+uq_lwg_user_dojo,+uq_lwg_user_global"
        ),
        statements_fn=_migrate_checkpoints_and_weekly_goals,
    ),
    AdditiveMigration(
        version="0014_lesson_anchor_discussions",
        name="Create lesson_anchor_discussions table and scope index",
        postgres_only=False,
        target_table="users",
        canonical_spec="lesson_anchor_discussions:+table,+ix_lad_scope",
        statements_fn=_migrate_lesson_anchor_discussions,
    ),
    AdditiveMigration(
        version="0015_postgres_coursera_fts_and_perf_indexes",
        name="Add PostgreSQL TSVECTOR GIN indexes and FTS triggers for notes and discussions",
        postgres_only=True,
        target_table="student_course_notes",
        canonical_spec="student_course_notes:+search_tsv,+gin;lesson_anchor_discussions:+search_tsv,+gin",
        statements_fn=_migrate_postgres_coursera_fts_and_perf_indexes,
    ),
)
import importlib.util as _ilu, pathlib as _pl, sys as _sys
_gm_spec = _ilu.spec_from_file_location("_grading_migrations", _pl.Path(__file__).parent / "grading" / "migrations.py")
_gm_mod = _ilu.module_from_spec(_gm_spec); _sys.modules[_gm_spec.name] = _gm_mod; _gm_spec.loader.exec_module(_gm_mod); ADDITIVE_MIGRATIONS = (*ADDITIVE_MIGRATIONS, *_gm_mod.build_grading_migrations(AdditiveMigration))


def _ensure_migrations_table(session) -> None:
    ddl = assert_additive_sql(
        f"CREATE TABLE IF NOT EXISTS {MIGRATIONS_TABLE} ("
        "version VARCHAR(64) PRIMARY KEY, "
        "name VARCHAR(160) NOT NULL, "
        "checksum VARCHAR(64) NOT NULL, "
        "applied_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP"
        ")"
    )
    session.execute(text(ddl))


def run_additive_migrations(session, *, include_postgres_fk: bool = True) -> list[str]:
    """Run any unapplied additive plugin migrations idempotently and return applied versions."""

    connection = session.connection()
    dialect = connection.dialect.name
    _ensure_migrations_table(session)

    applied_rows = session.execute(
        text(f"SELECT version FROM {MIGRATIONS_TABLE}")
    ).fetchall()
    applied_versions = {row[0] for row in applied_rows}

    inspector = inspect(connection)
    table_names = set(inspector.get_table_names())
    newly_applied: list[str] = []

    for migration in ADDITIVE_MIGRATIONS:
        if migration.version == "0005_model_invocations_deferrable_fk" and not include_postgres_fk:
            continue
        if migration.postgres_only and dialect != "postgresql":
            continue
        if migration.version in applied_versions:
            if (
                migration.version == "0010_postgres_cocreate_fts_and_deferrable_fk"
                and dialect == "postgresql"
                and include_postgres_fk
            ):
                for stmt in _deferrable_artifact_source_message_fk_statements(
                    session, table_names
                ):
                    session.execute(text(assert_additive_sql(stmt)))
            continue
        if migration.target_table not in table_names:
            continue

        if migration.version == "0010_postgres_cocreate_fts_and_deferrable_fk":
            statements = _migrate_postgres_cocreate_fts_and_deferrable_fk(
                session,
                inspector,
                dialect,
                include_postgres_fk=include_postgres_fk,
            )
        else:
            statements = migration.statements_fn(session, inspector, dialect)
        for stmt in statements:
            validated = assert_additive_sql(stmt)
            session.execute(text(validated))
        inspector = inspect(connection)
        table_names = set(inspector.get_table_names())

        session.execute(
            text(
                f"INSERT INTO {MIGRATIONS_TABLE} (version, name, checksum) "
                "VALUES (:version, :name, :checksum)"
            ),
            {
                "version": migration.version,
                "name": migration.name,
                "checksum": migration.checksum,
            },
        )
        applied_versions.add(migration.version)
        newly_applied.append(migration.version)

    return newly_applied


def list_applied_migrations(session) -> list[dict]:
    """Return recorded additive migrations in version order without mutating state."""

    connection = session.connection()
    inspector = inspect(connection)
    if MIGRATIONS_TABLE not in set(inspector.get_table_names()):
        return []
    rows = session.execute(
        text(
            f"SELECT version, name, checksum, applied_at "
            f"FROM {MIGRATIONS_TABLE} ORDER BY version ASC"
        )
    ).fetchall()
    result = []
    for version, name, checksum, applied_at in rows:
        result.append(
            {
                "version": version,
                "name": name,
                "checksum": checksum,
                "appliedAt": applied_at.isoformat() if hasattr(applied_at, "isoformat") else str(applied_at),
            }
        )
    return result
