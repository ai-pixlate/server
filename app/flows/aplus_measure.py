"""A+ 모듈 측정 결과 판정 — 고정된 FE 렌더 번들을 서버 Chromium 에서 실행한 측정 결과를 받아 칸별로 판정한다(서버 내부 기록).

방향(사용자 12-03 · A 전달): 서버는 디자인 계산(FE `layout.ts` 기하)을 복제하지 않는다. 기본 상자는 같은 FE 번들이 그린 결과(측정)로만 안다.
판 적재 때의 정적 검사(규격 구역이 캔버스 안 — `pipeline/aplus/spec.py`)는 보조 검사이고, 내용에 따라 정해지는 상자는 이 판정으로 본다.

서로 다른 조건을 한 값으로 합치지 않는다:
- 셀러 상자 저장 400 — 저장 때 `app/routers/aplus.py` `_check_canvas` 가 본다(여기서 다시 판정하지 않는다). 측정에서는 그린 상자가 저장한
  셀러 상자와 같은지(`seller_box_matches`)만 본다 — 다르면 측정 입력이 어긋난 것이다.
- 시스템 상자(셀러 상자가 없을 때 — 템플릿 기본 상자 · 시스템 이동 상자) — 캔버스 970×300 안인가(`system_box_in_canvas`, 허용 오차 없음).
  셀러 400 으로 바꾸지 않는다.
- 글자 넘침 — FE 응답 `inkOverflow`(판정 상자 `judgeBox` 와 ink 비교 · 허용 오차 없음 — 12-03 A 지시)의 any(`ink_overflow`). FE 의 기존
  `overflow`(DOM 글 상자 기준 호환값)로 대신하지 않는다. 판정 상자가 없으면(쌓는 글 칸 1A · 3A) 판정 불가(None — false 로 채우지 않음).
  상자가 캔버스 밖이어도 ink 는 안일 수 있고(7A 상자 아래 318.976 · ink 아래 210.618), 넘침 없음이어도 ink 가 캔버스 밖일 수 있다
  (7A 높이 초과의 label) — 그래서 `ink_in_canvas` 를 판정 상자와 따로 둔다. domDelta · lineCount 는 진단값이라 판정에 쓰지 않는다.

측정 실패 · 값 누락은 정상 · 넘침 없음으로 채우지 않는다: 그 칸은 `measured=False` + 사유, 판정 값은 None 이고 모듈은 `complete` 가 아니다.
- 정상 생략(`status=empty` — 문구가 공백뿐이라 그리지 않은 칸)은 측정 완료다: ink · 적용 상자 · 판정 상자 null 이어도 box_missing 이 아니다.
  글자가 있는데 empty · 그린 칸(measured)의 ink null · ink 키 누락은 측정 실패다.
- ink 사각형은 left ≤ right · top ≤ bottom 이어야 한다(뒤집힌 사각형을 캔버스 안으로 판정하지 않는다).
- 저장한 셀러 상자와 다르게 그렸으면 입력 불일치(`input_mismatches`) — 측정은 모였어도 채택 · 재사용하지 않는다(`adoptable` 아님).
  셀러 fontScale 칸은 FE `baseFontSizePx` · `appliedFontSizePx`(FE 1f14e6e)로 적용을 확인한다(`font_scale_applied` — FE 12-04 동의로
  확정된 측정 비교 계약 · 현재 검증 판 한정): 다르면 입력 불일치(`seller_scale`), 필드가 없거나 null 이면 그 칸 측정 실패
  (`layout_adjust_unverified` — 옛 응답을 검증된 것으로 보지 않음 · 결과 판 전체 거절 · N5 차단으로 넓히지 않음).
- 측정 응답의 판(규격 · 디자인 · 렌더러 · 번들 · 캔버스 · 배율)이 요청에 고정한 값과 다르면 「측정 결과 채택 불가」(`identity_problems`) — 그 측정은
  현재 결과로 채택 · 재사용하지 않고 정상 · 넘침 없음 · 확정 근거로 쓰지 않는다. 이 사유로 A+ 결과 판을 지우지 않으며, 새 측정 성공은 결과 판
  저장의 선행 조건이 아니다(B2 — A 12-03). 생성 단계의 입력 · 규격 해시 검증은 그대로다.
- `complete` = 측정 수집 완료(모든 칸을 같은 판으로 쟀다)일 뿐이다. 넘침 없음 · 캔버스 안 · 확정 가능을 뜻하지 않는다.
  채택 가능은 `adoptable`(수집 완료 + 입력 불일치 없음), 넘침 · 캔버스 판정은 칸별 값 — 경고 · 확정 차단 연결은 하지 않는다.

이미지 칸(FE 제안 slots[] — 내부 렌더 계약): 식별은 (moduleId, imageSlotId), `fieldPath` 는 보조 대조. 구성 자리 `position` 은 식별에 쓰지 않는다.
그린 칸(drawn)은 상자(캔버스 안) · 적용 맞춤(contain | cover)이 있어야 하고, 생략 칸(omitted)은 상자 · 맞춤을 쓰지 않는다. 이 값은 표시 슬롯이며
다운로드 규격(PM 「모듈 이미지 칸 기준」)을 대신하지 않는다.

FE 응답 → 측정 값 변환은 `app/flows/aplus_render.measured_from_fe`(FE 8ba8ca70 응답 모양 + 1f14e6e 글자 크기 두 필드), 결과 저장은 0025
`aplus_module_measure`. 측정 호출은 `aplus_render.execute_render`(큐 cpu). 하지 않는 것: 판정 결과의 공개 필드 · 경고 · 확정 차단 연결.
판정 이름은 서버 내부 기록이며 공개 값이 아니다.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Mapping, Sequence

from app import layout_adjust as layout
from app.html_render import fe_revision_valid

CANVAS_WIDTH, CANVAS_HEIGHT, CANVAS_SCALE = 970, 300, 1  # 모듈 캔버스 CSS px · 배율 1(좌표계 합의 FE 12-01)
FITS = ("contain", "cover")
IMAGE_DRAWN, IMAGE_OMITTED, NOT_MEASURED = "drawn", "omitted", "not_measured"
TEXT_EMPTY = "empty"  # 정상 생략 글 칸(FE status=empty) — 내부 기록 값
_INK_KEYS = ("left", "top", "right", "bottom")


# ── 입력: 작업에 고정된 판 · 이 모듈에서 기대하는 칸 ─────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class RenderIdentity:
    """렌더 판 식별 — 고정 값(작업)과 측정 값(FE 응답)에 같은 모양으로 쓴다. 측정 쪽 캔버스 · 배율은 FE 가 실제로 그린 값."""
    spec_sha256: str | None
    design_sha256: str | None
    renderer_id: str | None
    bundle_id: str | None
    canvas_width: Any = CANVAS_WIDTH
    canvas_height: Any = CANVAS_HEIGHT
    scale: Any = CANVAS_SCALE


@dataclass(frozen=True)
class ExpectedText:
    field_path: str
    seller_box: Mapping[str, Any] | None  # 요청에 실은 적용 상자 — 셀러 상자, 없으면 자동 조판 상자(B5 · aplus_render.applied_input). 둘 다 없으면 None(FE 기본 디자인 상자 — 아래 「system」)
    text: str  # 렌더에 넘긴 문구 — ink: null 이 정상인지(그릴 글자가 없는지) 판단에만 쓴다
    font_scale: Any = None  # 요청에 실은 적용 배율 — 셀러, 없으면 자동 조판(B5). 둘 다 없으면 None — 배율 확인 대상 아님. 저장값 그대로(반올림하지 않는다)

    @property
    def has_glyphs(self) -> bool:
        return self.text.strip() != ""


@dataclass(frozen=True)
class ExpectedImage:
    image_slot_id: int
    field_path: str


# ── 측정 값(FE 응답을 변환한 것 — 변환 자체는 M1 계약 뒤) ─────────────────────────────────────────────────────────
@dataclass(frozen=True)
class MeasuredText:
    field_path: str
    box: Mapping[str, Any] | None
    measure: Mapping[str, Any] | None  # 원본 경로와 같은 측정 객체(ok · ink · overflow{any} · reason)


@dataclass(frozen=True)
class MeasuredImage:
    module_id: int
    image_slot_id: int
    field_path: str | None
    status: str | None  # drawn | omitted
    box: Mapping[str, Any] | None
    applied_fit: str | None


# ── 판정 ────────────────────────────────────────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class TextJudgement:
    field_path: str
    measured: bool
    reason: str | None = None
    box_source: str | None = None  # seller(요청에 실은 적용 상자 — 셀러 또는 자동 조판) | system(FE 기본 디자인 상자)
    applied_box: Mapping[str, Any] | None = None
    seller_box_matches: bool | None = None
    system_box_in_canvas: bool | None = None
    system_box_errors: tuple[str, ...] = ()
    judge_box: Mapping[str, Any] | None = None  # 글자 경계를 비교한 상자(FE judgeBox) — 없으면 넘침 판정 불가
    ink_overflow: bool | None = None  # FE inkOverflow.any — None = 판정 불가 · 정상 생략 · 측정 실패(넘침 없음이 아니다)
    ink_in_canvas: bool | None = None  # ink 가 없으면(정상 생략) None
    base_font_size_px: Any = None  # FE baseFontSizePx 원값(기록 — 바꾸지 않음)
    applied_font_size_px: Any = None  # FE appliedFontSizePx 원값(기록 — 바꾸지 않음)
    seller_scale_matches: bool | None = None  # 셀러 fontScale 칸만: applied 가 기대값(아래 font_scale_applied)과 같은가. 그 밖 None


@dataclass(frozen=True)
class ImageJudgement:
    image_slot_id: int
    field_path: str
    status: str  # drawn | omitted | not_measured
    box: Mapping[str, Any] | None = None
    applied_fit: str | None = None
    problems: tuple[str, ...] = ()


@dataclass(frozen=True)
class ModuleJudgement:
    module_id: int
    identity_problems: tuple[str, ...]
    texts: dict[str, TextJudgement]
    images: dict[int, ImageJudgement]
    problems: tuple[str, ...] = field(default=())  # 기대 밖 · 중복 칸

    @property
    def complete(self) -> bool:
        """측정 수집 완료 — 모든 칸을 같은 판으로 쟀는가. 넘침 없음 · 캔버스 안 · 확정 가능을 뜻하지 않는다."""
        return (not self.identity_problems and not self.problems
                and all(t.measured for t in self.texts.values())
                and all(i.status != NOT_MEASURED and not i.problems for i in self.images.values()))

    @property
    def input_mismatches(self) -> tuple[str, ...]:
        """측정이 서버가 넘긴 입력과 다르게 그려졌다는 증거 — 저장한 셀러 상자와 다른 적용 상자 · 셀러 배율과 다른 적용 글자 크기."""
        return (tuple(f"seller_box:{t.field_path}" for t in self.texts.values() if t.seller_box_matches is False)
                + tuple(f"seller_scale:{t.field_path}" for t in self.texts.values() if t.seller_scale_matches is False))

    @property
    def adoptable(self) -> bool:
        """유효한 측정 결과로 채택 · 재사용할 수 있는가(수집 완료 + 입력 불일치 없음). 판정 결과의 좋고 나쁨과는 별개다."""
        return self.complete and not self.input_mismatches


def _box_shape_ok(box: Any) -> bool:
    return isinstance(box, Mapping) and set(box) >= set(layout.BOX_KEYS) and all(layout.is_number(box[k]) for k in layout.BOX_KEYS)


def _same_box(a: Mapping[str, Any], b: Mapping[str, Any]) -> bool:
    return all(Decimal(str(a[k])) == Decimal(str(b[k])) for k in layout.BOX_KEYS)


def identity_problems(pinned: RenderIdentity, got: RenderIdentity | None) -> tuple[str, ...]:
    """고정 판과 측정 판이 같은가. 어느 쪽이든 값이 없으면 판정할 수 없다(같다고 보지 않는다)."""
    if got is None:
        return ("identity_missing",)
    out = []
    for name in ("spec_sha256", "design_sha256", "renderer_id", "bundle_id"):
        want, have = getattr(pinned, name), getattr(got, name)
        if not want:
            out.append(f"unpinned:{name}")
        elif not have:
            out.append(f"missing:{name}")
        elif want != have:
            out.append(f"mismatch:{name}")
    if got.bundle_id and not (got.bundle_id.startswith("fe-") and fe_revision_valid(got.bundle_id[3:])):
        out.append("invalid:bundle_id")
    for name, want in (("canvas_width", CANVAS_WIDTH), ("canvas_height", CANVAS_HEIGHT), ("scale", CANVAS_SCALE)):
        have = getattr(got, name)
        if not layout.is_number(have) or Decimal(str(have)) != want:
            out.append(f"mismatch:{name}")
    return tuple(out)


def _ink_in_canvas(ink: Any) -> bool:
    """ink 사각형(이미 None 이 아님)이 캔버스 안인가. 형식이 틀리거나 뒤집힌 사각형이면 ValueError."""
    if not isinstance(ink, Mapping) or not all(layout.is_number(ink.get(k)) for k in _INK_KEYS):
        raise ValueError("ink")
    left, top, right, bottom = (Decimal(str(ink[k])) for k in _INK_KEYS)
    if left > right or top > bottom:
        raise ValueError("ink")
    return left >= 0 and top >= 0 and right <= CANVAS_WIDTH and bottom <= CANVAS_HEIGHT


FONT_SIG_DIGITS = 6  # 비교용 기대값의 유효 숫자 자릿수('%.6g') — 아래 font_scale_applied 설명의 측정 비교 계약(FE 12-04 동의)
FONT_REL_TOL, FONT_ABS_TOL_PX = 1e-7, 1e-6  # 원본 렌더 글자 크기 대조(app/html_render.py)와 같은 허용 차


def font_scale_expected(base: float, scale: float) -> float:
    """비교용 기대 글자 크기 = base × fontScale 을 유효 숫자 6자리('%.6g')로 맞춘 값. 반올림은 이 비교값에만 — 입력 배율 · 저장값 ·
    응답 값(base · applied)은 그대로 둔다."""
    return float(format(float(base) * float(scale), f".{FONT_SIG_DIGITS}g"))


def font_scale_applied(base: Any, applied: Any, scale: Any) -> bool | None:
    """셀러 fontScale 이 적용됐는가 — FE 내부 렌더 응답 `baseFontSizePx`(배율 적용 전) · `appliedFontSizePx`(DOM computed fontSize).

    **FE 12-04 동의로 확정된 측정 비교 계약(현재 검증 판 한정)** — 근거: 서버 Chromium 159.0.8154.6 · 렌더러 판
    aplus-renderer@fe-2026-11-30.1 · FE 번들 1f14e6e(bundleId `fe-1f14e6eb…`) 실측 155칸에서 computed style 문자열이
    '%.6g'(유효 숫자 6자리)와 155/155 같았다. 그래서
    통과 = |applied − expected| ≤ expected × 1e-7 + 1e-6 px, expected = float(format(base × fontScale, '.6g')).
    반올림은 비교용 기대값에만 — 입력 배율 · 저장값 · FE 응답값은 바꾸지 않는다. 측정 번들은 bundleId 로 구분하고 rendererVersion 은
    그대로 둔다(새 버전 값 없음). 이 검증 판 밖에서 성립한다는 보장이 아니다 — 렌더러 · Chromium 판이 바뀌면 재측정해야 한다.
    None = 확인할 수 없음(필드 누락 · null · 숫자 아님 — 옛 FE 응답 포함). 검증된 것으로 보지 않는다."""
    if not (layout.is_number(base) and layout.is_number(applied) and layout.is_number(scale)) or base <= 0 or scale <= 0:
        return None
    want = font_scale_expected(base, scale)
    return abs(float(applied) - want) <= want * FONT_REL_TOL + FONT_ABS_TOL_PX


def judge_text(expected: ExpectedText, got: MeasuredText | None) -> TextJudgement:
    """측정 값 `measure` = {ok, status: measured | empty, ink, judge_box, ink_overflow(OverflowSides | None), base_font_size_px ·
    applied_font_size_px(있을 때)} — FE 내부 렌더 응답(8ba8ca70 · 1f14e6e)의 texts[] 를 변환한 것(app/flows/aplus_render.measured_from_fe).
    FE 의 `overflow`(DOM 글 상자 기준 호환값)는 판정에 쓰지 않는다. 셀러 fontScale 칸은 `font_scale_applied` 로 적용을 확인한다 —
    확인할 수 없으면 측정 실패(`layout_adjust_unverified`), 다르면 입력 불일치(`seller_scale`)."""
    fp = expected.field_path
    if got is None:
        return TextJudgement(fp, measured=False, reason=NOT_MEASURED)
    m = got.measure
    if not isinstance(m, Mapping) or m.get("ok") is not True:
        reason = m.get("reason") if isinstance(m, Mapping) else None
        return TextJudgement(fp, measured=False, reason=f"measure_failed:{reason}" if reason else "measure_failed")
    status = m.get("status")
    if status == TEXT_EMPTY:
        # 정상 생략(12-03 A 지시): 문구가 공백뿐이라 그리지 않은 칸. ink · 적용 상자 · 판정 상자가 없어도 box_missing 이 아니고 가짜 상자를 만들지 않는다.
        # 글자가 있어야 하는 칸의 측정 누락은 정상 생략으로 바꾸지 않는다(필수 칸 빈 문구는 FE 가 spec-error 모듈 실패로 낸다).
        if expected.has_glyphs:
            return TextJudgement(fp, measured=False, reason="empty_with_text")
        box = None
        if got.box is not None:
            if not _box_shape_ok(got.box):
                return TextJudgement(fp, measured=False, reason="box_invalid")
            box = dict(got.box)
        if expected.seller_box is not None:  # FE 는 그리지 않은 칸에도 셀러 상자를 그대로 돌려준다 — 다르면 입력 불일치
            return TextJudgement(fp, measured=True, reason=TEXT_EMPTY, box_source="seller", applied_box=box,
                                 seller_box_matches=box is not None and _same_box(box, expected.seller_box))
        return TextJudgement(fp, measured=True, reason=TEXT_EMPTY, applied_box=box)
    if status != "measured":
        return TextJudgement(fp, measured=False, reason="status_invalid")
    if not _box_shape_ok(got.box):
        return TextJudgement(fp, measured=False, reason="box_missing")
    if "ink" not in m:
        return TextJudgement(fp, measured=False, reason="ink_missing")  # 키 누락은 측정 실패
    if m["ink"] is None:  # 그린 칸인데 글자 경계가 없다 — 그리지 않은 칸은 status empty 로만 받는다
        return TextJudgement(fp, measured=False, reason="ink_null_with_text" if expected.has_glyphs else "ink_null")
    try:
        ink_in = _ink_in_canvas(m["ink"])  # 캔버스 경계 검사는 판정 상자와 따로 — 판정 상자가 없어도 한다
    except ValueError:
        return TextJudgement(fp, measured=False, reason="ink_invalid")
    if "judge_box" not in m:
        return TextJudgement(fp, measured=False, reason="judge_box_missing")
    jb = m["judge_box"]
    if jb is None:
        ink_over = None  # 판정 불가(쌓는 글 칸 1A · 3A — 판정 상자 미합의). 넘침 없음(false)으로 채우지 않는다
    elif not _box_shape_ok(jb):
        return TextJudgement(fp, measured=False, reason="judge_box_invalid")
    else:
        io = m.get("ink_overflow")
        if not isinstance(io, Mapping) or not isinstance(io.get("any"), bool):
            return TextJudgement(fp, measured=False, reason="ink_overflow_missing")
        ink_over = io["any"]
    base, applied = m.get("base_font_size_px"), m.get("applied_font_size_px")
    scale_ok = None
    if expected.font_scale is not None:  # 셀러 fontScale 칸만 확인한다(배율 없는 칸은 새 필드를 판정에 쓰지 않음 — 기록만)
        scale_ok = font_scale_applied(base, applied, expected.font_scale)
        if scale_ok is None:  # 필드 누락 · null(옛 FE 응답) — 적용됐다고 보지 않는다(그 칸 측정 실패 · 모듈 측정 채택 불가)
            return TextJudgement(fp, measured=False, reason="measure_failed:layout_adjust_unverified",
                                 base_font_size_px=base, applied_font_size_px=applied)
    box = dict(got.box)
    common = dict(measured=True, applied_box=box, judge_box=None if jb is None else dict(jb), ink_overflow=ink_over, ink_in_canvas=ink_in,
                  base_font_size_px=base, applied_font_size_px=applied, seller_scale_matches=scale_ok)
    if expected.seller_box is not None:
        return TextJudgement(fp, box_source="seller", seller_box_matches=_same_box(box, expected.seller_box), **common)
    errs = tuple(m.replace("section", "canvas") for m in layout.box_range_errors(box, CANVAS_WIDTH, CANVAS_HEIGHT))
    return TextJudgement(fp, box_source="system", system_box_in_canvas=not errs, system_box_errors=errs, **common)


def judge_image(module_id: int, expected: ExpectedImage, got: MeasuredImage | None) -> ImageJudgement:
    sid, fp = expected.image_slot_id, expected.field_path
    if got is None:
        return ImageJudgement(sid, fp, NOT_MEASURED)
    problems = []
    if got.field_path is not None and got.field_path != fp:
        problems.append("field_path_mismatch")  # 식별은 (moduleId, imageSlotId) — fieldPath 는 보조 대조
    if got.status == IMAGE_OMITTED:
        return ImageJudgement(sid, fp, IMAGE_OMITTED, problems=tuple(problems))
    if got.status != IMAGE_DRAWN:
        return ImageJudgement(sid, fp, NOT_MEASURED, problems=tuple(problems + ["status_invalid"]))
    box = dict(got.box) if _box_shape_ok(got.box) else None
    if box is None:
        problems.append("box_missing")
    elif layout.box_range_errors(box, CANVAS_WIDTH, CANVAS_HEIGHT):
        problems.append("box_outside_canvas")  # A+ 이미지 경계 = 모듈 캔버스(README 7.9 ①)
    if got.applied_fit not in FITS:
        problems.append("applied_fit_invalid")
    return ImageJudgement(sid, fp, IMAGE_DRAWN, box=box, applied_fit=got.applied_fit if got.applied_fit in FITS else None,
                          problems=tuple(problems))


def judge_module(module_id: int, pinned: RenderIdentity, got_identity: RenderIdentity | None,
                 texts: Sequence[ExpectedText], images: Sequence[ExpectedImage],
                 measured_texts: Sequence[MeasuredText], measured_images: Sequence[MeasuredImage]) -> ModuleJudgement:
    """모듈 한 장의 측정 결과를 칸별로 판정한다. 기대 칸 목록이 겹치면 호출자 결함(ValueError)."""
    paths = [t.field_path for t in texts]
    sids = [i.image_slot_id for i in images]
    if len(set(paths)) != len(paths) or len(set(sids)) != len(sids):
        raise ValueError("기대 칸이 겹친다")
    problems: list[str] = []
    by_path: dict[str, MeasuredText] = {}
    for t in measured_texts:
        if t.field_path in by_path:
            problems.append(f"duplicate_text:{t.field_path}")
            continue
        by_path[t.field_path] = t
    problems += [f"unexpected_text:{p}" for p in by_path if p not in paths]
    by_sid: dict[int, MeasuredImage] = {}
    for i in measured_images:
        if i.module_id != module_id:
            problems.append(f"other_module_image:{i.module_id}:{i.image_slot_id}")
            continue
        if i.image_slot_id in by_sid:
            problems.append(f"duplicate_image:{i.image_slot_id}")
            continue
        by_sid[i.image_slot_id] = i
    problems += [f"unexpected_image:{s}" for s in by_sid if s not in sids]
    return ModuleJudgement(
        module_id=module_id,
        identity_problems=identity_problems(pinned, got_identity),
        texts={t.field_path: judge_text(t, by_path.get(t.field_path)) for t in texts},
        images={i.image_slot_id: judge_image(module_id, i, by_sid.get(i.image_slot_id)) for i in images},
        problems=tuple(problems))
