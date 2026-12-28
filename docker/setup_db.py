"""Prepare the database: roles, tables, rights. Safe to run again, every start of the containers does it.

The owner of the tables, the API and the worker are three different roles. The API refuses to start under a role that
could pass by the rules that keep teams apart."""

import os
import subprocess
import sys
from pathlib import Path

import psycopg
from psycopg import sql
from sqlalchemy.engine import URL

ROOT = Path(__file__).resolve().parent.parent
HOST = os.environ.get("BLACKLODGE_DB_HOST", "db")
NAME = "blacklodge"
PASSWORDS = {role: os.environ[f"BLACKLODGE_DB_{role.upper()}_PASSWORD"] for role in ("owner", "api", "worker")}


def connect(user, password):
    return psycopg.connect(host=HOST, dbname=NAME, user=user, password=password, autocommit=True)


def main():
    with connect("postgres", os.environ["POSTGRES_PASSWORD"]) as db:
        # `make up` in the middle of a restore would let visitors in before anybody has looked at the people of the copy.
        half = db.execute(
            "SELECT 1 FROM pg_database WHERE datname IN ('blacklodge_before', 'blacklodge_restored')"
        ).fetchone()
        if half and not os.environ.get("BLACKLODGE_RESTORE"):
            sys.exit("A restore is not finished, so the site stays closed: sh docker/restore.sh --open or --back")
        for role, password in PASSWORDS.items():
            name = sql.Identifier(f"blacklodge_{role}")
            if not db.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (f"blacklodge_{role}",)).fetchone():
                db.execute(sql.SQL("CREATE ROLE {} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS").format(name))
            db.execute(sql.SQL("ALTER ROLE {} PASSWORD {}").format(name, sql.Literal(password)))
        db.execute(sql.SQL("ALTER DATABASE {} OWNER TO blacklodge_owner").format(sql.Identifier(NAME)))
        db.execute("CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public")
    target = URL.create("postgresql+psycopg", "blacklodge_owner", PASSWORDS["owner"], HOST, database=NAME)
    subprocess.run(
        [sys.executable, "-m", "alembic", "-c", "nextstack/alembic.ini", "upgrade", "head"],
        cwd=ROOT,
        check=True,
        env={**os.environ, "BLACKLODGE_MIGRATION_URL": target.render_as_string(hide_password=False)},
    )
    with connect("blacklodge_owner", PASSWORDS["owner"]) as db:
        for script in ("nextstack/db_access.sql", "nextstack/worker_access.sql"):
            db.execute((ROOT / script).read_text())
    print("The database is ready")


if __name__ == "__main__":
    main()
