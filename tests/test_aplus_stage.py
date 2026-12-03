"""A+ 결과 판 채택 핸들러(app/flows/aplus_stage.py) — 실행 단계 미등록이라 핸들러를 채택 트랜잭션 모양으로 직접 부른다.

execution.adopt 와 같은 순서(작업 행 잠금 → 저장점 안에서 handler.adopt → 커밋/롤백)를 시험이 흉내 낸다. 같은 인계의 재전달은
execution.adopt 가 인계 상태(adopted)로 먼저 끝내 핸들러에 오지 않는다 — 그 경로 시험은 단계 등록(DB ck_jat_stage) 뒤에 한다.
"""
from __future__ import annotations

import threading

import pytest
import sqlalchemy.exc
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app.execution import AdoptContext, AdoptionRejected
from app.flows.aplus_result import ResultValues
from app.flows.aplus_stage import AplusResultHandler
from pipeline.handoff import aplus as h
from pipeline.handoff.envelope import Failure
from pipeline.types import AplusCompressResult, AplusPlan
from tests.exec_db import fresh_database, requires_db, seed_job

IDENT = {"execution_id": "r1", "attempt_id": "a1"}
CHECKED = {"input_fingerprint": "f" * 64, "spec_version": "aplus-spec@test", "llm_called": False}


def _plan():
    return AplusPlan.model_validate({
        "status": "ok", "error": None, "checked": CHECKED,
        "slots": [{"slot": 1, "template": "1A", "why": "w", "errors": [], "sources": [], "dropped": [], "flags": [],
                   "module": {"template": "1A", "layout": "default", "mirror": True,
                              "headline": {"text": "Long original headline", "origin_block_keys": ["blk_11"]},
                              "body": {"text": "Body", "origin_block_keys": ["blk_12"]}}}]
        + [{"slot": i, "template": None, "why": "w", "module": None} for i in range(2, 8)],
    })


def _compressed():
    plan = _plan()
    slots = [s.model_copy(deep=True) for s in plan.slots]
    slots[0].module.headline.text = "Short headline"
    return AplusCompressResult.model_validate({
        "status": "ok", "slots": [s.model_dump() for s in slots],
        "fields": [{"slot": 1, "field": "headline", "origin_block_keys": ["blk_11"], "primary_text": "Long original headline",
                    "primary_chars": 22, "max_chars": 15, "outcome": "compressed", "reason": "fit", "answer_text": "Short headline",
                    "answer_chars": 14, "attempts": 1}],
        "checked": {**CHECKED, "calls": 1},
    })


def _report(step, outcome, result=None, kind=None):
    if outcome == "failed":
        o = h.AplusStageOutcome(outcome="failed", target_count=1, failure=Failure(kind=kind, retryable=kind == "model_call_failed",
                                                                                   message=kind))
    elif outcome == "skipped":
        o = h.AplusStageOutcome(outcome="skipped", target_count=0, skip_reason="no_targets", result=result)
    else:
        o = h.AplusStageOutcome(outcome="completed", target_count=1, result=result)
    return h.stage_report(o, step=step, identity=IDENT, manifest={"k": step}).model_dump(mode="json")


VALUES = lambda source: ResultValues(module_state=lambda m: "t-state", text_origin=lambda m, s: "ignored",  # noqa: E731
                                     omitted_reason=lambda p: "t-reason")


def _ctx(job, payload):
    return AdoptContext(job={"id": job}, run={}, attempt={}, handoff={"payload": payload}, artifacts=[], adopter="t", epoch=1)


@pytest.fixture
def env():
    with fresh_database() as url:
        eng = create_engine(url)
        try:
            with eng.begin() as c:
                job = seed_job(c)["job"]
            yield eng, job
        finally:
            eng.dispose()


def _adopt(eng, job, payload, *, commit=True):
    """execution.adopt 모양: 작업 행 잠금 → 저장점 안 handler.adopt → 커밋(또는 롤백)."""
    with Session(eng) as db:
        db.execute(text("SELECT 1 FROM job WHERE id = :j FOR UPDATE"), {"j": job})
        sp = db.begin_nested()
        try:
            out = AplusResultHandler(VALUES).adopt(db, _ctx(job, payload))
            sp.commit()
        except AdoptionRejected:
            sp.rollback()
            db.rollback()
            raise
        (db.commit if commit else db.rollback)()
        return out


def _rows(eng, job):
    with eng.connect() as c:
        return c.execute(text("SELECT ts.field_path, ts.text, ts.text_origin, m.state FROM aplus_text_slot ts "
                              "JOIN aplus_module m ON m.id = ts.module_id JOIN aplus_result r ON r.id = m.result_id "
                              "WHERE r.job_id = :j ORDER BY ts.id"), {"j": job}).all()


@requires_db
def test_plan_only_saves_composed(env):
    eng, job = env
    out = _adopt(eng, job, {"plan": _report("plan", "completed", _plan()), "compress": None})
    assert (out.status, out.verify_result["source"]) == ("done", "plan")
    assert _rows(eng, job) == [("headline", "Long original headline", "composed", "t-state"), ("body", "Body", "composed", "t-state")]


@requires_db
def test_compress_completed_saves_compressed_origin(env):
    eng, job = env
    out = _adopt(eng, job, {"plan": _report("plan", "completed", _plan()), "compress": _report("compress", "completed", _compressed())})
    assert out.verify_result["source"] == "compress"
    assert _rows(eng, job) == [("headline", "Short headline", "compressed", "t-state"), ("body", "Body", "composed", "t-state")]


@requires_db
def test_skipped_plan_is_not_saved_as_result(env):
    eng, job = env
    out = _adopt(eng, job, {"plan": _report("plan", "skipped"), "compress": None})
    assert (out.status, out.skip_reason) == ("done", "no_targets")
    with eng.connect() as c:
        assert c.execute(text("SELECT count(*) FROM aplus_result WHERE job_id = :j"), {"j": job}).scalar() == 0


@requires_db
def test_failed_reports(env):
    eng, job = env
    out = _adopt(eng, job, {"plan": _report("plan", "failed", kind="model_call_failed"), "compress": None})
    assert (out.status, out.error_code, out.retryable) == ("failed", "APLUS_PLAN_MODEL_CALL_FAILED", True)
    out = _adopt(eng, job, {"plan": _report("plan", "completed", _plan()), "compress": _report("compress", "failed", kind="bundle_invalid")})
    assert (out.status, out.error_code) == ("failed", "APLUS_COMPRESS_BUNDLE_INVALID")
    assert _rows(eng, job) == []
    out = _adopt(eng, job, {"plan": _report("plan", "completed", _plan()), "compress": _report("compress", "failed", kind="model_call_failed")})
    assert out.status == "done" and [r[2] for r in _rows(eng, job)] == ["composed", "composed"]  # 첫 호출 실패 → 7칸 그대로


@requires_db
def test_duplicate_from_other_attempt_is_permanent_rejection(env):
    eng, job = env
    payload = {"plan": _report("plan", "completed", _plan()), "compress": None}
    _adopt(eng, job, payload)
    with pytest.raises(AdoptionRejected) as e:
        _adopt(eng, job, payload)
    assert (e.value.code, e.value.retryable) == ("ADOPTION_REJECTED", False)
    assert len(_rows(eng, job)) == 2  # 처음 저장 그대로


@requires_db
def test_rollback_after_save_leaves_nothing_then_readopt_saves(env):
    eng, job = env
    payload = {"plan": _report("plan", "completed", _plan()), "compress": None}
    _adopt(eng, job, payload, commit=False)  # 저장 뒤 커밋 전 중단
    assert _rows(eng, job) == []
    _adopt(eng, job, payload)
    assert len(_rows(eng, job)) == 2


@requires_db
def test_concurrent_adoptions_one_saves_other_rejected(env):
    eng, job = env
    payload = {"plan": _report("plan", "completed", _plan()), "compress": None}
    started, results = threading.Event(), {}
    db1 = Session(eng)
    db1.execute(text("SELECT 1 FROM job WHERE id = :j FOR UPDATE"), {"j": job})
    AplusResultHandler(VALUES).adopt(db1, _ctx(job, payload))  # 첫 채택: 저장했지만 아직 커밋 전

    def second():
        started.set()
        try:
            results["out"] = _adopt(eng, job, payload)
        except AdoptionRejected as e:
            results["err"] = e
        except sqlalchemy.exc.DBAPIError as e:  # UNIQUE 위반 등 — 일어나면 안 된다(일반 예외 재시도 반복)
            results["db"] = e

    t = threading.Thread(target=second)
    t.start()
    started.wait(5)
    t.join(1.0)
    assert t.is_alive()  # 두 번째는 작업 행 잠금에서 기다린다
    db1.commit()
    db1.close()
    t.join(10)
    assert "err" in results and "db" not in results and "out" not in results
    assert len(_rows(eng, job)) == 2
