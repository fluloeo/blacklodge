"""The Notion tab. It reads the pages that the copy may open and changes nothing."""

import re

from tests.browser.frame import check, eventually, same


def actions(page):
    """What the menu of Notion offers now."""
    page.get_by_role("button", name="Notion: actions").click()
    found = [text.split(" · ")[0] for text in page.locator(".menu button").all_inner_texts()]
    page.keyboard.press("Escape")
    return found


def act(page, name):
    page.get_by_role("button", name="Notion: actions").click()
    page.locator(".menu").get_by_text(name, exact=True).click()


@check("notion")
def buttons_stand_still(site):
    """Switching between pages must not move the buttons beside them, not for one frame."""
    site.open("#notion")
    page = site.page
    names = page.locator(".notion-pages button")
    names.first.wait_for(timeout=40000)
    page.locator(".notion-content").first.wait_for(timeout=40000)
    page.evaluate("""() => { window.places = {}; const look = () => {
        for (const button of document.querySelectorAll('.library-tools > button')) (window.places[button.textContent] ??= new Set()).add(Math.round(button.getBoundingClientRect().x))
        window.counted = (window.counted || 0) + 1; requestAnimationFrame(look) }; look() }""")
    for index in [*range(names.count()), 0]:
        names.nth(index).click()
        site.idle(900)
    places = page.evaluate(
        "Object.fromEntries(Object.entries(window.places).map(([name, places]) => [name, [...places]]))"
    )
    same({name: found for name, found in places.items() if len(found) > 1}, {}, "buttons that moved")
    assert len(places) == 1 and page.evaluate("window.counted") > 30, places
    site.healthy()


@check("notion")
def every_text_of_a_card_is_seen(site):
    """A long text in a card is cut, not hidden, and the tab is as wide as the others."""
    site.open("#library")
    page, width = site.page, "document.querySelector('.workspace-panel').offsetWidth"
    page.locator(".workspace-title").wait_for()
    library = page.evaluate(width)
    site.open("#notion")
    texts = page.locator(".notion-database .notion-long .folded")
    texts.first.wait_for(timeout=40000)
    unseen = texts.evaluate_all(
        "texts => texts.filter(text => getComputedStyle(text).visibility !== 'visible' || !text.offsetHeight).length"
    )
    same((unseen, page.evaluate(width)), (0, library), "hidden texts, width")


@check("notion")
def the_menu_at_the_side_covers_nothing(site):
    page = site.page
    for tab in ("notion", "library", "tasks"):
        site.open("#" + tab)
        page.locator(".workspace-panel").wait_for()
        for width in (821, 900, 1060, 1300):
            page.set_viewport_size({"width": width, "height": 800})
            places = page.evaluate(
                "[document.querySelector('.rail').getBoundingClientRect().right, document.querySelector('.workspace-panel').getBoundingClientRect().left]"
            )
            same(places[1] >= places[0] + 8, True, f"{tab} at {width}: {places}")


@check("notion")
def blocks_that_fold(site):
    """While editing, the title of a block that folds is a text to edit, and its cross asks before everything inside goes.
    The answers of Notion are played here: this copy only reads it."""
    page, sent = site.page, []
    page.route(
        re.compile(r"/notion/pages/[^/]+/blocks/"),
        lambda route: (
            sent.append((route.request.method, route.request.url.split("/blocks/")[1])),
            route.fulfill(status=204),
        ),
    )
    site.open("#notion")
    names = page.locator(".notion-pages button")
    names.first.wait_for(timeout=40000)
    cross = page.locator(".notion-blocks summary .notion-remove button")
    for index in range(names.count()):
        names.nth(index).click()
        page.locator(".notion-content").first.wait_for(timeout=40000)
        site.idle(1500)
        if page.get_by_role("button", name="Done", exact=True).count() == 0:
            act(page, "Edit")
        if cross.count():
            break
    assert cross.count(), "no block that folds on these pages"
    page.mouse.move(0, 0)
    eventually(
        lambda: cross.first.evaluate("button => getComputedStyle(button).opacity"),
        "0.4",
        "the cross is pale, not hidden",
    )
    block = page.locator(".notion-blocks details").filter(has=page.locator("summary .notion-remove")).first
    name = block.locator("summary").first.locator(".notion-title").inner_text()
    opened = block.evaluate("element => element.open")
    block.locator("summary .notion-title [data-notion-text]").first.click()
    field = block.locator("summary textarea").first
    same(field.input_value().strip() != "", True, "the title is edited in place")
    same(block.evaluate("element => element.open"), opened, "a press on the title does not fold")
    field.press("Escape")
    before = page.locator(".notion-blocks details").count()
    remove = block.locator("summary .notion-remove button").first
    remove.click()
    same((remove.inner_text().startswith("Delete"), sent), (True, []), "it asks first")
    remove.click()
    eventually(lambda: page.locator(".notion-blocks details").count() < before, True, "gone")
    same([method for method, _ in sent], ["DELETE"])
    page.locator(".toasts").get_by_text("Undo").click()
    eventually(page.locator(".notion-blocks details").count, before, "it is back")
    same(page.locator(".notion-blocks details summary .notion-title").first.inner_text(), name, "in its place")
    site.healthy()


@check("notion")
def an_emptied_block_comes_back_whole(site):
    """The text is erased and nothing is typed for a while. The block goes when the field is left, and Undo brings it back with its words."""
    words = "What everybody has to know."
    page, sent = site.page, []
    page.on("request", lambda ask: sent.append(ask.method) if ask.method != "GET" and "/blocks/" in ask.url else None)
    site.open("#notion")
    page.locator(".notion-pages button", has_text="Team wiki").click()
    line = page.locator(".notion-blocks [data-notion-text], .notion-blocks p").filter(has_text=words)
    line.first.wait_for(timeout=40000)
    act(page, "Edit")
    line.locator("[data-notion-text]").first.click()
    field = page.locator(".notion-blocks textarea")
    field.fill("")
    site.idle(1500)
    same(sent, [], "an empty text is not saved while the field is open")
    field.press("Escape")
    eventually(line.count, 0, "gone")
    page.locator(".toasts").get_by_text("Undo").click()
    line.first.wait_for()
    site.idle()
    same(sent, ["DELETE", "POST"], "removed and brought back")
    page.reload()
    line.first.wait_for(timeout=40000)
    page.get_by_role("button", name="Done", exact=True).click()
    site.healthy()


@check("notion")
def a_choice_is_saved_whole(site):
    """Notion makes a new choice of every word it does not know, so a half of a word must not get there."""
    page, sent = site.page, []
    page.on(
        "request",
        lambda ask: sent.append(ask.post_data_json["value"]) if "/rows/" in ask.url and ask.method == "PATCH" else None,
    )
    site.open("#notion")
    page.locator(".notion-pages button", has_text="Experiments").click()
    page.locator(".notion-database").first.wait_for(timeout=40000)
    act(page, "Edit")
    row = page.locator(".notion-database li").filter(has_text="Only mistakes").first
    row.get_by_role("button", name="Edit Only mistakes").click()
    field = row.get_by_label("Method", exact=True)
    same(field.input_value(), "notes")
    field.fill("vo")
    site.idle(1500)
    same(sent, [], "a word that is not finished stays here")
    field.fill("vote")
    field.press("Enter")
    site.idle()
    same(sent, ["vote"], "saved at once by Enter")
    words = row.get_by_label("What came out of it")
    before = words.input_value()
    words.fill(before + "Typed.")
    site.idle(1500)
    same(len(sent), 2, "a text still saves itself while it is typed")
    words.fill(before)
    field.fill("notes")
    words.click()
    site.idle()
    same(sent[-1], "notes", "saved when the field is left")
    site.idle(1500)
    row.get_by_role("button", name="Close Only mistakes").click()
    page.get_by_role("button", name="Done", exact=True).click()
    site.healthy()


@check("notion")
def saved_is_said_only_of_the_last_words(site):
    """The answer about the first words comes while more is being typed. Those are not saved yet."""
    page, waiting = site.page, []
    page.route(
        re.compile(r"/rows/"),
        lambda route: waiting.append(route) if route.request.method == "PATCH" else route.continue_(),
    )
    site.open("#notion")
    page.locator(".notion-pages button", has_text="Experiments").click()
    page.locator(".notion-database").first.wait_for(timeout=40000)
    act(page, "Edit")
    row = page.locator(".notion-database li").filter(has_text="Only mistakes").first
    row.get_by_role("button", name="Edit Only mistakes").click()
    field = row.get_by_label("What came out of it")
    state = lambda: "".join(page.locator(".notion-cell small[aria-live]").all_inner_texts())
    before = field.input_value()
    field.fill(before + "x")
    same(state(), "Editing…")
    field.fill(before)
    eventually(state, "", "the old text again")
    same(len(waiting), 0, "nothing to save")
    field.fill(before + " One")
    eventually(lambda: (state(), len(waiting))[1], 1, "the first words are sent")
    same(state(), "Saving…")
    field.fill(before + " One two")
    waiting.pop().continue_()
    seen = set()
    for _ in range(60):
        seen.add(state())
        if waiting:
            break
        site.idle(50)
    same("Saved" in seen, False, "the newer words are not saved yet")
    waiting.pop().continue_()
    eventually(state, "Saved")
    field.fill(before)
    eventually(lambda: (state(), len(waiting))[1], 1, "back as it was")
    waiting.pop().continue_()
    eventually(state, "Saved")
    page.unroute(re.compile(r"/rows/"))
    row.get_by_role("button", name="Close Only mistakes").click()
    page.get_by_role("button", name="Done", exact=True).click()
    site.healthy()


def page_with_lines(site):
    """The first shared page where descriptions begin, and the names of these lines."""
    for page in site.api("GET", "/notion/outline")["pages"]:
        if len(page["lines"]) > 1:
            return page["id"], page["lines"]
    raise AssertionError("no lines to link to")


@check("notion")
def task_and_its_description(site):
    """From a task to the line that describes it and back. Nothing is written into Notion."""
    place, lines = page_with_lines(site)
    line = lines[-1]
    task = site.new_task("Described in Notion")
    read = lambda: [
        item["block_id"]
        for item in next(item for item in site.api("GET", "/tasks") if item["id"] == task["id"])["descriptions"]
    ]
    site.open()
    page = site.page
    row = page.locator(".task-row").filter(has=page.locator(".task-title", has_text="Described in Notion"))
    row.get_by_text("Materials", exact=True).click()
    row.get_by_text("Link to Notion").click()
    page.locator(".menu").get_by_text(line["title"][:60]).last.click(timeout=40000)
    eventually(read, [line["id"]], "linked")
    row.get_by_label("Close materials").click()
    row.locator(".task-links").get_by_text(line["title"], exact=True).click()
    target = page.locator(f"[data-block='{line['id']}']")
    target.wait_for(timeout=40000)
    site.idle(500)
    box = target.bounding_box()
    assert 0 < box["y"] < page.viewport_size["height"], box
    same(page.evaluate("location.hash"), f"#notion/{place}/{line['id']}")
    target.locator(".notion-task", has_text="Described in Notion").click()
    row.locator(".task-materials").wait_for()
    same(row.locator(".task-materials li button.link").inner_text(), line["title"], "back at the task")
    row.locator(".task-materials .remove").click()
    row.locator(".task-materials .remove").click()
    eventually(read, [], "the link is taken off, the task stays")
    site.healthy()


@check("notion")
def task_from_a_description(site):
    place, lines = page_with_lines(site)
    line = lines[0]
    before = {item["id"] for item in site.api("GET", "/tasks")}
    made = lambda: [item for item in site.api("GET", "/tasks") if item["id"] not in before]
    site.open(f"#notion/{place}/{line['id']}")
    page = site.page
    target = page.locator(f"[data-block='{line['id']}']")
    target.wait_for(timeout=40000)
    target.hover()
    target.locator(".notion-give").click()
    page.locator(".menu button", has_text="New task for").first.click()
    eventually(
        lambda: [[item["block_id"] for item in task["descriptions"]] for task in made()],
        [[line["id"]]],
        "a new task with its description",
    )
    same(
        made()[0]["title"],
        re.sub(r"^\s*\d{1,2}\s*[.)]\s+", "", line["title"]).rstrip(" .:;"),
        "named after the description",
    )
    target.locator(".notion-task", has_text="Task").wait_for()
    target.hover()
    target.locator(".notion-give").click()
    page.locator(".menu button[aria-checked=true]").click()
    eventually(target.locator(".notion-task").count, 0, "unlinked by the same menu")


@check("notion")
def page_inside_a_tab(site):
    """A page that is shown inside a tab is edited there. The answers of Notion are played: this copy only reads it."""
    page, sent = site.page, []
    page.route(
        re.compile(r"/notion/pages/[^/]+/blocks"),
        lambda route: (
            sent.append((route.request.method, route.request.url.split("/pages/")[1].split("/")[0])),
            route.abort(),
        ),
    )
    found = None
    for shared in site.api("GET", "/notion")["pages"]:
        inside = [
            block
            for block in site.api("GET", "/notion/pages/" + shared["id"])["blocks"]
            if block["type"] == "child_page"
        ]
        found = found or inside and (shared["id"], inside[0]["id"])
    assert found, "no page inside a page"
    site.open(f"#notion/{found[0]}/{found[1]}")
    page.locator(".notion-subpage .notion-blocks, .notion-subpage p, .notion-subpage h3").first.wait_for(timeout=40000)
    act(page, "Edit")
    inside = page.locator(".notion-subpage")
    inside.locator("[data-notion-text]").first.click()
    field = inside.locator("textarea").first
    field.fill(field.input_value() + " and more")
    field.press("Escape")
    eventually(lambda: ("PATCH", found[1]) in sent, True, "the change goes to the page inside")
    inside.get_by_placeholder("Add to this page").wait_for()


@check("notion")
def cells_of_a_simple_table(site):
    """A click opens a cell, Tab saves it and goes to the next one. The answers of Notion are played."""
    page, sent = site.page, []

    def walk(blocks):
        for block in blocks:
            yield block
            yield from walk(block.get("children") or [])

    places = []
    for shared in site.api("GET", "/notion")["pages"]:
        blocks = site.api("GET", "/notion/pages/" + shared["id"])["blocks"]
        places.append((f"#notion/{shared['id']}", blocks))
        places += [
            (f"#notion/{shared['id']}/{block['id']}", site.api("GET", "/notion/pages/" + block["id"])["blocks"])
            for block in blocks
            if block["type"] == "child_page"
        ]
    rows = {}
    address = None
    for where, blocks in places:
        for table in walk(blocks):
            found = [row for row in table.get("children") or [] if row["type"] == "table_row"]
            if (
                table["type"] == "table"
                and len(found) > 1
                and found[1].get("edits")
                and None not in found[1]["edits"][:2]
            ):
                address, rows = address or where, rows or {row["id"]: row for row in found}
    assert address, "no simple table"

    def answer(route):
        row, _, column = route.request.url.split("/blocks/")[1].split("/")
        text = route.request.post_data_json["text"]
        sent.append((row, int(column), text))
        block = rows[row]
        block["edits"][int(column)] = text
        block["cells"][int(column)] = [{"text": text, "marks": [], "url": None}]
        route.fulfill(json={"block": block})

    page.route(re.compile(r"/blocks/[^/]+/cells/\d+$"), answer)
    site.open(address)
    page.locator(".notion-grid").first.wait_for(timeout=40000)
    act(page, "Edit")
    row = list(rows)[1]
    cells = page.locator(".notion-grid table").first.locator("tbody tr").first.locator("th, td")
    before = cells.nth(0).bounding_box()
    cells.nth(0).locator(".notion-text").click(position={"x": 3, "y": 6})
    field = cells.nth(0).locator("textarea")
    field.wait_for()
    after = cells.nth(0).bounding_box()
    assert abs(before["width"] - after["width"]) < 2 and abs(before["height"] - after["height"]) < 3, (
        "the cell jumps",
        before,
        after,
    )
    field.fill("Checked")
    field.press("Tab")
    second = cells.nth(1).locator("textarea")
    second.wait_for()
    eventually(lambda: sent, [(row, 0, "Checked")], "the cell is saved")
    second.press("Escape")
    second.wait_for(state="detached")
    eventually(lambda: cells.nth(0).inner_text().strip(), "Checked", "the cell shows the new text")
    assert len(sent) == 1, sent


@check("notion")
def tasks_from_the_list_of_the_team(site):
    """The team chooses its page once, then a person takes tasks from it, and a second person joins."""
    page = site.page
    first, second = site.api("GET", "/task-assignees")[:2]
    site.open()
    page.get_by_role("button", name=f"Take a task for {first['name']} from Notion").click()
    window = page.locator(".task-source")
    if site.api("GET", "/notion/task-source")["source"]:  # the team of this copy has chosen already
        window.get_by_role("button", name="Change").click(timeout=40000)
    window.get_by_role("heading", name="Where are your detailed tasks?").wait_for(timeout=40000)
    choices = site.api("GET", "/notion/task-source/choices")
    best = max(
        (item for item in choices if not item["inside"] and not item["table"]),
        key=lambda item: len(
            next(
                (
                    shown["lines"]
                    for shown in site.api("GET", "/notion/outline")["pages"]
                    if shown["id"] == item["page_id"]
                ),
                [],
            )
        ),
    )
    window.get_by_role("button", name=re.compile("^" + re.escape(best["title"]))).first.click()
    window.get_by_role("heading", name="Tasks for " + first["name"]).wait_for(timeout=40000)
    line = site.api("GET", "/notion/task-source")["lines"][-1]
    row = window.locator("li").last.locator("button")
    row.click()
    eventually(lambda: row.locator("small").inner_text(), "✓ " + first["name"], "the line shows who has it")
    same(row.is_enabled(), False, "it is not taken twice by the same person")
    made = [
        task
        for task in site.api("GET", "/tasks")
        if any(place["block_id"] == line["id"] for place in task["descriptions"])
    ]
    same([task["assignee_user_id"] for task in made], [first["id"]], "one task with its description")
    site.healthy()
    page.keyboard.press("Escape")
    window.wait_for(state="detached")
    page.get_by_role("button", name=f"Take a task for {second['name']} from Notion").click()
    window.locator("li").last.locator("button").click()
    eventually(
        lambda: [
            helper["id"]
            for helper in next(task for task in site.api("GET", "/tasks") if task["id"] == made[0]["id"])["helpers"]
        ],
        [second["id"]],
        "the second person joins the same task",
    )


@check("notion", expect=(503,))
def one_line_gives_one_task(site):
    """Two people have the list open and press the same line. A lost answer and one more press do not make a second task either."""
    first, second = site.api("GET", "/task-assignees")[:2]
    if not site.api("GET", "/notion/task-source")["source"]:
        page_id = site.api("GET", "/notion/task-source/choices")[0]["page_id"]
        site.api("PUT", "/notion/task-source", {"page_id": page_id, "block_id": None})
    lines = site.api("GET", "/notion/task-source")["lines"]
    taken = {place["block_id"] for task in site.api("GET", "/tasks") for place in task["descriptions"]}
    index, line = next((index, line) for index, line in enumerate(lines) if line["id"] not in taken)
    made = lambda: [
        task
        for task in site.api("GET", "/tasks")
        if any(place["block_id"] == line["id"] for place in task["descriptions"])
    ]
    windows = []
    for person in (first, second):
        page = site.open(page=site.new_page())
        page.get_by_role("button", name=f"Take a task for {person['name']} from Notion").click()
        row = page.locator(".task-source li").nth(index).locator("button")
        row.wait_for(timeout=40000)
        windows.append((page, row))
    page, row = windows[0]
    lost = []

    def lose(route):
        """The server does the work, and its answer does not arrive."""
        if lost:
            return route.continue_()
        lost.append(route.fetch().status)
        route.fulfill(status=503, content_type="application/json", body='{"detail":"The connection was lost"}')

    page.route("**/notion/lines/*/task", lose)
    row.click()
    eventually(lambda: page.wait_for_timeout(50) or lost, [200], "the first request was done")
    windows[1][1].click()
    eventually(lambda: len(made()[0]["helpers"]), 1, "the second person joins")
    if row.is_enabled():
        row.click()
    eventually(lambda: row.locator("small").inner_text().startswith("✓"), True, "the first window shows it")
    (task,) = made()
    same(
        {task["assignee_user_id"], *(helper["id"] for helper in task["helpers"])},
        {first["id"], second["id"]},
        "both have one task",
    )
    points = [item for stage in site.api("GET", "/roadmap") for item in stage["items"] if item["task_id"] == task["id"]]
    same(len(points), 1, "one point on Roadmap")


@check("notion")
def a_finger_slides_along_the_parts(site):
    """On the phone the buttons wait in a menu, and the parts of a page are dots: the name is seen under the finger, the part opens when it is lifted."""
    page = site.page
    page.set_viewport_size({"width": 390, "height": 844})
    site.open("#notion")
    parts = page.locator(".notion-parts button")
    parts.nth(1).wait_for(timeout=40000)
    same(
        [
            page.get_by_role("button", name=name, exact=True).count()
            for name in ("New table", "Open by link", "Refresh", "Edit")
        ],
        [0] * 4,
        "the buttons are out of the way",
    )
    page.get_by_role("button", name="Notion: actions").click()
    same(
        [text.split(" · ")[0] for text in page.locator(".menu button").all_inner_texts() if text != "Columns…"],
        ["Edit", "New table…", "Open by link…", "Pages…", "Refresh", "Order of tabs…", "Open in Notion ↗"],
        "the menu",
    )
    page.keyboard.press("Escape")
    count, name = parts.count(), page.locator(".slide-name")
    same((parts.first.get_attribute("aria-pressed"), name.count()), ("true", 0), "at first")
    boxes = [parts.nth(index).bounding_box() for index in range(count)]
    same(
        all(44 <= box["height"] <= 56 for box in boxes) and boxes[-1]["x"] + boxes[-1]["width"] <= 390,
        True,
        "one low line inside the screen",
    )
    middle = lambda index: (
        boxes[index]["x"] + boxes[index]["width"] / 2,
        boxes[index]["y"] + boxes[index]["height"] / 2,
    )
    address = page.url
    page.mouse.move(*middle(0))
    page.mouse.down()
    for index in range(count):
        page.mouse.move(*middle(index))
        eventually(name.inner_text, parts.nth(index).get_attribute("title"), "the name under the finger")
        if index == 0:
            site.idle(250)  # it has just come up
        place = name.bounding_box()
        same(
            (place["x"] >= 0, place["x"] + place["width"] <= 390, place["y"] + place["height"] <= boxes[0]["y"]),
            (True, True, True),
            f"the name {index} is seen whole",
        )
        same(round(place["x"] + place["width"] / 2), 195, f"the name {index} stands in the middle")
    same(page.url, address, "nothing opens while the finger is down")
    page.mouse.up()
    eventually(lambda: parts.nth(count - 1).get_attribute("aria-pressed"), "true", "the part opens")
    same(name.inner_text(), parts.nth(count - 1).get_attribute("title"), "the name does not vanish at once")
    eventually(name.count, 0, "the name fades")
    same(
        parts.first.evaluate("part => getComputedStyle(part).webkitTapHighlightColor"),
        "rgba(0, 0, 0, 0)",
        "no rectangle under the finger",
    )
    # The finger is caught a little beside the line too.
    page.mouse.move(middle(0)[0], boxes[0]["y"] - 6)
    page.mouse.down()
    name.wait_for()
    page.locator(".notion-parts").dispatch_event("pointercancel")
    eventually(name.count, 0, "the page scrolls instead")
    page.mouse.up()
    same(parts.nth(count - 1).get_attribute("aria-pressed"), "true", "and nothing opens")
    parts.nth(0).focus()
    page.keyboard.press("Enter")
    eventually(lambda: parts.nth(0).get_attribute("aria-pressed"), "true", "the keyboard still works")
    same(page.evaluate("document.documentElement.scrollWidth <= innerWidth"), True, "the page does not go sideways")


def dragged(site, chips, start, end):
    first, last = chips.nth(start).bounding_box(), chips.nth(end).bounding_box()
    site.page.mouse.move(first["x"] + first["width"] / 2, first["y"] + first["height"] / 2)
    site.page.mouse.down()
    site.page.mouse.move(last["x"] + last["width"] / 2, last["y"] + last["height"] / 2, steps=8)
    site.page.mouse.up()


@check("notion")
def tabs_change_places(site):
    """A mouse drags a tab, everybody gets the new order, and what is open stays open."""
    page = site.page
    site.open("#notion")
    pages, parts = page.locator(".notion-pages button"), page.locator(".notion-parts button")
    parts.nth(2).wait_for(timeout=40000)
    names = parts.evaluate_all("tabs => tabs.map(tab => tab.title)")
    opened = lambda: parts.evaluate_all("tabs => tabs.find(tab => tab.ariaPressed === 'true').title")
    dragged(site, parts, 0, 2)
    wanted = [names[1], names[2], names[0], *names[3:]]
    eventually(lambda: parts.evaluate_all("tabs => tabs.map(tab => tab.title)"), wanted, "the new order")
    same(opened(), names[0], "the same part is open")
    first, second = pages.nth(0).inner_text(), pages.nth(1).inner_text()
    dragged(site, pages, 1, 0)
    eventually(lambda: pages.all_inner_texts()[:2], [second, first], "the pages")
    same(page.locator(".notion-pages [aria-pressed=true]").inner_text(), first, "the same page is open")
    site.idle(600)
    page.evaluate("localStorage.clear()")
    site.open("#notion")
    pages.nth(1).wait_for(timeout=40000)
    same(pages.all_inner_texts()[:2], [second, first], "after a reload")
    pages.nth(1).click()
    eventually(lambda: parts.evaluate_all("tabs => tabs.map(tab => tab.title)"), wanted, "the parts after a reload", 20)
    # The same on the phone, in a window.
    page.set_viewport_size({"width": 390, "height": 844})
    page.get_by_role("button", name="Notion: actions").click()
    page.locator(".menu button", has_text="Order of tabs").click()
    window = page.locator(".tab-order")
    window.get_by_role("button", name=first + ": up", exact=True).click()
    eventually(
        lambda: window.locator("section").first.locator("li span").all_inner_texts()[:2],
        [first, second],
        "in the window",
    )
    window.get_by_role("button", name=names[0] + ": up", exact=True).click()
    window.get_by_role("button", name=names[0] + ": up", exact=True).click()
    page.keyboard.press("Escape")
    eventually(lambda: parts.evaluate_all("tabs => tabs.map(tab => tab.title)"), names, "as it was")
    site.healthy()


@check("notion")
def a_long_cell_of_the_whole_table_opens(site):
    """In the table view a long text is cut only together with a button that shows all of it, on a wide screen and on the phone."""
    page = site.page
    for width in (1360, 390):
        page.set_viewport_size({"width": width, "height": 844})
        site.open("#notion")
        page.locator(".notion-database, .notion-blocks").first.wait_for(timeout=40000)
        # The tab with a long table: every part is looked through.
        for index in range(page.locator(".notion-parts button").count() or 1):
            if page.locator(".notion-parts button").count():
                page.locator(".notion-parts button").nth(index).dispatch_event("click")
                site.idle(250)
            view = page.locator(".notion-database .choice button", has_text="Table")
            if view.count():
                view.first.click()
                site.idle(250)  # the rows are measured after they are drawn
            if page.locator(".notion-grid tr.cut").count():
                break
        row = page.locator(".notion-grid tr.cut").first
        row.wait_for()
        name = row.get_attribute("data-block")
        more = page.locator(f".notion-grid tr[data-block='{name}'] .notion-more")
        same(more.is_visible(), True, f"the button is seen at {width}")
        row = page.locator(f".notion-grid tr[data-block='{name}']")
        hidden = "row => [...row.querySelectorAll('td>div')].some(cell => cell.scrollHeight > cell.clientHeight + 2)"
        same(row.evaluate(hidden), True, "it is cut")
        more.click()
        same((more.inner_text(), row.evaluate(hidden)), ("Less", False), "the whole text")
        more.click()
        same(row.evaluate(hidden), True, "and cut again")


PAGE, INSIDE = "aaaaaaaa-0000-4000-8000-000000000001", "aaaaaaaa-0000-4000-8000-000000000002"


def words(text):
    return [{"text": text, "marks": [], "url": None}] if text else []


def played(site, page_of):
    """Notion with one page. page_of answers for every page, the second value it may give is the status."""
    page = site.page
    page.route(
        re.compile(r"/notion$"),
        lambda route: route.fulfill(json={"pages": [{"id": PAGE, "title": "Played", "table": False, "icon": None}]}),
    )
    page.route(re.compile(r"/notion/pages/[^/]+/tasks$"), lambda route: route.fulfill(json={"lines": [], "links": []}))

    def answer(route):
        route.fulfill(
            json={
                "title": "Played",
                "icon": None,
                "partial": False,
                "synced_at": 1,
                "stale": False,
                "updating": False,
                **page_of(re.search(r"/pages/([^/?]+)", route.request.url)[1]),
            }
        )

    page.route(re.compile(r"/notion/pages/[^/?]+(\?.*)?$"), answer)


@check("notion")
def every_format_of_notion_is_shown(site):
    """All blocks, kinds of text and columns that the documentation of Notion names, on one page."""
    from tests.notion_formats import PICTURE, shown

    page, blocks = site.page, shown()
    page.route(
        PICTURE,
        lambda route: route.fulfill(body="<svg xmlns='http://www.w3.org/2000/svg'/>", content_type="image/svg+xml"),
    )
    played(site, lambda _: {"blocks": blocks})
    site.open(f"#notion/{PAGE}")
    content = page.locator(".notion-blocks")
    content.get_by_text("Meeting that has not begun: only in Notion").wait_for()
    page.evaluate("document.querySelectorAll('.notion-blocks details').forEach(one => { one.open = true })")
    text = content.inner_text()
    for words in (
        "Small heading that folds",
        "Quote\nof two lines",
        "Caption of the code",
        "Caption of the video ↗",
        "Plans for spring →",
        "Template button",
        "Tab two",
        "Team Sync as meeting_notes",
        "Button: only in Notion ↗",
        "87.4%",
        "$1,200",
        "One paper, Good, 7",
    ):
        same(words in text, True, words)
    same("This part: only in Notion" in text, False, "nothing had to be left out")
    lists = content.locator("ol").evaluate_all(
        "lists => lists.map(one => [one.start, getComputedStyle(one).listStyleType])"
    )
    same(lists, [[1, "decimal"], [3, "decimal"], [1, "lower-alpha"], [1, "lower-roman"]], "how the lists are counted")
    cells = (
        content.locator(".notion-grid")
        .nth(1)
        .locator("td")
        .evaluate_all("cells => cells.map(one => [one.rowSpan, one.colSpan])")
    )
    same(cells, [[1, 3], [1, 1], [2, 2], [1, 1]], "merged cells")
    left, right = (content.locator(".notion-columns > div").nth(index).bounding_box()["width"] for index in (0, 1))
    same(round(right / left, 1), 2.3, "columns are as wide as in Notion")
    colours = content.locator(".tint-red, .tint-blue").evaluate_all(
        "words => new Set(words.map(one => getComputedStyle(one).color)).size"
    )
    same(colours, 2, "colours")
    site.healthy()
    act(page, "Edit")
    page.get_by_role("button", name="Done", exact=True).wait_for()
    same(content.get_by_text("Form: only in Notion").count(), 1, "all of it is there while it is edited")


@check("notion")
def a_part_that_cannot_be_drawn_stays_alone(site):
    """Whatever Notion sends, one block does not take the page with it."""
    line = lambda key, text, **more: {"id": key, "type": "paragraph", "text": words(text), "edit": text, **more}
    broken = {"id": "broken", "type": "something_new", "text": [], "title": {"not": "a text"}}
    played(site, lambda _: {"blocks": [line("one", "Before"), broken, line("two", "After")]})
    site.open(f"#notion/{PAGE}")
    site.page.get_by_text("This part: only in Notion ↗").wait_for()
    same([site.page.get_by_text(word, exact=True).count() for word in ("Before", "After")], [1, 1], "the rest is here")
    site.problems.clear()  # React names the part that has failed, as it should


@check("notion")
def opened_rows_stay_true(site):
    """Rows opened by More rows are read again with the page: a deleted row goes, a moved one stays."""
    page, now = site.page, {"rows": list("ABCD"), "at": 1, "asked": 0}
    row = lambda name: {
        "id": "row-" + name,
        "url": None,
        "cells": [
            {"text": words(name), "edit": name},
            {"text": words("about " + name + now.get(name, "")), "edit": ""},
        ],
    }
    portion = lambda start: {
        "rows": [row(name) for name in now["rows"][start : start + 2]],
        "next": "row-" + now["rows"][start + 2] if len(now["rows"]) > start + 2 else None,
    }
    played(
        site,
        lambda _: {
            "synced_at": now["at"],
            "blocks": [
                {
                    "id": "base",
                    "type": "child_database",
                    "title": "List",
                    "text": [],
                    "tables": [
                        {
                            "id": "source",
                            "title": "List",
                            "columns": [{"name": "Name", "type": "title"}, {"name": "About", "type": "rich_text"}],
                            **portion(0),
                        }
                    ],
                }
            ],
        },
    )

    def more(route):
        now["asked"] += 1
        route.fulfill(json=portion(now["rows"].index(route.request.url.split("cursor=row-")[1])))

    page.route(re.compile(r"/tables/source/rows"), more)
    site.open(f"#notion/{PAGE}")
    names = lambda: page.locator(".notion-database li").evaluate_all(
        "rows => rows.map(row => row.dataset.block.slice(4)).join('')"
    )
    refresh = lambda: page.evaluate("dispatchEvent(new Event('online'))")
    eventually(names, "AB", "the first rows")
    page.get_by_role("button", name="More rows").click()
    eventually(names, "ABCD", "all rows")
    same(now["asked"], 1, "asked for more")
    refresh()
    site.idle(400)
    same((names(), now["asked"]), ("ABCD", 1), "the same copy is not read again")
    now.update(rows=list("XABD"), at=2)
    refresh()
    eventually(names, "XABD", "after X was added and C deleted")
    now.update(rows=list("XABDE"), at=3)
    refresh()
    eventually(
        lambda: (names(), page.get_by_role("button", name="More rows").count()),
        ("XABD", 1),
        "a new row at the end can be opened",
    )
    now.update(at=4, D=" changed")
    refresh()
    eventually(lambda: page.get_by_text("about D changed").count(), 1, "a text of the second portion")
    now.update(rows=list("XA"), at=5)
    refresh()
    eventually(names, "XA", "the last rows are deleted")


@check("notion", expect=(502,))
def opened_rows_without_notion(site):
    """When the rows after the first ones cannot be read again, the page shows what is true and offers the rest."""
    page, now = site.page, {"at": 1, "broken": False}
    row = lambda name: {"id": "row-" + name, "url": None, "cells": [{"text": words(name), "edit": name}]}
    played(
        site,
        lambda _: {
            "synced_at": now["at"],
            "blocks": [
                {
                    "id": "base",
                    "type": "child_database",
                    "title": "List",
                    "text": [],
                    "tables": [
                        {
                            "id": "source",
                            "title": "List",
                            "columns": [{"name": "Name", "type": "title"}],
                            "rows": [row("A"), row("B")],
                            "next": "row-C",
                        }
                    ],
                }
            ],
        },
    )
    page.route(
        re.compile(r"/tables/source/rows"),
        lambda route: (
            route.fulfill(status=502, json={"detail": "Notion is not answering"})
            if now["broken"]
            else route.fulfill(json={"rows": [row("C")], "next": None})
        ),
    )
    site.open(f"#notion/{PAGE}")
    page.get_by_role("button", name="More rows").click()
    rows = page.locator(".notion-database li")
    eventually(rows.count, 3, "all rows")
    now.update(at=2, broken=True)
    page.evaluate("dispatchEvent(new Event('online'))")
    eventually(
        lambda: (rows.count(), page.get_by_role("button", name="More rows").count()),
        (2, 1),
        "the rest is offered again",
    )
    note = page.get_by_text("Not all the rows that were open could be read again.")
    note.wait_for()
    for at in (2, 3):  # the same copy, and then a newer one
        now.update(at=at)
        with page.expect_response(re.compile("/tables/source/rows")):
            page.evaluate("dispatchEvent(new Event('online'))")
        site.idle(300)
        same((rows.count(), note.count()), (2, 1), "still said after one more reading")
    now.update(broken=False)
    page.get_by_role("button", name="More rows").click()
    eventually(rows.count, 3, "all rows again")
    same(note.count(), 0, "nothing is missing any more")
    now.update(at=4, broken=True)
    page.evaluate("dispatchEvent(new Event('online'))")
    note.wait_for()
    now.update(broken=False)
    page.evaluate("dispatchEvent(new Event('online'))")
    eventually(lambda: (rows.count(), note.count()), (3, 0), "they come back by themselves too")


@check("notion")
def a_silent_notion_is_not_asked_every_moment(site):
    """While Notion rests after a failure, the page asks as rarely as the server says."""
    page, asked = site.page, []

    def silent(address):
        asked.append(address)
        return {"blocks": [], "stale": True, "updating": True, "retry_after": 2 if len(asked) < 3 else 60}

    played(site, silent)
    site.open(f"#notion/{PAGE}")
    page.get_by_text("Notion is not answering").wait_for()
    site.idle(4600)
    same(len(asked), 3, "it asks again after two seconds")
    site.idle(3500)
    same(len(asked), 3, "and then not for a minute")


@check("notion")
def contents_and_a_part_inside(site):
    """Contents leads to a heading in another part and inside a closed block. A page inside a tab says that it is not whole and has its own contents."""
    page = site.page
    line = lambda key, text, kind="paragraph", **more: {
        "id": f"cccccccc-0000-4000-8000-0000000000{key}",
        "type": kind,
        "text": words(text),
        **more,
    }
    table = lambda key, title: {
        "id": f"cccccccc-0000-4000-8000-0000000000{key}",
        "type": "child_database",
        "title": title,
        "text": [],
        "tables": [
            {
                "id": "source" + key,
                "title": title,
                "columns": [{"name": "Name", "type": "title"}],
                "rows": [],
                "next": None,
            }
        ],
    }
    whole = [
        line("01", "", "table_of_contents"),
        *[line(f"1{n}", "Long text " * 60) for n in range(9)],
        table("02", "First"),
        line("03", "Experiment log", "heading_2"),
        *[line(f"2{n}", "Long text " * 60) for n in range(9)],
        line("04", "Closed", "toggle", children=[line("05", "Deep heading", "heading_3")]),
        table("06", "Second"),
        {"id": INSIDE, "type": "child_page", "title": "Inside", "text": []},
    ]
    inside = [
        line("31", "", "table_of_contents"),
        *[line(f"4{n}", "Long text " * 60) for n in range(9)],
        line("32", "Own heading", "heading_2"),
    ]
    played(site, lambda key: {"blocks": inside, "partial": True, "stale": True} if key == INSIDE else {"blocks": whole})
    site.open(f"#notion/{PAGE}")
    contents = page.locator(".notion-contents")
    shown = lambda text: page.locator(".notion-blocks :is(h3,h4,h5)", has_text=text).evaluate(
        "line => { const box = line.getBoundingClientRect(); return box.height > 0 && box.top >= 0 && box.bottom <= innerHeight }"
    )
    first = page.locator(".notion-parts button").first
    for title in ("Experiment log", "Deep heading", "Experiment log"):
        first.click()
        contents.get_by_role("button", name=title).click()
        eventually(lambda: shown(title), True, title)
        same(
            page.locator(".notion-parts [aria-pressed=true]").inner_text().strip(), "Second", "the part of the heading"
        )
    page.locator(".notion-parts button", has_text="Inside").click()
    inner = page.locator(".notion-subpage")
    inner.get_by_text("This is only a part of the text.").wait_for()
    inner.get_by_text("Notion is not answering").wait_for()
    assert INSIDE.replace("-", "") in inner.get_by_role("link", name="Open it in Notion").get_attribute("href")
    contents.get_by_role("button", name="Own heading").click()
    eventually(lambda: shown("Own heading"), True, "a heading of the inner page")
    site.healthy()


@check("notion")
def a_cell_keeps_its_width(site):
    """Opening a cell of a simple table moves no column, whatever the cell holds."""
    row = lambda key, *cells: {
        "id": f"dddddddd-0000-4000-8000-0000000000{key}",
        "type": "table_row",
        "text": [],
        "cells": [words(cell) for cell in cells],
        "edits": list(cells),
    }
    grid = lambda key, *rows: {"id": key, "type": "table", "text": [], "column_header": True, "children": list(rows)}
    played(
        site,
        lambda _: {
            "blocks": [
                grid("short", row("01", "Method", "Result"), row("02", "", "0.71")),
                grid(
                    "long",
                    row("11", "Name", "Text"),
                    row("12", "w" * 90, "many words " * 20),
                    row("13", "two\nlines", "b"),
                ),
            ]
        },
    )
    page = site.page
    site.open(f"#notion/{PAGE}")
    act(page, "Edit")
    cells, field = page.locator(".notion-grid .notion-text"), page.locator(".notion-grid textarea")
    cells.first.wait_for()
    look = lambda: page.locator(".notion-grid :is(th,td)").evaluate_all("cells => cells.map(cell => cell.offsetWidth)")
    for index in range(cells.count()):
        before = look()
        cells.nth(index).evaluate("cell => cell.click()")
        field.wait_for()
        same(look(), before, f"widths with cell {index} open")
        same(field.evaluate("field => getComputedStyle(field).textAlign"), "start", "the text stays at its side")
        page.keyboard.press("Escape")
        field.wait_for(state="detached")


@check("notion")
def pages_are_chosen_in_a_window(site):
    """The owner closes one page and leaves another only for reading. Nothing changes before Save, a page inside follows the one above it."""
    page, sent = site.page, []
    tree = lambda key, title, parent=None, **more: {
        "id": key,
        "title": title,
        "table": False,
        "icon": None,
        "parent": parent,
        "shown": True,
        "read_only": False,
        "own": False,
        **more,
    }
    now = {
        "revision": 3,
        "show_new": True,
        "partial": False,
        "pages": [
            tree(PAGE, "Played"),
            tree(INSIDE, "Drafts", PAGE),
            tree("deep", "Deep", INSIDE),
            tree("other", "Other"),
        ],
    }
    state = {"read_only": False}
    played(
        site, lambda _: {"blocks": [{"id": "one", "type": "paragraph", "text": words("Text"), "edit": "Text"}], **state}
    )
    page.route(
        re.compile(r"/notion/connections$"),
        lambda route: route.fulfill(
            json={
                "may_connect": True,
                "may_choose": True,
                "connections": [{"id": "lab", "kind": "server", "name": "Lab", "ready": True, "connected_by": None}],
            }
        ),
    )
    page.route(
        re.compile(r"/notion/task-source$"),
        lambda route: route.fulfill(
            json={
                "source": {"page_id": "deep", "block_id": None, "title": "Plans", "closed": False},
                "lines": [],
                "partial": False,
            }
        ),
    )

    def answer(route):
        if route.request.method == "GET":
            return route.fulfill(json=now)
        sent.append(route.request.post_data_json)
        state["read_only"] = True
        route.fulfill(status=204)

    page.route(re.compile(r"/notion/connections/lab/pages$"), answer)
    site.open(f"#notion/{PAGE}")
    act(page, "Pages…")
    window = page.locator(".notion-choice")
    save = window.get_by_role("button", name="Save")
    assert save.is_disabled(), "there is nothing to save yet"
    window.get_by_role("button", name="Unfold Played").click()
    window.get_by_role("button", name="Unfold Drafts").click()
    box = lambda title: window.locator("label", has_text=title).locator("input")
    box("Drafts").click()
    same(
        (box("Drafts").is_checked(), box("Deep").is_checked(), box("Other").is_checked()),
        (False, False, True),
        "what is inside follows",
    )
    window.get_by_text("The team takes its tasks from “Plans”").wait_for()
    box("Deep").click()
    same(window.locator(".tree-warning").count(), 0, "the list of tasks stays open")
    window.get_by_role("button", name="Played: can be edited").click()
    box("Other").click()
    same(sent, [], "sent before Save")
    site.healthy()
    save.click()
    window.wait_for(state="detached")
    choice = lambda key, shown, read_only=False: {"id": key, "shown": shown, "read_only": read_only}
    same(
        sent,
        [
            {
                "revision": 3,
                "show_new": True,
                "pages": [
                    choice(PAGE, True, True),
                    choice(INSIDE, False),
                    choice("deep", True),
                    choice("other", False),
                ],
            }
        ],
        "sent",
    )
    page.locator(".notion-synced", has_text="Only for reading").wait_for()
    same(
        [name for name in actions(page) if name in ("Edit", "New table…")], [], "a page only for reading is not edited"
    )


@check("notion", expect=(422,))
def the_owner_connects_notion(site):
    """A team without Notion: the owner pastes a key, a wrong one is explained, then the window of pages opens. A member sees who can do it."""
    page, sent = site.page, []
    state = {"role": "owner", "connections": []}
    page.route(re.compile(r"/notion(\?fresh=true)?$"), lambda route: route.fulfill(json={"pages": []}))
    page.route(
        re.compile(r"/api/v2/workspaces$"),
        lambda route: route.fulfill(json=[{**team, "role": state["role"]} for team in route.fetch().json()]),
    )

    def connections(route):
        if route.request.method == "GET":
            return route.fulfill(
                json={
                    "connections": state["connections"],
                    "may_connect": state["role"] == "owner",
                    "by_button": state.get("button", False),
                    "may_choose": state["role"] == "owner",
                }
            )
        sent.append(route.request.post_data_json)
        if len(sent) == 1:
            return route.fulfill(
                status=422, json={"detail": "Notion does not accept this key. Copy the API token once more"}
            )
        state["connections"] = [{"id": "lab", "kind": "key", "name": "Lab", "ready": True, "connected_by": "Clara"}]
        route.fulfill(status=201, json={"id": "lab", "name": "Lab", "shared": True})

    page.route(re.compile(r"/notion/connections$"), connections)
    page.route(
        re.compile(r"/notion/connections/lab/pages$"),
        lambda route: route.fulfill(
            json={
                "revision": 1,
                "show_new": False,
                "partial": False,
                "pages": [
                    {
                        "id": PAGE,
                        "title": "Played",
                        "table": False,
                        "icon": None,
                        "parent": None,
                        "shown": False,
                        "read_only": False,
                        "own": False,
                    }
                ],
            }
        ),
    )
    site.open("#notion")
    page.get_by_role("button", name="Connect Notion…").click()
    window = page.locator(".notion-connect")
    field = window.get_by_label("API token")
    same(field.get_attribute("type"), "password", "the key is not shown")
    site.healthy()
    field.fill("wrong")
    window.get_by_role("button", name="Connect", exact=True).click()
    window.get_by_text("Notion does not accept this key").wait_for()
    field.fill("right ")
    field.press("Enter")
    page.locator(".notion-choice .tree label", has_text="Played").wait_for()
    same((sent, window.count()), ([{"key": "wrong"}, {"key": "right"}], 0), "sent")
    same(
        page.locator(".notion-choice").get_by_role("button", name="Disconnect").count(),
        1,
        "the owner can disconnect it",
    )
    choice = page.locator(".notion-choice")
    assert choice.locator("label", has_text="Played").locator("input").is_checked(), (
        "what was given in Notion is ticked"
    )
    assert choice.get_by_role("button", name="Save").is_enabled(), "and waits for Save"
    choice.get_by_role("button", name="Cancel").click()
    page.get_by_text("No pages are open yet").wait_for()
    # With the button there is no key to copy, and Notion sends the person back with the answer.
    state.update(connections=[], button=True)
    page.route(
        re.compile(r"/notion/connect$"),
        lambda route: route.fulfill(json={"url": site.url + f"/workspace/?team={site.team}&notion=cancelled#notion"}),
    )
    site.open("#notion")
    page.get_by_role("button", name="Connect Notion…").click()
    window.get_by_role("button", name="Connect with a key instead").wait_for()
    same(window.locator("input").count(), 0, "no field for a key")
    window.get_by_role("button", name="Continue in Notion").click()
    site.toast("you have cancelled it there")
    assert "notion=" not in page.evaluate("location.search"), "the answer is said once"
    state["connections"] = [{"id": INSIDE, "kind": "oauth", "name": "Lab", "ready": True, "connected_by": "Clara"}]
    page.route(
        re.compile(r"/notion/connections/[0-9a-f-]{36}/pages$"),
        lambda route: route.fulfill(
            json={
                "revision": 1,
                "show_new": False,
                "partial": False,
                "pages": [
                    {
                        "id": PAGE,
                        "title": "Given in Notion",
                        "table": False,
                        "icon": None,
                        "parent": None,
                        "shown": False,
                        "read_only": False,
                        "own": False,
                    }
                ],
            }
        ),
    )
    site.open(f"&notion={INSIDE}#notion")
    choice.locator("label", has_text="Given in Notion").wait_for()
    state.update(role="member", connections=[])
    site.open("#notion")
    page.get_by_text("The owner of the team can connect it.").wait_for()
    same(page.locator(".notion-none button").count(), 0, "a member has nothing to press")


@check("notion", expect=(422,))
def a_long_list_of_pages_is_seen_whole(site):
    """Nothing out of sight is ticked by itself, the window counts what is open, and it stands still while it is being saved."""
    page, sent, waiting = site.page, [], []
    many = {"count": 101}
    played(site, lambda _: {"blocks": [{"id": "one", "type": "paragraph", "text": words("Text"), "edit": "Text"}]})
    page.route(
        re.compile(r"/notion/connections$"),
        lambda route: route.fulfill(
            json={
                "may_connect": True,
                "may_choose": True,
                "connections": [{"id": "lab", "kind": "key", "name": "Lab", "ready": True, "connected_by": None}],
            }
        ),
    )

    def answer(route):
        if route.request.method == "GET":
            return route.fulfill(
                json={
                    "revision": 1,
                    "show_new": False,
                    "partial": False,
                    "pages": [
                        {
                            "id": f"p{number}",
                            "title": f"Page {number}.",
                            "table": False,
                            "icon": None,
                            "parent": None,
                            "shown": False,
                            "read_only": False,
                            "own": False,
                        }
                        for number in range(many["count"])
                    ],
                }
            )
        sent.append(route.request.post_data_json)
        waiting.append(route)

    page.route(re.compile(r"/notion/connections/lab/pages$"), answer)
    site.open(f"#notion/{PAGE}")
    act(page, "Pages…")
    window = page.locator(".notion-choice")
    rows, count, save = (
        window.locator(".tree label"),
        window.locator(".tree-count"),
        window.get_by_role("button", name=re.compile("Sav")),
    )
    count.wait_for()
    same(
        (rows.count(), window.locator(".tree input:checked").count(), save.is_disabled()),
        (100, 0, True),
        "none is ticked while one is out of sight",
    )
    same(count.inner_text(), "101 in the list, none is open for the team", "count")
    window.get_by_role("button", name="Show more · 1 left").click()
    same((rows.count(), window.locator(".tree-more").count()), (101, 0), "all are seen")
    box = window.locator("label", has_text="Page 100.").locator("input")
    box.click()
    same(count.inner_text(), "Open for the team: 1 of 101 · can be edited: 1", "count")
    site.healthy()
    save.click()
    eventually(lambda: len(waiting), 1, "sent")
    same(
        [
            box.is_disabled(),
            window.get_by_role("button", name="Page 100.: can be edited").is_disabled(),
            window.locator("footer input").is_disabled(),
            window.get_by_role("button", name="Cancel").count(),
        ],
        [True, True, True, 0],
        "nothing changes while it is being saved",
    )
    waiting.pop().fulfill(status=422, json={"detail": "Not this time"})
    window.get_by_text("Not this time").wait_for()
    same((box.is_disabled(), box.is_checked()), (False, True), "after a refusal the choice is still here")
    save.click()
    eventually(lambda: len(waiting), 1, "sent again")
    waiting.pop().fulfill(status=204)
    window.wait_for(state="detached")
    same([[one["id"] for one in item["pages"] if one["shown"]] for item in sent], [["p100"]] * 2, "sent")
    # Closed while it is being saved and opened again: the new window waits for the end and is not closed by the late answer.
    act(page, "Pages…")
    box.or_(window.get_by_role("button", name="Show more · 1 left")).first.click()
    window.locator("label", has_text="Page 1.").locator("input").click()
    save.click()
    eventually(lambda: len(waiting), 1, "sent once more")
    page.keyboard.press("Escape")
    window.wait_for(state="detached")
    act(page, "Pages…")
    window.get_by_text("Looking in Notion…").wait_for()
    waiting.pop().fulfill(status=204)
    site.toast("Saved for the whole team")
    count.wait_for()
    site.idle(300)
    same(rows.count(), 100, "the new window stays")
    window.locator("label", has_text="Page 1.").locator("input").click()
    save.click()
    eventually(lambda: len(waiting), 1, "sent from the new window")
    page.keyboard.press("Escape")
    waiting.pop().fulfill(status=422, json={"detail": "Not this time"})
    site.toast("Pages of Notion are not saved. Not this time")
    many["count"] = 100  # all of them fit: what was given in Notion is ticked
    act(page, "Pages…")
    count.wait_for()
    same((rows.count(), window.locator(".tree input:checked").count()), (100, 100), "ticked and seen")


@check("notion", expect=(404,))
def the_last_page_is_closed(site):
    """The page on the screen is closed for the team: the way to the other pages or to the choice of pages stays."""
    page, state = site.page, {"pages": [{"id": PAGE, "title": "Played", "table": False, "icon": None}]}
    page.route(re.compile(r"/notion(\?fresh=true)?$"), lambda route: route.fulfill(json=state))
    page.route(
        re.compile(r"/notion/connections$"),
        lambda route: route.fulfill(
            json={
                "may_connect": True,
                "may_choose": True,
                "by_button": False,
                "connections": [{"id": "lab", "kind": "key", "name": "Lab", "ready": True, "connected_by": None}],
            }
        ),
    )
    page.route(
        re.compile(r"/notion/pages/"), lambda route: route.fulfill(status=404, json={"detail": "Notion page not found"})
    )
    site.open(f"#notion/{INSIDE}")
    page.get_by_text("Notion page not found").wait_for()
    button = lambda name: page.get_by_role("button", name=name, exact=True)
    same(
        actions(page),
        ["Open by link…", "Pages…", "Refresh", "Order of tabs…"]
        if len(state["pages"]) > 1
        else ["Open by link…", "Pages…", "Refresh"],
        "no actions with a page that is not here",
    )
    button("Open the pages of the team").wait_for()
    state["pages"] = []
    site.open(f"#notion/{PAGE}")
    button("Choose pages…").wait_for()
    same(
        (button("Notion: actions").count(), button("Open the pages of the team").count()),
        (0, 0),
        "nothing else to press",
    )


@check("notion")
def the_team_corrects_the_columns(site):
    """The window shows what the site has found by itself. After Save the rows are read as the team has said, and the title is not shown twice."""
    page, sent, state = site.page, [], {"named": False}
    cell = lambda text: {"text": words(text), "edit": text}

    def answer(_):
        row = {"id": "row", "url": None, "cells": [cell("17"), cell("Attention Is All You Need"), cell("A. Vaswani")]}
        table = {
            "id": "table",
            "title": "Works",
            "next": None,
            "rows": [row],
            "columns": [
                {"name": "Key", "type": "title"},
                {"name": "Work", "type": "rich_text"},
                {"name": "Who", "type": "rich_text"},
            ],
        }
        if state["named"]:
            row["name"] = "Attention Is All You Need"
            table["setup"] = {
                "revision": 1,
                "papers": True,
                "title": "Work",
                "url": None,
                "authors": None,
                "year": None,
                "note": None,
            }
        return {"blocks": [{"id": "base", "type": "child_database", "text": [], "title": "Works", "tables": [table]}]}

    def save(route):
        sent.append(route.request.post_data_json)
        state["named"] = True
        route.fulfill(status=204)

    played(site, answer)
    page.route(re.compile(r"/notion/tables/table/columns$"), save)
    site.open(f"#notion/{PAGE}")
    entry = page.locator(".notion-entry-text").first
    entry.wait_for()
    same(entry.inner_text().split("\n")[0], "17", "the site takes the first column")
    act(page, "Columns…")
    window = page.locator(".notion-columns")
    picker = lambda name: window.get_by_role("button", name=re.compile("^" + name))
    same(
        (picker("Title").inner_text().split("\n")[0], window.get_by_role("button", name="Save").is_disabled()),
        ("Auto · Key", True),
        "what is found by itself",
    )
    site.healthy()
    window.get_by_text("Rows are articles").click()
    same(window.locator(".picker").count(), 1, "without articles only the title matters")
    window.get_by_text("Rows are articles").click()
    picker("Title").click()
    page.locator(".menu").get_by_text("Work", exact=True).click()
    window.get_by_role("button", name="Save").click()
    window.wait_for(state="detached")
    same(
        sent,
        [
            {
                "page": PAGE,
                "revision": 0,
                "papers": True,
                "title": "Work",
                "url": None,
                "authors": None,
                "year": None,
                "note": None,
            }
        ],
        "sent",
    )
    eventually(lambda: entry.inner_text().split("\n")[0], "Attention Is All You Need", "the title")
    same(entry.inner_text().count("Attention"), 1, "the title is not shown twice")
    same("17" in entry.inner_text(), True, "the first column is still seen")


@check("notion", phone=True)
def tabs_are_dots_only_when_they_do_not_fit(site):
    """On the phone the pages and the parts are buttons while there is room for them, and dots with names when there is not."""
    page, state = site.page, {"pages": 2, "parts": 2}
    names = ["Sources", "Tasks", "Experiments", "Meeting notes", "Drafts", "Datasets"]
    played(
        site,
        lambda _: {
            "blocks": [
                {"id": f"part{index}", "type": "child_page", "text": [], "title": names[index]}
                for index in range(state["parts"])
            ]
        },
    )
    page.route(
        re.compile(r"/notion(\?fresh=true)?$"),
        lambda route: route.fulfill(
            json={
                "pages": [
                    {
                        "id": PAGE if not index else f"{index:08}-0000-4000-8000-000000000000",
                        "title": names[index],
                        "table": False,
                        "icon": None,
                    }
                    for index in range(state["pages"])
                ]
            }
        ),
    )
    rows = lambda: [page.locator(kind).get_attribute("data-dots") for kind in (".notion-pages", ".notion-parts")]
    title = page.locator(".notion-content > h2")
    for pages, parts in ((2, 2), (6, 2), (2, 6), (6, 6)):
        state.update(pages=pages, parts=parts)
        site.open("#library")
        site.open(f"#notion/{PAGE}")
        page.reload()
        page.locator(".notion-parts button").nth(parts - 1).wait_for(state="attached")
        eventually(
            rows, ["true" if count > 2 else None for count in (pages, parts)], f"{pages} pages and {parts} parts"
        )
        same(title.bounding_box()["height"] > 10, pages > 2, "the page is named when its tab is a dot")
        same(page.evaluate("document.documentElement.scrollWidth <= innerWidth"), True, "the page does not go sideways")
    # Not more than 16 in a row. The rest wait in its last button, and the open one is always seen.
    names[:] = [f"Page {index}" for index in range(20)]
    state.update(pages=20)
    page.reload()
    row = page.locator(".notion-pages button")
    eventually(row.count, 17, "16 pages and the button of the rest")
    boxes = [row.nth(index).bounding_box() for index in (0, 16)]
    same(boxes[0]["x"] >= 0 and boxes[1]["x"] + boxes[1]["width"] <= 390, True, "all of them are on the screen")
    page.mouse.move(boxes[1]["x"] + boxes[1]["width"] / 2, boxes[1]["y"] + 26)
    page.mouse.down()
    eventually(page.locator(".slide-name").inner_text, "4 more…", "the name of the last dot")
    site.idle(250)
    plate = page.locator(".slide-name").bounding_box()
    same(
        page.evaluate(
            "([x, y]) => { const plate = document.querySelector('.slide-name'); plate.style.pointerEvents = 'auto'; const seen = plate.contains(document.elementFromPoint(x, y)); plate.style.pointerEvents = ''; return seen }",
            [plate["x"] + plate["width"] / 2, plate["y"] + plate["height"] / 2],
        ),
        True,
        "the name is seen, nothing cuts it",
    )
    page.mouse.up()
    same(page.locator(".menu button").all_inner_texts(), names[16:], "the rest")
    page.locator(".menu").get_by_text("Page 18", exact=True).click()
    eventually(
        lambda: page.locator(".notion-pages button[aria-pressed=true]").text_content(),
        "Page 18",
        "it is in the row now",
    )
    same(row.count(), 17, "and the row is as long as before")
    names[:2] = ["Sources", "Tasks"]
    state.update(pages=2, parts=2)
    site.open(f"#notion/{PAGE}")
    page.reload()
    second = page.locator(".notion-pages button").nth(1)
    second.click()
    eventually(lambda: second.get_attribute("aria-pressed"), "true", "a button opens its page")
    # The same row changes its form together with the width of the window.
    page.set_viewport_size({"width": 150, "height": 700})
    eventually(lambda: rows()[0], "true", "a narrow window")
    page.set_viewport_size({"width": 390, "height": 700})
    eventually(rows, [None, None], "and a wide one again")


@check("notion", expect=(409, 422))
def the_window_of_columns_loses_nothing(site):
    """A late answer does not close a window that was opened again, somebody else's change is put under mine, and all tables can be chosen."""
    page, sent, waiting = site.page, [], []
    state = {"setup": None, "tables": 9}
    long = "important " * 20

    def answer(_):
        cell = lambda text: {"text": words(text), "edit": text}
        table = lambda index: {
            "id": f"table{index}",
            "title": "Works",
            "next": None,
            "columns": [
                {"name": "Key", "type": "title"},
                {"name": "Work", "type": "rich_text"},
                {"name": "Who", "type": "rich_text"},
            ],
            "rows": [
                {
                    "id": f"row{index}",
                    "url": None,
                    "cells": [cell("17"), cell("Test"), cell("A. Vaswani")],
                    "name": "Test",
                    "head": {
                        "title": "Test",
                        "fields": [
                            {"name": "Summary", "text": long, "url": None},
                            {"name": "Code", "text": "x", "url": "https://one.example/a"},
                            {"name": "Data", "text": "y", "url": "https://two.example/b"},
                        ],
                    },
                }
            ],
            **({"setup": state["setup"]} if index == 8 and state["setup"] else {}),
        }
        return (
            {
                "blocks": [
                    {
                        "id": "base",
                        "type": "child_database",
                        "text": [],
                        "title": "Works",
                        "tables": [table(index) for index in range(state["tables"])],
                    }
                ]
            }
            if state["tables"]
            else {"blocks": [{"id": "one", "type": "paragraph", "text": words("Text"), "edit": "Text"}]}
        )

    def save(route):
        sent.append((route.request.url.split("/tables/")[1], route.request.post_data_json))
        waiting.append(route)

    played(site, answer)
    page.route(re.compile(r"/notion/tables/[^/]+/columns$"), save)
    site.open(f"#notion/{PAGE}")
    page.locator(".notion-database").nth(8).wait_for()
    window = page.locator(".notion-columns")
    kind, button = window.locator("input[type=checkbox]"), window.get_by_role("button", name=re.compile("^Sav"))

    def open_last():
        act(page, "Columns…")
        names = page.locator(".menu button")
        same((names.count(), names.last.inner_text()), (9, "Works: Key, Work, Who (9)"), "every table can be chosen")
        names.last.click()

    open_last()
    kind.click()
    button.click()
    eventually(lambda: len(waiting), 1, "sent")
    page.keyboard.press("Escape")
    window.wait_for(state="detached")
    open_last()
    window.get_by_text("Saving the last change…").wait_for()
    state["setup"] = {
        "revision": 1,
        "papers": False,
        "title": None,
        "url": None,
        "authors": None,
        "year": None,
        "note": None,
    }
    waiting.pop().fulfill(status=204)
    kind.wait_for()
    same((kind.is_checked(), sent[0][0]), (False, "table8/columns"), "the new window stays and shows what was saved")
    # Somebody else has named the authors meanwhile.
    kind.click()
    button.click()
    eventually(lambda: len(waiting), 1, "sent again")
    state["setup"] = {**state["setup"], "revision": 2, "authors": "Who"}
    waiting.pop().fulfill(status=409, json={"detail": "Someone else has just changed these columns"})
    window.get_by_text("Their change is here now, and yours is kept").wait_for()
    same(
        (kind.is_checked(), window.locator(".picker").nth(2).inner_text().split("\n")[0]), (True, "Who"), "both changes"
    )
    button.click()
    eventually(lambda: len(waiting), 1, "sent once more")
    same((sent[-1][1]["revision"], sent[-1][1]["papers"], sent[-1][1]["authors"]), (2, True, "Who"), "on top of theirs")
    page.keyboard.press("Escape")
    waiting.pop().fulfill(status=422, json={"detail": "Not this time"})
    site.toast("Columns are not saved. Not this time")
    # The view Table: what does not fit beside the title is behind More.
    first = page.locator(".notion-database").first
    first.get_by_role("radio", name="Table").click()
    more = first.locator("tbody th .notion-more")
    same("important" in first.locator("tbody th").inner_text(), False, "folded")
    more.click()
    text = first.locator("tbody th").inner_text()
    same((long.strip() in text, "two.example" in text), (True, True), "the whole title")
    more.click()
    same("important" in first.locator("tbody th").inner_text(), False, "folded again")
    state["tables"] = 0
    page.reload()
    page.get_by_text("Text", exact=True).wait_for()
    same("Columns…" in actions(page), False, "a page without tables has nothing to explain")
