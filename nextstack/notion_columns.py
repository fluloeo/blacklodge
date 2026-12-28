"""What a row of a Notion table is called, and whether it is a paper. The site finds it by itself, or the team says which column is what."""

import re
import threading
import time
from typing import Annotated
from urllib.parse import urlsplit
from uuid import UUID

from fastapi import Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from nextstack.notion_values import safe_url

PARTS = ("title", "url", "authors", "year", "note")
# Where papers live. A link to a repository, a dataset or a site does not make a row a paper, unless the team says so.
PAPER_SITES = (
    "arxiv.org",
    "alphaxiv.org",
    "openreview.net",
    "aclanthology.org",
    "doi.org",
    "biorxiv.org",
    "medrxiv.org",
    "thecvf.com",
    "proceedings.mlr.press",
    "neurips.cc",
    "nips.cc",
    "jmlr.org",
    "ieeexplore.ieee.org",
    "dl.acm.org",
    "link.springer.com",
    "semanticscholar.org",
    "pubmed.ncbi.nlm.nih.gov",
    "pmc.ncbi.nlm.nih.gov",
    "ssrn.com",
    "isca-archive.org",
    "ojs.aaai.org",
    "ijcai.org",
)
PAPER_PATHS = re.compile(r"\.pdf/?$|/pdf/|/doi/|/articles?/s?\d|/science/article/|^/papers/\d{4}\.\d{4,5}", re.I)
REMEMBERED_SECONDS = 60  # a change made here is seen at once, this is for changes from outside
ColumnName = Annotated[str, Field(min_length=1, max_length=300, pattern=r"^[^\x00]+$")]


class Named(BaseModel):
    """A column that is not named here is found by the site. revision: the setup that was on the screen, 0 when there was none."""

    model_config = ConfigDict(extra="forbid")
    revision: Annotated[int, Field(strict=True, ge=0)]
    papers: StrictBool = True
    title: ColumnName | None = None
    url: ColumnName | None = None
    authors: ColumnName | None = None
    year: ColumnName | None = None
    note: ColumnName | None = None

    def save(self, db, team, table, names):
        """names: the columns that the table has now."""
        if gone := [name for part in PARTS if (name := getattr(self, part)) and name not in names]:
            raise HTTPException(422, f"The table has no column “{gone[0]}” any more. Refresh the page.")
        values = (self.papers, *(getattr(self, part) for part in PARTS))
        if self.revision:
            done = db.execute(
                """UPDATE notion_columns SET papers = %s, title = %s, url = %s, authors = %s, year = %s, note = %s, revision = revision + 1
                                 WHERE workspace_id = %s AND table_id = %s AND revision = %s""",
                (*values, team, table, self.revision),
            )
        else:
            done = db.execute(
                """INSERT INTO notion_columns (papers, title, url, authors, year, note, workspace_id, table_id)
                                 VALUES (%s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING""",
                (*values, team, table),
            )
        if not done.rowcount:
            raise HTTPException(409, "Someone else has just changed these columns")


class Setup(Named):
    """page: where the table of Notion lies."""

    page: UUID


def is_paper(url):
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    return any(host == site or host.endswith("." + site) for site in PAPER_SITES) or bool(
        PAPER_PATHS.search(parts.path)
    )


def is_direct_paper(url):
    parts = urlsplit(url)
    return (
        (parts.hostname or "").removeprefix("www.") in ("arxiv.org", "alphaxiv.org")
        or parts.path.lower().endswith(".pdf")
        or "/pdf/" in parts.path.lower()
    )


def row_head(text):
    """A title of several lines. Some tables keep a whole reference there: "Name: …", "Year: …", each on its own line.
    The labels can be any. The first one gives the title, the others become small fields of the row."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if len(lines) < 2:
        return None
    fields = []
    for line in lines:
        found = re.fullmatch(r"([^\W\d][^:/]{0,30}?)\s*:\s+(.+)", line)
        if found:
            fields.append([found[1], found[2]])
        elif fields:
            fields[-1][1] += " " + line
        else:
            break
    if len(fields) < 2:  # no labels: the first line is the title
        fields = [["", lines[0]], ["", " ".join(lines[1:])]]
    return {
        "title": fields[0][1],
        "fields": [{"name": name, "text": value, "url": safe_url(value)} for name, value in fields[1:]],
    }


def link_in(cell):
    """The link of a cell: of a word in it, or written as a text. Among several the first one that leads to a paper, whatever stands before it."""
    links = [part["url"] for part in cell["text"] if part.get("url")]
    links += filter(
        None,
        (
            safe_url(written_link(text))
            for text in re.findall(r"https?://[^\s<>\"]+", "".join(part["text"] for part in cell["text"]))
        ),
    )
    return next(filter(is_paper, links), next(iter(links), None))


def written_link(text):
    """An address in a sentence without the signs after it. A bracket belongs to it when its pair is inside."""
    while text and (
        text[-1] in ".,;:!?'\"" or text[-1] in ")]" and text.count(text[-1]) > text.count("(["[")]".index(text[-1])])
    ):
        text = text[:-1]
    return text


def told(row, columns, setup=None):
    """The row with what follows from its cells: head, a title of several lines; name, when another column gives it;
    paper, when it has a title and a link and can go to the library."""
    setup, row = setup or {}, {key: row[key] for key in ("id", "url", "cells")}
    texts = ["".join(part["text"] for part in cell["text"]).strip() for cell in row["cells"]]
    places = {column["name"]: index for index, column in enumerate(columns)}
    at = {part: places.get(setup.get(part)) for part in PARTS}  # None: not said, or there is no such column any more
    first = next((index for index, column in enumerate(columns) if column["type"] == "title"), None)
    lead = at["title"] if at["title"] is not None and texts[at["title"]] else first
    written = "" if lead is None else texts[lead]
    title, head = " ".join(written.split()), row_head(written)
    if head:
        row["head"], title = head, head["title"]
    if lead != first:
        row["name"] = title
    if at["url"] is not None:
        links = [link_in(row["cells"][at["url"]])]
    else:
        links = [safe_url(texts[index]) for index, column in enumerate(columns) if column["type"] == "url"]
        links = [
            url for url in links if url and not re.search(r"#library/\d+$", url)
        ]  # a link back to the site is not a paper
        links += [field["url"] for field in (head or {}).get("fields", ())]
    links = [url for url in links if url]
    if title and links and setup.get("papers", True):
        used = {at[part] for part in ("title", "authors", "year")}
        note = (
            texts[at["note"]]
            if at["note"] is not None
            else "\n".join(
                f"{column['name']}: {texts[index]}"
                for index, column in enumerate(columns)
                if column["type"] in ("rich_text", "select", "multi_select", "status")
                and texts[index]
                and index not in used
            )
        )
        year = at["year"] is not None and re.search(r"(?<!\d)(19|20)\d\d(?!\d)", texts[at["year"]])
        row["paper"] = {
            "title": title,
            "url": next(filter(is_direct_paper, links), links[0]),
            "notion_url": row["url"],
            "note": note[:2000],
            **(
                {"authors": " ".join(texts[at["authors"]].split())[:2000]}
                if at["authors"] is not None and texts[at["authors"]]
                else {}
            ),
            **({"year": int(year[0])} if year else {}),
        }
    return row


def arranged(blocks, setups):
    """The blocks with the tables as the team has explained them. What was read from Notion stays as it is."""
    if not setups:
        return blocks
    result = []
    for block in blocks:
        if block.get("tables") or block.get("children"):
            block = dict(block)
        if block.get("tables"):
            block["tables"] = [
                table
                if table["id"] not in setups
                else {
                    **table,
                    "setup": setups[table["id"]],
                    "rows": [told(row, table["columns"], setups[table["id"]]) for row in table["rows"]],
                }
                for table in block["tables"]
            ]
        if block.get("children"):
            block["children"] = arranged(block["children"], setups)
        result.append(block)
    return result


def setup_of(row):
    return {key: row[key] for key in ("revision", "papers", *PARTS)}


class Setups:
    def __init__(self):
        self.pool = None  # the database, once the site has started
        self.known = {}  # team -> when, setups
        self.lock = threading.Lock()

    def of(self, team):
        with self.lock:
            when, found = self.known.get(team, (0, None))
        if found is None or time.time() - when > REMEMBERED_SECONDS:
            if self.pool is None:
                return {}
            asked = time.time()
            with self.pool.connection() as db:
                rows = db.execute("SELECT * FROM notion_columns_of(%s)", (team,)).fetchall()
            found = {str(row["table_id"]): setup_of(row) for row in rows}
            with self.lock:
                if self.known.get(team, (0, None))[0] <= asked:
                    self.known[team] = (asked, found)
        return found

    def forget(self, team):
        with self.lock:
            self.known[team] = (time.time(), None)  # an answer that is on its way is older than this


def add_notion_columns(router, prefix, member, check_write_origin, store):
    from nextstack.notion import walk
    from nextstack.task_descriptions import scoped

    @router.put(prefix + "/tables/{table_id}/columns", status_code=204, dependencies=[Depends(check_write_origin)])
    def set_columns(request: Request, workspace_id: UUID, table_id: UUID, draft: Setup, user: str = Depends(member)):
        """Notion does not change, so a page that is only for reading will do."""
        blocks = store.read(workspace_id, draft.page)["blocks"]
        table = next((item for _, item in walk(blocks) if item["id"] == str(table_id) and "columns" in item), None)
        if table is None:
            raise HTTPException(404, "This table is no longer on the page. Refresh it.")
        try:
            with scoped(request.app.state.pool, workspace_id, user) as db:
                draft.save(db, workspace_id, table_id, [column["name"] for column in table["columns"]])
        finally:
            store.setups.forget(workspace_id)  # after a conflict too: the next reading shows what the other one has set
