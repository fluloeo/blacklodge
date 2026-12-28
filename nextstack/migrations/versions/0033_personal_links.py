"""A personal link that brings back a member works only for that member. Others can neither use it nor spend it."""

from alembic import op

revision = "0033"
down_revision = "0032"

FUNCTION = """
    CREATE OR REPLACE FUNCTION accept_invite(fingerprint text, person text) RETURNS uuid
    LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
    DECLARE team uuid;
    DECLARE addressee text;
    DECLARE existing memberships%ROWTYPE;
    DECLARE actor_id text := nullif(current_setting('blacklodge.user_id', true), '');
    BEGIN
        IF actor_id IS NULL THEN RAISE insufficient_privilege; END IF;
        SELECT workspace_id INTO team FROM invitations WHERE digest = fingerprint;
        PERFORM 1 FROM workspaces WHERE id = team FOR UPDATE;
        SELECT person_id INTO addressee FROM invitations WHERE digest = fingerprint
            AND used_at IS NULL AND expires_at > clock_timestamp();
        IF NOT FOUND THEN
            RAISE SQLSTATE 'P0002' USING MESSAGE = 'Invitation is unavailable';
        END IF;
        SELECT * INTO existing FROM memberships WHERE workspace_id = team AND user_id = actor_id;
        IF FOUND THEN
            IF NOT existing.active THEN
                IF addressee IS DISTINCT FROM actor_id THEN
                    RAISE insufficient_privilege USING MESSAGE = 'Team access was withdrawn. Ask for a personal invite link.';
                END IF;
                UPDATE memberships SET active = true, removed = false, last_visit = now()
                    WHERE workspace_id = team AND user_id = actor_id;
                UPDATE invitations SET used_at = now() WHERE digest = fingerprint;
                INSERT INTO team_audit (workspace_id, actor, action) VALUES (team, actor_id, 'joined team');
            END IF;
            RETURN team;
        END IF;__CHECK__
        INSERT INTO memberships (workspace_id, user_id, role, name, last_visit)
            VALUES (team, actor_id, 'member', person, now());
        UPDATE invitations SET used_at = now() WHERE digest = fingerprint;
        PERFORM merge_person(team, addressee, actor_id);
        INSERT INTO team_audit (workspace_id, actor, action) VALUES (team, actor_id, 'joined team');
        RETURN team;
    END $$
"""
# A link for a person without an account gives their tasks to whoever opens it. A link for an account is only for it.
CHECK = """
        IF EXISTS (SELECT 1 FROM memberships WHERE workspace_id = team AND user_id = addressee AND NOT placeholder) THEN
            RAISE insufficient_privilege USING MESSAGE = 'This link is for another person. Ask for your own.';
        END IF;"""


def upgrade():
    op.get_bind().exec_driver_sql(FUNCTION.replace("__CHECK__", CHECK).replace("%", "%%"))


def downgrade():
    op.get_bind().exec_driver_sql(FUNCTION.replace("__CHECK__", "").replace("%", "%%"))
