"""A+ 채택 핸들러를 실제 실행 구조(execution.register_handoff · adopt · recovery.sweep)에 끼워 본다 — 로컬 연결 검증(운영 활성화 아님).

A+ 단계는 등록하지 않는다(DB ck_jat_stage · STAGE_TASK 그대로). 이미 등록된 분석 시도의 인계를 쓰고, 시험 안에서만 그 단계의 핸들러를
AplusResultHandler 로 바꾼다(monkeypatch — 끝나면 원래대로). 확인하는 것:
- 보고 · payload 구조 오류 → AdoptionRejected 영구 거절: 인계 rejected · 다시 채택해도 아무 일 없음 · 복구가 다시 보내지 않음.
- DB · 저장소 일시 오류 → 영구 거절로 바꾸지 않음: 롤백 · adopt_attempts+1 · 인계는 채택 대기로 남아 복구가 다시 보냄 → 다음 채택에서 저장.
- 같은 인계 재전달(채택 뒤) → 아무 일 없음(결과 판 1).
"""
from __future__ import annotations

import pytest
import sqlalchemy.exc

from app import execution, recovery
from app.execution import Envelope
from app.flows import aplus_stage
from app.flows.aplus_result import ResultValues
from pipeline.handoff import aplus as h
from tests.exec_db import requires_db
from tests.test_aplus_stage import _plan, _report
from tests.test_exec_recovery import _expire, _q, _start, dburl, env  # noqa: F401 — 픽스처 재사용

VALUES = lambda source: ResultValues(module_state=lambda m: "t-state", text_origin=lambda m, s: "x",  # noqa: E731
                                     omitted_reason=lambda p: "t-reason")


@pytest.fixture
def aplus_on_analyze(monkeypatch):
    """분석 시도의 채택만 A+ 핸들러로 돌린다(시험 한정)."""
    execution.handler_for("analyze")  # 등록 표 채우기
    monkeypatch.setitem(execution._handlers, "analyze", aplus_stage.AplusResultHandler(VALUES))


def _handoff(env, payload):
    ids, att = _start(env)
    env["q"].messages.clear()
    lease = execution.acquire(att, "aplus-test-worker")
    hd = execution.register_handoff(lease, Envelope(outcome="done", target_count=1, input_fingerprint=lease.fingerprint, payload=payload))
    return ids, att, lease, hd["id"]


def _state(hid):
    return _q("SELECT state, reject_reason, adopt_attempts FROM task_handoff WHERE id = :h", h=hid)[0]


def _results(job):
    return _q("SELECT count(*) AS n FROM aplus_result WHERE job_id = :j", j=job)[0]["n"]


GOOD = None


@requires_db
@pytest.mark.parametrize("payload", [
    {"plan": {"not": "a report"}},                                              # 보고 형식 아님
    {"plan": None},                                                             # 7칸 구성 보고 없음
    "PLAN_WITH_FOREIGN_KEYS",                                                   # 출처가 서버 블록 키가 아님(draft 변환 실패)
    "WRONG_STAGE",                                                              # 7칸 구성 자리에 압축 보고
])
def test_malformed_report_is_permanent_rejection_and_not_readopted(env, aplus_on_analyze, payload):
    if payload == "PLAN_WITH_FOREIGN_KEYS":
        p = _plan()
        p.slots[0].module.headline.origin_block_keys[0] = "block-11"
        payload = {"plan": _report("plan", "completed", p), "compress": None}
    elif payload == "WRONG_STAGE":
        payload = {"plan": _report("compress", "completed", _plan()), "compress": None}
    ids, att, lease, hid = _handoff(env, payload)
    out = execution.adopt(hid, lease)
    assert out is not None and (out.status, out.error_code) == ("failed", "ADOPTION_REJECTED")
    st = _state(hid)
    assert st["state"] == "rejected" and st["reject_reason"].startswith("ADOPTION_REJECTED") and st["adopt_attempts"] == 0
    assert execution.adopt(hid, lease) is None  # 다시 불러도 아무 일 없음(재채택 반복 없음)
    _expire(att)
    sweep = recovery.sweep()
    assert hid not in sweep.get("_adopt_sent", set()) and _state(hid)["state"] == "rejected"  # 복구가 다시 보내지 않는다
    assert _results(ids["job"]) == 0
    assert _q("SELECT status FROM job_async_task WHERE id = :t", t=att)[0]["status"] == "failed"


@requires_db
def test_transient_db_error_is_not_permanent_and_is_retried(env, aplus_on_analyze, monkeypatch):
    payload = {"plan": _report("plan", "completed", _plan()), "compress": None}
    ids, att, lease, hid = _handoff(env, payload)
    real = aplus_stage.save_result

    def boom(*a, **k):
        raise sqlalchemy.exc.OperationalError("INSERT", {}, Exception("connection reset"))

    monkeypatch.setattr(aplus_stage, "save_result", boom)
    with pytest.raises(sqlalchemy.exc.OperationalError):
        execution.adopt(hid, lease)
    st = _state(hid)
    assert st["state"] != "rejected" and st["adopt_attempts"] == 1  # 영구 거절로 바꾸지 않았다 — 채택 대기로 남음
    assert _results(ids["job"]) == 0
    monkeypatch.setattr(aplus_stage, "save_result", real)
    out = execution.adopt(hid, lease)  # 같은 권한으로 다시 채택(복구 재전달과 같은 경로)
    assert out is not None and out.status == "done" and _results(ids["job"]) == 1
    assert _state(hid)["state"] == "adopted"
    assert execution.adopt(hid, lease) is None and _results(ids["job"]) == 1  # 같은 인계 재전달 — 정상 중복 처리
