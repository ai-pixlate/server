"""작업 OTC 종류 연결(PM 11-30 · 0024) — 목록 GET /master/otc-monographs · 작업 otcMonograph · 최초 분석 조건 · 분석 고정 입력 · 묶음.

실제 BE 라우트 + 격리 PostgreSQL(tests/exec_db) + 메모리 저장소 + 분석 · 판정 대역(실제 AI · 모델 호출 없음).
- 선택지 = master_otc_monograph(0020)의 그 국가 행. 작업 값 검증은 목록과 같은 기준 + 요청 적용 뒤 분류가 otc · combination.
  틀리면 400 VALIDATION_ERROR · loc [body, otcMonograph] · 아무것도 안 바뀜.
- POST 생략 · null = 미선택, PATCH 생략 = 유지(분류가 OTC · 복합 밖으로 바뀌거나 국가가 바뀌면 서버가 지움) · null = 비움.
- 「신규 작업」 표시(otc_monograph_required)는 종류 필수 스위치가 켜진 서버가 만든 작업만 true. 최초 분석(N1)은 표시가 있는
  OTC · 복합 작업에만 종류를 필수로 본다(카테고리 · 채널 다음). N2 [다시 시도]는 보지 않는다.
- 종류가 있는 작업만 실행 scope · manifest 에 고정하고 워커가 build_bundle 에 넘긴다. 종류 없는 작업은 이전과 같다.
필드 이름 · 형 · 오류 형식 · 필수 대상(기존 작업 제외) · 국가 변경 해제는 FE 12-03 동의, 선택지 없는 국가 제외 · 국가와 종류 동시 변경은
사용자 12-03 확정 — 이 시험은 그 계약을 고정한다. 목록 API 는 FE 가 쓰지 않는다(12-03 FE 동의 · 서버 내부 기준과 같은 출처).

  $env:PIXLATE_TEST_DATABASE_URL = "postgresql+psycopg://<user>:<pw>@localhost:<port>/postgres"   # 격리 postgres:16
"""
from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app import ai_adapters, dictionary_bundle, execution
from app.manifest import canonical_json, sha256_bytes
from app.storage import MemoryStore, set_store
from tests.exec_db import bound_app_db, fresh_database, requires_db, seed_job
from tests.exec_fakes import FakeAnalyzer, FakeJudge, QueueDispatcher, sample_source_png, seed_dictionary

pytestmark = requires_db

REQUIRED_ENV = "PIXLATE_OTC_MONOGRAPH_REQUIRED"


@pytest.fixture(scope="module")
def dburl():
    with fresh_database() as u:
        with bound_app_db(u):
            yield u


@pytest.fixture
def env(dburl, monkeypatch):
    monkeypatch.delenv(REQUIRED_ENV, raising=False)
    monkeypatch.delenv("PIXLATE_CHANNEL_SUPPLY", raising=False)
    store = MemoryStore()
    set_store(store)
    q = QueueDispatcher()
    execution.set_dispatcher(q)
    ai_adapters.reset_adapters()
    ai_adapters.set_adapters(analyzer=FakeAnalyzer(), judge=FakeJudge())
    _q("DELETE FROM expression_dictionary_evidence")
    _q("DELETE FROM expression_dictionary")
    yield {"store": store, "q": q, "monkeypatch": monkeypatch}
    execution.set_dispatcher(None)
    set_store(None)
    ai_adapters.reset_adapters()


def _q(sql, **p):
    from app import db as app_db

    with app_db.engine.begin() as c:
        res = c.execute(text(sql), p)
        return [dict(r) for r in res.mappings().all()] if res.returns_rows else None


def _seller():
    from app.main import app

    c = TestClient(app)
    email = f"otc-{uuid.uuid4().hex[:8]}@example.com"
    r = c.post("/v1/auth/login", json={"email": email, "password": "x"})
    c.headers["Authorization"] = f"Bearer {r.json()['accessToken']}"
    b = c.post("/v1/brands", json={"nameKo": "구달", "nameEn": "goodal"})
    assert b.status_code in (200, 201), b.text
    return c, b.json()["id"]


def _other_country():
    """선택지(US)가 아닌 마스터 국가 하나 — 국가 변경 시험용(시험 DB 의 국가 마스터에는 US 만 있어 시험 국가 하나를 넣는다)."""
    _q("INSERT INTO master_country (code, name) VALUES ('JP', '시험 국가') ON CONFLICT (code) DO NOTHING")
    return _q("SELECT code FROM master_country WHERE code <> 'US' ORDER BY code LIMIT 1")[0]["code"]


def _row(jid):
    return _q("SELECT otc_monograph_key, otc_monograph_required, regulatory_class, target_country, product_name FROM job "
              "WHERE id = :j", j=jid)[0]


def _bad(r):
    assert r.status_code == 400, r.text
    err = r.json()["error"]
    assert err["code"] == "VALIDATION_ERROR"
    assert [f["loc"] for f in err["details"]["fields"]] == [["body", "otcMonograph"]]
    assert "reason" not in err["details"]


def _otc_job(c, brand, **extra):
    body = {"brandId": brand, "targetCountry": "US", "regulatoryClass": "otc", **extra}
    r = c.post("/v1/jobs", json=body)
    assert r.status_code == 201, r.text
    return r.json()["id"]


# ── 목록 ─────────────────────────────────────────────────────────────
def test_list_per_country_in_display_order(env):
    c, _ = _seller()
    got = c.get("/v1/master/otc-monographs", params={"country": "US"})
    assert got.status_code == 200, got.text
    want = _q("SELECT monograph_key, name_ko, name_en_short, display_order FROM master_otc_monograph "
              "WHERE country_code = 'US' ORDER BY display_order, monograph_key")
    assert got.json() == [{"code": w["monograph_key"], "name": w["name_ko"], "nameEn": w["name_en_short"],
                           "displayOrder": w["display_order"]} for w in want]
    assert {x["code"] for x in got.json()} == {"M020", "M032", "M006", "M016"}
    assert c.get("/v1/master/otc-monographs", params={"country": _other_country()}).json() == []  # 선택지 없는 국가


def test_list_requires_login_and_country(env):
    from app.main import app

    r = TestClient(app).get("/v1/master/otc-monographs", params={"country": "US"})
    assert r.status_code == 401 and r.json()["error"]["code"] == "UNAUTHORIZED"
    c, _ = _seller()
    assert c.get("/v1/master/otc-monographs").status_code in (400, 422)  # country 필수(MST-03 과 같은 공통 처리)


# ── 생성 ─────────────────────────────────────────────────────────────
def test_create_omitted_or_null_is_unselected(env):
    c, brand = _seller()
    for body in ({"brandId": brand}, {"brandId": brand, "otcMonograph": None}):
        r = c.post("/v1/jobs", json=body)
        assert r.status_code == 201, r.text
        assert "otcMonograph" in r.json() and r.json()["otcMonograph"] is None


@pytest.mark.parametrize("cls", ["otc", "combination"])
def test_create_with_selectable_code(env, cls):
    c, brand = _seller()
    r = c.post("/v1/jobs", json={"brandId": brand, "targetCountry": "US", "regulatoryClass": cls, "otcMonograph": "M020"})
    assert r.status_code == 201, r.text
    jid = r.json()["id"]
    assert r.json()["otcMonograph"] == "M020"
    assert c.get(f"/v1/jobs/{jid}").json()["otcMonograph"] == "M020" and _row(jid)["otc_monograph_key"] == "M020"


@pytest.mark.parametrize("case", ["cosmetic", "unknown_class", "no_class", "unknown_code", "other_country", "no_country", "case"])
def test_create_rejects_and_creates_nothing(env, case):
    c, brand = _seller()
    body = {"brandId": brand, "targetCountry": "US", "regulatoryClass": "otc", "otcMonograph": "M020"}
    if case == "cosmetic":
        body["regulatoryClass"] = "cosmetic"
    elif case == "unknown_class":
        body["regulatoryClass"] = "unknown"
    elif case == "no_class":
        del body["regulatoryClass"]
    elif case == "unknown_code":
        body["otcMonograph"] = "M999"
    elif case == "other_country":
        body["targetCountry"] = _other_country()
    elif case == "no_country":  # 생략은 기본값 US 라 명시적 null 로 국가 없음을 만든다
        body["targetCountry"] = None
    elif case == "case":
        body["otcMonograph"] = "m020"
    before = _q("SELECT count(*) AS n FROM job")[0]["n"]
    _bad(c.post("/v1/jobs", json=body))
    assert _q("SELECT count(*) AS n FROM job")[0]["n"] == before


def test_create_marks_new_job_only_when_switch_on(env):
    c, brand = _seller()
    off = _otc_job(c, brand)
    env["monkeypatch"].setenv(REQUIRED_ENV, "1")
    on = _otc_job(c, brand)
    cos = c.post("/v1/jobs", json={"brandId": brand}).json()["id"]  # 분류와 무관하게 표시 — 분석 시작이 분류를 본다
    assert (_row(off)["otc_monograph_required"], _row(on)["otc_monograph_required"], _row(cos)["otc_monograph_required"]) \
        == (False, True, True)
    assert "otcMonographRequired" not in c.get(f"/v1/jobs/{on}").json()  # 응답 필드 아님(내부 표시)


# ── 수정 ─────────────────────────────────────────────────────────────
def test_patch_set_keep_and_clear(env):
    c, brand = _seller()
    jid = _otc_job(c, brand)
    r = c.patch(f"/v1/jobs/{jid}", json={"otcMonograph": "M032"})
    assert r.status_code == 200 and r.json()["otcMonograph"] == "M032"
    r = c.patch(f"/v1/jobs/{jid}", json={"productName": "진통제"})  # 생략 = 유지
    assert r.status_code == 200 and r.json()["otcMonograph"] == "M032"
    r = c.patch(f"/v1/jobs/{jid}", json={"otcMonograph": None})  # null = 비움
    assert r.status_code == 200 and r.json()["otcMonograph"] is None and _row(jid)["otc_monograph_key"] is None


def test_patch_otc_to_combination_keeps(env):
    c, brand = _seller()
    jid = _otc_job(c, brand, otcMonograph="M020")
    r = c.patch(f"/v1/jobs/{jid}", json={"regulatoryClass": "combination"})
    assert r.status_code == 200 and r.json()["otcMonograph"] == "M020"


@pytest.mark.parametrize("change", [{"regulatoryClass": "cosmetic"}, {"regulatoryClass": "unknown"}, {"regulatoryClass": None},
                                    "country"])
def test_patch_class_or_country_change_clears_omitted_code(env, change):
    c, brand = _seller()
    jid = _otc_job(c, brand, otcMonograph="M020")
    body = {"targetCountry": _other_country()} if change == "country" else change
    r = c.patch(f"/v1/jobs/{jid}", json=body)
    assert r.status_code == 200, r.text
    assert r.json()["otcMonograph"] is None and _row(jid)["otc_monograph_key"] is None


def test_patch_same_country_resend_keeps(env):
    c, brand = _seller()
    jid = _otc_job(c, brand, otcMonograph="M020")
    r = c.patch(f"/v1/jobs/{jid}", json={"targetCountry": "US"})  # 같은 값 = 국가 변경 아님
    assert r.status_code == 200 and r.json()["otcMonograph"] == "M020"


def test_patch_checks_against_resulting_state(env):
    c, brand = _seller()
    jid = c.post("/v1/jobs", json={"brandId": brand, "targetCountry": "US", "regulatoryClass": "cosmetic"}).json()["id"]
    _bad(c.patch(f"/v1/jobs/{jid}", json={"otcMonograph": "M020"}))  # 지금 분류가 화장품
    r = c.patch(f"/v1/jobs/{jid}", json={"regulatoryClass": "otc", "otcMonograph": "M020"})  # 같은 요청에서 OTC 로 바꾸면 받는다
    assert r.status_code == 200 and r.json()["otcMonograph"] == "M020"
    # 같은 요청에서 화장품으로 바꾸며 값을 보내면 거절 · 아무것도 안 바뀜
    _bad(c.patch(f"/v1/jobs/{jid}", json={"regulatoryClass": "cosmetic", "otcMonograph": "M020", "productName": "후"}))
    row = _row(jid)
    assert (row["regulatory_class"], row["otc_monograph_key"], row["product_name"]) == ("otc", "M020", None)
    # 국가를 바꾸며 값을 보내면 새 국가 선택지로 확인한다(US 밖 = 선택지 없음)
    _bad(c.patch(f"/v1/jobs/{jid}", json={"targetCountry": _other_country(), "otcMonograph": "M020"}))
    assert (_row(jid)["target_country"], _row(jid)["otc_monograph_key"]) == ("US", "M020")  # 요청 전체 미반영(사용자 12-03 ③)


def test_patch_rejection_changes_nothing(env):
    c, brand = _seller()
    jid = _otc_job(c, brand, otcMonograph="M020", productName="전")
    _bad(c.patch(f"/v1/jobs/{jid}", json={"otcMonograph": "M999", "productName": "후", "keywords": ["a"]}))
    row = _row(jid)
    assert (row["otc_monograph_key"], row["product_name"]) == ("M020", "전")
    assert _q("SELECT count(*) AS n FROM job_keyword WHERE job_id = :j", j=jid)[0]["n"] == 0


def test_patch_order_404_then_409_then_400(env):
    c, brand = _seller()
    other, _ = _seller()
    jid = _otc_job(c, brand)
    assert other.patch(f"/v1/jobs/{jid}", json={"otcMonograph": "nope"}).status_code == 404
    _q("UPDATE job SET status = 'processing', current_step = 'N2' WHERE id = :j", j=jid)
    r = c.patch(f"/v1/jobs/{jid}", json={"otcMonograph": "nope"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "INVALID_STATE"


# ── 최초 분석 조건 · 고정 입력 ────────────────────────────────────────────
OTC_ROWS = {"RG-950": "M020", "RG-951": "M032"}  # 합성 otc 규제 행(종류별) — seed_dictionary 의 cosmetic 2행(M006)과 함께 쓴다


def _seed_otc(conn):
    for ext, key in OTC_ROWS.items():
        did = conn.execute(
            text(
                "INSERT INTO expression_dictionary (external_id, source_expression, variant_ko, forbidden_en, target_country, "
                "regulatory_class, dict_type, verdict_status, source_verdict_status, reason, confirmed_date, monograph_key) "
                "VALUES (:e, :s, CAST(:v AS jsonb), CAST(:f AS jsonb), 'US', 'otc', 'regulatory', 'regulated', 'regulated', "
                "'합성 OTC 사유', DATE '2026-09-30', :k) RETURNING id"
            ),
            {"e": ext, "s": f"합성 OTC {ext}", "v": f'["합성OTC패턴{ext}"]', "f": '["synthetic otc"]', "k": key},
        ).scalar_one()
        conn.execute(
            text("INSERT INTO expression_dictionary_evidence (dictionary_id, external_id, evidence_source_type, evidence_article, "
                 "evidence_url, is_primary) VALUES (:d, :e, 'Warning Letter', '21 CFR 330', 'https://example.org/otc', true)"),
            {"d": did, "e": f"WL-{ext[-3:]}"},
        )


def _ready(env, *, cls="otc", key=None, required=True, category=True):
    """분석 시작 직전 작업(N1 · 원본 1장). 표시 · 열쇠는 DB 에 바로 넣는다(생성 API 경로는 위 시험이 본다)."""
    from app import db as app_db

    with app_db.engine.begin() as c:
        seed_dictionary(c)
        _seed_otc(c)
        ids = seed_job(c, regulatory_class=cls, category=category)
        c.execute(text("UPDATE job SET otc_monograph_key = :k, otc_monograph_required = :r WHERE id = :j"),
                  {"k": key, "r": required, "j": ids["job"]})
        data = sample_source_png()
        k = f"source/{ids['job']}/src0.png"
        env["store"].put(k, data)
        c.execute(text("INSERT INTO source_image (job_id, upload_order, file_url, width, height, sha256) "
                       "VALUES (:j, 1, :k, 600, 1000, :h)"), {"j": ids["job"], "k": k, "h": sha256_bytes(data)})
    return ids


def _client(ids):
    from app.main import app

    c = TestClient(app)
    r = c.post("/v1/auth/login", json={"email": ids["email"], "password": "x"})
    c.headers["Authorization"] = f"Bearer {r.json()['accessToken']}"
    return c


def _pinned(jid):
    run = _q("SELECT run_scope FROM job_async_task WHERE job_id = :j AND parent_task_id IS NULL AND run_kind = 'analysis'", j=jid)
    man = _q("SELECT input_manifest FROM job_async_task WHERE job_id = :j AND stage = 'analyze'", j=jid)
    return run[-1]["run_scope"], man[-1]["input_manifest"]


def _runs(jid):
    return _q("SELECT count(*) AS n FROM job_async_task WHERE job_id = :j", j=jid)[0]["n"]


@pytest.mark.parametrize("cls", ["otc", "combination"])
def test_gate_required_job_without_code_is_rejected(env, cls):
    ids = _ready(env, cls=cls)
    c = _client(ids)
    r = c.post(f"/v1/jobs/{ids['job']}/analyze")
    _bad(r)
    assert _runs(ids["job"]) == 0 and c.get(f"/v1/jobs/{ids['job']}").json()["currentStep"] == "N1"
    assert c.patch(f"/v1/jobs/{ids['job']}", json={"otcMonograph": "M020"}).status_code == 200
    assert c.post(f"/v1/jobs/{ids['job']}/analyze").status_code == 202
    scope, man = _pinned(ids["job"])
    assert scope["otc_monograph_key"] == man["otc_monograph_key"] == "M020"


@pytest.mark.parametrize("cls,required", [("cosmetic", True), ("unknown", True), ("otc", False), ("combination", False)])
def test_gate_not_applied_keeps_current_behavior(env, cls, required):
    """표시 없는 작업(기존 작업 · 스위치 꺼진 서버가 만든 작업)과 OTC · 복합 밖 분류는 종류 없이 시작하고 고정 입력이 이전과 같다."""
    ids = _ready(env, cls=cls, required=required)
    c = _client(ids)
    assert c.post(f"/v1/jobs/{ids['job']}/analyze").status_code == 202
    scope, man = _pinned(ids["job"])
    assert "otc_monograph_key" not in scope and "otc_monograph_key" not in man
    assert set(man) == {"stage", "job_id", "sources", "target_country", "regulatory_class", "analyzer"}
    assert set(scope) == {"source_image_ids", "target_country", "regulatory_class"}


@pytest.mark.parametrize("cls", ["otc", "combination"])
def test_gate_skipped_for_country_without_choices(env, cls):
    """선택지가 없는 국가(사용자 12-03)는 「신규 작업」 표시가 있어도 종류 필수 확인을 하지 않고 종류 없이 지금처럼 시작한다."""
    ids = _ready(env, cls=cls)
    country = _other_country()
    _q("UPDATE job SET target_country = :c WHERE id = :j", c=country, j=ids["job"])
    c = _client(ids)
    assert c.get("/v1/master/otc-monographs", params={"country": country}).json() == []
    assert c.post(f"/v1/jobs/{ids['job']}/analyze").status_code == 202
    scope, man = _pinned(ids["job"])
    assert "otc_monograph_key" not in scope and "otc_monograph_key" not in man
    assert man["target_country"] == country and man["regulatory_class"] == cls


def test_gate_order_category_before_otc(env):
    ids = _ready(env, category=False)
    r = _client(ids).post(f"/v1/jobs/{ids['job']}/analyze")
    assert r.status_code == 400 and [f["loc"] for f in r.json()["error"]["details"]["fields"]] == [["body", "categoryId"]]


def test_gate_order_channel_before_otc(env):
    ids = _ready(env)
    _q("UPDATE job SET spec_type = 'site', channel_spec_id = NULL WHERE id = :j", j=ids["job"])
    r = _client(ids).post(f"/v1/jobs/{ids['job']}/analyze")
    assert r.status_code == 400 and [f["loc"] for f in r.json()["error"]["details"]["fields"]] == [["body", "channelSpecId"]]


def test_gate_not_applied_to_n2_retry(env):
    """N2 실패 [다시 시도]는 카테고리 · 채널과 같이 종류를 보지 않는다(재시도 호환)."""
    ids = _ready(env)
    _q("UPDATE job SET current_step = 'N2', status = 'failed' WHERE id = :j", j=ids["job"])
    assert _client(ids).post(f"/v1/jobs/{ids['job']}/analyze").status_code == 202
    scope, man = _pinned(ids["job"])
    assert "otc_monograph_key" not in scope and "otc_monograph_key" not in man


# ── 워커 묶음 · 실행 기록 ──────────────────────────────────────────────
def _run_to_n3(env, ids):
    c = _client(ids)
    assert c.post(f"/v1/jobs/{ids['job']}/analyze").status_code == 202
    env["q"].drain()
    assert c.get(f"/v1/jobs/{ids['job']}").json()["currentStep"] == "N3"
    return c


def _analyze_handoff(jid):
    return _q("SELECT h.payload, h.verify_result FROM task_handoff h JOIN job_async_task a ON a.id = h.task_id "
              "WHERE a.job_id = :j AND a.stage = 'analyze' AND h.state = 'adopted'", j=jid)[0]


def _audit_inputs(jid):
    rows = _q("SELECT l.detail FROM audit_log l JOIN section s ON s.id = l.target_id "
              "WHERE l.action_type = 'analysis_result_adopted' AND s.job_id = :j", j=jid)
    assert rows
    return [r["detail"]["inputs"] for r in rows]


def test_worker_builds_monograph_bundle_and_records_it(env):
    ids = _ready(env, key="M020")
    _run_to_n3(env, ids)
    h = _analyze_handoff(ids["job"])
    b = h["payload"]["bundle"]
    assert (b["selection_basis"], b["otc_monograph_key"]) == ("monograph", "M020")
    # 공급 규칙: cosmetic 중 열쇠 ≠ M020(RG-901 · 902 — M006) + otc 중 열쇠 = M020(RG-950). M032 행(RG-951)은 빠진다
    assert [e["external_id"] for e in b["regulatory"]["entries"]] == ["RG-901", "RG-902", "RG-950"]
    assert canonical_json(b) == canonical_json(dictionary_bundle.build_bundle("US", "otc", otc_monograph_key="M020"))
    assert (h["verify_result"]["selection_basis"], h["verify_result"]["otc_monograph_key"]) == ("monograph", "M020")
    for inp in _audit_inputs(ids["job"]):
        assert (inp["selection_basis"], inp["otc_monograph_key"]) == ("monograph", "M020")
        assert inp["bundle_sha256"] == b["sha256"]


def test_worker_without_code_bundle_unchanged(env):
    """종류 없는 작업: 묶음 바이트 · 지문이 종류 인자 없는 build_bundle 과 같고, 채택 · 감사 기록에 종류 키가 없다."""
    ids = _ready(env, required=False)
    _run_to_n3(env, ids)
    h = _analyze_handoff(ids["job"])
    b = h["payload"]["bundle"]
    assert "selection_basis" not in b and "otc_monograph_key" not in b
    assert [e["external_id"] for e in b["regulatory"]["entries"]] == ["RG-950", "RG-951"]  # 분류 기준 그대로(otc 전체)
    assert all("monograph_key" not in e for e in b["regulatory"]["entries"])
    assert canonical_json(b) == canonical_json(dictionary_bundle.build_bundle("US", "otc"))
    assert not {"selection_basis", "otc_monograph_key"} & set(h["verify_result"])
    for inp in _audit_inputs(ids["job"]):
        assert not {"selection_basis", "otc_monograph_key"} & set(inp)
