#!/bin/bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
if [[ -n "${PG_BIN:-}" ]]; then export PATH="$PG_BIN:$PATH"; elif [[ -d /opt/homebrew/opt/postgresql@14/bin ]]; then export PATH="/opt/homebrew/opt/postgresql@14/bin:$PATH"; fi
if [[ $# -ne 3 ]]; then
  printf 'Usage: %s BACKUP_DIR TARGET_DATABASE_URL NEW_ARTIFACT_DIR\n' "$0" >&2
  exit 2
fi
BACKUP="$1"
URL="${2/postgresql+psycopg:/postgresql:}"
DEST="$3"
[[ -f "$BACKUP/yanxu.dump" && -f "$BACKUP/artifacts.tgz" ]] || { printf 'Backup files missing\n' >&2; exit 1; }
[[ ! -e "$DEST" ]] || { printf 'Refusing to overwrite existing artifact directory: %s\n' "$DEST" >&2; exit 1; }
pg_restore --exit-on-error --no-owner --no-privileges --dbname="$URL" "$BACKUP/yanxu.dump"
mkdir -p "$DEST"
tar -xzf "$BACKUP/artifacts.tgz" -C "$DEST"
"$ROOT/.venv/bin/python" "$ROOT/scripts/verify_restore.py" "$2" "$DEST"
