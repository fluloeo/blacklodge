"""Curator: a person with the rights of a member who has no tasks, so there is no column on the main page
and no name in the lists of people for tasks and Roadmap."""

from alembic import op

revision = "0042"
down_revision = "0041"

HEAD = "SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$"

# A right is given by a named role. Before, everybody who was not a member passed as an administrator.
ADMIN = """
    CREATE OR REPLACE FUNCTION team_admin(team uuid, writer boolean DEFAULT false) RETURNS text LANGUAGE plpgsql __HEAD__
    DECLARE actor_role text;
    BEGIN
        IF writer THEN PERFORM 1 FROM workspaces WHERE id = team FOR UPDATE; END IF;
        SELECT role INTO actor_role FROM memberships
        WHERE workspace_id = team AND user_id = current_setting('blacklodge.user_id', true) AND active;
        IF actor_role IS NULL THEN RAISE SQLSTATE 'P0002' USING MESSAGE = 'Team not found'; END IF;
        IF __NOT_ADMIN__ THEN RAISE insufficient_privilege USING MESSAGE = 'Administrator required'; END IF;
        RETURN actor_role;
    END $$"""

MANAGE = """
    CREATE OR REPLACE FUNCTION manage_member(team uuid, target text, operation text, label text) RETURNS void LANGUAGE plpgsql __HEAD__
    DECLARE actor_role text := team_admin(team, true);
    DECLARE actor_id text := current_setting('blacklodge.user_id');
    DECLARE member memberships%ROWTYPE;
    BEGIN
        SELECT * INTO member FROM memberships WHERE workspace_id = team AND user_id = target;
        IF NOT FOUND OR member.placeholder THEN RAISE SQLSTATE 'P0002' USING MESSAGE = 'Member not found'; END IF;
        IF member.role = 'owner' AND NOT (operation = 'rename' AND actor_role = 'owner') THEN
            RAISE insufficient_privilege USING MESSAGE = 'Owner cannot be managed by this action';
        END IF;
        IF operation IN ('promote', 'demote', 'transfer') AND actor_role <> 'owner'
           OR operation IN (__ANY_ADMIN__) AND member.role = 'admin' AND actor_role <> 'owner' THEN
            RAISE insufficient_privilege USING MESSAGE = 'Owner required';
        END IF;
        CASE operation
            WHEN 'rename' THEN
                UPDATE memberships SET name = label WHERE workspace_id = team AND user_id = target;
            WHEN 'restore' THEN
                UPDATE memberships SET active = true, removed = false WHERE workspace_id = team AND user_id = target;
            WHEN 'remove' THEN
                UPDATE memberships SET active = false, removed = true, role = 'member' WHERE workspace_id = team AND user_id = target;
                DELETE FROM invitations WHERE workspace_id = team AND person_id = target AND used_at IS NULL;
            WHEN 'promote' THEN
                UPDATE memberships SET role = 'admin' WHERE workspace_id = team AND user_id = target AND active;
            WHEN 'demote' THEN
                UPDATE memberships SET role = 'member' WHERE workspace_id = team AND user_id = target;__CURATOR__
            WHEN 'transfer' THEN
                IF NOT member.active THEN RAISE insufficient_privilege USING MESSAGE = 'Choose an active member'; END IF;
                UPDATE memberships SET role = CASE WHEN user_id = target THEN 'owner' ELSE 'admin' END
                    WHERE workspace_id = team AND user_id IN (actor_id, target);
            ELSE RAISE invalid_parameter_value;
        END CASE;
        INSERT INTO team_audit (workspace_id, actor, subject, action) VALUES (team, actor_id, target, operation);
    END $$"""

ROSTER = """
    CREATE OR REPLACE FUNCTION task_roster(team uuid) RETURNS TABLE(id text, name text, invited boolean) LANGUAGE sql __HEAD__
        SELECT m.user_id, coalesce(m.name, m.user_id), NOT m.placeholder
        FROM memberships m
        WHERE m.workspace_id = team AND (m.active OR m.placeholder)__NO_CURATOR__ AND EXISTS (
            SELECT 1 FROM memberships viewer WHERE viewer.workspace_id = team AND viewer.active
                AND viewer.user_id = current_setting('blacklodge.user_id', true)
        )
        ORDER BY 2, 1
    $$"""

# mark -> its former and its new text
MARKS = {
    "__HEAD__": (HEAD, HEAD),
    "__NOT_ADMIN__": ("actor_role = 'member'", "actor_role NOT IN ('owner', 'admin')"),
    "__ANY_ADMIN__": ("'restore', 'remove'", "'restore', 'remove', 'curator', 'member'"),
    "__CURATOR__": (
        "",
        """
            WHEN 'curator', 'member' THEN
                IF NOT member.active THEN RAISE insufficient_privilege USING MESSAGE = 'Choose an active member'; END IF;
                IF member.role = operation THEN RETURN; END IF;
                UPDATE memberships SET role = operation WHERE workspace_id = team AND user_id = target;""",
    ),
    "__NO_CURATOR__": ("", " AND m.role <> 'curator'"),
}


def change(new):
    for text in (ADMIN, MANAGE, ROSTER):
        for mark, texts in MARKS.items():
            text = text.replace(mark, texts[new])
        op.execute(text)


def upgrade():
    op.drop_constraint("memberships_role_check", "memberships")
    op.create_check_constraint(
        "memberships_role_check", "memberships", "role IN ('owner', 'admin', 'member', 'curator')"
    )
    change(1)


def downgrade():
    op.execute("UPDATE memberships SET role = 'member' WHERE role = 'curator'")
    op.drop_constraint("memberships_role_check", "memberships")
    op.create_check_constraint("memberships_role_check", "memberships", "role IN ('owner', 'admin', 'member')")
    change(0)
