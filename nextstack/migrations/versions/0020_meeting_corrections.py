"""Reject past meeting times, reopen a meeting closed by mistake and name Roadmap entries as before."""

from alembic import op

revision = "0020"
down_revision = "0019"

CLOCK = "floor(extract(epoch FROM clock_timestamp()) * 1000)"


def create_schedule_functions(check_time):
    check = "PERFORM check_meeting_time(scheduled);" if check_time else ""
    op.execute(f"""
        CREATE OR REPLACE FUNCTION schedule_meeting(team uuid, scheduled bigint) RETURNS bigint
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
        DECLARE meeting bigint;
        DECLARE stamp bigint := {CLOCK};
        BEGIN
            PERFORM lock_team_writer(team);
            IF EXISTS (SELECT 1 FROM meetings WHERE workspace_id = team AND status = 'active') THEN
                RAISE SQLSTATE 'RS409' USING MESSAGE = 'The team already has an active meeting';
            END IF;
            {check}
            SELECT coalesce(max(legacy_id), 0) + 1 INTO meeting FROM meetings WHERE workspace_id = team;
            INSERT INTO meetings VALUES (team, meeting, scheduled, scheduled, 'active', stamp, NULL);
            INSERT INTO team_audit (workspace_id, actor, action)
                VALUES (team, current_setting('blacklodge.user_id'), 'scheduled meeting');
            RETURN meeting;
        END $$;

        CREATE OR REPLACE FUNCTION reschedule_meeting(team uuid, meeting bigint, expected bigint, scheduled bigint)
        RETURNS void
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
        DECLARE scheduled_before bigint;
        DECLARE history_id bigint;
        DECLARE stamp bigint := {CLOCK};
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
            {check}
            UPDATE meetings SET scheduled_at = scheduled WHERE workspace_id = team AND legacy_id = meeting;
            SELECT coalesce(max(legacy_id), 0) + 1 INTO history_id
                FROM meeting_reschedules WHERE workspace_id = team;
            INSERT INTO meeting_reschedules VALUES (team, history_id, meeting, scheduled_before, scheduled, stamp);
            INSERT INTO team_audit (workspace_id, actor, action)
                VALUES (team, current_setting('blacklodge.user_id'), 'rescheduled meeting');
        END $$;
    """)


def create_roadmap_copy(stage_title, item_title, allowed, item_done):
    op.execute(f"""
        CREATE OR REPLACE FUNCTION add_task_to_roadmap(team uuid, task uuid) RETURNS bigint
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
        DECLARE source tasks%ROWTYPE;
        DECLARE meeting meetings%ROWTYPE;
        DECLARE held timestamp;
        DECLARE person text;
        DECLARE stage bigint;
        DECLARE item bigint;
        DECLARE position integer;
        DECLARE stamp bigint := {CLOCK};
        BEGIN
            PERFORM lock_team_writer(team);
            SELECT * INTO source FROM tasks WHERE workspace_id = team AND id = task FOR UPDATE;
            IF NOT FOUND THEN
                RAISE SQLSTATE 'P0002' USING MESSAGE = 'Task not found';
            END IF;
            SELECT legacy_id INTO item FROM roadmap_items WHERE workspace_id = team AND task_id = task;
            IF FOUND THEN RETURN item; END IF;
            SELECT * INTO meeting FROM meetings WHERE workspace_id = team AND legacy_id = source.meeting_id;
            IF meeting.legacy_id IS NULL OR NOT ({allowed}) THEN
                RAISE SQLSTATE 'RS409' USING MESSAGE = 'Complete a meeting task before adding it to Roadmap';
            END IF;
            held := to_timestamp(meeting.scheduled_at / 1000.0) AT TIME ZONE 'Europe/Moscow';
            SELECT coalesce(m.name, source.assignee_label) INTO person FROM (SELECT 1) one
                LEFT JOIN memberships m ON m.workspace_id = team AND m.user_id = source.assignee_user_id;
            person := CASE person WHEN 'clara' THEN 'Клара' WHEN 'alice' THEN 'Алиса' WHEN 'boris' THEN 'Борис' ELSE person END;
            SELECT legacy_id INTO stage FROM roadmap_stages
                WHERE workspace_id = team AND meeting_id = source.meeting_id;
            IF NOT FOUND THEN
                SELECT coalesce(max(legacy_id), 0) + 1,
                       coalesce(max(pos) FILTER (WHERE status <> 'next'), 0) + 1
                    INTO stage, position FROM roadmap_stages WHERE workspace_id = team;
                UPDATE roadmap_stages SET pos = pos + 1 WHERE workspace_id = team AND pos >= position;
                INSERT INTO roadmap_stages VALUES (
                    team, stage, position, {stage_title},
                    CASE WHEN meeting.status = 'active' THEN 'now' ELSE 'done' END,
                    '', '', stamp, stamp, source.meeting_id
                );
            END IF;
            SELECT coalesce(max(legacy_id), 0) + 1 INTO item FROM roadmap_items WHERE workspace_id = team;
            INSERT INTO roadmap_items VALUES (team, item, stage, {item_title}, {item_done}, stamp, task);
            UPDATE roadmap_stages SET updated_at = stamp WHERE workspace_id = team AND legacy_id = stage;
            INSERT INTO team_audit (workspace_id, actor, action, task_id)
                VALUES (team, current_setting('blacklodge.user_id'), 'added task to Roadmap', task);
            RETURN item;
        END $$;
    """)


def upgrade():
    op.execute(f"""
        CREATE FUNCTION check_meeting_time(scheduled bigint) RETURNS void
        LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $$
        BEGIN
            IF scheduled <= {CLOCK} THEN
                RAISE SQLSTATE 'RS400' USING MESSAGE = 'That time has already passed';
            END IF;
            IF scheduled > {CLOCK} + 5 * 366 * 86400000::bigint THEN
                RAISE SQLSTATE 'RS400' USING MESSAGE = 'Too far in the future';
            END IF;
        END $$;

        CREATE FUNCTION reopen_meeting(team uuid, meeting bigint) RETURNS void
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
        DECLARE closed meetings%ROWTYPE;
        BEGIN
            PERFORM lock_team_writer(team);
            SELECT * INTO closed FROM meetings WHERE workspace_id = team AND legacy_id = meeting;
            IF NOT FOUND THEN
                RAISE SQLSTATE 'P0002' USING MESSAGE = 'Meeting not found';
            END IF;
            IF closed.status = 'active' THEN RETURN; END IF;
            IF closed.status <> 'done' OR EXISTS (
                SELECT 1 FROM meetings WHERE workspace_id = team AND legacy_id > meeting
            ) THEN
                RAISE SQLSTATE 'RS409' USING MESSAGE = 'Another meeting has started since then';
            END IF;
            UPDATE meetings SET status = 'active', closed_at = NULL WHERE workspace_id = team AND legacy_id = meeting;
            -- Closing marks the stage with the same moment. A stage edited since then keeps its status.
            UPDATE roadmap_stages SET status = 'now'
                WHERE workspace_id = team AND meeting_id = meeting AND status = 'done' AND updated_at = closed.closed_at;
            INSERT INTO team_audit (workspace_id, actor, action)
                VALUES (team, current_setting('blacklodge.user_id'), 'reopened meeting');
        END $$;
        REVOKE ALL ON FUNCTION check_meeting_time(bigint), reopen_meeting(uuid,bigint) FROM PUBLIC;
    """)
    create_schedule_functions(check_time=True)
    months = "'января','февраля','марта','апреля','мая','июня','июля','августа','сентября','октября','ноября','декабря'"
    create_roadmap_copy(
        stage_title=f"'Итоги ' || extract(day FROM held) || ' ' || (ARRAY[{months}])[extract(month FROM held)::integer]",
        item_title="left(coalesce(person || ': ', '') || source.title, 300)",
        allowed="source.done OR meeting.status <> 'active'",
        item_done="source.done",
    )


def downgrade():
    create_roadmap_copy(
        stage_title="'Итоги ' || to_char(held, 'DD.MM.YYYY')",
        item_title="source.title",
        allowed="source.done",
        item_done="true",
    )
    create_schedule_functions(check_time=False)
    op.execute("DROP FUNCTION reopen_meeting(uuid,bigint), check_meeting_time(bigint)")
