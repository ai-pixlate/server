"""A+ 모듈 제외 · 복원(aplusModulePatch — FE 12-03 동의 구조 · 세부 BE 확정, docs/README.md 7.9 ① 「모듈 제외」).

처리 순서 = sectionPatch 1~7: 422 → 404 작업 → 409 상태 → 멱등 → 404 모듈 → 409 revision(같은 상태보다 먼저) → 같은 상태 200 변경 없음 → 적용.
모듈 revision 은 실제 bucket 변경에만 +1 · 슬롯 revision 과 독립. 제외 · 복원은 bucket · 모듈 revision 만 바꾼다(문구 · 편집값 · 배치 ·
슬롯 revision · 원본 블록 · 생략 자리 그대로). 마지막 포함 모듈 제외 허용 · 포함 0개면 확정 409 ALL_SECTIONS_EXCLUDED(기존 코드).
"""
from __future__ import annotations

import uuid

import pytest

from tests.exec_db import requires_db
from tests.test_aplus_result_contract import _blocks, _err, _job, _result
from tests.test_n1_job_contract import _q, _seller, dburl, env  # noqa: F401 — 픽스처 재사용

pytestmark = requires_db


@pytest.fixture
def mod_env(env):
    c, brand, seller = _seller()
    jid = _job(c, brand)
    b1, b2 = _blocks(jid)
    _, ids = _result(jid, [(1, [("headline", None, "headline", "h1", [b1])]), (4, [("body", None, "body", "b4", [b2])])],
                     omitted=[{"position": 2, "reason": "t-reason"}])
    return {"c": c, "job": jid, "m1": ids[1]["module"], "m4": ids[4]["module"], "s1": ids[1]["headline"], "blocks": (b1, b2)}


def _mpatch(e, module, body, key=None):
    h = {"Idempotency-Key": key} if key else {}
    return e["c"].patch(f"/v1/jobs/{e['job']}/aplus/modules/{module}", json=body, headers=h)


def _mod(mid):
    return _q("SELECT bucket, revision, state, position FROM aplus_module WHERE id = :m", m=mid)[0]


def _snapshot(e):
    slots = _q("SELECT ts.id, ts.text, ts.revision, ts.edited, ts.layout_adjust FROM aplus_text_slot ts JOIN aplus_module m ON m.id = ts.module_id "
               "JOIN aplus_result r ON r.id = m.result_id WHERE r.job_id = :j ORDER BY ts.id", j=e["job"])
    blocks = _q("SELECT id, block_status, trans_1, revision FROM text_block WHERE id = ANY(:b) ORDER BY id", b=list(e["blocks"]))
    res = _q("SELECT omitted_positions FROM aplus_result WHERE job_id = :j", j=e["job"])
    return slots, blocks, res


def test_exclude_restore_keeps_everything_but_bucket(mod_env):
    e = mod_env
    before = _snapshot(e)
    r = _mpatch(e, e["m1"], {"action": "exclude", "revision": 0})
    assert r.status_code == 200, r.text
    m = r.json()
    assert (m["moduleId"], m["bucket"], m["revision"], m["position"], m["displayOrder"]) == (e["m1"], "exclude", 1, 1, 1)
    assert m["state"] == "t-state" and [t["text"] for t in m["texts"]] == ["h1"]  # state 와 분리 · 문구 보존
    assert _snapshot(e) == before  # 슬롯(문구 · revision · edited · 배치) · 원본 블록 · 생략 자리 그대로
    view = e["c"].get(f"/v1/jobs/{e['job']}/aplus").json()
    assert [(x["moduleId"], x["displayOrder"], x["bucket"]) for x in view["modules"]] == [(e["m1"], 1, "exclude"), (e["m4"], 2, "include")]
    assert view["modules"][0] == m  # PATCH 응답 = 조회의 모듈 한 항목과 같은 모양
    assert view["omittedPositions"] == [{"position": 2, "reason": "t-reason"}]  # 사용자 제외와 생략 자리는 섞이지 않는다
    r = _mpatch(e, e["m1"], {"action": "restore", "revision": 1})
    assert (r.status_code, r.json()["bucket"], r.json()["revision"]) == (200, "include", 2)
    assert _snapshot(e) == before


def test_same_state_is_noop_and_revision_checked_first(mod_env):
    e = mod_env
    r = _mpatch(e, e["m1"], {"action": "restore", "revision": 0})  # 이미 포함
    assert (r.status_code, r.json()["revision"], r.json()["bucket"]) == (200, 0, "include")
    stale = _mpatch(e, e["m1"], {"action": "restore", "revision": 5})  # 같은 상태 요청이어도 revision 검사가 먼저
    assert stale.status_code == 409 and _err(stale)["code"] == "REVISION_CONFLICT"
    cur = _err(stale)["details"]["current"]
    assert (cur["moduleId"], cur["revision"], cur["bucket"]) == (e["m1"], 0, "include") and "texts" in cur  # 최신 모듈 전체
    assert _mod(e["m1"])["revision"] == 0


def test_module_and_slot_revisions_are_independent(mod_env):
    e = mod_env
    assert e["c"].patch(f"/v1/jobs/{e['job']}/aplus/text-slots/{e['s1']}", json={"revision": 1, "text": "new"}).status_code == 200
    assert _mod(e["m1"])["revision"] == 0  # 슬롯 저장은 모듈 revision 을 바꾸지 않는다
    r = _mpatch(e, e["m1"], {"action": "exclude", "revision": 0})
    assert r.status_code == 200 and r.json()["texts"][0]["revision"] == 2  # 모듈 제외는 슬롯 revision 을 바꾸지 않는다
    # 제외 모듈의 슬롯 저장은 막지 않는다
    assert e["c"].patch(f"/v1/jobs/{e['job']}/aplus/text-slots/{e['s1']}", json={"revision": 2, "text": "again"}).status_code == 200
    assert _mod(e["m1"])["revision"] == 1


def test_last_module_exclusion_allowed_and_confirm_blocked(mod_env):
    e = mod_env
    assert _q("SELECT count(*) AS n FROM section WHERE job_id = :j AND bucket = 'include'", j=e["job"])[0]["n"] == 1  # 섹션은 포함
    assert _mpatch(e, e["m1"], {"action": "exclude", "revision": 0}).status_code == 200
    assert _mpatch(e, e["m4"], {"action": "exclude", "revision": 0}).status_code == 200  # 마지막 포함 모듈도 제외 가능
    r = e["c"].post(f"/v1/jobs/{e['job']}/confirm", json={"acknowledgedWarnings": []})
    assert r.status_code == 409 and _err(r)["code"] == "ALL_SECTIONS_EXCLUDED"
    assert _err(r)["message"] == "all A+ modules are excluded"  # 섹션 판정이 아니라 모듈 판정에서 걸렸다
    assert _q("SELECT current_step, status FROM job WHERE id = :j", j=e["job"])[0] == {"current_step": "N5", "status": "review"}


def test_idempotent_replay_and_key_reuse(mod_env):
    e = mod_env
    key = uuid.uuid4().hex
    first = _mpatch(e, e["m1"], {"action": "exclude", "revision": 0}, key=key)
    again = _mpatch(e, e["m1"], {"action": "exclude", "revision": 0}, key=key)
    assert again.status_code == 200 and again.headers.get("Idempotent-Replayed") == "true" and again.json() == first.json()
    assert _mod(e["m1"])["revision"] == 1  # 재생은 다시 적용하지 않는다
    other = _mpatch(e, e["m1"], {"action": "restore", "revision": 1}, key=key)
    assert other.status_code == 409 and _err(other)["code"] == "DUPLICATE" and _err(other)["details"]["reason"] == "idempotency_key_reused"
    # 같은 상태 요청도 멱등 기록 대상이다
    k2 = uuid.uuid4().hex
    s1 = _mpatch(e, e["m4"], {"action": "restore", "revision": 0}, key=k2)
    s2 = _mpatch(e, e["m4"], {"action": "restore", "revision": 0}, key=k2)
    assert s2.headers.get("Idempotent-Replayed") == "true" and s2.json() == s1.json()


def test_state_target_and_format_errors(mod_env):
    e = mod_env
    other, ob, _ = _seller()
    ojob = _job(other, ob)
    _, oids = _result(ojob, [(1, [])])
    assert _mpatch(e, oids[1]["module"], {"action": "exclude", "revision": 0}).status_code == 404  # 남의 작업 모듈
    assert _mpatch(e, 999999999, {"action": "exclude", "revision": 0}).status_code == 404
    for bad in ({"action": "exclude"}, {"revision": 0}, {"action": "hide", "revision": 0}, {"action": "exclude", "revision": 0, "x": 1},
                {"action": "exclude", "revision": "0"}, {"action": "exclude", "revision": 0.5}, {"action": "exclude", "revision": None}):
        r = _mpatch(e, e["m1"], bad)
        assert r.status_code == 422, (bad, r.text)
    assert _mod(e["m1"])["revision"] == 0
    _q("UPDATE job SET current_step = 'N6' WHERE id = :j", j=e["job"])
    r = _mpatch(e, e["m1"], {"action": "exclude", "revision": 0})
    assert r.status_code == 409 and _err(r)["code"] == "INVALID_STATE" and _err(r)["details"]["reason"] == "job_not_editable"
    assert _mod(e["m1"])["bucket"] == "include"
