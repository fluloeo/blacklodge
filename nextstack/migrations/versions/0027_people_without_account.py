"""People who get tasks before they join the team, and linking them to an account later."""

from alembic import op

from nextstack.sql_functions import patch_function

revision = "0027"
down_revision = "0026"

HEAD = "LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$"
PATCHES = (
    (
        "manage_member(uuid,text,text,text)",
        "IF NOT FOUND THEN RAISE SQLSTATE 'P0002' USING MESSAGE = 'Member not found'; END IF;",
        "IF NOT FOUND OR member.placeholder THEN RAISE SQLSTATE 'P0002' USING MESSAGE = 'Member not found'; END IF;",
    ),
    (
        "team_members(uuid)",
        "WHERE m.workspace_id = team ORDER BY m.name",
        "WHERE m.workspace_id = team AND NOT m.placeholder ORDER BY m.name",
    ),
    (
        "accept_invite(text,text)",
        "UPDATE invitations SET used_at = now() WHERE digest = fingerprint;",
        "UPDATE invitations SET used_at = now() WHERE digest = fingerprint;\n"
        "            PERFORM merge_person(team, (SELECT i.person_id FROM invitations i WHERE i.digest = fingerprint), actor_id);",
    ),
)


def create_roster(people):
    op.execute(f"""
        DROP FUNCTION task_roster(uuid);
        CREATE FUNCTION task_roster(team uuid) RETURNS TABLE (id text, name text{", invited boolean" if people else ""})
        LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
            SELECT m.user_id, coalesce(m.name, m.user_id){", NOT m.placeholder" if people else ""}
            FROM memberships m
            WHERE m.workspace_id = team AND (m.active{" OR m.placeholder" if people else ""}) AND EXISTS (
                SELECT 1 FROM memberships viewer WHERE viewer.workspace_id = team AND viewer.active
                    AND viewer.user_id = current_setting('blacklodge.user_id', true)
            )
            ORDER BY 2, 1
        $$;
        REVOKE ALL ON FUNCTION task_roster(uuid) FROM PUBLIC;
    """)


def create_invites(people):
    signature = "team uuid, invitation uuid, fingerprint text" + (", person text" if people else "")
    check = (
        """
            IF person IS NOT NULL AND NOT EXISTS (
                SELECT 1 FROM memberships WHERE workspace_id = team AND user_id = person AND placeholder
            ) THEN RAISE SQLSTATE 'P0002' USING MESSAGE = 'Person not found'; END IF;"""
        if people
        else ""
    )
    op.execute(f"""
        DROP FUNCTION issue_invite(uuid,uuid,text{"" if people else ",text"});
        DROP FUNCTION team_invites(uuid);
        CREATE FUNCTION issue_invite({signature}) RETURNS timestamptz {HEAD}
        DECLARE expiry timestamptz;
        BEGIN
            PERFORM team_admin(team, true);{check}
            INSERT INTO invitations(id, workspace_id, digest{", person_id" if people else ""})
                VALUES (invitation, team, fingerprint{", person" if people else ""}) RETURNING expires_at INTO expiry;
            INSERT INTO team_audit (workspace_id, actor, action)
                VALUES (team, current_setting('blacklodge.user_id'), 'created invitation');
            RETURN expiry;
        END $$;
        CREATE FUNCTION team_invites(team uuid)
        RETURNS TABLE (id uuid, expires_at timestamptz{", person text" if people else ""}) {HEAD}
        BEGIN
            PERFORM team_admin(team);
            RETURN QUERY SELECT i.id, i.expires_at{", m.name" if people else ""} FROM invitations i
                {"LEFT JOIN memberships m ON m.workspace_id = team AND m.user_id = i.person_id" if people else ""}
                WHERE i.workspace_id = team AND i.used_at IS NULL AND i.expires_at > now()
                ORDER BY i.expires_at DESC;
        END $$;
        REVOKE ALL ON FUNCTION issue_invite(uuid,uuid,text{",text" if people else ""}), team_invites(uuid) FROM PUBLIC;
    """)


def upgrade():
    op.execute(f"""
        -- A person without an account is a membership that never gives access.
        ALTER TABLE memberships ADD COLUMN placeholder boolean NOT NULL DEFAULT false,
            ADD CONSTRAINT placeholder_has_no_access CHECK (NOT placeholder OR (NOT active AND NOT removed AND role = 'member'));
        ALTER TABLE invitations ADD COLUMN person_id text,
            ADD FOREIGN KEY (workspace_id, person_id) REFERENCES memberships ON DELETE SET NULL (person_id);

        CREATE FUNCTION merge_person(team uuid, person text, member text) RETURNS void {HEAD}
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM memberships WHERE workspace_id = team AND user_id = person AND placeholder) THEN
                RETURN;
            END IF;
            UPDATE tasks SET assignee_user_id = member, revision = revision + 1, assignee_label = (
                    SELECT coalesce(m.name, m.user_id) FROM memberships m WHERE m.workspace_id = team AND m.user_id = member)
                WHERE workspace_id = team AND assignee_user_id = person;
            DELETE FROM memberships WHERE workspace_id = team AND user_id = person;
            INSERT INTO team_audit (workspace_id, actor, subject, action)
                VALUES (team, current_setting('blacklodge.user_id'), member, 'linked person to member');
        END $$;

        CREATE FUNCTION add_person(team uuid, person text, label text) RETURNS void {HEAD}
        BEGIN
            PERFORM lock_team_writer(team);
            IF EXISTS (SELECT 1 FROM memberships WHERE workspace_id = team AND user_id = person AND placeholder AND name = label) THEN
                RETURN;
            END IF;
            IF EXISTS (SELECT 1 FROM memberships WHERE workspace_id = team AND (active OR placeholder)
                       AND lower(coalesce(name, user_id)) = lower(label)) THEN
                RAISE SQLSTATE 'RS409' USING MESSAGE = 'The team already has a person with this name';
            END IF;
            INSERT INTO memberships (workspace_id, user_id, role, active, name, placeholder)
                VALUES (team, person, 'member', false, label, true);
            -- Imported tasks may carry only the name.
            UPDATE tasks SET assignee_user_id = person, assignee_label = label, revision = revision + 1
                WHERE workspace_id = team AND assignee_user_id IS NULL AND lower(assignee_label) = lower(label);
            INSERT INTO team_audit (workspace_id, actor, subject, action)
                VALUES (team, current_setting('blacklodge.user_id'), label, 'added person without account');
        END $$;

        CREATE FUNCTION change_person(team uuid, person text, operation text, target text) RETURNS void {HEAD}
        DECLARE previous text;
        BEGIN
            PERFORM lock_team_writer(team);
            SELECT name INTO previous FROM memberships WHERE workspace_id = team AND user_id = person AND placeholder;
            IF NOT FOUND THEN RAISE SQLSTATE 'P0002' USING MESSAGE = 'Person not found'; END IF;
            CASE operation
                WHEN 'rename' THEN
                    IF EXISTS (SELECT 1 FROM memberships WHERE workspace_id = team AND user_id <> person
                               AND (active OR placeholder) AND lower(coalesce(name, user_id)) = lower(target)) THEN
                        RAISE SQLSTATE 'RS409' USING MESSAGE = 'The team already has a person with this name';
                    END IF;
                    UPDATE memberships SET name = target WHERE workspace_id = team AND user_id = person;
                    UPDATE tasks SET assignee_label = target WHERE workspace_id = team AND assignee_user_id = person;
                WHEN 'link' THEN
                    IF NOT EXISTS (SELECT 1 FROM memberships WHERE workspace_id = team AND user_id = target AND active) THEN
                        RAISE SQLSTATE 'RS409' USING MESSAGE = 'Choose an active team member';
                    END IF;
                    PERFORM merge_person(team, person, target);
                    RETURN;
                WHEN 'remove' THEN
                    -- The tasks stay and keep the name.
                    DELETE FROM memberships WHERE workspace_id = team AND user_id = person;
                ELSE RAISE invalid_parameter_value;
            END CASE;
            INSERT INTO team_audit (workspace_id, actor, subject, action)
                VALUES (team, current_setting('blacklodge.user_id'), previous, operation || 'd person without account');
        END $$;
        REVOKE ALL ON FUNCTION merge_person(uuid,text,text), add_person(uuid,text,text),
            change_person(uuid,text,text,text) FROM PUBLIC;
    """)
    create_roster(True)
    create_invites(True)
    for signature, before, after in PATCHES:
        patch_function(signature, before, after)


def downgrade():
    for signature, before, after in reversed(PATCHES):
        patch_function(signature, after, before)
    create_invites(False)
    create_roster(False)
    op.execute("""
        DROP FUNCTION change_person(uuid,text,text,text), add_person(uuid,text,text), merge_person(uuid,text,text);
        ALTER TABLE invitations DROP COLUMN person_id;
        DELETE FROM memberships WHERE placeholder;
        ALTER TABLE memberships DROP COLUMN placeholder;
    """)
