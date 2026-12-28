"""Two people who explain the same table do not undo each other: a change says which one it follows."""

from alembic import op

revision = "0055"
down_revision = "0054"


def upgrade():
    op.execute("ALTER TABLE notion_columns ADD COLUMN revision integer NOT NULL DEFAULT 1")


def downgrade():
    op.execute("ALTER TABLE notion_columns DROP COLUMN revision")
