"""Operations carried over from the first version of the site: success, stale data, other teams and retries."""

from __future__ import annotations

import hashlib
import json
import os
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.parse import quote, urlencode
from uuid import uuid4
from zoneinfo import ZoneInfoNotFoundError

from nextstack.library_text import LibError
from nextstack.paper_similarity import PIPELINE

if os.environ.get("BLACKLODGE_TEST_ADMIN_URL"):
    import psycopg
    from fastapi import HTTPException, Request
    from fastapi.testclient import TestClient

    from nextstack.api import Identity, create_app
    from nextstack.library_search import fuse
    from tests.team_keys import team_key

API = "/api/v2/workspaces"
HOUR = 3600_000


def from_now(hours):
    return int(time.time() * 1000) + int(hours * HOUR)


@unittest.skipUnless(os.environ.get("BLACKLODGE_TEST_ADMIN_URL"), "requires dedicated PostgreSQL")
class ParityCase(unittest.TestCase):
    """A fresh team with an owner, a member and a suspended member. 'visual-only' belongs to another team."""

    def setUp(self):
        self.enterContext(patch.dict(os.environ, BLACKLODGE_LANGUAGE="ru", BLACKLODGE_TIMEZONE="Europe/Moscow"))
        self.app = create_app(self.identity, accounts=self.accounts)
        self.client = self.enterContext(TestClient(self.app))
        self.team = self.call("POST", "", {"name": "Parity", "key": team_key()}, status=201, base=API)["id"]
        self.addCleanup(self.admin, "DELETE FROM workspaces WHERE id = %s", self.team)
        for user, active in (("mate", True), ("suspended", False)):
            self.admin(
                "INSERT INTO memberships (workspace_id, user_id, role, name, active) VALUES (%s,%s,'member',%s,%s)",
                self.team,
                user,
                user.title(),
                active,
            )

    @staticmethod
    def identity(request: Request):
        user = request.headers.get("X-Test-User")
        if not user:
            raise HTTPException(401)
        return Identity(id=user, name=user)

    @staticmethod
    def accounts(request, change=None):
        return []

    @staticmethod
    def admin(statement, *params):
        with psycopg.connect(os.environ["BLACKLODGE_TEST_ADMIN_URL"]) as db:
            cursor = db.execute(statement, params)
            return cursor.fetchall() if cursor.description else None

    def call(self, method, path, body=None, *, user="demo", status=200, base=None, **options):
        if method != "GET" and "content" not in options:
            options["json"] = {} if body is None else body
        headers = {"X-Test-User": user, **options.pop("headers", {})}
        base = f"{API}/{self.team}" if base is None else base
        response = self.client.request(method, base + path, headers=headers, **options)
        self.assertEqual(response.status_code, status, f"{method} {path}: {response.text[:400]}")
        if response.content and response.headers.get("content-type", "").startswith("application/json"):
            return response.json()
        return response

    def refuse_outsiders(self, method, path, body=None):
        for user in ("visual-only", "suspended"):
            self.call(method, path, body, user=user, status=404)

    def meeting(self, hours=48):
        return self.call("POST", "/meetings", {"scheduled_at": from_now(hours)}, status=201)["id"]

    def delete(self, path, status=204, **options):
        """Deletes a task, a point, a stage or a past meeting as somebody who sees it now."""
        kind, key = path.rsplit("/", 1)
        if kind == "/tasks":
            seen = next((task for task in self.call("GET", "/tasks") if task["id"] == key), {})
        elif kind == "/meetings":
            seen = next((entry for entry in self.call("GET", "/journal") if str(entry["id"]) == key), {})
        else:
            stages = self.call("GET", "/roadmap")
            seen = next(
                (
                    thing
                    for thing in (
                        stages if kind.endswith("stages") else [item for stage in stages for item in stage["items"]]
                    )
                    if str(thing["id"]) == key
                ),
                {},
            )
        return self.call(
            "DELETE",
            path,
            {name: seen[name] for name in ("state", "revision") if name in seen},
            status=status,
            **options,
        )

    def task(self, meeting, title="Review paper", **fields):
        return self.call(
            "POST", "/tasks", {"id": str(uuid4()), "title": title, "meeting_id": meeting, **fields}, status=201
        )


class ArxivWordsTests(unittest.TestCase):
    def test_words_that_arxiv_does_not_know_are_left_out(self):
        from nextstack.paper_sources import arxiv_words

        self.assertEqual(
            arxiv_words("Thinking with Visual Grounding: the Case of Vision-Language Models"),
            ["Thinking", "Visual", "Grounding", "Case", "Vision-Language", "Models"],
        )
        self.assertEqual(arxiv_words("to be or not to be"), ["to", "be", "or", "not", "to", "be"])


class StrangeValuesTests(ParityCase):
    def test_what_cannot_be_saved_is_refused_in_words(self):
        """A half of an emoji, a character that PostgreSQL does not take, a number longer than any ID, a broken address."""
        meeting = self.meeting()
        task = self.task(meeting)["id"]
        json_type = {"Content-Type": "application/json"}
        for body in (b'{"title":"\\ud83d","revision":1}', b'{"title":"\\ud83d","revision":"x"}'):
            refused = self.call("PATCH", f"/tasks/{task}/title", content=body, headers=json_type, status=422)
            self.assertTrue(refused["detail"])
        self.call("PATCH", "", {"name": "a\0b"}, status=422)
        self.call("POST", f"/meetings/{10**22}/finish", status=404)
        self.call("DELETE", f"/library/{2**63}", status=404)
        self.call("PUT", f"/tasks/{task}/links/{uuid4()}", {"url": "http://[abc"}, status=422)
        person = str(uuid4())
        self.call("POST", "/people", {"id": person, "name": "Ann"}, status=201)
        self.call("POST", "/people", {"id": person, "name": "Bob"}, status=409)
        self.assertEqual([item["title"] for item in self.call("GET", "/tasks")], ["Review paper"])


class AccountOfATabTests(ParityCase):
    def test_a_tab_of_one_person_cannot_write_as_another(self):
        meeting = self.meeting()
        body = {"id": str(uuid4()), "title": "Typed by demo", "meeting_id": meeting}
        self.call("POST", "/tasks", body, user="mate", headers={"X-Blacklodge-Account": "demo"}, status=401)
        self.assertEqual(self.call("GET", "/tasks"), [])
        self.call("POST", "/tasks", body, headers={"X-Blacklodge-Account": "demo"}, status=201)


class MeetingCorrectionTests(ParityCase):
    def test_past_times_are_refused(self):
        self.call("POST", "/meetings", {"scheduled_at": from_now(-1)}, status=400)
        at = from_now(5)
        meeting = self.call("POST", "/meetings", {"scheduled_at": at}, status=201)["id"]
        refused = self.call(
            "PATCH", f"/meetings/{meeting}", {"expected_at": at, "scheduled_at": from_now(-1)}, status=400
        )
        self.assertEqual(refused["detail"], "That time has already passed")
        self.call(
            "PATCH", f"/meetings/{meeting}", {"expected_at": at, "scheduled_at": from_now(24 * 366 * 6)}, status=400
        )
        self.assertEqual(self.call("GET", "/meetings")[0]["scheduled_at"], at)

    def test_a_meeting_closed_by_mistake_can_be_reopened(self):
        meeting = self.meeting()
        task = self.task(meeting)
        self.call("PATCH", f"/tasks/{task['id']}", {"done": True, "revision": 1})
        self.call("POST", f"/tasks/{task['id']}/roadmap")
        path = f"/meetings/{meeting}"
        self.call("POST", path + "/finish", status=204)
        self.assertEqual(self.call("GET", "/roadmap")[0]["status"], "done")
        self.refuse_outsiders("POST", path + "/reopen")
        for _ in range(2):
            self.call("POST", path + "/reopen", status=204)
        entry = self.call("GET", "/meetings")[0]
        self.assertEqual((entry["status"], entry["closed_at"]), ("active", None))
        self.assertEqual(self.call("GET", "/roadmap")[0]["status"], "now")
        self.call("POST", "/meetings/999/reopen", status=404)

        self.call("POST", path + "/finish", status=204)
        later = self.meeting(72)
        self.assertNotEqual(later, meeting)
        self.call("POST", path + "/reopen", status=409)

    def test_a_stage_is_named_by_the_calendar_of_the_site(self):
        at = 1924977600000 + 2 * HOUR  # already the first of January in Moscow, still five in the afternoon in New York
        with (
            patch.dict(os.environ, BLACKLODGE_LANGUAGE="en", BLACKLODGE_TIMEZONE="America/New_York"),
            TestClient(create_app(self.identity, accounts=self.accounts)) as other,
        ):
            self.client, own = other, self.client
            meeting = self.call("POST", "/meetings", {"scheduled_at": at}, status=201)["id"]
            self.task(meeting, "Read")
            self.assertEqual(self.call("GET", "/roadmap")[0]["title"], "Meeting of 31 December")
            self.client = own
        with (
            patch.dict(os.environ, BLACKLODGE_TIMEZONE="Mars/Base"),
            self.assertRaises(ZoneInfoNotFoundError),
            TestClient(create_app(self.identity)),
        ):
            pass

    def test_roadmap_entry_names_the_person_and_the_day(self):
        at = 1924977600000  # 1 January 2031, 00:00 in Moscow is still 31 December in UTC
        meeting = self.call("POST", "/meetings", {"scheduled_at": at - 4 * HOUR}, status=201)["id"]
        done = self.task(meeting, "Прочитать статью", assignee_user_id="mate")
        self.call("PATCH", f"/tasks/{done['id']}", {"done": True, "revision": 1})
        legacy = self.task(meeting, "x" * 300)
        self.admin("UPDATE tasks SET assignee_label = 'clara' WHERE id = %s", legacy["id"])
        self.call("PATCH", f"/tasks/{legacy['id']}", {"done": True, "revision": 1})
        self.task(meeting, "Unfinished")
        stage = self.call("GET", "/roadmap")[0]
        self.assertEqual(stage["title"], "Итоги 31 декабря")
        self.assertEqual(stage["items"][0]["text"], "Прочитать статью")
        self.assertEqual(stage["items"][1]["text"], "x" * 300)
        self.call("POST", f"/meetings/{meeting}/finish", status=204)
        self.assertEqual([item["done"] for item in self.call("GET", "/roadmap")[0]["items"]], [True, True, False])


class MeetingAndRoadmapEditingTests(ParityCase):
    def test_deleting_a_task_checks_its_revision(self):
        task = self.task(self.meeting())
        path = f"/tasks/{task['id']}"
        self.refuse_outsiders("DELETE", path, {"revision": 1})
        self.call("PATCH", path, {"done": True, "revision": 1})
        self.call("DELETE", path, {"state": task["state"]}, status=409)
        self.delete(path, user="mate")
        self.delete(path, status=404)

    def test_undo_start_over_and_deleting_a_past_meeting(self):
        first_at, moved_at = from_now(24), from_now(48)
        first = self.call("POST", "/meetings", {"scheduled_at": first_at}, status=201)["id"]
        path = f"/meetings/{first}"
        self.call("POST", path + "/undo", {"expected_at": first_at}, status=409)
        self.call("PATCH", path, {"expected_at": first_at, "scheduled_at": moved_at}, status=204)
        self.call("POST", path + "/undo", {"expected_at": first_at}, status=409)
        self.refuse_outsiders("POST", path + "/undo", {"expected_at": moved_at})
        self.call("POST", path + "/undo", {"expected_at": moved_at}, status=204)
        entry = self.call("GET", "/meetings")[0]
        self.assertEqual((entry["scheduled_at"], entry["reschedules"]), (first_at, []))
        self.call("DELETE", path, status=409)

        task, left = self.task(first), self.task(first, "Left")
        self.call("PATCH", f"/tasks/{task['id']}", {"done": True, "revision": 1})
        self.call("POST", path + "/replace", {"scheduled_at": from_now(-1)}, status=400)
        self.refuse_outsiders("POST", path + "/replace", {"scheduled_at": moved_at})
        second = self.call("POST", path + "/replace", {"scheduled_at": moved_at}, status=201)["id"]
        self.call("POST", path + "/replace", {"scheduled_at": moved_at}, status=409)
        self.assertEqual([m["status"] for m in self.call("GET", "/meetings")], ["active", "replaced"])
        self.refuse_outsiders("DELETE", path)
        self.delete(path)
        # What was done stands on Roadmap and stays there as a task without a meeting.
        self.assertEqual(
            {t["id"]: t["meeting_id"] for t in self.call("GET", "/tasks")}, {left["id"]: second, task["id"]: None}
        )

        # A deleted number is not given out again.
        self.call("POST", f"/meetings/{second}/finish", status=204)
        self.delete(f"/meetings/{second}")
        self.assertGreater(self.meeting(), second)

    def test_roadmap_points(self):
        stage = self.call(
            "POST", "/roadmap/stages", {"title": "Stage", "status": "now", "request_id": str(uuid4())}, status=201
        )["id"]
        points = f"/roadmap/stages/{stage}/items"
        self.refuse_outsiders("POST", points, {"text": "Point"})
        point = self.call("POST", points, {"text": " Point "}, status=201)["id"]
        path = f"/roadmap/items/{point}"
        self.refuse_outsiders("PATCH", path, {"done": True})
        self.call("PATCH", path, {"done": True}, status=204)
        for _ in range(2):
            self.call("PATCH", path, {"text": "New", "previous": "Point"}, status=204)
        self.call("PATCH", path, {"text": "Other", "previous": "Point"}, status=409)
        item = self.call("GET", "/roadmap")[0]["items"][0]
        self.assertEqual((item["text"], item["done"]), ("New", True))
        self.refuse_outsiders("DELETE", path)
        self.delete(path)
        self.delete(path, status=404)
        self.assertGreater(self.call("POST", points, {"text": "Next"}, status=201)["id"], point)


class RoadmapFollowsTasksTests(ParityCase):
    def stages(self):
        return self.call("GET", "/roadmap")

    def points(self, index=0):
        return [(item["text"], item["done"], item["synced"]) for item in self.stages()[index]["items"]]

    def test_points_follow_tasks_both_ways(self):
        meeting = self.meeting()
        self.assertEqual(self.stages(), [])
        task = self.task(meeting, "Read", assignee_user_id="mate")
        path = f"/tasks/{task['id']}"
        self.assertEqual((self.stages()[0]["status"], self.stages()[0]["synced"]), ("now", True))
        self.assertEqual(self.points(), [("Read", False, True)])
        task = self.call("PATCH", path, {"done": True, "revision": 1})
        task = self.call(
            "PATCH", path + "/title", {"title": "Read it", "revision": task["revision"], "assignee_user_id": "demo"}
        )
        self.assertEqual(self.points(), [("Read it", True, True)])

        item = f"/roadmap/items/{self.stages()[0]['items'][0]['id']}"
        self.call("PATCH", item, {"done": False}, status=204)
        self.call("PATCH", item, {"text": "Write", "previous": "Read it"}, status=204)
        changed = self.call("GET", "/tasks")[0]
        self.assertEqual((changed["title"], changed["done"]), ("Write", False))
        self.call("PATCH", path, {"done": True, "revision": task["revision"]}, status=409)  # the open page is stale now
        self.assertEqual(self.points(), [("Write", False, True)])
        self.call("PATCH", "/members/demo", {"action": "rename", "name": {"name": "Clara"}}, status=204)
        self.assertEqual(self.stages()[0]["items"][0]["assignee_label"], "Clara")
        self.delete(path)
        self.assertEqual(self.stages(), [])

    def test_stage_follows_the_meeting(self):
        at = 1924977600000
        meeting = self.call("POST", "/meetings", {"scheduled_at": at}, status=201)["id"]
        task = self.task(meeting, "Left")
        self.task(meeting, "Second")
        self.assertEqual(self.stages()[0]["title"], "Итоги 31 декабря")
        self.call("PATCH", f"/meetings/{meeting}", {"expected_at": at, "scheduled_at": at + 24 * HOUR}, status=204)
        self.assertEqual(self.stages()[0]["title"], "Итоги 1 января")
        stage = self.stages()[0]
        fields = {key: stage[key] for key in ("status", "period", "note", "revision")}
        self.call("PATCH", f"/roadmap/stages/{stage['id']}", {**fields, "title": "Our title"})
        self.call("POST", f"/meetings/{meeting}/undo", {"expected_at": at + 24 * HOUR}, status=204)
        self.assertEqual(self.stages()[0]["title"], "Our title")
        self.call("POST", f"/meetings/{meeting}/finish", status=204)
        self.call("PATCH", f"/tasks/{task['id']}", {"done": True, "revision": 1})
        self.call("POST", f"/meetings/{meeting}/reopen", status=204)
        self.assertEqual(self.stages()[0]["status"], "now")
        self.call("PATCH", f"/tasks/{task['id']}", {"done": False, "revision": 2})
        self.call("POST", f"/meetings/{meeting}/finish", status=204)
        self.assertEqual((self.stages()[0]["status"], len(self.points())), ("done", 2))

        following = self.meeting(24 * 400)
        self.assertEqual(len(self.stages()), 1)
        self.call("POST", f"/tasks/{task['id']}/carry", {"meeting_id": following, "revision": 3})
        self.assertEqual([[item["text"] for item in stage["items"]] for stage in self.stages()], [["Second"], ["Left"]])
        self.delete(f"/meetings/{meeting}")  # results outlive the journal entry
        self.assertEqual([(stage["title"], stage["synced"]) for stage in self.stages()][0], ("Our title", False))
        self.assertEqual(self.points(), [("Second", False, True)])
        self.assertEqual(
            {task["title"]: task["meeting_id"] for task in self.call("GET", "/tasks")},
            {"Left": following, "Second": None},
        )
        # Called off with nothing done: there is nothing to keep, the task goes to the new meeting.
        latest = self.call("POST", f"/meetings/{following}/replace", {"scheduled_at": from_now(72)}, status=201)["id"]
        self.assertEqual([stage["meeting_id"] for stage in self.stages()], [None, latest])

    def test_pinned_stages_and_points_stay(self):
        meeting = self.meeting()
        first, second = self.task(meeting, "First"), self.task(meeting, "Second")
        stage = self.stages()[0]
        point = {item["task_id"]: item["id"] for item in stage["items"]}[first["id"]]
        pin = f"/roadmap/items/{point}/pin"
        self.refuse_outsiders("POST", pin, {"pinned": True})
        for _ in range(2):
            self.call("POST", pin, {"pinned": True}, status=204)
        self.call("PATCH", f"/tasks/{first['id']}", {"done": True, "revision": 1})
        self.call("PATCH", f"/roadmap/items/{point}", {"text": "Own words"}, status=204)
        self.assertEqual(self.points(), [("Own words", False, False), ("Second", False, True)])
        self.assertIn("First", [task["title"] for task in self.call("GET", "/tasks")])
        self.call("POST", pin, {"pinned": False}, status=204)
        self.assertEqual(self.points()[0], ("First", True, True))

        hold = f"/roadmap/stages/{stage['id']}/pin"
        self.refuse_outsiders("POST", hold, {"pinned": True})
        self.call("POST", hold, {"pinned": True}, status=204)
        self.call("PATCH", f"/tasks/{second['id']}", {"done": True, "revision": 1})
        third = self.task(meeting, "Third")
        self.call("POST", f"/meetings/{meeting}/finish", status=204)
        self.assertEqual(self.points(), [("First", True, False), ("Second", False, False)])
        self.assertEqual(self.stages()[0]["status"], "now")
        self.call("POST", f"/meetings/{meeting}/reopen", status=204)
        self.call("POST", hold, {"pinned": False}, status=204)
        self.assertEqual(self.points(), [("First", True, True), ("Second", True, True), ("Third", False, True)])

        # A pinned point stays with the old meeting as a task of its own, the carried task gets a new point.
        third_point = self.stages()[0]["items"][2]["id"]
        self.call("POST", f"/roadmap/items/{third_point}/pin", {"pinned": True}, status=204)
        self.call("POST", f"/meetings/{meeting}/finish", status=204)
        self.call("POST", f"/tasks/{third['id']}/carry", {"meeting_id": self.meeting(72), "revision": 1})
        self.assertEqual((self.points(0)[2], self.points(1)), (("Third", False, True), [("Third", False, True)]))

        own = self.call(
            "POST", "/roadmap/stages", {"title": "Own", "status": "next", "request_id": str(uuid4())}, status=201
        )["id"]
        self.call("POST", f"/roadmap/stages/{own}/pin", {"pinned": False}, status=409)
        text = self.call("POST", f"/roadmap/stages/{own}/items", {"text": "Plan"}, status=201)["id"]
        self.call("POST", f"/roadmap/items/{text}/pin", {"pinned": False}, status=409)

    def tick(self, task, done):
        revision = next(item["revision"] for item in self.call("GET", "/tasks") if item["id"] == task["id"])
        self.call("PATCH", f"/tasks/{task['id']}", {"done": done, "revision": revision})

    def test_unfinished_tasks_go_to_the_new_meeting(self):
        meeting = self.meeting()
        done, left, hidden, pinned = (self.task(meeting, title) for title in ("Done", "Left", "Hidden", "Pinned"))
        self.tick(done, True)
        points = {item["task_id"]: f"/roadmap/items/{item['id']}" for item in self.stages()[0]["items"]}
        self.delete(points[hidden["id"]])
        self.call("POST", points[pinned["id"]] + "/pin", {"pinned": True}, status=204)
        following = self.call("POST", f"/meetings/{meeting}/replace", {"scheduled_at": from_now(24 * 9)}, status=201)[
            "id"
        ]
        everywhere = lambda: sorted((task["title"], task["meeting_id"] or 0) for task in self.call("GET", "/tasks"))
        self.assertEqual(
            everywhere(),
            sorted(
                [("Done", meeting), ("Left", following), ("Hidden", following), ("Pinned", following), ("Pinned", 0)]
            ),
        )
        self.assertEqual([stage["status"] for stage in self.stages()], ["done", "now"])
        self.assertEqual(
            self.points(0), [("Done", True, True), ("Pinned", False, True)]
        )  # a pinned point stays with a task of its own
        self.assertEqual(
            self.points(1), [("Left", False, True), ("Pinned", False, True)]
        )  # a deleted one stays deleted
        self.assertEqual(
            [
                (move["from_meeting_id"], move["to_meeting_id"])
                for move in self.call("GET", f"/tasks/{left['id']}/materials")["moves"]
            ],
            [(meeting, following)],
        )
        # Nothing done: the stage goes to the new meeting as a whole.
        last = self.call("POST", f"/meetings/{following}/replace", {"scheduled_at": from_now(24 * 20)}, status=201)[
            "id"
        ]
        self.assertEqual(len(self.stages()), 2)
        self.assertEqual(self.points(1), [("Left", False, True), ("Pinned", False, True)])
        # A tick removed in the journal: the task can still be moved by hand.
        self.tick(done, False)
        self.call("POST", f"/tasks/{done['id']}/carry", {"meeting_id": last, "revision": 3})
        self.assertEqual({task["meeting_id"] for task in self.call("GET", "/tasks")}, {last, None})

    def test_tasks_finished_after_the_meeting_was_replaced(self):
        meeting = self.meeting()
        shared = self.task(meeting, "Shared", assignee_user_id="demo")
        self.call("PUT", f"/tasks/{shared['id']}/assignees", {"assignee_ids": ["demo", "mate"], "base_ids": ["demo"]})
        own = self.task(meeting, "Own")
        for task in (shared, own):
            self.tick(task, True)
        following = self.call("POST", f"/meetings/{meeting}/replace", {"scheduled_at": from_now(72)}, status=201)["id"]
        self.task(following, "Next")
        title = self.stages()[1]["title"]
        # A tick by mistake leaves nothing behind.
        self.tick(shared, False)
        self.tick(own, False)
        self.assertEqual([stage["title"] for stage in self.stages()], [title])
        self.call("POST", f"/tasks/{own['id']}/roadmap", status=409)  # nothing to show yet
        # Done in the journal: the results come back, before the stage of the later meeting.
        self.tick(shared, True)
        self.tick(own, True)
        self.assertEqual(self.points(0), [("Shared", True, True), ("Own", True, True)])
        self.assertEqual([stage["status"] for stage in self.stages()], ["done", "now"])
        self.assertEqual(self.stages()[1]["title"], title)
        first = self.stages()[0]["items"][0]
        self.assertEqual([first["assignee_user_id"], *(person["id"] for person in first["helpers"])], ["demo", "mate"])
        # A stage deleted by a person does not come back by itself.
        self.tick(shared, False)
        stage = self.stages()[0]
        self.delete(f"/roadmap/stages/{stage['id']}")
        self.tick(shared, True)
        self.assertEqual([stage["title"] for stage in self.stages()], [title])
        self.call("POST", f"/tasks/{own['id']}/roadmap")
        self.assertEqual([text for text, *_ in self.points(0)], ["Shared", "Own"])

    def test_deleted_points_and_stages_do_not_come_back(self):
        meeting = self.meeting()
        first, second = self.task(meeting, "First"), self.task(meeting, "Second")
        point = f"/roadmap/items/{self.stages()[0]['items'][0]['id']}"
        self.delete(point)
        self.delete(point, status=404)
        self.call("PATCH", point, {"done": True}, status=404)
        self.call("PATCH", f"/tasks/{first['id']}", {"done": True, "revision": 1})
        self.assertEqual([text for text, *_ in self.points()], ["Second"])
        self.call("POST", f"/tasks/{first['id']}/roadmap")
        self.assertEqual([text for text, *_ in self.points()], ["First", "Second"])
        stage = self.stages()[0]
        self.delete(f"/roadmap/stages/{stage['id']}")
        self.task(meeting, "Third")
        self.assertEqual(self.stages(), [])
        self.call("POST", f"/tasks/{second['id']}/roadmap")
        self.assertEqual([text for text, *_ in self.points()], ["First", "Second", "Third"])


class SeveralAssigneesTests(ParityCase):
    def people(self, task):
        found = next(item for item in self.call("GET", "/tasks") if item["id"] == task["id"])
        return [found["assignee_user_id"], *(helper["id"] for helper in found["helpers"])]

    def test_several_people_on_one_task(self):
        meeting = self.meeting()
        body = {"id": str(uuid4()), "title": "Shared", "meeting_id": meeting, "assignee_ids": ["mate", "demo", "mate"]}
        for _ in range(2):
            task = self.call("POST", "/tasks", body, status=201)
        self.call("POST", "/tasks", {**body, "assignee_ids": ["mate"]}, status=409)
        self.assertEqual(self.people(task), ["mate", "demo"])
        (point,) = self.call("GET", "/roadmap")[0]["items"]
        self.assertEqual(
            (point["text"], point["assignee_label"], [helper["name"] for helper in point["helpers"]]),
            ("Shared", "Mate", ["demo"]),
        )
        path = f"/tasks/{task['id']}"
        self.refuse_outsiders("PUT", path + "/assignees", {"assignee_ids": [], "base_ids": []})
        self.call("PUT", path + "/assignees", {"assignee_ids": ["suspended"], "base_ids": []}, status=409)
        self.call("PUT", f"/tasks/{uuid4()}/assignees", {"assignee_ids": [], "base_ids": []}, status=404)
        change = {"assignee_ids": ["demo", "mate"], "base_ids": ["mate", "demo"]}
        changed = self.call("PUT", path + "/assignees", change)
        self.assertEqual(
            self.call("PUT", path + "/assignees", change)["revision"], 2
        )  # the answer was lost, nothing changes twice
        self.assertEqual((changed["assignee_user_id"], changed["revision"]), ("demo", 2))
        changed = self.call("PATCH", path, {"done": True, "revision": 2})
        self.assertEqual(changed["helpers"], [{"id": "mate", "name": "Mate"}])
        self.call("PATCH", path + "/title", {"title": "Renamed", "revision": 3})
        self.assertEqual(self.people(task), ["demo", "mate"])
        self.call("PATCH", path + "/title", {"title": "Renamed", "revision": 4, "assignee_user_id": "mate"})
        self.assertEqual(self.people(task), ["mate"])
        self.call("PUT", path + "/assignees", {"assignee_ids": []}, status=422)
        self.call("PUT", path + "/assignees", {"assignee_ids": [], "base_ids": ["mate"]})
        self.assertEqual(self.people(task), [None])

    def test_two_choices_of_people_do_not_overwrite_each_other(self):
        first, second = (
            self.call("POST", "/people", {"id": str(uuid4()), "name": name}, status=201)["id"]
            for name in ("Alex", "Olya")
        )
        task = self.task(self.meeting())
        path = f"/tasks/{task['id']}/assignees"
        self.call("PUT", path, {"assignee_ids": [first], "base_ids": []})
        refused = self.call("PUT", path, {"assignee_ids": [second], "base_ids": []}, user="mate", status=409)["detail"]
        self.assertEqual(refused["current"], "Alex")
        self.assertEqual(self.people(task), [first])
        self.call("PATCH", f"/tasks/{task['id']}", {"done": True, "revision": 2})  # a tick is not a change of people
        self.call("PUT", path, {"assignee_ids": [second], "base_ids": [first]}, user="mate")
        self.assertEqual(self.people(task), [second])

    def test_people_without_account_among_several(self):
        first, second = (
            self.call("POST", "/people", {"id": str(uuid4()), "name": name}, status=201)["id"]
            for name in ("Alex", "Olya")
        )
        meeting = self.meeting()
        both = self.task(meeting, "Both", assignee_ids=[first, second])
        three = self.task(meeting, "Three", assignee_ids=["mate", first, second])
        lead = self.task(meeting, "Lead", assignee_ids=[first, "mate"])
        self.call("POST", f"/people/{first}/link", {"member": "mate"}, status=204)
        self.assertEqual(
            [self.people(task) for task in (both, three, lead)], [["mate", second], ["mate", second], ["mate"]]
        )
        self.call(
            "PUT", f"/tasks/{both['id']}/assignees", {"assignee_ids": [second, "mate"], "base_ids": ["mate", second]}
        )
        self.call("DELETE", f"/people/{second}", status=204)
        self.assertEqual([self.people(task) for task in (both, three)], [["mate"], ["mate"]])

    def test_people_of_stages_and_points_without_a_task(self):
        stage = self.call(
            "POST",
            "/roadmap/stages",
            {"title": "Old", "status": "done", "period": "", "note": "", "request_id": str(uuid4())},
            status=201,
        )["id"]
        point = self.call("POST", f"/roadmap/stages/{stage}/items", {"text": "By hand"}, status=201)["id"]
        olya = self.call("POST", "/people", {"id": str(uuid4()), "name": "Olya"}, status=201)["id"]
        of_stage, of_point = f"/roadmap/stages/{stage}/people", f"/roadmap/items/{point}/people"

        def names():
            found = next(item for item in self.call("GET", "/roadmap") if item["id"] == stage)
            item = found["items"][0]
            return found["people"], [
                name for name in (item["assignee_label"], *(helper["name"] for helper in item["helpers"])) if name
            ]

        for path in (of_stage, of_point):
            self.refuse_outsiders("PUT", path, {"assignee_ids": []})
            self.call("PUT", path, {"assignee_ids": ["suspended"]}, status=409)
        self.call("PUT", of_stage, {"assignee_ids": [olya, "mate", olya]}, status=204)
        self.call("PUT", of_point, {"assignee_ids": [olya]}, status=204)
        self.assertEqual(names(), (["Olya", "Mate"], ["Olya"]))
        self.call("PATCH", f"/people/{olya}", {"name": "Olga"}, status=204)
        self.assertEqual(names(), (["Olga", "Mate"], ["Olga"]))
        self.call("POST", f"/people/{olya}/link", {"member": "mate"}, status=204)
        self.assertEqual(names(), (["Mate"], ["Mate"]))
        self.call("PATCH", "/members/mate", {"action": "rename", "name": {"name": "Max"}}, status=204)
        self.assertEqual(names(), (["Max"], ["Max"]))
        self.call("PUT", "/roadmap/stages/9999/people", {"assignee_ids": []}, status=404)
        task = self.task(self.meeting(), "Linked")
        linked = next(
            item for s in self.call("GET", "/roadmap") for item in s["items"] if item["task_id"] == task["id"]
        )
        self.call("PUT", f"/roadmap/items/{linked['id']}/people", {"assignee_ids": ["mate"]}, status=204)
        self.assertEqual(self.people(task), ["mate"])  # the people of a point are those of its task

    def test_names_outlive_the_task(self):
        meeting = self.meeting()
        self.task(meeting, "Kept", assignee_ids=["mate", "demo"])
        self.call("POST", f"/meetings/{meeting}/finish", status=204)
        self.delete(f"/meetings/{meeting}")
        (point,) = self.call("GET", "/roadmap")[0]["items"]
        self.assertEqual(
            (point["assignee_label"], [helper["name"] for helper in point["helpers"]], point["meeting_id"]),
            ("Mate", ["demo"], None),
        )


class OneRegisterTests(ParityCase):
    """A task is at a meeting, on Roadmap, or at both, and it is the same task everywhere."""

    def stage(self, title="Plans"):
        return self.call(
            "POST", "/roadmap/stages", {"title": title, "status": "next", "request_id": str(uuid4())}, status=201
        )["id"]

    def items(self, stage):
        return next(item["items"] for item in self.call("GET", "/roadmap") if item["id"] == stage)

    def find(self, task):
        return next((item for item in self.call("GET", "/tasks") if item["id"] == task), None)

    def test_a_point_is_a_task_and_goes_to_a_meeting_and_back(self):
        stage = self.stage()
        point = self.call("POST", f"/roadmap/stages/{stage}/items", {"text": "Measure"}, status=201)["id"]
        (item,) = self.items(stage)
        key = item["task_id"]
        self.assertEqual((self.find(key)["title"], self.find(key)["meeting_id"]), ("Measure", None))
        # Everything can be attached to it, and Roadmap shows it.
        self.call(
            "PUT",
            f"/tasks/{key}/reports/{uuid4()}?filename=a.md",
            content=b"# A",
            headers={"Content-Type": "text/markdown"},
            status=201,
        )
        self.call("PUT", f"/tasks/{key}/links/{uuid4()}", {"url": "https://www.github.com/team/run/"}, status=204)
        self.call(
            "PUT", f"/tasks/{key}/links/{uuid4()}", {"url": "https://www.github.com/team/run/"}, status=204
        )  # once is enough
        for bad in ("javascript:alert(1)", "ftp://a.b", "https://a b"):
            self.call("PUT", f"/tasks/{key}/links/{uuid4()}", {"url": bad}, status=422)
        self.refuse_outsiders("PUT", f"/tasks/{key}/links/{uuid4()}", {"url": "https://a.b"})
        (item,) = self.items(stage)
        self.assertEqual(
            ([report["filename"] for report in item["reports"]], [link["title"] for link in item["links"]]),
            (["a.md"], ["github.com/team/run"]),
        )

        self.call("PUT", f"/tasks/{key}/meeting", {"meeting_id": 99999}, status=404)
        meeting = self.meeting()
        self.refuse_outsiders("PUT", f"/tasks/{key}/meeting", {"meeting_id": meeting})
        for _ in range(2):
            self.call("PUT", f"/tasks/{key}/meeting", {"meeting_id": meeting}, status=204)
        self.assertEqual(
            [(s["id"], len(s["items"])) for s in self.call("GET", "/roadmap")], [(stage, 1)]
        )  # still one point, in its stage
        self.call("PATCH", f"/tasks/{key}", {"done": True, "revision": self.find(key)["revision"]})
        self.assertTrue(self.items(stage)[0]["done"])
        self.call("PATCH", f"/roadmap/items/{point}", {"text": "Measure twice", "done": False}, status=204)
        self.assertEqual((self.find(key)["title"], self.find(key)["done"]), ("Measure twice", False))
        # A new meeting takes it along, its point does not move.
        following = self.call("POST", f"/meetings/{meeting}/replace", {"scheduled_at": from_now(90)}, status=201)["id"]
        self.assertEqual((self.find(key)["meeting_id"], [i["task_id"] for i in self.items(stage)]), (following, [key]))
        # Taken off the meeting it stays on Roadmap, deleted there it is gone.
        self.assertIn("Take it off the meeting", self.delete(f"/tasks/{key}", status=409)["detail"])
        self.call("PUT", f"/tasks/{key}/meeting", {"meeting_id": None}, status=204)
        self.assertEqual(
            (self.find(key)["meeting_id"], self.items(stage)[0]["links"][0]["url"]),
            (None, "https://www.github.com/team/run/"),
        )
        self.delete(f"/roadmap/items/{point}")
        self.assertIsNone(self.find(key))

    def test_a_task_in_the_past_or_only_on_roadmap(self):
        first, stage = self.meeting(), self.stage()
        self.call("POST", f"/meetings/{first}/finish", status=204)
        before = len(self.call("GET", "/roadmap"))
        past = self.task(first, "November", done=True, assignee_ids=["mate"])
        self.assertEqual((past["done"], past["meeting_id"], past["assignee_user_id"]), (True, first, "mate"))
        self.assertEqual(len(self.call("GET", "/roadmap")), before + 1)  # a result of that meeting
        planned = self.task(first, "Planned", stage_id=stage)
        only = self.task(None, "Only here", stage_id=stage)
        self.assertEqual({item["text"] for item in self.items(stage)}, {"Planned", "Only here"})
        self.call("POST", "/tasks", {"id": str(uuid4()), "title": "Nowhere"}, status=400)
        self.call("POST", "/tasks", {"id": str(uuid4()), "title": "Lost", "stage_id": 99999}, status=404)
        self.assertNotIn("Lost", [task["title"] for task in self.call("GET", "/tasks")])
        self.call("PUT", f"/tasks/{past['id']}/stage", {"stage_id": stage})
        self.assertEqual((len(self.items(stage)), self.find(past["id"])["meeting_id"]), (3, first))
        lone = self.task(self.meeting(72), "Lone")
        self.delete(
            f"/roadmap/items/{next(i['id'] for s in self.call('GET', '/roadmap') for i in s['items'] if i['task_id'] == lone['id'])}"
        )
        self.call("PUT", f"/tasks/{lone['id']}/meeting", {"meeting_id": None}, status=409)  # it would be nowhere
        # With the stage go the tasks that were only there.
        self.delete(f"/roadmap/stages/{stage}")
        self.assertIsNone(self.find(only["id"]))
        self.assertEqual({self.find(task["id"])["meeting_id"] for task in (past, planned)}, {first})

    def test_only_the_owner_clears_the_journal(self):
        first = self.meeting()
        done, left = self.task(first, "Done", done=True), self.task(first, "Left")
        self.delete(
            f"/roadmap/items/{next(i['id'] for s in self.call('GET', '/roadmap') for i in s['items'] if i['task_id'] == left['id'])}"
        )
        self.call("POST", f"/meetings/{first}/finish", status=204)
        second = self.meeting(72)
        now = self.task(second, "Now")
        for method, path in (("DELETE", f"/meetings/{first}"), ("POST", "/journal/clear")):
            self.assertIn("Only the owner", self.call(method, path, user="mate", status=403)["detail"])
            self.refuse_outsiders(method, path)
        self.admin("UPDATE memberships SET role = 'admin' WHERE workspace_id = %s AND user_id = 'mate'", self.team)
        self.call("POST", "/journal/clear", user="mate", status=403)
        seen = lambda: {"meetings": {str(entry["id"]): entry["state"] for entry in self.call("GET", "/journal")}}
        self.assertEqual(self.call("POST", "/journal/clear", seen()), {"deleted": 1})
        self.assertEqual(
            {task["title"]: task["meeting_id"] for task in self.call("GET", "/tasks")}, {"Done": None, "Now": second}
        )
        self.assertEqual([meeting["id"] for meeting in self.call("GET", "/meetings")], [second])
        self.assertEqual(self.call("POST", "/journal/clear", seen()), {"deleted": 0})
        self.assertTrue(self.find(done["id"]) and self.find(now["id"]))

    def attach(self, key, name="a.md"):
        self.call(
            "PUT",
            f"/tasks/{key}/reports/{uuid4()}?filename={name}",
            content=b"# A",
            headers={"Content-Type": "text/markdown"},
            status=201,
        )

    def test_taking_off_the_meeting_never_deletes(self):
        """Between the two presses somebody unpins the point, or the whole stage."""
        for what in ("items", "stages"):
            task = self.task(
                self.meeting() if what == "items" else self.call("GET", "/meetings")[0]["id"],
                "Pinned " + what,
                result="Kept",
            )
            key = task["id"]
            self.attach(key)
            stage = next(
                stage
                for stage in self.call("GET", "/roadmap")
                if any(item["task_id"] == key for item in stage["items"])
            )
            place = (
                stage["id"]
                if what == "stages"
                else next(item["id"] for item in stage["items"] if item["task_id"] == key)
            )
            self.call("POST", f"/roadmap/{what}/{place}/pin", {"pinned": True}, status=204)
            seen = self.find(key)
            self.assertTrue(seen["stays"])
            self.call("POST", f"/roadmap/{what}/{place}/pin", {"pinned": False}, user="mate", status=204)
            self.call("PUT", f"/tasks/{key}/meeting", {"meeting_id": None}, status=409)
            self.call("DELETE", f"/tasks/{key}", {"state": seen["state"]}, status=409)
            self.assertEqual((self.find(key)["result"]["line"], len(self.find(key)["reports"])), ("Kept", 1))

    def test_nothing_is_deleted_that_was_not_seen(self):
        stage = self.stage()
        task = self.task(None, "Measure", stage_id=stage)
        key, meeting = task["id"], self.meeting()
        point = self.items(stage)[0]["id"]
        lone = self.task(meeting, "Lone")
        self.delete(
            f"/roadmap/items/{next(i['id'] for s in self.call('GET', '/roadmap') for i in s['items'] if i['task_id'] == lone['id'])}"
        )
        changes = (
            lambda key: self.attach(key),
            lambda key: self.call(
                "PUT", f"/tasks/{key}/links/{uuid4()}", {"url": "https://a.b"}, user="mate", status=204
            ),
            lambda key: self.call("PUT", f"/tasks/{key}/result", {"text": "Works", "revision": 0}, user="mate"),
            lambda key: self.call("PUT", f"/tasks/{key}/result", {"text": "Works well", "revision": 1}, user="mate"),
        )
        for change in changes:
            row, item = self.find(lone["id"]), self.items(stage)[0]
            whole = next(s for s in self.call("GET", "/roadmap") if s["id"] == stage)
            change(lone["id"]), change(key)
            self.call("DELETE", f"/tasks/{lone['id']}", {"state": row["state"]}, status=409)
            self.call("DELETE", f"/roadmap/items/{point}", {"state": item["state"]}, status=409)
            self.call(
                "DELETE",
                f"/roadmap/stages/{stage}",
                {"state": whole["state"], "revision": whole["revision"]},
                status=409,
            )
        # An open page of the version before sends no state.
        self.call("DELETE", f"/tasks/{lone['id']}", {"revision": self.find(lone["id"])["revision"]}, status=409)
        self.call("DELETE", f"/roadmap/items/{point}", status=409)
        self.assertEqual({len(self.find(k)["reports"]) for k in (key, lone["id"])}, {1})
        # The point was only hidden when it was looked at: meanwhile the task has left its meeting and would go with the point.
        self.call("PUT", f"/tasks/{key}/meeting", {"meeting_id": meeting}, status=204)
        item = self.items(stage)[0]
        self.call("PUT", f"/tasks/{key}/meeting", {"meeting_id": None}, status=204)
        self.call("DELETE", f"/roadmap/items/{point}", {"state": item["state"]}, status=409)
        self.delete(f"/tasks/{lone['id']}")
        self.delete(f"/roadmap/items/{point}")
        self.assertEqual((self.find(key), self.find(lone["id"])), (None, None))

    def test_the_journal_deletes_only_what_the_owner_has_seen(self):
        first = self.meeting()
        self.call("POST", f"/meetings/{first}/finish", status=204)
        second = self.meeting(72)
        task = self.task(second, "Hidden", result="Kept")
        self.delete(
            f"/roadmap/items/{next(i['id'] for s in self.call('GET', '/roadmap') for i in s['items'] if i['task_id'] == task['id'])}"
        )
        seen = lambda: {"meetings": {str(entry["id"]): entry["state"] for entry in self.call("GET", "/journal")}}
        shown = seen()
        self.assertEqual(list(shown["meetings"]), [str(first)])
        self.call("POST", f"/meetings/{second}/finish", user="mate", status=204)
        self.assertIn("Nothing was deleted", self.call("POST", "/journal/clear", shown, status=409)["detail"])
        self.call("POST", "/journal/clear", status=409)
        entry = self.call("GET", "/journal")[0]
        self.assertEqual((entry["id"], entry["stay"], entry["go"], entry["things"]), (second, 0, 1, 1))
        shown = seen()
        self.attach(task["id"])
        self.call("POST", "/journal/clear", shown, status=409)
        self.call("DELETE", f"/meetings/{second}", {"state": entry["state"]}, status=409)
        self.assertEqual(self.find(task["id"])["result"]["line"], "Kept")
        self.call("DELETE", f"/meetings/{self.meeting(90)}", {"state": ""}, status=409)
        self.call("DELETE", "/meetings/999", {"state": ""}, status=404)
        self.assertEqual(self.call("POST", "/journal/clear", seen()), {"deleted": 2})
        self.assertIsNone(self.find(task["id"]))

    def test_what_is_made_again_under_the_same_id_was_not_seen(self):
        meeting = self.meeting()
        self.call("POST", f"/meetings/{meeting}/finish", status=204)
        journal = lambda: self.call("GET", "/journal")[0]["state"]
        old = self.task(meeting, "Old", result="First")
        for key in (str(uuid4()), old["id"]):  # another task in its place, and one with the very same ID
            shown = journal()
            self.delete(f"/tasks/{old['id']}")
            old = self.call(
                "POST", "/tasks", {"id": key, "title": "New", "meeting_id": meeting, "result": "Second"}, status=201
            )
            self.call("POST", "/journal/clear", {"meetings": {str(meeting): shown}}, status=409)
            self.call("DELETE", f"/meetings/{meeting}", {"state": shown}, status=409)
            self.assertEqual(self.find(key)["result"]["line"], "Second")
        path, link = f"/tasks/{old['id']}/reports/{uuid4()}", f"/tasks/{old['id']}/links/{uuid4()}"
        put = lambda name, body: self.call(
            "PUT", f"{path}?filename={name}", content=body, headers={"Content-Type": "text/markdown"}, status=201
        )
        put("a.md", b"# A")
        self.call("PUT", link, {"url": "https://a.b/1"}, status=204)
        seen = self.find(old["id"])["state"]
        put("a.md", b"# A")  # the same upload after a lost answer changes nothing
        self.assertEqual(self.find(old["id"])["state"], seen)
        for again in (
            lambda: (self.call("DELETE", path, status=204), put("b.md", b"# B")),
            lambda: (
                self.call("DELETE", link, status=204),
                self.call("PUT", link, {"url": "https://a.b/2"}, status=204),
            ),
        ):
            seen, shown = self.find(old["id"])["state"], journal()
            again()
            self.call("DELETE", f"/tasks/{old['id']}", {"state": seen}, status=409)
            self.call("POST", "/journal/clear", {"meetings": {str(meeting): shown}}, status=409)
        self.assertEqual(self.call("POST", "/journal/clear", {"meetings": {str(meeting): journal()}}), {"deleted": 1})
        self.assertIsNone(self.find(old["id"]))

    def test_the_first_person_of_a_request_matters(self):
        body = {"id": str(uuid4()), "title": "Two", "stage_id": self.stage(), "assignee_ids": ["demo", "mate"]}
        self.call("POST", "/tasks", body, status=201)
        self.call("POST", "/tasks", {**body, "assignee_ids": ["demo", "mate", "demo"]}, status=201)
        self.call("POST", "/tasks", {**body, "assignee_ids": ["mate", "demo"]}, status=409)

    def test_a_pinned_point_keeps_its_words_and_loses_nothing(self):
        meeting = self.meeting()
        task = self.task(meeting, "Before")
        point = next(item["id"] for s in self.call("GET", "/roadmap") for item in s["items"])
        self.call("POST", f"/roadmap/items/{point}/pin", {"pinned": True}, status=204)
        self.call(
            "PATCH", f"/tasks/{task['id']}/title", {"title": "After", "revision": self.find(task["id"])["revision"]}
        )
        self.call("PATCH", f"/tasks/{task['id']}", {"done": True, "revision": self.find(task["id"])["revision"]})
        self.call("POST", f"/meetings/{meeting}/finish", status=204)
        self.delete(f"/meetings/{meeting}")
        self.assertEqual((self.find(task["id"])["title"], self.find(task["id"])["done"]), ("Before", True))
        self.assertTrue(self.call("GET", "/roadmap")[0]["items"][0]["done"])
        self.assertIn(
            ("kept the text of Roadmap", "After"),
            [(event["action"], event["subject"]) for event in self.call("GET", "/events")],
        )

    def test_the_same_request_again_and_another_one_with_the_same_id(self):
        stage, other = self.stage(), self.stage("Later")
        body = {"id": str(uuid4()), "title": "Once", "stage_id": stage, "done": False, "result": "First"}
        made = self.call("POST", "/tasks", body, status=201)
        self.call("PATCH", f"/tasks/{made['id']}/title", {"title": "Renamed", "revision": made["revision"]})
        self.assertEqual(
            self.call("POST", "/tasks", body, status=201)["title"], "Renamed"
        )  # the answer was lost, and somebody was quick
        for change in ({"stage_id": other}, {"done": True}, {"result": "Second"}, {"title": "Twice"}):
            self.call("POST", "/tasks", {**body, **change}, status=409)
        self.assertEqual(len(self.call("GET", "/tasks")), 1)
        # Too long a result makes no task at all.
        self.call("POST", "/tasks", {**body, "id": str(uuid4()), "result": "x" * 1048577}, status=422)
        self.call("POST", "/tasks", {**body, "id": str(uuid4()), "result": "я" * 600000}, status=413)
        self.assertEqual(len(self.call("GET", "/tasks")), 1)
        link = f"/tasks/{made['id']}/links/{uuid4()}"
        self.call("PUT", link, {"url": "https://a.b/1", "title": "One"}, status=204)
        self.call("PUT", link, {"url": "https://a.b/1", "title": "One"}, status=204)
        self.call("PUT", link, {"url": "https://a.b/2"}, status=409)
        self.assertIn(
            "One",
            self.call(
                "PUT", f"/tasks/{made['id']}/links/{uuid4()}", {"url": "https://a.b/1", "title": "Two"}, status=409
            )["detail"],
        )

    def test_names_without_an_account_stay(self):
        stage = self.stage()
        for number, (people, expected) in enumerate(
            (
                (["demo", "Other"], ["demo", "Other"]),
                (["Other", "Third"], ["Other", "Third"]),
                (["Other", "mate", "Third", "Other"], ["mate", "Other", "Third"]),
            ),
            900,
        ):
            name = self.call("GET", "/task-assignees")
            called = [next((person["name"] for person in name if person["id"] == who), who) for who in people]
            self.admin(
                "INSERT INTO roadmap_items (workspace_id, legacy_id, stage_id, title, done, created_at, people) VALUES (%s, %s, %s, 'Old', true, 1, %s)",
                self.team,
                number,
                stage,
                called,
            )
            item = next(item for item in self.items(stage) if item["id"] == number)
            shown = [item["assignee_label"], *(helper["name"] for helper in item["helpers"])]
            self.assertEqual(
                shown, [next((person["name"] for person in name if person["id"] == who), who) for who in expected]
            )
        key = item["task_id"]
        self.call("PUT", f"/tasks/{key}/assignees", {"assignee_ids": ["mate", "demo"], "base_ids": ["mate"]})
        self.assertEqual([helper["name"] for helper in self.find(key)["helpers"]][-2:], ["Other", "Third"])
        self.call("PUT", f"/tasks/{key}/assignees", {"assignee_ids": [], "base_ids": ["mate", "demo"]})
        self.assertEqual((self.find(key)["assignee_label"], self.find(key)["helpers"]), (None, []))

    def test_the_result_is_markdown_with_its_history(self):
        task = self.task(self.meeting(), "Measure")
        path = f"/tasks/{task['id']}/result"
        self.assertIsNone(task["result"])
        self.assertEqual(self.call("GET", path), {"revision": 0, "text": ""})
        self.refuse_outsiders("PUT", path, {"text": "x", "revision": 0})
        for _ in range(2):
            self.assertEqual(self.call("PUT", path, {"text": "Accuracy $0.71$", "revision": 0})["revision"], 1)
        self.assertEqual(self.find(task["id"])["result"], {"line": "Accuracy $0.71$", "document": False})
        self.assertEqual(self.find(task["id"])["revision"], task["revision"])  # the task itself is not touched
        self.call("PUT", path, {"text": "Mine", "revision": 0}, user="mate", status=409)
        self.assertEqual(
            self.call("PUT", path, {"text": "\n## Accuracy\n\n0.71 and 0.74", "revision": 1})["revision"], 2
        )
        self.assertEqual(self.find(task["id"])["result"], {"line": "Accuracy", "document": True})
        self.call("PUT", path, {"text": "Mine", "revision": 2}, user="mate")
        versions = self.call("GET", path + "/versions")
        self.assertEqual(
            [(v["revision"], v["current"], v["edited_by"]) for v in versions], [(3, True, "Mate"), (2, False, "demo")]
        )  # one sitting, one version
        self.assertIn("0.74", self.call("GET", path + "/versions/2")["text"])
        self.call("GET", path + "/versions/1", status=404)
        self.assertIn("attachment", self.call("GET", path + "/file").headers["content-disposition"])
        point = next(
            item for stage in self.call("GET", "/roadmap") for item in stage["items"] if item["task_id"] == task["id"]
        )
        self.assertEqual(point["result"]["line"], "Mine")
        self.call("PUT", path, {"text": " ", "revision": 3})
        self.assertIsNone(self.find(task["id"])["result"])


class PeopleWithoutAccountTests(ParityCase):
    def add(self, name, status=201, **options):
        return self.call("POST", "/people", {"id": str(uuid4()), "name": name}, status=status, **options)

    def owners(self):
        return {
            task["title"]: (task["assignee_user_id"], task["assignee_label"]) for task in self.call("GET", "/tasks")
        }

    def test_tasks_before_joining_and_linking_to_a_member(self):
        meeting = self.meeting()
        old = self.task(meeting, "Imported")
        self.admin("UPDATE tasks SET assignee_label = 'boris' WHERE id = %s", old["id"])
        self.refuse_outsiders("POST", "/people", {"id": str(uuid4()), "name": "Eve"})
        body = {"id": str(uuid4()), "name": "Boris"}
        for _ in range(2):
            person = self.call("POST", "/people", body, user="mate", status=201)["id"]
        self.add("mate", status=409)
        self.add("BORIS", status=409)
        self.assertCountEqual(
            [(p["name"], p["invited"]) for p in self.call("GET", "/task-assignees")],
            [("Mate", True), ("Boris", False), ("demo", True)],
        )
        self.task(meeting, "New", assignee_user_id=person)
        self.assertEqual(self.owners(), {"Imported": (person, "Boris"), "New": (person, "Boris")})

        # The person is not a member: no access, and nothing an administrator does to members applies.
        self.call("GET", "/tasks", user=person, status=404)
        self.assertNotIn(person, [member["user_id"] for member in self.call("GET", "/members")])
        for action in ("restore", "promote", "transfer"):
            self.call("PATCH", f"/members/{person}", {"action": action}, status=404)
        path = f"/people/{person}"
        self.refuse_outsiders("PATCH", path, {"name": "Eve"})
        self.call("PATCH", path, {"name": "Mate"}, status=409)
        self.call("PATCH", path, {"name": "Alex"}, status=204)
        self.assertEqual(self.owners()["New"], (person, "Alex"))
        self.call("DELETE", "/people/mate", status=404)
        self.refuse_outsiders("POST", path + "/link", {"member": "mate"})
        self.call("POST", path + "/link", {"member": "suspended"}, status=409)
        self.call("POST", path + "/link", {"member": "mate"}, status=204)
        self.assertEqual(self.owners(), {"Imported": ("mate", "Mate"), "New": ("mate", "Mate")})
        self.call("POST", path + "/link", {"member": "mate"}, status=404)
        self.assertEqual(len(self.call("GET", "/task-assignees")), 2)

    def test_curator_works_like_a_member_and_has_no_column(self):
        """The rights of a member, nothing of an administrator, and no name in the lists of people for tasks."""
        meeting = self.meeting()
        self.task(meeting, "Given before", assignee_user_id="mate")
        change = lambda action, user="demo", target="mate", status=204: self.call(
            "PATCH", f"/members/{target}", {"action": action}, user=user, status=status
        )
        roster = lambda: [person["id"] for person in self.call("GET", "/task-assignees", user="mate")]
        role = lambda: next(m["role"] for m in self.call("GET", "/members") if m["user_id"] == "mate")
        change("curator", user="mate", status=403)
        change("curator", target="demo", status=403)
        for _ in range(2):
            change("curator")
        self.assertEqual((role(), roster()), ("curator", ["demo"]))
        self.assertEqual([event["action"] for event in self.call("GET", "/events")].count("curator"), 1)

        self.call("GET", "/members", user="mate", status=403)
        self.call("POST", "/invites", {}, user="mate", status=403)
        change("curator", user="mate", target="demo", status=403)
        self.assertEqual(self.owners()["Given before"][0], "mate")  # a task does not disappear with the column
        self.task(meeting, "From the curator", user="mate", assignee_user_id="demo")
        self.assertIn("From the curator", self.owners())

        change("member")
        self.assertEqual((role(), sorted(roster())), ("member", ["demo", "mate"]))
        change("promote")
        self.call("GET", "/members", user="mate")
        change("curator")
        self.call("GET", "/members", user="mate", status=403)
        change("remove")
        change("curator", status=403)

    def test_personal_invitation_hands_the_tasks_over(self):
        person = self.add("Boris")["id"]
        self.task(self.meeting(), "Prepared", assignee_user_id=person)
        self.call("POST", "/invites", {"person": "mate"}, status=404)
        self.call("POST", "/invites", {"person": person}, user="mate", status=403)
        invite = self.call("POST", "/invites", {"person": person}, status=201)
        self.assertEqual(self.call("GET", "/invites")[0]["person"], "Boris")
        self.call("POST", "/invitations/accept", {"token": invite["token"]}, user="newcomer", base="/api/v2")
        self.assertEqual(self.owners(), {"Prepared": ("newcomer", "newcomer")})
        self.assertCountEqual(
            [p["id"] for p in self.call("GET", "/task-assignees", user="newcomer")], ["mate", "demo", "newcomer"]
        )

    def test_removed_person_leaves_the_tasks(self):
        person = self.add("Boris")["id"]
        self.task(self.meeting(), "Left", assignee_user_id=person)
        invite = self.call("POST", "/invites", {"person": person}, status=201)
        self.refuse_outsiders("DELETE", f"/people/{person}")
        self.call("DELETE", f"/people/{person}", status=204)
        self.assertEqual(self.owners(), {"Left": (None, "Boris")})
        self.call("POST", "/invitations/accept", {"token": invite["token"]}, user="newcomer", base="/api/v2")
        self.assertEqual(self.add("Boris")["name"], "Boris")
        self.assertEqual(self.owners()["Left"][1], "Boris")


class DuplicateTests(ParityCase):
    def paper(self, title, status=201, request_id=None, **fields):
        return self.call(
            "POST", "/library", {"request_id": request_id or str(uuid4()), "title": title, **fields}, status=status
        )

    def test_same_link_title_or_pdf_points_to_the_existing_article(self):
        key = str(uuid4())
        first = self.paper(
            "Token pruning for visual grounding",
            request_id=key,
            source_url="https://www.example.org/paper/?utm_source=feed",
        )["id"]
        self.assertEqual(
            self.paper(
                "Token pruning for visual grounding",
                request_id=key,
                source_url="https://www.example.org/paper/?utm_source=feed",
            )["id"],
            first,
        )
        for title, fields, reason in (
            ("Another name for it", {"source_url": "http://example.org/paper"}, "same link"),
            ("Token  Pruning: for Visual-Grounding!", {}, "same title"),
        ):
            detail = self.paper(title, status=409, **fields)["detail"]
            self.assertEqual(
                detail["duplicate"], {"id": first, "title": "Token pruning for visual grounding", "reason": reason}
            )
        self.paper("Notes")
        self.paper("Notes")  # short names repeat for good reasons
        self.assertEqual(len(self.call("GET", "/library")["papers"]), 3)

    def test_same_pdf_is_refused_for_another_article(self):
        import tempfile
        from unittest.mock import patch

        root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, BLACKLODGE_FILE_ROOT=root))
        first, second = (self.paper(title)["id"] for title in ("One", "Two"))
        pdf = {"content": b"%PDF-1.4\nsame bytes", "headers": {"Content-Type": "application/pdf"}}
        for _ in range(2):
            self.call("PUT", f"/library/{first}/pdf", **pdf)
        detail = self.call("PUT", f"/library/{second}/pdf", status=409, **pdf)["detail"]
        self.assertEqual((detail["duplicate"]["id"], detail["duplicate"]["reason"]), (first, "the same PDF"))
        self.assertIsNone(self.call("GET", f"/library/{second}")["pdf_size"])


if __name__ == "__main__":
    unittest.main()


class LibrarySearchTests(ParityCase):
    def add(self, title, **fields):
        paper = self.call("POST", "/library", {"request_id": str(uuid4()), "title": title}, status=201)["id"]
        if fields:
            self.call("PATCH", f"/library/{paper}", fields)
        return paper

    def find(self, text, user="demo"):
        return [
            item["id"] for item in self.call("GET", "/library/search?" + urlencode({"q": text}), user=user)["papers"]
        ]

    def vector(self, paper, numbers):
        """What the indexer leaves for a paper: a file, its index and one vector."""
        with psycopg.connect(os.environ["BLACKLODGE_TEST_ADMIN_URL"]) as db:
            name = hashlib.sha256(str(paper).encode()).hexdigest() + ".pdf"
            db.execute("INSERT INTO library_files (workspace_id, name, size) VALUES (%s, %s, 1)", (self.team, name))
            db.execute(
                "UPDATE library_papers SET pdf = %s WHERE workspace_id = %s AND id = %s", (name, self.team, paper)
            )
            index = db.execute(
                "INSERT INTO paper_indexes (workspace_id, paper_id, pdf, pipeline) VALUES (%s, %s, %s, %s) RETURNING id",
                (self.team, paper, name, PIPELINE),
            ).fetchone()[0]
            db.execute(
                """INSERT INTO paper_chunks (workspace_id, index_id, ordinal, section, section_kind, first_page, last_page, body, embedding)
                          VALUES (%s, %s, 0, 'Abstract', 'summary', 1, 1, 'Words of the abstract zebra', %s::vector)""",
                (self.team, index, json.dumps(numbers + [0.0] * (384 - len(numbers)))),
            )

    def test_search_by_words(self):
        steering = self.add(
            "Steering vectors", abstract="Hallucinations of language models are reduced.", authors="Ann Smith"
        )
        note = self.add("Another article", note="Разобучение моделей и галлюцинации")
        title = self.add("Hallucination in models")
        self.assertEqual(self.find("hallucinations"), [title, steering])  # stems, and the title counts more
        self.assertEqual(self.find("галлюцинаций"), [note])  # another form of a Russian word
        self.assertEqual(self.find("hallucinati"), [title, steering])  # the last word is only begun
        self.assertEqual(self.find("Smith"), [steering])
        self.assertEqual(self.find("nothing similar"), [])
        self.assertEqual(self.find("% _ ' ) & | !"), [])
        self.call("PUT", f"/library/{note}/md", {"text": "Заметки про трансформеры", "revision": 0})
        self.assertEqual(self.find("трансформер"), [note])
        section = self.call("POST", "/library/sections", {"name": "Robots"}, status=201)["id"]
        self.call("POST", "/library/batch", {"ids": [title], "action": "move", "group_id": section}, status=204)
        self.assertEqual(self.find("robot"), [title])
        self.refuse_outsiders("GET", "/library/search?q=models")

    def test_words_and_meaning_are_joined(self):
        near, both, far = self.add("Alpha"), self.add("Beta"), self.add("Gamma beta")
        self.vector(near, [1.0])
        self.vector(both, [0.9, 0.435])
        self.vector(far, [0.0, 1.0])
        self.assertEqual(self.find("zebra"), [near, both, far])  # the abstract is known only from the PDF
        with patch.object(self.client.app.state.search_model, "vector", return_value=[1.0] + [0.0] * 383):
            found = self.call("GET", "/library/search?q=beta")["papers"]
        self.assertEqual(
            [item["id"] for item in found], [both, near, far]
        )  # in both lists, first in one, second in one
        self.assertEqual(
            [(item["words"], item["meaning"]) for item in found], [(True, True), (False, True), (True, False)]
        )

    def test_search_without_the_model(self):
        self.add("Something about models")
        with patch.dict(os.environ, BLACKLODGE_INDEX_MODEL_DIR="/nowhere"):
            self.assertEqual(len(self.find("models")), 1)
            self.assertIsNone(self.client.app.state.search_model.process)  # it does not stay after a failure

    def test_places_in_both_lists(self):
        self.assertEqual(fuse([1, 2, 3], [3, 4]), [3, 1, 2, 4])
        self.assertEqual(fuse([], []), [])


class LibraryEditingTests(ParityCase):
    def setUp(self):
        super().setUp()
        folder = self.enterContext(TemporaryDirectory())
        self.storage = Path(folder)
        self.enterContext(patch.dict(os.environ, BLACKLODGE_FILE_ROOT=folder))

    def article(self, title, **fields):
        return self.call("POST", "/library", {"title": title, "request_id": str(uuid4()), **fields}, status=201)["id"]

    def upload(self, content, name="", status=201, **query):
        return self.call(
            "POST",
            "/library/pdf",
            status=status,
            content=content,
            params={"request_id": str(uuid4()), "filename": name, **query},
            headers={"Content-Type": "application/pdf"},
        )

    def visualization(self, paper, body=b"<html>one</html>", title="Method", viz=None, revision=1, status=None):
        metadata = {"title": title, "request_id": str(uuid4())} if viz is None else {"revision": revision}
        return self.call(
            "POST" if viz is None else "PUT",
            f"/library/{paper}/viz" + (f"/{viz}" if viz else ""),
            status=status or (201 if viz is None else 200),
            content=body,
            headers={"Content-Type": "text/html", "X-Visualization-Metadata": quote(json.dumps(metadata))},
        )

    def papers(self):
        return {paper["id"]: paper for paper in self.call("GET", "/library")["papers"]}

    def run_worker(self):
        from nextstack.index_handlers import remove_file
        from nextstack.worker import Worker

        worker = Worker(os.environ["BLACKLODGE_WORKER_DATABASE_URL"], "indexing", {"remove_file": remove_file})
        while worker.run_once():
            pass

    def files(self):
        return sorted(path.name for path in (self.storage / str(self.team)).glob("*"))

    def test_fields_are_edited_without_false_conflicts(self):
        paper = self.article("Grounding", authors="A")
        path = f"/library/{paper}"
        self.refuse_outsiders("PATCH", path, {"note": "x"})
        first = self.call(
            "PATCH",
            path,
            {
                "revision": 1,
                "note": "Важно $x^2$",
                "status": "work",
                "needs_viz": True,
                "year": 2025,
                "abstract": "Text",
            },
        )["metadata_revision"]
        self.assertEqual(first, 2)
        # Another person edits another field from the old revision.
        self.call("PATCH", path, {"revision": 1, "authors": "A, B"}, user="mate", status=409)
        self.call("PATCH", path, {"revision": 1, "authors": "A, B", "seen": {"authors": "A"}}, user="mate")
        # The same field was changed meanwhile.
        self.call("PATCH", path, {"revision": 1, "authors": "C", "seen": {"authors": "A"}}, status=409)
        self.call("PATCH", path, {"revision": 1, "note": "mine", "seen": {"note": ""}}, status=409)
        saved = self.papers()[paper]
        self.assertEqual(
            {key: saved["metadata"][key] for key in ("authors", "note", "status", "needs_viz", "year")},
            {"authors": "A, B", "note": "Важно $x^2$", "status": "work", "needs_viz": True, "year": 2025},
        )
        self.call("PATCH", path, {"revision": saved["metadata_revision"], "year": None})
        self.assertIsNone(self.papers()[paper]["metadata"]["year"])
        for bad in (
            {"title": ""},
            {"title": None},
            {"status": "later"},
            {"year": 30},
            {"source_url": "javascript:x"},
            {"pdf": "x"},
        ):
            self.call("PATCH", path, bad, status=422)
        self.article("Attention Is Not Explanation")
        self.call("PATCH", path, {"title": "attention is not: explanation"}, status=409)
        self.call("PATCH", "/library/999", {"note": "x"}, status=404)

    def test_sections(self):
        ids = [self.call("POST", "/library/sections", {"name": name}, status=201)["id"] for name in ("Обзор", "B", "C")]
        self.refuse_outsiders("POST", "/library/sections", {"name": "X"})
        self.call("POST", "/library/sections", {"name": " ОБЗОР "}, status=409)
        self.call("PATCH", f"/library/sections/{ids[1]}", {"name": "обзор"}, status=409)
        self.call("PATCH", f"/library/sections/{ids[0]}", {"name": "Обзоры"}, status=204)

        def order():
            return [group["name"] for group in self.call("GET", "/library")["groups"]]

        for section, position, expected in (
            (ids[0], 2, ["B", "C", "Обзоры"]),
            (ids[0], 1, ["B", "Обзоры", "C"]),
            (ids[2], 0, ["C", "B", "Обзоры"]),
            (ids[2], 99, ["B", "Обзоры", "C"]),
        ):
            self.call("PATCH", f"/library/sections/{section}", {"position": position}, status=204)
            self.assertEqual(order(), expected)
        kept, gone = self.article("Kept", group_id=ids[0]), self.article("Gone", group_id=ids[1])
        self.refuse_outsiders("DELETE", f"/library/sections/{ids[0]}")
        self.call("DELETE", f"/library/sections/{ids[0]}", status=204)
        self.call("DELETE", f"/library/sections/{ids[1]}", {"with_papers": True}, status=204)
        self.call("DELETE", f"/library/sections/{ids[1]}", status=404)
        self.assertEqual({key: paper["group_id"] for key, paper in self.papers().items()}, {kept: None})
        self.assertNotIn(gone, self.papers())
        self.assertGreater(self.call("POST", "/library/sections", {"name": "New"}, status=201)["id"], ids[2])

    def test_several_articles_at_once(self):
        papers = [self.article(name) for name in ("One", "Two", "Three")]
        section = self.call("POST", "/library/sections", {"name": "S"}, status=201)["id"]
        self.refuse_outsiders("POST", "/library/batch", {"ids": papers, "action": "delete"})
        self.call("POST", "/library/batch", {"ids": papers[:2], "action": "move", "group_id": section}, status=204)
        self.call("POST", "/library/batch", {"ids": papers[:2], "action": "mark", "status": "dropped"}, status=204)
        self.call("POST", "/library/batch", {"ids": papers, "action": "mark"}, status=422)
        # All or nothing.
        self.call("POST", "/library/batch", {"ids": [*papers, 999], "action": "delete"}, status=404)
        self.call("POST", "/library/batch", {"ids": [papers[2], 999], "action": "mark", "needs_viz": True}, status=404)
        state = self.papers()
        self.assertEqual([state[key]["group_id"] for key in papers], [section, section, None])
        self.assertEqual([state[key]["metadata"].get("status", "") for key in papers], ["dropped", "dropped", ""])
        self.assertNotIn("needs_viz", state[papers[2]]["metadata"])
        self.call("POST", "/library/batch", {"ids": papers[:2], "action": "delete"}, status=204)
        self.assertEqual(list(self.papers()), papers[2:])
        self.assertGreater(self.article("Four"), papers[2])

    def test_a_refused_pdf_leaves_no_article(self):
        blob = b"%PDF-1.4\n1 0 obj<</Title (Attention maps)>>\n%%EOF"
        paper = self.upload(blob, "file_name.pdf")
        self.assertEqual(paper["title"], "Attention maps")
        refused = self.upload(blob, "again.pdf", status=409)["detail"]
        self.assertEqual(refused["duplicate"]["id"], paper["id"])
        self.upload(b"<html>", status=415)
        self.assertEqual(self.upload(b"%PDF-1.4 second", "my_paper.pdf")["title"], "my paper")
        self.assertEqual(len(self.papers()), 2)
        self.call(
            "POST",
            "/library/pdf",
            user="visual-only",
            status=404,
            content=blob,
            params={"request_id": str(uuid4())},
            headers={"Content-Type": "application/pdf"},
        )

    def test_unused_files_are_removed_and_shared_ones_stay(self):
        first, second = b"%PDF-1.4 first", b"%PDF-1.4 second"
        paper = self.upload(first, "a.pdf")["id"]
        pdf = {"content": second, "headers": {"Content-Type": "application/pdf"}}
        self.call("PUT", f"/library/{paper}/pdf", status=409, **pdf)
        self.call("PUT", f"/library/{paper}/pdf?replace=true", **pdf)
        self.assertEqual(self.call("GET", f"/library/{paper}/pdf").content, second)
        jobs = "SELECT payload->>'pdf' FROM background_jobs WHERE workspace_id = %s AND kind = 'index_paper'"
        self.assertEqual(len(self.admin(jobs, self.team)), 1)
        # The first file comes back before the worker looks at it.
        self.call("PUT", f"/library/{paper}/pdf?replace=true", content=first, headers=pdf["headers"])
        self.assertEqual(self.admin(jobs, self.team), [(hashlib.sha256(first).hexdigest() + ".pdf",)])
        self.run_worker()
        self.assertEqual(self.files(), [hashlib.sha256(first).hexdigest() + ".pdf"])

        other = self.article("Other")
        shared = [self.visualization(item)["id"] for item in (paper, other)]
        self.refuse_outsiders("DELETE", f"/library/{paper}")
        self.call("DELETE", f"/library/{paper}", status=204)
        self.call("DELETE", f"/library/{paper}", status=404)
        self.run_worker()
        self.assertEqual(self.files(), [hashlib.sha256(b"<html>one</html>").hexdigest() + ".html"])
        self.assertEqual(self.call("GET", f"/library/{other}/viz/{shared[1]}").content, b"<html>one</html>")
        self.call("DELETE", f"/library/{other}/viz/{shared[1]}", status=204)
        self.run_worker()
        self.assertEqual(self.files(), [])
        self.assertEqual(self.admin("SELECT count(*) FROM library_files WHERE workspace_id = %s", self.team), [(0,)])

    def test_visualization_names_versions_and_the_request_flag(self):
        paper = self.article("Paper")
        self.call("PATCH", f"/library/{paper}", {"needs_viz": True})
        viz = self.visualization(paper)["id"]
        self.assertFalse(self.papers()[paper]["metadata"]["needs_viz"])
        self.assertEqual(self.papers()[paper]["preview"], {"id": viz, "revision": 1})
        path = f"/library/{paper}/viz/{viz}"
        self.refuse_outsiders("PATCH", path, {"title": "X"})
        self.call("PATCH", path, {"title": "Better"}, status=204)
        self.visualization(paper, b"<html>two</html>", viz=viz)
        self.call("POST", path + "/restore", {"revision": 1, "version": 1}, status=409)
        self.assertEqual(self.call("POST", path + "/restore", {"revision": 2, "version": 1}), {"revision": 3})
        self.call("POST", path + "/restore", {"revision": 3, "version": 9}, status=404)
        self.assertEqual(self.call("GET", path).content, b"<html>one</html>")
        self.assertEqual(self.call("GET", path + "/versions")[0]["note"], "restored version 1")
        self.assertEqual(self.call("GET", f"/library/{paper}")["visualizations"][0]["title"], "Better")

    def test_autosaves_are_one_version_and_numbers_never_repeat(self):
        paper = self.call("POST", "/library/md", {"request_id": str(uuid4()), "text": "", "filename": ""}, status=201)
        self.assertEqual(paper["title"], "Untitled note")
        path = f"/library/{paper['id']}/md"

        def save(revision, text, status=200, **options):
            user = options.pop("user", "demo")
            return self.call("PUT", path, {"revision": revision, "text": text, **options}, user=user, status=status)

        def revisions():
            return [item["revision"] for item in self.call("GET", path + "/versions")]

        save(1, "# Моя заметка\n\nтекст")
        self.assertEqual(self.papers()[paper["id"]]["title"], "Моя заметка")
        save(2, "b")
        for number in range(3, 7):
            save(number, "text " * number)
        self.assertEqual(revisions(), [7, 2])
        save(3, "stale", status=409)
        save(7, "other person", user="mate")
        save(8, "mine again")
        save(9, "kept apart", keep_previous=True)
        self.assertEqual(revisions(), [10, 9, 8, 7, 2])
        self.admin("UPDATE library_markdown SET happened_at = happened_at - 660000 WHERE workspace_id = %s", self.team)
        save(10, "after a pause")
        self.assertEqual(revisions()[:2], [11, 10])

        self.refuse_outsiders("DELETE", path)
        self.call("DELETE", path, {"revision": 3}, status=409)
        self.call("DELETE", path, {"revision": 11}, status=204)
        self.call("GET", path, status=404)
        self.assertEqual(save(0, "new")["revision"], 12)
        self.assertIn("filename*=UTF-8", self.call("GET", path + "/file").headers["content-disposition"])

    def test_links_and_repeated_requests(self):
        def download(url, folder):
            blob = b"%PDF-1.4 " + url.encode()
            name = hashlib.sha256(blob).hexdigest() + ".pdf"
            (folder / name).write_bytes(blob)
            return name, len(blob), "Some_paper.pdf"

        draft = {"request_id": str(uuid4()), "url": "https://example.org/a.pdf", "section": "Reading", "note": "why"}
        with patch("nextstack.library_writes.download_pdf", side_effect=download):
            paper = self.call("POST", "/library/link", draft, status=201)["id"]
            self.assertEqual(self.call("POST", "/library/link", draft, status=409)["detail"]["duplicate"]["id"], paper)
        saved = self.papers()[paper]
        self.assertEqual(
            (saved["title"], saved["metadata"]["note"], saved["pdf_size"] > 0), ("Some paper", "why", True)
        )
        page = {"request_id": str(uuid4()), "url": "https://example.org/page", "section": "reading"}
        with patch("nextstack.library_writes.download_pdf", side_effect=LibError(415, "This link opens a web page")):
            self.assertIn("web page", self.call("POST", "/library/link", page, status=415)["detail"])
            page.update(title="Page", keep_without_pdf=True)
            kept = self.call("POST", "/library/link", page, status=201)["id"]
        self.assertIsNone(self.papers()[kept]["pdf_size"])
        self.assertEqual(len(self.call("GET", "/library")["groups"]), 1)
        with patch("nextstack.library_writes.download_pdf") as never:
            self.call("POST", "/library/link", {**page, "url": "https://example.org/b"}, user="suspended", status=404)
            never.assert_not_called()
        # A real refusal, without any request to a private address.
        self.call("POST", "/library/link", {"request_id": str(uuid4()), "url": "http://127.0.0.1/a.pdf"}, status=400)

        document = {"request_id": str(uuid4()), "text": "# Notes\r\ntext", "filename": "x.md"}
        first = self.call("POST", "/library/md", document, status=201)
        self.assertEqual(self.call("POST", "/library/md", document, status=201), first)
        self.assertEqual(self.call("GET", f"/library/{first['id']}/md")["text"], "# Notes\ntext")
