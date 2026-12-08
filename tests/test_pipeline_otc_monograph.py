"""OTC 종류 기준 공급 — AI 인계 계약 시험(합성 묶음 · 가짜 모델. 실제 사전 · 모델 · DB 아님).

AI 합의 2026-12-02 · 사용자 전달: BE 가 공통 전체 + 고른 종류와 다른 cosmetic + 고른 종류의 otc 행을 골라 보내고,
묶음에 `regulation_scope` · 행별 `monograph_key` 를 싣는다. 그 묶음에서는 공급 행 전부가 검사 범위다(분류로 다시 거르지 않음).
종류 없는 묶음은 두 필드를 생략하며 출력 · 직렬화 · 지문이 그대로다(바이트 대조는 `test_pipeline_handoff.py` 의 예시 재생성 대조)."""
from __future__ import annotations

import copy
from pathlib import Path

import pytest

from pipeline.handoff import examples as ex, judgment, review, translation
from pipeline.handoff.bundle import BundleError, bundle_content_sha256, check_bundle
from pipeline.handoff.validate import validate_report

# 합성 묶음 행의 열쇠: RG-901 · RG-905 = cosmetic M006, RG-902 = cosmetic M032, RG-903 = common, RG-906 = otc M020
KEYS = {"RG-901": "M006", "RG-902": "M032", "RG-903": None, "RG-905": "M006", "RG-906": "M020"}
CLASSIC_OTC_IDS = ["RG-903", "RG-906"]  # 종류 없는 OTC 묶음의 분류 필터 결과(otc + common)


def monograph_bundle(key: str = "M020", *, rows: tuple[str, ...] | None = None) -> dict:
    """BE 가 종류 기준으로 고른 묶음(합성). rows 를 주면 그 행만 싣는다(선택 종류의 otc 행이 0개인 경우 등)."""
    b = ex.bundle()
    keep = rows or tuple(KEYS)
    b["regulation"]["entries"] = [{**e, "monograph_key": KEYS[e["external_id"]]} for e in b["regulation"]["entries"]
                                  if e["external_id"] in keep]
    b["regulation_scope"] = {"basis": "monograph", "monograph_key": key}
    b["bundle_sha256"] = bundle_content_sha256(b)
    return b


def _reseal(b: dict) -> dict:
    b["bundle_sha256"] = bundle_content_sha256(b)
    return b


@pytest.fixture(scope="module")
def reqs(tmp_path_factory):
    root = Path(tmp_path_factory.mktemp("otc")).resolve()
    return {n: (r, fn) for n, r, fn in ex.cases(root)}


def _run(reqs, name: str, bundle: dict, regulatory_class: str = "otc", **over):
    req, fn = reqs[name]
    req = {**copy.deepcopy(req), "bundle": bundle, "regulatory_class": regulatory_class, **over}
    rep = fn(req)
    return req, rep


# ---------------------------------------------------------------------------
# 공급 범위 — 종류 기준 묶음은 공급 행 전부, 종류 없는 묶음은 분류 필터 그대로
# ---------------------------------------------------------------------------
def test_supplied_regulation_monograph_vs_classic():
    mono = check_bundle(monograph_bundle(), target_country="US", regulatory_class="otc")
    assert [r.external_id for r in mono.supplied_regulation("otc")] == list(KEYS)  # cosmetic 3행이 남는다
    assert [r.external_id for r in mono.supplied_regulation("combination")] == list(KEYS)
    classic = check_bundle(ex.bundle(), target_country="US")
    assert [r.external_id for r in classic.supplied_regulation("otc")] == CLASSIC_OTC_IDS
    assert [r.external_id for r in classic.supplied_regulation("cosmetic")] == ["RG-901", "RG-902", "RG-903", "RG-905"]


def test_classic_bundle_identity_and_dump_unchanged():
    """종류 없는 묶음: identity · 행 직렬화에 새 키가 없다(지문 · 스냅샷 그대로)."""
    cb = check_bundle(ex.bundle(), target_country="US")
    assert "regulation_monograph_key" not in cb.identity and cb.regulation_scope is None
    assert all("monograph_key" not in r.model_dump(mode="json") for r in cb.regulation.values())
    assert "regulation_scope" not in cb.raw.model_dump(mode="json")
    mono = check_bundle(monograph_bundle(), target_country="US")
    assert mono.identity["regulation_monograph_key"] == "M020"
    assert mono.regulation["RG-901"].model_dump(mode="json")["monograph_key"] == "M006"
    assert "monograph_key" not in mono.regulation["RG-903"].model_dump(mode="json")  # common(null)은 스냅샷에서 뺀다


# ---------------------------------------------------------------------------
# AI 처리 중에 cosmetic 행을 다시 버리지 않는다 — 판정 · 규칙 검사 · 번역문 판정 · 검증기
# ---------------------------------------------------------------------------
def test_judge_uses_supplied_cosmetic_rows(reqs):
    req, rep = _run(reqs, "judge.completed", monograph_bundle())
    assert rep.outcome == "completed" and validate_report(rep, req) == []
    s1 = rep.payload["sections"][0]
    insp = s1["audit"]["inspection"]["regulatory"]
    assert insp["entries_checked"] == sorted(KEYS) and insp["regulation_scope"] == {"basis": "monograph", "monograph_key": "M020"}
    assert insp["applied_classes"] == ["otc", "common"]  # 분류 규칙 값은 그대로 보고(공급 범위는 regulation_scope · entries_checked)
    assert "RG-901" in {v["external_id"] for v in s1["verdicts"]}  # 「가짜치료」(cosmetic M006) 판정이 남는다
    # 같은 요청을 종류 없는 OTC 묶음으로: cosmetic 행은 범위 밖(지금 동작)
    req2, rep2 = _run(reqs, "judge.completed", ex.bundle())
    assert validate_report(rep2, req2) == []
    c1 = rep2.payload["sections"][0]
    assert c1["audit"]["inspection"]["regulatory"]["entries_checked"] == CLASSIC_OTC_IDS
    assert "regulation_scope" not in c1["audit"]["inspection"]["regulatory"]
    assert "RG-901" not in {v["external_id"] for v in c1["verdicts"]}
    assert rep.payload["bundle"]["regulation_monograph_key"] == "M020" and "regulation_monograph_key" not in rep2.payload["bundle"]


def test_text_check_uses_supplied_cosmetic_rows(reqs):
    req, rep = _run(reqs, "text_check.completed_with_flags", monograph_bundle())
    assert rep.outcome == "completed" and validate_report(rep, req) == []
    b1 = next(b for b in rep.payload["blocks"] if b["block_key"] == "blk_001")
    r = b1["regulatory"]
    assert set(r["checked_ids"]) | set(r["unchecked_ids"]) == set(KEYS)
    assert "RG-901" in {f["external_id"] for f in b1["flags"] if f.get("external_id")}  # 「Fake cure」 cosmetic 행이 걸린다
    m, _ = translation.text_check_manifest(req)
    assert m["regulation_scope"] == {"basis": "monograph", "monograph_key": "M020"} and m["bundle"]["regulation_monograph_key"] == "M020"
    km = translation.text_check_input_key_material(req)["blk_001"]
    assert km["regulation_scope"]["monograph_key"] == "M020" and [x["external_id"] for x in km["regulation"]] == list(KEYS)
    # 종류 없는 OTC 묶음: 키 재료에 새 키가 없고 범위는 분류 필터
    req2 = {**req, "bundle": ex.bundle()}
    km2 = translation.text_check_input_key_material(req2)["blk_001"]
    assert "regulation_scope" not in km2 and [x["external_id"] for x in km2["regulation"]] == CLASSIC_OTC_IDS
    assert "regulation_scope" not in translation.text_check_manifest(req2)[0]


def test_translation_review_uses_supplied_cosmetic_rows(reqs):
    req, rep = _run(reqs, "translation_review.completed", monograph_bundle())
    assert rep.outcome == "completed" and validate_report(rep, req) == []
    scope = rep.payload["scope"]
    assert scope["out_of_scope_item_ids"] == []
    assert set(scope["check_item_ids"]) == {"RG-901", "RG-902", "RG-903", "RG-906"}  # regulated · conditional 전부(cosmetic 포함)
    assert scope["reference_item_ids"] == ["RG-905"]
    assert scope["class_basis"]["regulation_scope"] == {"basis": "monograph", "monograph_key": "M020"}
    keys = review.review_input_key_material(req, ex.config())
    assert next(iter(keys.values()))["class_basis"]["regulation_scope"]["monograph_key"] == "M020"
    req2, rep2 = _run(reqs, "translation_review.completed", ex.bundle())
    assert validate_report(rep2, req2) == []
    assert "regulation_scope" not in rep2.payload["scope"]["class_basis"]
    assert rep2.payload["scope"]["out_of_scope_item_ids"] == ["RG-901", "RG-902", "RG-905"]


def test_translate_accepts_monograph_bundle_and_cosmetic_instruction(reqs):
    """⑧ 번역 지시는 묶음 행으로 찾는다 — 종류 기준 묶음의 cosmetic 행(RG-902) 지시도 그대로 쓴다."""
    req, rep = _run(reqs, "translate.completed", monograph_bundle())
    assert rep.outcome == "completed" and validate_report(rep, req) == []


# ---------------------------------------------------------------------------
# 선택 종류의 otc 행이 0개 — 오류가 아니다(공통 + 다른 종류 cosmetic 만 검사)
# ---------------------------------------------------------------------------
def test_zero_otc_rows_is_not_an_error(reqs):
    b = monograph_bundle("M016", rows=("RG-901", "RG-902", "RG-903", "RG-905"))
    req, rep = _run(reqs, "judge.completed", b)
    assert rep.outcome == "completed" and validate_report(rep, req) == []
    insp = rep.payload["sections"][0]["audit"]["inspection"]["regulatory"]
    assert insp["entries_checked"] == ["RG-901", "RG-902", "RG-903", "RG-905"]
    req, rep = _run(reqs, "text_check.completed_with_flags", b)
    assert rep.outcome == "completed" and validate_report(rep, req) == []
    req, rep = _run(reqs, "translation_review.completed", b)
    assert rep.outcome == "completed" and validate_report(rep, req) == []


# ---------------------------------------------------------------------------
# 모르는 필드 · 잘못된 입력 — 기존 검증 유지 + 종류 기준 정합성
# ---------------------------------------------------------------------------
def _bad(mut) -> dict:
    b = monograph_bundle()
    mut(b)
    return _reseal(b)


@pytest.mark.parametrize("mut,needle", [
    (lambda b: b["regulation"]["entries"][0].update(monograph_keyy="M006"), "monograph_keyy"),          # 모르는 행 필드
    (lambda b: b.update(regulation_scopes={"basis": "monograph"}), "regulation_scopes"),             # 모르는 묶음 필드
    (lambda b: b["regulation_scope"].update(basis="class"), "basis"),                                 # 합의 밖 basis
    (lambda b: b["regulation_scope"].update(extra=1), "extra"),                                       # scope 의 모르는 키
    (lambda b: b["regulation_scope"].update(monograph_key=""), "monograph_key"),                      # 빈 열쇠
    (lambda b: b["regulation"]["entries"][4].update(monograph_key="M032"), "공급 규칙"),               # otc 행이 다른 종류
    (lambda b: b["regulation"]["entries"][0].update(monograph_key="M020"), "공급 규칙"),               # cosmetic 행이 같은 종류
    (lambda b: b["regulation"]["entries"][0].update(monograph_key=None), "공급 규칙"),                 # cosmetic 행 열쇠 없음
    (lambda b: b["regulation"]["entries"][2].update(monograph_key="M006"), "공급 규칙"),               # common 행에 열쇠
])
def test_invalid_monograph_bundles_are_rejected(mut, needle):
    with pytest.raises(BundleError, match=needle):
        check_bundle(_bad(mut), target_country="US")


def test_classic_bundle_with_row_key_is_rejected():
    b = ex.bundle()
    b["regulation"]["entries"][0]["monograph_key"] = "M006"
    with pytest.raises(BundleError, match="regulation_scope 없는"):
        check_bundle(_reseal(b), target_country="US")


def test_tampered_monograph_bundle_fails_hash():
    b = monograph_bundle()
    b["regulation"]["entries"][0]["monograph_key"] = "M016"  # 공급 규칙은 맞지만(다른 종류 cosmetic) 지문을 다시 계산하지 않음
    with pytest.raises(BundleError, match="지문 불일치"):
        check_bundle(b, target_country="US")


@pytest.mark.parametrize("cls", ["cosmetic", "unknown"])
def test_monograph_bundle_with_non_otc_class_is_bundle_invalid(reqs, cls):
    _, rep = _run(reqs, "judge.completed", monograph_bundle(), regulatory_class=cls)
    assert rep.outcome == "failed" and rep.failure.kind == "bundle_invalid"
    _, rep = _run(reqs, "text_check.completed_with_flags", monograph_bundle(), regulatory_class=cls)
    assert rep.outcome == "failed" and rep.failure.kind == "bundle_invalid"
    _, rep = _run(reqs, "translation_review.completed", monograph_bundle(), regulatory_class=cls)
    assert rep.outcome == "failed" and rep.failure.kind == "bundle_invalid"


# ---------------------------------------------------------------------------
# 검증기 — 보고의 처리 행 · scope 가 공급 범위와 다르면 거절
# ---------------------------------------------------------------------------
def test_validator_rejects_refiltered_reports(reqs):
    req, rep = _run(reqs, "judge.completed", monograph_bundle())
    d1 = copy.deepcopy(rep.model_dump(mode="json"))
    d1["payload"]["sections"][0]["audit"]["inspection"]["regulatory"]["entries_checked"] = CLASSIC_OTC_IDS  # 분류로 다시 거른 보고
    assert any("entries_checked" in p for p in validate_report(d1, req))
    d2 = copy.deepcopy(rep.model_dump(mode="json"))
    del d2["payload"]["sections"][0]["audit"]["inspection"]["regulatory"]["regulation_scope"]
    assert any("regulation_scope" in p for p in validate_report(d2, req))

    req, rep = _run(reqs, "text_check.completed_with_flags", monograph_bundle())
    d3 = copy.deepcopy(rep.model_dump(mode="json"))
    r = d3["payload"]["blocks"][0]["regulatory"]
    r["checked_ids"] = [i for i in r["checked_ids"] if i in CLASSIC_OTC_IDS]
    r["unchecked_ids"] = [i for i in r["unchecked_ids"] if i in CLASSIC_OTC_IDS]
    assert validate_report(d3, req)

    req, rep = _run(reqs, "translation_review.completed", monograph_bundle())
    d4 = copy.deepcopy(rep.model_dump(mode="json"))
    del d4["payload"]["scope"]["class_basis"]["regulation_scope"]
    assert validate_report(d4, req)
