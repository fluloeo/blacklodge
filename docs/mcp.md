# AI agents

blacklodge has an MCP server, so an agent can do what a person does on the site: prepare a meeting, read papers, write notes, make a presentation, keep the roadmap up to date.

There is nothing to install separately: the server is a part of the site and speaks Streamable HTTP. You need a [site of your own](self-hosting.md) or an account on one.

## Connect

1. Open the menu under your name and choose **MCP access**.
2. Give the agent a name and choose what it may change. It always reads what you see.
3. Copy the command for Claude Code, or the token for another program. The token is shown once.

```sh
claude mcp add --transport http blacklodge https://<domain>/api/v2/workspaces/<team>/mcp --header "Authorization: Bearer <token>"
```

## What it may do

Each right is given separately and can be taken back at any time.

| Right | What it opens |
|---|---|
| Tasks | Tasks, their results and materials |
| Library | Papers, sections, Markdown documents, presentations |
| Notion | Editing of the pages that are open to the team |
| Meetings and Roadmap | Scheduling, moving and closing meetings; stages and points of the roadmap |
| Deleting | Deleting in the sections it may edit. Without it the other rights only add and change |
| Notion pages | Opening and closing pages for the whole team |

An agent never gets more than the person it works for. It cannot connect or disconnect Notion, invite people or use the administrator panel. What it has done is marked in the audit log.

## Good to know

- `overview` is the best first call: it shows the team, the meeting and the open tasks.
- A time without an offset is read in the time zone of the site (`SITE_TIMEZONE`), and every answer names that zone. `2026-12-24T18:00+03:00` is understood everywhere. The pages of the site show the time of the browser.
- Changes carry a revision (`base_rev`). When somebody has been faster, the agent is told to read again and overwrites nothing.
- Presentations follow one house style. The agent reads `library_viz_guide` first; without it a presentation is refused.
- Documents, presentations and results keep their earlier versions, so a change can be undone.
