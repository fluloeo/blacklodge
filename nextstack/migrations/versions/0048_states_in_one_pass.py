"""The states of all tasks in one pass: calling a function for every task took longer than everything else on the page."""

from alembic import op

from nextstack.sql_functions import TASK_STATES

revision = "0048"
down_revision = "0047"

READ = "LANGUAGE sql STABLE SET search_path = pg_catalog, public, pg_temp AS $$"


def upgrade():
    # The values are the same as in 0047, so pages that are open now go on.
    op.execute(f"""
        CREATE VIEW task_states WITH (security_invoker = true) AS
            SELECT t.workspace_id, t.id AS task_id, y.stays, md5(jsonb_build_array(t.revision, t.meeting_id, y.stays,
                (SELECT max(r.revision) FROM task_results r WHERE r.workspace_id = t.workspace_id AND r.task_id = t.id),
                (SELECT jsonb_agg(r.id ORDER BY r.id) FROM task_reports r WHERE r.workspace_id = t.workspace_id AND r.task_id = t.id),
                (SELECT jsonb_agg(p.paper_id ORDER BY p.paper_id) FROM task_papers p WHERE p.workspace_id = t.workspace_id AND p.task_id = t.id),
                (SELECT jsonb_agg(d.block_id ORDER BY d.block_id) FROM task_descriptions d WHERE d.workspace_id = t.workspace_id AND d.task_id = t.id),
                (SELECT jsonb_agg(l.id ORDER BY l.id) FROM task_links l WHERE l.workspace_id = t.workspace_id AND l.task_id = t.id))::text) AS state
            FROM tasks t CROSS JOIN LATERAL (SELECT EXISTS (SELECT 1 FROM meetings m
                JOIN roadmap_items i ON i.workspace_id = t.workspace_id AND i.task_id = t.id
                JOIN roadmap_stages s ON s.workspace_id = t.workspace_id AND s.legacy_id = i.stage_id
                WHERE m.workspace_id = t.workspace_id AND m.legacy_id = t.meeting_id AND NOT i.hidden
                  AND (i.placed OR m.status <> 'active' OR NOT (i.synced AND s.synced))) AS stays) y;
        CREATE OR REPLACE FUNCTION stays_on_roadmap(team uuid, task uuid) RETURNS boolean {READ}
            SELECT EXISTS (SELECT 1 FROM task_states v WHERE v.workspace_id = team AND v.task_id = task AND v.stays)
        $$;
        CREATE OR REPLACE FUNCTION task_state(team uuid, task uuid) RETURNS text {READ}
            SELECT v.state FROM task_states v WHERE v.workspace_id = team AND v.task_id = task
        $$;
        CREATE OR REPLACE FUNCTION meeting_state(team uuid, meeting bigint) RETURNS text {READ}
            SELECT md5(jsonb_build_array(m.status, m.scheduled_at, (SELECT jsonb_agg(v.state ORDER BY t.id) FROM tasks t
                JOIN task_states v ON v.workspace_id = t.workspace_id AND v.task_id = t.id
                WHERE t.workspace_id = team AND t.meeting_id = meeting))::text) FROM meetings m WHERE m.workspace_id = team AND m.legacy_id = meeting
        $$;
        CREATE OR REPLACE FUNCTION stage_state(team uuid, stage bigint) RETURNS text {READ}
            SELECT md5(coalesce(jsonb_agg(jsonb_build_array(i.legacy_id, v.state) ORDER BY i.legacy_id), '[]')::text) FROM roadmap_items i
                LEFT JOIN task_states v ON v.workspace_id = i.workspace_id AND v.task_id = i.task_id WHERE i.workspace_id = team AND i.stage_id = stage
        $$;
    """)


def downgrade():
    op.execute(TASK_STATES)
    op.execute("DROP VIEW task_states")
