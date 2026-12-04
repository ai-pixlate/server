"""✕ 전체 작업 취소 = 콘텐츠 삭제(D9-4). 중단(JOB-07, 입력 유지)과 다르다.

순서
1) job 잠금 아래 cancelled(G17 15번 — 이전 이름 archived)로 바꾸고 모든 진행 실행을 중단한다(시도 cancelled·세대+1·원격 토큰 해시 제거).
   이후 권한 획득·갱신·업로드 URL·인계 등록·채택이 모두 거절된다 — 늦은 결과가 콘텐츠를 다시 남기지 않는다.
   취소 사유(사용자 · 24시간 자동 취소)는 작업 이벤트(event_log job_cancelled)로 남긴다(README 7.8 ④).
2) 같은 트랜잭션에서 이미지·문구가 담긴 DB 자료를 지운다: 섹션(블록·판정·산출물 연결 포함)·원본·산출물·내보내기·수정 기록·키워드·
   인계 payload·산출물 행·audit_log.detail(콘텐츠 없는 행위자·시각·대상 행은 남김)·시도 오류 메시지·상품명.
   작업 이벤트(event_log)는 남긴다(F-JOB-07 — 문구 없음).
   정상 작업의 스냅샷 보존 규칙을 취소 콘텐츠 보존 근거로 쓰지 않는다.
3) 커밋 후 S3 를 job 접두사 단위로 지운다(원본·검증·스테이징·산출물·내보내기·검사 고정 요청 input/). 실패하거나 늦은 업로드가
   생겨도 복구 프로세스가 최근 취소 작업(PIXLATE_PURGE_WINDOW_H 안)의 접두사를 다시 지운다(app.recovery.purge_archived).
   개별 삭제 실패는 성공으로 세지 않는다(purge_storage 의 failed). 기간이 지나면 재삭제하지 않으므로 남은 실패는 오류 로그로 남겨
   운영자가 처리한다(기존 운영 경로 — 로그 감시).
GPU 로컬 자료: 상태 조회가 discard=True 를 돌려 GPU 워커가 지운다(app.flows.gpu_worker).
"""
from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app import execution
from app.flows import common
from app.storage import DeleteIncomplete, get_store

log = logging.getLogger(__name__)


def job_prefixes(job_id: int) -> list[str]:
    return [f"source/{job_id}/", f"verified/{job_id}/", f"staging/{job_id}/", f"deliverable/job-{job_id}/", f"export/{job_id}/",
            f"inpaint/job-{job_id}/", f"input/{job_id}/",  # input/ = 규칙 검사 고정 요청(app.flows.text_check)
            aplus_image_prefix(job_id)]


def aplus_image_prefix(job_id: int) -> str:
    """A+ 이미지 칸 파일(일반 크롭 · 누끼 — README 7.9 ② 「이미지 슬롯」). 이 접두사 밖 키는 채택하지 않는다(app.flows.aplus_images) —
    취소 정리 재시도(recovery._purge_archived)는 접두사 단위로만 다시 지우므로 밖에 두면 회수되지 않는다."""
    return f"aplus/job-{job_id}/"


def cancel_job(db: Session, job_id: int, seller_id: int) -> dict[str, Any] | None:
    """사용자 취소. 남의 · 없는 작업 · 카드 삭제(LIB-02)한 작업은 None(→ 404) — 삭제한 작업은 셀러에게 없는 작업이고,
    취소로 status 가 cancelled 로 바뀌면 PM 「삭제해도 done 유지」와 어긋난다. 잠금 대기 중 삭제가 먼저 커밋돼도 잠금 아래에서 다시 본다."""
    if not db.execute(text("SELECT 1 FROM job WHERE id = :j AND seller_id = :s AND content_removed_reason IS NULL"),
                      {"j": job_id, "s": seller_id}).first():
        return None
    job = execution.lock_job(db, job_id)
    if job.get("content_removed_reason") is not None:
        db.rollback()
        return None
    keys = cancel_locked(db, job, reason=common.CANCEL_USER, actor_type=common.ACTOR_SELLER, actor_id=seller_id)
    db.commit()
    purge_storage(job_id, keys)
    return {"jobId": job_id, "status": "cancelled"}


# 24시간 자동 취소 대상(README 7.8 ④ — PM 11-24 「사용자 차례」 5개 상태). 처리 중 · 완료 · 취소는 대상이 아니다
AUTO_CANCEL_STATES = (("draft", "N1"), ("review", "N3"), ("review", "N5"), ("review", "N6"))  # + failed(모든 단계)


def auto_cancel_eligible(job: dict[str, Any]) -> bool:
    return job["status"] == "failed" or (job["status"], job["current_step"]) in AUTO_CANCEL_STATES


def stop_runs(db: Session, job_id: int) -> None:
    """job 잠금 아래 진행 중 실행을 모두 중단한다(표준 실행 = 대표 실행 중단 · 세대 +1 · 늦은 결과 거절 / 0008 이전 레거시 행 = cancelled).
    취소(cancel_locked)와 카드 삭제(app.flows.library_delete)가 함께 쓴다. GPU 쪽 시도도 이 중단으로 폐기 판정을 받는다."""
    for run in db.execute(
        text("SELECT id FROM job_async_task WHERE job_id = :j AND parent_task_id IS NULL AND execution_schema_version = 1 "
             "AND status IN ('pending', 'running') ORDER BY id"), {"j": job_id}
    ).all():
        execution.cancel_run(db, run[0])
    db.execute(text("UPDATE job_async_task SET status = 'cancelled', finished_at = now() "
                    "WHERE job_id = :j AND execution_schema_version = 0 AND status IN ('pending', 'running')"), {"j": job_id})


# 작업의 파일 참조 열 — 취소 · 카드 삭제가 지울 저장소 키를 모은다(접두사 밖 레거시 키 포함)
FILE_REF_SQL = (
    "SELECT file_url FROM source_image WHERE job_id = :j",
    "SELECT unnest(ARRAY[image_key, inpaint_image_url, mask_image_url, render_image_key]) FROM section WHERE job_id = :j",
    "SELECT image_url FROM deliverable WHERE job_id = :j",
    "SELECT file_url FROM export_artifact WHERE job_id = :j",
    "SELECT unnest(ARRAY[staging_key, verified_key]) FROM task_artifact WHERE job_id = :j",
    # A+ 이미지 칸(0025) — 결과 판 CASCADE 로 행이 사라지기 전에 모은다(취소 · 카드 삭제 모두 키 수집이 행 삭제보다 먼저다)
    "SELECT unnest(ARRAY[s.crop_key, s.cutout_key]) FROM aplus_image_slot s JOIN aplus_module m ON m.id = s.module_id "
    "JOIN aplus_result r ON r.id = m.result_id WHERE r.job_id = :j",
)


def collect_file_keys(db: Session, job_id: int) -> list[str]:
    keys: list[str] = []
    for sql in FILE_REF_SQL:
        keys += [r[0] for r in db.execute(text(sql), {"j": job_id}).all() if r[0]]
    return keys


def cancel_locked(db: Session, job: dict[str, Any], *, reason: str, actor_type: str, actor_id: int | None) -> list[str]:
    """job 잠금 아래 취소(사용자 취소 · 자동 취소 공통 — 처리가 같다). 커밋 · S3 삭제는 호출자. 지울 참조 키를 돌려준다."""
    job_id = job["id"]
    keys: list[str] = []
    if job["status"] != "cancelled":
        db.execute(text("UPDATE job SET status = 'cancelled', user_facing_status = 'cancelled', updated_at = now() WHERE id = :j"),
                   {"j": job_id})
        common.write_event(db, job_id, common.EV_JOB_CANCELLED,
                           {"reason": reason, "step": job["current_step"], "from_status": job["status"]})
    stop_runs(db, job_id)
    keys += collect_file_keys(db, job_id)  # 참조 키 수집(접두사 밖 레거시 키 포함)
    section_ids = [r[0] for r in db.execute(text("SELECT id FROM section WHERE job_id = :j"), {"j": job_id}).all()]
    # audit: 콘텐츠(detail) 제거, 행위자·시각·대상은 유지
    db.execute(
        text(
            "UPDATE audit_log SET detail = NULL WHERE detail IS NOT NULL AND ("
            "(target_type = 'job' AND target_id = :j) OR (target_type = 'section' AND target_id = ANY(:sids)) "
            "OR (detail->'execution'->>'job_id') = CAST(:j AS text))"
        ),
        {"j": job_id, "sids": section_ids},
    )
    db.execute(text("UPDATE job SET current_analysis_task_id = NULL WHERE id = :j"), {"j": job_id})
    for sql in (
        "DELETE FROM task_handoff WHERE job_id = :j",  # payload·산출물 행(CASCADE)
        "DELETE FROM deliverable WHERE job_id = :j",
        "DELETE FROM section WHERE job_id = :j",  # 블록·판정·산출물 연결 CASCADE
        "DELETE FROM source_image WHERE job_id = :j",
        "DELETE FROM export_artifact WHERE job_id = :j",
        "DELETE FROM aplus_result WHERE job_id = :j",  # A+ 결과 판 — 모듈 · 텍스트 슬롯(셀러 문구 · 번역문) CASCADE(0021)
        "DELETE FROM edit_signal WHERE job_id = :j",
        "DELETE FROM job_keyword WHERE job_id = :j",
        # event_log 는 지우지 않는다 — F-JOB-07 남는 것(작업 이벤트, 문구 없음). README 7.8 ④
        "DELETE FROM edit_idempotency WHERE job_id = :j",  # 저장 재전송 기록(응답에 번역문이 들어 있음)
        "UPDATE job_async_task SET error_message = NULL WHERE job_id = :j AND error_message IS NOT NULL",
        "UPDATE job SET product_name = NULL, product_code = NULL WHERE id = :j",
    ):
        db.execute(text(sql), {"j": job_id})
    common.write_audit(db, action_type=common.ACT_JOB_CONTENT_DELETED, target_type="job", target_id=job_id, detail=None,
                       actor_type=actor_type, actor_id=actor_id)
    return keys


def purge_storage(job_id: int, keys: list[str] | None = None) -> dict[str, int]:
    """{deleted, failed}. failed = 지우지 못한 접두사 · 키(일괄 삭제의 개별 실패 포함) — 성공으로 세지 않는다.
    실패는 오류 로그로 남기고 복구 프로세스가 기간 안에 다시 지운다."""
    store = get_store()
    n, failed = 0, 0
    for p in job_prefixes(job_id):
        try:
            n += store.delete_prefix(p)
        except DeleteIncomplete as e:
            n += e.deleted
            failed += e.failed
            log.error("콘텐츠 삭제 미완료 job=%s prefix=%s — %s", job_id, p, e)
        except Exception:  # noqa: BLE001 — 복구 프로세스가 다시 지운다
            failed += 1
            log.exception("콘텐츠 삭제 실패 job=%s prefix=%s", job_id, p)
    for k in keys or []:
        try:
            store.delete(k)
            n += 1
        except Exception:  # noqa: BLE001
            failed += 1
            log.exception("콘텐츠 삭제 실패 job=%s key=%s", job_id, k)
    return {"deleted": n, "failed": failed}
