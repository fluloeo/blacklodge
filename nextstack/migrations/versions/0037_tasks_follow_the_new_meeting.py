"""When a meeting is replaced, its unfinished tasks go to the new one. A task of a replaced meeting can also be moved by hand."""

from alembic import op

revision = "0037"
down_revision = "0036"

# Every mark in a function stands for its former and its new text.
FUNCTIONS = (
    """CREATE OR REPLACE FUNCTION public.replace_meeting(team uuid, meeting bigint, scheduled bigint)
 RETURNS bigint
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'public', 'pg_temp'
AS $function$
__DECLARE__        BEGIN
            PERFORM lock_team_writer(team);
            PERFORM check_meeting_time(scheduled);
__CLOSE__ THEN RAISE SQLSTATE 'RS409' USING MESSAGE = 'This meeting is already over. Reload the page.'; END IF;
            UPDATE roadmap_stages SET status = 'done', updated_at = stamp
                WHERE workspace_id = team AND meeting_id = meeting AND status = 'now' AND synced;
__MOVE__
        END $function$
""",
    """CREATE OR REPLACE FUNCTION public.carry_task(team uuid, task uuid, target bigint, expected integer)
 RETURNS tasks
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'public', 'pg_temp'
AS $function$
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
                SELECT 1 FROM meetings WHERE workspace_id = team AND legacy_id = __PAST__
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
        END $function$
""",
)

MARKS = {
    "__DECLARE__": (
        """        DECLARE stamp bigint := floor(extract(epoch FROM clock_timestamp()) * 1000);
""",
        """        DECLARE stamp bigint := floor(extract(epoch FROM clock_timestamp()) * 1000);
        DECLARE sync text := coalesce(current_setting('blacklodge.roadmap_sync', true), '');
        DECLARE following bigint;
        DECLARE task tasks%ROWTYPE;
""",
    ),
    "__CLOSE__": (
        """            UPDATE meetings SET status = 'replaced', closed_at = stamp
                WHERE workspace_id = team AND legacy_id = meeting AND status = 'active';
            IF NOT FOUND""",
        """            -- Roadmap waits until the tasks have moved, otherwise the stage of the old meeting would take their points with it.
            PERFORM set_config('blacklodge.roadmap_sync', 'off', true);
            UPDATE meetings SET status = 'replaced', closed_at = stamp
                WHERE workspace_id = team AND legacy_id = meeting AND status = 'active';
            IF NOT FOUND""",
    ),
    "__MOVE__": (
        """            RETURN schedule_meeting(team, scheduled);""",
        """            following := schedule_meeting(team, scheduled);
            PERFORM set_config('blacklodge.roadmap_sync', sync, true);
            -- What is not done yet belongs to the new meeting. Its points on Roadmap move with it.
            FOR task IN SELECT * FROM tasks t WHERE t.workspace_id = team AND t.meeting_id = meeting AND NOT t.done
                ORDER BY t.created_at, t.id FOR UPDATE LOOP
                UPDATE tasks SET meeting_id = following, revision = task.revision + 1 WHERE workspace_id = team AND id = task.id;
                INSERT INTO task_moves (workspace_id, task_id, revision, from_meeting_id, to_meeting_id)
                    VALUES (team, task.id, task.revision + 1, meeting, following);
                INSERT INTO team_audit (workspace_id, actor, action, task_id)
                    VALUES (team, current_setting('blacklodge.user_id'), 'moved task to next checkpoint', task.id);
            END LOOP;
            PERFORM sync_roadmap(team, meeting);
            RETURN following;""",
    ),
    "__PAST__": ("""source.meeting_id AND status = 'done'""", """source.meeting_id AND status <> 'active'"""),
}


def create(version):
    for body in FUNCTIONS:
        for mark, texts in MARKS.items():
            body = body.replace(mark, texts[version])
        op.get_bind().exec_driver_sql(body.replace("%", "%%"))  # REPLACE keeps the owner and the rights


def upgrade():
    create(1)


def downgrade():
    create(0)
