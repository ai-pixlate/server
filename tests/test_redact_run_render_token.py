"""로그 정제 래퍼(deploy/bin/redact_run.py) — 내부 렌더 토큰(12-07 V1 재현 사례).
정제기는 시작할 때 자기 환경의 비밀 값을 읽으므로, 환경을 정한 뒤 모듈을 새로 읽는다. 값은 식별용 가짜 값이다."""
from __future__ import annotations

import importlib.util
import pathlib

FAKE_TOKEN = "FAKE-RENDER-TOKEN-7f3a9c41"
PATH = pathlib.Path(__file__).resolve().parents[1] / "deploy" / "bin" / "redact_run.py"
LINE = (
    "playwright ERROR Error occurred in event listener ... Route.fetch: connect ECONNREFUSED pixlate-fe:3000 "
    f"- x-pixlate-internal-render: {FAKE_TOKEN} path=/internal/typeset-render value={FAKE_TOKEN}"
)


def _load(monkeypatch, token):
    if token is None:
        monkeypatch.delenv("PIXLATE_INTERNAL_RENDER_TOKEN", raising=False)
    else:
        monkeypatch.setenv("PIXLATE_INTERNAL_RENDER_TOKEN", token)
    spec = importlib.util.spec_from_file_location("redact_run_under_test", PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_token_env_value_is_masked_anywhere(monkeypatch):
    m = _load(monkeypatch, FAKE_TOKEN)
    assert "PIXLATE_INTERNAL_RENDER_TOKEN" in m.SECRET_ENV and FAKE_TOKEN in m.LITERALS
    out = m.redact(LINE)
    assert FAKE_TOKEN not in out and out.count("<redacted>") >= 2
    # 원인 추적 정보는 남는다
    assert "Error occurred in event listener" in out and "ECONNREFUSED" in out and "path=/internal/typeset-render" in out


def test_header_form_is_masked_without_env_value(monkeypatch):
    m = _load(monkeypatch, None)
    out = m.redact(f"- X-Pixlate-Internal-Render: {FAKE_TOKEN}")
    assert out == "- X-Pixlate-Internal-Render: <redacted>"
