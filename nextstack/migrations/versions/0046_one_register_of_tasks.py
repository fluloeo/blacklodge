"""One register of tasks. Every point of Roadmap is a task, and a task can be at a meeting, on Roadmap, or at both."""

from alembic import op

from nextstack.sql_functions import POINT_BECOMES_TASK, patch_function

revision = "0046"
down_revision = "0045"

STAMP = "floor(extract(epoch FROM clock_timestamp()) * 1000)"
HEAD = "LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$"
PATCHES = (
    # A point that was put into its stage by hand stays there, and the stage of the meeting does not wait for it.
    (
        "sync_roadmap(uuid,bigint)",
        "AND i.task_id = t.id AND i.synced AND (i.stage_id,",
        "AND i.task_id = t.id AND i.synced AND NOT i.placed AND (i.stage_id,",
    ),
    (
        "sync_roadmap(uuid,bigint)",
        "(source.status = 'active' OR t.done)\n                ) THEN RETURN; END IF;",
        "(source.status = 'active' OR t.done)\n                        AND NOT EXISTS (SELECT 1 FROM roadmap_items i WHERE i.workspace_id = team AND i.task_id = t.id AND i.placed)"
        "\n                ) THEN RETURN; END IF;",
    ),
    ("sync_roadmap(uuid,bigint)", "AND (i.done OR NOT i.synced))", "AND (i.done OR i.placed OR NOT i.synced))"),
    (
        "pin_roadmap_item(uuid,bigint,boolean)",
        "IF source.task_id IS NULL THEN RAISE SQLSTATE 'RS409' USING MESSAGE = 'This point does not belong to a task'",
        "IF source.placed THEN RAISE SQLSTATE 'RS409' USING MESSAGE = 'This point does not follow a meeting'",
    ),
    # The register writes its own record about the new task.
    (
        "add_roadmap_item(uuid,bigint,text)",
        """            INSERT INTO team_audit (workspace_id, actor, action)
                VALUES (team, current_setting('blacklodge.user_id'), 'added Roadmap point');
""",
        "            -- the register of tasks has written about it\n",
    ),
    # A task that was only here goes with the stage. The others stay at their meetings.
    (
        "change_roadmap_stage(uuid,bigint,bigint,text,text,text,text,text)",
        "                    DELETE FROM roadmap_stages WHERE workspace_id = team AND legacy_id = stage;",
        "                    DELETE FROM tasks t USING roadmap_items i WHERE i.workspace_id = team AND i.stage_id = stage\n"
        "                        AND t.workspace_id = team AND t.id = i.task_id AND t.meeting_id IS NULL;\n"
        "                    DELETE FROM roadmap_stages WHERE workspace_id = team AND legacy_id = stage;\n"
        "                    PERFORM sync_roadmap(team, m.legacy_id) FROM meetings m WHERE m.workspace_id = team AND m.status = 'active';",
    ),
)


def upgrade():
    op.execute(f"""
        -- The result of a task in Markdown. The row with the highest revision is the present text, the others are its history.
        CREATE TABLE task_results (
            workspace_id uuid NOT NULL,
            task_id uuid NOT NULL,
            revision integer NOT NULL CHECK (revision > 0),
            body text NOT NULL CHECK (octet_length(body) <= 1048576),
            edited_by text NOT NULL,
            begun_at timestamptz NOT NULL DEFAULT now(),
            saved_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (workspace_id, task_id, revision),
            FOREIGN KEY (workspace_id, task_id) REFERENCES tasks(workspace_id, id) ON DELETE CASCADE
        );
        ALTER TABLE task_results ENABLE ROW LEVEL SECURITY;
        CREATE POLICY team_members_only ON task_results USING (
            workspace_id::text = current_setting('blacklodge.workspace_id', true) AND
            EXISTS (SELECT 1 FROM memberships m WHERE m.workspace_id = task_results.workspace_id)
        );
        -- One record for a version, not for each of its saves.
        CREATE TRIGGER audit_task_result AFTER INSERT ON task_results FOR EACH ROW
            EXECUTE FUNCTION audit_task_material('wrote result of task', '');

        -- placed: somebody put the point into this stage. Otherwise it goes with the meeting of its task.
        ALTER TABLE roadmap_items ADD COLUMN placed boolean NOT NULL DEFAULT false;

        CREATE TABLE task_links (
            workspace_id uuid NOT NULL,
            task_id uuid NOT NULL,
            id uuid NOT NULL,
            url text NOT NULL CHECK (url ~ '^https?://[^[:space:]]+$' AND length(url) <= 2000),
            title text NOT NULL CHECK (length(title) BETWEEN 1 AND 300),
            PRIMARY KEY (workspace_id, task_id, id),
            UNIQUE (workspace_id, task_id, url),
            FOREIGN KEY (workspace_id, task_id) REFERENCES tasks(workspace_id, id) ON DELETE CASCADE
        );
        ALTER TABLE task_links ENABLE ROW LEVEL SECURITY;
        CREATE POLICY team_members_only ON task_links USING (
            workspace_id::text = current_setting('blacklodge.workspace_id', true) AND
            EXISTS (SELECT 1 FROM memberships m WHERE m.workspace_id = task_links.workspace_id)
        );
        CREATE TRIGGER audit_task_link AFTER INSERT OR DELETE ON task_links FOR EACH ROW
            EXECUTE FUNCTION audit_task_material('linked a page', 'unlinked a page');

        -- A point without a task gets one of its own: a new point, one that an import brings, one that stays behind when its task moves on.
        ALTER TABLE tasks ADD COLUMN former_people text[] NOT NULL DEFAULT '{{}}';     -- people of a point who have no account
        {POINT_BECOMES_TASK};
        CREATE TRIGGER point_becomes_task BEFORE INSERT OR UPDATE OF task_id ON roadmap_items
            FOR EACH ROW WHEN (NEW.task_id IS NULL) EXECUTE FUNCTION point_becomes_task();

        CREATE OR REPLACE FUNCTION task_changes_roadmap() RETURNS trigger {HEAD}
        BEGIN
            IF TG_OP = 'DELETE' THEN
                DELETE FROM roadmap_items WHERE workspace_id = OLD.workspace_id AND task_id = OLD.id;
                RETURN OLD;
            END IF;
            IF current_setting('blacklodge.roadmap_sync', true) = 'off' THEN RETURN NEW; END IF;
            IF TG_OP = 'UPDATE' AND NEW.meeting_id IS DISTINCT FROM OLD.meeting_id AND NEW.meeting_id IS NOT NULL THEN
                -- A pinned point stays with the old meeting as a task of its own. This task gets a new point.
                UPDATE roadmap_items i SET people = task_people(OLD), task_id = NULL FROM roadmap_stages s
                    WHERE i.workspace_id = NEW.workspace_id AND i.task_id = NEW.id AND NOT i.hidden AND NOT i.placed
                      AND s.workspace_id = i.workspace_id AND s.legacy_id = i.stage_id AND NOT (i.synced AND s.synced);
            END IF;
            WITH shown AS (
                UPDATE roadmap_items i SET title = left(NEW.title, 300), done = NEW.done FROM roadmap_stages s
                    WHERE i.workspace_id = NEW.workspace_id AND i.task_id = NEW.id AND i.synced
                      AND s.workspace_id = i.workspace_id AND s.legacy_id = i.stage_id AND (i.placed OR s.synced OR s.meeting_id IS NULL)
                      AND (i.title, i.done) IS DISTINCT FROM (left(NEW.title, 300), NEW.done) RETURNING i.stage_id
            )
            UPDATE roadmap_stages s SET updated_at = {STAMP} FROM shown WHERE s.workspace_id = NEW.workspace_id AND s.legacy_id = shown.stage_id;
            PERFORM sync_roadmap(NEW.workspace_id, NEW.meeting_id);
            RETURN NEW;
        END $$;

        CREATE OR REPLACE FUNCTION edit_followed_task(point roadmap_items, label text, checked boolean) RETURNS boolean {HEAD}
        DECLARE source tasks%ROWTYPE;
        BEGIN
            IF NOT point.synced OR NOT EXISTS (
                SELECT 1 FROM roadmap_stages WHERE workspace_id = point.workspace_id AND legacy_id = point.stage_id
                    AND (point.placed OR synced OR meeting_id IS NULL)
            ) THEN RETURN false; END IF;
            SELECT * INTO source FROM tasks WHERE workspace_id = point.workspace_id AND id = point.task_id FOR UPDATE;
            IF NOT FOUND THEN RETURN false; END IF;
            IF label = point.title THEN label := NULL; END IF;
            IF btrim(label) = '' THEN RAISE SQLSTATE 'RS400' USING MESSAGE = 'Write the text of the task'; END IF;
            UPDATE tasks SET title = coalesce(btrim(label), title), done = coalesce(checked, done), revision = revision + 1
                WHERE workspace_id = source.workspace_id AND id = source.id;
            RETURN true;
        END $$;

        -- The task leaves its meeting and lives on Roadmap, as its point shows it. False when it would be nowhere then.
        CREATE FUNCTION take_off_meeting(team uuid, task uuid) RETURNS boolean {HEAD}
        DECLARE point roadmap_items%ROWTYPE;
        DECLARE before bigint := (SELECT meeting_id FROM tasks WHERE workspace_id = team AND id = task);
        BEGIN
            SELECT i.* INTO point FROM tasks t JOIN meetings m ON m.workspace_id = team AND m.legacy_id = t.meeting_id
                JOIN roadmap_items i ON i.workspace_id = team AND i.task_id = t.id
                JOIN roadmap_stages s ON s.workspace_id = team AND s.legacy_id = i.stage_id
                WHERE t.workspace_id = team AND t.id = task AND NOT i.hidden
                  AND (i.placed OR m.status <> 'active' OR NOT (i.synced AND s.synced));
            IF NOT FOUND THEN RETURN false; END IF;
            UPDATE roadmap_items SET placed = true, synced = true WHERE workspace_id = team AND legacy_id = point.legacy_id;
            UPDATE tasks SET meeting_id = NULL, revision = revision + 1, title = CASE WHEN left(title, 300) = point.title THEN title ELSE point.title END,
                done = point.done WHERE workspace_id = team AND id = task;
            PERFORM sync_roadmap(team, before);
            RETURN true;
        END $$;

        CREATE FUNCTION set_task_meeting(team uuid, task uuid, target bigint) RETURNS void {HEAD}
        DECLARE source tasks%ROWTYPE;
        BEGIN
            PERFORM lock_team_writer(team);
            SELECT * INTO source FROM tasks WHERE workspace_id = team AND id = task FOR UPDATE;
            IF NOT FOUND THEN RAISE SQLSTATE 'P0002' USING MESSAGE = 'Task not found'; END IF;
            IF source.meeting_id IS NOT DISTINCT FROM target THEN RETURN; END IF;
            IF target IS NULL THEN
                IF NOT take_off_meeting(team, task) THEN
                    RAISE SQLSTATE 'RS409' USING MESSAGE = 'Put the task into a stage of Roadmap first, otherwise it would be nowhere';
                END IF;
            ELSE
                IF NOT EXISTS (SELECT 1 FROM meetings WHERE workspace_id = team AND legacy_id = target) THEN
                    RAISE SQLSTATE 'P0002' USING MESSAGE = 'Meeting not found';
                END IF;
                UPDATE tasks SET meeting_id = target, revision = source.revision + 1 WHERE workspace_id = team AND id = task;
                IF source.meeting_id IS NOT NULL THEN
                    INSERT INTO task_moves (workspace_id, task_id, revision, from_meeting_id, to_meeting_id)
                        VALUES (team, task, source.revision + 1, source.meeting_id, target);
                    PERFORM sync_roadmap(team, source.meeting_id);
                END IF;
            END IF;
            INSERT INTO team_audit (workspace_id, actor, action, task_id) VALUES (team, current_setting('blacklodge.user_id'),
                CASE WHEN target IS NULL THEN 'took task off the meeting' ELSE 'put task on a meeting' END, task);
        END $$;

        CREATE FUNCTION place_task(team uuid, task uuid, stage bigint) RETURNS bigint {HEAD}
        DECLARE source tasks%ROWTYPE;
        DECLARE home roadmap_stages%ROWTYPE;
        DECLARE point roadmap_items%ROWTYPE;
        BEGIN
            PERFORM lock_team_writer(team);
            SELECT * INTO source FROM tasks WHERE workspace_id = team AND id = task FOR UPDATE;
            IF NOT FOUND THEN RAISE SQLSTATE 'P0002' USING MESSAGE = 'Task not found'; END IF;
            SELECT * INTO home FROM roadmap_stages WHERE workspace_id = team AND legacy_id = stage;
            IF NOT FOUND THEN RAISE SQLSTATE 'P0002' USING MESSAGE = 'Roadmap stage not found'; END IF;
            SELECT * INTO point FROM roadmap_items WHERE workspace_id = team AND task_id = task;
            IF point.stage_id = stage AND NOT point.hidden THEN RETURN point.legacy_id; END IF;
            IF (SELECT count(*) FROM roadmap_items WHERE workspace_id = team AND stage_id = stage) >= 100 THEN
                RAISE SQLSTATE 'RS409' USING MESSAGE = 'Too many points in this stage';
            END IF;
            IF point.legacy_id IS NOT NULL THEN
                UPDATE roadmap_items SET stage_id = stage, hidden = false, synced = true, title = left(source.title, 300), done = source.done,
                    placed = home.meeting_id IS NULL OR home.meeting_id IS DISTINCT FROM source.meeting_id
                    WHERE workspace_id = team AND legacy_id = point.legacy_id;
            ELSE
                point.legacy_id := next_team_id(team, 'roadmap_items');
                INSERT INTO roadmap_items (workspace_id, legacy_id, stage_id, title, done, created_at, task_id, synced, placed)
                    VALUES (team, point.legacy_id, stage, left(source.title, 300), source.done, {STAMP}, task, true,
                            home.meeting_id IS NULL OR home.meeting_id IS DISTINCT FROM source.meeting_id);
            END IF;
            UPDATE roadmap_stages SET updated_at = {STAMP} WHERE workspace_id = team AND legacy_id = stage;
            PERFORM sync_roadmap(team, source.meeting_id);
            INSERT INTO team_audit (workspace_id, actor, action, task_id)
                VALUES (team, current_setting('blacklodge.user_id'), 'added task to Roadmap', task);
            RETURN point.legacy_id;
        END $$;

        CREATE OR REPLACE FUNCTION remove_roadmap_point(team uuid, item bigint) RETURNS bigint {HEAD}
        DECLARE point roadmap_items%ROWTYPE;
        BEGIN
            SELECT * INTO point FROM roadmap_items WHERE workspace_id = team AND legacy_id = item AND NOT hidden;
            IF NOT FOUND THEN RETURN NULL; END IF;
            -- A task of a meeting stays there. One that was only here is deleted.
            DELETE FROM tasks WHERE workspace_id = team AND id = point.task_id AND meeting_id IS NULL;
            IF NOT FOUND THEN
                UPDATE roadmap_items SET hidden = true, synced = true WHERE workspace_id = team AND legacy_id = item;
            END IF;
            RETURN point.stage_id;
        END $$;

        CREATE OR REPLACE FUNCTION delete_task(team uuid, task uuid, expected integer) RETURNS void {HEAD}
        DECLARE source tasks%ROWTYPE;
        DECLARE kept boolean;
        BEGIN
            PERFORM lock_team_writer(team);
            SELECT * INTO source FROM tasks WHERE workspace_id = team AND id = task FOR UPDATE;
            IF NOT FOUND THEN RAISE SQLSTATE 'P0002' USING MESSAGE = 'Task not found'; END IF;
            IF source.revision <> expected THEN
                RAISE SQLSTATE 'RS409' USING MESSAGE = 'Task changed. Reload it before deleting.';
            END IF;
            -- What stands on Roadmap by itself stays there with everything attached to it.
            kept := take_off_meeting(team, task);
            IF NOT kept THEN DELETE FROM tasks WHERE workspace_id = team AND id = task; END IF;
            INSERT INTO team_audit (workspace_id, actor, action, task_id) VALUES (team, current_setting('blacklodge.user_id'),
                CASE WHEN kept THEN 'took task off the meeting' ELSE 'deleted task' END, task);
        END $$;

        CREATE FUNCTION require_team_owner(team uuid) RETURNS void {HEAD}
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM memberships WHERE workspace_id = team AND active AND role = 'owner'
                           AND user_id = current_setting('blacklodge.user_id', true)) THEN
                RAISE insufficient_privilege USING MESSAGE = 'Only the owner of the team can delete from the journal';
            END IF;
        END $$;

        CREATE OR REPLACE FUNCTION delete_past_meeting(team uuid, meeting bigint) RETURNS void {HEAD}
        DECLARE state text;
        BEGIN
            PERFORM lock_team_writer(team);
            PERFORM require_team_owner(team);
            SELECT status INTO state FROM meetings WHERE workspace_id = team AND legacy_id = meeting;
            IF NOT FOUND THEN RAISE SQLSTATE 'P0002' USING MESSAGE = 'Meeting not found'; END IF;
            IF state = 'active' THEN
                RAISE SQLSTATE 'RS409' USING MESSAGE = 'The current meeting cannot be deleted';
            END IF;
            PERFORM take_off_meeting(team, t.id) FROM tasks t WHERE t.workspace_id = team AND t.meeting_id = meeting;
            DELETE FROM tasks WHERE workspace_id = team AND meeting_id = meeting;
            DELETE FROM meetings WHERE workspace_id = team AND legacy_id = meeting;
            INSERT INTO team_audit (workspace_id, actor, action)
                VALUES (team, current_setting('blacklodge.user_id'), 'deleted past meeting');
        END $$;

        CREATE FUNCTION clear_journal(team uuid) RETURNS bigint {HEAD}
        DECLARE entries bigint;
        BEGIN
            PERFORM lock_team_writer(team);
            PERFORM require_team_owner(team);
            SELECT count(delete_past_meeting(team, m.legacy_id)::text) INTO entries FROM meetings m
                WHERE m.workspace_id = team AND m.status <> 'active';
            RETURN entries;
        END $$;
        REVOKE ALL ON FUNCTION point_becomes_task(), take_off_meeting(uuid,uuid), set_task_meeting(uuid,uuid,bigint),
            place_task(uuid,uuid,bigint), require_team_owner(uuid), clear_journal(uuid) FROM PUBLIC;
    """)
    for signature, before, after in PATCHES:
        patch_function(signature, before, after)
    op.execute("""
        UPDATE roadmap_items i SET placed = true FROM tasks t, roadmap_stages s
            WHERE t.workspace_id = i.workspace_id AND t.id = i.task_id AND s.workspace_id = i.workspace_id AND s.legacy_id = i.stage_id
              AND s.meeting_id IS DISTINCT FROM t.meeting_id;
        UPDATE roadmap_items SET task_id = NULL WHERE task_id IS NULL
    """)


def downgrade():
    for signature, before, after in reversed(PATCHES):
        patch_function(signature, after, before)
    op.execute("""
        DROP TRIGGER point_becomes_task ON roadmap_items;
        UPDATE roadmap_items i SET people = task_people(t) || t.former_people, task_id = NULL, synced = false FROM tasks t
            WHERE t.workspace_id = i.workspace_id AND t.id = i.task_id AND t.meeting_id IS NULL;
        DELETE FROM tasks WHERE meeting_id IS NULL;
    """)
    for body in FORMER:
        op.get_bind().exec_driver_sql(body.replace("%", "%%"))
    op.execute("""
        DROP FUNCTION clear_journal(uuid), require_team_owner(uuid), place_task(uuid,uuid,bigint), set_task_meeting(uuid,uuid,bigint),
            take_off_meeting(uuid,uuid), point_becomes_task();
        DROP TABLE task_links, task_results;
        ALTER TABLE roadmap_items DROP COLUMN placed;
        ALTER TABLE tasks DROP COLUMN IF EXISTS former_people;
    """)


# The functions that this version replaced, for the way back.
FORMER = (
    r"""CREATE OR REPLACE FUNCTION public.task_changes_roadmap()
 RETURNS trigger
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'public', 'pg_temp'
AS $function$
        BEGIN
            IF current_setting('blacklodge.roadmap_sync', true) = 'off' THEN RETURN coalesce(NEW, OLD); END IF;
            IF TG_OP = 'DELETE' THEN
                -- Points of past meetings outlive the journal entry.
                DELETE FROM roadmap_items i USING roadmap_stages s, meetings m
                    WHERE i.workspace_id = OLD.workspace_id AND i.task_id = OLD.id AND (i.hidden OR i.synced AND s.synced AND m.status = 'active')
                      AND s.workspace_id = i.workspace_id AND s.legacy_id = i.stage_id
                      AND m.workspace_id = i.workspace_id AND m.legacy_id = OLD.meeting_id;
                UPDATE roadmap_items SET people = task_people(OLD) WHERE workspace_id = OLD.workspace_id AND task_id = OLD.id;
                RETURN OLD;
            END IF;
            IF TG_OP = 'UPDATE' AND NEW.meeting_id IS DISTINCT FROM OLD.meeting_id THEN
                -- A pinned point stays with the old meeting as text. The task gets a new point.
                UPDATE roadmap_items i SET people = task_people(OLD), task_id = NULL, synced = false FROM roadmap_stages s
                    WHERE i.workspace_id = NEW.workspace_id AND i.task_id = NEW.id AND NOT i.hidden
                      AND s.workspace_id = i.workspace_id AND s.legacy_id = i.stage_id AND NOT (i.synced AND s.synced);
            END IF;
            PERFORM sync_roadmap(NEW.workspace_id, NEW.meeting_id);
            RETURN NEW;
        END $function$""",
    r"""CREATE OR REPLACE FUNCTION public.edit_followed_task(point roadmap_items, label text, checked boolean)
 RETURNS boolean
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'public', 'pg_temp'
AS $function$
        DECLARE source tasks%ROWTYPE;
        BEGIN
            IF NOT point.synced OR NOT EXISTS (
                SELECT 1 FROM roadmap_stages WHERE workspace_id = point.workspace_id AND legacy_id = point.stage_id AND synced
            ) THEN RETURN false; END IF;
            SELECT * INTO source FROM tasks WHERE workspace_id = point.workspace_id AND id = point.task_id FOR UPDATE;
            IF NOT FOUND THEN RETURN false; END IF;
            IF label = point.title THEN label := NULL; END IF;
            IF btrim(label) = '' THEN RAISE SQLSTATE 'RS400' USING MESSAGE = 'Write the text of the task'; END IF;
            UPDATE tasks SET title = coalesce(btrim(label), title), done = coalesce(checked, done), revision = revision + 1
                WHERE workspace_id = source.workspace_id AND id = source.id;
            RETURN true;
        END $function$""",
    r"""CREATE OR REPLACE FUNCTION public.remove_roadmap_point(team uuid, item bigint)
 RETURNS bigint
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'public', 'pg_temp'
AS $function$
        DECLARE stage bigint;
        BEGIN
            UPDATE roadmap_items SET hidden = true, synced = true
                WHERE workspace_id = team AND legacy_id = item AND task_id IS NOT NULL AND NOT hidden RETURNING stage_id INTO stage;
            IF NOT FOUND THEN
                DELETE FROM roadmap_items WHERE workspace_id = team AND legacy_id = item AND task_id IS NULL
                    RETURNING stage_id INTO stage;
            END IF;
            RETURN stage;
        END $function$""",
    r"""CREATE OR REPLACE FUNCTION public.delete_task(team uuid, task uuid, expected integer)
 RETURNS void
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'public', 'pg_temp'
AS $function$
        DECLARE source tasks%ROWTYPE;
        BEGIN
            PERFORM lock_team_writer(team);
            SELECT * INTO source FROM tasks WHERE workspace_id = team AND id = task FOR UPDATE;
            IF NOT FOUND THEN RAISE SQLSTATE 'P0002' USING MESSAGE = 'Task not found'; END IF;
            IF source.revision <> expected THEN
                RAISE SQLSTATE 'RS409' USING MESSAGE = 'Task changed. Reload it before deleting.';
            END IF;
            DELETE FROM tasks WHERE workspace_id = team AND id = task;
            INSERT INTO team_audit (workspace_id, actor, action, task_id)
                VALUES (team, current_setting('blacklodge.user_id'), 'deleted task', task);
        END $function$""",
    r"""CREATE OR REPLACE FUNCTION public.delete_past_meeting(team uuid, meeting bigint)
 RETURNS void
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'public', 'pg_temp'
AS $function$
        DECLARE state text;
        BEGIN
            PERFORM lock_team_writer(team);
            SELECT status INTO state FROM meetings WHERE workspace_id = team AND legacy_id = meeting;
            IF NOT FOUND THEN RAISE SQLSTATE 'P0002' USING MESSAGE = 'Meeting not found'; END IF;
            IF state = 'active' THEN
                RAISE SQLSTATE 'RS409' USING MESSAGE = 'The current meeting cannot be deleted';
            END IF;
            DELETE FROM tasks WHERE workspace_id = team AND meeting_id = meeting;
            DELETE FROM meetings WHERE workspace_id = team AND legacy_id = meeting;
            INSERT INTO team_audit (workspace_id, actor, action)
                VALUES (team, current_setting('blacklodge.user_id'), 'deleted past meeting');
        END $function$""",
)
