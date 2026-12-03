"""A+ 모듈 측정 결과 판정(app/flows/aplus_measure.py) — DB · 브라우저 없이 함수만 본다.

측정 값은 FE 12-03 전달 측정(`BE_2026-12-03_measure.json` — FE 75d30f9 · macOS Chromium 151 · dev Pretendard · bundleId 없음, 7A vcenter 는
dev 전용 경로)의 숫자를 옮겼다. 서버 Chromium 측정이 아니다 — 판정 규칙만 확인한다.
"""
from __future__ import annotations

import pytest

from app.flows import aplus_measure as am

FE = "fe-" + "a" * 40
PIN = am.RenderIdentity(spec_sha256="s" * 64, design_sha256="d" * 64, renderer_id="html-typeset/1+chromium-159.0.8154.6", bundle_id=FE)
OK_OVER = {"left": False, "right": False, "top": False, "bottom": False, "any": False}

# FE 측정 7A(mirror 아님 · vcenter 이동 뒤) body — 상자 아래 318.976(캔버스 밖) · ink 아래 210.618(안) · 넘침 없음
BODY_7A_BOX = {"x": 56, "y": 168.9760661125183, "w": 380, "h": 150}
BODY_7A = {"ok": True, "ink": {"left": 56.234375, "top": 174.0263671875, "right": 401.966796875, "bottom": 210.6181640625}, "overflow": OK_OVER}
# 7A 높이 초과 label — 넘침 없음(슬롯 상자 기준)인데 ink 가 캔버스 위로 나감
LABEL_TALL_BOX = {"x": 56, "y": -104.27393388748169, "w": 240, "h": 16}
LABEL_TALL = {"ok": True, "ink": {"left": 56.550780177116394, "top": -101.86717128753662, "right": 138.50254821777344,
                                  "bottom": -93.14257717132568}, "overflow": OK_OVER}
# 7A 높이 초과 body — 아래 넘침
BODY_TALL = {"ok": True, "ink": {"left": 56.3369140625, "top": -17.369140625, "right": 421.7421875, "bottom": 401.8837890625},
             "overflow": {"left": False, "right": False, "top": False, "bottom": True, "any": True}}
INSIDE = {"x": 56, "y": 112, "w": 380, "h": 44}
INSIDE_M = {"ok": True, "ink": {"left": 57, "top": 119, "right": 309, "bottom": 143}, "overflow": OK_OVER}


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
    ({"ok": True, "overflow": OK_OVER}, "본문", "ink_missing"),  # 키 누락 = 측정 실패
    ({"ok": True, "overflow": OK_OVER}, " ", "ink_missing"),  # 그릴 글자가 없어도 누락은 실패(명시적 null 만 받는다)
    ({"ok": True, "ink": None, "overflow": OK_OVER}, "본문", "ink_null_with_text"),  # 글자가 있는데 ink 없음
    ({"ok": True, "ink": {"left": 300, "top": 10, "right": 100, "bottom": 20}, "overflow": OK_OVER}, "본문", "ink_invalid"),  # 좌우 뒤집힘
    ({"ok": True, "ink": {"left": 10, "top": 290, "right": 20, "bottom": 5}, "overflow": OK_OVER}, "본문", "ink_invalid"),  # 위아래 뒤집힘
    ({"ok": True, "ink": {"left": 10, "top": 5, "right": 20, "bottom": True}, "overflow": OK_OVER}, "본문", "ink_invalid"),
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
    (am.MeasuredText("t", INSIDE, {"ok": True, "ink": INSIDE_M["ink"]}), "overflow_missing"),
    (am.MeasuredText("t", INSIDE, {"ok": True, "ink": INSIDE_M["ink"], "overflow": {"any": None}}), "overflow_missing"),
    (am.MeasuredText("t", INSIDE, {"ok": True, "ink": {"left": 1}, "overflow": OK_OVER}), "ink_invalid"),
])
def test_missing_or_failed_measure_is_never_normal(measured, reason):
    j = _judge([_exp("t", None)], [] if measured is None else [measured])
    t = j.texts["t"]
    assert (t.measured, t.reason, t.ink_overflow, t.system_box_in_canvas, t.ink_in_canvas) == (False, reason, None, None, None)
    assert not j.complete


def test_explicit_null_ink_only_for_blank_text():
    t = _judge([_exp("t", None, " \n")], [am.MeasuredText("t", INSIDE, {"ok": True, "ink": None, "overflow": OK_OVER})]).texts["t"]
    assert t.measured and t.ink_in_canvas is None and t.system_box_in_canvas is True  # 그릴 글자 없음 — 캔버스 판정 대상 없음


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
