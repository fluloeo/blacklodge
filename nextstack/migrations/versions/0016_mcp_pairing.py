"""Add one-use MCP OAuth pairing and explicit editing permissions."""

from alembic import op

revision = "0016"
down_revision = "0015"


OAUTH = """
        CREATE FUNCTION register_mcp_oauth(team uuid, link_digest text, redirects text[]) RETURNS uuid
        LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
            UPDATE mcp_grants g SET oauth_redirects = redirects
                FROM memberships m WHERE m.workspace_id = g.workspace_id AND m.user_id = g.user_id AND m.active
                AND g.workspace_id = team AND g.pairing_hash = link_digest AND g.revoked_at IS NULL
                AND g.paired_at IS NULL AND g.expires_at > now() AND g.oauth_code_hash IS NULL
                AND (g.oauth_redirects IS NULL OR g.oauth_redirects = redirects)
                RETURNING g.id
        $$;

        CREATE FUNCTION authorize_mcp_oauth(team uuid, link_digest text, client uuid, redirect text,
                                           challenge text, code_digest text) RETURNS uuid
        LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
            UPDATE mcp_grants g SET oauth_code_hash = code_digest, oauth_challenge = challenge,
                oauth_redirect = redirect, oauth_code_expires_at = least(g.expires_at, now() + interval '1 minute')
                FROM memberships m WHERE m.workspace_id = g.workspace_id AND m.user_id = g.user_id AND m.active
                    AND g.id = client AND g.workspace_id = team AND g.pairing_hash = link_digest
                    AND g.revoked_at IS NULL AND g.paired_at IS NULL AND g.expires_at > now()
                    AND redirect = ANY(g.oauth_redirects)
                    AND (g.oauth_code_hash IS NULL OR g.oauth_code_expires_at <= now())
                RETURNING g.id
        $$;

        CREATE FUNCTION exchange_mcp_oauth(team uuid, link_digest text, client uuid, redirect text,
                                          challenge text, code_digest text, access_digest text) RETURNS uuid
        LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
            UPDATE mcp_grants g SET token_hash = access_digest, expires_at = now() + interval '24 hours',
                paired_at = now(), oauth_code_hash = NULL, oauth_challenge = NULL,
                oauth_redirect = NULL, oauth_redirects = NULL, oauth_code_expires_at = NULL
                FROM memberships m WHERE m.workspace_id = g.workspace_id AND m.user_id = g.user_id AND m.active
                    AND g.id = client AND g.workspace_id = team AND g.pairing_hash = link_digest
                    AND g.revoked_at IS NULL AND g.paired_at IS NULL AND g.expires_at > now()
                    AND g.oauth_code_expires_at > now() AND g.oauth_challenge = challenge
                    AND g.oauth_code_hash = code_digest AND g.oauth_redirect = redirect
                RETURNING g.id
        $$;
"""


def upgrade():
    op.execute("""
        ALTER TABLE mcp_grants
            ADD COLUMN can_edit_library boolean NOT NULL DEFAULT false,
            ADD COLUMN can_edit_notion boolean NOT NULL DEFAULT false,
            ADD COLUMN pairing_hash text UNIQUE,
            ADD COLUMN oauth_redirects text[],
            ADD COLUMN oauth_code_hash text,
            ADD COLUMN oauth_challenge text,
            ADD COLUMN oauth_redirect text,
            ADD COLUMN oauth_code_expires_at timestamptz,
            ADD COLUMN paired_at timestamptz;

        CREATE FUNCTION issue_mcp_link(team uuid, grant_id uuid, client_label text, pending_digest text,
                                        link_digest text, task_write boolean, library_write boolean, notion_write boolean)
        RETURNS timestamptz
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
        DECLARE expiry timestamptz := now() + interval '10 minutes';
        BEGIN
            PERFORM issue_mcp_grant(team, grant_id, client_label, pending_digest, task_write);
            IF notion_write AND NOT EXISTS (SELECT 1 FROM memberships
                WHERE workspace_id = team AND user_id = current_setting('blacklodge.user_id', true)
                    AND active AND role IN ('admin', 'owner')) THEN
                RAISE insufficient_privilege USING MESSAGE = 'Team administrator required for Notion writes';
            END IF;
            UPDATE mcp_grants SET expires_at = expiry, pairing_hash = link_digest,
                can_edit_library = library_write, can_edit_notion = notion_write WHERE id = grant_id;
            RETURN expiry;
        END $$;
    """)
    op.execute(OAUTH)
    op.execute("""
        DROP FUNCTION verify_mcp_grant(uuid,text);
        CREATE FUNCTION verify_mcp_grant(team uuid, digest text, resource_hash text DEFAULT NULL)
        RETURNS TABLE (id uuid, user_id text, name text, can_update_tasks boolean, can_edit_library boolean, can_edit_notion boolean)
        LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
            SELECT g.id, g.user_id, coalesce(m.name, g.user_id), g.can_update_tasks, g.can_edit_library,
                   g.can_edit_notion AND m.role IN ('owner', 'admin')
                FROM mcp_grants g JOIN memberships m USING (workspace_id, user_id)
                WHERE g.workspace_id = team AND g.token_hash = digest
                    AND g.revoked_at IS NULL AND g.expires_at > now() AND m.active
                    AND g.pairing_hash IS NOT DISTINCT FROM resource_hash
                    AND (g.pairing_hash IS NULL OR g.paired_at IS NOT NULL)
        $$;

        REVOKE ALL ON FUNCTION issue_mcp_link(uuid,uuid,text,text,text,boolean,boolean,boolean),
            register_mcp_oauth(uuid,text,text[]), authorize_mcp_oauth(uuid,text,uuid,text,text,text),
            exchange_mcp_oauth(uuid,text,uuid,text,text,text,text), verify_mcp_grant(uuid,text,text) FROM PUBLIC;
    """)


def downgrade():
    op.execute("""
        DROP FUNCTION issue_mcp_link(uuid,uuid,text,text,text,boolean,boolean,boolean),
            register_mcp_oauth(uuid,text,text[]), authorize_mcp_oauth(uuid,text,uuid,text,text,text),
            exchange_mcp_oauth(uuid,text,uuid,text,text,text,text), verify_mcp_grant(uuid,text,text);
        UPDATE mcp_grants SET revoked_at = now() WHERE pairing_hash IS NOT NULL AND revoked_at IS NULL;
        ALTER TABLE mcp_grants DROP COLUMN can_edit_library, DROP COLUMN can_edit_notion,
            DROP COLUMN pairing_hash, DROP COLUMN oauth_redirects, DROP COLUMN oauth_code_hash,
            DROP COLUMN oauth_challenge, DROP COLUMN oauth_redirect, DROP COLUMN oauth_code_expires_at, DROP COLUMN paired_at;
        CREATE FUNCTION verify_mcp_grant(team uuid, digest text)
        RETURNS TABLE (id uuid, user_id text, name text, can_update_tasks boolean)
        LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
            SELECT g.id, g.user_id, coalesce(m.name, g.user_id), g.can_update_tasks
                FROM mcp_grants g JOIN memberships m USING (workspace_id, user_id)
                WHERE g.workspace_id = team AND g.token_hash = digest
                    AND g.revoked_at IS NULL AND g.expires_at > now() AND m.active
        $$;
        REVOKE ALL ON FUNCTION verify_mcp_grant(uuid,text) FROM PUBLIC;
    """)
