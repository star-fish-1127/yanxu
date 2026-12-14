import pytest

from app.config import get_settings
from app.services.agent_service import DoubaoAgent

pytestmark = pytest.mark.external


def test_t06_real_doubao_minimal_task_and_evidence_draft():
    """Only a real CLI success can pass this test; no fallback or mocked output."""
    workspace = get_settings().var_dir / "external-probe"
    workspace.mkdir(parents=True, exist_ok=True)
    result = DoubaoAgent().probe(True, workspace)
    assert result["status"] == "ready"
    assert result["draft"]["facts"]
    assert result["draft"]["facts"][0]["source_id"] == "S1"
