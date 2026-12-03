"""0019 · 용어집 문구 임베딩 적재 도구(app.glossary_embedding_load) — 실제 PostgreSQL + pgvector, 이 모듈 전용 DB.

필요: PIXLATE_TEST_DATABASE_URL(CREATE DATABASE 권한) 서버에 `vector` 확장이 **설치 가능**해야 한다
(시험 기준: postgres:16.15 + postgresql-16-pgvector 0.8.7-1.pgdg13+1 — .github/scripts/install_pgvector.sh).
접속값이 없으면 건너뛰고, 있는데 확장이 없으면 실패한다. 확장 설치는 시험 DB 를 만든 직후 시험이 직접 한다(마이그레이션은 설치하지 않는다 — 그 동작도 여기서 본다).

보는 것:
- 0019: 확장 없으면 명확한 메시지로 멈추고 DB 무변경(같은 실행의 앞 판까지 롤백) · up/down/up · 세트가 있으면 downgrade 멈춤 ·
  활성 세트 하나 · alt_no 규칙 · downgrade 와 동시 load 두 순서(실제 alembic 서브프로세스 + pg_locks 로 대기 확인) ·
  적재 중 glossary 쓰기 대기.
- 도구: 작은 합성 NPZ · 엑셀로 plan/load/activate/rollback, 잘못된 입력 · 대응 불일치마다 종료 1 이고 세트 · 벡터 · 활성 상태가
  그대로인지, 중간 실패 뒤 재실행 · 같은 NPZ 중복 적재 · 전환 · 되돌리기, 적재 뒤 건수와 실제 조회(자기 벡터 최근접 = 자기).
- 실제 v5 NPZ(선택): PIXLATE_TEST_EMBED_NPZ · PIXLATE_TEST_EMBED_XLSX · PIXLATE_TEST_EMBED_SHA256 가 있으면 그 파일(읽기만)로
  엑셀 → glossary 적재 → 임베딩 plan/load/activate, 552 · 832 · 조회를 본다.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

import numpy as np
import pytest
from alembic import command
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import OperationalError

from app import glossary_embedding_load as gel
from app import glossary_ingest
from tests.exec_db import ADMIN_URL, ROOT, alembic_config, requires_db
from tests.glossary_fixtures import base_row, write_book


# 수집 때 DB 에 접속하지 않는다. 시험 DB 서버에 vector 가 없으면 건너뛰지 않고 실패한다
# (다른 DB 시험도 tests/exec_db.prepare_vector 에서 같은 이유로 실패한다 — CI 는 .github/scripts/install_pgvector.sh 로 설치).
pytestmark = [requires_db]


@contextmanager
def _database(*, extension: bool, revision: str | None = "head"):
    """새 DB(template0 — template1 에 확장이 있어도 섞이지 않게). extension=True 면 만든 직후 시험이 vector 를 설치한다."""
    name = f"px_emb_{uuid.uuid4().hex[:10]}"
    admin = create_engine(ADMIN_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as c:
        c.execute(text(f'CREATE DATABASE "{name}" TEMPLATE template0'))
    url = make_url(ADMIN_URL).set(database=name).render_as_string(hide_password=False)
    old = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = url
    try:
        if extension:
            e = create_engine(url, isolation_level="AUTOCOMMIT")
            with e.connect() as c:
                c.execute(text("CREATE EXTENSION vector"))
            e.dispose()
        if revision:
            command.upgrade(alembic_config(), revision)
        yield url
    finally:
        if old is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = old
        with admin.connect() as c:
            c.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        admin.dispose()


def _head() -> str:
    """지금 마이그레이션 head(0019 위에 판이 더해져도 「거절된 downgrade 뒤 판 그대로」를 같은 뜻으로 본다)."""
    from alembic.script import ScriptDirectory

    return ScriptDirectory.from_config(alembic_config()).get_current_head()


def _q(url, sql, **p):
    e = create_engine(url)
    try:
        with e.begin() as c:
            r = c.execute(text(sql), p)
            return r.all() if r.returns_rows else None
    finally:
        e.dispose()


def _tables(url):
    return {r[0] for r in _q(url, "SELECT tablename FROM pg_tables WHERE schemaname = 'public'")}


# ── 0019 ─────────────────────────────────────────────────────────────────────

def test_0019_without_extension_stops_clearly_and_rolls_back_same_run():
    with _database(extension=False, revision="0018") as url:
        before = _tables(url)
        with pytest.raises(Exception) as ei:
            command.upgrade(alembic_config(), "head")
        assert "0019 중단 - vector 확장이 이 DB 에 없다" in str(ei.value)
        assert _q(url, "SELECT version_num FROM alembic_version") == [("0018",)]
        assert _tables(url) == before
    with _database(extension=False, revision=None) as url:  # 빈 DB 에서 head 한 번 — 0001~0018 도 함께 롤백된다
        with pytest.raises(Exception):
            command.upgrade(alembic_config(), "head")
        assert _tables(url) == set()


def test_0019_up_down_up_and_guards():
    with _database(extension=True) as url:
        assert {"glossary_embedding_set", "glossary_embedding"} <= _tables(url)
        command.downgrade(alembic_config(), "0018")
        assert not {"glossary_embedding_set", "glossary_embedding"} & _tables(url)
        assert _q(url, "SELECT count(*) FROM pg_extension WHERE extname = 'vector'") == [(1,)]  # 확장은 지우지 않는다
        command.upgrade(alembic_config(), "head")
        _q(url, "INSERT INTO glossary_embedding_set (set_key, state, artifact, artifact_sha256, input_sha256, model, model_revision, "
                "dim, normalize, max_seq, rule_version, manifest, row_count, alt_count) VALUES "
                "('a', 'active', 'x', repeat('a', 64), repeat('b', 64), 'm', repeat('c', 40), 1024, 'L2', 512, 'R', '{}', 0, 0)")
        with pytest.raises(Exception, match="한 행 이상|이미|unique|duplicate|중복") as _:
            _q(url, "INSERT INTO glossary_embedding_set (set_key, state, artifact, artifact_sha256, input_sha256, model, model_revision, "
                    "dim, normalize, max_seq, rule_version, manifest, row_count, alt_count) VALUES "
                    "('b', 'active', 'x', repeat('d', 64), repeat('b', 64), 'm', repeat('c', 40), 1024, 'L2', 512, 'R', '{}', 0, 0)")
        sid = _q(url, "SELECT id FROM glossary_embedding_set")[0][0]
        vec = "[" + ",".join(["0"] * 1023 + ["1"]) + "]"
        for kind, no in (("row", 1), ("alt", 0)):
            with pytest.raises(Exception, match="ck_glossary_embedding_alt_no"):
                _q(url, "INSERT INTO glossary_embedding (set_id, external_id, kind, alt_no, text, text_sha256, source_version, "
                        "source_sha256, embedding) VALUES (:s, 'GL-M1', :k, :n, 't', repeat('a', 64), 1, repeat('a', 64), CAST(:v AS vector))",
                   s=sid, k=kind, n=no, v=vec)
        with pytest.raises(Exception, match="0019 downgrade 중단"):
            command.downgrade(alembic_config(), "0018")
        assert _q(url, "SELECT version_num FROM alembic_version") == [(_head(),)]  # 한 트랜잭션 — 0019 위 판도 같이 롤백
        assert _q(url, "SELECT count(*) FROM glossary_embedding_set") == [(1,)]


# ── 합성 입력 ─────────────────────────────────────────────────────────────────

SRC = [  # (번호, source_ko, 분류, version) — 괄호 · 공백 슬래시 · 공백 없는 슬래시 · 전각 괄호
    (1, "콜라겐 생성 / 콜라겐 보존", "G01", 1),
    (2, "피부 보습(설명 메모)", "G02", 4),
    (3, "탄력/윤기 개선 （참고）", "G03", 5),
]


def _rows():
    return [base_row("phrase", n, source_ko=s, internal_category=c, version=v) for n, s, c, v in SRC]


def _xlsx(tmp_path, rows=None, name="p.xlsx"):
    return write_book(tmp_path / name, "phrase", rows if rows is not None else _rows())


def _arrays(src, seed=7):
    rng = np.random.default_rng(seed)
    row_id = [f"GL-M{n:03d}" for n, *_ in src]
    row_text = [gel.search_text(s) for _, s, _, _ in src]
    alt_id, alt_no, alt_text = [], [], []
    for eid, rt in zip(row_id, row_text):
        for i, a in enumerate(gel.alternatives(rt), 1):
            alt_id.append(eid), alt_no.append(i), alt_text.append(a)

    def vecs(n):
        v = rng.standard_normal((n, gel.DIM)).astype(np.float32)
        return (v / np.linalg.norm(v, axis=1, keepdims=True)).astype(np.float32)

    return {
        "row_id": np.array(row_id), "src_id": np.array(row_id), "row_text": np.array(row_text),
        "src_source_ko": np.array([s for _, s, _, _ in src]), "src_internal_category": np.array([c for _, _, c, _ in src]),
        "src_version": np.array([str(v) for *_, v in src]), "row_vectors": vecs(len(src)),
        "alt_id": np.array(alt_id), "alt_no": np.array(alt_no, dtype=np.int16), "alt_text": np.array(alt_text),
        "alt_vectors": vecs(len(alt_id)),
    }


def _manifest(xlsx: Path, a: dict, artifact="glossary_phrase_v9_embedding"):
    import hashlib

    return {
        "artifact": artifact, "input": {"sha256": hashlib.sha256(xlsx.read_bytes()).hexdigest(), "sheet": "매칭후보"},
        "search_text_rule": {"version": gel.RULE_VERSION},
        "model": {"name": "BAAI/bge-m3", "revision": "5617a9f61b028005a4858fdac845db406aefb181", "dim": 1024, "normalize": "L2",
                  "max_seq_length": 512, "query_prefix": "없음(BGE-M3)"},
        "counts": {"rows": len(a["row_id"]), "alternatives": len(a["alt_id"])},
    }


def _npz(tmp_path, xlsx, *, seed=7, name="e.npz", arrays=None, manifest=None, mutate=None):
    import hashlib

    a = arrays if arrays is not None else _arrays(SRC, seed)
    m = manifest if manifest is not None else _manifest(xlsx, a)
    a = dict(a)
    a["manifest"] = np.array(json.dumps(m, ensure_ascii=False))
    if mutate:
        mutate(a, m)
        a["manifest"] = np.array(json.dumps(m, ensure_ascii=False))
    p = tmp_path / name
    np.savez_compressed(p, **a)
    return p, hashlib.sha256(p.read_bytes()).hexdigest()


def _run(url, *argv):
    return gel.main(list(argv), database_url=url)


def _state(url):
    """세트 · 벡터 · 활성 상태 지문(시험 비교용)."""
    return (_q(url, "SELECT set_key, state, activated_at, retired_at FROM glossary_embedding_set ORDER BY id"),
            _q(url, "SELECT set_id, count(*) FROM glossary_embedding GROUP BY set_id ORDER BY set_id"))


@pytest.fixture(scope="module")
def mdb():
    with _database(extension=True) as url:
        yield url


@pytest.fixture
def db(mdb, tmp_path):
    """시험마다 glossary · 세트를 비우고 합성 엑셀을 로더로 적재한다(같은 모듈 DB)."""
    _q(mdb, "DELETE FROM glossary_embedding; DELETE FROM glossary_embedding_set; DELETE FROM glossary")
    x = _xlsx(tmp_path)
    assert glossary_ingest.main(["load", "--phrase", str(x)], database_url=mdb) == 0
    return mdb, x


def _load(url, npz, sha, xlsx, mode="load", *extra):
    return _run(url, mode, "--npz", str(npz), "--expect-sha256", sha, "--xlsx", str(xlsx), *extra)


def _key(sha):
    return f"glossary_phrase_v9_embedding@{sha[:8]}"


# ── 정상 흐름 ─────────────────────────────────────────────────────────────────

def test_plan_writes_nothing_and_load_stores_exact_vectors(db, tmp_path, capsys):
    url, x = db
    npz, sha = _npz(tmp_path, x)
    assert _load(url, npz, sha, x, "plan") == 0
    assert _state(url) == ([], [])
    assert _load(url, npz, sha, x) == 0
    out = capsys.readouterr().out
    assert "적재 완료" in out and "staged" in out
    with np.load(npz, allow_pickle=False) as z:
        assert repr(float(z["row_vectors"][0][0]))[:8] not in out  # 벡터 값은 출력하지 않는다
    sets = _q(url, "SELECT set_key, state, row_count, alt_count, artifact_sha256, query_prefix FROM glossary_embedding_set")
    # 대안: GL-M001 2개(공백 슬래시) · GL-M002 1개 · GL-M003 1개(공백 없는 슬래시는 나누지 않음) = 4
    assert sets == [(_key(sha), "staged", 3, 4, sha, None)]
    kinds = dict(_q(url, "SELECT kind, count(*) FROM glossary_embedding GROUP BY kind"))
    assert kinds == {"row": 3, "alt": 4}
    # 다시 읽은 벡터 = NPZ(비트 그대로)
    with np.load(npz, allow_pickle=False) as z:
        want = z["row_vectors"][1]
    got = _q(url, "SELECT embedding::text FROM glossary_embedding WHERE external_id = 'GL-M002' AND kind = 'row'")[0][0]
    assert np.array_equal(gel._parse_vec(got).view(np.uint32), want.view(np.uint32))
    # 실제 조회: 저장된 벡터 하나로 최근접(코사인 거리) 검색 → 자기 자신이 1위, 거리 ≈ 0
    near = _q(url, "SELECT external_id, kind, alt_no, embedding <=> (SELECT embedding FROM glossary_embedding WHERE external_id = 'GL-M001' "
                   "AND kind = 'alt' AND alt_no = 2) AS d FROM glossary_embedding ORDER BY d LIMIT 2")
    assert near[0][:3] == ("GL-M001", "alt", 2) and abs(near[0][3]) < 1e-6 and near[1][3] > 0.5
    # 텍스트 · 원문 해시
    assert _q(url, "SELECT text FROM glossary_embedding WHERE external_id = 'GL-M003' ORDER BY kind DESC, alt_no") == [
        ("탄력/윤기 개선",), ("탄력/윤기 개선",)]
    assert _q(url, "SELECT text FROM glossary_embedding WHERE external_id = 'GL-M001' AND kind = 'alt' ORDER BY alt_no") == [
        ("콜라겐 생성",), ("콜라겐 보존",)]
    src = _q(url, "SELECT DISTINCT source_sha256, source_version FROM glossary_embedding WHERE external_id = 'GL-M002'")
    assert src == [(gel.source_sha256("피부 보습(설명 메모)", "G02"), 4)]


def test_load_is_idempotent_and_activate_switch_rollback(db, tmp_path, capsys):
    url, x = db
    a, sha_a = _npz(tmp_path, x, seed=1, name="a.npz")
    b, sha_b = _npz(tmp_path, x, seed=2, name="b.npz")
    assert _load(url, a, sha_a, x) == 0
    snap = _state(url)
    assert _load(url, a, sha_a, x) == 0  # 같은 NPZ 다시 — 무변경
    assert "이미 있다" in capsys.readouterr().out and _state(url) == snap
    assert _run(url, "activate", "--set-key", _key(sha_a)) == 0
    assert _run(url, "activate", "--set-key", _key(sha_a)) == 0  # 이미 active — 무변경
    assert _load(url, b, sha_b, x) == 0
    assert _run(url, "activate", "--set-key", _key(sha_b)) == 0
    st = dict(_q(url, "SELECT set_key, state FROM glossary_embedding_set"))
    assert st == {_key(sha_a): "retired", _key(sha_b): "active"}
    # 되돌리기: 대상을 명시해 a 로
    assert _run(url, "rollback", "--set-key", _key(sha_b), "--to", _key(sha_a)) == 0
    assert dict(_q(url, "SELECT set_key, state FROM glossary_embedding_set")) == {_key(sha_a): "active", _key(sha_b): "retired"}
    # active 가 아닌 세트는 되돌리지 않는다
    assert _run(url, "rollback", "--set-key", _key(sha_b), "--to", "none") == 1
    # 활성 없음으로
    assert _run(url, "rollback", "--set-key", _key(sha_a), "--to", "none") == 0
    assert _q(url, "SELECT count(*) FROM glossary_embedding_set WHERE state = 'active'") == [(0,)]
    assert _q(url, "SELECT count(*) FROM glossary_embedding") == [(14,)]  # 두 세트 × (행 3 + 대안 4) — 행은 지우지 않는다


def test_rollback_target_must_be_explicit_retired_set(db, tmp_path, capsys):
    url, x = db
    a, sha_a = _npz(tmp_path, x, seed=1, name="a.npz")
    b, sha_b = _npz(tmp_path, x, seed=2, name="b.npz")
    assert _load(url, a, sha_a, x) == 0 and _run(url, "activate", "--set-key", _key(sha_a)) == 0
    assert _load(url, b, sha_b, x) == 0  # b 는 staged
    snap = _state(url)
    with pytest.raises(SystemExit):          # 대상 미지정 — 추측하지 않고 사용법 오류
        _run(url, "rollback", "--set-key", _key(sha_a))
    capsys.readouterr()
    assert _run(url, "rollback", "--set-key", _key(sha_a), "--to", _key(sha_b)) == 1   # staged 는 대상 아님(activate 로)
    assert _run(url, "rollback", "--set-key", _key(sha_a), "--to", "없는세트") == 1
    assert _run(url, "rollback", "--set-key", _key(sha_a), "--to", _key(sha_a)) == 1   # 자기 자신
    out = capsys.readouterr().out
    assert "되돌릴 수 있는 세트 없음(--to none 만 가능)" in out   # 후보 없음
    assert _state(url) == snap
    assert _run(url, "rollback", "--set-key", _key(sha_a), "--to", "none") == 0
    assert _q(url, "SELECT count(*) FROM glossary_embedding_set WHERE state = 'active'") == [(0,)]


def test_repeated_switch_reactivation_and_several_candidates(db, tmp_path, capsys):
    url, x = db
    keys = []
    for i, seed in enumerate((1, 2, 3)):
        p, sha = _npz(tmp_path, x, seed=seed, name=f"s{i}.npz")
        assert _load(url, p, sha, x) == 0
        keys.append(_key(sha))
    A, B, C = keys
    st = lambda: dict(_q(url, "SELECT set_key, state FROM glossary_embedding_set"))  # noqa: E731
    for k in (A, B, C):                                     # A → B → C 반복 전환
        assert _run(url, "activate", "--set-key", k) == 0
    assert st() == {A: "retired", B: "retired", C: "active"}
    # 후보가 둘(A · B) — 고르지 않는다. 잘못 고르면(staged 아님 · 존재) 그 대상으로만 간다
    assert _run(url, "rollback", "--set-key", C, "--to", A) == 0     # B 를 건너뛰고 A 로(명시)
    assert st() == {A: "active", B: "retired", C: "retired"}
    assert _run(url, "activate", "--set-key", C) == 0                 # retired → 재활성화(activate · 대응 검사 다시)
    assert _run(url, "rollback", "--set-key", C, "--to", B) == 0
    assert st() == {A: "retired", B: "active", C: "retired"}
    assert _q(url, "SELECT count(*) FROM glossary_embedding_set WHERE state = 'retired' AND (retired_at IS NULL OR activated_at IS NULL)") == [(0,)]
    assert _q(url, "SELECT count(*) FROM glossary_embedding_set WHERE state = 'active' AND retired_at IS NOT NULL") == [(0,)]
    assert _q(url, "SELECT count(*) FROM glossary_embedding") == [(21,)]   # 세 세트 × 7 — 지우지 않는다


# ── 잘못된 입력: 종료 1 · 세트 · 벡터 · 활성 그대로 ───────────────────────────

BAD = [  # (이름, 변형, 그 경우에 나와야 할 검사 메시지 조각 — 다른 이유로 종료 1 이 되면 실패하게)
    ("배열 하나 없음", lambda a, m: a.pop("src_version"), "배열 이름이 다르다(없음 ['src_version']"),
    ("배열 하나 더 있음", lambda a, m: a.__setitem__("extra", np.array([1])), "남음 ['extra']"),
    ("manifest input.sha256 다름", lambda a, m: m["input"].__setitem__("sha256", "0" * 64), "manifest input.sha256 = '0000"),
    ("manifest dim 다름", lambda a, m: m["model"].__setitem__("dim", 768), "manifest model.dim = 768"),
    ("manifest 규칙 판 다름", lambda a, m: m["search_text_rule"].__setitem__("version", "R2"), "manifest search_text_rule.version = 'R2'"),
    ("manifest 건수 다름", lambda a, m: m["counts"].__setitem__("rows", 4), "manifest 건수(rows 4"),
    ("manifest artifact 형식", lambda a, m: m.__setitem__("artifact", "other"), "manifest artifact 형식 'other'"),
    ("벡터 dtype float64", lambda a, m: a.__setitem__("row_vectors", a["row_vectors"].astype(np.float64)), "row_vectors 형태 (3, 1024)/float64"),
    ("벡터 차원 다름", lambda a, m: a.__setitem__("alt_vectors", a["alt_vectors"][:, :512].copy()), "alt_vectors 형태 (4, 512)"),
    ("NaN", lambda a, m: a["row_vectors"].__setitem__((0, 0), np.nan), "row_vectors 에 NaN/Inf"),
    ("norm 벗어남", lambda a, m: a.__setitem__("alt_vectors", a["alt_vectors"] * np.float32(1.1)), "alt_vectors L2 norm 이 1 에서"),
    ("row_id 중복", lambda a, m: (a["row_id"].__setitem__(2, "GL-M001"), a["src_id"].__setitem__(2, "GL-M001")), "- row_id 중복"),
    ("row_id ≠ src_id", lambda a, m: a["src_id"].__setitem__(0, "GL-M009"), "row_id 와 src_id 순서 · 값이 다르다"),
    ("대안 번호 빔", lambda a, m: a["alt_no"].__setitem__(1, 3), "GL-M001:alt_no"),
    ("대안 중복", lambda a, m: (a["alt_no"].__setitem__(1, 1),), "(alt_id, alt_no) 중복"),
    ("규칙 결과와 다른 row_text", lambda a, m: a.__setitem__("row_text", np.array(["콜라겐 생성 / 콜라겐 보존", "피부 보습(설명 메모)", "탄력/윤기 개선"])),
     "GL-M002:row_text"),
    ("규칙 결과와 다른 alt_text", lambda a, m: a["alt_text"].__setitem__(0, "콜라겐"), "GL-M001:alt_text"),
    ("src_version 정수 아님", lambda a, m: a.__setitem__("src_version", np.array(["1", "x", "5"])), "src_version 정수 아님 'x'"),
    ("엑셀과 version 다름", lambda a, m: a.__setitem__("src_version", np.array(["1", "4", "6"])),
     "xlsx 와 NPZ 원문 · 분류 · version 이 다른 행 1개 ['GL-M003']"),
    ("엑셀과 원문 다름", lambda a, m: a.__setitem__("src_source_ko", np.array(["콜라겐 생성 / 콜라겐 보존", "피부 보습(설명 메모)", "탄력/윤기 개선 （참고） "])),
     "xlsx 와 NPZ 원문 · 분류 · version 이 다른 행 1개 ['GL-M003']"),
]


@pytest.mark.parametrize("name,mutate,needle", BAD, ids=[b[0] for b in BAD])
def test_bad_input_changes_nothing(db, tmp_path, capsys, name, mutate, needle):
    url, x = db
    good, gsha = _npz(tmp_path, x, name="good.npz")
    assert _load(url, good, gsha, x) == 0 and _run(url, "activate", "--set-key", _key(gsha)) == 0
    snap = _state(url)
    capsys.readouterr()
    bad, bsha = _npz(tmp_path, x, seed=9, name="bad.npz", mutate=mutate)
    for mode in ("load", "plan"):
        rc = _load(url, bad, bsha, x, mode)
        out = capsys.readouterr().out
        assert rc == 1, out
        assert needle in out, out                       # 의도한 검사에서 걸렸는지(다른 이유의 종료 1 이 아님)
        assert "결과: 실패 — 검사 불일치" in out, out
    assert _state(url) == snap


def test_sha_mismatch_and_pickle_and_missing_file(db, tmp_path):
    url, x = db
    good, gsha = _npz(tmp_path, x)
    assert _load(url, good, "0" * 64, x) == 1
    obj = tmp_path / "obj.npz"
    a = _arrays(SRC)
    a["manifest"] = np.array({"x": 1}, dtype=object)
    np.savez(obj, **a)
    import hashlib
    assert _load(url, obj, hashlib.sha256(obj.read_bytes()).hexdigest(), x) == 1
    assert _load(url, tmp_path / "없음.npz", gsha, x) == 2
    assert _state(url) == ([], [])


def test_xlsx_id_set_differs(db, tmp_path):
    url, x = db
    other = _xlsx(tmp_path, _rows() + [base_row("phrase", 4, source_ko="새 문구", internal_category="G04", version=1)], name="o.xlsx")
    npz, sha = _npz(tmp_path, other)  # manifest 는 other 해시 · 배열은 3행
    assert _load(url, npz, sha, other) == 1
    assert _state(url) == ([], [])


@pytest.mark.parametrize("sql,needle", [
    ("UPDATE glossary SET version = 9 WHERE external_id = 'GL-M002'", "② version"),
    ("UPDATE glossary SET term_ko = term_ko || '!' WHERE external_id = 'GL-M002'", "③ 내용"),
    ("UPDATE glossary SET internal_category = 'G09' WHERE external_id = 'GL-M002'", "③ 내용"),
    ("UPDATE glossary SET retired_at = now() WHERE external_id = 'GL-M003'", "① 고아"),
    ("DELETE FROM glossary WHERE external_id = 'GL-M003'", "① 고아"),
    ("INSERT INTO glossary (external_id, term_ko, term_target, target_lang, internal_category, enforcement, term_kind, version) "
     "VALUES ('GL-M004', '추가', 'add', 'en', 'G04', 'reference', 'marketing', 1)", "④ 누락"),
])
def test_db_mismatch_blocks_load_and_activate(db, tmp_path, capsys, sql, needle):
    url, x = db
    a, sha_a = _npz(tmp_path, x, seed=1, name="a.npz")
    b, sha_b = _npz(tmp_path, x, seed=2, name="b.npz")
    assert _load(url, a, sha_a, x) == 0 and _run(url, "activate", "--set-key", _key(sha_a)) == 0
    assert _load(url, b, sha_b, x) == 0  # b 는 staged 까지
    snap = _state(url)
    capsys.readouterr()
    _q(url, sql)
    assert _load(url, b, sha_b, x, "plan") == 1
    assert _run(url, "activate", "--set-key", _key(sha_b)) == 1   # 적재 뒤 glossary 가 바뀌었으면 전환하지 않는다
    out = capsys.readouterr().out
    assert needle in out
    assert _state(url) == snap  # a active 그대로 · b staged 그대로
    c, sha_c = _npz(tmp_path, x, seed=3, name="c.npz")
    assert _load(url, c, sha_c, x) == 1
    assert _state(url) == snap


def test_rollback_to_previous_refused_when_previous_no_longer_matches(db, tmp_path):
    url, x = db
    a, sha_a = _npz(tmp_path, x, seed=1, name="a.npz")
    assert _load(url, a, sha_a, x) == 0 and _run(url, "activate", "--set-key", _key(sha_a)) == 0
    # 텍스트 판이 올라가 a 와 맞지 않게 되고, 새 판에 맞는 b 가 활성된 뒤
    _q(url, "UPDATE glossary SET version = 6 WHERE external_id = 'GL-M003'")
    src = [s if s[0] != 3 else (3, s[1], s[2], 6) for s in SRC]
    rows = [base_row("phrase", n, source_ko=s, internal_category=c, version=v) for n, s, c, v in src]
    x2 = _xlsx(tmp_path, rows, name="p2.xlsx")
    arr = _arrays(src, seed=2)
    b, sha_b = _npz(tmp_path, x2, name="b.npz", arrays=arr, manifest=_manifest(x2, arr))
    assert _load(url, b, sha_b, x2) == 0 and _run(url, "activate", "--set-key", _key(sha_b)) == 0
    snap = _state(url)
    assert _run(url, "rollback", "--set-key", _key(sha_b), "--to", _key(sha_a)) == 1  # 대상 a 는 지금 glossary 와 대응하지 않는다
    assert _state(url) == snap
    assert _run(url, "activate", "--set-key", _key(sha_a)) == 1   # activate 로 재활성화해도 같은 검사로 막힌다
    assert _state(url) == snap
    assert _run(url, "rollback", "--set-key", _key(sha_b), "--to", "none") == 0
    assert _q(url, "SELECT count(*) FROM glossary_embedding_set WHERE state = 'active'") == [(0,)]


# ── 중간 실패 · 재실행 ───────────────────────────────────────────────────────

def test_db_rejection_mid_insert_rolls_back_then_rerun_succeeds(db, tmp_path, monkeypatch, capsys):
    url, x = db
    npz, sha = _npz(tmp_path, x)
    real = gel._vec_text
    calls = {"n": 0}

    def broken(v):
        calls["n"] += 1
        return real(v) if calls["n"] < 6 else "[1,2,3]"  # 6번째 벡터부터 차원이 틀려 DB 가 거부

    monkeypatch.setattr(gel, "_vec_text", broken)
    assert _load(url, npz, sha, x) == 1
    assert "DB 가 거부" in capsys.readouterr().out
    assert _state(url) == ([], [])  # 세트 행도 남지 않는다(한 트랜잭션)
    monkeypatch.setattr(gel, "_vec_text", real)
    assert _load(url, npz, sha, x) == 0
    assert dict(_q(url, "SELECT kind, count(*) FROM glossary_embedding GROUP BY kind")) == {"row": 3, "alt": 4}


def test_post_load_verification_failure_rolls_back(db, tmp_path, monkeypatch):
    url, x = db
    npz, sha = _npz(tmp_path, x)
    monkeypatch.setattr(gel, "_verify_stored", lambda conn, set_id, b: ["모의 불일치"])
    assert _load(url, npz, sha, x) == 1
    assert _state(url) == ([], [])


def test_same_npz_under_other_key_and_key_conflict(db, tmp_path):
    url, x = db
    a, sha_a = _npz(tmp_path, x, seed=1, name="a.npz")
    b, sha_b = _npz(tmp_path, x, seed=2, name="b.npz")
    assert _load(url, a, sha_a, x, "load", "--set-key", "k1") == 0
    snap = _state(url)
    assert _load(url, a, sha_a, x, "load", "--set-key", "k2") == 1   # 같은 NPZ 를 다른 이름으로 또 넣지 않는다
    assert _load(url, b, sha_b, x, "load", "--set-key", "k1") == 1   # 같은 이름에 다른 NPZ
    assert _state(url) == snap


def test_tampered_stored_set_detected_on_rerun_and_activate(db, tmp_path, capsys):
    url, x = db
    npz, sha = _npz(tmp_path, x)
    assert _load(url, npz, sha, x) == 0
    _q(url, "UPDATE glossary_embedding SET text = text || '?' WHERE external_id = 'GL-M001' AND kind = 'row'")
    assert _load(url, npz, sha, x) == 1   # 이미 있는 같은 NPZ 세트가 파일과 다르다
    _q(url, "DELETE FROM glossary_embedding WHERE external_id = 'GL-M001' AND kind = 'alt' AND alt_no = 2")
    assert _run(url, "activate", "--set-key", _key(sha)) == 1   # 건수 기록과 행이 다르면 전환하지 않는다
    assert _q(url, "SELECT state FROM glossary_embedding_set") == [("staged",)]


def test_environment_errors(tmp_path, mdb, monkeypatch, capsys):
    """종료 코드 문서(deploy/glossary-embedding-load.md 2절)의 경우를 실제로 본다 — 각 경우 의도한 메시지까지."""
    with _database(extension=True, revision="0018") as url:
        x = _xlsx(tmp_path)
        npz, sha = _npz(tmp_path, x)
        capsys.readouterr()
        assert _load(url, npz, sha, x, "plan") == 2   # 0019 표 없음
        assert "표 glossary_embedding_set 없음" in capsys.readouterr().out
        assert _run(url, "plan", "--npz", "a", "--expect-sha256", "XYZ", "--xlsx", "b") == 2  # 표 확인이 파일 검사보다 먼저
        assert "표 glossary_embedding_set 없음" in capsys.readouterr().out
    # DATABASE_URL 없음: 인자도 빈 값 · 환경 변수도 없음(다른 시험이 남긴 값에 기대지 않게 지운다)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert gel.main(["plan", "--npz", "a", "--expect-sha256", "0" * 64, "--xlsx", "b"], database_url="") == 2
    assert "DATABASE_URL 환경변수가 없음" in capsys.readouterr().out
    # 스키마가 있는 DB 에서: --expect-sha256 형식 오류 = 검사 실패 1, 없는 입력 파일 = 환경 2
    assert _run(mdb, "plan", "--npz", "a", "--expect-sha256", "XYZ", "--xlsx", "b") == 1
    assert "--expect-sha256 는 소문자 16진수 64자" in capsys.readouterr().out
    assert _run(mdb, "plan", "--npz", str(tmp_path / "없음.npz"), "--expect-sha256", "0" * 64, "--xlsx", "b") == 2
    assert "입력 파일을 읽을 수 없음(FileNotFoundError)" in capsys.readouterr().out
    # DB 접속 실패는 도구가 잡지 않는다(traceback · CLI 종료 1) — 메시지에 host · port 가 찍힌다(문서에 적은 사실)
    with pytest.raises(OperationalError) as ei:
        gel.main(["activate", "--set-key", "k"], database_url="postgresql+psycopg://u:secret-pw@127.0.0.1:1/x")
    assert '"127.0.0.1", port 1' in str(ei.value) and "secret-pw" not in str(ei.value)


# ── 동시 실행 · 잠금(두 연결, 결정적 대기 — pg_locks 로 「기다리는 중」을 확인한 뒤 진행) ──────────────

def _named(url, app):
    return make_url(url).update_query_dict({"application_name": app}).render_as_string(hide_password=False)


def _rel_locks(eng, app):
    """application_name 이 app 인 접속의 표 잠금 [(표, mode, granted)]."""
    with eng.connect() as c:
        return c.execute(text(
            "SELECT l.relation::regclass::text, l.mode, l.granted FROM pg_locks l JOIN pg_stat_activity a ON a.pid = l.pid "
            "WHERE a.application_name = :a AND l.locktype = 'relation' AND l.database = "
            "(SELECT oid FROM pg_database WHERE datname = current_database())"), {"a": app}).all()


def _wait_until(pred, what, timeout=30.0):
    """조건이 참이 될 때까지 짧게 다시 본다(순서를 sleep 에 맡기지 않음 — 조건을 확인한 뒤에만 다음 단계로)."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        v = pred()
        if v:
            return v
        time.sleep(0.02)
    raise AssertionError(f"{timeout}s 안에 {what} 를 보지 못함")


def _waiting_on(eng, app):
    return [r for r in _rel_locks(eng, app) if not r[2]]


def _alembic_proc(url, *args):
    """실제 `alembic` CLI 서브프로세스(application_name px_down) — env.py 가 한 트랜잭션으로 돈다."""
    return subprocess.Popen([sys.executable, "-m", "alembic", "-c", str(ROOT / "alembic.ini"), *args], cwd=str(ROOT),
                            env={**os.environ, "DATABASE_URL": _named(url, "px_down")},
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")


def _thread_run(fn):
    res: dict = {}

    def run():
        try:
            res["rc"] = fn()
        except BaseException as e:  # noqa: BLE001 — 주 스레드에서 단언
            res["exc"] = e

    t = threading.Thread(target=run, daemon=True)
    t.start()
    return t, res


def _paused_load(monkeypatch, url, npz, sha, x):
    """load 를 스레드에서 돌리되 세트 · 벡터 INSERT 직후(커밋 전 — glossary SHARE · 세트 표 SHARE ROW EXCLUSIVE 보유 중) 멈춘다."""
    inserted, release = threading.Event(), threading.Event()
    real = gel._insert_bundle

    def paused(conn, b, key):
        sid = real(conn, b, key)
        inserted.set()
        assert release.wait(60), "release 가 오지 않음"
        return sid

    monkeypatch.setattr(gel, "_insert_bundle", paused)
    t, res = _thread_run(lambda: _load(_named(url, "px_load"), npz, sha, x))
    assert inserted.wait(60), res
    return t, release, res


def _prepared(tmp_path, url):
    x = _xlsx(tmp_path)
    assert glossary_ingest.main(["load", "--phrase", str(x)], database_url=url) == 0
    npz, sha = _npz(tmp_path, x)
    return x, npz, sha


def test_0019_downgrade_waits_for_inflight_load_then_refuses(tmp_path, monkeypatch):
    """B(load)가 먼저: 세트 · 벡터를 넣고 커밋 전에 멈춘 동안 A(실제 `alembic downgrade 0018` 서브프로세스)를 시작한다.
    A 는 사전 확인 전 잠금에서 기다리고(pg_locks 로 확인), B 가 커밋한 뒤 그 세트를 세어 「0019 downgrade 중단」으로 멈춘다.
    (사전 확인 전에 잠그지 않던 판은 B 의 미커밋 행을 0 으로 세고, DROP 이 B 의 커밋을 기다렸다가 그 적재분을 지웠다.)"""
    with _database(extension=True) as url:
        x, npz, sha = _prepared(tmp_path, url)
        eng = create_engine(url)
        proc = None
        try:
            t, release, res = _paused_load(monkeypatch, url, npz, sha, x)
            try:
                proc = _alembic_proc(url, "downgrade", "0018")
                # 여기서 세트 표를 따로 조회하지 않는다 — A 의 대기 중인 ACCESS EXCLUSIVE 뒤에 줄 서서 B 해제 전에 막히므로.
                waiting = _wait_until(lambda: _waiting_on(eng, "px_down"), "downgrade 의 잠금 대기")
            finally:
                release.set()
            t.join(60)
            assert res.get("rc") == 0, res
            out, err = proc.communicate(timeout=120)
        finally:
            if proc is not None and proc.poll() is None:
                proc.kill()
            eng.dispose()
        assert proc.returncode != 0, out + err
        assert "0019 downgrade 중단 - 임베딩 세트 1행이 있다" in err, err
        assert _q(url, "SELECT version_num FROM alembic_version") == [(_head(),)]
        assert _q(url, "SELECT set_key, state FROM glossary_embedding_set") == [(_key(sha), "staged")]
        assert _q(url, "SELECT count(*) FROM glossary_embedding") == [(7,)]
        # 결과 단언 뒤에 대기 지점: 사전 확인 전의 세트 표 잠금(잠그지 않던 판은 0 을 센 뒤 DROP 의 벡터 표 잠금에서 기다렸다)
        assert waiting == [("glossary_embedding_set", "AccessExclusiveLock", False)], waiting


def test_0019_downgrade_locks_before_check_and_new_load_waits(tmp_path):
    """A(downgrade)가 먼저: 연결 C 가 벡터 표를 ACCESS SHARE 로 잡아, A 가 「세트 표 잠금 획득 · 벡터 표 잠금 대기(사전 확인 전)」에 머물게 한다.
    그 상태에서 A 가 세트 표 ACCESS EXCLUSIVE 를 **이미 쥐고 있음**을 pg_locks 로 단언하고(잠그지 않던 판은 여기서 AccessShare 만 쥔다),
    B(load)를 시작해 B 가 세트 표 잠금에서 기다림을 확인한 뒤 C 를 놓는다 → A 는 세트 0 을 확인하고 두 표를 지우고 커밋(종료 0),
    B 는 표가 사라져 DB 거부(종료 1)로 끝난다 — B 의 세트는 커밋되지 않으므로 「확인 뒤 생긴 세트가 지워지는」 일이 없다.
    주의: A 의 lock_timeout 은 5s — C 를 쥔 뒤 B 대기 확인 · 해제까지 그 안에 끝난다(합성 입력, 수백 ms)."""
    with _database(extension=True) as url:
        x, npz, sha = _prepared(tmp_path, url)
        eng = create_engine(url)
        holder = eng.connect()
        proc = t = None
        res: dict = {}
        try:
            tr = holder.begin()
            holder.execute(text("LOCK TABLE glossary_embedding IN ACCESS SHARE MODE"))
            proc = _alembic_proc(url, "downgrade", "0018")
            waiting = _wait_until(lambda: _waiting_on(eng, "px_down"), "downgrade 의 벡터 표 잠금 대기")
            assert waiting == [("glossary_embedding", "AccessExclusiveLock", False)], waiting
            held = {(r[0], r[1]) for r in _rel_locks(eng, "px_down") if r[2]}
            assert ("glossary_embedding_set", "AccessExclusiveLock") in held, held   # 사전 확인 전에 세트 표를 쥐었다
            t, res = _thread_run(lambda: _load(_named(url, "px_load"), npz, sha, x))
            b_wait = _wait_until(lambda: _waiting_on(eng, "px_load"), "load 의 세트 표 잠금 대기")
            assert b_wait == [("glossary_embedding_set", "ShareRowExclusiveLock", False)], b_wait
            tr.rollback()
            out, err = proc.communicate(timeout=120)
            t.join(60)
        finally:
            holder.close()
            if proc is not None and proc.poll() is None:
                proc.kill()
            eng.dispose()
        assert proc.returncode == 0, out + err
        assert res.get("rc") == 1, res
        assert _q(url, "SELECT version_num FROM alembic_version") == [("0018",)]
        assert not {"glossary_embedding_set", "glossary_embedding"} & _tables(url)


def test_load_in_progress_blocks_glossary_writes_but_not_reads(tmp_path, monkeypatch, mdb):
    """적재 트랜잭션이 커밋 전인 동안 glossary 쓰기는 기다린다(SHARE 잠금 — 짧은 lock_timeout 으로 결정적으로 확인), 읽기는 된다."""
    _q(mdb, "DELETE FROM glossary_embedding; DELETE FROM glossary_embedding_set; DELETE FROM glossary")
    x, npz, sha = _prepared(tmp_path, mdb)
    eng = create_engine(mdb)
    try:
        t, release, res = _paused_load(monkeypatch, mdb, npz, sha, x)
        try:
            with eng.connect() as c:
                assert c.execute(text("SELECT count(*) FROM glossary")).scalar() == 3      # 읽기는 된다
                c.execute(text("SET lock_timeout = '300ms'"))
                with pytest.raises(OperationalError, match="lock timeout"):
                    c.execute(text("UPDATE glossary SET version = version WHERE external_id = 'GL-M001'"))
                c.rollback()
        finally:
            release.set()
        t.join(60)
    finally:
        eng.dispose()
    assert res.get("rc") == 0, res
    assert _q(mdb, "SELECT count(*) FROM glossary_embedding") == [(7,)]
    _q(mdb, "UPDATE glossary SET version = version WHERE external_id = 'GL-M001'")  # 커밋 뒤에는 바로 된다


# ── 실제 v5 NPZ(선택 · 읽기만) ─────────────────────────────────────────────────

REAL = (os.getenv("PIXLATE_TEST_EMBED_NPZ"), os.getenv("PIXLATE_TEST_EMBED_XLSX"), os.getenv("PIXLATE_TEST_EMBED_SHA256"))


@pytest.mark.skipif(not all(REAL), reason="실제 NPZ 시험 변수 없음")
def test_real_v5_npz_end_to_end(mdb, capsys):
    npz, xlsx, sha = REAL
    _q(mdb, "DELETE FROM glossary_embedding; DELETE FROM glossary_embedding_set; DELETE FROM glossary")
    assert glossary_ingest.main(["load", "--phrase", xlsx], database_url=mdb) == 0
    assert _run(mdb, "plan", "--npz", npz, "--expect-sha256", sha, "--xlsx", xlsx) == 0
    assert _run(mdb, "load", "--npz", npz, "--expect-sha256", sha, "--xlsx", xlsx) == 0
    key = _q(mdb, "SELECT set_key FROM glossary_embedding_set")[0][0]
    assert key == f"glossary_phrase_v5_embedding@{sha[:8]}"
    assert _run(mdb, "activate", "--set-key", key) == 0
    assert dict(_q(mdb, "SELECT kind, count(*) FROM glossary_embedding GROUP BY kind")) == {"row": 552, "alt": 832}
    assert _q(mdb, "SELECT count(DISTINCT external_id) FROM glossary_embedding") == [(552,)]
    ids_db = {r[0] for r in _q(mdb, "SELECT external_id FROM glossary WHERE external_id LIKE 'GL-M%' AND retired_at IS NULL")}
    ids_emb = {r[0] for r in _q(mdb, "SELECT DISTINCT external_id FROM glossary_embedding")}
    assert ids_db == ids_emb
    # 실제 조회: 행 벡터 몇 개로 행 집합 최근접 → 자기 자신(같은 문자열 행이 겹치면 거리 0 공동 — 1위 거리만 본다)
    for eid in ("GL-M01076", sorted(ids_emb)[0], sorted(ids_emb)[-1]):
        top = _q(mdb, "SELECT external_id, embedding <=> (SELECT embedding FROM glossary_embedding WHERE external_id = :e AND kind = 'row') d "
                      "FROM glossary_embedding WHERE kind = 'row' ORDER BY d, external_id LIMIT 3", e=eid)
        assert abs(top[0][1]) < 1e-6 and eid in [t[0] for t in top if abs(t[1]) < 1e-6]
    # 저장 벡터 = NPZ(전부 비트 그대로) — 도구 적재 후 검증과 별개로 한 번 더
    with np.load(npz, allow_pickle=False) as z:
        rid, rv = z["row_id"].tolist(), z["row_vectors"]
    got = dict(_q(mdb, "SELECT external_id, embedding::text FROM glossary_embedding WHERE kind = 'row'"))
    assert all(np.array_equal(gel._parse_vec(got[e]).view(np.uint32), rv[i].view(np.uint32)) for i, e in enumerate(rid))
