"""0018(하류 대표 실행 재개 허용) — 트리거 규칙 · 되돌림 · 다시 올림. 실제 PostgreSQL, 이 모듈 전용 DB.

허용은 「신규 실행 체계 · 대표 · downstream · 미취소 · done → running」 하나뿐이다. 그 밖의 done · cancelled 변경은 SQL 로 직접
UPDATE 해도 트리거가 거절한다(애플리케이션 검사와 별개로 DB 가 막는지 본다). 다른 불변 규칙(실행 범위 · 고정 입력 · lease_epoch 등)과
활성 대표 중복 금지(U1)는 그대로인지, downgrade 가 함수만 0015 정의로 되돌리고 업무 행을 건드리지 않는지, 다시 올리면 같은 규칙인지 본다.
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest
import sqlalchemy.exc
from alembic import command
from sqlalchemy import create_engine, text

from tests.exec_db import alembic_config, fresh_database, requires_db, seed_job

pytestmark = requires_db

ROOT = Path(__file__).resolve().parents[1]
TASK_TYPE = {"analysis": "ocr", "downstream": "translate", "final_render": "render"}


def _mig():
    path = ROOT / "migrations" / "versions" / "0018_reopen_downstream_run.py"
    spec = importlib.util.spec_from_file_location("_m0018_test", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _load(name: str):
    path = ROOT / "migrations" / "versions" / name
    spec = importlib.util.spec_from_file_location("_m_" + path.stem + "_test", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _head_guard() -> str:
    """head(0026) 의 트리거 정의 — 0018 정의에서 하류 실행 허용 단계에 A+ 단계(aplus_* · 0021) · 측정 단계 aplus_render(0025) ·
    슬롯 검사 단계 aplus_slot_check(0026)만 더한 것. 0022 ~ 0024 는 이 함수를 바꾸지 않는다(작업 열 · 판매 사이트 · OTC 종류)."""
    m21, m25 = _load("0021_aplus_channel_seed.py"), _load("0025_aplus_image_slot_measure.py")
    m26 = _load("0026_aplus_slot_check_item_color.py")
    g21, g25, g26 = m21._exec_defs(True)[2], m25._exec_defs(True)[2], m26._exec_defs(True)[2]
    g18 = _mig().guard_0018()
    assert g21.replace(", " + m21._APLUS_IN[1:-1], "") == g18  # A+ 단계 목록 말고는 0018 정의 그대로
    assert g25.replace(f", '{m25.STAGE}'", "") == g21  # 0025 는 측정 단계 하나만 더한다
    assert g26.replace(f", '{m26.STAGE}'", "") == g25  # 0026 은 슬롯 검사 단계 하나만 더한다
    return g26


def _body(create_sql: str) -> str:
    """CREATE FUNCTION … AS $$ 본문 $$ 의 본문(pg_proc.prosrc 와 비교)."""
    return create_sql.split("$$", 2)[1]


@pytest.fixture(scope="module")
def db():
    with fresh_database() as url:
        eng = create_engine(url)
        try:
            yield eng
        finally:
            eng.dispose()


def _prosrc(c):
    return c.execute(text("SELECT prosrc FROM pg_proc WHERE proname = 'job_async_task_guard'")).scalar()


def _run(c, job, kind, status="done", scope=None):
    rid = c.execute(text(
        "INSERT INTO job_async_task (job_id, task_type, unit_type, unit_id, status, started_at, run_kind, run_scope, max_retry) "
        "VALUES (:j, :tt, 'job', :j, 'running', now(), :k, CAST(:s AS jsonb), 0) RETURNING id"),
        {"j": job, "tt": TASK_TYPE[kind], "k": kind, "s": json.dumps(scope or {"job_id": job, "section_ids": []})}).scalar()
    if status != "running":
        c.execute(text("UPDATE job_async_task SET status = CAST(:st AS varchar), finished_at = now(), "
                       "cancelled_at = CASE WHEN CAST(:st AS varchar) = 'cancelled' THEN now() END WHERE id = :r"),
                  {"st": status, "r": rid})
    return rid


def _attempt(c, job, run, status="done"):
    aid = c.execute(text(
        "INSERT INTO job_async_task (job_id, task_type, unit_type, unit_id, status, parent_task_id, stage, attempt_no, is_current, "
        "retry_count, max_retry, input_manifest, input_fingerprint, target_count) VALUES (:j, 'render', 'job', :j, 'pending', :r, "
        "'final_render', 1, true, 0, 2, CAST('{\"x\": 1}' AS jsonb), :fp, 0) RETURNING id"),
        {"j": job, "r": run, "fp": "a" * 64}).scalar()
    c.execute(text("UPDATE job_async_task SET status = :st, finished_at = now() WHERE id = :t"), {"st": status, "t": aid})
    return aid


def _job(c):
    return seed_job(c)["job"]


def _reopen_sql(c, rid):
    c.execute(text("UPDATE job_async_task SET status = 'running', finished_at = NULL WHERE id = :r"), {"r": rid})


def test_head_function_is_0015_definition_with_only_the_terminal_condition_changed(db):
    m = _mig()
    g15, g18 = m.guard_0015(), m.guard_0018()
    assert g15.count(m.OLD_TERMINAL) == 1 and g18.count(m.NEW_TERMINAL) == 1 and m.OLD_TERMINAL not in g18
    assert g18.replace(m.NEW_TERMINAL, m.OLD_TERMINAL) == g15  # 그 한 조건 말고는 0015 정의 그대로
    assert "'text_check', 'translation_review'" in g18  # 0015 가 더한 검사 단계 규칙 유지
    with db.connect() as c:
        # head 는 0026 — 0019 · 0020 · 0022 ~ 0024 는 트리거를 바꾸지 않고, 0021 은 하류 허용 단계에 A+ 단계를, 0025 는 측정 단계
        # aplus_render 하나를, 0026 은 슬롯 검사 단계 aplus_slot_check 하나를 더한다(종료 조건은 0018 그대로)
        assert c.execute(text("SELECT version_num FROM alembic_version")).scalar() == "0026"
        assert _prosrc(c) == _body(_head_guard()) and m.NEW_TERMINAL in _head_guard()


@pytest.mark.parametrize("copies", [0, 2])
def test_guard_0018_refuses_when_target_block_is_not_exactly_once(monkeypatch, copies):
    """치환 대상 블록이 0번 · 2번이면(이전 정의가 예상과 다름) 함수 정의를 만들지 않고 RuntimeError — 적용 전에 멈춘다."""
    m = _mig()
    real = m.guard_0015()
    fake = real.replace(m.OLD_TERMINAL, "") if copies == 0 else real.replace(m.OLD_TERMINAL, m.OLD_TERMINAL + "\n" + m.OLD_TERMINAL)
    assert fake.count(m.OLD_TERMINAL) == copies
    monkeypatch.setattr(m, "guard_0015", lambda: fake)
    with pytest.raises(RuntimeError, match="0015 트리거 정의가 예상과 다르다"):
        m.guard_0018()


def test_allowed_downstream_run_done_to_running_keeps_scope_and_attempts(db):
    with db.begin() as c:
        job = _job(c)
        scope = {"job_id": job, "section_ids": [1, 2], "analysis_task_id": 7}
        rid = _run(c, job, "downstream", scope=scope)
        before = dict(c.execute(text("SELECT run_scope, run_kind, job_id, lease_epoch FROM job_async_task WHERE id = :r"), {"r": rid}).mappings().one())
        _reopen_sql(c, rid)
        after = dict(c.execute(text("SELECT status, run_scope, run_kind, job_id, lease_epoch FROM job_async_task WHERE id = :r"),
                               {"r": rid}).mappings().one())
    assert after.pop("status") == "running" and after == before


@pytest.mark.parametrize("case", ["analysis_run", "final_render_run", "attempt_done", "attempt_cancelled", "downstream_cancelled",
                                  "downstream_done_to_failed", "downstream_done_to_pending", "downstream_done_to_cancelled",
                                  "reopen_sets_cancelled_at"])
def test_forbidden_terminal_changes_even_by_direct_sql(db, case):
    with db.begin() as c:
        job = _job(c)
    sql, params = "UPDATE job_async_task SET status = 'running', finished_at = NULL WHERE id = :r", {}
    with db.begin() as c:
        if case == "analysis_run":
            target = _run(c, job, "analysis")
        elif case == "final_render_run":
            target = _run(c, job, "final_render")
        elif case in ("attempt_done", "attempt_cancelled"):
            fr = _run(c, job, "final_render", status="running")
            target = _attempt(c, job, fr, status="done" if case == "attempt_done" else "cancelled")
        elif case == "downstream_cancelled":
            target = _run(c, job, "downstream", status="cancelled")
        else:
            target = _run(c, job, "downstream")
            if case == "downstream_done_to_failed":
                sql = "UPDATE job_async_task SET status = 'failed' WHERE id = :r"
            elif case == "downstream_done_to_cancelled":
                sql = "UPDATE job_async_task SET status = 'cancelled', cancelled_at = now() WHERE id = :r"
            elif case == "downstream_done_to_pending":
                sql = "UPDATE job_async_task SET status = 'pending' WHERE id = :r"
            else:
                sql = "UPDATE job_async_task SET status = 'running', cancelled_at = now() WHERE id = :r"
    with pytest.raises(sqlalchemy.exc.ProgrammingError, match="상태는 바꿀 수 없다"):
        with db.begin() as c:
            c.execute(text(sql), {"r": target, **params})
    with db.connect() as c:
        assert c.execute(text("SELECT status FROM job_async_task WHERE id = :r"), {"r": target}).scalar() in ("done", "cancelled")


def test_other_invariants_still_hold_on_reopened_run(db):
    """다시 연 실행에도 범위 · 식별 불변 규칙은 그대로다(트리거의 다른 조건을 건드리지 않았다)."""
    with db.begin() as c:
        job = _job(c)
        rid = _run(c, job, "downstream")
        _reopen_sql(c, rid)
    with pytest.raises(sqlalchemy.exc.ProgrammingError, match="고정 입력은 바꿀 수 없다"):
        with db.begin() as c:
            c.execute(text("UPDATE job_async_task SET run_scope = CAST('{}' AS jsonb) WHERE id = :r"), {"r": rid})
    with pytest.raises(sqlalchemy.exc.ProgrammingError, match="lease_epoch"):
        with db.begin() as c:
            c.execute(text("UPDATE job_async_task SET lease_epoch = lease_epoch + 1 WHERE id = :r"), {"r": rid})
            c.execute(text("UPDATE job_async_task SET lease_epoch = lease_epoch - 1 WHERE id = :r"), {"r": rid})


def test_u1_unique_active_run_blocks_reopen_when_another_downstream_is_active(db):
    with db.begin() as c:
        job = _job(c)
        old = _run(c, job, "downstream")
        _run(c, job, "downstream", status="running")  # 같은 작업의 다른 활성 하류 실행
    with pytest.raises(sqlalchemy.exc.IntegrityError, match="uq_jat_u1_active_run"):
        with db.begin() as c:
            _reopen_sql(c, old)


def test_downgrade_restores_0015_function_only_then_upgrade_again(db):
    """downgrade: 함수만 0015 정의로 — 이미 다시 열린 running 하류 실행은 그대로(지우거나 완료로 바꾸지 않음), 이후 running → done 은
    옛 규칙도 허용, done 이 된 뒤 재개는 옛 규칙에서 거절. 다시 upgrade 하면 같은 0018 규칙."""
    m = _mig()
    with db.begin() as c:
        job = _job(c)
        reopened = _run(c, job, "downstream")
        _reopen_sql(c, reopened)
        n_tasks = c.execute(text("SELECT count(*) FROM job_async_task")).scalar()
    command.downgrade(alembic_config(), "0017")
    try:
        with db.connect() as c:
            assert c.execute(text("SELECT version_num FROM alembic_version")).scalar() == "0017"
            assert _prosrc(c) == _body(m.guard_0015())
            assert c.execute(text("SELECT count(*) FROM job_async_task")).scalar() == n_tasks  # 업무 행 그대로
            assert c.execute(text("SELECT status FROM job_async_task WHERE id = :r"), {"r": reopened}).scalar() == "running"
        with db.begin() as c:
            c.execute(text("UPDATE job_async_task SET status = 'done', finished_at = now() WHERE id = :r"), {"r": reopened})
        with pytest.raises(sqlalchemy.exc.ProgrammingError, match="done 상태는 바꿀 수 없다"):
            with db.begin() as c:
                _reopen_sql(c, reopened)
    finally:
        command.upgrade(alembic_config(), "head")
    with db.connect() as c:
        assert c.execute(text("SELECT version_num FROM alembic_version")).scalar() == "0026"  # head(0021 · 0025 · 0026 은 하류 허용 단계에 A+ · 측정 · 슬롯 검사 단계만 더함)
        assert _prosrc(c) == _body(_head_guard())
    with db.begin() as c:
        _reopen_sql(c, reopened)  # 다시 허용
        assert c.execute(text("SELECT status FROM job_async_task WHERE id = :r"), {"r": reopened}).scalar() == "running"
    with pytest.raises(sqlalchemy.exc.ProgrammingError):
        with db.begin() as c:
            _reopen_sql(c, _run(c, job, "final_render"))  # 금지 규칙도 그대로
