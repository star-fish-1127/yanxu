import hashlib
import json
import sys
from pathlib import Path

import psycopg


def digest(path: Path) -> str:
    value = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(chunk)
    return value.hexdigest()


url = sys.argv[1].replace("postgresql+psycopg:", "postgresql:")
root = Path(sys.argv[2]).resolve()
with psycopg.connect(url) as conn:
    with conn.cursor() as cur:
        cur.execute("SELECT version_id, relative_path, sha256 FROM artifact ORDER BY version_id, relative_path")
        rows = cur.fetchall()
        cur.execute("SELECT (SELECT count(*) FROM research_version), (SELECT count(*) FROM artifact), (SELECT count(*) FROM job)")
        counts = cur.fetchone()
errors = []
for version_id, relative, expected in rows:
    path = (root / "versions" / str(version_id) / relative).resolve()
    try:
        path.relative_to(root)
    except ValueError:
        errors.append({"path": relative, "error": "path_escape"})
        continue
    if not path.is_file() or path.is_symlink() or digest(path) != expected:
        errors.append({"path": relative, "error": "missing_or_hash_mismatch"})
result = {"database_counts": {"versions": counts[0], "artifacts": counts[1], "jobs": counts[2]}, "verified_artifacts": len(rows) - len(errors), "errors": errors, "passed": not errors}
print(json.dumps(result, ensure_ascii=False, indent=2))
if errors:
    raise SystemExit(1)
