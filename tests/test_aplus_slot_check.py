"""A+ 텍스트 슬롯 규칙 검사(pipeline/aplus/slot_check.py) · AI-38 내부 값(app/flows/aplus_result.py).

AI 결정(12-02): AI-13(출처 블록 검사는 참고 — 슬롯을 settled 로 만들지 않음) · AI-14(규칙 검사만) · AI-34(출처 블록별 고정 용어만 ·
같은 ID 내용 충돌 = 입력 오류) · AI-38(채택된 압축만 compressed · complete=false → failed + 사유 보존). PM P3(라벨 강제 용어 비대상).
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.flows.aplus_result import (TEXT_ORIGIN_COMPOSED, TEXT_ORIGIN_COMPRESSED, slot_check_state,
                                    text_origin_from_compress)
from pipeline.aplus.slot_check import check_slot
from pipeline.stages.text_check import GlossaryTerm, RegRow

ROWS = [RegRow("RG-1", "regulated", ["cure"])]
MOIST = GlossaryTerm("G-1", "보습", "moisturizing", "enforced")
SOOTH = GlossaryTerm("G-2", "진정", "soothing", "enforced")


def _unapplied(r):
    return sorted(f["glossary_id"] for f in r["flags"] if f["type"] == "mandatory_term_unapplied")


def test_label_without_source_checks_regulation_only_and_is_not_failure():
    r = check_slot("slot1/label", "This will cure acne", [], ROWS, {})
    assert [f["external_id"] for f in r["flags"] if f["type"] == "regulatory"] == ["RG-1"]
    assert (r["terms_applicable"], r["terms"], r["complete"]) == (False, [], True)  # 강제 용어 비대상 — 실패 아님
    assert slot_check_state(r) == {"state": "settled", "reasons": []}


def test_single_source_same_as_block_rules():
    r = check_slot("slot1/headline", "A moisturizing cream", [("blk_1", "보습 크림")], ROWS, {"blk_1": [MOIST]})
    assert [(t["glossary_id"], t["status"], t["source_block_keys"]) for t in r["terms"]] == [("G-1", "applied", ["blk_1"])]
    r = check_slot("slot1/headline", "A rich cream", [("blk_1", "보습 크림")], ROWS, {"blk_1": [MOIST]})
    assert _unapplied(r) == ["G-1"]


def test_multi_source_selects_per_block_and_matches_whole_slot_text():
    sources = [("blk_1", "보습 크림"), ("blk_2", "진정 효과")]
    supply = {"blk_1": [MOIST], "blk_2": [SOOTH]}
    r = check_slot("slot1/body", "A moisturizing and soothing cream", sources, ROWS, supply)
    assert {(t["glossary_id"], t["status"], tuple(t["source_block_keys"])) for t in r["terms"]} == {
        ("G-1", "applied", ("blk_1",)), ("G-2", "applied", ("blk_2",))}
    r = check_slot("slot1/body", "A moisturizing cream", sources, ROWS, supply)
    assert _unapplied(r) == ["G-2"]  # 그 용어를 요구한 출처(blk_2)만 — 원문을 이어 붙이지 않음


def test_term_of_other_source_does_not_create_wrong_unapplied():
    """AI-34 시험: blk_1 원문에도 「진정」이 있지만 blk_1 의 고정 용어에는 없다. 합친 목록으로 고르면 잘못된 미적용이 생긴다."""
    sources = [("blk_1", "보습 진정 크림"), ("blk_2", "가벼운 제형")]
    supply = {"blk_1": [MOIST], "blk_2": [SOOTH]}  # SOOTH 는 blk_2 에 고정됐지만 blk_2 원문에는 「진정」이 없다
    r = check_slot("slot1/body", "A moisturizing cream", sources, ROWS, supply)
    assert _unapplied(r) == []
    union = {"blk_1": [MOIST, SOOTH], "blk_2": [SOOTH]}  # 대조: 합친 목록을 blk_1 에 주면 미적용이 생긴다(이 함수는 블록별 공급만 받는다)
    assert _unapplied(check_slot("slot1/body", "A moisturizing cream", sources, ROWS, union)) == ["G-2"]


def test_same_term_id_with_different_content_is_input_error():
    other = GlossaryTerm("G-1", "보습", "hydrating", "enforced")
    with pytest.raises(ValueError):
        check_slot("s", "x", [("blk_1", "보습"), ("blk_2", "보습")], ROWS, {"blk_1": [MOIST], "blk_2": [other]})
    with pytest.raises(ValueError):
        check_slot("s", "x", [("blk_1", "보습")], ROWS, {"blk_9": [MOIST]})  # 출처가 아닌 블록의 용어


def test_incomplete_maps_to_failed_with_reasons():
    r = check_slot("s", "A cream", [("blk_1", "보습 크림")], ROWS, None)  # 용어를 받지 못함
    assert r["complete"] is False and slot_check_state(r) == {"state": "failed", "reasons": ["terms_not_supplied"]}
    r = check_slot("s", "A cream", [], [RegRow("RG-9", "regulated", [])], {})  # 영어 패턴 없는 규제 행
    assert slot_check_state(r) == {"state": "failed", "reasons": ["regulatory_pattern_missing:RG-9"]}


def test_text_origin_only_adopted_compression_is_compressed():
    res = SimpleNamespace(status="ok", fields=[SimpleNamespace(slot=1, field="headline", outcome="compressed"),
                                               SimpleNamespace(slot=1, field="body", outcome="kept")])
    origin = text_origin_from_compress(res)
    m = SimpleNamespace(position=1)
    assert origin(m, SimpleNamespace(field_path="headline")) == TEXT_ORIGIN_COMPRESSED
    assert origin(m, SimpleNamespace(field_path="body")) == TEXT_ORIGIN_COMPOSED
    assert origin(SimpleNamespace(position=2), SimpleNamespace(field_path="headline")) == TEXT_ORIGIN_COMPOSED
    failed = text_origin_from_compress(SimpleNamespace(status="failed", fields=[]))
    assert failed(m, SimpleNamespace(field_path="headline")) == TEXT_ORIGIN_COMPOSED
    assert text_origin_from_compress(None)(m, SimpleNamespace(field_path="headline")) == TEXT_ORIGIN_COMPOSED
