"""용어집 문구 임베딩(NPZ) 검증 · 적재 · 활성 전환 · 되돌리기 CLI. 검색 · 번역 공급 연결은 하지 않는다(적재만).

    python -m app.glossary_embedding_load plan     --npz V.npz --expect-sha256 <64자> --xlsx P.xlsx   # 검사만, DB 에 쓰지 않음
    python -m app.glossary_embedding_load load     --npz V.npz --expect-sha256 <64자> --xlsx P.xlsx   # 검사 통과 시 staged 세트 적재
    python -m app.glossary_embedding_load activate --set-key K                                         # 대응 검사 다시 → active 전환
    python -m app.glossary_embedding_load rollback --set-key K --to <retired 세트 set_key|none>          # 활성 세트 되돌리기(대상 명시)

근거: 3차 통합 기록 §9-4 · §12-4 · §15-3, BE 설계 초안(임베딩-P1P5 …) 1-2 · 1-3 · 1-4. 마이그레이션 0019.
입력 파일(NPZ · 적재본 xlsx)은 읽기만 한다(allow_pickle=False). DB 접속은 DATABASE_URL. 벡터 값 · DATABASE_URL 은 출력하지 않는다
(단 DB 접속 실패는 잡지 않아 traceback 이 나고, 그 SQLAlchemy/psycopg 메시지에 접속 host · port 가 찍힌다 — 아래 종료 코드).

검사(하나라도 실패하면 아무것도 쓰지 않는다 — 종료 1):
  1 파일   NPZ sha256 = --expect-sha256 · 배열 이름 집합 · manifest JSON(artifact · input.sha256 = xlsx sha256 · 모델 · revision ·
           dim 1024 · L2 · 규칙 판 · 건수)
  2 배열   shape · dtype · NaN/Inf 없음 · L2 norm ≈ 1 · row_id 중복 없음 · row_id = src_id · (alt_id, alt_no) 중복 없음 ·
           alt_no 가 행마다 1..k · src_version 정수 · 규칙 R1 을 다시 적용한 결과 = row_text · alt_text
  2b 엑셀  적재본 문구 시트(app.glossary_ingest 검증 그대로)의 적재 대상 ID 집합 = NPZ 행 ID 집합, 행마다 source_ko · 분류 · version 일치
  3 DB     (설계 1-2 ①~④) ① 고아(NPZ 행이 glossary 에 없거나 활성 아님) ② version 불일치 ③ 내용 불일치(term_ko · internal_category)
           ④ 누락(활성 GL-M 행 중 NPZ 에 없는 것) — 모두 0
적재(load): 세트 1행(staged) + 벡터(행 + 대안)를 한 트랜잭션으로 넣고, 같은 트랜잭션에서 다시 읽어 건수 · ID 집합 · 텍스트 · 벡터
           (float32 비트 그대로) · DB 대응 검사를 확인한 뒤에만 커밋한다. 같은 NPZ(같은 sha256)가 이미 있으면 무변경(재실행 안전).
활성(activate): glossary · 세트 표 쓰기를 막는 잠금 뒤 대응 검사(3)를 그 세트의 DB 행으로 다시 하고, 통과하면 기존 active → retired,
           이 세트 → active. 활성 세트는 DB 부분 UNIQUE 로 하나뿐이다.
되돌리기(rollback): --set-key 가 지금 active 여야 하고, 대상은 --to 로 **사람이 지정**한다(retired 세트 하나 또는 none).
           이전 세트를 시각 · 순서로 추측하지 않는다. 대상이 retired 가 아니거나(staged 는 activate) 대응 검사 · 건수가 어긋나면 바꾸지 않는다.
           행은 지우지 않는다. 대기 · 폐기 세트를 지우는 명령은 없다(삭제는 이 도구 범위 밖).
           (세트 규칙 · 해시 계산은 deploy/glossary-embedding-load.md)
종료 코드(실제 동작 — deploy/glossary-embedding-load.md 2절):
  0 성공(무변경 재실행 포함)
  1 검사 실패(--expect-sha256 형식 오류 · sha256 불일치 · NPZ 읽기 불가 포함) · 트랜잭션 안의 DB 거부(값 길이 초과 · lock_timeout 등, 롤백)
    · DB 접속 실패(engine.connect 의 OperationalError 를 잡지 않음 → traceback, 파이썬 기본 종료 1)
  2 사용법(argparse) · DATABASE_URL 없음(빈 값 포함) · 스키마 · 확장 없음 · 입력 파일 없음/읽기 불가(OSError)
  검사 순서: 접속 → 확장 · 표 확인 → 파일 검사. 그래서 확장 · 표가 없으면 --expect-sha256 형식 오류 · 없는 파일도 2(환경)로 먼저 끝난다.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import unicodedata
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Optional

import numpy as np
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import DBAPIError

from app import manifest as mf

DIM = 1024
RULE_VERSION = "R1-2026-11-04"  # 이 도구가 다시 적용할 수 있는 검색용 표현 규칙(생성 코드 embed_glossary_v3.py 와 같은 식)
NORM_TOL = 1e-3
ID_RE = re.compile(r"^GL-M[0-9]+$")
ARTIFACT_RE = re.compile(r"^glossary_phrase_v[0-9]+_embedding$")
NPZ_KEYS = {"alt_id", "alt_no", "alt_text", "alt_vectors", "manifest", "row_id", "row_text", "row_vectors",
            "src_id", "src_internal_category", "src_source_ko", "src_version"}
# pgvector 의존(이 파일): VECTOR_SQL · _vec_text(텍스트 입력 형식) · _require_schema(pg_extension) · _verify_stored(embedding::text
# → _parse_vec). 0019 쪽은 확장 가드 · vector(1024) 열 형 — 전체 목록은 0019 머리말
VECTOR_SQL = "CAST(:embedding AS vector)"


class EnvProblem(Exception):
    """스키마 · 확장 · 입력 파일 접근 문제(종료 2) — 검사 불일치(종료 1)와 구분한다."""


class CheckFailed(Exception):
    def __init__(self, problems: list[str]):
        super().__init__("; ".join(problems[:3]))
        self.problems = problems


# ── 규칙 R1(생성 코드와 같은 식 — 결과 대조용) ────────────────────────────────

def _norm(t: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", t)).strip()


def search_text(source_ko: str) -> str:
    s = re.sub(r"[(（][^()（）]*[)）]", "", _norm(source_ko))
    return _norm(s)


def alternatives(row_text: str) -> list[str]:
    return [p for p in (_norm(x) for x in re.split(r"\s+/\s+", row_text)) if p]


def source_sha256(term_ko: str, internal_category: Optional[str]) -> str:
    """임베딩 입력에 쓰인 원문 열만(설계 1-3): term_ko(= NPZ src_source_ko, 바이트 그대로) + internal_category 의 JCS SHA-256."""
    return mf.fingerprint({"internal_category": internal_category, "term_ko": term_ko})


# ── 파일 · 배열 검사 ─────────────────────────────────────────────────────────

@dataclass
class Bundle:
    npz_sha256: str
    manifest: dict
    manifest_raw: str
    rows: list[dict] = field(default_factory=list)   # external_id · text · version · term_ko · internal_category · vector
    alts: list[dict] = field(default_factory=list)   # external_id · alt_no · text · vector

    @property
    def artifact(self) -> str:
        return self.manifest["artifact"]

    def default_set_key(self) -> str:
        return f"{self.artifact}@{self.npz_sha256[:8]}"


def _sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _get(d: dict, dotted: str) -> Any:
    cur: Any = d
    for k in dotted.split("."):
        if not isinstance(cur, dict) or k not in cur:
            return None
        cur = cur[k]
    return cur


def read_bundle(npz_path: str, expect_sha256: str, xlsx_path: str) -> Bundle:
    p: list[str] = []
    if not re.fullmatch(r"[0-9a-f]{64}", expect_sha256 or ""):
        raise CheckFailed(["--expect-sha256 는 소문자 16진수 64자"])
    sha = _sha256_file(npz_path)
    if sha != expect_sha256:
        raise CheckFailed([f"NPZ sha256 불일치(파일 {sha[:16]}… ≠ 기대 {expect_sha256[:16]}…)"])
    try:
        with np.load(npz_path, allow_pickle=False) as z:
            keys = set(z.files)
            if keys != NPZ_KEYS:
                raise CheckFailed([f"배열 이름이 다르다(없음 {sorted(NPZ_KEYS - keys)} · 남음 {sorted(keys - NPZ_KEYS)})"])
            a = {k: z[k] for k in keys}
    except CheckFailed:
        raise
    except Exception as e:  # noqa: BLE001 — 파일 손상 · pickle 배열 등
        raise CheckFailed([f"NPZ 를 읽을 수 없음({type(e).__name__})"]) from e

    # manifest
    m_arr = a["manifest"]
    if m_arr.shape != () or m_arr.dtype.kind != "U":
        raise CheckFailed(["manifest 가 0차원 문자열 배열이 아니다"])
    raw = m_arr.item()
    try:
        m = json.loads(raw)
    except ValueError:
        raise CheckFailed(["manifest JSON 을 읽을 수 없음"])
    if not isinstance(m, dict):
        raise CheckFailed(["manifest 가 JSON 객체가 아니다"])
    xsha = _sha256_file(xlsx_path)
    want = {
        "input.sha256": xsha, "model.dim": DIM, "model.normalize": "L2", "search_text_rule.version": RULE_VERSION,
    }
    for k, v in want.items():
        if _get(m, k) != v:
            p.append(f"manifest {k} = {_get(m, k)!r} (기대 {v!r})")
    if not ARTIFACT_RE.fullmatch(str(_get(m, "artifact"))):
        p.append(f"manifest artifact 형식 {_get(m, 'artifact')!r}")
    if not isinstance(_get(m, "model.name"), str) or not _get(m, "model.name"):
        p.append("manifest model.name 없음")
    if not re.fullmatch(r"[0-9a-f]{40}", str(_get(m, "model.revision"))):
        p.append("manifest model.revision 이 40자 16진수가 아니다")
    if not isinstance(_get(m, "model.max_seq_length"), int):
        p.append("manifest model.max_seq_length 없음")

    # 배열 형태
    n, k = a["row_id"].shape[0] if a["row_id"].ndim == 1 else -1, a["alt_id"].shape[0] if a["alt_id"].ndim == 1 else -1
    for name in ("row_id", "row_text", "src_id", "src_source_ko", "src_internal_category", "src_version"):
        if a[name].shape != (n,) or a[name].dtype.kind != "U":
            p.append(f"{name} 형태 {a[name].shape}/{a[name].dtype} (기대 ({n},) 문자열)")
    for name in ("alt_id", "alt_text"):
        if a[name].shape != (k,) or a[name].dtype.kind != "U":
            p.append(f"{name} 형태 {a[name].shape}/{a[name].dtype} (기대 ({k},) 문자열)")
    if a["alt_no"].shape != (k,) or a["alt_no"].dtype.kind not in "iu":
        p.append(f"alt_no 형태 {a['alt_no'].shape}/{a['alt_no'].dtype} (기대 ({k},) 정수)")
    for name, cnt in (("row_vectors", n), ("alt_vectors", k)):
        v = a[name]
        if v.shape != (cnt, DIM) or v.dtype != np.float32:
            p.append(f"{name} 형태 {v.shape}/{v.dtype} (기대 ({cnt}, {DIM}) float32)")
    if _get(m, "counts.rows") != n or _get(m, "counts.alternatives") != k:
        p.append(f"manifest 건수(rows {_get(m, 'counts.rows')} · alternatives {_get(m, 'counts.alternatives')}) ≠ 배열({n} · {k})")
    if n <= 0 or k <= 0:
        p.append("행 또는 대안이 0개")
    if p:
        raise CheckFailed(p)

    # 값
    for name in ("row_vectors", "alt_vectors"):
        v = a[name]
        if not np.isfinite(v).all():
            p.append(f"{name} 에 NaN/Inf")
        else:
            norms = np.linalg.norm(v.astype(np.float64), axis=1)
            bad = int((np.abs(norms - 1.0) > NORM_TOL).sum())
            if bad:
                p.append(f"{name} L2 norm 이 1 에서 {NORM_TOL} 넘게 벗어난 벡터 {bad}개")
    row_id = a["row_id"].tolist()
    if len(set(row_id)) != n:
        p.append("row_id 중복")
    if row_id != a["src_id"].tolist():
        p.append("row_id 와 src_id 순서 · 값이 다르다")
    bad_ids = [i for i in row_id if not ID_RE.fullmatch(i)]
    if bad_ids:
        p.append(f"문구 ID 형식이 아닌 row_id {bad_ids[:3]}")
    pairs = list(zip(a["alt_id"].tolist(), [int(x) for x in a["alt_no"].tolist()]))
    if len(set(pairs)) != k:
        p.append("(alt_id, alt_no) 중복")
    by_row: dict[str, list[tuple[int, str]]] = defaultdict(list)
    for (eid, no), t in zip(pairs, a["alt_text"].tolist()):
        by_row[eid].append((no, t))
    orphan_alt = sorted(set(by_row) - set(row_id))
    if orphan_alt:
        p.append(f"행이 없는 대안 alt_id {orphan_alt[:3]}")
    versions: list[int] = []
    for v in a["src_version"].tolist():
        try:
            iv = int(v)
            if str(iv) != v.strip():
                raise ValueError
            versions.append(iv)
        except ValueError:
            p.append(f"src_version 정수 아님 {v!r}")
            break
    rule_bad = []
    for i, eid in enumerate(row_id):
        src, rt = a["src_source_ko"][i].item(), a["row_text"][i].item()
        if search_text(src) != rt:
            rule_bad.append(f"{eid}:row_text")
            continue
        alts = sorted(by_row.get(eid, []))
        if [no for no, _ in alts] != list(range(1, len(alts) + 1)):
            rule_bad.append(f"{eid}:alt_no")
        elif [t for _, t in alts] != alternatives(rt) or not alts:
            rule_bad.append(f"{eid}:alt_text")
    if rule_bad:
        p.append(f"규칙 {RULE_VERSION} 을 다시 적용한 결과와 다른 행 {len(rule_bad)}개 {rule_bad[:3]}")
    if p:
        raise CheckFailed(p)

    b = Bundle(npz_sha256=sha, manifest=m, manifest_raw=raw)
    rvec, avec = a["row_vectors"], a["alt_vectors"]
    for i, eid in enumerate(row_id):
        b.rows.append({"external_id": eid, "text": a["row_text"][i].item(), "version": versions[i],
                       "term_ko": a["src_source_ko"][i].item(), "internal_category": a["src_internal_category"][i].item(),
                       "vector": rvec[i]})
    for j, (eid, no) in enumerate(pairs):
        b.alts.append({"external_id": eid, "alt_no": no, "text": a["alt_text"][j].item(), "vector": avec[j]})
    _check_xlsx(b, xlsx_path)
    return b


def _check_xlsx(b: Bundle, xlsx_path: str) -> None:
    """적재본 문구 시트를 기존 로더 검증 그대로 읽어 NPZ 행과 대조한다(파일만 · DB 없음)."""
    from app import glossary_ingest as gi

    vr = gi.validate_files({"phrase": xlsx_path})
    if vr.issues:
        raise CheckFailed([f"적재본 xlsx 검증 실패 {len(vr.issues)}건(app.glossary_ingest validate 로 확인)"])
    recs = {r["external_id"]: r for r in vr.records}
    p = []
    ids = {r["external_id"] for r in b.rows}
    if set(recs) != ids:
        p.append(f"xlsx 적재 대상 ID 집합 ≠ NPZ 행(xlsx 만 {sorted(set(recs) - ids)[:3]} · NPZ 만 {sorted(ids - set(recs))[:3]})")
    diff = [r["external_id"] for r in b.rows if r["external_id"] in recs and (
        recs[r["external_id"]]["term_ko"] != r["term_ko"]
        or recs[r["external_id"]]["internal_category"] != r["internal_category"]
        or recs[r["external_id"]]["version"] != r["version"])]
    if diff:
        p.append(f"xlsx 와 NPZ 원문 · 분류 · version 이 다른 행 {len(diff)}개 {diff[:3]}")
    if p:
        raise CheckFailed(p)


# ── DB ───────────────────────────────────────────────────────────────────────

def _require_schema(conn: Connection) -> None:
    if not conn.execute(text("SELECT 1 FROM pg_extension WHERE extname = 'vector'")).first():
        raise EnvProblem("vector 확장이 없다(설치는 별도 단계)")
    for t in ("glossary", "glossary_embedding_set", "glossary_embedding"):
        if conn.execute(text("SELECT to_regclass(:t)"), {"t": t}).scalar() is None:
            raise EnvProblem(f"표 {t} 없음 — 마이그레이션 0019 먼저")


def db_correspondence(conn: Connection, rows: list[dict]) -> list[str]:
    """설계 1-2 ①~④ — rows 는 external_id · version · term_ko · internal_category(NPZ 또는 세트 행)."""
    cur = {r["external_id"]: r for r in conn.execute(text(
        "SELECT external_id, version, term_ko, internal_category, retired_at FROM glossary "
        "WHERE external_id LIKE 'GL-M%'")).mappings()}
    p = []
    want = {r["external_id"]: r for r in rows}
    orphan = [e for e in want if e not in cur or cur[e]["retired_at"] is not None]
    ver = [e for e, r in want.items() if e in cur and cur[e]["retired_at"] is None and cur[e]["version"] != r["version"]]
    content = [e for e, r in want.items() if e in cur and cur[e]["retired_at"] is None and cur[e]["version"] == r["version"]
               and (cur[e]["term_ko"] != r["term_ko"] or cur[e]["internal_category"] != r["internal_category"])]
    missing = [e for e, g in cur.items() if g["retired_at"] is None and e not in want]
    for name, lst in (("① 고아(glossary 에 없거나 활성 아님)", orphan), ("② version 불일치", ver),
                      ("③ 내용 불일치(term_ko · internal_category)", content), ("④ 누락(활성 GL-M 인데 세트에 없음)", missing)):
        if lst:
            p.append(f"{name} {len(lst)}건 {sorted(lst)[:3]}")
    return p


def _set_rows_for_check(conn: Connection, set_id: int) -> list[dict]:
    """세트의 row 벡터 행 → 대응 검사 입력. term_ko · 분류는 source_sha256 로만 남아 있으므로 glossary 값으로 해시를 다시 계산해 비교한다."""
    out = []
    g = {r["external_id"]: r for r in conn.execute(text(
        "SELECT external_id, term_ko, internal_category FROM glossary WHERE external_id LIKE 'GL-M%'")).mappings()}
    for r in conn.execute(text("SELECT external_id, source_version, source_sha256 FROM glossary_embedding "
                               "WHERE set_id = :s AND kind = 'row'"), {"s": set_id}).mappings():
        cur = g.get(r["external_id"])
        same = cur is not None and source_sha256(cur["term_ko"], cur["internal_category"]) == r["source_sha256"]
        out.append({"external_id": r["external_id"], "version": r["source_version"],
                    "term_ko": cur["term_ko"] if same else None, "internal_category": cur["internal_category"] if same else None})
    return out


def _vec_text(v: np.ndarray) -> str:
    # float32 값을 그대로(가장 짧은 왕복 표기) — pgvector 는 float4 로 읽으므로 비트가 같다
    return "[" + ",".join(repr(float(x)) for x in v.astype(np.float32).tolist()) + "]"


def _parse_vec(s: str) -> np.ndarray:
    return np.array([float(x) for x in s.strip("[]").split(",")], dtype=np.float32)


def _find_set(conn: Connection, *, set_key: Optional[str] = None, sha: Optional[str] = None):
    if set_key is not None:
        return conn.execute(text("SELECT * FROM glossary_embedding_set WHERE set_key = :k"), {"k": set_key}).mappings().first()
    return conn.execute(text("SELECT * FROM glossary_embedding_set WHERE artifact_sha256 = :s"), {"s": sha}).mappings().first()


def _verify_stored(conn: Connection, set_id: int, b: Bundle) -> list[str]:
    p = []
    st = conn.execute(text("SELECT row_count, alt_count, state FROM glossary_embedding_set WHERE id = :s"), {"s": set_id}).mappings().one()
    got = conn.execute(text("SELECT kind, count(*) FROM glossary_embedding WHERE set_id = :s GROUP BY kind"), {"s": set_id}).all()
    got = dict(got)
    if (got.get("row", 0), got.get("alt", 0)) != (len(b.rows), len(b.alts)) or (st["row_count"], st["alt_count"]) != (len(b.rows), len(b.alts)):
        p.append(f"건수 불일치(DB row {got.get('row', 0)} · alt {got.get('alt', 0)} · 세트 기록 {st['row_count']}/{st['alt_count']})")
    want = {(r["external_id"], "row", 0): r for r in b.rows}
    want.update({(a["external_id"], "alt", a["alt_no"]): a for a in b.alts})
    seen = 0
    for r in conn.execute(text("SELECT external_id, kind, alt_no, text, text_sha256, embedding::text AS e FROM glossary_embedding "
                               "WHERE set_id = :s"), {"s": set_id}).mappings():
        w = want.get((r["external_id"], r["kind"], r["alt_no"]))
        if w is None:
            p.append(f"NPZ 에 없는 행 {r['external_id']}/{r['kind']}/{r['alt_no']}")
            break
        seen += 1
        if r["text"] != w["text"] or r["text_sha256"] != mf.sha256_text(w["text"]):
            p.append(f"텍스트 불일치 {r['external_id']}/{r['kind']}/{r['alt_no']}")
            break
        if not np.array_equal(_parse_vec(r["e"]).view(np.uint32), w["vector"].astype(np.float32).view(np.uint32)):
            p.append(f"벡터 불일치 {r['external_id']}/{r['kind']}/{r['alt_no']}")
            break
    if not p and seen != len(want):
        p.append(f"DB 에서 읽은 벡터 {seen} ≠ NPZ {len(want)}")
    return p


def _insert_bundle(conn: Connection, b: Bundle, set_key: str) -> int:
    m = b.manifest
    set_id = conn.execute(text(
        "INSERT INTO glossary_embedding_set (set_key, state, artifact, artifact_sha256, input_sha256, model, model_revision, dim, "
        "normalize, max_seq, query_prefix, rule_version, manifest, row_count, alt_count) VALUES "
        "(:k, 'staged', :art, :sha, :isha, :model, :rev, :dim, :norm, :seq, :qp, :rule, CAST(:man AS jsonb), :rc, :ac) RETURNING id"),
        {"k": set_key, "art": m["artifact"], "sha": b.npz_sha256, "isha": m["input"]["sha256"], "model": m["model"]["name"],
         "rev": m["model"]["revision"], "dim": DIM, "norm": "L2", "seq": m["model"]["max_seq_length"],
         "qp": None if str(_get(m, "model.query_prefix") or "").startswith("없음") else _get(m, "model.query_prefix"),
         "rule": m["search_text_rule"]["version"], "man": b.manifest_raw, "rc": len(b.rows), "ac": len(b.alts)}).scalar_one()
    src = {r["external_id"]: (r["version"], source_sha256(r["term_ko"], r["internal_category"])) for r in b.rows}
    params = [{"s": set_id, "e": r["external_id"], "k": "row", "n": 0, "t": r["text"], "th": mf.sha256_text(r["text"]),
               "v": src[r["external_id"]][0], "sh": src[r["external_id"]][1], "embedding": _vec_text(r["vector"])} for r in b.rows]
    params += [{"s": set_id, "e": a["external_id"], "k": "alt", "n": a["alt_no"], "t": a["text"], "th": mf.sha256_text(a["text"]),
                "v": src[a["external_id"]][0], "sh": src[a["external_id"]][1], "embedding": _vec_text(a["vector"])} for a in b.alts]
    conn.execute(text(
        "INSERT INTO glossary_embedding (set_id, external_id, kind, alt_no, text, text_sha256, source_version, source_sha256, embedding) "
        f"VALUES (:s, :e, :k, :n, :t, :th, :v, :sh, {VECTOR_SQL})"), params)
    return set_id


def _lock(conn: Connection) -> None:
    conn.execute(text("SET LOCAL lock_timeout = '10s'"))
    # glossary 쓰기(로더 · 전체 교체)와 세트 상태 변경을 막는다 — 읽기는 허용
    conn.execute(text("LOCK TABLE glossary IN SHARE MODE"))
    conn.execute(text("LOCK TABLE glossary_embedding_set IN SHARE ROW EXCLUSIVE MODE"))


def _summary(conn: Connection) -> str:
    rows = conn.execute(text("SELECT set_key, state FROM glossary_embedding_set ORDER BY id")).all()
    return ", ".join(f"{k}={s}" for k, s in rows) or "(세트 없음)"


# ── 명령 ─────────────────────────────────────────────────────────────────────

def cmd_plan_load(conn: Connection, args, write: bool) -> int:
    b = read_bundle(args.npz, args.expect_sha256, args.xlsx)
    key = args.set_key or b.default_set_key()
    print(f"- 파일 · 배열 · 엑셀 검사 통과: 행 {len(b.rows)} · 대안 {len(b.alts)} · artifact {b.artifact} · NPZ {b.npz_sha256[:16]}… · set_key {key}")
    if write:
        _lock(conn)
    prob = db_correspondence(conn, b.rows)
    if prob:
        raise CheckFailed(prob)
    print("- DB 대응 검사 ①~④ 0건")
    same_sha, same_key = _find_set(conn, sha=b.npz_sha256), _find_set(conn, set_key=key)
    if same_sha is not None:
        if same_sha["set_key"] != key:
            raise CheckFailed([f"같은 NPZ 가 다른 set_key({same_sha['set_key']})로 이미 있다"])
        stored = _verify_stored(conn, same_sha["id"], b)
        if stored:
            raise CheckFailed(["이미 있는 같은 NPZ 세트가 파일과 다르다 — " + stored[0]])
        print(f"- 같은 NPZ 세트가 이미 있다({key}={same_sha['state']}) — 내용 일치, 적재하지 않음")
        return 0
    if same_key is not None:
        raise CheckFailed([f"set_key {key} 가 다른 NPZ({same_key['artifact_sha256'][:16]}…)로 이미 있다"])
    if not write:
        print("결과: plan 완료 — DB 에 쓰지 않음")
        return 0
    set_id = _insert_bundle(conn, b, key)
    post = _verify_stored(conn, set_id, b) + db_correspondence(conn, _set_rows_for_check(conn, set_id))
    if post:
        raise CheckFailed(["적재 후 검증 불일치 — " + "; ".join(post)])
    print(f"결과: 적재 완료 — {key} staged(행 {len(b.rows)} · 대안 {len(b.alts)}, 다시 읽은 텍스트 · 벡터 일치). 활성 전환은 activate")
    return 0


def cmd_activate(conn: Connection, args) -> int:
    _lock(conn)
    s = _find_set(conn, set_key=args.set_key)
    if s is None:
        raise CheckFailed([f"세트 {args.set_key} 없음"])
    if s["state"] == "active":
        print(f"- {args.set_key} 는 이미 active — 바꾸지 않음")
        return 0
    prob = _set_problems(conn, s)
    if prob:
        raise CheckFailed(prob)
    conn.execute(text("UPDATE glossary_embedding_set SET state = 'retired', retired_at = now() WHERE state = 'active'"))
    conn.execute(text("UPDATE glossary_embedding_set SET state = 'active', activated_at = now(), retired_at = NULL WHERE id = :i"),
                 {"i": s["id"]})
    act = conn.execute(text("SELECT set_key FROM glossary_embedding_set WHERE state = 'active'")).scalars().all()
    if act != [args.set_key]:
        raise CheckFailed([f"전환 뒤 활성 세트가 {act}"])
    print(f"결과: {args.set_key} active · 세트 {_summary(conn)}")
    return 0


def _set_problems(conn: Connection, s) -> list[str]:
    """세트를 active 로 만들기 전 검사 — 그 세트의 DB 행으로 대응 검사 ①~④ + 세트 건수 기록 = 벡터 행 수."""
    prob = db_correspondence(conn, _set_rows_for_check(conn, s["id"]))
    n = dict(conn.execute(text("SELECT kind, count(*) FROM glossary_embedding WHERE set_id = :s GROUP BY kind"), {"s": s["id"]}).all())
    if (n.get("row", 0), n.get("alt", 0)) != (s["row_count"], s["alt_count"]):
        prob.append(f"세트 건수 기록({s['row_count']}/{s['alt_count']}) ≠ 벡터 행({n.get('row', 0)}/{n.get('alt', 0)})")
    return prob


def cmd_rollback(conn: Connection, args) -> int:
    """되돌리기 = 지금 활성 세트를 내리고, **사람이 지정한** 대상(retired 세트 하나 또는 none)으로 바꾼다.

    이전 세트를 시각 · 순서로 추측하지 않는다(대상 미지정 · 모호함이 생기지 않게). 대상은 한 번 active 였다가 물러난 세트(retired)만 —
    staged 는 activate 로 켠다. 대상으로 바꾸기 전에 그 세트의 DB 행으로 대응 검사 ①~④ · 건수를 다시 하고, 하나라도 어긋나면 바꾸지 않는다.
    """
    _lock(conn)
    s = _find_set(conn, set_key=args.set_key)
    if s is None or s["state"] != "active":
        raise CheckFailed([f"{args.set_key} 가 active 가 아니다(지금 {s['state'] if s else '없음'}) — 되돌릴 대상 아님"])
    if args.to == "none":
        target = None
    else:
        if args.to == args.set_key:
            raise CheckFailed(["--to 가 지금 활성 세트와 같다"])
        target = _find_set(conn, set_key=args.to)
        if target is None or target["state"] != "retired":
            cands = conn.execute(text("SELECT set_key FROM glossary_embedding_set WHERE state = 'retired' ORDER BY set_key")).scalars().all()
            raise CheckFailed([f"--to {args.to} 는 retired 세트가 아니다(지금 {target['state'] if target else '없음'}) — "
                               f"되돌릴 수 있는 세트 {cands or '없음(--to none 만 가능)'}"])
        prob = _set_problems(conn, target)
        if prob:
            raise CheckFailed([f"대상 {args.to} 가 지금 glossary 와 대응하지 않는다 — 바꾸지 않음"] + prob)
    conn.execute(text("UPDATE glossary_embedding_set SET state = 'retired', retired_at = now() WHERE id = :i"), {"i": s["id"]})
    if target is not None:
        conn.execute(text("UPDATE glossary_embedding_set SET state = 'active', activated_at = now(), retired_at = NULL WHERE id = :i"),
                     {"i": target["id"]})
    act = conn.execute(text("SELECT set_key FROM glossary_embedding_set WHERE state = 'active'")).scalars().all()
    if act != ([args.to] if target is not None else []):
        raise CheckFailed([f"되돌린 뒤 활성 세트가 {act}"])
    print(f"결과: {args.set_key} retired · {args.to + ' active' if target is not None else '활성 세트 없음'} · 세트 {_summary(conn)}")
    return 0


def main(argv: Optional[list[str]] = None, database_url: Optional[str] = None) -> int:
    p = argparse.ArgumentParser(prog="python -m app.glossary_embedding_load", description="용어집 문구 임베딩 검증 · 적재 · 전환")
    sub = p.add_subparsers(dest="mode", required=True)
    for name in ("plan", "load"):
        s = sub.add_parser(name)
        s.add_argument("--npz", required=True)
        s.add_argument("--expect-sha256", required=True)
        s.add_argument("--xlsx", required=True, help="NPZ 를 만든 적재본 문구 xlsx(manifest.input.sha256 대조)")
        s.add_argument("--set-key", help="기본 <artifact>@<NPZ sha256 앞 8자>")
    s = sub.add_parser("activate")
    s.add_argument("--set-key", required=True)
    s = sub.add_parser("rollback")
    s.add_argument("--set-key", required=True, help="지금 active 인 세트")
    s.add_argument("--to", required=True, help="되돌릴 대상 retired 세트의 set_key, 또는 none(활성 세트 없음). 추측해서 고르지 않는다")
    args = p.parse_args(argv)
    if getattr(args, "set_key", None) is not None and not (0 < len(args.set_key) <= 64):
        p.error("--set-key 는 1~64자")

    url = database_url or os.getenv("DATABASE_URL")
    if not url:
        print("DATABASE_URL 환경변수가 없음")
        return 2
    engine = create_engine(url, future=True)
    try:
        with engine.connect() as conn:
            trans = conn.begin()
            try:
                if args.mode == "plan":
                    conn.execute(text("SET TRANSACTION READ ONLY"))
                _require_schema(conn)
                if args.mode in ("plan", "load"):
                    rc = cmd_plan_load(conn, args, write=args.mode == "load")
                elif args.mode == "activate":
                    rc = cmd_activate(conn, args)
                else:
                    rc = cmd_rollback(conn, args)
                if args.mode == "plan":
                    trans.rollback()
                else:
                    trans.commit()
                return rc
            except (EnvProblem, OSError) as e:
                trans.rollback()
                print(f"환경: {e if isinstance(e, EnvProblem) else '입력 파일을 읽을 수 없음(' + type(e).__name__ + ')'}")
                print("결과: 실패 — DB 에 쓰지 않음")
                return 2
            except CheckFailed as e:
                trans.rollback()
                for x in e.problems[:20]:
                    print(f"  - {x}")
                print("결과: 실패 — 검사 불일치, DB 에 쓰지 않음(롤백)")
                return 1
            except DBAPIError as e:
                if trans.is_active:
                    trans.rollback()
                print(f"DB 오류: {str(e.orig).splitlines()[0] if e.orig else type(e).__name__}")
                print("결과: 실패 — DB 가 거부, 전체 롤백")
                return 1
            except BaseException:
                if trans.is_active:
                    trans.rollback()
                raise
    finally:
        engine.dispose()


if __name__ == "__main__":
    sys.exit(main())
