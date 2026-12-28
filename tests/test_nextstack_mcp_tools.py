"""The 68 tools of the first version, working through the v2 API with PostgreSQL and a fake Notion."""

import json
import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from importlib.util import find_spec
from unittest.mock import patch
from uuid import uuid4

from tests.notion_fake import DATA_SOURCE, PAGE, SECRET_PAGE, TOKEN, FakeNotion

RIGHTS = (
    "can_update_tasks",
    "can_edit_meetings",
    "can_edit_library",
    "can_edit_notion",
    "can_choose_notion",
    "can_delete",
)
FIRST_TOOLS = {
    "tasks_list",
    "meetings_list",
    "roadmap_get",
    "library_list",
    "library_get",
    "paper_md_get",
    "paper_md_history",
    "library_graph",
    "task_materials",
    "notion_pages",
    "notion_page",
    "task_set_done",
    "library_md_set",
    "library_update",
    "notion_append_text",
    "notion_edit_text",
    "notion_create_table",
}


def slide(name, body="draw(t, v) { const n = v.N }"):
    return f"<script data-slide=\"{name}\">\nslide({{title: '{name}', dur: 12, {body}}});\n</script>"


def viz_file(*names):
    return (
        '<!DOCTYPE html>\n<html lang="ru"><head><meta charset="utf-8"><title>T</title><script src="/static/viz.js?v=2"></script>'
        "</head><body>\n" + "\n".join(slide(name) for name in names) + "\n</body></html>\n"
    )


def moscow(days):
    """18:00 in Moscow after so many days, as the tools show it. The text before MSK is also what they take."""
    from datetime import datetime, timedelta, timezone

    day = datetime.now(timezone(timedelta(hours=3))) + timedelta(days=days)
    return day.strftime("%Y-%m-%d 18:00 MSK (%a)")


@unittest.skipUnless(find_spec("fastapi"), "requires the packages of nextstack")
class ToolListTest(unittest.TestCase):
    def test_a_time_without_a_zone_is_meant_in_the_zone_of_the_site(self):
        from nextstack.mcp_tools.base import ToolError, fmt_at, parse_time

        noon = 1798286400000  # 26 December 2026, 12:00 UTC
        for zone, shown in (
            ("", "2026-12-26 12:00 UTC (Sat)"),
            ("Europe/Moscow", "2026-12-26 15:00 MSK (Sat)"),
            ("America/New_York", "2026-12-26 07:00 EST (Sat)"),
            ("Asia/Singapore", "2026-12-26 20:00 +08 (Sat)"),
        ):
            with patch.dict(os.environ, BLACKLODGE_TIMEZONE=zone):
                self.assertEqual(fmt_at(noon), shown)
                for text in (
                    shown[:16],
                    shown[:-6],
                    "2026-12-26T12:00Z",
                    "2026-12-26T15:00+03:00",
                    "2026-12-26 12:00 UTC",
                ):
                    self.assertEqual(parse_time(text), noon, (zone, text))
                for wrong in ("2026-12-26 12:00 CET", "tomorrow", "2026-13-01 10:00", ""):
                    self.assertRaises(ToolError, parse_time, wrong)


@unittest.skipUnless(os.environ.get("BLACKLODGE_TEST_ADMIN_URL"), "requires dedicated PostgreSQL")
class SiteToolsTest(unittest.TestCase):
    def setUp(self):
        import psycopg
        from fastapi import HTTPException, Request
        from fastapi.testclient import TestClient

        from nextstack.api import Identity, create_app

        def identity(request: Request):
            actor = request.headers.get("X-Test-User")
            if not actor:
                raise HTTPException(401)
            return Identity(id=actor, name=actor)

        self.team, self.other = uuid4(), uuid4()
        self.files = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(
            patch.dict(
                os.environ,
                {
                    "BLACKLODGE_FILE_ROOT": self.files,
                    "MCP_TOOLS_NOTION": TOKEN,
                    "BLACKLODGE_TIMEZONE": "Europe/Moscow",
                    "BLACKLODGE_NOTION_WORKSPACES": json.dumps(
                        {str(self.team): {"token_env": "MCP_TOOLS_NOTION", "pages": {PAGE: "Research notebook"}}}
                    ),
                },
            )
        )
        self.enterContext(patch("nextstack.notion_tables.PAUSE", 0))
        self.notion = FakeNotion(rows=3)
        self.client = self.enterContext(
            TestClient(create_app(identity, notion_transport=self.notion.send), base_url="http://127.0.0.1:8091")
        )
        self.user = {"X-Test-User": "tools-clara"}
        self.admin = lambda: psycopg.connect(os.environ["BLACKLODGE_TEST_ADMIN_URL"])

        def cleanup():
            with self.admin() as db:
                db.execute("DELETE FROM workspaces WHERE id = ANY(%s)", ([self.team, self.other],))

        self.addCleanup(cleanup)
        with self.admin() as db:
            for team in (self.team, self.other):
                db.execute("INSERT INTO workspaces VALUES (%s, 'Tools')", (team,))
                db.execute(
                    """INSERT INTO memberships(workspace_id, user_id, role, name) VALUES
                              (%s, 'tools-clara', 'owner', 'Clara'), (%s, 'tools-alice', 'member', 'Alice K')""",
                    (team, team),
                )
        self.base = f"/api/v2/workspaces/{self.team}"
        self.grant()

    def grant(self, *rights, user=None, tool_set=2):
        """A connection with these rights."""
        response = self.client.post(self.base + "/mcp-grants", headers=user or self.user, json={"label": "Agent"})
        self.token = response.json()["token"]
        with self.admin() as db:
            db.execute(
                "UPDATE mcp_grants SET tool_set = %s, "
                + ", ".join(f"{name} = {name in (rights or RIGHTS)}" for name in RIGHTS)
                + " WHERE id = %s",
                (tool_set, response.json()["id"]),
            )
        return response.json()["id"]

    def rpc(self, method, params=None, team=None):
        return self.client.post(
            self.base.replace(str(self.team), str(team or self.team)) + "/mcp",
            headers={"Authorization": "Bearer " + self.token},
            json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}},
        )

    def answer(self, name, /, **args):
        response = self.rpc("tools/call", {"name": name, "arguments": args})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def call(self, name, /, **args):
        result = self.answer(name, **args).get("result")
        self.assertIsNotNone(result, name)
        text = result["content"][0]["text"]
        self.assertFalse(result["isError"], f"{name}: {text}")
        return json.loads(text) if text[:1] in "{[" else text

    def refused(self, name, _words="", /, **args):
        answer = self.answer(name, **args)
        text = answer["error"]["message"] if "error" in answer else answer["result"]["content"][0]["text"]
        self.assertTrue("error" in answer or answer["result"]["isError"], f"{name}: {text}")
        self.assertIn(_words, text)
        return text

    def names(self):
        return {tool["name"] for tool in self.rpc("tools/list").json()["result"]["tools"]}

    def test_rights_open_only_their_tools_and_old_permissions_do_not_grow(self):
        from nextstack.mcp_tools import TOOLS

        self.assertEqual(self.names(), FIRST_TOOLS | set(TOOLS))
        self.assertIn("overview", self.rpc("initialize").json()["result"]["instructions"])
        self.grant(*RIGHTS, tool_set=1)
        self.assertEqual(self.names(), FIRST_TOOLS)
        self.assertNotIn("instructions", self.rpc("initialize").json()["result"])
        self.refused("task_add", "unavailable", person="clara", text="No")
        self.grant("can_edit_library")
        names = self.names()
        self.assertIn("library_add", names)
        for name in (
            "library_delete",
            "library_section_delete",
            "task_add",
            "meeting_schedule",
            "notion_append",
            "task_to_roadmap",
        ):
            self.assertNotIn(name, names)
            self.refused(name, "unavailable")
        self.grant("can_delete")  # nothing to delete without the right to edit
        self.assertEqual({name for name in self.names() if name in TOOLS and TOOLS[name].permission}, set())
        self.grant("can_update_tasks", "can_delete")
        self.assertIn("task_delete", self.names())
        self.assertNotIn("meeting_delete_entry", self.names())

    def test_connection_stops_with_the_membership_and_does_not_reach_other_teams(self):
        self.grant(*RIGHTS, user={"X-Test-User": "tools-alice"})
        self.assertEqual(self.rpc("tools/list", team=self.other).status_code, 401)
        self.call("overview")
        member = self.base + "/members/tools-alice"
        self.assertEqual(self.client.patch(member, headers=self.user, json={"action": "remove"}).status_code, 204)
        self.assertEqual(self.rpc("tools/call", {"name": "overview"}).status_code, 401)

    def test_token_carries_the_new_rights(self):
        response = self.client.post(
            self.base + "/mcp-grants",
            headers=self.user,
            json={"label": "Link", "can_edit_meetings": True, "can_delete": True},
        )
        self.assertEqual(response.status_code, 201, response.text)
        listed = next(
            item
            for item in self.client.get(self.base + "/mcp-grants", headers=self.user).json()
            if item["label"] == "Link"
        )
        self.assertEqual([listed[name] for name in RIGHTS], [False, True, False, False, False, True])

    def test_arguments_and_sizes(self):
        self.refused("task_add", "Missing argument text", person="clara")
        self.refused("task_add", "Unknown argument team", person="clara", text="x", team="other")
        self.refused("library_get", "whole number", id="abc")
        self.refused("library_get", "too large", id=2**70)
        self.refused("library_list", "use one of", status="lost")
        self.refused("roadmap_add_stage", "expected text", title=5, status="now")
        self.refused("library_md_edit", "given twice", id=1, paper_id=1, edits=[])
        self.refused("meeting_schedule", "Could not read the time", at="tomorrow")
        self.refused("task_update", "too large", id=1, text="x" * 40000)
        self.assertEqual(
            self.rpc(
                "tools/call", {"name": "library_md_set", "arguments": {"text": "x" * (17 * 1024 * 1024)}}
            ).status_code,
            413,
        )
        self.refused("library_md_set", "up to 1024 KB", text="я" * 600_000)

    def test_meetings_and_tasks(self):
        self.assertEqual(self.call("meeting_get"), {"meeting": "not set"})
        self.refused("task_add", "No meeting is set", person="clara", text="Early")
        self.refused("meeting_reschedule", "No meeting is set", at=moscow(5)[:16])
        self.refused("meeting_schedule", "", at="2020-01-01 10:00")
        meeting = self.call("meeting_schedule", at=moscow(10)[:20])
        self.assertEqual(meeting["at"], moscow(10))
        moved = self.call("meeting_reschedule", at=moscow(12)[:10] + "T15:00:00Z")
        self.assertEqual((moved["at"], moved["reschedules"], moved["first_set_for"]), (moscow(12), 1, moscow(10)))
        self.assertEqual(self.call("meeting_undo_reschedule")["at"], meeting["at"])
        self.assertEqual(
            [task["text"] for task in self.call("task_add", person="clara", text="Read  the\npaper")["Clara"]],
            ["Read the paper"],
        )
        task = self.call("task_add", person="alice", text="Run the test")["Alice K"][0]
        self.refused("task_add", "No such person", person="boris", text="Nobody")
        self.assertEqual(self.call("task_update", id=task["id"], text="Run both tests")["text"], "Run both tests")
        done = self.call("task_set_done", id=task["id"])
        self.assertTrue(done["done"])
        self.assertEqual(self.call("task_set_done", task_id=task["id"], done=True), done)
        self.refused("task_set_done", "changed", task_id=task["id"], done=False, revision=1)
        self.assertEqual(self.call("task_to_roadmap")["added"], 0)  # already there by itself
        stage = self.call("roadmap_get")["stages"][0]
        self.assertTrue(stage["follows_meeting"])
        self.assertEqual(
            [(point["text"], point["done"]) for point in stage["points"]],
            [("Read the paper", False), ("Run both tests", True)],
        )
        point = stage["points"][1]["id"]
        self.assertEqual(stage["points"][1]["who"], ["Alice K"])
        self.assertEqual(self.call("task_assign", id=task["id"], people=["alice", "clara"])["who"][0], "Alice K")
        self.assertEqual(len(self.call("roadmap_get")["stages"][0]["points"][1]["who"]), 2)
        self.assertEqual(len(self.call("meeting_get")["tasks"]["Alice K"][0]["together_with"]), 1)
        self.assertGreaterEqual(len(self.call("task_assign", id=task["id"], people=["everyone"])["who"]), 2)
        self.refused("task_assign", "No such person", id=task["id"], people=["nobody"])
        self.call("task_assign", id=task["id"], people=["alice"])
        self.refused("roadmap_pin", "either", stage_id=stage["id"], point_id=point)
        self.assertEqual(self.call("roadmap_assign", stage_id=stage["id"], people=["alice"])["who"], ["Alice K"])
        self.assertNotIn("who", self.call("roadmap_assign", stage_id=stage["id"], people=[]))
        self.assertTrue(self.call("roadmap_pin", point_id=point)["points"][1]["pinned"])
        self.assertNotIn("pinned", self.call("roadmap_pin", point_id=point, pinned=False)["points"][1])
        self.call("roadmap_delete_point", id=point)
        added = self.call("task_to_roadmap")
        self.assertEqual((added["added"], len(added["stage"]["points"])), (1, 2))
        self.assertEqual(self.call("task_to_roadmap", id=task["id"])["added"], 0)
        self.assertTrue(self.call("meeting_get")["tasks"]["Alice K"][0]["in_roadmap"])
        self.assertEqual(self.call("task_delete", id=task["id"]), {"deleted": task["id"]})
        self.refused("task_delete", "No task", id=task["id"])
        self.assertNotEqual(self.call("meeting_schedule", at=moscow(30)[:16])["id"], meeting["id"])
        self.assertEqual(
            [(item["status"], item["tasks"]) for item in self.call("meeting_history")["past"]], [("replaced", 0)]
        )
        self.assertEqual(
            sum(len(tasks) for tasks in self.call("meeting_get")["tasks"].values()), 1
        )  # not done yet, so it came along
        current = self.call("meeting_mark_done")["done"]
        self.refused("meeting_delete_entry", "", id=99999)
        self.assertEqual(self.call("meeting_delete_entry", id=current)["deleted"], current)
        self.assertEqual(self.call("overview")["meeting"], "not set")

    def test_imported_tasks_keep_their_numbers(self):
        self.call("meeting_schedule", at=moscow(10)[:16])
        self.call("task_add", person="clara", text="Old one")
        with self.admin() as db:
            db.execute("UPDATE tasks SET legacy_id = 7 WHERE workspace_id = %s", (self.team,))
        self.assertEqual(self.call("meeting_get")["tasks"]["Clara"][0]["id"], 7)
        self.assertTrue(self.call("task_set_done", id=7)["done"])
        self.assertFalse(self.call("task_set_done", id="7", done=False)["done"])

    def test_roadmap(self):
        first = self.call("roadmap_add_stage", title="Плато", status="now", period="October", note="$x$")
        second = self.call("roadmap_add_stage", title="Статья", status="next")
        self.assertEqual(self.call("roadmap_update_stage", id=first["id"], status="done")["note"], "$x$")
        self.assertEqual(
            self.call("roadmap_move_stage", id=second["id"], direction="up")["order"][0], f"{second['id']}: Статья"
        )
        point = self.call("roadmap_add_point", stage_id=first["id"], text="Идея")["points"][0]
        self.assertEqual(
            self.call("roadmap_update_point_text", id=point["id"], text="План")["points"][0]["text"], "План"
        )
        self.assertTrue(self.call("roadmap_set_point_done", id=point["id"])["points"][0]["done"])
        self.assertEqual(self.call("overview")["roadmap"][1]["points_done"], "1/1")
        self.assertEqual(self.call("roadmap_delete_point", id=point["id"])["points"], [])
        self.refused("roadmap_set_point_done", "No point", id=point["id"])
        self.call("roadmap_delete_stage", id=first["id"])
        self.assertEqual([stage["title"] for stage in self.call("roadmap_get")["stages"]], ["Статья"])
        self.refused("roadmap_add_point", "", stage_id=first["id"], text="Gone")

    def paper(self, title, **fields):
        response = self.client.post(
            self.base + "/library", headers=self.user, json={"title": title, "request_id": str(uuid4()), **fields}
        )
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()["id"]

    def test_papers_of_a_task(self):
        self.call("meeting_schedule", at=moscow(10)[:16])
        task = self.call("task_add", person="clara", text="Read both")["Clara"][0]
        a, b = self.paper("Attention"), self.paper("Grounding")
        self.refused("task_attach_papers", "Not in the library: 99999", id=task["id"], paper_ids=[a, 99999])
        self.assertNotIn("papers", self.call("meeting_get")["tasks"]["Clara"][0])  # all or nothing
        both = [{"id": a, "title": "Attention"}, {"id": b, "title": "Grounding"}]
        self.assertEqual(
            self.call("task_attach_papers", id=task["id"], paper_ids=[b, a, b]),
            {"id": task["id"], "text": "Read both", "papers": both},
        )
        self.assertEqual(
            self.call("task_attach_papers", id=task["id"], paper_ids=[a])["papers"], both
        )  # the others stay
        self.assertEqual(self.call("meeting_get")["tasks"]["Clara"][0]["papers"], both)
        self.assertEqual(self.call("library_get", id=a)["used_in_tasks"], ["Read both"])
        self.assertEqual(
            [paper.get("tasks") for paper in self.call("library_list")["papers"] if paper["id"] in (a, b)], [1, 1]
        )
        self.assertEqual(self.call("task_detach_papers", id=task["id"], paper_ids=[a])["papers"], both[1:])
        self.assertEqual(self.call("library_get", id=a)["title"], "Attention")  # still in the library
        self.refused("task_attach_papers", "No task", id=str(uuid4()), paper_ids=[a])
        # Two agents attach the same papers in the opposite order: none of them waits for the other forever.
        papers = [self.paper(f"Paper {number}") for number in range(12)]
        pairs = [self.call("task_add", person="clara", text=f"Reads {side}")["Clara"][-1]["id"] for side in "ab"]
        for _ in range(4):
            self.client.post(
                self.base + "/library/batch", headers=self.user, json={"ids": papers, "action": "mark", "status": ""}
            )
            with ThreadPoolExecutor(2) as people:
                answers = list(
                    people.map(
                        lambda own, order: (
                            self.client.post(
                                f"{self.base}/tasks/{own}/papers", headers=self.user, json={"attach": order}
                            ).status_code
                        ),
                        pairs,
                        (papers, papers[::-1]),
                    )
                )
            self.assertEqual(answers, [204, 204])
            for own in pairs:
                self.client.post(f"{self.base}/tasks/{own}/papers", headers=self.user, json={"detach": papers})
        self.grant("can_edit_library", "can_edit_meetings", "can_edit_notion", "can_delete")
        for name in ("task_attach_papers", "task_detach_papers"):
            self.assertNotIn(name, self.names())
            self.refused(name, "unavailable", id=task["id"], paper_ids=[b])

    def test_one_register_of_tasks(self):
        stage = self.call("roadmap_add_stage", title="November", status="done")["id"]
        self.refused("task_add", "stage_id", person="clara", text="Nowhere", meeting="none")
        self.refused("task_add", "No meeting is set", person="clara", text="Early")
        only = self.call(
            "task_add",
            person="nobody",
            text="Only on the roadmap",
            meeting="none",
            stage_id=stage,
            done=True,
            result="Works, $p<0.01$",
        )
        self.assertEqual(
            (only["meeting"], only["done"], only["result"], only["stage"]["title"]),
            ("none", True, "Works, $p<0.01$", "November"),
        )
        point = self.call("roadmap_add_point", stage_id=stage, text="By hand")["points"][1]
        task = point["task"]
        self.call("meeting_schedule", at=moscow(10)[:16])
        first = self.call("meeting_mark_done")["done"]
        self.call("meeting_schedule", at=moscow(20)[:16])
        past = self.call("task_add", person="alice", text="Forgotten", meeting=first, done=True)
        self.assertEqual(past["meeting"], first)
        self.assertEqual(
            self.call("meeting_history", tasks=True)["past"][0]["tasks"]["Alice K"][0]["text"], "Forgotten"
        )
        self.refused("task_add", "No meeting", person="clara", text="x", meeting=99)
        # A task and its result are made together or not at all, and a repeated call makes no second one.
        before = len(self.call("meeting_history", tasks=True)["past"][0]["tasks"]["Alice K"])
        for _ in range(2):
            self.refused("task_add", "", person="alice", text="Too long", meeting=first, result="x" * 1048577)
        once = [
            self.call("task_add", person="alice", text="Once", meeting=first, result="Works", request_key="november-1")[
                "id"
            ]
            for _ in range(2)
        ]
        self.assertEqual(once[0], once[1])
        self.refused(
            "task_add", "another request", person="alice", text="Other", meeting=first, request_key="november-1"
        )
        self.assertEqual(len(self.call("meeting_history", tasks=True)["past"][0]["tasks"]["Alice K"]), before + 1)
        # A point takes everything that a task takes.
        paper = self.paper("Attention")
        self.call("task_attach_papers", id=task, paper_ids=[paper])
        self.assertEqual(self.call("library_get", id=paper)["status"], "in work")  # a task needs it
        self.refused(
            "task_attach_links",
            "Nothing was attached",
            id=task,
            links=[{"url": "https://a.b/c"}, {"url": "javascript:x"}],
        )
        self.call("task_attach_links", id=task, links=[{"url": "https://a.b/c", "title": "Run"}])
        file = self.call("task_attach_file", id=task, name="Отчёт.md", text="# Report")["files"][0]
        self.refused("task_attach_file", ".md", id=task, name="a.exe", text="x")
        self.assertEqual(self.call("task_read_file", id=task, file_id=file["id"]), "# Report")
        self.refused("task_read_file", "no such file", id=task, file_id="../../../library")
        self.call("task_set_result", id=task, result="# Long\n\ntext")
        seen = next(item for item in self.call("roadmap_get")["stages"][0]["points"] if item["task"] == task)
        self.assertEqual(
            (seen["papers"][0]["id"], seen["links"][0]["title"], seen["files"], seen["result"][:4]),
            (paper, "Run", [file], "Long"),
        )
        self.assertEqual(self.call("task_get_result", id=task)["result"], {"revision": 1, "text": "# Long\n\ntext"})
        self.refused("task_set_result", "meanwhile", id=task, result="Other", base_rev=0)
        self.assertEqual(self.call("task_set_result", id=task, result="Other")["result_revision"], 2)
        self.assertEqual(
            [(item["rev"], item["current"]) for item in self.call("task_result_history", id=task)["versions"]],
            [(2, True), (1, False)],
        )
        self.assertEqual(self.call("task_get_result", id=task, rev=1)["result"]["text"], "# Long\n\ntext")
        self.refused("task_get_result", "not found", id=task, rev=9)
        self.refused("task_result_restore", "not found", id=task, rev=9)
        back = self.call("task_result_restore", id=task, rev=1)
        self.assertEqual((back["restored"], back["result_revision"], back["result"][:4]), (1, 3, "Long"))
        self.assertEqual(self.call("task_get_result", id=task, rev=2)["result"]["text"], "Other")
        # On the meeting it is the same task with the same things.
        self.assertEqual(self.call("task_move", id=task, meeting="next")["stage"]["title"], "November")
        self.assertEqual(self.call("meeting_get")["tasks"]["unassigned"][0]["links"][0]["url"], "https://a.b/c")
        self.assertEqual(self.call("task_delete", id=task), {"left_the_meeting": task, "still_on_roadmap": True})
        self.refused("task_delete", "roadmap_delete_point", id=task)
        self.assertNotIn("links", self.call("task_detach", id=task, link_ids=["https://a.b/c"], file_ids=[file["id"]]))
        self.assertEqual(self.call("task_put_into_stage", id=past["id"], stage_id=stage)["stage"]["id"], stage)
        self.grant("can_edit_library", "can_edit_meetings", "can_delete", user={"X-Test-User": "tools-alice"})
        self.refused("meeting_delete_entry", "Only the owner", id=first)

    def test_files_and_links_of_a_task(self):
        """The four findings of the audit of MCP."""
        self.call("meeting_schedule", at=moscow(3)[:16])
        task = self.call("task_add", person="clara", text="Files", request_key="files")["id"]
        files = lambda: self.call(
            "task_materials", task_id=self.client.get(self.base + "/tasks", headers=self.user).json()[0]["id"]
        )
        # The same call again makes no second file, another text under the same key is refused, another key makes a copy.
        for key in ("a", "a", "b"):
            self.call("task_attach_file", id=task, name="a.md", text="# A", request_key=key)
        self.refused("task_attach_file", "different report", id=task, name="a.md", text="# B", request_key="a")
        self.assertEqual(len(files()["reports"]), 2)
        # A long file is read whole, part by part.
        long = "".join(f"Строка {number}: $x_{{{number}}}$ 𝔸\n" for number in range(12000)) + "the last line"
        key = next(
            file["id"]
            for file in self.call("task_attach_file", id=task, name="long.md", text=long)["files"]
            if file["name"] == "long.md"
        )
        whole, offset, parts = "", 0, 0
        while offset is not None:
            part = self.call("task_read_file", id=task, file_id=key, **({"offset": offset} if offset else {}))
            whole, offset, parts = whole + part["text"], part.get("next_offset"), parts + 1
        self.assertEqual((whole == long, part["length"], parts > 2), (True, len(long), True))
        self.refused("task_read_file", "characters", id=task, file_id=key, offset=len(long) + 1)
        # All links or none: a bad title, and an address that is there already under another name.
        good = {"url": "https://a.b/1", "title": "One"}
        self.refused(
            "task_attach_links",
            "Nothing was attached",
            id=task,
            links=[good, {"url": "https://a.b/2", "title": "x" * 301}],
        )
        self.refused(
            "task_attach_links",
            "already",
            id=task,
            links=[good, {"url": "https://a.b/3"}, {"url": "https://a.b/1", "title": "Two"}],
        )
        self.assertEqual(files()["links"], [])
        for _ in range(2):
            self.call("task_attach_links", id=task, links=[good, {"url": "https://a.b/3"}])
        self.assertEqual(len(files()["links"]), 2)
        # Without the right to delete a file stays, and so does everything that was named together with it.
        self.grant("can_update_tasks")
        self.refused("task_detach", "may not delete", id=task, file_ids=[key], link_ids=["https://a.b/1"])
        self.assertEqual((len(files()["reports"]), len(files()["links"])), (3, 2))
        self.call("task_detach", id=task, link_ids=["https://a.b/1"])
        self.grant("can_update_tasks", "can_delete")
        self.call("task_detach", id=task, file_ids=[key])
        self.assertEqual((len(files()["reports"]), len(files()["links"])), (2, 1))

    def test_a_held_meeting_is_reopened(self):
        self.refused("meeting_reopen", "no held meeting")
        meeting = self.call("meeting_schedule", at=moscow(3)[:16])["id"]
        with self.admin() as db:  # it can be finished shortly before its time
            db.execute("UPDATE meetings SET scheduled_at = 1 WHERE workspace_id = %s", (self.team,))
        self.call("meeting_mark_done")
        self.assertEqual(self.call("meeting_reopen")["id"], meeting)

    def test_the_text_of_a_private_pdf(self):
        def pdf(*pages):
            """A PDF with one line on a page, or with nothing at all."""
            objects = [
                "<</Type/Catalog/Pages 2 0 R>>",
                f"<</Type/Pages/Count {len(pages)}/Kids[{' '.join(f'{4 + 2 * i} 0 R' for i in range(len(pages)))}]>>",
                "<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>",
            ]
            for index, line in enumerate(pages):
                stream = f"BT /F1 12 Tf 20 100 Td ({line}) Tj ET"
                objects += [
                    f"<</Type/Page/Parent 2 0 R/MediaBox[0 0 300 200]/Resources<</Font<</F1 3 0 R>>>>/Contents {5 + 2 * index} 0 R>>",
                    f"<</Length {len(stream)}>>stream\n{stream}\nendstream",
                ]
            body, places = "%PDF-1.4\n", []
            for number, item in enumerate(objects, 1):
                places.append(len(body))
                body += f"{number} 0 obj{item}endobj\n"
            table = "".join(f"{place:010} 00000 n \n" for place in places)
            return (
                body
                + f"xref\n0 {len(places) + 1}\n0000000000 65535 f \n{table}trailer<</Size {len(places) + 1}/Root 1 0 R>>\nstartxref\n{len(body)}\n%%EOF"
            ).encode()

        paper = self.client.post(
            self.base + "/library",
            headers=self.user,
            json={"title": "Private", "authors": "", "request_id": str(uuid4())},
        ).json()["id"]
        self.refused("library_pdf_read", "", id=paper)
        sent = self.client.put(
            f"{self.base}/library/{paper}/pdf",
            headers={**self.user, "Content-Type": "application/pdf"},
            content=pdf(*(f"Page number {index}" for index in range(1, 13))),
        )
        self.assertLess(sent.status_code, 300, sent.text)
        self.grant("can_update_tasks")  # reading needs no other right
        first = self.call("library_pdf_read", id=paper)
        self.assertEqual((first["page_count"], len(first["pages"]), first["next_page"]), (12, 10, 11))
        self.assertEqual(first["pages"][1]["text"].strip(), "Page number 2")
        last = self.call("library_pdf_read", id=paper, page=11)
        self.assertEqual([page["page"] for page in last["pages"]], [11, 12])
        self.assertNotIn("next_page", last)
        self.refused("library_pdf_read", "12 pages", id=paper, page=13)
        self.assertEqual(
            self.client.get(f"/api/v2/workspaces/{self.other}/library/{paper}/pdf/text", headers=self.user).status_code,
            404,
        )
        self.assertEqual(
            self.client.get(f"{self.base}/library/{paper}/pdf/text", headers={"X-Test-User": "stranger"}).status_code,
            404,
        )

    def test_a_task_is_linked_with_its_description_in_notion(self):
        self.call("meeting_schedule", at=moscow(10)[:16])
        task, other = (
            self.call("task_add", person="clara", text=text)["Clara"][-1]["id"] for text in ("Run it", "Write it")
        )
        page = self.call("notion_descriptions")["pages"][0]
        self.assertEqual(
            (page["id"], [item["text"] for item in page["descriptions"]]),
            (PAGE, ["Experiment log", "Notes and measurements", "Save the report", "Protocol"]),
        )
        toggle = self.notion.toggle
        link = {"id": toggle, "page": PAGE, "title": "Protocol"}
        for ref in (
            "protoc",
            toggle,
            f"https://www.notion.so/Notebook-{PAGE.replace('-', '')}#{toggle.replace('-', '')}",
        ):
            self.assertEqual(
                self.call("task_link_description", id=task, description=ref),
                {"id": task, "text": "Run it", "described_in_notion": [link]},
            )
        self.assertEqual(self.call("meeting_get")["tasks"]["Clara"][0]["described_in_notion"], [link])
        found = self.call("notion_descriptions", query="PROTOCOL")["pages"][0]["descriptions"]
        self.assertEqual([(item["id"], item["tasks"]) for item in found], [(toggle, [{"id": task, "text": "Run it"}])])
        self.refused("task_link_description", "Several descriptions match", id=other, description="e")
        self.refused("task_link_description", "notion_descriptions", id=other, description="Nothing like this")
        self.refused("task_link_description", "notion_descriptions", id=other, description=self.notion.nested)
        self.refused("task_link_description", "no longer on the page", id=other, description=str(uuid4()), page=PAGE)
        self.refused("task_link_description", "not found", id=other, description=toggle, page=SECRET_PAGE)
        self.refused("task_link_description", "No task", id=str(uuid4()), description=toggle)
        # A row of a table and any line of the page can be named together with the page.
        self.call("task_link_description", id=other, description="Paper 1", page="notebook")
        self.assertEqual(
            len(
                self.call("task_link_description", id=other, description=self.notion.nested, page=PAGE)[
                    "described_in_notion"
                ]
            ),
            2,
        )
        self.assertEqual(
            self.call("task_unlink_description", id=other, description="Paper 1")["described_in_notion"][0]["id"],
            self.notion.nested,
        )
        self.refused("task_unlink_description", "meeting_get", id=other, description=toggle)
        self.assertEqual(self.call("task_unlink_description", id=task, description=toggle)["described_in_notion"], [])
        self.assertNotIn("described_in_notion", self.call("meeting_get")["tasks"]["Clara"][0])
        self.assertEqual({method for path, method, _ in self.notion.calls if "query" not in path}, {"GET"})
        self.grant("can_edit_library", "can_edit_meetings", "can_edit_notion", "can_delete")
        self.assertIn("notion_descriptions", self.names())  # reading
        for name in ("task_link_description", "task_unlink_description"):
            self.assertNotIn(name, self.names())
            self.refused(name, "unavailable", id=task, description=toggle)

    def test_the_list_of_tasks_in_notion_and_taking_a_task_from_it(self):
        self.refused("task_take_from_notion", "Set the next meeting first", description="Protocol", person="clara")
        self.call("meeting_schedule", at=moscow(10)[:16])
        before = self.call("task_source_get")
        self.assertIsNone(before["source"])
        page = next(item for item in before["choices"] if item["id"] == PAGE)
        self.assertEqual(self.call("task_source_set", source=PAGE)["source"], {"id": PAGE, "title": page["title"]})
        self.assertEqual(self.call("task_source_get")["source"], {"id": PAGE, "title": page["title"]})
        for item in before["choices"]:  # each one can be chosen by its id
            self.assertEqual(self.call("task_source_set", source=item["id"])["source"]["id"], item["id"])
        self.refused("task_source_set", "task_source_get", source=SECRET_PAGE)
        self.refused("task_source_set", "task_source_get", source="Absent")
        # Taken twice it is one task; the second person joins it.
        task = self.call("task_take_from_notion", description="protoc", person="clara")
        self.assertEqual((task["text"], task["described_in_notion"][0]["id"]), ("Protocol", self.notion.toggle))
        self.assertEqual(
            self.call("task_take_from_notion", description=self.notion.toggle, person="clara")["id"], task["id"]
        )
        both = self.call("task_take_from_notion", description="Protocol", person="alice")
        self.assertEqual((both["id"], len(both["together_with"])), (task["id"], 1))
        self.assertEqual(len(self.call("meeting_get")["tasks"]["Clara"]), 1)
        self.refused("task_take_from_notion", "No such person", description="Protocol", person="nobody else")
        self.refused("task_take_from_notion", "notion_descriptions", description="Absent", person="clara")
        self.refused(
            "task_take_from_notion", "not found", description=self.notion.toggle, person="clara", page=SECRET_PAGE
        )
        self.assertEqual({method for path, method, _ in self.notion.calls if "query" not in path}, {"GET"})
        self.grant("can_edit_library", "can_edit_meetings", "can_edit_notion", "can_delete")
        self.assertLessEqual({"task_source_get", "task_result_history"}, set(self.names()))
        for name in ("task_source_set", "task_take_from_notion", "task_result_restore"):
            self.assertNotIn(name, self.names())

    def test_library_sections_and_papers(self):
        a, b, c = [self.paper(name) for name in ("Attention", "Grounding", "Tokens")]
        made = self.call("library_section_add", name="Methods")
        self.refused("library_section_add", "already", name="METHODS")
        self.call("library_move_papers", ids=[a, b], section="Vision", create=True)
        order = lambda view: [section["name"] for section in view["sections"]]
        self.assertEqual(
            order(self.call("library_section_move", section="Vision", direction="left")), ["Vision", "Methods"]
        )
        self.assertEqual(order(self.call("library_section_move", section="Vision", position=2)), ["Methods", "Vision"])
        self.assertEqual(
            order(self.call("library_section_rename", section=str(made["created"]), name="Theory")),
            ["Theory", "Vision"],
        )
        self.assertEqual(self.call("library_sections")["without_section"], 1)
        self.assertEqual([paper["id"] for paper in self.call("library_list")["papers"]], [c, b, a])
        self.assertEqual(self.call("library_list", section="visi", query="ground")["count"], 1)
        self.assertEqual(self.call("library_list", section="none")["papers"][0]["id"], c)
        self.refused("library_list", "No section", section="Absent")
        self.assertEqual(
            [
                paper["status"]
                for paper in self.call("library_mark", ids=[a, c], status="work", needs_viz=True)["papers"]
            ],
            ["in work", "in work"],
        )
        self.assertEqual(self.call("library_list", needs_viz=True, status="work")["count"], 2)
        self.refused("library_mark", "status or needs_viz", ids=[a])
        paper = self.call(
            "library_update", id=a, year="2017", note="Read $x$", authors="Vaswani", section="Theory", status=""
        )
        self.assertEqual(
            (paper["year"], paper["note"], paper["section"], paper.get("status")), (2017, "Read $x$", "Theory", None)
        )
        paper = self.call("library_update", id=a, year="", section="none")
        self.assertEqual((paper["year"], paper["section"]), (None, None))
        self.refused("library_update", "year", id=a, year="soon")
        self.refused("library_update", "", id=a, title="Stale", base_rev=1)
        self.assertEqual(self.call("library_get", paper_id=a)["title"], "Attention")
        self.assertEqual(self.call("library_section_delete", section="Vision")["without_section"], 3)
        self.call("library_move_papers", ids=[b], section="Theory")
        self.assertEqual(
            self.call("library_section_delete", section="Theory", delete_papers=True)["without_section"], 2
        )
        self.call("library_delete_papers", ids=[c])
        self.assertEqual(self.call("library_delete", id=a), {"deleted": a})
        self.refused("library_get", "", id=a)

    def test_adding_from_arxiv_and_notion(self):
        found = [
            {
                "arxiv_id": "1706.03762",
                "title": "Attention Is All You Need",
                "authors": "Vaswani",
                "year": 2017,
                "abstract": "a" * 900,
            }
        ]
        with patch("nextstack.library_writes.arxiv_search", return_value=found):
            result = self.call("arxiv_search", query="attention")["results"][0]
            self.assertEqual((result["in_library"], len(result["abstract"])), (False, 601))
            paper = self.call("library_add", source="1706.03762", section="New section", note="From the agent")
            self.assertEqual(
                (paper["section"], paper["note"], paper["arxiv"]), ("New section", "From the agent", "1706.03762")
            )
            self.assertIn(
                f"#library/{paper['id']}",
                self.refused("library_add", f"paper #{paper['id']}", source="https://arxiv.org/abs/1706.03762"),
            )
            self.assertTrue(self.call("arxiv_search", query="attention")["results"][0]["in_library"])
        self.refused("library_add", "arXiv id or link", source="something")
        self.assertEqual(self.call("notion_papers")["missing"], 3)
        self.assertEqual(self.call("notion_table_setup", table="Articles")["setup"], {"articles": True})
        self.refused("notion_table_setup", "No column “Nothing”", table="Articles", title="Nothing")
        self.assertEqual(
            self.call("notion_table_setup", table="Articles", articles=False, note="Comment")["setup"],
            {"articles": False, "note": "Comment"},
        )
        self.assertEqual(
            (self.call("notion_papers")["rows"], self.call("notion_tables")["tables"][0]["setup"]),
            ([], {"articles": False, "note": "Comment"}),
        )
        self.call("notion_table_setup", table="Articles", articles=True, note="")
        self.assertEqual(self.call("notion_papers")["missing"], 3)
        self.refused("library_add_from_notion", "Give a row")
        self.refused("library_add_from_notion", "No such row", row="Nothing")
        from nextstack.library_text import LibError

        with patch(
            "nextstack.library_writes.download_pdf", side_effect=LibError(502, "The site does not give the file")
        ):
            added = self.call("library_add_from_notion", row="Paper 1")
            self.assertEqual([item["title"] for item in added["added"]], ["Paper 1"], added)
            self.assertEqual(len(self.call("library_add_from_notion", all=True)["added"]), 2)
        self.assertEqual(self.call("notion_papers")["missing"], 0)
        self.assertEqual(self.call("library_list", section="Articles")["count"], 3)

    def test_markdown_documents(self):
        paper = self.paper("With notes")
        self.refused("library_md_get", "", id=paper)
        self.assertEqual(self.call("library_md_set", id=paper, text="# One\nalpha")["rev"], 1)
        self.assertEqual(
            self.call("library_md_edit", id=paper, edits=[{"old": "alpha", "new": "beta"}], base_rev=1)["rev"], 2
        )
        self.refused("library_md_edit", "occurs 0 times", id=paper, edits=[{"old": "alpha", "new": "x"}])
        self.refused("library_md_edit", "now at rev 2", id=paper, edits=[{"old": "beta", "new": "x"}], base_rev=1)
        self.refused("library_md_set", "now at rev 2", id=paper, text="Lost", base_rev=1)
        self.assertEqual(self.call("library_md_set", id=paper, text="# One\nbeta", title="Renamed")["title"], "Renamed")
        self.assertEqual([version["rev"] for version in self.call("library_md_history", id=paper)["versions"]], [2, 1])
        self.assertEqual(self.call("library_md_get", id=paper, rev=1)["text"], "# One\nalpha")
        self.assertEqual(self.call("library_md_restore", id=paper, rev=1)["rev"], 3)
        self.assertEqual(self.call("library_md_get", id=paper)["text"], "# One\nalpha")
        self.assertEqual(self.call("library_get", id=paper)["document"]["rev"], 3)
        self.call(
            "library_md_set",
            id=paper,
            text="""## Methods
| Work | Where |
|---|---|
| Alpha | https://example.org/alpha.pdf |
| Beta | [pdf](https://example.org/beta.pdf) |

## Code
| Repo | Link |
|---|---|
| Gamma | https://github.com/a/gamma |""",
            base_rev=3,
        )
        tables = self.call("library_md_tables", id=paper)["tables"]
        self.assertEqual([[row["title"] for row in table["articles"]] for table in tables], [["Alpha", "Beta"], []])
        self.refused("library_md_table_setup", "Which table?", id=paper, articles=True)
        self.refused("library_md_table_setup", "no column", id=paper, table="Code", title="Nothing")
        self.refused("library_md_table_setup", "Nothing to change", id=paper, table="Code")
        self.assertEqual(
            [
                row["title"]
                for row in self.call("library_md_table_setup", id=paper, table="Code", articles=True)["articles"]
            ],
            ["Gamma"],
        )
        # Somebody saves between the reading and the writing of the agent: both changes stay.
        from nextstack.mcp_tools import library as tools

        read, state = tools.md_tables, {"times": 0}

        async def slow(site, number):
            found = await read(site, number)
            state["times"] += 1
            if state["times"] == 1:
                code = found[1]
                await site.send(
                    "PUT", f"/library/{number}/md/tables/{code['id']}/columns", {**code["setup"], "note": "Repo"}
                )
            return found

        with patch.object(tools, "md_tables", slow):
            self.assertEqual(
                self.call("library_md_table_setup", id=paper, table="Code", articles=False, title="Repo")["setup"],
                {"articles": False, "title": "Repo", "note": "Repo"},
            )
        self.refused("library_add_from_md", "Give a row", id=paper)
        self.refused("library_add_from_md", "No such row", id=paper, row="Gamma")
        from nextstack.library_text import LibError

        with patch(
            "nextstack.library_writes.download_pdf", side_effect=LibError(502, "The site does not give the file")
        ):
            self.assertEqual(
                [item["title"] for item in self.call("library_add_from_md", id=paper, row="Alpha")["added"]], ["Alpha"]
            )
            self.assertEqual(
                [item["title"] for item in self.call("library_add_from_md", id=paper, all=True)["added"]], ["Beta"]
            )
        self.assertEqual(
            [bool(row["in_library"]) for row in self.call("library_md_tables", id=paper)["tables"][0]["articles"]],
            [True, True],
        )
        self.refused("library_add_from_md", "Already in the library", id=paper, row="Alpha")
        self.assertEqual(self.call("library_md_delete", id=paper), {"deleted_document_of": paper})
        made = self.call("library_md_set", text="# Черновик\n$x$", section="Drafts")
        self.assertEqual((made["created"], made["title"]), (True, "Черновик"))
        self.assertEqual(self.call("library_list", section="Drafts")["count"], 1)

    def test_which_articles_of_a_table_are_added(self):
        """One row is one article, and rows that fail do not hold the others."""
        from nextstack.library_text import LibError

        names = [f"Row {index:02}" for index in range(25)]
        rows = "".join(f"| {name} | https://example.org/{name[4:]}.pdf |\n" for name in names)
        text = (
            f"# T\n## One\n| Paper | Link |\n|---|---|\n{rows}## Two\n| Paper | Link |\n|---|---|\n| Attention maps | https://example.org/maps.pdf |\n"
            "| Attention heads | https://example.org/heads.pdf |\n| Same | https://example.org/same-1.pdf |\n| Same | https://example.org/same-2.pdf |\n"
        )
        paper = self.call("library_md_set", text=text)["id"]
        count = self.call("library_list")["count"]
        one, two = self.call("library_md_tables", id=paper)["tables"]
        self.assertNotEqual(one["id"], two["id"])
        self.assertIn(
            "https://example.org/heads.pdf",
            self.refused("library_add_from_md", "Which one?", id=paper, row="Attention"),
        )
        self.assertIn(
            "https://example.org/same-2.pdf", self.refused("library_add_from_md", "Which one?", id=paper, row="same")
        )
        self.assertEqual(self.call("library_list")["count"], count)
        fail = patch("nextstack.library_writes.download_pdf", side_effect=LibError(400, "No such site"))
        with fail:
            first = self.call("library_add_from_md", id=paper, table="One", all=True)
            self.assertEqual(
                (first["added"], [row["title"] for row in first["failed"]], first["left"]), ([], names[:20], 5)
            )
        with patch(
            "nextstack.library_writes.download_pdf", side_effect=LibError(502, "The site does not give the file")
        ):
            second = self.call("library_add_from_md", id=paper, table="One", all=True, after=first["next_after"])
            self.assertEqual(
                ([row["title"] for row in second["added"]], second["failed"], "left" in second), (names[20:], [], False)
            )
            self.assertEqual(
                [
                    row["title"]
                    for row in self.call("library_add_from_md", id=paper, row="https://www.example.org/same-2.pdf/")[
                        "added"
                    ]
                ],
                ["Same"],
            )
            self.assertEqual(
                [row["title"] for row in self.call("library_add_from_md", id=paper, row="heads")["added"]],
                ["Attention heads"],
            )
        self.refused("library_add_from_md", "Already in the library", id=paper, row="Attention heads")
        # The same address written in another way is the same article.
        self.call(
            "library_md_edit",
            id=paper,
            edits=[{"old": "https://example.org/heads.pdf", "new": "https://www.example.org/heads.pdf/?utm_source=x"}],
        )
        heads = self.call("library_md_tables", id=paper)["tables"][1]["articles"][1]
        self.assertEqual((heads["title"], bool(heads["in_library"])), ("Attention heads", True))
        self.refused(
            "library_add_from_md", "document has changed", id=paper, table="One", all=True, after=first["next_after"]
        )

    def test_visualizations(self):
        paper = self.paper("With slides")
        self.call("library_mark", ids=[paper], needs_viz=True)
        style = {"style": "blacklodge-2026-12"}
        self.assertIn("blacklodge-2026-12", self.call("library_viz_guide"))
        self.refused("library_viz_set", "library_viz_guide first", id=paper, html=viz_file("a", "b", "c"))
        self.refused("library_viz_set", "slide format", id=paper, html="<html></html>", **style)
        made = self.call(
            "library_viz_set",
            id=paper,
            title="VISTA: как работает",
            html=viz_file("a", "b", "c"),
            note="Первая",
            **style,
        )
        self.assertEqual((made["rev"], made["slides"]), (1, ["a", "b", "c"]))
        self.assertTrue(made["style_warnings"])
        self.assertEqual(self.call("library_list", needs_viz=True)["count"], 0)
        where = {"id": paper, "viz_id": made["viz_id"]}
        put = self.call(
            "library_viz_slide_put",
            **where,
            slide="d",
            code="slide({title: 'd', dur: 12});",
            after="a",
            base_rev=1,
            **style,
        )
        self.assertEqual((put["rev"], put["slides"]), (2, ["a", "d", "b", "c"]))
        self.refused(
            "library_viz_slide_put", "now at rev 2", **where, slide="d", code="slide({});", base_rev=1, **style
        )
        self.assertEqual(
            self.call("library_viz_edit", **where, slide="d", edits=[{"old": "'d'", "new": "'Идея'"}], **style)["rev"],
            3,
        )
        self.refused("library_viz_edit", "", **where, edits=[{"old": "dur: 12", "new": "dur: 9"}], **style)
        self.assertEqual(
            self.call("library_viz_slide_move", **where, slide="c", before="a")["slides"], ["c", "a", "d", "b"]
        )
        self.assertEqual(self.call("library_viz_slide_delete", **where, slide="b")["slides"], ["c", "a", "d"])
        view = self.call("library_viz_get", **where, slide="d")
        self.assertEqual(
            (view["rev"], view["code"], view["title"]), (5, "slide({title: 'Идея', dur: 12});", "VISTA: как работает")
        )
        self.refused("library_viz_get", "there are: c, a, d", **where, slide="zz")
        self.assertEqual(self.call("library_viz_get", **where, rev=1, full=True)["html"], viz_file("a", "b", "c"))
        self.assertEqual(self.call("library_viz_restore", **where, rev=1)["slides"], ["a", "b", "c"])
        history = self.call("library_viz_history", **where)["versions"]
        self.assertEqual(
            [(item["rev"], item["note"]) for item in (history[0], history[-1])], [(6, "restored rev 1"), (1, "Первая")]
        )
        self.assertEqual(self.call("library_viz_set", **where, title="Новое")["title"], "Новое")
        self.assertEqual(
            self.call("library_viz_set", **where, html=viz_file("a", "b", "c"), **style)["note"], "Nothing changed"
        )
        self.assertEqual(
            self.call("library_get", id=paper)["visualizations"], [{"id": made["viz_id"], "title": "Новое", "rev": 6}]
        )
        self.call("library_viz_delete", **where)
        self.refused("library_viz_get", "No such visualization", **where)
        big = viz_file("a", "b", "c").replace("</body>", "<!--" + "x" * (5 * 1024 * 1024) + "--></body>")
        self.assertEqual(self.call("library_viz_set", id=paper, title="Big", html=big, **style)["size"], len(big))

    def test_notion_pages(self):
        self.assertEqual(
            self.call("notion_pages"),
            {"pages": [{"id": PAGE, "title": "Research notebook", "table": False, "icon": None}]},
        )
        text = self.call("notion_read", page="notebook")
        for part in (
            "# Experiment log",
            "**Notes and measurements**",
            "- [x] Save the report",
            "  Three repeated runs",
            "$$E = mc^2$$",
            "| Baseline | 50 ms |",
            "**Table: Articles**",
            "[page: Private drafts (",
        ):
            self.assertIn(part, text)
        self.assertNotIn("Drafts\n", text)
        self.refused("notion_read", "not found", page=SECRET_PAGE)
        self.assertEqual(
            self.call("notion_search", query="BASELINE")["matches"][0]["lines"],
            ["- Collect baselines", "| Baseline | 50 ms |"],
        )
        markdown = "# План\n- [x] сделано\n1. первый\n> цитата\n---\n```python\nprint(1)\n\nx = 2\n```\nТекст **важно** и $x^2$"
        self.assertEqual(self.call("notion_append", page=PAGE, markdown=markdown)["added_blocks"], 7)
        text = self.call("notion_read", page=PAGE)
        self.assertIn(
            "# План\n- [x] сделано\n1. первый\n> цитата\n---\n```python\nprint(1)\n\nx = 2\n```\nТекст **важно** и $x^2$",
            text,
        )
        # A formula on its own lines is read and written in the same words.
        formulas = "$$a^2 + b^2$$\n$$\n\\sum_i x_i\n$$\nНа $5 больше"
        self.assertEqual(self.call("notion_append", page=PAGE, markdown=formulas)["added_blocks"], 3)
        self.assertIn("$$a^2 + b^2$$\n$$\\sum_i x_i$$\nНа $5 больше", self.call("notion_read", page=PAGE))
        wide = "$$\\begin{aligned}\na &= b \\\\\n\n  c &= d\n\\end{aligned}$$\nafter"
        self.assertEqual(self.call("notion_append", page=PAGE, markdown=wide)["added_blocks"], 2)
        self.assertIn(
            "$$\\begin{aligned}\na &= b \\\\\n\n  c &= d\n\\end{aligned}$$\nafter", self.call("notion_read", page=PAGE)
        )
        # A formula that is not closed would swallow everything below it. Nothing is written.
        there = (len(self.notion.order[PAGE]), len(self.notion.order))
        for text, line in (
            ("# Plan\n$$\nx = 1\n\nThe rest of the document, $$y$$ too.\n", 2),
            ("$$\nx\n$$\n\n$$", 5),
            ("$$\n\n", 1),
        ):
            self.refused("notion_append", f"on line {line} has no closing", page=PAGE, markdown=text)
            self.refused("notion_create_page", f"on line {line} has no", parent=PAGE, title="No", markdown=text)
        self.assertEqual((len(self.notion.order[PAGE]), len(self.notion.order)), there)
        # A code block goes on to the end, as in Markdown, and dollars in a sentence stay what they are.
        self.assertEqual(self.call("notion_append", page=PAGE, markdown="```\none\n$$\n\ntwo")["added_blocks"], 1)
        self.assertIn("```plain text\none\n$$\n\ntwo\n```", self.call("notion_read", page=PAGE))
        self.assertEqual(self.call("notion_append", page=PAGE, markdown="$$ is money\nand so on")["added_blocks"], 2)
        self.call("notion_append", page=PAGE, markdown="\n".join(f"line {i}" for i in range(150)))
        self.refused("notion_append", "at most 300", page=PAGE, markdown="x\n" * 301)
        self.refused("notion_append", "Nothing to add", page=PAGE, markdown=" \n")
        made = self.call("notion_create_page", parent="Research notebook", title="Протокол", markdown="Шаг\n" * 120)
        self.assertEqual(len(self.notion.order[made["id"]]), 120)
        self.assertIn("Шаг", self.call("notion_read", page=made["id"]))
        self.assertEqual(self.call("notion_append", page=made["url"], markdown="Ещё")["page"], "Протокол")
        self.assertEqual(self.call("notion_sync")["pages"], 1)

    def test_the_order_of_notion_tabs(self):
        tabs = self.call("notion_tabs", page="notebook")["tabs"]
        self.assertGreater(len(tabs), 2)
        self.assertEqual(tabs[-1], {"id": "text", "title": "Text"})
        self.assertEqual([tab["id"] for tab in self.call("notion_tabs")["tabs"]], [PAGE])
        moved = self.call("notion_order_tabs", page="notebook", tabs=["text", tabs[1]["id"]])["tabs"]
        self.assertEqual(moved, [tabs[-1], tabs[1], *[tab for tab in tabs[:-1] if tab != tabs[1]]])
        self.assertEqual(self.call("notion_tabs", page=PAGE)["tabs"], moved)
        self.assertEqual(
            self.call("notion_order_tabs", tabs=["Research notebook"])["tabs"],
            [{"id": PAGE, "title": "Research notebook"}],
        )
        self.refused("notion_order_tabs", "notion_tabs", page=PAGE, tabs=["Absent"])
        self.refused("notion_order_tabs", "not found", page=SECRET_PAGE, tabs=["text"])
        self.assertEqual(
            {method for path, method, _ in self.notion.calls if "query" not in path}, {"GET"}
        )  # Notion itself is not changed
        self.grant("can_edit_library", "can_edit_meetings", "can_edit_tasks", "can_delete")
        self.assertIn("notion_tabs", self.names())
        self.assertNotIn("notion_order_tabs", self.names())

    def test_parts_of_a_notion_page_are_rewritten(self):
        """A grey box and a simple table at the top go, a new text comes in their place."""
        fake, listed = self.notion, lambda: self.call("notion_blocks", page="notebook")["blocks"]
        box = fake.add(
            PAGE,
            "callout",
            {
                "rich_text": [{"type": "text", "plain_text": "Old plan", "text": {"content": "Old plan"}}],
                "color": "gray_background",
            },
            after=fake.heading,
        )
        before = listed()
        self.assertEqual(
            [(block["type"], block["text"]) for block in before[:2]],
            [("heading_1", "Experiment log"), ("callout", "Old plan")],
        )
        table = next(block for block in before if block["type"] == "table")
        self.assertEqual((table["id"], table["text"], table["rows"]), (fake.table, "Method / Result", 2))
        self.assertEqual(
            self.call("notion_edit_block", page=PAGE, block=box, text="**New** plan", old_text="Old plan")["text"],
            "**New** plan",
        )
        self.refused(
            "notion_edit_block", "Now it is: **New** plan", page=PAGE, block=box, text="Mine", old_text="Old plan"
        )
        self.assertEqual(
            self.call(
                "notion_insert",
                page=PAGE,
                after="start",
                markdown="# Top\n| a | b |\n|---|---|\n| **1** | x \\| y |\nEnd",
            )["added_blocks"],
            3,
        )
        self.call("notion_insert", page=PAGE, after=box, markdown="\n".join(f"line {i}" for i in range(150)))
        now = listed()
        self.assertEqual(
            [(block["type"], block["text"]) for block in now[:5]],
            [
                ("heading_1", "Top"),
                ("table", "a / b"),
                ("paragraph", "End"),
                ("heading_1", "Experiment log"),
                ("callout", "New plan"),
            ],
        )
        self.assertEqual([block["text"] for block in now[5:155]], [f"line {i}" for i in range(150)])
        self.assertIn("| a | b |\n|---|---|\n| **1** | x / y |\nEnd", self.call("notion_read", page=PAGE))
        # Nothing goes when one of the blocks may not go.
        database = next(block["id"] for block in now if block["type"] == "child_database")
        holder = fake.add(PAGE, "toggle", {"rich_text": []})
        fake.add(holder, "child_page", {"title": "Inside"})
        for bad, why in (
            (database, "notion_table_delete"),
            (fake.child_page, "holds a page"),
            (holder, "holds a page"),
            (str(uuid4()), "Not on this page"),
            (fake.secret, "Not on this page"),
            ("box", "not an id"),
        ):
            self.refused("notion_delete_blocks", why, page=PAGE, blocks=[box, bad])
        self.assertFalse(fake.blocks[box]["in_trash"])
        gone = self.call("notion_delete_blocks", page=PAGE, blocks=[box, fake.table, fake.toggle, fake.nested])[
            "deleted"
        ]
        self.assertEqual([block["id"] for block in gone], [box, fake.table, fake.toggle])
        self.assertFalse({box, fake.table, fake.nested} & {block["id"] for block in listed()})
        self.refused("notion_insert", "deleted", page=PAGE, after=box, markdown="x")
        self.refused("notion_insert", "", page=PAGE, after=fake.secret, markdown="x")
        self.call("notion_restore_blocks", page=PAGE, blocks=[box, fake.toggle])
        self.assertTrue({box, fake.nested} <= {block["id"] for block in listed()})
        self.grant("can_edit_notion")
        self.assertIn("notion_insert", self.names())
        self.assertNotIn("notion_delete_blocks", self.names())

    def test_choosing_pages_is_a_right_of_its_own(self):
        with patch.dict(
            os.environ,
            {
                "BLACKLODGE_NOTION_WORKSPACES": json.dumps(
                    {str(self.team): {"token_env": "MCP_TOOLS_NOTION", "discover": True}}
                )
            },
        ):
            chooses = {"notion_page_choices", "notion_choose_pages"}
            self.grant("can_edit_notion", "can_delete")
            self.assertFalse(chooses & self.names())
            self.assertEqual([one["name"] for one in self.call("notion_connections")], ["html"])
            closed = f"{self.base}/notion/connections/{self.call('notion_connections')[0]['id']}/pages"
            self.grant(
                "can_choose_notion", user={"X-Test-User": "tools-alice"}
            )  # the person behind it may not choose either
            self.refused("notion_page_choices", "Only the owner and admins")
            grant = self.grant("can_choose_notion")
            self.assertTrue(chooses <= self.names())
            pages = {page["title"]: page for page in self.call("notion_page_choices")["pages"]}
            self.assertEqual((pages["Secret"]["shown"], pages["Private drafts"]["inside"]), (True, "Notebook"))
            done = self.call(
                "notion_choose_pages",
                changes=[{"page": "Secret", "shown": False}, {"page": "Private drafts", "read_only": True}],
            )
            self.assertEqual(
                {page["title"]: (page["shown"], page["read_only"]) for page in done["changed"]},
                {"Secret": (False, False), "Private drafts": (True, True)},
            )
            self.assertEqual([page["title"] for page in self.call("notion_pages")["pages"]], ["Notebook"])
            self.refused("notion_read", "", page=SECRET_PAGE)
            self.assertEqual(self.call("notion_choose_pages", show_new=False)["show_new"], False)
            self.assertEqual([page["title"] for page in self.call("notion_pages")["pages"]], ["Notebook"])
            self.refused("notion_choose_pages", "Nothing to change")
            self.refused("notion_choose_pages", "give shown or read_only", changes=[{"page": "Secret"}])
            self.refused("notion_choose_pages", "No Notion page", changes=[{"page": "Nowhere", "shown": True}])
            self.grant("can_edit_notion", "can_delete")
            self.refused("notion_append", "only for reading", page=self.notion.child_page, markdown="Mine")
            # On the site only the person who connected the agent gives it more, and an open grant shows it.
            change = lambda user, **more: (
                self.client.patch(
                    f"{self.base}/mcp-grants/{grant}", headers=user, json={"label": "Agent", **more}
                ).status_code
            )
            shown = lambda: next(
                one
                for one in self.client.get(self.base + "/mcp-grants", headers=self.user).json()
                if one["id"] == grant
            )["can_choose_notion"]
            self.assertEqual((change(self.user), shown()), (204, False))
            self.assertEqual((change(self.user, can_choose_notion=True), shown()), (204, True))
            self.assertEqual(change({"X-Test-User": "tools-alice"}), 404)
            self.assertEqual(self.client.get(closed, headers={"X-Test-User": "tools-alice"}).status_code, 403)

    def test_notion_tables(self):
        table = self.call("notion_tables")["tables"][0]
        self.assertEqual((table["id"], table["rows"]), (DATA_SOURCE, 3))
        self.assertIn("Name (title)", table["columns"])
        self.assertEqual(self.call("notion_table_read", table="articles", query="comment 2")["count"], 1)
        self.assertTrue(self.call("notion_table_read", table=DATA_SOURCE, limit=1)["more"])
        rows = [{"name": "Added", "Score": 1.5, "Tags": ["a", "b"], "Read": True}, {"Name": "2*3*4", "Comment": "$5"}]
        added = self.call("notion_table_add_rows", table="Articles", rows=rows)["added"]
        values = {row["id"]: row["values"] for row in self.call("notion_table_read", table="Articles")["rows"]}
        self.assertEqual(
            [values[added[0]["id"]][key] for key in ("Name", "Score", "Tags", "Read")], ["Added", "1.5", "a, b", "✓"]
        )
        self.assertEqual([values[added[1]["id"]][key] for key in ("Name", "Comment")], ["2*3*4", "$5"])
        zero = self.call("notion_table_add_rows", table="Articles", rows=[{"Name": "Zero", "Comment": 0, "Score": 0}])
        zero = zero["added"][0]["id"]
        values = {row["id"]: row["values"] for row in self.call("notion_table_read", table="Articles")["rows"]}
        self.assertEqual([values[zero][key] for key in ("Comment", "Score")], ["0", "0"])
        self.call("notion_table_delete_rows", table="Articles", rows=[zero])
        calls = len(self.notion.calls)
        for bad, words in (
            ({"Nope": 1}, "No column"),
            ({"Score": "many"}, "Score: Not a number"),
            ({"Score": "1e400"}, "Score: Not a number"),
            ({"Total": 1}, "cannot be written"),
        ):
            self.refused("notion_table_add_rows", words, table="Articles", rows=[{"Name": "Good"}, bad])
        self.assertFalse([call for call in self.notion.calls[calls:] if call[0] == "pages"])
        self.call(
            "notion_table_update_rows",
            table="Articles",
            changes=[
                {"row": "Added", "values": {"Score": None, "Read": False}},
                {"row": added[1]["url"], "values": {"Name": "Renamed"}},
            ],
        )
        values = {row["id"]: row["values"] for row in self.call("notion_table_read", table="Articles")["rows"]}
        self.assertEqual((values[added[0]["id"]]["Score"], values[added[1]["id"]]["Name"]), ("", "Renamed"))
        self.refused(
            "notion_table_update_rows",
            "no row with that title",
            table="Articles",
            changes=[{"row": "Zed", "values": {"Score": 1}}],
        )
        self.refused(
            "notion_table_update_rows",
            "",
            table="Articles",
            changes=[{"row": self.notion.secret, "values": {"Score": 1}}],
        )
        self.assertEqual(
            self.call("notion_table_delete_rows", table="Articles", rows=["Renamed", added[0]["id"]])["deleted"], 2
        )
        made = self.call(
            "notion_table_create",
            parent="Research notebook",
            title="Results",
            title_column="Run",
            columns=[
                {"name": "Kind", "type": "select", "options": ["base", "ours"]},
                {"name": "Acc", "type": "number"},
            ],
            rows=[{"Run": "one", "Kind": "base", "Acc": 0.5}],
        )
        self.assertEqual((made["rows_added"], made["columns"]), (1, ["Run", "Kind", "Acc"]))
        self.refused(
            "notion_table_create", "different", parent=PAGE, title="Bad", columns=[{"name": "name", "type": "text"}]
        )
        changed = self.call(
            "notion_table_change",
            table="Results",
            title="Runs",
            add_columns=[{"name": "Note", "type": "text"}],
            rename_columns={"acc": "Accuracy"},
            set_options={"Kind": ["base", "ours", "new"]},
        )
        self.assertEqual((changed["table"], changed["changed"]), ("Runs", ["columns", "title"]))
        self.assertEqual(
            set(changed["columns"]), {"Run (title)", "Kind (select)", "Accuracy (number)", "Note (rich_text)"}
        )
        self.refused("notion_table_change", "title column", table="Runs", delete_columns=["Run"])
        rights = [name for name in RIGHTS if name != "can_delete"]
        self.grant(*rights)
        self.refused("notion_table_change", "may not delete", table="Runs", delete_columns=["Note"])
        self.refused("notion_table_change", "Kind: new", table="Runs", set_options={"Kind": ["base", "ours"]})
        self.refused("notion_table_delete", "unavailable", table="Runs")
        self.grant()
        self.call("notion_table_change", table="Runs", delete_columns=["Note"])
        self.call("notion_table_delete", table=made["id"])
        self.assertEqual([table["title"] for table in self.call("notion_tables")["tables"]], ["Articles"])

    def test_many_notion_writes_say_how_far_they_got(self):
        send, left = self.notion.send, [2]

        def failing(token, path, method="GET", body=None):
            from fastapi import HTTPException

            if path == "pages":
                if not left[0]:
                    raise HTTPException(429, "Notion rate limit. Try again shortly.")
                left[0] -= 1
            return send(token, path, method, body)

        with patch.object(self.notion, "send", failing):
            from fastapi.testclient import TestClient

            from nextstack.api import create_app

            with TestClient(create_app(notion_transport=failing), base_url="http://127.0.0.1:8091") as self.client:
                self.refused(
                    "notion_table_add_rows",
                    "2 of 3, then Notion refused",
                    table="Articles",
                    rows=[{"Name": name} for name in "abc"],
                )
