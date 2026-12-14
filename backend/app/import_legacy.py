import argparse
import json
import shutil
import uuid
from datetime import date, datetime, time, timezone, timedelta
from decimal import Decimal
from pathlib import Path

from sqlalchemy import select

from .catalog import CATALOG
from .config import APP_ROOT, get_settings
from .db import SessionLocal
from .models import (Artifact, Fact, Forecast, Holding, Quote, ResearchVersion, Security, SecurityAlias,
                     Signal, Source, Validation, Valuation)
from .services.identity import normalize_alias
from .services.jsonutil import json_default, sha256_file
from .services.research_service import research_summary, signal_rows
from .services.skill_service import SkillService

HK_TZ = timezone(timedelta(hours=8))


def ensure_catalog(db) -> None:
    for item in CATALOG:
        security = db.scalar(select(Security).where(Security.market == "HKEX", Security.code == item["code"], Security.counter == "HKD"))
        if not security:
            security = Security(code=item["code"], name=item["name"], issuer_id=uuid.uuid4(), is_demo=item["demo"], verified_at=datetime.now(timezone.utc))
            db.add(security)
            db.flush()
        aliases = {item["name"], *item["aliases"], item["code"], f"{item['code']}.HK", f"HK{item['code']}"}
        existing = set(db.scalars(select(SecurityAlias.normalized).where(SecurityAlias.security_id == security.id)).all())
        for alias in aliases:
            normalized = normalize_alias(alias)
            if normalized not in existing:
                db.add(SecurityAlias(security_id=security.id, alias=alias, normalized=normalized))
    db.commit()


def _copy_artifact(db, version, source: Path, destination: Path, kind: str):
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        if sha256_file(source) != sha256_file(destination):
            raise RuntimeError(f"目标成果冲突：{destination.name}")
    else:
        shutil.copyfile(source, destination)
    mime = {".json": "application/json", ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", ".md": "text/markdown", ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document"}.get(destination.suffix, "application/octet-stream")
    db.add(Artifact(version_id=version.id, kind=kind, relative_path=destination.name, sha256=sha256_file(destination), size=destination.stat().st_size, mime=mime))


def import_all() -> dict:
    settings = get_settings()
    root = settings.investment_root
    skills = SkillService()
    report = {"imported": [], "skipped": [], "original_hashes": {}, "counts": {}}
    original_paths = []
    for item in CATALOG:
        if item["folder"]:
            source_json = root / item["folder"] / f"{item['folder']}输入.json"
            original_paths.extend(skills.source_artifacts(source_json))
    report["original_hashes"] = {str(path.relative_to(root)): sha256_file(path) for path in original_paths}
    (APP_ROOT / "evidence/baseline/original-assets.sha256.json").write_text(json.dumps(report["original_hashes"], ensure_ascii=False, indent=2), encoding="utf-8")
    with SessionLocal() as db:
        ensure_catalog(db)
        for item in CATALOG:
            if not item["folder"]:
                continue
            source_json = root / item["folder"] / f"{item['folder']}输入.json"
            cfg = json.loads(source_json.read_text(encoding="utf-8"))
            content_hash = sha256_file(source_json)
            if db.scalar(select(ResearchVersion).where(ResearchVersion.content_hash == content_hash)):
                report["skipped"].append(item["folder"])
                continue
            security = db.scalar(select(Security).where(Security.code == item["code"], Security.counter == "HKD"))
            number = (db.scalar(select(ResearchVersion.number).where(ResearchVersion.security_id == security.id).order_by(ResearchVersion.number.desc()).limit(1)) or 0) + 1
            values = skills.recalc(Path(cfg["meta"]["output_path"]))
            summary = research_summary(cfg, values)
            as_of = date.fromisoformat(cfg["meta"]["asof"])
            version = ResearchVersion(security_id=security.id, number=number, kind="initial", as_of=as_of, status="published", inputs=cfg, model_version=f"{summary['model']}:skill-v1.1", skill_hash=skills.skill_hash(), content_hash=content_hash, summary=json.loads(json.dumps(summary, default=json_default)), comparison_basis=summary["comparison_basis"], published_at=datetime.now(timezone.utc))
            db.add(version)
            db.flush()
            destination = settings.var_dir / "versions" / str(version.id)
            for path in skills.source_artifacts(source_json):
                kind = "input_json" if path == source_json else "spec_json" if path.suffix == ".json" else path.suffix.lstrip(".")
                _copy_artifact(db, version, path, destination / path.name, kind)
            quote_source = Source(security_id=security.id, title="既有输入中的历史报价", url="", locator="inputs.price", published_at=as_of, sha256=content_hash, status="recorded")
            db.add(quote_source)
            db.flush()
            quote = Quote(security_id=security.id, quoted_at=datetime.combine(as_of, time(15, 0), HK_TZ), price=Decimal(str(summary["price"])), source_id=quote_source.id, fx_rate=Decimal(str(cfg["inputs"]["fx"]["value"])), fx_direction="HKD_TO_CNY")
            db.add(quote)
            db.flush()
            for link in (cfg.get("sources") or {}).get("links", []):
                try:
                    published = date.fromisoformat(link.get("time"))
                except (ValueError, TypeError):
                    published = None
                db.add(Source(security_id=security.id, url=link.get("url", ""), title=link.get("name") or link.get("label") or "来源", locator=link.get("use", ""), published_at=published, status="recorded", raw=link))
            for metric in ("rev", "np", "gaap", "opnp", "ocf", "fcf", "dps"):
                for period in ("2026E", "2027E", "2028E", "bear27", "bear", "bull27", "bull"):
                    key = f"{metric}_{period}"
                    if key not in values:
                        continue
                    scenario = "bear" if "bear" in period else "bull" if "bull" in period else "base"
                    db.add(Forecast(version_id=version.id, scenario=scenario, period=period, metric=metric, value=json_default(values[key]), unit="HKD/share" if metric == "dps" else "CNY 100m", currency="HKD" if metric == "dps" else "CNY"))
            for method, key in (("primary", "anchor"), ("check", "check"), ("low", "low"), ("high", "high"), ("stress", "stress"), ("external", "ext")):
                db.add(Valuation(version_id=version.id, method=method, value=json_default(values.get(key)), basis=(cfg.get("deep") or {}).get("valuation", {}).get("independence_note", "")))
            for scenario in ("base", "bear", "bull"):
                db.add(Holding(version_id=version.id, scenario=scenario, irr=json_default(values.get(f"h_irr_{scenario}")), cumulative_return=json_default(values.get(f"h_ret_{scenario}")), max_price=json_default(values.get(f"h_pmax_{scenario}")), exit_value=json_default(values.get(f"h_exit_{scenario}")), basis={"source": "Recalc", "model": summary["model"]}))
            for row in signal_rows(summary):
                db.add(Signal(version_id=version.id, quote_id=quote.id, rule=row["rule"], threshold=row["threshold"], observed=json.dumps(row["observed"], ensure_ascii=False, default=json_default), result="pass" if row["passed"] else "blocked", reason=row["reason"], reviewed_at=datetime.now(timezone.utc)))
            db.add(Validation(version_id=version.id, check_name="legacy_recalc", status="passed", details={"engine": "formulas", "source": "existing workbook", "note": "本次真实重算；既有 spec 已归档，未伪称重新打开所有公告"}))
            for row in (cfg.get("financials") or {}).get("rows", []):
                headers = (cfg.get("financials") or {}).get("headers", [])[1:]
                for header, value in zip(headers, row.get("values", [])):
                    if isinstance(value, (int, float)):
                        db.add(Fact(security_id=security.id, metric=header, period_label=row["period"], basis="recorded", value=Decimal(str(value)), original_value=str(value), unit="见输入", currency=cfg["meta"].get("currency", "CNY"), source_id=None, evidence_type="estimate" if "桥接" in row["period"] else "disclosed"))
            db.commit()
            report["imported"].append({"folder": item["folder"], "version_id": str(version.id), "content_hash": content_hash})
        report["counts"] = {"securities": len(db.scalars(select(Security)).all()), "versions": len(db.scalars(select(ResearchVersion)).all())}
    after = {str(path.relative_to(root)): sha256_file(path) for path in original_paths}
    if after != report["original_hashes"]:
        raise RuntimeError("原始资产哈希发生变化，导入失败")
    report["originals_unchanged"] = True
    return json.loads(json.dumps(report, default=json_default))


if __name__ == "__main__":
    argparse.ArgumentParser().parse_args()
    print(json.dumps(import_all(), ensure_ascii=False, indent=2, default=json_default))
