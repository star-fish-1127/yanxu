#!/bin/bash
# 兼容入口：正式库模式。等价于 ./scripts/app.sh start --mode formal
set -euo pipefail
exec "$(cd "$(dirname "$0")" && pwd)/app.sh" start --mode formal "$@"
