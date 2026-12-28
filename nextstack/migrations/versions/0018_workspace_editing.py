"""Versioned manual Roadmap edits and library section moves."""

from alembic import op

revision = "0018"
down_revision = "0017"


def upgrade():
    op.execute("""
        CREATE SEQUENCE roadmap_stage_revision;
        ALTER TABLE roadmap_stages ADD COLUMN revision bigint NOT NULL DEFAULT nextval('roadmap_stage_revision');
        ALTER TABLE roadmap_stages ADD COLUMN request_id uuid;
        CREATE UNIQUE INDEX roadmap_create_request ON roadmap_stages (workspace_id, request_id) WHERE request_id IS NOT NULL;
        CREATE FUNCTION bump_roadmap_stage_revision() RETURNS trigger
        LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $$
        BEGIN
            NEW.revision := nextval('roadmap_stage_revision');
            RETURN NEW;
        END $$;
        CREATE TRIGGER roadmap_stage_revision BEFORE UPDATE ON roadmap_stages
            FOR EACH ROW EXECUTE FUNCTION bump_roadmap_stage_revision();

        CREATE FUNCTION create_roadmap_stage(team uuid, request_key uuid, label text, state text, timeframe text, description text)
        RETURNS bigint LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
        DECLARE existing roadmap_stages%ROWTYPE;
        DECLARE item bigint;
        DECLARE position integer;
        DECLARE stamp bigint := floor(extract(epoch FROM clock_timestamp()) * 1000);
        BEGIN
            PERFORM lock_team_writer(team);
            SELECT * INTO existing FROM roadmap_stages WHERE workspace_id = team AND request_id = request_key;
            IF FOUND THEN
                IF (existing.title, existing.status, existing.period, existing.note) IS DISTINCT FROM
                   (label, state, timeframe, description) THEN
                    RAISE SQLSTATE 'RS409' USING MESSAGE = 'This request ID was already used';
                END IF;
                RETURN existing.legacy_id;
            END IF;
            SELECT coalesce(max(legacy_id), 0) + 1, coalesce(max(pos) + 1, 0) INTO item, position
                FROM roadmap_stages WHERE workspace_id = team;
            INSERT INTO roadmap_stages (workspace_id, legacy_id, pos, title, status, period, note, created_at, updated_at, request_id)
                VALUES (team, item, position, label, state, timeframe, description, stamp, stamp, request_key);
            INSERT INTO team_audit (workspace_id, actor, action)
                VALUES (team, current_setting('blacklodge.user_id', true), 'created Roadmap stage');
            RETURN item;
        END $$;

        CREATE FUNCTION change_roadmap_stage(team uuid, stage bigint, expected bigint, operation text,
                                            label text, state text, timeframe text, description text)
        RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
        DECLARE current_stage roadmap_stages%ROWTYPE;
        DECLARE neighbor roadmap_stages%ROWTYPE;
        DECLARE stamp bigint := floor(extract(epoch FROM clock_timestamp()) * 1000);
        BEGIN
            PERFORM lock_team_writer(team);
            SELECT * INTO current_stage FROM roadmap_stages WHERE workspace_id = team AND legacy_id = stage;
            IF NOT FOUND THEN
                RAISE SQLSTATE 'P0002' USING MESSAGE = 'Roadmap stage not found';
            END IF;
            IF current_stage.revision <> expected THEN
                RAISE SQLSTATE 'RS409' USING MESSAGE = 'Stage changed. Reopen it before editing.';
            END IF;
            CASE operation
                WHEN 'edit' THEN
                    UPDATE roadmap_stages SET title = label, status = state, period = timeframe, note = description,
                        updated_at = stamp WHERE workspace_id = team AND legacy_id = stage;
                WHEN 'delete' THEN
                    DELETE FROM roadmap_stages WHERE workspace_id = team AND legacy_id = stage;
                WHEN 'earlier', 'later' THEN
                    IF operation = 'earlier' THEN
                        SELECT * INTO neighbor FROM roadmap_stages WHERE workspace_id = team
                            AND (pos, legacy_id) < (current_stage.pos, stage) ORDER BY pos DESC, legacy_id DESC LIMIT 1;
                    ELSE
                        SELECT * INTO neighbor FROM roadmap_stages WHERE workspace_id = team
                            AND (pos, legacy_id) > (current_stage.pos, stage) ORDER BY pos, legacy_id LIMIT 1;
                    END IF;
                    IF neighbor.legacy_id IS NULL THEN
                        RAISE SQLSTATE 'RS409' USING MESSAGE = 'The stage is already at the end of the Roadmap';
                    END IF;
                    -- Imported positions may tie. Give the current ordering unique positions before swapping.
                    IF EXISTS (SELECT 1 FROM roadmap_stages WHERE workspace_id = team GROUP BY pos HAVING count(*) > 1) THEN
                        WITH order_now AS (
                            SELECT legacy_id, row_number() OVER (ORDER BY pos, legacy_id) AS position
                            FROM roadmap_stages WHERE workspace_id = team
                        )
                        UPDATE roadmap_stages s SET pos = order_now.position FROM order_now
                            WHERE s.workspace_id = team AND s.legacy_id = order_now.legacy_id;
                        SELECT pos INTO current_stage.pos FROM roadmap_stages WHERE workspace_id = team AND legacy_id = stage;
                        SELECT pos INTO neighbor.pos FROM roadmap_stages WHERE workspace_id = team AND legacy_id = neighbor.legacy_id;
                    END IF;
                    UPDATE roadmap_stages SET pos = CASE WHEN legacy_id = stage THEN neighbor.pos ELSE current_stage.pos END,
                        updated_at = stamp WHERE workspace_id = team AND legacy_id IN (stage, neighbor.legacy_id);
                ELSE
                    RAISE SQLSTATE '22023' USING MESSAGE = 'Invalid Roadmap operation';
            END CASE;
            INSERT INTO team_audit (workspace_id, actor, action)
                VALUES (team, current_setting('blacklodge.user_id', true),
                        CASE operation WHEN 'delete' THEN 'deleted Roadmap stage'
                        WHEN 'edit' THEN 'edited Roadmap stage' ELSE 'reordered Roadmap stages' END);
        END $$;

        CREATE FUNCTION move_library_paper(team uuid, article bigint, expected integer, section bigint)
        RETURNS integer LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
        DECLARE paper library_papers%ROWTYPE;
        BEGIN
            PERFORM lock_team_writer(team);
            SELECT * INTO paper FROM library_papers WHERE workspace_id = team AND id = article;
            IF NOT FOUND THEN
                RAISE SQLSTATE 'P0002' USING MESSAGE = 'Article not found';
            END IF;
            IF paper.group_id IS NOT DISTINCT FROM section THEN
                RETURN paper.metadata_revision;
            END IF;
            IF paper.metadata_revision <> expected THEN
                RAISE SQLSTATE 'RS409' USING MESSAGE = 'Article changed. Read it again before moving.';
            END IF;
            IF section IS NOT NULL AND NOT EXISTS (
                SELECT 1 FROM library_groups WHERE workspace_id = team AND id = section
            ) THEN
                RAISE SQLSTATE 'P0002' USING MESSAGE = 'Library section not found';
            END IF;
            UPDATE library_papers SET group_id = section, metadata_revision = metadata_revision + 1
                WHERE workspace_id = team AND id = article RETURNING metadata_revision INTO paper.metadata_revision;
            INSERT INTO team_audit (workspace_id, actor, action)
                VALUES (team, current_setting('blacklodge.user_id', true), 'moved library article');
            RETURN paper.metadata_revision;
        END $$;
        REVOKE ALL ON FUNCTION bump_roadmap_stage_revision(), create_roadmap_stage(uuid,uuid,text,text,text,text),
            change_roadmap_stage(uuid,bigint,bigint,text,text,text,text,text), move_library_paper(uuid,bigint,integer,bigint) FROM PUBLIC;
    """)


def downgrade():
    op.execute("""
        DROP FUNCTION move_library_paper(uuid,bigint,integer,bigint);
        DROP FUNCTION change_roadmap_stage(uuid,bigint,bigint,text,text,text,text,text);
        DROP FUNCTION create_roadmap_stage(uuid,uuid,text,text,text,text);
        DROP TRIGGER roadmap_stage_revision ON roadmap_stages;
        DROP FUNCTION bump_roadmap_stage_revision();
        ALTER TABLE roadmap_stages DROP COLUMN revision, DROP COLUMN request_id;
        DROP SEQUENCE roadmap_stage_revision;
    """)
