"""Links between tasks and the places in Notion that describe them."""

import asyncio
from uuid import UUID

from nextstack.mcp_tools.base import STR, tool
from nextstack.mcp_tools.meetings import PERSON, TASK, TASKS, find_person, find_task, show_task, task_id
from nextstack.mcp_tools.notion import PAGE, choose, find_page, key_in, read_page
from nextstack.task_descriptions import beginnings

DESCRIPTION = {**STR, "description": "id from notion_descriptions, a link to the block, or its text (a part is enough)"}
ITS_PAGE = {
    **PAGE,
    "description": "optional: title or id of the page it is on; needed for a place that notion_descriptions does not list",
}


async def places(site, ref=None):
    """Where descriptions begin: on one page, or on all shared pages with the team's list of tasks first."""
    if ref is None:
        pages = (await site.get("/notion/outline"))["pages"]
    else:
        page = await find_page(site, ref)
        pages = [{**page, "lines": list(beginnings((await read_page(site, page))["blocks"], rows=True))}]
    found = {}
    for page in pages:
        for line in page["lines"]:
            found.setdefault(line["id"], {**line, "keys": [line["id"]], "page": page})
    return list(found.values())


def pick(places, ref, listing):
    """A link to a block names its page first and the block after #."""
    block = ref.rpartition("#")[2]
    return choose(places, block if key_in(block) else ref, "description", listing)


async def find_place(site, args):
    """The block and its page: a place that is listed, or any other line of the page that is named."""
    found = await places(site, args.get("page"))
    key = key_in(args["description"].rpartition("#")[2])
    if key and "page" in args and not any(item["id"].replace("-", "") == key for item in found):
        return str(UUID(key)), (await find_page(site, args["page"]))["id"]
    place = pick(found, args["description"], "notion_descriptions")
    return place["id"], place["page"]["id"]


def described(task, places):
    return {
        "id": task_id(task),
        "text": task["title"],
        "described_in_notion": [
            {"id": place["block_id"], "page": place["page_id"], "title": place["title"]} for place in places
        ],
    }


@tool(
    "notion_descriptions",
    "Places in Notion where the detailed description of a task may begin (headings, folding blocks, numbered "
    "lines, rows of the team's list of tasks), with ids for task_link_description and the tasks already linked to them. "
    "Without page: all shared pages, the team's list of tasks first.",
    {
        "query": {**STR, "description": "optional: only those with this text"},
        "page": {**PAGE, "description": "optional: title or id of one page; also a page inside a shared one"},
    },
)
async def notion_descriptions(site, args):
    found, tasks = await asyncio.gather(places(site, args.get("page")), site.get("/tasks"))
    wanted, linked, pages = args.get("query", "").casefold().strip(), {}, {}
    for task in tasks:
        for place in task["descriptions"]:
            linked.setdefault(place["block_id"], []).append({"id": task_id(task), "text": task["title"]})
    for item in found:
        if wanted in f"{item['section']} {item['title']}".casefold():
            page = pages.setdefault(
                item["page"]["id"], {"page": item["page"]["title"], "id": item["page"]["id"], "descriptions": []}
            )
            page["descriptions"].append(
                {
                    "id": item["id"],
                    "text": item["title"],
                    **({"under": item["section"]} if item["section"] else {}),
                    **({"tasks": linked[item["id"]]} if item["id"] in linked else {}),
                }
            )
    return {"pages": list(pages.values())}


@tool(
    "task_link_description",
    "Link a task with its description in Notion: the task then leads to that place, and the place to the "
    "task. Links it already has stay. Nothing is written into Notion.",
    {"id": TASK, "description": DESCRIPTION, "page": ITS_PAGE},
    ["id", "description"],
    permission=TASKS,
)
async def task_link_description(site, args):
    task, (block, page) = await asyncio.gather(find_task(site, args["id"]), find_place(site, args))
    await site.send("PUT", f"/tasks/{task['id']}/descriptions/{block}", {"page_id": page})
    return described(task, (await find_task(site, task["id"]))["descriptions"])


@tool(
    "task_unlink_description",
    "Remove the link between a task and its description in Notion. The text in Notion stays.",
    {"id": TASK, "description": {**DESCRIPTION, "description": "id or text from described_in_notion of the task"}},
    ["id", "description"],
    permission=TASKS,
)
async def task_unlink_description(site, args):
    task = await find_task(site, args["id"])
    own = [{**place, "id": place["block_id"], "keys": [place["block_id"]]} for place in task["descriptions"]]
    place = pick(own, args["description"], "meeting_get")
    await site.send("DELETE", f"/tasks/{task['id']}/descriptions/{place['id']}")
    return described(task, [item for item in task["descriptions"] if item["block_id"] != place["id"]])


@tool(
    "task_take_from_notion",
    "Give a person a task that is described in Notion, in one step: the task is made for the next meeting and linked with "
    "its description. If it exists already, the person joins it and no second one is made. Nothing is written into Notion.",
    {"description": DESCRIPTION, "person": PERSON, "page": ITS_PAGE},
    ["description", "person"],
    permission=TASKS,
)
async def task_take_from_notion(site, args):
    person, (block, page) = await asyncio.gather(find_person(site, args["person"]), find_place(site, args))
    task = await site.send("POST", f"/notion/lines/{block}/task", {"page_id": page, "person": person})
    return await show_task(site, task["id"])


def source_view(place):
    return {"id": place["block_id"] or place["page_id"], "title": place["title"]}


@tool(
    "task_source_get",
    "The page or table of Notion that the team chose as its list of tasks, and what else can be chosen.",
    {},
)
async def task_source_get(site, args):
    now, choices = await asyncio.gather(site.get("/notion/task-source"), site.get("/notion/task-source/choices"))
    source = now["source"]
    return {
        "source": {**source_view(source), **({"closed": True} if source["closed"] else {})} if source else None,
        "choices": [
            {**source_view(place), "table": place["table"], **({"inside": place["inside"]} if place["inside"] else {})}
            for place in choices
        ],
    }


@tool(
    "task_source_set",
    "Choose the page or table of Notion that is the team's list of tasks, for everyone in the team. Tasks and their links stay.",
    {"source": {**STR, "description": "title or id from task_source_get"}},
    ["source"],
    permission=TASKS,
)
async def task_source_set(site, args):
    choices = [
        {**place, **source_view(place), "keys": [place["block_id"] or place["page_id"]]}
        for place in await site.get("/notion/task-source/choices")
    ]
    place = choose(choices, args["source"], "list of tasks", "task_source_get")
    await site.send("PUT", "/notion/task-source", {"page_id": place["page_id"], "block_id": place["block_id"]})
    return {"source": source_view(place)}
