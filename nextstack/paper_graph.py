"""Read stored similarities and schedule the initial team backfill."""

from uuid import UUID

from fastapi import Depends
from psycopg import Connection

from nextstack.paper_similarity import MIN_SIMILARITY, MODEL, PIPELINE
from nextstack.teams import query


def add_paper_graph(router, team_connection, check_write_origin):
    path = "/workspaces/{workspace_id}/library/graph"

    @router.post(path + "/index", dependencies=[Depends(check_write_origin)])
    def backfill(workspace_id: UUID, db: Connection = Depends(team_connection)):
        """Read what has not been read, also after a failure. The answer: started now, and under way already."""
        return query(db, "SELECT * FROM queue_library_backfill(%s,%s)", (workspace_id, PIPELINE)).fetchone()

    @router.get(path)
    def graph(workspace_id: UUID, db: Connection = Depends(team_connection)):
        nodes = db.execute(
            """
            SELECT p.id, p.title, p.group_id, p.pdf IS NOT NULL AS has_pdf,
                   i.id IS NOT NULL AS indexed,
                   EXISTS (SELECT 1 FROM paper_chunks c WHERE c.workspace_id = p.workspace_id AND c.index_id = i.id)
                       AS has_chunks, r.state AS reading, r.error AS reading_error
            FROM library_papers p LEFT JOIN paper_indexes i
                ON i.workspace_id = p.workspace_id AND i.paper_id = p.id AND i.pdf = p.pdf AND i.pipeline = %s
            LEFT JOIN paper_reading(%s, %s) r ON r.paper_id = p.id
            WHERE p.workspace_id = %s ORDER BY p.id
        """,
            (PIPELINE, workspace_id, PIPELINE, workspace_id),
        ).fetchall()
        edges = db.execute(
            """
            WITH active AS (
                SELECT i.id, i.paper_id FROM paper_indexes i JOIN library_papers p
                    ON p.workspace_id = i.workspace_id AND p.id = i.paper_id AND p.pdf = i.pdf
                WHERE i.workspace_id = %s AND i.pipeline = %s
            ), pairs AS (
                SELECT e.*, l.paper_id AS source, r.paper_id AS target
                FROM paper_edges e JOIN active l ON l.id = e.earlier JOIN active r ON r.id = e.later
                WHERE e.workspace_id = %s AND e.similarity >= %s
            ), ranked AS (
                SELECT src, dst, row_number() OVER (PARTITION BY src ORDER BY similarity DESC, dst) AS rank
                FROM (
                    SELECT source AS src, target AS dst, similarity FROM pairs
                    UNION ALL SELECT target, source, similarity FROM pairs
                ) peers
            )
            SELECT e.source, e.target, e.similarity, e.coverage,
                   jsonb_build_object('section', a.section, 'page', a.first_page, 'excerpt',
                       CASE WHEN length(a.body) > 700 THEN left(a.body, 700) || '…' ELSE a.body END) AS left_chunk,
                   jsonb_build_object('section', b.section, 'page', b.first_page, 'excerpt',
                       CASE WHEN length(b.body) > 700 THEN left(b.body, 700) || '…' ELSE b.body END) AS right_chunk
            FROM pairs e JOIN ranked l ON l.src = e.source AND l.dst = e.target
                        JOIN ranked r ON r.src = e.target AND r.dst = e.source
            JOIN paper_chunks a ON a.workspace_id = e.workspace_id AND a.index_id = e.earlier AND a.ordinal = e.earlier_chunk
            JOIN paper_chunks b ON b.workspace_id = e.workspace_id AND b.index_id = e.later AND b.ordinal = e.later_chunk
            -- Both are among the five closest of each other, or one is among the two closest of the other.
            WHERE greatest(l.rank, r.rank) <= 5 OR least(l.rank, r.rank) <= 2
            ORDER BY e.similarity DESC, e.source, e.target
        """,
            (workspace_id, PIPELINE, workspace_id, MIN_SIMILARITY),
        ).fetchall()
        return {"pipeline": PIPELINE, "model": MODEL, "min_similarity": MIN_SIMILARITY, "nodes": nodes, "edges": edges}
