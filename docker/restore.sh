#!/bin/sh
# Put a copy made by `make backup` into a new site. A site that people have used already is not touched.
#   sh docker/restore.sh backups/<time> [keep|drop]     drop: the passkeys of the copy stay out. Without a word it asks
#   sh docker/restore.sh --open                         people have been looked through: the site opens, what was there before is deleted
#   sh docker/restore.sh --back                         or the site from before the restore returns, also after one that was cut off
# The copy is unpacked and checked aside. Then the database, the sign-in and the files change places, and every part of the site does
# a small piece of its work with them. A failure puts everything back. The site stays closed to visitors until --open: only people
# know who has been removed or blocked since the copy was made.
set -eu
cd "$(dirname "$0")/.."
from=${1:-}
passkeys=${2:-}
case "$from" in
  --back|--open) ;;
  *)
    for name in database.dump auth.db files.tar; do
      [ -s "$from/$name" ] || { echo "Which copy? There is no ${from:-backups/<time>}/$name" >&2; exit 1; }
    done
    [ -f .env ] || { echo "Put the .env of that site here first: it has the key of the Notion tokens" >&2; exit 1; }
    case "$passkeys" in ''|keep|drop) ;; *) echo "passkeys: keep or drop" >&2; exit 1 ;; esac ;;
esac
. docker/lock.sh
data() { docker compose run --rm --no-deps -T data "$1"; }
sql() { docker compose exec -T db psql -v ON_ERROR_STOP=1 -U postgres -d postgres -qAt "$@"; }
refuse() { echo "$1. Restore into a new site. Nothing has been changed" >&2; exit 1; }

# The functions below also run after a failure, where `set -e` does not work: every step says itself that it did not succeed.
databases() { sql -c "SELECT datname FROM pg_database WHERE datname LIKE 'blacklodge%' ORDER BY 1"; }
swap() {         # the database $1 becomes blacklodge, and the present one becomes $2: both or none
  sql -c "SELECT count(pg_terminate_backend(pid)) FROM pg_stat_activity WHERE datname IN ('blacklodge', '$1')" >/dev/null &&
    sql -c "BEGIN; ALTER DATABASE blacklodge RENAME TO $2; ALTER DATABASE $1 RENAME TO blacklodge; COMMIT"
}
close() {        # without its container the proxy does not come back by itself, whatever is started or restarted
  docker compose rm --stop --force proxy && docker compose stop api worker auth
}
put_back() {
  there=$(databases) || return 1
  exchanged=
  case " $(echo $there) " in *" blacklodge_before "*)
    exchanged=1
    # The files go back after the database. Without them the site has been opened with the copy already.
    [ "$(data unfinished </dev/null)" = yes ] || { echo "The site has been opened with this copy. To finish: sh docker/restore.sh --open" >&2; return 1; } ;;
  esac
  close || return 1
  [ -z "$exchanged" ] || swap blacklodge_before blacklodge_restored || return 1
  sql -c "DROP DATABASE IF EXISTS blacklodge_restored WITH (FORCE)" || return 1
  data back </dev/null
}
whereabouts() {
  echo "The databases: $(databases | tr '\n' ' ')" >&2
  data left </dev/null >&2
}
works() {        # says what does not. Nothing here comes from outside, so it also works while the site is closed
  docker compose run --rm -T -e BLACKLODGE_RESTORE=1 setup </dev/null || { echo "! The tables could not be brought up to date" >&2; return 1; }
  docker compose up --detach --no-deps auth api worker || return 1
  # Who is in which teams, by the database. The same must come out through the sign-in and the API.
  sql -d blacklodge -c "SELECT m.user_id || ' ' || string_agg(m.workspace_id::text, ' ') FROM memberships m
    WHERE m.active AND NOT EXISTS (SELECT 1 FROM blocked_accounts b WHERE b.user_id = m.user_id) GROUP BY m.user_id" > "$list" || return 1
  docker compose exec -T auth python docker/check_site.py < "$list" || return 1
  file=$(sql -d blacklodge -c "SELECT workspace_id || '/' || name FROM library_files LIMIT 1") || return 1
  [ -z "$file" ] || docker compose exec -T api head -c 1 "/data/files/$file" >/dev/null || { echo "! The API cannot read the files" >&2; return 1; }
  worker_works || { echo "! The background worker does not do its work" >&2; return 1; }
  docker compose run --rm --no-deps -T proxy caddy validate --config /etc/caddy/Caddyfile </dev/null >"$list" 2>&1 ||
    { tail -n 5 "$list" >&2; echo "! The settings of the proxy are wrong" >&2; return 1; }
}
worker_works() { # a small real job: forget a file that is not there. It touches the database and the folder with files
  team=$(sql -d blacklodge -c "SELECT id FROM workspaces LIMIT 1") || return 1
  if [ -z "$team" ]; then sleep 3; docker compose ps --services --status running | grep -qx worker; return; fi
  job=$(sql -d blacklodge -c "INSERT INTO background_jobs (workspace_id, requested_by, queue, kind, object_key, dedup_key, payload, priority, max_attempts)
    VALUES ('$team', 'restore', 'indexing', 'remove_file', 'restore-check', gen_random_uuid()::text, '{}', 100, 1) RETURNING id") || return 1
  state= tries=0
  while [ $tries -lt 90 ]; do
    state=$(sql -d blacklodge -c "SELECT state FROM background_jobs WHERE id = $job") || return 1
    case "$state" in succeeded|failed|superseded) break ;; esac
    tries=$((tries + 1)); sleep 1
  done
  sql -d blacklodge -c "DELETE FROM background_jobs WHERE id = $job" || return 1
  [ "$state" = succeeded ]
}
opens() {        # the proxy runs and has read its settings
  docker compose up --detach --no-deps proxy || return 1
  tries=0
  until docker compose exec -T proxy wget -q -O /dev/null http://127.0.0.1:2019/config/ 2>/dev/null; do
    tries=$((tries + 1)); [ $tries -lt 20 ] || return 1
    sleep 1
  done
}

list=$(mktemp)
trap 'rm -f "$list"' EXIT
docker image inspect blacklodge:local >/dev/null 2>&1 || docker compose build api      # a small server gets its image from elsewhere
docker compose up --detach --wait db
case "$from" in
  --back)
    put_back || { echo "! It could not be put back whole. Nothing else is deleted" >&2; whereabouts; exit 1; }
    docker compose up --detach
    echo "The site from before the restore is back."
    exit ;;
  --open)
    databases | grep -qx blacklodge_before || { echo "There is no copy that waits to be opened. After a restore that was cut off: sh docker/restore.sh --back" >&2; exit 1; }
    works || { echo "The site does not work with this copy, so it stays closed: make logs. To return: sh docker/restore.sh --back" >&2; exit 1; }
    opens || { docker compose logs --tail 5 proxy >&2; docker compose rm --stop --force proxy
      echo "The site does not open, see above. What was there before is kept. Then again: sh docker/restore.sh --open" >&2; exit 1; }
    # People come in from here on, so there is no way back any more.
    data done </dev/null && sql -c "DROP DATABASE IF EXISTS blacklodge_before WITH (FORCE)" ||
      { echo "The site is open, but what was there before the restore is not deleted. To finish: sh docker/restore.sh --open" >&2; exit 1; }
    echo "The site is open. Everybody signs in again and connects their agents again. Look at a PDF, a document and the pages of Notion."
    exit ;;
esac

if [ "$(data unfinished </dev/null)" = yes ] || databases | grep -qx blacklodge_before; then
  echo "An earlier restore is not finished. To return to the site from before it: sh docker/restore.sh --back" >&2
  ! databases | grep -qx blacklodge_before || echo "To open the site with that copy: sh docker/people.sh, and then sh docker/restore.sh --open" >&2
  whereabouts; exit 1
fi
unused() {
  if [ -n "$(sql -d blacklodge -c "SELECT to_regclass('public.workspaces')")" ]; then
    teams=$(sql -d blacklodge -c "SELECT count(*) FROM workspaces")
    [ "$teams" = 0 ] || refuse "This site already has teams: $teams"
  fi
  data empty </dev/null || refuse "The copy is not put in"
}
unused

# A passkey that was removed after the copy was made would work again. Only people can know whether there is one.
keys=$(data passkeys < "$from/auth.db")
if [ -n "$keys" ] && [ -z "$passkeys" ]; then
  printf 'Passkeys in this copy:\n%s\n' "$keys"
  passkeys=drop
  if [ -t 0 ]; then
    printf 'If one of them was removed or lost after the copy was made, it would work again. Let them all in? [y/N] '
    read -r answer || answer=
    case "$answer" in y|Y|yes) passkeys=keep ;; esac
  fi
fi

running=$(docker compose ps --services --status running | grep -xE "api|worker|auth|proxy" || true)
changing=
undo() {
  code=$?
  if [ "$code" = 0 ]; then rm -f "$list"; return 0; fi
  trap '' HUP INT TERM
  set +e
  if [ -n "$changing" ] && ! put_back; then
    echo "! Not restored, and the site from before is not back whole. It is closed, and nothing else is deleted." >&2
    whereabouts
    echo "When the reason above is gone: sh docker/restore.sh --back" >&2
  elif [ -n "$running" ] && ! docker compose up --detach --no-deps $running; then
    echo "! Not restored. The data are as they were, but the site does not start: make logs" >&2
  else
    echo "Not restored, the site is as it was. When the reason above is gone, run the same command again." >&2
  fi
  rm -f "$list"
}
trap undo EXIT
trap 'exit 1' HUP INT TERM
docker compose exec -T db pg_restore --data-only --table=library_files --file=- < "$from/database.dump" > "$list"
docker compose run --rm -T setup </dev/null        # the roles of the database
close
unused          # once more: somebody may have come in meanwhile, and from here on nobody can
changing=1
{ cat "$list"; echo "== files"; cat "$from/files.tar"; } | data stage
data stage-sign-in < "$from/auth.db"
[ "$passkeys" != drop ] || data drop-passkeys </dev/null
sql -c "DROP DATABASE IF EXISTS blacklodge_restored WITH (FORCE)" -c "CREATE DATABASE blacklodge_restored OWNER blacklodge_owner TEMPLATE template0"
docker compose exec -T db pg_restore -U postgres --exit-on-error --single-transaction --dbname blacklodge_restored < "$from/database.dump"
# What was closed after the copy was made must not open again: agents connect anew, invitations and keys are given anew.
sql -1 -d blacklodge_restored -c "SET LOCAL session_replication_role = replica" -c "DELETE FROM invitations WHERE used_at IS NULL" \
  -c "UPDATE team_keys SET revoked_at = now() WHERE used_at IS NULL AND revoked_at IS NULL" -c "UPDATE mcp_grants SET revoked_at = now() WHERE revoked_at IS NULL"
data switch </dev/null
swap blacklodge_restored blacklodge_before
works || { echo "The site does not work with this copy" >&2; docker compose logs --tail 20 auth api worker >&2; exit 1; }
echo
echo "The copy is in its place and works. The site is closed to visitors until you open it."
if [ -n "$keys" ] && [ "$passkeys" = drop ]; then
  echo "The passkeys of the copy were left out: people sign in with Notion and add them anew, the administrator first (docs/self-hosting.md)."
fi
sh docker/people.sh list
cat <<'END'

Whoever was removed, blocked or lost rights after the copy was made is back as they were then. Look through the list.
  sh docker/people.sh            the list again, and how to correct it
  sh docker/restore.sh --open    everybody here is right: open the site. What was there before the restore is deleted
  sh docker/restore.sh --back    return to the site from before the restore
END
