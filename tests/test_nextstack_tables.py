"""Tables of Markdown documents: what is a table, what is a paper, which column is which."""

import unittest
from importlib.util import find_spec

TEXT = """# Review
```
| a | b |
|---|---|
| https://arxiv.org/abs/2501.00001 | x |
```
## Methods ##
| № | Paper | Authors | Year | Link | Result |
|---|:--|---|---|---|---|
| 1 | **Attention** Is *All* | Vaswani | June 2017 | [arXiv](https://arxiv.org/abs/1706.03762) | base \\| `x` |
| 2 | ViT | D. | 2020 | 2010.11929 |
| 3 | No link | | | — | |

After the table.

Name | Notes
---|---
[SAGE (v2)](https://example.org/a_(b).pdf "t") | good
[bad](javascript:alert(1)) |

## Code
| Repo | Link |
|---|---|
| Ours | https://github.com/a/b |
| Data | <https://huggingface.co/datasets/c> |

| not | a table |
| at | all |
"""


@unittest.skipUnless(find_spec("fastapi"), "requires the packages of nextstack")
class DocumentTablesTest(unittest.TestCase):
    def read(self, text=TEXT, **setups):
        from nextstack.library_tables import document_tables

        return document_tables(("team", 1), text, setups)

    def test_tables_and_papers(self):
        methods, sage, code = self.read()
        self.assertEqual([table["title"] for table in (methods, sage, code)], ["Methods", "Methods", "Code"])
        self.assertEqual(
            methods["guess"], {"title": "Paper", "url": "Link", "authors": "Authors", "year": "Year", "note": None}
        )
        first, second, third, *rest = [row["paper"] for row in methods["rows"]]
        self.assertEqual(
            first,
            {
                "title": "Attention Is All",
                "url": "https://arxiv.org/abs/1706.03762",
                "notion_url": None,
                "note": "Result: base | x",
                "authors": "Vaswani",
                "year": 2017,
            },
        )
        self.assertEqual((second["title"], second["url"], third), ("ViT", "https://arxiv.org/abs/2010.11929", None))
        self.assertEqual(
            [row["paper"] and (row["paper"]["title"], row["paper"]["url"]) for row in sage["rows"]],
            [("SAGE (v2)", "https://example.org/a_(b).pdf"), None],
        )
        # Links that do not lead to papers make no papers, but the table can be explained.
        self.assertEqual((code["links"], [row["paper"] for row in code["rows"]]), (True, [None, None]))

    def test_the_word_of_the_team_goes_first(self):
        *_, code = self.read()
        setup = {"papers": True, "title": None, "url": None, "authors": None, "year": None, "note": None}
        *_, told = self.read(**{code["id"]: setup})
        self.assertEqual(
            [row["paper"]["url"] for row in told["rows"]],
            ["https://github.com/a/b", "https://huggingface.co/datasets/c"],
        )
        methods = self.read()[0]
        self.assertEqual(
            [row["paper"] for row in self.read(**{methods["id"]: {**setup, "papers": False}})[0]["rows"]][:2],
            [None, None],
        )
        other = self.read(**{methods["id"]: {**setup, "title": "Authors", "note": "Paper", "year": "Gone"}})[0]["rows"][
            0
        ]["paper"]
        self.assertEqual((other["title"], other["note"], other["year"]), ("Vaswani", "Attention Is All", 2017))
        # The table is the same one when its rows change or it moves, and another one when its header does.
        same = self.read("Text\n\n" + TEXT.replace("| 2 | ViT", "| 2 | DeiT"))[0]["id"]
        self.assertEqual(
            (same == methods["id"], self.read(TEXT.replace("| № | Paper", "| № | Work"))[0]["id"] == methods["id"]),
            (True, False),
        )

    def test_an_address_in_a_sentence(self):
        from nextstack.notion_columns import link_in, written_link

        for text, url in (
            ("(see https://example.org/paper(2025))", "https://example.org/paper(2025)"),
            ("https://example.org/paper(2025)", "https://example.org/paper(2025)"),
            ("(https://example.org/a)", "https://example.org/a"),
            ("https://example.org/a(b).", "https://example.org/a(b)"),
            ("https://example.org/a).", "https://example.org/a"),
            ("“https://example.org/x_(y)”?", "https://example.org/x_(y)”"[:-1]),
        ):
            with self.subTest(text):
                self.assertEqual(link_in({"text": [{"text": text.replace("”", " "), "url": None}]}), url)
        self.assertEqual(
            link_in({"text": [{"text": "here", "url": "https://example.org/a)."}]}), "https://example.org/a)."
        )  # an explicit one is as it is
        self.assertEqual(written_link("https://example.org/[1]]"), "https://example.org/[1]")

    def test_tables_with_the_same_header(self):
        def text(*parts):
            return "\n".join(
                f"## {name}\n\n| Paper | Link |\n|---|---|\n| {row} | https://arxiv.org/abs/{number} |\n"
                for name, row, number in parts
            )

        vision, language, more = (
            ("Vision", "A", "2401.00001"),
            ("Language", "B", "2401.00002"),
            ("Language", "C", "2401.00003"),
        )
        tables = self.read(text(vision, language, more))
        self.assertEqual(len({table["id"] for table in tables}), 3)
        changed = self.read(text(language, ("Vision", "Other", "2401.00004"), more))  # rows change, sections move
        self.assertEqual([table["id"] for table in changed], [tables[1]["id"], tables[0]["id"], tables[2]["id"]])
        setup = {"papers": False, "title": None, "url": None, "authors": None, "year": None, "note": None}
        told = self.read(text(vision, language, more), **{tables[1]["id"]: setup})
        self.assertEqual([bool(table["rows"][0]["paper"]) for table in told], [True, False, True])

    def test_several_links_in_a_cell(self):
        code, paper = "[code](https://github.com/a/b)", "[paper](https://arxiv.org/abs/2401.00001)"
        for cell in (f"{code} {paper}", f"{paper} {code}", "https://github.com/a/b, https://arxiv.org/abs/2401.00001"):
            table = self.read(f"| Work | Link |\n|---|---|\n| A | {cell} |\n| B | https://example.org/site |")[0]
            self.assertEqual(
                [row["paper"] and row["paper"]["url"] for row in table["rows"]],
                ["https://arxiv.org/abs/2401.00001", None],
            )
            chosen = {"papers": True, "title": None, "url": "Link", "authors": None, "year": None, "note": None}
            told = self.read(
                f"| Work | Link |\n|---|---|\n| A | {cell} |\n| B | https://example.org/site |", **{table["id"]: chosen}
            )[0]
            self.assertEqual(
                [row["paper"]["url"] for row in told["rows"]],
                ["https://arxiv.org/abs/2401.00001", "https://example.org/site"],
            )
        from nextstack.notion_columns import link_in

        self.assertEqual(
            link_in(
                {
                    "text": [
                        {"text": "code", "url": "https://github.com/a/b"},
                        {"text": " https://arxiv.org/abs/2401.00001", "url": None},
                    ]
                }
            ),
            "https://arxiv.org/abs/2401.00001",
        )

    def test_odd_tables(self):
        for text in (
            "",
            "a | b",
            "|a|b|\n|---|",
            "|a|\n|---|",
            "| | |\n|---|---|\n| | |",
            "|a|a|\n|-|-|\n|1|2|3|4|\n|1|",
            "| " * 5000 + "\n" + "|-" * 5000 + "|",
            "[" * 3000 + "|b\n---|---\n" + "[](" * 3000 + "|x",
            "x" * 5000 + " " * 5000 + "|b\n---|---\n" + "*" * 5000 + "|_" + "a_" * 3000,
        ):
            with self.subTest(text[:20]):
                for table in self.read(text):
                    self.assertEqual(len({column["name"] for column in table["columns"]}), len(table["columns"]))
        self.assertEqual(
            [column["name"] for column in self.read("|a|a||\n|-|-|-|\n|1|2|3|")[0]["columns"]],
            ["a", "a (2)", "Column 3"],
        )


if __name__ == "__main__":
    unittest.main()
