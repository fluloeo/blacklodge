"""People can be named on a stage and on a point that has no task. The lines of Roadmap follow them."""

from alembic import op

from nextstack.sql_functions import patch_function

revision = "0032"
down_revision = "0031"

HEAD = "LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$"
MERGE = "PERFORM move_helper(team, person, member);"
RENAME = """PERFORM rename_on_roadmap(team, (SELECT name FROM memberships WHERE workspace_id = team AND user_id = person),
                (SELECT coalesce(name, user_id) FROM memberships WHERE workspace_id = team AND user_id = member));
            """


def upgrade():
    op.execute(f"""
        ALTER TABLE roadmap_stages ADD COLUMN people text[] NOT NULL DEFAULT '{{}}';

        CREATE FUNCTION set_roadmap_people(team uuid, stage bigint, item bigint, members text[]) RETURNS void {HEAD}
        DECLARE names text[];
        DECLARE linked uuid;
        BEGIN
            PERFORM lock_team_writer(team);
            SELECT coalesce(array_agg(coalesce(m.name, m.user_id) ORDER BY w.place), '{{}}') INTO names
                FROM (SELECT id, min(place) AS place FROM unnest(members) WITH ORDINALITY u(id, place) GROUP BY id) w
                JOIN memberships m ON m.workspace_id = team AND m.user_id = w.id AND (m.active OR m.placeholder);
            IF cardinality(names) <> (SELECT count(DISTINCT id) FROM unnest(members) id) THEN
                RAISE SQLSTATE 'RS409' USING MESSAGE = 'Choose people of this team';
            END IF;
            IF item IS NULL THEN
                UPDATE roadmap_stages SET people = names WHERE workspace_id = team AND legacy_id = stage;
                IF NOT FOUND THEN RAISE SQLSTATE 'P0002' USING MESSAGE = 'Roadmap stage not found'; END IF;
            ELSE
                SELECT task_id INTO linked FROM roadmap_items WHERE workspace_id = team AND legacy_id = item AND NOT hidden;
                IF NOT FOUND THEN RAISE SQLSTATE 'P0002' USING MESSAGE = 'Roadmap point not found'; END IF;
                IF linked IS NOT NULL THEN
                    RAISE SQLSTATE 'RS409' USING MESSAGE = 'The people of this point are those of its task';
                END IF;
                UPDATE roadmap_items SET people = names WHERE workspace_id = team AND legacy_id = item;
            END IF;
            INSERT INTO team_audit (workspace_id, actor, action)
                VALUES (team, current_setting('blacklodge.user_id'), 'changed people on Roadmap');
        END $$;

        -- Roadmap keeps names, so that they outlive the task and the account. A new name replaces the old one.
        CREATE FUNCTION rename_on_roadmap(team uuid, before text, after text) RETURNS void {HEAD}
        BEGIN
            IF before IS NULL OR after IS NULL OR before = after THEN RETURN; END IF;
            UPDATE roadmap_stages SET people = ARRAY(SELECT n FROM unnest(array_replace(people, before, after))
                WITH ORDINALITY u(n, place) GROUP BY n ORDER BY min(place)) WHERE workspace_id = team AND before = ANY(people);
            UPDATE roadmap_items SET people = ARRAY(SELECT n FROM unnest(array_replace(people, before, after))
                WITH ORDINALITY u(n, place) GROUP BY n ORDER BY min(place)) WHERE workspace_id = team AND before = ANY(people);
        END $$;
        CREATE FUNCTION member_renamed() RETURNS trigger {HEAD}
        BEGIN
            PERFORM rename_on_roadmap(NEW.workspace_id, coalesce(OLD.name, OLD.user_id), coalesce(NEW.name, NEW.user_id));
            RETURN NULL;
        END $$;
        CREATE TRIGGER member_renamed AFTER UPDATE OF name ON memberships
            FOR EACH ROW WHEN (OLD.name IS DISTINCT FROM NEW.name) EXECUTE FUNCTION member_renamed();
        REVOKE ALL ON FUNCTION set_roadmap_people(uuid,bigint,bigint,text[]), rename_on_roadmap(uuid,text,text),
            member_renamed() FROM PUBLIC;
    """)
    patch_function("merge_person(uuid,text,text)", MERGE, RENAME + MERGE)


def downgrade():
    patch_function("merge_person(uuid,text,text)", RENAME + MERGE, MERGE)
    op.execute("""
        DROP TRIGGER member_renamed ON memberships;
        DROP FUNCTION member_renamed(), rename_on_roadmap(uuid,text,text), set_roadmap_people(uuid,bigint,bigint,text[]);
        ALTER TABLE roadmap_stages DROP COLUMN people;
    """)
