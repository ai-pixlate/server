"""BRD — 브랜드/로고 (API-BRD-01~07, 🟢9월).

BRD-01~04(브랜드 CRUD)·BRD-05~07(로고 S3)은 실제 DB/S3. seller_id는 Bearer
토큰에서 추출(get_current_seller)하며, 브랜드는 셀러 소유 범위로 제한한다.
"""
from typing import Optional

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.orm import Session

from app import s3
from app.db import get_db
from app.job_access import ACTIVE_JOB_SQL
from app.routers.jobs import JOB_CHANGED_AT_SQL
from app.schemas import LogoFormat
from app.security import get_current_seller

router = APIRouter(tags=["Brands"])

# last_job_changed_at: 그 브랜드 작업(취소 · 카드 삭제 제외 — ACTIVE_JOB_SQL) 중 가장 늦은 「마지막으로 바뀐 때」 유효 시각
# (JOB_CHANGED_AT_SQL — 기록 없는 옛 작업은 생성 시각, PM 12-02). 남은 작업이 없으면(취소 · 삭제 작업만 있어도) NULL =
# 「작업 없는 브랜드」. 저장값이 없고 조회 때 계산하므로 삭제 뒤에는 남은 작업으로 다시 계산된다(삭제는 시각을 올리지 않는다).
# H0 브랜드 블록 · M2 · M0 브랜드 목록 순서(PM 11-30 · 12-02)의 기준 — 브랜드 행의 updated_at(브랜드 정보 수정)과 다른 값이다.
_BRAND_COLS = (
    "id, name_ko, name_en, brand_overview, core_audience, created_at, updated_at, "
    f"(SELECT MAX({JOB_CHANGED_AT_SQL}) FROM job j WHERE j.brand_id = brand.id AND {ACTIVE_JOB_SQL}) AS last_job_changed_at"
)


def _require_brand_owned(db: Session, brand_id: int, seller_id: int) -> None:
    owned = db.execute(
        text("SELECT 1 FROM brand WHERE id = :b AND seller_id = :s"),
        {"b": brand_id, "s": seller_id},
    ).first()
    if not owned:
        raise HTTPException(status_code=404, detail="brand not found")


def _to_brand(r) -> dict:
    return {
        "id": r["id"],
        "nameKo": r["name_ko"],
        "nameEn": r["name_en"],
        "overview": r["brand_overview"],
        "targetCustomer": r["core_audience"],
        "createdAt": r["created_at"].isoformat() if r["created_at"] else None,
        "updatedAt": r["updated_at"].isoformat() if r["updated_at"] else None,
        "lastJobChangedAt": r["last_job_changed_at"].isoformat() if r["last_job_changed_at"] else None,
    }


class BrandCreate(BaseModel):
    nameKo: str = Field(examples=["픽스에이트"])
    nameEn: str = Field(examples=["Pixlate"])  # 필수 (누락 시 422)
    overview: Optional[str] = None
    targetCustomer: Optional[str] = None


class BrandUpdate(BaseModel):
    nameKo: Optional[str] = None
    nameEn: Optional[str] = None
    overview: Optional[str] = None
    targetCustomer: Optional[str] = None


# ── BRD-01~04: 실제 DB ────────────────────────────────────────────
@router.get("/brands", summary="API-BRD-01 브랜드 목록 조회 (DB)")
def list_brands(db: Session = Depends(get_db), seller_id: int = Depends(get_current_seller)):
    # 순서(PM 11-30 · 12-02): 그 브랜드 작업의 마지막으로 바뀐 때 최신순 → 작업 없는 브랜드(취소 작업만 있는 브랜드 포함)는
    # 뒤에 먼저 등록한 순. 같은 시각이면 먼저 등록한 순.
    rows = db.execute(
        text(f"SELECT {_BRAND_COLS} FROM brand WHERE seller_id = :s ORDER BY last_job_changed_at DESC NULLS LAST, id"),
        {"s": seller_id},
    ).mappings().all()
    return [_to_brand(r) for r in rows]


@router.post("/brands", status_code=201, summary="API-BRD-02 브랜드 등록 (DB)")
def create_brand(body: BrandCreate, db: Session = Depends(get_db), seller_id: int = Depends(get_current_seller)):
    if not body.nameEn.strip():
        raise HTTPException(status_code=400, detail={"code": "VALIDATION_ERROR", "message": "nameEn is required",
                                                     "fields": [{"loc": ["body", "nameEn"], "msg": "nameEn is required"}]})
    r = db.execute(
        text(
            "INSERT INTO brand (seller_id, name_ko, name_en, brand_overview, core_audience) "
            "VALUES (:s, :ko, :en, :ov, :tc) "
            f"RETURNING {_BRAND_COLS}"
        ),
        {"s": seller_id, "ko": body.nameKo, "en": body.nameEn,
         "ov": body.overview, "tc": body.targetCustomer},
    ).mappings().one()
    db.commit()
    return _to_brand(r)


@router.get("/brands/{brand_id}", summary="API-BRD-03 브랜드 상세 조회 (DB)")
def get_brand(brand_id: int, db: Session = Depends(get_db), seller_id: int = Depends(get_current_seller)):
    r = db.execute(
        text(f"SELECT {_BRAND_COLS} FROM brand WHERE id = :id AND seller_id = :s"),
        {"id": brand_id, "s": seller_id},
    ).mappings().first()
    if not r:
        raise HTTPException(status_code=404, detail="brand not found")
    return _to_brand(r)


@router.patch("/brands/{brand_id}", summary="API-BRD-04 브랜드 정보 수정 (DB)")
def update_brand(brand_id: int, body: BrandUpdate, db: Session = Depends(get_db), seller_id: int = Depends(get_current_seller)):
    # nameEn 을 빈값/null 로 바꾸는 요청은 차단 (규격 F-BRD-07)
    if body.nameEn is not None and not body.nameEn.strip():
        raise HTTPException(status_code=400, detail={"code": "VALIDATION_ERROR", "message": "nameEn must not be empty",
                                                     "fields": [{"loc": ["body", "nameEn"], "msg": "nameEn must not be empty"}]})

    fields: dict = {}
    if body.nameKo is not None:
        fields["name_ko"] = body.nameKo
    if body.nameEn is not None:
        fields["name_en"] = body.nameEn
    if body.overview is not None:
        fields["brand_overview"] = body.overview
    if body.targetCustomer is not None:
        fields["core_audience"] = body.targetCustomer

    if not fields:  # 바꿀 게 없으면 현재 값 반환
        return get_brand(brand_id, db, seller_id)

    set_clause = ", ".join(f"{k} = :{k}" for k in fields)
    params = {**fields, "id": brand_id, "s": seller_id}
    r = db.execute(
        text(
            f"UPDATE brand SET {set_clause}, updated_at = now() "
            f"WHERE id = :id AND seller_id = :s RETURNING {_BRAND_COLS}"
        ),
        params,
    ).mappings().first()
    if not r:
        raise HTTPException(status_code=404, detail="brand not found")
    db.commit()
    return _to_brand(r)


# ── BRD-05~07: 로고 (실제 S3 + DB) ────────────────────────────────
@router.post("/brands/{brand_id}/logos", status_code=201, summary="API-BRD-05 브랜드 로고 추가 (S3+DB)")
def add_logo(brand_id: int, file: UploadFile = File(...), db: Session = Depends(get_db), seller_id: int = Depends(get_current_seller)):
    _require_brand_owned(db, brand_id, seller_id)
    fmt = "png"
    if file.filename and "." in file.filename:
        ext = file.filename.rsplit(".", 1)[-1].lower()
        if ext in LogoFormat._value2member_map_:
            fmt = ext

    base_order = db.execute(
        text("SELECT COALESCE(MAX(order_no), 0) FROM brand_logo WHERE brand_id = :b"),
        {"b": brand_id},
    ).scalar()
    order_no = int(base_order or 0) + 1

    key = s3.make_key(f"logos/{brand_id}", file.filename)
    s3.upload_fileobj(file.file, key, content_type=file.content_type)

    row = db.execute(
        text(
            "INSERT INTO brand_logo (brand_id, logo_key, format, order_no) "
            "VALUES (:b, :k, :f, :o) RETURNING id"
        ),
        {"b": brand_id, "k": key, "f": fmt, "o": order_no},
    ).mappings().one()
    db.commit()
    return {"id": row["id"], "format": fmt, "orderNo": order_no, "logoUrl": s3.presigned_get(key)}


@router.get("/brands/{brand_id}/logos", summary="API-BRD-06 브랜드 로고 목록 (S3+DB)")
def list_logos(brand_id: int, db: Session = Depends(get_db), seller_id: int = Depends(get_current_seller)):
    _require_brand_owned(db, brand_id, seller_id)
    rows = db.execute(
        text("SELECT id, logo_key, format, order_no FROM brand_logo WHERE brand_id = :b ORDER BY order_no"),
        {"b": brand_id},
    ).mappings().all()
    return [
        {"id": r["id"], "format": r["format"], "orderNo": r["order_no"], "logoUrl": s3.presigned_get(r["logo_key"])}
        for r in rows
    ]


@router.delete("/brands/{brand_id}/logos/{logo_id}", status_code=204, summary="API-BRD-07 브랜드 로고 삭제 (S3+DB)")
def delete_logo(brand_id: int, logo_id: int, db: Session = Depends(get_db), seller_id: int = Depends(get_current_seller)):
    _require_brand_owned(db, brand_id, seller_id)
    r = db.execute(
        text("SELECT logo_key FROM brand_logo WHERE id = :id AND brand_id = :b"),
        {"id": logo_id, "b": brand_id},
    ).mappings().first()
    if not r:
        raise HTTPException(status_code=404, detail="logo not found")
    db.execute(text("DELETE FROM brand_logo WHERE id = :id"), {"id": logo_id})
    db.commit()
    s3.delete_object(r["logo_key"])
    return None
