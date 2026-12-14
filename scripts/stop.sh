#!/bin/bash
# 兼容入口：停止统一入口拉起的实例（隔离与正式模式都停）。
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
"$ROOT/scripts/app.sh" stop --mode isolated "$@" || true
"$ROOT/scripts/app.sh" stop --mode formal "$@" || true
