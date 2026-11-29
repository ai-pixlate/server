"""API-JOB-07 [중단]의 N6 확장 — 최종 렌더 실패(failed · N6) → N5 검수 복귀 (PM 11-27 N-1 · N-2 · FE 11-29 합의).

- 받는 상태: N6 에서는 `failed`(최종 렌더 실패)만. 요청 본문 없음. 응답 200 `{returnTo: "N5", job, jobId}`(job = JOB-03 재조회와 같은 값).
- 거절 409 INVALID_STATE: N6 의 렌더 진행 중 = `details.reason: render_in_progress`, 저장 대기 · 저장 뒤 = `render_completed`.
  취소된 작업 · 그 밖의 단계 · 복귀 뒤 N5 재요청 · 내부 정합 오류는 지금처럼 사유 없음. 거절은 쓰기가 없다.
- 복귀 처리 자체(실행 닫기 · 하류 실행 다시 열기 · 미리보기 · 검사 확보 · 늦은 결과 거절 · 재확정 새 실행)는 tests/test_n6_return.py.
"""
from __future__ import annotations

import pytest

from app import execution
from tests.exec_db import requires_db, seed_job
from tests.test_job_abort_contract import _client_for
from tests.test_job_state_timers import _q, _state, _to_n5, dburl, env  # noqa: F401 — fixture 재사용
from tests.test_n4_job_recovery import _session
from tests.test_n6_return import _confirm, _finals, _runs, _snap, _to_failed_n6, fail_render  # noqa: F401 — fixture 재사용

pytestmark = requires_db


def _abort(ids):
    return ids["c"].post(f"/v1/jobs/{ids['job']}/abort")


def _reason(r):
    return (r.json()["error"].get("details") or {}).get("reason")


def test_failed_n6_abort_returns_n5_with_job_and_reconfirm_starts_new_run(env, fail_render):
    ids = _to_failed_n6(env, fail_render)
    c, job = ids["c"], ids["job"]
    fr = _runs(job, "final_render")
    r = c.post(f"/v1/jobs/{job}/abort")  # 요청 본문 없음
    assert r.status_code == 200, r.text
    body = r.json()
    assert set(body) == {"returnTo", "job", "jobId"}
    assert body["returnTo"] == "N5" and body["jobId"] == job == body["job"]["id"]
    assert (body["job"]["status"], body["job"]["currentStep"], body["job"]["userFacingStatus"]) == ("review", "N5", "reviewing")
    assert body["job"] == c.get(f"/v1/jobs/{job}").json()  # 커밋 뒤 조회 — JOB-03 과 같은 값
    # 실패한 최종 렌더 실행은 닫히고, 확정이 닫은 하류 실행이 다시 열린다(내부 처리 — test_n6_return T1)
    assert [x["status"] for x in _runs(job, "final_render")] == ["cancelled"] and _runs(job, "final_render")[0]["id"] == fr[0]["id"]
    assert [x["status"] for x in _runs(job, "downstream")] == ["running"]
    # 복귀 뒤 재조회 — 미리보기 · 작업 진행
    assert c.get(f"/v1/jobs/{job}/preview").status_code == 200
    t = c.get(f"/v1/jobs/{job}/tasks").json()
    assert (t["jobStatus"], t["userFacingStatus"]) == ("review", "reviewing")
    env["q"].drain()
    # 재확정 = 새 최종 렌더 실행(N-1), 성공하면 저장 대기
    _confirm(c, job)
    runs = _runs(job, "final_render")
    assert len(runs) == 2 and runs[1]["id"] != fr[0]["id"]
    new_attempts = [a for a in _finals(job) if a["parent_task_id"] == runs[1]["id"]]
    assert new_attempts and all(a["retry_count"] == 0 for a in new_attempts)
    env["q"].drain()
    assert _state(ids) == ("review", "N6", "awaiting_save")


def test_rendering_in_progress_is_409_render_in_progress_without_writes(env):
    ids = _to_n5(env)
    _confirm(ids["c"], ids["job"])
    assert _state(ids) == ("processing", "N6", "rendering")
    before = _snap(ids["job"])
    r = _abort(ids)
    assert r.status_code == 409 and r.json()["error"]["code"] == "INVALID_STATE"
    assert _reason(r) == "render_in_progress"
    assert _snap(ids["job"]) == before
    env["q"].drain()  # 렌더는 그대로 진행(N-2)
    assert _state(ids) == ("review", "N6", "awaiting_save")


@pytest.mark.parametrize("where", ["awaiting_save", "done"])
def test_render_success_states_are_409_render_completed_without_writes(env, where):
    ids = _to_n5(env)
    c, job = ids["c"], ids["job"]
    _confirm(c, job)
    env["q"].drain()
    assert _state(ids) == ("review", "N6", "awaiting_save")
    if where == "done":
        assert c.post(f"/v1/jobs/{job}/save").status_code == 200
        assert _state(ids)[:2] == ("done", "N6")
    before = _snap(job)
    r = _abort(ids)
    assert r.status_code == 409 and r.json()["error"]["code"] == "INVALID_STATE"
    assert _reason(r) == "render_completed"
    assert _snap(job) == before


def test_cancelled_job_at_n6_and_repeat_after_return_are_409_without_reason(env, fail_render):
    # 복귀 뒤 N5 에서 다시 보내면 409 · 사유 없음(N5 는 받는 상태가 아님 · 멱등 재생 없음)
    ids = _to_failed_n6(env, fail_render)
    assert _abort(ids).status_code == 200
    before = _snap(ids["job"])
    r = _abort(ids)
    assert r.status_code == 409 and r.json()["error"]["code"] == "INVALID_STATE" and _reason(r) is None
    assert _snap(ids["job"]) == before
    # N6 에서 취소된 작업 — 사유 없음(지금 규칙)
    ids2 = _to_n5(env)
    _confirm(ids2["c"], ids2["job"])
    env["q"].drain()
    assert ids2["c"].delete(f"/v1/jobs/{ids2['job']}").status_code == 200
    before = _snap(ids2["job"])
    r = _abort(ids2)
    assert r.status_code == 409 and r.json()["error"]["code"] == "INVALID_STATE" and _reason(r) is None
    assert _snap(ids2["job"]) == before


def test_internal_inconsistency_is_409_without_reason_and_without_writes(env, fail_render):
    """인위 상태: 다시 열 하류 실행이 없다(열린 하류 실행이 따로 있음) — 정상 흐름에서는 생기지 않는다. 409 · 사유 없음 · 쓰기 없음."""
    ids = _to_failed_n6(env, fail_render)
    job = ids["job"]
    db = _session()
    try:
        execution.lock_job(db, job)
        execution.create_run(db, job, "downstream", {"job_id": job, "section_ids": []})
        db.commit()
    finally:
        db.close()
    before = _snap(job)
    r = _abort(ids)
    assert r.status_code == 409 and r.json()["error"]["code"] == "INVALID_STATE" and _reason(r) is None
    assert _snap(job) == before
    assert _state(ids) == ("failed", "N6", "failed")


def test_spec_matches_server_abort_response_and_n6_reasons():
    """정본(docs/openapi.yaml)의 AbortResponse 필드 · returnTo enum · N6 409 사유와 서버 값이 같다(한쪽만 바뀌는 것을 막는다). DB 불필요."""
    import pathlib

    import yaml

    from app.routers import jobs

    spec = yaml.safe_load((pathlib.Path(__file__).resolve().parents[1] / "docs" / "openapi.yaml").read_text(encoding="utf-8"))
    ab = spec["components"]["schemas"]["AbortResponse"]
    assert set(ab["required"]) == set(ab["properties"]) == {"returnTo", "job", "jobId"}
    assert set(ab["properties"]["returnTo"]["enum"]) == {"N1", "N3", "N5"}
    desc = spec["paths"]["/jobs/{jobId}/abort"]["post"]["description"]
    err = spec["components"]["schemas"]["Error"]["properties"]["error"]["properties"]["details"]["description"]
    for reason in set(jobs._ABORT_N6_REJECT_REASON.values()):
        assert f"`{reason}`" in desc and f"`{reason}`" in err
    assert set(jobs._ABORT_N6_REJECT_REASON.values()) == {"render_in_progress", "render_completed"}


def test_other_sellers_failed_n6_job_is_404_without_writes(env, fail_render):
    ids = _to_failed_n6(env, fail_render)
    from app import db as app_db

    with app_db.engine.begin() as c:
        other = seed_job(c)
    other = _client_for(env, other)
    before = _snap(ids["job"])
    r = other["c"].post(f"/v1/jobs/{ids['job']}/abort")
    assert r.status_code == 404
    assert _snap(ids["job"]) == before
