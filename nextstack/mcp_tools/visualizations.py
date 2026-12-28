"""Method visualizations: whole files, single slides, versions."""

import json
from urllib.parse import quote
from uuid import uuid4

from fastapi.concurrency import run_in_threadpool

from nextstack import slides
from nextstack.mcp_tools.base import BOOL, INT, KB, STR, ToolError, fmt_at, tool
from nextstack.mcp_tools.library import EDITS, LIBRARY, PAPER, SHOWN, pure
from nextstack.mcp_tools.viz_style import STYLE_ID, VIZ_GUIDE, viz_lint

VSTYLE = {**STR, "description": "the house style id from library_viz_guide (read the guide first)"}
VBASE = {**INT, "description": "the rev you read with library_viz_get; the change is refused if it moved on"}
VNOTE = {**STR, "description": "what changed, in a few words (shown in the history)"}
VREF = {**STR, "description": "a slide or part id"}
VIZ = {"id": INT, "viz_id": INT}
FILE = {"permission": LIBRARY, "max_body": 16 * 1024 * KB}
CODE = {"permission": LIBRARY, "max_body": 4 * 1024 * KB}


@tool(
    "library_viz_guide",
    "How a method visualization (interactive presentation) is made: the slide format, the "
    "drawing helpers, the house style every presentation follows, and how to edit one. Read it before creating or "
    "changing a visualization: the write tools need the style id given there.",
)
async def library_viz_guide(site, args):
    return VIZ_GUIDE


def need_style(args):
    if args.get("style", "").strip() != STYLE_ID:
        raise ToolError(
            "Read library_viz_guide first: presentations on blacklodge follow one house style. Then pass style=<the "
            "style id given in the guide> with this call."
        )


def path(args):
    return f"/library/{args['id']}/viz/{args['viz_id']}"


async def read_viz(site, args):
    """The description and the current HTML."""
    paper = await site.get(f"/library/{args['id']}")
    viz = next((viz for viz in paper["visualizations"] if viz["id"] == args["viz_id"]), None)
    if not viz:
        raise ToolError("No such visualization")
    return viz, await read_html(site, args, viz["revision"])


async def read_html(site, args, revision):
    return (await site.request("GET", f"{path(args)}/versions/{revision}")).content.decode("utf-8")


async def upload(site, method, target, html, **fields):
    data = html.encode()
    return (
        await site.request(
            method,
            target,
            content=data,
            headers={
                "Content-Type": "text/html",
                "X-Visualization-Metadata": quote(json.dumps(fields, ensure_ascii=False)),
            },
        )
    ).json()


def clean_note(text):
    return " ".join(text.split())[:200]


def result(site, paper, viz, revision, html, extra=None):
    outline = slides.viz_outline(html)
    view = {
        "viz_id": viz,
        "rev": revision,
        "slides": [slide["id"] for slide in outline["slides"]],
        "open": site.link(paper),
    }
    if outline["format"] != "slides":
        view["warning"] = "No <script data-slide> blocks: slides cannot be edited one by one (see library_viz_guide)"
    elif not outline["player"]:
        view["warning"] = "The file does not load /static/viz.js: the slides will not play"
    warnings = viz_lint(html)[1]
    if warnings:
        view["style_warnings"] = warnings
        view["fix"] = "Bring these in line with the house style (library_viz_guide), slide by slide."
    return {**view, **(extra or {})}


def check_base(args, revision):
    if "base_rev" in args and args["base_rev"] != revision:
        raise ToolError(
            f"The visualization is now at rev {revision}, not {args['base_rev']}: someone changed it. "
            "Read it again (library_viz_get) and redo the change."
        )


async def change(site, args, edit, note, extra=None):
    """Read the current HTML, change it, and save it as a new version unless someone was faster."""
    viz, html = await read_viz(site, args)
    check_base(args, viz["revision"])
    changed = await run_in_threadpool(pure, edit, html)
    extra = dict(extra or {})
    revision = viz["revision"]
    if changed == html:
        extra["note"] = "Nothing changed"
    else:
        revision = (
            await upload(site, "PUT", path(args), changed, revision=revision, note=clean_note(args.get("note") or note))
        )["revision"]
    return await run_in_threadpool(result, site, args["id"], viz["id"], revision, changed, extra)


@tool(
    "library_viz_get",
    "A visualization: its rev, title, slides and parts. Give slide to get that slide's (or "
    "part's) code; full=true for the whole HTML; rev to read an older saved version.",
    {**VIZ, "slide": VREF, "full": BOOL, "rev": INT},
    ["id", "viz_id"],
    aliases=PAPER,
)
async def library_viz_get(site, args):
    viz, html = await read_viz(site, args)
    versions = await site.get(path(args) + "/versions")
    last = next(version for version in versions if version["revision"] == viz["revision"])
    old = args.get("rev", viz["revision"]) != viz["revision"]
    if old:
        html = await read_html(site, args, args["rev"])
    outline = await run_in_threadpool(slides.viz_outline, html)
    view = {
        "viz_id": viz["id"],
        "title": viz["title"],
        "rev": viz["revision"],
        "size": len(html.encode()),
        "format": outline["format"],
        "slides": outline["slides"],
        "parts": outline["parts"],
        "last_change": {"by": last["edited_by"], "note": last["note"], "at": fmt_at(last["happened_at"])},
    }
    if old:
        view["showing_rev"] = args["rev"]
    if args.get("slide"):
        blocks = await run_in_threadpool(slides.viz_blocks, html)
        block = next((block for block in blocks if block["id"] == args["slide"]), None)
        if not block:
            raise ToolError(
                f"No slide or part '{args['slide']}'; there are: " + ", ".join(block["id"] for block in blocks)
            )
        view.update(code=html[block["body_start"] : block["body_end"]].strip("\n"), kind=block["kind"])
    elif args.get("full") or outline["format"] != "slides":
        view["html"] = html if len(html) < SHOWN else html[:SHOWN] + "\n<!-- cut: the file is larger -->"
    else:
        view["hint"] = "Pass slide='<id>' for one slide's code, or full=true for the whole file"
    return view


@tool(
    "library_viz_set",
    "Create a visualization for a paper (no viz_id), or replace a whole one (viz_id; pass "
    "base_rev). html is the whole file in the slide format (see library_viz_guide). Only title with viz_id renames it.",
    {**VIZ, "title": STR, "html": STR, "base_rev": VBASE, "note": VNOTE, "style": VSTYLE},
    ["id"],
    aliases=PAPER,
    **FILE,
)
async def library_viz_set(site, args):
    title = slides.clean_viz_title(args.get("title"))
    if not args.get("html"):
        if not (args.get("viz_id") and args.get("title")):
            raise ToolError("Give html: the whole file (see library_viz_guide), or viz_id and title to rename")
        await site.send("PATCH", path(args), {"title": title})
        return {"viz_id": args["viz_id"], "title": title}
    need_style(args)
    html = args["html"]
    errors, _ = await run_in_threadpool(viz_lint, html, True)
    if errors:
        raise ToolError("Not saved, the file does not follow library_viz_guide: " + "; ".join(errors))
    size = {"size": len(html.encode())}
    if args.get("viz_id"):
        view = await change(site, args, lambda _: html, "replaced whole", size)
        if args.get("title"):
            await site.send("PATCH", path(args), {"title": title})
        return view
    made = await upload(
        site,
        "POST",
        f"/library/{args['id']}/viz",
        html,
        title=title,
        request_id=str(uuid4()),
        note=clean_note(args.get("note") or "created"),
    )
    return await run_in_threadpool(result, site, args["id"], made["id"], 1, html, size)


@tool(
    "library_viz_slide_put",
    "Replace one slide's whole code, or add a new slide (a new id; placed after / before "
    "another slide, else at the end). code is the body of the <script data-slide>: slide({...}). part=true does the "
    "same for a shared <script data-part> block.",
    {
        **VIZ,
        "slide": VREF,
        "code": STR,
        "after": VREF,
        "before": VREF,
        "part": BOOL,
        "base_rev": VBASE,
        "note": VNOTE,
        "style": VSTYLE,
    },
    ["id", "viz_id", "slide", "code"],
    aliases=PAPER,
    **CODE,
)
async def library_viz_slide_put(site, args):
    need_style(args)
    kind = "part" if args.get("part") else "slide"
    done = {}

    def put(html):
        changed, how = slides.viz_slide_put(
            html, args["slide"], args["code"], args.get("after"), args.get("before"), kind
        )
        done["done"] = f"{how} {kind} '{args['slide']}'"
        return changed

    view = await change(site, args, put, f"slide {args['slide']}")
    return {**view, **done}


@tool(
    "library_viz_edit",
    "Exact text replacements in a visualization: each old text must occur exactly once in "
    "the given slide (or part), or in the whole file when no slide is given. All edits apply or none.",
    {**VIZ, "slide": VREF, "edits": EDITS, "base_rev": VBASE, "note": VNOTE, "style": VSTYLE},
    ["id", "viz_id", "edits"],
    aliases=PAPER,
    **CODE,
)
async def library_viz_edit(site, args):
    need_style(args)
    return await change(
        site,
        args,
        lambda html: slides.viz_edit(html, args["edits"], args.get("slide")),
        f"edited {args['slide']}" if args.get("slide") else "edited",
        {"edits": len(args["edits"])},
    )


@tool(
    "library_viz_slide_move",
    "Move a slide: after or before another slide ('^' = to the very start).",
    {**VIZ, "slide": VREF, "after": VREF, "before": VREF, "base_rev": VBASE, "note": VNOTE},
    ["id", "viz_id", "slide"],
    permission=LIBRARY,
    aliases=PAPER,
)
async def library_viz_slide_move(site, args):
    return await change(
        site,
        args,
        lambda html: slides.viz_slide_move(html, args["slide"], args.get("after"), args.get("before")),
        f"moved {args['slide']}",
    )


@tool(
    "library_viz_slide_delete",
    "Remove one slide (or part) from a visualization. It stays in the history.",
    {**VIZ, "slide": VREF, "base_rev": VBASE, "note": VNOTE},
    ["id", "viz_id", "slide"],
    permission=LIBRARY,
    destructive=True,
    aliases=PAPER,
)
async def library_viz_slide_delete(site, args):
    return await change(
        site, args, lambda html: slides.viz_slide_delete(html, args["slide"]), f"removed {args['slide']}"
    )


@tool(
    "library_viz_history",
    "The saved versions of a visualization: rev, who, what changed, when.",
    VIZ,
    ["id", "viz_id"],
    aliases=PAPER,
)
async def library_viz_history(site, args):
    return {
        "versions": [
            {
                "rev": version["revision"],
                "by": version["edited_by"],
                "note": version["note"],
                "at": fmt_at(version["happened_at"]),
                "size": version["size"],
                "current": version["current"],
            }
            for version in await site.get(path(args) + "/versions")
        ]
    }


@tool(
    "library_viz_restore",
    "Bring back an older version of a visualization (it becomes a new rev; nothing is lost).",
    {**VIZ, "rev": INT, "note": VNOTE},
    ["id", "viz_id", "rev"],
    permission=LIBRARY,
    aliases=PAPER,
)
async def library_viz_restore(site, args):
    old = await read_html(site, args, args["rev"])
    return await change(site, args, lambda _: old, f"restored rev {args['rev']}", {"restored": args["rev"]})


@tool(
    "library_viz_delete",
    "Remove a method visualization from a paper.",
    VIZ,
    ["id", "viz_id"],
    permission=LIBRARY,
    deletes=True,
    aliases=PAPER,
)
async def library_viz_delete(site, args):
    await site.send("DELETE", path(args))
    return {"deleted": args["viz_id"]}
