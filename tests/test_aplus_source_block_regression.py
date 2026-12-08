"""A+ 슬롯 저장이 원본 블록의 번역 처리를 바꾸지 않는다 — 결함 회귀(README 7.9 ③ A12 · openapi aplusTextSlotPatch 9단계).

결함(12-01 관찰): 슬롯 문구 저장이 출처 블록 block_status 를 'edited' 로 바꿔, 원본 trans_1 이 그대로인데도
번역 실패 경고(translation_failed)가 사라지고 · 경고 확인 없는 확정이 통과하고 · 번역 실패 재시도 대상에서 빠졌다.
기준(정본): A+ 슬롯 저장은 원본 블록의 번역 처리(경고 · 재시도 · 확정 확인)를 바꾸지 않는다. A+ 「사용자수정」 표시는 별도 미완료(③ A12).

재현: 번역 일부 실패로 N5 에 온 작업(tests/test_confirm_ack_task._failed_n5) + A+ 결과 판 · 모듈 · 슬롯(출처 = [번역 실패 블록, 번역 성공 블록])
+ 유효한 A+ 판 고정(필수 칸 채움) → PATCH 슬롯 문구 1회. 저장 전후를 비교한다.
"""
from __future__ import annotations

import json

import pytest
from sqlalchemy import text

from tests.exec_db import requires_db
from tests.test_confirm_ack_task import TF, _failed_n5
from tests.test_exec_downstream import _q, dburl, env  # noqa: F401

pytestmark = requires_db


@pytest.fixture
def edited_slot(env):
    """번역 실패가 있는 N5 작업 + 그 블록을 출처로 둔 A+ 슬롯. 슬롯 저장 전 관측값과 저장 함수를 준다."""
    c, job, failed_block, att, tr = _failed_n5(env)
    ok_block = _q("SELECT tb.id FROM text_block tb JOIN section s ON s.id = tb.section_id "
                  "WHERE s.job_id = :j AND tb.trans_1 IS NOT NULL ORDER BY tb.id LIMIT 1", j=job)[0]["id"]
    rid = _q("INSERT INTO aplus_result (job_id) VALUES (:j) RETURNING id", j=job)[0]["id"]
    mid = _q("INSERT INTO aplus_module (result_id, position, state, template, layout, mirror) "
             "VALUES (:r, 1, 't-state', '1A', 'default', false) RETURNING id", r=rid)[0]["id"]
    slot = _q("INSERT INTO aplus_text_slot (module_id, field, field_path, text, text_origin, source_block_ids, revision) "
              "VALUES (:m, 'headline', 'headline', 'old', 't-origin', :s, 1) RETURNING id", m=mid, s=[failed_block, ok_block])[0]["id"]
    # 유효한 A+ 판 고정(분석 시작과 같은 `aplus_pin.pin_job`) — 결과 판이 있는 작업은 A+ 필수 칸 판정 근거가 있어야 확정 검사가
    # 경고 확인 단계까지 간다(A7 · 사용자 12-04: 근거 없음 = reason 없는 409). 1A 필수 칸은 headline 하나이고 채워져 있다.
    # 판 고정 누락 차단은 tests/test_aplus_confirm_required_slot.py(test_no_pin_rejects_without_reason 등)가 따로 본다.
    _pin(job)

    def save():
        r = c.patch(f"/v1/jobs/{job}/aplus/text-slots/{slot}", json={"revision": 1, "text": "new"})
        assert r.status_code == 200, r.text
        assert r.json()["textSlot"]["edited"] is True  # 슬롯 자신의 수정 표시는 그대로 동작

    return {"c": c, "job": job, "failed": failed_block, "ok": ok_block, "att": att, "tr": tr, "save": save, "env": env}


def _pin(job_id):
    from app import db as app_db
    from app.flows import aplus_pin

    with app_db.SessionLocal() as db:
        assert aplus_pin.pin_job(db, job_id)
        db.commit()


def _block(e, block):
    b = [x for x in e["c"].get(f"/v1/jobs/{e['job']}/blocks").json() if x["id"] == block][0]
    return {"blockStatus": b["blockStatus"], "signals": sorted(s["code"] for s in b["signals"]), "trans1": b["trans1"], "revision": b["revision"]}


def _confirm_without_ack(e):
    r = e["c"].post(f"/v1/jobs/{e['job']}/confirm", json={"acknowledgedWarnings": []})
    return r.status_code, (r.json().get("error") or {}).get("details")


def _retry_plan(att_id):
    from app import db as app_db
    from app.flows.downstream import translate_retry_plan

    with app_db.SessionLocal() as db:
        att = dict(db.execute(text("SELECT * FROM job_async_task WHERE id = :i"), {"i": att_id}).mappings().first())
        if isinstance(att["input_manifest"], str):
            att["input_manifest"] = json.loads(att["input_manifest"])
        m = translate_retry_plan(db, att)["manifest"]
        db.rollback()
    return sorted(t["block_id"] for t in m["targets"]), sorted(p["block_id"] for p in m.get("preserved", []))


def test_translation_failed_warning_and_source_blocks_unchanged(edited_slot):
    e = edited_slot
    before = {b: _block(e, e[b]) for b in ("failed", "ok")}
    assert TF in before["failed"]["signals"] and before["failed"]["trans1"] is None  # 전제
    e["save"]()
    assert {b: _block(e, e[b]) for b in ("failed", "ok")} == before  # 경고 · blockStatus · trans1 · revision 모두 그대로


def test_confirm_without_ack_is_still_409(edited_slot):
    e = edited_slot
    before = _confirm_without_ack(e)
    assert before[0] == 409 and before[1]["warnings"] == [{"blockId": e["failed"], "code": TF}]  # 전제
    e["save"]()
    assert _confirm_without_ack(e) == before
    assert _q("SELECT current_step FROM job WHERE id = :j", j=e["job"])[0]["current_step"] == "N5"


def test_translate_retry_plan_keeps_targets_and_preserved(edited_slot):
    e = edited_slot
    before = _retry_plan(e["att"])
    assert e["failed"] in before[0] and e["ok"] in before[1]  # 전제: 실패 블록 = 재시도 대상 · 성공 블록 = 보존
    e["save"]()
    assert _retry_plan(e["att"]) == before


def test_translate_retry_still_adopts_failed_source_block(edited_slot):
    """원본 번역 채택: 슬롯 저장 뒤에도 번역 재시도가 실패 블록에 번역문을 채운다(자동 번역이 그 블록을 건너뛰지 않는다)."""
    e = edited_slot
    e["save"]()
    e["tr"].fail_keys = set()
    assert e["c"].post(f"/v1/jobs/{e['job']}/tasks/{e['att']}/retry").status_code == 200
    e["env"]["q"].drain()
    after = _block(e, e["failed"])
    assert after["trans1"] is not None and TF not in after["signals"]
    assert after["blockStatus"] == "machine"
