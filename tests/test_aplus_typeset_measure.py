"""A+ 자동 조판 측정 변환(app/flows/aplus_typeset_measure.py) 시험 — 순수 변환(DB · 브라우저 없음).

요청 · 응답 모양은 FE 제안(FE client 0142ae4 `lib/aplus/measure-contract.ts`)이며 확정 계약이 아니다. 응답 예는 FE M6 실측
자료(`m6-fe-measure.json` base-1B · A7)의 모양을 줄여 옮겼다 — 값은 시험용이고 실측 대조 결과가 아니다.
보는 것: 요청에 모든 글 칸이 실리고 시험값은 바뀐 항목만 실리는지 · FE 실패 · 제외를 넘침 없음으로 채우지 않는지 · 기본 상자가
없는 칸을 임의 상자로 채우거나 조용히 빼지 않는지 · AI `adjust_module` 과 이어 돌 때 칸 경로 · 상태가 바르게 이어지는지.
"""
from __future__ import annotations

import copy
from dataclasses import replace

import pytest

from app.flows import aplus_typeset_measure as tm

PINNED = {"spec_version": "aplus-spec@2026-11-24.3", "spec_sha256": "7bc2" * 16, "design_version": "aplus-design@2026-11-30.2",
          "design_sha256": "969b" * 16, "renderer_id": "aplus-renderer@fe-2026-11-30.1"}
H_STYLE = {"fontFamily": "Pretendard", "fontWeight": 700, "fontSizePx": 36, "fontScale": 1, "fontColor": "#222222",
           "align": "left", "letterSpacingEm": 0, "lineHeightRatio": 1.2}
B_STYLE = {"fontFamily": "Pretendard", "fontWeight": 400, "fontSizePx": 16, "fontScale": 1,
           "fontColor": "color-mix(in srgb, #222222 72%, #FFFFFF)", "align": "left", "letterSpacingEm": 0, "lineHeightRatio": 1.45}
H_BOX = {"x": 80, "y": 92, "w": 372, "h": 44}
B_BOX = {"x": 80, "y": 146, "w": 372, "h": 48}
TEXT_AREA = {"x": 56, "y": 70, "w": 420, "h": 140}
HEADLINE = "Soothing mineral care"
BODY = "Lightweight zinc formula that layers cleanly under makeup, gentle for daily use."


def _base(**kw) -> tm.ModuleBase:
    v = dict(result_id=7001, module_id=9001, slot=1, template="1B", layout="default", mode=None, mirror=False, pinned=PINNED,
             bundle_id="fe-0142ae45ff988efbf40afeb2f580096273c60a1f", canvas=(970, 300),
             texts=({"textSlotId": 100, "fieldPath": "headline", "text": HEADLINE},
                    {"textSlotId": 101, "fieldPath": "body", "text": BODY}))
    v.update(kw)
    return tm.ModuleBase(**v)


def _measured(path, sid, box, style, text, *, overflow=None):
    ov = {"left": False, "right": False, "top": False, "bottom": False, "any": False, **(overflow or {})}
    ink = {"left": box["x"] + 1, "top": box["y"] + 7, "right": box["x"] + box["w"] - 3, "bottom": box["y"] + box["h"] - 2}
    return {"textSlotId": sid, "fieldPath": path, "status": "measured", "reason": None, "detail": None, "placement": "box",
            "appliedBox": dict(box), "judgeBox": dict(box), "appliedStyle": dict(style), "renderedText": text,
            "measure": {"ok": True, "fontPx": style["fontSizePx"] * style["fontScale"],
                        "lines": [{"text": text, "rect": {"left": box["x"], "top": box["y"], "right": box["x"] + 300, "bottom": box["y"] + 40},
                                   "baselineY": box["y"] + 34, "ink": ink}],
                        "ink": ink, "overflow": ov},
            "unjudged": None, "textHeightPx": 43.1875, "fallbackGraphemes": []}


def _resp(key, texts, graphics=None):
    return {"ok": True, "requestKey": key, "moduleId": 9001, "versions": {}, "fonts": {"family": "Pretendard", "weights": [], "requestedUrls": []},
            "graphics": [{"kind": "text_area", "id": "text_area", "box": dict(TEXT_AREA)}] if graphics is None else graphics,
            "texts": texts, "ms": 44.3}


def _base_resp(key="k0"):
    return _resp(key, [_measured("headline", 100, H_BOX, H_STYLE, HEADLINE), _measured("body", 101, B_BOX, B_STYLE, BODY)])


# ── 요청 ─────────────────────────────────────────────────────────────


def test_base_request_carries_every_text_and_pins_without_images():
    req = tm.measure_request(_base(), [], "k0")
    assert req == {
        "resultId": 7001, "moduleId": 9001, "requestKey": "k0", "slot": 1, "template": "1B", "layout": "default", "mode": None,
        "mirror": False, "canvas": {"width": 970, "height": 300},
        "specVersion": PINNED["spec_version"], "specSha256": PINNED["spec_sha256"], "designVersion": PINNED["design_version"],
        "designSha256": PINNED["design_sha256"], "rendererVersion": PINNED["renderer_id"],
        "bundleId": "fe-0142ae45ff988efbf40afeb2f580096273c60a1f",
        "texts": [{"textSlotId": 100, "fieldPath": "headline", "text": HEADLINE, "trial": None},
                  {"textSlotId": 101, "fieldPath": "body", "text": BODY, "trial": None}],
    }
    assert "images" not in req  # 순수 함수는 호출자가 image_paths 를 줄 때만 싣는다(작업 흐름은 module_base 가 늘 준다)


def test_images_only_when_caller_gives_paths():
    assert tm.measure_request(_base(image_paths=("image",)), [], "k")["images"] == [{"fieldPath": "image"}]
    assert tm.measure_request(_base(image_paths=()), [], "k")["images"] == []


def test_items_only_when_caller_gives_them_and_passed_as_is():
    """요청 items[{itemIndex, color}](5A 최소 연결안 — FE c1e1382 measure-contract): 준 목록 그대로(순서 · null 색 유지) · None 이면 싣지 않는다."""
    assert "items" not in tm.measure_request(_base(), [], "k")
    items = ({"itemIndex": 0, "color": "#A1B2C3"}, {"itemIndex": 1, "color": None}, {"itemIndex": 2, "color": "#123456"})
    assert tm.measure_request(_base(items=items), [], "k")["items"] == [dict(i) for i in items]
    assert tm.measure_request(_base(items=()), [], "k")["items"] == []


def test_trial_carries_only_changed_parts_against_base():
    base = _base(base={"headline": {"box": H_BOX, "style": H_STYLE}, "body": {"box": B_BOX, "style": B_STYLE}})
    wide = {**H_BOX, "w": 400}
    scaled = {**B_STYLE, "fontScale": 0.9}
    req = tm.measure_request(base, [
        {"fieldPath": "headline", "text": HEADLINE, "box": wide, "style": H_STYLE},                   # 상자만 바뀜
        {"fieldPath": "body", "text": "Lightweight zinc formula", "box": B_BOX, "style": scaled},      # 배율 · 렌더 문구가 바뀜
    ], "k1")
    t = {x["fieldPath"]: x for x in req["texts"]}
    assert t["headline"]["trial"] == {"box": wide}
    assert t["body"]["trial"] == {"style": {**B_STYLE, "fontScale": 0.9}, "renderText": "Lightweight zinc formula"}
    assert t["body"]["text"] == BODY  # 저장 문구는 그대로 — 바뀐 렌더 문구는 renderText 로만


def test_unchanged_trial_is_null_and_untried_texts_still_sent():
    base = _base(base={"headline": {"box": H_BOX, "style": H_STYLE}, "body": {"box": B_BOX, "style": B_STYLE}})
    req = tm.measure_request(base, [{"fieldPath": "headline", "text": HEADLINE, "box": dict(H_BOX), "style": dict(H_STYLE)}], "k")
    assert [(x["fieldPath"], x["trial"]) for x in req["texts"]] == [("headline", None), ("body", None)]


def test_without_base_reference_box_and_style_are_sent_as_given():
    req = tm.measure_request(_base(), [{"fieldPath": "headline", "text": HEADLINE, "box": H_BOX, "style": H_STYLE}], "k")
    assert req["texts"][0]["trial"] == {"box": H_BOX, "style": H_STYLE}


@pytest.mark.parametrize("trials, msg", [
    ([{"fieldPath": "label", "text": "x", "box": H_BOX, "style": H_STYLE}], "모듈에 없다"),
    ([{"fieldPath": "headline", "text": "x", "box": H_BOX, "style": H_STYLE}] * 2, "두 번"),
    ([{"fieldPath": "headline", "text": "x", "box": H_BOX, "style": {k: H_STYLE[k] for k in list(H_STYLE)[:7]}}], "8키"),
])
def test_bad_trials_raise(trials, msg):
    with pytest.raises(ValueError, match=msg):
        tm.measure_request(_base(), trials, "k")


def test_duplicate_module_paths_raise():
    t = {"textSlotId": 1, "fieldPath": "headline", "text": "a"}
    with pytest.raises(ValueError, match="중복"):
        tm.measure_request(_base(texts=(t, {**t, "textSlotId": 2})), [], "k")


# ── 응답 ─────────────────────────────────────────────────────────────


def test_module_failure_keeps_reason():
    with pytest.raises(tm.ModuleMeasureFailed) as e:
        tm.check_response({"ok": False, "requestKey": "k", "reason": "font-not-ready", "detail": "700", "fieldPath": None}, "k")
    assert (e.value.reason, e.value.detail, e.value.field_path) == ("font-not-ready", "700", None)


@pytest.mark.parametrize("mutate, msg", [
    (lambda r: r.update(requestKey="other"), "다른 요청"),
    (lambda r: r.update(texts=None), "목록"),
    (lambda r: r["texts"][0].update(status="ok"), "모르는 status"),
    (lambda r: r["texts"].append(copy.deepcopy(r["texts"][0])), "두 번"),
    (lambda r: r["texts"][0].pop("fieldPath"), "fieldPath"),
])
def test_response_shape_errors(mutate, msg):
    r = _base_resp("k")
    mutate(r)
    with pytest.raises(ValueError, match=msg):
        tm.check_response(r, "k")


def test_to_ai_measure_never_turns_failure_into_no_overflow():
    ok = tm.to_ai_measure(_measured("headline", 100, H_BOX, H_STYLE, HEADLINE, overflow={"bottom": True, "any": True}))
    assert ok["ok"] is True and ok["fontPx"] == 36 and ok["overflow"]["bottom"] is True and len(ok["lines"]) == 1
    excl = {"fieldPath": "body", "status": "excluded", "reason": "no-judge-box", "detail": None, "measure": None}
    assert tm.to_ai_measure(excl) == {"ok": False, "reason": "fe-excluded:no-judge-box", "detail": None}
    trial = {"fieldPath": "body", "status": "excluded", "reason": "trial-unsupported", "detail": "flow", "measure": None}
    assert tm.to_ai_measure(trial) == {"ok": False, "reason": "fe-excluded:trial-unsupported", "detail": "flow"}
    failed = {"fieldPath": "body", "status": "failed", "reason": "measure-failed", "detail": "x", "measure": None}
    assert tm.to_ai_measure(failed)["reason"] == "fe-failed:measure-failed"
    hollow = {"fieldPath": "body", "status": "measured", "measure": {"ok": True}}  # overflow 없는 measured
    assert tm.to_ai_measure(hollow) == {"ok": False, "reason": "fe-measured-without-measure"}
    assert tm.to_ai_measure(None) is None


def test_base_layout_from_fe_base_measure():
    layout, graphics, problems = tm.base_layout(_base_resp("k0"), ["headline", "body"], "k0")
    assert layout == {"headline": {"box": H_BOX, "style": H_STYLE}, "body": {"box": B_BOX, "style": B_STYLE}}
    assert graphics == [{"kind": "text_area", "box": TEXT_AREA, "name": "text_area"}]
    assert problems == {}


def test_base_layout_reports_fields_without_base_box_instead_of_inventing():
    r = _base_resp("k0")
    r["texts"][1] = {"textSlotId": 101, "fieldPath": "body", "status": "excluded", "reason": "not-drawn", "detail": None,
                     "appliedBox": None, "appliedStyle": None, "measure": None}
    layout, _, problems = tm.base_layout(r, ["headline", "body", "label"], "k0")
    assert set(layout) == {"headline"}
    assert problems == {"body": "no-base-box:excluded:not-drawn", "label": "no-result"}


def test_base_layout_uses_applied_box_of_no_judge_box_field():
    """A7(1A 쌓는 글): FE 는 판정 상자 없이 excluded 지만 appliedBox · appliedStyle 은 준다 — 기본 상자로는 쓰되 상태는 여기서 보지 않는다."""
    r = _base_resp("k0")
    r["texts"][1].update(status="excluded", reason="no-judge-box", judgeBox=None, measure=None, placement="flow")
    layout, _, problems = tm.base_layout(r, ["headline", "body"], "k0")
    assert layout["body"] == {"box": B_BOX, "style": B_STYLE} and problems == {}
    assert tm.to_ai_measure(r["texts"][1])["ok"] is False


def test_bad_graphic_kind_raises():
    r = _base_resp("k0")
    r["graphics"] = [{"kind": "background", "id": "bg", "box": TEXT_AREA}]
    with pytest.raises(ValueError, match="graphics"):
        tm.base_layout(r, ["headline", "body"], "k0")


# ── AI adjust_module 과 이어 돌기(가짜 FE 측정 함수) ─────────────────


def _fake_fe(calls):
    """FE 측정 함수 흉내: 한 줄 · 글자 폭 = 글자 크기 × 배율 × 0.55. 렌더 문구(trial.renderText)가 있으면 그 문구로 잰다.
    측정 알고리즘이 아니라 어댑터가 요청 · 응답을 바르게 잇는지 보기 위한 것이다."""
    def call(req):
        calls.append(copy.deepcopy(req))
        out = []
        for t in req["texts"]:
            tr = t["trial"] or {}
            box = tr.get("box") or (H_BOX if t["fieldPath"] == "headline" else B_BOX)
            style = tr.get("style") or (H_STYLE if t["fieldPath"] == "headline" else B_STYLE)
            text = tr.get("renderText", t["text"])
            size = style["fontSizePx"] * style["fontScale"]
            right = box["x"] + len(text) * size * 0.55
            x = _measured(t["fieldPath"], t["textSlotId"], box, style, text,
                          overflow={"right": right > box["x"] + box["w"], "any": right > box["x"] + box["w"]})
            x["measure"]["ink"]["right"] = right
            out.append(x)
        return _resp(req["requestKey"], out)
    return call


def test_adjust_module_through_fe_measure_adapter():
    typeset = pytest.importorskip("pipeline.aplus.typeset")
    from pipeline.aplus.spec import load_spec
    from pipeline.types import AplusModule

    from app.flows.aplus_typeset import make_measurer, outcome_by_field

    module = AplusModule.model_validate({
        "template": "1B", "layout": "default", "mirror": False,
        "headline": {"text": HEADLINE, "origin_block_keys": ["blk_1"]},
        "body": {"text": "Short body", "origin_block_keys": ["blk_2"]},
    })
    fields = [f for f, _ in typeset.text_fields(module)]
    base = _base(texts=({"textSlotId": 100, "fieldPath": "headline", "text": HEADLINE},
                        {"textSlotId": 101, "fieldPath": "body", "text": "Short body"}))
    calls: list = []
    fe = _fake_fe(calls)
    layout, graphics, problems = tm.base_layout(fe(tm.measure_request(base, [], "r1:base")), fields, "r1:base")
    assert problems == {}
    base = _base(texts=base.texts, base=layout)
    res = typeset.adjust_module(module, layout, graphics, make_measurer(tm.fields_measurer(base, fe, "r1")),
                                load_spec(), {"aplus_typeset": {"margin_x": 20}}, slot=1)

    keys = [c["requestKey"] for c in calls]
    assert keys[0] == "r1:base" and keys[1:] == [f"r1:{i}" for i in range(1, len(keys))]  # 호출마다 새 requestKey
    for c in calls:
        assert [t["fieldPath"] for t in c["texts"]] == ["headline", "body"]  # 시험하지 않는 칸도 늘 실린다
        assert "images" not in c
    got = outcome_by_field(res)
    assert set(got) == {"headline", "body"}
    assert got["body"].status == "not_needed"
    # 21자 × 36 × 0.55 ≈ 416 > 372 → 넘침. 조정 결과(해소 · 남음)는 AI 판단 그대로 둔다 — 측정 실패로 바뀌지 않으면 된다
    assert got["headline"].status in ("resolved", "unresolved") and got["headline"].measure_failures == ()
    if got["headline"].system is not None:
        b = got["headline"].system["box"]
        assert TEXT_AREA["x"] <= b["x"] and b["x"] + b["w"] <= TEXT_AREA["x"] + TEXT_AREA["w"]  # 1B 글 상자 구역 안


def test_adjust_module_fe_excluded_field_is_measure_failed_not_resolved():
    typeset = pytest.importorskip("pipeline.aplus.typeset")
    from pipeline.aplus.spec import load_spec
    from pipeline.types import AplusModule

    from app.flows.aplus_typeset import outcome_by_field, make_measurer

    module = AplusModule.model_validate({
        "template": "1B", "layout": "default", "mirror": False,
        "headline": {"text": HEADLINE, "origin_block_keys": ["blk_1"]},
        "body": {"text": "Short body", "origin_block_keys": ["blk_2"]},
    })
    base = _base(texts=({"textSlotId": 100, "fieldPath": "headline", "text": HEADLINE},
                        {"textSlotId": 101, "fieldPath": "body", "text": "Short body"}))
    calls: list = []
    inner = _fake_fe(calls)

    def fe(req):
        r = inner(req)
        for x in r["texts"]:
            if x["fieldPath"] == "body":
                x.update(status="excluded", reason="trial-unsupported", measure=None)
        return r

    layout, graphics, _ = tm.base_layout(inner(tm.measure_request(base, [], "b")), ["headline", "body"], "b")
    res = typeset.adjust_module(module, layout, graphics, make_measurer(tm.fields_measurer(_base(texts=base.texts, base=layout), fe, "r")),
                                load_spec(), {"aplus_typeset": {"margin_x": 20}}, slot=1)
    body = outcome_by_field(res)["body"]
    assert body.status == "measure_failed" and body.reason == "fe-excluded:trial-unsupported" and body.system is None


def test_module_failure_propagates_out_of_adjust():
    typeset = pytest.importorskip("pipeline.aplus.typeset")
    from pipeline.aplus.spec import load_spec
    from pipeline.types import AplusModule

    from app.flows.aplus_typeset import make_measurer

    module = AplusModule.model_validate({
        "template": "1B", "layout": "default", "mirror": False,
        "headline": {"text": HEADLINE, "origin_block_keys": ["blk_1"]},
        "body": {"text": "Short body", "origin_block_keys": ["blk_2"]},
    })
    layout = {"headline": {"box": H_BOX, "style": H_STYLE}, "body": {"box": B_BOX, "style": B_STYLE}}
    graphics = [{"kind": "text_area", "box": TEXT_AREA, "name": "text_area"}]
    busy = lambda req: {"ok": False, "requestKey": req["requestKey"], "reason": "busy", "detail": ""}  # noqa: E731
    with pytest.raises(tm.ModuleMeasureFailed) as e:
        typeset.adjust_module(module, layout, graphics, make_measurer(tm.fields_measurer(_base(), busy, "r")),
                              load_spec(), {"aplus_typeset": {"margin_x": 20}}, slot=1)
    assert e.value.reason == "busy"


# ── 모듈 하나 진행 · 합의된 실패 처리(typeset_module) ─────────────────


def _module_1b():
    from pipeline.types import AplusModule

    return AplusModule.model_validate({
        "template": "1B", "layout": "default", "mirror": False,
        "headline": {"text": HEADLINE, "origin_block_keys": ["blk_1"]},
        "body": {"text": "Short body", "origin_block_keys": ["blk_2"]},
    })


def _base_1b():
    return _base(texts=({"textSlotId": 100, "fieldPath": "headline", "text": HEADLINE},
                        {"textSlotId": 101, "fieldPath": "body", "text": "Short body"}))


def _run(call):
    pytest.importorskip("pipeline.aplus.typeset")
    from pipeline.aplus.spec import load_spec

    return tm.typeset_module(_base_1b(), _module_1b(), call, load_spec(), {"aplus_typeset": {"margin_x": 20}}, key_prefix="r9")


def test_typeset_module_ok_keeps_ai_result():
    calls: list = []
    got = _run(_fake_fe(calls))
    assert got.ok is True and got.reason is None
    assert calls[0]["requestKey"] == "r9:base" and all(t["trial"] is None for t in calls[0]["texts"])
    assert set(got.result["fields"]) == {"headline", "body"}


def test_typeset_module_same_image_paths_on_base_and_every_ai_trial():
    """N4 이미지 칸 경로(12-05 사용자 지시 — 기존 입력 누락 연결): 기본 배치 측정과 AI 반복 측정이 모두 같은 `images` 를 싣는다
    (시험 칸만 바뀌고 이미지 목록은 줄거나 바뀌지 않는다). 경로 순서는 받은 그대로다."""
    pytest.importorskip("pipeline.aplus.typeset")
    from pipeline.aplus.spec import load_spec

    paths = ("image", "items[1].image", "items[0].image")
    calls: list = []
    got = tm.typeset_module(replace(_base_1b(), image_paths=paths), _module_1b(), _fake_fe(calls), load_spec(),
                            {"aplus_typeset": {"margin_x": 20}}, key_prefix="r9")
    assert got.ok is True
    assert len(calls) >= 2 and calls[0]["requestKey"] == "r9:base"  # 기본 + AI 반복 측정 하나 이상
    assert all(c["images"] == [{"fieldPath": p} for p in paths] for c in calls), [c.get("images") for c in calls]


@pytest.mark.parametrize("at", [0, 1])
def test_typeset_module_fe_module_failure_is_default_layout_without_retry(at):
    calls: list = []
    inner = _fake_fe(calls)

    def fe(req):
        if len(calls) == at:
            calls.append(req)
            return {"ok": False, "requestKey": req["requestKey"], "reason": "font-not-ready", "detail": "700"}
        return inner(req)

    got = _run(fe)
    assert (got.ok, got.reason, got.detail, got.result) == (False, "fe:font-not-ready", "700", None)
    assert len(calls) == at + 1  # 실패 뒤 다시 부르지 않는다


def test_typeset_module_call_exception_is_recorded():
    def boom(req):
        raise RuntimeError("FE 내부 렌더 경로 응답 503")

    got = _run(boom)
    assert got.ok is False and got.reason == "call-failed" and got.detail.startswith("RuntimeError: FE 내부")


def test_typeset_module_bad_response():
    got = _run(lambda req: {**_base_resp("other"), "requestKey": "other"})
    assert got.ok is False and got.reason == "bad-response"


def test_typeset_module_missing_base_box_does_not_drop_field():
    calls: list = []
    inner = _fake_fe(calls)

    def fe(req):
        r = inner(req)
        r["texts"][1].update(status="excluded", reason="not-drawn", appliedBox=None, appliedStyle=None, measure=None)
        return r

    got = _run(fe)
    assert got.ok is False and got.reason == "no-base-layout" and got.problems == {"body": "no-base-box:excluded:not-drawn"}
    assert len(calls) == 1  # 기본 측정만 — AI 를 부르지 않는다


def test_typeset_module_ai_input_rejection():
    calls: list = []
    inner = _fake_fe(calls)
    got = _run(lambda req: {**inner(req), "graphics": []})  # 1B 인데 text_area 없음 → AI 입력 거절
    assert got.ok is False and got.reason == "ai-rejected" and "text_area" in got.detail


def test_typeset_module_ai_text_differs_from_stored_is_not_called():
    """AI 모듈 문구가 저장 칸 문구와 다르면(저장 문구가 아닌 것을 재게 된다) FE 를 부르지 않고 bad-request 로 기록한다."""
    pytest.importorskip("pipeline.aplus.typeset")
    from pipeline.aplus.spec import load_spec

    calls: list = []
    base = _base(texts=({"textSlotId": 100, "fieldPath": "headline", "text": HEADLINE},
                        {"textSlotId": 101, "fieldPath": "body", "text": "Other body"}))
    got = tm.typeset_module(base, _module_1b(), _fake_fe(calls), load_spec(), {"aplus_typeset": {"margin_x": 20}}, key_prefix="r9")
    assert got.ok is False and got.reason == "bad-request" and "body" in got.detail and calls == []


def test_typeset_module_caller_module_failure_passes_reason():
    """호출자가 FE 모듈 실패와 같은 뜻으로 올린 실패(서버 하네스의 FE 판 불일치)는 call-failed 가 아니라 사유 그대로 남는다."""
    def mismatch(req):
        raise tm.ModuleMeasureFailed("version-mismatch", "FE 판이 고정 값과 다르다: aplusRendererVersion")

    got = _run(mismatch)
    assert (got.ok, got.reason) == (False, "fe:version-mismatch") and "aplusRendererVersion" in got.detail
