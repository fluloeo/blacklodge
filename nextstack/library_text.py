"""Titles, addresses and the markdown of the library: what is compared, cleaned and edited as plain text."""

import re

MAX_MD = 1024 * 1024  # one document, in bytes of UTF-8
UNTITLED_MD = "Untitled note"


class LibError(Exception):
    """A refusal in words for a person, with the HTTP status that goes with it."""

    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def norm_title(t):
    """A title for comparison: letters and digits in lower case. Short titles are not compared."""
    t = re.sub(r"[\W_]+", " ", str(t or "").lower()).strip()
    return t if len(t) >= 16 and len(t.split()) >= 3 else ""


def norm_url(u):
    """An address for comparison: without www, a slash at the end and marks of advertising."""
    u = str(u or "").strip()
    m = re.match(r"(?i)^https?://(?:www\.)?([^/?#]+)([^?#]*)(\?[^#]*)?", u)
    if not m:
        return u.lower()
    q = "&".join(
        x for x in (m.group(3) or "?")[1:].split("&") if x and not x.lower().startswith(("utm_", "ref=", "fbclid="))
    )
    return m.group(1).lower() + (m.group(2).rstrip("/") or "") + ("?" + q if q else "")


def clean_title(t, fallback="Untitled"):
    t = " ".join((t or "").split())[:300]
    return t or fallback


def name_from_file(fname):
    t = re.sub(r"\.pdf$", "", fname or "", flags=re.I)
    t = re.sub(r"[_]+", " ", t).strip()
    return t


def clean_md(text):
    if not isinstance(text, str):
        raise LibError(400, "text: the markdown itself")
    text = text.replace("\r\n", "\n").replace("\r", "\n").lstrip("\ufeff")
    if "\x00" in text:
        raise LibError(415, "That does not look like a text file")
    if len(text.encode("utf-8")) > MAX_MD:
        raise LibError(413, f"A document can be up to {MAX_MD // 1024} KB")
    return text


def md_heading(text):
    """The title in the first heading "# …" outside of code blocks."""
    fence = False
    for line in text.split("\n")[:400]:
        if re.match(r"\s{0,3}(```|~~~)", line):
            fence = not fence
            continue
        m = not fence and re.match(r"\s{0,3}#{1,2}\s+(.+?)\s*#*\s*$", line)
        if m:
            t = re.sub(r"[*_`]+", "", m.group(1)).strip()
            if t:
                return t
    return ""


def md_title_from_file(fname):
    t = re.sub(r"\.(md|markdown|mdown|mkd|txt)$", "", (fname or "").strip(), flags=re.I)
    return re.sub(r"[_]+", " ", t).strip()


def md_edit(text, edits):
    """Exact replacements: every old text occurs exactly once. All of them are made, or none."""
    if not isinstance(edits, list) or not edits:
        raise LibError(400, "edits: a list of {old, new}")
    for i, e in enumerate(edits, 1):
        old, new = (e or {}).get("old"), (e or {}).get("new")
        if not isinstance(old, str) or not isinstance(new, str) or not old:
            raise LibError(400, f"edit {i}: old and new are text, old not empty")
        k = text.count(old)
        if k != 1:
            raise LibError(400, f"edit {i}: the old text occurs {k} times; it must occur exactly once")
        text = text.replace(old, new, 1)
    return text


def md_filename(title):
    t = re.sub(r"[\\/:*?\"<>|\x00-\x1f]+", " ", title or "").strip()
    t = " ".join(t.split())[:120] or "document"
    return t + ".md"
