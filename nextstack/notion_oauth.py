"""The button Connect Notion: the owner agrees in Notion itself, and the site gets a key of its own that it can renew."""

import base64
import hashlib
import logging
import os
import re
import secrets
from urllib.parse import urlencode
from uuid import UUID, uuid4

from fastapi import Depends, HTTPException, Request
from fastapi.responses import RedirectResponse

from nextstack.notion_connections import seal
from nextstack.teams import query

log = logging.getLogger(__name__)


def app():
    """The public connection of this site in Notion: its ID and secret, or None. `blacklodge-next notion-app` asks for them on the server."""
    found = [os.environ.get("BLACKLODGE_NOTION_APP_" + name, "").strip() for name in ("ID", "SECRET")]
    return found if all(found) else None


def ask(send, path, body):
    """The part of Notion that gives and takes keys. The site names itself there, not a team."""
    name = app()
    if name is None:
        raise HTTPException(503, "This site cannot connect Notion by the button yet")
    return send("Basic " + base64.b64encode(":".join(name).encode()).decode(), "oauth/" + path, "POST", body)


def add_notion_oauth(router, prefix, owner, identity, session, check_write_origin, store):
    from nextstack.mcp import public_origin

    def callback(request):
        return public_origin(request) + "/api/v2/notion/callback"

    @router.post(prefix + "/connect", dependencies=[Depends(check_write_origin)])
    def start(request: Request, workspace_id: UUID, user: str = Depends(owner)):
        if app() is None:
            raise HTTPException(503, "This site cannot connect Notion by the button yet")
        seal(workspace_id, {})  # whether this site can keep a key at all
        state = secrets.token_urlsafe(32)
        with session(request, user) as db:
            query(db, "SELECT start_notion_oauth(%s,%s)", (workspace_id, hashlib.sha256(state.encode()).hexdigest()))
        return {
            "url": "https://api.notion.com/v1/oauth/authorize?"
            + urlencode(
                {
                    "client_id": app()[0],
                    "redirect_uri": callback(request),
                    "response_type": "code",
                    "owner": "user",
                    "state": state,
                }
            )
        }

    @router.get("/notion/callback")
    def finish(request: Request, state: str = "", code: str = "", error: str = ""):
        """Notion sends the browser back here. Whatever has happened, the person sees the site and not this address."""

        def back(result, team=None):
            return RedirectResponse(
                "/workspace/?" + urlencode({**({"team": team} if team else {}), "notion": result}) + "#notion", 303
            )

        try:
            user = identity(request).id
        except HTTPException:
            return back("failed")
        team = None
        try:
            with session(request, user) as db:
                # Once, within ten minutes, and only for the person who has pressed the button.
                team = query(
                    db, "SELECT take_notion_oauth(%s) AS team", (hashlib.sha256(state.encode()).hexdigest(),)
                ).fetchone()["team"]
            if team is None:
                return back("expired")
            if error or not code:
                return back("cancelled", team)
            given = ask(
                store.send,
                "token",
                {"grant_type": "authorization_code", "code": code[:2000], "redirect_uri": callback(request)},
            )
            sealed = seal(team, {"token": given["access_token"], "refresh": given.get("refresh_token")})
            name = str(given.get("workspace_name") or "Notion")
            with session(request, user) as db:
                found = query(
                    db,
                    "SELECT connect_notion(%s,%s,'oauth',%s,%s,%s,%s) AS id",
                    (team, uuid4(), name, str(given["bot_id"]), sealed, str(given.get("workspace_id") or "") or None),
                ).fetchone()["id"]
        except HTTPException as failure:
            log.warning("Notion was not connected: %s", failure.detail)
            return back("full" if failure.status_code == 409 and "up to" in str(failure.detail) else "failed", team)
        except (KeyError, TypeError):
            log.warning("Notion gave an unknown answer to the connection")
            return back("failed", team)
        store.chosen(team)
        log.info("%s connected Notion to the team %s", user, team)
        return back(str(found), team)


def revoke(send, token):
    """After disconnecting, the key stops working in Notion too. When Notion does not answer, it is already deleted here."""
    try:
        ask(send, "revoke", {"token": token})
    except HTTPException as error:
        log.warning("Notion did not confirm that the key is revoked: %s", re.sub(r"\s+", " ", str(error.detail))[:200])
