"""Tasks that are done after their meeting was replaced or finished appear on Roadmap too."""

from alembic import op

revision = "0036"
down_revision = "0035"

# Every mark in a function stands for its former and its new text.
FUNCTIONS = (
    """CREATE OR REPLACE FUNCTION public.open_meeting_stage(team uuid, meeting bigint)
 RETURNS roadmap_stages
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'public', 'pg_temp'
AS $function$
        DECLARE source meetings%ROWTYPE;
        DECLARE created roadmap_stages%ROWTYPE;
        DECLARE number bigint := next_team_id(team, 'roadmap_stages');
        DECLARE position integer;
        BEGIN
            SELECT * INTO STRICT source FROM meetings WHERE workspace_id = team AND legacy_id = meeting;
__PLACE__
            UPDATE roadmap_stages SET pos = pos + 1 WHERE workspace_id = team AND pos >= position;
            INSERT INTO roadmap_stages (workspace_id, legacy_id, pos, title, auto_title, status, period, note,
                                        created_at, updated_at, meeting_id, synced)
                VALUES (team, number, position, meeting_stage_title(source.scheduled_at), meeting_stage_title(source.scheduled_at),
                        CASE WHEN source.status = 'active' THEN 'now' ELSE 'done' END, '', '', floor(extract(epoch FROM clock_timestamp()) * 1000), floor(extract(epoch FROM clock_timestamp()) * 1000), meeting, true)
                RETURNING * INTO created;
            RETURN created;
        END $function$
""",
    """CREATE OR REPLACE FUNCTION public.sync_roadmap(team uuid, meeting bigint)
 RETURNS void
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'public', 'pg_temp'
AS $function$
        DECLARE source meetings%ROWTYPE;
        DECLARE stage roadmap_stages%ROWTYPE;
        DECLARE task tasks%ROWTYPE;
        DECLARE label text;
        DECLARE changed boolean;
        BEGIN
            IF current_setting('blacklodge.roadmap_sync', true) = 'off' THEN RETURN; END IF;
            SELECT * INTO source FROM meetings WHERE workspace_id = team AND legacy_id = meeting;
            IF NOT FOUND THEN RETURN; END IF;
            SELECT * INTO stage FROM roadmap_stages WHERE workspace_id = team AND meeting_id = meeting;
            IF NOT FOUND THEN
__FIRST__
                stage := open_meeting_stage(team, meeting);
            END IF;
            IF NOT stage.synced THEN RETURN; END IF;

            label := meeting_stage_title(source.scheduled_at);
            IF stage.title = stage.auto_title AND stage.title <> label THEN
                UPDATE roadmap_stages SET title = label, auto_title = label
                    WHERE workspace_id = team AND legacy_id = stage.legacy_id RETURNING * INTO stage;
            END IF;
            UPDATE roadmap_items i SET stage_id = stage.legacy_id, title = left(t.title, 300), done = t.done
                FROM tasks t WHERE t.workspace_id = team AND t.meeting_id = meeting AND i.workspace_id = team
                    AND i.task_id = t.id AND i.synced AND (i.stage_id, i.title, i.done) IS DISTINCT FROM
                        (stage.legacy_id, left(t.title, 300), t.done);
            changed := FOUND;
__ADD__
            -- Nobody wrote anything here, and the meeting has no tasks left or was called off with nothing done.
            IF source.status <> 'done' AND stage.title = stage.auto_title AND stage.note = '' AND stage.period = '' AND NOT EXISTS (
                SELECT 1 FROM roadmap_items i WHERE i.workspace_id = team AND i.stage_id = stage.legacy_id
                    AND (source.status = 'active' OR NOT i.hidden AND (i.done OR NOT i.synced))
            ) THEN
                DELETE FROM roadmap_stages WHERE workspace_id = team AND legacy_id = stage.legacy_id;
            ELSIF changed THEN
                UPDATE roadmap_stages SET updated_at = floor(extract(epoch FROM clock_timestamp()) * 1000) WHERE workspace_id = team AND legacy_id = stage.legacy_id;
            END IF;
        END $function$
""",
    """CREATE OR REPLACE FUNCTION public.add_task_to_roadmap(team uuid, task uuid)
 RETURNS bigint
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'public', 'pg_temp'
AS $function$
        DECLARE source tasks%ROWTYPE;
        DECLARE stage roadmap_stages%ROWTYPE;
        DECLARE item bigint;
        BEGIN
            PERFORM lock_team_writer(team);
            SELECT * INTO source FROM tasks WHERE workspace_id = team AND id = task FOR UPDATE;
            IF NOT FOUND THEN RAISE SQLSTATE 'P0002' USING MESSAGE = 'Task not found'; END IF;
            SELECT legacy_id INTO item FROM roadmap_items WHERE workspace_id = team AND task_id = task AND NOT hidden;
            IF FOUND THEN RETURN item; END IF;
            IF source.meeting_id IS NULL THEN
__MEETING__
            UPDATE meetings SET on_roadmap = true WHERE workspace_id = team AND legacy_id = source.meeting_id;
            UPDATE roadmap_items SET hidden = false, synced = true WHERE workspace_id = team AND task_id = task;
            SELECT * INTO stage FROM roadmap_stages WHERE workspace_id = team AND meeting_id = source.meeting_id;
            IF NOT FOUND THEN stage := open_meeting_stage(team, source.meeting_id); END IF;
            PERFORM sync_roadmap(team, source.meeting_id);
            SELECT legacy_id INTO item FROM roadmap_items WHERE workspace_id = team AND task_id = task;
            IF NOT FOUND THEN
                item := next_team_id(team, 'roadmap_items');
                INSERT INTO roadmap_items (workspace_id, legacy_id, stage_id, title, done, created_at, task_id, synced)
                    VALUES (team, item, stage.legacy_id, left(source.title, 300), source.done,
                            floor(extract(epoch FROM clock_timestamp()) * 1000), task, true);
            END IF;
            UPDATE roadmap_stages SET updated_at = floor(extract(epoch FROM clock_timestamp()) * 1000) WHERE workspace_id = team AND legacy_id = stage.legacy_id;
            INSERT INTO team_audit (workspace_id, actor, action, task_id)
                VALUES (team, current_setting('blacklodge.user_id'), 'added task to Roadmap', task);
            RETURN item;
        END $function$
""",
)

MARKS = {
    "__PLACE__": (
        """            SELECT coalesce(max(pos) FILTER (WHERE status <> 'next'), 0) + 1 INTO position
                FROM roadmap_stages WHERE workspace_id = team;""",
        """            -- Before the stages of later meetings, otherwise after everything that has begun.
            SELECT coalesce(min(pos) FILTER (WHERE meeting_id > meeting), max(pos) FILTER (WHERE status <> 'next') + 1, 1) INTO position
                FROM roadmap_stages WHERE workspace_id = team;""",
    ),
    "__FIRST__": (
        """                IF source.status <> 'active' OR NOT source.on_roadmap
                   OR NOT EXISTS (SELECT 1 FROM tasks WHERE workspace_id = team AND meeting_id = meeting) THEN RETURN; END IF;""",
        """                -- A meeting that is over gets a stage when one of its tasks is done later, from the journal.
                IF NOT source.on_roadmap OR NOT EXISTS (
                    SELECT 1 FROM tasks t WHERE t.workspace_id = team AND t.meeting_id = meeting AND (source.status = 'active' OR t.done)
                ) THEN RETURN; END IF;""",
    ),
    "__ADD__": (
        """            IF source.status = 'active' THEN
                FOR task IN SELECT * FROM tasks t WHERE t.workspace_id = team AND t.meeting_id = meeting AND NOT EXISTS (
                    SELECT 1 FROM roadmap_items i WHERE i.workspace_id = team AND i.task_id = t.id
                ) ORDER BY t.created_at, t.id LOOP
                    INSERT INTO roadmap_items (workspace_id, legacy_id, stage_id, title, done, created_at, task_id, synced)
                        VALUES (team, next_team_id(team, 'roadmap_items'), stage.legacy_id,
                                left(task.title, 300), task.done, floor(extract(epoch FROM clock_timestamp()) * 1000), task.id, true);
                    changed := true;
                END LOOP;
            END IF;""",
        """            FOR task IN SELECT * FROM tasks t WHERE t.workspace_id = team AND t.meeting_id = meeting
                AND (source.status = 'active' OR t.done) AND NOT EXISTS (
                    SELECT 1 FROM roadmap_items i WHERE i.workspace_id = team AND i.task_id = t.id
                ) ORDER BY t.created_at, t.id LOOP
                INSERT INTO roadmap_items (workspace_id, legacy_id, stage_id, title, done, created_at, task_id, synced)
                    VALUES (team, next_team_id(team, 'roadmap_items'), stage.legacy_id,
                            left(task.title, 300), task.done, floor(extract(epoch FROM clock_timestamp()) * 1000), task.id, true);
                changed := true;
            END LOOP;""",
    ),
    "__MEETING__": (
        """                RAISE SQLSTATE 'RS409' USING MESSAGE = 'Only a task of a meeting can go to Roadmap';
            END IF;""",
        """                RAISE SQLSTATE 'RS409' USING MESSAGE = 'Only a task of a meeting can go to Roadmap';
            END IF;
            -- Of a meeting that was called off only the results stay on Roadmap.
            IF NOT source.done AND EXISTS (
                SELECT 1 FROM meetings WHERE workspace_id = team AND legacy_id = source.meeting_id AND status = 'replaced'
            ) THEN
                RAISE SQLSTATE 'RS409' USING MESSAGE = 'This meeting was called off. The task goes to Roadmap when it is done.';
            END IF;""",
    ),
}


def create(version):
    for body in FUNCTIONS:
        for mark, texts in MARKS.items():
            body = body.replace(mark, texts[version])
        op.get_bind().exec_driver_sql(body.replace("%", "%%"))  # REPLACE keeps the owner and the rights


def upgrade():
    create(1)
    # Results that were lost this way before.
    op.execute("""
        SELECT sync_roadmap(workspace_id, legacy_id) FROM (
            SELECT workspace_id, legacy_id FROM meetings WHERE status = 'replaced' ORDER BY workspace_id, legacy_id
        ) earlier
    """)


def downgrade():
    create(0)
