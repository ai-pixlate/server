"""A+ 텍스트 슬롯 규칙 검사(셀러가 고친 칸 · 모델 호출 없음) — 기존 번역문 규칙 검사(`stages/text_check.check_block`)를 그대로 쓴다.

AI 결정(2026-12-02 · AI-13 · AI-14 · AI-34)과 PM 결정(12-02 A5 · README 7.9 ③ P3)을 따른다.
- 검사 대상 문구 = **완성된 슬롯 영어 문구 전체**(한 문자열). 규제 검사는 그 문구 전체에 한 번 한다.
- 출처 한국어 원문은 **이어 붙이지 않는다** — 블록별로 그대로 두고, 적용할 강제 용어는 출처 블록마다 그 블록 원문으로 고른다
  (원문 쪽 매칭은 지금 규칙대로 블록 경계 안). 고른 용어는 슬롯 영어 문구 전체에서 찾는다.
- 용어 공급(AI-34): 출처 블록마다 그 블록의 채택 번역 시도에 고정된 용어만 쓴다(`terms_by_block`). 다른 출처의 용어로 이 블록의 적용
  용어를 고르지 않는다. 같은 용어 ID 의 내용이 출처 사이에서 다르면 입력 오류(ValueError).
- 출처 0개(라벨 등): 영어 규제 검사만 한다. 한국어 원문이 없는 칸의 강제 용어 검사는 의도적 비대상이며 실패가 아니다(PM P3).
- 출처 블록의 검사 결과 · 상태는 참고 신호일 뿐 슬롯을 settled 로 만들지 않는다(AI-13) — 이 함수는 슬롯 자체를 검사한다.
- 결과를 원본 블록에 쓰지 않는다. 결과 저장 · 등록 흐름 · 공개 필드는 BE–FE 계약(이 모듈 밖).

확정(AI 회신 12-05 — 사용자 전달): 고른 용어를 슬롯 영어 문구 전체에서 찾는 현행 방식을 인정한다(원래 블록 경계를 넘어 걸리는 영어 매칭
포함 — 슬롯 문구는 한 문자열이라 경계가 없다). 검사 단위는 칸이고 출처 없는 칸도 규제 검사 대상, 출처 1개 칸은 재검사(recheck)와 같은
핵심 규칙이다. 신호마다 출처 키를 더하지 않으며 용어 결과의 출처 정보(`source_block_keys`)는 그대로 둔다.
"""
from __future__ import annotations

from typing import Any, Mapping, Sequence

from pipeline.stages import text_check

STAGE = "aplus_slot_check"


def _supply_conflicts(terms_by_block: Mapping[str, Sequence[text_check.GlossaryTerm]]) -> list[str]:
    seen: dict[str, tuple[str, str, str]] = {}
    bad = []
    for terms in terms_by_block.values():
        for t in terms:
            v = (t.term_ko, t.term_target, t.enforcement)
            if t.glossary_id in seen and seen[t.glossary_id] != v:
                bad.append(t.glossary_id)
            seen.setdefault(t.glossary_id, v)
    return sorted(set(bad))


def check_slot(slot_key: str, text: str, sources: Sequence[tuple[str, str]], rows: Sequence[text_check.RegRow],
               terms_by_block: Mapping[str, Sequence[text_check.GlossaryTerm]] | None) -> dict[str, Any]:
    """슬롯 하나 검사. `sources` = [(출처 블록 키, 한국어 원문)] (슬롯 `source_block_ids` 순서), `terms_by_block` = 출처 블록 키 → 그 블록의
    채택 번역 시도에 고정된 용어(None = 용어를 받지 못함 — 강제 용어를 검사하지 않고 complete=False).
    데이터 오류(MatchConflictError · PatternError · GlossaryDataError)는 그대로 올린다 — 호출자가 검사 실패로 기록한다(통과로 바꾸지 않음)."""
    keys = [k for k, _ in sources]
    if len(set(keys)) != len(keys):
        raise ValueError(f"{slot_key}: 출처 블록이 겹친다 {keys}")
    if terms_by_block is not None:
        if not set(terms_by_block) <= set(keys):
            raise ValueError(f"{slot_key}: 출처가 아닌 블록의 용어가 왔다 {sorted(set(terms_by_block) - set(keys))}")
        bad = _supply_conflicts(terms_by_block)
        if bad:
            raise ValueError(f"{slot_key}: 같은 용어 ID 의 내용이 출처마다 다르다 {bad}")
    reg = text_check.check_block(slot_key, 0, text, "", list(rows), [])  # 규제 — 슬롯 영어 문구 전체 · 용어 없음
    flags = [{k: v for k, v in f.items() if k != "revision"} for f in reg["flags"]]
    terms: dict[str, dict[str, Any]] = {}
    terms_checked = terms_by_block is not None
    complete = bool(reg["complete"])
    if sources and terms_checked:
        for key, source_ko in sources:
            r = text_check.check_block(key, 0, text, source_ko, [], list(terms_by_block.get(key, [])))  # 이 블록 원문 · 이 블록 용어만
            complete = complete and bool(r["complete"])
            for t in r["terms"]:
                row = terms.setdefault(t["glossary_id"], {**t, "source_block_keys": []})
                row["source_block_keys"].append(key)
            for f in r["flags"]:
                f = {k: v for k, v in f.items() if k != "revision"}
                if f not in flags:
                    flags.append(f)
    elif sources and not terms_checked:
        complete = False  # 용어를 받지 못함 — 검사 범위 부족(실패로 넘김 — 통과로 바꾸지 않음)
    return {
        "slot_key": slot_key, "text": text, "regulatory": reg["regulatory"], "terms": list(terms.values()), "flags": flags,
        "terms_applicable": bool(sources),  # False = 출처 원문 없음 — 강제 용어 의도적 비대상(PM P3 · 실패 아님)
        "terms_checked": terms_checked, "complete": complete, "rules": reg["rules"],
        "incomplete_reasons": _reasons(reg, terms, sources, terms_checked),
    }


def _reasons(reg: dict[str, Any], terms: dict[str, dict[str, Any]], sources: Sequence[Any], terms_checked: bool) -> list[str]:
    out = []
    if reg["regulatory"]["unchecked_ids"]:
        out.append("regulatory_pattern_missing:" + ",".join(reg["regulatory"]["unchecked_ids"]))
    unverifiable = sorted(g for g, t in terms.items() if t["status"] == "unverifiable")
    if unverifiable:
        out.append("term_unverifiable:" + ",".join(unverifiable))
    if sources and not terms_checked:
        out.append("terms_not_supplied")
    return out
