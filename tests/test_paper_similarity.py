"""Tests for the text that the graph compares."""

import unittest

from nextstack.paper_similarity import abstract

BODY = "Models look at the picture and answer the question about it. " * 5


class AbstractTests(unittest.TestCase):
    def test_abstract_ends_at_the_introduction_whatever_the_numbering(self):
        for heading in (
            "1 Introduction",
            "1. INTRODUCTION",
            "I. INTRODUCTION",
            "Introduction",
            "Keywords: vision",
            "Figure 1: The method.",
            "∗Corresponding author: a@b.c",
        ):
            pages = ["A title\nAn author\nAbstract\n" + BODY + "\n" + heading + "\nThe rest of the paper."]
            self.assertEqual(abstract(pages), ("Abstract", 1, BODY.strip()), heading)
        self.assertEqual(abstract(["Title\nAbstract—" + BODY + "\nI. INTRODUCTION\nText"])[2], BODY.strip())
        self.assertEqual(
            abstract(["Cover", "Аннотация\n" + BODY + "\n1 Введение\nТекст"]), ("Abstract", 2, BODY.strip())
        )

    def test_words_cut_by_lines_and_numbers_of_lines_do_not_spoil_the_text(self):
        lines = [f"the model finds an ob-{i:03}\nject in pictures{i + 1:03}" for i in range(1, 31, 2)]
        section, page, text = abstract(["Abstract000\n" + "\n".join(lines) + "\n1 Introduction\nText"])
        self.assertEqual((section, page), ("Abstract", 1))
        self.assertEqual(text, " ".join(["the model finds an object in pictures"] * 15))
        self.assertIn("efficient", abstract(["Abstract\neﬃcient " + BODY])[2])

    def test_text_without_an_abstract_gives_its_beginning_and_an_empty_one_nothing(self):
        self.assertEqual(abstract(["", "Slides about grounding"]), ("Beginning", 2, "Slides about grounding"))
        self.assertIsNone(abstract([" ", ""]))
        self.assertIsNone(abstract([]))


if __name__ == "__main__":
    unittest.main()
