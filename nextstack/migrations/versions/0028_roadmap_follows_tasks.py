"""The stage of a meeting follows its tasks. A stage or a point can be pinned and then stays as it is."""

from alembic import op

from nextstack.sql_functions import patch_function

revision = "0028"
down_revision = "0027"

STAMP = "floor(extract(epoch FROM clock_timestamp()) * 1000)"
HEAD = "LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$"
MONTHS = "'января','февраля','марта','апреля','мая','июня','июля','августа','сентября','октября','ноября','декабря'"
FINISHED = "WHERE workspace_id = team AND meeting_id = meeting AND status = 'now';"
PATCHES = (
    ("finish_meeting(uuid,bigint)", FINISHED, FINISHED[:-1] + " AND synced;"),
    ("replace_meeting(uuid,bigint,bigint)", FINISHED, FINISHED[:-1] + " AND synced;"),
    (
        "reopen_meeting(uuid,bigint)",
        "AND status = 'done' AND updated_at = closed.closed_at;",
        "AND status = 'done' AND synced;",
    ),
    # Ticking or rewriting a point that follows a task changes the task, and the task changes the point.
    ("edit_roadmap_item(uuid,bigint,text,text,boolean)", "IF NOT FOUND THEN", "IF NOT FOUND OR source.hidden THEN"),
    (
        "edit_roadmap_item(uuid,bigint,text,text,boolean)",
        "AND source.done = coalesce(checked, source.done) THEN RETURN; END IF;",
        "AND source.done = coalesce(checked, source.done) THEN RETURN; END IF;\n"
        "            IF edit_followed_task(source, label, checked) THEN RETURN; END IF;",
    ),
    (
        "delete_roadmap_item(uuid,bigint)",
        "DELETE FROM roadmap_items WHERE workspace_id = team AND legacy_id = item RETURNING stage_id INTO stage;\n"
        "            IF NOT FOUND THEN",
        "stage := remove_roadmap_point(team, item);\n            IF stage IS NULL THEN",
    ),
    (
        "change_roadmap_stage(uuid,bigint,bigint,text,text,text,text,text)",
        "DELETE FROM roadmap_stages WHERE workspace_id = team AND legacy_id = stage;",
        "UPDATE meetings SET on_roadmap = false WHERE workspace_id = team AND legacy_id = current_stage.meeting_id;\n"
        "                    DELETE FROM roadmap_stages WHERE workspace_id = team AND legacy_id = stage;",
    ),
)


def upgrade():
    op.execute(f"""
        -- on_roadmap is false when someone deleted the stage of this meeting: it must not come back by itself.
        ALTER TABLE meetings ADD COLUMN on_roadmap boolean NOT NULL DEFAULT true;
        -- auto_title is the last automatic title. A title changed by hand differs from it and is kept.
        ALTER TABLE roadmap_stages ADD COLUMN synced boolean NOT NULL DEFAULT false, ADD COLUMN auto_title text;
        -- A deleted point of a task stays hidden, otherwise the task would add it again.
        ALTER TABLE roadmap_items ADD COLUMN synced boolean NOT NULL DEFAULT false,
            ADD COLUMN hidden boolean NOT NULL DEFAULT false;

        CREATE FUNCTION meeting_stage_title(scheduled bigint) RETURNS text
        LANGUAGE sql SET search_path = pg_catalog, public, pg_temp AS $$
            SELECT 'Итоги ' || extract(day FROM held) || ' ' || (ARRAY[{MONTHS}])[extract(month FROM held)::integer]
            FROM (SELECT to_timestamp(scheduled / 1000.0) AT TIME ZONE 'Europe/Moscow' AS held) day
        $$;

        CREATE FUNCTION task_point_prefix(source tasks) RETURNS text {HEAD}
        DECLARE person text;
        BEGIN
            SELECT coalesce(m.name, source.assignee_label) INTO person FROM (SELECT 1) one
                LEFT JOIN memberships m ON m.workspace_id = source.workspace_id AND m.user_id = source.assignee_user_id;
            RETURN coalesce(CASE person WHEN 'clara' THEN 'Клара' WHEN 'alice' THEN 'Алиса' WHEN 'boris' THEN 'Борис'
                ELSE person END || ': ', '');
        END $$;

        CREATE FUNCTION open_meeting_stage(team uuid, meeting bigint) RETURNS roadmap_stages {HEAD}
        DECLARE source meetings%ROWTYPE;
        DECLARE created roadmap_stages%ROWTYPE;
        DECLARE number bigint := next_team_id(team, 'roadmap_stages');
        DECLARE position integer;
        BEGIN
            SELECT * INTO STRICT source FROM meetings WHERE workspace_id = team AND legacy_id = meeting;
            SELECT coalesce(max(pos) FILTER (WHERE status <> 'next'), 0) + 1 INTO position
                FROM roadmap_stages WHERE workspace_id = team;
            UPDATE roadmap_stages SET pos = pos + 1 WHERE workspace_id = team AND pos >= position;
            INSERT INTO roadmap_stages (workspace_id, legacy_id, pos, title, auto_title, status, period, note,
                                        created_at, updated_at, meeting_id, synced)
                VALUES (team, number, position, meeting_stage_title(source.scheduled_at), meeting_stage_title(source.scheduled_at),
                        CASE WHEN source.status = 'active' THEN 'now' ELSE 'done' END, '', '', {STAMP}, {STAMP}, meeting, true)
                RETURNING * INTO created;
            RETURN created;
        END $$;

        -- Bring the stage of one meeting in line with its tasks. Safe to repeat.
        CREATE FUNCTION sync_roadmap(team uuid, meeting bigint) RETURNS void {HEAD}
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
                IF source.status <> 'active' OR NOT source.on_roadmap
                   OR NOT EXISTS (SELECT 1 FROM tasks WHERE workspace_id = team AND meeting_id = meeting) THEN RETURN; END IF;
                stage := open_meeting_stage(team, meeting);
            END IF;
            IF NOT stage.synced THEN RETURN; END IF;

            label := meeting_stage_title(source.scheduled_at);
            IF stage.title = stage.auto_title AND stage.title <> label THEN
                UPDATE roadmap_stages SET title = label, auto_title = label
                    WHERE workspace_id = team AND legacy_id = stage.legacy_id RETURNING * INTO stage;
            END IF;
            UPDATE roadmap_items i SET stage_id = stage.legacy_id, title = left(task_point_prefix(t) || t.title, 300), done = t.done
                FROM tasks t WHERE t.workspace_id = team AND t.meeting_id = meeting AND i.workspace_id = team
                    AND i.task_id = t.id AND i.synced AND (i.stage_id, i.title, i.done) IS DISTINCT FROM
                        (stage.legacy_id, left(task_point_prefix(t) || t.title, 300), t.done);
            changed := FOUND;
            IF source.status = 'active' THEN
                FOR task IN SELECT * FROM tasks t WHERE t.workspace_id = team AND t.meeting_id = meeting AND NOT EXISTS (
                    SELECT 1 FROM roadmap_items i WHERE i.workspace_id = team AND i.task_id = t.id
                ) ORDER BY t.created_at, t.id LOOP
                    INSERT INTO roadmap_items (workspace_id, legacy_id, stage_id, title, done, created_at, task_id, synced)
                        VALUES (team, next_team_id(team, 'roadmap_items'), stage.legacy_id,
                                left(task_point_prefix(task) || task.title, 300), task.done, {STAMP}, task.id, true);
                    changed := true;
                END LOOP;
            END IF;
            -- Nobody wrote anything here, and the meeting has no tasks left or was called off with nothing done.
            IF source.status <> 'done' AND stage.title = stage.auto_title AND stage.note = '' AND stage.period = '' AND NOT EXISTS (
                SELECT 1 FROM roadmap_items i WHERE i.workspace_id = team AND i.stage_id = stage.legacy_id
                    AND (source.status = 'active' OR NOT i.hidden AND (i.done OR NOT i.synced))
            ) THEN
                DELETE FROM roadmap_stages WHERE workspace_id = team AND legacy_id = stage.legacy_id;
            ELSIF changed THEN
                UPDATE roadmap_stages SET updated_at = {STAMP} WHERE workspace_id = team AND legacy_id = stage.legacy_id;
            END IF;
        END $$;

        CREATE FUNCTION task_changes_roadmap() RETURNS trigger {HEAD}
        BEGIN
            IF current_setting('blacklodge.roadmap_sync', true) = 'off' THEN RETURN coalesce(NEW, OLD); END IF;
            IF TG_OP = 'DELETE' THEN
                -- Points of past meetings outlive the journal entry.
                DELETE FROM roadmap_items i USING roadmap_stages s, meetings m
                    WHERE i.workspace_id = OLD.workspace_id AND i.task_id = OLD.id AND (i.hidden OR i.synced AND s.synced AND m.status = 'active')
                      AND s.workspace_id = i.workspace_id AND s.legacy_id = i.stage_id
                      AND m.workspace_id = i.workspace_id AND m.legacy_id = OLD.meeting_id;
                RETURN OLD;
            END IF;
            IF TG_OP = 'UPDATE' AND NEW.meeting_id IS DISTINCT FROM OLD.meeting_id THEN
                -- A pinned point stays with the old meeting as text. The task gets a new point.
                UPDATE roadmap_items i SET task_id = NULL, synced = false FROM roadmap_stages s
                    WHERE i.workspace_id = NEW.workspace_id AND i.task_id = NEW.id AND NOT i.hidden
                      AND s.workspace_id = i.workspace_id AND s.legacy_id = i.stage_id AND NOT (i.synced AND s.synced);
            END IF;
            PERFORM sync_roadmap(NEW.workspace_id, NEW.meeting_id);
            RETURN NEW;
        END $$;
        CREATE TRIGGER task_changes_roadmap AFTER INSERT OR UPDATE OF title, done, meeting_id, assignee_user_id, assignee_label
            ON tasks FOR EACH ROW EXECUTE FUNCTION task_changes_roadmap();
        CREATE TRIGGER deleted_task_leaves_roadmap BEFORE DELETE ON tasks FOR EACH ROW EXECUTE FUNCTION task_changes_roadmap();

        CREATE FUNCTION meeting_changes_roadmap() RETURNS trigger {HEAD}
        BEGIN
            IF TG_TABLE_NAME = 'meetings' THEN
                PERFORM sync_roadmap(NEW.workspace_id, NEW.legacy_id);
            ELSIF TG_TABLE_NAME = 'memberships' THEN
                PERFORM sync_roadmap(m.workspace_id, m.legacy_id) FROM meetings m
                    WHERE m.workspace_id = NEW.workspace_id AND m.status = 'active';
            ELSE
                PERFORM sync_roadmap(OLD.workspace_id, OLD.meeting_id);
            END IF;
            RETURN NULL;
        END $$;
        CREATE TRIGGER meeting_changes_roadmap AFTER UPDATE OF scheduled_at, status ON meetings
            FOR EACH ROW EXECUTE FUNCTION meeting_changes_roadmap();
        CREATE TRIGGER name_changes_roadmap AFTER UPDATE OF name ON memberships
            FOR EACH ROW WHEN (OLD.name IS DISTINCT FROM NEW.name) EXECUTE FUNCTION meeting_changes_roadmap();
        CREATE TRIGGER last_task_leaves_roadmap AFTER DELETE ON tasks
            FOR EACH ROW EXECUTE FUNCTION meeting_changes_roadmap();

        CREATE FUNCTION edit_followed_task(point roadmap_items, label text, checked boolean) RETURNS boolean {HEAD}
        DECLARE source tasks%ROWTYPE;
        DECLARE prefix text;
        BEGIN
            IF NOT point.synced OR NOT EXISTS (
                SELECT 1 FROM roadmap_stages WHERE workspace_id = point.workspace_id AND legacy_id = point.stage_id AND synced
            ) THEN RETURN false; END IF;
            SELECT * INTO source FROM tasks WHERE workspace_id = point.workspace_id AND id = point.task_id FOR UPDATE;
            IF NOT FOUND THEN RETURN false; END IF;
            prefix := task_point_prefix(source);
            -- The point shows "Name: text". Only the text belongs to the task.
            IF label = point.title THEN label := NULL;
            ELSIF prefix <> '' AND starts_with(label || ' ', prefix) THEN label := substr(label, length(prefix) + 1);
            END IF;
            IF btrim(label) = '' THEN RAISE SQLSTATE 'RS400' USING MESSAGE = 'Write the text of the task'; END IF;
            UPDATE tasks SET title = coalesce(btrim(label), title), done = coalesce(checked, done), revision = revision + 1
                WHERE workspace_id = source.workspace_id AND id = source.id;
            RETURN true;
        END $$;

        CREATE FUNCTION remove_roadmap_point(team uuid, item bigint) RETURNS bigint {HEAD}
        DECLARE stage bigint;
        BEGIN
            UPDATE roadmap_items SET hidden = true, synced = true
                WHERE workspace_id = team AND legacy_id = item AND task_id IS NOT NULL AND NOT hidden RETURNING stage_id INTO stage;
            IF NOT FOUND THEN
                DELETE FROM roadmap_items WHERE workspace_id = team AND legacy_id = item AND task_id IS NULL
                    RETURNING stage_id INTO stage;
            END IF;
            RETURN stage;
        END $$;

        CREATE OR REPLACE FUNCTION add_task_to_roadmap(team uuid, task uuid) RETURNS bigint {HEAD}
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
                RAISE SQLSTATE 'RS409' USING MESSAGE = 'Only a task of a meeting can go to Roadmap';
            END IF;
            UPDATE meetings SET on_roadmap = true WHERE workspace_id = team AND legacy_id = source.meeting_id;
            UPDATE roadmap_items SET hidden = false, synced = true WHERE workspace_id = team AND task_id = task;
            SELECT * INTO stage FROM roadmap_stages WHERE workspace_id = team AND meeting_id = source.meeting_id;
            IF NOT FOUND THEN stage := open_meeting_stage(team, source.meeting_id); END IF;
            PERFORM sync_roadmap(team, source.meeting_id);
            SELECT legacy_id INTO item FROM roadmap_items WHERE workspace_id = team AND task_id = task;
            IF NOT FOUND THEN
                item := next_team_id(team, 'roadmap_items');
                INSERT INTO roadmap_items (workspace_id, legacy_id, stage_id, title, done, created_at, task_id, synced)
                    VALUES (team, item, stage.legacy_id, left(task_point_prefix(source) || source.title, 300), source.done,
                            {STAMP}, task, true);
            END IF;
            UPDATE roadmap_stages SET updated_at = {STAMP} WHERE workspace_id = team AND legacy_id = stage.legacy_id;
            INSERT INTO team_audit (workspace_id, actor, action, task_id)
                VALUES (team, current_setting('blacklodge.user_id'), 'added task to Roadmap', task);
            RETURN item;
        END $$;

        CREATE FUNCTION pin_roadmap_stage(team uuid, stage bigint, pinned boolean) RETURNS void {HEAD}
        DECLARE source roadmap_stages%ROWTYPE;
        DECLARE meeting meetings%ROWTYPE;
        BEGIN
            PERFORM lock_team_writer(team);
            SELECT * INTO source FROM roadmap_stages WHERE workspace_id = team AND legacy_id = stage;
            IF NOT FOUND THEN RAISE SQLSTATE 'P0002' USING MESSAGE = 'Roadmap stage not found'; END IF;
            SELECT * INTO meeting FROM meetings WHERE workspace_id = team AND legacy_id = source.meeting_id;
            IF NOT FOUND THEN RAISE SQLSTATE 'RS409' USING MESSAGE = 'This stage does not belong to a meeting'; END IF;
            IF source.synced <> pinned THEN RETURN; END IF;
            UPDATE roadmap_stages SET synced = NOT pinned, updated_at = {STAMP},
                auto_title = coalesce(auto_title, meeting_stage_title(meeting.scheduled_at)),
                status = CASE WHEN pinned THEN status WHEN meeting.status = 'active' THEN 'now' ELSE 'done' END
                WHERE workspace_id = team AND legacy_id = stage;
            PERFORM sync_roadmap(team, meeting.legacy_id);
            INSERT INTO team_audit (workspace_id, actor, action) VALUES (team, current_setting('blacklodge.user_id'),
                CASE WHEN pinned THEN 'pinned Roadmap stage' ELSE 'synced Roadmap stage' END);
        END $$;

        CREATE FUNCTION pin_roadmap_item(team uuid, item bigint, pinned boolean) RETURNS void {HEAD}
        DECLARE source roadmap_items%ROWTYPE;
        BEGIN
            PERFORM lock_team_writer(team);
            SELECT * INTO source FROM roadmap_items WHERE workspace_id = team AND legacy_id = item AND NOT hidden;
            IF NOT FOUND THEN RAISE SQLSTATE 'P0002' USING MESSAGE = 'Roadmap point not found'; END IF;
            IF source.task_id IS NULL THEN RAISE SQLSTATE 'RS409' USING MESSAGE = 'This point does not belong to a task'; END IF;
            IF source.synced <> pinned THEN RETURN; END IF;
            UPDATE roadmap_items SET synced = NOT pinned WHERE workspace_id = team AND legacy_id = item;
            UPDATE roadmap_stages SET updated_at = {STAMP} WHERE workspace_id = team AND legacy_id = source.stage_id;
            PERFORM sync_roadmap(team, t.meeting_id) FROM tasks t WHERE t.workspace_id = team AND t.id = source.task_id;
            INSERT INTO team_audit (workspace_id, actor, action, task_id) VALUES (team, current_setting('blacklodge.user_id'),
                CASE WHEN pinned THEN 'pinned Roadmap point' ELSE 'synced Roadmap point' END, source.task_id);
        END $$;

        -- For data made before the sync: only the current meeting starts to follow, texts changed by hand stay.
        CREATE FUNCTION start_roadmap_sync(team uuid) RETURNS void {HEAD}
        BEGIN
            UPDATE roadmap_items i SET synced = (i.title = left(task_point_prefix(t) || t.title, 300))
                FROM tasks t WHERE i.workspace_id = team AND t.workspace_id = team AND t.id = i.task_id;
            UPDATE roadmap_stages s SET auto_title = meeting_stage_title(m.scheduled_at), synced = (m.status = 'active')
                FROM meetings m WHERE s.workspace_id = team AND m.workspace_id = team AND m.legacy_id = s.meeting_id;
            PERFORM sync_roadmap(team, m.legacy_id) FROM meetings m WHERE m.workspace_id = team AND m.status = 'active';
        END $$;
        REVOKE ALL ON FUNCTION meeting_stage_title(bigint), task_point_prefix(tasks), open_meeting_stage(uuid,bigint),
            sync_roadmap(uuid,bigint), task_changes_roadmap(), meeting_changes_roadmap(),
            edit_followed_task(roadmap_items,text,boolean), remove_roadmap_point(uuid,bigint),
            pin_roadmap_stage(uuid,bigint,boolean), pin_roadmap_item(uuid,bigint,boolean), start_roadmap_sync(uuid) FROM PUBLIC;
    """)
    for signature, before, after in PATCHES:
        patch_function(signature, before, after)
    op.execute("SELECT start_roadmap_sync(id) FROM workspaces")


def downgrade():
    for signature, before, after in reversed(PATCHES):
        patch_function(signature, after, before)
    earlier = {name: op.get_context().script.get_revision(name).module for name in ("0020", "0021")}
    earlier["0020"].create_roadmap_copy(
        stage_title=f"'Итоги ' || extract(day FROM held) || ' ' || (ARRAY[{MONTHS}])[extract(month FROM held)::integer]",
        item_title="left(coalesce(person || ': ', '') || source.title, 300)",
        allowed="source.done OR meeting.status <> 'active'",
        item_done="source.done",
    )
    for signature, before, after in earlier["0021"].ALLOCATIONS:
        if signature.startswith("add_task_to_roadmap"):
            patch_function(signature, before, after)
    op.execute("""
        DROP FUNCTION task_changes_roadmap(), meeting_changes_roadmap() CASCADE;
        DROP FUNCTION start_roadmap_sync(uuid), pin_roadmap_item(uuid,bigint,boolean), pin_roadmap_stage(uuid,bigint,boolean),
            remove_roadmap_point(uuid,bigint), edit_followed_task(roadmap_items,text,boolean), sync_roadmap(uuid,bigint),
            open_meeting_stage(uuid,bigint), task_point_prefix(tasks), meeting_stage_title(bigint);
        DELETE FROM roadmap_items WHERE hidden;
        ALTER TABLE roadmap_items DROP COLUMN synced, DROP COLUMN hidden;
        ALTER TABLE roadmap_stages DROP COLUMN synced, DROP COLUMN auto_title;
        ALTER TABLE meetings DROP COLUMN on_roadmap;
    """)
