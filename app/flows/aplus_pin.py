"""A+ 규격 판 고정 준비 — 작업 응답 `aplus.specVersion` · `specSha256`(FE 동의 12-02 · README 7.9 ① 「판 고정」)의 규격 부분.

- 고정 값: 서버 이미지의 규격 파일(`pipeline/data/aplus/spec.json`) 원본 바이트 · 그 sha256 · 규격 안의 `version`. 해시는 AI 로더(`load_spec`)와
  같은 계산(원본 바이트 그대로 — 정렬 · 공백 변경 없음)이다.
- 재현: 이미지가 바뀌어도 그 판을 다시 쓰도록 고정 때 원본 바이트를 보관한다(0025 `aplus_spec_blob` · `job_aplus_pin` — `pin_job`).
  다시 쓸 때는 보관 바이트의 sha256 을 고정 값과 대조하고, AI 로더와 같은 형식 검사를 거친다(값을 고치거나 채우지 않음).
- 디자인 · 렌더러 판(README 7.9 ② 「디자인 · 렌더러 고정 값 공급」): 서버 렌더에 고정한 FE 빌드(`PIXLATE_FE_RENDER_REVISION`)의 소스 상수
  `APLUS_DESIGN_VERSION` · 디자인 파일 sha256 · `APLUS_RENDERER_VERSION` 을 배포 단계가 BE 런타임 변수 `PIXLATE_APLUS_DESIGN_VERSION` ·
  `PIXLATE_APLUS_DESIGN_SHA256` · `PIXLATE_APLUS_RENDERER_VERSION` 로 넣는다. 셋 다 있고 형식이 맞을 때만 고정하고(`supplied_render_pin`),
  하나라도 없거나 틀리면 셋 다 null — 그 작업은 측정 없이 N5 · 확정은 ③ P9 대로다. 서버는 FE 소스를 읽지 않는다(값을 정하지 않음).
  옛 판 보관 방식은 FE 확인 전(BE 제안 — README 7.9 ③ V).
- 분석 시작(`analysis.start_analysis` 최초 분석)에서 A+ 작업이면 `pin_job` 을 부른다.
"""
from __future__ import annotations

import hashlib
import logging
import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any


log = logging.getLogger(__name__)

RENDER_PIN_ENV = ("PIXLATE_APLUS_DESIGN_VERSION", "PIXLATE_APLUS_DESIGN_SHA256", "PIXLATE_APLUS_RENDERER_VERSION")
_SHA256 = re.compile(r"[0-9a-f]{64}")


def supplied_render_pin() -> dict[str, str] | None:
    """배포가 넣은 디자인 · 렌더러 판(README 7.9 ② BE 계획). 셋 다 있고 형식이 맞을 때만 — sha256 은 소문자 16진수 64자, 판 문자열은
    비어 있지 않고 공백이 없다(판 이름 규칙은 FE 가 정하므로 그 밖은 보지 않는다). 아니면 None(부분 값을 고정하지 않는다)."""
    raw = [os.getenv(n, "") for n in RENDER_PIN_ENV]
    if not any(v.strip() for v in raw):
        return None
    version, sha, renderer = (v.strip() for v in raw)
    if not version or not renderer or any(c.isspace() for c in version + renderer) or not _SHA256.fullmatch(sha):
        log.warning("A+ 디자인 · 렌더러 판 배포 값이 빠졌거나 형식이 틀렸다 — 판 고정에 쓰지 않는다(%s)",
                    ", ".join(f"{n}={'있음' if v.strip() else '없음'}" for n, v in zip(RENDER_PIN_ENV, raw)))
        return None
    return {"design_version": version, "design_sha256": sha, "renderer_version": renderer}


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


def pin_job(db: Any, job_id: int, pin: SpecPin | None = None) -> bool:
    """A+ 작업의 판 고정(0025 `job_aplus_pin`) — 최초 분석 시작 트랜잭션 안에서 부른다. 이미 있으면 바꾸지 않는다(이후 불변 — 7.9 ①).
    규격 원본 바이트는 sha256 열쇠로 한 번만 보관한다(③ V BE 제안). 디자인 · 렌더러 판은 배포 값(`supplied_render_pin`)이 셋 다 있을 때만
    채우고, 없으면 비워 둔다 — 그러면 공개 `Job.aplus` 는 null 이고 측정 시도를 만들지 않는다. 새로 고정했으면 True."""
    from sqlalchemy import text

    pin = pin or current_spec_pin()
    r = supplied_render_pin() or {"design_version": None, "design_sha256": None, "renderer_version": None}
    db.execute(text("INSERT INTO aplus_spec_blob (sha256, version, raw) VALUES (:s, :v, :r) ON CONFLICT (sha256) DO NOTHING"),
               {"s": pin.sha256, "v": pin.version, "r": pin.raw})
    got = db.execute(text("INSERT INTO job_aplus_pin (job_id, spec_version, spec_sha256, design_version, design_sha256, renderer_version) "
                          "VALUES (:j, :v, :s, :dv, :ds, :rv) ON CONFLICT (job_id) DO NOTHING RETURNING job_id"),
                     {"j": job_id, "v": pin.version, "s": pin.sha256, "dv": r["design_version"], "ds": r["design_sha256"],
                      "rv": r["renderer_version"]}).first()
    return got is not None


def job_pin(db: Any, job_id: int) -> dict[str, Any] | None:
    """작업에 고정된 판 행(규격 원본 바이트 포함). 없으면 None."""
    from sqlalchemy import text

    r = db.execute(text("SELECT p.spec_version, p.spec_sha256, p.design_version, p.design_sha256, p.renderer_version, b.raw "
                        "FROM job_aplus_pin p JOIN aplus_spec_blob b ON b.sha256 = p.spec_sha256 WHERE p.job_id = :j"),
                   {"j": job_id}).mappings().first()
    return None if r is None else {**dict(r), "raw": bytes(r["raw"])}


def public_pin(pin: dict[str, Any] | None) -> dict[str, str] | None:
    """공개 `Job.aplus`(AplusPinnedVersions — 다섯 필드 모두 필수). 하나라도 없으면 null(부분 값을 내지 않는다)."""
    if pin is None or pin["design_version"] is None:
        return None
    return {"specVersion": pin["spec_version"], "specSha256": pin["spec_sha256"], "designVersion": pin["design_version"],
            "designSha256": pin["design_sha256"], "rendererVersion": pin["renderer_version"]}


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
