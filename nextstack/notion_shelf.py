"""Copies of Notion pages on disk, so that after a restart nobody waits for Notion. They lie with the files of the team
and are deleted together with it."""

import hashlib
import json
import logging
import os
import tempfile
from pathlib import Path

log = logging.getLogger(__name__)
FORM = 1  # raise it when the shape of the saved data changes


def fingerprint(mark):
    """A copy read through another connection may hold what this one may not see. The mark may be a token, so it is not written down."""
    return hashlib.sha256(mark.encode()).hexdigest()


def place(team, name):
    root = os.environ.get("BLACKLODGE_FILE_ROOT")
    folder = Path(root) / str(team) / ".notion" if root else None
    return None if folder is None or folder.is_symlink() or folder.parent.is_symlink() else folder / f"{name}.json"


def save(team, name, mark, data):
    path = place(team, name)
    if path is None:
        return
    try:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        descriptor, temporary = tempfile.mkstemp(dir=path.parent)  # only the owner may read it
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as file:
                json.dump({"form": FORM, "token": fingerprint(mark), "data": data}, file, ensure_ascii=False)
            os.replace(temporary, path)
        except BaseException:
            os.unlink(temporary)
            raise
    except OSError:
        log.exception("A copy of a Notion page was not saved")


def load(team, name, mark):
    path = place(team, name)
    try:
        saved = json.loads(path.read_text(encoding="utf-8")) if path else {}
        return saved["data"] if saved.get("form") == FORM and saved.get("token") == fingerprint(mark) else None
    except (OSError, ValueError, AttributeError):
        return None


def drop(team, name):
    path = place(team, name)
    try:
        if path:
            path.unlink(missing_ok=True)
    except OSError:
        log.exception("A copy of a Notion page was not deleted")


def size(team, name):
    path = place(team, name)
    try:
        return path.stat().st_size if path else 0
    except OSError:
        return 0


def keep_only(team, marks):
    """Permissions go, they are checked again. So do the copies that were read through what is closed now."""
    folder, known = place(team, "any"), {fingerprint(mark) for mark in marks}
    for path in folder.parent.glob("*.json") if folder else ():
        try:
            if path.name.startswith("place-") or json.loads(path.read_text(encoding="utf-8")).get("token") not in known:
                path.unlink(missing_ok=True)
        except (OSError, ValueError, AttributeError):
            drop(team, path.stem)
