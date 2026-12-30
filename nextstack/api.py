import json
import os
import re
import threading
from collections.abc import Callable, Iterator
from contextlib import asynccontextmanager
from html import escape
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import HTTPRedirectHandler, build_opener
from urllib.request import Request as UpstreamRequest
from uuid import UUID

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from psycopg import Connection, DataError, errors
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool
from pydantic import BaseModel, Field, StrictBool

from nextstack.mcp import CONTEXT_KEY
from nextstack.zone import site_zone


class SharedFiles(StaticFiles):
    """Visualizations run in a sandbox without an origin, so they may load the KaTeX fonts only through CORS."""

    def file_response(self, *args, **kwargs):
        response = super().file_response(*args, **kwargs)
        response.headers["Access-Control-Allow-Origin"] = "*"
        response.headers["Cache-Control"] = "no-cache"  # ask each time, the answer is usually "not changed"
        return response


class Identity(BaseModel):
    id: str
    name: str
    accounts_admin: bool = False


class Workspace(BaseModel):
    id: UUID
    name: str
    role: str
    display_name: str | None = None
    closed: bool = False


class Helper(BaseModel):
    id: str | None  # None: only a name, without an account
    name: str


class TaskPaper(BaseModel):
    id: int
    title: str
    note: bool = False  # only a document, without a PDF or a source


class TaskReport(BaseModel):
    id: UUID
    filename: str


class TaskDescription(BaseModel):
    page_id: UUID
    block_id: UUID
    title: str


class TaskLink(BaseModel):
    id: UUID
    url: str
    title: str


class TaskResult(BaseModel):
    """The first line of the result. When there is more, it is read as a document."""

    line: str
    document: bool


class Task(BaseModel):
    id: UUID
    title: str
    done: bool
    revision: int
    legacy_id: int | None = None
    meeting_id: int | None = None
    assignee_label: str | None = None
    assignee_user_id: str | None = None
    helpers: list[Helper] = []
    papers: list[TaskPaper] = []
    reports: list[TaskReport] = []
    descriptions: list[TaskDescription] = []
    links: list[TaskLink] = []
    result: TaskResult | None = None
    created_at: int | None = None
    state: str = ""  # everything that would be deleted with it, as one short text
    stays: bool = False  # it remains on Roadmap when it leaves its meeting


class Completion(BaseModel):
    done: StrictBool
    revision: int = Field(strict=True, ge=1)


# Row-level security guards these tables. The API does not start under a role that could pass by it.
CLOSED_TABLES = (
    "account_changes",
    "background_jobs",
    "blocked_accounts",
    "invitations",
    "library_files",
    "library_groups",
    "library_imports",
    "library_markdown",
    "library_paper_requests",
    "library_papers",
    "library_visualization_files",
    "library_visualization_requests",
    "library_visualizations",
    "mcp_grants",
    "meeting_reschedules",
    "meetings",
    "memberships",
    "notion_columns",
    "notion_connections",
    "notion_oauth_states",
    "notion_orders",
    "notion_pages",
    "notion_secrets",
    "paper_chunks",
    "paper_edges",
    "paper_indexes",
    "removed_teams",
    "roadmap_items",
    "roadmap_stages",
    "sqlite_imports",
    "task_descriptions",
    "task_helpers",
    "task_links",
    "task_moves",
    "task_papers",
    "task_reports",
    "task_results",
    "task_sources",
    "tasks",
    "team_audit",
    "team_creation_requests",
    "team_keys",
    "workspaces",
)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


sign_in_http = build_opener(NoRedirect())


def ask_sign_in(request: Request, path: str, body: dict | None = None):
    """Call the sign-in service with the sign-in cookies of this request."""
    cookies = {name: request.cookies.get(name, "") for name in ("rs_workspace", "rs_session")}
    cookie_header = "; ".join(
        f"{name}={token}" for name, token in cookies.items() if re.fullmatch(r"[A-Za-z0-9_-]{1,128}", token)
    )
    if not cookie_header:
        raise HTTPException(401, "Sign in to access this workspace")
    base = os.environ.get("BLACKLODGE_SIGN_IN_URL")
    if not base:
        raise HTTPException(503, "Sign-in service unavailable")
    headers = {"Cookie": cookie_header}
    if body is not None:
        headers["Content-Type"] = "application/json"
    upstream = UpstreamRequest(
        base.rstrip("/") + path, headers=headers, data=None if body is None else json.dumps(body).encode()
    )
    try:
        with sign_in_http.open(upstream, timeout=8) as response:
            return json.load(response)
    except HTTPError as error:
        if error.code == 401:
            raise HTTPException(401, "Sign in to access this workspace") from error
        if error.code == 403:
            raise HTTPException(403, "Only the site administrator can do this") from error
        raise HTTPException(503, "Sign-in service unavailable") from error
    except (URLError, TimeoutError, ValueError) as error:
        raise HTTPException(503, "Sign-in service unavailable") from error


def signed_in_identity(request: Request) -> Identity:
    try:
        user = ask_sign_in(request, "/auth/workspace/identity")["user"]
        if user is not None:
            return Identity.model_validate(user)
    except (KeyError, TypeError, ValueError) as error:
        raise HTTPException(503, "Sign-in service unavailable") from error
    raise HTTPException(401, "Sign in to access this workspace")


def site_accounts(request: Request, change: dict | None = None) -> list[dict]:
    """The accounts of the sign-in service, after the change if there is one."""
    return ask_sign_in(request, "/auth/admin/accounts", change)["accounts"]


def check_access(pool, user_id, workspace_id=None):
    """The site administrator can block an account and close a team. Every request passes here, MCP included."""
    try:
        team = UUID(str(workspace_id)) if workspace_id else None
    except ValueError:
        team = None  # the route itself refuses such an address
    with pool.connection() as connection:
        state = connection.execute("SELECT site_access(%s,%s) AS state", (user_id, team)).fetchone()["state"]
    if state == "blocked":
        raise HTTPException(403, "This account is blocked by the site administrator")
    if state == "closed":
        raise HTTPException(403, "This team is closed by the site administrator")


def create_app(
    resolve_identity: Callable = signed_in_identity,
    *,
    notion_transport: Callable | None = None,
    accounts: Callable = site_accounts,
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        stop = threading.Event()
        # The database names the stage of a meeting (migration 0056). A wrong name of a zone stops the start here.
        words = f"-c blacklodge.language={'ru' if os.environ.get('BLACKLODGE_LANGUAGE') == 'ru' else 'en'} -c blacklodge.timezone={site_zone().key}"
        pool = ConnectionPool(
            os.environ["BLACKLODGE_DATABASE_URL"],
            min_size=1,
            max_size=4,
            kwargs={"row_factory": dict_row, "options": words},
            open=False,
        )
        try:
            pool.open(wait=True, timeout=10)
            with pool.connection() as connection:
                unsafe = connection.execute(
                    """
                    SELECT rol.rolsuper OR rol.rolbypassrls OR EXISTS (
                        SELECT 1 FROM pg_class
                        WHERE oid = ANY(%s::regclass[])
                          AND (NOT relrowsecurity OR pg_has_role(relowner, 'MEMBER'))
                    ) AS unsafe
                    FROM pg_roles rol WHERE rol.rolname = current_user
                """,
                    (list(CLOSED_TABLES),),
                ).fetchone()
                if unsafe["unsafe"]:
                    raise RuntimeError("Use the restricted PostgreSQL role for the API")
            app.state.pool = app.state.notion.connections.pool = app.state.notion.setups.pool = pool
            threading.Thread(target=keep_removed, args=(app, stop), daemon=True).start()
            minutes = float(os.environ.get("BLACKLODGE_NOTION_REFRESH_MINUTES") or 0)
            if minutes > 0:
                threading.Thread(target=app.state.notion.keep_fresh, args=(stop, minutes * 60), daemon=True).start()
            yield
        finally:
            stop.set()
            app.state.search_model.stop()
            pool.close()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def prevent_private_caching(request, call_next):
        response = await call_next(request)
        if request.url.path.startswith("/api/v2/"):
            response.headers["Cache-Control"] = "private, no-store"
        return response

    @app.exception_handler(RequestValidationError)
    async def refused(request, error):
        """What is wrong and where, without the value itself: a broken character in it could not be sent back."""
        detail = [{key: item[key] for key in ("type", "loc", "msg")} for item in error.errors()]
        return Response(json.dumps({"detail": detail}), 422, media_type="application/json")

    @app.exception_handler(UnicodeEncodeError)  # a half of an emoji
    @app.exception_handler(DataError)  # a character or a number that PostgreSQL does not take
    async def not_saveable(request, error):
        return JSONResponse({"detail": "There is a character or a number here that cannot be saved"}, 422)

    @app.exception_handler(errors.UniqueViolation)
    async def taken(request, error):
        return JSONResponse({"detail": "Something else is saved under this ID already"}, 409)

    def known_numbers(request: Request):
        """A number in the address that is larger than any number of a record."""
        for value in request.path_params.values():
            if re.fullmatch(r"-?[0-9]{19,31}", value) and not -(2**63) <= int(value) < 2**63:
                raise HTTPException(404, "Not found")

    router = APIRouter(prefix="/api/v2", dependencies=[Depends(known_numbers)])

    def identity(request: Request) -> Identity:
        grant = getattr(request.state, CONTEXT_KEY, None)
        if grant:
            check_access(request.app.state.pool, grant["user_id"], request.path_params.get("workspace_id"))
            return Identity(id=grant["user_id"], name=grant["name"])
        user = resolve_identity(request)
        # An open tab remembers whose it is. When another person signs in next to it, its text must not go out in their name.
        account = request.headers.get("x-blacklodge-account")
        if account is not None and account != quote(user.id, safe=""):
            raise HTTPException(401, "Another person is signed in now")
        check_access(request.app.state.pool, user.id, request.path_params.get("workspace_id"))
        return user

    def scoped_connection(request: Request, user: Identity = Depends(identity)) -> Iterator[Connection]:
        with request.app.state.pool.connection() as connection, connection.transaction():
            connection.execute("SELECT set_config('blacklodge.user_id', %s, true)", (user.id,))
            grant = getattr(request.state, CONTEXT_KEY, None)
            if grant:
                connection.execute("SELECT set_config('blacklodge.mcp_grant_id', %s, true)", (str(grant["id"]),))
            yield connection

    def team_connection(
        workspace_id: UUID, connection: Connection = Depends(scoped_connection, scope="function")
    ) -> Connection:
        if not connection.execute("SELECT 1 FROM workspaces WHERE id = %s", (workspace_id,)).fetchone():
            raise HTTPException(404, "Workspace not found")
        connection.execute("SELECT set_config('blacklodge.workspace_id', %s, true)", (str(workspace_id),))
        return connection

    @router.get("/me", response_model=Identity)
    def me(user: Identity = Depends(identity)):
        return user

    @router.get("/workspaces", response_model=list[Workspace])
    def workspaces(connection: Connection = Depends(scoped_connection, scope="function")):
        return connection.execute("""
            SELECT w.id, w.name, m.role, m.name AS display_name, w.closed_at IS NOT NULL AS closed FROM workspaces w
            JOIN memberships m ON m.workspace_id = w.id ORDER BY w.name, w.id
        """).fetchall()

    @router.get("/workspaces/{workspace_id}/tasks", response_model=list[Task])
    def tasks(workspace_id: UUID, connection: Connection = Depends(team_connection)):
        return read_tasks(connection, workspace_id)

    @router.get("/workspaces/{workspace_id}/meetings")
    def meetings(workspace_id: UUID, connection: Connection = Depends(team_connection)):
        return connection.execute(
            """
            SELECT m.legacy_id AS id, m.scheduled_at, m.original_at, m.status, m.created_at,
                   m.closed_at, coalesce(r.history, '[]') AS reschedules
            FROM meetings m
            LEFT JOIN LATERAL (
                SELECT jsonb_agg(jsonb_build_object(
                    'id', r.legacy_id, 'from_at', r.from_at, 'to_at', r.to_at, 'created_at', r.created_at
                ) ORDER BY r.legacy_id DESC) AS history
                FROM meeting_reschedules r
                WHERE r.workspace_id = m.workspace_id AND r.meeting_id = m.legacy_id
            ) r ON true
            WHERE m.workspace_id = %s ORDER BY m.legacy_id DESC
        """,
            (workspace_id,),
        ).fetchall()

    @router.get("/workspaces/{workspace_id}/roadmap")
    def roadmap(workspace_id: UUID, connection: Connection = Depends(team_connection)):
        stages = connection.execute(
            """
            WITH roster AS MATERIALIZED (SELECT * FROM task_roster(%s))
            SELECT s.legacy_id AS id, s.pos, s.title, s.status, s.period, s.note, s.created_at,
                   s.updated_at, s.revision, s.meeting_id, s.people, s.synced AND s.meeting_id IS NOT NULL AS synced,
                   stage_state(s.workspace_id, s.legacy_id) AS state,
                   coalesce(i.items, '[]') AS items
            FROM roadmap_stages s
            LEFT JOIN LATERAL (
                SELECT jsonb_agg(jsonb_build_object(
                    'id', i.legacy_id, 'text', i.title, 'done', i.done, 'task_id', i.task_id,
                    'meeting_id', t.meeting_id, 'placed', i.placed,
                    'synced', i.synced AND s.synced AND i.task_id IS NOT NULL,
                    'created_at', i.created_at, 'assignee_user_id', t.assignee_user_id,
                    'assignee_label', coalesce(people.name, t.assignee_label)
                ) ORDER BY i.legacy_id) AS items
                FROM roadmap_items i
                LEFT JOIN tasks t ON t.workspace_id = i.workspace_id AND t.id = i.task_id
                LEFT JOIN roster people ON people.id = t.assignee_user_id
                WHERE i.workspace_id = s.workspace_id AND i.stage_id = s.legacy_id AND NOT i.hidden
            ) i ON true
            WHERE s.workspace_id = %s ORDER BY s.pos, s.legacy_id
        """,
            (workspace_id, workspace_id),
        ).fetchall()
        known = {str(task["id"]): task for task in read_tasks(connection, workspace_id)}
        for stage in stages:  # a point has everything that its task has
            for item in stage["items"]:
                task = known.get(item["task_id"]) or {}
                item.update(
                    {
                        key: task.get(key)
                        for key in ("helpers", "state", "papers", "reports", "descriptions", "links", "result")
                    }
                )
        return stages

    def check_origin(request: Request):
        origin = request.headers.get("origin")
        if origin and origin != str(request.base_url).rstrip("/"):
            raise HTTPException(403, "Request must come from this site")

    def check_write_origin(request: Request):
        check_origin(request)
        if request.headers.get("content-type", "").split(";")[0].lower() != "application/json":
            raise HTTPException(415, "Expected application/json")

    @router.patch(
        "/workspaces/{workspace_id}/tasks/{task_id}", response_model=Task, dependencies=[Depends(check_write_origin)]
    )
    def complete(
        workspace_id: UUID, task_id: UUID, change: Completion, connection: Connection = Depends(team_connection)
    ):
        lock_team(connection, workspace_id)
        task = connection.execute(
            """
            UPDATE tasks SET done = %s, revision = revision + 1
            WHERE workspace_id = %s AND id = %s AND revision = %s
            RETURNING id
        """,
            (change.done, workspace_id, task_id, change.revision),
        ).fetchone()
        if task is not None:
            return read_tasks(connection, workspace_id, task_id)[0]
        if not connection.execute(
            "SELECT 1 FROM tasks WHERE workspace_id = %s AND id = %s", (workspace_id, task_id)
        ).fetchone():
            raise HTTPException(404, "Task not found")
        raise HTTPException(409, "Task changed. Reload it before saving.")

    from nextstack.admin import add_admin_page, add_admin_routes, keep_removed
    from nextstack.library import add_library_routes
    from nextstack.library_edits import add_library_edits
    from nextstack.library_search import add_library_search
    from nextstack.library_tables import add_library_tables
    from nextstack.library_writes import add_library_writes
    from nextstack.mcp import add_mcp_routes
    from nextstack.notion import add_notion_routes, request_notion
    from nextstack.paper_graph import add_paper_graph
    from nextstack.task_descriptions import add_task_descriptions
    from nextstack.task_materials import add_task_materials
    from nextstack.task_results import add_task_results
    from nextstack.task_writes import add_task_writes, read_tasks
    from nextstack.teams import add_team_routes, lock_team

    app.state.notion = add_notion_routes(router, identity, check_write_origin, notion_transport or request_notion)
    add_task_results(router, identity, team_connection, check_write_origin)
    add_task_descriptions(router, identity, team_connection, check_write_origin, app.state.notion)
    add_mcp_routes(router, team_connection, check_origin, check_write_origin)
    add_admin_routes(router, scoped_connection, identity, check_write_origin, accounts)
    add_team_routes(router, scoped_connection, identity, check_write_origin)
    add_paper_graph(router, team_connection, check_write_origin)
    app.state.search_model = add_library_search(router, identity, team_connection)  # before /library/{paper_id}
    add_library_routes(router, identity, team_connection, check_write_origin)
    add_library_writes(router, identity, team_connection, check_write_origin, check_origin)
    add_library_edits(router, team_connection, check_write_origin)
    add_library_tables(router, team_connection, check_write_origin, lambda team: app.state.notion.setups.forget(team))
    add_task_writes(router, identity, team_connection, check_write_origin)
    add_task_materials(router, identity, team_connection, check_write_origin)
    app.include_router(router)
    # nginx serves this path on the VPS. Locally the PDF reader, editor and slide player need it too.
    shared = Path(__file__).parent.parent / "app" / "static"
    if shared.is_dir():
        app.mount("/static", SharedFiles(directory=shared))
    web = Path(__file__).parent / "web" / "dist"
    if web.is_dir():
        add_admin_page(app, web)
        contact = os.environ.get("BLACKLODGE_CONTACT")
        if contact is not None:  # a ready image is built for everybody, so the page learns here whom to write to
            head = f'<head>\n  <meta name="contact" content="{escape(contact)}">'
            page = (web / "index.html").read_text().replace("<head>", head, 1)
            app.add_api_route(
                "/workspace/",
                lambda: HTMLResponse(page, headers={"Cache-Control": "no-cache"}),
                methods=["GET", "HEAD"],
                include_in_schema=False,
            )
        app.mount("/workspace", StaticFiles(directory=web, html=True))
    return app


app = create_app()
