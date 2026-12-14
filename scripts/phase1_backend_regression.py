#!/usr/bin/env python3
"""Run the affected backend regression in isolated, timeout-bounded pytest processes."""
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
EVIDENCE = ROOT / "evidence/phase1-20261213-r1"
EXCLUDED = {"test_external_cli.py", "test_round3_simulations.py", "test_phase1_snapshots.py"}
files = sorted(path for path in (BACKEND / "tests").glob("test_*.py") if path.name not in EXCLUDED)


def run(path):
    log = EVIDENCE / f"backend-{path.stem}.log"
    command = [str(ROOT / ".venv/bin/python"), "-m", "pytest", f"tests/{path.name}", "-m", "not external", "-vv"]
    try:
        with log.open("w", encoding="utf-8") as stream:
            result = subprocess.run(command, cwd=BACKEND, stdout=stream, stderr=subprocess.STDOUT, timeout=900)
        content = log.read_text(encoding="utf-8", errors="replace")
        passed = sum(int(value) for value in re.findall(r"(\d+) passed", content))
        return path.name, result.returncode, passed, None
    except subprocess.TimeoutExpired:
        return path.name, 124, 0, "900s timeout"


results = []
with ThreadPoolExecutor(max_workers=4) as pool:
    futures = {pool.submit(run, path): path for path in files}
    for future in as_completed(futures):
        result = future.result()
        results.append(result)
        print(f"{result[0]}: exit={result[1]}, passed={result[2]}, error={result[3]}", flush=True)

total = sum(item[2] for item in results)
failed = [item for item in results if item[1] != 0]
print(f"TOTAL: {total} passed across {len(files)} files; {len(failed)} files failed", flush=True)
for item in sorted(results):
    print(f"RESULT {item}", flush=True)
sys.exit(1 if failed else 0)
