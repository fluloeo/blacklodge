"""A team needs a one-time key of the site administrator, who also closes teams and blocks accounts."""

from alembic import op

revision = "0034"
down_revision = "0033"

HEAD = "LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$"

FUNCTIONS = {
    "create_team(uuid,text,text,uuid,text)": f"""
        CREATE FUNCTION create_team(candidate uuid, label text, person text, request_key uuid, fingerprint text)
        RETURNS TABLE (id uuid, name text, role text, display_name text) {HEAD}
        DECLARE actor text := nullif(current_setting('blacklodge.user_id', true), '');
        DECLARE previous team_creation_requests%ROWTYPE;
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
                    AND (k.expires_at IS NULL OR k.expires_at > clock_timestamp());
            IF NOT FOUND THEN
                RAISE SQLSTATE 'RS400' USING MESSAGE = 'This key does not work. It may be mistyped, already used or expired.';
            END IF;
            INSERT INTO memberships (workspace_id, user_id, role, name, last_visit)
                VALUES (candidate, actor, 'owner', person, now());
            INSERT INTO team_audit (workspace_id, actor, action) VALUES (candidate, actor, 'created team');
            RETURN QUERY SELECT candidate, label, 'owner'::text, person;
        END $$""",
    "site_access(text,uuid)": f"""
        CREATE FUNCTION site_access(account text, team uuid) RETURNS text {HEAD}
        BEGIN
            IF EXISTS (SELECT 1 FROM blocked_accounts b WHERE b.user_id = account) THEN RETURN 'blocked'; END IF;
            -- Only its members learn that a team is closed.
            IF EXISTS (SELECT 1 FROM workspaces w JOIN memberships m ON m.workspace_id = w.id
                       WHERE w.id = team AND w.closed_at IS NOT NULL AND m.user_id = account AND m.active) THEN
                RETURN 'closed';
            END IF;
            RETURN 'open';
        END $$""",
    "require_site_admin()": f"""
        CREATE FUNCTION require_site_admin() RETURNS text {HEAD}
        DECLARE actor text := nullif(current_setting('blacklodge.user_id', true), '');
        BEGIN
            IF actor IS NULL OR current_setting('blacklodge.site_admin', true) IS DISTINCT FROM 'on' THEN
                RAISE insufficient_privilege USING MESSAGE = 'Only the site administrator can do this';
            END IF;
            RETURN actor;
        END $$""",
    "issue_team_key(uuid,text,text,integer)": f"""
        CREATE FUNCTION issue_team_key(key uuid, fingerprint text, label text, days integer)
        RETURNS timestamptz {HEAD}
        DECLARE until timestamptz := now() + make_interval(days => days);
        BEGIN
            PERFORM require_site_admin();
            INSERT INTO team_keys (id, digest, note, expires_at) VALUES (key, fingerprint, label, until);
            RETURN until;
        END $$""",
    "revoke_team_key(uuid)": f"""
        CREATE FUNCTION revoke_team_key(key uuid) RETURNS void {HEAD}
        BEGIN
            PERFORM require_site_admin();
            UPDATE team_keys SET revoked_at = coalesce(revoked_at, now()) WHERE id = key AND used_at IS NULL;
            IF NOT FOUND THEN
                IF EXISTS (SELECT 1 FROM team_keys WHERE id = key) THEN
                    RAISE SQLSTATE 'RS409' USING MESSAGE = 'This key is already used';
                END IF;
                RAISE SQLSTATE 'P0002' USING MESSAGE = 'Key not found';
            END IF;
        END $$""",
    "site_team_keys()": f"""
        CREATE FUNCTION site_team_keys() RETURNS TABLE (id uuid, note text, created_at timestamptz, expires_at timestamptz,
            state text, used_at timestamptz, used_by text, used_name text, team_name text, workspace_id uuid) {HEAD}
        BEGIN
            PERFORM require_site_admin();
            RETURN QUERY
                SELECT k.id, k.note, k.created_at, k.expires_at,
                       CASE WHEN k.used_at IS NOT NULL THEN 'used' WHEN k.revoked_at IS NOT NULL THEN 'revoked'
                            WHEN k.expires_at <= now() THEN 'expired' ELSE 'active' END,
                       k.used_at, k.used_by, k.used_name, k.team_name, k.workspace_id
                FROM team_keys k ORDER BY k.created_at DESC, k.id;
        END $$""",
    "site_teams()": f"""
        CREATE FUNCTION site_teams() RETURNS TABLE (id uuid, name text, created_at timestamptz, closed_at timestamptz,
            last_activity timestamptz, tasks bigint, papers bigint, bytes numeric, members jsonb) {HEAD}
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
                        FROM memberships m WHERE m.workspace_id = w.id AND NOT m.placeholder)
                FROM workspaces w ORDER BY lower(w.name), w.id;
        END $$""",
    "site_change_team(uuid,text,text)": f"""
        CREATE FUNCTION site_change_team(team uuid, operation text, target text) RETURNS void {HEAD}
        DECLARE actor text := require_site_admin();
        DECLARE place workspaces%ROWTYPE;
        BEGIN
            SELECT * INTO place FROM workspaces WHERE id = team FOR UPDATE;
            IF NOT FOUND THEN RAISE SQLSTATE 'P0002' USING MESSAGE = 'Team not found'; END IF;
            -- The log of the team shows names of its members. For anybody else it would show a bare ID.
            IF NOT EXISTS (SELECT 1 FROM memberships m WHERE m.workspace_id = team AND m.user_id = actor) THEN
                actor := 'Site administrator';
            END IF;
            CASE operation
                WHEN 'close' THEN
                    IF place.closed_at IS NOT NULL THEN RETURN; END IF;
                    UPDATE workspaces SET closed_at = now() WHERE id = team;
                    INSERT INTO team_audit (workspace_id, actor, action) VALUES (team, actor, 'closed team');
                WHEN 'open' THEN
                    IF place.closed_at IS NULL THEN RETURN; END IF;
                    UPDATE workspaces SET closed_at = NULL WHERE id = team;
                    INSERT INTO team_audit (workspace_id, actor, action) VALUES (team, actor, 'opened team');
                WHEN 'transfer' THEN
                    IF NOT EXISTS (SELECT 1 FROM memberships m WHERE m.workspace_id = team AND m.user_id = target
                                   AND m.active AND NOT m.placeholder) THEN
                        RAISE SQLSTATE 'RS400' USING MESSAGE = 'Choose an active member';
                    END IF;
                    UPDATE memberships SET role = CASE WHEN user_id = target THEN 'owner' ELSE 'admin' END
                        WHERE workspace_id = team AND (role = 'owner' OR user_id = target);
                    INSERT INTO team_audit (workspace_id, actor, subject, action) VALUES (team, actor, target, 'transfer');
                WHEN 'delete' THEN
                    IF place.closed_at IS NULL THEN
                        RAISE SQLSTATE 'RS409' USING MESSAGE = 'Close the team first';
                    END IF;
                    IF target IS DISTINCT FROM place.name THEN
                        RAISE SQLSTATE 'RS400' USING MESSAGE = 'The name does not match';
                    END IF;
                    DELETE FROM workspaces WHERE id = team;
                ELSE RAISE invalid_parameter_value;
            END CASE;
        END $$""",
    "site_block_account(text,boolean)": f"""
        CREATE FUNCTION site_block_account(account text, block boolean) RETURNS void {HEAD}
        DECLARE actor text := require_site_admin();
        BEGIN
            IF NOT block THEN
                DELETE FROM blocked_accounts WHERE user_id = account;
            ELSIF account = actor THEN
                RAISE SQLSTATE 'RS409' USING MESSAGE = 'You cannot block your own account';
            ELSE
                INSERT INTO blocked_accounts (user_id) VALUES (account) ON CONFLICT DO NOTHING;
            END IF;
        END $$""",
    "site_blocked_accounts()": f"""
        CREATE FUNCTION site_blocked_accounts() RETURNS TABLE (user_id text, blocked_at timestamptz) {HEAD}
        BEGIN
            PERFORM require_site_admin();
            RETURN QUERY SELECT b.user_id, b.blocked_at FROM blocked_accounts b;
        END $$""",
}

# Teams without a key, as before this version.
FORMER = {
    "create_team(uuid,text,text)": f"""
        CREATE FUNCTION create_team(team uuid, label text, person text) RETURNS void {HEAD}
        DECLARE actor_id text := nullif(current_setting('blacklodge.user_id', true), '');
        BEGIN
            IF actor_id IS NULL THEN RAISE insufficient_privilege; END IF;
            INSERT INTO workspaces VALUES (team, label);
            INSERT INTO memberships (workspace_id, user_id, role, name, last_visit)
                VALUES (team, actor_id, 'owner', person, now());
            INSERT INTO team_audit (workspace_id, actor, action) VALUES (team, actor_id, 'created team');
        END $$""",
    "create_team_once(uuid,text,text,uuid)": f"""
        CREATE FUNCTION create_team_once(candidate uuid, label text, person text, request_key uuid)
        RETURNS TABLE (id uuid, name text, role text, display_name text) {HEAD}
        DECLARE actor text := nullif(current_setting('blacklodge.user_id', true), '');
        DECLARE previous team_creation_requests%ROWTYPE;
        BEGIN
            IF actor IS NULL THEN RAISE insufficient_privilege; END IF;
            INSERT INTO team_creation_requests (actor_id, request_id, requested_name, workspace_id)
                VALUES (actor, request_key, label, candidate)
                ON CONFLICT (actor_id, request_id) DO NOTHING;
            IF FOUND THEN
                PERFORM create_team(candidate, label, person);
                RETURN QUERY SELECT candidate, label, 'owner'::text, person;
                RETURN;
            END IF;

            -- ON CONFLICT waits for a concurrent creator to commit or roll back.
            SELECT * INTO STRICT previous FROM team_creation_requests r
                WHERE r.actor_id = actor AND r.request_id = request_key;
            RETURN QUERY
                SELECT w.id, w.name, m.role, m.name
                FROM workspaces w JOIN memberships m ON m.workspace_id = w.id
                WHERE w.id = previous.workspace_id AND m.user_id = actor AND m.active;
            IF NOT FOUND THEN
                RAISE SQLSTATE 'P0002' USING MESSAGE = 'Team not found';
            END IF;
            IF previous.requested_name <> label THEN
                RAISE SQLSTATE 'RS409' USING MESSAGE = 'This idempotency key already has a different team name';
            END IF;
        END $$""",
}


def replace(old, new):
    for signature in old:
        op.execute(f"DROP FUNCTION {signature}")
    for signature, body in new.items():
        op.execute(body)
        op.execute(f"REVOKE ALL ON FUNCTION {signature} FROM PUBLIC")


def upgrade():
    op.execute("""
        ALTER TABLE workspaces ADD COLUMN created_at timestamptz, ADD COLUMN closed_at timestamptz;
        UPDATE workspaces w SET created_at = (
            SELECT min(a.happened_at) FROM team_audit a WHERE a.workspace_id = w.id AND a.action = 'created team');

        -- Only the hash is stored. The key itself is shown once.
        CREATE TABLE team_keys (
            id uuid PRIMARY KEY,
            digest text NOT NULL UNIQUE CHECK (digest ~ '^[a-f0-9]{64}$'),
            note text NOT NULL DEFAULT '',
            created_at timestamptz NOT NULL DEFAULT now(),
            expires_at timestamptz,
            revoked_at timestamptz,
            used_at timestamptz,
            used_by text,
            used_name text,
            team_name text,
            workspace_id uuid REFERENCES workspaces ON DELETE SET NULL
        );
        CREATE INDEX team_keys_workspace ON team_keys(workspace_id);
        ALTER TABLE team_keys ENABLE ROW LEVEL SECURITY;

        CREATE TABLE blocked_accounts (
            user_id text PRIMARY KEY,
            blocked_at timestamptz NOT NULL DEFAULT now()
        );
        ALTER TABLE blocked_accounts ENABLE ROW LEVEL SECURITY;
    """)
    replace(FORMER, FUNCTIONS)


def downgrade():
    replace(FUNCTIONS, FORMER)
    op.execute("""
        DROP TABLE blocked_accounts, team_keys;
        ALTER TABLE workspaces DROP COLUMN created_at, DROP COLUMN closed_at;
    """)
