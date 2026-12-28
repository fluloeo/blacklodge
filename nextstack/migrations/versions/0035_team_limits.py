"""Limits of a team: how many people and how much space for files. The key sets them, the site administrator changes them."""

from alembic import op

revision = "0035"
down_revision = "0034"

HEAD = "LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$"

FUNCTIONS = {
    "accept_invite(text,text)": """    CREATE OR REPLACE FUNCTION accept_invite(fingerprint text, person text) RETURNS uuid
    __HEAD__
    DECLARE team uuid;
    DECLARE addressee text;
    DECLARE existing memberships%ROWTYPE;
    DECLARE actor_id text := nullif(current_setting('blacklodge.user_id', true), '');
    BEGIN
        IF actor_id IS NULL THEN RAISE insufficient_privilege; END IF;
        SELECT workspace_id INTO team FROM invitations WHERE digest = fingerprint;
        PERFORM 1 FROM workspaces WHERE id = team FOR UPDATE;
        SELECT person_id INTO addressee FROM invitations WHERE digest = fingerprint
            AND used_at IS NULL AND expires_at > clock_timestamp();
        IF NOT FOUND THEN
            RAISE SQLSTATE 'P0002' USING MESSAGE = 'Invitation is unavailable';
        END IF;
        SELECT * INTO existing FROM memberships WHERE workspace_id = team AND user_id = actor_id;
        IF FOUND THEN
            IF NOT existing.active THEN
                IF addressee IS DISTINCT FROM actor_id THEN
                    RAISE insufficient_privilege USING MESSAGE = 'Team access was withdrawn. Ask for a personal invite link.';
                END IF;
                UPDATE memberships SET active = true, removed = false, last_visit = now()
                    WHERE workspace_id = team AND user_id = actor_id;
                UPDATE invitations SET used_at = now() WHERE digest = fingerprint;
                INSERT INTO team_audit (workspace_id, actor, action) VALUES (team, actor_id, 'joined team');
            END IF;
            RETURN team;
        END IF;
        IF EXISTS (SELECT 1 FROM memberships WHERE workspace_id = team AND user_id = addressee AND NOT placeholder) THEN
            RAISE insufficient_privilege USING MESSAGE = 'This link is for another person. Ask for your own.';
        END IF;
        -- A person who had tasks before the account keeps the same place in the team.
        PERFORM set_config('blacklodge.takes_place_of', coalesce(addressee, ''), true);
        INSERT INTO memberships (workspace_id, user_id, role, name, last_visit)
            VALUES (team, actor_id, 'member', person, now());
        UPDATE invitations SET used_at = now() WHERE digest = fingerprint;
        PERFORM merge_person(team, addressee, actor_id);
        INSERT INTO team_audit (workspace_id, actor, action) VALUES (team, actor_id, 'joined team');
        RETURN team;
    END $$""",
    "create_team(uuid,text,text,uuid,text)": """
        CREATE OR REPLACE FUNCTION create_team(candidate uuid, label text, person text, request_key uuid, fingerprint text)
        RETURNS TABLE (id uuid, name text, role text, display_name text) __HEAD__
        DECLARE actor text := nullif(current_setting('blacklodge.user_id', true), '');
        DECLARE previous team_creation_requests%ROWTYPE;
        DECLARE key team_keys%ROWTYPE;
        BEGIN
            IF actor IS NULL THEN RAISE insufficient_privilege; END IF;
            IF request_key IS NOT NULL THEN
                INSERT INTO team_creation_requests (actor_id, request_id, requested_name, workspace_id)
                    VALUES (actor, request_key, label, candidate)
                    ON CONFLICT (actor_id, request_id) DO NOTHING;
                IF NOT FOUND THEN
                    -- A repeated request. ON CONFLICT waited for the first one to commit or roll back.
                    SELECT * INTO STRICT previous FROM team_creation_requests r
                        WHERE r.actor_id = actor AND r.request_id = request_key;
                    RETURN QUERY
                        SELECT w.id, w.name, m.role, m.name
                        FROM workspaces w JOIN memberships m ON m.workspace_id = w.id
                        WHERE w.id = previous.workspace_id AND m.user_id = actor AND m.active;
                    IF NOT FOUND THEN RAISE SQLSTATE 'P0002' USING MESSAGE = 'Team not found'; END IF;
                    IF previous.requested_name <> label THEN
                        RAISE SQLSTATE 'RS409' USING MESSAGE = 'This idempotency key already has a different team name';
                    END IF;
                    RETURN;
                END IF;
            END IF;
            INSERT INTO workspaces (id, name, created_at) VALUES (candidate, label, now());
            -- The row lock lets only one of two simultaneous requests spend the key. Any later error returns it.
            UPDATE team_keys k SET used_at = now(), used_by = actor, used_name = person,
                                   workspace_id = candidate, team_name = label
                WHERE k.digest = fingerprint AND k.used_at IS NULL AND k.revoked_at IS NULL
                    AND (k.expires_at IS NULL OR k.expires_at > clock_timestamp())
                RETURNING * INTO key;
            IF NOT FOUND THEN
                RAISE SQLSTATE 'RS400' USING MESSAGE = 'This key does not work. It may be mistyped, already used or expired.';
            END IF;
            UPDATE workspaces w SET max_people = key.max_people, max_bytes = key.max_bytes WHERE w.id = candidate;
            INSERT INTO memberships (workspace_id, user_id, role, name, last_visit)
                VALUES (candidate, actor, 'owner', person, now());
            INSERT INTO team_audit (workspace_id, actor, action) VALUES (candidate, actor, 'created team');
            RETURN QUERY SELECT candidate, label, 'owner'::text, person;
        END $$""",
    "issue_team_key(uuid,text,text,integer,integer,bigint)": """
        CREATE FUNCTION issue_team_key(key uuid, fingerprint text, label text, days integer, people integer, bytes bigint)
        RETURNS timestamptz __HEAD__
        DECLARE until timestamptz := now() + make_interval(days => days);
        BEGIN
            PERFORM require_site_admin();
            INSERT INTO team_keys (id, digest, note, expires_at, max_people, max_bytes)
                VALUES (key, fingerprint, label, until, people, bytes);
            RETURN until;
        END $$""",
    "site_team_keys()": """
        CREATE FUNCTION site_team_keys() RETURNS TABLE (id uuid, note text, created_at timestamptz, expires_at timestamptz,
            state text, used_at timestamptz, used_by text, used_name text, team_name text, workspace_id uuid,
            max_people integer, max_bytes bigint) __HEAD__
        BEGIN
            PERFORM require_site_admin();
            RETURN QUERY
                SELECT k.id, k.note, k.created_at, k.expires_at,
                       CASE WHEN k.used_at IS NOT NULL THEN 'used' WHEN k.revoked_at IS NOT NULL THEN 'revoked'
                            WHEN k.expires_at <= now() THEN 'expired' ELSE 'active' END,
                       k.used_at, k.used_by, k.used_name, k.team_name, k.workspace_id, k.max_people, k.max_bytes
                FROM team_keys k ORDER BY k.created_at DESC, k.id;
        END $$""",
    "site_teams()": """
        CREATE FUNCTION site_teams() RETURNS TABLE (id uuid, name text, created_at timestamptz, closed_at timestamptz,
            last_activity timestamptz, tasks bigint, papers bigint, bytes numeric, members jsonb,
            people bigint, max_people integer, max_bytes bigint) __HEAD__
        BEGIN
            PERFORM require_site_admin();
            RETURN QUERY
                SELECT w.id, w.name, w.created_at, w.closed_at,
                       greatest((SELECT max(a.happened_at) FROM team_audit a WHERE a.workspace_id = w.id),
                                (SELECT max(m.last_visit) FROM memberships m WHERE m.workspace_id = w.id)),
                       (SELECT count(*) FROM tasks t WHERE t.workspace_id = w.id),
                       (SELECT count(*) FROM library_papers p WHERE p.workspace_id = w.id),
                       (SELECT coalesce(sum(f.size), 0) FROM library_files f WHERE f.workspace_id = w.id),
                       (SELECT coalesce(jsonb_agg(jsonb_build_object('id', m.user_id, 'name', coalesce(m.name, m.user_id),
                                    'role', m.role, 'active', m.active, 'last_visit', m.last_visit)
                                    ORDER BY m.role = 'owner' DESC, m.role = 'admin' DESC, m.name), '[]')
                        FROM memberships m WHERE m.workspace_id = w.id AND NOT m.placeholder),
                       team_people(w.id), w.max_people, w.max_bytes
                FROM workspaces w ORDER BY lower(w.name), w.id;
        END $$""",
    "team_people(uuid)": """
        CREATE FUNCTION team_people(team uuid) RETURNS bigint __HEAD__
        BEGIN
            -- People without an account count too: they have a column and a colour of their own.
            RETURN (SELECT count(*) FROM memberships m WHERE m.workspace_id = team AND (m.active OR m.placeholder));
        END $$""",
    "team_limits(uuid)": """
        CREATE FUNCTION team_limits(team uuid)
        RETURNS TABLE (people bigint, max_people integer, bytes numeric, max_bytes bigint) __HEAD__
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM memberships m WHERE m.workspace_id = team AND m.active
                           AND m.user_id = current_setting('blacklodge.user_id', true)) THEN
                RAISE SQLSTATE 'P0002' USING MESSAGE = 'Team not found';
            END IF;
            RETURN QUERY SELECT team_people(team), w.max_people,
                (SELECT coalesce(sum(f.size), 0) FROM library_files f WHERE f.workspace_id = team), w.max_bytes
                FROM workspaces w WHERE w.id = team;
        END $$""",
    "site_limit_team(uuid,integer,bigint)": """
        CREATE FUNCTION site_limit_team(team uuid, people integer, bytes bigint) RETURNS void __HEAD__
        BEGIN
            PERFORM require_site_admin();
            -- A limit below the present size removes nobody and nothing. It only stops new additions.
            UPDATE workspaces SET max_people = people, max_bytes = bytes WHERE id = team;
            IF NOT FOUND THEN RAISE SQLSTATE 'P0002' USING MESSAGE = 'Team not found'; END IF;
        END $$""",
    "check_team_people()": """
        CREATE FUNCTION check_team_people() RETURNS trigger __HEAD__
        DECLARE most integer;
        BEGIN
            IF NOT (NEW.active OR NEW.placeholder) OR TG_OP = 'UPDATE' AND (OLD.active OR OLD.placeholder) THEN
                RETURN NEW;
            END IF;
            -- The lock makes two people who take the last place at once come one after the other.
            SELECT w.max_people INTO most FROM workspaces w WHERE w.id = NEW.workspace_id FOR NO KEY UPDATE;
            IF (SELECT count(*) FROM memberships m WHERE m.workspace_id = NEW.workspace_id AND m.user_id <> NEW.user_id
                    AND (m.active OR m.placeholder AND m.user_id <> coalesce(current_setting('blacklodge.takes_place_of', true), ''))
                ) >= most THEN
                RAISE SQLSTATE 'RS409' USING MESSAGE = format('This team is full: up to %s people', most);
            END IF;
            RETURN NEW;
        END $$""",
    "check_team_files()": """
        CREATE FUNCTION check_team_files() RETURNS trigger __HEAD__
        DECLARE most bigint;
        BEGIN
            SELECT w.max_bytes INTO most FROM workspaces w WHERE w.id = NEW.workspace_id FOR NO KEY UPDATE;
            IF (SELECT sum(f.size) FROM library_files f WHERE f.workspace_id = NEW.workspace_id) > most THEN
                RAISE SQLSTATE 'RS413' USING MESSAGE =
                    format('No room for this file: the team can keep up to %s MB', most / 1000000);
            END IF;
            RETURN NULL;
        END $$""",
}
# Replaced here. The former bodies come back from the migrations that made them.
CHANGED = ("create_team(uuid,text,text,uuid,text)", "site_team_keys()", "site_teams()")
FORMER_ISSUE = "issue_team_key(uuid,text,text,integer)"


def create(signature, body):
    op.get_bind().exec_driver_sql(body.replace("__HEAD__", HEAD).replace("%", "%%"))
    op.execute(f"REVOKE ALL ON FUNCTION {signature} FROM PUBLIC")


def former(revision):
    return op.get_context().script.get_revision(revision).module


def upgrade():
    op.execute("""
        ALTER TABLE workspaces ADD COLUMN max_people integer NOT NULL DEFAULT 8 CHECK (max_people BETWEEN 1 AND 100),
            ADD COLUMN max_bytes bigint NOT NULL DEFAULT 1000000000 CHECK (max_bytes BETWEEN 1 AND 100000000000);
        ALTER TABLE team_keys ADD COLUMN max_people integer NOT NULL DEFAULT 8 CHECK (max_people BETWEEN 1 AND 100),
            ADD COLUMN max_bytes bigint NOT NULL DEFAULT 1000000000 CHECK (max_bytes BETWEEN 1 AND 100000000000);
    """)
    for signature in (FORMER_ISSUE, "site_team_keys()", "site_teams()"):
        op.execute(f"DROP FUNCTION {signature}")
    for signature, body in FUNCTIONS.items():
        create(signature, body)
    op.execute("""
        CREATE TRIGGER team_has_places BEFORE INSERT OR UPDATE OF active, placeholder ON memberships
            FOR EACH ROW EXECUTE FUNCTION check_team_people();
        CREATE TRIGGER team_has_space AFTER INSERT ON library_files
            FOR EACH ROW EXECUTE FUNCTION check_team_files();
    """)


def downgrade():
    op.execute("DROP TRIGGER team_has_places ON memberships; DROP TRIGGER team_has_space ON library_files;")
    links = former("0033")
    op.get_bind().exec_driver_sql(links.FUNCTION.replace("__CHECK__", links.CHECK).replace("%", "%%"))
    for signature in FUNCTIONS:
        if signature != "accept_invite(text,text)":
            op.execute(f"DROP FUNCTION {signature}")
    for signature in (*CHANGED, FORMER_ISSUE):
        create(signature, former("0034").FUNCTIONS[signature])
    op.execute("""
        ALTER TABLE workspaces DROP COLUMN max_people, DROP COLUMN max_bytes;
        ALTER TABLE team_keys DROP COLUMN max_people, DROP COLUMN max_bytes;
    """)
