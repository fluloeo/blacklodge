"""Meeting and task writes for the workspace UI."""

import hashlib
from time import time_ns
from typing import Annotated, Literal
from uuid import UUID

from fastapi import Depends, HTTPException
from psycopg import Connection
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from nextstack.teams import lock_team, query

MemberId = Annotated[str, Field(min_length=1, max_length=200)]


MeetingId = Annotated[int, Field(strict=True, ge=1, le=2**63 - 1)]


class TaskTitle(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    title: str = Field(min_length=1, max_length=300)


class TaskDraft(TaskTitle):
    id: UUID
    assignee_user_id: MemberId | None = None
    assignee_ids: list[MemberId] | None = Field(default=None, max_length=100)  # several people
    meeting_id: MeetingId | None = None  # the next one, a past one, or none for a task that is only on Roadmap
    stage_id: int | None = Field(default=None, strict=True, ge=1, le=2**63 - 1)
    done: StrictBool = False
    result: str = Field(
        default="", max_length=1048576, pattern=r"^[^\x00]*$"
    )  # what came out of it, saved together with the task


class TaskMeeting(BaseModel):
    meeting_id: MeetingId | None


class TaskStage(BaseModel):
    stage_id: int = Field(strict=True, ge=1, le=2**63 - 1)


class Assignees(BaseModel):
    assignee_ids: list[MemberId] = Field(max_length=100)


class TaskPeople(Assignees):
    """base_ids are the people that the editor saw. When they are no longer the same, nobody's choice is lost silently."""

    base_ids: list[MemberId] = Field(max_length=100)


class CarryTask(BaseModel):
    meeting_id: int = Field(strict=True, ge=1, le=2**63 - 1)
    revision: int = Field(strict=True, ge=1, le=2**31 - 1)


class RenameTask(TaskTitle):
    assignee_user_id: str | None = Field(default=None, min_length=1, max_length=200)
    revision: int = Field(strict=True, ge=1, le=2**31 - 1)


class MeetingDraft(BaseModel):
    scheduled_at: int = Field(strict=True, ge=0, le=253402300799999)


class MeetingReschedule(MeetingDraft):
    expected_at: int = Field(strict=True, ge=0, le=253402300799999)


class UndoReschedule(BaseModel):
    expected_at: int = Field(strict=True, ge=0, le=253402300799999)


class Seen(BaseModel):
    """What the person saw before deleting: `state` of the task, the stage or the meeting. Without it nothing is deleted."""

    state: str = Field(default="", max_length=64)


class SeenStage(Seen):
    revision: int = Field(strict=True, ge=1, le=2**53 - 1)


class SeenJournal(BaseModel):
    meetings: dict[Annotated[str, Field(pattern=r"^[0-9]{1,19}$")], Annotated[str, Field(max_length=64)]] = Field(
        default={}, max_length=10000
    )


class PointText(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    text: str = Field(min_length=1, max_length=300, pattern=r"^[^\x00]+$")


class PointEdit(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    text: str | None = Field(default=None, min_length=1, max_length=300, pattern=r"^[^\x00]+$")
    previous: str | None = Field(default=None, max_length=1000)
    done: StrictBool | None = None


class StageFields(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    title: str = Field(min_length=1, max_length=200, pattern=r"^[^\x00]+$")
    status: Literal["done", "now", "next"]
    period: str = Field(default="", max_length=60, pattern=r"^[^\x00]*$")
    note: str = Field(default="", max_length=3000, pattern=r"^[^\x00]*$")


class StageDraft(StageFields):
    request_id: UUID


class StageRevision(BaseModel):
    revision: int = Field(strict=True, ge=1, le=2**53 - 1)


class StageEdit(StageFields, StageRevision):
    pass


class Pin(BaseModel):
    pinned: StrictBool


class StageMove(StageRevision):
    direction: Literal["earlier", "later"]


def lookup_assignee(db, workspace_id, user_id):
    if user_id is None:
        return None
    person = db.execute("SELECT name FROM task_roster(%s) WHERE id = %s", (workspace_id, user_id)).fetchone()
    if not person:
        raise HTTPException(409, "Choose an active team member")
    return person["name"]


def read_tasks(db, workspace_id, task_id=None):
    """Tasks with their people, the first one and the others, and with the names of their materials."""
    return db.execute(
        """
        WITH roster AS MATERIALIZED (SELECT * FROM task_roster(%(team)s))
        SELECT t.id, t.title, t.done, t.revision, t.legacy_id, t.meeting_id, t.assignee_label, t.assignee_user_id, t.created_at,
            v.state, v.stays,
            coalesce((SELECT jsonb_agg(jsonb_build_object('id', h.user_id, 'name', coalesce(r.name, h.label)) ORDER BY h.label)
                      FROM task_helpers h LEFT JOIN roster r ON r.id = h.user_id
                      WHERE h.workspace_id = t.workspace_id AND h.task_id = t.id), '[]')
                || coalesce((SELECT jsonb_agg(jsonb_build_object('id', NULL, 'name', name)) FROM unnest(t.former_people) name), '[]') AS helpers,
            coalesce((SELECT jsonb_agg(jsonb_build_object('id', p.id, 'title', p.title, 'note', p.pdf IS NULL
                          AND coalesce(p.metadata->>'kind', 'upload') = 'upload' AND coalesce(p.metadata->>'source_url', '') = ''
                          AND EXISTS (SELECT 1 FROM library_markdown d WHERE d.workspace_id = p.workspace_id AND d.paper_id = p.id AND d.current))
                          ORDER BY p.title, p.id)
                      FROM task_papers l JOIN library_papers p ON p.workspace_id = l.workspace_id AND p.id = l.paper_id
                      WHERE l.workspace_id = t.workspace_id AND l.task_id = t.id), '[]') AS papers,
            coalesce((SELECT jsonb_agg(jsonb_build_object('id', r.id, 'filename', r.filename) ORDER BY r.filename, r.id)
                      FROM task_reports r WHERE r.workspace_id = t.workspace_id AND r.task_id = t.id), '[]') AS reports,
            coalesce((SELECT jsonb_agg(jsonb_build_object('page_id', d.page_id, 'block_id', d.block_id, 'title', d.title) ORDER BY d.title, d.block_id)
                      FROM task_descriptions d WHERE d.workspace_id = t.workspace_id AND d.task_id = t.id), '[]') AS descriptions,
            coalesce((SELECT jsonb_agg(jsonb_build_object('id', l.id, 'url', l.url, 'title', l.title) ORDER BY l.title, l.id)
                      FROM task_links l WHERE l.workspace_id = t.workspace_id AND l.task_id = t.id), '[]') AS links,
            (SELECT CASE WHEN text <> '' THEN jsonb_build_object('line', left(btrim(split_part(text, E'\\n', 1), E'# \\t\\r'), 300),
                          'document', position(E'\\n' IN text) > 0 OR length(text) > 300) END
             FROM (SELECT btrim(body, E' \\n\\r\\t') AS text FROM task_results r WHERE r.workspace_id = t.workspace_id AND r.task_id = t.id
                   ORDER BY revision DESC LIMIT 1) present) AS result
        FROM tasks t JOIN task_states v ON v.workspace_id = t.workspace_id AND v.task_id = t.id
        WHERE t.workspace_id = %(team)s AND (%(task)s::uuid IS NULL OR t.id = %(task)s) ORDER BY t.title, t.id
    """,
        {"team": workspace_id, "task": task_id},
    ).fetchall()


def set_helpers(db, workspace_id, task_id, people):
    """People besides the first one. Rows that stay are not touched: every change goes to the journal."""
    db.execute(
        "DELETE FROM task_helpers WHERE workspace_id = %s AND task_id = %s AND user_id <> ALL(%s)",
        (workspace_id, task_id, [person["id"] for person in people]),
    )
    for person in people:
        db.execute(
            "INSERT INTO task_helpers (workspace_id, task_id, user_id, label) VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING",
            (workspace_id, task_id, person["id"], person["name"]),
        )


def choose_people(db, workspace_id, ids):
    return [{"id": person, "name": lookup_assignee(db, workspace_id, person)} for person in dict.fromkeys(ids)]


def set_people(db, workspace_id, task_id, people):
    first = people[0] if people else {"id": None, "name": None}
    db.execute(
        """
        UPDATE tasks SET assignee_user_id = %s, assignee_label = %s, revision = revision + 1,
            former_people = CASE WHEN %s THEN former_people ELSE '{}' END      -- names without an account go when nobody is chosen
        WHERE workspace_id = %s AND id = %s
    """,
        (first["id"], first["name"], bool(people), workspace_id, task_id),
    )
    set_helpers(db, workspace_id, task_id, people[1:])


def add_task(db, workspace_id, task_id, title, meeting_id, people, done=False, request=None):
    first = people[0] if people else {"id": None, "name": None}
    db.execute(
        """
        INSERT INTO tasks (workspace_id, id, title, meeting_id, assignee_user_id, assignee_label, created_at, done, request_hash)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
    """,
        (workspace_id, task_id, title, meeting_id, first["id"], first["name"], time_ns() // 1_000_000, done, request),
    )
    set_helpers(db, workspace_id, task_id, people[1:])


def join_task(db, workspace_id, task, person):
    """One more person, everybody else stays. A task of nobody becomes theirs."""
    alone = task["assignee_user_id"] is None
    db.execute(
        """
        UPDATE tasks SET revision = revision + 1, former_people = former_people || CASE WHEN %s THEN array_remove(ARRAY[assignee_label], NULL) ELSE '{}' END,
            assignee_user_id = CASE WHEN %s THEN %s ELSE assignee_user_id END,
            assignee_label = CASE WHEN %s THEN %s ELSE assignee_label END
        WHERE workspace_id = %s AND id = %s
    """,
        (alone, alone, person["id"], alone, person["name"], workspace_id, task["id"]),
    )
    if not alone:
        db.execute(
            "INSERT INTO task_helpers (workspace_id, task_id, user_id, label) VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING",
            (workspace_id, task["id"], person["id"], person["name"]),
        )


def add_task_writes(router, identity, team_connection, check_write_origin):
    from nextstack.api import Task

    prefix = "/workspaces/{workspace_id}"
    write = [Depends(check_write_origin)]

    @router.post(prefix + "/meetings", status_code=201, dependencies=write)
    def schedule(workspace_id: UUID, data: MeetingDraft, db: Connection = Depends(team_connection)):
        return query(db, "SELECT schedule_meeting(%s, %s) AS id", (workspace_id, data.scheduled_at)).fetchone()

    @router.patch(prefix + "/meetings/{meeting_id}", status_code=204, dependencies=write)
    def reschedule(
        workspace_id: UUID, meeting_id: int, data: MeetingReschedule, db: Connection = Depends(team_connection)
    ):
        query(
            db,
            "SELECT reschedule_meeting(%s, %s, %s, %s)",
            (workspace_id, meeting_id, data.expected_at, data.scheduled_at),
        )

    @router.post(prefix + "/meetings/{meeting_id}/finish", status_code=204, dependencies=write)
    def finish(workspace_id: UUID, meeting_id: int, db: Connection = Depends(team_connection)):
        query(db, "SELECT finish_meeting(%s, %s)", (workspace_id, meeting_id))

    @router.post(prefix + "/meetings/{meeting_id}/reopen", status_code=204, dependencies=write)
    def reopen(workspace_id: UUID, meeting_id: int, db: Connection = Depends(team_connection)):
        query(db, "SELECT reopen_meeting(%s, %s)", (workspace_id, meeting_id))

    @router.post(prefix + "/meetings/{meeting_id}/undo", status_code=204, dependencies=write)
    def undo(workspace_id: UUID, meeting_id: int, data: UndoReschedule, db: Connection = Depends(team_connection)):
        query(db, "SELECT undo_reschedule(%s, %s, %s)", (workspace_id, meeting_id, data.expected_at))

    @router.post(prefix + "/meetings/{meeting_id}/replace", status_code=201, dependencies=write)
    def replace(workspace_id: UUID, meeting_id: int, data: MeetingDraft, db: Connection = Depends(team_connection)):
        return query(
            db, "SELECT replace_meeting(%s, %s, %s) AS id", (workspace_id, meeting_id, data.scheduled_at)
        ).fetchone()

    @router.delete(prefix + "/meetings/{meeting_id}", status_code=204, dependencies=write)
    def delete_meeting(workspace_id: UUID, meeting_id: int, data: Seen, db: Connection = Depends(team_connection)):
        query(db, "SELECT delete_seen_meetings(%s, %s, false)", (workspace_id, Jsonb({str(meeting_id): data.state})))

    @router.delete(prefix + "/tasks/{task_id}", status_code=204, dependencies=write)
    def delete_task(workspace_id: UUID, task_id: UUID, data: Seen, db: Connection = Depends(team_connection)):
        """A task that also stands on Roadmap by itself is not deleted here: it is taken off the meeting."""
        query(db, "SELECT delete_seen_task(%s, %s, %s)", (workspace_id, task_id, data.state))

    @router.post(prefix + "/roadmap/stages/{stage}/items", status_code=201, dependencies=write)
    def add_point(workspace_id: UUID, stage: int, data: PointText, db: Connection = Depends(team_connection)):
        return query(db, "SELECT add_roadmap_item(%s, %s, %s) AS id", (workspace_id, stage, data.text)).fetchone()

    @router.patch(prefix + "/roadmap/items/{item}", status_code=204, dependencies=write)
    def edit_point(workspace_id: UUID, item: int, data: PointEdit, db: Connection = Depends(team_connection)):
        query(
            db,
            "SELECT edit_roadmap_item(%s, %s, %s, %s, %s)",
            (workspace_id, item, data.text, data.previous, data.done),
        )

    @router.delete(prefix + "/roadmap/items/{item}", status_code=204, dependencies=write)
    def delete_point(workspace_id: UUID, item: int, data: Seen, db: Connection = Depends(team_connection)):
        query(db, "SELECT delete_seen_point(%s, %s, %s)", (workspace_id, item, data.state))

    @router.post(prefix + "/roadmap/items/{item}/pin", status_code=204, dependencies=write)
    def pin_point(workspace_id: UUID, item: int, data: Pin, db: Connection = Depends(team_connection)):
        query(db, "SELECT pin_roadmap_item(%s, %s, %s)", (workspace_id, item, data.pinned))

    @router.post(prefix + "/roadmap/stages/{stage}/pin", status_code=204, dependencies=write)
    def pin_stage(workspace_id: UUID, stage: int, data: Pin, db: Connection = Depends(team_connection)):
        query(db, "SELECT pin_roadmap_stage(%s, %s, %s)", (workspace_id, stage, data.pinned))

    @router.put(prefix + "/roadmap/items/{item}/people", status_code=204, dependencies=write)
    def point_people(workspace_id: UUID, item: int, data: Assignees, db: Connection = Depends(team_connection)):
        lock_team(db, workspace_id)
        point = db.execute(
            "SELECT task_id FROM roadmap_items WHERE workspace_id = %s AND legacy_id = %s AND NOT hidden",
            (workspace_id, item),
        ).fetchone()
        if not point:
            raise HTTPException(404, "Roadmap point not found")
        set_people(db, workspace_id, point["task_id"], choose_people(db, workspace_id, data.assignee_ids))

    @router.put(prefix + "/roadmap/stages/{stage}/people", status_code=204, dependencies=write)
    def stage_people(workspace_id: UUID, stage: int, data: Assignees, db: Connection = Depends(team_connection)):
        query(db, "SELECT set_roadmap_people(%s, %s, NULL, %s::text[])", (workspace_id, stage, data.assignee_ids))

    @router.get(prefix + "/task-assignees")
    def assignees(workspace_id: UUID, db: Connection = Depends(team_connection)):
        return query(db, "SELECT * FROM task_roster(%s)", (workspace_id,)).fetchall()

    @router.post(prefix + "/tasks", status_code=201, response_model=Task, dependencies=write)
    def create_task(
        workspace_id: UUID, data: TaskDraft, db: Connection = Depends(team_connection), user=Depends(identity)
    ):
        # Take the same lock as finishing a meeting, so task creation cannot race its closure.
        lock_team(db, workspace_id)
        wanted = (
            data.assignee_ids
            if data.assignee_ids is not None
            else [data.assignee_user_id]
            if data.assignee_user_id
            else []
        )
        wanted = list(dict.fromkeys(wanted))
        if len(data.result.encode()) > 1048576:
            raise HTTPException(413, "A result can be up to 1 MiB")
        # Who is first matters, the order of the others does not.
        request = hashlib.sha256(
            repr(
                (data.title, data.meeting_id, data.stage_id, data.done, wanted[:1], sorted(wanted), data.result)
            ).encode()
        ).hexdigest()
        for previous in db.execute(
            "SELECT request_hash FROM tasks WHERE workspace_id = %s AND id = %s", (workspace_id, data.id)
        ).fetchall():
            if previous["request_hash"] == request:  # sent again: the first answer may have been lost
                return read_tasks(db, workspace_id, data.id)[0]
            raise HTTPException(409, "A task with this ID already exists, made from another request")
        if data.meeting_id is None and data.stage_id is None:
            raise HTTPException(400, "Choose a meeting or a stage of Roadmap, otherwise the task would be nowhere")
        if (
            data.meeting_id is not None
            and not db.execute(
                "SELECT 1 FROM meetings WHERE workspace_id = %s AND legacy_id = %s", (workspace_id, data.meeting_id)
            ).fetchone()
        ):
            raise HTTPException(409, "There is no such meeting")
        add_task(
            db,
            workspace_id,
            data.id,
            data.title,
            data.meeting_id,
            choose_people(db, workspace_id, wanted),
            data.done,
            request,
        )
        if data.result:
            db.execute(
                "INSERT INTO task_results (workspace_id, task_id, revision, body, edited_by) VALUES (%s, %s, 1, %s, %s)",
                (workspace_id, data.id, data.result, user.id),
            )
        if data.stage_id is not None:
            query(db, "SELECT place_task(%s, %s, %s)", (workspace_id, data.id, data.stage_id))
        return read_tasks(db, workspace_id, data.id)[0]

    @router.put(prefix + "/tasks/{task_id}/meeting", status_code=204, dependencies=write)
    def put_on_meeting(workspace_id: UUID, task_id: UUID, data: TaskMeeting, db: Connection = Depends(team_connection)):
        query(db, "SELECT set_task_meeting(%s, %s, %s)", (workspace_id, task_id, data.meeting_id))

    @router.put(prefix + "/tasks/{task_id}/stage", dependencies=write)
    def put_into_stage(workspace_id: UUID, task_id: UUID, data: TaskStage, db: Connection = Depends(team_connection)):
        return query(db, "SELECT place_task(%s, %s, %s) AS id", (workspace_id, task_id, data.stage_id)).fetchone()

    @router.post(prefix + "/journal/clear", dependencies=write)
    def clear_journal(workspace_id: UUID, data: SeenJournal, db: Connection = Depends(team_connection)):
        """All past meetings, when they are exactly the ones that the owner has seen, with the same tasks."""
        return query(
            db, "SELECT delete_seen_meetings(%s, %s, true) AS deleted", (workspace_id, Jsonb(data.meetings))
        ).fetchone()

    @router.get(prefix + "/journal")
    def journal(workspace_id: UUID, db: Connection = Depends(team_connection)):
        """Past meetings with what is lost when one of them is deleted."""
        return db.execute(
            """
            SELECT m.legacy_id AS id, m.scheduled_at, m.status, meeting_state(m.workspace_id, m.legacy_id) AS state,
                count(t.id) FILTER (WHERE t.stays)::integer AS stay, count(t.id) FILTER (WHERE NOT t.stays)::integer AS go,
                coalesce(sum(t.things) FILTER (WHERE NOT t.stays), 0)::integer AS things
            FROM meetings m LEFT JOIN LATERAL (
                SELECT t.id, v.stays,
                    (SELECT count(*) FROM task_reports r WHERE r.workspace_id = t.workspace_id AND r.task_id = t.id)
                    + (SELECT count(*) FROM task_links l WHERE l.workspace_id = t.workspace_id AND l.task_id = t.id)
                    + (SELECT count(DISTINCT r.task_id) FROM task_results r WHERE r.workspace_id = t.workspace_id AND r.task_id = t.id) AS things
                FROM tasks t JOIN task_states v ON v.workspace_id = t.workspace_id AND v.task_id = t.id
                WHERE t.workspace_id = m.workspace_id AND t.meeting_id = m.legacy_id
            ) t ON true
            WHERE m.workspace_id = %s AND m.status <> 'active' GROUP BY m.workspace_id, m.legacy_id ORDER BY m.legacy_id DESC
        """,
            (workspace_id,),
        ).fetchall()

    @router.put(prefix + "/tasks/{task_id}/assignees", response_model=Task, dependencies=write)
    def assign(workspace_id: UUID, task_id: UUID, data: TaskPeople, db: Connection = Depends(team_connection)):
        lock_team(db, workspace_id)
        people = choose_people(db, workspace_id, data.assignee_ids)
        now = next(iter(read_tasks(db, workspace_id, task_id)), None)
        if now is None:
            raise HTTPException(404, "Task not found")
        roster = {
            row["id"]: row["name"]
            for row in db.execute("SELECT id, name FROM task_roster(%s)", (workspace_id,)).fetchall()
        }
        # A name without a person cannot be chosen in the list, so it is not compared.
        given = [
            person
            for person in (now["assignee_user_id"], *(helper["id"] for helper in now["helpers"]))
            if person in roster
        ]
        wanted = [person["id"] for person in people]
        if (
            set(given) == set(wanted)
            and given[:1] == wanted[:1]
            and (given or not now["assignee_label"] and not now["helpers"])
        ):
            return now  # done already: the first answer may have been lost
        if set(given) != set(data.base_ids) & set(roster):
            raise HTTPException(
                409,
                {
                    "message": "Someone changed the people of this task meanwhile",
                    "current": ", ".join(roster[person] for person in given),
                },
            )
        set_people(db, workspace_id, task_id, people)
        return read_tasks(db, workspace_id, task_id)[0]

    @router.patch(prefix + "/tasks/{task_id}/title", response_model=Task, dependencies=write)
    def rename(workspace_id: UUID, task_id: UUID, data: RenameTask, db: Connection = Depends(team_connection)):
        changes_assignment = "assignee_user_id" in data.model_fields_set
        lock_team(db, workspace_id)
        assignee_name = lookup_assignee(db, workspace_id, data.assignee_user_id) if changes_assignment else None
        changed = db.execute(
            """
            UPDATE tasks SET title = %s, revision = revision + 1,
                assignee_user_id = CASE WHEN %s THEN %s ELSE assignee_user_id END,
                assignee_label = CASE WHEN %s THEN %s ELSE assignee_label END
            WHERE workspace_id = %s AND id = %s AND revision = %s RETURNING id
        """,
            (
                data.title,
                changes_assignment,
                data.assignee_user_id,
                changes_assignment,
                assignee_name,
                workspace_id,
                task_id,
                data.revision,
            ),
        ).fetchone()
        if changed:
            if changes_assignment:  # one person given in the old way replaces everybody
                set_helpers(db, workspace_id, task_id, [])
            return read_tasks(db, workspace_id, task_id)[0]
        if not db.execute(
            "SELECT 1 FROM tasks WHERE workspace_id = %s AND id = %s", (workspace_id, task_id)
        ).fetchone():
            raise HTTPException(404, "Task not found")
        raise HTTPException(409, "Task changed. Reload it before saving.")

    @router.post(prefix + "/roadmap/stages", status_code=201, dependencies=write)
    def create_stage(workspace_id: UUID, data: StageDraft, db: Connection = Depends(team_connection)):
        return query(
            db,
            "SELECT create_roadmap_stage(%s, %s, %s, %s, %s, %s) AS id",
            (workspace_id, data.request_id, data.title, data.status, data.period, data.note),
        ).fetchone()

    @router.patch(prefix + "/roadmap/stages/{stage}", dependencies=write)
    def edit_stage(workspace_id: UUID, stage: int, data: StageEdit, db: Connection = Depends(team_connection)):
        query(
            db,
            "SELECT change_roadmap_stage(%s, %s, %s, 'edit', %s, %s, %s, %s)",
            (workspace_id, stage, data.revision, data.title, data.status, data.period, data.note),
        )
        return db.execute(
            "SELECT revision FROM roadmap_stages WHERE workspace_id = %s AND legacy_id = %s", (workspace_id, stage)
        ).fetchone()

    @router.post(prefix + "/roadmap/stages/{stage}/move", status_code=204, dependencies=write)
    def move_stage(workspace_id: UUID, stage: int, data: StageMove, db: Connection = Depends(team_connection)):
        query(
            db,
            "SELECT change_roadmap_stage(%s, %s, %s, %s, NULL, NULL, NULL, NULL)",
            (workspace_id, stage, data.revision, data.direction),
        )

    @router.delete(prefix + "/roadmap/stages/{stage}", status_code=204, dependencies=write)
    def delete_stage(workspace_id: UUID, stage: int, data: SeenStage, db: Connection = Depends(team_connection)):
        query(db, "SELECT delete_seen_stage(%s, %s, %s, %s)", (workspace_id, stage, data.revision, data.state))

    @router.post(prefix + "/tasks/{task_id}/roadmap", dependencies=write)
    def add_to_roadmap(workspace_id: UUID, task_id: UUID, db: Connection = Depends(team_connection)):
        return query(db, "SELECT add_task_to_roadmap(%s, %s) AS id", (workspace_id, task_id)).fetchone()

    @router.post(prefix + "/tasks/{task_id}/carry", response_model=Task, dependencies=write)
    def carry(workspace_id: UUID, task_id: UUID, data: CarryTask, db: Connection = Depends(team_connection)):
        query(db, "SELECT carry_task(%s, %s, %s, %s)", (workspace_id, task_id, data.meeting_id, data.revision))
        return read_tasks(db, workspace_id, task_id)[0]
