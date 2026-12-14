#!/usr/bin/env python3
"""Run all uncached three-model matrices sequentially to avoid resource contention."""
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT / "evidence/phase1-20261213-r1"
summary = EVIDENCE / "a06-three-model-matrix.log"
results = []
with summary.open("w", encoding="utf-8") as aggregate:
    for model in ("income", "cyclical", "growth"):
        log = EVIDENCE / f"a06-{model}.log"
        print(f"START {model}: 3 scenarios + 25 heatmap cells + 4 independent corners", flush=True)
        aggregate.write(f"START {model}\n")
        aggregate.flush()
        try:
            with log.open("w", encoding="utf-8") as stream:
                completed = subprocess.run([str(ROOT / ".venv/bin/python"), "-m", "pytest",
                    "tests/test_round3_simulations.py", "-k", model, "-vv", "-s"],
                    cwd=ROOT / "backend", stdout=stream, stderr=subprocess.STDOUT, timeout=3600)
            content = log.read_text(encoding="utf-8", errors="replace")
            passed = 1 if re.search(r"\b1 passed\b", content) and completed.returncode == 0 else 0
            results.append((model, completed.returncode, passed, None))
        except subprocess.TimeoutExpired:
            results.append((model, 124, 0, "3600s timeout"))
        line = f"RESULT {results[-1]}"
        print(line, flush=True)
        aggregate.write(line + "\n")
        aggregate.flush()
        if results[-1][1] != 0:
            break
    total = sum(item[2] for item in results)
    aggregate.write(f"TOTAL: {total} passed; failed={sum(item[1] != 0 for item in results)}\n")
    aggregate.flush()
print(f"TOTAL: {total} passed", flush=True)
sys.exit(0 if total == 3 else 1)
