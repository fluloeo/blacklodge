"""Team management, one-time invitations and a team audit log."""

from alembic import op

revision = "0002"
down_revision = "0001"

FUNCTIONS = (
    "create_team(uuid,text,text)",
    "team_invites(uuid)",
    "issue_invite(uuid,uuid,text)",
    "revoke_invite(uuid,uuid)",
    "inspect_invite(text)",
    "accept_invite(text,text)",
    "team_members(uuid)",
    "manage_member(uuid,text,text,text)",
    "enter_team(uuid,text)",
    "team_events(uuid)",
    "record_task_change(uuid)",
)


def upgrade():
    op.execute("""
        ALTER TABLE memberships ADD COLUMN name text;
        ALTER TABLE memberships ADD COLUMN removed boolean NOT NULL DEFAULT false;
        ALTER TABLE memberships ADD COLUMN last_visit timestamptz;

        CREATE TABLE invitations (
            id uuid PRIMARY KEY,
            workspace_id uuid NOT NULL REFERENCES workspaces ON DELETE CASCADE,
            digest text NOT NULL UNIQUE,
            expires_at timestamptz NOT NULL DEFAULT now() + interval '48 hours',
            used_at timestamptz
        );
        CREATE INDEX invitations_workspace ON invitations(workspace_id);

        CREATE TABLE team_audit (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            workspace_id uuid NOT NULL REFERENCES workspaces ON DELETE CASCADE,
            actor text NOT NULL,
            subject text,
            action text NOT NULL,
            happened_at timestamptz NOT NULL DEFAULT now()
        );
        CREATE INDEX team_audit_latest ON team_audit(workspace_id, id DESC);
        CREATE INDEX team_audit_actor ON team_audit(workspace_id, actor, id DESC);
        ALTER TABLE invitations ENABLE ROW LEVEL SECURITY;
        ALTER TABLE team_audit ENABLE ROW LEVEL SECURITY;

        CREATE FUNCTION team_admin(team uuid, writer boolean DEFAULT false) RETURNS text
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
        DECLARE actor_role text;
        BEGIN
            IF writer THEN PERFORM 1 FROM workspaces WHERE id = team FOR UPDATE; END IF;
            SELECT role INTO actor_role FROM memberships
            WHERE workspace_id = team AND user_id = current_setting('blacklodge.user_id', true) AND active;
            IF actor_role IS NULL THEN RAISE SQLSTATE 'P0002' USING MESSAGE = 'Team not found'; END IF;
            IF actor_role = 'member' THEN RAISE insufficient_privilege USING MESSAGE = 'Administrator required'; END IF;
            RETURN actor_role;
        END $$;

        CREATE FUNCTION create_team(team uuid, label text, person text) RETURNS void
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
        DECLARE actor_id text := nullif(current_setting('blacklodge.user_id', true), '');
        BEGIN
            IF actor_id IS NULL THEN RAISE insufficient_privilege; END IF;
            INSERT INTO workspaces VALUES (team, label);
            INSERT INTO memberships (workspace_id, user_id, role, name, last_visit)
                VALUES (team, actor_id, 'owner', person, now());
            INSERT INTO team_audit (workspace_id, actor, action) VALUES (team, actor_id, 'created team');
        END $$;

        CREATE FUNCTION team_invites(team uuid) RETURNS TABLE (id uuid, expires_at timestamptz)
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
        BEGIN
            PERFORM team_admin(team);
            RETURN QUERY SELECT i.id, i.expires_at FROM invitations i
                WHERE i.workspace_id = team AND i.used_at IS NULL AND i.expires_at > now()
                ORDER BY i.expires_at DESC;
        END $$;

        CREATE FUNCTION issue_invite(team uuid, invitation uuid, fingerprint text) RETURNS timestamptz
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
        DECLARE expiry timestamptz;
        BEGIN
            PERFORM team_admin(team, true);
            INSERT INTO invitations(id, workspace_id, digest) VALUES (invitation, team, fingerprint)
                RETURNING expires_at INTO expiry;
            INSERT INTO team_audit (workspace_id, actor, action)
                VALUES (team, current_setting('blacklodge.user_id'), 'created invitation');
            RETURN expiry;
        END $$;

        CREATE FUNCTION revoke_invite(team uuid, invitation uuid) RETURNS void
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
        BEGIN
            PERFORM team_admin(team, true);
            DELETE FROM invitations WHERE workspace_id = team AND id = invitation AND used_at IS NULL;
            IF NOT FOUND THEN RAISE SQLSTATE 'P0002' USING MESSAGE = 'Invitation not found'; END IF;
            INSERT INTO team_audit (workspace_id, actor, action)
                VALUES (team, current_setting('blacklodge.user_id'), 'revoked invitation');
        END $$;

        CREATE FUNCTION inspect_invite(fingerprint text) RETURNS TABLE (name text, expires_at timestamptz)
        LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
            SELECT w.name, i.expires_at FROM invitations i JOIN workspaces w ON w.id = i.workspace_id
            WHERE i.digest = fingerprint AND i.used_at IS NULL AND i.expires_at > now()
              AND nullif(current_setting('blacklodge.user_id', true), '') IS NOT NULL
        $$;

        CREATE FUNCTION accept_invite(fingerprint text, person text) RETURNS uuid
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
        DECLARE team uuid;
        DECLARE existing memberships%ROWTYPE;
        DECLARE actor_id text := nullif(current_setting('blacklodge.user_id', true), '');
        BEGIN
            IF actor_id IS NULL THEN RAISE insufficient_privilege; END IF;
            SELECT workspace_id INTO team FROM invitations WHERE digest = fingerprint;
            PERFORM 1 FROM workspaces WHERE id = team FOR UPDATE;
            IF NOT EXISTS (SELECT 1 FROM invitations WHERE digest = fingerprint
                           AND used_at IS NULL AND expires_at > clock_timestamp()) THEN
                RAISE SQLSTATE 'P0002' USING MESSAGE = 'Invitation is unavailable';
            END IF;
            SELECT * INTO existing FROM memberships WHERE workspace_id = team AND user_id = actor_id;
            IF FOUND THEN
                IF NOT existing.active THEN RAISE insufficient_privilege USING MESSAGE = 'Team access was withdrawn'; END IF;
                RETURN team;
            END IF;
            INSERT INTO memberships (workspace_id, user_id, role, name, last_visit)
                VALUES (team, actor_id, 'member', person, now());
            UPDATE invitations SET used_at = now() WHERE digest = fingerprint;
            INSERT INTO team_audit (workspace_id, actor, action) VALUES (team, actor_id, 'joined team');
            RETURN team;
        END $$;

        CREATE FUNCTION team_members(team uuid)
        RETURNS TABLE (user_id text, name text, role text, active boolean, removed boolean,
                       last_visit timestamptz, last_action text, last_action_at timestamptz)
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
        BEGIN
            PERFORM team_admin(team);
            RETURN QUERY SELECT m.user_id, coalesce(m.name, m.user_id), m.role, m.active, m.removed,
                m.last_visit, e.action, e.happened_at
            FROM memberships m
            LEFT JOIN LATERAL (
                SELECT a.action, a.happened_at FROM team_audit a
                WHERE a.workspace_id = team AND a.actor = m.user_id ORDER BY a.id DESC LIMIT 1
            ) e ON true WHERE m.workspace_id = team ORDER BY m.name NULLS LAST, m.user_id;
        END $$;

        CREATE FUNCTION manage_member(team uuid, target text, operation text, label text) RETURNS void
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
        DECLARE actor_role text := team_admin(team, true);
        DECLARE actor_id text := current_setting('blacklodge.user_id');
        DECLARE member memberships%ROWTYPE;
        BEGIN
            SELECT * INTO member FROM memberships WHERE workspace_id = team AND user_id = target;
            IF NOT FOUND THEN RAISE SQLSTATE 'P0002' USING MESSAGE = 'Member not found'; END IF;
            IF member.role = 'owner' AND NOT (operation = 'rename' AND actor_role = 'owner') THEN
                RAISE insufficient_privilege USING MESSAGE = 'Owner cannot be managed by this action';
            END IF;
            IF operation IN ('promote', 'demote', 'transfer') AND actor_role <> 'owner'
               OR operation IN ('suspend', 'restore', 'remove') AND member.role = 'admin' AND actor_role <> 'owner' THEN
                RAISE insufficient_privilege USING MESSAGE = 'Owner required';
            END IF;
            CASE operation
                WHEN 'rename' THEN
                    UPDATE memberships SET name = label WHERE workspace_id = team AND user_id = target;
                WHEN 'suspend' THEN
                    UPDATE memberships SET active = false WHERE workspace_id = team AND user_id = target AND NOT removed;
                WHEN 'restore' THEN
                    UPDATE memberships SET active = true, removed = false WHERE workspace_id = team AND user_id = target;
                WHEN 'remove' THEN
                    UPDATE memberships SET active = false, removed = true WHERE workspace_id = team AND user_id = target;
                WHEN 'promote' THEN
                    UPDATE memberships SET role = 'admin' WHERE workspace_id = team AND user_id = target AND active;
                WHEN 'demote' THEN
                    UPDATE memberships SET role = 'member' WHERE workspace_id = team AND user_id = target;
                WHEN 'transfer' THEN
                    IF NOT member.active THEN RAISE insufficient_privilege USING MESSAGE = 'Choose an active member'; END IF;
                    UPDATE memberships SET role = CASE WHEN user_id = target THEN 'owner' ELSE 'admin' END
                        WHERE workspace_id = team AND user_id IN (actor_id, target);
                ELSE RAISE invalid_parameter_value;
            END CASE;
            INSERT INTO team_audit (workspace_id, actor, subject, action) VALUES (team, actor_id, target, operation);
        END $$;

        CREATE FUNCTION enter_team(team uuid, person text) RETURNS void
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
        BEGIN
            UPDATE memberships SET last_visit = now(), name = coalesce(name, person)
                WHERE workspace_id = team AND user_id = current_setting('blacklodge.user_id', true) AND active;
            IF FOUND THEN
                INSERT INTO team_audit (workspace_id, actor, action)
                    VALUES (team, current_setting('blacklodge.user_id'), 'opened workspace');
            ELSE RAISE SQLSTATE 'P0002' USING MESSAGE = 'Team not found';
            END IF;
        END $$;

        CREATE FUNCTION team_events(team uuid)
        RETURNS TABLE (id bigint, actor text, subject text, action text, happened_at timestamptz)
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
        BEGIN
            PERFORM team_admin(team);
            RETURN QUERY SELECT a.id, coalesce(u.name, a.actor), coalesce(t.name, a.subject), a.action, a.happened_at
                FROM team_audit a LEFT JOIN memberships u ON u.workspace_id = team AND u.user_id = a.actor
                LEFT JOIN memberships t ON t.workspace_id = team AND t.user_id = a.subject
                WHERE a.workspace_id = team ORDER BY a.id DESC LIMIT 100;
        END $$;

        CREATE FUNCTION record_task_change(team uuid) RETURNS void
        LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
            INSERT INTO team_audit (workspace_id, actor, action)
            SELECT team, user_id, 'updated task' FROM memberships
            WHERE workspace_id = team AND user_id = current_setting('blacklodge.user_id', true) AND active
        $$;

        REVOKE ALL ON FUNCTION team_admin(uuid,boolean) FROM PUBLIC;
    """)
    for signature in FUNCTIONS:
        op.execute(f"REVOKE ALL ON FUNCTION {signature} FROM PUBLIC")


def downgrade():
    for signature in reversed(FUNCTIONS):
        op.execute(f"DROP FUNCTION {signature}")
    op.execute("""
        DROP FUNCTION team_admin(uuid,boolean);
        DROP TABLE invitations, team_audit;
        ALTER TABLE memberships DROP COLUMN name, DROP COLUMN removed, DROP COLUMN last_visit;
    """)
