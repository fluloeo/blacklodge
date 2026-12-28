"""Let every active member edit the shared Notion pages, on the site and through MCP."""

from alembic import op

from nextstack.sql_functions import patch_function

revision = "0024"
down_revision = "0023"

LINK = "issue_mcp_link(uuid,uuid,text,text,text,boolean,boolean,boolean)"
CHECK = """            IF notion_write AND NOT EXISTS (SELECT 1 FROM memberships
                WHERE workspace_id = team AND user_id = current_setting('blacklodge.user_id', true)
                    AND active AND role IN ('admin', 'owner')) THEN
                RAISE insufficient_privilege USING MESSAGE = 'Team administrator required for Notion writes';
            END IF;
"""
MARK = "            UPDATE mcp_grants SET expires_at = expiry"
GRANT, GRANT_ROLE = "verify_mcp_grant(uuid,text,text)", "g.can_edit_notion AND m.role IN ('owner', 'admin')"
LIST, LIST_ROLE = "list_mcp_connections(uuid)", "g.can_edit_notion AND m.role IN ('admin', 'owner'), g.pairing_hash"


def upgrade():
    # A former administrator's connection has lost this right. The new rule must not give it back.
    op.execute("""
        UPDATE mcp_grants g SET can_edit_notion = false FROM memberships m
            WHERE m.workspace_id = g.workspace_id AND m.user_id = g.user_id AND g.can_edit_notion
                AND m.role NOT IN ('owner', 'admin')
    """)
    patch_function(LINK, CHECK, "")
    patch_function(GRANT, GRANT_ROLE, "g.can_edit_notion")
    patch_function(LIST, LIST_ROLE, "g.can_edit_notion, g.pairing_hash")


def downgrade():
    patch_function(LIST, "g.can_edit_notion, g.pairing_hash", LIST_ROLE)
    patch_function(GRANT, "g.can_edit_notion", GRANT_ROLE)
    patch_function(LINK, MARK, CHECK + MARK)
