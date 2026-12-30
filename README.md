# blacklodge

A workspace for a small research team: the next meeting, the tasks for it, the papers, the notes and the road ahead, in one place. It runs [rsrch.cfd](https://rsrch.cfd).

[![Tests](https://img.shields.io/github/actions/workflow/status/fluloeo/blacklodge/tests.yml?branch=main&label=tests)](https://github.com/fluloeo/blacklodge/actions/workflows/tests.yml)
![Licence: PolyForm Noncommercial 1.0.0](https://img.shields.io/badge/licence-PolyForm%20Noncommercial-555)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-555)
![PostgreSQL 16 with pgvector](https://img.shields.io/badge/PostgreSQL-16%20%2B%20pgvector-555)
![React 19](https://img.shields.io/badge/React-19-555)
![FastAPI](https://img.shields.io/badge/FastAPI-555)
![Docker Compose](https://img.shields.io/badge/Docker-Compose-555)
![MCP server with 105 tools](https://img.shields.io/badge/MCP-105%20tools-555)

[**Try the demo**](https://rsrch.cfd/demo/) · [Quick start](#quick-start) · [Deployment](docs/deployment.md) · [Architecture](docs/architecture.md) · [Machine learning](docs/machine-learning.md) · [AI agents](docs/mcp.md)

![Tasks for the next meeting: of the whole team, of two people and of one, with papers and a report attached](docs/images/tasks.webp)

## What it does

| | |
|---|---|
| **Meetings and tasks** | A countdown to the next meeting, a column of tasks for each person and the tasks of the whole team above them. A task carries papers, Markdown reports, links, a result with formulas and its description from Notion. What is not finished moves on to the next meeting. |
| **Library** | Papers from arXiv, by link, as PDF or from tables in Notion and Markdown, without duplicates. A PDF reader, notes with LaTeX and history, statuses and sections. |
| **Search and map** | Search by words and by meaning. A map connects papers with similar abstracts. A small model computes this on your own server. |
| **Presentations** | Animated slide shows that explain how a method works, played in a sandbox. |
| **Notion** | Shared pages and tables are read and edited in place. The team chooses which pages are open and which are read-only. A conflict shows both versions and overwrites nothing. |
| **Roadmap** | Stages on a winding road and a line for each person. The stage of the current meeting repeats its tasks by itself. |
| **AI agents** | A built-in [MCP](https://modelcontextprotocol.io) server. Every person connects their own agent and chooses what it may change. |
| **Teams** | Any number of teams on one site, kept apart by PostgreSQL row-level security. Roles, invitations, limits, an audit log and an administrator panel. |

| Map of similar papers | Animated presentation of a paper |
|---|---|
| ![Map of similar papers](docs/images/graph.webp) | ![An animated presentation of a paper](docs/images/presentation.webp) |

**Library.** Papers with notes, statuses and presentations, arranged in sections.

![The library: papers in sections, one of them with a presentation on its cover](docs/images/library.webp)

**Notion.** A table of papers as cards, with text and formulas under it. Pages inside a page become tabs.

![A Notion page on the site: cards of papers, then text with LaTeX formulas](docs/images/notion.webp)

**Roadmap.** Each line is a person, and a stage opens with its tasks.

![The roadmap with an open stage, its tasks and the people who do them](docs/images/roadmap.webp)

## Quick start

You need a server with [Docker](https://docs.docker.com/get-docker/) and Compose, a domain that points to it, and 4 GB of memory for the build.

```sh
git clone https://github.com/fluloeo/blacklodge.git
cd blacklodge
make env      # writes .env with random passwords
$EDITOR .env  # the address of the site and the Notion keys
make up       # builds and starts everything, with https
```

To look around first, open the [demo](https://rsrch.cfd/demo/): it needs no account, and what you change stays in your tab. It runs in the browser on a prepared copy of the data, so arXiv search, a live Notion, invitations and agents work only on a site of your own. The demo itself is not a part of this repository.

It runs on any always-on server with Docker, for example a small VPS. [Deployment](docs/deployment.md) says what fits, what does not and how to manage with 1 GB of memory.

**You need keys from Notion.** People sign in with it, so nobody can enter the site until three values are in `.env`. The keys are free:

| In `.env` | What it is | Where to get it |
|---|---|---|
| `NOTION_CLIENT_ID`, `NOTION_CLIENT_SECRET` | Sign-in | [Notion connections](https://app.notion.com/developers/connections) → **New connection** → **OAuth** |
| `NOTION_TOKEN` | The members of your main team | The same page → **New connection** → **API token** |

[Notion keys](docs/notion.md) goes through every step, the addresses to paste and the optional button for teams. [Self-hosting](docs/self-hosting.md) goes through the rest step by step, including the first administrator, backups and updates.

## How it is built

| Part | Made with |
|---|---|
| Interface | React 19, TypeScript, Vite; no UI framework |
| API and MCP server | Python, FastAPI, psycopg |
| Data | PostgreSQL 16, pgvector, row-level security, Alembic |
| Background work | A queue in PostgreSQL and a separate worker |
| Search model | all-MiniLM-L6-v2 through ONNX Runtime, on the CPU |
| Sign-in | A small service on the Python standard library: Notion OAuth and WebAuthn |

It is made for small servers: the reference site runs on one virtual CPU and 1 GB of memory. [Architecture](docs/architecture.md) explains the parts and the decisions behind them.

## Machine learning

One small sentence encoder, all-MiniLM-L6-v2, runs on your server and serves two things:

- **The map.** The abstract of each PDF becomes a vector of 384 numbers. Papers whose vectors are close are linked.
- **The search.** BM25 finds papers by words, the vectors find them by meaning, and reciprocal rank fusion joins the two lists.

Both run on your server. Notion, arXiv and the agents that people connect get only what a requested action needs. There is no generative model inside: that part is done by the agents. [Machine learning](docs/machine-learning.md) describes the whole way from a PDF to a link on the map, the limits, how to put in a model of your choice and how to build a richer pipeline when your server allows it.

## Development

`make install` prepares Python and Node.js, `make test` runs the tests that need no database, `make test-db` runs all of them on a temporary PostgreSQL. `make help` lists the rest. See [Development](docs/development.md) and [Contributing](CONTRIBUTING.md).

## Security

Please report vulnerabilities [privately](SECURITY.md), not in public issues.

## Licence

blacklodge is **source-available, not open source**. The [PolyForm Noncommercial License 1.0.0](LICENSE) lets you use, change and share it for any noncommercial purpose, such as personal projects, study and research. Universities, public research organisations and charities are covered as well. Commercial use needs a separate agreement: please open an issue.

Libraries, fonts and the search model keep their own licences: see [Third-party notices](THIRD_PARTY_NOTICES.md).
