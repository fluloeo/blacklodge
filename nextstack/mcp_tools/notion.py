"""Shared Notion pages: reading, search, new text and pages, and tables."""

import re
from uuid import UUID

from nextstack.mcp_tools.base import BOOL, INT, KB, OFFSET, STR, ToolError, fmt_at, part_of, tool

EDIT = {"permission": "can_edit_notion", "max_body": 512 * KB}
PAGE = {**STR, "description": "title or id"}
PARENT = {**STR, "description": "title or id of the page to put it in"}
TABLE = {**STR, "description": "title, id or link"}
OPTIONS = {"type": "array", "items": STR, "maxItems": 100}
COLUMN = {
    "type": "object",
    "properties": {
        "name": STR,
        "type": {
            **STR,
            "enum": [
                "checkbox",
                "date",
                "email",
                "link",
                "multi_select",
                "number",
                "phone",
                "phone_number",
                "rich_text",
                "select",
                "tags",
                "text",
                "url",
            ],
        },
        "options": {**OPTIONS, "description": "choices for select / multi_select"},
    },
    "required": ["name", "type"],
    "additionalProperties": False,
}
VALUES = {
    "type": "object",
    "description": "column name -> value. Text, number, true/false, a date 2026-12-19 "
    "(or 2026-12-19/2026-12-21, or ISO time), a list or comma-separated text for multi-select; "
    'null or "" clears the cell',
}
TRASH = "in Notion's trash for 30 days"


def key_in(ref):
    """The id inside an id or a link: links end with 32 hexadecimal digits."""
    found = re.search(r"([0-9a-f]{32})(?:[?#].*)?$", ref.strip().lower().replace("-", ""))
    return found[1] if found else None


async def shared_pages(site):
    return (await site.get("/notion"))["pages"]


def choose(items, ref, kind, listing):
    """An item by id, link, exact title, or a part of the title."""
    if not ref.strip():
        raise ToolError(f"Name a {kind}: its title or id")
    key, name = key_in(ref), ref.casefold().strip()
    by_id = [item for item in items if key and key in (part.replace("-", "") for part in item["keys"])]
    exact = [item for item in items if item["title"].casefold().strip() == name]
    found = by_id or exact or [item for item in items if name in item["title"].casefold()]
    if not found:
        raise ToolError(f"No Notion {kind} matches {ref!r}. See {listing} for the list.")
    if len(found) > 1:
        raise ToolError(
            f"Several {kind}s match: " + "; ".join(f"{item['title']} ({item['id']})" for item in found[:10])
        )
    return found[0]


async def find_page(site, ref):
    pages = [{**page, "keys": [page["id"]]} for page in await shared_pages(site)]
    if (key := key_in(ref)) and not any(key == page["id"].replace("-", "") for page in pages):
        # A page inside a shared one, or the text of a table row.
        found = await site.get(f"/notion/pages/{UUID(key)}")
        return {"id": str(UUID(key)), "title": found["title"]}
    return choose(pages, ref, "page", "notion_pages")


async def read_page(site, page, fresh=False):
    return await site.get(f"/notion/pages/{page['id']}", **({"fresh": "true"} if fresh else {}))


def walk(blocks):
    for block in blocks:
        yield block
        yield from walk(block.get("children") or [])


async def tables(site):
    found = []
    for page in await shared_pages(site):
        for block in walk((await read_page(site, page))["blocks"]):
            found += [
                {
                    **table,
                    "title": table["title"] or block.get("title") or "Untitled",
                    "page": page,
                    "keys": [table["id"], block["id"]],
                }
                for table in block.get("tables") or []
            ]
    own = {table["id"] for table in found if not table.get("linked")}
    return [table for table in found if not table.get("linked") or table["id"] not in own]


async def find_table(site, ref):
    return choose(await tables(site), ref, "table", "notion_tables")


def table_path(table):
    return f"/notion/pages/{table['page']['id']}/tables/{table['id']}"


def plain(parts):
    return "".join(part["text"] for part in parts or [])


def rich(parts):
    result = ""
    for part in parts or []:
        text, marks = part["text"], part["marks"]
        if "math" in marks:
            result += f"${text}$"
            continue
        for mark, sign in (("code", "`"), ("bold", "**"), ("italic", "*"), ("strikethrough", "~~")):
            if mark in marks:
                text = sign + text + sign
        result += f"[{text}]({part['url']})" if part.get("url") else text
    return result


def table_line(cells):
    return "| " + " | ".join(cell.replace("|", "/").replace("\n", " ") for cell in cells) + " |"


# These say nothing by themselves: what they hold follows, or there is nothing to say.
SILENT = (
    "child_database",
    "column_list",
    "column",
    "synced_block",
    "tab",
    "table_of_contents",
    "breadcrumb",
    "table_row",
)


def to_markdown(blocks, depth=0):
    lines, pad, number = [], "  " * depth, 0
    for block in blocks:
        kind, text, caption = block["type"], rich(block["text"]), rich(block.get("caption"))
        number = (number + 1 if number else block.get("start") or 1) if kind == "numbered_list_item" else 0
        children = block.get("children") or []
        if kind == "table":
            for index, row in enumerate(children):
                lines.append(pad + table_line([rich(cell) for cell in row.get("cells", [])]))
                if index == 0 and block.get("column_header"):
                    lines.append(pad + "|" + "---|" * len(row.get("cells", [])))
            continue
        for table in block.get("tables") or []:
            lines += [
                f"{pad}**Table: {table['title'] or block.get('title') or 'Untitled'}**",
                pad + table_line([column["name"] for column in table["columns"]]),
                pad + "|" + "---|" * len(table["columns"]),
            ]
            lines += [pad + table_line([plain(cell["text"]) for cell in row["cells"]]) for row in table["rows"]]
            if table["next"]:
                lines.append(pad + "(more rows: use notion_table_read)")
        line = {
            "heading_1": "# " + text,
            "heading_2": "## " + text,
            "heading_3": "### " + text,
            "heading_4": "#### " + text,
            "bulleted_list_item": "- " + text,
            "numbered_list_item": f"{number}. " + text,
            "to_do": ("- [x] " if block.get("checked") else "- [ ] ") + text,
            "toggle": "> " + text,
            "quote": "> " + text,
            "callout": "> " + text,
            "divider": "---",
            "paragraph": text,
            "equation": f"$${block.get('expression')}$$",
            "child_page": f"[page: {block.get('title')} ({block['id']})]",
            "link_to_page": f"[page: {block.get('title') or 'a link'} ({block.get('target')})]",
            "code": f"```{block.get('language') or ''}\n{plain(block['text'])}\n```" + (caption and "\n" + caption),
        }.get(kind)
        if line is None and kind in ("bookmark", "embed", "link_preview"):
            line = block.get("url") or ""
        elif line is None and kind in ("image", "file", "pdf", "video", "audio"):
            line = f"[{kind}: {block.get('name') or text or 'file'}]"
        elif line is None and kind not in SILENT:  # a block that is known only by its name: a meeting, a button
            name = block.get("title") or text or kind.replace("_", " ")
            line = name if children else f"[{name}: only in Notion]"
        if line is not None and (line or kind == "paragraph"):
            lines += [pad + part for part in line.split("\n")]
        lines += to_markdown(children, depth + 1)
    return lines


@tool("notion_pages", "The team's shared Notion pages, with ids.")
async def notion_pages(site, args):
    found = await site.get("/notion")
    return {
        "pages": [
            {key: value for key, value in page.items() if key != "read_only" or value} for page in found["pages"]
        ],
        **({"note": "Notion has more pages than are read, some are missing here"} if found.get("partial") else {}),
    }


async def page_tabs(site, page):
    """The parts of a page that the site shows as tabs: its tables and the pages inside it, in the order of the team."""
    data = await read_page(site, page)
    tabs = [
        {
            "id": block["id"],
            "title": block.get("title")
            or next((table["title"] for table in block.get("tables") or [] if table.get("title")), "Untitled"),
        }
        for block in data["blocks"]
        if block["type"] in ("child_database", "child_page")
    ]
    if len(tabs) > 1 and any(block["type"] not in ("child_database", "child_page") for block in data["blocks"]):
        tabs.append({"id": "text", "title": "Text"})
    places = {item: index for index, item in enumerate(data["order"])}
    return sorted(tabs, key=lambda tab: places.get(tab["id"], len(places)))


async def ordered_tabs(site, args):
    page = await find_page(site, args["page"]) if args.get("page") else None
    tabs = (
        await page_tabs(site, page)
        if page
        else [{"id": item["id"], "title": item["title"]} for item in await shared_pages(site)]
    )
    return page, tabs


@tool(
    "notion_tabs",
    "The tabs of Notion on the site in their order: the shared pages, or with `page` the parts of one page "
    "(its tables, the pages inside it, and 'text' for the rest).",
    {"page": PAGE},
)
async def notion_tabs(site, args):
    return {"tabs": (await ordered_tabs(site, args))[1]}


@tool(
    "notion_order_tabs",
    "Change the order of the Notion tabs on the site, for the whole team. Notion itself does not change. "
    "Give the tabs that go first, in their order: titles or ids from notion_tabs. The others follow as they were.",
    {"tabs": {"type": "array", "items": STR, "minItems": 1, "maxItems": 100}, "page": PAGE},
    ["tabs"],
    **EDIT,
)
async def notion_order_tabs(site, args):
    page, tabs = await ordered_tabs(site, args)
    first = [
        tab["id"]
        if (tab := next((item for item in tabs if item["id"] == ref), None))
        else choose([{**item, "keys": [item["id"]]} for item in tabs], ref, "tab", "notion_tabs")["id"]
        for ref in args["tabs"]
    ]
    items = list(dict.fromkeys([*first, *(tab["id"] for tab in tabs)]))
    await site.send("PUT", "/notion/order", {"items": items, **({"page": page["id"]} if page else {})})
    return {"tabs": sorted(tabs, key=lambda tab: items.index(tab["id"]))}


@tool(
    "notion_read",
    "Read a shared Notion page with its tables as Markdown. Give its title (or part of it) or id. "
    "Pages inside it are named with their ids; read them, or the text of a table row, by id. "
    "A long page comes in parts: call again with next_offset until there is none.",
    {"page": PAGE, "offset": OFFSET, "depth": {**INT, "description": "not used any more"}},
    ["page"],
    aliases=(("page_id", "page"),),
)
async def notion_read(site, args):
    page = await find_page(site, args["page"])
    data = await read_page(site, page)
    lines = [
        f"# {page['title']}",
        f"(Notion page {page['id']}, read {fmt_at(data['synced_at'])})",
        "",
        *to_markdown(data["blocks"]),
    ]
    if data["partial"]:
        lines.append("…(the page is too long: this is a part of it)")
    text = "\n".join(lines)
    part = part_of(text, args.get("offset", 0))
    return part if len(part) > 1 else text


@tool(
    "notion_search",
    "Find text in the shared Notion pages; returns the pages and matching lines.",
    {"query": STR},
    ["query"],
)
async def notion_search(site, args):
    wanted = args["query"].casefold().strip()
    if not wanted:
        raise ToolError("Give some text to look for")
    matches = []
    for page in await shared_pages(site):
        lines = [
            line.strip() for line in to_markdown((await read_page(site, page))["blocks"]) if wanted in line.casefold()
        ]
        if lines or wanted in page["title"].casefold():
            matches.append({"page": page["title"], "id": page["id"], "lines": [line[:300] for line in lines[:8]]})
    return {"matches": matches}


@tool("notion_sync", "Re-read the shared Notion pages now (the site's copy is otherwise about a minute old at most).")
async def notion_sync(site, args):
    pages = await shared_pages(site)
    times = [(await read_page(site, page, fresh=True))["synced_at"] for page in pages]
    return {"synced": fmt_at(min((time for time in times if time), default=None)), "pages": len(pages)}


MARKDOWN = (
    "Markdown: # headings, - bullets, 1. lists, - [ ] to-dos, > quotes, ```code```, ---, | simple | tables |, **bold**, "
    "*italic*, ~~strike~~, `code`, [links](https://…), $formula$ (write \\$ for a dollar sign)."
)


@tool(
    "notion_append",
    "Add content to the end of a Notion page. For another place use notion_insert. " + MARKDOWN,
    {"page": PAGE, "markdown": STR},
    ["page", "markdown"],
    **EDIT,
)
async def notion_append(site, args):
    page = await find_page(site, args["page"])
    made = await site.send("POST", f"/notion/pages/{page['id']}/markdown", {"markdown": args["markdown"]})
    return {"page": page["title"], "added_blocks": made["added"]}


BLOCK = {**STR, "description": "id from notion_blocks"}
BLOCKS = {"type": "array", "items": BLOCK, "maxItems": 30}


def block_id(ref):
    key = key_in(ref.rpartition("#")[2])
    if not key:
        raise ToolError(f"{ref!r} is not an id of a block. See notion_blocks.")
    return str(UUID(key))


def words(block):
    """What the block is, in one line."""
    kind = block["type"]
    if kind == "table":
        return " / ".join(plain(cell) for cell in ((block.get("children") or [{}])[0].get("cells") or []))
    return (
        plain(block["text"])
        or block.get("title")
        or block.get("expression")
        or block.get("name")
        or block.get("url")
        or ""
    )


def outline(blocks, depth=0):
    for block in blocks:
        text = words(block)
        yield {
            "id": block["id"],
            "type": block["type"],
            "text": text[:200] + ("…" if len(text) > 200 else ""),
            **({"depth": depth} if depth else {}),
            **({"rows": len(block.get("children") or [])} if block["type"] == "table" else {}),
        }
        if block["type"] != "table":
            yield from outline(block.get("children") or [], depth + 1)


@tool(
    "notion_blocks",
    "The blocks of a Notion page in their order, with ids: for notion_insert, notion_edit_block and "
    "notion_delete_blocks. Grey or coloured boxes are of the type callout. Read fresh from Notion.",
    {"page": PAGE, "query": {**STR, "description": "optional: only blocks with this text"}},
    ["page"],
)
async def notion_blocks(site, args):
    page = await find_page(site, args["page"])
    data = await read_page(site, page, fresh=True)
    wanted = args.get("query", "").casefold().strip()
    found = [block for block in outline(data["blocks"]) if wanted in block["text"].casefold()]
    return {
        "page": page["title"],
        "id": page["id"],
        "count": len(found),
        "blocks": found[:500],
        **({"more": "only the first 500 are listed, use query"} if len(found) > 500 else {}),
        **({"partial": "the page is too long, this is a part of it"} if data["partial"] else {}),
    }


@tool(
    "notion_insert",
    "Add content at the beginning of a Notion page or after one of its blocks. " + MARKDOWN,
    {
        "page": PAGE,
        "markdown": STR,
        "after": {
            **STR,
            "description": '"start" for the beginning of the page, or the id of a block from notion_blocks',
        },
    },
    ["page", "markdown", "after"],
    **EDIT,
)
async def notion_insert(site, args):
    page = await find_page(site, args["page"])
    after = "start" if args["after"].strip().casefold() == "start" else block_id(args["after"])
    made = await site.send(
        "POST", f"/notion/pages/{page['id']}/markdown", {"markdown": args["markdown"], "after": after}
    )
    return {"page": page["title"], "added_blocks": made["added"]}


@tool(
    "notion_edit_block",
    "Replace the text of one block: paragraph, heading, list item, to-do, quote, callout, toggle, code or formula. "
    "The type of the block stays. Blocks with mentions or colours inside the text are refused.",
    {
        "page": PAGE,
        "block": BLOCK,
        "text": {**STR, "description": "new text; **bold**, *italic*, `code`, [links](https://…), $formula$"},
        "old_text": {
            **STR,
            "description": "optional: the text you have seen. If it is different by now, nothing is changed",
        },
    },
    ["page", "block", "text"],
    **EDIT,
)
async def notion_edit_block(site, args):
    page = await find_page(site, args["page"])
    body = {"text": args["text"], **({"base": args["old_text"]} if "old_text" in args else {})}
    done = await site.send("PATCH", f"/notion/pages/{page['id']}/blocks/{block_id(args['block'])}", body)
    return {"page": page["title"], "id": done["block"]["id"], "text": rich(done["block"]["text"])}


@tool(
    "notion_delete_blocks",
    "Delete blocks of a Notion page: text, headings, callouts (grey boxes), simple tables, pictures and so on, "
    "with everything inside them. notion_restore_blocks brings them back. Pages are not deleted here; a table with records is "
    "deleted by notion_table_delete. To rewrite a page: notion_insert the new text, look at it, then delete the old blocks.",
    {"page": PAGE, "blocks": BLOCKS},
    ["page", "blocks"],
    deletes=True,
    **EDIT,
)
async def notion_delete_blocks(site, args):
    page = await find_page(site, args["page"])
    keys = list(dict.fromkeys(map(block_id, args["blocks"])))
    if not keys:
        raise ToolError("Name the blocks to delete")
    present = {block["id"]: block for block in walk((await read_page(site, page, fresh=True))["blocks"])}
    if missing := [key for key in keys if key not in present]:
        raise ToolError("Not on this page: " + ", ".join(missing) + ". Nothing was deleted, see notion_blocks.")
    for key in keys:  # everything is checked before the first deletion
        if any(block["type"] in ("child_page", "child_database") for block in walk([present[key]])):
            raise ToolError(
                f"{key} is or holds a page or a table with records. Nothing was deleted: move it out in Notion, "
                "or delete the table with notion_table_delete."
            )
    done = []
    for key in keys:
        # What lies inside a deleted block has gone with it.
        if any(block["id"] == key for gone in done for block in walk(present[gone].get("children") or [])):
            continue
        try:
            await site.send("DELETE", f"/notion/pages/{page['id']}/blocks/{key}")
        except ToolError as error:
            raise ToolError(
                f"Deleted {len(done)} of {len(keys)}"
                + (f" ({', '.join(done)})" if done else "")
                + f", then {key}: {error}",
                error.status,
            ) from error
        done.append(key)
    return {
        "page": page["title"],
        "deleted": [{"id": key, "type": present[key]["type"], "text": words(present[key])[:200]} for key in done],
        "note": TRASH + "; notion_restore_blocks brings them back",
    }


@tool(
    "notion_restore_blocks",
    "Bring back blocks that notion_delete_blocks has deleted, by their ids.",
    {"page": PAGE, "blocks": BLOCKS},
    ["page", "blocks"],
    **EDIT,
)
async def notion_restore_blocks(site, args):
    page = await find_page(site, args["page"])
    done = []
    for key in dict.fromkeys(map(block_id, args["blocks"])):
        try:
            await site.send("POST", f"/notion/pages/{page['id']}/blocks/{key}/restore")
        except ToolError as error:
            raise ToolError(f"Restored {len(done)}, then {key}: {error}", error.status) from error
        done.append(key)
    return {"page": page["title"], "restored": done}


@tool(
    "notion_create_page",
    "Create a new Notion page inside a shared page, with Markdown content.",
    {"parent": PARENT, "title": STR, "markdown": STR},
    ["parent", "title"],
    **EDIT,
)
async def notion_create_page(site, args):
    page = await find_page(site, args.pop("parent"))
    made = await site.send("POST", f"/notion/pages/{page['id']}/subpages", args)
    return {"created": args["title"], **made, "inside": page["title"]}


@tool("notion_tables", "The team's Notion tables: title, id, where each lives, its columns and number of rows.")
async def notion_tables(site, args):
    return {
        "tables": [
            {
                "title": table["title"],
                "id": table["id"],
                "in": table["page"]["title"],
                "columns": [f"{column['name']} ({column['type']})" for column in table["columns"]],
                "rows": f"{len(table['rows'])}+" if table["next"] else len(table["rows"]),
                **({"setup": told(table["setup"])} if table.get("setup") else {}),
            }
            for table in await tables(site)
        ]
    }


def told(setup):
    return {"articles": setup["papers"], **{key: setup[key] for key in COLUMN_PARTS if setup[key]}}


COLUMN_PARTS = ("title", "url", "authors", "year", "note")


@tool(
    "notion_table_setup",
    "Tell the site what the columns of a Notion table are, when it has guessed wrong: which one holds the title of a row "
    "(also the name of a task, when the table is the team's list of tasks), the link, authors, year and note of an article. "
    "articles=false: the rows are not articles, nothing from them is offered to the library. An empty text: the site finds that column "
    "by itself again. Notion does not change, the whole team sees the result. Without changes it only shows what is set.",
    {
        "table": TABLE,
        "articles": BOOL,
        **{key: {**STR, "description": "name of a column, or empty"} for key in COLUMN_PARTS},
    },
    ["table"],
    **EDIT,
)
async def notion_table_setup(site, args):
    table = await find_table(site, args["table"])
    given = {key: args[key].strip() or None for key in COLUMN_PARTS if key in args} | (
        {"papers": args["articles"]} if "articles" in args else {}
    )
    names = [column["name"] for column in table["columns"]]
    if wrong := [name for key, name in given.items() if key != "papers" and name and name not in names]:
        raise ToolError(f"No column “{wrong[0]}”. The columns are: " + ", ".join(names))
    if given:
        await change_setup(
            site,
            f"/notion/tables/{table['id']}/columns",
            given,
            table,
            lambda: find_table(site, table["id"]),
            page=table["page"]["id"],
        )
        table = await find_table(site, table["id"])
    return {
        "table": table["title"],
        "id": table["id"],
        "columns": names,
        "setup": told(table.get("setup") or {"papers": True, **dict.fromkeys(COLUMN_PARTS)}),
    }


async def change_setup(site, path, given, table, again, **more):
    """Only what is given changes. When somebody else has changed the table meanwhile, it is put over their change."""
    for left in (2, 1, 0):
        names, now = (
            [column["name"] for column in table["columns"]],
            table.get("setup") or {"revision": 0, "papers": True},
        )
        # A column that was named earlier and has another name now is found by the site.
        kept = {"papers": now["papers"], **{key: now[key] if now.get(key) in names else None for key in COLUMN_PARTS}}
        try:
            return await site.send("PUT", path, {**more, "revision": now["revision"], **kept, **given})
        except ToolError as error:
            if error.status != 409 or not left:
                raise
        table = await again()


@tool(
    "notion_table_read",
    "Rows of a Notion table, fresh from Notion, with each row's id (for update/delete). "
    "Optional: a word to look for in the rows, and a limit.",
    {"table": TABLE, "query": STR, "limit": {**INT, "description": "default 200, at most 1000"}},
    ["table"],
)
async def notion_table_read(site, args):
    table = await find_table(site, args["table"])
    limit = max(1, min(args.get("limit") or 200, 1000))
    rows, cursor = [], None
    while len(rows) < limit:
        if table.get("linked"):  # a view of a table that the site cannot open by itself
            part, rows = table, table["rows"]
            break
        part = await site.get(table_path(table) + "/rows", **({"cursor": cursor} if cursor else {}))
        rows += part["rows"]
        cursor = part["next"]
        if not cursor:
            break
    names = [column["name"] for column in part["columns"]]
    found = [
        {
            "id": row["id"],
            "url": row["url"],
            "values": {name: plain(cell["text"]) for name, cell in zip(names, row["cells"], strict=False)},
        }
        for row in rows[:limit]
    ]
    if word := args.get("query", "").casefold().strip():
        found = [row for row in found if word in " ".join(row["values"].values()).casefold()]
    return {
        "table": table["title"],
        "id": table["id"],
        "columns": [f"{column['name']} ({column['type']})" for column in part["columns"]],
        "count": len(found),
        "rows": found,
        **({"more": True} if cursor or len(rows) > limit else {}),
    }


@tool(
    "notion_table_create",
    "Create a table (Notion database) inside a page. The first column is the title column "
    "(title_column, default 'Name'); add others with types: text, number, select, multi_select, date, checkbox, "
    "url, email, phone. Rows can be given right away.",
    {
        "parent": PARENT,
        "title": STR,
        "title_column": STR,
        "columns": {"type": "array", "items": COLUMN, "maxItems": 50},
        "rows": {"type": "array", "items": VALUES, "maxItems": 100, "description": "optional first rows"},
        "inline": {**BOOL, "description": "show it on the page itself (default true) or as a subpage"},
    },
    ["parent", "title"],
    **EDIT,
)
async def notion_table_create(site, args):
    page = await find_page(site, args.pop("parent"))
    made = await site.send("POST", f"/notion/pages/{page['id']}/databases", args)
    return {"created": args["title"], "inside": page["title"], **made}


@tool(
    "notion_table_add_rows",
    "Add rows to a Notion table: a list of {column: value}. At most 100 at once.",
    {"table": TABLE, "rows": {"type": "array", "items": VALUES, "maxItems": 100}},
    ["table", "rows"],
    **EDIT,
)
async def notion_table_add_rows(site, args):
    table = await find_table(site, args["table"])
    return {"table": table["title"], **await site.send("POST", table_path(table) + "/rows/add", {"rows": args["rows"]})}


@tool(
    "notion_table_update_rows",
    "Change cells in rows of a Notion table. Each change: the row (id, link, or the "
    "exact text of its title column) and values {column: new value}; only the columns given change.",
    {
        "table": TABLE,
        "changes": {
            "type": "array",
            "maxItems": 100,
            "items": {
                "type": "object",
                "properties": {"row": STR, "values": VALUES},
                "required": ["row", "values"],
                "additionalProperties": False,
            },
        },
    },
    ["table", "changes"],
    **EDIT,
)
async def notion_table_update_rows(site, args):
    table = await find_table(site, args["table"])
    return {
        "table": table["title"],
        **await site.send("POST", table_path(table) + "/rows/update", {"changes": args["changes"]}),
    }


@tool(
    "notion_table_delete_rows",
    "Delete rows of a Notion table (they go to Notion's trash and can be restored "
    "there for 30 days). Rows by id, link, or the exact text of their title column.",
    {"table": TABLE, "rows": {"type": "array", "items": STR, "maxItems": 100}},
    ["table", "rows"],
    deletes=True,
    **EDIT,
)
async def notion_table_delete_rows(site, args):
    table = await find_table(site, args["table"])
    done = await site.send("POST", table_path(table) + "/rows/delete", {"rows": args["rows"]})
    return {"table": table["title"], **done, "note": TRASH}


@tool(
    "notion_table_change",
    "Change a Notion table itself: rename it, add columns, rename columns, delete columns "
    "(their data is lost), or set the choices of a select / multi_select column.",
    {
        "table": TABLE,
        "title": STR,
        "add_columns": {"type": "array", "items": COLUMN, "maxItems": 50},
        "rename_columns": {"type": "object", "description": "old name -> new name", "additionalProperties": STR},
        "delete_columns": {"type": "array", "items": STR, "maxItems": 50},
        "set_options": {
            "type": "object",
            "description": "select/multi_select column -> full list of choices",
            "additionalProperties": OPTIONS,
        },
    },
    ["table"],
    destructive=True,
    **EDIT,
)
async def notion_table_change(site, args):
    table = await find_table(site, args.pop("table"))
    # Removing columns or choices loses data, so it needs the right to delete.
    done = await site.send("PATCH", table_path(table), {**args, "keep_data": not site.grant["can_delete"]})
    return {
        "table": done["title"],
        "changed": done["changed"],
        "columns": [f"{column['name']} ({column['type']})" for column in done["columns"]],
    }


@tool(
    "notion_table_delete",
    "Delete a whole Notion table with its rows (it goes to Notion's trash for 30 days).",
    {"table": TABLE},
    ["table"],
    deletes=True,
    **EDIT,
)
async def notion_table_delete(site, args):
    table = await find_table(site, args["table"])
    await site.send("DELETE", table_path(table))
    return {"deleted": table["title"], "note": TRASH}


# ---------- what the team sees ----------

NOTION = {**STR, "description": "optional when the team has one: the name or id from notion_connections"}


async def find_connection(site, ref):
    found = (await site.get("/notion/connections"))["connections"]
    if not found:
        raise ToolError(
            "This team has no Notion yet. The owner connects it on the site, on the tab Notion; an agent cannot do that"
        )
    if ref is None:
        if len(found) > 1:
            raise ToolError("Name the Notion: " + "; ".join(f"{one['name']} ({one['id']})" for one in found))
        return found[0]
    return choose(
        [{**one, "title": one["name"], "keys": [one["id"]]} for one in found], ref, "connection", "notion_connections"
    )


@tool(
    "notion_connections",
    "Which Notion workspaces this team has connected. Connecting and disconnecting is done by the owner on the site.",
)
async def notion_connections(site, args):
    return [
        {
            "id": one["id"],
            "name": one["name"],
            **(
                {}
                if one["ready"]
                else {"problem": "its key does not work any more: the owner connects it again on the site"}
            ),
            **({"connected_by": one["connected_by"]} if one["connected_by"] else {}),
        }
        for one in (await site.get("/notion/connections"))["connections"]
    ]


@tool(
    "notion_page_choices",
    "Every page of a connected Notion that the team may open or close, also the closed ones, with the "
    "page above it (inside), whether the team sees it (shown) and whether it is only for reading. A shown page opens with everything "
    "inside it, except for what is closed there. Only for the owner and admins of the team.",
    {"connection": NOTION, "query": {**STR, "description": "optional: a part of the title"}},
    permission="can_choose_notion",
)
async def notion_page_choices(site, args):
    one = await find_connection(site, args.get("connection"))
    listed = await site.get(f"/notion/connections/{one['id']}/pages")
    names, wanted = {page["id"]: page["title"] for page in listed["pages"]}, args.get("query", "").casefold()
    return {
        "connection": one["name"],
        "show_new": listed["show_new"],
        **({"note": "Notion has more pages than are listed here"} if listed["partial"] else {}),
        "pages": [
            {
                "id": page["id"],
                "title": page["title"],
                **({"table": True} if page["table"] else {}),
                "shown": page["shown"],
                **({"read_only": True} if page["shown"] and page["read_only"] else {}),
                **({"inside": names[page["parent"]]} if page["parent"] else {}),
                **({"gone": "Notion does not show it any more"} if page.get("gone") else {}),
            }
            for page in listed["pages"]
            if wanted in page["title"].casefold()
        ],
    }


@tool(
    "notion_choose_pages",
    "Open or close pages of a connected Notion for the whole team, or make them only for reading. Notion itself does "
    "not change. What is inside a page follows it, unless it has a choice of its own. A closed page disappears for everybody at once: from the "
    "tabs, search, links and tasks. show_new: whether pages that appear in Notion later are shown by themselves. Only for the owner and admins.",
    {
        "connection": NOTION,
        "show_new": BOOL,
        "changes": {
            "type": "array",
            "maxItems": 500,
            "items": {
                "type": "object",
                "properties": {
                    "page": {**STR, "description": "id from notion_page_choices, or its exact title"},
                    "shown": BOOL,
                    "read_only": BOOL,
                },
                "required": ["page"],
                "additionalProperties": False,
            },
        },
    },
    permission="can_choose_notion",
    destructive=True,
    max_body=128 * KB,
)
async def notion_choose_pages(site, args):
    if not args.get("changes") and "show_new" not in args:
        raise ToolError("Nothing to change: give changes or show_new")
    one = await find_connection(site, args.get("connection"))
    path = f"/notion/connections/{one['id']}/pages"
    listed = await site.get(path)
    pages = [{**page, "keys": [page["id"]]} for page in listed["pages"]]
    # A page at the top is always named, so that a change of show_new does not open or close it.
    state = {
        page["id"]: {"id": page["id"], "shown": page["shown"], "read_only": page["read_only"]}
        for page in pages
        if page["own"] or not page["parent"]
    }
    done = []
    for change in args.get("changes", ()):
        if change.get("shown") is None and change.get("read_only") is None:
            raise ToolError(f"{change['page']}: give shown or read_only")
        page = choose(pages, change["page"], "page", "notion_page_choices")
        now = state.get(page["id"], {"id": page["id"], "shown": page["shown"], "read_only": page["read_only"]})
        state[page["id"]] = {
            **now,
            **{key: change[key] for key in ("shown", "read_only") if change.get(key) is not None},
        }
        done.append(page["id"])
    await site.send(
        "PUT",
        path,
        {
            "revision": listed["revision"],
            "show_new": args.get("show_new", listed["show_new"]),
            "pages": list(state.values()),
        },
    )
    after = await site.get(path)
    return {
        "connection": one["name"],
        "show_new": after["show_new"],
        "changed": [
            {
                "id": page["id"],
                "title": page["title"],
                "shown": page["shown"],
                "read_only": page["shown"] and page["read_only"],
            }
            for page in after["pages"]
            if page["id"] in done
        ],
    }
