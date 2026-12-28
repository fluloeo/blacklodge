"""Preserve the library, its revision history and private file references."""

from alembic import op

revision = "0004"
down_revision = "0003"

TABLES = (
    "library_groups",
    "library_files",
    "library_papers",
    "library_markdown",
    "library_visualizations",
    "library_visualization_files",
)


def upgrade():
    op.execute("""
        CREATE TABLE library_groups (
            workspace_id uuid REFERENCES workspaces ON DELETE CASCADE,
            id bigint,
            name text NOT NULL,
            pos integer NOT NULL,
            created_at bigint NOT NULL,
            PRIMARY KEY (workspace_id, id)
        );
        CREATE TABLE library_files (
            workspace_id uuid REFERENCES workspaces ON DELETE CASCADE,
            name text CHECK (name ~ '^[0-9a-f]{64}[.](pdf|html)$'),
            size bigint NOT NULL CHECK (size >= 0),
            PRIMARY KEY (workspace_id, name)
        );
        CREATE TABLE library_papers (
            workspace_id uuid REFERENCES workspaces ON DELETE CASCADE,
            id bigint,
            group_id bigint,
            title text NOT NULL,
            pdf text CHECK (pdf IS NULL OR right(pdf, 4) = '.pdf'),
            metadata jsonb NOT NULL,
            PRIMARY KEY (workspace_id, id),
            FOREIGN KEY (workspace_id, group_id) REFERENCES library_groups DEFERRABLE INITIALLY DEFERRED,
            FOREIGN KEY (workspace_id, pdf) REFERENCES library_files DEFERRABLE INITIALLY DEFERRED
        );
        CREATE UNIQUE INDEX library_papers_arxiv ON library_papers (workspace_id, (metadata->>'arxiv_id'));

        CREATE TABLE library_markdown (
            workspace_id uuid,
            paper_id bigint,
            revision bigint,
            legacy_version_id bigint,
            current boolean NOT NULL,
            body text NOT NULL,
            edited_by text NOT NULL,
            happened_at bigint NOT NULL,
            PRIMARY KEY (workspace_id, paper_id, revision),
            FOREIGN KEY (workspace_id, paper_id) REFERENCES library_papers ON DELETE CASCADE
        );
        CREATE UNIQUE INDEX one_current_markdown ON library_markdown(workspace_id, paper_id) WHERE current;

        CREATE TABLE library_visualizations (
            workspace_id uuid,
            id bigint,
            paper_id bigint NOT NULL,
            title text NOT NULL,
            metadata jsonb NOT NULL,
            PRIMARY KEY (workspace_id, id),
            FOREIGN KEY (workspace_id, paper_id) REFERENCES library_papers ON DELETE CASCADE
        );
        CREATE INDEX library_visualizations_paper ON library_visualizations(workspace_id, paper_id);

        CREATE TABLE library_visualization_files (
            workspace_id uuid,
            visualization_id bigint,
            revision bigint,
            legacy_version_id bigint,
            current boolean NOT NULL,
            name text NOT NULL CHECK (right(name, 5) = '.html'),
            edited_by text NOT NULL,
            note text NOT NULL,
            happened_at bigint NOT NULL,
            PRIMARY KEY (workspace_id, visualization_id, revision),
            FOREIGN KEY (workspace_id, visualization_id) REFERENCES library_visualizations ON DELETE CASCADE,
            FOREIGN KEY (workspace_id, name) REFERENCES library_files DEFERRABLE INITIALLY DEFERRED
        );
        CREATE UNIQUE INDEX one_current_visualization
            ON library_visualization_files(workspace_id, visualization_id) WHERE current;
        CREATE TABLE library_imports (
            workspace_id uuid PRIMARY KEY REFERENCES workspaces ON DELETE CASCADE,
            source_digest text NOT NULL,
            counters jsonb NOT NULL,
            imported_at timestamptz NOT NULL DEFAULT now()
        );
        ALTER TABLE library_imports ENABLE ROW LEVEL SECURITY;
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
    op.execute("DROP TABLE library_imports, " + ", ".join(reversed(TABLES)))
