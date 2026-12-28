"""CPU-only indexing and incremental comparison handlers."""

import json
import os
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from nextstack.arxiv_pdf import download_pdf
from nextstack.files import publish_files
from nextstack.paper_similarity import PIPELINE, abstract
from nextstack.worker import JobFailure, SupersededJob


def extract_pdf(path):
    try:
        result = subprocess.run(
            [sys.executable, "-m", "nextstack.pdf_text", str(path)],
            capture_output=True,
            encoding="utf-8",
            check=True,
            timeout=45,
        )
    except subprocess.TimeoutExpired as error:
        raise JobFailure("pdf_extraction_timeout") from error
    except subprocess.CalledProcessError as error:
        raise JobFailure("pdf_extraction_failed", retry=False) from error
    return json.loads(result.stdout)


def embed(text):
    try:
        result = subprocess.run(
            [sys.executable, "-m", "nextstack.text_vector"],
            input=text,
            capture_output=True,
            encoding="utf-8",
            check=True,
            timeout=45,
        )
    except subprocess.TimeoutExpired as error:
        raise JobFailure("embedding_timeout") from error
    except subprocess.CalledProcessError as error:
        raise JobFailure("embedding_failed") from error
    answer = json.loads(result.stdout)
    if "error" in answer:
        raise JobFailure(answer["error"], retry=answer["error"] == "model_unavailable")
    return answer["embedding"]


def read_rows(statement, params):
    with psycopg.connect(
        os.environ["BLACKLODGE_WORKER_DATABASE_URL"],
        row_factory=dict_row,
        connect_timeout=5,
        options="-c statement_timeout=10000",
    ) as db:
        return db.execute(statement, params).fetchall()


@contextmanager
def download_arxiv_pdf(job):
    source = read_rows("SELECT * FROM arxiv_pdf_source(%s,%s)", (job.id, job.lease_token))
    if not source:
        raise SupersededJob()
    storage = os.environ.get("BLACKLODGE_FILE_ROOT")
    if not storage:
        raise JobFailure("arxiv_pdf_storage_unavailable")
    root = Path(storage)
    try:
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        staging = TemporaryDirectory(prefix=".arxiv-", dir=root)
    except OSError as error:
        raise JobFailure("arxiv_pdf_storage_unavailable") from error
    with staging as folder:
        directory = Path(folder)
        name, size = download_pdf(source[0]["arxiv_id"], directory)

        def publish(db):
            try:
                published = db.execute(
                    "SELECT publish_arxiv_pdf(%s,%s,%s,%s)", (job.id, name, size, PIPELINE)
                ).fetchone()[0]
            except psycopg.DatabaseError as error:
                if error.sqlstate == "RS413":
                    raise JobFailure("team_storage_full", retry=False) from error
                raise
            if not published:
                raise SupersededJob()
            # Publication occurs in the same transaction as queue settlement and scheduling indexing.
            try:
                publish_files({name: size}, directory, root / str(job.workspace_id))
            except (OSError, ValueError) as error:
                raise JobFailure("arxiv_pdf_storage_unavailable") from error

        yield publish


def index_paper(job):
    if job.payload.get("pipeline") != PIPELINE:
        raise JobFailure("unsupported_index_pipeline", retry=False)
    source = read_rows("SELECT * FROM paper_index_source(%s,%s)", (job.id, job.lease_token))
    if not source:
        raise SupersededJob()
    root = os.environ.get("BLACKLODGE_FILE_ROOT")
    if not root:
        raise JobFailure("pdf_storage_unavailable")
    directory = Path(root) / str(job.workspace_id)
    path = directory / source[0]["pdf"]
    if directory.is_symlink() or path.is_symlink() or not path.is_file() or path.stat().st_size != source[0]["size"]:
        raise JobFailure("pdf_file_unavailable")
    chunks = []
    if found := abstract(extract_pdf(path)):
        section, page, text = found
        chunks.append(
            {
                "ordinal": 0,
                "section": section,
                "section_kind": "summary",
                "first_page": page,
                "last_page": page,
                "body": text,
                "embedding": embed(text),
            }
        )

    def publish(db):
        if not db.execute("SELECT publish_paper_index(%s,%s)", (job.id, Jsonb(chunks))).fetchone()[0]:
            raise SupersededJob()

    return publish


def compare_paper(job):
    statement = "SELECT * FROM paper_graph_similarities(%s,%s,%s)"
    edges = []
    after = 0
    while batch := read_rows(statement, (job.id, job.lease_token, after)):
        edges.extend(row for row in batch if row["similarity"] is not None)
        after = batch[-1]["earlier"]

    def publish(db):
        if not db.execute("SELECT publish_paper_edges(%s,%s)", (job.id, Jsonb(edges))).fetchone()[0]:
            raise SupersededJob()

    return publish


def remove_file(job):
    """Delete a PDF or a visualization that no article uses any more."""
    storage = os.environ.get("BLACKLODGE_FILE_ROOT")
    if not storage or not Path(storage).is_dir():
        raise JobFailure("file_storage_unavailable")
    folder = Path(storage) / str(job.workspace_id)

    def publish(db):
        # The team stays locked until the commit, so nobody can attach the same file in between.
        if db.execute("SELECT forget_library_file(%s)", (job.id,)).fetchone()[0] and not folder.is_symlink():
            (folder / job.object_key).unlink(missing_ok=True)

    return publish


HANDLERS = {
    "download_arxiv_pdf": download_arxiv_pdf,
    "index_paper": index_paper,
    "compare_paper": compare_paper,
    "remove_file": remove_file,
}
