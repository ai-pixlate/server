"""규제사전·현지부적합 마이그레이션(0006 · 0020)·적재 — 격리된 테스트 DB에서만 실행.

용어집 DB 테스트와 같은 GLOSSARY_TEST_DATABASE_URL(CREATE DATABASE 권한이 있는 접속)이 있을 때만 돌고,
테스트마다 전용 DB를 만들고 지운다. DATABASE_URL 만 설정된 경우에는 실행하지 않는다.
운영 주소인지 자동으로 판별하지 않으므로, 이 환경변수에 운영 DB 를 지정하지 않는다.
"""
import pytest
from alembic import command

from app.dictionary_ingest import main
from tests.dictionary_fixtures import basic_regulatory, ev_row, local_row, reg_row, write_local, write_regulatory
from tests.test_dictionary_ingest import V12_1127, V12_FINAL, v12_delivery
from tests.test_glossary_db import ADMIN_URL, _alembic, _q, _revision, db_url  # noqa: F401 (fixture)

pytestmark = pytest.mark.skipif(not ADMIN_URL, reason="GLOSSARY_TEST_DATABASE_URL 없음")


def _insert_dict(url, ext, dict_type="regulatory", status="regulated", expr="표현", cls="cosmetic", key=None):
    """key 를 주면 monograph_key 도 넣는다(0020 이후). 0020 전 리비전에서는 key 없이 쓴다."""
    col, val = (", monograph_key", ", :k") if key else ("", "")
    return _q(url, f"INSERT INTO expression_dictionary (external_id, source_expression, target_country, "
                   f"regulatory_class, dict_type, verdict_status{col}) VALUES (:e, :x, 'US', :c, :t, :s{val}) "
                   f"RETURNING id", e=ext, x=expr, c=cls, t=dict_type, s=status, k=key)[0][0]


# ── 마이그레이션 ─────────────────────────────────────────────────────────

def test_upgrade_adds_constraints_and_columns(db_url):
    command.upgrade(_alembic(), "0006")
    assert _revision(db_url) == "0006"
    cons = {r[0] for r in _q(db_url, "SELECT conname FROM pg_constraint WHERE conrelid IN "
                                     "('expression_dictionary'::regclass, 'expression_dictionary_evidence'::regclass)")}
    assert {"uq_expr_dict_external_id", "uq_expr_dict_content", "ck_expr_dict_dict_type",
            "ck_expr_dict_verdict_status", "uq_expr_evidence_link"} <= cons
    idx = {r[0] for r in _q(db_url, "SELECT indexname FROM pg_indexes WHERE tablename='expression_dictionary_evidence'")}
    assert "uq_expr_evidence_primary" in idx
    # dict_type별 판정 CHECK
    with pytest.raises(Exception):
        _insert_dict(db_url, "RG-900", status="irrelevant")
    with pytest.raises(Exception):
        _insert_dict(db_url, "LC-90", dict_type="local", status="regulated")
    assert _insert_dict(db_url, "LC-91", dict_type="local", status="cultural", cls="common")


# ── 0020 OTC 종류 열쇠 ───────────────────────────────────────────────────

def _cols(url):
    return {r[0] for r in _q(url, "SELECT column_name FROM information_schema.columns WHERE table_name = 'expression_dictionary'")}


def _ed_constraints(url):
    return {r[0]: r[1] for r in _q(url, "SELECT conname, convalidated FROM pg_constraint "
                                        "WHERE conrelid = 'expression_dictionary'::regclass")}


def test_0020_seeds_otc_master_matching_loader_keys(db_url):
    from app.dictionary_ingest import MONOGRAPH_KEYS
    command.upgrade(_alembic(), "0020")
    rows = _q(db_url, "SELECT country_code, monograph_key, name_ko, name_en_short, display_order FROM master_otc_monograph "
                      "ORDER BY display_order")
    assert [(c, k) for c, k, *_ in rows] == [("US", k) for k in MONOGRAPH_KEYS["US"]]
    assert [r[2:] for r in rows] == [("선크림", "Sunscreen", 1), ("여드름", "Acne", 2),
                                     ("비듬·지루성 피부염·건선", "Dandruff · Seborrheic Dermatitis · Psoriasis", 3),
                                     ("피부보호제", "Skin Protectant", 4)]
    cons = _ed_constraints(db_url)
    assert cons["fk_expr_dict_monograph"] is True and cons["ck_expr_dict_monograph_key"] is False  # CHECK 는 NOT VALID
    assert {"uq_expr_dict_external_id", "uq_expr_dict_content"} <= set(cons)  # 항목 ID 단일 UNIQUE 그대로(retired_at 없음)
    assert "retired_at" not in _cols(db_url)


@pytest.mark.parametrize("cls,key,dict_type,status,ok", [
    ("common", None, "regulatory", "regulated", True), ("cosmetic", "M006", "regulatory", "regulated", True),
    ("otc", "M020", "regulatory", "regulated", True), ("otc", "M016", "regulatory", "allowed", True),
    ("common", None, "local", "irrelevant", True),     # 현지 행은 대상 아님
    ("common", "M020", "regulatory", "regulated", False),     # common 은 열쇠를 비운다
    ("cosmetic", None, "regulatory", "regulated", False),     # cosmetic · otc 는 열쇠 필수
    ("otc", None, "regulatory", "regulated", False),
    ("otc", "M999", "regulatory", "regulated", False),        # 마스터에 없는 열쇠(외래키)
])
def test_0020_key_rule_for_new_rows(db_url, cls, key, dict_type, status, ok):
    command.upgrade(_alembic(), "0020")
    if ok:
        assert _insert_dict(db_url, "RG-001", cls=cls, key=key, dict_type=dict_type, status=status)
    else:
        with pytest.raises(Exception):
            _insert_dict(db_url, "RG-001", cls=cls, key=key, dict_type=dict_type, status=status)


def test_0020_keeps_existing_rows_without_key_and_blocks_keyless_update(db_url):
    # dev 적재본처럼 열쇠 없는 cosmetic 행이 있어도 업그레이드는 멈추지 않는다(NOT VALID — 기존 행 일괄 검사만 미룸)
    command.upgrade(_alembic(), "0019")
    pk = _insert_dict(db_url, "RG-008", expr="주름")
    command.upgrade(_alembic(), "0020")
    assert _q(db_url, "SELECT id, monograph_key FROM expression_dictionary") == [(pk, None)]
    with pytest.raises(Exception):  # 열쇠 없이 고치는 UPDATE 는 거부(CHECK 는 UPDATE 에 적용)
        _q(db_url, "UPDATE expression_dictionary SET reason = 'x' WHERE id = :i", i=pk)
    _q(db_url, "UPDATE expression_dictionary SET reason = 'x', monograph_key = 'M006' WHERE id = :i", i=pk)
    _q(db_url, "ALTER TABLE expression_dictionary VALIDATE CONSTRAINT ck_expr_dict_monograph_key")
    assert _ed_constraints(db_url)["ck_expr_dict_monograph_key"] is True


def test_0020_master_row_in_use_cannot_be_deleted(db_url):
    command.upgrade(_alembic(), "0020")
    _insert_dict(db_url, "RG-001", cls="otc", key="M032")
    with pytest.raises(Exception):  # RESTRICT
        _q(db_url, "DELETE FROM master_otc_monograph WHERE monograph_key = 'M032'")


def test_0020_down_up_keeps_rows_and_pks_drops_only_keys(db_url):
    command.upgrade(_alembic(), "0020")
    a = _insert_dict(db_url, "RG-001", cls="otc", key="M020", expr="a")
    b = _insert_dict(db_url, "RG-002", cls="common", expr="b")
    command.downgrade(_alembic(), "0019")
    assert _revision(db_url) == "0019"
    assert "monograph_key" not in _cols(db_url)
    assert not _q(db_url, "SELECT 1 FROM pg_tables WHERE tablename = 'master_otc_monograph'")
    assert not {"fk_expr_dict_monograph", "ck_expr_dict_monograph_key"} & set(_ed_constraints(db_url))
    assert sorted(_q(db_url, "SELECT external_id, id FROM expression_dictionary")) == [("RG-001", a), ("RG-002", b)]
    command.upgrade(_alembic(), "0020")
    assert _revision(db_url) == "0020"
    assert sorted(_q(db_url, "SELECT external_id, id, monograph_key FROM expression_dictionary")) == [
        ("RG-001", a, None), ("RG-002", b, None)]  # 열쇠는 사라지고 다시 적재해야 한다
    assert _q(db_url, "SELECT count(*) FROM master_otc_monograph") == [(4,)]


@pytest.mark.parametrize("setup,needle", [
    ("dup_id", "external_id 중복"),
    ("dup_content", "중복"),
    ("bad_verdict", "허용값 밖"),
    ("two_primaries", "대표 근거가 2건 이상"),
])
def test_upgrade_stops_on_existing_violations(db_url, setup, needle):
    command.upgrade(_alembic(), "0005")
    if setup == "dup_id":
        _insert_dict(db_url, "RG-001", expr="a")
        _insert_dict(db_url, "RG-001", expr="b")
    elif setup == "dup_content":
        _insert_dict(db_url, "RG-001")
        _insert_dict(db_url, "RG-002")
    elif setup == "bad_verdict":
        _insert_dict(db_url, "RG-001", status="rewritable")
    else:
        d = _insert_dict(db_url, "RG-001")
        for _ in range(2):
            _q(db_url, "INSERT INTO expression_dictionary_evidence (dictionary_id, is_primary) VALUES (:d, true)", d=d)
    with pytest.raises(Exception) as e:
        command.upgrade(_alembic(), "0006")
    assert needle in str(e.value)
    assert _revision(db_url) == "0005"


def test_precheck_matches_unique_null_semantics(db_url):
    # source_expression 이 NULL 인 행 둘은 UNIQUE 위반이 아니므로 사전 검사도 통과해야 한다
    command.upgrade(_alembic(), "0005")
    _insert_dict(db_url, "RG-001", expr=None)
    _insert_dict(db_url, "RG-002", expr=None)
    command.upgrade(_alembic(), "0006")
    assert _revision(db_url) == "0006"


def test_downgrade_to_0005(db_url):
    command.upgrade(_alembic(), "head")
    command.downgrade(_alembic(), "0005")
    assert _revision(db_url) == "0005"
    cols = {r[0] for r in _q(db_url, "SELECT column_name FROM information_schema.columns "
                                     "WHERE table_name='expression_dictionary'")}
    assert "exclusion_context" not in cols


# ── 적재 ─────────────────────────────────────────────────────────────────

@pytest.fixture
def head(db_url):
    command.upgrade(_alembic(), "head")
    return db_url


def _run(url, mode, reg=None, loc=None):
    args = [mode] + (["--regulatory", str(reg)] if reg else []) + (["--local", str(loc)] if loc else [])
    return main(args, database_url=url)


def _dict(url):
    return {r[0]: r[1:] for r in _q(
        url, "SELECT external_id, id, verdict_status, reason, source_verdict_status FROM expression_dictionary")}


def _evidence(url):
    return sorted(tuple(r) for r in _q(
        url, "SELECT d.external_id, v.external_id, v.is_primary, v.id, v.evidence_quote "
             "FROM expression_dictionary_evidence v JOIN expression_dictionary d ON d.id = v.dictionary_id"))


def test_load_twice_is_idempotent(head, tmp_path, capsys):
    reg = basic_regulatory(tmp_path / "r.xlsx")
    loc = write_local(tmp_path / "l.xlsx", [local_row(1), local_row(2)])
    assert _run(head, "load", reg, loc) == 0
    out = capsys.readouterr().out
    assert "사전: 삽입 7" in out and "대표 근거: 삽입 5" in out
    before = (_dict(head), _evidence(head))
    first = [l for l in out.splitlines() if "PK 지문" in l]
    assert _run(head, "load", reg, loc) == 0
    out = capsys.readouterr().out
    assert "변경 없음 7" in out and "대표 근거: 삽입 0 · 갱신 0 · 변경 없음 5" in out
    assert (_dict(head), _evidence(head)) == before
    assert [l for l in out.splitlines() if "PK 지문" in l] == first
    # 공유 근거 MN-001 은 RG-003·RG-004 에 각각 연결, 현지 항목은 근거 없음
    assert [e[:3] for e in before[1] if e[1] == "MN-001"] == [("RG-003", "MN-001", True), ("RG-004", "MN-001", True)]
    assert not [e for e in before[1] if e[0].startswith("LC-")]


def test_plan_writes_nothing(head, tmp_path):
    assert _run(head, "plan", basic_regulatory(tmp_path / "r.xlsx")) == 0
    assert _dict(head) == {} and _evidence(head) == []


def test_primary_change_keeps_old_link_as_non_primary(head, tmp_path, capsys):
    ev = [ev_row("WL-001", "RG-001"), ev_row("WL-002", "RG-001", primary="N")]
    _run(head, "load", write_regulatory(tmp_path / "a.xlsx", [reg_row(1, "WL-001")], ev))
    pk = _dict(head)["RG-001"][0]
    old = _evidence(head)[0]
    # 대표를 WL-002 로 교체
    ev2 = [ev_row("WL-001", "RG-001", primary="N"), ev_row("WL-002", "RG-001")]
    assert _run(head, "load", write_regulatory(tmp_path / "b.xlsx", [reg_row(1, "WL-002")], ev2)) == 0
    assert "대표 해제(비대표로 보존) 1" in capsys.readouterr().out
    rows = _evidence(head)
    assert [(r[1], r[2]) for r in rows] == [("WL-001", False), ("WL-002", True)]
    assert rows[0][3] == old[3] and _dict(head)["RG-001"][0] == pk  # 이전 연결 행·사전 PK 유지
    # 다시 WL-001 로 되돌리면 새 행 없이 기존 연결을 대표로
    assert _run(head, "load", write_regulatory(tmp_path / "c.xlsx", [reg_row(1, "WL-001")], ev)) == 0
    rows = _evidence(head)
    assert len(rows) == 2 and [(r[1], r[2]) for r in rows] == [("WL-001", True), ("WL-002", False)]
    assert rows[0][3] == old[3]


def test_evidence_content_change_updates_same_link(head, tmp_path):
    _run(head, "load", write_regulatory(tmp_path / "a.xlsx", [reg_row(1)], [ev_row("WL-001", "RG-001")]))
    before = _evidence(head)[0]
    _run(head, "load", write_regulatory(tmp_path / "b.xlsx", [reg_row(1)],
                                        [ev_row("WL-001", "RG-001", quote="정정된 인용문")]))
    after = _evidence(head)
    assert len(after) == 1 and after[0][3] == before[3] and after[0][4] == "정정된 인용문"


def test_dictionary_update_keeps_pk(head, tmp_path):
    _run(head, "load", write_regulatory(tmp_path / "a.xlsx", [reg_row(1)], [ev_row("WL-001", "RG-001")]))
    pk = _dict(head)["RG-001"][0]
    assert _run(head, "load", write_regulatory(tmp_path / "b.xlsx", [reg_row(1, reason="고친 사유", version="2")],
                                               [ev_row("WL-001", "RG-001")])) == 0
    assert _dict(head)["RG-001"] == (pk, "regulated", "고친 사유", "regulated")


def test_source_verdict_is_kept_and_its_change_is_an_update(head, tmp_path, capsys):
    reg = basic_regulatory(tmp_path / "r.xlsx")
    loc = write_local(tmp_path / "l.xlsx", [local_row(1), local_row(2, 판정="needs_fix")])
    _run(head, "load", reg, loc)
    d = _dict(head)
    assert d["RG-002"][1:4:2] == ("regulated", "rewritable")  # 서비스 값 · 원값
    assert d["LC-02"][1:4:2] == ("needs_fix", "needs_fix")
    pk = d["RG-001"][0]
    capsys.readouterr()
    # 정규화 값(regulated)은 같고 원값만 regulated → rewritable 로 바뀐 경우도 갱신
    ev = [ev_row("WL-001", "RG-001")]
    assert _run(head, "load", write_regulatory(tmp_path / "b.xlsx", [reg_row(1, verdict_status="rewritable")], ev)) == 0
    assert "갱신 1" in capsys.readouterr().out
    assert _dict(head)["RG-001"] == (pk, "regulated", "사유 문장", "rewritable")


@pytest.mark.parametrize("row,needle", [
    (reg_row(1, regulatory_class="otc"), "번호 재사용"),
    (reg_row(2, source_expression="표현1"), "다른 항목 ID"),
])
def test_reload_policy_violations_write_nothing(head, tmp_path, capsys, row, needle):
    _run(head, "load", write_regulatory(tmp_path / "a.xlsx", [reg_row(1)], [ev_row("WL-001", "RG-001")]))
    before = (_dict(head), _evidence(head))
    ev = [ev_row("WL-001", row["id"])]
    assert _run(head, "load", write_regulatory(tmp_path / "b.xlsx", [row], ev)) == 1
    assert needle in capsys.readouterr().out
    assert (_dict(head), _evidence(head)) == before


def test_failure_after_partial_writes_rolls_back_everything(head, tmp_path, capsys):
    # 1차 적재: RG-001 의 대표 근거 WL-001
    ev = [ev_row("WL-001", "RG-001"), ev_row("WL-002", "RG-001", primary="N")]
    _run(head, "load", write_regulatory(tmp_path / "a.xlsx", [reg_row(1, "WL-001")], ev))
    before = (_dict(head), _evidence(head))
    # 근거 WL-002 삽입만 DB가 거부하도록(사전 갱신·기존 대표 해제가 먼저 실행된 뒤 실패)
    _q(head, "CREATE FUNCTION test_block_evidence() RETURNS trigger AS $$ "
             "BEGIN RAISE EXCEPTION 'test: evidence insert blocked'; END $$ LANGUAGE plpgsql")
    _q(head, "CREATE TRIGGER test_block BEFORE INSERT ON expression_dictionary_evidence FOR EACH ROW "
             "WHEN (NEW.external_id = 'WL-002') EXECUTE FUNCTION test_block_evidence()")
    # 2차: 사유 변경(사전 갱신) + 대표를 WL-002 로 교체(WL-001 해제 → WL-002 삽입에서 실패)
    ev2 = [ev_row("WL-001", "RG-001", primary="N"), ev_row("WL-002", "RG-001")]
    rows2 = [reg_row(1, "WL-002", reason="바뀐 사유"), reg_row(2, "WL-003")]
    ev2.append(ev_row("WL-003", "RG-002"))
    assert _run(head, "load", write_regulatory(tmp_path / "b.xlsx", rows2, ev2)) == 1
    out = capsys.readouterr().out
    assert "갱신 1" in out and "대표 해제(비대표로 보존) 1" in out  # 쓰기 계획이 실제로 있었음
    assert "test: evidence insert blocked" in out and "전체 롤백" in out
    # 사전 값·신규 항목·근거 행·기존 대표 상태가 모두 이전 그대로
    assert (_dict(head), _evidence(head)) == before
    assert [(r[1], r[2]) for r in _evidence(head)] == [("WL-001", True)]


def test_legacy_primary_without_source_id_stops(head, tmp_path, capsys):
    d = _insert_dict(head, "RG-001", expr="표현1", key="M006")
    _q(head, "INSERT INTO expression_dictionary_evidence (dictionary_id, is_primary) VALUES (:d, true)", d=d)
    assert _run(head, "load", write_regulatory(tmp_path / "a.xlsx", [reg_row(1)], [ev_row("WL-001", "RG-001")])) == 1
    assert "원본 근거 ID 없는 기존 대표 근거" in capsys.readouterr().out


def test_rows_missing_from_file_are_kept(head, tmp_path, capsys):
    loc = write_local(tmp_path / "l.xlsx", [local_row(1), local_row(2)])
    _run(head, "load", None, loc)
    assert _run(head, "load", None, write_local(tmp_path / "l2.xlsx", [local_row(1)])) == 0
    assert "이번 파일에 없는 기존 행(유지) 1" in capsys.readouterr().out
    assert set(_dict(head)) == {"LC-01", "LC-02"}


def test_key_missing_from_db_master_is_rejected(head, tmp_path, capsys):
    _q(head, "DELETE FROM master_otc_monograph WHERE monograph_key = 'M016'")
    row = reg_row(1, monograph_key="M016")
    assert _run(head, "plan", write_regulatory(tmp_path / "a.xlsx", [row], [ev_row("WL-001", "RG-001")])) == 1
    assert "DB OTC 종류 마스터에 없는 열쇠" in capsys.readouterr().out


def test_key_change_is_an_update_and_keeps_pk(head, tmp_path, capsys):
    ev = [ev_row("WL-001", "RG-001")]
    assert _run(head, "load", write_regulatory(tmp_path / "a.xlsx", [reg_row(1)], ev)) == 0
    pk = _dict(head)["RG-001"][0]
    capsys.readouterr()
    assert _run(head, "load", write_regulatory(tmp_path / "b.xlsx", [reg_row(1, monograph_key="M032")], ev)) == 0
    assert "갱신 1" in capsys.readouterr().out
    assert _q(head, "SELECT id, monograph_key FROM expression_dictionary WHERE external_id = 'RG-001'") == [(pk, "M032")]


KEY_DIST = [("common", None, 11), ("cosmetic", "M006", 1), ("cosmetic", "M020", 1), ("cosmetic", "M032", 2),
            ("otc", "M020", 10), ("otc", "M032", 1)]


def _key_dist(url):
    return sorted(_q(url, "SELECT regulatory_class, monograph_key, count(*) FROM expression_dictionary "
                          "WHERE dict_type = 'regulatory' GROUP BY 1, 2"), key=lambda r: (r[0], r[1] or ""))


@pytest.mark.skipif(v12_delivery(V12_FINAL) is None or v12_delivery(V12_1127) is None,
                    reason="DICT_XLSX_DIR 에 v12 두 파일(10-30 최종 · 11-27) 없음")
def test_v12_reload_over_keyless_dev_like_rows_keeps_pks(head, capsys):
    """dev 와 같은 상태(v12 10-30 26행 · 열쇠 없음)를 만든 뒤 11-27 파일을 다시 적재한다.
    열쇠 없는 상태 = 열쇠를 넣고 0019 로 내려 열을 지운 뒤 0020 으로 다시 올린 DB(PK 그대로)."""
    old, new = v12_delivery(V12_FINAL), v12_delivery(V12_1127)
    assert _run(head, "load", old) == 0
    pks = dict(_q(head, "SELECT external_id, id FROM expression_dictionary"))
    command.downgrade(_alembic(), "0019")
    command.upgrade(_alembic(), "0020")
    assert _q(head, "SELECT count(*) FROM expression_dictionary WHERE monograph_key IS NOT NULL") == [(0,)]
    capsys.readouterr()
    assert _run(head, "plan", old) == 0  # 같은 파일: 열쇠 15행만 갱신
    out = capsys.readouterr().out
    assert "사전: 삽입 0 · 갱신 15 · 변경 없음 11" in out and "대표 근거: 삽입 0 · 갱신 0 · 변경 없음 26" in out
    first = [l for l in out.splitlines() if "PK 지문" in l]
    assert _run(head, "plan", new) == 0  # 11-27: 열쇠 15행 + RG-025(common) 1행
    out = capsys.readouterr().out
    assert "사전: 삽입 0 · 갱신 16 · 변경 없음 10" in out and "대표 근거: 삽입 0 · 갱신 0 · 변경 없음 26" in out
    assert [l for l in out.splitlines() if "PK 지문" in l] == first
    assert _run(head, "load", new) == 0
    capsys.readouterr()
    assert _run(head, "plan", new) == 0
    out = capsys.readouterr().out
    assert "사전: 삽입 0 · 갱신 0 · 변경 없음 26" in out and [l for l in out.splitlines() if "PK 지문" in l] == first
    assert dict(_q(head, "SELECT external_id, id FROM expression_dictionary")) == pks  # PK 유지
    _q(head, "ALTER TABLE expression_dictionary VALIDATE CONSTRAINT ck_expr_dict_monograph_key")
    assert _key_dist(head) == KEY_DIST
    # 되돌림: 10-30 파일을 다시 넣으면 RG-025 만 갱신되고 열쇠는 남는다
    assert _run(head, "load", old) == 0
    assert "갱신 1 · 변경 없음 25" in capsys.readouterr().out
    assert _key_dist(head) == KEY_DIST


# ── 분석 묶음 불변(0020 · 열쇠 적재가 규제 행 선택 · 묶음 바이트를 바꾸지 않음) ──────────────

BUNDLE_CLASSES = ("cosmetic", "otc", "combination", "unknown")


def _bundles(url):
    """분류마다 (저장 묶음 정규 직렬화, 저장 묶음 sha256, AI 묶음 정규 직렬화, AI bundle_sha256, 규제 행 ID)."""
    from app.dictionary_bundle import build_bundle, to_ai_bundle
    from app.manifest import canonical_json
    from tests.exec_db import bound_app_db

    out = {}
    with bound_app_db(url):
        for cls in BUNDLE_CLASSES:
            b = build_bundle("US", cls)
            a = to_ai_bundle(b)
            out[cls] = (canonical_json(b), b["sha256"], canonical_json(a), a["bundle_sha256"],
                        [e["external_id"] for e in b["regulatory"]["entries"]])
    return out


def _keyed_file(tmp_path):
    rows = [reg_row(1, "WL-001", regulatory_class="common"),
            reg_row(2, "WL-002"),                                         # cosmetic M006
            reg_row(3, "WL-003", monograph_key="M020"),                   # cosmetic M020
            reg_row(4, "MN-001", regulatory_class="otc"),                 # otc M020
            reg_row(5, "MN-002", regulatory_class="otc", monograph_key="M032")]
    ev = [ev_row("WL-001", "RG-001"), ev_row("WL-002", "RG-002"), ev_row("WL-003", "RG-003"),
          ev_row("MN-001", "RG-004"), ev_row("MN-002", "RG-005")]
    return write_regulatory(tmp_path / "keyed.xlsx", rows, ev)


def test_bundle_bytes_and_row_selection_do_not_depend_on_monograph_key(head, tmp_path):
    loc = write_local(tmp_path / "l.xlsx", [local_row(i) for i in range(1, 9)])  # AI 대응표 LC-01~08 — 현지 묶음 ok
    assert _run(head, "load", _keyed_file(tmp_path), loc) == 0
    with_keys = _bundles(head)
    # 규제 행 선택은 지금처럼 분류만 본다(cosmetic 행의 열쇠 · otc 행의 열쇠와 무관)
    assert with_keys["cosmetic"][4] == with_keys["unknown"][4] == ["RG-001", "RG-002", "RG-003"]
    assert with_keys["otc"][4] == with_keys["combination"][4] == ["RG-001", "RG-004", "RG-005"]
    for cls in BUNDLE_CLASSES:
        assert '"monograph_key"' not in with_keys[cls][0] and '"monograph_key"' not in with_keys[cls][2]  # 묶음에 열쇠를 싣지 않는다
        assert '"skipped":[],"status":"ok"}' in with_keys[cls][0]  # 현지 묶음도 공급(ok)
    command.downgrade(_alembic(), "0019")  # 열 · 열쇠가 없는 판(= 0020 전)
    assert _bundles(head) == with_keys
    command.upgrade(_alembic(), "0020")    # 다시 올림(열쇠 NULL)
    assert _bundles(head) == with_keys


@pytest.mark.skipif(v12_delivery(V12_FINAL) is None or v12_delivery(V12_1127) is None,
                    reason="DICT_XLSX_DIR 에 v12 두 파일(10-30 최종 · 11-27) 없음")
def test_v12_bundle_selection_unchanged_by_keyed_reload(head):
    """dev 와 같은 열쇠 없는 v12 10-30 → 0020 → 11-27 열쇠 적재. 행 선택은 분류 기준 그대로(cosmetic 15 · otc 22),
    묶음 바이트는 RG-025 행 내용 말고는 바뀌지 않는다(열쇠 적재만으로는 같은 바이트)."""
    old, new = v12_delivery(V12_FINAL), v12_delivery(V12_1127)
    assert _run(head, "load", old) == 0
    command.downgrade(_alembic(), "0019")
    keyless_old = _bundles(head)  # dev 와 같은 상태(열 없음)의 묶음
    command.upgrade(_alembic(), "0020")
    assert _bundles(head) == keyless_old
    assert _run(head, "load", old) == 0  # 같은 파일 · 열쇠만 채움(갱신 15)
    assert _q(head, "SELECT count(*) FROM expression_dictionary WHERE monograph_key IS NOT NULL") == [(15,)]
    assert _bundles(head) == keyless_old  # 열쇠 적재만으로는 묶음 바이트 · 지문 같음
    ids = keyless_old["otc"][4]
    assert len(ids) == 22 and "RG-044" in ids and not {"RG-023", "RG-040", "RG-041", "RG-043"} & set(ids)
    assert keyless_old["combination"][4] == ids
    assert len(keyless_old["cosmetic"][4]) == 15 and keyless_old["unknown"][4] == keyless_old["cosmetic"][4]
    assert _run(head, "load", new) == 0  # 11-27: RG-025(common) 내용만 바뀜
    after = _bundles(head)
    for cls in BUNDLE_CLASSES:
        assert after[cls][4] == keyless_old[cls][4]  # 행 선택 같음
        assert after[cls][1] != keyless_old[cls][1]  # RG-025 내용이 바뀌어 지문은 달라진다(데이터 변경)
