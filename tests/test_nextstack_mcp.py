"""Exercise real team grants and MCP requests through FastAPI and PostgreSQL."""

import json
import os
import unittest
from uuid import uuid4


@unittest.skipUnless(os.environ.get("BLACKLODGE_TEST_ADMIN_URL"), "requires dedicated PostgreSQL")
class McpTest(unittest.TestCase):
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

        self.notion_calls = []
        self.notion_block = uuid4()
        self.page = uuid4()

        def notion(token, path, method="GET", body=None):
            self.notion_calls.append((token, path, method, body))
            if path.startswith("pages/"):
                raise HTTPException(404, "Notion cannot find it")  # a page that is not shared
            if method == "GET":
                return {
                    "id": str(self.notion_block),
                    "type": "paragraph",
                    "parent": {"page_id": str(self.page)},
                    "last_edited_time": "2026-01-01T12:00:00.000Z",
                }
            return {"id": str(self.notion_block), "results": [{"id": str(self.notion_block)}]}

        self.client = self.enterContext(
            TestClient(create_app(identity, notion_transport=notion), base_url="http://127.0.0.1:8091")
        )
        self.owner = {"X-Test-User": "mcp-owner"}
        self.member = {"X-Test-User": "mcp-member"}
        self.teams = [uuid4(), uuid4()]
        self.task = str(uuid4())

        def cleanup():
            with psycopg.connect(os.environ["BLACKLODGE_TEST_ADMIN_URL"]) as db:
                db.execute("DELETE FROM workspaces WHERE id = ANY(%s)", (self.teams,))

        self.addCleanup(cleanup)
        with psycopg.connect(os.environ["BLACKLODGE_TEST_ADMIN_URL"]) as db:
            for team, name in zip(self.teams, ["Only in team A", "Only in team B"], strict=True):
                db.execute("INSERT INTO workspaces VALUES (%s, %s)", (team, name))
                db.execute(
                    """
                    INSERT INTO memberships(workspace_id,user_id,role) VALUES
                        (%s,'mcp-owner','owner'), (%s,'mcp-member','member')
                """,
                    (team, team),
                )
                db.execute("INSERT INTO tasks(workspace_id,id,title) VALUES (%s,%s,%s)", (team, self.task, name))
        self.a, self.b = [f"/api/v2/workspaces/{team}" for team in self.teams]

    def grant(self, path, headers=None, write=False, **rights):
        response = self.client.post(
            path + "/mcp-grants",
            headers=headers or self.owner,
            json={"label": "Test client", "can_update_tasks": write, **rights},
        )
        self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual(response.headers["cache-control"], "private, no-store")
        return response.json()

    def rpc(self, path, token=None, method="tools/list", params=None, **headers):
        if token is not None:
            headers["Authorization"] = f"Bearer {token}"
        return self.client.post(
            path + "/mcp", headers=headers, json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}
        )

    def tool(self, path, token, name, arguments=None):
        return self.rpc(path, token, "tools/call", {"name": name, "arguments": arguments or {}})

    def test_token_and_tools_are_bound_to_one_team(self):
        issued = self.grant(self.a)
        token = issued["token"]
        self.assertEqual(self.rpc(self.a).status_code, 401)
        self.assertEqual(self.rpc(self.a, "rs_legacy_token").status_code, 401)
        self.assertEqual(self.rpc(self.b, token).status_code, 401)
        self.assertEqual(self.rpc(self.a, token, Origin="https://example.invalid").status_code, 403)
        self.assertEqual(self.rpc(self.a, token, "initialize").json()["result"]["protocolVersion"], "2025-06-18")
        listed = self.rpc(self.a, token).json()["result"]["tools"]
        self.assertIn("library_list", [tool["name"] for tool in listed])
        self.assertNotIn("task_set_done", [tool["name"] for tool in listed])
        result = self.tool(self.a, token, "tasks_list").json()["result"]
        self.assertEqual([task["title"] for task in json.loads(result["content"][0]["text"])], ["Only in team A"])
        self.assertIn("error", self.tool(self.a, token, "tasks_list", {"workspace_id": str(self.teams[1])}).json())
        self.assertIn(
            "error",
            self.tool(self.a, token, "task_set_done", {"task_id": self.task, "revision": 1, "done": True}).json(),
        )
        self.assertEqual(
            self.client.get(self.a + "/tasks", headers={"Authorization": f"Bearer {token}"}).status_code, 401
        )
        grants = self.client.get(self.a + "/mcp-grants", headers=self.owner)
        self.assertIn(issued["id"], grants.text)
        self.assertNotIn(token, grants.text)
        self.assertNotIn("token_hash", grants.text)

    def test_agents_of_the_new_version_ask_without_a_handshake(self):
        token, new = self.grant(self.a)["token"], "2026-07-28"

        def ask(method, params=None, version=new, inside=None, **headers):
            meta = {
                "io.modelcontextprotocol/protocolVersion": inside or version,
                "io.modelcontextprotocol/clientCapabilities": {},
            }
            return self.rpc(
                self.a,
                token,
                method,
                {**(params or {}), "_meta": meta},
                **{"MCP-Protocol-Version": version, "Mcp-Method": method, **headers},
            )

        found = ask("server/discover").json()["result"]
        self.assertEqual(
            (found["supportedVersions"][0], found["capabilities"], found["resultType"]),
            (new, {"tools": {}}, "complete"),
        )
        listed = ask("tools/list").json()["result"]
        self.assertEqual((listed["ttlMs"], listed["cacheScope"], listed["resultType"]), (0, "private", "complete"))
        self.assertEqual(listed["tools"], self.rpc(self.a, token).json()["result"]["tools"])
        self.assertNotIn("resultType", self.rpc(self.a, token).json()["result"])
        called = ask("tools/call", {"name": "tasks_list", "arguments": {}}, **{"Mcp-Name": "tasks_list"}).json()[
            "result"
        ]
        self.assertEqual((called["isError"], called["resultType"]), (False, "complete"))
        for answer, status, code in (
            (ask("tools/list", version="2099-01-01"), 400, -32022),
            (ask("tools/list", inside="2025-11-25"), 400, -32020),
            (ask("tools/list", **{"Mcp-Method": "tools/call"}), 400, -32020),
            (ask("tools/call", {"name": "tasks_list"}, **{"Mcp-Name": "library_list"}), 400, -32020),
            (ask("initialize"), 404, -32601),
            (ask("subscriptions/listen"), 404, -32601),
        ):
            self.assertEqual(
                (answer.status_code, answer.json()["error"]["code"], answer.json()["id"]), (status, code, 1)
            )
        self.assertEqual(
            ask("tools/list", version="2099-01-01").json()["error"]["data"]["supported"],
            [new, "2025-11-25", "2025-06-18"],
        )
        self.assertEqual(
            self.client.post(
                self.a + "/mcp",
                headers={"Authorization": f"Bearer {token}", "MCP-Protocol-Version": new},
                json={"jsonrpc": "2.0", "method": "notifications/cancelled"},
            ).status_code,
            202,
        )

    def test_agents_are_managed(self):
        issued = self.grant(self.a, self.member, write=True, can_delete=True)
        path, token = self.a + "/mcp-grants/" + issued["id"], issued["token"]
        full = {
            "label": "Test client",
            "can_update_tasks": True,
            "can_edit_library": False,
            "can_edit_notion": False,
            "can_edit_meetings": False,
            "can_delete": True,
            "paused": False,
        }

        def shown(headers):
            return next(
                (
                    grant
                    for grant in self.client.get(self.a + "/mcp-grants", headers=headers).json()
                    if grant["id"] == issued["id"]
                ),
                None,
            )

        def change(headers, status=204, **fields):
            answer = self.client.patch(path, headers=headers, json={**full, **fields})
            self.assertEqual(answer.status_code, status, answer.text)

        self.assertEqual(
            (shown(self.owner)["mine"], shown(self.member)["mine"], shown(self.owner)["last_used_at"]),
            (False, True, None),
        )
        self.assertIsNotNone(shown(self.owner)["created_at"])
        self.rpc(self.a, token)
        self.assertIsNotNone(shown(self.owner)["last_used_at"])
        # The administrator of the team takes rights away and pauses, but gives nothing in the name of another person.
        change(self.owner, 403, can_edit_library=True)
        change(self.owner, label="Laptop of the member", can_delete=False)
        self.assertEqual(
            (shown(self.member)["label"], shown(self.member)["can_delete"]), ("Laptop of the member", False)
        )
        change(self.owner, can_delete=False, paused=True)
        self.assertEqual((self.rpc(self.a, token).status_code, shown(self.member)["paused"]), (401, True))
        change(self.member, can_edit_library=True)
        names = [tool["name"] for tool in self.rpc(self.a, token).json()["result"]["tools"]]
        self.assertIn("library_md_set", names)
        # Others neither see it nor change it.
        own = self.grant(self.a)
        self.assertEqual(
            self.client.patch(self.a + "/mcp-grants/" + own["id"], headers=self.member, json=full).status_code, 404
        )
        self.assertEqual(
            self.client.patch(self.b + "/mcp-grants/" + issued["id"], headers=self.owner, json=full).status_code, 404
        )
        actions = [
            event["action"].split(" (")[0] for event in self.client.get(self.a + "/events", headers=self.owner).json()
        ]
        self.assertLessEqual({"paused MCP grant", "resumed MCP grant", "changed MCP grant"}, set(actions))

    def test_write_is_audited_and_owner_can_revoke(self):
        issued = self.grant(self.a, self.member, write=True)
        token = issued["token"]
        args = {"task_id": self.task, "done": True, "revision": 1}
        result = self.tool(self.a, token, "task_set_done", args).json()["result"]
        self.assertFalse(result["isError"], result)
        self.assertTrue(self.tool(self.a, token, "task_set_done", args).json()["result"]["isError"])
        self.assertFalse(self.client.get(self.b + "/tasks", headers=self.owner).json()[0]["done"])
        events = self.client.get(self.a + "/events", headers=self.owner).json()
        status_event = next(event for event in events if event["action"].startswith("updated task via MCP"))
        self.assertEqual(status_event["actor"], "mcp-member")
        self.assertIn(issued["id"], status_event["action"])
        response = self.client.request("DELETE", self.a + "/mcp-grants/" + issued["id"], headers=self.owner, json={})
        self.assertEqual(response.status_code, 204)
        self.assertEqual(self.tool(self.a, token, "tasks_list").status_code, 401)

    def test_removal_invalidates_existing_grants_and_restore_requires_new_token(self):
        token = self.grant(self.a, self.member)["token"]
        other = self.grant(self.b, self.member)["token"]
        owner_token = self.grant(self.a)["token"]
        self.assertEqual(
            self.client.request(
                "DELETE",
                self.a + "/mcp-grants/" + self.client.get(self.a + "/mcp-grants", headers=self.owner).json()[0]["id"],
                headers={"X-Test-User": "unrelated"},
                json={},
            ).status_code,
            404,
        )
        member = self.a + "/members/mcp-member"
        for action in ("remove", "restore"):
            response = self.client.patch(member, headers=self.owner, json={"action": action})
            self.assertEqual(response.status_code, 204, response.text)
            self.assertEqual(self.rpc(self.a, token).status_code, 401)
            self.assertEqual(self.rpc(self.b, other).status_code, 200)
            self.assertEqual(self.rpc(self.a, owner_token).status_code, 200)
        self.assertEqual(self.rpc(self.a, self.grant(self.a, self.member)["token"]).status_code, 200)

    def test_expired_grant_is_rejected_and_token_is_not_stored_in_plaintext(self):
        import psycopg

        from nextstack.teams import digest

        issued = self.grant(self.a)
        with psycopg.connect(os.environ["BLACKLODGE_TEST_ADMIN_URL"]) as db:
            row = db.execute("SELECT token_hash FROM mcp_grants WHERE id = %s", (issued["id"],)).fetchone()
            self.assertEqual(row[0], digest(issued["token"]))
            db.execute("UPDATE mcp_grants SET expires_at = now() WHERE id = %s", (issued["id"],))
        self.assertEqual(self.rpc(self.a, issued["token"]).status_code, 401)
        self.assertEqual(self.client.get(self.a + "/mcp-grants", headers=self.owner).json(), [])

    def test_token_is_permanent_and_oauth_is_gone(self):
        import psycopg

        token = self.grant(self.a)["token"]
        (listed,) = self.client.get(self.a + "/mcp-grants", headers=self.owner).json()
        self.assertIsNone(listed["expires_at"])
        self.assertEqual(self.rpc(self.a, token).status_code, 200)
        self.assertEqual(
            self.client.post(self.a + "/mcp-links", headers=self.owner, json={"label": "Link"}).status_code, 404
        )
        connect = f"{self.a}/mcp/connect/{'x' * 43}"
        for path in (
            connect,
            f"/.well-known/oauth-protected-resource{connect}",
            f"/.well-known/oauth-authorization-server{connect}/oauth",
        ):
            self.assertEqual(self.client.get(path).status_code, 404, path)
        self.assertNotIn("resource_metadata", self.rpc(self.a).headers["WWW-Authenticate"])
        with psycopg.connect(os.environ["BLACKLODGE_TEST_ADMIN_URL"]) as db:  # a token issued earlier keeps its date
            db.execute("UPDATE mcp_grants SET expires_at = now() + interval '1 day' WHERE id = %s", (listed["id"],))
        self.assertEqual(self.rpc(self.a, token).status_code, 200)

    def test_mcp_editing_permissions_and_notions_page_boundary(self):
        from unittest.mock import patch

        for user, status in ((self.member, 201), ({"X-Test-User": "stranger"}, 404)):
            link = self.client.post(
                self.a + "/mcp-grants", headers=user, json={"label": "Notion", "can_edit_notion": True}
            )
            self.assertEqual(link.status_code, status)
        setup = {
            "BLACKLODGE_NOTION_WORKSPACES": json.dumps(
                {str(self.teams[0]): {"token_env": "TEST_MCP_NOTION_TOKEN", "pages": {str(self.page): "Shared page"}}}
            ),
            "TEST_MCP_NOTION_TOKEN": "test-mcp-notion",
        }
        article = self.client.post(
            self.a + "/library", headers=self.owner, json={"title": "Inside A", "request_id": str(uuid4())}
        ).json()["id"]
        token = self.grant(self.a, can_edit_library=True, can_edit_notion=True)["token"]
        self.assertIn(
            "error",
            self.tool(
                self.a,
                self.grant(self.a)["token"],
                "library_md_set",
                {"paper_id": article, "revision": 0, "text": "notes"},
            ).json(),
        )

        def invoke(name, args):
            body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": args}}
            response = self.client.post(self.a + "/mcp", json=body, headers={"Authorization": "Bearer " + token})
            self.assertEqual(response.status_code, 200, response.text)
            return response.json()

        self.assertFalse(
            invoke("library_md_set", {"paper_id": article, "revision": 0, "text": "notes"})["result"]["isError"]
        )
        self.assertTrue(
            invoke("library_md_set", {"paper_id": article, "revision": 0, "text": "stale"})["result"]["isError"]
        )
        self.assertEqual(self.client.get(f"{self.a}/library/{article}/md", headers=self.owner).json()["text"], "notes")
        updated = {"paper_id": article, "title": "Reviewed title", "authors": "Demo", "revision": 1}
        self.assertFalse(invoke("library_update", updated)["result"]["isError"])
        self.assertTrue(invoke("library_update", updated | {"title": "Stale title"})["result"]["isError"])
        self.assertEqual(
            self.client.get(f"{self.a}/library/{article}", headers=self.owner).json()["title"], "Reviewed title"
        )
        with patch.dict(os.environ, setup):
            self.assertTrue(
                invoke("notion_append_text", {"page_id": str(uuid4()), "text": "blocked"})["result"]["isError"]
            )
            self.assertEqual({call[2] for call in self.notion_calls}, {"GET"})
            self.notion_calls.clear()
            detail = {
                "page_id": str(self.page),
                "block_id": str(self.notion_block),
                "text": "Updated",
                "expected_edited_at": "stale",
            }
            self.assertTrue(invoke("notion_edit_text", detail)["result"]["isError"])
            self.assertEqual([call[2] for call in self.notion_calls], ["GET"])
            self.assertFalse(
                invoke("notion_edit_text", detail | {"expected_edited_at": "2026-01-01T12:00:00.000Z"})["result"][
                    "isError"
                ]
            )
            self.assertFalse(
                invoke("notion_create_table", {"page_id": str(self.page), "rows": 2, "columns": 2})["result"]["isError"]
            )
            self.assertFalse(
                invoke("notion_append_text", {"page_id": str(self.page), "text": "Append"})["result"]["isError"]
            )

    def test_rights_belong_to_the_token_and_not_to_the_role(self):
        member = self.a + "/members/mcp-member"
        self.assertEqual(self.client.patch(member, headers=self.owner, json={"action": "promote"}).status_code, 204)
        token = self.grant(self.a, self.member, can_edit_notion=True, can_edit_meetings=True)["token"]
        self.assertEqual(self.client.patch(member, headers=self.owner, json={"action": "demote"}).status_code, 204)
        names = {tool["name"] for tool in self.rpc(self.a, token).json()["result"]["tools"]}
        self.assertLessEqual({"notion_append_text", "roadmap_add_point"}, names)
        self.assertFalse({"library_update", "task_add", "roadmap_delete_point"} & names)
