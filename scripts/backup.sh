#!/bin/bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
if [[ -n "${PG_BIN:-}" ]]; then export PATH="$PG_BIN:$PATH"; elif [[ -d /opt/homebrew/opt/postgresql@14/bin ]]; then export PATH="/opt/homebrew/opt/postgresql@14/bin:$PATH"; fi
STAMP="$(date +%Y%m%d-%H%M%S)"
DEST="$ROOT/var/backups/$STAMP"
URL="${YANXU_DATABASE_URL:-postgresql+psycopg://zhaoxiang@127.0.0.1:5432/yanxu}"
URL="${URL/postgresql+psycopg:/postgresql:}"
mkdir -p "$DEST"
pg_dump --format=custom --no-owner --no-privileges --file="$DEST/yanxu.dump" "$URL"
tar -czf "$DEST/artifacts.tgz" -C "$ROOT/var" versions
(
  cd "$DEST"
  shasum -a 256 yanxu.dump artifacts.tgz > SHA256SUMS
)
printf '%s\n' "$DEST"
