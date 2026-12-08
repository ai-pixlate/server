"""N6 최종 렌더 실패 → N5 검수 복귀 — 내부 처리(실행계획 3차 10번 앞부분 · PM 11-27 N-1 · N-2).

공개 경로: `POST /jobs/{id}/abort`(JOB-07)의 N6 확장(FE 11-29 합의) — 라우터가 `failed · N6` 에서 이 함수를 부르고 응답
`{returnTo: "N5", job, jobId}` 를 낸다. N6 의 다른 상태에 대한 409 사유(`render_in_progress` · `render_completed`)는 라우터가 정한다.

받는 상태: `failed · N6 · failed`(최종 렌더 실패)만. 최종 렌더 진행 중(`processing · N6` — N-2) · 저장 대기(`review · N6 ·
awaiting_save`) · 저장 뒤(`done`) · 취소 · 그 밖의 단계는 받지 않는다(409 INVALID_STATE — 공개 사유는 라우터 몫).

처리(한 트랜잭션 · 작업 행 잠금 아래):
1. 열린 최종 렌더 실행을 닫는다(execution.cancel_run — 실행 · 미종료 시도 cancelled, 권한 세대 +1, 열린 권한 닫음, 미채택 인계
   rejected(cancelled), 산출물 unadopted). 늦게 도착한 최종 렌더 결과는 권한 · 실행 상태 검사에서 거절된다 — 최종 렌더 채택은 작업
   단계를 보지 않으므로 이 취소가 같은 잠금 아래 있어야 한다. 한도 소진으로 이미 failed 로 닫힌 실행은 그대로 둔다(기록 보존).
2. 확정이 done 으로 닫은 **같은 하류 실행을 다시 연다**(execution.reopen_run — 계약안 4절 (가)). 하류 실행 범위의 분석
   (`run_scope.analysis_task_id`)이 작업의 현재 분석과 같아야 한다. DB 트리거는 마이그레이션 0018 이 이 전이(신규 체계 · 대표 ·
   downstream · 미취소 done → running)만 허용한다 — 시도 · 다른 실행 종류 · cancelled 는 계속 불변. 새 하류 실행(나)은 렌더 입력(_render_inputs)이 그 실행 안의
   인페인트 · 스타일 시도 상태를 읽어 새 실행에서는 입력을 만들 수 없으므로 쓰지 않는다.
3. 포함 섹션마다 미리보기(downstream.ensure_preview_for_restore — 현재 입력에 유효한 시도면 재사용, 확정이 취소한 시도 · 지문이 다른
   시도면 새 시도(재시도 한도 안 씀))와 규칙 검사(text_check.ensure_for_job — 같은 기준)를 확보한다. N5 섹션 복원과 같은 함수다.
4. 상태 `review · N5 · reviewing`(set_job_state — 24시간 자동 취소 기산점이 새로 잡힌다. 30분 상한은 processing 만 대상).
5. 커밋 뒤 새 시도를 전달한다.

보존: 번역문 · 배치 조정 · 섹션 제외는 확정 · 최종 렌더가 쓰지 않아 DB 에 남아 있다 — 여기서 새로 쓰지 않는다.
재확정(final.start_confirmed_render)은 새 최종 렌더 실행을 만들어 그 실행 기준으로 횟수를 새로 센다(N-1).

남은 결정(코드에서 정하지 않음): D4 — 최종 렌더 성공 이력이 있는 섹션(섹션 이미지 키가 최종 이미지)을 받을지 · 받으면 미리보기를 어떻게
되살릴지. #157 상태 모델에서는 `failed · N6` 작업에 성공 이력이 없다(저장 대기 재렌더 409 · 저장 뒤 재렌더는 상태를 바꾸지 않음).
0017 이 옛 행을 `failed · N6` 으로 옮긴 경우에만 섞일 수 있고, 그때 /preview 는 그 섹션 결과를 null 로 보인다(재확정은 전 섹션을 다시 그림).
"""
from __future__ import annotations

from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app import execution
from app.flows import common
from app.flows.common import json_value, set_job_state


class ReturnRejected(Exception):
    """복귀를 받지 않는다(내부 예외 — 라우터가 404 / 409 INVALID_STATE 로 바꾼다). 아무것도 바꾸지 않았다(호출자가 롤백)."""

    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


def return_to_review(db: Session, job_id: int, seller_id: int) -> dict[str, Any]:
    """N6 최종 렌더 실패 → N5 검수 복귀(모듈 설명). 성공하면 커밋 · 전달까지 하고 결과 요약을 돌려준다.
    거절(ReturnRejected)이면 쓰기 없이 올린다 — 호출자가 롤백한다."""
    from app.flows import downstream, text_check

    if not db.execute(text("SELECT 1 FROM job WHERE id = :j AND seller_id = :s AND content_removed_reason IS NULL"), {"j": job_id, "s": seller_id}).first():
        raise ReturnRejected(404, "JOB_NOT_FOUND", "job not found")
    job = execution.lock_job(db, job_id)
    if job["status"] != "failed" or job["current_step"] != "N6":
        # N-2: 최종 렌더 진행 중(processing · N6)은 받지 않는다. 저장 대기 · 저장 뒤는 성공 결과를 버리게 되어 받지 않는다
        raise ReturnRejected(409, "INVALID_STATE", f"복귀는 최종 렌더 실패(N6)에서만({job['current_step']}/{job['status']})")
    ds = execution.latest_run(db, job_id, "downstream")
    if ds is None or ds["status"] != "done" or ds["cancelled_at"] is not None or execution.active_run(db, job_id, "downstream"):
        raise ReturnRejected(409, "INVALID_STATE", "다시 열 하류 실행이 없다(확정이 닫은 실행이 아니다)")
    if (json_value(ds["run_scope"]) or {}).get("analysis_task_id") != job["current_analysis_task_id"]:
        raise ReturnRejected(409, "INVALID_STATE", "하류 실행 범위가 현재 분석과 다르다")
    final = execution.active_run(db, job_id, "final_render")
    cancelled_attempts = execution.cancel_run(db, final["id"]) if final is not None else 0
    execution.reopen_run(db, ds["id"])
    ids: list[int] = []
    for s in common.visible_sections(db, job_id, include_only=True):
        pv = downstream.ensure_preview_for_restore(db, job_id, s["id"])
        ck = text_check.ensure_for_job(db, job_id, s["id"], origin="restore")  # N5 섹션 복원과 같은 등록 기준
        from app import llm_review

        lr = llm_review.ensure_for_job(db, job_id, s["id"], origin="restore")  # LLM 판정도 같은 기준(활성일 때만)
        ids += [t for t in (pv, ck, lr) if t]
    set_job_state(db, job_id, status="review", step="N5", ufs="reviewing")
    db.commit()
    execution.dispatch(ids)
    return {"jobId": job_id, "status": "review", "currentStep": "N5", "downstreamRunId": ds["id"],
            "cancelledFinalRunId": final["id"] if final is not None else None, "cancelledAttempts": cancelled_attempts,
            "createdTaskIds": ids}
