"""Keep autosaved Markdown as one version, delete documents and never reuse their revision numbers."""

from alembic import op

from nextstack.sql_functions import patch_function

revision = "0023"
down_revision = "0022"

OLD = "save_library_markdown(uuid,bigint,bigint,text)"
NEW = "save_library_markdown(uuid,bigint,bigint,text,boolean)"
SIGNATURE = (
    "public.save_library_markdown(team uuid, paper bigint, expected bigint, document text)",
    "public.save_library_markdown(team uuid, paper bigint, expected bigint, document text, keep_previous boolean)",
)
CHANGES = (
    (
        "VALUES (team, paper, expected + 1, true, document, editor, stamp) RETURNING * INTO saved;",
        """VALUES (team, paper, coalesce(previous.revision, (SELECT (p.metadata->>'md_last_rev')::bigint FROM library_papers p
                    WHERE p.workspace_id = team AND p.id = paper), 0) + 1, true, document, editor, stamp) RETURNING * INTO saved;
            -- Autosaves of one person in a row are one version: up to 10 minutes apart, at most 30 minutes long.
            DELETE FROM library_markdown WHERE workspace_id = team AND paper_id = paper AND revision = previous.revision
                AND (previous.body !~ '[^[:space:]]' OR NOT keep_previous AND previous.edited_by = editor
                     AND stamp - previous.happened_at < 600000
                     AND stamp - (SELECT m.happened_at FROM library_markdown m WHERE m.workspace_id = team
                         AND m.paper_id = paper AND m.revision < previous.revision ORDER BY m.revision DESC LIMIT 1) < 1800000);
            DELETE FROM library_markdown WHERE workspace_id = team AND paper_id = paper AND revision IN (
                SELECT m.revision FROM library_markdown m WHERE m.workspace_id = team AND m.paper_id = paper
                    ORDER BY m.revision DESC OFFSET 61);""",
    ),
    ("Reload the latest revision before saving.", "Someone saved this document meanwhile."),
)


def replace_signature(source, target, before, after):
    """A function with another argument list is a new function. Create it from the text of the present one."""
    patch_function(source, before, after)
    op.execute(f"DROP FUNCTION {source}")
    op.execute(f"REVOKE ALL ON FUNCTION {target} FROM PUBLIC")


def upgrade():
    replace_signature(OLD, NEW, *SIGNATURE)
    for before, after in CHANGES:
        patch_function(NEW, before, after)
    op.execute("""
        CREATE FUNCTION delete_library_markdown(team uuid, paper bigint, expected bigint) RETURNS void
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
        DECLARE last_revision bigint;
        BEGIN
            PERFORM lock_team_writer(team);
            PERFORM 1 FROM library_papers WHERE workspace_id = team AND id = paper FOR NO KEY UPDATE;
            SELECT revision INTO last_revision FROM library_markdown
                WHERE workspace_id = team AND paper_id = paper AND current;
            IF NOT FOUND THEN RAISE SQLSTATE 'P0002' USING MESSAGE = 'Document not found'; END IF;
            IF expected IS NOT NULL AND last_revision <> expected THEN
                RAISE SQLSTATE 'RS409' USING MESSAGE = 'Markdown changed. Someone saved this document meanwhile.';
            END IF;
            UPDATE library_papers SET metadata = metadata || jsonb_build_object('md_last_rev', last_revision)
                WHERE workspace_id = team AND id = paper;
            DELETE FROM library_markdown WHERE workspace_id = team AND paper_id = paper;
            INSERT INTO team_audit (workspace_id, actor, action)
                VALUES (team, current_setting('blacklodge.user_id'), 'deleted library Markdown');
        END $$;
        REVOKE ALL ON FUNCTION delete_library_markdown(uuid,bigint,bigint) FROM PUBLIC;
    """)


def downgrade():
    op.execute("DROP FUNCTION delete_library_markdown(uuid,bigint,bigint)")
    for before, after in reversed(CHANGES):
        patch_function(NEW, after, before)
    replace_signature(NEW, OLD, *reversed(SIGNATURE))
