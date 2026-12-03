"""판매 사이트(PRD v3.6.4 F-CH-12 · PL-18) — 목록(masterSalesSites)과 작업 값(salesSite) 검증이 같은 기준을 쓴다.

고를 수 있는 사이트 = sales_site 에서 활성이고, 표현 사전에 그 사이트의 채널 규칙 행(dict_type='channel' · site_key = code)이
있는 사이트. 목록에 없는 code 는 작업에 저장하지 않는다(400 — 계약 JobCreate · JobPatch.salesSite).
규격(channel_spec)과는 다른 축이다 — specType · channelSpecId 와 맞추지 않는다.
"""
from typing import Any, Optional

from sqlalchemy import text
from sqlalchemy.orm import Session

_SELECTABLE = (
    "SELECT s.code, s.name FROM sales_site s "
    "WHERE s.is_active = true AND EXISTS ("
    "SELECT 1 FROM expression_dictionary d WHERE d.dict_type = 'channel' AND d.site_key = s.code)"
)


def selectable_sites(db: Session) -> list[dict[str, Any]]:
    """계약 `SalesSite` 배열(code 순). 고를 사이트가 없으면 빈 배열."""
    rows = db.execute(text(_SELECTABLE + " ORDER BY s.code")).mappings().all()
    return [{"code": r["code"], "name": r["name"]} for r in rows]


def is_selectable(db: Session, code: Optional[str]) -> bool:
    if code is None:
        return False
    return db.execute(text(_SELECTABLE + " AND s.code = :c"), {"c": code}).first() is not None


# ---------------------------------------------------------------------------------------------------------
# 채널 검사 상태 공개 변환(계약 Job.salesSiteCheck · Section.channelCheck — FE 12-03 확정 · README 7.x)
# 근거는 **현재 분석 실행의 명시 기록**만 쓴다: 실행 scope 의 검사 연결 표시(channel_check) · 고정 판매 사이트(sales_site),
# 분석 채택 기록(task_handoff.verify_result)의 채널 사전 상태, 섹션 original_verdict.channel_status.
# 지금 DB 의 사전 행이나 판정 행(section_verdict)의 유무로 상태를 추정하지 않는다. 기록이 없거나 맞지 않으면 null(성공으로 채우지 않음).
# ---------------------------------------------------------------------------------------------------------
_CHANNEL_CHECK = {"ok": "completed", "failed": "failed", "not_inspected": "not_checked"}


def channel_check(original_verdict: Any) -> Optional[str]:
    """섹션 original_verdict.channel_status(채택 때 기록) → 공개 channelCheck. 기록이 없으면 null(채널 검사가 적용되지 않은 판정)."""
    if not isinstance(original_verdict, dict):
        return None
    return _CHANNEL_CHECK.get(original_verdict.get("channel_status"))


def sales_site_check(db: Session, current_analysis_task_id: Optional[int]) -> Optional[dict[str, Any]]:
    """현재 공개된 분석 결과(job.current_analysis_task_id — 분석 완료 때 교체)에 속한 채널 검사 요약. 최초 분석 완료 전에는 공개 결과가 없어
    null, 재분석 중에는 직전 완료 결과 기준을 유지하고 새 분석이 완료돼 결과가 교체되면 함께 바뀐다(진행 여부는 JOB-05). 그 결과를 만든 실행의
    기록에 검사 연결 표시가 없으면(공급 스위치가 꺼진 채 시작한 실행 · 이 기록 이전 실행 — 현재 환경변수가 아니라 실행 기록 기준) null.
    판매 사이트를 골랐다는 이유만으로 checked 를 만들지 않는다."""
    if current_analysis_task_id is None:
        return None
    from app.flows.analysis import CHANNEL_CHECK_SCOPE_KEY

    scope = db.execute(text("SELECT run_scope FROM job_async_task WHERE id = :r"), {"r": current_analysis_task_id}).scalar()
    if not isinstance(scope, dict) or scope.get(CHANNEL_CHECK_SCOPE_KEY) is not True:
        return None  # 검사가 연결되지 않은 실행
    site = scope.get("sales_site")
    if site is None:
        return {"status": "not_selected", "salesSite": None, "failedSectionCount": 0}
    vr = db.execute(
        text("SELECT h.verify_result FROM task_handoff h JOIN job_async_task a ON a.id = h.task_id "
             "WHERE a.parent_task_id = :r AND a.stage = 'analyze' AND h.state = 'adopted' ORDER BY h.id DESC LIMIT 1"),
        {"r": current_analysis_task_id},
    ).scalar()
    status = vr.get("channel_dictionary") if isinstance(vr, dict) else None
    if status == "unavailable":
        return {"status": "unavailable", "salesSite": site, "failedSectionCount": 0}
    if status != "ok":
        return None  # 채택 기록에 채널 사전 상태가 없다 — 추정하지 않는다
    failed = db.execute(
        text("SELECT count(*) FROM section WHERE analysis_task_id = :r AND original_verdict->>'channel_status' = 'failed'"),
        {"r": current_analysis_task_id},
    ).scalar()
    return {"status": "checked", "salesSite": site, "failedSectionCount": int(failed or 0)}
