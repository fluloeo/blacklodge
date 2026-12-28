"""Add team-scoped meeting, task and Roadmap writes."""

from alembic import op

revision = "0007"
down_revision = "0006"


def upgrade():
    op.execute("""
        CREATE POLICY team_task_insert ON tasks FOR INSERT WITH CHECK (
            workspace_id::text = current_setting('blacklodge.workspace_id', true) AND
            EXISTS (SELECT 1 FROM memberships m WHERE m.workspace_id = tasks.workspace_id)
        );

        CREATE FUNCTION lock_team_writer(team uuid) RETURNS void
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
        BEGIN
            PERFORM 1 FROM workspaces w WHERE w.id = team AND EXISTS (
                SELECT 1 FROM memberships m WHERE m.workspace_id = w.id AND m.active
                    AND m.user_id = current_setting('blacklodge.user_id', true)
            ) FOR NO KEY UPDATE;
            IF NOT FOUND OR NOT EXISTS (
                SELECT 1 FROM memberships WHERE workspace_id = team AND active
                    AND user_id = current_setting('blacklodge.user_id', true)
            ) THEN
                RAISE SQLSTATE 'P0002' USING MESSAGE = 'Team not found';
            END IF;
        END $$;

        CREATE FUNCTION schedule_meeting(team uuid, scheduled bigint) RETURNS bigint
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
        DECLARE meeting bigint;
        DECLARE stamp bigint := floor(extract(epoch FROM clock_timestamp()) * 1000);
        BEGIN
            PERFORM lock_team_writer(team);
            IF EXISTS (SELECT 1 FROM meetings WHERE workspace_id = team AND status = 'active') THEN
                RAISE SQLSTATE 'RS409' USING MESSAGE = 'The team already has an active meeting';
            END IF;
            SELECT coalesce(max(legacy_id), 0) + 1 INTO meeting FROM meetings WHERE workspace_id = team;
            INSERT INTO meetings VALUES (team, meeting, scheduled, scheduled, 'active', stamp, NULL);
            INSERT INTO team_audit (workspace_id, actor, action)
                VALUES (team, current_setting('blacklodge.user_id'), 'scheduled meeting');
            RETURN meeting;
        END $$;

        CREATE FUNCTION reschedule_meeting(team uuid, meeting bigint, expected bigint, scheduled bigint)
        RETURNS void
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
        DECLARE scheduled_before bigint;
        DECLARE history_id bigint;
        DECLARE stamp bigint := floor(extract(epoch FROM clock_timestamp()) * 1000);
        BEGIN
            PERFORM lock_team_writer(team);
            SELECT scheduled_at INTO scheduled_before FROM meetings
                WHERE workspace_id = team AND legacy_id = meeting AND status = 'active';
            IF NOT FOUND THEN
                RAISE SQLSTATE 'P0002' USING MESSAGE = 'Active meeting not found';
            END IF;
            IF scheduled_before = scheduled THEN RETURN; END IF;
            IF scheduled_before <> expected THEN
                RAISE SQLSTATE 'RS409' USING MESSAGE = 'Meeting changed. Reload it before rescheduling.';
            END IF;
            UPDATE meetings SET scheduled_at = scheduled WHERE workspace_id = team AND legacy_id = meeting;
            SELECT coalesce(max(legacy_id), 0) + 1 INTO history_id
                FROM meeting_reschedules WHERE workspace_id = team;
            INSERT INTO meeting_reschedules VALUES (team, history_id, meeting, scheduled_before, scheduled, stamp);
            INSERT INTO team_audit (workspace_id, actor, action)
                VALUES (team, current_setting('blacklodge.user_id'), 'rescheduled meeting');
        END $$;

        CREATE FUNCTION finish_meeting(team uuid, meeting bigint) RETURNS void
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
        DECLARE stamp bigint := floor(extract(epoch FROM clock_timestamp()) * 1000);
        BEGIN
            PERFORM lock_team_writer(team);
            UPDATE meetings SET status = 'done', closed_at = stamp
                WHERE workspace_id = team AND legacy_id = meeting AND status = 'active';
            IF NOT FOUND THEN
                IF EXISTS (SELECT 1 FROM meetings WHERE workspace_id = team AND legacy_id = meeting AND status = 'done')
                THEN RETURN; END IF;
                RAISE SQLSTATE 'P0002' USING MESSAGE = 'Active meeting not found';
            END IF;
            UPDATE roadmap_stages SET status = 'done', updated_at = stamp
                WHERE workspace_id = team AND meeting_id = meeting AND status = 'now';
            INSERT INTO team_audit (workspace_id, actor, action)
                VALUES (team, current_setting('blacklodge.user_id'), 'finished meeting');
        END $$;

        CREATE FUNCTION audit_task_title() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
        DECLARE actor text := nullif(current_setting('blacklodge.user_id', true), '');
        BEGIN
            IF actor IS NOT NULL THEN
                INSERT INTO team_audit (workspace_id, actor, action, task_id)
                    VALUES (NEW.workspace_id, actor,
                            CASE WHEN TG_OP = 'INSERT' THEN 'created task' ELSE 'renamed task' END, NEW.id);
            END IF;
            RETURN NEW;
        END $$;
        CREATE TRIGGER audit_task_created AFTER INSERT ON tasks
            FOR EACH ROW EXECUTE FUNCTION audit_task_title();
        CREATE TRIGGER audit_task_renamed AFTER UPDATE OF title ON tasks
            FOR EACH ROW WHEN (OLD.title IS DISTINCT FROM NEW.title)
            EXECUTE FUNCTION audit_task_title();

        CREATE FUNCTION add_task_to_roadmap(team uuid, task uuid) RETURNS bigint
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
        DECLARE source tasks%ROWTYPE;
        DECLARE meeting meetings%ROWTYPE;
        DECLARE stage bigint;
        DECLARE item bigint;
        DECLARE position integer;
        DECLARE stamp bigint := floor(extract(epoch FROM clock_timestamp()) * 1000);
        BEGIN
            PERFORM lock_team_writer(team);
            SELECT * INTO source FROM tasks WHERE workspace_id = team AND id = task FOR UPDATE;
            IF NOT FOUND THEN
                RAISE SQLSTATE 'P0002' USING MESSAGE = 'Task not found';
            END IF;
            SELECT legacy_id INTO item FROM roadmap_items WHERE workspace_id = team AND task_id = task;
            IF FOUND THEN RETURN item; END IF;
            IF NOT source.done OR source.meeting_id IS NULL THEN
                RAISE SQLSTATE 'RS409' USING MESSAGE = 'Complete a meeting task before adding it to Roadmap';
            END IF;
            SELECT * INTO STRICT meeting FROM meetings WHERE workspace_id = team AND legacy_id = source.meeting_id;
            SELECT legacy_id INTO stage FROM roadmap_stages
                WHERE workspace_id = team AND meeting_id = source.meeting_id;
            IF NOT FOUND THEN
                SELECT coalesce(max(legacy_id), 0) + 1,
                       coalesce(max(pos) FILTER (WHERE status <> 'next'), 0) + 1
                    INTO stage, position FROM roadmap_stages WHERE workspace_id = team;
                UPDATE roadmap_stages SET pos = pos + 1 WHERE workspace_id = team AND pos >= position;
                INSERT INTO roadmap_stages VALUES (
                    team, stage, position,
                    'Итоги ' || to_char(to_timestamp(meeting.scheduled_at / 1000.0)
                        AT TIME ZONE 'Europe/Moscow', 'DD.MM.YYYY'),
                    CASE WHEN meeting.status = 'active' THEN 'now' ELSE 'done' END,
                    '', '', stamp, stamp, source.meeting_id
                );
            END IF;
            SELECT coalesce(max(legacy_id), 0) + 1 INTO item FROM roadmap_items WHERE workspace_id = team;
            INSERT INTO roadmap_items VALUES (team, item, stage, source.title, true, stamp, task);
            UPDATE roadmap_stages SET updated_at = stamp WHERE workspace_id = team AND legacy_id = stage;
            INSERT INTO team_audit (workspace_id, actor, action, task_id)
                VALUES (team, current_setting('blacklodge.user_id'), 'added task to Roadmap', task);
            RETURN item;
        END $$;

        REVOKE ALL ON FUNCTION lock_team_writer(uuid), schedule_meeting(uuid,bigint),
            reschedule_meeting(uuid,bigint,bigint,bigint), finish_meeting(uuid,bigint), add_task_to_roadmap(uuid,uuid), audit_task_title() FROM PUBLIC;
    """)


def downgrade():
    op.execute("""
        DROP TRIGGER audit_task_created ON tasks;
        DROP TRIGGER audit_task_renamed ON tasks;
        DROP FUNCTION add_task_to_roadmap(uuid,uuid), schedule_meeting(uuid,bigint),
            reschedule_meeting(uuid,bigint,bigint,bigint), finish_meeting(uuid,bigint), lock_team_writer(uuid), audit_task_title();
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'blacklodge_api') THEN
                REVOKE INSERT (workspace_id, id, title, meeting_id, assignee_label, created_at),
                    UPDATE (title) ON tasks FROM blacklodge_api;
            END IF;
        END $$;
        DROP POLICY team_task_insert ON tasks;
    """)
