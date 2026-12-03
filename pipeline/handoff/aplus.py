"""A+ 단계(섹션 라벨 · 7칸 구성 · 압축 · 압축 뒤 재검사 · 누끼)를 공통 인계 봉투의 결과 · 실패 분류로 감싸는 감싸개(BE 연결용).

A+ 함수(`pipeline/aplus/*.run`)는 고치지 않는다 — 알고리즘 · 결과 모델 · 칸별 대체 동작은 그대로다. 이 모듈은 다음만 한다.
- 규격 판 고정: 요청이 가리키는 규격 sha256 과 실제로 쓰는 규격(작업에 고정된 바이트로 만든 `AplusSpec`)의 sha256 을 대조한다.
  다르면 실행하지 않고 input_invalid 로 끝낸다 — 다른 판(최신판 등)으로 대체하지 않는다(AI-36 대조 방향 · 12-02).
  결과의 규격 판(`checked.spec_version`)도 쓴 규격과 같아야 하고, 쓴 판 · sha256 은 `implementation` 에 싣는다.
- 결과 · 실패 분류: 공통 봉투 `Outcome` · `FailureKind` · `RETRYABLE_DEFAULT`(envelope.py)를 그대로 쓴다. 근거 선례:
  - 대상 0 → skipped `no_targets`(`docs/ai/contract.md` 대상 0 규칙 · ⑦ ⑧ 텍스트 검사와 같은 값).
  - 호출 실패 → model_call_failed · 응답 검증 실패 → response_invalid(④ 라벨 `_LABEL_FAILURE` — handoff/downstream.py).
  - 규제 사전 · 용어 데이터: MatchConflictError · PatternError → bundle_invalid, GlossaryDataError → input_invalid
    (⑧ 텍스트 검사 — handoff/translation.py · 사전 묶음 검증 — handoff/bundle.py).
  - 누끼: 사진별 실패와 모델 런타임 · 가중치 없음(`CutoutModelNotAvailable`) 모두 누끼 재시도를 기다리지 않고 크롭으로 진행한다
    (AI 결정 2026-12-02). 런타임 · 가중치 없음은 모든 대상 사진을 사진별 실패(`items[].status=failed` · 원래 오류 이름 보존)로 남기고,
    단계 전체의 원인은 `implementation.cutout_unavailable`(`dependency_unavailable` · 메시지)에 남긴다 — 실패를 성공으로 바꾸지 않는다.
    크롭조차 만들 수 없으면(이미지 크기 · 자리 오류) 별도 실패(input_invalid)다.
  - 설정 오류 → config_invalid · 입력 오류(ValueError) → input_invalid · 그 밖의 예외 → internal.
  - 칸별 결과(압축 `reason=call_failed` 칸의 1차 번역 유지 · 누끼 실패 사진의 크롭)는 이미 정한 칸별 대체 동작이라 completed 안에 둔다.
- 일반 크롭(`crop_slot` — AI-39 2026-12-02): 글자를 지운 섹션 이미지를 우선 쓰고, 없으면 원본 섹션에서 자르며 그 사실을 보존한다.
- 결과 · 실패를 원본 블록에 쓰지 않는다(출처 블록 상태 · 검사 결과는 호출자도 바꾸지 않는다 — README 7.9 A12).
- 단계 이름: `aplus_label` · `aplus_plan` · `aplus_compress` · `aplus_recheck` · `aplus_cutout`(AI-32 2026-12-02 — envelope `Stage` 가산).
  `stage_report` 가 BE 의 실행 식별 · 고정 입력 명세로 StageReport 를 만든다. 어댑터 판 문자열은 정하지 않았다(implementation 에 넣지 않음).
  실행 식별(execution_id 등) · 고정 입력 명세 · 워커 배치는 BE 몫이다.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from PIL import Image

from pipeline.aplus import compress as _compress
from pipeline.aplus import cutout as _cutout
from pipeline.aplus import label as _label
from pipeline.aplus import plan as _plan
from pipeline.aplus import recheck as _recheck
from pipeline.aplus.spec import AplusSpec
from pipeline.handoff.canonical import sha256_canonical
from pipeline.handoff.envelope import RETRYABLE_DEFAULT, Failure, RequestIdentity, StageReport

NO_TARGETS = "no_targets"
STAGES = {"label": "aplus_label", "plan": "aplus_plan", "compress": "aplus_compress", "recheck": "aplus_recheck",
          "cutout": "aplus_cutout"}
_STATUS_KIND = {"call_failed": "model_call_failed", "validation_failed": "response_invalid", "regulation_failed": "bundle_invalid"}
_DATA_ERROR_KIND = {"MatchConflictError": "bundle_invalid", "PatternError": "bundle_invalid", "GlossaryDataError": "input_invalid"}


class _ConfigError(Exception):
    pass


@dataclass(frozen=True)
class AplusStageOutcome:
    """A+ 단계 하나의 봉투 재료. StageReport 의 outcome · target_count · skip_reason · payload · failure · implementation 과 같은 뜻.
    result 는 A+ 함수가 돌려준 결과 모델(실패 · 미실행이면 None)."""

    outcome: str
    target_count: int
    skip_reason: str | None = None
    failure: Failure | None = None
    result: Any = None
    implementation: dict[str, Any] = field(default_factory=dict)

    @property
    def payload(self) -> dict[str, Any] | None:
        return None if self.result is None else self.result.model_dump(mode="json")


def _fail(kind: str, message: str, target_count: int, impl: dict[str, Any], *, result: Any = None) -> AplusStageOutcome:
    return AplusStageOutcome(outcome="failed", target_count=target_count, result=result, implementation=impl,
                             failure=Failure(kind=kind, retryable=RETRYABLE_DEFAULT[kind], message=message or kind))


def _impl(spec: AplusSpec) -> dict[str, Any]:
    return {"spec_version": spec.version, "spec_sha256": spec.sha256}


def _check_spec(spec: AplusSpec, expected_spec_sha256: str) -> str | None:
    if not isinstance(expected_spec_sha256, str) or not expected_spec_sha256:
        return "요청에 규격 sha256 이 없다"
    if spec.sha256 != expected_spec_sha256:
        return f"요청 규격 sha256 {expected_spec_sha256[:12]}… 과 쓰려는 규격 {spec.version}({spec.sha256[:12]}…)이 다르다 — 다른 판으로 대체하지 않는다"
    return None


def _guarded(spec: AplusSpec, expected_spec_sha256: str, target_count: Callable[[], int], configure: Callable[[], None],
             call: Callable[[Callable[[dict[str, Any]], None]], Any], judge: Callable[[Any, dict[str, Any] | None, int], AplusStageOutcome],
             recorder: Callable[[dict[str, Any]], None] | None) -> AplusStageOutcome:
    impl = _impl(spec)
    bad = _check_spec(spec, expected_spec_sha256)
    if bad:
        return _fail("input_invalid", bad, 0, impl)
    try:
        configure()
    except _ConfigError as e:
        return _fail("config_invalid", str(e), 0, impl)
    try:
        n = target_count()
    except _ConfigError as e:  # 대상이 있을 때만 필요한 설정(예: 압축 API 키)
        return _fail("config_invalid", str(e), 0, impl)
    except ValueError as e:
        return _fail("input_invalid", str(e), 0, impl)
    last: dict[str, Any] = {}

    def rec(r: dict[str, Any]) -> None:
        last.clear()
        last.update(r)
        if recorder is not None:
            recorder(r)

    try:
        result = call(rec)
    except _cutout.CutoutModelNotAvailable as e:
        return _fail("dependency_unavailable", f"{e.__class__.__name__}: {e}", n, impl)
    except ValueError as e:  # AplusSpecError 포함 — 입력 오류
        return _fail("input_invalid", f"{e.__class__.__name__}: {e}", n, impl)
    except Exception as e:  # noqa: BLE001 — 분류하지 않은 오류는 internal(통과로 바꾸지 않는다)
        return _fail("internal", f"{e.__class__.__name__}: {e}", n, impl)
    return judge(result, last or None, n)


def _config(fn: Callable[[], Any]) -> Callable[[], None]:
    def run() -> None:
        try:
            fn()
        except ValueError as e:
            raise _ConfigError(str(e)) from e
    return run


def _status_judge(spec: AplusSpec) -> Callable[[Any, dict[str, Any] | None, int], AplusStageOutcome]:
    """status 가 ok / failed 인 결과(라벨 · 7칸 · 압축). 실패 종류는 그 단계 기록의 최종 status 로 고른다."""
    def judge(result: Any, last: dict[str, Any] | None, n: int) -> AplusStageOutcome:
        impl = _impl(spec)
        if result.status == "failed":
            kind = _STATUS_KIND.get((last or {}).get("status"), "internal")
            return _fail(kind, result.error or kind, n, impl)
        if result.checked.spec_version != spec.version:
            return _fail("output_invalid", f"결과 규격 판 {result.checked.spec_version!r} ≠ 쓴 규격 {spec.version!r}", n, impl)
        if n == 0:
            return AplusStageOutcome(outcome="skipped", target_count=0, skip_reason=NO_TARGETS, result=result, implementation=impl)
        return AplusStageOutcome(outcome="completed", target_count=n, result=result, implementation=impl)
    return judge


def _require_plan_spec(plan: Any, spec: AplusSpec) -> None:
    if plan.status != "ok" or plan.slots is None:
        raise ValueError("실패한 7칸 구성 결과다")
    if plan.checked.spec_version != spec.version:
        raise ValueError(f"7칸 구성의 규격 판 {plan.checked.spec_version!r} ≠ 쓴 규격 {spec.version!r}")


def run_label(sections: Sequence[Any], spec: AplusSpec, cfg: dict[str, Any], *, expected_spec_sha256: str, llm: Any = None,
              recorder: Callable[[dict[str, Any]], None] | None = None) -> AplusStageOutcome:
    """섹션 라벨(`label.run`). 섹션이 없으면 부르지 않고 skipped."""
    if not sections:
        bad = _check_spec(spec, expected_spec_sha256)
        if bad:
            return _fail("input_invalid", bad, 0, _impl(spec))
        return AplusStageOutcome(outcome="skipped", target_count=0, skip_reason=NO_TARGETS, implementation=_impl(spec))
    return _guarded(spec, expected_spec_sha256, lambda: len(sections),
                    _config(lambda: _label.validate_config(cfg, need_api_key=llm is None)),
                    lambda rec: _label.run(list(sections), spec, cfg, llm=llm, recorder=rec), _status_judge(spec), recorder)


def run_plan(sections: Sequence[Any], labels: Sequence[Any], blocks: Sequence[Any], spec: AplusSpec, cfg: dict[str, Any], *,
             expected_spec_sha256: str, llm: Any = None, recorder: Callable[[dict[str, Any]], None] | None = None) -> AplusStageOutcome:
    """7칸 구성(`plan.run`). 섹션이 없으면 부르지 않고 skipped. 칸 안의 규칙 위반(`errors` · `flags` · `dropped`)은 결과 안에 둔다."""
    if not sections:
        bad = _check_spec(spec, expected_spec_sha256)
        if bad:
            return _fail("input_invalid", bad, 0, _impl(spec))
        return AplusStageOutcome(outcome="skipped", target_count=0, skip_reason=NO_TARGETS, implementation=_impl(spec))
    return _guarded(spec, expected_spec_sha256, lambda: len(sections),
                    _config(lambda: _plan.validate_config(cfg, need_api_key=llm is None, table=_plan.TABLE)),
                    lambda rec: _plan.run(list(sections), list(labels), list(blocks), spec, cfg, llm=llm, recorder=rec),
                    _status_judge(spec), recorder)


def run_compress(plan: Any, spec: AplusSpec, cfg: dict[str, Any], *, expected_spec_sha256: str,
                 regulation: Sequence[Any] | None = None, llm: Any = None,
                 recorder: Callable[[dict[str, Any]], None] | None = None) -> AplusStageOutcome:
    """압축(`compress.run`). 대상 칸이 없으면 함수가 모델 없이 받은 칸을 그대로 돌려주고, 봉투는 skipped(결과는 payload 에 둔다)."""
    def count() -> int:
        _require_plan_spec(plan, spec)
        n = len(_compress.find_targets(plan.slots, spec, float(cfg[_compress.TABLE]["over_ratio"])))
        if n and llm is None:  # 대상이 있으면 기본 호출자 API 키가 필요하다(함수와 같은 조건)
            _config(lambda: _compress.validate_config(cfg, need_api_key=True))()
        return n

    return _guarded(spec, expected_spec_sha256, count, _config(lambda: _compress.validate_config(cfg, need_api_key=False)),
                    lambda rec: _compress.run(plan, spec, cfg, regulation=regulation, llm=llm, recorder=rec),
                    _status_judge(spec), recorder)


def run_recheck(result: Any, sources: Mapping[str, str], rows: Sequence[Any], terms: Sequence[Any] | None, spec: AplusSpec, *,
                expected_spec_sha256: str, recorder: Callable[[dict[str, Any]], None] | None = None) -> AplusStageOutcome:
    """압축 뒤 재검사(`recheck.run` — 모델 없음). 바뀐 칸이 없으면 skipped. 사전 · 용어 데이터 오류는 원래 오류 종류로 분류한다
    (함수는 status=failed 와 `error="<오류 이름>: …"` 만 돌려준다 — 그 이름을 읽는다)."""
    def count() -> int:
        if result.status != "ok" or result.checked.spec_version != spec.version:
            raise ValueError(f"압축 결과가 실패이거나 규격 판이 다르다({result.checked.spec_version!r} ≠ {spec.version!r})")
        return len(_recheck.find_targets(result))

    def judge(r: Any, last: dict[str, Any] | None, n: int) -> AplusStageOutcome:
        impl = _impl(spec)
        if r.status == "failed":
            name = (r.error or "").split(":", 1)[0].strip()
            kind = _DATA_ERROR_KIND.get(name, "internal")
            return _fail(kind, r.error or kind, n, impl)
        if n == 0:
            return AplusStageOutcome(outcome="skipped", target_count=0, skip_reason=NO_TARGETS, result=r, implementation=impl)
        return AplusStageOutcome(outcome="completed", target_count=n, result=r, implementation=impl)

    return _guarded(spec, expected_spec_sha256, count, lambda: None,
                    lambda rec: _recheck.run(result, sources, rows, terms, recorder=rec), judge, recorder)


def run_cutout(plan: Any, sections: Sequence[Any], erased_images: Mapping[str, Any], out_dir: Any, spec: AplusSpec, cfg: dict[str, Any], *,
               expected_spec_sha256: str, matting: Any = None,
               recorder: Callable[[dict[str, Any]], None] | None = None) -> AplusStageOutcome:
    """누끼(`cutout.run`). 누끼 요청이 없으면 skipped. 사진별 실패(`items[].status=failed`)는 크롭을 쓰는 칸별 대체 동작이라 completed.
    모델 런타임 · 가중치 없음도 누끼 재시도를 기다리지 않고 크롭으로 진행한다(AI 결정 2026-12-02): 대상 사진 전부를 사진별 실패로 다시
    돌려(원래 오류 이름 · 자른 원천 보존) completed 로 내고, 원인은 `implementation.cutout_unavailable` 에 남긴다. 크롭 자리 · 이미지
    오류는 별도 실패(input_invalid)다."""
    unavailable: dict[str, Any] = {}

    def count() -> int:
        _require_plan_spec(plan, spec)
        return len(_cutout.targets(plan))

    def call(rec: Callable[[dict[str, Any]], None]) -> Any:
        try:
            return _cutout.run(plan, list(sections), erased_images, out_dir, cfg, matting=matting, recorder=rec)
        except _cutout.CutoutModelNotAvailable as e:
            unavailable.update(kind="dependency_unavailable", message=f"{e.__class__.__name__}: {e}")
            return _cutout.run(plan, list(sections), erased_images, out_dir, cfg, matting=_Unavailable(e), recorder=rec)

    def judge(r: Any, last: dict[str, Any] | None, n: int) -> AplusStageOutcome:
        impl = _impl(spec)
        if unavailable:
            impl["cutout_unavailable"] = dict(unavailable)
        if n == 0:
            return AplusStageOutcome(outcome="skipped", target_count=0, skip_reason=NO_TARGETS, result=r, implementation=impl)
        return AplusStageOutcome(outcome="completed", target_count=n, result=r, implementation=impl)

    return _guarded(spec, expected_spec_sha256, count, _config(lambda: _cutout.validate_config(cfg)), call, judge, recorder)


class _Unavailable:
    """모델을 쓸 수 없을 때의 대역 — 사진마다 원래 오류를 다시 일으켜 `cutout.run` 의 사진별 실패 경로(크롭 사용)로 보낸다."""

    def __init__(self, error: Exception) -> None:
        self.error = error
        self.config = {"adapter": "unavailable", "error": f"{error.__class__.__name__}: {error}"}

    def __call__(self, image: Image.Image) -> Image.Image:
        raise _cutout.CutoutModelNotAvailable(str(self.error))


@dataclass(frozen=True)
class SlotCrop:
    """이미지 칸 하나의 일반 크롭. source = `erased`(글자를 지운 섹션) · `original`(원본 섹션 — 대체), flags = 대체 사실 등."""

    image: Image.Image
    source: str
    flags: tuple[str, ...]


def crop_slot(section: Any, erased_image: str | Path | None, bbox: Any) -> SlotCrop:
    """AI-39(2026-12-02): 글자를 지운 섹션 이미지를 우선 자르고, 없으면 원본 섹션에서 자르며 대체 사실을 남긴다.
    크기가 섹션과 다르거나 자리가 섹션 밖이면 ValueError — 크롭을 만들 수 없는 별도 실패다(다른 이미지로 바꾸지 않는다)."""
    source = "erased" if erased_image is not None else "original"
    flags = () if erased_image is not None else ("[확인] 글자를 지운 섹션 이미지가 없어 원본에서 자름 — 글자가 함께 남았을 수 있음",)
    with Image.open(erased_image if erased_image is not None else section.image_path) as im:
        if im.size != (section.width, section.height):
            raise ValueError(f"{section.section_key}: {source} 이미지 크기 {im.size}가 섹션 크기 {(section.width, section.height)}와 다르다")
        if bbox.x < 0 or bbox.y < 0 or bbox.x2 > section.width or bbox.y2 > section.height:
            raise ValueError(f"{section.section_key}: 자를 자리 {bbox}가 섹션 밖이다")
        return SlotCrop(image=im.convert("RGB").crop((bbox.x, bbox.y, bbox.x2, bbox.y2)), source=source, flags=flags)


def stage_report(o: AplusStageOutcome, *, step: str, identity: RequestIdentity | Mapping[str, Any],
                 manifest: dict[str, Any] | None) -> StageReport:
    """감싸개 결과 → 공통 봉투 StageReport(단계 이름 = STAGES[step]). identity · manifest 는 BE 가 고정한 값이다.
    실패면 manifest 가 있어도 payload 를 싣지 않는다(실패 결과는 원인만 — 부분 결과를 성공처럼 쓰지 않는다)."""
    ident = identity.model_dump() if isinstance(identity, RequestIdentity) else dict(identity)
    stage = STAGES[step]
    if ident.get("stage") not in (None, stage):
        raise ValueError(f"요청 식별의 단계 {ident.get('stage')!r} ≠ {stage!r}")
    return StageReport(
        execution_id=str(ident.get("execution_id") or ""), attempt_id=str(ident.get("attempt_id") or ""), stage=stage,
        input_snapshot_id=ident.get("input_snapshot_id"), input_manifest=manifest,
        input_manifest_sha256=sha256_canonical(manifest) if manifest is not None else None,
        outcome=o.outcome, target_count=o.target_count, skip_reason=o.skip_reason,
        payload=None if o.outcome == "failed" else (o.payload if o.payload is not None else {}),  # 호출 전 skipped = 빈 payload
        failure=o.failure, implementation=dict(o.implementation),
    )
