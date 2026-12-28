"""Overview, meetings, tasks and Roadmap."""

import asyncio
import re
from uuid import UUID, uuid4, uuid5

from nextstack.mcp_tools.base import (
    BOOL,
    IDS,
    INT,
    KB,
    OFFSET,
    STR,
    ToolError,
    fmt_at,
    parse_time,
    part_of,
    tool,
    until,
)

TIME = {
    **STR,
    "description": "Like 2026-12-24 18:00 in the time zone of the site, which every answer names, or ISO 8601 with a timezone",
}
PERSON = {
    **STR,
    "description": "the name as in meeting_get, or the id; people added by name without an account count too",
}
STATUS = {**STR, "enum": ["done", "now", "next"], "description": "done, now (in progress) or next (planned)"}
TASK = {"type": ["integer", "string"], "description": "task id from meeting_get, meeting_history or roadmap_get (task)"}
MEETING = {
    "type": ["integer", "string"],
    "description": "'next' (the coming one), 'none' (only on the roadmap), or the id of a past meeting "
    "from meeting_history",
}
PAPERS = {**IDS, "maxItems": 50, "description": "paper ids from library_list"}
TASKS, MEETINGS = "can_update_tasks", "can_edit_meetings"


async def state(site):
    meetings, tasks, stages = await asyncio.gather(site.get("/meetings"), site.get("/tasks"), site.get("/roadmap"))
    return meetings, tasks, stages


def task_id(task):
    """Imported tasks keep their short number. New ones have only a UUID."""
    return task["legacy_id"] or task["id"]


def attached(task):
    """What a task has besides its text, in the same words for a meeting and for the roadmap."""
    view = {}
    if task["result"]:
        view["result"] = task["result"]["line"] + (
            " … (task_get_result gives the whole text)" if task["result"]["document"] else ""
        )
    if task["papers"]:
        view["papers"] = [{"id": paper["id"], "title": paper["title"]} for paper in task["papers"]]
    if task["descriptions"]:
        view["described_in_notion"] = [
            {"id": place["block_id"], "page": place["page_id"], "title": place["title"]}
            for place in task["descriptions"]
        ]
    if task["reports"]:
        view["files"] = [{"id": report["id"], "name": report["filename"]} for report in task["reports"]]
    if task["links"]:
        view["links"] = [{"id": link["id"], "url": link["url"], "title": link["title"]} for link in task["links"]]
    return view


def task_view(task, placed=()):
    return {
        "id": task_id(task),
        "text": task["title"],
        "done": task["done"],
        "in_roadmap": task["id"] in placed,
        **({"together_with": [helper["name"] for helper in task["helpers"]]} if task["helpers"] else {}),
        **attached(task),
    }


def meeting_view(meeting, tasks, stages, full=True):
    if not meeting:
        return None
    moves = meeting["reschedules"]
    view = {"id": meeting["id"], "at": fmt_at(meeting["scheduled_at"]), "status": meeting["status"]}
    if meeting["status"] == "active":
        view["in"] = until(meeting["scheduled_at"])
    if meeting["original_at"] != meeting["scheduled_at"] or moves:
        view["first_set_for"] = fmt_at(meeting["original_at"])
        view["reschedules"] = len(moves)
    own = [task for task in tasks if task["meeting_id"] == meeting["id"]]
    if not full:
        return {**view, "tasks": len(own)}
    view["reschedule_log"] = [f"{fmt_at(move['from_at'])} -> {fmt_at(move['to_at'])}" for move in reversed(moves)]
    placed = {item["task_id"] for stage in stages for item in stage["items"]}
    people = {}
    for task in sorted(own, key=lambda task: task["created_at"] or 0):
        people.setdefault(task["assignee_label"] or "unassigned", []).append(task_view(task, placed))
    return {**view, "tasks": people}


def active(meetings, needed=True):
    found = next((meeting for meeting in meetings if meeting["status"] == "active"), None)
    if needed and not found:
        raise ToolError("No meeting is set. Use meeting_schedule first.")
    return found


async def current_view(site):
    meetings, tasks, stages = await state(site)
    return meeting_view(active(meetings, needed=False), tasks, stages)


async def find_task(site, ref):
    ref = str(ref).strip().lower()
    for task in await site.get("/tasks"):
        if ref in (task["id"], str(task["legacy_id"])):
            return task
    raise ToolError(f"No task with id {ref}")


def point_people(item):
    if not item["task_id"]:
        return item["people"]
    return [name for name in (item["assignee_label"], *(helper["name"] for helper in item["helpers"])) if name]


def stage_view(stage, items=True):
    view = {"id": stage["id"], "title": stage["title"], "status": stage["status"], "period": stage["period"]}
    if stage["note"]:
        view["note"] = stage["note"]
    if stage["synced"]:
        view["follows_meeting"] = True
    if stage["people"]:
        view["who"] = stage["people"]
    if items:
        view["points"] = [
            {
                "id": item["id"],
                "task": item["task_id"],
                "text": item["text"],
                "done": item["done"],
                **(
                    {"meeting": item["meeting_id"]}
                    if item["meeting_id"] and item["meeting_id"] != stage["meeting_id"]
                    else {}
                ),
                **attached(item),
                **({"who": names} if (names := point_people(item)) else {}),
                **({"pinned": True} if stage["synced"] and item["task_id"] and not item["synced"] else {}),
            }
            for item in stage["items"]
        ]
    else:
        view["points_done"] = f"{sum(item['done'] for item in stage['items'])}/{len(stage['items'])}"
    return view


def find_stage(stages, number):
    found = next((stage for stage in stages if stage["id"] == number), None)
    if not found:
        raise ToolError(f"No stage with id {number}")
    return found


async def show_stage(site, number):
    return stage_view(find_stage(await site.get("/roadmap"), number))


async def stage_of_point(site, number):
    for stage in await site.get("/roadmap"):
        if any(item["id"] == number for item in stage["items"]):
            return stage["id"]
    raise ToolError(f"No point with id {number}")


@tool(
    "overview",
    "Everything on the site in short: the next meeting with tasks, the roadmap by stage, the "
    "library size and sections, the Notion pages. Start here.",
)
async def overview(site, args):
    from nextstack.mcp_tools.library import paper_view, read_library, sections_view

    (meetings, tasks, stages), shelf = await asyncio.gather(state(site), read_library(site))
    view = {
        "meeting": meeting_view(active(meetings, needed=False), tasks, stages) or "not set",
        "roadmap": [stage_view(stage, items=False) for stage in stages],
        "library": {
            "papers": len(shelf["papers"]),
            **sections_view(shelf),
            "latest": [paper_view(paper) for paper in shelf["papers"][:5]],
        },
    }
    try:
        view["notion"] = {"pages": [page["title"] for page in (await site.get("/notion"))["pages"]]}
    except ToolError as error:
        view["notion"] = str(error)
    return view


@tool("meeting_get", "The next meeting: time, countdown, reschedule log and the tasks of each person.")
async def meeting_get(site, args):
    return await current_view(site) or {"meeting": "not set"}


@tool(
    "meeting_history",
    "Past meetings from the journal, newest first. tasks=true shows the tasks of each with everything attached to them.",
    {"limit": {**INT, "description": "default 10"}, "tasks": BOOL},
)
async def meeting_history(site, args):
    meetings, tasks, stages = await state(site)
    past = [meeting for meeting in meetings if meeting["status"] != "active"]
    return {
        "past": [
            meeting_view(meeting, tasks, stages, full=args.get("tasks", False))
            for meeting in past[: max(1, min(args.get("limit") or 10, 100))]
        ]
    }


@tool(
    "meeting_schedule",
    "Set a NEW next meeting. The current one (if any) goes to the journal as replaced, "
    "its unfinished tasks go to the new one. To move the current meeting use meeting_reschedule instead.",
    {"at": TIME},
    ["at"],
    permission=MEETINGS,
)
async def meeting_schedule(site, args):
    moment = parse_time(args["at"])
    current = active(await site.get("/meetings"), needed=False)
    await site.send("POST", f"/meetings/{current['id']}/replace" if current else "/meetings", {"scheduled_at": moment})
    return await current_view(site)


@tool(
    "meeting_reschedule",
    "Move the current meeting to another time; the move is kept in its reschedule log.",
    {"at": TIME},
    ["at"],
    permission=MEETINGS,
)
async def meeting_reschedule(site, args):
    moment = parse_time(args["at"])
    current = active(await site.get("/meetings"))
    await site.send(
        "PATCH", f"/meetings/{current['id']}", {"scheduled_at": moment, "expected_at": current["scheduled_at"]}
    )
    return await current_view(site)


@tool("meeting_undo_reschedule", "Undo the last reschedule of the current meeting.", permission=MEETINGS)
async def meeting_undo_reschedule(site, args):
    current = active(await site.get("/meetings"))
    await site.send("POST", f"/meetings/{current['id']}/undo", {"expected_at": current["scheduled_at"]})
    return await current_view(site)


@tool(
    "meeting_mark_done",
    "Mark the current meeting as held. It moves to the journal; schedule the next one after.",
    permission=MEETINGS,
)
async def meeting_mark_done(site, args):
    current = active(await site.get("/meetings"))
    await site.send("POST", f"/meetings/{current['id']}/finish")
    return {"done": current["id"]}


@tool(
    "meeting_reopen",
    "Take back meeting_mark_done: the last held meeting is the current one again, if no other one has been scheduled since.",
    permission=MEETINGS,
)
async def meeting_reopen(site, args):
    held = [meeting["id"] for meeting in await site.get("/meetings") if meeting["status"] == "done"]
    if not held:
        raise ToolError("There is no held meeting yet")
    await site.send("POST", f"/meetings/{max(held)}/reopen")
    return await current_view(site)


@tool(
    "meeting_delete_entry",
    "Delete a PAST meeting from the journal with its reschedules. Only the owner of the team can. Its tasks that "
    "stand on the roadmap stay there with everything attached to them, the others are deleted.",
    {"id": INT},
    ["id"],
    permission=MEETINGS,
    deletes=True,
)
async def meeting_delete_entry(site, args):
    entry = next((entry for entry in await site.get("/journal") if entry["id"] == args["id"]), None)
    if not entry:
        raise ToolError(f"No past meeting {args['id']}: see meeting_history")
    await site.send("DELETE", f"/meetings/{entry['id']}", {"state": entry["state"]})
    return {"deleted": entry["id"], "tasks_deleted": entry["go"], "tasks_left_on_roadmap": entry["stay"]}


async def find_person(site, ref):
    people = await site.get("/task-assignees")
    wanted = ref.strip().casefold()
    exact = [person for person in people if wanted in (person["id"].casefold(), person["name"].casefold())]
    found = exact or [person for person in people if wanted == (person["name"].casefold().split() or [""])[0]]
    if len(found) != 1:
        raise ToolError(
            ("Several people match" if found else "No such person in the team")
            + f": {ref!r}. The team: "
            + ", ".join(f"{person['name']} ({person['id']})" for person in people)
        )
    return found[0]["id"]


async def find_meeting(site, ref):
    word = str(ref).strip().casefold()
    if word == "none":
        return None
    meetings = await site.get("/meetings")
    if word == "next":
        return active(meetings)["id"]
    found = next((meeting["id"] for meeting in meetings if str(meeting["id"]) == word), None)
    if found is None:
        raise ToolError(f"No meeting {ref!r}. Use 'next', 'none' or an id from meeting_history.")
    return found


@tool(
    "task_add",
    "Add a task. By default for the next meeting; meeting also takes a past meeting, or 'none' for a task that is only on the "
    "roadmap (then stage_id is needed). With stage_id the task becomes a point of that stage: a point of the roadmap and a task are one thing.",
    {
        "person": {**PERSON, "description": PERSON["description"] + "; 'nobody' for a task without a person"},
        "text": STR,
        "meeting": MEETING,
        "stage_id": {**INT, "description": "stage id from roadmap_get"},
        "done": BOOL,
        "result": {**STR, "description": "what came out of it, in Markdown"},
        "request_key": {
            **STR,
            "description": "optional: any text of yours for this very task. When an answer was lost, call again with the same key: "
            "no second task is made",
        },
    },
    ["person", "text"],
    permission=TASKS,
    max_body=1536 * KB,
)
async def task_add(site, args):
    meeting = await find_meeting(site, args.get("meeting", "next"))
    if meeting is None and "stage_id" not in args:
        raise ToolError("Give stage_id: a task without a meeting is a point of the roadmap")
    person = None if args["person"].strip().casefold() in ("nobody", "") else await find_person(site, args["person"])
    key = args.get("request_key", "").strip()
    task = await site.send(
        "POST",
        "/tasks",
        {
            "id": str(uuid5(UUID(str(site.grant["id"])), key) if key else uuid4()),
            "result": args.get("result", ""),
            "title": " ".join(args["text"].split()),
            "meeting_id": meeting,
            "assignee_ids": [person] if person else [],
            "done": args.get("done", False),
            **({"stage_id": args["stage_id"]} if "stage_id" in args else {}),
        },
    )
    if set(args) <= {"person", "text"}:
        return (await current_view(site))["tasks"]
    return await show_task(site, task["id"])


async def show_task(site, key):
    task, stages = await asyncio.gather(find_task(site, key), site.get("/roadmap"))
    stage = next((stage for stage in stages for item in stage["items"] if item["task_id"] == task["id"]), None)
    return {
        **task_view(task),
        "in_roadmap": bool(stage),
        "meeting": task["meeting_id"] or "none",
        **({"stage": {"id": stage["id"], "title": stage["title"]}} if stage else {}),
    }


@tool(
    "task_move",
    "Put a task on another meeting: the next one, a past one, or 'none' to leave it only on the roadmap. Everything attached to it goes along.",
    {"id": TASK, "meeting": MEETING},
    ["id", "meeting"],
    permission=TASKS,
)
async def task_move(site, args):
    task, meeting = await asyncio.gather(find_task(site, args["id"]), find_meeting(site, args["meeting"]))
    await site.send("PUT", f"/tasks/{task['id']}/meeting", {"meeting_id": meeting})
    return await show_task(site, task["id"])


@tool(
    "task_put_into_stage",
    "Make a task a point of this stage of the roadmap, or move its point there from another stage. It stays on its meeting.",
    {"id": TASK, "stage_id": INT},
    ["id", "stage_id"],
    permission=MEETINGS,
)
async def task_put_into_stage(site, args):
    task = await find_task(site, args["id"])
    await site.send("PUT", f"/tasks/{task['id']}/stage", {"stage_id": args["stage_id"]})
    return await show_task(site, task["id"])


@tool(
    "task_get_result",
    "The whole result of a task in Markdown, with its revision.",
    {"id": TASK, "rev": {**INT, "description": "optional: an earlier version from task_result_history"}},
    ["id"],
)
async def task_get_result(site, args):
    task = await find_task(site, args["id"])
    path = f"/tasks/{task['id']}/result" + (f"/versions/{args['rev']}" if "rev" in args else "")
    return {"id": task_id(task), "text": task["title"], "result": await site.get(path)}


@tool(
    "task_set_result",
    "Write what came out of a task, in Markdown (formulas as $…$). One line is shown right under the task, a longer text opens "
    "as a document. Replaces the present result, earlier versions stay in its history. '' clears it.",
    {
        "id": TASK,
        "result": STR,
        "base_rev": {**INT, "description": "optional: revision from task_get_result; refuses if it has changed since"},
    },
    ["id", "result"],
    permission=TASKS,
    max_body=1536 * KB,
)
async def task_set_result(site, args):
    task = await find_task(site, args["id"])
    path = f"/tasks/{task['id']}/result"
    now = await site.get(path)
    # Somebody else's text always stays in the history.
    saved = await site.send(
        "PUT", path, {"text": args["result"], "revision": args.get("base_rev", now["revision"]), "keep_previous": True}
    )
    return {**await show_task(site, task["id"]), "result_revision": saved["revision"]}


@tool("task_result_history", "The saved versions of the result of a task: rev, who, when, size.", {"id": TASK}, ["id"])
async def task_result_history(site, args):
    task = await find_task(site, args["id"])
    return {
        "id": task_id(task),
        "text": task["title"],
        "versions": [
            {
                "rev": version["revision"],
                "by": version["edited_by"],
                "at": fmt_at(version["happened_at"]),
                "size": version["size"],
                "current": version["current"],
            }
            for version in await site.get(f"/tasks/{task['id']}/result/versions")
        ],
    }


@tool(
    "task_result_restore",
    "Bring back an earlier version of the result of a task. The present text goes to the history, nothing is lost.",
    {"id": TASK, "rev": INT},
    ["id", "rev"],
    permission=TASKS,
)
async def task_result_restore(site, args):
    task = await find_task(site, args["id"])
    path = f"/tasks/{task['id']}/result"
    old, now = await asyncio.gather(site.get(f"{path}/versions/{args['rev']}"), site.get(path))
    saved = await site.send("PUT", path, {"text": old["text"], "revision": now["revision"], "keep_previous": True})
    return {"restored": args["rev"], **await show_task(site, task["id"]), "result_revision": saved["revision"]}


@tool(
    "task_attach_links",
    "Attach links to any web pages to a task: a repository, a run, a table. For papers use task_attach_papers, "
    "for a place in Notion task_link_description. All of them are attached or none.",
    {
        "id": TASK,
        "links": {
            "type": "array",
            "maxItems": 20,
            "items": {
                "type": "object",
                "properties": {"url": STR, "title": STR},
                "required": ["url"],
                "additionalProperties": False,
            },
        },
    },
    ["id", "links"],
    permission=TASKS,
)
async def task_attach_links(site, args):
    task = await find_task(site, args["id"])
    if wrong := [link["url"] for link in args["links"] if not re.fullmatch(r"https?://\S+", link["url"].strip())]:
        raise ToolError("Not a web address: " + ", ".join(wrong) + ". Nothing was attached.")
    if wrong := [
        link["url"] for link in args["links"] if len(link.get("title") or "") > 300 or len(link["url"]) > 2000
    ]:
        raise ToolError(
            "A title can be up to 300 characters and an address up to 2000: "
            + ", ".join(url[:80] for url in wrong)
            + ". Nothing was attached."
        )
    await site.send(
        "POST",
        f"/tasks/{task['id']}/links",
        {"links": [{key: value for key, value in link.items() if value is not None} for link in args["links"]]},
    )
    return await show_task(site, task["id"])


@tool(
    "task_attach_file",
    "Attach a Markdown file (.md) to a task, for example a report. The text is given here, up to about 1.5 MB "
    "with everything around it; a person can attach up to 10 MB on the site.",
    {
        "id": TASK,
        "name": {**STR, "description": "file name ending in .md"},
        "text": STR,
        "request_key": {
            **STR,
            "description": "optional: any text of yours for this very file. When an answer was lost, call again with the same key: "
            "no second file is made",
        },
    },
    ["id", "name", "text"],
    permission=TASKS,
    max_body=1536 * KB,
)
async def task_attach_file(site, args):
    task = await find_task(site, args["id"])
    key = args.get("request_key", "").strip()
    report = uuid5(UUID(str(site.grant["id"])), f"file {task['id']} {key}") if key else uuid4()
    await site.request(
        "PUT",
        f"/tasks/{task['id']}/reports/{report}",
        params={"filename": args["name"]},
        content=args["text"].encode(),
        headers={"Content-Type": "text/markdown"},
    )
    return await show_task(site, task["id"])


@tool(
    "task_read_file",
    "Read a file of a task. A long one comes in parts: call again with next_offset until there is none.",
    {"id": TASK, "file_id": STR, "offset": OFFSET},
    ["id", "file_id"],
)
async def task_read_file(site, args):
    task = await find_task(site, args["id"])
    text = (
        await site.request("GET", f"/tasks/{task['id']}/reports/{own(task['reports'], args['file_id'], 'file')}")
    ).text
    part = part_of(text, args.get("offset", 0))
    return part if len(part) > 1 else text


def own(items, key, kind):
    """Only an id that the task has gets into an address."""
    found = next(
        (
            item["id"]
            for item in items
            if item["id"] == key.strip().lower() or key.strip() in (item.get("url"), item.get("filename"))
        ),
        None,
    )
    if not found:
        raise ToolError(f"This task has no such {kind}: {key!r}")
    return found


@tool(
    "task_detach",
    "Take files or links off a task by their ids. A file is deleted with it, so files need the right to delete.",
    {
        "id": TASK,
        "file_ids": {"type": "array", "items": STR, "maxItems": 20},
        "link_ids": {"type": "array", "items": STR, "maxItems": 20},
    },
    ["id"],
    permission=TASKS,
    destructive=True,
)
async def task_detach(site, args):
    if args.get("file_ids") and not site.grant["can_delete"]:
        raise ToolError("This connection may not delete, and a file taken off is deleted. Nothing was changed.")
    task = await find_task(site, args["id"])
    paths = [f"reports/{own(task['reports'], key, 'file')}" for key in args.get("file_ids", [])]
    paths += [f"links/{own(task['links'], key, 'link')}" for key in args.get("link_ids", [])]
    if not paths:
        raise ToolError("Give file_ids or link_ids")
    for path in paths:
        await site.send("DELETE", f"/tasks/{task['id']}/{path}")
    return await show_task(site, task["id"])


@tool(
    "task_assign",
    "Say who does a task: one person, several, or everyone. Replaces the people it had.",
    {
        "id": TASK,
        "people": {
            "type": "array",
            "items": PERSON,
            "description": "names or ids; ['everyone'] for the whole team, [] for nobody",
        },
    },
    ["id", "people"],
    permission=TASKS,
)
async def task_assign(site, args):
    task = await find_task(site, args["id"])
    if [name.strip().casefold() for name in args["people"]] in (["everyone"], ["all"], ["все"], ["общая"]):
        chosen = [person["id"] for person in await site.get("/task-assignees")]
    else:
        chosen = [await find_person(site, name) for name in args["people"]]
    changed = await site.send(
        "PUT",
        f"/tasks/{task['id']}/assignees",
        {
            "assignee_ids": chosen,
            "base_ids": [
                key for key in (task["assignee_user_id"], *(helper["id"] for helper in task["helpers"])) if key
            ],
        },
    )
    return {
        "id": task_id(changed),
        "text": changed["title"],
        "who": [
            name for name in (changed["assignee_label"], *(helper["name"] for helper in changed["helpers"])) if name
        ],
    }


@tool(
    "task_set_done",
    "Tick a task off, or untick it (done=false).",
    {"id": TASK, "done": BOOL, "revision": {**INT, "description": "optional: refuse if the task has changed since"}},
    ["id"],
    permission=TASKS,
    aliases=(("task_id", "id"),),
)
async def task_set_done(site, args):
    task = await find_task(site, args["id"])
    done = args.get("done", True)
    if task["done"] != done or "revision" in args:
        task = await site.send(
            "PATCH", f"/tasks/{task['id']}", {"done": done, "revision": args.get("revision", task["revision"])}
        )
    return {"id": task_id(task), "done": task["done"], "revision": task["revision"]}


@tool("task_update", "Change the text of a task.", {"id": TASK, "text": STR}, ["id", "text"], permission=TASKS)
async def task_update(site, args):
    task = await find_task(site, args["id"])
    changed = await site.send(
        "PATCH", f"/tasks/{task['id']}/title", {"title": " ".join(args["text"].split()), "revision": task["revision"]}
    )
    return {"id": task_id(changed), "text": changed["title"]}


async def task_papers(site, task):
    return {
        "id": task_id(task),
        "text": task["title"],
        "papers": (await site.get(f"/tasks/{task['id']}/materials"))["papers"],
    }


@tool(
    "task_attach_papers",
    "Attach library papers to a task: they are shown under the task on the site. Papers it already has "
    "stay. An attached paper gets the status 'in work' by itself. A paper that is not in the library yet is added with library_add first.",
    {"id": TASK, "paper_ids": PAPERS},
    ["id", "paper_ids"],
    permission=TASKS,
)
async def task_attach_papers(site, args):
    task = await find_task(site, args["id"])
    await site.send("POST", f"/tasks/{task['id']}/papers", {"attach": args["paper_ids"]})  # all or nothing
    return await task_papers(site, task)


@tool(
    "task_detach_papers",
    "Take papers off a task. They stay in the library with their status.",
    {"id": TASK, "paper_ids": PAPERS},
    ["id", "paper_ids"],
    permission=TASKS,
)
async def task_detach_papers(site, args):
    task = await find_task(site, args["id"])
    await site.send("POST", f"/tasks/{task['id']}/papers", {"detach": args["paper_ids"]})
    return await task_papers(site, task)


@tool(
    "task_delete",
    "Delete a task with everything attached to it. A task that also stands on the roadmap by itself only leaves its meeting; "
    "to delete it wholly use roadmap_delete_point then.",
    {"id": TASK},
    ["id"],
    permission=TASKS,
    deletes=True,
)
async def task_delete(site, args):
    task = await find_task(site, args["id"])
    if task["meeting_id"] is None:
        raise ToolError("This task is only on the roadmap: use roadmap_delete_point")
    if task["stays"]:
        await site.send("PUT", f"/tasks/{task['id']}/meeting", {"meeting_id": None})
        return {"left_the_meeting": task_id(task), "still_on_roadmap": True}
    await site.send("DELETE", f"/tasks/{task['id']}", {"state": task["state"]})
    return {"deleted": task_id(task)}


@tool(
    "task_to_roadmap",
    "Put a task into the roadmap. The tasks of the current meeting get into its stage "
    "(named after its date) by themselves and stay in step with it, so this is needed only for a task of a past meeting "
    "or one whose point was deleted. Without id: all done tasks of the current meeting that are not there.",
    {"id": {**TASK, "description": "task id; omit for all done tasks of the current meeting"}},
    permission=MEETINGS,
)
async def task_to_roadmap(site, args):
    meetings, tasks, stages = await state(site)
    if "id" in args:
        chosen = [await find_task(site, args["id"])]
    else:
        current = active(meetings)["id"]
        chosen = [task for task in tasks if task["meeting_id"] == current and task["done"]]
    placed = {item["task_id"] for stage in stages for item in stage["items"]}
    chosen = [task for task in chosen if task["id"] not in placed]
    if not chosen:
        return {
            "added": 0,
            "note": "Nothing new: already in the roadmap" + ("" if "id" in args else ", or no done tasks"),
        }
    for task in chosen:
        point = (await site.send("POST", f"/tasks/{task['id']}/roadmap"))["id"]
    return {"added": len(chosen), "stage": await show_stage(site, await stage_of_point(site, point))}


@tool(
    "roadmap_get",
    "The research roadmap: stages in order (done / now / next) with their points. Every point is a task: `task` is its id for "
    "the task_ tools, so papers, files, links, descriptions and results are attached to it as to any task. A stage with "
    "follows_meeting repeats the tasks of its meeting: ticking or rewriting its point changes the task too.",
)
async def roadmap_get(site, args):
    return {"stages": [stage_view(stage) for stage in await site.get("/roadmap")]}


@tool(
    "roadmap_add_stage",
    "Add a stage at the end of the roadmap.",
    {
        "title": STR,
        "status": STATUS,
        "period": {**STR, "description": "short, like 'October' or 'Q1 2027'"},
        "note": STR,
    },
    ["title", "status"],
    permission=MEETINGS,
)
async def roadmap_add_stage(site, args):
    made = await site.send("POST", "/roadmap/stages", {**args, "request_id": str(uuid4())})
    return await show_stage(site, made["id"])


@tool(
    "roadmap_update_stage",
    "Change a stage: title, status, period or note (only the fields given).",
    {"id": INT, "title": STR, "status": STATUS, "period": STR, "note": STR},
    ["id"],
    permission=MEETINGS,
)
async def roadmap_update_stage(site, args):
    stage = find_stage(await site.get("/roadmap"), args.pop("id"))
    fields = {key: stage[key] for key in ("title", "status", "period", "note", "revision")}
    await site.send("PATCH", f"/roadmap/stages/{stage['id']}", {**fields, **args})
    return await show_stage(site, stage["id"])


@tool(
    "roadmap_move_stage",
    "Move a stage one place earlier (up) or later (down) on the line.",
    {"id": INT, "direction": {**STR, "enum": ["up", "down"]}},
    ["id", "direction"],
    permission=MEETINGS,
)
async def roadmap_move_stage(site, args):
    stage = find_stage(await site.get("/roadmap"), args["id"])
    await site.send(
        "POST",
        f"/roadmap/stages/{stage['id']}/move",
        {"direction": "earlier" if args["direction"] == "up" else "later", "revision": stage["revision"]},
    )
    return {"order": [f"{item['id']}: {item['title']}" for item in await site.get("/roadmap")]}


@tool(
    "roadmap_delete_stage",
    "Delete a stage with all its points.",
    {"id": INT},
    ["id"],
    permission=MEETINGS,
    deletes=True,
)
async def roadmap_delete_stage(site, args):
    stage = find_stage(await site.get("/roadmap"), args["id"])
    await site.send(
        "DELETE", f"/roadmap/stages/{stage['id']}", {"revision": stage["revision"], "state": stage["state"]}
    )
    return {"deleted": stage["id"]}


@tool(
    "roadmap_add_point",
    "Add a point (a step or result) to a stage. It is a task without a meeting; task_move brings it to one.",
    {"stage_id": INT, "text": STR},
    ["stage_id", "text"],
    permission=MEETINGS,
)
async def roadmap_add_point(site, args):
    await site.send("POST", f"/roadmap/stages/{args['stage_id']}/items", {"text": args["text"]})
    return await show_stage(site, args["stage_id"])


@tool(
    "roadmap_update_point_text",
    "Change the text of a roadmap point.",
    {"id": INT, "text": STR},
    ["id", "text"],
    permission=MEETINGS,
)
async def roadmap_update_point_text(site, args):
    stage = await stage_of_point(site, args["id"])
    await site.send("PATCH", f"/roadmap/items/{args['id']}", {"text": args["text"]})
    return await show_stage(site, stage)


@tool(
    "roadmap_set_point_done",
    "Tick a roadmap point off, or untick it (done=false).",
    {"id": INT, "done": BOOL},
    ["id"],
    permission=MEETINGS,
)
async def roadmap_set_point_done(site, args):
    stage = await stage_of_point(site, args["id"])
    await site.send("PATCH", f"/roadmap/items/{args['id']}", {"done": args.get("done", True)})
    return await show_stage(site, stage)


@tool(
    "roadmap_delete_point",
    "Delete a roadmap point. A task of a meeting stays there, a task without a meeting is deleted with everything attached to it.",
    {"id": INT},
    ["id"],
    permission=MEETINGS,
    deletes=True,
)
async def roadmap_delete_point(site, args):
    stage, item = next(
        (
            (stage["id"], item)
            for stage in await site.get("/roadmap")
            for item in stage["items"]
            if item["id"] == args["id"]
        ),
        (None, None),
    )
    if not item:
        raise ToolError(f"No roadmap point with id {args['id']}")
    await site.send("DELETE", f"/roadmap/items/{item['id']}", {"state": item["state"]})
    return await show_stage(site, stage)


@tool(
    "roadmap_pin",
    "Pin a stage or one point of a meeting's stage: it stays as it is and no longer follows the tasks. "
    "pinned=false makes it follow them again.",
    {"stage_id": INT, "point_id": INT, "pinned": BOOL},
    permission=MEETINGS,
)
async def roadmap_pin(site, args):
    if ("stage_id" in args) == ("point_id" in args):
        raise ToolError("Give either stage_id or point_id")
    kind, number = ("stages", args["stage_id"]) if "stage_id" in args else ("items", args["point_id"])
    stage = number if kind == "stages" else await stage_of_point(site, number)
    await site.send("POST", f"/roadmap/{kind}/{number}/pin", {"pinned": args.get("pinned", True)})
    return await show_stage(site, stage)


@tool(
    "roadmap_assign",
    "Say who works on a stage, or on one point (the same as task_assign for its task). "
    "Replaces the people named there. Coloured lines on Roadmap show the way of each person.",
    {
        "stage_id": INT,
        "point_id": INT,
        "people": {"type": "array", "items": PERSON, "description": "names or ids, [] for nobody"},
    },
    ["people"],
    permission=MEETINGS,
)
async def roadmap_assign(site, args):
    if ("stage_id" in args) == ("point_id" in args):
        raise ToolError("Give either stage_id or point_id")
    kind, number = ("stages", args["stage_id"]) if "stage_id" in args else ("items", args["point_id"])
    stage = number if kind == "stages" else await stage_of_point(site, number)
    chosen = [await find_person(site, name) for name in args["people"]]
    await site.send("PUT", f"/roadmap/{kind}/{number}/people", {"assignee_ids": chosen})
    return await show_stage(site, stage)
