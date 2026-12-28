"""Notion request contract and workspace permissions without external network calls."""

import json
import os
import time
import unittest
from unittest.mock import patch
from uuid import UUID, uuid4

from tests.notion_fake import DATA_SOURCE, DATABASE, PAGE, SECRET_PAGE, FakeNotion, text

TEAM = "11111111-1111-4111-8111-111111111111"
OTHER = "22222222-2222-4222-8222-222222222222"


def fixture_env():
    return {
        "BLACKLODGE_NOTION_WORKSPACES": json.dumps(
            {TEAM: {"token_env": "BLACKLODGE_TEST_NOTION_TOKEN", "pages": {PAGE: "Research notebook"}}}
        ),
        "BLACKLODGE_TEST_NOTION_TOKEN": "synthetic-notion-token",
    }


@unittest.skipUnless(os.environ.get("BLACKLODGE_TEST_ADMIN_URL"), "requires dedicated PostgreSQL")
class NotionRoutesTest(unittest.TestCase):
    def setUp(self):
        from fastapi import HTTPException, Request
        from fastapi.testclient import TestClient

        from nextstack.api import Identity, create_app

        def identity(request: Request):
            actor = request.headers.get("X-Test-User")
            if not actor:
                raise HTTPException(401)
            return Identity(id=actor, name=actor)

        self.enterContext(patch.dict(os.environ, fixture_env()))

        def use(fake):
            """Start the site with this Notion and without a copy of its pages."""
            self.notion = fake
            self.client = self.enterContext(TestClient(create_app(identity, notion_transport=fake.send)))

        self.use = use
        use(FakeNotion())
        self.base = f"/api/v2/workspaces/{TEAM}/notion"
        self.page = self.base + "/pages/" + PAGE
        self.owner = {"X-Test-User": "demo"}
        self.member = {"X-Test-User": "visual-only"}

    def test_reference_written_in_the_title_is_taken_apart(self):
        from nextstack.notion import table_row
        from nextstack.notion_columns import row_head

        written = "Название: Attention\nGrounded\nГод: 2025\nАвторы: A. One, B. Two\nЖурнал: arXiv\nСсылка: https://arxiv.org/abs/2501.12948"
        link = "https://arxiv.org/abs/2501.12948"
        head = row_head(written)
        self.assertEqual(head["title"], "Attention Grounded")
        self.assertEqual(
            [(field["name"], field["text"], field["url"]) for field in head["fields"]],
            [
                ("Год", "2025", None),
                ("Авторы", "A. One, B. Two", None),
                ("Журнал", "arXiv", None),
                ("Ссылка", link, link),
            ],
        )
        row = table_row(
            {"id": str(uuid4()), "properties": {"Name": {"type": "title", "title": text(written)}}},
            [{"name": "Name", "type": "title"}],
        )
        self.assertEqual((row["head"], row["paper"]["title"], row["paper"]["url"]), (head, "Attention Grounded", link))
        # Other labels, and no labels at all.
        self.assertEqual(
            row_head("Dataset: COCO\nSplit: val 2017")["fields"], [{"name": "Split", "text": "val 2017", "url": None}]
        )
        self.assertEqual(
            row_head("COCO\nval split\n5000 images"),
            {"title": "COCO", "fields": [{"name": "", "text": "val split 5000 images", "url": None}]},
        )
        self.assertIsNone(row_head("Paper: X\nLink: javascript:alert(1)")["fields"][0]["url"])
        for ordinary in ("Attention: a survey", "https://arxiv.org/abs/2501.12948", "", "\nCOCO\n"):
            self.assertIsNone(row_head(ordinary), ordinary)

    def test_read_preserves_rich_content_and_database_rows(self):
        response = self.client.get(self.page, headers=self.member)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["cache-control"], "private, no-store")
        self.assertNotIn("synthetic-notion-token", response.text)
        blocks = {}
        for row in response.json()["blocks"]:
            blocks.setdefault(row["type"], row)
        self.assertEqual(blocks["paragraph"]["text"][0]["marks"], ["bold"])
        self.assertEqual(blocks["toggle"]["children"][0]["text"][0]["text"], "Three repeated runs")
        self.assertEqual(blocks["table"]["children"][1]["cells"][1][0]["text"], "50 ms")
        self.assertEqual(blocks["child_database"]["tables"][0]["rows"][0]["cells"][1]["text"][0]["text"], "0")
        self.assertEqual(blocks["bookmark"]["url"], "https://example.org/study")
        self.assertTrue(blocks["to_do"]["checked"])

    def test_allowlist_roles_and_both_table_types(self):
        draft = {"kind": "simple", "rows": 3, "columns": 2, "header": True}
        self.assertEqual(self.client.get(self.page).status_code, 401)
        for unknown in (str(uuid4()), SECRET_PAGE):
            self.assertEqual(self.client.get(self.base + "/pages/" + unknown, headers=self.owner).status_code, 404)
        self.assertEqual({method for _, method, _ in self.notion.calls}, {"GET"})
        self.notion.calls.clear()
        other = self.page.replace(TEAM, OTHER)
        self.assertEqual(self.client.get(other, headers=self.owner).status_code, 404)
        self.assertEqual(self.client.get(other, headers=self.member).status_code, 404)
        self.assertEqual(
            self.client.post(self.page + "/tables", headers=self.owner, json=dict(draft, columns=11)).status_code, 422
        )
        self.assertEqual(
            self.client.post(
                self.page + "/tables",
                headers=self.owner,
                json={"kind": "database", "title": "Results", "columns": ["Name"]},
            ).status_code,
            422,
        )
        self.assertEqual(self.notion.calls, [])
        self.assertEqual(self.client.post(self.page + "/tables", headers=self.member, json=draft).status_code, 201)
        _, method, body = self.notion.calls[-1]
        self.assertEqual(method, "PATCH")
        table = body["children"][0]["table"]
        self.assertEqual([len(r["table_row"]["cells"]) for r in table["children"]], [2, 2, 2])
        self.assertEqual(
            self.client.post(
                self.page + "/tables",
                headers=self.owner,
                json={"kind": "database", "title": "Results", "columns": ["Result"]},
            ).status_code,
            201,
        )
        _, method, body = self.notion.calls[-1]
        self.assertEqual(method, "POST")
        self.assertEqual(body["parent"]["page_id"], str(UUID(PAGE)))
        self.assertEqual(
            body["initial_data_source"]["properties"], {"Name": {"title": {}}, "Result": {"rich_text": {}}}
        )

    def request(self, method, path, body=None, user=None, status=200):
        response = self.client.request(method, self.page + path, headers=user or self.member, json=body)
        self.assertEqual(response.status_code, status, response.text)
        return response.json() if response.content else None

    def blocks(self, fresh=False):
        return self.request("GET", "?fresh=true" if fresh else "")["blocks"]

    def find(self, key):
        from nextstack.notion import walk

        return next((item for _, item in walk(self.blocks()) if item["id"] == key), None)

    def test_member_edits_text_and_checkbox(self):
        fake, path = self.notion, "/blocks/" + self.notion.paragraph
        before = self.find(fake.paragraph)
        self.assertEqual(before["edit"], "**Notes and measurements**")
        node = self.request("PATCH", path, {"base": before["edit"], "text": "Now *new* with $x^2$"})["block"]
        self.assertEqual([part["marks"] for part in node["text"]], [[], ["italic"], [], ["math"]])
        reads = len(fake.calls)
        self.assertEqual(self.find(fake.paragraph)["edit"], "Now *new* with $x^2$")
        self.assertEqual(len(fake.calls), reads)  # the copy already has the edit
        # The same request again, after a lost answer, is not a conflict and writes nothing.
        self.request("PATCH", path, {"base": before["edit"], "text": "Now *new* with $x^2$"})
        self.assertEqual(sum(method == "PATCH" for _, method, _ in fake.calls), 1)
        stale = self.request("PATCH", path, {"base": before["edit"], "text": "Mine"}, status=409)["detail"]
        self.assertEqual(stale["current"], "Now *new* with $x^2$")
        self.assertFalse(self.request("PATCH", "/blocks/" + fake.todo, {"checked": False})["block"]["checked"])
        self.assertEqual(
            self.request("PATCH", "/blocks/" + fake.nested, {"base": "Three repeated runs", "text": "Four"})["block"][
                "edit"
            ],
            "Four",
        )
        self.assertEqual(len(self.find(fake.toggle)["children"]), 1)
        self.request("PATCH", "/blocks/" + fake.colored, {"text": "Plain"}, status=400)
        self.request("PATCH", path, {"checked": True}, status=400)
        self.request("PATCH", path, {}, status=422)
        self.request("PATCH", path, {"text": "a" * 20001}, status=422)

    def test_blocks_are_added_deleted_and_restored(self):
        fake = self.notion
        first = self.blocks()[0]["id"]
        made = self.request("POST", "/blocks", {"kind": "to_do", "text": "Check **this**", "after": first}, status=201)[
            "block"
        ]
        self.assertEqual([block["id"] for block in self.blocks()][:2], [first, made["id"]])
        self.assertEqual(self.blocks(fresh=True)[1]["edit"], "Check **this**")
        nested = self.request("POST", "/blocks", {"after": fake.nested}, status=201)["block"]
        self.assertEqual(self.find(fake.toggle)["children"][1]["id"], nested["id"])
        last = self.request("POST", "/blocks", {"text": "The end"}, status=201)["block"]
        self.assertEqual(self.blocks()[-1]["id"], last["id"])
        for _ in range(2):  # a repeated deletion is not an error
            self.request("DELETE", "/blocks/" + made["id"], {}, status=204)
        self.assertIsNone(self.find(made["id"]))
        self.request("PATCH", "/blocks/" + made["id"], {"text": "Late"}, status=404)
        self.request("POST", f"/blocks/{made['id']}/restore", {}, status=204)
        self.assertEqual(self.find(made["id"])["edit"], "Check **this**")
        self.request("DELETE", "/blocks/" + DATABASE, {}, status=400)  # a table of records is left to Notion
        self.request("DELETE", "/blocks/" + fake.table, {}, status=204)

    def test_a_block_that_folds_goes_with_what_is_inside_and_comes_back(self):
        fake = self.notion
        path = "/blocks/" + fake.toggle
        self.assertEqual(
            self.request("PATCH", path, {"text": "Another title", "base": "Protocol"})["block"]["edit"], "Another title"
        )
        self.assertEqual(self.find(fake.toggle)["children"][0]["id"], fake.nested)
        self.request("DELETE", path, {}, status=204)
        self.assertEqual((self.find(fake.toggle), self.find(fake.nested)), (None, None))
        self.request("POST", path + "/restore", {}, status=204)
        self.assertEqual([block["id"] for block in self.find(fake.toggle)["children"]], [fake.nested])
        fake.blocks[fake.toggle]["type"] = "divider"  # no text of its own, but it can be deleted
        self.request("DELETE", path, {}, status=204)

    def test_a_cell_of_a_simple_table(self):
        fake = self.notion
        row = self.find(fake.table)["children"][1]
        path = f"/blocks/{row['id']}/cells/"
        self.assertEqual(row["edits"], ["Baseline", "50 ms"])
        saved = self.request("PATCH", path + "1", {"base": "50 ms", "text": "**48** ms"})["block"]
        self.assertEqual((saved["edits"], saved["cells"][1][0]["marks"]), (["Baseline", "**48** ms"], ["bold"]))
        self.assertEqual(self.find(row["id"])["edits"], ["Baseline", "**48** ms"])
        writes = lambda: sum(method == "PATCH" for _, method, _ in fake.calls)
        before = writes()
        self.request("PATCH", path + "1", {"base": "50 ms", "text": "**48** ms"})  # the same request again
        self.assertEqual(writes(), before)
        self.assertEqual(
            self.request("PATCH", path + "1", {"base": "50 ms", "text": "1"}, status=409)["detail"]["current"],
            "**48** ms",
        )
        self.request("PATCH", path + "2", {"text": "x"}, status=404)
        self.request("PATCH", f"/blocks/{fake.paragraph}/cells/0", {"text": "x"}, status=404)
        # A mention cannot be written back, so the whole row is left to Notion.
        fake.blocks[row["id"]]["table_row"]["cells"][0] = [
            {"type": "mention", "mention": {"type": "user"}, "plain_text": "@Ann", "annotations": {}}
        ]
        self.request("PATCH", path + "1", {"text": "x"}, status=400)

    def test_an_edit_of_one_word_leaves_links_and_marks_as_they_were(self):
        """Notion names its own pages without the site, and an address may have brackets or a space inside."""
        fake, path = self.notion, "/blocks/" + self.notion.nested

        def part(words, link=None, **marks):
            return {
                "type": "text",
                "plain_text": words,
                "text": {"content": words, "link": link and {"url": link}},
                "href": link,
                "annotations": marks,
            }

        wiki, plan = "https://en.wikipedia.org/wiki/Foo_(bar)", "/0123456789abcdef0123456789abcdef"
        whole, odd = "https://www.notion.so" + plan, "https://example.org/a b)"
        words = [
            part("See ", italic=True),
            part("Foo", wiki, italic=True, bold=True),
            part(" and ", italic=True),
            part("the", italic=True, bold=True),
            part(" ", italic=True),
            part("pl]an", plan, code=True),
            part(", "),
            part("odd", odd),
            part(" old"),
        ]
        fake.blocks[fake.nested]["paragraph"]["rich_text"] = words
        before = self.find(fake.nested)["edit"]
        node = self.request("PATCH", path, {"base": before, "text": before.replace(" old", " new")})["block"]
        looks = lambda parts: [
            (
                item["plain_text"],
                whole if item["href"] == plan else item["href"],
                {mark for mark, on in item["annotations"].items() if on},
            )
            for item in ({"annotations": {}, **part} for part in parts)
        ]
        saved = looks(fake.blocks[fake.nested]["paragraph"]["rich_text"])
        self.assertEqual(saved, [*looks(words[:-1]), (" new", None, set())])
        self.assertEqual([item["url"] for item in node["text"] if item["url"]], [wiki, whole, odd])
        # What the markup cannot say is edited in Notion.
        fake.blocks[fake.nested]["paragraph"]["rich_text"] = [part("call", "tel:+100")]
        self.request("PATCH", path, {"text": "x"}, status=400)

    def test_a_task_is_linked_with_its_description(self):
        fake, team = self.notion, self.base.removesuffix("/notion")
        call = lambda method, path, body=None, user=None, status=200: self.call_team(
            team, method, path, body, user, status
        )
        task = call("GET", "/tasks")[0]
        path = f"/tasks/{task['id']}/descriptions/"
        writes = lambda: [method for _, method, _ in fake.calls if method in ("PATCH", "DELETE")]
        self.assertEqual(writes(), [])
        lines = call("GET", "/notion/outline")["pages"][0]["lines"]
        self.assertEqual(
            [item["title"] for item in lines],
            ["Experiment log", "Notes and measurements", "Save the report", "Protocol"],
        )
        place = {"page_id": PAGE}
        for _ in range(2):
            call("PUT", path + fake.toggle, place, status=204)
        call("PUT", path + str(uuid4()), place, status=404)
        call("PUT", path + fake.toggle, {"page_id": SECRET_PAGE}, status=404)
        call("PUT", f"/tasks/{uuid4()}/descriptions/{fake.toggle}", place, status=404)
        found = next(item for item in call("GET", "/tasks") if item["id"] == task["id"])["descriptions"]
        self.assertEqual([(item["block_id"], item["title"]) for item in found], [(fake.toggle, "Protocol")])
        described = self.request("GET", "/tasks")
        self.assertEqual(
            [(link["block_id"], link["id"], link["title"]) for link in described["links"]],
            [(fake.toggle, task["id"], task["title"])],
        )
        self.assertEqual(described["lines"], [item["id"] for item in lines])
        # A new name in Notion comes to the task as soon as the page is opened.
        self.request("PATCH", "/blocks/" + fake.toggle, {"text": "New protocol"})
        self.request("GET", "/tasks")
        self.assertEqual(
            next(item for item in call("GET", "/tasks") if item["id"] == task["id"])["descriptions"][0]["title"],
            "New protocol",
        )
        other = self.page.replace(TEAM, OTHER)
        self.assertEqual(self.client.get(other + "/tasks", headers=self.member).status_code, 404)
        call("DELETE", path + fake.toggle, {}, status=204)
        self.assertEqual(self.request("GET", "/tasks")["links"], [])
        self.assertEqual(writes(), ["PATCH"])  # only the new name went to Notion

    def test_a_task_is_taken_once_however_many_people_press(self):
        from concurrent.futures import ThreadPoolExecutor

        import psycopg

        fake, team = self.notion, self.base.removesuffix("/notion")
        call = lambda method, path, body=None, user=None, status=200: self.call_team(
            team, method, path, body, user, status
        )
        people = [person["id"] for person in call("GET", "/task-assignees")]
        self.assertGreaterEqual(len(people), 2)
        path = f"/notion/lines/{fake.toggle}/task"
        call("POST", path, {"page_id": PAGE, "person": people[0]}, status=409)  # no next meeting yet
        meeting = call("POST", "/meetings", {"scheduled_at": int(time.time() + 86400) * 1000}, status=201)["id"]

        def clean():
            with psycopg.connect(os.environ["BLACKLODGE_TEST_ADMIN_URL"]) as db:
                db.execute("DELETE FROM tasks WHERE workspace_id = %s AND meeting_id = %s", (TEAM, meeting))
                db.execute("DELETE FROM roadmap_stages WHERE workspace_id = %s AND meeting_id = %s", (TEAM, meeting))
                db.execute("DELETE FROM meetings WHERE workspace_id = %s AND legacy_id = %s", (TEAM, meeting))

        self.addCleanup(clean)
        take = lambda person, status=200: call("POST", path, {"page_id": PAGE, "person": person}, status=status)
        linked = lambda: [
            task
            for task in call("GET", "/tasks")
            if any(item["block_id"] == fake.toggle for item in task["descriptions"])
        ]
        points = lambda task: [
            item for stage in call("GET", "/roadmap") for item in stage["items"] if item["task_id"] == task
        ]
        execute = psycopg.Connection.execute

        def broken(connection, statement, *rest, **options):
            if "INSERT INTO task_descriptions" in str(statement):
                raise RuntimeError("the connection is lost")
            return execute(connection, statement, *rest, **options)

        # The link fails after the task is made: nothing is left of it.
        with patch.object(psycopg.Connection, "execute", broken):
            with self.assertRaises(RuntimeError):
                take(people[0])
        self.assertEqual(linked(), [])
        self.assertFalse([task for task in call("GET", "/tasks") if task["title"] == "Protocol"])
        # Two windows and a repeated request at the same moment.
        with ThreadPoolExecutor(4) as pool:
            made = {answer["id"] for answer in pool.map(take, [people[0], people[1], people[0], people[1]])}
        self.assertEqual(len(made), 1)
        (task,) = linked()
        self.assertEqual((task["id"], task["title"]), (made.pop(), "Protocol"))
        self.assertEqual({task["assignee_user_id"], *(helper["id"] for helper in task["helpers"])}, set(people[:2]))
        self.assertEqual(len(points(task["id"])), 1)
        take("nobody", status=409)
        call("POST", path, {"page_id": SECRET_PAGE, "person": people[0]}, status=404)
        call("POST", f"/notion/lines/{uuid4()}/task", {"page_id": PAGE, "person": people[0]}, status=404)
        # By hand one description can still belong to several tasks.
        other = next(item for item in call("GET", "/tasks") if item["id"] != task["id"])
        call("PUT", f"/tasks/{other['id']}/descriptions/{fake.toggle}", {"page_id": PAGE}, status=204)
        self.assertEqual(len(linked()), 2)
        call("DELETE", f"/tasks/{other['id']}/descriptions/{fake.toggle}", {}, status=204)
        self.assertEqual({method for path, method, _ in fake.calls if "query" not in path}, {"GET"})

    def test_a_team_chooses_where_its_tasks_are(self):
        fake, team = self.notion, self.base.removesuffix("/notion")
        call = lambda method, path, body=None, user=None, status=200: self.call_team(
            team, method, path, body, user, status
        )
        self.assertEqual(call("GET", "/notion/task-source"), {"source": None, "lines": [], "partial": False})
        choices = call("GET", "/notion/task-source/choices")
        self.assertEqual(
            [(item["title"], item["table"]) for item in choices][1:],
            [("Reading list", True), ("Private drafts", False)],
        )
        source = lambda **place: call("PUT", "/notion/task-source", place, status=204)
        source(page_id=choices[0]["page_id"])
        lines = [item["title"] for item in call("GET", "/notion/task-source")["lines"]]
        self.assertEqual(
            lines,
            [
                "Experiment log",
                "Notes and measurements",
                "Save the report",
                "Protocol",
                "Baseline",
                "Vision Transformers",
            ],
        )
        source(page_id=PAGE, block_id=choices[1]["block_id"])  # only the table
        listed = call("GET", "/notion/task-source")
        self.assertEqual(
            (listed["source"]["title"], [item["title"] for item in listed["lines"]]),
            ("Reading list", ["Vision Transformers"]),
        )
        self.assertEqual(call("GET", "/notion/outline")["pages"][0]["title"], "Reading list")
        row, task = fake.row_ids[0], call("GET", "/tasks")[0]
        self.assertIn(row, self.request("GET", "/tasks")["lines"])
        call("PUT", f"/tasks/{task['id']}/descriptions/{row}", {"page_id": PAGE}, status=204)
        self.assertEqual([link["block_id"] for link in self.request("GET", "/tasks")["links"]], [row])
        call("DELETE", f"/tasks/{task['id']}/descriptions/{row}", {}, status=204)
        call("PUT", "/notion/task-source", {"page_id": SECRET_PAGE}, status=404)
        call("PUT", "/notion/task-source", {"page_id": PAGE, "block_id": fake.secret}, status=404)
        self.assertEqual(call("GET", "/notion/task-source")["source"]["title"], "Reading list")
        self.assertEqual(
            self.client.get(team.replace(TEAM, OTHER) + "/notion/task-source", headers=self.member).status_code, 404
        )
        fake.blocks[choices[1]["block_id"]]["in_trash"] = True
        self.request("GET", "?fresh=true")
        self.assertTrue(call("GET", "/notion/task-source")["source"]["closed"])
        self.assertEqual({method for path, method, _ in fake.calls if "query" not in path}, {"GET"})

    def call_team(self, team, method, path, body=None, user=None, status=200):
        response = self.client.request(method, team + path, headers=user or self.member, json=body)
        self.assertEqual(response.status_code, status, response.text)
        return response.json() if response.content else None

    def test_cells_and_rows(self):
        fake = FakeNotion(rows=130)
        self.use(fake)
        table = next(block for block in self.blocks() if block["type"] == "child_database")["tables"][0]
        self.assertEqual([column["name"] for column in table["columns"]][:2], ["Name", "Score"])
        self.assertEqual((table["title"], len(table["rows"]), table["next"]), ("Articles", 100, "100"))
        rest = self.request("GET", f"/tables/{DATA_SOURCE}/rows?cursor=100")
        self.assertEqual((len(rest["rows"]), rest["next"]), (30, None))
        self.assertIsNone(table["rows"][0]["cells"][-1]["edit"])  # a formula
        path = "/rows/" + fake.row_ids[0]
        change = {"column": "Name", "base": "Vision Transformers", "value": "ViT"}
        self.assertEqual(self.request("PATCH", path, change)["cells"]["Name"]["edit"], "ViT")
        self.assertEqual(
            self.request("PATCH", path, change | {"value": "Other"}, status=409)["detail"]["current"], "ViT"
        )
        for column, value, shown in (
            ("Score", "7,5", "7.5"),
            ("Read", "true", "✓"),
            ("Read", "", ""),
            ("Tags", "a, b", "a, b"),
        ):
            self.assertEqual(
                self.request("PATCH", path, {"column": column, "value": value})["cells"][column]["edit"], shown
            )
        self.request("PATCH", path, {"column": "Score", "value": "many"}, status=400)
        self.request("PATCH", path, {"column": "Total", "value": "1"}, status=400)
        self.request("PATCH", path, {"column": "Gone", "value": "1"}, status=404)
        self.assertEqual(self.find(fake.row_ids[0])["cells"][0]["edit"], "ViT")
        row = self.request("POST", f"/tables/{DATA_SOURCE}/rows", {}, status=201)["row"]
        self.assertEqual(self.find(DATA_SOURCE)["rows"][0]["id"], row["id"])
        self.request("DELETE", "/rows/" + row["id"], {}, status=204)
        self.assertIsNone(self.find(row["id"]))
        self.request("POST", f"/rows/{row['id']}/restore", {}, status=204)
        self.assertTrue(fake.rows[row["id"]]["in_trash"] is False)
        papers = self.client.get(self.base + "/papers", headers=self.member).json()["papers"]
        self.assertEqual(papers[0]["table"], "Articles")
        self.assertEqual(papers[0]["title"], "ViT")
        self.assertEqual(papers[0]["url"], "https://example.org/0.pdf")

    def test_a_team_orders_its_tabs(self):
        """Two shared pages change places for everybody, the parts of a page have an order of their own, and Notion is not touched."""
        fake = FakeNotion()
        database, _ = fake.add_root_table("RL papers", {"Name": {"type": "title"}})
        key = str(UUID(database))
        setup = {
            "token_env": "BLACKLODGE_TEST_NOTION_TOKEN",
            "pages": {PAGE: "Research notebook"},
            "tables": {database: "RL"},
        }
        with patch.dict(os.environ, {"BLACKLODGE_NOTION_WORKSPACES": json.dumps({TEAM: setup})}):
            self.use(fake)
            listed = lambda user: [page["id"] for page in self.client.get(self.base, headers=user).json()["pages"]]
            put = lambda body, user=self.member, base=self.base: (
                self.client.put(base + "/order", headers=user, json=body).status_code
            )
            page = str(UUID(PAGE))
            self.assertEqual(listed(self.owner), [page, key])
            self.assertEqual(put({"items": [key]}), 204)  # what is not named goes after
            self.assertEqual((listed(self.owner), listed(self.member)), ([key, page], [key, page]))
            self.assertEqual(self.request("GET", "")["order"], [])
            parts = [str(uuid4()), "text", str(uuid4())]
            self.assertEqual(put({"page": PAGE, "items": [*parts, parts[0]]}), 204)
            self.assertEqual(self.request("GET", "")["order"], parts)
            self.assertEqual(listed(self.member), [key, page])
            self.assertEqual(put({"page": SECRET_PAGE, "items": parts}), 404)
            self.assertEqual(put({"items": ["anything"]}), 422)
            many = [str(uuid4()) for _ in range(20000)]
            self.assertEqual(put({"items": [*many, page]}), 422)
            self.assertEqual(put({"items": [*many[:3300], page, key]}), 204)  # as many as a large Notion has
            self.assertEqual(listed(self.owner), [page, key])
            self.assertEqual(put({"items": [page]}, base=self.base.replace(TEAM, OTHER)), 404)
            self.assertEqual(self.client.put(self.base + "/order", json={"items": [page]}).status_code, 401)
            self.assertEqual({method for path, method, _ in fake.calls if "query" not in path}, {"GET"})

    def test_edits_stay_on_the_shared_page(self):
        fake = self.notion
        self.blocks()
        for key in (fake.secret, fake.in_child_page, str(uuid4())):
            self.request("PATCH", "/blocks/" + key, {"text": "Mine"}, status=404)
            self.request("DELETE", "/blocks/" + key, {}, status=404)
            self.request("POST", f"/blocks/{key}/restore", {}, status=404)
            self.request("POST", "/blocks", {"text": "Mine", "after": key}, status=404)
        self.request("DELETE", "/rows/" + PAGE, {}, status=404)
        self.request("GET", f"/tables/{uuid4()}/rows", status=404)
        other = self.page.replace(TEAM, OTHER)
        for method, path in (("PATCH", "/blocks/" + fake.paragraph), ("DELETE", "/rows/" + fake.row_ids[0])):
            for user in (self.member, self.owner):
                self.assertEqual(
                    self.client.request(method, other + path, headers=user, json={"text": "x"}).status_code, 404
                )
        self.assertEqual({method for path, method, _ in fake.calls if not path.endswith("/query")}, {"GET"})
        # Without a recent copy the parents are read from Notion.
        self.use(fake)
        self.assertEqual(
            self.request("PATCH", "/rows/" + fake.row_ids[0], {"column": "Name", "value": "ViT"})["cells"]["Name"][
                "edit"
            ],
            "ViT",
        )
        self.request("PATCH", "/blocks/" + fake.nested, {"text": "Mine"})

    def open_page(self, key, status=200, **query):
        response = self.client.get(self.base + "/pages/" + key, headers=self.member, params=query)
        self.assertEqual(response.status_code, status, response.text)
        return response.json()

    def test_pages_and_rows_inside_a_shared_page_open_as_pages(self):
        fake = self.notion
        inner = self.open_page(fake.child_page)
        self.assertEqual((inner["title"], inner["blocks"][0]["edit"]), ("Private drafts", "Drafts"))
        path = f"{self.base}/pages/{fake.child_page}/blocks/"
        self.assertEqual(
            self.client.patch(path + fake.in_child_page, headers=self.member, json={"text": "New"}).status_code, 200
        )
        self.assertEqual(
            self.client.patch(path + fake.secret, headers=self.member, json={"text": "New"}).status_code, 404
        )
        self.assertEqual(
            self.client.patch(path + fake.paragraph, headers=self.member, json={"text": "New"}).status_code, 404
        )
        row = fake.row_ids[0]
        fake.add(row, "paragraph", {"rich_text": text("Inside the row")}, parent="page_id")
        self.assertEqual(
            [self.open_page(row)["title"], self.open_page(row)["blocks"][0]["edit"]],
            ["Vision Transformers", "Inside the row"],
        )
        fake.blocks[fake.child_page]["in_trash"] = True
        self.use(fake)
        self.open_page(fake.child_page, 404)
        self.assertEqual(
            self.client.get(self.base.replace(TEAM, OTHER) + "/pages/" + row, headers=self.owner).status_code, 404
        )

    def test_table_outside_pages_and_discovery(self):
        fake = FakeNotion()
        database, source = fake.add_root_table("RL papers", {"Name": {"type": "title"}, "URL": {"type": "url"}})
        row = fake.add_row(source, {"Name": text("ViGoRL"), "URL": "https://arxiv.org/abs/2505.23678"})
        setup = {"token_env": "BLACKLODGE_TEST_NOTION_TOKEN", "pages": {PAGE: "Research notebook"}}
        for key in (database, source):
            with patch.dict(
                os.environ, {"BLACKLODGE_NOTION_WORKSPACES": json.dumps({TEAM: {**setup, "tables": {key: "RL"}}})}
            ):
                self.use(fake)
                listed = self.client.get(self.base, headers=self.member).json()["pages"]
                self.assertEqual(
                    [(page["title"], page["table"]) for page in listed], [("Research notebook", False), ("RL", True)]
                )
                (block,) = self.open_page(key)["blocks"]
                self.assertEqual(block["tables"][0]["rows"][0]["cells"][0]["edit"], "ViGoRL")
                change = {"column": "Name", "base": "ViGoRL", "value": "ViGoRL 2"}
                for _ in range(2):
                    path = f"{self.base}/pages/{key}/rows/{row}"
                    self.assertEqual(self.client.patch(path, headers=self.member, json=change).status_code, 200)
                    self.use(fake)  # also without a copy of the page
                self.client.patch(path, headers=self.member, json={"column": "Name", "value": "ViGoRL"})
                self.assertEqual(
                    self.client.patch(
                        f"{self.base}/pages/{key}/rows/{fake.row_ids[0]}", headers=self.member, json=change
                    ).status_code,
                    404,
                )
                self.assertEqual(self.open_page(row)["title"], "ViGoRL")
        # Discovery shows everything that this token can open. It is meant for a token of one team.
        with patch.dict(
            os.environ,
            {
                "BLACKLODGE_NOTION_WORKSPACES": json.dumps(
                    {TEAM: {"token_env": "BLACKLODGE_TEST_NOTION_TOKEN", "discover": True}}
                )
            },
        ):
            self.use(fake)
            listed = self.client.get(self.base, headers=self.member).json()["pages"]
            self.assertEqual(
                [(page["title"], page["icon"]) for page in listed],
                [("Notebook", "📓"), ("Secret", None), ("RL papers", None)],
            )
            self.assertEqual(len(self.client.get(self.base + "/papers", headers=self.member).json()["papers"]), 2)
            # A row that points back to the site's own library is not a paper to import.
            fake.add_row(source, {"Name": text("Ours"), "URL": "https://rsrch.cfd/#library/12"})
            self.use(fake)
            self.client.get(self.base, headers=self.member)
            self.assertEqual(len(self.client.get(self.base + "/papers", headers=self.member).json()["papers"]), 2)
            calls = len(fake.calls)
            fake.add_root_table("New", {"Name": {"type": "title"}})
            self.assertEqual(len(self.client.get(self.base, headers=self.member).json()["pages"]), 3)
            self.assertEqual(len(fake.calls), calls)
            self.assertEqual(len(self.client.get(self.base + "?fresh=true", headers=self.member).json()["pages"]), 4)

    def test_closed_table_is_named_and_a_link_opens_what_is_shared(self):
        fake = FakeNotion()
        fake.add(PAGE, "child_database", {"title": "Plan"}, "5b0e6c1a-2f3d-4e5a-8b7c-9d0e1f2a3b4c")
        self.use(fake)
        block = self.open_page(PAGE)["blocks"][-1]
        self.assertEqual((block["title"], block["closed"], block["integration"]), ("Plan", True, "html"))

        def find(link, status=200, user=None):
            answer = self.client.get(self.base + "/find", params={"link": link}, headers=user or self.member)
            self.assertEqual(answer.status_code, status, answer.text)
            return answer.json().get("id") or answer.json()["detail"]

        flat = lambda key: key.replace("-", "")
        view = "?v=6c1f7d2b3a4e4f5b9c8d0e1f2a3b4c5d&source=copy_link"
        # Notion knows where this one lies, so its page opens and explains what to do.
        self.assertEqual(find("https://app.notion.com/p/5b0e6c1a2f3d4e5a8b7c9d0e1f2a3b4c" + view), PAGE)
        refused = find("https://app.notion.com/p/" + "5" * 32 + view, 404)
        self.assertIn("does not show this to “html”", refused)
        self.assertEqual(find("https://www.notion.so/team/Research-notebook-" + flat(PAGE) + "#abc"), PAGE)
        self.assertEqual(find("https://www.notion.so/" + flat(DATABASE) + view), PAGE)  # the table lies on this page
        self.assertEqual(
            find(f"https://www.notion.so/{flat(DATABASE)}?v=1&p={flat(fake.row_ids[0])}&pm=s"), fake.row_ids[0]
        )
        self.assertEqual(find(fake.child_page), fake.child_page)
        find("https://www.notion.so/" + flat(SECRET_PAGE), 404)  # open to the token, not to the team
        find("https://example.org/", 400)
        find(PAGE, 404, {"X-Test-User": "stranger"})

    def test_linked_table_is_read_through_its_view(self):
        fake = FakeNotion(rows=0)
        database, source = fake.add_root_table("Plan", {"Name": {"type": "title"}, "Ready": {"type": "checkbox"}})
        for number in range(130):
            fake.add_row(source, {"Name": text(f"Step {number}"), "Ready": number % 13 != 0})
        view = {"filter": {"property": "Ready", "checkbox": {"equals": True}}}
        linked, view_id = fake.add_linked(PAGE, "Ready steps", source, **view)
        self.use(fake)
        block = self.open_page(PAGE)["blocks"][-1]
        (table,) = block["tables"]
        self.assertEqual(
            (table["id"], len(table["rows"]), table["next"], table["linked"], block.get("closed")),
            (source, 120, None, True, False),
        )
        self.assertIsNone(table["rows"][0]["cells"][0]["edit"])
        change = {"column": "Name", "value": "Changed"}
        self.assertEqual(
            self.client.patch(
                f"{self.base}/pages/{PAGE}/rows/{table['rows'][0]['id']}", headers=self.member, json=change
            ).status_code,
            404,
        )

        # A linked database may also stand by itself. It opens by its link when the token belongs to one team.
        alone, _ = fake.add_linked(None, "Alone", source)
        link = {
            "link": f"https://app.notion.com/p/{alone.replace('-', '')}?v={view_id.replace('-', '')}&source=copy_link"
        }
        self.assertEqual(self.client.get(self.base + "/find", params=link, headers=self.member).status_code, 404)
        with patch.dict(
            os.environ,
            {
                "BLACKLODGE_NOTION_WORKSPACES": json.dumps(
                    {TEAM: {"token_env": "BLACKLODGE_TEST_NOTION_TOKEN", "discover": True}}
                )
            },
        ):
            self.use(fake)
            self.assertEqual(
                self.client.get(self.base + "/find", params=link, headers=self.member).json(), {"id": alone}
            )
            self.assertEqual(len(self.open_page(alone)["blocks"][0]["tables"][0]["rows"]), 130)
        # The original table is closed: the place on the page says so.
        del fake.sources[source]
        self.use(fake)
        self.assertTrue(self.open_page(PAGE)["blocks"][-1]["closed"])

    def test_text_synced_from_another_page_is_shown_and_not_edited(self):
        fake = self.notion
        copy = fake.add(PAGE, "synced_block", {"synced_from": {"block_id": fake.secret}})
        line = fake.add(copy, "paragraph", {"rich_text": text("From elsewhere")})
        nested = fake.add(line, "paragraph", {"rich_text": text("Deeper")})
        fake.blocks[line]["parent"] = {"type": "page_id", "page_id": SECRET_PAGE}
        shown = next(block for block in self.blocks() if block["type"] == "synced_block")["children"][0]
        self.assertEqual(
            (shown["text"][0]["text"], "edit" in shown, "edit" in shown["children"][0]),
            ("From elsewhere", False, False),
        )
        for key in (line, nested):
            self.request("PATCH", "/blocks/" + key, {"text": "Mine"}, status=404)

    def test_page_copy_is_kept_when_notion_fails(self):
        from nextstack import notion

        self.blocks()
        reads = len(self.notion.calls)
        self.blocks()
        self.assertEqual(len(self.notion.calls), reads)
        self.notion.fail = [(502, "Notion is down")]
        self.assertEqual(self.client.get(self.page + "?fresh=true", headers=self.member).status_code, 502)
        page = self.request("GET", "")
        self.assertTrue(page["stale"] and page["blocks"])
        self.assertTrue(3 < page["retry_after"] <= notion.RETRY_SECONDS, "no sooner than Notion is asked again")
        self.assertIsNone(next(block for block in page["blocks"] if block["type"] == "image")["url"])
        with patch.object(notion, "FRESH_SECONDS", -1), patch.object(notion, "RETRY_SECONDS", -1):
            self.notion.blocks[self.notion.heading]["heading_1"]["rich_text"][0]["plain_text"] = "New heading"
            self.assertTrue(self.request("GET", "")["updating"])
            import time

            for _ in range(50):
                if self.blocks()[0]["text"][0]["text"] == "New heading":
                    break
                time.sleep(0.02)
            else:
                self.fail("The copy was not read again")

    def wait_until(self, done, message):
        for _ in range(100):
            if done():
                return
            time.sleep(0.02)
        self.fail(message)

    def test_copy_on_disk_survives_a_restart(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory

        from nextstack import notion

        discover = {
            "BLACKLODGE_NOTION_WORKSPACES": json.dumps(
                {TEAM: {"token_env": "BLACKLODGE_TEST_NOTION_TOKEN", "discover": True}}
            )
        }
        with TemporaryDirectory() as storage, patch.dict(os.environ, {**discover, "BLACKLODGE_FILE_ROOT": storage}):
            fake = FakeNotion()
            self.use(fake)
            folder = Path(storage) / TEAM / ".notion"
            before = self.blocks()
            inner = self.open_page(fake.child_page)
            files = {path.name for path in folder.iterdir()}
            self.assertLessEqual({"roots.json", PAGE + ".json", fake.child_page + ".json"}, files)
            self.assertTrue(all(path.stat().st_mode & 0o077 == 0 for path in folder.iterdir()))
            self.assertNotIn("synthetic-notion-token", "".join(path.read_text() for path in folder.iterdir()))

            fake.calls.clear()
            self.use(fake)  # a restart
            self.assertEqual(self.blocks(), before)
            self.assertEqual(self.open_page(fake.child_page)["blocks"], inner["blocks"])
            self.assertEqual(fake.calls, [])

            # An edit gets into the copy on disk too.
            block = next(item for item in before if item["type"] == "paragraph" and item.get("edit"))
            self.request("PATCH", "/blocks/" + block["id"], {"text": "Changed", "base": block["edit"]})
            self.use(fake)
            self.assertIn("Changed", [item.get("edit") for item in self.blocks()])

            # Another token may see other things, and a copy older than a day is not shown at once.
            with patch.object(notion, "STALE_SECONDS", -1):
                self.use(fake)
                fake.calls.clear()
                self.blocks()
                self.assertTrue(fake.calls)
            saved = json.loads((folder / (PAGE + ".json")).read_text())
            (folder / (PAGE + ".json")).write_text(json.dumps({**saved, "token": "another"}))
            self.use(fake)
            fake.calls.clear()
            self.blocks()
            self.assertTrue(fake.calls)

            # A damaged file is only a missing copy.
            (folder / (PAGE + ".json")).write_text("{")
            self.use(fake)
            self.assertTrue(self.blocks())

    def test_withdrawn_page_leaves_the_disk_and_old_checks_do_not_delay_reading(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory

        from nextstack import notion

        with TemporaryDirectory() as storage, patch.dict(os.environ, BLACKLODGE_FILE_ROOT=storage):
            fake = FakeNotion()
            self.use(fake)
            inner = Path(storage) / TEAM / ".notion" / (fake.child_page + ".json")
            blocks = self.open_page(fake.child_page)["blocks"]
            self.assertTrue(inner.exists())
            with patch.object(notion, "FOUND_SECONDS", -1):
                self.assertEqual(self.open_page(fake.child_page)["blocks"], blocks)  # shown at once, checked behind
                fake.blocks[fake.child_page]["in_trash"] = True
                address = f"{self.base}/pages/{fake.child_page}"
                self.wait_until(
                    lambda: self.client.get(address, headers=self.member).status_code == 404,
                    "The withdrawn page is still shown",
                )
                self.assertFalse(inner.exists())
                self.open_page(fake.child_page, 404)

    def test_the_list_of_pages_stays_while_notion_is_silent(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory

        from nextstack import notion

        setup = {
            "BLACKLODGE_NOTION_WORKSPACES": json.dumps(
                {TEAM: {"token_env": "BLACKLODGE_TEST_NOTION_TOKEN", "discover": True}}
            )
        }
        with TemporaryDirectory() as storage, patch.dict(os.environ, {**setup, "BLACKLODGE_FILE_ROOT": storage}):
            fake = FakeNotion()
            self.use(fake)
            store, saved = self.client.app.state.notion, Path(storage) / TEAM / ".notion/roots.json"

            def tabs(query="", status=200):
                answer = self.client.get(self.base + query, headers=self.member)
                self.assertEqual(answer.status_code, status, answer.text)
                return [page["title"] for page in answer.json()["pages"]] if status == 200 else None

            def age(seconds):
                """As if the list had been read that long ago."""
                ((key, (when, mark, roots)),) = store.found.items()
                store.found[key] = (when - seconds, mark, roots)
                store.silent.clear()
                return store.found[key][0]

            before, disk = tabs(), saved.read_text()
            when = age(600)
            # Both ways: somebody asks for a fresh list, and an edit wants to be sure of the place.
            fake.fail = [(503, "Notion does not answer")]
            self.assertEqual(tabs("?fresh=true"), before)
            store.silent.clear()
            fake.fail = [(503, "Notion does not answer")]
            self.request("PATCH", "/blocks/" + fake.todo, {"checked": False})
            self.assertEqual(([when], disk), ([one[0] for one in store.found.values()], saved.read_text()))
            # The next requests do not ask at once again.
            calls = len(fake.calls)
            self.assertEqual((tabs(), len(fake.calls)), (before, calls))
            # A list older than a day is not shown any more, in memory or from the disk.
            age(notion.STALE_SECONDS)
            fake.fail = [(503, "Notion does not answer")]
            tabs(status=503)
            self.assertEqual(tabs(), before)  # Notion answers again
            # Access was withdrawn: nothing that was known before comes back, after a restart neither.
            fake.fail = [(403, "closed")]
            tabs("?fresh=true", 403)
            self.assertFalse(saved.exists())
            fake.fail = [(403, "closed")]
            tabs(status=403)

    def test_a_copy_older_than_a_day_is_read_first(self):
        from nextstack import notion

        self.blocks()
        (copy,) = self.client.app.state.notion.copies.values()
        heading = self.notion.blocks[self.notion.heading]["heading_1"]["rich_text"][0]
        for number, failed in enumerate((False, True)):
            heading["plain_text"] = f"Heading {number}"
            copy.read_at, copy.failed, copy.tried_at = copy.read_at - notion.STALE_SECONDS - 60, failed, 0
            page = self.request("GET", "")
            self.assertEqual((page["blocks"][0]["text"][0]["text"], page["stale"]), (heading["plain_text"], False))
        copy.read_at -= notion.STALE_SECONDS + 60
        self.notion.fail = [(503, "Notion does not answer")]
        self.assertEqual(self.client.get(self.page, headers=self.member).status_code, 503)
        # A minute before that it is shown at once and read again behind.
        self.blocks()
        copy.read_at, before = copy.read_at - notion.STALE_SECONDS + 60, self.blocks()
        heading["plain_text"] = "Later"
        page = self.request("GET", "")
        self.assertEqual((page["blocks"], page["updating"]), (before, True))

    def test_pages_are_read_again_by_themselves(self):
        import threading

        store, stop = self.client.app.state.notion, threading.Event()
        self.blocks()
        self.notion.blocks[self.notion.heading]["heading_1"]["rich_text"][0]["plain_text"] = "New heading"
        worker = threading.Thread(target=store.keep_fresh, args=(stop, 0.02), daemon=True)
        worker.start()
        try:
            self.wait_until(lambda: self.blocks()[0]["text"][0]["text"] == "New heading", "The page was not read again")
        finally:
            stop.set()
            worker.join(5)
        self.assertFalse(worker.is_alive())

    def test_rate_limit_is_repeated_and_other_failures_are_named(self):
        import httpx
        from fastapi import HTTPException

        from nextstack import notion

        def failure(code, headers=None, body=b"{}"):
            return httpx.Response(code, headers=headers, content=body)

        with patch.object(notion.time, "sleep") as sleep:
            with patch.object(
                notion.http,
                "request",
                side_effect=[failure(429, {"Retry-After": "2"}), failure(200, body=b'{"id": 1}')],
            ):
                self.assertEqual(notion.request_notion("t", "pages", "POST", {}), {"id": 1})
            sleep.assert_called_once_with(2)
            # A failed gateway may already have created the page, so a creation is not repeated.
            with (
                patch.object(notion.http, "request", side_effect=[failure(503)]) as opened,
                self.assertRaises(HTTPException) as caught,
            ):
                notion.request_notion("t", "pages", "POST", {})
            self.assertEqual((opened.call_count, caught.exception.status_code), (1, 502))
            with (
                patch.object(notion.http, "request", side_effect=[failure(400, body=b'{"message": "Bad option"}')]),
                self.assertRaises(HTTPException) as caught,
            ):
                notion.request_notion("t", "pages/1", "PATCH", {})
            self.assertIn("Bad option", caught.exception.detail)
            # A reading is repeated when Notion has closed the connection that was kept open. A write is not.
            closed = httpx.RemoteProtocolError("Server disconnected")
            with patch.object(notion.http, "request", side_effect=[closed, failure(200, body=b'{"id": 2}')]):
                self.assertEqual(notion.request_notion("t", "pages/2"), {"id": 2})
            with patch.object(notion.http, "request", side_effect=[closed]), self.assertRaises(HTTPException) as caught:
                notion.request_notion("t", "pages", "POST", {})
            self.assertEqual(caught.exception.status_code, 502)

    def test_page_is_read_by_several_requests_at_once_in_the_same_order(self):
        import threading

        from nextstack import notion

        now, most, lock = 0, 0, threading.Lock()

        def send(token, path, method="GET", body=None):
            nonlocal now, most
            with lock:
                now += 1
                most = max(most, now)
            time.sleep(0.02)
            with lock:
                now -= 1
            key = path.split("/")[1]
            deep = "00000000" in key or key.startswith("1")
            return {
                "results": [
                    {
                        "id": str(UUID(int=int(key[0], 16) * 16**31 + number + 1))
                        if key[0] != "0"
                        else str(UUID(int=(number + 1) * 16**31)),
                        "type": "toggle",
                        "has_children": key[0] == "0",
                        "toggle": {"rich_text": text(f"{key[0]}.{number}")},
                    }
                    for number in range(6)
                ]
                if deep
                else []
            }

        reader = notion.PageReader("t", send)
        blocks = reader.children(str(UUID(int=0)))
        names = [block["text"][0]["text"] for block in blocks]
        self.assertEqual(names, [f"0.{number}" for number in range(6)])
        self.assertEqual([len(block["children"]) for block in blocks][0], 6)
        self.assertTrue(1 < most <= notion.READERS, most)
        self.assertFalse(reader.partial)

    def together(self, *requests):
        """Send several requests at once."""
        from concurrent.futures import ThreadPoolExecutor

        with ThreadPoolExecutor(len(requests)) as workers:
            sent = [
                workers.submit(self.client.request, method, self.page + path, json=body, headers=user)
                for method, path, body, user in requests
            ]
            return [item.result() for item in sent]

    def slowly(self, *ready):
        """Every write to Notion takes a while, so that requests really meet."""
        import time

        send = self.notion.send

        def slow(token, path, method="GET", body=None):
            if method == "PATCH":
                time.sleep(0.15)
            return send(token, path, method, body)

        self.notion.send = slow
        self.use(self.notion)

    def test_edits_of_one_block_at_the_same_moment_do_not_overwrite_each_other(self):
        self.slowly()
        texts = [block for block in self.blocks() if block.get("edit") and block["type"] in ("paragraph", "heading_1")]
        block, other = texts[0], texts[1]
        path = "/blocks/" + block["id"]
        answers = self.together(
            *(
                ("PATCH", path, {"text": value, "base": block["edit"]}, user)
                for value, user in (("One", self.owner), ("Two", self.member))
            ),
            ("PATCH", "/blocks/" + other["id"], {"text": "Another block", "base": other["edit"]}, self.owner),
        )
        self.assertEqual(sorted(answer.status_code for answer in answers[:2]), [200, 409])
        self.assertEqual(answers[2].status_code, 200)
        saved = "One" if answers[0].status_code == 200 else "Two"
        refused = next(answer for answer in answers[:2] if answer.status_code == 409)
        self.assertEqual(refused.json()["detail"]["current"], saved)
        self.assertEqual(next(item for item in self.blocks(True) if item["id"] == block["id"])["edit"], saved)
        # The same text from both is not a conflict.
        answers = self.together(
            *(("PATCH", path, {"text": "Same", "base": saved}, user) for user in (self.owner, self.member))
        )
        self.assertEqual([answer.status_code for answer in answers], [200, 200])

    def test_two_cells_of_one_row_are_both_saved(self):
        self.slowly()
        table = next(block for block in self.blocks() if block["type"] == "child_database")["tables"][0]
        row = table["rows"][0]
        cells = [
            (column["name"], cell["edit"])
            for column, cell in zip(table["columns"], row["cells"], strict=True)
            if column["type"] in ("title", "rich_text", "number") and cell["edit"] is not None
        ][:2]
        self.assertEqual(len(cells), 2)
        answers = self.together(
            *(
                ("PATCH", "/rows/" + row["id"], {"column": name, "value": str(70 + index), "base": base}, self.owner)
                for index, (name, base) in enumerate(cells)
            )
        )
        self.assertEqual([answer.status_code for answer in answers], [200, 200])
        table = next(block for block in self.blocks(True) if block["type"] == "child_database")["tables"][0]
        now = {
            column["name"]: cell["edit"]
            for column, cell in zip(table["columns"], table["rows"][0]["cells"], strict=True)
        }
        self.assertEqual([now[name] for name, _ in cells], ["70", "71"])

    def test_an_edit_does_not_wait_for_ever(self):
        from threading import Event, Thread

        from nextstack import notion

        store = notion.Pages(None)
        taken, free = Event(), Event()

        def hold():
            with store.writing("block"):
                taken.set()
                free.wait(5)

        holder = Thread(target=hold)
        holder.start()
        taken.wait(5)
        from fastapi import HTTPException

        with (
            patch.object(notion, "WRITE_WAIT", 0.01),
            self.assertRaises(HTTPException) as caught,
            store.writing("block"),
        ):
            pass
        self.assertEqual(caught.exception.status_code, 503)
        free.set()
        holder.join()
        self.assertEqual(store.writers, {})

    def test_a_closed_page_is_not_shown_from_the_copy(self):
        import time

        from fastapi import HTTPException

        from nextstack import notion

        send, state = self.notion.send, {"code": None}

        def closed(token, path, method="GET", body=None):
            if state["code"]:
                raise HTTPException(state["code"], "closed")
            return send(token, path, method, body)

        self.notion.send = closed
        self.use(self.notion)

        def status():
            return self.client.get(self.page, headers=self.member).status_code

        for code in (403, 404):
            state["code"] = None
            self.assertEqual(status(), 200)
            state["code"] = code
            with patch.object(notion, "FRESH_SECONDS", -1):
                status()  # the reading in the background learns about it
                for _ in range(50):
                    if status() == code:
                        break
                    time.sleep(0.02)
                else:
                    self.fail("The old copy is still shown")
        # A failure of the connection is another thing: the last copy stays, but not for ever.
        state["code"] = None
        self.assertEqual(status(), 200)
        state["code"] = 502
        self.assertEqual(self.client.get(self.page + "?fresh=true", headers=self.member).status_code, 502)
        self.assertTrue(self.request("GET", "")["stale"])
        with patch.object(notion, "STALE_SECONDS", -1):
            self.assertEqual(status(), 502)

    def test_a_closed_block_does_not_close_the_page(self):
        from fastapi import HTTPException

        send, state = self.notion.send, {"closed": None}

        def closed(token, path, method="GET", body=None):
            if state["closed"] and path.startswith(f"blocks/{state['closed']}/children"):
                raise HTTPException(404, "closed")
            return send(token, path, method, body)

        self.notion.send = closed
        self.use(self.notion)
        state["closed"] = next(block for block in self.blocks() if block["type"] == "toggle")["id"]
        self.assertEqual(self.client.get(self.page + "?fresh=true", headers=self.member).status_code, 404)
        self.assertTrue(self.request("GET", "")["stale"])

    def test_refused_token_is_not_a_lost_session(self):
        import httpx
        from fastapi import HTTPException

        from nextstack import notion

        failure = httpx.Response(401, content=b"{}")
        with patch.object(notion.http, "request", side_effect=[failure]), self.assertRaises(HTTPException) as caught:
            notion.request_notion("t", "pages/1")
        self.assertEqual(caught.exception.status_code, 403)
