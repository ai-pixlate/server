"""번역문 LLM 규제 판정(translation_review) BE 연결 골격 — 가짜 모델 · 실제 PostgreSQL · 메모리 저장소.

판정 모델은 **가짜**(pipeline.handoff.examples.FakeReview 와 그 변형)다. 유료 모델 · 실제 S3 를 부르지 않는다.
운영 경로는 켜지 않는다 — 이 시험 안에서만 단계 표(execution.STAGE_TASK · STAGE_RUN_KIND)와 단계 핸들러(execution._handlers)에
translation_review 를 끼우고, run_scope.active_checks 를 SQL 로 ["llm"] 로 바꿔 기존 실행 구조(실행 · 시도 · 인계 · 채택)에 연결한다.
대역 결과는 실제 Gemini 판정 결과가 아니다.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from app import execution
from app import llm_review as lr
from pipeline.handoff import examples as ex
from pipeline.vlm import LlmReply, VlmError
from tests.exec_db import requires_db
from tests.test_exec_downstream import dburl, env  # noqa: F401  (픽스처)

ROOT = Path(__file__).resolve().parents[1]


# ── 운영 경로 비활성(DB 불필요) ──────────────────────────────────────────────
def test_operational_path_not_wired():
    import app.flows  # noqa: F401 — 운영 핸들러 등록
    from app.flows import text_check

    assert lr.STAGE not in execution.TASK_BY_STAGE and lr.STAGE not in execution.STAGE_TASK
    assert lr.STAGE not in execution.STAGE_RUN_KIND and lr.STAGE not in execution._handlers  # import 만으로 등록하지 않는다
    with pytest.raises(execution.ExecutionError):
        execution.handler_for(lr.STAGE)
    assert "llm" not in text_check.SUPPORTED_CHECKS  # 활성 검사 설정이 llm 을 거절한다(기존 동작 유지)
    assert not lr.model_connected()  # 기본 모델은 「연결 전」 — 실제 모델을 기본값으로 부르지 않는다
    # 운영 진입점(app/flows · app/tasks · app/main · app/recovery)이 이 모듈을 import 하지 않는다
    for p in [*(ROOT / "app" / "flows").glob("*.py"), ROOT / "app" / "tasks.py", ROOT / "app" / "main.py", ROOT / "app" / "recovery.py"]:
        assert not re.search(r"\bllm_review\b", p.read_text(encoding="utf-8")), p.name


def test_unresolved_is_not_done_or_not_needed():
    """미등록(시도 없음 · 결과 없음)은 「대상 없음 · 활성 아님 · 등록 · 재사용」과 섞이지 않는다 — 호출부가 검사 완료로 세지 않게."""
    assert lr.UNRESOLVED == {lr.UNRESOLVED_KEYS, lr.UNRESOLVED_REQUEST_BUILD, lr.UNRESOLVED_REQUEST_INVALID, lr.UNRESOLVED_REQUEST_STORE}
    assert not lr.UNRESOLVED & {lr.REGISTERED, lr.REUSED, lr.NO_TARGETS, lr.NOT_APPLICABLE}


def test_translation_review_auto_rerun_still_blocked():
    """기존 정책 유지 — translation_review 는 작업 자동 재실행 · 만료 복구 재계산을 하지 않는다(E7)."""
    assert execution.automatic_retry_allowed({"stage": lr.STAGE}, "auto") is False
    assert execution.automatic_retry_allowed({"stage": lr.STAGE}, "recovery") is False


# ── 채택 변환(E3) 단위 ─────────────────────────────────────────────────────
def _block(flags, judgments):
    return {"block_key": "blk_1", "flags": flags, "judgments": judgments}


def _flag(ext, **kw):
    return {"type": "regulatory", "producer": lr.PRODUCER, "revision": 2, "external_id": ext, "judgment": "risk",
            "undetermined_reason": None, "problem_text": "cure", "start": 0, "end": 4, "location_key": "loc_001",
            "detected_in": "translation", "detected_by": "llm", **kw}


VERDICTS = {"RG-1": "regulated", "RG-2": "conditional"}


def test_stored_flags_keep_identity_verdict_reason_and_conditions():
    """B안(사용자 결정 2026-12-02): external_id 보존 + dictionary_id + 공급 스냅샷 판정값, 이유 · 조건은 각각 원문 그대로."""
    overlap = "조건 확인 필요 — 시험값(SPF 측정)이 없어 판단할 수 없다"  # 이유 문장에 조건이 겹쳐도 자르지 않는다(AI-12-1)
    js = [{"external_id": "RG-1", "judgment": "undetermined", "reason": overlap, "unverified_conditions": ["SPF 측정값"]},
          {"external_id": "RG-2", "judgment": "risk", "reason": "판단 이유", "unverified_conditions": []}]
    out = lr.stored_flags(_block([_flag("RG-1", judgment="undetermined", undetermined_reason="condition_unverifiable"), _flag("RG-2")],
                                 js), {"RG-1": 11, "RG-2": 12}, VERDICTS)
    assert [(f["external_id"], f["dictionary_id"]) for f in out] == [("RG-1", 11), ("RG-2", 12)]
    # 금지 항목의 condition_unverifiable 은 금지로 남는다(AI-30 · 31) — judgment · undetermined_reason 은 AI 값 그대로
    assert out[0]["dictionary_verdict_status"] == "regulated" and out[0]["undetermined_reason"] == "condition_unverifiable"
    assert out[0]["reason"] == overlap and out[0]["unverified_conditions"] == ["SPF 측정값"]
    assert out[1]["dictionary_verdict_status"] == "conditional" and out[1]["judgment"] == "risk"
    assert out[1]["producer"] == lr.PRODUCER and out[1]["detected_by"] == "llm" and out[1]["location_key"] == "loc_001"


@pytest.mark.parametrize("flags,judgments,ids,verdicts", [
    ([_flag("RG-1")], [], {"RG-1": 1}, VERDICTS),  # 대응 판정 없음
    ([_flag("RG-1")], [{"external_id": "RG-1"}, {"external_id": "RG-1"}], {"RG-1": 1}, VERDICTS),  # 대응 판정 2건
    ([_flag("RG-1")], [{"external_id": "RG-1", "reason": "x"}], {}, VERDICTS),  # DB id 없음
    ([_flag("RG-1", producer="translation_validation")], [{"external_id": "RG-1"}], {"RG-1": 1}, VERDICTS),  # 다른 producer
    ([_flag("RG-1")], [{"external_id": "RG-1", "reason": "x"}], {"RG-1": 1}, {}),  # 공급 스냅샷 판정값 없음 — 추정하지 않음
])
def test_stored_flags_reject_whole_report(flags, judgments, ids, verdicts):
    with pytest.raises(execution.AdoptionRejected) as e:
        lr.stored_flags(_block(flags, judgments), ids, verdicts)
    assert e.value.code == "CHECK_RESULT_INVALID"


def test_supplied_verdicts_from_snapshot_only():
    p = {"supplied_items": {"check": [{"external_id": "RG-1", "verdict_status": "regulated"},
                                      {"external_id": "RG-2", "verdict_status": "conditional"}], "reference": []}}
    assert lr.supplied_verdicts(p) == VERDICTS
    for bad in ({}, {"supplied_items": {"check": [{"external_id": "RG-1", "verdict_status": "regulated"}] * 2}},
                {"supplied_items": {"check": [{"external_id": "RG-1"}]}}):
        with pytest.raises(execution.AdoptionRejected):
            lr.supplied_verdicts(bad)


def test_llm_flags_do_not_hide_or_alter_rule_signal():
    """결합할 수 없는 LLM 결과가 섞여도 이미 유효한 규칙 신호는 그대로 나간다(사용자 결정 2026-12-02 — 기존 신호를 없애지 않음).
    develop 규칙 신호 함수 기준: LLM producer flag 는 대응하지 않는다."""
    from app.flows import text_check

    rule = {"type": "regulatory", "producer": "translation_validation", "revision": 1, "dictionary_id": 1,
            "dictionary_verdict_status": "regulated", "detected_by": "rule"}
    llm = {**_flag("RG-1"), "dictionary_id": 1, "dictionary_verdict_status": "regulated", "reason": "LLM 이유", "unverified_conditions": []}
    settled = {"state": "settled", "inputKey": "k"}
    assert text_check.check_signals([rule, llm], settled) == text_check.check_signals([rule], settled) != []
    assert text_check.check_signals([llm], settled) == []


# ── 실행 구조 연결(DB) ─────────────────────────────────────────────────────
class AlwaysFail:
    """호출마다 실패하는 가짜 모델(일시 호출 장애 흉내)."""

    config = {"model": "fake"}

    def __init__(self):
        self.calls = 0

    def __call__(self, prompt, payload, image):
        self.calls += 1
        raise VlmError("합성: 호출 실패")


class Insufficient:
    """FakeReview 응답에서 지정 대상의 첫 no_risk 를 undetermined(insufficient_evidence, 위치 없음)로 바꾼다(E5 보존 확인용)."""

    config = {"model": "fake"}

    def __init__(self):
        self.base = ex.FakeReview()

    def __call__(self, prompt, payload, image):
        data = json.loads(self.base(prompt, payload, image).text)
        row = next(r for r in data["results"] if r["judgment"] == "no_risk" and r["mention"] == "absent")
        row.update(judgment="undetermined", undetermined_reason="insufficient_evidence", basis=[], reason="합성: 근거 부족")
        return LlmReply(text=json.dumps(data, ensure_ascii=False), usage=None, finish_reason="STOP")


@pytest.fixture
def llm(env, monkeypatch):
    """시험 안에서만 translation_review 를 실행 구조에 끼운다(운영 표 · 등록은 바꾸지 않음 — monkeypatch 로 원복)."""
    import app.flows  # noqa: F401 — 다른 단계 핸들러를 먼저 등록해 둔다(handler_for 가 비어 있을 때만 import 하므로)
    from app.flows import text_check
    from pipeline.config import load_config

    monkeypatch.delenv(text_check.ACTIVE_ENV, raising=False)  # 규칙 검사는 끈 채로 N5 까지
    monkeypatch.setitem(execution.STAGE_TASK, lr.STAGE, ("verify", "section"))  # 0015 가 DB 에 허용한 조합
    monkeypatch.setitem(execution.STAGE_RUN_KIND, lr.STAGE, "downstream")
    monkeypatch.setitem(execution._handlers, lr.STAGE, lr.LlmReviewHandler())
    lr.set_config(lambda: load_config())
    fake = ex.FakeReview()
    lr.set_model(fake)
    yield fake
    lr.set_model(None)
    lr.set_config(None)


def _n5_with_llm(ids, env, monkeypatch):
    """하류 실행의 run_scope 는 DB 트리거로 바꿀 수 없으므로, 실행을 만드는 proceed 시점의 활성 검사 구성만 대역으로 ["llm"] 을 준다
    (운영 설정 PIXLATE_ACTIVE_CHECKS 는 llm 을 거절한다 — 그 검사는 바꾸지 않는다). 규칙 검사는 활성에 없으므로 등록되지 않는다."""
    from app.flows import text_check
    from tests.test_exec_downstream import _q, _step

    monkeypatch.setattr(text_check, "configured_active_checks", lambda: ["llm"])
    ids["c"].post(f"/v1/jobs/{ids['job']}/sections/proceed")
    env["q"].drain()
    assert _step(ids) == ("review", "N5")
    scope = _q("SELECT run_scope FROM job_async_task WHERE job_id = :j AND run_kind = 'downstream'", j=ids["job"])[0]["run_scope"]
    assert scope["active_checks"] == ["llm"]


def _section_blocks(ids):
    """대상 블록이 2개 이상인 포함 섹션과 그 블록 id(순서대로)."""
    from tests.test_exec_downstream import _q

    rows = _q("SELECT tb.id, tb.section_id FROM text_block tb JOIN section s ON s.id = tb.section_id WHERE s.job_id = :j "
              "AND s.bucket = 'include' AND tb.is_excluded = false AND tb.trans_1 IS NOT NULL AND btrim(tb.source_ko) <> '' "
              "ORDER BY tb.section_id, tb.block_order, tb.id", j=ids["job"])
    by: dict[int, list[int]] = {}
    for r in rows:
        by.setdefault(r["section_id"], []).append(r["id"])
    sid = next(s for s, bs in by.items() if len(bs) >= 2)
    return sid, by[sid]


def _register(ids, sid):
    from app import db as app_db

    db = app_db.SessionLocal()
    try:
        execution.lock_job(db, ids["job"])
        run = execution.active_run(db, ids["job"], "downstream")
        reg = lr.register(db, execution.lock_task(db, run["id"]), sid, origin="test")
        db.commit()
        return reg
    finally:
        db.close()


def _att(aid):
    from tests.test_exec_downstream import _q

    return _q("SELECT id, status, is_current, error_code, error_message, retry_count, max_retry, task_type, unit_type, input_manifest "
              "FROM job_async_task WHERE id = :t", t=aid)[0]


def _handoff(aid):
    from tests.test_exec_downstream import _q

    return _q("SELECT state, outcome, payload, reject_reason, verify_result FROM task_handoff WHERE task_id = :t ORDER BY id", t=aid)


def _flags(bid):
    from tests.test_exec_downstream import _q

    return _q("SELECT compliance_flags FROM text_block WHERE id = :b", b=bid)[0]["compliance_flags"] or []


def _llm_attempts(job):
    from tests.test_exec_downstream import _q

    return _q("SELECT id, status, is_current FROM job_async_task WHERE job_id = :j AND stage = 'translation_review' ORDER BY id", j=job)


def _set_trans(bid, txt):
    from tests.test_exec_downstream import _q

    _q("UPDATE text_block SET trans_1 = :t WHERE id = :b", t=txt, b=bid)


@requires_db
def test_register_execute_adopt_stores_llm_flags(llm, env, monkeypatch):
    from tests.test_exec_downstream import _q, _to_n3

    ids = _to_n3(env)
    _n5_with_llm(ids, env, monkeypatch)
    sid, (b1, b2, *_rest) = _section_blocks(ids)
    _set_trans(b1, "This cream can cure dry skin.")  # RG-901(regulated · 근거 있음) → risk
    _set_trans(b2, "An anti-wrinkle formula.")  # RG-902(conditional) → undetermined(condition_unverifiable)
    rule_flag = {"type": "regulatory", "producer": "translation_validation", "revision": 1, "dictionary_id": 999,
                 "external_id": "RG-901", "dictionary_verdict_status": "regulated", "reason": "규칙 사전 사유",
                 "detected_in": "translation", "detected_by": "rule"}  # 같은 항목의 규칙 flag — 사유 · 판정값이 LLM 채택으로 바뀌면 안 된다
    _q("UPDATE text_block SET compliance_flags = CAST(:f AS jsonb) WHERE id = :b", f=json.dumps([rule_flag]), b=b1)
    reg = _register(ids, sid)
    assert reg.status == lr.REGISTERED
    att = _att(reg.attempt_id)
    assert (att["status"], att["task_type"], att["unit_type"], att["max_retry"]) == ("pending", "verify", "section", 0)
    m = att["input_manifest"]
    assert set(m["input_keys"]) >= {f"blk_{b1}", f"blk_{b2}"} and m["request_ref"]["key"].startswith(f"input/{ids['job']}/translation_review/")
    assert "cure" not in json.dumps(m) and "anti-wrinkle" not in json.dumps(m)  # 불변 명세에는 콘텐츠 없이 해시만
    assert env["q"].messages == [] or all(n != "app.tasks.run_translation_review" for n, _ in env["q"].messages)  # dispatch 없음

    # 등록 뒤 현재 사전 판정값이 바뀌어도 flag 분류는 요청 당시 공급 스냅샷 값이다(현재 사전값으로 덮어쓰지 않음)
    _q("UPDATE expression_dictionary SET verdict_status = 'conditional' WHERE external_id = 'RG-901'")
    _q("UPDATE expression_dictionary SET verdict_status = 'regulated' WHERE external_id = 'RG-902'")
    assert lr.execute(reg.attempt_id)["status"] == "done" and llm.calls >= 1
    att = _att(reg.attempt_id)
    assert att["status"] == "done"
    [h] = _handoff(reg.attempt_id)
    assert h["state"] == "adopted" and h["outcome"] == "done"
    payload = h["payload"]["translation_review"]
    judged = {(b["block_key"], j["external_id"]): j["judgment"] for b in payload["blocks"] for j in b["judgments"]}
    assert judged[(f"blk_{b1}", "RG-901")] == "risk" and judged[(f"blk_{b2}", "RG-902")] == "undetermined"
    assert "no_risk" in judged.values() and payload["supplied_items"]["check"] and payload["scope"]["check_item_ids"]  # 전체 보존

    dict_id = {r["external_id"]: r["id"] for r in _q("SELECT external_id, id FROM expression_dictionary")}
    f1 = _flags(b1)
    assert rule_flag in f1  # 다른 producer flag 보존
    [risk] = [f for f in f1 if f["producer"] == lr.PRODUCER]
    assert risk["dictionary_id"] == dict_id["RG-901"] and risk["external_id"] == "RG-901" and risk["judgment"] == "risk"
    assert risk["dictionary_verdict_status"] == "regulated"  # 요청 당시 값(현재 사전은 conditional 로 바뀜)
    assert risk["reason"] == "합성: 사전 사유에 해당하는 주장" and risk["unverified_conditions"] == []
    assert risk["problem_text"].lower() == "cure" and risk["detected_by"] == "llm"
    [cond] = [f for f in _flags(b2) if f["producer"] == lr.PRODUCER]
    assert cond["undetermined_reason"] == "condition_unverifiable" and cond["unverified_conditions"] == ["합성: 상품 시험값 확인 필요"]
    assert cond["external_id"] == "RG-902" and cond["dictionary_verdict_status"] == "conditional"  # 요청 당시 값
    assert h["verify_result"]["blocks"][str(b1)]["flags"] == 1

    # 공개 신호에는 나가지 않는다(규칙 검사 신호 함수는 translation_llm_review 를 대응하지 않음 — 공개 쪽은 이번 범위 밖)
    from app.flows import text_check

    assert text_check.check_signals([risk, cond], {"state": "settled", "inputKey": "x"}) == []

    # 같은 입력이면 재사용, 같은 섹션 다른 블록 문구가 바뀌면 모든 대상 키가 바뀌어 새 시도가 이전 시도를 대체한다(contract 7.2)
    assert _register(ids, sid) == lr.Registration(lr.REUSED, attempt_id=reg.attempt_id)
    _set_trans(b2, "A smoothing formula.")
    reg2 = _register(ids, sid)
    assert reg2.status == lr.REGISTERED and reg2.attempt_id != reg.attempt_id
    k1, k2 = m["input_keys"], _att(reg2.attempt_id)["input_manifest"]["input_keys"]
    assert all(k1[k] != k2[k] for k in k1)
    assert [a["is_current"] for a in _llm_attempts(ids["job"])] == [False, True]

    # 새 결과 채택은 자기 producer flag 만 교체한다(b2 조건부 flag 가 사라지고 b1 risk 는 다시 생김 · 규칙 flag 유지)
    assert lr.execute(reg2.attempt_id)["status"] == "done"
    assert [f for f in _flags(b2) if f["producer"] == lr.PRODUCER] == []
    assert rule_flag in _flags(b1) and len([f for f in _flags(b1) if f["producer"] == lr.PRODUCER]) == 1


@requires_db
def test_input_change_before_adoption_rejects_whole_report(llm, env, monkeypatch):
    from tests.test_exec_downstream import _to_n3

    ids = _to_n3(env)
    _n5_with_llm(ids, env, monkeypatch)
    sid, (b1, b2, *_rest) = _section_blocks(ids)
    _set_trans(b1, "This cream can cure dry skin.")
    reg = _register(ids, sid)
    _set_trans(b2, "Changed after registration.")  # 실행 전에 같은 섹션 다른 블록이 바뀜
    lr.execute(reg.attempt_id)
    att = _att(reg.attempt_id)
    assert att["status"] == "failed" and att["error_code"] == "INPUT_CHANGED"
    [h] = _handoff(reg.attempt_id)
    assert h["state"] == "rejected"
    assert [f for f in _flags(b1) if f["producer"] == lr.PRODUCER] == []  # 부분 채택 없음
    assert len(_llm_attempts(ids["job"])) == 1  # 거절만으로 새 시도를 만들지 않는다


@requires_db
def test_model_call_failure_is_final_without_rerun(llm, env, monkeypatch):
    from tests.test_exec_downstream import _to_n3

    ids = _to_n3(env)
    _n5_with_llm(ids, env, monkeypatch)
    sid, (b1, *_rest) = _section_blocks(ids)
    _set_trans(b1, "This cream can cure dry skin.")
    bad = AlwaysFail()
    lr.set_model(bad)
    reg = _register(ids, sid)
    lr.execute(reg.attempt_id)
    att = _att(reg.attempt_id)
    # errorCode 는 정본에 LLM 전용 값이 없어 비운다 → execution 기존 기본값. kind 는 메시지 · 인계 payload 에 남는다
    assert att["status"] == "failed" and att["error_code"] == "FAILED" and "model_call_failed" in att["error_message"]
    [h] = _handoff(reg.attempt_id)
    assert h["state"] == "adopted" and h["outcome"] == "failed"
    assert h["payload"]["failure"]["kind"] == "model_call_failed" and h["payload"]["translation_review"]["chunks"]
    assert len(_llm_attempts(ids["job"])) == 1  # 작업 자동 재실행 없음(E7)
    assert [f for f in _flags(b1) if f["producer"] == lr.PRODUCER] == []


@requires_db
def test_response_invalid_is_failed(llm, env, monkeypatch):
    from tests.test_exec_downstream import _to_n3

    ids = _to_n3(env)
    _n5_with_llm(ids, env, monkeypatch)
    sid, (b1, *_rest) = _section_blocks(ids)
    _set_trans(b1, "This cream can cure dry skin.")
    lr.set_model(ex.FakeReview(bad_anchor=True))
    reg = _register(ids, sid)
    lr.execute(reg.attempt_id)
    att = _att(reg.attempt_id)
    assert att["status"] == "failed" and "response_invalid" in att["error_message"]
    assert [f for f in _flags(b1) if f["producer"] == lr.PRODUCER] == []


@requires_db
def test_model_not_connected_never_calls(llm, env, monkeypatch):
    from tests.test_exec_downstream import _to_n3

    ids = _to_n3(env)
    _n5_with_llm(ids, env, monkeypatch)
    sid, _ = _section_blocks(ids)
    lr.set_model(None)
    reg = _register(ids, sid)
    lr.execute(reg.attempt_id)
    att = _att(reg.attempt_id)
    assert att["status"] == "failed" and att["error_code"] == "AI_ADAPTER_UNAVAILABLE"


@requires_db
def test_insufficient_evidence_preserved_without_location(llm, env, monkeypatch):
    """E5 — insufficient_* 판정은 보존한다(위치 네 필드 null 1건). 신호 변환은 이번 범위 밖."""
    from tests.test_exec_downstream import _to_n3

    ids = _to_n3(env)
    _n5_with_llm(ids, env, monkeypatch)
    sid, (b1, *_rest) = _section_blocks(ids)
    lr.set_model(Insufficient())
    reg = _register(ids, sid)
    assert lr.execute(reg.attempt_id)["status"] == "done"
    stored = [f for bid in _section_blocks(ids)[1] for f in _flags(bid) if f["producer"] == lr.PRODUCER]
    [u] = [f for f in stored if f["undetermined_reason"] == "insufficient_evidence"]
    assert (u["problem_text"], u["start"], u["end"], u["location_key"]) == (None, None, None, None)
    assert u["reason"] == "합성: 근거 부족" and u["unverified_conditions"] == []


@requires_db
def test_not_applicable_without_llm_in_run(llm, env, monkeypatch):
    from tests.test_exec_downstream import _q, _step, _to_n3

    ids = _to_n3(env)
    ids["c"].post(f"/v1/jobs/{ids['job']}/sections/proceed")
    env["q"].drain()
    assert _step(ids) == ("review", "N5")
    sid, _ = _section_blocks(ids)
    assert _register(ids, sid).status == lr.NOT_APPLICABLE  # 실행에 llm 이 고정되지 않았다(활성 검사는 실행 상태에서 추정하지 않음)
    assert _llm_attempts(ids["job"]) == []
    assert _q("SELECT count(*) AS n FROM job_async_task WHERE job_id = :j AND stage = 'text_check'", j=ids["job"])[0]["n"] == 0
