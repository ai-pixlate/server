"""A+ 7칸 구성 입력(문구 재료) 블록 고르기 — README 7.9 ② 「AI 단계 확정」 · AI-19(AI 확인 2026-12-01).

A+ 구성(`pipeline/aplus/plan.py` `run`)에 넘기는 1차 번역 블록(`TranslatedBlock`)에서 **번역 실패 · 공백 · 제품 라벨 · 로고 블록은
호출자(BE)가 넣지 않는다**(`TranslatedBlock` 설명 · AI-19). 기준은 ⑨ 렌더 대상(`downstream._render_inputs`)과 같다:
- `is_excluded` 가 False 가 아닌 블록(제품 라벨 · 브랜드 로고 = True, 판정 전 = NULL)은 넣지 않는다
- 원문이 없거나 공백뿐인 블록은 넣지 않는다
- 1차 번역이 없거나(번역 실패 — NULL) 공백뿐인 블록은 넣지 않는다
- 섹션은 지금 채택한 분석의 포함(`include`) 섹션만 — 제외 섹션은 문구 · 사진 · 라벨 어디에도 쓰지 않는다(#158 ③)

순서는 섹션 차례(`section_order`) → 블록 차례(`block_order`) → id. 문구는 저장된 `trans_1` 그대로다(공백 정리는 AI `normalize_text` 몫).
작업 흐름(N4 A+ 단계)에는 아직 연결하지 않았다 — A+ 단계 인계(AI-32) 답 전(README 7.9 ④).
"""
from __future__ import annotations

from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.flows import common


def is_compose_material(row: dict[str, Any]) -> bool:
    """구성 재료가 되는 블록인가 — 라벨 · 로고 · 판정 전 · 빈 원문 · 번역 없음(실패) · 공백 번역이면 아니다."""
    return row["is_excluded"] is False and bool((row["source_ko"] or "").strip()) and bool((row["trans_1"] or "").strip())


def compose_blocks(db: Session, job_id: int) -> list[Any]:
    """작업의 A+ 구성 입력 블록(`pipeline.types` 가 아닌 `pipeline.aplus.plan.TranslatedBlock`) 목록."""
    from pipeline.aplus.plan import TranslatedBlock  # 무거운 AI 모듈은 부를 때만 불러온다

    out = []
    for sec in common.visible_sections(db, job_id, include_only=True):
        rows = db.execute(text(
            "SELECT id, block_order, role, is_excluded, source_ko, trans_1 FROM text_block WHERE section_id = :s ORDER BY block_order, id"),
            {"s": sec["id"]}).mappings().all()
        out.extend(TranslatedBlock(block_key=common.block_key(r["id"]), section_key=common.section_key(sec["id"]),
                                   block_order=r["block_order"], role=r["role"], text=r["trans_1"])
                   for r in rows if is_compose_material(dict(r)))
    return out
