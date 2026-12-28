"""MCP access lasts a year in both connection modes. It ends earlier when it is revoked or the member is suspended."""

from nextstack.sql_functions import patch_function

revision = "0026"
down_revision = "0025"

LIFETIMES = (
    ("exchange_mcp_oauth(uuid,text,uuid,text,text,text,text)", "24 hours"),
    ("issue_mcp_grant(uuid,uuid,text,text,boolean)", "30 days"),
)


def upgrade():
    for function, lifetime in LIFETIMES:
        patch_function(function, f"interval '{lifetime}'", "interval '365 days'")


def downgrade():
    for function, lifetime in LIFETIMES:
        patch_function(function, "interval '365 days'", f"interval '{lifetime}'")
