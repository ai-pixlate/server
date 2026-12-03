"""브랜드별 보관함 — GET /v1/library?brandId= · 카드 brandId (API-LIB-01 · FE 동의 11-26 · 1.2.0 PM 순서 ①). 실제 PostgreSQL.

- brandId 생략 = 기존 동작(셀러의 저장 작업 전체 · savedAt 최신순 · 같으면 jobId 큰 것 먼저).
- brandId = 내 브랜드 → 그 브랜드의 저장 작업만. 저장 작업이 없으면 200 [].
- 남의 · 없는 브랜드(0 · 음수 포함) → 404 NOT_FOUND · brand_not_found(존재 은닉). 형식 오류 → 422 VALIDATION_ERROR.
- 카드 brandId = job.brand_id.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from tests.exec_db import bound_app_db, fresh_database, requires_db, seed_job

pytestmark = requires_db


@pytest.fixture(scope="module")
def dburl():
    with fresh_database() as u:
        with bound_app_db(u):
            yield u


def _login(email):
    from app.main import app

    cl = TestClient(app)
    tok = cl.post("/v1/auth/login", json={"email": email, "password": "x"}).json()["accessToken"]
    cl.headers["Authorization"] = f"Bearer {tok}"
    return cl


def _job(c, seller, brand, *, saved, saved_at=None, name="상품"):
    """저장한 작업은 완료(done · N6) — 보관함 카드 조건(셀러 · 저장 · 완료 · 삭제 아님, LIB-02 app.job_access.CARD_SQL)."""
    return c.execute(
        text("INSERT INTO job (seller_id, brand_id, product_name, target_country, target_lang, is_saved, saved_at, status, current_step) "
             "VALUES (:s, :b, :n, 'US', 'en', :sv, CAST(:at AS timestamptz), :st, :cs) RETURNING id"),
        {"s": seller, "b": brand, "n": name, "sv": saved, "at": saved_at,
         "st": "done" if saved else "draft", "cs": "N6" if saved else "N1"},
    ).scalar()


def _brand(c, seller, ko, en):
    return c.execute(text("INSERT INTO brand (seller_id, name_ko, name_en) VALUES (:s, :ko, :en) RETURNING id"),
                     {"s": seller, "ko": ko, "en": en}).scalar()


@pytest.fixture
def world(dburl):
    """셀러 1: 브랜드 A(저장 2 · 미저장 1) · B(저장 1) · C(작업 없음). 셀러 2: 브랜드 X(저장 1)."""
    from app import db as app_db

    with app_db.engine.begin() as c:
        one = seed_job(c, name_ko="에이", name_en="Alpha", category=False)  # 미저장 작업 1개가 A 에 생긴다
        s1, a = one["seller"], one["brand"]
        b = _brand(c, s1, "비", "Beta")
        cc = _brand(c, s1, "씨", "Gamma")
        a1 = _job(c, s1, a, saved=True, saved_at="2026-11-01T00:00:00Z", name="A1")
        a2 = _job(c, s1, a, saved=True, saved_at="2026-11-03T00:00:00Z", name="A2")
        b1 = _job(c, s1, b, saved=True, saved_at="2026-11-02T00:00:00Z", name="B1")
        two = seed_job(c, name_ko="엑스", name_en="Xray", category=False)
        x1 = _job(c, two["seller"], two["brand"], saved=True, saved_at="2026-11-04T00:00:00Z", name="X1")
    return {"c1": _login(one["email"]), "c2": _login(two["email"]), "A": a, "B": b, "C": cc, "X": two["brand"],
            "a1": a1, "a2": a2, "b1": b1, "x1": x1, "unsaved": one["job"]}


def _ids(r):
    assert r.status_code == 200, r.text
    return [card["jobId"] for card in r.json()]


def _not_found(r):
    assert r.status_code == 404, r.text
    e = r.json()["error"]
    assert e["code"] == "NOT_FOUND"
    assert e["details"]["reason"] == "brand_not_found"


def _validation(r):
    assert r.status_code == 422, r.text
    e = r.json()["error"]
    assert e["code"] == "VALIDATION_ERROR"
    assert ["query", "brandId"] in [f["loc"] for f in e["details"]["fields"]]


def test_omitted_keeps_existing_behavior(world):
    r = world["c1"].get("/v1/library")
    assert _ids(r) == [world["a2"], world["b1"], world["a1"]]  # savedAt 최신순 · 미저장 · 남의 작업 없음
    by_job = {card["jobId"]: card for card in r.json()}
    assert by_job[world["a2"]]["brandId"] == world["A"]
    assert by_job[world["b1"]]["brandId"] == world["B"]
    assert by_job[world["a2"]]["brandName"] == "Alpha"  # 영문명 — 기존 의미 유지
    assert set(r.json()[0]) == {"jobId", "brandId", "productName", "brandName", "targetCountry", "targetLanguage",
                                "specType", "thumbnailUrl", "savedAt"}


def test_filter_by_own_brand(world):
    ra = world["c1"].get("/v1/library", params={"brandId": world["A"]})
    assert _ids(ra) == [world["a2"], world["a1"]]
    assert {card["brandId"] for card in ra.json()} == {world["A"]}
    rb = world["c1"].get("/v1/library", params={"brandId": world["B"]})
    assert _ids(rb) == [world["b1"]]


def test_own_brand_without_saved_jobs_is_empty(world):
    assert _ids(world["c1"].get("/v1/library", params={"brandId": world["C"]})) == []


def test_other_sellers_brand_is_hidden(world):
    _not_found(world["c1"].get("/v1/library", params={"brandId": world["X"]}))
    _not_found(world["c2"].get("/v1/library", params={"brandId": world["A"]}))
    assert _ids(world["c2"].get("/v1/library", params={"brandId": world["X"]})) == [world["x1"]]


@pytest.mark.parametrize("value", ["0", "-1", "999999999"])
def test_missing_brand_ids_are_not_found(world, value):
    _not_found(world["c1"].get(f"/v1/library?brandId={value}"))


@pytest.mark.parametrize("query", ["brandId=abc", "brandId=", "brandId=1.5"])
def test_malformed_brand_id_is_validation_error(world, query):
    _validation(world["c1"].get(f"/v1/library?{query}"))


def test_repeated_brand_id_uses_last_value(world):
    """같은 키 여러 번은 계약 밖(FE 는 정수로 한 번 전송). 프레임워크 동작을 기록해 둔다 — 마지막 값을 쓴다."""
    r = world["c1"].get(f"/v1/library?brandId={world['A']}&brandId={world['B']}")
    assert _ids(r) == [world["b1"]]
