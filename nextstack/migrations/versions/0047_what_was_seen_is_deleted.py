"""Deleting takes only what the person has seen. Names without an account stay with a task. A repeated request is recognised."""

from alembic import op

from nextstack.sql_functions import POINT_BECOMES_TASK, TASK_STATES, patch_function

revision = "0047"
down_revision = "0046"

HEAD = "LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$"
CHANGED = "RAISE SQLSTATE 'RS409' USING MESSAGE = '{} changed meanwhile. Nothing was deleted, look at it again.'"
PATCHES = (
    (
        "take_off_meeting(uuid,uuid)",
        "AND NOT i.hidden\n                  AND (i.placed OR m.status <> 'active' OR NOT (i.synced AND s.synced));",
        "AND stays_on_roadmap(team, task);",
    ),
    # Roadmap keeps its words, the log keeps the other ones. What is done in one of the places is done.
    (
        "take_off_meeting(uuid,uuid)",
        "            UPDATE roadmap_items SET placed = true, synced = true",
        "            INSERT INTO team_audit (workspace_id, actor, action, subject)\n"
        "                SELECT team, current_setting('blacklodge.user_id'), 'kept the text of Roadmap', t.title FROM tasks t\n"
        "                    WHERE t.workspace_id = team AND t.id = task AND left(t.title, 300) <> point.title;\n"
        "            UPDATE roadmap_items SET placed = true, synced = true",
    ),
    ("take_off_meeting(uuid,uuid)", "done = point.done WHERE", "done = point.done OR done WHERE"),
    ("task_people(tasks)", "ORDER BY 1)", "ORDER BY 1) || source.former_people"),
)


def upgrade():
    op.execute(f"""
        ALTER TABLE tasks ADD COLUMN IF NOT EXISTS former_people text[] NOT NULL DEFAULT '{{}}';
        -- What the task was made from: the same request sent again gives the same task, whatever has happened to it since.
        ALTER TABLE tasks ADD COLUMN request_hash text;

        -- An article that a task needs is taken into work. A document of the team's own is not an article.
        CREATE FUNCTION attached_paper_is_in_work() RETURNS trigger {HEAD}
        BEGIN
            UPDATE library_papers SET metadata = metadata || '{{"status": "work"}}', metadata_revision = metadata_revision + 1
                WHERE workspace_id = NEW.workspace_id AND id = NEW.paper_id AND metadata->>'status' IS DISTINCT FROM 'work'
                  AND NOT (pdf IS NULL AND coalesce(metadata->>'kind', 'upload') = 'upload' AND coalesce(metadata->>'source_url', '') = ''
                       AND EXISTS (SELECT 1 FROM library_markdown d WHERE d.workspace_id = NEW.workspace_id AND d.paper_id = NEW.paper_id AND d.current));
            RETURN NULL;
        END $$;
        CREATE TRIGGER attached_paper_is_in_work AFTER INSERT ON task_papers FOR EACH ROW EXECUTE FUNCTION attached_paper_is_in_work();

        -- The same for what is attached already and has no mark yet.
        UPDATE library_papers p SET metadata = metadata || '{{"status": "work"}}', metadata_revision = metadata_revision + 1
            WHERE coalesce(metadata->>'status', '') = '' AND EXISTS (SELECT 1 FROM task_papers l WHERE l.workspace_id = p.workspace_id AND l.paper_id = p.id)
              AND NOT (pdf IS NULL AND coalesce(metadata->>'kind', 'upload') = 'upload' AND coalesce(metadata->>'source_url', '') = ''
                       AND EXISTS (SELECT 1 FROM library_markdown d WHERE d.workspace_id = p.workspace_id AND d.paper_id = p.id AND d.current));

        {TASK_STATES};

        -- These four look first and then delete. A task is locked before: what is being attached to it right now is waited for.
        CREATE FUNCTION delete_seen_task(team uuid, task uuid, seen text) RETURNS void {HEAD}
        DECLARE number integer;
        BEGIN
            PERFORM lock_team_writer(team);
            SELECT revision INTO number FROM tasks WHERE workspace_id = team AND id = task FOR UPDATE;
            IF NOT FOUND THEN RAISE SQLSTATE 'P0002' USING MESSAGE = 'Task not found'; END IF;
            IF task_state(team, task) IS DISTINCT FROM seen THEN {CHANGED.format("The task")}; END IF;
            IF stays_on_roadmap(team, task) THEN
                RAISE SQLSTATE 'RS409' USING MESSAGE = 'This task also stands on Roadmap. Take it off the meeting, or delete its point there.';
            END IF;
            PERFORM delete_task(team, task, number);
        END $$;

        CREATE FUNCTION delete_seen_point(team uuid, item bigint, seen text) RETURNS void {HEAD}
        DECLARE task uuid;
        BEGIN
            PERFORM lock_team_writer(team);
            SELECT t.id INTO task FROM roadmap_items i JOIN tasks t ON t.workspace_id = team AND t.id = i.task_id
                WHERE i.workspace_id = team AND i.legacy_id = item AND NOT i.hidden FOR UPDATE OF t;
            IF NOT FOUND THEN RAISE SQLSTATE 'P0002' USING MESSAGE = 'Roadmap point not found'; END IF;
            IF task_state(team, task) IS DISTINCT FROM seen THEN {CHANGED.format("The point")}; END IF;
            PERFORM delete_roadmap_item(team, item);
        END $$;

        CREATE FUNCTION delete_seen_stage(team uuid, stage bigint, expected bigint, seen text) RETURNS void {HEAD}
        BEGIN
            PERFORM lock_team_writer(team);
            PERFORM 1 FROM tasks t JOIN roadmap_items i ON i.workspace_id = team AND i.task_id = t.id
                WHERE t.workspace_id = team AND i.stage_id = stage ORDER BY t.id FOR UPDATE OF t;
            IF EXISTS (SELECT 1 FROM roadmap_stages WHERE workspace_id = team AND legacy_id = stage)
                AND stage_state(team, stage) IS DISTINCT FROM seen THEN {CHANGED.format("The stage")}; END IF;
            PERFORM change_roadmap_stage(team, stage, expected, 'delete', NULL, NULL, NULL, NULL);
        END $$;

        CREATE FUNCTION delete_seen_meetings(team uuid, seen jsonb, whole boolean) RETURNS bigint {HEAD}
        DECLARE present jsonb;
        DECLARE entry bigint;
        BEGIN
            PERFORM lock_team_writer(team);
            PERFORM require_team_owner(team);
            PERFORM 1 FROM tasks t JOIN meetings m ON m.workspace_id = team AND m.legacy_id = t.meeting_id
                WHERE t.workspace_id = team AND m.status <> 'active' ORDER BY t.id FOR UPDATE OF t;
            SELECT coalesce(jsonb_object_agg(m.legacy_id::text, meeting_state(team, m.legacy_id)), '{{}}') INTO present FROM meetings m
                WHERE m.workspace_id = team AND (whole AND m.status <> 'active' OR seen ? m.legacy_id::text);
            IF NOT whole AND present = '{{}}' THEN RAISE SQLSTATE 'P0002' USING MESSAGE = 'Meeting not found'; END IF;
            IF present <> seen THEN {CHANGED.format("The journal")}; END IF;
            FOR entry IN SELECT key::bigint FROM jsonb_object_keys(seen) key ORDER BY 1 LOOP PERFORM delete_past_meeting(team, entry); END LOOP;
            RETURN (SELECT count(*) FROM jsonb_object_keys(seen));
        END $$;
        REVOKE ALL ON FUNCTION delete_seen_task(uuid,uuid,text), delete_seen_point(uuid,bigint,text), delete_seen_stage(uuid,bigint,bigint,text),
            delete_seen_meetings(uuid,jsonb,boolean) FROM PUBLIC;
    """)
    op.execute(POINT_BECOMES_TASK)
    for signature, before, after in PATCHES:
        patch_function(signature, before, after)


def downgrade():
    # former_people belongs to 0046 too: a database that comes from 0045 already has it there.
    for signature, before, after in reversed(PATCHES):
        patch_function(signature, after, before)
    op.execute("""
        DROP TRIGGER attached_paper_is_in_work ON task_papers;
        DROP FUNCTION attached_paper_is_in_work();
        DROP FUNCTION delete_seen_meetings(uuid,jsonb,boolean), delete_seen_stage(uuid,bigint,bigint,text), delete_seen_point(uuid,bigint,text),
            delete_seen_task(uuid,uuid,text), stage_state(uuid,bigint), meeting_state(uuid,bigint), task_state(uuid,uuid), stays_on_roadmap(uuid,uuid);
        ALTER TABLE tasks DROP COLUMN request_hash;
    """)
