"""Agents can be managed: when they came and were last here, other rights or a new name later, a pause instead of the end."""

from alembic import op

revision = "0039"
down_revision = "0038"

HEAD = "LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$"

FORMER_LIST = """CREATE OR REPLACE FUNCTION public.list_mcp_grants(team uuid)
 RETURNS TABLE(id uuid, user_id text, name text, label text, expires_at timestamp with time zone, can_update_tasks boolean, can_edit_library boolean, can_edit_notion boolean, can_edit_meetings boolean, can_delete boolean, tool_set smallint)
 LANGUAGE sql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'public', 'pg_temp'
AS $function$
            SELECT g.id, g.user_id, coalesce(o.name, g.user_id), g.label, g.expires_at, g.can_update_tasks,
                   g.can_edit_library, g.can_edit_notion, g.can_edit_meetings, g.can_delete, g.tool_set
                FROM mcp_grants g JOIN memberships m ON m.workspace_id = g.workspace_id
                JOIN memberships o ON o.workspace_id = g.workspace_id AND o.user_id = g.user_id
                WHERE g.workspace_id = team AND m.user_id = current_setting('blacklodge.user_id', true) AND m.active
                    AND (g.user_id = m.user_id OR m.role IN ('owner', 'admin'))
                    AND g.revoked_at IS NULL AND (g.expires_at IS NULL OR g.expires_at > now())
                ORDER BY g.label, g.id
        $function$"""

FORMER_VERIFY = """CREATE OR REPLACE FUNCTION public.verify_mcp_grant(team uuid, digest text)
 RETURNS TABLE(id uuid, user_id text, name text, can_update_tasks boolean, can_edit_library boolean, can_edit_notion boolean, can_edit_meetings boolean, can_delete boolean, tool_set smallint)
 LANGUAGE sql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'public', 'pg_temp'
AS $function$
            SELECT g.id, g.user_id, coalesce(m.name, g.user_id), g.can_update_tasks, g.can_edit_library, g.can_edit_notion,
                   g.can_edit_meetings, g.can_delete, g.tool_set
                FROM mcp_grants g JOIN memberships m USING (workspace_id, user_id)
                WHERE g.workspace_id = team AND g.token_hash = digest AND g.revoked_at IS NULL
                    AND (g.expires_at IS NULL OR g.expires_at > now()) AND m.active
        $function$"""

LIST = """
    CREATE FUNCTION list_mcp_grants(team uuid) RETURNS TABLE (id uuid, user_id text, name text, label text, expires_at timestamptz,
        can_update_tasks boolean, can_edit_library boolean, can_edit_notion boolean, can_edit_meetings boolean, can_delete boolean, tool_set smallint, mine boolean, created_at timestamptz, last_used_at timestamptz, paused boolean)
    LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
        SELECT g.id, g.user_id, coalesce(o.name, g.user_id), g.label, g.expires_at, g.can_update_tasks,
               g.can_edit_library, g.can_edit_notion, g.can_edit_meetings, g.can_delete, g.tool_set,
               g.user_id = m.user_id, g.created_at, g.last_used_at, g.paused_at IS NOT NULL
            FROM mcp_grants g JOIN memberships m ON m.workspace_id = g.workspace_id
            JOIN memberships o ON o.workspace_id = g.workspace_id AND o.user_id = g.user_id
            WHERE g.workspace_id = team AND m.user_id = current_setting('blacklodge.user_id', true) AND m.active
                AND (g.user_id = m.user_id OR m.role IN ('owner', 'admin'))
                AND g.revoked_at IS NULL AND (g.expires_at IS NULL OR g.expires_at > now())
            ORDER BY coalesce(o.name, g.user_id), g.label, g.id
    $$;
"""

VERIFY = f"""
    CREATE OR REPLACE FUNCTION verify_mcp_grant(team uuid, digest text) RETURNS TABLE (id uuid, user_id text, name text,
        can_update_tasks boolean, can_edit_library boolean, can_edit_notion boolean, can_edit_meetings boolean, can_delete boolean, tool_set smallint)
    {HEAD}
    BEGIN
        -- Once a minute is enough to know when an agent was here.
        UPDATE mcp_grants g SET last_used_at = now() WHERE g.workspace_id = team AND g.token_hash = digest AND g.revoked_at IS NULL
            AND g.paused_at IS NULL AND (g.last_used_at IS NULL OR g.last_used_at < now() - interval '1 minute');
        RETURN QUERY SELECT g.id, g.user_id, coalesce(m.name, g.user_id), g.can_update_tasks, g.can_edit_library, g.can_edit_notion,
                g.can_edit_meetings, g.can_delete, g.tool_set
            FROM mcp_grants g JOIN memberships m ON m.workspace_id = g.workspace_id AND m.user_id = g.user_id
            WHERE g.workspace_id = team AND g.token_hash = digest AND g.revoked_at IS NULL AND g.paused_at IS NULL
                AND (g.expires_at IS NULL OR g.expires_at > now()) AND m.active;
    END $$;
"""

CHANGE = f"""
    CREATE FUNCTION change_mcp_grant(team uuid, grant_id uuid, client_label text, task_write boolean, library_write boolean,
        notion_write boolean, meeting_write boolean, deletion boolean, pause boolean) RETURNS void
    {HEAD}
    DECLARE actor text := current_setting('blacklodge.user_id', true);
    DECLARE known mcp_grants%ROWTYPE;
    BEGIN
        PERFORM lock_team_writer(team);
        SELECT g.* INTO known FROM mcp_grants g JOIN memberships m ON m.workspace_id = g.workspace_id AND m.user_id = actor AND m.active
            WHERE g.workspace_id = team AND g.id = grant_id AND g.revoked_at IS NULL AND (g.user_id = actor OR m.role IN ('owner', 'admin'));
        IF NOT FOUND THEN RAISE SQLSTATE 'P0002' USING MESSAGE = 'MCP grant not found'; END IF;
        -- An agent acts in the name of the person who connected it, so only that person gives it more.
        IF known.user_id <> actor AND (task_write AND NOT known.can_update_tasks OR library_write AND NOT known.can_edit_library
            OR notion_write AND NOT known.can_edit_notion OR meeting_write AND NOT known.can_edit_meetings OR deletion AND NOT known.can_delete) THEN
            RAISE insufficient_privilege USING MESSAGE = 'Only the person who connected this agent can give it more rights';
        END IF;
        UPDATE mcp_grants SET label = client_label, can_update_tasks = task_write, can_edit_library = library_write,
                can_edit_notion = notion_write, can_edit_meetings = meeting_write, can_delete = deletion,
                paused_at = CASE WHEN pause THEN coalesce(paused_at, now()) END
            WHERE id = grant_id;
        INSERT INTO team_audit (workspace_id, actor, action) VALUES (team, actor, CASE
            WHEN pause AND known.paused_at IS NULL THEN 'paused' WHEN NOT pause AND known.paused_at IS NOT NULL THEN 'resumed'
            ELSE 'changed' END || ' MCP grant (' || grant_id || ')');
    END $$;
"""


def run(statement):
    op.get_bind().exec_driver_sql(statement.replace("%", "%%"))


def upgrade():
    # The date of older ones is not known.
    run("""ALTER TABLE mcp_grants ADD COLUMN created_at timestamptz, ADD COLUMN last_used_at timestamptz, ADD COLUMN paused_at timestamptz;
           ALTER TABLE mcp_grants ALTER COLUMN created_at SET DEFAULT now();
           DROP FUNCTION list_mcp_grants(uuid);""")
    for statement in (LIST, VERIFY, CHANGE):
        run(statement)
    run("""REVOKE ALL ON FUNCTION list_mcp_grants(uuid),
               change_mcp_grant(uuid,uuid,text,boolean,boolean,boolean,boolean,boolean,boolean) FROM PUBLIC""")


def downgrade():
    run("""DROP FUNCTION change_mcp_grant(uuid,uuid,text,boolean,boolean,boolean,boolean,boolean,boolean), list_mcp_grants(uuid);
           ALTER TABLE mcp_grants DROP COLUMN created_at, DROP COLUMN last_used_at, DROP COLUMN paused_at;""")
    run(FORMER_LIST)
    run(FORMER_VERIFY)
    run("REVOKE ALL ON FUNCTION list_mcp_grants(uuid) FROM PUBLIC")
