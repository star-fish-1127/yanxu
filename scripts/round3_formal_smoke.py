"""Read-only final smoke against the formal API and existing formal artifacts."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import httpx
from sqlalchemy import select

from app.config import get_settings
from app.db import SessionLocal
from app.models import Artifact, Job, ResearchVersion

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT / "evidence/round3"
TARGETS = [
    "157b23f4-4a55-46bf-ab24-dfc426372003",
    "9ba23355-181d-4830-b62e-fabfd6de25a5",
    "f50e9e0e-579e-446f-b87a-b34641f62f2a",
]


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> None:
    smoke = []
    with httpx.Client(base_url="http://127.0.0.1:30170", timeout=30) as client:
        health = client.get("/api/v1/health")
        health.raise_for_status()
        assert health.json()["status"] == "ok"
        client.post("/api/v1/auth/session").raise_for_status()
        for version_id in TARGETS:
            response = client.get(f"/api/v1/versions/{version_id}")
            response.raise_for_status()
            detail = response.json()
            assert detail["status"] == "published"
            assert detail["summary"]["lights"]
            for light in detail["summary"]["lights"]:
                assert light["result"] and light["state"]
                assert light["as_of"] and light["asof"]
                assert light["note"]
                assert light["observed"] is not None and light["observed"] != ""
            page = client.get(f"/research/{version_id}")
            page.raise_for_status()
            smoke.append({
                "id": version_id,
                "status": detail["status"],
                "lights": detail["summary"]["lights"],
                "blocking_reasons": detail["summary"].get("blocking_reasons", []),
                "artifacts": len(detail["artifacts"]),
                "frontend_status": page.status_code,
            })
    (EVIDENCE / "formal-smoke-final.json").write_text(json.dumps(smoke, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    settings = get_settings()
    errors = []
    with SessionLocal() as db:
        versions = db.scalars(select(ResearchVersion)).all()
        artifacts = db.scalars(select(Artifact)).all()
        jobs = db.scalars(select(Job)).all()
        for artifact in artifacts:
            path = settings.var_dir / "versions" / str(artifact.version_id) / artifact.relative_path
            if not path.is_file():
                errors.append({"artifact": str(artifact.id), "error": "missing"})
            elif sha256(path) != artifact.sha256 or path.stat().st_size != artifact.size:
                errors.append({"artifact": str(artifact.id), "error": "hash_or_size_changed"})
        counts = {"versions": len(versions), "artifacts": len(artifacts), "jobs": len(jobs)}
    result = {"database_counts": counts, "verified_artifacts": len(artifacts) - len(errors), "errors": errors, "passed": not errors}
    (EVIDENCE / "formal-artifact-hashes-final.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"formal_smoke": len(smoke), "artifact_check": result}, ensure_ascii=False, indent=2))
    if errors:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
