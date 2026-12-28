"""A task, a report or a link made again under the same ID is another one: what was seen before does not delete it."""

from alembic import op

revision = "0049"
down_revision = "0048"

MADE = ("tasks", "task_reports", "task_links")


def states(task, report, link):
    """The view of 0048. What is given goes into the state next to the numbers."""
    return f"""
        CREATE OR REPLACE VIEW task_states WITH (security_invoker = true) AS
            SELECT t.workspace_id, t.id AS task_id, y.stays, md5(jsonb_build_array({task}t.revision, t.meeting_id, y.stays,
                (SELECT max(r.revision) FROM task_results r WHERE r.workspace_id = t.workspace_id AND r.task_id = t.id),
                (SELECT jsonb_agg({report} ORDER BY r.id) FROM task_reports r WHERE r.workspace_id = t.workspace_id AND r.task_id = t.id),
                (SELECT jsonb_agg(p.paper_id ORDER BY p.paper_id) FROM task_papers p WHERE p.workspace_id = t.workspace_id AND p.task_id = t.id),
                (SELECT jsonb_agg(d.block_id ORDER BY d.block_id) FROM task_descriptions d WHERE d.workspace_id = t.workspace_id AND d.task_id = t.id),
                (SELECT jsonb_agg({link} ORDER BY l.id) FROM task_links l WHERE l.workspace_id = t.workspace_id AND l.task_id = t.id))::text) AS state
            FROM tasks t CROSS JOIN LATERAL (SELECT EXISTS (SELECT 1 FROM meetings m
                JOIN roadmap_items i ON i.workspace_id = t.workspace_id AND i.task_id = t.id
                JOIN roadmap_stages s ON s.workspace_id = t.workspace_id AND s.legacy_id = i.stage_id
                WHERE m.workspace_id = t.workspace_id AND m.legacy_id = t.meeting_id AND NOT i.hidden
                  AND (i.placed OR m.status <> 'active' OR NOT (i.synced AND s.synced))) AS stays) y;
    """


def upgrade():
    # `made` is different in every row and never changes, so the lists of tasks do not have to read what is attached.
    for table in MADE:
        op.execute(f"ALTER TABLE {table} ADD COLUMN made uuid NOT NULL DEFAULT gen_random_uuid()")
    # `made` of the task is in its state, and so in the states of its meeting and its stage.
    op.execute(states("t.id, t.made, ", "r.made", "l.made"))


def downgrade():
    op.execute(states("", "r.id", "l.id"))
    for table in MADE:
        op.execute(f"ALTER TABLE {table} DROP COLUMN made")
