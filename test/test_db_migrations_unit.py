"""Unit tests for additive schema migrations and guardrails."""

from __future__ import annotations

import importlib.util
from pathlib import Path
import sys

import pytest
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import Session


ROOT = Path(__file__).resolve().parents[1]


def _load_db_migrations():
    spec = importlib.util.spec_from_file_location(
        "aisecedu_db_migrations", ROOT / "dojo_plugin" / "db_migrations.py"
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


db_migrations = _load_db_migrations()


@pytest.mark.parametrize(
    "sql",
    [
        "DROP TABLE discord_users",
        "drop table if exists teaching_sessions;",
        "DROP COLUMN pinned",
        "TRUNCATE TABLE teaching_jobs",
        "ALTER TABLE teaching_artifacts DROP COLUMN title",
        "ALTER TABLE model_invocations DROP CONSTRAINT model_invocations_artifact_revision_id_fkey",
        "-- harmless comment\nDROP TABLE users",
        "/* block */ alter table foo drop bar",
        "   ",
        "-- only comment",
    ],
)
def test_assert_additive_sql_rejects_destructive_statements(sql):
    with pytest.raises(db_migrations.UnsafeMigrationError):
        db_migrations.assert_additive_sql(sql)


@pytest.mark.parametrize(
    "sql",
    [
        "CREATE TABLE IF NOT EXISTS aisecedu_schema_migrations (version VARCHAR(64) PRIMARY KEY)",
        "ALTER TABLE teaching_agent_threads ADD COLUMN pinned BOOLEAN NOT NULL DEFAULT FALSE",
        "CREATE INDEX IF NOT EXISTS ix_teaching_artifacts_course_order ON teaching_artifacts (dojo_id, module_index, sort_order)",
        "ALTER TABLE teaching_materials ALTER COLUMN dojo_id DROP NOT NULL",
        "ALTER TABLE model_invocations ALTER CONSTRAINT model_invocations_artifact_revision_id_fkey DEFERRABLE INITIALLY DEFERRED",
    ],
)
def test_assert_additive_sql_allows_additive_ddl(sql):
    assert db_migrations.assert_additive_sql(sql) == sql.strip()


def test_run_additive_migrations_applies_and_is_idempotent():
    engine = create_engine("sqlite:///:memory:")
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE users (id INTEGER PRIMARY KEY, name VARCHAR(64))"))
        conn.execute(text("CREATE TABLE dojos (dojo_id INTEGER PRIMARY KEY, id VARCHAR(32))"))
        conn.execute(text("CREATE TABLE teaching_agent_threads (id VARCHAR(48) PRIMARY KEY, updated TIMESTAMP)"))
        conn.execute(
            text(
                "CREATE TABLE teaching_artifacts ("
                "id VARCHAR(48) PRIMARY KEY, dojo_id INTEGER, module_index INTEGER)"
            )
        )
        conn.execute(text("CREATE TABLE teaching_artifact_revisions (id VARCHAR(48) PRIMARY KEY)"))
        conn.execute(
            text(
                "CREATE TABLE teaching_agent_messages ("
                "id INTEGER PRIMARY KEY, thread_id VARCHAR(48), role VARCHAR(16), content TEXT)"
            )
        )
        conn.execute(text("CREATE TABLE teaching_agent_skills (id VARCHAR(48) PRIMARY KEY)"))
        conn.execute(text("CREATE TABLE user_account_preferences (user_id INTEGER PRIMARY KEY)"))
        conn.execute(text("CREATE TABLE discord_users (id INTEGER PRIMARY KEY)"))

    with Session(engine) as session:
        first = db_migrations.run_additive_migrations(session, include_postgres_fk=False)
        session.commit()
        assert first == [
            "0001_teaching_agent_threads_pin_archive",
            "0002_teaching_artifacts_sort_order",
            "0004_teaching_agent_skills_invocable_flags",
            "0006_teaching_threads_project_and_dag_pointers",
            "0007_teaching_artifact_revisions_cocreate_v4",
            "0008_teaching_messages_dag_columns",
            "0009_user_preferences_shortcuts",
            "0011_learning_item_progress_and_resume",
            "0012_student_course_notes_and_flashcards",
            "0013_lesson_checkpoints_and_weekly_goals",
            "0014_lesson_anchor_discussions",
        ]

        second = db_migrations.run_additive_migrations(session, include_postgres_fk=False)
        session.commit()
        assert second == []

        applied = db_migrations.list_applied_migrations(session)
        assert [row["version"] for row in applied] == first
        assert all(len(row["checksum"]) == 64 for row in applied)

    insp = inspect(engine)
    tables = set(insp.get_table_names())
    assert "aisecedu_schema_migrations" in tables
    assert "teaching_course_projects" in tables
    assert "discord_users" in tables
    assert {
        "learning_item_progress",
        "student_course_notes",
        "lesson_checkpoints",
        "lesson_checkpoint_responses",
        "learning_weekly_goals",
        "lesson_anchor_discussions",
    } <= tables
    assert {
        "pinned",
        "archived_at",
        "project_id",
        "active_leaf_message_id",
        "active_artifact_id",
        "active_artifact_revision",
    } <= {c["name"] for c in insp.get_columns("teaching_agent_threads")}
    assert "sort_order" in {c["name"] for c in insp.get_columns("teaching_artifacts")}
    assert {
        "source_message_id",
        "diff_summary",
        "lint_report_json",
        "sandbox_verify_report_json",
        "published_target",
    } <= {c["name"] for c in insp.get_columns("teaching_artifact_revisions")}
    assert {
        "parent_message_id",
        "branch_index",
        "status",
        "reasoning_trace_json",
        "tool_calls_json",
        "context_pills_json",
        "artifact_revision_id",
    } <= {c["name"] for c in insp.get_columns("teaching_agent_messages")}
    assert {"model_invocable", "user_invocable"} <= {c["name"] for c in insp.get_columns("teaching_agent_skills")}
    assert "shortcuts_json" in {c["name"] for c in insp.get_columns("user_account_preferences")}
    assert {
        "id",
        "owner_id",
        "dojo_id",
        "custom_instructions",
        "pinned_material_ids",
        "icon_color",
        "created",
        "updated",
    } <= {c["name"] for c in insp.get_columns("teaching_course_projects")}


def test_postgres_0010_dialect_isolation_and_sql_file_is_additive():
    m0010 = next(
        m for m in db_migrations.ADDITIVE_MIGRATIONS
        if m.version == "0010_postgres_cocreate_fts_and_deferrable_fk"
    )
    assert m0010.postgres_only is True

    class FakeInspector:
        def get_table_names(self):
            return ["teaching_agent_threads", "teaching_agent_messages", "teaching_artifact_revisions"]

        def get_columns(self, _table):
            return [{"name": "id"}]

    class FakeSession:
        def execute(self, _stmt):
            class _Res:
                def first(self):
                    return None
            return _Res()

    assert db_migrations._migrate_postgres_cocreate_fts_and_deferrable_fk(
        FakeSession(), FakeInspector(), "sqlite", include_postgres_fk=True
    ) == []

    pg_no_fk = db_migrations._migrate_postgres_cocreate_fts_and_deferrable_fk(
        FakeSession(), FakeInspector(), "postgresql", include_postgres_fk=False
    )
    assert any("USING GIN (search_tsv)" in s for s in pg_no_fk)
    assert any("aisecedu_update_thread_search_tsv" in s for s in pg_no_fk)
    assert any("aisecedu_update_message_search_tsv" in s for s in pg_no_fk)
    assert not any("fk_artifact_rev_source_message" in s for s in pg_no_fk)
    for stmt in pg_no_fk:
        db_migrations.assert_additive_sql(stmt)

    pg_with_fk = db_migrations._migrate_postgres_cocreate_fts_and_deferrable_fk(
        FakeSession(), FakeInspector(), "postgresql", include_postgres_fk=True
    )
    assert any(
        "fk_artifact_rev_source_message" in s and "DEFERRABLE INITIALLY DEFERRED" in s
        for s in pg_with_fk
    )
    for stmt in pg_with_fk:
        db_migrations.assert_additive_sql(stmt)

    sql_path = ROOT / "db" / "migrations" / "20261216_ai_cocreate_chatgpt_parity.sql"
    assert sql_path.is_file()
    db_migrations.assert_additive_sql(sql_path.read_text(encoding="utf-8"))


def test_coursera_0013_dual_partial_unique_indexes_and_0015_postgres_fts():
    engine = create_engine("sqlite:///:memory:")
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE users (id INTEGER PRIMARY KEY)"))
        conn.execute(text("CREATE TABLE dojos (dojo_id INTEGER PRIMARY KEY)"))

    with Session(engine) as session:
        applied = db_migrations.run_additive_migrations(session, include_postgres_fk=False)
        session.commit()
        assert applied == [
            "0011_learning_item_progress_and_resume",
            "0012_student_course_notes_and_flashcards",
            "0013_lesson_checkpoints_and_weekly_goals",
            "0014_lesson_anchor_discussions",
        ]

        session.execute(text("INSERT INTO users (id) VALUES (1)"))
        session.execute(text("INSERT INTO dojos (dojo_id) VALUES (10), (20)"))
        session.execute(
            text("INSERT INTO learning_weekly_goals (id, user_id, dojo_id) VALUES ('g_global_1', 1, NULL)")
        )
        session.execute(
            text("INSERT INTO learning_weekly_goals (id, user_id, dojo_id) VALUES ('g_d10', 1, 10)")
        )
        session.execute(
            text("INSERT INTO learning_weekly_goals (id, user_id, dojo_id) VALUES ('g_d20', 1, 20)")
        )
        session.commit()

        from sqlalchemy.exc import IntegrityError

        with pytest.raises(IntegrityError):
            session.execute(
                text("INSERT INTO learning_weekly_goals (id, user_id, dojo_id) VALUES ('g_global_dup', 1, NULL)")
            )
            session.commit()
        session.rollback()

        with pytest.raises(IntegrityError):
            session.execute(
                text("INSERT INTO learning_weekly_goals (id, user_id, dojo_id) VALUES ('g_d10_dup', 1, 10)")
            )
            session.commit()
        session.rollback()

    m0015 = next(
        m for m in db_migrations.ADDITIVE_MIGRATIONS
        if m.version == "0015_postgres_coursera_fts_and_perf_indexes"
    )
    assert m0015.postgres_only is True

    class FakeInspector:
        def get_table_names(self):
            return ["student_course_notes", "lesson_anchor_discussions"]

        def get_columns(self, _table):
            return [{"name": "id"}]

    class FakeSession:
        def execute(self, _stmt):
            class _Res:
                def first(self):
                    return None
            return _Res()

    assert db_migrations._migrate_postgres_coursera_fts_and_perf_indexes(
        FakeSession(), FakeInspector(), "sqlite"
    ) == []

    pg_stmts = db_migrations._migrate_postgres_coursera_fts_and_perf_indexes(
        FakeSession(), FakeInspector(), "postgresql"
    )
    assert any("ix_student_course_notes_search_tsv" in s and "USING GIN (search_tsv)" in s for s in pg_stmts)
    assert any("ix_lesson_anchor_discussions_search_tsv" in s and "USING GIN (search_tsv)" in s for s in pg_stmts)
    assert any("aisecedu_update_student_notes_search_tsv" in s for s in pg_stmts)
    assert any("aisecedu_update_lesson_discussions_search_tsv" in s for s in pg_stmts)
    for stmt in pg_stmts:
        db_migrations.assert_additive_sql(stmt)

    sql_path = ROOT / "db" / "migrations" / "20261217_platform_ui_v4_coursera.sql"
    assert sql_path.is_file()
    sql_text = sql_path.read_text(encoding="utf-8")
    db_migrations.assert_additive_sql(sql_text)
    assert "uq_lwg_user_dojo" in sql_text
    assert "uq_lwg_user_global" in sql_text


def test_plugin_init_wires_additive_migrations_without_dropping_tables():
    init_source = (ROOT / "dojo_plugin" / "__init__.py").read_text(encoding="utf-8")
    start = init_source.index("def create_database_schema():")
    end = init_source.index("class DojoChallenge(BaseChallenge):")
    body = init_source[start:end]
    assert "run_additive_migrations" in body
    assert "_drop_removed_platform_tables" not in body
