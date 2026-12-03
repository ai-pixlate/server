"""작업 마지막 변경 시각(H0) + 결과물 소실 사유 · 정리 재개 근거(LIB-02 카드 삭제) — job 열 5개.

이 revision 은 두 부분이다(A 결정 12-02 — 같은 갈래 · 같은 표 · PM 「H0 와 함께 진행」이라 번호 하나로 묶는다. 커밋은 나눌 수 있다).

## (가) H0 — job.last_changed_at (PRD F-ACC-09 · PM 11-27 H-2 · 11-30 · 12-02 · 1.2.0 PM 순서 ④)
| 열 | 뜻 |
|---|---|
| last_changed_at | 그 작업의 마지막 움직임 = **단계 이동 · 블록 수정**(PRD 「마지막으로 바뀐 때」). 작업 생성 때 첫 값(H-2). |

- 갱신 지점(코드): 작업 INSERT(열 기본값 now()) · `app.flows.common.set_job_state` 에서 current_step 이 바뀔 때만 ·
  블록 PATCH(API-CFM-02)에서 번역문 또는 배치가 실제로 바뀐 저장만. 같은 단계 안 상태 변경 · N1 수정 · 원본 이미지 · 섹션 ·
  내보내기 · 다운로드 · 저장(완료) · no-op 저장 · 카드 삭제는 갱신하지 않는다.
- `last_activity_at`(0017 — 24시간 자동 취소 기산점)과 다른 값이다. 그 열의 뜻 · 갱신 규칙은 바꾸지 않는다.
- **기존 행은 NULL 로 둔다**(일괄 갱신 없음). 열을 기본값 없이 더한 뒤 기본값을 거는 두 단계라 기존 행은 채워지지 않고,
  이후 INSERT 만 now() 를 받는다. 기록 없는 옛 작업의 「마지막으로 바뀐 때」는 **조회 때 생성 시각으로 대신한다**
  (PM 12-02 — `COALESCE(last_changed_at, created_at)`, `app.routers.jobs.JOB_CHANGED_AT_SQL`).

## (나) LIB-02 — job.content_removed_reason · content_removed_at (PM 12-02 LIB-02 회신 · A 결정 12-02)
| 열 | 형 | 뜻 |
|---|---|---|
| content_removed_reason | VARCHAR(16) NULL · CHECK IN ('cancelled','expired','deleted') | 결과물 소실 사유(PM 의미). NULL = 이 칸으로 기록된 소실 없음 |
| content_removed_at | TIMESTAMPTZ NULL | 소실을 기록한 시각. 사유와 함께 NULL 이거나 함께 값을 가진다(CHECK) |
| content_purge_keys | TEXT[] NULL | **정리 재개 근거** — 참조 행을 지운 뒤에도 다시 지울 수 있게 남긴, 작업 접두사 밖 옛 키 목록(접두사 아래는 작업 id 로 다시 찾는다). 지운 키는 빠지고 실패 · 보호로 남은 키만 남는다 |
| content_purged_at | TIMESTAMPTZ NULL | 저장소 정리 **완료**를 확인한 시각. NULL 이면 미완료(실패 · 공유 파일 보호로 남김 · 아직 정리 전). 소실 기록이 있을 때만 값(CHECK) |

- 이번에 쓰는 값은 `'deleted'`(보관함 카드 삭제 — `DELETE /library/{jobId}`) 하나뿐이다. 취소 경로는 바꾸지 않는다
  (취소 정본은 지금처럼 `status='cancelled'` + 이벤트). `'expired'` 는 보관 만료(이후)의 자리만 둔다.
- 기존 행 = NULL(기존 취소 작업에 'cancelled' 를 일괄로 채우지 않는다).
- 정리 진행 상태는 사유 칸이 아니라 `content_purge_keys` · `content_purged_at` 에 둔다(A 결정 12-02 — 새 범용 작업 시스템 없이 job 열로).
  카드 삭제 커밋 때 키 목록 · 미완료를 함께 기록하고, 커밋 뒤 정리 결과로 갱신한다. 복구 점검이 `'deleted'` 이고 미완료인 작업을
  삭제 시각 기준 감시 기간 안에서 다시 정리한다(`app.recovery._purge_archived` → `app.flows.library_delete.resume_purge`).
- 카드 삭제는 작업 행 · `status='done'` · `is_saved` · `saved_at` 을 바꾸지 않는다(PM: 행 유지 · done 유지 · 복원 없음).

## downgrade
(나) 먼저: `content_removed_reason IS NOT NULL` 행이 하나라도 있으면 **멈춘다**(삭제 기록을 지우지 않는다 — 내려가면 삭제한 카드가
보관함에 다시 보인다). 없으면 제약 · 열을 지우고 (가) 열을 지운다.

revision 번호: 0022 = A 채팅 배정(12-01) — 사슬 #173 0019 → OTC 0020 → A+ 0021 → 이 파일 → 0023(#183) → 0024.
**병합 순서는 A 채팅이 관리**한다. 로컬 시험은 시험용 사본에서 down 을 바꿔 돌렸다(실제 사슬 검증 아님).
"""
from typing import Union

from alembic import op
from sqlalchemy import text

revision: str = "0022"
down_revision: Union[str, None] = "0021"
branch_labels = None
depends_on = None

REMOVED_REASONS = ("cancelled", "expired", "deleted")


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    # (가) H0
    op.execute("ALTER TABLE job ADD COLUMN last_changed_at TIMESTAMPTZ NULL")
    op.execute("ALTER TABLE job ALTER COLUMN last_changed_at SET DEFAULT now()")
    # (나) LIB-02
    op.execute("ALTER TABLE job ADD COLUMN content_removed_reason VARCHAR(16) NULL")
    op.execute("ALTER TABLE job ADD COLUMN content_removed_at TIMESTAMPTZ NULL")
    op.execute("ALTER TABLE job ADD CONSTRAINT ck_job_content_removed_reason "
               "CHECK (content_removed_reason IN ('cancelled', 'expired', 'deleted'))")
    op.execute("ALTER TABLE job ADD CONSTRAINT ck_job_content_removed_pair "
               "CHECK ((content_removed_reason IS NULL) = (content_removed_at IS NULL))")
    op.execute("ALTER TABLE job ADD COLUMN content_purge_keys TEXT[] NULL")
    op.execute("ALTER TABLE job ADD COLUMN content_purged_at TIMESTAMPTZ NULL")
    op.execute("ALTER TABLE job ADD CONSTRAINT ck_job_content_purge_needs_removal "
               "CHECK (content_removed_reason IS NOT NULL OR (content_purge_keys IS NULL AND content_purged_at IS NULL))")


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    # (나) LIB-02 — 소실 기록이 있으면 멈춘다
    n = op.get_bind().execute(text("SELECT count(*) FROM job WHERE content_removed_reason IS NOT NULL")).scalar()
    if n:
        raise RuntimeError(f"결과물 소실 기록이 있는 작업 {n}건 — 0022 를 내리지 않는다(삭제한 카드가 다시 보이게 된다)")
    op.execute("ALTER TABLE job DROP CONSTRAINT ck_job_content_purge_needs_removal")
    op.execute("ALTER TABLE job DROP COLUMN content_purged_at")
    op.execute("ALTER TABLE job DROP COLUMN content_purge_keys")
    op.execute("ALTER TABLE job DROP CONSTRAINT ck_job_content_removed_pair")
    op.execute("ALTER TABLE job DROP CONSTRAINT ck_job_content_removed_reason")
    op.execute("ALTER TABLE job DROP COLUMN content_removed_at")
    op.execute("ALTER TABLE job DROP COLUMN content_removed_reason")
    # (가) H0
    op.execute("ALTER TABLE job DROP COLUMN last_changed_at")
