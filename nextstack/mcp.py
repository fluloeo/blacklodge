"""Stateless team MCP transport over an explicit allowlist of v2 API operations."""

import json
import logging
import os
import re
import secrets
from dataclasses import dataclass
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import httpx
from fastapi import Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, Response
from psycopg import Connection
from pydantic import BaseModel, ConfigDict, Field, StrictBool, ValidationError

from nextstack.mcp_tools import INSTRUCTIONS, Site, SiteTool, ToolError, arguments
from nextstack.mcp_tools import TOOLS as SITE_TOOLS
from nextstack.teams import digest, query

log = logging.getLogger("blacklodge.mcp")

PROTOCOL = "2025-06-18"
MAX_BODY = 32 * 1024
PROTOCOLS = {PROTOCOL, "2025-11-25"}  # these open with a handshake (initialize)
MODERN = "2026-07-28"  # no handshake: every request names its version in _meta
META = "io.modelcontextprotocol/"
SERVER = {"name": "blacklodge", "version": "2.0"}
# The list of tools depends on the token and grows with the site: agents should ask for it again, not keep it.
FRESH = {"ttlMs": 0, "cacheScope": "private"}
CONTEXT_KEY = "blacklodge_internal_mcp_grant"


def public_origin(request):
    """The address of the site for links in the answers of the tools."""
    configured = os.environ.get("BLACKLODGE_MCP_PUBLIC_ORIGIN")
    value = configured.rstrip("/") if configured else str(request.base_url).rstrip("/")
    parsed = urlsplit(value)
    loopback = parsed.hostname in ("localhost", "127.0.0.1", "::1")
    if (
        parsed.username
        or parsed.password
        or parsed.path
        or parsed.query
        or parsed.fragment
        or not (parsed.scheme == "https" and configured and parsed.hostname or parsed.scheme == "http" and loopback)
    ):
        raise HTTPException(503, "Configure the MCP public HTTPS origin")
    return value


class GrantDraft(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    label: str = Field(min_length=1, max_length=80, pattern=r"^[^\x00-\x1f\x7f]+$")
    can_update_tasks: StrictBool = False
    can_edit_library: StrictBool = False
    can_edit_notion: StrictBool = False
    can_edit_meetings: StrictBool = False
    can_delete: StrictBool = False
    can_choose_notion: StrictBool = False


class GrantChange(GrantDraft):
    paused: StrictBool = False


class Args(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PaperArgs(Args):
    paper_id: int = Field(strict=True, ge=1, le=2**63 - 1)


class MarkdownArgs(PaperArgs):
    revision: int | None = Field(default=None, strict=True, ge=1, le=2**63 - 1)


class EditMarkdownArgs(PaperArgs):
    revision: int = Field(strict=True, ge=0, lt=2**63 - 1)
    text: str = Field(max_length=30000)


class EditMetadataArgs(PaperArgs):
    title: str = Field(min_length=1, max_length=300)
    authors: str = Field(max_length=2000)
    revision: int = Field(strict=True, ge=1, lt=2**31 - 1)


class TaskArgs(Args):
    task_id: UUID


class CompleteArgs(TaskArgs):
    revision: int = Field(strict=True, ge=1, le=2**31 - 1)
    done: StrictBool


class NotionPageArgs(Args):
    page_id: UUID


class AppendNotionArgs(NotionPageArgs):
    text: str = Field(min_length=1, max_length=10000)


class EditNotionArgs(AppendNotionArgs):
    block_id: UUID
    expected_edited_at: str = Field(min_length=1, max_length=64)


class CreateNotionTableArgs(NotionPageArgs):
    rows: int = Field(strict=True, ge=1, le=20)
    columns: int = Field(strict=True, ge=1, le=10)
    header: StrictBool = True


@dataclass(frozen=True)
class Tool:
    description: str
    args: type[Args]
    path: str
    method: str = "GET"
    permission: str | None = None
    body: tuple[str, ...] = ()


TOOLS = {
    "tasks_list": Tool("List tasks in the connected team, including revisions.", Args, "/tasks"),
    "meetings_list": Tool("List meetings and reschedules.", Args, "/meetings"),
    "roadmap_get": Tool("Read the team's Roadmap.", Args, "/roadmap"),
    "library_list": Tool("List articles and library sections.", Args, "/library"),
    "library_get": Tool("Read a library article and its linked tasks.", PaperArgs, "/library/{paper_id}"),
    "paper_md_get": Tool("Read the current Markdown or a specified revision.", MarkdownArgs, "/library/{paper_id}/md"),
    "paper_md_history": Tool("List Markdown revisions for an article.", PaperArgs, "/library/{paper_id}/md/versions"),
    "library_graph": Tool("Read stored article similarities.", Args, "/library/graph"),
    "task_materials": Tool(
        "List an item's reports, linked articles and moves.", TaskArgs, "/tasks/{task_id}/materials"
    ),
    "notion_pages": Tool("List shared Notion pages in this team.", Args, "/notion"),
    "notion_page": Tool("Read a shared Notion page.", NotionPageArgs, "/notion/pages/{page_id}"),
    "task_set_done": Tool(
        "Set task status using its current revision.",
        CompleteArgs,
        "/tasks/{task_id}",
        "PATCH",
        "can_update_tasks",
        ("done", "revision"),
    ),
    "library_md_set": Tool(
        "Save article Markdown using the current revision (0 for the first version).",
        EditMarkdownArgs,
        "/library/{paper_id}/md",
        "PUT",
        "can_edit_library",
        ("revision", "text"),
    ),
    "library_update": Tool(
        "Set article title and authors using metadata_revision from library_get.",
        EditMetadataArgs,
        "/library/{paper_id}/metadata",
        "PATCH",
        "can_edit_library",
        ("title", "authors", "revision"),
    ),
    "notion_append_text": Tool(
        "Append text to a shared Notion page.",
        AppendNotionArgs,
        "/notion/pages/{page_id}/text",
        "POST",
        "can_edit_notion",
        ("text",),
    ),
    "notion_edit_text": Tool(
        "Replace a direct paragraph of a shared Notion page. Use the block's last edited time.",
        EditNotionArgs,
        "/notion/pages/{page_id}/text/{block_id}",
        "PATCH",
        "can_edit_notion",
        ("text", "expected_edited_at"),
    ),
    "notion_create_table": Tool(
        "Add a simple table to a shared Notion page.",
        CreateNotionTableArgs,
        "/notion/pages/{page_id}/tables",
        "POST",
        "can_edit_notion",
        ("rows", "columns", "header"),
    ),
}


def tools_of(grant):
    """Permissions issued before the whole set of tools appeared keep only the tools they were given for."""
    tools = {name: tool for name, tool in TOOLS.items() if not tool.permission or grant[tool.permission]}
    if grant["tool_set"] < 2:
        return tools
    # The same names exist in both sets. The full tools also take the short arguments.
    return {
        **{name: tool for name, tool in tools.items() if name not in SITE_TOOLS},
        **{name: tool for name, tool in SITE_TOOLS.items() if tool.allowed(grant)},
    }


def rpc_error(code, message, message_id=None, status=200, data=None):
    return JSONResponse(
        {
            "jsonrpc": "2.0",
            "id": message_id,
            "error": {"code": code, "message": message, **({"data": data} if data else {})},
        },
        status_code=status,
    )


def rpc_result(message_id, result):
    return {"jsonrpc": "2.0", "id": message_id, "result": result}


def version_of(request, msg):
    """The version of this message, or the answer that it cannot be served."""
    params = msg.get("params")
    meta = params.get("_meta") if isinstance(params, dict) else None
    inside = meta.get(META + "protocolVersion") if isinstance(meta, dict) else None
    version = request.headers.get("MCP-Protocol-Version") or inside or PROTOCOL
    if version not in PROTOCOLS and version != MODERN:
        log.warning("MCP: version %.40r is not supported", version)
        return version, rpc_error(
            -32022,
            "Unsupported protocol version",
            msg.get("id"),
            400,
            {"supported": [MODERN, *sorted(PROTOCOLS, reverse=True)], "requested": str(version)[:40]},
        )
    if version == MODERN and "id" in msg:
        named = {
            "Mcp-Method": msg["method"],
            "Mcp-Name": params.get("name") if isinstance(params, dict) and msg["method"] == "tools/call" else None,
        }
        if inside != version or any(
            request.headers.get(header, value) != value for header, value in named.items() if value
        ):
            return version, rpc_error(-32020, "The headers do not match the message", msg["id"], 400)
    return version, None


def api_client(app, grant):
    """Calls the site's own API as the person who gave the permission."""

    async def internal_call(scope, receive, send):
        scope["state"] = {CONTEXT_KEY: grant}
        await app(scope, receive, send)

    transport = httpx.ASGITransport(app=internal_call, raise_app_exceptions=False)
    return httpx.AsyncClient(transport=transport, base_url="http://blacklodge.internal")


async def call_api(app, workspace_id, grant, tool, args):
    endpoint = tool.path.format(**args)
    if tool.args is MarkdownArgs and args["revision"] is not None:
        endpoint += "/versions/" + str(args["revision"])
    async with api_client(app, grant) as client:
        payload = {key: args[key] for key in tool.body}
        if tool.args is CreateNotionTableArgs:
            payload["kind"] = "simple"
        kwargs = {"json": payload} if tool.method != "GET" else {}
        return await client.request(tool.method, f"/api/v2/workspaces/{workspace_id}" + endpoint, **kwargs)


async def call_site_tool(request, workspace_id, grant, name, tool, given):
    """Text for the agent, and whether it is an error."""
    try:
        args = arguments(tool, given)
        async with api_client(request.app, grant) as client:
            value = await tool.run(Site(client, workspace_id, grant, public_origin(request)), args)
        return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, indent=1), False
    except ToolError as error:
        return str(error), True
    except Exception:
        log.exception("MCP tool %s failed", name)
        return "The site failed on this, try again later", True


async def read_message(request, maximum):
    """The message and its size."""
    content = bytearray()
    async for chunk in request.stream():
        if len(content) + len(chunk) > maximum:
            raise HTTPException(413, "MCP message too large")
        content.extend(chunk)
    try:
        return json.loads(content), len(content)
    except (ValueError, RecursionError):
        return rpc_error(-32700, "Parse error", status=400), 0


def add_mcp_routes(router, team_connection, check_origin, check_write_origin):
    from nextstack.api import check_access

    base = "/workspaces/{workspace_id}"

    @router.get(base + "/mcp-grants")
    def list_grants(workspace_id: UUID, db: Connection = Depends(team_connection)):
        return query(
            db,
            "SELECT g.*, agent_chooses_notion(g.id) AS can_choose_notion FROM list_mcp_grants(%s) g",
            (workspace_id,),
        ).fetchall()

    @router.post(base + "/mcp-grants", status_code=201, dependencies=[Depends(check_write_origin)])
    def issue(workspace_id: UUID, draft: GrantDraft, db: Connection = Depends(team_connection)):
        grant_id, token = uuid4(), "rsmcp_" + secrets.token_urlsafe(32)
        query(
            db,
            "SELECT issue_mcp_grant(%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (
                workspace_id,
                grant_id,
                draft.label,
                digest(token),
                draft.can_update_tasks,
                draft.can_edit_library,
                draft.can_edit_notion,
                draft.can_edit_meetings,
                draft.can_delete,
            ),
        )
        if draft.can_choose_notion:
            query(db, "SELECT let_agent_choose_notion(%s,%s,true)", (workspace_id, grant_id))
        return {"id": grant_id, "token": token}

    @router.patch(base + "/mcp-grants/{grant_id}", status_code=204, dependencies=[Depends(check_write_origin)])
    def change(workspace_id: UUID, grant_id: UUID, draft: GrantChange, db: Connection = Depends(team_connection)):
        query(
            db,
            "SELECT change_mcp_grant(%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (
                workspace_id,
                grant_id,
                draft.label,
                draft.can_update_tasks,
                draft.can_edit_library,
                draft.can_edit_notion,
                draft.can_edit_meetings,
                draft.can_delete,
                draft.paused,
            ),
        )
        query(db, "SELECT let_agent_choose_notion(%s,%s,%s)", (workspace_id, grant_id, draft.can_choose_notion))

    @router.delete(base + "/mcp-grants/{grant_id}", status_code=204, dependencies=[Depends(check_write_origin)])
    def revoke(workspace_id: UUID, grant_id: UUID, db: Connection = Depends(team_connection)):
        query(db, "SELECT revoke_mcp_grant(%s,%s)", (workspace_id, grant_id))

    def authenticate(request, workspace_id):
        match = re.fullmatch(r"Bearer (rsmcp_[A-Za-z0-9_-]{43})", request.headers.get("Authorization", ""), re.I)
        if match:
            with request.app.state.pool.connection() as db:
                grant = db.execute(
                    "SELECT g.*, agent_chooses_notion(g.id) AS can_choose_notion FROM verify_mcp_grant(%s,%s) g",
                    (workspace_id, digest(match[1])),
                ).fetchone()
            if grant:
                check_access(request.app.state.pool, grant["user_id"], workspace_id)
                return grant
        raise HTTPException(
            401, "Invalid MCP token for this team", headers={"WWW-Authenticate": 'Bearer realm="blacklodge MCP"'}
        )

    endpoint = base + "/mcp"

    @router.get(endpoint)
    def no_sse(request: Request, workspace_id: UUID):
        check_origin(request)
        authenticate(request, workspace_id)
        return Response(status_code=405, headers={"Allow": "POST"})

    @router.post(endpoint)
    async def rpc(request: Request, workspace_id: UUID):
        check_origin(request)
        grant = await run_in_threadpool(authenticate, request, workspace_id)
        check_write_origin(request)
        allowed = tools_of(grant)
        limits = {name: tool.max_body if isinstance(tool, SiteTool) else MAX_BODY for name, tool in allowed.items()}
        msg, size = await read_message(request, max(limits.values()))
        if isinstance(msg, Response):
            return msg
        if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or not isinstance(msg.get("method"), str):
            return rpc_error(-32600, "Invalid request", status=400)
        version, refused = version_of(request, msg)
        if refused:
            return refused
        modern = version == MODERN
        if "id" not in msg:
            if msg["method"].startswith("notifications/"):
                return Response(status_code=202)
            return rpc_error(-32600, "Request ID is required", status=400)
        mid = msg["id"]
        if not isinstance(mid, (str, int)) or isinstance(mid, bool):
            return rpc_error(-32600, "Invalid request ID", status=400)
        params = msg.get("params", {})
        if not isinstance(params, dict):
            return rpc_error(-32602, "Invalid parameters", mid)
        method = msg["method"]

        def done(result, *hints):
            """What the new version asks for in every result; older agents get the plain one."""
            for hint in hints if modern else ():
                result = {**result, **hint}
            return rpc_result(
                mid, {**result, "resultType": "complete", "_meta": {META + "serverInfo": SERVER}} if modern else result
            )

        about = {"capabilities": {"tools": {}}, **({"instructions": INSTRUCTIONS} if grant["tool_set"] >= 2 else {})}
        if method == "server/discover":
            return done({**about, "supportedVersions": [MODERN, *sorted(PROTOCOLS, reverse=True)]}, FRESH)
        if modern and method in ("initialize", "ping"):
            return rpc_error(-32601, "Unknown method", mid, 404)
        if method == "initialize":
            requested = params.get("protocolVersion")
            agreed = requested if isinstance(requested, str) and requested in PROTOCOLS else PROTOCOL
            return rpc_result(mid, {"protocolVersion": agreed, **about, "serverInfo": SERVER})
        if method == "ping":
            return rpc_result(mid, {})
        if method in ("resources/list", "prompts/list"):
            return done({method.split("/")[0]: []}, FRESH)
        if method == "tools/list":
            return done(
                {
                    "tools": [
                        tool.describe(name)
                        if isinstance(tool, SiteTool)
                        else {
                            "name": name,
                            "description": tool.description,
                            "inputSchema": tool.args.model_json_schema(),
                        }
                        for name, tool in allowed.items()
                    ]
                },
                FRESH,
            )
        if method != "tools/call":
            return rpc_error(-32601, "Unknown method", mid, 404 if modern else 200)
        name = params.get("name")
        if not isinstance(name, str) or name not in allowed:
            return rpc_error(-32602, "Tool unavailable for this grant", mid)
        tool = allowed[name]
        if size > limits[name]:
            return rpc_error(-32602, f"The call is too large: {name} takes up to {limits[name] // 1024} KB", mid)
        given = params.get("arguments") or {}
        if not isinstance(given, dict):
            return rpc_error(-32602, "Tool arguments must be an object", mid)
        if isinstance(tool, SiteTool):
            text, failed = await call_site_tool(request, workspace_id, grant, name, tool, given)
            return done({"content": [{"type": "text", "text": text}], "isError": failed})
        try:
            args = tool.args.model_validate(given).model_dump(mode="json")
        except ValidationError:
            return rpc_error(-32602, "Invalid tool arguments", mid)
        result = await call_api(request.app, workspace_id, grant, tool, args)
        value = (
            result.json()
            if result.headers.get("content-type", "").startswith("application/json") and result.status_code < 500
            else {"detail": "The service could not complete this request"}
        )
        return done(
            {"content": [{"type": "text", "text": json.dumps(value, ensure_ascii=False)}], "isError": result.is_error}
        )
