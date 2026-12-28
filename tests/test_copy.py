"""A copy of the site counts as whole only with every file that its database names."""

import hashlib
import io
import os
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
TEAM = "33333333-3333-4333-8333-333333333333"
NAME = hashlib.sha256(b"paper").hexdigest() + ".pdf"


class CopyTest(unittest.TestCase):
    def copy_of(self, files, rows=((TEAM, NAME, 5),), mark=b"== files\n", listed=True):
        packed = io.BytesIO()
        with tarfile.open(fileobj=packed, mode="w") as archive:
            for name, content in files.items() if isinstance(files, dict) else files:
                item = tarfile.TarInfo(name)
                item.size = len(content)
                archive.addfile(item, io.BytesIO(content))
        if not listed:
            return b"SET x = 1;\n" + mark + packed.getvalue()
        listed = "SET x = 1;\nCOPY public.library_files (workspace_id, name, size) FROM stdin;\n"
        listed += "".join("\t".join(map(str, row)) + "\n" for row in rows) + "\\.\n\n-- the end\n"
        return listed.encode() + mark + packed.getvalue()

    def run_it(self, what, content=b"", data="/nowhere"):
        return subprocess.run(
            [sys.executable, ROOT / "docker/site_data.py", what],
            input=content,
            capture_output=True,
            env={**os.environ, "BLACKLODGE_DATA": str(data)},
        )

    def check(self, *args, **more):
        return self.run_it("check", self.copy_of(*args, **more))

    @staticmethod
    def sign_in(path, people=0):
        db = sqlite3.connect(path)
        for table in ("accounts", "sessions", "workspace_sessions", "passkeys"):
            db.execute(f"CREATE TABLE {table} (id)")
        for table in ("accounts", "sessions", "workspace_sessions", "passkeys"):
            db.executemany(f"INSERT INTO {table} VALUES (?)", [(number,) for number in range(people)])
        db.commit()
        db.close()
        return path.read_bytes()

    def test_a_whole_copy_passes(self):
        answer = self.check({f"files/{TEAM}/{NAME}": b"paper", "files/other": b"not named by the database"})
        self.assertEqual((0, b"Every file is here: 1\n"), (answer.returncode, answer.stdout), answer.stderr)
        self.assertEqual(0, self.check({}, rows=()).returncode, "a new site has no files")

    def test_a_missing_or_damaged_file_is_named(self):
        for files in ({}, {f"files/{TEAM}/{NAME}": b"pap"}, {f"files/{TEAM}/{NAME}": b"PAPER"}):
            answer = self.check(files)
            self.assertNotEqual(0, answer.returncode)
            self.assertIn(NAME.encode(), answer.stderr)

    def test_a_file_that_is_there_twice_does_not_pass(self):
        """Otherwise the first one is checked and the second one stays on the disk."""
        path = f"files/{TEAM}/{NAME}"
        for again in (path, f"files/./{TEAM}//{NAME}", f"./{path}"):
            data = Path(self.enterContext(tempfile.TemporaryDirectory()))
            twice = self.copy_of([(path, b"paper"), (again, b"PAPER")])
            for what in ("check", "stage"):
                answer = self.run_it(what, twice, data)
                self.assertNotEqual(0, answer.returncode, again)
                self.assertIn(b"Twice in the archive", answer.stderr)

    def test_only_what_the_database_names_is_unpacked(self):
        data = Path(self.enterContext(tempfile.TemporaryDirectory()))
        whole = {
            "files/.upload-x1/upload": b"%PDF-half",
            f"files/{TEAM}/.notion/roots.json": b"{}",
            f"files/{TEAM}/{NAME}": b"paper",
        }
        self.assertEqual(0, self.run_it("stage", self.copy_of(whole), data).returncode)
        found = [path for path in (data / ".restored").rglob("*") if path.is_file()]
        self.assertEqual([data / f".restored/files/{TEAM}/{NAME}"], found)
        for name in ("../outside", "/etc/outside", "auth/auth.db"):
            self.assertNotEqual(0, self.run_it("stage", self.copy_of({name: b"x"}), data).returncode, name)

    def test_old_sessions_do_not_come_back(self):
        data = Path(self.enterContext(tempfile.TemporaryDirectory()))
        base = self.sign_in(data / "copy.db", people=2)
        self.run_it("stage", self.copy_of({f"files/{TEAM}/{NAME}": b"paper"}), data)
        self.assertEqual(0, self.run_it("stage-sign-in", base, data).returncode)
        with closing(sqlite3.connect(data / ".restored/auth/auth.db")) as db:
            left = [
                db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                for table in ("accounts", "passkeys", "sessions", "workspace_sessions")
            ]
        self.assertEqual([2, 2, 0, 0], left)

    def test_passkeys_are_named_and_can_be_left_out(self):
        data = Path(self.enterContext(tempfile.TemporaryDirectory()))
        path = data / "copy.db"
        self.sign_in(path)
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("DROP TABLE passkeys")
            db.execute("CREATE TABLE passkeys (id, name, label, created_at)")
            db.executemany(
                "INSERT INTO passkeys VALUES (?, ?, ?, ?)", [("a", "Ann", "Mac", 0), ("b", "Bob", "Phone", 86400_000)]
            )
        with patch.dict(os.environ, ADMIN_PASSKEY_ID="a"):
            answer = self.run_it("passkeys", path.read_bytes()).stdout.decode()
        self.assertEqual(
            "  Ann · Mac · added 1970-01-01 · opens the administrator panel\n  Bob · Phone · added 1970-01-02\n", answer
        )
        self.run_it("stage", self.copy_of({f"files/{TEAM}/{NAME}": b"paper"}), data)
        self.assertEqual(0, self.run_it("stage-sign-in", path.read_bytes(), data).returncode)
        self.assertEqual(0, self.run_it("drop-passkeys", data=data).returncode)
        with closing(sqlite3.connect(data / ".restored/auth/auth.db")) as db:
            self.assertEqual((0,), db.execute("SELECT count(*) FROM passkeys").fetchone())

    def test_a_list_that_is_cut_off_does_not_pass(self):
        self.assertNotEqual(0, self.check({f"files/{TEAM}/{NAME}": b"paper"}, mark=b"").returncode)
        self.assertNotEqual(0, self.check({}, listed=False).returncode, "no list at all is not an empty library")

    def test_a_copy_takes_the_place_and_a_failure_gives_it_back(self):
        data = Path(self.enterContext(tempfile.TemporaryDirectory()))
        whole, base = self.copy_of({f"files/{TEAM}/{NAME}": b"paper"}), self.sign_in(data / "copy.db", people=1)
        (data / "auth").mkdir()
        (data / "files").mkdir()
        old = self.sign_in(data / "auth/auth.db")
        self.assertEqual(0, self.run_it("empty", data=data).returncode)
        ok = lambda what, content=b"": self.assertEqual(
            0, (answer := self.run_it(what, content, data)).returncode, answer.stderr
        )
        ok("stage", whole)
        self.assertNotEqual(0, self.run_it("stage-sign-in", b"not a database", data).returncode)
        self.assertNotEqual(0, self.run_it("stage", self.copy_of({}), data).returncode, "a copy without its file")
        self.assertEqual(old, (data / "auth/auth.db").read_bytes(), "nothing has changed yet")
        ok("stage", whole)
        ok("stage-sign-in", base)
        self.assertEqual(b"no\n", self.run_it("unfinished", data=data).stdout)
        ok("switch")
        self.assertEqual(b"yes\n", self.run_it("unfinished", data=data).stdout)
        self.assertEqual(b"paper", (data / f"files/{TEAM}/{NAME}").read_bytes())
        ok("back")
        self.assertEqual((old, []), ((data / "auth/auth.db").read_bytes(), list((data / "files").iterdir())))
        ok("stage", whole)
        ok("stage-sign-in", base)
        ok("switch")
        ok("done")
        self.assertEqual(b"no\n", self.run_it("unfinished", data=data).stdout)
        self.assertEqual({"auth", "copy.db", "files"}, {path.name for path in data.iterdir()})
        self.assertNotEqual(0, self.run_it("empty", data=data).returncode, "it has people now")

    def test_a_site_with_an_account_and_no_team_is_not_empty(self):
        data = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (data / "auth").mkdir()
        self.sign_in(data / "auth/auth.db", people=1)
        self.assertIn(b"accounts", self.run_it("empty", data=data).stderr)


if __name__ == "__main__":
    unittest.main()
