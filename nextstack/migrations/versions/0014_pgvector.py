"""Store existing embeddings in pgvector and calculate exact cosine scores in PostgreSQL."""

from alembic import op

revision = "0014"
down_revision = "0013"


def replace_chunk_reader(embedding):
    # Retain the old worker's array interface while its replacement reads only scores.
    op.execute(f"""
        CREATE OR REPLACE FUNCTION paper_graph_chunks(job bigint, token uuid, after_index bigint)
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
            SELECT c.index_id, c.ordinal, c.section_kind, {embedding}
            FROM batch b JOIN paper_chunks c ON c.workspace_id = b.workspace_id AND c.index_id = b.id
            ORDER BY c.index_id, c.ordinal
        $$;
    """)


def upgrade():
    op.execute("""
        CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public;

        ALTER TABLE paper_chunks DROP CONSTRAINT paper_chunks_embedding_check;
        ALTER TABLE paper_chunks ALTER COLUMN embedding TYPE public.vector(384) USING embedding::public.vector(384);
        ALTER TABLE paper_chunks ADD CONSTRAINT paper_chunks_embedding_nonzero CHECK (public.vector_norm(embedding) > 0);
    """)
    replace_chunk_reader("c.embedding::real[]")
    op.execute("""
        CREATE FUNCTION paper_graph_similarities(job bigint, token uuid, after_index bigint)
        RETURNS TABLE (earlier bigint, similarity double precision, coverage integer,
                       earlier_chunk integer, later_chunk integer)
        LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
            WITH target AS (
                SELECT i.* FROM background_jobs j JOIN paper_indexes i
                    ON i.workspace_id = j.workspace_id AND i.id = (j.payload->>'index_id')::bigint
                JOIN library_papers p ON p.workspace_id = i.workspace_id AND p.id = i.paper_id AND p.pdf = i.pdf
                WHERE j.id = job AND j.kind = 'compare_paper' AND j.state = 'running'
                    AND j.lease_token = token AND j.lease_expires_at > clock_timestamp()
            ), batch AS MATERIALIZED (
                SELECT i.workspace_id, i.id, t.id AS target_id FROM target t JOIN paper_indexes i
                    ON i.workspace_id = t.workspace_id AND i.pipeline = t.pipeline
                JOIN library_papers p ON p.workspace_id = i.workspace_id AND p.id = i.paper_id AND p.pdf = i.pdf
                WHERE i.id > after_index AND i.id < t.id
                    AND EXISTS (SELECT 1 FROM paper_chunks c WHERE c.workspace_id = i.workspace_id AND c.index_id = i.id)
                ORDER BY i.id LIMIT 8
            ), weights(kind, weight) AS (VALUES
                ('method', 0.35::double precision), ('results', 0.30), ('summary', 0.20),
                ('conclusion', 0.15), ('other', 0.10)
            ), scores AS MATERIALIZED (
                SELECT b.id, w.kind, w.weight, a.ordinal AS ordinal_a, z.ordinal AS ordinal_b,
                       1.0 - (a.embedding OPERATOR(public.<=>) z.embedding) AS score
                FROM batch b JOIN paper_chunks a ON a.workspace_id = b.workspace_id AND a.index_id = b.id
                JOIN paper_chunks z ON z.workspace_id = b.workspace_id AND z.index_id = b.target_id
                    AND z.section_kind = a.section_kind
                JOIN weights w ON w.kind = a.section_kind
            ), best_by_chunk AS (
                SELECT id, kind, weight, 0 AS direction, max(score) AS score
                    FROM scores GROUP BY id, kind, weight, ordinal_a
                UNION ALL
                SELECT id, kind, weight, 1 AS direction, max(score) AS score
                    FROM scores GROUP BY id, kind, weight, ordinal_b
            ), directional AS (
                SELECT id, kind, weight, avg(score) AS score FROM best_by_chunk GROUP BY id, kind, weight, direction
            ), sections AS (
                SELECT id, kind, weight, avg(score) AS score FROM directional GROUP BY id, kind, weight
            ), aggregate AS (
                SELECT id, greatest(-1.0, least(1.0, sum(weight * score) / sum(weight))) AS similarity,
                       count(*)::integer AS coverage
                FROM sections GROUP BY id
            ), passage AS (
                SELECT DISTINCT ON (id) id, ordinal_a, ordinal_b FROM scores
                ORDER BY id, score DESC, ordinal_a DESC, ordinal_b DESC
            )
            -- Keep peers without shared section types so the worker can advance its batch cursor.
            SELECT b.id, a.similarity, a.coverage, p.ordinal_a, p.ordinal_b
            FROM batch b LEFT JOIN aggregate a ON a.id = b.id LEFT JOIN passage p ON p.id = b.id
            ORDER BY b.id
        $$;
        REVOKE ALL ON FUNCTION paper_graph_similarities(bigint,uuid,bigint) FROM PUBLIC;
    """)


def downgrade():
    op.execute("""
        DROP FUNCTION paper_graph_similarities(bigint,uuid,bigint);
        ALTER TABLE paper_chunks DROP CONSTRAINT paper_chunks_embedding_nonzero;
        ALTER TABLE paper_chunks ALTER COLUMN embedding TYPE real[] USING embedding::real[];
        ALTER TABLE paper_chunks ADD CONSTRAINT paper_chunks_embedding_check
            CHECK (array_ndims(embedding) = 1 AND cardinality(embedding) = 384);
    """)
    replace_chunk_reader("c.embedding")
