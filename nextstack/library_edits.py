"""Change and delete library articles, sections, documents and visualizations."""

from typing import Annotated, Literal
from uuid import UUID

from fastapi import Depends, HTTPException
from psycopg import Connection
from psycopg.types.json import Jsonb
from pydantic import AfterValidator, AnyHttpUrl, BaseModel, ConfigDict, Field, StrictBool, TypeAdapter, model_validator

from nextstack.library_writes import refuse_duplicate
from nextstack.teams import query

RecordId = Annotated[int, Field(strict=True, ge=1, le=2**63 - 1)]
Revision = Annotated[int, Field(strict=True, ge=1, lt=2**63 - 1)]


def plain(value: str) -> str:
    if "\x00" in value:
        raise ValueError("Text cannot contain a NUL character")
    return value


def link(value: str) -> str:
    if value:
        TypeAdapter(AnyHttpUrl).validate_python(value)
    return value


Text = Annotated[str, AfterValidator(plain)]
Status = Literal["", "work", "dropped"]


class PaperFields(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    title: Annotated[Text, Field(min_length=1, max_length=300)] = None
    authors: Annotated[Text, Field(max_length=2000)] = None
    year: Annotated[int, Field(strict=True, ge=1900, le=2100)] | None = None
    note: Annotated[Text, Field(max_length=5000)] = None
    abstract: Annotated[Text, Field(max_length=6000)] = None
    source_url: Annotated[Text, Field(max_length=2000), AfterValidator(link)] = None
    notion_url: Annotated[Text, Field(max_length=2000), AfterValidator(link)] = None
    status: Status = None
    needs_viz: StrictBool = None


class PaperEdit(PaperFields):
    """revision: the one that was read. seen: the values before editing, so that other people's changes of other
    fields do not get in the way. Without a revision the last change wins."""

    revision: Annotated[int, Field(strict=True, ge=1, lt=2**31 - 1)] | None = None
    seen: dict[str, str | int | bool | None] | None = None


class PaperBatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ids: list[RecordId] = Field(min_length=1, max_length=500)
    action: Literal["move", "mark", "delete"]
    group_id: RecordId | None = None
    status: Status | None = None
    needs_viz: StrictBool | None = None

    @model_validator(mode="after")
    def something_to_do(self):
        if self.action == "mark" and self.status is None and self.needs_viz is None:
            raise ValueError("Give a status or needs_viz")
        return self


class SectionName(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    name: Annotated[Text, Field(min_length=1, max_length=60)]


class SectionEdit(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    name: Annotated[Text, Field(min_length=1, max_length=60)] | None = None
    position: Annotated[int, Field(strict=True, ge=0, le=1000)] | None = None


class SectionRemoval(BaseModel):
    with_papers: StrictBool = False


class DocumentRemoval(BaseModel):
    revision: Revision | None = None


class VisualizationName(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    title: Annotated[Text, Field(min_length=1, max_length=120)]


class VisualizationRestore(BaseModel):
    revision: Revision
    version: Revision


def find_section(db, workspace_id, name):
    """Names are compared without letter case. PostgreSQL cannot do this for Cyrillic in every locale."""
    wanted = name.casefold()
    return next(
        (
            row["id"]
            for row in db.execute(
                "SELECT id, name FROM library_groups WHERE workspace_id = %s ORDER BY pos, id", (workspace_id,)
            ).fetchall()
            if row["name"].casefold() == wanted
        ),
        None,
    )


def add_library_edits(router, team_connection, check_write_origin):
    base = "/workspaces/{workspace_id}/library"
    write = [Depends(check_write_origin)]

    def lock(db, workspace_id):
        query(db, "SELECT lock_team_writer(%s)", (workspace_id,))

    def free_name(db, workspace_id, name, section=None):
        lock(db, workspace_id)
        if find_section(db, workspace_id, name) not in (None, section):
            raise HTTPException(409, "There is a section with this name already")

    @router.patch(base + "/{paper_id}", dependencies=write)
    def edit(workspace_id: UUID, paper_id: int, draft: PaperEdit, db: Connection = Depends(team_connection)):
        changes = draft.model_dump(exclude_unset=True, exclude={"revision", "seen"})
        if any(value is None for key, value in changes.items() if key != "year"):
            raise HTTPException(422, "Only the year can be empty")
        if changes.get("title") or changes.get("source_url"):
            lock(db, workspace_id)
            current = db.execute(
                """SELECT title, metadata->>'source_url' AS source_url FROM library_papers
                                    WHERE workspace_id = %s AND id = %s""",
                (workspace_id, paper_id),
            ).fetchone()
            fresh = {
                key: changes[key]
                for key in ("title", "source_url")
                if current and changes.get(key) not in (None, "", current[key])
            }
            refuse_duplicate(
                db, workspace_id, title=fresh.get("title"), url=fresh.get("source_url"), except_id=paper_id
            )
        return query(
            db,
            "SELECT edit_library_paper(%s, %s, %s, %s, %s) AS metadata_revision",
            (workspace_id, paper_id, draft.revision, Jsonb(changes), None if draft.seen is None else Jsonb(draft.seen)),
        ).fetchone()

    @router.delete(base + "/{paper_id}", status_code=204, dependencies=write)
    def delete(workspace_id: UUID, paper_id: int, db: Connection = Depends(team_connection)):
        query(db, "SELECT delete_library_papers(%s, %s)", (workspace_id, [paper_id]))

    @router.post(base + "/batch", status_code=204, dependencies=write)
    def batch(workspace_id: UUID, draft: PaperBatch, db: Connection = Depends(team_connection)):
        ids = sorted(set(draft.ids))
        if draft.action == "delete":
            query(db, "SELECT delete_library_papers(%s, %s)", (workspace_id, ids))
        elif draft.action == "move":
            query(db, "SELECT place_library_papers(%s, %s, %s)", (workspace_id, ids, draft.group_id))
        else:
            changes = Jsonb(draft.model_dump(include={"status", "needs_viz"}, exclude_none=True))
            for paper in ids:
                query(db, "SELECT edit_library_paper(%s, %s, NULL, %s, NULL)", (workspace_id, paper, changes))

    @router.post(base + "/sections", status_code=201, dependencies=write)
    def add_section(workspace_id: UUID, draft: SectionName, db: Connection = Depends(team_connection)):
        free_name(db, workspace_id, draft.name)
        return query(db, "SELECT create_library_section(%s, %s) AS id", (workspace_id, draft.name)).fetchone()

    @router.patch(base + "/sections/{section}", status_code=204, dependencies=write)
    def edit_section(workspace_id: UUID, section: int, draft: SectionEdit, db: Connection = Depends(team_connection)):
        if draft.name is not None:
            free_name(db, workspace_id, draft.name, section)
        query(db, "SELECT edit_library_section(%s, %s, %s, %s)", (workspace_id, section, draft.name, draft.position))

    @router.delete(base + "/sections/{section}", status_code=204, dependencies=write)
    def delete_section(
        workspace_id: UUID, section: int, draft: SectionRemoval, db: Connection = Depends(team_connection)
    ):
        query(db, "SELECT delete_library_section(%s, %s, %s)", (workspace_id, section, draft.with_papers))

    @router.delete(base + "/{paper_id}/md", status_code=204, dependencies=write)
    def delete_document(
        workspace_id: UUID, paper_id: int, draft: DocumentRemoval, db: Connection = Depends(team_connection)
    ):
        query(db, "SELECT delete_library_markdown(%s, %s, %s)", (workspace_id, paper_id, draft.revision))

    viz = base + "/{paper_id}/viz/{viz_id}"

    @router.patch(viz, status_code=204, dependencies=write)
    def rename_visualization(
        workspace_id: UUID,
        paper_id: int,
        viz_id: int,
        draft: VisualizationName,
        db: Connection = Depends(team_connection),
    ):
        query(db, "SELECT rename_library_visualization(%s, %s, %s, %s)", (workspace_id, paper_id, viz_id, draft.title))

    @router.delete(viz, status_code=204, dependencies=write)
    def delete_visualization(workspace_id: UUID, paper_id: int, viz_id: int, db: Connection = Depends(team_connection)):
        query(db, "SELECT delete_library_visualization(%s, %s, %s)", (workspace_id, paper_id, viz_id))

    @router.post(viz + "/restore", dependencies=write)
    def restore_visualization(
        workspace_id: UUID,
        paper_id: int,
        viz_id: int,
        draft: VisualizationRestore,
        db: Connection = Depends(team_connection),
    ):
        return query(
            db,
            "SELECT restore_library_visualization(%s, %s, %s, %s, %s) AS revision",
            (workspace_id, paper_id, viz_id, draft.revision, draft.version),
        ).fetchone()
