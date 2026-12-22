BEGIN;

CREATE TABLE IF NOT EXISTS learning_item_progress (
    id VARCHAR(48) PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    dojo_id INTEGER NOT NULL REFERENCES dojos(dojo_id) ON DELETE CASCADE,
    module_index INTEGER NOT NULL DEFAULT 0,
    item_type VARCHAR(24) NOT NULL,
    item_id VARCHAR(128) NOT NULL,
    status VARCHAR(16) NOT NULL DEFAULT 'NOT_STARTED',
    progress_pct SMALLINT NOT NULL DEFAULT 0,
    resume_cursor_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    time_spent_sec INTEGER NOT NULL DEFAULT 0,
    completed_at TIMESTAMP WITHOUT TIME ZONE,
    last_accessed_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT timezone('UTC', now()),
    updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT timezone('UTC', now())
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_lip_user_item
    ON learning_item_progress (user_id, dojo_id, module_index, item_type, item_id);

CREATE INDEX IF NOT EXISTS ix_lip_user_recent
    ON learning_item_progress (user_id, last_accessed_at DESC);

CREATE INDEX IF NOT EXISTS ix_lip_user_dojo
    ON learning_item_progress (user_id, dojo_id, status);

CREATE TABLE IF NOT EXISTS student_course_notes (
    id VARCHAR(48) PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    dojo_id INTEGER NOT NULL REFERENCES dojos(dojo_id) ON DELETE CASCADE,
    module_index INTEGER NOT NULL DEFAULT 0,
    item_type VARCHAR(24) NOT NULL DEFAULT 'resource',
    item_id VARCHAR(128) NOT NULL DEFAULT '',
    anchor_ref VARCHAR(160) NOT NULL DEFAULT '',
    quoted_text TEXT NOT NULL DEFAULT '',
    note_markdown TEXT NOT NULL DEFAULT '',
    linked_tutor_message_id BIGINT,
    is_flashcard BOOLEAN NOT NULL DEFAULT FALSE,
    srs_next_review_at TIMESTAMP WITHOUT TIME ZONE,
    srs_ease_factor REAL NOT NULL DEFAULT 2.5,
    srs_interval_days INTEGER NOT NULL DEFAULT 0,
    srs_repetitions INTEGER NOT NULL DEFAULT 0,
    tags_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    search_tsv TSVECTOR,
    archived_at TIMESTAMP WITHOUT TIME ZONE,
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT timezone('UTC', now()),
    updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT timezone('UTC', now())
);

CREATE INDEX IF NOT EXISTS ix_scn_user_dojo_item
    ON student_course_notes (user_id, dojo_id, module_index, item_id);

CREATE INDEX IF NOT EXISTS ix_scn_user_srs
    ON student_course_notes (user_id, is_flashcard, srs_next_review_at);

CREATE INDEX IF NOT EXISTS ix_student_course_notes_search_tsv
    ON student_course_notes USING GIN (search_tsv);

CREATE OR REPLACE FUNCTION aisecedu_update_student_notes_search_tsv()
RETURNS trigger LANGUAGE plpgsql AS $fn$
BEGIN
    NEW.search_tsv := to_tsvector('simple', left(coalesce(NEW.quoted_text, '') || ' ' || coalesce(NEW.note_markdown, ''), 32768));
    RETURN NEW;
END
$fn$;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_trigger
        WHERE tgname = 'trg_student_course_notes_search_tsv'
          AND tgrelid = to_regclass('student_course_notes')
          AND NOT tgisinternal
    ) THEN
        CREATE TRIGGER trg_student_course_notes_search_tsv
        BEFORE INSERT OR UPDATE OF quoted_text, note_markdown ON student_course_notes
        FOR EACH ROW EXECUTE FUNCTION aisecedu_update_student_notes_search_tsv();
    END IF;
END $$;

CREATE TABLE IF NOT EXISTS lesson_checkpoints (
    id VARCHAR(48) PRIMARY KEY,
    dojo_id INTEGER NOT NULL REFERENCES dojos(dojo_id) ON DELETE CASCADE,
    module_index INTEGER NOT NULL DEFAULT 0,
    item_id VARCHAR(128) NOT NULL DEFAULT '',
    anchor_ref VARCHAR(160) NOT NULL DEFAULT '',
    question_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    rubric_skill_tags_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    author_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT timezone('UTC', now())
);

CREATE INDEX IF NOT EXISTS ix_lc_scope
    ON lesson_checkpoints (dojo_id, module_index, item_id);

CREATE TABLE IF NOT EXISTS lesson_checkpoint_responses (
    id VARCHAR(48) PRIMARY KEY,
    checkpoint_id VARCHAR(48) NOT NULL REFERENCES lesson_checkpoints(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    answer_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    is_correct BOOLEAN NOT NULL DEFAULT FALSE,
    attempts_count INTEGER NOT NULL DEFAULT 1,
    answered_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT timezone('UTC', now())
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_lcr_checkpoint_user
    ON lesson_checkpoint_responses (checkpoint_id, user_id);

CREATE TABLE IF NOT EXISTS learning_weekly_goals (
    id VARCHAR(48) PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    dojo_id INTEGER REFERENCES dojos(dojo_id) ON DELETE CASCADE,
    target_minutes_per_week INTEGER NOT NULL DEFAULT 180,
    target_days_per_week SMALLINT NOT NULL DEFAULT 3,
    preferred_weekdays_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    streak_days INTEGER NOT NULL DEFAULT 0,
    soft_deadlines_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT timezone('UTC', now())
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_lwg_user_dojo
    ON learning_weekly_goals (user_id, dojo_id)
    WHERE dojo_id IS NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS uq_lwg_user_global
    ON learning_weekly_goals (user_id)
    WHERE dojo_id IS NULL;

CREATE TABLE IF NOT EXISTS lesson_anchor_discussions (
    id VARCHAR(48) PRIMARY KEY,
    dojo_id INTEGER NOT NULL REFERENCES dojos(dojo_id) ON DELETE CASCADE,
    module_index INTEGER NOT NULL DEFAULT 0,
    item_id VARCHAR(128) NOT NULL DEFAULT '',
    anchor_ref VARCHAR(160) NOT NULL DEFAULT '',
    parent_id VARCHAR(48) REFERENCES lesson_anchor_discussions(id) ON DELETE CASCADE,
    author_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    author_role VARCHAR(16) NOT NULL DEFAULT 'student',
    body_markdown TEXT NOT NULL DEFAULT '',
    is_pinned_by_teacher BOOLEAN NOT NULL DEFAULT FALSE,
    is_resolved BOOLEAN NOT NULL DEFAULT FALSE,
    upvotes_count INTEGER NOT NULL DEFAULT 0,
    search_tsv TSVECTOR,
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT timezone('UTC', now()),
    updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT timezone('UTC', now())
);

CREATE INDEX IF NOT EXISTS ix_lad_scope
    ON lesson_anchor_discussions (dojo_id, module_index, item_id, created_at DESC);

CREATE INDEX IF NOT EXISTS ix_lesson_anchor_discussions_search_tsv
    ON lesson_anchor_discussions USING GIN (search_tsv);

CREATE OR REPLACE FUNCTION aisecedu_update_lesson_discussions_search_tsv()
RETURNS trigger LANGUAGE plpgsql AS $fn$
BEGIN
    NEW.search_tsv := to_tsvector('simple', left(coalesce(NEW.body_markdown, ''), 32768));
    RETURN NEW;
END
$fn$;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_trigger
        WHERE tgname = 'trg_lesson_anchor_discussions_search_tsv'
          AND tgrelid = to_regclass('lesson_anchor_discussions')
          AND NOT tgisinternal
    ) THEN
        CREATE TRIGGER trg_lesson_anchor_discussions_search_tsv
        BEFORE INSERT OR UPDATE OF body_markdown ON lesson_anchor_discussions
        FOR EACH ROW EXECUTE FUNCTION aisecedu_update_lesson_discussions_search_tsv();
    END IF;
END $$;

COMMIT;
