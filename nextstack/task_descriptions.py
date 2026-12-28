"""Links between tasks and the places in Notion that describe them."""

import re
from contextlib import contextmanager
from uuid import UUID, uuid4

from fastapi import Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict

from nextstack.notion import walk
from nextstack.task_materials import require_task
from nextstack.task_writes import MemberId, add_task, choose_people, join_task, read_tasks
from nextstack.teams import lock_team, query

LONGEST = 160  # a longer line is a text, not the name of a description
NUMBER = re.compile(r"^\s*\d{1,2}\s*[.)]\s+")


class Place(BaseModel):
    model_config = ConfigDict(extra="forbid")
    page_id: UUID


class Taken(Place):
    person: MemberId


class Source(Place):
    block_id: UUID | None = None  # a table on the page. None: the whole page


def line(block):
    return " ".join("".join(part["text"] for part in block.get("text") or []).split())


def name(item):
    """The text by which a line or a row is known. A row of a simple table is named by its first cell with words."""
    if "type" not in item:  # a row of a database, or the database's table itself
        cells = item.get("cells")
        return (
            ""
            if not cells
            else item.get("name") or (item.get("head") or {}).get("title") or line({"text": cells[0]["text"]})
        )
    if item["type"] != "table_row":
        return line(item)
    texts = [line({"text": cell}) for cell in item.get("cells") or []]
    return next((text for text in texts if any(letter.isalpha() for letter in text)), "")


def task_title(text):
    """The name of a description without its number and the mark at its end, as a task is called. The pages do the same (taskTitle)."""
    return (re.sub(r"[\s.:;]+$", "", NUMBER.sub("", text)).strip() or text)[:300]


def begins(block):
    """A description begins with a heading, a block that folds, a short item of a numbered list, or a short line that is bold or numbered."""
    text, kind = line(block), block["type"]
    if not text or len(text) > LONGEST:
        return False
    if kind.startswith("heading_") or kind in ("toggle", "numbered_list_item", "to_do"):
        return True
    bold = all("bold" in part["marks"] for part in block["text"] if part["text"].strip())
    return kind in ("paragraph", "bulleted_list_item") and (bold or kind == "paragraph" and bool(NUMBER.match(text)))


def beginnings(blocks, section="", rows=False):
    """rows: in the list of tasks each row of a table is a task too."""
    for block in blocks:
        first = begins(block)
        if rows:
            inner = block.get("children") or []
            tables = [(table.get("title") or section, table["rows"]) for table in block.get("tables") or []]
            if block["type"] == "table":
                tables.append((section, inner[1:] if block.get("column_header") else inner))
            for title, items in tables:
                yield from (
                    {"id": item["id"], "title": name(item)[:300], "section": title} for item in items if name(item)
                )
        if first:
            yield {"id": block["id"], "title": line(block), "section": section}
        inside = (
            line(block)[:60]
            if first and (block["type"].startswith("heading_") or block["type"] == "toggle")
            else section
        )
        yield from beginnings(block.get("children") or [], inside, rows)


@contextmanager
def scoped(pool, workspace_id, user_id):
    """A connection of the pool in the name of a member of the team."""
    with pool.connection() as db, db.transaction():
        db.execute(
            "SELECT set_config('blacklodge.user_id', %s, true), set_config('blacklodge.workspace_id', %s, true)",
            (user_id, str(workspace_id)),
        )
        if not db.execute("SELECT 1 FROM workspaces WHERE id = %s", (workspace_id,)).fetchone():
            raise HTTPException(404, "Workspace not found")
        yield db


def add_task_descriptions(router, identity, team_connection, check_write_origin, store):
    base = "/workspaces/{workspace_id}"
    route = base + "/tasks/{task_id}/descriptions/{block_id}"

    def team(request, workspace_id, user):
        return scoped(request.app.state.pool, workspace_id, user.id)

    def member(request: Request, workspace_id: UUID, user=Depends(identity)):
        with team(request, workspace_id, user):
            return user  # the connection is free again while Notion is asked

    def chosen(db, workspace_id):
        return db.execute(
            "SELECT page_id, block_id, title FROM task_sources WHERE workspace_id = %s", (workspace_id,)
        ).fetchone()

    def content(workspace_id, source):
        """The page or the table from which the team takes tasks, and whether some of its rows are not read."""
        page = store.read(workspace_id, source["page_id"])
        blocks = page["blocks"]
        if source["block_id"]:
            blocks = [item for _, item in walk(blocks) if item["id"] == str(source["block_id"]) and "type" in item]
            if not blocks:
                raise HTTPException(404, "This table is no longer on the page")
        return blocks, page["partial"] or any(item.get("next") for _, item in walk(blocks))

    @router.get(base + "/notion/outline")
    def outline(request: Request, workspace_id: UUID, user=Depends(member)):
        """The beginnings of descriptions on the shared pages, to choose from. The team's list of tasks goes first."""
        with team(request, workspace_id, user) as db:
            source = chosen(db, workspace_id)
        pages = []
        if source:
            try:
                pages.append(
                    {
                        "id": source["page_id"],
                        "title": source["title"],
                        "lines": list(beginnings(content(workspace_id, source)[0], rows=True)),
                    }
                )
            except HTTPException:
                source = None  # closed or deleted: the other pages are still there
        for root in store.roots(workspace_id):
            if not root["table"] and not (source and source["page_id"] == root["id"] and not source["block_id"]):
                pages.append(
                    {
                        "id": root["id"],
                        "title": root["title"],
                        "lines": list(beginnings(store.read(workspace_id, root["id"])["blocks"])),
                    }
                )
        return {"pages": pages}

    @router.get(base + "/notion/task-source")
    def task_source(request: Request, workspace_id: UUID, user=Depends(member)):
        """The team's list of tasks and what is in it."""
        with team(request, workspace_id, user) as db:
            source = chosen(db, workspace_id)
        if not source:
            return {"source": None, "lines": [], "partial": False}
        try:
            blocks, partial = content(workspace_id, source)
        except HTTPException as error:
            if error.status_code != 404:
                raise
            return {"source": {**source, "closed": True}, "lines": [], "partial": False}
        return {"source": {**source, "closed": False}, "lines": list(beginnings(blocks, rows=True)), "partial": partial}

    @router.get(base + "/notion/task-source/choices")
    def choices(workspace_id: UUID, _=Depends(member)):
        """Shared pages and tables, and the pages and tables that lie on them."""
        found = []
        for root in store.roots(workspace_id):
            found.append(
                {"page_id": root["id"], "block_id": None, "title": root["title"], "table": root["table"], "inside": ""}
            )
            if root["table"]:
                continue
            try:
                blocks = store.read(workspace_id, root["id"])["blocks"]
            except HTTPException:
                continue  # the others can still be chosen
            for _, item in walk(blocks, copied=False):
                if item.get("type") == "child_page":
                    found.append(
                        {
                            "page_id": item["id"],
                            "block_id": None,
                            "title": item.get("title") or "Untitled",
                            "table": False,
                            "inside": root["title"],
                        }
                    )
                elif item.get("type") == "child_database" and item.get("tables"):
                    found.append(
                        {
                            "page_id": root["id"],
                            "block_id": item["id"],
                            "title": item.get("title") or "Table",
                            "table": True,
                            "inside": root["title"],
                        }
                    )
        return found

    @router.put(base + "/notion/task-source", status_code=204, dependencies=[Depends(check_write_origin)])
    def choose_source(request: Request, workspace_id: UUID, source: Source, user=Depends(member)):
        place = source.model_dump()
        blocks, _ = content(workspace_id, place)
        title = blocks[0].get("title") if source.block_id else store.read(workspace_id, source.page_id)["title"]
        with team(request, workspace_id, user) as db:
            db.execute(
                """
                INSERT INTO task_sources (workspace_id, page_id, block_id, title) VALUES (%s, %s, %s, %s)
                ON CONFLICT (workspace_id) DO UPDATE SET page_id = excluded.page_id, block_id = excluded.block_id, title = excluded.title
            """,
                (workspace_id, source.page_id, source.block_id, (title or "Untitled")[:200]),
            )

    @router.get(base + "/notion/pages/{page_id}/tasks")
    def described(request: Request, workspace_id: UUID, page_id: UUID, user=Depends(member)):
        """Tasks that are described on the page, and the lines where a description may begin."""
        blocks = store.read(workspace_id, page_id)["blocks"]
        texts = {item["id"]: name(item)[:200] for _, item in walk(blocks)}
        with team(request, workspace_id, user) as db:
            source = chosen(db, workspace_id)
            links = db.execute(
                """
                SELECT d.block_id, d.title AS known_as, t.id, t.title, t.done, t.meeting_id FROM task_descriptions d
                JOIN tasks t ON t.workspace_id = d.workspace_id AND t.id = d.task_id
                WHERE d.workspace_id = %s AND d.page_id = %s ORDER BY t.done, t.title, t.id
            """,
                (workspace_id, page_id),
            ).fetchall()
            for link in links:  # the text was changed in Notion since then
                now, before = texts.get(str(link["block_id"])), link.pop("known_as")
                if now and now != before:
                    db.execute(
                        "UPDATE task_descriptions SET title = %s WHERE workspace_id = %s AND block_id = %s",
                        (now, workspace_id, link["block_id"]),
                    )
        lines = [item["id"] for item in beginnings(blocks)]
        if source and source["page_id"] == page_id:  # rows are offered as tasks only in the team's list
            held = (
                [item for _, item in walk(blocks) if "type" in item and item["id"] == str(source["block_id"])]
                if source["block_id"]
                else blocks
            )
            lines = list(dict.fromkeys(lines + [item["id"] for item in beginnings(held, rows=True)]))
        return {"lines": lines, "links": links}

    def text_of(workspace_id, page_id, block_id):
        blocks = store.read(workspace_id, page_id)["blocks"]
        title = next((name(item) for _, item in walk(blocks) if item["id"] == str(block_id)), "")
        if not title:
            raise HTTPException(404, "This text is no longer on the page. Refresh it.")
        return title

    def describe(db, workspace_id, task_id, block_id, page_id, title):
        db.execute(
            """
            INSERT INTO task_descriptions (workspace_id, task_id, block_id, page_id, title) VALUES (%s, %s, %s, %s, %s)
            ON CONFLICT (workspace_id, task_id, block_id) DO NOTHING
        """,
            (workspace_id, task_id, block_id, page_id, title[:200]),
        )

    @router.post(base + "/notion/lines/{block_id}/task", dependencies=[Depends(check_write_origin)])
    def take(request: Request, workspace_id: UUID, block_id: UUID, data: Taken, user=Depends(member)):
        """The task of the next meeting that this text describes, now with this person. It is made once, however many
        people press at the same moment and however often the request is repeated."""
        title = text_of(workspace_id, data.page_id, block_id)
        with team(request, workspace_id, user) as db:
            lock_team(db, workspace_id)  # from here on one after another
            person = choose_people(db, workspace_id, [data.person])[0]
            meeting = db.execute(
                "SELECT legacy_id AS id FROM meetings WHERE workspace_id = %s AND status = 'active'", (workspace_id,)
            ).fetchone()
            if not meeting:
                raise HTTPException(409, "Set the next meeting first: tasks belong to a meeting")
            same = [
                task
                for row in db.execute(
                    """
                SELECT t.id FROM task_descriptions d JOIN tasks t ON t.workspace_id = d.workspace_id AND t.id = d.task_id
                WHERE d.workspace_id = %s AND d.block_id = %s AND (t.meeting_id = %s OR t.meeting_id IS NULL AND NOT t.done)
                ORDER BY t.meeting_id NULLS LAST, t.created_at, t.id
            """,
                    (workspace_id, block_id, meeting["id"]),
                ).fetchall()
                for task in read_tasks(db, workspace_id, row["id"])
            ]
            if same and same[0]["meeting_id"] is None:  # it was only on Roadmap so far: now it is on the meeting too
                query(db, "SELECT set_task_meeting(%s, %s, %s)", (workspace_id, same[0]["id"], meeting["id"]))
            mine = next(
                (
                    task
                    for task in same
                    if person["id"] in (task["assignee_user_id"], *(helper["id"] for helper in task["helpers"]))
                ),
                None,
            )
            if mine:
                return {"id": mine["id"]}
            if same:
                join_task(db, workspace_id, same[0], person)
                return {"id": same[0]["id"]}
            task = uuid4()
            add_task(db, workspace_id, task, task_title(title), meeting["id"], [person])
            describe(db, workspace_id, task, block_id, data.page_id, title)
            return {"id": task}

    @router.put(route, status_code=204, dependencies=[Depends(check_write_origin)])
    def link(request: Request, workspace_id: UUID, task_id: UUID, block_id: UUID, place: Place, user=Depends(member)):
        title = text_of(workspace_id, place.page_id, block_id)
        with team(request, workspace_id, user) as db:
            require_task(db, workspace_id, task_id)
            describe(db, workspace_id, task_id, block_id, place.page_id, title)

    @router.delete(route, status_code=204, dependencies=[Depends(check_write_origin)])
    def unlink(workspace_id: UUID, task_id: UUID, block_id: UUID, db=Depends(team_connection)):
        require_task(db, workspace_id, task_id)
        db.execute(
            "DELETE FROM task_descriptions WHERE workspace_id = %s AND task_id = %s AND block_id = %s",
            (workspace_id, task_id, block_id),
        )
