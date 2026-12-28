#!/usr/bin/env python3
"""The sign-in of the site: through Notion, or with a passkey.

It is a small program of its own, and the API never sees its secrets. The API only asks it who is there:
GET /auth/workspace/identity with the cookies of the visitor. What people may open is decided by the API.

There are two kinds of sessions:
  full   for people from the Notion workspace of NOTION_TOKEN. It can add passkeys, and one passkey opens /admin.
         Whoever leaves that workspace loses it.
  guest  for everybody else who signed in through Notion, for example with an invitation to a team.

Settings, all from the environment:
  HOST, PORT          where to listen (127.0.0.1:8080)
  SIGN_IN_DB          the SQLite file with accounts, passkeys and sessions (sign-in.db beside this file)
  PUBLIC_URL          the address of the site, https://example.org. Without it the address of the request is used
  NOTION_TOKEN        a token of the workspace whose people get a full session
  NOTION_CLIENT_ID, NOTION_CLIENT_SECRET
                      the public connection of Notion that people sign in through
  BLACKLODGE_ACCOUNTS_ADMIN_PASSKEY_ID
                      the passkey that opens /admin
  BLACKLODGE_CONTACT       whom to write to when the sign-in is refused: @name in Telegram, an address of a page or an e-mail

  GET  /                          the page of the sign-in; whoever is signed in goes on to /workspace/
  GET  /auth/notion/login         to Notion and back to /auth/notion/callback
  POST /auth/passkey/…            login/options, login, register/options, register, list, delete
  POST /auth/logout
  GET  /auth/workspace/identity   for the API
  GET, POST /auth/admin/accounts  for the API: everybody who has signed in; block, unblock, sign_out
"""

import base64
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import sqlite3
import sys
import threading
import time
import urllib.error
import urllib.request
from contextlib import closing
from html import escape
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlencode, urlparse

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))  # passkey.py lies here, also when Python runs with -I

import passkey as pk  # noqa: E402

HOST = os.environ.get("HOST", "127.0.0.1")
PORT = int(os.environ.get("PORT", "8080"))
DB_PATH = (
    os.environ.get("SIGN_IN_DB") or os.environ.get("CALLS_DB") or str(ROOT / "sign-in.db")
)  # CALLS_DB: its earlier name
PUBLIC_URL = os.environ.get("PUBLIC_URL", "").rstrip("/")
NOTION_TOKEN = os.environ.get("NOTION_TOKEN", "")
NOTION_CLIENT_ID = os.environ.get("NOTION_CLIENT_ID", "")
NOTION_CLIENT_SECRET = os.environ.get("NOTION_CLIENT_SECRET", "")
CONTACT = os.environ.get("BLACKLODGE_CONTACT", "").strip()

NOTION_API = "https://api.notion.com/v1/"
NOTION_VERSION = "2025-09-03"
SESSION_S = 90 * 86400
MEMBER_CACHE_S = 600
MEMBER_GRACE_S = 6 * 3600  # when Notion is silent, open sessions go on for this long; new full sessions are not given

SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (
    user_id       TEXT PRIMARY KEY,     -- ID of the person in Notion
    name          TEXT NOT NULL,
    last_login_at INTEGER,
    blocked_at    INTEGER               -- blocked by the administrator of the site, cannot sign in
);
CREATE TABLE IF NOT EXISTS sessions (   -- full sessions. Here and below: SHA-256 of the cookie, never the cookie itself
    token_hash TEXT PRIMARY KEY,
    user_id    TEXT NOT NULL,
    name       TEXT NOT NULL,
    email      TEXT,
    avatar     TEXT,
    created_at INTEGER NOT NULL,
    expires_at INTEGER NOT NULL,
    checked_at INTEGER NOT NULL,
    passkey_id TEXT                     -- the passkey it was opened with
);
CREATE TABLE IF NOT EXISTS workspace_sessions (  -- guest sessions
    token_hash TEXT PRIMARY KEY,
    user_id    TEXT NOT NULL,
    name       TEXT NOT NULL,
    expires_at INTEGER NOT NULL
);
"""


class ApiError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


class Blocked(Exception):
    """The administrator of the site has blocked this account."""


# ---------- database ----------


def now_ms():
    return int(time.time() * 1000)


def connect():
    c = sqlite3.connect(DB_PATH, timeout=10, isolation_level=None)
    c.row_factory = sqlite3.Row
    return c


def transaction(fn):
    with closing(connect()) as c:
        c.execute("BEGIN IMMEDIATE")
        try:
            result = fn(c)
            c.execute("COMMIT")
            return result
        except Exception:
            c.execute("ROLLBACK")
            raise


def init_db():
    with closing(connect()) as c:
        c.executescript(SCHEMA + pk.SCHEMA)


# ---------- Notion ----------


def login_enabled():
    return bool(NOTION_CLIENT_ID and NOTION_CLIENT_SECRET and NOTION_TOKEN)


def notion_call(path):
    request = urllib.request.Request(
        NOTION_API + path, headers={"Authorization": "Bearer " + NOTION_TOKEN, "Notion-Version": NOTION_VERSION}
    )
    with urllib.request.urlopen(request, timeout=5) as response:
        return json.load(response)


def oauth_exchange(code, redirect_uri):
    """The answer of Notion to the code that the person came back with. It says who they are."""
    client = base64.b64encode(f"{NOTION_CLIENT_ID}:{NOTION_CLIENT_SECRET}".encode()).decode()
    body = {"grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri}
    request = urllib.request.Request(
        NOTION_API + "oauth/token",
        data=json.dumps(body).encode(),
        headers={
            "Authorization": "Basic " + client,
            "Content-Type": "application/json",
            "Notion-Version": NOTION_VERSION,
        },
    )
    with urllib.request.urlopen(request, timeout=15) as response:
        return json.load(response)


_members = {"at": 0.0, "ids": None}
_members_lock = threading.Lock()


def notion_people():
    """IDs of everybody in the Notion workspace of the site."""
    ids, cursor = set(), None
    while True:
        page = notion_call("users?page_size=100" + (f"&start_cursor={cursor}" if cursor else ""))
        ids.update(user["id"] for user in page["results"] if user.get("type") == "person")
        if not page.get("has_more"):
            return ids
        cursor = page["next_cursor"]


def _load_members():
    """Ask Notion for the full list. Call with _members_lock held. Never keep a partial list."""
    try:
        ids = notion_people()
    except Exception as exc:
        # A refusal such as 401 is an answer: the integration lost access, so nobody gets extra time.
        refused = isinstance(exc, urllib.error.HTTPError) and exc.code < 500 and exc.code != 429
        _members.update(retry_at=time.monotonic() + 10, outage=not refused)
        logging.warning("Notion membership lookup unavailable (%s)", type(exc).__name__)
        return None
    _members.update(at=time.monotonic(), ids=ids, retry_at=0, outage=False)
    return ids


def _recheck_members():
    try:
        _load_members()
    finally:
        _members_lock.release()


def workspace_members(grace=False):
    """Who is in the Notion workspace. With grace, an existing session may use the last full list during an outage."""

    def last_known():
        ids = _members["ids"]
        if grace and _members.get("outage") and ids is not None and time.monotonic() - _members["at"] < MEMBER_GRACE_S:
            return ids

    known = last_known()
    if known is not None:
        # Keep checking in the background, so that requests do not wait for Notion to time out.
        if time.monotonic() >= _members.get("retry_at", 0) and _members_lock.acquire(blocking=False):
            threading.Thread(target=_recheck_members, daemon=True).start()
        return known
    # A single refresh for concurrent requests.
    with _members_lock:
        now = time.monotonic()
        if _members["ids"] is not None and now - _members["at"] < MEMBER_CACHE_S:
            return _members["ids"]
        ids = _load_members() if now >= _members.get("retry_at", 0) else None
        if ids is None:
            ids = last_known()
        if ids is None:
            raise ApiError(503, "Cannot verify team membership right now")
        return ids


def is_member(user_id, grace=False):
    return login_enabled() and user_id in workspace_members(grace)


# ---------- accounts and sessions ----------


def token_hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


def session_user(c, token):
    """The full session of this cookie, or None. A person who has left the workspace loses every session."""
    row = c.execute(
        "SELECT * FROM sessions WHERE token_hash = ? AND expires_at > ?", (token_hash(token), now_ms())
    ).fetchone()
    if not row:
        return None
    if not is_member(row["user_id"], grace=True):
        c.execute("DELETE FROM sessions WHERE user_id = ?", (row["user_id"],))
        return None
    return dict(row)


def record_login(c, user_id, name, at):
    """In the transaction of the new session: a block and a sign-in at the same moment cannot miss each other."""
    if c.execute("SELECT 1 FROM accounts WHERE user_id = ? AND blocked_at IS NOT NULL", (user_id,)).fetchone():
        raise Blocked()
    c.execute(
        """
        INSERT INTO accounts (user_id, name, last_login_at) VALUES (?, ?, ?)
        ON CONFLICT(user_id) DO UPDATE SET name = excluded.name, last_login_at = excluded.last_login_at
        WHERE accounts.last_login_at IS NULL OR excluded.last_login_at >= accounts.last_login_at
        """,
        (user_id, name, at),
    )


def open_full_session(user_id, name, email="", avatar="", passkey_id=None):
    """Returns the cookie. Raises Blocked."""
    token, now = secrets.token_urlsafe(32), now_ms()

    def save(c):
        if passkey_id and not c.execute("SELECT 1 FROM passkeys WHERE id = ?", (passkey_id,)).fetchone():
            raise ApiError(403, "This passkey has just been removed")
        c.execute("DELETE FROM sessions WHERE expires_at < ?", (now,))
        c.execute(
            """
            INSERT INTO sessions
                (token_hash, user_id, name, email, avatar, created_at, expires_at, checked_at, passkey_id)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (token_hash(token), user_id, name, email, avatar, now, now + SESSION_S * 1000, now, passkey_id),
        )
        record_login(c, user_id, name, now)

    transaction(save)
    return token


def open_guest_session(user_id, name, previous):
    """The same for a guest. The full session of this browser, if there was one, is closed."""
    token, now = secrets.token_urlsafe(32), now_ms()

    def save(c):
        c.execute("DELETE FROM workspace_sessions WHERE expires_at <= ?", (now,))
        c.execute(
            "INSERT INTO workspace_sessions (token_hash, user_id, name, expires_at) VALUES (?, ?, ?, ?)",
            (token_hash(token), user_id, name, now + SESSION_S * 1000),
        )
        record_login(c, user_id, name, now)
        if previous:
            c.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash(previous),))

    transaction(save)
    return token


def valid_route(route):
    """Only places of our own pages. Everything else is dropped, so the sign-in cannot lead to another site."""
    return bool(re.fullmatch(r"#(?:workspace|notion|roadmap|library(?:/[0-9]+(?:/(?:read|doc|edit))?)?)", route))


# ---------- requests ----------

TYPES = {
    "bcmap": "application/octet-stream",
    "css": "text/css",
    "icc": "application/octet-stream",
    "ico": "image/x-icon",
    "js": "text/javascript",
    "mjs": "text/javascript",
    "pfb": "application/octet-stream",
    "png": "image/png",
    "svg": "image/svg+xml",
    "ttf": "font/ttf",
    "wasm": "application/wasm",
    "woff2": "font/woff2",
}
STATIC = re.compile(r"/static/[A-Za-z0-9_\-]+(?:/[A-Za-z0-9_\-]+)*(?:\.[A-Za-z0-9_\-]+)*\.([A-Za-z0-9]+)")
FONT = re.compile(r"/fonts/[a-z0-9-]+\.woff2")
PAGE_POLICY = (
    "default-src 'self'; style-src 'self' 'unsafe-inline'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
)


class Handler(BaseHTTPRequestHandler):
    server_version = "blacklodge"
    sys_version = ""
    timeout = 15  # a slow client does not hold a thread for ever

    def log_message(self, fmt, *args):
        ip = self.headers.get("X-Real-IP") if getattr(self, "headers", None) else None
        print(f"{ip or self.client_address[0]} {fmt % args}", flush=True)

    def log_request(self, code="-", size="-"):
        # Keep OAuth query parameters out of the application log.
        self.log_message("%s %s %s %s", self.command, getattr(self, "path", "").partition("?")[0], code, size)

    # ---------- what came ----------

    def cookie(self, name):
        try:
            found = SimpleCookie(self.headers.get("Cookie") or "").get(name)
        except CookieError:
            return None
        return found.value if found else None

    def secure(self):
        return (self.headers.get("X-Forwarded-Proto") or "") == "https"

    def base_url(self):
        if PUBLIC_URL:
            return PUBLIC_URL
        return ("https" if self.secure() else "http") + "://" + (self.headers.get("Host") or f"{HOST}:{PORT}")

    def body_json(self, limit):
        """The JSON object of a POST. A form of another site cannot send this type, so it also guards against CSRF."""
        if (self.headers.get("Content-Type") or "").split(";")[0].strip() != "application/json":
            raise ApiError(415, "Bad request")
        origin, host = self.headers.get("Origin"), self.headers.get("Host")
        if origin and host and re.sub(r"^https?://", "", origin) != host:
            raise ApiError(403, "Request from another site")
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            raise ApiError(400, "Bad request") from None
        if length > limit:
            raise ApiError(413, "Request too large")
        try:
            body = json.loads((self.rfile.read(length) if length > 0 else b"") or b"{}")
        except ValueError:
            raise ApiError(400, "Invalid JSON") from None
        if not isinstance(body, dict):
            raise ApiError(400, "Invalid JSON")
        return body

    def member(self):
        """The full session of this request, or None."""
        if not hasattr(self, "_member"):
            token = self.cookie("rs_session")
            self._member = None
            if token and login_enabled():
                with closing(connect()) as c:
                    self._member = session_user(c, token)
        return self._member

    def guest(self):
        token = self.cookie("rs_workspace")
        if not token or not login_enabled():
            return None
        with closing(connect()) as c:
            return c.execute(
                "SELECT user_id, name FROM workspace_sessions WHERE token_hash = ? AND expires_at > ?",
                (token_hash(token), now_ms()),
            ).fetchone()

    def is_admin(self):
        """This session was opened with the passkey of the administrator, and the passkey is still there."""
        configured = os.environ.get("BLACKLODGE_ACCOUNTS_ADMIN_PASSKEY_ID", "").strip()
        member = self.member()
        if not configured or not member or member["passkey_id"] != configured:
            return False
        with closing(connect()) as c:
            return bool(
                c.execute(
                    "SELECT 1 FROM passkeys WHERE id = ? AND user_id = ?", (configured, member["user_id"])
                ).fetchone()
            )

    # ---------- what goes back ----------

    def set_cookie(self, name, value, max_age, path="/"):
        secure = "; Secure" if self.secure() else ""
        return ("Set-Cookie", f"{name}={value}; Path={path}; Max-Age={max_age}; HttpOnly; SameSite=Lax{secure}")

    def session_cookies(self, full="", guest=""):
        """One of the two sessions is set, the other one is taken away."""
        return (
            self.set_cookie("rs_session", full, SESSION_S if full else 0),
            self.set_cookie("rs_workspace", guest, SESSION_S if guest else 0),
        )

    def redirect(self, location, headers=()):
        self.send_response(302)
        self.send_header("Location", location)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", "0")
        for header in headers:
            self.send_header(*header)
        self.end_headers()

    def send_bytes(self, status, data, kind, cache="no-store", headers=()):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", cache)
        self.send_header("X-Content-Type-Options", "nosniff")
        for header in headers:
            self.send_header(*header)
        self.end_headers()
        self.wfile.write(data)

    def send_json(self, status, answer, headers=()):
        data = json.dumps(answer, ensure_ascii=False).encode()
        self.send_bytes(status, data, "application/json; charset=utf-8", headers=headers)

    def do_HEAD(self):
        self.send_response(200 if self.path.partition("?")[0] in ("/", "/index.html") else 404)
        self.end_headers()

    def answer(self, work):
        """A refusal is said in words. Anything unforeseen is written into the log, and the browser still gets an answer."""
        try:
            work()
        except ApiError as error:
            self.send_json(error.status, {"error": str(error)})
        except ConnectionError:
            pass  # the browser has gone
        except Exception:
            logging.exception("%s failed", self.path.partition("?")[0])
            self.send_json(500, {"error": "Something went wrong. Try again in a minute."})

    def do_GET(self):
        self.answer(self.get)

    def do_POST(self):
        self.answer(self.post)

    def get(self):
        path, _, query = self.path.partition("?")
        if path in ("/", "/index.html"):
            self.send_page()
        elif path == "/auth/notion/login":
            self.notion_login(query)
        elif path == "/auth/notion/callback":
            self.notion_callback(query)
        elif path == "/auth/workspace/identity":
            self.send_identity()
        elif path == "/auth/admin/accounts":
            self.send_accounts()
        else:
            self.send_file(path)

    def post(self):
        path = self.path.partition("?")[0]
        if path == "/auth/logout":
            self.logout()
        elif path == "/auth/admin/accounts":
            self.change_account()
        elif path.startswith("/auth/passkey/"):
            self.passkey(path.removeprefix("/auth/passkey/"))
        else:
            raise ApiError(404, "Not found")

    # ---------- the page and its files ----------

    def send_page(self):
        try:
            signed_in = self.guest() or self.member()
        except ApiError:
            signed_in = None  # Notion is silent: the page is better than an error, a guest session works meanwhile
        if signed_in:
            return self.redirect("/workspace/")  # the part after # stays with the browser
        enabled = login_enabled()
        page = (ROOT / "login.html").read_bytes()
        page = page.replace(b"<!--ENABLED-->", b"true" if enabled else b"false")
        page = page.replace(b"<!--CONTACT-->", escape(CONTACT).encode())
        policy = (("Content-Security-Policy", PAGE_POLICY), ("Referrer-Policy", "no-referrer"))
        self.send_bytes(200 if enabled else 503, page, "text/html; charset=utf-8", headers=policy)

    def send_file(self, path):
        """Fonts and /static/. In production the proxy serves them."""
        shared = STATIC.fullmatch(path)
        kind = TYPES.get(shared[1]) if shared else TYPES["woff2"] if FONT.fullmatch(path) else None
        file = ROOT / path[1:]
        if not kind or not file.is_file():
            raise ApiError(404, "Not found")
        cache = "no-cache" if shared else "public, max-age=31536000, immutable"
        # Presentations live in a sandbox without an origin, and take the fonts of their formulas from here.
        self.send_bytes(200, file.read_bytes(), kind, cache=cache, headers=(("Access-Control-Allow-Origin", "*"),))

    # ---------- through Notion ----------

    def notion_login(self, query):
        if not login_enabled():
            raise ApiError(404, "Not found")
        place = parse_qs(query).get("next", [""])[0]
        if not valid_route(place):
            place = ""
        state = secrets.token_urlsafe(24)
        address = NOTION_API + "oauth/authorize?"
        address += urlencode(
            {
                "client_id": NOTION_CLIENT_ID,
                "response_type": "code",
                "owner": "user",
                "redirect_uri": self.base_url() + "/auth/notion/callback",
                "state": state,
            }
        )
        cookies = (
            self.set_cookie("rs_oauth", state, 600, "/auth/"),
            self.set_cookie("rs_next", quote(place, safe=""), 600 if place else 0, "/auth/"),
        )
        self.redirect(address, cookies)

    def notion_callback(self, query):
        answer = {key: values[0] for key, values in parse_qs(query).items()}
        used = (self.set_cookie("rs_oauth", "", 0, "/auth/"), self.set_cookie("rs_next", "", 0, "/auth/"))
        place = unquote(self.cookie("rs_next") or "")
        if not valid_route(place):
            place = ""

        def fail(why):
            self.redirect(f"/?auth_error={why}{place}", used)

        if not login_enabled():
            return fail("off")
        if answer.get("error") or not answer.get("code"):
            return fail("cancelled")
        expected = self.cookie("rs_oauth") or ""
        if not expected or not hmac.compare_digest(expected.encode(), (answer.get("state") or "").encode()):
            return fail("expired")
        try:
            person = oauth_exchange(answer["code"], self.base_url() + "/auth/notion/callback")
        except Exception as error:
            print(f"oauth exchange failed: {error!r}", flush=True)
            return fail("notion")
        owner = (person.get("owner") or {}).get("user") or {}
        user_id, name = owner.get("id"), (owner.get("name") or "Notion user")[:80]
        if not user_id or owner.get("type") not in (None, "person"):
            return fail("notion")
        try:
            member = is_member(user_id)
        except ApiError:
            member = False  # Notion does not say who is in the workspace. A guest session opens the teams all the same.
        try:
            if member:
                email = ((owner.get("person") or {}).get("email") or "")[:200]
                token = open_full_session(user_id, name, email, (owner.get("avatar_url") or "")[:500])
                cookies = self.session_cookies(full=token)
            else:
                cookies = self.session_cookies(guest=open_guest_session(user_id, name, self.cookie("rs_session")))
        except Blocked:
            return fail("blocked")
        self.redirect("/workspace/" + (place if place != "#workspace" else ""), (*used, *cookies))

    # ---------- with a passkey: Face ID, Touch ID, Windows Hello ----------

    def passkey(self, action):
        body = self.body_json(65536)
        if not login_enabled():
            raise ApiError(404, "Sign-in is not set up")
        origin = self.base_url()
        site = urlparse(origin).hostname or "localhost"
        try:
            if action == "login/options":
                return self.send_json(200, pk.login_options(site))
            if action == "login":
                return self.passkey_login(body, site, origin)
            member = self.member()
            if not member:
                raise ApiError(401, "Sign in with Notion first, then add a passkey")
            self.send_json(200, transaction(lambda c: self.passkey_change(c, action, member, body, site, origin)))
        except pk.PasskeyError as error:
            raise ApiError(400, str(error)) from error

    def passkey_change(self, c, action, member, body, site, origin):
        if action == "register/options":
            return pk.register_options(c, member, site)
        if action == "register":
            return pk.register(c, member, body, site, origin)
        if action == "list":
            return pk.listing(c, member["user_id"])
        if action == "delete":
            key = str(body.get("id") or "")
            opened = (member["user_id"], key)
            # The device may be lost, so what this passkey has opened there is closed. The session of this request stays.
            c.execute(
                "DELETE FROM sessions WHERE user_id = ? AND passkey_id = ? AND token_hash != ?",
                (*opened, member["token_hash"]),
            )
            c.execute("UPDATE sessions SET passkey_id = NULL WHERE user_id = ? AND passkey_id = ?", opened)
            return pk.delete(c, member["user_id"], key)
        raise ApiError(404, "Not found")

    def passkey_login(self, body, site, origin):
        key = transaction(lambda c: pk.login(c, body, site, origin))
        try:
            member = is_member(key["user_id"])
        except ApiError:
            raise ApiError(503, "Cannot check the team list right now. Sign in with Notion.") from None
        if not member:
            raise ApiError(403, "You are no longer in the team's Notion workspace")
        try:
            token = open_full_session(key["user_id"], key["name"], key["email"], key["avatar"], key["id"])
        except Blocked:
            raise ApiError(403, "This account is blocked by the site administrator") from None
        print(f"passkey sign-in: {key['name']!r} ({key['label']})", flush=True)
        self.send_json(200, {"ok": True, "user": {"name": key["name"]}}, self.session_cookies(full=token))

    def logout(self):
        """Ends the sessions of this browser, or with {"others": true} every other session of this person."""
        if self.body_json(4096).get("others") is True:
            person = self.guest() or self.member()
            if not person:
                raise ApiError(401, "Sign in first")
            here = [token_hash(self.cookie(name) or "") for name in ("rs_session", "rs_workspace")]

            def leave(c):
                for table in ("sessions", "workspace_sessions"):
                    c.execute(
                        f"DELETE FROM {table} WHERE user_id = ? AND token_hash NOT IN (?, ?)",
                        (person["user_id"], *here),
                    )

            transaction(leave)
            return self.send_json(200, {"ok": True})

        def remove(c):
            for cookie, table in (("rs_session", "sessions"), ("rs_workspace", "workspace_sessions")):
                token = self.cookie(cookie)
                if token:
                    c.execute(f"DELETE FROM {table} WHERE token_hash = ?", (token_hash(token),))

        transaction(remove)
        self.send_json(200, {"ok": True}, self.session_cookies())

    # ---------- for the API ----------

    def send_identity(self):
        guest = self.guest()
        person = guest or self.member()
        if not person:
            return self.send_json(401, {"user": None})
        user = {"id": person["user_id"], "name": person["name"]}
        if not guest and self.is_admin():
            user["accounts_admin"] = True
        self.send_json(200, {"user": user})

    def need_admin(self):
        if not self.member():
            raise ApiError(401, "Sign in with your administrator passkey")
        if not self.is_admin():
            raise ApiError(403, "This page requires the administrator passkey")

    def send_accounts(self):
        self.need_admin()
        with closing(connect()) as c:
            rows = c.execute(
                """
                SELECT a.user_id AS id, a.name, a.last_login_at, a.blocked_at IS NOT NULL AS blocked,
                       (SELECT count(*) FROM passkeys p WHERE p.user_id = a.user_id) AS passkeys,
                       (SELECT count(*) FROM sessions s WHERE s.user_id = a.user_id AND s.expires_at > :now) +
                       (SELECT count(*) FROM workspace_sessions w
                        WHERE w.user_id = a.user_id AND w.expires_at > :now) AS sessions
                FROM accounts a ORDER BY a.name COLLATE NOCASE, a.user_id
                """,
                {"now": now_ms()},
            ).fetchall()
        self.send_json(200, {"accounts": [{**dict(row), "blocked": bool(row["blocked"])} for row in rows]})

    def change_account(self):
        """Block an account, let it in again, or end all its sessions."""
        body = self.body_json(4096)
        self.need_admin()
        user_id, action = body.get("id"), body.get("action")
        if (
            not isinstance(user_id, str)
            or not 0 < len(user_id) <= 200
            or action not in ("block", "unblock", "sign_out")
        ):
            raise ApiError(400, "Bad request")
        if user_id == self.member()["user_id"]:
            raise ApiError(409, "This is your own account")

        def save(c):
            if action == "unblock":
                c.execute("UPDATE accounts SET blocked_at = NULL WHERE user_id = ?", (user_id,))
                return
            if action == "block":
                # Somebody who has never signed in can be blocked too. The name is written when they sign in.
                c.execute(
                    """
                    INSERT INTO accounts (user_id, name, blocked_at) VALUES (?, ?, ?)
                    ON CONFLICT(user_id) DO UPDATE SET blocked_at = coalesce(blocked_at, excluded.blocked_at)
                    """,
                    (user_id, user_id, now_ms()),
                )
            for table in ("sessions", "workspace_sessions"):
                c.execute(f"DELETE FROM {table} WHERE user_id = ?", (user_id,))

        transaction(save)
        self.send_accounts()


def main():
    init_db()
    print(f"blacklodge sign-in: http://{HOST}:{PORT}  (database: {DB_PATH})", flush=True)
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()


if __name__ == "__main__":
    main()
