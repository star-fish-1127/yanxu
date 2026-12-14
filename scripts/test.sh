#!/bin/sh
# L1 quick / L2 incremental (default) / L3 special / L4 full.
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
exec "$ROOT/.venv/bin/python" "$ROOT/scripts/test_runner.py" "$@"
