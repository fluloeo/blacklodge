"""Separate MCP rights for meetings and for deleting. Permissions issued earlier keep their old set of tools."""

from alembic import op

revision = "0025"
down_revision = "0024"

HEAD = "SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$"


def create_functions(extended):
    """extended: with the rights to edit meetings and to delete, and the set of tools."""
    signature = "uuid,uuid,text,text,text,boolean,boolean,boolean"
    old_link = signature + ("" if extended else ",boolean,boolean")
    link = signature + (",boolean,boolean" if extended else "")
    op.execute(f"""
        DROP FUNCTION issue_mcp_link({old_link}), verify_mcp_grant(uuid,text,text), list_mcp_connections(uuid);

        CREATE FUNCTION issue_mcp_link(team uuid, grant_id uuid, client_label text, pending_digest text, link_digest text,
                                       task_write boolean, library_write boolean, notion_write boolean
                                       {", meeting_write boolean, deletion boolean" if extended else ""})
        RETURNS timestamptz LANGUAGE plpgsql {HEAD}
        DECLARE expiry timestamptz := now() + interval '10 minutes';
        BEGIN
            PERFORM issue_mcp_grant(team, grant_id, client_label, pending_digest, task_write);
            UPDATE mcp_grants SET expires_at = expiry, pairing_hash = link_digest,
                can_edit_library = library_write, can_edit_notion = notion_write
                {", can_edit_meetings = meeting_write, can_delete = deletion" if extended else ""} WHERE id = grant_id;
            RETURN expiry;
        END $$;

        CREATE FUNCTION verify_mcp_grant(team uuid, digest text, resource_hash text DEFAULT NULL)
        RETURNS TABLE (id uuid, user_id text, name text, can_update_tasks boolean, can_edit_library boolean, can_edit_notion boolean
                       {", can_edit_meetings boolean, can_delete boolean, tool_set smallint" if extended else ""})
        LANGUAGE sql {HEAD}
            SELECT g.id, g.user_id, coalesce(m.name, g.user_id), g.can_update_tasks, g.can_edit_library, g.can_edit_notion
                   {", g.can_edit_meetings, g.can_delete, g.tool_set" if extended else ""}
                FROM mcp_grants g JOIN memberships m USING (workspace_id, user_id)
                WHERE g.workspace_id = team AND g.token_hash = digest
                    AND g.revoked_at IS NULL AND g.expires_at > now() AND m.active
                    AND g.pairing_hash IS NOT DISTINCT FROM resource_hash
                    AND (g.pairing_hash IS NULL OR g.paired_at IS NOT NULL)
        $$;

        CREATE FUNCTION list_mcp_connections(team uuid)
        RETURNS TABLE (id uuid, user_id text, label text, can_update_tasks boolean, expires_at timestamptz,
                       can_edit_library boolean, can_edit_notion boolean, awaiting_connection boolean
                       {", can_edit_meetings boolean, can_delete boolean, tool_set smallint" if extended else ""})
        LANGUAGE sql {HEAD}
            SELECT l.id, l.user_id, l.label, l.can_update_tasks, l.expires_at, g.can_edit_library,
                g.can_edit_notion, g.pairing_hash IS NOT NULL AND g.paired_at IS NULL
                {", g.can_edit_meetings, g.can_delete, g.tool_set" if extended else ""}
            FROM list_mcp_grants(team) l JOIN mcp_grants g ON g.id = l.id
            JOIN memberships m ON m.workspace_id = g.workspace_id AND m.user_id = g.user_id
            ORDER BY l.expires_at DESC, l.id
        $$;

        REVOKE ALL ON FUNCTION issue_mcp_link({link}), verify_mcp_grant(uuid,text,text), list_mcp_connections(uuid) FROM PUBLIC;
    """)


def upgrade():
    op.execute("""
        ALTER TABLE mcp_grants ADD COLUMN can_edit_meetings boolean NOT NULL DEFAULT false,
            ADD COLUMN can_delete boolean NOT NULL DEFAULT false,
            ADD COLUMN tool_set smallint NOT NULL DEFAULT 1;
        ALTER TABLE mcp_grants ALTER COLUMN tool_set SET DEFAULT 2;
    """)
    create_functions(True)


def downgrade():
    create_functions(False)
    op.execute("ALTER TABLE mcp_grants DROP COLUMN can_edit_meetings, DROP COLUMN can_delete, DROP COLUMN tool_set")
