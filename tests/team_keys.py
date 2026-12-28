"""A key for a new team, put straight into the test database."""

import os
import uuid

import psycopg

from nextstack.admin import key_digest, new_key


def team_key(expires="1 day"):
    key = new_key()
    with psycopg.connect(os.environ["BLACKLODGE_TEST_ADMIN_URL"]) as db:
        db.execute(
            "INSERT INTO team_keys (id, digest, note, expires_at) VALUES (%s,%s,'test',now() + %s::interval)",
            (uuid.uuid4(), key_digest(key), expires),
        )
    return key
