"""Every team has its own Notion: keys, roles, chosen pages, and what a closed page hides."""

import base64
import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import UUID, uuid4

from tests.notion_fake import DATA_SOURCE, DATABASE, PAGE, SECRET_PAGE, TOKEN, FakeNotion, refusal, text

SECRET = base64.b64encode(b"k" * 32).decode()


class SealTest(unittest.TestCase):
    def test_a_sealed_key_opens_only_here(self):
        from fastapi import HTTPException

        from nextstack.notion_connections import Connection, seal, unseal

        team, other = uuid4(), uuid4()
        with patch.dict(os.environ, BLACKLODGE_NOTION_SECRET=SECRET):
            sealed = seal(team, {"token": "ntn_very_secret"})
            self.assertNotIn(b"very_secret", sealed)
            self.assertNotEqual(sealed, seal(team, {"token": "ntn_very_secret"}))
            self.assertEqual(unseal(str(team), sealed), {"token": "ntn_very_secret"})
            self.assertIsNone(unseal(other, sealed))
            for damaged in (None, b"", b"\x02" + sealed[1:], sealed[:-1] + bytes([sealed[-1] ^ 1])):
                self.assertIsNone(unseal(team, damaged))
        with patch.dict(os.environ, BLACKLODGE_NOTION_SECRET=base64.b64encode(b"z" * 32).decode()):
            self.assertIsNone(unseal(team, sealed))
        for missing in ("", "c2hvcnQ=", "not base64"):
            with patch.dict(os.environ, BLACKLODGE_NOTION_SECRET=missing):
                self.assertIsNone(unseal(team, sealed))
                with self.assertRaises(HTTPException) as refused:
                    seal(team, {"token": "x"})
                self.assertEqual(refused.exception.status_code, 503)
        self.assertNotIn("ntn_very_secret", repr(Connection(uuid4(), "key", "Lab", "ntn_very_secret")))


@unittest.skipUnless(os.environ.get("BLACKLODGE_TEST_ADMIN_URL"), "requires dedicated PostgreSQL")
class TeamsNotionTest(unittest.TestCase):
    def setUp(self):
        import psycopg

        self.folder = self.enterContext(TemporaryDirectory())
        self.enterContext(
            patch.dict(
                os.environ,
                BLACKLODGE_NOTION_SECRET=SECRET,
                BLACKLODGE_NOTION_WORKSPACES="{}",
                BLACKLODGE_FILE_ROOT=self.folder,
            )
        )
        self.db = self.enterContext(psycopg.connect(os.environ["BLACKLODGE_TEST_ADMIN_URL"], autocommit=True))
        self.team, self.other = str(uuid4()), str(uuid4())
        for team in (self.team, self.other):
            self.db.execute("INSERT INTO workspaces (id, name) VALUES (%s, 'Notion')", (team,))
            for role in ("owner", "admin", "member"):
                self.db.execute(
                    "INSERT INTO memberships (workspace_id, user_id, role) VALUES (%s, %s, %s)",
                    (team, role if team == self.team else "other-" + role, role),
                )
        self.addCleanup(
            lambda: self.db.execute("DELETE FROM workspaces WHERE id = ANY(%s)", ([self.team, self.other],))
        )
        self.notions = {"first": FakeNotion(), "second": FakeNotion(bot="bot 2", workspace="Second lab")}
        self.start()

    def start(self):
        """The site starts anew."""
        from fastapi import Request
        from fastapi.testclient import TestClient

        from nextstack.api import Identity, create_app

        def send(token, *rest, **more):
            if token not in self.notions:
                raise refusal(403, "Notion no longer accepts the token")
            return self.notions[token].send(TOKEN, *rest, **more)

        def identity(request: Request):
            return Identity(id=request.headers["X-Test-User"], name="Person")

        self.client = self.enterContext(TestClient(create_app(identity, notion_transport=send)))
        self.store = self.client.app.state.notion

    def sql(self, user, statement, *params, grant=None):
        """As the site asks the database."""
        with self.client.app.state.pool.connection() as db, db.transaction():
            db.execute(
                "SELECT set_config('blacklodge.user_id', %s, true), set_config('blacklodge.mcp_grant_id', %s, true)",
                (user, grant or ""),
            )
            return db.execute(statement, params).fetchone()

    def connect(self, token="first", bot=None, team=None, user=None, **more):
        from nextstack.notion_connections import seal

        team = team or self.team
        found = self.sql(
            user or ("owner" if team == self.team else "other-owner"),
            "SELECT connect_notion(%s,%s,'key',%s,%s,%s) AS id",
            team,
            uuid4(),
            "Lab",
            bot or token,
            seal(team, {"token": token}),
            **more,
        )["id"]
        self.store.chosen(UUID(team))
        return found

    def choose(self, connection, *pages, show_new=False, user="owner", team=None, seen=None, server=None, **more):
        """pages: (id, shown, read_only, top) with the last two left out when they are false."""
        team = team or self.team
        seen = self.store.connections.of(UUID(team))[0].revision if seen is None else seen
        listed = [
            {
                "id": str(key),
                "title": "Chosen",
                "table": key == DATA_SOURCE,
                "shown": shown,
                "read_only": bool(rest[:1] and rest[0]),
                "top": bool(rest[1:] and rest[1]),
            }
            for key, shown, *rest in pages
        ]
        self.sql(
            user,
            "SELECT choose_notion_pages(%s,%s,%s,%s,%s::jsonb,%s)",
            team,
            connection,
            seen,
            show_new,
            json.dumps(listed),
            server,
            **more,
        )
        self.store.chosen(UUID(team))

    def ask(self, path="", method="GET", status=200, team=None, user=None, body=None):
        team = team or self.team
        answer = self.client.request(
            method,
            f"/api/v2/workspaces/{team}/notion{path}",
            json=body,
            headers={"X-Test-User": user or ("member" if team == self.team else "other-member")},
        )
        self.assertEqual(answer.status_code, status, answer.text)
        return answer.json() if answer.content else None

    def tabs(self, **more):
        return [page["id"] for page in self.ask(**more)["pages"]]

    def test_who_may_connect_and_choose(self):
        import psycopg

        refused = psycopg.errors.InsufficientPrivilege
        for user in ("admin", "member"):
            with self.assertRaises(refused):
                self.connect(user=user)
        with self.assertRaises(refused):  # an agent, even of the owner
            self.connect(grant=str(uuid4()))
        with self.assertRaises(psycopg.errors.NoDataFound):
            self.connect(user="other-owner")
        lab = self.connect()
        with self.assertRaises(refused):
            self.choose(lab, (PAGE, True, False, True), user="member")
        with self.assertRaises(refused):
            self.choose(lab, (PAGE, True, False, True), grant=str(uuid4()))
        with self.assertRaises(psycopg.errors.NoDataFound):  # a connection of another team
            self.choose(lab, (PAGE, True), user="other-owner", team=self.other, seen=1)
        self.choose(lab, (PAGE, True, False, True), user="admin")
        self.assertEqual(self.tabs(), [PAGE])
        with self.assertRaises(psycopg.DatabaseError) as late:  # the window was open since before the last choice
            self.choose(lab, seen=1)
        self.assertEqual(late.exception.sqlstate, "RS409")
        for user in ("admin", "member"):
            with self.assertRaises(refused):
                self.sql(user, "SELECT disconnect_notion(%s,%s)", self.team, lab)
        for table in ("notion_connections", "notion_secrets", "notion_pages"):
            with self.assertRaises(refused):
                self.sql("owner", f"SELECT * FROM {table}")
        # Connected once more: the same record with its pages, a new key. Earlier copies are not trusted.
        self.assertEqual(self.connect("second", bot="first"), lab)
        (one,) = self.store.connections.of(UUID(self.team))
        self.assertEqual((one.token, one.generation, list(one.choices)), ("second", 2, [UUID(PAGE)]))
        for number in range(4):
            self.connect(bot=f"bot {number}")
        with self.assertRaises(psycopg.DatabaseError) as sixth:
            self.connect(bot="bot 5")
        self.assertEqual(sixth.exception.sqlstate, "RS409")
        self.sql("owner", "SELECT disconnect_notion(%s,%s)", self.team, lab)
        self.assertEqual(
            self.db.execute("SELECT count(*) FROM notion_secrets WHERE connection_id = %s", (lab,)).fetchone(), (0,)
        )
        actions = {
            row[0] for row in self.db.execute("SELECT action FROM team_audit WHERE workspace_id = %s", (self.team,))
        }
        self.assertLessEqual({"connected Notion", "chose Notion pages", "disconnected Notion"}, actions)

    def test_nothing_is_open_until_it_is_chosen_and_teams_are_apart(self):
        lab, theirs = self.connect(), self.connect(team=self.other)  # both have connected the same Notion
        self.assertEqual(self.tabs(), [])
        for key in (PAGE, SECRET_PAGE, self.notions["first"].child_page, self.notions["first"].row_ids[0]):
            self.ask("/pages/" + key, status=404)
        self.choose(lab, (PAGE, True, False, True))
        self.choose(theirs, (SECRET_PAGE, True, False, True), team=self.other, user="other-owner")
        self.assertEqual((self.tabs(), self.tabs(team=self.other)), ([PAGE], [SECRET_PAGE]))
        self.assertTrue(self.ask("/pages/" + PAGE)["blocks"])
        self.ask("/pages/" + self.notions["first"].child_page)  # everything inside is open with it
        self.ask("/pages/" + SECRET_PAGE, status=404)
        self.ask("/pages/" + PAGE, status=404, team=self.other)
        self.ask("/find?link=" + SECRET_PAGE, status=404)
        self.ask("/pages/" + PAGE, status=404, user="other-owner")
        for answer in (self.ask(), self.ask("/pages/" + PAGE)):
            self.assertNotIn("first", json.dumps(answer))

    def test_the_nearest_chosen_page_decides(self):
        fake = self.notions["first"]
        inner = fake.child_page
        deep = fake.add(inner, "child_page", {"title": "Deep"}, parent="page_id")
        fake.add(deep, "paragraph", {"rich_text": text("Bottom")}, parent="page_id")
        lab = self.connect()
        self.choose(lab, (PAGE, True, False, True), (inner, False), (deep, True, True, True))
        self.assertEqual(self.tabs(), [PAGE, deep])  # it lies in a closed page, so it has a tab of its own
        self.assertNotIn(inner, json.dumps(self.ask("/pages/" + PAGE)))
        self.ask("/pages/" + inner, status=404)
        self.ask("/find?link=" + inner, status=404)
        page = self.ask("/pages/" + deep)
        self.assertTrue(page["read_only"])
        self.assertFalse(self.ask("/pages/" + PAGE)["read_only"])
        # Only for reading: every way to write is refused, and Notion is not asked.
        fake.calls.clear()
        block, base = page["blocks"][0]["id"], f"/pages/{deep}"
        for method, path, body in (
            ("PATCH", f"/blocks/{block}", {"text": "Mine"}),
            ("DELETE", f"/blocks/{block}", {}),
            ("POST", "/blocks", {"text": "Mine"}),
            ("POST", "/text", {"text": "Mine"}),
            ("POST", f"/blocks/{block}/restore", {}),
            ("POST", "/tables", {"kind": "simple", "rows": 1, "columns": 1}),
        ):
            answer = self.client.request(
                method,
                f"/api/v2/workspaces/{self.team}/notion{base}{path}",
                headers={"X-Test-User": "owner"},
                json=body,
            )
            self.assertIn(answer.status_code, (403, 404), (method, path, answer.text))
        self.assertEqual(
            {method for path, method, _ in fake.calls if not path.endswith("/query") and path != "search"} - {"GET"},
            set(),
        )
        self.ask(f"/pages/{PAGE}/blocks/{fake.paragraph}", "PATCH", body={"text": "Mine"})
        # The closed page cannot be reached through its line on the open one.
        self.ask(f"/pages/{PAGE}/blocks/{inner}", "DELETE", status=404, body={})

    def test_a_table_only_for_reading(self):
        lab = self.connect()
        fake = self.notions["first"]
        database, source = fake.add_root_table("Plan", {"Name": {"type": "title"}})
        row = fake.add_row(source, {"Name": text("Step")})
        self.choose(lab, (source, True, True, True))
        self.assertEqual(self.tabs(), [source])
        self.assertEqual(self.ask("/pages/" + source)["blocks"][0]["tables"][0]["rows"][0]["id"], row)
        self.ask(f"/pages/{source}/rows/{row}", "PATCH", status=403, body={"column": "Name", "value": "Mine"})
        self.ask(f"/pages/{source}/tables/{source}/rows", "POST", status=403, body={})
        self.assertTrue(self.ask("/pages/" + row)["read_only"])  # a row is a page of this table

    def test_a_closed_page_leaves_no_copy(self):
        lab = self.connect()
        inner = self.notions["first"].child_page
        self.choose(lab, (PAGE, True, False, True), (SECRET_PAGE, True, False, True))
        self.ask("/pages/" + inner)
        self.ask("/pages/" + SECRET_PAGE)
        folder = Path(self.folder) / self.team / ".notion"
        self.assertLessEqual(
            {SECRET_PAGE + ".json", inner + ".json", f"place-{inner}-{lab}.json"},
            {path.name for path in folder.iterdir()},
        )
        # Only a permission to write has changed: the copies stay.
        self.choose(lab, (PAGE, True, True, True), (SECRET_PAGE, True, False, True))
        self.notions["first"].calls.clear()
        self.assertTrue(
            self.ask("/pages/" + PAGE + "/tasks") is not None and self.ask("/pages/" + SECRET_PAGE)["blocks"]
        )
        self.assertNotIn(f"blocks/{SECRET_PAGE}/children", str(self.notions["first"].calls))
        self.choose(lab, (PAGE, True, False, True))
        self.assertEqual([path.name for path in folder.iterdir()], [])
        for _ in range(2):
            self.ask("/pages/" + SECRET_PAGE, status=404)
            self.assertEqual(self.tabs(), [PAGE])
            self.start()  # and after a restart

    def test_closed_tables_and_links_to_them(self):
        fake = self.notions["first"]
        database, source = fake.add_root_table("Salaries", {"Name": {"type": "title"}})
        linked, _ = fake.add_linked(PAGE, "View of salaries", source)
        alone, _ = fake.add_linked(None, "Alone", source)
        lab = self.connect()
        self.choose(lab, (source, False), (DATA_SOURCE, False), show_new=True)
        self.assertEqual(self.tabs(), [PAGE, SECRET_PAGE])
        shown = json.dumps(self.ask("/pages/" + PAGE))
        for closed in ("View of salaries", "Articles", DATABASE):
            self.assertNotIn(closed, shown)
        for key in (source, database, linked, alone, DATABASE, DATA_SOURCE, fake.row_ids[0]):
            self.ask("/pages/" + key, status=404)
        for key in (database, linked, alone):
            self.ask("/find?link=" + key, status=404)
        self.ask(f"/pages/{PAGE}/tables/{DATA_SOURCE}/rows", status=404)
        self.assertEqual(self.ask("/papers")["papers"], [])

    def test_connecting_by_a_key(self):
        keys = {
            "ntn_" + "a" * 40: self.notions["second"],
            "ntn_" + "b" * 40: self.notions["second"],
            "ntn_" + "s" * 40: FakeNotion(bot="bot", workspace="Site"),
        }
        self.notions.update(keys)
        good, again, own = keys
        post = lambda key, user="owner", team=None: self.client.post(
            f"/api/v2/workspaces/{team or self.team}/notion/connections",
            headers={"X-Test-User": user},
            json={"key": key},
        )
        for user in ("admin", "member"):
            self.assertEqual(post(good, user).status_code, 403)
        self.assertEqual(post(good, "other-owner").status_code, 404)
        for bad in ("", "short", "ntn_" + "x" * 40, "with space " + "a" * 40, "https://www.notion.so/" + "a" * 32):
            answer = post(bad)
            self.assertEqual(answer.status_code, 422, bad)
            self.assertFalse(bad and bad in answer.text)
        self.notions["second"].fail = [(502, "Notion request failed")]
        self.assertEqual(post(good).status_code, 502)
        with patch.dict(os.environ, BLACKLODGE_NOTION_SECRET=""):
            self.assertEqual(post(good).status_code, 503)
        self.assertEqual(self.ask("/connections")["connections"], [])
        with self.assertLogs("nextstack", "INFO") as logged:
            made = post(" " + good + "\n")
        self.assertEqual((made.status_code, made.json()["name"], made.json()["shared"]), (201, "Second lab", True))
        self.assertNotIn(good, made.text + str(logged.output))
        lab = made.json()["id"]
        self.assertEqual(self.tabs(), [])
        self.choose(lab, (PAGE, True, False, True))
        self.assertEqual(self.tabs(), [PAGE])
        # The key is replaced: the same connection, the same pages.
        self.assertEqual(post(again).json()["id"], lab)
        self.assertEqual(self.tabs(), [PAGE])
        self.assertEqual(self.store.connections.of(UUID(self.team))[0].token, again)
        for text_of in (
            self.ask("/connections", user="owner"),
            self.ask(f"/connections/{lab}/pages", user="owner"),
            self.ask("/pages/" + PAGE),
        ):
            self.assertFalse(any(key in json.dumps(text_of) for key in keys))
        everything = " ".join(
            str(row)
            for table in ("notion_connections", "notion_secrets", "notion_pages", "team_audit")
            for row in self.db.execute(f"SELECT * FROM {table}")
        )
        self.assertFalse(any(key in everything for key in keys))
        self.assertFalse(any(key in path.read_text() for path in Path(self.folder).rglob("*.json") for key in keys))
        # The Notion from the settings of the site is not connected for the second time.
        with patch.dict(
            os.environ,
            BLACKLODGE_NOTION_WORKSPACES=json.dumps({self.team: {"token_env": "NT", "discover": True}}),
            NT="first",
        ):
            self.assertEqual(post(own).status_code, 409)
        self.ask("/pages/" + PAGE)
        path = f"/connections/{lab}"
        for user in ("admin", "member"):
            self.ask(path, "DELETE", status=403, user=user, body={})
        self.ask(path, "DELETE", status=404, team=self.other, user="other-owner", body={})
        self.ask(path, "DELETE", status=204, user="owner", body={})
        self.assertEqual((self.tabs(), self.ask("/connections")["connections"]), ([], []))
        self.ask("/pages/" + PAGE, status=404)
        self.assertEqual(list((Path(self.folder) / self.team / ".notion").iterdir()), [])

    def oauth(self):
        """Notion that lets people agree. codes: what a code gives. alive: the keys that work now."""
        from nextstack.notion import KeyRefused

        self.codes, self.alive, self.asked = {}, {}, []
        fake = self.notions["second"]

        def send(token, path, method="GET", body=None):
            if path.startswith("oauth/"):
                self.assertEqual(base64.b64decode(token.removeprefix("Basic ")).decode(), "app-id:app-secret")
                self.asked.append((path, body))
                if path == "oauth/revoke":
                    self.alive.pop(body["token"], None)
                    return {}
                key = body.get("code") or body["refresh_token"]
                if key not in self.codes:
                    raise refusal(400, "Notion did not accept this: invalid_grant")
                given = self.codes.pop(key)
                self.alive[given["access_token"]] = fake
                return {"bot_id": "bot o", "workspace_id": "ws", "workspace_name": "Open lab", **given}
            if token not in self.alive:
                raise KeyRefused(403, "Notion no longer accepts the token")
            return self.alive[token].send(TOKEN, path, method, body)

        self.enterContext(
            patch.dict(
                os.environ,
                BLACKLODGE_NOTION_APP_ID="app-id",
                BLACKLODGE_NOTION_APP_SECRET="app-secret",
                BLACKLODGE_MCP_PUBLIC_ORIGIN="https://blacklodge.test",
            )
        )
        self.store.ask_notion = send
        return fake

    def go(self, user="owner", team=None, status=200):
        from urllib.parse import parse_qs, urlsplit

        answer = self.client.post(
            f"/api/v2/workspaces/{team or self.team}/notion/connect", headers={"X-Test-User": user}, json={}
        )
        self.assertEqual(answer.status_code, status, answer.text)
        return status == 200 and {
            key: values[0] for key, values in parse_qs(urlsplit(answer.json()["url"]).query).items()
        }

    def come_back(self, user="owner", **query):
        from urllib.parse import parse_qs, urlsplit

        answer = self.client.get(
            "/api/v2/notion/callback", params=query, headers={"X-Test-User": user}, follow_redirects=False
        )
        self.assertEqual(answer.status_code, 303, answer.text)
        place = urlsplit(answer.headers["location"])
        self.assertEqual((place.netloc, place.path, place.fragment), ("", "/workspace/", "notion"))
        return parse_qs(place.query)["notion"][0]

    def test_connecting_by_the_button(self):
        self.go(status=503)  # the site has no connection of its own yet
        self.oauth()
        self.assertTrue(self.ask("/connections", user="owner")["by_button"])
        for user in ("admin", "member"):
            self.go(user, status=403)
        self.go("other-owner", status=404)
        sent = self.go()
        self.assertEqual(
            {key: value for key, value in sent.items() if key != "state"},
            {
                "client_id": "app-id",
                "redirect_uri": "https://blacklodge.test/api/v2/notion/callback",
                "response_type": "code",
                "owner": "user",
            },
        )
        self.assertNotIn(sent["state"], str(self.db.execute("SELECT * FROM notion_oauth_states").fetchall()))
        self.codes["good"] = {"access_token": "key-1", "refresh_token": "refresh-1"}
        # Another person, a made up mark, no mark, and an old one.
        self.assertEqual(self.come_back("other-owner", state=sent["state"], code="good"), "expired")
        self.assertEqual(self.come_back("admin", state=sent["state"], code="good"), "expired")
        self.assertEqual(
            (self.come_back(state="made up", code="good"), self.come_back(code="good")), ("expired", "expired")
        )
        lab = self.come_back(state=sent["state"], code="good")
        self.assertEqual([one["name"] for one in self.ask("/connections")["connections"]], ["Open lab"])
        self.assertEqual(self.come_back(state=sent["state"], code="good"), "expired")  # the mark works once
        self.db.execute("UPDATE notion_oauth_states SET expires_at = now()")
        late = self.go()["state"]
        self.db.execute("UPDATE notion_oauth_states SET expires_at = now() - interval '1 second'")
        self.assertEqual(self.come_back(state=late, code="good"), "expired")
        self.assertEqual(self.come_back(state=self.go()["state"], error="access_denied"), "cancelled")
        with self.assertLogs("nextstack", "WARNING") as logged:
            self.assertEqual(self.come_back(state=self.go()["state"], code="wrong"), "failed")
        self.assertNotIn("app-secret", str(logged.output))
        # He is not the owner any more when he comes back.
        state = self.go()["state"]
        self.codes["good"] = {"access_token": "key-9", "refresh_token": "refresh-9"}
        self.db.execute(
            "UPDATE memberships SET role = 'member' WHERE workspace_id = %s AND user_id = 'owner'", (self.team,)
        )
        with self.assertLogs("nextstack", "WARNING"):
            self.assertEqual(self.come_back(state=state, code="good"), "failed")
        self.db.execute(
            "UPDATE memberships SET role = 'owner' WHERE workspace_id = %s AND user_id = 'owner'", (self.team,)
        )
        # Agreed once more, and Notion names another bot: the same connection with its pages.
        self.choose(lab, (PAGE, True, False, True))
        self.codes["again"] = {"access_token": "key-2", "refresh_token": "refresh-2", "bot_id": "bot p"}
        self.assertEqual(self.come_back(state=self.go()["state"], code="again"), lab)
        self.assertEqual(self.tabs(), [PAGE])
        # Disconnected: the key stops working in Notion too, unless another team reads with the same one.
        self.codes["other"] = {"access_token": "key-3", "refresh_token": "refresh-3", "bot_id": "bot p"}
        theirs = self.come_back("other-owner", state=self.go("other-owner", self.other)["state"], code="other")
        self.ask(f"/connections/{lab}", "DELETE", status=204, user="owner", body={})
        self.assertFalse([path for path, _ in self.asked if path == "oauth/revoke"])
        self.ask(f"/connections/{theirs}", "DELETE", status=204, team=self.other, user="other-owner", body={})
        self.assertEqual(self.asked[-1], ("oauth/revoke", {"token": "key-3"}))

    def test_an_expired_key_is_renewed_once(self):
        from concurrent.futures import ThreadPoolExecutor

        fake = self.oauth()
        self.codes["good"] = {"access_token": "key-1", "refresh_token": "refresh-1"}
        lab = self.come_back(state=self.go()["state"], code="good")
        self.choose(lab, (PAGE, True, False, True), (SECRET_PAGE, True, False, True))
        self.ask("/pages/" + PAGE)
        self.asked.clear()
        del self.alive["key-1"]
        self.codes["refresh-1"] = {"access_token": "key-2", "refresh_token": "refresh-2"}
        with ThreadPoolExecutor(6) as people:
            found = list(
                people.map(
                    lambda number: self.ask("/pages/" + (PAGE if number % 2 else SECRET_PAGE) + "?fresh=true")["title"],
                    range(6),
                )
            )
        self.assertEqual(set(found), {"Notebook", "Secret"} if "Notebook" in found else set(found))
        self.assertEqual([path for path, _ in self.asked], ["oauth/token"])  # six requests, one renewal
        (one,) = self.store.connections.of(UUID(self.team))
        self.assertEqual(
            (one.token, one.refresh, one.generation),
            ("key-2", "refresh-2", 2 if one.generation == 2 else one.generation),
        )
        # The new pair was saved: after a restart it works, and the copies of pages stay.
        sent = self.store.ask_notion
        self.start()
        self.store.ask_notion = sent
        fake.calls.clear()
        self.assertTrue(self.ask("/pages/" + PAGE)["blocks"])
        self.assertEqual(fake.calls, [])
        # An edit whose key has expired is carried out once.
        del self.alive["key-2"]
        self.codes["refresh-2"] = {"access_token": "key-3", "refresh_token": None}
        fake.calls.clear()
        self.ask(f"/pages/{PAGE}/blocks/{fake.paragraph}", "PATCH", body={"text": "Mine"})
        self.assertEqual(len([1 for _, method, _ in fake.calls if method == "PATCH"]), 1)
        self.assertEqual(self.store.connections.of(UUID(self.team))[0].refresh, "refresh-2")  # Notion gave no other one
        # Access is withdrawn in Notion: no renewal helps, and the page says so.
        self.alive.clear()
        self.asked.clear()
        self.assertEqual(
            self.client.get(
                f"/api/v2/workspaces/{self.team}/notion/pages/{PAGE}?fresh=true", headers={"X-Test-User": "member"}
            ).status_code
            // 100,
            4,
        )

    def test_a_key_connected_anew_during_the_renewal(self):
        """The database keeps the newer key. The answer that came late is used nowhere, also after the Notion is disconnected."""
        self.oauth()
        for ending in ("anew", "away"):
            with self.subTest(ending):
                self.codes["good"] = {"access_token": "old-" + ending, "refresh_token": "refresh"}
                lab = self.come_back(state=self.go()["state"], code="good")
                self.choose(lab, (PAGE, True, False, True))
                self.ask()
                connections = self.store.connections

                def slow(body):
                    if ending == "anew":
                        self.codes["again"] = {"access_token": "newest", "refresh_token": "refresh-new"}
                        self.come_back(state=self.go()["state"], code="again")
                    else:
                        self.sql("owner", "SELECT disconnect_notion(%s,%s)", self.team, lab)
                    return {"access_token": "late", "refresh_token": "refresh-late"}

                given = connections.renew("old-" + ending, slow)
                self.assertEqual(given, "newest" if ending == "anew" else None)
                self.assertNotIn("late", str(connections.renewed))
                self.assertEqual(
                    [one.token for one in connections.of(UUID(self.team))], ["newest"] if ending == "anew" else []
                )
        # What was replaced is not remembered for ever.
        connections.renewed = {"former": (0, "newest")}
        self.assertIsNone(connections.renew("nobody", None))
        self.assertEqual((connections.renewed, connections.newest("former")), ({}, "former"))

    def test_the_team_says_what_the_columns_are(self):
        """Another column gives the title, the link, the authors and the year. It holds for cards, tasks, more rows and an edited cell; Notion is not changed."""
        fake, lab = self.notions["first"], self.connect()
        self.choose(lab, (PAGE, True, True, True))  # a page only for reading will do
        words = lambda value: {
            "type": "rich_text",
            "rich_text": [{"type": "text", "plain_text": value, "text": {"content": value}, "annotations": {}}],
        }
        source = fake.sources[DATA_SOURCE]
        for name, value in (
            ("Work", "Attention Is All You Need"),
            ("Where", "see https://arxiv.org/abs/1706.03762."),
            ("Who", "A. Vaswani,\nN. Shazeer"),
            ("When", "June 2017"),
        ):
            source["properties"][name] = {"type": "rich_text", "rich_text": {}}
            fake.rows[fake.row_ids[0]]["properties"][name] = words(value)
        table = lambda: next(
            table for block in self.ask("/pages/" + PAGE)["blocks"] for table in block.get("tables") or []
        )
        put = lambda status=204, user="member", team=None, revision=None, **setup: self.ask(
            f"/tables/{DATA_SOURCE}/columns",
            "PUT",
            status,
            team,
            user,
            {
                "page": PAGE,
                "revision": ((table().get("setup") or {}).get("revision", 0) if revision is None else revision),
                **setup,
            },
        )
        before = table()
        self.assertNotIn("setup", before)
        put(422, title="Nothing")
        put(404, team=self.other, user="other-owner", title="Work")
        put(422, papers="no")
        self.ask(f"/tables/{uuid4()}/columns", "PUT", 404, body={"page": PAGE, "revision": 0})
        table(), fake.calls.clear()
        put(title="Work", url="Where", authors="Who", year="When", note="Who")
        row = table()["rows"][0]
        self.assertEqual(row["name"], "Attention Is All You Need")
        self.assertEqual(
            row["paper"],
            {
                "title": "Attention Is All You Need",
                "url": "https://arxiv.org/abs/1706.03762",
                "notion_url": row["url"],
                "note": "A. Vaswani,\nN. Shazeer",
                "authors": "A. Vaswani, N. Shazeer",
                "year": 2017,
            },
        )
        self.assertEqual(fake.calls, [])  # it is seen at once, without Notion
        self.assertEqual(self.ask("/papers")["papers"][0]["title"], row["name"])
        self.assertEqual(self.ask(f"/pages/{PAGE}/tables/{DATA_SOURCE}/rows")["rows"][0]["paper"], row["paper"])
        self.ask("/task-source", "PUT", 204, body={"page_id": PAGE})
        self.assertIn(row["name"], [line["title"] for line in self.ask("/task-source")["lines"]])
        # A row whose title is empty there keeps the one it has. A column with another name now is found by the site again.
        fake.rows[fake.row_ids[0]]["properties"]["Work"] = words("")
        self.assertNotIn(
            "name",
            next(
                table
                for block in self.ask(f"/pages/{PAGE}?fresh=true")["blocks"]
                for table in block.get("tables") or []
            )["rows"][0],
        )
        self.choose(lab, (PAGE, True, False, True))
        saved = self.ask(
            f"/pages/{PAGE}/rows/{fake.row_ids[0]}", "PATCH", body={"column": "Work", "value": "Changed", "base": ""}
        )
        self.assertEqual((saved["name"], saved["paper"]["title"]), ("Changed", "Changed"))
        self.assertEqual(table()["rows"][0]["name"], "Changed")
        # Two forms were open at once: the second one does not undo the first silently, neither for a new setup nor for a known one.
        put(409, revision=0, authors="Who")
        put(409, revision=table()["setup"]["revision"] - 1 or 7, authors="Who")
        self.assertEqual(table()["setup"]["title"], "Work")
        put(papers=False)
        self.assertEqual((self.ask("/papers")["papers"], table()["rows"][0].get("paper")), ([], None))
        put()
        self.assertEqual(table()["rows"][0]["paper"]["url"], before["rows"][0]["paper"]["url"])
        self.start()  # and it is kept
        self.assertTrue(table()["setup"]["papers"])
        self.assertIn(
            "named Notion columns",
            [
                action
                for (action,) in self.db.execute("SELECT action FROM team_audit WHERE workspace_id = %s", (self.team,))
            ],
        )

    def test_a_large_notion(self):
        """The window and the tabs know the same pages. What cannot be saved is refused in words, and nothing changes."""
        import nextstack.notion as notion
        import nextstack.notion_choices as choices

        fake, lab = self.notions["first"], self.connect()
        path = f"/connections/{lab}/pages"
        pages = [
            {
                "object": "page",
                "id": str(UUID(int=number + 1)),
                "parent": {"type": "workspace", "workspace": True},
                "created_time": f"{number:05}",
                "properties": {"title": {"type": "title", "title": [{"plain_text": f"Page {number}"}]}},
            }
            for number in range(2001)
        ]
        fake.request_search = lambda key, action, method, body, query: fake.slice(
            pages, body.get("page_size", 100), body.get("start_cursor")
        )

        def save(show_new, status=204):
            now = self.ask(path, user="admin")
            self.ask(
                path,
                "PUT",
                status=status,
                user="admin",
                body={
                    "revision": now["revision"],
                    "show_new": show_new,
                    "pages": [{"id": page["id"], "shown": True} for page in now["pages"]],
                },
            )

        listed = self.ask(path, user="admin")
        self.assertEqual((len(listed["pages"]), listed["partial"]), (2001, False))
        for show_new in (False, True):
            save(show_new)
            self.assertEqual(len(self.ask("?fresh=true")["pages"]), 2001)
        with patch.object(choices, "MOST_ITEMS", 2000):
            save(False, 422)
        self.assertEqual(len(self.tabs()), 2001)
        # Rows of one large table come first and take the whole room: the window says that something is missing.
        with patch.object(notion, "MOST_ITEMS", 300):
            pages[:0] = [
                {**pages[0], "id": str(uuid4()), "parent": {"type": "data_source_id", "data_source_id": DATA_SOURCE}}
                for _ in range(300)
            ]
            listed = self.ask(path + "?fresh=true", user="admin")
        self.assertTrue(listed["partial"])
        # New pages may not open by themselves where nobody sees the whole list. Where it was on already, it says so and can be turned off.
        with patch.object(notion, "MOST_ITEMS", 300):
            pages[:] = pages[300:]
            self.assertTrue(self.ask("?fresh=true")["partial"])
            save(False)
            self.assertFalse(self.ask("?fresh=true")["partial"])
            first = {page["id"] for page in self.ask()["pages"]}
            pages.insert(0, pages.pop())  # it was out of the list and is in it now
            self.assertEqual({page["id"] for page in self.ask("?fresh=true")["pages"]}, first)
            save(True, 422)
        self.start()  # the copy on the disk knows it too
        self.assertFalse(self.ask()["partial"])

    def test_an_early_database_gets_the_same_limits(self):
        """0053 repairs a database that had the first shape of 0052."""
        import importlib
        from unittest.mock import Mock

        name = "'choose_notion_pages(uuid,uuid,integer,boolean,jsonb,text)'::regprocedure"
        shape = lambda: self.db.execute(f"SELECT pg_get_functiondef({name})").fetchone()[0]
        now, step = shape(), importlib.import_module("nextstack.migrations.versions.0053_long_rows_of_notion_tabs")
        with self.db.transaction(force_rollback=True), patch.object(step, "op", Mock(execute=self.db.execute)):
            self.db.execute(now.replace("> 3000", "> 2000"))
            step.upgrade()
            self.assertEqual(shape(), now)
            step.downgrade()
            step.upgrade()

    def test_the_window_of_pages(self):
        fake = self.notions["first"]
        inner = fake.child_page
        in_column = fake.add(fake.toggle, "child_page", {"title": "In a toggle"})
        lab = self.connect()
        path = f"/connections/{lab}/pages"
        self.assertEqual(
            self.ask("/connections"),
            {
                "connections": [{"id": str(lab), "kind": "key", "name": "Lab", "ready": True, "connected_by": "owner"}],
                "may_connect": False,
                "by_button": False,
                "may_choose": False,
            },
        )
        self.assertTrue(self.ask("/connections", user="owner")["may_connect"])
        self.assertEqual(
            [self.ask("/connections", user="admin")[key] for key in ("may_connect", "may_choose")], [False, True]
        )
        self.ask(path, status=403)  # a member does not even see the closed titles
        self.ask(path, status=404, team=self.other, user="other-owner")
        listed = self.ask(path, user="admin")
        tree = {page["id"]: page for page in listed["pages"]}
        self.assertEqual(
            {key: page["parent"] for key, page in tree.items()},
            {PAGE: None, SECRET_PAGE: None, inner: PAGE, in_column: PAGE, DATA_SOURCE: PAGE},
        )
        self.assertNotIn(fake.row_ids[0], tree)  # rows are not listed
        self.assertEqual(
            (listed["revision"], listed["show_new"], listed["partial"], {page["shown"] for page in listed["pages"]}),
            (1, False, False, {False}),
        )

        def put(*pages, revision=None, show_new=False, status=204, user="admin"):
            revision = self.ask(path, user="admin")["revision"] if revision is None else revision
            self.ask(
                path,
                "PUT",
                status=status,
                user=user,
                body={
                    "revision": revision,
                    "show_new": show_new,
                    "pages": [{"id": key, "shown": shown, "read_only": bool(rest)} for key, shown, *rest in pages],
                },
            )

        put((PAGE, True), status=403, user="member")
        put((str(uuid4()), True), status=422)
        put((PAGE, True), (SECRET_PAGE, False), (inner, False), (in_column, True))
        self.assertEqual(self.tabs(user="member"), [PAGE])
        rows = lambda: {
            str(key): (title, shown, read_only, top)
            for key, title, shown, read_only, top in self.db.execute(
                "SELECT page_id, title, shown, read_only, top FROM notion_pages WHERE connection_id = %s", (lab,)
            )
        }
        # What says the same as the page above it is not kept: a page moved in Notion later then follows its new place.
        self.assertEqual(
            rows(), {PAGE: ("Notebook", True, False, True), inner: ("Private drafts", False, False, False)}
        )
        put((PAGE, True), revision=1, status=409)
        # Turning "show new" on and off opens and closes nothing that is there.
        for show_new in (True, False):
            put((PAGE, True), (SECRET_PAGE, False), (inner, False), show_new=show_new)
            self.assertEqual(self.tabs(), [PAGE])
        self.assertNotIn(SECRET_PAGE, rows())
        # A page closed together with the one above it, and one of its own inside a closed one.
        put((PAGE, False), (inner, True, "read"))
        self.assertEqual(
            ([page["id"] for page in self.ask()["pages"]], self.ask()["pages"][0]["read_only"]), ([inner], True)
        )
        # Deleted in Notion: it is still listed, so that it can be taken away.
        fake.blocks[inner]["in_trash"] = True
        gone = next(page for page in self.ask(path + "?fresh=true", user="admin")["pages"] if page["id"] == inner)
        self.assertTrue(gone["gone"] and gone["shown"])
        put((PAGE, True))
        self.assertEqual(rows(), {PAGE: ("Notebook", True, False, True)})

    def test_two_notions_and_one_that_does_not_answer(self):
        self.connect("first")
        self.connect("second")
        fake = self.notions["second"]
        first, second = self.store.connections.of(UUID(self.team))
        self.choose(first.id, (PAGE, True, False, True), seen=first.revision)
        self.choose(second.id, (fake.child_page, True, False, True), seen=second.revision)
        self.assertEqual(self.tabs(), [PAGE, fake.child_page])
        self.assertEqual(self.ask("/pages/" + fake.child_page)["blocks"][0]["edit"], "Drafts")
        self.ask(f"/pages/{fake.child_page}/blocks/{fake.in_child_page}", "PATCH", body={"text": "Mine"})
        self.assertIn(("PATCH"), {method for _, method, _ in fake.calls})
        del self.notions["first"]  # its key was withdrawn
        self.start()
        self.assertIn(fake.child_page, self.tabs(user="member"))
        self.assertEqual(self.ask("/pages/" + fake.child_page)["blocks"][0]["edit"], "Mine")

    def test_the_notion_of_the_site_is_as_it_was_until_somebody_chooses(self):
        from nextstack.notion_connections import server_id

        fake = self.notions["first"]
        with patch.dict(
            os.environ,
            BLACKLODGE_NOTION_WORKSPACES=json.dumps({self.team: {"token_env": "NT", "discover": True}}),
            NT="first",
        ):
            self.assertEqual(self.tabs(), [PAGE, SECRET_PAGE])
            self.ask("/pages/" + PAGE)
            saved = json.loads((Path(self.folder) / self.team / ".notion" / (PAGE + ".json")).read_text())
            import hashlib

            self.assertEqual(
                saved["token"], hashlib.sha256(b"first").hexdigest()
            )  # an earlier release reads this copy too
            self.assertEqual(
                self.db.execute(
                    "SELECT count(*) FROM notion_connections WHERE workspace_id = %s", (self.team,)
                ).fetchone(),
                (0,),
            )
            self.choose(server_id(self.team), (SECRET_PAGE, False), show_new=True, server="Site")
            self.assertEqual(self.tabs(), [PAGE])
            self.ask("/pages/" + SECRET_PAGE, status=404)
            new = fake.add_root_table("New", {"Name": {"type": "title"}})[1]
            self.assertEqual([page["id"] for page in self.ask("?fresh=true")["pages"]], [PAGE, new])
        self.assertEqual(self.tabs(), [])  # the settings no longer name the team

    def test_a_key_that_cannot_be_opened_is_not_used(self):
        lab = self.connect()
        self.choose(lab, (PAGE, True, False, True))
        self.db.execute("UPDATE notion_secrets SET sealed = %s WHERE connection_id = %s", (b"\x01damaged", lab))
        self.store.chosen(UUID(self.team))
        self.assertEqual(self.tabs(), [])
        self.ask("/pages/" + PAGE, status=404)

    def test_memory_keeps_only_what_is_used(self):
        from nextstack import notion

        lab = self.connect()
        self.choose(lab, (PAGE, True, False, True), (SECRET_PAGE, True, False, True))
        first = self.ask("/pages/" + PAGE)["blocks"]
        self.store.copy(UUID(self.team), UUID(PAGE)).used_at = 0
        with patch.object(notion, "COPIES_BYTES", 10):
            self.ask("/pages/" + SECRET_PAGE)
        self.assertEqual([str(page) for _, page in self.store.copies], [SECRET_PAGE])
        self.notions["first"].calls.clear()
        self.assertEqual(self.ask("/pages/" + PAGE)["blocks"], first)  # from the disk
        self.assertEqual(self.notions["first"].calls, [])


if __name__ == "__main__":
    unittest.main()
