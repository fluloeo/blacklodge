"""Every team connects its own Notion: connections, their sealed keys, and the pages that the team has opened.

Nobody reads these tables directly. The functions below check who asks; the keys are sealed by the site before they come here."""

from alembic import op

revision = "0052"
down_revision = "0051"


def upgrade():
    op.execute("""
        CREATE TABLE notion_connections (
            id uuid PRIMARY KEY,
            workspace_id uuid NOT NULL REFERENCES workspaces ON DELETE CASCADE,
            kind text NOT NULL CHECK (kind IN ('server', 'key', 'oauth')),
            name text NOT NULL CHECK (length(name) BETWEEN 1 AND 200),
            bot_id text CHECK (length(bot_id) <= 64),
            notion_workspace text CHECK (length(notion_workspace) <= 64),
            generation integer NOT NULL DEFAULT 1,   -- raised when something is closed: earlier copies are not shown any more
            revision integer NOT NULL DEFAULT 1,     -- raised by every choice of pages
            show_new boolean NOT NULL DEFAULT false,
            connected_by text,
            connected_at bigint NOT NULL,
            UNIQUE (workspace_id, bot_id)
        );
        CREATE UNIQUE INDEX one_server_notion ON notion_connections (workspace_id) WHERE kind = 'server';
        CREATE TABLE notion_secrets (
            connection_id uuid PRIMARY KEY REFERENCES notion_connections ON DELETE CASCADE,
            sealed bytea NOT NULL CHECK (octet_length(sealed) <= 8000)
        );
        -- A person who has gone to Notion to agree. Only a digest of the mark is kept.
        CREATE TABLE notion_oauth_states (
            digest text PRIMARY KEY CHECK (length(digest) = 64),
            workspace_id uuid NOT NULL REFERENCES workspaces ON DELETE CASCADE,
            user_id text NOT NULL,
            expires_at timestamptz NOT NULL DEFAULT now() + interval '10 minutes'
        );
        CREATE TABLE notion_pages (
            connection_id uuid NOT NULL REFERENCES notion_connections ON DELETE CASCADE,
            page_id uuid NOT NULL,
            title text NOT NULL CHECK (length(title) <= 300),
            is_table boolean NOT NULL,
            shown boolean NOT NULL,
            read_only boolean NOT NULL,
            top boolean NOT NULL,                    -- a tab of its own: nothing above it is shown
            PRIMARY KEY (connection_id, page_id)
        );
        ALTER TABLE notion_connections ENABLE ROW LEVEL SECURITY;
        ALTER TABLE notion_secrets ENABLE ROW LEVEL SECURITY;
        ALTER TABLE notion_pages ENABLE ROW LEVEL SECURITY;
        ALTER TABLE notion_oauth_states ENABLE ROW LEVEL SECURITY;

        -- An agent that edits Notion must not open closed pages to itself, so this is a right of its own.
        ALTER TABLE mcp_grants ADD COLUMN can_choose_notion boolean NOT NULL DEFAULT false;
        CREATE FUNCTION agent_chooses_notion(grant_id uuid) RETURNS boolean
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
            SELECT coalesce((SELECT g.can_choose_notion FROM mcp_grants g WHERE g.id = grant_id), false)
        $$;
        CREATE FUNCTION let_agent_choose_notion(team uuid, grant_id uuid, allow boolean) RETURNS void
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
        DECLARE actor text := nullif(current_setting('blacklodge.user_id', true), ''); known mcp_grants;
        BEGIN
            SELECT g.* INTO known FROM mcp_grants g JOIN memberships m ON m.workspace_id = g.workspace_id AND m.user_id = actor AND m.active
                WHERE g.workspace_id = team AND g.id = grant_id AND g.revoked_at IS NULL AND (g.user_id = actor OR m.role IN ('owner', 'admin')) FOR UPDATE OF g;
            IF NOT FOUND THEN RAISE SQLSTATE 'P0002' USING MESSAGE = 'MCP grant not found'; END IF;
            IF allow AND NOT known.can_choose_notion AND known.user_id <> actor THEN
                RAISE insufficient_privilege USING MESSAGE = 'Only the person who connected this agent can give it more rights';
            END IF;
            UPDATE mcp_grants SET can_choose_notion = allow WHERE id = grant_id;
        END $$;

        CREATE FUNCTION notion_manager(team uuid, owner_only boolean) RETURNS text
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
        DECLARE actor text := nullif(current_setting('blacklodge.user_id', true), ''); found_role text;
        BEGIN
            SELECT m.role INTO found_role FROM memberships m JOIN workspaces w ON w.id = m.workspace_id
                WHERE m.workspace_id = team AND m.user_id = actor AND m.active AND w.closed_at IS NULL;
            IF NOT FOUND THEN RAISE SQLSTATE 'P0002' USING MESSAGE = 'Workspace not found'; END IF;
            IF nullif(current_setting('blacklodge.mcp_grant_id', true), '') IS NOT NULL AND (owner_only OR NOT EXISTS (
                SELECT 1 FROM mcp_grants g WHERE g.id::text = current_setting('blacklodge.mcp_grant_id', true) AND g.workspace_id = team
                    AND g.user_id = actor AND g.can_choose_notion AND g.revoked_at IS NULL AND g.paused_at IS NULL)) THEN
                RAISE insufficient_privilege USING MESSAGE = 'An agent cannot do this. The owner of the team does it on the site';
            END IF;
            IF found_role <> 'owner' AND (owner_only OR found_role <> 'admin') THEN
                RAISE insufficient_privilege USING MESSAGE = CASE WHEN owner_only THEN 'Only the owner can connect Notion'
                    ELSE 'Only the owner and admins can choose Notion pages' END;
            END IF;
            RETURN actor;
        END $$;

        -- For the site itself: what a team has connected. It is also read in the background, when nobody is signed in.
        CREATE FUNCTION notion_sources(team uuid) RETURNS TABLE (id uuid, kind text, name text, bot_id text, generation integer,
            revision integer, show_new boolean, connected_by text, connected_at bigint, sealed bytea, pages jsonb)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
            SELECT c.id, c.kind, c.name, c.bot_id, c.generation, c.revision, c.show_new,
                (SELECT coalesce(m.name, m.user_id) FROM memberships m WHERE m.workspace_id = team AND m.user_id = c.connected_by), c.connected_at, s.sealed,
                coalesce((SELECT jsonb_agg(jsonb_build_object('id', p.page_id, 'title', p.title, 'table', p.is_table, 'shown', p.shown,
                    'read_only', p.read_only, 'top', p.top) ORDER BY p.title, p.page_id) FROM notion_pages p WHERE p.connection_id = c.id), '[]')
            FROM notion_connections c LEFT JOIN notion_secrets s ON s.connection_id = c.id
            WHERE c.workspace_id = team ORDER BY c.kind <> 'server', c.connected_at, c.id
        $$;

        -- The same Notion integration connected again keeps its pages and gets the new key.
        CREATE FUNCTION connect_notion(team uuid, connection uuid, way text, label text, bot text, key bytea, place text DEFAULT NULL) RETURNS uuid
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
        DECLARE actor text := notion_manager(team, true); known uuid; moment bigint := (extract(epoch FROM clock_timestamp()) * 1000)::bigint;
        BEGIN
            IF way NOT IN ('key', 'oauth') OR bot IS NULL OR key IS NULL THEN
                RAISE invalid_parameter_value USING MESSAGE = 'Unknown kind of connection';
            END IF;
            PERFORM 1 FROM workspaces w WHERE w.id = team FOR UPDATE;
            SELECT c.id INTO known FROM notion_connections c WHERE c.workspace_id = team AND c.bot_id = bot FOR UPDATE;
            -- Notion does not promise the same bot when the same person agrees again.
            IF NOT FOUND AND way = 'oauth' THEN
                SELECT c.id INTO known FROM notion_connections c WHERE c.workspace_id = team AND c.kind = 'oauth' AND c.notion_workspace = place
                    AND c.connected_by = actor ORDER BY c.connected_at DESC LIMIT 1 FOR UPDATE;
            END IF;
            IF FOUND THEN
                UPDATE notion_connections c SET kind = way, bot_id = bot, notion_workspace = place, name = left(label, 200), generation = c.generation + 1,
                    connected_by = actor, connected_at = moment WHERE c.id = known;
            ELSE
                IF (SELECT count(*) FROM notion_connections c WHERE c.workspace_id = team AND c.kind <> 'server') >= 5 THEN
                    RAISE SQLSTATE 'RS409' USING MESSAGE = 'A team can connect up to 5 Notion workspaces';
                END IF;
                known := connection;
                INSERT INTO notion_connections (id, workspace_id, kind, name, bot_id, notion_workspace, connected_by, connected_at)
                    VALUES (known, team, way, left(label, 200), bot, place, actor, moment);
            END IF;
            INSERT INTO notion_secrets VALUES (known, key) ON CONFLICT (connection_id) DO UPDATE SET sealed = excluded.sealed;
            INSERT INTO team_audit (workspace_id, actor, action) VALUES (team, actor, 'connected Notion');
            RETURN known;
        END $$;

        CREATE FUNCTION start_notion_oauth(team uuid, mark text) RETURNS void
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
        DECLARE actor text := notion_manager(team, true);
        BEGIN
            DELETE FROM notion_oauth_states s WHERE s.expires_at < now() OR s.workspace_id = team AND s.user_id = actor;
            INSERT INTO notion_oauth_states (digest, workspace_id, user_id) VALUES (mark, team, actor);
        END $$;
        CREATE FUNCTION take_notion_oauth(mark text) RETURNS uuid
        LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
            DELETE FROM notion_oauth_states s WHERE s.digest = mark AND s.expires_at > now()
                AND s.user_id = nullif(current_setting('blacklodge.user_id', true), '')
                AND nullif(current_setting('blacklodge.mcp_grant_id', true), '') IS NULL RETURNING s.workspace_id
        $$;
        -- Notion gives a new pair of keys. The former one must still be there: nobody has connected it anew meanwhile.
        CREATE FUNCTION renew_notion_key(connection uuid, former bytea, renewed bytea) RETURNS boolean
        LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
            WITH done AS (UPDATE notion_secrets s SET sealed = renewed WHERE s.connection_id = connection AND s.sealed = former RETURNING 1)
            SELECT EXISTS (SELECT 1 FROM done)
        $$;
        CREATE FUNCTION notion_bot_is_used(bot text) RETURNS boolean
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
            SELECT EXISTS (SELECT 1 FROM notion_connections c WHERE c.bot_id = bot)
        $$;

        CREATE FUNCTION disconnect_notion(team uuid, connection uuid) RETURNS void
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
        DECLARE actor text := notion_manager(team, true);
        BEGIN
            DELETE FROM notion_connections c WHERE c.workspace_id = team AND c.id = connection AND c.kind <> 'server';
            IF NOT FOUND THEN RAISE SQLSTATE 'P0002' USING MESSAGE = 'This Notion is not connected'; END IF;
            INSERT INTO team_audit (workspace_id, actor, action) VALUES (team, actor, 'disconnected Notion');
        END $$;

        -- seen: the revision that the person had on the screen. from_server: this is the Notion from the settings of the site,
        -- which has no record until somebody chooses its pages.
        CREATE FUNCTION choose_notion_pages(team uuid, connection uuid, seen integer, new_shown boolean, chosen jsonb, from_server text)
        RETURNS integer
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
        DECLARE actor text := notion_manager(team, false); held notion_connections; closes boolean;
        BEGIN
            IF jsonb_typeof(chosen) <> 'array' OR jsonb_array_length(chosen) > 3000 THEN
                RAISE invalid_parameter_value USING MESSAGE = 'Too many pages';
            END IF;
            PERFORM 1 FROM workspaces w WHERE w.id = team FOR UPDATE;
            IF from_server IS NOT NULL THEN
                INSERT INTO notion_connections (id, workspace_id, kind, name, show_new, revision, connected_at)
                    VALUES (connection, team, 'server', left(from_server, 200), true, 0, 0) ON CONFLICT DO NOTHING;
            END IF;
            SELECT * INTO held FROM notion_connections c WHERE c.workspace_id = team AND c.id = connection FOR UPDATE;
            IF NOT FOUND THEN RAISE SQLSTATE 'P0002' USING MESSAGE = 'This Notion is not connected'; END IF;
            IF held.revision <> seen THEN
                RAISE SQLSTATE 'RS409' USING MESSAGE = 'Someone else has just changed the pages. Open the window again';
            END IF;
            CREATE TEMP TABLE choice ON COMMIT DROP AS SELECT DISTINCT ON (x.id) x.* FROM
                jsonb_to_recordset(chosen) AS x (id uuid, title text, "table" boolean, shown boolean, read_only boolean, top boolean);
            closes := held.show_new AND NOT new_shown
                OR EXISTS (SELECT 1 FROM choice n WHERE NOT n.shown AND NOT EXISTS (
                    SELECT 1 FROM notion_pages p WHERE p.connection_id = connection AND p.page_id = n.id AND NOT p.shown))
                OR EXISTS (SELECT 1 FROM notion_pages p WHERE p.connection_id = connection AND p.shown AND NOT EXISTS (
                    SELECT 1 FROM choice n WHERE n.id = p.page_id AND n.shown));
            DELETE FROM notion_pages p WHERE p.connection_id = connection;
            INSERT INTO notion_pages SELECT connection, n.id, left(coalesce(n.title, ''), 300), coalesce(n."table", false), n.shown,
                coalesce(n.read_only, false), coalesce(n.top, false) AND n.shown FROM choice n;
            DROP TABLE choice;
            UPDATE notion_connections c SET show_new = new_shown, revision = c.revision + 1,
                generation = c.generation + closes::integer WHERE c.id = connection;
            INSERT INTO team_audit (workspace_id, actor, action) VALUES (team, actor, 'chose Notion pages');
            RETURN held.revision + 1;
        END $$;
        REVOKE ALL ON FUNCTION notion_manager(uuid,boolean), notion_sources(uuid), connect_notion(uuid,uuid,text,text,text,bytea,text),
            start_notion_oauth(uuid,text), take_notion_oauth(text), renew_notion_key(uuid,bytea,bytea), notion_bot_is_used(text),
            disconnect_notion(uuid,uuid), choose_notion_pages(uuid,uuid,integer,boolean,jsonb,text), agent_chooses_notion(uuid),
            let_agent_choose_notion(uuid,uuid,boolean) FROM PUBLIC
    """)


def downgrade():
    op.execute("""
        DROP FUNCTION choose_notion_pages(uuid,uuid,integer,boolean,jsonb,text), disconnect_notion(uuid,uuid),
            start_notion_oauth(uuid,text), take_notion_oauth(text), renew_notion_key(uuid,bytea,bytea), notion_bot_is_used(text),
            connect_notion(uuid,uuid,text,text,text,bytea,text), notion_sources(uuid), notion_manager(uuid,boolean),
            let_agent_choose_notion(uuid,uuid,boolean), agent_chooses_notion(uuid);
        ALTER TABLE mcp_grants DROP COLUMN can_choose_notion;
        DROP TABLE notion_oauth_states, notion_pages, notion_secrets, notion_connections
    """)
