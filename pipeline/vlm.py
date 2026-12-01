"""VLM·LLM 호출 — ① 섹션 분해의 긴 구간 경계 선택 [pipeline.md 단계표 ①] · ③ `llm_assist` [pipeline.md 7.2절].

③ 호출자(`GeminiMergeAssistant` · `ReplayMergeAssistant`)는 파일 끝에 있다. 실패는 ①과 같은 `VlmError`로 전파한다
(open-questions #37). ③ 호출자는 시간 제한(`merge.llm_timeout_s`)을 SDK `HttpOptions.timeout`으로 넘기고, SDK 시도 횟수는
명시적으로 1회로 고정한다. ③ · ⑧ 번역 · ⑧ 번역문 LLM 규제 판정은 일시적 오류만 호출부에서 최대 1회 재요청한다.

아래는 ① 설명이다.

- 모델·온도는 config `[section]`(`vlm_model` · `vlm_temperature`)에서 받는다. API 키는 환경변수
  `GEMINI_API_KEY` [dev.md 6절]. 키는 커밋하지 않는다.
- 응답은 JSON `{"boundaries": [y, ...]}`로 강제한다. y는 전달한 이미지의 픽셀 세로 좌표다.
- 이 모듈은 실패를 `VlmError`로 감싸 그대로 전파하고 대체 처리를 하지 않는다. `AnalyzeError`로 변환하지도
  않는다 — 코드가 계약 8장에 없고 오류 코드·재시도 조건은 미정이다(#25 · #37). ① 분해 실패의 대체(원본 전체를
  한 섹션으로)는 `analyze.split_or_whole`이 한다(#25, 통합 D9).
- `google-genai`는 호출 시점에만 import한다. 키 없이 도는 로컬 테스트는 가짜 호출자를 주입한다
  (`section_split.run(..., vlm=...)`).
- `seed`는 실험용이다. 기본(None)은 보내지 않는다. 고정해도 동일 응답이 보장되지는 않는다(SDK 문서).
- `ReplayBoundaryPicker`는 이전 실행의 `split_debug.json`에 기록된 응답을 순서대로 재생한다(실험용). 원본·VLM 설정·
  창별 입력 크기·프롬프트가 기록과 다르면 `VlmReplayMismatch`로 멈춘다. seed 효과를 재는 도구가 아니다.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import time
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol
from uuid import uuid4

from PIL import Image

API_KEY_ENV = "GEMINI_API_KEY"

_RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"boundaries": {"type": "array", "items": {"type": "integer"}}},
    "required": ["boundaries"],
}


class VlmError(Exception):
    """VLM 호출·응답 실패. AnalyzeError로 바꾸지 않는다 — 오류 코드·재시도 조건은 미정(#25 · #37)."""

    def __init__(self, message: str, cause: BaseException | None = None) -> None:
        self.cause = cause
        super().__init__(message if cause is None else f"{message}: {cause}")


# N2 병합 · N4 번역 전용. 다른 Gemini 호출자는 기존 정책을 유지한다.
log = logging.getLogger(__name__)
_call_scope: ContextVar[dict | None] = ContextVar("gemini_call_scope", default=None)


@contextmanager
def track_gemini_calls(attempt_id: int):
    """N2 작업이 Gemini를 시작한 뒤 전체 작업을 자동 재실행하지 않도록 추적한다."""
    state = {"attempt_id": attempt_id, "started": False}
    token = _call_scope.set(state)
    try:
        yield state
    finally:
        _call_scope.reset(token)


def _recoverable_429(error: Exception) -> bool:
    """단기 제한임이 확인된 429만 허용. RetryInfo만 있거나 사유 불명이면 거절한다."""
    raw = getattr(error, "details", {})
    if not isinstance(raw, dict):
        return False
    body = raw.get("error", raw)
    if not isinstance(body, dict):
        return False
    details = body.get("details", [])
    if not isinstance(details, list):
        return False
    # 일반 안내문 'check your plan and billing details'는 소진 근거가 아니다.
    hard = re.compile(r"perday|permonth|peryear|daily|monthly|billinglimit|spendlimit|"
                      r"paymentrequired|insufficientquota|quotaexhausted|creditexhausted", re.I)
    body_text = json.dumps(body, ensure_ascii=False)
    if hard.search(re.sub(r"[^a-zA-Z0-9]", "", body_text)) or re.search(r"limit[:= ]+0(?:\D|$)", body_text, re.I):
        return False
    def short_limit(detail: dict) -> bool:
        # RATE_LIMIT_EXCEEDED만으로는 일일 한도·미할당 한도와 구분할 수 없다.
        for field in ("quotaValue", "quota_limit_value", "quotaLimitValue"):
            if field in detail:
                try:
                    if int(detail[field]) <= 0:
                        return False
                except (TypeError, ValueError, OverflowError):
                    return False
        description = json.dumps(detail, ensure_ascii=False)
        return bool(re.search(r"perminute|persecond", re.sub(r"[^a-zA-Z]", "", description), re.I))

    short_quota = False
    for detail in details:
        if not isinstance(detail, dict):
            return False
        if detail.get("reason"):
            if detail["reason"] != "RATE_LIMIT_EXCEEDED":
                return False
            metadata = detail.get("metadata")
            if not isinstance(metadata, dict) or not short_limit(metadata):
                return False
            short_quota = True
        if str(detail.get("@type", "")).endswith("google.rpc.QuotaFailure"):
            violations = detail.get("violations")
            if not isinstance(violations, list) or not violations:
                return False
            for violation in violations:
                if not isinstance(violation, dict):
                    return False
                if not short_limit(violation):
                    return False
                short_quota = True
    return short_quota


def _retryable_gemini_error(error: Exception) -> bool:
    from google.genai.errors import APIError
    import httpx

    if isinstance(error, APIError):
        return error.code in {408, 500, 502, 503, 504} or (error.code == 429 and _recoverable_429(error))
    return isinstance(error, (httpx.ConnectTimeout, httpx.ReadTimeout, httpx.ConnectError, httpx.ReadError))


GEMINI_MAX_ATTEMPTS = 2  # _generate_with_retry의 같은 논리 요청 최대 전송 횟수(최초 포함, #170). 값을 바꾸지 않는다


def _mark_attempts(error: Exception, attempts: int, request_id: str) -> None:
    """최종 실패 예외에 전송 횟수 · 논리 요청 ID를 붙인다. 재시도 정책은 바꾸지 않고 호출자가 기록에 쓴다(③ 504 대체)."""
    try:
        error.gemini_attempts = attempts
        error.gemini_request_id = request_id
    except AttributeError:  # 속성을 받지 않는 예외 — 기록만 비고 원래 오류는 그대로 올린다
        pass


def _generate_with_retry(client, *, stage: str, **kwargs):
    """SDK는 1회 고정, 여기서만 최초 포함 최대 2회. 응답 파싱은 재시도 범위 밖이다."""
    state = _call_scope.get()
    if state is not None:
        state["started"] = True
    request_id = uuid4().hex[:12]
    task_id = state["attempt_id"] if state is not None else None
    for attempt in range(1, GEMINI_MAX_ATTEMPTS + 1):
        log.info("Gemini 호출 stage=%s task=%s request=%s attempt=%s/2", stage, task_id, request_id, attempt)
        try:
            response = client.models.generate_content(**kwargs)
        except Exception as error:
            retryable = _retryable_gemini_error(error)
            retry = attempt < GEMINI_MAX_ATTEMPTS and retryable
            log.warning("Gemini 실패 stage=%s task=%s request=%s attempt=%s/2 cause=%s code=%s retryable=%s retry=%s final=%s",
                        stage, task_id, request_id, attempt, type(error).__name__, getattr(error, "code", None),
                        retryable, retry, not retry)
            if not retry:
                _mark_attempts(error, attempt, request_id)
                raise
            time.sleep(1.0)
        else:
            log.info("Gemini 완료 stage=%s task=%s request=%s attempt=%s/2", stage, task_id, request_id, attempt)
            return response


class BoundaryPicker(Protocol):
    def __call__(self, image: Image.Image, prompt: str) -> list[int]: ...


def prompt_sha256(prompt: str) -> str:
    return hashlib.sha256(prompt.encode("utf-8")).hexdigest()[:16]


def image_sha256(image: Image.Image) -> str:
    """VLM에 실제로 넘기는 이미지(눈금 띠 포함)의 픽셀 해시. 같은 크기라도 내용이 다르면 다르다."""
    rgb = image if image.mode == "RGB" else image.convert("RGB")
    return hashlib.sha256(rgb.tobytes()).hexdigest()[:16]


def parse_boundaries(text: str) -> list[int]:
    """응답 본문(JSON)에서 정수 y 목록을 꺼낸다. 형식이 다르면 VlmError."""
    try:
        data = json.loads(text)
        ys = data["boundaries"]
        if not isinstance(ys, list) or not all(isinstance(y, int) and not isinstance(y, bool) for y in ys):
            raise TypeError("boundaries는 정수 배열이어야 한다")
    except (ValueError, KeyError, TypeError) as e:
        raise VlmError(f"VLM 응답 형식 오류: {text[:200]!r}", e) from e
    return sorted(set(ys))


class GeminiBoundaryPicker:
    """google-genai로 경계 y 목록을 받는 기본 호출자."""

    def __init__(self, model: str, temperature: float, seed: int | None = None) -> None:
        self.model = model
        self.temperature = temperature
        self.seed = seed
        self._client = None

    def _client_or_raise(self):
        if self._client is None:
            key = os.environ.get(API_KEY_ENV)
            if not key:
                raise VlmError(f"환경변수 {API_KEY_ENV}가 없다 — VLM 경계 선택을 실행할 수 없다")
            try:
                from google import genai  # noqa: PLC0415 — 로컬 기본 환경에서는 필요 없을 수 있다
            except ImportError as e:
                raise VlmError("google-genai가 설치되지 않았다 (pipeline/requirements.txt)", e) from e
            self._client = genai.Client(api_key=key)
        return self._client

    def __call__(self, image: Image.Image, prompt: str) -> list[int]:
        try:
            client = self._client_or_raise()  # 키 확인 · SDK import · Client 생성(프록시 설정 오류 등)까지 감싼다
            from google.genai import types as gtypes  # noqa: PLC0415

            config = gtypes.GenerateContentConfig(
                temperature=self.temperature,
                response_mime_type="application/json",
                response_schema=_RESPONSE_SCHEMA,
                # 도구 호출을 쓰지 않는데 SDK가 매 호출 "AFC ... not recommended" 경고를 stderr에 찍는다. 끈다.
                automatic_function_calling=gtypes.AutomaticFunctionCallingConfig(disable=True),
            )
            if self.seed is not None:
                config.seed = self.seed  # 실험용. 기본은 보내지 않는다
            resp = client.models.generate_content(model=self.model, contents=[prompt, image], config=config)
            text = resp.text
        except VlmError:
            raise
        except Exception as e:  # noqa: BLE001 — SDK 예외 종류를 #25 결정 전에는 구분하지 않는다
            raise VlmError(f"VLM 호출 실패 model={self.model}", e) from e
        if not text:
            raise VlmError("VLM 응답이 비어 있다")
        return parse_boundaries(text)


class VlmReplayMismatch(VlmError):
    """재생 기록과 현재 실행의 입력·설정·호출 순서가 다르다. 실험 도구 오류이며 #25와 무관하다."""


class ReplayBoundaryPicker:
    """이전 `split_debug.json`의 VLM 응답을 순서대로 재생한다. API를 부르지 않는다.

    생성 시 원본 지문(`input`)과 VLM 설정(`vlm_config`)이 기록과 같은지 확인하고, 호출마다 다음 기록의
    구간·창 좌표(`expect()`로 미리 받음) · 입력 이미지 픽셀 해시 · 크기 · 프롬프트 해시와 맞는지 확인한다.
    색 전환 경계가 달라져 구간·창이 바뀌면 그 자리에서 멈추고, 기록이 다 쓰이지 않으면 `finish()`가 멈춘다
    (호출 구성이 달라진 비교를 성공으로 오인하지 않게).
    """

    def __init__(self, record: dict[str, Any], expect_input: dict[str, Any], expect_config: dict[str, Any]) -> None:
        for key, expect in (("input", expect_input), ("vlm_config", expect_config)):
            got = record.get(key)
            if got is None:
                raise VlmReplayMismatch(f"재생 기록에 {key!r}가 없다 — 이 기록은 재생을 지원하지 않는 버전에서 만들어졌다")
            diff = {k: (got.get(k), expect.get(k)) for k in set(got) | set(expect) if got.get(k) != expect.get(k)}
            if diff:
                raise VlmReplayMismatch(f"{key} 불일치 (기록, 현재): {diff}")
        self._calls: list[dict[str, Any]] = [c for seg in record.get("vlm", []) for c in seg.get("calls", [])]
        self._pos = 0
        self._meta: dict[str, Any] | None = None

    @classmethod
    def from_file(cls, path: str | Path, expect_input: dict[str, Any], expect_config: dict[str, Any]) -> "ReplayBoundaryPicker":
        record = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls(record, expect_input, expect_config)

    @property
    def remaining(self) -> int:
        return len(self._calls) - self._pos

    def expect(self, meta: dict[str, Any]) -> None:
        """다음 호출의 구간·창 좌표(원본 기준). `vlm_boundaries`가 호출 직전에 알려 준다."""
        self._meta = meta

    def finish(self) -> None:
        """모든 호출이 끝난 뒤. 기록이 남아 있으면 호출 구성이 달라진 것이므로 실패."""
        if self.remaining:
            raise VlmReplayMismatch(f"재생 기록 {self.remaining}회가 쓰이지 않았다 — 구간·창 구성이 기록과 다르다")

    def __call__(self, image: Image.Image, prompt: str) -> list[int]:
        if self._pos >= len(self._calls):
            raise VlmReplayMismatch(f"재생할 기록이 남아 있지 않다 (기록 {len(self._calls)}회, 현재 {self._pos + 1}번째 호출)")
        call = self._calls[self._pos]
        self._pos += 1
        expect = {
            "segment": (self._meta or {}).get("segment"),
            "abs_window": (self._meta or {}).get("abs_window"),
            "input_size": list(image.size),
            "image_sha256": image_sha256(image),
            "prompt_sha256": prompt_sha256(prompt),
        }
        self._meta = None
        got = {k: call.get(k) for k in expect}
        if got != expect:
            diff = {k: (got[k], expect[k]) for k in expect if got[k] != expect[k]}
            raise VlmReplayMismatch(f"{self._pos}번째 호출 불일치 (기록, 현재): {diff} — 구간·창·입력 이미지·프롬프트가 달라졌다")
        return list(call["raw"])


# ---------------------------------------------------------------------------
# ③ llm_assist 호출자 [pipeline.md 7.2절 · open-questions #41]
# ---------------------------------------------------------------------------
ROLES_FOR_SCHEMA = ["title", "body", "caption", "price", "caution"]

MERGE_RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "blocks": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "members": {"type": "array", "items": {"type": "string"}},
                    "role": {"type": "string", "enum": ROLES_FOR_SCHEMA},
                },
                "required": ["members", "role"],
            },
        }
    },
    "required": ["blocks"],
}


def sha256_text(text: str) -> str:
    """③ 기록용 전체 SHA-256(①의 `prompt_sha256`은 16자로 줄인 값이라 따로 둔다)."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@dataclass
class LlmReply:
    """③ 호출 응답. text는 원응답 그대로(비어 있을 수 있다 — 검증에서 걸린다), usage는 토큰 사용량.
    finish_reason은 공급자가 보고한 종료 사유(예 'MAX_TOKENS'). 알 수 없으면 None — 번역문 LLM 판정이 출력 잘림 판단에 쓴다."""

    text: str
    usage: dict[str, Any] | None = None
    finish_reason: str | None = None


class MergeAssistant(Protocol):
    config: dict[str, Any]

    def __call__(self, prompt: str, payload: str) -> LlmReply: ...


class GeminiMergeAssistant:
    """google-genai로 ③ 병합 묶음·역할 JSON을 받는 기본 호출자. 호출 1회 = 섹션 1개."""

    def __init__(self, model: str, temperature: float, timeout_s: float) -> None:
        self.config = {"model": model, "temperature": temperature, "timeout_s": timeout_s}
        self._client = None

    def _client_or_raise(self):
        if self._client is None:
            key = os.environ.get(API_KEY_ENV)
            if not key:
                raise VlmError(f"환경변수 {API_KEY_ENV}가 없다 — llm_assist를 실행할 수 없다")
            try:
                from google import genai  # noqa: PLC0415
                from google.genai import types as gtypes  # noqa: PLC0415
            except ImportError as e:
                raise VlmError("google-genai가 설치되지 않았다 (pipeline/requirements.txt)", e) from e
            timeout_ms = int(round(self.config["timeout_s"] * 1000))
            self._client = genai.Client(api_key=key, http_options=gtypes.HttpOptions(
                timeout=timeout_ms, retry_options=gtypes.HttpRetryOptions(attempts=1)))
        return self._client

    def __call__(self, prompt: str, payload: str) -> LlmReply:
        try:
            client = self._client_or_raise()
            from google.genai import types as gtypes  # noqa: PLC0415

            config = gtypes.GenerateContentConfig(
                temperature=self.config["temperature"],
                response_mime_type="application/json",
                response_schema=MERGE_RESPONSE_SCHEMA,
                automatic_function_calling=gtypes.AutomaticFunctionCallingConfig(disable=True),
            )
            resp = _generate_with_retry(client, stage="merge", model=self.config["model"], contents=[prompt, payload], config=config)
            text = resp.text or ""
            um = getattr(resp, "usage_metadata", None)
            usage = um.model_dump(mode="json", exclude_none=True) if um is not None and hasattr(um, "model_dump") else None
        except VlmError:
            raise
        except Exception as e:  # noqa: BLE001 — 재요청 소진·비대상 오류를 기존 VlmError로 전파
            raise VlmError(f"LLM 호출 실패 model={self.config['model']}", e) from e
        return LlmReply(text=text, usage=usage)


class ReplayMergeAssistant:
    """이전 `merge_debug/<section_key>.json` 기록의 응답을 재생한다. API를 부르지 않는다.

    모델 설정 · 프롬프트 SHA-256 · 페이로드 SHA-256이 기록과 같아야 하고, 재생한 응답은 실제 호출과 같은 검증을 거친다
    (검증은 호출하는 쪽 — merge.assist). 호출 실패 기록은 같은 실패로 재생한다. 기록 1개 = 호출 1회.
    """

    def __init__(self, record: dict[str, Any], expect_config: dict[str, Any]) -> None:
        got = record.get("model_config")
        if got != expect_config:
            raise VlmReplayMismatch(f"모델 설정 불일치 (기록, 현재): {got}, {expect_config}")
        self.record = record
        self.config = expect_config
        self.used = False

    @classmethod
    def from_file(cls, path: str | Path, expect_config: dict[str, Any]) -> "ReplayMergeAssistant":
        return cls(json.loads(Path(path).read_text(encoding="utf-8")), expect_config)

    def __call__(self, prompt: str, payload: str) -> LlmReply:
        if self.used:
            raise VlmReplayMismatch("재생 기록은 호출 1회분이다")
        self.used = True
        expect = {"prompt_sha256": sha256_text(prompt), "payload_sha256": sha256_text(payload)}
        diff = {k: (self.record.get(k), v) for k, v in expect.items() if self.record.get(k) != v}
        if diff:
            raise VlmReplayMismatch(f"재생 입력 불일치 (기록, 현재): {diff} — 프롬프트나 휴리스틱 결과가 달라졌다")
        if self.record.get("status") == "call_failed":
            raise VlmError(f"기록된 호출 실패를 재생: {self.record.get('error')}")
        text = self.record.get("response_text")
        if text is None:
            raise VlmReplayMismatch(f"재생 기록에 응답이 없다 (status={self.record.get('status')!r})")
        return LlmReply(text=text, usage=self.record.get("usage"))

    def finish(self) -> None:
        """실행이 끝난 뒤. 호출이 있어야 하는 기록이 쓰이지 않았으면 입력이 달라진 것이므로 실패."""
        if not self.used and self.record.get("status") != "skipped":
            raise VlmReplayMismatch("재생 기록이 쓰이지 않았다 — 이번 실행은 LLM에 보낼 블록이 없었다")


# ---------------------------------------------------------------------------
# ③-1 맥락 판정 호출자 [pipeline.md 7.3절 · open-questions #60] — 텍스트 페이로드 + 섹션 이미지(폭 기준 축소)
# ---------------------------------------------------------------------------
JUDGE_RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "status": {"type": "string", "enum": ["present", "absent", "uncertain"]},
                    "evidence_source": {"type": "string", "enum": ["text", "image", "image_and_text"]},
                    "evidence": {"type": "array", "items": {"type": "string"}},
                    "reason": {"type": "string"},
                },
                "required": ["id", "status", "evidence_source", "evidence", "reason"],
            },
        }
    },
    "required": ["items"],
}


class JudgeAssistant(Protocol):
    config: dict[str, Any]

    def __call__(self, prompt: str, payload: str, image: Image.Image | None) -> LlmReply: ...


class GeminiJudgeAssistant:
    """google-genai로 ③-1 항목별 판정 JSON을 받는 기본 호출자. 호출 1회 = 섹션 1개. 이미지는 있으면 함께 보낸다.
    응답 스키마 · 단계 이름은 클래스 속성이다(④ `GeminiLabelAssistant`가 바꿔 쓴다)."""

    retry_transient = False
    response_schema: dict[str, Any] = JUDGE_RESPONSE_SCHEMA
    stage_name = "③-1 맥락 판정"

    def __init__(self, model: str, temperature: float, timeout_s: float) -> None:
        self.config = {"model": model, "temperature": temperature, "timeout_s": timeout_s}
        self._client = None

    def _client_or_raise(self):
        if self._client is None:
            key = os.environ.get(API_KEY_ENV)
            if not key:
                raise VlmError(f"환경변수 {API_KEY_ENV}가 없다. {self.stage_name}을 실행할 수 없다")
            try:
                from google import genai  # noqa: PLC0415
                from google.genai import types as gtypes  # noqa: PLC0415
            except ImportError as e:
                raise VlmError("google-genai가 설치되지 않았다 (pipeline/requirements.txt)", e) from e
            timeout_ms = int(round(self.config["timeout_s"] * 1000))
            retry = gtypes.HttpRetryOptions(attempts=1) if self.retry_transient else None
            self._client = genai.Client(api_key=key, http_options=gtypes.HttpOptions(timeout=timeout_ms, retry_options=retry))
        return self._client

    def __call__(self, prompt: str, payload: str, image: Image.Image | None) -> LlmReply:
        try:
            client = self._client_or_raise()
            from google.genai import types as gtypes  # noqa: PLC0415

            config = gtypes.GenerateContentConfig(
                temperature=self.config["temperature"],
                response_mime_type="application/json",
                response_schema=self.response_schema,
                automatic_function_calling=gtypes.AutomaticFunctionCallingConfig(disable=True),
            )
            contents: list[Any] = [prompt, payload]
            if image is not None:
                contents.append(image)
            if self.retry_transient:
                resp = _generate_with_retry(client, stage="translate", model=self.config["model"], contents=contents, config=config)
            else:
                resp = client.models.generate_content(model=self.config["model"], contents=contents, config=config)
            text = resp.text or ""
            um = getattr(resp, "usage_metadata", None)
            usage = um.model_dump(mode="json", exclude_none=True) if um is not None and hasattr(um, "model_dump") else None
        except VlmError:
            raise
        except Exception as e:  # noqa: BLE001 — 실패 분류는 #46 결정 전에는 하지 않는다(시간 초과 포함)
            raise VlmError(f"LLM 호출 실패 model={self.config['model']}", e) from e
        return LlmReply(text=text, usage=usage)


class ReplayJudgeAssistant:
    """이전 `judge_debug/<section_key>.json` 기록의 응답을 재생한다. API를 부르지 않는다.
    모델 설정 · 프롬프트 SHA-256 · 페이로드 SHA-256 · 이미지 픽셀 해시가 기록과 같아야 하고, 응답은 실제 호출과 같은 검증을 거친다."""

    def __init__(self, record: dict[str, Any], expect_config: dict[str, Any]) -> None:
        self.skipped = record.get("status") == "skipped"
        got = record.get("model_config")
        # 호출 생략 기록(skipped)은 모델 설정이 없을 수 있다(호출하지 않았으므로). 있으면 비교하고 없으면 건너뛴다
        if got != expect_config and not (self.skipped and got is None):
            raise VlmReplayMismatch(f"모델 설정 불일치 (기록, 현재): {got}, {expect_config}")
        self.record = record
        self.config = expect_config
        self.used = False

    @classmethod
    def from_file(cls, path: str | Path, expect_config: dict[str, Any]) -> "ReplayJudgeAssistant":
        return cls(json.loads(Path(path).read_text(encoding="utf-8")), expect_config)

    def __call__(self, prompt: str, payload: str, image: Image.Image | None) -> LlmReply:
        if self.used:
            raise VlmReplayMismatch("재생 기록은 호출 1회분이다")
        self.used = True
        if self.skipped:
            raise VlmReplayMismatch("재생 기록은 호출 생략(skipped)인데 현재 실행은 LLM을 부른다. 호출 범위 · 입력이 달라졌다")
        expect = {
            "prompt_sha256": sha256_text(prompt),
            "payload_sha256": sha256_text(payload),
            "image_sha256": image_sha256(image) if image is not None else None,
        }
        diff = {k: (self.record.get(k), v) for k, v in expect.items() if self.record.get(k) != v}
        if diff:
            raise VlmReplayMismatch(f"재생 입력 불일치 (기록, 현재): {diff}. 프롬프트 · 페이로드 · 이미지가 달라졌다")
        if self.record.get("status") == "call_failed":
            raise VlmError(f"기록된 호출 실패를 재생: {self.record.get('error')}")
        text = self.record.get("response_text")
        if text is None:
            raise VlmReplayMismatch(f"재생 기록에 응답이 없다 (status={self.record.get('status')!r})")
        return LlmReply(text=text, usage=self.record.get("usage"))

    def finish(self) -> None:
        if not self.used and self.record.get("status") != "skipped":
            raise VlmReplayMismatch("재생 기록이 쓰이지 않았다. 이번 실행은 LLM을 부르지 않았다")


# ---------------------------------------------------------------------------
# ④ 제품 라벨 판정 호출자 [pipeline.md 7.4절 · open-questions #66] — 블록 페이로드 + 섹션 이미지(긴 변 label.long_side_px)
# 호출 1회 = 섹션 1개. 시간 제한은 SDK HttpOptions.timeout, 재시도 옵션은 주지 않는다(google-genai 2.24.0은 retry_options가 없으면
# tenacity stop_after_attempt(1) — 1회만 시도. 코드 확인 2026-09-29, SDK 버전을 바꾸면 다시 확인).
# ---------------------------------------------------------------------------
LABEL_RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "labels": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"id": {"type": "string"}, "is_product_label": {"type": "boolean"}},
                "required": ["id", "is_product_label"],
            },
        }
    },
    "required": ["labels"],
}


class GeminiLabelAssistant(GeminiJudgeAssistant):
    """google-genai로 ④ 블록별 라벨 판정 JSON을 받는 기본 호출자. 호출 규약은 ③-1 호출자와 같다(prompt, payload, image) → LlmReply."""

    response_schema = LABEL_RESPONSE_SCHEMA
    stage_name = "④ 제품 라벨 판정"


class ReplayLabelAssistant(ReplayJudgeAssistant):
    """이전 `label_debug/<section_key>.json` 기록을 재생한다. API를 부르지 않는다.

    모델 설정 · 프롬프트 · 페이로드 · 이미지 픽셀 해시가 기록과 같아야 하고(③-1 재생과 같은 검사), 판정 입력 블록 전체의 지문
    (`input_fingerprint` — 공백 블록처럼 VLM에 보내지 않는 블록까지 포함)도 같아야 한다. 응답은 실제 호출과 같은 검증을 거친다(label.parse_labels).
    호출 생략(skipped: 블록 없음 · 공백 블록만) 기록도 재생할 수 있다."""

    def check_input(self, fingerprint: str) -> None:
        got = self.record.get("input_fingerprint")
        if got != fingerprint:
            raise VlmReplayMismatch(f"재생 입력 불일치 (기록, 현재): input_fingerprint {got!r}, {fingerprint!r}. 블록이 달라졌다")


# ---------------------------------------------------------------------------
# ⑧ 로컬라이징 번역 호출자 [contract.md 5.1 · 통합 5.25] — 섹션 1회 호출, 이미지 없음. 대상 블록마다 번역문 또는 명시적 실패
# ---------------------------------------------------------------------------
TRANSLATE_RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "blocks": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"id": {"type": "string"}, "translation": {"type": "string"}, "failed": {"type": "boolean"},
                               "reason": {"type": "string"}},
                "required": ["id"],
            },
        }
    },
    "required": ["blocks"],
}


class GeminiTranslateAssistant(GeminiJudgeAssistant):
    """google-genai로 ⑧ 블록별 번역 JSON을 받는 기본 호출자. 호출 규약은 ③-1과 같다(prompt, payload, image=None) → LlmReply."""

    retry_transient = True
    response_schema = TRANSLATE_RESPONSE_SCHEMA
    stage_name = "⑧ 로컬라이징 번역"


# ---------------------------------------------------------------------------
# ⑧ 번역문 LLM 규제 판정 호출자 [사용자 결정 2026-10-12] — 번역기와 독립된 호출 · 프롬프트. 섹션 문맥 + 분할된 (대상 × 항목) 쌍마다 판정 1건.
# 출력 상한(max_output_tokens)을 주고 공급자의 종료 사유를 돌려준다(잘림은 같은 설정 재시도로 풀리지 않는 응답 실패로 따로 분류).
# ---------------------------------------------------------------------------
TRANSLATION_REVIEW_RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "results": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "target": {"type": "string"},
                    "item": {"type": "string"},
                    "judgment": {"type": "string", "enum": ["risk", "no_risk", "undetermined"]},
                    "mention": {"type": "string", "enum": ["present", "absent"]},
                    "undetermined_reason": {"type": "string", "nullable": True,
                                            "enum": ["condition_unverifiable", "insufficient_context", "insufficient_evidence"]},
                    "locations": {"type": "array", "items": {"type": "object",
                                                             "properties": {"quote": {"type": "string"}, "anchor": {"type": "string"}},
                                                             "required": ["quote", "anchor"]}},
                    "basis": {"type": "array", "items": {"type": "string"}},
                    "unverified_conditions": {"type": "array", "items": {"type": "string"}},
                    "reason": {"type": "string"},
                },
                "required": ["target", "item", "judgment", "mention", "locations", "basis", "unverified_conditions", "reason"],
            },
        }
    },
    "required": ["results"],
}


def _finish_reason(resp: Any) -> str | None:
    cands = getattr(resp, "candidates", None) or []
    fr = getattr(cands[0], "finish_reason", None) if cands else None
    if fr is None:
        return None
    return str(getattr(fr, "name", None) or fr)


class GeminiTranslationReviewAssistant(GeminiJudgeAssistant):
    """google-genai로 번역문 규제 판정 JSON을 받는 기본 호출자. 호출 규약 (prompt, payload, image=None) → LlmReply(finish_reason 포함).
    요청 정책은 ③ · ⑧ 번역과 같다 — SDK 1회 고정, 일시적 오류만 호출부에서 최대 1회 재요청(pipeline.md 7.2.1절)."""

    retry_transient = True
    response_schema = TRANSLATION_REVIEW_RESPONSE_SCHEMA
    stage_name = "⑧ 번역문 LLM 규제 판정"

    def __init__(self, model: str, temperature: float, timeout_s: float, max_output_tokens: int,
                 thinking_level: str | None = None) -> None:
        super().__init__(model, temperature, timeout_s)
        self.config = {**self.config, "max_output_tokens": max_output_tokens}
        if thinking_level is not None:  # 없으면 모델 기본 사고량(이전 동작)
            self.config["thinking_level"] = thinking_level

    def generate_config(self) -> Any:
        """요청 설정. 사고 토큰도 출력 상한에 포함되므로 thinking_level이 있으면 사고 단계를 정해 답할 자리를 남긴다."""
        from google.genai import types as gtypes  # noqa: PLC0415

        extra: dict[str, Any] = {}
        if "thinking_level" in self.config:
            extra["thinking_config"] = gtypes.ThinkingConfig(thinking_level=gtypes.ThinkingLevel[self.config["thinking_level"].upper()])
        return gtypes.GenerateContentConfig(
            temperature=self.config["temperature"],
            max_output_tokens=self.config["max_output_tokens"],
            response_mime_type="application/json",
            response_schema=self.response_schema,
            automatic_function_calling=gtypes.AutomaticFunctionCallingConfig(disable=True),
            **extra,
        )

    def __call__(self, prompt: str, payload: str, image: Image.Image | None) -> LlmReply:
        try:
            client = self._client_or_raise()
            config = self.generate_config()
            kwargs = {"model": self.config["model"], "contents": [prompt, payload], "config": config}
            if self.retry_transient:
                resp = _generate_with_retry(client, stage="translation_review", **kwargs)
            else:
                resp = client.models.generate_content(**kwargs)
            text = resp.text or ""
            um = getattr(resp, "usage_metadata", None)
            usage = um.model_dump(mode="json", exclude_none=True) if um is not None and hasattr(um, "model_dump") else None
            finish = _finish_reason(resp)
        except VlmError:
            raise
        except Exception as e:  # noqa: BLE001 — 호출 실패 세분은 #46 결정 전에는 하지 않는다(시간 초과 포함)
            raise VlmError(f"LLM 호출 실패 model={self.config['model']}", e) from e
        return LlmReply(text=text, usage=usage, finish_reason=finish)


def sdk_info() -> dict[str, Any]:
    """실행 기록용 SDK 정보. 재시도는 애플리케이션 · SDK 모두 하지 않는다(retry_options 미지정 → 1회 시도)."""
    try:
        from importlib.metadata import version  # noqa: PLC0415

        ver: str | None = version("google-genai")
    except Exception:  # noqa: BLE001 — 설치되지 않은 환경(가짜 호출자 테스트)
        ver = None
    return {"google_genai": ver, "retry_options": None, "sdk_attempts": 1, "app_retry": False,
            "note": "google-genai 2.24.0: retry_options 미지정이면 stop_after_attempt(1) — 코드 확인 2026-09-29"}


# ---------------------------------------------------------------------------
# A+ 템플릿 모듈 — 섹션 내용 라벨 호출자 [open-questions 2.9절, 개발용 v1] — 상품 하나의 섹션 전체를 1회 호출로 보낸다.
# 섹션마다 "[s1]" 같은 ID 글과 그 섹션 이미지를 차례로 붙인다. 시간 제한 · 재시도 규약은 ④와 같다(SDK 1회 시도).
# ---------------------------------------------------------------------------
class MultiImageAssistant(Protocol):
    config: dict[str, Any]

    def __call__(self, prompt: str, payload: str, images: list[tuple[str, Image.Image]]) -> LlmReply: ...


def section_label_response_schema(labels: list[str]) -> dict[str, Any]:
    """라벨 코드 목록(규격 데이터 `labels`)으로 응답 스키마를 만든다. 코드 목록의 정본은 pipeline/data/aplus/spec.json."""
    return {
        "type": "object",
        "properties": {
            "sections": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "id": {"type": "string"},
                        "label": {"type": "string", "enum": list(labels)},
                        "sub": {"type": "array", "items": {"type": "string", "enum": list(labels)}},
                        "confidence": {"type": "string", "enum": ["high", "low"]},
                        "reason": {"type": "string"},
                    },
                    "required": ["id", "label", "sub", "confidence", "reason"],
                },
            }
        },
        "required": ["sections"],
    }


class GeminiMultiImageAssistant(GeminiJudgeAssistant):
    """google-genai로 이미지 여러 장을 한 번에 보내는 호출자. (prompt, payload, [(id, image), …]) → LlmReply.
    이미지마다 "[id]" 글을 앞에 붙인다. 응답 스키마는 생성할 때 준다."""

    stage_name = "A+ 템플릿 모듈"

    def __init__(self, model: str, temperature: float, timeout_s: float, response_schema: dict[str, Any]) -> None:
        super().__init__(model=model, temperature=temperature, timeout_s=timeout_s)
        self.response_schema = response_schema

    def __call__(self, prompt: str, payload: str, images: list[tuple[str, Image.Image]]) -> LlmReply:  # type: ignore[override]
        try:
            client = self._client_or_raise()
            from google.genai import types as gtypes  # noqa: PLC0415

            config = gtypes.GenerateContentConfig(
                temperature=self.config["temperature"],
                response_mime_type="application/json",
                response_schema=self.response_schema,
                automatic_function_calling=gtypes.AutomaticFunctionCallingConfig(disable=True),
            )
            contents: list[Any] = [prompt, payload]
            for sid, image in images:
                contents.append(f"[{sid}]")
                contents.append(image)
            resp = client.models.generate_content(model=self.config["model"], contents=contents, config=config)
            text = resp.text or ""
            um = getattr(resp, "usage_metadata", None)
            usage = um.model_dump(mode="json", exclude_none=True) if um is not None and hasattr(um, "model_dump") else None
        except VlmError:
            raise
        except Exception as e:  # noqa: BLE001 — 실패 분류는 하지 않는다(시간 초과 포함)
            raise VlmError(f"LLM 호출 실패 model={self.config['model']}", e) from e
        return LlmReply(text=text, usage=usage, finish_reason=_finish_reason(resp))


class GeminiSectionLabelAssistant(GeminiMultiImageAssistant):
    """섹션별 내용 라벨 JSON을 받는 기본 호출자."""

    stage_name = "A+ 섹션 내용 라벨"

    def __init__(self, model: str, temperature: float, timeout_s: float, labels: list[str]) -> None:
        super().__init__(model=model, temperature=temperature, timeout_s=timeout_s, response_schema=section_label_response_schema(labels))
