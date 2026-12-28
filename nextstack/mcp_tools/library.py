"""Library: papers, sections, arXiv, and Markdown documents."""

import asyncio
import re
from uuid import uuid4

from nextstack.library_text import LibError, md_edit, norm_url
from nextstack.mcp_tools.base import BOOL, IDS, INT, KB, OFFSET, STR, ToolError, fmt_at, part_of, tool
from nextstack.mcp_tools.notion import COLUMN_PARTS, change_setup
from nextstack.paper_sources import arxiv_id_from

LIBRARY = "can_edit_library"
STATUS = {
    **STR,
    "enum": ["", "work", "dropped"],
    "description": "'' = not decided, work = taken into work, dropped = we stopped using it (did not fit)",
}
NEEDS_VIZ = {**BOOL, "description": "the paper needs an interactive presentation (method visualization)"}
SECTION = {**STR, "description": "name or id"}
EDITS = {
    "type": "array",
    "maxItems": 200,
    "items": {
        "type": "object",
        "properties": {"old": STR, "new": STR},
        "required": ["old", "new"],
        "additionalProperties": False,
    },
}
MBASE = {**INT, "description": "the rev you read with library_md_get; the change is refused if it moved on"}
PAPER = (("paper_id", "id"),)
DOCUMENT = {"permission": LIBRARY, "max_body": 4096 * KB}  # the API itself checks the 1 MiB of text
SHOWN = 400000  # characters of a document in one answer


def pure(operation, *args):
    """Run a text function of the first version and pass its refusal on."""
    try:
        return operation(*args)
    except LibError as error:
        raise ToolError(str(error)) from error


async def read_library(site):
    """Papers, the newest first, each with the name of its section."""
    shelf = await site.get("/library")
    names = {group["id"]: group["name"] for group in shelf["groups"]}
    for paper in shelf["papers"]:
        paper["section"] = names.get(paper["group_id"])
    shelf["papers"].sort(key=lambda paper: (paper["metadata"].get("created_at") or 0, paper["id"]), reverse=True)
    return shelf


def paper_view(paper):
    data = paper["metadata"]
    view = {
        "id": paper["id"],
        "title": paper["title"],
        "authors": data.get("authors") or "",
        "year": data.get("year"),
        "section": paper["section"],
        "has_pdf": paper["pdf_size"] is not None,
    }
    if data.get("arxiv_id"):
        view["arxiv"] = data["arxiv_id"]
    if data.get("note"):
        view["note"] = data["note"]
    if paper.get("visualizations"):
        view["visualizations"] = [
            {"id": viz["id"], "title": viz["title"], "rev": viz["revision"]} for viz in paper["visualizations"]
        ]
    if paper.get("task_count"):
        view["tasks"] = paper["task_count"]
    if data.get("notion_url"):
        view["notion"] = data["notion_url"]
    if data.get("status"):
        view["status"] = {"work": "in work", "dropped": "dropped (did not fit)"}.get(data["status"], data["status"])
    if data.get("needs_viz"):
        view["needs_viz"] = True
    if paper.get("markdown_revision"):
        view["document"] = {"rev": paper["markdown_revision"], "hint": "library_md_get"}
    return view


async def paper_card(site, number):
    """One paper in full."""
    paper, shelf = await asyncio.gather(site.get(f"/library/{number}"), site.get("/library"))
    paper["section"] = next((group["name"] for group in shelf["groups"] if group["id"] == paper["group_id"]), None)
    data = paper["metadata"]
    view = {
        **paper_view(paper),
        "abstract": data.get("abstract") or "",
        "source_url": data.get("source_url"),
        "added_by": data.get("added_by"),
        "added": fmt_at(data.get("created_at")),
        "metadata_revision": paper["metadata_revision"],
        "open": site.link(number),
    }
    if view["has_pdf"]:
        view["pdf"] = (
            f"{site.origin}{site.base}/library/{number}/pdf (site sign-in needed; library_pdf_read gives the text)"
        )
    if data.get("arxiv_id"):
        view["arxiv_pdf"] = f"https://arxiv.org/pdf/{data['arxiv_id']}"
    if paper["used_in_tasks"]:
        view["used_in_tasks"] = [task["title"] for task in paper["used_in_tasks"]]
    return view


def sections_view(shelf):
    counts = {}
    for paper in shelf["papers"]:
        counts[paper["group_id"]] = counts.get(paper["group_id"], 0) + 1
    return {
        "sections": [
            {"id": group["id"], "name": group["name"], "papers": counts.get(group["id"], 0)}
            for group in shelf["groups"]
        ],
        "without_section": counts.get(None, 0),
    }


async def show_sections(site):
    return sections_view(await site.get("/library"))


def no_section(name):
    return name.strip().casefold() in ("", "none", "-", "без раздела")


def section_id(shelf, ref, partial=True, needed=True):
    """A section by id or name."""
    ref = ref.strip()
    groups = shelf["groups"]
    named = [group for group in groups if ref.casefold() == group["name"].casefold()]
    found = (
        named
        or [group for group in groups if ref == str(group["id"])]
        or ([group for group in groups if ref.casefold() in group["name"].casefold()] if partial else [])
    )
    if len(found) == 1:
        return found[0]["id"]
    if not needed:
        return None
    raise ToolError(
        f"No section {ref!r}. Sections: "
        + (", ".join(f"{group['id']}: {group['name']}" for group in groups) or "none yet")
    )


async def make_section(site, ref):
    """The section with this id or name. A new name makes a new section."""
    found = section_id(await site.get("/library"), ref, partial=False, needed=False)
    return found or (await site.send("POST", "/library/sections", {"name": ref}))["id"]


@tool(
    "library_list",
    "Papers in the library (newest first). Optional filters: a query, which finds papers by words of the "
    "title, authors, abstract, note, document or arXiv id and by the meaning of the abstract, the best first; a section (name or id; 'none' for papers without a section); status ('' not decided, work, "
    "dropped); needs_viz=true for the papers the team marked as needing an interactive presentation. 'tasks' says to how many "
    "tasks a paper is attached: the site shows the most used papers first.",
    {"query": STR, "section": STR, "status": STATUS, "needs_viz": BOOL},
)
async def library_list(site, args):
    shelf = await read_library(site)
    papers = shelf["papers"]
    if "status" in args:
        papers = [paper for paper in papers if (paper["metadata"].get("status") or "") == args["status"]]
    if "needs_viz" in args:
        papers = [paper for paper in papers if bool(paper["metadata"].get("needs_viz")) == args["needs_viz"]]
    if args.get("section", "").strip():
        group = None if no_section(args["section"]) else section_id(shelf, args["section"])
        papers = [paper for paper in papers if paper["group_id"] == group]

    def text(paper):
        data = paper["metadata"]
        return " ".join(
            str(value or "")
            for value in (
                paper["title"],
                data.get("authors"),
                data.get("note"),
                data.get("arxiv_id"),
                data.get("year"),
                paper["section"],
            )
        ).casefold()

    if words := args.get("query", "").casefold().split():
        found = await site.get("/library/search", q=args["query"][:300])
        place = {item["id"]: index for index, item in enumerate(found["papers"])}
        papers = [paper for paper in papers if paper["id"] in place or all(word in text(paper) for word in words)]
        papers.sort(key=lambda paper: place.get(paper["id"], len(place)))
    return {"count": len(papers), "papers": [paper_view(paper) for paper in papers]}


@tool("library_sections", "The library's sections in order (as tabs on top of the library), with paper counts.")
async def library_sections(site, args):
    return await show_sections(site)


@tool(
    "library_section_add",
    "Create a section (a group of papers). It goes last; move it with library_section_move.",
    {"name": STR},
    ["name"],
    permission=LIBRARY,
)
async def library_section_add(site, args):
    made = await site.send("POST", "/library/sections", args)
    return {"created": made["id"], **await show_sections(site)}


@tool(
    "library_section_rename",
    "Rename a section.",
    {"section": SECTION, "name": STR},
    ["section", "name"],
    permission=LIBRARY,
)
async def library_section_rename(site, args):
    section = section_id(await site.get("/library"), args["section"])
    await site.send("PATCH", f"/library/sections/{section}", {"name": args["name"]})
    return await show_sections(site)


@tool(
    "library_section_move",
    "Move a section: one place left/right, or to a position (1 = first).",
    {"section": SECTION, "direction": {**STR, "enum": ["left", "right"]}, "position": INT},
    ["section"],
    permission=LIBRARY,
)
async def library_section_move(site, args):
    shelf = await site.get("/library")
    section = section_id(shelf, args["section"])
    if "position" in args:
        place = args["position"] - 1
    elif "direction" in args:
        now = next(index for index, group in enumerate(shelf["groups"]) if group["id"] == section)
        place = now + (-1 if args["direction"] == "left" else 1)
    else:
        raise ToolError("Give direction or position")
    place = max(0, min(place, len(shelf["groups"]) - 1))
    await site.send("PATCH", f"/library/sections/{section}", {"position": place})
    return await show_sections(site)


@tool(
    "library_section_delete",
    "Delete a section. Its papers stay in the library without a section, unless "
    "delete_papers=true (then they are deleted for everyone, with their PDFs).",
    {"section": SECTION, "delete_papers": BOOL},
    ["section"],
    permission=LIBRARY,
    deletes=True,
)
async def library_section_delete(site, args):
    section = section_id(await site.get("/library"), args["section"], partial=False)
    await site.send("DELETE", f"/library/sections/{section}", {"with_papers": args.get("delete_papers", False)})
    return await show_sections(site)


@tool(
    "library_move_papers",
    "Put papers into a section (name or id), or out of any section (section empty or "
    "'none'). create=true makes the section if there is none with that name.",
    {"ids": IDS, "section": STR, "create": BOOL},
    ["ids"],
    permission=LIBRARY,
)
async def library_move_papers(site, args):
    name = args.get("section", "")
    if no_section(name):
        group = None
    elif args.get("create"):
        group = await make_section(site, name)
    else:
        group = section_id(await site.get("/library"), name)
    await site.send("POST", "/library/batch", {"ids": args["ids"], "action": "move", "group_id": group})
    return await show_sections(site)


@tool(
    "library_mark",
    "Set the status and/or the needs_viz flag of several papers at once.",
    {"ids": IDS, "status": STATUS, "needs_viz": NEEDS_VIZ},
    ["ids"],
    permission=LIBRARY,
)
async def library_mark(site, args):
    await site.send("POST", "/library/batch", {**args, "action": "mark"})
    return {
        "papers": [paper_view(paper) for paper in (await read_library(site))["papers"] if paper["id"] in args["ids"]]
    }


@tool(
    "library_delete_papers",
    "Delete several papers for everyone, with their PDFs and visualizations.",
    {"ids": IDS},
    ["ids"],
    permission=LIBRARY,
    deletes=True,
)
async def library_delete_papers(site, args):
    await site.send("POST", "/library/batch", {**args, "action": "delete"})
    return {"deleted": args["ids"], **await show_sections(site)}


@tool("library_get", "One paper in full: abstract, note, section, links.", {"id": INT}, ["id"], aliases=PAPER)
async def library_get(site, args):
    return await paper_card(site, args["id"])


@tool(
    "library_pdf_read",
    "The text of a paper's PDF by pages, also of a private one. About 10 pages at once; next_page in the answer says where to "
    "go on. Formulas and tables come as plain text, pictures do not come; a scan has no text.",
    {
        "id": INT,
        "page": {**INT, "description": "the first page to read, 1 by default"},
        "pages": {**INT, "description": "how many, 10 by default and at most 30"},
    },
    ["id"],
    aliases=PAPER,
)
async def library_pdf_read(site, args):
    return {
        "id": args["id"],
        **await site.get(f"/library/{args['id']}/pdf/text", page=args.get("page", 1), pages=args.get("pages", 10)),
    }


@tool(
    "arxiv_search",
    "Search arXiv (title, authors, topic, or an arXiv id). Shows which results are already in the "
    "library. Add one with library_add.",
    {"query": STR},
    ["query"],
)
async def arxiv_search(site, args):
    found, shelf = await asyncio.gather(site.get("/library/arxiv/search", q=args["query"]), site.get("/library"))
    have = {paper["metadata"].get("arxiv_id") for paper in shelf["papers"]}
    return {
        "results": [
            {**item, "in_library": item["arxiv_id"] in have, "abstract": shorten(item.get("abstract") or "", 600)}
            for item in found
        ]
    }


def shorten(text, limit):
    return text if len(text) <= limit else text[:limit] + "…"


async def add_link(site, url, **fields):
    try:
        made = await site.send("POST", "/library/link", {"url": url, "request_id": str(uuid4()), **fields})
    except ToolError as error:
        if isinstance(error.detail, dict) and "duplicate" in error.detail:
            number = error.detail["duplicate"]["id"]
            raise ToolError(
                f"{error} - it is paper #{number}: {site.link(number)}. Nothing was added; "
                "use library_get / library_update on it instead"
            ) from error
        raise
    return made["id"]


async def section_fields(site, name):
    """An existing section by id or name, or the name of a new one. It is made together with the paper."""
    if no_section(name):
        return {}
    found = section_id(await site.get("/library"), name, partial=False, needed=False)
    return {"group_id": found} if found else {"section": name}


@tool(
    "library_add",
    "Add a paper: an arXiv id or link (gets the PDF, authors, year, abstract), or a direct link "
    "to a PDF on any site. Optional title for non-arXiv links; a note and a section (name or id; a new name "
    "creates the section) can be set too.",
    {
        "source": {**STR, "description": "2604.04500, an arxiv.org link, or https://.../paper.pdf"},
        "title": STR,
        "section": STR,
        "note": STR,
        "notion_url": {**STR, "description": "the Notion row this paper comes from"},
    },
    ["source"],
    permission=LIBRARY,
)
async def library_add(site, args):
    source = args["source"].strip()
    if not re.match(r"https?://", source, re.I):
        article = arxiv_id_from(source)
        if not article:
            raise ToolError("Give an arXiv id or link, or a direct link to a PDF")
        source = f"https://arxiv.org/abs/{article}"
    fields = {key: args[key] for key in ("title", "note", "notion_url") if args.get(key)}
    return await paper_card(
        site, await add_link(site, source, **fields, **await section_fields(site, args.get("section", "")))
    )


MOST_ADDED = 20  # papers of a table in one call
ROW = {**STR, "description": "title or link of one row; when several rows fit, nothing is added and they are listed"}
AFTER = {**STR, "description": "with all=true: next_after of the previous answer, to go on from there"}


def one_row(rows, wanted, where):
    """The only row with this link or title, or with these words in its title."""
    text = wanted.casefold().strip()
    if not text:
        raise ToolError("Give a row (title or link) or all=true")
    found = [row for row in rows if text == row["title"].casefold() or norm_url(wanted) == norm_url(row["url"])] or [
        row for row in rows if text in row["title"].casefold()
    ]
    found = list({norm_url(row["url"]): row for row in reversed(found)}.values())[::-1]
    if not found:
        raise ToolError(f"No such row; see {where}")
    if len(found) > 1:
        raise ToolError(
            "Which one? Nothing is added. Give the link: "
            + "; ".join(f"{row['title'][:100]} ({row['url']})" for row in found[:10])
            + (f"; and {len(found) - 10} more" if len(found) > 10 else "")
        )
    if found[0]["in_library"]:
        raise ToolError(f"Already in the library: id {found[0]['in_library']}")
    return found


def next_rows(rows, after):
    """Rows of one call, and how many wait behind them. Rows that have failed are passed, so they do not hold the others."""
    rows = list({norm_url(row["url"]): row for row in reversed(rows)}.values())[::-1]
    if after:
        at = next((index for index, row in enumerate(rows) if row["url"] == after), None)
        if at is None:
            raise ToolError("The table has changed since then. Call again without after")
        rows = rows[at + 1 :]
    rows = [row for row in rows if not row["in_library"]]
    return rows[:MOST_ADDED], max(0, len(rows) - MOST_ADDED)


def rows_added(done, failed, left, after):
    return {
        "added": done,
        "failed": failed,
        **(
            {
                "left": left,
                "next_after": after,
                "hint": "call again with after=next_after for the rest; "
                "what has failed is not tried again, give its link as row",
            }
            if left
            else {}
        ),
    }


async def notion_rows(site):
    """Rows of the shared Notion tables with a link: candidates for the library."""
    found, shelf = await asyncio.gather(site.get("/notion/papers"), site.get("/library"))
    for row in found["papers"]:
        article = arxiv_id_from(row["url"])
        row["in_library"] = next(
            (
                paper["id"]
                for paper in shelf["papers"]
                if (data := paper["metadata"])
                and (
                    article
                    and data.get("arxiv_id") == article
                    or norm_url(data.get("source_url")) == norm_url(row["url"])
                    or row["notion_url"]
                    and data.get("notion_url") == row["notion_url"]
                )
            ),
            None,
        )
    return found["papers"]


@tool(
    "notion_papers", "Papers listed in the team's Notion tables (rows with a link), and whether each is in the library."
)
async def notion_papers(site, args):
    rows = await notion_rows(site)
    return {"rows": rows, "missing": sum(not row["in_library"] for row in rows)}


@tool(
    "library_add_from_notion",
    "Add a paper from a Notion table to the library (PDF if the link has one; it goes "
    "into the section named as the table (made if needed), text columns the note, and it links back to Notion). "
    "Give the row title or link; or all=true (20 rows a call).",
    {"row": ROW, "all": BOOL, "after": AFTER},
    permission=LIBRARY,
)
async def library_add_from_notion(site, args):
    rows = await notion_rows(site)
    rows, left = (
        next_rows(rows, args.get("after"))
        if args.get("all")
        else (one_row(rows, args.get("row", ""), "notion_papers"), 0)
    )
    done, failed = [], []
    for row in rows:
        try:
            fields = {key: row[key] for key in ("notion_url", "authors", "year") if row.get(key)}
            number = await add_link(
                site,
                row["url"],
                title=row["title"][:300],
                note=row["note"],
                keep_without_pdf=True,
                **fields,
                **await section_fields(site, row["table"][:60]),
            )
            paper = await site.get(f"/library/{number}")
            done.append({"id": number, "title": paper["title"], "has_pdf": paper["pdf_size"] is not None})
        except ToolError as error:
            failed.append({"title": row["title"], "url": row["url"], "why": str(error)})
    return rows_added(done, failed, left, left and rows[-1]["url"])


@tool(
    "library_update",
    "Change a paper: title, authors, year, note, section (name or id; empty or 'none' takes it "
    "out of its section), status, needs_viz.",
    {
        "id": INT,
        "title": STR,
        "authors": STR,
        "year": {"type": ["integer", "string"]},
        "note": STR,
        "section": STR,
        "status": STATUS,
        "needs_viz": NEEDS_VIZ,
        "base_rev": {
            **INT,
            "description": "optional metadata_revision from library_get: refuse if the paper has changed since",
        },
    },
    ["id"],
    permission=LIBRARY,
    aliases=(*PAPER, ("revision", "base_rev")),
)
async def library_update(site, args):
    number = args["id"]
    changes = {key: args[key] for key in ("title", "authors", "year", "note", "status", "needs_viz") if key in args}
    if "year" in changes and not isinstance(changes["year"], int):
        if changes["year"] and changes["year"].strip():
            raise ToolError("year: use a number like 2026, or an empty value")
        changes["year"] = None
    group = None
    if "section" in args and not no_section(args["section"]):
        group = section_id(await site.get("/library"), args["section"])
    if "base_rev" in args:
        changes["revision"] = args["base_rev"]
    if changes:
        await site.send("PATCH", f"/library/{number}", changes)
    if "section" in args:
        await site.send("POST", "/library/batch", {"ids": [number], "action": "move", "group_id": group})
    return await paper_card(site, number)


@tool(
    "library_delete",
    "Delete a paper from the library for everyone, with its PDF.",
    {"id": INT},
    ["id"],
    permission=LIBRARY,
    deletes=True,
    aliases=PAPER,
)
async def library_delete(site, args):
    await site.send("DELETE", f"/library/{args['id']}")
    return {"deleted": args["id"]}


# ---------- Markdown documents ----------


async def md_current(site, number, needed=True):
    try:
        return await site.get(f"/library/{number}/md")
    except ToolError as error:
        if error.status != 404 or needed:
            raise
        return {"revision": 0, "text": ""}


async def md_save(site, number, text, revision):
    saved = await site.send("PUT", f"/library/{number}/md", {"revision": revision, "text": text, "keep_previous": True})
    return await md_result(site, number, saved["revision"], saved["revision"] == revision)


async def md_result(site, number, revision, unchanged=False):
    paper = await site.get(f"/library/{number}")
    return {
        "id": number,
        "title": paper["title"],
        "rev": revision,
        "open": site.link(number),
        **({"note": "Nothing changed"} if unchanged else {}),
    }


def check_base(args, revision):
    if "base_rev" in args and args["base_rev"] != revision:
        raise ToolError(
            f"The document is now at rev {revision}, not {args['base_rev']}: someone changed it. "
            "Read it again (library_md_get) and redo the change."
        )


@tool(
    "library_md_get",
    "The markdown document of a paper (or a document that is a library item on its own): "
    "text, rev, who changed it last. rev reads an older saved version (see library_md_history). "
    "A long one comes in parts: call again with next_offset until there is none.",
    {"id": INT, "rev": INT, "offset": OFFSET},
    ["id"],
    aliases=(*PAPER, ("revision", "rev")),
)
async def library_md_get(site, args):
    number = args["id"]
    paper, current = await asyncio.gather(site.get(f"/library/{number}"), md_current(site, number))
    view = {
        "id": number,
        "title": paper["title"],
        "rev": current["revision"],
        "last_change": {"by": current["edited_by"], "at": fmt_at(current["happened_at"])},
    }
    text = current["text"]
    if args.get("rev", current["revision"]) != current["revision"]:
        text = (await site.get(f"/library/{number}/md/versions/{args['rev']}"))["text"]
        view["showing_rev"] = args["rev"]
    return {**view, "size": len(text.encode()), **part_of(text, args.get("offset", 0), SHOWN)}


MD_TABLE = {
    **STR,
    "description": "id from library_md_tables, or the heading above the table; not needed when the document has one",
}


async def md_tables(site, number):
    return (await md_read(site, number))["tables"]


async def md_read(site, number):
    return await site.get(f"/library/{number}/md/tables")


def one_table(tables, ref):
    if ref is None and len(tables) == 1:
        return tables[0]
    wanted = (ref or "").casefold().strip()
    found = [table for table in tables if wanted and wanted in (table["id"], table["title"].casefold())]
    if len(found) != 1:
        raise ToolError(
            "Which table? "
            + (
                "; ".join(
                    f"{table['id']} ({table['title'] or 'no heading'}: {', '.join(column['name'] for column in table['columns'])})"
                    for table in tables
                )
                or "This document has none"
            )
        )
    return found[0]


def table_view(table):
    setup = table["setup"] or {"papers": None}
    return {
        "id": table["id"],
        "heading": table["title"],
        "columns": [column["name"] for column in table["columns"]],
        "rows": table["height"],
        **({"note": f"Only the first {table['read']} rows were read"} if table["read"] < table["height"] else {}),
        "found_by_the_site": {key: value for key, value in table["guess"].items() if value},
        "setup": {
            **({} if setup["papers"] is None else {"articles": setup["papers"]}),
            **{key: setup[key] for key in COLUMN_PARTS if setup.get(key)},
        },
        "articles": [{**row["paper"], "in_library": row["in_library"]} for row in table["rows"] if row["paper"]],
    }


@tool(
    "library_md_tables",
    "Tables of a paper's markdown document, and the articles in them: rows whose link leads to a paper (arXiv, DOI, OpenReview, "
    "a PDF, ...). Links to repositories, datasets and other sites are not articles, unless library_md_table_setup says so.",
    {"id": INT},
    ["id"],
    aliases=PAPER,
)
async def library_md_tables(site, args):
    return {"id": args["id"], "tables": [table_view(table) for table in await md_tables(site, args["id"])]}


@tool(
    "library_md_table_setup",
    "Tell the site what the columns of a table in a markdown document are, when it has guessed wrong: title, url, authors, "
    "year, note. articles=true: every row with a link is an article, whatever the link; false: none is. An empty text: the site finds that "
    "column by itself again. The document does not change. If the header of the table or the heading above it changes, set it again.",
    {
        "id": INT,
        "table": MD_TABLE,
        "articles": BOOL,
        **{key: {**STR, "description": "name of a column, or empty"} for key in COLUMN_PARTS},
    },
    ["id"],
    permission=LIBRARY,
    aliases=PAPER,
)
async def library_md_table_setup(site, args):
    number = args["id"]
    table = one_table(await md_tables(site, number), args.get("table"))
    given = {key: args[key].strip() or None for key in COLUMN_PARTS if key in args} | (
        {"papers": args["articles"]} if "articles" in args else {}
    )
    if not given:
        raise ToolError("Nothing to change: give articles or a column. library_md_tables shows what is set")

    async def again():
        return one_table(await md_tables(site, number), table["id"])

    await change_setup(site, f"/library/{number}/md/tables/{table['id']}/columns", given, table, again)
    return table_view(await again())


@tool(
    "library_add_from_md",
    "Add articles from a table of a markdown document to the library, into the section of that document (PDF if the link has "
    "one). Give the title or the link of a row; or all=true (20 rows a call).",
    {"id": INT, "table": MD_TABLE, "row": ROW, "all": BOOL, "after": AFTER},
    ["id"],
    permission=LIBRARY,
    aliases=PAPER,
)
async def library_add_from_md(site, args):
    read, paper = await asyncio.gather(md_read(site, args["id"]), site.get(f"/library/{args['id']}"))
    tables = [one_table(read["tables"], args["table"])] if "table" in args else read["tables"]
    rows, left = [{**row["paper"], "in_library": row["in_library"]} for table in tables for row in table["rows"]], 0
    if args.get("all"):
        revision, _, after = args.get("after", "").partition(" ")
        if revision and revision != str(read["revision"]):
            raise ToolError(
                "The document has changed since then. Look at it again (library_md_tables) and call without after"
            )
        rows, left = next_rows(rows, after)
    else:
        rows = one_row(rows, args.get("row", ""), "library_md_tables")
    done, failed = [], []
    for row in rows:
        try:
            number = await add_link(
                site,
                row["url"],
                title=row["title"][:300],
                note=row["note"],
                keep_without_pdf=True,
                group_id=paper["group_id"],
                **{key: row[key] for key in ("authors", "year") if row.get(key)},
            )
            done.append({"id": number, "title": row["title"]})
        except ToolError as error:
            failed.append({"title": row["title"], "url": row["url"], "why": str(error)})
    return rows_added(done, failed, left, left and f"{read['revision']} {rows[-1]['url']}")


@tool(
    "library_md_set",
    "Write a markdown document. With id: the paper's document (created if it has none; pass "
    "base_rev when replacing). Without id: a new document as a library item of its own (title, or the first "
    "# heading; optional section). Markdown as on GitHub; formulas in LaTeX: $…$ inline, $$…$$ on their own lines.",
    {"id": INT, "text": STR, "title": STR, "section": STR, "base_rev": MBASE},
    ["text"],
    aliases=(*PAPER, ("revision", "base_rev")),
    **DOCUMENT,
)
async def library_md_set(site, args):
    if "id" not in args:
        section = args.get("section", "")
        made = await site.send(
            "POST",
            "/library/md",
            {
                "request_id": str(uuid4()),
                "text": args["text"],
                "title": args.get("title", ""),
                "group_id": None if no_section(section) else await make_section(site, section),
            },
        )
        return {"created": True, **await md_result(site, made["id"], made["revision"])}
    if "section" in args:
        raise ToolError("section is for a new document. Move a paper with library_move_papers.")
    number = args["id"]
    current = await md_current(site, number, needed=False)
    check_base(args, current["revision"])
    result = await md_save(site, number, args["text"], current["revision"])
    if args.get("title"):
        await site.send("PATCH", f"/library/{number}", {"title": args["title"]})
        result["title"] = args["title"]
    return result


@tool(
    "library_md_edit",
    "Exact text replacements in a markdown document: each old text must occur exactly once. All edits apply or none.",
    {"id": INT, "edits": EDITS, "base_rev": MBASE},
    ["id", "edits"],
    aliases=PAPER,
    **DOCUMENT,
)
async def library_md_edit(site, args):
    current = await md_current(site, args["id"])
    check_base(args, current["revision"])
    text = pure(md_edit, current["text"], args["edits"])
    return {**await md_save(site, args["id"], text, current["revision"]), "edits": len(args["edits"])}


@tool(
    "library_md_history",
    "The saved versions of a markdown document: rev, who, when, size. Edits one person "
    "makes in a row on the site are kept as one version.",
    {"id": INT},
    ["id"],
    aliases=PAPER,
)
async def library_md_history(site, args):
    return {
        "versions": [
            {
                "rev": version["revision"],
                "by": version["edited_by"],
                "at": fmt_at(version["happened_at"]),
                "size": version["size"],
                "current": version["current"],
            }
            for version in await site.get(f"/library/{args['id']}/md/versions")
        ]
    }


@tool(
    "library_md_restore",
    "Bring back an older version of a markdown document (the current text goes to the history; nothing is lost).",
    {"id": INT, "rev": INT},
    ["id", "rev"],
    permission=LIBRARY,
    aliases=PAPER,
)
async def library_md_restore(site, args):
    number = args["id"]
    old, current = await asyncio.gather(
        site.get(f"/library/{number}/md/versions/{args['rev']}"), md_current(site, number)
    )
    return {"restored": args["rev"], **await md_save(site, number, old["text"], current["revision"])}


@tool(
    "library_md_delete",
    "Remove the markdown document from a paper (with its history). To remove a document that "
    "is a library item of its own, delete the item with library_delete.",
    {"id": INT},
    ["id"],
    permission=LIBRARY,
    deletes=True,
    aliases=PAPER,
)
async def library_md_delete(site, args):
    await site.send("DELETE", f"/library/{args['id']}/md")
    return {"deleted_document_of": args["id"]}
