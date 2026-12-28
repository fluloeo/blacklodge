"""Database operations shared by queue producers and workers."""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID, uuid4

from psycopg import Connection
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb


@dataclass(frozen=True)
class Job:
    id: int
    workspace_id: UUID
    kind: str
    object_key: str
    payload: dict
    requested_by: str
    attempts: int
    lease_token: UUID
    lease_expires_at: datetime


def enqueue(
    db: Connection,
    workspace_id: UUID,
    queue: str,
    kind: str,
    object_key: str,
    dedup_key: str,
    payload: dict,
    *,
    priority: int = 0,
    max_attempts: int = 5,
    delay_seconds: int = 0,
) -> int:
    """Use the caller's scoped transaction so enqueue commits with its source write."""
    with db.cursor() as cursor:
        cursor.row_factory = dict_row
        cursor.execute(
            "SELECT enqueue_background_job(%s,%s,%s,%s,%s,%s,%s::smallint,%s,%s) AS id",
            (workspace_id, queue, kind, object_key, dedup_key, Jsonb(payload), priority, max_attempts, delay_seconds),
        )
        return cursor.fetchone()["id"]


def claim(db: Connection, queue: str, operations: list[str], lease_seconds: int) -> Job | None:
    with db.cursor() as cursor:
        cursor.row_factory = dict_row
        cursor.execute("SELECT * FROM claim_background_job(%s,%s,%s,%s)", (queue, operations, uuid4(), lease_seconds))
        result = cursor.fetchone()
    return Job(**result) if result is not None else None


def extend(db: Connection, job: Job, lease_seconds: int) -> bool:
    with db.cursor() as cursor:
        cursor.row_factory = dict_row
        cursor.execute("SELECT extend_background_lease(%s,%s,%s) AS changed", (job.id, job.lease_token, lease_seconds))
        return cursor.fetchone()["changed"]


def settle(db: Connection, job: Job, outcome: str, reason: str | None = None) -> bool:
    with db.cursor() as cursor:
        cursor.row_factory = dict_row
        cursor.execute(
            "SELECT settle_background_job(%s,%s,%s,%s) AS changed", (job.id, job.lease_token, outcome, reason)
        )
        return cursor.fetchone()["changed"]
