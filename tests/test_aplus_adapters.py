"""A+ 단계 BE 어댑터(app/aplus_adapters.py) — 고정 규격 바이트 · StageReport · AdapterFailed 변환. 운영 흐름에는 연결하지 않았다.

단계 실행 · 분류 자체는 tests/test_aplus_handoff.py 가 본다. 여기서는 BE 경계(고정 바이트로 규격 만들기 · 보고 변환)만 본다.
"""
from __future__ import annotations

import pytest

from app.aplus_adapters import HandoffAplus, aplus_result_from_report
from app.ai_adapters import AdapterFailed
from app.flows.aplus_pin import current_spec_pin
from pipeline.handoff import aplus as h
from pipeline.types import AplusLabelResult

PIN = current_spec_pin()
IDENT = {"execution_id": "r1", "attempt_id": "a1"}
MANIFEST = {"k": "v"}


def _label_result(status="ok"):
    raw = {"status": status, "checked": {"input_fingerprint": "f" * 64, "spec_version": PIN.version, "llm_called": True,
                                         "sent_section_keys": []}}
    raw.update({"labels": []} if status == "ok" else {"labels": None, "error": "boom"})
    return AplusLabelResult.model_validate(raw)


@pytest.fixture
def adapter(monkeypatch):
    monkeypatch.setattr(h._label, "validate_config", lambda cfg, need_api_key: "prompt")
    return HandoffAplus(cfg={"aplus_label": {}}, llm=object())


def test_pinned_bytes_mismatch_is_failed_report_without_running(adapter, monkeypatch):
    monkeypatch.setattr(h._label, "run", lambda *a, **k: pytest.fail("부르면 안 된다"))
    r = adapter.run_step("label", identity=IDENT, manifest=MANIFEST, spec_raw=PIN.raw + b" ", spec_sha256=PIN.sha256,
                         inputs={"sections": ["s"]})
    assert (r.stage, r.outcome, r.failure.kind, r.payload) == ("aplus_label", "failed", "input_invalid", None)
    with pytest.raises(AdapterFailed) as e:
        aplus_result_from_report(r)
    assert (e.value.code, e.value.retryable) == ("APLUS_LABEL_INPUT_INVALID", False)


def test_completed_report_from_pinned_spec(adapter, monkeypatch):
    seen = {}

    def fake(sections, spec, cfg, *, llm=None, recorder=None):
        seen["sha"] = spec.sha256
        return _label_result()

    monkeypatch.setattr(h._label, "run", fake)
    r = adapter.run_step("label", identity=IDENT, manifest=MANIFEST, spec_raw=PIN.raw, spec_sha256=PIN.sha256,
                         inputs={"sections": ["s1", "s2"]})
    assert seen["sha"] == PIN.sha256  # 고정 바이트로 만든 규격을 썼다
    assert (r.stage, r.outcome, r.target_count, r.execution_id, r.attempt_id) == ("aplus_label", "completed", 2, "r1", "a1")
    assert r.implementation == {"spec_version": PIN.version, "spec_sha256": PIN.sha256}
    assert aplus_result_from_report(r)["status"] == "ok"


def test_failed_report_becomes_adapter_failed_with_report_retryable(adapter, monkeypatch):
    def fake(sections, spec, cfg, *, llm=None, recorder=None):
        recorder({"stage": "aplus_label", "status": "call_failed"})
        return _label_result("failed")

    monkeypatch.setattr(h._label, "run", fake)
    r = adapter.run_step("label", identity=IDENT, manifest=MANIFEST, spec_raw=PIN.raw, spec_sha256=PIN.sha256, inputs={"sections": ["s"]})
    with pytest.raises(AdapterFailed) as e:
        aplus_result_from_report(r)
    assert (e.value.code, e.value.retryable) == ("APLUS_LABEL_MODEL_CALL_FAILED", True)


def test_skipped_is_payload_not_failure(adapter):
    r = adapter.run_step("label", identity=IDENT, manifest=MANIFEST, spec_raw=PIN.raw, spec_sha256=PIN.sha256, inputs={"sections": []})
    assert (r.outcome, r.skip_reason) == ("skipped", "no_targets")
    assert aplus_result_from_report(r) == {}


def test_unknown_step_and_identity_stage_mismatch(adapter):
    with pytest.raises(ValueError):
        adapter.run_step("render", identity=IDENT, manifest=MANIFEST, spec_raw=PIN.raw, spec_sha256=PIN.sha256, inputs={})
    with pytest.raises(ValueError):
        adapter.run_step("label", identity={**IDENT, "stage": "aplus_plan"}, manifest=MANIFEST, spec_raw=PIN.raw,
                         spec_sha256=PIN.sha256, inputs={"sections": []})


def test_generation_and_render_stages_dispatched():
    """A+ 생성 다섯 단계는 실행 표와 큐 보내기(TASK_BY_STAGE — 한 태스크 run_aplus_stage)에 모두 있다(A 12-03 ① 실제 흐름 연결).
    측정 단계 aplus_render 는 측정 호출 연결(12-04)로 run_aplus_render(큐 cpu — 서버 Chromium 워커)로 보낸다."""
    from app import execution
    from app.celery_app import celery_app

    assert set(execution.APLUS_STAGES) <= set(execution.STAGE_TASK)
    assert {s: execution.TASK_BY_STAGE.get(s) for s in execution.APLUS_STAGES} == {
        s: "app.tasks.run_aplus_stage" for s in execution.APLUS_STAGES}
    assert execution.APLUS_RENDER_STAGE in execution.STAGE_TASK
    assert execution.TASK_BY_STAGE[execution.APLUS_RENDER_STAGE] == "app.tasks.run_aplus_render"
    assert celery_app.conf.task_routes["app.tasks.run_aplus_render"] == {"queue": "cpu"}  # run_preview · run_render 와 같은 워커
    # 슬롯 규칙 검사(aplus_slot_check — AI 회신 12-05 · 0026)는 run_aplus_slot_check(큐 cpu — 모델 호출 없음)
    assert execution.TASK_BY_STAGE[execution.APLUS_SLOT_CHECK_STAGE] == "app.tasks.run_aplus_slot_check"
    assert celery_app.conf.task_routes["app.tasks.run_aplus_slot_check"] == {"queue": "cpu"}
    assert {s for s in execution.TASK_BY_STAGE if s.startswith("aplus")} == (
        set(execution.APLUS_STAGES) | {execution.APLUS_RENDER_STAGE, execution.APLUS_SLOT_CHECK_STAGE})
