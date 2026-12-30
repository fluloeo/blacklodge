"""A site in Docker with two invented teams: is everything there after it was put back from a copy, and nothing more?

    python3 tests/docker_copy.py fill state.json      into a new site that runs at https://localhost
    make backup, docker compose down --volumes, make restore from=... passkeys=drop
    python3 tests/docker_copy.py closed          nobody comes in before the people of the copy have been looked through
    sh docker/people.sh remove late 11111111-1111-4111-8111-111111111111, sh docker/restore.sh --open
    python3 tests/docker_copy.py check state.json

It needs only Python. Any three words will do for the Notion keys in .env: without them nobody can be signed in."""

import hashlib
import json
import os
import secrets
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parent.parent
SITE = "https://localhost"  # as the site knows itself
AT = os.environ.get("SITE_AT", SITE)  # where it answers on this computer
VISUAL, AUDIO = "11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222"
PEOPLE = ("demo", "visual-only")  # the owner of Visual Lab and a member of both teams; a member of Visual Lab only
LATE = "late"  # an administrator of Visual Lab in the copy, who is taken out of the team before the site opens
PDF = b"%PDF-1.4\n% an invented paper\n%%EOF\n"
REPORT = "# Results\n\nIt works: $E = mc^2$, проверено.\n"
INSECURE = ssl._create_unverified_context()  # the certificate of localhost is made by the proxy itself


def request(method, path, body=None, headers=(), kind="application/json"):
    data = body if isinstance(body, bytes) else None if body is None else json.dumps(body).encode()
    sent = {
        "Host": SITE.removeprefix("https://"),
        "Origin": SITE,
        **dict(headers),
        **({"Content-Type": kind} if data is not None else {}),
    }
    question = urllib.request.Request(AT + path, data, sent, method=method)
    try:
        with urllib.request.urlopen(question, timeout=30, context=INSECURE) as answer:
            return answer.status, answer.read()
    except urllib.error.HTTPError as error:
        return error.code, error.read()


def as_person(cookie, method, path, body=None, status=200, kind="application/json"):
    code, answer = request(method, "/api/v2" + path, body, {"Cookie": f"rs_workspace={cookie}"}, kind)
    same(code, status, f"{method} {path}: {answer[:300]!r}")
    try:
        return json.loads(answer) if answer else None
    except ValueError:
        return answer


def same(found, expected, what):
    if found != expected:
        sys.exit(f"FAIL {what}\n  expected {expected!r}\n  found    {found!r}")


def compose(*command, text=""):
    done = subprocess.run(
        ["docker", "compose", "exec", "-T", *command], cwd=ROOT, input=text, capture_output=True, text=True
    )
    if done.returncode:
        sys.exit(f"{' '.join(command[:3])}: {done.stderr}")
    return done.stdout.strip()


def sql(text):
    return compose("db", "psql", "-U", "postgres", "-d", "blacklodge", "-v", "ON_ERROR_STOP=1", "-qAt", text=text)


def sign_in(person):
    """A cookie as after the sign-in with Notion, which is not here."""
    cookie = secrets.token_urlsafe(32)
    row = [hashlib.sha256(cookie.encode()).hexdigest(), person, person, int(time.time() * 1000) + 3600_000]
    code = f"""import sqlite3
db = sqlite3.connect('/data/auth/auth.db')
db.execute('INSERT OR IGNORE INTO accounts (user_id, name) VALUES (?, ?)', ({person!r}, {person!r}))
db.execute('INSERT INTO workspace_sessions (token_hash, user_id, name, expires_at) VALUES (?, ?, ?, ?)', {row!r})
db.commit()"""
    compose("auth", "python", "-c", code)
    return cookie


def sees(cookie):
    """Everything that a person can read and that the check has made."""
    found = {}
    for team in as_person(cookie, "GET", "/workspaces"):
        at = f"/workspaces/{team['id']}"
        tasks = as_person(cookie, "GET", at + "/tasks")
        papers = as_person(cookie, "GET", at + "/library")["papers"]
        found[team["id"]] = {
            "name": team["name"],
            "role": team["role"],
            "people": sorted((one["id"], one["name"]) for one in as_person(cookie, "GET", at + "/task-assignees")),
            "tasks": sorted(tasks, key=lambda task: task["id"]),
            "materials": {task["id"]: as_person(cookie, "GET", f"{at}/tasks/{task['id']}/materials") for task in tasks},
            "papers": papers,
            "used in": {
                paper["id"]: as_person(cookie, "GET", f"{at}/library/{paper['id']}")["used_in_tasks"]
                for paper in papers
            },
            "files": {
                paper["id"]: hashlib.sha256(as_person(cookie, "GET", f"{at}/library/{paper['id']}/pdf")).hexdigest()
                for paper in papers
            },
        }
    return json.loads(json.dumps(found))


def agent(token):
    ask = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    accept = "application/json, text/event-stream"
    return request(
        "POST", f"/api/v2/workspaces/{VISUAL}/mcp", ask, {"Authorization": f"Bearer {token}", "Accept": accept}
    )[0]


def fill(state):
    sql((ROOT / "nextstack/dev_data.sql").read_text())
    owner, member = (sign_in(person) for person in PEOPLE)
    at = f"/workspaces/{VISUAL}"
    when = int(time.time() * 1000) + 7 * 24 * 3600_000
    meeting = as_person(owner, "POST", at + "/meetings", {"scheduled_at": when}, 201)["id"]
    task = str(uuid4())
    draft = {"id": task, "title": "Read the paper", "meeting_id": meeting, "assignee_user_id": "visual-only"}
    as_person(owner, "POST", at + "/tasks", draft, 201)
    as_person(owner, "PATCH", f"{at}/tasks/{task}", {"done": True, "revision": 1})
    paper = as_person(
        owner, "POST", f"{at}/library/pdf?request_id={uuid4()}&filename=paper.pdf", PDF, 201, "application/pdf"
    )["id"]
    as_person(owner, "PUT", f"{at}/tasks/{task}/papers/{paper}", {}, 204)
    report = f"{at}/tasks/{task}/reports/{uuid4()}"
    as_person(owner, "PUT", report + "?filename=results.md", REPORT.encode(), 201, "text/markdown")
    invitation = as_person(owner, "POST", at + "/invites", {}, 201)["token"]
    token = as_person(owner, "POST", at + "/mcp-grants", {"label": "Agent"}, 201)["token"]
    same(agent(token), 200, "the agent works before the copy")
    compose(
        "auth",
        "python",
        "-c",
        "import sqlite3; db = sqlite3.connect('/data/auth/auth.db'); db.execute(\"INSERT INTO passkeys "
        "(id, user_id, name, label, public_key, alg, created_at) VALUES ('key', 'demo', 'demo', 'Laptop', X'00', -7, 1)\"); "
        "db.commit()",
    )
    seen = {person: sees(cookie) for person, cookie in zip(PEOPLE, (owner, member), strict=True)}
    same(sorted(seen["demo"]), [VISUAL, AUDIO], "the teams of the first person")
    same(sorted(seen["visual-only"]), [VISUAL], "the teams of the second person")
    made = next(one for one in seen["visual-only"][VISUAL]["tasks"] if one["id"] == task)
    same((made["done"], made["assignee_user_id"]), (True, "visual-only"), "the task")
    same(seen["demo"][VISUAL]["files"][str(paper)], hashlib.sha256(PDF).hexdigest(), "the file of the paper")
    same([one["id"] for one in seen["demo"][VISUAL]["used in"][str(paper)]], [task], "the task of the paper")
    same([one["id"] for one in seen["demo"][VISUAL]["materials"][task]["papers"]], [paper], "the paper of the task")
    sql(f"INSERT INTO memberships (workspace_id, user_id, name, role) VALUES ('{VISUAL}', '{LATE}', '{LATE}', 'admin')")
    same(
        [team["role"] for team in as_person(sign_in(LATE), "GET", "/workspaces")],
        ["admin"],
        "the person who leaves later",
    )
    keep = {"cookies": [owner, member], "agent": token, "invitation": invitation, "report": report, "seen": seen}
    Path(state).write_text(json.dumps(keep))
    print("The site is filled")


def closed():
    try:
        code, _ = request("GET", "/")
    except urllib.error.URLError as error:
        return print(f"The site is closed: {error.reason}")
    sys.exit(f"FAIL the site is open to visitors: {code}")


def check(state):
    kept = json.loads(Path(state).read_text())
    for cookie in kept["cookies"]:
        as_person(cookie, "GET", "/workspaces", status=401)
    same(agent(kept["agent"]), 401, "the agent from before")
    owner, member = (sign_in(person) for person in PEOPLE)
    as_person(owner, "POST", "/invitations/preview", {"token": kept["invitation"]}, 404)
    for person, cookie in zip(PEOPLE, (owner, member), strict=True):
        found, before = sees(cookie), kept["seen"][person]
        same(sorted(found), sorted(before), f"the teams of {person}")
        for team, parts in before.items():
            for part, value in parts.items():
                same(found[team][part], value, f"{person}, {parts['name']}, {part}")
    same(as_person(member, "GET", kept["report"]).decode(), REPORT, "the report")
    as_person(member, "GET", f"/workspaces/{AUDIO}/tasks", status=404)  # a team of other people
    same(as_person(sign_in(LATE), "GET", "/workspaces"), [], "the teams of the person who has left")
    count = "import sqlite3; print(sqlite3.connect('/data/auth/auth.db').execute('SELECT count(*) FROM passkeys').fetchone()[0])"
    same(compose("auth", "python", "-c", count), "0", "passkeys of the copy")
    print("Everything is there, and nothing that was closed is open")


if __name__ == "__main__":
    {"fill": fill, "closed": closed, "check": check}[sys.argv[1]](*sys.argv[2:])
