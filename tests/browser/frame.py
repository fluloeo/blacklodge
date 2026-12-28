"""A small frame for browser checks: every check gets a clean browser, the server is the truth, and errors are collected."""

import json
import os
import re
import sys
import time
import traceback
import urllib.error
import urllib.request

CHECKS = {}
# The height that answers to a finger, which can be more than the picture.
REACH = """selector => [...document.querySelectorAll(selector)].filter(element => element.checkVisibility() && element.getBoundingClientRect().height > 0).map(element => {
  element.scrollIntoView({ block: 'center' })
  const box = element.getBoundingClientRect(), x = box.x + Math.min(box.width / 2, 30), y = box.y + box.height / 2
  const reach = way => { let far = 0; while (far < 30 && element.contains(document.elementFromPoint(x, y + way * (far + 1)))) far++; return far }
  return [reach(-1) + reach(1) + 1, (element.getAttribute('aria-label') || element.innerText || element.className).slice(0, 40)]
}).filter(([height]) => height < 28)"""
NAMELESS = """() => {
  const seen = element => { const box = element.getBoundingClientRect(); return box.width > 0 && box.height > 0 && getComputedStyle(element).visibility !== 'hidden' }
  const named = element => (element.getAttribute('aria-label') || element.title || element.textContent || element.placeholder || element.labels?.[0]?.textContent || '').trim()
  const ids = [...document.querySelectorAll('[id]')].map(element => element.id)
  return { nameless: [...document.querySelectorAll('button,a[href],input:not([type=file]),textarea,select')].filter(element => seen(element) && !element.closest('[aria-hidden=true]') && !named(element)).map(element => element.outerHTML.slice(0, 120)),
    twice: ids.filter((id, index) => ids.indexOf(id) !== index), wide: document.documentElement.scrollWidth - innerWidth }
}"""


def check(area, *, phone=False, theme="dark", expect=()):
    """expect: statuses of the server that are right here, such as 409 for a conflict."""

    def add(function):
        CHECKS.setdefault(area, []).append((function, phone, theme, set(expect)))
        return function

    return add


def eventually(read, wanted, what="", timeout=5):
    end = time.time() + timeout
    while True:
        try:
            value = read()
        except Exception as error:
            value = error
        if value == wanted:
            return value
        if time.time() > end:
            raise AssertionError(f"{what}: {value!r} instead of {wanted!r}"[:600])
        time.sleep(0.08)


def same(value, wanted, what=""):
    assert value == wanted, f"{what}: {value!r} instead of {wanted!r}"[:600]


class Site:
    def __init__(self, context, url, team, user="demo"):
        self.context, self.url, self.team, self.user = context, url, team, user
        self.problems, self.page = [], None

    def new_page(self):
        page = self.context.new_page()
        page.set_default_timeout(5000)
        page.on("pageerror", lambda error: self.problems.append(("page", str(error)[:300])))
        page.on(
            "console",
            lambda text: (
                self.problems.append(("console", text.text[:300]))
                if text.type == "error" and "Failed to load resource" not in text.text
                else None
            ),
        )
        page.on(
            "response",
            lambda answer: (
                self.problems.append(
                    (answer.status, answer.request.method + " " + answer.url.replace(self.url, "")[:200])
                )
                if answer.status >= 400
                else None
            ),
        )
        return page

    def open(self, place="", page=None):
        page = page or self.page
        page.goto("about:blank")
        page.goto(f"{self.url}/workspace/?team={self.team}{place}")
        page.locator(".rail").wait_for()
        return page

    def raw(self, method, path, body=None, user=None):
        request = urllib.request.Request(
            f"{self.url}/api/v2/workspaces/{self.team}{path}",
            method=method,
            data=None if method == "GET" else json.dumps({} if body is None else body).encode(),
            headers={"Content-Type": "application/json", "Cookie": "u=" + (user or self.user)},
        )
        with urllib.request.urlopen(request) as answer:
            return answer.read(), answer.headers

    def api(self, method, path, body=None, user=None):
        content = self.raw(method, path, body, user)[0]
        return json.loads(content) if content else None

    # what the server has
    def tasks(self):
        return {task["title"]: task for task in self.api("GET", "/tasks")}

    def meeting(self):
        return next((item for item in self.api("GET", "/meetings") if item["status"] == "active"), None)

    def stages(self):
        return self.api("GET", "/roadmap")

    def library(self):
        return self.api("GET", "/library")

    def new_task(self, title, people=("demo",), meeting=None):
        from uuid import uuid4

        return self.api(
            "POST",
            "/tasks",
            {
                "id": str(uuid4()),
                "title": title,
                "assignee_ids": list(people),
                "meeting_id": meeting or self.meeting()["id"],
            },
        )

    # the page
    def toast(self, part=""):
        self.page.locator(".toasts .toast", has_text=part).first.wait_for()
        return self.page.locator(".toasts").inner_text()

    def menu(self, name):
        self.page.locator(".menu").get_by_text(name, exact=True).click()

    def press(self, target):
        """Scroll first and press when the page rests: a menu closes when the page scrolls under it."""
        target.scroll_into_view_if_needed()
        self.idle(200)
        target.click()

    def idle(self, time=350):
        self.page.wait_for_timeout(time)

    def healthy(self):
        found = self.page.evaluate(NAMELESS)
        same(found["nameless"], [], "controls without a name")
        same(found["twice"], [], "the same id twice")
        assert found["wide"] <= 0, f"the page is wider than the screen by {found['wide']}"


def run(area, url, team, shots, only=""):
    from playwright.sync_api import sync_playwright

    if not re.match(r"http://(127\.0\.0\.1|localhost):\d+$", url):
        sys.exit("These checks change and delete data. They run only on a local copy.")
    failed, started = 0, time.time()
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel=os.environ.get("BROWSER_CHANNEL", "chrome") or None)
        for function, phone, theme, expect in CHECKS[area]:
            name = function.__name__
            if only and only not in name:
                continue
            context = browser.new_context(
                viewport={"width": 390, "height": 844} if phone else {"width": 1360, "height": 900},
                is_mobile=phone,
                has_touch=phone,
                color_scheme=theme,
                locale="en-US",
                timezone_id="Europe/Moscow",
                accept_downloads=True,
                permissions=["clipboard-read", "clipboard-write"],
            )
            context.add_cookies([{"name": "u", "value": "demo", "url": url}])
            site = Site(context, url, team)
            site.page = site.new_page()
            begun, trouble = time.time(), []
            try:
                function(site)
            except Exception as error:
                line = next(
                    (
                        frame
                        for frame in reversed(traceback.extract_tb(error.__traceback__))
                        if "tests/browser" in frame.filename and not frame.filename.endswith("frame.py")
                    ),
                    None,
                )
                trouble.append(f"line {line.lineno if line else '?'}: {str(error)[:700]}")
            seen = [problem for problem in site.problems if problem[0] not in expect]
            trouble += [f"{kind}: {text}" for kind, text in dict.fromkeys(seen)][:6]
            if trouble:
                failed += 1
                try:
                    site.page.screenshot(path=shots / f"{area}_{name}.png")
                except Exception:
                    pass
            print(
                ("FAIL " if trouble else "ok   ")
                + f"{area}.{name} {time.time() - begun:.1f}s"
                + "".join("\n     " + item.replace("\n", "\n     ") for item in trouble),
                flush=True,
            )
            context.close()
        browser.close()
    print(f"{area}: {failed} failed, {time.time() - started:.0f}s", flush=True)
    return failed
