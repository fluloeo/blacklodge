"""Stems of the texts of the library, kept beside them for the search by words."""

from alembic import op

revision = "0038"
down_revision = "0037"

# This configuration stems Russian words and, for words in Latin letters, English ones.
WORDS = "to_tsvector('pg_catalog.russian'::regconfig, {})"


def upgrade():
    title, about, abstract, note = (
        WORDS.format(text)
        for text in (
            "title",
            "coalesce(metadata->>'authors', '') || ' ' || coalesce(metadata->>'arxiv_id', '') || ' ' || coalesce(metadata->>'year', '')",
            "left(coalesce(metadata->>'abstract', ''), 20000)",
            "left(coalesce(metadata->>'note', ''), 20000)",
        )
    )
    op.execute(f"""
        ALTER TABLE library_papers ADD COLUMN words tsvector GENERATED ALWAYS AS (
            setweight({title}, 'A') || setweight({about}, 'B') || setweight({abstract}, 'C') || {note}) STORED;
        -- Earlier versions of a document are not searched. A tsvector has a limit of size, so a very long document is cut.
        ALTER TABLE library_markdown ADD COLUMN words tsvector GENERATED ALWAYS AS (
            CASE WHEN current THEN {WORDS.format("left(body, 60000)")} END) STORED;
    """)


def downgrade():
    op.execute("ALTER TABLE library_papers DROP COLUMN words; ALTER TABLE library_markdown DROP COLUMN words;")
