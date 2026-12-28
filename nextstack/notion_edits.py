"""Changes of one block, cell or row on a shared Notion page.

A conflict is found by the text the person started from, not by time: Notion rounds the time of an edit to a minute.
"""

import logging
from functools import wraps
from typing import Annotated, Literal
from uuid import UUID

from fastapi import Depends, HTTPException, Path
from pydantic import BaseModel, ConfigDict, Field, StrictBool, model_validator

from nextstack import notion_markup as markup
from nextstack.notion import (
    PageReader,
    block_node,
    cell_texts,
    editable_cell,
    notion_id,
    table_columns,
    table_row,
    walk,
)
from nextstack.notion_columns import told

log = logging.getLogger("blacklodge.notion")
Text = Field(default=None, max_length=markup.MAX_TEXT, pattern=r"^[^\x00]*$")


# Blocks that can be deleted here. Pages and tables of records are left to Notion: a mistake there costs too much.
REMOVABLE = (
    markup.TEXT_TYPES
    + markup.RAW_TYPES
    + ("heading_4", "divider", "image", "video", "audio", "file", "pdf", "bookmark", "embed", "link_preview", "table")
)


class Draft(BaseModel):
    model_config = ConfigDict(extra="forbid")


class BlockEdit(Draft):
    text: str | None = Text
    base: str | None = Text
    checked: StrictBool | None = None

    @model_validator(mode="after")
    def has_change(self):
        if self.text is None and self.checked is None:
            raise ValueError("Nothing to change")
        return self


class SimpleCell(Draft):
    text: str = Field(max_length=markup.MAX_TEXT, pattern=r"^[^\x00]*$")
    base: str | None = Text


def as_sent(part):
    """A piece of a text from an answer of Notion, in the form in which it accepts it."""
    kind = part["type"]
    value = (
        {
            "content": part["text"]["content"],
            "link": {"url": markup.whole_address(link["url"])} if (link := part["text"].get("link")) else None,
        }
        if kind == "text"
        else {"expression": part["equation"]["expression"]}
    )
    return {"type": kind, kind: value, **({"annotations": part["annotations"]} if part.get("annotations") else {})}


class NewBlock(Draft):
    kind: Literal[markup.NEW_TYPES] = "paragraph"
    text: str = Field(default="", max_length=markup.MAX_TEXT, pattern=r"^[^\x00]*$")
    after: UUID | None = None


class CellEdit(Draft):
    column: str = Field(min_length=1, max_length=500)
    value: str = Field(max_length=markup.MAX_TEXT, pattern=r"^[^\x00]*$")
    base: str | None = Text


def in_trash(item):
    return bool(item.get("in_trash") or item.get("archived"))


def conflict(current):
    return HTTPException(409, {"message": "Changed in Notion meanwhile", "current": current})


def translated(operation, *args):
    """Problems of the markup become ordinary answers of the API."""
    try:
        return operation(*args)
    except markup.EditError as error:
        raise HTTPException(error.status, str(error)) from error


def add_notion_edits(router, prefix, member, check_write_origin, store):
    page_path = prefix + "/pages/{page_id}"
    writes = [Depends(check_write_origin)]

    def alone(key):
        """Nobody else edits this block or row between the check and the write."""

        def wrap(operation):
            @wraps(operation)
            def edit(**given):
                with store.writing(given[key]):
                    return operation(**given)

            return edit

        return wrap

    def get_block(team, page, block_id, trashed=False):
        block = store.call(team, page, f"blocks/{block_id}")
        store.check_inside(team, page, block)
        if in_trash(block) and not trashed:
            raise HTTPException(404, "This block was deleted in Notion. Refresh the page.")
        return block

    def get_row(team, page, row_id, trashed=False):
        row = store.call(team, page, f"pages/{row_id}")
        parent = row.get("parent") or {}
        if not (parent.get("data_source_id") or parent.get("database_id")):
            raise HTTPException(404, "Row not found on this shared page")
        store.check_inside(team, page, row)
        if in_trash(row) and not trashed:
            raise HTTPException(404, "This row was deleted in Notion. Refresh the page.")
        return row

    def get_source(team, page, source_id):
        source = store.call(team, page, f"data_sources/{source_id}")
        store.check_inside(team, page, source)
        return source

    def replace(team, page, item):
        """Put the confirmed version of a block or a row into the copy."""

        def edit(blocks):
            for _, old in walk(blocks):
                if old["id"] == item["id"]:
                    old.update(item)
                    return

        store.change(team, page, edit)

    def remove(team, page, key):
        def edit(blocks):
            for items, old in walk(blocks):
                if old["id"] == key:
                    items.remove(old)
                    return

        store.change(team, page, edit)

    @router.patch(page_path + "/blocks/{block_id}", dependencies=writes)
    @alone("block_id")
    def edit_block(workspace_id: UUID, page_id: UUID, block_id: UUID, draft: BlockEdit, user: str = Depends(member)):
        block = get_block(workspace_id, page_id, block_id)
        current, editable = markup.block_md(block)
        if not editable and draft.text is not None or draft.checked is not None and block.get("type") != "to_do":
            raise HTTPException(400, "This block is edited in Notion")
        text = current if draft.text is None else draft.text
        # The same text is not a conflict: the first answer may have been lost on the way.
        if draft.text is not None and draft.base is not None and current not in (draft.base, text):
            raise conflict(current)
        checked = draft.checked
        if text != current:
            change = translated(markup.block_patch, block["type"], text, checked)
        elif checked is not None and checked != bool(block["to_do"].get("checked")):
            change = {"to_do": {"checked": checked}}
        else:
            return {"block": block_node(block)}
        node = block_node(store.call(workspace_id, page_id, f"blocks/{block_id}", "PATCH", change))
        replace(workspace_id, page_id, node)
        return {"block": node}

    @router.patch(page_path + "/blocks/{block_id}/cells/{column}", dependencies=writes)
    @alone("block_id")
    def edit_simple_cell(
        workspace_id: UUID,
        page_id: UUID,
        block_id: UUID,
        column: Annotated[int, Path(ge=0, le=99)],
        draft: SimpleCell,
        user: str = Depends(member),
    ):
        block = get_block(workspace_id, page_id, block_id)
        cells = (block.get("table_row") or {}).get("cells") or []
        if column >= len(cells):
            raise HTTPException(404, "This cell is no longer in the table. Refresh the page.")
        current = cell_texts(cells)[column]
        if current is None:
            raise HTTPException(400, "This cell is edited in Notion")
        if draft.base is not None and current not in (draft.base, draft.text):
            raise conflict(current)
        if draft.text != current:
            # Notion takes a row only as a whole. The other cells go back exactly as they came.
            sent = [
                translated(markup.md_rt, draft.text) if index == column else [as_sent(part) for part in cell]
                for index, cell in enumerate(cells)
            ]
            block = store.call(workspace_id, page_id, f"blocks/{block_id}", "PATCH", {"table_row": {"cells": sent}})
        node = block_node(block)
        replace(workspace_id, page_id, node)
        return {"block": node}

    @router.post(page_path + "/blocks", status_code=201, dependencies=writes)
    def add_block(workspace_id: UUID, page_id: UUID, draft: NewBlock, user: str = Depends(member)):
        store.integration(workspace_id, page_id)
        child = translated(markup.new_block, draft.kind, draft.text)
        parent, body = str(page_id), {"children": [child]}
        if draft.after:
            holder = get_block(workspace_id, page_id, draft.after).get("parent") or {}
            parent = notion_id(holder.get("page_id") or holder.get("block_id"))
            body["after"] = str(draft.after)
        results = store.call(workspace_id, page_id, f"blocks/{parent}/children", "PATCH", body).get("results") or []
        # With "after" Notion also returns the blocks that follow, so find ours by its text.
        nodes = [block_node(item) for item in results]
        made = next(
            (
                node
                for node in nodes
                if node["type"] == draft.kind
                and node.get("edit")
                == translated(markup.rt_md, [readable(part) for part in child[draft.kind]["rich_text"]])
            ),
            nodes[0] if len(nodes) == 1 else None,
        )
        if made is None:
            store.change(workspace_id, page_id)
            raise HTTPException(502, "Notion did not say what it added. Refresh the page.")

        def edit(blocks):
            if draft.after is None:
                blocks.append(made)
                return
            for items, old in walk(blocks):
                if old["id"] == str(draft.after):
                    items.insert(items.index(old) + 1, made)
                    return

        store.change(workspace_id, page_id, edit)
        log.info("%s added block %s to page %s", user, made["id"], page_id)
        return {"block": made}

    @router.delete(page_path + "/blocks/{block_id}", status_code=204, dependencies=writes)
    @alone("block_id")
    def delete_block(workspace_id: UUID, page_id: UUID, block_id: UUID, user: str = Depends(member)):
        block = get_block(workspace_id, page_id, block_id, trashed=True)
        if block.get("type") not in REMOVABLE:
            raise HTTPException(400, "This block is removed in Notion")
        if not in_trash(block):
            store.call(workspace_id, page_id, f"blocks/{block_id}", "DELETE")
            log.info("%s deleted block %s on page %s", user, block_id, page_id)
        remove(workspace_id, page_id, str(block_id))

    @router.post(page_path + "/blocks/{block_id}/restore", status_code=204, dependencies=writes)
    @alone("block_id")
    def restore_block(workspace_id: UUID, page_id: UUID, block_id: UUID, user: str = Depends(member)):
        if in_trash(get_block(workspace_id, page_id, block_id, trashed=True)):
            store.call(workspace_id, page_id, f"blocks/{block_id}", "PATCH", {"in_trash": False})
        store.change(workspace_id, page_id)

    @router.get(page_path + "/tables/{source_id}/rows", dependencies=[Depends(member)])
    def more_rows(workspace_id: UUID, page_id: UUID, source_id: UUID, cursor: str | None = None):
        source = get_source(workspace_id, page_id, source_id)
        reader = PageReader(store.integration(workspace_id, page_id), store.send)
        columns = table_columns(source)
        found, setup = reader.rows(source_id, columns, cursor), store.setups.of(workspace_id).get(str(source_id))
        return {
            "columns": columns,
            **found,
            **({"rows": [told(row, columns, setup) for row in found["rows"]]} if setup else {}),
        }

    @router.post(page_path + "/tables/{source_id}/rows", status_code=201, dependencies=writes)
    def add_row(workspace_id: UUID, page_id: UUID, source_id: UUID, user: str = Depends(member)):
        columns = table_columns(get_source(workspace_id, page_id, source_id))
        body = {"parent": {"type": "data_source_id", "data_source_id": str(source_id)}, "properties": {}}
        row = table_row(store.call(workspace_id, page_id, "pages", "POST", body), columns)

        def edit(blocks):
            for _, table in walk(blocks):
                if table["id"] == str(source_id):
                    table["rows"].insert(0, row)
                    return

        store.change(workspace_id, page_id, edit)
        log.info("%s added row %s on page %s", user, row["id"], page_id)
        return {"row": row}

    @router.patch(page_path + "/rows/{row_id}", dependencies=writes)
    @alone("row_id")
    def edit_cell(workspace_id: UUID, page_id: UUID, row_id: UUID, draft: CellEdit, user: str = Depends(member)):
        row = get_row(workspace_id, page_id, row_id)
        prop = (row.get("properties") or {}).get(draft.column)
        if prop is None:
            raise HTTPException(404, "No such column any more. Refresh the page.")
        current = editable_cell(prop)
        if current is None:
            raise HTTPException(400, "This column is edited in Notion")
        if draft.base is not None and current not in (draft.base, draft.value):
            raise conflict(current)
        if draft.value != current:
            value = translated(markup.cell_value, prop["type"], draft.value)
            row = store.call(
                workspace_id, page_id, f"pages/{row_id}", "PATCH", {"properties": {draft.column: {prop["type"]: value}}}
            )
        # The answer has all the columns, and their order comes from the table.
        columns = table_columns({"properties": row.get("properties")})
        updated = table_row(row, columns)
        cells = {column["name"]: cell for column, cell in zip(columns, updated["cells"], strict=False)}

        def edit(blocks):
            for _, table in walk(blocks):
                for old in table.get("rows") or []:
                    if old["id"] == updated["id"]:
                        old["cells"] = [
                            cells.get(column["name"], cell)
                            for column, cell in zip(table["columns"], old["cells"], strict=False)
                        ]
                        old.pop("paper", None)
                        old.pop("head", None)
                        old.update({key: updated[key] for key in ("url", "paper", "head") if key in updated})
                        return

        store.change(workspace_id, page_id, edit)
        source = (row.get("parent") or {}).get("data_source_id")
        if setup := source and store.setups.of(workspace_id).get(notion_id(source)):
            updated = told(updated, columns, setup)
        return {"cells": cells, **{key: updated.get(key) for key in ("paper", "head", "name")}}

    @router.delete(page_path + "/rows/{row_id}", status_code=204, dependencies=writes)
    @alone("row_id")
    def delete_row(workspace_id: UUID, page_id: UUID, row_id: UUID, user: str = Depends(member)):
        if not in_trash(get_row(workspace_id, page_id, row_id, trashed=True)):
            store.call(workspace_id, page_id, f"pages/{row_id}", "PATCH", {"in_trash": True})
            log.info("%s deleted row %s on page %s", user, row_id, page_id)
        remove(workspace_id, page_id, str(row_id))

    @router.post(page_path + "/rows/{row_id}/restore", status_code=204, dependencies=writes)
    @alone("row_id")
    def restore_row(workspace_id: UUID, page_id: UUID, row_id: UUID, user: str = Depends(member)):
        if in_trash(get_row(workspace_id, page_id, row_id, trashed=True)):
            store.call(workspace_id, page_id, f"pages/{row_id}", "PATCH", {"in_trash": False})
        store.change(workspace_id, page_id)


def readable(part):
    """A part that we send, in the form in which Notion returns it."""
    text = part.get("text") or {}
    return {
        **part,
        "plain_text": text.get("content") or (part.get("equation") or {}).get("expression", ""),
        "href": (text.get("link") or {}).get("url"),
    }
