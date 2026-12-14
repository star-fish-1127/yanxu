import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from ..config import APP_ROOT, get_settings
from .jsonutil import json_ready, sha256_file
from .report_strategy import materialize_generic, materialize_special, special_environment, special_for, materialize_model_scripts, materialize_deep_verifier


class SkillError(RuntimeError):
    def __init__(self, code: str, message: str, details=None):
        super().__init__(message)
        self.code = code
        self.details = details or {}


class SkillService:
    def __init__(self):
        self.settings = get_settings()
        self.root = self.settings.investment_root
        self.stock = self.root / ".skills/hk-stock-tracker/scripts"
        self.deep = self.root / ".skills/hk-deep-research/scripts"
        self.assets = APP_ROOT / "backend/app/assets"

    def skill_hash(self) -> str:
        h = hashlib.sha256()
        for folder in (self.root / ".skills/hk-stock-tracker", self.root / ".skills/hk-deep-research"):
            for path in sorted(folder.rglob("*")):
                if path.is_file() and "__pycache__" not in path.parts:
                    h.update(str(path.relative_to(self.root)).encode())
                    h.update(sha256_file(path).encode())
        return h.hexdigest()

    def _run(self, args: list[str], cwd: Path, log: Path, env: dict | None = None) -> dict:
        log.parent.mkdir(parents=True, exist_ok=True)
        run_env = dict(os.environ)
        run_env["PATH"] = f"{Path(sys.executable).parent}:{run_env.get('PATH', '')}"
        tmp = cwd / "tmp"
        tmp.mkdir(parents=True, exist_ok=True)
        run_env.update({"TMPDIR": str(tmp), "TEMP": str(tmp), "TMP": str(tmp)})
        if env:
            run_env.update(env)
        result = subprocess.run(args, cwd=cwd, capture_output=True, text=True, env=run_env)
        log.write_text("$ " + " ".join(args) + "\n" + result.stdout + result.stderr, encoding="utf-8")
        if result.returncode:
            raise SkillError("skill_failed", f"Skill 命令失败：{Path(args[1]).name if len(args) > 1 else args[0]}", {"args": args, "returncode": result.returncode, "log": str(log), "stdout": result.stdout[-10000:], "stderr": result.stderr[-10000:]})
        return {"args": args, "log": str(log), "sha256": sha256_file(log)}

    def prepare_input(self, cfg: dict | Path, job_dir: Path) -> Path:
        if isinstance(cfg, Path):
            data = json.loads(cfg.read_text(encoding="utf-8"))
            source_path = cfg.resolve()
        else:
            data = cfg
            source_path = None
        deep = data.get("deep") or {}
        if not deep.get("model_type"):
            primary = (deep.get("valuation") or {}).get("primary") or {}
            if deep.get("mid_cycle") or deep.get("cyclical_inputs"):
                deep["model_type"] = "cyclical"
            elif "target_pe" in primary or (data.get("valuation") or {}).get("growth"):
                deep["model_type"] = "growth"
            else:
                # Original Skill's backward-compatible dividend configuration.
                deep["model_type"] = "dividend"
        if deep.get("model_type") not in {"dividend", "growth", "cyclical"}:
            raise SkillError("model_unsupported", "缺少受支持的 deep.model_type，不使用默认收息模型兜底")
        name = data["meta"]["name"]
        ticker = data["meta"]["ticker"]
        input_dir = job_dir / "input"
        output_dir = job_dir / "output"
        logs = job_dir / "logs"
        for path in (input_dir, output_dir, logs):
            path.mkdir(parents=True, exist_ok=True)
        template = input_dir / "报告模板.md"
        special = special_for(ticker)
        source_template = None
        if special:
            source_template = self.root / special[1] / f"{special[1]}深度研究报告.md"
        elif deep.get("report_template"):
            candidate = Path(deep["report_template"])
            if not candidate.is_absolute():
                candidate = self.root / candidate
            candidate = candidate.resolve()
            if not candidate.is_relative_to(self.root.resolve()):
                raise SkillError("unsafe_path", "报告模板超出原始投资目录")
            source_template = candidate
        else:
            model = deep["model_type"]
            filename = {"dividend": "report_template_income.md", "growth": "report_template_growth.md", "cyclical": "report_template_cyclical.md"}[model]
            source_template = self.assets / filename
        if not source_template or not source_template.is_file():
            raise SkillError("template_missing", f"报告模板不存在：{source_template}")
        shutil.copyfile(source_template, template)
        if not special:
            template_text = template.read_text(encoding="utf-8")
            # Preserve model precision in task-local copies; never edit original templates.
            template_text = re.sub(r"(\{\{np_[^}:]+):1\}\}", r"\1:2}}", template_text)
            for phrase in ("对比 10% 目标", "目标年化 10%", "目标 IRR 10%", "目标 10%"):
                replacement = {"对比 10% 目标": "对比 {{target_irr}} 目标", "目标年化 10%": "目标年化 {{target_irr}}", "目标 IRR 10%": "目标 IRR {{target_irr}}", "目标 10%": "目标 {{target_irr}}"}[phrase]
                template_text = template_text.replace(phrase, replacement)
            template.write_text(template_text, encoding="utf-8")
        special = special_for(data.get("meta", {}).get("ticker", ""))
        artifact_name = {"09999.HK": "网易", "00168.HK": "青岛啤酒股份", "00883.HK": "中海油"}.get(str(data.get("meta", {}).get("ticker", "")).upper(), name)
        data.setdefault("meta", {})["output_path"] = str(output_dir / f"{artifact_name}跟踪表.xlsx")
        data["deep"]["report_path"] = str(output_dir / f"{artifact_name}深度研究报告.md")
        data["deep"]["report_template"] = str(template)
        destination = input_dir / f"{name}输入.json"
        destination.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        for key in ("output_path",):
            if not Path(data["meta"][key]).resolve().is_relative_to(job_dir.resolve()):
                raise SkillError("unsafe_path", "工作簿输出越过任务目录")
        for key in ("report_path", "report_template"):
            if not Path(data["deep"][key]).resolve().is_relative_to(job_dir.resolve()):
                raise SkillError("unsafe_path", f"{key} 越过任务目录")
        if source_path and source_path.exists() and source_path != destination:
            shutil.copyfile(source_path, input_dir / "original.json")
        return destination

    def build(self, company_json: Path, job_dir: Path) -> dict:
        python = sys.executable
        logs = job_dir / "logs"
        processes = {}
        builder, holding_verifier = materialize_model_scripts(job_dir, company_json)
        processes["build_tracker"] = self._run([python, str(builder), str(company_json)], job_dir, logs / "build_tracker.log")
        cfg = json.loads(company_json.read_text(encoding="utf-8"))
        special_script = job_dir / "input" / "special_report.py"
        selected = materialize_special(cfg["meta"]["ticker"], special_script, company_json)
        if selected:
            processes["report_builder"] = self._run([python, str(selected), str(company_json), "--docx"], job_dir, logs / "build_report.log", special_environment(company_json))
        else:
            generic_script = materialize_generic(job_dir / "input/generic_report.py")
            processes["report_builder"] = self._run([python, str(generic_script), str(company_json), "--template", str(job_dir / "input/报告模板.md")], job_dir, logs / "build_report.log", special_environment(company_json))
        workbook = Path(cfg["meta"]["output_path"])
        spec = Path(cfg["deep"]["report_path"]).with_suffix(".spec.json")
        processes["verify_tracker"] = self._run([python, str(self.stock / "verify_tracker.py"), str(workbook), "--json", str(company_json)], job_dir, logs / "verify_tracker.log")
        processes["verify_deep_acceptance"] = self._run([python, str(materialize_deep_verifier(company_json)), str(company_json)], job_dir, logs / "verify_deep_acceptance.log", special_environment(company_json))
        processes["verify_report"] = self._run([python, str(self.deep / "verify_report.py"), str(spec), "--root", str(output := job_dir / "output")], job_dir, logs / "verify_report.log")
        if not selected or special_for(cfg["meta"]["ticker"])[0] in {"build_report_netease.py", "build_report_tsingtao.py"}:
            processes["verify_report_context"] = self._verify_report_context(cfg, job_dir)
        processes["verify_holding"] = self._run([python, str(holding_verifier), str(company_json)], job_dir, logs / "verify_holding.log")
        if cfg["deep"].get("model_type") == "cyclical":
            processes["verify_cyclical"] = self._run([python, str(self.stock / "verify_cyclical.py"), str(company_json)], job_dir, logs / "verify_cyclical.log")
        output = job_dir / "output"
        required = [Path(cfg["meta"]["output_path"]), Path(cfg["deep"]["report_path"])]
        required += [required[1].with_suffix(".docx"), required[1].with_suffix(".spec.json")]
        for path in required:
            if not path.is_file() or not path.resolve().is_relative_to(output.resolve()):
                raise SkillError("artifact_missing", f"成果缺失或越过任务输出目录：{path}")
        values = self.recalc(Path(cfg["meta"]["output_path"]))
        cashflows, target_checks = self._cashflow_result(cfg, Path(cfg["meta"]["output_path"]), values)
        return {"config": cfg, "values": values, "cashflows": cashflows, "target_checks": target_checks, "processes": processes, "report_strategy": "special:" + special_for(cfg["meta"]["ticker"])[0] if selected else "generic:" + cfg["deep"]["model_type"], "input": company_json, "output": output}

    def _verify_report_context(self, cfg: dict, job_dir: Path) -> dict:
        from docx import Document
        report = Path(cfg["deep"]["report_path"])
        target = float((cfg.get("deep") or {}).get("holding", {}).get("target_irr", 0.10))
        expected = f"{target:.1%}"
        md = report.read_text(encoding="utf-8")
        document = Document(report.with_suffix(".docx"))
        word = "\n".join([p.text for p in document.paragraphs] + [cell.text for table in document.tables for row in table.rows for cell in row.cells])
        log = job_dir / "logs/verify_report_context.log"
        if expected not in md or expected not in word:
            log.write_text(f"目标年化上下文不一致，应为 {expected}", encoding="utf-8")
            raise SkillError("report_context_mismatch", f"MD/Word 未同步本次目标年化 {expected}")
        log.write_text(f"目标年化上下文一致：MD/Word={expected}\n", encoding="utf-8")
        return {"args": ["internal", "verify_report_context"], "log": str(log), "sha256": sha256_file(log)}

    def verify_entry_gate_regression(self, job_dir: Path) -> dict:
        """Run the original seven-state workbook regression in isolated TMPDIR."""
        return self._run([sys.executable, str(self.stock / "verify_entry_gate.py")], job_dir, job_dir / "logs/verify_entry_gate.log")

    def recalc(self, workbook: Path) -> dict:
        import sys
        sys.path.insert(0, str(self.deep))
        from recalc import Recalc
        return json_ready(Recalc(str(workbook)).values())

    def _cashflow_result(self, cfg: dict, workbook: Path, values: dict) -> tuple[dict, dict]:
        import formulas
        import openpyxl
        from datetime import timedelta
        sys.path.insert(0, str(self.stock))
        from verify_holding import flows, rows_of, xirr_py
        sheet = openpyxl.load_workbook(workbook)["持有期回报"]
        layout = rows_of(sheet)
        solution = formulas.ExcelModel().loads(str(workbook)).finish().calculate()
        holding = (cfg.get("deep") or {}).get("holding") or {}
        buy_fee = float(holding.get("buy_fee", 0.001))
        sell_fee = float(holding.get("sell_fee", 0.001))
        buy_date = holding.get("buy_date")
        exit_date = holding.get("exit_date")
        ex_offset = int(holding.get("ex_offset_days", 0) or 0)
        cashflows, target_checks = {}, {}
        for scenario, column in (("base", "O"), ("bear", "P"), ("bull", "Q")):
            dates, amounts = flows(solution, str(workbook), layout, column)
            records = []
            for index, (day, amount) in enumerate(zip(dates, amounts)):
                is_buy = index == 0 and day.isoformat() == buy_date
                is_exit = day.isoformat() == exit_date
                kind = "buy" if is_buy else "exit" if is_exit else "dividend"
                records.append({"date": day.isoformat(), "amount": float(amount), "kind": kind,
                    "currency": "HKD", "fee_rate": buy_fee if is_buy else sell_fee if is_exit else None,
                    "tax_rate": None, "payment_date": day.isoformat() if kind == "dividend" else None,
                    "ex_date": (day - timedelta(days=ex_offset)).isoformat() if kind == "dividend" else None})
            cashflows[scenario] = records
            pmax = values.get(f"h_pmax_{scenario}")
            if len(dates) >= 2 and isinstance(pmax, (int, float)):
                target_checks[scenario] = float(xirr_py(dates, [-float(pmax) * (1 + buy_fee), *amounts[1:]]))
            else:
                target_checks[scenario] = None
        return cashflows, target_checks

    def calculate(self, company_json: Path, job_dir: Path) -> dict:
        """Recalculate the original workbook only; no AI, report or formal artifact."""
        builder, _ = materialize_model_scripts(job_dir, company_json)
        process = self._run([sys.executable, str(builder), str(company_json)], job_dir, job_dir / "logs/build_tracker.log")
        cfg = json.loads(company_json.read_text(encoding="utf-8"))
        workbook = Path(cfg["meta"]["output_path"])
        values = self.recalc(workbook)
        cashflows, target_checks = self._cashflow_result(cfg, workbook, values)
        target = float((cfg.get("deep") or {}).get("holding", {}).get("target_irr", 0.10))
        return {"config": cfg, "values": values, "cashflows": cashflows,
                "target_checks": target_checks, "target_return": target,
                "processes": {"build_tracker": process}}

    def simulate(self, company_json: Path, job_dir: Path) -> dict:
        """Trial/sensitivity runs need numbers, not reports or publication artifacts.

        Formal research continues to call build(); only this path skips report
        generation and its verifiers while retaining the original workbook,
        formulas recalculation, scenario cashflows and target-XIRR checks.
        """
        return self.calculate(company_json, job_dir)

    def source_artifacts(self, source_json: Path) -> list[Path]:
        cfg = json.loads(source_json.read_text(encoding="utf-8"))
        paths = [source_json, Path(cfg["meta"]["output_path"]), Path(cfg["deep"]["report_path"])]
        report = paths[-1]
        paths.extend([report.with_suffix(".docx"), report.with_suffix(".spec.json")])
        if cfg["deep"].get("report_template"):
            paths.append(Path(cfg["deep"]["report_template"]))
        return [path for path in paths if path.is_file()]
