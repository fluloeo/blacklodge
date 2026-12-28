"""The log can be read day by day, for one person too. A visit of a person counts once a day. All records stay."""

from alembic import op

revision = "0040"
down_revision = "0039"

COLUMNS = """RETURNS TABLE (id bigint, actor text, subject text, action text,
        happened_at timestamptz, task_id uuid, task_done boolean)"""
HEAD = "LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$"
SELECT = """SELECT a.id, coalesce(u.name, a.actor), coalesce(t.name, a.subject),
                       a.action, a.happened_at, a.task_id, a.task_done
                FROM team_audit a
                LEFT JOIN memberships u ON u.workspace_id = team AND u.user_id = a.actor
                LEFT JOIN memberships t ON t.workspace_id = team AND t.user_id = a.subject
                WHERE a.workspace_id = team"""

FORMER = f"""
    CREATE FUNCTION team_events(team uuid) {COLUMNS}
    {HEAD}
        BEGIN
            PERFORM team_admin(team);
            RETURN QUERY
                {SELECT} ORDER BY a.id DESC LIMIT 100;
        END $$;
"""

# Without a day: the latest records. The visits are looked up in the index team_audit_actor.
EVENTS = f"""
    CREATE FUNCTION team_events(team uuid, day date DEFAULT NULL, zone text DEFAULT 'UTC', person text DEFAULT NULL) {COLUMNS}
    {HEAD}
        BEGIN
            PERFORM team_admin(team);
            RETURN QUERY
                {SELECT}
                    AND (day IS NULL OR a.happened_at >= day::timestamp AT TIME ZONE zone
                         AND a.happened_at < (day + 1)::timestamp AT TIME ZONE zone)
                    AND (person IS NULL OR a.actor = person OR a.subject = person)
                    AND (a.action <> 'opened workspace' OR NOT EXISTS (
                        SELECT FROM team_audit v WHERE v.workspace_id = team AND v.actor = a.actor AND v.id > a.id
                            AND v.action = 'opened workspace'
                            AND (v.happened_at AT TIME ZONE zone)::date = (a.happened_at AT TIME ZONE zone)::date))
                ORDER BY a.id DESC LIMIT CASE WHEN day IS NULL THEN 100 ELSE 1000 END;
        END $$;
"""

DAYS = f"""
    CREATE FUNCTION team_event_days(team uuid, zone text, person text, before date) RETURNS TABLE (day date, records bigint)
    {HEAD}
        BEGIN
            PERFORM team_admin(team);
            RETURN QUERY
                SELECT made.day, count(*) FILTER (WHERE made.action <> 'opened workspace')
                    + count(DISTINCT made.actor) FILTER (WHERE made.action = 'opened workspace')
                FROM (SELECT (a.happened_at AT TIME ZONE zone)::date AS day, a.action, a.actor FROM team_audit a
                    WHERE a.workspace_id = team AND (person IS NULL OR a.actor = person OR a.subject = person)
                        AND (before IS NULL OR a.happened_at < before::timestamp AT TIME ZONE zone)) made
                GROUP BY made.day ORDER BY made.day DESC LIMIT 30;
        END $$;
"""


def run(statement):
    op.get_bind().exec_driver_sql(statement)


def upgrade():
    run("DROP FUNCTION team_events(uuid); CREATE INDEX team_audit_days ON team_audit (workspace_id, happened_at)")
    run(EVENTS)
    run(DAYS)
    run("REVOKE ALL ON FUNCTION team_events(uuid,date,text,text), team_event_days(uuid,text,text,date) FROM PUBLIC")


def downgrade():
    run("""DROP FUNCTION team_events(uuid,date,text,text), team_event_days(uuid,text,text,date);
           DROP INDEX team_audit_days""")
    run(FORMER)
    run("REVOKE ALL ON FUNCTION team_events(uuid) FROM PUBLIC")
