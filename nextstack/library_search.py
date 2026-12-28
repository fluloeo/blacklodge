"""Search in the library: by words (BM25) and by meaning (the vectors of the graph), joined by the places in both lists."""

import json
import logging
import math
import os
import re
import subprocess
import sys
import threading
import time
from collections import OrderedDict
from uuid import UUID

from fastapi import Depends, Query
from psycopg import Connection

from nextstack.paper_similarity import PIPELINE

log = logging.getLogger(__name__)
K1, B = 1.2, 0.75  # the usual numbers of BM25
RRF = 60  # and of reciprocal rank fusion
# The words of a request are few, so it is less similar to an abstract than another abstract is.
MIN_MEANING, SHARE_OF_BEST, MOST = 0.25, 0.7, 8
IDLE_SECONDS, ANSWER_SECONDS, PAUSE_SECONDS = 180, 8, 60


class QueryModel:
    """The model lives in a process of its own while people search. After some quiet minutes its memory goes back to the system."""

    def __init__(self):
        self.lock, self.process, self.used, self.broken = threading.Lock(), None, 0, -PAUSE_SECONDS
        self.known = OrderedDict()

    def vector(self, text):
        """None when there is no model here: then only the words are compared."""
        # The model has read only English. Its answers to Russian requests are accidental.
        if not os.environ.get("BLACKLODGE_INDEX_MODEL_DIR") or len(re.findall("[A-Za-z]", text)) < max(
            3, len(text) / 2
        ):
            return None
        with self.lock:
            if text in self.known:
                self.known.move_to_end(text)
                return self.known[text]
            if time.monotonic() - self.broken < PAUSE_SECONDS:
                return None
            try:
                answer = self.ask(text)
            except (OSError, ValueError):
                answer = {"error": "model_stopped"}
            if "embedding" not in answer:
                log.warning("Search by meaning is not available: %s", answer.get("error"))
                self.broken = time.monotonic()
                self.stop()
                return None
            self.known[text] = answer["embedding"]
            if len(self.known) > 500:
                self.known.popitem(last=False)
            return answer["embedding"]

    def ask(self, text):
        if self.process is None or self.process.poll() is not None:
            self.process = subprocess.Popen(
                [sys.executable, "-m", "nextstack.text_vector", "--serve"],
                text=True,
                encoding="utf-8",
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
            )
            threading.Thread(target=self.rest, args=(self.process,), daemon=True).start()
        self.used = time.monotonic()
        guard = threading.Timer(ANSWER_SECONDS, self.process.kill)
        guard.start()
        try:
            self.process.stdin.write(json.dumps(text) + "\n")
            self.process.stdin.flush()
            return json.loads(self.process.stdout.readline() or '{"error": "model_stopped"}')
        finally:
            guard.cancel()

    def rest(self, process):
        while process.poll() is None:
            time.sleep(min(5, IDLE_SECONDS))
            with self.lock:
                if process is self.process and time.monotonic() - self.used > IDLE_SECONDS:
                    self.stop()

    def stop(self):
        if self.process is not None:
            self.process.kill()
            self.process.wait()
            for stream in (self.process.stdin, self.process.stdout):
                try:
                    stream.close()
                except OSError:
                    pass
            self.process = None


def by_words(db, workspace_id, text):
    """BM25. A word in the title counts three times. The last word may be only begun."""
    last = re.search(r"[\w-]{3,}$", text.lower())
    last = last.group() if last else ""
    rows = db.execute(
        """
        WITH asked AS (
            SELECT DISTINCT lexeme FROM unnest(to_tsvector('pg_catalog.russian', %(text)s))
        ), docs AS (
            SELECT p.id, p.words || setweight(to_tsvector('pg_catalog.russian', coalesce(g.name, '')), 'B') || coalesce(m.words, '')
                || CASE WHEN coalesce(p.metadata->>'abstract', '') = '' THEN setweight(to_tsvector('pg_catalog.russian', coalesce((
                    SELECT c.body FROM paper_indexes i JOIN paper_chunks c ON c.workspace_id = i.workspace_id AND c.index_id = i.id
                    WHERE i.workspace_id = p.workspace_id AND i.paper_id = p.id AND i.pdf = p.pdf AND i.pipeline = %(pipeline)s
                    ORDER BY c.ordinal LIMIT 1), '')), 'C') ELSE '' END AS words
            FROM library_papers p
            LEFT JOIN library_groups g ON g.workspace_id = p.workspace_id AND g.id = p.group_id
            LEFT JOIN library_markdown m ON m.workspace_id = p.workspace_id AND m.paper_id = p.id AND m.current
            WHERE p.workspace_id = %(team)s
        ), counted AS (
            -- Every word of a paper once: is it asked for, how often is it there, how much does its place count.
            SELECT d.id, coalesce(a.lexeme, CASE WHEN %(last)s <> '' AND (starts_with(w.lexeme, %(last)s)
                       OR length(w.lexeme) >= 5 AND starts_with(%(last)s, w.lexeme)) THEN %(last)s END) AS term,
                   sum(cardinality(w.positions)) AS times,
                   sum(cardinality(w.positions) + 2 * cardinality(array_positions(w.weights, 'A')) + cardinality(array_positions(w.weights, 'B'))) AS weight
            FROM docs d LEFT JOIN LATERAL unnest(d.words) w ON true LEFT JOIN asked a ON a.lexeme = w.lexeme
            GROUP BY 1, 2
        )
        SELECT id, coalesce(sum(times), 0) AS length, jsonb_object_agg(term, weight) FILTER (WHERE term IS NOT NULL) AS found
        FROM counted GROUP BY id ORDER BY id
    """,
        {"text": text, "last": last, "team": workspace_id, "pipeline": PIPELINE},
    ).fetchall()
    if not rows:
        return []
    usual = sum(row["length"] for row in rows) / len(rows) or 1
    seen = {}
    for row in rows:
        for term in row["found"] or {}:
            seen[term] = seen.get(term, 0) + 1
    rare = {term: math.log(1 + (len(rows) - count + 0.5) / (count + 0.5)) for term, count in seen.items()}
    scores = {}
    for row in rows:
        found = row["found"] or {}
        # A long request need not match in full, but one common word of it is not enough.
        if found and sum(rare[term] for term in found) >= sum(rare.values()) / 2:
            scores[row["id"]] = sum(
                rare[term]
                * float(weight)
                * (K1 + 1)
                / (float(weight) + K1 * (1 - B + B * float(row["length"]) / float(usual)))
                for term, weight in found.items()
            )
    return sorted(scores, key=lambda id: (-scores[id], id))


def by_meaning(db, workspace_id, vector):
    rows = db.execute(
        """
        SELECT p.id, max(1 - (c.embedding <=> %s::vector)) AS similarity FROM library_papers p
        JOIN paper_indexes i ON i.workspace_id = p.workspace_id AND i.paper_id = p.id AND i.pdf = p.pdf AND i.pipeline = %s
        JOIN paper_chunks c ON c.workspace_id = i.workspace_id AND c.index_id = i.id
        WHERE p.workspace_id = %s GROUP BY p.id ORDER BY similarity DESC, p.id LIMIT %s
    """,
        (json.dumps(vector), PIPELINE, workspace_id, MOST),
    ).fetchall()
    limit = max(MIN_MEANING, SHARE_OF_BEST * rows[0]["similarity"]) if rows else 1
    return [row["id"] for row in rows if row["similarity"] >= limit]


def fuse(*lists):
    """Reciprocal rank fusion: what stands high in any list, and higher still when it is in both."""
    scores = {}
    for found in lists:
        for place, id in enumerate(found, 1):
            scores[id] = scores.get(id, 0) + 1 / (RRF + place)
    return sorted(scores, key=lambda id: (-scores[id], id))


def add_library_search(router, identity, team_connection):
    model = QueryModel()

    def asked(q: str = Query(min_length=1, max_length=300), _=Depends(identity)):
        """The model answers before a connection to the database is taken: it may have to start first."""
        text = " ".join(q.replace("\x00", " ").split())
        return text, model.vector(text) if text else None

    @router.get("/workspaces/{workspace_id}/library/search")
    def search(workspace_id: UUID, request=Depends(asked), db: Connection = Depends(team_connection)):
        text, vector = request
        words = by_words(db, workspace_id, text)
        meaning = by_meaning(db, workspace_id, vector) if vector else []
        return {"papers": [{"id": id, "words": id in words, "meaning": id in meaning} for id in fuse(words, meaning)]}

    return model
