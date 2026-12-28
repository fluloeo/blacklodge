"""Tables of Markdown documents: their rows with links are papers that can go to the library, as the rows of Notion tables are."""

import json
import re
from collections import Counter
from uuid import UUID, uuid5

from fastapi import Depends, HTTPException
from psycopg import Connection

from nextstack.library import require_row
from nextstack.library_edits import link as web_link
from nextstack.library_text import norm_title, norm_url
from nextstack.notion_columns import Named, is_paper, setup_of, told, written_link
from nextstack.paper_sources import arxiv_id_from

SPACE = UUID("6f1c2f1e-5d0b-4f0a-9a57-0d5b6f3e6b11")
MOST_ROWS = 5000  # of one table; a document of usual rows has no more
DASHES = re.compile(r"\s*\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?\s*")
LINK = re.compile(
    r"!?\[((?:[^\[\]]|\[[^\]]*\])*)\]\(\s*<?([^\s()<>]+(?:\([^\s()]*\)[^\s()<>]*)*)>?(?:\s+[\"'(][^)]*[\"')])?\s*\)|<?(https?://[^\s<>|]+)>?",
    re.I,
)
ARXIV = re.compile(r"\s*(?:arxiv:\s*)?(\d{4}\.\d{4,5})(v\d+)?\s*", re.I)
NAMES = {"authors": re.compile(r"автор|author", re.I), "year": re.compile(r"\bгод\b|\byear\b|\bдата\b|\bdate\b", re.I)}


def split(line):
    cells = re.split(r"(?<!\\)\|", line.strip())
    if cells and not cells[0].strip():
        cells = cells[1:]
    if cells and not cells[-1].strip():
        cells = cells[:-1]
    return [cell.strip().replace("\\|", "|") for cell in cells]


def safe(url):
    try:
        return web_link(url) or None
    except ValueError:
        return None


def words(text):
    """The text without the signs of Markdown."""
    text = re.sub(r"<br\s*/?>", " ", text, flags=re.I)
    text = re.sub(r"(\*\*|__|~~|`)(.+?)\1", r"\2", text)
    return re.sub(r"(?<![\w*])([*_])(?=\S)(.+?)(?<=\S)\1(?![\w*])", r"\2", text)


def cell(text):
    parts, end = [], 0
    for found in LINK.finditer(text):
        if found.start() > end:
            parts.append({"text": words(text[end : found.start()]), "url": None})
        url = found[2] or written_link(found[3])
        parts.append(
            {"text": words(found[1]) if found[2] else found[3], "url": None if found[0].startswith("!") else safe(url)}
        )
        end = found.end()
    parts.append({"text": words(text[end:]), "url": None})
    number = ARXIV.fullmatch(text)
    if number:  # an arXiv number written without a link
        parts = [{"text": text.strip(), "url": f"https://arxiv.org/abs/{number[1]}"}]
    return {"text": [part for part in parts if part["text"] or part["url"]]}


def raw_tables(text):
    """Header, rows and the heading above, for every table outside code. A table begins with its header and a line of dashes."""
    lines, heading, fence, index = text.replace("\r\n", "\n").replace("\r", "\n").split("\n"), "", None, 0
    while index < len(lines):
        line = lines[index]
        mark = re.match(r"[\s>]*(`{3,}|~{3,})", line)
        if mark and (fence is None or mark[1].startswith(fence)):
            fence = mark[1] if fence is None else None
        elif fence is None:
            if found := re.match(r"\s{0,3}#{1,6}\s+(.+?)\s*#*\s*$", line):
                heading = " ".join("".join(part["text"] for part in cell(found[1])["text"]).split())
            elif (
                "|" in line
                and index + 1 < len(lines)
                and "-" in lines[index + 1]
                and DASHES.fullmatch(lines[index + 1])
                and len(split(line)) == len(split(lines[index + 1]))
            ):
                header, rows, index = split(line), [], index + 2
                while (
                    index < len(lines)
                    and lines[index].strip()
                    and not re.match(r"\s{0,3}(#{1,6}\s|>|`{3}|~{3})", lines[index])
                ):
                    rows.append((split(lines[index]) + [""] * len(header))[: len(header)])
                    index += 1
                yield header, rows, heading
                continue
        index += 1


def said(part):
    return "".join(piece["text"] for piece in part["text"]).strip()


def guessed(names, rows):
    """Which column is what: the first one with words is the title, the one with most links to papers is the link."""

    def share(index, test):
        filled = [row[index] for row in rows if said(row[index])]
        return len(filled) and sum(map(bool, map(test, filled))) / len(filled)

    def named(part):
        return re.search(r"[^\W\d_]", said(part)) and not re.fullmatch(r"https?://\S+", said(part))

    links = [
        (
            sum(any(piece["url"] and is_paper(piece["url"]) for piece in row[index]["text"]) for row in rows),
            sum(any(piece["url"] for piece in row[index]["text"]) for row in rows),
            -index,
        )
        for index in range(len(names))
    ]
    best = max(links, default=(0, 0, 0))
    title = next((index for index in range(len(names)) if share(index, named) > 0.5), 0)
    found = {
        part: next((name for index, name in enumerate(names) if test.search(name) and index != title), None)
        for part, test in NAMES.items()
    }
    return {"title": names[title], "url": names[-best[2]] if best[1] else None, "note": None, **found}


def document_tables(place, text, setups):
    """place: the team and the paper. A table is known by the heading above it and its header, so the setup stays when rows change
    or the section moves. The second such table in a section is another one."""
    result, met = [], Counter()
    for header, raw, heading in raw_tables(text):
        names = []
        for index, name in enumerate(header):
            name = " ".join(said(cell(name)).split())[:290] or f"Column {index + 1}"
            names.append(name if name not in names else f"{name} ({index + 1})")
        rows = [[cell(value) for value in row] for row in raw[:MOST_ROWS]]
        same = (heading, *names)
        met[same] += 1
        key = str(uuid5(SPACE, json.dumps([*map(str, place), met[same], *same], ensure_ascii=False)))
        guess, setup = guessed(names, rows), setups.get(key)
        known = {
            **guess,
            "papers": True,
            **{part: value for part, value in (setup or {}).items() if part == "papers" or value in names},
        }
        counted = {
            name
            for index, name in enumerate(names)
            if not index and rows and all(re.fullmatch(r"\d*", said(row[0])) for row in rows)
        }  # 1, 2, 3…
        columns = [
            {
                "name": name,
                "type": "title"
                if name == guess["title"]
                else "url"
                if name == known["url"]
                else "number"
                if name in counted
                else "rich_text",
            }
            for name in names
        ]
        table = {
            "id": key,
            "title": heading,
            "columns": columns,
            "guess": guess,
            "setup": setup,
            "links": bool(guess["url"]),
            "rows": [],
            "width": len(names),
            "height": len(raw),
        }
        for cells in rows:
            where = known["url"]
            if not (setup or {}).get("url"):  # not said: any link of the row will do, the best column first
                # Until the team has said that the rows are papers, only a link to a paper counts.
                urls = [
                    (names[index], piece["url"])
                    for index, part in enumerate(cells)
                    for piece in part["text"]
                    if piece["url"]
                ]
                linked = [name for name, url in urls if is_paper(url)] or [name for name, _ in urls if setup]
                where = where if where in linked else next(iter(linked), None)
            row = told(
                {"id": None, "url": None, "cells": cells},
                columns,
                {**known, "url": where} if where else {**known, "papers": False},
            )
            table["rows"].append({"cells": [said(part) for part in cells], "paper": row.get("paper")})
        result.append(table)
    return result


def add_library_tables(router, team_connection, check_write_origin, forget):
    base = "/workspaces/{workspace_id}/library/{paper_id}/md/tables"

    def read(db, workspace_id, paper_id):
        document = require_row(
            db,
            "SELECT body, revision FROM library_markdown WHERE workspace_id = %s AND paper_id = %s AND current",
            (workspace_id, paper_id),
        )
        setups = {
            str(row["table_id"]): setup_of(row)
            for row in db.execute("SELECT * FROM notion_columns WHERE workspace_id = %s", (workspace_id,)).fetchall()
        }
        return document["revision"], document_tables((workspace_id, paper_id), document["body"], setups)

    @router.get(base)
    def tables(workspace_id: UUID, paper_id: int, db: Connection = Depends(team_connection)):
        """revision: the text that was read. Only the rows that are papers are listed."""
        revision, found = read(db, workspace_id, paper_id)
        links, numbers, titles = {}, {}, {}  # the same rules as when a paper is added
        for row in db.execute(
            """SELECT id, title, metadata->>'source_url' AS url, metadata->>'arxiv_id' AS arxiv FROM library_papers
                                 WHERE workspace_id = %s ORDER BY id""",
            (workspace_id,),
        ):
            for known, key in (
                (links, norm_url(row["url"])),
                (numbers, row["arxiv"]),
                (titles, norm_title(row["title"])),
            ):
                if key:
                    known.setdefault(key, row["id"])
        for table in found:
            table["read"] = len(table["rows"])
            table["rows"] = [{"paper": row["paper"]} for row in table["rows"] if row["paper"]]
            for row in table["rows"]:
                paper = row["paper"]
                paper.pop("notion_url")
                row["in_library"] = (
                    numbers.get(arxiv_id_from(paper["url"]))
                    or links.get(norm_url(paper["url"]))
                    or titles.get(norm_title(paper["title"]))
                )
        return {"revision": revision, "tables": found}

    @router.put(base + "/{table_id}/columns", status_code=204, dependencies=[Depends(check_write_origin)])
    def set_columns(
        workspace_id: UUID, paper_id: int, table_id: UUID, draft: Named, db: Connection = Depends(team_connection)
    ):
        """The document does not change."""
        table = next((table for table in read(db, workspace_id, paper_id)[1] if table["id"] == str(table_id)), None)
        if table is None:
            raise HTTPException(404, "This table is no longer in the document. Refresh the page.")
        draft.save(db, workspace_id, table_id, [column["name"] for column in table["columns"]])
        forget(workspace_id)
