"""Add version checks for edits to article metadata."""

from alembic import op

revision = "0017"
down_revision = "0016"


def upgrade():
    op.execute("""
        ALTER TABLE library_papers ADD COLUMN metadata_revision integer NOT NULL DEFAULT 1;
        CREATE FUNCTION edit_library_metadata(team uuid, article bigint, expected integer, label text, authors text)
        RETURNS integer
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
        DECLARE current_revision integer;
        DECLARE grant_id text := nullif(current_setting('blacklodge.mcp_grant_id', true), '');
        BEGIN
            PERFORM lock_team_writer(team);
            UPDATE library_papers p SET title = label,
                metadata = p.metadata || jsonb_build_object('authors', authors),
                metadata_revision = p.metadata_revision + 1
                WHERE p.workspace_id = team AND p.id = article AND p.metadata_revision = expected
                RETURNING p.metadata_revision INTO current_revision;
            IF NOT FOUND THEN
                IF NOT EXISTS (SELECT 1 FROM library_papers WHERE workspace_id = team AND id = article) THEN
                    RAISE SQLSTATE 'P0002' USING MESSAGE = 'Article not found';
                END IF;
                RAISE SQLSTATE 'RS409' USING MESSAGE = 'Article changed. Read it again before updating.';
            END IF;
            INSERT INTO team_audit (workspace_id, actor, action)
                VALUES (team, current_setting('blacklodge.user_id', true),
                        coalesce('updated article metadata via MCP (' || grant_id || ')', 'updated article metadata'));
            RETURN current_revision;
        END $$;
        CREATE FUNCTION list_mcp_connections(team uuid)
        RETURNS TABLE (id uuid, user_id text, label text, can_update_tasks boolean, expires_at timestamptz,
                       can_edit_library boolean, can_edit_notion boolean, awaiting_connection boolean)
        LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
            SELECT l.id, l.user_id, l.label, l.can_update_tasks, l.expires_at, g.can_edit_library,
                g.can_edit_notion AND m.role IN ('admin', 'owner'), g.pairing_hash IS NOT NULL AND g.paired_at IS NULL
            FROM list_mcp_grants(team) l JOIN mcp_grants g ON g.id = l.id
            JOIN memberships m ON m.workspace_id = g.workspace_id AND m.user_id = g.user_id
            ORDER BY l.expires_at DESC, l.id
        $$;
        REVOKE ALL ON FUNCTION edit_library_metadata(uuid,bigint,integer,text,text), list_mcp_connections(uuid) FROM PUBLIC;
    """)


def downgrade():
    op.execute("""
        DROP FUNCTION edit_library_metadata(uuid,bigint,integer,text,text), list_mcp_connections(uuid);
        ALTER TABLE library_papers DROP COLUMN metadata_revision;
    """)
