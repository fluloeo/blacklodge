"""The page of the sign-in in a browser, with a made-up Notion and a made-up device for passkeys."""

import os
import sys
import tempfile
import threading
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
import server as s

INSIDE = """<!DOCTYPE html><title>Inside</title><button id="add">Add a passkey</button><button id="leave">Sign out</button><p id="said"></p>
<script>
const decode = text => Uint8Array.from(atob(text.replace(/-/g, '+').replace(/_/g, '/')), c => c.charCodeAt(0));
const encode = buffer => btoa(String.fromCharCode(...new Uint8Array(buffer))).replace(/\\+/g, '-').replace(/\\//g, '_').replace(/=+$/, '');
const post = async (path, body) => (await fetch('/auth/' + path, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)})).json();
add.onclick = async () => {
  const options = await post('passkey/register/options', {});
  const key = await navigator.credentials.create({publicKey: {...options, challenge: decode(options.challenge), user: {...options.user, id: decode(options.user.id)}}});
  const answer = await post('passkey/register', {label: 'Test', response: {
    clientDataJSON: encode(key.response.clientDataJSON), attestationObject: encode(key.response.attestationObject)}});
  said.textContent = answer.error ?? answer.passkeys.map(key => key.label).join();
};
leave.onclick = async () => { await post('logout', {}); location.replace('/' + location.hash); };
</script>"""  # what the pages of the site do with a passkey, without the site


class LocalLogin(s.Handler):
    def redirect(self, location, headers=()):
        if location.startswith("https://api.notion.com/v1/oauth/authorize?"):
            state = parse_qs(urlparse(location).query)["state"][0]
            location = "/auth/notion/callback?code=test&state=" + state
        super().redirect(location, headers)

    def do_GET(self):
        if self.path.startswith("/workspace/"):
            return self.send_bytes(200, INSIDE.encode(), "text/html; charset=utf-8")
        super().do_GET()

    def log_message(self, *args):
        pass


def exercise(browser, base):
    context = browser.new_context(locale="en-US")
    page = context.new_page()
    page.set_default_timeout(5000)
    errors = []
    context.on("weberror", lambda e: errors.append(str(e.error)))
    client = context.new_cdp_session(page)
    client.send("WebAuthn.enable")
    client.send(
        "WebAuthn.addVirtualAuthenticator",
        {
            "options": {
                "protocol": "ctap2",
                "transport": "internal",
                "hasResidentKey": True,
                "hasUserVerification": True,
                "isUserVerified": True,
                "automaticPresenceSimulation": True,
            }
        },
    )
    page.goto(base + "/#library")
    assert page.locator("#gate").is_visible()
    page.locator("#notion").click()
    page.wait_for_url(base + "/workspace/#library")
    page.locator("#add").click()
    page.locator("#said", has_text="Test").wait_for()
    page.goto(base + "/")  # whoever is signed in does not see the sign-in again
    page.wait_for_url(base + "/workspace/")
    page.locator("#leave").click()
    page.locator("#gate").wait_for()

    page.set_viewport_size({"width": 390, "height": 844})
    page.goto(base + "/?again#roadmap")
    page.locator("#passkey").click()
    page.wait_for_url(base + "/workspace/#roadmap")
    page.locator("#leave").click()
    page.locator("#gate").wait_for()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert not errors, errors
    context.close()


def slow_notion(browser, base, locale, opening, failed):
    """A phone on which Notion does not open: every tap is answered, and taps do not start the way over."""
    context = browser.new_context(viewport={"width": 384, "height": 700}, is_mobile=True, has_touch=True, locale=locale)
    page = context.new_page()
    page.set_default_timeout(5000)
    page.clock.install()
    asked = []
    # 204 leaves the page where it is, as an app that took the link does
    page.route("**/auth/notion/login*", lambda r: (asked.append(1), r.fulfill(status=204)))
    page.goto(base + "/")
    page.wait_for_timeout(2600)  # the signs arrive by a CSS animation, which the clock above does not move
    notion, words = page.locator("#notion"), page.locator("#message")
    busy = page.locator("#notion[aria-busy]")

    def tap():
        box = notion.bounding_box()
        page.touchscreen.tap(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)

    for _ in range(3):
        tap()
        assert words.inner_text() == opening and busy.count() == 1
        page.clock.run_for(1000)
    assert len(asked) == 1, asked
    page.clock.run_for(3000)
    assert failed in words.inner_text() and not busy.count()
    box = words.bounding_box()
    assert box["x"] >= 0 and box["x"] + box["width"] <= 384 and box["y"] + box["height"] <= 700

    tap()  # after the advice a tap counts again
    assert words.inner_text() == opening and len(asked) == 2
    page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")  # back from the Notion app
    assert failed in words.inner_text() and not busy.count()

    tap()
    page.evaluate("dispatchEvent(new PageTransitionEvent('pageshow', {persisted: true}))")  # back from Notion
    assert failed in words.inner_text() and not busy.count()

    tap()
    page.wait_for_timeout(300)  # the answer 204 has come
    page.reload()  # as Chrome on an iPhone does after a first tap that led nowhere
    assert failed in words.inner_text() and not busy.count()
    page.reload()
    assert words.inner_text() == ""
    page.goto(base + "/?auth_error=not_member")  # the longest message and the hint never meet
    page.wait_for_timeout(2600)
    for size in ((384, 700), (360, 640), (320, 568), (780, 340), (568, 320), (1280, 760)):
        page.set_viewport_size({"width": size[0], "height": size[1]})
        above, below = words.bounding_box(), page.locator("#hint").bounding_box()
        keys = page.locator(".entry").bounding_box()
        assert keys["y"] + keys["height"] <= above["y"] and above["y"] + above["height"] <= below["y"], (
            size,
            keys,
            above,
            below,
        )
        assert below["x"] >= 0 and below["x"] + below["width"] <= size[0] and below["y"] + below["height"] <= size[1], (
            size
        )
    context.close()


def main():
    user = {"id": "test", "type": "person", "name": "Test Member"}
    with (
        tempfile.TemporaryDirectory() as tmp,
        patch.multiple(
            s,
            DB_PATH=str(Path(tmp) / "test.db"),
            NOTION_CLIENT_ID="test",
            NOTION_TOKEN="test",
            NOTION_CLIENT_SECRET="test",
            PUBLIC_URL="",
            oauth_exchange=lambda *_: {"owner": {"user": user}},
            notion_call=lambda path: {"results": [user]},
        ),
        s.ThreadingHTTPServer(("127.0.0.1", 0), LocalLogin) as httpd,
        sync_playwright() as pw,
    ):
        s.init_db()
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        try:
            browser = pw.chromium.launch(channel=os.environ.get("BROWSER_CHANNEL") or None)
            exercise(browser, f"http://localhost:{httpd.server_port}")
            for words in (
                ("en-US", "Opening Notion…", "Notion did not open"),
                ("ru-RU", "Открываю Notion…", "Notion не открылся"),
            ):
                slow_notion(browser, f"http://localhost:{httpd.server_port}", *words)
            browser.close()
        finally:
            httpd.shutdown()


if __name__ == "__main__":
    main()
