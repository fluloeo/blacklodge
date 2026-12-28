"""MCP is connected only with a token. It has every right that was chosen and works until it is revoked."""

from alembic import op

revision = "0030"
down_revision = "0029"

HEAD = "SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$"
LINK = "issue_mcp_link(uuid,uuid,text,text,text,boolean,boolean,boolean{})"
OAUTH = (
    "register_mcp_oauth(uuid,text,text[]), authorize_mcp_oauth(uuid,text,uuid,text,text,text), "
    "exchange_mcp_oauth(uuid,text,uuid,text,text,text,text)"
)


def upgrade():
    op.execute(f"""
        DROP FUNCTION {LINK.format(",boolean,boolean")}, {OAUTH},
            verify_mcp_grant(uuid,text,text), list_mcp_connections(uuid), list_mcp_grants(uuid),
            issue_mcp_grant(uuid,uuid,text,text,boolean);
        -- Tokens received through a link worked only at the address of that link.
        UPDATE mcp_grants SET revoked_at = now() WHERE pairing_hash IS NOT NULL AND revoked_at IS NULL;
        ALTER TABLE mcp_grants ALTER COLUMN expires_at DROP NOT NULL,
            DROP COLUMN pairing_hash, DROP COLUMN oauth_redirects, DROP COLUMN oauth_code_hash, DROP COLUMN oauth_challenge,
            DROP COLUMN oauth_redirect, DROP COLUMN oauth_code_expires_at, DROP COLUMN paired_at;

        CREATE FUNCTION issue_mcp_grant(team uuid, grant_id uuid, client_label text, digest text, task_write boolean,
                                        library_write boolean, notion_write boolean, meeting_write boolean, deletion boolean)
        RETURNS void LANGUAGE plpgsql {HEAD}
        DECLARE actor text := current_setting('blacklodge.user_id', true);
        BEGIN
            PERFORM lock_team_writer(team);
            INSERT INTO mcp_grants (id, workspace_id, user_id, label, token_hash, can_update_tasks, can_edit_library,
                                    can_edit_notion, can_edit_meetings, can_delete)
                VALUES (grant_id, team, actor, client_label, digest, task_write, library_write, notion_write, meeting_write, deletion);
            INSERT INTO team_audit (workspace_id, actor, action) VALUES (team, actor, 'created MCP grant (' || grant_id || ')');
        END $$;

        -- expires_at is empty for a permanent token. Tokens issued earlier keep their date.
        CREATE FUNCTION list_mcp_grants(team uuid)
        RETURNS TABLE (id uuid, user_id text, name text, label text, expires_at timestamptz, can_update_tasks boolean,
                       can_edit_library boolean, can_edit_notion boolean, can_edit_meetings boolean, can_delete boolean, tool_set smallint)
        LANGUAGE sql {HEAD}
            SELECT g.id, g.user_id, coalesce(o.name, g.user_id), g.label, g.expires_at, g.can_update_tasks,
                   g.can_edit_library, g.can_edit_notion, g.can_edit_meetings, g.can_delete, g.tool_set
                FROM mcp_grants g JOIN memberships m ON m.workspace_id = g.workspace_id
                JOIN memberships o ON o.workspace_id = g.workspace_id AND o.user_id = g.user_id
                WHERE g.workspace_id = team AND m.user_id = current_setting('blacklodge.user_id', true) AND m.active
                    AND (g.user_id = m.user_id OR m.role IN ('owner', 'admin'))
                    AND g.revoked_at IS NULL AND (g.expires_at IS NULL OR g.expires_at > now())
                ORDER BY g.label, g.id
        $$;

        CREATE FUNCTION verify_mcp_grant(team uuid, digest text)
        RETURNS TABLE (id uuid, user_id text, name text, can_update_tasks boolean, can_edit_library boolean,
                       can_edit_notion boolean, can_edit_meetings boolean, can_delete boolean, tool_set smallint)
        LANGUAGE sql {HEAD}
            SELECT g.id, g.user_id, coalesce(m.name, g.user_id), g.can_update_tasks, g.can_edit_library, g.can_edit_notion,
                   g.can_edit_meetings, g.can_delete, g.tool_set
                FROM mcp_grants g JOIN memberships m USING (workspace_id, user_id)
                WHERE g.workspace_id = team AND g.token_hash = digest AND g.revoked_at IS NULL
                    AND (g.expires_at IS NULL OR g.expires_at > now()) AND m.active
        $$;
        REVOKE ALL ON FUNCTION issue_mcp_grant(uuid,uuid,text,text,boolean,boolean,boolean,boolean,boolean),
            list_mcp_grants(uuid), verify_mcp_grant(uuid,text) FROM PUBLIC;
    """)


def downgrade():
    op.execute(f"""
        DROP FUNCTION issue_mcp_grant(uuid,uuid,text,text,boolean,boolean,boolean,boolean,boolean),
            list_mcp_grants(uuid), verify_mcp_grant(uuid,text);
        UPDATE mcp_grants SET expires_at = now() + interval '365 days' WHERE expires_at IS NULL;
        ALTER TABLE mcp_grants ALTER COLUMN expires_at SET NOT NULL,
            ADD COLUMN pairing_hash text UNIQUE, ADD COLUMN oauth_redirects text[], ADD COLUMN oauth_code_hash text,
            ADD COLUMN oauth_challenge text, ADD COLUMN oauth_redirect text, ADD COLUMN oauth_code_expires_at timestamptz,
            ADD COLUMN paired_at timestamptz;

        CREATE FUNCTION issue_mcp_grant(team uuid, grant_id uuid, client_label text, digest text, task_write boolean)
        RETURNS timestamptz LANGUAGE plpgsql {HEAD}
        DECLARE actor text := current_setting('blacklodge.user_id', true);
        DECLARE expiry timestamptz := now() + interval '365 days';
        BEGIN
            PERFORM lock_team_writer(team);
            INSERT INTO mcp_grants VALUES (grant_id, team, actor, client_label, digest, task_write, expiry, NULL);
            INSERT INTO team_audit (workspace_id, actor, action)
                VALUES (team, actor, 'created MCP grant (' || grant_id || ')');
            RETURN expiry;
        END $$;

        CREATE FUNCTION list_mcp_grants(team uuid)
        RETURNS TABLE (id uuid, user_id text, label text, can_update_tasks boolean, expires_at timestamptz)
        LANGUAGE sql {HEAD}
            SELECT g.id, g.user_id, g.label, g.can_update_tasks, g.expires_at
                FROM mcp_grants g JOIN memberships m ON m.workspace_id = g.workspace_id
                WHERE g.workspace_id = team AND m.user_id = current_setting('blacklodge.user_id', true) AND m.active
                    AND (g.user_id = m.user_id OR m.role IN ('owner', 'admin'))
                    AND g.revoked_at IS NULL AND g.expires_at > now()
                ORDER BY g.expires_at DESC, g.id
        $$;

        -- 0025 replaces these three.
        CREATE FUNCTION {LINK.format("")} RETURNS void LANGUAGE sql AS 'SELECT';
        CREATE FUNCTION verify_mcp_grant(uuid,text,text) RETURNS void LANGUAGE sql AS 'SELECT';
        CREATE FUNCTION list_mcp_connections(uuid) RETURNS void LANGUAGE sql AS 'SELECT';
    """)
    earlier = {name: op.get_context().script.get_revision(name).module for name in ("0016", "0025")}
    earlier["0025"].create_functions(True)
    op.execute(earlier["0016"].OAUTH.replace("interval '24 hours'", "interval '365 days'"))
    op.execute(
        f"REVOKE ALL ON FUNCTION {OAUTH}, issue_mcp_grant(uuid,uuid,text,text,boolean), list_mcp_grants(uuid) FROM PUBLIC"
    )
