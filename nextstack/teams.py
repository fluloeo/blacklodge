"""Team operations. PostgreSQL functions enforce role checks inside each write."""

import hashlib
import secrets
from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import Depends, Header, HTTPException, Query
from psycopg import Connection, errors
from pydantic import BaseModel, ConfigDict, Field

TimeZone = Annotated[str, Query(pattern=r"^[A-Za-z0-9_+/-]{1,60}$")]
Actor = Annotated[str | None, Query(max_length=200)]


class Name(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=80)


class NewTeam(Name):
    key: str = Field(min_length=1, max_length=100)


class InviteCode(BaseModel):
    token: str = Field(pattern=r"^[A-Za-z0-9_-]{43}$")


class NewPerson(Name):
    id: UUID


class PersonLink(BaseModel):
    member: str = Field(min_length=1, max_length=200)


class InviteFor(BaseModel):
    person: str | None = Field(default=None, min_length=1, max_length=200)


class Invite(BaseModel):
    id: UUID
    expires_at: datetime
    person: str | None = None


class NewInvite(Invite):
    token: str


class InvitePreview(BaseModel):
    name: str
    expires_at: datetime


class MemberUpdate(BaseModel):
    action: Literal["rename", "restore", "remove", "promote", "demote", "transfer", "curator", "member"]
    name: Name | None = None


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def query(connection, statement, params):
    try:
        return connection.execute(statement, params)
    except errors.InsufficientPrivilege as error:
        raise HTTPException(403, error.diag.message_primary) from error
    except errors.NoDataFound as error:
        raise HTTPException(404, error.diag.message_primary) from error
    except errors.InvalidParameterValue as error:
        raise HTTPException(422, error.diag.message_primary) from error
    except errors.DatabaseError as error:
        if error.sqlstate in ("RS400", "RS409", "RS413"):
            raise HTTPException(int(error.sqlstate[2:]), error.diag.message_primary) from error
        raise


def lock_team(connection, workspace_id):
    """Take this lock before any row of the team: a changed task also changes Roadmap."""
    query(connection, "SELECT lock_team_writer(%s)", (workspace_id,))


def add_team_routes(router, scoped_connection, identity, check_write_origin):
    from nextstack.admin import key_digest
    from nextstack.api import Identity, Workspace

    write = [Depends(check_write_origin)]
    prefix = "/workspaces/{workspace_id}"

    @router.post("/workspaces", response_model=Workspace, status_code=201, dependencies=write)
    def create(
        data: NewTeam,
        user: Identity = Depends(identity),
        db: Connection = Depends(scoped_connection, scope="function"),
        request_key: UUID | None = Header(default=None, alias="Idempotency-Key"),
    ):
        return query(
            db,
            "SELECT * FROM create_team(%s,%s,%s,%s,%s)",
            (uuid4(), data.name, user.name, request_key, key_digest(data.key)),
        ).fetchone()

    @router.patch(prefix, status_code=204, dependencies=write)
    def rename_team(workspace_id: UUID, data: Name, db: Connection = Depends(scoped_connection, scope="function")):
        query(db, "SELECT rename_team(%s,%s)", (workspace_id, data.name))

    @router.get(prefix + "/limits")
    def limits(workspace_id: UUID, db: Connection = Depends(scoped_connection, scope="function")):
        row = query(db, "SELECT * FROM team_limits(%s)", (workspace_id,)).fetchone()
        return {**row, "bytes": int(row["bytes"])}

    @router.get(prefix + "/invites", response_model=list[Invite])
    def invites(workspace_id: UUID, db: Connection = Depends(scoped_connection, scope="function")):
        return query(db, "SELECT * FROM team_invites(%s)", (workspace_id,)).fetchall()

    @router.post(prefix + "/invites", response_model=NewInvite, status_code=201, dependencies=write)
    def create_invite(
        workspace_id: UUID, data: InviteFor, db: Connection = Depends(scoped_connection, scope="function")
    ):
        invitation, token = uuid4(), secrets.token_urlsafe(32)
        row = query(
            db, "SELECT issue_invite(%s,%s,%s,%s) AS expires_at", (workspace_id, invitation, digest(token), data.person)
        ).fetchone()
        return NewInvite(id=invitation, token=token, expires_at=row["expires_at"])

    @router.post(prefix + "/invites/{invite_id}/revoke", status_code=204, dependencies=write)
    def revoke(workspace_id: UUID, invite_id: UUID, db: Connection = Depends(scoped_connection, scope="function")):
        query(db, "SELECT revoke_invite(%s,%s)", (workspace_id, invite_id))

    @router.post("/invitations/preview", response_model=InvitePreview, dependencies=write)
    def preview(data: InviteCode, db: Connection = Depends(scoped_connection, scope="function")):
        row = query(db, "SELECT * FROM inspect_invite(%s)", (digest(data.token),)).fetchone()
        if row is None:
            raise HTTPException(404, "Invitation is unavailable")
        return row

    @router.post("/invitations/accept", dependencies=write)
    def accept(
        data: InviteCode,
        user: Identity = Depends(identity),
        db: Connection = Depends(scoped_connection, scope="function"),
    ):
        row = query(db, "SELECT accept_invite(%s,%s) AS workspace_id", (digest(data.token), user.name)).fetchone()
        if query(db, "SELECT closed_at FROM workspaces WHERE id = %s", (row["workspace_id"],)).fetchone()["closed_at"]:
            raise HTTPException(403, "This team is closed by the site administrator")  # the link is not spent
        return row

    @router.get(prefix + "/members")
    def members(workspace_id: UUID, db: Connection = Depends(scoped_connection, scope="function")):
        return query(db, "SELECT * FROM team_members(%s)", (workspace_id,)).fetchall()

    @router.patch(prefix + "/members/{user_id}", status_code=204, dependencies=write)
    def update_member(
        workspace_id: UUID,
        user_id: str,
        data: MemberUpdate,
        db: Connection = Depends(scoped_connection, scope="function"),
    ):
        if data.action == "rename" and data.name is None:
            raise HTTPException(422, "Name is required")
        query(
            db,
            "SELECT manage_member(%s,%s,%s,%s)",
            (workspace_id, user_id, data.action, data.name.name if data.name else None),
        )

    # People who have tasks and no account yet. Any member can add them, as with the tasks themselves.
    @router.post(prefix + "/people", status_code=201, dependencies=write)
    def add_person(workspace_id: UUID, data: NewPerson, db: Connection = Depends(scoped_connection, scope="function")):
        person = f"person:{data.id}"
        query(db, "SELECT add_person(%s,%s,%s)", (workspace_id, person, data.name))
        return {"id": person, "name": data.name, "invited": False}

    @router.patch(prefix + "/people/{person}", status_code=204, dependencies=write)
    def rename_person(
        workspace_id: UUID, person: str, data: Name, db: Connection = Depends(scoped_connection, scope="function")
    ):
        query(db, "SELECT change_person(%s,%s,'rename',%s)", (workspace_id, person, data.name))

    @router.post(prefix + "/people/{person}/link", status_code=204, dependencies=write)
    def link_person(
        workspace_id: UUID, person: str, data: PersonLink, db: Connection = Depends(scoped_connection, scope="function")
    ):
        query(db, "SELECT change_person(%s,%s,'link',%s)", (workspace_id, person, data.member))

    @router.delete(prefix + "/people/{person}", status_code=204, dependencies=write)
    def remove_person(workspace_id: UUID, person: str, db: Connection = Depends(scoped_connection, scope="function")):
        query(db, "SELECT change_person(%s,%s,'remove',NULL)", (workspace_id, person))

    @router.get(prefix + "/events")
    def events(
        workspace_id: UUID,
        day: date | None = None,
        zone: TimeZone = "UTC",
        person: Actor = None,
        before: int | None = Query(default=None, ge=1, le=2**63 - 1),
        db: Connection = Depends(scoped_connection, scope="function"),
    ):
        """The latest records, or those of one day: 300 at a time, the next part is before the last ID."""
        return query(
            db, "SELECT * FROM team_events(%s,%s,%s,%s,%s)", (workspace_id, day, zone, person, before)
        ).fetchall()

    @router.get(prefix + "/events/days")
    def event_days(
        workspace_id: UUID,
        zone: TimeZone = "UTC",
        person: Actor = None,
        before: date | None = None,
        db: Connection = Depends(scoped_connection, scope="function"),
    ):
        """The days with records, the latest first, 30 at a time."""
        return query(db, "SELECT * FROM team_event_days(%s,%s,%s,%s)", (workspace_id, zone, person, before)).fetchall()

    @router.post(prefix + "/enter", status_code=204, dependencies=write)
    def enter(
        workspace_id: UUID,
        user: Identity = Depends(identity),
        db: Connection = Depends(scoped_connection, scope="function"),
    ):
        query(db, "SELECT enter_team(%s,%s)", (workspace_id, user.name))
