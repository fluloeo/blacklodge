"""Larger changes of shared Notion pages, for agents: Markdown text, new pages, whole tables, many rows at once."""

import logging
import re
import time
from bisect import bisect_left
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import Depends, HTTPException
from pydantic import AfterValidator, ConfigDict, Field, StrictBool

from nextstack import notion_markup as markup
from nextstack.notion import notion_id
from nextstack.notion_edits import Draft, in_trash, translated
from nextstack.notion_values import cell_text, rich_text, safe_url

log = logging.getLogger("blacklodge.notion")
PAUSE = 0.34  # Notion takes about three requests a second
MAX_NEW_BLOCKS = 300
MAX_ROWS = 100  # in one change
SEARCHED_ROWS = 1000  # a row is looked up by its title among this many
LANGUAGES = ("python", "bash", "json", "javascript", "markdown", "latex", "yaml")
COLUMN_TYPES = {
    "text": "rich_text",
    "rich_text": "rich_text",
    "number": "number",
    "select": "select",
    "multi_select": "multi_select",
    "tags": "multi_select",
    "date": "date",
    "checkbox": "checkbox",
    "url": "url",
    "link": "url",
    "email": "email",
    "phone": "phone_number",
    "phone_number": "phone_number",
}


def plain(value: str) -> str:
    if "\x00" in value:
        raise ValueError("Text cannot contain a NUL character")
    return value


Text = Annotated[str, AfterValidator(plain)]
Name = Annotated[Text, Field(min_length=1, max_length=100)]
Title = Annotated[Text, Field(min_length=1, max_length=200)]
Option = Annotated[Text, Field(min_length=1, max_length=100)]
Options = Annotated[list[Option], Field(max_length=100)]
Values = Annotated[dict[str, Any], Field(min_length=1, max_length=100)]
RowRef = Annotated[Text, Field(min_length=1, max_length=2000)]


class Stripped(Draft):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")


class MarkdownText(Draft):
    markdown: Text = Field(min_length=1, max_length=200_000)
    after: UUID | Literal["start"] | None = None  # a block of this page, or its beginning. Without it: the end


class NewPage(Stripped):
    title: Title
    markdown: Text = Field(default="", max_length=200_000)


class Column(Stripped):
    name: Name
    type: Literal[tuple(COLUMN_TYPES)]
    options: Options = []

    def definition(self):
        kind = COLUMN_TYPES[self.type]
        if kind in ("select", "multi_select"):
            return {kind: {"options": [{"name": option} for option in self.options]}}
        return {kind: {"format": "number"} if kind == "number" else {}}


class NewTable(Stripped):
    title: Title
    title_column: Name = "Name"
    columns: list[Column] = Field(default=[], max_length=50)
    rows: list[Values] = Field(default=[], max_length=MAX_ROWS)
    inline: StrictBool = True


class TableChange(Stripped):
    title: Title | None = None
    add_columns: list[Column] = Field(default=[], max_length=50)
    rename_columns: dict[str, Name] = {}
    delete_columns: list[str] = []
    set_options: dict[str, Options] = {}
    keep_data: StrictBool = False  # refuse a change that removes columns or options


class NewRows(Draft):
    rows: list[Values] = Field(min_length=1, max_length=MAX_ROWS)


class RowChange(Draft):
    row: RowRef
    values: Values


class RowChanges(Draft):
    changes: list[RowChange] = Field(min_length=1, max_length=MAX_ROWS)


class RowRefs(Draft):
    rows: list[RowRef] = Field(min_length=1, max_length=MAX_ROWS)


# ---------- Markdown -> blocks ----------

LINES = (
    (r"#### (.*)", "heading_4"),
    (r"### (.*)", "heading_3"),
    (r"## (.*)", "heading_2"),
    (r"# (.*)", "heading_1"),
    (r"[-*] \[([ xX])\] (.*)", "to_do"),
    (r"[-*] (.*)", "bulleted_list_item"),
    (r"\d+[.)] (.*)", "numbered_list_item"),
    (r"> (.*)", "quote"),
    (r"---+", "divider"),
    (r"(.*)", "paragraph"),
)


def table_block(lines):
    """Lines like "| a | b |". A second line of dashes makes the first one a header."""
    rows = [[cell.strip().replace("\\|", "|") for cell in re.split(r"(?<!\\)\|", line[1:-1])] for line in lines]
    header = len(rows) > 1 and all(re.fullmatch(r":?-+:?", cell) for cell in rows[1])
    if header:
        del rows[1]
    if len(rows) > 100:
        raise markup.EditError(400, "A table in the text can have at most 100 rows. For more use a table with records")
    width = max(map(len, rows))
    return {
        "type": "table",
        "table": {
            "table_width": width,
            "has_column_header": header,
            "has_row_header": False,
            "children": [
                {
                    "type": "table_row",
                    "table_row": {"cells": [markup.md_rt(cell) for cell in row + [""] * (width - len(row))]},
                }
                for row in rows
            ],
        },
    }


def markdown_blocks(text):
    blocks, rows, at = [], [], 0
    raw = text.replace("\r", "").split("\n")
    lines = [line.strip() for line in raw]
    # Where a formula of several lines may end. A whole $$…$$ inside a line closes nothing.
    ends = [number for number, line in enumerate(lines) if line.count("$$") == 1 and line.endswith("$$")]

    def close_table():
        if rows:
            blocks.append(table_block(rows))
            rows.clear()

    while at < len(lines):
        line = lines[at]
        at += 1
        if not line:
            close_table()
            continue
        if line.startswith("```"):
            close_table()
            # Without a closing line the code goes on to the end: so it is in Markdown, and nothing is lost.
            end = next((n for n in range(at, len(lines)) if lines[n].startswith("```")), len(lines))
            block = markup.block_patch("code", "\n".join(raw[at:end]))
            at = end + 1
            block["code"]["language"] = line[3:].strip() if line[3:].strip() in LANGUAGES else "plain text"
            blocks.append({"type": "code", **block})
            continue
        formula = line[2:-2] if re.fullmatch(r"\$\$[^$]+\$\$", line) else None
        if line.startswith("$$") and line.count("$$") == 1:  # a formula of several lines
            if (after := bisect_left(ends, at)) < len(ends):
                formula = "\n".join([line, *raw[at : ends[after]], lines[ends[after]]])[2:-2]
                at = ends[after] + 1
            elif line == "$$":  # everything below would become the formula
                raise markup.EditError(400, f"The formula that begins with $$ on line {at} has no closing $$")
        if formula is not None:
            close_table()
            if formula.strip():
                blocks.append({"type": "equation", **markup.block_patch("equation", formula.strip())})
            continue
        if line.startswith("|") and line.endswith("|") and len(line) > 1:
            rows.append(line)
            continue
        close_table()
        kind, match = next((kind, match) for pattern, kind in LINES if (match := re.fullmatch(pattern, line)))
        if kind == "divider":
            blocks.append({"type": "divider", "divider": {}})
            continue
        body = {"rich_text": markup.md_rt(match[match.lastindex])}
        if kind == "to_do":
            body["checked"] = match[1] != " "
        blocks.append({"type": kind, kind: body})
    close_table()
    if len(blocks) > MAX_NEW_BLOCKS:
        raise markup.EditError(400, f"Too much at once: at most {MAX_NEW_BLOCKS} blocks")
    return blocks


# ---------- values ----------


def column_name(schema, name):
    if name in schema:
        return name
    found = [key for key in schema if key.casefold() == name.strip().casefold()]
    if len(found) != 1:
        raise HTTPException(
            400, f"No column {name!r}. Columns: " + ", ".join(f"{key} ({kind})" for key, kind in schema.items())
        )
    return found[0]


def cell_value(name, kind, value):
    if kind not in markup.CELL_TYPES:
        raise HTTPException(400, f"{name}: columns of type {kind} cannot be written from here")
    if isinstance(value, dict) or isinstance(value, list) and kind != "multi_select":
        raise HTTPException(
            400, f"{name}: give one value, not " + ("an object" if isinstance(value, dict) else "a list")
        )
    try:
        if kind in ("title", "rich_text"):
            text = markup.limited(value)
            return [{"type": "text", "text": {"content": text[i : i + 2000]}} for i in range(0, len(text), 2000)]
        if isinstance(value, list):
            value = ",".join(str(item) for item in value)
        return markup.cell_value(kind, value)
    except markup.EditError as error:
        raise HTTPException(error.status, f"{name}: {error}") from error


def row_properties(schema, values):
    result = {}
    for given, value in values.items():
        name = column_name(schema, given)
        if name in result:
            raise HTTPException(400, f"{name}: given twice")
        result[name] = {schema[name]: cell_value(name, schema[name], value)}
    return result


def kinds(source):
    return {name: prop.get("type", "") for name, prop in (source.get("properties") or {}).items()}


def options_of(source, name):
    prop = source["properties"][name]
    return {option.get("name") for option in (prop.get(prop["type"]) or {}).get("options", [])}


def add_notion_tables(router, prefix, member, check_write_origin, store):
    page_path = prefix + "/pages/{page_id}"
    table_path = page_path + "/tables/{source_id}"
    writes = [Depends(check_write_origin)]

    def get_source(team, page, source_id):
        source = store.call(team, page, f"data_sources/{source_id}")
        store.check_inside(team, page, source)
        return source

    def one_by_one(team, page, requests, doing):
        """Several writes in a row. Notion has no transactions, so say how far it got."""
        done = []
        try:
            for path, method, body in requests:
                if done:
                    time.sleep(PAUSE)
                done.append(store.call(team, page, path, method, body))
        except HTTPException as error:
            if not done:
                raise
            raise HTTPException(
                error.status_code, f"{doing} {len(done)} of {len(requests)}, then Notion refused: {error.detail}"
            ) from error
        finally:
            store.change(team, page)  # the page is read again next time
        return done

    def append(team, page, holder, blocks, position=None):
        parts = [{"children": blocks[i : i + 100]} for i in range(0, len(blocks), 100)]
        if position:  # the last part first: each next one goes before it, to the same place
            parts = [{**part, "position": position} for part in reversed(parts)]
        one_by_one(team, page, [(f"blocks/{holder}/children", "PATCH", part) for part in parts], "Added parts:")

    def place(team, page, after):
        """What the new blocks go into, and where."""
        if after is None:
            return page, None
        if after == "start":
            return page, {"type": "start"}
        block = store.call(team, page, f"blocks/{after}")
        store.check_inside(team, page, block)
        if in_trash(block):
            raise HTTPException(404, "This block was deleted in Notion. Read the page again.")
        parent = block.get("parent") or {}
        return notion_id(parent.get("page_id") or parent.get("block_id")), {
            "type": "after_block",
            "after_block": {"id": str(after)},
        }

    def create_rows(team, page, source_id, schema, rows):
        properties = [row_properties(schema, row) for row in rows]  # everything is checked before the first write
        parent = {"type": "data_source_id", "data_source_id": str(source_id)}
        made = one_by_one(
            team,
            page,
            [("pages", "POST", {"parent": parent, "properties": item}) for item in properties],
            "Added rows:",
        )
        return [{"id": notion_id(row.get("id")), "url": safe_url(row.get("url"))} for row in made]

    def find_rows(team, page, source_id, refs):
        """Rows by id, link, or the exact text of the title column. All of them belong to this table."""
        known, titles, cursor = set(), {}, None
        while len(known) < SEARCHED_ROWS:
            body = {"page_size": 100, **({"start_cursor": cursor} if cursor else {})}
            found = store.call(team, page, f"data_sources/{source_id}/query", "POST", body)
            for row in found.get("results", []):
                key = notion_id(row.get("id"))
                known.add(key)
                title = next(
                    (cell_text(prop) for prop in (row.get("properties") or {}).values() if prop.get("type") == "title"),
                    "",
                )
                titles.setdefault(title.strip().casefold(), []).append(key)
            cursor = found.get("next_cursor") if found.get("has_more") else None
            if not cursor:
                break
        result = []
        for ref in refs:
            same = titles.get(ref.strip().casefold(), [])
            match = re.search(r"([0-9a-f]{32})(?:[?#].*)?$", ref.strip().lower().replace("-", ""))
            if len(same) == 1:
                key = same[0]
            elif not same and match:
                key = str(UUID(match[1]))
                if key not in known:
                    row = store.call(team, page, f"pages/{key}")
                    parent = (row.get("parent") or {}).get("data_source_id")
                    if in_trash(row) or not parent or notion_id(parent) != str(source_id):
                        raise HTTPException(404, f"Row {ref!r} is not in this table")
            else:
                raise HTTPException(
                    404 if not same else 409,
                    f"Row {ref!r}: "
                    + (f"{len(same)} rows have that title; use the id" if same else "no row with that title"),
                )
            if key in result:
                raise HTTPException(400, f"Row {ref!r} is given twice")
            result.append(key)
        return result

    @router.post(page_path + "/markdown", status_code=201, dependencies=writes)
    def append_markdown(workspace_id: UUID, page_id: UUID, draft: MarkdownText, user: str = Depends(member)):
        store.integration(workspace_id, page_id)
        blocks = translated(markdown_blocks, draft.markdown)
        if not blocks:
            raise HTTPException(400, "Nothing to add")
        holder, position = place(workspace_id, page_id, draft.after)
        append(workspace_id, page_id, holder, blocks, position)
        log.info("%s added %s blocks to page %s", user, len(blocks), page_id)
        return {"added": len(blocks)}

    @router.post(page_path + "/subpages", status_code=201, dependencies=writes)
    def create_page(workspace_id: UUID, page_id: UUID, draft: NewPage, user: str = Depends(member)):
        store.integration(workspace_id, page_id)
        blocks = translated(markdown_blocks, draft.markdown)
        made = store.call(
            workspace_id,
            page_id,
            "pages",
            "POST",
            {
                "parent": {"page_id": str(page_id)},
                "children": blocks[:100],
                "properties": {"title": {"title": [{"type": "text", "text": {"content": draft.title}}]}},
            },
        )
        store.change(workspace_id, page_id)
        key = notion_id(made.get("id"))
        log.info("%s created page %s inside %s", user, key, page_id)
        result = {"id": key, "url": safe_url(made.get("url"))}
        if len(blocks) > 100:
            try:
                append(workspace_id, page_id, key, blocks[100:])
            except HTTPException as error:  # the page exists: do not invite a second one
                result["warning"] = f"The page was created, but its text is not complete. {error.detail}"
        return result

    @router.post(page_path + "/databases", status_code=201, dependencies=writes)
    def create_table(workspace_id: UUID, page_id: UUID, draft: NewTable, user: str = Depends(member)):
        store.integration(workspace_id, page_id)
        names = [draft.title_column, *(column.name for column in draft.columns)]
        if len({name.casefold() for name in names}) != len(names):
            raise HTTPException(400, "Column names must be different")
        properties = {
            draft.title_column: {"title": {}},
            **{column.name: column.definition() for column in draft.columns},
        }
        schema = {name: next(iter(definition)) for name, definition in properties.items()}
        for row in draft.rows:  # a mistake in a row must not leave an empty table
            row_properties(schema, row)
        made = store.call(
            workspace_id,
            page_id,
            "databases",
            "POST",
            {
                "parent": {"type": "page_id", "page_id": str(page_id)},
                "is_inline": draft.inline,
                "title": [{"type": "text", "text": {"content": draft.title}}],
                "initial_data_source": {"properties": properties},
            },
        )
        store.change(workspace_id, page_id)
        source_id = notion_id((made.get("data_sources") or [{}])[0].get("id"))
        log.info("%s created table %s on page %s", user, source_id, page_id)
        result = {
            "id": source_id,
            "database_id": notion_id(made.get("id")),
            "url": safe_url(made.get("url")),
            "columns": names,
            "rows_added": len(draft.rows),
        }
        if draft.rows:
            try:
                create_rows(workspace_id, page_id, source_id, schema, draft.rows)
            except HTTPException as error:
                result.update(rows_added=None, warning=f"The table was created, but not all rows. {error.detail}")
        return result

    @router.patch(table_path, dependencies=writes)
    def change_table(
        workspace_id: UUID, page_id: UUID, source_id: UUID, draft: TableChange, user: str = Depends(member)
    ):
        source = get_source(workspace_id, page_id, source_id)
        schema = kinds(source)
        properties, used = {}, {name.casefold() for name in schema}

        def put(name, value):
            if name in properties:
                raise HTTPException(400, f"{name}: one change of a column at a time")
            properties[name] = value

        for column in draft.add_columns:
            if column.name.casefold() in used:
                raise HTTPException(400, f"Column {column.name!r}: give a new, unused name")
            used.add(column.name.casefold())
            put(column.name, column.definition())
        for old, new in draft.rename_columns.items():
            name = column_name(schema, old)
            if new.casefold() in used - {name.casefold()}:
                raise HTTPException(400, f"Column {new!r}: give a new, unused name")
            used.add(new.casefold())
            put(name, {"name": new})
        lost = []
        for name in draft.delete_columns:
            name = column_name(schema, name)
            if schema[name] == "title":
                raise HTTPException(400, "The title column cannot be deleted")
            lost.append(name)
            put(name, None)
        for name, options in draft.set_options.items():
            name = column_name(schema, name)
            if schema[name] not in ("select", "multi_select"):
                raise HTTPException(400, f"{name} is not a select column")
            lost += [f"{name}: {option}" for option in sorted(options_of(source, name) - set(options))]
            put(name, {schema[name]: {"options": [{"name": option} for option in options]}})
        if lost and draft.keep_data:
            raise HTTPException(403, "This connection may not delete. The change would remove " + ", ".join(lost))
        if not properties and draft.title is None:
            raise HTTPException(400, "Nothing to change")
        database = (source.get("parent") or {}).get("database_id")
        requests = [(f"data_sources/{source_id}", "PATCH", {"properties": properties})] if properties else []
        if draft.title is not None:
            requests.append(
                (
                    f"databases/{notion_id(database)}",
                    "PATCH",
                    {"title": [{"type": "text", "text": {"content": draft.title}}]},
                )
            )
        one_by_one(workspace_id, page_id, requests, "Changed parts:")
        log.info("%s changed table %s on page %s", user, source_id, page_id)
        fresh = store.call(workspace_id, page_id, f"data_sources/{source_id}")
        return {
            "title": draft.title or "".join(part["text"] for part in rich_text(fresh.get("title"))),
            "changed": (["columns"] if properties else []) + (["title"] if draft.title is not None else []),
            "columns": [{"name": name, "type": kind} for name, kind in kinds(fresh).items()],
        }

    @router.delete(table_path, status_code=204, dependencies=writes)
    def delete_table(workspace_id: UUID, page_id: UUID, source_id: UUID, user: str = Depends(member)):
        source = get_source(workspace_id, page_id, source_id)
        database = notion_id((source.get("parent") or {}).get("database_id"))
        # One database can hold several tables. Its deletion would take the others too.
        if len(store.call(workspace_id, page_id, f"databases/{database}").get("data_sources") or []) > 1:
            raise HTTPException(409, "This Notion database holds several tables. Delete one of them in Notion.")
        store.call(workspace_id, page_id, f"databases/{database}", "PATCH", {"in_trash": True})
        store.change(workspace_id, page_id)
        log.info("%s deleted table %s on page %s", user, source_id, page_id)

    @router.post(table_path + "/rows/add", status_code=201, dependencies=writes)
    def add_rows(workspace_id: UUID, page_id: UUID, source_id: UUID, draft: NewRows, user: str = Depends(member)):
        schema = kinds(get_source(workspace_id, page_id, source_id))
        added = create_rows(workspace_id, page_id, source_id, schema, draft.rows)
        log.info("%s added %s rows to table %s", user, len(added), source_id)
        return {"added": added}

    @router.post(table_path + "/rows/update", dependencies=writes)
    def update_rows(workspace_id: UUID, page_id: UUID, source_id: UUID, draft: RowChanges, user: str = Depends(member)):
        schema = kinds(get_source(workspace_id, page_id, source_id))
        properties = [row_properties(schema, change.values) for change in draft.changes]
        rows = find_rows(workspace_id, page_id, source_id, [change.row for change in draft.changes])
        one_by_one(
            workspace_id,
            page_id,
            [(f"pages/{row}", "PATCH", {"properties": item}) for row, item in zip(rows, properties, strict=False)],
            "Changed rows:",
        )
        log.info("%s changed %s rows of table %s", user, len(rows), source_id)
        return {"updated": len(rows)}

    @router.post(table_path + "/rows/delete", dependencies=writes)
    def delete_rows(workspace_id: UUID, page_id: UUID, source_id: UUID, draft: RowRefs, user: str = Depends(member)):
        get_source(workspace_id, page_id, source_id)
        rows = find_rows(workspace_id, page_id, source_id, draft.rows)
        one_by_one(
            workspace_id, page_id, [(f"pages/{row}", "PATCH", {"in_trash": True}) for row in rows], "Deleted rows:"
        )
        log.info("%s deleted %s rows of table %s", user, len(rows), source_id)
        return {"deleted": len(rows)}
