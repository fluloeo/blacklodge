"""The map of papers."""

import re
import time

from tests.browser.frame import REACH, check, eventually, same


def ready(site, place="#graph"):
    site.open(place)
    site.page.locator(".star").first.wait_for()


def unfold(site):
    site.page.locator(".fold").click()
    eventually(lambda: site.page.locator(".fold").get_attribute("aria-expanded"), "true")
    site.idle(400)


def key(edge):
    return tuple(sorted((edge["source"], edge["target"])))


def close(site, edges, id):
    return sorted((round(edge["similarity"], 2) for edge in edges if id in key(edge)), reverse=True)


@check("graph")
def every_paper(site):
    ready(site)
    unfold(site)
    page, graph, papers = (
        site.page,
        site.api("GET", "/library/graph"),
        {paper["id"]: paper for paper in site.library()["papers"]},
    )
    same(
        (page.locator(".star").count(), page.locator(".thread").count()),
        (len(papers), len(graph["edges"])),
        "papers and lines",
    )
    same({edge for item in graph["edges"] for edge in key(item)} <= set(papers), True, "lines lead to papers")
    same(all(-1 <= edge["similarity"] <= 1 for edge in graph["edges"]), True, "similarity")
    for node in graph["nodes"]:
        page.locator(".star").nth(graph["nodes"].index(node)).dispatch_event("click")
        eventually(lambda: page.url.split("#")[1], f"graph/{node['id']}")
        same(
            [float(value) for value in page.locator(".near button small").all_inner_texts()],
            close(site, graph["edges"], node["id"]),
            papers[node["id"]]["title"],
        )
        if not close(site, graph["edges"], node["id"]):
            assert page.locator(".network aside p").last.inner_text().strip(), "no reason why there are no lines"
    site.healthy()


@check("graph")
def every_line(site):
    ready(site)
    unfold(site)
    page, graph = site.page, site.api("GET", "/library/graph")
    names = {paper["id"]: paper["title"] for paper in site.library()["papers"]}
    files, empty = set(), []
    for edge in graph["edges"]:
        page.evaluate(
            "place => { history.replaceState(null, '', place); dispatchEvent(new HashChangeEvent('hashchange')) }",
            f"#graph/{edge['source']}/{edge['target']}",
        )
        eventually(page.locator(".pair b").inner_text, f"{edge['similarity']:.2f}", str(key(edge)))
        texts = page.locator(".pair blockquote p").all_inner_texts()
        if len(texts) != 2 or min(map(len, texts)) < 80:
            empty.append((key(edge), [text[:40] for text in texts]))
        files.update(page.locator(".pair blockquote a").evaluate_all("links => links.map(link => link.href)"))
    same(empty, [], "abstracts to compare")
    for url in files:
        answer = site.context.request.get(url.split("#")[0], headers={"Range": "bytes=0-4"})
        same((answer.status in (200, 206), answer.body()[:4]), (True, b"%PDF"), url)
    assert names


@check("graph")
def press_a_line_and_go_back(site):
    ready(site)
    page = site.page
    thread = page.locator(".thread").first
    thread.focus()
    page.keyboard.press("Enter")
    page.locator(".pair").wait_for()
    same(page.locator(".star.sel").count(), 2, "both ends are lit")
    pair = page.url
    unfold(site)
    page.locator(".pair .listbtn").nth(1).click()
    page.locator(".article h2").wait_for()
    same("#library/" in page.url, True)
    page.get_by_label("Close").first.click()
    eventually(lambda: page.url, pair, "back to the pair")
    page.locator(".pair button", has_text="Back").click()
    eventually(page.locator(".pair").count, 0)
    page.locator(".near button").first.click()
    page.locator(".pair").wait_for()
    page.reload()
    page.locator(".pair").wait_for()
    unfold(site)
    page.locator(".pair button", has_text="Back").click()
    page.get_by_text("Open paper").click()
    page.locator(".article h2").wait_for()
    page.go_back()
    page.locator(".star").first.wait_for()


@check("graph")
def press_with_the_mouse(site):
    """A star and a line are pressed where a person sees them, not through code."""
    ready(site)
    page = site.page
    missed = page.evaluate("""() => [...document.querySelectorAll('.star')].flatMap(star => {
        star.scrollIntoView({ block: 'center' })
        const box = star.querySelector('.core').getBoundingClientRect(), hit = document.elementFromPoint(box.x + box.width / 2, box.y + box.height / 2)
        return hit?.closest('.star') === star ? [] : [star.getAttribute('aria-label').slice(0, 40)] })""")
    same(missed, [], "stars covered by something")
    lines = page.evaluate("""() => [...document.querySelectorAll('.thread')].flatMap(thread => {
        const path = thread.querySelector('.grip'), length = path.getTotalLength()
        thread.scrollIntoView({ block: 'center' })
        const at = share => { const spot = path.getPointAtLength(length * share).matrixTransform(path.getScreenCTM()), target = document.elementFromPoint(spot.x, spot.y)
          if (!target?.closest('.thread')) return false
          target.dispatchEvent(new MouseEvent('click', { bubbles: true, clientX: spot.x, clientY: spot.y }))
          return location.hash.split('/').slice(1).sort().join() === thread.dataset.pair }
        return Array.from({ length: 99 }, (_, index) => (index + 1) / 100).some(at) ? [] : [thread.getAttribute('aria-label')] })""")
    same(lines, [], "lines that cannot be pressed anywhere")


@check("graph")
def sections_and_colours(site):
    ready(site)
    library = site.library()
    used = [
        section["name"]
        for section in library["groups"]
        if any(paper["group_id"] == section["id"] for paper in library["papers"])
    ]
    loose = ["No section"] if any(paper["group_id"] is None for paper in library["papers"]) else []
    same(site.page.locator(".legend span").all_inner_texts(), used + loose, "legend")
    colours = site.page.locator(".legend span i").evaluate_all(
        "items => items.map(item => getComputedStyle(item).backgroundColor)"
    )
    same(len(set(colours)), len(colours), f"different colours {colours}")


@check("graph")
def search(site):
    ready(site)
    page, papers = site.page, site.library()["papers"]
    field = page.locator(".graph-search")
    word = papers[0]["title"].split()[0].strip(":,").lower()
    field.fill(word)
    eventually(lambda: 0 < page.locator(".star").count() < len(papers), True, "fewer papers")
    place = lambda: [round(field.bounding_box()[side]) for side in ("x", "y")]
    line, before = page.locator(".sheet").bounding_box(), place()
    same(
        (round(line["y"]), line["x"] + line["width"] < before[0]),
        (before[1], True),
        "beside the line of the paper, as high as it",
    )
    field.fill("zzzz no such")
    page.get_by_text("No papers match.").wait_for()
    same(
        (place(), field.evaluate("field => field === document.activeElement")),
        (before, True),
        "the field stays while someone types",
    )
    field.fill("")
    eventually(page.locator(".star").count, len(papers), "all again")


@check("graph", phone=True)
def search_on_a_phone(site):
    search(site)


@check("graph")
def odd_addresses(site):
    first = site.library()["papers"][0]["id"]
    for place in (
        "#graph/999999",
        "#graph/abc",
        f"#graph/{first}/{first}",
        f"#graph/{first}/999999",
        "#graph/0",
        "#graph/-1/2",
        "#graph//",
    ):
        ready(site, place)
        same((site.page.locator(".network aside h3").count(), site.page.locator(".pair").count()), (1, 0), place)


def crowded(site):
    return site.page.evaluate("""() => {
      const frame = document.querySelector('.sky svg').getBoundingClientRect(), found = []
      const names = [...document.querySelectorAll('.star text')].map(text => [text.textContent, text.getBoundingClientRect()])
      names.forEach(([name, a], i) => { if (a.left < frame.left - 1 || a.right > frame.right + 1 || a.bottom > frame.bottom + 1 || a.top < frame.top - 1) found.push(name + ' leaves the map')
        names.slice(i + 1).forEach(([other, b]) => { if (Math.min(a.right, b.right) - Math.max(a.left, b.left) > 3 && Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top) > 3) found.push(name + ' / ' + other) }) })
      return found }""")


@check("graph")
def names_do_not_overlap(site):
    ready(site)
    found = {}
    for width in (1680, 1360, 1024, 820, 700, 600, 480, 390, 320):
        site.page.set_viewport_size({"width": width, "height": 900})
        site.idle(900)
        if wrong := crowded(site):
            found[width] = wrong
        if (wide := site.page.evaluate("document.documentElement.scrollWidth - innerWidth")) > 0:
            found[f"{width} wide"] = wide
    same(found, {})


@check("graph")
def map_follows_the_library(site):
    library = site.library()
    paper, other = library["papers"][0], library["papers"][1]
    section = next(group["id"] for group in library["groups"] if group["id"] != paper["group_id"])
    ready(site)
    places = lambda: site.page.locator(".star").evaluate_all(
        "stars => Object.fromEntries(stars.map(star => [star.getAttribute('aria-label'), star.style.transform]))"
    )
    before = places()
    site.page.reload()
    site.page.locator(".star").first.wait_for()
    site.idle(500)
    same(places(), before, "the same map after a reload")
    site.api("PATCH", f"/library/{paper['id']}", {"title": "Переименована"})
    site.api("POST", "/library/batch", {"ids": [paper["id"]], "action": "move", "group_id": section})
    site.api("DELETE", f"/library/{other['id']}")
    ready(site)
    same(site.page.locator(".star").count(), len(library["papers"]) - 1, "a deleted paper")
    same(site.page.get_by_label("Переименована", exact=True).count(), 1, "a renamed one")
    ready(site, f"#graph/{other['id']}")
    same(site.page.locator(".network aside h3").count(), 1, "the address of a deleted paper")


def covered(site):
    """How far the panel and the map go over each other, over the menu or out of the screen when the page is scrolled to its end.
    On a small screen the panel is one line under the map, on a large one it stands over the map."""
    site.page.evaluate("scrollTo(0, document.documentElement.scrollHeight)")
    site.idle(250)
    return site.page.evaluate("""() => { const [panel, sky, menu] = ['.network aside', '.sky', '.rail'].map(name => document.querySelector(name).getBoundingClientRect())
      const [first, second] = innerWidth > 820 ? [panel, sky] : [sky, panel], end = innerWidth > 820 ? innerHeight : menu.top
      return [Math.max(0, Math.round(first.bottom - second.top)), Math.max(0, Math.round(second.bottom - end)), first.top < 0] }""")


@check("graph")
def map_and_panel_stand_together(site):
    ready(site)
    found = {}
    for size in (
        (1680, 1050),
        (1440, 900),
        (1366, 650),
        (1024, 768),
        (820, 1100),
        (640, 700),
        (390, 844),
        (390, 664),
        (320, 568),
    ):
        site.page.set_viewport_size({"width": size[0], "height": size[1]})
        site.idle(300)
        if (state := covered(site)) != [0, 0, False]:
            found[size] = state
    same(found, {})


def opens_at_a_short_map(site):
    """One, three or twenty-four papers: the map is at the top of the screen and whole."""
    page = site.page
    for count in (1, 3, 24):

        def fewer(route):
            answer = route.fetch().json()
            nodes = answer["nodes"][:count]
            ids = {node["id"] for node in nodes}
            route.fulfill(
                json={
                    **answer,
                    "nodes": nodes,
                    "edges": [edge for edge in answer["edges"] if edge["source"] in ids and edge["target"] in ids],
                }
            )

        page.route("**/library/graph", fewer)
        page.goto("about:blank")
        site.open("#library")
        page.locator(".library-row,.paper-list>li").first.wait_for()
        page.evaluate("location.hash = '#graph'")
        page.locator(".star").first.wait_for()
        site.idle(1200)
        same(page.locator(".star").count(), count)
        top = page.evaluate("Math.round(document.querySelector('.map-line').getBoundingClientRect().top)")
        same(0 <= top <= 16, True, f"{count} papers: the map is at {top}")
        page.unroute("**/library/graph")


def opens_at_the_map(site):
    """The tab opens at the map: its line is at the top, all of it is on the screen, and a wheel moves the map, not the page."""
    page = site.page
    where = """(() => { const box = name => document.querySelector(name).getBoundingClientRect(), menu = innerWidth > 820 ? innerHeight : box('.rail').top
      return [Math.round(box('.map-line').top), Math.round(Math.max(box('.sky').bottom, box('.sheet').bottom) - menu) <= 0, Math.round(scrollY)] })()"""
    site.open("#library")
    page.locator(".library-row,.paper-list>li").first.wait_for()
    page.evaluate("location.hash = '#graph'")
    page.locator(".star").first.wait_for()
    site.idle(700)
    top, whole, scrolled = page.evaluate(where)
    same((0 <= top <= 16, whole, scrolled > 40), (True, True, True), f"the map is on the screen {(top, scrolled)}")
    page.locator(".star").nth(1).dispatch_event("click")
    site.idle(200)
    same(page.evaluate(where), [top, whole, scrolled], "a chosen paper moves nothing")
    page.evaluate("scrollTo(0, 0)")
    site.idle(200)
    page.locator(".graph-search").fill("a")
    site.idle(900)
    same(page.evaluate("scrollY"), 0, "the page is not taken back to the map")


@check("graph")
def the_tab_opens_at_the_map(site):
    site.page.set_viewport_size({"width": 1366, "height": 480})
    opens_at_the_map(site)
    ready(site)
    page, map_top = site.page, "document.querySelector('.sky-map').scrollTop"
    page.evaluate("document.querySelector('.sky-map').scrollTop = 0")
    box = page.locator(".sky-map").bounding_box()
    page.mouse.move(box["x"] + 300, box["y"] + 90)
    before = page.evaluate("scrollY")
    page.mouse.wheel(0, 40)
    eventually(lambda: page.evaluate(map_top) > 0, True, "a wheel moves the map")
    same(page.evaluate("scrollY"), before, "and not the page")


@check("graph", phone=True)
def the_tab_opens_at_the_map_on_a_phone(site):
    opens_at_the_map(site)


@check("graph")
def a_short_map_opens_at_the_top(site):
    opens_at_a_short_map(site)


@check("graph", phone=True)
def a_short_map_opens_at_the_top_on_a_phone(site):
    opens_at_a_short_map(site)


@check("graph", phone=True)
def the_map_goes_sideways_on_a_phone(site):
    """The map is wider than the screen, the page is not. It opens in its middle and goes to a paper that is out of sight."""
    ready(site)
    page = site.page
    box = "(() => { const box = document.querySelector('.sky-map'); return [box.scrollWidth / box.clientWidth, box.scrollLeft / (box.scrollWidth - box.clientWidth)] })()"
    wider, place = page.evaluate(box)
    same((1.7 < wider < 2.1, 0.4 < place < 0.6), (True, True), f"wider {wider}, opened at {place}")
    same(
        page.evaluate("document.documentElement.scrollWidth <= innerWidth"),
        True,
        "the page itself does not go sideways",
    )
    same([name for name in crowded(site) if not name.endswith(" leaves the map")], [], "names on the wide map")
    seen = """star => { const box = document.querySelector('.sky-map').getBoundingClientRect(), dot = star.querySelector('.core').getBoundingClientRect()
      return dot.left >= box.left && dot.right <= box.right && dot.top >= box.top && dot.bottom <= box.bottom }"""
    page.evaluate("document.querySelector('.sky-map').scrollTo(0, 0)")
    site.idle(200)
    hidden = next(index for index, star in enumerate(page.locator(".star").all()) if not star.evaluate(seen))
    page.locator(".star").nth(hidden).dispatch_event("click")
    eventually(lambda: page.locator(".star.sel").first.evaluate(seen), True, "the map goes to the chosen paper")
    site.idle(600)
    before = page.evaluate(
        "[document.querySelector('.sky-map').scrollLeft, document.querySelector('.sky-map').scrollTop]"
    )
    near = next(
        index for index, star in enumerate(page.locator(".star").all()) if index != hidden and star.evaluate(seen)
    )
    page.locator(".star").nth(near).dispatch_event("click")
    site.idle(600)
    same(
        page.evaluate("[document.querySelector('.sky-map').scrollLeft, document.querySelector('.sky-map').scrollTop]"),
        before,
        "a paper in sight moves nothing",
    )


def whole_screen(site):
    """The map alone fills the window, the page under it waits, and the way back leads to the same place."""
    ready(site)
    page = site.page
    size = "[document.querySelector('.sky').offsetWidth, document.querySelector('.sky').offsetHeight]"
    page.evaluate("scrollTo(0, 60)")
    before = page.evaluate(size)
    for leave in (lambda: page.get_by_text("Exit full screen").click(), lambda: page.keyboard.press("Escape")):
        page.get_by_text("Full screen", exact=True).click()
        page.get_by_text("Exit full screen").wait_for()
        site.idle(700)
        now, window = page.evaluate(size), page.evaluate("[innerWidth, innerHeight]")
        same(
            (window[0] - now[0] <= 48, page.locator(".rail").is_visible(), page.locator(".graph-search").is_visible()),
            (True, False, False),
            f"the map alone {now} in {window}",
        )
        same(crowded(site), [], "names in the whole screen")
        ends = page.evaluate(
            "[...document.querySelectorAll('.sky,.sheet,.legend')].map(item => item.getBoundingClientRect().bottom - innerHeight)"
        )
        same(max(ends) <= 0, True, f"nothing is under the end of the screen {ends}")
        page.locator(".star").nth(2).dispatch_event("click")
        page.locator(".star.sel").first.wait_for()
        leave()
        page.get_by_text("Full screen", exact=True).wait_for()
        site.idle(500)
        same((page.evaluate(size), page.locator(".rail").is_visible()), (before, True), "back")
    page.get_by_text("Full screen", exact=True).click()
    unfold(site)
    page.get_by_text("Open paper").click()
    page.locator(".article h2").wait_for()
    same(
        page.evaluate("[document.querySelector('.whole-map') === null, document.fullscreenElement === null]"),
        [True, True],
        "an article leaves the whole screen",
    )
    site.healthy()


@check("graph")
def the_whole_screen(site):
    whole_screen(site)


@check("graph")
def back_before_the_whole_screen_came(site):
    ready(site)
    page = site.page
    page.evaluate("""() => { const real = Element.prototype.requestFullscreen
        Element.prototype.requestFullscreen = function () { return new Promise(done => setTimeout(done, 500)).then(() => real.call(this)).finally(() => { window.came = true }) } }""")
    page.get_by_text("Full screen", exact=True).click()
    page.get_by_text("Exit full screen").click()
    eventually(lambda: page.evaluate("window.came === true"), True, "the browser has answered")
    eventually(
        lambda: page.evaluate("document.fullscreenElement === null"), True, "the browser is not left in the full screen"
    )


@check("graph", phone=True)
def the_whole_screen_of_a_phone(site):
    whole_screen(site)


@check("graph")
def the_panel_is_one_line(site):
    """Folded at first. It opens over the map, moves nothing, and is open still on the way back from an article."""
    ready(site)
    page = site.page
    where = "[document.querySelector('.sky').getBoundingClientRect().top, document.documentElement.scrollHeight, document.querySelector('.sheet').offsetHeight]"
    before = page.evaluate(where)
    same((before[2], page.get_by_text("Open paper").is_visible()), (36, False), "one line")
    unfold(site)
    after = page.evaluate(where)
    same((after[:2], after[2] > 120), (before[:2], True), "the map stays in place")
    page.get_by_text("Open paper").click()
    page.locator(".article h2").wait_for()
    page.go_back()
    page.get_by_text("Open paper").wait_for()
    page.locator(".fold").click()
    page.get_by_text("Open paper").wait_for(state="hidden")
    same(page.evaluate(where), before, "folded again")


@check("graph", phone=True)
def phone(site):
    ready(site)
    site.healthy()
    page = site.page
    star = page.locator(".star").nth(5)
    star.evaluate("star => star.scrollIntoView({ block: 'center' })")
    site.idle()
    box = star.locator(".core").bounding_box()
    page.touchscreen.tap(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    eventually(lambda: "graph/" in page.evaluate("location.hash"), True)
    # The panel is one line. It opens over the map and moves nothing.
    fold, where = (
        page.locator(".fold"),
        "[document.querySelector('.sky').getBoundingClientRect().top, document.documentElement.scrollHeight]",
    )
    before = page.evaluate(where)
    same(
        (fold.get_attribute("aria-expanded"), page.locator(".near button").first.is_visible()),
        ("false", False),
        "folded at first",
    )
    fold.tap()
    # A finger does not scroll the page to what it presses, and tap() of the browser driver does while the panel is still opening.
    near = page.locator(".near button").first
    near.wait_for()
    eventually(lambda: near.bounding_box() == (site.idle(150), near.bounding_box())[1], True, "the panel has opened")
    box = near.bounding_box()
    page.touchscreen.tap(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    page.locator(".pair blockquote").first.wait_for()
    site.idle()
    same(page.evaluate(where), before, "the map stays in place")
    site.healthy()
    fold.tap()
    page.locator(".pair blockquote").first.wait_for(state="hidden")
    assert re.search(r"0\.\d\d", fold.inner_text()), "the line tells how close the two are"
    same(page.evaluate(REACH, ".fold"), [], "small for a finger")


@check("graph", theme="light")
def light_theme(site):
    ready(site)
    ink, ground = site.page.evaluate(
        "[getComputedStyle(document.querySelector('.star text')).fill, getComputedStyle(document.documentElement).backgroundColor]"
    )
    level = lambda colour: sum(float(part) for part in __import__("re").findall(r"[\d.]+", colour)[:3]) / 3
    assert abs(level(ink) - level(ground)) > 90, (ink, ground)
    site.healthy()


@check("graph")
def failed_reading(site):
    """A PDF that was not read says why, and one press starts it again."""
    page = site.page
    marks = {"reading": "failed", "reading_error": "pdf_extraction_failed", "indexed": False, "has_chunks": False}
    state, asked = {"marks": marks}, []

    def graph(route):
        answer = route.fetch()
        data = answer.json()
        broken = data["nodes"][0]
        broken.update(state["marks"])
        data["edges"] = [edge for edge in data["edges"] if broken["id"] not in (edge["source"], edge["target"])]
        site.broken = broken["id"]
        route.fulfill(response=answer, json=data)

    def start(route):
        asked.append(route.request.method)
        state["marks"] = {**marks, "reading": "queued", "reading_error": None}
        route.fulfill(json={"queued": 1, "active": 0})

    page.route(re.compile(r"/library/graph$"), graph)
    page.route(re.compile(r"/library/graph/index$"), start)
    site.open("#graph")
    note = page.locator(".network-rest")
    note.wait_for()
    same(note.locator("span").inner_text(), "1 PDF could not be read.")
    site.open(f"#graph/{site.broken}")
    unfold(site)
    page.get_by_text("The file may be damaged: replace it in the article.").wait_for()
    note.get_by_role("button", name="Try again").click()
    eventually(note.locator("span").inner_text, "1 PDF is being read.", "after the press")
    same((asked, note.get_by_role("button").count()), (["POST"], 0))
    page.unroute_all()


@check("graph", phone=True)
def groups_are_one_line_on_the_phone(site):
    page = site.page
    site.open("#graph")
    legend = page.locator(".legend")
    legend.wait_for()
    names = legend.locator("span")
    same(len({round(names.nth(index).bounding_box()["y"]) for index in range(names.count())}), 1, "one line")
    same(page.evaluate("document.documentElement.scrollWidth <= innerWidth"), True, "the page does not go sideways")
    same(names.first.bounding_box()["x"] >= 0, True, "the first one is seen whole")
    if legend.evaluate("row => row.scrollWidth > row.clientWidth"):
        legend.evaluate("row => row.scrollTo(row.scrollWidth, 0)")
        site.idle(200)
        last = names.last.bounding_box()
        same(last["x"] + last["width"] <= 390, True, "the last one is reached by scrolling")


@check("graph")
def papers_step_aside_under_the_mouse(site):
    """The papers around the mouse move apart softly, the one under it stays, and everything comes back exactly to its place."""
    ready(site)
    page = site.page
    site.idle(700)
    look = """() => ({ stars: Object.fromEntries([...document.querySelectorAll('.star')].map(star => { const box = star.querySelector('.core').getBoundingClientRect(); return [star.dataset.star, [box.x + box.width / 2, box.y + box.height / 2]] })),
        lines: [...document.querySelectorAll('.strand')].map(line => line.getAttribute('d')) })"""
    before = page.evaluate(look)
    centre = [page.viewport_size["width"] / 2, page.viewport_size["height"] / 2]
    away = lambda a, b: ((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2) ** 0.5
    under = min(before["stars"], key=lambda star: away(before["stars"][star], centre))
    page.mouse.move(*before["stars"][under])
    site.idle(1300)
    after = page.evaluate(look)
    shifts = {star: away(before["stars"][star], after["stars"][star]) for star in before["stars"]}
    assert shifts[under] < 0.5, ("the paper under the mouse has moved", shifts[under])
    assert 5 < max(shifts.values()) < 24, ("how far the others went", max(shifts.values()))
    closer = [
        star
        for star, shift in shifts.items()
        if shift > 1
        and away(after["stars"][star], before["stars"][under]) < away(before["stars"][star], before["stars"][under])
    ]
    same(closer, [], "papers that came closer to the mouse")
    assert after["lines"] != before["lines"], "the lines stay behind"
    page.evaluate(
        "window.drawn = 0; new MutationObserver(() => window.drawn++).observe(document.querySelector('.sky svg'), { subtree: true, attributes: true })"
    )
    site.idle(400)
    same(page.evaluate("window.drawn"), 0, "drawn while nothing moves")
    page.mouse.move(3, 3)
    site.idle(1500)
    same(page.evaluate(look), before, "the map when the mouse has gone")


@check("graph")
def the_map_opens_in_its_place(site):
    """On a phone and on a computer the papers stand where they stay from the first picture on."""
    page = site.page
    for width in (390, 1300):
        page.set_viewport_size({"width": width, "height": 780})
        site.open("#library")
        page.locator(".libq").wait_for()
        site.idle(500)
        page.evaluate("""() => { window.seen = []; const start = performance.now(), look = () => {
            const star = document.querySelector('.star'), map = document.querySelector('.sky-map')
            if (star) window.seen.push([getComputedStyle(star).transform, Math.round(map.scrollLeft), Math.round(map.scrollTop)].join())
            if (performance.now() - start < 1600) requestAnimationFrame(look) }; look(); location.hash = 'graph' }""")
        site.idle(1800)
        same(
            page.evaluate("[window.seen.length > 10, new Set(window.seen).size]"),
            [True, 1],
            f"places while the map opens, {width}",
        )
    # The font comes late: the map waits for it, or stays as it was drawn without it.
    places = "() => [...document.querySelectorAll('.star')].map(star => star.style.transform)"
    for wait in (500, 1600):

        def late(route):
            time.sleep(wait / 1000)
            route.continue_()

        page.route("**/*.woff2*", late)
        ready(site)
        first = page.evaluate(places)
        site.idle(2200)
        same(page.evaluate(places), first, f"places when the font comes after {wait} ms")
        page.unroute("**/*.woff2*")
