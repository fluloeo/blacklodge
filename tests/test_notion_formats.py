"""Everything that Notion can hold reaches the site and the agents: nothing disappears without a word."""

import os
import unittest
from unittest.mock import patch

from nextstack import notion_values as values
from nextstack.mcp_tools.notion import to_markdown
from nextstack.notion_tables import markdown_blocks
from tests.notion_formats import OTHER, PICTURE, everything, shown


def walk(blocks):
    for block in blocks:
        yield block
        yield from walk(block.get("children") or [])


def words(parts):
    return "".join(part["text"] for part in parts)


@patch.dict(os.environ, {"BLACKLODGE_TIMEZONE": "Europe/Moscow"})
class NotionFormatsTest(unittest.TestCase):
    def test_every_column_has_its_value(self):
        table = next(block["tables"][0] for block in walk(shown()) if block.get("tables"))
        cells = dict(zip((column["name"] for column in table["columns"]), table["rows"][0]["cells"], strict=True))
        text = {name: words(cell["text"]) for name, cell in cells.items()}
        look = {name: words(cell["shown"]) for name, cell in cells.items() if "shown" in cell}
        self.assertEqual(
            look,
            {
                "Commas": "1,234,567.5",
                "Percent": "87.4%",
                "Dollars": "$1,200",
                "Hour": "2026-12-29 18:30",
                "Hours": "2026-12-29 18:30 → 19:30",
                "Files": "Plan.pdf, b.png",
            },
        )
        # An empty value is right only for these: not ticked, a person whom Notion does not name, a button.
        self.assertEqual({name for name, value in text.items() if not value}, {"No", "Formula no", "Editor", "Button"})
        for name, value in {
            "Number": "1234567.5",
            "Percent": "0.874",  # what is edited and what agents read stays the number itself
            "People": "Anna, Boris",
            "Relation": "2 linked",
            "Formula yes": "✓",
            "Formula day": "2026-12-29",
            "Formula too large": "only in Notion",
            "Rollup day": "2026-12-29",
            "Rollup list": "One paper, Good, 7",
            "Created": "2026-12-29 01:30",
            "Place": "Library",
            "Verified": "verified",
        }.items():
            self.assertEqual(text[name], value, name)
        self.assertEqual([part["url"] for part in cells["Files"]["shown"]][2], "https://example.org/b.png")
        self.assertEqual(cells["Hour"]["edit"], "2026-12-29T18:30:00.000+03:00")

    def test_every_block_keeps_its_details(self):
        blocks = list(walk(shown()))
        of = lambda kind: [block for block in blocks if block["type"] == kind]
        self.assertFalse([block["type"] for block in blocks if not isinstance(block["title"], str | None)])
        self.assertEqual([block["title"] for block in of("unsupported")], ["Button", "Form"])
        self.assertEqual(of("meeting_notes")[1]["title"], "Meeting that has not begun")
        self.assertEqual(of("link_to_page")[0]["title"], "Plans for spring")
        self.assertEqual([(b.get("start"), b.get("format")) for b in of("numbered_list_item")][1], (3, "numbers"))
        self.assertEqual(words(of("code")[0]["caption"]), "Caption of the code")
        self.assertEqual(len(of("table")[1]["merged"]), 2)
        self.assertEqual([block.get("picture") for block in of("callout")], [None, PICTURE, None, PICTURE])
        self.assertEqual([block["ratio"] for block in of("column")], [0.3, 0.7])
        self.assertEqual([block.get("external") for block in of("video")], [True, None])
        parts = [part for block in of("paragraph") for part in block["text"]]
        self.assertEqual(len({part["color"] for part in parts if "color" in part}), 18)
        self.assertIn("2026-12-29 18:30 → 19:30", [part["text"] for part in parts])
        self.assertIn(PICTURE, [part.get("image") for part in parts])

    def test_agents_read_everything_too(self):
        text = "\n".join(to_markdown(shown()))
        for line in (
            "#### Heading 4",
            "3. Third\n4. Fourth",
            "Caption of the code",
            f"[page: Plans for spring ({OTHER})]",
            "Template button\n  inside the template",
            "Team Sync as meeting_notes\n  inside meeting_notes",
            "[Meeting that has not begun: only in Notion]",
            "[Button: only in Notion]",
        ):
            self.assertIn(line, text)
        self.assertEqual(markdown_blocks("#### Small")[0]["type"], "heading_4")

    def test_a_link_costs_a_request_but_not_all_of_them(self):
        notion = everything()
        for _ in range(100):
            notion.add(next(iter(notion.order)), "link_to_page", {"type": "page_id", "page_id": OTHER})
        titles = [block["title"] for block in walk(shown(notion)) if block["type"] == "link_to_page"]
        self.assertEqual(len(titles), 102)
        self.assertLessEqual(titles.count("Plans for spring"), 40)

    def test_numbers_and_times(self):
        for value, form, seen in (
            (0.1 + 0.2, "percent", "30%"),
            (1, "percent", "100%"),
            (-1200.5, "dollar", "-$1,200.5"),
            (7, "danish_krone", "7 danish krone"),
            (0, "euro", "€0"),
            (5, "number", None),
            (None, "percent", None),
        ):
            self.assertEqual(values.figure(value, form), seen)
        for date, seen in (
            ({"start": "2026-12-29"}, "2026-12-29"),
            ({"start": "2026-12-29T22:30:00.000Z", "end": "2026-12-30T10:00:00.000Z"}, "2026-12-30 01:30 → 13:00"),
            ({"start": "2026-12-29T09:00:00", "time_zone": "Asia/Tokyo"}, "2026-12-29 09:00 (Asia/Tokyo)"),
            ({"start": "not a time T"}, "not a time T"),
        ):
            self.assertEqual(values.period(date), seen)


if __name__ == "__main__":
    unittest.main()
