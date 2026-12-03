"""A+ 7칸 구성 입력 블록 고르기(app/flows/aplus_input.py) — AI-19(AI 확인 2026-12-01): 번역 실패 · 공백 · 제품 라벨 · 로고 블록 제외.

실제 PostgreSQL 일회용 DB(마이그레이션 head)에 섹션 · 블록을 직접 넣고 고른 결과를 본다. 작업 흐름 연결(N4 A+ 단계)은 없다 — 함수 단위.
"""
from __future__ import annotations

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from tests.exec_db import fresh_database, requires_db, seed_job

pytestmark = requires_db


@pytest.fixture(scope="module")
def db_url():
    with fresh_database() as url:
        yield url


def _section(c, job, order, bucket="include"):
    return c.execute(text("INSERT INTO section (job_id, source_image_id, section_order, bucket) VALUES (:j, 0, :o, :b) RETURNING id"),
                     {"j": job, "o": order, "b": bucket}).scalar()


def _block(c, sec, order, *, src="원문", trans="EN", label=False, logo=False, role="body"):
    return c.execute(text(
        "INSERT INTO text_block (section_id, block_order, role, source_ko, trans_1, is_product_label, is_brand_logo) "
        "VALUES (:s, :o, :r, :src, :t, :pl, :bl) RETURNING id"),
        {"s": sec, "o": order, "r": role, "src": src, "t": trans, "pl": label, "bl": logo}).scalar()


def test_compose_blocks_exclude_failed_blank_label_logo_and_excluded_sections(db_url):
    from app.flows import aplus_input

    eng = create_engine(db_url)
    try:
        with eng.begin() as c:
            job = seed_job(c)["job"]
            s2 = _section(c, job, 2)  # 섹션 차례가 id 차례와 다르게
            s1 = _section(c, job, 1)
            sx = _section(c, job, 3, bucket="exclude")
            keep = {
                "s1_title": _block(c, s1, 1, role="title", trans="Deep Moisture"),
                "s1_body": _block(c, s1, 3, trans="Lasts 48 hours"),
                "s2_body": _block(c, s2, 1, trans="Vegan"),
            }
            drop = {
                "label": _block(c, s1, 2, label=True),                   # 제품 라벨
                "logo": _block(c, s1, 4, logo=True),                     # 브랜드 로고
                "undecided": _block(c, s1, 5, label=None, logo=None),    # 라벨 · 로고 판정 전(is_excluded NULL)
                "failed": _block(c, s2, 2, trans=None),                  # 번역 실패
                "blank_trans": _block(c, s2, 3, trans=" \n　"),     # 공백 번역
                "blank_source": _block(c, s2, 4, src="  "),              # 공백 원문
                "null_source": _block(c, s2, 5, src=None),
                "excluded_section": _block(c, sx, 1),                    # 제외 섹션
            }
        with Session(eng) as db:
            got = aplus_input.compose_blocks(db, job)
    finally:
        eng.dispose()
    assert [b.block_key for b in got] == [f"blk_{keep['s1_title']}", f"blk_{keep['s1_body']}", f"blk_{keep['s2_body']}"]
    assert [b.section_key for b in got] == [f"sec_{s1}", f"sec_{s1}", f"sec_{s2}"]
    assert [(b.role, b.text, b.block_order) for b in got] == [("title", "Deep Moisture", 1), ("body", "Lasts 48 hours", 3), ("body", "Vegan", 1)]
    assert not ({f"blk_{i}" for i in drop.values()} & {b.block_key for b in got})


def test_is_compose_material_matches_render_target_rule():
    from app.flows.aplus_input import is_compose_material

    base = {"is_excluded": False, "source_ko": "원문", "trans_1": "EN"}
    assert is_compose_material(base)
    for change in ({"is_excluded": True}, {"is_excluded": None}, {"source_ko": None}, {"source_ko": " \t"},
                   {"trans_1": None}, {"trans_1": ""}, {"trans_1": "　"}):
        assert not is_compose_material({**base, **change}), change
