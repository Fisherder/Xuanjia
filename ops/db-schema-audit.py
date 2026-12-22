#!/usr/bin/env python3
"""Read-only database schema and additive migration audit for AISecEdu."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys

from sqlalchemy import inspect, text


def _load_env_json(env_json_path: str | None) -> None:
    os.environ.setdefault("USER", "ctfd")
    if not env_json_path:
        return
    path = Path(env_json_path)
    if not path.is_file():
        raise FileNotFoundError(f"Env JSON not found: {env_json_path}")
    payload = json.loads(path.read_text(encoding="utf-8"))
    for key, value in payload.items():
        if isinstance(value, str):
            os.environ.setdefault(key, value)


def _create_app():
    if Path("/opt/CTFd").is_dir() and "/opt/CTFd" not in sys.path:
        sys.path.insert(0, "/opt/CTFd")
    try:
        import aisecedu_develop_wsgi

        return aisecedu_develop_wsgi.app
    except ImportError:
        from CTFd import create_app

        return create_app()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Audit CTFd / dojo_plugin database schema without mutating data.")
    parser.add_argument("--env-json", default=None, help="Optional path to app-env.json when running inside a container.")
    args = parser.parse_args(argv)

    _load_env_json(args.env_json)
    app = _create_app()

    from CTFd.models import db
    from CTFd.plugins.dojo_plugin.db_migrations import (
        ADDITIVE_MIGRATIONS,
        list_applied_migrations,
    )

    with app.app_context():
        try:
            inspector = inspect(db.engine)
            dialect = db.engine.dialect.name
            actual_tables = sorted(inspector.get_table_names())
            actual_table_set = set(actual_tables)
            expected_tables = sorted(db.metadata.tables.keys())
            expected_table_set = set(expected_tables)

            missing_tables = sorted(expected_table_set - actual_table_set)
            extra_tables = sorted(actual_table_set - expected_table_set)

            missing_columns: dict[str, list[str]] = {}
            for table in sorted(expected_table_set & actual_table_set):
                expected_cols = {col.name for col in db.metadata.tables[table].columns}
                actual_cols = {col["name"] for col in inspector.get_columns(table)}
                diff = sorted(expected_cols - actual_cols)
                if diff:
                    missing_columns[table] = diff

            alembic_version = None
            if "alembic_version" in actual_table_set:
                row = db.session.execute(text("SELECT version_num FROM alembic_version LIMIT 1")).first()
                alembic_version = row[0] if row else None

            applied_migrations = list_applied_migrations(db.session)
            applied_versions = {item["version"] for item in applied_migrations}
            pending_migrations = [
                migration.version
                for migration in ADDITIVE_MIGRATIONS
                if not (migration.postgres_only and dialect != "postgresql")
                and migration.target_table in actual_table_set
                and migration.version not in applied_versions
            ]

            fk_deferrable = None
            if dialect == "postgresql":
                fk_row = db.session.execute(
                    text(
                        "SELECT condeferrable, condeferred FROM pg_constraint "
                        "WHERE conname = 'model_invocations_artifact_revision_id_fkey'"
                    )
                ).first()
                fk_deferrable = bool(fk_row and fk_row[0] and fk_row[1])
        finally:
            db.session.rollback()

    status = "PASS" if (not missing_tables and not missing_columns and not pending_migrations) else "FAIL"
    report = {
        "status": status,
        "dialect": dialect,
        "alembicVersion": alembic_version,
        "tableCount": len(actual_tables),
        "expectedTableCount": len(expected_tables),
        "missingTables": missing_tables,
        "extraTables": extra_tables,
        "missingColumns": missing_columns,
        "appliedMigrations": applied_migrations,
        "pendingMigrations": pending_migrations,
        "modelInvocationsFkDeferrable": fk_deferrable,
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if status == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
