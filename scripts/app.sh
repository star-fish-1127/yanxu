#!/bin/bash
# 研序统一启动入口。
#   ./scripts/app.sh start|stop|restart|status [--mode isolated|formal] [--port N]
# 端口与模式也可用环境变量：YANXU_PORT（默认 30170）、YANXU_MODE（默认 isolated）。
# isolated 使用隔离库与隔离运行目录，不动正式库；formal 才连正式库并执行迁移。
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PY="$ROOT/.venv/bin/python"
PORT="${YANXU_PORT:-30170}"
MODE="${YANXU_MODE:-isolated}"
ACTION="${1:-start}"; shift || true

while [[ $# -gt 0 ]]; do
  case "$1" in
    --port) PORT="$2"; shift 2 ;;
    --mode) MODE="$2"; shift 2 ;;
    start|stop|restart|status) ACTION="$1"; shift ;;
    *) printf 'Unknown argument: %s\n' "$1" >&2; exit 2 ;;
  esac
done

case "$MODE" in
  isolated) PIDFILE="$ROOT/var/run/app-$PORT.pid"; LOG="$ROOT/var/logs/app-$PORT.log" ;;
  formal)   PIDFILE="$ROOT/var/run/api-$PORT.pid"; LOG="$ROOT/var/logs/api-$PORT.log" ;;
  *) printf 'Unknown mode: %s (isolated|formal)\n' "$MODE" >&2; exit 2 ;;
esac
BASE="http://127.0.0.1:$PORT"
mkdir -p "$ROOT/var/run" "$ROOT/var/logs"

running_pid() { [[ -f "$PIDFILE" ]] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null && cat "$PIDFILE"; }

latest_run_dir() {
  ls -td "$ROOT"/var/e2e-phase1/*/ 2>/dev/null | head -1
}

start() {
  if pid="$(running_pid)"; then printf 'already running mode=%s port=%s pid=%s\n' "$MODE" "$PORT" "$pid"; return 0; fi
  if [[ "$MODE" == formal ]]; then
    (cd "$ROOT/backend" && export PYTHONPATH="$ROOT/backend" YANXU_VAR_DIR="${YANXU_VAR_DIR:-$ROOT/var}" YANXU_AGENT_HOME="${YANXU_AGENT_HOME:-$ROOT/var/agent-home}" \
      && "$ROOT/.venv/bin/alembic" upgrade head)
  fi
  pid="$("$PY" - "$ROOT" "$PORT" "$MODE" "$LOG" <<'PY'
import subprocess, sys
from pathlib import Path
root, port, mode, log = Path(sys.argv[1]), sys.argv[2], sys.argv[3], Path(sys.argv[4])
if mode == "isolated":
    run_dirs = sorted((p for p in (root / "var/e2e-phase1").glob("*/") if not (p/".test-owner.json").exists() and (p/"runtime.json").is_file()), key=lambda p: p.stat().st_mtime, reverse=True)
    cmd = [str(root / ".venv/bin/python"), "scripts/phase1_e2e_server.py", "--port", port, "--keep-runtime"]
    if run_dirs:
        cmd += ["--reuse", str(run_dirs[0].relative_to(root))]
else:
    cmd = [str(root / ".venv/bin/uvicorn"), "app.main:app", "--app-dir", str(root / "backend"),
           "--host", "127.0.0.1", "--port", port]
with log.open("a") as stream:
    p = subprocess.Popen(cmd, cwd=root, stdout=stream, stderr=stream, start_new_session=True)
print(p.pid)
PY
)"
  printf '%s' "$pid" >"$PIDFILE"
  for _ in $(seq 1 60); do
    [[ "$(curl -s -o /dev/null -w '%{http_code}' --max-time 2 "$BASE/api/v1/health" || true)" == "200" ]] && break
    sleep 1
  done
}

stop() {
  local pid
  pid="$(running_pid)" || { printf 'not running mode=%s port=%s\n' "$MODE" "$PORT"; return 0; }
  case "$(ps -p "$pid" -o command= 2>/dev/null || true)" in
    *"$ROOT"*) kill "$pid"; ;;
    *) printf 'Refused to stop unrelated pid=%s\n' "$pid" >&2; exit 1 ;;
  esac
  for _ in 1 2 3 4 5 6 7 8 9 10; do kill -0 "$pid" 2>/dev/null || break; sleep 0.5; done
  kill -0 "$pid" 2>/dev/null && kill -9 "$pid" 2>/dev/null || true
  rm -f "$PIDFILE"
  printf 'stopped mode=%s port=%s pid=%s\n' "$MODE" "$PORT" "$pid"
}

status() {
  local pid health
  pid="$(running_pid)" || { printf 'stopped mode=%s port=%s\n' "$MODE" "$PORT"; return 1; }
  health="$(curl -s -o /dev/null -w '%{http_code}' --max-time 3 "$BASE/api/v1/health" || true)"
  printf 'running mode=%s port=%s pid=%s url=%s health=%s\n' "$MODE" "$PORT" "$pid" "$BASE" "${health:-000}"
}

case "$ACTION" in
  start) start; status || true ;;
  stop) stop ;;
  restart) stop; start; status || true ;;
  status) status ;;
  *) printf 'Usage: %s start|stop|restart|status [--mode isolated|formal] [--port N]\n' "$0" >&2; exit 2 ;;
esac
