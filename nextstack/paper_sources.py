"""Papers from outside: arXiv, and a PDF by a link."""

import hashlib
import http.client
import ipaddress
import os
import re
import socket
import ssl
import tempfile
import threading
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import unquote, urlencode, urlparse

from nextstack.library_text import LibError

MAX_PDF = 100 * 1024 * 1024
UA = "blacklodge-library/1.0"
CHUNK = 256 * 1024

# ---------- arXiv ----------

ARXIV_ID = re.compile(r"(?:arxiv:)?((?:\d{4}\.\d{4,5})|(?:[a-z-]+(?:\.[A-Z]{2})?/\d{7}))(v\d+)?", re.I)
_arxiv_lock = threading.Lock()
_arxiv_last = [0.0]
_search_cache = {}


def arxiv_id_from(text):
    """2604.04500, arXiv:2604.04500v2, https://arxiv.org/abs/2604.04500, .../pdf/2604.04500v1 -> 2604.04500"""
    t = (text or "").strip()
    try:
        u = urlparse(t)
    except ValueError:  # brackets that are not an address
        return None
    if u.scheme in ("http", "https"):
        host = (u.hostname or "").lower()
        if not (
            host == "arxiv.org"
            or host.endswith(".arxiv.org")
            or host == "alphaxiv.org"
            or host.endswith(".alphaxiv.org")
        ):
            return None
        m = re.search(r"/(?:abs|pdf|html|overview)/(.+?)(?:\.pdf)?/?$", u.path)
        t = m.group(1) if m else ""
    m = ARXIV_ID.fullmatch(t)
    return m.group(1) if m else None


def arxiv_api(params):
    """export.arxiv.org asks for no more than one request in three seconds."""
    with _arxiv_lock:
        wait = _arxiv_last[0] + 3.0 - time.time()
        if wait > 0:
            time.sleep(wait)
        try:
            req = urllib.request.Request(
                "https://export.arxiv.org/api/query?" + urlencode(params), headers={"User-Agent": UA}
            )
            with urllib.request.urlopen(req, timeout=25) as r:
                data = r.read(4 * 1024 * 1024)
        except (urllib.error.URLError, OSError, http.client.HTTPException):
            raise LibError(502, "arXiv is not answering, try again in a minute") from None
        finally:
            _arxiv_last[0] = time.time()
    ns = {"a": "http://www.w3.org/2005/Atom"}
    try:
        root = ET.fromstring(data)
    except ET.ParseError:
        raise LibError(502, "arXiv sent something unreadable") from None
    out = []
    for e in root.findall("a:entry", ns):
        raw_id = (e.findtext("a:id", "", ns) or "").rsplit("/abs/", 1)[-1]
        aid = arxiv_id_from(raw_id)
        title = " ".join((e.findtext("a:title", "", ns) or "").split())
        if not aid or not title or title == "Error":
            continue
        out.append(
            {
                "arxiv_id": aid,
                "title": title,
                "authors": ", ".join(
                    " ".join((a.findtext("a:name", "", ns) or "").split()) for a in e.findall("a:author", ns)
                ),
                "year": int((e.findtext("a:published", "", ns) or "0000")[:4] or 0) or None,
                "abstract": " ".join((e.findtext("a:summary", "", ns) or "").split()),
            }
        )
    return out


# arXiv does not index these words: a request that needs one of them finds nothing.
ARXIV_SKIPS = set(
    "a an and are as at be but by for if in into is it no not of on or such that the their then there these "
    "they this to was will with".split()
)


def arxiv_words(q):
    words = [w for w in re.findall(r"[\w\-]+", q) if len(w) > 1]
    return ([w for w in words if w.lower() not in ARXIV_SKIPS] or words)[:12]


def arxiv_search(q):
    q = " ".join((q or "").split())[:200]
    if not q:
        return []
    aid = arxiv_id_from(q)
    key = ("id:" + aid) if aid else q.lower()
    hit = _search_cache.get(key)
    if hit and time.time() - hit[0] < 600:
        return hit[1]
    if aid:
        res = arxiv_api({"id_list": aid, "max_results": 1})
    else:
        words = arxiv_words(q)
        if not words:
            return []
        res = arxiv_api(
            {
                "search_query": " AND ".join("all:" + w for w in words),
                "start": 0,
                "max_results": 15,
                "sortBy": "relevance",
            }
        )
    if len(_search_cache) > 200:
        _search_cache.clear()
    _search_cache[key] = (time.time(), res)
    return res


# ---------- downloads that cannot reach the private network ----------


def check_public_host(url):
    try:
        u = urlparse(url)
        port = u.port
    except ValueError:
        raise LibError(400, "This is not a web address") from None
    if u.scheme not in ("http", "https") or not u.hostname:
        raise LibError(400, "Only http and https links")
    if port not in (None, 80, 443):
        raise LibError(400, "This link uses an unusual port")
    try:
        infos = socket.getaddrinfo(u.hostname, port or (443 if u.scheme == "https" else 80), proto=socket.IPPROTO_TCP)
    except (socket.gaierror, UnicodeError):  # UnicodeError: a name that no site can have
        raise LibError(400, "This site does not exist") from None
    for info in infos:
        if not ipaddress.ip_address(info[4][0].split("%")[0]).is_global:
            raise LibError(400, "This link points inside a private network")


class SafeRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        check_public_host(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def public_peer(sock):
    """A name can be pointed inside after the check, so the address of the connection itself is looked at too, before the request."""
    if not ipaddress.ip_address(sock.getpeername()[0].split("%")[0]).is_global:
        sock.close()
        raise LibError(400, "This link points inside a private network")


class PublicHTTP(http.client.HTTPConnection):
    def connect(self):
        super().connect()
        public_peer(self.sock)


class PublicHTTPS(http.client.HTTPSConnection):
    def connect(self):
        super().connect()
        public_peer(self.sock)


class PublicHTTPHandler(urllib.request.HTTPHandler):
    def http_open(self, req):
        return self.do_open(PublicHTTP, req)


class PublicHTTPSHandler(urllib.request.HTTPSHandler):
    def https_open(self, req):
        return self.do_open(PublicHTTPS, req)


_opener = urllib.request.build_opener(
    urllib.request.ProxyHandler({}), PublicHTTPHandler(), PublicHTTPSHandler(), SafeRedirect()
)


def save_stream(read, folder: Path, promised=None):
    """Write a PDF into the folder piece by piece, so that its size does not matter for the memory.
    Its name is the SHA-256 of its content. promised: the size that the site has named. Returns the name and the size."""
    digest, size = hashlib.sha256(), 0
    fd, part = tempfile.mkstemp(dir=folder, suffix=".part")
    try:
        with os.fdopen(fd, "wb") as f:
            while chunk := read(CHUNK):
                if not size and b"%PDF-" not in chunk[:1024]:
                    raise LibError(415, "This is not a PDF")
                size += len(chunk)
                if size > MAX_PDF:
                    raise LibError(413, f"The PDF is larger than {MAX_PDF // 1024 // 1024} MB")
                digest.update(chunk)
                f.write(chunk)
        if not size:
            raise LibError(400, "The file is empty")
        if promised is not None and size != promised:  # the connection was lost: a part of a PDF still opens as a PDF
            raise LibError(502, "The site did not send the whole file. Try again in a moment")
        name = digest.hexdigest() + ".pdf"
        os.chmod(part, 0o640)
        os.replace(part, folder / name)
        return name, size
    except BaseException:
        Path(part).unlink(missing_ok=True)
        raise


def download_pdf(url, folder: Path):
    """Returns the name of the file in the folder, its size and the name that the site gives it."""
    check_public_host(url)
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/pdf,*/*;q=0.5"})
    try:
        with _opener.open(req, timeout=40) as r:
            if r.status != 200:  # 206 is a part of the file, and the beginning of a PDF still opens as a PDF
                raise LibError(502, f"The site answered {r.status} instead of the whole file")
            n = r.headers.get("Content-Length") or ""
            promised = int(n) if re.fullmatch(r"[0-9]{1,18}", n) else None
            if part := re.fullmatch(r"bytes [0-9]+-[0-9]+/([0-9]{1,18})", r.headers.get("Content-Range") or ""):
                promised = int(part[1])
            if promised is not None and promised > MAX_PDF:
                raise LibError(413, f"The PDF is larger than {MAX_PDF // 1024 // 1024} MB")
            ctype = (r.headers.get("Content-Type") or "").lower()
            if "html" in ctype:
                raise LibError(415, "This link opens a web page, not a PDF. Copy the link of the PDF itself")
            disp = r.headers.get("Content-Disposition") or ""
            m = re.search(r'filename\*?=(?:UTF-8\'\')?"?([^";]+)', disp)
            fname = unquote(m.group(1)) if m else unquote(urlparse(r.url).path.rsplit("/", 1)[-1])
            name, size = save_stream(r.read, folder, promised)
            return name, size, fname
    except urllib.error.HTTPError as e:
        raise LibError(502, f"The site answered {e.code}") from None
    except (urllib.error.URLError, TimeoutError, ConnectionError, ssl.SSLError):
        raise LibError(502, "Could not reach the site") from None
    except http.client.HTTPException:  # cut off in the middle, or not an answer of a site at all
        raise LibError(502, "The site did not send the whole file. Try again in a moment") from None


def pdf_title(path: Path):
    """The title from the Info dictionary at the start of a PDF, when it is there as plain text."""
    try:
        with open(path, "rb") as f:
            head = f.read(64 * 1024)
    except OSError:
        return ""
    m = re.search(rb"/Title\s*\(((?:[^()\\]|\\.){3,300})\)", head)
    if not m:
        return ""
    raw = m.group(1)
    if raw.startswith(b"\xfe\xff"):
        try:
            return raw[2:].decode("utf-16-be").strip()
        except UnicodeDecodeError:
            return ""
    t = re.sub(rb"\\(.)", rb"\1", raw).decode("latin-1").strip()
    return t if re.search(r"[A-Za-z]{3}", t) else ""
