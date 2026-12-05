"""A+ 자동 조판 측정 — FE 조판 측정 함수(`window.__pixlateAplusMeasure.measure`)와 AI 자동 조판(`pipeline/aplus/typeset.adjust_module`)을
잇는 순수 변환(브라우저 호출 · DB 없음). 작업 흐름(N4) 연결 · 브라우저 호출은 이 모듈 밖(호출자)이다.

근거 · 범위:
- 합의: 측정은 FE 렌더러가 한다(T1) · 측정 함수 분리(`pixlateAplusMeasure` 방향 — BE 12-04 수용) · AI 측정기 모양(`aplus_typeset.make_measurer`
  — trials = [{fieldPath, text, box, style}]) · 측정 실패 · 측정 없음을 넘침 없음으로 채우지 않는다(AI-17 · FE 동의).
- **미확정(FE 제안 — FE client 0142ae4 `lib/aplus/measure-contract.ts`, 12-01 FE 측정 계약안 §3.3 · §3.4)**: 요청 · 응답 필드 이름과
  모양(`requestKey` · `slot` · `resultId` · `texts[].trial{box, style, renderText}` · 응답 `texts[].status/reason/measure/appliedBox/appliedStyle` ·
  `graphics`). 이 모듈은 그 제안 모양을 한 곳에서만 읽고 쓴다 — 계약이 바뀌면 여기만 고친다. 확정 계약으로 문서에 올리지 않는다.
- **결정 대기**(FE · AI 질문 — plans 「A+측정연결-FE·AI질문」): FE `excluded`(`no-judge-box` · `trial-unsupported` · `empty-text` ·
  `not-drawn` · `unsupported-placement`)를 AI 입력 · 결과에 어떻게 대응할지 · AI `layout` 이 「값 있는 글 칸 전부」를 요구하는 것과
  FE 가 그리지 않는 칸 · 빈 칸. 그 전까지 이 모듈은 아래처럼 **보수적으로** 다룬다:
  - FE `excluded` · `failed` 는 AI 에 측정 실패(`ok: False` · 사유 그대로)로 넘긴다 — 정상(넘침 없음)으로 바꾸지 않는다.
  - 기본 배치 측정에서 상자 · 스타일이 없는 칸(그리지 않는 칸 · 빈 칸)이 있으면 AI `layout` 을 만들지 않고 그 칸을 돌려준다(임의 상자를 만들거나
    칸을 조용히 빼지 않는다) — 호출자는 그 모듈을 자동 조판 없이(기본 배치) 둔다.
  - 요청 `images[{fieldPath}]`(FE 0142ae4 측정 입력 — 생략 = 빈 목록 = 이미지 칸 없음): 작업 흐름(N4 — `aplus_render.module_base`)은
    그 모듈에 저장된 이미지 칸 경로 전부를 준다(사용자 지시 12-05 — 기존 입력 누락 연결 · 새 필드 없음). 기본 배치 측정 · AI 반복 측정이
    같은 `ModuleBase` 로 요청을 만들므로 목록이 모든 측정에 같게 실린다. 이 순수 함수는 `image_paths` 가 None 이면 싣지 않는다.
  - 요청 `items[{itemIndex, color}]`(5A 최소 연결안 — FE c1e1382 `measure-contract.ts` · 사용자 지시 12-05): `module_base` 가 공개 조회 ·
    내부 렌더와 같은 항목 목록을 준다. 이 순수 함수는 `items` 가 None 이면 싣지 않는다.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Mapping, Sequence

STYLE_KEYS = ("fontFamily", "fontWeight", "fontSizePx", "fontScale", "fontColor", "align", "letterSpacingEm", "lineHeightRatio")
GRAPHIC_KINDS = ("photo", "decoration", "text_area")  # AI typeset.GRAPHIC_KINDS 와 FE AplusTypesetGraphic.kind 가 같은 이름
FE_STATUSES = ("measured", "failed", "excluded")


@dataclass(frozen=True)
class ModuleBase:
    """측정 요청의 모듈 고정부(작업 판 고정 · 렌더 환경 · 결과 판 모듈 · 모든 글 칸). texts = [{textSlotId, fieldPath, text}] — 저장 문구.
    FE 는 요청에 없는 글 칸을 그 모듈에 없는 칸으로 조립하므로, 시험하지 않는 칸도 모두 싣는다."""

    result_id: int
    module_id: int
    slot: int
    template: str
    layout: str
    mode: str | None
    mirror: bool
    pinned: Mapping[str, str]  # aplus_render.pinned_render 모양
    bundle_id: str | None
    canvas: tuple[int, int]
    texts: tuple[Mapping[str, Any], ...]
    image_paths: tuple[str, ...] | None = None  # 요청 `images[{fieldPath}]` — 그 모듈의 저장 이미지 칸 경로(module_base). None 이면 싣지 않는다
    # 요청 `items[{itemIndex, color}]` — 공개 조회 · 내부 렌더와 같은 항목 목록(aplus_result.wire_items — 5A 최소 연결안 · FE c1e1382).
    # None 이면 싣지 않는다(FE 는 5A 를 unsupported-variant 로 잰다)
    items: tuple[Mapping[str, Any], ...] | None = None
    # 기본 배치 측정에서 받은 칸별 기본 상자 · 스타일(base_layout 의 layout). 시험값이 이 값과 같으면 그 항목을 trial 에 싣지 않는다 —
    # 값이 같으면 바꾸지 않은 것이다(FE 는 flow · pill 칸에 box · 배율이 실리기만 해도 trial-unsupported 로 잰다)
    base: Mapping[str, Mapping[str, Any]] | None = None


def measure_request(base: ModuleBase, trials: Sequence[Mapping[str, Any]], request_key: str) -> dict[str, Any]:
    """FE 측정 요청. trials = AI 측정기 시험값 [{fieldPath, text, box, style}](aplus_typeset.make_measurer) — 빈 목록 = 기본 배치 측정.
    시험 칸의 `text`(AI 가 바꾼 렌더 문구)는 `trial.renderText` 로, 저장 문구는 `text` 로 그대로 둔다. 모듈에 없는 칸 · 중복 칸은 ValueError."""
    by_path = {t["fieldPath"]: t for t in base.texts}
    if len(by_path) != len(base.texts):
        raise BadRequest("모듈 글 칸 경로가 중복된다")
    tr: dict[str, dict[str, Any]] = {}
    for t in trials:
        path = t["fieldPath"]
        if path not in by_path:
            raise BadRequest(f"시험 칸 {path} 이 모듈에 없다")
        if path in tr:
            raise BadRequest(f"시험 칸 {path} 이 두 번 왔다")
        style = dict(t["style"])
        if set(style) != set(STYLE_KEYS):
            raise BadRequest(f"시험 칸 {path} 의 style 이 8키가 아니다: {sorted(style)}")
        box = {k: t["box"][k] for k in ("x", "y", "w", "h")}
        ref = (base.base or {}).get(path)
        trial: dict[str, Any] = {}
        if ref is None or box != {k: ref["box"][k] for k in ("x", "y", "w", "h")}:
            trial["box"] = box
        if ref is None or style != dict(ref["style"]):
            trial["style"] = style
        if t["text"] != by_path[path]["text"]:
            trial["renderText"] = t["text"]
        if trial:
            tr[path] = trial
    p = base.pinned
    req: dict[str, Any] = {
        "resultId": base.result_id, "moduleId": base.module_id, "requestKey": request_key, "slot": base.slot,
        "template": base.template, "layout": base.layout, "mode": base.mode, "mirror": base.mirror,
        "canvas": {"width": base.canvas[0], "height": base.canvas[1]},
        "specVersion": p["spec_version"], "specSha256": p["spec_sha256"], "designVersion": p["design_version"],
        "designSha256": p["design_sha256"], "rendererVersion": p["renderer_id"], "bundleId": base.bundle_id,
        "texts": [{"textSlotId": t["textSlotId"], "fieldPath": t["fieldPath"], "text": t["text"], "trial": tr.get(t["fieldPath"])}
                  for t in base.texts],
    }
    if base.image_paths is not None:
        req["images"] = [{"fieldPath": f} for f in base.image_paths]
    if base.items is not None:
        req["items"] = [{"itemIndex": it["itemIndex"], "color": it["color"]} for it in base.items]
    return req


def check_response(resp: Any, request_key: str) -> dict[str, Any]:
    """FE 응답 모양 · 요청 대조. 성공(`ok: True`)이면 {fieldPath: 칸 결과}. 모듈 실패(`ok: False`)는 ModuleMeasureFailed(사유 그대로).
    모양이 어긋나면 ValueError(그 측정 전체를 쓰지 않는다)."""
    if not isinstance(resp, Mapping):
        raise BadResponse("FE 측정 응답이 객체가 아니다")
    if resp.get("ok") is not True:
        raise ModuleMeasureFailed(str(resp.get("reason") or "no-reason"), str(resp.get("detail") or "")[:500], resp.get("fieldPath"))
    if resp.get("requestKey") != request_key:
        raise BadResponse(f"다른 요청의 응답이다: {resp.get('requestKey')!r}")
    texts = resp.get("texts")
    if not isinstance(texts, list):
        raise BadResponse("texts 가 목록이 아니다")
    out: dict[str, Any] = {}
    for x in texts:
        if not isinstance(x, Mapping) or not isinstance(x.get("fieldPath"), str):
            raise BadResponse("texts 항목에 fieldPath 가 없다")
        if x.get("status") not in FE_STATUSES:
            raise BadResponse(f"{x['fieldPath']}: 모르는 status {x.get('status')!r}")
        if x["fieldPath"] in out:
            raise BadResponse(f"{x['fieldPath']}: 결과가 두 번 왔다")
        out[x["fieldPath"]] = x
    return out


class BadRequest(ValueError):
    """측정 요청을 만들 수 없다 — 시험 칸이 모듈 글 칸과 맞지 않음."""


class BadResponse(ValueError):
    """FE 응답 모양 · requestKey 가 어긋남 — 그 측정 전체를 쓰지 않는다."""


class ModuleMeasureFailed(Exception):
    """FE 가 모듈 전체를 재지 못함(`ok: False` — busy · invalid-input · version-mismatch · font-not-ready · unsupported-variant · measure-failed)."""

    def __init__(self, reason: str, detail: str, field_path: Any = None):
        super().__init__(f"{reason}: {detail}")
        self.reason, self.detail, self.field_path = reason, detail, field_path


def to_ai_measure(x: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """FE 칸 결과 → AI 측정 결과(`typeset_geometry.read_measure` 가 읽는 {ok, fontPx, lines, ink, overflow}). 결과 없음 → None
    (make_measurer 가 `not_measured` 실패로 넘긴다). measured 만 ok True 다. failed · excluded 는 ok False · 사유 그대로
    (`fe-failed:<reason>` · `fe-excluded:<reason>`) — 넘침 없음으로 채우지 않는다(excluded 의 AI 대응은 결정 대기)."""
    if x is None:
        return None
    st = x.get("status")
    if st == "measured":
        m = x.get("measure")
        if not isinstance(m, Mapping) or m.get("ok") is not True or not isinstance(m.get("overflow"), Mapping):
            return {"ok": False, "reason": "fe-measured-without-measure"}
        return {"ok": True, "fontPx": m.get("fontPx"), "lines": list(m.get("lines") or []), "ink": m.get("ink"),
                "overflow": dict(m["overflow"])}
    return {"ok": False, "reason": f"fe-{st}:{x.get('reason') or 'no-reason'}", "detail": x.get("detail")}


def base_layout(resp: Mapping[str, Any], fields: Sequence[str], request_key: str) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, str]]:
    """기본 배치 측정(시험값 없음) 응답 → AI `layout`({칸: {box, style}}) · `graphics`([{kind, box, name}]) · 문제 칸({칸: 사유}).
    fields = AI 가 조판할 칸(`pipeline.aplus.typeset.text_fields` — 값 있는 글 칸 전부). 그 칸의 상자(appliedBox) · 스타일(appliedStyle 8키)이
    없으면 문제 칸으로 돌려주고 layout 에 넣지 않는다 — 문제 칸이 하나라도 있으면 호출자는 adjust_module 을 부르지 않는다(AI 는 layout 이
    값 있는 글 칸 전부와 같아야 한다 — 결정 대기). 칸 결과의 상태(측정 실패 · 판정 상자 없음)는 여기서 보지 않는다 — 기본 상자 · 스타일만 쓴다."""
    by_path = check_response(resp, request_key)
    layout: dict[str, Any] = {}
    problems: dict[str, str] = {}
    for f in fields:
        x = by_path.get(f)
        if x is None:
            problems[f] = "no-result"
            continue
        box, style = x.get("appliedBox"), x.get("appliedStyle")
        if not isinstance(box, Mapping) or not isinstance(style, Mapping) or set(style) != set(STYLE_KEYS):
            problems[f] = f"no-base-box:{x.get('status')}:{x.get('reason')}"
            continue
        layout[f] = {"box": {k: box[k] for k in ("x", "y", "w", "h")}, "style": dict(style)}
    graphics = []
    for g in resp.get("graphics") or []:
        if not isinstance(g, Mapping) or g.get("kind") not in GRAPHIC_KINDS or not isinstance(g.get("box"), Mapping):
            raise BadResponse(f"graphics 항목 모양이 다르다: {g!r}")
        graphics.append({"kind": g["kind"], "box": {k: g["box"][k] for k in ("x", "y", "w", "h")}, "name": g.get("id")})
    return layout, graphics, problems


@dataclass(frozen=True)
class ModuleTypeset:
    """모듈 하나의 자동 조판 결과(서버 내부 기록 — 공개 값 아님). ok True 면 result = `adjust_module` 결과(칸별 status · system — 저장은
    호출자가 채택 안에서 `aplus_typeset.save_systems`). ok False = 그 모듈은 자동 조판값 없이 기본 배치(합의 — 결과 판 보존 · 자동 재시도
    없음 · N5 진행). reason: 모듈 실패 사유(아래 `typeset_module`), detail: 진단 문자열, problems: 기본 상자 · 스타일이 없는 칸."""

    ok: bool
    result: Mapping[str, Any] | None = None
    reason: str | None = None
    detail: str | None = None
    problems: Mapping[str, str] | None = None


def typeset_module(base: ModuleBase, module: Any, call: Callable[[dict[str, Any]], Any], spec: Any, cfg: Mapping[str, Any], *,
                   key_prefix: str) -> ModuleTypeset:
    """모듈 하나: 기본 배치 측정 → AI `layout` · `graphics` → `adjust_module`(시험마다 FE 측정). 한 번만 부르고 다시 시도하지 않는다.

    합의된 실패 처리(N4 자동 조판 호출 실패 — FE 발송본 12-04 1절): 그 모듈은 자동 조판값 없이 기본 배치 · 결과 판 보존 · 내부 기록 ·
    자동 재시도 없음. 여기서는 사유만 돌려준다(저장 · 상태 변경 없음). 모듈 실패 사유(서버 내부 기록 — 공개 값 아님):
    - `fe:<reason>` — FE 모듈 실패(`ok: false` — busy · version-mismatch · font-not-ready · unsupported-variant · timeout 등 그대로)
    - `call-failed` — 측정 호출 자체가 예외(하네스 준비 실패 · 브라우저 오류). detail = 예외 이름 · 메시지 앞부분
    - `bad-response` — 응답 모양 · requestKey 가 어긋남
    - `bad-request` — AI 시험값이 모듈 글 칸과 맞지 않음(모듈에 없는 칸 · 중복 · style 8키 아님 — BE 저장 칸과 AI 모듈이 어긋난 신호)
    - `no-base-layout` — 값 있는 글 칸 가운데 기본 상자 · 스타일이 없는 칸이 있다(problems) — 칸을 빼거나 상자를 만들지 않는다
    - `ai-rejected` — AI 가 입력을 거절(ValueError — 캔버스 밖 상자 · text_area 조건 등)
    AI 결과의 칸별 `measure_failed` 는 모듈 실패가 아니다 — ok True 결과 안에 AI 상태 그대로 남는다(조정 성공으로 보지 않음)."""
    from pipeline.aplus import typeset as ai_typeset

    from app.flows.aplus_typeset import make_measurer

    def guarded(req: dict[str, Any]) -> Any:
        try:
            return call(req)
        except ModuleMeasureFailed:  # 호출자가 FE 모듈 실패와 같은 뜻으로 올린 것(판 불일치 등) — 사유 그대로
            raise
        except Exception as e:  # noqa: BLE001 — 하네스 · 브라우저 실패는 모듈 실패로 기록한다(다시 시도하지 않음)
            raise _CallFailed(f"{e.__class__.__name__}: {str(e)[:200]}") from e

    key = f"{key_prefix}:base"
    pairs = ai_typeset.text_fields(module)
    fields = [f for f, _ in pairs]
    stored = {t["fieldPath"]: t["text"] for t in base.texts}
    differ = [f for f, txt in pairs if stored.get(f) != txt]
    if differ:  # AI 모듈 문구 ≠ 저장 문구 — 측정 요청이 저장 문구가 아닌 것을 재게 된다. 부르지 않는다
        return ModuleTypeset(ok=False, reason="bad-request", detail=f"AI 모듈 문구가 저장 칸과 다르다: {differ[:10]}")
    try:
        layout, graphics, problems = base_layout(guarded(measure_request(base, [], key)), fields, key)
        if problems:
            return ModuleTypeset(ok=False, reason="no-base-layout", problems=dict(problems))
        measurer = make_measurer(fields_measurer(_with_base(base, layout), guarded, key_prefix))
        try:
            result = ai_typeset.adjust_module(module, layout, graphics, measurer, spec, cfg, slot=base.slot)
        except (BadRequest, BadResponse):
            raise
        except ValueError as e:  # 측정 변환 밖의 ValueError = AI 입력 검사(adjust_module) 거절
            return ModuleTypeset(ok=False, reason="ai-rejected", detail=str(e)[:500])
    except ModuleMeasureFailed as e:
        return ModuleTypeset(ok=False, reason=f"fe:{e.reason}", detail=e.detail)
    except _CallFailed as e:
        return ModuleTypeset(ok=False, reason="call-failed", detail=str(e))
    except BadResponse as e:
        return ModuleTypeset(ok=False, reason="bad-response", detail=str(e)[:500])
    except BadRequest as e:
        return ModuleTypeset(ok=False, reason="bad-request", detail=str(e)[:500])
    return ModuleTypeset(ok=True, result=result)


class _CallFailed(Exception):
    """측정 호출 자체의 예외(내부 표시용)."""


def _with_base(base: ModuleBase, layout: Mapping[str, Any]) -> ModuleBase:
    from dataclasses import replace

    return replace(base, base=dict(layout))


def fields_measurer(base: ModuleBase, call: Callable[[dict[str, Any]], Any], key_prefix: str
                    ) -> Callable[[Mapping[str, Any], Sequence[Mapping[str, Any]]], dict[str, dict[str, Any] | None]]:
    """`aplus_typeset.make_measurer` 에 넣을 measure_fields. call(req) = FE 측정 함수 호출(브라우저 — 호출자). 호출마다 새 requestKey.
    모듈 실패(ModuleMeasureFailed) · 응답 모양 오류는 그대로 올린다 — 조판 시도 하나가 아니라 그 모듈의 자동 조판 전체를 멈출 일이다(호출자 처리)."""
    seq = {"n": 0}

    def measure_fields(section: Mapping[str, Any], trials: Sequence[Mapping[str, Any]]) -> dict[str, dict[str, Any] | None]:
        seq["n"] += 1
        key = f"{key_prefix}:{seq['n']}"
        by_path = check_response(call(measure_request(base, trials, key)), key)
        return {t["fieldPath"]: to_ai_measure(by_path.get(t["fieldPath"])) for t in trials}

    return measure_fields
