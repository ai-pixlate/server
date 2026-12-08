"""채택(execution.adopt) — 권한을 잃은 호출이 **취소된 시도**의 열린 인계를 거절로 닫는다(N6 복귀 C 경로).

N6 복귀가 하류 실행을 다시 running 으로 열면(0018), 확정이 취소했지만 복귀가 다시 만들지 않은 시도(제외 섹션의 미리보기)는
「취소 · 현재 시도」로 남는다. 그 시도의 늦은 채택 호출은 예전에는 실행이 done 이라 거절됐지만, 재개 뒤에는 거절 조건
(대체됨 · 실행 not running · 실행 취소 · 작업 취소)에 걸리지 않아 인계가 열린 채(received) 남았다.
이 시험은 그 경로를 닫는 것과 함께 다음이 **그대로인지** 본다: 권한만 바뀐 정상 시도의 인계 보존 · 새 권한 소유자의 채택,
이미 adopted · rejected 인계의 반복 호출, 대체된 시도 · 실행이 닫힌 시도의 기존 거절 사유.
워커가 등록 뒤 멈춰 채택 호출 자체가 없는 경우(복구가 보지 않음)는 이 수정 범위 밖이다 — 별도 결함.
실제 등록 · 채택 · 확정 API · 복귀 경로(신뢰된 EC2 워커 = 로컬 권한). 「인위 상태」는 SQL 로 만든 상태임을 표시한다.
"""
from __future__ import annotations

import importlib.util
import pathlib
import re

from sqlalchemy import create_engine

from app import execution
from app.flows.common import failed_envelope
from tests.exec_db import requires_db
from tests.test_job_state_timers import _q, _state, _to_n5, dburl, env  # noqa: F401 — fixture 재사용
from tests.test_n6_return import _confirm, _return, _snap, fail_render  # noqa: F401

pytestmark = requires_db


# ---- 준비 --------------------------------------------------------------------------------------------------------
def _h(hid):
    return _q("SELECT state, reject_reason FROM task_handoff WHERE id = :h", h=hid)[0]


def _arts(hid):
    return [r["state"] for r in _q("SELECT state FROM task_artifact WHERE handoff_id = :h ORDER BY id", h=hid)]


def _att(tid):
    return _q("SELECT status, is_current, lease_epoch, error_code FROM job_async_task WHERE id = :t", t=tid)[0]


def _registered_preview(env, ids, text="Edited while worker holds it"):
    """N5 번역문 수정 → 재렌더 시도 → (큐 메시지 대신) 워커가 권한을 얻고 인계 등록까지만 한 상태. (시도 id, 권한, 인계, 섹션 id)."""
    c, job = ids["c"], ids["job"]
    b = [x for x in c.get(f"/v1/jobs/{job}/blocks").json() if x["trans1"]][0]
    pv = c.patch(f"/v1/jobs/{job}/blocks/{b['id']}", json={"trans1": text, "revision": b["revision"]}).json()["rerenderTaskId"]
    assert pv
    env["q"].messages = [m for m in env["q"].messages if not (m[0] == "app.tasks.run_preview" and m[1][0] == pv)]
    lease = execution.acquire(pv, "cpu-worker-held")
    assert lease is not None
    h = execution.register_handoff(lease, failed_envelope(lease, "X", "held", True))
    assert h["state"] == "received"
    return pv, lease, h, b["sectionId"]


def _excluded_cancelled_current_after_return(env, fail_render):
    """C 경로 상태: 제외 섹션 미리보기(등록까지) → 확정 취소 → 최종 렌더 실패 → 복귀(하류 실행 running) — 그 시도는 취소 · 현재."""
    ids = _to_n5(env)
    c, job = ids["c"], ids["job"]
    pv, lease, h, sid = _registered_preview(env, ids)
    assert c.patch(f"/v1/jobs/{job}/sections/{sid}", json={"action": "exclude"}).status_code == 200
    fail_render["on"] = True
    _confirm(c, job)
    env["q"].drain()
    fail_render["on"] = False
    assert _state(ids) == ("failed", "N6", "failed")
    _return(job, ids["seller"])
    env["q"].drain()
    a = _att(pv)
    assert (a["status"], a["is_current"]) == ("cancelled", True)
    run = _q("SELECT r.status FROM job_async_task a JOIN job_async_task r ON r.id = a.parent_task_id WHERE a.id = :t", t=pv)[0]
    assert run["status"] == "running" and _h(h["id"])["state"] == "received"
    return ids, pv, lease, h


class _ZeroRedis:
    def llen(self, k):
        return 0

    def hlen(self, k):
        return 0

    def zcard(self, k):
        return 0


def _gate(dburl, capsys):
    """deploy/bin/state_check.py 의 gate() 를 Redis 대역(큐 · unacked 0)으로 실행. (종료 코드, 열린 인계 수, 진행 중 시도 수)."""
    p = pathlib.Path(__file__).resolve().parents[1] / "deploy" / "bin" / "state_check.py"
    spec = importlib.util.spec_from_file_location("state_check_gate_t", p)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    eng = create_engine(dburl)
    m._redis = lambda: _ZeroRedis()
    m._engine = lambda: eng
    capsys.readouterr()
    try:
        rc = m.gate()
    finally:
        eng.dispose()
    out = capsys.readouterr().out
    handoffs = int(re.search(r"open handoffs: (\d+)", out).group(1))
    active = int(re.search(r"active attempts: (\d+)", out).group(1))
    return rc, handoffs, active


# ---- C 경로: 취소 · 현재 시도의 늦은 채택 ---------------------------------------------------------------------------
def test_late_adopt_of_cancelled_current_preview_after_return_rejects_handoff(env, fail_render):
    ids, pv, lease, h = _excluded_cancelled_current_after_return(env, fail_render)
    job = ids["job"]
    before = _snap(job)
    assert execution.adopt(h["id"], lease) is None
    assert _h(h["id"]) == {"state": "rejected", "reject_reason": "cancelled"}  # 기존 취소 사유
    assert all(s == "unadopted" for s in _arts(h["id"]))
    after = _snap(job)
    # 바뀐 것은 그 인계 하나뿐 — 시도 상태(cancelled) · 결과 · 산출물 · 작업 상태 그대로, 새 시도 · 메시지 없음
    assert after["tasks"] == before["tasks"] and after["job"] == before["job"] and after["sections"] == before["sections"]
    assert after["deliverables"] == before["deliverables"]
    assert [x for x in after["handoffs"] if x["id"] != h["id"]] == [x for x in before["handoffs"] if x["id"] != h["id"]]
    assert _q("SELECT count(*) AS n FROM task_handoff WHERE task_id = :t AND state = 'adopted'", t=pv)[0]["n"] == 0
    assert env["q"].messages == []


def test_repeated_adopt_call_after_rejection_changes_nothing(env, fail_render):
    ids, pv, lease, h = _excluded_cancelled_current_after_return(env, fail_render)
    assert execution.adopt(h["id"], lease) is None
    snap = _snap(ids["job"])
    for _ in range(2):
        assert execution.adopt(h["id"], lease) is None
    assert _snap(ids["job"]) == snap and _h(h["id"]) == {"state": "rejected", "reject_reason": "cancelled"}
    assert env["q"].messages == []


def test_closed_handoff_leaves_gate_open_count_but_other_progress_keeps_gate_busy(env, fail_render, dburl, capsys):
    ids, pv, lease, h = _excluded_cancelled_current_after_return(env, fail_render)
    other = _to_n5(env)  # 다른 작업의 진행 중 처리(대기 미리보기 재렌더)
    b = [x for x in other["c"].get(f"/v1/jobs/{other['job']}/blocks").json() if x["trans1"]][0]
    assert other["c"].patch(f"/v1/jobs/{other['job']}/blocks/{b['id']}",
                            json={"trans1": "Other job still rendering", "revision": b["revision"]}).json()["rerenderTaskId"]
    rc0, open0, active0 = _gate(dburl, capsys)
    assert rc0 == 2 and open0 >= 1 and active0 >= 1
    assert execution.adopt(h["id"], lease) is None
    rc1, open1, active1 = _gate(dburl, capsys)
    assert open1 == open0 - 1  # 닫힌 인계는 열린 인계 수에서 빠진다
    assert active1 == active0 >= 1 and rc1 == 2  # 다른 진행 작업이 있으면 전체 gate 는 여전히 busy
    env["q"].drain()


# ---- 그대로 유지되는 규칙 ------------------------------------------------------------------------------------------
def test_lease_change_only_keeps_handoff_and_new_owner_adopts(env):
    """권한만 바뀐 정상 시도(running · 현재): 옛 권한의 채택 호출은 인계를 건드리지 않고(verifying 그대로), 새 권한 소유자가 채택한다.
    인위 상태: 권한 만료 시각을 SQL 로 지나게 해 다른 채택자가 인수할 수 있게 한다(복구의 권한 만료 → 채택 재발행과 같은 조건)."""
    ids = _to_n5(env)
    pv, old, h, _sid = _registered_preview(env, ids)
    _q("UPDATE job_async_task SET lease_expires_at = now() - interval '1 second' WHERE id = :t RETURNING id", t=pv)
    new = execution.claim_adoption(h["id"], "adopter-new")
    assert new is not None and new.epoch == old.epoch + 1
    assert _h(h["id"])["state"] == "verifying" and _att(pv)["status"] == "running"
    snap = _snap(ids["job"])
    assert execution.adopt(h["id"], old) is None  # 옛 권한 — 롤백만
    assert _snap(ids["job"]) == snap and _h(h["id"]) == {"state": "verifying", "reject_reason": None}
    out = execution.adopt(h["id"], new)
    assert out is not None and _h(h["id"])["state"] == "adopted"
    done = _snap(ids["job"])
    assert execution.adopt(h["id"], new) is None and _snap(ids["job"]) == done  # 이미 adopted — 반복 호출 무변화
    env["q"].drain()


def test_superseded_attempt_keeps_superseded_reason(env):
    """대체된 시도(재렌더가 진행 중 시도를 취소 · 대체 — is_current false)는 기존대로 superseded 로 거절."""
    ids = _to_n5(env)
    c, job = ids["c"], ids["job"]
    pv, lease, h, sid = _registered_preview(env, ids, "First edit")
    b = [x for x in c.get(f"/v1/jobs/{job}/blocks").json() if x["sectionId"] == sid and x["trans1"]][0]
    assert c.patch(f"/v1/jobs/{job}/blocks/{b['id']}", json={"trans1": "Second edit", "revision": b["revision"]}).json()["rerenderTaskId"]
    assert (_att(pv)["status"], _att(pv)["is_current"]) == ("cancelled", False)
    assert execution.adopt(h["id"], lease) is None
    assert _h(h["id"]) == {"state": "rejected", "reject_reason": "superseded"}
    env["q"].drain()


def test_attempt_cancelled_by_confirm_with_closed_run_keeps_cancelled_reason(env, fail_render):
    """확정이 취소하고 하류 실행이 done 인 동안의 채택(기존 경로 A)은 기존대로 cancelled 로 거절."""
    ids = _to_n5(env)
    pv, lease, h, _sid = _registered_preview(env, ids)
    fail_render["on"] = True
    _confirm(ids["c"], ids["job"])
    assert execution.adopt(h["id"], lease) is None
    assert _h(h["id"]) == {"state": "rejected", "reject_reason": "cancelled"}
    env["q"].drain()
    fail_render["on"] = False
