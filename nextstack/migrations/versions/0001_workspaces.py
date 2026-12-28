"""Create workspaces, memberships and the first task view."""

from alembic import op

revision = "0001"
down_revision = None


def upgrade():
    op.execute("""
        CREATE TABLE workspaces (
            id uuid PRIMARY KEY,
            name text NOT NULL CHECK (length(trim(name)) > 0)
        );
        CREATE TABLE memberships (
            workspace_id uuid REFERENCES workspaces(id) ON DELETE CASCADE,
            user_id text NOT NULL,
            role text NOT NULL CHECK (role IN ('owner', 'admin', 'member')),
            active boolean NOT NULL DEFAULT true,
            PRIMARY KEY (workspace_id, user_id)
        );
        CREATE INDEX memberships_user ON memberships (user_id, workspace_id) WHERE active;
        CREATE TABLE tasks (
            workspace_id uuid REFERENCES workspaces(id) ON DELETE CASCADE,
            id uuid NOT NULL,
            title text NOT NULL CHECK (length(trim(title)) > 0),
            done boolean NOT NULL DEFAULT false,
            revision integer NOT NULL DEFAULT 1 CHECK (revision > 0),
            PRIMARY KEY (workspace_id, id)
        );

        ALTER TABLE memberships ENABLE ROW LEVEL SECURITY;
        ALTER TABLE workspaces ENABLE ROW LEVEL SECURITY;
        ALTER TABLE tasks ENABLE ROW LEVEL SECURITY;

        CREATE POLICY own_membership ON memberships FOR SELECT USING (
            active AND user_id = current_setting('blacklodge.user_id', true)
        );
        CREATE POLICY workspace_members_only ON workspaces FOR SELECT USING (
            EXISTS (SELECT 1 FROM memberships m WHERE m.workspace_id = workspaces.id)
        );
        CREATE POLICY team_tasks ON tasks FOR SELECT USING (
            workspace_id::text = current_setting('blacklodge.workspace_id', true) AND
            EXISTS (SELECT 1 FROM memberships m WHERE m.workspace_id = tasks.workspace_id)
        );
        CREATE POLICY team_task_updates ON tasks FOR UPDATE USING (
            workspace_id::text = current_setting('blacklodge.workspace_id', true) AND
            EXISTS (SELECT 1 FROM memberships m WHERE m.workspace_id = tasks.workspace_id)
        );
    """)


def downgrade():
    op.execute("DROP TABLE tasks, memberships, workspaces")
