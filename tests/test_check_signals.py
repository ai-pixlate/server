"""규칙 검사 결과 → 공개 신호(OpenAPI confirmReview 「규칙 검사 연결」 · contract 7.1).

- 저장: 규칙 규제 flag 의 원판정값(dictionary_verdict_status)을 compliance_flags 에 남긴다. 사전이 나중에 바뀌어도 저장값을 쓴다.
- 대응: mandatory_term_unapplied → mandatory_term_unapplied / regulatory(regulated · conditional) → prohibited_expression.
  allowed · 그 밖의 값 · 값 없음(이전 저장분)은 대응하지 않는다. 다른 producer 도 내지 않는다.
- 표시: 그 블록 검사 상태가 settled 일 때만. 사유 등은 null, taskId · retryable 은 translation_failed 전용이라 null.
- 단위(FE 11-30 · 12-01): 규제는 블록 × 검사 항목(itemKey = 사전 external_id, 채택 때 flag 에 보존) · 위치는 현재 trans1 기준 UTF-16 —
  검사 대상 번역문 SHA 와 구간 문자열이 맞을 때만. 강제 용어는 블록 · 코드당 1개. 항목 키 없는 이전 저장분은 itemKey null 한 신호.
  규칙 사유 원천(AI-Q5)은 AI 확인 대기라 reason 은 null.
- GET /blocks 와 블록 저장 응답이 같은 규칙. 확정 확인 집합 · taskId 판정(#120)에는 섞이지 않는다.
DB 시험의 공급(M3) · 키(A1)는 test_text_check_connect 의 대역을 쓴다. 규칙 검사 자체는 실제 pipeline 코드다.
"""
from __future__ import annotations

import json

import pytest

from app.flows import text_check
from app.flows.text_check import SETTLED, _flag_db, check_signals, public_check, utf16_offset
from app.manifest import sha256_text

MT = {"type": "mandatory_term_unapplied", "producer": "glossary_validation", "revision": 1, "glossary_id": 7}


def reg(status="regulated", **kw):
    f = {"type": "regulatory", "producer": "translation_validation", "revision": 1, "dictionary_id": 3, "problem_text": "cure",
         "start": 0, "end": 4, "detected_in": "translation", "detected_by": "rule"}
    if status is not None:
        f["dictionary_verdict_status"] = status
    return {**f, **kw}


SETTLED_CHECK = {"state": SETTLED, "inputKey": "k"}
CHECK_CODES = {"mandatory_term_unapplied", "prohibited_expression"}


def codes(sig):
    return [s["code"] for s in sig]


def settled_for(t):
    """검사 대상 번역문이 t 인 settled 상태(내부 값 포함 — section_states 와 같은 모양)."""
    return {"state": SETTLED, "inputKey": "k", "_textSha256": sha256_text(t)}


# ── 순수 함수 ─────────────────────────────────────────────────────────────
def test_flag_db_keeps_verdict_status_external_id_and_copies_fixed_bundle_reason():
    f = {"type": "regulatory", "producer": "translation_validation", "revision": 2, "external_id": "RG-1",
         "dictionary_verdict_status": "conditional", "start": 1, "end": 3}
    # 사전 원본 ID(external_id)는 지우지 않는다(FE 12-01 itemKey) — DB id 와 함께 남는다.
    # 규칙 사유(AI-10) = 고정 묶음의 사유 원문 그대로(공백 · 문장부호 포함), 묶음에 없으면 null
    out = _flag_db(f, {"RG-1": 55}, {"RG-1": "  조건: 기능성 심사 필요.  "})
    assert out == {"type": "regulatory", "producer": "translation_validation", "revision": 2, "dictionary_id": 55, "external_id": "RG-1",
                   "dictionary_verdict_status": "conditional", "start": 1, "end": 3, "reason": "  조건: 기능성 심사 필요.  "}
    assert _flag_db(f, {"RG-1": 55}, {"RG-1": None})["reason"] is None
    assert _flag_db(f, {"RG-1": 55}, {})["reason"] is None  # 묶음에 그 항목이 없음
    assert "reason" not in _flag_db(f, {"RG-1": 55})  # 사유 맵을 주지 않으면(이전 호출 방식) 쓰지 않는다
    # 규칙 규제 producer 가 아니면 사유를 복사하지 않는다(LLM 사유는 LLM 연결 때)
    llm = dict(f, producer="translation_llm_review")
    assert "reason" not in _flag_db(llm, {"RG-1": 55}, {"RG-1": "사유"})
    assert _flag_db({"type": "mandatory_term_unapplied", "producer": "glossary_validation", "revision": 2, "glossary_id": "9"}, {}, {}) == \
        {"type": "mandatory_term_unapplied", "producer": "glossary_validation", "revision": 2, "glossary_id": 9}


def test_reason_and_regulation_verdict_on_rule_signals():
    t = "This cure is anti-wrinkle care"
    flags = [reg("regulated", external_id="RG-901", start=5, end=9, reason="질병 치료 표방 금지"),
             reg("conditional", external_id="RG-902", problem_text="anti-wrinkle", start=13, end=25, reason="기능성 조건 충족 필요"),
             reg("conditional", external_id="RG-903", problem_text="care", start=26, end=30, reason=None),  # 묶음에 사유 없음
             MT]
    sig = {(s["code"], s["itemKey"]): s for s in check_signals(flags, settled_for(t), t)}
    assert sig[("prohibited_expression", "RG-901")]["reason"] == "질병 치료 표방 금지"
    assert sig[("prohibited_expression", "RG-901")]["regulationVerdict"] == "regulated"
    assert sig[("prohibited_expression", "RG-902")]["reason"] == "기능성 조건 충족 필요"
    assert sig[("prohibited_expression", "RG-902")]["regulationVerdict"] == "conditional"
    assert sig[("prohibited_expression", "RG-903")]["reason"] is None and sig[("prohibited_expression", "RG-903")]["regulationVerdict"] == "conditional"
    assert sig[("mandatory_term_unapplied", None)]["reason"] is None and sig[("mandatory_term_unapplied", None)]["regulationVerdict"] is None
    assert all(s["basisArticle"] is None and s["evidenceUrl"] is None for s in sig.values())
    # 칩(사전값 기준 — AI-31): 같은 블록에 금지 · 조건부가 함께 있으면 (code, regulationVerdict) 묶음이 둘
    chips = {(s["code"], s["regulationVerdict"]) for s in sig.values() if s["code"] == "prohibited_expression"}
    assert chips == {("prohibited_expression", "regulated"), ("prohibited_expression", "conditional")}
    # 사유 · 구분은 위치와 무관 — SHA 가 달라 좌표가 null 이어도 그대로
    other = {(s["code"], s["itemKey"]): s for s in check_signals(flags, settled_for("x"), t)}
    assert other[("prohibited_expression", "RG-901")]["reason"] == "질병 치료 표방 금지"
    assert other[("prohibited_expression", "RG-901")]["regulationVerdict"] == "regulated"


def test_legacy_group_reason_and_verdict_only_when_uniform():
    # 이전 저장분(external_id · reason 없음) itemKey null 한 신호 — 사유는 null, 구분은 모두 같을 때만 값(섞이면 null = 공통 경고)
    same = check_signals([reg("regulated", start=5, end=9), reg("regulated", problem_text="heal", start=0, end=4)], SETTLED_CHECK)
    assert (same[0]["itemKey"], same[0]["reason"], same[0]["regulationVerdict"]) == (None, None, "regulated")
    mixed = check_signals([reg("regulated"), reg("conditional", problem_text="anti-wrinkle")], SETTLED_CHECK)
    assert len(mixed) == 1 and (mixed[0]["itemKey"], mixed[0]["regulationVerdict"]) == (None, None)
    # 한 신호 안에 서로 다른 사유가 섞이면 null — 섞어 만들지 않는다
    two = check_signals([reg("regulated", reason="사유 A"), reg("regulated", reason="사유 B")], SETTLED_CHECK)
    assert two[0]["reason"] is None and two[0]["regulationVerdict"] == "regulated"


@pytest.mark.parametrize("status,want", [("regulated", ["prohibited_expression"]), ("conditional", ["prohibited_expression"]),
                                         ("allowed", []), ("irrelevant", []), ("needs_fix", []), ("unknown_value", []), (None, [])])
def test_regulatory_maps_only_regulated_and_conditional(status, want):
    assert codes(check_signals([reg(status)], SETTLED_CHECK)) == want


def test_mandatory_term_maps_to_same_code_and_fields_are_null():
    assert check_signals([MT], SETTLED_CHECK) == [{"code": "mandatory_term_unapplied", "reason": None, "basisArticle": None,
                                                   "evidenceUrl": None, "taskId": None, "retryable": None, "itemKey": None,
                                                   "regulationVerdict": None, "locations": None}]


@pytest.mark.parametrize("check", [None, {"state": "in_progress", "inputKey": None}, {"state": "in_progress", "inputKey": "old"},
                                   {"state": "outdated", "inputKey": "old"}, {"state": "failed", "inputKey": "k"},
                                   {"state": "failed", "inputKey": None}, {"state": "missing", "inputKey": None}])
def test_only_settled_shows_signals(check):
    assert check_signals([MT, reg()], check) == []


def pairs_ok(sig):
    """모든 위치 항목은 문제 표현이 있고, start · end 가 둘 다 정수이거나 둘 다 null(한쪽만 null 없음)."""
    for s in sig:
        for x in s["locations"] or []:
            assert set(x) == {"problemText", "start", "end"} and isinstance(x["problemText"], str) and x["problemText"]
            assert (x["start"] is None) == (x["end"] is None), x
            if x["start"] is not None:
                assert isinstance(x["start"], int) and isinstance(x["end"], int) and 0 <= x["start"] < x["end"]


def keys_unique(sig):
    k = [(s["code"], s["itemKey"]) for s in sig]
    assert len(k) == len(set(k)), k


def test_legacy_flags_without_item_key_share_one_signal_with_all_expressions():
    # 항목 키(external_id)를 저장하기 전 채택분 — itemKey null 한 신호에 여러 표현 · 위치(FE 동의 호환 형식). 현재 사전으로 추정 · 숨김 없음.
    # 강제 용어는 코드당 1개. (code, itemKey) 는 목록 안에서 겹치지 않는다
    t = "This cure is anti-wrinkle care"
    flags = [reg("conditional", problem_text="anti-wrinkle", start=13, end=25), MT, reg("regulated", start=5, end=9),
             dict(MT, glossary_id=8), reg("allowed"),
             reg("regulated", external_id="RG-901", start=5, end=9)]  # 새 저장분이 섞여도 항목 키 있는 신호는 따로
    sig = check_signals(flags, settled_for(t), t)
    assert [(s["code"], s["itemKey"]) for s in sig] == [("prohibited_expression", None), ("mandatory_term_unapplied", None),
                                                        ("prohibited_expression", "RG-901")]
    assert sig[0]["locations"] == [{"problemText": "cure", "start": 5, "end": 9}, {"problemText": "anti-wrinkle", "start": 13, "end": 25}]
    keys_unique(sig)
    pairs_ok(sig)


def test_one_signal_per_item_with_merged_locations_in_utf16():
    t = "This cure is a cure for anti-wrinkle"
    flags = [reg("regulated", external_id="RG-901", start=5, end=9), MT,
             reg("conditional", external_id="RG-902", problem_text="anti-wrinkle", start=24, end=36),
             reg("regulated", external_id="RG-901", start=15, end=19),
             reg("regulated", external_id="RG-901", start=5, end=9)]  # 같은 구간은 하나
    sig = check_signals(flags, settled_for(t), t)
    assert [(s["code"], s["itemKey"]) for s in sig] == [("prohibited_expression", "RG-901"), ("mandatory_term_unapplied", None),
                                                        ("prohibited_expression", "RG-902")]  # 첫 등장 순서
    assert sig[0]["locations"] == [{"problemText": "cure", "start": 5, "end": 9}, {"problemText": "cure", "start": 15, "end": 19}]
    assert sig[2]["locations"] == [{"problemText": "anti-wrinkle", "start": 24, "end": 36}]
    assert all(s["reason"] is None for s in sig)  # 규칙 사유 원천 AI 확인 대기
    for s in sig:
        for loc in s["locations"] or []:
            assert t[loc["start"]:loc["end"]] == loc["problemText"]  # BMP 만이면 코드 포인트 = UTF-16


def test_locations_are_utf16_after_supplementary_characters():
    t = "😀 cure 🌿 cure"  # 보조 평면 문자 하나 = UTF-16 2단위
    cp = [i for i in range(len(t)) if t.startswith("cure", i)]
    assert cp == [2, 9]
    flags = [reg("regulated", external_id="RG-901", start=s, end=s + 4) for s in cp]
    locs = check_signals(flags, settled_for(t), t)[0]["locations"]
    assert locs == [{"problemText": "cure", "start": 3, "end": 7}, {"problemText": "cure", "start": 11, "end": 15}]
    u16 = t.encode("utf-16-le")
    assert all(u16[2 * x["start"]:2 * x["end"]].decode("utf-16-le") == "cure" for x in locs)  # JS slice 와 같은 결과
    assert utf16_offset(t, 0) == 0 and utf16_offset(t, len(t)) == len(u16) // 2
    # 보조 평면 문자 자체가 문제 표현이어도 UTF-16 2단위로
    t2 = "a 😀 b"
    loc2 = check_signals([reg("regulated", external_id="RG-9", problem_text="😀", start=2, end=3)], settled_for(t2), t2)[0]["locations"]
    assert loc2 == [{"problemText": "😀", "start": 2, "end": 4}]
    # 코드 포인트 좌표가 보조 문자 반쪽을 가리킬 수는 없다 — 문자열 불일치면 좌표 null · 표현 유지
    bad2 = check_signals([reg("regulated", external_id="RG-9", problem_text="😀", start=3, end=4)], settled_for(t2), t2)[0]["locations"]
    assert bad2 == [{"problemText": "😀", "start": None, "end": None}]


NULL_CURE = {"problemText": "cure", "start": None, "end": None}


def test_expression_kept_with_both_coordinates_null_when_text_or_span_does_not_match():
    t = "This cure works"
    good = reg("regulated", external_id="RG-901", start=5, end=9)
    # 검사 대상 번역문 SHA 불일치 · SHA 기록 없음 · 번역문 없음 → 좌표 둘 다 null, 문제 표현 · 신호 · 항목은 유지(현재 번역문에서 다시 찾지 않는다)
    for check, cur in ((settled_for("other text"), t), (SETTLED_CHECK, t), (settled_for(t), None)):
        assert check_signals([good], check, cur) == [{"code": "prohibited_expression", "reason": None, "basisArticle": None,
                                                      "evidenceUrl": None, "taskId": None, "retryable": None, "itemKey": "RG-901",
                                                      "regulationVerdict": "regulated", "locations": [NULL_CURE]}]
    # SHA 불일치인데 현재 번역문에 같은 문자열이 다른 곳에 있어도 위치를 만들지 않는다
    moved = "cure is here"
    assert check_signals([good], settled_for(t), moved)[0]["locations"] == [NULL_CURE]
    # SHA 는 같지만 구간 문자열이 다르거나 좌표 형식 밖 → 그 항목은 좌표 null · 표현 유지(한쪽만 null 인 항목은 없다)
    bad = [reg("regulated", external_id="RG-901", start=0, end=4),  # "This" != "cure"
           reg("regulated", external_id="RG-901", start=5, end=99), reg("regulated", external_id="RG-901", start=True, end=4),
           reg("regulated", external_id="RG-901", start=None, end=None), reg("regulated", external_id="RG-901", start=9, end=5),
           reg("regulated", external_id="RG-901", start=5, end=None), reg("regulated", external_id="RG-901", start=None, end=9),
           reg("regulated", external_id="RG-901", start=-1, end=3), reg("regulated", external_id="RG-901", start="5", end="9")]
    only_bad = check_signals(bad, settled_for(t), t)
    assert only_bad[0]["locations"] == [NULL_CURE]  # 같은 좌표 없는 표현은 하나
    pairs_ok(only_bad)
    # 좌표가 맞는 같은 표현이 있으면 좌표 없는 항목을 다시 내지 않는다
    assert check_signals(bad + [good], settled_for(t), t)[0]["locations"] == [{"problemText": "cure", "start": 5, "end": 9}]
    # 다른 표현은 각각 보존 — 좌표 있는 항목(start 순) 뒤에 좌표 없는 항목(저장 순)
    mix = [reg("regulated", external_id="RG-901", problem_text="works", start=0, end=5), good]
    assert check_signals(mix, settled_for(t), t)[0]["locations"] == [{"problemText": "cure", "start": 5, "end": 9},
                                                                      {"problemText": "works", "start": None, "end": None}]


def test_flags_without_expression_make_no_location_item():
    t = "This cure works"
    for p in (None, "", 3):
        sig = check_signals([reg("regulated", external_id="RG-901", problem_text=p, start=5, end=9)], settled_for(t), t)
        assert sig[0]["itemKey"] == "RG-901" and sig[0]["locations"] == []  # 신호는 유지, 보존할 표현이 없어 위치 항목 없음


def test_list_keys_do_not_collide_across_codes():
    # 목록 키 (blockId, code, itemKey) — 한 응답 안에서 겹치지 않음: 강제 용어(null) · 이전 저장분(null) · 항목들이 함께 있어도
    t = "This cure is anti-wrinkle care"
    flags = [MT, reg("regulated", start=5, end=9), reg("regulated", external_id="RG-901", start=5, end=9),
             reg("conditional", external_id="RG-902", problem_text="anti-wrinkle", start=13, end=25), dict(MT, glossary_id=9),
             reg("regulated"), reg("conditional", external_id="RG-902", problem_text="anti-wrinkle", start=13, end=25)]
    sig = check_signals(flags, settled_for(t), t)
    keys_unique(sig)
    pairs_ok(sig)
    assert sorted((s["code"], s["itemKey"] or "") for s in sig) == [("mandatory_term_unapplied", ""), ("prohibited_expression", ""),
                                                                    ("prohibited_expression", "RG-901"), ("prohibited_expression", "RG-902")]


def test_public_check_strips_internal_values():
    assert public_check(settled_for("x")) == {"state": SETTLED, "inputKey": "k"}
    assert public_check(None) is None


def test_other_producers_and_malformed_flags_are_ignored():
    llm = reg("regulated", producer="translation_llm_review", detected_by="llm")
    wrong_pair = dict(MT, producer="translation_validation")
    assert check_signals([llm, wrong_pair, None, "x", 3, {"type": "regulatory"}], SETTLED_CHECK) == []
    assert check_signals(None, SETTLED_CHECK) == [] and check_signals([], SETTLED_CHECK) == []
    assert check_signals(json.dumps([MT]), SETTLED_CHECK)[0]["code"] == "mandatory_term_unapplied"  # jsonb 를 문자열로 받은 경우


# ── DB · API(실제 규칙 검사 + 대역 공급 · 키) ───────────────────────────────
from tests.exec_db import requires_db  # noqa: E402
from tests.test_exec_downstream import _q, _step, _to_n3, dburl, env  # noqa: E402,F401
from tests.test_text_check_connect import TC, _blocks, _proceed, _word_block, rule_on  # noqa: E402,F401

needs_db = requires_db


def _target(ids):
    """검사 대상(번역문 있음 · 포함 섹션 · 라벨 아님) 블록 하나."""
    cb = [b for b in _blocks(ids).values() if b["check"] is not None]
    assert cb
    return cb[0]


def _patch(ids, bid, txt):
    b = _blocks(ids)[bid]
    r = ids["c"].patch(f"/v1/jobs/{ids['job']}/blocks/{bid}", json={"trans1": txt, "revision": b["revision"]})
    assert r.status_code == 200, r.text
    return r.json()


def _flags(bid):
    return _q("SELECT compliance_flags FROM text_block WHERE id = :b", b=bid)[0]["compliance_flags"] or []


@needs_db
def test_regulatory_status_stored_and_signal_on_blocks_and_patch(env, rule_on):
    ids = _to_n3(env)
    _proceed(ids, env)
    assert _step(ids) == ("review", "N5")
    blk = _target(ids)
    # 시험 사전: RG-901 cure(regulated) · RG-902 anti-wrinkle(conditional) — 실제 규칙 검사가 번역문에서 찾는다
    # AI-10: 사유는 검사 요청 때 고정한 사전 묶음(분석 때 고정)의 값이다 — 검사 전에 현재 사전 표의 사유를 바꿔도 공개 사유는 묶음 값
    fixed_reason = {r["external_id"]: r["reason"] for r in _q(
        "SELECT external_id, reason FROM expression_dictionary WHERE external_id IN ('RG-901', 'RG-902')")}
    assert fixed_reason == {"RG-901": "질병 치료 표방 금지", "RG-902": "기능성 조건 충족 필요"}
    _q("UPDATE expression_dictionary SET reason = '현재 표에서 바꾼 사유' WHERE external_id IN ('RG-901', 'RG-902')")
    resp = _patch(ids, blk["id"], "This cure is anti-wrinkle care")
    # 저장 응답 시점: 새 검사가 등록돼 in_progress — 이전 결과 · 새 결과 모두 신호로 내지 않는다
    assert resp["block"]["check"]["state"] == "in_progress"
    assert "prohibited_expression" not in codes(resp["block"]["signals"])
    env["q"].drain()
    got = _blocks(ids)[blk["id"]]
    assert got["check"]["state"] == "settled"
    regs = [f for f in _flags(blk["id"]) if f["type"] == "regulatory"]
    assert sorted(f["dictionary_verdict_status"] for f in regs) == ["conditional", "regulated"]  # 원판정값 보존(되읽기)
    # 사전 원본 ID 는 DB id 와 함께 보존(FE 12-01 itemKey) · span(출처 · 대응 정보)도 그대로
    assert sorted(f["external_id"] for f in regs) == ["RG-901", "RG-902"] and all(isinstance(f["dictionary_id"], int) for f in regs)
    assert all(got["trans1"][f["start"]:f["end"]] == f["problem_text"] for f in regs)
    sig = [s for s in got["signals"] if s["code"] == "prohibited_expression"]
    t = got["trans1"]
    # 항목 2개 → 신호 2개(블록 × 검사 항목). 위치는 현재 trans1 기준 UTF-16(BMP 라 코드 포인트와 같다)
    assert sorted(s["itemKey"] for s in sig) == ["RG-901", "RG-902"]
    assert {s["itemKey"]: [t[x["start"]:x["end"]] for x in s["locations"]] for s in sig} == {"RG-901": ["cure"], "RG-902": ["anti-wrinkle"]}
    # 실제 응답 전체 signals(기존 translation_failed · width_overflow 포함)에서도 목록 키 (code, itemKey) 가 겹치지 않고 좌표 짝이 맞다
    keys_unique([{"code": s["code"], "itemKey": s.get("itemKey")} for s in got["signals"]])
    pairs_ok([s for s in got["signals"] if s.get("locations")])
    # 사유 = 고정 묶음 사유 원문(AI-10) · 구분 = 사전 원판정값(AI-30) · 조문 · 근거 URL 은 null
    assert {s["itemKey"]: (s["reason"], s["regulationVerdict"]) for s in sig} == {
        "RG-901": (fixed_reason["RG-901"], "regulated"), "RG-902": (fixed_reason["RG-902"], "conditional")}
    assert all(s["basisArticle"] is None and s["evidenceUrl"] is None for s in sig)
    assert {f["external_id"]: f["reason"] for f in regs} == fixed_reason  # 채택 때 flag 에 저장
    assert got["check"] == {"state": "settled", "inputKey": got["check"]["inputKey"]}  # 내부 값(_textSha256)은 공개하지 않는다
    # 같은 값 저장(no-op) 응답과 GET /blocks 가 같은 신호
    same = _patch(ids, blk["id"], got["trans1"])
    assert same["block"]["signals"] == _blocks(ids)[blk["id"]]["signals"] == got["signals"]
    # 사전이 나중에 바뀌어도 저장된 원판정값 · 신호 그대로(현재 사전 행을 다시 읽지 않는다)
    _q("UPDATE expression_dictionary SET verdict_status = 'allowed' WHERE external_id IN ('RG-901', 'RG-902')")
    assert sorted(f["dictionary_verdict_status"] for f in _flags(blk["id"]) if f["type"] == "regulatory") == ["conditional", "regulated"]
    later = [s for s in _blocks(ids)[blk["id"]]["signals"] if s["code"] == "prohibited_expression"]
    assert {s["itemKey"]: (s["reason"], s["regulationVerdict"]) for s in later} == {
        "RG-901": (fixed_reason["RG-901"], "regulated"), "RG-902": (fixed_reason["RG-902"], "conditional")}


@needs_db
def test_mandatory_term_signal_hidden_when_not_settled(env, rule_on):
    from app import db as app_db
    from sqlalchemy import text

    ids = _to_n3(env)
    blk, word = _word_block(ids)
    with app_db.engine.begin() as c:
        c.execute(text("INSERT INTO glossary (term_ko, term_target, target_lang, internal_category, enforcement, external_id, term_kind, "
                       "version) VALUES (:k, 'ZZTARGET', 'en', 'common', 'enforced', 'GL-C995', 'certification', 1)"), {"k": word})
    _proceed(ids, env)
    b = _blocks(ids)[blk["id"]]
    assert b["check"]["state"] == "settled" and codes(b["signals"]).count("mandatory_term_unapplied") == 1
    # 번역문 변경 → 새 검사 대기(in_progress). 이전 flag 는 DB 에 남아 있어도 신호로 내지 않는다
    resp = _patch(ids, blk["id"], "Totally different text")
    assert resp["block"]["check"]["state"] == "in_progress" and "mandatory_term_unapplied" not in codes(resp["block"]["signals"])
    assert any(f["type"] == "mandatory_term_unapplied" for f in _flags(blk["id"]))
    assert "mandatory_term_unapplied" not in codes(_blocks(ids)[blk["id"]]["signals"])
    env["q"].drain()
    after = _blocks(ids)[blk["id"]]
    assert after["check"]["state"] == "settled" and codes(after["signals"]).count("mandatory_term_unapplied") == 1  # 여전히 미적용
    # outdated: 등록 경로 없이 현재 입력(키)이 바뀜(용어 삭제) — DB 에 남은 flag 를 신호로 내지 않는다
    _q("DELETE FROM glossary WHERE external_id = 'GL-C995'")
    o = _blocks(ids)[blk["id"]]
    assert o["check"]["state"] == "outdated" and any(f["type"] == "mandatory_term_unapplied" for f in _flags(blk["id"]))
    assert "mandatory_term_unapplied" not in codes(o["signals"])


@needs_db
def test_stored_flags_without_status_or_allowed_are_not_shown(env, rule_on):
    ids = _to_n3(env)
    _proceed(ids, env)
    blk = _target(ids)
    assert blk["check"]["state"] == "settled"
    # 원판정값이 없는 이전 저장분 · allowed · 다른 producer — 신호 없음. 강제 용어 flag 는 그대로 대응(검사 상태는 키로 정해져 settled 유지)
    legacy = reg(None)
    stored = [legacy, reg("allowed"), reg("regulated", producer="translation_llm_review", detected_by="llm"), MT]
    _q("UPDATE text_block SET compliance_flags = CAST(:f AS jsonb) WHERE id = :b", f=json.dumps(stored), b=blk["id"])
    got = _blocks(ids)[blk["id"]]
    assert got["check"]["state"] == "settled"
    assert [c for c in codes(got["signals"]) if c in CHECK_CODES] == ["mandatory_term_unapplied"]  # 기존 신호(width_overflow 등)는 그대로


@needs_db
def test_check_signals_do_not_enter_confirm_ack_set(env, rule_on):
    from app import db as app_db
    from app.flows import final

    ids = _to_n3(env)
    _proceed(ids, env)
    blk = _target(ids)
    _patch(ids, blk["id"], "This cure works")
    env["q"].drain()
    assert "prohibited_expression" in codes(_blocks(ids)[blk["id"]]["signals"])
    with app_db.SessionLocal() as db:
        assert final.unresolved_warnings(db, ids["job"]) == []  # 필수 확인 = translation_failed 만
        assert all(s["code"] in final.REQUIRED_ACK_CODES or s["code"] == "width_overflow"
                   for ss in final.block_signals(db, ids["job"]).values() for s in ss)  # 확정 경로 신호 원천은 그대로
    # 검사 신호 확인을 보내도 무시되고 확정 통과(확인 대상 아님)
    ack = [{"blockId": blk["id"], "code": "prohibited_expression"}]
    assert ids["c"].post(f"/v1/jobs/{ids['job']}/confirm", json={"acknowledgedWarnings": ack}).status_code == 200


@needs_db
def test_inactive_checks_show_no_check_signals(env, monkeypatch):
    monkeypatch.delenv(text_check.ACTIVE_ENV, raising=False)
    ids = _to_n3(env)
    _proceed(ids, env)
    b = next(iter(x for x in _blocks(ids).values() if x["trans1"]))
    _q("UPDATE text_block SET compliance_flags = CAST(:f AS jsonb) WHERE id = :b", f=json.dumps([MT, reg()]), b=b["id"])
    got = _blocks(ids)[b["id"]]
    assert got["check"] is None and not ({"mandatory_term_unapplied", "prohibited_expression"} & set(codes(got["signals"])))
