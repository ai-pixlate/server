"""LIB-02 카드 삭제 × A+ 결과 판 채택(adopt) 경합 — 최종 0021(e4ff157) 통합 검증(A 지시 12-03 ④).

삭제 뒤 결과 판이 되살아나지 않는지 본다. A+ 채택은 test_aplus_stage_exec 와 같이 분석 시도의 핸들러만 AplusResultHandler 로
바꿔 실제 실행 구조(register_handoff · adopt)로 돌린다(시험 한정 — 운영 활성화 아님). 카드 상태(done · 저장)는 시험에서 직접 만든다
(완료 카드에 늦은 실행이 남은 경우를 흉내 — 재렌더와 같은 위치).
- 삭제 먼저 → 늦은 채택: 인계가 삭제와 함께 지워져 채택할 것이 없다(NotFound) · 결과 판 0
- 삭제 먼저 → 늦은 등록: 실행 중단(stop_runs → cancel_run)으로 옛 권한의 등록 · 채택이 결과 판을 만들지 못한다
- 채택 먼저(커밋) → 삭제: 삭제가 그 결과 판 · 모듈 · 슬롯을 지운다
- 겹침: 채택이 작업 잠금을 쥐고 저장하는 사이 삭제가 들어옴 → 삭제는 잠금을 기다렸다가 커밋된 결과 판까지 지운다
"""
from __future__ import annotations

import threading
import time

import pytest

from app import execution
from app.execution import Envelope
from app.flows import aplus_stage, library_delete
from tests.exec_db import requires_db
from tests.test_aplus_stage import _plan, _report
from tests.test_aplus_stage_exec import _handoff, _results, _state, aplus_on_analyze  # noqa: F401 — 픽스처 재사용
from tests.test_exec_recovery import _q, dburl, env  # noqa: F401 — 픽스처 재사용

pytestmark = requires_db

PAYLOAD = lambda: {"plan": _report("plan", "completed", _plan()), "compress": None}  # noqa: E731


def _make_card(job):
    _q("UPDATE job SET status = 'done', user_facing_status = 'done', current_step = 'N6', is_saved = true, saved_at = now() "
       "WHERE id = :j", j=job)


def _delete(job, seller):
    from app import db as app_db

    db = app_db.SessionLocal()
    try:
        return library_delete.delete_card(db, job, seller)
    finally:
        db.close()


def _all_rows(job):
    return _q("SELECT (SELECT count(*) FROM aplus_result WHERE job_id = :j) AS r, "
              "(SELECT count(*) FROM aplus_module m JOIN aplus_result r ON r.id = m.result_id WHERE r.job_id = :j) AS m, "
              "(SELECT count(*) FROM aplus_text_slot t JOIN aplus_module m ON m.id = t.module_id "
              " JOIN aplus_result r ON r.id = m.result_id WHERE r.job_id = :j) AS s", j=job)[0]


def _job_row(job):
    return _q("SELECT status, current_step, content_removed_reason FROM job WHERE id = :j", j=job)[0]


def test_delete_then_late_adopt_does_not_resurrect(env, aplus_on_analyze):
    """인계가 등록된 뒤 채택 전에 삭제 → 삭제가 인계(task_handoff · payload)를 지우므로 늦은 채택은 인계를 찾지 못한다(NotFound —
    DB 변경 없음 · 취소 뒤와 같은 기존 동작)."""
    ids, att, lease, hid = _handoff(env, PAYLOAD())
    _make_card(ids["job"])
    assert _delete(ids["job"], ids["seller"]) is True
    with pytest.raises(execution.NotFound):
        execution.adopt(hid, lease)  # 늦게 도착한 채택
    assert _q("SELECT count(*) AS n FROM task_handoff WHERE id = :h", h=hid)[0]["n"] == 0
    assert _all_rows(ids["job"]) == {"r": 0, "m": 0, "s": 0}
    assert _job_row(ids["job"]) == {"status": "done", "current_step": "N6", "content_removed_reason": "deleted"}


def test_delete_then_late_register_is_refused(env, aplus_on_analyze):
    """워커가 삭제 뒤에야 결과를 등록 → 실행 중단(stop_runs → cancel_run)으로 옛 권한의 등록 · 채택이 결과 판을 만들지 못한다."""
    from tests.test_exec_recovery import _start

    ids, att = _start(env)
    env["q"].messages.clear()
    lease = execution.acquire(att, "aplus-test-worker")
    _make_card(ids["job"])
    assert _delete(ids["job"], ids["seller"]) is True
    try:
        hd = execution.register_handoff(lease, Envelope(outcome="done", target_count=1, input_fingerprint=lease.fingerprint,
                                                        payload=PAYLOAD()))
    except Exception as e:  # noqa: BLE001 — 옛 권한 거절(예외로 끝나는 경로) — 결과 판이 없는지만 본다
        print("register refused:", type(e).__name__)
        hd = None
    if hd is not None:
        print("register state:", hd["state"])
        out = execution.adopt(hd["id"], lease)
        assert out is None or out.status != "done"
        assert _state(hd["id"])["state"] != "adopted"
    assert _all_rows(ids["job"]) == {"r": 0, "m": 0, "s": 0}
    assert _job_row(ids["job"]) == {"status": "done", "current_step": "N6", "content_removed_reason": "deleted"}


def test_adopt_then_delete_removes_result(env, aplus_on_analyze):
    ids, att, lease, hid = _handoff(env, PAYLOAD())
    out = execution.adopt(hid, lease)
    assert out is not None and out.status == "done" and _results(ids["job"]) == 1
    rows = _all_rows(ids["job"])
    assert rows["m"] > 0 and rows["s"] > 0
    _make_card(ids["job"])
    assert _delete(ids["job"], ids["seller"]) is True
    assert _all_rows(ids["job"]) == {"r": 0, "m": 0, "s": 0}
    assert _job_row(ids["job"]) == {"status": "done", "current_step": "N6", "content_removed_reason": "deleted"}


def test_delete_waits_for_adopt_holding_job_lock(env, aplus_on_analyze, monkeypatch):
    ids, att, lease, hid = _handoff(env, PAYLOAD())
    _make_card(ids["job"])  # 완료 카드에 늦은 A+ 채택이 남은 상태
    saved, release = threading.Event(), threading.Event()
    real = aplus_stage.save_result

    def slow_save(*a, **k):
        rid = real(*a, **k)  # 작업 행 잠금(FOR UPDATE)을 쥔 채 저장
        saved.set()
        assert release.wait(30)
        return rid

    monkeypatch.setattr(aplus_stage, "save_result", slow_save)
    out_box, del_box = {}, {}
    t_adopt = threading.Thread(target=lambda: out_box.setdefault("out", execution.adopt(hid, lease)))
    t_adopt.start()
    assert saved.wait(30)
    t_del = threading.Thread(target=lambda: del_box.setdefault("ok", _delete(ids["job"], ids["seller"])))
    t_del.start()
    time.sleep(0.5)
    assert t_del.is_alive()  # 삭제는 작업 잠금을 기다린다
    release.set()
    t_adopt.join(30)
    t_del.join(30)
    assert not t_adopt.is_alive() and not t_del.is_alive()
    assert del_box["ok"] is True
    assert _all_rows(ids["job"]) == {"r": 0, "m": 0, "s": 0}  # 먼저 커밋된 결과 판까지 지웠다
    assert _job_row(ids["job"]) == {"status": "done", "current_step": "N6", "content_removed_reason": "deleted"}
    with pytest.raises(execution.NotFound):  # 같은 인계 재전달 — 인계가 삭제와 함께 지워져 되살릴 것이 없다
        execution.adopt(hid, lease)
    assert _results(ids["job"]) == 0
