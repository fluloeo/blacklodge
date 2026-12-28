# Notion keys

blacklodge talks to Notion with keys that **you** create in your Notion account. They are free, and nobody else gets them. This page says which ones you need and where to click.

| Who | What | Needed? |
|---|---|---|
| The owner of the site | [Key 1. Sign-in](#key-1-sign-in) | Yes: people sign in with Notion |
| The owner of the site | [Key 2. The main team](#key-2-the-main-team) | Yes: the site checks who belongs to the team |
| The owner of the site | [Key 3. The Connect Notion button](#key-3-the-connect-notion-button) | No, but it is easier for teams |
| The owner of a team | [Pages of a team](#pages-of-a-team) | Only if the team wants its Notion pages on the site |

You need to be an owner of the Notion workspace. Everything is made on one page: [app.notion.com/developers/connections](https://app.notion.com/developers/connections). In all addresses below write your own domain instead of `<domain>`.

## Key 1. Sign-in

1. Press **New connection** and give it a name: people see it when they sign in.
2. Authentication method: **OAuth**.
3. Installable in: **Any workspace**. This cannot be changed later.
4. Redirect URI: `https://<domain>/auth/notion/callback`, exactly like this, without a slash at the end.
5. Allow it to read information about people, without e-mail addresses.
6. Create the connection and open the tab **Configuration**. Copy two values into `.env`:

```sh
NOTION_CLIENT_ID=...        # Client ID
NOTION_CLIENT_SECRET=...    # Client secret
```

## Key 2. The main team

1. Press **New connection** again, in the workspace of your main team.
2. Authentication method: **API token**.
3. Allow it to read information about people, without e-mail addresses.
4. Create it and copy the **API token** from the tab **Configuration**:

```sh
NOTION_TOKEN=...
```

Members of this workspace can add passkeys, and one of them becomes the [administrator](self-hosting.md#4-the-first-administrator-and-the-first-team).

## Key 3. The Connect Notion button

With this key the owner of a team connects its Notion in two presses. Without it they create and paste a token themselves.

1. Press **New connection**. Authentication method: **OAuth**, installable in: **Any workspace**.
2. Redirect URI: `https://<domain>/api/v2/notion/callback`. It is not the address of key 1.
3. Allow it to read, update and insert content, and to read information about people without e-mail addresses.
4. Copy the two values from the tab **Configuration**:

```sh
NOTION_APP_ID=...
NOTION_APP_SECRET=...
```

Run `make up` after every change of `.env`.

## Pages of a team

This is done on the site by the owner of the team, in the tab **Notion**, once for everybody. The page that Notion asks for at the sign-in is something else: the site does not use it, so people may choose any.

- **With the button.** Press **Connect Notion**, choose the pages in the window of Notion and allow access.
- **With a token.**
  1. On the page of [connections](https://app.notion.com/developers/connections) press **New connection**, authentication method **API token**.
  2. On the tab **Content access** press **Edit access** and select the pages that the site may read.
  3. On the tab **Configuration** copy the **API token** and paste it on the site.

Then choose which pages the team sees and which of them are read-only. A page that is not chosen stays closed for everybody, agents included. The exception is **Show new pages by themselves**: while it is on, every page that Notion gives to the connection later is opened to the team at once.

## When something does not work

| What you see | What to do |
|---|---|
| The sign-in page says that sign-in is not set up | One of `NOTION_CLIENT_ID`, `NOTION_CLIENT_SECRET` and `NOTION_TOKEN` is empty |
| Notion complains about the redirect URI | It must be the same letter by letter, with `https://` and your domain |
| Team membership cannot be verified | Key 2 may not read information about people, or the token was replaced |
| Notion is connected, but there are no pages | Give the connection access: **•••** on the page in Notion, then **Connections** |

## Keep them secret

- Keys belong in `.env` and nowhere else. Never put them into the repository, a chat or an issue.
- Tokens of teams are kept in the database, sealed with `ENCRYPTION_KEY`, and are never shown again.
- If a key has leaked, replace it on the same page of Notion and put the new one into `.env`.
