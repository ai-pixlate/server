"""A+ 생성 경로 준비 — 결과 판 저장 변환(app/flows/aplus_result.py) · 규격 판 고정(aplus_pin.py) · 자동 조판 어댑터(aplus_typeset.py).

작업 흐름(N4 A+ 단계)에는 연결되지 않은 함수 단위 시험이다. 값 이름이 미정인 공개 필드(state · textOrigin · reason — README 7.9 ③ A9)는
시험 값(`t-…`)을 넣고 그대로 저장되는지만 본다. 자동 조판은 가짜 측정기로 어댑터만 본다(AI adjust_module 은 이 브랜치 기준 판에 없다).
"""
from __future__ import annotations

import hashlib
import json

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from tests.exec_db import fresh_database, requires_db, seed_job

# ── 결과 판 저장 변환 ─────────────────────────────────────────────────


def _plan(**over):
    from pipeline.types import AplusPlan

    raw = {
        "status": "ok", "error": None,
        "checked": {"input_fingerprint": "f" * 64, "spec_version": "aplus-spec@test", "llm_called": False},
        # AplusPlan 은 1~7 칸이 순서대로 하나씩 있어야 한다(빈 칸 = template · module 없음)
        "slots": [
            {"slot": 1, "template": "1A", "why": "w", "errors": [], "sources": [], "dropped": [], "flags": [],
             "module": {"template": "1A", "layout": "default", "mirror": True,
                        "label": {"text": "GOODAL", "origin_block_keys": []},
                        "headline": {"text": "H1", "origin_block_keys": ["blk_11"]},
                        "body": {"text": "B1", "origin_block_keys": ["blk_12", "blk_13"]}}},
            {"slot": 2, "template": None, "why": "w", "module": None},
            {"slot": 3, "template": "4B", "why": "w", "errors": ["e1"], "sources": [], "dropped": [], "flags": [],
             "module": {"template": "4B", "layout": "default", "mode": "before_after", "mirror": False,
                        "headline": {"text": "H3", "origin_block_keys": ["blk_31"]},
                        "items": [{"title": {"text": "Before", "origin_block_keys": ["blk_32"]}},
                                  {"title": {"text": "After", "origin_block_keys": ["blk_33", "blk_34"]}}]}},
            {"slot": 4, "template": None, "why": "w", "module": None},
            {"slot": 5, "template": None, "why": "w", "module": None},
            {"slot": 6, "template": None, "why": "w", "module": None},
            {"slot": 7, "template": None, "why": "w", "module": None},
        ],
    }
    raw.update(over)
    return AplusPlan.model_validate(raw)


def test_draft_from_plan_maps_modules_slots_and_omitted():
    from app.flows.aplus_result import draft_from_plan

    try:
        d = draft_from_plan(_plan())
    except Exception as e:  # AplusPlan 검증 규칙이 시험 입력과 다르면 시험을 고친다(입력 모양 확인용)
        pytest.fail(f"plan 입력 모양: {e}")
    assert [m.position for m in d.modules] == [1, 3] and d.omitted_positions == [2, 4, 5, 6, 7]
    m1, m3 = d.modules
    assert (m1.template, m1.layout, m1.mode, m1.mirror, m1.errors) == ("1A", "default", None, True, ())
    assert [(s.field_path, s.field, s.item_index, s.text, s.source_block_ids) for s in m1.texts] == [
        ("label", "label", None, "GOODAL", []), ("headline", "headline", None, "H1", [11]), ("body", "body", None, "B1", [12, 13])]
    assert m3.mode == "before_after" and m3.errors == ("e1",)
    assert [(s.field_path, s.item_index, s.source_block_ids) for s in m3.texts] == [
        ("headline", None, [31]), ("items[0].title", 0, [32]), ("items[1].title", 1, [33, 34])]


def test_draft_rejects_failed_plan_and_foreign_keys():
    from app.flows.aplus_result import draft_from_plan

    with pytest.raises(ValueError):
        draft_from_plan(_plan(status="failed", slots=None, error="boom"))
    bad = _plan()
    bad.slots[0].module.headline.origin_block_keys[0] = "block-11"
    with pytest.raises(ValueError):
        draft_from_plan(bad)


@pytest.fixture(scope="module")
def db_url():
    with fresh_database() as url:
        yield url


@requires_db
def test_save_result_then_get_aplus_shape(db_url):
    from app.flows.aplus_result import AplusResultExists, ResultValues, draft_from_plan, save_result
    from app.routers.aplus import result_view

    values = ResultValues(module_state=lambda m: "t-err" if m.errors else "t-ok",
                          text_origin=lambda m, s: "t-origin", omitted_reason=lambda p: "t-reason")
    eng = create_engine(db_url)
    try:
        with eng.begin() as c:
            job = seed_job(c)["job"]
        with Session(eng) as db:
            save_result(db, job, draft_from_plan(_plan()), values)
            db.commit()
            with pytest.raises(AplusResultExists):  # 작업당 결과 판 하나(저장 불변식) — 재처리 처리는 실행 구조 몫
                save_result(db, job, draft_from_plan(_plan()), values)
            db.rollback()
            view = result_view(db, job)
    finally:
        eng.dispose()
    assert view["omittedPositions"] == [{"position": p, "reason": "t-reason"} for p in (2, 4, 5, 6, 7)]
    assert [(m["position"], m["displayOrder"], m["state"], m["template"], m["mirror"]) for m in view["modules"]] == [
        (1, 1, "t-ok", "1A", True), (3, 2, "t-err", "4B", False)]
    assert [(t["fieldPath"], t["order"], t["sourceBlockIds"], t["revision"], t["edited"], t["textOrigin"]) for t in view["modules"][0]["texts"]] == [
        ("label", 1, [], 0, False, "t-origin"), ("headline", 2, [11], 0, False, "t-origin"), ("body", 3, [12, 13], 0, False, "t-origin")]


@requires_db
def test_save_then_abort_before_commit_leaves_nothing_and_reprocess_saves(db_url):
    """채택 트랜잭션 안에서 저장한 뒤 커밋 전에 중단되면(워커 종료 · 예외) 결과 판도 함께 사라지고, 같은 실행의 재처리가 다시 저장한다."""
    from app.flows.aplus_result import ResultValues, draft_from_plan, save_result

    values = ResultValues(module_state=lambda m: "t-ok", text_origin=lambda m, s: "t-origin", omitted_reason=lambda p: "t-reason")
    eng = create_engine(db_url)
    try:
        with eng.begin() as c:
            job = seed_job(c)["job"]
        with Session(eng) as db:
            save_result(db, job, draft_from_plan(_plan()), values)
            db.rollback()  # 커밋 전 중단
            assert db.execute(text("SELECT count(*) FROM aplus_result WHERE job_id = :j"), {"j": job}).scalar() == 0
            rid = save_result(db, job, draft_from_plan(_plan()), values)  # 재처리
            db.commit()
            n = db.execute(text("SELECT count(*) FROM aplus_module WHERE result_id = :r"), {"r": rid}).scalar()
    finally:
        eng.dispose()
    assert n == 2


# ── 규격 판 고정 ──────────────────────────────────────────────────────


def test_spec_pin_matches_ai_loader_and_reloads_from_bytes(tmp_path):
    from app.flows.aplus_pin import PinnedSpecMismatch, current_spec_pin, load_pinned_spec
    from pipeline.aplus.spec import load_spec

    pin = current_spec_pin()
    ai = load_spec()
    assert (pin.version, pin.sha256) == (ai.version, ai.sha256) and hashlib.sha256(pin.raw).hexdigest() == pin.sha256
    again = load_pinned_spec(pin.raw, pin.sha256)
    assert again.version == pin.version and again.template_ids == ai.template_ids
    with pytest.raises(PinnedSpecMismatch):
        load_pinned_spec(pin.raw + b" ", pin.sha256)  # 바이트가 바뀌면 고정 판으로 쓰지 않는다(대체 없음)


def test_spec_pin_rejects_invalid_spec_bytes(tmp_path):
    from app.flows.aplus_pin import load_pinned_spec
    from pipeline.aplus.spec import AplusSpecError

    raw = json.dumps({"version": "x"}).encode()
    with pytest.raises(AplusSpecError):
        load_pinned_spec(raw, hashlib.sha256(raw).hexdigest())


_PIN_OK = {"PIXLATE_APLUS_DESIGN_VERSION": "aplus-design@2026-11-30.2", "PIXLATE_APLUS_DESIGN_SHA256": "9" * 64,
           "PIXLATE_APLUS_RENDERER_VERSION": "aplus-renderer@fe-2026-11-30.1"}  # 형식 시험 값(sha 는 실제 디자인 해시 아님)


@pytest.mark.parametrize("over,ok", [
    ({}, True),
    ({"PIXLATE_APLUS_DESIGN_SHA256": None}, False),            # 하나 빠짐 — 셋 다 쓰지 않는다
    ({"PIXLATE_APLUS_RENDERER_VERSION": ""}, False),
    ({"PIXLATE_APLUS_DESIGN_SHA256": "9" * 63}, False),       # 64자 아님
    ({"PIXLATE_APLUS_DESIGN_SHA256": "A" * 64}, False),       # 대문자
    ({"PIXLATE_APLUS_DESIGN_VERSION": "aplus design"}, False),  # 공백
    ({k: None for k in _PIN_OK}, False),                       # 배포 값 없음 = 꺼짐
])
def test_supplied_render_pin_all_three_or_none(monkeypatch, over, ok):
    from app.flows.aplus_pin import supplied_render_pin

    for k, v in {**_PIN_OK, **over}.items():
        if v is None:
            monkeypatch.delenv(k, raising=False)
        else:
            monkeypatch.setenv(k, v)
    got = supplied_render_pin()
    if ok:
        assert got == {"design_version": _PIN_OK["PIXLATE_APLUS_DESIGN_VERSION"], "design_sha256": "9" * 64,
                       "renderer_version": _PIN_OK["PIXLATE_APLUS_RENDERER_VERSION"]}
    else:
        assert got is None


# ── 자동 조판 어댑터(가짜 측정기) ─────────────────────────────────────


def test_measurer_maps_field_paths_and_never_fills_missing_as_ok():
    from app.flows.aplus_typeset import NOT_MEASURED, make_measurer

    seen = {}

    def fake(section, trials):
        seen["section"], seen["trials"] = section, trials
        return {"headline": {"ok": True, "overflow": {"any": False}}, "items[0].title": None}  # body 는 응답에서 빠짐

    measure = make_measurer(fake)
    blocks = [{"blockId": 1, "field": "headline", "text": "H", "box": {"x": 1, "y": 2, "w": 3, "h": 4}, "style": {"fontScale": 1}},
              {"blockId": 2, "field": "items[0].title", "text": "T", "box": {"x": 1, "y": 2, "w": 3, "h": 4}, "style": {"fontScale": 0.9}},
              {"blockId": 3, "field": "body", "text": "B", "box": {"x": 1, "y": 2, "w": 3, "h": 4}, "style": {"fontScale": 1}}]
    got = measure({"key": "aplus/slot1/1A"}, blocks)
    assert [t["fieldPath"] for t in seen["trials"]] == ["headline", "items[0].title", "body"]
    assert seen["trials"][1]["style"] == {"fontScale": 0.9}  # 시험 값(줄인 배율)을 그대로 넘긴다
    assert got[1] == {"ok": True, "overflow": {"any": False}}
    assert got[2] == {"ok": False, "reason": NOT_MEASURED} and got[3] == {"ok": False, "reason": NOT_MEASURED}
    with pytest.raises(ValueError):
        measure({}, blocks + [dict(blocks[0], blockId=9)])


def test_system_by_field_reads_ai_result_rows():
    from app.flows.aplus_typeset import system_by_field

    res = {"fields": {"headline": {"status": "resolved", "system": {"box": {"x": 1, "y": 2, "w": 30, "h": 4}, "fontScale": 0.95, "lineBreakApplied": True}},
                      "body": {"status": "not_needed", "system": None}}}
    assert system_by_field(res) == {"headline": {"box": {"x": 1, "y": 2, "w": 30, "h": 4}, "fontScale": 0.95, "lineBreakApplied": True},
                                    "body": None}
    assert system_by_field({}) == {}


def test_outcome_by_field_keeps_ai_status_and_failure_info():
    """system 이 똑같이 None 인 칸도 조정 불필요 · 측정 실패를 구분할 수 있어야 한다(AI 상태 · 실패 정보 보존)."""
    from app.flows.aplus_typeset import outcome_by_field, system_by_field

    box = {"x": 1, "y": 2, "w": 30, "h": 4}
    res = {"fields": {
        "label": {"status": "not_needed", "system": None, "steps": [], "measures": 0},
        "headline": {"status": "measure_failed", "system": None, "steps": [], "measures": 0, "reason": "not_measured"},
        "body": {"status": "unresolved", "system": None, "causes": ["measure_failed:timeout"], "remainingOverflow": None, "steps": [{"op": "x"}]},
        "items[0].title": {"status": "unresolved", "system": {"box": box, "fontScale": 0.9, "lineBreakApplied": False},
                           "causes": ["shrink_floor"], "remainingOverflow": {"sides": ["right"], "excessPx": {"right": 3.0}}},
        "items[1].title": {"status": "future_value", "system": None},  # AI 판이 바뀌어 모르는 값이 와도 그대로 둔다
    }}
    got = outcome_by_field(res)
    assert set(system_by_field(res)) == set(got) and system_by_field(res)["label"] is None and system_by_field(res)["headline"] is None
    assert (got["label"].status, got["label"].measure_failures) == ("not_needed", ())
    assert (got["headline"].status, got["headline"].reason, got["headline"].measure_failures) == ("measure_failed", "not_measured", ("before",))
    assert got["body"].measure_failures == ("during", "after") and got["body"].raw["steps"] == [{"op": "x"}]
    t0 = got["items[0].title"]
    assert (t0.status, t0.causes, t0.measure_failures, t0.remaining_overflow["sides"]) == ("unresolved", ("shrink_floor",), (), ["right"])
    assert t0.system == {"box": box, "fontScale": 0.9, "lineBreakApplied": False}
    assert got["items[1].title"].status == "future_value"
    res["fields"]["body"]["steps"].append("changed")  # 보존한 값은 사본이다
    assert got["body"].raw["steps"] == [{"op": "x"}]
