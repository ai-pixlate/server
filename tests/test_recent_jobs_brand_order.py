"""H0 최근 작업(GET /v1/jobs — API-JOB-01) · 브랜드 정렬(GET /v1/brands) · job.last_changed_at(0022) — 실제 PostgreSQL.

PRD F-ACC-09 · PM 11-27 H-2 · PM 11-30 · 12-02:
- 마지막으로 바뀐 때 = 단계 이동 · 블록 수정. 작업 생성 시각이 첫 값. 같은 단계 안 상태 변경 · 저장(완료) · no-op 저장은 세지 않는다.
- 유효 시각 = COALESCE(last_changed_at, created_at) — 기록 없는 옛 작업은 생성 시각(PM 12-02). 저장값은 일괄 갱신하지 않는다.
- 최근 작업 = 셀러의 모든 브랜드 · 취소 제외 · 유효 시각 최신순 최대 4건 · 같으면 jobId 큰 것 먼저.
- 브랜드 순서 = 그 브랜드 작업(취소 제외)의 유효 시각 최신순 · 작업 없는 브랜드(취소 작업만 있는 브랜드 포함)는 뒤에 등록순.
대역(라벨 · 번역 · 판정 · 인페인트)과 흐름 도우미는 test_job_state_timers 를 그대로 쓴다.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from tests.exec_db import requires_db, seed_job
from tests.test_job_state_timers import _new_job, _q, _state, _to_n5, dburl, env  # noqa: F401

pytestmark = requires_db

OLD ="2026-01-01T00:00:00+00:00"


def _changed(job):
    return _q("SELECT last_changed_at FROM job WHERE id = :j", j=job)[0]["last_changed_at"]


def _set_old(job):
    _q("UPDATE job SET last_changed_at = CAST(:t AS timestamptz) WHERE id = :j", t=OLD, j=job)
    return _changed(job)


def _login(email):
    from app.main import app

    cl = TestClient(app)
    tok = cl.post("/v1/auth/login", json={"email": email, "password": "x"}).json()["accessToken"]
    cl.headers["Authorization"] = f"Bearer {tok}"
    return cl


# ── 갱신 지점 ────────────────────────────────────────────────────────────────────────────────
def test_migration_leaves_existing_rows_null_and_new_rows_start_at_creation():
    """0022 는 기존 행을 채우지 않고(H-3), 새 행은 생성 시각을 첫 값으로 받는다(H-2). 내리면 열이 없어진다.
    0022 바로 앞 revision 은 파일의 down_revision 에서 읽는다(사슬이 바뀌어도 시험은 그대로)."""
    import importlib.util

    from alembic import command
    from sqlalchemy import create_engine

    from tests.exec_db import ROOT, alembic_config, fresh_database

    spec = importlib.util.spec_from_file_location("m0022", ROOT / "migrations" / "versions" / "0022_job_last_changed_at.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    with fresh_database(mod.down_revision) as url:
        eng = create_engine(url, future=True)
        try:
            with eng.begin() as c:
                old = seed_job(c, category=False)
            command.upgrade(alembic_config(), "0022")
            with eng.begin() as c:
                assert c.execute(text("SELECT last_changed_at FROM job WHERE id = :j"), {"j": old["job"]}).scalar() is None
                new = seed_job(c, category=False)
                row = c.execute(text("SELECT last_changed_at, created_at FROM job WHERE id = :j"), {"j": new["job"]}).mappings().one()
                assert row["last_changed_at"] is not None and row["last_changed_at"] == row["created_at"]
            command.downgrade(alembic_config(), mod.down_revision)
            with eng.begin() as c:
                assert c.execute(text("SELECT count(*) FROM information_schema.columns "
                                      "WHERE table_name = 'job' AND column_name = 'last_changed_at'")).scalar() == 0
        finally:
            eng.dispose()


def test_post_jobs_sets_creation_time(env):
    ids = _new_job(env)
    r = ids["c"].post("/v1/jobs", json={"brandId": ids["brand"]})
    assert r.status_code == 201, r.text
    row = _q("SELECT last_changed_at, created_at FROM job WHERE id = :j", j=r.json()["id"])[0]
    assert row["last_changed_at"] is not None and row["last_changed_at"] == row["created_at"]


@pytest.fixture
def up(env, monkeypatch):
    """내보내기 업로드를 메모리 저장소로(실제 S3 차단 — test_first_download_complete 와 같은 대역)."""
    from app import s3

    monkeypatch.setattr(s3, "upload_fileobj", lambda f, key, content_type=None: env["store"].put(key, f.read()) or key)


def test_step_moves_and_block_edits_count_other_changes_do_not(env, up):
    ids = _to_n5(env)
    c, job = ids["c"], ids["job"]
    blk = [b for b in c.get(f"/v1/jobs/{job}/blocks").json() if b.get("trans1")][0]

    # 같은 값 저장(no-op) — 세지 않는다(24시간 자동 취소의 last_activity_at 은 센다)
    old = _set_old(job)
    act_before = _q("SELECT last_activity_at FROM job WHERE id = :j", j=job)[0]["last_activity_at"]
    r = c.patch(f"/v1/jobs/{job}/blocks/{blk['id']}", json={"trans1": blk["trans1"], "revision": blk["revision"]})
    assert r.status_code == 200, r.text
    assert _changed(job) == old
    assert _q("SELECT last_activity_at FROM job WHERE id = :j", j=job)[0]["last_activity_at"] > act_before

    # 번역문이 실제로 바뀐 저장 — 센다
    r = c.patch(f"/v1/jobs/{job}/blocks/{blk['id']}", json={"trans1": blk["trans1"] + " edited", "revision": blk["revision"]})
    assert r.status_code == 200, r.text
    assert _changed(job) > old
    env["q"].drain()  # 섹션 재렌더(서버 처리) — 단계 그대로

    # 실패한 저장(revision 충돌 409) — 세지 않는다
    old = _set_old(job)
    r = c.patch(f"/v1/jobs/{job}/blocks/{blk['id']}", json={"trans1": "stale", "revision": blk["revision"]})
    assert r.status_code == 409
    assert _changed(job) == old

    # 확정 N5 → N6(단계 이동) — 센다
    assert c.post(f"/v1/jobs/{job}/confirm", json={"acknowledgedWarnings": []}).status_code == 200
    assert _state(ids) == ("processing", "N6", "rendering")
    assert _changed(job) > old

    # 렌더 성공 → 저장 대기(같은 단계 안 상태 변경) — 세지 않는다
    old = _set_old(job)
    env["q"].drain()
    assert _state(ids) == ("review", "N6", "awaiting_save")
    assert _changed(job) == old

    # 내보내기 · 저장(완료) — 세지 않는다
    assert c.post(f"/v1/jobs/{job}/export", json={"components": ["content.csv"]}).status_code == 201
    assert c.post(f"/v1/jobs/{job}/save").status_code == 200
    assert _state(ids)[:2] == ("done", "N6")
    assert _changed(job) == old


def test_analysis_step_moves_count(env):
    ids = _new_job(env)
    job = ids["job"]
    old = _set_old(job)
    assert ids["c"].post(f"/v1/jobs/{job}/analyze").status_code == 202  # N1 → N2
    assert _changed(job) > old
    old = _set_old(job)
    env["q"].drain()  # N2 → N3(서버 처리가 끝나 단계가 넘어감) — 단계 이동이므로 센다
    assert _state(ids)[:2] == ("review", "N3")
    assert _changed(job) > old


# ── GET /jobs (H0 최근 작업) ─────────────────────────────────────────────────────────────────────
def _job(c, seller, brand, *, changed, created="2026-10-01T00:00:00Z", status="review", ufs="reviewing", name="상품"):
    """changed=None 은 기록 없는 옛 작업(0022 이전 — last_changed_at NULL). 생성 시각은 시험이 정한다(실행 시각에 흔들리지 않게)."""
    return c.execute(
        text("INSERT INTO job (seller_id, brand_id, product_name, target_country, target_lang, status, user_facing_status, "
             "last_changed_at, created_at) VALUES (:s, :b, :n, 'US', 'en', :st, :u, CAST(:t AS timestamptz), "
             "CAST(:cr AS timestamptz)) RETURNING id"),
        {"s": seller, "b": brand, "n": name, "st": status, "u": ufs, "t": changed, "cr": created},
    ).scalar()


def _brand(c, seller, ko, en):
    return c.execute(text("INSERT INTO brand (seller_id, name_ko, name_en) VALUES (:s, :ko, :en) RETURNING id"),
                     {"s": seller, "ko": ko, "en": en}).scalar()


@pytest.fixture
def world(dburl):
    """셀러 1: 브랜드 A · B · C(작업 없음) · D(기록 없는 옛 작업만 — 생성 11-02) · E(취소 작업만). 셀러 2: 브랜드 X(가장 최근 작업).
    A 의 a_null 도 기록 없는 옛 작업(생성 10-02)."""
    from app import db as app_db

    with app_db.engine.begin() as c:
        one = seed_job(c, name_ko="에이", name_en="Alpha", category=False)
        s1, a = one["seller"], one["brand"]
        c.execute(text("UPDATE job SET last_changed_at = NULL, created_at = CAST('2026-10-02T00:00:00Z' AS timestamptz), "
                       "user_facing_status = 'draft' WHERE id = :j"), {"j": one["job"]})
        b = _brand(c, s1, "비", "Beta")
        cc = _brand(c, s1, "씨", "Gamma")
        d = _brand(c, s1, "디", "Delta")
        e = _brand(c, s1, "이", "Echo")
        j = {
            "a1": _job(c, s1, a, changed="2026-11-01T00:00:00Z", status="done", ufs="done", name="A1"),
            "a2": _job(c, s1, a, changed="2026-11-05T00:00:00Z", status="failed", ufs="failed", name="A2"),
            "b1": _job(c, s1, b, changed="2026-11-03T00:00:00Z", name="B1"),
            "b2": _job(c, s1, b, changed="2026-11-04T00:00:00Z", status="processing", ufs="translating", name="B2"),
            "b_cancel": _job(c, s1, b, changed="2026-11-30T00:00:00Z", status="cancelled", ufs="cancelled", name="BX"),
            "d_old": _job(c, s1, d, changed=None, created="2026-11-02T00:00:00Z", status="draft", ufs="draft", name="D-old"),
            "e_cancel": _job(c, s1, e, changed="2026-11-29T00:00:00Z", status="cancelled", ufs="cancelled", name="EX"),
            "a_null": one["job"],
        }
        two = seed_job(c, name_ko="엑스", name_en="Xray", category=False)
        c.execute(text("UPDATE job SET status = 'cancelled', user_facing_status = 'cancelled' WHERE id = :j"), {"j": two["job"]})
        x1 =_job(c, two["seller"], two["brand"], changed="2026-12-01T00:00:00Z", name="X1")
    return {"c1": _login(one["email"]), "c2": _login(two["email"]), "A": a, "B": b, "C": cc, "D": d, "E": e, "X": two["brand"],
            "jobs": j, "x1": x1, "s1": s1}


def test_recent_jobs_latest_four_without_cancelled(world):
    r = world["c1"].get("/v1/jobs")
    assert r.status_code == 200, r.text
    items = r.json()["items"]
    j = world["jobs"]
    # 유효 시각: a2 11-05 · b2 11-04 · b1 11-03 · d_old 11-02(기록 없음 → 생성 시각) · a1 11-01 · a_null 10-02(생성 시각). 취소 · 다른 셀러 없음 · 4건
    assert [i["jobId"] for i in items] == [j["a2"], j["b2"], j["b1"], j["d_old"]]
    first = items[0]
    assert first == {"jobId": j["a2"], "brandId": world["A"], "brandNameKo": "에이", "brandNameEn": "Alpha", "productName": "A2",
                     "targetCountry": "US", "targetLanguage": "en", "userFacingStatus": "failed",
                     "lastChangedAt": first["lastChangedAt"]}
    assert first["lastChangedAt"].startswith("2026-11-05T00:00:00")
    assert items[3]["lastChangedAt"].startswith("2026-11-02T00:00:00")  # 옛 작업 = 생성 시각(null 아님)
    assert _q("SELECT last_changed_at FROM job WHERE id = :j", j=j["d_old"])[0]["last_changed_at"] is None  # 저장값은 그대로(일괄 갱신 없음)


def test_recent_jobs_old_jobs_use_creation_time_and_ties_by_id(world):
    """기록 없는 옛 작업은 생성 시각으로 기록 있는 작업과 함께 정렬된다. 같은 시각이면 jobId 큰 것 먼저."""
    j = world["jobs"]
    _q("UPDATE job SET status = 'cancelled' WHERE id IN (:a, :b, :c)", a=j["a1"], b=j["b1"], c=j["b2"])
    items = world["c1"].get("/v1/jobs").json()["items"]
    assert [i["jobId"] for i in items] == [j["a2"], j["d_old"], j["a_null"]]
    assert items[1]["lastChangedAt"].startswith("2026-11-02T00:00:00") and items[2]["lastChangedAt"].startswith("2026-10-02T00:00:00")
    assert items[2]["productName"] == "수분 크림" and items[2]["userFacingStatus"] == "draft"
    # 같은 시각: a_null 생성 시각을 d_old 와 같게 → jobId 큰 d_old 먼저(a_null 이 먼저 만들어져 id 가 작다)
    _q("UPDATE job SET created_at = CAST('2026-11-02T00:00:00Z' AS timestamptz) WHERE id = :j", j=j["a_null"])
    assert j["d_old"] > j["a_null"]
    assert [i["jobId"] for i in world["c1"].get("/v1/jobs").json()["items"]][1:] == [j["d_old"], j["a_null"]]


def test_recorded_change_time_wins_over_creation_time(world):
    """기록(last_changed_at)이 있으면 생성 시각보다 그 값을 쓴다 — 큰 값을 고르는 것이 아니다(COALESCE).
    a1 의 생성 시각을 11-20 으로 늦춰도 유효 시각은 기록값 11-01 그대로라 순서 · 날짜가 바뀌지 않는다."""
    j = world["jobs"]
    _q("UPDATE job SET created_at = CAST('2026-11-20T00:00:00Z' AS timestamptz) WHERE id = :j", j=j["a1"])
    _q("UPDATE job SET status = 'cancelled' WHERE id IN (:a, :b)", a=j["b1"], b=j["b2"])
    items = world["c1"].get("/v1/jobs").json()["items"]
    assert [i["jobId"] for i in items] == [j["a2"], j["d_old"], j["a1"], j["a_null"]]
    assert items[2]["lastChangedAt"].startswith("2026-11-01T00:00:00")
    # 브랜드 집계도 같은 유효 시각: A = max(a2 11-05, a1 11-01, a_null 10-02) — a1 생성 시각 11-20 은 쓰지 않는다
    assert world["c1"].get(f"/v1/brands/{world['A']}").json()["lastJobChangedAt"].startswith("2026-11-05T00:00:00")
    _q("UPDATE job SET status = 'cancelled' WHERE id = :j", j=j["a2"])
    assert world["c1"].get(f"/v1/brands/{world['A']}").json()["lastJobChangedAt"].startswith("2026-11-01T00:00:00")


def test_recent_jobs_empty_and_other_seller(world):
    items = world["c2"].get("/v1/jobs").json()["items"]  # 셀러 2 에는 셀러 1 작업이 없다(가장 최근 작업은 셀러 2 것)
    assert [(i["jobId"], i["brandId"], i["brandNameEn"], i["userFacingStatus"]) for i in items] == [
        (world["x1"], world["X"], "Xray", "reviewing")]
    _q("UPDATE job SET status = 'cancelled' WHERE seller_id = (SELECT seller_id FROM brand WHERE id = :b)", b=world["X"])
    assert world["c2"].get("/v1/jobs").json() == {"items": []}


def test_recent_jobs_requires_login(world):
    from app.main import app

    assert TestClient(app).get("/v1/jobs").status_code == 401


# ── GET /brands 순서 ───────────────────────────────────────────────────────────────────────────
def test_brand_order_by_latest_job_change(world):
    r = world["c1"].get("/v1/brands")
    assert r.status_code == 200, r.text
    got = [(b["id"], b["lastJobChangedAt"][:19] if b["lastJobChangedAt"] else None) for b in r.json()]
    assert got == [
        (world["A"], "2026-11-05T00:00:00"),  # A2(실패 작업도 포함)
        (world["B"], "2026-11-04T00:00:00"),  # 취소 작업(11-30)은 세지 않는다
        (world["D"], "2026-11-02T00:00:00"),  # 기록 없는 옛 작업만 → 생성 시각으로 「작업 있는 브랜드」에 들어감
        (world["C"], None),  # 작업 없음 → 뒤, 등록순
        (world["E"], None),  # 취소 작업만 = 작업 없는 브랜드(PM 12-02) → 뒤, 등록순
    ]


def test_brand_same_time_ties_by_registration(world):
    """같은 유효 시각이면 먼저 등록한 브랜드 먼저."""
    j = world["jobs"]
    _q("UPDATE job SET last_changed_at = CAST('2026-11-05T00:00:00Z' AS timestamptz) WHERE id = :j", j=j["b2"])
    ids = [b["id"] for b in world["c1"].get("/v1/brands").json()]
    assert world["A"] < world["B"] and ids[:2] == [world["A"], world["B"]]


def test_brand_detail_create_update_carry_field(world):
    c1 = world["c1"]
    assert c1.get(f"/v1/brands/{world['B']}").json()["lastJobChangedAt"].startswith("2026-11-04T00:00:00")
    r = c1.patch(f"/v1/brands/{world['B']}", json={"overview": "개요"})
    assert r.status_code == 200 and r.json()["lastJobChangedAt"].startswith("2026-11-04T00:00:00")
    r = c1.post("/v1/brands", json={"nameKo": "새", "nameEn": "New"})
    assert r.status_code == 201 and r.json()["lastJobChangedAt"] is None
    assert [b["id"] for b in c1.get("/v1/brands").json()][-1] == r.json()["id"]  # 작업 없는 새 브랜드 = 맨 뒤
