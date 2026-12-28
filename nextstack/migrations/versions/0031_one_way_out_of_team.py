"""One way to end access: remove. A removed member comes back with Restore or with a personal invite link."""

from alembic import op

from nextstack.sql_functions import patch_function

revision = "0031"
down_revision = "0030"

MANAGE = "manage_member(uuid,text,text,text)"
PATCHES = (
    (MANAGE, "operation IN ('suspend', 'restore', 'remove')", "operation IN ('restore', 'remove')"),
    (
        MANAGE,
        """                WHEN 'suspend' THEN
                    UPDATE memberships SET active = false WHERE workspace_id = team AND user_id = target AND NOT removed;
""",
        "",
    ),
    # An administrator comes back as a member: another administrator could not have given that role.
    (
        MANAGE,
        "SET active = false, removed = true WHERE workspace_id = team AND user_id = target;",
        "SET active = false, removed = true, role = 'member' WHERE workspace_id = team AND user_id = target;\n"
        "                    DELETE FROM invitations WHERE workspace_id = team AND person_id = target AND used_at IS NULL;",
    ),
    (
        "issue_invite(uuid,uuid,text,text)",
        "AND user_id = person AND placeholder",
        "AND user_id = person AND NOT active",
    ),
    (
        "accept_invite(text,text)",
        "IF NOT existing.active THEN RAISE insufficient_privilege USING MESSAGE = 'Team access was withdrawn'; END IF;",
        """IF NOT existing.active THEN
                    IF NOT EXISTS (SELECT 1 FROM invitations WHERE digest = fingerprint AND person_id = actor_id) THEN
                        RAISE insufficient_privilege USING MESSAGE = 'Team access was withdrawn. Ask for a personal invite link.';
                    END IF;
                    UPDATE memberships SET active = true, removed = false, last_visit = now()
                        WHERE workspace_id = team AND user_id = actor_id;
                    UPDATE invitations SET used_at = now() WHERE digest = fingerprint;
                    INSERT INTO team_audit (workspace_id, actor, action) VALUES (team, actor_id, 'joined team');
                END IF;""",
    ),
)


def upgrade():
    op.execute(
        "UPDATE memberships SET removed = true, role = 'member' WHERE NOT active AND NOT placeholder AND NOT removed"
    )
    for signature, before, after in PATCHES:
        patch_function(signature, before, after)


def downgrade():
    op.execute("""
        DELETE FROM invitations i USING memberships m
            WHERE m.workspace_id = i.workspace_id AND m.user_id = i.person_id AND NOT m.placeholder AND i.used_at IS NULL
    """)
    for signature, before, after in reversed(PATCHES):
        if after:
            patch_function(signature, after, before)
        else:
            head = "                WHEN 'restore' THEN\n"
            patch_function(signature, head, before + head)
