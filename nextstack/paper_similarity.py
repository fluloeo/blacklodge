"""What of an article goes to the graph: its abstract, one vector for each article."""

import re
import unicodedata

PIPELINE = "minilm-l6-int8-abstract-1"
MODEL = "all-MiniLM-L6-v2"  # its name for people
DIMENSIONS = 384
MAX_CHARACTERS = 4000
# The scale belongs to the model. With another one, choose the limit again.
MIN_SIMILARITY = 0.53

START = re.compile(r"^[ \t]*(?:a\s?bstract|аннотация)\b[ \t]*[.:—–-]*[ \t]*", re.IGNORECASE | re.MULTILINE)
END = re.compile(
    r"^[ \t]*(?:(?:\d{1,2}|I)?[ \t]*\.?[ \t]*(?:i[ \t]?ntroduction|введение)\b"
    r"|(?:key\s?words|index terms|ccs concepts|ключевые слова)\b"
    # What may follow the abstract instead: a picture or the notes of the first page.
    r"|(?:figure|fig\.|table|рис\.|таблица)[ \t]*\d+[ \t]*[.:|]|published as a "
    r"|[∗*†‡][ \t]*(?:corresponding|equal|these authors))",
    re.IGNORECASE | re.MULTILINE,
)


def clean(text):
    """One paragraph: ligatures become letters and the words cut at the end of a line become whole."""
    text = "".join(sign for sign in unicodedata.normalize("NFKC", text) if sign == "\n" or sign.isprintable())
    return " ".join(re.sub(r"(?<=[^\W\d_])-[ \t]*\n[ \t]*(?=[^\W\d_A-ZА-Я])", "", text).split())


def without_line_numbers(page):
    """Drafts for review number their lines, and the numbers stick to the words."""
    found = re.findall(r"(?<=\D)\d{3}$", page, re.MULTILINE)
    return re.sub(r"(?<=\D)\d{3}$|^\d{3}(?=\D|$)", "", page, flags=re.MULTILINE) if len(found) > 20 else page


def abstract(pages):
    """Return (section, page, text) or None. Without a heading, for example in slides, take the first words."""
    pages = [without_line_numbers(page) for page in pages]
    for number, page in enumerate(pages[:2], 1):
        start = START.search(page)
        if not start:
            continue
        text = page[start.end() :] + "\n" + "\n".join(pages[number : number + 1])
        end = next((match.start() for match in END.finditer(text) if match.start() >= 200), 2500)
        text = clean(text[:end])[:MAX_CHARACTERS]
        if len(text) >= 200:
            return "Abstract", number, text
    text = clean("\n".join(pages))[:1500]
    return ("Beginning", next(number for number, page in enumerate(pages, 1) if page.strip()), text) if text else None
