-- Blueprint §5.5: 25 idempotent online covering/partial/expression/FK indexes for PostgreSQL 17.
-- Run outside a transaction block: psql -v ON_ERROR_STOP=1 -f ops/perf_25_indexes.sql

CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_submissions_user_correct_date_chal
    ON submissions (user_id, date DESC) INCLUDE (challenge_id)
    WHERE type = 'correct' AND user_id IS NOT NULL;

CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_submissions_date_desc
    ON submissions (date DESC);

CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_submissions_user_challenge
    ON submissions (user_id, challenge_id);

CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_learning_attempts_user_started_desc
    ON learning_attempts (user_id, started DESC);

CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_learning_attempts_user_active_started
    ON learning_attempts (user_id, started DESC)
    WHERE status = 'ACTIVE';

CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_learning_attempts_dojo_status_started
    ON learning_attempts (dojo_id, status, started DESC);

CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_model_invocations_created_desc
    ON model_invocations (created DESC);

CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_teaching_job_outbox_unpublished_created
    ON teaching_job_outbox (created ASC)
    WHERE published IS NULL;

CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_teaching_jobs_owner_active_updated
    ON teaching_jobs (owner_id, status, updated DESC)
    WHERE status IN ('QUEUED', 'RUNNING', 'RETRYING', 'CANCEL_REQUESTED');

CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_teaching_jobs_failed_completed
    ON teaching_jobs (completed DESC)
    WHERE status = 'FAILED';

CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_teaching_agent_actions_actor_pending
    ON teaching_agent_actions (actor_id, status)
    WHERE status IN ('PLANNED', 'PENDING', 'WAITING_APPROVAL');

CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_teaching_agent_threads_user_active_updated
    ON teaching_agent_threads (user_id, updated DESC)
    WHERE status = 'ACTIVE';

CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_teaching_agent_messages_thread_assistant_created
    ON teaching_agent_messages (thread_id, created DESC)
    WHERE role = 'assistant';

CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_teaching_agent_messages_user_assistant_created
    ON teaching_agent_messages (user_id, created DESC)
    WHERE role = 'assistant';

CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_agent_event_outbox_thread_type_call
    ON teaching_agent_event_outbox (thread_id, event_type, ((payload->>'callId')));

CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_learning_audit_events_actor_action_created
    ON learning_audit_events (actor_id, action, created DESC);

CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_dojos_data_type
    ON dojos ((data->>'type'));

CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_dojos_data_join_code
    ON dojos ((data->>'join_code'))
    WHERE data ? 'join_code';

CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_workspace_tokens_user_id
    ON workspace_tokens (user_id);

CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_material_asset_copies_owner_id
    ON material_asset_copies (owner_id);

CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_rainier_identities_user_id
    ON rainier_identities (user_id);

CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_rainier_submissions_assessment_id
    ON rainier_submissions (assessment_id);

CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_teaching_session_events_actor_id
    ON teaching_session_events (actor_id)
    WHERE actor_id IS NOT NULL;

CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_learning_appeals_reviewer_id
    ON learning_appeals (reviewer_id)
    WHERE reviewer_id IS NOT NULL;

CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_survey_responses_dojo_user
    ON survey_responses (dojo_id, user_id);

ANALYZE;
