#!/bin/bash
# Run the real long browser chain outside the agent task-time budget.
set -u
ROOT="/Users/zhaoxiang/Documents/project/投资/investment-app"
PY="$ROOT/.venv/bin/python"
"$PY" -c "import time,httpx; c=httpx.Client(base_url='http://127.0.0.1:8001',timeout=3)
for _ in range(90):
 try:
  assert c.get('/api/v1/health').json()['status']=='ok'; c.post('/api/v1/auth/session'); assert c.get('/api/v1/securities?q=98765').json()['candidates']==[]; print('fresh isolated instance ready'); break
 except Exception: time.sleep(1)
else: raise SystemExit('not ready')"
ready=$?
if [ "$ready" -ne 0 ]; then printf '%s\n' "$ready" > "$ROOT/var/round3-browser.exit"; exit "$ready"; fi
cd "$ROOT/frontend" || exit 1
export PLAYWRIGHT_BROWSERS_PATH="$ROOT/var/playwright-browsers"
YANXU_E2E_EVIDENCE="../evidence/round3/e2e" npx playwright test --config=playwright.round3.config.ts > "../evidence/round3/e2e/browser-run.log" 2>&1
code=$?
if [ "$code" -ne 0 ]; then printf '%s\n' "$code" > "$ROOT/var/round3-browser.exit"; exit "$code"; fi
YANXU_E2E_EVIDENCE="../evidence/round3/e2e/pool-final" npx playwright test --config=playwright.round3-pool.config.ts > "../evidence/round3/e2e/pool-final.log" 2>&1
code=$?
printf '%s\n' "$code" > "$ROOT/var/round3-browser.exit"
exit "$code"
