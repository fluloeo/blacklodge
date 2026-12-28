# Security

## Reporting a vulnerability

Please do not open a public issue. Use **Security → Report a vulnerability** in this repository: only the maintainer sees the report. Say what you did, what happened and what you expected. A small example helps a lot.

If that button is not there, open an issue that says only that you have found something and need a private channel, without any details.

Only the latest version gets fixes.

## What to know when you run it

- **`nextstack/dev_server.py` has no sign-in.** It listens on `127.0.0.1`. Do not open it to the network.
- **Keep `.env` and the backups private.** `.env` holds the passwords and the key that seals the Notion tokens of teams. A backup made by `make backup` contains everything that the teams have.
- **Teams are kept apart in the database.** The API works under a role without ownership and refuses to start under one that could pass by row-level security.
- **Presentations are HTML from people and agents.** They run in a sandboxed frame without access to the site. Keep the headers of the API when you put another proxy in front of it.
- **Limits on requests** are not a part of `compose.yaml`. If the site is open to the internet, put them in front of it.
