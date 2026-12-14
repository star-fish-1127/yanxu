import hashlib
import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT.parent
baseline_path = ROOT / "evidence/baseline/original-assets.sha256.json"
baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
errors = []
for relative, expected in baseline.items():
    path = SOURCE / relative
    actual = hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None
    if actual != expected:
        errors.append({"path": relative, "expected": expected, "actual": actual})
result = {"verified_files": len(baseline) - len(errors), "total_files": len(baseline), "errors": errors, "passed": not errors}
output = Path(os.environ.get("YANXU_EVIDENCE_OUTPUT", str(ROOT / "evidence/tests/original-assets-final.json")))
output.parent.mkdir(parents=True, exist_ok=True)
output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print(json.dumps(result, ensure_ascii=False, indent=2))
if errors:
    raise SystemExit(1)
