"""The panel of the site administrator: keys for new teams, all teams and all accounts."""

import logging
import os
import re
import secrets
import shutil
from contextlib import contextmanager
from pathlib import Path
from typing import Literal
from uuid import UUID, uuid4

from fastapi import BackgroundTasks, Depends, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from psycopg import Connection
from pydantic import BaseModel, ConfigDict, Field

from nextstack.teams import digest, query

log = logging.getLogger(__name__)
ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # without letters and digits that look alike
PREFIX = "BLACKLODGE"


def new_key():
    """100 random bits, in groups that are easy to read aloud or type."""
    return "-".join([PREFIX, *("".join(secrets.choice(ALPHABET) for _ in range(5)) for _ in range(4))])


def key_digest(key):
    """Spaces, dashes and small letters make no difference."""
    plain = re.sub(r"[^A-Z0-9]", "", key.upper())
    return digest(plain[len(PREFIX) :] if len(plain) == len(PREFIX) + 20 and plain.startswith(PREFIX) else plain)


class TeamLimits(BaseModel):
    max_people: int = Field(default=8, ge=1, le=100)
    max_bytes: int = Field(default=10**9, ge=10**6, le=10**11)


class KeyDraft(TeamLimits):
    model_config = ConfigDict(str_strip_whitespace=True)
    note: str = Field(default="", max_length=120)
    days: int | None = Field(default=14, ge=1, le=365)


class AccountChange(BaseModel):
    action: Literal["block", "unblock", "sign_out"]


class TeamChange(BaseModel):
    action: Literal["close", "open", "transfer"]
    member: str | None = Field(default=None, min_length=1, max_length=200)


class TeamName(BaseModel):
    name: str = Field(max_length=200)


def remove_files(team):
    """The records are gone already, so nothing refers to these files."""
    storage = os.environ.get("BLACKLODGE_FILE_ROOT")
    if not storage:
        return
    folder = Path(storage) / str(team)
    if folder.is_dir() and not folder.is_symlink():
        try:
            shutil.rmtree(folder)
        except OSError:
            log.exception("Files of the deleted team %s were not removed", team)


def clean_removed(app):
    """The files of every deleted team, also of one whose files could not be removed at once or were written a moment later."""
    with app.state.pool.connection() as db:
        teams = [row["removed_teams"] for row in db.execute("SELECT removed_teams()").fetchall()]
    app.state.notion.gone.update(teams)
    for team in teams:
        remove_files(team)


def keep_removed(app, stop, seconds=600):
    while True:
        try:
            clean_removed(app)
        except Exception:  # the database may be away for a moment
            log.exception("Files of deleted teams were not looked through")
        if stop.wait(seconds):
            return


def add_admin_routes(router, scoped_connection, identity, check_write_origin, accounts):
    from nextstack.api import Identity

    def site_admin(user: Identity = Depends(identity)):
        if not user.accounts_admin:
            raise HTTPException(403, "Only the site administrator can do this")
        return user

    def admin_connection(
        _: Identity = Depends(site_admin), db: Connection = Depends(scoped_connection, scope="function")
    ):
        # An MCP token never gets here: its identity carries no administrator right.
        db.execute("SELECT set_config('blacklodge.site_admin', 'on', true)")
        return db

    @contextmanager
    def as_admin(request, user):
        """A transaction of its own: it is saved at the end of the block, not at the end of the request."""
        with request.app.state.pool.connection() as db, db.transaction():
            db.execute(
                "SELECT set_config('blacklodge.user_id', %s, true), set_config('blacklodge.site_admin', 'on', true)",
                (user.id,),
            )
            yield db

    def tell(request, user, account):
        """Bring the saved decision to the sign-in service. Until it confirms, the decision waits and is brought again."""
        with as_admin(request, user) as db:
            block = query(db, "SELECT site_account_change(%s) AS block", (account,)).fetchone()["block"]
            if block is None:
                return True
            try:
                accounts(request, {"id": account, "action": "block" if block else "unblock"})
            except HTTPException:
                log.warning("The sign-in service did not confirm a change of an account")
                return False
            query(db, "SELECT site_account_told(%s)", (account,))
        return True

    write = [Depends(check_write_origin)]

    @router.get("/admin")
    def overview(request: Request, user: Identity = Depends(site_admin)):
        with as_admin(request, user) as db:
            late = query(db, "SELECT * FROM site_account_changes()", ()).fetchall()
        for change in late:
            if not tell(request, user, change["user_id"]):
                break  # it is silent: the others wait too
        known = accounts(request)
        with as_admin(request, user) as db:
            keys = query(db, "SELECT * FROM site_team_keys()", ()).fetchall()
            teams = query(db, "SELECT * FROM site_teams()", ()).fetchall()
            blocked = {row["user_id"] for row in query(db, "SELECT * FROM site_blocked_accounts()", ()).fetchall()}
            waiting = {
                row["user_id"]: row["block"] for row in query(db, "SELECT * FROM site_account_changes()", ()).fetchall()
            }
        people = {account["id"]: {**account, "teams": []} for account in known}
        for team in teams:
            team["bytes"] = int(team["bytes"])
            for member in team["members"]:
                person = people.setdefault(
                    member["id"],
                    {
                        "id": member["id"],
                        "name": member["name"],
                        "last_login_at": None,
                        "passkeys": 0,
                        "sessions": 0,
                        "blocked": False,
                        "teams": [],
                    },
                )
                if person["name"] == person["id"]:  # blocked before the first sign-in: only the team knows the name
                    person["name"] = member["name"]
                if member["active"]:
                    person["teams"].append({"id": team["id"], "name": team["name"], "role": member["role"]})
        for person in people.values():
            person["waiting"] = person["id"] in waiting  # decided here, not confirmed by the sign-in yet
            person["blocked"] = waiting.get(person["id"], person["blocked"] or person["id"] in blocked)
        return {
            "keys": keys,
            "teams": teams,
            "accounts": sorted(people.values(), key=lambda person: (person["name"].lower(), person["id"])),
        }

    @router.post("/admin/keys", status_code=201, dependencies=write)
    def issue_key(draft: KeyDraft, db: Connection = Depends(admin_connection, scope="function")):
        identifier, key = uuid4(), new_key()
        row = query(
            db,
            "SELECT issue_team_key(%s,%s,%s,%s,%s,%s) AS expires_at",
            (identifier, key_digest(key), draft.note, draft.days, draft.max_people, draft.max_bytes),
        ).fetchone()
        return {"id": identifier, "key": key, "expires_at": row["expires_at"]}

    @router.post("/admin/keys/{key_id}/revoke", status_code=204, dependencies=write)
    def revoke_key(key_id: UUID, db: Connection = Depends(admin_connection, scope="function")):
        query(db, "SELECT revoke_team_key(%s)", (key_id,))

    @router.post("/admin/accounts/{account_id}", status_code=204, dependencies=write)
    def change_account(account_id: str, change: AccountChange, request: Request, user: Identity = Depends(site_admin)):
        if account_id == user.id:
            raise HTTPException(409, "This is your own account")
        if change.action == "sign_out":
            accounts(request, {"id": account_id, "action": "sign_out"})
            return
        # Saved here first: from now on the site and MCP follow it, whatever the sign-in service answers.
        with as_admin(request, user) as db:
            query(db, "SELECT site_block_account(%s,%s)", (account_id, change.action == "block"))
        if not tell(request, user, account_id):
            return JSONResponse({"waiting": True}, 202)

    @router.post("/admin/teams/{team_id}", status_code=204, dependencies=write)
    def change_team(team_id: UUID, change: TeamChange, db: Connection = Depends(admin_connection, scope="function")):
        query(db, "SELECT site_change_team(%s,%s,%s)", (team_id, change.action, change.member))

    @router.put("/admin/teams/{team_id}/limits", status_code=204, dependencies=write)
    def limit_team(team_id: UUID, limits: TeamLimits, db: Connection = Depends(admin_connection, scope="function")):
        query(db, "SELECT site_limit_team(%s,%s,%s)", (team_id, limits.max_people, limits.max_bytes))

    @router.delete("/admin/teams/{team_id}", status_code=204, dependencies=write)
    def delete_team(
        team_id: UUID,
        data: TeamName,
        request: Request,
        later: BackgroundTasks,
        db: Connection = Depends(admin_connection, scope="function"),
    ):
        query(db, "SELECT site_change_team(%s,'delete',%s)", (team_id, data.name))
        later.add_task(clean_removed, request.app)  # runs after the commit, and again from time to time


def add_admin_page(app, web):
    @app.get("/admin", include_in_schema=False)
    def admin_page():
        return FileResponse(web / "admin.html", headers={"Cache-Control": "no-cache", "X-Robots-Tag": "noindex"})
