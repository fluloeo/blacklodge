#!/bin/sh
# Run all Python tests on a PostgreSQL of their own, or the browser checks. The container is deleted at the end.
#   sh docker/test_db.sh [python [-m tests.browser …]]
set -eu
cd "$(dirname "$0")/.."
python=${1:-python3}
[ $# = 0 ] || shift
name=blacklodge-test-$$
docker run --rm -d --name "$name" -e POSTGRES_PASSWORD=test-admin -e POSTGRES_DB=blacklodge_test -p 127.0.0.1::5432 pgvector/pgvector:0.8.2-pg16 >/dev/null
trap 'docker stop "$name" >/dev/null' EXIT INT TERM
# the image starts the server twice: over the network it answers only the second time
until docker exec "$name" pg_isready -q -h 127.0.0.1 -U postgres -d blacklodge_test; do sleep 1; done
at=$(docker port "$name" 5432/tcp | head -n 1)
sql() { docker exec -i "$name" psql -q -h 127.0.0.1 -v ON_ERROR_STOP=1 "postgresql://postgres:test-admin@127.0.0.1/blacklodge_test" "$@"; }
sql -c "CREATE ROLE blacklodge_api LOGIN PASSWORD 'test-api'" -c "CREATE ROLE blacklodge_worker LOGIN PASSWORD 'test-worker'"
export BLACKLODGE_TEST_ADMIN_URL="postgresql://postgres:test-admin@$at/blacklodge_test"
export BLACKLODGE_MIGRATION_URL="postgresql+psycopg://postgres:test-admin@$at/blacklodge_test"
export BLACKLODGE_DATABASE_URL="postgresql://blacklodge_api:test-api@$at/blacklodge_test"
export BLACKLODGE_WORKER_DATABASE_URL="postgresql://blacklodge_worker:test-worker@$at/blacklodge_test"
"$python" -m alembic -c nextstack/alembic.ini upgrade head
cat nextstack/db_access.sql nextstack/worker_access.sql nextstack/dev_data.sql | sql
if [ $# = 0 ]; then "$python" -m unittest discover -s tests; else "$python" "$@"; fi
