"""A task and the place in Notion that describes it. The link lives here, nothing is written into Notion."""

from alembic import op

revision = "0043"
down_revision = "0042"


def upgrade():
    op.execute("""
        CREATE TABLE task_descriptions (
            workspace_id uuid,
            task_id uuid,
            block_id uuid,
            page_id uuid NOT NULL,
            title text NOT NULL CHECK (length(title) BETWEEN 1 AND 200),
            PRIMARY KEY (workspace_id, task_id, block_id),
            FOREIGN KEY (workspace_id, task_id) REFERENCES tasks ON DELETE CASCADE
        );
        CREATE INDEX task_descriptions_by_page ON task_descriptions (workspace_id, page_id);
        ALTER TABLE task_descriptions ENABLE ROW LEVEL SECURITY;
        CREATE POLICY team_members_only ON task_descriptions USING (
            workspace_id::text = current_setting('blacklodge.workspace_id', true) AND
            EXISTS (SELECT 1 FROM memberships m WHERE m.workspace_id = task_descriptions.workspace_id)
        );
        CREATE TRIGGER audit_task_description AFTER INSERT OR DELETE ON task_descriptions FOR EACH ROW
            EXECUTE FUNCTION audit_task_material('linked Notion text', 'unlinked Notion text')
    """)


def downgrade():
    op.execute("DROP TABLE task_descriptions")
