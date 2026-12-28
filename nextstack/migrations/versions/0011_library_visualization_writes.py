"""Create and revise HTML visualizations in a team library."""

from alembic import op

revision = "0011"
down_revision = "0010"


def upgrade():
    op.execute("""
        CREATE TABLE library_visualization_requests (
            workspace_id uuid REFERENCES workspaces ON DELETE CASCADE,
            actor_id text,
            request_id uuid,
            visualization_id bigint,
            payload jsonb NOT NULL,
            PRIMARY KEY (workspace_id, actor_id, request_id),
            FOREIGN KEY (workspace_id, visualization_id)
                REFERENCES library_visualizations ON DELETE SET NULL (visualization_id)
        );
        CREATE INDEX library_visualization_requests_viz
            ON library_visualization_requests(workspace_id, visualization_id);
        ALTER TABLE library_visualization_requests ENABLE ROW LEVEL SECURITY;

        CREATE FUNCTION record_visualization_file(team uuid, viz bigint, next_revision bigint,
                                                   file_name text, file_size bigint, version_note text)
        RETURNS void
        LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $$
        DECLARE actor text := current_setting('blacklodge.user_id', true);
        DECLARE editor text;
        DECLARE stamp bigint := floor(extract(epoch FROM clock_timestamp()) * 1000);
        BEGIN
            IF file_size <= 0 OR file_size > 104857600 THEN
                RAISE SQLSTATE 'RS413' USING MESSAGE = 'An HTML file can be up to 100 MiB';
            END IF;
            SELECT coalesce(name, actor) INTO editor FROM memberships WHERE workspace_id = team AND user_id = actor;
            INSERT INTO library_files VALUES (team, file_name, file_size)
                ON CONFLICT (workspace_id, name) DO NOTHING;
            IF NOT EXISTS (
                SELECT 1 FROM library_files WHERE workspace_id = team AND name = file_name AND size = file_size
            ) THEN
                RAISE SQLSTATE 'RS409' USING MESSAGE = 'The stored HTML file has a different size';
            END IF;
            UPDATE library_visualization_files SET current = false
                WHERE workspace_id = team AND visualization_id = viz AND current;
            INSERT INTO library_visualization_files (
                workspace_id, visualization_id, revision, current, name, edited_by, note, happened_at
            ) VALUES (team, viz, next_revision, true, file_name, editor, version_note, stamp);
            UPDATE library_visualizations SET metadata = metadata || jsonb_build_object('updated_at', stamp)
                WHERE workspace_id = team AND id = viz;
            INSERT INTO team_audit (workspace_id, actor, action)
                VALUES (team, actor, CASE WHEN next_revision = 1 THEN 'created library visualization'
                                          ELSE 'saved library visualization version' END);
        END $$;

        CREATE FUNCTION create_library_visualization(team uuid, paper bigint, request_key uuid,
                                                      label text, file_name text, file_size bigint, version_note text)
        RETURNS bigint
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
        DECLARE actor text := current_setting('blacklodge.user_id', true);
        DECLARE editor text;
        DECLARE viz bigint;
        DECLARE previous library_visualization_requests%ROWTYPE;
        DECLARE draft jsonb := jsonb_build_object('paper', paper, 'title', label, 'name', file_name,
                                                  'size', file_size, 'note', version_note);
        BEGIN
            PERFORM lock_team_writer(team);
            IF NOT EXISTS (SELECT 1 FROM library_papers WHERE workspace_id = team AND id = paper) THEN
                RAISE SQLSTATE 'P0002' USING MESSAGE = 'Article not found';
            END IF;
            SELECT * INTO previous FROM library_visualization_requests
                WHERE workspace_id = team AND actor_id = actor AND request_id = request_key;
            IF FOUND THEN
                IF previous.visualization_id IS NULL THEN
                    RAISE SQLSTATE 'P0002' USING MESSAGE = 'Visualization not found';
                END IF;
                IF previous.payload <> draft THEN
                    RAISE SQLSTATE 'RS409' USING MESSAGE = 'This request ID was already used for another visualization';
                END IF;
                RETURN previous.visualization_id;
            END IF;
            IF (SELECT count(*) FROM library_visualizations WHERE workspace_id = team AND paper_id = paper) >= 10 THEN
                RAISE SQLSTATE 'RS409' USING MESSAGE = 'This article already has ten visualizations';
            END IF;
            SELECT coalesce(name, actor) INTO editor FROM memberships WHERE workspace_id = team AND user_id = actor;
            SELECT greatest(
                coalesce((SELECT max(id) FROM library_visualizations WHERE workspace_id = team), 0),
                coalesce((SELECT (counters->>'paper_viz')::bigint FROM library_imports WHERE workspace_id = team), 0)
            ) + 1 INTO viz;
            INSERT INTO library_visualizations (workspace_id, id, paper_id, title, metadata)
                VALUES (team, viz, paper, label, jsonb_build_object(
                    'added_by', editor, 'created_at', floor(extract(epoch FROM clock_timestamp()) * 1000)
                ));
            PERFORM record_visualization_file(team, viz, 1, file_name, file_size, version_note);
            INSERT INTO library_visualization_requests VALUES (team, actor, request_key, viz, draft);
            RETURN viz;
        END $$;

        CREATE FUNCTION revise_library_visualization(team uuid, paper bigint, viz bigint, expected bigint,
                                                      file_name text, file_size bigint, version_note text)
        RETURNS bigint
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
        DECLARE previous library_visualization_files%ROWTYPE;
        BEGIN
            PERFORM lock_team_writer(team);
            SELECT f.* INTO previous FROM library_visualizations v
                JOIN library_visualization_files f ON f.workspace_id = v.workspace_id AND f.visualization_id = v.id
                WHERE v.workspace_id = team AND v.paper_id = paper AND v.id = viz AND f.current;
            IF NOT FOUND THEN
                RAISE SQLSTATE 'P0002' USING MESSAGE = 'Visualization not found';
            END IF;
            IF previous.revision IN (expected, expected + 1)
                AND previous.name = file_name AND previous.note = version_note THEN
                RETURN previous.revision;
            END IF;
            IF previous.revision <> expected THEN
                RAISE SQLSTATE 'RS409' USING MESSAGE = 'Visualization changed. Reload it before uploading a new version.';
            END IF;
            PERFORM record_visualization_file(team, viz, expected + 1, file_name, file_size, version_note);
            RETURN expected + 1;
        END $$;

        REVOKE ALL ON FUNCTION record_visualization_file(uuid,bigint,bigint,text,bigint,text),
            create_library_visualization(uuid,bigint,uuid,text,text,bigint,text),
            revise_library_visualization(uuid,bigint,bigint,bigint,text,bigint,text) FROM PUBLIC;
    """)


def downgrade():
    op.execute("""
        DROP FUNCTION create_library_visualization(uuid,bigint,uuid,text,text,bigint,text),
            revise_library_visualization(uuid,bigint,bigint,bigint,text,bigint,text),
            record_visualization_file(uuid,bigint,bigint,text,bigint,text);
        DROP TABLE library_visualization_requests;
    """)
