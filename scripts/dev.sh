#!/bin/sh
# Unified development and operations entry. All implementation stays in existing scripts.
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
exec "$ROOT/.venv/bin/python" "$ROOT/scripts/dev.py" "$@"
