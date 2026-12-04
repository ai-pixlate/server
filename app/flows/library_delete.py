"""LIB-02 보관함 카드 삭제(PM 12-02 회신 · A 결정 12-02 — 0022 content_removed_* · content_purge_*).

PM 정책: 대상 = 보관함에 표시되는 완료 카드(app.job_access.CARD_SQL). 지울 것 = 업로드 원본 · 섹션 이미지 · 인페인팅 배경 · 결과물 ·
내보내기(zip · 이미지 · content.csv) 파일. 작업 행은 남기고 status=done 을 유지한다. 소실 사유를 「삭제」로 기록한다. 복원 없음.

A 결정(K1): 파일과 그 파일을 가리키는 참조 행만 정리한다 — source_image · deliverable(+deliverable_section CASCADE) ·
export_artifact · task_handoff(+task_artifact CASCADE). 섹션 행은 남기되 이미지 키 열은 비운다(파일을 지운 뒤 다시 서명 · 다운로드되지
않게). 섹션 · 블록 · 판정 · 수정 기록 · 키워드 · 멱등 기록 · 오류 메시지 · 감사 detail 의 텍스트와 상품명 · 코드는 지우지 않는다.
예외(A 결정 12-02 · 사용자 확정 12-02): A+ 결과 판(aplus_result + 모듈 · 텍스트 슬롯 CASCADE)은 지운다 — 셀러 문구 · 번역문이 들어 있다.

순서(취소 cancel_job 과 같은 잠금 원칙 · cancel_locked 는 부르지 않는다 — 그건 status 를 cancelled 로 바꾸고 상품명을 지운다)
1) 잠금 없이 1차 판정 — 본인 카드가 이미 삭제됐으면 True(204 · 아무것도 안 함), 카드가 아니면 False(404)
2) 작업 행 잠금 → 같은 판정을 다시(동시 요청 · 그사이 취소 · 잠금을 잡고 있던 내보내기가 커밋한 새 산출물까지 이때 본다)
3) 진행 중 실행 중단(cancel.stop_runs — 완료 카드도 재렌더가 돌 수 있다. 늦은 결과가 결과물을 다시 만들지 못하게)
4) 파일 키 수집(cancel.collect_file_keys) → 참조 행 정리 → 사유 · 시각 + **정리 재개 근거**(작업 접두사 밖 키 목록
   `content_purge_keys`, 정리 완료 시각 `content_purged_at` = NULL) → 이벤트 · 감사 → 커밋  ← 204 의 약속은 여기까지
5) 커밋 뒤 저장소 정리(resume_purge). 다 지웠으면 `content_purged_at` 을 찍는다. 실패 · 보호로 남은 것이 있으면 미완료로 두고
   복구 점검(app.recovery._purge_archived)이 감시 기간 안에 같은 기록으로 다시 정리한다 — 커밋 뒤 프로세스가 멈춰도 같다.

키 범위(A 결정): 작업 접두사(cancel.job_prefixes) 아래 파일과, 이 작업 참조 행에서 모은 키(접두사 밖이어도 소유가 DB 참조로 확인됨).
다른 작업이나 공유 대상(브랜드 로고 logos/ 등)이 참조하는 **그 파일만** 남긴다(같은 접두사의 나머지는 지운다). 남긴 파일이 있으면
정리 완료로 세지 않는다(미완료 · 오류 로그 · 감사 detail 에 개수만).
삭제는 last_changed_at · last_activity_at 을 바꾸지 않는다(H0 · 브랜드 순서를 올리지 않음).
"""
from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app import execution
from app.flows import common
from app.flows.cancel import collect_file_keys, job_prefixes, stop_runs
from app.storage import DeleteIncomplete, get_store

log = logging.getLogger(__name__)

REASON_DELETED = "deleted"

# 다른 작업 · 공유 대상이 참조하는 키(이 작업이 모은 키와 같거나, 이 작업 접두사 아래 키)
_OTHER_REFS_SQL = """
SELECT k FROM (
    SELECT logo_key AS k FROM brand_logo
    UNION ALL SELECT file_url FROM source_image WHERE job_id <> :j
    UNION ALL SELECT unnest(ARRAY[image_key, inpaint_image_url, mask_image_url, render_image_key]) FROM section WHERE job_id <> :j
    UNION ALL SELECT image_url FROM deliverable WHERE job_id <> :j
    UNION ALL SELECT file_url FROM export_artifact WHERE job_id <> :j
    UNION ALL SELECT unnest(ARRAY[staging_key, verified_key]) FROM task_artifact WHERE job_id <> :j
    UNION ALL SELECT unnest(ARRAY[s.crop_key, s.cutout_key]) FROM aplus_image_slot s JOIN aplus_module m ON m.id = s.module_id
              JOIN aplus_result r ON r.id = m.result_id WHERE r.job_id <> :j
) x WHERE k IS NOT NULL AND (k = ANY(:keys) OR k LIKE ANY(:prefixes))
"""


def _card_state(job: dict[str, Any] | None, seller_id: int) -> str:
    """'deleted' = 본인 카드였고 이미 삭제됨 / 'card' = 지금 보관함 카드 / 'none' = 남의 · 대상 아님(404)."""
    if job is None or job["seller_id"] != seller_id:
        return "none"
    if job["content_removed_reason"] == REASON_DELETED:
        return "deleted"
    if job["content_removed_reason"] is None and job["is_saved"] and job["status"] == "done":
        return "card"
    return "none"


def _outside_prefixes(job_id: int, keys: list[str]) -> list[str]:
    prefixes = job_prefixes(job_id)
    return [k for k in dict.fromkeys(keys) if not any(k.startswith(p) for p in prefixes)]


def delete_card(db: Session, job_id: int, seller_id: int) -> bool:
    """True = 204(삭제했거나 이미 삭제된 본인 카드). False = 404(남의 · 없는 · 보관함 카드가 아닌 작업)."""
    pre = db.execute(text("SELECT seller_id, is_saved, status, content_removed_reason FROM job WHERE id = :j"),
                     {"j": job_id}).mappings().first()
    state = _card_state(dict(pre) if pre else None, seller_id)
    if state != "card":
        db.rollback()
        return state == "deleted"
    try:
        job = execution.lock_job(db, job_id)
    except execution.NotFound:
        db.rollback()
        return False
    state = _card_state(job, seller_id)
    if state != "card":  # 잠금 대기 중 다른 요청이 먼저 지웠거나(204) 취소됨(404)
        db.rollback()
        return state == "deleted"
    stop_runs(db, job_id)
    keys = list(dict.fromkeys(collect_file_keys(db, job_id)))
    outside = _outside_prefixes(job_id, keys)
    for sql in (
        "DELETE FROM task_handoff WHERE job_id = :j",  # 인계 payload · task_artifact(CASCADE — 스테이징 · 검증 키)
        "DELETE FROM deliverable WHERE job_id = :j",  # deliverable_section CASCADE
        "DELETE FROM export_artifact WHERE job_id = :j",
        "DELETE FROM source_image WHERE job_id = :j",
        # A+ 결과 판 — 모듈 · 텍스트 슬롯(셀러 문구 · 번역문) CASCADE(0021). K1 의 예외(A 결정 12-02 · 사용자 확정 12-02).
        # 파일 키 열이 없다(0021) — A+ 단계 산출 파일은 task_artifact · 작업 접두사로 위에서 이미 모았다.
        "DELETE FROM aplus_result WHERE job_id = :j",
        "UPDATE section SET image_key = NULL, inpaint_image_url = NULL, mask_image_url = NULL, render_image_key = NULL "
        "WHERE job_id = :j",
    ):
        db.execute(text(sql), {"j": job_id})
    # 정리 재개 근거 — 참조 행을 지운 뒤에도 접두사 밖 옛 키까지 다시 지울 수 있게 키 목록을 남긴다(접두사 아래는 작업 id 로 다시 찾는다)
    db.execute(text("UPDATE job SET content_removed_reason = 'deleted', content_removed_at = now(), "
                    "content_purge_keys = :keys, content_purged_at = NULL, updated_at = now() WHERE id = :j"),
               {"j": job_id, "keys": outside})
    referenced = referenced_elsewhere(db, job_id, keys)
    prot = _protected_counts(job_id, keys, referenced)
    detail: dict[str, Any] = {"reason": REASON_DELETED}
    if prot:  # 개수만(키 값 · 콘텐츠는 남기지 않는다)
        detail["protected_keys"] = prot
        log.error("카드 삭제에서 다른 작업 · 공유 대상이 참조하는 파일 %s개를 남김(정리 미완료로 둔다) job=%s", prot, job_id)
    common.write_event(db, job_id, common.EV_CARD_DELETED, {"reason": REASON_DELETED})
    common.write_audit(db, action_type=common.ACT_JOB_CONTENT_DELETED, target_type="job", target_id=job_id,
                       detail=detail, actor_type=common.ACTOR_SELLER, actor_id=seller_id)
    db.commit()
    resume_purge(db, job_id)
    return True


def referenced_elsewhere(db: Session, job_id: int, keys: list[str]) -> set[str]:
    """다른 작업 · 공유 대상(브랜드 로고)이 참조하는 키 중 — 주어진 키와 같거나 이 작업 접두사 아래인 것."""
    return {r[0] for r in db.execute(text(_OTHER_REFS_SQL),
                                     {"j": job_id, "keys": keys, "prefixes": [p + "%" for p in job_prefixes(job_id)]}).all()}


def _protected_counts(job_id: int, keys: list[str], referenced: set[str]) -> int:
    prefixes = job_prefixes(job_id)
    return len({k for k in referenced if k in keys or any(k.startswith(p) for p in prefixes)})


def purge(job_id: int, outside_keys: list[str], referenced: set[str]) -> dict[str, Any]:
    """작업 접두사 아래 파일 + 접두사 밖 키를 지운다. referenced(다른 작업 · 공유 대상 참조) 파일만 남긴다.
    {deleted, failed, protected, remaining}. remaining = 다음에 다시 지울 접두사 밖 키(실패 · 보호).
    완료 = failed 0 · protected 0(보호로 남긴 파일이 있으면 완료로 세지 않는다)."""
    store = get_store()
    n, failed, protected = 0, 0, 0
    for p in job_prefixes(job_id):
        keep = frozenset(k for k in referenced if k.startswith(p))
        protected += len(keep)
        try:
            n += store.delete_prefix(p, keep) if keep else store.delete_prefix(p)
        except DeleteIncomplete as e:
            n += e.deleted
            failed += e.failed
            log.error("카드 삭제 정리 미완료 job=%s prefix=%s — %s", job_id, p, e)
        except Exception:  # noqa: BLE001 — 복구 점검이 다시 지운다
            failed += 1
            log.exception("카드 삭제 정리 실패 job=%s prefix=%s", job_id, p)
    remaining: list[str] = []
    for k in outside_keys:
        if k in referenced:
            protected += 1
            remaining.append(k)
            continue
        try:
            store.delete(k)
            n += 1
        except Exception:  # noqa: BLE001
            failed += 1
            remaining.append(k)
            log.exception("카드 삭제 정리 실패 job=%s key=%s", job_id, k)
    return {"deleted": n, "failed": failed, "protected": protected, "remaining": remaining}


def resume_purge(db: Session, job_id: int) -> dict[str, Any]:
    """정리 재개 근거(content_purge_keys)로 저장소를 정리하고 결과를 기록한다. 삭제 직후 · 복구 점검이 같이 쓴다.
    완료면 content_purged_at = now() · 키 목록 비움. 미완료면 남은 키만 남긴다(다음 점검이 다시)."""
    row = db.execute(text("SELECT content_purge_keys FROM job WHERE id = :j AND content_removed_reason = 'deleted' "
                          "AND content_purged_at IS NULL"), {"j": job_id}).first()
    if row is None:  # 이미 완료 · 삭제 작업 아님
        db.rollback()
        return {"deleted": 0, "failed": 0, "protected": 0, "remaining": [], "done": True}
    outside = list(row[0] or [])
    referenced = referenced_elsewhere(db, job_id, outside)
    db.rollback()  # 읽기만 — 저장소 작업 동안 트랜잭션을 열어 두지 않는다
    res = purge(job_id, outside, referenced)
    done = res["failed"] == 0 and res["protected"] == 0
    db.execute(text("UPDATE job SET content_purge_keys = :rem, content_purged_at = CASE WHEN :done THEN now() END "
                    "WHERE id = :j AND content_removed_reason = 'deleted' AND content_purged_at IS NULL"),
               {"j": job_id, "rem": res["remaining"] or None, "done": done})
    db.commit()
    if not done:
        log.error("카드 삭제 저장소 정리 미완료 job=%s — 실패 %s · 보호 %s, 복구 점검이 감시 기간 안에 다시 정리한다",
                  job_id, res["failed"], res["protected"])
    res["done"] = done
    return res


def repurge(job_id: int) -> dict[str, Any]:
    """복구 점검용 — 새 세션으로 resume_purge."""
    from app import db as app_db

    db = app_db.SessionLocal()
    try:
        return resume_purge(db, job_id)
    finally:
        db.close()
