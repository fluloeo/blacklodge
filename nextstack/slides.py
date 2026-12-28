"""Editing a presentation without sending all of it: every slide is a <script data-slide="id">, shared code is a
<script data-part="id">."""

import re

from nextstack.library_text import LibError


def clean_viz_title(t):
    return " ".join(str(t or "").split())[:120] or "Method"


BLOCK_RE = re.compile(r'<script\b([^>]*?)\bdata-(slide|part)\s*=\s*"([^"]*)"([^>]*)>(.*?)</script\s*>', re.S | re.I)
SLIDE_ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,39}")


def viz_blocks(html):
    out = []
    for m in BLOCK_RE.finditer(html):
        body = m.group(5)
        t = re.search(r"""\btitle\s*:\s*(?:String\.raw)?(['"`])((?:\\.|(?!\1).)*)\1""", body, re.S)
        out.append(
            {
                "kind": m.group(2).lower(),
                "id": m.group(3),
                "title": t.group(2) if t else "",
                "start": m.start(),
                "end": m.end(),
                "body_start": m.start(5),
                "body_end": m.end(5),
                "chars": len(body),
            }
        )
    return out


def viz_outline(html):
    b = viz_blocks(html)
    return {
        "format": "slides" if any(x["kind"] == "slide" for x in b) else "free",
        "player": "/static/viz.js" in html,
        "slides": [{"id": x["id"], "title": x["title"], "chars": x["chars"]} for x in b if x["kind"] == "slide"],
        "parts": [{"id": x["id"], "chars": x["chars"]} for x in b if x["kind"] == "part"],
    }


def _block(html, bid, kind=None):
    for x in viz_blocks(html):
        if x["id"] == bid and (kind is None or x["kind"] == kind):
            return x
    return None


def _clean_code(code):
    code = str(code or "").strip("\n")
    if not code.strip():
        raise LibError(400, "The code is empty")
    m = re.fullmatch(r"\s*<script\b[^>]*>(.*)</script\s*>\s*", code, re.S | re.I)
    if m:  # it came together with its tag
        code = m.group(1).strip("\n")
    if re.search(r"</script", code, re.I):
        raise LibError(400, "The code cannot contain </script>; write <\\/script> inside strings")
    return code


def viz_slide_put(html, sid, code, after=None, before=None, kind="slide"):
    """Replace a slide or a part as a whole, or add a new one: after another, before it, or at the end."""
    if not SLIDE_ID.fullmatch(sid or ""):
        raise LibError(400, "The id: lowercase latin letters, digits, - and _, up to 40 characters")
    code = _clean_code(code)
    cur = _block(html, sid)
    if cur:
        if cur["kind"] != kind:
            raise LibError(400, f"'{sid}' is a {cur['kind']}, not a {kind}")
        if after or before:
            raise LibError(400, f"'{sid}' already exists: to move it use library_viz_slide_move")
        return html[: cur["body_start"]] + "\n" + code + "\n" + html[cur["body_end"] :], "replaced"
    blocks = viz_blocks(html)
    tag = f'<script data-{kind}="{sid}">\n{code}\n</script>'
    if after or before:
        ref = _block(html, after or before)
        if not ref:
            raise LibError(404, f"No slide or part '{after or before}'")
        at = ref["end"] if after else ref["start"]
    else:
        same = [x for x in blocks if x["kind"] == kind] or blocks
        if same:
            at = same[-1]["end"]
        elif kind == "part" and re.search(r"<body\b[^>]*>", html, re.I):
            at = re.search(r"<body\b[^>]*>", html, re.I).end()
        elif re.search(r"</body\s*>", html, re.I):
            at = re.search(r"</body\s*>", html, re.I).start()
        else:
            at = len(html)
    lead = "" if html[:at].endswith("\n\n") else "\n\n" if not html[:at].endswith("\n") else "\n"
    return html[:at] + lead + tag + "\n" + html[at:], "added"


def viz_slide_delete(html, sid):
    cur = _block(html, sid)
    if not cur:
        raise LibError(404, f"No slide or part '{sid}'")
    a, b = cur["start"], cur["end"]
    while a > 0 and html[a - 1] in " \t":
        a -= 1
    if html[b : b + 1] == "\n":
        b += 1
    if html[a - 1 : a] == "\n" and html[a - 2 : a] == "\n\n":
        a -= 1
    return html[:a] + html[b:]


def viz_slide_move(html, sid, after=None, before=None):
    if bool(after) == bool(before):
        raise LibError(400, "Give either after or before (a slide id, or '^' for the very start)")
    cur = _block(html, sid)
    if not cur:
        raise LibError(404, f"No slide or part '{sid}'")
    if (after or before) == sid:
        return html
    piece = html[cur["start"] : cur["end"]]
    rest = viz_slide_delete(html, sid)
    if before == "^" or after == "^":
        first = [x for x in viz_blocks(rest) if x["kind"] == cur["kind"]]
        if not first:
            raise LibError(400, "Nothing to put it before")
        at = first[0]["start"]
        return rest[:at] + piece + "\n\n" + rest[at:]
    ref = _block(rest, after or before)
    if not ref:
        raise LibError(404, f"No slide or part '{after or before}'")
    if after:
        return rest[: ref["end"]] + "\n\n" + piece + rest[ref["end"] :]
    return rest[: ref["start"]] + piece + "\n\n" + rest[ref["start"] :]


def viz_edit(html, edits, scope=None):
    """Exact replacements: every old text occurs exactly once in the slide of scope, or in the whole file."""
    if not edits:
        raise LibError(400, "No edits")
    if scope:
        b = _block(html, scope)
        if not b:
            raise LibError(404, f"No slide or part '{scope}'")
        head, part, tail = html[: b["body_start"]], html[b["body_start"] : b["body_end"]], html[b["body_end"] :]
    else:
        head, part, tail = "", html, ""
    for i, e in enumerate(edits, 1):
        old, new = str(e.get("old", "")), str(e.get("new", ""))
        if not old:
            raise LibError(400, f"Edit {i}: old is empty")
        k = part.count(old)
        if k != 1:
            where = f"slide '{scope}'" if scope else "the file"
            raise LibError(
                400,
                f"Edit {i}: the old text occurs {k} times in {where}"
                + ("" if k else " (check spaces and line breaks; read it again)")
                + ("; add surrounding text to make it unique" if k > 1 else ""),
            )
        part = part.replace(old, new, 1)
    if scope and re.search(r"</script", part, re.I):
        raise LibError(400, "A slide cannot contain </script>; write <\\/script> inside strings")
    return head + part + tail
