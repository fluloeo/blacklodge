"""Do the sign-in, the API and the database work together? docker/restore.sh asks this while the site is closed to visitors.

It runs in the container of the sign-in. For somebody of the teams it writes a session that lives a minute, as after a real
sign-in, asks the API for their teams with it, and deletes it. stdin: a person and their teams in every line, from the database."""

import hashlib
import json
import os
import secrets
import sqlite3
import sys
import time
import urllib.error
import urllib.request
from contextlib import closing

DATABASE = os.environ["SIGN_IN_DB"]
API = "http://api:8090/api/v2/workspaces"


def teams(cookie):
    """The status of the answer and the teams in it. 0: nobody answers."""
    try:
        with urllib.request.urlopen(urllib.request.Request(API, headers={"Cookie": cookie}), timeout=15) as answer:
            return answer.status, {team["id"] for team in json.load(answer)}
    except urllib.error.HTTPError as error:
        return error.code, set()
    except (OSError, ValueError):
        return 0, set()


def change(statement, values):
    with closing(sqlite3.connect(DATABASE, timeout=10)) as db, db:
        db.execute(statement, values)


def known(people):
    """The first of these people whom the sign-in knows and lets in."""
    with closing(sqlite3.connect(DATABASE, timeout=10)) as db:
        for person, *theirs in people:
            if db.execute("SELECT 1 FROM accounts WHERE user_id = ? AND blocked_at IS NULL", (person,)).fetchone():
                return person, set(theirs)


def main(people):
    # With a made-up session the API has to ask the sign-in, and that looks into its database: 401 is their answer.
    for _ in range(60):
        status = teams("rs_workspace=check")[0]
        if status == 401:
            break
        time.sleep(1)
    else:
        sys.exit(
            "! The sign-in does not answer" if status == 503 else f"! The API does not answer: {status or 'silence'}"
        )
    if not (found := known(people)):
        print("Nobody has a team and an account yet: a real sign-in is not checked")
        return
    person, theirs = found
    token = secrets.token_urlsafe(32)
    row = (hashlib.sha256(token.encode()).hexdigest(), person, "check", int(time.time() * 1000) + 60_000)
    change("INSERT INTO workspace_sessions (token_hash, user_id, name, expires_at) VALUES (?, ?, ?, ?)", row)
    try:
        status, seen = teams("rs_workspace=" + token)
    finally:
        change("DELETE FROM workspace_sessions WHERE token_hash = ?", row[:1])
    if status == 401:
        sys.exit("! The sign-in lets nobody in. Are the three Notion keys in .env?")
    if status != 200 or seen != theirs:
        sys.exit(f"! The API does not show the teams that are in the database: {status}, {len(seen)} of {len(theirs)}")


if __name__ == "__main__":
    main([line.split() for line in sys.stdin if line.strip()])
