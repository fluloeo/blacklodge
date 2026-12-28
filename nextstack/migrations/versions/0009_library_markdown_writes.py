"""Write library Markdown revisions through a team-scoped function."""

from alembic import op

revision = "0009"
down_revision = "0008"


def upgrade():
    op.execute("""
        CREATE FUNCTION save_library_markdown(team uuid, paper bigint, expected bigint, document text)
        RETURNS library_markdown
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
        DECLARE actor text := nullif(current_setting('blacklodge.user_id', true), '');
        DECLARE editor text;
        DECLARE previous library_markdown%ROWTYPE;
        DECLARE saved library_markdown%ROWTYPE;
        DECLARE stamp bigint := floor(extract(epoch FROM clock_timestamp()) * 1000);
        BEGIN
            PERFORM 1 FROM library_papers p WHERE p.workspace_id = team AND p.id = paper
                AND EXISTS (SELECT 1 FROM memberships m
                    WHERE m.workspace_id = team AND m.user_id = actor AND m.active)
                FOR NO KEY UPDATE;
            IF NOT FOUND THEN
                RAISE SQLSTATE 'P0002' USING MESSAGE = 'Article not found';
            END IF;
            SELECT coalesce(m.name, actor) INTO editor FROM memberships m
                WHERE m.workspace_id = team AND m.user_id = actor AND m.active;
            IF NOT FOUND THEN
                RAISE SQLSTATE 'P0002' USING MESSAGE = 'Article not found';
            END IF;
            IF octet_length(document) > 1048576 THEN
                RAISE SQLSTATE 'RS413' USING MESSAGE = 'A Markdown document can be up to 1 MiB';
            END IF;
            SELECT * INTO previous FROM library_markdown
                WHERE workspace_id = team AND paper_id = paper AND current;
            IF coalesce(previous.revision, 0) <> expected THEN
                RAISE SQLSTATE 'RS409' USING MESSAGE = 'Markdown changed. Reload the latest revision before saving.';
            END IF;
            IF previous.revision IS NOT NULL AND previous.body = document THEN RETURN previous; END IF;
            UPDATE library_markdown SET current = false
                WHERE workspace_id = team AND paper_id = paper AND current;
            INSERT INTO library_markdown (workspace_id, paper_id, revision, current, body, edited_by, happened_at)
                VALUES (team, paper, expected + 1, true, document, editor, stamp) RETURNING * INTO saved;
            INSERT INTO team_audit (workspace_id, actor, action)
                VALUES (team, actor, 'saved library Markdown');
            RETURN saved;
        END $$;
        REVOKE ALL ON FUNCTION save_library_markdown(uuid,bigint,bigint,text) FROM PUBLIC;
    """)


def downgrade():
    op.execute("DROP FUNCTION save_library_markdown(uuid,bigint,bigint,text)")
