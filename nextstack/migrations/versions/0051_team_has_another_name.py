"""The owner gives the team another name."""

from alembic import op

revision = "0051"
down_revision = "0050"


def upgrade():
    op.execute("""
        CREATE FUNCTION rename_team(team uuid, label text) RETURNS void
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
        DECLARE actor text := nullif(current_setting('blacklodge.user_id', true), '');
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM memberships m JOIN workspaces w ON w.id = m.workspace_id
                           WHERE m.workspace_id = team AND m.user_id = actor AND m.active AND w.closed_at IS NULL) THEN
                RAISE SQLSTATE 'P0002' USING MESSAGE = 'Workspace not found';
            END IF;
            IF NOT EXISTS (SELECT 1 FROM memberships WHERE workspace_id = team AND user_id = actor AND active AND role = 'owner') THEN
                RAISE insufficient_privilege USING MESSAGE = 'Only the owner can rename the team';
            END IF;
            UPDATE workspaces SET name = trim(label) WHERE id = team AND name <> trim(label);
            IF FOUND THEN INSERT INTO team_audit (workspace_id, actor, action) VALUES (team, actor, 'renamed team'); END IF;
        END $$;
        REVOKE ALL ON FUNCTION rename_team(uuid,text) FROM PUBLIC
    """)


def downgrade():
    op.execute("DROP FUNCTION rename_team(uuid,text)")
