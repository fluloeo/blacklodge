"""What the backup and the restore do with the files and the sign-in. They run it inside a container of the site.

    check    a copy is whole: reads the rows of library_files, the line "== files" and the archive of files
    sign-in  the database of the sign-in is whole: reads it
    empty    nobody has used this site yet
    stage    unpack a copy next to the present data and check it: reads the same as check
    stage-sign-in
    passkeys the passkeys in the database of the sign-in, for people to read
    drop-passkeys   from the unpacked copy
    switch   the unpacked copy takes the place of the present data, which is kept
    unfinished      yes: a switch that was neither undone nor confirmed
    left     what lies where, for people to read
    back     undo everything since stage
    done     the copy stays, what was kept is deleted

For docker/people.sh, in the container of the sign-in:

    people   the teams from the database (JSON on stdin) together with the accounts and passkeys, for people to read
    block, unblock  an account, as in the administrator panel

Files are kept under the hash of their content, so a damaged one is seen too. Only the files that the database names are unpacked:
half of an upload stays out, and copies of Notion pages are read again. Everybody signs in again: a session that was closed after
the copy was made must not come back."""

import hashlib
import json
import os
import shutil
import sqlite3
import sys
import tarfile
import tempfile
import time
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath

DATA = Path(os.environ.get("BLACKLODGE_DATA", "/data"))
NEW, OLD = DATA / ".restored", DATA / ".before"
PARTS = ("files", "auth")
SESSIONS = ("sessions", "workspace_sessions")
SIGN_IN = {"accounts", "passkeys", *SESSIONS}


def listed(source):
    """The files that the database names, from pg_restore --data-only --table=library_files."""
    wanted, columns, state = {}, [], "before"
    for line in iter(source.readline, b"== files\n"):
        line = line.decode()
        if not line:
            break
        line = line.rstrip("\n")
        if state == "before" and line.startswith("COPY ") and "library_files (" in line:
            columns = [name.strip() for name in line[line.index("(") + 1 : line.index(")")].split(",")]
            if not {"workspace_id", "name", "size"} <= set(columns):
                sys.exit("The list of files has other columns than expected")
            state = "rows"
        elif state == "rows" and line == "\\.":
            state = "whole"
        elif state == "rows":
            row = dict(zip(columns, line.split("\t"), strict=True))
            wanted[f"files/{row['workspace_id']}/{row['name']}"] = int(row["size"])
    else:
        if state == "whole":
            return wanted
    sys.exit("The list of files is missing or cut off")


def files(source, to=None):
    """Compare the archive with the list. to: a folder where it is unpacked."""
    wanted, seen = listed(source), set()
    count = len(wanted)
    with tarfile.open(fileobj=source, mode="r|") as archive:
        for item in archive:
            if not item.isfile():
                continue
            path = PurePosixPath(item.name)
            if path.is_absolute() or ".." in path.parts or path.parts[0] != "files":
                sys.exit(f"A strange name in the archive: {item.name}")
            if path in seen:
                sys.exit(f"Twice in the archive: {item.name}")
            seen.add(path)
            size = wanted.get(str(path))
            if size is None:
                continue
            digest, content, copy = hashlib.sha256(), archive.extractfile(item), None
            if to:
                (to / path).parent.mkdir(parents=True, exist_ok=True)
                copy = open(to / path, "wb")
            while piece := content.read(1 << 20):
                digest.update(piece)
                if copy:
                    copy.write(piece)
            if copy:
                copy.close()
            if item.size == size and path.stem == digest.hexdigest():
                del wanted[str(path)]
    if wanted:
        sys.exit("Missing or damaged files:\n" + "\n".join(sorted(wanted)[:20]))
    print(f"Every file is here: {count}")


def sign_in(path):
    try:
        with closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True)) as db:
            whole = db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            tables = {name for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    except sqlite3.DatabaseError:
        whole, tables = False, set()
    if not whole or not SIGN_IN <= tables:
        sys.exit("The database of the sign-in is damaged or is something else")


def passkeys(path):
    """One line for each. The one that opens the administrator panel is named."""
    admin = (os.environ.get("ADMIN_PASSKEY_ID") or os.environ.get("BLACKLODGE_ACCOUNTS_ADMIN_PASSKEY_ID") or "").strip()
    with closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True)) as db:
        for key, name, label, at in db.execute("SELECT id, name, label, created_at FROM passkeys ORDER BY name, 4"):
            added = datetime.fromtimestamp(at / 1000, UTC).strftime("%Y-%m-%d")
            print(f"  {name} · {label} · added {added}" + (" · opens the administrator panel" if key == admin else ""))


def people(site):
    """Everybody who can come in, and where to. A blocked person is named as such everywhere."""
    file = DATA / "auth/auth.db"
    with closing(sqlite3.connect(f"file:{file}?mode=ro", uri=True)) as db:
        names = dict(db.execute("SELECT user_id, name FROM accounts ORDER BY name"))
        blocked = {person for (person,) in db.execute("SELECT user_id FROM accounts WHERE blocked_at IS NOT NULL")}
        keys = db.execute("SELECT count(*) FROM passkeys").fetchone()[0]
    blocked |= set(site["blocked"])
    alone = [person for person in names if person not in blocked]
    if not site["teams"] and not names:
        print("Nobody has signed in yet, and there are no teams")
    for team in site["teams"]:
        print(f"{team['name']} · {team['id']}" + (" · CLOSED" if team["closed"] else ""))
        for person, name, role in team["people"]:
            print(
                f"  {role:8}{name or names.get(person) or '?'} · {person}" + (" · BLOCKED" if person in blocked else "")
            )
            alone = [other for other in alone if other != person]
    for title, group in (("Accounts without a team", alone), ("Blocked accounts", sorted(blocked))):
        if group:
            print(title)
            for person in group:
                print(f"  {names.get(person, '?')} · {person}")
    if keys:
        print("Passkeys")
        passkeys(file)


def block(person, now):
    """now: None lets the account in again."""
    with closing(sqlite3.connect(DATA / "auth/auth.db", timeout=10)) as db, db:
        db.execute(
            "INSERT INTO accounts (user_id, name, blocked_at) VALUES (?, ?, ?) "
            "ON CONFLICT(user_id) DO UPDATE SET blocked_at = excluded.blocked_at",
            (person, person, now),
        )
        if now:
            for table in SESSIONS:
                db.execute(f"DELETE FROM {table} WHERE user_id = ?", (person,))


def clear(*tables):
    with closing(sqlite3.connect(NEW / "auth/auth.db")) as db, db:
        for table in tables:
            db.execute(f"DELETE FROM {table}")


def empty():
    people = []
    if (DATA / "auth/auth.db").exists():
        with closing(sqlite3.connect(DATA / "auth/auth.db")) as db:
            there = {name for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
            people = [
                name for name in sorted(SIGN_IN & there) if db.execute(f"SELECT 1 FROM {name} LIMIT 1").fetchone()
            ]
    if people or any(path.is_file() for path in (DATA / "files").rglob("*")):
        sys.exit("People have used this site already: it has " + ("accounts" if people else "files"))


def back():
    for part in PARTS:
        if (OLD / part).exists():
            shutil.rmtree(DATA / part, ignore_errors=True)
            (OLD / part).rename(DATA / part)
    for folder in (NEW, OLD):
        shutil.rmtree(folder, ignore_errors=True)


def switch():
    if not all((NEW / part).is_dir() for part in PARTS):
        sys.exit("The copy is not unpacked")
    OLD.mkdir()
    for part in PARTS:
        (DATA / part).mkdir(exist_ok=True)
        owner = (DATA / part).stat()  # the sign-in and the API are different users
        for path in (NEW / part, *(NEW / part).rglob("*")):
            os.chown(path, owner.st_uid, owner.st_gid)
        (DATA / part).rename(OLD / part)
        (NEW / part).rename(DATA / part)


def done():
    """One rename decides: from then on there is no way back, whatever happens to the deleting."""
    gone = DATA / ".gone"
    shutil.rmtree(gone, ignore_errors=True)
    if OLD.exists():
        OLD.rename(gone)
    for folder in (gone, NEW):
        shutil.rmtree(folder, ignore_errors=True)


def main(what, source, person=""):
    if what == "check":
        files(source)
    elif what in ("sign-in", "passkeys"):
        with tempfile.NamedTemporaryFile(suffix=".db") as copy:
            shutil.copyfileobj(source, copy)
            copy.flush()
            sign_in(copy.name)
            if what == "passkeys":
                passkeys(copy.name)
    elif what == "people":
        people(json.load(source))
    elif what in ("block", "unblock") and person:
        block(person, int(time.time() * 1000) if what == "block" else None)
    elif what == "empty":
        empty()
    elif what == "stage":
        back()  # what a broken attempt has left
        (NEW / "files").mkdir(parents=True, mode=0o700)
        files(source, NEW)
    elif what == "stage-sign-in":
        (NEW / "auth").mkdir(mode=0o700)
        with open(NEW / "auth/auth.db", "wb") as copy:
            shutil.copyfileobj(source, copy)
        sign_in(NEW / "auth/auth.db")
        clear(*SESSIONS)
    elif what == "drop-passkeys":
        clear("passkeys")
    elif what == "switch":
        switch()
    elif what == "unfinished":
        print("yes" if OLD.exists() else "no")
    elif what == "left":
        for folder, title in ((DATA, "in use"), (OLD, "from before"), (NEW, "unpacked copy")):
            there = [part for part in PARTS if (folder / part).exists()]
            print(f"The files {title}: {', '.join(there) or 'none'}")
    elif what == "back":
        back()
    elif what == "done":
        done()
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "", sys.stdin.buffer, *sys.argv[2:3])
