"""MST — 마스터 데이터 (API-MST-01~07, 🟢9월).

MST-01(국가)·MST-02(언어)는 실제 DB(master_country·master_language)에서 조회한다.
나머지(MST-03~07)는 아직 mock 응답.
"""
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import text
from sqlalchemy.orm import Session

from app import otc_monograph
from app.db import get_db
from app.sales_site import selectable_sites
from app.security import get_current_seller

router = APIRouter(tags=["Master"])


@router.get("/master/countries", summary="API-MST-01 타겟 국가 목록 (DB)")
def countries(db: Session = Depends(get_db)):
    rows = db.execute(
        text(
            "SELECT code, name, has_regulatory_dictionary "
            "FROM master_country ORDER BY code"
        )
    ).mappings().all()
    return [
        {
            "code": r["code"],
            "name": r["name"],
            "hasRegulatoryDictionary": r["has_regulatory_dictionary"],
        }
        for r in rows
    ]


@router.get("/master/languages", summary="API-MST-02 도착 언어 목록 (DB)")
def languages(db: Session = Depends(get_db)):
    rows = db.execute(
        text("SELECT code, name FROM master_language ORDER BY code")
    ).mappings().all()
    return [{"code": r["code"], "name": r["name"]} for r in rows]


@router.get("/master/regulatory-classes", summary="API-MST-03 규제 분류 목록(국가별) (DB)")
def regulatory_classes(country: str = Query(..., examples=["US"]), db: Session = Depends(get_db)):
    rows = db.execute(
        text(
            "SELECT code, name, is_escape_hatch FROM master_regulatory_class "
            "WHERE country_code = :c ORDER BY code"
        ),
        {"c": country},
    ).mappings().all()
    return [{"code": r["code"], "name": r["name"], "country": country, "isEscapeHatch": r["is_escape_hatch"]} for r in rows]


@router.get("/master/categories", summary="API-MST-04 카테고리 트리 (DB)")
def categories(db: Session = Depends(get_db)):
    """계약 `Category` 평면 배열 — 노드마다 한 원소, 트리는 `parentId`로 잇는다(화면이 조립). 순서는 id.

    선택 가능 여부는 `isLeaf`(category_master.is_leaf)다. 작업 생성·수정의 categoryId 검증도 같은 값을 쓴다.
    """
    rows = db.execute(
        text("SELECT id, parent_id, name, amazon_node, is_leaf, path FROM category_master ORDER BY id"),
    ).mappings().all()
    return [
        {"id": r["id"], "parentId": r["parent_id"], "name": r["name"], "amazonNode": r["amazon_node"],
         "isLeaf": r["is_leaf"], "path": r["path"]}
        for r in rows
    ]


@router.get("/master/channel-specs", summary="API-MST-05 규격(채널) 목록 (DB)")
def channel_specs(db: Session = Depends(get_db)):
    rows = db.execute(
        text("SELECT id, code, name, spec_type, is_active FROM channel_spec WHERE is_active = true ORDER BY id"),
    ).mappings().all()
    # isActive 는 계약 ChannelSpec 의 기존 속성 — 활성 행만 돌려주므로 항상 true 지만 FE 가 A+ 채널 판정에 쓰므로 싣는다
    return [{"id": r["id"], "code": r["code"], "name": r["name"], "specType": r["spec_type"],
             "isActive": bool(r["is_active"])} for r in rows]


@router.get("/master/sales-sites", summary="판매 사이트 목록 (DB · masterSalesSites)")
def sales_sites(db: Session = Depends(get_db), seller_id: int = Depends(get_current_seller)):
    """계약 `SalesSite` 배열 — 활성이고 채널 규칙 행이 있는 사이트만(F-CH-12). 고를 사이트가 없으면 빈 배열.
    작업 salesSite 검증과 같은 기준(app.sales_site)이다. 규격 목록(MST-05)과 다른 축.
    인증은 정본(masterSalesSites 401)대로 로그인 필요 — 다른 마스터 경로의 현행 무인증은 이 경로에서 바꾸지 않는다(기존 사안)."""
    return selectable_sites(db)


@router.get("/master/otc-monographs", summary="OTC 종류 목록(국가별) (DB · masterOtcMonographs) — FE 는 쓰지 않음(12-03 FE 동의) · 서버 내부 기준과 같은 출처")
def otc_monographs(country: str = Query(..., examples=["US"]), db: Session = Depends(get_db),
                   seller_id: int = Depends(get_current_seller)):
    """계약 `OtcMonograph` 배열(displayOrder 순) — master_otc_monograph(0020)의 그 국가 행. 선택지가 없는 국가는 빈 배열.
    작업 otcMonograph 검증과 같은 기준(app.otc_monograph)이다. 인증은 새 마스터 경로 선례(masterSalesSites)대로 로그인 필요."""
    return otc_monograph.selectable(db, country)


@router.get("/master/channel-specs/{spec_id}/upload-guide", summary="API-MST-06 규격 종속 업로드 안내 (DB)")
def upload_guide(spec_id: int, db: Session = Depends(get_db)):
    # 없는 channelSpecId = 404 NOT_FOUND(masterUploadGuide · README 7.9 ① — details.reason 은 정하지 않았다).
    # 비활성 채널의 응답 · 응답 키(UploadGuide 와 현행 키 불일치) · recommendedCount 기본값은 미합의(7.9 ③ O7)라 그대로 둔다.
    exists = 0 < spec_id <= 2**63 - 1 and db.execute(
        text("SELECT 1 FROM channel_spec WHERE id = :id"), {"id": spec_id}).first() is not None
    if not exists:
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": "channel spec not found"})
    modules = db.execute(
        text(
            "SELECT module_name, usage_type, char_limit, recommended_count "
            "FROM module_spec WHERE channel_spec_id = :id ORDER BY id"
        ),
        {"id": spec_id},
    ).mappings().all()
    return {
        "channelSpecId": spec_id,
        "format": ["jpg", "png"],
        "maxSizeMb": 20,
        "recommendedCount": sum((m["recommended_count"] or 0) for m in modules) or 10,
        "modules": [
            {"moduleName": m["module_name"], "usageType": m["usage_type"],
             "charLimit": m["char_limit"], "recommendedCount": m["recommended_count"]}
            for m in modules
        ],
        "guideText": "JPG/PNG, 파일당 20MB 이하",
    }


@router.get("/master/versions", summary="API-MST-07 마스터 버전 조회 (DB)")
def versions(db: Session = Depends(get_db)):
    rows = db.execute(
        text("SELECT data_type, version, is_current, loaded_at FROM master_data_version ORDER BY data_type"),
    ).mappings().all()
    return {
        r["data_type"]: {
            "version": r["version"],
            "isCurrent": r["is_current"],
            "loadedAt": r["loaded_at"].isoformat() if r["loaded_at"] else None,
        }
        for r in rows
    }
