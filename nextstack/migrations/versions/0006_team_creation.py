"""Make retried team creation requests idempotent per account."""

from alembic import op

revision = "0006"
down_revision = "0005"


def upgrade():
    op.execute("""
        CREATE TABLE team_creation_requests (
            actor_id text NOT NULL,
            request_id uuid NOT NULL,
            requested_name text NOT NULL,
            workspace_id uuid REFERENCES workspaces ON DELETE SET NULL DEFERRABLE INITIALLY DEFERRED,
            PRIMARY KEY (actor_id, request_id)
        );
        CREATE INDEX team_creation_workspace ON team_creation_requests(workspace_id);
        ALTER TABLE team_creation_requests ENABLE ROW LEVEL SECURITY;

        CREATE FUNCTION create_team_once(candidate uuid, label text, person text, request_key uuid)
        RETURNS TABLE (id uuid, name text, role text, display_name text)
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
        DECLARE actor text := nullif(current_setting('blacklodge.user_id', true), '');
        DECLARE previous team_creation_requests%ROWTYPE;
        BEGIN
            IF actor IS NULL THEN RAISE insufficient_privilege; END IF;
            INSERT INTO team_creation_requests (actor_id, request_id, requested_name, workspace_id)
                VALUES (actor, request_key, label, candidate)
                ON CONFLICT (actor_id, request_id) DO NOTHING;
            IF FOUND THEN
                PERFORM create_team(candidate, label, person);
                RETURN QUERY SELECT candidate, label, 'owner'::text, person;
                RETURN;
            END IF;

            -- ON CONFLICT waits for a concurrent creator to commit or roll back.
            SELECT * INTO STRICT previous FROM team_creation_requests r
                WHERE r.actor_id = actor AND r.request_id = request_key;
            RETURN QUERY
                SELECT w.id, w.name, m.role, m.name
                FROM workspaces w JOIN memberships m ON m.workspace_id = w.id
                WHERE w.id = previous.workspace_id AND m.user_id = actor AND m.active;
            IF NOT FOUND THEN
                RAISE SQLSTATE 'P0002' USING MESSAGE = 'Team not found';
            END IF;
            IF previous.requested_name <> label THEN
                RAISE SQLSTATE 'RS409' USING MESSAGE = 'This idempotency key already has a different team name';
            END IF;
        END $$;
        REVOKE ALL ON FUNCTION create_team_once(uuid,text,text,uuid) FROM PUBLIC;
    """)


def downgrade():
    op.execute("""
        DROP FUNCTION create_team_once(uuid,text,text,uuid);
        DROP TABLE team_creation_requests;
    """)
