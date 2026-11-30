"""A+ 넘침 조판 자동 조정 — 개발용 v1(운영 계약 아님, `docs/ai/aplus.md` 4.9 · `open-questions.md` #97).

원본 규격 유지 경로의 자동 조정(`pipeline/handoff/typeset_adjust.adjust_section` — 줄바꿈 → 정렬 방향 폭 확장 → 최대 −10% 축소,
이웃 간격, 끝까지 넘치면 마지막 시도를 남김)을 A+ 모듈 한 장에 맞춰 감싼다. 규칙 자체는 그대로 쓰고 아래만 A+에 맞춘다
(사용자 결정 2026-11-30).
- 사진 · 장식은 장애물이다 — 호출자가 넘긴 자리(`photo` · `decoration`)를 조판 대상이 아닌 블록으로 넘긴다.
- 좌우 경계 — 1B는 글 상자 구역(`text_area`)의 좌우, 그 밖은 모듈 좌우 가장자리에서 `aplus_typeset.margin_x` 안쪽. 이미 그 밖에
  놓인 글 상자가 있으면 경계를 그 상자 끝까지 넓힌다(템플릿이 정한 자리를 띠가 막지 않게). 경계 밖은 좌우 장애물 띠로 막는다(띠를 간격만큼
  바깥에 두어 넓힐 수 있는 한계가 경계와 같게 한다). 이 규칙은 높이를 늘리지 않으므로 위아래 경계는 두지 않는다 — 위아래 띠가 있으면
  아래쪽 글 칸의 폭 확장까지 막는다(PR #172 BE 검토).
- 1B는 사진을 장애물로 보지 않는다 — 모듈 전체가 사진이다.
- 문구는 슬롯 내용(`AplusModule`)에서 읽고, 글 칸의 상자 · 렌더 스타일과 사진 · 장식 자리는 호출자가 넘긴다(규격 데이터에
  글자 크기 · 굵기 · 행간과 배치 변형별 상자가 구조화돼 있지 않다).
측정은 호출자가 넣는 측정기(FE 측정 결과 — `typeset_geometry.SectionMeasurer`와 같은 모양)로 하며 측정 알고리즘을 새로 만들지 않는다.
결과는 AI 내부 기록이며 인계 형식이 아니다. 입력 오류는 ValueError.
"""
from __future__ import annotations

import math
from typing import Any, Mapping, Sequence

from pipeline.aplus import content
from pipeline.aplus.spec import AplusSpec
from pipeline.handoff import typeset_adjust as ta
from pipeline.handoff import typeset_geometry as geo
from pipeline.types import AplusModule

TABLE = "aplus_typeset"
RULE_VERSION = "aplus-typeset/2"  # 2: 위아래 경계를 없애고 좌우 경계를 글 상자 끝까지 넓힘
GRAPHIC_KINDS = ("photo", "decoration", "text_area")  # photo = 큰 사진 · 마크 · 항목 사진 · 사진 배경 구역, text_area = 1B 글 상자 구역
FULL_PHOTO_TEMPLATES = ("1B",)  # 모듈 전체가 사진 — 사진을 장애물로 보지 않고 글 상자 구역 안에서만 조정한다
STYLE_KEYS = ("fontFamily", "fontWeight", "fontSizePx", "fontScale", "fontColor", "align", "letterSpacingEm", "lineHeightRatio")
ALIGNS = ("left", "right", "center")
_BOUND_IDS = {"left": -1001, "right": -1002}


def _finite_number(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def validate_config(cfg: Mapping[str, Any], spec: AplusSpec) -> float:
    """[aplus_typeset] 설정 검증. 통과하면 margin_x. 어기면 ValueError."""
    if TABLE not in cfg:
        raise ValueError(f"config에 [{TABLE}] 표가 없다")
    c = cfg[TABLE]
    missing = [k for k in ("margin_x",) if k not in c]
    if missing:
        raise ValueError(f"잘못된 [{TABLE}] 설정: 없는 키 " + ", ".join(f"{TABLE}.{k}" for k in missing))
    w, h = spec.raw["canvas"]["width"], spec.raw["canvas"]["height"]
    errors = []
    for k, size in (("margin_x", w),):
        v = c[k]
        if not _finite_number(v) or not 0 <= v < size / 2:
            errors.append(f"{TABLE}.{k}={v!r} — 수치(bool 제외) · 유한값 · 0 이상 · 캔버스 절반({size / 2:g}) 미만")
    if errors:
        raise ValueError(f"잘못된 [{TABLE}] 설정: " + "; ".join(errors))
    return float(c["margin_x"])


def text_fields(m: AplusModule) -> list[tuple[str, str]]:
    """값이 있는 글 칸 (이름, 문구) — 이름은 `headline` · `items[2].title` 형식(content.limit_checks와 같은 순서)."""
    out: list[tuple[str, str]] = []
    for name in content.TEXT_FIELDS:
        v = getattr(m, name)
        if v is not None:
            out.append((name, v.text))
    for i, it in enumerate(m.items):
        for name in content.ITEM_TEXT_FIELDS:
            v = getattr(it, name)
            if v is not None:
                out.append((f"items[{i}].{name}", v.text))
    return out


def _box(v: Any, where: str) -> dict[str, float]:
    if not isinstance(v, Mapping) or any(k not in v for k in ("x", "y", "w", "h")):
        raise ValueError(f"{where}: 상자는 {{x, y, w, h}}여야 한다: {v!r}")
    if not all(_finite_number(v[k]) for k in ("x", "y", "w", "h")) or v["w"] <= 0 or v["h"] <= 0:
        raise ValueError(f"{where}: 상자 값은 유한한 수이고 w · h는 0보다 커야 한다: {dict(v)}")
    return {k: float(v[k]) for k in ("x", "y", "w", "h")}


def _style(v: Any, where: str) -> dict[str, Any]:
    if not isinstance(v, Mapping):
        raise ValueError(f"{where}: style이 객체가 아니다")
    missing = [k for k in STYLE_KEYS if k not in v]
    if missing:
        raise ValueError(f"{where}: style에 없는 키 {missing}")
    if v["align"] not in ALIGNS:
        raise ValueError(f"{where}: style.align={v['align']!r} — {', '.join(ALIGNS)}")
    for k in ("fontScale", "fontSizePx", "lineHeightRatio"):
        if not _finite_number(v[k]) or v[k] <= 0:
            raise ValueError(f"{where}: style.{k}={v[k]!r} — 0보다 큰 유한한 수")
    return dict(v)


def _inside(box: Mapping[str, float], area: Mapping[str, float]) -> bool:
    eps = 1e-6
    return (box["x"] >= area["x"] - eps and box["y"] >= area["y"] - eps and box["x"] + box["w"] <= area["x"] + area["w"] + eps
            and box["y"] + box["h"] <= area["y"] + area["h"] + eps)


def bound_strips(bounds: Mapping[str, float], gap: float, width: float, height: float) -> list[dict[str, Any]]:
    """좌우 경계 밖을 막는 장애물 띠 2개(위아래로는 끝없이). 띠는 경계에서 gap만큼 바깥에서 시작한다 — free_limits가 띠에서 gap을 빼므로
    한계가 경계와 같다."""
    big = 10.0 * max(width, height)
    left, right = bounds["left"], bounds["right"]
    return [
        {"blockId": _BOUND_IDS["left"], "x": -big, "y": -big, "w": (left - gap) + big, "h": 3 * big},
        {"blockId": _BOUND_IDS["right"], "x": right + gap, "y": -big, "w": big, "h": 3 * big},
    ]


def adjust_module(module: AplusModule, layout: Mapping[str, Mapping[str, Any]], graphics: Sequence[Mapping[str, Any]],
                  measure: geo.SectionMeasurer, spec: AplusSpec, cfg: Mapping[str, Any], *, slot: int,
                  section_extra: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """A+ 모듈 한 장의 넘침 조판 자동 조정.

    layout = 글 칸 이름 → {"box": {x, y, w, h}, "style": renderInput style 8키} — 모듈의 값이 있는 글 칸과 정확히 같아야 한다.
    graphics = [{"kind": photo · decoration · text_area, "box": {...}, "name"(기록용, 선택)}] — text_area는 1B에만 하나 있어야 한다.
    measure = 측정기(section, blocks) → blockId → FE 측정 결과. section에는 key · width · height · template · slot과 section_extra가 들어간다.
    반환: fields[글 칸] = adjust_section의 블록 기록(status · system · steps · causes · remainingOverflow …), ids = 기록 속 blockId → 이름,
    render_texts = 남긴 조정을 적용한 글 칸(field · text · box · style — 렌더 입력 미리보기, 저장 원천은 fields[칸].system),
    before · after = FE 측정 원본(글 칸별).
    입력 검사: 글 칸 상자는 캔버스 안(1B는 글 상자 구역 안), fontScale · fontSizePx · lineHeightRatio는 0보다 큰 수."""
    if module.template not in spec.template_ids:
        raise ValueError(f"없는 템플릿 {module.template!r}")
    tid = module.template
    margin_x = validate_config(cfg, spec)
    width, height = float(spec.raw["canvas"]["width"]), float(spec.raw["canvas"]["height"])

    texts = text_fields(module)
    names = [n for n, _ in texts]
    if set(layout) != set(names):
        extra, lack = sorted(set(layout) - set(names)), [n for n in names if n not in layout]
        raise ValueError(f"layout의 글 칸이 모듈과 다르다 — 없는 칸 {lack} · 모듈에 없는 칸 {extra}")
    canvas = {"x": 0.0, "y": 0.0, "w": width, "h": height}
    blocks: list[dict[str, Any]] = []
    ids: dict[int, str] = {}
    for i, (name, text) in enumerate(texts, start=1):
        spot = layout[name]
        if not isinstance(spot, Mapping):
            raise ValueError(f"layout[{name}]이 객체가 아니다")
        box = _box(spot.get("box"), f"layout[{name}]")
        if not _inside(box, canvas):
            raise ValueError(f"layout[{name}]: 상자가 캔버스 {width:g}×{height:g} 밖이다: {box}")
        blocks.append({"blockId": i, "field": name, "text": text, "box": box, "style": _style(spot.get("style"), f"layout[{name}]")})
        ids[i] = name

    reserved = sorted(set(section_extra or {}) & {"key", "width", "height", "template", "slot"})
    if reserved:
        raise ValueError(f"section_extra가 정해진 키를 덮어쓴다: {reserved}")
    if len(graphics) >= -max(_BOUND_IDS.values()):
        raise ValueError(f"graphics가 너무 많다: {len(graphics)}개")
    obstacles: list[dict[str, Any]] = []
    text_area: dict[str, float] | None = None
    for j, g in enumerate(graphics, start=1):
        where = f"graphics[{j - 1}]"
        if not isinstance(g, Mapping) or g.get("kind") not in GRAPHIC_KINDS:
            raise ValueError(f"{where}: kind는 {', '.join(GRAPHIC_KINDS)} 가운데 하나여야 한다: {g!r}")
        box = _box(g.get("box"), where)
        label = f"{g['kind']}:{g.get('name') or j - 1}"
        if g["kind"] == "text_area":
            if tid not in FULL_PHOTO_TEMPLATES:
                raise ValueError(f"{where}: text_area는 {', '.join(FULL_PHOTO_TEMPLATES)}에만 쓴다 — {tid}")
            if text_area is not None:
                raise ValueError(f"{where}: text_area가 둘 이상이다")
            text_area = box
            continue
        if g["kind"] == "photo" and tid in FULL_PHOTO_TEMPLATES:
            continue  # 모듈 전체가 사진 — 장애물로 보지 않는다
        obstacles.append({"blockId": -j, **box})
        ids[-j] = label
    if tid in FULL_PHOTO_TEMPLATES and text_area is None:
        raise ValueError(f"{tid}는 글 상자 구역(text_area)이 있어야 한다")
    if text_area is not None:
        outside = [b["field"] for b in blocks if not _inside(b["box"], text_area)]
        if outside:
            raise ValueError(f"{tid}의 글 칸이 글 상자 구역 밖이다: {outside}")

    if text_area is not None:
        left, right, margins = text_area["x"], text_area["x"] + text_area["w"], None
    else:
        left, right, margins = margin_x, width - margin_x, {"x": margin_x}
    # 템플릿이 이미 경계 밖에 놓은 글 상자는 띠와 겹쳐 폭 확장이 막히므로, 경계를 그 상자 끝까지 넓힌다
    bounds = {"left": min([left] + [b["box"]["x"] for b in blocks]),
              "right": max([right] + [b["box"]["x"] + b["box"]["w"] for b in blocks])}
    for side, bid in _BOUND_IDS.items():
        ids[bid] = f"bound:{side}"

    base = {"rule": RULE_VERSION, "base_rule": ta.RULE_VERSION, "slot": slot, "template": tid, "bounds": bounds,
            "margins": margins, "gapPx": ta.GAP_PX, "floor": ta.FLOOR, "ids": {str(k): v for k, v in sorted(ids.items())}}
    if not blocks:  # 글 칸이 없으면 잴 것이 없다
        return {**base, "order": [], "fields": {}, "before": {}, "after": {}, "render_texts": []}

    section = {"key": f"aplus/slot{slot}/{tid}", "width": width, "height": height, "template": tid, "slot": slot, **(section_extra or {})}
    res = ta.adjust_section(section, blocks, measure, obstacles=obstacles + bound_strips(bounds, ta.GAP_PX, width, height))
    return {**base,
            "order": [ids[b] for b in res["order"]],
            "fields": {ids[bid]: row for bid, row in res["blocks"].items()},
            "before": {ids[bid]: raw for bid, raw in res["before"].items()},
            "after": {ids[bid]: raw for bid, raw in res["after"].items()},
            "render_texts": [{k: b[k] for k in ("field", "text", "box", "style")} for b in res["renderBlocks"]]}
