#!/bin/bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
[[ -f "$ROOT/tools/node_modules/@bytedance/doubao-cli/scripts/install.cjs" ]] || { printf 'Run npm ci in tools first\n' >&2; exit 1; }
node -e 'const root=process.argv[1]; require(root+"/tools/node_modules/@bytedance/doubao-cli/scripts/install.cjs").install(undefined, root+"/var/agent-home/Library/Application Support/doubao_cli/app").catch(error=>{console.error(error);process.exit(1)})' "$ROOT"
