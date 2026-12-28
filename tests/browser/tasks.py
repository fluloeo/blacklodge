"""Tasks and meetings: the page Countdown."""

import re
import time
from uuid import uuid4

from tests.browser.frame import REACH, check, eventually, same

HOUR = 3600000


def column(site, name):
    return site.page.locator(".task-person").filter(
        has=site.page.locator("h3 > span", has_text=re.compile("^" + re.escape(name)))
    )


def row(site, title):
    return site.page.locator(".task-row").filter(has=site.page.locator(".task-title", has_text=title))


def ready(site, place=""):
    site.open(place)
    site.page.locator(".tasks-section").wait_for()


def calendar(site):
    site.page.locator(".meeting-open").click()
    site.page.locator(".calendar-dialog .days").wait_for()


def journal(site):
    """What was before is on the page of the team, for its owner and admins."""
    same(site.page.locator(".checkpoint-history").count(), 0, "nothing of it on the main page")
    site.open("#members")
    site.page.get_by_role("button", name="Meetings", exact=True).click()
    site.page.locator(".checkpoint-history").first.wait_for()


def whole_journal(site):
    """The page shows the latest meetings, the rest is behind one button."""
    journal(site)
    past = [item for item in site.api("GET", "/meetings") if item["status"] != "active"]
    more = site.page.locator(".checkpoint-history").get_by_text("Show all")
    same(more.count(), int(len(past) > 5), "Show all")
    if len(past) > 5:
        same(site.page.locator(".journal details").count(), 5, "the latest meetings")
        more.click()


@check("tasks")
def page_shows_what_the_server_has(site):
    people = site.api("GET", "/task-assignees")
    active = site.meeting()["id"]
    for person in people:
        site.new_task("Own of " + person["name"], [person["id"]])
    site.new_task("For two", [person["id"] for person in people[:2]])
    site.new_task("For all", [person["id"] for person in people])
    ready(site)
    everyone = {person["id"] for person in people}
    tasks = [task for task in site.api("GET", "/tasks") if task["meeting_id"] == active]
    who = {task["id"]: {task["assignee_user_id"], *(helper["id"] for helper in task["helpers"])} for task in tasks}
    for person in people:
        mine = [task for task in tasks if person["id"] in who[task["id"]] and who[task["id"]] != everyone]
        same(
            sorted(column(site, person["name"]).locator(".task-title").all_inner_texts()),
            sorted(task["title"] for task in mine),
            person["name"],
        )
        same(
            column(site, person["name"]).locator("h3 small").inner_text(),
            f"{sum(task['done'] for task in mine)} of {len(mine)}",
        )
    same(column(site, "Everyone").locator(".task-title").all_inner_texts(), ["For all"])
    past = [item for item in site.api("GET", "/meetings") if item["status"] != "active"]
    whole_journal(site)
    same(site.page.locator(".journal details").count(), len(past), "journal")
    site.healthy()


@check("tasks")
def add_a_task(site):
    ready(site)
    for person in site.api("GET", "/task-assignees"):
        field = column(site, person["name"]).get_by_label("New task for " + person["name"])
        title = f"  New <b>one</b> & “two” 😀 {person['name']}  "
        field.fill(title)
        field.press("Enter")
        field.press("Enter")  # a second press must not make a second task
        eventually(lambda: site.tasks().get(title.strip(), {}).get("assignee_user_id"), person["id"], "owner")
        eventually(field.input_value, "", "field")
        eventually(lambda: column(site, person["name"]).locator(".task-title", has_text=title.strip()).count(), 1)
        same(sum(task["title"] == title.strip() for task in site.api("GET", "/tasks")), 1, "copies")
        before = len(site.tasks())
        field.fill("   ")
        field.press("Enter")
        site.idle()
        same(len(site.tasks()), before, "empty task")
    field.fill("x" * 400)
    same(len(field.input_value()), 300, "longest title")


@check("tasks")
def edit_a_title(site):
    site.new_task("Edit me")
    ready(site)
    row(site, "Edit me").locator(".inline-text").click()
    field = site.page.locator(".inline-field")
    field.fill("Edited by Enter")
    field.press("Enter")
    eventually(lambda: "Edited by Enter" in site.tasks(), True)
    row(site, "Edited by Enter").locator(".inline-text").click()
    field.fill("Must not stay")
    field.press("Escape")
    row(site, "Edited by Enter").locator(".inline-text").wait_for()
    site.idle(1200)
    same("Must not stay" in site.tasks(), False, "Esc")
    row(site, "Edited by Enter").locator(".inline-text").click()
    field.fill("Edited by leaving")
    site.page.locator(".task-person h3 > span").first.click()
    eventually(lambda: "Edited by leaving" in site.tasks(), True)
    row(site, "Edited by leaving").locator(".inline-text").click()
    field.fill("")
    field.press("Enter")
    row(site, "Edited by leaving").locator(".inline-text").wait_for()
    same("Edited by leaving" in site.tasks(), True, "empty title")
    row(site, "Edited by leaving").locator(".inline-text").press("Enter")  # from the keyboard
    field.fill(r"Loss $\frac{a}{b}$ and 5$")
    field.press("Enter")
    row(site, "Loss").locator(".katex").wait_for()
    site.page.reload()
    row(site, "Loss").locator(".katex").wait_for()


@check("tasks")
def tick_a_task(site):
    people = [person["id"] for person in site.api("GET", "/task-assignees")]
    site.new_task("Tick own")
    site.new_task("Tick shared", people[:2])
    ready(site)
    for title, rows in (("Tick own", 1), ("Tick shared", 2)):
        same(row(site, title).count(), rows, title)
        for done in (True, False, True):
            row(site, title).first.locator(".blacklodge-check").click()
            eventually(lambda: site.tasks()[title]["done"], done, title)
            eventually(
                lambda: [box.is_checked() for box in row(site, title).locator(".blacklodge-check").all()],
                [done] * rows,
                "all rows",
            )
            eventually(
                lambda: [item["done"] for stage in site.stages() for item in stage["items"] if item["text"] == title],
                [done],
                "Roadmap",
            )
    own = row(site, "Tick own").locator(".blacklodge-check")
    own.dblclick()
    site.idle(1200)
    same(own.is_checked(), site.tasks()["Tick own"]["done"], "after a double click")


@check("tasks")
def choose_people(site):
    people = site.api("GET", "/task-assignees")
    names, ids = [person["name"] for person in people], [person["id"] for person in people]
    task = site.new_task("Give me", ids[:1])
    who = lambda: sorted(
        filter(
            None,
            [
                site.tasks()["Give me"]["assignee_user_id"],
                *(helper["id"] for helper in site.tasks()["Give me"]["helpers"]),
            ],
        )
    )
    ready(site)
    button = lambda: row(site, "Give me").first.locator("button.person-tags")
    site.press(button())
    site.menu(names[1])
    site.page.keyboard.press("Escape")
    eventually(who, sorted(ids[:2]), "two people")
    for name in names[:2]:
        eventually(column(site, name).locator(".task-title", has_text="Give me").count, 1, name)
    site.press(button())
    site.menu("Everyone")
    site.page.locator(".task-person h3 > span").first.click()
    eventually(who, sorted(ids), "everyone")
    eventually(lambda: column(site, "Everyone").locator(".task-title", has_text="Give me").count(), 1, "group Everyone")
    same(row(site, "Give me").count(), 1, "rows")
    site.press(button())
    site.menu("Everyone")
    site.page.keyboard.press("Escape")
    eventually(who, [], "nobody")
    eventually(lambda: column(site, "Unassigned").locator(".task-title", has_text="Give me").count(), 1, "Unassigned")
    site.press(button())
    site.page.keyboard.press("ArrowDown")
    site.page.keyboard.press("Enter")
    site.page.keyboard.press("Tab")
    eventually(who, sorted(ids[:1]), "from the keyboard")
    # The row goes to the column of the person. Press it only when it is there.
    eventually(column(site, names[0]).locator(".task-title", has_text="Give me").count, 1, "its new column")
    site.press(button())
    site.page.keyboard.press("Escape")
    same(site.page.evaluate("document.activeElement.className"), "person-tags", "focus comes back to the button")
    assert task


@check("tasks")
def delete_a_task(site):
    site.new_task("Delete me")
    site.new_task("Keep me")
    ready(site)
    button = row(site, "Delete me").locator(".remove")
    button.click()
    eventually(button.inner_text, "Delete?")
    site.idle(3300)
    same(button.inner_text(), "×", "the question goes away")
    same("Delete me" in site.tasks(), True, "one press")
    button.click()
    button.click()
    eventually(lambda: "Delete me" in site.tasks(), False)
    eventually(row(site, "Delete me").count, 0)
    same("Keep me" in site.tasks(), True)
    same(
        [item["text"] for stage in site.stages() for item in stage["items"] if item["text"] == "Delete me"],
        [],
        "Roadmap",
    )


@check("tasks")
def materials_from_the_library(site):
    task = site.new_task("With an article")
    paper = max(site.library()["papers"], key=lambda paper: paper["pdf_size"] or 0)
    ready(site)
    line = row(site, "With an article")
    line.get_by_text("Materials", exact=True).click()
    field = line.get_by_label("Find a paper or a document")
    field.fill(paper["title"][:25])
    line.locator(".task-found button", has_text=paper["title"]).first.click()
    read = lambda: [item["id"] for item in site.api("GET", f"/tasks/{task['id']}/materials")["papers"]]
    eventually(read, [paper["id"]], "linked")
    eventually(field.input_value, "", "field")
    field.fill("совсем ничего такого")
    line.get_by_text("Nothing in the library").wait_for()
    field.press("Escape")
    same(field.input_value(), "", "Esc clears")
    line.locator(".task-materials li button.link").click()
    site.page.locator(".article h2", has_text=paper["title"][:30]).wait_for()
    same(site.page.url.split("#")[1], f"library/{paper['id']}", "address")
    site.page.locator(".article ul button", has_text="With an article").click()
    line = row(site, "With an article")
    line.locator(".task-materials li").wait_for()  # back at the task, its materials are open
    line.locator(".task-materials .remove").click()
    line.locator(".task-materials .remove").click()
    eventually(read, [], "removed")
    eventually(line.locator(".task-links li").count, 0, "nothing to show")
    same(paper["id"] in [item["id"] for item in site.library()["papers"]], True, "still in the library")


@check("tasks", expect=(413, 415, 502))
def a_paper_does_not_turn_into_a_link_by_itself(site):
    """Only a page without a PDF is attached as a link at once. A paper that did not come is for the person to decide."""
    task, page = site.new_task("With a link"), site.page
    links = lambda: [link["url"] for link in site.api("GET", f"/tasks/{task['id']}/materials")["links"]]
    answer = {}
    page.route(re.compile(r"/library/link$"), lambda route: route.fulfill(status=answer["code"], json=answer["body"]))
    ready(site)
    line = row(site, "With a link")
    line.get_by_text("Materials", exact=True).click()
    field = line.get_by_label("Find a paper or a document")
    for code, reason in ((413, "The PDF is larger than 60 MB"), (502, "The site answered 403")):
        answer.update(code=code, body={"detail": reason})
        field.fill(f"https://example.org/{code}.pdf")
        field.press("Enter")
        site.toast(f"The paper is not added. {reason}")
        same((links(), field.input_value()), ([], f"https://example.org/{code}.pdf"), "nothing is attached instead")
    page.locator(".toasts").get_by_text("Attach the link").click()
    eventually(links, ["https://example.org/502.pdf"], "attached when it is asked for")
    eventually(field.input_value, "", "the line is empty again")
    answer.update(code=415, body={"detail": "This link opens a web page, not a PDF"})
    field.fill("https://example.org/page")
    field.press("Enter")
    site.toast("There is no PDF, so the link itself is attached")
    eventually(lambda: sorted(links()), ["https://example.org/502.pdf", "https://example.org/page"], "a page is a link")


@check("tasks")
def materials_documents_and_files(site):
    task = site.new_task("With files")
    ready(site)
    line = row(site, "With files")
    line.get_by_text("Materials", exact=True).click()
    line.get_by_text("+ New .md").click()
    site.page.locator(".mde-ta").fill("# From a task\n\nText $x^2$")
    read = lambda: site.api("GET", f"/tasks/{task['id']}/materials")
    eventually(lambda: [paper["title"] for paper in read()["papers"]], ["From a task"], "document", 8)
    site.page.get_by_label("Back").click()
    line.locator(".task-materials li button.link", has_text="From a task").click()
    eventually(lambda: "Text $x^2$" in site.page.locator(".mde-ta").input_value(), True, "opened again")
    site.page.keyboard.press("Escape")
    eventually(site.page.locator(".mde-ta").count, 0, "Esc closes the editor")
    line.locator("input[type=file]").set_input_files(
        {"name": "Отчёт 1.md", "mimeType": "text/markdown", "buffer": "Привет".encode()}
    )
    eventually(lambda: [report["filename"] for report in read()["reports"]], ["Отчёт 1.md"], "file")
    with site.page.expect_download() as download:
        line.get_by_label("Download Отчёт 1.md").click()
    same(
        (download.value.suggested_filename, open(download.value.path(), encoding="utf-8").read()),
        ("Отчёт 1.md", "Привет"),
        "download",
    )
    line.get_by_label("Delete the file Отчёт 1.md").click()
    line.locator(".task-materials .remove.ask").click()
    eventually(lambda: read()["reports"], [], "file removed")


def closes_and_shows(site):
    """The window closes by the cross and by Esc, and what was added stays in sight, also after a reload."""
    name = "With things to read" + (" on the phone" if site.page.viewport_size["width"] < 600 else "")
    task = site.new_task(name)
    paper = max(site.library()["papers"], key=lambda paper: paper["pdf_size"] or 0)
    ready(site)
    page, line = site.page, row(site, name)
    press = lambda target: target.tap() if page.evaluate("matchMedia('(pointer:coarse)').matches") else target.click()
    window, links = line.locator(".task-materials"), line.locator(".task-links li")
    same(links.count(), 0)
    press(line.get_by_text("Materials", exact=True))
    line.get_by_label("Find a paper or a document").fill(paper["title"][:25])
    press(line.locator(".task-found button", has_text=paper["title"]).first)
    window.locator("li button.link").wait_for()
    press(line.get_by_label("Close materials"))
    eventually(window.count, 0, "the cross closes it")
    links.get_by_text(paper["title"], exact=True).wait_for()
    page.reload()
    links.get_by_text(paper["title"], exact=True).wait_for()
    site.healthy()

    press(line.locator(".task-tools").get_by_text("Materials", exact=True))
    field = line.get_by_label("Find a paper or a document")
    field.fill("visual")
    found = line.locator(".task-found ul button span")
    found.first.wait_for()
    first = found.all_inner_texts()
    site.idle(1200)
    same(found.all_inner_texts()[: len(first)], first, "what is found by meaning goes below")
    field.press("Escape")
    same((field.input_value(), window.count()), ("", 1), "the first Esc clears the words")
    field.press("Escape")
    eventually(window.count, 0, "the second one closes")
    for number in range(4):
        site.page.request.put(
            f"{site.url}/api/v2/workspaces/{site.team}/tasks/{task['id']}/reports/{uuid4()}?filename=File {number}.md",
            headers={"Content-Type": "text/markdown"},
            data="x",
        )
    page.reload()
    links.last.wait_for()
    same((links.count(), links.locator(".rest").inner_text()), (1, "+4"), "only one is seen")
    press(links.locator(".rest"))
    window.get_by_text("File 3.md").wait_for()
    press(line.get_by_label("Close materials"))
    press(links.get_by_text(paper["title"], exact=True))
    page.locator(".article h2", has_text=paper["title"][:30]).wait_for()


check("tasks")(closes_and_shows)


@check("tasks", phone=True)
def press_where_the_menu_was(site):
    """While something is typed the menu is hidden. The press that leaves the field must not fall on the menu that returns."""
    site.new_task("Pressed under the menu")
    ready(site)
    page, line = site.page, row(site, "Pressed under the menu")
    line.locator(".task-tools").get_by_text("Materials", exact=True).tap()
    menu = page.locator(".rail").bounding_box()
    line.get_by_label("Find a paper or a document").fill("visual")
    found = line.locator(".task-found ul button").first
    found.wait_for()
    site.idle(900)
    middle = menu["y"] + menu["height"] / 2
    found.evaluate(
        "(element, y) => { const box = element.getBoundingClientRect(); scrollBy(0, box.y + box.height / 2 - y) }",
        middle,
    )
    site.idle()
    page.touchscreen.tap(menu["x"] + menu["width"] / 2, middle)
    line.locator(".task-materials li button.link").wait_for()
    page.locator(".rail").wait_for()


@check("tasks", phone=True)
def closes_and_shows_on_the_phone(site):
    closes_and_shows(site)


@check("tasks", expect=(400, 413, 415, 422))
def materials_wrong_file(site):
    task = site.new_task("Wrong file")
    ready(site)
    line = row(site, "Wrong file")
    line.get_by_text("Materials", exact=True).click()
    line.get_by_text("Attach a file").wait_for()
    line.locator("input[type=file]").set_input_files(
        {"name": "broken.md", "mimeType": "text/markdown", "buffer": b"\xff\xfe\x00bad"}
    )
    site.toast()
    same(site.api("GET", f"/tasks/{task['id']}/materials")["reports"], [], "broken file")


@check("tasks")
def tasks_are_on_roadmap_by_themselves(site):
    site.new_task("On the road")
    assert any(item["text"] == "On the road" for stage in site.stages() for item in stage["items"]), "not on Roadmap"
    ready(site)
    same(row(site, "On the road").get_by_text(re.compile("roadmap", re.I)).count(), 0, "no buttons about it")
    item = next(item for stage in site.stages() for item in stage["items"] if item["text"] == "On the road")
    site.api("DELETE", f"/roadmap/items/{item['id']}", {"state": item["state"]})
    ready(site)
    row(site, "On the road").get_by_text("To roadmap").click()
    site.toast("In the roadmap now")
    eventually(row(site, "On the road").get_by_text("To roadmap").count, 0, "there again")
    # A task that was not done stays with its past meeting, and the journal offers the same.
    meeting = site.meeting()
    site.api("POST", f"/meetings/{meeting['id']}/finish")
    if any(item["text"] == "On the road" for stage in site.stages() for item in stage["items"]):
        item = next(item for stage in site.stages() for item in stage["items"] if item["text"] == "On the road")
        site.api("DELETE", f"/roadmap/items/{item['id']}", {"state": item["state"]})
    site.open("#members")
    site.page.get_by_role("button", name="Meetings", exact=True).click()
    site.page.locator(".journal summary").first.click()
    row(site, "On the road").get_by_text("To roadmap").click()
    site.toast("In the roadmap now")
    assert any(item["text"] == "On the road" for stage in site.stages() for item in stage["items"]), (
        "not from the journal"
    )
    site.api("POST", f"/meetings/{meeting['id']}/reopen")  # the next checks need the meeting


@check("tasks", phone=True)
def a_result_goes_on_after_a_look_elsewhere(site):
    """On a phone the browser goes to the background while the field keeps the focus. What is typed after that is saved too."""
    task = site.new_task("Written in two sittings")
    page, result = site.page, lambda: site.api("GET", f"/tasks/{task['id']}/result")["text"]
    site.open()
    row(site, "Written in two sittings").get_by_text("Materials", exact=True).click()
    window = row(site, "Written in two sittings").locator(".task-materials")
    window.get_by_text("What came out of it").click()
    field = window.get_by_label("Result")
    field.fill("Half")
    hide = """hidden => { Object.defineProperty(document, 'hidden', {value: hidden, configurable: true})
        document.dispatchEvent(new Event('visibilitychange')) }"""
    page.evaluate(hide, True)
    eventually(result, "Half", "saved when the page is left")
    site.idle()
    page.evaluate(hide, False)
    field.fill("Half and the rest")
    field.press("Enter")
    eventually(result, "Half and the rest", "saved after the return")
    site.healthy()


@check("tasks")
def result_from_a_file(site):
    """The editor of a result takes an .md file. The text that was there stays in History."""
    task = site.new_task("Result from a file")
    page, result = site.page, lambda: site.api("GET", f"/tasks/{task['id']}/result")
    site.api("PUT", f"/tasks/{task['id']}/result", {"text": "# Written by hand\n\nIt must not be lost.", "revision": 0})
    ready(site)
    row(site, "Result from a file").get_by_text("Written by hand").click()
    page.locator(".mde [data-v=write]").click()
    page.locator(".mde-ta").press("End")
    page.locator(".mde-ta").press_sequentially(" and more")
    send = lambda name, data: page.locator(".mde [data-k=file]").set_input_files(
        {"name": name, "mimeType": "text/markdown", "buffer": data}
    )
    send("broken.md", b"\xff\xfe\x00bad")
    page.locator(".mde-st", has_text="not a text file").wait_for()
    with page.expect_file_chooser() as chooser:
        page.locator(".mde [data-k=up]").click()
    chooser.value.set_files(
        {"name": "report.md", "mimeType": "text/markdown", "buffer": "# Отчёт\n\n$E=mc^2$\n".encode()}
    )
    page.locator(".mde-st", has_text="The former text is in History").wait_for()
    same(result()["text"].strip(), "# Отчёт\n\n$E=mc^2$", "the text of the file")
    versions = site.api("GET", f"/tasks/{task['id']}/result/versions")
    old = [
        site.api("GET", f"/tasks/{task['id']}/result/versions/{item['revision']}")["text"]
        for item in versions
        if not item["current"]
    ]
    assert any("and more" in text and "must not be lost" in text for text in old), old
    site.healthy()


@check("tasks", expect=(409,))
def nothing_goes_that_was_not_seen(site):
    """Between the two presses somebody else adds a file, or unpins the point."""
    site.new_task("Seen without a file")
    task = site.tasks()["Seen without a file"]
    item = next(item for stage in site.stages() for item in stage["items"] if item["task_id"] == task["id"])
    site.api("DELETE", f"/roadmap/items/{item['id']}", {"state": item["state"]})
    ready(site)
    line = row(site, "Seen without a file")
    line.hover()
    line.locator(".remove").first.click()
    site.api(
        "PUT", f"/tasks/{task['id']}/links/6c1f4a52-0d5e-4b8e-9b0e-2f3c8f1f7a12", {"url": "https://github.com/team/new"}
    )
    line.locator(".remove.ask").click()
    site.toast("Nothing was deleted")
    line.locator(".task-links", has_text="github.com/team/new").wait_for()

    site.new_task("Pinned for a moment")
    task = site.tasks()["Pinned for a moment"]
    item = next(item for stage in site.stages() for item in stage["items"] if item["task_id"] == task["id"])
    site.api("POST", f"/roadmap/items/{item['id']}/pin", {"pinned": True})
    ready(site)
    line = row(site, "Pinned for a moment")
    line.hover()
    line.locator(".remove").first.click()
    site.api("POST", f"/roadmap/items/{item['id']}/pin", {"pinned": False})
    line.get_by_text("Only from here?").click()
    site.toast("it would be nowhere")
    assert "Pinned for a moment" in site.tasks()


@check("tasks")
def materials_are_there_at_once(site):
    site.new_task("Opened quickly")
    task = site.tasks()["Opened quickly"]
    site.api(
        "PUT",
        f"/tasks/{task['id']}/links/6c1f4a52-0d5e-4b8e-9b0e-2f3c8f1f7a13",
        {"url": "https://github.com/team/fast"},
    )
    ready(site)
    page = site.page
    held = []
    for address in ("**/materials", "**/result", "**/library"):
        page.route(address, lambda route: held.append(route))
    line = row(site, "Opened quickly")
    line.get_by_role("button", name="Materials").click()
    window = line.locator(".task-materials")
    window.locator("a", has_text="github.com/team/fast").wait_for(timeout=1500)
    window.get_by_text("What came out of it").click()
    same(window.locator("[role=status]").count(), 0, "nothing is waited for")
    eventually(lambda: len(held), 3)
    for route in held:
        route.continue_()
    for address in ("**/materials", "**/result", "**/library"):
        page.unroute(address)
    window.get_by_label("Result").fill("Pressed early")  # it opened by itself when the text came
    window.get_by_label("Result").press("Enter")
    eventually(lambda: site.api("GET", f"/tasks/{task['id']}/result")["text"], "Pressed early", "saved")


@check("tasks", expect=(409, 503))
def what_is_pressed_is_seen_at_once(site):
    """People and ticks do not wait for the network. After a refusal the page shows what is saved."""
    site.new_task("Quick hands", ["demo"])
    ready(site)
    page = site.page
    held = []
    page.route("**/tasks/**", lambda route: held.append(route))
    first = row(site, "Quick hands").first
    first.get_by_label("Quick hands", exact=True).first.click()
    page.locator(".task-row.done", has_text="Quick hands").first.wait_for(timeout=1000)
    eventually(lambda: len(held), 1)
    held.pop().continue_()
    eventually(lambda: site.tasks()["Quick hands"]["done"], True, "saved")
    site.idle(600)
    others = [person for person in site.api("GET", "/task-assignees") if person["id"] != "demo"]
    row(site, "Quick hands").first.get_by_label(re.compile("^People:")).click()
    page.locator(".menu").get_by_text(others[0]["name"], exact=True).click()
    page.keyboard.press("Escape")
    eventually(lambda: row(site, "Quick hands").count(), 2, "in both columns at once")
    eventually(lambda: len(held), 1)
    held.pop().fulfill(status=503, json={"detail": "Not now"})
    site.toast("Not now")
    eventually(lambda: row(site, "Quick hands").count(), 1, "as it is saved")
    same(site.tasks()["Quick hands"]["helpers"], [], "nothing was saved")
    page.unroute("**/tasks/**")


@check("tasks")
def without_a_connection_nothing_looks_saved(site):
    """The write fails, and the lists do not come either: the page still shows what is saved."""
    site.new_task("No connection", ["demo"])
    ready(site)
    page, other = site.page, next(person for person in site.api("GET", "/task-assignees") if person["id"] != "demo")
    mine = row(site, "No connection")
    site.context.set_offline(True)
    mine.first.get_by_label("No connection", exact=True).first.click()
    site.toast()
    eventually(lambda: page.locator(".task-row.done", has_text="No connection").count(), 0, "not ticked")
    mine.first.get_by_label(re.compile("^People:")).click()
    page.locator(".menu").get_by_text(other["name"], exact=True).click()
    page.keyboard.press("Escape")
    site.idle(900)
    eventually(lambda: mine.count(), 1, "not given to anybody else")
    page.locator("[role=alert]").first.wait_for()
    site.context.set_offline(False)
    page.locator("[role=alert]").first.wait_for(state="hidden", timeout=3000)  # it looks again by itself


@check("tasks")
def a_document_stays_open(site):
    """Somebody else changes the task while its result is being written."""
    task = site.new_task("Being written", ["demo"])
    ready(site)
    page, mine = site.page, row(site, "Being written").first
    mine.get_by_text("Materials", exact=True).click()
    mine.locator(".task-outcome .quiet").click()
    field = page.locator("dialog.full-window textarea")
    field.fill("# What came out\n\nThe first lines")
    eventually(lambda: site.api("GET", f"/tasks/{task['id']}/result")["text"][:6], "# What", "saved")
    page.evaluate("document.activeElement.blur()")
    paper = site.library()["papers"][0]
    site.api("PATCH", f"/tasks/{task['id']}", {"done": True, "revision": task["revision"]}, user="donna")
    site.api("PUT", f"/tasks/{task['id']}/papers/{paper['id']}", user="donna")
    page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    page.locator(".task-row.done", has_text="Being written").first.wait_for(state="attached")
    site.idle(600)
    same((field.count(), field.input_value()[:6]), (1, "# What"), "the document is still open")
    page.keyboard.press("Escape")
    field.wait_for(state="hidden")
    mine.locator(".task-materials li", has_text=paper["title"]).wait_for()  # and the materials are the present ones


@check("tasks")
def tabs_are_full_at_once(site):
    """The other tabs are read quietly while the first one is looked at, and none of them waits for the network."""
    site.new_task("Seen on every tab")
    ready(site)
    page = site.page
    page.wait_for_load_state("networkidle")
    page.wait_for_timeout(2500)
    page.wait_for_load_state("networkidle")
    held = []
    page.route("**/api/v2/**", lambda route: held.append(route))
    for name, there in (
        ("Library", ".paper-list li"),
        ("Graph", ".star"),
        ("Roadmap", ".roadmap-node"),
        ("Tasks", ".task-people .task-row"),
    ):
        page.evaluate(
            "view => { location.hash = view }",
            {"Tasks": "", "Library": "library", "Graph": "graph", "Roadmap": "roadmap"}[name],
        )
        page.locator(there).first.wait_for(timeout=1500)
        same(page.get_by_text("Loading", exact=False).count(), 0, name + " waits for nothing")
    for route in held:
        route.continue_()
    page.unroute("**/api/v2/**")
    row(site, "Seen on every tab").wait_for()


@check("tasks")
def calendar_moves_the_meeting(site):
    ready(site)
    first = site.meeting()
    calendar(site)
    page = site.page
    same(page.locator(".calendar-dialog .btn.pri").inner_text(), "Already set for this time")
    month = page.locator(".cal .mon").inner_text()
    page.get_by_label("Next month").click()
    eventually(lambda: page.locator(".cal .mon").inner_text() != month, True, "next month")
    page.locator(".days .d", has_text=re.compile("^17$")).click()
    hours = lambda: [item.inner_text() for item in page.locator(".cal .tv b").all()]
    before = hours()
    for label in ("Hour later", "Hour later", "Hour earlier", "Minutes later", "Minutes later", "Minutes earlier"):
        page.get_by_label(label, exact=True).click()
    total = (int(before[0]) * 60 + int(before[1]) + 75) % 1440
    same(hours(), [f"{total // 60:02}", f"{total % 60:02}"], "time")
    label = page.locator(".calendar-dialog .btn.pri").inner_text()
    page.locator(".calendar-dialog .btn.pri").click()
    eventually(lambda: site.meeting()["scheduled_at"] != first["scheduled_at"], True, "moved")
    same(site.meeting()["id"], first["id"], "the same meeting")
    page.get_by_text("Undo reschedule").wait_for()
    page.get_by_label("Close").click()
    day = re.search(r"\d+ \w+", label).group()
    eventually(lambda: day in page.locator(".meeting-widget .when").inner_text(), True, label)
    journal(site)
    same(
        page.locator(".checkpoint-history").first.locator("ol li").count(),
        len(site.meeting()["reschedules"]),
        "Reschedules",
    )
    ready(site)
    calendar(site)
    page.get_by_text("Undo reschedule").click()
    eventually(lambda: site.meeting()["scheduled_at"], first["scheduled_at"], "undone")
    page.get_by_text("let the dream decide").click()
    assert re.match("Move to|Already", page.locator(".calendar-dialog .btn.pri").inner_text())
    page.keyboard.press("Escape")
    eventually(page.locator(".calendar-dialog").count, 0, "Esc")
    same(site.meeting()["scheduled_at"], first["scheduled_at"], "a dream does not save itself")


@check("tasks")
def calendar_past_is_closed(site):
    ready(site)
    calendar(site)
    page = site.page
    for _ in range(14):
        if page.get_by_label("Previous month").is_disabled():
            break
        page.get_by_label("Previous month").click()
    same(page.get_by_label("Previous month").is_disabled(), True, "months before this one")
    today = int(page.evaluate("new Date().getDate()"))
    days = {int(day.inner_text()): day.is_disabled() for day in page.locator(".days .d").all()}
    same([day for day, closed in days.items() if closed], [day for day in days if day < today], "closed days")
    page.locator(".days .d", has_text=re.compile(f"^{today}$")).click()
    for _ in range(24):
        if "passed" in page.locator(".calendar-dialog .btn.pri").inner_text():
            break
        page.get_by_label("Hour earlier", exact=True).click()
    same(page.locator(".calendar-dialog .btn.pri").is_disabled(), True, "an hour that has passed")


@check("tasks")
def start_over(site):
    old = site.meeting()
    site.new_task("Done before")
    site.new_task("Not yet", ["demo", "donna"])
    task = site.tasks()["Done before"]
    site.api("PATCH", f"/tasks/{task['id']}", {"done": True, "revision": task["revision"]})
    ready(site)
    calendar(site)
    site.page.get_by_label("Next month").click()
    site.page.locator(".days .d", has_text=re.compile("^20$")).click()
    button = site.page.locator(".calendar-dialog .acts .btn").nth(1)
    button.click()
    same(site.meeting()["id"], old["id"], "one press")
    button.click()
    eventually(lambda: site.meeting()["id"] != old["id"], True, "a new meeting")
    site.toast("came along")
    site.page.get_by_label("Close").click()
    tasks = site.tasks()
    same((tasks["Done before"]["meeting_id"], tasks["Not yet"]["meeting_id"]), (old["id"], site.meeting()["id"]))
    same(row(site, "Not yet").count(), 2, "in both columns")
    journal(site)
    site.page.locator(".checkpoint-history details summary").first.click()
    entry = site.page.locator(".checkpoint-history details").first
    entry.get_by_text("Done before").wait_for()
    stages = {
        stage["meeting_id"]: [item["text"] for item in stage["items"]] for stage in site.stages() if stage["meeting_id"]
    }
    assert "Done before" in stages[old["id"]] and "Not yet" in stages[site.meeting()["id"]], stages


@check("tasks")
def journal_ticks_and_moves(site):
    meetings = site.api("GET", "/meetings")
    ready(site)
    page = site.page
    whole_journal(site)
    entries = page.locator(".checkpoint-history details")
    tasks = site.api("GET", "/tasks")
    for index, meeting in enumerate(item for item in meetings if item["status"] != "active"):
        mine = [task for task in tasks if task["meeting_id"] == meeting["id"]]
        entries.nth(index).locator("summary").click()
        same(entries.nth(index).locator(".task-row").count(), len(mine), f"tasks of meeting {meeting['id']}")
        if mine:
            assert (
                f"{sum(task['done'] for task in mine)} of {len(mine)}"
                in entries.nth(index).locator("summary").inner_text()
            )
    left = next(
        (task for task in tasks if not task["done"] and task["meeting_id"] not in (None, site.meeting()["id"])), None
    )
    if left:
        line = page.locator(f"#task-{left['id']}")
        line.get_by_text("Move to active checkpoint").click()
        eventually(lambda: site.tasks()[left["title"]]["meeting_id"], site.meeting()["id"], "moved")
        ready(site)
        page.locator(".task-people .task-title", has_text=left["title"][:40]).first.wait_for()


@check("tasks")
def a_link_to_a_task_of_a_past_meeting(site):
    """The journal is not on the main page, but an article still leads to its task."""
    old, paper = site.meeting(), site.library()["papers"][0]
    site.new_task("Read before")
    task = site.tasks()["Read before"]
    site.api("PUT", f"/tasks/{task['id']}/papers/{paper['id']}")
    site.api("PATCH", f"/tasks/{task['id']}", {"done": True, "revision": site.tasks()["Read before"]["revision"]})
    site.api("POST", f"/meetings/{old['id']}/replace", {"scheduled_at": old["scheduled_at"] + 24 * HOUR})
    same(site.tasks()["Read before"]["meeting_id"], old["id"], "it stays with its meeting")
    site.open(f"#library/{paper['id']}")
    site.page.get_by_role("button", name="Read before").click()
    card = site.page.locator(".from-before")
    card.locator(".task-title", has_text="Read before").wait_for()
    assert card.locator("h3").inner_text().startswith("Meeting of "), card.inner_text()
    site.healthy()


@check("tasks")
def delete_a_journal_entry(site):
    old = site.meeting()
    site.new_task("Goes with the entry")
    task = site.tasks()["Goes with the entry"]
    site.api("PATCH", f"/tasks/{task['id']}", {"done": True, "revision": task["revision"]})
    site.api("POST", f"/meetings/{old['id']}/replace", {"scheduled_at": old["scheduled_at"] + 24 * HOUR})
    ready(site)
    page = site.page
    whole_journal(site)
    same(page.locator(".journal > li > .remove").count(), 0, "no single press deletes the journal")
    page.get_by_role("button", name="Clean the journal").click()
    window = page.locator(".journal-cleaner")
    window.locator("li").first.wait_for()
    past = [item for item in site.api("GET", "/meetings") if item["status"] != "active"]
    same(window.locator("li").count(), len(past), "every past meeting")
    entry = window.locator("li").first
    assert "stay on Roadmap" in entry.inner_text(), entry.inner_text()
    entry.locator(".remove").click()
    entry.locator(".remove.ask").click()
    eventually(lambda: old["id"] in [item["id"] for item in site.api("GET", "/meetings")], False)
    kept = site.tasks()["Goes with the entry"]
    same(kept["meeting_id"], None, "what was done stays on Roadmap")
    eventually(lambda: window.locator("li").count(), len(past) - 1)
    window.get_by_role("button", name="Delete all past meetings").click()
    window.locator(".ask").click()
    window.locator("p", has_text="The journal is empty").wait_for()
    same([item["status"] for item in site.api("GET", "/meetings")], ["active"], "only the next meeting is left")


@check("tasks")
def finish_a_meeting(site):
    meeting = site.meeting()
    site.new_task("Left for later")
    soon = int(time.time() * 1000) + 10 * 60000
    site.api("PATCH", f"/meetings/{meeting['id']}", {"expected_at": meeting["scheduled_at"], "scheduled_at": soon})
    ready(site)
    page = site.page
    page.get_by_text("It happened").click()
    site.toast("You woke up")
    same(site.meeting(), None, "finished")
    page.get_by_text("Quiet for now").wait_for()
    same(page.locator(".meeting-widget .lbl").inner_text(), "Nothing scheduled")
    page.locator(".toasts button", has_text="Undo").click()
    eventually(lambda: (site.meeting() or {}).get("id"), meeting["id"], "taken back")
    page.get_by_text("It happened").click()
    eventually(site.meeting, None)
    calendar(site)
    page.get_by_label("Next month").click()
    page.locator(".days .d", has_text=re.compile("^15$")).click()
    page.locator(".calendar-dialog .btn.pri").click()
    eventually(lambda: site.meeting() is not None, True, "the next one")
    page.get_by_label("Close").click()
    journal(site)
    page.locator(".checkpoint-history details summary").first.click()
    row(site, "Left for later").get_by_text("Move to active checkpoint").click()
    eventually(lambda: site.tasks()["Left for later"]["meeting_id"], site.meeting()["id"], "moved")


@check("tasks")
def meeting_that_is_going_on(site):
    meeting = site.meeting()
    site.api(
        "PATCH",
        f"/meetings/{meeting['id']}",
        {"expected_at": meeting["scheduled_at"], "scheduled_at": int(time.time() * 1000) + 2500},
    )
    ready(site)
    site.page.locator(".meeting-widget.live").wait_for()
    assert "happening" in site.page.locator(".meeting-widget .lbl").inner_text()


@check("tasks")
def reschedules_in_their_order(site):
    """From the first date to the one that the meeting has now."""
    dates = [site.meeting()["scheduled_at"]]
    for days in (3, 1, 5):
        meeting = site.meeting()
        dates.append(meeting["scheduled_at"] + days * 24 * HOUR)
        site.api(
            "PATCH", f"/meetings/{meeting['id']}", {"scheduled_at": dates[-1], "expected_at": meeting["scheduled_at"]}
        )
    ready(site)
    journal(site)
    line = site.page.locator(".history .moves").first
    said = lambda text: [int(day) for day in re.findall(r"(\d+) [A-Z][a-z]{2}, ", text)]
    day = lambda date: site.page.evaluate("date => new Date(date).getDate()", date)
    same(said(line.inner_text())[-4:], [day(date) for date in dates], "the line of dates")
    same(
        said(" ".join(line.locator("s").all_inner_texts()))[-3:],
        [day(date) for date in dates[:-1]],
        "former dates are crossed out",
    )


@check("tasks", expect=(409,))
def people_without_an_account(site):
    ready(site)
    page = site.page

    def name(text):
        page.locator("dialog input").fill(text)
        page.locator("dialog button[type=submit]").click()

    def add(text):
        site.open("#members")
        page.get_by_text("+ Add a person").click()
        name(text)

    same(page.get_by_text("+ Add a person").count(), 0, "people are added in Members")
    add("Новый Человек")
    page.locator(".members").get_by_text("Новый Человек", exact=True).wait_for()
    add("новый человек")
    page.get_by_text("already has a person").wait_for()
    ready(site)
    column(site, "Новый Человек").wait_for()
    field = column(site, "Новый Человек").get_by_label("New task for Новый Человек")
    field.fill("Для новенького")
    field.press("Enter")
    row(site, "Для новенького").wait_for()
    options = lambda title: page.get_by_label(title + ": options")
    options("Новый Человек").click()
    site.menu("Rename…")
    name("Гость")
    column(site, "Гость").wait_for()
    options("Гость").click()
    site.menu("Link to a member…")
    page.get_by_label("Member: Choose a member").click()
    member = next(person for person in site.api("GET", "/task-assignees") if person["invited"])
    site.menu(member["name"])
    page.locator("dialog button", has_text=re.compile("^Link$")).click()
    eventually(lambda: site.tasks()["Для новенького"]["assignee_user_id"], member["id"], "linked")
    eventually(column(site, "Гость").count, 0, "the column goes away")
    add("Уйдёт")
    page.locator(".members").get_by_text("Уйдёт", exact=True).wait_for()
    ready(site)
    options("Уйдёт").click()
    site.menu("Remove…")
    page.locator("dialog button", has_text=re.compile("^Remove$")).click()
    eventually(column(site, "Уйдёт").count, 0, "removed")


@check("tasks")
def curator_has_no_column(site):
    """Members: Make curator. The person keeps the rights and leaves the main page and the lists of people."""
    person = next(member for member in site.api("GET", "/members") if member["role"] == "member" and member["active"])
    left = {task["title"] for task in site.tasks().values() if task["assignee_user_id"] == person["user_id"]}
    site.new_task("Common work")
    ready(site)
    page = site.page
    before = page.locator(".task-people h3").count()
    column(site, person["name"]).wait_for()

    def make(role):
        site.open("#members")
        page.get_by_label(person["name"] + ": options").click()
        site.menu("Make " + role)
        page.locator(".people li", has_text=person["name"]).get_by_text(role.capitalize(), exact=True).wait_for()

    make("curator")
    ready(site)
    row(site, "Common work").wait_for()
    if not left:
        same(
            (column(site, person["name"]).count(), page.locator(".task-people h3").count()),
            (0, before - 1),
            "no column",
        )
    row(site, "Common work").hover()
    row(site, "Common work").locator("button.person-tags").first.click()
    page.locator(".menu").wait_for()
    same(page.locator(".menu").get_by_text(person["name"], exact=True).count(), 0, "not offered for a task")
    page.keyboard.press("Escape")
    make("member")
    ready(site)
    column(site, person["name"]).wait_for()


@check("tasks", expect=(401,))
def guest_goes_to_the_sign_in(site):
    """No page with a link in between, and after the sign-in the same place opens."""
    page, seen = site.page, []
    answer = lambda route: route.fulfill(
        status=401, content_type="application/json", body='{"detail":"Sign in to access this workspace"}'
    )
    page.route("**/api/v2/**", answer)
    page.route(site.url + "/", lambda route: route.fulfill(content_type="text/html", body="<title>The sign-in</title>"))
    page.on("framenavigated", lambda frame: seen.append(frame.url))
    page.goto(f"{site.url}/workspace/?team={site.team}#library")
    page.wait_for_url(site.url + "/#workspace")
    same((page.title(), len(seen)), ("The sign-in", 2), "straight to the sign-in")
    page.unroute("**/api/v2/**")
    page.goto(site.url + "/workspace/")
    page.wait_for_url("**/workspace/?team=*#library")
    # Two answers that disagree must not send the page round and round.
    page.route("**/api/v2/**", answer)
    page.reload()
    page.get_by_text("Sign in to open your teams.").wait_for()
    same(page.get_by_role("link", name="Sign in").get_attribute("href"), "/#workspace", "the way by hand")


@check("tasks", expect=(409,))
def two_tabs(site):
    task = site.new_task("Seen by both")
    ready(site)
    site.api(
        "PATCH", f"/tasks/{task['id']}/title", {"title": "Changed by Alice", "revision": task["revision"]}, user="donna"
    )
    row(site, "Seen by both").locator(".inline-text").click()
    field = site.page.locator(".inline-field")
    field.fill("My own words")
    field.press("Enter")
    site.toast()
    same("Changed by Alice" in site.tasks(), True, "the other text is safe")
    same(field.input_value() if field.count() else None, "My own words", "my text is not lost")
    field.press("Escape")
    site.page.reload()
    row(site, "Changed by Alice").wait_for()


@check("tasks")
def text_survives_a_lost_connection(site):
    site.new_task("Before the tunnel")
    ready(site)
    row(site, "Before the tunnel").locator(".inline-text").click()
    site.context.set_offline(True)
    site.page.locator(".inline-field").fill("Typed in the tunnel")
    site.idle(600)
    site.context.set_offline(False)
    site.problems.clear()
    ready(site)
    eventually(lambda: "Typed in the tunnel" in site.tasks(), True, "came back", 9)
    site.problems[:] = [problem for problem in site.problems if "ERR_INTERNET" not in str(problem)]


@check("tasks", phone=True)
def phone(site):
    site.new_task("A long task on the phone " + "with many words " * 10, ["demo", "donna", "audrey"])
    site.new_task("Short")
    ready(site)
    site.healthy()
    page = site.page
    small = page.evaluate(REACH, ".task-row button, .task-row input, .task-row a")
    same(small, [], "too small to press")
    journal(site)
    same(page.evaluate(REACH, ".checkpoint-history summary"), [], "too small to press in the journal")
    site.healthy()
    ready(site)
    row(site, "Short").locator("button.person-tags").tap()
    box = page.locator(".menu").bounding_box()
    assert box["x"] >= 0 and box["x"] + box["width"] <= 390 and box["y"] >= 0 and box["y"] + box["height"] <= 844, box
    page.keyboard.press("Escape")
    page.locator(".meeting-open").tap()
    box = page.locator(".calendar-dialog").bounding_box()
    assert box["x"] >= 0 and box["x"] + box["width"] <= 390 and box["y"] >= 0 and box["y"] + box["height"] <= 844, box
    site.healthy()


@check("tasks")
def theme_button(site):
    ready(site)
    theme = lambda: site.page.evaluate("document.documentElement.dataset.theme")
    same(theme(), "dark")
    site.page.locator(".theme-button").click()
    same(theme(), "light")
    site.page.reload()
    same(theme(), "light", "after a reload")
    site.page.locator(".theme-button").click()
    same(theme(), "dark")


@check("tasks")
def the_team_gets_another_name(site):
    """The owner renames the team in its menu, and the whole name is seen on the phone too."""
    ready(site)
    page, label = site.page, site.page.locator(".account-label").first
    before = label.inner_text()

    def rename(name):
        page.locator(".account summary").first.click()
        page.get_by_text("Rename team…").click()
        page.locator("dialog input").fill(name)
        page.locator("dialog button[type=submit]").click()
        eventually(label.inner_text, name)

    rename("Interpretability")
    page.set_viewport_size({"width": 390, "height": 844})
    site.idle(300)
    same(label.evaluate("label => label.scrollWidth <= label.clientWidth"), True, "the whole name")
    site.healthy()
    rename(before)
