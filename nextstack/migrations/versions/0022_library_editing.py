"""Deleting articles, sections, statuses and notes, replacing PDFs, and removing files nobody uses."""

from alembic import op

from nextstack.sql_functions import patch_function

revision = "0022"
down_revision = "0021"

HEAD = "LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$"

CHANGES = (
    # Replacing a PDF is allowed. The API asks for it explicitly.
    (
        "attach_library_pdf(uuid,bigint,text,bigint)",
        """            IF previous IS NOT NULL AND previous <> file_name THEN
                RAISE SQLSTATE 'RS409' USING MESSAGE = 'This article already has a PDF';
            END IF;
""",
        "",
    ),
    (
        "attach_library_pdf(uuid,bigint,text,bigint)",
        "IF previous IS NULL THEN",
        "IF previous IS DISTINCT FROM file_name THEN",
    ),
    # The requested presentation exists now.
    (
        "create_library_visualization(uuid,bigint,uuid,text,text,bigint,text)",
        "INSERT INTO library_visualization_requests VALUES (team, actor, request_key, viz, draft);",
        """INSERT INTO library_visualization_requests VALUES (team, actor, request_key, viz, draft);
            UPDATE library_papers SET metadata = metadata || '{"needs_viz": false}', metadata_revision = metadata_revision + 1
                WHERE workspace_id = team AND id = paper AND metadata->>'needs_viz' IN ('true', '1');""",
    ),
    # Thirty earlier versions stay, as on the first site.
    (
        "record_visualization_file(uuid,bigint,bigint,text,bigint,text)",
        "UPDATE library_visualizations SET metadata = metadata || jsonb_build_object('updated_at', stamp)",
        """DELETE FROM library_visualization_files f WHERE f.workspace_id = team AND f.visualization_id = viz
                AND f.revision IN (SELECT o.revision FROM library_visualization_files o
                    WHERE o.workspace_id = team AND o.visualization_id = viz ORDER BY o.revision DESC OFFSET 31);
            UPDATE library_visualizations SET metadata = metadata || jsonb_build_object('updated_at', stamp)""",
    ),
)


def upgrade():
    op.execute(f"""
        -- A file may still be used by another article, so the worker checks it again under the team lock.
        CREATE FUNCTION queue_unused_file() RETURNS trigger {HEAD}
        DECLARE file_name text := CASE WHEN TG_TABLE_NAME = 'library_papers' THEN to_jsonb(OLD)->>'pdf'
                                       ELSE to_jsonb(OLD)->>'name' END;
        BEGIN
            IF file_name IS NULL OR NOT EXISTS (SELECT 1 FROM workspaces WHERE id = OLD.workspace_id) THEN
                RETURN NULL;
            END IF;
            INSERT INTO background_jobs (workspace_id, requested_by, queue, kind, object_key, dedup_key,
                                         payload, priority, max_attempts)
                VALUES (OLD.workspace_id, coalesce(nullif(current_setting('blacklodge.user_id', true), ''), 'system'),
                        'indexing', 'remove_file', file_name, gen_random_uuid()::text, '{{}}', 0, 5);
            RETURN NULL;
        END $$;
        CREATE TRIGGER unused_pdf AFTER DELETE ON library_papers
            FOR EACH ROW EXECUTE FUNCTION queue_unused_file();
        CREATE TRIGGER replaced_pdf AFTER UPDATE OF pdf ON library_papers
            FOR EACH ROW WHEN (OLD.pdf IS DISTINCT FROM NEW.pdf) EXECUTE FUNCTION queue_unused_file();
        CREATE TRIGGER unused_visualization AFTER DELETE ON library_visualization_files
            FOR EACH ROW EXECUTE FUNCTION queue_unused_file();

        CREATE FUNCTION forget_library_file(job bigint) RETURNS boolean {HEAD}
        DECLARE queued background_jobs%ROWTYPE;
        BEGIN
            SELECT * INTO queued FROM background_jobs WHERE id = job AND kind = 'remove_file' AND state = 'succeeded';
            IF NOT FOUND THEN RETURN false; END IF;
            PERFORM 1 FROM workspaces WHERE id = queued.workspace_id FOR NO KEY UPDATE;
            IF EXISTS (SELECT 1 FROM library_papers WHERE workspace_id = queued.workspace_id AND pdf = queued.object_key)
                OR EXISTS (SELECT 1 FROM library_visualization_files
                           WHERE workspace_id = queued.workspace_id AND name = queued.object_key) THEN
                RETURN false;
            END IF;
            DELETE FROM library_files WHERE workspace_id = queued.workspace_id AND name = queued.object_key;
            RETURN true;
        END $$;

        -- The search index belongs to the replaced PDF. Finished jobs go too, so that the same PDF can return later.
        CREATE FUNCTION forget_paper_index() RETURNS trigger {HEAD}
        BEGIN
            DELETE FROM paper_indexes WHERE workspace_id = NEW.workspace_id AND paper_id = NEW.id
                AND pdf IS DISTINCT FROM NEW.pdf;
            DELETE FROM background_jobs WHERE workspace_id = NEW.workspace_id AND kind = 'index_paper'
                AND object_key = NEW.id::text AND state <> 'running';
            RETURN NULL;
        END $$;
        CREATE TRIGGER replaced_pdf_index AFTER UPDATE OF pdf ON library_papers
            FOR EACH ROW WHEN (OLD.pdf IS NOT NULL AND OLD.pdf IS DISTINCT FROM NEW.pdf)
            EXECUTE FUNCTION forget_paper_index();

        -- "seen" holds the values the person had before typing. An edit of another field is not a conflict.
        CREATE FUNCTION edit_library_paper(team uuid, article bigint, expected integer, changes jsonb, seen jsonb)
        RETURNS integer {HEAD}
        DECLARE paper library_papers%ROWTYPE;
        DECLARE present jsonb;
        BEGIN
            PERFORM lock_team_writer(team);
            SELECT * INTO paper FROM library_papers WHERE workspace_id = team AND id = article;
            IF NOT FOUND THEN RAISE SQLSTATE 'P0002' USING MESSAGE = 'Article not found'; END IF;
            IF EXISTS (SELECT 1 FROM jsonb_object_keys(changes) k WHERE k NOT IN ('title', 'authors', 'year', 'note',
                       'abstract', 'source_url', 'notion_url', 'status', 'needs_viz')) THEN
                RAISE SQLSTATE 'RS400' USING MESSAGE = 'Unknown article field';
            END IF;
            present := paper.metadata || jsonb_build_object('title', paper.title);
            IF present @> changes THEN RETURN paper.metadata_revision; END IF;
            IF expected IS NOT NULL AND paper.metadata_revision <> expected AND (seen IS NULL OR EXISTS (
                SELECT 1 FROM jsonb_each_text(changes) c
                    WHERE coalesce(present->>c.key, '') NOT IN (coalesce(seen->>c.key, ''), coalesce(c.value, ''))
            )) THEN
                RAISE SQLSTATE 'RS409' USING MESSAGE = 'Someone else changed this article meanwhile';
            END IF;
            UPDATE library_papers SET title = coalesce(changes->>'title', title),
                metadata = metadata || (changes - 'title'), metadata_revision = metadata_revision + 1
                WHERE workspace_id = team AND id = article RETURNING metadata_revision INTO paper.metadata_revision;
            INSERT INTO team_audit (workspace_id, actor, action)
                VALUES (team, current_setting('blacklodge.user_id'), 'edited library article');
            RETURN paper.metadata_revision;
        END $$;

        CREATE FUNCTION delete_library_papers(team uuid, articles bigint[]) RETURNS void {HEAD}
        DECLARE removed integer;
        BEGIN
            PERFORM lock_team_writer(team);
            DELETE FROM library_papers WHERE workspace_id = team AND id = ANY(articles);
            GET DIAGNOSTICS removed = ROW_COUNT;
            IF removed <> cardinality(articles) THEN
                RAISE SQLSTATE 'P0002' USING MESSAGE = 'Article not found';
            END IF;
            INSERT INTO team_audit (workspace_id, actor, action)
                SELECT team, current_setting('blacklodge.user_id'), 'deleted library article' FROM unnest(articles);
        END $$;

        CREATE FUNCTION place_library_papers(team uuid, articles bigint[], section bigint) RETURNS void {HEAD}
        BEGIN
            PERFORM lock_team_writer(team);
            IF (SELECT count(*) FROM library_papers WHERE workspace_id = team AND id = ANY(articles)) <> cardinality(articles) THEN
                RAISE SQLSTATE 'P0002' USING MESSAGE = 'Article not found';
            END IF;
            IF section IS NOT NULL AND NOT EXISTS (
                SELECT 1 FROM library_groups WHERE workspace_id = team AND id = section
            ) THEN RAISE SQLSTATE 'P0002' USING MESSAGE = 'Library section not found'; END IF;
            UPDATE library_papers SET group_id = section, metadata_revision = metadata_revision + 1
                WHERE workspace_id = team AND id = ANY(articles) AND group_id IS DISTINCT FROM section;
            INSERT INTO team_audit (workspace_id, actor, action)
                VALUES (team, current_setting('blacklodge.user_id'), 'moved library articles');
        END $$;

        CREATE FUNCTION create_library_section(team uuid, label text) RETURNS bigint {HEAD}
        DECLARE section bigint;
        BEGIN
            PERFORM lock_team_writer(team);
            IF (SELECT count(*) FROM library_groups WHERE workspace_id = team) >= 60 THEN
                RAISE SQLSTATE 'RS409' USING MESSAGE = 'Too many sections';
            END IF;
            section := next_team_id(team, 'library_groups');
            INSERT INTO library_groups VALUES (team, section, label,
                (SELECT coalesce(max(pos), 0) + 1 FROM library_groups WHERE workspace_id = team),
                floor(extract(epoch FROM clock_timestamp()) * 1000));
            INSERT INTO team_audit (workspace_id, actor, action)
                VALUES (team, current_setting('blacklodge.user_id'), 'created library section');
            RETURN section;
        END $$;

        CREATE FUNCTION edit_library_section(team uuid, section bigint, label text, place integer) RETURNS void {HEAD}
        BEGIN
            PERFORM lock_team_writer(team);
            UPDATE library_groups SET name = coalesce(label, name) WHERE workspace_id = team AND id = section;
            IF NOT FOUND THEN RAISE SQLSTATE 'P0002' USING MESSAGE = 'Library section not found'; END IF;
            IF place IS NOT NULL THEN
                UPDATE library_groups g SET pos = o.position FROM (
                    SELECT id, row_number() OVER (ORDER BY spot, NOT moved, pos, id) AS position FROM (
                        SELECT id, pos, id = section AS moved, CASE WHEN id = section THEN place ELSE
                            row_number() OVER (PARTITION BY id = section ORDER BY pos, id) - 1 END AS spot
                        FROM library_groups WHERE workspace_id = team
                    ) numbered
                ) o WHERE g.workspace_id = team AND g.id = o.id;
            END IF;
            INSERT INTO team_audit (workspace_id, actor, action)
                VALUES (team, current_setting('blacklodge.user_id'), 'edited library section');
        END $$;

        CREATE FUNCTION delete_library_section(team uuid, section bigint, with_papers boolean) RETURNS void {HEAD}
        BEGIN
            PERFORM lock_team_writer(team);
            IF with_papers THEN
                DELETE FROM library_papers WHERE workspace_id = team AND group_id = section;
            ELSE
                UPDATE library_papers SET group_id = NULL, metadata_revision = metadata_revision + 1
                    WHERE workspace_id = team AND group_id = section;
            END IF;
            DELETE FROM library_groups WHERE workspace_id = team AND id = section;
            IF NOT FOUND THEN RAISE SQLSTATE 'P0002' USING MESSAGE = 'Library section not found'; END IF;
            INSERT INTO team_audit (workspace_id, actor, action)
                VALUES (team, current_setting('blacklodge.user_id'), 'deleted library section');
        END $$;

        CREATE FUNCTION rename_library_visualization(team uuid, paper bigint, viz bigint, label text) RETURNS void {HEAD}
        BEGIN
            PERFORM lock_team_writer(team);
            UPDATE library_visualizations SET title = label WHERE workspace_id = team AND paper_id = paper AND id = viz;
            IF NOT FOUND THEN RAISE SQLSTATE 'P0002' USING MESSAGE = 'Visualization not found'; END IF;
            INSERT INTO team_audit (workspace_id, actor, action)
                VALUES (team, current_setting('blacklodge.user_id'), 'renamed library visualization');
        END $$;

        CREATE FUNCTION delete_library_visualization(team uuid, paper bigint, viz bigint) RETURNS void {HEAD}
        BEGIN
            PERFORM lock_team_writer(team);
            DELETE FROM library_visualizations WHERE workspace_id = team AND paper_id = paper AND id = viz;
            IF NOT FOUND THEN RAISE SQLSTATE 'P0002' USING MESSAGE = 'Visualization not found'; END IF;
            INSERT INTO team_audit (workspace_id, actor, action)
                VALUES (team, current_setting('blacklodge.user_id'), 'deleted library visualization');
        END $$;

        CREATE FUNCTION restore_library_visualization(team uuid, paper bigint, viz bigint, expected bigint, version bigint)
        RETURNS bigint {HEAD}
        DECLARE source record;
        BEGIN
            PERFORM lock_team_writer(team);
            SELECT f.name, l.size INTO source FROM library_visualization_files f
                JOIN library_files l ON l.workspace_id = f.workspace_id AND l.name = f.name
                WHERE f.workspace_id = team AND f.visualization_id = viz AND f.revision = version;
            IF NOT FOUND THEN RAISE SQLSTATE 'P0002' USING MESSAGE = 'Version not found'; END IF;
            RETURN revise_library_visualization(team, paper, viz, expected, source.name, source.size,
                                                'restored version ' || version);
        END $$;

        REVOKE ALL ON FUNCTION queue_unused_file(), forget_library_file(bigint), forget_paper_index(),
            edit_library_paper(uuid,bigint,integer,jsonb,jsonb), delete_library_papers(uuid,bigint[]),
            place_library_papers(uuid,bigint[],bigint), create_library_section(uuid,text),
            edit_library_section(uuid,bigint,text,integer), delete_library_section(uuid,bigint,boolean),
            rename_library_visualization(uuid,bigint,bigint,text), delete_library_visualization(uuid,bigint,bigint),
            restore_library_visualization(uuid,bigint,bigint,bigint,bigint) FROM PUBLIC;
    """)
    for change in CHANGES:
        patch_function(*change)


def downgrade():
    patch_function("attach_library_pdf(uuid,bigint,text,bigint)", CHANGES[1][2], CHANGES[1][1])
    guard = "            INSERT INTO library_files VALUES (team, file_name, file_size)\n"
    patch_function("attach_library_pdf(uuid,bigint,text,bigint)", guard, CHANGES[0][1] + guard)
    for signature, before, after in CHANGES[2:]:
        patch_function(signature, after, before)
    op.execute("""
        DROP FUNCTION restore_library_visualization(uuid,bigint,bigint,bigint,bigint),
            delete_library_visualization(uuid,bigint,bigint), rename_library_visualization(uuid,bigint,bigint,text),
            delete_library_section(uuid,bigint,boolean), edit_library_section(uuid,bigint,text,integer),
            create_library_section(uuid,text), place_library_papers(uuid,bigint[],bigint),
            delete_library_papers(uuid,bigint[]), edit_library_paper(uuid,bigint,integer,jsonb,jsonb),
            forget_library_file(bigint);
        DROP FUNCTION forget_paper_index(), queue_unused_file() CASCADE;
        DELETE FROM background_jobs WHERE kind = 'remove_file';
    """)
