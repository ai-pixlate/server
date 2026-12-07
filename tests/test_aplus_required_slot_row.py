"""빠진 필수 글 칸 → 빈 슬롯 저장(README 7.9 ① PM 11-27 4-1 「필수 슬롯이 빠진 모듈은 자동으로 빼지 않고 N5에 보인다 — 셀러가 채우거나 제외」).

dev job 101(12-07): 7칸 구성이 headline 없는 1A 를 만들었고(errors 「필수 칸 없음: headline」) BE 가 그 칸의 슬롯 행 없이 저장 → FE 는 그 모듈을
그리지 못해 숨기고 · 확정은 통과 · N6 최종 렌더가 규격 오류(APLUS_RENDER_SPEC_ERROR)로 실패했다. 셀러가 채울 슬롯이 없었다.

R1 다른 구조 오류 없이 필수 글 칸만 빠짐 → 그 칸만 빈 슬롯(문구 "" · 출처 없음) · 값이 있는 칸 그대로 · AI errors 그대로(state 정책 불변)
R2 규격(spec)을 안 주면 전과 같음
R3 다른 구조 오류가 섞이면(필수 이미지 없음 · 배치 · 항목 수 · 항목 필수 이미지) 아무것도 만들지 않음 — 항목을 만들지 않음
R4 선택 칸(subheadline 등) · `a|b` 묶음 · 이미 값이 있는 칸은 만들지 않음
R5 있는 항목의 필수 title 만 빈 슬롯(항목 번호 그대로)
R6 채택(AplusResultHandler): 작업 판 고정이 있으면 빈 슬롯 저장 · 없으면 전과 같음(경고만)
R7 빈 슬롯 → 확정 409 A7(textSlotIds = 그 슬롯) → 셀러가 채움 → 확정 통과 → N6 최종 렌더 입력에 채운 문구 · 산출물(브라우저 세션 대역)
"""
from __future__ import annotations

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from tests.exec_db import fresh_database, requires_db, seed_job

IMG = {"section_key": "sec_1", "bbox": {"x": 0, "y": 0, "w": 100, "h": 80}, "fit": "cover"}


@pytest.fixture(scope="module")
def spec():
    from app.flows.aplus_pin import current_spec_pin, load_pinned_spec

    p = current_spec_pin()
    return load_pinned_spec(p.raw, p.sha256)


def _t(s, *keys):
    return {"text": s, "origin_block_keys": list(keys)}


def _plan(module, errors=("필수 칸 없음: headline",), template=None):
    from pipeline.types import AplusPlan

    tpl = template or module["template"]
    return AplusPlan.model_validate({
        "status": "ok", "error": None,
        "checked": {"input_fingerprint": "f" * 64, "spec_version": "aplus-spec@test", "llm_called": False},
        "slots": [{"slot": 1, "template": tpl, "why": "w", "errors": list(errors), "sources": [], "dropped": [], "flags": [],
                   "module": module}] + [{"slot": i, "template": None, "why": "w", "module": None} for i in range(2, 8)],
    })


def _job101():
    """job 101 자리 1 모양 — 1A · 사진 · label · body 있음 · headline 없음."""
    return {"template": "1A", "layout": "default", "mirror": False, "label": _t("KEY INGREDIENT"), "body": _t("Body text", "blk_12"),
            "image": dict(IMG)}


def _slots(draft):
    (m,) = draft.modules
    return [(s.field_path, s.field, s.item_index, s.text, s.source_block_ids) for s in m.texts]


# R1
def test_missing_required_headline_becomes_empty_slot_only(spec):
    from app.flows.aplus_result import draft_from_plan

    d = draft_from_plan(_plan(_job101()), spec)
    assert _slots(d) == [("label", "label", None, "KEY INGREDIENT", []), ("headline", "headline", None, "", []),
                         ("body", "body", None, "Body text", [12])]
    assert d.modules[0].errors == ("필수 칸 없음: headline",)  # AI 판정 그대로 — 공개 state 정책은 바꾸지 않는다
    assert d.omitted_positions == [2, 3, 4, 5, 6, 7]


# R2
def test_without_spec_unchanged(spec):
    from app.flows.aplus_result import draft_from_plan

    assert _slots(draft_from_plan(_plan(_job101()))) == [("label", "label", None, "KEY INGREDIENT", []), ("body", "body", None, "Body text", [12])]


# R3
@pytest.mark.parametrize("case", ["no-image", "bad-layout", "too-few-items", "item-image-missing"])
def test_other_structural_error_means_nothing_filled(spec, case):
    from app.flows.aplus_result import draft_from_plan, missing_required_text_fields

    if case == "no-image":
        module = {k: v for k, v in _job101().items() if k != "image"}
    elif case == "bad-layout":
        module = {**_job101(), "layout": "zigzag"}
    elif case == "too-few-items":  # 6A 항목 2~4 — 1개뿐이고 그 title 도 없음
        module = {"template": "6A", "layout": "default", "mirror": False, "headline": _t("H"), "items": [{"body": _t("b")}]}
    else:  # 4B 항목 필수 = title · image — 항목 image 없음 + title 없음
        module = {"template": "4B", "layout": "default", "mirror": False, "headline": _t("H"),
                  "items": [{"image": dict(IMG)}, {"title": _t("T2")}]}
    plan = _plan(module)
    assert missing_required_text_fields(plan.slots[0].module, spec) == []
    before = _slots(draft_from_plan(plan))
    assert _slots(draft_from_plan(plan, spec)) == before  # 빈 슬롯도 · 새 항목도 없음


# R4
def test_optional_or_present_fields_not_created(spec):
    from app.flows.aplus_result import draft_from_plan

    full = {**_job101(), "headline": _t("H", "blk_11")}  # 필수 칸 다 있음 — subheadline(선택)은 없음
    assert [s[0] for s in _slots(draft_from_plan(_plan(full, errors=()), spec))] == ["label", "headline", "body"]
    swatch = {"template": "5A", "layout": "default", "mirror": False,  # 항목 필수 'color|image' 는 글 칸이 아니다
              "items": [{"color": "#AABBCC"}, {"color": "#112233"}]}
    assert _slots(draft_from_plan(_plan(swatch, errors=()), spec)) == []


# R5
def test_existing_item_missing_title_gets_empty_slot_with_same_index(spec):
    from app.flows.aplus_result import draft_from_plan

    module = {"template": "6A", "layout": "default", "mirror": False, "headline": _t("H", "blk_1"),
              "items": [{"title": _t("T0", "blk_2")}, {"body": _t("B1", "blk_3")}]}
    assert _slots(draft_from_plan(_plan(module, errors=("items[1]에 title 없음",)), spec)) == [
        ("headline", "headline", None, "H", [1]), ("items[0].title", "title", 0, "T0", [2]),
        ("items[1].title", "title", 1, "", []), ("items[1].body", "body", 1, "B1", [3])]


# ── 채택 ────────────────────────────────────────────────────────────────


def _six_a_no_headline():
    """이미지 칸 없는 템플릿(채택 본문 images 불필요) — 6A · headline 없음 · 항목 2개."""
    return {"template": "6A", "layout": "default", "mirror": False,
            "items": [{"title": _t("Step one", "blk_21")}, {"title": _t("Step two", "blk_22")}]}


def _adopt_payload(module):
    from pipeline.handoff import aplus as h

    o = h.AplusStageOutcome(outcome="completed", target_count=1, result=_plan(module))
    plan = h.stage_report(o, step="plan", identity={"execution_id": "r1", "attempt_id": "a1"}, manifest={"k": "plan"}).model_dump(mode="json")
    return {"plan": plan, "compress": None}


@pytest.fixture
def adb():
    with fresh_database() as url:
        eng = create_engine(url)
        try:
            with eng.begin() as c:
                job = seed_job(c)["job"]
            yield eng, job
        finally:
            eng.dispose()


def _adopt(eng, job, *, pin):
    from app.execution import AdoptContext
    from app.flows import aplus_pin
    from app.flows.aplus_result import ResultValues
    from app.flows.aplus_stage import AplusResultHandler

    values = lambda source: ResultValues(module_state=lambda m: "error" if m.errors else "ok",  # noqa: E731
                                         text_origin=lambda m, s: "ignored", omitted_reason=lambda p: "no_material")
    with Session(eng) as db:
        if pin:
            assert aplus_pin.pin_job(db, job)
        db.execute(text("SELECT 1 FROM job WHERE id = :j FOR UPDATE"), {"j": job})
        ctx = AdoptContext(job={"id": job}, run={}, attempt={}, handoff={"payload": _adopt_payload(_six_a_no_headline())},
                           artifacts=[], adopter="t", epoch=1)
        out = AplusResultHandler(values).adopt(db, ctx)
        db.commit()
    with eng.connect() as c:
        rows = c.execute(text("SELECT ts.field_path, ts.text, ts.text_origin, ts.source_block_ids, ts.revision, m.state FROM aplus_text_slot ts "
                              "JOIN aplus_module m ON m.id = ts.module_id JOIN aplus_result r ON r.id = m.result_id "
                              "WHERE r.job_id = :j ORDER BY ts.field_path"), {"j": job}).all()
    return out, [tuple(r) for r in rows]


# R6
@requires_db
def test_adoption_with_pin_saves_empty_required_slot(adb):
    eng, job = adb
    out, rows = _adopt(eng, job, pin=True)
    assert out.status == "done"
    assert rows == [("headline", "", "composed", [], 0, "error"),
                    ("items[0].title", "Step one", "composed", [21], 0, "error"),
                    ("items[1].title", "Step two", "composed", [22], 0, "error")]


@requires_db
def test_adoption_without_pin_unchanged(adb, caplog):
    eng, job = adb
    out, rows = _adopt(eng, job, pin=False)
    assert out.status == "done"
    assert [r[0] for r in rows] == ["items[0].title", "items[1].title"]
    assert any("판 고정 없음" in r.getMessage() for r in caplog.records)


# ── 확정(A7) → 채움 → N6 ─────────────────────────────────────────────────

from tests.test_aplus_render_measure import pinned  # noqa: E402,F401 — 픽스처 재사용
from tests.test_aplus_result_contract import _blocks, _err, _job  # noqa: E402
from tests.test_n1_job_contract import _q, _seller, dburl, env  # noqa: E402,F401 — 픽스처 재사용


@pytest.fixture
def ejob(env, spec):
    """API 하네스 작업 — 실제 판 고정 + 채택과 같은 변환(draft_from_plan(plan, spec) → save_result)으로 만든 결과 판 + 하류 실행 행."""
    from app import db as app_db
    from app.flows import aplus_pin
    from app.flows.aplus_flow import result_values
    from app.flows.aplus_result import draft_from_plan, save_result, text_origin_from_compress
    from app.flows.aplus_result import ResultValues

    c, brand, seller = _seller()
    jid = _job(c, brand)
    b1, b2 = _blocks(jid)
    module = {"template": "6A", "layout": "default", "mirror": False,
              "items": [{"title": _t("Step one", f"blk_{b1}")}, {"title": _t("Step two", f"blk_{b2}")}]}
    plan = _plan(module)
    base = result_values(plan)
    values = ResultValues(module_state=base.module_state, text_origin=text_origin_from_compress(None), omitted_reason=base.omitted_reason)
    with app_db.SessionLocal() as db:
        assert aplus_pin.pin_job(db, jid)
        save_result(db, jid, draft_from_plan(plan, spec), values)
        db.commit()
    run = _q("INSERT INTO job_async_task (job_id, task_type, unit_type, unit_id, status, run_kind, run_scope, max_retry) "
             "VALUES (:j, 'translate', 'job', :j, 'running', 'downstream', CAST(:sc AS jsonb), 0) RETURNING id", j=jid,
             sc='{"section_ids": []}')[0]["id"]
    m = _q("SELECT m.id, m.state FROM aplus_module m JOIN aplus_result r ON r.id = m.result_id WHERE r.job_id = :j", j=jid)[0]
    h = _q("SELECT id, text, revision FROM aplus_text_slot WHERE module_id = :m AND field_path = 'headline'", m=m["id"])[0]
    return {"c": c, "seller": seller, "job": jid, "run": run, "module": m["id"], "state": m["state"], "headline": h}


def _walk_texts(obj):
    if isinstance(obj, dict):
        if "textSlotId" in obj and "text" in obj:
            yield obj
        for v in obj.values():
            yield from _walk_texts(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _walk_texts(v)


# R7
@requires_db
def test_empty_required_slot_blocks_confirm_then_fill_reaches_n6(ejob, pinned, env, html_render_session):
    from app.flows.aplus_result import empty_required_text_slots
    from app import db as app_db

    e = ejob
    hid = e["headline"]["id"]
    assert e["state"] == "error" and e["headline"]["text"] == "" and e["headline"]["revision"] == 0
    with app_db.SessionLocal() as db:
        assert empty_required_text_slots(db, e["job"]) == [hid]
    # 공개 조회: 그 모듈에 headline 슬롯이 빈 문구로 보인다(FE 기존 「슬롯 있는 빈 필수 칸」 경로)
    view = e["c"].get(f"/v1/jobs/{e['job']}/aplus")
    assert view.status_code == 200, view.text
    (mod,) = view.json()["modules"]
    head = [t for t in mod["texts"] if t["fieldPath"] == "headline"]
    assert len(head) == 1 and head[0]["text"] == "" and head[0]["textSlotId"] == hid and head[0]["sourceBlockIds"] == []
    # 확정 → 409 A7(합의 문자열 그대로)
    r = e["c"].post(f"/v1/jobs/{e['job']}/confirm", json={"acknowledgedWarnings": []})
    assert r.status_code == 409, r.text
    assert _err(r)["code"] == "INVALID_STATE"
    assert _err(r)["details"] == {"reason": "aplus_required_slots_empty", "textSlotIds": [hid]}
    # 셀러가 채운다(기존 슬롯 저장 API)
    p = e["c"].patch(f"/v1/jobs/{e['job']}/aplus/text-slots/{hid}", json={"revision": 0, "text": "Filled headline"})
    assert p.status_code == 200, p.text
    env["q"].drain()
    # 확정 통과 → N6 최종 렌더(브라우저 세션 대역) — 채운 문구가 렌더 요청에 실리고 산출물 1건
    r = e["c"].post(f"/v1/jobs/{e['job']}/confirm", json={"acknowledgedWarnings": []})
    assert r.status_code == 200, r.text
    env["q"].drain()
    att = _q("SELECT status, error_code, input_manifest FROM job_async_task WHERE job_id = :j AND stage = 'final_render' ORDER BY id",
             j=e["job"])
    assert [a["status"] for a in att] == ["done"], att
    assert [x["module_id"] for x in att[0]["input_manifest"]["modules"]] == [e["module"]]
    sent = [t for c in html_render_session.calls if c.get("capture") for t in _walk_texts(c["aplus"])]
    assert any(t["textSlotId"] == hid and t["text"] == "Filled headline" for t in sent), sent
    d = _q("SELECT render_status FROM deliverable WHERE job_id = :j", j=e["job"])
    assert [x["render_status"] for x in d] == ["done"]
