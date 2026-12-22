-- Zero-downtime additive schema evolution for AISecEdu AI Co-Create ChatGPT Parity (v4)

BEGIN;

CREATE TABLE IF NOT EXISTS teaching_course_projects (
    id VARCHAR(48) PRIMARY KEY,
    owner_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    dojo_id INTEGER REFERENCES dojos(dojo_id) ON DELETE CASCADE,
    title VARCHAR(240) NOT NULL DEFAULT '',
    icon VARCHAR(32) NOT NULL DEFAULT 'graduation-cap',
    icon_color VARCHAR(32) NOT NULL DEFAULT 'emerald',
    custom_instructions TEXT NOT NULL DEFAULT '',
    default_skill VARCHAR(64),
    pinned_material_ids JSONB NOT NULL DEFAULT '[]'::jsonb,
    pinned BOOLEAN NOT NULL DEFAULT FALSE,
    archived_at TIMESTAMP WITHOUT TIME ZONE,
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    created TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT timezone('UTC', now()),
    updated TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT timezone('UTC', now())
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_teaching_course_projects_owner_dojo
    ON teaching_course_projects (owner_id, dojo_id);

CREATE INDEX IF NOT EXISTS ix_teaching_course_projects_owner_updated
    ON teaching_course_projects (owner_id, pinned DESC, updated DESC);

ALTER TABLE teaching_agent_threads
    ADD COLUMN IF NOT EXISTS project_id VARCHAR(48)
        REFERENCES teaching_course_projects(id) ON DELETE SET NULL,
    ADD COLUMN IF NOT EXISTS active_leaf_message_id BIGINT,
    ADD COLUMN IF NOT EXISTS active_artifact_id VARCHAR(48),
    ADD COLUMN IF NOT EXISTS active_artifact_revision INTEGER,
    ADD COLUMN IF NOT EXISTS search_tsv TSVECTOR;

CREATE INDEX IF NOT EXISTS ix_teaching_agent_threads_project
    ON teaching_agent_threads (project_id, updated DESC);

CREATE INDEX IF NOT EXISTS ix_teaching_agent_threads_search_tsv
    ON teaching_agent_threads USING GIN (search_tsv);

CREATE OR REPLACE FUNCTION aisecedu_update_thread_search_tsv()
RETURNS trigger LANGUAGE plpgsql AS $fn$
BEGIN
    NEW.search_tsv := to_tsvector('simple', coalesce(NEW.title, ''));
    RETURN NEW;
END
$fn$;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_trigger
        WHERE tgname = 'trg_teaching_threads_search_tsv'
          AND tgrelid = to_regclass('teaching_agent_threads')
          AND NOT tgisinternal
    ) THEN
        CREATE TRIGGER trg_teaching_threads_search_tsv
        BEFORE INSERT OR UPDATE OF title ON teaching_agent_threads
        FOR EACH ROW EXECUTE FUNCTION aisecedu_update_thread_search_tsv();
    END IF;
END $$;

ALTER TABLE teaching_artifact_revisions
    ADD COLUMN IF NOT EXISTS source_message_id BIGINT,
    ADD COLUMN IF NOT EXISTS diff_summary JSONB NOT NULL DEFAULT '{}'::jsonb,
    ADD COLUMN IF NOT EXISTS lint_report_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    ADD COLUMN IF NOT EXISTS sandbox_verify_report_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    ADD COLUMN IF NOT EXISTS published_target JSONB NOT NULL DEFAULT '{}'::jsonb;

CREATE INDEX IF NOT EXISTS ix_teaching_artifact_revisions_source_msg
    ON teaching_artifact_revisions (source_message_id)
    WHERE source_message_id IS NOT NULL;

ALTER TABLE teaching_agent_messages
    ADD COLUMN IF NOT EXISTS parent_message_id BIGINT
        REFERENCES teaching_agent_messages(id) ON DELETE SET NULL,
    ADD COLUMN IF NOT EXISTS branch_index INTEGER NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS status VARCHAR(24) NOT NULL DEFAULT 'COMPLETED',
    ADD COLUMN IF NOT EXISTS reasoning_trace_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    ADD COLUMN IF NOT EXISTS tool_calls_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    ADD COLUMN IF NOT EXISTS context_pills_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    ADD COLUMN IF NOT EXISTS artifact_revision_id VARCHAR(48)
        REFERENCES teaching_artifact_revisions(id) ON DELETE SET NULL,
    ADD COLUMN IF NOT EXISTS search_tsv TSVECTOR;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint WHERE conname = 'fk_artifact_rev_source_message'
    ) THEN
        ALTER TABLE teaching_artifact_revisions
            ADD CONSTRAINT fk_artifact_rev_source_message
            FOREIGN KEY (source_message_id) REFERENCES teaching_agent_messages(id)
            ON DELETE SET NULL DEFERRABLE INITIALLY DEFERRED;
    END IF;
END $$;

CREATE INDEX IF NOT EXISTS ix_teaching_messages_dag_children
    ON teaching_agent_messages (thread_id, parent_message_id, branch_index, id);

CREATE INDEX IF NOT EXISTS ix_teaching_messages_search_tsv
    ON teaching_agent_messages USING GIN (search_tsv);

CREATE OR REPLACE FUNCTION aisecedu_update_message_search_tsv()
RETURNS trigger LANGUAGE plpgsql AS $fn$
BEGIN
    NEW.search_tsv := to_tsvector('simple', left(coalesce(NEW.content, ''), 32768));
    RETURN NEW;
END
$fn$;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_trigger
        WHERE tgname = 'trg_teaching_messages_search_tsv'
          AND tgrelid = to_regclass('teaching_agent_messages')
          AND NOT tgisinternal
    ) THEN
        CREATE TRIGGER trg_teaching_messages_search_tsv
        BEFORE INSERT OR UPDATE OF content ON teaching_agent_messages
        FOR EACH ROW EXECUTE FUNCTION aisecedu_update_message_search_tsv();
    END IF;
END $$;

CREATE OR REPLACE FUNCTION aisecedu_capture_agent_message_event()
RETURNS trigger LANGUAGE plpgsql AS $body$
BEGIN
  IF TG_OP = 'UPDATE' THEN
    IF NEW.thread_id IS NOT DISTINCT FROM OLD.thread_id AND
       NEW.content IS NOT DISTINCT FROM OLD.content AND
       NEW.metadata IS NOT DISTINCT FROM OLD.metadata AND
       NEW.status IS NOT DISTINCT FROM OLD.status AND
       NEW.parent_message_id IS NOT DISTINCT FROM OLD.parent_message_id AND
       NEW.branch_index IS NOT DISTINCT FROM OLD.branch_index AND
       NEW.reasoning_trace_json IS NOT DISTINCT FROM OLD.reasoning_trace_json AND
       NEW.tool_calls_json IS NOT DISTINCT FROM OLD.tool_calls_json AND
       NEW.context_pills_json IS NOT DISTINCT FROM OLD.context_pills_json AND
       NEW.artifact_revision_id IS NOT DISTINCT FROM OLD.artifact_revision_id THEN
      RETURN NEW;
    END IF;
  END IF;
  INSERT INTO teaching_agent_event_outbox
    (thread_id, event_type, payload, created)
  VALUES
    (NEW.thread_id,
     CASE WHEN TG_OP = 'INSERT' THEN 'message.created' ELSE 'message.updated' END,
     jsonb_build_object(
       'messageId', NEW.id,
       'parentMessageId', NEW.parent_message_id,
       'branchIndex', NEW.branch_index,
       'role', NEW.role,
       'status', NEW.status,
       'content', NEW.content,
       'reasoningTrace', NEW.reasoning_trace_json,
       'toolCalls', NEW.tool_calls_json,
       'contextPills', NEW.context_pills_json,
       'artifactRevisionId', NEW.artifact_revision_id,
       'metadata', NEW.metadata,
       'created', NEW.created
     ),
     timezone('UTC', now()));
  RETURN NEW;
END
$body$;

ALTER TABLE user_account_preferences
    ADD COLUMN IF NOT EXISTS shortcuts_json JSONB NOT NULL DEFAULT '{}'::jsonb;

COMMIT;
