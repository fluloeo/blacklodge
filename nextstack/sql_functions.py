"""Small changes of existing database functions, used by migrations."""

from alembic import op
from sqlalchemy import text


def patch_function(signature, before, after):
    """Change one statement of an existing function. Fail when the function is not the one we expect."""
    source = (
        op.get_bind()
        .execute(text("SELECT pg_get_functiondef(CAST(:name AS regprocedure))"), {"name": signature})
        .scalar()
    )
    if source.count(before) != 1:
        raise RuntimeError(f"Unexpected source of {signature}")
    op.get_bind().exec_driver_sql(source.replace(before, after).replace("%", "%%"))


# A point of Roadmap without a task gets one of its own. Migration 0046 needs it already: names are lost on the way otherwise.
POINT_BECOMES_TASK = """CREATE OR REPLACE FUNCTION point_becomes_task() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
        DECLARE own uuid := gen_random_uuid();
        DECLARE lead memberships%ROWTYPE;
        BEGIN
            SELECT m.* INTO lead FROM unnest(NEW.people) WITH ORDINALITY u(called, place)
                JOIN memberships m ON m.workspace_id = NEW.workspace_id AND coalesce(m.name, m.user_id) = u.called
                ORDER BY u.place, m.active DESC LIMIT 1;
            INSERT INTO tasks (workspace_id, id, title, done, created_at, assignee_user_id, assignee_label, former_people)
                VALUES (NEW.workspace_id, own, coalesce(nullif(btrim(NEW.title), ''), '…'), NEW.done, NEW.created_at, lead.user_id,
                        coalesce(lead.name, lead.user_id, NEW.people[1]),
                        -- Names that belong to nobody in the team stay as they are.
                        ARRAY(SELECT u.called FROM unnest(NEW.people) WITH ORDINALITY u(called, place)
                            WHERE NOT EXISTS (SELECT 1 FROM memberships m WHERE m.workspace_id = NEW.workspace_id AND coalesce(m.name, m.user_id) = u.called)
                              AND (lead.user_id IS NOT NULL OR u.called <> NEW.people[1]) GROUP BY u.called ORDER BY min(u.place)));
            INSERT INTO task_helpers (workspace_id, task_id, user_id, label)
                SELECT DISTINCT ON (u.called) NEW.workspace_id, own, m.user_id, u.called FROM unnest(NEW.people) u(called)
                    JOIN memberships m ON m.workspace_id = NEW.workspace_id AND coalesce(m.name, m.user_id) = u.called
                    WHERE lead.name IS DISTINCT FROM u.called AND m.user_id IS DISTINCT FROM lead.user_id ORDER BY u.called, m.active DESC;
            NEW.task_id := own;
            NEW.synced := true;
            NEW.placed := true;
            NEW.people := '{}';
            RETURN NEW;
        END $$"""


# How 0047 counts the states of tasks. 0048 counts the same in one pass and comes back to this when it is undone.
TASK_STATES = """-- Whether the task remains on Roadmap when it leaves its meeting.
        CREATE OR REPLACE FUNCTION stays_on_roadmap(team uuid, task uuid) RETURNS boolean LANGUAGE sql STABLE SET search_path = pg_catalog, public, pg_temp AS $$
            SELECT EXISTS (SELECT 1 FROM tasks t JOIN meetings m ON m.workspace_id = team AND m.legacy_id = t.meeting_id
                JOIN roadmap_items i ON i.workspace_id = team AND i.task_id = t.id
                JOIN roadmap_stages s ON s.workspace_id = team AND s.legacy_id = i.stage_id
                WHERE t.workspace_id = team AND t.id = task AND NOT i.hidden AND (i.placed OR m.status <> 'active' OR NOT (i.synced AND s.synced)))
        $$;
        -- One short text for everything that is lost with a task. It changes with any of these things.
        CREATE OR REPLACE FUNCTION task_state(team uuid, task uuid) RETURNS text LANGUAGE sql STABLE SET search_path = pg_catalog, public, pg_temp AS $$
            SELECT md5(jsonb_build_array(t.revision, t.meeting_id, stays_on_roadmap(team, task),
                (SELECT max(r.revision) FROM task_results r WHERE r.workspace_id = team AND r.task_id = task),
                (SELECT jsonb_agg(r.id ORDER BY r.id) FROM task_reports r WHERE r.workspace_id = team AND r.task_id = task),
                (SELECT jsonb_agg(p.paper_id ORDER BY p.paper_id) FROM task_papers p WHERE p.workspace_id = team AND p.task_id = task),
                (SELECT jsonb_agg(d.block_id ORDER BY d.block_id) FROM task_descriptions d WHERE d.workspace_id = team AND d.task_id = task),
                (SELECT jsonb_agg(l.id ORDER BY l.id) FROM task_links l WHERE l.workspace_id = team AND l.task_id = task))::text)
            FROM tasks t WHERE t.workspace_id = team AND t.id = task
        $$;
        CREATE OR REPLACE FUNCTION meeting_state(team uuid, meeting bigint) RETURNS text LANGUAGE sql STABLE SET search_path = pg_catalog, public, pg_temp AS $$
            SELECT md5(jsonb_build_array(m.status, m.scheduled_at, (SELECT jsonb_agg(task_state(team, t.id) ORDER BY t.id) FROM tasks t
                WHERE t.workspace_id = team AND t.meeting_id = meeting))::text) FROM meetings m WHERE m.workspace_id = team AND m.legacy_id = meeting
        $$;
        CREATE OR REPLACE FUNCTION stage_state(team uuid, stage bigint) RETURNS text LANGUAGE sql STABLE SET search_path = pg_catalog, public, pg_temp AS $$
            SELECT md5(coalesce(jsonb_agg(jsonb_build_array(i.legacy_id, task_state(team, i.task_id)) ORDER BY i.legacy_id), '[]')::text)
                FROM roadmap_items i WHERE i.workspace_id = team AND i.stage_id = stage
        $$"""
