"""Rehearse conversion of existing vectors without regenerating the index."""

import importlib
import os
import unittest
from uuid import uuid4


@unittest.skipUnless(
    os.environ.get("BLACKLODGE_TEST_ADMIN_URL") and os.environ.get("BLACKLODGE_MIGRATION_URL"),
    "requires a dedicated migrated PostgreSQL database",
)
class PgvectorMigrationTest(unittest.TestCase):
    def test_upgrade_preserves_existing_chunks_edges_and_jobs(self):
        from alembic.migration import MigrationContext
        from alembic.operations import Operations
        from sqlalchemy import create_engine

        migration = importlib.import_module("nextstack.migrations.versions.0014_pgvector")
        engine = create_engine(os.environ["BLACKLODGE_MIGRATION_URL"])
        self.addCleanup(engine.dispose)
        with engine.connect() as db, db.begin() as transaction, Operations.context(MigrationContext.configure(db)):
            migration.downgrade()
            team = uuid4()
            db.exec_driver_sql("INSERT INTO workspaces VALUES (%s, 'Vector conversion test')", (team,))
            generations = []
            embeddings = [[0.6, 0.8] + [0.0] * 382, [0.0, 1.0] + [0.0] * 382]
            for paper, embedding in enumerate(embeddings, 1):
                db.exec_driver_sql("INSERT INTO library_papers VALUES (%s,%s,NULL,'Paper',NULL,'{}')", (team, paper))
                generation = db.exec_driver_sql(
                    """
                    INSERT INTO paper_indexes(workspace_id,paper_id,pipeline,pdf) VALUES (%s,%s,'existing','file')
                    RETURNING id
                """,
                    (team, paper),
                ).scalar_one()
                db.exec_driver_sql(
                    """
                    INSERT INTO paper_chunks VALUES (%s,%s,0,'Section','method',1,1,'Saved text',%s::real[])
                """,
                    (team, generation, embedding),
                )
                generations.append(generation)
            db.exec_driver_sql("INSERT INTO paper_edges VALUES (%s,%s,%s,0.8,1,0,0)", (team, *generations))
            job = db.exec_driver_sql(
                """
                INSERT INTO background_jobs(workspace_id,requested_by,queue,kind,object_key,dedup_key,payload,max_attempts)
                    VALUES (%s,'tester','indexing','compare_paper','paper:2','test','{}',5) RETURNING id
            """,
                (team,),
            ).scalar_one()

            migration.upgrade()
            rows = db.exec_driver_sql(
                """
                SELECT index_id, body, embedding::real[], pg_typeof(embedding)::text
                FROM paper_chunks WHERE workspace_id = %s ORDER BY index_id
            """,
                (team,),
            ).all()
            self.assertEqual([row.index_id for row in rows], generations)
            for row, expected in zip(rows, embeddings, strict=True):
                self.assertEqual((row.body, row[3]), ("Saved text", "vector"))
                self.assertEqual(len(row[2]), 384)
                for actual, original in zip(row[2], expected, strict=True):
                    self.assertAlmostEqual(actual, original, places=7)
            self.assertAlmostEqual(
                db.exec_driver_sql(
                    """
                SELECT similarity FROM paper_edges WHERE workspace_id = %s
            """,
                    (team,),
                ).scalar_one(),
                0.8,
                places=6,
            )
            self.assertEqual(
                db.exec_driver_sql("SELECT state FROM background_jobs WHERE id = %s", (job,)).scalar_one(), "queued"
            )
            transaction.rollback()
