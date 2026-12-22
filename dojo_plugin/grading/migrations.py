from __future__ import annotations

from dataclasses import dataclass
import hashlib
from typing import Callable


@dataclass(frozen=True)
class GradingAdditiveMigration:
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


def _jt(dialect: str) -> str:
    return "JSONB" if dialect == "postgresql" else "TEXT"


def _bt(dialect: str) -> str:
    return "BYTEA" if dialect == "postgresql" else "BLOB"


def _pk_big(dialect: str) -> str:
    return "BIGSERIAL PRIMARY KEY" if dialect == "postgresql" else "INTEGER PRIMARY KEY AUTOINCREMENT"


def _col_names(inspector, table_name: str) -> set[str]:
    if table_name not in set(inspector.get_table_names()):
        return set()
    return {col["name"] for col in inspector.get_columns(table_name)}


def _migrate_0016_material_anchors_and_kg(_session, _inspector, dialect: str) -> list[str]:
    jt, bt, pk = _jt(dialect), _bt(dialect), _pk_big(dialect)
    return [
        f"""CREATE TABLE IF NOT EXISTS grading_material_anchors (
            id VARCHAR(32) PRIMARY KEY,
            material_id VARCHAR(48) NOT NULL,
            revision_id VARCHAR(48) NOT NULL,
            dojo_id INTEGER,
            locator_key VARCHAR(96) NOT NULL,
            block_type VARCHAR(32) NOT NULL DEFAULT 'paragraph',
            page_number INTEGER,
            section_path {jt} NOT NULL DEFAULT '[]',
            source_locator {jt} NOT NULL DEFAULT '{{}}',
            content TEXT NOT NULL,
            content_sha256 VARCHAR(64) NOT NULL,
            student_disclosable BOOLEAN NOT NULL DEFAULT TRUE,
            embedding_fp16 {bt},
            created TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""",
        "CREATE INDEX IF NOT EXISTS ix_gma_material_rev ON grading_material_anchors (material_id, revision_id)",
        "CREATE INDEX IF NOT EXISTS ix_gma_dojo_disclosable ON grading_material_anchors (dojo_id, student_disclosable)",
        "CREATE INDEX IF NOT EXISTS ix_gma_locator_key ON grading_material_anchors (locator_key)",
        f"""CREATE TABLE IF NOT EXISTS grading_concept_nodes (
            id VARCHAR(48) PRIMARY KEY,
            dojo_id INTEGER NOT NULL,
            node_type VARCHAR(32) NOT NULL,
            code VARCHAR(96) NOT NULL,
            title VARCHAR(240) NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            metadata {jt} NOT NULL DEFAULT '{{}}',
            created TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""",
        "CREATE INDEX IF NOT EXISTS ix_gcn_dojo_type_code ON grading_concept_nodes (dojo_id, node_type, code)",
        f"""CREATE TABLE IF NOT EXISTS grading_concept_edges (
            id {pk},
            dojo_id INTEGER NOT NULL,
            source_node_id VARCHAR(48) NOT NULL,
            target_node_id VARCHAR(48),
            target_anchor_id VARCHAR(32),
            target_probe_id VARCHAR(96),
            edge_type VARCHAR(32) NOT NULL,
            weight DOUBLE PRECISION NOT NULL DEFAULT 1.0,
            created TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""",
        "CREATE INDEX IF NOT EXISTS ix_gce_dojo_type ON grading_concept_edges (dojo_id, edge_type)",
        "CREATE INDEX IF NOT EXISTS ix_gce_probe ON grading_concept_edges (target_probe_id) WHERE target_probe_id IS NOT NULL",
    ]


def _migrate_0016b_material_anchors_pg_fts(_session, inspector, dialect: str) -> list[str]:
    if dialect != "postgresql":
        return []
    cols = _col_names(inspector, "grading_material_anchors")
    stmts: list[str] = []
    if "search_tsv" not in cols:
        stmts.append(
            "ALTER TABLE grading_material_anchors ADD COLUMN search_tsv TSVECTOR "
            "GENERATED ALWAYS AS (to_tsvector('simple', coalesce(locator_key, '') || ' ' || coalesce(content, ''))) STORED"
        )
    stmts.append(
        "CREATE INDEX IF NOT EXISTS ix_grading_material_anchors_search_tsv "
        "ON grading_material_anchors USING GIN (search_tsv)"
    )
    return stmts


def _migrate_0017_rubric_versions(_session, _inspector, dialect: str) -> list[str]:
    jt = _jt(dialect)
    return [
        f"""CREATE TABLE IF NOT EXISTS grading_rubric_versions (
            id VARCHAR(48) PRIMARY KEY,
            rubric_id VARCHAR(64) NOT NULL,
            dojo_id INTEGER NOT NULL,
            challenge_id INTEGER NOT NULL,
            version INTEGER NOT NULL DEFAULT 1,
            status VARCHAR(24) NOT NULL DEFAULT 'DRAFT',
            scoring_mode VARCHAR(24) NOT NULL DEFAULT 'SINGLE_TRACK',
            disclosure_mode VARCHAR(32) NOT NULL DEFAULT 'IMMEDIATE_COACHING',
            dsl_json {jt} NOT NULL,
            dsl_sha256 VARCHAR(64) NOT NULL,
            standards_digest VARCHAR(64) NOT NULL,
            calibration_report {jt},
            calibration_passed BOOLEAN NOT NULL DEFAULT FALSE,
            created_by INTEGER,
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            published_at TIMESTAMP
        )""",
        "CREATE INDEX IF NOT EXISTS ix_grv_challenge_status ON grading_rubric_versions (challenge_id, status, version)",
        "CREATE INDEX IF NOT EXISTS ix_grv_dojo ON grading_rubric_versions (dojo_id, rubric_id)",
    ]


def _migrate_0018_grading_runs(_session, _inspector, dialect: str) -> list[str]:
    jt = _jt(dialect)
    return [
        f"""CREATE TABLE IF NOT EXISTS grading_runs (
            id VARCHAR(48) PRIMARY KEY,
            dojo_id INTEGER NOT NULL,
            challenge_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            attempt_id VARCHAR(48),
            rubric_version_id VARCHAR(48),
            job_id VARCHAR(48),
            assessment_id VARCHAR(48),
            trigger_kind VARCHAR(32) NOT NULL DEFAULT 'workspace_snapshot',
            idempotency_key VARCHAR(128),
            fsm_state VARCHAR(32) NOT NULL DEFAULT 'QUEUED',
            disclosure_mode VARCHAR(32) NOT NULL DEFAULT 'IMMEDIATE_COACHING',
            snapshot_bundle_sha256 VARCHAR(64),
            snapshot_storage_key VARCHAR(256),
            sym_evidence_bundle {jt},
            sym_bundle_hmac VARCHAR(64),
            process_timeline {jt},
            corridor_summary {jt},
            ai_judge_output {jt},
            grounded_anchors {jt},
            confidence_score DOUBLE PRECISION NOT NULL DEFAULT 0.0,
            max_divergence DOUBLE PRECISION NOT NULL DEFAULT 0.0,
            triage_status VARCHAR(32) NOT NULL DEFAULT 'NEEDS_TEACHER_REVIEW',
            security_flags {jt} NOT NULL DEFAULT '[]',
            total_score DOUBLE PRECISION NOT NULL DEFAULT 0.0,
            max_score DOUBLE PRECISION NOT NULL DEFAULT 100.0,
            degraded_sym_only BOOLEAN NOT NULL DEFAULT FALSE,
            teacher_override_json {jt},
            latency_ms_breakdown {jt},
            token_usage {jt},
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            published_at TIMESTAMP
        )""",
        "CREATE INDEX IF NOT EXISTS ix_grun_challenge_triage ON grading_runs (challenge_id, triage_status, created_at)",
        "CREATE INDEX IF NOT EXISTS ix_grun_user_challenge ON grading_runs (user_id, challenge_id, created_at)",
        "CREATE INDEX IF NOT EXISTS ix_grun_idempotency ON grading_runs (idempotency_key)",
    ]


def _migrate_0019_clusters_and_collusion(_session, _inspector, dialect: str) -> list[str]:
    jt, pk = _jt(dialect), _pk_big(dialect)
    return [
        f"""CREATE TABLE IF NOT EXISTS grading_solution_clusters (
            id VARCHAR(48) PRIMARY KEY,
            dojo_id INTEGER NOT NULL,
            challenge_id INTEGER NOT NULL,
            rubric_version_id VARCHAR(48),
            cluster_key VARCHAR(128) NOT NULL,
            strategy_label VARCHAR(160) NOT NULL,
            representative_run_id VARCHAR(48),
            representative_diff {jt},
            member_count INTEGER NOT NULL DEFAULT 0,
            probe_pass_count INTEGER NOT NULL DEFAULT 0,
            avg_confidence DOUBLE PRECISION NOT NULL DEFAULT 0.0,
            teacher_verified BOOLEAN NOT NULL DEFAULT FALSE,
            verified_override_json {jt},
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""",
        "CREATE INDEX IF NOT EXISTS ix_gsc_challenge_key ON grading_solution_clusters (challenge_id, cluster_key)",
        f"""CREATE TABLE IF NOT EXISTS grading_cluster_memberships (
            id {pk},
            cluster_id VARCHAR(48) NOT NULL,
            run_id VARCHAR(48) NOT NULL,
            user_id INTEGER NOT NULL,
            similarity DOUBLE PRECISION NOT NULL DEFAULT 1.0,
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""",
        "CREATE INDEX IF NOT EXISTS ix_gcm_cluster_run ON grading_cluster_memberships (cluster_id, run_id)",
        f"""CREATE TABLE IF NOT EXISTS grading_collusion_edges (
            id {pk},
            dojo_id INTEGER NOT NULL,
            challenge_id INTEGER NOT NULL,
            run_a_id VARCHAR(48) NOT NULL,
            run_b_id VARCHAR(48) NOT NULL,
            user_a_id INTEGER NOT NULL,
            user_b_id INTEGER NOT NULL,
            structural_similarity DOUBLE PRECISION NOT NULL,
            rarity_idf DOUBLE PRECISION NOT NULL,
            collusion_score DOUBLE PRECISION NOT NULL,
            signals_json {jt} NOT NULL DEFAULT '{{}}',
            review_status VARCHAR(24) NOT NULL DEFAULT 'OPEN',
            reviewed_by INTEGER,
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""",
        "CREATE INDEX IF NOT EXISTS ix_gce_collusion_challenge ON grading_collusion_edges (challenge_id, review_status, collusion_score)",
    ]


def _migrate_0020_forensic_audit_guard(_session, _inspector, dialect: str) -> list[str]:
    if dialect != "postgresql":
        return []
    return [
        """CREATE OR REPLACE FUNCTION aisecedu_guard_grading_run_forensics()
        RETURNS TRIGGER AS $$
        BEGIN
            IF OLD.sym_evidence_bundle IS NOT NULL AND NEW.sym_evidence_bundle IS DISTINCT FROM OLD.sym_evidence_bundle THEN
                RAISE EXCEPTION 'sym_evidence_bundle is immutable once written';
            END IF;
            IF OLD.sym_bundle_hmac IS NOT NULL AND NEW.sym_bundle_hmac IS DISTINCT FROM OLD.sym_bundle_hmac THEN
                RAISE EXCEPTION 'sym_bundle_hmac is immutable once written';
            END IF;
            IF OLD.snapshot_bundle_sha256 IS NOT NULL AND NEW.snapshot_bundle_sha256 IS DISTINCT FROM OLD.snapshot_bundle_sha256 THEN
                RAISE EXCEPTION 'snapshot_bundle_sha256 is immutable once written';
            END IF;
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql""",
        """DO $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM pg_trigger WHERE tgname = 'trg_grading_runs_forensic_immutable'
            ) THEN
                CREATE TRIGGER trg_grading_runs_forensic_immutable
                BEFORE UPDATE ON grading_runs
                FOR EACH ROW
                EXECUTE FUNCTION aisecedu_guard_grading_run_forensics();
            END IF;
        END $$""",
    ]


def _migrate_0021_dual_track_and_batch_gradebook(_session, inspector, dialect: str) -> list[str]:
    jt, pk = _jt(dialect), _pk_big(dialect)
    cols = _col_names(inspector, "grading_runs")
    stmts: list[str] = []
    if "scoring_mode" not in cols:
        stmts.append("ALTER TABLE grading_runs ADD COLUMN scoring_mode VARCHAR(24) NOT NULL DEFAULT 'SINGLE_TRACK'")
    if "track_scores" not in cols:
        stmts.append(f"ALTER TABLE grading_runs ADD COLUMN track_scores {jt}")
    if "batch_item_id" not in cols:
        stmts.append("ALTER TABLE grading_runs ADD COLUMN batch_item_id BIGINT")
    stmts.extend([
        f"""CREATE TABLE IF NOT EXISTS grading_batch_imports (
            id VARCHAR(48) PRIMARY KEY,
            dojo_id INTEGER NOT NULL,
            assignment_key VARCHAR(64) NOT NULL,
            challenge_id INTEGER,
            archive_filename VARCHAR(256) NOT NULL,
            archive_sha256 VARCHAR(64) NOT NULL,
            archive_size_bytes BIGINT NOT NULL DEFAULT 0,
            rubric_version_id VARCHAR(48),
            gradebook_id VARCHAR(48),
            status VARCHAR(24) NOT NULL DEFAULT 'QUEUED',
            stats_json {jt} NOT NULL DEFAULT '{{}}',
            created_by INTEGER,
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""",
        "CREATE INDEX IF NOT EXISTS ix_gbi_dojo_assignment ON grading_batch_imports (dojo_id, assignment_key, created_at)",
        f"""CREATE TABLE IF NOT EXISTS grading_batch_items (
            id {pk},
            batch_id VARCHAR(48) NOT NULL,
            student_id_str VARCHAR(32) NOT NULL,
            student_name VARCHAR(128) NOT NULL DEFAULT '',
            matched_user_id INTEGER,
            identity_match_confidence VARCHAR(32) NOT NULL DEFAULT 'UNMATCHED_PLATFORM',
            roster_status VARCHAR(32) NOT NULL DEFAULT 'IN_ROSTER',
            preflight_flag VARCHAR(48) NOT NULL DEFAULT 'OK',
            extracted_manifest_json {jt} NOT NULL DEFAULT '{{}}',
            platform_evidence_json {jt} NOT NULL DEFAULT '{{}}',
            grading_run_id VARCHAR(48),
            base_score DOUBLE PRECISION,
            base_status VARCHAR(24) NOT NULL DEFAULT 'PENDING',
            thinking_score DOUBLE PRECISION,
            thinking_status VARCHAR(24) NOT NULL DEFAULT 'PENDING',
            weighted_total DOUBLE PRECISION,
            ai_summary TEXT NOT NULL DEFAULT '',
            reconcile_note TEXT NOT NULL DEFAULT '',
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""",
        "CREATE INDEX IF NOT EXISTS ix_gbitem_batch_sid ON grading_batch_items (batch_id, student_id_str)",
        "CREATE INDEX IF NOT EXISTS ix_gbitem_flag ON grading_batch_items (batch_id, preflight_flag, roster_status)",
        f"""CREATE TABLE IF NOT EXISTS grading_gradebook_templates (
            id VARCHAR(48) PRIMARY KEY,
            dojo_id INTEGER NOT NULL,
            filename VARCHAR(256) NOT NULL,
            file_format VARCHAR(32) NOT NULL,
            raw_storage_key VARCHAR(256) NOT NULL DEFAULT '',
            raw_sha256 VARCHAR(64) NOT NULL,
            raw_content_b64 TEXT NOT NULL DEFAULT '',
            parsed_meta_json {jt} NOT NULL DEFAULT '{{}}',
            roster_json {jt} NOT NULL DEFAULT '[]',
            column_mapping_json {jt} NOT NULL DEFAULT '{{}}',
            created_by INTEGER,
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""",
        "CREATE INDEX IF NOT EXISTS ix_ggt_dojo ON grading_gradebook_templates (dojo_id, created_at)",
    ])
    return stmts


def _migrate_0022_course_gradebook_ledger(_session, _inspector, dialect: str) -> list[str]:
    jt, pk = _jt(dialect), _pk_big(dialect)
    return [
        f"CREATE TABLE IF NOT EXISTS course_roster_students (id {pk}, dojo_id INTEGER NOT NULL, seq_no INTEGER, student_number VARCHAR(64) NOT NULL, student_name VARCHAR(128) NOT NULL DEFAULT '', matched_user_id INTEGER, roster_source VARCHAR(32) NOT NULL DEFAULT 'GRADEBOOK_IMPORT', extra_meta_json {jt} NOT NULL DEFAULT '{{}}', created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP, updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP)",
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_crs_dojo_sid ON course_roster_students (dojo_id, student_number)",
        "CREATE INDEX IF NOT EXISTS ix_crs_dojo_user ON course_roster_students (dojo_id, matched_user_id)",
        f"CREATE TABLE IF NOT EXISTS course_grade_columns (id VARCHAR(48) PRIMARY KEY, dojo_id INTEGER NOT NULL, group_key VARCHAR(64) NOT NULL DEFAULT '', group_title VARCHAR(160) NOT NULL DEFAULT '', column_key VARCHAR(128) NOT NULL, title VARCHAR(160) NOT NULL, min_score DOUBLE PRECISION NOT NULL DEFAULT 0.0, max_score DOUBLE PRECISION NOT NULL DEFAULT 100.0, weight DOUBLE PRECISION NOT NULL DEFAULT 1.0, linked_challenge_id INTEGER, qdb_col_index INTEGER, sort_order INTEGER NOT NULL DEFAULT 0, published_to_students BOOLEAN NOT NULL DEFAULT FALSE, published_at TIMESTAMP, source_artifact_id VARCHAR(48), created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP, updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP)",
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_cgc_dojo_colkey ON course_grade_columns (dojo_id, column_key)",
        "CREATE INDEX IF NOT EXISTS ix_cgc_dojo_order ON course_grade_columns (dojo_id, sort_order, id)",
        "CREATE INDEX IF NOT EXISTS ix_cgc_dojo_pub ON course_grade_columns (dojo_id, published_to_students)",
        f"CREATE TABLE IF NOT EXISTS course_grade_entries (id VARCHAR(48) PRIMARY KEY, dojo_id INTEGER NOT NULL, column_id VARCHAR(48) NOT NULL, student_number VARCHAR(64) NOT NULL, student_name VARCHAR(128) NOT NULL DEFAULT '', user_id INTEGER, score DOUBLE PRECISION, status VARCHAR(24) NOT NULL DEFAULT 'DRAFT', attention_flag VARCHAR(64) NOT NULL DEFAULT '', attention_note TEXT NOT NULL DEFAULT '', comment TEXT NOT NULL DEFAULT '', submission_files_json {jt} NOT NULL DEFAULT '[]', platform_snapshot_json {jt} NOT NULL DEFAULT '{{}}', source_artifact_revision_id VARCHAR(48), updated_by INTEGER, created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP, updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP)",
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_cge_col_sid ON course_grade_entries (column_id, student_number)",
        "CREATE INDEX IF NOT EXISTS ix_cge_dojo_sid ON course_grade_entries (dojo_id, student_number)",
        "CREATE INDEX IF NOT EXISTS ix_cge_dojo_user ON course_grade_entries (dojo_id, user_id)",
    ]


def build_grading_migrations(migration_cls=GradingAdditiveMigration) -> tuple:
    return (
        migration_cls(
            version="0016_grading_material_anchors_and_kg",
            name="Create grading_material_anchors, grading_concept_nodes, and grading_concept_edges",
            postgres_only=False,
            target_table="teaching_materials",
            canonical_spec="grading_material_anchors:+table;grading_concept_nodes:+table;grading_concept_edges:+table",
            statements_fn=_migrate_0016_material_anchors_and_kg,
        ),
        migration_cls(
            version="0016b_grading_material_anchors_pg_fts",
            name="Add PostgreSQL GENERATED ALWAYS tsvector and GIN index on grading_material_anchors",
            postgres_only=True,
            target_table="grading_material_anchors",
            canonical_spec="grading_material_anchors:+search_tsv,+gin",
            statements_fn=_migrate_0016b_material_anchors_pg_fts,
        ),
        migration_cls(
            version="0017_grading_rubric_versions_and_calibration",
            name="Create grading_rubric_versions table",
            postgres_only=False,
            target_table="dojo_challenges",
            canonical_spec="grading_rubric_versions:+table",
            statements_fn=_migrate_0017_rubric_versions,
        ),
        migration_cls(
            version="0018_grading_runs_and_evidence_bundles",
            name="Create grading_runs table for neuro-symbolic grading evidence",
            postgres_only=False,
            target_table="grading_rubric_versions",
            canonical_spec="grading_runs:+table",
            statements_fn=_migrate_0018_grading_runs,
        ),
        migration_cls(
            version="0019_grading_clusters_and_collusion_graph",
            name="Create grading_solution_clusters, memberships, and collusion edges tables",
            postgres_only=False,
            target_table="grading_runs",
            canonical_spec="grading_solution_clusters:+table;grading_cluster_memberships:+table;grading_collusion_edges:+table",
            statements_fn=_migrate_0019_clusters_and_collusion,
        ),
        migration_cls(
            version="0020_grading_forensic_audit_guard",
            name="Install PostgreSQL BEFORE UPDATE immutability guard trigger on grading_runs",
            postgres_only=True,
            target_table="grading_runs",
            canonical_spec="grading_runs:+trg_grading_runs_forensic_immutable",
            statements_fn=_migrate_0020_forensic_audit_guard,
        ),
        migration_cls(
            version="0021_grading_dual_track_and_batch_gradebook",
            name="Add dual-track columns on grading_runs and create batch import & gradebook tables",
            postgres_only=False,
            target_table="grading_runs",
            canonical_spec="grading_runs:+scoring_mode,+track_scores,+batch_item_id;grading_batch_imports:+table;grading_batch_items:+table;grading_gradebook_templates:+table",
            statements_fn=_migrate_0021_dual_track_and_batch_gradebook,
        ),
        migration_cls(
            version="0022_course_gradebook_ledger",
            name="Create generic course_roster_students, course_grade_columns, and course_grade_entries ledger tables",
            postgres_only=False,
            target_table="dojos",
            canonical_spec="course_roster_students:+table;course_grade_columns:+table;course_grade_entries:+table",
            statements_fn=_migrate_0022_course_gradebook_ledger,
        ),
    )


GRADING_ADDITIVE_MIGRATIONS = build_grading_migrations()
