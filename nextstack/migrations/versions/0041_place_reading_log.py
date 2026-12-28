"""Three corrections: a replaced file gives its place back at once, a failed reading of a PDF can be started again,
and a busy day of the log comes in parts."""

from alembic import op

revision = "0041"
down_revision = "0040"

HEAD = "LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$"

# Whole functions. Every mark stands for its former and its new text.
CHANGED = (
    """CREATE OR REPLACE FUNCTION public.attach_library_pdf(team uuid, article bigint, file_name text, file_size bigint)
 RETURNS void
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'public', 'pg_temp'
AS $function$
        DECLARE previous text;
__USED__        BEGIN
            PERFORM lock_team_writer(team);
            SELECT pdf INTO previous FROM library_papers WHERE workspace_id = team AND id = article FOR NO KEY UPDATE;
            IF NOT FOUND THEN RAISE SQLSTATE 'P0002' USING MESSAGE = 'Article not found'; END IF;
            IF file_size <= 0 OR file_size > 104857600 THEN
                RAISE SQLSTATE 'RS413' USING MESSAGE = 'A PDF can be up to 100 MiB';
            END IF;
__BEFORE__            INSERT INTO library_files VALUES (team, file_name, file_size)
                ON CONFLICT (workspace_id, name) DO NOTHING;
            IF NOT EXISTS (
                SELECT 1 FROM library_files WHERE workspace_id = team AND name = file_name AND size = file_size
            ) THEN
                RAISE SQLSTATE 'RS409' USING MESSAGE = 'The stored PDF has a different size';
            END IF;
            IF previous IS DISTINCT FROM file_name THEN
                UPDATE library_papers SET pdf = file_name WHERE workspace_id = team AND id = article;
__AFTER_PDF__                INSERT INTO team_audit (workspace_id, actor, action)
                    VALUES (team, current_setting('blacklodge.user_id'), 'attached library PDF');
            END IF;
        END $function$""",
    """CREATE OR REPLACE FUNCTION public.record_visualization_file(team uuid, viz bigint, next_revision bigint, file_name text, file_size bigint, version_note text)
 RETURNS void
 LANGUAGE plpgsql
 SET search_path TO 'pg_catalog', 'public', 'pg_temp'
AS $function$
        DECLARE actor text := current_setting('blacklodge.user_id', true);
        DECLARE editor text;
__USED__        DECLARE stamp bigint := floor(extract(epoch FROM clock_timestamp()) * 1000);
        BEGIN
            IF file_size <= 0 OR file_size > 104857600 THEN
                RAISE SQLSTATE 'RS413' USING MESSAGE = 'An HTML file can be up to 100 MiB';
            END IF;
            SELECT coalesce(name, actor) INTO editor FROM memberships WHERE workspace_id = team AND user_id = actor;
__BEFORE__            INSERT INTO library_files VALUES (team, file_name, file_size)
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
            DELETE FROM library_visualization_files f WHERE f.workspace_id = team AND f.visualization_id = viz
                AND f.revision IN (SELECT o.revision FROM library_visualization_files o
                    WHERE o.workspace_id = team AND o.visualization_id = viz ORDER BY o.revision DESC OFFSET 31);
__AFTER__            UPDATE library_visualizations SET metadata = metadata || jsonb_build_object('updated_at', stamp)
                WHERE workspace_id = team AND id = viz;
            INSERT INTO team_audit (workspace_id, actor, action)
                VALUES (team, actor, CASE WHEN next_revision = 1 THEN 'created library visualization'
                                          ELSE 'saved library visualization version' END);
        END $function$""",
    """CREATE OR REPLACE FUNCTION public.site_teams()
 RETURNS TABLE(id uuid, name text, created_at timestamp with time zone, closed_at timestamp with time zone, last_activity timestamp with time zone, tasks bigint, papers bigint, bytes numeric, members jsonb, people bigint, max_people integer, max_bytes bigint)
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'public', 'pg_temp'
AS $function$
        BEGIN
            PERFORM require_site_admin();
            RETURN QUERY
                SELECT w.id, w.name, w.created_at, w.closed_at,
                       greatest((SELECT max(a.happened_at) FROM team_audit a WHERE a.workspace_id = w.id),
                                (SELECT max(m.last_visit) FROM memberships m WHERE m.workspace_id = w.id)),
                       (SELECT count(*) FROM tasks t WHERE t.workspace_id = w.id),
                       (SELECT count(*) FROM library_papers p WHERE p.workspace_id = w.id),
                       __BYTES_OF_W__,
                       (SELECT coalesce(jsonb_agg(jsonb_build_object('id', m.user_id, 'name', coalesce(m.name, m.user_id),
                                    'role', m.role, 'active', m.active, 'last_visit', m.last_visit)
                                    ORDER BY m.role = 'owner' DESC, m.role = 'admin' DESC, m.name), '[]')
                        FROM memberships m WHERE m.workspace_id = w.id AND NOT m.placeholder),
                       team_people(w.id), w.max_people, w.max_bytes
                FROM workspaces w ORDER BY lower(w.name), w.id;
        END $function$""",
    """CREATE OR REPLACE FUNCTION public.team_limits(team uuid)
 RETURNS TABLE(people bigint, max_people integer, bytes numeric, max_bytes bigint)
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'public', 'pg_temp'
AS $function$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM memberships m WHERE m.workspace_id = team AND m.active
                           AND m.user_id = current_setting('blacklodge.user_id', true)) THEN
                RAISE SQLSTATE 'P0002' USING MESSAGE = 'Team not found';
            END IF;
            RETURN QUERY SELECT team_people(team), w.max_people,
                __BYTES_OF_TEAM__, w.max_bytes
                FROM workspaces w WHERE w.id = team;
        END $function$""",
)
MARKS = {
    "__USED__": ("", "        DECLARE used numeric;\n"),
    "__BEFORE__": ("", "            used := team_bytes(team);\n"),
    "__AFTER_PDF__": ("", "                PERFORM require_team_space(team, used);\n"),
    "__AFTER__": ("", "            PERFORM require_team_space(team, used);\n"),
    "__BYTES_OF_W__": (
        "(SELECT coalesce(sum(f.size), 0) FROM library_files f WHERE f.workspace_id = w.id)",
        "team_bytes(w.id)",
    ),
    "__BYTES_OF_TEAM__": (
        "(SELECT coalesce(sum(f.size), 0) FROM library_files f WHERE f.workspace_id = team)",
        "team_bytes(team)",
    ),
}

# A file that nothing refers to waits for the worker, which deletes it. It takes no place of the team any more.
SPACE = f"""
    CREATE FUNCTION team_bytes(team uuid) RETURNS numeric {HEAD}
        BEGIN
            RETURN (SELECT coalesce(sum(f.size), 0) FROM library_files f WHERE f.workspace_id = team AND (
                EXISTS (SELECT FROM library_papers p WHERE p.workspace_id = team AND p.pdf = f.name)
                OR EXISTS (SELECT FROM library_visualization_files v WHERE v.workspace_id = team AND v.name = f.name)));
        END $$;

    -- Called under the lock of the team, after the change. A team over its limit may still take a smaller file for a larger one.
    CREATE FUNCTION require_team_space(team uuid, before numeric) RETURNS void {HEAD}
        DECLARE most bigint;
        DECLARE used numeric := team_bytes(team);
        BEGIN
            SELECT w.max_bytes INTO most FROM workspaces w WHERE w.id = team;
            IF used > most AND used > before THEN
                RAISE SQLSTATE 'RS413' USING MESSAGE =
                    format('No room for this file: the team can keep up to %s MB', most / 1000000);
            END IF;
        END $$;
"""

FORMER_BACKFILL = f"""
    CREATE FUNCTION queue_library_backfill(team uuid, pipeline_version text) RETURNS integer {HEAD}
        DECLARE article bigint;
        DECLARE total integer := 0;
        BEGIN
            PERFORM team_admin(team, true);
            FOR article IN
                SELECT p.id FROM library_papers p
                WHERE p.workspace_id = team AND p.pdf IS NOT NULL AND NOT EXISTS (
                    SELECT 1 FROM paper_indexes i WHERE i.workspace_id = team AND i.paper_id = p.id
                        AND i.pipeline = pipeline_version AND i.pdf = p.pdf
                )
            LOOP
                PERFORM queue_paper_index(team, article, pipeline_version);
                total := total + 1;
            END LOOP;
            RETURN total;
        END $$;
"""

# The lock of the team makes two requests come one after the other, so a job is started again only once.
# A running job is left alone, and its row is not locked here: the worker takes the job first and the team after it.
READING = f"""
    CREATE FUNCTION queue_library_backfill(team uuid, pipeline_version text) RETURNS TABLE (queued integer, active integer) {HEAD}
        DECLARE article record;
        DECLARE again integer;
        BEGIN
            PERFORM team_admin(team, true);
            queued := 0;
            active := 0;
            FOR article IN
                SELECT p.id, j.id AS job, j.state FROM library_papers p
                LEFT JOIN background_jobs j ON j.workspace_id = team AND j.kind = 'index_paper'
                    AND j.dedup_key = p.id || ':' || p.pdf || ':' || pipeline_version
                WHERE p.workspace_id = team AND p.pdf IS NOT NULL AND NOT EXISTS (
                    SELECT 1 FROM paper_indexes i WHERE i.workspace_id = team AND i.paper_id = p.id
                        AND i.pipeline = pipeline_version AND i.pdf = p.pdf
                )
            LOOP
                IF article.state IN ('queued', 'running') THEN
                    active := active + 1;
                    CONTINUE;
                ELSIF article.job IS NULL THEN
                    PERFORM queue_paper_index(team, article.id, pipeline_version);
                ELSE
                    UPDATE background_jobs j SET state = 'queued', attempts = 0, last_error = NULL, finished_at = NULL,
                        available_at = clock_timestamp(), requested_by = current_setting('blacklodge.user_id') WHERE j.id = article.job;
                END IF;
                queued := queued + 1;
            END LOOP;
            -- Read, but not compared with the other papers
            UPDATE background_jobs j SET state = 'queued', attempts = 0, last_error = NULL, finished_at = NULL,
                    available_at = clock_timestamp(), requested_by = current_setting('blacklodge.user_id')
                FROM paper_indexes i WHERE j.workspace_id = team AND j.kind = 'compare_paper' AND j.state = 'failed'
                    AND i.workspace_id = team AND i.pipeline = pipeline_version AND j.dedup_key = i.id::text;
            GET DIAGNOSTICS again = ROW_COUNT;
            queued := queued + again;
            RETURN NEXT;
        END $$;

    CREATE FUNCTION paper_reading(team uuid, pipeline_version text) RETURNS TABLE (paper_id bigint, state text, error text) {HEAD}
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM memberships m WHERE m.workspace_id = team AND m.active
                           AND m.user_id = current_setting('blacklodge.user_id', true)) THEN
                RAISE SQLSTATE 'P0002' USING MESSAGE = 'Team not found';
            END IF;
            RETURN QUERY
                SELECT p.id, j.state, CASE WHEN j.state = 'failed' THEN j.last_error END
                FROM library_papers p LEFT JOIN paper_indexes i
                    ON i.workspace_id = team AND i.paper_id = p.id AND i.pdf = p.pdf AND i.pipeline = pipeline_version
                JOIN background_jobs j ON j.workspace_id = team AND j.state IN ('queued', 'running', 'failed') AND CASE
                    WHEN i.id IS NULL THEN j.kind = 'index_paper' AND j.dedup_key = p.id || ':' || p.pdf || ':' || pipeline_version
                    ELSE j.kind = 'compare_paper' AND j.dedup_key = i.id::text END
                WHERE p.workspace_id = team AND p.pdf IS NOT NULL;
        END $$;
"""


def former(revision):
    return op.get_context().script.get_revision(revision).module


def run(statement):
    op.get_bind().exec_driver_sql(statement.replace("%", "%%"))


def change(which):
    for function in CHANGED:
        for mark, texts in MARKS.items():
            function = function.replace(mark, texts[which])
        run(function)


def events():
    """The function of 0040 with one more argument: only what is older than this record, 300 at a time."""
    text = former("0040").EVENTS
    for before, after in (
        ("person text DEFAULT NULL)", "person text DEFAULT NULL, before bigint DEFAULT NULL)"),
        ("AND (person IS NULL OR", "AND (before IS NULL OR a.id < before)\n                    AND (person IS NULL OR"),
        ("ELSE 1000 END", "ELSE 300 END"),
    ):
        if text.count(before) != 1:
            raise RuntimeError("Unexpected source of team_events in 0040")
        text = text.replace(before, after)
    return text


def upgrade():
    run(SPACE)
    change(1)
    run(
        "DROP TRIGGER team_has_space ON library_files; DROP FUNCTION check_team_files(), queue_library_backfill(uuid,text), team_events(uuid,date,text,text)"
    )
    run(READING)
    run(events())
    run("""REVOKE ALL ON FUNCTION team_bytes(uuid), require_team_space(uuid,numeric), queue_library_backfill(uuid,text),
        paper_reading(uuid,text), team_events(uuid,date,text,text,bigint) FROM PUBLIC""")


def downgrade():
    run(
        "DROP FUNCTION team_events(uuid,date,text,text,bigint), queue_library_backfill(uuid,text), paper_reading(uuid,text)"
    )
    run(former("0040").EVENTS)
    run(FORMER_BACKFILL)
    limits = former("0035")
    limits.create("check_team_files()", limits.FUNCTIONS["check_team_files()"])
    run("CREATE TRIGGER team_has_space AFTER INSERT ON library_files FOR EACH ROW EXECUTE FUNCTION check_team_files()")
    change(0)
    run("DROP FUNCTION team_bytes(uuid), require_team_space(uuid,numeric)")
    run("REVOKE ALL ON FUNCTION team_events(uuid,date,text,text), queue_library_backfill(uuid,text) FROM PUBLIC")
