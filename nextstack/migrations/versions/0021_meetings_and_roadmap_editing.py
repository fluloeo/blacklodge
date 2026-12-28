"""Deleting tasks and past meetings, undoing a reschedule, starting over and editing Roadmap points."""

from alembic import op

from nextstack.sql_functions import patch_function

revision = "0021"
down_revision = "0020"

STAMP = "floor(extract(epoch FROM clock_timestamp()) * 1000)"
HEAD = "LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$"

# An ID is never given out twice: after a deletion an old link must not open another record.
ALLOCATIONS = (
    (
        "schedule_meeting(uuid,bigint)",
        "SELECT coalesce(max(legacy_id), 0) + 1 INTO meeting FROM meetings WHERE workspace_id = team;",
        "meeting := next_team_id(team, 'meetings');",
    ),
    (
        "reschedule_meeting(uuid,bigint,bigint,bigint)",
        "SELECT coalesce(max(legacy_id), 0) + 1 INTO history_id\n                FROM meeting_reschedules WHERE workspace_id = team;",
        "history_id := next_team_id(team, 'meeting_reschedules');",
    ),
    (
        "add_task_to_roadmap(uuid,uuid)",
        "SELECT coalesce(max(legacy_id), 0) + 1,\n                       coalesce(max(pos) FILTER (WHERE status <> 'next'), 0) + 1\n                    INTO stage, position FROM",
        "stage := next_team_id(team, 'roadmap_stages');\n                SELECT coalesce(max(pos) FILTER (WHERE status <> 'next'), 0) + 1\n                    INTO position FROM",
    ),
    (
        "add_task_to_roadmap(uuid,uuid)",
        "SELECT coalesce(max(legacy_id), 0) + 1 INTO item FROM roadmap_items WHERE workspace_id = team;",
        "item := next_team_id(team, 'roadmap_items');",
    ),
    (
        "create_roadmap_stage(uuid,uuid,text,text,text,text)",
        "SELECT coalesce(max(legacy_id), 0) + 1, coalesce(max(pos) + 1, 0) INTO item, position\n                FROM",
        "item := next_team_id(team, 'roadmap_stages');\n            SELECT coalesce(max(pos) + 1, 0) INTO position\n                FROM",
    ),
    (
        "create_library_paper(uuid,uuid,text,bigint,jsonb)",
        "SELECT greatest(\n                coalesce((SELECT max(id) FROM library_papers WHERE workspace_id = team), 0),\n                coalesce((SELECT (counters->>'papers')::bigint FROM library_imports WHERE workspace_id = team), 0)\n            ) + 1 INTO article;",
        "article := next_team_id(team, 'library_papers');",
    ),
    (
        "create_library_visualization(uuid,bigint,uuid,text,text,bigint,text)",
        "SELECT greatest(\n                coalesce((SELECT max(id) FROM library_visualizations WHERE workspace_id = team), 0),\n                coalesce((SELECT (counters->>'paper_viz')::bigint FROM library_imports WHERE workspace_id = team), 0)\n            ) + 1 INTO viz;",
        "viz := next_team_id(team, 'library_visualizations');",
    ),
)


def upgrade():
    op.execute(f"""
        CREATE TABLE team_counters (
            workspace_id uuid REFERENCES workspaces ON DELETE CASCADE,
            kind text,
            last_id bigint NOT NULL,
            PRIMARY KEY (workspace_id, kind)
        );
        ALTER TABLE team_counters ENABLE ROW LEVEL SECURITY;

        -- Call with the team locked by lock_team_writer.
        CREATE FUNCTION next_team_id(team uuid, record_kind text) RETURNS bigint {HEAD}
        DECLARE key_column text := CASE WHEN record_kind LIKE 'library_%' THEN 'id' ELSE 'legacy_id' END;
        DECLARE imported text := CASE record_kind WHEN 'library_papers' THEN 'papers'
            WHEN 'library_visualizations' THEN 'paper_viz' WHEN 'library_groups' THEN 'paper_groups' END;
        DECLARE used bigint;
        BEGIN
            EXECUTE format('SELECT coalesce(max(%I), 0) FROM %I WHERE workspace_id = $1', key_column, record_kind)
                INTO used USING team;
            used := greatest(used, (SELECT (counters->>imported)::bigint FROM library_imports WHERE workspace_id = team));
            INSERT INTO team_counters AS c VALUES (team, record_kind, used + 1)
                ON CONFLICT (workspace_id, kind) DO UPDATE SET last_id = greatest(c.last_id, used) + 1
                RETURNING last_id INTO used;
            RETURN used;
        END $$;

        -- Numbers that exist now stay reserved even if their records are deleted before the next creation.
        CREATE FUNCTION remember_deleted_id() RETURNS trigger {HEAD}
        DECLARE removed bigint := coalesce(to_jsonb(OLD)->>'legacy_id', to_jsonb(OLD)->>'id')::bigint;
        BEGIN
            IF EXISTS (SELECT 1 FROM workspaces WHERE id = OLD.workspace_id) THEN
                INSERT INTO team_counters AS c VALUES (OLD.workspace_id, TG_TABLE_NAME, removed)
                    ON CONFLICT (workspace_id, kind) DO UPDATE SET last_id = greatest(c.last_id, removed);
            END IF;
            RETURN NULL;
        END $$;

        CREATE FUNCTION delete_task(team uuid, task uuid, expected integer) RETURNS void {HEAD}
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
        END $$;

        CREATE FUNCTION delete_past_meeting(team uuid, meeting bigint) RETURNS void {HEAD}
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
        END $$;

        CREATE FUNCTION undo_reschedule(team uuid, meeting bigint, expected bigint) RETURNS void {HEAD}
        DECLARE last_move meeting_reschedules%ROWTYPE;
        DECLARE scheduled bigint;
        BEGIN
            PERFORM lock_team_writer(team);
            SELECT scheduled_at INTO scheduled FROM meetings
                WHERE workspace_id = team AND legacy_id = meeting AND status = 'active';
            IF NOT FOUND THEN RAISE SQLSTATE 'P0002' USING MESSAGE = 'Active meeting not found'; END IF;
            IF scheduled <> expected THEN
                RAISE SQLSTATE 'RS409' USING MESSAGE = 'Meeting changed. Reload it before undoing.';
            END IF;
            SELECT * INTO last_move FROM meeting_reschedules
                WHERE workspace_id = team AND meeting_id = meeting ORDER BY legacy_id DESC LIMIT 1;
            IF NOT FOUND THEN RAISE SQLSTATE 'RS409' USING MESSAGE = 'Nothing to undo'; END IF;
            UPDATE meetings SET scheduled_at = last_move.from_at WHERE workspace_id = team AND legacy_id = meeting;
            DELETE FROM meeting_reschedules WHERE workspace_id = team AND legacy_id = last_move.legacy_id;
            INSERT INTO team_audit (workspace_id, actor, action)
                VALUES (team, current_setting('blacklodge.user_id'), 'undid reschedule');
        END $$;

        CREATE FUNCTION replace_meeting(team uuid, meeting bigint, scheduled bigint) RETURNS bigint {HEAD}
        DECLARE stamp bigint := {STAMP};
        BEGIN
            PERFORM lock_team_writer(team);
            PERFORM check_meeting_time(scheduled);
            UPDATE meetings SET status = 'replaced', closed_at = stamp
                WHERE workspace_id = team AND legacy_id = meeting AND status = 'active';
            IF NOT FOUND THEN RAISE SQLSTATE 'RS409' USING MESSAGE = 'This meeting is already over. Reload the page.'; END IF;
            UPDATE roadmap_stages SET status = 'done', updated_at = stamp
                WHERE workspace_id = team AND meeting_id = meeting AND status = 'now';
            RETURN schedule_meeting(team, scheduled);
        END $$;

        CREATE FUNCTION add_roadmap_item(team uuid, stage bigint, label text) RETURNS bigint {HEAD}
        DECLARE item bigint;
        DECLARE stamp bigint := {STAMP};
        BEGIN
            PERFORM lock_team_writer(team);
            UPDATE roadmap_stages SET updated_at = stamp WHERE workspace_id = team AND legacy_id = stage;
            IF NOT FOUND THEN RAISE SQLSTATE 'P0002' USING MESSAGE = 'Roadmap stage not found'; END IF;
            IF (SELECT count(*) FROM roadmap_items WHERE workspace_id = team AND stage_id = stage) >= 100 THEN
                RAISE SQLSTATE 'RS409' USING MESSAGE = 'Too many points in this stage';
            END IF;
            item := next_team_id(team, 'roadmap_items');
            INSERT INTO roadmap_items VALUES (team, item, stage, label, false, stamp, NULL);
            INSERT INTO team_audit (workspace_id, actor, action)
                VALUES (team, current_setting('blacklodge.user_id'), 'added Roadmap point');
            RETURN item;
        END $$;

        -- "previous" is the text the person saw. A point has no revision of its own.
        CREATE FUNCTION edit_roadmap_item(team uuid, item bigint, label text, previous text, checked boolean)
        RETURNS void {HEAD}
        DECLARE source roadmap_items%ROWTYPE;
        BEGIN
            PERFORM lock_team_writer(team);
            SELECT * INTO source FROM roadmap_items WHERE workspace_id = team AND legacy_id = item;
            IF NOT FOUND THEN RAISE SQLSTATE 'P0002' USING MESSAGE = 'Roadmap point not found'; END IF;
            IF label IS NOT NULL AND previous IS NOT NULL AND source.title NOT IN (previous, label) THEN
                RAISE SQLSTATE 'RS409' USING MESSAGE = 'This point was changed by someone else';
            END IF;
            IF source.title = coalesce(label, source.title) AND source.done = coalesce(checked, source.done) THEN RETURN; END IF;
            UPDATE roadmap_items SET title = coalesce(label, title), done = coalesce(checked, done)
                WHERE workspace_id = team AND legacy_id = item;
            UPDATE roadmap_stages SET updated_at = {STAMP} WHERE workspace_id = team AND legacy_id = source.stage_id;
            INSERT INTO team_audit (workspace_id, actor, action)
                VALUES (team, current_setting('blacklodge.user_id'), 'edited Roadmap point');
        END $$;

        CREATE FUNCTION delete_roadmap_item(team uuid, item bigint) RETURNS void {HEAD}
        DECLARE stage bigint;
        BEGIN
            PERFORM lock_team_writer(team);
            DELETE FROM roadmap_items WHERE workspace_id = team AND legacy_id = item RETURNING stage_id INTO stage;
            IF NOT FOUND THEN RAISE SQLSTATE 'P0002' USING MESSAGE = 'Roadmap point not found'; END IF;
            UPDATE roadmap_stages SET updated_at = {STAMP} WHERE workspace_id = team AND legacy_id = stage;
            INSERT INTO team_audit (workspace_id, actor, action)
                VALUES (team, current_setting('blacklodge.user_id'), 'deleted Roadmap point');
        END $$;

        REVOKE ALL ON FUNCTION next_team_id(uuid,text), remember_deleted_id(), delete_task(uuid,uuid,integer),
            delete_past_meeting(uuid,bigint), undo_reschedule(uuid,bigint,bigint), replace_meeting(uuid,bigint,bigint),
            add_roadmap_item(uuid,bigint,text), edit_roadmap_item(uuid,bigint,text,text,boolean),
            delete_roadmap_item(uuid,bigint) FROM PUBLIC;
    """)
    for table in (
        "meetings",
        "meeting_reschedules",
        "roadmap_stages",
        "roadmap_items",
        "library_papers",
        "library_visualizations",
        "library_groups",
    ):
        op.execute(f"""CREATE TRIGGER remember_deleted_id AFTER DELETE ON {table}
                       FOR EACH ROW EXECUTE FUNCTION remember_deleted_id()""")
    for signature, before, after in ALLOCATIONS:
        patch_function(signature, before, after)


def downgrade():
    for signature, before, after in reversed(ALLOCATIONS):
        patch_function(signature, after, before)
    op.execute("""
        DROP FUNCTION delete_roadmap_item(uuid,bigint), edit_roadmap_item(uuid,bigint,text,text,boolean),
            add_roadmap_item(uuid,bigint,text), replace_meeting(uuid,bigint,bigint), undo_reschedule(uuid,bigint,bigint),
            delete_past_meeting(uuid,bigint), delete_task(uuid,uuid,integer);
        DROP FUNCTION remember_deleted_id() CASCADE;
        DROP FUNCTION next_team_id(uuid,text);
        DROP TABLE team_counters;
    """)
