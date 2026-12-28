"""Store task reports, linked papers, checkpoint history and assignees."""

from alembic import op

revision = "0008"
down_revision = "0007"

TABLES = ("task_reports", "task_papers", "task_moves")


def upgrade():
    op.execute("""
        ALTER TABLE tasks ADD COLUMN assignee_user_id text;
        ALTER TABLE tasks ADD FOREIGN KEY (workspace_id, assignee_user_id)
            REFERENCES memberships ON DELETE SET NULL (assignee_user_id);

        CREATE TABLE task_reports (
            workspace_id uuid,
            task_id uuid,
            id uuid,
            filename text NOT NULL,
            content bytea NOT NULL CHECK (octet_length(content) <= 104857600),
            size integer GENERATED ALWAYS AS (octet_length(content)) STORED,
            PRIMARY KEY (workspace_id, task_id, id),
            FOREIGN KEY (workspace_id, task_id) REFERENCES tasks ON DELETE CASCADE
        );
        CREATE TABLE task_papers (
            workspace_id uuid,
            task_id uuid,
            paper_id bigint,
            PRIMARY KEY (workspace_id, task_id, paper_id),
            FOREIGN KEY (workspace_id, task_id) REFERENCES tasks ON DELETE CASCADE,
            FOREIGN KEY (workspace_id, paper_id) REFERENCES library_papers ON DELETE CASCADE
        );
        CREATE INDEX task_papers_by_paper ON task_papers (workspace_id, paper_id, task_id);
        CREATE TABLE task_moves (
            workspace_id uuid,
            task_id uuid,
            revision integer,
            from_meeting_id bigint NOT NULL,
            to_meeting_id bigint NOT NULL,
            moved_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (workspace_id, task_id, revision),
            FOREIGN KEY (workspace_id, task_id) REFERENCES tasks ON DELETE CASCADE
        );

        CREATE FUNCTION task_roster(team uuid)
        RETURNS TABLE (id text, name text)
        LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
            SELECT m.user_id, coalesce(m.name, m.user_id)
            FROM memberships m
            WHERE m.workspace_id = team AND m.active AND EXISTS (
                SELECT 1 FROM memberships viewer WHERE viewer.workspace_id = team AND viewer.active
                    AND viewer.user_id = current_setting('blacklodge.user_id', true)
            )
            ORDER BY 2, 1
        $$;

        CREATE FUNCTION carry_task(team uuid, task uuid, target bigint, expected integer)
        RETURNS tasks
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
        DECLARE source tasks%ROWTYPE;
        DECLARE moved tasks%ROWTYPE;
        BEGIN
            PERFORM lock_team_writer(team);
            SELECT * INTO source FROM tasks WHERE workspace_id = team AND id = task FOR UPDATE;
            IF NOT FOUND THEN
                RAISE SQLSTATE 'P0002' USING MESSAGE = 'Task not found';
            END IF;
            IF source.meeting_id = target AND EXISTS (
                SELECT 1 FROM task_moves WHERE workspace_id = team AND task_id = task
                    AND revision = expected::bigint + 1 AND to_meeting_id = target
            ) THEN RETURN source; END IF;
            IF source.revision <> expected THEN
                RAISE SQLSTATE 'RS409' USING MESSAGE = 'Task changed. Reload it before moving.';
            END IF;
            IF source.done OR source.meeting_id IS NULL OR source.meeting_id >= target OR NOT EXISTS (
                SELECT 1 FROM meetings WHERE workspace_id = team AND legacy_id = source.meeting_id AND status = 'done'
            ) OR NOT EXISTS (
                SELECT 1 FROM meetings WHERE workspace_id = team AND legacy_id = target AND status = 'active'
            ) THEN
                RAISE SQLSTATE 'RS409' USING MESSAGE = 'Move an unfinished task from a finished meeting to the active meeting';
            END IF;
            UPDATE tasks SET meeting_id = target, revision = source.revision + 1
                WHERE workspace_id = team AND id = task RETURNING * INTO moved;
            INSERT INTO task_moves (workspace_id, task_id, revision, from_meeting_id, to_meeting_id)
                VALUES (team, task, moved.revision, source.meeting_id, target);
            INSERT INTO team_audit (workspace_id, actor, action, task_id)
                VALUES (team, current_setting('blacklodge.user_id'), 'moved task to next checkpoint', task);
            RETURN moved;
        END $$;

        CREATE FUNCTION audit_task_assignment() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
        DECLARE actor text := nullif(current_setting('blacklodge.user_id', true), '');
        BEGIN
            IF actor IS NOT NULL THEN
                INSERT INTO team_audit (workspace_id, actor, action, task_id)
                    VALUES (NEW.workspace_id, actor, 'changed task assignee', NEW.id);
            END IF;
            RETURN NEW;
        END $$;
        CREATE TRIGGER audit_task_assignment AFTER UPDATE OF assignee_user_id, assignee_label ON tasks
            FOR EACH ROW WHEN (OLD.assignee_user_id IS DISTINCT FROM NEW.assignee_user_id
                               OR OLD.assignee_label IS DISTINCT FROM NEW.assignee_label)
            EXECUTE FUNCTION audit_task_assignment();
        REVOKE ALL ON FUNCTION audit_task_assignment() FROM PUBLIC;

        CREATE FUNCTION audit_task_material() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
        DECLARE actor text := nullif(current_setting('blacklodge.user_id', true), '');
        BEGIN
            IF actor IS NOT NULL THEN
                IF TG_OP = 'INSERT' THEN
                    INSERT INTO team_audit (workspace_id, actor, action, task_id)
                        VALUES (NEW.workspace_id, actor, TG_ARGV[0], NEW.task_id);
                ELSE
                    INSERT INTO team_audit (workspace_id, actor, action, task_id)
                        VALUES (OLD.workspace_id, actor, TG_ARGV[1], OLD.task_id);
                END IF;
            END IF;
            RETURN NULL;
        END $$;
        CREATE TRIGGER audit_task_report AFTER INSERT OR DELETE ON task_reports FOR EACH ROW
            EXECUTE FUNCTION audit_task_material('attached Markdown report', 'removed Markdown report');
        CREATE TRIGGER audit_task_paper AFTER INSERT OR DELETE ON task_papers FOR EACH ROW
            EXECUTE FUNCTION audit_task_material('linked library article', 'unlinked library article');
        REVOKE ALL ON FUNCTION task_roster(uuid), carry_task(uuid,uuid,bigint,integer),
            audit_task_material() FROM PUBLIC;
    """)
    for table in TABLES:
        op.execute(f"""
            ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;
            CREATE POLICY team_members_only ON {table} USING (
                workspace_id::text = current_setting('blacklodge.workspace_id', true) AND
                EXISTS (SELECT 1 FROM memberships m WHERE m.workspace_id = {table}.workspace_id)
            )
        """)


def downgrade():
    op.execute("""
        DROP TABLE task_moves, task_papers, task_reports;
        DROP FUNCTION carry_task(uuid,uuid,bigint,integer), task_roster(uuid), audit_task_material();
        DROP TRIGGER IF EXISTS audit_task_assignment ON tasks;
        DROP FUNCTION IF EXISTS audit_task_assignment();
        ALTER TABLE tasks DROP COLUMN assignee_user_id;
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'blacklodge_api') THEN
                REVOKE UPDATE (assignee_label) ON tasks FROM blacklodge_api;
            END IF;
        END $$;
    """)
