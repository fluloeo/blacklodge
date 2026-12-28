"""A small Notion in memory for the tests: enough of its API for the team pages. No network."""

from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

PAGE = "7edca322-ad52-4fc0-94e9-65bf7e5fc4a2"
SECRET_PAGE = "9d1c4a60-1111-4c1e-9b1c-0a4b7a1f2e33"  # shared with the integration, not with the team
DATABASE = "7a480ce2-d034-4b48-81d0-811a3803329d"
DATA_SOURCE = "ee13bf32-3014-4138-8084-063443c6cc95"
TOKEN = "synthetic-notion-token"


def text(value, **fields):
    return [{"type": "text", "plain_text": value, "text": {"content": value}, **fields}]


def refusal(status, detail):
    from fastapi import HTTPException  # here, so that the file loads without the packages of nextstack

    return HTTPException(status, detail)


def stored(parts):
    """Rich text from a request, in the form in which Notion returns it."""
    return [
        {
            **part,
            "plain_text": part["equation"]["expression"] if part.get("type") == "equation" else part["text"]["content"],
            "href": ((part.get("text") or {}).get("link") or {}).get("url"),
        }
        for part in parts
    ]


class FakeNotion:
    titles = {PAGE: "Notebook", SECRET_PAGE: "Secret"}  # the pages of the first level

    def __init__(self, rows=1, bot="bot", workspace=None):
        self.calls, self.bot, self.workspace = [], bot, workspace
        self.blocks = {}  # id -> block with its parent
        self.order = {}  # parent id -> ids
        self.rows = {}
        self.sources = {}  # data source id -> database id, title, properties
        self.views = {}  # views of linked databases
        self.fail = []  # errors for the next calls
        self.edited = 0
        add = self.add
        self.heading = add(PAGE, "heading_1", {"rich_text": text("Experiment log")})
        self.paragraph = add(
            PAGE, "paragraph", {"rich_text": text("Notes and measurements", annotations={"bold": True})}
        )
        add(PAGE, "bulleted_list_item", {"rich_text": text("Collect baselines")})
        add(PAGE, "bulleted_list_item", {"rich_text": text("Compare token pruning")})
        self.todo = add(PAGE, "to_do", {"rich_text": text("Save the report"), "checked": True})
        self.toggle = add(PAGE, "toggle", {"rich_text": text("Protocol")})
        self.nested = add(self.toggle, "paragraph", {"rich_text": text("Three repeated runs")})
        self.colored = add(PAGE, "paragraph", {"rich_text": text("Coloured", annotations={"color": "red"})})
        add(PAGE, "equation", {"expression": "E = mc^2"})
        add(PAGE, "bookmark", {"url": "https://example.org/study", "caption": text("Reference")})
        self.code = add(PAGE, "code", {"rich_text": text("print('result')"), "language": "python"})
        add(PAGE, "image", {"type": "external", "external": {"url": "javascript:alert(1)"}, "caption": []})
        self.table = add(PAGE, "table", {"has_column_header": True})
        add(self.table, "table_row", {"cells": [text("Method"), text("Result")]})
        add(self.table, "table_row", {"cells": [text("Baseline"), text("50 ms")]})
        add(PAGE, "child_database", {"title": "Reading list"}, DATABASE)
        self.sources[DATA_SOURCE] = {
            "database": DATABASE,
            "title": "Articles",
            "properties": {
                "Score": {"type": "number"},
                "Name": {"type": "title"},
                "Link": {"type": "url"},
                "Read": {"type": "checkbox"},
                "Tags": {"type": "multi_select"},
                "Comment": {"type": "rich_text"},
                "Total": {"type": "formula"},
            },
        }
        self.row_ids = [
            self.add_row(
                DATA_SOURCE,
                {
                    "Name": text("Vision Transformers" if not i else f"Paper {i}"),
                    "Score": i,
                    "Link": f"https://example.org/{i}.pdf",
                    "Comment": text(f"Comment {i}"),
                },
            )
            for i in range(rows)
        ]
        self.child_page = add(PAGE, "child_page", {"title": "Private drafts"})
        self.in_child_page = add(self.child_page, "paragraph", {"rich_text": text("Drafts")}, parent="page_id")
        self.secret = add(SECRET_PAGE, "paragraph", {"rich_text": text("Another team")})

    def add(self, holder, kind, data, key=None, parent=None, after=None):
        key = key or str(uuid4())
        parent = parent or ("page_id" if holder in self.titles else "block_id")
        self.blocks[key] = {
            "object": "block",
            "id": key,
            "type": kind,
            "has_children": False,
            "in_trash": False,
            "parent": {"type": parent, parent: holder},
            "last_edited_time": "2026-01-01T12:00:00.000Z",
            kind: data,
        }
        ids = self.order.setdefault(holder, [])
        ids.insert(ids.index(after) + 1 if after else len(ids), key)
        if holder in self.blocks:
            self.blocks[holder]["has_children"] = True
        return key

    def add_row(self, source, values):
        key = str(uuid4())
        empty = {"title": [], "rich_text": [], "multi_select": [], "checkbox": False}
        properties = {}
        for name, column in self.sources[source]["properties"].items():
            kind = column["type"]
            properties[name] = {"type": kind, kind: values.get(name, empty.get(kind))}
        self.rows[key] = {
            "object": "page",
            "id": key,
            "url": "https://www.notion.so/" + key.replace("-", ""),
            "in_trash": False,
            "parent": {
                "type": "data_source_id",
                "data_source_id": source,
                "database_id": self.sources[source]["database"],
            },
            "properties": properties,
        }
        return key

    def send(self, token, path, method="GET", body=None):
        assert token == TOKEN
        self.calls.append((path, method, body))
        if self.fail:
            raise refusal(*self.fail.pop(0))
        url = urlsplit(path)
        kind, _, rest = url.path.partition("/")
        key, _, action = rest.partition("/")
        query = {name: values[0] for name, values in parse_qs(url.query).items()}
        return getattr(self, "request_" + kind)(key, action, method, body or {}, query)

    def found(self, items, key):
        if key not in items:
            raise refusal(404, "Notion cannot find it")
        return items[key]

    def slice(self, items, size, cursor):
        start = int(cursor or 0)
        more = start + size < len(items)
        return {
            "results": items[start : start + size],
            "has_more": more,
            "next_cursor": str(start + size) if more else None,
        }

    def blocks_children(self, key, method, body, query):
        if method == "GET":
            items = [self.blocks[item] for item in self.order.get(key, []) if not self.blocks[item]["in_trash"]]
            return self.slice(items, int(query.get("page_size", 100)), query.get("start_cursor"))
        where = body.get("position") or {}
        after, made = body.get("after") or (where.get("after_block") or {}).get("id"), []
        first = where.get("type") == "start"
        for child in body["children"]:
            data = dict(child[child["type"]])
            rows = data.pop("children", [])
            if "rich_text" in data:
                data["rich_text"] = stored(data["rich_text"])
            after = self.add(key, child["type"], data, after=after)
            if first:
                ids = self.order[key]
                ids.insert(0, ids.pop())
                first = False
            for row in rows:
                self.add(after, "table_row", {"cells": [stored(cell) for cell in row["table_row"]["cells"]]})
            made.append(after)
        ids = self.order[key]
        return {"results": [self.blocks[item] for item in (ids[ids.index(made[0]) :] if body.get("after") else made)]}

    def request_users(self, key, action, method, body, query):
        return {
            "object": "user",
            "id": self.bot,
            "type": "bot",
            "name": "html",
            "bot": {"owner": {"type": "workspace", "workspace": True}, "workspace_name": self.workspace},
        }

    def request_blocks(self, key, action, method, body, query):
        if action == "children":
            return self.blocks_children(key, method, body, query)
        block = self.found(self.blocks, key)
        if method == "DELETE":
            block["in_trash"] = True
        elif method == "PATCH":
            block["in_trash"] = body.get("in_trash", block["in_trash"])
            change = dict(body.get(block["type"], {}))
            if "rich_text" in change:
                change["rich_text"] = stored(change["rich_text"])
            if "cells" in change:
                change["cells"] = [stored(cell) for cell in change["cells"]]
            block[block["type"]] = {**block[block["type"]], **change}
            self.edited += 1
            block["last_edited_time"] = f"2026-01-01T13:{self.edited:02}:00.000Z"
        return block

    def page(self, key):
        block = self.blocks.get(key)
        title = block["child_page"]["title"] if block else self.titles[key]
        return {
            "object": "page",
            "id": key,
            "parent": block["parent"] if block else {"type": "workspace", "workspace": True},
            "in_trash": bool(block and block["in_trash"]),
            "icon": {"type": "emoji", "emoji": "📓"} if key == PAGE and PAGE in self.titles else None,
            "created_time": "2026-01-01",
            "properties": {"title": {"type": "title", "title": text(title)}},
        }

    def request_search(self, key, action, method, body, query):
        pages = [
            self.page(key)
            for key in (*self.titles, *(key for key, block in self.blocks.items() if block["type"] == "child_page"))
        ]
        tables = [
            {
                "object": "data_source",
                "id": key,
                "title": text(source["title"]),
                "created_time": "2026-01-02",
                "parent": {"type": "database_id", "database_id": source["database"]},
            }
            for key, source in self.sources.items()
        ]
        return self.slice(pages + [*self.rows.values()] + tables, body.get("page_size", 100), body.get("start_cursor"))

    def add_root_table(self, title, properties):
        """A table that lies in the workspace itself, not on a page."""
        database, source = str(uuid4()), str(uuid4())
        self.blocks[database] = {
            "id": database,
            "type": "child_database",
            "in_trash": False,
            "parent": {"type": "workspace", "workspace": True},
        }
        self.sources[source] = {"database": database, "title": title, "properties": properties}
        return database, source

    def add_linked(self, page, title, source, **view):
        """A linked database: a view of a table from another place. Notion does not give the database itself."""
        key, view_id = str(uuid4()), str(uuid4())
        if page:
            self.add(page, "child_database", {"title": title}, key)
        self.views[view_id] = {
            "object": "view",
            "id": view_id,
            "parent": {"type": "database_id", "database_id": key},
            "name": title,
            "type": "table",
            "data_source_id": source,
            **view,
        }
        return key, view_id

    def request_views(self, key, action, method, body, query):
        if key:
            return self.found(self.views, key)
        return {
            "has_more": False,
            "results": [
                {"object": "view", "id": item}
                for item, view in self.views.items()
                if view["parent"]["database_id"] == query["database_id"]
            ],
        }

    def request_databases(self, key, action, method, body, query):
        if method == "POST":
            key, source = str(uuid4()), str(uuid4())
            title = body["title"][0]["text"]["content"]
            self.add(body["parent"]["page_id"], "child_database", {"title": title}, key)
            self.sources[source] = {
                "database": key,
                "title": title,
                "properties": {
                    name: {"type": next(iter(column)), **column}
                    for name, column in body["initial_data_source"]["properties"].items()
                },
            }
            return {
                "id": key,
                "url": "https://www.notion.so/" + key.replace("-", ""),
                "data_sources": [{"id": source, "name": title}],
            }
        if any(view["parent"]["database_id"] == key for view in self.views.values()):
            raise refusal(404, "Notion cannot find it")
        block = self.found(self.blocks, key)
        if method == "PATCH":
            block["in_trash"] = body.get("in_trash", block["in_trash"])
            if "title" in body:
                for source in self.sources.values():
                    if source["database"] == key:
                        source["title"] = body["title"][0]["text"]["content"]
        return {
            "id": key,
            "parent": block["parent"],
            "data_sources": [
                {"id": source, "name": data["title"]}
                for source, data in self.sources.items()
                if data["database"] == key
            ],
        }

    def request_data_sources(self, key, action, method, body, query):
        source = self.found(self.sources, key)
        if action == "query":
            rows = [row for row in self.rows.values() if row["parent"]["data_source_id"] == key and not row["in_trash"]]
            if wanted := body.get("filter"):  # only {"property": …, "checkbox": {"equals": …}}
                rows = [
                    row
                    for row in rows
                    if row["properties"][wanted["property"]]["checkbox"] == wanted["checkbox"]["equals"]
                ]
            return self.slice(rows, body.get("page_size", 100), body.get("start_cursor"))
        if method == "PATCH":
            for name, column in body["properties"].items():
                old = source["properties"].pop(name, None)
                if column is None:
                    for row in self.rows.values():
                        row["properties"].pop(name, None)
                elif "name" in column:
                    source["properties"][column["name"]] = old
                    for row in self.rows.values():
                        if name in row["properties"]:
                            row["properties"][column["name"]] = row["properties"].pop(name)
                else:
                    source["properties"][name] = {"type": next(iter(column)), **column}
        return {
            "id": key,
            "title": text(source["title"]),
            "properties": source["properties"],
            "parent": {"type": "database_id", "database_id": source["database"]},
        }

    def request_pages(self, key, action, method, body, query):
        if method == "POST" and "page_id" in body["parent"]:
            page = self.add(
                body["parent"]["page_id"],
                "child_page",
                {"title": body["properties"]["title"]["title"][0]["text"]["content"]},
            )
            if body["children"]:
                self.blocks_children(page, "PATCH", body, {})
            return {"id": page, "url": "https://www.notion.so/" + page.replace("-", "")}
        if method == "POST":
            row = self.rows[self.add_row(body["parent"]["data_source_id"], {})]
            return self.request_pages(row["id"], "", "PATCH", body, query)
        if key in (*self.titles, *(item for item, block in self.blocks.items() if block["type"] == "child_page")):
            return self.page(key)
        row = self.found(self.rows, key)
        if method == "PATCH":
            row["in_trash"] = body.get("in_trash", row["in_trash"])
            for name, value in body.get("properties", {}).items():
                kind = next(iter(value))
                row["properties"][name] = {
                    "type": kind,
                    kind: stored(value[kind]) if kind in ("title", "rich_text") else value[kind],
                }
        return row
