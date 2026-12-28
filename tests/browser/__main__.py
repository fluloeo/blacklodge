"""Every button of the site in a real Chrome, on an invented team.

    python -m tests.browser                      all areas
    python -m tests.browser tasks notion         some of them; --only word: only the checks with this word in the name
    python -m tests.browser tasks --url http://127.0.0.1:8201 --team ID      on a running copy of other data

The checks add, change and delete records, so every area gets a database and a site of its own, two at a time. They need PostgreSQL
with pgvector (the same four variables as the other tests, `make test-browser` sets them) and the built interface. A failed check
leaves a picture and the log of its area in --out.
"""

import argparse
import importlib
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

ROOT = Path(__file__).resolve().parents[2]
AREAS = ["notion", "tasks", "graph", "library", "articles", "roadmap", "agents"]  # the longest first
SOURCE = "blacklodge_browser"
VARIABLES = (
    "BLACKLODGE_TEST_ADMIN_URL",
    "BLACKLODGE_MIGRATION_URL",
    "BLACKLODGE_DATABASE_URL",
    "BLACKLODGE_WORKER_DATABASE_URL",
)


def admin(statement, database=None):
    import psycopg

    with psycopg.connect(
        at(os.environ["BLACKLODGE_TEST_ADMIN_URL"], database) if database else os.environ["BLACKLODGE_TEST_ADMIN_URL"],
        autocommit=True,
    ) as db:
        return db.execute(statement).fetchall() if statement.startswith("SELECT") else db.execute(statement)


def at(url, database):
    return urlunsplit(urlsplit(url)._replace(path="/" + database))


class Stand:
    """The site on one database, with a folder of files of its own."""

    def __init__(self, database, files, log):
        with socket.socket() as free:
            free.bind(("127.0.0.1", 0))
            self.port = free.getsockname()[1]
        self.url, self.log = f"http://127.0.0.1:{self.port}", open(log, "w")
        settings = {name: at(os.environ[name], database) for name in VARIABLES}
        # The browser of the checks lives in Moscow too, so both name the same days.
        settings.update(
            BLACKLODGE_FILE_ROOT=str(files),
            BLACKLODGE_TIMEZONE="Europe/Moscow",
            BLACKLODGE_LANGUAGE="en",
            PYTHONDONTWRITEBYTECODE="1",
        )
        self.process = subprocess.Popen(
            [sys.executable, "-m", "tests.browser.stand", str(self.port)],
            cwd=ROOT,
            env={**os.environ, **settings},
            stdout=self.log,
            stderr=subprocess.STDOUT,
        )

    def __enter__(self):
        for _ in range(150):
            if self.process.poll() is not None:
                break
            try:
                urllib.request.urlopen(self.url + "/workspace/", timeout=5).close()
                return self
            except (urllib.error.URLError, OSError):
                time.sleep(0.2)
        self.__exit__()
        sys.exit("The site did not start:\n" + Path(self.log.name).read_text()[-2000:])

    def __exit__(self, *_):
        self.process.terminate()
        self.process.wait(20)
        self.log.close()


def prepare(files, out):
    """One filled database. Every area works on a copy of it."""
    import psycopg

    from tests.browser import data

    admin(f"DROP DATABASE IF EXISTS {SOURCE} WITH (FORCE)")
    admin(f"CREATE DATABASE {SOURCE} TEMPLATE template0 ENCODING 'UTF8'")
    subprocess.run(
        [sys.executable, "-m", "alembic", "-c", "nextstack/alembic.ini", "upgrade", "head"],
        cwd=ROOT,
        check=True,
        capture_output=True,
        env={**os.environ, "BLACKLODGE_MIGRATION_URL": at(os.environ["BLACKLODGE_MIGRATION_URL"], SOURCE)},
    )
    with psycopg.connect(at(os.environ["BLACKLODGE_TEST_ADMIN_URL"], SOURCE)) as db:
        for name in ("db_access.sql", "worker_access.sql"):
            db.execute((ROOT / "nextstack" / name).read_text())
        data.base(db)
    files.mkdir()
    with Stand(SOURCE, files, out / "stand.log") as stand:
        data.fill(stand.url)
        for _ in range(300):  # the worker reads the papers
            left = dict(
                admin("SELECT state, count(*) FROM background_jobs WHERE state <> 'succeeded' GROUP BY 1", SOURCE)
            )
            if not left:
                return
            time.sleep(0.2)
    sys.exit(f"The papers were not read: {left}")


def check_area(area, files, out, only):
    database, own = f"{SOURCE}_{area}", files.with_name(area)
    admin(f"DROP DATABASE IF EXISTS {database} WITH (FORCE)")
    admin(f"CREATE DATABASE {database} TEMPLATE {SOURCE}")
    shutil.copytree(files, own)
    try:
        with Stand(database, own, out / f"{area}-site.log") as stand:
            command = [
                sys.executable,
                "-m",
                "tests.browser",
                area,
                "--url",
                stand.url,
                "--out",
                str(out),
                "--only",
                only,
            ]
            done = subprocess.run(command, cwd=ROOT, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    finally:
        admin(f"DROP DATABASE IF EXISTS {database} WITH (FORCE)")
    (out / f"{area}.log").write_text(done.stdout)
    print(done.stdout, end="", flush=True)
    return done.returncode


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("area", nargs="*", metavar="area", help=", ".join(AREAS))
    parser.add_argument("--only", default="", metavar="word")
    parser.add_argument("--url", help="a site that is running already, on this computer")
    parser.add_argument("--team", default="33333333-3333-4333-8333-333333333333")
    parser.add_argument("--out", type=Path, default=Path(tempfile.gettempdir()) / "blacklodge-browser")
    options = parser.parse_args()
    areas = options.area or AREAS
    if unknown := set(areas) - set(AREAS):
        parser.error(f"no area {', '.join(sorted(unknown))}. There are: {', '.join(AREAS)}")
    options.out.mkdir(parents=True, exist_ok=True)
    if options.url:
        from tests.browser import frame

        for area in areas:
            importlib.import_module("tests.browser." + area)
        sys.exit(bool(sum(frame.run(area, options.url, options.team, options.out, options.only) for area in areas)))
    if missing := [name for name in VARIABLES if not os.environ.get(name)]:
        parser.error(f"set {', '.join(missing)}, or run: make test-browser")
    with tempfile.TemporaryDirectory(prefix="blacklodge-browser-") as folder:
        files = Path(folder) / "source"
        prepare(files, options.out)
        try:
            with ThreadPoolExecutor(2) as pool:
                failed = [
                    area
                    for area, code in zip(
                        areas,
                        pool.map(lambda area: check_area(area, files, options.out, options.only), areas),
                        strict=True,
                    )
                    if code
                ]
        finally:
            admin(f"DROP DATABASE IF EXISTS {SOURCE} WITH (FORCE)")
    print(f"Failed: {', '.join(failed)}. Pictures and logs: {options.out}" if failed else "Everything works.")
    sys.exit(bool(failed))


if __name__ == "__main__":
    main()
