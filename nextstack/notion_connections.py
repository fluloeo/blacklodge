"""What Notion a team has connected, and which of its pages the team has opened. Keys lie in the database sealed."""

import base64
import json
import os
import threading
import time
from dataclasses import dataclass, field
from uuid import UUID, uuid5

from fastapi import HTTPException

REMEMBERED_SECONDS = 60  # a change made here is seen at once, this is for changes from outside
RENEWED_SECONDS = 600  # longer than any request that began with the former key
SEAL = b"\x01"  # the version of the seal


@dataclass(frozen=True)
class Choice:
    title: str
    table: bool
    shown: bool
    read_only: bool
    top: bool


@dataclass(frozen=True)
class Connection:
    """One Notion of a team. discover: everything that its key can open. pages and tables: only those named in the settings."""

    id: UUID
    kind: str
    name: str
    token: str = field(repr=False)
    generation: int = 1
    revision: int = 0
    show_new: bool = True
    choices: dict[UUID, Choice] = field(default_factory=dict)
    pages: dict[UUID, str] = field(default_factory=dict)
    tables: dict[UUID, str] = field(default_factory=dict)
    discover: bool = True
    bot_id: str | None = None
    refresh: str | None = field(default=None, repr=False)
    sealed: bytes | None = field(default=None, repr=False)
    team: str = ""
    connected_by: str | None = None

    @property
    def mark(self):
        """Copies of pages belong to it. A copy with another mark may hold what may not be seen now.
        A new key of the same connection leaves the copies as they are, except for the key in the settings of the site."""
        if self.kind == "server":
            return self.token if self.generation == 1 else f"{self.token}:{self.generation}"
        return f"{self.id}:{self.generation}"

    def file(self, name):
        return name if self.kind == "server" else f"{name}-{self.id}"

    def shows(self, page):
        """Whether a page that lies in no other one is open."""
        return self.choices[page].shown if page in self.choices else self.show_new

    def hidden(self):
        return {str(page) for page, choice in self.choices.items() if not choice.shown}


def cipher():
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM  # only a team with its own Notion needs it in memory

    try:
        key = base64.b64decode(os.environ.get("BLACKLODGE_NOTION_SECRET", ""), validate=True)
        if len(key) != 32:
            raise ValueError("BLACKLODGE_NOTION_SECRET must be 32 bytes in base64")
        return AESGCM(key)
    except ValueError as error:
        raise HTTPException(503, "This site cannot keep keys of Notion yet") from error


def seal(team, secret):
    """The team is a part of the seal: a key moved to another team does not open."""
    nonce = os.urandom(12)
    return SEAL + nonce + cipher().encrypt(nonce, json.dumps(secret).encode(), str(team).encode())


def unseal(team, sealed):
    """The saved key, or None when it cannot be opened: the database came from another server, or without the keys."""
    from cryptography.exceptions import InvalidTag

    try:
        if sealed is None or sealed[:1] != SEAL:
            return None
        return json.loads(cipher().decrypt(sealed[1:13], sealed[13:], str(team).encode()))
    except (InvalidTag, ValueError, HTTPException):
        return None


def settings():
    try:
        teams = json.loads(os.environ.get("BLACKLODGE_NOTION_WORKSPACES", "{}"))
        return teams if isinstance(teams, dict) else {}
    except ValueError as error:
        raise HTTPException(503, "Notion configuration unavailable") from error


def server_id(team):
    return uuid5(UUID(str(team)), "notion")


def from_settings(team, saved):
    """The Notion named in the settings of the site. saved: what the team has chosen in it, if anything."""
    try:
        entry = settings().get(str(team))
        if entry is None:
            return None
        token = os.environ[entry["token_env"]].strip()
        if not token:
            raise ValueError("Missing Notion token")
        pages, tables = (
            {UUID(key): str(label) for key, label in entry.get(kind, {}).items()} for kind in ("pages", "tables")
        )
        return Connection(
            server_id(team),
            "server",
            "Notion of this site",
            token,
            pages=pages,
            tables=tables,
            discover=entry.get("discover") is True,
            **(chosen(saved) if saved else {}),
        )
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        raise HTTPException(503, "Notion configuration unavailable") from error


def chosen(row):
    return {
        "generation": row["generation"],
        "revision": row["revision"],
        "show_new": row["show_new"],
        "choices": {
            UUID(page["id"]): Choice(page["title"], page["table"], page["shown"], page["read_only"], page["top"])
            for page in row["pages"]
        },
    }


class Connections:
    def __init__(self):
        self.pool = None  # the database, once the site has started
        self.known = {}  # team -> when, rows
        self.lock = threading.Lock()
        self.renewed = {}  # a key that Notion has replaced -> when, the new one
        self.renewing = threading.Lock()

    def rows(self, team):
        with self.lock:
            when, rows = self.known.get(team, (0, None))
        if rows is None or time.time() - when > REMEMBERED_SECONDS:
            if self.pool is None:
                return []
            asked = time.time()
            with self.pool.connection() as db:
                rows = db.execute("SELECT * FROM notion_sources(%s)", (team,)).fetchall()
            with self.lock:
                if self.known.get(team, (0, None))[0] <= asked:
                    self.known[team] = (asked, rows)
        return rows

    def forget(self, team):
        with self.lock:
            self.known[team] = (time.time(), None)  # an answer that is on its way is older than this

    def of(self, team):
        """Every Notion of the team that can be read now."""
        rows = self.rows(team)
        server = from_settings(team, next((row for row in rows if row["kind"] == "server"), None))
        found = [server] if server else []
        for row in rows:
            secret = unseal(team, row["sealed"]) if row["kind"] != "server" else None
            if secret and secret.get("token"):
                found.append(
                    Connection(
                        row["id"],
                        row["kind"],
                        row["name"],
                        secret["token"],
                        bot_id=row["bot_id"],
                        refresh=secret.get("refresh"),
                        sealed=row["sealed"],
                        team=str(team),
                        connected_by=row["connected_by"],
                        **chosen(row),
                    )
                )
        return found

    def newest(self, token):
        """The key that Notion has given instead of this one, if a request began with the former one."""
        return self.renewed.get(token, (0, token))[1]

    def renew(self, token, ask):
        """A new key instead of one that Notion does not accept any more, or None. One request does it, the others wait for the result.
        The new pair is saved before it is used: the former one may stop working at once."""
        with self.renewing:
            self.renewed = {
                key: kept for key, kept in list(self.renewed.items()) if time.time() - kept[0] < RENEWED_SECONDS
            }
            if token in self.renewed:
                return self.newest(token)
            with self.lock:
                teams = list(self.known)
            one = next((one for team in teams for one in self.of(team) if token == one.token), None)
            if one is None or not one.refresh:
                return None
            saved = self.again(one)  # somebody may have connected it anew
            if saved is None or saved.token != token or not saved.refresh:
                return self.instead(token, saved if saved and saved.token != token else None)
            given = ask({"grant_type": "refresh_token", "refresh_token": saved.refresh})
            fresh = given["access_token"]
            sealed = seal(saved.team, {"token": fresh, "refresh": given.get("refresh_token") or saved.refresh})
            with self.pool.connection() as db, db.transaction():
                kept = db.execute(
                    "SELECT renew_notion_key(%s,%s,%s) AS kept", (saved.id, saved.sealed, sealed)
                ).fetchone()["kept"]
            saved = self.again(one)
            # Connected anew or disconnected while Notion was answering: the database is right, this answer is not.
            return self.instead(token, saved if saved and (kept or saved.token != token) else None)

    def again(self, one):
        """The same connection as the database has it now, if it is still the same Notion."""
        team = UUID(one.team)
        self.forget(team)
        return next((now for now in self.of(team) if now.id == one.id and now.bot_id == one.bot_id), None)

    def instead(self, token, saved):
        if saved is None:
            return None
        self.renewed[token] = (time.time(), saved.token)
        return saved.token
