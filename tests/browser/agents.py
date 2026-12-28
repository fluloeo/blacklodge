"""Members: people, the log, and agents with their tokens from the page MCP access."""

import json
import re
import urllib.error
import urllib.request

from tests.browser.frame import REACH, check, eventually, same


def works(site, token):
    """Which tools the token gives, or None when it is refused."""
    request = urllib.request.Request(
        f"{site.url}/api/v2/workspaces/{site.team}/mcp",
        method="POST",
        data=json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).encode(),
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "Authorization": "Bearer " + token,
        },
    )
    try:
        with urllib.request.urlopen(request) as answer:
            text = answer.read().decode()
    except urllib.error.HTTPError as error:
        same(error.code, 401, "a refused token")
        return None
    return [tool["name"] for tool in json.loads(text[text.index("{") :])["result"]["tools"]]


def row(site, name):
    return site.page.locator(".agents li").filter(has=site.page.get_by_text(name, exact=True))


def choose(site, name, item):
    site.press(row(site, name).locator(".person-menu"))
    site.menu(item)


def connect(site, name, *allowed):
    page = site.open("#mcp")
    page.get_by_label("Name of the agent").fill(name)
    for right in allowed:
        page.get_by_label(right).check()
    page.get_by_role("button", name="Create token").click()
    return page.get_by_label("MCP token").input_value()


@check("agents")
def life_of_an_agent(site):
    page = site.open("#mcp")
    assert page.get_by_role("button", name="Create token").is_disabled(), "an agent without a name"
    assert page.get_by_label("Delete in these sections").is_disabled(), "deleting without any section"
    token = connect(site, "Checked agent", "Edit tasks", "Delete in these sections")
    assert token.startswith("rsmcp_"), "the token is shown"
    tools = works(site, token)
    assert "task_add" in tools and "library_md_set" not in tools, tools
    page.get_by_role("button", name="Done").click()
    same(page.get_by_label("MCP token").count(), 0, "the token is hidden")

    page = site.open("#members")
    page.get_by_role("button", name="Agents").click()
    line = row(site, "Checked agent")
    text = line.inner_text()
    assert "Last here just now" in text and "Tasks, Deleting" in text and "Yours" in text, text
    choose(site, "Checked agent", "Pause")
    line.get_by_text("Paused", exact=True).wait_for()
    same(works(site, token), None, "a paused agent")
    choose(site, "Checked agent", "Resume")
    eventually(lambda: works(site, token) is not None, True, "it works again")

    choose(site, "Checked agent", "Rights…")
    page.get_by_role("dialog").get_by_label("Edit the library").check()
    page.get_by_role("dialog").get_by_role("button", name="Save").click()
    eventually(lambda: "Library" in line.inner_text() and "library_md_set" in works(site, token), True, "a new right")
    choose(site, "Checked agent", "Rename…")
    page.get_by_role("dialog").locator("input").fill("Renamed agent")
    page.get_by_role("dialog").get_by_role("button", name="Save").click()
    row(site, "Renamed agent").wait_for()

    choose(site, "Renamed agent", "Disconnect…")
    page.get_by_role("dialog").get_by_role("button", name="Cancel").click()
    assert works(site, token), "Cancel changes nothing"
    choose(site, "Renamed agent", "Disconnect…")
    page.get_by_role("dialog").get_by_role("button", name="Disconnect").click()
    eventually(row(site, "Renamed agent").count, 0, "it leaves the list")
    same(works(site, token), None, "a disconnected agent")
    site.healthy()


@check("agents", expect=(403,))
def agent_of_another_person(site):
    """An administrator only takes rights away: the agent acts in the name of the person who connected it."""
    issued = site.api("POST", "/mcp-grants", {"label": "Agent of another", "can_update_tasks": True}, user="donna")
    page = site.open("#members")
    page.get_by_role("button", name="Agents").click()
    assert "Connected by" in row(site, "Agent of another").inner_text()
    choose(site, "Agent of another", "Rights…")
    dialog = page.get_by_role("dialog")
    assert dialog.get_by_label("Edit Notion").is_disabled(), "a right that it did not have"
    dialog.get_by_label("Edit tasks").uncheck()
    dialog.get_by_role("button", name="Save").click()
    eventually(lambda: "Only reads" in row(site, "Agent of another").inner_text(), True, "the right is gone")
    assert "task_add" not in works(site, issued["token"])
    site.healthy()


@check("agents", phone=True, theme="light")
def on_the_phone(site):
    connect(site, "Agent with a very long name that does not fit into one line of a telephone at all, really")
    for place in ("#mcp", "#members"):
        page = site.open(place)
        if place == "#members":
            page.get_by_role("button", name="Agents").click()
        page.locator(".agents li").first.wait_for()
        same(
            page.evaluate(REACH, ".agent-rights .blacklodge-check,.agents .person-menu,.mcp-address button"),
            [],
            "small for a finger in " + place,
        )
        site.healthy()


@check("agents")
def people_and_the_log(site):
    """Short words instead of long dates, columns that stand under each other, and a log that can be read."""
    task = site.new_task("Seen in the log")
    site.api("PATCH", f"/tasks/{task['id']}", {"done": True, "revision": task["revision"]})
    page = site.open("#members")
    people = page.locator(".members.people li")
    active = [person for person in site.api("GET", "/members") if person["active"]]
    eventually(people.count, len(active), "people")
    columns = page.evaluate("""() => [...document.querySelectorAll('.members.people li')].map(row =>
        [...row.children].map(cell => Math.round(cell.getBoundingClientRect().x)).slice(0, 3))""")
    same([row for row in columns if row != columns[0]], [], "columns")
    assert "here just now" in people.filter(has_text="Owner").inner_text()
    page.get_by_role("button", name="Audit log").click()
    log = page.locator(".log")
    log.first.locator("li", has_text="finished a task").filter(has_text="Seen in the log").first.wait_for()
    assert log.first.locator("summary").inner_text().startswith("Today")
    zone = page.evaluate("Intl.DateTimeFormat().resolvedOptions().timeZone")
    days = site.api("GET", "/events/days?zone=" + zone)
    same(log.count(), len(days), "a block for every day")
    same(page.locator(".log[open]").count(), 1, "only the latest day is open")
    # The other days are asked for when they are opened.
    asked = []
    page.on("request", lambda request: asked.append(request.url) if "/events?" in request.url else None)
    for index in range(1, min(4, len(days))):
        log.nth(index).locator("summary").click()
        log.nth(index).locator("li").first.wait_for()
        same(len(asked), index, "requests")
    text = "\n".join(log.all_inner_texts())
    assert not re.search(r"[0-9a-f]{8}-[0-9a-f]{4}|opened workspace|\d:\d\d:\d\d", text), text[:600]
    visits = [
        (event["actor"], event["happened_at"][:10])
        for event in site.api("GET", "/events")
        if event["action"] == "opened workspace"
    ]
    assert 0 < len(visits) <= 3 * len(active), visits
    site.healthy()


@check("agents")
def every_member_connects_an_agent(site):
    """Not only the owner: a usual member does it from the menu under the name, and the owner sees it."""
    same(
        next(person["role"] for person in site.api("GET", "/members") if person["user_id"] == "audrey"),
        "member",
        "the role of this person",
    )
    site.context.add_cookies([{"name": "u", "value": "audrey", "url": site.url}])
    page = site.open()
    page.locator(".header-menu summary").last.click()
    page.get_by_role("button", name="MCP access").click()
    page.get_by_label("Name of the agent").fill("Agent of a member")
    page.get_by_label("Edit tasks").check()
    page.get_by_role("button", name="Create token").click()
    token = page.get_by_label("MCP token").input_value()
    assert "task_add" in works(site, token)
    page.get_by_role("button", name="Done").click()
    choose(site, "Agent of a member", "Rename…")
    page.keyboard.press("Escape")
    seen = next(agent for agent in site.api("GET", "/mcp-grants") if agent["label"] == "Agent of a member")
    same((seen["user_id"], seen["mine"]), ("audrey", False), "the owner sees whose it is")
    site.healthy()


@check("agents")
def passkeys_and_other_devices(site):
    """The window of passkeys. The sign-in itself is played here, tests/browser_access.py has the real one."""
    page, sent = site.page, []
    keys = [
        {"id": "mac", "label": "Mac", "created_at": 1765000000000, "used_at": 1766000000000},
        {"id": "phone", "label": "iPhone", "created_at": 1765000000000, "used_at": None},
    ]

    def answer(route):
        body = route.request.post_data_json
        sent.append((route.request.url.split("/auth/")[1], body))
        keys[:] = [key for key in keys if key["id"] != body.get("id")]
        route.fulfill(json={"passkeys": keys})

    page.route("**/auth/**", answer)
    site.open()
    page.locator(".header-menu summary").last.click()
    page.get_by_role("button", name="Passkeys…").click()
    window = page.get_by_role("dialog", name="Passkeys")
    eventually(window.locator("li").count, 2, "the keys")
    window.locator("li", has_text="iPhone").get_by_role("button", name="Remove").click()
    same(len(sent), 1, "it asks first")
    window.get_by_role("button", name="Remove?").click()
    eventually(window.locator("li").count, 1, "one key less")
    site.toast("Other devices that signed in with it are signed out")
    window.get_by_role("button", name="Sign out other devices").click()
    same(len(sent), 2, "it asks here too")
    window.get_by_role("button", name="Sign them all out?").click()
    site.toast("Other devices are signed out")
    same(sent, [("passkey/list", {}), ("passkey/delete", {"id": "phone"}), ("logout", {"others": True})], "requests")
    site.healthy()
