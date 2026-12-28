"""Persist versioned paper chunks and incremental similarity edges."""

from alembic import op

revision = "0013"
down_revision = "0012"

SIGNATURES = (
    "queue_paper_index(uuid,bigint,text)",
    "queue_library_backfill(uuid,text)",
    "paper_index_source(bigint,uuid)",
    "publish_paper_index(bigint,jsonb)",
    "paper_graph_chunks(bigint,uuid,bigint)",
    "publish_paper_edges(bigint,jsonb)",
)
TABLES = ("paper_indexes", "paper_chunks", "paper_edges")


def upgrade():
    op.execute("""
        CREATE TABLE paper_indexes (
            id bigint GENERATED ALWAYS AS IDENTITY,
            workspace_id uuid NOT NULL,
            paper_id bigint NOT NULL,
            pipeline text NOT NULL,
            pdf text NOT NULL,
            PRIMARY KEY (workspace_id, id),
            UNIQUE (workspace_id, paper_id, pipeline),
            FOREIGN KEY (workspace_id, paper_id) REFERENCES library_papers ON DELETE CASCADE
        );
        CREATE INDEX paper_indexes_pipeline ON paper_indexes(workspace_id, pipeline, id);
        CREATE TABLE paper_chunks (
            workspace_id uuid,
            index_id bigint,
            ordinal integer CHECK (ordinal >= 0),
            section text NOT NULL,
            section_kind text NOT NULL,
            first_page integer NOT NULL CHECK (first_page > 0),
            last_page integer NOT NULL CHECK (last_page >= first_page),
            body text NOT NULL,
            embedding real[] NOT NULL CHECK (array_ndims(embedding) = 1 AND cardinality(embedding) = 384),
            PRIMARY KEY (workspace_id, index_id, ordinal),
            FOREIGN KEY (workspace_id, index_id) REFERENCES paper_indexes ON DELETE CASCADE
        );
        CREATE TABLE paper_edges (
            workspace_id uuid,
            earlier bigint,
            later bigint CHECK (later > earlier),
            similarity real NOT NULL CHECK (similarity BETWEEN -1 AND 1),
            coverage integer NOT NULL CHECK (coverage > 0),
            earlier_chunk integer NOT NULL,
            later_chunk integer NOT NULL,
            PRIMARY KEY (workspace_id, earlier, later),
            FOREIGN KEY (workspace_id, earlier, earlier_chunk) REFERENCES paper_chunks ON DELETE CASCADE,
            FOREIGN KEY (workspace_id, later, later_chunk) REFERENCES paper_chunks ON DELETE CASCADE
        );
        CREATE INDEX paper_edges_later ON paper_edges(workspace_id, later);
    """)
    for table in TABLES:
        op.execute(f"""
            ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;
            CREATE POLICY team_reader ON {table} FOR SELECT USING (
                workspace_id::text = current_setting('blacklodge.workspace_id', true) AND
                EXISTS (SELECT 1 FROM memberships m WHERE m.workspace_id = {table}.workspace_id)
            );
        """)
    op.execute("""
        CREATE FUNCTION queue_paper_index(team uuid, article bigint, pipeline_version text) RETURNS bigint
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
        DECLARE file_name text;
        BEGIN
            PERFORM lock_team_writer(team);
            SELECT pdf INTO file_name FROM library_papers WHERE workspace_id = team AND id = article;
            IF file_name IS NULL THEN RETURN NULL; END IF;
            RETURN enqueue_background_job(team, 'indexing', 'index_paper', article::text,
                article || ':' || file_name || ':' || pipeline_version,
                jsonb_build_object('paper_id', article, 'pdf', file_name, 'pipeline', pipeline_version),
                0::smallint, 5, 0);
        END $$;

        CREATE FUNCTION queue_library_backfill(team uuid, pipeline_version text) RETURNS integer
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
        DECLARE article bigint;
        DECLARE total integer := 0;
        BEGIN
            PERFORM team_admin(team, true);
            FOR article IN
                SELECT p.id FROM library_papers p
                WHERE p.workspace_id = team AND p.pdf IS NOT NULL AND NOT EXISTS (
                    SELECT 1 FROM paper_indexes i WHERE i.workspace_id = team AND i.paper_id = p.id
                        AND i.pipeline = pipeline_version AND i.pdf = p.pdf
                )
            LOOP
                PERFORM queue_paper_index(team, article, pipeline_version);
                total := total + 1;
            END LOOP;
            RETURN total;
        END $$;

        CREATE FUNCTION paper_index_source(job bigint, token uuid)
        RETURNS TABLE (pdf text, size bigint)
        LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
            SELECT p.pdf, f.size FROM background_jobs j
            JOIN library_papers p ON p.workspace_id = j.workspace_id
                AND p.id = (j.payload->>'paper_id')::bigint AND p.pdf = j.payload->>'pdf'
            JOIN library_files f ON f.workspace_id = p.workspace_id AND f.name = p.pdf
            WHERE j.id = job AND j.kind = 'index_paper' AND j.state = 'running'
                AND j.lease_token = token AND j.lease_expires_at > clock_timestamp()
        $$;

        CREATE FUNCTION publish_paper_index(job bigint, chunks jsonb) RETURNS boolean
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
        DECLARE queued background_jobs%ROWTYPE;
        DECLARE generation bigint;
        DECLARE article bigint;
        DECLARE active_pdf text;
        BEGIN
            SELECT * INTO queued FROM background_jobs WHERE id = job AND kind = 'index_paper' AND state = 'succeeded';
            IF NOT FOUND THEN RETURN false; END IF;
            PERFORM 1 FROM workspaces WHERE id = queued.workspace_id FOR NO KEY UPDATE;
            article := (queued.payload->>'paper_id')::bigint;
            SELECT pdf INTO active_pdf FROM library_papers
                WHERE workspace_id = queued.workspace_id AND id = article FOR NO KEY UPDATE;
            IF active_pdf IS DISTINCT FROM queued.payload->>'pdf' THEN RETURN false; END IF;
            IF EXISTS (SELECT 1 FROM paper_indexes WHERE workspace_id = queued.workspace_id AND paper_id = article
                       AND pipeline = queued.payload->>'pipeline' AND pdf = active_pdf) THEN RETURN true; END IF;
            DELETE FROM paper_indexes WHERE workspace_id = queued.workspace_id AND paper_id = article
                AND pipeline = queued.payload->>'pipeline';
            INSERT INTO paper_indexes (workspace_id, paper_id, pipeline, pdf)
                VALUES (queued.workspace_id, article, queued.payload->>'pipeline', active_pdf) RETURNING id INTO generation;
            INSERT INTO paper_chunks
                SELECT queued.workspace_id, generation, c.ordinal, c.section, c.section_kind,
                       c.first_page, c.last_page, c.body, c.embedding
                FROM jsonb_to_recordset(chunks) AS c(ordinal integer, section text, section_kind text,
                    first_page integer, last_page integer, body text, embedding real[]);
            IF jsonb_array_length(chunks) > 0 THEN
                INSERT INTO background_jobs (workspace_id, requested_by, queue, kind, object_key,
                    dedup_key, payload, priority, max_attempts)
                    VALUES (queued.workspace_id, queued.requested_by, 'indexing', 'compare_paper', article::text,
                        generation::text, jsonb_build_object('index_id', generation), 1, 5)
                    ON CONFLICT (workspace_id, kind, dedup_key) DO NOTHING;
            END IF;
            RETURN true;
        END $$;

        CREATE FUNCTION paper_graph_chunks(job bigint, token uuid, after_index bigint)
        RETURNS TABLE (index_id bigint, ordinal integer, section_kind text, embedding real[])
        LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
            WITH target AS (
                SELECT i.* FROM background_jobs j JOIN paper_indexes i
                    ON i.workspace_id = j.workspace_id AND i.id = (j.payload->>'index_id')::bigint
                JOIN library_papers p ON p.workspace_id = i.workspace_id AND p.id = i.paper_id AND p.pdf = i.pdf
                WHERE j.id = job AND j.kind = 'compare_paper' AND j.state = 'running'
                    AND j.lease_token = token AND j.lease_expires_at > clock_timestamp()
            ), batch AS (
                SELECT i.workspace_id, i.id FROM target t JOIN paper_indexes i
                    ON i.workspace_id = t.workspace_id AND i.pipeline = t.pipeline
                JOIN library_papers p ON p.workspace_id = i.workspace_id AND p.id = i.paper_id AND p.pdf = i.pdf
                WHERE ((after_index IS NULL AND i.id = t.id)
                    OR (after_index IS NOT NULL AND i.id > after_index AND i.id < t.id))
                    AND EXISTS (SELECT 1 FROM paper_chunks c WHERE c.workspace_id = i.workspace_id AND c.index_id = i.id)
                ORDER BY i.id LIMIT 8
            )
            SELECT c.index_id, c.ordinal, c.section_kind, c.embedding
            FROM batch b JOIN paper_chunks c ON c.workspace_id = b.workspace_id AND c.index_id = b.id
            ORDER BY c.index_id, c.ordinal
        $$;

        CREATE FUNCTION publish_paper_edges(job bigint, edges jsonb) RETURNS boolean
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
        DECLARE target paper_indexes%ROWTYPE;
        BEGIN
            SELECT i.* INTO target FROM background_jobs j JOIN paper_indexes i
                ON i.workspace_id = j.workspace_id AND i.id = (j.payload->>'index_id')::bigint
                JOIN library_papers p ON p.workspace_id = i.workspace_id AND p.id = i.paper_id AND p.pdf = i.pdf
                WHERE j.id = job AND j.kind = 'compare_paper' AND j.state = 'succeeded'
                FOR NO KEY UPDATE OF i;
            IF NOT FOUND THEN RETURN false; END IF;
            INSERT INTO paper_edges (workspace_id, earlier, later, similarity, coverage, earlier_chunk, later_chunk)
                SELECT target.workspace_id, i.id, target.id, e.similarity, e.coverage, e.earlier_chunk, e.later_chunk
                FROM jsonb_to_recordset(edges) AS e(earlier bigint, similarity real, coverage integer,
                                                   earlier_chunk integer, later_chunk integer)
                JOIN paper_indexes i ON i.workspace_id = target.workspace_id AND i.id = e.earlier
                   AND i.id < target.id AND i.pipeline = target.pipeline
                JOIN library_papers p ON p.workspace_id = i.workspace_id AND p.id = i.paper_id AND p.pdf = i.pdf
                ON CONFLICT (workspace_id, earlier, later) DO NOTHING;
            RETURN true;
        END $$;
    """)
    op.execute("REVOKE ALL ON FUNCTION " + ", ".join(SIGNATURES) + " FROM PUBLIC")


def downgrade():
    op.execute("DROP FUNCTION " + ", ".join(reversed(SIGNATURES)))
    op.execute("DROP TABLE " + ", ".join(reversed(TABLES)))
