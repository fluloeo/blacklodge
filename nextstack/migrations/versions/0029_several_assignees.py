"""Several people on one task. Roadmap points show people as tags, not as "Name: " before the text."""

from alembic import op
from sqlalchemy import text

from nextstack.sql_functions import patch_function

revision = "0029"
down_revision = "0028"

HEAD = "LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$"
LABELS = (  # function, the name of the task in it, how many times
    ("sync_roadmap(uuid,bigint)", "t", 2),
    ("sync_roadmap(uuid,bigint)", "task", 1),
    ("add_task_to_roadmap(uuid,uuid)", "source", 1),
    ("start_roadmap_sync(uuid)", "t", 1),
)
PREFIX = (
    "prefix := task_point_prefix(source);\n"
    '            -- The point shows "Name: text". Only the text belongs to the task.\n'
    "            IF label = point.title THEN label := NULL;\n"
    "            ELSIF prefix <> '' AND starts_with(label || ' ', prefix) THEN label := substr(label, length(prefix) + 1);\n"
    "            END IF;"
)
DECLARED = "        DECLARE source tasks%ROWTYPE;\n        DECLARE prefix text;\n"
MERGE = "DELETE FROM memberships WHERE workspace_id = team AND user_id = person;"
PATCHES = (
    ("edit_followed_task(roadmap_items,text,boolean)", PREFIX, "IF label = point.title THEN label := NULL; END IF;"),
    ("edit_followed_task(roadmap_items,text,boolean)", DECLARED, "        DECLARE source tasks%ROWTYPE;\n"),
    ("merge_person(uuid,text,text)", MERGE, "PERFORM move_helper(team, person, member);\n            " + MERGE),
    (
        "change_person(uuid,text,text,text)",
        "UPDATE tasks SET assignee_label = target WHERE workspace_id = team AND assignee_user_id = person;",
        "UPDATE tasks SET assignee_label = target WHERE workspace_id = team AND assignee_user_id = person;\n"
        "                    UPDATE task_helpers SET label = target WHERE workspace_id = team AND user_id = person;",
    ),
    ("change_person(uuid,text,text,text)", MERGE, "PERFORM drop_helper(team, person);\n                    " + MERGE),
    # A point that loses its task keeps the names.
    (
        "task_changes_roadmap()",
        "                RETURN OLD;\n            END IF;\n            IF TG_OP = 'UPDATE'",
        "                UPDATE roadmap_items SET people = task_people(OLD) WHERE workspace_id = OLD.workspace_id AND task_id = OLD.id;\n"
        "                RETURN OLD;\n            END IF;\n            IF TG_OP = 'UPDATE'",
    ),
    (
        "task_changes_roadmap()",
        "SET task_id = NULL, synced = false FROM",
        "SET people = task_people(OLD), task_id = NULL, synced = false FROM",
    ),
)


def relabel(prefixed):
    """Points of synced and copied tasks: "Name: text" or only the text."""
    long, short = "left(task_point_prefix({0}) || {0}.title, 300)", "left({0}.title, 300)"
    before, after = (short, long) if prefixed else (long, short)
    for signature, name, times in LABELS:
        source = (
            op.get_bind()
            .execute(text("SELECT pg_get_functiondef(CAST(:name AS regprocedure))"), {"name": signature})
            .scalar()
        )
        if source.count(before.format(name)) != times:
            raise RuntimeError(f"Unexpected source of {signature}")
        op.get_bind().exec_driver_sql(source.replace(before.format(name), after.format(name)).replace("%", "%%"))
    op.execute(f"""UPDATE roadmap_items i SET title = {after.format("t")} FROM tasks t
                   WHERE t.workspace_id = i.workspace_id AND t.id = i.task_id AND i.title = {before.format("t")}""")


def upgrade():
    op.execute(f"""
        -- The first person of a task stays in tasks.assignee_user_id, the others are here.
        CREATE TABLE task_helpers (
            workspace_id uuid,
            task_id uuid,
            user_id text,
            label text NOT NULL,
            PRIMARY KEY (workspace_id, task_id, user_id),
            FOREIGN KEY (workspace_id, task_id) REFERENCES tasks ON DELETE CASCADE,
            FOREIGN KEY (workspace_id, user_id) REFERENCES memberships ON DELETE CASCADE
        );
        ALTER TABLE task_helpers ENABLE ROW LEVEL SECURITY;
        CREATE POLICY team_members_only ON task_helpers USING (
            workspace_id::text = current_setting('blacklodge.workspace_id', true) AND
            EXISTS (SELECT 1 FROM memberships m WHERE m.workspace_id = task_helpers.workspace_id)
        );
        CREATE TRIGGER audit_task_helper AFTER INSERT OR DELETE ON task_helpers FOR EACH ROW
            EXECUTE FUNCTION audit_task_material('added task assignee', 'removed task assignee');
        ALTER TABLE roadmap_items ADD COLUMN people text[] NOT NULL DEFAULT '{{}}';

        CREATE FUNCTION task_people(source tasks) RETURNS text[]
        LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
            SELECT array_remove(ARRAY[(SELECT coalesce(m.name, source.assignee_label) FROM (SELECT 1) one LEFT JOIN memberships m
                ON m.workspace_id = source.workspace_id AND m.user_id = source.assignee_user_id)], NULL) ||
                ARRAY(SELECT coalesce(m.name, h.label) FROM task_helpers h
                    JOIN memberships m ON m.workspace_id = h.workspace_id AND m.user_id = h.user_id
                    WHERE h.workspace_id = source.workspace_id AND h.task_id = source.id ORDER BY 1)
        $$;

        -- A person without an account turned out to be a member: call after the main assignee has moved.
        CREATE FUNCTION move_helper(team uuid, person text, member text) RETURNS void {HEAD}
        BEGIN
            INSERT INTO task_helpers (workspace_id, task_id, user_id, label)
                SELECT h.workspace_id, h.task_id, member, coalesce(m.name, m.user_id) FROM task_helpers h
                JOIN memberships m ON m.workspace_id = team AND m.user_id = member
                WHERE h.workspace_id = team AND h.user_id = person ON CONFLICT DO NOTHING;
            DELETE FROM task_helpers h USING tasks t WHERE h.workspace_id = team AND t.workspace_id = team AND t.id = h.task_id
                AND (h.user_id = person OR h.user_id = member AND t.assignee_user_id = member);
        END $$;

        -- When the main assignee goes away, the next one takes the place.
        CREATE FUNCTION drop_helper(team uuid, person text) RETURNS void {HEAD}
        DECLARE work record;
        BEGIN
            DELETE FROM task_helpers WHERE workspace_id = team AND user_id = person;
            FOR work IN SELECT DISTINCT ON (t.id) t.id, h.user_id, h.label FROM tasks t
                JOIN task_helpers h ON h.workspace_id = team AND h.task_id = t.id
                WHERE t.workspace_id = team AND t.assignee_user_id = person ORDER BY t.id, h.label
            LOOP
                DELETE FROM task_helpers WHERE workspace_id = team AND task_id = work.id AND user_id = work.user_id;
                UPDATE tasks SET assignee_user_id = work.user_id, assignee_label = work.label, revision = revision + 1
                    WHERE workspace_id = team AND id = work.id;
            END LOOP;
        END $$;
        REVOKE ALL ON FUNCTION task_people(tasks), move_helper(uuid,text,text), drop_helper(uuid,text) FROM PUBLIC;
    """)
    relabel(prefixed=False)
    for signature, before, after in PATCHES:
        patch_function(signature, before, after)
    op.execute("DROP FUNCTION task_point_prefix(tasks)")


def downgrade():
    op.execute(f"""
        CREATE FUNCTION task_point_prefix(source tasks) RETURNS text {HEAD}
        DECLARE person text;
        BEGIN
            SELECT coalesce(m.name, source.assignee_label) INTO person FROM (SELECT 1) one
                LEFT JOIN memberships m ON m.workspace_id = source.workspace_id AND m.user_id = source.assignee_user_id;
            RETURN coalesce(CASE person WHEN 'clara' THEN 'Клара' WHEN 'alice' THEN 'Алиса' WHEN 'boris' THEN 'Борис'
                ELSE person END || ': ', '');
        END $$;
        REVOKE ALL ON FUNCTION task_point_prefix(tasks) FROM PUBLIC;
    """)
    for signature, before, after in reversed(PATCHES):
        patch_function(signature, after, before)
    relabel(prefixed=True)
    op.execute("""
        DROP FUNCTION drop_helper(uuid,text), move_helper(uuid,text,text), task_people(tasks);
        ALTER TABLE roadmap_items DROP COLUMN people;
        DROP TABLE task_helpers;
    """)
