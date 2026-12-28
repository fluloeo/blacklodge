"""The window where a team chooses what it sees of its Notion."""

import logging
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import Depends, HTTPException, Request
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field, SecretStr

from nextstack.mcp import CONTEXT_KEY
from nextstack.notion import MOST_ITEMS, READERS, about, emoji, everything, notion_id, page_title
from nextstack.notion_connections import seal
from nextstack.notion_oauth import add_notion_oauth, app, revoke
from nextstack.teams import query

log = logging.getLogger(__name__)
MOST_REQUESTS = 200  # to learn where the pages lie that stand inside a column or a list
LISTED_SECONDS = 60
HOLDER_SECONDS = 1800


class NewKey(BaseModel):
    key: SecretStr


class PageChoice(BaseModel):
    id: UUID
    shown: bool
    read_only: bool = False


class Choices(BaseModel):
    revision: int = Field(strict=True, ge=0)
    show_new: bool
    pages: Annotated[list[PageChoice], Field(max_length=2 * MOST_ITEMS)]


class Listing:
    """Everything that a key can open, as a tree."""

    def __init__(self, store):
        self.store = store
        self.known = {}  # connection -> when, mark, items, partial
        self.holders = {}  # (connection, block or database) -> when, the page that holds it
        self.lock = threading.Lock()

    def of(self, one, fresh=False):
        """Items with their parents, the parents first, and whether something is missing."""
        with self.lock:
            when, mark, items, partial = self.known.get(one.id, (0, None, None, False))
        if fresh or mark != one.mark or time.time() - when > LISTED_SECONDS:
            items, partial = self.read(one)
            with self.lock:
                self.known[one.id] = (time.time(), one.mark, items, partial)
                for key in [key for key, (when, _) in self.holders.items() if time.time() - when > HOLDER_SECONDS]:
                    del self.holders[key]
        # What was chosen earlier and is not there any more can still be taken away.
        there = {item["id"] for item in items}
        return items + [
            {
                "id": key,
                "title": choice.title or "Untitled",
                "table": choice.table,
                "icon": None,
                "parent": None,
                "gone": True,
            }
            for key, choice in one.choices.items()
            if key not in there
        ], partial

    def read(self, one):
        send = self.store.send
        named = [
            {"id": key, "title": label, "table": table, "icon": None, "parent": None}
            for table, items in ((False, one.pages), (True, one.tables))
            for key, label in items.items()
        ]
        if not one.discover:
            return named, False
        found, more = everything(one.token, send)
        found = [item for item in found if not item.get("in_trash") and not item.get("archived")]
        parents = {notion_id(item["id"]): item.get("parent") or {} for item in found}
        rows = {
            key: notion_id(parent["data_source_id"]) for key, parent in parents.items() if parent.get("data_source_id")
        }
        left, lock = [MOST_REQUESTS], threading.Lock()

        def holder(kind, key):
            """The page or table that holds a block or a database."""
            passed = []
            for _ in range(20):
                if kind == "page_id":
                    break
                with self.lock:
                    known = self.holders.get((one.id, key))
                if known and time.time() - known[0] < HOLDER_SECONDS:
                    key = known[1]
                    break
                with lock:
                    left[0] -= 1
                    if left[0] < 0:
                        return None
                passed.append(key)
                try:
                    parent = (
                        send(one.token, ("databases/" if kind == "database_id" else "blocks/") + key).get("parent")
                        or {}
                    )
                except HTTPException as error:
                    if error.status_code not in (400, 403, 404):
                        raise
                    parent = {}
                kind = next((name for name in ("page_id", "block_id", "database_id") if parent.get(name)), None)
                if kind is None:
                    key = None
                    break
                key = notion_id(parent[kind])
            with self.lock:
                self.holders.update({(one.id, item): (time.time(), key) for item in passed})
            return key

        def parent_of(item):
            parent = item.get("parent") or {}
            kind = next((name for name in ("page_id", "block_id", "database_id") if parent.get(name)), None)
            key = kind and holder(kind, notion_id(parent[kind]))
            return rows.get(key, key)  # a page inside a row lies in the table

        listed = [
            item
            for item in found
            if item.get("object") == "data_source"
            or notion_id(item["id"]) not in rows
            and not (item.get("parent") or {}).get("database_id")
        ]
        with ThreadPoolExecutor(READERS) as readers:
            places = list(readers.map(parent_of, listed))
        there = {notion_id(item["id"]) for item in listed}
        items = [
            {
                "id": UUID(notion_id(item["id"])),
                "title": page_title(item).strip() or "Untitled",
                "table": item.get("object") == "data_source",
                "icon": emoji(item),
                "parent": UUID(place) if place in there and place != notion_id(item["id"]) else None,
                "created": item.get("created_time") or "",
            }
            for item, place in zip(listed, places, strict=True)
        ]
        inside = {}
        for item in items:
            inside.setdefault(item["parent"], []).append(item)
        ordered, waiting, seen = (
            [],
            sorted(inside.get(None, []), key=lambda item: (item["table"], item["created"]), reverse=True),
            set(),
        )
        while waiting:
            item = waiting.pop()
            if item["id"] in seen:
                continue
            seen.add(item["id"])
            ordered.append({key: value for key, value in item.items() if key != "created"})
            waiting += sorted(inside.get(item["id"], []), key=lambda item: item["title"].casefold(), reverse=True)
        return ordered + [named_one for named_one in named if named_one["id"] not in seen], more or left[0] < 0


def states(items, show_new, chosen):
    """For every page: shown, only for reading. Without a choice of its own a page is as the one above it."""
    found = {}
    for item in items:  # parents come first
        found[item["id"]] = chosen.get(item["id"]) or found.get(item["parent"]) or (show_new, False)
    return found


def needed(items, show_new, chosen):
    """Only the choices that differ from what is above them. top: nothing above is shown, so the page has a tab of its own."""
    found, kept = states(items, show_new, chosen), []
    for item in items:
        above = found.get(item["parent"], (show_new, False))
        shown, read_only = found[item["id"]]
        if (shown, shown and read_only) != (above[0], above[0] and above[1]):
            kept.append(
                {
                    "id": str(item["id"]),
                    "title": item["title"],
                    "table": item["table"],
                    "shown": shown,
                    "read_only": shown and read_only,
                    "top": shown and not (item["parent"] and above[0]),
                }
            )
    return kept


def add_notion_choices(router, prefix, member, identity, check_write_origin, store):
    listing = Listing(store)
    path = prefix + "/connections/{connection_id}/pages"

    def connection(team, key):
        one = next((one for one in store.connections.of(team) if one.id == key), None)
        if one is None:
            raise HTTPException(404, "This Notion is not connected")
        return one

    @contextmanager
    def session(request, user):
        """The database for a moment: Notion may answer slowly, and nothing may wait for it with an open transaction."""
        grant = getattr(request.state, CONTEXT_KEY, None)
        with request.app.state.pool.connection() as db, db.transaction():
            db.execute(
                "SELECT set_config('blacklodge.user_id', %s, true), set_config('blacklodge.mcp_grant_id', %s, true)",
                (user, str(grant["id"]) if grant else ""),
            )
            yield db

    def manager(request: Request, workspace_id: UUID, user: str = Depends(member)):
        with session(request, user) as db:
            query(db, "SELECT notion_manager(%s, false)", (workspace_id,))
        return user

    @router.get(prefix + "/connections")
    def connections(request: Request, workspace_id: UUID, user: str = Depends(member)):
        """Which Notion the team has. Everybody may know that; the pages are listed only for those who choose them."""
        with session(request, user) as db:
            role = db.execute(
                "SELECT role FROM memberships WHERE workspace_id = %s AND user_id = %s", (workspace_id, user)
            ).fetchone()["role"]
        ready = {one.id: one for one in store.connections.of(workspace_id)}
        found = []
        for one in ready.values():
            name = one.name
            if one.kind == "server":
                here = about(one.token, store.send)
                name = here["workspace"] or here["name"] or one.name
            found.append(
                {"id": one.id, "kind": one.kind, "name": name, "ready": True, "connected_by": one.connected_by}
            )
        found += [
            {
                "id": row["id"],
                "kind": row["kind"],
                "name": row["name"],
                "ready": False,
                "connected_by": row["connected_by"],
            }
            for row in store.connections.rows(workspace_id)
            if row["kind"] != "server" and row["id"] not in ready
        ]
        return {
            "connections": found,
            "may_connect": role == "owner",
            "by_button": app() is not None,
            "may_choose": role in ("owner", "admin"),
        }

    def owner(request: Request, workspace_id: UUID, user: str = Depends(member)):
        with session(request, user) as db:
            query(db, "SELECT notion_manager(%s, true)", (workspace_id,))
        return user

    @router.post(prefix + "/connections", status_code=201, dependencies=[Depends(check_write_origin)])
    def connect(request: Request, workspace_id: UUID, draft: NewKey, user: str = Depends(owner)):
        """A key of an internal connection, made by the owner in their own Notion. It is checked, sealed, and never shown again."""
        key = draft.key.get_secret_value().strip()
        if not re.fullmatch(r"[A-Za-z0-9_-]{20,300}", key):
            raise HTTPException(422, "This does not look like a key of Notion. Copy the whole API token")
        sealed = seal(workspace_id, {"token": key})  # first of all, whether this site can keep it
        try:
            me = store.send(key, "users/me")
            shared = bool(store.send(key, "search", "POST", {"page_size": 1}).get("results"))
        except HTTPException as error:
            if error.status_code in (400, 403, 404):
                raise HTTPException(422, "Notion does not accept this key. Copy the API token once more") from None
            raise
        bot = me.get("bot") or {}
        if me.get("type") != "bot" or not me.get("id"):
            raise HTTPException(422, "This is not a key of a Notion connection")
        for one in store.connections.of(workspace_id):
            if one.kind == "server" and about(one.token, store.send)["id"] == str(me["id"]):
                raise HTTPException(409, "This Notion is connected already: the site reads it by its own settings")
        name = str(bot.get("workspace_name") or me.get("name") or "Notion")
        with session(request, user) as db:
            found = query(
                db,
                "SELECT connect_notion(%s,%s,'key',%s,%s,%s) AS id",
                (workspace_id, uuid4(), name, str(me["id"]), sealed),
            ).fetchone()["id"]
        store.chosen(workspace_id)
        log.info("%s connected Notion to the team %s", user, workspace_id)
        return {"id": found, "name": name, "shared": shared}

    @router.delete(prefix + "/connections/{connection_id}", status_code=204, dependencies=[Depends(check_write_origin)])
    def disconnect(request: Request, workspace_id: UUID, connection_id: UUID, user: str = Depends(owner)):
        """The key and the copies of its pages go. Tasks, papers and links stay."""
        one = next((one for one in store.connections.of(workspace_id) if one.id == connection_id), None)
        with session(request, user) as db:
            query(db, "SELECT disconnect_notion(%s,%s)", (workspace_id, connection_id))
            used = one is None or db.execute("SELECT notion_bot_is_used(%s) AS used", (one.bot_id,)).fetchone()["used"]
        store.chosen(workspace_id)
        if one and one.kind == "oauth" and not used:  # another team may read the same Notion with it
            revoke(store.ask_notion, store.connections.newest(one.token))
        log.info("%s disconnected Notion from the team %s", user, workspace_id)

    @router.get(path, dependencies=[Depends(manager)])
    def choices(workspace_id: UUID, connection_id: UUID, fresh: bool = False):
        one = connection(workspace_id, connection_id)
        items, partial = listing.of(one, fresh)
        chosen = {key: (choice.shown, choice.read_only) for key, choice in one.choices.items()}
        found = states(items, one.show_new, chosen)
        return {
            "revision": one.revision,
            "show_new": one.show_new,
            "partial": partial,
            "pages": [
                {**item, "shown": found[item["id"]][0], "read_only": found[item["id"]][1], "own": item["id"] in chosen}
                for item in items
            ],
        }

    @router.put(path, status_code=204, dependencies=[Depends(check_write_origin)])
    def choose(request: Request, workspace_id: UUID, connection_id: UUID, draft: Choices, user: str = Depends(manager)):
        """The whole state of the window: every page named here is as it is said, the others are as the page above them."""
        one = connection(workspace_id, connection_id)
        items, partial = listing.of(one)
        if (
            partial and draft.show_new and not one.show_new
        ):  # pages that nobody has seen here would open one after another
            raise HTTPException(
                422,
                "Notion has more here than fits in the list, so new pages cannot be shown by themselves. Choose the pages one by one",
            )
        there = {item["id"] for item in items}
        if any(page.id not in there for page in draft.pages):
            raise HTTPException(422, "Notion does not show one of these pages any more. Open the window again")
        kept = needed(items, draft.show_new, {page.id: (page.shown, page.read_only) for page in draft.pages})
        if len(kept) > MOST_ITEMS:
            raise HTTPException(
                422,
                f"Up to {MOST_ITEMS} pages can be chosen one by one. Nothing is saved: choose the pages above them instead",
            )
        with session(request, user) as db:
            query(
                db,
                "SELECT choose_notion_pages(%s,%s,%s,%s,%s,%s)",
                (
                    workspace_id,
                    connection_id,
                    draft.revision,
                    draft.show_new,
                    Jsonb(kept),
                    one.name if one.kind == "server" else None,
                ),
            )
        store.chosen(workspace_id)

    add_notion_oauth(router, prefix, owner, identity, session, check_write_origin, store)
