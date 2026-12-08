"""최초 번역근거(F-CFM-04 · `TextBlock.translationBasis`). A+ 원문 카드도 출처 블록의 이 값을 쓴다(칸 단위 합산 없음 — PM 12-08).

번역 **당시** 서버가 모델에 제공한 정보를 블록 응답에 붙인다(사용자 결정 12-08 · PM P2~P6 · FE C1~C8). 번역 **뒤** 검사 결과
(`signals[]` · `judgmentReason`)와 별개이며 섞지 않는다. AI 가 만든 설명 문장이 아니다.

원천(PM P2)
- 규제 대체 표현 지시: 그 번역 시도 명세 `supply.instructions`(수정 불가 · 0008) + 같은 명세가 가리키는 고정 사전 묶음(분석 인계).
- 용어집: 번역 워커가 실행 때 고정 해시 대조를 통과해 **모델에 넘긴 같은 공급**에서 만든 블록별 용어를 번역 인계 payload `basis` 에
  남긴다(`basis_record`). 용어집 예문은 이번 계약에서 뺐다(PM 12-08).
  `basis` 가 없는 옛 인계는 시도 명세의 선별 조건으로 다시 계산한 결과가 고정 해시 `glossary_sha256` 과 같을 때만 그때 공급으로 본다.
  지금 용어집을 그대로 과거 공급으로 쓰지 않는다.
- 일부 원천만 확인되면 확인된 항목만 낸다(PM K1 12-08 — 별도 부분 표시 없음). 확인하지 못한 항목은 만들지 않는다.
- `available` 은 항목이 1개 이상일 때만이다. 대조 · 중복 제거 뒤 0개면 `none` + [](계약).

「최초」(PM P4): 현재 하류 실행(`latest_run`)에서 그 블록의 번역문을 **채택**한 인계(`verify_result.applied`)의 시도. 부분 실패 시도 포함 ·
재시도에서 보존된 블록은 원래 시도 유지 · 셀러 편집 · 재검사와 무관 · 채택 전 재번역 요청은 바꾸지 않음. 출처 인계가 없으면(취소 · 보관함
삭제로 지워짐) 남은 시도 명세만으로 되살리지 않는다.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Iterable

from sqlalchemy import text
from sqlalchemy.orm import Session

from app import execution
from app.flows.common import block_key, json_value

RULE = "translation-basis@2026-12-08.1"  # payload `basis` 형식 · 블록별 선별 방식의 판. 바꾸면 올린다(모르는 판은 basis 없음으로 다룬다)
KNOWN_RULES = frozenset({RULE})

_UNFINISHED = frozenset({"pending", "running"})
_log = logging.getLogger(__name__)


class BasisDataError(Exception):
    """저장된 근거 자료(시도 명세 · 인계 basis · 고정 묶음)의 모양이 이 판이 해석하는 형식과 다름. 영향은 그 원천 · 그 블록으로 한정한다.
    메시지에는 종류 코드만 담는다(원문 · 번역문 · 자료 값을 담지 않는다). DB 오류 · 그 밖의 예외는 이 종류로 바꾸지 않는다."""

    def __init__(self, kind: str):
        super().__init__(kind)
        self.kind = kind


def _req_str(v: Any, kind: str) -> str:
    if not isinstance(v, str):
        raise BasisDataError(kind)
    return v


def _req_int(v: Any, kind: str) -> int:
    if not isinstance(v, int) or isinstance(v, bool):
        raise BasisDataError(kind)
    return v


def _target_ids(m: Any) -> list[int]:
    """시도 명세의 번역 대상 블록 id. 명세 모양이 다르면 BasisDataError."""
    if not isinstance(m, dict) or not isinstance(m.get("targets") or [], list):
        raise BasisDataError("manifest_targets")
    out = []
    for t in m.get("targets") or []:
        if not isinstance(t, dict):
            raise BasisDataError("manifest_targets")
        out.append(_req_int(t.get("block_id"), "manifest_targets"))
    return out


# ---------------------------------------------------------------------------------------------------------
# 워커 쪽 — 번역 인계 payload 의 `basis`
# ---------------------------------------------------------------------------------------------------------
def glossary_blocks(rows: list[dict[str, Any]], targets: list[dict[str, Any]],
                    glossary: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    """블록별 용어(그 블록 원문에 매칭된 공급 용어 — `pipeline.glossary.select_by_block`, 강제 용어 포함 억제 · 충돌 제외 반영).
    rows = 공급을 만든 용어집 행(term_kind 포함), glossary = 그 행으로 만든 공급(`select_glossary` 결과).
    공급이 실패했으면(모델에 용어를 주지 않음) 모든 블록이 빈 목록이다."""
    from pipeline import glossary as gl

    keys = [block_key(t["id"]) for t in targets]
    out: dict[str, list[dict[str, Any]]] = {k: [] for k in keys}
    if glossary.get("status") != "ok" or not glossary.get("terms"):
        return out
    supplied = {t["glossary_id"] for t in glossary["terms"]}
    by_id = {str(g["id"]): g for g in rows}
    entries = [gl.Entry(str(g["id"]), g["term_ko"], g["term_target"], g["enforcement"], g.get("term_kind")) for g in rows]
    sel = gl.select_by_block([(block_key(t["id"]), t["source_ko"] or "") for t in targets], entries)
    for bs in sel.blocks:
        out[bs.block_key] = [
            {"glossary_id": gid, "term_ko": by_id[gid]["term_ko"], "term_target": by_id[gid]["term_target"],
             "enforcement": by_id[gid]["enforcement"]}
            for gid in bs.glossary_ids if gid in supplied
        ]
    return out


def basis_record(supply: dict[str, Any]) -> dict[str, Any] | None:
    """번역 워커가 모델 호출에 넘긴 공급(`downstream._translate_supply` 결과 — 고정 해시 대조 통과)에서 인계 payload `basis` 를 만든다.
    호출 뒤에 용어집을 다시 읽지 않는다. 대체 표현 지시는 시도 명세에 이미 고정돼 있어 넣지 않는다."""
    from pipeline import glossary as gl

    blocks = supply.get("basis_glossary")
    if blocks is None:
        return None
    return {"rule": RULE, "glossary_rules": gl.SELECT_RULES_VERSION,
            "blocks": {k: {"glossary": v} for k, v in blocks.items()}}


# ---------------------------------------------------------------------------------------------------------
# 조회 쪽
# ---------------------------------------------------------------------------------------------------------
@dataclass
class _Origin:
    attempt: dict[str, Any]
    handoff_id: int
    basis: dict[str, Any] | None


@dataclass
class _Ctx:
    db: Session
    bundles: dict[int, dict[str, Any] | None] = field(default_factory=dict)
    glossary: dict[int, dict[str, list[dict[str, Any]]] | None] = field(default_factory=dict)
    glossary_rows: dict[tuple[str, tuple[str, ...]], list[dict[str, Any]]] = field(default_factory=dict)  # 요청 안에서 (언어, 분류)별 1회 조회


def _is_target(r: dict[str, Any]) -> bool:
    return r["is_excluded"] is False and bool((r["source_ko"] or "").strip())


def _events(db: Session, run_id: int) -> dict[int, tuple[str, _Origin | None]]:
    """현재 실행의 번역 시도를 만든 순서로 훑어 블록별 마지막 사건: translated(채택 출처) · failed · pending."""
    rows = db.execute(
        text("SELECT a.id, a.unit_id, a.status, a.input_manifest, h.id AS hid, h.verify_result, h.payload -> 'basis' AS basis "
             "FROM job_async_task a LEFT JOIN task_handoff h ON h.task_id = a.id AND h.state = 'adopted' "
             "WHERE a.parent_task_id = :r AND a.stage = 'translate' ORDER BY a.id"),
        {"r": run_id},
    ).mappings().all()
    last: dict[int, tuple[str, _Origin | None]] = {}
    for a in rows:
        m = json_value(a["input_manifest"]) or {}
        try:
            targets = _target_ids(m)
        except BasisDataError as e:  # 대상을 알 수 없는 시도 — 그 시도는 사건 없음(대상 블록은 기록 없음으로 떨어진다)
            _log.warning("translationBasis 근거 자료 해석 실패 run=%s attempt=%s source=attempt kind=%s", run_id, a["id"], e.kind)
            continue
        vr = json_value(a["verify_result"])
        if vr is not None and not isinstance(vr, dict):
            _log.warning("translationBasis 근거 자료 해석 실패 run=%s attempt=%s source=verify_result kind=verify_result", run_id, a["id"])
            vr = None
        if a["status"] in _UNFINISHED:  # 채택 전 재번역 요청은 이전 사건(채택 출처 · 실패)을 바꾸지 않는다 — README 판정표 2 · 6번이 8번보다 먼저
            for b in targets:
                last.setdefault(b, ("pending", None))
            continue
        if a["hid"] is None:
            if a["status"] == "failed":  # 채택 인계 없이 실패(구조 실패 · 거절) — 대상 전체 번역문 없음
                for b in targets:
                    last[b] = ("failed", None)
            continue  # 취소 · 인계 없는 시도는 사건 없음
        att = {"id": a["id"], "unit_id": a["unit_id"], "manifest": m}
        basis = json_value(a["basis"])
        applied = (vr or {}).get("applied") or []
        for ap in applied if isinstance(applied, list) else [None]:
            if not isinstance(ap, dict) or not isinstance(ap.get("block_id"), int):  # 그 항목만 건너뜀(블록을 알 수 없다)
                _log.warning("translationBasis 근거 자료 해석 실패 run=%s attempt=%s source=verify_result kind=applied_entry",
                             run_id, a["id"])
                continue
            if ap.get("source_handoff") in (None, a["hid"]):
                last[ap["block_id"]] = ("translated", _Origin(att, a["hid"], basis))
        failed = (vr or {}).get("failed")
        if failed is None and a["status"] == "failed":  # 실패 봉투(블록별 결과 없음) — 대상 전체
            failed = targets
        for b in failed if isinstance(failed, list) else [None]:
            if not isinstance(b, int):
                _log.warning("translationBasis 근거 자료 해석 실패 run=%s attempt=%s source=verify_result kind=failed_entry",
                             run_id, a["id"])
                continue
            last[b] = ("failed", None)
    return last


def _bundle(ctx: _Ctx, supply: dict[str, Any]) -> dict[str, Any] | None:
    """시도 명세가 가리키는 고정 사전 묶음. 행이 없거나 지문이 다르면 None(확인 불가)."""
    from app.dictionary_bundle import entries_by_ref, verify_bundle

    hid = supply.get("bundle_handoff_id")
    if hid is None:
        return None  # 묶음 기록 없음 — 예상 가능한 확인 불가
    _req_int(hid, "bundle_ref")
    if hid not in ctx.bundles:
        b = ctx.db.execute(text("SELECT payload -> 'bundle' FROM task_handoff WHERE id = :h"), {"h": hid}).scalar()
        b = json_value(b)
        refs = None
        if isinstance(b, dict) and b.get("sha256") == supply.get("bundle_sha256"):
            try:
                verify_bundle(b)  # 지문 불일치(손상 · 교체) = ValueError — 예상 가능한 확인 불가
                ok = True
            except ValueError:
                ok = False
            if ok:
                refs = _bundle_refs(b, entries_by_ref)
        ctx.bundles[hid] = refs
    if ctx.bundles[hid] is _BAD:
        raise BasisDataError("bundle_entries")
    return ctx.bundles[hid]


_BAD: Any = object()  # 지문은 맞는데 항목 모양을 해석하지 못한 묶음(요청 안 기억 · 쓰는 블록마다 같은 오류로 기록)


def _bundle_refs(b: dict[str, Any], entries_by_ref: Any) -> Any:
    for part in ("regulatory", "local"):
        p = b.get(part)
        if not isinstance(p, dict) or not isinstance(p.get("entries"), list):
            return _BAD
    ch = b.get("channel")
    if ch is not None and (not isinstance(ch, dict) or not isinstance(ch.get("entries", []), list)):
        return _BAD
    entries = b["regulatory"]["entries"] + b["local"]["entries"] + ((ch or {}).get("entries") or [])
    if not all(isinstance(e, dict) and isinstance(e.get("external_id"), str) for e in entries):
        return _BAD
    return entries_by_ref(b)


def _primary_evidence(e: dict[str, Any]) -> dict[str, Any]:
    ev = e.get("evidence")
    if not isinstance(ev, list) or not all(isinstance(x, dict) for x in ev):
        raise BasisDataError("bundle_evidence")
    first = next((x for x in ev if x.get("is_primary") is True), None) or {}
    for k in ("article", "url"):
        if first.get(k) is not None and not isinstance(first.get(k), str):
            raise BasisDataError("bundle_evidence")
    return first


def _dictionary_items(ctx: _Ctx, origin: _Origin, bkey: str) -> list[dict[str, Any]] | None:
    """규제 대체 표현 지시 항목. None = 확인 불가. 지시 규칙(#71 · 11-03) 이전 시도는 지시를 주지 않았으므로 확인 · 0건."""
    from app.dictionary_bundle import ai_alternatives

    sup = origin.attempt["manifest"].get("supply")
    if not isinstance(sup, dict):
        return None  # 공급 기록 없는 옛 명세 — 예상 가능한 확인 불가
    if "instructions_rule" not in sup:
        return []
    ins = sup.get("instructions") or []
    if not isinstance(ins, list) or not all(isinstance(i, dict) for i in ins):
        raise BasisDataError("instructions")
    mine = [i for i in ins if i.get("block_key") == bkey]
    if not mine:
        return []
    refs = _bundle(ctx, sup)
    if refs is None:
        return None  # 묶음 없음 · 지문 불일치 — 예상 가능한 확인 불가
    out = []
    for i in mine:
        ext, matched = _req_str(i.get("external_id"), "instructions"), _req_str(i.get("matched_text"), "instructions")
        e = refs.get(ext)
        if e is not None and e.get("alternative_expression") is not None and not isinstance(e.get("alternative_expression"), str):
            raise BasisDataError("bundle_entry")
        alts = ai_alternatives(e.get("alternative_expression")) if e else None
        if e is None or not isinstance(alts, list) or not alts:
            return None  # 묶음에 그 항목 · 대체 표현이 없음 — 확인 불가
        ev = _primary_evidence(e)
        out.append({"kind": "dictionary_alternative", "itemKey": ext, "sourceText": matched,
                    "alternatives": list(alts), "reason": e.get("reason"), "basisArticle": ev.get("article"),
                    "evidenceUrl": ev.get("url")})
    return out


def _recomputed_glossary(ctx: _Ctx, origin: _Origin) -> dict[str, list[dict[str, Any]]] | None:
    """`basis` 없는 옛 인계: 시도 명세의 선별 조건으로 다시 계산해 고정 해시와 같을 때만 블록별 용어. 아니면 None."""
    from app.flows import downstream
    from app.manifest import fingerprint
    from pipeline import glossary as gl

    aid = origin.attempt["id"]
    if aid in ctx.glossary:
        return ctx.glossary[aid]
    res = None
    m = origin.attempt["manifest"]
    sup = m.get("supply")
    sel = sup.get("glossary_selection") if isinstance(sup, dict) else None
    # 선별 조건 판 · 모양이 다르면(지원하지 않는 옛 형식) 재계산하지 않는다 — 예상 가능한 확인 불가
    if (isinstance(sel, dict) and sel.get("rules") == gl.SELECT_RULES_VERSION and sup.get("glossary_sha256")
            and isinstance(sel.get("target_lang"), str) and isinstance(sel.get("categories"), list)
            and all(isinstance(c, str) for c in sel["categories"])):
        rows = downstream._block_rows(ctx.db, origin.attempt["unit_id"])
        if downstream._blocks_fp(rows) == m.get("blocks_fp"):
            ids = set(_target_ids(m))
            targets = [r for r in rows if r["id"] in ids]
            gkey = (sel["target_lang"], tuple(sel["categories"]))
            if gkey not in ctx.glossary_rows:
                ctx.glossary_rows[gkey] = downstream.glossary_rows(ctx.db, sel["target_lang"], list(sel["categories"]))
            grows = ctx.glossary_rows[gkey]
            glossary = downstream.select_glossary(grows, targets, sel)
            if fingerprint(glossary) == sup["glossary_sha256"]:
                res = glossary_blocks(grows, targets, glossary)
    ctx.glossary[aid] = res
    return res


def _glossary_items(ctx: _Ctx, origin: _Origin, bkey: str) -> list[dict[str, Any]] | None:
    b = origin.basis
    if isinstance(b, dict) and b.get("rule") in KNOWN_RULES:
        blocks = b.get("blocks")
        if not isinstance(blocks, dict):
            raise BasisDataError("basis_blocks")
        if bkey not in blocks:
            return None  # 이 블록 기록 없음 — 예상 가능한 확인 불가
        blk = blocks[bkey]
        terms = blk.get("glossary") if isinstance(blk, dict) else None
        if not isinstance(terms, list):
            raise BasisDataError("basis_block")
    else:  # basis 없음 · 모르는 판 = 옛 형식 → 재계산(고정 지문이 같을 때만)
        rec = _recomputed_glossary(ctx, origin)
        terms = rec.get(bkey) if rec is not None else None
        if terms is None:
            return None
    out = []
    for t in terms:
        if not isinstance(t, dict):
            raise BasisDataError("basis_term")
        out.append({"kind": "glossary_term", "termKo": _req_str(t.get("term_ko"), "basis_term"),
                    "termTarget": _req_str(t.get("term_target"), "basis_term"),
                    "enforcement": _req_str(t.get("enforcement"), "basis_term"),
                    "_gid": _req_str(t.get("glossary_id"), "basis_term")})
    return out


def _positions(bkey: str, src: str, terms: list[dict[str, Any]]) -> dict[str, int]:
    """용어가 블록 원문에서 처음 나온 위치(정렬용). 매칭을 다시 못 하면 비워 둔다(용어 ID 순으로 떨어짐)."""
    from pipeline import glossary as gl

    try:
        hits = gl.block_hits(bkey, src, [gl.Entry(t["_gid"], t["termKo"], t["termTarget"], t["enforcement"], None) for t in terms])
    except gl.GlossaryDataError:
        return {}
    pos: dict[str, int] = {}
    for h in hits:
        pos.setdefault(h.glossary_id, h.start)
    return pos


def _gid_key(g: str) -> tuple[int, str]:
    return (int(g), g) if g.isdigit() else (10 ** 18, g)


def _dedup(items: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """표시 필드가 모두 같은 항목만 하나로 합친다(내용이 하나라도 다르면 둘 다 남김)."""
    out: list[dict[str, Any]] = []
    for it in items:
        if it not in out:
            out.append(it)
    return out


def _ordered(src: str, bkey: str, dic: list[dict[str, Any]], glo: list[dict[str, Any]]) -> list[dict[str, Any]]:
    n = 10 ** 9
    dic = sorted(dic, key=lambda d: (src.find(d["sourceText"]) if src.find(d["sourceText"]) >= 0 else n, d["itemKey"]))
    pos = _positions(bkey, src, glo) if glo else {}
    rank = {"enforced": 0, "reference": 1}
    glo = sorted(glo, key=lambda g: (rank.get(g["enforcement"], 2), pos.get(g["_gid"], n), _gid_key(g["_gid"])))
    return _dedup(dic + [{k: v for k, v in g.items() if k != "_gid"} for g in glo])


def _state(dic: list[dict[str, Any]] | None, glo: list[dict[str, Any]] | None, src: str, bkey: str) -> dict[str, Any]:
    """None = 그 원천을 확인하지 못함. 확인된 원천의 항목만 낸다(PM K1 — 부분 표시 문구 · 필드 없음, `_cause` 는 내부용)."""
    if dic is None and glo is None:
        return {"state": "none", "items": [], "_cause": "record_unverified"}
    cause = "partially_verified" if dic is None or glo is None else "translated"
    items = _ordered(src, bkey, dic or [], glo or [])
    if not items:  # 대조 · 중복 제거 뒤 0개 — available + [] 은 계약상 없다
        return {"state": "none", "items": [], "_cause": "no_items" if cause == "translated" else cause}
    return {"state": "available", "items": items, "_cause": cause}


def _source(fn: Any, ctx: _Ctx, origin: _Origin, bkey: str, job_id: int, block_id: int, name: str) -> list[dict[str, Any]] | None:
    """원천 하나(지시 · 용어집)를 그 블록에 대해 읽는다. 저장 자료 모양 오류(BasisDataError)만 그 블록 · 그 원천의 확인 불가(None)로
    한정하고 종류 · 식별자만 기록한다. DB 오류 · 그 밖의 예외는 잡지 않는다(성공 응답으로 숨기지 않음 — 호출한 요청 전체가 실패한다)."""
    try:
        return fn(ctx, origin, bkey)
    except BasisDataError as e:
        _log.warning("translationBasis 근거 자료 해석 실패 job=%s block=%s attempt=%s handoff=%s source=%s kind=%s",
                     job_id, block_id, origin.attempt["id"], origin.handoff_id, name, e.kind)
        return None


def explain_blocks(db: Session, job_id: int, rows: list[dict[str, Any]]) -> dict[int, dict[str, Any] | None]:
    """블록 행(id · is_excluded · source_ko · trans_1 필요) → 블록 id 별 근거(내부 원인 `_cause` 포함, 대상 밖 · 번역 전은 None)."""
    run = execution.latest_run(db, job_id, "downstream")
    events = _events(db, run["id"]) if run is not None else {}
    ctx = _Ctx(db)
    out: dict[int, dict[str, Any] | None] = {}
    for r in rows:
        if not _is_target(r):
            out[r["id"]] = None
            continue
        kind, origin = events.get(r["id"], (None, None))
        if kind == "translated":
            bkey, src = block_key(r["id"]), r["source_ko"] or ""
            dic = _source(_dictionary_items, ctx, origin, bkey, job_id, r["id"], "dictionary")
            glo = _source(_glossary_items, ctx, origin, bkey, job_id, r["id"], "glossary")
            out[r["id"]] = _state(dic, glo, src, bkey)
        elif kind == "failed":
            out[r["id"]] = {"state": "not_applicable", "items": [], "_cause": "translation_failed"}
        elif kind is None and r["trans_1"] is not None:
            out[r["id"]] = {"state": "none", "items": [], "_cause": "record_missing"}  # 번역문은 있는데 출처 기록 없음(PM P6)
        else:
            out[r["id"]] = None  # 번역 전 · 진행 중 · 재시도 대기
    return out


def public(basis: dict[str, Any] | None) -> dict[str, Any] | None:
    """응답 값. 마지막 방어: 항목 없는 available 은 none 으로 낸다(null · not_applicable 은 그대로)."""
    if basis is None:
        return None
    if basis["state"] == "available" and not basis["items"]:
        return {"state": "none", "items": []}
    return {"state": basis["state"], "items": basis["items"]}


def for_blocks(db: Session, job_id: int, rows: list[dict[str, Any]]) -> dict[int, dict[str, Any] | None]:
    """응답용 `TextBlock.translationBasis`(블록 id → 값)."""
    return {k: public(v) for k, v in explain_blocks(db, job_id, rows).items()}
