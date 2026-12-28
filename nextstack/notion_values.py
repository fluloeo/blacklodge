"""Texts and values of Notion as the site shows them: marks and colours, cells of tables, times, numbers, links of files.

A value has a text (it is searched, compared and given to agents as it is) and sometimes a look: what people see in Notion when
that is more than the text, such as 87.4% for 0.874."""

import re
from datetime import datetime
from urllib.parse import unquote, urlsplit

from nextstack import notion_markup as markup
from nextstack.zone import site_zone

MARKS = ("bold", "italic", "strikethrough", "underline", "code")
CURRENCY = {
    "dollar": "$",
    "euro": "€",
    "pound": "£",
    "yen": "¥",
    "yuan": "CN¥",
    "ruble": "₽",
    "rupee": "₹",
    "won": "₩",
    "lira": "₺",
    "real": "R$",
    "shekel": "₪",
    "baht": "฿",
    "vietnamese_dong": "₫",
    "nigerian_naira": "₦",
    "philippine_peso": "₱",
    "bitcoin": "₿",
}


def safe_url(value):
    if not isinstance(value, str):
        return None
    try:
        parts = urlsplit(value)
        if parts.scheme in ("https", "http") and parts.hostname and not parts.username and not parts.password:
            return value
    except ValueError:
        pass
    return None


# ---------- times and numbers ----------


def moment(value):
    """A day stays a day. An hour is written in the zone of the site, without seconds."""
    if not isinstance(value, str) or "T" not in value:
        return value or ""
    try:
        at = datetime.fromisoformat(value)
    except ValueError:
        return value
    return (at.astimezone(site_zone()) if at.tzinfo else at).strftime("%Y-%m-%d %H:%M")


def period(date):
    start, end = moment(date.get("start")), moment(date.get("end"))
    if " " in end and end[:10] == start[:10]:
        end = end[11:]
    # A time with the name of a zone comes without a shift: it is meant there.
    there = date.get("time_zone") if re.search(r"T[0-9:.]+$", date.get("start") or "") else None
    return " → ".join(part for part in (start, end) if part) + (f" ({there})" if there else "")


def figure(value, form):
    """A number in the format of its column. None: as it is."""
    if not form or form == "number" or isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    value = round(value * 100, 6) if form == "percent" else value
    digits = f"{int(value) if float(value).is_integer() else value:,}"
    if form == "percent":
        return digits + "%"
    if form == "number_with_commas":
        return digits
    if sign := CURRENCY.get(form):
        return "-" + sign + digits[1:] if digits.startswith("-") else sign + digits
    return f"{digits} {form.replace('_', ' ')}"


# ---------- text ----------


def rich_text(parts):
    return [span(part) for part in parts or []]


def span(part):
    marks, mention = part.get("annotations") or {}, part.get("mention") or {}
    text = (
        part.get("plain_text")
        or (part.get("text") or {}).get("content")
        or (part.get("equation") or {}).get("expression", "")
    )
    if mention.get("type") == "date":
        text = period(mention.get("date") or {}) or text
    found = {
        "text": text,
        "url": safe_url(markup.whole_address(part.get("href"))),
        "marks": [mark for mark in MARKS if marks.get(mark)] + (["math"] if part.get("type") == "equation" else []),
    }
    if (marks.get("color") or "default") != "default":
        found["color"] = marks["color"]
    if picture := safe_url((mention.get("custom_emoji") or {}).get("url")):
        found["image"] = picture
    return found


def words(value):
    return "".join(part["text"] for part in rich_text(value))


# ---------- cells ----------


def file_name(file):
    """A file that was given by its address has the whole address for a name."""
    name = file.get("name") or ""
    return unquote(urlsplit(name).path.rsplit("/", 1)[-1]) or name if safe_url(name) else name


def result(prop):
    """What a formula or a rollup gives, as a value of an ordinary column."""
    value = prop.get(prop.get("type")) or {}
    kind = {"boolean": "checkbox", "string": "text"}.get(value.get("type"), value.get("type"))
    return {"type": kind, kind: value.get(value.get("type"))}


def cell_text(prop):
    """The value of a table cell as plain text."""
    kind = prop.get("type")
    value = prop.get(kind)
    if value is None:
        return ""
    if kind in ("title", "rich_text"):
        return words(value)
    if kind in ("select", "status", "created_by", "last_edited_by"):
        return value.get("name") or ""
    if kind in ("multi_select", "people", "files"):
        names = [file_name(item) if kind == "files" else item.get("name") for item in value]
        return ", ".join(name for name in names if name)
    if kind == "date":
        return " → ".join(item for item in (value.get("start"), value.get("end")) if item)
    if kind == "checkbox":
        return "✓" if value else ""
    if kind in ("created_time", "last_edited_time", "last_visited_time"):
        return moment(value)
    if kind == "relation":  # Notion gives only the IDs of the rows
        return f"{len(value)} linked" if value else ""
    if kind == "unique_id":
        return (value["prefix"] + "-" if value.get("prefix") else "") + str(value.get("number", ""))
    if kind == "place":
        where = ", ".join(str(value[key]) for key in ("lat", "lon") if value.get(key) is not None)
        return value.get("name") or value.get("address") or where
    if kind == "verification":
        return value.get("state") if value.get("state") in ("verified", "expired") else ""
    if kind in ("formula", "rollup"):
        return cell_text(result(prop))
    if kind == "array":
        return ", ".join(text for text in map(cell_text, value) if text)
    if kind in ("unsupported", "incomplete"):  # Notion counts it only for its own page
        return "only in Notion"
    return str(value) if kind in ("number", "url", "email", "phone_number", "text") else ""


def cell_look(prop, column=None):
    """What people see in Notion when it is more than the text of the cell. None: the text is all."""
    if prop.get("type") in ("formula", "rollup"):
        prop = result(prop)
    kind = prop.get("type")
    value = prop.get(kind)
    if not value and value != 0:
        return None
    if kind == "files":
        links = [
            {
                "text": file_name(file) or "File",
                "url": safe_url((file.get(file.get("type")) or {}).get("url")),
                "marks": [],
            }
            for file in value
        ]
        comma = {"text": ", ", "url": None, "marks": []}
        return [part for link in links for part in (comma, link)][1:]
    text = (
        period(value) if kind == "date" else figure(value, (column or {}).get("format")) if kind == "number" else None
    )
    return [{"text": text, "url": None, "marks": []}] if text and text != cell_text(prop) else None
