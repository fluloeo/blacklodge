"""Private Markdown reports and links between tasks and library articles."""

from codecs import getincrementaldecoder
from typing import Annotated
from urllib.parse import quote
from uuid import UUID

from fastapi import Depends, HTTPException, Query, Request
from fastapi.responses import Response
from psycopg import Connection
from pydantic import BaseModel, ConfigDict, Field

from nextstack.teams import lock_team

MAX_REPORT_BYTES = (
    10 * 1024 * 1024
)  # it goes through the memory whole, several times over, and the server has little of it


PaperIds = Annotated[list[int], Field(max_length=50)]


class PaperChanges(BaseModel):
    model_config = ConfigDict(extra="forbid")
    attach: PaperIds = []
    detach: PaperIds = []


def require_task(db, workspace_id, task_id):
    if not db.execute("SELECT 1 FROM tasks WHERE workspace_id = %s AND id = %s", (workspace_id, task_id)).fetchone():
        raise HTTPException(404, "Task not found")


def add_task_materials(router, identity, team_connection, check_write_origin):
    base = "/workspaces/{workspace_id}/tasks/{task_id}"
    report_route = base + "/reports/{report_id}"
    paper_route = base + "/papers/{paper_id}"
    write = [Depends(check_write_origin)]

    async def read_report(request: Request, _: object = Depends(identity)):
        origin = request.headers.get("origin")
        if origin and origin != str(request.base_url).rstrip("/"):
            raise HTTPException(403, "Request must come from this site")
        if request.headers.get("content-type", "").split(";")[0].strip().lower() != "text/markdown":
            raise HTTPException(415, "Expected text/markdown")
        if (
            request.headers.get("content-length", "").isdigit()
            and int(request.headers["content-length"]) > MAX_REPORT_BYTES
        ):
            raise HTTPException(413, "A report can be up to 10 MiB")
        content = bytearray()
        decoder = getincrementaldecoder("utf-8")()
        try:
            async for chunk in request.stream():
                if len(content) + len(chunk) > MAX_REPORT_BYTES:
                    raise HTTPException(413, "A report can be up to 10 MiB")
                decoder.decode(chunk)
                content.extend(chunk)
            decoder.decode(b"", final=True)
        except UnicodeDecodeError as error:
            raise HTTPException(400, "Save the Markdown file as UTF-8") from error
        return bytes(content)

    @router.get(base + "/materials")
    def materials(workspace_id: UUID, task_id: UUID, db: Connection = Depends(team_connection)):
        require_task(db, workspace_id, task_id)
        params = (workspace_id, task_id)
        return {
            "reports": db.execute(
                """
                SELECT id, filename, size FROM task_reports
                WHERE workspace_id = %s AND task_id = %s ORDER BY filename, id
            """,
                params,
            ).fetchall(),
            "papers": db.execute(
                """
                SELECT p.id, p.title FROM task_papers link
                JOIN library_papers p ON p.workspace_id = link.workspace_id AND p.id = link.paper_id
                WHERE link.workspace_id = %s AND link.task_id = %s ORDER BY p.title, p.id
            """,
                params,
            ).fetchall(),
            "descriptions": db.execute(
                """
                SELECT page_id, block_id, title FROM task_descriptions
                WHERE workspace_id = %s AND task_id = %s ORDER BY title, block_id
            """,
                params,
            ).fetchall(),
            "links": db.execute(
                """
                SELECT id, url, title FROM task_links WHERE workspace_id = %s AND task_id = %s ORDER BY title, id
            """,
                params,
            ).fetchall(),
            "moves": db.execute(
                """
                SELECT from_meeting_id, to_meeting_id, moved_at FROM task_moves
                WHERE workspace_id = %s AND task_id = %s ORDER BY revision DESC
            """,
                params,
            ).fetchall(),
        }

    @router.put(report_route, status_code=201)
    def upload_report(
        workspace_id: UUID,
        task_id: UUID,
        report_id: UUID,
        filename: str = Query(min_length=4, max_length=150),
        content: bytes = Depends(read_report),
        db: Connection = Depends(team_connection),
    ):
        require_task(db, workspace_id, task_id)
        if not filename.lower().endswith(".md") or any(c in "/\\" or ord(c) < 32 or ord(c) == 127 for c in filename):
            raise HTTPException(400, "Choose a Markdown file ending in .md")
        params = (workspace_id, task_id, report_id)
        report = db.execute(
            """
            INSERT INTO task_reports (workspace_id, task_id, id, filename, content)
            VALUES (%s, %s, %s, %s, %s)
            ON CONFLICT DO NOTHING RETURNING id, filename, size
        """,
            (*params, filename, content),
        ).fetchone()
        if report:
            return report
        report = db.execute(
            """
            SELECT id, filename, size FROM task_reports
            WHERE workspace_id = %s AND task_id = %s AND id = %s AND filename = %s AND content = %s
        """,
            (*params, filename, content),
        ).fetchone()
        if not report:
            raise HTTPException(409, "A different report already uses this ID")
        return report

    @router.get(report_route)
    def open_report(
        workspace_id: UUID,
        task_id: UUID,
        report_id: UUID,
        download: bool = False,
        db: Connection = Depends(team_connection),
    ):
        report = db.execute(
            """
            SELECT filename, content FROM task_reports WHERE workspace_id = %s AND task_id = %s AND id = %s
        """,
            (workspace_id, task_id, report_id),
        ).fetchone()
        if not report:
            raise HTTPException(404, "Report not found")
        disposition = "attachment" if download else "inline"
        return Response(
            report["content"],
            media_type="text/plain",
            headers={
                "Content-Disposition": f"{disposition}; filename*=UTF-8''{quote(report['filename'])}",
                "X-Content-Type-Options": "nosniff",
            },
        )

    @router.delete(report_route, status_code=204, dependencies=write)
    def detach_report(workspace_id: UUID, task_id: UUID, report_id: UUID, db: Connection = Depends(team_connection)):
        require_task(db, workspace_id, task_id)
        db.execute(
            "DELETE FROM task_reports WHERE workspace_id = %s AND task_id = %s AND id = %s",
            (workspace_id, task_id, report_id),
        )

    @router.post(base + "/papers", status_code=204, dependencies=write)
    def change_papers(
        workspace_id: UUID, task_id: UUID, change: PaperChanges, db: Connection = Depends(team_connection)
    ):
        """Several papers at once: all of them or none."""
        lock_team(db, workspace_id)  # an attached paper gets its status, so two people would wait for each other
        require_task(db, workspace_id, task_id)
        known = {
            row["id"]
            for row in db.execute(
                "SELECT id FROM library_papers WHERE workspace_id = %s AND id = ANY(%s)", (workspace_id, change.attach)
            ).fetchall()
        }
        if missing := sorted(set(change.attach) - known):
            raise HTTPException(404, "Not in the library: " + ", ".join(map(str, missing)) + ". Nothing was changed.")
        for paper in dict.fromkeys(change.attach):
            db.execute(
                "INSERT INTO task_papers VALUES (%s, %s, %s) ON CONFLICT DO NOTHING", (workspace_id, task_id, paper)
            )
        db.execute(
            "DELETE FROM task_papers WHERE workspace_id = %s AND task_id = %s AND paper_id = ANY(%s)",
            (workspace_id, task_id, change.detach),
        )

    @router.put(paper_route, status_code=204, dependencies=write)
    def attach_paper(workspace_id: UUID, task_id: UUID, paper_id: int, db: Connection = Depends(team_connection)):
        lock_team(db, workspace_id)
        require_task(db, workspace_id, task_id)
        if not db.execute(
            "SELECT 1 FROM library_papers WHERE workspace_id = %s AND id = %s", (workspace_id, paper_id)
        ).fetchone():
            raise HTTPException(404, "Article not found")
        db.execute(
            "INSERT INTO task_papers VALUES (%s, %s, %s) ON CONFLICT DO NOTHING", (workspace_id, task_id, paper_id)
        )

    @router.delete(paper_route, status_code=204, dependencies=write)
    def detach_paper(workspace_id: UUID, task_id: UUID, paper_id: int, db: Connection = Depends(team_connection)):
        require_task(db, workspace_id, task_id)
        db.execute(
            "DELETE FROM task_papers WHERE workspace_id = %s AND task_id = %s AND paper_id = %s",
            (workspace_id, task_id, paper_id),
        )
