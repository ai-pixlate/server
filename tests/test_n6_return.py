"""N6 최종 렌더 실패 → N5 검수 복귀 — 내부 처리(app.flows.review_return.return_to_review · PM 11-27 N-1 · N-2).

이 파일은 서비스 함수를 직접 부른다(공개 경로 JOB-07 N6 확장의 요청 · 응답 · 409 사유는 tests/test_n6_abort_route.py). 시험 사례 번호는
plans/2026-11-26_send/abort·N6·fixv2·R3·cancelReason-선행조건-재구분-20261128.md 2-2 의 T1~T11 이다(T12 는 test_final_input_error).
실제 PostgreSQL + 메모리 저장소 + 큐 대역(test_job_state_timers 와 같은 준비). 최종 렌더 실패는 실제 워커 경로(execute_final_render →
실패 봉투 → 채택 → 실패 후속)로 만든다 — 섹션 렌더 함수만 대역으로 바꿔 「그릴 수 없는 스타일」(STYLE_RESULT_INVALID · 자동 재시도 없음)을 낸다.
「인위 상태」 표시 시험은 정상 흐름에서 생기지 않는 상태(실패 작업에 권한을 쥔 렌더가 남음)를 SQL 로 만들어 복귀의 방어(실행 닫기)를 따로 본다.
"""
from __future__ import annotations

import json
import threading
import time

import pytest
import sqlalchemy.exc
from sqlalchemy import create_engine, text

from app import execution, recovery, typeset
from app.flows import downstream, review_return
from app.flows.review_return import ReturnRejected
from tests.exec_db import requires_db
from tests.test_job_state_timers import _age_state, _fresh, _q, _state, _to_n5, dburl, env  # noqa: F401 — fixture 재사용
from tests.test_n4_job_recovery import _session
from tests.test_text_check_connect import rule_on  # noqa: F401 — 검사 켠 설정(대역 공급 · 키)

pytestmark = requires_db

RENDER = "app.tasks.run_render"

# 하류 실행 다시 열기는 0018(job_async_task_guard 의 좁은 예외 — 신규 체계 · 대표 · downstream · 미취소 done → running)에 기댄다.
# 트리거 규칙 자체(직접 SQL 로도 거절되는 경우 · downgrade)는 tests/test_migration_0018.py.


# ---- 준비 --------------------------------------------------------------------------------------------------------
@pytest.fixture
def fail_render(monkeypatch):
    """최종 렌더의 섹션 렌더만 실패시키는 스위치(미리보기 렌더는 그대로). fail_render["on"] = True 동안 STYLE_RESULT_INVALID."""
    orig = downstream._render_section
    sw = {"on": False}

    def wrapped(m, *a, **kw):
        if sw["on"] and m.get("stage") != "preview":  # 최종 렌더 섹션 입력에는 stage 가 없다(미리보기는 'preview')
            raise typeset.StyleInputInvalid("시험 — 그릴 수 없는 스타일")
        return orig(m, *a, **kw)

    monkeypatch.setattr(downstream, "_render_section", wrapped)
    return sw


def _return(job, seller):
    db = _session()
    try:
        return review_return.return_to_review(db, job, seller)
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def _confirm(c, job):
    r = c.post(f"/v1/jobs/{job}/confirm", json={"acknowledgedWarnings": []})
    assert r.status_code == 200, r.text
    return r.json()


def _to_failed_n6(env, fail_render, ids=None):
    """N5 → 확정 → 최종 렌더 실패 → failed · N6 · failed. ids."""
    ids = ids or _to_n5(env)
    fail_render["on"] = True
    _confirm(ids["c"], ids["job"])
    env["q"].drain()
    fail_render["on"] = False
    assert _state(ids) == ("failed", "N6", "failed")
    return ids


def _runs(job, kind):
    return _q("SELECT id, status, cancelled_at, finished_at FROM job_async_task WHERE job_id = :j AND parent_task_id IS NULL "
              "AND run_kind = :k ORDER BY id", j=job, k=kind)


def _finals(job):
    return _q("SELECT id, parent_task_id, status, error_code, retry_count, max_retry, is_current, lease_epoch FROM job_async_task "
              "WHERE job_id = :j AND stage = 'final_render' ORDER BY id", j=job)


def _tasks(job):
    return _q("SELECT id, parent_task_id, stage, unit_id, status, is_current, retry_count, lease_epoch, error_code "
              "FROM job_async_task WHERE job_id = :j ORDER BY id", j=job)


def _snap(job):
    """쓰기 없음 확인용 — 작업 행 · 모든 실행/시도 · 인계 · 산출물."""
    return {
        "job": _q("SELECT status, current_step, user_facing_status, state_entered_at, last_activity_at FROM job WHERE id = :j", j=job),
        "tasks": _tasks(job),
        "handoffs": _q("SELECT id, state, reject_reason FROM task_handoff WHERE job_id = :j ORDER BY id", j=job),
        "deliverables": _q("SELECT id, image_url FROM deliverable WHERE job_id = :j ORDER BY id", j=job),
        "sections": _q("SELECT id, bucket, render_image_key, revision FROM section WHERE job_id = :j ORDER BY id", j=job),
    }


def _blocks_db(job):
    return _q("SELECT tb.id, tb.trans_1, tb.layout_adjust, tb.revision, tb.is_excluded FROM text_block tb JOIN section s ON s.id = tb.section_id "
              "WHERE s.job_id = :j ORDER BY tb.id", j=job)


def _sections(job):
    return _q("SELECT id, bucket, excluded_stage, exclusion_reason FROM section WHERE job_id = :j ORDER BY id", j=job)


def _renders(env):
    return [m for m in env["q"].messages if m[0] == RENDER]


# ---- 복귀 도중 실패 → 전체 롤백 -------------------------------------------------------------------------------------
def test_failure_midway_with_checks_on_rolls_back_check_registration(env, fail_render, monkeypatch, rule_on):
    """검사 켠 설정: 복귀가 첫 섹션에서 새 검사 시도를 등록한 뒤(입력 키가 바뀜) 다음 섹션 등록에서 예상 밖 예외 →
    검사 시도 · 최종 렌더 실행 취소 · 하류 실행 재개가 모두 롤백. 원인을 없애면 같은 작업이 복귀하며 그 검사를 다시 등록한다.
    (저장소의 검사 요청 객체는 트랜잭션 밖이라 고아로 남을 수 있다 — 기존 N5 복원과 같은 방식, 보고서 남은 위험)"""
    import re

    from app.flows import text_check

    ids = _to_failed_n6(env, fail_render)
    c, job = ids["c"], ids["job"]
    first = _q("SELECT id FROM section WHERE job_id = :j AND bucket = 'include' ORDER BY section_order, id LIMIT 1", j=job)[0]["id"]
    blocks = [x for x in c.get(f"/v1/jobs/{job}/blocks").json() if x["sectionId"] == first and x["check"] is not None]
    assert blocks and all(x["check"]["state"] == "settled" for x in blocks)
    word = None
    for x in blocks:  # 첫 섹션 검사 대상 블록 원문의 단어를 강제 용어로 넣어 그 블록의 현재 입력 키를 바꾼다(test_confirm_check_integration 과 같은 방법)
        m = re.search(r"[A-Za-z가-힣]{5,}", _q("SELECT source_ko FROM text_block WHERE id = :b", b=x["id"])[0]["source_ko"] or "")
        if m:
            word, target = m.group(0), x["id"]
            break
    assert word
    _q("INSERT INTO glossary (term_ko, term_target, target_lang, internal_category, enforcement, external_id, term_kind, version) "
       "VALUES (:k, 'ZZTARGET', 'en', 'common', 'enforced', 'GL-C996', 'certification', 1) RETURNING id", k=word)
    assert [x for x in c.get(f"/v1/jobs/{job}/blocks").json() if x["id"] == target][0]["check"]["state"] == "outdated"
    checks0 = _q("SELECT count(*) AS n FROM job_async_task WHERE job_id = :j AND stage = 'text_check'", j=job)[0]["n"]
    calls = {"n": 0, "first": None}
    orig = text_check.ensure_for_job

    def boom_second(*a, **kw):
        calls["n"] += 1
        if calls["n"] >= 2:
            raise RuntimeError("시험 — 두 번째 섹션 검사 등록 중 예상 밖 오류")
        calls["first"] = orig(*a, **kw)
        return calls["first"]

    monkeypatch.setattr(text_check, "ensure_for_job", boom_second)
    before = _snap(job)
    env["q"].messages = []
    with pytest.raises(RuntimeError):
        _return(job, ids["seller"])
    assert calls["first"]  # 첫 섹션에서 새 검사 시도가 만들어졌었다(그리고 롤백됐다)
    assert _snap(job) == before and env["q"].messages == []
    assert _q("SELECT count(*) AS n FROM job_async_task WHERE job_id = :j AND stage = 'text_check'", j=job)[0]["n"] == checks0
    assert [r["status"] for r in _runs(job, "downstream")] == ["done"] and [r["status"] for r in _runs(job, "final_render")] == ["running"]
    monkeypatch.setattr(text_check, "ensure_for_job", orig)
    ret = _return(job, ids["seller"])
    assert _q("SELECT count(*) AS n FROM job_async_task WHERE job_id = :j AND stage = 'text_check'", j=job)[0]["n"] == checks0 + 1
    assert any(t in ret["createdTaskIds"] for t in [r["id"] for r in _q(
        "SELECT id FROM job_async_task WHERE job_id = :j AND stage = 'text_check' AND is_current AND status = 'pending'", j=job)])


@pytest.mark.parametrize("where", ["preview", "check", "state"])
def test_failure_midway_rolls_back_cancel_reopen_and_attempts(env, fail_render, monkeypatch, where):
    """미리보기 확보 · 검사 등록(검사 꺼진 설정 — 호출 지점만) · 상태 전이 단계에서 예상 밖 예외 → 최종 렌더 실행 취소 · 하류 실행 재개 ·
    새 시도 생성이 모두 롤백(쓰기 0). 검사 켠 설정의 검사 시도 롤백은 test_failure_midway_with_checks_on_rolls_back_check_registration."""
    from app.flows import text_check

    ids = _to_n5(env)
    c, job = ids["c"], ids["job"]
    first = _q("SELECT id FROM section WHERE job_id = :j AND bucket = 'include' ORDER BY section_order, id LIMIT 1", j=job)[0]["id"]
    b = [x for x in c.get(f"/v1/jobs/{job}/blocks").json() if x["trans1"] and x["sectionId"] == first][0]
    # 첫 섹션 재렌더를 끝내기 전에 확정 → 그 미리보기가 취소된다 → 복귀가 첫 섹션에서 새 시도를 만든 뒤(그 생성도 롤백 대상) 다음 단계에서 실패
    assert c.patch(f"/v1/jobs/{job}/blocks/{b['id']}", json={"trans1": "Edit before confirm", "revision": b["revision"]}).json()["rerenderTaskId"]
    _to_failed_n6(env, fail_render, ids)
    calls = {"n": 0}

    def boom_after_first(orig):
        def f(*a, **kw):
            calls["n"] += 1
            if calls["n"] >= 2:
                raise RuntimeError("시험 — 복귀 도중 예상 밖 오류")
            return orig(*a, **kw)
        return f

    if where == "preview":
        monkeypatch.setattr(downstream, "ensure_preview_for_restore", boom_after_first(downstream.ensure_preview_for_restore))
    elif where == "check":
        monkeypatch.setattr(text_check, "ensure_for_job", boom_after_first(text_check.ensure_for_job))
    else:
        def boom(*a, **kw):
            raise RuntimeError("시험 — 상태 전이 오류")
        monkeypatch.setattr(review_return, "set_job_state", boom)
    before = _snap(job)
    env["q"].messages = []
    with pytest.raises(RuntimeError):
        _return(job, ids["seller"])
    assert _snap(job) == before and env["q"].messages == []
    assert [r["status"] for r in _runs(job, "downstream")] == ["done"]
    assert [r["status"] for r in _runs(job, "final_render")] == ["running"]
    monkeypatch.undo()
    assert _return(job, ids["seller"])["status"] == "review"  # 원인이 없으면 같은 작업은 정상 복귀


# ---- T1 · T11: 실패 → 복귀 ----------------------------------------------------------------------------------------
def test_t1_failed_n6_returns_to_review_n5_and_reopens_same_downstream_run(env, fail_render):
    ids = _to_failed_n6(env, fail_render)
    c, job = ids["c"], ids["job"]
    ds = _runs(job, "downstream")
    assert [r["status"] for r in ds] == ["done"]  # 확정이 닫은 하류 실행
    fr = _runs(job, "final_render")
    assert [r["status"] for r in fr] == ["running"]  # 한도가 남은 실패 — 실행은 running(JOB-06 · FIN-01 용)
    _age_state(job, 600)
    r = _return(job, ids["seller"])
    assert (r["status"], r["currentStep"]) == ("review", "N5")
    assert _state(ids) == ("review", "N5", "reviewing")
    # 같은 하류 실행을 다시 열었다(새 하류 실행 없음) · 최종 렌더 실행은 취소
    assert [(x["id"], x["status"], x["finished_at"]) for x in _runs(job, "downstream")] == [(ds[0]["id"], "running", None)]
    assert [x["status"] for x in _runs(job, "final_render")] == ["cancelled"] and r["cancelledFinalRunId"] == fr[0]["id"]
    # T11: 상태 기산점이 새로 잡힌다(24시간 자동 취소 · 30분 상한). N5 는 30분 상한 대상이 아니다
    assert _fresh(job) is True
    assert _q("SELECT now() - last_activity_at < interval '1 minute' AS f FROM job WHERE id = :j", j=job)[0]["f"] is True
    _age_state(job, 1801)
    assert recovery.sweep()["timed_out"] == 0 and _state(ids) == ("review", "N5", "reviewing")
    # JOB-05 는 다시 하류 실행(N5) 기준 — 최종 렌더 실패 항목이 보이지 않는다
    t = c.get(f"/v1/jobs/{job}/tasks").json()
    assert (t["jobStatus"], t["userFacingStatus"]) == ("review", "reviewing")
    assert not [i for i in t["items"] if i["taskType"] == "render" and i["errorCode"] == "STYLE_RESULT_INVALID"]
    # 확정 시점 미리보기가 그대로 연결된다
    secs = [s for s in c.get(f"/v1/jobs/{job}/preview").json()["sections"] if s["bucket"] == "include"]
    assert secs and all(s["renderedUrl"] and s["render"]["result"] and s["render"]["isCurrent"] for s in secs)


def test_return_rejects_other_seller_404_without_writes(env, fail_render):
    ids = _to_failed_n6(env, fail_render)
    before = _snap(ids["job"])
    with pytest.raises(ReturnRejected) as e:
        _return(ids["job"], ids["seller"] + 999999)
    assert (e.value.status, e.value.code) == (404, "JOB_NOT_FOUND")
    assert _snap(ids["job"]) == before


# ---- T2 · T3: 받지 않는 상태 --------------------------------------------------------------------------------------
def test_t2_rendering_in_progress_is_rejected_without_writes_and_render_continues(env):
    ids = _to_n5(env)
    c, job = ids["c"], ids["job"]
    _confirm(c, job)
    assert _state(ids) == ("processing", "N6", "rendering") and _renders(env)
    before = _snap(job)
    with pytest.raises(ReturnRejected) as e:
        _return(job, ids["seller"])
    assert (e.value.status, e.value.code) == (409, "INVALID_STATE")  # N-2
    assert _snap(job) == before
    env["q"].drain()  # 렌더는 그대로 진행
    assert _state(ids) == ("review", "N6", "awaiting_save")


@pytest.mark.parametrize("where", ["awaiting_save", "done", "cancelled", "n5", "failed_n4"])
def test_t3_other_states_rejected_without_writes(env, where):
    if where == "failed_n4":  # N4 오류(시간 초과 — failed 이지만 N6 이 아니다)
        from tests.test_n4_job_recovery import _stage_timeout

        ids = _stage_timeout(env, {"app.tasks.run_inpaint"})
        assert _state(ids) == ("failed", "N4", "failed")
    else:
        ids = _to_n5(env)
    c, job = ids["c"], ids["job"]
    if where not in ("n5", "failed_n4"):
        _confirm(c, job)
        env["q"].drain()
        assert _state(ids) == ("review", "N6", "awaiting_save")
    if where == "done":
        assert c.post(f"/v1/jobs/{job}/save").status_code == 200
    if where == "cancelled":
        assert c.delete(f"/v1/jobs/{job}").status_code == 200
    before = _snap(job)
    with pytest.raises(ReturnRejected) as e:
        _return(job, ids["seller"])
    assert (e.value.status, e.value.code) == (409, "INVALID_STATE")
    assert _snap(job) == before


# ---- T4: 편집값 보존 ----------------------------------------------------------------------------------------------
def test_t4_edits_trans_layout_revision_and_section_exclusion_preserved(env, fail_render):
    ids = _to_n5(env)
    c, job = ids["c"], ids["job"]
    secs = [s for s in _sections(job) if s["bucket"] == "include"]
    assert len(secs) >= 2
    blocks = [b for b in c.get(f"/v1/jobs/{job}/blocks").json() if b["trans1"] and b["sectionId"] == secs[0]["id"]]
    assert len(blocks) >= 2
    b1, b2 = blocks[0], blocks[1]
    assert c.patch(f"/v1/jobs/{job}/blocks/{b1['id']}", json={"trans1": "Edited before confirm", "revision": b1["revision"]}).status_code == 200
    box = {k: b2["bbox"][k] for k in ("x", "y", "w", "h")}
    r = c.patch(f"/v1/jobs/{job}/blocks/{b2['id']}", json={"trans1": b2["trans1"], "revision": b2["revision"],
                                                           "layoutAdjust": {"box": box, "fontScale": 0.9}})
    assert r.status_code == 200, r.text
    assert c.patch(f"/v1/jobs/{job}/sections/{secs[1]['id']}", json={"action": "exclude"}).status_code == 200
    env["q"].drain()
    api_before = {b["id"]: (b["trans1"], b["layoutAdjust"], b["revision"]) for b in c.get(f"/v1/jobs/{job}/blocks").json()}
    db_before, sec_before = _blocks_db(job), _sections(job)
    _to_failed_n6(env, fail_render, ids)
    _return(job, ids["seller"])
    assert _blocks_db(job) == db_before and _sections(job) == sec_before
    api_after = {b["id"]: (b["trans1"], b["layoutAdjust"], b["revision"]) for b in c.get(f"/v1/jobs/{job}/blocks").json()}
    assert api_after == api_before
    assert api_after[b1["id"]][0] == "Edited before confirm" and api_after[b2["id"]][1]["fontScale"] == 0.9
    assert [s["bucket"] for s in _sections(job) if s["id"] == secs[1]["id"]] == ["exclude"]


# ---- T5: 옛 최종 렌더 실행 닫힘 · 늦은 결과 거절 ------------------------------------------------------------------
def _reraise(fired):
    """워커 경로 안(대역 훅)에서 난 예외는 워커의 예외 처리에 삼켜진다 — 시험이 따로 다시 올린다."""
    if "error" in fired:
        raise fired["error"]


def test_t5_timeout_then_return_then_late_success_not_adopted(env, monkeypatch):
    """실제 흐름: 렌더가 권한을 쥔 채 그리는 도중 30분 상한 → failed · N6 → 복귀 → 렌더가 성공 결과를 제출 → 채택 안 됨."""
    ids = _to_n5(env)
    c, job = ids["c"], ids["job"]
    keys_before = _q("SELECT id, render_image_key FROM section WHERE job_id = :j ORDER BY id", j=job)
    _confirm(c, job)
    orig = downstream._render_section
    fired: dict = {}

    def render_then_timeout_and_return(m, *a, **kw):
        out = orig(m, *a, **kw)
        if m.get("stage") != "preview" and not fired:
            _age_state(job, 1801)
            fired["sweep"] = recovery.sweep()
            try:
                fired["return"] = _return(job, ids["seller"])
            except Exception as e:  # noqa: BLE001
                fired["error"] = e
            fired["state"] = _state(ids)
        return out

    monkeypatch.setattr(downstream, "_render_section", render_then_timeout_and_return)
    env["q"].drain()
    _reraise(fired)
    assert fired["sweep"]["timed_out"] == 1 and fired["state"] == ("review", "N5", "reviewing")
    assert _state(ids) == ("review", "N5", "reviewing")
    assert [r["status"] for r in _runs(job, "final_render")] == ["cancelled"]
    assert [(a["status"], a["error_code"]) for a in _finals(job)] == [("failed", "PROCESSING_TIMEOUT")]
    assert _q("SELECT count(*) AS n FROM task_handoff h JOIN job_async_task a ON a.id = h.task_id WHERE a.job_id = :j "
              "AND a.stage = 'final_render' AND h.state = 'adopted'", j=job)[0]["n"] == 0
    assert _q("SELECT count(*) AS n FROM deliverable WHERE job_id = :j", j=job)[0]["n"] == 0
    assert _q("SELECT id, render_image_key FROM section WHERE job_id = :j ORDER BY id", j=job) == keys_before


def _hold_render_during(monkeypatch, job, at):
    """최종 렌더 워커 경로의 `at` 지점에서 한 번 콜백을 부른다. at = render(섹션을 그린 직후 · 제출 전) | register(인계 등록 커밋 직후)."""
    fired: dict = {}

    def call(cb):
        try:
            fired["cb"] = cb()
        except Exception as e:  # noqa: BLE001 — 워커 예외 처리에 삼켜지지 않게 담아 둔다(_reraise)
            fired["error"] = e

    def install(cb):
        if at == "render":
            orig = downstream._render_section

            def hook(m, *a, **kw):
                out = orig(m, *a, **kw)
                if m.get("stage") != "preview" and not fired:
                    call(cb)
                return out

            monkeypatch.setattr(downstream, "_render_section", hook)
        else:
            orig = execution.register_handoff

            def hook(*a, **kw):
                h = orig(*a, **kw)
                if h.get("job_id") == job and not fired:
                    fired["handoff"] = h
                    call(cb)
                return h

            monkeypatch.setattr(execution, "register_handoff", hook)

    return fired, install


@pytest.mark.parametrize("at", ["render", "register"])
def test_t5_return_cancels_open_final_run_epoch_grants_handoff_artifacts(env, monkeypatch, at):
    """인위 상태(방어): 실패 작업에 권한을 쥔 렌더가 남아 있다 → 복귀가 같은 잠금 아래 실행을 닫는다.
    render: 시도 cancelled · 권한 세대 +1 · 열린 권한 닫힘(cancelled) → 제출은 권한 상실로 등록되지 않음.
    register: 등록된 미채택 인계 rejected(cancelled) · 산출물 unadopted → 이어지는 고정 · 채택이 거절된다."""
    ids = _to_n5(env)
    c, job = ids["c"], ids["job"]
    _confirm(c, job)
    att = _finals(job)[0]
    fired, install = _hold_render_during(monkeypatch, job, at)

    def flip_and_return():
        row = _q("SELECT status, lease_epoch FROM job_async_task WHERE id = :t", t=att["id"])[0]
        grants = _q("SELECT count(*) AS n FROM task_lease_grant WHERE task_id = :t AND closed_at IS NULL", t=att["id"])[0]["n"]
        _q("UPDATE job SET status = 'failed', user_facing_status = 'failed' WHERE id = :j RETURNING id", j=job)  # 인위 상태
        return {"before": row, "open_grants": grants, "ret": _return(job, ids["seller"])}

    install(flip_and_return)
    env["q"].drain()
    _reraise(fired)
    cb = fired["cb"]
    assert cb["ret"]["cancelledFinalRunId"] == att["parent_task_id"]
    after = _q("SELECT status, lease_epoch FROM job_async_task WHERE id = :t", t=att["id"])[0]
    if at == "render":
        # 신뢰된 EC2 워커(acquire 에 원격 주체 없음)는 발급 기록(task_lease_grant)을 남기지 않는다 — 원격 워커만 기록. 그래서 여기서는 0
        assert cb["before"]["status"] == "running" and cb["open_grants"] == 0
        assert after == {"status": "cancelled", "lease_epoch": cb["before"]["lease_epoch"] + 1}
        assert cb["ret"]["cancelledAttempts"] == 1
    assert _q("SELECT count(*) AS n FROM task_lease_grant WHERE task_id = :t AND closed_at IS NULL", t=att["id"])[0]["n"] == 0
    hs = _q("SELECT state, reject_reason FROM task_handoff WHERE task_id = :t", t=att["id"])
    if at == "render":
        assert hs == []  # 권한 상실 — 인계를 기록하지 않는다
    else:
        assert hs == [{"state": "rejected", "reject_reason": "cancelled"}]
        h = fired["handoff"]
        assert _q("SELECT state FROM task_artifact WHERE handoff_id = :h", h=h["id"]) and all(
            r["state"] == "unadopted" for r in _q("SELECT state FROM task_artifact WHERE handoff_id = :h", h=h["id"]))
    assert _q("SELECT count(*) AS n FROM deliverable WHERE job_id = :j", j=job)[0]["n"] == 0
    assert _state(ids) == ("review", "N5", "reviewing")
    assert [r["status"] for r in _runs(job, "final_render")] == ["cancelled"]


def test_t5_remote_grant_closed_by_return_and_late_remote_report_rejected(env):
    """인위 상태(방어): 원격 주체로 권한을 얻은 최종 렌더 시도(발급 기록 있음)가 남은 실패 작업 → 복귀가 발급 기록을 닫고(cancelled)
    세대를 올린다 → 그 원격 워커가 늦게 보고(등록)해도 cancelled 로 거절 · 채택 대기에 오르지 않는다."""
    from app.flows.common import failed_envelope

    ids = _to_n5(env)
    c, job = ids["c"], ids["job"]
    _confirm(c, job)
    env["q"].messages = []
    att = _finals(job)[0]
    lease = execution.acquire(att["id"], "gpu-remote-1", remote_worker_id="gpu-remote-1")
    assert lease is not None
    assert _q("SELECT count(*) AS n FROM task_lease_grant WHERE task_id = :t AND closed_at IS NULL", t=att["id"])[0]["n"] == 1
    _q("UPDATE job SET status = 'failed', user_facing_status = 'failed' WHERE id = :j RETURNING id", j=job)  # 인위 상태
    ret = _return(job, ids["seller"])
    assert ret["cancelledAttempts"] == 1
    assert _q("SELECT close_reason FROM task_lease_grant WHERE task_id = :t", t=att["id"]) == [{"close_reason": "cancelled"}]
    assert _q("SELECT status, lease_epoch FROM job_async_task WHERE id = :t", t=att["id"])[0] == {
        "status": "cancelled", "lease_epoch": lease.epoch + 1}
    h = execution.register_handoff(lease, failed_envelope(lease, "X", "late", False), remote_worker_id="gpu-remote-1")
    assert (h["state"], h["reject_reason"], h["late"]) == ("rejected", "cancelled", True)
    assert [m for m in env["q"].messages if m[0] == execution.ADOPT_TASK] == []  # 채택 메시지 없음
    assert _state(ids) == ("review", "N5", "reviewing")


# ---- T6 · T7 · T10: 재확정 = 새 실행 · 횟수 새로 셈 -----------------------------------------------------------------
def _exhaust(env, ids, fail_render):
    """failed · N6 에서 JOB-06 [다시 시도]를 한도까지 → 실행 failed(누적 한도 소진)."""
    c, job = ids["c"], ids["job"]
    fail_render["on"] = True
    for _ in range(_finals(job)[0]["max_retry"]):
        cur = [a for a in _finals(job) if a["is_current"]][0]
        assert c.post(f"/v1/jobs/{job}/tasks/{cur['id']}/retry").status_code == 200
        env["q"].drain()
    fail_render["on"] = False
    assert [r["status"] for r in _runs(job, "final_render")] == ["failed"]
    assert _state(ids) == ("failed", "N6", "failed")


def test_t6_exhausted_then_return_then_reconfirm_new_run_counts_from_zero(env, fail_render):
    ids = _to_failed_n6(env, fail_render)
    c, job = ids["c"], ids["job"]
    _exhaust(env, ids, fail_render)
    r = c.post(f"/v1/jobs/{job}/render")
    assert r.status_code == 409 and r.json()["error"]["code"] == "RETRY_NOT_ALLOWED"  # FIN-01 은 지금처럼 막힌다
    old = _finals(job)
    ret = _return(job, ids["seller"])
    assert ret["cancelledFinalRunId"] is None  # 이미 failed 로 닫힌 실행 — 그대로(기록 보존)
    assert [x["status"] for x in _runs(job, "final_render")] == ["failed"] and _finals(job) == old
    # 재확정 — 이전 코드에서는 「최신 실행 failed → RetryNotAllowed」 가 확정 라우터에서 처리되지 않아 500
    fail_render["on"] = True
    _confirm(c, job)
    assert _state(ids) == ("processing", "N6", "rendering")
    runs = _runs(job, "final_render")
    assert [x["status"] for x in runs] == ["failed", "running"]
    new = [a for a in _finals(job) if a["parent_task_id"] == runs[1]["id"]]
    assert [(a["retry_count"], a["max_retry"], a["is_current"]) for a in new] == [(0, 2, True)]
    env["q"].drain()
    item = [i for i in c.get(f"/v1/jobs/{job}/tasks").json()["items"] if i["taskType"] == "render"][0]
    assert item["taskId"] == new[0]["id"] and item["retryable"] is True and item["retryCount"] == 0  # 새 실행 기준으로 다시 셀 수 있다
    assert [a for a in _finals(job) if a["parent_task_id"] != runs[1]["id"]] == old  # 옛 시도는 그대로(되살아나지 않음)
    fail_render["on"] = False
    assert c.post(f"/v1/jobs/{job}/tasks/{item['taskId']}/retry").status_code == 200
    env["q"].drain()
    assert _state(ids) == ("review", "N6", "awaiting_save")
    assert c.post(f"/v1/jobs/{job}/save").status_code == 200


def test_t6_timeout_exhausted_run_still_running_is_cancelled_by_return(env):
    """시간 초과로 한도를 다 쓴 실행은 running 으로 남는다(지금 규칙) — 복귀가 그 실행을 닫고 재확정은 새 실행."""
    ids = _to_n5(env)
    c, job = ids["c"], ids["job"]
    _confirm(c, job)
    env["q"].messages = []
    for _ in range(_finals(job)[0]["max_retry"]):
        _age_state(job, 1801)
        assert recovery.sweep()["timed_out"] == 1
        assert c.post(f"/v1/jobs/{job}/render").status_code == 202
        env["q"].messages = []
    _age_state(job, 1801)
    assert recovery.sweep()["timed_out"] == 1
    run = _runs(job, "final_render")[0]
    assert run["status"] == "running" and _finals(job)[-1]["retry_count"] == _finals(job)[-1]["max_retry"]
    ret = _return(job, ids["seller"])
    assert ret["cancelledFinalRunId"] == run["id"] and ret["cancelledAttempts"] == 0  # 시도는 이미 닫힘(시간 초과)
    assert [x["status"] for x in _runs(job, "final_render")] == ["cancelled"]
    _confirm(c, job)
    env["q"].drain()
    assert _state(ids) == ("review", "N6", "awaiting_save")
    assert [x["status"] for x in _runs(job, "final_render")] == ["cancelled", "done"]


def test_t7_repeated_return_and_reconfirm_one_run_one_attempt_each(env, fail_render):
    ids = _to_n5(env)
    c, job = ids["c"], ids["job"]
    ds_id = _runs(job, "downstream")[0]["id"]
    previews = None
    for n in range(3):
        _to_failed_n6(env, fail_render, ids)
        _return(job, ids["seller"])
        env["q"].drain()
        assert _state(ids) == ("review", "N5", "reviewing")
        runs = _runs(job, "final_render")
        assert len(runs) == n + 1 and all(r["status"] == "cancelled" for r in runs)
        assert all(len([a for a in _finals(job) if a["parent_task_id"] == r["id"]]) == 1 for r in runs)  # 각 재확정 1실행 1시도
        assert [r["id"] for r in _runs(job, "downstream")] == [ds_id]  # 하류 실행은 하나(다시 열기)
        pv = _q("SELECT count(*) AS n FROM job_async_task WHERE job_id = :j AND stage = 'preview'", j=job)[0]["n"]
        assert previews is None or pv == previews  # 입력이 같으면 미리보기를 새로 만들지 않는다(재사용)
        previews = pv
    _confirm(c, job)
    env["q"].drain()
    assert _state(ids) == ("review", "N6", "awaiting_save")
    assert [r["status"] for r in _runs(job, "final_render")] == ["cancelled"] * 3 + ["done"]


def test_t10_reconfirm_rejections_are_contract_errors_not_500(env, fail_render):
    ids = _to_failed_n6(env, fail_render)
    c, job = ids["c"], ids["job"]
    # 복귀 전 확정(N6 실패) — 409
    r = c.post(f"/v1/jobs/{job}/confirm", json={"acknowledgedWarnings": []})
    assert r.status_code == 409 and r.json()["error"]["code"] == "INVALID_STATE"
    _return(job, ids["seller"])
    _confirm(c, job)
    # 재확정 뒤 최종 렌더 중 다시 확정 — 409(기존 코드)
    r = c.post(f"/v1/jobs/{job}/confirm", json={"acknowledgedWarnings": []})
    assert r.status_code == 409 and r.json()["error"]["code"] == "INVALID_STATE"
    env["q"].drain()


def test_t10_defensive_open_final_run_in_n5_is_409(env, fail_render):
    """인위 상태(방어): N5 인데 열린 최종 렌더 실행이 남아 있으면 확정은 409 INVALID_STATE(새 실행 · 시도 없음, 500 아님)."""
    ids = _to_failed_n6(env, fail_render)
    c, job = ids["c"], ids["job"]
    _return(job, ids["seller"])
    run = _runs(job, "final_render")[0]
    # 복귀가 닫은 실행은 되살릴 수 없다(트리거: cancelled 불변 — 0018 도 그대로) → 열린 실행은 새 대표 행으로 만든다(인위 상태)
    with pytest.raises(sqlalchemy.exc.ProgrammingError, match="cancelled 상태는 바꿀 수 없다"):
        _q("UPDATE job_async_task SET status = 'running', cancelled_at = NULL WHERE id = :r RETURNING id", r=run["id"])
    db = _session()
    try:
        execution.lock_job(db, job)
        execution.create_run(db, job, "final_render", {"job_id": job, "section_ids": []})
        db.commit()
    finally:
        db.close()
    before = _finals(job)
    r = c.post(f"/v1/jobs/{job}/confirm", json={"acknowledgedWarnings": []})
    assert r.status_code == 409 and r.json()["error"]["code"] == "INVALID_STATE"
    assert _finals(job) == before and _state(ids) == ("review", "N5", "reviewing")


def test_n1_confirm_creates_new_run_even_if_latest_final_run_exhausted_artificial_n5(env, fail_render):
    """인위 상태(복귀 막힘과 무관하게 N-1 분기만): 한도 소진(실행 failed) 뒤 작업 행만 SQL 로 N5 로 돌리고 확정 →
    새 최종 렌더 실행 · 첫 시도(횟수 0). 이전 코드: start_final_render 의 RetryNotAllowed 가 확정 라우터에서 처리되지 않아 500."""
    ids = _to_failed_n6(env, fail_render)
    c, job = ids["c"], ids["job"]
    _exhaust(env, ids, fail_render)
    old = _finals(job)
    _q("UPDATE job SET status = 'review', current_step = 'N5', user_facing_status = 'reviewing' WHERE id = :j RETURNING id", j=job)
    _confirm(c, job)
    runs = _runs(job, "final_render")
    assert [x["status"] for x in runs] == ["failed", "running"]
    new = [a for a in _finals(job) if a["parent_task_id"] == runs[1]["id"]]
    assert [(a["retry_count"], a["is_current"], a["status"]) for a in new] == [(0, True, "pending")]
    assert [a for a in _finals(job) if a["parent_task_id"] == runs[0]["id"]] == old  # 옛 시도 · 횟수 그대로
    env["q"].drain()
    assert _state(ids) == ("review", "N6", "awaiting_save")


# ---- T8: 복귀 뒤 미리보기 · 검사 확보 ------------------------------------------------------------------------------
def test_t8_preview_cancelled_by_confirm_is_secured_again_after_return(env, fail_render):
    ids = _to_n5(env)
    c, job = ids["c"], ids["job"]
    b = [x for x in c.get(f"/v1/jobs/{job}/blocks").json() if x["trans1"]][0]
    r = c.patch(f"/v1/jobs/{job}/blocks/{b['id']}", json={"trans1": "Edited then confirmed at once", "revision": b["revision"]})
    pv_id = r.json()["rerenderTaskId"]
    assert pv_id
    fail_render["on"] = True
    _confirm(c, job)  # 재렌더가 끝나기 전에 확정 — 확정이 그 미리보기 시도를 취소한다
    assert _q("SELECT status FROM job_async_task WHERE id = :t", t=pv_id)[0]["status"] == "cancelled"
    env["q"].drain()
    fail_render["on"] = False
    assert _state(ids) == ("failed", "N6", "failed")
    env["q"].messages = []
    ret = _return(job, ids["seller"])
    cur = _q("SELECT id, status, supersedes_task_id, retry_count, retry_origin FROM job_async_task WHERE job_id = :j AND stage = 'preview' "
             "AND unit_id = :s AND is_current", j=job, s=b["sectionId"])[0]
    old = _q("SELECT retry_count FROM job_async_task WHERE id = :t", t=pv_id)[0]
    assert cur["supersedes_task_id"] == pv_id and cur["status"] == "pending" and cur["id"] in ret["createdTaskIds"]
    assert cur["retry_count"] == old["retry_count"] and cur["retry_origin"] == "user"  # 입력 기준 재렌더 — 한도를 쓰지 않음
    assert [m[1][0] for m in env["q"].messages if m[0] == "app.tasks.run_preview"] == [cur["id"]]
    # 다른 섹션(유효한 완료 시도)은 재사용 — 새 시도 없음
    assert len(ret["createdTaskIds"]) == 1
    env["q"].drain()
    sec = [s for s in c.get(f"/v1/jobs/{job}/preview").json()["sections"] if s["id"] == b["sectionId"]][0]
    assert sec["render"]["isCurrent"] is True and sec["render"]["result"]["taskId"] == cur["id"]


def test_t8_edit_after_return_rerenders_and_checks_then_reconfirm_not_stuck(env, fail_render, rule_on):
    """검사 켠 설정: 복귀 뒤 번역문 수정 → 재렌더 · 검사 등록이 다시 열린 하류 실행에 붙는다 → 재확정이 check_not_settled 에 갇히지 않는다."""
    ids = _to_failed_n6(env, fail_render)
    c, job = ids["c"], ids["job"]
    _return(job, ids["seller"])
    env["q"].drain()
    b = [x for x in c.get(f"/v1/jobs/{job}/blocks").json() if x["trans1"] and x["check"] is not None][0]
    checks0 = _q("SELECT count(*) AS n FROM job_async_task WHERE job_id = :j AND stage = 'text_check'", j=job)[0]["n"]
    r = c.patch(f"/v1/jobs/{job}/blocks/{b['id']}", json={"trans1": "Edited after return", "revision": b["revision"]})
    assert r.status_code == 200 and r.json()["rerenderTaskId"]  # 닫힌 실행이면 None 이었다
    assert _q("SELECT count(*) AS n FROM job_async_task WHERE job_id = :j AND stage = 'text_check'", j=job)[0]["n"] == checks0 + 1
    env["q"].drain()
    blk = [x for x in c.get(f"/v1/jobs/{job}/blocks").json() if x["id"] == b["id"]][0]
    assert blk["check"]["state"] == "settled"
    _confirm(c, job)
    env["q"].drain()
    assert _state(ids) == ("review", "N6", "awaiting_save")


# ---- T9: 복귀와 최종 채택의 경합(두 DB 세션 · 실제 행 잠금) ----------------------------------------------------------
def _wait_lock_waiters(dburl, job, n=1, timeout=10.0):
    """그 작업 행(job · id = job)의 행 잠금을 기다리는 세션이 n 개 이상이 될 때까지. 행 잠금 대기자는 그 행의 tuple 잠금(획득)을 쥔 채
    잠금 보유 트랜잭션의 transactionid 잠금(미획득)을 기다린다 — pg_locks 에서 relation = job · page/tuple = 그 행의 ctid 로 좁힌다."""
    sql = text(
        "WITH r AS (SELECT (ctid::text::point)[0]::int AS pg, (ctid::text::point)[1]::int AS tp FROM job WHERE id = :j) "
        "SELECT count(DISTINCT t.pid) FROM pg_locks t JOIN r ON t.page = r.pg AND t.tuple = r.tp "
        "JOIN pg_locks w ON w.pid = t.pid AND w.locktype = 'transactionid' AND NOT w.granted "
        "WHERE t.locktype = 'tuple' AND t.granted AND t.relation = 'job'::regclass "
        "AND t.database = (SELECT oid FROM pg_database WHERE datname = current_database())")
    eng = create_engine(dburl)
    try:
        end = time.time() + timeout
        while time.time() < end:
            with eng.connect() as p:
                w = p.execute(sql, {"j": job}).scalar()
            if w >= n:
                return True
            time.sleep(0.05)
        return False
    finally:
        eng.dispose()


def test_t9_adoption_first_then_return_waits_and_gets_409(env, dburl, monkeypatch):
    """채택이 작업 행을 잡은 채 진행 중 → 복귀 요청은 잠금을 기다리고 → 채택 커밋(저장 대기) 뒤 409 · 성공 결과 유지."""
    from app.flows.final import FinalRenderHandler

    ids = _to_n5(env)
    c, job = ids["c"], ids["job"]
    _confirm(c, job)
    out: dict = {}
    orig = FinalRenderHandler.adopt

    def adopt_with_racer(self, db, ctx):
        def racer():
            try:
                out["ret"] = _return(job, ids["seller"])
            except ReturnRejected as e:
                out["rejected"] = e

        t = threading.Thread(target=racer)
        t.start()
        out["waited"] = _wait_lock_waiters(dburl, job)
        out["thread"] = t
        return orig(self, db, ctx)

    monkeypatch.setattr(FinalRenderHandler, "adopt", adopt_with_racer)
    env["q"].drain()
    out["thread"].join(timeout=30)
    assert out["waited"] is True
    assert "ret" not in out and (out["rejected"].status, out["rejected"].code) == (409, "INVALID_STATE")
    assert "N6/review" in out["rejected"].message  # 잠금을 얻은 뒤 채택 결과(저장 대기)를 보고 거절했다
    assert _state(ids) == ("review", "N6", "awaiting_save")
    assert _q("SELECT count(*) AS n FROM deliverable WHERE job_id = :j", j=job)[0]["n"] >= 1
    assert [r["status"] for r in _runs(job, "final_render")] == ["done"]


def test_t9_return_first_holds_lock_then_late_report_rejected(env, dburl, monkeypatch):
    """인위 상태(방어): 복귀가 작업 행을 잡은 채 진행 중 → 권한을 쥔 렌더의 제출(인계 등록)이 잠금을 기다림 → 복귀 커밋 뒤 권한 상실로 거절."""
    ids = _to_n5(env)
    c, job = ids["c"], ids["job"]
    _confirm(c, job)
    att = _finals(job)[0]
    out: dict = {}
    release = threading.Event()
    holding = threading.Event()
    orig_reopen = execution.reopen_run

    def reopen_and_hold(db, run_id):
        orig_reopen(db, run_id)
        holding.set()
        release.wait(timeout=30)

    orig_render = downstream._render_section

    def render_then_race(m, *a, **kw):
        res = orig_render(m, *a, **kw)
        if m.get("stage") != "preview" and not out:
            _q("UPDATE job SET status = 'failed', user_facing_status = 'failed' WHERE id = :j RETURNING id", j=job)  # 인위 상태
            monkeypatch.setattr(execution, "reopen_run", reopen_and_hold)

            def racer():
                try:
                    out["ret"] = _return(job, ids["seller"])
                except Exception as e:  # noqa: BLE001 — 스레드 예외를 시험이 다시 올린다
                    out["error"] = e
                    holding.set()

            t = threading.Thread(target=racer)
            t.start()
            assert holding.wait(timeout=30)
            out["thread"] = t

            def releaser():  # 워커(이 스레드)의 등록이 잠금을 기다리기 시작하면 복귀를 끝낸다
                out["waited"] = _wait_lock_waiters(dburl, job)
                release.set()

            threading.Thread(target=releaser).start()
        return res

    monkeypatch.setattr(downstream, "_render_section", render_then_race)
    env["q"].drain()  # 렌더 → [복귀 잠금 보유] → 제출(등록이 잠금 대기) → 복귀 커밋 → 등록은 권한 상실
    out["thread"].join(timeout=30)
    _reraise(out)
    assert out["waited"] is True and out["ret"]["cancelledFinalRunId"] == att["parent_task_id"]
    assert _q("SELECT count(*) AS n FROM task_handoff WHERE task_id = :t", t=att["id"])[0]["n"] == 0
    assert _q("SELECT status FROM job_async_task WHERE id = :t", t=att["id"])[0]["status"] == "cancelled"
    assert _q("SELECT count(*) AS n FROM deliverable WHERE job_id = :j", j=job)[0]["n"] == 0
    assert _state(ids) == ("review", "N5", "reviewing")


# ---- 하류 실행 다시 열기의 거절 조건 ------------------------------------------------------------------------------------
@pytest.mark.parametrize("broken", ["downstream_open", "analysis_changed"])
def test_return_refuses_when_downstream_run_cannot_be_reopened(env, fail_render, broken):
    """인위 상태: 최신 하류 실행이 확정이 닫은 done 실행이 아니거나(열린 하류 실행이 따로 있음) 하류 실행 범위의 분석이
    작업의 현재 분석과 다르면 409 · 쓰기 없음(다시 열기 전에 거절 — 트리거 막힘과 무관)."""
    ids = _to_failed_n6(env, fail_render)
    job = ids["job"]
    ds = _runs(job, "downstream")[0]
    if broken == "downstream_open":
        db = _session()
        try:
            execution.lock_job(db, job)
            execution.create_run(db, job, "downstream", {"job_id": job, "section_ids": []})
            db.commit()
        finally:
            db.close()
    else:
        _q("UPDATE job SET current_analysis_task_id = NULL WHERE id = :j RETURNING id", j=job)
    assert _runs(job, "downstream")[0]["id"] == ds["id"]
    before = _snap(job)
    with pytest.raises(ReturnRejected) as e:
        _return(job, ids["seller"])
    assert (e.value.status, e.value.code) == (409, "INVALID_STATE")
    assert _snap(job) == before


def test_reopen_run_targets_only_done_downstream_runs(env):
    """execution.reopen_run 의 대상 제한(트리거와 같은 범위): 분석 · 최종 렌더 대표 실행(done 포함) · 시도 행 · 진행 중 실행은
    ExecutionError — DB 에 쓰기 전에 거절. 확정이 닫은 done 하류 실행만 연다."""
    ids = _to_n5(env)
    c, job = ids["c"], ids["job"]
    _confirm(c, job)
    env["q"].drain()  # 최종 렌더 성공 → 최종 렌더 실행 done
    an = _runs(job, "analysis")
    fr = _runs(job, "final_render")
    ds = _runs(job, "downstream")
    assert [r["status"] for r in an] == ["done"] and [r["status"] for r in fr] == ["done"] and [r["status"] for r in ds] == ["done"]
    att = _finals(job)[0]
    before = _tasks(job)
    db = _session()
    try:
        execution.lock_job(db, job)
        for rid, why in ((an[0]["id"], "하류 실행만"), (fr[0]["id"], "하류 실행만"), (att["id"], "대표 실행만")):
            with pytest.raises(execution.ExecutionError, match=why):
                execution.reopen_run(db, rid)
        execution.reopen_run(db, ds[0]["id"])  # 허용 대상
        assert db.execute(text("SELECT status FROM job_async_task WHERE id = :r"), {"r": ds[0]["id"]}).scalar() == "running"
        with pytest.raises(execution.ExecutionError, match="다시 열 수 없는 실행 상태"):
            execution.reopen_run(db, ds[0]["id"])  # 이미 running
        execution.cancel_run(db, ds[0]["id"])  # 취소된 하류 대표 실행
        with pytest.raises(execution.ExecutionError, match=r"다시 열 수 없는 실행 상태\(cancelled\)"):
            execution.reopen_run(db, ds[0]["id"])
    finally:
        db.rollback()
        db.close()
    assert _tasks(job) == before
    assert json.dumps(_runs(job, "final_render"), default=str) == json.dumps(fr, default=str)


# ---- 옛 하류 시도의 늦은 메시지 · 권한 ---------------------------------------------------------------------------------
def test_old_downstream_preview_holding_lease_submits_after_return_not_adopted(env, fail_render, monkeypatch):
    """권한을 쥔 채 그리던 옛 미리보기(확정이 취소 — 세대 +1)가 확정 → 최종 렌더 실패 → 복귀(하류 실행 다시 running) 뒤에 결과를 제출해도
    채택되지 않는다(실제 보고 · 등록 경로). 복귀가 같은 섹션에 새로 만든 시도만 채택된다."""
    ids = _to_n5(env)
    c, job = ids["c"], ids["job"]
    b = [x for x in c.get(f"/v1/jobs/{job}/blocks").json() if x["trans1"]][0]
    old_pv = c.patch(f"/v1/jobs/{job}/blocks/{b['id']}", json={"trans1": "Edited while rendering", "revision": b["revision"]}).json()[
        "rerenderTaskId"]
    assert old_pv
    orig = downstream._render_section
    fired: dict = {}

    def hook(m, *a, **kw):
        out = orig(m, *a, **kw)
        if m.get("stage") == "preview" and m["section_id"] == b["sectionId"] and not fired:
            try:
                fired["lease"] = _q("SELECT status, lease_epoch FROM job_async_task WHERE id = :t", t=old_pv)[0]
                fail_render["on"] = True
                _confirm(c, job)  # 진행 중 미리보기를 취소(세대 +1)
                env["q"].drain()  # 최종 렌더 실패
                fail_render["on"] = False
                fired["n6"] = _state(ids)
                fired["ret"] = _return(job, ids["seller"])  # 하류 실행 다시 running
            except Exception as e:  # noqa: BLE001
                fired["error"] = e
        return out

    monkeypatch.setattr(downstream, "_render_section", hook)
    env["q"].drain()  # 옛 미리보기 실행 → [확정 · 실패 · 복귀] → 옛 결과 제출 → 이어서 복귀가 만든 새 미리보기
    _reraise(fired)
    assert fired["lease"]["status"] == "running" and fired["n6"] == ("failed", "N6", "failed")
    old = _q("SELECT status, lease_epoch FROM job_async_task WHERE id = :t", t=old_pv)[0]
    assert old["status"] == "cancelled" and old["lease_epoch"] == fired["lease"]["lease_epoch"] + 1
    assert _q("SELECT count(*) AS n FROM task_handoff WHERE task_id = :t AND state = 'adopted'", t=old_pv)[0]["n"] == 0
    new = _q("SELECT id, status, supersedes_task_id FROM job_async_task WHERE job_id = :j AND stage = 'preview' AND unit_id = :s "
             "AND is_current", j=job, s=b["sectionId"])[0]
    assert new["supersedes_task_id"] == old_pv and new["status"] == "done" and new["id"] in fired["ret"]["createdTaskIds"]
    sec = [s for s in c.get(f"/v1/jobs/{job}/preview").json()["sections"] if s["id"] == b["sectionId"]][0]
    assert sec["render"]["result"]["taskId"] == new["id"] and sec["render"]["isCurrent"] is True
    assert _state(ids) == ("review", "N5", "reviewing")


def test_held_messages_of_old_attempts_after_return_do_nothing(env, fail_render):
    """대기열에 남아 있던 옛 메시지(확정이 취소한 미리보기 · 복귀가 닫은 최종 렌더의 재전달)를 복귀 뒤에 처리해도 권한을 얻지 못한다 —
    상태 · 결과 · 산출물 변화 없음. 하류 실행이 다시 running 이어도 취소된 시도는 되살아나지 않는다(트리거: cancelled 불변)."""
    ids = _to_n5(env)
    c, job = ids["c"], ids["job"]
    b = [x for x in c.get(f"/v1/jobs/{job}/blocks").json() if x["trans1"]][0]
    old_pv = c.patch(f"/v1/jobs/{job}/blocks/{b['id']}", json={"trans1": "Edited then held", "revision": b["revision"]}).json()[
        "rerenderTaskId"]
    held_pv = [m for m in env["q"].messages if m[0] == "app.tasks.run_preview" and m[1][0] == old_pv]
    assert held_pv
    env["q"].messages = [m for m in env["q"].messages if m not in held_pv]
    fail_render["on"] = True
    _confirm(c, job)
    held_render = list(_renders(env))
    env["q"].drain()
    fail_render["on"] = False
    assert _state(ids) == ("failed", "N6", "failed")
    ret = _return(job, ids["seller"])
    env["q"].drain()  # 복귀가 만든 새 미리보기
    snap = _snap(job)
    env["q"].messages = held_pv + held_render  # 늦게 도착(재전달)
    env["q"].drain()
    assert _snap(job) == snap
    assert _q("SELECT status FROM job_async_task WHERE id = :t", t=old_pv)[0]["status"] == "cancelled"
    assert _q("SELECT count(*) AS n FROM task_handoff WHERE task_id = :t", t=old_pv)[0]["n"] == 0
    assert ret["cancelledFinalRunId"] and [r["status"] for r in _runs(job, "final_render")] == ["cancelled"]
