"""A team with a large Notion can order all its tabs, and every database allows the same number of chosen pages."""

from alembic import op

revision = "0053"
down_revision = "0052"


def upgrade():
    op.execute("""
        ALTER TABLE notion_orders DROP CONSTRAINT notion_orders_items_check,
            ADD CONSTRAINT notion_orders_items_check CHECK (cardinality(items) <= 20000)
    """)
    # An early copy of 0052, which was never released, allowed 2000.
    op.execute("""
        DO $do$ BEGIN
            EXECUTE replace(pg_get_functiondef('choose_notion_pages(uuid,uuid,integer,boolean,jsonb,text)'::regprocedure),
                'jsonb_array_length(chosen) > 2000', 'jsonb_array_length(chosen) > 3000');
        END $do$
    """)


def downgrade():
    op.execute("""
        UPDATE notion_orders SET items = items[1:300] WHERE cardinality(items) > 300;
        ALTER TABLE notion_orders DROP CONSTRAINT notion_orders_items_check,
            ADD CONSTRAINT notion_orders_items_check CHECK (cardinality(items) <= 300)
    """)
