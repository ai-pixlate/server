"""조판 렌더 — 배경(⑥ 결과 또는 원본) 위에 번역문을 블록 배치 영역에 그린다(⑨ 미리보기·N6 최종 렌더 공통).

- 배치 영역: 셀러 조정 박스(text_block.layout_adjust.user)가 있으면 그것, 없으면 원본 bbox(contract.md 6.1). 섹션 로컬 px.
- 셀러 배율: 최종 글자 크기 = 적용 크기 × font_scale(절대 배율, 기준 크기에 한 번만 곱한다). 줄 높이도 최종 크기 기준.
- 스타일: ⑦ 측정값(font_color · est_font_px · align)을 쓰고, 측정 NULL·⑦ 실패는 **승인된 역할별 기본값**으로 채운다(D9-3·D11).
  기본값은 사용자 승인 설정 자료(pipeline/data/style_defaults.json, `PIXLATE_STYLE_DEFAULTS` 로 대체 경로)와 같은 폰트 파일을
  `pipeline.handoff.style_defaults` 로 읽고 검증해 쓴다(be-handoff 6.6 ①②⑤⑥). 적용 규칙은 그 모듈의 `resolve_block`
  (측정값이 있는 항목은 그대로, NULL 항목만 기본값, ⑦ 실패면 세 항목 모두 기본값, 계약 위반은 STYLE_RESULT_INVALID).
  자료·폰트를 쓸 수 없으면 StyleDefaultsUnavailable — 임의 값이나 내장 기본값으로 그리지 않는다.
  실제 적용값과 출처(measured / role_default)는 측정값과 분리해 렌더 기록에 남긴다(5.12).
- overflow: 실제 조판 결과 기준(6.2 · 조판 D-01 · D-02의 서버 Pillow 근사 — #89). 그린 위치 그대로 각 줄의 글리프 잉크 상자
  (`textbbox`, 그리기와 같은 기준점)를 합쳐, 가로 · 세로 어느 쪽이든 배치 영역을 넘으면 true. 경계와 같으면 정상, 허용 오차 없음,
  좌표는 소수 그대로. 줄 상자 높이(줄 수 × 행간) · advance width 만으로 판정하지 않는다. 잉크가 섹션 이미지 밖으로 나가 잘리는
  경우도 true(배치 영역이 섹션 안이면 이미 영역 밖이다 — 영역이 섹션을 벗어난 입력에서도 잘림을 놓치지 않게 따로 본다).
  판정만 정하고 그리기(줄바꿈 · 크기 · 행간 · 정렬 · 위치)는 바꾸지 않는다. 브라우저 측정(Canvas TextMetrics)과의 차이는
  Pillow 근사의 한계다. 자동 축소 · 세로 보정 없음. 문장을 축약하지 않는다. 글자 수 제한(char_limit)과는 별개다.
- 폰트: 승인 폰트(Pretendard) 역할별 굵기 — 검증을 마친 설정 자료의 `role_spec` → `font_path` OTF(title·price SemiBold,
  body·caption·caution Regular)를 적용 크기(소수 허용)로 연다(be-handoff 6.2·6.6 ③). 블록마다 폰트 객체 하나로 줄바꿈·폭 측정·
  그리기를 한다. 시스템·내장 폰트로 대체하지 않는다(검증 실패는 StyleDefaultsUnavailable).
  자간·행간 적용(6.6 ③ 나머지), 렌더 기록 6.4 형식 확장(⑦)은 아직 하지 않았다 — 기본값은 글자색·크기·정렬
  세 항목에만 쓴다.
"""
from __future__ import annotations

import io
import os
from dataclasses import dataclass, field
from typing import Any

import PIL
from PIL import Image, ImageDraw, ImageFont

from pipeline.handoff import style_defaults as sd

from app import html_render

# 3: 넘침 = 글리프 잉크 기준(그림은 2와 같음) · 2: 역할별 Pretendard·소수 크기 · 1: Pillow 내장 폰트·정수 크기
PILLOW_RENDERER_VERSION = f"pillow-typeset/3+pillow-{PIL.__version__}"
# 운영 렌더러(⑨ 미리보기 · N6 최종 공통, 2026-11-19~): 서버 HTML/CSS 렌더(app/html_render.py). 아래 Pillow `render` 는 운영 경로에서
# 쓰지 않는다 — 되돌림은 이미지(이전 release)로 한다. 이 값이 바뀌면 전환 전 고정 입력은 INPUT_CHANGED(common.renderer_mismatch).
RENDERER_VERSION = html_render.RENDERER_VERSION
ROLES = ("title", "body", "caption", "price", "caution")
STYLE_FIELDS = ("font_color", "est_font_px", "align")
LINE_SPACING = 1.2  # 줄 높이 = 글자 크기 × 1.2 (조판 구현 상수, 렌더러 버전에 포함)


class StyleDefaultsUnavailable(RuntimeError):
    code = "STYLE_DEFAULTS_UNAPPROVED"


class StyleInputInvalid(RuntimeError):
    """⑦ 결과와 블록 스타일이 계약과 어긋남(⑦ 완료인데 style 없음, ⑦ 실패인데 style 있음, 형식 밖 값 등). 기본값으로 덮지 않는다."""
    code = "STYLE_RESULT_INVALID"


@dataclass(frozen=True)
class RoleDefaults:
    """검증을 마친 승인 설정 자료(`sd.StyleDefaults`)와 렌더 입력 지문(`sd.render_inputs`)."""
    data: Any
    inputs: dict[str, Any]

    @property
    def version(self) -> str:
        return self.data.version

    @property
    def sha256(self) -> str:
        return self.data.sha256


def load_role_defaults() -> RoleDefaults:
    """승인된 역할별 기본값. 경로 기본값은 저장소 정본, `PIXLATE_STYLE_DEFAULTS` 는 대체 경로(be-handoff 6.6 ①).
    자료를 읽을 수 없거나 폰트 파일·라이선스가 자료와 다르면 StyleDefaultsUnavailable(조용히 넘기지 않는다)."""
    path = os.getenv("PIXLATE_STYLE_DEFAULTS") or None
    try:
        d = sd.load_style_defaults(path)
        sd.verify_fonts(d)
    except (sd.StyleDefaultsError, sd.FontAssetError) as e:
        raise StyleDefaultsUnavailable(f"승인된 역할별 스타일 기본값을 쓸 수 없다: {e}") from e
    return RoleDefaults(data=d, inputs=sd.render_inputs(d))


def style_inputs() -> dict[str, Any]:
    """렌더 고정 입력에 넣을 스타일 자료 지문(설정 버전·SHA-256·폰트 SHA-256·규칙 버전 — 6.6 ⑤).
    쓸 수 없으면 {"unavailable": 이유} 를 남기고 렌더 때 StyleDefaultsUnavailable 로 실패시킨다."""
    try:
        return load_role_defaults().inputs
    except StyleDefaultsUnavailable as e:
        return {"unavailable": str(e)}


@dataclass
class RenderBlock:
    id: int
    role: str
    text: str
    box: dict[str, float]  # 섹션 로컬 원본 px — 저장값 그대로(소수 허용, 절삭하지 않는다)
    style: dict[str, Any] | None  # ⑦ 측정값(4키) 또는 None(⑦ 실패·미실행)
    style_stage: str  # 섹션의 ⑦ 단계 결과(done | failed)
    source_ko: str | None  # 원문(빈 원문은 조판하지 않는다 — resolve_block 규칙)
    font_scale: float = 1.0  # 셀러 절대 배율 — 고정 입력 값 그대로. 미리보기·최종 렌더 공통


@dataclass
class BlockRender:
    overflow: bool
    applied: dict[str, Any]
    source: dict[str, str]
    lines: int
    ink_visible: bool = True  # 글자 픽셀이 섹션 안에 있는가(기록용 — 판정에 쓰지 않는다)
    measure: dict[str, Any] | None = None  # 서버 HTML 렌더의 FE 측정 원본(ink · 방향 overflow) — 경계 판정 입력(app.boundary)
    text_height_px: Any = None  # FE 내부 렌더의 textHeightPx(원본 자동 높이 — 판정 상자 계산 입력). 응답에 없으면 None


@dataclass
class RenderResult:
    png: bytes
    width: int
    height: int
    blocks: dict[int, BlockRender] = field(default_factory=dict)
    boundary: dict[str, Any] | None = None  # 섹션 잘림 판정 기록(app.boundary.judge_section) — 서버 HTML 렌더만


def resolve_style(b: RenderBlock, defaults: RoleDefaults, source_width_px: int) -> tuple[dict[str, Any], dict[str, str]] | None:
    """블록 적용값(글자색·크기·정렬)과 출처. 규칙은 `sd.resolve_block`(6.3): 측정값이 있는 항목은 그대로(measured),
    NULL 항목만 역할 기본값(role_default, 크기는 기준 크기 × 원본 폭 / 기준 폭), ⑦ 실패면 세 항목 모두 기본값.
    조판 대상이 아니면(빈 원문·빈 번역문) None — 그리지 않는다."""
    try:
        r = sd.resolve_block(sd.BlockInput(id=b.id, role=b.role, is_excluded=False, source_ko=b.source_ko, text=b.text,
                                           style=b.style, style_stage=b.style_stage),  # type: ignore[arg-type]
                             source_width_px, defaults.data)
    except sd.StyleInputInvalid as e:
        raise StyleInputInvalid(str(e)) from e
    if not r.render:
        return None
    a, s = r.applied, r.source
    return ({"font_color": a["font_color"], "est_font_px": a["font_size_px"], "align": a["align"]},
            {"font_color": s["font_color"], "est_font_px": s["font_size_px"], "align": s["align"]})


def _font(defaults: RoleDefaults, role: str, px: float) -> ImageFont.FreeTypeFont:
    """역할 굵기의 승인 OTF(load_role_defaults 가 검증한 파일)를 적용 크기로 연다. 크기는 반올림하지 않는다(1px 미만만 1px).
    검증 뒤 파일을 열 수 없으면 StyleDefaultsUnavailable — 다른 폰트로 넘어가지 않는다.
    파일은 열리는데 크기 때문에 열 수 없으면 자료 문제가 아니다 — OSError 그대로 올려 호출자의 렌더 실패 경로로 보낸다."""
    path = sd.font_path(defaults.data, sd.role_spec(defaults.data, role).face)
    try:
        return ImageFont.truetype(str(path), size=max(1.0, float(px)))
    except OSError as e:
        try:
            ImageFont.truetype(str(path), size=1.0)
        except OSError:
            raise StyleDefaultsUnavailable(f"승인 폰트 파일을 열 수 없다({path}): {e}") from e
        raise


def _rgb(hex_color: str) -> tuple[int, int, int]:
    h = hex_color.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def _wrap(draw: ImageDraw.ImageDraw, text: str, font, max_w: int) -> tuple[list[str], bool]:
    """단어 단위 줄바꿈. 원문 줄바꿈은 유지한다. 한 단어가 폭을 넘으면 그대로 두고 폭 초과(advance 기준)로 표시한다.
    폭 초과 표시는 넘침 판정에 쓰지 않는다(판정은 `_ink_overflow`) — 조사 도구(docs/ai-experiments/tools)가 읽는 값이라 남긴다."""
    lines, too_wide = [], False
    for para in text.split("\n"):
        words = para.split()
        if not words:
            lines.append("")
            continue
        cur = words[0]
        too_wide |= draw.textlength(cur, font=font) > max_w
        for w in words[1:]:
            too_wide |= draw.textlength(w, font=font) > max_w
            trial = f"{cur} {w}"
            if draw.textlength(trial, font=font) <= max_w:
                cur = trial
            else:
                lines.append(cur)
                cur = w
        lines.append(cur)
    return lines, too_wide


def _ink_overflow(draw: ImageDraw.ImageDraw, size: tuple[int, int], placed: list[tuple[float, float, str]], font,
                  box: dict[str, float]) -> bool:
    """그린 줄들의 글리프 잉크 상자 합이 배치 영역(또는 섹션 이미지)을 넘는가. 경계와 같으면 정상(허용 오차 없음).
    잉크 상자 = `draw.textbbox((x, y), 줄)` — `draw.text` 와 같은 기준점(la)·같은 폰트 객체라 그린 위치와 같다. 빈 줄은 잉크가 없다.
    잉크가 하나도 없으면(그릴 글자가 없음) false."""
    ink = [draw.textbbox((x, y), line, font=font) for x, y, line in placed if line]
    if not ink:
        return False
    left, top = min(i[0] for i in ink), min(i[1] for i in ink)
    right, bottom = max(i[2] for i in ink), max(i[3] for i in ink)
    outside_box = left < box["x"] or top < box["y"] or right > box["x"] + box["w"] or bottom > box["y"] + box["h"]
    clipped = left < 0 or top < 0 or right > size[0] or bottom > size[1]
    return bool(outside_box or clipped)


def _has_visible_ink(size: tuple[int, int], placed: list[tuple[float, float, str]], font) -> bool:
    """그린 글자의 픽셀이 섹션 안에 있는가. 배경색·글자색과 무관하게 따로 그려 본다. 넘친 블록에만 쓴다 — 안 넘치면 박스 안에 있다."""
    mask = Image.new("L", size, 0)
    draw = ImageDraw.Draw(mask)
    for x, y, line in placed:
        draw.text((x, y), line, font=font, fill=255)
    return mask.getbbox() is not None


def render(background_png: bytes, blocks: list[RenderBlock], defaults: RoleDefaults) -> RenderResult:
    """섹션 배경 위에 블록을 그린다. 원본 폭(기본 크기 환산 기준)은 섹션 배경 폭 = 섹션 bbox.w(MVP 섹션은 원본 전체 폭)."""
    with Image.open(io.BytesIO(background_png)) as im:
        img = im.convert("RGB")
    draw = ImageDraw.Draw(img)
    out = RenderResult(png=b"", width=img.width, height=img.height)
    for b in blocks:
        resolved = resolve_style(b, defaults, img.width)
        if resolved is None:
            continue
        applied, source = resolved
        px = float(applied["est_font_px"]) * b.font_scale
        if b.font_scale != 1:  # 렌더 기록에 남긴다. 배율이 없는 블록의 기록은 그대로
            applied = {**applied, "font_scale": b.font_scale}
        # 섹션보다 큰 글자도 그리고 넘침으로 판정한다(생략 분기 없음). 그릴 수 없을 만큼 크면 Pillow·FreeType 이 예외를 낸다
        # (DecompressionBombError·OSError) — 삼키지 않는다. 호출자의 렌더 실패 경로가 받는다
        font = _font(defaults, b.role, px)
        bx = b.box
        lines, _ = _wrap(draw, b.text, font, max(1, bx["w"]))
        line_h = px * LINE_SPACING
        y = bx["y"]
        placed = []
        for line in lines:
            lw = draw.textlength(line, font=font)
            if applied["align"] == "center":
                x = bx["x"] + (bx["w"] - lw) / 2
            elif applied["align"] == "right":
                x = bx["x"] + bx["w"] - lw
            else:
                x = bx["x"]
            draw.text((x, y), line, font=font, fill=_rgb(applied["font_color"]))
            placed.append((x, y, line))
            y += line_h
        overflow = _ink_overflow(draw, img.size, placed, font, bx)
        # 그리기는 끝났는데 글자 픽셀이 섹션 안에 없으면 기록만 한다. 실패로 볼지는 PM 확인 전이라 판정을 바꾸지 않는다(넘침)
        ink = _has_visible_ink(img.size, placed, font) if overflow else True
        out.blocks[b.id] = BlockRender(overflow=overflow, applied=applied, source=source, lines=len(lines), ink_visible=ink)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    out.png = buf.getvalue()
    return out
