#!/bin/sh
set -eu

DB_PATH="${AVRIA_DB_PATH:-/data/avria.sqlite3}"
DB_DIR="$(dirname "$DB_PATH")"
mkdir -p "$DB_DIR"
chown avria:avria "$DB_DIR"
if [ -f "$DB_PATH" ]; then
    chown avria:avria "$DB_PATH"
fi

exec gosu avria "$@" --port "${PORT:-8000}"
