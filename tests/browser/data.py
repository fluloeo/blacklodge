"""The invented team of the browser checks: people, papers, tasks and pages of Notion. Nothing here is real, and nothing needs the network."""

import json
import time
import urllib.parse
import urllib.request
from uuid import uuid4

from tests.notion_fake import FakeNotion, text

TEAM = "33333333-3333-4333-8333-333333333333"
PEOPLE = {
    "demo": ("Laura", "owner"),
    "donna": ("Donna", "admin"),
    "audrey": ("Audrey", "member"),
    "norma": ("Norma", "curator"),
}
HOUR, DAY = 3_600_000, 86_400_000

# Papers. A shelf has sentences in common, so the papers on it are close to each other on the map: tests/browser/stand.py makes
# the vector of an abstract from its words.
SHELVES = {
    "Looking": (
        "A visual model reads an image as a grid of patches and answers questions about it. We study which patches the answer rests on. "
        "The model is trained on pairs of images and captions, and nobody tells it where to look. We measure how often its attention falls "
        "on the object named in the question, and what happens to the answer when this object is hidden. ",
        [
            "Where a Visual Model Looks Before It Answers",
            "Hidden Objects and Confident Answers",
            "Fewer Patches for the Same Answer",
            "Pointing at the Object Named in the Question",
            "Visual Attention Is Not a Map of Reasons",
            "Reading Small Text in Large Images",
        ],
    ),
    "Memory": (
        "An agent works on a task that is longer than its context, so it writes notes and reads them before the next step. We compare what "
        "agents write down and what they forget. Notes about mistakes help more than a summary of every step. The agent repeats a failed "
        "step when the note about it comes too late, and long notes cost tokens without better results. ",
        [
            "What an Agent Should Write Down",
            "Notes About Mistakes",
            "Forgetting on Purpose in Long Tasks",
            "A Diary for Tools",
            "How Long Notes Hide Short Facts",
            "One Memory for Many Agents",
        ],
    ),
    "Judges": (
        "A strong model grades the answers of other models instead of people. We ask how far its grades can be trusted. The judge prefers "
        "long answers and the answer that it reads first. When two answers change places, the verdict changes too. We compare the judge with "
        "two people who grade the same answers apart, and we suggest how to correct the bias. ",
        [
            "The Judge Prefers the First Answer",
            "Long Answers and Kind Judges",
            "When Two People and a Model Disagree",
            "Grading Without a Reference",
            "Correcting the Bias of a Judge",
            "A Verdict With an Explanation",
        ],
    ),
    "Inside": (
        "We look inside a small language model and name the parts that take part in one behaviour. A circuit is a set of heads and layers "
        "that is enough for the behaviour when everything else is switched off. We replace activations of one run by those of another and see "
        "which edges matter. The same circuit appears again when training starts from another seed. ",
        [
            "A Circuit for Counting Letters",
            "Switching Off One Head at a Time",
            "The Same Circuit From Another Seed",
            "Edges That Matter and Edges That Do Not",
            "Naming Directions Inside a Layer",
        ],
    ),
}
OWN = "In this work the question is {}. We publish the {} runs and the code, so that the figures can be drawn again. "
REST = (
    "The first section says what is known, the second one describes the runs, and the third one shows where the method fails. Every run is "
    "repeated three times with another seed. We give the mean and the spread, and we count a difference only when it is larger than the "
    "spread. The tables hold the numbers of all runs, also of those that have not worked. What is missing here is a larger model: the "
    "budget was enough for the small one. A reader who wants to repeat the work needs one machine and about two days. "
)
LOOSE = "Letter to a New Member of the Team"  # a PDF in no section and without an abstract


def papers():
    """title, section, number on the invented arXiv or None, abstract"""
    found, number = [], 0
    for section, (common, titles) in SHELVES.items():
        for place, title in enumerate(titles):
            number += 1
            abstract = OWN.format(title.lower(), 100 + number) + common
            found.append(
                {
                    "title": title,
                    "section": section,
                    "arxiv_id": f"9901.{number:05}" if place % 2 == 0 else None,
                    "abstract": abstract,
                    "authors": ["Dale Cooper, Diane Evans", "Harry Truman", "Gordon Cole, Albert Rosenfield"][
                        number % 3
                    ],
                }
            )
    return found


def pdf(title, abstract="", pages=3):
    """A small but complete PDF: text that can be found and read, and a link from the first page to the last one."""

    def wrapped(words, width=88):
        line = ""
        for word in words.split():
            if len(line) + len(word) > width:
                yield line
                line = ""
            line += (" " if line else "") + word
        yield line

    texts = [[(20, title), (11, "Northlight Lab"), (11, "")]]
    if abstract:
        texts[0] += [(13, "Abstract"), *((11, line) for line in wrapped(abstract)), (11, "")]
    texts[0] += [(13, "1 Introduction"), *((11, line) for line in wrapped(REST)), (11, f"See page {pages}.")]
    texts += [
        [(13, f"{number} Section {number}"), *((11, line) for line in wrapped(REST * 3))]
        for number in range(2, pages + 1)
    ]
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        None,
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
    ]
    kids = []
    for number, lines in enumerate(texts):
        stream, y = ["BT"], 780
        for size, line in lines:
            safe = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            stream.append(f"/F1 {size} Tf 1 0 0 1 60 {y} Tm ({safe}) Tj")
            y -= round(size * 1.5)
        stream = "\n".join([*stream, "ET"])
        page = len(objects) + 1
        kids.append(f"{page} 0 R")
        last = f"{4 + 2 * (len(texts) - 1)} 0 R"
        link = (
            f" /Annots [<< /Type /Annot /Subtype /Link /Rect [60 {y + 14} 140 {y + 30}] /Border [0 0 0] /Dest [{last} /Fit] >>]"
            if not number
            else ""
        )
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 3 0 R >> >> /Contents {page + 1} 0 R{link} >>"
        )
        objects.append(f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream")
    objects[1] = f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {len(kids)} >>"
    body, places = "%PDF-1.4\n", []
    for number, item in enumerate(objects, 1):
        places.append(len(body))
        body += f"{number} 0 obj\n{item}\nendobj\n"
    table = "".join(f"{place:010} 00000 n \n" for place in places)
    return f"{body}xref\n0 {len(objects) + 1}\n0000000000 65535 f \n{table}trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{len(body)}\n%%EOF\n".encode(
        "latin-1"
    )


def paper_pdf(item):
    return pdf(item["title"], item["abstract"], 3 + len(item["title"]) % 4)


def show(title, *names):
    """A presentation on the player of the site: bars that grow, a slide for each name."""
    slides = "\n".join(
        f"""<script data-slide="{name.lower()}">
slide({{
  title: '{name}',
  sub: 'The bars grow one after another. The numbers are invented.',
  dur: 9,
  draw(t, v) {{
    const {{W, C, N, txt, box, ph}} = v, left = N ? 70 : 120;
    ['One attempt', 'Five attempts', 'Ten attempts'].forEach((label, i) => {{
      const a = ph(t, .3 + i * .5, 1.5 + i * .5), y = 40 + i * 56;
      txt(label, left - 10, y + 18, {{size: N ? 10 : 13, al: 'right', c: C.mut, a}});
      box(left, y, Math.max(2, (W - left - 40) * (.4 + .2 * i) * a), 26, {{r: 5, fill: i === 2 ? C.hi : C.soft}});
    }});
  }}
}});
</script>"""
        for name in names
    )
    return f"""<!DOCTYPE html>
<html lang="en">
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{title}</title>
<script src="/static/viz.js?v=2"></script></head>
<body>
{slides}
</body>
</html>
""".encode()


READING = """# Reading plan

Two papers a week. The formula that we return to: $\\hat a = \\arg\\max_a \\sum_i [a_i = a]$.

| Paper | Link | Why |
|---|---|---|
| Counting Votes of a Single Model | https://example.org/votes.pdf | Our baseline |
| Asking the Same Question Twice | https://example.org/twice.pdf | Shows where the vote does not help |

$$P_m = \\sum_{k=(m+1)/2}^{m} \\binom{m}{k}\\, p^{k} (1-p)^{m-k}$$
"""


def base(db):
    """What the site itself does not let anybody do: a team that is there already, and two meetings in the past."""
    db.execute("INSERT INTO workspaces (id, name) VALUES (%s, 'Northlight Lab')", (TEAM,))
    for key, (name, role) in PEOPLE.items():
        db.execute(
            "INSERT INTO memberships (workspace_id, user_id, role, active, name) VALUES (%s, %s, %s, true, %s)",
            (TEAM, key, role, name),
        )
    today = int(time.time() * 1000) // DAY * DAY
    for number, weeks in ((1, 2), (2, 1)):
        at = today - weeks * 7 * DAY + 14 * HOUR
        db.execute(
            "INSERT INTO meetings (workspace_id, legacy_id, scheduled_at, original_at, status, created_at, closed_at) VALUES (%s, %s, %s, %s, 'done', %s, %s)",
            (TEAM, number, at, at, at - 7 * DAY, at + HOUR),
        )


def fill(url):
    """The rest goes through the API, as a person would do it."""

    def call(method, path, body=None, kind="application/json", **headers):
        data = body if isinstance(body, bytes) else None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(
            f"{url}/api/v2/workspaces/{TEAM}{path}", method=method, data=data, headers={"Content-Type": kind, **headers}
        )
        with urllib.request.urlopen(request, timeout=30) as response:
            content = response.read()
        return json.loads(content) if content else None

    key = lambda: str(uuid4())
    groups = {name: call("POST", "/library/sections", {"name": name})["id"] for name in SHELVES}
    ids = {}
    for item in papers():
        group, title = groups[item["section"]], item["title"]
        if item["arxiv_id"]:  # its PDF is brought by the worker
            ids[title] = call(
                "POST", "/library/arxiv", {"request_id": key(), "arxiv_id": item["arxiv_id"], "group_id": group}
            )["id"]
        else:
            place = urllib.parse.urlencode({"request_id": key(), "filename": title + ".pdf", "group_id": group})
            ids[title] = call("POST", "/library/pdf?" + place, paper_pdf(item), "application/pdf")["id"]
            call("PATCH", f"/library/{ids[title]}", {"authors": item["authors"], "year": 2026})
    place = urllib.parse.urlencode({"request_id": key(), "filename": LOOSE + ".pdf"})
    ids[LOOSE] = call("POST", "/library/pdf?" + place, pdf(LOOSE), "application/pdf")["id"]
    call(
        "POST",
        "/library",
        {
            "request_id": key(),
            "title": "A Book That Is Only on Paper",
            "group_id": groups["Inside"],
            "source_url": "https://example.org/book",
        },
    )
    call("POST", "/library/md", {"request_id": key(), "text": READING, "group_id": None})

    first, second, third, fourth, *_, last = ids.values()
    call("PATCH", f"/library/{first}", {"note": "Our starting point, see $\\alpha$ in section 2."})
    call("PUT", f"/library/{second}/md", {"revision": 0, "text": "# Notes\n\nThe second figure is the main one."})
    for paper, title, names in (
        (third, "How it looks", ("Problem", "Method", "Result", "Limits")),
        (fourth, "Notes that help", ("Question", "Three ways", "Answer")),
    ):
        call(
            "POST",
            f"/library/{paper}/viz",
            show(title, *names),
            "text/html",
            **{
                "X-Visualization-Metadata": urllib.parse.quote(
                    json.dumps({"request_id": key(), "title": title, "note": ""})
                )
            },
        )
    call("POST", "/library/batch", {"ids": [first, second], "action": "mark", "status": "work"})
    call("POST", "/library/batch", {"ids": [last], "action": "mark", "status": "dropped"})
    call("POST", "/library/batch", {"ids": [first], "action": "mark", "needs_viz": True})

    def task(title, people, *, done=False, result="", linked=(), **place):
        made = key()
        call(
            "POST",
            "/tasks",
            {"id": made, "title": title, "assignee_ids": people, "done": done, "result": result, **place},
        )
        for paper in linked:
            call("PUT", f"/tasks/{made}/papers/{paper}", {})

    stage = lambda title, status, period: call(
        "POST", "/roadmap/stages", {"request_id": key(), "title": title, "status": status, "period": period, "note": ""}
    )["id"]
    question, runs, writing = (
        stage("Choose the question", "done", "September"),
        stage("Three experiments", "now", "November"),
        stage("Write the paper", "next", "February"),
    )
    task("Write one page about the question", ["demo"], stage_id=question, done=True)
    task("Collect 200 short questions", ["audrey"], stage_id=question, done=True)
    task("Compare three kinds of notes", ["donna"], stage_id=runs)
    task("Grade 100 answers", ["audrey", "donna"], stage_id=runs)
    task("Draw the main figure", ["demo"], stage_id=writing)
    task(
        "Repeat the vote on a small set",
        ["demo"],
        meeting_id=1,
        done=True,
        linked=[first],
        result="It works as before.",
    )
    task("Try two ways to keep notes", ["donna"], meeting_id=1)
    task("Count the price of an attempt", ["demo", "donna"], meeting_id=2, done=True)
    task("Find out why long runs stop", ["donna"], meeting_id=2)
    at = (int(time.time() * 1000) // DAY + 4) * DAY + 14 * HOUR
    meeting = call("POST", "/meetings", {"scheduled_at": at})["id"]
    task("Show the curve and say where it goes flat", ["demo"], meeting_id=meeting, linked=[first, second])
    task(
        "Bring one failed run and explain it",
        ["donna"],
        meeting_id=meeting,
        done=True,
        result="The note is written after the step, not before it.",
    )
    task("Read how others count failures", ["audrey"], meeting_id=meeting, linked=[third])


LONG = (
    "The same question is asked several times, and the most frequent answer wins. Random slips are gone, because they rarely repeat. "
    "When the model is wrong here, it is wrong in the same way each time, so more attempts do not help and only cost tokens. "
)
RUNS, PLAN, WIKI = ("b1d3c5e7-0001-4a00-8a00-00000000000" + end for end in "123")


class TeamNotion(FakeNotion):
    """Three pages: one that is made of parts, one with the plans of tasks, one with pages inside."""

    titles = {RUNS: "Experiments", PLAN: "Plans", WIKI: "Team wiki"}

    def __init__(self):
        super().__init__(rows=0, workspace="Northlight Lab")
        self.blocks, self.order, self.rows, self.sources = {}, {}, {}, {}
        words, title, number, kind = ({"type": name} for name in ("rich_text", "title", "number", "select"))
        self.put_table(
            RUNS,
            "Runs of the experiments",
            {"Run": title, "Method": kind, "Right answers": number, "What came out of it": words},
            [
                ("One attempt", {"name": "vote"}, 61, text(LONG * 3)),
                ("Five attempts", {"name": "vote"}, 70, text(LONG * 2)),
                ("Notes after every step", {"name": "notes"}, 64, text("Cheap, but numbers get lost.")),
                ("Only mistakes", {"name": "notes"}, 68, text(LONG * 4)),
            ],
        )
        self.put_table(
            RUNS,
            "Sources",
            {"Paper": title, "Link": {"type": "url"}, "Year": number, "Why": words, "Read": {"type": "checkbox"}},
            [
                (
                    "Counting Votes of a Single Model",
                    "https://example.org/votes.pdf",
                    2025,
                    text("Our baseline."),
                    True,
                ),
                (
                    "Asking the Same Question Twice",
                    "https://example.org/twice.pdf",
                    2026,
                    text("Shows where the vote does not help."),
                    False,
                ),
            ],
        )
        self.put_table(
            RUNS, "Sets of questions", {"Name": title, "Size": number}, [("Short questions", 200), ("Long tasks", 40)]
        )
        self.inner(
            RUNS, "How it is set up", ["One machine and two days are enough.", "Every run is repeated three times."]
        )

        self.add(PLAN, "paragraph", {"rich_text": text("One heading is one task: open it to see the details.")})
        for name, lines in (
            ("1. Vote: how many attempts are enough", ("Take 200 questions.", "Draw the curve.")),
            ("2. Notes: what an agent should write down", ("Compare three ways.",)),
            ("3. Judge: can a model grade another model", ("Two people grade first.",)),
        ):
            heading = self.add(PLAN, "heading_2", {"rich_text": text(name), "is_toggleable": True})
            for line in lines:
                self.add(heading, "bulleted_list_item", {"rich_text": text(line)})
        self.add(PLAN, "equation", {"expression": r"\hat a = \arg\max_a \sum_i [a_i = a]"})
        table = self.add(PLAN, "table", {"has_column_header": True})
        for cells in (("Pair", "Agreement"), ("person and person", "81 of 100"), ("person and judge", "85 of 100")):
            self.add(table, "table_row", {"cells": [text(cell) for cell in cells]})

        self.add(WIKI, "paragraph", {"rich_text": text("What everybody has to know.")})
        self.inner(
            WIKI, "How we work", ["We meet once a week.", "A result is written down, even when nothing has worked."]
        )
        self.inner(WIKI, "First week", ["Read three papers.", "Take one small task."])

    def put_table(self, holder, title, columns, rows):
        database, source = str(uuid4()), str(uuid4())
        self.add(holder, "child_database", {"title": title}, database)
        self.sources[source] = {"database": database, "title": title, "properties": columns}
        for row in rows:
            self.add_row(
                source,
                {
                    name: text(value) if column["type"] == "title" else value
                    for (name, column), value in zip(columns.items(), row, strict=True)
                },
            )

    def inner(self, holder, title, lines):
        page = self.add(holder, "child_page", {"title": title})
        for line in lines:
            self.add(page, "paragraph", {"rich_text": text(line)}, parent="page_id")
