"""Restore Roadmap uniqueness and record task status changes."""

from alembic import op

revision = "0005"
down_revision = "0004"


def create_team_events(task_columns=False):
    extra_types = ", task_id uuid, task_done boolean" if task_columns else ""
    extra_values = ", a.task_id, a.task_done" if task_columns else ""
    op.execute(f"""
        DROP FUNCTION team_events(uuid);
        CREATE FUNCTION team_events(team uuid)
        RETURNS TABLE (id bigint, actor text, subject text, action text, happened_at timestamptz{extra_types})
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
        BEGIN
            PERFORM team_admin(team);
            RETURN QUERY
                SELECT a.id, coalesce(u.name, a.actor), coalesce(t.name, a.subject),
                       a.action, a.happened_at{extra_values}
                FROM team_audit a
                LEFT JOIN memberships u ON u.workspace_id = team AND u.user_id = a.actor
                LEFT JOIN memberships t ON t.workspace_id = team AND t.user_id = a.subject
                WHERE a.workspace_id = team ORDER BY a.id DESC LIMIT 100;
        END $$;
        REVOKE ALL ON FUNCTION team_events(uuid) FROM PUBLIC;
    """)


def replace_team_members(exclude_visits):
    activity_filter = "AND a.action <> 'opened workspace'" if exclude_visits else ""
    op.execute(f"""
        CREATE OR REPLACE FUNCTION team_members(team uuid)
        RETURNS TABLE (user_id text, name text, role text, active boolean, removed boolean,
                       last_visit timestamptz, last_action text, last_action_at timestamptz)
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
        BEGIN
            PERFORM team_admin(team);
            RETURN QUERY SELECT m.user_id, coalesce(m.name, m.user_id), m.role, m.active, m.removed,
                m.last_visit, e.action, e.happened_at
            FROM memberships m
            LEFT JOIN LATERAL (
                SELECT a.action, a.happened_at FROM team_audit a
                WHERE a.workspace_id = team AND a.actor = m.user_id {activity_filter}
                ORDER BY a.id DESC LIMIT 1
            ) e ON true WHERE m.workspace_id = team ORDER BY m.name NULLS LAST, m.user_id;
        END $$;
    """)


def upgrade():
    op.execute("""
        ALTER TABLE roadmap_stages ADD CONSTRAINT roadmap_one_stage_per_meeting
            UNIQUE (workspace_id, meeting_id);
        ALTER TABLE roadmap_items ADD CONSTRAINT roadmap_one_item_per_task
            UNIQUE (workspace_id, task_id);

        ALTER TABLE team_audit ADD COLUMN task_id uuid, ADD COLUMN task_done boolean;
        DROP FUNCTION record_task_change(uuid);

        CREATE FUNCTION audit_task_status() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
        DECLARE actor_id text := nullif(current_setting('blacklodge.user_id', true), '');
        BEGIN
            IF actor_id IS NOT NULL THEN
                INSERT INTO team_audit (workspace_id, actor, action, task_id, task_done)
                VALUES (NEW.workspace_id, actor_id, 'updated task', NEW.id, NEW.done);
            END IF;
            RETURN NEW;
        END $$;
        REVOKE ALL ON FUNCTION audit_task_status() FROM PUBLIC;
        CREATE TRIGGER audit_task_status AFTER UPDATE OF done ON tasks
            FOR EACH ROW WHEN (OLD.done IS DISTINCT FROM NEW.done)
            EXECUTE FUNCTION audit_task_status();
    """)
    create_team_events(task_columns=True)
    replace_team_members(exclude_visits=True)


def downgrade():
    replace_team_members(exclude_visits=False)
    create_team_events()
    op.execute("""
        DROP TRIGGER audit_task_status ON tasks;
        DROP FUNCTION audit_task_status();
        ALTER TABLE team_audit DROP COLUMN task_id, DROP COLUMN task_done;
        ALTER TABLE roadmap_items DROP CONSTRAINT roadmap_one_item_per_task;
        ALTER TABLE roadmap_stages DROP CONSTRAINT roadmap_one_stage_per_meeting;

        CREATE FUNCTION record_task_change(team uuid) RETURNS void
        LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
            INSERT INTO team_audit (workspace_id, actor, action)
            SELECT team, user_id, 'updated task' FROM memberships
            WHERE workspace_id = team AND user_id = current_setting('blacklodge.user_id', true) AND active
        $$;
        REVOKE ALL ON FUNCTION record_task_change(uuid) FROM PUBLIC;
    """)
