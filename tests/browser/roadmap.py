"""Roadmap: the road, the stages and their points."""

from tests.browser.frame import check, eventually, same


def ready(site):
    site.open("#roadmap")
    site.page.locator(".roadmap-node").first.wait_for()


def pick(site, title):
    site.page.locator(".roadmap-node").filter(has=site.page.get_by_text(title, exact=True)).first.click()
    site.page.locator(".roadmap-detail h2", has_text=title).wait_for()
    site.idle(600)  # the page glides to the opened stage, and gliding closes menus


def stage_of(site, title):
    return next((stage for stage in site.stages() if stage["title"] == title), None)


def new_stage(site, title, points=(), status="next"):
    from uuid import uuid4

    stage = site.api("POST", "/roadmap/stages", {"title": title, "status": status, "request_id": str(uuid4())})["id"]
    for text in points:
        site.api("POST", f"/roadmap/stages/{stage}/items", {"text": text})
    return stage


def point(site, text):
    return site.page.locator(".roadmap-points .task-row").filter(has=site.page.locator(".task-title", has_text=text))


@check("roadmap")
def every_stage_shows_what_the_server_has(site):
    ready(site)
    stages, page = site.stages(), site.page
    same(page.locator(".roadmap-node strong").all_inner_texts(), [stage["title"] for stage in stages], "stages")
    count = lambda status: sum(stage["status"] == status for stage in stages)
    same(
        page.locator(".page-title small").inner_text(),
        f"{count('done')} done · {count('now')} in progress · {count('next')} ahead",
    )
    for index, stage in enumerate(stages):
        node = page.locator(".roadmap-node").nth(index)
        node.click()
        detail = page.locator(".roadmap-detail")
        eventually(detail.locator("h2").inner_text, stage["title"])
        same(detail.locator(".roadmap-points .task-row").count(), len(stage["items"]), stage["title"])
        same(
            [box.is_checked() for box in detail.locator(".roadmap-points .blacklodge-check").all()],
            [item["done"] for item in stage["items"]],
            "ticks of " + stage["title"],
        )
        if stage["items"]:
            assert f"{sum(item['done'] for item in stage['items'])}/{len(stage['items'])}" in node.inner_text()
        if stage["period"]:
            assert stage["period"] in node.inner_text()
        same(detail.locator("> p").count(), int(bool(stage["note"])), "note of " + stage["title"])
        same(detail.locator(".katex-error").count(), 0, "formulas of " + stage["title"])
        site.healthy()
    page.locator(".roadmap-node").nth(len(stages) - 1).click()
    eventually(page.locator(".roadmap-detail").count, 0, "a second press closes")
    page.locator(".roadmap-node").first.click()
    page.keyboard.press("Escape")
    eventually(page.locator(".roadmap-detail").count, 0, "Esc closes")


def captions(site):
    """Names of stages must not lie on one another or leave the screen."""
    return site.page.evaluate("""() => {
      const boxes = [...document.querySelectorAll('.roadmap-caption')].map(element => [element.innerText.split('\\n')[0], element.getBoundingClientRect()]), found = []
      boxes.forEach(([name, a], i) => { if (a.left < 0 || a.right > innerWidth) found.push(name + ' leaves the screen')
        boxes.slice(i + 1).forEach(([other, b]) => { if (Math.min(a.right, b.right) - Math.max(a.left, b.left) > 2 && Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top) > 2) found.push(name + ' / ' + other) }) })
      return found }""")


@check("roadmap")
def names_do_not_overlap(site):
    new_stage(site, "Очень длинное название этапа, которое занимает несколько строк на карте дороги", status="now")
    ready(site)
    found = {}
    for width in (1680, 1360, 1100, 900, 760, 620, 520, 390, 320):
        site.page.set_viewport_size({"width": width, "height": 900})
        site.idle(250)
        if wrong := captions(site):
            found[width] = wrong
        if (wide := site.page.evaluate("document.documentElement.scrollWidth - innerWidth")) > 0:
            found[f"{width} wide"] = wide
    same(found, {})


@check("roadmap")
def add_a_stage(site):
    ready(site)
    page = site.page
    page.get_by_text("+ Add stage").click()
    submit = page.locator(".roadmap-editor button[type=submit]")
    same(submit.is_disabled(), True, "without a title")
    page.get_by_label("Title").fill("  Новый этап  ")
    page.locator(".roadmap-editor .segments").get_by_role("button", name="In progress").click()
    page.get_by_label("Period").fill("январь 2027")
    page.get_by_label("Notes").fill("Проверить $\\alpha$ и **не** терять текст")
    submit.click()
    eventually(page.locator(".roadmap-editor").count, 0)
    stage = stage_of(site, "Новый этап")
    same(
        (stage["status"], stage["period"], stage["note"]),
        ("now", "январь 2027", "Проверить $\\alpha$ и **не** терять текст"),
    )
    page.locator(".roadmap-detail h2", has_text="Новый этап").wait_for()  # it is open at once
    page.locator(".roadmap-detail .katex").wait_for()
    page.get_by_text("+ Add stage").click()
    page.get_by_label("Title").fill("Не сохранять")
    answers = []
    page.on("dialog", lambda dialog: (answers.append(dialog.message), dialog.accept()))
    page.keyboard.press("Escape")
    eventually(page.locator(".roadmap-editor").count, 0)
    same((len(answers), stage_of(site, "Не сохранять")), (1, None), "asks before losing the text")


@check("roadmap")
def edit_a_stage(site):
    new_stage(site, "Править", ["Пункт"])
    ready(site)
    page = site.page
    pick(site, "Править")
    page.get_by_text("Edit stage").click()
    page.get_by_label("Title").fill("Поправлен")
    eventually(lambda: stage_of(site, "Поправлен") is not None, True, "saves itself")
    page.get_by_label("Period").fill("осень")
    page.get_by_label("Notes").fill("Заметка")
    page.locator(".roadmap-editor .segments").get_by_role("button", name="Done").click()
    page.keyboard.press("Escape")  # closing saves the last letters
    eventually(
        lambda: [stage_of(site, "Поправлен")[key] for key in ("status", "period", "note")], ["done", "осень", "Заметка"]
    )
    page.locator(".roadmap-detail h2", has_text="Поправлен").wait_for()
    page.get_by_text("Edit stage").click()
    page.get_by_label("Title").fill("")
    same(page.locator(".roadmap-editor button[type=submit]").is_disabled(), True, "empty title")
    page.keyboard.press("Escape")
    site.idle()
    same(stage_of(site, "Поправлен") is not None, True, "the old title stays")


@check("roadmap", expect=(409,))
def edit_a_stage_in_two_tabs(site):
    new_stage(site, "Вдвоём")
    ready(site)
    page = site.page
    pick(site, "Вдвоём")
    page.get_by_text("Edit stage").click()
    stage = stage_of(site, "Вдвоём")
    site.api(
        "PATCH",
        f"/roadmap/stages/{stage['id']}",
        {"title": "Текст Алисы", "status": "next", "period": "", "note": "", "revision": stage["revision"]},
        user="donna",
    )
    page.get_by_label("Notes").fill("Моя заметка")
    page.get_by_text("Someone else changed this stage").wait_for()
    same(stage_of(site, "Текст Алисы")["note"], "", "not overwritten")
    page.get_by_text("Keep my text").click()
    eventually(
        lambda: [(stage["title"], stage["note"]) for stage in site.stages() if stage["note"] == "Моя заметка"],
        [("Вдвоём", "Моя заметка")],
    )
    stage = stage_of(site, "Вдвоём")
    site.api(
        "PATCH",
        f"/roadmap/stages/{stage['id']}",
        {"title": "Снова Алиса", "status": "next", "period": "", "note": "", "revision": stage["revision"]},
        user="donna",
    )
    page.get_by_label("Notes").fill("Ещё")
    page.get_by_text("Take the new text").click()
    same(page.get_by_label("Title").input_value(), "Снова Алиса")
    page.keyboard.press("Escape")
    site.idle()
    same(stage_of(site, "Снова Алиса")["note"], "")


@check("roadmap")
def move_a_stage(site):
    new_stage(site, "Ходит")
    ready(site)
    pick(site, "Ходит")
    order = lambda: [stage["title"] for stage in site.stages()]
    before = order()
    earlier, later = site.page.get_by_label("Move earlier"), site.page.get_by_label("Move later")
    same(later.is_disabled(), before[-1] == "Ходит", "at the end")
    earlier.click()
    index = before.index("Ходит")
    moved = before[:]
    moved[index - 1], moved[index] = moved[index], moved[index - 1]
    eventually(order, moved, "earlier")
    eventually(site.page.locator(".roadmap-node strong").all_inner_texts, moved, "on the map")
    later.click()
    eventually(order, before, "later")
    site.page.locator(".roadmap-node").first.click()
    eventually(earlier.is_disabled, True, "the first one")


@check("roadmap")
def points(site):
    new_stage(site, "С пунктами", ["Первый", "Второй"])
    ready(site)
    page = site.page
    pick(site, "С пунктами")
    read = lambda: [(item["text"], item["done"]) for item in stage_of(site, "С пунктами")["items"]]
    field = page.get_by_label("New point for С пунктами")
    field.fill("  Третий $n^2$ ")
    field.press("Enter")
    field.press("Enter")
    eventually(read, [("Первый", False), ("Второй", False), ("Третий $n^2$", False)], "added once")
    eventually(field.input_value, "")
    point(site, "Первый").locator(".blacklodge-check").click()
    eventually(lambda: read()[0], ("Первый", True), "ticked")
    eventually(
        lambda: "1/3" in page.locator(".roadmap-node").filter(has_text="С пунктами").inner_text(),
        True,
        "count on the map",
    )
    point(site, "Второй").locator(".inline-text").click()
    page.locator(".inline-field").fill("Второй, исправлен")
    page.locator(".inline-field").press("Enter")
    eventually(lambda: read()[1], ("Второй, исправлен", False), "edited")
    point(site, "Второй, исправлен").locator(".inline-text").click()
    page.locator(".inline-field").fill("не надо")
    page.locator(".inline-field").press("Escape")
    site.idle(1100)
    same(read()[1][0], "Второй, исправлен", "Esc")
    point(site, "Первый").locator(".remove").click()
    point(site, "Первый").locator(".remove").click()
    eventually(lambda: [text for text, _ in read()], ["Второй, исправлен", "Третий $n^2$"], "deleted")
    people = site.api("GET", "/task-assignees")
    site.press(point(site, "Второй").locator("button.person-tags"))
    site.menu(people[0]["name"])
    site.menu(people[1]["name"])
    page.keyboard.press("Escape")
    eventually(
        lambda: sorted(
            [
                (item := stage_of(site, "С пунктами")["items"][0])["assignee_label"],
                *(helper["name"] for helper in item["helpers"]),
            ]
        ),
        sorted(person["name"] for person in people[:2]),
        "people",
    )
    eventually(lambda: "shared" in point(site, "Второй").get_attribute("class"), True, "rim of a shared point")


@check("roadmap")
def people_of_a_stage(site):
    new_stage(site, "Чей этап", status="now")
    ready(site)
    pick(site, "Чей этап")
    person = site.api("GET", "/task-assignees")[0]
    page = site.page
    page.locator(".roadmap-detail .sectionHead button.person-tags").click()
    site.menu(person["name"])
    page.keyboard.press("Escape")
    eventually(lambda: stage_of(site, "Чей этап")["people"], [person["name"]])
    same(page.locator(".roadmap-detail").count(), 1, "Esc in the menu leaves the stage open")
    eventually(lambda: page.locator(".roadmap-path .way").count() > 0, True, "the line of the person")
    page.locator(".roadmap-detail .person-tag").first.hover()
    eventually(page.locator(".way[data-lit]").count, 1, "lights up")


@check("roadmap")
def meeting_stage_follows_tasks(site):
    site.new_task("Общая", ["demo", "donna"])
    site.new_task("Своя")
    ready(site)
    page = site.page
    title = next(stage["title"] for stage in site.stages() if stage["meeting_id"] == site.meeting()["id"])
    pick(site, title)
    point(site, "Общая").locator(".blacklodge-check").click()
    eventually(lambda: site.tasks()["Общая"]["done"], True, "tick goes to the task")
    point(site, "Своя").locator(".inline-text").click()
    page.locator(".inline-field").fill("Своя из Roadmap")
    page.locator(".inline-field").press("Enter")
    eventually(lambda: "Своя из Roadmap" in site.tasks(), True, "text goes to the task")
    point(site, "Своя из Roadmap").get_by_label("Pin point").click()
    eventually(lambda: point(site, "Своя из Roadmap").get_by_label("Pin point").get_attribute("aria-pressed"), "true")
    task = site.tasks()["Своя из Roadmap"]
    site.api("PATCH", f"/tasks/{task['id']}", {"done": True, "revision": task["revision"]})
    site.open("#roadmap")
    pick(site, title)
    same(point(site, "Своя из Roadmap").locator(".blacklodge-check").is_checked(), False, "a pinned point waits")
    point(site, "Своя из Roadmap").get_by_label("Pin point").click()
    eventually(point(site, "Своя из Roadmap").locator(".blacklodge-check").is_checked, True, "and catches up")
    page.get_by_label("Pin stage").click()
    page.get_by_text("Pinned: the meeting and its tasks").wait_for()
    site.new_task("После булавки")
    page.reload()
    pick(site, title)
    same(point(site, "После булавки").count(), 0, "a pinned stage")
    page.get_by_label("Pin stage").click()
    point(site, "После булавки").wait_for()


@check("roadmap")
def delete_a_stage(site):
    new_stage(site, "Удалить этап", ["И пункт"])
    ready(site)
    pick(site, "Удалить этап")
    button = site.page.locator(".roadmap-detail .actions button").last
    button.click()
    eventually(button.inner_text, "Delete with its points?")
    same(stage_of(site, "Удалить этап") is not None, True, "one press")
    button.click()
    eventually(lambda: stage_of(site, "Удалить этап"), None)
    eventually(site.page.locator(".roadmap-detail").count, 0, "closed")


@check("roadmap", phone=True)
def phone(site):
    ready(site)
    site.healthy()
    same(captions(site), [])
    page = site.page
    stage = max(site.stages(), key=lambda stage: len(stage["items"]))
    page.locator(".roadmap-node").filter(has=page.get_by_text(stage["title"], exact=True)).first.tap()
    page.locator(".roadmap-detail h2").wait_for()
    site.idle(700)
    site.healthy()
    page.get_by_text("Edit stage").tap()
    box = page.locator(".roadmap-editor").bounding_box()
    assert box["x"] >= 0 and box["x"] + box["width"] <= 390 and box["y"] >= 0 and box["y"] + box["height"] <= 844, box


@check("roadmap", theme="light")
def light_theme(site):
    ready(site)
    site.page.locator(".roadmap-node").first.click()
    site.page.locator(".roadmap-detail").wait_for()
    site.healthy()


@check("roadmap", expect=(400, 422, 502, 503))
def a_point_has_everything_that_a_task_has(site):
    new_stage(site, "Attached things", ["Point with things"])
    ready(site)
    pick(site, "Attached things")
    page = site.page
    line = point(site, "Point with things")
    line.get_by_role("button", name="Materials").click()
    window = line.locator(".task-materials")
    # One line of a result is plain text under the point.
    window.get_by_text("What came out of it").click()
    window.get_by_label("Result").fill("Accuracy 0.71")
    window.get_by_label("Result").press("Enter")
    key = next(item["task_id"] for item in stage_of(site, "Attached things")["items"])
    eventually(lambda: site.api("GET", f"/tasks/{key}/result")["text"], "Accuracy 0.71", "saved")
    # A page without a PDF is attached as a link.
    site.api("PUT", f"/tasks/{key}/links/6c1f4a52-0d5e-4b8e-9b0e-2f3c8f1f7a11", {"url": "https://github.com/team/run"})
    window.locator("input[type=file]").set_input_files(
        {"name": "report.md", "mimeType": "text/markdown", "buffer": b"# Report"}
    )
    window.get_by_text("report.md").wait_for()
    window.get_by_label("Close materials").click()
    extras = line.locator(".task-links")
    eventually(
        lambda: [text.split("\n")[-1] for text in extras.locator("li").all_inner_texts()],
        ["Accuracy 0.71", "github.com/team/run", "report.md"],
        "seen under the point",
    )
    # On the next meeting it is the same task with the same things.
    line.get_by_role("button", name="To the meeting").click()
    site.toast("among the tasks of the next meeting")
    line.get_by_text("At the meeting").click()
    row = page.locator(".task-people .task-row", has_text="Point with things").first
    row.locator(".task-links", has_text="github.com/team/run").wait_for()
    same(row.locator(".task-links .rest").inner_text(), "+1", "the others are hidden here")
    same([item["task_id"] for item in stage_of(site, "Attached things")["items"]], [key], "one point")
    # Taken off the meeting it stays here.
    row.hover()
    row.locator(".remove").first.click()
    row.get_by_text("Only from here?").click()
    site.toast("It stays on Roadmap")
    page.get_by_role("button", name="Open").click()
    page.locator(".roadmap-detail .task-materials").wait_for()
    same(
        site.api("GET", "/tasks")
        and next(task["meeting_id"] for task in site.api("GET", "/tasks") if task["id"] == key),
        None,
        "not at the meeting",
    )
    site.healthy()


@check("roadmap")
def a_long_result_opens_as_a_document(site):
    new_stage(site, "Long results", ["Point with a text"])
    key = stage_of(site, "Long results")["items"][0]["task_id"]
    site.api("PUT", f"/tasks/{key}/result", {"text": "# What we found\n\nFirst **line**", "revision": 0})
    ready(site)
    pick(site, "Long results")
    page = site.page
    line = point(site, "Point with a text")
    line.get_by_role("button", name="What we found").click()
    editor = page.locator(".mde")
    editor.locator(".mdx strong", has_text="line").wait_for()
    editor.get_by_role("button", name="Write").click()
    editor.locator("textarea").fill("# What we found\n\nSecond line")
    eventually(
        lambda: site.api("GET", f"/tasks/{key}/result")["text"], "# What we found\n\nSecond line", "saved by itself"
    )
    page.keyboard.press("Escape")
    editor.wait_for(state="detached")
    line.get_by_role("button", name="Materials").click()
    line.locator(".task-outcome .link", has_text="What we found").wait_for()
    line.locator(".task-outcome .quiet").click()
    editor.locator("textarea").wait_for()
    page.keyboard.press("Escape")
    site.healthy()


@check("roadmap")
def without_a_connection_nothing_looks_saved(site):
    new_stage(site, "Far from the network", ["A lonely point"])
    ready(site)
    pick(site, "Far from the network")
    box = point(site, "A lonely point").locator("input[type=checkbox]")
    site.context.set_offline(True)
    box.click()
    site.toast()
    eventually(box.is_checked, False, "not ticked")
    site.context.set_offline(False)
