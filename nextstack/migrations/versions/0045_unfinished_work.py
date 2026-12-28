"""What the administrator decided is kept until it is done everywhere: a block that the sign-in service has not confirmed,
and the files of a deleted team."""

from alembic import op

revision = "0045"
down_revision = "0044"

HEAD = "LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$"


def block_account(note=""):
    return f"""
        CREATE OR REPLACE FUNCTION site_block_account(account text, block boolean) RETURNS void {HEAD}
        DECLARE actor text := require_site_admin();
        BEGIN
            IF NOT block THEN
                DELETE FROM blocked_accounts WHERE user_id = account;
            ELSIF account = actor THEN
                RAISE SQLSTATE 'RS409' USING MESSAGE = 'You cannot block your own account';
            ELSE
                INSERT INTO blocked_accounts (user_id) VALUES (account) ON CONFLICT DO NOTHING;
            END IF;{note}
        END $$"""


NOTE = """
            INSERT INTO account_changes AS c (user_id, block) VALUES (account, block)
                ON CONFLICT (user_id) DO UPDATE SET block = excluded.block, asked_at = now();"""


def upgrade():
    op.execute("""
        -- A row waits here until the sign-in service, which has its own database, confirms the last decision.
        CREATE TABLE account_changes (
            user_id text PRIMARY KEY,
            block boolean NOT NULL,
            asked_at timestamptz NOT NULL DEFAULT now()
        );
        ALTER TABLE account_changes ENABLE ROW LEVEL SECURITY;
        -- It cannot refer to the team, which is gone.
        CREATE TABLE removed_teams (
            workspace_id uuid PRIMARY KEY,
            removed_at timestamptz NOT NULL DEFAULT now()
        );
        ALTER TABLE removed_teams ENABLE ROW LEVEL SECURITY;
    """)
    op.execute(block_account(NOTE))
    op.execute(f"""
        CREATE FUNCTION site_account_changes() RETURNS TABLE (user_id text, block boolean) {HEAD}
        BEGIN
            PERFORM require_site_admin();
            RETURN QUERY SELECT c.user_id, c.block FROM account_changes c ORDER BY c.asked_at;
        END $$;
        -- The row stays locked while the service is asked, so that two decisions reach it in their order.
        CREATE FUNCTION site_account_change(account text) RETURNS boolean {HEAD}
        BEGIN
            PERFORM require_site_admin();
            RETURN (SELECT c.block FROM account_changes c WHERE c.user_id = account FOR UPDATE);
        END $$;
        CREATE FUNCTION site_account_told(account text) RETURNS void {HEAD}
        BEGIN
            PERFORM require_site_admin();
            DELETE FROM account_changes WHERE user_id = account;
        END $$;
        CREATE FUNCTION note_removed_team() RETURNS trigger {HEAD}
        BEGIN
            INSERT INTO removed_teams (workspace_id) VALUES (OLD.id) ON CONFLICT DO NOTHING;
            RETURN NULL;
        END $$;
        CREATE TRIGGER note_removed_team AFTER DELETE ON workspaces FOR EACH ROW EXECUTE FUNCTION note_removed_team();
        CREATE FUNCTION removed_teams() RETURNS SETOF uuid {HEAD}
        BEGIN
            RETURN QUERY SELECT r.workspace_id FROM removed_teams r
                WHERE NOT EXISTS (SELECT 1 FROM workspaces w WHERE w.id = r.workspace_id);
        END $$;
        REVOKE ALL ON FUNCTION site_account_changes(), site_account_change(text), site_account_told(text),
            note_removed_team(), removed_teams() FROM PUBLIC;
    """)


def downgrade():
    op.execute("""
        DROP TRIGGER note_removed_team ON workspaces;
        DROP FUNCTION site_account_changes(), site_account_change(text), site_account_told(text), note_removed_team(), removed_teams();
    """)
    op.execute(block_account())
    op.execute("DROP TABLE account_changes, removed_teams")
