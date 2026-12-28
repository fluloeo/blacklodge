"""The place in Notion from which a team takes its tasks: a page or a table. Any member may choose it."""

from alembic import op

revision = "0044"
down_revision = "0043"


def upgrade():
    op.execute("""
        CREATE TABLE task_sources (
            workspace_id uuid PRIMARY KEY REFERENCES workspaces ON DELETE CASCADE,
            page_id uuid NOT NULL,
            block_id uuid,
            title text NOT NULL CHECK (length(title) BETWEEN 1 AND 200)
        );
        ALTER TABLE task_sources ENABLE ROW LEVEL SECURITY;
        CREATE POLICY team_members_only ON task_sources USING (
            workspace_id::text = current_setting('blacklodge.workspace_id', true) AND
            EXISTS (SELECT 1 FROM memberships m WHERE m.workspace_id = task_sources.workspace_id)
        );
        CREATE FUNCTION audit_task_source() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
        DECLARE actor text := nullif(current_setting('blacklodge.user_id', true), '');
        BEGIN
            IF actor IS NOT NULL THEN
                INSERT INTO team_audit (workspace_id, actor, action) VALUES (NEW.workspace_id, actor, 'chose task source');
            END IF;
            RETURN NULL;
        END $$;
        REVOKE ALL ON FUNCTION audit_task_source() FROM PUBLIC;
        CREATE TRIGGER audit_task_source AFTER INSERT OR UPDATE ON task_sources FOR EACH ROW
            EXECUTE FUNCTION audit_task_source()
    """)


def downgrade():
    op.execute("DROP TABLE task_sources; DROP FUNCTION audit_task_source()")
