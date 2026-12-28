"""Download arXiv PDFs within the existing indexing queue."""

from alembic import op

revision = "0019"
down_revision = "0018"

SIGNATURES = (
    "queue_arxiv_pdf(uuid,bigint)",
    "arxiv_pdf_download_status(uuid,bigint)",
    "arxiv_pdf_source(bigint,uuid)",
    "publish_arxiv_pdf(bigint,text,bigint,text)",
)


def upgrade():
    op.execute("""
        CREATE FUNCTION queue_arxiv_pdf(team uuid, article bigint) RETURNS bigint
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
        DECLARE arxiv_id text;
        DECLARE existing bigint;
        BEGIN
            PERFORM lock_team_writer(team);
            SELECT p.metadata->>'arxiv_id' INTO arxiv_id FROM library_papers p
                WHERE p.workspace_id = team AND p.id = article AND p.pdf IS NULL;
            IF arxiv_id IS NULL THEN RETURN NULL; END IF;
            SELECT id INTO existing FROM background_jobs
                WHERE workspace_id = team AND kind = 'download_arxiv_pdf' AND dedup_key = article || ':' || arxiv_id;
            IF FOUND THEN RETURN existing; END IF;
            RETURN enqueue_background_job(team, 'indexing', 'download_arxiv_pdf', article::text,
                article || ':' || arxiv_id, jsonb_build_object('paper_id', article, 'arxiv_id', arxiv_id),
                0::smallint, 5, 0);
        END $$;

        CREATE FUNCTION arxiv_pdf_download_status(team uuid, article bigint) RETURNS jsonb
        LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
            SELECT jsonb_build_object('state', j.state, 'error', j.last_error)
            FROM library_papers p JOIN background_jobs j ON j.workspace_id = p.workspace_id
                AND j.kind = 'download_arxiv_pdf' AND j.dedup_key = p.id || ':' || (p.metadata->>'arxiv_id')
            WHERE p.workspace_id = team AND p.id = article AND p.pdf IS NULL
                AND EXISTS (SELECT 1 FROM memberships m WHERE m.workspace_id = team AND m.active
                            AND m.user_id = current_setting('blacklodge.user_id', true))
        $$;

        CREATE FUNCTION arxiv_pdf_source(job bigint, token uuid) RETURNS TABLE (arxiv_id text)
        LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
            SELECT p.metadata->>'arxiv_id' FROM background_jobs j JOIN library_papers p
                ON p.workspace_id = j.workspace_id AND p.id = (j.payload->>'paper_id')::bigint
                AND p.metadata->>'arxiv_id' = j.payload->>'arxiv_id' AND p.pdf IS NULL
            WHERE j.id = job AND j.queue = 'indexing' AND j.kind = 'download_arxiv_pdf'
                AND j.state = 'running' AND j.lease_token = token AND j.lease_expires_at > clock_timestamp()
                AND EXISTS (SELECT 1 FROM memberships m WHERE m.workspace_id = j.workspace_id
                            AND m.user_id = j.requested_by AND m.active)
        $$;

        CREATE FUNCTION publish_arxiv_pdf(job bigint, file_name text, file_size bigint, pipeline_version text)
        RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
        DECLARE queued background_jobs%ROWTYPE;
        DECLARE article bigint;
        BEGIN
            SELECT * INTO queued FROM background_jobs
                WHERE id = job AND queue = 'indexing' AND kind = 'download_arxiv_pdf' AND state = 'succeeded';
            IF NOT FOUND THEN RETURN false; END IF;
            IF file_name IS NULL OR file_name !~ '^[0-9a-f]{64}[.]pdf$'
               OR file_size IS NULL OR file_size NOT BETWEEN 1 AND 104857600 THEN
                RAISE invalid_parameter_value USING MESSAGE = 'Invalid arXiv PDF';
            END IF;
            PERFORM set_config('blacklodge.user_id', queued.requested_by, true);
            BEGIN
                PERFORM lock_team_writer(queued.workspace_id);
            EXCEPTION WHEN no_data_found THEN
                RETURN false;
            END;
            article := (queued.payload->>'paper_id')::bigint;
            PERFORM 1 FROM library_papers p WHERE p.workspace_id = queued.workspace_id AND p.id = article
                AND p.pdf IS NULL AND p.metadata->>'arxiv_id' = queued.payload->>'arxiv_id' FOR NO KEY UPDATE;
            IF NOT FOUND THEN RETURN false; END IF;
            PERFORM attach_library_pdf(queued.workspace_id, article, file_name, file_size);
            PERFORM queue_paper_index(queued.workspace_id, article, pipeline_version);
            RETURN true;
        END $$;
    """)
    op.execute("REVOKE ALL ON FUNCTION " + ", ".join(SIGNATURES) + " FROM PUBLIC")


def downgrade():
    op.execute("DELETE FROM background_jobs WHERE queue = 'indexing' AND kind = 'download_arxiv_pdf'")
    op.execute("DROP FUNCTION " + ", ".join(reversed(SIGNATURES)))
