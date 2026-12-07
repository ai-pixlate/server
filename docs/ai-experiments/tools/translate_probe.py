"""⑧ 번역 실측 도구 — 운영 번역 입력(규제 묶음 · 용어집 공급 · 표현 지시)을 로컬에서 같은 규칙으로 만들고 실제 모델로 번역한다.

무엇을 보려는 도구인가
- 실제 번역문이 어떻게 나오는가, 규제사전(표현 지시) · 용어집이 번역문에 반영되는가, 프롬프트를 바꾸면 어떻게 달라지는가.
- 번역은 운영 인계 함수 `run_translate`, 번역문 규칙 검사는 `run_text_check`를 그대로 부른다.

운영과 같은 부분(AI 소유 코드를 그대로 부른다)
- 용어 선별: `pipeline.glossary.select`(번역 공급) · `select_by_block`(검사 공급, 강제 용어만).
- 규제 표현 검출 · 억제: `pipeline.matching.find_matches` · `resolve_overlaps`, 판정값 대응은 묶음 `rules.verdict_map`.
- 정책 규칙: 운영 원본 `pipeline/data/policy_rules.json`.

운영과 다른 부분 — **이 도구의 입력은 BE DB 적재본이 아니다.** 결과를 운영 동작의 증거로 쓰기 전에 BE 스냅샷과 대조한다.
- 사전 · 용어집을 파일(xlsx, 용어집은 csv도)에서 직접 읽는다. 읽는 규칙은 BE 적재 코드(`app/dictionary_ingest.py` ·
  `app/glossary_ingest.py`)의 설명을 따라 이 파일에 다시 적은 것이다(이 PC에서는 그 모듈을 import할 수 없다). 적재 검증 전체를 하지 않는다.
- 묶음은 작업의 규제 분류마다 따로 만든다(그 분류에 적용되는 행만 — 운영 묶음 검사가 금지 · 허용 행의 같은 영어 패턴을 거부한다).
- 묶음 변환도 `app/dictionary_bundle.to_ai_bundle`를 부르지 않고 같은 규칙(#71 대체 표현 `;` 구분 등)을 다시 적었다.
- 표현 지시는 운영에서 N3 채택 판정 기록(audit)에서 만든다. 여기서는 같은 검출 함수를 섹션에 직접 돌려 만든다
  (금지형 `regulated` + 나뉜 대체 표현 + 자리표시자 없음 + 억제되지 않은 매칭 + 번역 대상 블록).
- 용어 ID는 DB PK가 아니라 원본 ID(`GL-…`)다. 용어 순서는 인증 → 성분 → 문구 파일 순서다(운영은 DB id 순).
- 번역 대상은 고정 입력본의 ④ 라벨 · ⑤ 로고 판정으로 정한다(라벨 false · 로고 false · 비공백 원문). 사용자의 섹션 포함 선택은 없다.
- 현지 사전 부분은 합성 묶음 그대로다(번역은 규제 행만 쓴다). 규제사전의 OTC 종류 열쇠(계약 9.1) 선별은 하지 않는다.

    # 1) 입력 만들기(모델 호출 없음) — 섹션마다 운영 형식의 번역 요청을 만든다
    python docs/ai-experiments/tools/translate_probe.py prepare --input-root <downstream-input-v1> --plan <plan.json> \
        --regulation <규제사전.xlsx 또는 정규화 regulation.json> --cert <인증 xlsx|csv> --ingredient <성분 xlsx|csv> --phrase <문구 xlsx|csv> --out <dir>
    # 2) 번역(실제 모델 — GEMINI_API_KEY 필요, 과금). --fake는 가짜 모델로 연결만 확인한다
    python docs/ai-experiments/tools/translate_probe.py translate --out <dir> --variant v1 [--prompt <프롬프트.md>] [--only <case>] [--repeat 2]
    #    용어집 반영 전후 비교: 같은 요청에서 용어 목록만 비운 번역을 다른 variant로 함께 둔다
    python docs/ai-experiments/tools/translate_probe.py translate --out <dir> --variant no-glossary --no-glossary
    # 3) 번역문 규칙 검사(모델 호출 없음) + 표현 지시 반영 여부 문자열 확인
    python docs/ai-experiments/tools/translate_probe.py check --out <dir>
    # 4) 검수 화면(변형별 번역문 나란히)
    python docs/ai-experiments/tools/translate_probe.py page --out <dir>
    # 5) 확인 화면 — 1차 검수 결과(JSON)의 결함 후보마다 번호를 붙여 보여 준다. 사용자는 번호로 답한다
    python docs/ai-experiments/tools/translate_probe.py confirm --out <dir> --review <dir>/review-01.json

plan.json — 상품 그룹별 규제 분류 · 용어집 분류와 대상 섹션. `category`는 용어집 `internal_category` 값 그대로(없으면 common만 조회).
`sections`를 빼면 그 그룹의 고정 입력본 섹션 전체다.
    {"groups": {"GS-01": {"regulatory_class": "otc", "category": null}, "GS-02": {"regulatory_class": "cosmetic", "category": null}},
     "sections": [["GS-01_002", "sec_1_03"], ["GS-02_011", "sec_1_02"]]}

보존된 검수 화면(N5) 상태를 입력으로 쓸 수도 있다 — 기준선 실행 산출물(`docs/ai-baseline/runs/…/artifacts/<id>.json`)처럼 `state.blocks` ·
`state.sections`가 든 파일을 그룹마다 `n5_state`로 준다. 이때 `--input-root`는 필요 없다. 그 실행이 번역 대상으로 본 블록(포함 섹션 ·
isExcluded false · 비공백 원문)을 그대로 대상으로 삼고, 그때의 번역문은 검수 화면에 비교용으로 함께 보인다. 줄 · OCR 영역은 블록 상자에서 합성한다.
    {"reference_label": "v1.0.1", "groups": {"GS-01": {"regulatory_class": "otc", "category": "G04", "n5_state": "<상태 파일 경로>"}}}

결과는 --out 아래에만 쓴다(git에 올리지 않는다 — 실제 사전 값 · 상품 문구가 들어 있다).
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import re
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

from pipeline import glossary as gl  # noqa: E402
from pipeline.config import load_config  # noqa: E402
from pipeline.handoff import examples as ex  # noqa: E402
from pipeline.handoff import translation  # noqa: E402
from pipeline.handoff.bundle import bundle_content_sha256, check_bundle, load_policy_rules, load_type_map  # noqa: E402
from pipeline.handoff.judgment import _rule_for  # noqa: E402
from pipeline.matching import PatternSpec, find_matches, resolve_overlaps  # noqa: E402
from pipeline.stages import translate as tr  # noqa: E402

TARGET_COUNTRY, TARGET_LANG = "US", "en"
PLACEHOLDER = re.compile(r"\[[^\[\]\n]+\]")  # 템플릿 대체 표현 — 번역 지시로 쓰지 않는다(app/flows/downstream.py와 같은 식)

# 읽는 열 — BE 적재 코드의 열 이름 그대로
REG_SHEET, EVIDENCE_SHEET = "규제사전", "근거"
REG_NEED = ["id", "regulatory_class", "source_expression", "variant_expressions.ko", "variant_expressions.en",
            "alternative_expression", "verdict_status", "reason"]
REG_OPTIONAL = ["dict_type", "target_country", "evidence_id", "evidence_source_type", "evidence_article", "evidence_url",
                "verified_at", "internal_category", "confidence", "source", "version"]
GLOSSARY_SHEETS = {"cert": ("용어집_인증", False), "ingredient": ("용어집_성분", False), "phrase": ("매칭후보", True)}
GLOSSARY_NEED = ["구역", "id", "source_ko", "target_text", "term_kind", "enforcement", "target_lang", "internal_category"]
ENFORCEMENT = {"강제": "enforced", "참고": "reference"}
CATEGORY_ALIAS = {"Sunscreens & Tanning": "Sunscreens & Tanning Products"}


class ProbeError(RuntimeError):
    pass


# ---------------------------------------------------------------------------
# xlsx 읽기
# ---------------------------------------------------------------------------
def _s(v: Any) -> str:
    return "" if v is None else str(v).strip()


def _sheet(path: Path, sheet: str, need: list[str]) -> tuple[list[str], list[dict[str, Any]]]:
    """머리 행(처음 5행 안에서 필수 열이 모두 있는 행)을 찾아 (머리 행 열 이름, 행 목록)을 돌려준다. 빈 행은 건너뛴다.
    csv 파일이면 시트 이름을 쓰지 않는다(UTF-8, BOM 허용)."""
    if path.suffix.lower() == ".csv":
        import csv
        import io

        rows = [tuple(r) for r in csv.reader(io.StringIO(path.read_bytes().decode("utf-8-sig"), newline=""))]
    else:
        import openpyxl

        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
        try:
            if sheet not in wb.sheetnames:
                raise ProbeError(f"{path.name}: 시트 '{sheet}' 없음(있는 시트 {wb.sheetnames})")
            rows = list(wb[sheet].iter_rows(values_only=True))
        finally:
            wb.close()
    for i, row in enumerate(rows[:5]):
        header = [_s(h) for h in row]
        if all(c in header for c in need):
            dup = sorted({c for c in need if header.count(c) > 1})
            if dup:
                raise ProbeError(f"{path.name}/{sheet}: 같은 이름의 열이 여러 개 {dup}")
            out = [{h: v for h, v in zip(header, r) if h} for r in rows[i + 1:] if any(_s(v) for v in r)]
            return [h for h in header if h], out
    raise ProbeError(f"{path.name}/{sheet}: 처음 5행 안에 필수 열이 모두 있는 머리 행이 없다 — 필요 {need}")


def split_alternatives(raw: str) -> list[str] | None:
    """#71 구분 규칙(app/dictionary_bundle.split_alternatives와 같은 규칙): ';'로 나누고 앞뒤 공백 제거. 빈 조각이 있으면 None."""
    if not raw.strip():
        return []
    parts = [p.strip() for p in raw.split(";")]
    return None if any(p == "" for p in parts) else parts


def load_regulation(path: Path) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """운영 묶음 형식의 규제 행 목록과 읽기 기록. xlsx(「규제사전」 · 「근거」 탭) 또는 정규화 regulation.json."""
    info: dict[str, Any] = {"file": path.name, "sha256": hashlib.sha256(path.read_bytes()).hexdigest(), "notes": []}
    rows: list[dict[str, Any]] = []
    if path.suffix.lower() == ".json":  # pipeline/data/dict/tools/build_dict.py 출력(대체 표현이 이미 배열)
        reg = json.loads(path.read_text(encoding="utf-8"))
        info["format"] = "normalized-json"
        for r in reg["entries"]:
            vs, ev = r["verdict_status"], r.get("evidence")
            evs = [{"external_id": ev.get("evidence_id"), "source_type": ev.get("source_type"), "document": None, "quote": ev.get("quote"),
                    "article": ev.get("article"), "url": ev.get("url"), "is_primary": True}] if ev else []
            rows.append({"external_id": r["id"], "regulatory_class": r["regulatory_class"], "source_expression": r["source_expression"],
                         "variant_ko": r["variant_expressions.ko"], "variant_en": r["variant_expressions.en"],
                         "alternative_expression": [] if vs == "allowed" else (r.get("alternative_expression") or []),
                         "verdict_status": "regulated" if vs == "rewritable" else vs, "source_verdict_status": vs,
                         "reason": r["reason"], "evidence": evs, "confirmed_date": r.get("verified_at")})
        return rows, info
    header, sheet = _sheet(path, REG_SHEET, REG_NEED)
    info["format"] = "xlsx"
    extra = [h for h in header if h not in REG_NEED + REG_OPTIONAL]
    if extra:
        info["notes"].append(f"이 도구가 읽지 않는 열: {extra}")
    quotes: dict[str, str] = {}
    try:
        _, ev_rows = _sheet(path, EVIDENCE_SHEET, ["evidence_id", "quote"])
        quotes = {_s(e["evidence_id"]): _s(e["quote"]) for e in ev_rows if _s(e.get("evidence_id"))}
    except ProbeError as e:
        info["notes"].append(f"근거 탭을 읽지 못해 인용문 없이 진행: {e}")
    for r in sheet:
        eid = _s(r.get("id"))
        if not eid:
            continue
        if _s(r.get("dict_type")) not in ("", "regulatory") or _s(r.get("target_country")) not in ("", TARGET_COUNTRY):
            info["notes"].append(f"{eid}: dict_type · target_country가 대상이 아니라 건너뜀")
            continue
        vs = _s(r["verdict_status"])
        raw_alt = _s(r.get("alternative_expression"))
        alt = split_alternatives(raw_alt)
        if alt is None:
            info["notes"].append(f"{eid}: 대체 표현이 #71 구분 규칙 위반(빈 조각) — 원문 문자열로 두고 표현 지시를 만들지 않는다")
        evid = _s(r.get("evidence_id"))
        evs = [{"external_id": evid, "source_type": _s(r.get("evidence_source_type")) or None, "document": None,
                "quote": quotes.get(evid) or None, "article": _s(r.get("evidence_article")) or None,
                "url": _s(r.get("evidence_url")) or None, "is_primary": True}] if evid else []
        rows.append({"external_id": eid, "regulatory_class": _s(r["regulatory_class"]), "source_expression": _s(r["source_expression"]),
                     "variant_ko": [p for p in _s(r["variant_expressions.ko"]).split("; ") if p],
                     "variant_en": [p for p in _s(r["variant_expressions.en"]).split("; ") if p],
                     "alternative_expression": raw_alt if alt is None else alt,
                     "verdict_status": "regulated" if vs == "rewritable" else vs, "source_verdict_status": vs,
                     "reason": _s(r["reason"]), "evidence": evs, "confirmed_date": _s(r.get("verified_at"))[:10] or None})
    return rows, info


def make_bundle(rows: list[dict[str, Any]], info: dict[str, Any], regulatory_class: str) -> dict[str, Any]:
    """작업의 규제 분류에 적용되는 행만 담은 묶음. 행 조회 분류는 운영처럼 정책 규칙의 `applied_classes`(common 포함)를 따른다
    (`be-handoff.md` 0절). OTC 종류 열쇠(`monograph_key`, 계약 9.1)로 행을 고르는 규칙은 적용하지 않는다."""
    rules = load_policy_rules()
    applied = rules["regulatory_class_map"][regulatory_class]["applied_classes"]
    b = ex.bundle()  # 현지 사전은 합성 묶음 그대로(번역 · 규칙 검사는 규제 행만 쓴다)
    b["regulation"] = {"version": f"regulation@probe:{info['file']}:{info['sha256'][:12]}:{regulatory_class}",
                       "entries": [r for r in rows if r["regulatory_class"] in applied]}
    b["rules"] = rules
    b["bundle_sha256"] = bundle_content_sha256(b)
    return b


def load_glossary(paths: dict[str, Path | None]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """적재 대상 행만(인증 · 성분은 구역 A, 문구는 구역 A이고 적재여부 Y). 순서 = 인증 → 성분 → 문구 파일 순서."""
    out: list[dict[str, Any]] = []
    info: dict[str, Any] = {}
    for kind, (sheet, phrase) in GLOSSARY_SHEETS.items():
        p = paths.get(kind)
        if p is None:
            continue
        _, rows = _sheet(p, sheet, GLOSSARY_NEED + (["적재여부"] if phrase else []))
        kept = 0
        for r in rows:
            if _s(r["구역"]) != "A" or (phrase and _s(r["적재여부"]) != "Y"):
                continue
            enf = _s(r["enforcement"])
            if enf not in ENFORCEMENT:
                raise ProbeError(f"{p.name} {_s(r['id'])}: enforcement가 강제/참고가 아니다({enf!r})")
            cat = _s(r["internal_category"])
            out.append({"glossary_id": _s(r["id"]), "term_ko": _s(r["source_ko"]), "term_target": _s(r["target_text"]),
                        "enforcement": ENFORCEMENT[enf], "term_kind": _s(r["term_kind"]) or None, "target_lang": _s(r["target_lang"]),
                        "internal_category": CATEGORY_ALIAS.get(cat, cat)})
            kept += 1
        info[kind] = {"file": p.name, "sha256": hashlib.sha256(p.read_bytes()).hexdigest(), "rows": len(rows), "loaded": kept}
    info["categories"] = sorted({r["internal_category"] for r in out})
    return out, info


# ---------------------------------------------------------------------------
# 운영 공급 구성(같은 AI 규칙)
# ---------------------------------------------------------------------------
def _entry(r: dict[str, Any]) -> gl.Entry:
    return gl.Entry(r["glossary_id"], r["term_ko"], r["term_target"], r["enforcement"], r["term_kind"])


class Candidates:
    """작업 분류 하나의 후보 행과 선별용 준비본. 준비본(`gl.Prepared`)은 분류마다 한 번만 만든다(성분 용어가 2만여 행이다).
    후보 = 대상 언어 · 작업 분류 ∪ common, 분류가 없으면 common만(통합 D10)."""

    def __init__(self, rows: list[dict[str, Any]], category: str | None):
        cats = {"common"} | ({category} if category else set())
        self.rows = [r for r in rows if r["target_lang"] == TARGET_LANG and r["internal_category"] in cats]
        self.enforced = [r for r in self.rows if r["enforcement"] == "enforced"]
        self._all: gl.Prepared | Exception | None = None
        self._enf: gl.Prepared | Exception | None = None

    def _prep(self, which: str) -> gl.Prepared:
        cur = self._all if which == "all" else self._enf
        if cur is None:
            try:
                cur = gl.Prepared(_entry(r) for r in (self.rows if which == "all" else self.enforced))
            except gl.GlossaryDataError as e:
                cur = e
            if which == "all":
                self._all = cur
            else:
                self._enf = cur
        if isinstance(cur, Exception):
            raise cur
        return cur

    @property
    def all(self) -> gl.Prepared:
        return self._prep("all")

    @property
    def enforced_prepared(self) -> gl.Prepared:
        return self._prep("enforced")


def _terms(rows: list[dict[str, Any]], ids: set[str]) -> list[dict[str, Any]]:
    return [{k: r[k] for k in ("glossary_id", "term_ko", "term_target", "enforcement")} for r in rows if r["glossary_id"] in ids]


def _version(terms: list[dict[str, Any]], kind: str) -> str:
    body = json.dumps({"kind": kind, "rules": gl.SELECT_RULES_VERSION, "terms": terms}, ensure_ascii=False, sort_keys=True)
    return "probe-sha256:" + hashlib.sha256(body.encode("utf-8")).hexdigest()[:16]


def translate_supply(cand: Candidates, targets: list[tuple[str, str]]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """번역 공급(`app/flows/downstream.select_glossary`와 같은 선별 함수 · 같은 실패 구분)과 충돌 제외 기록."""
    try:
        chosen = gl.select(targets, cand.all)
        excl = gl.select_by_block(targets, cand.all).exclusions
    except gl.GlossaryDataError as e:
        return {"status": "failed", "version": None, "reason": f"용어집 선별 실패: {e}", "terms": []}, []
    terms = _terms(cand.rows, {e.glossary_id for e in chosen})
    exclusions = [{"block_key": x.block_key, "reference_id": x.reference_id, "enforced_ids": list(x.enforced_ids), "rule": x.rule} for x in excl]
    return {"status": "ok", "version": _version(terms, "translate"), "reason": None, "terms": terms}, exclusions


def check_supply(cand: Candidates, targets: list[tuple[str, str]]) -> dict[str, Any]:
    """검사 공급 — 강제 용어만(`app/text_check_supply.py`의 (2)). 블록 국소 실패 분리는 하지 않는다(실패면 섹션 공급 실패)."""
    try:
        sel = gl.select_by_block(targets, cand.enforced_prepared)
    except gl.GlossaryDataError as e:
        return {"status": "failed", "version": None, "reason": f"검사 용어 선별 실패: {e}", "terms": []}
    if sel.union_conflicts:
        return {"status": "failed", "version": None, "reason": f"검사 용어 합집합 충돌 {[list(c) for c in sel.union_conflicts]}", "terms": []}
    terms = _terms(cand.enforced, {e.glossary_id for e in sel.entries})
    return {"status": "ok", "version": _version(terms, "text_check:enforced"), "reason": None, "terms": terms}


def instructions_of(cb, blocks: list[dict[str, Any]], regulatory_class: str, target_keys: set[str]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """표현 지시와 검출 기록. 검출 · 억제는 ③-1 판정(`pipeline/handoff/judgment.judge_section`)의 규제 부분과 같은 순서다."""
    ordered = sorted(blocks, key=lambda b: (b["block_order"], b["block_key"]))
    applied = cb.applied_classes(regulatory_class)
    rg_rows = [r for r in cb.regulation.values() if r.regulatory_class in applied]
    specs = [PatternSpec(r.external_id, p) for r in rg_rows for p in r.variant_ko]
    raw = []
    for b in ordered:
        raw.extend(find_matches(b["block_key"], b["source_ko"], specs, "ko"))
    for i, m in enumerate(raw):
        m.match_key = f"rm_{i + 1:03d}"
    live, _sup = resolve_overlaps(raw, {r.external_id for r in rg_rows if r.verdict_status == "allowed"})
    live_keys = {m.match_key for m in live}
    out: list[dict[str, Any]] = []
    detected: list[dict[str, Any]] = []
    for m in raw:
        row = cb.regulation[m.external_id]
        why = None
        if m.match_key not in live_keys:
            why = "allowed 행이거나 억제된 매칭"
        elif _rule_for(cb, "regulatory", row.verdict_status, row.has_alternative).emit_verdict_status != "regulated":
            why = f"판정 {row.verdict_status} — 금지형이 아니다"
        elif not row.alternatives_split:
            why = "대체 표현 없음 또는 구분 규칙 위반 원문"
        elif any(PLACEHOLDER.search(a) for a in row.alternatives_split):
            why = "자리표시자 템플릿 대체 표현(원문 수치 유지, D9)"
        elif m.block_key not in target_keys:
            why = "번역 대상 블록이 아니다"
        detected.append({"block_key": m.block_key, "external_id": m.external_id, "matched_text": m.matched_text,
                         "verdict_status": row.verdict_status, "instruction": why is None, "no_instruction_reason": why})
        if why is None:
            item = {"block_key": m.block_key, "external_id": m.external_id, "matched_text": m.matched_text}
            if item not in out:
                out.append(item)
    return out, detected


# ---------------------------------------------------------------------------
# 고정 입력본
# ---------------------------------------------------------------------------
def load_section(root: Path, image: str, sec: str) -> tuple[list[dict[str, Any]], list[str]]:
    """(섹션 블록 전체, 번역 대상 block_key). 대상 = ④ 라벨 false · ⑤ 로고 false · 비공백 원문(운영의 is_excluded IS FALSE와 같은 조건)."""
    d = root / image
    blocks = json.loads((d / "merge" / f"{sec}.json").read_text(encoding="utf-8"))["blocks"]
    label = {x["block_key"]: x["is_product_label"] for x in json.loads((d / "label" / f"{sec}.json").read_text(encoding="utf-8"))["labels"]}
    logo = {x["block_key"]: x["is_brand_logo"] for x in json.loads((d / "logo" / f"{sec}.json").read_text(encoding="utf-8"))["decisions"]}
    targets = [b["block_key"] for b in blocks
               if label.get(b["block_key"]) is False and logo.get(b["block_key"]) is False and b["source_ko"].strip()]
    return blocks, targets


def plan_cases(root: Path, plan: dict[str, Any]) -> list[dict[str, Any]]:
    """고정 입력본에서 섹션을 고른다. 항목: image · sec · group · blocks · targets · reference(없음)."""
    groups = plan["groups"]
    manifest = json.loads((root / "MANIFEST.json").read_text(encoding="utf-8"))
    group_of = {i["image"]: i["image_group"] for i in manifest["images"]}
    if plan.get("sections"):
        pairs = [(a, b) for a, b in plan["sections"]]
    else:
        pairs = [(i["image"], s["section_key"]) for i in manifest["images"] if i["image_group"] in groups for s in i["sections"]]
    out = []
    for image, sec in pairs:
        g = group_of.get(image)
        if g not in groups:
            raise ProbeError(f"{image}: plan.groups에 그룹 {g!r}의 분류가 없다")
        blocks, tkeys = load_section(root, image, sec)
        out.append({"image": image, "sec": sec, "group": groups[g], "blocks": blocks, "targets": tkeys, "reference": None})
    return out


# ---------------------------------------------------------------------------
# 보존된 검수 화면(N5) 상태 — 기준선 실행 산출물(`docs/ai-baseline/runs/…/artifacts/<id>.json`의 `state`)
# ---------------------------------------------------------------------------
def _n5_block(b: dict[str, Any], section_key: str) -> dict[str, Any]:
    """N5 블록 → 인계 `TextBlock` 모양. N5 상태에는 줄 · OCR 영역이 없어 블록 상자 하나로 합성한다(번역은 줄 정보를 쓰지 않는다)."""
    bb = b["bbox"]
    x, y, w, h = int(bb["x"]), int(bb["y"]), int(bb["w"]), int(bb["h"])
    box = {"x": x, "y": y, "w": w, "h": h}
    text = b["sourceKo"] or ""
    region = {"region_key": f"reg_{b['id']}", "text": text, "score": 1.0, "poly": [(x, y), (x + w, y), (x + w, y + h), (x, y + h)], "bbox": box}
    line = {"line_key": f"line_{b['id']}", "text": text, "bbox": box, "regions": [region]}
    return {"block_key": f"blk_{b['id']}", "section_key": section_key, "block_order": b["blockOrder"], "source_ko": text,
            "source_lines": [line], "bbox": box, "role": b["role"], "ocr_confidence": None}


def n5_cases(plan: dict[str, Any], base: Path) -> list[dict[str, Any]]:
    """그룹마다 `n5_state` 파일의 섹션을 읽는다. 번역 대상 = 포함 섹션(bucket=include) · isExcluded false · 비공백 원문 —
    그 실행에서 서비스가 번역 대상으로 본 블록과 같은 조건이다. 그때의 번역문(`values`)은 비교용 `reference`로 함께 남긴다."""
    want = {(a, b) for a, b in plan["sections"]} if plan.get("sections") else None
    label = plan.get("reference_label", "reference")
    out = []
    for gname, g in plan["groups"].items():
        if not g.get("n5_state"):
            raise ProbeError(f"{gname}: plan.groups에 n5_state 경로가 없다")
        p = Path(g["n5_state"])
        state = json.loads((p if p.is_absolute() else base / p).read_text(encoding="utf-8"))["state"]
        image_of = {i["section_id"]: i["source_key"] for i in state["images"]}
        blocks_of: dict[int, list[dict[str, Any]]] = {}
        for b in state["blocks"]:
            blocks_of.setdefault(b["sectionId"], []).append(b)
        for s in sorted(state["sections"], key=lambda s: (s["source_image_id"], s["section_order"])):
            image, sec = image_of.get(s["id"], f"{gname}-image-{s['source_image_id']}"), f"sec_{s['id']}"
            if want is not None and (image, sec) not in want:
                continue
            raw = sorted(blocks_of.get(s["id"], []), key=lambda b: b["blockOrder"])
            targets = [f"blk_{b['id']}" for b in raw if s["bucket"] == "include" and b["isExcluded"] is False and (b["sourceKo"] or "").strip()]
            ref = {f"blk_{b['id']}": state["values"].get(str(b["id"])) for b in raw}
            out.append({"image": image, "sec": sec, "group": g, "blocks": [_n5_block(b, sec) for b in raw], "targets": targets,
                        "reference": {"label": label, "bucket": s["bucket"], "translations": {k: v for k, v in ref.items() if v and v.strip()}}})
    return out


# ---------------------------------------------------------------------------
# 명령
# ---------------------------------------------------------------------------
def _write(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


def _read(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def cmd_prepare(a) -> None:
    reg_rows, reg_info = load_regulation(a.regulation)
    glossary, gl_info = load_glossary({"cert": a.cert, "ingredient": a.ingredient, "phrase": a.phrase})
    summary = []
    cands: dict[str | None, Candidates] = {}
    bundles: dict[str, tuple[dict[str, Any], Any]] = {}
    plan = _read(a.plan)
    n5 = any(g.get("n5_state") for g in plan["groups"].values())
    for c in (n5_cases(plan, a.plan.resolve().parent) if n5 else plan_cases(a.input_root, plan)):
        image, sec, g = c["image"], c["sec"], c["group"]
        case = f"{image}.{sec}"
        cls = g["regulatory_class"]
        if cls not in bundles:  # 운영 입력 검사를 그대로 통과해야 한다
            b = make_bundle(reg_rows, reg_info, cls)
            bundles[cls] = (b, check_bundle(b, target_country=TARGET_COUNTRY, types=load_type_map()))
        bundle, cb = bundles[cls]
        blocks, tkeys = c["blocks"], c["targets"]
        by_key = {b["block_key"]: b for b in blocks}
        targets = [(k, by_key[k]["source_ko"]) for k in tkeys]
        cat = g.get("category")
        cand = cands[cat] if cat in cands else cands.setdefault(cat, Candidates(glossary, cat))
        supply, exclusions = translate_supply(cand, targets)
        ins, detected = instructions_of(cb, blocks, g["regulatory_class"], set(tkeys))
        req = {**ex.ident("translate", attempt=f"probe-{case}"), "target_country": TARGET_COUNTRY, "target_lang": TARGET_LANG,
               "regulatory_class": g["regulatory_class"], "section_key": sec, "blocks": blocks,
               "targets": [{"block_key": k, "revision": 0} for k in tkeys], "instructions": ins, "glossary": supply, "bundle": bundle}
        row = {"case": case, "regulatory_class": g["regulatory_class"], "category": g.get("category"), "blocks": len(blocks),
               "targets": len(tkeys), "glossary_status": supply["status"], "glossary_reason": supply["reason"],
               "enforced": sum(t["enforcement"] == "enforced" for t in supply["terms"]),
               "reference": sum(t["enforcement"] == "reference" for t in supply["terms"]),
               "conflict_exclusions": len(exclusions), "instructions": len(ins), "regulation_matches": len(detected)}
        _write(a.out / "requests" / f"{case}.json",
               {"case": case, "image": image, **row, "request": req, "check_glossary": check_supply(cand, targets),
                "conflict_exclusions_detail": exclusions, "regulation_detected": detected, "prior_translations": c["reference"]})
        summary.append(row)
        print(f"{case} [{row['regulatory_class']}] 대상 {row['targets']}/{row['blocks']} · 용어 {supply['status']} "
              f"강제 {row['enforced']} 참고 {row['reference']} 충돌 제외 {row['conflict_exclusions']} · "
              f"규제 검출 {row['regulation_matches']} → 지시 {row['instructions']}" + (f" · {supply['reason']}" if supply["reason"] else ""))
    _write(a.out / "prepare.json", {"regulation": {**reg_info, "rows": len(reg_rows),
                                                   "bundles": {c: {"rows": len(b["regulation"]["entries"]), "bundle_sha256": b["bundle_sha256"]}
                                                               for c, (b, _) in bundles.items()}},
                                    "glossary": gl_info, "select_rules": gl.SELECT_RULES_VERSION, "cases": summary})
    for n in reg_info["notes"]:
        print("규제사전:", n)
    print(f"규제 행 {len(reg_rows)} · 용어 행 {len(glossary)} · 용어집 분류 {gl_info['categories']} · 섹션 {len(summary)} → {a.out}")


class Recorder:
    """모델에 실제로 보낸 프롬프트 · 페이로드를 남긴다."""

    def __init__(self, inner):
        self.inner, self.calls = inner, []

    def __call__(self, prompt, payload, image):
        call = {"prompt": prompt, "payload": json.loads(payload), "elapsed_s": None}
        self.calls.append(call)
        t0 = time.monotonic()
        try:
            reply = self.inner(prompt, payload, image)
            call["finish_reason"] = getattr(reply, "finish_reason", None)
            return reply
        finally:
            call["elapsed_s"] = round(time.monotonic() - t0, 2)


# ---------------------------------------------------------------------------
# 다른 공급자 모델 비교(실험 전용 — 서비스 pipeline/ 코드는 바꾸지 않는다). 모델 이름으로 호출자를 고른다:
# claude-* → Anthropic, gpt-* → OpenAI, 나머지 → Gemini. --effort를 주면 세 공급자에 같은 사고 단계를 건다
# (Gemini thinking_level · Claude output_config.effort · OpenAI reasoning.effort). 없으면 모델 기본값(이전 동작).
# Claude · OpenAI에는 온도를 보내지 않는다(Claude는 400, GPT-6.x 지원 여부 미확인) — 기록에 남긴다.
# 형식 강제(strict) 스키마는 모든 속성이 필수라 translation · reason을 null 허용으로 바꿨다. parse_response가 그대로 받는다.
# ---------------------------------------------------------------------------
_NULLABLE_STR = {"anyOf": [{"type": "string"}, {"type": "null"}]}
STRICT_TRANSLATE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"blocks": {"type": "array", "items": {
        "type": "object",
        "properties": {"id": {"type": "string"}, "translation": _NULLABLE_STR, "failed": {"type": "boolean"}, "reason": _NULLABLE_STR},
        "required": ["id", "translation", "failed", "reason"], "additionalProperties": False}}},
    "required": ["blocks"], "additionalProperties": False,
}
KEY_ENVS = {"anthropic": "ANTHROPIC_API_KEY", "openai": "OPENAI_API_KEY", "gemini": "GEMINI_API_KEY"}


def provider_of(model: str) -> str:
    return "anthropic" if model.startswith("claude-") else "openai" if model.startswith("gpt-") else "gemini"


def load_env_file(path: Path | None) -> None:
    """KEY=값 줄만 읽어 아직 없는 환경변수에만 넣는다. 값은 출력하지 않는다."""
    import os  # noqa: PLC0415

    if path is None or not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = (s.strip() for s in line.split("=", 1))
        v = v.strip('"').strip("'")
        if k and v and not os.environ.get(k):
            os.environ[k] = v


def _key(provider: str) -> str:
    import os  # noqa: PLC0415

    from pipeline.vlm import VlmError  # noqa: PLC0415

    k = os.environ.get(KEY_ENVS[provider])
    if not k:
        raise VlmError(f"환경변수 {KEY_ENVS[provider]}가 없다(--env-file 파일에 넣거나 환경변수로 설정)")
    return k


class ProbeGeminiTranslate:
    """기본 Gemini 번역 호출자와 같고 thinking_level만 더 건다."""

    def __init__(self, model: str, temperature: float, timeout_s: float, effort: str | None) -> None:
        self.config = {"model": model, "temperature": temperature, "timeout_s": timeout_s, "effort": effort}
        self._client = None

    def __call__(self, prompt, payload, image):
        from pipeline.vlm import TRANSLATE_RESPONSE_SCHEMA, LlmReply, VlmError  # noqa: PLC0415

        try:
            from google import genai  # noqa: PLC0415
            from google.genai import types as gt  # noqa: PLC0415

            if self._client is None:
                self._client = genai.Client(api_key=_key("gemini"), http_options=gt.HttpOptions(timeout=int(self.config["timeout_s"] * 1000)))
            extra = {"thinking_config": gt.ThinkingConfig(thinking_level=gt.ThinkingLevel[self.config["effort"].upper()])} if self.config["effort"] else {}
            conf = gt.GenerateContentConfig(temperature=self.config["temperature"], response_mime_type="application/json",
                                            response_schema=TRANSLATE_RESPONSE_SCHEMA,
                                            automatic_function_calling=gt.AutomaticFunctionCallingConfig(disable=True), **extra)
            resp = self._client.models.generate_content(model=self.config["model"], contents=[prompt, payload], config=conf)
            um = getattr(resp, "usage_metadata", None)
            usage = um.model_dump(mode="json", exclude_none=True) if um is not None else None
            fr = resp.candidates[0].finish_reason if resp.candidates else None
        except VlmError:
            raise
        except Exception as e:  # noqa: BLE001
            raise VlmError(f"LLM 호출 실패 model={self.config['model']}", e) from e
        return LlmReply(text=resp.text or "", usage=usage, finish_reason=str(fr) if fr is not None else None)


class ProbeClaudeTranslate:
    """Anthropic Messages API. 프롬프트와 페이로드를 Gemini처럼 사용자 메시지 하나에 두 덩어리로 넣는다.
    모델 대체(fallbacks)는 켜지 않는다 — 켜면 이 모델 결과에 다른 모델 답이 섞인다. 거절 · 잘림은 호출 실패로 올린다."""

    def __init__(self, model: str, timeout_s: float, effort: str | None, max_tokens: int = 16000) -> None:
        self.config = {"model": model, "timeout_s": timeout_s, "effort": effort, "max_tokens": max_tokens, "temperature": "미적용"}
        self._client = None

    def __call__(self, prompt, payload, image):
        from pipeline.vlm import LlmReply, VlmError  # noqa: PLC0415

        try:
            import anthropic  # noqa: PLC0415

            if self._client is None:
                self._client = anthropic.Anthropic(api_key=_key("anthropic"), timeout=self.config["timeout_s"], max_retries=0)
            oc: dict[str, Any] = {"format": {"type": "json_schema", "schema": STRICT_TRANSLATE_SCHEMA}}
            if self.config["effort"]:
                oc["effort"] = self.config["effort"]
            resp = self._client.messages.create(
                model=self.config["model"], max_tokens=self.config["max_tokens"], output_config=oc,
                messages=[{"role": "user", "content": [{"type": "text", "text": prompt}, {"type": "text", "text": payload}]}])
        except Exception as e:  # noqa: BLE001
            raise VlmError(f"LLM 호출 실패 model={self.config['model']}", e) from e
        if resp.stop_reason in ("refusal", "max_tokens"):
            raise VlmError(f"LLM 응답 중단 model={self.config['model']} stop_reason={resp.stop_reason}")
        u = resp.usage
        usage = {"prompt_token_count": u.input_tokens, "candidates_token_count": u.output_tokens,
                 "thoughts_token_count": getattr(u.output_tokens_details, "thinking_tokens", None) if u.output_tokens_details else None,
                 "raw": u.model_dump(mode="json", exclude_none=True)}
        text = next((b.text for b in resp.content if b.type == "text"), "")
        return LlmReply(text=text, usage=usage, finish_reason=resp.stop_reason)


class ProbeOpenAITranslate:
    """OpenAI Responses API + Structured Outputs(strict). 실제 적용된 reasoning.effort를 사용량 기록에 남긴다."""

    def __init__(self, model: str, timeout_s: float, effort: str | None) -> None:
        self.config = {"model": model, "timeout_s": timeout_s, "effort": effort, "temperature": "미적용"}
        self._client = None

    def __call__(self, prompt, payload, image):
        from pipeline.vlm import LlmReply, VlmError  # noqa: PLC0415

        try:
            import openai  # noqa: PLC0415

            if self._client is None:
                self._client = openai.OpenAI(api_key=_key("openai"), timeout=self.config["timeout_s"], max_retries=0)
            kw: dict[str, Any] = {"reasoning": {"effort": self.config["effort"]}} if self.config["effort"] else {}
            resp = self._client.responses.create(
                model=self.config["model"], store=False,
                input=[{"role": "user", "content": [{"type": "input_text", "text": prompt}, {"type": "input_text", "text": payload}]}],
                text={"format": {"type": "json_schema", "name": "translation", "schema": STRICT_TRANSLATE_SCHEMA, "strict": True}}, **kw)
        except Exception as e:  # noqa: BLE001
            raise VlmError(f"LLM 호출 실패 model={self.config['model']}", e) from e
        if resp.status != "completed":
            why = resp.incomplete_details.reason if resp.incomplete_details else None
            raise VlmError(f"LLM 응답 미완료 model={self.config['model']} status={resp.status} reason={why}")
        u = resp.usage
        usage = {"prompt_token_count": u.input_tokens if u else None, "candidates_token_count": u.output_tokens if u else None,
                 "thoughts_token_count": u.output_tokens_details.reasoning_tokens if u else None,
                 "applied_effort": resp.reasoning.effort if resp.reasoning else None,
                 "raw": u.model_dump(mode="json", exclude_none=True) if u else None}
        return LlmReply(text=resp.output_text or "", usage=usage, finish_reason=resp.status)


def make_assistant(cfg: dict[str, Any], effort: str | None):
    t = cfg["translate"]
    p = provider_of(t["model"])
    if p == "anthropic":
        return ProbeClaudeTranslate(t["model"], t["timeout_s"], effort)
    if p == "openai":
        return ProbeOpenAITranslate(t["model"], t["timeout_s"], effort)
    return ProbeGeminiTranslate(t["model"], t["temperature"], t["timeout_s"], effort) if effort else tr.default_assistant(cfg)


def cmd_translate(a) -> None:
    load_env_file(a.env_file)
    ov = list(a.override) + ([f"translate.prompt_path={Path(a.prompt).resolve().as_posix()}"] if a.prompt else [])
    cfg = load_config(overrides=ov)
    for f in sorted((a.out / "requests").glob("*.json")):
        item = _read(f)
        if a.only and item["case"] not in a.only:
            continue
        req = item["request"]
        if a.no_glossary:  # 비교용 — 용어 목록만 비운다(정상 0건 공급과 같은 모양). 표현 지시 · 묶음은 그대로다
            req = {**req, "glossary": {"status": "ok", "version": "probe-no-glossary", "reason": None, "terms": []}}
        for _ in range(a.repeat):
            inner = ex.FakeTranslate(None) if a.fake else make_assistant(cfg, a.effort)
            llm = Recorder(inner)
            rep = translation.run_translate(req, cfg, llm=llm).model_dump(mode="json")
            n = len(list((a.out / "runs").glob(f"{a.variant}__{item['case']}__*.json"))) + 1
            call = llm.calls[0] if llm.calls else None
            _write(a.out / "runs" / f"{a.variant}__{item['case']}__{n}.json",
                   {"variant": a.variant, "case": item["case"], "run": n, "fake_model": a.fake, "glossary_supplied": not a.no_glossary,
                    "prompt_path": cfg["translate"]["prompt_path"], "elapsed_s": call["elapsed_s"] if call else None,
                    "provider": provider_of(cfg["translate"]["model"]), "effort": a.effort,
                    "assistant_config": getattr(inner, "config", None), "finish_reason": call.get("finish_reason") if call else None,
                    "prompt_sha256": hashlib.sha256(call["prompt"].encode("utf-8")).hexdigest() if call else None,
                    "model_payload": call["payload"] if call else None, "report": rep})
            if call:
                (a.out / "runs" / f"{a.variant}.prompt.md").write_text(call["prompt"], encoding="utf-8")
            done = [b for b in (rep.get("payload") or {}).get("blocks") or [] if b.get("trans_1")]
            print(f"[{a.variant} #{n}] {item['case']}: {rep['outcome']} 번역 {len(done)}/{item['targets']} "
                  f"{(rep.get('failure') or {}).get('message', '')[:160]}", flush=True)


def _translations(run: dict[str, Any]) -> dict[str, str]:
    return {b["block_key"]: b["trans_1"] for b in (run["report"].get("payload") or {}).get("blocks") or [] if b.get("trans_1")}


def _fold(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip().casefold()


def cmd_check(a) -> None:
    for f in sorted((a.out / "runs").glob("*__*__*.json")):
        run = _read(f)
        item = _read(a.out / "requests" / f"{run['case']}.json")
        req, trans = item["request"], _translations(run)
        cb = check_bundle(req["bundle"], target_country=TARGET_COUNTRY, types=load_type_map())
        creq = {**ex.ident("text_check", attempt=f"probe-{run['case']}"), "target_country": TARGET_COUNTRY,
                "regulatory_class": req["regulatory_class"], "section_key": req["section_key"], "blocks": req["blocks"],
                "targets": [{"block_key": k, "revision": 1, "text": t} for k, t in trans.items()],
                "glossary": item["check_glossary"], "bundle": req["bundle"]}
        rep = translation.run_text_check(creq).model_dump(mode="json")
        ins = []
        for i in req["instructions"]:
            alts = cb.regulation[i["external_id"]].alternatives_split or []
            t = trans.get(i["block_key"])
            ins.append({**i, "alternatives": alts, "translated": t is not None,
                        # 문자열 포함 여부만 본다 — 대체 표현을 풀어 쓴 번역은 '없음'으로 나온다. 반영 판단은 사람이 한다
                        "alternatives_found": [x for x in alts if t is not None and _fold(x) in _fold(t)]})
        _write(a.out / "check" / f.name, {"variant": run["variant"], "case": run["case"], "run": run["run"], "text_check": rep, "instructions": ins})
        blocks = (rep.get("payload") or {}).get("blocks") or []
        flags = [x for b in blocks for x in b["flags"]]
        terms = [t["status"] for b in blocks for t in b["terms"]]
        print(f"{f.name}: 검사 {rep['outcome']} {(rep.get('failure') or {}).get('message', '')[:120]} · 강제 용어 적용 {terms.count('applied')} "
              f"미적용 {terms.count('unapplied')} 판단 불가 {terms.count('unverifiable')} · 영어 규제 재대조 {sum(x['type'] == 'regulatory' for x in flags)} · "
              f"지시 {len(ins)}건 중 대체 표현 문자열 포함 {sum(bool(i['alternatives_found']) for i in ins)}")


PAGE_CSS = """
body{font:14px/1.5 system-ui,'Malgun Gothic',sans-serif;margin:16px;color:#1c1c1c;background:#fff}
h2{margin:28px 0 6px;font-size:16px} table{border-collapse:collapse;width:100%;table-layout:fixed}
th,td{border:1px solid #d5d5d5;padding:6px 8px;vertical-align:top;word-break:break-word} th{background:#f2f2f2;text-align:left}
.k{width:70px;color:#666} .ctx{color:#999} .note{font-size:12px;margin-top:4px}
.ins{color:#8a4b00} .ok{color:#0a6b2d} .bad{color:#b3261e} .ref{color:#555} .meta{color:#666;font-size:12px}
"""


def cmd_page(a) -> None:
    runs: dict[str, list[dict[str, Any]]] = {}
    for f in sorted((a.out / "runs").glob("*__*__*.json")):
        r = _read(f)
        c = a.out / "check" / f.name
        r["check"] = _read(c) if c.exists() else None
        runs.setdefault(r["case"], []).append(r)
    e = html.escape
    parts = [f"<!doctype html><meta charset='utf-8'><title>번역 실측 검수</title><style>{PAGE_CSS}</style>",
             "<h1>번역 실측 검수</h1><p class='meta'>입력은 로컬에서 만든 것이다(BE DB 적재본 아님). 「대체 표현 문자열」 표시는 문자열 포함 여부일 뿐이다.</p>"]
    for case, rs in runs.items():
        item = _read(a.out / "requests" / f"{case}.json")
        req = item["request"]
        targets = {t["block_key"] for t in req["targets"]}
        ins_of: dict[str, list[dict[str, Any]]] = {}
        for i in req["instructions"]:
            ins_of.setdefault(i["block_key"], []).append(i)
        terms = req["glossary"]["terms"]
        prior = item.get("prior_translations")  # 보존된 실행의 번역문(비교용 — 조건이 다르다)
        heads = (f"<th>{e(prior['label'])} (보존된 번역)</th>" if prior else "") + "".join(
            f"<th>{e(r['variant'])} #{r['run']}{' (가짜 모델)' if r['fake_model'] else ''}"
            f"{'' if r.get('glossary_supplied', True) else ' — 용어집 없이 번역'}</th>" for r in rs)
        parts.append(f"<h2>{e(case)} — {e(req['regulatory_class'])} · 용어집 분류 {e(str(item['category']))}</h2>"
                     f"<p class='meta'>용어 공급 {e(req['glossary']['status'])} {e(req['glossary']['reason'] or '')} · 강제 {item['enforced']} · 참고 {item['reference']} · "
                     f"표현 지시 {item['instructions']}</p><table><tr><th class='k'>블록</th><th>원문</th>{heads}</tr>")
        for b in sorted(req["blocks"], key=lambda b: b["block_order"]):
            k, src = b["block_key"], b["source_ko"]
            notes = []
            if k in targets:
                hit = gl.select([(k, src)], [gl.Entry(t["glossary_id"], t["term_ko"], t["term_target"], t["enforcement"]) for t in terms]) if terms else []
                for h in hit:
                    notes.append(f"<div class='note ref'>{'강제' if h.enforcement == 'enforced' else '참고'} 용어 {e(h.term_ko)} → {e(h.term_target)}</div>")
                for i in ins_of.get(k, []):
                    notes.append(f"<div class='note ins'>지시 {e(i['external_id'])}: 「{e(i['matched_text'])}」를 그대로 옮기지 않기</div>")
            cells = ""
            for r in rs:
                t = _translations(r).get(k)
                extra = []
                chk = r["check"]
                if chk and t is not None:
                    for i in chk["instructions"]:
                        if i["block_key"] == k:
                            found = i["alternatives_found"]
                            extra.append(f"<div class='note {'ok' if found else 'ins'}'>대체 표현 문자열 {'포함: ' + e('; '.join(found)) if found else '없음(사람 확인)'}"
                                         f"<br>후보: {e('; '.join(i['alternatives']))}</div>")
                    cb_ = next((x for x in (chk["text_check"].get("payload") or {}).get("blocks") or [] if x["block_key"] == k), None)
                    if cb_:
                        names = {x["glossary_id"]: x for x in item["check_glossary"]["terms"]}
                        for x in cb_["terms"]:
                            n = names.get(x["glossary_id"], {})
                            cls = {"applied": "ok", "unapplied": "bad"}.get(x["status"], "ins")
                            extra.append(f"<div class='note {cls}'>강제 용어 {e(n.get('term_target', x['glossary_id']))}: {e(x['status'])}</div>")
                        for x in cb_["flags"]:
                            if x["type"] == "regulatory":
                                extra.append(f"<div class='note bad'>영어 규제 재대조 {e(x['external_id'])}: 「{e(x['problem_text'])}」</div>")
                body = e(t) if t is not None else ("<span class='ctx'>—</span>" if k not in targets else "<span class='bad'>번역 없음</span>")
                cells += f"<td>{body}{''.join(extra)}</td>"
            if prior:
                pt = prior["translations"].get(k)
                cells = f"<td class='ref'>{e(pt) if pt else '<span class=ctx>—</span>'}</td>" + cells
            parts.append(f"<tr><td class='k{'' if k in targets else ' ctx'}'>{e(k)}</td><td{'' if k in targets else ' class=ctx'}>{e(src)}{''.join(notes)}</td>{cells}</tr>")
        parts.append("</table>")
    out = a.out / "review.html"
    out.write_text("\n".join(parts), encoding="utf-8")
    print(f"검수 화면 {out} (섹션 {len(runs)})")


CONFIRM_CSS = """
body{font:14px/1.55 system-ui,'Malgun Gothic',sans-serif;margin:20px auto;max-width:1080px;padding:0 16px;color:#1c1c1c;background:#fff}
h1{font-size:20px;margin:0 0 6px} h2{font-size:16px;margin:30px 0 8px;border-bottom:2px solid #1c1c1c;padding-bottom:4px}
.how{background:#f4f6fa;border:1px solid #cfd6e4;border-radius:8px;padding:10px 14px;margin:12px 0}
.card{border:1px solid #cfcfcf;border-radius:8px;margin:12px 0;padding:10px 14px}
.id{display:inline-block;min-width:34px;font-weight:700;font-size:16px}
.sev{display:inline-block;padding:1px 8px;border-radius:10px;font-size:12px;font-weight:600;margin-right:6px;border:1px solid}
.critical{color:#8f1d16;border-color:#8f1d16;background:#fdecea} .major{color:#8a4b00;border-color:#8a4b00;background:#fff4e0}
.minor{color:#3b5b00;border-color:#6b8f1f;background:#f2f8e4} .ask{color:#22407a;border-color:#22407a;background:#e9eef9}
.spot{color:#555;border-color:#999;background:#f3f3f3}
.loc{color:#666;font-size:12px} .src{background:#fafafa;border-left:3px solid #999;padding:6px 10px;margin:8px 0;white-space:pre-wrap}
table{border-collapse:collapse;width:100%;margin:6px 0} td{border:1px solid #dcdcdc;padding:5px 8px;vertical-align:top;white-space:pre-wrap;word-break:break-word}
table.cmp{table-layout:fixed} table.cmp th{border:1px solid #dcdcdc;background:#f2f2f2;padding:5px 8px;text-align:left;font-size:13px}
table.cmp td{padding:6px;white-space:normal} table.sum th,table.sum td{border:1px solid #dcdcdc;padding:5px 8px;text-align:left;white-space:normal}
.run{border:1px solid #e2e2e2;border-radius:6px;padding:6px 8px;margin:0 0 6px;white-space:pre-wrap;word-break:break-word}
.run.hit{background:#fff6f5;border-color:#e3a8a3} .rnd{font-size:11px;color:#777;margin-bottom:2px}
.flag{margin-top:5px;font-size:12px;font-weight:600;color:#8f1d16;white-space:normal} mark{background:#ffe27a;padding:0 1px}
.tally{font-weight:400;font-size:12px;color:#666;margin-left:4px} .tally.bad{color:#8f1d16;font-weight:600}
details{margin-top:4px} summary{cursor:pointer;color:#555;font-size:12px} .other{margin:8px 0 0;font-size:13px}
.why{margin:6px 0 2px} .basis{color:#555;font-size:13px}
"""
TYPE_KO = {"translation_meaning_error": "의미 오류", "translation_fact_error": "사실 추가 · 변경", "translation_missing": "번역 없음",
           "decision_wrong": "규제 표현 처리", "content_extra_or_duplicate": "원문 밖 내용 추가", "translation_naturalness": "자연스러움"}


def cmd_confirm(a) -> None:
    """1차 검수 결과(--review JSON)를 사용자 확인용 화면으로 만든다. 항목마다 번호를 붙여 채팅으로 번호만 답할 수 있게 한다.
    review 형식: {title, scope, labels{variant: 표시 이름}, columns[옆으로 나란히 놓을 variant — 없으면 labels 전부],
    findings[{id, case, block, type, severity, summary, basis, affected{"variant#run": 표시한 이유}, highlight[문제 구간 문자열]}],
    questions[{id, case, block, summary, basis, affected?}], spot_check[{id, case, block}]} — 번역문은 runs/에서 가져온다.
    columns에 없는 variant와 보존된 번역은 항목마다 「그 밖의 실행 보기」에 접어 둔다."""
    review = _read(a.review)
    labels = review.get("labels", {})
    e = html.escape
    cache: dict[str, tuple[dict[str, Any], dict[str, dict[str, str]]]] = {}

    def load(case: str):
        if case not in cache:
            item = _read(a.out / "requests" / f"{case}.json")
            runs = {}
            for p in sorted((a.out / "runs").glob(f"*__{case}__*.json")):
                r = _read(p)
                runs[f"{r['variant']}#{r['run']}"] = {b["block_key"]: (b["trans_1"], b["error"]) for b in (r["report"].get("payload") or {}).get("blocks") or []}
            cache[case] = (item, runs)
        return cache[case]

    columns = review.get("columns") or list(labels)  # 나란히 놓을 variant(모델 · 조건). 나머지는 접어 둔다

    def marks_of(x: dict[str, Any]) -> dict[str, str]:
        """affected: ["variant#run", …] 또는 {"variant#run": "표시한 이유"} → {실행: 이유}."""
        a_ = x.get("affected") or {}
        return dict(a_) if isinstance(a_, dict) else {k: "" for k in a_}

    def shown(text: str | None, err: str | None, spans: list[str]) -> str:
        if not text:
            return f"<i>번역 없음 — {e(err or '')}</i>"
        out = e(text)
        for s in spans:  # 문제로 본 구간 강조(표시된 번역에만)
            out = out.replace(e(s), f"<mark>{e(s)}</mark>")
        return out

    def variant_cell(v: str, runs: dict[str, dict[str, tuple]], block: str, marks: dict[str, str], spans: list[str]) -> tuple[str, int, int]:
        """한 variant의 실행들을 같은 번역끼리 묶어 보여 준다. 반환: (HTML, 표시된 실행 수, 전체 실행 수)."""
        keys = sorted(k for k in runs if k.split("#")[0] == v)
        groups: dict[tuple, list[str]] = {}
        for k in keys:
            groups.setdefault((runs[k].get(block, (None, "이 실행에 없음")), marks.get(k)), []).append(k)
        cell = ""
        for ((text, err), why), ks in groups.items():
            hit = why is not None
            rounds = " · ".join(k.split("#")[1] for k in ks) + "회차"
            reason = f"<div class='flag'>⚑ {e(why) if why else '1차 검수에서 문제로 본 번역'}</div>" if hit else ""
            cell += f"<div class='run{' hit' if hit else ''}'><div class='rnd'>{rounds}</div>{shown(text, err, spans if hit else [])}{reason}</div>"
        return cell or "<div class='run'><i>실행 없음</i></div>", sum(k in marks for k in keys), len(keys)

    def body(x: dict[str, Any]) -> str:
        case, block = x["case"], x["block"]
        item, runs = load(case)
        src = next(b["source_ko"] for b in item["request"]["blocks"] if b["block_key"] == block)
        marks, spans = marks_of(x), x.get("highlight") or []
        heads, cells = "", ""
        for v in columns:
            cell, n_hit, n_all = variant_cell(v, runs, block, marks, spans)
            tally = f"<span class='tally{' bad' if n_hit else ''}'>{'문제 ' + str(n_hit) + '/' + str(n_all) + '회' if marks else str(n_all) + '회 실행'}</span>"
            heads += f"<th>{e(labels.get(v, v))} {tally}</th>"
            cells += f"<td>{cell}</td>"
        html_ = f"<div class='loc'>{e(case)} · {e(block)}</div><div class='src'>{e(src)}</div><table class='cmp'><tr>{heads}</tr><tr>{cells}</tr></table>"
        rest = [v for v in sorted({k.split('#')[0] for k in runs}) if v not in columns]
        extra = ""
        prior = item.get("prior_translations") or {}
        if prior.get("translations", {}).get(block):
            extra += f"<div class='other'><b>{e(prior['label'])} (보존된 번역)</b><div class='run'>{e(prior['translations'][block])}</div></div>"
        for v in rest:
            cell, n_hit, n_all = variant_cell(v, runs, block, marks, spans)
            extra += f"<div class='other'><b>{e(labels.get(v, v))}</b>{' — 문제 ' + str(n_hit) + '/' + str(n_all) + '회' if n_hit else ''}{cell}</div>"
        if extra:
            html_ += f"<details><summary>그 밖의 실행 보기</summary>{extra}</details>"
        return html_

    parts = [f"<!doctype html><meta charset='utf-8'><title>{e(review['title'])}</title><style>{CONFIRM_CSS}</style>",
             f"<h1>{e(review['title'])}</h1><div class='basis'>{e(review.get('scope', ''))}</div>",
             "<div class='how'><b>답하는 법</b> — 번호만 채팅으로 보내 주세요. 예: 「1 동의 · 4 결함 아님 · 7 심각도 minor · Q2 결함 맞음 · S3 문제 있음」. "
             "말하지 않은 번호는 판단 보류로 둡니다. 모델(조건)을 옆으로 나란히 놓았고, ⚑ 표시가 1차 검수에서 문제로 본 번역입니다 — "
             "표시 아래에 이유를 적고 문제 구간은 노란색으로 칠했습니다. 이 화면의 판정은 에이전트 1차 검수이며 확정이 아닙니다.</div>"]
    order = {"critical": 0, "major": 1, "minor": 2}
    findings = sorted(review.get("findings", []), key=lambda f: (order.get(f["severity"], 9), f["id"]))
    # 모델별 요약 — 결함 후보가 한 번이라도 나온 항목 수와 표시된 실행 수
    rows = ""
    for sev in ("critical", "major", "minor"):
        fs = [f for f in findings if f["severity"] == sev]
        tds = ""
        for v in columns:
            hit_items = sum(any(k.split("#")[0] == v for k in marks_of(f)) for f in fs)
            hit_runs = sum(k.split("#")[0] == v for f in fs for k in marks_of(f))
            tds += f"<td>{hit_items}건 <span class='loc'>(표시된 번역 {hit_runs}개)</span></td>"
        rows += f"<tr><td><span class='sev {sev}'>{sev}</span> 후보 {len(fs)}건 중</td>{tds}</tr>"
    parts.append("<h2>모델별 요약</h2><table class='sum'><tr><th></th>" + "".join(f"<th>{e(labels.get(v, v))}</th>" for v in columns) + f"</tr>{rows}</table>"
                 "<div class='basis'>실행 횟수가 모델마다 다를 수 있습니다. 각 항목의 「문제 n/m회」를 함께 보세요.</div>")
    for sev, title in (("critical", "결함 후보 — critical"), ("major", "결함 후보 — major"), ("minor", "결함 후보 — minor")):
        fs = [f for f in findings if f["severity"] == sev]
        if fs:
            parts.append(f"<h2>{title} ({len(fs)}건)</h2>")
        for f in fs:
            parts.append(f"<div class='card'><span class='id'>{e(str(f['id']))}</span><span class='sev {sev}'>{sev}</span>"
                         f"<b>{e(TYPE_KO.get(f['type'], f['type']))}</b><div class='why'>{e(f['summary'])}</div>"
                         f"<div class='basis'>근거: {e(f.get('basis', '—'))}</div>{body(f)}</div>")
    if review.get("questions"):
        parts.append(f"<h2>결함인지 판단이 필요한 것 ({len(review['questions'])}건)</h2>")
        for q in review["questions"]:
            parts.append(f"<div class='card'><span class='id'>{e(str(q['id']))}</span><span class='sev ask'>판단 필요</span>"
                         f"<div class='why'>{e(q['summary'])}</div><div class='basis'>근거: {e(q.get('basis', '—'))}</div>"
                         f"{body(q)}</div>")
    if review.get("spot_check"):
        parts.append(f"<h2>이상 없다고 본 블록 중 무작위 표본 ({len(review['spot_check'])}건)</h2>"
                     "<div class='basis'>1차 검수가 놓친 것이 있는지 확인하는 용도입니다. 문제가 보이면 번호를 알려 주세요.</div>")
        for s in review["spot_check"]:
            parts.append(f"<div class='card'><span class='id'>{e(str(s['id']))}</span><span class='sev spot'>표본</span>{body(s)}</div>")
    out = a.out / (a.review.stem + ".html")
    out.write_text("\n".join(parts), encoding="utf-8")
    print(f"확인 화면 {out} — 결함 후보 {len(findings)} · 판단 필요 {len(review.get('questions', []))} · 표본 {len(review.get('spot_check', []))}")


def main() -> None:
    for s in (sys.stdout, sys.stderr):
        s.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="⑧ 번역 실측 도구")
    ap.add_argument("cmd", choices=["prepare", "translate", "check", "page", "confirm"])
    ap.add_argument("--review", type=Path, help="confirm: 1차 검수 결과 JSON")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--input-root", type=Path, help="고정 입력본 downstream-input-v1 폴더")
    ap.add_argument("--plan", type=Path, help="그룹별 분류와 대상 섹션 JSON")
    ap.add_argument("--regulation", type=Path, help="규제사전 xlsx 또는 정규화 regulation.json")
    ap.add_argument("--cert", type=Path, help="인증 용어집 xlsx")
    ap.add_argument("--ingredient", type=Path, help="성분 용어집 xlsx")
    ap.add_argument("--phrase", type=Path, help="문구 용어집 xlsx")
    ap.add_argument("--variant", default="v1", help="번역 결과 묶음 이름(프롬프트 변형 구분)")
    ap.add_argument("--prompt", help="프롬프트 파일(없으면 config 기본 프롬프트)")
    ap.add_argument("--only", action="append", help="이 case만(여러 번 가능) — 예: GS-01_002.sec_1_03")
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--override", action="append", default=[], help="설정 override '표.키=값'")
    ap.add_argument("--fake", action="store_true", help="가짜 모델(과금 없음 · 연결 확인용)")
    ap.add_argument("--effort", choices=["low", "medium", "high"], help="사고 단계(세 공급자 공통). 없으면 모델 기본값")
    ap.add_argument("--env-file", type=Path, help="API 키 파일(KEY=값 줄). 이미 있는 환경변수는 덮지 않는다")
    ap.add_argument("--no-glossary", action="store_true", help="용어 목록을 비우고 번역(용어집 반영 전후 비교용 · 표현 지시는 그대로)")
    a = ap.parse_args()
    if a.cmd == "prepare" and not (a.plan and a.regulation):
        ap.error("prepare에는 --plan · --regulation이 필요하다(고정 입력본을 쓰면 --input-root도)")
    try:
        if a.cmd == "confirm" and not a.review:
            ap.error("confirm에는 --review가 필요하다")
        {"prepare": cmd_prepare, "translate": cmd_translate, "check": cmd_check, "page": cmd_page, "confirm": cmd_confirm}[a.cmd](a)
    except ProbeError as e:
        sys.exit(f"오류: {e}")


if __name__ == "__main__":
    main()
