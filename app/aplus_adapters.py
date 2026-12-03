"""A+ 단계 BE 어댑터 — BE 워커가 부를 A+ 단계 인계(`pipeline.handoff.aplus`)와 그 결과 검사.

`app/ai_adapters.py` 의 ⑧ 번역 어댑터(`HandoffTranslator` · `translate_outcome_from_report`)와 같은 방식이다.
- 규격은 작업에 고정된 원본 바이트(`app.flows.aplus_pin`)로 만든다. 바이트 · sha256 이 맞지 않으면 실행하지 않고 실패 보고(input_invalid)를
  만든다 — 다른 판(최신판 등)으로 대체하지 않는다(AI-36).
- 단계 실행 · 실패 분류 · StageReport 생성은 `pipeline.handoff.aplus` 가 한다(AI-32 · A+ 함수 무변경).
- 실패 보고는 `AdapterFailed("APLUS_<단계>_<실패 종류>")` 로 바꾼다 — 번역의 `TRANSLATE_<종류>` 선례. code 는 task error_code(자유 텍스트)
  후보이며 API enum 이 아니다. retryable 은 보고 값 그대로(재시도 정책은 BE 단계 핸들러 몫).

**운영 흐름에 연결하지 않았다**: 실행 단계 등록(`execution.STAGE_TASK`) · 큐 · 채택 핸들러 · 결과 판 저장 호출이 없다. 이 모듈은 호출할 수 있는
경계와 시험만 둔다(활성화는 통합 결정 뒤).
"""
from __future__ import annotations

from typing import Any, Callable, Mapping

from app.ai_adapters import AdapterFailed, _load_cfg
from app.flows.aplus_pin import PinnedSpecMismatch, load_pinned_spec

STEPS = ("label", "plan", "compress", "recheck", "cutout")


class HandoffAplus:
    """A+ 단계 실행기. `llm` · `matting` 은 시험 · 로컬 대역용(None 이면 AI 함수의 기본값)."""

    def __init__(self, cfg: dict[str, Any] | None = None, llm: Any | None = None, matting: Any | None = None) -> None:
        self.cfg = cfg if cfg is not None else _load_cfg()
        self.llm = llm
        self.matting = matting

    def run_step(self, step: str, *, identity: Mapping[str, Any], manifest: dict[str, Any] | None, spec_raw: bytes,
                 spec_sha256: str, inputs: Mapping[str, Any], recorder: Callable[[dict[str, Any]], None] | None = None) -> Any:
        """단계 하나를 실행해 StageReport 를 돌려준다. identity = BE 실행 식별(execution_id · attempt_id · stage 선택),
        manifest = BE 가 고정한 입력 명세, spec_raw / spec_sha256 = 작업에 고정된 규격 바이트 · 해시, inputs = 단계 입력."""
        from pipeline.handoff import aplus as h

        if step not in STEPS:
            raise ValueError(f"A+ 단계가 아니다: {step!r}")
        try:
            spec = load_pinned_spec(spec_raw, spec_sha256)
        except PinnedSpecMismatch as e:
            return _spec_failed(step, identity, manifest, str(e))
        except ValueError as e:  # 규격 형식 오류(AplusSpecError 포함)
            return _spec_failed(step, identity, manifest, f"{e.__class__.__name__}: {e}")
        common = {"expected_spec_sha256": spec_sha256, "recorder": recorder}
        i = dict(inputs)
        if step == "label":
            o = h.run_label(i["sections"], spec, self.cfg, llm=self.llm, **common)
        elif step == "plan":
            o = h.run_plan(i["sections"], i["labels"], i["blocks"], spec, self.cfg, llm=self.llm, **common)
        elif step == "compress":
            o = h.run_compress(i["plan"], spec, self.cfg, regulation=i.get("regulation"), llm=self.llm, **common)
        elif step == "recheck":
            o = h.run_recheck(i["result"], i["sources"], i["rows"], i.get("terms"), spec, **common)
        else:
            o = h.run_cutout(i["plan"], i["sections"], i.get("erased_images") or {}, i["out_dir"], spec, self.cfg,
                             matting=self.matting, **common)
        return h.stage_report(o, step=step, identity=identity, manifest=manifest)


def _spec_failed(step: str, identity: Mapping[str, Any], manifest: dict[str, Any] | None, message: str) -> Any:
    from pipeline.handoff import aplus as h
    from pipeline.handoff.envelope import RETRYABLE_DEFAULT, Failure

    o = h.AplusStageOutcome(outcome="failed", target_count=0,
                            failure=Failure(kind="input_invalid", retryable=RETRYABLE_DEFAULT["input_invalid"],
                                            message=f"고정 규격을 쓸 수 없다 — {message}"))
    return h.stage_report(o, step=step, identity=identity, manifest=manifest)


def aplus_result_from_report(report: Any) -> dict[str, Any]:
    """A+ StageReport → 결과 payload(completed · skipped). failed 면 AdapterFailed(APLUS_<단계>_<종류>, 보고의 retryable).
    skipped(no_targets)는 성공 · 실패가 아니라 대상 없음이다 — payload 를 그대로 돌려준다."""
    if report.outcome == "failed":
        f = report.failure
        raise AdapterFailed(f"{report.stage.upper()}_{f.kind.upper()}", f.message, retryable=bool(f.retryable))
    return dict(report.payload or {})
