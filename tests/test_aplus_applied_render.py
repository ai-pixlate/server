"""B5 — A+ 렌더 입력 · 측정 판정이 서버 합성 적용값을 쓴다(FE 12-04 합의: 내부 렌더 `layoutAdjust` = 서버 합성 적용값).

항목별 셀러 → 자동(system) → 기본(바꿔 넣기 · 곱하지 않음) · 줄바꿈 적용이면 렌더 문구만 개행을 푼다(저장 문구 그대로).
측정(aplus_render)과 N6 A+ 최종 렌더(request_with_files)가 같은 요청 함수(render_request → applied_input)를 쓴다.
판정 기대값도 같은 적용값이다 — FE 가 자동 상자 · 배율을 그리지 않았으면 적용으로 보지 않는다(입력 불일치 · 채택 불가).
FE 가 자동 조정값을 실제로 받는지는 이 시험이 보지 않는다(브라우저 세션 대역 · 응답은 시험이 만든다 — 실제 FE 검증은 별도).

AR1 요청: 자동 상자 · 배율 · 줄바꿈 → 요청 layoutAdjust = 자동 값 · 렌더 문구 = 개행 풀림 · 저장 문구 그대로
AR2 요청: 셀러 상자가 자동 상자를 대신 · 배율은 자동 / 셀러 1.0 이 자동 배율을 대신 / 값 없음 → null · 문구 그대로
AR3 판정: FE 가 자동 상자 · 배율대로 그림 → 채택 가능 / 기본 상자로 그림 → 입력 불일치(seller_box) · 채택 불가
AR4 최종 렌더 요청(request_with_files)도 같은 적용값 · 렌더 문구
"""
from __future__ import annotations

import json

from app import layout_adjust as layout
from app.flows import aplus_render
from tests.exec_db import requires_db
from tests.test_aplus_render_measure import (PIN, _attempts, _measure_payload, _measures, _real_crop, _run_measure, _save,  # noqa: F401
                                             mjob, pinned)
from tests.test_n1_job_contract import _q, dburl, env  # noqa: F401 — 픽스처 재사용

pytestmark = requires_db

SYS_BOX = {"x": 56, "y": 124, "w": 340, "h": 100}
SELLER_BOX = {"x": 70, "y": 120, "w": 360, "h": 100}


def _set(slot, state, text=None):
    _q("UPDATE aplus_text_slot SET layout_adjust = CAST(:a AS jsonb) WHERE id = :t", a=json.dumps(layout.dump(state)), t=slot)
    if text is not None:
        _q("UPDATE aplus_text_slot SET text = :x WHERE id = :t", x=text, t=slot)


def _req_texts(e, module):
    from app import db as app_db

    with app_db.SessionLocal() as db:
        req = aplus_render.render_request(db, e["job"], module, PIN, lambda k: "https://img.test/" + k)
    return {t["textSlotId"]: t for t in req["texts"]}


# AR1
def test_request_carries_auto_box_scale_and_render_text(mjob, pinned):
    e = mjob
    _set(e["b1"], layout.LayoutState(system={"layout_bbox": SYS_BOX, "font_scale": 0.9, "line_break_applied": True}),
         text="첫 줄\n둘째 줄")
    t = _req_texts(e, e["m1"])[e["b1"]]
    assert t["layoutAdjust"] == {"box": SYS_BOX, "fontScale": 0.9}
    assert t["text"] == "첫 줄 둘째 줄"
    assert _q("SELECT text FROM aplus_text_slot WHERE id = :t", t=e["b1"])[0]["text"] == "첫 줄\n둘째 줄"  # 저장 문구 그대로


# AR2
def test_request_seller_replaces_auto_per_item(mjob, pinned):
    e = mjob
    system = {"layout_bbox": SYS_BOX, "font_scale": 0.9, "line_break_applied": False}
    _set(e["b1"], layout.LayoutState(user_box=SELLER_BOX, system=system), text="a\nb")
    t = _req_texts(e, e["m1"])[e["b1"]]
    assert t["layoutAdjust"] == {"box": SELLER_BOX, "fontScale": 0.9} and t["text"] == "a\nb"  # 줄바꿈 미적용 — 문구 그대로
    _set(e["b1"], layout.LayoutState(user_scale=1.0, system=system))
    assert _req_texts(e, e["m1"])[e["b1"]]["layoutAdjust"] == {"box": SYS_BOX, "fontScale": 1.0}  # 셀러 1.0 = 기본 크기 고정
    _set(e["b1"], layout.EMPTY)
    assert _req_texts(e, e["m1"])[e["b1"]]["layoutAdjust"] is None
    _set(e["b1"], layout.LayoutState(system={"font_scale": 0.85}))
    assert _req_texts(e, e["m1"])[e["b1"]]["layoutAdjust"] == {"box": None, "fontScale": 0.85}  # 상자는 기본(null)


# AR5 — 4B 라벨(③ Q-③-1 — AI 동의 12-05 · FE 동의 12-05): pill 칸 개행만 바꾼 자동 조판은 system 상자 = 입력 기본 상자 · 배율 1 이다.
# FE 는 기본 상자 · 배율(null 또는 1)과 **정확히 같은** 값을 「배치 조정 없음」으로 받고 실제 미지원 조정만 거절한다. 그 비교가 성립하려면
# BE 가 저장한 AI 값을 바꾸지 않고 그대로 넘겨야 한다 — 반올림 · 정수화 · 허용 오차(M6 좌표 오차 포함) · 기본값으로 맞추기 · 1 → null 없음.
def test_label_default_equal_system_values_pass_through_exactly(mjob, pinned):
    e = mjob
    default_box = {"x": 56.25, "y": 123.875, "w": 340.5, "h": 99.9375}  # AI 입력 상자 그대로(실수 — 정수가 아닌 값으로 반올림 여부를 본다)
    _set(e["b1"], layout.LayoutState(system={"layout_bbox": dict(default_box), "font_scale": 1.0, "line_break_applied": True}),
         text="NEW\nARRIVAL")
    t = _req_texts(e, e["m1"])[e["b1"]]
    assert t["layoutAdjust"] == {"box": default_box, "fontScale": 1.0} and t["text"] == "NEW ARRIVAL"
    assert all(type(v) is float for v in t["layoutAdjust"]["box"].values()) and type(t["layoutAdjust"]["fontScale"]) is float
    near = dict(default_box, x=56.2500001)  # 기본 상자와 아주 조금 다른 값도 BE 가 기본값으로 맞추지 않는다(판단은 FE 정확 일치)
    _set(e["b1"], layout.LayoutState(system={"layout_bbox": near, "font_scale": 1.0, "line_break_applied": True}))
    assert _req_texts(e, e["m1"])[e["b1"]]["layoutAdjust"] == {"box": near, "fontScale": 1.0}


# AR3
def test_judgement_expects_auto_values(mjob, pinned):
    e = mjob
    _set(e["b1"], layout.LayoutState(system={"layout_bbox": SYS_BOX, "font_scale": 0.9}))
    _save(e, e["h1"], "one", 1)
    p = _measure_payload(e)
    p["response"]["texts"][1].update(appliedBox=dict(SYS_BOX), judgeBox=dict(SYS_BOX), baseFontSizePx=16, appliedFontSizePx=14.4)
    out, _ = _run_measure(_attempts(e, e["m1"])[-1]["id"], p)
    ms = _measures(e["m1"])[-1]
    body = ms["result"]["texts"]["body"]
    assert out.status == "done" and ms["complete"] and ms["adoptable"], ms["result"]
    assert (body["seller_box_matches"], body["seller_scale_matches"]) == (True, True)
    # FE 가 자동 상자를 그리지 않고 기본 상자로 그림 — 적용으로 보지 않는다
    _save(e, e["h1"], "two", 2)
    p = _measure_payload(e)
    p["response"]["texts"][1].update(baseFontSizePx=16, appliedFontSizePx=14.4)
    _run_measure(_attempts(e, e["m1"])[-1]["id"], p)
    ms = _measures(e["m1"])[-1]
    assert ms["complete"] and not ms["adoptable"] and "seller_box:body" in ms["result"]["input_mismatches"]


# AR4
def test_final_render_request_uses_same_applied_values(mjob, pinned, env):
    from app import db as app_db

    e = mjob
    _real_crop(e, env)
    _set(e["h1"], layout.LayoutState(user_scale=1.1, system={"layout_bbox": SYS_BOX, "font_scale": 0.9, "line_break_applied": True}),
         text="h\n1")
    with app_db.SessionLocal() as db:
        req, _files = aplus_render.request_with_files(db, e["job"], e["m1"], PIN)
    head = next(t for t in req["texts"] if t["textSlotId"] == e["h1"])
    assert head["layoutAdjust"] == {"box": SYS_BOX, "fontScale": 1.1} and head["text"] == "h 1"
