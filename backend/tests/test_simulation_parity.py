"""Old full-build versus lightweight trial parity on all three real models."""
import copy

import pytest

from app.config import get_settings
from app.services.skill_service import SkillService
from app.services.research_service import research_summary


@pytest.mark.model
@pytest.mark.slow
@pytest.mark.parametrize('filename', ['保利物业/保利物业输入.json', '网易/网易输入.json', '中海油/中海油输入.json'])
def test_simulate_matches_full_build_without_generating_reports(client, filename):
    import json
    skills = SkillService()
    cfg = json.loads((get_settings().investment_root / filename).read_text(encoding='utf-8'))
    root = get_settings().var_dir / 'test-runs' / 'simulation-parity' / filename.split('/')[0]
    old_dir, new_dir = root / 'old', root / 'new'
    old_dir.mkdir(parents=True, exist_ok=True)
    new_dir.mkdir(parents=True, exist_ok=True)
    old_input = skills.prepare_input(copy.deepcopy(cfg), old_dir)
    new_input = skills.prepare_input(copy.deepcopy(cfg), new_dir)
    old = skills.build(old_input, old_dir)
    new = skills.simulate(new_input, new_dir)
    old_summary = research_summary(old['config'], old['values'], 0.10, 0.20, '2026-12-13')
    new_summary = research_summary(new['config'], new['values'], 0.10, 0.20, '2026-12-13')
    # input_hash intentionally includes task-local report/output paths; old and new
    # run in different isolated directories. Every model/qualification field stays strict.
    assert {k: v for k, v in new_summary.items() if k != 'input_hash'} == {k: v for k, v in old_summary.items() if k != 'input_hash'}
    assert new['values'] == old['values']
    assert new['cashflows'] == old['cashflows']
    assert new['target_checks'] == old['target_checks']
    assert new['target_checks'] and all(value == pytest.approx(0.10) for value in new['target_checks'].values())
    assert list((new_dir / 'output').glob('*.xlsx')), '轻量试算仍必须生成并重算真实工作簿'
    assert not list((new_dir / 'output').glob('*.md')), '试算不应生成正式研究报告'
