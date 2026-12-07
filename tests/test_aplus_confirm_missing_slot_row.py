"""필수 글 칸의 슬롯 행 자체가 없는 포함 모듈이 있으면 확정 거절(사용자 12-07 · FE 요청 · PM 11-27 4-1 「셀러가 채우거나 그 모듈을 제외한다」).

- 응답: reason 없는 409 `INVALID_STATE`(details 없음) — 가리킬 슬롯 id 가 없어 A7 `textSlotIds` 를 쓰지 않는다(모듈 id · 없는 id 를 넣지 않음).
  새 응답 필드 없음 · 확정 거절 조건 추가. FE 는 일반 상태 오류로 A+ 결과를 재조회해 C안의 누락 모듈 · 제외 안내를 보인다.
- 행은 있고 문구가 빈 칸은 기존 A7(`aplus_required_slots_empty`)이 먼저다.
- 제외 모듈은 보지 않는다(복원하면 다시 본다). 항목 칸은 이미 있는 항목 번호(텍스트 · 이미지 칸 · 항목 색 행)만 본다 — 없는 항목을 만들지 않고,
  항목 수 부족 · 이미지 · 배치 오류 · 모듈 state 로는 막지 않는다.
- job 101(dev) 은 건드리지 않는다 — 같은 모양(1A 포함 · headline 행 없음 · label · body · 이미지 칸 있음)을 고정 fixture 로 만든다.
"""
from __future__ import annotations

import pytest

from tests.exec_db import requires_db
from tests.test_aplus_confirm_required_slot import _confirm, _pin, _set, _step, _template, reach  # noqa: F401 — 픽스처 재사용
from tests.test_aplus_result_contract import _blocks, _err, _job, _result
from tests.test_n1_job_contract import _q, _seller, dburl, env  # noqa: F401 — 픽스처 재사용

pytestmark = requires_db


def _missing(job_id):
    from app import db as app_db
    from app.flows.aplus_result import missing_required_text_rows

    with app_db.SessionLocal() as db:
        return missing_required_text_rows(db, job_id)


def _image(module_id, field_path, item_index):
    """이미지 칸 행(필수 열만 · 저장소 파일 없음 — 확정 판정은 파일을 읽지 않는다)."""
    return _q("INSERT INTO aplus_image_slot (module_id, field, item_index, field_path, source_section_id, crop_bbox, ai_fit, cutout_requested, "
              "crop_source, crop_key, crop_sha256, crop_width, crop_height, cutout_status) VALUES (:m, 'image', :ix, :p, 1, "
              "CAST('{\"x\": 0, \"y\": 0, \"w\": 40, \"h\": 30}' AS jsonb), 'cover', false, 'erased', 't-key', :s, 40, 30, 'none') RETURNING id",
              m=module_id, ix=item_index, p=field_path, s="0" * 64)[0]["id"]


def _tasks(job_id):
    return _q("SELECT count(*) AS n FROM job_async_task WHERE job_id = :j", j=job_id)[0]["n"]


def _assert_row_missing_rejected(e, before_tasks):
    """reason 없는 409 INVALID_STATE · details 없음 · 렌더 시작 전(N6 시도 미생성) · 작업 N5/review 그대로."""
    r = _confirm(e)  # reach 픽스처 — 확정 검사를 지나면 _ReachedRender 로 멈추므로, 409 응답이면 렌더 시작에 닿지 않은 것이다
    assert r.status_code == 409, r.text
    err = _err(r)
    assert err["code"] == "INVALID_STATE"
    assert not (err.get("details") or {}), err  # reason · textSlotIds 없음(모듈 id 를 넣지 않음)
    assert _step(e["job"]) == {"current_step": "N5", "status": "review"}
    assert _tasks(e["job"]) == before_tasks  # 최종 렌더 실행 · 시도 없음


def _passes(e):
    from tests.test_aplus_confirm_required_slot import _confirm_passes

    _confirm_passes(e)


@pytest.fixture
def menv(env):
    """job 101 형태 고정 fixture: 1번 = 1A 포함 · 필수 headline 행 없음(label · body · 이미지 칸 있음) / 4번 = 6A 정상(headline · 항목 0 · 1 title)."""
    c, brand, _ = _seller()
    jid = _job(c, brand)
    b1, b2 = _blocks(jid)
    _, ids = _result(jid, [
        (1, [("label", None, "label", "BRAND", [b1]), ("body", None, "body", "body text", [b1])]),
        (4, [("headline", None, "headline", "h4", [b2]), ("title", 0, "items[0].title", "t0", [b2]), ("title", 1, "items[1].title", "t1", [b2])]),
    ])
    _image(ids[1]["module"], "image", None)
    _template(ids[4]["module"], "6A")
    _q("UPDATE aplus_module SET state = 'error' WHERE id = :m", m=ids[1]["module"])
    _pin(jid)
    return {"c": c, "job": jid, "ids": ids}


# ── M1 · M2 · M3 — 행 누락 거절 · 제외 통과 · 복원 재차단 ───────────────────────────────
def test_m1_job101_shape_rejected_without_details_and_no_render(menv, reach):
    e = menv
    assert _missing(e["job"]) == [e["ids"][1]["module"]]
    _assert_row_missing_rejected(e, _tasks(e["job"]))
    assert _q("SELECT count(*) AS n FROM aplus_text_slot WHERE module_id = :m", m=e["ids"][1]["module"])[0]["n"] == 2  # 행을 만들지 않음


def test_m2_m3_exclude_passes_restore_blocks_again(menv, reach):
    e = menv
    m1 = e["ids"][1]["module"]
    r = e["c"].patch(f"/v1/jobs/{e['job']}/aplus/modules/{m1}", json={"action": "exclude", "revision": 0})
    assert r.status_code == 200, r.text
    assert _missing(e["job"]) == []
    _passes(e)
    r = e["c"].patch(f"/v1/jobs/{e['job']}/aplus/modules/{m1}", json={"action": "restore", "revision": 1})
    assert r.status_code == 200, r.text
    assert _missing(e["job"]) == [m1]
    _assert_row_missing_rejected(e, _tasks(e["job"]))


# ── M4 · M5 · M6 — 정상 · 기존 A7 유지 · A7 먼저 ───────────────────────────────────────
def test_m4_all_required_rows_present_passes(menv, reach):
    e = menv
    _q("INSERT INTO aplus_text_slot (module_id, field, item_index, field_path, text, text_origin, source_block_ids, revision) "
       "VALUES (:m, 'headline', NULL, 'headline', 'Filled', 't-origin', '{}', 1)", m=e["ids"][1]["module"])
    assert _missing(e["job"]) == []
    _passes(e)


def test_m5_row_present_but_blank_keeps_a7(menv):
    e = menv
    hid = _q("INSERT INTO aplus_text_slot (module_id, field, item_index, field_path, text, text_origin, source_block_ids, revision) "
             "VALUES (:m, 'headline', NULL, 'headline', '', 't-origin', '{}', 1) RETURNING id", m=e["ids"][1]["module"])[0]["id"]
    assert _missing(e["job"]) == []  # 행이 있으면 이 판정 대상이 아니다
    r = _confirm(e)
    assert r.status_code == 409, r.text
    assert _err(r)["details"] == {"reason": "aplus_required_slots_empty", "textSlotIds": [hid]}


def test_m6_a7_first_then_row_missing_then_exclude_passes(menv, reach):
    e = menv
    sid = e["ids"][4]["headline"]
    _set(sid, "")
    r = _confirm(e)  # 두 가지가 함께면 A7 응답(행 있는 빈 칸) — 기존 응답 그대로
    assert r.status_code == 409 and _err(r)["details"] == {"reason": "aplus_required_slots_empty", "textSlotIds": [sid]}, r.text
    _set(sid, "h4")
    _assert_row_missing_rejected(e, _tasks(e["job"]))
    r = e["c"].patch(f"/v1/jobs/{e['job']}/aplus/modules/{e['ids'][1]['module']}", json={"action": "exclude", "revision": 0})
    assert r.status_code == 200, r.text
    _passes(e)


# ── M7 · M8 — 항목: 있는 항목만 · 텍스트 · 이미지 · 색 행에서 번호를 모은다 · 없는 항목은 만들지 않는다 ─────────────
def test_m7_item_known_only_by_image_row_missing_title_rejected(menv, reach):
    """4B 항목 required [title, image] — 항목 2 는 이미지 칸 행으로만 있고 title 행이 없다 → 거절."""
    e = menv
    m4 = e["ids"][4]["module"]
    _template(m4, "4B")
    _image(m4, "items[0].image", 0)
    _image(m4, "items[1].image", 1)
    assert _missing(e["job"]) == [e["ids"][1]["module"]]
    _q("INSERT INTO aplus_text_slot (module_id, field, item_index, field_path, text, text_origin, source_block_ids, revision) "
       "VALUES (:m, 'headline', NULL, 'headline', 'h1', 't-origin', '{}', 1)", m=e["ids"][1]["module"])  # 1번은 정상으로
    assert _missing(e["job"]) == []
    _image(m4, "items[2].image", 2)
    assert _missing(e["job"]) == [m4]
    _assert_row_missing_rejected(e, _tasks(e["job"]))


def test_m7_item_known_only_by_color_row_counts(menv):
    """항목 번호 모으기 경로 확인 — 색 행으로만 있는 항목도 「있는 항목」이다(실제 색은 5A 에만 있으나 경로 검증을 위해 6A 모듈에 둔다)."""
    e = menv
    m4 = e["ids"][4]["module"]
    _q("INSERT INTO aplus_text_slot (module_id, field, item_index, field_path, text, text_origin, source_block_ids, revision) "
       "VALUES (:m, 'headline', NULL, 'headline', 'h1', 't-origin', '{}', 1)", m=e["ids"][1]["module"])
    assert _missing(e["job"]) == []
    _q("INSERT INTO aplus_item_color (module_id, item_index, color) VALUES (:m, 2, '#ABCDEF')", m=m4)
    assert _missing(e["job"]) == [m4]


def test_m8_missing_items_not_invented_item_count_not_blocked(menv, reach):
    """6A 항목이 하나뿐(최소 2 위반)이어도 있는 항목의 행이 다 있으면 이 판정으로 막지 않는다 — 없는 항목 1 을 만들어 보지 않는다."""
    e = menv
    _q("DELETE FROM aplus_text_slot WHERE id = :t", t=e["ids"][4]["items[1].title"])
    _q("INSERT INTO aplus_text_slot (module_id, field, item_index, field_path, text, text_origin, source_block_ids, revision) "
       "VALUES (:m, 'headline', NULL, 'headline', 'h1', 't-origin', '{}', 1)", m=e["ids"][1]["module"])
    assert _missing(e["job"]) == []
    _passes(e)


# ── M9 — 선택 칸 · 5A 색|이미지 · 규격에 없는 템플릿 · 배치 · state 로 넓히지 않음 ───────────────────────
def test_m9_optional_swatch_unknown_template_layout_state_not_blocked(menv):
    e = menv
    m1, m4 = e["ids"][1]["module"], e["ids"][4]["module"]
    _q("INSERT INTO aplus_text_slot (module_id, field, item_index, field_path, text, text_origin, source_block_ids, revision) "
       "VALUES (:m, 'headline', NULL, 'headline', 'h1', 't-origin', '{}', 1)", m=m1)
    _q("DELETE FROM aplus_text_slot WHERE module_id = :m AND field IN ('label', 'body')", m=m1)  # 1A 선택 칸 없음
    _q("DELETE FROM aplus_image_slot WHERE module_id = :m", m=m1)  # 필수 이미지 칸 없음 — 이미지 정책은 이 판정 밖
    _template(m1, "1A", "zigzag")  # 1A 에 없는 배치 — 배치 정책도 밖
    assert _missing(e["job"]) == []
    _template(m4, "5A")  # 5A: headline 선택 · 항목 required 'color|image' — 항목 title 행이 없어도 필수 글 칸이 아니다
    _q("DELETE FROM aplus_text_slot WHERE module_id = :m", m=m4)
    _q("INSERT INTO aplus_item_color (module_id, item_index, color) VALUES (:m, 0, '#ABCDEF'), (:m, 1, '#123456')", m=m4)
    assert _missing(e["job"]) == []
    _template(m4, "ZZ")  # 규격에 없는 템플릿은 필수라고 추측하지 않는다
    assert _missing(e["job"]) == []


# ── M10 · M11 — 판정 근거 없음 · 원본 작업은 기존 그대로 ─────────────────────────────────
def test_m10_no_pin_keeps_basis_rejection(env):
    from app.flows.aplus_result import RequiredSlotBasisMissing

    c, brand, _ = _seller()
    jid = _job(c, brand)
    b1, _ = _blocks(jid)
    _result(jid, [(1, [("label", None, "label", "x", [b1])])])  # headline 행 없음 + 판 고정 없음
    with pytest.raises(RequiredSlotBasisMissing):
        _missing(jid)
    r = _confirm({"c": c, "job": jid})
    assert r.status_code == 409 and _err(r)["code"] == "INVALID_STATE" and not (_err(r).get("details") or {}), r.text


def test_m11_original_job_unaffected(env, monkeypatch, reach):
    from app.flows import aplus_pin

    c, brand, _ = _seller()
    jid = _job(c, brand)
    _blocks(jid)
    monkeypatch.setattr(aplus_pin, "job_pin", lambda *a, **k: (_ for _ in ()).throw(AssertionError("원본 작업에서 판 고정을 읽었다")))
    assert _missing(jid) == []
    _passes({"c": c, "job": jid})


# ── 동시성 — 슬롯 저장 · 모듈 제외/복원과 같은 작업 행 잠금 아래에서 판정한다 ─────────────────────
def test_row_check_runs_under_job_lock(menv, monkeypatch):
    from app import execution
    from app.flows import aplus_result

    order: list[str] = []
    real_lock, real_check = execution.lock_job, aplus_result.missing_required_text_rows

    def lock(db, job_id):
        order.append("lock")
        return real_lock(db, job_id)

    def check(db, job_id):
        order.append("check")
        return real_check(db, job_id)

    monkeypatch.setattr(execution, "lock_job", lock)
    monkeypatch.setattr(aplus_result, "missing_required_text_rows", check)
    r = _confirm(menv)
    assert r.status_code == 409, r.text
    assert "check" in order and order.index("lock") < order.index("check")  # 판정은 작업 행 잠금(FOR UPDATE — 슬롯 PATCH · 모듈 제외/복원과 같은 잠금) 뒤
