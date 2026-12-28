"""The text of Notion as simple markup and back: blocks, new blocks and the cells of tables.

A person edits **bold**, *italic*, ~~struck out~~, `code`, [a link](https://...) and $a formula$; a backslash before a sign
makes it an ordinary one. A block that holds something this markup cannot say (a mention, a colour, an underline) is only
read here and is edited in Notion.

Before a change is written, the block or the cell is read from Notion once more and compared with what the person saw when
they began. When it is different there, nothing is written (409) and the person sees the newer text.
"""

import math
import re

TEXT_TYPES = (
    "paragraph",
    "heading_1",
    "heading_2",
    "heading_3",
    "heading_4",
    "bulleted_list_item",
    "numbered_list_item",
    "to_do",
    "toggle",
    "quote",
    "callout",
)
RAW_TYPES = ("code", "equation")  # edited as they are, without markup
NEW_TYPES = (
    "paragraph",
    "heading_1",
    "heading_2",
    "heading_3",
    "heading_4",
    "bulleted_list_item",
    "numbered_list_item",
    "to_do",
    "quote",
)
CELL_TYPES = (
    "title",
    "rich_text",
    "number",
    "url",
    "email",
    "phone_number",
    "checkbox",
    "select",
    "status",
    "multi_select",
    "date",
)
MAX_TEXT = 20000

SPECIAL = "\\*~`$[]"


class EditError(Exception):
    def __init__(self, status, message, extra=None):
        super().__init__(message)
        self.status = status
        self.extra = extra or {}


# ---------- rich text <-> markup ----------


def limited(value, limit=MAX_TEXT):
    value = "" if value is None else str(value)
    if len(value) > limit:
        raise EditError(413, f"Too long for Notion (maximum {limit} characters). Split the text.")
    return value


def _esc(t):
    return "".join("\\" + ch if ch in SPECIAL else ch for ch in t)


def whole_address(url):
    """Notion names its own pages without the site: /0123…. An address that is written has to be a whole one."""
    return "https://www.notion.so" + url if url and url.startswith("/") else url


def _href(p):
    return whole_address(p.get("href") or ((p.get("text") or {}).get("link") or {}).get("url"))


def rt_ok(parts):
    """Whether the markup can say all of this text."""
    for p in parts or []:
        a = p.get("annotations") or {}
        if p.get("type") not in ("text", "equation"):
            return False  # mentions of people, pages and dates
        if a.get("underline") or (a.get("color") or "default") != "default":
            return False
        if p.get("type") == "equation" and ("$" in (p.get("equation") or {}).get("expression", "") or _href(p)):
            return False
        if (link := _href(p)) and not _ADDRESS.fullmatch(link):
            return False
        if a.get("code") and "`" in p.get("plain_text", ""):
            return False
    return True


SIGNS = {"bold": "**", "italic": "*", "strikethrough": "~~"}


def rt_md(parts):
    """Only what changes between two parts gets a sign: *see **this** now*. Signs around every part would run together."""
    out, on, link = [], [], None

    def turn(marks):
        opened = [mark for mark in SIGNS if mark in marks and mark not in on]
        out.extend(SIGNS[mark] for mark in [mark for mark in reversed(on) if mark not in marks] + opened)
        on[:] = [mark for mark in on if mark in marks] + opened

    def lead(address):
        """A link has its own signs inside the brackets."""
        nonlocal link
        if address != link:
            turn(())
            if link:
                out.append(f"]({link})" if _PLAIN.fullmatch(link) else f"](<{link}>)")
            if address:
                out.append("[")
            link = address

    for p in parts or []:
        if p.get("type") == "equation":
            lead(None)
            out.append("$" + (p.get("equation") or {}).get("expression", p.get("plain_text", "")) + "$")
        elif text := p.get("plain_text", ""):
            a = p.get("annotations") or {}
            lead(_href(p) if p.get("type") == "text" else None)
            turn([mark for mark in SIGNS if a.get(mark)])
            out.append("`" + text + "`" if a.get("code") else _esc(text))
    lead(None)
    turn(())
    return "".join(out)


# A bracket belongs to an address when its pair is inside. Any other address stands in <…>, as in Markdown.
_SIMPLE = r"(?:https?://|mailto:)(?:[^()<>\s]|\([^()<>\s]*\))+"
_PLAIN, _ADDRESS = re.compile(_SIMPLE, re.I), re.compile(r"(?:https?://|mailto:)[^<>\n]+", re.I)
_LINK = re.compile(
    r"((?:\\.|`[^`]*`|[^\]\\])*)\]\((?:(" + _SIMPLE + r")|<((?:https?://|mailto:)[^<>\n]+)>)\)", re.I | re.S
)


def md_rt(s):
    """Markup -> rich text of Notion. Neighbours that look the same are joined."""
    s = limited(s)
    segs = []

    def add(text, ann, link=None, eq=False):
        if not text:
            return
        key = (frozenset(ann), link, eq)
        if segs and segs[-1][0] == key and not eq:
            segs[-1][1].append(text)
        else:
            segs.append((key, [text]))

    def run(src, link):
        ann, i, buf = set(), 0, []

        def flush():
            if buf:
                add("".join(buf), set(ann), link)
                buf.clear()

        while i < len(src):
            ch = src[i]
            if ch == "\\" and i + 1 < len(src):
                buf.append(src[i + 1])
                i += 2
            elif src.startswith("**", i):
                flush()
                ann ^= {"bold"}
                i += 2
            elif src.startswith("~~", i):
                flush()
                ann ^= {"strikethrough"}
                i += 2
            elif ch == "*":
                flush()
                ann ^= {"italic"}
                i += 1
            elif ch == "`" and "`" in src[i + 1 :]:
                flush()
                j = src.index("`", i + 1)
                add(src[i + 1 : j], ann | {"code"}, link)
                i = j + 1
            elif ch == "$" and "$" in src[i + 1 :] and src[i + 1 : src.index("$", i + 1)].strip():
                flush()
                j = src.index("$", i + 1)
                add(src[i + 1 : j], set(), link, eq=True)
                i = j + 1
            elif ch == "[" and link is None and _LINK.match(src, i + 1):
                flush()
                m = _LINK.match(src, i + 1)
                run(m.group(1), m.group(2) or m.group(3))
                i = m.end()
            else:
                buf.append(ch)
                i += 1
        flush()

    run(s, None)
    out = []
    for (ann, link, eq), parts in segs:
        text = "".join(parts)
        if eq:
            out.append({"type": "equation", "equation": {"expression": limited(text, 1000)}})
            continue
        for k in range(0, len(text), 2000):
            o = {"type": "text", "text": {"content": text[k : k + 2000]}}
            if link:
                o["text"]["link"] = {"url": link}
            if ann:
                o["annotations"] = {a: True for a in ann}
            out.append(o)
    if len(out) > 100:
        raise EditError(400, "Too much formatting in one block: split it in two")
    return out


def raw_text(parts):
    return "".join(p.get("plain_text", "") for p in parts or [])


def raw_ok(parts):
    return all(
        p.get("type") == "text"
        and not _href(p)
        and not any(v for k, v in (p.get("annotations") or {}).items() if k != "color")
        for p in parts or []
    )


# ---------- blocks ----------


def block_md(b):
    """(markup, whether it can be edited) for a block of the Notion API."""
    t = b.get("type")
    v = b.get(t) or {}
    if t in TEXT_TYPES:
        parts = v.get("rich_text")
        return (rt_md(parts), True) if rt_ok(parts) else (None, False)
    if t == "code":
        parts = v.get("rich_text")
        return (raw_text(parts), True) if raw_ok(parts) else (None, False)
    if t == "equation":
        return v.get("expression", ""), True
    return None, False


def block_patch(t, md, checked=None):
    if t in TEXT_TYPES:
        body = {t: {"rich_text": md_rt(md)}}
        if t == "to_do" and checked is not None:
            body[t]["checked"] = bool(checked)
        return body
    if t == "code":
        s = limited(md)
        return {
            "code": {
                "rich_text": [{"type": "text", "text": {"content": s[k : k + 2000]}} for k in range(0, len(s), 2000)][
                    :100
                ]
            }
        }
    if t == "equation":
        return {"equation": {"expression": limited(md, 1000)}}
    raise EditError(400, "This kind of block is edited in Notion")


def new_block(kind, md):
    kind = kind if kind in NEW_TYPES else "paragraph"
    body = {"rich_text": md_rt(md)}
    if kind == "to_do":
        body["checked"] = False
    return {"type": kind, kind: body}


# ---------- cells of tables ----------


def cell_md(prop, cell):
    """What a person edits in a cell: markup for a text, otherwise the plain text that cell() gives. None: only in Notion."""
    t = prop.get("type")
    if t not in CELL_TYPES:
        return None
    if t in ("title", "rich_text"):
        parts = prop.get(t)
        return rt_md(parts) if rt_ok(parts) else None
    if t == "date" and (prop.get("date") or {}).get("time_zone"):
        return None
    return cell(prop)["t"]


def cell_value(t, v):
    s = str(v if v is not None else "").strip()
    if t in ("title", "rich_text"):
        return md_rt(v or "")
    if t == "checkbox":
        return s.casefold() in ("1", "true", "yes", "да", "✓", "x", "on")
    if not s:
        return {"multi_select": []}.get(t)
    if t == "number":
        try:
            n = float(s.replace(",", ".").replace(" ", ""))
        except ValueError:
            raise EditError(400, "Not a number") from None
        if not math.isfinite(n):
            raise EditError(400, "Not a number")
        return int(n) if n.is_integer() else n
    if t in ("select", "status"):
        return {"name": limited(s, 100)}
    if t == "multi_select":
        options = [{"name": limited(x.strip(), 100)} for x in s.split(",") if x.strip()]
        if len(options) > 100:
            raise EditError(413, "Select at most 100 options")
        return options
    if t == "date":
        m = re.split(r"\s*(?:→|/|–|—)\s*", s, maxsplit=1)
        a, b = m[0], (m[1] if len(m) > 1 else "")
        for d in (a, b):
            if d and not re.fullmatch(r"\d{4}-\d\d-\d\d(T\d\d:\d\d(:\d\d)?(\.\d+)?(Z|[+-]\d\d:\d\d)?)?", d):
                raise EditError(400, "Dates look like 2026-12-19, a range like 2026-12-19 → 2026-12-24")
        return {"start": a, **({"end": b} if b else {})}
    if t in ("url", "email", "phone_number"):
        return limited(s, 2000)
    raise EditError(400, "This column is edited in Notion")
