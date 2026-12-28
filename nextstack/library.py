"""Team library with private files and versioned Markdown."""

import hashlib
import json
import os
import re
import subprocess
import sys
import threading
from pathlib import Path
from typing import Annotated
from urllib.parse import quote
from uuid import UUID

from fastapi import Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse, Response
from psycopg import Connection
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field, field_validator

from nextstack.library_text import UNTITLED_MD, clean_title, md_filename, md_heading
from nextstack.teams import query

VIZ_CSP = (
    "sandbox allow-scripts allow-pointer-lock allow-downloads; frame-ancestors 'self'; "
    "default-src 'self' 'unsafe-inline' 'unsafe-eval' data: blob: https://cdn.jsdelivr.net https://unpkg.com "
    "https://cdnjs.cloudflare.com https://fonts.googleapis.com https://fonts.gstatic.com; "
    "connect-src 'none'; form-action 'none'; base-uri 'none'"
)


ONE_READING = threading.Lock()  # a PDF is read in a process of its own, and the server has memory for one


def pdf_pages(path, first, count):
    if not ONE_READING.acquire(timeout=20):
        raise HTTPException(503, "Another PDF is being read. Try again in a moment.")
    try:
        done = subprocess.run(
            [sys.executable, "-m", "nextstack.pdf_text", str(path), str(first), str(count)],
            capture_output=True,
            encoding="utf-8",
            check=True,
            timeout=45,
        )
        return json.loads(done.stdout)
    except subprocess.TimeoutExpired as error:
        raise HTTPException(503, "Reading takes too long. Ask for fewer pages.") from error
    except (subprocess.CalledProcessError, ValueError) as error:
        raise HTTPException(
            422, "The text of this PDF cannot be read: it is damaged, protected or too heavy"
        ) from error
    finally:
        ONE_READING.release()


def require_row(connection, sql, params):
    row = connection.execute(sql, params).fetchone()
    if row is None:
        raise HTTPException(404, "Library item not found")
    return row


def private_file(workspace_id, name, media_type, filename=None):
    root = os.environ.get("BLACKLODGE_FILE_ROOT")
    if not root:
        raise HTTPException(503, "File storage unavailable")
    folder = Path(root) / str(workspace_id)
    path = folder / name
    if folder.is_symlink() or path.is_symlink() or not path.is_file():
        raise HTTPException(404, "File not found")
    headers = {
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "no-referrer",
        "Cross-Origin-Resource-Policy": "same-origin",
    }
    if media_type == "text/html":
        headers["Content-Security-Policy"] = VIZ_CSP
    return FileResponse(
        path, media_type=media_type, filename=filename, content_disposition_type="inline", headers=headers
    )


PLAYER = Path(__file__).parent.parent / "app" / "static" / "viz.js"
MAX_REWRITTEN = 20 * 1024 * 1024  # a larger page goes from the disk as it is: the server has little memory


def playable(response):
    """The page for the screen. A presentation names the player by a fixed address, and browsers keep an old copy of it.
    The address gets the fingerprint of the current player. Agents and downloads receive the file as it was saved."""
    if not PLAYER.is_file() or Path(response.path).stat().st_size > MAX_REWRITTEN:
        return response
    mark = hashlib.sha256(PLAYER.read_bytes()).hexdigest()[:12].encode()
    html = re.sub(rb"(/static/viz\.js)(\?v=\w+)?(?=[\"'])", rb"\1?v=" + mark, Path(response.path).read_bytes())
    headers = {
        name: response.headers[name]
        for name in (
            "Content-Security-Policy",
            "X-Content-Type-Options",
            "Referrer-Policy",
            "Cross-Origin-Resource-Policy",
        )
    }
    return Response(html, media_type="text/html", headers=headers)


class MarkdownDraft(BaseModel):
    revision: int = Field(strict=True, ge=0, lt=2**63 - 1)
    text: str
    keep_previous: bool = False  # do not merge with the previous autosave, so that it stays in History

    @field_validator("text")
    @classmethod
    def valid_text(cls, value: str) -> str:
        if "\x00" in value:
            raise ValueError("Markdown cannot contain a NUL character")
        return value


def add_library_routes(router, identity, team_connection, check_write_origin):
    from nextstack.task_descriptions import scoped

    base = "/workspaces/{workspace_id}/library"
    paper = base + "/{paper_id}"

    @router.get(base)
    def library(workspace_id: UUID, connection: Connection = Depends(team_connection)):
        groups = connection.execute(
            """
            SELECT id, name, pos, created_at FROM library_groups WHERE workspace_id = %s ORDER BY pos, id
        """,
            (workspace_id,),
        ).fetchall()
        papers = connection.execute(
            """
            SELECT p.id, p.group_id, p.title, p.metadata, p.metadata_revision, f.size AS pdf_size,
                   EXISTS (SELECT 1 FROM library_markdown m WHERE m.workspace_id = p.workspace_id
                           AND m.paper_id = p.id AND m.current) AS has_markdown,
                   (SELECT m.revision FROM library_markdown m WHERE m.workspace_id = p.workspace_id
                    AND m.paper_id = p.id AND m.current) AS markdown_revision,
                   (SELECT jsonb_agg(jsonb_build_object('id', v.id, 'title', v.title, 'revision', r.revision) ORDER BY v.id)
                    FROM library_visualizations v JOIN library_visualization_files r
                      ON r.workspace_id = v.workspace_id AND r.visualization_id = v.id AND r.current
                    WHERE v.workspace_id = p.workspace_id AND v.paper_id = p.id) AS visualizations,
                   (SELECT jsonb_build_object('id', v.id, 'revision', r.revision) FROM library_visualizations v
                    JOIN library_visualization_files r
                      ON r.workspace_id = v.workspace_id AND r.visualization_id = v.id AND r.current
                    WHERE v.workspace_id = p.workspace_id AND v.paper_id = p.id ORDER BY v.id LIMIT 1) AS preview,
                   (SELECT count(*) FROM task_papers t WHERE t.workspace_id = p.workspace_id AND t.paper_id = p.id) AS task_count
            FROM library_papers p
            LEFT JOIN library_files f ON f.workspace_id = p.workspace_id AND f.name = p.pdf
            WHERE p.workspace_id = %s ORDER BY p.id
        """,
            (workspace_id,),
        ).fetchall()
        return {"groups": groups, "papers": papers}

    @router.get(paper)
    def detail(workspace_id: UUID, paper_id: int, connection: Connection = Depends(team_connection)):
        result = require_row(
            connection,
            """
            SELECT p.id, p.group_id, p.title, p.metadata, p.metadata_revision, f.size AS pdf_size,
                   CASE WHEN p.pdf IS NULL AND p.metadata ? 'arxiv_id'
                        THEN arxiv_pdf_download_status(p.workspace_id, p.id) END AS pdf_download,
                   EXISTS (SELECT 1 FROM library_markdown m WHERE m.workspace_id = p.workspace_id
                           AND m.paper_id = p.id AND m.current) AS has_markdown,
                   (SELECT m.revision FROM library_markdown m WHERE m.workspace_id = p.workspace_id
                    AND m.paper_id = p.id AND m.current) AS markdown_revision
            FROM library_papers p
            LEFT JOIN library_files f ON f.workspace_id = p.workspace_id AND f.name = p.pdf
            WHERE p.workspace_id = %s AND p.id = %s
        """,
            (workspace_id, paper_id),
        )
        result["visualizations"] = connection.execute(
            """
            SELECT v.id, v.title, v.metadata, r.revision
            FROM library_visualizations v
            JOIN library_visualization_files r
              ON r.workspace_id = v.workspace_id AND r.visualization_id = v.id AND r.current
            WHERE v.workspace_id = %s AND v.paper_id = %s ORDER BY v.id
        """,
            (workspace_id, paper_id),
        ).fetchall()
        result["used_in_tasks"] = connection.execute(
            """
            SELECT t.id, t.title, t.done, t.meeting_id FROM task_papers link
            JOIN tasks t ON t.workspace_id = link.workspace_id AND t.id = link.task_id
            WHERE link.workspace_id = %s AND link.paper_id = %s ORDER BY t.title, t.id
        """,
            (workspace_id, paper_id),
        ).fetchall()
        return result

    @router.get(paper + "/pdf")
    def pdf(workspace_id: UUID, paper_id: int, connection: Connection = Depends(team_connection)):
        row = require_row(
            connection,
            """
            SELECT pdf FROM library_papers WHERE workspace_id = %s AND id = %s AND pdf IS NOT NULL
        """,
            (workspace_id, paper_id),
        )
        return private_file(workspace_id, row["pdf"], "application/pdf", f"paper-{paper_id}.pdf")

    @router.get(paper + "/pdf/text")
    def pdf_text(
        workspace_id: UUID,
        paper_id: int,
        request: Request,
        page: Annotated[int, Query(ge=1, le=100_000)] = 1,
        pages: Annotated[int, Query(ge=1, le=30)] = 10,
        user=Depends(identity),
    ):
        """The text by pages. The connection to the database is given back before the reading."""
        with scoped(request.app.state.pool, workspace_id, user.id) as connection:
            row = require_row(
                connection,
                """
                SELECT pdf FROM library_papers WHERE workspace_id = %s AND id = %s AND pdf IS NOT NULL
            """,
                (workspace_id, paper_id),
            )
        found = pdf_pages(private_file(workspace_id, row["pdf"], "application/pdf").path, page, pages)
        if page > found["count"]:
            raise HTTPException(404, f"This PDF has {found['count']} pages")
        last = page + len(found["pages"])
        return {
            "page_count": found["count"],
            "pages": [{"page": page + index, "text": text} for index, text in enumerate(found["pages"])],
            **({"next_page": last} if last <= found["count"] else {}),
            **({"cut": f"page {page} is longer than one answer"} if found["cut"] else {}),
        }

    @router.get(paper + "/md/versions")
    def markdown_versions(workspace_id: UUID, paper_id: int, connection: Connection = Depends(team_connection)):
        require_row(
            connection, "SELECT id FROM library_papers WHERE workspace_id = %s AND id = %s", (workspace_id, paper_id)
        )
        return connection.execute(
            """
            SELECT revision, legacy_version_id, current, edited_by, happened_at, octet_length(body) AS size
            FROM library_markdown WHERE workspace_id = %s AND paper_id = %s ORDER BY revision DESC
        """,
            (workspace_id, paper_id),
        ).fetchall()

    @router.get(paper + "/md/file")
    def markdown_file(workspace_id: UUID, paper_id: int, connection: Connection = Depends(team_connection)):
        row = require_row(
            connection,
            """
            SELECT p.title, m.body FROM library_markdown m
            JOIN library_papers p ON p.workspace_id = m.workspace_id AND p.id = m.paper_id
            WHERE m.workspace_id = %s AND m.paper_id = %s AND m.current
        """,
            (workspace_id, paper_id),
        )
        return Response(
            row["body"],
            media_type="text/markdown; charset=utf-8",
            headers={
                "Content-Disposition": "attachment; filename*=UTF-8''" + quote(md_filename(row["title"])),
                "X-Content-Type-Options": "nosniff",
            },
        )

    @router.get(paper + "/md")
    @router.get(paper + "/md/versions/{revision}")
    def markdown(
        workspace_id: UUID,
        paper_id: int,
        revision: int | None = None,
        connection: Connection = Depends(team_connection),
    ):
        return require_row(
            connection,
            """
            SELECT revision, legacy_version_id, current, body AS text, edited_by, happened_at
            FROM library_markdown WHERE workspace_id = %s AND paper_id = %s
              AND CASE WHEN %s::bigint IS NULL THEN current ELSE revision = %s END
        """,
            (workspace_id, paper_id, revision, revision),
        )

    @router.put(paper + "/md", dependencies=[Depends(check_write_origin)])
    def save_markdown(
        workspace_id: UUID, paper_id: int, draft: MarkdownDraft, connection: Connection = Depends(team_connection)
    ):
        saved = query(
            connection,
            """
            SELECT revision, legacy_version_id, current, body AS text, edited_by, happened_at
            FROM save_library_markdown(%s, %s, %s, %s, %s)
        """,
            (workspace_id, paper_id, draft.revision, draft.text, draft.keep_previous),
        ).fetchone()
        # A new document without a name takes it from its first heading.
        heading = md_heading(draft.text)
        if (
            heading
            and connection.execute(
                "SELECT 1 FROM library_papers WHERE workspace_id = %s AND id = %s AND title = %s",
                (workspace_id, paper_id, UNTITLED_MD),
            ).fetchone()
        ):
            query(
                connection,
                "SELECT edit_library_paper(%s, %s, NULL, %s, NULL)",
                (workspace_id, paper_id, Jsonb({"title": clean_title(heading)})),
            )
        return saved

    viz = paper + "/viz/{visualization_id}"

    @router.get(viz + "/versions")
    def visualization_versions(
        workspace_id: UUID, paper_id: int, visualization_id: int, connection: Connection = Depends(team_connection)
    ):
        require_row(
            connection,
            """
            SELECT id FROM library_visualizations WHERE workspace_id = %s AND paper_id = %s AND id = %s
        """,
            (workspace_id, paper_id, visualization_id),
        )
        return connection.execute(
            """
            SELECT r.revision, r.legacy_version_id, r.current, r.edited_by, r.note, r.happened_at, f.size
            FROM library_visualization_files r
            JOIN library_files f ON f.workspace_id = r.workspace_id AND f.name = r.name
            WHERE r.workspace_id = %s AND r.visualization_id = %s ORDER BY r.revision DESC
        """,
            (workspace_id, visualization_id),
        ).fetchall()

    @router.get(viz)
    @router.get(viz + "/versions/{revision}")
    def visualization(
        workspace_id: UUID,
        paper_id: int,
        visualization_id: int,
        revision: int | None = None,
        show: str | None = None,
        connection: Connection = Depends(team_connection),
    ):
        row = require_row(
            connection,
            """
            SELECT r.name FROM library_visualizations v
            JOIN library_visualization_files r ON r.workspace_id = v.workspace_id AND r.visualization_id = v.id
            WHERE v.workspace_id = %s AND v.paper_id = %s AND v.id = %s
              AND CASE WHEN %s::bigint IS NULL THEN r.current ELSE r.revision = %s END
        """,
            (workspace_id, paper_id, visualization_id, revision, revision),
        )
        response = private_file(workspace_id, row["name"], "text/html")
        return playable(response) if show else response
