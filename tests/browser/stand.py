"""The site for the browser checks. Everybody is the person named in the cookie `u`, `demo` without it.

What comes from outside is played here: Notion, arXiv, and the search model. A vector is made of the words of a text, so papers that
have words in common are close to each other, always in the same way. The worker is a thread of this program."""

import io
import math
import os
import re
import sys
import threading
import zlib
from pathlib import Path

import uvicorn

from nextstack import index_handlers, library_search, library_writes
from nextstack.api import Identity, create_app
from nextstack.paper_similarity import DIMENSIONS
from nextstack.paper_sources import save_stream
from nextstack.worker import Worker
from tests.browser import data

COMMON = set(
    "a an and are as at be but by for from how in instead is it its no not of on or so that the their them they this to too we what when where which who with".split()
)
ARTICLES = {item["arxiv_id"]: item for item in data.papers() if item["arxiv_id"]}


def vector(text):
    found = [0.0] * DIMENSIONS
    for word in re.findall(r"\w+", text.lower()):
        if word not in COMMON:
            found[zlib.crc32(word.encode()) % DIMENSIONS] += 1
    size = math.sqrt(sum(value * value for value in found))
    return [value / size for value in found] if size else [1.0] + [0.0] * (DIMENSIONS - 1)


def arxiv_search(request):
    words = set(re.findall(r"\w+", request.lower()))
    known = [
        item
        for number, item in ARTICLES.items()
        if number in request or words & set(re.findall(r"\w+", item["title"].lower())) - COMMON
    ]
    return [
        {
            "arxiv_id": item["arxiv_id"],
            "title": item["title"],
            "authors": item["authors"],
            "year": 1999,
            "abstract": item["abstract"],
        }
        for item in known[:15]
    ]


def arxiv_pdf(number, folder):
    return save_stream(io.BytesIO(data.paper_pdf(ARTICLES[number])).read, folder)


def main(port):
    from tests.notion_fake import TOKEN

    os.environ.update(
        BROWSER_NOTION=TOKEN,
        BLACKLODGE_INDEX_MODEL_DIR="played",
        BLACKLODGE_NOTION_WORKSPACES=f'{{"{data.TEAM}": {{"token_env": "BROWSER_NOTION", "discover": true}}}}',
    )
    index_handlers.embed, index_handlers.download_pdf = vector, arxiv_pdf
    library_writes.arxiv_search = arxiv_search
    library_search.QueryModel.ask = lambda self, text: {"embedding": vector(text)}
    notion, turn = data.TeamNotion(), threading.Lock()

    def send(*request):
        with turn:  # several people press at once
            notion.calls.clear()
            return notion.send(*request)

    def identity(request):
        person = request.cookies.get("u", "demo")
        return Identity(id=person, name=data.PEOPLE.get(person, (person,))[0])

    worker = Worker(os.environ["BLACKLODGE_WORKER_DATABASE_URL"], "indexing", index_handlers.HANDLERS)
    threading.Thread(target=worker.run, args=(threading.Event(), 0.3), daemon=True).start()
    uvicorn.run(create_app(identity, notion_transport=send), host="127.0.0.1", port=port, log_level="warning")


if __name__ == "__main__":
    assert Path("nextstack/web/dist/index.html").is_file(), "Build the interface first: make web"
    main(int(sys.argv[1]))
