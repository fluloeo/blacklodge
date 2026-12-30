# Development

You need [uv](https://docs.astral.sh/uv/getting-started/installation/), Node.js 22.12 or newer, and Docker for the database. uv brings Python 3.12 if you do not have it.

Python packages are named in `pyproject.toml`, and `uv.lock` holds the exact version and checksum of every one. After a change of `pyproject.toml` run `uv lock` and commit both files.

```sh
make install     # .venv and node_modules
make format      # puts all code into one style
make lint        # looks for mistakes and for code in another style
make test        # tests that need no database
make test-db     # all Python tests on a temporary PostgreSQL
make web         # checks the types and builds the interface
make test-browser    # every button in Chrome, on an invented team
```

## Run it without containers

You need PostgreSQL 16 with [pgvector](https://github.com/pgvector/pgvector#installation) and an empty database named `blacklodge`. The roles are made for you:

```sh
export BLACKLODGE_DB_HOST=127.0.0.1 POSTGRES_PASSWORD=... \
       BLACKLODGE_DB_OWNER_PASSWORD=owner BLACKLODGE_DB_API_PASSWORD=api BLACKLODGE_DB_WORKER_PASSWORD=worker
.venv/bin/python docker/setup_db.py
psql "postgresql://blacklodge_owner:owner@127.0.0.1/blacklodge" -f nextstack/dev_data.sql     # two invented teams

export BLACKLODGE_DATABASE_URL=postgresql://blacklodge_api:api@127.0.0.1/blacklodge BLACKLODGE_FILE_ROOT=/tmp/blacklodge-files
.venv/bin/python -m nextstack.dev_server               # http://127.0.0.1:8090/workspace/, without a sign-in
npm --prefix nextstack/web run dev                     # the interface with quick reload; it asks the server above
```

The map and the search by meaning also need the worker and the model:

```sh
export BLACKLODGE_INDEX_MODEL_DIR=/path/to/model BLACKLODGE_WORKER_DATABASE_URL=postgresql://blacklodge_worker:worker@127.0.0.1/blacklodge
.venv/bin/python -m nextstack.worker --queue indexing --handlers nextstack.index_handlers
```

The addresses and checksums of the two model files are in the [Dockerfile](../Dockerfile).

## Settings

| Variable | Who reads it | Meaning |
|---|---|---|
| `BLACKLODGE_DATABASE_URL` | API | Connection under the role `blacklodge_api` |
| `BLACKLODGE_WORKER_DATABASE_URL` | worker | Connection under the role `blacklodge_worker` |
| `BLACKLODGE_MIGRATION_URL` | Alembic | Connection of the owner of the tables |
| `BLACKLODGE_FILE_ROOT` | API, worker | Folder of the files. It must not be served by a web server |
| `BLACKLODGE_INDEX_MODEL_DIR` | API, worker | Folder of the search model |
| `BLACKLODGE_SIGN_IN_URL` | API | Address of the sign-in service |
| `BLACKLODGE_MCP_PUBLIC_ORIGIN` | API | Address of the site for agents |
| `BLACKLODGE_NOTION_SECRET` | API | 32 random bytes in Base64 that seal the Notion tokens |
| `BLACKLODGE_NOTION_REFRESH_MINUTES` | API | How often copies of Notion pages are read again |
| `BLACKLODGE_TIMEZONE`, `BLACKLODGE_LANGUAGE` | API | Time zone of the site (`UTC` by default) and the language of the names of meeting stages, `en` or `ru` |
| `BLACKLODGE_CONTACT` | API, sign-in, build | Whom people write to |

## Tests

| What | Command |
|---|---|
| Server | `make test-db` |
| Logic of the interface | `node --test tests/frontend.test.mjs` |
| Every button in Chrome, and the sign-in with a virtual passkey | `make test-browser` |

`make test-browser area=tasks` runs a part of the last ones. The areas are `tasks`, `roadmap`, `library`, `articles`, `graph`, `notion` and `agents`. Each of them gets a database and a site of its own with the invented team of `tests/browser/data.py`. Notion, arXiv and the search model are played by `tests/browser/stand.py`, so nothing leaves your computer. A failed check leaves a picture and a log, and the last line says where.

## Style

[Ruff](https://docs.astral.sh/ruff/) formats and checks Python, [Biome](https://biomejs.dev) does the same for TypeScript, JavaScript, CSS and HTML. Their settings are in `pyproject.toml` and `biome.jsonc`; every rule that is off there has its reason beside it. GitHub runs `make lint` on every push.

## The version in the footer

`v2.140` means the second generation of the site, commit number 140. When you build from a copy without git, pass the number in `BLACKLODGE_COMMITS`. The image shows the number of its release, and `+local` when you have built it yourself.

## The image and releases

`make up` starts the ready image `ghcr.io/fluloeo/blacklodge`. After a change of the code use `make build`: it builds the image from your folder and starts the site with it.

For a release put the new number into `compose.yaml` (twice) and `server.json`, commit, and push the tag `v<number>` when the tests have passed. [release.yml](../.github/workflows/release.yml) then builds the image for x86-64 and ARM and updates the entry in the [MCP Registry](https://registry.modelcontextprotocol.io).
