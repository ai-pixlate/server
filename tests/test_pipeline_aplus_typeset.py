"""A+ 넘침 조판 자동 조정 — 원본 경로 자동 조정(`handoff.typeset_adjust`)을 A+ 모듈 한 장에 맞춰 감싼 것(가짜 측정기).

개발용 v1(docs/ai/aplus.md 4.9): 사진 · 장식은 장애물 · 1B는 글 상자 구역 좌우 안에서만(사진은 장애물 아님) · 그 밖은 모듈 좌우
가장자리에서 margin 안쪽까지(이미 그 밖의 글 상자는 그 끝까지) · 위아래 경계 없음 · 문구는 슬롯 내용에서 읽고 상자 · 스타일 · 사진 자리는
호출자가 넘김 · 입력 오류는 예외.
"""
import pytest

from pipeline import config as cfgmod
from pipeline.aplus import typeset
from pipeline.aplus.spec import load_spec
from pipeline.handoff import typeset_adjust as ta
from pipeline.handoff import typeset_geometry as geo
from pipeline.types import AplusItem, AplusModule, AplusText

SPEC = load_spec()
CFG = {"aplus_typeset": {"margin_x": 40}}
CW = 10.0  # 가짜 측정기: 글자 하나 폭 10px × 배율, 한 줄


def words(n: int) -> str:
    s = ("abcd " * 100)[:n]
    return s[:-1] + "x" if s.endswith(" ") else s


def T(text):
    return AplusText(text=text, origin_block_keys=["k1"])


def style(align="left"):
    return {"fontFamily": "Pretendard", "fontWeight": 600, "fontSizePx": 30, "fontScale": 1.0, "fontColor": "#222222",
            "align": align, "letterSpacingEm": 0, "lineHeightRatio": 1.2}


class Meter:
    """글 폭 = 글자 수 × CW × fontScale. 정렬대로 놓고, 박스 좌우를 넘으면 넘침(세로 넘침 없음)."""

    def __init__(self):
        self.sections = []
        self.calls = 0

    def __call__(self, section, blocks):
        self.calls += 1
        self.sections.append(dict(section))
        out = {}
        for b in blocks:
            bx, a = b["box"], b["style"]["align"]
            need = len(b["text"]) * CW * b["style"]["fontScale"]
            left = bx["x"] if a == "left" else bx["x"] + bx["w"] - need if a == "right" else bx["x"] + (bx["w"] - need) / 2
            ink = {"left": left, "right": left + need, "top": bx["y"], "bottom": bx["y"] + bx["h"] * 0.8}
            ov = {"left": ink["left"] < bx["x"], "right": ink["right"] > bx["x"] + bx["w"], "top": False, "bottom": False}
            ov["any"] = ov["left"] or ov["right"]
            out[int(b["blockId"])] = {"ok": True, "ink": ink, "overflow": ov, "lines": [{"text": b["text"], "ink": ink}],
                                      "fontPx": 30 * b["style"]["fontScale"]}
        return out


HEAD_2A = {"x": 48, "y": 28, "w": 500, "h": 40}
PHOTO_2A = {"kind": "photo", "name": "사진 구역", "box": {"x": 582, "y": 0, "w": 388, "h": 300}}


def m2a(head, items=()):
    return AplusModule(template="2A", headline=T(head), items=[AplusItem(title=T(t)) for t in items])


def run(module, layout, graphics, meter=None, **kw):
    return typeset.adjust_module(module, layout, graphics, meter or Meter(), SPEC, CFG, slot=kw.pop("slot", 2), **kw)


def right(box):
    return box["x"] + box["w"]


# --- 사진 · 장식은 장애물 ---------------------------------------------------------------------------

def test_widens_up_to_photo_and_resolves():
    r = run(m2a(words(52)), {"headline": {"box": HEAD_2A, "style": style()}}, [PHOTO_2A])
    f = r["fields"]["headline"]
    assert f["status"] == "resolved" and f["system"]["fontScale"] == 1.0
    box = f["system"]["box"]
    assert 520 <= box["w"] <= 520 + ta.WIDTH_PRECISION and right(box) <= 582 - ta.GAP_PX
    assert r["render_texts"][0]["box"] == box and r["render_texts"][0]["text"] == words(52)


def test_photo_stops_widening_then_shrinks_to_floor_and_keeps_last_attempt():
    r = run(m2a(words(60)), {"headline": {"box": HEAD_2A, "style": style()}}, [PHOTO_2A])
    f = r["fields"]["headline"]
    assert f["status"] == "unresolved" and "shrink_floor" in f["causes"]
    assert right(f["system"]["box"]) == pytest.approx(582 - ta.GAP_PX) and f["system"]["fontScale"] == ta.FLOOR
    assert f["remainingOverflow"]["sides"] == ["right"]
    widen = next(s for s in f["steps"] if s["op"] == "widen")
    assert r["ids"][str(widen["limitedBy"]["right"])] == "photo:사진 구역"
    assert r["render_texts"][0]["text"] == words(60)  # 문구는 바꾸지 않는다


def test_decoration_is_an_obstacle():
    deco = {"kind": "decoration", "name": "체크 아이콘", "box": {"x": 560, "y": 20, "w": 20, "h": 60}}
    r = run(m2a(words(60)), {"headline": {"box": HEAD_2A, "style": style()}}, [deco])
    assert right(r["fields"]["headline"]["system"]["box"]) == pytest.approx(560 - ta.GAP_PX)


# --- 바깥 경계 -------------------------------------------------------------------------------------

def test_without_obstacles_widening_stops_at_module_margin():
    r = run(m2a(words(100)), {"headline": {"box": HEAD_2A, "style": style()}}, [])
    f = r["fields"]["headline"]
    assert f["status"] == "unresolved" and right(f["system"]["box"]) == pytest.approx(970 - 40)
    widen = next(s for s in f["steps"] if s["op"] == "widen")
    assert r["ids"][str(widen["limitedBy"]["right"])] == "bound:right"
    assert r["margins"] == {"x": 40.0} and r["bounds"] == {"left": 40.0, "right": 930.0}


def test_center_aligned_widens_both_sides_within_margin():
    m = AplusModule(template="4B", headline=T(words(75)))
    r = run(m, {"headline": {"box": {"x": 135, "y": 24, "w": 700, "h": 40}, "style": style("center")}}, [], slot=4)
    box = r["fields"]["headline"]["system"]["box"]
    assert r["fields"]["headline"]["status"] == "resolved"
    assert box["x"] + box["w"] / 2 == pytest.approx(485) and box["x"] >= 40 and right(box) <= 930


def test_bound_strips_make_free_limits_equal_bounds():
    strips = typeset.bound_strips({"left": 40.0, "right": 930.0}, ta.GAP_PX, 970, 300)
    assert len(strips) == 2  # 위아래 띠는 없다 — 높이를 늘리지 않는다
    lim = geo.free_limits({"x": 100, "y": 100, "w": 50, "h": 20}, strips, 970, 300, ta.GAP_PX, set())
    assert (lim["left"], lim["right"], lim["top"], lim["bottom"]) == pytest.approx((40, 930, 0, 300))


def test_box_low_in_module_still_widens():
    """템플릿이 아래쪽에 놓은 글 칸(5B 항목 본문 — 아래 끝 286)도 위아래 경계에 막히지 않고 옆 자리만큼 넓힌다(PR #172 BE 검토 1번)."""
    m = AplusModule(template="5B", headline=T(words(20)), items=[AplusItem(title=T(words(10)), body=T(words(30))),
                                                                  AplusItem(title=T(words(10)), body=T(words(10)))])
    layout = {"headline": {"box": {"x": 135, "y": 22, "w": 700, "h": 40}, "style": style("center")},
              "items[0].title": {"box": {"x": 60, "y": 226, "w": 271, "h": 22}, "style": style("center")},
              "items[0].body": {"box": {"x": 60, "y": 250, "w": 271, "h": 36}, "style": style("center")},
              "items[1].title": {"box": {"x": 639, "y": 226, "w": 271, "h": 22}, "style": style("center")},
              "items[1].body": {"box": {"x": 639, "y": 250, "w": 271, "h": 36}, "style": style("center")}}
    f = run(m, layout, [], slot=5)["fields"]["items[0].body"]
    widen = next(s for s in f["steps"] if s["op"] == "widen")
    assert f["status"] == "resolved" and f["system"]["fontScale"] == 1.0 and f["system"]["box"]["w"] >= 300
    assert "limitedByOverlap" not in widen


def test_box_already_outside_margin_is_not_blocked_by_strip():
    """반전 4A처럼 템플릿이 좌우 여백 밖에 놓은 글 상자(오른쪽 끝 935)는 경계를 그 끝까지 넓혀 띠와 겹치지 않는다."""
    m = AplusModule(template="4A", headline=T(words(29)))
    r = run(m, {"headline": {"box": {"x": 655, "y": 64, "w": 280, "h": 72}, "style": style()}}, [], slot=4)
    widen = next(s for s in r["fields"]["headline"]["steps"] if s["op"] == "widen")
    assert r["bounds"]["right"] == 935.0 and widen["why"] == "no_room" and "limitedByOverlap" not in widen


# --- 1B: 글 상자 구역 안에서만, 사진은 장애물 아님 ----------------------------------------------------

def test_1b_ignores_full_photo_and_stays_in_text_area():
    m = AplusModule(template="1B", headline=T(words(40)))
    graphics = [{"kind": "photo", "name": "전체 사진", "box": {"x": 0, "y": 0, "w": 970, "h": 300}},
                {"kind": "text_area", "name": "글 상자", "box": {"x": 56, "y": 70, "w": 420, "h": 140}}]
    r = run(m, {"headline": {"box": {"x": 80, "y": 92, "w": 372, "h": 44}, "style": style()}}, graphics, slot=1)
    f = r["fields"]["headline"]
    assert f["status"] == "resolved" and right(f["system"]["box"]) <= 476 and f["system"]["fontScale"] < 1.0
    assert r["margins"] is None and r["bounds"] == {"left": 56.0, "right": 476.0}
    assert not any(v.startswith("photo:") for v in r["ids"].values())


# --- 문구 · 칸 이름 · 측정기 입력 ----------------------------------------------------------------------

def test_not_needed_keeps_input_and_names_item_fields():
    m = m2a(words(20), items=[words(10), words(12)])
    layout = {"headline": {"box": HEAD_2A, "style": style()},
              "items[0].title": {"box": {"x": 88, "y": 114, "w": 460, "h": 40}, "style": style()},
              "items[1].title": {"box": {"x": 88, "y": 160, "w": 460, "h": 40}, "style": style()}}
    meter = Meter()
    r = run(m, layout, [PHOTO_2A], meter, section_extra={"theme": "light"})
    assert list(r["fields"]) == ["headline", "items[0].title", "items[1].title"]
    assert all(f["status"] == "not_needed" and f["system"] is None for f in r["fields"].values())
    assert [t["text"] for t in r["render_texts"]] == [words(20), words(10), words(12)]
    assert meter.sections[0] == {"key": "aplus/slot2/2A", "width": 970.0, "height": 300.0, "template": "2A", "slot": 2, "theme": "light"}


def test_section_extra_cannot_override_fixed_keys():
    with pytest.raises(ValueError, match="정해진 키"):
        run(m2a(words(20)), {"headline": {"box": HEAD_2A, "style": style()}}, [], section_extra={"width": 500})


def test_module_without_text_does_not_measure():
    m = AplusModule(template="5A", items=[AplusItem(color="#FFFFFF"), AplusItem(color="#000000")])
    meter = Meter()
    r = run(m, {}, [], meter, slot=5)
    assert meter.calls == 0 and r["fields"] == {} and r["render_texts"] == []


def test_default_config_has_margins():
    assert typeset.validate_config(cfgmod.load_config(), SPEC) == 40.0


# --- 입력 오류 ---------------------------------------------------------------------------------------

@pytest.mark.parametrize("layout, graphics, match", [
    ({}, [], "없는 칸 \\['headline'\\]"),
    ({"headline": {"box": HEAD_2A, "style": style()}, "body": {"box": HEAD_2A, "style": style()}}, [], "모듈에 없는 칸 \\['body'\\]"),
    ({"headline": {"box": HEAD_2A, "style": style("justify")}}, [], "style.align"),
    ({"headline": {"box": HEAD_2A, "style": {"align": "left", "fontScale": 1.0}}}, [], "style에 없는 키"),
    ({"headline": {"box": {"x": 0, "y": 0, "w": 0, "h": 10}, "style": style()}}, [], "w · h는 0보다"),
    ({"headline": {"box": HEAD_2A, "style": style()}}, [{"kind": "logo", "box": HEAD_2A}], "kind는"),
    ({"headline": {"box": HEAD_2A, "style": style()}}, [{"kind": "text_area", "box": HEAD_2A}], "text_area는 1B에만"),
])
def test_input_errors(layout, graphics, match):
    with pytest.raises(ValueError, match=match):
        run(m2a(words(20)), layout, graphics)


@pytest.mark.parametrize("box, st, match", [
    ({"x": 900, "y": 28, "w": 100, "h": 40}, style(), "캔버스"),
    ({"x": 48, "y": 280, "w": 100, "h": 40}, style(), "캔버스"),
    (HEAD_2A, {**style(), "fontSizePx": 0}, "fontSizePx"),
    (HEAD_2A, {**style(), "lineHeightRatio": -1.2}, "lineHeightRatio"),
])
def test_box_and_style_checks(box, st, match):
    with pytest.raises(ValueError, match=match):
        run(m2a(words(20)), {"headline": {"box": box, "style": st}}, [])


def test_1b_text_outside_text_area_is_an_error():
    graphics = [{"kind": "text_area", "box": {"x": 56, "y": 70, "w": 420, "h": 140}}]
    with pytest.raises(ValueError, match="글 상자 구역 밖"):
        run(AplusModule(template="1B", headline=T(words(20))),
            {"headline": {"box": {"x": 500, "y": 92, "w": 372, "h": 44}, "style": style()}}, graphics, slot=1)


def test_1b_without_text_area_is_an_error():
    with pytest.raises(ValueError, match="글 상자 구역"):
        run(AplusModule(template="1B", headline=T(words(20))),
            {"headline": {"box": {"x": 80, "y": 92, "w": 372, "h": 44}, "style": style()}}, [], slot=1)


@pytest.mark.parametrize("c, match", [({}, "표가 없다"), ({"aplus_typeset": {}}, "없는 키"),
                                      ({"aplus_typeset": {"margin_x": 500}}, "margin_x"),
                                      ({"aplus_typeset": {"margin_x": True}}, "margin_x")])
def test_config_errors(c, match):
    with pytest.raises(ValueError, match=match):
        typeset.validate_config(c, SPEC)
