"""What the columns of a table are, when the site has guessed wrong. It is kept here: Notion itself stays as it is.
Tables of Markdown documents are here too, under IDs made from their headers."""

from alembic import op

revision = "0054"
down_revision = "0053"


def upgrade():
    # The columns are known by their names. An empty one: the site finds it by itself.
    op.execute("""
        CREATE TABLE notion_columns (
            workspace_id uuid NOT NULL REFERENCES workspaces ON DELETE CASCADE,
            table_id uuid NOT NULL,
            papers boolean NOT NULL DEFAULT true,
            title text CHECK (length(title) <= 300),
            url text CHECK (length(url) <= 300),
            authors text CHECK (length(authors) <= 300),
            year text CHECK (length(year) <= 300),
            note text CHECK (length(note) <= 300),
            PRIMARY KEY (workspace_id, table_id)
        );
        ALTER TABLE notion_columns ENABLE ROW LEVEL SECURITY;
        CREATE POLICY team_members_only ON notion_columns USING (
            workspace_id::text = current_setting('blacklodge.workspace_id', true) AND
            EXISTS (SELECT 1 FROM memberships m WHERE m.workspace_id = notion_columns.workspace_id)
        );
        CREATE FUNCTION audit_notion_columns() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
        DECLARE actor text := nullif(current_setting('blacklodge.user_id', true), '');
        BEGIN
            IF actor IS NOT NULL THEN
                INSERT INTO team_audit (workspace_id, actor, action) VALUES (NEW.workspace_id, actor, 'named Notion columns');
            END IF;
            RETURN NULL;
        END $$;
        CREATE TRIGGER audit_notion_columns AFTER INSERT OR UPDATE ON notion_columns FOR EACH ROW
            EXECUTE FUNCTION audit_notion_columns();
        -- For the site itself, which also reads pages when nobody is signed in.
        CREATE FUNCTION notion_columns_of(team uuid) RETURNS SETOF notion_columns
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
            SELECT * FROM notion_columns c WHERE c.workspace_id = team
        $$;
        REVOKE ALL ON FUNCTION audit_notion_columns(), notion_columns_of(uuid) FROM PUBLIC
    """)


def downgrade():
    op.execute("DROP FUNCTION notion_columns_of(uuid); DROP TABLE notion_columns; DROP FUNCTION audit_notion_columns()")
