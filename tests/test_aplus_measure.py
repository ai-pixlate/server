"""A+ 모듈 측정 결과 판정(app/flows/aplus_measure.py) — DB · 브라우저 없이 함수만 본다.

측정 값은 FE 12-03 전달 측정(`BE_2026-12-03_measure.json` — FE 75d30f9 · macOS Chromium 151 · dev Pretendard · bundleId 없음, 7A vcenter 는
dev 전용 경로)의 숫자를 옮겼다. 서버 Chromium 측정이 아니다 — 판정 규칙만 확인한다. 끝의 셀러 fontScale 확인 시험만 서버 Chromium
159.0.8154.6 · FE 1f14e6e 원 응답 두 건(tests/data/aplus_fe_1f14e6e)을 쓴다.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.flows import aplus_measure as am

FE = "fe-" + "a" * 40
PIN = am.RenderIdentity(spec_sha256="s" * 64, design_sha256="d" * 64, renderer_id="html-typeset/1+chromium-159.0.8154.6", bundle_id=FE)
OK_OVER = {"left": False, "right": False, "top": False, "bottom": False, "any": False}
INSIDE = {"x": 56, "y": 112, "w": 380, "h": 44}


def _m(ink, jb=INSIDE, over=OK_OVER):
    """FE 8ba8ca70 texts[] 를 변환한 측정 값(status measured · ink · judgeBox · inkOverflow)."""
    return {"ok": True, "status": "measured", "ink": ink, "judge_box": jb, "ink_overflow": over}


# FE 측정 7A(mirror 아님 · vcenter 이동 뒤) body — 상자 아래 318.976(캔버스 밖) · ink 아래 210.618(안) · 넘침 없음
BODY_7A_BOX = {"x": 56, "y": 168.9760661125183, "w": 380, "h": 150}
BODY_7A = _m({"left": 56.234375, "top": 174.0263671875, "right": 401.966796875, "bottom": 210.6181640625}, BODY_7A_BOX)
# 7A 높이 초과 label — 넘침 없음(슬롯 상자 기준)인데 ink 가 캔버스 위로 나감
LABEL_TALL_BOX = {"x": 56, "y": -104.27393388748169, "w": 240, "h": 16}
LABEL_TALL = _m({"left": 56.550780177116394, "top": -101.86717128753662, "right": 138.50254821777344, "bottom": -93.14257717132568},
                LABEL_TALL_BOX)
# 7A 높이 초과 body — 아래 넘침
BODY_TALL = _m({"left": 56.3369140625, "top": -17.369140625, "right": 421.7421875, "bottom": 401.8837890625},
               {"x": 56, "y": -22.27, "w": 380, "h": 150}, {"left": False, "right": False, "top": False, "bottom": True, "any": True})
INSIDE_M = _m({"left": 57, "top": 119, "right": 309, "bottom": 143})


def _exp(field_path, seller_box, text="본문"):
    return am.ExpectedText(field_path, seller_box, text)


def _judge(texts, measured, images=(), got_images=(), got=PIN, module_id=7):
    return am.judge_module(module_id, PIN, got, texts, images, measured, got_images)


def test_system_box_ink_and_overflow_are_separate_conditions():
    j = _judge([_exp("body", None)], [am.MeasuredText("body", BODY_7A_BOX, BODY_7A)])
    b = j.texts["body"]
    assert j.complete and b.measured and b.box_source == "system"
    assert b.system_box_in_canvas is False and any("exceeds canvas height" in e for e in b.system_box_errors)  # 상자는 밖
    assert b.ink_in_canvas is True and b.ink_overflow is False  # 글자는 안 · 넘침 없음 — 한 값으로 합치지 않는다
    tall = _judge([_exp("label", None), _exp("body", None)],
                  [am.MeasuredText("label", LABEL_TALL_BOX, LABEL_TALL), am.MeasuredText("body", {"x": 56, "y": -22.27, "w": 380, "h": 150}, BODY_TALL)])
    assert (tall.texts["label"].ink_overflow, tall.texts["label"].ink_in_canvas) == (False, False)  # 넘침 없음 ≠ 캔버스 안
    assert (tall.texts["body"].ink_overflow, tall.texts["body"].system_box_in_canvas) == (True, False)


def test_seller_box_is_not_judged_as_system_box():
    seller = dict(BODY_7A_BOX)  # 셀러 상자는 저장 때 400 으로 걸러진다 — 측정에서는 같은 상자로 그렸는지만
    j = _judge([_exp("body", seller)], [am.MeasuredText("body", BODY_7A_BOX, BODY_7A)])
    b = j.texts["body"]
    assert (b.box_source, b.seller_box_matches, b.system_box_in_canvas, b.system_box_errors) == ("seller", True, None, ())
    moved = _judge([_exp("body", INSIDE)], [am.MeasuredText("body", BODY_7A_BOX, BODY_7A)]).texts["body"]
    assert moved.seller_box_matches is False  # 저장한 셀러 상자와 다르게 그렸다 = 측정 입력이 어긋남


def test_seller_box_mismatch_is_collected_but_not_adoptable():
    ok = _judge([_exp("body", dict(BODY_7A_BOX))], [am.MeasuredText("body", BODY_7A_BOX, BODY_7A)])
    assert (ok.complete, ok.input_mismatches, ok.adoptable) == (True, (), True)
    bad = _judge([_exp("body", INSIDE)], [am.MeasuredText("body", BODY_7A_BOX, BODY_7A)])
    assert bad.complete is True  # 측정은 모였다(수집 완료)
    assert bad.input_mismatches == ("seller_box:body",) and bad.adoptable is False  # 입력 불일치 — 채택 · 재사용 불가


def test_complete_is_collection_only_not_no_overflow_or_confirmable():
    # 높이 초과 7A: 모든 칸을 쟀고 입력도 맞다 → complete · adoptable, 그러나 넘침 · 캔버스 밖 판정은 칸별 값으로 남는다
    j = _judge([_exp("label", None), _exp("body", None)],
               [am.MeasuredText("label", LABEL_TALL_BOX, LABEL_TALL), am.MeasuredText("body", {"x": 56, "y": -22.27, "w": 380, "h": 150}, BODY_TALL)])
    assert j.complete and j.adoptable
    assert j.texts["body"].ink_overflow is True and j.texts["label"].ink_in_canvas is False
    assert not hasattr(j, "confirmable") and not hasattr(j, "ok")  # 확정 가능 · 정상 같은 합친 값을 만들지 않는다


@pytest.mark.parametrize("measure, text, reason", [
    ({"ok": True, "status": "measured", "judge_box": INSIDE, "ink_overflow": OK_OVER}, "본문", "ink_missing"),  # 키 누락 = 측정 실패
    ({"ok": True, "status": "measured", "judge_box": INSIDE, "ink_overflow": OK_OVER}, " ", "ink_missing"),  # 그린 칸의 누락은 실패
    (_m(None), "본문", "ink_null_with_text"),  # 글자가 있는데 ink 없음
    (_m(None), " ", "ink_null"),  # 그린 칸(measured)의 ink null — 그리지 않은 칸은 status empty 로만 받는다
    (_m({"left": 300, "top": 10, "right": 100, "bottom": 20}), "본문", "ink_invalid"),  # 좌우 뒤집힘
    (_m({"left": 10, "top": 290, "right": 20, "bottom": 5}), "본문", "ink_invalid"),  # 위아래 뒤집힘
    (_m({"left": 10, "top": 5, "right": 20, "bottom": True}), "본문", "ink_invalid"),
    ({"ok": True, "status": "empty"}, "본문", "empty_with_text"),  # 내용이 있는데 「그리지 않음」 — 정상 생략으로 바꾸지 않는다
])
def test_ink_missing_null_and_inverted_rect(measure, text, reason):
    j = _judge([_exp("t", None, text)], [am.MeasuredText("t", INSIDE, measure)])
    t = j.texts["t"]
    assert (t.measured, t.reason, t.ink_in_canvas, t.ink_overflow) == (False, reason, None, None) and not j.complete


@pytest.mark.parametrize("measured, reason", [
    (None, am.NOT_MEASURED),
    (am.MeasuredText("t", INSIDE, None), "measure_failed"),
    (am.MeasuredText("t", INSIDE, {"ok": False, "reason": "font_not_ready"}), "measure_failed:font_not_ready"),
    (am.MeasuredText("t", None, INSIDE_M), "box_missing"),
    (am.MeasuredText("t", {"x": 1, "y": 2, "w": 3}, INSIDE_M), "box_missing"),
    (am.MeasuredText("t", INSIDE, {"ok": True, "status": "measured", "ink": INSIDE_M["ink"], "judge_box": INSIDE}), "ink_overflow_missing"),
    (am.MeasuredText("t", INSIDE, _m(INSIDE_M["ink"], over={"any": None})), "ink_overflow_missing"),
    (am.MeasuredText("t", INSIDE, {"ok": True, "status": "measured", "ink": INSIDE_M["ink"], "ink_overflow": OK_OVER}), "judge_box_missing"),
    (am.MeasuredText("t", INSIDE, _m(INSIDE_M["ink"], jb={"x": 1})), "judge_box_invalid"),
    (am.MeasuredText("t", INSIDE, _m({"left": 1})), "ink_invalid"),
    (am.MeasuredText("t", INSIDE, {**INSIDE_M, "status": None}), "status_invalid"),
    (am.MeasuredText("t", INSIDE, {"ok": True, "ink": INSIDE_M["ink"], "overflow": {"any": False}}), "status_invalid"),  # 옛 모양(DOM overflow)
])
def test_missing_or_failed_measure_is_never_normal(measured, reason):
    j = _judge([_exp("t", None)], [] if measured is None else [measured])
    t = j.texts["t"]
    assert (t.measured, t.reason, t.ink_overflow, t.system_box_in_canvas, t.ink_in_canvas) == (False, reason, None, None, None)
    assert not j.complete


def test_empty_optional_text_is_normal_omission_without_boxes():
    # 정상 생략(FE status=empty — 문구가 공백뿐이라 그리지 않음): ink · 적용 상자 · 판정 상자 null 이어도 box_missing 이 아니고 가짜 상자 없음
    j = _judge([_exp("t", None, " \n")], [am.MeasuredText("t", None, {"ok": True, "status": "empty", "ink": None, "judge_box": None,
                                                                         "ink_overflow": None})])
    t = j.texts["t"]
    assert (t.measured, t.reason, t.applied_box, t.judge_box, t.ink_overflow, t.ink_in_canvas, t.system_box_in_canvas) == (
        True, "empty", None, None, None, None, None)
    assert j.complete and j.adoptable
    # 셀러 상자가 있으면 FE 는 그 상자를 그대로 돌려준다 — 같아야 하고, 다르거나 없으면 입력 불일치
    seller = dict(INSIDE)
    ok = _judge([_exp("t", seller, "")], [am.MeasuredText("t", INSIDE, {"ok": True, "status": "empty"})])
    assert ok.texts["t"].seller_box_matches is True and ok.adoptable
    bad = _judge([_exp("t", seller, "")], [am.MeasuredText("t", None, {"ok": True, "status": "empty"})])
    assert bad.texts["t"].seller_box_matches is False and not bad.adoptable


def test_flow_text_without_judge_box_is_undecidable_not_no_overflow():
    # 1A · 3A 쌓는 글 칸: judgeBox · inkOverflow null = 판정 불가(false 아님) · 실제 ink 의 캔버스 경계 검사는 따로 남는다
    m = {"ok": True, "status": "measured", "ink": INSIDE_M["ink"], "judge_box": None, "ink_overflow": None}
    t = _judge([_exp("t", None)], [am.MeasuredText("t", INSIDE, m)]).texts["t"]
    assert t.measured and t.ink_overflow is None and t.judge_box is None and t.ink_in_canvas is True
    out = _judge([_exp("t", None)], [am.MeasuredText("t", INSIDE, {**m, "ink": {"left": 10, "top": -5, "right": 20, "bottom": 9}})])
    assert out.texts["t"].ink_overflow is None and out.texts["t"].ink_in_canvas is False


def test_identity_must_match_pinned_render():
    assert _judge([], []).identity_problems == ()
    assert _judge([], [], got=None).identity_problems == ("identity_missing",)
    bad = am.RenderIdentity(spec_sha256="x" * 64, design_sha256=None, renderer_id=PIN.renderer_id, bundle_id="fe-75d30f9",
                            canvas_width=970, canvas_height=300, scale=2)
    probs = _judge([], [], got=bad).identity_problems
    assert set(probs) == {"mismatch:spec_sha256", "missing:design_sha256", "mismatch:bundle_id", "invalid:bundle_id", "mismatch:scale"}
    unpinned = am.judge_module(1, am.RenderIdentity(None, None, None, None), PIN, [], [], [], [])
    assert not unpinned.complete and "unpinned:bundle_id" in unpinned.identity_problems  # 고정 값이 없으면 같다고 보지 않는다


def test_image_slots_keyed_by_module_and_slot_id_not_position():
    exp = [am.ExpectedImage(11, "image"), am.ExpectedImage(12, "items[0].image"), am.ExpectedImage(13, "items[1].image")]
    got = [am.MeasuredImage(7, 11, "image", "drawn", {"x": 577, "y": 0, "w": 300, "h": 300}, "contain"),
           am.MeasuredImage(7, 12, "items[0].image", "omitted", None, None),  # 6A timeline 처럼 생략 — 상자 · 맞춤 없음
           am.MeasuredImage(8, 13, "items[1].image", "drawn", {"x": 0, "y": 0, "w": 10, "h": 10}, "cover")]  # 다른 모듈의 같은 칸 id
    j = _judge([], [], exp, got)
    assert j.images[11].status == "drawn" and j.images[11].applied_fit == "contain" and not j.images[11].problems
    assert j.images[12].status == "omitted" and j.images[12].box is None
    assert j.images[13].status == am.NOT_MEASURED  # 모듈이 다르면 이 칸의 측정이 아니다
    assert "other_module_image:8:13" in j.problems and not j.complete


def test_image_slot_problems():
    exp = [am.ExpectedImage(1, "image"), am.ExpectedImage(2, "items[0].image"), am.ExpectedImage(3, "items[1].image")]
    got = [am.MeasuredImage(7, 1, "items[9].image", "drawn", {"x": 0, "y": 0, "w": 970, "h": 300}, "cover"),
           am.MeasuredImage(7, 2, None, "drawn", {"x": 900, "y": 0, "w": 300, "h": 300}, "fill"),
           am.MeasuredImage(7, 3, None, "hidden", None, None),
           am.MeasuredImage(7, 3, None, "drawn", None, "cover"),
           am.MeasuredImage(7, 4, None, "drawn", {"x": 0, "y": 0, "w": 1, "h": 1}, "cover")]
    j = _judge([], [], exp, got)
    assert j.images[1].problems == ("field_path_mismatch",)  # 1B 970×300 cover 는 캔버스 안
    assert set(j.images[2].problems) == {"box_outside_canvas", "applied_fit_invalid"} and j.images[2].applied_fit is None
    assert j.images[3].status == am.NOT_MEASURED and j.images[3].problems == ("status_invalid",)
    assert set(j.problems) == {"duplicate_image:3", "unexpected_image:4"}


def test_unexpected_and_duplicate_texts_and_bad_expectations():
    j = _judge([_exp("a", None)], [am.MeasuredText("a", INSIDE, INSIDE_M), am.MeasuredText("a", INSIDE, INSIDE_M),
                                              am.MeasuredText("z", INSIDE, INSIDE_M)])
    assert set(j.problems) == {"duplicate_text:a", "unexpected_text:z"} and not j.complete
    with pytest.raises(ValueError):
        _judge([_exp("a", None), _exp("a", None)], [])


# ── 셀러 fontScale 적용 확인(FE 1f14e6e baseFontSizePx · appliedFontSizePx) ────────────────────────────────────────────
# 비교 규칙은 FE 12-04 동의로 확정된 측정 비교 계약(현재 검증 판 한정 — 서버 Chromium 159.0.8154.6 · 렌더러 판
# aplus-renderer@fe-2026-11-30.1 · FE 번들 1f14e6e(bundleId fe-1f14e6eb…) 실측 155칸)이다.
# 아래 통과는 그 판 위의 규칙 확인이며, 다른 렌더러 · Chromium 판에서의 보장이 아니다(판이 바뀌면 재측정).
FE_1F14E6E = Path(__file__).parent / "data" / "aplus_fe_1f14e6e"


@pytest.mark.parametrize("base,scale,want", [
    (30, 1.2345678, 37.037),     # 37.037034 → 유효 숫자 6자리
    (30, 0.7654321, 22.963),     # 22.962963 → 22.963
    (16, 0.9, 14.4),
    (10, 1.23456789, 12.3457),   # 12.3456789 → 6자리째 올림
    (30, 3.3333333, 100.0),      # 99.999999 → 100(자리 넘김)
])
def test_font_scale_expected_is_six_significant_digits(base, scale, want):
    assert am.font_scale_expected(base, scale) == want


@pytest.mark.parametrize("base,applied,scale,ok", [
    (30, 37.037, 1.2345678, True),
    (30, 37.037034, 1.2345678, False),  # 반올림 전 값은 기대값이 아니다(차 3.4e-5 > 허용 4.7e-6)
    (30, 22.963, 0.7654321, True),
    (16, 14.4, 0.9, True),
    (16, 14.400002, 0.9, True),          # 허용 차 = 14.4 × 1e-7 + 1e-6 = 2.44e-6 안
    (16, 14.400003, 0.9, False),         # 허용 차 밖
    (16, 16, 0.9, False),                # 배율이 적용되지 않음
    (10, 12.3456, 1.23456789, False),    # 6자리째가 올림인데 내림 값
    (30, 100, 3.3333333, True),
    (30, 99.9999, 3.3333333, False),
])
def test_font_scale_applied_boundaries(base, applied, scale, ok):
    assert am.font_scale_applied(base, applied, scale) is ok


@pytest.mark.parametrize("base,applied,scale", [
    (None, 14.4, 0.9), (16, None, 0.9), ("16", 14.4, 0.9), (16, "14.4", 0.9), (True, 14.4, 0.9),
    (0, 0, 0.9), (16, 14.4, 0), (16, 14.4, None),
])
def test_font_scale_unverifiable_is_none(base, applied, scale):
    assert am.font_scale_applied(base, applied, scale) is None  # 확인할 수 없음 — 적용됐다고 보지 않는다


def _font_m(**fields):
    m = dict(INSIDE_M)
    m.update(fields)
    return m


def test_seller_scale_checked_only_on_scaled_cells():
    exp = [am.ExpectedText("a", None, "x", font_scale=0.9), am.ExpectedText("b", None, "x"), am.ExpectedText("c", None, "x", font_scale=0.9)]
    got = [am.MeasuredText("a", INSIDE, _font_m(base_font_size_px=16, applied_font_size_px=14.4)),
           am.MeasuredText("b", INSIDE, INSIDE_M),  # 배율 없는 칸 — 새 필드가 없어도 측정 완료(판정에 쓰지 않음)
           am.MeasuredText("c", INSIDE, _font_m(base_font_size_px=16, applied_font_size_px=16))]  # 배율 미적용
    j = _judge(exp, got)
    a, b, c = j.texts["a"], j.texts["b"], j.texts["c"]
    assert (a.seller_scale_matches, a.base_font_size_px, a.applied_font_size_px) == (True, 16, 14.4)
    assert b.measured and b.seller_scale_matches is None
    assert c.measured and c.seller_scale_matches is False
    assert j.complete and not j.adoptable and j.input_mismatches == ("seller_scale:c",)


@pytest.mark.parametrize("fields", [{}, {"base_font_size_px": None, "applied_font_size_px": None},
                                    {"base_font_size_px": 16}, {"applied_font_size_px": 14.4}])
def test_old_or_null_font_fields_are_unverified(fields):
    j = _judge([am.ExpectedText("a", None, "x", font_scale=0.9)], [am.MeasuredText("a", INSIDE, _font_m(**fields))])
    t = j.texts["a"]
    assert not t.measured and t.reason == "measure_failed:layout_adjust_unverified" and t.seller_scale_matches is None
    assert not j.complete and not j.adoptable


@pytest.mark.parametrize("name,scale,base,applied", [
    ("fe-2A.headline-x1.2345678.json", 1.2345678, 30, 37.037),
    ("fe-2A.headline-x0.7654321.json", 0.7654321, 30, 22.963),
])
def test_fe_1f14e6e_raw_responses(name, scale, base, applied):
    """서버 Chromium 159.0.8154.6 · FE 1f14e6e 원 응답(실측 산출물에서 그대로 복사) — 변환 · 판정이 원값을 바꾸지 않고, 셀러 배율 칸
    (headline)은 기대값과 같으며 배율 없는 칸은 확인 대상이 아니다."""
    from app.flows import aplus_render

    resp = json.loads((FE_1F14E6E / name).read_text(encoding="utf-8"))
    assert resp["bundleId"].startswith("fe-1f14e6e")
    by = {x["fieldPath"]: x for x in resp["texts"]}
    head, item = by["headline"], by["items[0].title"]
    assert (head["baseFontSizePx"], head["appliedFontSizePx"]) == (base, applied)
    exp = [am.ExpectedText("headline", None, "x", font_scale=scale), am.ExpectedText("items[0].title", None, "x")]
    got = [am.MeasuredText("headline", head["appliedBox"], aplus_render._text_measure(head)),
           am.MeasuredText("items[0].title", item["appliedBox"], aplus_render._text_measure(item))]
    j = _judge(exp, got)
    h, i = j.texts["headline"], j.texts["items[0].title"]
    assert h.measured and h.seller_scale_matches is True and (h.base_font_size_px, h.applied_font_size_px) == (base, applied)
    assert h.ink_overflow is head["inkOverflow"]["any"]  # 넘침 판정은 그대로(배율 확인과 별개)
    assert i.measured and i.seller_scale_matches is None and (i.base_font_size_px, i.applied_font_size_px) == (17, 17)
    assert am.font_scale_applied(base, base * scale, scale) is False  # 반올림 전 곱은 이 응답 모양이 아니다
