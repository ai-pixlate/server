"""A+ 채널 계약(README 7.9 ① · openapi JobCreate/JobPatch.channelSpecId · analyzeStart · masterUploadGuide) + 0021 시드(0020 위).

- 작업 생성 · 수정: 보낸 channelSpecId 는 있음 · 활성 · specType 일치여야 한다 — 아니면 400 VALIDATION_ERROR
  (details.fields loc body.channelSpecId · 새 code · reason 없음) · 아무것도 바꾸지 않음.
- 최초 분석: site 면 저장된 채널이 있음 · 활성 · site — 아니면 400 · 실행 · 시도 · 큐 전달 없음 · 원본 경로로 바꾸지 않음.
- MST-06: 없는 id 404 NOT_FOUND · 모듈 없는 채널 = 200 빈 목록.
- N2 중단 → N1: specType · channelSpecId 가 돌아온다(코드 변경 없음 — 회귀).
- 0021: amazon_us_aplus 행 하나(비활성 · site) · 순번 · 재실행 · downgrade 가드.
msg 문자열은 계약 값이 아니라(FE 는 loc 로만 처리) loc 과 code 만 단언한다.
미합의(README 7.9 ③ O5 · O6 · O7)인 응답 순서 · 멱등 키 · N2 [다시 시도] · coupang · 비활성 채널 안내 응답은 단언하지 않는다.
"""
from __future__ import annotations

import uuid

import pytest
import sqlalchemy.exc
from alembic import command
from sqlalchemy import create_engine, text

from app import ai_adapters
from tests.exec_db import alembic_config, fresh_database, requires_db, seed_job
from tests.exec_fakes import FakeAnalyzer
from tests.test_n1_job_contract import N1, _analysis_rows, _q, _seller, _tree, _upload, dburl, env  # noqa: F401 — 픽스처 재사용

pytestmark = requires_db
LOC = ["body", "channelSpecId"]


def _channel(spec_type: str, active: bool) -> int:
    code = f"t_{uuid.uuid4().hex[:8]}"
    return _q("INSERT INTO channel_spec (code, name, spec_type, is_active) VALUES (:c, :n, :s, :a) RETURNING id",
              c=code, n=code, s=spec_type, a=active)[0]["id"]


def _aplus_row():
    return _q("SELECT id, spec_type, is_active, release FROM channel_spec WHERE code = 'amazon_us_aplus'")


def _rejected(r):
    assert r.status_code == 400, r.text
    err = r.json()["error"]
    assert err["code"] == "VALIDATION_ERROR" and [f["loc"] for f in err["details"]["fields"]] == [LOC]
    assert set(err["details"]) == {"fields"}  # details.reason 없음


def _jobs_of(seller):
    return _q("SELECT count(*) AS n FROM job WHERE seller_id = :s", s=seller)[0]["n"]


# ── 0021 시드 ─────────────────────────────────────────────────────────────────────────────────
def test_0021_seeds_one_inactive_aplus_site_channel(env):
    rows = _aplus_row()
    assert len(rows) == 1 and rows[0]["spec_type"] == "site" and rows[0]["is_active"] is False
    c, _, _ = _seller()
    assert "amazon_us_aplus" not in [x["code"] for x in c.get("/v1/master/channel-specs").json()]  # 비활성 — MST-05 에 안 나옴


def test_mst05_rows_carry_is_active_true_and_aplus_appears_once_active(env):
    """MST-05 는 활성 행만 돌려주고 각 행에 isActive(계약 ChannelSpec 의 기존 속성)를 싣는다.
    FE 는 A+ 채널을 code 로 찾아 isActive === true · specType site 일 때만 고른다 — 빠지면 N1 사이즈 변경이 막힌다."""
    c, _, _ = _seller()
    aplus_id = _aplus_row()[0]["id"]  # id 는 환경마다 다르다 — 숫자를 박지 않는다
    hidden = _channel("site", False)
    _q("UPDATE channel_spec SET is_active = true WHERE id = :i", i=aplus_id)
    try:
        r = c.get("/v1/master/channel-specs")
    finally:  # 모듈 공용 DB — 뒤 시험(비활성 A+ 거절)을 위해 되돌린다
        _q("UPDATE channel_spec SET is_active = false WHERE id = :i", i=aplus_id)
    assert r.status_code == 200, r.text
    rows = r.json()
    assert rows and all(x["isActive"] is True for x in rows)  # 키가 있는지만이 아니라 값이 true
    aplus = [x for x in rows if x["code"] == "amazon_us_aplus"]
    assert len(aplus) == 1 and aplus[0]["id"] == aplus_id and aplus[0]["specType"] == "site"
    assert hidden not in [x["id"] for x in rows]  # 비활성 행은 계속 빠진다
    after = c.get("/v1/master/channel-specs").json()  # 다시 끄면 목록에서 빠진다
    assert "amazon_us_aplus" not in [x["code"] for x in after] and all(x["isActive"] is True for x in after)


def test_0021_sequence_rerun_and_downgrade_guard():
    with fresh_database("0020") as url:  # DATABASE_URL 이 이 DB 를 가리킨다
        eng = create_engine(url)
        try:
            with eng.begin() as c:  # 옛 시드처럼 id 를 직접 넣어 순번이 뒤처진 상태
                c.execute(text("INSERT INTO channel_spec (id, code, name, spec_type, is_active) VALUES "
                               "(1, 'original', '원본 규격', 'original', true), (2, 'coupang', '쿠팡 상세', 'site', true)"))
            command.upgrade(alembic_config(), "0021")
            with eng.connect() as c:
                rows = c.execute(text("SELECT id, is_active FROM channel_spec WHERE code = 'amazon_us_aplus'")).all()
                assert len(rows) == 1 and rows[0].id == 3 and rows[0].is_active is False  # 순번을 맞춘 뒤 받은 id
            with eng.begin() as c:  # 이후 기본값 id 삽입도 겹치지 않는다
                assert c.execute(text("INSERT INTO channel_spec (code, name) VALUES ('x', 'x') RETURNING id")).scalar() == 4
                c.execute(text("DELETE FROM channel_spec WHERE code = 'x'"))
            command.downgrade(alembic_config(), "0020")
            with eng.connect() as c:
                assert c.execute(text("SELECT count(*) FROM channel_spec WHERE code = 'amazon_us_aplus'")).scalar() == 0
                assert c.execute(text("SELECT count(*) FROM channel_spec")).scalar() == 2
            with eng.begin() as c:  # 손으로 넣은 같은 code 행이 이미 있으면 넣지 않는다
                c.execute(text("INSERT INTO channel_spec (code, name, spec_type, is_active) VALUES ('amazon_us_aplus', '수동', 'site', false)"))
            command.upgrade(alembic_config(), "0021")
            with eng.connect() as c:
                assert c.execute(text("SELECT name FROM channel_spec WHERE code = 'amazon_us_aplus'")).scalars().all() == ["수동"]
            with eng.begin() as c:  # 작업이 가리키면 downgrade 가 멈추고 아무것도 지우지 않는다
                ids = seed_job(c)
                c.execute(text("UPDATE job SET spec_type = 'site', channel_spec_id = (SELECT id FROM channel_spec WHERE code = 'amazon_us_aplus') "
                               "WHERE id = :j"), {"j": ids["job"]})
            with pytest.raises(sqlalchemy.exc.DBAPIError, match="지우지 않는다"):
                command.downgrade(alembic_config(), "0020")
            with eng.connect() as c:
                assert c.execute(text("SELECT version_num FROM alembic_version")).scalar() == "0021"
                assert c.execute(text("SELECT count(*) FROM channel_spec WHERE code = 'amazon_us_aplus'")).scalar() == 1
        finally:
            eng.dispose()


def test_0021_stops_on_duplicate_code_rows():
    with fresh_database("0020") as url:
        eng = create_engine(url)
        try:
            with eng.begin() as c:
                c.execute(text("INSERT INTO channel_spec (code, name, spec_type, is_active) VALUES "
                               "('amazon_us_aplus', 'a', 'site', false), ('amazon_us_aplus', 'b', 'site', false)"))
            with pytest.raises(sqlalchemy.exc.DBAPIError, match="하나만 있어야 한다"):
                command.upgrade(alembic_config(), "0021")
            with eng.connect() as c:
                assert c.execute(text("SELECT version_num FROM alembic_version")).scalar() == "0020"
        finally:
            eng.dispose()


# ── 작업 생성 · 수정의 channelSpecId 검증 ─────────────────────────────────────────────────────────
@pytest.mark.parametrize("kind", ["unknown", "inactive", "mismatch", "huge"])
def test_create_rejects_bad_channel_and_creates_nothing(env, kind):
    c, brand, seller = _seller()
    site_inactive = _channel("site", False)
    original = _channel("original", True)
    body = {"brandId": brand, "specType": "site"}
    body["channelSpecId"] = {"unknown": 9_999_999, "inactive": site_inactive, "mismatch": original, "huge": 2**63}[kind]
    before = _jobs_of(seller)
    _rejected(c.post("/v1/jobs", json=body))
    assert _jobs_of(seller) == before


def test_create_rejects_seeded_aplus_channel_while_inactive(env):
    c, brand, seller = _seller()
    _rejected(c.post("/v1/jobs", json={"brandId": brand, "specType": "site", "channelSpecId": _aplus_row()[0]["id"]}))
    assert _jobs_of(seller) == 0


def test_create_accepts_active_matching_channel_and_unselected(env):
    c, brand, _ = _seller()
    site = _channel("site", True)
    r = c.post("/v1/jobs", json={"brandId": brand, "specType": "site", "channelSpecId": site})
    assert r.status_code == 201, r.text
    assert (r.json()["specType"], r.json()["channelSpecId"]) == ("site", site)
    r = c.post("/v1/jobs", json={"brandId": brand, "specType": "site"})  # draft-first — 미선택은 생성에서 막지 않는다
    assert r.status_code == 201 and r.json()["channelSpecId"] is None


def test_patch_checks_against_same_request_or_stored_spec_type(env):
    c, brand, _ = _seller()
    site, original = _channel("site", True), _channel("original", True)
    jid = c.post("/v1/jobs", json={"brandId": brand}).json()["id"]  # 저장 specType = original
    before = c.get(f"/v1/jobs/{jid}").json()
    _rejected(c.patch(f"/v1/jobs/{jid}", json={"channelSpecId": site, "productName": "바뀌면 안 됨"}))  # 저장값 original 과 불일치
    assert c.get(f"/v1/jobs/{jid}").json() == before  # 같은 요청의 다른 필드도 반영 안 함
    r = c.patch(f"/v1/jobs/{jid}", json={"specType": "site", "channelSpecId": site})  # 같은 요청 값 기준
    assert r.status_code == 200 and (r.json()["specType"], r.json()["channelSpecId"]) == ("site", site)
    _rejected(c.patch(f"/v1/jobs/{jid}", json={"channelSpecId": original}))  # 저장값 site 와 불일치
    _rejected(c.patch(f"/v1/jobs/{jid}", json={"specType": "original", "channelSpecId": site}))
    assert c.get(f"/v1/jobs/{jid}").json()["channelSpecId"] == site
    r = c.patch(f"/v1/jobs/{jid}", json={"channelSpecId": None})  # null = 비움 — 조회하지 않음
    assert r.status_code == 200 and r.json()["channelSpecId"] is None


def test_patch_without_channel_does_not_recheck_stored_channel(env):
    """specType 만 바꿀 때 저장된 channelSpecId 재검사는 BE 안(README 7.9 · FE 회신 대기)이라 지금은 하지 않는다."""
    c, brand, _ = _seller()
    site = _channel("site", True)
    jid = c.post("/v1/jobs", json={"brandId": brand, "specType": "site", "channelSpecId": site}).json()["id"]
    _q("UPDATE channel_spec SET is_active = false WHERE id = :i", i=site)
    assert c.patch(f"/v1/jobs/{jid}", json={"productName": "이름"}).status_code == 200


# ── 최초 분석의 채널 조건 ───────────────────────────────────────────────────────────────────────
def _ready(c, brand, leaf, **n1):
    jid = c.post("/v1/jobs", json={"brandId": brand}).json()["id"]
    _upload(c, jid, ("a.png",))
    assert c.patch(f"/v1/jobs/{jid}", json={**N1, "categoryId": leaf, **n1}).status_code == 200
    return jid


@pytest.mark.parametrize("kind", ["missing", "inactive", "not_site", "deleted"])
def test_first_analysis_requires_active_site_channel(env, kind):
    c, brand, _ = _seller()
    leaf = _tree()["leaf"]
    jid = _ready(c, brand, leaf, specType="site")
    if kind != "missing":
        ch = _channel("site", True)
        assert c.patch(f"/v1/jobs/{jid}", json={"channelSpecId": ch}).status_code == 200
        if kind == "inactive":
            _q("UPDATE channel_spec SET is_active = false WHERE id = :i", i=ch)
        elif kind == "not_site":  # 검증 도입 전에 저장된 값처럼(규격과 채널 불일치)
            _q("UPDATE channel_spec SET spec_type = 'original' WHERE id = :i", i=ch)
        else:  # 채널 행이 사라짐(외래 키 SET NULL)
            _q("DELETE FROM channel_spec WHERE id = :i", i=ch)
    before = c.get(f"/v1/jobs/{jid}").json()
    _rejected(c.post(f"/v1/jobs/{jid}/analyze"))
    assert _analysis_rows(jid) == 0 and env["q"].messages == []  # 실행 · 시도 · 큐 전달 없음
    assert c.get(f"/v1/jobs/{jid}").json() == before  # draft/N1 · specType site 그대로(원본으로 바꾸지 않음)


def test_first_analysis_starts_with_active_site_channel_and_original_unchanged(env):
    c, brand, _ = _seller()
    leaf = _tree()["leaf"]
    site = _channel("site", True)
    jid = _ready(c, brand, leaf, specType="site", channelSpecId=site)
    assert c.post(f"/v1/jobs/{jid}/analyze").status_code == 202
    jid2 = _ready(c, brand, leaf)  # 원본 규격 · 채널 없음 — 지금 그대로 시작
    assert c.post(f"/v1/jobs/{jid2}/analyze").status_code == 202


def test_category_condition_still_comes_first(env):
    """카테고리 · 채널이 함께 틀리면 카테고리 거절이 먼저다(채널 조건은 카테고리 뒤 — 응답 순서 전체는 미합의 O5)."""
    c, brand, _ = _seller()
    jid = c.post("/v1/jobs", json={"brandId": brand}).json()["id"]
    _upload(c, jid, ("a.png",))
    assert c.patch(f"/v1/jobs/{jid}", json={**N1, "specType": "site"}).status_code == 200
    r = c.post(f"/v1/jobs/{jid}/analyze")
    assert r.status_code == 400 and r.json()["error"]["details"]["fields"][0]["loc"] == ["body", "categoryId"]


# ── MST-06 업로드 안내 ───────────────────────────────────────────────────────────────────────
def test_upload_guide_unknown_id_is_404_and_empty_modules_is_200(env):
    c, _, _ = _seller()
    for bad in (9_999_999, 0, -1):
        r = c.get(f"/v1/master/channel-specs/{bad}/upload-guide")
        assert r.status_code == 404 and r.json()["error"]["code"] == "NOT_FOUND", r.text
    r = c.get(f"/v1/master/channel-specs/{_aplus_row()[0]['id']}/upload-guide")
    assert r.status_code == 200 and r.json()["modules"] == []  # A+ 채널 — 빈 목록 = 「안내 없음」


# ── N2 [중단] → N1 복원(회귀) ────────────────────────────────────────────────────────────────
def test_abort_from_n2_keeps_spec_type_and_channel(env):
    from pipeline.errors import AnalyzeError

    c, brand, _ = _seller()
    leaf = _tree()["leaf"]
    site = _channel("site", True)
    jid = _ready(c, brand, leaf, specType="site", channelSpecId=site)
    ai_adapters.set_adapters(analyzer=FakeAnalyzer(fail=AnalyzeError("IMAGE_OPEN_FAILED", "깨진 파일", 1)))
    assert c.post(f"/v1/jobs/{jid}/analyze").status_code == 202
    env["q"].drain()
    assert c.get(f"/v1/jobs/{jid}").json()["status"] == "failed"
    r = c.post(f"/v1/jobs/{jid}/abort")
    assert r.status_code == 200, r.text
    assert (r.json()["job"]["specType"], r.json()["job"]["channelSpecId"]) == ("site", site)
    got = c.get(f"/v1/jobs/{jid}").json()
    assert (got["currentStep"], got["specType"], got["channelSpecId"]) == ("N1", "site", site)
