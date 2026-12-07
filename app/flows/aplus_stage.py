"""A+ 결과 판 채택 핸들러 — 7칸 구성 · 압축 단계 보고(StageReport)를 결과 판(0021 표)으로 채택한다.

**실행 단계로 등록하지 않았다**: `execution.register_handler` · `STAGE_TASK` · DB `ck_jat_stage` 에 A+ 단계가 없다(운영 연결 · 활성화는 통합 결정 뒤).
이 클래스는 `execution.adopt` 가 부를 `StageHandler` 모양(adopt · after_failure)만 갖췄다.

채택 규칙
- 입력(BE 내부 인계 본문 · 공개 아님): `payload = {"plan": aplus_plan StageReport, "compress": aplus_compress StageReport | None,
  "images": 채택 전에 준비한 이미지 칸 목록(app.flows.aplus_images.prepare_images) — 구성에 이미지 칸이 있을 때 필수}`.
  이미지 칸은 결과 판과 같은 트랜잭션에서 `aplus_image_slot` 행이 된다(0025). 구성과 어긋나면 구조 오류(영구 거절).
- **outcome 을 구분한다** — 빈 payload 만 보고 결과 판을 만들지 않는다.
  - 7칸 구성 skipped(`no_targets` — 섹션 없음): 결과 판을 만들지 않고 done + skip_reason 으로 끝낸다.
  - 7칸 구성 failed: 결과 판 없이 실패(`APLUS_PLAN_<종류>` — 어댑터와 같은 이름 규칙 · 새 이름 없음).
  - 압축 없음 · skipped: 7칸 구성 결과로 저장(모든 칸 composed).
  - 압축 failed 가 호출 실패(model_call_failed · response_invalid)면 7칸 결과를 그대로 쓴다(aplus.md 4.7 「첫 호출 실패 → 7칸 그대로」).
    그 밖의 압축 실패(사전 · 입력 등)는 통과로 바꾸지 않고 실패(`APLUS_COMPRESS_<종류>`)다(aplus.md 「사전 · 용어 오류는 전체 실패」).
  - 압축 completed: 압축 결과의 칸으로 저장(채택된 압축 칸만 compressed — AI-38).
- **보고 · payload 구조 오류**(형식 · 단계 이름 · 결과 모델 · 칸 변환 실패)는 다시 해도 같으므로 `AdoptionRejected` 영구 거절이다.
  DB · 저장소 일시 오류는 잡지 않고 그대로 올린다 — `execution.adopt` 가 롤백 · adopt_attempts+1 하고 복구가 다시 채택한다.
- **작업당 결과 판 하나**: 이미 있으면 `AdoptionRejected`(기본 코드 `ADOPTION_REJECTED` · retryable=False — 영구 거절 · 새 코드 이름 없음).
  같은 시도의 재전달은 이 핸들러에 오지 않는다 — `execution.adopt` 가 인계 상태 `adopted` 를 보고 먼저 끝낸다(정상 중복 처리).
  여기 걸리는 것은 다른 시도 · 실행이 이미 저장한 경우다.
- **동시 채택**: 핸들러가 작업 행을 먼저 잠근다(`execution.lock_chain` 과 같은 순서 · 같은 트랜잭션이면 다시 기다리지 않음) → 두 번째 채택은
  첫 채택 커밋 뒤에 결과 판을 보고 영구 거절된다(UNIQUE 위반 예외 · 일반 예외 재시도 반복이 생기지 않음).
- **저장 후 롤백**: 저장은 호출자 트랜잭션 안에서만 한다(커밋하지 않음) — `execution.adopt` 의 저장점 롤백이면 결과 판도 함께 사라진다.
- 값(A9): 모듈 `state` · 생략 `reason` 은 생성자에 넘긴 정책(`values_for` — 실행 연결은 `aplus_flow.result_values`)이 정한다 —
  이 모듈은 값을 만들지 않는다. 칸 출처는 AI-38 값(`text_origin_from_compress` — composed | compressed).
- 재시도: `after_failure` 는 자동 재시도를 만들지 않는다(A+ 재시도 정책 = 수동만 — 제안). 보고의 retryable 은 기록일 뿐 자동 재시도 근거가 아니다.
- 빠진 필수 글 칸(12-07 · README 7.9 ① PM 11-27 4-1): 작업에 고정된 규격(`job_aplus_pin`)을 읽을 수 있으면, 다른 구조 오류 없이 필수 글 칸만
  빠진 모듈은 그 칸을 빈 슬롯으로 저장한다(`draft_from_plan(source, spec)`). 판 고정이 없거나 쓸 수 없으면 전과 같이 저장하고 경고만 남긴다 —
  그 작업은 확정이 「필수 칸 판정 근거 없음」 409 로 막힌다(A7). 이미 저장된 결과 판은 바꾸지 않는다(채택 때 한 번 — 기존 작업 보완 없음).
"""
from __future__ import annotations

import logging
from typing import Any, Callable

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.ai_adapters import AdapterFailed
from app import aplus_adapters  # 모듈 참조 — app.aplus_adapters 가 app.flows 패키지를 먼저 불러 순환이 생긴다
from app.execution import AdoptContext, AdoptionRejected, AdoptOutcome
from app.flows import aplus_images
from app.flows.aplus_result import AplusResultExists, ResultValues, draft_from_plan, save_result, text_origin_from_compress

_COMPRESS_FALLBACK_KINDS = ("model_call_failed", "response_invalid")  # 첫 호출 실패 → 7칸 결과 그대로(aplus.md 4.7)

log = logging.getLogger(__name__)


def _pinned_spec(db: Session, job_id: int) -> Any:
    """작업에 고정된 규격(빠진 필수 글 칸 판정용). 없거나 쓸 수 없으면 None — 다른 판으로 대체하지 않는다(AI-36)."""
    from app.flows import aplus_pin
    from pipeline.aplus.spec import AplusSpecError

    pin = aplus_pin.job_pin(db, job_id)
    if pin is None:
        log.warning("A+ 채택: 작업 %s 판 고정 없음 — 빠진 필수 글 칸을 빈 슬롯으로 만들지 않는다", job_id)
        return None
    try:
        return aplus_pin.load_pinned_spec(pin["raw"], pin["spec_sha256"])
    except (aplus_pin.PinnedSpecMismatch, AplusSpecError) as e:
        log.warning("A+ 채택: 작업 %s 고정 규격을 쓸 수 없다 — 빠진 필수 글 칸을 빈 슬롯으로 만들지 않는다: %s", job_id, e)
        return None


def _report(raw: Any) -> Any:
    from pipeline.handoff.envelope import StageReport

    return raw if raw is None or isinstance(raw, StageReport) else StageReport.model_validate(raw)


class AplusResultHandler:
    """`values_for(source)` → ResultValues 의 module_state · omitted_reason(호출자 정책 — A9). text_origin 은 AI-38 로 덮는다."""

    def __init__(self, values_for: Callable[[Any], ResultValues]) -> None:
        self.values_for = values_for

    def _parse(self, ctx: AdoptContext) -> AdoptOutcome | tuple[Any, Any, Any]:
        """보고 · payload 구조 해석(DB 접근 없음). 구조 오류는 호출자가 영구 거절로 바꾼다."""
        from pipeline.types import AplusCompressResult, AplusPlan

        payload = ctx.handoff.get("payload")
        if not isinstance(payload, dict):
            raise ValueError("payload 가 객체가 아니다")
        plan_r, comp_r = _report(payload.get("plan")), _report(payload.get("compress"))
        if plan_r is None or plan_r.stage != "aplus_plan" or (comp_r is not None and comp_r.stage != "aplus_compress"):
            raise ValueError("A+ 채택 입력이 7칸 구성 · 압축 보고가 아니다")
        if plan_r.outcome == "skipped":
            return AdoptOutcome(status="done", skip_reason=plan_r.skip_reason or "no_targets")  # 결과 판을 만들지 않는다
        try:
            plan = AplusPlan.model_validate(aplus_adapters.aplus_result_from_report(plan_r))
        except AdapterFailed as e:
            return AdoptOutcome(status="failed", error_code=e.code, error_message=str(e), retryable=e.retryable)
        source: Any = plan
        compressed = None
        if comp_r is not None and comp_r.outcome == "completed":
            compressed = AplusCompressResult.model_validate(aplus_adapters.aplus_result_from_report(comp_r))
            source = compressed
        elif comp_r is not None and comp_r.outcome == "failed" and comp_r.failure.kind not in _COMPRESS_FALLBACK_KINDS:
            try:
                aplus_adapters.aplus_result_from_report(comp_r)
            except AdapterFailed as e:
                return AdoptOutcome(status="failed", error_code=e.code, error_message=str(e), retryable=e.retryable)
        # 이미지 칸(0025 — README 7.9 ② 「이미지 슬롯」): 칸은 압축이 바꾸지 않으므로 7칸 구성에서 읽는다. 구성에 이미지 칸이 있으면
        # 채택 전에 준비한 `images` 가 꼭 있어야 하고(없으면 구조 오류), 없으면 비어 있어야 한다. 대조는 DB 접근 없이 여기서 끝낸다.
        fields = aplus_images.image_fields(plan)
        raw_images = payload.get("images")
        if raw_images is None and fields:
            raise ValueError("구성에 이미지 칸이 있는데 images 가 없다")
        images = aplus_images.parse_images(int(ctx.job["id"]), fields, [] if raw_images is None else raw_images)
        return source, compressed, draft_from_plan(source), images

    def adopt(self, db: Session, ctx: AdoptContext) -> AdoptOutcome:
        job_id = int(ctx.job["id"])
        try:
            parsed = self._parse(ctx)
        except (ValueError, TypeError, KeyError, AttributeError) as e:  # pydantic ValidationError 포함 — 다시 해도 같은 결과
            # 보고 · payload 구조 오류는 영구 거절(기본 코드 ADOPTION_REJECTED · 새 이름 없음). 일반 예외로 두면 execution.adopt 가
            # 롤백 · adopt_attempts+1 뒤 복구가 같은 인계를 계속 다시 채택한다. DB · 저장소 일시 오류는 여기서 잡지 않는다(아래 — 그대로 올림).
            raise AdoptionRejected(f"A+ 보고 구조 오류(영구 거절): {e.__class__.__name__}: {e}"[:2000]) from e
        if isinstance(parsed, AdoptOutcome):
            return parsed
        source, compressed, draft, images = parsed
        db.execute(text("SELECT 1 FROM job WHERE id = :j FOR UPDATE"), {"j": job_id})  # 동시 채택 직렬화
        spec = _pinned_spec(db, job_id)
        if spec is not None:  # 구조 검사는 _parse 의 draft_from_plan(source) 가 이미 했다 — 같은 입력에 빈 필수 글 칸만 더한다
            draft = draft_from_plan(source, spec)
        base = self.values_for(source)
        values = ResultValues(module_state=base.module_state, text_origin=text_origin_from_compress(compressed),
                              omitted_reason=base.omitted_reason)
        try:
            rid = save_result(db, job_id, draft, values)
        except AplusResultExists as e:
            raise AdoptionRejected(f"작업 {job_id} 에 결과 판이 이미 있다 — 다른 시도 · 실행의 저장(영구 거절): {e}") from e
        slot_ids = aplus_images.save_image_slots(db, rid, images)  # 같은 트랜잭션 — 저장점 롤백이면 함께 사라진다
        return AdoptOutcome(status="done", verify_result={"aplus_result_id": rid, "image_slots": len(slot_ids),
                                                          "source": "compress" if compressed is not None else "plan"})

    def after_failure(self, db: Session, attempt: dict[str, Any], error_code: str, retryable: bool) -> list[int]:
        return []  # 자동 재시도 없음(제안 · 수동 재시도만) — 단계 미등록이라 지금은 호출되지 않는다


class AplusReportHandler:
    """A+ 단계(aplus_label · plan · compress · recheck · cutout) 하나의 보고 채택(A 결정 2026-12-02 — 하류 실행 안 job 단위 단계).

    인계 본문(BE 내부): `payload = {"report": 그 단계 StageReport}`. 단계 결과는 인계(task_handoff.payload)에 남고, 결과 판은
    마지막에 `AplusResultHandler` 가 따로 채택한다(진행 순서 · progress 연결은 활성화 단계 — 지금 없음).
    - completed · skipped → done(skipped 는 skip_reason 그대로). 결과로 처리하는 대체(누끼 실패 · 런타임 부재 → 크롭 · 공급 실패 기록)는
      보고 안의 결과라 그대로 done 이다. 압축의 호출 실패(model_call_failed · response_invalid)도 「1차 번역 사용」 결과로 done 이다
      (실패 후 재시도가 아님 — 원인은 verify_result 에 남긴다).
    - 그 밖의 failed → 실패(`APLUS_<단계>_<종류>` — 어댑터 규칙 · 새 이름 없음).
    - 보고 구조 오류 → AdoptionRejected 영구 거절. 자동 재시도 없음(after_failure · automatic_retry_allowed 모두)."""

    def __init__(self, step: str) -> None:
        from pipeline.handoff.aplus import STAGES

        self.step, self.stage = step, STAGES[step]

    def adopt(self, db: Session, ctx: AdoptContext) -> AdoptOutcome:
        try:
            payload = ctx.handoff.get("payload")
            if not isinstance(payload, dict):
                raise ValueError("payload 가 객체가 아니다")
            r = _report(payload.get("report"))
            if r is None or r.stage != self.stage:
                raise ValueError(f"{self.stage} 보고가 아니다")
        except (ValueError, TypeError, KeyError, AttributeError) as e:
            raise AdoptionRejected(f"A+ 보고 구조 오류(영구 거절): {e.__class__.__name__}: {e}"[:2000]) from e
        if r.outcome == "skipped":
            return AdoptOutcome(status="done", skip_reason=r.skip_reason)
        if r.outcome == "failed" and not (self.step == "compress" and r.failure.kind in _COMPRESS_FALLBACK_KINDS):
            try:
                aplus_adapters.aplus_result_from_report(r)
            except AdapterFailed as e:
                return AdoptOutcome(status="failed", error_code=e.code, error_message=str(e), retryable=e.retryable)
        verify = {"stage": r.stage, "outcome": r.outcome, "spec_sha256": (r.implementation or {}).get("spec_sha256")}
        if r.outcome == "failed":
            verify["fallback"] = {"kind": r.failure.kind, "use": "primary_translation"}  # 압축 실패 → 1차 번역 사용
        return AdoptOutcome(status="done", verify_result=verify)

    def after_failure(self, db: Session, attempt: dict[str, Any], error_code: str, retryable: bool) -> list[int]:
        return []  # 자동 재시도 없음 — 수동 재시도 공개 경로는 TaskType · O4 · A9 · P5 계약 뒤


def _register() -> None:
    from app import execution
    from pipeline.handoff.aplus import STAGES

    for step in STAGES:
        execution.register_handler(STAGES[step], AplusReportHandler(step))


_register()
