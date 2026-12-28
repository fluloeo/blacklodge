"""Create articles and attach private PDFs in the team library."""

from alembic import op

revision = "0010"
down_revision = "0009"


def upgrade():
    op.execute("""
        CREATE TABLE library_paper_requests (
            workspace_id uuid REFERENCES workspaces ON DELETE CASCADE,
            actor_id text,
            request_id uuid,
            paper_id bigint,
            payload jsonb NOT NULL,
            PRIMARY KEY (workspace_id, actor_id, request_id),
            FOREIGN KEY (workspace_id, paper_id) REFERENCES library_papers ON DELETE SET NULL (paper_id)
        );
        CREATE INDEX library_paper_requests_paper ON library_paper_requests(workspace_id, paper_id);
        ALTER TABLE library_paper_requests ENABLE ROW LEVEL SECURITY;

        CREATE FUNCTION create_library_paper(team uuid, request_key uuid, label text, section bigint, fields jsonb)
        RETURNS bigint
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
        DECLARE actor text := current_setting('blacklodge.user_id', true);
        DECLARE editor text;
        DECLARE article bigint;
        DECLARE existing library_paper_requests%ROWTYPE;
        DECLARE draft jsonb := jsonb_build_object('title', label, 'group_id', section, 'metadata', fields);
        BEGIN
            PERFORM lock_team_writer(team);
            SELECT * INTO existing FROM library_paper_requests
                WHERE workspace_id = team AND actor_id = actor AND request_id = request_key;
            IF FOUND THEN
                IF existing.paper_id IS NULL THEN
                    RAISE SQLSTATE 'P0002' USING MESSAGE = 'Article not found';
                END IF;
                IF existing.payload <> draft THEN
                    RAISE SQLSTATE 'RS409' USING MESSAGE = 'This request ID was already used for another article';
                END IF;
                RETURN existing.paper_id;
            END IF;
            IF section IS NOT NULL AND NOT EXISTS (
                SELECT 1 FROM library_groups WHERE workspace_id = team AND id = section
            ) THEN
                RAISE SQLSTATE 'P0002' USING MESSAGE = 'Library section not found';
            END IF;
            SELECT coalesce(name, actor) INTO editor FROM memberships WHERE workspace_id = team AND user_id = actor;
            SELECT greatest(
                coalesce((SELECT max(id) FROM library_papers WHERE workspace_id = team), 0),
                coalesce((SELECT (counters->>'papers')::bigint FROM library_imports WHERE workspace_id = team), 0)
            ) + 1 INTO article;
            INSERT INTO library_papers (workspace_id, id, group_id, title, metadata)
                VALUES (team, article, section, label, fields || jsonb_build_object(
                    'added_by', editor, 'created_at', floor(extract(epoch FROM clock_timestamp()) * 1000)
                ));
            INSERT INTO library_paper_requests VALUES (team, actor, request_key, article, draft);
            INSERT INTO team_audit (workspace_id, actor, action)
                VALUES (team, actor, 'created library article');
            RETURN article;
        END $$;

        CREATE FUNCTION attach_library_pdf(team uuid, article bigint, file_name text, file_size bigint)
        RETURNS void
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
        DECLARE previous text;
        BEGIN
            PERFORM lock_team_writer(team);
            SELECT pdf INTO previous FROM library_papers WHERE workspace_id = team AND id = article FOR NO KEY UPDATE;
            IF NOT FOUND THEN RAISE SQLSTATE 'P0002' USING MESSAGE = 'Article not found'; END IF;
            IF file_size <= 0 OR file_size > 104857600 THEN
                RAISE SQLSTATE 'RS413' USING MESSAGE = 'A PDF can be up to 100 MiB';
            END IF;
            IF previous IS NOT NULL AND previous <> file_name THEN
                RAISE SQLSTATE 'RS409' USING MESSAGE = 'This article already has a PDF';
            END IF;
            INSERT INTO library_files VALUES (team, file_name, file_size)
                ON CONFLICT (workspace_id, name) DO NOTHING;
            IF NOT EXISTS (
                SELECT 1 FROM library_files WHERE workspace_id = team AND name = file_name AND size = file_size
            ) THEN
                RAISE SQLSTATE 'RS409' USING MESSAGE = 'The stored PDF has a different size';
            END IF;
            IF previous IS NULL THEN
                UPDATE library_papers SET pdf = file_name WHERE workspace_id = team AND id = article;
                INSERT INTO team_audit (workspace_id, actor, action)
                    VALUES (team, current_setting('blacklodge.user_id'), 'attached library PDF');
            END IF;
        END $$;

        REVOKE ALL ON FUNCTION create_library_paper(uuid,uuid,text,bigint,jsonb),
            attach_library_pdf(uuid,bigint,text,bigint) FROM PUBLIC;
    """)


def downgrade():
    op.execute("""
        DROP FUNCTION create_library_paper(uuid,uuid,text,bigint,jsonb), attach_library_pdf(uuid,bigint,text,bigint);
        DROP TABLE library_paper_requests;
    """)
