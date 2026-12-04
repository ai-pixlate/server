"""A+ 단계 실행 배치(A 결정 2026-12-02) — 등록된 aplus_* 단계를 실제 실행 구조에서 본다(로컬 연결 검증 · 활성화 아님).

하류 실행 안의 job 단위 시도(task_type 'aplus')를 직접 만든다 — 진행 판정의 시도 생성 · 큐 보내기 전체 흐름은 tests/test_aplus_flow.py.
확인: 같은 인계 재전달 · 다른 시도의 결과 판 중복 · 만료 복구 재계산 금지 · 워커 실패 자동 재시도 금지 · 수동 재시도는 구조상 가능 ·
공개 작업 상태 · JOB-08 분류에서 빠짐 · 압축 호출 실패는 결과(1차 번역 사용)로 채택.
"""
from __future__ import annotations

import pytest
from sqlalchemy import text

from app import execution, recovery
from app.execution import Envelope
from app.flows import aplus_flow, aplus_stage
from app.flows.aplus_result import ResultValues
from pipeline.handoff import aplus as h
from tests.exec_db import requires_db, seed_job
from tests.test_aplus_stage import _plan, _report
from tests.test_exec_recovery import _expire, _q, dburl, env  # noqa: F401 — 픽스처 재사용


def _setup(stages=("aplus_plan",)):
    from app import db as app_db

    with app_db.engine.begin() as c:
        job = seed_job(c)["job"]
        c.execute(text("UPDATE job SET status = 'processing', current_step = 'N4' WHERE id = :j"), {"j": job})
    db = app_db.SessionLocal()
    try:
        execution.lock_job(db, job)
        run = execution.lock_task(db, execution.create_run(db, job, "downstream", {"section_ids": [], "aplus_test": True}))
        atts = {s: execution.create_attempt(db, run=run, stage=s, unit_id=job, manifest={"stage": s}, target_count=1) for s in stages}
        db.commit()
    finally:
        db.close()
    return job, run["id"], atts


def _handoff(att, payload):
    lease = execution.acquire(att, "aplus-worker")
    hd = execution.register_handoff(lease, Envelope(outcome="done", target_count=1, input_fingerprint=lease.fingerprint, payload=payload))
    return lease, hd["id"]


def _att(att):
    return _q("SELECT status, error_code, task_type, unit_type, run_kind FROM job_async_task WHERE id = :t", t=att)[0]


def _attempts(job, stage):
    return _q("SELECT id, status, retry_origin FROM job_async_task WHERE job_id = :j AND stage = :s ORDER BY id", j=job, s=stage)


def test_registry_tables_and_retry_policy():
    for s in execution.APLUS_STAGES:
        assert execution.STAGE_TASK[s] == ("aplus", "job") and execution.STAGE_RUN_KIND[s] == "downstream"
        assert execution.TASK_BY_STAGE[s] == "app.tasks.run_aplus_stage"  # 큐 보내기 연결(12-03 ① — app.flows.aplus_flow · 큐 cpu)
        handler = execution.handler_for(s)
        assert isinstance(handler, aplus_flow.AplusStepHandler) and isinstance(handler.inner, aplus_stage.AplusReportHandler)
    assert isinstance(execution.handler_for("aplus_cutout"), aplus_flow.AplusCutoutResultHandler)  # 결과 판 채택 자리
    assert execution.TASK_BY_STAGE[execution.APLUS_RENDER_STAGE] == "app.tasks.run_aplus_render"  # 측정 호출 연결(12-04 · 큐 cpu)
    assert execution.automatic_retry_allowed({"stage": execution.APLUS_RENDER_STAGE}, "auto") is False
    for s in execution.APLUS_STAGES:
        for origin in ("auto", "recovery"):
            assert execution.automatic_retry_allowed({"stage": s}, origin) is False  # 자동 · 복구 재계산 금지


@requires_db
def test_adopt_then_redelivery_is_noop(env):
    job, run, atts = _setup()
    lease, hid = _handoff(atts["aplus_plan"], {"report": _report("plan", "completed", _plan())})
    out = execution.adopt(hid, lease)
    assert out.status == "done" and out.verify_result["stage"] == "aplus_plan"
    assert _att(atts["aplus_plan"])["status"] == "done"
    assert execution.adopt(hid, lease) is None  # 같은 인계 재전달 — 정상 중복 처리


@requires_db
def test_compress_call_failure_is_result_not_failure(env):
    job, run, atts = _setup(("aplus_compress",))
    lease, hid = _handoff(atts["aplus_compress"], {"report": _report("compress", "failed", kind="model_call_failed")})
    out = execution.adopt(hid, lease)
    assert out.status == "done" and out.verify_result["fallback"] == {"kind": "model_call_failed", "use": "primary_translation"}


@requires_db
def test_failed_report_fails_without_auto_retry(env):
    job, run, atts = _setup(("aplus_label",))
    lease, hid = _handoff(atts["aplus_label"], {"report": _report("label", "failed", kind="model_call_failed")})
    out = execution.adopt(hid, lease)
    assert (out.status, out.error_code, out.dispatch) == ("failed", "APLUS_LABEL_MODEL_CALL_FAILED", [])
    assert [a["status"] for a in _attempts(job, "aplus_label")] == ["failed"]  # 보고 retryable=True 여도 자동 재시도 없음


@requires_db
def test_worker_failure_retryable_has_no_auto_retry(env):
    job, run, atts = _setup(("aplus_plan",))
    lease = execution.acquire(atts["aplus_plan"], "aplus-worker")
    assert execution.fail_attempt(lease, "MODEL_TIMEOUT", "모델 호출 뒤 타임아웃", retryable=True) == []
    assert [a["status"] for a in _attempts(job, "aplus_plan")] == ["failed"]


@requires_db
def test_lease_expiry_recovery_does_not_recompute_but_manual_retry_possible(env):
    from app import db as app_db

    job, run, atts = _setup(("aplus_plan",))
    execution.acquire(atts["aplus_plan"], "crashed-worker")
    _expire(atts["aplus_plan"])
    recovery.sweep()
    rows = _attempts(job, "aplus_plan")
    assert [(r["status"], r["retry_origin"]) for r in rows] == [("failed", None)]  # 복구 재계산(새 시도) 없음
    assert _att(atts["aplus_plan"])["error_code"] == "LEASE_EXPIRED"
    db = app_db.SessionLocal()
    try:  # 수동 재시도는 구조상 가능(한도 기본 2 유지) — 공개 경로는 계약 뒤
        new = execution.create_retry(db, atts["aplus_plan"], "user")
        db.commit()
    finally:
        db.close()
    assert [r["retry_origin"] for r in _attempts(job, "aplus_plan")] == [None, "user"] and new


@requires_db
def test_duplicate_result_from_other_attempt_is_rejected_in_execution(env, monkeypatch):
    values = lambda source: ResultValues(module_state=lambda m: "t", text_origin=lambda m, s: "x", omitted_reason=lambda p: "t")  # noqa: E731
    for s in ("aplus_recheck", "aplus_cutout"):  # 서로 다른 두 시도의 결과 판 중복을 보려고 시험에서만 두 단계에 결과 판 핸들러를 끼운다
        monkeypatch.setitem(execution._handlers, s, aplus_stage.AplusResultHandler(values))
    job, run, atts = _setup(("aplus_recheck", "aplus_cutout"))
    payload = {"plan": _report("plan", "completed", _plan()), "compress": None}
    l1, h1 = _handoff(atts["aplus_recheck"], payload)
    assert execution.adopt(h1, l1).status == "done"
    l2, h2 = _handoff(atts["aplus_cutout"], payload)
    out = execution.adopt(h2, l2)
    assert (out.status, out.error_code) == ("failed", "ADOPTION_REJECTED")
    assert _q("SELECT state FROM task_handoff WHERE id = :h", h=h2)[0]["state"] == "rejected"
    assert _q("SELECT count(*) AS n FROM aplus_result WHERE job_id = :j", j=job)[0]["n"] == 1


@requires_db
def test_public_task_views_exclude_aplus(env):
    from app import db as app_db
    from app.flows import downstream, status

    job, run, atts = _setup(("aplus_plan",))
    lease = execution.acquire(atts["aplus_plan"], "aplus-worker")
    execution.fail_attempt(lease, "X", "실패", retryable=False)
    db = app_db.SessionLocal()
    try:
        jrow = dict(db.execute(text("SELECT * FROM job WHERE id = :j"), {"j": job}).mappings().one())
        assert all(i["taskType"] != "aplus" for i in status.task_status(db, jrow)["items"])
        db.execute(text("UPDATE job SET status = 'failed' WHERE id = :j"), {"j": job})
        plan = downstream.job_retry_plan(db, job)
        assert all(i["stage"] not in execution.APLUS_STAGES for k in ("retry", "fallback", "blocking", "unsupported") for i in plan[k])
        db.rollback()
    finally:
        db.close()
