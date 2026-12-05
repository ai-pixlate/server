"""판매 사이트 저장(3차 · PRD F-CH-12 · PL-18) — 목록 GET /master/sales-sites · 작업 salesSite · 0023 마이그레이션.

실제 BE 라우트 + 격리 PostgreSQL(tests/exec_db) + 메모리 S3 대역. 분석은 큐 발행까지(실행 · 모델 호출 없음).
- 목록 = 활성 + 채널 규칙 행(expression_dictionary dict_type='channel' · site_key = code)이 있는 사이트. 없으면 빈 배열.
- 작업 값 검증은 목록과 같은 기준 — 목록에 없는 code 는 400 VALIDATION_ERROR · loc [body, salesSite] · 아무것도 안 바뀜.
- POST 생략 · null = 미선택, PATCH 생략 = 유지 · null = 해제. specType · channelSpecId 와 맞추지 않는다.
- N2 중단(JOB-07) 뒤 N1 으로 돌아온 응답 · 조회에 그대로 남는다.

  $env:PIXLATE_TEST_DATABASE_URL = "postgresql+psycopg://<user>:<pw>@localhost:<port>/postgres"   # 격리 postgres:16
"""
from __future__ import annotations

import io
import uuid

import pytest
from alembic import command
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import create_engine, text

from app import ai_adapters, execution, s3
from app.storage import MemoryStore, set_store
from tests.exec_db import alembic_config, bound_app_db, fresh_database, requires_db
from tests.exec_fakes import FakeAnalyzer, QueueDispatcher

pytestmark = requires_db


@pytest.fixture(scope="module")
def dburl():
    with fresh_database() as u:
        with bound_app_db(u):
            yield u


@pytest.fixture
def env(dburl, monkeypatch):
    store = MemoryStore()
    set_store(store)
    monkeypatch.setattr(s3, "_s3", None)
    monkeypatch.setattr(s3, "upload_fileobj", lambda f, key, content_type=None: store.put(key, f.read()) or key)
    monkeypatch.setattr(s3, "presigned_get", lambda key, ttl=300: f"https://presigned.test/{key}" if key else None)
    monkeypatch.setattr(s3, "delete_object", lambda key: None)
    q = QueueDispatcher()
    execution.set_dispatcher(q)
    ai_adapters.reset_adapters()
    ai_adapters.set_adapters(analyzer=FakeAnalyzer())
    _q("DELETE FROM expression_dictionary WHERE dict_type = 'channel' AND external_id LIKE 'CH-T%'")
    _q("UPDATE sales_site SET is_active = true WHERE code = 'amazon'")
    yield {"store": store, "q": q}
    execution.set_dispatcher(None)
    set_store(None)
    ai_adapters.reset_adapters()


def _q(sql, **p):
    from app import db as app_db

    with app_db.engine.begin() as c:
        res = c.execute(text(sql), p)
        return [dict(r) for r in res.mappings().all()] if res.returns_rows else None


def _channel_row(site_key="amazon", ext="CH-T1"):
    _q("INSERT INTO expression_dictionary (external_id, target_country, regulatory_class, dict_type, verdict_status, site_key) "
       "VALUES (:e, 'US', 'common', 'channel', 'policy', :s)", e=ext, s=site_key)


def _seller():
    from app.main import app

    c = TestClient(app)
    email = f"site-{uuid.uuid4().hex[:8]}@example.com"
    r = c.post("/v1/auth/login", json={"email": email, "password": "x"})
    c.headers["Authorization"] = f"Bearer {r.json()['accessToken']}"
    b = c.post("/v1/brands", json={"nameKo": "구달", "nameEn": "goodal"})
    assert b.status_code in (200, 201), b.text
    return c, b.json()["id"]


def _leaf():
    return _q("INSERT INTO category_master (name, is_leaf) VALUES (:n, true) RETURNING id", n=f"leaf {uuid.uuid4().hex[:8]}")[0]["id"]


def _png():
    buf = io.BytesIO()
    Image.new("RGB", (60, 80), (240, 240, 240)).save(buf, format="PNG")
    return buf.getvalue()


def _job_row(jid):
    return _q("SELECT sales_site, product_name, spec_type FROM job WHERE id = :j", j=jid)[0]


def _bad(r):
    assert r.status_code == 400, r.text
    err = r.json()["error"]
    assert err["code"] == "VALIDATION_ERROR"
    assert [f["loc"] for f in err["details"]["fields"]] == [["body", "salesSite"]]
    assert "reason" not in err["details"]


# ── 목록 ─────────────────────────────────────────────────────────────
def test_list_needs_active_site_with_channel_rows(env):
    c, _ = _seller()
    assert c.get("/v1/master/sales-sites").json() == []  # 채널 규칙 행 없음 → 빈 배열
    _channel_row("other_site", "CH-T9")  # 다른 사이트 키의 행은 아마존을 보이게 하지 않는다
    assert c.get("/v1/master/sales-sites").json() == []
    _channel_row()
    assert c.get("/v1/master/sales-sites").json() == [{"code": "amazon", "name": "Amazon"}]
    _q("UPDATE sales_site SET is_active = false WHERE code = 'amazon'")
    assert c.get("/v1/master/sales-sites").json() == []


def test_list_requires_login_per_contract(env):
    """정본 masterSalesSites: 로그인 없으면 401(공용 Error · UNAUTHORIZED). 로그인하면 200."""
    from app.main import app

    r = TestClient(app).get("/v1/master/sales-sites")
    assert r.status_code == 401 and r.json()["error"]["code"] == "UNAUTHORIZED"
    c, _ = _seller()
    assert c.get("/v1/master/sales-sites").status_code == 200


# ── 생성 ─────────────────────────────────────────────────────────────
def test_create_omitted_or_null_is_unselected(env):
    c, brand = _seller()
    for body in ({"brandId": brand}, {"brandId": brand, "salesSite": None}):
        r = c.post("/v1/jobs", json=body)
        assert r.status_code == 201, r.text
        assert "salesSite" in r.json() and r.json()["salesSite"] is None


def test_create_with_selectable_site_any_spec(env):
    _channel_row()
    c, brand = _seller()
    r = c.post("/v1/jobs", json={"brandId": brand, "salesSite": "amazon", "specType": "original"})  # 원본 규격 + 아마존 허용
    assert r.status_code == 201, r.text
    jid = r.json()["id"]
    assert r.json()["salesSite"] == "amazon" and r.json()["specType"] == "original"
    assert c.get(f"/v1/jobs/{jid}").json()["salesSite"] == "amazon" and _job_row(jid)["sales_site"] == "amazon"


@pytest.mark.parametrize("case", ["unknown", "no_channel_rows", "inactive", "spec_code", "case"])
def test_create_rejects_unselectable_site_and_creates_nothing(env, case):
    if case != "no_channel_rows":
        _channel_row()
    if case == "inactive":
        _q("UPDATE sales_site SET is_active = false WHERE code = 'amazon'")
    code = {"unknown": "coupang", "spec_code": "amazon_us_aplus", "case": "Amazon"}.get(case, "amazon")
    c, brand = _seller()
    before = _q("SELECT count(*) AS n FROM job")[0]["n"]
    _bad(c.post("/v1/jobs", json={"brandId": brand, "salesSite": code}))
    assert _q("SELECT count(*) AS n FROM job")[0]["n"] == before


def test_create_brand_404_before_site_400(env):
    c, _ = _seller()
    r = c.post("/v1/jobs", json={"brandId": 987654321, "salesSite": "nope"})
    assert r.status_code == 404


def test_create_non_string_site_current_common_handling(env):
    """형식 오류(문자열 아님) — 이 필드 계약(목록에 없는 code = 400)과 별개인 **공통 본문 검증의 현행 응답**을 그대로 단언한다:
    POST 는 FastAPI 공통 처리기 422 VALIDATION_ERROR · loc [body, salesSite](정본 POST /jobs 응답 목록에는 422 가 없다 —
    공통 사안으로 A 인계 · 결정 전까지 현행 고정). 작업은 만들어지지 않는다."""
    c, brand = _seller()
    before = _q("SELECT count(*) AS n FROM job")[0]["n"]
    r = c.post("/v1/jobs", json={"brandId": brand, "salesSite": 1})
    assert r.status_code == 422, r.text
    err = r.json()["error"]
    assert err["code"] == "VALIDATION_ERROR" and [f["loc"] for f in err["details"]["fields"]] == [["body", "salesSite"]]
    assert _q("SELECT count(*) AS n FROM job")[0]["n"] == before


def test_patch_non_string_site_current_common_handling(env):
    """PATCH 형식 오류의 현행 응답(라우트 안 공통 검증): 400 VALIDATION_ERROR · loc [salesSite](body 접두어 없음 — POST 와 다른 점도
    공통 사안으로 A 인계). 아무것도 바뀌지 않는다."""
    _channel_row()
    c, brand = _seller()
    jid = c.post("/v1/jobs", json={"brandId": brand, "salesSite": "amazon"}).json()["id"]
    r = c.patch(f"/v1/jobs/{jid}", json={"salesSite": 1, "productName": "후"})
    assert r.status_code == 400, r.text
    err = r.json()["error"]
    assert err["code"] == "VALIDATION_ERROR" and [f["loc"] for f in err["details"]["fields"]] == [["salesSite"]]
    assert (_job_row(jid)["sales_site"], _job_row(jid)["product_name"]) == ("amazon", None)


# ── 수정 ─────────────────────────────────────────────────────────────
def test_patch_set_keep_and_clear(env):
    _channel_row()
    c, brand = _seller()
    jid = c.post("/v1/jobs", json={"brandId": brand}).json()["id"]
    r = c.patch(f"/v1/jobs/{jid}", json={"salesSite": "amazon"})
    assert r.status_code == 200 and r.json()["salesSite"] == "amazon"
    r = c.patch(f"/v1/jobs/{jid}", json={"productName": "크림"})  # 생략 = 유지
    assert r.status_code == 200 and r.json()["salesSite"] == "amazon"
    r = c.patch(f"/v1/jobs/{jid}", json={"salesSite": None})  # null = 해제(미선택과 같은 값)
    assert r.status_code == 200 and r.json()["salesSite"] is None and _job_row(jid)["sales_site"] is None


def test_patch_rejection_changes_nothing(env):
    _channel_row()
    c, brand = _seller()
    jid = c.post("/v1/jobs", json={"brandId": brand, "salesSite": "amazon", "productName": "전"}).json()["id"]
    _bad(c.patch(f"/v1/jobs/{jid}", json={"salesSite": "coupang", "productName": "후", "specType": "site", "keywords": ["a"]}))
    row = _job_row(jid)
    assert (row["sales_site"], row["product_name"], row["spec_type"]) == ("amazon", "전", "original")
    assert _q("SELECT count(*) AS n FROM job_keyword WHERE job_id = :j", j=jid)[0]["n"] == 0


def test_patch_stored_site_not_rechecked_when_omitted(env):
    """저장 뒤 목록에서 빠져도(비활성) 생략한 PATCH 는 다시 확인하지 않는다 — 값을 보낼 때만 확인."""
    _channel_row()
    c, brand = _seller()
    jid = c.post("/v1/jobs", json={"brandId": brand, "salesSite": "amazon"}).json()["id"]
    _q("UPDATE sales_site SET is_active = false WHERE code = 'amazon'")
    r = c.patch(f"/v1/jobs/{jid}", json={"productName": "크림"})
    assert r.status_code == 200 and r.json()["salesSite"] == "amazon"
    _bad(c.patch(f"/v1/jobs/{jid}", json={"salesSite": "amazon"}))  # 다시 보내면 지금 기준으로 확인


def test_patch_order_404_then_409_then_site_400(env):
    c, brand = _seller()
    other, _ = _seller()
    jid = c.post("/v1/jobs", json={"brandId": brand}).json()["id"]
    assert other.patch(f"/v1/jobs/{jid}", json={"salesSite": "nope"}).status_code == 404
    _q("UPDATE job SET status = 'processing', current_step = 'N2' WHERE id = :j", j=jid)
    r = c.patch(f"/v1/jobs/{jid}", json={"salesSite": "nope"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "INVALID_STATE"


# ── N2 중단 → N1 복원 ────────────────────────────────────────────────
def test_abort_from_n2_keeps_sales_site(env):
    _channel_row()
    c, brand = _seller()
    jid = c.post("/v1/jobs", json={"brandId": brand}).json()["id"]
    up = c.post(f"/v1/jobs/{jid}/source-images", files=[("files", ("a.png", _png(), "image/png"))])
    assert up.status_code == 200, up.text
    n1 = {"productName": "수분 크림", "targetCountry": "US", "targetLanguage": "en", "regulatoryClass": "cosmetic",
          "specType": "original", "imageType": "multi_section", "categoryId": _leaf(), "salesSite": "amazon"}
    assert c.patch(f"/v1/jobs/{jid}", json=n1).status_code == 200
    assert c.post(f"/v1/jobs/{jid}/analyze").status_code == 202
    r = c.post(f"/v1/jobs/{jid}/abort")
    assert r.status_code == 200, r.text
    assert r.json()["returnTo"] == "N1" and r.json()["job"]["salesSite"] == "amazon"
    assert c.get(f"/v1/jobs/{jid}").json()["salesSite"] == "amazon"


# ── 0023 마이그레이션 ────────────────────────────────────────────────
def test_migration_0023_up_down_up():
    cfg = alembic_config()
    with fresh_database() as url:
        eng = create_engine(url)
        try:
            with eng.begin() as c:
                assert c.execute(text("SELECT version_num FROM alembic_version")).scalar() == "0026"  # head(0024 · 0025 · 0026 = 0023 위)
                assert c.execute(text("SELECT code, name, is_active FROM sales_site")).all() == [("amazon", "Amazon", True)]
                seller = c.execute(text("INSERT INTO seller (cognito_sub, email) VALUES ('local:m@x.test', 'm@x.test') RETURNING id")).scalar()
                brand = c.execute(text("INSERT INTO brand (seller_id, name_ko, name_en) VALUES (:s, '가', 'ga') RETURNING id"), {"s": seller}).scalar()
                job = c.execute(text("INSERT INTO job (seller_id, brand_id, sales_site) VALUES (:s, :b, 'amazon') RETURNING id"),
                                {"s": seller, "b": brand}).scalar()
                with pytest.raises(Exception):  # FK — 목록 표에 없는 code 는 DB 도 받지 않는다
                    with c.begin_nested():
                        c.execute(text("UPDATE job SET sales_site = 'nope' WHERE id = :j"), {"j": job})
            eng.dispose()
            with pytest.raises(Exception, match="0023 downgrade"):  # 고른 작업이 있으면 지우지 않는다
                command.downgrade(cfg, "0022")
            eng = create_engine(url)
            with eng.begin() as c:
                assert c.execute(text("SELECT sales_site FROM job WHERE id = :j"), {"j": job}).scalar() == "amazon"
                c.execute(text("UPDATE job SET sales_site = NULL"))
            eng.dispose()
            command.downgrade(cfg, "0022")
            eng = create_engine(url)
            with eng.begin() as c:
                assert c.execute(text("SELECT to_regclass('sales_site')")).scalar() is None
                assert c.execute(text("SELECT count(*) FROM information_schema.columns "
                                      "WHERE table_name = 'job' AND column_name = 'sales_site'")).scalar() == 0
                assert c.execute(text("SELECT count(*) FROM job WHERE id = :j"), {"j": job}).scalar() == 1  # 업무 행은 그대로
            eng.dispose()
            command.upgrade(cfg, "0023")
            eng = create_engine(url)
            with eng.begin() as c:
                assert c.execute(text("SELECT code FROM sales_site")).scalars().all() == ["amazon"]
                assert c.execute(text("SELECT sales_site FROM job WHERE id = :j"), {"j": job}).scalar() is None  # 백필 없음
        finally:
            eng.dispose()


def test_migration_0023_downgrade_waits_for_concurrent_save_and_keeps_it():
    """downgrade 확인 · 삭제 사이 경합: 다른 트랜잭션이 sales_site 를 저장하고 아직 커밋 전이면 downgrade 는 표 잠금에서 기다린다.
    그 저장이 먼저 커밋되면 downgrade 는 그 값을 세어 멈추고(열 · 값 보존), 아무것도 지우지 않는다."""
    import threading
    import time

    cfg = alembic_config()
    with fresh_database() as url:
        eng = create_engine(url)
        try:
            with eng.begin() as c:
                seller = c.execute(text("INSERT INTO seller (cognito_sub, email) VALUES ('local:r@x.test', 'r@x.test') RETURNING id")).scalar()
                brand = c.execute(text("INSERT INTO brand (seller_id, name_ko, name_en) VALUES (:s, '가', 'ga') RETURNING id"), {"s": seller}).scalar()
                job = c.execute(text("INSERT INTO job (seller_id, brand_id) VALUES (:s, :b) RETURNING id"), {"s": seller, "b": brand}).scalar()
            writer = eng.connect()
            tx = writer.begin()
            writer.execute(text("UPDATE job SET sales_site = 'amazon' WHERE id = :j"), {"j": job})  # 저장 중(커밋 전)

            box: dict = {}

            def run():
                try:
                    command.downgrade(cfg, "0022")
                except Exception as e:  # noqa: BLE001 — 결과를 본 스레드에서 단언
                    box["err"] = e

            t = threading.Thread(target=run)
            t.start()
            waited = False
            for _ in range(40):  # downgrade 가 잠금 대기에 들어갔는지 확인(최대 4초 · lock_timeout 5초 안)
                with eng.connect() as m:
                    n = m.execute(text("SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
                                       "AND wait_event_type = 'Lock' AND pid <> pg_backend_pid()")).scalar()
                if n:
                    waited = True
                    break
                time.sleep(0.1)
            tx.commit()  # 동시 저장이 먼저 커밋
            writer.close()
            t.join(30)
            assert waited, "downgrade 가 표 잠금에서 기다리지 않았다"
            assert not t.is_alive()
            assert "0023 downgrade" in str(box.get("err")), box
            with eng.begin() as c:
                # 한 번의 downgrade 가 한 트랜잭션 — 0026 · 0025 · 0024 단계도 함께 되돌아가 head(0026) 그대로
                assert c.execute(text("SELECT version_num FROM alembic_version")).scalar() == "0026"
                assert c.execute(text("SELECT sales_site FROM job WHERE id = :j"), {"j": job}).scalar() == "amazon"
                assert c.execute(text("SELECT to_regclass('sales_site')")).scalar() is not None
        finally:
            eng.dispose()
