#!/bin/sh
# Write .env from .env.example with random passwords. An existing .env is never touched.
set -eu
cd "$(dirname "$0")/.."
[ ! -e .env ] || { echo ".env is already here and stays as it is"; exit 0; }
umask 077
while IFS= read -r line; do
  case "$line" in
    ENCRYPTION_KEY=) echo "$line$(openssl rand -base64 32)" ;;
    POSTGRES_PASSWORD=|DB_*_PASSWORD=) echo "$line$(openssl rand -hex 24)" ;;
    *) printf '%s\n' "$line" ;;
  esac
done < .env.example > .env
echo "Wrote .env. Fill in SITE_DOMAIN and the Notion keys, then run: make up"
