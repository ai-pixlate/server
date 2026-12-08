"""N6 최종 렌더 — 일부 섹션 실패 때 정상 섹션 보존 · 재시도에서 재사용(fix/n6-partial-render-recovery).

실제 PostgreSQL + 메모리 저장소 + 큐 대역 + 렌더 세션 대역(test_job_state_timers 와 같은 준비). 실패는 **오류 주입**이다 —
섹션 렌더 함수(downstream._render_section)를 감싸 지정한 섹션에서만 예외를 낸다(실제 GS-02 실행 아님).
표본(pipeline/samples/synthetic_01)은 원본 1장 · 포함 섹션 2개다.
「인위 상태」 표시 시험은 정상 흐름으로 만들기 어려운 상태(거절된 인계 · 바뀐 저장 바이트)를 SQL · 저장소로 직접 만든다.
수정 전 코드(develop 3bb23ed)에서는 「보존 · 재사용」 시험이 실패한다 — 실패 시도는 인계 없이 끝나 산출물이 남지 않았다.
"""
from __future__ import annotations

import io

import pytest
from PIL import Image
from sqlalchemy import text

from app import execution, html_render, typeset
from app.flows import downstream, final, review_return
from tests.exec_db import requires_db
from tests.test_job_state_timers import _q, _state, _to_n5, dburl, env  # noqa: F401 — fixture 재사용
from tests.test_n4_job_recovery import _session

pytestmark = requires_db


@pytest.fixture
def ctl(monkeypatch):
    """최종 렌더 섹션 렌더 호출 기록 · 지정 섹션 실패 주입(미리보기 렌더는 그대로)."""
    orig = downstream._render_section
    st = {"fail": set(), "calls": [], "exc": "unavailable", "hook": None}

    def wrapped(m, *a, **kw):
        if m.get("stage") == "preview":  # 최종 렌더 섹션 입력에는 stage 가 없다
            return orig(m, *a, **kw)
        sid = m["section_id"]
        st["calls"].append(sid)
        if st["hook"]:
            st["hook"](sid)
        if sid in st["fail"]:
            if st["exc"] == "unavailable":
                raise html_render.RenderUnavailable("시험 — 섹션 측정 실패")
            if st["exc"] == "style":
                raise typeset.StyleInputInvalid("시험 — 그릴 수 없는 스타일")
            raise RuntimeError("시험 — 예상 밖 오류")
        return orig(m, *a, **kw)

    monkeypatch.setattr(downstream, "_render_section", wrapped)
    return st


def _secs(job):
    return [r["id"] for r in _q("SELECT id FROM section WHERE job_id = :j AND bucket = 'include' ORDER BY source_image_id, section_order",
                                j=job)]


def _finals(job):
    return _q("SELECT id, parent_task_id, status, error_code, retry_count, max_retry, is_current FROM job_async_task "
              "WHERE job_id = :j AND stage = 'final_render' ORDER BY id", j=job)


def _handoff(att):
    return _q("SELECT id, state, outcome, payload FROM task_handoff WHERE task_id = :t ORDER BY id", t=att)


def _arts(h):
    return _q("SELECT part_key, state, sha256, verified_key FROM task_artifact WHERE handoff_id = :h ORDER BY part_key", h=h)


def _deliv(job):
    return _q("SELECT d.id, d.image_url, ds.section_id, ds.stack_offset, ds.order_no FROM deliverable d "
              "JOIN deliverable_section ds ON ds.deliverable_id = d.id WHERE d.job_id = :j ORDER BY d.id, ds.order_no", j=job)


def _confirm(env, ids):
    r = ids["c"].post(f"/v1/jobs/{ids['job']}/confirm", json={"acknowledgedWarnings": []})
    assert r.status_code == 200, r.text
    env["q"].drain()


def _rerender(env, ids, status=202):
    r = ids["c"].post(f"/v1/jobs/{ids['job']}/render")
    assert r.status_code == status, r.text
    env["q"].drain()


def _partial(env, ctl, exc="unavailable", fail_index=1):
    """N5 → 확정 → 섹션 하나(기본: 두 번째) 실패 → failed · N6. (ids, 섹션 id 목록, 실패 섹션)."""
    ids = _to_n5(env)
    secs = _secs(ids["job"])
    assert len(secs) >= 2
    bad = secs[fail_index]
    ctl["fail"], ctl["exc"] = {bad}, exc
    _confirm(env, ids)
    return ids, secs, bad


# ---- 보존(수정 전 실패) ---------------------------------------------------------------------------------------------
def test_one_failed_section_keeps_other_results_and_attempt_fails(env, ctl):
    ids, secs, bad = _partial(env, ctl)
    good = [s for s in secs if s != bad]
    assert ctl["calls"] == secs  # 실패 섹션 뒤의 · 앞의 정상 섹션도 모두 그렸다
    att = _finals(ids["job"])[-1]
    assert (att["status"], att["error_code"]) == ("failed", "RENDER_UNEXPECTED")  # 기존 오류 코드 · 재시도 여부 그대로(자동 재시도 없음)
    assert len(_finals(ids["job"])) == 1
    (h,) = _handoff(att["id"])
    assert (h["state"], h["outcome"]) == ("adopted", "failed")
    p = h["payload"]
    assert [f["section_id"] for f in p["failed_sections"]] == [bad] and p["done_sections"] == sorted(good)
    assert set(p["section_fps"]) == {str(s) for s in good}
    assert [(a["part_key"], a["state"]) for a in _arts(h["id"])] == [(f"sec_{s}", "adopted") for s in sorted(good)]
    assert _state(ids) == ("failed", "N6", "failed") and _deliv(ids["job"]) == []  # 완료 · 저장 대기로 가지 않음 · 산출물 없음
    assert ids["c"].post(f"/v1/jobs/{ids['job']}/save").status_code == 409


def test_style_invalid_section_also_does_not_stop_others(env, ctl):
    ids, secs, bad = _partial(env, ctl, exc="style", fail_index=0)
    assert ctl["calls"] == secs
    att = _finals(ids["job"])[-1]
    assert att["error_code"] == typeset.StyleInputInvalid("x").code
    (h,) = _handoff(att["id"])
    assert [a["part_key"] for a in _arts(h["id"])] == [f"sec_{s}" for s in secs if s != bad]


# ---- 재사용 · 조립(수정 전 실패) ---------------------------------------------------------------------------------------
def test_retry_renders_only_failed_section_then_assembles_all_without_gap_or_duplicate(env, ctl):
    ids, secs, bad = _partial(env, ctl)
    first = _handoff(_finals(ids["job"])[-1]["id"])[0]
    kept = {a["part_key"]: a["sha256"] for a in _arts(first["id"])}
    ctl["fail"], ctl["calls"] = set(), []
    _rerender(env, ids)  # FIN-01 [다시 시도]
    assert ctl["calls"] == [bad]  # 성공 섹션은 다시 그리지 않는다
    att = _finals(ids["job"])[-1]
    assert att["status"] == "done" and att["retry_count"] == 1
    (h,) = _handoff(att["id"])
    arts = {a["part_key"]: a["sha256"] for a in _arts(h["id"])}
    assert {k: arts[k] for k in kept} == kept  # 재사용 섹션 = 보존한 그 바이트
    d = _deliv(ids["job"])
    assert [r["section_id"] for r in d] == secs and len({r["id"] for r in d}) == 1  # 원본 1장 → 산출물 1건 · 섹션 순서대로 한 번씩
    offs = [r["stack_offset"] for r in d]
    assert offs[0] == 0 and offs == sorted(offs) and len(set(offs)) == len(offs)
    heights = [_q("SELECT height FROM task_artifact WHERE handoff_id = :h AND part_key = :p", h=h["id"], p=f"sec_{s}")[0]["height"]
               for s in secs]
    img = env["store"].get(d[0]["image_url"])
    with Image.open(io.BytesIO(img)) as im:
        assert im.height == sum(heights)
    assert _state(ids) == ("review", "N6", "awaiting_save")
    assert ids["c"].post(f"/v1/jobs/{ids['job']}/save").status_code == 200


def test_failure_remaining_is_not_completed_and_retry_limit_still_applies(env, ctl):
    ids, secs, bad = _partial(env, ctl)
    good = [s for s in secs if s != bad]
    for n in range(1, final.FINAL_MAX_RETRY + 1):
        ctl["calls"] = []
        _rerender(env, ids)
        assert ctl["calls"] == [bad]  # 정상 섹션은 재사용 · 실패 섹션만 다시
        att = _finals(ids["job"])[-1]
        assert (att["status"], att["retry_count"]) == ("failed", n)
        assert _state(ids) == ("failed", "N6", "failed") and _deliv(ids["job"]) == []
        assert [a["part_key"] for a in _arts(_handoff(att["id"])[0]["id"])] == [f"sec_{s}" for s in good]
    run = _q("SELECT status FROM job_async_task WHERE job_id = :j AND run_kind = 'final_render' AND parent_task_id IS NULL",
             j=ids["job"])
    assert [r["status"] for r in run] == ["failed"]  # 누적 한도 소진 → 실행 failed(기존 규칙)
    r = ids["c"].post(f"/v1/jobs/{ids['job']}/render")
    assert r.status_code == 409 and r.json()["error"]["code"] == "RETRY_NOT_ALLOWED"


# ---- 전체 멈춤(섹션 문제가 아닌 것) ---------------------------------------------------------------------------------
def test_unexpected_error_stops_without_rendering_rest_but_keeps_earlier(env, ctl):
    ids, secs, bad = _partial(env, ctl, exc="boom", fail_index=0)
    assert ctl["calls"] == [secs[0]]  # 예상 밖 오류는 계속 그리지 않는다
    att = _finals(ids["job"])[-1]
    assert (att["status"], att["error_code"]) == ("failed", "RENDER_UNEXPECTED")
    (h,) = _handoff(att["id"])
    assert _arts(h["id"]) == [] and "RuntimeError" in h["payload"]["message"]
    ids2, secs2, bad2 = _partial(env, ctl, exc="boom", fail_index=1)  # 뒤 섹션에서 멈추면 앞 섹션은 보존
    (h2,) = _handoff(_finals(ids2["job"])[-1]["id"])
    assert [a["part_key"] for a in _arts(h2["id"])] == [f"sec_{secs2[0]}"]


def test_render_environment_failure_stops_whole_attempt(env, ctl, monkeypatch):
    # 시작 관문(tasks._defer_render — 미리보기 · 최종 렌더 모두)은 통과하고, 렌더 도중에 환경이 망가진 경우다.
    # 처음부터 ensure_ready 를 막으면 미리보기 · 최종 렌더가 미룸(pending)으로 남아 이 분기에 오지 않는다.
    ctl["hook"] = lambda sid: monkeypatch.setattr(html_render, "ensure_ready", lambda: "시험 — FE 경로 응답 없음")
    ids, secs, bad = _partial(env, ctl, fail_index=0)
    assert ctl["calls"] == [secs[0]]
    (h,) = _handoff(_finals(ids["job"])[-1]["id"])
    assert "렌더 환경" in h["payload"]["message"] and _arts(h["id"]) == []


# ---- 입력이 바뀌면 재사용하지 않는다 -------------------------------------------------------------------------------------
def _return_n5(ids):
    db = _session()
    try:
        review_return.return_to_review(db, ids["job"], ids["seller"])
    finally:
        db.close()


def test_n5_return_reconfirm_reuses_unchanged_section_across_runs(env, ctl):
    ids, secs, bad = _partial(env, ctl)
    _return_n5(ids)
    assert _state(ids)[:2] == ("review", "N5")
    ctl["fail"], ctl["calls"] = set(), []
    _confirm(env, ids)  # 재확정 = 새 실행 — 바뀌지 않은 정상 섹션은 같은 지문 → 재사용
    assert ctl["calls"] == [bad]
    assert _state(ids) == ("review", "N6", "awaiting_save")


def test_settings_changed_after_registration_stops_even_if_all_reusable(env, ctl, monkeypatch):
    """옛 설정으로 등록된 시도를 새 설정(스타일 기본값 자료 · 글꼴) 배포 뒤 실행하는 경우 — 섹션 지문은 고정 입력 안의 값이라
    모두 재사용 후보가 있어도, 지금 환경이 고정 입력과 다르면 재사용으로 성공하지 않고 INPUT_CHANGED 로 멈춘다(그린 섹션 없음)."""
    ids, secs, bad = _partial(env, ctl)
    _return_n5(ids)
    ctl["fail"], ctl["calls"] = set(), []
    r = ids["c"].post(f"/v1/jobs/{ids['job']}/confirm", json={"acknowledgedWarnings": []})
    assert r.status_code == 200, r.text  # 새 실행 · 시도 등록(고정 입력 = 지금 설정)
    monkeypatch.setattr(typeset, "style_inputs", lambda: {"시험": "배포 뒤 바뀐 설정"})  # 실행 전에 설정이 바뀜
    env["q"].drain()
    att = _finals(ids["job"])[-1]
    assert (att["status"], att["error_code"]) == ("failed", "INPUT_CHANGED")
    assert ctl["calls"] == []  # 새로 그리지도 않았다
    (h,) = _handoff(att["id"])
    assert _arts(h["id"]) == []  # 재사용 결과를 싣지 않았다
    assert _deliv(ids["job"]) == []


def test_n5_edit_invalidates_reuse_for_changed_section(env, ctl):
    ids, secs, bad = _partial(env, ctl)
    good = [s for s in secs if s != bad][0]
    _return_n5(ids)
    blk = _q("SELECT id, revision, trans_1 FROM text_block WHERE section_id = :s AND trans_1 IS NOT NULL AND NOT is_excluded "
             "ORDER BY id LIMIT 1", s=good)[0]
    r = ids["c"].patch(f"/v1/jobs/{ids['job']}/blocks/{blk['id']}", json={"trans1": blk["trans_1"] + " edited", "revision": blk["revision"]})
    assert r.status_code == 200, r.text
    env["q"].drain()
    ctl["fail"], ctl["calls"] = set(), []
    _confirm(env, ids)
    assert sorted(ctl["calls"]) == sorted(secs)  # 고친 섹션은 다시 그린다(+ 실패했던 섹션)


def test_section_fp_changes_with_every_render_input():
    s = {"section_id": 1, "source_image_id": 1, "section_order": 1, "height": 100, "style_stage": "done",
         "background": {"key": "k", "sha256": "a" * 64, "source": "inpaint"},
         "blocks": [{"block_id": 7, "revision": 1, "role": "body", "trans_sha256": "b" * 64, "box": {"x": 1, "y": 2, "w": 3, "h": 4},
                     "style_sha256": "c" * 64}]}
    m = {"style_defaults": {"sha": "d"}, "renderer": "html-typeset/1+chromium-1", "bundle": "fe-" + "e" * 40}
    rows = {7: {"source_ko": "원문"}}
    base = final._section_fp(m, s, rows)
    assert final._section_fp(dict(m), {**s}, dict(rows)) == base

    def blk(**kw):
        return {**s, "blocks": [{**s["blocks"][0], **kw}]}

    variants = [
        (m, {**s, "background": {**s["background"], "sha256": "f" * 64}}, rows),
        (m, {**s, "background": {**s["background"], "key": "k2"}}, rows),
        (m, blk(trans_sha256="0" * 64), rows), (m, blk(style_sha256="0" * 64), rows), (m, blk(revision=2), rows),
        (m, blk(box={"x": 1, "y": 2, "w": 3, "h": 5}), rows), (m, blk(font_scale=1.1), rows),
        (m, {**s, "style_stage": "failed"}, rows),
        ({**m, "renderer": "html-typeset/2+chromium-1"}, s, rows), ({**m, "bundle": "fe-" + "1" * 40}, s, rows),
        ({**m, "style_defaults": {"sha": "x"}}, s, rows), (m, s, {7: {"source_ko": "다른 원문"}}),
    ]
    fps = [final._section_fp(*v) for v in variants]
    assert base not in fps and len(set(fps)) == len(fps)


# ---- 기존 산출물 · 늦은 결과 · 권한 상실 ---------------------------------------------------------------------------------
def test_failed_new_attempt_keeps_valid_existing_deliverable(env, ctl, monkeypatch):
    ids = _to_n5(env)
    _confirm(env, ids)
    assert ids["c"].post(f"/v1/jobs/{ids['job']}/save").status_code == 200
    before = _deliv(ids["job"])
    keys = _q("SELECT id, render_image_key FROM section WHERE job_id = :j ORDER BY id", j=ids["job"])
    # 입력이 그대로면 재렌더는 모든 섹션을 재사용해 그리지 않는다(실패가 생길 수 없다). 재사용 후보가 없는 재렌더
    # (예: 렌더 판이 바뀐 뒤)를 만들어 이번 시도가 실제로 그리다 실패하게 한다.
    monkeypatch.setattr(final, "_reusable", lambda *a, **kw: None)
    ctl["fail"] = {_secs(ids["job"])[1]}
    _rerender(env, ids)  # 저장 뒤 재렌더(기존 동작) — 이번 시도는 실패
    assert _finals(ids["job"])[-1]["status"] == "failed"
    assert _deliv(ids["job"]) == before  # 유효한 기존 산출물을 지우거나 바꾸지 않는다
    assert _q("SELECT id, render_image_key FROM section WHERE job_id = :j ORDER BY id", j=ids["job"]) == keys
    assert _state(ids)[:2] == ("done", "N6")


def test_rejected_handoff_artifacts_are_not_reused(env, ctl):
    """인위 상태: 보존한 인계를 거절 · 미채택으로 바꾼다(늦은 결과 · 시간 초과 · 대체된 시도의 인계와 같은 모양) → 재사용하지 않는다."""
    ids, secs, bad = _partial(env, ctl)
    h = _handoff(_finals(ids["job"])[-1]["id"])[0]
    from app import db as app_db

    # 채택된 인계는 가드 트리거(task_link_guard)가 상태 변경을 막는다 — 인위 상태라서 이 트랜잭션에서만 트리거를 끈다
    # (시험 DB 는 superuser 접속). 실제로는 등록 때 거절된 인계 · 미채택 산출물이 같은 모양이다.
    with app_db.engine.begin() as c:
        c.execute(text("SET LOCAL session_replication_role = replica"))
        c.execute(text("UPDATE task_artifact SET state = 'unadopted' WHERE handoff_id = :h"), {"h": h["id"]})
        c.execute(text("UPDATE task_handoff SET state = 'rejected', reject_reason = 'test' WHERE id = :h"), {"h": h["id"]})
    ctl["fail"], ctl["calls"] = set(), []
    _rerender(env, ids)
    assert ctl["calls"] == secs


def test_changed_stored_bytes_are_not_reused(env, ctl):
    """인위 상태: 보존한 섹션 바이트를 저장소에서 바꾼다 → sha256 이 채택 기록과 달라 다시 그린다."""
    ids, secs, bad = _partial(env, ctl)
    a = _arts(_handoff(_finals(ids["job"])[-1]["id"])[0]["id"])[0]
    env["store"].objects[a["verified_key"]] = b"tampered"
    ctl["fail"], ctl["calls"] = set(), []
    _rerender(env, ids)
    assert ctl["calls"] == secs and _finals(ids["job"])[-1]["status"] == "done"


def test_lease_lost_mid_render_records_nothing(env, ctl):
    """렌더 도중 권한을 잃으면(복구가 세대를 올림 — 워커 중단 · 다른 워커 인수와 같은 모양) 인계 · 산출물을 남기지 않는다."""
    ids = _to_n5(env)
    secs = _secs(ids["job"])

    def bump(sid):
        if sid == secs[1]:
            _q("UPDATE job_async_task SET lease_epoch = lease_epoch + 1 WHERE job_id = :j AND stage = 'final_render' AND is_current",
               j=ids["job"])

    ctl["hook"] = bump
    _confirm(env, ids)
    att = _finals(ids["job"])[-1]
    assert _handoff(att["id"]) == []  # 늦은 결과로도 채택 · 보존하지 않는다
    assert _q("SELECT count(*) AS n FROM task_artifact a JOIN task_handoff h ON h.id = a.handoff_id WHERE h.task_id = :t",
              t=att["id"])[0]["n"] == 0
