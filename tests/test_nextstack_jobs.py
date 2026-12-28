"""Integration tests for the PostgreSQL queue and restricted worker role."""

import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, datetime
from threading import Barrier
from uuid import uuid4

if os.environ.get("BLACKLODGE_TEST_ADMIN_URL") and os.environ.get("BLACKLODGE_WORKER_DATABASE_URL"):
    import psycopg
    from psycopg import errors

    from nextstack.jobs import claim, enqueue, extend, settle
    from nextstack.worker import JobFailure, SupersededJob, Worker


@unittest.skipUnless(
    os.environ.get("BLACKLODGE_TEST_ADMIN_URL") and os.environ.get("BLACKLODGE_WORKER_DATABASE_URL"),
    "requires dedicated PostgreSQL and worker roles",
)
class BackgroundJobsTest(unittest.TestCase):
    def setUp(self):
        self.team = uuid4()
        self.other_team = uuid4()
        self.queue = "test_" + self.team.hex
        self.kind = "index_paper"
        self.worker_url = os.environ["BLACKLODGE_WORKER_DATABASE_URL"]
        self.admin_url = os.environ["BLACKLODGE_TEST_ADMIN_URL"]
        with psycopg.connect(self.admin_url) as db:
            for team, user in ((self.team, "queue-tester"), (self.other_team, "other-tester")):
                db.execute("INSERT INTO workspaces VALUES (%s, 'Queue test')", (team,))
                db.execute(
                    "INSERT INTO memberships (workspace_id, user_id, role) VALUES (%s, %s, 'owner')", (team, user)
                )
        self.addCleanup(self.remove_teams)

    def remove_teams(self):
        with psycopg.connect(self.admin_url) as db:
            db.execute("DELETE FROM workspaces WHERE id IN (%s, %s)", (self.team, self.other_team))

    @contextmanager
    def producer(self, user="queue-tester"):
        with psycopg.connect(os.environ["BLACKLODGE_DATABASE_URL"]) as db:
            db.execute("SELECT set_config('blacklodge.user_id', %s, true)", (user,))
            yield db

    def insert(self, key, *, resource="paper:1", priority=0, max_attempts=5, delay_seconds=0, payload=None):
        with self.producer() as db:
            return enqueue(
                db,
                self.team,
                self.queue,
                self.kind,
                resource,
                key,
                {"paper_id": 1} if payload is None else payload,
                priority=priority,
                max_attempts=max_attempts,
                delay_seconds=delay_seconds,
            )

    def claim(self, operations=None, lease_seconds=60):
        with psycopg.connect(self.worker_url) as db:
            return claim(db, self.queue, operations or [self.kind], lease_seconds)

    def status(self, job_id):
        with psycopg.connect(self.admin_url) as db:
            return db.execute(
                """
                SELECT state, attempts, last_error, available_at, finished_at FROM background_jobs WHERE id = %s
            """,
                (job_id,),
            ).fetchone()

    def make_due(self, job_id):
        with psycopg.connect(self.admin_url) as db:
            db.execute(
                "UPDATE background_jobs SET available_at = clock_timestamp() - interval '1 second' WHERE id = %s",
                (job_id,),
            )

    def expire_lease(self, job_id):
        with psycopg.connect(self.admin_url) as db:
            db.execute(
                "UPDATE background_jobs SET lease_expires_at = clock_timestamp() - interval '1 second' WHERE id = %s",
                (job_id,),
            )

    def test_transactional_enqueue_deduplication_and_role_boundaries(self):
        barrier = Barrier(2)

        def insert_duplicate(_):
            barrier.wait(timeout=5)
            return self.insert("paper-1-v1")

        with ThreadPoolExecutor(max_workers=2) as executor:
            first, duplicate = executor.map(insert_duplicate, range(2))
        self.assertEqual(first, duplicate)
        with self.assertRaises(errors.DatabaseError) as problem:
            self.insert("paper-1-v1", payload={"paper_id": 999})
        self.assertEqual(problem.exception.sqlstate, "RS409")

        with self.assertRaises(errors.NoDataFound), self.producer() as db:
            enqueue(db, self.other_team, self.queue, self.kind, "paper:1", "paper-1-v1", {})
        with self.producer("other-tester") as db:
            other_id = enqueue(db, self.other_team, self.queue, self.kind, "paper:1", "paper-1-v1", {})
            self.assertNotEqual(other_id, first)

        with self.assertRaisesRegex(RuntimeError, "rollback"), self.producer() as db:
            rolled_back = enqueue(db, self.team, self.queue, self.kind, "paper:3", "rolled-back", {})
            raise RuntimeError("rollback")
        self.assertIsNone(self.status(rolled_back))

        with self.assertRaises(errors.InsufficientPrivilege), self.producer() as db:
            db.execute("SELECT * FROM background_jobs").fetchall()
        with self.assertRaises(errors.InsufficientPrivilege), self.producer() as db:
            claim(db, self.queue, [self.kind], 60)
        with self.assertRaises(errors.InsufficientPrivilege), psycopg.connect(self.worker_url) as db:
            db.execute("SELECT * FROM tasks").fetchall()
        with self.assertRaises(errors.InsufficientPrivilege), psycopg.connect(self.worker_url) as db:
            enqueue(db, self.team, self.queue, self.kind, "paper:1", "worker-cannot-enqueue", {})

    def test_claim_respects_priority_delay_and_excludes_concurrent_work_per_object(self):
        older = self.insert("paper-1-v1")
        high = self.insert("paper-1-v2", priority=20)
        parallel = self.insert("paper-2-v1", resource="paper:2", priority=-1)
        delayed = self.insert("paper-3-v1", resource="paper:3", priority=50, delay_seconds=600)
        self.assertIsNone(self.claim(["graph"]))
        first = self.claim()
        self.assertEqual(first.id, high)
        barrier = Barrier(4)

        def contender(_):
            barrier.wait(timeout=5)
            return self.claim()

        with ThreadPoolExecutor(max_workers=4) as executor:
            claims = [job.id for job in executor.map(contender, range(4)) if job is not None]
        self.assertEqual(claims, [parallel])
        with psycopg.connect(self.worker_url) as db:
            self.assertTrue(settle(db, first, "succeeded"))
        self.assertEqual(self.claim().id, older)
        self.assertEqual(self.status(delayed)[:2], ("queued", 0))

    def test_expired_lease_is_fenced_and_attempts_are_bounded(self):
        job_id = self.insert("paper-1-v1", max_attempts=2)
        first = self.claim()
        with psycopg.connect(self.worker_url) as db:
            self.assertTrue(extend(db, first, 90))
        self.expire_lease(job_id)
        with psycopg.connect(self.worker_url) as db:
            self.assertFalse(extend(db, first, 90))
            self.assertFalse(settle(db, first, "succeeded"))
        self.assertIsNone(self.claim())
        state, tries, reason, available, finished = self.status(job_id)
        self.assertEqual((state, tries, reason, finished), ("queued", 1, "lease_expired", None))
        self.assertGreater(available, datetime.now(UTC))
        self.make_due(job_id)
        second = self.claim()
        self.assertEqual((second.id, second.attempts), (job_id, 2))
        self.assertNotEqual(second.lease_token, first.lease_token)
        with psycopg.connect(self.worker_url) as db:
            self.assertFalse(settle(db, first, "succeeded"))
        self.expire_lease(job_id)
        self.assertIsNone(self.claim())
        self.assertEqual(self.status(job_id)[:3], ("failed", 2, "lease_expired"))
        self.assertIsNotNone(self.status(job_id)[4])

    def test_competing_workers_only_get_one_active_revision_of_an_object(self):
        for revision in range(8):
            self.insert(f"paper-1-v{revision}")
        barrier = Barrier(8)

        def contender(_):
            barrier.wait(timeout=5)
            return self.claim()

        with ThreadPoolExecutor(max_workers=8) as executor:
            claimed = [job for job in executor.map(contender, range(8)) if job is not None]
        self.assertEqual(len(claimed), 1)
        with psycopg.connect(self.admin_url) as db:
            self.assertEqual(
                db.execute(
                    "SELECT count(*) FROM background_jobs WHERE workspace_id = %s AND state = 'running'", (self.team,)
                ).fetchone()[0],
                1,
            )

    def test_worker_publishes_in_completion_transaction_and_handles_obsolete_jobs(self):
        from psycopg import sql

        job_id = self.insert("paper-1-v1")
        calls = []
        projection = sql.Identifier("queue_test_projection_" + self.team.hex)
        with psycopg.connect(self.admin_url) as db:
            db.execute(sql.SQL("CREATE TABLE {} (attempt integer)").format(projection))
            db.execute(sql.SQL("GRANT INSERT ON {} TO blacklodge_worker").format(projection))

        def drop_projection():
            with psycopg.connect(self.admin_url) as db:
                db.execute(sql.SQL("DROP TABLE {}").format(projection))

        self.addCleanup(drop_projection)

        def handler(job):
            self.assertEqual(job.requested_by, "queue-tester")

            def publish(db):
                calls.append(job.attempts)
                db.execute(sql.SQL("INSERT INTO {} VALUES (%s)").format(projection), (job.attempts,))
                # A failed publication must roll back settlement.
                if job.attempts == 1:
                    raise JobFailure("index_temporarily_unavailable")

            return publish

        worker = Worker(self.worker_url, self.queue, {self.kind: handler})
        self.assertTrue(worker.run_once())
        self.assertEqual(self.status(job_id)[:3], ("queued", 1, "index_temporarily_unavailable"))
        self.make_due(job_id)
        self.assertTrue(worker.run_once())
        self.assertEqual(self.status(job_id)[:3], ("succeeded", 2, None))
        self.assertEqual(calls, [1, 2])
        self.assertFalse(worker.run_once())
        with psycopg.connect(self.admin_url) as db:
            self.assertEqual(db.execute(sql.SQL("SELECT attempt FROM {}").format(projection)).fetchall(), [(2,)])

        obsolete_id = self.insert("paper-1-v2")

        def obsolete(job):
            raise SupersededJob()

        self.assertTrue(Worker(self.worker_url, self.queue, {self.kind: obsolete}).run_once())
        self.assertEqual(self.status(obsolete_id)[:3], ("superseded", 1, None))

    def test_arxiv_download_commits_with_index_job_and_retries_storage_failure(self):
        from io import BytesIO
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch

        from fastapi.testclient import TestClient

        from nextstack.api import Identity, create_app
        from nextstack.index_handlers import HANDLERS

        library = f"/api/v2/workspaces/{self.team}/library"
        blob = b"%PDF-1.4\nTest arXiv PDF"

        def jobs():
            with psycopg.connect(self.admin_url) as db:
                return db.execute(
                    "SELECT kind, id, state, last_error FROM background_jobs WHERE workspace_id = %s ORDER BY id",
                    (self.team,),
                ).fetchall()

        def response(*args, **kwargs):
            result = BytesIO(blob)
            result.status = 200
            result.headers = {"Content-Length": str(len(blob))}
            return result

        article = {"arxiv_id": "2401.01234", "title": "Download fixture", "authors": "", "year": 2024, "abstract": ""}
        with (
            TemporaryDirectory() as storage,
            patch.dict(os.environ, BLACKLODGE_FILE_ROOT=storage),
            patch("nextstack.library_writes.arxiv_search", return_value=[article]),
            TestClient(create_app(lambda _: Identity(id="queue-tester", name="Tester"))) as client,
        ):
            draft = {"arxiv_id": article["arxiv_id"], "request_id": str(uuid4())}
            added = client.post(library + "/arxiv", json=draft)
            self.assertEqual(added.status_code, 201, added.text)
            self.assertEqual(
                client.post(library + "/arxiv", json={**draft, "request_id": str(uuid4())}).json(), added.json()
            )
            paper_id = added.json()["id"]
            path = f"{library}/{paper_id}"
            self.assertEqual(client.get(path).json()["pdf_download"]["state"], "queued")
            rows = jobs()
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0][::2], ("download_arxiv_pdf", "queued"))
            download_id = rows[0][1]
            worker = Worker(self.worker_url, "indexing", HANDLERS)

            with patch("nextstack.arxiv_pdf.arxiv_http.open", side_effect=response) as upstream:
                with patch("nextstack.index_handlers.publish_files", side_effect=OSError("fixture storage failure")):
                    self.assertTrue(worker.run_once())
                self.assertEqual(
                    jobs(), [("download_arxiv_pdf", download_id, "queued", "arxiv_pdf_storage_unavailable")]
                )
                self.assertEqual(list(Path(storage).iterdir()), [])
                self.assertIsNone(client.get(path).json()["pdf_size"])
                self.make_due(download_id)
                self.assertTrue(worker.run_once())
                self.assertEqual(upstream.call_args.args[0].full_url, "https://arxiv.org/pdf/2401.01234")
            self.assertEqual(
                [(kind, state) for kind, _, state, _ in jobs()],
                [("download_arxiv_pdf", "succeeded"), ("index_paper", "queued")],
            )
            self.assertEqual(client.get(path).json()["pdf_size"], len(blob))
            self.assertEqual(client.get(path + "/pdf").content, blob)
            self.assertEqual(client.post(library + "/arxiv", json=draft).json(), added.json())
            again = client.post(library + "/arxiv", json={**draft, "request_id": str(uuid4())})
            self.assertEqual((again.status_code, again.json()["detail"]["duplicate"]["id"]), (409, paper_id))
            self.assertEqual(len(jobs()), 2)
            with patch("nextstack.index_handlers.extract_pdf", return_value=[]) as extract:
                self.assertTrue(worker.run_once())
                extract.assert_called_once()
            self.assertTrue(client.get(library + "/graph").json()["nodes"][0]["indexed"])
            self.assertFalse(worker.run_once())

    def test_arxiv_pdf_limit_is_terminal_without_an_index_job(self):
        from io import BytesIO
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch

        from fastapi.testclient import TestClient

        from nextstack.api import Identity, create_app
        from nextstack.index_handlers import HANDLERS

        library = f"/api/v2/workspaces/{self.team}/library"
        article = {"arxiv_id": "2401.01235", "title": "Oversized PDF", "authors": "", "year": None, "abstract": ""}
        with (
            TemporaryDirectory() as storage,
            patch.dict(os.environ, BLACKLODGE_FILE_ROOT=storage),
            patch("nextstack.library_writes.arxiv_search", return_value=[article]),
            TestClient(create_app(lambda _: Identity(id="queue-tester", name="Tester"))) as client,
        ):
            added = client.post(library + "/arxiv", json={"arxiv_id": article["arxiv_id"], "request_id": str(uuid4())})
            self.assertEqual(added.status_code, 201, added.text)
            path = f"{library}/{added.json()['id']}"
            duplicate = client.post(
                library,
                json={
                    "title": "Pasted arXiv source",
                    "request_id": str(uuid4()),
                    "source_url": "https://arxiv.org/pdf/2401.01235v2",
                },
            )
            self.assertEqual(duplicate.status_code, 201, duplicate.text)
            self.assertEqual(duplicate.json(), added.json())
            oversized = BytesIO()
            oversized.status = 200
            oversized.headers = {"Content-Length": str(100 * 1024 * 1024 + 1)}
            with patch("nextstack.arxiv_pdf.arxiv_http.open", return_value=oversized):
                worker = Worker(self.worker_url, "indexing", HANDLERS)
                self.assertTrue(worker.run_once())
                self.assertFalse(worker.run_once())
            result = client.get(path).json()
            self.assertEqual(result["pdf_download"], {"state": "failed", "error": "arxiv_pdf_too_large"})
            self.assertIsNone(result["pdf_size"])
            self.assertEqual(list(Path(storage).iterdir()), [])
            self.assertEqual(client.get(path + "/pdf").status_code, 404)

    def test_arxiv_pdf_stops_when_the_team_has_no_space_left(self):
        from io import BytesIO
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch

        from fastapi.testclient import TestClient

        from nextstack.api import Identity, create_app
        from nextstack.index_handlers import HANDLERS

        library = f"/api/v2/workspaces/{self.team}/library"
        article = {"arxiv_id": "2401.01236", "title": "No space left", "authors": "", "year": None, "abstract": ""}
        with (
            TemporaryDirectory() as storage,
            patch.dict(os.environ, BLACKLODGE_FILE_ROOT=storage),
            patch("nextstack.library_writes.arxiv_search", return_value=[article]),
            TestClient(create_app(lambda _: Identity(id="queue-tester", name="Tester"))) as client,
        ):
            added = client.post(library + "/arxiv", json={"arxiv_id": article["arxiv_id"], "request_id": str(uuid4())})
            self.assertEqual(added.status_code, 201, added.text)
            path = f"{library}/{added.json()['id']}"
            blob = b"%PDF-1.4\n" + b"x" * 1000
            with psycopg.connect(self.admin_url) as db:
                db.execute("UPDATE workspaces SET max_bytes = 500 WHERE id = %s", (self.team,))
            answer = BytesIO(blob)
            answer.status = 200
            answer.headers = {"Content-Length": str(len(blob))}
            with patch("nextstack.arxiv_pdf.arxiv_http.open", return_value=answer):
                worker = Worker(self.worker_url, "indexing", HANDLERS)
                self.assertTrue(worker.run_once())
                self.assertFalse(worker.run_once())
            result = client.get(path).json()
            self.assertEqual(result["pdf_download"], {"state": "failed", "error": "team_storage_full"})
            self.assertIsNone(result["pdf_size"])
            self.assertEqual(list(Path(storage).iterdir()), [])
            self.assertEqual(client.get(path + "/pdf").status_code, 404)

    def test_library_indexes_once_and_reads_team_graph_without_the_model(self):
        from tempfile import TemporaryDirectory
        from unittest.mock import patch

        from fastapi import HTTPException, Request
        from fastapi.testclient import TestClient

        from nextstack.api import Identity, create_app
        from nextstack.index_handlers import HANDLERS
        from nextstack.paper_similarity import DIMENSIONS

        def identity(request: Request):
            actor = request.headers.get("X-Test-User")
            if not actor:
                raise HTTPException(401)
            return Identity(id=actor, name=actor)

        with (
            TemporaryDirectory() as storage,
            patch.dict(os.environ, BLACKLODGE_FILE_ROOT=storage),
            TestClient(create_app(identity)) as client,
        ):
            routes = [f"/api/v2/workspaces/{team}/library" for team in (self.team, self.other_team)]
            headers = [{"X-Test-User": actor} for actor in ("queue-tester", "other-tester")]
            for library, header, count in zip(routes, headers, (2, 1), strict=True):
                for number in range(1, count + 1):
                    response = client.post(
                        library, headers=header, json={"request_id": str(uuid4()), "title": f"Paper {number}"}
                    )
                    self.assertEqual(response.status_code, 201, response.text)
                    upload = f"{library}/{response.json()['id']}/pdf"
                    blob = f"%PDF-1.4 fixture {number}".encode()
                    for _ in range(2):
                        result = client.put(upload, headers={**header, "Content-Type": "application/pdf"}, content=blob)
                        self.assertEqual(result.status_code, 200, result.text)
            self.assertEqual(client.get(routes[0] + "/graph", headers=headers[1]).status_code, 404)
            self.assertEqual(
                client.post(routes[0] + "/graph/index", headers=headers[0], json={}).json(), {"queued": 0, "active": 2}
            )

            worker = Worker(self.worker_url, "indexing", HANDLERS)
            synthetic_pages = ["Methods\nOne way to compare methods uses a controlled experiment."]
            with (
                patch("nextstack.index_handlers.extract_pdf", return_value=synthetic_pages) as extract,
                patch("nextstack.index_handlers.embed", return_value=[1.0] + [0.0] * (DIMENSIONS - 1)) as encode,
            ):
                for _ in range(6):
                    self.assertTrue(worker.run_once())
                self.assertFalse(worker.run_once())
            self.assertEqual(extract.call_count, 3)
            self.assertEqual(encode.call_count, 3)
            graph = client.get(routes[0] + "/graph", headers=headers[0]).json()
            self.assertEqual(len(graph["edges"]), 1)
            self.assertEqual(graph["edges"][0]["similarity"], 1)
            self.assertEqual(graph["edges"][0]["left_chunk"]["page"], 1)
            with psycopg.connect(self.admin_url) as db:
                dimensions = db.execute(
                    """
                    SELECT DISTINCT pg_typeof(embedding)::text, vector_dims(embedding)
                    FROM paper_chunks WHERE workspace_id = %s
                """,
                    (self.team,),
                ).fetchall()
                self.assertEqual(dimensions, [("vector", 384)])
            self.assertEqual(client.get(routes[1] + "/graph", headers=headers[1]).json()["edges"], [])
            self.assertEqual(
                client.post(routes[0] + "/graph/index", headers=headers[0], json={}).json(), {"queued": 0, "active": 0}
            )
            with psycopg.connect(self.admin_url) as db:
                db.execute("DELETE FROM library_papers WHERE workspace_id = %s AND id = 1", (self.team,))
            self.assertEqual(client.get(routes[0] + "/graph", headers=headers[0]).json()["edges"], [])
            with patch("nextstack.index_handlers.embed", side_effect=AssertionError("model ran after deletion")):
                self.assertTrue(worker.run_once())  # only the unused PDF is cleaned up
                self.assertFalse(worker.run_once())

    def test_a_failed_reading_can_be_started_again(self):
        from concurrent.futures import ThreadPoolExecutor
        from tempfile import TemporaryDirectory
        from unittest.mock import patch

        from fastapi.testclient import TestClient

        from nextstack.api import Identity, create_app
        from nextstack.index_handlers import HANDLERS
        from nextstack.paper_similarity import DIMENSIONS
        from nextstack.worker import JobFailure

        library = f"/api/v2/workspaces/{self.team}/library"
        vector = [1.0] + [0.0] * (DIMENSIONS - 1)
        with (
            TemporaryDirectory() as storage,
            patch.dict(os.environ, BLACKLODGE_FILE_ROOT=storage),
            TestClient(create_app(lambda _: Identity(id="queue-tester", name="Tester"))) as client,
            patch("nextstack.index_handlers.extract_pdf", return_value=["Abstract\nA method to compare papers."]),
        ):
            for number in (1, 2):
                paper = client.post(library, json={"request_id": str(uuid4()), "title": f"Paper {number}"}).json()["id"]
                client.put(
                    f"{library}/{paper}/pdf",
                    headers={"Content-Type": "application/pdf"},
                    content=b"%PDF-1.4 " + str(number).encode(),
                )
            again = lambda: client.post(library + "/graph/index", json={}).json()
            states = lambda: [
                (node["reading"], node["reading_error"]) for node in client.get(library + "/graph").json()["nodes"]
            ]
            self.assertEqual(again(), {"queued": 0, "active": 2})
            self.assertEqual(states(), [("queued", None)] * 2)
            worker = Worker(self.worker_url, "indexing", HANDLERS)
            with patch("nextstack.index_handlers.embed", side_effect=JobFailure("embedding_failed", retry=False)):
                while worker.run_once():
                    pass
            self.assertEqual(states(), [("failed", "embedding_failed")] * 2)
            with ThreadPoolExecutor(max_workers=2) as pool:
                answers = list(pool.map(lambda _: again(), range(2)))
            self.assertEqual(sorted(answer["queued"] for answer in answers), [0, 2])

            def refuse(job):
                raise JobFailure("comparison_stopped", retry=False)

            with patch("nextstack.index_handlers.embed", return_value=vector):
                half = Worker(self.worker_url, "indexing", {**HANDLERS, "compare_paper": refuse})
                while half.run_once():
                    pass
            self.assertEqual(states(), [("failed", "comparison_stopped")] * 2)  # read, but not compared
            self.assertEqual(again(), {"queued": 2, "active": 0})
            with patch("nextstack.index_handlers.embed", side_effect=AssertionError("read twice")):
                while worker.run_once():
                    pass
            self.assertEqual(states(), [(None, None)] * 2)
            self.assertEqual(len(client.get(library + "/graph").json()["edges"]), 1)
            self.assertEqual(again(), {"queued": 0, "active": 0})

    def test_pgvector_exact_scores_match_section_weighting(self):
        from psycopg.rows import dict_row

        def vector(x, y):
            return [float(x), float(y)] + [0.0] * 382

        before = [
            {"ordinal": 0, "section_kind": "method", "embedding": vector(1, 0)},
            {"ordinal": 1, "section_kind": "method", "embedding": vector(0, 1)},
            {"ordinal": 2, "section_kind": "summary", "embedding": vector(0, 1)},
        ]
        current = [
            {"ordinal": 0, "section_kind": "method", "embedding": vector(0.6, 0.8)},
            {"ordinal": 1, "section_kind": "summary", "embedding": vector(0, 1)},
        ]
        unmatched = [{"ordinal": 0, "section_kind": "other", "embedding": vector(1, 0)}]
        pdf = "b" * 64 + ".pdf"
        with psycopg.connect(self.admin_url) as db:
            db.execute("INSERT INTO library_files VALUES (%s,%s,1)", (self.team, pdf))
            generations = []
            for paper, (pipeline, chunks) in enumerate(
                [("test", unmatched), ("previous_model", current), ("test", before), ("test", current)], 1
            ):
                db.execute("INSERT INTO library_papers VALUES (%s,%s,NULL,'Paper',%s,'{}')", (self.team, paper, pdf))
                generation = db.execute(
                    """
                    INSERT INTO paper_indexes(workspace_id,paper_id,pipeline,pdf) VALUES (%s,%s,%s,%s) RETURNING id
                """,
                    (self.team, paper, pipeline, pdf),
                ).fetchone()[0]
                generations.append(generation)
                for chunk in chunks:
                    db.execute(
                        """
                        INSERT INTO paper_chunks VALUES (%s,%s,%s,'Section',%s,1,1,'Text',%s::vector(384))
                    """,
                        (self.team, generation, chunk["ordinal"], chunk["section_kind"], chunk["embedding"]),
                    )
        with self.producer() as db:
            job_id = enqueue(
                db, self.team, self.queue, "compare_paper", "paper:4", "compare-4", {"index_id": generations[-1]}
            )
        job = self.claim(["compare_paper"])
        self.assertEqual(job.id, job_id)
        with psycopg.connect(self.worker_url, row_factory=dict_row) as db:
            rows = db.execute("SELECT * FROM paper_graph_similarities(%s,%s,0)", (job.id, job.lease_token)).fetchall()
            denied = db.execute("SELECT * FROM paper_graph_similarities(%s,%s,0)", (job.id, uuid4())).fetchall()
        self.assertEqual(denied, [])
        self.assertEqual([row["earlier"] for row in rows], [generations[0], generations[2]])
        self.assertIsNone(rows[0]["similarity"])
        self.assertEqual([rows[1][key] for key in ("coverage", "earlier_chunk", "later_chunk")], [2, 2, 1])
        # Method: the mean of (0.6 + 0.8) / 2 and 0.8, weight 0.35. Summary: 1, weight 0.2.
        self.assertAlmostEqual(rows[1]["similarity"], (0.35 * 0.75 + 0.2) / 0.55, places=6)
