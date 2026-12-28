"""Create library entries and stream private file uploads."""

import hashlib
import os
from codecs import getincrementaldecoder
from contextlib import asynccontextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import NamedTuple
from urllib.parse import unquote
from uuid import UUID

import anyio
from fastapi import Depends, HTTPException, Query, Request
from psycopg import Connection, errors
from psycopg.types.json import Jsonb
from pydantic import AnyHttpUrl, BaseModel, ConfigDict, Field, ValidationError, field_validator

from nextstack.files import publish_files
from nextstack.library import require_row
from nextstack.library_text import (
    UNTITLED_MD,
    LibError,
    clean_md,
    clean_title,
    md_heading,
    md_title_from_file,
    name_from_file,
    norm_title,
    norm_url,
)
from nextstack.paper_similarity import PIPELINE
from nextstack.paper_sources import MAX_PDF as MAX_PDF_BYTES
from nextstack.paper_sources import arxiv_id_from, arxiv_search, download_pdf, pdf_title
from nextstack.teams import query

MAX_HTML_BYTES = MAX_PDF_BYTES


class PaperDraft(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    request_id: UUID
    title: str = Field(min_length=1, max_length=300)
    authors: str = Field(default="", max_length=2000)
    source_url: AnyHttpUrl | None = None
    notion_url: AnyHttpUrl | None = None
    group_id: int | None = Field(default=None, strict=True, ge=1, le=2**63 - 1)

    @field_validator("title", "authors")
    @classmethod
    def no_nul(cls, value: str) -> str:
        if "\x00" in value:
            raise ValueError("Text cannot contain a NUL character")
        return value


class MetadataDraft(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    title: str = Field(min_length=1, max_length=300, pattern=r"^[^\x00]+$")
    authors: str = Field(max_length=2000, pattern=r"^[^\x00]*$")
    revision: int = Field(strict=True, ge=1, lt=2**31 - 1)


class PaperMove(BaseModel):
    revision: int = Field(strict=True, ge=1, lt=2**31 - 1)
    group_id: int | None = Field(strict=True, ge=1, le=2**63 - 1)


class ArxivDraft(BaseModel):
    request_id: UUID
    arxiv_id: str = Field(min_length=1, max_length=100)
    group_id: int | None = Field(default=None, strict=True, ge=1, le=2**63 - 1)


class LinkDraft(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    request_id: UUID
    url: AnyHttpUrl
    title: str = Field(default="", max_length=300)
    notion_url: AnyHttpUrl | None = None
    note: str = Field(default="", max_length=5000)
    authors: str = Field(default="", max_length=2000)  # for a link outside arXiv: arXiv knows them itself
    year: int | None = Field(default=None, strict=True, ge=1900, le=2100)
    group_id: int | None = Field(default=None, strict=True, ge=1, le=2**63 - 1)
    section: str = Field(default="", max_length=60)  # a section name, created when missing
    keep_without_pdf: bool = False

    @field_validator("title", "note", "authors", "section")
    @classmethod
    def no_nul(cls, value: str) -> str:
        if "\x00" in value:
            raise ValueError("Text cannot contain a NUL character")
        return value


class DocumentDraft(BaseModel):
    request_id: UUID
    text: str
    filename: str = Field(default="", max_length=300)
    title: str = Field(default="", max_length=300)
    group_id: int | None = Field(default=None, strict=True, ge=1, le=2**63 - 1)


def checked(operation, *args, **options):
    """Run a function of the first version and pass its refusal on."""
    try:
        return operation(*args, **options)
    except LibError as error:
        raise HTTPException(error.status, str(error)) from error


def search_arxiv(query_text):
    try:
        return arxiv_search(query_text)
    except LibError as error:
        raise HTTPException(error.status, str(error)) from error
    except ValueError as error:
        raise HTTPException(502, "arXiv sent an invalid response") from error


class StagedFile(NamedTuple):
    root: Path
    directory: Path
    name: str
    size: int


class VisualizationNote(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    note: str = Field(default="", max_length=300)

    @field_validator("note", "title", check_fields=False)
    @classmethod
    def no_nul(cls, value: str) -> str:
        if "\x00" in value:
            raise ValueError("Text cannot contain a NUL character")
        return value


class VisualizationDraft(VisualizationNote):
    request_id: UUID
    title: str = Field(min_length=1, max_length=120)


class VisualizationRevision(VisualizationNote):
    revision: int = Field(strict=True, ge=1, lt=2**63 - 1)


def metadata(request, model):
    header = request.headers.get("x-visualization-metadata", "")
    try:
        return model.model_validate_json(unquote(header, errors="strict"))
    except (UnicodeError, ValidationError) as error:
        raise HTTPException(422, "Check the visualization title, note and revision") from error


def check_upload_headers(request, media_type, maximum, label):
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != media_type:
        raise HTTPException(415, f"Expected {media_type}")
    length = request.headers.get("content-length")
    if length and length.isdigit() and int(length) > maximum:
        raise HTTPException(413, f"{label} can be up to 100 MiB")


@asynccontextmanager
async def stage_upload(request, extension, maximum, label):
    storage = os.environ.get("BLACKLODGE_FILE_ROOT")
    if not storage:
        raise HTTPException(503, "File storage unavailable")
    root = Path(storage)
    try:
        await anyio.to_thread.run_sync(lambda: root.mkdir(mode=0o700, parents=True, exist_ok=True))
        temporary = await anyio.to_thread.run_sync(lambda: TemporaryDirectory(prefix=".upload-", dir=root))
    except OSError as error:
        raise HTTPException(503, "File storage unavailable") from error
    try:
        directory = Path(temporary.name)
        path = directory / "upload"
        checksum = hashlib.sha256()
        size = 0
        prefix = bytearray()
        decoder = getincrementaldecoder("utf-8")() if extension == "html" else None
        try:
            async with await anyio.open_file(path, "xb") as stream:
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > maximum:
                        raise HTTPException(413, f"{label} can be up to 100 MiB")
                    limit = 2048 if decoder else 5
                    if len(prefix) < limit:
                        prefix.extend(chunk[: limit - len(prefix)])
                    if decoder:
                        if b"\x00" in chunk:
                            raise HTTPException(415, "Expected a UTF-8 HTML document")
                        decoder.decode(chunk)
                    elif not b"%PDF-".startswith(prefix):
                        raise HTTPException(415, "The file does not start with a PDF header")
                    checksum.update(chunk)
                    await stream.write(chunk)
                if decoder:
                    decoder.decode(b"", final=True)
                    if not prefix.removeprefix(b"\xef\xbb\xbf").lstrip().startswith(b"<"):
                        raise HTTPException(415, "Expected an HTML document")
                elif prefix != b"%PDF-":
                    raise HTTPException(415, "The file does not start with a PDF header")
                await stream.flush()
                await anyio.to_thread.run_sync(os.fsync, stream.fileno())
            name = checksum.hexdigest() + "." + extension
            await anyio.to_thread.run_sync(path.rename, directory / name)
        except UnicodeError as error:
            raise HTTPException(415, "Save the HTML document as UTF-8") from error
        except OSError as error:
            raise HTTPException(503, "File storage unavailable") from error
        yield StagedFile(root, directory, name, size)
    finally:
        with anyio.CancelScope(shield=True):
            await anyio.to_thread.run_sync(temporary.cleanup)


def publish_upload(db, workspace_id, staged):
    db.execute("SET CONSTRAINTS ALL IMMEDIATE")
    try:
        publish_files({staged.name: staged.size}, staged.directory, staged.root / str(workspace_id))
    except (OSError, ValueError) as error:
        raise HTTPException(503, "File storage unavailable") from error


def already_here(paper, reason):
    return HTTPException(
        409,
        {
            "message": f"Already in the library ({reason}): {paper['title']}",
            "duplicate": {"id": paper["id"], "title": paper["title"], "reason": reason},
        },
    )


def refuse_duplicate(db, workspace_id, *, title=None, url=None, pdf=None, except_id=None):
    """Point to the article the team already has. Hold the team lock, so that two people cannot add it at once."""
    link, name = norm_url(url) if url else "", norm_title(title)
    for paper in db.execute(
        """
        SELECT id, title, pdf, metadata->>'source_url' AS source_url FROM library_papers
        WHERE workspace_id = %s AND id IS DISTINCT FROM %s ORDER BY id
    """,
        (workspace_id, except_id),
    ).fetchall():
        reason = (
            "the same PDF"
            if pdf and paper["pdf"] == pdf
            else "same link"
            if link and norm_url(paper["source_url"]) == link
            else "same title"
            if name and norm_title(paper["title"]) == name
            else None
        )
        if reason:
            raise already_here(paper, reason)


def add_library_writes(router, identity, team_connection, check_write_origin, check_origin):
    from nextstack.api import Identity

    base = "/workspaces/{workspace_id}/library"

    def save_paper(db, workspace_id, request_id, title, group_id, fields):
        arxiv_id = fields.get("arxiv_id")
        query(db, "SELECT lock_team_writer(%s)", (workspace_id,))
        known = (
            db.execute(
                """
            SELECT id, title, pdf FROM library_papers WHERE workspace_id = %s AND metadata->>'arxiv_id' = %s
        """,
                (workspace_id, arxiv_id),
            ).fetchone()
            if arxiv_id
            else None
        )
        if known and not known["pdf"]:
            paper = {"id": known["id"]}  # asked once more: its PDF is downloaded again
        else:
            try:
                paper = query(
                    db,
                    "SELECT create_library_paper(%s, %s, %s, %s, %s) AS id",
                    (workspace_id, request_id, title, group_id, Jsonb(fields)),
                ).fetchone()
            except errors.UniqueViolation as error:  # a repeated request would have found its own article
                raise already_here(known, "same arXiv article") from error
            # After creation, so that a repeated request finds its own article. A refusal rolls everything back.
            refuse_duplicate(db, workspace_id, title=title, url=fields.get("source_url"), except_id=paper["id"])
        if arxiv_id:
            query(db, "SELECT queue_arxiv_pdf(%s, %s)", (workspace_id, paper["id"]))
        return paper

    def attach_pdf(db, workspace_id, paper_id, staged):
        query(db, "SELECT attach_library_pdf(%s, %s, %s, %s)", (workspace_id, paper_id, staged.name, staged.size))
        query(db, "SELECT queue_paper_index(%s, %s, %s)", (workspace_id, paper_id, PIPELINE))
        publish_upload(db, workspace_id, staged)

    @router.post(base, status_code=201, dependencies=[Depends(check_write_origin)])
    def create(workspace_id: UUID, draft: PaperDraft, db: Connection = Depends(team_connection)):
        fields = draft.model_dump(mode="json", include={"authors", "source_url", "notion_url"}, exclude_none=True)
        arxiv_id = arxiv_id_from(fields.get("source_url"))
        if arxiv_id:
            fields.update(kind="arxiv", arxiv_id=arxiv_id)
        return save_paper(db, workspace_id, draft.request_id, draft.title, draft.group_id, fields)

    @router.patch(base + "/{paper_id}/metadata", dependencies=[Depends(check_write_origin)])
    def edit_metadata(
        workspace_id: UUID, paper_id: int, draft: MetadataDraft, db: Connection = Depends(team_connection)
    ):
        return query(
            db,
            "SELECT edit_library_metadata(%s, %s, %s, %s, %s) AS metadata_revision",
            (workspace_id, paper_id, draft.revision, draft.title, draft.authors),
        ).fetchone()

    @router.patch(base + "/{paper_id}/section", dependencies=[Depends(check_write_origin)])
    def move(workspace_id: UUID, paper_id: int, draft: PaperMove, db: Connection = Depends(team_connection)):
        return query(
            db,
            "SELECT move_library_paper(%s, %s, %s, %s) AS metadata_revision",
            (workspace_id, paper_id, draft.revision, draft.group_id),
        ).fetchone()

    def authorize_arxiv(request: Request, workspace_id: UUID, user: Identity = Depends(identity)):
        # Do not hold a pooled connection while waiting for the upstream search.
        with request.app.state.pool.connection() as db, db.transaction():
            db.execute("SELECT set_config('blacklodge.user_id', %s, true)", (user.id,))
            require_row(db, "SELECT id FROM workspaces WHERE id = %s", (workspace_id,))

    @router.get(base + "/arxiv/search", dependencies=[Depends(authorize_arxiv)])
    def arxiv_results(q: str = Query(min_length=1, max_length=200)):
        return search_arxiv(q)

    def find_arxiv(draft: ArxivDraft, _=Depends(authorize_arxiv)):
        try:
            article_id = arxiv_id_from(draft.arxiv_id)
        except ValueError:
            article_id = None
        if not article_id:
            raise HTTPException(422, "Enter an arXiv ID or link")
        result = next((item for item in search_arxiv(article_id) if item["arxiv_id"] == article_id), None)
        if not result:
            raise HTTPException(404, "Article not found on arXiv")
        return draft, result

    @router.post(base + "/arxiv", status_code=201, dependencies=[Depends(check_write_origin)])
    def import_arxiv(workspace_id: UUID, found=Depends(find_arxiv), db: Connection = Depends(team_connection)):
        draft, result = found
        return save_arxiv(db, workspace_id, draft, result)

    def save_arxiv(db, workspace_id, draft, result, **extra):
        article_id = result["arxiv_id"]
        title = result["title"].replace("\x00", "")[:300]
        fields = {
            "arxiv_id": article_id,
            "kind": "arxiv",
            "year": result["year"],
            "authors": result["authors"].replace("\x00", "")[:2000],
            "abstract": result["abstract"].replace("\x00", "")[:6000],
            "source_url": f"https://arxiv.org/abs/{article_id}",
            **extra,
        }
        return save_paper(db, workspace_id, draft.request_id, title, draft.group_id, fields)

    def fetch_link(
        request: Request,
        workspace_id: UUID,
        draft: LinkDraft,
        _=Depends(check_write_origin),
        user: Identity = Depends(identity),
    ):
        """Download the PDF before a database connection is taken. Yields the arXiv record or the staged file."""
        url = str(draft.url)
        with request.app.state.pool.connection() as db, db.transaction():
            db.execute(
                "SELECT set_config('blacklodge.user_id', %s, true), set_config('blacklodge.workspace_id', %s, true)",
                (user.id, str(workspace_id)),
            )
            require_row(db, "SELECT id FROM workspaces WHERE id = %s", (workspace_id,))
            refuse_duplicate(db, workspace_id, url=url)
        article_id = arxiv_id_from(url)
        if article_id:
            yield find_arxiv(ArxivDraft(request_id=draft.request_id, arxiv_id=article_id))[1], None, ""
            return
        storage = os.environ.get("BLACKLODGE_FILE_ROOT")
        if not storage:
            raise HTTPException(503, "File storage unavailable")
        root = Path(storage)
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        with TemporaryDirectory(prefix=".link-", dir=root) as folder:
            directory = Path(folder)
            try:
                name, size, filename = download_pdf(url, directory)
            except LibError as error:
                if not (draft.keep_without_pdf and draft.title) or error.status in (400, 507):
                    raise HTTPException(error.status, str(error)) from error
                yield None, None, ""
            else:
                title = draft.title or pdf_title(directory / name) or name_from_file(filename)
                yield None, StagedFile(root, directory, name, size), title.replace("\x00", "")

    @router.post(base + "/link", status_code=201, dependencies=[Depends(check_write_origin)])
    def add_link(
        workspace_id: UUID,
        draft: LinkDraft,
        found=Depends(fetch_link, scope="function"),
        db: Connection = Depends(team_connection),
    ):
        from nextstack.library_edits import find_section

        article, staged, title = found
        query(db, "SELECT lock_team_writer(%s)", (workspace_id,))
        if draft.section and draft.group_id is None:
            draft.group_id = (
                find_section(db, workspace_id, draft.section)
                or query(db, "SELECT create_library_section(%s, %s) AS id", (workspace_id, draft.section)).fetchone()[
                    "id"
                ]
            )
        extra = {"note": draft.note} if draft.note else {}
        if draft.notion_url:
            extra["notion_url"] = str(draft.notion_url)
        if article:
            return save_arxiv(db, workspace_id, draft, article, **extra)
        paper = save_paper(
            db,
            workspace_id,
            draft.request_id,
            clean_title(title or draft.title),
            draft.group_id,
            {
                "kind": "url",
                "source_url": str(draft.url),
                **extra,
                **({"authors": draft.authors} if draft.authors else {}),
                **({"year": draft.year} if draft.year else {}),
            },
        )
        if staged:
            refuse_duplicate(db, workspace_id, pdf=staged.name, except_id=paper["id"])
            attach_pdf(db, workspace_id, paper["id"], staged)
        return paper

    @router.post(base + "/md", status_code=201, dependencies=[Depends(check_write_origin)])
    def create_document(workspace_id: UUID, draft: DocumentDraft, db: Connection = Depends(team_connection)):
        text = checked(clean_md, draft.text)
        title = clean_title(draft.title or md_heading(text) or md_title_from_file(draft.filename), UNTITLED_MD)
        paper = query(
            db,
            "SELECT create_library_paper(%s, %s, %s, %s, %s) AS id",
            (workspace_id, draft.request_id, title, draft.group_id, Jsonb({"kind": "upload"})),
        ).fetchone()
        saved = db.execute(
            "SELECT revision FROM library_markdown WHERE workspace_id = %s AND paper_id = %s AND current",
            (workspace_id, paper["id"]),
        ).fetchone()
        if not saved:  # a repeated request finds the document it made
            saved = query(
                db,
                "SELECT revision FROM save_library_markdown(%s, %s, 0, %s, false)",
                (workspace_id, paper["id"], text),
            ).fetchone()
        return {**paper, "title": title, **saved}

    def authorize_upload(request, workspace_id, paper_id, user, viz_id=None):
        check_origin(request)
        # Release the connection before waiting for the upload body.
        with request.app.state.pool.connection() as db, db.transaction():
            db.execute(
                "SELECT set_config('blacklodge.user_id', %s, true), set_config('blacklodge.workspace_id', %s, true)",
                (user.id, str(workspace_id)),
            )
            if viz_id is None:
                require_row(
                    db, "SELECT id FROM library_papers WHERE workspace_id = %s AND id = %s", (workspace_id, paper_id)
                )
            else:
                require_row(
                    db,
                    "SELECT id FROM library_visualizations WHERE workspace_id = %s AND paper_id = %s AND id = %s",
                    (workspace_id, paper_id, viz_id),
                )

    def authorize_pdf(request: Request, workspace_id: UUID, paper_id: int, user: Identity = Depends(identity)):
        authorize_upload(request, workspace_id, paper_id, user)
        check_upload_headers(request, "application/pdf", MAX_PDF_BYTES, "A PDF")

    async def stage_pdf(request: Request, _=Depends(authorize_pdf)):
        async with stage_upload(request, "pdf", MAX_PDF_BYTES, "A PDF") as staged:
            yield staged

    def new_visualization(request: Request, workspace_id: UUID, paper_id: int, user: Identity = Depends(identity)):
        authorize_upload(request, workspace_id, paper_id, user)
        check_upload_headers(request, "text/html", MAX_HTML_BYTES, "An HTML file")
        return metadata(request, VisualizationDraft)

    def update_visualization(
        request: Request, workspace_id: UUID, paper_id: int, viz_id: int, user: Identity = Depends(identity)
    ):
        authorize_upload(request, workspace_id, paper_id, user, viz_id)
        check_upload_headers(request, "text/html", MAX_HTML_BYTES, "An HTML file")
        return metadata(request, VisualizationRevision)

    async def stage_new_visualization(request: Request, draft: VisualizationDraft = Depends(new_visualization)):
        async with stage_upload(request, "html", MAX_HTML_BYTES, "An HTML file") as staged:
            yield draft, staged

    async def stage_visualization_revision(
        request: Request, draft: VisualizationRevision = Depends(update_visualization)
    ):
        async with stage_upload(request, "html", MAX_HTML_BYTES, "An HTML file") as staged:
            yield draft, staged

    @router.put(base + "/{paper_id}/pdf")
    def upload(
        workspace_id: UUID,
        paper_id: int,
        replace: bool = False,
        staged: StagedFile = Depends(stage_pdf, scope="function"),
        db: Connection = Depends(team_connection),
    ):
        query(db, "SELECT lock_team_writer(%s)", (workspace_id,))
        present = require_row(
            db, "SELECT pdf FROM library_papers WHERE workspace_id = %s AND id = %s", (workspace_id, paper_id)
        )["pdf"]
        if present and present != staged.name and not replace:
            raise HTTPException(409, "This article already has a PDF")
        refuse_duplicate(db, workspace_id, pdf=staged.name, except_id=paper_id)
        attach_pdf(db, workspace_id, paper_id, staged)
        return {"size": staged.size}

    def authorize_new_pdf(request: Request, workspace_id: UUID, user: Identity = Depends(identity)):
        check_origin(request)
        authorize_arxiv(request, workspace_id, user)
        check_upload_headers(request, "application/pdf", MAX_PDF_BYTES, "A PDF")

    async def stage_new_pdf(request: Request, _=Depends(authorize_new_pdf)):
        async with stage_upload(request, "pdf", MAX_PDF_BYTES, "A PDF") as staged:
            yield staged

    @router.post(base + "/pdf", status_code=201)
    def create_from_pdf(
        workspace_id: UUID,
        request_id: UUID,
        filename: str = Query(default="", max_length=300),
        group_id: int | None = Query(default=None, ge=1, le=2**63 - 1),
        staged: StagedFile = Depends(stage_new_pdf, scope="function"),
        db: Connection = Depends(team_connection),
    ):
        """One transaction: a refused PDF leaves no empty article behind."""
        inner_title = pdf_title(staged.directory / staged.name).replace("\x00", "")
        title = clean_title(inner_title or name_from_file(filename.replace("\x00", "")))
        article_id = arxiv_id_from(filename.removesuffix(".pdf"))
        paper = query(
            db,
            "SELECT create_library_paper(%s, %s, %s, %s, %s) AS id",
            (workspace_id, request_id, title, group_id, Jsonb({"kind": "upload"})),
        ).fetchone()
        refuse_duplicate(
            db,
            workspace_id,
            title=inner_title,
            pdf=staged.name,
            except_id=paper["id"],
            url=f"https://arxiv.org/abs/{article_id}" if article_id else None,
        )
        attach_pdf(db, workspace_id, paper["id"], staged)
        return {**paper, "title": title}

    @router.post(base + "/{paper_id}/viz", status_code=201)
    def create_visualization(
        workspace_id: UUID,
        paper_id: int,
        upload=Depends(stage_new_visualization, scope="function"),
        db: Connection = Depends(team_connection),
    ):
        draft, staged = upload
        result = query(
            db,
            "SELECT create_library_visualization(%s, %s, %s, %s, %s, %s, %s) AS id",
            (workspace_id, paper_id, draft.request_id, draft.title, staged.name, staged.size, draft.note),
        ).fetchone()
        publish_upload(db, workspace_id, staged)
        return result

    @router.put(base + "/{paper_id}/viz/{viz_id}")
    def revise_visualization(
        workspace_id: UUID,
        paper_id: int,
        viz_id: int,
        upload=Depends(stage_visualization_revision, scope="function"),
        db: Connection = Depends(team_connection),
    ):
        draft, staged = upload
        result = query(
            db,
            "SELECT revise_library_visualization(%s, %s, %s, %s, %s, %s, %s) AS revision",
            (workspace_id, paper_id, viz_id, draft.revision, staged.name, staged.size, draft.note),
        ).fetchone()
        publish_upload(db, workspace_id, staged)
        return result
