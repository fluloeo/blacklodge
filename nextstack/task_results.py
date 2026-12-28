"""The result of a task: Markdown with its versions, and links to pages outside of the site."""

from typing import Annotated
from urllib.parse import quote, urlsplit
from uuid import UUID, uuid4

from fastapi import Depends, HTTPException, Path
from fastapi.responses import Response
from psycopg import Connection
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from nextstack.task_materials import require_task
from nextstack.teams import lock_team

Version = Annotated[int, Path(ge=1, le=2**31 - 1)]
SITTING = "10 minutes"  # saves of one person within this time make one version


class Result(BaseModel):
    text: str = Field(max_length=1048576, pattern=r"^[^\x00]*$")
    revision: int = Field(strict=True, ge=0, le=2**31 - 2)
    keep_previous: StrictBool = False


class Link(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    url: str = Field(max_length=2000, pattern=r"^https?://\S+$")
    title: str = Field(default="", max_length=300, pattern=r"^[^\x00]*$")


class Links(BaseModel):
    links: list[Link] = Field(min_length=1, max_length=20)


def link_name(url):
    """github.com/team/project: what a person reads in an address."""
    try:
        parts = urlsplit(url)
    except ValueError:
        raise HTTPException(422, "This is not a web address") from None
    return (parts.netloc.removeprefix("www.") + parts.path.rstrip("/"))[:300] or url[:300]


def add_task_results(router, identity, team_connection, check_write_origin):
    base = "/workspaces/{workspace_id}/tasks/{task_id}"
    write = [Depends(check_write_origin)]

    def latest(db, workspace_id, task_id):
        return db.execute(
            """
            SELECT revision, body AS text, edited_by, begun_at > now() - %s::interval AS fresh FROM task_results
            WHERE workspace_id = %s AND task_id = %s ORDER BY revision DESC LIMIT 1
        """,
            (SITTING, workspace_id, task_id),
        ).fetchone()

    @router.get(base + "/result")
    def result(workspace_id: UUID, task_id: UUID, db: Connection = Depends(team_connection)):
        require_task(db, workspace_id, task_id)
        now = latest(db, workspace_id, task_id)
        return {"revision": now["revision"], "text": now["text"]} if now else {"revision": 0, "text": ""}

    @router.put(base + "/result", dependencies=write)
    def save(
        workspace_id: UUID,
        task_id: UUID,
        data: Result,
        db: Connection = Depends(team_connection),
        user=Depends(identity),
    ):
        if len(data.text.encode()) > 1048576:
            raise HTTPException(413, "A result can be up to 1 MiB")
        lock_team(db, workspace_id)
        require_task(db, workspace_id, task_id)
        now = latest(db, workspace_id, task_id)
        if (now["text"] if now else "") == data.text:  # saved already: the first answer may have been lost
            return {"revision": now["revision"] if now else 0, "text": data.text}
        if (now["revision"] if now else 0) != data.revision:
            raise HTTPException(409, "Someone changed this result meanwhile")
        if now and now["edited_by"] == user.id and now["fresh"] and not data.keep_previous:
            db.execute(
                "UPDATE task_results SET revision = revision + 1, body = %s, saved_at = now() WHERE workspace_id = %s AND task_id = %s AND revision = %s",
                (data.text, workspace_id, task_id, now["revision"]),
            )
        else:
            db.execute(
                "INSERT INTO task_results (workspace_id, task_id, revision, body, edited_by) VALUES (%s, %s, %s, %s, %s)",
                (workspace_id, task_id, data.revision + 1, data.text, user.id),
            )
        return {"revision": data.revision + 1, "text": data.text}

    @router.get(base + "/result/versions")
    def versions(workspace_id: UUID, task_id: UUID, db: Connection = Depends(team_connection)):
        require_task(db, workspace_id, task_id)
        return db.execute(
            """
            SELECT r.revision, r.revision = max(r.revision) OVER () AS current, coalesce(m.name, r.edited_by) AS edited_by,
                   floor(extract(epoch FROM r.saved_at) * 1000)::bigint AS happened_at, octet_length(r.body) AS size
            FROM task_results r LEFT JOIN task_roster(r.workspace_id) m ON m.id = r.edited_by
            WHERE r.workspace_id = %s AND r.task_id = %s ORDER BY r.revision DESC
        """,
            (workspace_id, task_id),
        ).fetchall()

    @router.get(base + "/result/versions/{version}")
    def version(workspace_id: UUID, task_id: UUID, version: Version, db: Connection = Depends(team_connection)):
        found = db.execute(
            "SELECT revision, body AS text FROM task_results WHERE workspace_id = %s AND task_id = %s AND revision = %s",
            (workspace_id, task_id, version),
        ).fetchone()
        if not found:
            raise HTTPException(404, "Version not found")
        return found

    @router.get(base + "/result/file")
    def file(workspace_id: UUID, task_id: UUID, db: Connection = Depends(team_connection)):
        now = latest(db, workspace_id, task_id)
        if not now:
            raise HTTPException(404, "This task has no result yet")
        title = db.execute(
            "SELECT title FROM tasks WHERE workspace_id = %s AND id = %s", (workspace_id, task_id)
        ).fetchone()["title"]
        name = "".join(c for c in title[:80] if c not in '/\\:*?"<>|' and ord(c) > 31).strip(" .") or "result"
        return Response(
            now["text"],
            media_type="text/markdown",
            headers={
                "Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}.md",
                "X-Content-Type-Options": "nosniff",
            },
        )

    def attach_link(db, workspace_id, task_id, link_id, link):
        if db.execute(
            "INSERT INTO task_links (workspace_id, task_id, id, url, title) VALUES (%s, %s, %s, %s, %s) ON CONFLICT DO NOTHING RETURNING id",
            (workspace_id, task_id, link_id, link.url, link.title or link_name(link.url)),
        ).fetchone():
            return
        # Once is enough for the same page. Anything else would be lost without a word.
        for old in db.execute(
            "SELECT id, url, title FROM task_links WHERE workspace_id = %s AND task_id = %s AND (id = %s OR url = %s)",
            (workspace_id, task_id, link_id, link.url),
        ).fetchall():
            if old["url"] != link.url:
                raise HTTPException(409, "A different link already uses this ID")
            if link.title and old["title"] != link.title:
                raise HTTPException(
                    409, f"This page is attached already as “{old['title']}”. Remove it first to give it another name."
                )

    @router.put(base + "/links/{link_id}", status_code=204, dependencies=write)
    def add_link(
        workspace_id: UUID, task_id: UUID, link_id: UUID, link: Link, db: Connection = Depends(team_connection)
    ):
        require_task(db, workspace_id, task_id)
        attach_link(db, workspace_id, task_id, link_id, link)

    @router.post(base + "/links", status_code=204, dependencies=write)
    def add_links(workspace_id: UUID, task_id: UUID, data: Links, db: Connection = Depends(team_connection)):
        """All of them or none."""
        lock_team(db, workspace_id)
        require_task(db, workspace_id, task_id)
        for link in data.links:
            attach_link(db, workspace_id, task_id, uuid4(), link)

    @router.delete(base + "/links/{link_id}", status_code=204, dependencies=write)
    def remove_link(workspace_id: UUID, task_id: UUID, link_id: UUID, db: Connection = Depends(team_connection)):
        require_task(db, workspace_id, task_id)
        db.execute(
            "DELETE FROM task_links WHERE workspace_id = %s AND task_id = %s AND id = %s",
            (workspace_id, task_id, link_id),
        )
