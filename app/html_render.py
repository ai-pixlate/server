"""⑨ 미리보기 · N6 최종 렌더 — FE 내부 렌더 경로를 서버 Chromium 으로 열어 N5 와 같은 HTML/CSS 조판으로 그리고 잰다.

계약 6.4: 미리보기와 서버 최종 촬영은 같은 HTML/CSS 틀 · 입력 · 적용값. 6.7(428행): 측정 함수 · 기대 사례는 AI, 공통 HTML/CSS 와
연결은 FE, Playwright · 폰트 준비 확인 · 함수 호출 · 채택 · 저장은 BE — 서버에서 별도 측정 알고리즘을 만들지 않는다.
방식 (가)(2026-11-19 결정): FE 앱 안의 내부 렌더 경로(`/internal/typeset-render`)를 같은 docker 네트워크의 FE 컨테이너에서 연다.

- 브라우저: worker 프로세스마다 Chromium headless shell 하나 · 페이지 하나(worker-cpu 는 `--pool=solo`). 처음 쓸 때 띄우고 재사용한다.
  `--font-render-hinting=none` — 없으면 리눅스가 글자 폭을 정수로 반올림해 N5(사용자 브라우저)와 줄바꿈이 갈린다(시제품 영어 26/29).
- 요청 허용 목록: FE 원점(토큰 헤더는 FE 가 확인하는 내부 경로 `/internal/*` 에만 — 리다이렉트는 서버가 따라가지 않고 돌려줘 새 요청이
  이 목록을 다시 거친다 · 같은 FE 정적 파일도 서버가 받아 토큰 없이 돌려준다 — 사설망 접근 차단 회피) · 바탕(이 프로세스가 가진 바이트를 `render.local` 로 응답) ·
  Pretendard 고정본(FE 가 jsDelivr 에서 읽는 같은 파일 — `FONT_FILES`, 이미지 안 사본, SHA 대조). 그 밖은 모두 막는다(외부 CDN 의존 없음).
- 실패(브라우저 · FE · 버전 불일치 · 시간 초과 · 글꼴 미준비 · 측정 실패)는 대체 촬영 없이 `RenderUnavailable` — 호출자의 기존 실패 경로
  (`<STAGE>_UNEXPECTED`, retryable)로 간다. 새 오류 코드를 만들지 않는다. 실패하면 페이지를 버리고 다음 렌더에서 새로 연다.
- 넘침 = FE 측정 엔진의 `overflow.any`(계약 6.2 D-01 · D-02: 배치된 글리프 ink, 소수 유지, 같으면 정상 · 넘으면 넘침, 허용 오차 없음).
- 토큰 · 헤더는 로그 · 오류 메시지에 넣지 않는다.

식별자(계약 6.7 — FE · AI 합의 2026-11-21):
- `rendererId` = `html-typeset/<규칙판>+chromium-<Chromium 전체 버전>` — 서버 렌더 · 측정 실행 환경.
- `bundleId` = `fe-<FE 전체 SHA 40자>` — 서버가 연 FE 빌드(`PIXLATE_FE_RENDER_REVISION`).
- 두 값 모두 렌더 고정 입력(`renderer` · `bundle`)에 들어가 지문과 불일치 검사(`common.renderer_mismatch`)에 쓰인다.
"""
from __future__ import annotations

import base64
import hashlib
import io
import logging
import os
import re
import threading
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

log = logging.getLogger(__name__)

PLAYWRIGHT_VERSION = "1.65.2"
CHROMIUM_VERSION = "159.0.8154.6"  # playwright 1.65.2 의 chromium-headless-shell — 실행 시 대조(다르면 실패)
CHROMIUM_ARGS = ("--font-render-hinting=none",)
RENDER_PATH = "/internal/typeset-render"
# A+ 모듈 측정(README 7.9 ② 「A+ 모듈 측정」 — app/flows/aplus_render.execute_render): 같은 세션(브라우저 · 글꼴 고정본 · 허용 목록 · 토큰 범위)으로
# FE A+ 내부 렌더 경로를 연다. 한 페이지만 두므로 경로가 바뀌면 페이지를 새로 연다(worker-cpu `--pool=solo` — 한 번에 하나).
APLUS_RENDER_PATH = "/internal/aplus-render"
APLUS_DESIGN_PATH = "/internal/aplus-design/"  # + `{designVersion}.json` — 디자인 바이트(고정 sha256 대조)
APLUS_READY_KEYS = ("aplusDesignVersion", "aplusDesignSha256", "aplusRendererVersion", "aplusBundleId")  # FE 준비 표시 `data-aplus-*`
APLUS_VIEWPORT = {"width": 1280, "height": 900}  # FE 1f14e6e 서버 실측(155칸) 때의 창 크기 — 모듈 캔버스 970×300 보다 크다
TOKEN_HEADER = "x-pixlate-internal-render"
INTERNAL_PREFIX = "/internal/"  # FE 가 토큰을 확인하는 경로(FE `proxy.ts` matcher) — 토큰은 여기에만 싣는다
_TOKEN_HEADER_RE = re.compile(re.escape(TOKEN_HEADER) + r"""\s*[:=]\s*[^\s,;'"]+""", re.I)


def scrub(text: str) -> str:
    """로그 · 사유에 싣는 문자열에서 내부 렌더 토큰을 가린다 — 값 자체와 `x-pixlate-internal-render: …` 머리글 형태 둘 다.
    Playwright 오류 문구(call log)는 보낸 요청 머리글을 그대로 담는다(12-07 V1 재현)."""
    tok = os.environ.get("PIXLATE_INTERNAL_RENDER_TOKEN", "")
    if tok:
        text = text.replace(tok, "<redacted>")
    return _TOKEN_HEADER_RE.sub(TOKEN_HEADER + ": <redacted>", text)
BG_PREFIX = "http://render.local/bg/"
FONT_PREFIX = "https://cdn.jsdelivr.net/gh/orioncactus/pretendard@v1.3.9/"
FONT_DIR = Path(__file__).resolve().parent / "assets" / "fonts" / "pretendard-web-1.3.9"
# FE root layout 이 읽는 CDN 경로 → (이미지 안 파일, sha256, content-type).
# 굵기: 역할 기본값 400 · 600 + 측정 굵기 다섯 단계 100 · 300 · 500 · 700 · 900(`docs/ai/open-questions.md` #101 ·
# `be-handoff.md` 6.10 — 렌더 글꼴 Thin · Light · Medium · Bold · Black 추가, BE · FE 담당). 목록 밖 굵기(200 · 800)는 막는다.
# 추가 5종은 Pretendard v1.3.9 web woff2 — 400 · 600 과 같은 배포본(npm `pretendard@1.3.9` `dist/web/static/woff2/`)의 sha256.
FONT_FILES: dict[str, tuple[str, str, str]] = {
    "dist/web/static/pretendard.css":
        ("pretendard.css", "479ddc1caf4fa5ef806598d7b7cec1b5f2d1993236eb9c82a42046bbe9c3275d", "text/css; charset=utf-8"),
    "packages/pretendard/dist/web/static/woff2/Pretendard-Thin.woff2":
        ("Pretendard-Thin.woff2", "1539755224a64719d5b18406762c476db74fcc299b9e4641ca1e9812fbc7a09b", "font/woff2"),
    "packages/pretendard/dist/web/static/woff2/Pretendard-Light.woff2":
        ("Pretendard-Light.woff2", "b7426635cce2ea2b95c9c802e43fba1c620e0dafaf25f737c069b8b4e09fa841", "font/woff2"),
    "packages/pretendard/dist/web/static/woff2/Pretendard-Regular.woff2":
        ("Pretendard-Regular.woff2", "fad853f7f47c6c8b103171e7193fa095708cdcd70850a71d93aa5379e8a61d63", "font/woff2"),
    "packages/pretendard/dist/web/static/woff2/Pretendard-Medium.woff2":
        ("Pretendard-Medium.woff2", "d03481330eeba0659ab5b87f25ceb504a35de377dd90a0d0aba2982eb2d05e2c", "font/woff2"),
    "packages/pretendard/dist/web/static/woff2/Pretendard-SemiBold.woff2":
        ("Pretendard-SemiBold.woff2", "c863f76a7de5c1ddc1ed8b2fa794964530774592c4f31407a84e2a2ae93f17f0", "font/woff2"),
    "packages/pretendard/dist/web/static/woff2/Pretendard-Bold.woff2":
        ("Pretendard-Bold.woff2", "4609c3356e536fafe38f4add0daeceb3d8595d3057bce13c428c33ddbd43d362", "font/woff2"),
    "packages/pretendard/dist/web/static/woff2/Pretendard-Black.woff2":
        ("Pretendard-Black.woff2", "c5fd0c3568fc1368a3edc0d0fbb36df029935954276e3573451b3bae09e27296", "font/woff2"),
}


def fe_origin() -> str:
    return os.getenv("PIXLATE_FE_INTERNAL_ORIGIN", "http://pixlate-fe:3000").rstrip("/")


def fe_revision() -> str:
    """발표용으로 고정한 FE 빌드 revision(FE `NEXT_PUBLIC_PIXLATE_FE_REVISION`). 비어 있으면 렌더하지 않는다."""
    return os.getenv("PIXLATE_FE_RENDER_REVISION", "").strip()


def timeout_ms() -> int:
    return int(float(os.getenv("PIXLATE_RENDER_TIMEOUT_S", "20")) * 1000)


def fe_revision_valid(rev: str) -> bool:
    """bundleId 는 FE 전체 SHA 40자다(합의 11-21). 줄인 SHA · 태그 · 빈 값은 받지 않는다."""
    return len(rev) == 40 and all(c in "0123456789abcdef" for c in rev)


# 규칙판 — 아래 중 하나라도 바꾸면 올린다(/1 → /2). 바꾸면 전환 전 고정 입력은 INPUT_CHANGED(common.renderer_mismatch).
#   서버 고정본 글꼴(FONT_FILES 파일 · SHA) · 글꼴 힌팅 옵션(CHROMIUM_ARGS) · 내부 경로 입출력 형식 · 넘침 · 줄 수 변환 ·
#   글자 크기 대조 규칙 · 출력 배율(OUTPUT_SCALE — 촬영 PNG 의 CSS px 당 픽셀 수).
# Chromium 버전은 규칙판과 따로 rendererId 에 들어간다. FE 빌드는 rendererId 가 아니라 bundleId 다.
# 2: FONT_FILES 에 Pretendard 100 · 300 · 500 · 700 · 900 추가(2026-12-01).
RULE_VERSION = 2
OUTPUT_SCALE = 1
RENDERER_VERSION = f"html-typeset/{RULE_VERSION}+chromium-{CHROMIUM_VERSION}"


def bundle_id_for(rev: str) -> str | None:
    return f"fe-{rev}" if fe_revision_valid(rev) else None


BUNDLE_ID = bundle_id_for(fe_revision())


class RenderUnavailable(RuntimeError):
    """서버 HTML 렌더를 할 수 없다 — 대체 촬영하지 않는다."""


def _sha256(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def load_fonts() -> dict[str, tuple[bytes, str]]:
    """고정본을 읽어 SHA 를 대조한다. 하나라도 다르면 렌더하지 않는다(FE 와 다른 글꼴로 그리지 않는다)."""
    out = {}
    for path, (name, want, ctype) in FONT_FILES.items():
        try:
            body = (FONT_DIR / name).read_bytes()
        except OSError as e:
            raise RenderUnavailable(f"글꼴 고정본 없음: {name}") from e
        if _sha256(body) != want:
            raise RenderUnavailable(f"글꼴 고정본 SHA 불일치: {name}")
        out[path] = (body, ctype)
    return out


class _Session:
    """프로세스 안 브라우저 · 페이지 하나. 렌더는 한 번에 하나(잠금)."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.pw = self.browser = self.ctx = self.page = None
        self.path: str | None = None  # 지금 페이지가 연 FE 내부 경로(RENDER_PATH | APLUS_RENDER_PATH)
        self.backgrounds: dict[str, bytes] = {}
        self.fonts: dict[str, tuple[bytes, str]] = {}
        self.fonts_served: dict[str, str] = {}  # 이번 페이지가 실제로 받은 글꼴 → sha256(렌더 기록용)
        self.blocked: list[str] = []

    # -- 네트워크 -------------------------------------------------------------------------------------------
    def _route(self, route, request) -> None:
        url = request.url
        if url.startswith(fe_origin() + "/"):
            # FE 원점 요청은 모두 서버가 대신 받아(리다이렉트 따라가지 않음) 그대로 돌려준다. 토큰은 FE 가 확인하는 내부 경로
            # (`proxy.ts` matcher `/internal/:path*`)에만 싣는다. continue_(headers=) 는 바꾼 머리글을 리다이렉트 요청에도 싣기 때문에
            # (Playwright route.continue 문서) 쓰지 않는다 — 리다이렉트는 브라우저가 새 요청으로 따라가고 이 허용 목록을 다시 거친다.
            # 문서만 대신 받고 정적 파일을 continue_ 하면 Chromium 사설망 접근 차단(PNA — 대신 받은 문서는 주소 공간을 모름)에 걸려
            # /_next 파일이 막힌다(12-03 FE 8ba8ca70 실측) — 그래서 같은 원점은 전부 같은 방식으로 받는다.
            internal = url.startswith(fe_origin() + INTERNAL_PREFIX)
            headers = {**request.headers, TOKEN_HEADER: os.environ.get("PIXLATE_INTERNAL_RENDER_TOKEN", "")} if internal else None
            try:
                route.fulfill(response=route.fetch(headers=headers, max_redirects=0))
            except Exception as e:  # noqa: BLE001 — FE 꺼짐 · 연결 거부 · 시간 초과 · 페이지/컨텍스트 닫힘
                # route.fetch 오류 문구(Playwright call log)에는 보낸 요청 머리글 — 내부 렌더 토큰 — 이 그대로 들어간다. 처리기 밖으로
                # 내보내면 Playwright 가 'Error occurred in event listener' 로 예외를 통째로 기록한다(12-07 V1 재현). 여기서 받아
                # 오류 종류 · 경로 · 가린 첫 줄만 남기고 요청을 실패로 끝낸다 — 페이지 열기는 시간 초과를 기다리지 않고 기존 사유 경로로 실패한다.
                first = scrub((str(e).strip().splitlines() or [""])[0])[:160]
                log.warning("FE 원점 요청 실패(%s) path=%s internal=%s — %s", e.__class__.__name__, urlsplit(url).path[:120], internal, first)
                try:
                    route.abort()
                except Exception as e2:  # noqa: BLE001 — 페이지 · 컨텍스트가 이미 닫힘
                    log.info("FE 원점 요청 중단 실패(%s) path=%s", e2.__class__.__name__, urlsplit(url).path[:120])
            return
        if url.startswith(BG_PREFIX):
            body = self.backgrounds.get(url[len(BG_PREFIX):])
            if body is None:
                route.fulfill(status=404, body=b"")
            else:
                route.fulfill(status=200, body=body, content_type="image/png")
            return
        if url.startswith(FONT_PREFIX) and url[len(FONT_PREFIX):] in self.fonts:
            body, ctype = self.fonts[url[len(FONT_PREFIX):]]
            self.fonts_served[url[len(FONT_PREFIX):]] = _sha256(body)
            route.fulfill(status=200, body=body, content_type=ctype, headers={"access-control-allow-origin": "*"})
            return
        self.blocked.append(url.split("?", 1)[0][:120])
        route.abort()

    # -- 열기 · 닫기 ----------------------------------------------------------------------------------------
    def _open(self, path: str = RENDER_PATH) -> None:
        if not os.environ.get("PIXLATE_INTERNAL_RENDER_TOKEN"):
            raise RenderUnavailable("내부 렌더 토큰 설정 없음")
        if not fe_revision():
            raise RenderUnavailable("고정할 FE revision 설정 없음(PIXLATE_FE_RENDER_REVISION)")
        if not fe_revision_valid(fe_revision()):
            raise RenderUnavailable("PIXLATE_FE_RENDER_REVISION 이 FE 전체 SHA 40자(소문자 16진수)가 아니다")
        from playwright.sync_api import sync_playwright

        self.fonts = load_fonts()
        if self.pw is None:
            self.pw = sync_playwright().start()
        if self.browser is None:
            self.browser = self.pw.chromium.launch(args=list(CHROMIUM_ARGS))
            if self.browser.version != CHROMIUM_VERSION:
                raise RenderUnavailable(f"Chromium 버전 불일치: {self.browser.version} ≠ {CHROMIUM_VERSION}")
        self.ctx = self.browser.new_context(device_scale_factor=OUTPUT_SCALE, viewport={"width": 1000, "height": 1000})
        self.ctx.route("**/*", self._route)
        self.page = self.ctx.new_page()
        resp = self.page.goto(fe_origin() + path, wait_until="load", timeout=timeout_ms())
        if resp is None or resp.status != 200:
            raise RenderUnavailable(f"FE 내부 렌더 경로 응답 {resp.status if resp else '없음'}")
        self.page.wait_for_function("document.documentElement.dataset.internalRender === 'ready'", timeout=timeout_ms())
        got = self.page.evaluate("document.documentElement.dataset.feRevision")
        if got != fe_revision():
            raise RenderUnavailable(f"FE revision 불일치: {str(got)[:40]} ≠ {fe_revision()[:40]}")
        self.path = path

    def reset(self) -> None:
        """페이지 · context 를 버린다(브라우저는 둔다). 시간 초과 · 실패 뒤 다음 렌더가 새 페이지로 연다."""
        for obj in (self.page, self.ctx):
            try:
                if obj is not None:
                    obj.close()
            except Exception:  # noqa: BLE001 — 닫기 실패는 무시하고 새로 연다
                pass
        self.page = self.ctx = self.path = None
        self.backgrounds.clear()

    def close(self) -> None:
        self.reset()
        for obj, meth in ((self.browser, "close"), (self.pw, "stop")):
            try:
                if obj is not None:
                    getattr(obj, meth)()
            except Exception:  # noqa: BLE001
                pass
        self.browser = self.pw = None

    # -- 렌더 ----------------------------------------------------------------------------------------------
    def render(self, background_png: bytes, width: int, height: int, api_blocks: list[dict[str, Any]]) -> dict[str, Any]:
        with self.lock:
            try:
                if self.page is None or self.path != RENDER_PATH:  # A+ 경로가 열려 있으면 원본 경로로 새로 연다
                    self.reset()
                    self._open(RENDER_PATH)
                name = _sha256(background_png)[:32] + ".png"
                self.backgrounds = {name: background_png}  # 이전 작업 바탕을 남기지 않는다
                req = {"sectionId": 0, "width": width, "height": height, "backgroundUrl": BG_PREFIX + name, "blocks": api_blocks}
                self.page.set_viewport_size({"width": width, "height": height})
                res = self.page.evaluate(
                    "([req, ms]) => Promise.race([window.__pixlateRender.render(req),"
                    " new Promise((r) => setTimeout(() => r({ok: false, reason: 'timeout', detail: ms + 'ms'}), ms))])",
                    [req, timeout_ms()])
                if not isinstance(res, dict) or not res.get("ok"):
                    reason = res.get("reason") if isinstance(res, dict) else "응답 없음"
                    raise RenderUnavailable(f"내부 렌더 실패: {reason} {str((res or {}).get('detail', ''))[:120]}")
                png = self.page.locator("[data-render-section]").screenshot(type="png", timeout=timeout_ms())
                return {"png": png, "blocks": res["blocks"], "fonts": dict(self.fonts_served)}
            except RenderUnavailable:
                self.reset()
                raise
            except Exception as e:  # noqa: BLE001 — Playwright 오류 · 시간 초과 · 페이지 손상
                self.reset()
                raise RenderUnavailable(f"내부 렌더 오류: {e.__class__.__name__}") from e

    # -- 준비 확인(D.3) ------------------------------------------------------------------------------------
    def _page_ready(self, path: str = RENDER_PATH) -> bool:
        """열린 페이지가 아직 쓸 수 있는지 — 같은 경로 · 준비 표시 · FE revision 만 본다(네트워크 요청 없음)."""
        if self.path != path:
            return False
        try:
            got = self.page.evaluate("[document.documentElement.dataset.internalRender, document.documentElement.dataset.feRevision]")
        except Exception:  # noqa: BLE001 — 페이지 손상 · 브라우저 종료
            return False
        return got == ["ready", fe_revision()]

    def ready(self, path: str = RENDER_PATH) -> str | None:
        """렌더 시도를 잡기 전에 FE 내부 렌더 경로가 준비됐는지 본다. 준비됐으면 None, 아니면 사유(토큰 · 값 없음).
        열린 페이지가 같은 경로면 그대로 확인하고, 없거나 상했거나 다른 경로면 렌더와 같은 조건(`_open`)으로 새로 연다."""
        with self.lock:
            if self.page is not None and self._page_ready(path):
                return None
            try:
                self.reset()
                self._open(path)
                return None
            except RenderUnavailable as e:
                self.reset()
                return str(e)
            except Exception as e:  # noqa: BLE001 — 브라우저 기동 실패 · 브라우저 종료 · FE 이름 풀이 실패 — 다음 확인에서 새로 띄운다
                self.close()
                # 운영 로그에서 원인을 알 수 있게 첫 줄만 붙인다(가림을 거친 뒤 — 오류 문구에 요청 머리글이 섞여도 토큰은 남지 않는다)
                first = scrub((str(e).strip().splitlines() or [""])[0])[:120]
                return f"내부 렌더 열기 오류: {e.__class__.__name__}" + (f" — {first}" if first else "")

    # -- A+ 모듈 측정 ---------------------------------------------------------------------------------------
    def aplus_ready(self) -> str | None:
        return self.ready(APLUS_RENDER_PATH)

    def render_aplus(self, req: dict[str, Any], images: dict[str, bytes], expect: dict[str, str],
                     capture: bool = False) -> dict[str, Any]:
        """FE A+ 내부 렌더. 렌더 전에 FE 준비 표시(`data-aplus-*`)와 디자인 바이트 sha256 이 `expect`(작업 고정 값)와 같은지 보고, 다르면
        그리지 않는다(`rendered` False · `mismatch` 이름 목록). 같으면 `window.__pixlateAplusRender.render(req)` 응답을 그대로 돌려준다(변환 ·
        반올림 없음). 이미지 바이트는 `render.local` 로 이 프로세스가 준다(외부 요청 없음). 측정(capture False)은 그림(PNG)을 찍지 않는다.
        N6 최종 렌더(capture True)는 성공 응답(`ok: true`)을 받은 뒤에만 그 모듈(`[data-render-module=<moduleId>][data-render-state=ready]`)을
        촬영해 `png` 로 함께 돌려준다(FE 1f14e6e aplus-render-host — 「성공 응답을 받은 뒤에만 촬영」 · 섹션 렌더의 `[data-render-section]` 촬영과
        같은 방식). 실패 응답이면 찍지 않는다(`png` 없음)."""
        with self.lock:
            try:
                if self.page is None or self.path != APLUS_RENDER_PATH:
                    self.reset()
                    self._open(APLUS_RENDER_PATH)
                self.backgrounds = dict(images)  # 이전 작업 파일을 남기지 않는다
                ident = self.page.evaluate("Object.fromEntries(Object.entries(document.documentElement.dataset))") or {}
                got = {k: ident.get(k) for k in APLUS_READY_KEYS}
                status, b64 = self.page.evaluate(
                    "async (v) => { const r = await fetch(" + repr(APLUS_DESIGN_PATH) + " + encodeURIComponent(v) + '.json');"
                    " const b = new Uint8Array(await r.arrayBuffer()); let s = ''; for (const x of b) s += String.fromCharCode(x);"
                    " return [r.status, btoa(s)]; }", expect["aplusDesignVersion"])
                design_sha = _sha256(base64.b64decode(b64)) if status == 200 else None
                mismatch = [k for k in APLUS_READY_KEYS if got[k] != expect[k]]
                if design_sha != expect["aplusDesignSha256"]:
                    mismatch.append("designBytes")
                if mismatch:
                    return {"rendered": False, "mismatch": mismatch, "identity": got, "design_sha256": design_sha}
                self.page.set_viewport_size(APLUS_VIEWPORT)
                res = self.page.evaluate(
                    "([req, ms]) => Promise.race([window.__pixlateAplusRender.render(req),"
                    " new Promise((r) => setTimeout(() => r({ok: false, reason: 'timeout', detail: ms + 'ms'}), ms))])",
                    [req, timeout_ms()])
                if isinstance(res, dict) and res.get("reason") == "timeout":
                    self.reset()  # 시간 초과 뒤 페이지를 믿지 않는다 — 다음 렌더가 새로 연다
                out = {"rendered": True, "response": res, "identity": got, "design_sha256": design_sha,
                       "fonts": dict(self.fonts_served)}
                if capture and isinstance(res, dict) and res.get("ok") is True:
                    sel = f'[data-render-module="{int(req["moduleId"])}"][data-render-state="ready"]'
                    out["png"] = self.page.locator(sel).screenshot(type="png", timeout=timeout_ms())
                return out
            except RenderUnavailable:
                self.reset()
                raise
            except Exception as e:  # noqa: BLE001 — Playwright 오류 · 시간 초과 · 페이지 손상
                self.reset()
                raise RenderUnavailable(f"A+ 내부 렌더 오류: {e.__class__.__name__}") from e

    def measure_aplus(self, req: dict[str, Any], expect: dict[str, str]) -> dict[str, Any]:
        """FE A+ 조판 측정 함수(`window.__pixlateAplusMeasure.measure(req)` — FE 제안 형식, 미확정 · app/flows/aplus_typeset_measure).
        같은 A+ 내부 경로 페이지 · 준비 표시 · 디자인 바이트 대조(render_aplus 와 같은 규칙)를 거친 뒤 부르고 응답을 그대로 돌려준다(변환 없음).
        이미지 바이트 · 촬영은 없다(측정 함수는 이미지를 그리지 않는다). 함수가 페이지에 없으면 RenderUnavailable(그 FE 판에 측정 함수 없음)."""
        with self.lock:
            try:
                if self.page is None or self.path != APLUS_RENDER_PATH:
                    self.reset()
                    self._open(APLUS_RENDER_PATH)
                self.backgrounds = {}
                ident = self.page.evaluate("Object.fromEntries(Object.entries(document.documentElement.dataset))") or {}
                got = {k: ident.get(k) for k in APLUS_READY_KEYS}
                status, b64 = self.page.evaluate(
                    "async (v) => { const r = await fetch(" + repr(APLUS_DESIGN_PATH) + " + encodeURIComponent(v) + '.json');"
                    " const b = new Uint8Array(await r.arrayBuffer()); let s = ''; for (const x of b) s += String.fromCharCode(x);"
                    " return [r.status, btoa(s)]; }", expect["aplusDesignVersion"])
                design_sha = _sha256(base64.b64decode(b64)) if status == 200 else None
                mismatch = [k for k in APLUS_READY_KEYS if got[k] != expect[k]]
                if design_sha != expect["aplusDesignSha256"]:
                    mismatch.append("designBytes")
                if mismatch:
                    return {"measured": False, "mismatch": mismatch, "identity": got, "design_sha256": design_sha}
                if not self.page.evaluate("typeof window.__pixlateAplusMeasure?.measure === 'function'"):
                    raise RenderUnavailable("이 FE 판에 A+ 조판 측정 함수(__pixlateAplusMeasure)가 없다")
                self.page.set_viewport_size(APLUS_VIEWPORT)  # render_aplus 와 같은 창(FE M6 실측 e2e 도 1280×900)
                res = self.page.evaluate(
                    "([req, ms]) => Promise.race([window.__pixlateAplusMeasure.measure(req),"
                    " new Promise((r) => setTimeout(() => r({ok: false, reason: 'timeout', detail: ms + 'ms'}), ms))])",
                    [req, timeout_ms()])
                if isinstance(res, dict) and res.get("reason") == "timeout":
                    self.reset()
                return {"measured": True, "response": res, "identity": got, "design_sha256": design_sha,
                        "fonts": dict(self.fonts_served)}
            except RenderUnavailable:
                self.reset()
                raise
            except Exception as e:  # noqa: BLE001
                self.reset()
                raise RenderUnavailable(f"A+ 조판 측정 오류: {e.__class__.__name__}") from e


_SESSION = _Session()
_DEFERRED = {"count": 0}  # 이 프로세스에서 연속으로 미룬 횟수(로그용) — 준비되면 0


def ensure_ready() -> str | None:
    """렌더 작업 진입점(app.tasks)이 시도를 임대하기 전에 부른다(D.3). None = 그려도 된다.
    사유가 있으면 호출자는 시도를 잡지 않고 끝낸다 — 시도는 pending 그대로(실패 기록 · 재시도 소모 · 이미지 변경 없음),
    복구 sweep(recovery._pending, PIXLATE_DISPATCH_STALE_S)이 다시 보낸다."""
    reason = _SESSION.ready()
    _DEFERRED["count"] = 0 if reason is None else _DEFERRED["count"] + 1
    return reason


def ensure_aplus_ready() -> str | None:
    """A+ 모듈 측정 진입점(app.tasks.run_aplus_render)용 — `ensure_ready` 와 같은 규칙으로 FE A+ 내부 렌더 경로를 본다."""
    reason = _SESSION.aplus_ready()
    _DEFERRED["count"] = 0 if reason is None else _DEFERRED["count"] + 1
    return reason


def render_aplus(req: dict[str, Any], images: dict[str, bytes], expect: dict[str, str], capture: bool = False) -> dict[str, Any]:
    """A+ 모듈 렌더(`_Session.render_aplus`) — 측정(capture False) · N6 최종 렌더 촬영(capture True). 렌더할 수 없으면 RenderUnavailable."""
    if capture:
        return _SESSION.render_aplus(req, images, expect, capture=True)
    return _SESSION.render_aplus(req, images, expect)  # 측정 경로 호출 모양 그대로


def measure_aplus(req: dict[str, Any], expect: dict[str, str]) -> dict[str, Any]:
    """A+ 조판 측정(`_Session.measure_aplus`) — N4 자동 조판 연결용(작업 흐름 미연결). 측정할 수 없으면 RenderUnavailable."""
    return _SESSION.measure_aplus(req, expect)


def _ink_visible(ink: dict[str, float] | None, width: int, height: int) -> bool:
    """글자 ink 가 섹션 안에 조금이라도 있는가(기록용 — 판정에 쓰지 않는다, Pillow 기록과 같은 의미)."""
    if not ink:
        return False
    return ink["right"] > 0 and ink["bottom"] > 0 and ink["left"] < width and ink["top"] < height


def render(background_png: bytes, blocks: list[Any]) -> Any:
    """`typeset.render` 와 같은 반환 모양(RenderResult)으로 그린다. blocks = `render_input.RenderBlockInput` 목록."""
    from PIL import Image

    from app import typeset

    with Image.open(io.BytesIO(background_png)) as im:
        width, height = im.size
    out = typeset.RenderResult(png=b"", width=width, height=height)
    # 그릴 글자가 없어도 같은 경로로 촬영한다(바탕만) — Pillow 와 같은 크기 · 같은 결과 형태
    res = _SESSION.render(background_png, width, height, [b.api for b in blocks])
    with Image.open(io.BytesIO(res["png"])) as shot:
        if shot.size != (width, height):
            _SESSION.reset()
            raise RenderUnavailable(f"촬영 크기 불일치: {shot.size} ≠ {(width, height)}")
    by_id = {int(x["blockId"]): x for x in res["blocks"]}
    for b in blocks:
        bid = int(b.api["blockId"])
        m = (by_id.get(bid) or {}).get("measure") or {}
        if not m.get("ok"):
            _SESSION.reset()
            raise RenderUnavailable(f"블록 {bid} 측정 실패: {m.get('reason', '결과 없음')}")
        # 지정 크기(기준 크기 × 셀러 배율) 그대로 그렸는가 — Chromium 은 글자 크기를 10000px 에서 자른다(2026-11-19 실측: 배율 1e3 · 1e9 · 1e300
        # 모두 10000px). 적용값과 다른 크기로 그린 그림을 넘침으로 채택하지 않는다 — 그릴 수 없는 입력은 실패(Pillow 때와 같은 결과).
        want = float(b.api["style"]["fontSizePx"]) * float(b.api["style"]["fontScale"])
        got = m.get("fontPx")
        # 허용 차: 상대 1e-7(+1e-6px) — 단정밀도 반올림(상대 약 6e-8)만 허용한다. 실측(11-19): 0.1 · 9999.99 · 10000px 은 그대로,
        # 10000.01px 은 10000 으로 잘린다 → 0.01px 차이도 실패로 잡아야 하므로 이보다 넓히지 않는다
        if not isinstance(got, (int, float)) or abs(got - want) > want * 1e-7 + 1e-6:
            _SESSION.reset()
            raise RenderUnavailable(f"블록 {bid} 글자 크기를 지정대로 그릴 수 없다: 지정 {want:.6g}px · 실제 {got}")
        overflow = bool((m.get("overflow") or {}).get("any"))
        # 측정 원본(ink · 방향 overflow)을 버리지 않고 남긴다 — 경계 판정(app.boundary)의 입력. 측정 · 넘침 의미는 그대로다
        out.blocks[bid] = typeset.BlockRender(overflow=overflow, applied=b.applied, source=b.source, lines=len(m.get("lines") or []),
                                              ink_visible=_ink_visible(m.get("ink"), width, height) if overflow else True,
                                              measure=m, text_height_px=(by_id.get(bid) or {}).get("textHeightPx"))
    out.png = res["png"]
    return out
