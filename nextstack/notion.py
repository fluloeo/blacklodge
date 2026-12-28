"""Shared Notion pages of a team: reading with a short-lived copy, and the checks that every write needs."""

import logging
import math
import re
import threading
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass, field
from functools import partial
from typing import Annotated, Literal
from urllib.parse import parse_qs, urlencode, urlsplit
from uuid import UUID

import httpx
from fastapi import Depends, HTTPException, Query
from fastapi import Request as WebRequest
from pydantic import BaseModel, ConfigDict, Field

from nextstack import notion_markup as markup
from nextstack import notion_shelf as shelf
from nextstack.notion_columns import Setups, add_notion_columns, arranged, told
from nextstack.notion_connections import Connection, Connections, settings
from nextstack.notion_oauth import ask
from nextstack.notion_values import cell_look, cell_text, rich_text, safe_url, words

API_VERSION = "2025-09-03"
POSITION_VERSION = "2026-03-11"  # the first one that puts new blocks at a given place, the beginning of a page too
MAX_BLOCKS = 4000
MAX_REQUESTS = 150
MAX_LINKS = 40  # links to other pages whose titles are asked for
MOST_ITEMS = 3000  # Notion counts every row of every table here
MOST_TABS = (
    20000  # of all connections of a team together, and more than MOST_ITEMS of each. Migration 0053 has the same number
)
READERS = 3  # requests at once for one page: Notion asks for about three a second
MAX_SECONDS = 25  # a longer page is shown in part
PAGE_ROWS = 100
FRESH_SECONDS = 60  # an older copy is shown at once and read again in the background
TRUSTED_SECONDS = 300  # the copy answers "is this block on the shared page" only while it is recent
STALE_SECONDS = 24 * 3600  # an older copy is not shown: the page is read first
RETRY_SECONDS = 15  # the pause between readings of a page that failed
WRITE_WAIT = 20  # how long an edit waits for another edit of the same block or row
FOUND_SECONDS = 120  # the list of pages open to the integration, and where a page belongs
COPIES_BYTES = 16_000_000  # copies kept in memory, measured as they are on disk: in memory they take three times more


log = logging.getLogger(__name__)
# One connection serves many requests: a new one for each takes longer than the request itself.
http = httpx.Client(timeout=15, limits=httpx.Limits(max_connections=20, keepalive_expiry=30))


def notion_id(value):
    try:
        return str(UUID(value))
    except (ValueError, TypeError, AttributeError) as error:
        raise HTTPException(502, "Notion returned an invalid identifier") from error


class KeyRefused(HTTPException):
    """Notion does not know this key any more. It is 403 and not 401 for our reader: their own session is fine."""


def request_notion(token, path, method="GET", body=None):
    """Call Notion. Repeat after 429, and after a gateway failure when the request cannot create anything twice."""
    version = POSITION_VERSION if body and "position" in body or path.startswith("oauth/") else API_VERSION
    for attempt in range(3):
        try:
            answer = http.request(
                method,
                "https://api.notion.com/v1/" + path,
                json=body,
                headers={
                    "Authorization": token if token.startswith("Basic ") else "Bearer " + token,
                    "Notion-Version": version,
                },
            )
            if answer.is_success:
                return answer.json()
        except (httpx.TransportError, ValueError) as error:
            if method == "GET" and attempt < 2 and isinstance(error, httpx.RemoteProtocolError):
                continue  # Notion closed the connection that was kept open
            raise HTTPException(502, "Notion did not confirm the request. Refresh before retrying a write.") from error
        retry = answer.headers.get("Retry-After", "")
        if attempt < 2 and (
            answer.status_code == 429 or answer.status_code in (502, 503, 504) and method in ("GET", "DELETE")
        ):
            time.sleep(min(10, int(retry)) if retry.isdecimal() else 1.5 * (attempt + 1))
            continue
        raise notion_error(answer, retry)


def notion_error(answer, retry):
    if answer.status_code == 401:
        return KeyRefused(
            403, "Notion no longer accepts the token of this site. The integration was removed or its token changed."
        )
    if answer.status_code == 403:
        return HTTPException(
            403,
            "The Notion integration may not do this. Share the page with it and allow it to "
            "read, update and insert content.",
        )
    if answer.status_code == 404:
        return HTTPException(
            404, "Notion cannot find it. It was deleted, or the page is not shared with the integration."
        )
    if answer.status_code == 409:
        return HTTPException(409, "Notion is busy with another change. Try again in a moment.")
    if answer.status_code == 429:
        return HTTPException(
            429, "Notion rate limit. Try again shortly.", headers={"Retry-After": retry} if retry.isdecimal() else None
        )
    if answer.status_code == 400:
        try:
            reason = str(answer.json().get("message", ""))[:300]
        except (ValueError, AttributeError):
            reason = ""
        return HTTPException(400, "Notion did not accept this" + (": " + reason if reason else ""))
    return HTTPException(502, "Notion request failed. Refresh the page before retrying a write.")


def editable_cell(prop):
    """What a person edits in the cell. None: this cell is edited in Notion."""
    return markup.cell_md(prop, lambda value: {"t": cell_text(value)})


def table_cell(prop, column=None):
    kind = prop.get("type")
    parts = (
        rich_text(prop.get(kind))
        if kind in ("title", "rich_text")
        else [{"text": text, "url": safe_url(text) if kind == "url" else None, "marks": []}]
        if (text := cell_text(prop))
        else []
    )
    cell = {"text": parts, "edit": editable_cell(prop)}
    return {**cell, "shown": look} if (look := cell_look(prop, column)) else cell


def table_row(page, columns):
    """One row. A row with a title and a link is also a paper that can go to the library."""
    properties = page.get("properties") or {}
    return told(
        {
            "id": notion_id(page.get("id")),
            "url": safe_url(page.get("url")),
            "cells": [table_cell(properties.get(column["name"]) or {}, column) for column in columns],
        },
        columns,
    )


def table_columns(source):
    """Columns of a data source, the title first."""
    columns = []
    for name, prop in (source.get("properties") or {}).items():
        column = {"name": name, "type": prop.get("type", "")}
        settings = prop.get(column["type"])  # of a column, or the value when these are the properties of a row
        if column["type"] == "number" and isinstance(settings, dict) and settings.get("format", "number") != "number":
            column["format"] = settings["format"]
        columns.append(column)
    return sorted(columns, key=lambda column: column["type"] != "title")


def page_title(page):
    """The title of a page or a row. For a table: its own title."""
    if isinstance(page.get("title"), list):
        return words(page["title"])
    return next(
        (cell_text(prop) for prop in (page.get("properties") or {}).values() if prop.get("type") == "title"), ""
    )


def emoji(item):
    icon = item.get("icon") or {}
    return icon.get("emoji") if icon.get("type") == "emoji" else None


def icon_picture(item):
    """An own picture instead of an emoji. The drawn icons of Notion have only a name."""
    icon = item.get("icon") or {}
    return safe_url((icon.get(icon.get("type")) or {}).get("url")) if icon.get("type") in PICTURES else None


def named(kind):
    return kind.replace("_", " ").capitalize() if isinstance(kind, str) else None


NUMBERING = {"list_start_index": "start", "list_format": "format"}
PICTURES = ("external", "file", "custom_emoji")
names = {}  # token -> the names of its integration and of the Notion where it lives


def integration_name(token, send):
    """People look for this name in the menu of a Notion page to give access."""
    return about(token, send)["name"]


def about(token, send):
    if token not in names:
        try:
            me = send(token, "users/me")
            names[token] = {
                "id": str(me.get("id") or ""),
                "name": str(me.get("name") or ""),
                "workspace": str((me.get("bot") or {}).get("workspace_name") or ""),
            }
        except HTTPException:
            return {"id": "", "name": "", "workspace": ""}
    return names[token]


def linked_id(link):
    """The page or table of a Notion link. The number after v= is only a view, p= is a page opened over a table."""
    try:
        parts = urlsplit(link.strip())
    except ValueError:
        raise HTTPException(400, "This is not a link to a Notion page or table") from None
    for text in (parse_qs(parts.query).get("p", [""])[0], parts.path):
        found = re.search(r"([0-9a-f]{32})/?$", text.lower().replace("-", ""))
        if found:
            return str(UUID(found[1]))
    raise HTTPException(400, "This is not a link to a Notion page or table")


def everything(token, send):
    """What a key can open, and whether there is more than fits. The tabs and the window of pages read the same list."""
    found, cursor = [], None
    while len(found) < MOST_ITEMS:
        answer = send(token, "search", "POST", {"page_size": 100, **({"start_cursor": cursor} if cursor else {})})
        found += answer.get("results", [])
        cursor = answer.get("next_cursor") if answer.get("has_more") else None
        if not cursor:
            break
    return found, bool(cursor)


def shared_roots(token, send):
    """Top pages and tables open to the integration, and whether there are more. What lies inside them is reached from them."""
    found, more = everything(token, send)
    pages = {notion_id(item["id"]): item for item in found if item.get("object") == "page"}
    # A table names its database. The database tells where it lies.
    tables = {
        notion_id(item["parent"]["database_id"])
        for item in found
        if item.get("object") == "data_source"
        and not item.get("in_trash")
        and not item.get("archived")
        and (item.get("parent") or {}).get("database_id")
    }
    with ThreadPoolExecutor(READERS) as readers:
        holders = dict(
            zip(
                tables,
                readers.map(lambda key: send(token, "databases/" + key).get("parent") or {}, tables),
                strict=True,
            )
        )
    roots = []
    for item in found:
        if item.get("in_trash") or item.get("archived"):
            continue
        parent, table = item.get("parent") or {}, item.get("object") == "data_source"
        if table:
            holder = holders.get(notion_id(parent.get("database_id")), {}) if parent.get("database_id") else {}
            if holder.get("block_id") or holder.get("page_id") and notion_id(holder["page_id"]) in pages:
                continue
        elif (
            parent.get("database_id")
            or parent.get("data_source_id")
            or parent.get("block_id")
            or parent.get("page_id")
            and notion_id(parent["page_id"]) in pages
        ):
            continue
        roots.append(
            {
                "id": UUID(notion_id(item["id"])),
                "title": page_title(item).strip() or "Untitled",
                "table": table,
                "icon": emoji(item),
                "created": item.get("created_time") or "",
            }
        )
    return sorted(roots, key=lambda root: (root["table"], root["created"])), more


class PageReader:
    def __init__(self, token, send):
        self.token = token
        self.send = send
        self.requests = MAX_REQUESTS
        self.blocks = MAX_BLOCKS
        self.links = MAX_LINKS
        self.deadline = time.monotonic() + MAX_SECONDS
        self.partial = False
        self.lock = threading.Lock()

    def call(self, path, method="GET", body=None):
        with self.lock:
            if self.requests <= 0 or time.monotonic() > self.deadline:
                self.partial = True
                return None
            self.requests -= 1
        return self.send(self.token, path, method, body)

    def children(self, block_id):
        """All blocks of a page. What lies inside different blocks is read at the same time."""
        nodes = []
        waiting = {partial(self.level, nodes, block_id, 0)}
        with ThreadPoolExecutor(READERS) as readers:
            running = set()
            try:
                while waiting or running:
                    running |= {readers.submit(task) for task in waiting}
                    done, running = wait(running, return_when=FIRST_COMPLETED)
                    waiting = {task for future in done for task in future.result()}
            except BaseException:
                for future in running:
                    future.cancel()
                raise
        for _, node in walk(nodes):
            if node.get("copied"):
                for _, item in walk(node.get("children") or []):
                    item.pop("edit", None)  # the text belongs to another page
        return nodes

    def level(self, nodes, block_id, depth):
        """Fill the list with the blocks right inside this one. Returns what is left to read inside them."""
        inside = []
        cursor = None
        if depth >= 5:
            self.partial = True
            return inside
        while self.blocks > 0:
            params = {"page_size": min(100, self.blocks)}
            if cursor:
                params["start_cursor"] = cursor
            response = self.call(f"blocks/{block_id}/children?" + urlencode(params))
            if response is None:
                break
            for block in response.get("results", []):
                with self.lock:
                    if self.blocks <= 0:
                        self.partial = True
                        return inside
                    self.blocks -= 1
                if block.get("in_trash") or block.get("archived"):
                    continue
                node = block_node(block)
                nodes.append(node)
                if node["type"] == "child_database":
                    inside.append(partial(self.fill_database, node))
                elif node["type"] == "link_to_page" and node.get("target"):
                    inside.append(
                        partial(self.fill_link, node, "databases" if "database_id" in block[node["type"]] else "pages")
                    )
                elif block.get("has_children") and node["type"] not in {"child_page", "link_to_page"}:
                    node["children"] = []
                    inside.append(partial(self.level, node["children"], node["id"], depth + 1))
            next_cursor = response.get("next_cursor")
            if not response.get("has_more"):
                return inside
            if not next_cursor or next_cursor == cursor:
                break
            cursor = next_cursor
        self.partial = True
        return inside

    def database(self, block_id):
        """The tables of a database. Notion does not give a linked database itself, only its views."""
        try:
            data = self.call(f"databases/{block_id}")
        except HTTPException as error:
            if error.status_code not in (400, 403, 404):
                raise
            data = {}
        if data is not None and not data.get("data_sources"):
            return self.linked(block_id)
        tables = []
        for source in (data or {}).get("data_sources", []):
            source_id = notion_id(source.get("id"))
            table = self.table(source_id, source.get("name", ""))
            if table is None:
                break
            tables.append(table)
        return tables

    def table(self, source_id, title="", query=None):
        source = self.call(f"data_sources/{source_id}")
        if source is None:
            return None
        columns = table_columns(source)
        rows = self.rows(source_id, columns, query=query)
        return rows and {
            "id": source_id,
            "title": words(source.get("title")) or title,
            "columns": columns,
            **rows,
        }

    def linked(self, block_id):
        """Tables from other places shown here through views, with the filter and the order of the view. Only for reading:
        the rows belong to the original table."""
        listed = self.call("views?" + urlencode({"database_id": block_id, "page_size": 20}))
        tables = {}
        for reference in (listed or {}).get("results", []):
            view = self.call("views/" + notion_id(reference.get("id"))) or {}
            source_id = view.get("data_source_id") and notion_id(view["data_source_id"])
            if not source_id or source_id in tables:  # a dashboard, or one more view of the same table
                continue
            query = {key: view[key] for key in ("filter", "sorts") if view.get(key)}
            try:
                table = self.table(source_id, view.get("name") or "", query)
            except HTTPException as error:
                if not query or error.status_code != 400:
                    raise
                table = self.table(source_id, view.get("name") or "")  # a filter such as "me" has no meaning here
            while table and table["next"] and len(table["rows"]) < 500:
                more = self.rows(source_id, table["columns"], table["next"], query)
                table = more and {**table, "rows": table["rows"] + more["rows"], "next": more["next"]}
            if table is None:
                break
            self.partial = self.partial or bool(table["next"])
            for row in table["rows"]:
                for cell in row["cells"]:
                    cell["edit"] = None
            tables[source_id] = {**table, "next": None, "linked": True}
        return list(tables.values())

    def root_table(self, key, title):
        """A table that lies outside any page, as the only block of its own page."""
        try:
            source = self.call(f"data_sources/{key}")
            database = notion_id((source.get("parent") or {}).get("database_id"))
        except HTTPException as error:
            if error.status_code not in (400, 404):
                raise
            database = str(key)  # the settings name the database itself
        return [
            {"id": database, "type": "child_database", "text": [], "title": title, "tables": self.database(database)}
        ]

    def rows(self, source_id, columns, cursor=None, query=None):
        body = {"page_size": PAGE_ROWS, **(query or {}), **({"start_cursor": cursor} if cursor else {})}
        found = self.call(f"data_sources/{source_id}/query", "POST", body)
        return found and {
            "rows": [table_row(page, columns) for page in found.get("results", [])],
            "next": found.get("next_cursor") if found.get("has_more") else None,
        }

    def fill_database(self, node):
        try:
            node["tables"] = self.database(node["id"])
        except HTTPException as error:
            if error.status_code not in (400, 403, 404, 502):
                raise
            self.partial = True
            node["closed"] = error.status_code != 502
        else:
            # Notion names no sources for a view of a table that the integration cannot read.
            node["closed"] = not node["tables"] and not self.partial
            if any(table.get("linked") for table in node["tables"]):
                node["copied"] = True
        if node["closed"]:
            node["integration"] = integration_name(self.token, self.send)
        return ()

    def fill_link(self, node, kind):
        """A link to a page has no title of its own. A page of many links does not spend all the requests on them."""
        with self.lock:
            self.links -= 1
            if self.links < 0:
                return ()
        try:
            node["title"] = page_title(self.call(f"{kind}/{node['target']}") or {})
        except HTTPException as error:  # closed for the integration: the link says so when it is opened
            if error.status_code not in (400, 403, 404, 502):
                raise
        return ()


def cell_texts(cells):
    """The cells of a simple table in simple markup. A row is written as a whole, so all of it has to be plain text."""
    if any(part.get("type") not in ("text", "equation") for cell in cells for part in cell):
        return [None] * len(cells)
    return [markup.rt_md(cell) if markup.rt_ok(cell) else None for cell in cells]


def block_node(block):
    """One block without its children. "edit" is its text in simple markup, when the site can change it without losses."""
    kind = block.get("type", "unsupported")
    data = block.get(kind) or {}
    file = data.get(data.get("type")) or {}
    node = {
        "id": notion_id(block.get("id")),
        "type": kind,
        "text": rich_text(data.get("rich_text") or data.get("caption")),
        # Some blocks have a formatted title. A block that Notion does not give is named by its kind.
        "title": words(title)
        if isinstance(title := data.get("title"), list)
        else title or named(data.get("block_type")),
        "name": data.get("name"),
        "url": safe_url(data.get("url") or (file.get("url") if isinstance(file, dict) else None)),
        "checked": data.get("checked"),
        "language": data.get("language"),
        "expression": data.get("expression"),
        "last_edited_at": block.get("last_edited_time"),
    }
    text, editable = markup.block_md(block)
    if editable:
        node["edit"] = text
    if emoji(data):
        node["icon"] = emoji(data)
    elif picture := icon_picture(data):
        node["picture"] = picture
    if (data.get("color") or "default") != "default":
        node["color"] = data["color"]
    if kind == "code" and data.get("caption"):
        node["caption"] = rich_text(data["caption"])
    if kind == "numbered_list_item":  # only the first item of a list says how it is numbered
        node.update({name: data[key] for key, name in NUMBERING.items() if data.get(key)})
    if kind == "column" and data.get("width_ratio"):
        node["ratio"] = data["width_ratio"]
    if kind == "video" and data.get("type") == "external":
        node["external"] = True
    if kind == "link_to_page" and data.get("type") in ("page_id", "database_id"):
        node["target"] = notion_id(data.get(data["type"]))
    if kind == "synced_block" and data.get("synced_from"):
        node["copied"] = True
    if data.get("is_toggleable"):
        node["toggle"] = True
    if kind == "table":
        node.update(column_header=bool(data.get("has_column_header")), row_header=bool(data.get("has_row_header")))
        if data.get("merged_cells"):
            node["merged"] = [
                {key: cell.get(key) for key in ("row_index", "column_index", "row_span", "column_span")}
                for cell in data["merged_cells"]
            ]
    if kind == "table_row":
        node["cells"] = [rich_text(cell) for cell in data.get("cells", [])]
        node["edits"] = cell_texts(data.get("cells", []))
    return node


@dataclass(frozen=True)
class Place:
    """A page that the team may open: through which Notion, and whether it may be changed."""

    connection: Connection
    item: dict
    read_only: bool = False

    @property
    def token(self):
        return self.connection.token


@dataclass
class Copy:
    """The last read version of one page."""

    lock: threading.Lock = field(default_factory=threading.Lock)  # guards the fields below
    loading: threading.Lock = field(default_factory=threading.Lock)  # one reading at a time
    data: dict | None = None
    read_at: float = 0
    changes: int = 0
    failed: bool = False
    tried_at: float = 0
    mark: str = ""  # of the connection that has read it
    used_at: float = 0
    size: int = 0

    def age(self):
        return time.time() - self.read_at


def walk(blocks, copied=True):
    """Every block, table and row with the list that holds it. copied: also text that is shown here from another page."""
    for block in blocks:
        yield blocks, block
        for table in (block.get("tables") or []) if copied or not block.get("copied") else []:
            yield block["tables"], table
            for row in table["rows"]:
                yield table["rows"], row
        if copied or not block.get("copied"):
            yield from walk(block.get("children") or [], copied)


def without(blocks, hidden):
    """The blocks without the pages and tables that the team has closed."""
    shown = []
    for block in blocks:
        if block["id"] in hidden or block.get("target") in hidden:
            continue
        tables = [table for table in block.get("tables") or [] if table["id"] not in hidden]
        if block.get("tables") and not tables:
            continue
        block = {**block, "tables": tables} if block.get("tables") else dict(block)
        if block.get("children"):
            block["children"] = without(block["children"], hidden)
        shown.append(block)
    return shown


class Pages:
    """Pages allowed for the teams, their copies, and requests to Notion."""

    def __init__(self, send):
        self.ask_notion = send
        self.connections = Connections()
        self.setups = Setups()
        self.seen = {}  # team -> when somebody has last looked at its Notion
        self.copies = {}
        self.found = {}  # (team, connection) -> when, mark, roots
        self.cut = {}  # (team, connection) -> whether its Notion has more than was read
        self.silent = {}  # (team, connection) -> when its list could not be read, so that it is not asked at every request
        self.places = {}  # (team, page, connection) -> when, mark, title, icon of a page inside a shared one
        self.lock = threading.Lock()
        self.looking = set()  # lists and places that are being checked again right now
        self.gone = set()  # deleted teams: nothing is read or written for them any more
        self.writers = {}  # block or row -> its lock and how many edits hold it or wait for it

    def send(self, token, path, method="GET", body=None):
        """A request to Notion. A key that has expired is renewed once, and the request is repeated: Notion has not carried it out."""
        token = self.connections.newest(token)
        try:
            return self.ask_notion(token, path, method, body)
        except KeyRefused:
            fresh = (
                None
                if token.startswith("Basic ")
                else self.connections.renew(token, lambda body: ask(self.ask_notion, "token", body))
            )
            if fresh is None:
                raise
        return self.ask_notion(fresh, path, method, body)

    @contextmanager
    def writing(self, key):
        """Edits of one block or row go one after another, so that each one sees the result of the one before.
        The lock lives in this process. With several copies of the site it has to move to PostgreSQL (an advisory lock)."""
        key = str(key)
        with self.lock:
            entry = self.writers.setdefault(key, [threading.RLock(), 0])
            entry[1] += 1
        try:
            if not entry[0].acquire(timeout=WRITE_WAIT):
                raise HTTPException(503, "Someone else is saving this right now. Try again in a moment.")
            try:
                yield
            finally:
                entry[0].release()
        finally:
            with self.lock:
                entry[1] -= 1
                if not entry[1]:
                    del self.writers[key]

    def roots(self, team, fresh=False):
        """Pages and tables that the team sees first."""
        found, failure = {}, None
        for one in self.connections.of(team):
            try:
                roots = self.discovered(team, one, fresh)
            except HTTPException as error:  # one Notion that does not answer must not close the others
                failure = failure or error
                continue
            known = {root["id"] for root in roots}
            opened = [
                {"id": key, "title": choice.title or "Untitled", "table": choice.table, "icon": None}
                for key, choice in one.choices.items()
                if choice.top and choice.shown and key not in known
            ]
            for root in [root for root in roots if one.shows(root["id"])] + opened:
                choice = one.choices.get(root["id"])
                found.setdefault(root["id"], {**root, "read_only": bool(choice and choice.read_only)})
        if failure and not found:
            raise failure
        return list(found.values())

    def partial(self, team):
        """Whether pages that should be shown by themselves may be missing: Notion has more than is read."""
        return any(one.show_new and self.cut.get((team, one.id), False) for one in self.connections.of(team))

    def discovered(self, team, one, fresh=False):
        """Everything that lies at the top of one Notion, also what the team has not opened."""
        named = [
            {"id": key, "title": label, "table": table, "icon": None}
            for table, items in ((False, one.pages), (True, one.tables))
            for key, label in items.items()
        ]
        if not one.discover:
            return named
        key = (team, one.id)
        with self.lock:
            when, mark, found = self.found.get(key, (0, None, []))
            silent = time.time() - self.silent.get(key, 0) < RETRY_SECONDS
        if mark is None and (saved := shelf.load(team, one.file("roots"), one.mark)):
            when, mark = saved["when"], one.mark
            found = [{**root, "id": UUID(root["id"])} for root in saved["roots"]]
            with self.lock:
                self.found.setdefault(key, (when, mark, found))
                self.cut.setdefault(key, saved.get("partial", False))
        usable = mark == one.mark and time.time() - when <= STALE_SECONDS
        if usable and not fresh:
            if time.time() - when > FOUND_SECONDS and not silent:
                self.later((team, one.id, "roots"), lambda: self.discovered(team, one, fresh=True))
        else:
            try:
                found, more = shared_roots(one.token, self.send)
            except HTTPException as error:
                refused = error.status_code == 403
                with self.lock:
                    self.silent[key] = time.time()
                    if refused or mark != one.mark:  # the earlier list is no longer ours
                        self.found.pop(key, None)
                if refused:
                    shelf.drop(team, one.file("roots"))
                if refused or not usable:
                    raise
                # Notion is silent for a moment: the earlier list stays, with the time when it was read.
            else:
                now = time.time()
                with self.lock:
                    self.found[key] = (now, one.mark, found)
                    self.cut[key] = more
                    self.silent.pop(key, None)
                shelf.save(
                    team,
                    one.file("roots"),
                    one.mark,
                    {"when": now, "partial": more, "roots": [{**root, "id": str(root["id"])} for root in found]},
                )
        known = {root["id"] for root in named}
        return named + [root for root in found if root["id"] not in known]

    def later(self, key, look):
        """Check again in the background. What is known stays on the screen meanwhile."""
        with self.lock:
            if key in self.looking:
                return
            self.looking.add(key)

        def run():
            try:
                look()
            except HTTPException:
                pass  # the next request tries again
            finally:
                with self.lock:
                    self.looking.discard(key)

        threading.Thread(target=run, daemon=True).start()

    def look_again(self, team, page):
        try:
            self.place(team, page, sure=True)
        except HTTPException as error:
            if error.status_code in (403, 404):  # the page is no longer inside the shared ones
                self.forget(team, page)
            raise

    def place(self, team, page, sure=False):
        """A page that the team may open: a shared one, or a page or a row inside it. The nearest page above it that the team
        has chosen decides. Reading may rely on an earlier check and repeat it in the background. A change waits for a recent one: sure."""
        failure = None
        for one in self.connections.of(team):
            try:
                return self.place_in(team, one, page, sure)
            except HTTPException as error:  # a refusal says more than "not found"
                failure = error if failure is None or failure.status_code == 404 else failure
        raise failure or HTTPException(404, "Notion page not found")

    def place_in(self, team, one, page, sure):
        roots = {root["id"]: root for root in self.discovered(team, one)}
        if sure and one.discover:
            with self.lock:
                old = time.time() - self.found.get((team, one.id), (0,))[0] > FOUND_SECONDS
                old = old and time.time() - self.silent.get((team, one.id), 0) > RETRY_SECONDS
            if old:
                roots = {root["id"]: root for root in self.discovered(team, one, fresh=True)}
        choice = one.choices.get(page)
        if choice and not choice.shown or not choice and page in roots and not one.show_new:
            raise HTTPException(404, "Notion page not found")
        if page in roots:
            return Place(one, roots[page], bool(choice and choice.read_only))
        if choice and choice.table:
            return Place(
                one, {"id": page, "title": choice.title or "Table", "table": True, "icon": None}, choice.read_only
            )
        key = (team, page, one.id)
        with self.lock:
            when, mark, item = self.places.get(key, (0, None, None))
        if mark is None and (saved := shelf.load(team, one.file(f"place-{page}"), one.mark)):
            when, mark, item = saved["when"], one.mark, {**saved["item"], "id": page}
            with self.lock:
                self.places.setdefault(key, (when, mark, item))
        if not sure and mark == one.mark and FOUND_SECONDS < time.time() - when <= STALE_SECONDS:
            self.later((team, page), lambda: self.look_again(team, page))
        elif mark != one.mark or time.time() - when > FOUND_SECONDS:
            # What is known about the pages above: open or not, and only for reading or not.
            above = {
                **{str(root): (one.show_new, False) for root in roots},
                **{str(known): (item.shown, item.read_only) for known, item in one.choices.items()},
            }
            try:
                item = self.inner_page(one.token, page, above)
            except HTTPException as error:
                item = error.status_code in (400, 404) and one.discover and self.linked_root(one, page, above)
                if not item:
                    raise
            with self.lock:
                self.places[key] = (time.time(), one.mark, item)
            shelf.save(
                team, one.file(f"place-{page}"), one.mark, {"when": time.time(), "item": {**item, "id": str(page)}}
            )
        return Place(one, item, bool(item.get("read_only")))

    def linked_root(self, one, key, above):
        """A linked database opened by its own link. Notion tells only its views, and where it stands when it stands on a page."""
        try:
            views = (
                self.send(one.token, "views?" + urlencode({"database_id": str(key), "page_size": 1})).get("results")
                or []
            )
            view = self.send(one.token, "views/" + notion_id(views[0]["id"])) if views else {}
        except HTTPException:
            return None
        hidden = one.hidden()
        if not view or str(key) in hidden or view.get("data_source_id") and notion_id(view["data_source_id"]) in hidden:
            return None
        item = {"id": key, "title": view.get("name") or "Table", "table": True, "icon": None}
        try:
            found = self.climb(one.token, self.send(one.token, f"blocks/{key}"), above)
            return {**item, "read_only": found[1]} if found[0] else None
        except HTTPException as error:
            # Nobody knows whose it is. It opens only where nothing is closed.
            return item if error.status_code in (400, 404) and one.show_new and not hidden else None

    def climb(self, token, item, above):
        """Go up until a page about which the team has decided: whether it is shown, and whether only for reading."""
        for _ in range(20):
            own = str(item.get("id") or "")
            if own in above:
                return above[own]
            parent = item.get("parent") or {}
            kinds = [key for key in ("page_id", "block_id", "database_id", "data_source_id") if parent.get(key)]
            for key in reversed(kinds):  # a row names its table and its database: the table is nearer
                if notion_id(parent[key]) in above:
                    return above[notion_id(parent[key])]
            if not kinds:
                break
            path = {
                "page_id": "pages/",
                "block_id": "blocks/",
                "database_id": "databases/",
                "data_source_id": "data_sources/",
            }
            item = self.send(token, path[kinds[0]] + notion_id(parent[kinds[0]]))
        raise HTTPException(404, "Notion page not found")

    def inner_page(self, token, page, above):
        """It must lie inside one of the pages or tables that are open to the team."""
        first = self.send(token, f"pages/{page}")
        if first.get("in_trash") or first.get("archived"):
            raise HTTPException(404, "Notion page not found")
        shown, read_only = self.climb(token, first, above)
        if not shown:
            raise HTTPException(404, "Notion page not found")
        return {
            "id": page,
            "title": page_title(first).strip() or "Untitled",
            "table": False,
            "icon": emoji(first),
            "read_only": read_only,
        }

    def find(self, team, link):
        """The page to open for a Notion link: a page itself, or for a table the page that shows it."""
        key, connected = linked_id(link), self.connections.of(team)
        if not connected:
            raise HTTPException(404, "No Notion pages have been shared with this team")
        roots = {str(root["id"]) for root in self.roots(team, fresh=True)}
        try:
            return self.place(team, UUID(key)).item["id"]
        except HTTPException as error:
            if error.status_code not in (400, 403, 404):
                raise
        for one in connected:
            if key in one.hidden():
                continue
            try:
                item = self.send(one.token, "databases/" + key)
                for source in item.get("data_sources") or []:
                    if notion_id(source["id"]) in roots:
                        return source["id"]
                    if notion_id(source["id"]) in one.hidden():
                        raise HTTPException(404, "Notion page not found")
                for _ in range(20):
                    parent = item.get("parent") or {}
                    if parent.get("page_id"):
                        return self.place(team, UUID(notion_id(parent["page_id"]))).item["id"]
                    if not parent.get("block_id"):
                        break
                    item = self.send(one.token, "blocks/" + notion_id(parent["block_id"]))
            except HTTPException as error:
                if error.status_code not in (400, 403, 404):
                    raise
        name = integration_name(connected[0].token, self.send) if len(connected) == 1 else ""
        raise HTTPException(
            404,
            f"Notion does not show this to {'“' + name + '”' if name else 'the integration of the site'}. "
            "The page, or the original table when this is a linked view, may be private or lie outside "
            "of the teamspace that the integration was given.",
        )

    def may_change(self, team, page):
        """Before any route that writes, also one that would find nothing to do."""
        if (
            any(choice.read_only for one in self.connections.of(team) for choice in one.choices.values())
            and self.place(team, page).read_only
        ):
            raise HTTPException(403, "This page is open here only for reading")

    def integration(self, team, page):
        """The token for a page that the team may open."""
        return self.place(team, page).token

    def copy(self, team, page):
        with self.lock:
            known = self.copies.get((team, page))
        if known is None:
            known = Copy()
            for one in self.connections.of(team):
                saved = shelf.load(team, page, one.mark)
                if saved and time.time() - saved["read_at"] < STALE_SECONDS:
                    known.data, known.read_at, known.mark, known.size = (
                        saved["page"],
                        saved["read_at"],
                        one.mark,
                        shelf.size(team, page),
                    )
                    break
            with self.lock:
                known = self.copies.setdefault((team, page), known)
        return known

    def keep(self, team, page, copy):
        """Under the lock of the copy, so that an older version never replaces a newer one on disk."""
        if copy.data is None or team in self.gone:
            shelf.drop(team, page)
            copy.size = 0
        else:
            shelf.save(team, page, copy.mark, {"read_at": copy.read_at, "page": copy.data})
            copy.size = shelf.size(team, page)

    def tidy(self):
        """The copies that nobody has opened for the longest time stay only on disk."""
        with self.lock:
            much = sum(copy.size for copy in self.copies.values()) - COPIES_BYTES
            for key, copy in sorted(self.copies.items(), key=lambda pair: pair[1].used_at) if much > 0 else ():
                if much <= 0:
                    break
                if copy.size and time.time() - copy.used_at > FRESH_SECONDS and not copy.loading.locked():
                    much -= copy.size
                    del self.copies[key]

    def chosen(self, team):
        """The team has chosen its pages or connected a Notion: every earlier permission is checked again."""
        self.connections.forget(team)
        marks = {one.mark for one in self.connections.of(team)}
        with self.lock:
            for key in [key for key in self.places if key[0] == team]:
                del self.places[key]
            for key in [key for key, (_, mark, _) in self.found.items() if key[0] == team and mark not in marks]:
                del self.found[key]
            copies = [(page, copy) for (owner, page), copy in self.copies.items() if owner == team]
        shelf.keep_only(team, marks)
        for _, copy in copies:
            with copy.lock:
                if copy.mark not in marks:
                    copy.data, copy.read_at, copy.size = None, 0, 0
                    copy.changes += 1  # what is being read right now is not kept either

    def load(self, team, page):
        copy = self.copy(team, page)
        asked = time.time()
        with copy.loading:
            if copy.data is not None and copy.read_at >= asked:
                return  # someone else has just read it
            changes = copy.changes
            copy.tried_at = asked
            try:
                place = self.place(team, page, sure=True)
                item, reader = place.item, PageReader(place.token, self.send)
                blocks = reader.root_table(page, item["title"]) if item["table"] else reader.children(str(page))
            except HTTPException as error:
                copy.failed = True
                if error.status_code in (403, 404) and self.refused(team, page):
                    self.forget(team, page)
                raise
            with copy.lock:
                if copy.changes != changes:
                    copy.read_at = 0  # edited or closed meanwhile: this reading may be older than that
                    return
                copy.data = {"title": item["title"], "icon": item["icon"], "blocks": blocks, "partial": reader.partial}
                copy.read_at, copy.failed, copy.mark = time.time(), False, place.connection.mark
                self.keep(team, page, copy)
        self.tidy()

    def read(self, team, page, fresh=False):
        """The page, and whether a newer version is being read."""
        place = self.place(team, page)
        copy = self.copy(team, page)
        copy.used_at = time.time()
        # read_at is 0 when the page was edited while it was being read: what is here has the edit, so it may be shown.
        old = copy.age() > STALE_SECONDS and (copy.read_at or copy.failed)
        data = None if fresh or old or copy.mark != place.connection.mark else copy.data
        waits = copy.failed and time.time() - copy.tried_at < RETRY_SECONDS
        if data and copy.age() > FRESH_SECONDS and not waits and not copy.loading.locked():
            threading.Thread(target=self.refresh, args=(team, page), daemon=True).start()
        while data is None:  # an edit may drop the copy right after it is read
            self.load(team, page)
            data = copy.data
        if hidden := place.connection.hidden():
            data = {**data, "blocks": without(data["blocks"], hidden)}
        data = {**data, "blocks": arranged(data["blocks"], self.setups.of(team))}
        with copy.lock:
            return {
                **data,
                "read_only": place.read_only,
                "synced_at": int(copy.read_at * 1000) or None,
                "stale": copy.failed,
                "updating": copy.age() > FRESH_SECONDS,
                # After a failure Notion is not asked at once again, so the page need not ask either.
                "retry_after": max(3, math.ceil(copy.tried_at + RETRY_SECONDS - time.time())) if copy.failed else 3,
            }

    def refresh(self, team, page):
        try:
            self.load(team, page)
        except HTTPException:
            pass  # the old copy stays, marked as stale

    def refused(self, team, page):
        """Whether Notion closed the page itself, and not one of the things on it."""
        try:
            place = self.place(team, page)
            token = place.token
            if place.item["table"]:
                try:
                    self.send(token, f"data_sources/{page}")
                except HTTPException as error:
                    if error.status_code not in (400, 404):
                        raise
                    self.send(token, f"databases/{page}")  # the settings name the database itself
            else:
                self.send(token, f"pages/{page}")
        except HTTPException as error:
            return error.status_code in (403, 404)
        return False

    def forget(self, team, page):
        """Access was withdrawn: nothing that was read before is shown any more."""
        # The permission goes first: otherwise a request in between would read the page once more and keep it.
        connected = self.connections.of(team)
        for one in connected:
            shelf.drop(team, one.file(f"place-{page}"))
            shelf.drop(team, one.file("roots"))
        with self.lock:
            for one in connected:
                self.places.pop((team, page, one.id), None)
                self.found.pop((team, one.id), None)
        copy = self.copy(team, page)
        with copy.lock:
            copy.data, copy.read_at = None, 0
            copy.changes += 1
            self.keep(team, page, copy)

    def change(self, team, page, edit=None):
        """Repeat a confirmed edit in the copy. Without an edit the page is read again next time."""
        copy = self.copy(team, page)
        with copy.lock:
            copy.changes += 1
            if copy.data is None:
                return
            if edit is None:
                copy.data = None
                self.keep(team, page, copy)
                return
            data = deepcopy(copy.data)
            edit(data["blocks"])
            copy.data = data
            self.keep(team, page, copy)

    def keep_fresh(self, stop, seconds):
        """Read the shared pages again from time to time, and the inner ones that were opened during the last day."""
        while True:
            try:
                teams = {UUID(key) for key in settings()}
            except (HTTPException, ValueError):
                teams = set()
            # Other teams only when somebody has looked at their Notion during the last day.
            for team in teams | {team for team, when in list(self.seen.items()) if time.time() - when < 24 * 3600}:
                if team in self.gone or stop.is_set():
                    continue
                try:
                    pages = [root["id"] for root in self.roots(team, fresh=True)]
                except HTTPException:
                    continue
                except Exception:  # the database does not answer: the next time
                    log.exception("The Notion pages of a team were not listed")
                    continue
                with self.lock:
                    pages += [
                        page
                        for (owner, page), copy in self.copies.items()
                        if owner == team and page not in pages and time.time() - copy.used_at < 24 * 3600
                    ]
                for page in pages[:50]:
                    if stop.is_set():
                        return
                    if self.copy(team, page).age() > min(FRESH_SECONDS, seconds):
                        try:
                            self.refresh(team, page)
                        except Exception:  # one odd page must not stop the others
                            log.exception("A Notion page was not read again")
            if stop.wait(seconds):
                return

    def call(self, team, page, path, method="GET", body=None):
        change = method != "GET" and not path.endswith("/query")
        place = self.place(team, page, sure=method != "GET")
        if change and place.read_only:
            raise HTTPException(403, "This page is open here only for reading")
        if (
            place.connection.choices
            and (hidden := place.connection.hidden())
            and hidden & set(re.findall(r"[0-9a-f-]{36}", path))
        ):
            raise HTTPException(404, "Not found on this shared page")
        token = place.token
        changed = re.fullmatch(r"(?:blocks|pages)/([0-9a-f-]{36})", path) if method in ("PATCH", "DELETE") else None
        if not changed:
            return self.send(token, path, method, body)
        with self.writing(changed[1]):
            return self.send(token, path, method, body)

    def known(self, team, page):
        copy = self.copy(team, page)
        with copy.lock:
            if copy.data is None or copy.age() > TRUSTED_SECONDS:
                return set()
            return {item["id"] for _, item in walk(copy.data["blocks"], copied=False)}

    def check_inside(self, team, page, item):
        """The integration can reach pages of other teams. Refuse everything that is not on this shared page itself."""
        known = self.known(team, page)
        for _ in range(12):
            parent = item.get("parent") or {}
            if any(
                parent.get(key) and notion_id(parent[key]) == str(page) for key in ("database_id", "data_source_id")
            ):
                return  # a table shared by itself
            # A row names both its data source and its database. The database leads to the page.
            kind = next(
                (key for key in ("page_id", "block_id", "database_id", "data_source_id") if parent.get(key)), None
            )
            if kind is None:
                break
            key = notion_id(parent[kind])
            if key == str(page) or key in known and kind != "page_id":
                return
            if kind == "page_id":  # another page, with its own access rules
                break
            path = {"block_id": "blocks/", "database_id": "databases/", "data_source_id": "data_sources/"}[kind]
            item = self.call(team, page, path + key)
        raise HTTPException(404, "Not found on this shared page")


class SimpleTable(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    kind: Literal["simple"]
    columns: int = Field(strict=True, ge=1, le=10)
    rows: int = Field(strict=True, ge=1, le=20)
    header: bool = True


class DatabaseTable(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    kind: Literal["database"]
    title: str = Field(min_length=1, max_length=120)
    columns: list[Annotated[str, Field(min_length=1, max_length=80)]] = Field(default_factory=list, max_length=9)


def table_request(page, draft):
    text = lambda content: {"type": "text", "text": {"content": content}}
    if isinstance(draft, DatabaseTable):
        names = [name.strip() for name in draft.columns]
        if any(not name or "\x00" in name for name in names) or "\x00" in draft.title:
            raise HTTPException(422, "Enter valid column names and title")
        if len({name.casefold() for name in ["Name", *names]}) != len(names) + 1:
            raise HTTPException(422, "Column names must be unique. Name is the title column.")
        properties = {"Name": {"title": {}}, **{name: {"rich_text": {}} for name in names}}
        return (
            "databases",
            "POST",
            {
                "parent": {"type": "page_id", "page_id": str(page)},
                "title": [text(draft.title)],
                "is_inline": True,
                "initial_data_source": {"properties": properties},
            },
        )
    rows = [
        {
            "type": "table_row",
            "table_row": {
                "cells": [
                    [text(f"Column {column + 1}")] if draft.header and row == 0 else []
                    for column in range(draft.columns)
                ]
            },
        }
        for row in range(draft.rows)
    ]
    return (
        f"blocks/{page}/children",
        "PATCH",
        {
            "children": [
                {
                    "type": "table",
                    "table": {
                        "table_width": draft.columns,
                        "has_column_header": draft.header,
                        "has_row_header": False,
                        "children": rows,
                    },
                }
            ]
        },
    )


class NotionText(BaseModel):
    text: str = Field(min_length=1, max_length=10000, pattern=r"^[^\x00]+$")


class NotionEdit(NotionText):
    expected_edited_at: str = Field(min_length=1, max_length=64)


def paragraph_text(value):
    return [{"type": "text", "text": {"content": value[i : i + 2000]}} for i in range(0, len(value), 2000)]


class TabOrder(BaseModel):
    """page: whose parts are ordered. Without it the row of pages is."""

    page: UUID | None = None
    items: Annotated[list[UUID | Literal["text"]], Field(max_length=MOST_TABS)]


def add_notion_routes(router, identity, check_write_origin, send):
    from nextstack.api import Identity
    from nextstack.notion_choices import add_notion_choices
    from nextstack.notion_edits import add_notion_edits
    from nextstack.notion_tables import add_notion_tables
    from nextstack.task_descriptions import scoped

    prefix = "/workspaces/{workspace_id}/notion"
    store = Pages(send)

    def member(request: WebRequest, workspace_id: UUID, user: Identity = Depends(identity)):
        # Release the database connection before calling the Notion API.
        with request.app.state.pool.connection() as db, db.transaction():
            db.execute("SELECT set_config('blacklodge.user_id', %s, true)", (user.id,))
            found = db.execute(
                "SELECT role FROM memberships WHERE workspace_id = %s AND user_id = %s", (workspace_id, user.id)
            ).fetchone()
        if found is None:
            raise HTTPException(404, "Workspace not found")
        store.seen[workspace_id] = time.time()
        if request.method != "GET" and (page := request.path_params.get("page_id")):
            store.may_change(workspace_id, UUID(str(page)))
        return user.id

    writes = [Depends(check_write_origin), Depends(member)]

    @router.post(prefix + "/pages/{page_id}/text", status_code=201, dependencies=writes)
    def append_text(workspace_id: UUID, page_id: UUID, draft: NotionText):
        data = {"children": [{"type": "paragraph", "paragraph": {"rich_text": paragraph_text(draft.text)}}]}
        response = store.call(workspace_id, page_id, f"blocks/{page_id}/children", "PATCH", data)
        store.change(workspace_id, page_id)
        result = (response.get("results") or [{}])[0]
        return {"id": notion_id(result.get("id"))}

    @router.patch(prefix + "/pages/{page_id}/text/{block_id}", dependencies=writes)
    def edit_text(workspace_id: UUID, page_id: UUID, block_id: UUID, draft: NotionEdit):
        path = f"blocks/{block_id}"
        with store.writing(block_id):
            current = store.call(workspace_id, page_id, path)
            if current.get("type") != "paragraph" or current.get("archived") or current.get("in_trash"):
                raise HTTPException(404, "Paragraph not found on this shared page")
            store.check_inside(workspace_id, page_id, current)
            if current.get("last_edited_time") != draft.expected_edited_at:
                raise HTTPException(409, "Paragraph changed. Read it again before editing.")
            result = store.call(
                workspace_id, page_id, path, "PATCH", {"paragraph": {"rich_text": paragraph_text(draft.text)}}
            )
        store.change(workspace_id, page_id)
        return {"id": notion_id(result.get("id")), "last_edited_at": result.get("last_edited_time")}

    def order(request, workspace_id, user, place):
        """The tabs as the team has put them. What is not named there comes after them."""
        with scoped(request.app.state.pool, workspace_id, user) as db:
            found = db.execute(
                "SELECT items FROM notion_orders WHERE workspace_id = %s AND place = %s", (workspace_id, str(place))
            ).fetchone()
        return found["items"] if found else []

    @router.get(prefix)
    def pages(request: WebRequest, workspace_id: UUID, fresh: bool = False, user: str = Depends(member)):
        places = {item: index for index, item in enumerate(order(request, workspace_id, user, "pages"))}
        roots = sorted(store.roots(workspace_id, fresh), key=lambda root: places.get(str(root["id"]), len(places)))
        return {
            "pages": [{key: root[key] for key in ("id", "title", "table", "icon", "read_only")} for root in roots],
            "partial": store.partial(workspace_id),
        }

    @router.put(prefix + "/order", status_code=204, dependencies=[Depends(check_write_origin)])
    def set_order(request: WebRequest, workspace_id: UUID, draft: TabOrder, user: str = Depends(member)):
        items = list(dict.fromkeys(str(item) for item in draft.items))
        if draft.page:
            store.place(workspace_id, draft.page)  # only a page that the team may open
        with scoped(request.app.state.pool, workspace_id, user) as db:
            db.execute(
                """INSERT INTO notion_orders (workspace_id, place, items) VALUES (%s, %s, %s)
                          ON CONFLICT (workspace_id, place) DO UPDATE SET items = excluded.items
                          WHERE notion_orders.items IS DISTINCT FROM excluded.items""",
                (workspace_id, str(draft.page or "pages"), items),
            )

    @router.get(prefix + "/find", dependencies=[Depends(member)])
    def find(workspace_id: UUID, link: Annotated[str, Query(min_length=1, max_length=2000)]):
        return {"id": store.find(workspace_id, link)}

    @router.get(prefix + "/papers", dependencies=[Depends(member)])
    def papers(workspace_id: UUID):
        """Rows with a link, from every table on the shared pages."""
        found = {}
        for root in store.roots(workspace_id):
            for _, block in walk(store.read(workspace_id, root["id"])["blocks"]):
                for table in block.get("tables") or []:
                    for row in table["rows"]:
                        if "paper" in row:
                            found[row["id"]] = {
                                **row["paper"],
                                "table": table["title"] or block.get("title") or "Notion",
                            }
        return {"papers": list(found.values())}

    @router.get(prefix + "/pages/{page_id}")
    def page(request: WebRequest, workspace_id: UUID, page_id: UUID, fresh: bool = False, user: str = Depends(member)):
        return {**store.read(workspace_id, page_id, fresh), "order": order(request, workspace_id, user, page_id)}

    @router.post(prefix + "/pages/{page_id}/tables", status_code=201, dependencies=writes)
    def create_table(workspace_id: UUID, page_id: UUID, draft: SimpleTable | DatabaseTable):
        path, method, payload = table_request(page_id, draft)
        response = store.call(workspace_id, page_id, path, method, payload)
        store.change(workspace_id, page_id)
        result = (response.get("results") or [{}])[0] if draft.kind == "simple" else response
        return {"id": notion_id(result.get("id"))}

    add_notion_columns(router, prefix, member, check_write_origin, store)
    add_notion_choices(router, prefix, member, identity, check_write_origin, store)
    add_notion_edits(router, prefix, member, check_write_origin, store)
    add_notion_tables(router, prefix, member, check_write_origin, store)
    return store
