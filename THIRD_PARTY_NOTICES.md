# Third-party notices

The licence of blacklodge covers its own code. The parts below belong to their authors and keep their licences.

## In this repository

| Part | Where | Licence |
|---|---|---|
| [PDF.js](https://github.com/mozilla/pdf.js) 6.5.438 | `app/static/pdfjs` | Apache-2.0; its fonts, colour profiles and WebAssembly modules have licences of their own beside them |
| [KaTeX](https://github.com/KaTeX/KaTeX) 0.19.1 | `app/static/katex` | MIT |
| [markdown-it](https://github.com/markdown-it/markdown-it) 15.1.1 | `app/static/markdown-it` | MIT |
| [Inter Tight](https://github.com/rsms/inter-tight) | `app/fonts`, `nextstack/web/public` | [SIL Open Font License 1.1](app/fonts/OFL.txt) |

## Installed or downloaded

The ready image contains these parts, except PostgreSQL and Caddy, which have images of their own. The licences of the Python packages lie beside them in `/opt/venv`, those of the interface in `/srv/blacklodge/licences`, those of the system in `/usr/share/doc`. The text of Apache-2.0 is in `app/static/pdfjs/LICENSE`.

| Part | Licence |
|---|---|
| Python packages: FastAPI, SQLAlchemy, Alembic, ONNX Runtime | MIT |
| Python packages: Uvicorn, HTTPX, pypdf | BSD-3-Clause |
| Python packages: cryptography | Apache-2.0 or BSD-3-Clause |
| Python packages: tokenizers | Apache-2.0 |
| Python packages: psycopg | LGPL-3.0 |
| React, Vite | MIT |
| TypeScript | Apache-2.0 |
| [all-MiniLM-L6-v2](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2), the [ONNX version](https://huggingface.co/Xenova/all-MiniLM-L6-v2) | Apache-2.0 |
| PostgreSQL, pgvector | PostgreSQL License |
| Caddy | Apache-2.0 |
