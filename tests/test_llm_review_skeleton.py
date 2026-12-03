"""번역문 LLM 규제 판정(translation_review) BE 연결 · 공개 상태 · 신호 — 가짜 모델 · 실제 PostgreSQL · 메모리 저장소.

판정 모델은 **가짜**(pipeline.handoff.examples.FakeReview 와 그 변형)다. 유료 모델 · 실제 S3 를 부르지 않는다.
운영 기본값은 꺼짐(PIXLATE_ACTIVE_CHECKS 빈 값). 모델 기본값은 실제 경로(GEMINI_API_KEY)지만 시험은 키를 지우고 가짜 모델을 주입한다 —
실제 경로는 「키 없음 → 호출 없이 실패」까지만 확인한다. 대역 결과는 실제 Gemini 판정 결과가 아니다(실제 연결 실측 아님).
"""
from __future__ import annotations

import json

import pytest

from app import execution
from app import llm_review as lr
from pipeline.handoff import examples as ex
from pipeline.vlm import LlmReply, VlmError
from tests.exec_db import requires_db
from tests.test_exec_downstream import dburl, env  # noqa: F401  (픽스처)

LLM_TASK = "app.tasks.run_translation_review"


# ── 연결 · 기본 꺼짐(DB 불필요) ─────────────────────────────────────────────
def test_wired_off_by_default_and_real_model_path(monkeypatch):
    import app.flows  # noqa: F401 — 운영 핸들러 등록
    from app.flows import text_check

    assert execution.STAGE_TASK[lr.STAGE] == ("verify", "section") and execution.STAGE_RUN_KIND[lr.STAGE] == "downstream"
    assert execution.TASK_BY_STAGE[lr.STAGE] == LLM_TASK
    assert isinstance(execution.handler_for(lr.STAGE), lr.LlmReviewHandler)
    import app.tasks as tasks

    assert callable(tasks.run_translation_review)
    assert "llm" in text_check.SUPPORTED_CHECKS
    from app import celery_app

    assert celery_app.celery_app.conf.task_routes[LLM_TASK] == {"queue": "cpu"}  # GEMINI_API_KEY 가 있는 워커(deploy/README.md)
    lr.set_model(None)
    assert lr._model is None  # 기본 = 실제 경로(AI 함수가 설정 · 키로 모델을 만든다)
    monkeypatch.delenv(text_check.ACTIVE_ENV, raising=False)
    assert text_check.configured_active_checks() == []  # 기본 꺼짐 — 운영 활성화는 설정으로만
    monkeypatch.setenv(text_check.ACTIVE_ENV, "llm")
    assert text_check.configured_active_checks() == ["llm"]


def test_unresolved_is_not_done_or_not_needed():
    """미등록은 「대상 없음 · 활성 아님 · 등록 · 재사용」과 섞이지 않는다 — 검사 완료 · 불필요로 세지 않는다(failed 로 보인다)."""
    assert lr.UNRESOLVED == {lr.UNRESOLVED_KEYS, lr.UNRESOLVED_REQUEST_BUILD, lr.UNRESOLVED_REQUEST_INVALID, lr.UNRESOLVED_REQUEST_STORE}
    assert not lr.UNRESOLVED & {lr.REGISTERED, lr.REUSED, lr.NO_TARGETS, lr.NOT_APPLICABLE}


def test_no_auto_or_manual_retry_and_error_codes():
    """BE 결정 12-03 — 자동 재실행 · 복구 재계산 없음(E7) · 수동 재시도 한도 0 · AI 실패 = TRANSLATION_REVIEW_{KIND}."""
    from app.flows import downstream

    assert execution.automatic_retry_allowed({"stage": lr.STAGE}, "auto") is False
    assert execution.automatic_retry_allowed({"stage": lr.STAGE}, "recovery") is False
    assert lr.MAX_RETRY == 0
    assert lr.failure_code("model_call_failed") == "TRANSLATION_REVIEW_MODEL_CALL_FAILED"
    assert lr.failure_code("response_invalid") == "TRANSLATION_REVIEW_RESPONSE_INVALID"
    assert downstream._POLICY[lr.STAGE] == downstream.FALLBACK  # N4 작업 단위 복구에서도 다시 실행하지 않는다


# ── 채택 변환(E3 · B안) 단위 ─────────────────────────────────────────────────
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


# ── 공개 신호 결합(FE 12-03) 단위 ─────────────────────────────────────────────
T = "This cream can cure dry skin."  # cure = [15, 19)
SHA = __import__("app.manifest", fromlist=["sha256_text"]).sha256_text(T)


def _rule(ext="RG-901", verdict="regulated", reason="질병 치료 표방 금지", start=15, end=19, text="cure"):
    return {"type": "regulatory", "producer": "translation_validation", "revision": 1, "dictionary_id": 1, "external_id": ext,
            "dictionary_verdict_status": verdict, "reason": reason, "problem_text": text, "start": start, "end": end,
            "detected_in": "translation", "detected_by": "rule"}


def _llm(ext="RG-901", verdict="regulated", **kw):
    base = {**_flag(ext, problem_text="cure", start=15, end=19), "dictionary_id": 1, "dictionary_verdict_status": verdict,
            "reason": "LLM 판단 이유", "unverified_conditions": []}
    return {**base, **kw}


def _settled(bundle="B1", sha=SHA):
    return {"state": "settled", "inputKey": "k", "_textSha256": sha, "_bundleSha256": bundle}


def _by_item(sigs):
    keys = [(s["code"], s["itemKey"]) for s in sigs]
    assert len(keys) == len(set(keys))  # 목록 키 (blockId, code, itemKey) 는 겹치지 않는다
    return {k: s for k, s in zip(keys, sigs)}


def test_merge_both_axes_current_same_bundle():
    sig = _by_item(lr.block_signals([_rule(), _llm()], _settled(), _settled(), T))[("prohibited_expression", "RG-901")]
    assert sig["reason"] == "질병 치료 표방 금지" and sig["judgmentReason"] == "LLM 판단 이유"  # 규칙 사유 · LLM 이유 따로
    assert sig["regulationVerdict"] == "regulated" and sig["judgment"] == "risk" and sig["undeterminedReason"] is None
    assert sig["unverifiedConditions"] == [] and sig["basisArticle"] is None
    assert sig["locations"] == [{"problemText": "cure", "start": 15, "end": 19}]  # 두 축 같은 구간 = 하나


def test_rule_signal_kept_while_llm_not_settled():
    """최신 규칙 신호는 LLM 진행 · 실패 · 미등록과 관계없이 그대로 — LLM 축은 null."""
    rule_only = [{**s} for s in __import__("app.flows.text_check", fromlist=["x"]).check_signals([_rule()], _settled(), T)]
    for llm_state in (None, {"state": "in_progress", "inputKey": None}, {"state": "failed", "inputKey": None},
                      {"state": "outdated", "inputKey": "old"}, {"state": "missing", "inputKey": None}):
        out = lr.block_signals([_rule(), _llm()], _settled(), llm_state, T)
        assert out == [{**s, **lr.LLM_AXIS_NULL} for s in rule_only]


def test_llm_only_when_rule_not_current():
    out = _by_item(lr.block_signals([_rule(), _llm()], {"state": "in_progress", "inputKey": None}, _settled(), T))
    sig = out[("prohibited_expression", "RG-901")]
    assert sig["reason"] is None and sig["judgmentReason"] == "LLM 판단 이유"  # 규칙 축 없음 — 규칙 사유를 싣지 않는다
    assert sig["regulationVerdict"] == "regulated" and sig["locations"] == [{"problemText": "cure", "start": 15, "end": 19}]


def test_different_bundle_not_merged_rule_kept():
    out = lr.block_signals([_rule(), _llm()], _settled("B1"), _settled("B2"), T)
    [sig] = out
    assert sig["reason"] == "질병 치료 표방 금지" and sig["judgment"] is None and sig["judgmentReason"] is None


def test_condition_unverifiable_keeps_dictionary_verdict_and_conditions():
    f = _llm("RG-901", verdict="regulated", judgment="undetermined", undetermined_reason="condition_unverifiable",
             unverified_conditions=["시험값 확인"], reason="조건 확인 필요")
    sig = _by_item(lr.block_signals([f], None, _settled(), T))[("prohibited_expression", "RG-901")]
    assert sig["regulationVerdict"] == "regulated"  # 금지 항목은 금지로(조건부로 바꾸지 않음 — AI-31)
    assert sig["judgment"] == "undetermined" and sig["undeterminedReason"] == "condition_unverifiable"
    assert sig["unverifiedConditions"] == ["시험값 확인"] and sig["judgmentReason"] == "조건 확인 필요"


def test_insufficient_evidence_signal_without_location():
    f = _llm("RG-902", verdict="conditional", judgment="undetermined", undetermined_reason="insufficient_evidence",
             problem_text=None, start=None, end=None, location_key=None, reason="근거 부족")
    sig = _by_item(lr.block_signals([f], None, _settled(), T))[("prohibited_expression", "RG-902")]
    assert sig["undeterminedReason"] == "insufficient_evidence" and sig["locations"] == [] and sig["unverifiedConditions"] == []


def test_llm_signal_filters_and_coordinates():
    allowed = _llm("RG-903", verdict="allowed")  # 고정 사전값이 금지 · 조건부가 아니면 신호 없음(규칙과 같은 조건)
    assert lr.block_signals([allowed], None, _settled(), T) == []
    [sig] = lr.block_signals([_llm()], None, _settled(sha="other"), T)  # 대상 번역문 SHA 불일치 — 좌표 null · 표현 유지
    assert sig["locations"] == [{"problemText": "cure", "start": None, "end": None}]
    mt = {"type": "mandatory_term_unapplied", "producer": "glossary_validation", "revision": 1, "glossary_id": 3}
    [m] = lr.block_signals([mt], _settled(), None, T)
    assert m["code"] == "mandatory_term_unapplied" and all(m[k] is None for k in lr.LLM_AXIS_NULL)


# ── 실행 구조 · 공개 응답 연결(DB) ─────────────────────────────────────────
class AlwaysFail:
    """호출마다 실패하는 가짜 모델(일시 호출 장애 흉내)."""

    config = {"model": "fake"}

    def __init__(self):
        self.calls = 0

    def __call__(self, prompt, payload, image):
        self.calls += 1
        raise VlmError("합성: 호출 실패")


class Insufficient:
    """FakeReview 응답에서 지정 대상의 첫 no_risk 를 undetermined(insufficient_evidence, 위치 없음)로 바꾼다(E5)."""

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
    """가짜 모델을 주입하고 새 하류 실행의 활성 검사를 llm 으로 둔다(규칙 검사는 꺼짐)."""
    from app.flows import text_check
    from pipeline.config import load_config

    lr.set_config(lambda: load_config())
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)  # 실제 경로로 빠져도 유료 호출이 나가지 않게
    fake = ex.FakeReview()
    lr.set_model(fake)
    monkeypatch.setenv(text_check.ACTIVE_ENV, "llm")
    yield fake
    lr.set_model(None)
    lr.set_config(None)


def _q(sql, **p):
    from tests.test_exec_downstream import _q as q

    return q(sql, **p)


def _n5(ids, env):
    from tests.test_exec_downstream import _step

    ids["c"].post(f"/v1/jobs/{ids['job']}/sections/proceed")
    env["q"].drain()
    assert _step(ids) == ("review", "N5")


def _section_blocks(ids):
    """대상 블록이 2개 이상인 포함 섹션과 그 블록 id(순서대로)."""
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
    return _q("SELECT id, status, is_current, error_code, error_message, retry_count, max_retry, task_type, unit_type, input_manifest "
              "FROM job_async_task WHERE id = :t", t=aid)[0]


def _handoff(aid):
    return _q("SELECT state, outcome, payload, reject_reason, verify_result FROM task_handoff WHERE task_id = :t ORDER BY id", t=aid)


def _flags(bid):
    return _q("SELECT compliance_flags FROM text_block WHERE id = :b", b=bid)[0]["compliance_flags"] or []


def _llm_attempts(job, sid=None):
    rows = _q("SELECT id, unit_id, status, is_current, error_code FROM job_async_task WHERE job_id = :j AND stage = 'translation_review' "
              "ORDER BY id", j=job)
    return [r for r in rows if sid is None or r["unit_id"] == sid]


def _set_trans(bid, txt):
    _q("UPDATE text_block SET trans_1 = :t WHERE id = :b", t=txt, b=bid)


def _blocks(ids):
    return {b["id"]: b for b in ids["c"].get(f"/v1/jobs/{ids['job']}/blocks").json()}


def _patch(ids, bid, txt):
    b = _blocks(ids)[bid]
    r = ids["c"].patch(f"/v1/jobs/{ids['job']}/blocks/{bid}", json={"trans1": txt, "revision": b["revision"]})
    assert r.status_code == 200, r.text
    return r.json()


def _sig(block, item):
    return next(s for s in block["signals"] if s["code"] == "prohibited_expression" and s["itemKey"] == item)


@requires_db
def test_public_flow_llm_only(llm, env):
    """번역 직후 등록 · N4→N5 대기 · /blocks llmCheck · 블록 저장 뒤 재검사 · 신호 LLM 축(규칙 검사 꺼짐)."""
    from tests.test_exec_downstream import _to_n3

    ids = _to_n3(env)
    _n5(ids, env)
    sid, (b1, b2, *_rest) = _section_blocks(ids)
    assert _llm_attempts(ids["job"], sid) and all(a["status"] == "done" for a in _llm_attempts(ids["job"]) if a["is_current"])
    blocks = _blocks(ids)
    assert blocks[b1]["check"] is None and blocks[b1]["llmCheck"]["state"] == "settled"  # 규칙 check 와 독립
    assert set(blocks[b1]["llmCheck"]) == {"state", "inputKey"}  # 내부 값(_*)은 공개하지 않는다
    assert all(b["llmCheck"] is None for b in blocks.values() if not (b["trans1"] or "").strip() or b["isExcluded"])

    r = _patch(ids, b1, T)  # 같은 섹션 문맥이 바뀌어 섹션 전체 다시 판정
    assert r["block"]["llmCheck"]["state"] == "in_progress"
    # 진행 중에는 LLM 축을 싣지 않는다(width_overflow 등 검사와 무관한 신호는 그대로)
    assert not [s for s in r["block"]["signals"] if s["code"] == "prohibited_expression"]
    env["q"].drain()
    sig = _sig(_blocks(ids)[b1], "RG-901")
    assert sig["judgment"] == "risk" and sig["judgmentReason"] == "합성: 사전 사유에 해당하는 주장"
    assert sig["reason"] is None and sig["regulationVerdict"] == "regulated" and sig["unverifiedConditions"] == []
    assert sig["locations"] == [{"problemText": "cure", "start": 15, "end": 19}]

    _patch(ids, b2, "An anti-wrinkle formula.")
    env["q"].drain()
    after = _blocks(ids)
    cond = _sig(after[b2], "RG-902")
    assert cond["judgment"] == "undetermined" and cond["undeterminedReason"] == "condition_unverifiable"
    assert cond["unverifiedConditions"] == ["합성: 상품 시험값 확인 필요"] and cond["regulationVerdict"] == "conditional"
    assert _sig(after[b1], "RG-901")["judgment"] == "risk"  # 섹션 재판정 뒤에도 b1 결과 유지(새 채택)


@requires_db
def test_n4_waits_for_llm_then_n5(llm, env):
    from tests.test_exec_downstream import _step, _to_n3

    ids = _to_n3(env)
    ids["c"].post(f"/v1/jobs/{ids['job']}/sections/proceed")
    env["q"].drain(skip={LLM_TASK})  # LLM 판정만 실행하지 않는다
    assert _step(ids)[1] == "N4"  # 활성 LLM 판정이 끝나야 N5(be-handoff 8.2)
    import app.tasks as tasks

    for a in _llm_attempts(ids["job"]):
        if a["is_current"] and a["status"] == "pending":
            tasks.run_translation_review(a["id"])
    env["q"].drain()
    assert _step(ids) == ("review", "N5")


@requires_db
def test_confirm_not_blocked_while_llm_in_progress(llm, env):
    from tests.test_exec_downstream import _to_n3

    ids = _to_n3(env)
    _n5(ids, env)
    sid, (b1, *_rest) = _section_blocks(ids)
    _patch(ids, b1, T)
    env["q"].drain(skip={LLM_TASK})
    assert _blocks(ids)[b1]["llmCheck"]["state"] == "in_progress"
    r = ids["c"].post(f"/v1/jobs/{ids['job']}/confirm", json={"acknowledgedWarnings": []})
    assert r.status_code == 200, r.text  # 서버는 llmCheck 로 확정을 막지 않는다(FE 12-03 · PM 12-02)
    cur = [a for a in _llm_attempts(ids["job"], sid) if a["is_current"]]
    assert [a["status"] for a in cur] == ["cancelled"]  # 확정이 하류 실행을 닫으며 취소 — 늦은 결과는 채택하지 않는다


@requires_db
def test_rule_and_llm_merge_and_rule_kept_on_llm_failure(llm, env, monkeypatch):
    from app.flows import text_check
    from tests.test_exec_downstream import _to_n3
    from tests.test_text_check_connect import FakeKeys, FakeSupply

    sup = FakeSupply()
    text_check.set_providers(supply=sup, keys=FakeKeys())
    monkeypatch.setenv(text_check.ACTIVE_ENV, "rule,llm")
    try:
        ids = _to_n3(env)
        _n5(ids, env)
        sid, (b1, *_rest) = _section_blocks(ids)
        _patch(ids, b1, T)
        env["q"].drain()
        blk = _blocks(ids)[b1]
        assert blk["check"]["state"] == "settled" and blk["llmCheck"]["state"] == "settled"
        assert blk["check"]["inputKey"] != blk["llmCheck"]["inputKey"]  # 축마다 다른 키 — 비교하지 않는다
        [sig] = [s for s in blk["signals"] if s.get("itemKey") == "RG-901"]  # 같은 항목은 한 신호
        assert sig["reason"] == "질병 치료 표방 금지" and sig["judgmentReason"] == "합성: 사전 사유에 해당하는 주장"
        assert sig["regulationVerdict"] == "regulated" and sig["judgment"] == "risk"
        assert {"problemText": "cure", "start": 15, "end": 19} in sig["locations"]

        # LLM 실패 — 규칙 신호는 그대로, LLM 축 null, 같은 입력은 다시 실행하지 않는다(자동 · 수동 재시도 없음)
        bad = AlwaysFail()
        lr.set_model(bad)
        _patch(ids, b1, "This cream can cure acne.")
        env["q"].drain()
        blk = _blocks(ids)[b1]
        assert blk["check"]["state"] == "settled" and blk["llmCheck"]["state"] == "failed"
        sig = _sig(blk, "RG-901")
        assert sig["reason"] == "질병 치료 표방 금지" and sig["judgment"] is None and sig["judgmentReason"] is None
        [cur] = [a for a in _llm_attempts(ids["job"], sid) if a["is_current"]]
        assert cur["status"] == "failed" and cur["error_code"] == "TRANSLATION_REVIEW_MODEL_CALL_FAILED"
        att = _att(cur["id"])
        assert att["max_retry"] == 0 and att["task_type"] == "verify"
        calls = bad.calls
        assert _register(ids, sid).status == lr.REUSED and bad.calls == calls  # 같은 입력의 최종 실패는 그대로
        r = ids["c"].post(f"/v1/jobs/{ids['job']}/tasks/{cur['id']}/retry")
        assert r.status_code == 409  # 검사 작업은 재시도 API 대상이 아니다(기존 계약)
    finally:
        text_check.set_providers()


@requires_db
def test_request_store_failure_is_failed_not_in_progress(llm, env, monkeypatch):
    from tests.test_exec_downstream import _step, _to_n3

    store = env["store"]
    orig = store.put_if_absent

    def put_if_absent(key, data, content_type=None):
        if f"/{lr.STAGE}/" in key:
            raise OSError("합성: 저장소 장애")
        return orig(key, data, content_type=content_type)

    monkeypatch.setattr(store, "put_if_absent", put_if_absent)
    ids = _to_n3(env)
    ids["c"].post(f"/v1/jobs/{ids['job']}/sections/proceed")
    env["q"].drain()
    assert _step(ids) == ("review", "N5")  # 등록 실패로 N4 에서 멈추지 않는다
    sid, (b1, *_rest) = _section_blocks(ids)
    [cur] = [a for a in _llm_attempts(ids["job"], sid) if a["is_current"]]
    assert cur["status"] == "failed" and cur["error_code"] == "CHECK_REQUEST_STORE_FAILED"
    blk = _blocks(ids)[b1]
    assert blk["llmCheck"]["state"] == "failed" and blk["llmCheck"]["inputKey"]  # 현재 키로 failed — 진행 중이 아님
    assert _register(ids, sid).status == lr.REUSED  # 같은 입력은 저장소를 다시 부르지 않는다


@requires_db
def test_keys_unavailable_is_failed_without_attempt(llm, env, monkeypatch):
    from tests.test_exec_downstream import _step, _to_n3

    def no_keys(request, cfg):
        raise lr.KeysUnavailable("합성: 키 계산 불가")

    monkeypatch.setattr(lr, "input_keys", no_keys)
    ids = _to_n3(env)
    ids["c"].post(f"/v1/jobs/{ids['job']}/sections/proceed")
    env["q"].drain()
    assert _step(ids) == ("review", "N5")
    assert _llm_attempts(ids["job"]) == []  # 시도 없음
    sid, (b1, *_rest) = _section_blocks(ids)
    assert _blocks(ids)[b1]["llmCheck"] == {"state": "failed", "inputKey": None}


@requires_db
def test_adopt_keeps_request_time_verdict_and_other_producer(llm, env):
    """B안 — 등록 뒤 현재 사전 판정값이 바뀌어도 flag 분류는 요청 당시 공급 스냅샷 값. 다른 producer flag 는 보존."""
    from tests.test_exec_downstream import _to_n3

    ids = _to_n3(env)
    _n5(ids, env)
    sid, (b1, b2, *_rest) = _section_blocks(ids)
    _set_trans(b1, T)
    _set_trans(b2, "An anti-wrinkle formula.")
    rule_flag = {"type": "regulatory", "producer": "translation_validation", "revision": 1, "dictionary_id": 999,
                 "external_id": "RG-901", "dictionary_verdict_status": "regulated", "reason": "규칙 사전 사유",
                 "detected_in": "translation", "detected_by": "rule"}
    _q("UPDATE text_block SET compliance_flags = CAST(:f AS jsonb) WHERE id = :b", f=json.dumps([rule_flag]), b=b1)
    reg = _register(ids, sid)
    assert reg.status == lr.REGISTERED
    m = _att(reg.attempt_id)["input_manifest"]
    assert m["request_ref"]["key"].startswith(f"input/{ids['job']}/translation_review/")
    assert "cure" not in json.dumps(m) and "anti-wrinkle" not in json.dumps(m)  # 불변 명세에는 콘텐츠 없이 해시만
    _q("UPDATE expression_dictionary SET verdict_status = 'conditional' WHERE external_id = 'RG-901'")
    _q("UPDATE expression_dictionary SET verdict_status = 'regulated' WHERE external_id = 'RG-902'")
    assert lr.execute(reg.attempt_id)["status"] == "done"
    [h] = _handoff(reg.attempt_id)
    payload = h["payload"]["translation_review"]
    judged = {(b["block_key"], j["external_id"]): j["judgment"] for b in payload["blocks"] for j in b["judgments"]}
    assert "no_risk" in judged.values() and payload["supplied_items"]["check"]  # 판정 전체 보존
    f1 = _flags(b1)
    assert rule_flag in f1
    [risk] = [f for f in f1 if f["producer"] == lr.PRODUCER]
    assert risk["external_id"] == "RG-901" and risk["dictionary_verdict_status"] == "regulated"  # 요청 당시 값
    [cond] = [f for f in _flags(b2) if f["producer"] == lr.PRODUCER]
    assert cond["dictionary_verdict_status"] == "conditional" and cond["unverified_conditions"] == ["합성: 상품 시험값 확인 필요"]


@requires_db
def test_input_change_before_adoption_rejects_whole_report(llm, env):
    from tests.test_exec_downstream import _to_n3

    ids = _to_n3(env)
    _n5(ids, env)
    sid, (b1, b2, *_rest) = _section_blocks(ids)
    _set_trans(b1, T)
    reg = _register(ids, sid)
    _set_trans(b2, "Changed after registration.")  # 실행 전에 같은 섹션 다른 블록이 바뀜
    lr.execute(reg.attempt_id)
    att = _att(reg.attempt_id)
    assert att["status"] == "failed" and att["error_code"] == "INPUT_CHANGED"
    assert [h["state"] for h in _handoff(reg.attempt_id)] == ["rejected"]
    assert [f for f in _flags(b1) if f["producer"] == lr.PRODUCER] == []  # 부분 채택 없음
    assert [a["id"] for a in _llm_attempts(ids["job"], sid) if a["is_current"]] == [reg.attempt_id]  # 거절만으로 새 시도 없음


@requires_db
def test_response_invalid_and_real_path_without_key(llm, env, monkeypatch):
    from pipeline.stages import translation_review as rv
    from tests.test_exec_downstream import _to_n3

    ids = _to_n3(env)
    _n5(ids, env)
    sid, (b1, *_rest) = _section_blocks(ids)
    _set_trans(b1, T)
    lr.set_model(ex.FakeReview(bad_anchor=True))
    reg = _register(ids, sid)
    lr.execute(reg.attempt_id)
    att = _att(reg.attempt_id)
    assert att["status"] == "failed" and att["error_code"] == "TRANSLATION_REVIEW_RESPONSE_INVALID"
    _set_trans(b1, T + " ")
    lr.set_model(None)  # 실제 경로 — 키가 없으면 AI 함수가 호출 없이 config_invalid 로 끝낸다

    def no_real_model(cfg):  # 실제 모델 생성까지 가면 시험 실패(유료 호출 차단)
        raise AssertionError("실제 모델을 만들면 안 된다")

    monkeypatch.setattr(rv, "default_assistant", no_real_model)
    reg = _register(ids, sid)
    lr.execute(reg.attempt_id)
    att = _att(reg.attempt_id)
    assert att["status"] == "failed" and att["error_code"] == "TRANSLATION_REVIEW_CONFIG_INVALID"

    # 키가 있으면 실제 경로는 AI 함수의 default_assistant(설정 [translation_review] 기존 값)로 모델을 만든다 — 생성 함수만 대역으로 바꿔 확인
    seen = []

    def built(cfg):
        seen.append(rv.model_config(cfg))
        return ex.FakeReview()

    monkeypatch.setattr(rv, "default_assistant", built)
    monkeypatch.setenv("GEMINI_API_KEY", "test-not-a-key")
    _set_trans(b1, T + "  ")
    reg = _register(ids, sid)
    lr.execute(reg.attempt_id)
    assert _att(reg.attempt_id)["status"] == "done"
    assert seen and seen[0]["model"] == "gemini-3.8-flash" and seen[0]["timeout_s"] == 90


@requires_db
def test_insufficient_evidence_public_signal(llm, env):
    """E5 — insufficient_* 판정은 보존하고 LLM 축 신호(undetermined)로 나간다 — 화면은 「검사하지 못했습니다」."""
    from tests.test_exec_downstream import _to_n3

    ids = _to_n3(env)
    lr.set_model(Insufficient())
    _n5(ids, env)
    sid, bids = _section_blocks(ids)
    stored = [(bid, f) for bid in bids for f in _flags(bid) if f["producer"] == lr.PRODUCER
              and f["undetermined_reason"] == "insufficient_evidence"]
    assert stored
    bid, u = stored[0]
    assert (u["problem_text"], u["start"], u["end"], u["location_key"]) == (None, None, None, None)
    blk = _blocks(ids)[bid]
    if u["dictionary_verdict_status"] in ("regulated", "conditional"):
        sig = _sig(blk, u["external_id"])
        assert sig["undeterminedReason"] == "insufficient_evidence" and sig["locations"] == []


@requires_db
def test_not_applicable_without_llm_in_run(llm, env, monkeypatch):
    from app.flows import text_check
    from tests.test_exec_downstream import _to_n3

    monkeypatch.delenv(text_check.ACTIVE_ENV, raising=False)
    ids = _to_n3(env)
    _n5(ids, env)
    sid, (b1, *_rest) = _section_blocks(ids)
    assert _register(ids, sid).status == lr.NOT_APPLICABLE  # 실행에 llm 이 고정되지 않았다
    assert _llm_attempts(ids["job"]) == []
    blk = _blocks(ids)[b1]
    assert blk["llmCheck"] is None and blk["check"] is None
