# Self-hosting

One server with Docker and 1 GB of memory is enough: the image comes ready, for x86-64 and ARM. [Deployment](deployment.md) helps to choose the server.

You will need:

- a domain that points to the server, with ports 80 and 443 open;
- a Notion account. Everything in Notion used here is a part of its free plan.

## 1. Get the Notion keys

People sign in with Notion, so the site needs keys from your Notion account: a pair for the sign-in and a token of the main team. One more pair is optional and gives teams the button **Connect Notion**. [Notion keys](notion.md) shows how to get them, step by step.

## 2. Settings

```sh
make env
$EDITOR .env
```

`make env` makes the passwords and never touches an existing `.env`. Fill in:

| Setting | Value |
|---|---|
| `SITE_DOMAIN` | The address without `https://` |
| `NOTION_CLIENT_ID`, `NOTION_CLIENT_SECRET` | [Key 1](notion.md#key-1-sign-in): sign-in |
| `NOTION_TOKEN` | [Key 2](notion.md#key-2-the-main-team): the main team |
| `NOTION_APP_ID`, `NOTION_APP_SECRET` | [Key 3](notion.md#key-3-the-connect-notion-button), optional |
| `SITE_TIMEZONE` | The time zone of your teams, such as `Europe/Berlin`. It decides which day a meeting belongs to and what a time without a zone means for agents |
| `SITE_LANGUAGE` | `en` or `ru`: how the stages of meetings are named, “Meeting of 14 December” |
| `SITE_CONTACT` | Whom people write to: `@name` in Telegram, an e-mail or a page. Run `make up` after a change |

## 3. Start

```sh
make up
make logs     # Ctrl+C leaves the logs, not the site
```

Caddy obtains the certificate by itself. Open `https://<domain>` and sign in with Notion.

## 4. The first administrator and the first team

The administrator panel opens only for one passkey, and a new team needs a key from that panel. After the first sign-in the site says **You have no team yet**: this is right, the steps below make the first one.

1. Sign in with Notion as a person of the main workspace. In the menu under your name choose **Passkeys…** and add one.
2. On the server run `make passkeys`. It prints the ID, the name and the label of each passkey.
3. Put the ID into `ADMIN_PASSKEY_ID` in `.env` and run `make up`.
4. Sign out, sign in **with this passkey** and open `https://<domain>/admin`.
5. Issue a team key there. Then choose **Create team** in the menu of teams and enter the key.
6. Invite people in **Members**. An invitation works for 48 hours.

By default a team may have 8 people and 1 GB of files. The limits are changed in the panel.

## When somebody leaves or loses a device

- **A lost device.** Its owner opens the menu under the name → **Passkeys…**, removes the passkey of that device and presses **Sign out other devices**. A session lasts up to 90 days otherwise.
- **Somebody leaves the main Notion workspace.** The site asks Notion for the list of its members every 10 minutes. When Notion does not answer, people who are signed in go on by the last list for up to 6 hours. In teams they stay until they are removed in **Members**.
- **At once.** The administrator blocks the account in `/admin`: all its sessions are closed and it cannot sign in. Without the panel the same is done on the server: `make people` shows everybody, `sh docker/people.sh block <person>` blocks.

## Backups

```sh
make backup
```

It writes the database, the sign-in and the files to `backups/<time>`. The site keeps working; only indexing and the cleaning of old files wait. Every file is compared with the database, the sign-in is checked too, and a copy that is not whole is not kept: then the command ends with an error, so watch for it in cron. Copies and restores never run at the same time: the second one ends at once and changes nothing.

Copy that folder **and `.env`** to another place: without `ENCRYPTION_KEY` teams have to connect Notion again. The backup is not encrypted, so encrypt it before it leaves the server, for example with a password that you keep elsewhere:

```sh
tar -cz backups/<time> .env | gpg --symmetric --output site-<time>.tar.gz.gpg
gpg --decrypt site-<time>.tar.gz.gpg | tar -xz      # on the new server
```

To restore it on a new server, download this repository, put `.env` and the folder back and run:

```sh
make restore from=backups/<time>
```

The copy is unpacked and checked beside the present data. Then the database, the sign-in and the files change places, and every part does a small piece of its work with them: the sign-in, the API, the background worker, the proxy. If anything fails, the site is put back as it was: remove the reason and run the same command again. A site that already has teams, accounts or files is refused and not changed.

**The site stays closed to visitors until you open it**, also after a restart of the server or `make up`. A copy knows nothing about what happened after it was made, so whoever was removed, blocked or lost rights later is back as they were. Look through the list and correct it:

```sh
make people                                            # teams, roles, blocked accounts, passkeys
sh docker/people.sh remove <person> <team>             # the IDs are in the list
sh docker/people.sh role <person> <team> member        # or admin, curator, owner
sh docker/people.sh block <person>
sh docker/people.sh close <team>                       # a team that was deleted later
```

Then finish in one of two ways:

```sh
sh docker/restore.sh --open      # opens the site; the state from before the restore is deleted
sh docker/restore.sh --back      # returns to that state, also after a power cut in the middle
```

The rest closes by itself: everybody signs in again and connects their agents again, and unused invitations and team keys stop working. The command lists the passkeys of the copy and asks whether all of them may work again: one that was removed or lost later would. Without a yes they are left out, people sign in with Notion and add them anew, and the administrator is [chosen again](#4-the-first-administrator-and-the-first-team). In a script add `passkeys=keep` or `passkeys=drop`. Pages of Notion that a team has closed since are open again too: its owner looks at them in the tab **Notion** → **Pages…**.

Try it once before you need it. Then open a PDF, a presentation and an older version of a document, and sign in.

## Updates

```sh
make backup
git pull
make up
```

`git pull` brings the number of the new image, and `make up` downloads it. The tables are brought up to date at the start. There is no way back to older tables except the backup.
