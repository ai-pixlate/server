"""OTC 종류 기준 묶음 — 실제 v12 사전(11-27 전달본)을 일회용 DB 에 적재해 종류별 공급 행 집합을 고정한다.

PM 11-30 결정 · AI 합의 2026-12-02(사용자 전달): 공통 전체 + 고른 종류와 다른 cosmetic + 고른 종류의 otc.
종류를 주지 않으면 지금과 같다(행 선택 · 저장 묶음 · AI 묶음 바이트). 0020(사전 열쇠)까지만 필요하다 — job 열(0024)과 무관."""
from __future__ import annotations

import pytest
from alembic import command

from app.dictionary_bundle import BundleError, build_bundle, to_ai_bundle
from app.manifest import canonical_json
from pipeline.handoff.bundle import check_bundle
from tests.exec_db import bound_app_db
from tests.test_dictionary_db import BUNDLE_CLASSES, _bundles, _run, head  # noqa: F401 (fixture)
from tests.test_dictionary_ingest import V12_1127, V12_FINAL, v12_delivery
from tests.test_glossary_db import ADMIN_URL, _alembic, _q, db_url  # noqa: F401 (fixture)

pytestmark = [pytest.mark.skipif(not ADMIN_URL, reason="GLOSSARY_TEST_DATABASE_URL 없음"),
              pytest.mark.skipif(v12_delivery(V12_1127) is None or v12_delivery(V12_FINAL) is None,
                                 reason="DICT_XLSX_DIR 에 v12 두 파일(10-30 최종 · 11-27) 없음")]

# v12 11-27 파일의 열쇠(계약안 1-3 — 파일 직접 읽음)
COMMON = ["RG-001", "RG-002", "RG-008", "RG-024", "RG-025", "RG-035", "RG-036", "RG-037", "RG-038", "RG-039", "RG-042"]
OTC_M020 = ["RG-003", "RG-011", "RG-012", "RG-013", "RG-014", "RG-015", "RG-016", "RG-020", "RG-021", "RG-022"]
EXPECTED = {  # 종류 → 공급 행(external_id 순)
    "M020": sorted(COMMON + ["RG-023", "RG-040", "RG-041"] + OTC_M020),     # 24 = 11 + 3 + 10
    "M032": sorted(COMMON + ["RG-023", "RG-043", "RG-044"]),                # 14 = 11 + 2 + 1
    "M006": sorted(COMMON + ["RG-040", "RG-041", "RG-043"]),                # 14 = 11 + 3 + 0(otc 없음)
    "M016": sorted(COMMON + ["RG-023", "RG-040", "RG-041", "RG-043"]),      # 15 = 11 + 4 + 0(otc 없음)
}


@pytest.fixture
def keyed(head):
    """11-27 파일을 열쇠까지 적재하고 NOT VALID 제약을 검사한 DB(재적재 뒤 상태)."""
    assert _run(head, "load", v12_delivery(V12_1127)) == 0
    _q(head, "ALTER TABLE expression_dictionary VALIDATE CONSTRAINT ck_expr_dict_monograph_key")
    return head


def _build(url, cls, key=None):
    with bound_app_db(url):
        return build_bundle("US", cls, otc_monograph_key=key)


@pytest.mark.parametrize("key", sorted(EXPECTED))
@pytest.mark.parametrize("cls", ["otc", "combination"])
def test_monograph_supply_rows_per_key(keyed, cls, key):
    b = _build(keyed, cls, key)
    ids = [e["external_id"] for e in b["regulatory"]["entries"]]
    assert ids == EXPECTED[key] and len(ids) == {"M020": 24, "M032": 14, "M006": 14, "M016": 15}[key]
    assert b["selection_basis"] == "monograph" and b["otc_monograph_key"] == key
    assert b["applied_classes"] == ["otc", "common"]  # 분류 규칙 값은 그대로 기록(공급 범위는 selection_basis)
    for e in b["regulatory"]["entries"]:
        assert "monograph_key" in e
        assert (e["monograph_key"] is None) == (e["regulatory_class"] == "common")
    otc = [e for e in b["regulatory"]["entries"] if e["regulatory_class"] == "otc"]
    assert all(e["monograph_key"] == key for e in otc) and (len(otc) == 0) == (key in ("M006", "M016"))
    ai = to_ai_bundle(b)
    assert ai["regulation_scope"] == {"basis": "monograph", "monograph_key": key}
    cb = check_bundle(ai, target_country="US", regulatory_class=cls)  # AI 쪽 정합성 검사(공급 규칙 · 지문) 통과
    assert [r.external_id for r in cb.supplied_regulation(cls)] == EXPECTED[key]
    assert cb.identity["regulation_monograph_key"] == key
    assert to_ai_bundle(b) == ai  # 결정적


def test_classic_bundles_unchanged_by_monograph_code(keyed):
    """종류를 주지 않으면 키가 늘지 않고 행 선택이 분류 기준 그대로다(otc 22 · cosmetic 15).
    0020 · 열쇠 적재 전후 바이트 불변은 test_dictionary_db 의 두 시험이 지킨다."""
    got = _bundles(keyed)
    for cls in BUNDLE_CLASSES:
        stored, _, ai, _, ids = got[cls]
        assert '"monograph_key"' not in stored and '"monograph_key"' not in ai
        assert '"selection_basis"' not in stored and '"regulation_scope"' not in ai
        assert canonical_json(_build(keyed, cls)) == canonical_json(_build(keyed, cls, None)) == stored
    assert len(got["otc"][4]) == 22 and "RG-044" in got["otc"][4] and got["combination"][4] == got["otc"][4]
    assert len(got["cosmetic"][4]) == 15 and got["unknown"][4] == got["cosmetic"][4]


@pytest.mark.parametrize("cls", ["cosmetic", "unknown"])
def test_key_with_non_otc_class_is_rejected(keyed, cls):
    with pytest.raises(BundleError) as e:
        _build(keyed, cls, "M020")
    assert e.value.code == "REGULATORY_CLASS_INVALID" and not e.value.retryable


def test_unknown_key_is_rejected(keyed):
    with pytest.raises(BundleError) as e:
        _build(keyed, "otc", "M999")
    assert e.value.code == "REGULATORY_CLASS_INVALID" and not e.value.retryable


def test_keyless_dictionary_is_not_supplied_by_monograph(head):
    """열쇠 적재 전(dev 와 같은 v12 10-30 · 열쇠 없음)에는 종류 기준 묶음을 만들지 않는다 — 조용히 행을 빼지 않는다.
    종류 없는 묶음은 그대로 만들어진다."""
    assert _run(head, "load", v12_delivery(V12_FINAL)) == 0
    command.downgrade(_alembic(), "0019")
    command.upgrade(_alembic(), "0020")  # 열쇠 NULL(dev 와 같은 상태)
    with pytest.raises(BundleError) as e:
        _build(head, "otc", "M020")
    assert e.value.code == "REGULATORY_DICT_INVALID" and not e.value.retryable and "열쇠" in str(e.value)
    assert len(_build(head, "otc")["regulatory"]["entries"]) == 22
