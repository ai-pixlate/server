"""⑧ 번역 · 번역문 검사 — 운영 인계 [통합 D9-2 · D9-3 · 5.25 · 5.31 · 5.32 ⑧ 재시도].

번역(`run_translate`)
- 대상: BE가 지정한 블록(포함 섹션 · 라벨 false · 로고 false · 비공백 원문). 재시도면 이번 실패 대상만. `preserved`(이미 채택된 성공분)는
  문맥으로만 쓰고 결과를 돌려주지 않는다 — 기존 성공분 · 사용자 수정값을 덮어쓰지 않는다.
- 결과: 대상마다 completed(번역문 · 해시) 또는 failed(사유). 전부 성공 → completed, 일부라도 실패 → failed + 성공분 payload
  (부분 실패), 대상 0 → skipped. 호출 · 응답 구조 실패는 대상 전체 failed다(일부를 임의 성공으로 추출하지 않음).
- 표현 지시는 외부 ID로만 받고 대체 표현은 **고정 묶음에서** 꺼낸다(BE 문자열을 그대로 믿지 않음). 서비스 판정 regulated +
  구분된 대체 표현 배열만 지시가 된다. 템플릿(자리표시자) · allowed · conditional · 나누지 않은 원문 문자열은 거부 —
  RG-021/022는 원문 수치를 유지한다(D9). BE는 구분 규칙(#71)으로 나눈 배열을 공급한다. 규칙에 맞지 않는 값은 원문 문자열로 오며
  (규칙 적용 전에 고정된 묶음에만 남는다) 지시로 쓰지 않는다.
- 용어는 BE가 `pipeline.glossary` 규칙으로 이번 대상 블록에서 선별해 고정한 목록을 그대로 쓴다(AI는 다시 검색 · 거르지 않음, 통합 D10).
  용어 공급 실패는 빈 용어 목록과 다르다: 번역하지 않고 failed(input_invalid).
번역문 검사(`run_text_check`): 블록별 현재 revision 문구의 영어 규제 재대조 · 강제 용어. 번역 계산과 별개 논리 작업이다(5.32).
`text_check_manifest`는 실행 없이 고정 요청 지문을 계산한다(요청 · 시도 검증용, revision 포함). 현재 결과 유효성은 블록별 의미 입력 키
`text_check_input_keys`로 판단한다. 번역문 LLM 규제 판정은 `handoff/review.py`의 독립 단계다.
"""
from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import Field, ValidationError

from pipeline import glossary as glossary_rules
from pipeline.handoff.bundle import BundleError, CheckedBundle, check_bundle, load_type_map
from pipeline.handoff.canonical import sha256_canonical, sha256_text
from pipeline.handoff.envelope import (
    CONTRACT_VERSION,
    HandoffInputError,
    RequestIdentity,
    StageReport,
    _Model,
    check_expected_manifest,
    failed_report,
    identity_fallback,
    manifest_of,
    parse_identity,
)
from pipeline.matching import MATCH_RULES_VERSION, MatchConflictError, normalize
from pipeline.stages import text_check
from pipeline.stages import translate as tr
from pipeline.types import TextBlock
from pipeline.vlm import JudgeAssistant, VlmError

TRANSLATE_ADAPTER_VERSION = "translate-handoff@2026-10-08.1"
_PLACEHOLDER = re.compile(r"\[[^\[\]\n]+\]")
SHA256 = r"^[0-9a-f]{64}$"


class TargetRef(_Model):
    block_key: str = Field(min_length=1)
    revision: int = Field(ge=0)


class PreservedRef(_Model):
    block_key: str = Field(min_length=1)
    revision: int = Field(ge=0)
    translation_sha256: str = Field(pattern=SHA256)
    source_attempt_id: str = Field(min_length=1)


class InstructionRef(_Model):
    block_key: str = Field(min_length=1)
    external_id: str = Field(min_length=1)
    matched_text: str = Field(min_length=1)


class TermIn(_Model):
    glossary_id: str = Field(min_length=1)
    term_ko: str = Field(min_length=1)
    term_target: str = Field(min_length=1)
    enforcement: Literal["enforced", "reference"]


class GlossarySupply(_Model):
    status: Literal["ok", "failed"]
    version: str | None = None
    reason: str | None = None
    terms: list[TermIn] = Field(default_factory=list)


class TranslateRequest(RequestIdentity):
    stage: Literal["translate"]
    target_country: str = Field(min_length=1)
    target_lang: str = Field(min_length=1)
    regulatory_class: Literal["cosmetic", "otc", "combination", "unknown"]
    section_key: str = Field(min_length=1)
    blocks: list[dict[str, Any]]  # 섹션의 모든 블록(문맥) — TextBlock
    targets: list[TargetRef]
    preserved: list[PreservedRef] = Field(default_factory=list)
    instructions: list[InstructionRef] = Field(default_factory=list)
    glossary: GlossarySupply
    bundle: dict[str, Any]


class CheckTarget(_Model):
    block_key: str = Field(min_length=1)
    revision: int = Field(ge=0)
    text: str  # 검사할 현재 번역문(자동 번역 또는 사용자 수정)


class TextCheckRequest(RequestIdentity):
    stage: Literal["text_check"]
    target_country: str = Field(min_length=1)
    regulatory_class: Literal["cosmetic", "otc", "combination", "unknown"]
    section_key: str = Field(min_length=1)
    blocks: list[dict[str, Any]]
    targets: list[CheckTarget]
    glossary: GlossarySupply
    bundle: dict[str, Any]


def template_tokens(cb: CheckedBundle) -> set[str]:
    """고정 묶음의 대체 표현에 든 자리표시자 토큰(예 '[value]'). 번역 지시 거부 · 번역문 누출 검사에 쓴다."""
    texts = [a for r in cb.regulation.values()
             for a in ([r.alternative_expression] if isinstance(r.alternative_expression, str) else r.alternative_expression)]
    return {m.group(0) for a in texts for m in _PLACEHOLDER.finditer(a)}


def _blocks(raw_blocks: list[dict[str, Any]], section_key: str) -> list[TextBlock]:
    try:
        blocks = [TextBlock.model_validate(b) for b in raw_blocks]
    except ValidationError as e:
        raise HandoffInputError(f"블록 형식 오류: {e}") from e
    keys = [b.block_key for b in blocks]
    if len(set(keys)) != len(keys) or any(b.section_key != section_key for b in blocks):
        raise HandoffInputError("블록 키 중복 또는 다른 섹션 블록")
    return blocks


def _glossary(g: GlossarySupply) -> list[TermIn]:
    if g.status != "ok":
        raise HandoffInputError(f"용어 공급 실패 — 빈 용어 목록으로 처리하지 않는다: {g.reason or '사유 없음'}")
    ids = [t.glossary_id for t in g.terms]
    if len(set(ids)) != len(ids):
        raise HandoffInputError("glossary_id 중복")
    try:  # 선별 · 검사에 쓸 수 없는 용어(정규화 후 빈 원문 등)는 실행 전 입력 오류
        glossary_rules.Prepared(glossary_rules.Entry(t.glossary_id, t.term_ko, t.term_target, t.enforcement) for t in g.terms)
    except glossary_rules.GlossaryDataError as e:
        raise HandoffInputError(f"용어 공급 데이터 오류: {e}") from e
    return g.terms


def run_translate(raw: Any, cfg: dict[str, Any], *, llm: JudgeAssistant | None = None) -> StageReport:
    try:
        ident = parse_identity(raw, "translate")
    except (ValidationError, HandoffInputError) as e:
        return failed_report(identity_fallback(raw, "translate"), "input_invalid", f"요청 식별 오류: {e}")
    try:
        req = TranslateRequest.model_validate(raw)
    except ValidationError as e:
        return failed_report(ident, "input_invalid", f"요청 형식 오류: {e}")
    impl = {"adapter": TRANSLATE_ADAPTER_VERSION, "stage": tr.TRANSLATE_IMPL_VERSION}
    try:
        prompt = tr.validate_config(cfg, need_api_key=llm is None)
        impl["model"] = tr.model_config(cfg)
    except ValueError as e:
        return failed_report(ident, "config_invalid", str(e), implementation=impl)
    try:
        cb = check_bundle(req.bundle, target_country=req.target_country, types=load_type_map(), regulatory_class=req.regulatory_class)
    except BundleError as e:
        return failed_report(ident, "bundle_invalid", str(e), implementation=impl)
    try:
        blocks = _blocks(req.blocks, req.section_key)
        by_key = {b.block_key: b for b in blocks}
        tkeys = [t.block_key for t in req.targets]
        pkeys = [p.block_key for p in req.preserved]
        problems = []
        if len(set(tkeys)) != len(tkeys) or len(set(pkeys)) != len(pkeys):
            problems.append("targets 또는 preserved에 중복")
        if set(tkeys) & set(pkeys):
            problems.append(f"대상과 보존 성공분이 겹친다 {sorted(set(tkeys) & set(pkeys))}")
        unknown = sorted((set(tkeys) | set(pkeys)) - set(by_key))
        if unknown:
            problems.append(f"섹션에 없는 블록 {unknown}")
        blank = [k for k in tkeys if k in by_key and not by_key[k].source_ko.strip()]
        if blank:
            problems.append(f"공백 원문 블록은 번역 대상이 아니다 {blank}")
        if problems:
            raise HandoffInputError("; ".join(problems))
        terms = _glossary(req.glossary)
        tokens = template_tokens(cb)
        instructions = []
        for ins in req.instructions:
            row = cb.regulation.get(ins.external_id)
            if ins.block_key not in set(tkeys):
                raise HandoffInputError(f"지시 대상 {ins.block_key}가 이번 번역 대상이 아니다")
            if row is None:
                raise HandoffInputError(f"지시의 {ins.external_id}가 고정 묶음에 없다")
            if row.verdict_status != "regulated" or not row.has_alternative:
                raise HandoffInputError(f"{ins.external_id}({row.verdict_status}): 대체 표현 지시 대상이 아니다")
            alts = row.alternatives_split
            if alts is None:
                raise HandoffInputError(f"{ins.external_id}: 대체 표현이 구분 규칙(#71) 확정 전 원문 문자열이다 — 표현 지시로 쓰지 않는다")
            if any(_PLACEHOLDER.search(a) for a in alts):
                raise HandoffInputError(f"{ins.external_id}: 자리표시자 템플릿 대체 표현은 번역 지시로 쓰지 않는다(원문 수치 유지, D9)")
            if ins.matched_text not in by_key[ins.block_key].source_ko:
                raise HandoffInputError(f"{ins.external_id}: matched_text가 블록 원문에 없다")
            instructions.append(tr.Instruction(ins.block_key, ins.external_id, ins.matched_text, tuple(alts)))
        manifest, msha = manifest_of({
            "stage": "translate", "contract_version": CONTRACT_VERSION, "adapter": TRANSLATE_ADAPTER_VERSION,
            "target": {"country": req.target_country, "lang": req.target_lang}, "regulatory_class": req.regulatory_class,
            "section_key": req.section_key,
            "context": [{"block_key": b.block_key, "block_order": b.block_order, "role": b.role, "source_ko": b.source_ko}
                        for b in sorted(blocks, key=lambda b: b.block_order)],
            "targets": [t.model_dump() for t in req.targets], "preserved": [p.model_dump() for p in req.preserved],
            "instructions": [i.model_dump() for i in req.instructions],
            "glossary": {"version": req.glossary.version, "terms": [t.model_dump() for t in terms]},
            "bundle": cb.identity, "model": impl["model"], "prompt_sha256": sha256_text(prompt),
        })
        check_expected_manifest(ident, msha)
    except HandoffInputError as e:
        return failed_report(ident, e.kind, str(e), implementation=impl)
    rev = {t.block_key: t.revision for t in req.targets}
    if not req.targets:
        return StageReport(execution_id=ident.execution_id, attempt_id=ident.attempt_id, stage="translate",
                           input_snapshot_id=ident.input_snapshot_id, input_manifest=manifest, input_manifest_sha256=msha,
                           outcome="skipped", target_count=0, skip_reason="no_targets",
                           payload={"section_key": req.section_key, "blocks": [], "preserved": [p.model_dump() for p in req.preserved]},
                           implementation=impl)
    context = [tr.ContextBlock(b.block_key, b.block_order, b.role, b.source_ko) for b in blocks]
    terms_in = [tr.Term(t.glossary_id, t.term_ko, t.term_target, t.enforcement) for t in terms]
    ordered_targets = [b.block_key for b in sorted(blocks, key=lambda b: b.block_order) if b.block_key in rev]
    try:
        outs, diag = tr.translate_section(context, ordered_targets, terms_in, instructions, cfg, target_lang=req.target_lang,
                                          target_country=req.target_country, prompt=prompt,
                                          llm=llm if llm is not None else tr.default_assistant(cfg), placeholder_tokens=tokens)
    except tr.TranslateResponseError as e:
        return failed_report(ident, "response_invalid", "; ".join(e.reasons), manifest=manifest, target_count=len(ordered_targets),
                             targets=ordered_targets, implementation=impl,
                             payload={"section_key": req.section_key, "blocks": [_failed_block(k, rev[k], by_key, "응답 구조 실패") for k in ordered_targets]})
    except VlmError as e:
        return failed_report(ident, "model_call_failed", str(e), manifest=manifest, target_count=len(ordered_targets),
                             targets=ordered_targets, implementation=impl,
                             payload={"section_key": req.section_key, "blocks": [_failed_block(k, rev[k], by_key, "호출 실패") for k in ordered_targets]})
    result_blocks = []
    for o in outs:
        src = by_key[o.block_key].source_ko
        item = {"block_key": o.block_key, "input_revision": rev[o.block_key], "outcome": o.outcome,
                "source_sha256": sha256_text(src), "applied_instructions": o.applied_instructions,
                "trans_1": o.translation, "translation_sha256": sha256_text(o.translation) if o.translation is not None else None,
                "error": o.error}
        result_blocks.append(item)
    failed = [b["block_key"] for b in result_blocks if b["outcome"] == "failed"]
    payload = {"section_key": req.section_key, "blocks": result_blocks, "preserved": [p.model_dump() for p in req.preserved],
               "summary": {"targets": len(result_blocks), "completed": len(result_blocks) - len(failed), "failed": len(failed)}}
    if failed:
        # 블록별 실패(모델 명시 실패 · 빈 번역문 · 자리표시자) — 성공분은 payload에 보존, 시도는 failed(5.32)
        return failed_report(ident, "response_invalid",
                             f"번역 실패 블록 {len(failed)}/{len(result_blocks)}: {failed}", retryable=True, targets=failed,
                             manifest=manifest, target_count=len(result_blocks), payload=payload, implementation=impl,
                             diagnostics=diag)
    return StageReport(execution_id=ident.execution_id, attempt_id=ident.attempt_id, stage="translate",
                       input_snapshot_id=ident.input_snapshot_id, input_manifest=manifest, input_manifest_sha256=msha,
                       outcome="completed", target_count=len(result_blocks), payload=payload, implementation=impl, diagnostics=diag)


def _failed_block(key: str, revision: int, by_key: dict[str, TextBlock], why: str) -> dict[str, Any]:
    return {"block_key": key, "input_revision": revision, "outcome": "failed", "source_sha256": sha256_text(by_key[key].source_ko),
            "applied_instructions": [], "trans_1": None, "translation_sha256": None, "error": why}


_TEXT_CHECK_IMPL = {"adapter": TRANSLATE_ADAPTER_VERSION, "match_rules": MATCH_RULES_VERSION, "term_rules": text_check.TERM_RULES_VERSION,
                    "glossary_select": glossary_rules.SELECT_RULES_VERSION}


def _text_check_inputs(req: TextCheckRequest) -> tuple[CheckedBundle, dict[str, TextBlock], list[TermIn], list[text_check.RegRow],
                                                        dict[str, Any], str]:
    """검사 입력 검증과 입력 지문. 묶음 오류는 BundleError, 그 밖의 입력 오류는 HandoffInputError(run_text_check와 같은 순서)."""
    cb = check_bundle(req.bundle, target_country=req.target_country, types=load_type_map(), regulatory_class=req.regulatory_class)
    blocks = _blocks(req.blocks, req.section_key)
    by_key = {b.block_key: b for b in blocks}
    keys = [t.block_key for t in req.targets]
    if len(set(keys)) != len(keys) or set(keys) - set(by_key):
        raise HandoffInputError("검사 대상 블록 중복 또는 섹션에 없는 블록")
    terms = _glossary(req.glossary)
    applied = cb.applied_classes(req.regulatory_class)
    rows = [text_check.RegRow(r.external_id, r.verdict_status, tuple(r.variant_en)) for r in cb.supplied_regulation(req.regulatory_class)]
    manifest, msha = manifest_of({
        "stage": "text_check", "contract_version": CONTRACT_VERSION, "adapter": TRANSLATE_ADAPTER_VERSION,
        "rules": dict(_TEXT_CHECK_IMPL), "bundle": cb.identity, "regulatory_class": req.regulatory_class, "applied_classes": applied,
        **({"regulation_scope": cb.regulation_scope} if cb.regulation_scope else {}),
        "section_key": req.section_key,
        "targets": [{"block_key": t.block_key, "revision": t.revision, "text_sha256": sha256_text(t.text),
                     "source_sha256": sha256_text(by_key[t.block_key].source_ko)} for t in req.targets],
        "glossary": {"version": req.glossary.version, "terms": [t.model_dump() for t in terms]},
    })
    return cb, by_key, terms, rows, manifest, msha


def text_check_manifest(raw: Any) -> tuple[dict[str, Any], str]:
    """실행 없이 규칙 검사의 고정 요청 지문을 계산한다(저장 revision 포함 · 섹션 단위). BE가 등록 때 고정해
    `expected_input_manifest_sha256`으로 보내고, 보고의 요청 · 시도 정합성 검증(`validate_report`)에 쓴다.
    현재 결과 유효성(`check.inputKey`)에는 쓰지 않는다 — 배치만 바뀐 저장에도 값이 바뀐다. 그 판단은 블록별 `text_check_input_keys`로 한다.
    요청 · 묶음이 잘못되면 ValueError. expected 지문은 대조하지 않는다."""
    try:
        req = TextCheckRequest.model_validate(raw)
        _, _, _, _, manifest, msha = _text_check_inputs(req)
    except (ValidationError, BundleError, HandoffInputError) as e:
        raise ValueError(str(e)) from e
    return manifest, msha


# ---------------------------------------------------------------------------
# 검사 결과의 현재 유효성 — 블록별 의미 입력 키 [contract.md 5.3 · BE–AI §2 A4 · check.inputKey AI 채택(2026-11-03)]
# ---------------------------------------------------------------------------
# 키 재료의 구성 · 이 어댑터의 검사 의미(대상 · 플래그 · placeholder_leaks 계산)를 바꾸면 올린다. 번역 어댑터 버전과 별개다
TEXT_CHECK_INPUT_KEY_VERSION = "text-check-input-key@2026-11-08.1"


def _input_key_material(req: TextCheckRequest) -> dict[str, dict[str, Any]]:
    """대상 블록마다 그 블록 검사가 실제로 소비하는 의미 입력. 저장 revision · 배치 · 배율 · 스타일 · 렌더 · 다른 블록 문구는 넣지 않는다.
    용어 공급이 실패했거나 데이터가 잘못돼도 키는 만든다(검사는 실패하지만 그 실패가 현재 입력의 것인지 비교할 수 있어야 한다)."""
    cb = check_bundle(req.bundle, target_country=req.target_country, types=load_type_map(), regulatory_class=req.regulatory_class)
    blocks = _blocks(req.blocks, req.section_key)
    by_key = {b.block_key: b for b in blocks}
    keys = [t.block_key for t in req.targets]
    if len(set(keys)) != len(keys) or set(keys) - set(by_key):
        raise HandoffInputError("검사 대상 블록 중복 또는 섹션에 없는 블록")
    applied = cb.applied_classes(req.regulatory_class)
    regulation = [{"external_id": r.external_id, "verdict_status": r.verdict_status, "variant_en": list(r.variant_en)}
                  for r in cb.supplied_regulation(req.regulatory_class)]
    supply_error: str | None = None
    terms: list[text_check.GlossaryTerm] = []
    if req.glossary.status != "ok":
        supply_error = f"용어 공급 실패: {req.glossary.reason or '사유 없음'}"
    else:
        try:
            terms = [text_check.GlossaryTerm(t.glossary_id, t.term_ko, t.term_target, t.enforcement) for t in _glossary(req.glossary)]
        except HandoffInputError as e:
            supply_error = str(e)
    common = {"key_version": TEXT_CHECK_INPUT_KEY_VERSION, "target_country": req.target_country,
              "regulatory_class": req.regulatory_class, "applied_classes": applied, "regulation": regulation,
              **({"regulation_scope": cb.regulation_scope} if cb.regulation_scope else {}),
              "placeholder_tokens": sorted(template_tokens(cb)),
              "rules": {"match": MATCH_RULES_VERSION, "terms": text_check.TERM_RULES_VERSION,
                        "glossary_select": glossary_rules.SELECT_RULES_VERSION}}
    out: dict[str, dict[str, Any]] = {}
    for t in req.targets:
        src = by_key[t.block_key].source_ko
        enforced: list[dict[str, Any]] | None = None
        block_error = supply_error
        if supply_error is None:
            try:
                ids = text_check.applicable_enforced_ids(t.block_key, src, terms)
                enforced = [{"glossary_id": x.glossary_id, "term_ko": x.term_ko, "term_target": x.term_target}
                            for x in terms if x.glossary_id in ids]
            except glossary_rules.GlossaryDataError as e:
                # 강제 용어끼리의 미해결 충돌 — 검사는 실패한다. 블록 원문에 정규화 원문이 들어 있는 강제 용어만 키에 넣는다(블록 국소)
                norm, _ = normalize(src, "ko")
                prep = glossary_rules.Prepared(glossary_rules.Entry(x.glossary_id, x.term_ko, x.term_target, x.enforcement)
                                               for x in terms if x.enforcement == "enforced")
                enforced = [{"glossary_id": x.glossary_id, "term_ko": x.term_ko, "term_target": x.term_target}
                            for x in prep.entries if prep.norm[x.glossary_id] in norm]
                block_error = f"강제 용어 적용 대상 판단 불가: {e}"
        out[t.block_key] = {**common, "block_key": t.block_key, "source_sha256": sha256_text(src),
                            "text_sha256": sha256_text(t.text), "enforced_terms": enforced, "enforced_terms_error": block_error}
    return out


def text_check_input_key_material(raw: Any) -> dict[str, dict[str, Any]]:
    """`text_check_input_keys`가 해시하는 블록별 재료(감사 · 디버깅용). 요청 · 묶음이 잘못되면 ValueError."""
    try:
        return _input_key_material(TextCheckRequest.model_validate(raw))
    except (ValidationError, BundleError, HandoffInputError) as e:
        raise ValueError(str(e)) from e


def text_check_input_keys(raw: Any) -> dict[str, str]:
    """규칙 검사 결과의 현재 유효성을 판단하는 블록별 의미 입력 키(불투명 문자열 — 같은지만 비교한다). 실행 없이 계산한다.

    - 고정 요청 · 시도 검증(`text_check_manifest` · `expected_input_manifest_sha256` · `validate_report`)과 별개다. 그 검증과 lease ·
      현재 시도 · 취소/확정 보호를 대신하지 않는다. 블록별 키는 섹션 보고의 부분 채택을 허용하지 않는다.
    - 포함: 블록 키 · 원문/번역문 해시 · 국가 · 선택/적용 규제 분류 · 적용 분류의 고정 규제 행(ID · 판정값 · 영어 패턴) · 묶음의
      자리표시자 토큰 · 그 블록에 적용되는 강제 용어 · 매칭/용어/선별 규칙 버전 · 키 버전. 제외: 저장 revision · 배치 · 배율 · 스타일 ·
      렌더 · 다른 블록 문구 · 참고 용어 · `active_checks`.
    - 외부 저장 · 전달 형식(필드명 · 타입 · 저장 위치)은 BE와의 연결 계약에서 정한다(`be-handoff.md` 8.12)."""
    return {k: sha256_canonical(m) for k, m in text_check_input_key_material(raw).items()}


def run_text_check(raw: Any, cfg: dict[str, Any] | None = None) -> StageReport:
    del cfg  # 규칙 기반 — 설정 없음
    try:
        ident = parse_identity(raw, "text_check")
    except (ValidationError, HandoffInputError) as e:
        return failed_report(identity_fallback(raw, "text_check"), "input_invalid", f"요청 식별 오류: {e}")
    try:
        req = TextCheckRequest.model_validate(raw)
    except ValidationError as e:
        return failed_report(ident, "input_invalid", f"요청 형식 오류: {e}")
    impl = dict(_TEXT_CHECK_IMPL)
    try:
        cb, by_key, terms, rows, manifest, msha = _text_check_inputs(req)
        check_expected_manifest(ident, msha)
    except BundleError as e:
        return failed_report(ident, "bundle_invalid", str(e), implementation=impl)
    except HandoffInputError as e:
        return failed_report(ident, e.kind, str(e), implementation=impl)
    if not req.targets:
        return StageReport(execution_id=ident.execution_id, attempt_id=ident.attempt_id, stage="text_check",
                           input_snapshot_id=ident.input_snapshot_id, input_manifest=manifest, input_manifest_sha256=msha,
                           outcome="skipped", target_count=0, skip_reason="no_targets",
                           payload={"section_key": req.section_key, "blocks": []}, implementation=impl)
    gl = [text_check.GlossaryTerm(t.glossary_id, t.term_ko, t.term_target, t.enforcement) for t in terms]
    tokens = template_tokens(cb)
    results = []
    try:
        for t in req.targets:
            src = by_key[t.block_key].source_ko
            r = text_check.check_block(t.block_key, t.revision, t.text, src, rows, gl)
            r["text_sha256"] = sha256_text(t.text)
            r["placeholder_leaks"] = sorted(x for x in tokens if x in t.text and x not in src)
            results.append(r)
    except glossary_rules.GlossaryDataError as e:  # 정규화 원문 충돌 등 — 검사 통과로 바꾸지 않는다
        return failed_report(ident, "input_invalid", f"강제 용어 적용 대상 판단 불가: {e}", manifest=manifest,
                             target_count=len(req.targets), targets=[t.block_key for t in req.targets], implementation=impl)
    except MatchConflictError as e:  # 같은 구간의 금지/허용 — 임의 해소하지 않음. 검사 실패(통과로 바꾸지 않음)
        return failed_report(ident, "bundle_invalid", f"영어 재대조 충돌: {e}", manifest=manifest, target_count=len(req.targets),
                             targets=[t.block_key for t in req.targets], implementation=impl)
    return StageReport(execution_id=ident.execution_id, attempt_id=ident.attempt_id, stage="text_check",
                       input_snapshot_id=ident.input_snapshot_id, input_manifest=manifest, input_manifest_sha256=msha,
                       outcome="completed", target_count=len(results),
                       payload={"section_key": req.section_key, "blocks": results,
                                "result_sha256": sha256_canonical(results)}, implementation=impl)
