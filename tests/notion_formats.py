"""One page with everything that the documentation of Notion names: blocks, kinds of text, columns. In the form of its API."""

from nextstack.notion import PageReader
from tests.notion_fake import PAGE, FakeNotion, text

COLOURS = ("gray", "brown", "orange", "yellow", "green", "blue", "purple", "pink", "red")
PICTURE = "https://example.org/picture.png"
FILE = "https://example.org/files/Plan%20of%20work.pdf?X-Amz-Signature=abc"
OTHER = "0a0a0a0a-0000-4000-8000-00000000000a"  # a page that lies elsewhere


def mention(kind, value, words, href=None):
    return {"type": "mention", "mention": {"type": kind, kind: value}, "plain_text": words, "href": href}


def user(name):
    return {"object": "user", "id": "0b0b0b0b-0000-4000-8000-00000000000b", "name": name, "type": "person"}


def marked(words, **marks):
    return text(words, annotations=marks)


def file(name=None, **fields):
    return {
        "type": "file",
        "file": {"url": FILE, "expiry_time": "2026-12-29T00:00:00.000Z"},
        **({"name": name} if name else {}),
        **fields,
    }


LINES = [
    marked("bold ", bold=True),
    marked("italic ", italic=True),
    marked("struck ", strikethrough=True),
    marked("underlined ", underline=True),
    marked("code", code=True),
    text(" "),
    [{"type": "equation", "equation": {"expression": "E = mc^2"}, "plain_text": "E = mc^2"}],
    text(
        " a link", href="https://example.org/a", text={"content": " a link", "link": {"url": "https://example.org/a"}}
    ),
]
MENTIONS = [
    mention("user", user("Anna"), "@Anna"),
    mention("page", {"id": OTHER}, "Another page", "https://app.notion.com/p/" + OTHER.replace("-", "")),
    mention("database", {"id": OTHER}, "Another table", "https://app.notion.com/p/" + OTHER.replace("-", "")),
    mention("date", {"start": "2026-12-29", "end": None, "time_zone": None}, "2026-12-29"),
    mention(
        "date",
        {"start": "2026-12-29T18:30:00.000+03:00", "end": "2026-12-29T19:30:00.000+03:00"},
        "2026-12-29T18:30:00.000+03:00 → 2026-12-29T19:30:00.000+03:00",
    ),
    mention(
        "link_preview",
        {"url": "https://github.com/example/repo/pull/12"},
        "https://github.com/example/repo/pull/12",
        "https://github.com/example/repo/pull/12",
    ),
    mention("template_mention", {"type": "template_mention_date", "template_mention_date": "today"}, "@Today"),
    mention("custom_emoji", {"id": OTHER, "name": "bufo", "url": PICTURE}, ":bufo:"),
]
COLUMNS = {
    "Name": ({"type": "title", "title": {}}, text("First")),
    "Text": ({"type": "rich_text", "rich_text": {}}, marked("red words", color="red")),
    "Number": ({"type": "number", "number": {"format": "number"}}, 1234567.5),
    "Commas": ({"type": "number", "number": {"format": "number_with_commas"}}, 1234567.5),
    "Percent": ({"type": "number", "number": {"format": "percent"}}, 0.874),
    "Dollars": ({"type": "number", "number": {"format": "dollar"}}, 1200),
    "Select": ({"type": "select", "select": {}}, {"name": "One", "color": "green"}),
    "Many": (
        {"type": "multi_select", "multi_select": {}},
        [{"name": "a", "color": "red"}, {"name": "b", "color": "blue"}],
    ),
    "Status": ({"type": "status", "status": {}}, {"name": "In progress", "color": "blue"}),
    "Day": ({"type": "date", "date": {}}, {"start": "2026-12-29", "end": None, "time_zone": None}),
    "Days": ({"type": "date", "date": {}}, {"start": "2026-12-29", "end": "2027-01-03", "time_zone": None}),
    "Hour": ({"type": "date", "date": {}}, {"start": "2026-12-29T18:30:00.000+03:00", "end": None, "time_zone": None}),
    "Hours": (
        {"type": "date", "date": {}},
        {"start": "2026-12-29T18:30:00.000+03:00", "end": "2026-12-29T19:30:00.000+03:00", "time_zone": None},
    ),
    "People": ({"type": "people", "people": {}}, [user("Anna"), user("Boris"), {"object": "user", "id": OTHER}]),
    "Files": (
        {"type": "files", "files": {}},
        [
            file("Plan.pdf"),
            {"type": "external", "name": "https://example.org/b.png", "external": {"url": "https://example.org/b.png"}},
        ],
    ),
    "Yes": ({"type": "checkbox", "checkbox": {}}, True),
    "No": ({"type": "checkbox", "checkbox": {}}, False),
    "Link": ({"type": "url", "url": {}}, "https://example.org/paper"),
    "Mail": ({"type": "email", "email": {}}, "anna@example.org"),
    "Phone": ({"type": "phone_number", "phone_number": {}}, "+7 900 000-00-00"),
    "Relation": ({"type": "relation", "relation": {"data_source_id": OTHER}}, [{"id": OTHER}, {"id": OTHER}]),
    "Formula text": ({"type": "formula", "formula": {}}, {"type": "string", "string": "Ready"}),
    "Formula number": ({"type": "formula", "formula": {}}, {"type": "number", "number": 16}),
    "Formula yes": ({"type": "formula", "formula": {}}, {"type": "boolean", "boolean": True}),
    "Formula no": ({"type": "formula", "formula": {}}, {"type": "boolean", "boolean": False}),
    "Formula day": (
        {"type": "formula", "formula": {}},
        {"type": "date", "date": {"start": "2026-12-29", "end": None, "time_zone": None}},
    ),
    "Formula too large": ({"type": "formula", "formula": {}}, {"type": "unsupported", "unsupported": {}}),
    "Rollup number": ({"type": "rollup", "rollup": {}}, {"type": "number", "number": 3, "function": "count"}),
    "Rollup day": (
        {"type": "rollup", "rollup": {}},
        {"type": "date", "date": {"start": "2026-12-29", "end": None}, "function": "latest_date"},
    ),
    "Rollup list": (
        {"type": "rollup", "rollup": {}},
        {
            "type": "array",
            "function": "show_original",
            "array": [
                {"type": "title", "title": text("One paper")},
                {"type": "select", "select": {"name": "Good"}},
                {"type": "number", "number": 7},
            ],
        },
    ),
    "Created": ({"type": "created_time", "created_time": {}}, "2026-12-28T22:30:00.000Z"),
    "Creator": ({"type": "created_by", "created_by": {}}, user("Anna")),
    "Edited": ({"type": "last_edited_time", "last_edited_time": {}}, "2026-12-28T22:30:00.000Z"),
    "Editor": ({"type": "last_edited_by", "last_edited_by": {}}, {"object": "user", "id": OTHER}),
    "ID": ({"type": "unique_id", "unique_id": {"prefix": "RUN"}}, {"prefix": "RUN", "number": 42}),
    "Place": (
        {"type": "place", "place": {}},
        {"lat": 55.75, "lon": 37.61, "name": "Library", "address": "1 Main street"},
    ),
    "Verified": (
        {"type": "verification", "verification": {}},
        {"state": "verified", "verified_by": user("Anna"), "date": {"start": "2026-12-01T00:00:00.000Z", "end": None}},
    ),
    "Button": ({"type": "button", "button": {}}, {}),
}


def everything():
    notion = FakeNotion()
    notion.order[PAGE], notion.titles = [], {**notion.titles, OTHER: "Plans for spring"}
    add = notion.add

    def put(kind, data, *inside, holder=PAGE):
        made = add(holder, kind, data)
        for child, value, *deeper in inside:
            put(child, value, *deeper, holder=made)
        return made

    def line(words):
        return "paragraph", {"rich_text": text(words)}

    for size in range(1, 5):
        put(f"heading_{size}", {"rich_text": text(f"Heading {size}"), "is_toggleable": False, "color": "default"})
    put("heading_2", {"rich_text": text("Heading that folds"), "is_toggleable": True}, line("inside the heading"))
    put(
        "heading_4",
        {"rich_text": text("Small heading that folds"), "is_toggleable": True},
        line("inside the small one"),
    )
    put("paragraph", {"rich_text": sum(LINES, [])})
    put("paragraph", {"rich_text": sum((marked(name + " ", color=name) for name in COLOURS), [])})
    put("paragraph", {"rich_text": sum((marked(name + " ", color=name + "_background") for name in COLOURS), [])})
    put("paragraph", {"rich_text": text("The whole paragraph is blue"), "color": "blue"})
    put("paragraph", {"rich_text": text("The whole paragraph stands on yellow"), "color": "yellow_background"})
    for one in MENTIONS:
        put("paragraph", {"rich_text": [*text(one["mention"]["type"] + ": "), one]})
    put("paragraph", {"rich_text": text("First line\nSecond line")})
    put("paragraph", {"rich_text": text("With something inside")}, line("a paragraph inside"))
    put(
        "bulleted_list_item",
        {"rich_text": text("Point")},
        (
            "bulleted_list_item",
            {"rich_text": text("Point inside")},
            ("numbered_list_item", {"rich_text": text("Number deeper")}),
        ),
    )
    put("numbered_list_item", {"rich_text": text("Third"), "list_start_index": 3, "list_format": "numbers"})
    put("numbered_list_item", {"rich_text": text("Fourth")})
    put("paragraph", {"rich_text": text("between lists")})
    put("numbered_list_item", {"rich_text": text("Letter"), "list_format": "letters"})
    put("numbered_list_item", {"rich_text": text("Letter two")})
    put("paragraph", {"rich_text": text("between lists")})
    put("numbered_list_item", {"rich_text": text("Roman"), "list_format": "roman"})
    put(
        "to_do",
        {"rich_text": text("To do"), "checked": False},
        ("to_do", {"rich_text": text("Done inside"), "checked": True}),
    )
    put("toggle", {"rich_text": text("Toggle")}, line("inside the toggle"))
    put("quote", {"rich_text": text("Quote\nof two lines")}, line("inside the quote"))
    put(
        "callout",
        {
            "rich_text": text("Callout with an emoji"),
            "icon": {"type": "emoji", "emoji": "💡"},
            "color": "gray_background",
        },
        line("inside the callout"),
    )
    put(
        "callout",
        {
            "rich_text": text("Callout with a picture"),
            "icon": {"type": "external", "external": {"url": PICTURE}},
            "color": "red_background",
        },
    )
    put(
        "callout",
        {
            "rich_text": text("Callout with an icon of Notion"),
            "icon": {"type": "icon", "icon": {"name": "pizza", "color": "blue"}},
        },
    )
    put(
        "callout",
        {
            "rich_text": text("Callout with an own emoji"),
            "icon": {"type": "custom_emoji", "custom_emoji": {"id": OTHER, "name": "bufo", "url": PICTURE}},
        },
    )
    put(
        "code",
        {"rich_text": text("def f(x):\n    return x"), "language": "python", "caption": text("Caption of the code")},
    )
    put("code", {"rich_text": text("graph TD; A-->B"), "language": "mermaid", "caption": []})
    put("equation", {"expression": "\\int_0^1 x^2 dx"})
    put("divider", {})
    put("table_of_contents", {"color": "default"})
    put("breadcrumb", {})
    put(
        "column_list",
        {},
        ("column", {"width_ratio": 0.3}, line("left column")),
        ("column", {"width_ratio": 0.7}, line("right column")),
    )
    cell = text
    put(
        "table",
        {"table_width": 3, "has_column_header": True, "has_row_header": True, "merged_cells": []},
        *(
            ("table_row", {"cells": [cell(a), cell(b), marked(c, bold=True)]})
            for a, b, c in (("", "Head", "Bold"), ("Row", "1", "2"))
        ),
    )
    put(
        "table",
        {
            "table_width": 3,
            "has_column_header": False,
            "has_row_header": False,
            "merged_cells": [
                {"row_index": 0, "column_index": 0, "row_span": 1, "column_span": 3},
                {"row_index": 1, "column_index": 1, "row_span": 2, "column_span": 2},
            ],
        },
        ("table_row", {"cells": [cell("One title over three"), [], []]}),
        ("table_row", {"cells": [cell("a"), cell("Four in one"), []]}),
        ("table_row", {"cells": [cell("b"), [], []]}),
    )
    put("image", {"type": "external", "external": {"url": PICTURE}, "caption": text("Caption of the picture")})
    put("image", file(caption=[]))
    put(
        "video",
        {
            "type": "external",
            "external": {"url": "https://www.youtube.com/watch?v=abc"},
            "caption": text("Caption of the video"),
        },
    )
    put("video", file(caption=[]))
    put("audio", file(caption=text("Caption of the sound")))
    put("file", file("Plan.pdf", caption=text("Caption of the file")))
    put("pdf", file(caption=[]))
    put("bookmark", {"url": "https://example.org/bookmark", "caption": text("Caption of the bookmark")})
    put("embed", {"url": "https://example.org/embed", "caption": []})
    put("link_preview", {"url": "https://github.com/example/repo/pull/12"})
    holder = put(
        "toggle", {"rich_text": text("A page and a table inside a toggle")}
    )  # on the first level they would become tabs
    put("child_page", {"title": "Page inside"}, holder=holder)
    put("link_to_page", {"type": "page_id", "page_id": OTHER})
    put("link_to_page", {"type": "database_id", "database_id": OTHER})
    put("synced_block", {"synced_from": None}, line("synced original"))
    put("synced_block", {"synced_from": {"type": "block_id", "block_id": OTHER}}, line("synced copy"))
    put("template", {"rich_text": text("Template button")}, line("inside the template"))
    put(
        "tab",
        {},
        ("paragraph", {"rich_text": text("Tab one"), "icon": {"type": "emoji", "emoji": "📋"}}, line("inside tab one")),
        ("paragraph", {"rich_text": text("Tab two")}, line("inside tab two")),
    )
    meeting = {
        "is_full_page": False,
        "title": text("Team Sync"),
        "status": "notes_ready",
        "children": {"summary_block_id": OTHER},
        "calendar_event": {"start_time": "2026-02-24T10:00:00.000Z", "end_time": "2026-02-24T10:45:00.000Z"},
    }
    for kind in ("transcription", "meeting_notes"):
        put(kind, {**meeting, "title": text("Team Sync as " + kind)}, line("inside " + kind))
    put("meeting_notes", {**meeting, "title": text("Meeting that has not begun")})
    put("custom_block", {"title": "Project tasks", "definition_id": OTHER, "data_sources": []})
    put("unsupported", {"block_type": "button"})
    put("unsupported", {"block_type": "form"})
    base = put("child_database", {"title": "All columns"}, holder=holder)
    notion.sources[OTHER] = {
        "database": base,
        "title": "All columns",
        "properties": {name: column for name, (column, _) in COLUMNS.items()},
    }
    notion.add_row(OTHER, {name: value for name, (_, value) in COLUMNS.items()})
    notion.add_row(OTHER, {"Name": text("Empty row")})
    return notion


def shown(notion=None):
    """The page as the site gives it to the browser."""
    notion = notion or everything()
    reader = PageReader("synthetic-notion-token", notion.send)
    blocks = reader.children(PAGE)
    assert not reader.partial
    return blocks
