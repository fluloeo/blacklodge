"""Durable team jobs with expiring leases and per-object exclusion."""

from alembic import op

revision = "0012"
down_revision = "0011"


def upgrade():
    op.execute("""
        CREATE TABLE background_jobs (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            workspace_id uuid NOT NULL REFERENCES workspaces ON DELETE CASCADE,
            requested_by text NOT NULL,
            queue text NOT NULL CHECK (queue ~ '^[a-z][a-z0-9_]{0,39}$'),
            kind text NOT NULL CHECK (kind ~ '^[a-z][a-z0-9_]{0,39}$'),
            object_key text NOT NULL CHECK (length(object_key) BETWEEN 1 AND 200),
            dedup_key text NOT NULL CHECK (length(dedup_key) BETWEEN 1 AND 200),
            payload jsonb NOT NULL CHECK (jsonb_typeof(payload) = 'object' AND octet_length(payload::text) <= 16384),
            priority smallint NOT NULL DEFAULT 0,
            state text NOT NULL DEFAULT 'queued'
                CHECK (state IN ('queued', 'running', 'succeeded', 'failed', 'superseded')),
            attempts integer NOT NULL DEFAULT 0,
            max_attempts integer NOT NULL CHECK (max_attempts BETWEEN 1 AND 5),
            available_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            lease_token uuid,
            lease_expires_at timestamptz,
            finished_at timestamptz,
            last_error text CHECK (last_error ~ '^[a-z][a-z0-9_]{0,79}$'),
            UNIQUE (workspace_id, kind, dedup_key),
            CHECK (attempts BETWEEN 0 AND max_attempts),
            CHECK ((state = 'running') = (lease_token IS NOT NULL)
                AND (state = 'running') = (lease_expires_at IS NOT NULL)),
            CHECK ((state IN ('succeeded', 'failed', 'superseded')) = (finished_at IS NOT NULL))
        );
        CREATE UNIQUE INDEX background_job_one_running
            ON background_jobs(workspace_id, kind, object_key) WHERE state = 'running';
        CREATE INDEX background_job_ready ON background_jobs(queue, priority DESC, available_at, id)
            WHERE state = 'queued';
        CREATE INDEX background_job_expired ON background_jobs(queue, lease_expires_at, id)
            WHERE state = 'running';
        ALTER TABLE background_jobs ENABLE ROW LEVEL SECURITY;

        CREATE FUNCTION enqueue_background_job(team uuid, lane text, operation text, resource text,
                                                dedup text, args jsonb, importance smallint,
                                                try_limit integer, delay_seconds integer)
        RETURNS bigint
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
        DECLARE actor text := nullif(current_setting('blacklodge.user_id', true), '');
        DECLARE prior background_jobs%ROWTYPE;
        DECLARE job_id bigint;
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM memberships m WHERE m.workspace_id = team AND m.user_id = actor AND m.active
            ) THEN RAISE SQLSTATE 'P0002' USING MESSAGE = 'Team not found'; END IF;
            IF delay_seconds NOT BETWEEN 0 AND 86400 THEN
                RAISE invalid_parameter_value USING MESSAGE = 'Delay must be between zero and 86400 seconds';
            END IF;
            INSERT INTO background_jobs (workspace_id, requested_by, queue, kind, object_key, dedup_key,
                                         payload, priority, max_attempts, available_at)
                VALUES (team, actor, lane, operation, resource, dedup, args, importance, try_limit,
                        clock_timestamp() + make_interval(secs => delay_seconds))
                ON CONFLICT (workspace_id, kind, dedup_key) DO NOTHING RETURNING id INTO job_id;
            IF FOUND THEN RETURN job_id; END IF;
            SELECT * INTO STRICT prior FROM background_jobs q
                WHERE q.workspace_id = team AND q.kind = operation AND q.dedup_key = dedup;
            IF (prior.queue, prior.object_key, prior.payload) IS DISTINCT FROM (lane, resource, args) THEN
                RAISE SQLSTATE 'RS409' USING MESSAGE = 'A different job already uses this key';
            END IF;
            RETURN prior.id;
        END $$;

        CREATE FUNCTION background_retry_delay(attempt integer) RETURNS interval
        LANGUAGE sql VOLATILE SET search_path = pg_catalog, pg_temp AS $$
            SELECT make_interval(secs => 5 * power(2, greatest(attempt - 1, 0)) * (0.8 + random() * 0.4))
        $$;

        CREATE FUNCTION claim_background_job(lane text, operations text[], token uuid, lease_seconds integer)
        RETURNS TABLE (id bigint, workspace_id uuid, kind text, object_key text, payload jsonb,
                       requested_by text, attempts integer, lease_token uuid, lease_expires_at timestamptz)
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
        DECLARE attempt integer;
        DECLARE failed_constraint text;
        BEGIN
            IF token IS NULL OR lease_seconds NOT BETWEEN 1 AND 3600 THEN
                RAISE invalid_parameter_value USING MESSAGE = 'Invalid lease';
            END IF;
            WITH expired AS (
                SELECT q.id FROM background_jobs q
                    WHERE q.queue = lane AND q.kind = ANY(operations) AND q.state = 'running'
                        AND q.lease_expires_at <= clock_timestamp()
                    ORDER BY q.lease_expires_at, q.id LIMIT 50 FOR UPDATE SKIP LOCKED
            )
            UPDATE background_jobs q SET
                state = CASE WHEN q.attempts = q.max_attempts THEN 'failed' ELSE 'queued' END,
                lease_token = NULL, lease_expires_at = NULL, last_error = 'lease_expired',
                available_at = clock_timestamp() + background_retry_delay(q.attempts),
                finished_at = CASE WHEN q.attempts = q.max_attempts THEN clock_timestamp() END
            FROM expired WHERE q.id = expired.id;

            FOR attempt IN 1..5 LOOP
                BEGIN
                    RETURN QUERY
                    WITH candidate AS (
                        SELECT q.id FROM background_jobs q
                            WHERE q.queue = lane AND q.kind = ANY(operations) AND q.state = 'queued'
                              AND q.available_at <= clock_timestamp() AND NOT EXISTS (
                                SELECT 1 FROM background_jobs r WHERE r.workspace_id = q.workspace_id
                                    AND r.kind = q.kind AND r.object_key = q.object_key AND r.state = 'running'
                              )
                            ORDER BY q.priority DESC, q.available_at, q.id LIMIT 1
                            FOR UPDATE OF q SKIP LOCKED
                    )
                    UPDATE background_jobs q SET state = 'running', attempts = q.attempts + 1,
                        lease_token = token, lease_expires_at = clock_timestamp() + make_interval(secs => lease_seconds)
                    FROM candidate WHERE q.id = candidate.id
                    RETURNING q.id, q.workspace_id, q.kind, q.object_key, q.payload, q.requested_by,
                              q.attempts, q.lease_token, q.lease_expires_at;
                    RETURN;
                EXCEPTION WHEN unique_violation THEN
                    -- Another worker may have claimed a different revision of this object.
                    GET STACKED DIAGNOSTICS failed_constraint = CONSTRAINT_NAME;
                    IF failed_constraint <> 'background_job_one_running' THEN RAISE; END IF;
                END;
            END LOOP;
        END $$;

        CREATE FUNCTION extend_background_lease(job bigint, token uuid, lease_seconds integer)
        RETURNS boolean
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
        BEGIN
            IF lease_seconds NOT BETWEEN 1 AND 3600 THEN
                RAISE invalid_parameter_value USING MESSAGE = 'Invalid lease';
            END IF;
            UPDATE background_jobs SET lease_expires_at = clock_timestamp() + make_interval(secs => lease_seconds)
                WHERE id = job AND state = 'running' AND lease_token = token AND lease_expires_at > clock_timestamp();
            RETURN FOUND;
        END $$;

        CREATE FUNCTION settle_background_job(job bigint, token uuid, outcome text, reason text)
        RETURNS boolean
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
        BEGIN
            IF outcome NOT IN ('succeeded', 'retry', 'failed', 'superseded')
                OR ((outcome IN ('retry', 'failed')) <> (reason IS NOT NULL))
                OR (reason IS NOT NULL AND reason !~ '^[a-z][a-z0-9_]{0,79}$') THEN
                RAISE invalid_parameter_value USING MESSAGE = 'Invalid job outcome';
            END IF;
            UPDATE background_jobs SET
                state = CASE WHEN outcome = 'retry' THEN
                    CASE WHEN attempts < max_attempts THEN 'queued' ELSE 'failed' END
                    ELSE outcome END,
                last_error = reason, lease_token = NULL, lease_expires_at = NULL,
                available_at = CASE WHEN outcome = 'retry' AND attempts < max_attempts
                    THEN clock_timestamp() + background_retry_delay(attempts) ELSE available_at END,
                finished_at = CASE WHEN outcome <> 'retry' OR attempts = max_attempts THEN clock_timestamp() END
                WHERE id = job AND state = 'running' AND lease_token = token AND lease_expires_at > clock_timestamp();
            RETURN FOUND;
        END $$;

        REVOKE ALL ON FUNCTION enqueue_background_job(uuid,text,text,text,text,jsonb,smallint,integer,integer),
            background_retry_delay(integer), claim_background_job(text,text[],uuid,integer),
            extend_background_lease(bigint,uuid,integer), settle_background_job(bigint,uuid,text,text) FROM PUBLIC;
    """)


def downgrade():
    op.execute("""
        DROP FUNCTION settle_background_job(bigint,uuid,text,text), extend_background_lease(bigint,uuid,integer),
            claim_background_job(text,text[],uuid,integer), background_retry_delay(integer),
            enqueue_background_job(uuid,text,text,text,text,jsonb,smallint,integer,integer);
        DROP TABLE background_jobs;
    """)
