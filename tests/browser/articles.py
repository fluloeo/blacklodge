"""One article: its fields, PDF, notes and presentations."""

import json
import re

from tests.browser.frame import check, eventually, same
from tests.browser.library import PDF, paper

SHOW = "<!doctype html><title>{0}</title><script src='/static/viz.js'></script><body><h1>{0}</h1></body>"


def ready(site, id, mode=""):
    site.open(f"#library/{id}{mode}")
    site.page.locator(".article h2").wait_for()


def inline(site, label):
    return site.page.locator(f".article [role=button][aria-label^='{label}:']")


def any_paper(site):
    return next(item for item in site.library()["papers"] if item["pdf_size"] and not item["has_markdown"])


@check("articles")
def every_article(site):
    library = site.library()
    page = site.page
    for item in library["papers"]:
        ready(site, item["id"])
        meta, full = item["metadata"], site.api("GET", f"/library/{item['id']}")
        same(
            page.locator(".article h2").inner_text(),
            item["title"] if "$" not in item["title"] else page.locator(".article h2").inner_text(),
        )
        texts = page.locator(".article").inner_text()
        for part in ("authors", "note", "abstract"):
            if meta.get(part) and "$" not in meta[part]:
                assert " ".join(meta[part].split())[:60] in " ".join(texts.split()), f"{part} of {item['title']}"
        same(page.locator(".article .katex-error").count(), 0, "formulas of " + item["title"])
        section = next((group["name"] for group in library["groups"] if group["id"] == item["group_id"]), "No section")
        same(page.locator(".article-section .picker span").inner_text(), section)
        same(
            page.get_by_text("Read", exact=True).count(), int(item["pdf_size"] is not None), "Read of " + item["title"]
        )
        if full["visualizations"]:
            page.locator(".visualization iframe").wait_for()
            frame = page.frame_locator(".visualization iframe")
            frame.locator("body *").first.wait_for(state="attached")
            same(
                page.locator(".visualization .bar").first.locator("button[aria-pressed]").count(),
                len(full["visualizations"]),
            )
        found = page.evaluate(
            "(() => { const box = document.querySelector('dialog[open]'); return box.scrollWidth - box.clientWidth })()"
        )
        assert found <= 0, f"{item['title']} is wider than its window"
    site.healthy()


@check("articles")
def every_pdf(site):
    page = site.page
    for item in site.library()["papers"]:
        if item["pdf_size"] is None:
            continue
        site.open(f"#library/{item['id']}/read")
        page.locator(".rdr-p canvas").first.wait_for(timeout=9000)
        eventually(lambda: page.locator(".rdr-pg span").inner_text() != "/ –", True, "pages of " + item["title"])
        same(page.locator(".rdr-err").count(), 0, item["title"])


@check("articles")
def reader(site):
    item = max(
        (item for item in site.library()["papers"] if item["pdf_size"]),
        key=lambda item: "arxiv" in str(item["metadata"].get("kind")),
    )
    ready(site, item["id"])
    page = site.page
    page.get_by_text("Read", exact=True).click()
    page.locator(".rdr-p canvas").first.wait_for()
    same(page.url.endswith("/read"), True)
    zoom = page.locator(".rdr-z").inner_text()
    page.locator(".rdr [data-k=in]").click()
    eventually(lambda: page.locator(".rdr-z").inner_text() != zoom, True, "zoom")
    page.locator(".rdr [data-k=out]").click()
    page.locator(".rdr-pg input").fill("3")
    page.locator(".rdr-pg input").press("Enter")
    eventually(page.locator(".rdr-pg input").input_value, "3", "page 3")
    page.locator(".rdr [data-k=find]").click()
    page.locator(".rdr-q input").fill("the")
    page.locator(".rdr-q input").press("Enter")
    eventually(lambda: any(sign.isdigit() for sign in page.locator(".rdr-q span").inner_text()), True, "matches", 10)
    page.locator(".rdr [data-k=theme]").click()
    page.locator(".rdr [data-k=close]").click()
    eventually(page.locator(".rdr").count, 0)
    page.locator(".article h2").wait_for()
    same(page.url.endswith(f"library/{item['id']}"), True, "address")


@check("articles")
def reader_pages(site):
    """Pages stay drawn after many trips down and up, links inside the file work, and the reader follows the theme."""
    page = site.page
    walk = """async () => {
        const view = document.querySelector('.rdr-sc');
        for (let turn = 0; turn < 5; turn++) for (const place of [view.scrollHeight, 0]) {
            for (const part of [.25, .5, .75]) {  // far pages give their pictures back only when others are drawn
                view.scrollTop = view.scrollHeight * part;
                await new Promise(done => setTimeout(done, 120));
            }
            view.scrollTop = place;
            const page = () => document.querySelector(place ? '.rdr-p:last-child' : '.rdr-p');
            for (let wait = 0; !page().querySelector('canvas'); wait++) {
                if (wait > 60) return `turn ${turn + 1}: page ${page().dataset.n} is empty`;
                await new Promise(done => setTimeout(done, 100));
            }
        }
        return '';
    }"""
    inside = lambda: page.locator(".rdr-links a").count()
    for item in sorted(
        (
            item
            for item in site.library()["papers"]
            if item["pdf_size"] and "arxiv" in str(item["metadata"].get("kind"))
        ),
        key=lambda item: item["pdf_size"],
    )[:4]:
        site.open(f"#library/{item['id']}/read")
        page.locator(".rdr-p canvas").first.wait_for(timeout=9000)
        same(page.evaluate(walk), "", item["title"])
        if inside():
            break
    eventually(lambda: inside() > 0, True, "links inside the file")
    shade = lambda: page.evaluate(
        "getComputedStyle(document.querySelector('.rdr')).backgroundColor.match(/\\d+/g).slice(0, 3).reduce((sum, part) => sum + +part, 0) / 3"
    )
    page.evaluate("window.blacklodgeTheme.setPreference('light')")
    eventually(lambda: shade() > 200, True, "light around the pages")
    page.locator(".rdr [data-k=theme]").click()
    eventually(lambda: shade() < 30, True, "night pages")
    page.locator(".rdr [data-k=theme]").click()
    page.evaluate("window.blacklodgeTheme.setPreference('dark')")
    eventually(lambda: shade() < 30, True, "dark around the pages")


@check("articles")
def text_fields(site):
    item = any_paper(site)
    ready(site, item["id"])
    page = site.page
    for label, key, text in (
        ("Title", "title", "Новое название $k$"),
        ("Authors", "authors", "А. Первый, Б. Второй"),
        ("Note", "note", "Заметка\nв две строки"),
        ("Abstract", "abstract", "Аннотация с $x$"),
    ):
        inline(site, label).click()
        field = page.locator(f".article textarea[aria-label={label}]")
        field.fill(text)
        field.press("ControlOrMeta+Enter") if label in ("Note", "Abstract") else field.press("Enter")
        eventually(lambda: (paper(site, item["id"]) | paper(site, item["id"])["metadata"]).get(key), text, label)
        inline(site, label).wait_for()
    inline(site, "Note").click()
    page.locator(".article textarea[aria-label=Note]").fill("")
    page.locator(".article textarea[aria-label=Note]").press("ControlOrMeta+Enter")
    eventually(lambda: paper(site, item["id"])["metadata"].get("note") or "", "", "an empty note")
    page.reload()
    page.locator(".article h2 .katex").wait_for()


@check("articles", expect=(400, 409, 422))
def details(site):
    papers = site.library()["papers"]
    item = next(item for item in papers if not item["metadata"].get("arxiv_id") and item["pdf_size"])
    ready(site, item["id"])
    page = site.page
    page.get_by_text("Edit details").click()
    page.get_by_label("Year").fill("20x6")
    page.locator(".article-details button").click()
    site.idle()
    same(paper(site, item["id"])["metadata"].get("year"), item["metadata"].get("year"), "a wrong year")
    page.get_by_label("Year").fill("2024")
    page.locator(".article-details").get_by_label("Link").fill("https://example.org/paper-of-test")
    page.locator(".article-details").get_by_label("Notion").fill(
        "https://www.notion.so/0123456789abcdef0123456789abcdef"
    )
    page.locator(".article-details button").click()
    eventually(page.locator(".article-details").count, 0, "closed after saving")
    meta = paper(site, item["id"])["metadata"]
    same((meta["year"], meta["source_url"]), (2024, "https://example.org/paper-of-test"))
    page.locator(".article-meta a", has_text="example.org").wait_for()
    other = next(row for row in papers if row["metadata"].get("source_url") and row["id"] != item["id"])
    page.get_by_text("Edit details").click()
    page.locator(".article-details").get_by_label("Link").fill(other["metadata"]["source_url"])
    page.locator(".article-details button").click()
    page.locator(".toasts button", has_text="Open it").wait_for()
    same(
        paper(site, item["id"])["metadata"]["source_url"],
        "https://example.org/paper-of-test",
        "a link of another paper",
    )


@check("articles")
def status_and_section(site):
    item = any_paper(site)
    ready(site, item["id"])
    page = site.page
    for name, value in (("In work", "work"), ("Dropped", "dropped"), ("Not decided", "")):
        page.locator(".article-status").get_by_text(name, exact=True).click()
        eventually(lambda: paper(site, item["id"])["metadata"].get("status") or "", value, name)
        eventually(page.locator(".article-status").get_by_text(name, exact=True).is_enabled, True)
    before = bool(paper(site, item["id"])["metadata"].get("needs_viz"))
    page.locator(".needs-viz").click()
    eventually(lambda: bool(paper(site, item["id"])["metadata"].get("needs_viz")), not before, "needs a presentation")
    site.press(page.locator(".article-section .picker"))
    site.menu("No section")
    eventually(lambda: paper(site, item["id"])["group_id"], None, "no section")
    eventually(page.locator(".article-section .picker").is_enabled, True)
    site.press(page.locator(".article-section .picker"))
    site.menu("+ New section…")
    page.locator("dialog.small-dialog input").fill("Из статьи")
    page.locator("dialog.small-dialog button[type=submit]").click()
    eventually(
        lambda: next(
            (group["name"] for group in site.library()["groups"] if group["id"] == paper(site, item["id"])["group_id"]),
            None,
        ),
        "Из статьи",
    )


@check("articles", expect=(404,))
def notes(site):
    item = any_paper(site)
    ready(site, item["id"])
    page = site.page
    page.get_by_text("Write notes (.md)").click()
    area = page.locator(".mde-ta")
    area.fill("Первый вариант")
    read = lambda: site.api("GET", f"/library/{item['id']}/md")["text"]
    eventually(read, "Первый вариант", "saved", 8)
    area.press("End")
    page.locator(".mde-tools [data-f=b]").click()
    page.keyboard.type("жирно")
    eventually(read, "Первый вариант**жирно**", "bold", 8)
    page.locator(".mde [data-k=close]").click() if page.locator(".mde").count() else page.get_by_label("Back").click()
    page.locator(".document-panel .markdown-view strong", has_text="жирно").wait_for()
    with page.expect_download() as download:
        page.locator(".document-panel a", has_text=".md").click()
    same(open(download.value.path(), encoding="utf-8").read(), "Первый вариант**жирно**", "download")
    page.locator(".document-panel").get_by_text("Full screen").click()
    page.locator(".mde-pv strong", has_text="жирно").wait_for()
    page.get_by_label("Back").click()
    remove = page.get_by_label("Remove the notes")
    remove.click()
    page.locator(".document-panel button.ask").click()
    eventually(lambda: paper(site, item["id"])["has_markdown"], False, "removed")


@check("articles", expect=(409,))
def notes_in_two_tabs(site):
    item = [item for item in site.library()["papers"] if item["pdf_size"] and not item["has_markdown"]][1]
    first = site.api("PUT", f"/library/{item['id']}/md", {"text": "Общий", "revision": 0})
    ready(site, item["id"], "/edit")
    page = site.page
    area = page.locator(".mde-ta")
    eventually(area.input_value, "Общий")
    site.api("PUT", f"/library/{item['id']}/md", {"text": "Алиса написал", "revision": first["revision"]}, user="donna")
    area.fill("Я написал")
    page.locator(".mde-conf:not([hidden])").wait_for(timeout=8000)
    same(
        (site.api("GET", f"/library/{item['id']}/md")["text"], area.input_value()),
        ("Алиса написал", "Я написал"),
        "nothing is lost",
    )


@check("articles")
def history_of_notes(site):
    item = [item for item in site.library()["papers"] if item["pdf_size"] and not item["has_markdown"]][2]
    first = site.api("PUT", f"/library/{item['id']}/md", {"text": "Старый текст", "revision": 0})
    site.api(
        "PUT",
        f"/library/{item['id']}/md",
        {"text": "Новый текст", "revision": first["revision"], "keep_previous": True},
        user="donna",
    )
    ready(site, item["id"], "/edit")
    page = site.page
    eventually(page.locator(".mde-ta").input_value, "Новый текст")
    page.locator("[data-k=hist]").click()
    page.locator(".mde-h button").nth(1).click()
    page.locator(".mde-pv", has_text="Старый текст").wait_for()
    page.get_by_role("button", name="Restore").first.click()
    eventually(lambda: site.api("GET", f"/library/{item['id']}/md")["text"], "Старый текст", "restored", 8)


@check("articles")
def presentations(site):
    item = next(item for item in site.library()["papers"] if not item.get("preview") and item["pdf_size"])
    ready(site, item["id"])
    page = site.page
    read = lambda: site.api("GET", f"/library/{item['id']}")["visualizations"]
    field = page.get_by_label("Visualization file")
    add = lambda name: field.set_input_files(
        {"name": name, "mimeType": "text/html", "buffer": SHOW.format(name).encode()}
    )
    page.get_by_text("Add visualization").wait_for()
    add("first_show.html")
    eventually(lambda: [show["title"] for show in read()], ["first show"], "added")
    bar = page.locator(".visualization .bar").first
    bar.get_by_text("Restart").click()
    page.frame_locator(".visualization iframe").locator("h1", has_text="first_show").wait_for()
    bar.get_by_text("Rename").click()
    page.locator("dialog.small-dialog input").fill("Метод")
    page.locator("dialog.small-dialog button[type=submit]").click()
    eventually(lambda: [show["title"] for show in read()], ["Метод"], "renamed")
    with page.expect_file_chooser() as chooser:
        bar.get_by_text("Replace").click()
    chooser.value.set_files({"name": "second.html", "mimeType": "text/html", "buffer": SHOW.format("second").encode()})
    page.frame_locator(".visualization iframe").locator("h1", has_text="second").wait_for()
    bar.get_by_text("History").click()
    page.get_by_label("Version:").click()
    page.locator(".menu button").last.click()
    page.frame_locator(".visualization iframe").locator("h1", has_text="first_show").wait_for()
    page.get_by_text("Restore this version").click()
    site.toast("Version restored")
    with page.expect_file_chooser() as chooser:
        bar.get_by_text("+ Add").click()
    chooser.value.set_files({"name": "third.html", "mimeType": "text/html", "buffer": SHOW.format("third").encode()})
    eventually(lambda: len(read()), 2, "a second one")
    eventually(bar.locator("button[aria-pressed]").count, 2, "tabs")
    eventually(bar.get_by_label("Remove visualization").is_enabled, True)
    bar.get_by_label("Remove visualization").click()
    bar.locator("button.ask").click()
    eventually(lambda: len(read()), 1, "removed")


@check("articles")
def replace_the_pdf(site):
    item = any_paper(site)
    ready(site, item["id"])
    site.page.locator(".article input[aria-label='PDF file']").set_input_files(
        {"name": "new.pdf", "mimeType": "application/pdf", "buffer": PDF}
    )
    eventually(lambda: paper(site, item["id"])["pdf_size"], len(PDF), "replaced")
    same(site.raw("GET", f"/library/{item['id']}/pdf")[0], PDF, "the new file")


@check("articles")
def delete_an_article(site):
    item = site.library()["papers"][-1]
    ready(site, item["id"])
    page = site.page
    page.get_by_label("Delete article").click()
    same(paper(site, item["id"]) is not None, True, "one press")
    page.locator(".article .actions button.ask").click()
    eventually(lambda: paper(site, item["id"]), None, "deleted")
    page.locator(".library-look").wait_for()
    eventually(page.locator(f"[data-paper='{item['id']}']").count, 0, "gone from the list")
    site.problems[:] = [problem for problem in site.problems if problem[0] != 404]


@check("articles", expect=(404,))
def odd_addresses(site):
    for place in ("#library/999999", "#library/999999/read", "#library/abc", "#library/1/nothing"):
        site.open(place)
        site.idle(500)
        assert site.page.locator(".library-look, .article, [role=alert]").count(), place


@check("articles", phone=True)
def presentation_on_the_phone(site):
    """The picture has room, the controls take one line, a finger turns the slides, and changes wait in the menu."""
    page, slides = site.page, 0
    for item in (item for item in site.library()["papers"] if item.get("preview")):
        ready(site, item["id"])
        frame = page.frame_locator(".visualization iframe")
        frame.locator("body").wait_for()
        site.idle(600)
        slides = frame.locator("#vz-dots button").count()
        if slides > 2:
            break
    assert slides > 2, "no presentation with slides"
    height = lambda name: frame.locator(name).evaluate("element => Math.round(element.getBoundingClientRect().height)")
    assert height("#vz-stage") > 200, height("#vz-stage")
    same(height("#vz-prev"), height("#vz-dots"), "one line")
    swipe = lambda way: frame.locator("#vz-stage").evaluate(
        """(stage, way) => {
      const at = x => [new Touch({ identifier: 1, target: stage, clientX: x, clientY: 200 })]
      stage.dispatchEvent(new TouchEvent('touchstart', { bubbles: true, touches: at(180), changedTouches: at(180) }))
      stage.dispatchEvent(new TouchEvent('touchend', { bubbles: true, touches: [], changedTouches: at(180 + way * 90) })) }""",
        way,
    )
    number = lambda: frame.locator("#vz-num").text_content().split(" ")[0]
    same(number(), "1")
    swipe(1)
    same(number(), "1", "nothing before the first one")
    swipe(-1)
    same(number(), "2", "the next slide")
    swipe(1)
    same(number(), "1", "and back")
    frame.locator("#vz-dots button").nth(2).tap()
    same(number(), "3", "a press on the strip")

    options = page.get_by_label("Presentation: options")
    same(page.locator(".bar-rest button").first.is_visible(), False, "the buttons of changes are in the menu")
    options.tap()
    site.menu("Rename…")
    page.get_by_role("textbox", name="Name", exact=True).fill("Named on the phone")
    page.locator(".small-dialog button", has_text=re.compile("^Save$")).tap()
    page.locator(".visualization .bar").get_by_text("Named on the phone").wait_for()
    before = page.locator(".visualization .bar button[aria-pressed]").count()
    options.tap()
    site.menu("Remove…")
    page.locator(".small-dialog button", has_text=re.compile("^Cancel$")).tap()
    same(page.locator(".visualization .bar button[aria-pressed]").count(), before, "cancelled")
    options.tap()
    site.menu("Remove…")
    page.locator(".small-dialog button", has_text=re.compile("^Remove$")).tap()
    eventually(lambda: page.get_by_text("Named on the phone").count(), 0, "removed")
    site.healthy()


@check("articles", phone=True)
def phone(site):
    item = next(item for item in site.library()["papers"] if item.get("preview"))
    site.api("PATCH", f"/library/{item['id']}", {"abstract": "The words of the abstract"})
    ready(site, item["id"])
    site.idle(500)
    site.healthy()
    abstract, fold = (
        site.page.get_by_text("The words of the abstract"),
        site.page.get_by_role("button", name="Abstract", exact=True),
    )
    same(abstract.is_visible(), False, "the abstract is folded at first")
    fold.tap()
    abstract.wait_for()
    fold.tap()
    abstract.wait_for(state="hidden")
    site.page.get_by_text("Read", exact=True).tap()
    site.page.locator(".rdr-p canvas").first.wait_for()
    wide = site.page.evaluate("document.documentElement.scrollWidth - innerWidth")
    assert wide <= 0, wide
    assert json


@check("articles", phone=True)
def presentation_as_finished_pictures(site):
    """Static shows a slide at once as it is at its end. It does not turn itself, a finger still does, and the choice is kept."""
    page = site.page
    for item in (item for item in site.library()["papers"] if item.get("preview")):
        ready(site, item["id"])
        frame = page.frame_locator(".visualization iframe")
        frame.locator("body").wait_for()
        site.idle(600)
        if frame.locator("#vz-dots button").count() > 2:
            break
    button, number = frame.locator("#vz-still"), lambda: frame.locator("#vz-num").text_content().split(" ")[0]
    bar = lambda: frame.locator("#vz-bar").evaluate("bar => bar.style.width")
    button.tap()
    same(button.get_attribute("aria-pressed"), "true")
    eventually(bar, "100%", "the end at once")
    frame.locator("#vz-next").tap()
    eventually(bar, "100%", "the next one is finished too")
    same(number(), "2")
    site.idle(2500)
    same((number(), bar()), ("2", "100%"), "it stays")
    page.reload()
    button.wait_for()
    same(button.get_attribute("aria-pressed"), "true", "the choice is kept")
    eventually(bar, "100%", "from the first slide on")
    button.tap()
    same(button.get_attribute("aria-pressed"), "false")
    eventually(lambda: bar() != "100%", True, "the show goes on from the start")


@check("articles")
def the_abstract_rests_under_the_mouse(site):
    """One field lights up behind the whole abstract, also between its lines, and a click does not move the text."""
    page = site.page
    paper = next(item for item in site.library()["papers"] if item.get("preview"))
    site.api("PATCH", f"/library/{paper['id']}", {"abstract": "A sentence about the method and its results. " * 30})
    site.open(f"#library/{paper['id']}")
    text = page.locator(".article-abstract .inline-text")
    text.wait_for()
    text.scroll_into_view_if_needed()
    site.idle(1200)
    page.locator(".article-reader, .article").first.evaluate(
        "box => { for (let at = box; at; at = at.parentElement) at.scrollTop = at.scrollHeight }"
    )
    site.idle(400)
    box = text.bounding_box()
    dark = []
    for y in range(3, int(box["height"]) - 2, 3):
        page.mouse.move(box["x"] + 200, box["y"] + y)
        if not text.evaluate("text => text.matches(':hover')"):
            dark.append(y)
    same(dark, [], "places between the lines where the light goes out")
    text.click()
    field = page.locator(".article-abstract textarea")
    field.wait_for()
    site.idle(300)
    after = field.bounding_box()
    same(
        {key: round(after[key] - box[key]) for key in box},
        {"x": 0, "y": 0, "width": 0, "height": 0},
        "the text moved when it became a field",
    )
