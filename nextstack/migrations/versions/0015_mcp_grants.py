"""Bind MCP grants to individual users and teams."""

from alembic import op

revision = "0015"
down_revision = "0014"


def replace_task_audit(use_grant):
    action = (
        "coalesce('updated task via MCP (' || nullif(current_setting('blacklodge.mcp_grant_id', true), '') "
        "|| ')', 'updated task')"
        if use_grant
        else "'updated task'"
    )
    op.execute(f"""
        CREATE OR REPLACE FUNCTION audit_task_status() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
        DECLARE actor_id text := nullif(current_setting('blacklodge.user_id', true), '');
        BEGIN
            IF actor_id IS NOT NULL THEN
                INSERT INTO team_audit (workspace_id, actor, action, task_id, task_done)
                VALUES (NEW.workspace_id, actor_id, {action}, NEW.id, NEW.done);
            END IF;
            RETURN NEW;
        END $$;
    """)


def upgrade():
    op.execute("""
        CREATE TABLE mcp_grants (
            id uuid PRIMARY KEY,
            workspace_id uuid NOT NULL,
            user_id text NOT NULL,
            label text NOT NULL CHECK (length(trim(label)) BETWEEN 1 AND 80),
            token_hash text NOT NULL UNIQUE CHECK (token_hash ~ '^[a-f0-9]{64}$'),
            can_update_tasks boolean NOT NULL,
            expires_at timestamptz NOT NULL,
            revoked_at timestamptz,
            FOREIGN KEY (workspace_id, user_id) REFERENCES memberships ON DELETE CASCADE
        );
        CREATE INDEX mcp_grants_membership ON mcp_grants(workspace_id, user_id);
        ALTER TABLE mcp_grants ENABLE ROW LEVEL SECURITY;

        CREATE FUNCTION issue_mcp_grant(team uuid, grant_id uuid, client_label text, digest text, task_write boolean)
        RETURNS timestamptz
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
        DECLARE actor text := current_setting('blacklodge.user_id', true);
        DECLARE expiry timestamptz := now() + interval '30 days';
        BEGIN
            PERFORM lock_team_writer(team);
            INSERT INTO mcp_grants VALUES (grant_id, team, actor, client_label, digest, task_write, expiry, NULL);
            INSERT INTO team_audit (workspace_id, actor, action)
                VALUES (team, actor, 'created MCP grant (' || grant_id || ')');
            RETURN expiry;
        END $$;

        CREATE FUNCTION list_mcp_grants(team uuid)
        RETURNS TABLE (id uuid, user_id text, label text, can_update_tasks boolean, expires_at timestamptz)
        LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
            SELECT g.id, g.user_id, g.label, g.can_update_tasks, g.expires_at
                FROM mcp_grants g JOIN memberships m ON m.workspace_id = g.workspace_id
                WHERE g.workspace_id = team AND m.user_id = current_setting('blacklodge.user_id', true) AND m.active
                    AND (g.user_id = m.user_id OR m.role IN ('owner', 'admin'))
                    AND g.revoked_at IS NULL AND g.expires_at > now()
                ORDER BY g.expires_at DESC, g.id
        $$;

        CREATE FUNCTION revoke_mcp_grant(team uuid, grant_id uuid) RETURNS void
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
        DECLARE actor text := current_setting('blacklodge.user_id', true);
        BEGIN
            PERFORM lock_team_writer(team);
            UPDATE mcp_grants g SET revoked_at = now() FROM memberships m
                WHERE g.workspace_id = team AND g.id = grant_id AND g.revoked_at IS NULL
                    AND m.workspace_id = team AND m.user_id = actor AND m.active
                    AND (g.user_id = actor OR m.role IN ('owner', 'admin'));
            IF NOT FOUND THEN RAISE SQLSTATE 'P0002' USING MESSAGE = 'MCP grant not found'; END IF;
            INSERT INTO team_audit (workspace_id, actor, action)
                VALUES (team, actor, 'revoked MCP grant (' || grant_id || ')');
        END $$;

        CREATE FUNCTION verify_mcp_grant(team uuid, digest text)
        RETURNS TABLE (id uuid, user_id text, name text, can_update_tasks boolean)
        LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
            SELECT g.id, g.user_id, coalesce(m.name, g.user_id), g.can_update_tasks
                FROM mcp_grants g JOIN memberships m USING (workspace_id, user_id)
                WHERE g.workspace_id = team AND g.token_hash = digest
                    AND g.revoked_at IS NULL AND g.expires_at > now() AND m.active
        $$;

        CREATE FUNCTION revoke_inactive_mcp_grants() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
        BEGIN
            UPDATE mcp_grants SET revoked_at = now()
                WHERE workspace_id = NEW.workspace_id AND user_id = NEW.user_id AND revoked_at IS NULL;
            RETURN NEW;
        END $$;

        CREATE TRIGGER revoke_inactive_mcp_grants AFTER UPDATE OF active ON memberships
            FOR EACH ROW WHEN (OLD.active AND NOT NEW.active) EXECUTE FUNCTION revoke_inactive_mcp_grants();

        REVOKE ALL ON FUNCTION issue_mcp_grant(uuid,uuid,text,text,boolean), list_mcp_grants(uuid),
            revoke_mcp_grant(uuid,uuid), verify_mcp_grant(uuid,text), revoke_inactive_mcp_grants() FROM PUBLIC;
    """)
    replace_task_audit(True)


def downgrade():
    replace_task_audit(False)
    op.execute("""
        DROP TRIGGER revoke_inactive_mcp_grants ON memberships;
        DROP FUNCTION issue_mcp_grant(uuid,uuid,text,text,boolean), list_mcp_grants(uuid), revoke_mcp_grant(uuid,uuid),
            verify_mcp_grant(uuid,text), revoke_inactive_mcp_grants();
        DROP TABLE mcp_grants;
    """)
