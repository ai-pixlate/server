"""A+ 규격 판 고정 준비 — 작업 응답 `aplus.specVersion` · `specSha256`(FE 동의 12-02 · README 7.9 ① 「판 고정」)의 규격 부분.

- 고정 값: 서버 이미지의 규격 파일(`pipeline/data/aplus/spec.json`) 원본 바이트 · 그 sha256 · 규격 안의 `version`. 해시는 AI 로더(`load_spec`)와
  같은 계산(원본 바이트 그대로 — 정렬 · 공백 변경 없음)이다.
- 재현: 이미지가 바뀌어도 그 판을 다시 쓰도록 고정 때 원본 바이트를 함께 넘긴다(보관은 호출자 — 저장 표는 마이그레이션 번호 배정 뒤, README 7.9 ③ V).
  다시 쓸 때는 보관 바이트의 sha256 을 고정 값과 대조하고, AI 로더와 같은 형식 검사를 거친다(값을 고치거나 채우지 않음).
- 디자인 · 렌더러 판은 여기서 정하지 않는다 — 활성 판을 서버가 아는 경로 · 옛 판 보관 방식은 FE 확인 전(BE 제안 — README 7.9 ③ V).
- 분석 시작 흐름에는 아직 연결하지 않았다(저장 자리 없음).
"""
from __future__ import annotations

import hashlib
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class SpecPin:
    version: str
    sha256: str
    raw: bytes


class PinnedSpecMismatch(ValueError):
    """보관 바이트가 고정한 sha256 과 다르다 — 다른 판으로 대체하지 않는다."""


def current_spec_pin(path: str | Path | None = None) -> SpecPin:
    """지금 서버 이미지의 규격 판. 파일을 한 번 읽은 바이트로 해시 · 판을 정하고, 같은 바이트가 AI 로더 검사를 통과해야 한다."""
    from pipeline.aplus.spec import SPEC_PATH

    data = Path(path or SPEC_PATH).read_bytes()
    spec = _load(data)
    return SpecPin(version=spec.version, sha256=spec.sha256, raw=data)


def load_pinned_spec(raw: bytes, sha256: str) -> Any:
    """고정 때 보관한 바이트로 그 판의 규격(`AplusSpec`)을 다시 만든다. sha256 이 다르면 PinnedSpecMismatch."""
    got = hashlib.sha256(raw).hexdigest()
    if got != sha256:
        raise PinnedSpecMismatch(f"보관한 규격 바이트의 sha256 {got} 이 고정 값 {sha256} 과 다르다")
    return _load(raw)


def _load(data: bytes) -> Any:
    """AI 로더(`load_spec`)를 그대로 거친다 — 형식 검사 규칙을 서버에 다시 만들지 않는다."""
    from pipeline.aplus.spec import load_spec

    fd, tmp = tempfile.mkstemp(suffix=".json")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        spec = load_spec(tmp)
    finally:
        os.unlink(tmp)
    if spec.sha256 != hashlib.sha256(data).hexdigest():  # 같은 바이트를 읽었는지(방어)
        raise PinnedSpecMismatch("규격 로더가 읽은 바이트가 넘긴 바이트와 다르다")
    return spec
