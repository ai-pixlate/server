"""0024 작업 OTC 종류 열쇠(job.otc_monograph_key) — 격리된 테스트 DB 에서만 실행.

GLOSSARY_TEST_DATABASE_URL(CREATE DATABASE 권한)이 있을 때만 돌고 시험마다 전용 DB 를 만들고 지운다.
바로 아래 판은 리비전 파일에서 읽는다(PREV) — 판 번호를 고정하지 않아 계보가 바뀌어도 뜻이 같다.
"""
import pytest
from alembic import command
from alembic.script import ScriptDirectory

from tests.test_glossary_db import ADMIN_URL, _alembic, _q, _revision, db_url  # noqa: F401 (fixture)

pytestmark = pytest.mark.skipif(not ADMIN_URL, reason="GLOSSARY_TEST_DATABASE_URL 없음")

PREV = ScriptDirectory.from_config(_alembic()).get_revision("0024").down_revision


def _job(url, cls="otc", country="US", key=None):
    seller = _q(url, "INSERT INTO seller (cognito_sub, email) VALUES (:s, :e) RETURNING id",
                s=f"local:{cls}{key}{country}", e=f"{cls}{key}{country}@example.com")[0][0]
    brand = _q(url, "INSERT INTO brand (seller_id, name_ko, name_en) VALUES (:s, 'b', 'b') RETURNING id", s=seller)[0][0]
    cols, vals = ("", "") if key is None else (", otc_monograph_key", ", :k")
    return _q(url, f"INSERT INTO job (seller_id, brand_id, target_country, regulatory_class{cols}) "
                   f"VALUES (:s, :b, :c, :r{vals}) RETURNING id", s=seller, b=brand, c=country, r=cls, k=key)[0][0]


def _job_cons(url):
    return {r[0]: r[1] for r in _q(url, "SELECT conname, convalidated FROM pg_constraint WHERE conrelid = 'job'::regclass")}


def _has_col(url, col="otc_monograph_key"):
    return bool(_q(url, "SELECT 1 FROM information_schema.columns WHERE table_name = 'job' AND column_name = :c", c=col))


def test_0024_lineage_needs_0020_master():
    """0024 는 0020(마스터 표)보다 위에 있어야 한다 — FK 대상."""
    script = ScriptDirectory.from_config(_alembic())
    below = {r.revision for r in script.iterate_revisions("0024", "base")}
    assert "0020" in below and PREV in below


def test_0024_existing_jobs_kept_null_and_constraints_valid(db_url):
    command.upgrade(_alembic(), PREV)
    old_otc, old_cos = _job(db_url, "otc"), _job(db_url, "cosmetic")
    command.upgrade(_alembic(), "0024")
    assert _revision(db_url) == "0024"
    # 백필 없음 — 기존 작업은 종류 없음(현행 동작)
    assert sorted(_q(db_url, "SELECT id, otc_monograph_key FROM job")) == sorted([(old_otc, None), (old_cos, None)])
    cons = _job_cons(db_url)
    assert cons["fk_job_otc_monograph"] is True and cons["ck_job_otc_monograph"] is True
    # 신규 작업 표시 — 기존 작업은 false(= 종류 없는 기존 작업, 현행 동작). NOT NULL · 기본값 false
    assert sorted(_q(db_url, "SELECT id, otc_monograph_required FROM job")) == sorted([(old_otc, False), (old_cos, False)])
    assert _q(db_url, "SELECT is_nullable, column_default FROM information_schema.columns "
                      "WHERE table_name = 'job' AND column_name = 'otc_monograph_required'") == [("NO", "false")]


def test_0024_required_marker_independent_of_key(db_url):
    """표시 열은 열쇠 · 분류 규칙과 무관하게 쓸 수 있다(화장품 작업도 true 로 만들어질 수 있다 — 분석 시작이 분류를 본다)."""
    command.upgrade(_alembic(), "0024")
    j = _job(db_url, "cosmetic")
    _q(db_url, "UPDATE job SET otc_monograph_required = true WHERE id = :j", j=j)
    assert _q(db_url, "SELECT otc_monograph_required FROM job WHERE id = :j", j=j) == [(True,)]
    with pytest.raises(Exception):  # NOT NULL
        _q(db_url, "UPDATE job SET otc_monograph_required = NULL WHERE id = :j", j=j)


@pytest.mark.parametrize("cls,country,key,ok", [
    ("otc", "US", "M020", True),
    ("combination", "US", "M006", True),     # 복합도 종류를 가진다(PM 11-30)
    ("otc", "US", None, True),               # 미선택 허용(필수 확인은 저장이 아니라 분석 시작 — app.flows.analysis)
    ("cosmetic", "US", None, True),
    ("cosmetic", "US", "M020", False),       # 화장품 · 잘 모름 · 미선택 분류는 종류를 갖지 않는다
    ("unknown", "US", "M020", False),
    (None, "US", "M020", False),
    ("otc", None, "M020", False),            # 국가 없음(MATCH SIMPLE FK 가 건너뛰므로 CHECK 로 막음)
    ("otc", "US", "M999", False),            # 마스터에 없는 열쇠
    ("otc", "KR", "M020", False),            # 그 국가 선택지에 없는 열쇠
])
def test_0024_key_rule(db_url, cls, country, key, ok):
    command.upgrade(_alembic(), "0024")
    if ok:
        assert _job(db_url, cls, country, key)
    else:
        with pytest.raises(Exception):
            _job(db_url, cls, country, key)


def test_0024_class_or_country_change_must_clear_key(db_url):
    """분류를 화장품으로 · 국가를 바꾸는 UPDATE 는 열쇠를 함께 지워야 통과한다(정본 「화장품으로 바꾸면 지운다」를 DB 가 강제)."""
    command.upgrade(_alembic(), "0024")
    j = _job(db_url, "otc", "US", "M032")
    _q(db_url, "UPDATE job SET regulatory_class = 'combination' WHERE id = :j", j=j)   # OTC ↔ 복합은 유지
    assert _q(db_url, "SELECT otc_monograph_key FROM job WHERE id = :j", j=j) == [("M032",)]
    with pytest.raises(Exception):
        _q(db_url, "UPDATE job SET regulatory_class = 'cosmetic' WHERE id = :j", j=j)
    with pytest.raises(Exception):
        _q(db_url, "UPDATE job SET target_country = 'KR' WHERE id = :j", j=j)
    _q(db_url, "UPDATE job SET regulatory_class = 'cosmetic', otc_monograph_key = NULL WHERE id = :j", j=j)


def test_0024_master_row_in_use_by_job_cannot_be_deleted(db_url):
    command.upgrade(_alembic(), "0024")
    _job(db_url, "otc", "US", "M016")
    with pytest.raises(Exception):  # RESTRICT
        _q(db_url, "DELETE FROM master_otc_monograph WHERE monograph_key = 'M016'")


def test_0024_down_up_without_values(db_url):
    command.upgrade(_alembic(), "0024")
    a = _job(db_url, "otc")  # 종류 없음 — 가드 대상 아님
    _q(db_url, "UPDATE job SET otc_monograph_required = true WHERE id = :j", j=a)  # 표시 열은 가드 대상 아님
    command.downgrade(_alembic(), PREV)
    assert _revision(db_url) == PREV
    assert not _has_col(db_url) and not _has_col(db_url, "otc_monograph_required")
    assert not {"fk_job_otc_monograph", "ck_job_otc_monograph"} & set(_job_cons(db_url))
    assert _q(db_url, "SELECT id FROM job") == [(a,)]
    command.upgrade(_alembic(), "0024")
    assert _revision(db_url) == "0024" and _has_col(db_url)
    assert _q(db_url, "SELECT otc_monograph_required FROM job WHERE id = :j", j=a) == [(False,)]  # 다시 올리면 기존 작업


def test_0024_downgrade_stops_when_a_job_has_key(db_url):
    command.upgrade(_alembic(), "0024")
    j = _job(db_url, "otc", "US", "M020")
    with pytest.raises(Exception, match="0024 downgrade 중단"):
        command.downgrade(_alembic(), PREV)
    # 한 트랜잭션 — 판 · 열 · 값 그대로
    assert _revision(db_url) == "0024"
    assert _q(db_url, "SELECT otc_monograph_key FROM job WHERE id = :j", j=j) == [("M020",)]
    # 가드 해제 조건 확인용 — 값이 없어지면 내려간다. 시험 DB 안의 값 삭제일 뿐 승인된 운영 복구 절차가 아니다
    _q(db_url, "UPDATE job SET otc_monograph_key = NULL WHERE id = :j", j=j)
    command.downgrade(_alembic(), PREV)
    assert _revision(db_url) == PREV


def test_0024_downgrade_past_0020_stops_too(db_url):
    """0024 위에서 0019 까지 한 번에 내려갈 때도 0024 가드에서 멈추고 아무것도 내려가지 않는다(복구 방법 자체는 정하지 않는다)."""
    command.upgrade(_alembic(), "0024")
    _job(db_url, "combination", "US", "M006")
    with pytest.raises(Exception, match="0024 downgrade 중단"):
        command.downgrade(_alembic(), "0019")
    assert _revision(db_url) == "0024"
    assert _q(db_url, "SELECT count(*) FROM master_otc_monograph") == [(4,)]
