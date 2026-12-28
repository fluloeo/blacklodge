# Contributing

Thank you for looking into it. Small fixes are welcome as a pull request. For anything larger please open an issue first, so that we agree on the idea before you spend time on it.

## Before a pull request

1. `make install`, then `make format`, `make lint` and `make test`. If you have touched the server, run `make test-db` too (it needs Docker).
2. If you have touched the interface, run `make test-browser`: it builds the pages and presses every button in Chrome.
3. Look at your change in a browser ([how to run it](docs/development.md)), in the light and the dark theme and at the width of a phone.

## How we write code

- `make format` decides how the code looks, so there is nothing to argue about. When a rule of `make lint` is wrong in one place, the line says why it is switched off there.
- The simplest thing that works. A comment says *why*, not *what*.
- Nothing is overwritten silently. A change carries the revision it was made from, and the server answers 409 when it is an old one.
- Everything that a person can do on the site an agent can do through MCP. A new feature gets its tools in `nextstack/mcp_tools` at the same time.
- A migration is never edited after it has been released. A new table needs row-level security and a place in `CLOSED_TABLES` in `nextstack/api.py`.
- The interface is quiet: no outlines around text, no jumps, nothing disappears without a word.
- No secrets, names of real people or data of real teams, in tests as well.

By contributing you agree that your work is distributed under the [licence of the project](LICENSE) and that the maintainer may also offer it under other terms.
