"""Bounded PDF text extraction in a process of its own: the first pages for the worker, any pages for agents."""

import json
import resource
import sys

MAX_PAGES = 3  # the abstract stands at the beginning
MAX_CHARACTERS = 60_000


def main():
    if sys.platform.startswith("linux"):
        budget = 256 * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_AS, (budget, budget))

    from pypdf import PdfReader

    chosen = [int(value) for value in sys.argv[2:]]  # the first page, counted from 1, and how many
    first, count = chosen or (1, MAX_PAGES)
    pages, cut = [], False
    remaining = MAX_CHARACTERS
    with open(sys.argv[1], "rb") as source:
        reader = PdfReader(source)
        total = len(reader.pages)
        for index in range(first - 1, min(total, first - 1 + count)):
            # The plain mode follows the order of the text, so two columns do not mix.
            text = reader.pages[index].extract_text() or ""
            # Some fonts give halves of UTF-16 pairs. Join them, and mark those that have no pair.
            text = text.encode("utf-16", "surrogatepass").decode("utf-16", "replace")
            if chosen and pages and len(text) > remaining:
                break  # this page is given whole next time
            cut = cut or len(text) > remaining
            pages.append(text[:remaining])
            remaining -= len(pages[-1])
            if remaining <= 0:
                break
    print(json.dumps({"count": total, "pages": pages, "cut": cut} if chosen else pages, ensure_ascii=False))


if __name__ == "__main__":
    main()
