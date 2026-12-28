#!/bin/sh
# Copy the site into ./backups/<time>: the database, the sign-in and the files. The site keeps working.
# A folder with a usual name is always a whole copy: it gets that name only after every file has been checked.
set -eu
umask 077
cd "$(dirname "$0")/.."
. docker/lock.sh
now=$(date +%Y%m%d-%H%M%S)
part=
waits=backups/.worker-waits      # the worker was stopped for a copy. The mark stays when the copy is cut off, and the next one starts the worker
rm -rf backups/unfinished-*      # what a copy that was cut off has left
finish() {
  code=$?
  trap '' HUP INT TERM
  [ -z "$part" ] || rm -rf "$part"
  if [ -e $waits ]; then
    if docker compose start worker >/dev/null; then rm -f $waits; else echo "! The worker does not start again: make logs" >&2; code=1; fi
  fi
  exit "$code"
}
trap finish EXIT
trap 'exit 1' HUP INT TERM
part=$(mktemp -d backups/unfinished-XXXXXX)
[ ! -e "backups/$now" ]
# The worker deletes files that no paper uses any more. It waits, so that nothing the database names disappears before it is copied.
if docker compose ps --services --status running | grep -qx worker; then : > $waits; docker compose stop worker >/dev/null; fi
docker compose exec -T db pg_dump -U postgres --format=custom blacklodge > "$part/database.dump"
docker compose exec -T auth python -c "
import sqlite3, sys
source = sqlite3.connect('file:/data/auth/auth.db?mode=ro', uri=True)
sys.stdout.buffer.write(source.serialize())" > "$part/auth.db"
docker compose exec -T auth python docker/site_data.py sign-in < "$part/auth.db"      # not in the API: accounts are not its business
# What begins with a dot is an upload that is not finished, or a copy of a Notion page: that is read again.
docker compose exec -T api tar -C /data --exclude='files/.*' --exclude='files/*/.notion' -cf - files > "$part/files.tar"
docker compose exec -T db pg_restore --data-only --table=library_files --file=- < "$part/database.dump" > "$part/files.list"
{ cat "$part/files.list"; echo "== files"; cat "$part/files.tar"; } | docker compose exec -T api python docker/site_data.py check || {
  echo "This copy is not kept. If a team was deleted just now, run it again." >&2; exit 1; }
mv "$part" "backups/$now"
ls -lh "backups/$now"
echo "Keep it together with .env, somewhere else than this server."
