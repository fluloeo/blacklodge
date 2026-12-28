"""The order in which a team sees its Notion pages and the parts of a page. It is kept here: Notion itself stays as it is."""

from alembic import op

revision = "0050"
down_revision = "0049"


def upgrade():
    # place: 'pages' for the row of pages, otherwise the ID of the page whose parts are ordered.
    op.execute("""
        CREATE TABLE notion_orders (
            workspace_id uuid NOT NULL REFERENCES workspaces ON DELETE CASCADE,
            place text NOT NULL CHECK (length(place) <= 36),
            items text[] NOT NULL CHECK (cardinality(items) <= 300),
            PRIMARY KEY (workspace_id, place)
        );
        ALTER TABLE notion_orders ENABLE ROW LEVEL SECURITY;
        CREATE POLICY team_members_only ON notion_orders USING (
            workspace_id::text = current_setting('blacklodge.workspace_id', true) AND
            EXISTS (SELECT 1 FROM memberships m WHERE m.workspace_id = notion_orders.workspace_id)
        );
        CREATE FUNCTION audit_notion_order() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
        DECLARE actor text := nullif(current_setting('blacklodge.user_id', true), '');
        BEGIN
            IF actor IS NOT NULL THEN
                INSERT INTO team_audit (workspace_id, actor, action) VALUES (NEW.workspace_id, actor, 'ordered Notion tabs');
            END IF;
            RETURN NULL;
        END $$;
        REVOKE ALL ON FUNCTION audit_notion_order() FROM PUBLIC;
        CREATE TRIGGER audit_notion_order AFTER INSERT OR UPDATE ON notion_orders FOR EACH ROW
            EXECUTE FUNCTION audit_notion_order()
    """)


def downgrade():
    op.execute("DROP TABLE notion_orders; DROP FUNCTION audit_notion_order()")
