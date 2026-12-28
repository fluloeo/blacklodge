"""What every tool shares: the registry, argument checks, calls to the API, and times."""

import datetime as dt
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from nextstack.zone import site_zone

STR = {"type": "string"}
INT = {"type": "integer"}
BOOL = {"type": "boolean"}
IDS = {"type": "array", "items": INT, "maxItems": 500}
KB = 1024
NAMES = {
    "string": "text",
    "integer": "a whole number",
    "boolean": "true or false",
    "array": "a list",
    "object": "an object",
}


class ToolError(Exception):
    """A refusal that the agent can read and act on."""

    def __init__(self, message, status=None, detail=None):
        super().__init__(message)
        self.status = status
        self.detail = detail


@dataclass(frozen=True)
class SiteTool:
    run: Callable[["Site", dict], Awaitable[Any]]
    schema: dict
    description: str
    permission: str | None = None  # the grant's right that allows it. None: reading
    deletes: bool = False  # also needs can_delete
    destructive: bool = False  # a hint for the client
    aliases: tuple[tuple[str, str], ...] = ()
    max_body: int = 32 * KB

    def allowed(self, grant):
        return (not self.permission or grant[self.permission]) and (not self.deletes or grant["can_delete"])

    def describe(self, name):
        return {
            "name": name,
            "title": name.replace("_", " ").capitalize(),
            "description": self.description,
            "inputSchema": self.schema,
            "annotations": {
                "readOnlyHint": not self.permission,
                "destructiveHint": self.deletes or self.destructive,
                "idempotentHint": not self.permission,
                "openWorldHint": False,
            },
        }


TOOLS: dict[str, SiteTool] = {}


def tool(name, description, props=None, required=(), **options):
    def register(run):
        schema = {
            "type": "object",
            "properties": props or {},
            "required": list(required),
            "additionalProperties": False,
        }
        TOOLS[name] = SiteTool(run, schema, description, **options)
        return run

    return register


# ---------- arguments ----------


def check(schema, value, name):
    """The part of JSON Schema that the tools use. Models often send numbers as text, so those are accepted."""
    kinds = schema.get("type")
    kinds = kinds if isinstance(kinds, list) else [kinds] if kinds else []
    if "integer" in kinds and not isinstance(value, bool):
        whole = (
            int(value)
            if isinstance(value, float)
            and value.is_integer()
            or isinstance(value, str)
            and re.fullmatch(r"-?[0-9]{1,18}", value.strip())
            else value
        )
        if isinstance(whole, int):
            if abs(whole) >= 2**63:
                raise ToolError(f"{name}: the number is too large")
            return whole
    fits = {"string": str, "boolean": bool, "array": list, "object": dict}
    if kinds and not any(kind in fits and isinstance(value, fits[kind]) for kind in kinds):
        raise ToolError(f"{name}: expected " + " or ".join(NAMES[kind] for kind in kinds))
    if isinstance(value, str) and re.search("[\ud800-\udfff]", value):
        raise ToolError(f"{name}: the text has a broken character")
    if "enum" in schema and value not in schema["enum"]:
        raise ToolError(f"{name}: use one of " + ", ".join(repr(item) for item in schema["enum"]))
    if isinstance(value, list):
        if len(value) > schema.get("maxItems", 1000):
            raise ToolError(f"{name}: at most {schema.get('maxItems', 1000)} at once")
        return [check(schema.get("items", {}), item, f"{name}[{index}]") for index, item in enumerate(value, 1)]
    if isinstance(value, dict) and ("properties" in schema or "additionalProperties" in schema):
        known, other = schema.get("properties", {}), schema.get("additionalProperties", True)
        prefix = name + "." if name else ""
        if other is False and (extra := [key for key in value if key not in known]):
            raise ToolError(
                "Unknown argument " + ", ".join(prefix + key for key in extra) + ". Use: " + ", ".join(known)
            )
        if missing := [key for key in schema.get("required", ()) if value.get(key) is None]:
            raise ToolError("Missing argument " + ", ".join(prefix + key for key in missing))
        return {
            key: None
            if item is None
            else check(known.get(key, other if isinstance(other, dict) else {}), item, prefix + key)
            for key, item in value.items()
        }
    return value


def arguments(tool, given):
    """Checked arguments. An explicit null means that the argument is not given."""
    aliases = dict(tool.aliases)
    named = {}
    for key, value in given.items():
        key = aliases.get(key, key) if key not in tool.schema["properties"] else key
        if key in named:
            raise ToolError(f"{key} is given twice")
        named[key] = value
    return {key: value for key, value in check(tool.schema, named, "").items() if value is not None or key == "year"}


# ---------- long texts ----------

PART = 100_000
OFFSET = {**INT, "description": "optional: for a long text, next_offset from the answer before. Counted in characters"}


def part_of(text, offset=0, size=PART):
    """A part of a long text. Put together, the parts give the whole of it, without gaps or repeats."""
    if not 0 <= offset <= len(text):
        raise ToolError(f"offset: the text has {len(text)} characters")
    end = min(offset + size, len(text))
    return {
        "text": text[offset:end],
        **({"offset": offset, "length": len(text)} if offset or end < len(text) else {}),
        **({"next_offset": end} if end < len(text) else {}),
    }


# ---------- the API ----------


def explain(detail):
    if isinstance(detail, str):
        return detail
    if isinstance(detail, dict) and isinstance(detail.get("message"), str):
        current = detail.get("current")
        return detail["message"] + (f". Now it is: {current}" if isinstance(current, str) else "")
    if isinstance(detail, list):
        return "; ".join(f"{(item.get('loc') or ['value'])[-1]}: {item.get('msg', 'invalid')}" for item in detail[:5])
    return "The site refused this"


class Site:
    """The v2 API of one team, on behalf of the person who gave the permission."""

    def __init__(self, client, workspace_id, grant, origin):
        self.client = client
        self.base = f"/api/v2/workspaces/{workspace_id}"
        self.workspace_id = workspace_id
        self.grant = grant
        self.origin = origin

    async def request(self, method, path, **options):
        response = await self.client.request(method, self.base + path, **options)
        if response.is_success:
            return response
        try:
            detail = response.json()["detail"]
        except (ValueError, KeyError, TypeError):
            raise ToolError("The site failed on this, try again later", response.status_code) from None
        raise ToolError(explain(detail), response.status_code, detail)

    async def get(self, path, **query):
        return (await self.request("GET", path, params=query)).json()

    async def send(self, method, path, body=None):
        response = await self.request(method, path, json=body or {})
        return response.json() if response.content else None

    def link(self, paper):
        return f"{self.origin}/workspace/?team={self.workspace_id}#library/{paper}"


# ---------- time ----------


def fmt_at(ms):
    return dt.datetime.fromtimestamp(ms / 1000, site_zone()).strftime("%Y-%m-%d %H:%M %Z (%a)") if ms else None


def until(ms):
    seconds = int(ms / 1000 - time.time())
    if seconds <= 0:
        return "passed"
    days, seconds = divmod(seconds, 86400)
    hours, seconds = divmod(seconds, 3600)
    return (f"{days}d " if days else "") + f"{hours}h {seconds // 60}m"


def parse_time(value):
    # An answer of ours, "2026-12-24 18:00 MSK", is taken back as it is. The name of another zone is not guessed.
    found = re.fullmatch(r"(.*?\d)(?:\s+([A-Z]{2,5}|[+-]\d{2,4}))?", value.strip().replace("Z", "+00:00"))
    try:
        moment = dt.datetime.fromisoformat(found[1] if found else "")
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=dt.UTC if found[2] == "UTC" else site_zone())
        if found[2] and found[2] != moment.tzname():
            raise ValueError(found[2])
        return int(moment.timestamp() * 1000)
    except (ValueError, OverflowError):
        raise ToolError(
            f"Could not read the time {value!r}: use 2026-12-24 18:00 ({site_zone().key}) or 2026-12-24T18:00+03:00"
        ) from None
