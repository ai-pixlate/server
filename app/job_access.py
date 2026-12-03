"""작업 접근 공통 조건 — 소유 확인 · 보관함 카드 조건(LIB-02 · A 결정 12-02).

- 삭제한 카드(`job.content_removed_reason = 'deleted'` — 0022)의 작업은 셀러에게 「없는 작업」이다: `/jobs/{jobId}` 아래 조회 · 쓰기는
  모두 404(존재 은닉과 같은 모양). 예외는 같은 카드 삭제 재요청(`DELETE /library/{jobId}` → 204) 하나다.
- 보관함 카드 = 셀러 소유 · 저장함 · 완료 · 삭제 아님. 보관함 조회 · 카드 삭제 대상 판정이 같은 조건(`CARD_SQL`)을 쓴다.
  `is_saved=false` 는 「저장하지 않은 정상 작업」이라 삭제 표식으로 쓰지 않는다.
- H0 최근 작업 · 브랜드 집계는 취소 · 삭제 작업을 뺀다(`ACTIVE_JOB_SQL`).
"""
from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.orm import Session

# 결과물 소실 기록이 없는 작업(0022 content_removed_reason). 별칭 없는 job 열 기준.
NOT_REMOVED_SQL = "content_removed_reason IS NULL"

# 보관함 카드 조건 — 별칭 j(job). :s = seller_id
CARD_SQL = "j.seller_id = :s AND j.is_saved = true AND j.status = 'done' AND j.content_removed_reason IS NULL"

# H0 최근 작업 · 브랜드 집계 대상 — 별칭 j(job). 취소 · 삭제 작업 제외
ACTIVE_JOB_SQL = "j.status <> 'cancelled' AND j.content_removed_reason IS NULL"


def job_visible(db: Session, job_id: int, seller_id: int) -> bool:
    """셀러가 볼 수 있는 작업인가 — 소유 · 삭제 아님. 아니면 호출자가 404."""
    return db.execute(
        text(f"SELECT 1 FROM job WHERE id = :j AND seller_id = :s AND {NOT_REMOVED_SQL}"),
        {"j": job_id, "s": seller_id},
    ).first() is not None


def removed(job: dict) -> bool:
    """잠금 아래 다시 읽은 작업 행(`execution.lock_job` — SELECT *)이 결과물 소실 기록을 가졌는가."""
    return job.get("content_removed_reason") is not None
