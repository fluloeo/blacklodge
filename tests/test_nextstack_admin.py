"""Keys for new teams and the panel of the site administrator."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch
from urllib.parse import quote

if os.environ.get("BLACKLODGE_TEST_ADMIN_URL"):
    from fastapi import HTTPException, Request

    from nextstack.admin import key_digest, new_key
    from nextstack.api import Identity
    from tests.team_keys import team_key
    from tests.test_nextstack_parity import API, ParityCase

    ADMIN = "/api/v2/admin"
else:
    ParityCase = unittest.TestCase


@unittest.skipUnless(os.environ.get("BLACKLODGE_TEST_ADMIN_URL"), "requires dedicated PostgreSQL")
class AdminTest(ParityCase):
    def setUp(self):
        self.sign_in = []  # what the sign-in service was asked to do
        self.sign_in_works = True
        super().setUp()
        self.addCleanup(self.admin, "DELETE FROM blocked_accounts")
        self.addCleanup(self.admin, "DELETE FROM account_changes")

    def identity(self, request: Request):
        user = request.headers.get("X-Test-User")
        if not user:
            raise HTTPException(401)
        return Identity(id=user, name=user, accounts_admin=user == "boss")

    def accounts(self, request, change=None):
        if change:
            if self.sign_in_works != "loses the answer" and not self.sign_in_works:
                raise HTTPException(503, "Sign-in service unavailable")
            self.sign_in.append(change)
            if self.sign_in_works == "loses the answer":
                raise HTTPException(503, "Sign-in service unavailable")
        return [
            {"id": "mate", "name": "Mate", "last_login_at": 1000, "passkeys": 1, "sessions": 2, "blocked": False},
            {
                "id": "newcomer",
                "name": "Newcomer",
                "last_login_at": 2000,
                "passkeys": 0,
                "sessions": 1,
                "blocked": False,
            },
        ]

    def boss(self, method, path="", body=None, **options):
        return self.call(method, path, body, user="boss", base=ADMIN, **options)

    def create(self, key, user="newcomer", name="New team", status=201, request=None):
        headers = {"Idempotency-Key": request} if request else {}
        team = self.call("POST", "", {"name": name, "key": key}, user=user, base=API, status=status, headers=headers)
        if status == 201:
            self.addCleanup(self.admin, "DELETE FROM workspaces WHERE id = %s", team["id"])
        return team

    def test_key_creates_one_team(self):
        issued = self.boss("POST", "/keys", {"note": "For Ann", "days": 7}, status=201)
        self.assertRegex(issued["key"], r"^BLACKLODGE(-[A-Z2-9]{5}){4}$")
        self.assertEqual(self.boss("GET")["keys"][0]["state"], "active")
        self.assertNotIn(issued["key"], str(self.boss("GET")))
        self.assertEqual(self.admin("SELECT count(*) FROM team_keys WHERE digest = %s", issued["key"]), [(0,)])

        # A mistake in the key creates nothing and leaves the right key valid.
        before = self.admin("SELECT count(*) FROM workspaces")
        self.create(new_key(), status=400)
        self.call("POST", "", {"name": "No key"}, base=API, status=422)
        self.assertEqual(self.admin("SELECT count(*) FROM workspaces"), before)

        team = self.create(" " + issued["key"].lower().replace("-", " "))
        self.assertEqual((team["role"], team["closed"]), ("owner", False))
        self.create(issued["key"], status=400)
        key = self.boss("GET")["keys"][0]
        self.assertEqual(
            (key["state"], key["used_by"], key["team_name"], key["workspace_id"], key["note"]),
            ("used", "newcomer", "New team", team["id"], "For Ann"),
        )
        self.boss("POST", f"/keys/{key['id']}/revoke", status=409)

    def test_spaces_and_the_prefix_do_not_matter(self):
        key = new_key()
        for same in (key.lower(), key.replace("-", ""), key.removeprefix("BLACKLODGE-"), f"\n {key} "):
            self.assertEqual(key_digest(same), key_digest(key))
        self.assertNotEqual(key_digest(new_key()), key_digest(key))

    def test_expired_and_revoked_keys(self):
        self.create(team_key("-1 minute"), status=400)
        issued = self.boss("POST", "/keys", {"days": None}, status=201)
        self.assertIsNone(issued["expires_at"])
        for _ in range(2):
            self.boss("POST", f"/keys/{issued['id']}/revoke", status=204)
        self.create(issued["key"], status=400)
        self.boss("POST", f"/keys/{uuid.uuid4()}/revoke", status=404)
        states = {key["id"]: key["state"] for key in self.boss("GET")["keys"]}
        self.assertEqual(states[issued["id"]], "revoked")
        self.assertIn("expired", states.values())

    def test_two_people_cannot_spend_one_key(self):
        key = team_key()

        def attempt(user):
            response = self.client.post(API, json={"name": "Race", "key": key}, headers={"X-Test-User": user})
            if response.status_code == 201:
                self.addCleanup(self.admin, "DELETE FROM workspaces WHERE id = %s", response.json()["id"])
            return response.status_code

        with ThreadPoolExecutor(max_workers=4) as workers:
            outcomes = list(workers.map(attempt, ("a", "b", "c", "d")))
        self.assertEqual(sorted(outcomes), [201, 400, 400, 400])

    def test_repeated_request_returns_the_same_team(self):
        key, request = team_key(), str(uuid.uuid4())
        self.create(new_key(), request=request, status=400)  # a mistyped key does not spoil the request
        first = self.create(key, request=request)
        self.assertEqual(self.create(key, request=request)["id"], first["id"])

    def test_only_the_administrator_gets_in(self):
        calls = [
            ("GET", "", None),
            ("POST", "/keys", {}),
            ("POST", f"/keys/{uuid.uuid4()}/revoke", {}),
            ("POST", "/accounts/mate", {"action": "block"}),
            ("POST", f"/teams/{self.team}", {"action": "close"}),
            ("DELETE", f"/teams/{self.team}", {"name": "Parity"}),
        ]
        for method, path, body in calls:
            self.call(method, path, body, user="demo", base=ADMIN, status=403)
            self.client.headers.pop("X-Test-User", None)
            self.assertEqual(self.client.request(method, ADMIN + path, json=body).status_code, 401)
        self.assertEqual(self.sign_in, [])
        # The database refuses too, when the API forgets to say who is asking.
        import psycopg

        with psycopg.connect(os.environ["BLACKLODGE_DATABASE_URL"]) as db:
            db.execute("SELECT set_config('blacklodge.user_id', 'demo', true)")
            for table in ("team_keys", "blocked_accounts"):
                with self.assertRaises(psycopg.errors.InsufficientPrivilege), db.transaction():
                    db.execute(f"SELECT * FROM {table}")
            with self.assertRaises(psycopg.errors.InsufficientPrivilege), db.transaction():
                db.execute("SELECT * FROM site_teams()")

    def test_closed_team_opens_again_unchanged(self):
        token = self.call("POST", "/mcp-grants", {"label": "Agent"}, status=201)["token"]
        invite = self.call("POST", "/invites", {}, status=201)["token"]
        meeting = self.meeting()
        rpc = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}

        def agent():
            return self.client.post(
                f"{API}/{self.team}/mcp", json=rpc, headers={"Authorization": "Bearer " + token}
            ).status_code

        self.assertEqual(agent(), 200)
        self.boss("POST", f"/teams/{self.team}", {"action": "close"}, status=204)
        for method, path, body in (
            ("GET", "/tasks", None),
            ("GET", "/members", None),
            ("GET", "/library", None),
            ("GET", "/notion", None),
            ("POST", "/enter", {}),
            ("POST", "/invites", {}),
            ("PATCH", f"/meetings/{meeting}", {"expected_at": 1, "scheduled_at": 2}),
        ):
            answer = self.call(method, path, body, status=403)
            self.assertIn("closed", answer["detail"])
        self.assertEqual(agent(), 403)
        self.call("GET", "/tasks", user="visual-only", status=404)  # an outsider learns nothing
        accept = {"token": invite}
        self.call("POST", "/invitations/accept", accept, user="newcomer", base="/api/v2", status=403)
        listed = {team["id"]: team["closed"] for team in self.call("GET", "", base=API)}
        self.assertTrue(listed[self.team])

        self.boss("POST", f"/teams/{self.team}", {"action": "open"}, status=204)
        self.assertEqual(self.call("GET", "/meetings")[0]["id"], meeting)
        self.assertEqual(agent(), 200)
        self.call("POST", "/invitations/accept", accept, user="newcomer", base="/api/v2")
        actions = [(event["action"], event["actor"]) for event in self.call("GET", "/events")]
        self.assertIn(("closed team", "Site administrator"), actions)
        self.assertIn(("opened team", "Site administrator"), actions)

    def test_owner_is_replaced(self):
        for member in ("suspended", "stranger", None):
            self.boss("POST", f"/teams/{self.team}", {"action": "transfer", "member": member}, status=400)
        self.boss("POST", f"/teams/{self.team}", {"action": "transfer", "member": "mate"}, status=204)
        roles = {person["user_id"]: person["role"] for person in self.call("GET", "/members", user="mate")}
        self.assertEqual((roles["mate"], roles["demo"]), ("owner", "admin"))
        self.boss("POST", f"/teams/{uuid.uuid4()}", {"action": "close"}, status=404)

    def test_deleting_needs_a_closed_team_and_its_name(self):
        with tempfile.TemporaryDirectory() as storage, patch.dict(os.environ, BLACKLODGE_FILE_ROOT=storage):
            pdf = b"%PDF-1.4\n" + b"x" * 100 + b"\n%%EOF"
            paper = self.call(
                "POST",
                f"/library/pdf?request_id={uuid.uuid4()}&filename=a.pdf",
                status=201,
                content=pdf,
                headers={"Content-Type": "application/pdf"},
            )
            self.assertTrue(paper["id"])
            self.meeting()
            other = Path(storage) / str(uuid.uuid4())
            other.mkdir()
            self.assertTrue(any((Path(storage) / self.team).iterdir()))
            path = f"/teams/{self.team}"
            self.boss("DELETE", path, {"name": "Parity"}, status=409)
            self.boss("POST", path, {"action": "close"}, status=204)
            self.boss("DELETE", path, {"name": "parity"}, status=400)
            self.assertTrue((Path(storage) / self.team).exists())
            self.boss("DELETE", path, {"name": "Parity"}, status=204)
            self.assertFalse((Path(storage) / self.team).exists())
            self.assertTrue(other.exists())
        self.assertNotIn(self.team, [team["id"] for team in self.boss("GET")["teams"]])
        for table in ("library_papers", "library_files", "meetings", "memberships", "team_audit", "background_jobs"):
            self.assertEqual(self.admin(f"SELECT count(*) FROM {table} WHERE workspace_id = %s", self.team), [(0,)])

    def test_files_of_a_deleted_team_go_later_when_they_cannot_go_at_once(self):
        from nextstack import notion_shelf
        from nextstack.admin import clean_removed
        from nextstack.notion import Copy

        with tempfile.TemporaryDirectory() as storage, patch.dict(os.environ, BLACKLODGE_FILE_ROOT=storage):
            folder, stranger = Path(storage) / self.team, Path(storage) / str(uuid.uuid4())
            for place in (folder, stranger):
                place.mkdir()
                (place / "a.pdf").write_bytes(b"x")
            self.boss("POST", f"/teams/{self.team}", {"action": "close"}, status=204)
            with (
                patch("nextstack.admin.shutil.rmtree", side_effect=OSError("disk")),
                self.assertLogs("nextstack.admin", "ERROR"),
            ):
                self.boss("DELETE", f"/teams/{self.team}", {"name": "Parity"}, status=204)
            self.assertTrue(folder.exists())
            clean_removed(self.client.app)  # the next look, also after a restart
            self.assertFalse(folder.exists())
            # A copy of a Notion page that was being read meanwhile is not written any more.
            store, copy = self.client.app.state.notion, Copy()
            copy.data, copy.mark = {"blocks": []}, "token"
            store.keep(uuid.UUID(self.team), uuid.uuid4(), copy)
            self.assertFalse(folder.exists())
            notion_shelf.save(self.team, "late", "token", {})  # and what still comes goes with the next look
            self.assertTrue(folder.exists())
            clean_removed(self.client.app)
            self.assertEqual([path.name for path in Path(storage).iterdir()], [stranger.name])

    def test_overview_joins_accounts_and_teams(self):
        found = self.boss("GET")
        team = next(team for team in found["teams"] if team["id"] == self.team)
        self.assertEqual(
            [(person["id"], person["active"]) for person in team["members"]],
            [("demo", True), ("mate", True), ("suspended", False)],
        )
        accounts = {account["id"]: account for account in found["accounts"]}
        self.assertEqual((accounts["mate"]["sessions"], accounts["mate"]["teams"][0]["name"]), (2, "Parity"))
        self.assertEqual((accounts["newcomer"]["teams"], accounts["suspended"]["teams"]), ([], []))
        self.assertIsNone(accounts["demo"]["last_login_at"])

    def test_blocked_account(self):
        token = self.call("POST", "/mcp-grants", {"label": "Agent"}, user="mate", status=201)["token"]

        def agent():
            return self.client.post(
                f"{API}/{self.team}/mcp",
                json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                headers={"Authorization": "Bearer " + token},
            ).status_code

        self.boss("POST", "/accounts/boss", {"action": "block"}, status=409)
        self.boss("POST", "/accounts/mate", {"action": "block"}, status=204)
        for base, path in (("/api/v2", "/me"), (API, ""), (None, "/tasks")):
            self.call("GET", path, user="mate", base=base, status=403)
        self.create(team_key(), user="mate", status=403)
        self.assertEqual(agent(), 403)
        self.assertTrue(next(a for a in self.boss("GET")["accounts"] if a["id"] == "mate")["blocked"])
        self.call("GET", "/tasks")
        self.boss("POST", "/accounts/mate", {"action": "unblock"}, status=204)
        self.boss("POST", "/accounts/mate", {"action": "sign_out"}, status=204)
        self.call("GET", "/tasks", user="mate")
        self.assertEqual(agent(), 200)
        self.assertEqual([change["action"] for change in self.sign_in], ["block", "unblock", "sign_out"])

    def test_a_block_holds_when_the_sign_in_service_does_not_confirm_it(self):
        token = self.call("POST", "/mcp-grants", {"label": "Agent"}, user="mate", status=201)["token"]
        mate = lambda: next(account for account in self.boss("GET")["accounts"] if account["id"] == "mate")
        for state in (False, "loses the answer"):  # silent, and one that did it but was not heard
            self.sign_in_works = state
            self.assertEqual(self.boss("POST", "/accounts/mate", {"action": "block"}, status=202), {"waiting": True})
            self.call("GET", "/tasks", user="mate", status=403)
            self.assertEqual(
                self.client.post(
                    f"{API}/{self.team}/mcp",
                    json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                    headers={"Authorization": "Bearer " + token},
                ).status_code,
                403,
            )
            self.assertEqual((mate()["blocked"], mate()["waiting"]), (True, True))
        # The last decision is the one that is brought again, also after a restart: it lies in the database.
        self.boss("POST", "/accounts/mate", {"action": "unblock"}, status=202)
        self.assertEqual((mate()["blocked"], mate()["waiting"]), (False, True))
        self.call("GET", "/tasks", user="mate")
        self.sign_in, self.sign_in_works = [], True
        self.assertEqual((mate()["blocked"], mate()["waiting"]), (False, False))
        mate()
        self.assertEqual(self.sign_in, [{"id": "mate", "action": "unblock"}])  # once, then it is settled
        self.sign_in_works = False
        self.boss(
            "POST", "/accounts/mate", {"action": "sign_out"}, status=503
        )  # nothing to keep: the answer says that it failed

    def limit(self, people=8, size=10**9, status=204):
        self.boss("PUT", f"/teams/{self.team}/limits", {"max_people": people, "max_bytes": size}, status=status)

    def link(self, person=None):
        return {"token": self.call("POST", "/invites", {"person": person} if person else {}, status=201)["token"]}

    def join(self, link, user, status=200):
        return self.call("POST", "/invitations/accept", link, user=user, base="/api/v2", status=status)

    def test_limits_come_with_the_key(self):
        issued = self.boss("POST", "/keys", {"max_people": 3, "max_bytes": 5 * 10**8}, status=201)
        key = next(key for key in self.boss("GET")["keys"] if key["id"] == issued["id"])
        self.assertEqual((key["max_people"], key["max_bytes"]), (3, 5 * 10**8))
        team = self.create(issued["key"])["id"]
        limits = self.call("GET", f"/{team}/limits", user="newcomer", base=API)
        self.assertEqual(limits, {"people": 1, "max_people": 3, "bytes": 0, "max_bytes": 5 * 10**8})
        self.assertEqual(self.call("GET", "/limits")["max_people"], 8)
        self.refuse_outsiders("GET", "/limits")
        for body in ({"max_people": 0}, {"max_people": 101}, {"max_bytes": 5}):
            self.boss("POST", "/keys", body, status=422)
        self.call("PUT", f"/teams/{self.team}/limits", {"max_people": 50}, base=ADMIN, status=403)

    def test_full_team_takes_nobody_else(self):
        self.limit(3)  # demo and mate are here, one place is free
        person = str(uuid.uuid4())
        self.call("POST", "/people", {"id": person, "name": "Ann"}, status=201)
        self.call("POST", "/people", {"id": person, "name": "Ann"}, status=201)  # a repeated request
        refused = self.call("POST", "/people", {"id": str(uuid.uuid4()), "name": "Ben"}, status=409)
        self.assertIn("up to 3 people", refused["detail"])
        spare = self.link()
        self.join(spare, "newcomer", status=409)
        self.call("PATCH", "/members/suspended", {"action": "restore"}, status=409)
        # Ann comes with an account and keeps the place she already had.
        self.join(self.link(f"person:{person}"), "ann")
        self.assertEqual(self.call("GET", "/limits")["people"], 3)
        self.call("PATCH", "/members/mate", {"action": "rename", "name": {"name": "Matty"}}, status=204)
        # A lower limit removes nobody.
        self.limit(1)
        self.call("GET", "/tasks", user="mate")
        self.limit(4)
        self.join(spare, "newcomer")  # the refused link was not spent
        self.assertEqual(self.call("GET", "/limits")["people"], 4)

    def test_last_place_goes_to_one_person(self):
        self.limit(3)
        links = {user: self.link() for user in ("a", "b", "c", "d")}

        def attempt(user):
            return self.client.post(
                "/api/v2/invitations/accept", json=links[user], headers={"X-Test-User": user}
            ).status_code

        with ThreadPoolExecutor(max_workers=4) as workers:
            self.assertEqual(sorted(workers.map(attempt, links)), [200, 409, 409, 409])

    def test_files_fit_the_space_of_the_team(self):
        self.limit(size=10**6)
        with tempfile.TemporaryDirectory() as storage, patch.dict(os.environ, BLACKLODGE_FILE_ROOT=storage):

            def add(name, size, status):
                body = b"%PDF-1.4\n" + name.encode() + b"x" * size
                return self.call(
                    "POST",
                    f"/library/pdf?request_id={uuid.uuid4()}&filename={name}.pdf",
                    status=status,
                    content=body,
                    headers={"Content-Type": "application/pdf"},
                )

            first = add("one", 600_000, 201)
            self.assertIn("up to 1 MB", add("two", 600_000, 413)["detail"])
            self.assertEqual([paper["id"] for paper in self.call("GET", "/library")["papers"]], [first["id"]])
            self.assertEqual(len(list((Path(storage) / self.team).iterdir())), 1)  # nothing is left of the refused one
            add("three", 300_000, 201)
            self.assertEqual(
                self.call("GET", "/limits")["bytes"],
                sum(path.stat().st_size for path in (Path(storage) / self.team).iterdir()),
            )
            self.limit(size=2 * 10**6)
            add("two", 600_000, 201)

    def test_a_replaced_file_gives_its_place_back(self):
        import psycopg

        self.limit(size=10**6)
        with tempfile.TemporaryDirectory() as storage, patch.dict(os.environ, BLACKLODGE_FILE_ROOT=storage):
            pdf = {"headers": {"Content-Type": "application/pdf"}}
            body = lambda mark, size: b"%PDF-1.4\n" + mark + b"x" * size
            paper = self.call(
                "POST",
                f"/library/pdf?request_id={uuid.uuid4()}&filename=a.pdf",
                status=201,
                content=body(b"a", 600_000),
                **pdf,
            )["id"]
            used = lambda: self.call("GET", "/limits")["bytes"]

            def replace(mark, size, status=200):
                return self.call(
                    "PUT", f"/library/{paper}/pdf?replace=true", status=status, content=body(mark, size), **pdf
                )

            replace(b"b", 450_000)  # both together would not fit, but only one stays
            self.assertEqual(used(), 450_010)
            replace(b"b", 450_000)  # the same file once more
            replace(b"c", 1_100_000, 413)
            self.assertEqual(
                self.client.get(f"{API}/{self.team}/library/{paper}/pdf", headers={"X-Test-User": "demo"}).content,
                body(b"b", 450_000),
            )
            with ThreadPoolExecutor(max_workers=2) as workers:
                list(workers.map(lambda mark: replace(mark, 500_000), (b"d", b"e")))
            self.assertEqual(used(), 500_010)
            # A team over a lowered limit may still take a smaller file in place of a larger one, and nothing more.
            with psycopg.connect(os.environ["BLACKLODGE_TEST_ADMIN_URL"]) as db:
                db.execute("UPDATE workspaces SET max_bytes = 100000 WHERE id = %s", (self.team,))
            replace(b"f", 300_000)
            replace(b"g", 310_000, 413)
            self.assertEqual(used(), 300_010)
            # Versions of a presentation all stay, so all of them count.
            self.limit(size=10**6)

            def show(path, size, meta, status):
                return self.call(
                    "POST" if path.endswith("viz") else "PUT",
                    path,
                    status=status,
                    content=b"<html>" + b"y" * size,
                    headers={"Content-Type": "text/html", "X-Visualization-Metadata": quote(json.dumps(meta))},
                )

            viz = show(f"/library/{paper}/viz", 300_000, {"request_id": str(uuid.uuid4()), "title": "Method"}, 201)[
                "id"
            ]
            show(f"/library/{paper}/viz/{viz}", 350_000, {"revision": 1}, 200)
            show(f"/library/{paper}/viz/{viz}", 360_000, {"revision": 2}, 413)
            self.assertEqual(used(), 300_010 + 300_006 + 350_006)


if __name__ == "__main__":
    unittest.main()
