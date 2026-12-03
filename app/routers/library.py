"""LIB — 보관함 (API-LIB-01 🟢9월 · API-LIB-02 카드 삭제 12월). 실제 DB(job 투영 — 카드 표 없음).

브랜드별 보관함(FE 동의 11-26 · 1.2.0 PM 순서 ①): 쿼리 `brandId` 를 주면 그 브랜드의 카드만 준다.
셀러 조건은 그대로 두고 브랜드 조건을 더한다. 남의 · 없는 브랜드는 404 brand_not_found(존재 은닉), 생략하면 기존 동작.
카드 = 셀러 소유 · 저장함 · 완료 · 삭제 아님(`app.job_access.CARD_SQL` — 카드 삭제 대상 판정과 같은 조건).
"""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.db import get_db
from app.job_access import CARD_SQL
from app.routers.brands import _require_brand_owned
from app.security import get_current_seller

router = APIRouter(tags=["Library"])

_SELECT = (
    "SELECT j.id, j.brand_id, j.product_name, b.name_en AS brand_name, j.target_country, "
    "j.target_lang, j.spec_type, j.saved_at "
    "FROM job j LEFT JOIN brand b ON b.id = j.brand_id "
    f"WHERE {CARD_SQL} "
)
_ORDER = "ORDER BY j.saved_at DESC NULLS LAST, j.id DESC"


@router.get("/library", summary="API-LIB-01 보관함 카드 목록 (DB)")
def library(
    brand_id: Optional[int] = Query(None, alias="brandId"),
    db: Session = Depends(get_db),
    seller_id: int = Depends(get_current_seller),
):
    if brand_id is None:
        rows = db.execute(text(_SELECT + _ORDER), {"s": seller_id}).mappings().all()
    else:
        _require_brand_owned(db, brand_id, seller_id)  # 남의 · 없는 브랜드(0 · 음수 포함) → 404 brand_not_found
        rows = db.execute(text(_SELECT + "AND j.brand_id = :b " + _ORDER), {"s": seller_id, "b": brand_id}).mappings().all()
    return [
        {
            "jobId": r["id"],
            "brandId": r["brand_id"],
            "productName": r["product_name"],
            "brandName": r["brand_name"],
            "targetCountry": r["target_country"],
            "targetLanguage": r["target_lang"],
            "specType": r["spec_type"],
            "thumbnailUrl": None,  # 대표 썸네일(deliverable)은 렌더 단계 이후 연결
            "savedAt": r["saved_at"].isoformat() if r["saved_at"] else None,
        }
        for r in rows
    ]


@router.delete("/library/{job_id}", status_code=204, summary="API-LIB-02 보관함 카드 삭제 (DB+S3)")
def delete_card(job_id: int, db: Session = Depends(get_db), seller_id: int = Depends(get_current_seller)):
    """카드 1장 삭제(PM 12-02 · A 결정 12-02). 결과물 파일과 그 참조를 지우고 작업 행 · done 은 남긴다(복원 없음).
    204 = 삭제 상태(사유 · 시각)와 정리 재시도 근거가 커밋된 성공. 저장소 파일 정리는 응답 뒤에도 이어질 수 있다.
    같은 본인 카드의 재요청(이미 삭제됨)도 204. 남의 · 없는 · 보관함 카드가 아닌 작업은 404."""
    from app.flows.library_delete import delete_card as do_delete

    if not do_delete(db, job_id, seller_id):
        raise HTTPException(status_code=404, detail="card not found")
    return Response(status_code=204)
