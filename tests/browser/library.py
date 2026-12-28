"""The library: sections, search, cards, adding papers."""

import re
from uuid import uuid4

from tests.browser.frame import check, eventually, same

PDF = b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj 2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj 3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 200 200]>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF"


def ready(site, place="#library"):
    site.open(place)
    site.page.locator(".library-look").wait_for()
    site.page.locator(".paper-card").first.wait_for()


def titles(site):
    return site.page.locator(".paper-card .paper-open").evaluate_all(
        "cards => cards.map(card => card.getAttribute('aria-label'))"
    )


def card(site, title):
    return site.page.locator(".paper-card").filter(has=site.page.get_by_role("button", name=title, exact=True))


def chip(site, name):
    return site.page.locator(".library-row [data-chip]").filter(has_text=re.compile("^" + re.escape(name) + r"\d+$"))


def paper(site, id):
    return next((item for item in site.library()["papers"] if item["id"] == id), None)


def ask(site, text):
    site.page.locator("dialog input").fill(text)
    site.page.locator("dialog button[type=submit]").click()


@check("library")
def list_shows_what_the_server_has(site):
    ready(site)
    library = site.library()
    groups, papers = library["groups"], library["papers"]
    same(sorted(titles(site)), sorted(item["title"] for item in papers), "papers")
    assert site.page.locator(".library-look small").inner_text().startswith(f"{len(papers)} papers · ")
    same(chip(site, "All").locator("small").inner_text(), str(len(papers)))
    for group in groups:
        mine = [item["title"] for item in papers if item["group_id"] == group["id"]]
        same(chip(site, group["name"]).locator("small").inner_text(), str(len(mine)), group["name"])
        chip(site, group["name"]).click()
        eventually(lambda: sorted(titles(site)), sorted(mine), group["name"])
    chip(site, groups[-1]["name"]).click()  # a second press shows all again
    eventually(lambda: len(titles(site)), len(papers), "all papers")
    if any(item["group_id"] is None for item in papers):
        chip(site, "No section").click()
        eventually(lambda: len(titles(site)), sum(item["group_id"] is None for item in papers), "no section")
    site.healthy()


@check("library")
def cards(site):
    ready(site)
    for item in site.library()["papers"]:
        view, meta = card(site, item["title"]).first, item["metadata"]
        view.scroll_into_view_if_needed()
        badges = view.locator(".paper-badges").inner_text().upper()
        same(
            ("PDF" in badges, "MD" in badges.split(), "METHOD" in badges),
            (item["pdf_size"] is not None, item["has_markdown"], bool(item.get("preview"))),
            item["title"],
        )
        if meta.get("year"):
            assert str(meta["year"]) in view.locator(".paper-card-copy").inner_text(), item["title"]
        if item.get("preview"):
            view.locator("iframe.on").wait_for()
        else:
            eventually(view.locator(".paper-cover > img").count, 1, "cover of " + item["title"])
    same(site.page.locator(".katex-error").count(), 0, "formulas")
    wrong = site.page.evaluate("""() => [...document.querySelectorAll('.paper-card')].filter(card => { const box = card.getBoundingClientRect()
        return [...card.querySelectorAll('.paper-card-title,.paper-card-copy small,.paper-badges,.paper-status')].some(part => { const own = part.getBoundingClientRect(); return own.right > box.right + 1 || own.bottom > box.bottom + 1 }) }).map(card => card.innerText.slice(0, 60))""")
    same(wrong, [], "text leaves the card")


@check("library")
def covers_shrink_as_a_whole(site):
    """A presentation on a card is always drawn in one size, so its texts and shapes keep their places on every screen."""
    ready(site)
    page = site.page
    for width in (1360, 700, 390, 320):
        page.set_viewport_size({"width": width, "height": 900})
        frame = page.locator(".paper-cover iframe").first
        frame.wait_for(state="attached")
        eventually(
            lambda: (
                frame.evaluate("""frame => { const own = frame.getBoundingClientRect(), card = frame.parentElement.getBoundingClientRect()
            return [frame.offsetWidth, frame.offsetHeight, Math.abs(own.width - card.width) < 1.5, Math.abs(own.height - card.height) < 1.5] }""")
            ),
            [960, 600, True, True],
            f"a cover on a screen {width} wide",
        )


@check("library")
def search(site):
    ready(site)
    page, papers = site.page, site.library()["papers"]
    field = page.locator(".libq input[type=search]")
    page.keyboard.press("/")
    same(page.evaluate("document.activeElement.type"), "search", "the key /")
    everything = {}
    for item in papers:
        meta, section = (
            item["metadata"],
            next((group["name"] for group in site.library()["groups"] if group["id"] == item["group_id"]), ""),
        )
        everything[item["title"]] = " ".join(
            str(value)
            for value in (
                item["title"],
                meta.get("authors"),
                meta.get("note"),
                meta.get("arxiv_id"),
                section,
                meta.get("year"),
            )
        ).lower()
    for word in ("visual", "VISUAL", "2026", "same circuit", "evans", "9901.0000", "judges"):
        field.fill(word)
        # Everything with these letters is found, whatever else is close to it.
        wanted = {title for title, text in everything.items() if all(part in text for part in word.lower().split())}
        eventually(
            lambda: (
                page.locator(".library-row.searching").count() == 1
                and wanted <= set(titles(site))
                and 0 < len(titles(site)) < len(papers) + 1
            ),
            True,
            word,
        )
    field.fill("совсем ничего такого")
    page.get_by_text("Nothing in the library matches").wait_for()
    field.press("Escape")
    same(field.input_value(), "", "Esc")
    eventually(lambda: len(titles(site)), len(papers))
    group = site.library()["groups"][0]["name"]
    chip(site, group).click()
    field.fill("the")
    chip(site, "Found").wait_for()
    field.fill("")
    eventually(lambda: chip(site, group).get_attribute("aria-pressed"), "true", "the open section is back")


@check("library")
def search_by_meaning(site):
    """The beginning of an abstract, without its title, brings the paper itself first."""
    ready(site)
    page = site.page
    field = page.locator(".libq input[type=search]")
    asked = 0
    for item in site.library()["papers"]:
        text = " ".join((item["metadata"].get("abstract") or "").split()[:14])
        if len(text) < 60 or "$" in text or asked == 6:
            continue
        asked += 1
        field.fill(text)
        eventually(lambda: titles(site)[:1], [item["title"]], text)
    field.fill("quantum chemistry of football")
    page.get_by_text("Nothing in the library matches").wait_for()
    same(page.locator(".paper-badges", has_text="by meaning").count(), 0)
    # Every letter is answered by the page itself, the server is asked once, after a pause.
    requests = []
    page.on("request", lambda request: requests.append(request.url) if "/library/search" in request.url else None)
    field.fill("")
    field.press_sequentially("hallucination", delay=60)
    page.locator(".library-row.searching").wait_for()
    site.idle(500)
    same(len(requests), 1, "requests for one word")
    page.route("**/library/search?*", lambda route: route.abort())
    field.fill("")
    shown = []
    for letter in "circuit":
        field.press_sequentially(letter)
        shown.append(len(titles(site)))
        same(page.get_by_text("Nothing in the library matches").count(), 0, letter)
    assert 0 < shown[-1] < shown[0], f"the list gets shorter with every letter: {shown}"
    page.unroute("**/library/search?*")


@check("library")
def sorting_and_filters(site):
    ready(site)
    page, papers = site.page, site.library()["papers"]
    tools = page.locator(".library-tools")
    usual = titles(site)
    same((page.locator(".shelf-name").count(), len(usual)), (0, len(papers)), "one list without sections")
    used = {item["title"]: item["task_count"] for item in papers}
    counts = [used[title] for title in usual]
    same(counts, sorted(counts, reverse=True), "the papers of many tasks are first")
    tools.get_by_text("Filter").click()
    site.menu("By date added")
    newest = [
        item["title"]
        for item in sorted(papers, key=lambda item: (-(item["metadata"].get("created_at") or 0), -item["id"]))
    ]
    eventually(lambda: titles(site), newest, "by date")
    page.reload()
    page.locator(".day-name").first.wait_for()
    same(titles(site), newest, "after a reload")
    for name, test in (
        ("In work", lambda meta: meta.get("status") == "work"),
        ("Dropped", lambda meta: meta.get("status") == "dropped"),
        ("Needs presentation", lambda meta: bool(meta.get("needs_viz"))),
    ):
        count = sum(test(item["metadata"]) for item in papers)
        tools.locator("button").first.click()
        site.menu(f"{name} · {count}")
        if count:
            eventually(lambda: len(titles(site)), count, name)
        else:
            page.get_by_text("No papers with this mark here.").wait_for()
        tools.get_by_label("Remove the filter: " + name).click()
        eventually(lambda: len(titles(site)), len(papers), "without the filter")
    tools.get_by_text("Filter").click()
    site.menu("By section")
    page.locator(".shelf-name").first.wait_for()
    tools.get_by_text("Filter").click()
    site.menu("By section")  # pressed again, it goes
    page.locator(".shelf-name").first.wait_for(state="hidden")
    same(titles(site), usual, "the usual list is back")


@check("library")
def the_most_used_are_first(site):
    """By the number of tasks, then by name. In a section the order is the same."""
    papers = site.library()["papers"]
    group = max(site.library()["groups"], key=lambda group: sum(item["group_id"] == group["id"] for item in papers))
    mine = [item for item in papers if item["group_id"] == group["id"]]
    last = max(mine, key=lambda item: item["title"].casefold())
    for index in range(max(item["task_count"] for item in papers) + 1):
        task = site.new_task(f"Uses the last paper {index}")
        site.api("POST", f"/tasks/{task['id']}/papers", {"attach": [last["id"]], "detach": []})
    ready(site)

    def wanted(items):
        return site.page.evaluate(
            """items => { const names = new Intl.Collator('en', { numeric: true, ignorePunctuation: true })
            return items.sort((a, b) => b.task_count - a.task_count || names.compare(a.title, b.title) || a.id - b.id).map(item => item.title) }""",
            items,
        )

    now = site.library()["papers"]
    same((titles(site)[0], titles(site)), (last["title"], wanted(now)), "all papers")
    chip(site, group["name"]).click()
    eventually(lambda: titles(site), wanted([item for item in now if item["group_id"] == group["id"]]), "a section")


@check("library")
def status_on_a_card(site):
    item = next(item for item in site.library()["papers"] if not item["metadata"].get("status"))
    ready(site)
    view = card(site, item["title"])
    for name, field, value in (
        ("In work", "status", "work"),
        ("Dropped", "status", "dropped"),
        ("Not decided", "status", ""),
        ("▶ Needs presentation", "needs_viz", True),
    ):
        site.press(view.locator(".paper-status"))
        site.menu(name)
        eventually(lambda: paper(site, item["id"])["metadata"].get(field) or "", value or "", name)
        site.toast()
    eventually(
        lambda: "needs a presentation" in view.locator(".paper-status").get_attribute("aria-label"),
        True,
        "flag on the card",
    )


@check("library")
def choose_several(site):
    ready(site)
    page, library = site.page, site.library()
    more = page.get_by_label("More", exact=True)
    more.click()
    site.menu("Select papers")
    bar = page.locator(".library-bar")
    same(bar.locator("b").inner_text(), "0 chosen")
    bar.get_by_text("All", exact=True).click()
    same(bar.locator("b").inner_text(), f"{len(library['papers'])} chosen")
    bar.get_by_text("None", exact=True).click()
    page.locator(".paper-open").nth(0).click()
    page.locator(".paper-open").nth(3).click(modifiers=["Shift"])
    same(bar.locator("b").inner_text(), "4 chosen", "a range with Shift")
    ids = [
        int(value)
        for value in page.locator(".paper-open[aria-pressed=true]").evaluate_all(
            "cards => cards.map(card => card.dataset.paper)"
        )
    ]
    bar.get_by_text("Mark…").click()
    site.menu("Dropped")
    eventually(lambda: [paper(site, id)["metadata"].get("status") for id in ids], ["dropped"] * 4)
    eventually(bar.locator("b").inner_text, "0 chosen", "the choice is cleared")
    for id in ids[:2]:
        page.locator(f"[data-paper='{id}']").click()
    bar.get_by_text("Move to…").click()
    site.menu("+ New section…")
    ask(site, "Отобранные")
    eventually(
        lambda: sorted(
            item["id"]
            for item in site.library()["papers"]
            if item["group_id"]
            == next((group["id"] for group in site.library()["groups"] if group["name"] == "Отобранные"), 0)
        ),
        sorted(ids[:2]),
        "moved",
    )
    eventually(bar.locator("b").inner_text, "0 chosen")
    page.locator(f"[data-paper='{ids[3]}']").click()
    delete = bar.locator("button", has_text="Delete")
    delete.click()
    same(paper(site, ids[3]) is not None, True, "one press")
    delete.click()
    eventually(lambda: paper(site, ids[3]), None, "deleted")
    page.keyboard.press("Escape")
    eventually(bar.count, 0, "Esc ends the choice")
    page.locator(".paper-open").first.click(modifiers=["Meta"])
    same(bar.locator("b").inner_text(), "1 chosen", "with the command key")
    bar.get_by_text("Done").click()


@check("library", expect=(409,))
def sections(site):
    ready(site)
    page = site.page
    more = page.get_by_label("More", exact=True)
    names = lambda: [group["name"] for group in site.library()["groups"]]
    before = names()
    more.click()
    site.menu("New section…")
    ask(site, "Проба")
    eventually(names, before + ["Проба"], "added")
    page.get_by_text("This section is empty").wait_for()
    more.click()
    site.menu("New section…")
    ask(site, before[0])
    site.toast()
    same(names(), before + ["Проба"], "the same name twice")
    more.click()
    site.menu("Rename “Проба”…")
    ask(site, "Проба 2")
    eventually(names, before + ["Проба 2"], "renamed")
    more.click()
    site.menu("Move left")
    eventually(names, before[:-1] + ["Проба 2", before[-1]], "moved")
    chip(site, before[0]).click()
    count = sum(item["group_id"] == site.library()["groups"][0]["id"] for item in site.library()["papers"])
    loose = sum(item["group_id"] is None for item in site.library()["papers"])
    more.click()
    site.menu("Delete section…")
    page.locator("dialog button", has_text="Cancel").click()
    same(before[0] in names(), True, "Cancel")
    more.click()
    site.menu("Delete section…")
    page.locator("dialog button", has_text=re.compile("^Delete$")).click()
    eventually(lambda: before[0] in names(), False, "deleted")
    same(sum(item["group_id"] is None for item in site.library()["papers"]), loose + count, "its papers stay")


@check("library")
def dragging(site):
    ready(site)
    page, library = site.page, site.library()
    first, second = library["groups"][0], library["groups"][1]
    item = paper(
        site, int(page.locator("[data-paper]").first.get_attribute("data-paper"))
    )  # the row of sections is on the screen with it
    target = next(group for group in library["groups"] if group["id"] != item["group_id"])

    def drag(source, target):
        source.scroll_into_view_if_needed()
        a, b = source.bounding_box(), target.bounding_box()
        page.mouse.move(a["x"] + a["width"] / 2, a["y"] + min(40, a["height"] / 2))
        page.mouse.down()
        page.mouse.move(a["x"] + a["width"] / 2 + 20, a["y"] + 30, steps=4)
        page.mouse.move(b["x"] + b["width"] / 2, b["y"] + b["height"] / 2, steps=8)
        page.mouse.up()

    drag(page.locator(f"[data-paper='{item['id']}']"), chip(site, target["name"]))
    eventually(lambda: paper(site, item["id"])["group_id"], target["id"], "a card on a section")
    same(page.locator(".article").count(), 0, "a drag does not open the article")
    order = lambda: [group["id"] for group in site.library()["groups"]]
    before = order()
    drag(chip(site, first["name"]), chip(site, second["name"]))
    eventually(order, [before[1], before[0], *before[2:]], "a section along the row")
    # To the very beginning: past the first section, onto All, which itself stays where it is.
    drag(chip(site, first["name"]), page.locator(".library-sections [data-chip=all]"))
    eventually(order, before, "the first place")
    same(
        page.locator(".library-sections [data-chip]").first.get_attribute("data-chip"), "all", "All is still the first"
    )
    # While a tab is held, the others make room for it. Escape puts everything back.
    site.idle(700)  # it still glides to its place
    a, b = chip(site, first["name"]).bounding_box(), chip(site, second["name"]).bounding_box()
    page.mouse.move(a["x"] + 20, a["y"] + 10)
    page.mouse.down()
    page.mouse.move(b["x"] + b["width"], b["y"] + 10, steps=8)
    site.idle(500)
    held = chip(site, first["name"]).bounding_box()
    same(
        (
            abs(held["x"] + 20 - b["x"] - b["width"]) < 3,
            abs(chip(site, second["name"]).bounding_box()["x"] - a["x"]) < 3,
        ),
        (True, True),
        "one is under the pointer, the other has moved",
    )
    page.keyboard.press("Escape")
    page.mouse.up()
    site.idle(500)
    same(abs(chip(site, first["name"]).bounding_box()["x"] - a["x"]) < 2, True, "back in its place")
    same(order(), before, "nothing is saved")


@check("library", expect=(400, 409, 415, 422))
def upload(site):
    ready(site)
    page = site.page
    field = page.locator(".libq input[type=file]")
    size = len(site.library()["papers"])
    field.set_input_files({"name": "Новая_статья.pdf", "mimeType": "application/pdf", "buffer": PDF})
    eventually(lambda: len(site.library()["papers"]), size + 1, "a PDF")
    added = max(site.library()["papers"], key=lambda item: item["id"])
    same((added["pdf_size"], "Новая" in added["title"]), (len(PDF), True), added["title"])
    field.set_input_files({"name": "Другое имя.pdf", "mimeType": "application/pdf", "buffer": PDF})
    page.locator(".toasts button", has_text="Open it").click()  # the same file is already here
    page.locator(".article h2").wait_for()
    same(page.url.split("#")[1], f"library/{added['id']}")
    page.get_by_label("Close").first.click()
    field.set_input_files(
        {"name": "Конспект.md", "mimeType": "text/markdown", "buffer": "# Конспект статьи\n\nФормула $a+b$".encode()}
    )
    eventually(lambda: "Конспект статьи" in [item["title"] for item in site.library()["papers"]], True, "a document")
    field.set_input_files({"name": "photo.png", "mimeType": "image/png", "buffer": b"png"})
    site.toast("Only PDF or .md files")
    size = len(site.library()["papers"])
    field.set_input_files({"name": "fake.pdf", "mimeType": "application/pdf", "buffer": b"<html>not a pdf</html>"})
    eventually(lambda: "Uploading" in page.locator(".toasts").inner_text(), False)
    same(len(site.library()["papers"]), size, "a file that is not a PDF")


@check("library")
def new_document(site):
    ready(site)
    page = site.page
    page.get_by_text("+ Add").click()
    site.menu("New .md document")
    area = page.locator(".mde-ta")
    area.fill("# Мой документ\n\n- [ ] дело\n\n$$\\int_0^1 x\\,dx$$\n\n| a | b |\n|---|---|\n| 1 | 2 |")
    eventually(lambda: "Мой документ" in [item["title"] for item in site.library()["papers"]], True, "saves itself", 8)
    page.locator(".mde-seg button", has_text="Read").click()
    page.locator(".mde-pv .katex-display").wait_for()
    same(
        (page.locator(".mde-pv table td").count(), page.locator(".mde-pv .mdck").count()), (2, 1), "table and check box"
    )
    page.get_by_label("Back").click()
    page.locator(".article h2", has_text="Мой документ").wait_for()
    page.get_by_label("Close").first.click()
    card(site, "Мой документ").wait_for()


@check("library", expect=(502, 503, 504, 422))
def articles_of_a_table(site):
    """Under a table with links to papers stands a line that opens them; a table with other links says nothing until the team explains it."""
    ready(site)
    page = site.page
    page.get_by_text("+ Add").click()
    site.menu("New .md document")
    page.locator(".mde-ta").fill(
        "# Tables here\n\n## Methods\n\n| Work | Where |\n|---|---|\n| Alpha method | https://example.org/alpha.pdf |\n| Beta method | https://example.org/beta.pdf |\n\n"
        "## Code\n\n| Repo | Link |\n|---|---|\n| Gamma | https://github.com/a/gamma |"
    )
    eventually(lambda: "Tables here" in [item["title"] for item in site.library()["papers"]], True, "saves itself", 8)
    page.get_by_label("Back").click()
    line = page.locator(".table-papers button")
    line.first.wait_for()
    same(line.all_inner_texts(), ["2 articles…"], "only the table with papers has the line")
    site.idle(400)  # a list closes when the page scrolls
    page.get_by_role("button", name="Columns…").click()
    page.locator(".menu").get_by_text("Code: Repo, Link").click()
    window = page.locator(".notion-columns")
    same(
        [text.split("\n")[0] for text in window.locator(".picker").all_inner_texts()],
        ["Auto · Repo", "Auto · Link", "Auto · not taken", "Auto · not taken", "Auto · all other columns"],
        "what is found",
    )
    window.locator(".picker").first.click()
    page.locator(".menu").get_by_text("Link", exact=True).click()
    window.get_by_role("button", name="Save").click()
    window.wait_for(state="detached")
    eventually(line.all_inner_texts, ["2 articles…", "1 article…"], "explained")
    site.healthy()
    line.first.click()
    rows = page.locator(".table-list li")
    same(rows.locator("a > span").all_inner_texts(), ["Alpha method", "Beta method"], "articles")
    rows.first.get_by_role("button", name="+ Library").click()
    rows.first.get_by_role("button", name="In library").wait_for(timeout=20000)
    same("Alpha method" in [item["title"] for item in site.library()["papers"]], True, "added")
    same(rows.nth(1).get_by_role("button", name="+ Library").count(), 1, "the other one waits")


@check("library")
def tables_of_a_document_that_changes(site):
    """Tables with the same header are different ones, and the articles are always of the text on the screen."""
    ready(site)
    page = site.page

    def text(first, second):
        return "# Changing\n\n" + "".join(
            f"## {name}\n\n| Paper | Link |\n|---|---|\n| {row} | https://example.org/{row}.pdf |\n\n"
            for name, row in (("Vision", first), ("Language", second))
        )

    made = site.api("POST", "/library/md", {"request_id": str(uuid4()), "text": text("one", "two"), "group_id": None})
    path = f"/library/{made['id']}/md"
    page.goto(page.url.split("#")[0] + f"#library/{made['id']}")
    lines, rows = page.locator(".table-papers button"), page.locator(".table-list li a > span")
    lines.nth(1).wait_for()
    for index, row in enumerate(("one", "two")):
        lines.nth(index).click()
        rows.first.wait_for()
        same(rows.all_inner_texts(), [row], "its own articles")
        page.locator(".table-list").get_by_label("Close").click()
    site.api("PUT", path, {"text": text("three", "four"), "revision": made["revision"]}, user="donna")
    page.get_by_role("button", name="Columns…").click()
    page.locator(".menu").get_by_text("Language: Paper, Link").click()
    window = page.locator(".notion-columns")
    window.locator(".picker").last.click()
    page.locator(".menu").get_by_text("Paper", exact=True).click()
    held = []
    page.route(re.compile(path + "$"), lambda route: held.append(route))
    window.get_by_role("button", name="Save").click()
    window.wait_for(state="detached")
    eventually(lambda: len(held), 1, "the new text is asked for")
    page.get_by_role("button", name="Columns…").click(
        timeout=3000
    )  # while it is on its way, the button and its list stay
    page.locator(".menu").get_by_text("Vision: Paper, Link").wait_for(timeout=3000)
    held[0].continue_()
    eventually(lambda: "three" in page.locator(".mdtw").first.inner_text(), True, "the new text is shown")
    same(page.locator(".menu").count(), 1, "the list is still open")
    page.keyboard.press("Escape")
    lines.first.click()
    rows.first.wait_for()
    same(rows.all_inner_texts(), ["three"], "articles of the new text")
    same(
        [bool(table["setup"]) for table in site.api("GET", path + "/tables")["tables"]],
        [False, True],
        "only one is explained",
    )
    site.healthy()


@check("library", expect=(409, 502, 503, 504, 429))
def arxiv_and_links(site):
    """Uses arXiv itself."""
    ready(site)
    page, papers = site.page, site.library()["papers"]
    field = page.locator(".libq input[type=search]")
    known = next(item for item in papers if item["metadata"].get("arxiv_id"))
    field.fill(known["metadata"]["arxiv_id"])
    field.press("Enter")
    page.locator(".toasts button", has_text="Open it").click(timeout=20000)
    page.locator(".article h2").wait_for()
    same(page.url.split("#")[1], f"library/{known['id']}", "a paper that is here already")
    page.get_by_label("Close").first.click()
    field = page.locator(".libq input[type=search]")
    field.fill(known["title"])  # the whole title, as people paste it
    field.press("Enter")
    page.locator(".library-results li").first.wait_for(timeout=25000)
    same(page.locator(".library-results button", has_text="In library").count() >= 1, True, "marked as added")
    field.press("Escape")
    eventually(page.locator(".library-results").count, 0, "Esc closes the results")


@check("library")
def from_notion(site):
    ready(site)
    page = site.page
    page.get_by_text("+ Add").click()
    site.menu("From Notion…")
    page.locator(".library-results li").first.wait_for(timeout=40000)
    rows = site.api("GET", "/notion/papers")["papers"]
    same(page.locator(".library-results li").count(), len(rows), "rows")
    same(
        [row["title"] for row in rows if not row["title"].strip() or not row["url"].startswith("http")],
        [],
        "rows without a title or a link",
    )
    page.locator(".library-results").get_by_label("Close").click()


@check("library")
def agent_task(site):
    item = site.library()["papers"][0]
    site.api("PATCH", f"/library/{item['id']}", {"needs_viz": True})
    ready(site)
    site.page.get_by_label("More", exact=True).click()
    site.menu("Copy task for an agent")
    site.toast("Task copied")
    text = site.page.evaluate("navigator.clipboard.readText()")
    assert item["title"] in text and f"#{item['id']}" in text, text[:300]


@check("library", phone=True)
def phone(site):
    ready(site)
    site.healthy()
    page = site.page
    page.locator(".paper-status").first.tap()
    box = page.locator(".menu").bounding_box()
    assert box["x"] >= 0 and box["x"] + box["width"] <= 390 and box["y"] >= 0 and box["y"] + box["height"] <= 844, box
    page.keyboard.press("Escape")
    page.locator(".paper-open").first.tap()
    page.locator(".article h2").wait_for()
    site.idle(600)
    site.healthy()
    wide = page.evaluate(
        "(() => { const box = document.querySelector('dialog[open]'); return box.scrollWidth - box.clientWidth })()"
    )
    assert wide <= 0, f"the article is wider than its window by {wide}"


@check("library")
def a_finger_slides_along_the_sections(site):
    """On the phone the sections are dots on a line, as the parts of a Notion page; the name of the open one stands under it."""
    page = site.page
    page.set_viewport_size({"width": 390, "height": 844})
    ready(site)
    tabs, name, opened = (
        page.locator(".library-sections button"),
        page.locator(".slide-name"),
        page.locator(".library-open"),
    )
    boxes = [tabs.nth(index).bounding_box() for index in range(tabs.count())]
    same(len(boxes) > 2 and boxes[-1]["x"] + boxes[-1]["width"] <= 390, True, "all of them are on the screen")
    same(opened.inner_text(), tabs.first.text_content(), "All is open")
    below = lambda index: (
        boxes[index]["x"] + boxes[index]["width"] / 2,
        boxes[index]["y"] + boxes[index]["height"] + 6,
    )
    page.mouse.move(*below(0))
    page.mouse.down()
    places = set()
    for index in range(len(boxes)):
        page.mouse.move(*below(index))
        eventually(
            lambda: tabs.nth(index).text_content().startswith(name.inner_text()), True, "the name under the finger"
        )
        if index == 0:
            site.idle(250)
        places.add((round(name.bounding_box()["x"]), round(name.bounding_box()["width"])))
    same(len(places), 1, "the name does not jump")
    end = name.bounding_box()["x"]
    page.mouse.move(389, below(-1)[1])
    eventually(
        lambda: 2 < name.bounding_box()["x"] - end < 18,
        True,
        "past the last dot the name goes a little after the finger",
    )
    page.mouse.move(*below(1))
    same(opened.inner_text(), tabs.first.text_content(), "nothing opens while the finger is down")
    page.mouse.up()
    eventually(lambda: tabs.nth(1).get_attribute("aria-pressed"), "true", "the section opens")
    eventually(opened.inner_text, tabs.nth(1).text_content(), "and is named")
    eventually(name.count, 0, "the name over the line fades")
    page.mouse.click(*below(1))
    site.idle(300)
    same(tabs.nth(1).get_attribute("aria-pressed"), "true", "a touch of the open one leaves it open")
    page.mouse.click(*below(0))
    eventually(lambda: tabs.first.get_attribute("aria-pressed"), "true", "All again")
    same(page.evaluate("document.documentElement.scrollWidth <= innerWidth"), True, "the page does not go sideways")
