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
