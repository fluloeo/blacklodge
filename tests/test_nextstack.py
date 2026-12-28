"""Integration tests against a dedicated, migrated PostgreSQL test database."""

from __future__ import annotations

import os
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

if os.environ.get("BLACKLODGE_TEST_ADMIN_URL"):
    import psycopg
    from fastapi import HTTPException, Request
    from fastapi.testclient import TestClient
    from psycopg.types.json import Jsonb

    from nextstack.api import Identity, create_app
    from tests.team_keys import team_key

VISUAL = "11111111-1111-4111-8111-111111111111"
AUDIO = "22222222-2222-4222-8222-222222222222"
TASK = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
API = "/api/v2/workspaces"
NEXT_WEEK = int(time.time() + 7 * 86400) * 1000


@unittest.skipUnless(os.environ.get("BLACKLODGE_TEST_ADMIN_URL"), "requires dedicated PostgreSQL")
class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        with psycopg.connect(os.environ["BLACKLODGE_TEST_ADMIN_URL"]) as admin:
            admin.execute("UPDATE tasks SET done = false, revision = 1")
            admin.execute("UPDATE memberships SET active = true")
        self.app = create_app(self.identity)
        self.client = self.enterContext(TestClient(self.app))

    @staticmethod
    def identity(request: Request):
        user = request.headers.get("X-Test-User")
        if not user:
            raise HTTPException(401)
        return Identity(id=user, name=user)

    def get_tasks(self, team, user="demo"):
        return self.client.get(f"{API}/{team}/tasks", headers={"X-Test-User": user})

    def update(self, team, user="demo", **headers):
        return self.client.patch(
            f"{API}/{team}/tasks/{TASK}", json={"done": True, "revision": 1}, headers={"X-Test-User": user, **headers}
        )

    def test_team_selection_and_cross_team_write(self):
        self.assertEqual(self.client.get(API).status_code, 401)
        listing = self.client.get(API, headers={"X-Test-User": "visual-only"})
        self.assertEqual([team["id"] for team in listing.json()], [VISUAL])
        self.assertEqual(listing.headers["Cache-Control"], "private, no-store")
        self.assertEqual(self.get_tasks(AUDIO, "visual-only").status_code, 404)
        self.assertEqual(self.update(AUDIO, "visual-only").status_code, 404)
        self.assertEqual(self.get_tasks(AUDIO).json()[0]["title"], "Prepare paired audio samples")
        self.assertEqual(self.get_tasks(VISUAL).json()[0]["title"], "Compare token pruning methods")

    def test_stale_writes_and_same_origin(self):
        self.assertEqual(self.update(VISUAL, Origin="https://example.invalid").status_code, 403)
        with ThreadPoolExecutor(max_workers=2) as workers:
            results = list(workers.map(lambda _: self.update(VISUAL).status_code, range(2)))
        self.assertEqual(sorted(results), [200, 409])
        self.assertEqual(self.get_tasks(VISUAL).json()[0]["revision"], 2)
        self.assertFalse(self.get_tasks(AUDIO).json()[0]["done"])

    def test_database_policy_and_transaction_context(self):
        with self.app.state.pool.connection() as connection:
            with connection.transaction():
                connection.execute("SELECT set_config('blacklodge.user_id', 'demo', true)")
                connection.execute("SELECT set_config('blacklodge.workspace_id', %s, true)", (VISUAL,))
                rows = connection.execute("SELECT workspace_id::text FROM tasks").fetchall()
                self.assertEqual(rows, [{"workspace_id": VISUAL}])
                self.assertEqual(
                    connection.execute("UPDATE tasks SET done = true WHERE workspace_id = %s", (AUDIO,)).rowcount, 0
                )
            with connection.transaction():
                self.assertEqual(connection.execute("SELECT id FROM tasks").fetchall(), [])
                self.assertEqual(connection.execute("SELECT id FROM workspaces").fetchall(), [])

    def test_the_log_by_days_and_one_visit_a_day(self):
        route, headers = f"{API}/11111111-1111-4111-8111-111111111111", {"X-Test-User": "demo"}
        with psycopg.connect(os.environ["BLACKLODGE_TEST_ADMIN_URL"]) as admin:
            admin.execute("""
                INSERT INTO team_audit (workspace_id, actor, action, happened_at)
                SELECT '11111111-1111-4111-8111-111111111111', 'demo', action, moment FROM (
                    SELECT 'scheduled meeting' AS action, now() - interval '3 days' AS moment, 0 AS place
                    UNION ALL SELECT 'opened workspace', now() - interval '3 days' + n * interval '1 minute', n FROM generate_series(1, 150) n
                ) made ORDER BY place""")
        events = self.client.get(route + "/events", headers=headers).json()
        self.assertIn("scheduled meeting", [event["action"] for event in events])
        visits = sum(event["action"] == "opened workspace" for event in events)
        self.assertTrue(0 < visits < 10, visits)  # one a day for everyone, not 150
        # By days: every record is within reach, and the numbers agree with the lists.
        for zone in ("UTC", "Europe/Moscow", "America/New_York"):
            days = self.client.get(route + "/events/days", headers=headers, params={"zone": zone}).json()
            self.assertEqual([day["day"] for day in days], sorted((day["day"] for day in days), reverse=True))
            for day in days:
                self.assertEqual(
                    len(
                        self.client.get(
                            route + "/events", headers=headers, params={"zone": zone, "day": day["day"]}
                        ).json()
                    ),
                    day["records"],
                    day,
                )
            earlier = self.client.get(
                route + "/events/days", headers=headers, params={"zone": zone, "before": days[0]["day"]}
            ).json()
            self.assertEqual(earlier, days[1:])
        own = self.client.get(route + "/events", headers=headers, params={"person": "demo"}).json()
        self.assertTrue(own and len(own) <= len(events))
        self.assertEqual(
            self.client.get(route + "/events/days", headers=headers, params={"person": "nobody"}).json(), []
        )
        # A busy day comes in parts, without gaps and repeats, also when something new happens in between.
        with psycopg.connect(os.environ["BLACKLODGE_TEST_ADMIN_URL"], autocommit=True) as admin:
            add = lambda count: admin.execute(
                """
                INSERT INTO team_audit (workspace_id, actor, action, happened_at)
                SELECT '11111111-1111-4111-8111-111111111111', 'demo', 'busy day', timestamptz '2024-05-05 10:00+00' FROM generate_series(1, %s)""",
                (count,),
            )
            for count in (299, 1, 705):  # 299, 300 and 1005 in all
                add(count)
                seen, before = [], None
                while True:
                    part = self.client.get(
                        route + "/events",
                        headers=headers,
                        params={"day": "2024-05-05", **({"before": before} if before else {})},
                    ).json()
                    if len(seen) == 0 and count == 705:
                        add(1)
                    seen += [event["id"] for event in part]
                    if len(part) < 300:
                        break
                    before = seen[-1]
                self.assertEqual(len(seen), len(set(seen)))
                self.assertEqual(len(seen), {299: 299, 1: 300, 705: 1005}[count])
        for path in ("/events", "/events/days"):
            self.assertEqual(
                self.client.get(
                    route + path,
                    headers=headers,
                    params={"zone": "Mars/Base", "day": "2026-12-27", "before": "2026-12-27"},
                ).status_code,
                422,
            )
            self.assertEqual(self.client.get(route + path, headers={"X-Test-User": "visual-only"}).status_code, 403)

    def test_task_audit_records_committed_changes_and_keeps_visits_separate(self):
        headers = {"X-Test-User": "demo"}
        route = f"{API}/{VISUAL}"
        before = self.client.get(route + "/events", headers=headers).json()
        last_id = before[0]["id"] if before else 0
        with ThreadPoolExecutor(max_workers=2) as workers:
            results = list(workers.map(lambda _: self.update(VISUAL).status_code, range(2)))
        self.assertEqual(sorted(results), [200, 409])
        self.assertEqual(self.client.post(route + "/enter", json={}, headers=headers).status_code, 204)
        events = self.client.get(route + "/events", headers=headers).json()
        changes = [event for event in events if event["id"] > last_id and event["task_id"]]
        self.assertEqual([(item["task_id"], item["task_done"]) for item in changes], [(TASK, True)])
        people = self.client.get(route + "/members", headers=headers).json()
        owner = next(person for person in people if person["user_id"] == "demo")
        self.assertEqual(owner["last_action"], "updated task")
        self.assertGreaterEqual(owner["last_visit"], owner["last_action_at"])
        self.assertEqual(self.client.get(route + "/events", headers={"X-Test-User": "visual-only"}).status_code, 403)

    def test_revocation_applies_to_next_request(self):
        self.assertEqual(self.get_tasks(VISUAL, "visual-only").status_code, 200)
        with psycopg.connect(os.environ["BLACKLODGE_TEST_ADMIN_URL"]) as admin:
            admin.execute("UPDATE memberships SET active = false WHERE user_id = 'visual-only'")
        self.assertEqual(self.get_tasks(VISUAL, "visual-only").status_code, 404)

    def test_meeting_task_and_roadmap_workflow(self):
        from uuid import uuid4

        team = self.create_team()
        headers = {"X-Test-User": "demo"}
        outsider = {"X-Test-User": "visual-only"}
        meeting_body = {"scheduled_at": NEXT_WEEK}
        response = self.client.post(team + "/meetings", headers=headers, json=meeting_body)
        self.assertEqual(response.status_code, 201, response.text)
        meeting = response.json()["id"]
        self.assertEqual(self.client.post(team + "/meetings", headers=headers, json=meeting_body).status_code, 409)
        self.assertEqual(self.client.post(team + "/meetings", headers=outsider, json=meeting_body).status_code, 404)
        move = {"expected_at": meeting_body["scheduled_at"], "scheduled_at": meeting_body["scheduled_at"] + 1000}
        for _ in range(2):
            self.assertEqual(
                self.client.patch(f"{team}/meetings/{meeting}", headers=headers, json=move).status_code, 204
            )
        stale = dict(move, scheduled_at=move["scheduled_at"] + 1000)
        self.assertEqual(self.client.patch(f"{team}/meetings/{meeting}", headers=headers, json=stale).status_code, 409)
        history = self.client.get(team + "/meetings", headers=headers).json()[0]["reschedules"]
        self.assertEqual(
            [(entry["from_at"], entry["to_at"]) for entry in history], [(move["expected_at"], move["scheduled_at"])]
        )

        task_body = {"id": str(uuid4()), "title": "Review paper", "meeting_id": meeting}
        task_path = team + "/tasks/" + task_body["id"]
        with ThreadPoolExecutor(max_workers=2) as workers:
            attempts = list(
                workers.map(lambda _: self.client.post(team + "/tasks", headers=headers, json=task_body), range(2))
            )
        for response in attempts:
            self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual(attempts[0].json(), attempts[1].json())
        renamed = self.client.patch(
            task_path + "/title", headers=headers, json={"title": "Read the article", "revision": 1}
        )
        self.assertEqual(renamed.status_code, 200, renamed.text)
        self.assertEqual(
            self.client.patch(task_path, headers=headers, json={"done": True, "revision": 1}).status_code, 409
        )
        self.assertEqual(
            self.client.patch(task_path, headers=headers, json={"done": True, "revision": 2}).status_code, 200
        )
        self.assertEqual(self.client.post(task_path + "/roadmap", headers=outsider, json={}).status_code, 404)
        with ThreadPoolExecutor(max_workers=2) as workers:
            copies = list(
                workers.map(lambda _: self.client.post(task_path + "/roadmap", headers=headers, json={}), range(2))
            )
        for response in copies:
            self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(copies[0].json(), copies[1].json())
        self.assertEqual(
            self.client.post(f"{team}/meetings/{meeting}/finish", headers=headers, json={}).status_code, 204
        )
        stages = self.client.get(team + "/roadmap", headers=headers).json()
        self.assertEqual([(stage["status"], stage["meeting_id"]) for stage in stages], [("done", meeting)])
        self.assertEqual([item["text"] for item in stages[0]["items"]], ["Read the article"])  # no assignee, no prefix
        self.assertEqual(
            self.client.post(
                team + "/tasks", headers=headers, json=dict(task_body, id=str(uuid4()), meeting_id=99999)
            ).status_code,
            409,
        )
        events = self.client.get(team + "/events", headers=headers).json()
        self.assertEqual(sum(event["action"] == "added task to Roadmap" for event in events), 0)  # it was there already

    def test_real_entrypoint_reuses_legacy_session(self):
        from io import BytesIO

        with TestClient(create_app()) as client:
            self.assertEqual(client.get(API).status_code, 401)
            with (
                patch.dict(os.environ, BLACKLODGE_SIGN_IN_URL="http://127.0.0.1:8080"),
                patch(
                    "nextstack.api.sign_in_http.open",
                    return_value=BytesIO(b'{"user":{"id":"visual-only","name":"Researcher"}}'),
                ) as upstream,
            ):
                client.cookies.set("rs_session", "synthetic")
                result = client.get(API)
            self.assertEqual(upstream.call_args.args[0].get_header("Cookie"), "rs_session=synthetic")
            self.assertEqual([w["id"] for w in result.json()], [VISUAL])

    def create_team(self, name="Test team"):
        response = self.client.post(API, json={"name": name, "key": team_key()}, headers={"X-Test-User": "demo"})
        self.assertEqual(response.status_code, 201, response.text)
        team = API + "/" + response.json()["id"]
        self.addCleanup(self.delete_team, response.json()["id"])
        return team

    def test_manual_roadmap_stage_lifecycle_and_team_boundaries(self):
        from uuid import uuid4

        team = self.create_team()
        other = self.create_team("Other Roadmap")
        headers = {"X-Test-User": "demo"}
        route = team + "/roadmap/stages"
        first = {"title": "First", "status": "next", "request_id": str(uuid4())}

        added = self.client.post(route, headers=headers, json=first)
        self.assertEqual(added.status_code, 201, added.text)
        stage_id = added.json()["id"]
        self.assertEqual(self.client.post(route, headers=headers, json=first).json(), added.json())
        second = self.client.post(route, headers=headers, json={**first, "title": "Second", "request_id": str(uuid4())})
        self.assertEqual(second.status_code, 201, second.text)

        stages = lambda: self.client.get(team + "/roadmap", headers=headers).json()
        version = stages()[0]["revision"]
        item = route + f"/{stage_id}"
        edit = {"title": "Edited", "status": "now", "period": "Spring", "note": "New note", "revision": version}
        self.assertEqual(self.client.patch(item, headers={"X-Test-User": "visual-only"}, json=edit).status_code, 404)
        self.assertEqual(
            self.client.patch(other + f"/roadmap/stages/{stage_id}", headers=headers, json=edit).status_code, 404
        )
        with ThreadPoolExecutor(max_workers=2) as workers:
            outcomes = list(
                workers.map(lambda _: self.client.patch(item, headers=headers, json=edit).status_code, range(2))
            )
        self.assertEqual(sorted(outcomes), [200, 409])
        self.assertEqual(stages()[0]["note"], "New note")
        moved = self.client.post(
            item + "/move", headers=headers, json={"revision": stages()[0]["revision"], "direction": "later"}
        )
        self.assertEqual(moved.status_code, 204, moved.text)
        self.assertEqual([stage["title"] for stage in stages()], ["Second", "Edited"])
        self.assertEqual(
            self.client.request("DELETE", item, headers=headers, json={"revision": version}).status_code, 409
        )
        self.assertEqual(
            self.client.request(
                "DELETE", item, headers=headers, json={key: stages()[1][key] for key in ("revision", "state")}
            ).status_code,
            204,
        )
        self.assertEqual([stage["title"] for stage in stages()], ["Second"])

    def test_arxiv_search_import_and_versioned_library_moves(self):
        from uuid import uuid4

        team = self.create_team()
        other = self.create_team("Other library")
        team_id, other_id = [route.rsplit("/", 1)[1] for route in (team, other)]
        with psycopg.connect(os.environ["BLACKLODGE_TEST_ADMIN_URL"]) as admin:
            admin.execute(
                "INSERT INTO library_groups VALUES (%s, 1, 'Team shelf', 0, 0), (%s, 2, 'Other shelf', 0, 0)",
                (team_id, other_id),
            )
        headers = {"X-Test-User": "demo"}
        route = team + "/library"
        result = {
            "arxiv_id": "2401.01234",
            "title": "Search result",
            "authors": "Example Author",
            "year": 2024,
            "abstract": "Example abstract",
        }
        with patch("nextstack.library_writes.arxiv_search", return_value=[result]) as upstream:
            denied = self.client.get(route + "/arxiv/search?q=tokens", headers={"X-Test-User": "visual-only"})
            self.assertEqual(denied.status_code, 404)
            upstream.assert_not_called()
            invalid = self.client.post(
                route + "/arxiv", headers=headers, json={"request_id": str(uuid4()), "arxiv_id": "https://["}
            )
            self.assertEqual(invalid.status_code, 422)
            upstream.assert_not_called()
            self.assertEqual(self.client.get(route + "/arxiv/search?q=tokens", headers=headers).json(), [result])
            draft = {"request_id": str(uuid4()), "arxiv_id": "https://arxiv.org/abs/2401.01234v2", "group_id": 1}
            added = self.client.post(route + "/arxiv", headers=headers, json=draft)
            self.assertEqual(added.status_code, 201, added.text)
            duplicate = self.client.post(route + "/arxiv", headers=headers, json={**draft, "request_id": str(uuid4())})
            self.assertEqual(duplicate.json(), added.json())
            self.assertEqual(upstream.call_args.args, ("2401.01234",))

        paper = route + f"/{added.json()['id']}"
        self.assertEqual(self.client.get(paper, headers=headers).json()["metadata"]["arxiv_id"], result["arxiv_id"])
        self.assertEqual(
            self.client.patch(paper + "/section", headers=headers, json={"revision": 1, "group_id": 2}).status_code, 404
        )
        self.assertEqual(
            self.client.patch(paper + "/section", headers=headers, json={"revision": 1, "group_id": None}).status_code,
            200,
        )
        self.assertEqual(
            self.client.patch(paper + "/section", headers=headers, json={"revision": 1, "group_id": 1}).status_code, 409
        )
        self.assertIsNone(self.client.get(paper, headers=headers).json()["group_id"])
        self.assertEqual(self.client.get(other + "/library", headers=headers).json()["papers"], [])

    def test_retried_team_creation_is_atomic_and_scoped_to_the_creator(self):
        from uuid import uuid4

        key, keys = str(uuid4()), {"demo": team_key(), "another-creator": team_key()}

        def create(user="demo", name="One team"):
            return self.client.post(
                API, json={"name": name, "key": keys[user]}, headers={"X-Test-User": user, "Idempotency-Key": key}
            )

        with ThreadPoolExecutor(max_workers=2) as workers:
            attempts = list(workers.map(lambda _: create(), range(2)))
        for response in attempts:
            self.assertEqual(response.status_code, 201, response.text)
            self.addCleanup(self.delete_team, response.json()["id"])
        team = attempts[0].json()["id"]
        self.assertEqual(attempts[1].json(), attempts[0].json())
        self.assertEqual(create(name="Different team").status_code, 409)

        other = create(user="another-creator")
        self.assertEqual(other.status_code, 201, other.text)
        self.addCleanup(self.delete_team, other.json()["id"])
        self.assertNotEqual(other.json()["id"], team)

        events = self.client.get(f"{API}/{team}/events", headers={"X-Test-User": "demo"}).json()
        self.assertEqual([event["action"] for event in events], ["created team"])
        with psycopg.connect(os.environ["BLACKLODGE_TEST_ADMIN_URL"]) as admin:
            admin.execute("UPDATE memberships SET active = false WHERE workspace_id = %s", (team,))
        self.assertEqual(create().status_code, 404)
        self.delete_team(team)
        self.assertEqual(create().status_code, 404)

    @staticmethod
    def delete_team(team):
        with psycopg.connect(os.environ["BLACKLODGE_TEST_ADMIN_URL"]) as admin:
            admin.execute("DELETE FROM workspaces WHERE id = %s", (team,))

    def new_invite(self, team, user="demo"):
        response = self.client.post(team + "/invites", json={}, headers={"X-Test-User": user})
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def invitation(self, action, token, user):
        return self.client.post(
            f"/api/v2/invitations/{action}", json={"token": token}, headers={"X-Test-User": user} if user else {}
        )

    def test_one_time_invite_is_atomic_and_preview_is_read_only(self):
        team = self.create_team()
        token = self.new_invite(team)["token"]
        self.assertEqual(self.invitation("preview", token, None).status_code, 401)
        self.assertEqual(self.invitation("preview", token, "new-a").json()["name"], "Test team")
        self.assertEqual(self.invitation("accept", token, "demo").status_code, 200)
        with ThreadPoolExecutor(max_workers=2) as workers:
            outcomes = list(
                workers.map(lambda user: self.invitation("accept", token, user).status_code, ("new-a", "new-b"))
            )
        self.assertEqual(sorted(outcomes), [200, 404])
        winner = "new-a" if outcomes[0] == 200 else "new-b"
        loser = "new-b" if outcomes[0] == 200 else "new-a"
        self.assertEqual(self.client.get(team + "/tasks", headers={"X-Test-User": winner}).status_code, 200)
        self.assertEqual(self.client.get(team + "/tasks", headers={"X-Test-User": loser}).status_code, 404)
        self.assertEqual(self.client.get(team + "/members", headers={"X-Test-User": winner}).status_code, 403)
        self.assertEqual(self.invitation("preview", token, winner).status_code, 404)

    def test_revoke_and_expiry(self):
        team = self.create_team()
        invite = self.new_invite(team)
        result = self.client.post(
            team + "/invites/" + invite["id"] + "/revoke", json={}, headers={"X-Test-User": "demo"}
        )
        self.assertEqual(result.status_code, 204)
        self.assertEqual(self.invitation("accept", invite["token"], "guest").status_code, 404)
        expired = self.new_invite(team)
        with psycopg.connect(os.environ["BLACKLODGE_TEST_ADMIN_URL"]) as admin:
            admin.execute(
                "UPDATE invitations SET expires_at = now() - interval '1 second' WHERE id = %s", (expired["id"],)
            )
            self.assertIsNone(
                admin.execute("SELECT id FROM invitations WHERE digest = %s", (expired["token"],)).fetchone()
            )
        self.assertEqual(self.invitation("accept", expired["token"], "guest").status_code, 404)

    def test_the_owner_renames_the_team(self):
        path = self.create_team()
        self.assertEqual(self.invitation("accept", self.new_invite(path)["token"], "guest").status_code, 200)
        name = lambda: next(
            team["name"]
            for team in self.client.get("/api/v2/workspaces", headers={"X-Test-User": "demo"}).json()
            if path.endswith(team["id"])
        )
        rename = lambda user, label: (
            self.client.patch(path, headers={"X-Test-User": user}, json={"name": label}).status_code
        )
        self.assertEqual(rename("demo", "  Another name  "), 204)
        self.assertEqual(
            (rename("guest", "Mine"), rename("stranger", "Mine"), rename("demo", "   "), rename("demo", "x" * 81)),
            (403, 404, 422, 422),
        )
        self.assertEqual(name(), "Another name")
        events = self.client.get(path + "/events", headers={"X-Test-User": "demo"}).json()
        self.assertEqual([event["action"] for event in events].count("renamed team"), 1)

    def test_role_changes_rename_restore_and_transfer(self):
        team = self.create_team()
        token = self.new_invite(team)["token"]
        self.assertEqual(self.invitation("accept", token, "guest").status_code, 200)

        def change(action, actor="demo", target="guest", **data):
            return self.client.patch(
                team + "/members/" + target, json={"action": action, **data}, headers={"X-Test-User": actor}
            )

        self.assertEqual(change("rename", actor="guest", name={"name": "Guest name"}).status_code, 403)
        self.assertEqual(change("rename", name={"name": "Guest name"}).status_code, 204)
        self.assertEqual(change("suspend").status_code, 422)
        self.assertEqual(change("promote").status_code, 204)
        self.assertEqual(change("remove").status_code, 204)
        self.assertEqual(self.client.get(team + "/tasks", headers={"X-Test-User": "guest"}).status_code, 404)
        self.assertEqual(self.invitation("accept", self.new_invite(team)["token"], "guest").status_code, 403)
        personal = self.client.post(team + "/invites", json={"person": "guest"}, headers={"X-Test-User": "demo"}).json()
        # Someone else can neither join by this link nor spend it.
        refused = self.invitation("accept", personal["token"], "visual-only")
        self.assertEqual(
            (refused.status_code, refused.json()["detail"]), (403, "This link is for another person. Ask for your own.")
        )
        members = self.client.get(team + "/members", headers={"X-Test-User": "demo"}).json()
        self.assertNotIn("visual-only", [member["user_id"] for member in members])
        self.assertEqual(self.invitation("accept", personal["token"], "guest").status_code, 200)
        self.assertEqual(self.invitation("accept", personal["token"], "visual-only").status_code, 404)
        members = self.client.get(team + "/members", headers={"X-Test-User": "demo"}).json()
        self.assertEqual(
            [(m["role"], m["active"], m["removed"]) for m in members if m["user_id"] == "guest"],
            [("member", True, False)],
        )
        # Removing takes back a personal link that was not used yet.
        self.assertEqual(change("remove").status_code, 204)
        personal = self.client.post(team + "/invites", json={"person": "guest"}, headers={"X-Test-User": "demo"}).json()
        self.assertEqual(change("remove").status_code, 204)
        self.assertEqual(self.invitation("accept", personal["token"], "guest").status_code, 404)
        self.assertEqual(change("restore").status_code, 204)
        self.assertEqual(change("promote").status_code, 204)
        self.assertEqual(change("remove", actor="guest", target="demo").status_code, 403)
        self.assertEqual(change("transfer").status_code, 204)
        self.assertEqual(change("promote", target="demo").status_code, 403)
        events = self.client.get(team + "/events", headers={"X-Test-User": "guest"}).json()
        self.assertIn("transfer", [event["action"] for event in events])
        self.assertNotIn(token, str(events))
        self.assertEqual(change("remove", actor="guest", target="demo").status_code, 204)
        self.assertEqual(self.client.get(team + "/tasks", headers={"X-Test-User": "demo"}).status_code, 404)
        self.assertEqual(self.get_tasks(VISUAL).status_code, 200)
        members = self.client.get(team + "/members", headers={"X-Test-User": "guest"}).json()
        self.assertEqual(next(person["name"] for person in members if person["role"] == "owner"), "Guest name")

    def library_fixture(self, team, storage, last_viz=8):
        """An article with a PDF, a document of two revisions and a presentation of two revisions. Later ids were used and deleted."""
        import hashlib

        blobs = (b"%PDF-1.4\ndemo\n", b"<html>old</html>", b"<html>new</html>")
        names = [
            hashlib.sha256(blob).hexdigest() + ext for blob, ext in zip(blobs, (".pdf", ".html", ".html"), strict=True)
        ]
        folder = storage / str(team)
        folder.mkdir(parents=True)
        for name, blob in zip(names, blobs, strict=True):
            (folder / name).write_bytes(blob)
        facts = {
            "kind": "upload",
            "notion_url": "https://notion.so/example",
            "source_url": "https://example.test",
            "created_at": 1,
        }
        with psycopg.connect(os.environ["BLACKLODGE_TEST_ADMIN_URL"]) as db, db.cursor() as cursor:
            cursor.execute("INSERT INTO library_groups VALUES (%s, 4, 'Methods', 0, 1)", (team,))
            cursor.executemany(
                "INSERT INTO library_files VALUES (%s, %s, %s)",
                [(team, name, len(blob)) for name, blob in zip(names, blobs, strict=True)],
            )
            cursor.execute(
                "INSERT INTO library_papers VALUES (%s, 7, 4, 'Test paper', %s, %s)", (team, names[0], Jsonb(facts))
            )
            cursor.executemany(
                "INSERT INTO library_markdown VALUES (%s, 7, %s, %s, %s, %s, %s, %s)",
                [
                    (team, 2, None, True, "Current", "New editor", 3),
                    (team, 1, 11, False, "Earlier note", "First editor", 2),
                ],
            )
            cursor.execute(
                "INSERT INTO library_visualizations VALUES (%s, 8, 7, 'Graph', %s)",
                (team, Jsonb({"added_by": "", "created_at": 1, "updated_at": 3})),
            )
            cursor.executemany(
                "INSERT INTO library_visualization_files VALUES (%s, 8, %s, %s, %s, %s, %s, %s, %s)",
                [
                    (team, 2, None, True, names[2], "New editor", "Latest", 3),
                    (team, 1, 12, False, names[1], "First editor", "Prior", 2),
                ],
            )
            cursor.executemany(
                "INSERT INTO team_counters VALUES (%s, %s, %s)",
                [(team, "library_papers", 22), (team, "library_visualizations", last_viz)],
            )
        return names, blobs

    def test_task_materials_survive_carry_and_roadmap_keeps_assignee(self):
        import tempfile
        from pathlib import Path
        from uuid import UUID, uuid4

        route = self.create_team()
        team = UUID(route.rsplit("/", 1)[1])
        self.library_fixture(team, Path(self.enterContext(tempfile.TemporaryDirectory())))
        with psycopg.connect(os.environ["BLACKLODGE_TEST_ADMIN_URL"]) as target:
            target.execute(
                "INSERT INTO memberships (workspace_id, user_id, role, name) VALUES (%s, %s, %s, %s)",
                (team, "teammate", "member", "Teammate"),
            )
        headers = {"X-Test-User": "demo"}
        other = {"X-Test-User": "visual-only"}
        first = self.client.post(route + "/meetings", headers=headers, json={"scheduled_at": NEXT_WEEK}).json()["id"]
        task = str(uuid4())
        task_path = route + "/tasks/" + task
        draft = {"id": task, "title": "Review paper", "meeting_id": first, "assignee_user_id": "demo"}
        self.assertEqual(self.client.post(route + "/tasks", headers=headers, json=draft).status_code, 201)
        completed = str(uuid4())
        self.assertEqual(
            self.client.post(route + "/tasks", headers=headers, json=dict(draft, id=completed)).status_code, 201
        )
        self.assertEqual(
            self.client.patch(
                route + "/tasks/" + completed, headers=headers, json={"done": True, "revision": 1}
            ).status_code,
            200,
        )
        article = route + "/library/7"
        link = task_path + "/papers/7"
        report = task_path + "/reports/" + str(uuid4())
        md = "# Итоги\r\n<em>test</em>\r\n".encode()
        upload_headers = dict(headers, **{"Content-Type": "text/markdown"})
        for _ in range(2):
            self.assertEqual(self.client.put(link, headers=headers, json={}).status_code, 204)
            response = self.client.put(report, headers=upload_headers, params={"filename": "отчёт.md"}, content=md)
            self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual(
            self.client.put(
                report, headers=upload_headers, params={"filename": "x.md"}, content=b"different"
            ).status_code,
            409,
        )
        self.assertEqual(
            self.client.put(report, headers=upload_headers, params={"filename": "x.html"}, content=md).status_code, 400
        )
        with patch("nextstack.task_materials.MAX_REPORT_BYTES", 2):
            self.assertEqual(
                self.client.put(report, headers=upload_headers, params={"filename": "x.md"}, content=md).status_code,
                413,
            )
        attachment = self.client.get(report + "?download=true", headers=headers)
        self.assertEqual(attachment.content, md)
        self.assertIn("attachment;", attachment.headers["content-disposition"])
        self.assertEqual(attachment.headers["cache-control"], "private, no-store")
        self.assertEqual(self.client.get(report, headers=other).status_code, 404)
        self.assertEqual(self.client.get(article, headers=other).status_code, 404)
        self.assertEqual(self.client.put(link, headers=other, json={}).status_code, 404)
        self.assertEqual(self.client.get(article, headers=headers).json()["used_in_tasks"][0]["id"], task)

        self.assertEqual(
            self.client.post(f"{route}/meetings/{first}/finish", headers=headers, json={}).status_code, 204
        )
        second = self.client.post(route + "/meetings", headers=headers, json={"scheduled_at": NEXT_WEEK + 1}).json()[
            "id"
        ]
        move = {"meeting_id": second, "revision": 1}
        self.assertEqual(
            self.client.post(
                route + "/tasks/" + completed + "/carry", headers=headers, json=dict(move, revision=2)
            ).status_code,
            409,
        )
        with ThreadPoolExecutor(max_workers=2) as workers:
            repeats = list(
                workers.map(lambda _: self.client.post(task_path + "/carry", headers=headers, json=move), range(2))
            )
        for response in repeats:
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual((response.json()["id"], response.json()["meeting_id"]), (task, second))
        materials = self.client.get(task_path + "/materials", headers=headers).json()
        self.assertEqual([item["filename"] for item in materials["reports"]], ["отчёт.md"])
        self.assertEqual([paper["id"] for paper in materials["papers"]], [7])
        self.assertEqual(
            [(move["from_meeting_id"], move["to_meeting_id"]) for move in materials["moves"]], [(first, second)]
        )
        self.assertEqual(
            self.client.patch(task_path, headers=headers, json={"done": True, "revision": 2}).status_code, 200
        )
        self.assertEqual(self.client.post(task_path + "/roadmap", headers=headers, json={}).status_code, 200)
        second_task = dict(draft, id=str(uuid4()), meeting_id=second)
        second_path = route + "/tasks/" + second_task["id"]
        self.assertEqual(self.client.post(route + "/tasks", headers=headers, json=second_task).status_code, 201)
        self.assertEqual(
            self.client.patch(
                second_path + "/title",
                headers=headers,
                json={
                    "title": "Run experiment",
                    "assignee_user_id": "teammate",
                    "revision": 1,
                },
            ).status_code,
            200,
        )
        self.assertEqual(
            self.client.patch(second_path, headers=headers, json={"done": True, "revision": 2}).status_code, 200
        )
        self.assertEqual(self.client.post(second_path + "/roadmap", headers=headers, json={}).status_code, 200)
        held, stage = self.client.get(route + "/roadmap", headers=headers).json()
        self.assertEqual((held["meeting_id"], [item["task_id"] for item in held["items"]]), (first, [completed]))
        self.assertEqual(stage["meeting_id"], second)
        self.assertEqual([item["assignee_user_id"] for item in stage["items"]], ["demo", "teammate"])
        self.assertEqual(self.client.delete(link, headers=headers).status_code, 415)
        self.assertEqual(self.client.request("DELETE", link, headers=headers, json={}).status_code, 204)
        self.assertEqual(self.client.get(article, headers=headers).json()["used_in_tasks"], [])
        self.assertEqual(self.client.request("DELETE", report, headers=headers, json={}).status_code, 204)
        self.assertEqual(self.client.get(report, headers=headers).status_code, 404)

    def test_library_shows_history_links_and_files_to_the_team_only(self):
        import tempfile
        from pathlib import Path
        from uuid import UUID

        route = self.create_team()
        team = UUID(route.rsplit("/", 1)[1])
        storage = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, BLACKLODGE_FILE_ROOT=str(storage)))
        _, blobs = self.library_fixture(team, storage)

        api = route + "/library"
        headers = {"X-Test-User": "demo"}
        listing = self.client.get(api, headers=headers).json()
        self.assertEqual(listing["groups"][0]["id"], listing["papers"][0]["group_id"])
        self.assertEqual(listing["papers"][0]["metadata"]["notion_url"], "https://notion.so/example")
        detail = self.client.get(api + "/7", headers=headers).json()
        self.assertEqual(detail["visualizations"][0]["id"], 8)
        self.assertEqual(self.client.get(api + "/7/md", headers=headers).json()["text"], "Current")
        old = self.client.get(api + "/7/md/versions/1", headers=headers).json()
        self.assertEqual((old["legacy_version_id"], old["text"]), (11, "Earlier note"))
        self.assertEqual(
            [r["revision"] for r in self.client.get(api + "/7/md/versions", headers=headers).json()], [2, 1]
        )
        self.assertEqual(
            [r["revision"] for r in self.client.get(api + "/7/viz/8/versions", headers=headers).json()], [2, 1]
        )
        for suffix, blob in (("/pdf", blobs[0]), ("/viz/8", blobs[2]), ("/viz/8/versions/1", blobs[1])):
            response = self.client.get(api + "/7" + suffix, headers=headers)
            self.assertEqual((response.status_code, response.content), (200, blob))
            self.assertEqual(response.headers["Cache-Control"], "private, no-store")
            if "viz" in suffix:
                self.assertIn("sandbox allow-scripts", response.headers["Content-Security-Policy"])
                shown = self.client.get(api + "/7" + suffix + "?show=light", headers=headers)
                self.assertEqual((shown.status_code, shown.headers["Cache-Control"]), (200, "private, no-store"))
                self.assertEqual(shown.headers["Content-Security-Policy"], response.headers["Content-Security-Policy"])
            self.assertEqual(self.client.get(api + "/7" + suffix).status_code, 401)
            self.assertEqual(
                self.client.get(api + "/7" + suffix, headers={"X-Test-User": "visual-only"}).status_code, 404
            )
        self.assertEqual(self.client.get(api + "/7/pdf", headers={**headers, "Range": "bytes=0-3"}).content, b"%PDF")
        self.assertEqual(self.client.get(API + "/" + AUDIO + "/library/7/pdf", headers=headers).status_code, 404)
        self.assertEqual(self.client.get(api + "/999/viz/8", headers=headers).status_code, 404)

    def test_library_markdown_save_preserves_history_and_rejects_concurrent_stale_edits(self):
        import tempfile
        from pathlib import Path
        from uuid import UUID

        route = self.create_team()
        team = UUID(route.rsplit("/", 1)[1])
        self.library_fixture(team, Path(self.enterContext(tempfile.TemporaryDirectory())))
        with psycopg.connect(os.environ["BLACKLODGE_TEST_ADMIN_URL"]) as target:
            target.execute(
                """
                INSERT INTO library_papers (workspace_id, id, title, metadata)
                VALUES (%s, 999, 'Untouched article', '{}')
            """,
                (team,),
            )
        article = route + "/library/7"
        markdown = article + "/md"
        headers = {"X-Test-User": "demo"}
        outsider = {"X-Test-User": "visual-only"}
        self.assertTrue(self.client.get(article, headers=headers).json()["has_markdown"])
        self.assertEqual(
            self.client.put(markdown, headers=outsider, json={"revision": 2, "text": "Other"}).status_code, 404
        )
        self.assertEqual(
            self.client.put(markdown, headers=headers, json={"revision": 2, "text": "я" * 524289}).status_code, 413
        )
        with ThreadPoolExecutor(max_workers=2) as workers:
            saves = list(
                workers.map(
                    lambda text: self.client.put(markdown, headers=headers, json={"revision": 2, "text": text}),
                    ["New notes A", "New notes B"],
                )
            )
        self.assertEqual(sorted(save.status_code for save in saves), [200, 409])
        saved = next(save.json() for save in saves if save.status_code == 200)
        self.assertEqual((saved["revision"], saved["current"]), (3, True))
        self.assertEqual(
            self.client.put(markdown, headers=headers, json={"revision": 3, "text": saved["text"]}).json(), saved
        )
        versions = self.client.get(markdown + "/versions", headers=headers).json()
        self.assertEqual([(row["revision"], row["current"]) for row in versions], [(3, True), (2, False), (1, False)])
        self.assertEqual(self.client.get(markdown + "/versions/2", headers=headers).json()["text"], "Current")
        new_article = route + "/library/999/md"
        self.assertEqual(
            self.client.put(new_article, headers=headers, json={"revision": 0, "text": "# Notes"}).json()["revision"], 1
        )
        self.assertTrue(self.client.get(route + "/library/999", headers=headers).json()["has_markdown"])

    def test_new_article_and_pdf_upload_are_private_and_retryable(self):
        import tempfile
        from pathlib import Path
        from uuid import UUID, uuid4

        route = self.create_team()
        team = UUID(route.rsplit("/", 1)[1])
        storage = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, BLACKLODGE_FILE_ROOT=str(storage)))
        self.library_fixture(team, storage)

        library = route + "/library"
        headers = {"X-Test-User": "demo"}
        outsider = {"X-Test-User": "visual-only"}
        draft = {
            "title": "New research",
            "request_id": str(uuid4()),
            "group_id": 4,
            "source_url": "https://example.org/paper",
        }
        self.assertEqual(self.client.post(library, headers=outsider, json=draft).status_code, 404)
        with ThreadPoolExecutor(max_workers=2) as workers:
            results = list(workers.map(lambda _: self.client.post(library, headers=headers, json=draft), range(2)))
        for result in results:
            self.assertEqual(result.status_code, 201, result.text)
        self.assertEqual([result.json()["id"] for result in results], [23, 23])
        self.assertEqual(
            self.client.post(library, headers=headers, json=dict(draft, title="Different")).status_code, 409
        )
        article = library + "/23"
        upload = article + "/pdf"
        blob = b"%PDF-1.4\nfixture bytes\n%%EOF"
        pdf_headers = dict(headers, **{"Content-Type": "application/pdf"})
        self.assertEqual(
            self.client.put(
                upload, headers=dict(outsider, **{"Content-Type": "application/pdf"}), content=blob
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.put(upload, headers={**pdf_headers, "Origin": "https://example.org"}, content=blob).status_code,
            403,
        )
        self.assertEqual(self.client.put(upload, headers=pdf_headers, content=b"<html>not PDF</html>").status_code, 415)
        with patch("nextstack.library_writes.MAX_PDF_BYTES", len(blob) - 1):
            self.assertEqual(self.client.put(upload, headers=pdf_headers, content=blob).status_code, 413)
        with patch("nextstack.library_writes.publish_files", side_effect=OSError("disk error")):
            self.assertEqual(self.client.put(upload, headers=pdf_headers, content=blob).status_code, 503)
        self.assertEqual(self.client.get(upload, headers=headers).status_code, 404)
        with ThreadPoolExecutor(max_workers=2) as workers:
            uploads = list(workers.map(lambda _: self.client.put(upload, headers=pdf_headers, content=blob), range(2)))
        for response in uploads:
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["size"], len(blob))
        self.assertEqual(self.client.put(upload, headers=pdf_headers, content=blob + b"conflict").status_code, 409)
        self.assertEqual(self.client.get(upload, headers=headers).content, blob)
        self.assertEqual(self.client.get(upload, headers=outsider).status_code, 404)
        detail = self.client.get(article, headers=headers).json()
        self.assertEqual((detail["group_id"], detail["pdf_size"]), (4, len(blob)))
        self.assertFalse(list(storage.glob(".upload-*")))
        events = self.client.get(route + "/events", headers=headers).json()
        self.assertEqual([event["action"] for event in events].count("attached library PDF"), 1)

    def test_html_visualization_create_and_revision_history(self):
        import json
        import tempfile
        from pathlib import Path
        from urllib.parse import quote
        from uuid import UUID, uuid4

        route = self.create_team()
        team = UUID(route.rsplit("/", 1)[1])
        storage = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, BLACKLODGE_FILE_ROOT=str(storage)))
        _, blobs = self.library_fixture(team, storage, last_viz=20)
        article = route + "/library/7"
        base = article + "/viz"
        headers = {"X-Test-User": "demo"}

        def upload_headers(data, user="demo"):
            return {
                "X-Test-User": user,
                "Content-Type": "text/html",
                "X-Visualization-Metadata": quote(json.dumps(data, ensure_ascii=False)),
            }

        html = "\ufeff\n<!doctype html><h1>Исходная версия</h1>".encode()
        create = {"request_id": str(uuid4()), "title": "Новая карта", "note": "Первая"}
        self.assertEqual(
            self.client.post(base, headers=upload_headers(create, "visual-only"), content=html).status_code, 404
        )
        self.assertEqual(self.client.post(base, headers=upload_headers(create), content=b"not html").status_code, 415)
        self.assertEqual(
            self.client.post(base, headers=upload_headers(create), content=b"<p>\xff</p>").status_code, 415
        )
        with patch("nextstack.library_writes.MAX_HTML_BYTES", len(html) - 1):
            self.assertEqual(self.client.post(base, headers=upload_headers(create), content=html).status_code, 413)
        with ThreadPoolExecutor(max_workers=2) as workers:
            created = list(
                workers.map(lambda _: self.client.post(base, headers=upload_headers(create), content=html), range(2))
            )
        for result in created:
            self.assertEqual(result.status_code, 201, result.text)
            self.assertEqual(result.json()["id"], 21)
        self.assertEqual(
            self.client.post(base, headers=upload_headers(create), content=b"<p>Different</p>").status_code, 409
        )
        first = self.client.get(base + "/21/versions/1", headers=headers)
        self.assertEqual(first.content, html)
        self.assertIn("sandbox allow-scripts", first.headers["Content-Security-Policy"])
        self.assertEqual(first.headers["Cache-Control"], "private, no-store")
        self.assertEqual(
            self.client.get(base + "/21/versions/1", headers={"X-Test-User": "visual-only"}).status_code, 404
        )

        earlier = base + "/8"
        candidate = {"revision": 2, "note": "Пересчитано"}
        with patch("nextstack.library_writes.publish_files", side_effect=OSError("disk error")):
            self.assertEqual(self.client.put(earlier, headers=upload_headers(candidate), content=html).status_code, 503)
        self.assertEqual(self.client.get(earlier, headers=headers).content, blobs[2])
        competing = [b"<html>Update A</html>", b"<html>Update B</html>"]
        with ThreadPoolExecutor(max_workers=2) as workers:
            updates = list(
                workers.map(
                    lambda body: self.client.put(earlier, headers=upload_headers(candidate), content=body), competing
                )
            )
        self.assertEqual(sorted(result.status_code for result in updates), [200, 409])
        saved = competing[next(i for i, result in enumerate(updates) if result.status_code == 200)]
        self.assertEqual(
            self.client.put(earlier, headers=upload_headers(candidate), content=saved).json(), {"revision": 3}
        )
        self.assertEqual(self.client.get(earlier, headers=headers).content, saved)
        self.assertEqual(self.client.get(earlier + "/versions/2", headers=headers).content, blobs[2])
        self.assertEqual(self.client.get(earlier + "/versions/1", headers=headers).content, blobs[1])
        history = self.client.get(earlier + "/versions", headers=headers).json()
        self.assertEqual(
            [(entry["revision"], entry["current"]) for entry in history], [(3, True), (2, False), (1, False)]
        )
        self.assertEqual(history[0]["note"], candidate["note"])
        self.assertEqual(history[-1]["legacy_version_id"], 12)
        detail = self.client.get(article, headers=headers).json()
        self.assertEqual([(item["id"], item["revision"]) for item in detail["visualizations"]], [(8, 3), (21, 1)])
        self.assertFalse(list(storage.glob(".upload-*")))
        actions = [event["action"] for event in self.client.get(route + "/events", headers=headers).json()]
        self.assertEqual(actions.count("created library visualization"), 1)
        self.assertEqual(actions.count("saved library visualization version"), 1)
