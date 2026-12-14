import copy
import hashlib
import json
import sys
import uuid
from datetime import date, datetime, timezone
from pathlib import Path

import pytest
from sqlalchemy import select

from app.config import get_settings
from app.db import SessionLocal
from app.models import Artifact, Fact, Forecast, Job, ResearchVersion, Review, Security, Source, Validation, Valuation
from app.schemas import JobCreate
from app.services.agent_service import DoubaoAgent
from app.services.job_service import create_job
from app.services.jsonutil import sha256_file
from app.services.research_service import research_summary
from app.services.skill_service import SkillService
from app.worker import run_once
from tests.test_core import post

pytestmark = pytest.mark.integration


def controlled_evidence(draft, request, destination):
    """Controlled fixture bytes: proves archiving/mapping, never external CLI success."""
    destination.mkdir(parents=True, exist_ok=True)
    records = []
    for source in draft.get("sources", []):
        content = ("CONTROLLED FIXTURE\n" + source["title"] + "\n" + source["locator"]).encode()
        digest = hashlib.sha256(content).hexdigest()
        path = destination / f"{digest[:16]}.txt"
        path.write_bytes(content)
        records.append({**source, "sha256": digest, "bytes": len(content), "stored_path": str(path), "acquisition": "controlled_fixture", "collected_at": "2026-12-12"})
    (destination / "evidence-manifest.json").write_text(json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8")
    return records


def install_fixed_agent(monkeypatch, draft):
    def run(self, workspace, request, run_id, cancel_file):
        self.validate_draft(draft, request["ticker"], date.fromisoformat(request["as_of"]))
        (workspace / "output").mkdir(parents=True, exist_ok=True)
        result = workspace / "output/agent-result.json"
        result.write_text(json.dumps(draft, ensure_ascii=False, indent=2), encoding="utf-8")
        return {"draft": copy.deepcopy(draft), "result_path": result, "execution": {"controlled_fixture": True}}
    monkeypatch.setattr(DoubaoAgent, "run_research", run)
    monkeypatch.setattr("app.worker.collect_evidence", controlled_evidence)


def source():
    return {"id": "S1", "title": "固定草稿控制证据", "locator": "派息政策与财务表", "published_at": "2026-12-01", "reference": "https://example.com/controlled-round2.pdf"}


def base_version(cfg=None, ticker="06049"):
    cfg = copy.deepcopy(cfg or json.loads((get_settings().investment_root / "保利物业/保利物业输入.json").read_text(encoding="utf-8")))
    with SessionLocal() as db:
        security = db.scalar(select(Security).where(Security.code == ticker))
        base = ResearchVersion(security_id=security.id, number=1, kind="initial", as_of=date(2026, 12, 10), status="published", inputs=cfg, model_version="income:skill-v1.1", skill_hash="a" * 64, content_hash="b" * 64, summary={"comparison_basis": "controlled"}, comparison_basis="controlled")
        db.add(base)
        db.commit()
        return base.id


def create_and_run(base_id=None, kind="financial_update", security_code="06049", target="0.15", margin="0.20"):
    with SessionLocal() as db:
        security = db.scalar(select(Security).where(Security.code == security_code))
        payload = JobCreate(security_id=security.id, kind=kind, as_of=date(2026, 12, 12), model="income", target_return=target, margin_required=margin, base_version_id=base_id)
        job, _ = create_job(db, payload, f"round2-integration-{uuid.uuid4()}")
        job_id = job.id
    assert run_once() is True
    with SessionLocal() as db:
        job = db.get(Job, job_id)
        return job.id, job.state, job.error_code, job.error_message, job.version_id


def test_p01_p03_financial_update_driver_entire_chain_and_complete_publish(client, monkeypatch):
    original_path = get_settings().investment_root / "保利物业/保利物业输入.json"
    originals = {path: sha256_file(path) for path in SkillService().source_artifacts(original_path)}
    base_id = base_version()
    draft = {"ticker": "06049.HK", "as_of": "2026-12-12", "model": "income", "analysis": "固定草稿：只下调 2027E 派息率，非真实 CLI 结果", "sources": [source()], "facts": [], "assumptions": [{"metric": "payout", "period": "2027E", "scenario": "base", "value": "0.45", "unit": "ratio", "reason": "固定草稿驱动映射", "source_id": "S1"}], "gaps": []}
    install_fixed_agent(monkeypatch, draft)
    job_id, state, code, message, version_id = create_and_run(base_id)
    assert state == "pending_review", (code, message)
    with SessionLocal() as db:
        version = db.get(ResearchVersion, version_id)
        payout = next(row for row in version.inputs["deep"]["drivers"] if row["key"] == "payout")
        assert payout["base"][1] == 0.45
        assert version.inputs["deep"]["holding"]["target_irr"] == 0.15
        assert version.summary["holding"]["target_irr"] == 0.15
        assert version.summary["max_price"] < 26.55377413422443
        old_values = json.loads((get_settings().var_dir.parents[1] / "versions/157b23f4-4a55-46bf-ab24-dfc426372003/result.json").read_text(encoding="utf-8"))["summary"]["values"]
        assert version.summary["original"]["dps_2027E"] < old_values["dps_2027E"]
        forecast = db.scalar(select(Forecast).where(Forecast.version_id == version_id, Forecast.metric == "np", Forecast.period == "2027E", Forecast.scenario == "base"))
        assert float(forecast.value) == pytest.approx(version.summary["original"]["np_2027E"])
        valuation = db.scalar(select(Valuation).where(Valuation.version_id == version_id, Valuation.method == "primary"))
        assert float(valuation.value) == pytest.approx(version.summary["anchor"])
        result_artifact = db.scalar(select(Artifact).where(Artifact.version_id == version_id, Artifact.kind == "machine_result"))
        result = json.loads((get_settings().var_dir / "versions" / str(version_id) / result_artifact.relative_path).read_text(encoding="utf-8"))
        assert result["mappings"][0]["path"] == "deep.drivers.payout.base.2027E"
        md_artifact = db.scalar(select(Artifact).where(Artifact.version_id == version_id, Artifact.kind == "md"))
        md = (get_settings().var_dir / "versions" / str(version_id) / md_artifact.relative_path).read_text(encoding="utf-8")
        assert "15.0%" in md and f"{version.summary['original']['np_2027E']:.2f}" in md
        assert db.scalar(select(Source).where(Source.security_id == version.security_id, Source.sha256 == result["evidence"][0]["sha256"])) is not None
        assert db.get(ResearchVersion, base_id).status == "published"
    response = post(client, f"/api/v1/versions/{version_id}/review", {"action": "approve", "reason": "第二轮完整成果门禁正例；固定草稿仅测试程序分支", "expected_revision": 1})
    assert response.status_code == 200, response.text
    assert all(sha256_file(path) == digest for path, digest in originals.items())


def test_p01_supported_initial_controlled_draft_builds_from_zero(monkeypatch):
    cfg = copy.deepcopy(json.loads((get_settings().investment_root / "保利物业/保利物业输入.json").read_text(encoding="utf-8")))
    cfg["meta"].update({"name": "固定草稿测试物业", "ticker": "09001.HK"})
    cfg["deep"]["model_type"] = "dividend"
    cfg["overview"]["conclusion"] = "固定草稿程序分支验证，非真实公司研究或投资结论"
    cfg["sources"]["links"] = []
    cfg["deep"]["valuation"]["external"] = {"urls": [], "evidence_status": "无可核实来源", "evidence_keywords": ["外部证据待补"]}
    with SessionLocal() as db:
        security = Security(code="09001", name="固定草稿测试物业", issuer_id=uuid.uuid4(), verified_at=datetime.now(timezone.utc), is_demo=False)
        db.add(security)
        db.commit()
    draft = {"ticker": "09001.HK", "as_of": "2026-12-12", "model": "income", "analysis": "固定草稿首次研究完整程序链路", "input_config": cfg, "sources": [source()], "facts": [{"metric": "net_profit", "period": cfg["inputs"]["net_profit"]["provenance"]["period"], "value": "15.919", "unit": "亿元人民币", "basis": "固定披露映射", "source_id": "S1"}], "assumptions": [{"metric": "payout", "period": "2027E", "scenario": "base", "value": "0.45", "unit": "ratio", "reason": "固定首次研究假设", "source_id": "S1"}], "gaps": []}
    install_fixed_agent(monkeypatch, draft)
    _, state, code, message, version_id = create_and_run(None, "initial", "09001")
    assert state == "pending_review", (code, message)
    with SessionLocal() as db:
        version = db.get(ResearchVersion, version_id)
        assert version.base_version_id is None and version.summary["model"] == "income"
        assert version.inputs["meta"]["name"] == "固定草稿测试物业"
        assert version.summary["original"]["np_2027E"] is not None
        kinds = set(db.scalars(select(Artifact.kind).where(Artifact.version_id == version_id)).all())
        assert {"input_json", "xlsx", "md", "docx", "spec_json", "machine_result", "mapping_json"} <= kinds
        assert len(json.loads((get_settings().var_dir / "versions" / str(version_id) / "model-mappings.json").read_text())) == 2


def test_p01_evidence_gap_stays_draft_and_does_not_upgrade_baseline(monkeypatch):
    base_id = base_version()
    draft = {"ticker": "06049.HK", "as_of": "2026-12-12", "model": "income", "analysis": "有来源但证据不足", "sources": [source()], "facts": [], "assumptions": [], "gaps": ["缺少同期间完整披露，禁止重算"]}
    install_fixed_agent(monkeypatch, draft)
    _, state, code, _, version_id = create_and_run(base_id)
    assert state == "needs_data" and code == "needs_data"
    with SessionLocal() as db:
        base = db.get(ResearchVersion, base_id)
        assert base.as_of == date(2026, 12, 10) and base.inputs["meta"]["asof"] == "2026-12-10"
        version = db.get(ResearchVersion, version_id)
        assert version.status == "needs_data" and "agent_draft" in version.inputs
        assert db.scalar(select(Artifact).where(Artifact.version_id == version_id, Artifact.kind == "xlsx")) is None


def test_p01_unsupported_new_stock_preserves_sourced_draft_without_model(monkeypatch):
    draft = {"ticker": "00116.HK", "as_of": "2026-12-12", "model": "unsupported", "analysis": "固定草稿：珠宝模型缺口，不是真实 CLI 或投资建议", "sources": [source()], "facts": [{"metric": "revenue", "period": "2026H1", "value": "100", "unit": "亿元人民币", "basis": "固定披露事实", "source_id": "S1"}], "assumptions": [], "gaps": ["缺少珠宝行业库存、同店与黄金租赁估值模型"]}
    install_fixed_agent(monkeypatch, draft)
    _, state, code, _, version_id = create_and_run(None, "initial", "00116")
    assert state == code == "needs_data"
    with SessionLocal() as db:
        version = db.get(ResearchVersion, version_id)
        assert version.summary["model"] == "unsupported" and version.summary["qualified"] is False
        assert "珠宝行业" in version.summary["gaps"][0]
        assert db.scalar(select(Artifact).where(Artifact.version_id == version_id, Artifact.kind == "xlsx")) is None
        assert version.inputs["agent_draft"]["facts"][0]["source_id"] == "S1"


def test_p01_independent_review_only_writes_review_conclusion(monkeypatch):
    base_id = base_version()
    with SessionLocal() as db:
        original = db.get(ResearchVersion, base_id)
        original_inputs = copy.deepcopy(original.inputs)
        original_summary = copy.deepcopy(original.summary)
    draft = {"ticker": "06049.HK", "as_of": "2026-12-12", "model": "income", "analysis": "独立复核结论，不修改估值", "sources": [source()], "facts": [], "assumptions": [], "gaps": ["仅供独立复核"]}
    install_fixed_agent(monkeypatch, draft)
    _, state, _, _, version_id = create_and_run(base_id, "review")
    assert state == "pending_review" and version_id == base_id
    with SessionLocal() as db:
        base = db.get(ResearchVersion, base_id)
        assert base.inputs == original_inputs and base.as_of == date(2026, 12, 10)
        assert base.summary == original_summary and "independent_review" not in base.summary
        record = db.scalar(select(Review).where(Review.version_id == base_id, Review.action == "independent_pending"))
        assert record is not None and record.details["analysis"] == "独立复核结论，不修改估值"


def test_p03_target_return_recalculates_max_price_in_real_workbook():
    skills = SkillService()
    results = {}
    for target in (0.10, 0.15):
        cfg = copy.deepcopy(json.loads((get_settings().investment_root / "保利物业/保利物业输入.json").read_text(encoding="utf-8")))
        cfg.setdefault("deep", {})["model_type"] = "dividend"
        cfg["deep"].setdefault("holding", {})["target_irr"] = target
        root = get_settings().var_dir / f"target-{target}"
        company = skills.prepare_input(cfg, root)
        skills._run([sys.executable, str(skills.stock / "build_tracker.py"), str(company)], root, root / "logs/build_tracker.log")
        values = skills.recalc(Path(cfg["meta"]["name"] and json.loads(company.read_text(encoding="utf-8"))["meta"]["output_path"]))
        results[target] = research_summary(json.loads(company.read_text(encoding="utf-8")), values, target, 0.20)
    assert results[0.10]["max_price"] > results[0.15]["max_price"]
    assert results[0.10]["anchor"] == pytest.approx(results[0.15]["anchor"])
    assert results[0.15]["holding"]["target_irr"] == 0.15


def test_p02_original_seven_state_workbook_regression():
    root = get_settings().var_dir / "entry-gate-seven-state"
    result = SkillService().verify_entry_gate_regression(root)
    assert Path(result["log"]).is_file()


def test_t29_full_build_in_chinese_space_directory_with_shifted_forecast_years():
    cfg = copy.deepcopy(json.loads((get_settings().investment_root / "保利物业/保利物业输入.json").read_text(encoding="utf-8")))
    cfg["deep"]["years"] = ["2027E", "2028E", "2029E"]
    cfg["deep"]["valuation"]["primary"]["year"] = "2028E"
    holding = cfg["deep"]["holding"]
    for field in ("buy_date", "exit_date"):
        current = date.fromisoformat(holding[field])
        holding[field] = current.replace(year=current.year + 1).isoformat()
    holding["div_pay_dates"] = {f"{int(year[:4]) + 1}E": date.fromisoformat(value).replace(year=date.fromisoformat(value).year + 1).isoformat() for year, value in holding["div_pay_dates"].items()}
    root = get_settings().var_dir / "隔离 目录" / "预测年度后移"
    skills = SkillService()
    company = skills.prepare_input(cfg, root)
    built = skills.build(company, root)
    assert built["values"]["h_pmax_base"] > 0
    assert built["config"]["deep"]["years"] == ["2027E", "2028E", "2029E"]
    from openpyxl import load_workbook
    workbook = load_workbook(built["config"]["meta"]["output_path"], read_only=True)
    labels = [str(cell.value or "") for sheet in workbook for row in sheet.iter_rows() for cell in row]
    assert any("2029E" in label for label in labels)
    assert "预测年度后移" in built["config"]["meta"]["output_path"]


@pytest.mark.parametrize("ticker,folder,price_override,expected", [
    ("09999.HK", "网易", None, "低于基准最高买入价"),
    ("09999.HK", "网易", 200.0, "高于基准最高买入价"),
    ("00168.HK", "青岛啤酒股份", None, "最高买入价"),
    ("00883.HK", "中海油", None, "中周期"),
])
def test_p04_special_report_strategies_and_price_wording(ticker, folder, price_override, expected):
    source_json = get_settings().investment_root / folder / f"{folder}输入.json"
    originals = {path: sha256_file(path) for path in SkillService().source_artifacts(source_json)}
    cfg = json.loads(source_json.read_text(encoding="utf-8"))
    if price_override is not None:
        cfg["inputs"]["price"]["value"] = price_override
    root = get_settings().var_dir / f"special-{folder}-{price_override or 'base'}"
    skills = SkillService()
    company = skills.prepare_input(cfg, root)
    built = skills.build(company, root)
    assert built["report_strategy"].startswith("special:build_report_")
    output_cfg = json.loads(company.read_text(encoding="utf-8"))
    md = Path(output_cfg["deep"]["report_path"]).read_text(encoding="utf-8")
    assert expected in md
    if ticker == "09999.HK":
        assert "收息型深度研究报告" not in md and "游戏" in md
        if price_override:
            assert "高于主锚，未进入模型复核区" in md
    assert all(sha256_file(path) == digest for path, digest in originals.items())
