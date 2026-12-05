"""0026 — A+ 슬롯 규칙 검사 실행 제약 + 5A 항목 색 표. 일회용 시험 DB 에서만(PIXLATE_TEST_DATABASE_URL — dev · 운영 DB 아님).

M1 head: 0025 실행 제약 유지 + 새 단계 허용(aplus/aplus_module 만) · 다른 조합 거절 · 색 표 제약
M2 downgrade 0026→0025: 검사 시도 또는 색 행이 있으면 멈춤(지우지 않음 · 판 그대로) → 행을 시험이 치운 뒤 내려감 →
   실행 제약 · 하류 허용 단계 트리거가 새 0025 DB 와 같음 · 새 단계 거절 · 표 없음 → 다시 head(새 head DB 와 같음)
"""
from __future__ import annotations

import pytest
import sqlalchemy.exc
from alembic import command
from sqlalchemy import create_engine, text

from tests.exec_db import alembic_config, fresh_database, requires_db, seed_job

pytestmark = requires_db

STAGE = "aplus_slot_check"
_DEFS = ("SELECT conname, pg_get_constraintdef(oid) AS d FROM pg_constraint "
         "WHERE conrelid = 'job_async_task'::regclass AND conname IN ('ck_jat_stage', 'ck_jat_k1_attempt') ORDER BY conname")
_GUARD = "SELECT prosrc FROM pg_proc WHERE proname = 'job_async_task_guard'"
_INS = ("INSERT INTO job_async_task (job_id, task_type, unit_type, unit_id, status, parent_task_id, stage, attempt_no, is_current, "
        "retry_count, max_retry, input_manifest, input_fingerprint, target_count) VALUES "
        "(:j, :tt, :ut, :u, 'pending', :r, :st, 1, true, 0, 0, '{}'::jsonb, :fp, 1) RETURNING id")


def _snapshot(url: str) -> dict:
    eng = create_engine(url)
    try:
        with eng.connect() as c:
            return {"defs": [tuple(r) for r in c.execute(text(_DEFS)).all()], "guard": c.execute(text(_GUARD)).scalar(),
                    "version": c.execute(text("SELECT version_num FROM alembic_version")).scalar(),
                    "color": c.execute(text("SELECT to_regclass('aplus_item_color') IS NOT NULL")).scalar()}
    finally:
        eng.dispose()


@pytest.fixture(scope="module")
def refs():
    """비교 기준: 새로 0025 까지 올린 DB · 새로 head 까지 올린 DB 의 실행 제약 · 트리거 정의."""
    with fresh_database("0025") as u25:
        r25 = _snapshot(u25)
    with fresh_database() as uh:
        rh = _snapshot(uh)
    assert (r25["version"], r25["color"], rh["version"], rh["color"]) == ("0025", False, "0026", True)
    return {"0025": r25, "head": rh}


def _seed(c):
    ids = seed_job(c)
    run = c.execute(text("INSERT INTO job_async_task (job_id, task_type, unit_type, unit_id, status, run_kind, run_scope, max_retry) "
                         "VALUES (:j, 'translate', 'job', :j, 'running', 'downstream', '{}'::jsonb, 0) RETURNING id"),
                    {"j": ids["job"]}).scalar_one()
    rid = c.execute(text("INSERT INTO aplus_result (job_id) VALUES (:j) RETURNING id"), {"j": ids["job"]}).scalar_one()
    mid = c.execute(text("INSERT INTO aplus_module (result_id, position, state, template, layout, mirror) "
                         "VALUES (:r, 5, 'ok', '5A', 'default', false) RETURNING id"), {"r": rid}).scalar_one()
    return ids["job"], run, mid


def test_head_allows_new_stage_only_for_aplus_module_and_keeps_0025_defs(refs):
    r25, rh = refs["0025"], refs["head"]
    d25, dh = dict(r25["defs"]), dict(rh["defs"])
    assert STAGE not in d25["ck_jat_stage"] and STAGE in dh["ck_jat_stage"]
    assert "aplus_render" in dh["ck_jat_stage"] and "aplus_render" in dh["ck_jat_k1_attempt"]  # 0025 단계 · 조합 유지
    assert STAGE not in r25["guard"] and rh["guard"].replace(f", '{STAGE}'", "") == r25["guard"]  # 트리거는 새 단계 하나만 더함
    with fresh_database() as url:
        eng = create_engine(url)
        try:
            with eng.begin() as c:
                job, run, mid = _seed(c)
            ok = {"j": job, "tt": "aplus", "ut": "aplus_module", "u": mid, "r": run, "st": STAGE, "fp": "0" * 64}
            for bad in ({"tt": "translate"}, {"ut": "job"}, {"ut": "section"}):  # 새 단계는 aplus/aplus_module 조합만
                with pytest.raises(sqlalchemy.exc.DBAPIError):
                    with eng.begin() as c:
                        c.execute(text(_INS), {**ok, **bad})
            with eng.begin() as c:
                assert c.execute(text(_INS), ok).scalar_one()
            with eng.begin() as c:  # 측정 단계(0025)는 같은 모듈에서 따로 현재 시도를 가진다(단계가 열쇠 — 서로 대체하지 않음)
                assert c.execute(text(_INS), {**ok, "st": "aplus_render"}).scalar_one()
            for bad in ("#abcdef", "#ABCDE", "ABCDEF1", "#GGGGGG"):
                with pytest.raises(sqlalchemy.exc.IntegrityError):
                    with eng.begin() as c:
                        c.execute(text("INSERT INTO aplus_item_color (module_id, item_index, color) VALUES (:m, 0, :c)"), {"m": mid, "c": bad})
            with pytest.raises(sqlalchemy.exc.IntegrityError):
                with eng.begin() as c:
                    c.execute(text("INSERT INTO aplus_item_color (module_id, item_index, color) VALUES (:m, -1, '#ABCDEF')"), {"m": mid})
            with eng.begin() as c:
                c.execute(text("INSERT INTO aplus_item_color (module_id, item_index, color) VALUES (:m, 0, '#ABCDEF')"), {"m": mid})
            with pytest.raises(sqlalchemy.exc.IntegrityError):  # 항목 하나에 한 행
                with eng.begin() as c:
                    c.execute(text("INSERT INTO aplus_item_color (module_id, item_index, color) VALUES (:m, 0, '#000000')"), {"m": mid})
        finally:
            eng.dispose()


def test_downgrade_stops_with_rows_then_round_trips_to_same_defs(refs):
    with fresh_database() as url:
        eng = create_engine(url)
        try:
            with eng.begin() as c:
                job, run, mid = _seed(c)
                att = c.execute(text(_INS), {"j": job, "tt": "aplus", "ut": "aplus_module", "u": mid, "r": run, "st": STAGE,
                                             "fp": "0" * 64}).scalar_one()
            # 검사 시도만 있음 → 멈춤
            with pytest.raises(sqlalchemy.exc.DBAPIError, match="0026 downgrade"):
                command.downgrade(alembic_config(), "0025")
            assert _snapshot(url)["version"] == "0026"
            with eng.begin() as c:
                assert c.execute(text("SELECT count(*) FROM job_async_task WHERE id = :t"), {"t": att}).scalar() == 1  # 지우지 않음
                c.execute(text("DELETE FROM job_async_task WHERE id = :t"), {"t": att})
                c.execute(text("INSERT INTO aplus_item_color (module_id, item_index, color) VALUES (:m, 2, '#0F0F0F')"), {"m": mid})
            # 색 행만 있음 → 멈춤
            with pytest.raises(sqlalchemy.exc.DBAPIError, match="0026 downgrade"):
                command.downgrade(alembic_config(), "0025")
            snap = _snapshot(url)
            assert (snap["version"], snap["color"]) == ("0026", True) and snap["defs"] == refs["head"]["defs"]  # 판 · 제약 그대로
            with eng.begin() as c:
                assert c.execute(text("SELECT item_index, color FROM aplus_item_color WHERE module_id = :m"), {"m": mid}).all() == [(2, "#0F0F0F")]
                c.execute(text("DELETE FROM aplus_item_color"))  # 시험이 직접 치운다(마이그레이션은 지우지 않는다)
            command.downgrade(alembic_config(), "0025")
            snap = _snapshot(url)
            assert (snap["version"], snap["color"]) == ("0025", False)
            assert (snap["defs"], snap["guard"]) == (refs["0025"]["defs"], refs["0025"]["guard"])  # 0025 정의 그대로 복구
            with pytest.raises(sqlalchemy.exc.DBAPIError):  # 0025 에서는 새 단계 거절
                with eng.begin() as c:
                    c.execute(text(_INS), {"j": job, "tt": "aplus", "ut": "aplus_module", "u": mid, "r": run, "st": STAGE, "fp": "0" * 64})
            with eng.begin() as c:  # 기존 측정 단계는 그대로 허용
                assert c.execute(text(_INS), {"j": job, "tt": "aplus", "ut": "aplus_module", "u": mid, "r": run, "st": "aplus_render",
                                              "fp": "0" * 64}).scalar_one()
            command.upgrade(alembic_config(), "head")
            snap = _snapshot(url)
            assert (snap["version"], snap["color"], snap["defs"], snap["guard"]) == ("0026", True, refs["head"]["defs"], refs["head"]["guard"])
        finally:
            eng.dispose()
