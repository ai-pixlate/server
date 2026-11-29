"""API-JOB-07 [중단] 응답 · 받는 상태(계약 abortJob — FE 11-26 합의, 정본 패치 04).

- 받는 상태: N2 · N4 의 처리 중(processing) · 오류(failed)만. 그 밖(다른 단계 · 상태, 취소된 작업, 예상 밖 상태값)은
  409 INVALID_STATE(사유 값 없음)이고 쓰기가 없다.
- 응답: `returnTo` + 복귀한 뒤의 `job`(JOB-03 과 같은 Job 전체) + 기존 `jobId`(하위 호환, `job.id` 와 같은 값).
"""
from __future__ import annotations

import pytest

from app import ai_adapters
from pipeline.errors import AnalyzeError
from tests.exec_db import requires_db, seed_job
from tests.exec_fakes import FakeAnalyzer, FakeLabeler
from tests.test_exec_downstream import _q, _step, _to_n3, dburl, env  # noqa: F401 — fixture 재사용

pytestmark = requires_db


def _client_for(env, ids):
    """_to_n3 와 같은 로그인 클라이언트 — 분석을 시작만 하고 drain 하지 않는 경우용."""
    from fastapi.testclient import TestClient
    from sqlalchemy import text

    from app import db as app_db
    from app.main import app
    from app.manifest import sha256_bytes
    from tests.exec_fakes import sample_source_png

    with app_db.engine.begin() as c:
        data = sample_source_png()
        key = f"source/{ids['job']}/src.png"
        env["store"].put(key, data)
        c.execute(text("INSERT INTO source_image (job_id, upload_order, file_url, width, height, sha256) VALUES (:j, 1, :k, 600, 1000, :h)"),
                  {"j": ids["job"], "k": key, "h": sha256_bytes(data)})
    cl = TestClient(app)
    tok = cl.post("/v1/auth/login", json={"email": ids["email"], "password": "x"}).json()["accessToken"]
    cl.headers["Authorization"] = f"Bearer {tok}"
    ids["c"] = cl
    return ids


def _new_job(env):
    from app import db as app_db

    with app_db.engine.begin() as c:
        ids = seed_job(c)
    return _client_for(env, ids)


def _snapshot(job):
    return (_q("SELECT status, current_step, user_facing_status, updated_at FROM job WHERE id = :j", j=job),
            _q("SELECT id, status, is_current, lease_epoch FROM job_async_task WHERE job_id = :j ORDER BY id", j=job))


def _assert_contract(r, ids, return_to, state):
    assert r.status_code == 200, r.text
    body = r.json()
    assert set(body) == {"returnTo", "job", "jobId"}
    assert body["returnTo"] == return_to and body["jobId"] == ids["job"] == body["job"]["id"]
    assert (body["job"]["status"], body["job"]["currentStep"], body["job"]["userFacingStatus"]) == state
    # job = JOB-03 재조회와 같은 값(같은 함수 · 커밋 뒤 조회)
    assert body["job"] == ids["c"].get(f"/v1/jobs/{ids['job']}").json()


def test_n2_processing_abort_returns_n1_with_job(env):
    ids = _new_job(env)
    assert ids["c"].post(f"/v1/jobs/{ids['job']}/analyze").status_code == 202  # drain 안 함 — 분석 진행 중
    assert _step(ids) == ("processing", "N2")
    _assert_contract(ids["c"].post(f"/v1/jobs/{ids['job']}/abort"), ids, "N1", ("draft", "N1", "draft"))


def test_n2_failed_abort_returns_n1_with_job(env):
    ai_adapters.set_adapters(analyzer=FakeAnalyzer(fail=AnalyzeError("IMAGE_OPEN_FAILED", "깨진 파일", 1)))
    ids = _new_job(env)
    ids["c"].post(f"/v1/jobs/{ids['job']}/analyze")
    env["q"].drain()
    assert _step(ids) == ("failed", "N2")
    _assert_contract(ids["c"].post(f"/v1/jobs/{ids['job']}/abort"), ids, "N1", ("draft", "N1", "draft"))


def test_n4_processing_abort_returns_n3_with_job(env):
    ids = _to_n3(env)
    assert ids["c"].post(f"/v1/jobs/{ids['job']}/sections/proceed").status_code == 202
    assert _step(ids) == ("processing", "N4")
    _assert_contract(ids["c"].post(f"/v1/jobs/{ids['job']}/abort"), ids, "N3", ("review", "N3", "section_review"))


def test_n4_failed_abort_returns_n3_with_job(env):
    ids = _to_n3(env)
    ai_adapters.set_adapters(labeler=FakeLabeler(fail_sections={f"sec_{s}": 99 for s in ids["sections"]}))
    ids["c"].post(f"/v1/jobs/{ids['job']}/sections/proceed")
    env["q"].drain()
    assert _step(ids) == ("failed", "N4")
    _assert_contract(ids["c"].post(f"/v1/jobs/{ids['job']}/abort"), ids, "N3", ("review", "N3", "section_review"))


def test_other_steps_rejected_without_writes(env):
    ids = _to_n3(env)  # N3 · review
    before = _snapshot(ids["job"])
    r = ids["c"].post(f"/v1/jobs/{ids['job']}/abort")
    assert r.status_code == 409 and r.json()["error"]["code"] == "INVALID_STATE"
    assert "reason" not in (r.json()["error"].get("details") or {})  # 사유 값 없음
    assert _snapshot(ids["job"]) == before
    ids["c"].post(f"/v1/jobs/{ids['job']}/sections/proceed")
    env["q"].drain()
    assert _step(ids) == ("review", "N5")
    before = _snapshot(ids["job"])
    assert ids["c"].post(f"/v1/jobs/{ids['job']}/abort").status_code == 409
    assert _snapshot(ids["job"]) == before


@pytest.mark.parametrize("step,status", [
    ("N4", "review"),     # N4 인데 처리 중 · 오류가 아님(예상 밖 조합)
    ("N2", "draft"),
    ("N4", "archived"),   # 취소된 작업(현행 코드값)
    ("N4", "cancelled"),  # 취소 상태의 새 코드값(#157 이후) — 어느 판이든 거절
    ("N4", "done"),
    ("N4", "weird"),      # 예상 밖 상태값 — 허용 목록이 아니면 거절
])
def test_unexpected_state_values_rejected_without_writes(env, step, status):
    ids = _to_n3(env)
    ids["c"].post(f"/v1/jobs/{ids['job']}/sections/proceed")  # 진행 중 실행 · 시도가 있는 상태에서 상태값만 바꾼다
    _q("UPDATE job SET status = :s, current_step = :st WHERE id = :j RETURNING id", s=status, st=step, j=ids["job"])
    before = _snapshot(ids["job"])
    r = ids["c"].post(f"/v1/jobs/{ids['job']}/abort")
    assert r.status_code == 409 and r.json()["error"]["code"] == "INVALID_STATE"
    assert _snapshot(ids["job"]) == before  # 실행 중단 · 시도 취소 · 상태 변경 모두 없음


def test_other_sellers_job_is_404(env):
    ids = _to_n3(env)
    from app import db as app_db

    with app_db.engine.begin() as c:
        other = seed_job(c)
    other = _client_for(env, other)
    r = other["c"].post(f"/v1/jobs/{ids['job']}/abort")
    assert r.status_code == 404
