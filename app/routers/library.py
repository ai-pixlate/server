"""LIB — 보관함 (API-LIB-01, 🟢9월). 실제 DB(job.is_saved 투영).

브랜드별 보관함(FE 동의 11-26 · 1.2.0 PM 순서 ①): 쿼리 `brandId` 를 주면 그 브랜드의 저장 작업만 준다.
셀러 조건은 그대로 두고 브랜드 조건을 더한다. 남의 · 없는 브랜드는 404 brand_not_found(존재 은닉), 생략하면 기존 동작.
"""
from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.db import get_db
from app.routers.brands import _require_brand_owned
from app.security import get_current_seller

router = APIRouter(tags=["Library"])

_SELECT = (
    "SELECT j.id, j.brand_id, j.product_name, b.name_en AS brand_name, j.target_country, "
    "j.target_lang, j.spec_type, j.saved_at "
    "FROM job j LEFT JOIN brand b ON b.id = j.brand_id "
    "WHERE j.seller_id = :s AND j.is_saved = true "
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
