"""The sign-in: real HTTP handlers against a disposable SQLite file and made-up answers of Notion."""

import base64
import concurrent.futures
import io
import json
import os
import sys
import tempfile
import unittest
from http.client import HTTPResponse
from http.cookies import SimpleCookie
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
import passkey as pk
import server as s

IDENTITY = "/auth/workspace/identity"


class TestHandler(s.Handler):
    def log_message(self, *args):
        pass


class AccessTest(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.user = {"id": "alice", "type": "person", "name": "Test Member"}
        self.users = Mock(return_value={"results": [self.user], "has_more": False})
        self.enterContext(
            patch.multiple(
                s,
                DB_PATH=str(root / "sign-in.db"),
                PUBLIC_URL="",
                NOTION_CLIENT_ID="client",
                NOTION_CLIENT_SECRET="test",
                NOTION_TOKEN="test",
                notion_call=self.users,
                _members={"ids": None, "at": 0},
                oauth_exchange=Mock(return_value={"owner": {"user": self.user}}),
            )
        )
        s.init_db()
        self.cookies = SimpleCookie()

    def request(self, path, data=None, kind="application/json", origin=None):
        body = b"" if data is None else data if isinstance(data, bytes) else json.dumps(data).encode()
        headers = [f"{'GET' if data is None else 'POST'} {path} HTTP/1.1", "Host: localhost"]
        headers += [f"Content-Type: {kind}", f"Content-Length: {len(body)}"]
        if origin:
            headers.append(f"Origin: {origin}")
        if self.cookies:
            headers.append("Cookie: " + "; ".join(m.OutputString(attrs=[]) for m in self.cookies.values()))
        handler = object.__new__(TestHandler)
        handler.rfile = io.BytesIO(("\r\n".join(headers) + "\r\n\r\n").encode() + body)
        handler.wfile = io.BytesIO()
        handler.handle_one_request()
        stream = io.BytesIO(handler.wfile.getvalue())
        response = HTTPResponse(Mock(makefile=Mock(return_value=stream)))
        response.begin()
        for cookie in response.headers.get_all("Set-Cookie", []):
            self.cookies.load(cookie)
        return response.status, response.headers, response.read()

    def status(self, path, data=None, **options):
        return self.request(path, data, **options)[0]

    def person(self):
        """Whom the API sees behind the cookies, or None."""
        return json.loads(self.request(IDENTITY)[2]).get("user")

    def sign_in(self, destination="%23library%2F12%2Fread"):
        status, headers, _ = self.request("/auth/notion/login?next=" + destination)
        self.assertEqual(status, 302)
        state = parse_qs(urlparse(headers["Location"]).query)["state"][0]
        status, headers, _ = self.request("/auth/notion/callback?code=test&state=" + state)
        self.assertEqual(status, 302)
        return headers["Location"]

    def sql(self, statement, *values):
        return s.transaction(lambda c: c.execute(statement, values).fetchall())

    def test_guest_only_receives_login_and_public_assets(self):
        for path in ("/", "/index.html", "/?auth_error=expired"):
            status, headers, data = self.request(path)
            self.assertEqual(200, status)
            self.assertIn(b'id="gate" data-enabled="true"', data)
            self.assertEqual("no-store", headers["Cache-Control"])
            self.assertNotIn(b"Test Member", data)
        self.assertEqual(401, self.status(IDENTITY))
        self.assertEqual(401, self.status("/auth/passkey/list", {}))
        self.assertEqual(200, self.status("/auth/passkey/login/options", {}))
        for path in ("/static/scene.js", "/static/signin.js", "/static/pdfjs/pdf.min.mjs", "/fonts/it-lat.woff2"):
            self.assertEqual(200, self.status(path), path)
        # Nothing beside them. Claude, too, must not find a sign-in for programs here: it would try it instead of the token.
        for path in (
            "/server.py",
            "/static/../server.py",
            "/static/%2e%2e/server.py",
            "/fonts/../passkey.py",
            "/static/",
            "/api/state",
            "/mcp",
            "/.well-known/oauth-protected-resource",
            "/.well-known/oauth-authorization-server",
        ):
            self.assertEqual(404, self.status(path), path)
        self.assertEqual(404, self.status("/api/tasks", {}))
        self.users.assert_not_called()

    def test_a_member_gets_a_full_session_and_goes_where_they_wanted(self):
        self.assertEqual("/workspace/#library/12/read", self.sign_in())
        self.assertTrue(self.cookies["rs_session"].value)
        self.assertEqual({"id": "alice", "name": "Test Member"}, self.person())
        status, headers, _ = self.request("/")
        self.assertEqual((302, "/workspace/"), (status, headers["Location"]))
        self.assertEqual({"passkeys": []}, json.loads(self.request("/auth/passkey/list", {})[2]))
        self.users.assert_called_once()
        self.assertEqual("/workspace/", self.sign_in("%23workspace"))
        self.assertEqual("/workspace/", self.sign_in("%2F%2Fexample.org"))
        self.assertEqual("/workspace/", self.sign_in("https://example.org"))
        self.assertEqual(200, self.status("/auth/logout", {}))
        self.assertIsNone(self.person())
        self.assertIn(b'id="gate"', self.request("/")[2])

    def test_somebody_else_gets_a_guest_session(self):
        self.sign_in()
        self.users.return_value = {"results": []}
        self.expire_member_list()
        self.user["id"] = "guest"
        self.assertEqual("/workspace/", self.sign_in("%23workspace"))
        self.assertFalse(self.cookies["rs_session"].value)
        self.assertEqual([], self.sql("SELECT 1 FROM sessions"))  # the full session of this browser is closed
        self.assertEqual("guest", self.person()["id"])
        self.assertEqual("/workspace/", self.request("/")[1]["Location"])
        self.assertEqual(401, self.status("/auth/passkey/list", {}))
        self.assertEqual(200, self.status("/auth/logout", {}))
        self.assertIsNone(self.person())

    def test_the_way_through_notion_is_used_once_and_by_the_same_browser(self):
        _, headers, _ = self.request("/auth/notion/login")
        state = parse_qs(urlparse(headers["Location"]).query)["state"][0]
        self.assertEqual(
            "/?auth_error=cancelled", self.request("/auth/notion/callback?error=access_denied")[1]["Location"]
        )
        self.request("/auth/notion/login")
        self.assertEqual(
            "/?auth_error=expired", self.request("/auth/notion/callback?code=test&state=" + state)[1]["Location"]
        )
        self.assertEqual(
            "/?auth_error=expired", self.request("/auth/notion/callback?code=test&state=" + state)[1]["Location"]
        )
        s.oauth_exchange.side_effect = OSError()
        self.assertEqual("/?auth_error=notion#library/12", self.sign_in("%23library%2F12"))
        self.assertIsNone(self.person())

    def test_requests_of_other_sites_are_refused(self):
        self.sign_in()
        self.assertEqual(415, self.status("/auth/logout", b"a=b", kind="application/x-www-form-urlencoded"))
        self.assertEqual(403, self.status("/auth/logout", {}, origin="https://example.org"))
        self.assertEqual(200, self.status("/auth/passkey/list", {}, origin="http://localhost"))
        for body in (b"[]", b"{"):
            self.assertEqual(400, self.status("/auth/passkey/list", body))
        self.assertEqual(413, self.status("/auth/passkey/list", b" " * 65537))
        self.assertEqual("alice", self.person()["id"])

    def test_expired_session_and_a_person_who_left(self):
        self.sign_in()
        self.sql("UPDATE sessions SET expires_at = 0")
        self.assertIsNone(self.person())
        self.sign_in()
        self.users.return_value = {"results": []}
        self.expire_member_list()
        self.assertEqual(401, self.status("/auth/passkey/list", {}))
        self.assertIsNone(self.person())
        self.assertEqual([], self.sql("SELECT 1 FROM sessions"))
        self.assertIn(b'id="gate"', self.request("/")[2])

    def test_the_list_of_people_has_several_pages(self):
        self.users.side_effect = [
            {"results": [self.user, {"id": "bot", "type": "bot"}], "has_more": True, "next_cursor": "2"},
            {"results": [{"id": "bob", "type": "person", "name": "Боб"}], "has_more": False},
        ]
        self.assertEqual({"alice", "bob"}, s.notion_people())
        self.assertIn("start_cursor=2", self.users.call_args.args[0])

    def add_key(self, key, user="alice"):
        self.sql(
            """INSERT INTO passkeys (id, user_id, name, label, public_key, alg, created_at)
                    VALUES (?, ?, 'Owner', 'Test key', X'00', -7, 1)""",
            key,
            user,
        )
        return self.sql("SELECT * FROM passkeys WHERE id = ?", key)[0]

    def passkey_sign_in(self, key):
        with patch.object(s.pk, "login", return_value=key):
            return self.status("/auth/passkey/login", {})

    def test_a_passkey_opens_a_full_session_while_the_person_is_in_the_workspace(self):
        key = self.add_key("key")
        self.assertEqual(200, self.passkey_sign_in(key))
        self.assertEqual({"id": "alice", "name": "Owner"}, self.person())
        self.request("/auth/logout", {})
        self.users.return_value = {"results": []}
        self.expire_member_list()
        self.assertEqual(403, self.passkey_sign_in(key))
        self.users.side_effect = OSError()
        self.expire_member_list()
        with self.assertLogs(level="WARNING"):
            self.assertEqual(503, self.passkey_sign_in(key))
        self.assertIsNone(self.person())

    def test_a_strange_answer_of_a_device_is_refused_in_words(self):
        packed = lambda data: base64.urlsafe_b64encode(data).decode()
        for body in (
            {"id": []},
            {"response": "x"},
            {"response": {"clientDataJSON": packed(b"[1]")}},
            {"response": {"clientDataJSON": packed(b'{"type":"webauthn.get","challenge":[]}')}},
        ):
            self.assertEqual(self.status("/auth/passkey/login", body), 400, str(body))
        with patch.object(s.Handler, "logout", side_effect=KeyError("unforeseen")), self.assertLogs(level="ERROR"):
            status, _, answer = self.request("/auth/logout", {})
        self.assertEqual((status, list(json.loads(answer))), (500, ["error"]))

    def test_many_strangers_do_not_take_away_a_sign_in_that_has_begun(self):
        self.enterContext(patch.dict(pk._pending, clear=True))
        for _ in range(1500):
            pk.new_challenge("login")
        mine = pk.new_challenge("login")
        for _ in range(1500):
            pk.new_challenge("login")
        self.assertLessEqual(len(pk._pending), 2000)
        self.assertTrue(pk.take_challenge(mine, "login"))

    def test_a_removed_passkey_closes_what_it_has_opened(self):
        key = self.add_key("key")
        lost = s.open_full_session("alice", "Alice", passkey_id="key")
        by_notion = s.open_full_session("alice", "Alice")
        other_key = self.add_key("other") and s.open_full_session("alice", "Alice", passkey_id="other")
        self.assertEqual(200, self.passkey_sign_in(key))
        self.assertEqual(200, self.status("/auth/passkey/delete", {"id": "key"}))
        left = {row["token_hash"]: row["passkey_id"] for row in self.sql("SELECT * FROM sessions")}
        self.assertNotIn(s.token_hash(lost), left)
        self.assertLessEqual({s.token_hash(by_notion), s.token_hash(other_key)}, set(left))
        self.assertEqual([None, None, "other"], sorted(left.values(), key=str))
        self.assertEqual("alice", self.person()["id"], "the person who removes it stays")
        self.assertEqual(403, self.passkey_sign_in(key), "a sign-in that was on its way at that moment")

    def test_a_person_signs_out_other_devices(self):
        self.assertEqual(401, self.status("/auth/logout", {"others": True}))
        self.sign_in()
        for user in ("alice", "bob"):
            s.open_full_session(user, user)
            s.open_guest_session(user, user, None)
        self.assertEqual(200, self.status("/auth/logout", {"others": True}))
        self.assertEqual("alice", self.person()["id"])
        for table in ("sessions", "workspace_sessions"):
            left = sorted(row["user_id"] for row in self.sql(f"SELECT user_id FROM {table}"))
            self.assertEqual(["alice", "bob"] if table == "sessions" else ["bob"], left)

    def test_accounts_require_the_configured_passkey(self):
        path = "/auth/admin/accounts"
        change = {"id": "external", "action": "sign_out"}
        self.assertEqual(401, self.status(path))
        self.assertEqual(401, self.status(path, change))
        with patch.dict(os.environ, BLACKLODGE_ACCOUNTS_ADMIN_PASSKEY_ID="owner-key"):
            self.sign_in()
            self.assertEqual(403, self.status(path))
            self.assertEqual(403, self.status(path, change))

            owner_key, other_key = self.add_key("owner-key"), self.add_key("other-key")
            s.transaction(lambda c: s.record_login(c, "external", "Guest", 1000))
            for key, expected in ((other_key, 403), (owner_key, 200)):
                self.assertEqual(200, self.passkey_sign_in(key))
                status, headers, body = self.request(path)
                self.assertEqual(expected, status)
                self.assertEqual("no-store", headers["Cache-Control"])
                self.assertEqual(expected, self.status(path, change))
                self.assertEqual(expected == 200, self.person().get("accounts_admin", False))
            self.assertNotIn(b"owner-key", body)
            accounts = {account["id"]: account for account in json.loads(body)["accounts"]}
            self.assertEqual(
                {
                    "id": "external",
                    "name": "Guest",
                    "last_login_at": 1000,
                    "blocked": False,
                    "passkeys": 0,
                    "sessions": 0,
                },
                accounts["external"],
            )
            self.assertEqual(2, accounts["alice"]["passkeys"])
            for bad in ({"id": "external", "action": "delete"}, {"id": 5, "action": "block"}, {"action": "block"}):
                self.assertEqual(400, self.status(path, bad))
            self.assertEqual(409, self.status(path, {"id": "alice", "action": "block"}))
            self.assertEqual(200, self.status("/auth/passkey/delete", {"id": "owner-key"}))
            self.assertEqual(403, self.status(path))

    def test_blocked_account_loses_its_sessions_and_cannot_sign_in(self):
        path = "/auth/admin/accounts"
        self.add_key("owner-key")
        guest_key = self.add_key("guest-key", "bob")
        s.open_full_session("bob", "Bob")
        s.open_guest_session("bob", "Bob", None)
        self.users.return_value = {"results": [self.user, dict(self.user, id="bob")]}
        with patch.dict(os.environ, BLACKLODGE_ACCOUNTS_ADMIN_PASSKEY_ID="owner-key"):
            self.sign_in()
            self.sql("UPDATE sessions SET passkey_id = 'owner-key' WHERE user_id = 'alice'")

            def bob(body):
                return next(account for account in json.loads(body)["accounts"] if account["id"] == "bob")

            self.assertEqual(2, bob(self.request(path)[2])["sessions"])
            status, _, body = self.request(path, {"id": "bob", "action": "block"})
            self.assertEqual((200, True, 0), (status, bob(body)["blocked"], bob(body)["sessions"]))
            unseen = json.loads(self.request(path, {"id": "unseen", "action": "block"})[2])["accounts"]
            self.assertTrue(next(account for account in unseen if account["id"] == "unseen")["blocked"])
            self.assertEqual(403, self.passkey_sign_in(guest_key))
            self.assertEqual("alice", self.person()["id"])
            self.assertFalse(bob(self.request(path, {"id": "bob", "action": "unblock"})[2])["blocked"])
            self.assertEqual(200, self.status(path, {"id": "bob", "action": "block"}))
        self.user["id"] = "bob"
        self.assertEqual("/?auth_error=blocked#workspace", self.sign_in("%23workspace"))
        self.users.return_value = {"results": []}
        self.expire_member_list()
        self.assertTrue(self.sign_in().startswith("/?auth_error=blocked"))
        self.sql("UPDATE accounts SET blocked_at = NULL WHERE user_id = 'bob'")
        self.assertEqual("/workspace/", self.sign_in("%23workspace"))

    def test_missing_configuration_stays_closed(self):
        self.sign_in()
        for missing in ("NOTION_CLIENT_SECRET", "NOTION_CLIENT_ID", "NOTION_TOKEN"):
            with patch.object(s, missing, ""):
                self.assertEqual(503, self.status("/"))
                self.assertIn(b'data-enabled="false"', self.request("/")[2])
                self.assertIsNone(self.person())
                self.assertEqual(404, self.status("/auth/notion/login"))
                self.assertEqual(404, self.status("/auth/passkey/login/options", {}))

    def expire_member_list(self):
        s._members["at"] -= s.MEMBER_CACHE_S + 1
        s._members["retry_at"] = 0

    def test_outage_keeps_open_sessions_and_gives_no_new_full_ones(self):
        self.sign_in()
        self.expire_member_list()
        self.users.side_effect = OSError()
        with self.assertLogs(level="WARNING"):
            self.assertEqual("alice", self.person()["id"])
        self.assertEqual("alice", self.person()["id"])
        self.assertEqual(2, self.users.call_count)  # one attempt, then a pause before the next
        with self.assertRaises(s.ApiError):
            s.is_member("alice")
        # A new sign-in still works, as that of a guest: which teams it opens is decided by the API.
        browser, self.cookies = self.cookies, SimpleCookie()
        self.assertEqual("/workspace/", self.sign_in(""))
        self.assertFalse(self.cookies["rs_session"].value)
        self.assertEqual("alice", self.person()["id"])
        self.cookies = browser

        # The next check runs aside and the request does not wait for it.
        s._members["retry_at"] = 0
        with self.assertLogs(level="WARNING"):
            self.assertEqual("alice", self.person()["id"])
            with s._members_lock:
                pass
        self.assertEqual(3, self.users.call_count)

        s._members["at"] -= s.MEMBER_GRACE_S
        self.assertEqual(503, self.status(IDENTITY))
        self.assertIn(b'id="gate"', self.request("/")[2])
        self.users.side_effect = None
        s._members["retry_at"] = 0
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            self.assertTrue(all(pool.map(s.is_member, ["alice"] * 20)))
        self.assertEqual(4, self.users.call_count)
        self.assertEqual("alice", self.person()["id"])

    def test_recovery_after_outage_takes_the_session_of_a_person_who_left(self):
        self.sign_in()
        self.expire_member_list()
        self.users.side_effect = OSError()
        with self.assertLogs(level="WARNING"):
            self.assertEqual("alice", self.person()["id"])
        self.users.side_effect, self.users.return_value = None, {"results": []}
        s._members["retry_at"] = 0
        self.request(IDENTITY)
        with s._members_lock:
            pass
        self.assertIsNone(self.person())

    def test_refusal_by_notion_or_a_restart_gives_no_extra_time(self):
        self.sign_in()
        self.expire_member_list()
        self.users.side_effect = s.urllib.error.HTTPError("https://notion.test", 401, "Unauthorized", {}, None)
        with self.assertLogs(level="WARNING"):
            self.assertEqual(503, self.status(IDENTITY))
        self.assertEqual(503, self.status(IDENTITY))
        self.users.side_effect = OSError()
        s._members.clear()
        s._members.update(ids=None, at=0)
        with self.assertLogs(level="WARNING"):
            self.assertEqual(503, self.status(IDENTITY))

    def test_a_database_of_the_first_version_goes_on(self):
        """Its file holds more tables. They are left alone, and its sessions stay open."""
        self.sign_in()
        self.sql("CREATE TABLE calls (id INTEGER PRIMARY KEY, scheduled_at INTEGER)")
        self.sql("INSERT INTO calls VALUES (3, 1)")
        s.init_db()
        self.assertEqual("alice", self.person()["id"])
        self.assertEqual([(3, 1)], [tuple(row) for row in self.sql("SELECT * FROM calls")])


if __name__ == "__main__":
    unittest.main()
