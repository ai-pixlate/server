"""A+ 자동 조판 어댑터(app/flows/aplus_typeset.py) ↔ 실제 AI `pipeline/aplus/typeset.adjust_module` 연결 시험(가짜 측정기).

`adjust_module` 은 origin/develop(bf0a90c)에만 있고 이 브랜치 기준 판에는 없다 — 모듈이 없으면 건너뛴다(develop 병합 뒤 그대로 돈다).
가짜 측정기는 FE 측정 결과 모양(`ok` · `overflow` · `ink`)만 흉내 낸다: 한 줄 · 글자 폭 = fontSizePx × fontScale × 0.6.
측정 알고리즘을 만드는 것이 아니라 어댑터가 AI 의 블록 · 측정 결과를 글 칸 경로로 바르게 잇는지와, 실패를 정상으로 채우지 않는지를 본다.
"""
from __future__ import annotations

import pytest

typeset = pytest.importorskip("pipeline.aplus.typeset", reason="adjust_module 은 origin/develop 에만 있다(이 브랜치 기준 판에 없음)")

CFG = {"aplus_typeset": {"margin_x": 20}}
STYLE = {"fontFamily": "Noto Sans", "fontWeight": 400, "fontSizePx": 20, "fontScale": 1.0, "fontColor": "#000000",
         "align": "left", "letterSpacingEm": 0, "lineHeightRatio": 1.2}


def _fe_like(trial):
    box, st = trial["box"], trial["style"]
    size = st["fontSizePx"] * st["fontScale"]
    ink = {"left": box["x"], "top": box["y"], "right": box["x"] + len(trial["text"]) * size * 0.6, "bottom": box["y"] + size}
    right = ink["right"] > box["x"] + box["w"]
    return {"ok": True, "ink": ink, "overflow": {"left": False, "right": right, "top": False, "bottom": False, "any": right},
            "lines": [{"text": trial["text"], "ink": ink}], "fontPx": size}


def _module():
    from pipeline.types import AplusModule

    return AplusModule.model_validate({
        "template": "1A", "layout": "default", "mirror": False,
        "label": {"text": "BRAND", "origin_block_keys": []},
        "headline": {"text": "A headline that is too long", "origin_block_keys": ["blk_1"]},
        "body": {"text": "Short body", "origin_block_keys": ["blk_2"]},
    })


def test_adjust_module_through_adapter_keeps_status_and_failure():
    from app.flows.aplus_typeset import NOT_MEASURED, make_measurer, outcome_by_field, system_by_field
    from pipeline.aplus.spec import load_spec

    calls = []

    def measure_fields(section, trials):
        calls.append((section["key"], [t["fieldPath"] for t in trials]))
        # label 은 FE 응답에서 빠진다(측정 결과 없음) — 어댑터가 실패로 넘겨야 한다
        return {t["fieldPath"]: _fe_like(t) for t in trials if t["fieldPath"] != "label"}

    layout = {"label": {"box": {"x": 40, "y": 30, "w": 200, "h": 30}, "style": STYLE},
              "headline": {"box": {"x": 40, "y": 80, "w": 200, "h": 30}, "style": STYLE},   # 27자 × 12px = 324 > 200 → 오른쪽 넘침
              "body": {"box": {"x": 40, "y": 140, "w": 300, "h": 30}, "style": STYLE}}     # 10자 × 12px = 120 ≤ 300
    graphics = [{"kind": "photo", "box": {"x": 600, "y": 0, "w": 370, "h": 300}, "name": "image"}]
    res = typeset.adjust_module(_module(), layout, graphics, make_measurer(measure_fields), load_spec(), CFG, slot=1)

    # 측정기에는 글 칸 경로만 간다(사진 · 경계 띠는 측정 대상이 아니다) · 섹션 키는 AI 가 정한다
    assert {p for _, paths in calls for p in paths} == {"label", "headline", "body"}
    assert {k for k, _ in calls} == {"aplus/slot1/1A"}

    got = outcome_by_field(res)
    assert set(got) == {"label", "headline", "body"}
    assert (got["label"].status, got["label"].reason, got["label"].measure_failures) == ("measure_failed", NOT_MEASURED, ("before",))
    assert (got["body"].status, got["body"].system, got["body"].measure_failures) == ("not_needed", None, ())
    h = got["headline"]
    assert h.status == "resolved" and h.measure_failures == ()
    assert h.system is not None and h.system["box"]["w"] > 200 and h.system["box"]["x"] == 40  # 왼쪽 정렬 → 오른쪽으로 넓힘
    assert h.system["box"]["x"] + h.system["box"]["w"] <= 600  # 사진(장애물) 앞에서 멈춘다
    sysmap = system_by_field(res)
    assert sysmap["label"] is None and sysmap["body"] is None and sysmap["headline"] == h.system  # 적용값만으로는 둘을 구분할 수 없다


def test_adjust_module_all_measure_missing_never_resolves():
    """FE 가 아무 칸도 재지 못하면 어느 칸도 해소 · 조정 불필요로 보고되지 않는다."""
    from app.flows.aplus_typeset import make_measurer, outcome_by_field
    from pipeline.aplus.spec import load_spec

    layout = {"label": {"box": {"x": 40, "y": 30, "w": 200, "h": 30}, "style": STYLE},
              "headline": {"box": {"x": 40, "y": 80, "w": 200, "h": 30}, "style": STYLE},
              "body": {"box": {"x": 40, "y": 140, "w": 300, "h": 30}, "style": STYLE}}
    res = typeset.adjust_module(_module(), layout, [], make_measurer(lambda s, t: {}), load_spec(), CFG, slot=2)
    got = outcome_by_field(res)
    assert {o.status for o in got.values()} == {"measure_failed"}
    assert all(o.system is None and o.measure_failures == ("before",) for o in got.values())
