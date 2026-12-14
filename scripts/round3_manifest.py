"""Build the final round-three deliverable and evidence hash manifest."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT / "evidence/round3"

DELIVERABLES = [
    "docs/17-round3-remediation.md",
    "docs/18-round3-test-report.md",
    "docs/19-round3-acceptance.md",
    "docs/20-external-cli-status.md",
    "tests/execution-round3-2026-12-13.csv",
    "tests/cases.md",
    "docs/research-result.schema.json",
    "scripts/round3_acceptance.py",
    "scripts/round3_manifest.py",
    "scripts/round3_formal_smoke.py",
    "scripts/round3_e2e_server.py",
    "scripts/run_round3_browser_final.sh",
    "backend/app/services/draft_service.py",
    "backend/app/services/research_service.py",
    "backend/app/services/job_service.py",
    "backend/app/services/skill_service.py",
    "backend/app/services/report_strategy.py",
    "backend/app/api/simulations.py",
    "backend/app/api/securities.py",
    "backend/app/api/versions.py",
    "backend/app/api/jobs.py",
    "backend/app/worker.py",
    "backend/app/models.py",
    "backend/app/schemas.py",
    "backend/alembic/versions/20261213_0003_independent_review_details.py",
    "backend/tests/test_round3_regressions.py",
    "backend/tests/test_round3_units.py",
    "backend/tests/test_round3_concurrency.py",
    "backend/tests/test_round3_workflows.py",
    "backend/tests/test_round3_simulations.py",
    "backend/tests/test_round3_report_adapters.py",
    "frontend/src/views/NewResearch.vue",
    "frontend/src/views/ModelWorkbench.vue",
    "frontend/src/views/ResearchDetail.vue",
    "frontend/src/views/PoolView.vue",
    "frontend/src/views/ArchivesView.vue",
    "frontend/src/format.ts",
    "frontend/src/format.spec.ts",
    "frontend/e2e/round3.spec.ts",
    "frontend/e2e/round3-legacy.spec.ts",
    "frontend/e2e/round3-pool.spec.ts",
    "frontend/playwright.round3.config.ts",
    "frontend/playwright.round3-legacy.config.ts",
    "frontend/playwright.round3-pool.config.ts",
]


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def entry(path: Path) -> dict:
    return {"path": path.relative_to(ROOT).as_posix(), "bytes": path.stat().st_size, "sha256": digest(path)}


def main() -> None:
    summary_path = EVIDENCE / "acceptance-summary.json"
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    files = [entry(ROOT / relative) for relative in DELIVERABLES]
    evidence_files = []
    for path in sorted(EVIDENCE.rglob("*")):
        if path.is_file() and path.name != "manifest.json":
            evidence_files.append(entry(path))
    manifest = {
        "round": 3,
        "date": "2026-12-13",
        "acceptance": summary,
        "deliverables_and_code": files,
        "evidence": evidence_files,
        "original_assets": json.loads((EVIDENCE / "original-assets-final.json").read_text(encoding="utf-8")),
        "formal_artifacts": json.loads((EVIDENCE / "formal-artifact-hashes-final.json").read_text(encoding="utf-8")),
        "notes": [
            "Original tests/cases.md is included by hash and was not rewritten.",
            "Controlled fixtures are not real Doubao results; T06/T11/T23 remain externally blocked.",
            "T30/T31 remain the original P1 cases and were not executed.",
            "Earlier failure logs are retained alongside final passing logs.",
        ],
    }
    (EVIDENCE / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"deliverables_and_code": len(files), "evidence_files": len(evidence_files)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
