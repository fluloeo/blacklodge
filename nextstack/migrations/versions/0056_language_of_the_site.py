"""The stage of a meeting is named in the language and by the calendar of the site: the API says them for each of its connections."""

from alembic import op

revision = "0056"
down_revision = "0055"

HEAD = "CREATE OR REPLACE FUNCTION meeting_stage_title(scheduled bigint) RETURNS text LANGUAGE sql SET search_path = pg_catalog, public, pg_temp AS"
RUSSIAN = """'Итоги ' || extract(day FROM held) || ' ' || (ARRAY['января','февраля','марта','апреля','мая','июня','июля','августа',
                'сентября','октября','ноября','декабря'])[extract(month FROM held)::integer]"""


def upgrade():
    op.execute(f"""{HEAD} $$
            SELECT CASE current_setting('blacklodge.language', true) WHEN 'ru' THEN {RUSSIAN}
                ELSE 'Meeting of ' || to_char(held, 'FMDD FMMonth') END
            FROM (SELECT to_timestamp(scheduled / 1000.0) AT TIME ZONE coalesce(nullif(current_setting('blacklodge.timezone', true), ''), 'UTC') AS held) day
        $$""")


def downgrade():
    op.execute(f"""{HEAD} $$
            SELECT {RUSSIAN}
            FROM (SELECT to_timestamp(scheduled / 1000.0) AT TIME ZONE 'Europe/Moscow' AS held) day
        $$""")
