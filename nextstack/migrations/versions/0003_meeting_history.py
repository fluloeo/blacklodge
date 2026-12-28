"""Store meeting history, legacy task references and the roadmap."""

from alembic import op

revision = "0003"
down_revision = "0002"

TABLES = ("meetings", "meeting_reschedules", "roadmap_stages", "roadmap_items")


def upgrade():
    op.execute("""
        CREATE TABLE meetings (
            workspace_id uuid REFERENCES workspaces ON DELETE CASCADE,
            legacy_id bigint,
            scheduled_at bigint NOT NULL,
            original_at bigint NOT NULL,
            status text NOT NULL CHECK (status IN ('active', 'done', 'replaced')),
            created_at bigint NOT NULL,
            closed_at bigint,
            PRIMARY KEY (workspace_id, legacy_id)
        );
        CREATE UNIQUE INDEX one_active_meeting ON meetings(workspace_id) WHERE status = 'active';

        CREATE TABLE meeting_reschedules (
            workspace_id uuid,
            legacy_id bigint,
            meeting_id bigint NOT NULL,
            from_at bigint NOT NULL,
            to_at bigint NOT NULL,
            created_at bigint NOT NULL,
            PRIMARY KEY (workspace_id, legacy_id),
            FOREIGN KEY (workspace_id, meeting_id) REFERENCES meetings ON DELETE CASCADE
        );

        ALTER TABLE tasks ADD COLUMN legacy_id bigint;
        ALTER TABLE tasks ADD COLUMN meeting_id bigint;
        ALTER TABLE tasks ADD COLUMN assignee_label text;
        ALTER TABLE tasks ADD COLUMN created_at bigint;
        ALTER TABLE tasks ADD CONSTRAINT task_meeting
            FOREIGN KEY (workspace_id, meeting_id) REFERENCES meetings ON DELETE SET NULL (meeting_id);
        CREATE UNIQUE INDEX task_legacy_id ON tasks(workspace_id, legacy_id) WHERE legacy_id IS NOT NULL;

        CREATE TABLE roadmap_stages (
            workspace_id uuid REFERENCES workspaces ON DELETE CASCADE,
            legacy_id bigint,
            pos integer NOT NULL,
            title text NOT NULL,
            status text NOT NULL CHECK (status IN ('done', 'now', 'next')),
            period text NOT NULL,
            note text NOT NULL,
            created_at bigint NOT NULL,
            updated_at bigint NOT NULL,
            meeting_id bigint,
            PRIMARY KEY (workspace_id, legacy_id),
            FOREIGN KEY (workspace_id, meeting_id) REFERENCES meetings ON DELETE SET NULL (meeting_id)
        );
        CREATE TABLE roadmap_items (
            workspace_id uuid,
            legacy_id bigint,
            stage_id bigint NOT NULL,
            title text NOT NULL,
            done boolean NOT NULL,
            created_at bigint NOT NULL,
            task_id uuid,
            PRIMARY KEY (workspace_id, legacy_id),
            FOREIGN KEY (workspace_id, stage_id) REFERENCES roadmap_stages ON DELETE CASCADE,
            FOREIGN KEY (workspace_id, task_id) REFERENCES tasks ON DELETE SET NULL (task_id)
        );

        CREATE TABLE sqlite_imports (
            workspace_id uuid PRIMARY KEY REFERENCES workspaces ON DELETE CASCADE,
            source_digest text NOT NULL,
            imported_at timestamptz NOT NULL DEFAULT now()
        );
        ALTER TABLE sqlite_imports ENABLE ROW LEVEL SECURITY;
    """)
    for table in TABLES:
        op.execute(f"""
            ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;
            CREATE POLICY team_reader ON {table} FOR SELECT USING (
                workspace_id::text = current_setting('blacklodge.workspace_id', true) AND
                EXISTS (SELECT 1 FROM memberships m WHERE m.workspace_id = {table}.workspace_id)
            )
        """)


def downgrade():
    op.execute("""
        DROP TABLE sqlite_imports, roadmap_items, roadmap_stages, meeting_reschedules;
        ALTER TABLE tasks DROP CONSTRAINT task_meeting, DROP COLUMN legacy_id, DROP COLUMN meeting_id,
            DROP COLUMN assignee_label, DROP COLUMN created_at;
        DROP TABLE meetings;
    """)
