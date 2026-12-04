"""OTC 종류(monograph) — 선택지 목록과 작업 값(otcMonograph) 검증 · 신규 작업 표시가 같은 기준을 쓴다.

근거: PM 11-30 결정(신규 OTC · 복합 작업은 종류 필수 · 고른 종류 기준 검사 · 종류 없는 기존 작업은 현행 동작 · 백필 없음),
정본 JobPatch.regulatoryClass(PM 11-04 — OTC · 복합 → 화장품 · 잘 모름이면 종류를 지움 · OTC ↔ 복합 유지 · 국가를 바꾸면 다시 고름).
필드 이름 · 형 · 오류 형식 · 초기화 규칙 · 기존 작업 제외 · 켜는 순서는 FE 12-03 동의(docs/README.md 「OTC 종류」 행).
목록 API(GET /master/otc-monographs)는 FE 가 쓰지 않는다(12-03 FE 동의 — 화면의 기존 4개) · 서버 내부 기준과 같은 출처.

- 선택지 = master_otc_monograph(0020)의 그 국가 행(display_order 순). 값은 사전 행 monograph_key 와 같은 열쇠 코드.
- 작업 값 = job.otc_monograph_key(0024). 규제 분류가 otc · combination 이고 국가가 있을 때만 값을 가진다(DB CHECK · FK 와 같은 규칙).
- 신규 작업 표시 = job.otc_monograph_required(0024). 종류 필수 스위치가 켜진 서버가 작업을 만들 때 true.
"""
import os
from typing import Any, Optional

from sqlalchemy import text
from sqlalchemy.orm import Session

OTC_CLASSES = ("otc", "combination")  # 종류를 고르는 규제 분류(조회 규칙이 OTC 기준 — D8)
REQUIRED_ENV = "PIXLATE_OTC_MONOGRAPH_REQUIRED"


def required_for_new_jobs() -> bool:
    """종류 필수 스위치(기본 꺼짐). 켜진 서버가 만든 작업만 「신규 OTC 작업」으로 표시해 최초 분석에서 종류를 필수로 확인한다.
    켜기 전 조건: FE 의 종류 선택 화면 배포 · 운영 사전 열쇠 적재. 꺼져 있으면 아무 작업도 막지 않는다(현행 동작)."""
    return os.getenv(REQUIRED_ENV, "").strip() == "1"


def selectable(db: Session, country: str) -> list[dict[str, Any]]:
    """계약 `OtcMonograph` 배열(displayOrder 순). 그 국가의 선택지가 없으면 빈 배열."""
    rows = db.execute(
        text("SELECT monograph_key, name_ko, name_en_short, display_order FROM master_otc_monograph "
             "WHERE country_code = :c ORDER BY display_order, monograph_key"),
        {"c": country},
    ).mappings().all()
    return [{"code": r["monograph_key"], "name": r["name_ko"], "nameEn": r["name_en_short"], "displayOrder": r["display_order"]}
            for r in rows]


def problem(db: Session, code: str, country: Optional[str], regulatory_class: Optional[str]) -> Optional[str]:
    """값을 넣으려는 작업 상태(요청 적용 뒤의 국가 · 분류)에서 이 code 를 저장할 수 없는 이유. 저장할 수 있으면 None.
    문자열은 계약 값이 아니다(FE 는 loc 로만 처리)."""
    if regulatory_class not in OTC_CLASSES:
        return "otc monograph requires otc or combination"
    if not country or db.execute(
        text("SELECT 1 FROM master_otc_monograph WHERE country_code = :c AND monograph_key = :k"), {"c": country, "k": code},
    ).first() is None:
        return "unknown otc monograph"
    return None
