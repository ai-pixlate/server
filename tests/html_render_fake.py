"""서버 HTML 렌더(app/html_render.py)의 브라우저 세션 대역 — 시험 환경에는 FE 컨테이너 · Chromium 이 없다.

`_Session.render(바탕, 폭, 높이, renderInput 블록)` 과 같은 모양으로 돌려준다. 촬영 PNG = 바탕 그대로(크기 같음).
측정은 **흐름 시험용 근사**다(실제 판정 기준이 아니다 — 실제 줄바꿈 · ink 는 FE 측정 엔진, 로컬 · dev 대조로 본다).
근사값은 실제 모듈 측정(2026-11-19, 리눅스 Chromium 159 · Pretendard, 영어 29블록 — plans/html-renderer-proto-20261119
tools/fake_calibration.py · edge_cases_check.py)에서 가져왔다:
  - 그려지는 글자 크기 = fontSizePx × fontScale, 단 10000px 에서 잘린다(실측: 지정 28000 · 2.8e10 · 2.8e301px → 모두 10000px).
    서버(app/html_render.py)는 측정 글자 크기가 지정과 다르면 실패시킨다
  - 글자당 폭: 굵기 400 = 0.42em, 600 = 0.46em(실측 중앙값). 공백 단위로 박스 폭 안에서 줄을 나눈다(긴 낱말은 그대로 넘친다)
  - 줄 높이 = 글자 크기 × lineHeightRatio
  - ink: 윗변 = 블록 윗변 + 0.18em(실측 중앙값), 아랫변 = 줄 상자 합 − 0.06em, 가로 = 박스 왼쪽부터 가장 긴 줄 폭. 박스를 넘으면 넘침(방향별)
받은 입력은 `calls` 에 남겨 시험이 대조한다. `fail_with` 를 넣으면 그 예외를 낸다.
실제 브라우저 경로(요청 허용 목록 · 토큰 · 시간 초과 · 버전 확인)는 tests/test_html_render.py 가 Playwright 대역으로 따로 본다.
"""
from __future__ import annotations

from typing import Any

CHROMIUM_FONT_PX_MAX = 10000.0
EM_ADVANCE = {400: 0.42, 600: 0.46}
INK_TOP_EM = 0.18
INK_BOTTOM_INSET_EM = 0.06


def _measure(text: str, box: dict[str, float], style: dict[str, Any]) -> dict[str, Any]:
    want = float(style["fontSizePx"]) * float(style["fontScale"])
    px = min(want, CHROMIUM_FONT_PX_MAX)
    adv = EM_ADVANCE.get(int(style["fontWeight"]), 0.42) * px
    lines: list[str] = []
    for para in text.split("\n"):
        cur = ""
        for word in para.split():
            trial = f"{cur} {word}" if cur else word
            if cur and len(trial) * adv > box["w"]:
                lines.append(cur)
                cur = word
            else:
                cur = trial
        lines.append(cur)
    width = max((len(line) * adv for line in lines), default=0.0)
    height = len(lines) * px * float(style["lineHeightRatio"])
    # 글자 ink 윗변은 줄 상자 윗변보다 아래다 — 섹션 맨 아래 1px 박스면 글자가 섹션 밖(실측: ink_visible false)
    ink = {"left": box["x"], "top": box["y"] + INK_TOP_EM * px, "right": box["x"] + width,
           "bottom": box["y"] + height - INK_BOTTOM_INSET_EM * px}
    sides = {"left": False, "top": False, "right": ink["right"] > box["x"] + box["w"], "bottom": ink["bottom"] > box["y"] + box["h"]}
    sides["any"] = any(sides.values())
    return {"ok": True, "fontPx": px, "lines": [{"text": line} for line in lines], "ink": ink, "overflow": sides,
            "blockRect": {"left": box["x"], "top": box["y"], "right": box["x"] + box["w"], "bottom": box["y"] + box["h"]}}


class FakeSession:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.fail_with: Exception | None = None
        self.not_ready: str | None = None  # 값이 있으면 준비 확인(ready)이 그 사유를 돌려준다 — FE 미기동 상황(D.3)
        self.ready_calls = 0
        # 측정 주입(경계 판정 시험용): blockId → 측정 dict 에 덮어쓸 값(예: {"ink": {...}}) 또는 (측정, 블록 입력, 섹션 폭, 높이) →
        # 덮어쓸 값 함수. 근사 측정으로는 「경계와 정확히 같은 ink」 를 만들기 어려워 둔다 — 실제 측정이 아니다
        self.measure_override: dict[int, Any] = {}
        # FE 내부 렌더의 textHeightPx(원본 자동 높이) — 기본은 줄 상자 높이 합(근사). blockId → 값(None 이면 응답에서 뺀다 — 옛 FE 번들)
        self.text_height_override: dict[int, Any] = {}

    def ready(self) -> str | None:
        self.ready_calls += 1
        return self.not_ready

    def render(self, background_png: bytes, width: int, height: int, api_blocks: list[dict[str, Any]]) -> dict[str, Any]:
        self.calls.append({"width": width, "height": height, "blocks": api_blocks})
        if self.fail_with is not None:
            raise self.fail_with
        blocks = []
        for b in api_blocks:
            m = _measure(b["text"], b["box"], b["style"])
            patch = self.measure_override.get(int(b["blockId"]))
            if callable(patch):
                patch = patch(m, b, width, height)
            if patch:
                m = {**m, **patch}
            item = {"blockId": int(b["blockId"]), "measure": m,
                    "textHeightPx": len(m.get("lines") or []) * float(m.get("fontPx") or 0) * float(b["style"]["lineHeightRatio"])}
            if int(b["blockId"]) in self.text_height_override:
                th = self.text_height_override[int(b["blockId"])]
                if th is None:
                    del item["textHeightPx"]
                else:
                    item["textHeightPx"] = th
            blocks.append(item)
        return {"png": background_png, "blocks": blocks, "fonts": {}}

    # -- A+ 모듈 측정(`_Session.aplus_ready` · `render_aplus`) ----------------------------------------------------------
    # 응답은 흐름 시험용 근사다(실제 판정 기준이 아니다): 요청의 판 식별을 그대로 돌려주고, 글 칸은 캔버스 안 상자 · ink 로, 이미지 칸은
    # 넘긴 fit 으로 그렸다고 답한다. 글자 크기 두 필드: 기본 16px, 셀러 배율 칸 = 16 × fontScale 을 '%.6g' 로(FE 1f14e6e 실측 모양).
    # `aplus_response` = 함수(req, expect) → 응답으로 바꾼다. `aplus_mismatch` 를 넣으면 FE 판 불일치로 그리지 않는다.
    aplus_not_ready: str | None = None
    aplus_response: Any = None
    aplus_mismatch: list[str] | None = None

    def aplus_ready(self) -> str | None:
        self.ready_calls += 1
        return self.aplus_not_ready

    # N6 A+ 최종 렌더 촬영(capture=True): 성공 응답일 때만 970×300 PNG(모듈 id 로 색을 달리한 단색 — 흐름 시험용). `aplus_shot_size` 로 크기를 바꾼다.
    aplus_shot_size: tuple[int, int] = (970, 300)

    def render_aplus(self, req: dict[str, Any], images: dict[str, bytes], expect: dict[str, str], capture: bool = False) -> dict[str, Any]:
        self.calls.append({"aplus": req, "images": dict(images), "expect": dict(expect), "capture": capture})
        if self.fail_with is not None:
            raise self.fail_with
        for img in req["images"]:  # 요청의 이미지 주소는 서버가 render.local 로 줄 바이트가 있어야 한다
            assert img["url"].rsplit("/", 1)[-1] in images, img["url"]
        if self.aplus_mismatch:
            return {"rendered": False, "mismatch": list(self.aplus_mismatch), "identity": {}, "design_sha256": None}
        resp = (self.aplus_response or aplus_echo_response)(req, expect)
        out = {"rendered": True, "response": resp, "identity": dict(expect), "design_sha256": expect["aplusDesignSha256"], "fonts": {}}
        if capture and isinstance(resp, dict) and resp.get("ok") is True:
            out["png"] = _module_png(int(req["moduleId"]), self.aplus_shot_size)
            self.calls[-1]["shot"] = True  # 촬영함(성공 응답 뒤에만)
        return out

    # N4 자동 조판 측정(`measure_aplus` — FE `__pixlateAplusMeasure.measure` 대역). `aplus_measure` = 함수(req) → FE 측정 응답.
    # 없으면 RenderUnavailable(그 FE 판에 측정 함수 없음 — 실제 세션과 같은 예외). 근사 측정이 아니라 시험이 응답을 정한다.
    aplus_measure: Any = None

    def measure_aplus(self, req: dict[str, Any], expect: dict[str, str]) -> dict[str, Any]:
        import copy

        from app.html_render import RenderUnavailable

        self.calls.append({"measure": copy.deepcopy(req), "expect": dict(expect)})
        if self.fail_with is not None:
            raise self.fail_with
        if self.aplus_mismatch:
            return {"measured": False, "mismatch": list(self.aplus_mismatch), "identity": {}, "design_sha256": None}
        if self.aplus_measure is None:
            raise RenderUnavailable("대역: 이 FE 판에 A+ 조판 측정 함수가 없다")
        return {"measured": True, "response": self.aplus_measure(req), "identity": dict(expect),
                "design_sha256": expect["aplusDesignSha256"], "fonts": {}}

    def reset(self) -> None:
        pass

    def close(self) -> None:
        pass


def _module_png(module_id: int, size: tuple[int, int]) -> bytes:
    import io

    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", size, ((module_id * 37) % 256, (module_id * 91) % 256, 200)).save(buf, format="PNG")
    return buf.getvalue()


def _path(x: dict[str, Any]) -> str:
    return x["field"] if x.get("itemIndex") is None else f"items[{x['itemIndex']}].{x['field']}"


def aplus_echo_response(req: dict[str, Any], expect: dict[str, str]) -> dict[str, Any]:
    """FE A+ 내부 렌더 성공 응답(8ba8ca70 + 1f14e6e 모양)의 흐름 시험용 근사."""
    texts = []
    for i, t in enumerate(req["texts"]):
        adj = t.get("layoutAdjust") or {}
        box = dict(adj["box"]) if adj.get("box") else {"x": 40, "y": 10 + 30 * (i % 8), "w": 400, "h": 24}
        if not t["text"].strip():
            texts.append({"textSlotId": t["textSlotId"], "fieldPath": _path(t), "status": "empty", "ink": None, "appliedBox": box,
                          "judgeBox": None, "inkOverflow": None, "lineCount": 0, "domDelta": None,
                          "baseFontSizePx": None, "appliedFontSizePx": None})
            continue
        scale = adj.get("fontScale")
        applied = 16 if scale is None else float(format(16 * float(scale), ".6g"))
        texts.append({"textSlotId": t["textSlotId"], "fieldPath": _path(t), "status": "measured",
                      "ink": {"left": box["x"] + 1, "top": box["y"] + 2, "right": box["x"] + 100, "bottom": box["y"] + 20},
                      "appliedBox": box, "judgeBox": box,
                      "inkOverflow": {"left": False, "right": False, "top": False, "bottom": False, "any": False},
                      "lineCount": 1, "domDelta": {"left": 0, "top": 0, "width": 0, "height": 0},
                      "baseFontSizePx": 16, "appliedFontSizePx": applied})
    images = [{"imageSlotId": im["imageSlotId"], "fieldPath": _path(im), "status": "drawn", "box": {"x": 600, "y": 0, "w": 300, "h": 300},
               "appliedFit": im["appliedFit"], "reason": None, "naturalWidth": im["width"], "naturalHeight": im["height"]}
              for im in req["images"]]
    return {"ok": True, "moduleId": req["moduleId"], "canvas": {"width": 970, "height": 300, "scale": 1},
            "overflow": {str(t["textSlotId"]): False for t in texts}, "texts": texts, "images": images,
            "specVersion": req["specVersion"], "specSha256": req["specSha256"], "designVersion": req["designVersion"],
            "designSha256": req["designSha256"], "rendererVersion": req["rendererVersion"], "bundleId": expect["aplusBundleId"]}
