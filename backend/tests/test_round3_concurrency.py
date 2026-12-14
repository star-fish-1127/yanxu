import copy
import json
import pytest
from sqlalchemy import select

from app.config import get_settings
from app.db import SessionLocal
from app.models import Job, ResearchVersion
from app.services.agent_service import AgentError
from app.services.job_service import mark_finished
from app.worker import _save_calculated, _save_needs_data, _save_review, _transition_job, claim_next
from tests.test_round2_controls import BASE_CFG, create_job_direct, v2_values


def test_r3_d02_stale_session_cannot_stage_need_data_review_or_fail_after_takeover():
    job_id=create_job_direct();old_token=claim_next()[1]
    with SessionLocal() as worker,SessionLocal() as takeover:
        stale=worker.scalar(select(Job).where(Job.id==job_id).with_for_update());worker.commit()
        current=takeover.scalar(select(Job).where(Job.id==job_id).with_for_update());current.run_token="r3-new-owner";current.state="modeling";takeover.commit()
        with pytest.raises(AgentError) as exc:
            _transition_job(worker,stale,old_token,"validating","旧进程阶段更新")
        assert exc.value.code=="cancelled"
        assert _save_needs_data(worker,stale,old_token,{"model":"unsupported","sources":[],"facts":[]},[],"stale") is None
        assert _save_review(worker,stale,old_token,{"analysis":"stale","sources":[],"facts":[],"assumptions":[],"gaps":[]}) is None
        with pytest.raises(AgentError) as exc:
            _save_calculated(worker,stale,old_token,{"config":copy.deepcopy(BASE_CFG),"values":v2_values()},0.1,0.2,{"sources":[],"facts":[]},[],[])
        assert exc.value.code=="cancelled"
        assert mark_finished(worker,stale,"failed","stale_failure","旧进程失败",True,run_token=old_token) is False
        worker.rollback()
    with SessionLocal() as db:
        current=db.get(Job,job_id);assert current.state=="modeling" and current.run_token=="r3-new-owner" and current.version_id is None
        assert db.scalar(select(ResearchVersion).where(ResearchVersion.job_id==job_id)) is None
        assert not (get_settings().var_dir/"versions"/str(job_id)).exists()


def test_r3_d03_stage_update_is_conditional_when_cancelled_midflight():
    job_id=create_job_direct();token=claim_next()[1]
    with SessionLocal() as worker,SessionLocal() as client:
        stale=worker.scalar(select(Job).where(Job.id==job_id).with_for_update());worker.commit()
        cancelled=client.scalar(select(Job).where(Job.id==job_id).with_for_update());cancelled.state="cancelled";cancelled.run_token=None;client.commit()
        with pytest.raises(AgentError) as exc:
            _transition_job(worker,stale,token,"collecting","旧进程开始采集")
        assert exc.value.code=="cancelled"
    with SessionLocal() as db:
        assert db.get(Job,job_id).state=="cancelled"


@pytest.mark.parametrize("mode", ["cancel", "takeover"])
def test_r3_d04_real_build_cannot_publish_from_stale_session(mode):
    from app.services.skill_service import SkillService
    job_id=create_job_direct();token=claim_next()[1]
    settings=get_settings();skills=SkillService()
    root=settings.var_dir/f"r3-d04-{mode}";root.mkdir(parents=True,exist_ok=True)
    source=root/"input.json";source.write_text(json.dumps(copy.deepcopy(BASE_CFG),ensure_ascii=False),encoding="utf-8")
    company=skills.prepare_input(source,root/"work");built=skills.build(company,root/"work")
    assert built.get("values") and built.get("config")
    def published_files():
        result=set()
        for name in ("versions","orphans"):
            base=settings.var_dir/name
            if base.exists():
                result.update(str(path.relative_to(settings.var_dir)) for path in base.rglob("*") if path.is_file())
        return result
    before=published_files()
    with SessionLocal() as worker,SessionLocal() as client:
        stale=worker.scalar(select(Job).where(Job.id==job_id).with_for_update());worker.commit()
        current=client.scalar(select(Job).where(Job.id==job_id).with_for_update())
        if mode=="cancel":
            current.state="cancelled";current.run_token=None
        else:
            current.state="modeling";current.run_token="r3-real-new-owner"
        client.commit()
        with pytest.raises(AgentError) as exc:
            _save_calculated(worker,stale,token,built,0.15,0.30,{"sources":[],"facts":[],"assumptions":[],"gaps":[]},[],[])
        assert exc.value.code=="cancelled"
        worker.rollback()
    with SessionLocal() as db:
        assert db.scalar(select(ResearchVersion).where(ResearchVersion.job_id==job_id)) is None
    assert published_files()==before
