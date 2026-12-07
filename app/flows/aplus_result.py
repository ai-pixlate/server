"""A+ 7칸 구성 결과(AI `AplusPlan`) → 결과 판 저장(0021 표) 변환 — README 7.9 ① 조회 · 저장 계약(D1 ~ D6)의 저장 원천.

- 확정 범위만 옮긴다: 모듈 = 구성 자리(`slot` → `position`) · 템플릿 · 배치 변형 · `mode` · `mirror` / 텍스트 슬롯 = 값이 있는 글 칸
  (`label` · `headline` · `subheadline` · `body` · 반복 항목 `title` · `body` — AI `typeset.text_fields` 와 같은 칸) · 문구 · 출처 블록(`blk_{id}` → id, 넣은 순서) /
  빈 자리(`template` 없음) = `omittedPositions`.
- 모듈 `state` · 슬롯 `textOrigin` · 생략 `reason` 은 호출자가 넘긴다(`ResultValues`) — 이 모듈은 값을 고르지 않는다. 값 목록(A9 — 아래
  `MODULE_STATES` · `TEXT_ORIGINS` · `OMITTED_REASONS`)으로 고르는 정책과 그 밖 값의 거절은 실행 연결(`app.flows.aplus_flow`)에 있다.
- 이미지 칸(`image` · `mark` · 항목 `image`) · 압축 결과 · 재검사 결과는 옮기지 않는다(③ A11 · S — 표도 없음).
- 작업당 결과 판은 하나다(0021 `uq_aplus_result_job`). 이미 있으면 `AplusResultExists` 로 멈춘다 — 이 검사는 저장 불변식이다.
  같은 실행의 재처리 · 중복 전달을 막는 근거는 실행 구조(인계 등록 멱등 · 채택 상태 · 채택 한 트랜잭션 — app/execution.py)이며,
  PM 12-02 A3(사용자 재구성 경로를 만들지 않음 — ③ P1)은 제품 범위일 뿐 워커 재처리 금지의 근거가 아니다.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.flows.common import parse_key

MODULE_TEXT_FIELDS = ("label", "headline", "subheadline", "body")  # pipeline.aplus.content.TEXT_FIELDS 와 같다
ITEM_TEXT_FIELDS = ("title", "body")  # pipeline.aplus.content.ITEM_TEXT_FIELDS 와 같다


class AplusResultExists(Exception):
    """작업에 결과 판이 이미 있다(작업당 하나 — `uq_aplus_result_job`).

    실행 구조 안에서는 여기까지 오지 않는다: 같은 인계의 재전달은 채택 상태(adopted)에서, 채택 중 중단은 트랜잭션 롤백(결과 판도 함께
    사라짐)에서, 같은 시도의 다른 인계는 시도 done · 권한 조건에서 걸러진다. 그래도 걸리면 구조 밖 상황(다른 시도 · 실행이 이미 저장)이라
    다시 시도해도 같은 결과다 — 호출자(채택 핸들러)는 일시 오류로 두지 말고 영구 거절로 바꿔야 한다(일반 예외는 채택 재시도로 반복된다)."""


@dataclass(frozen=True)
class SlotDraft:
    field: str
    item_index: int | None
    field_path: str
    text: str
    source_block_ids: list[int]


@dataclass(frozen=True)
class ModuleDraft:
    position: int
    template: str
    layout: str
    mode: str | None
    mirror: bool
    errors: tuple[str, ...]  # AI 칸 규칙 위반(PM 11-27 4-1 오류 모듈 — 공개 `state` error)
    texts: list[SlotDraft] = field(default_factory=list)
    # 5A 스와치 항목 색 (item_index, "#RRGGBB") — 구성 모델 출력 `items[i].color` 그대로(AI 회신 12-05: 색 추출 · 검증 기능 없음).
    # item_index = 결과 판 items 배열 순서(텍스트 칸 item_index 와 같은 차례 · 압축 · 재검사는 순서를 바꾸지 않음). 저장 표는 0026 `aplus_item_color`
    colors: tuple[tuple[int, str], ...] = ()


@dataclass(frozen=True)
class ResultDraft:
    modules: list[ModuleDraft]
    omitted_positions: list[int]


@dataclass(frozen=True)
class ResultValues:
    """공개 필드 값 정책(A9) — 호출자가 채운다. 이 모듈은 기본값을 두지 않는다(실행 연결의 정책 = `aplus_flow.result_values`)."""
    module_state: Callable[[ModuleDraft], str]
    text_origin: Callable[[ModuleDraft, SlotDraft], str]
    omitted_reason: Callable[[int], str]


def _block_ids(keys: list[str], where: str) -> list[int]:
    ids = [parse_key(k, "blk") for k in keys]
    if any(i is None for i in ids):
        raise ValueError(f"{where}: 서버 블록 키가 아닌 출처 {keys}")  # 구성 입력은 aplus_input 이 blk_{id} 로만 만든다
    return [i for i in ids if i is not None]


def _slot(name: str, item_index: int | None, value: Any, where: str) -> SlotDraft:
    path = name if item_index is None else f"items[{item_index}].{name}"
    return SlotDraft(field=name, item_index=item_index, field_path=path, text=value.text,
                     source_block_ids=_block_ids(list(value.origin_block_keys), f"{where}.{path}"))


def _empty_slot(name: str, item_index: int | None) -> SlotDraft:
    """빠진 필수 글 칸의 빈 슬롯 — 문구 · 출처를 만들지 않는다(빈 문자열 · 출처 없음). 셀러가 N5 에서 채운다."""
    path = name if item_index is None else f"items[{item_index}].{name}"
    return SlotDraft(field=name, item_index=item_index, field_path=path, text="", source_block_ids=[])


def missing_required_text_fields(module: Any, spec: Any) -> list[tuple[str, int | None]]:
    """다른 구조 오류 없이 **필수 글 칸만** 빠진 모듈이면 그 칸 목록 (칸 이름, 항목 번호 | None), 아니면 [].

    정본 README 7.9 ① 「필수 슬롯이 빠진 모듈은 자동으로 빼지 않고 N5에 보인다 — 셀러가 채우거나 그 모듈을 제외한다(PM 11-27 4-1)」 —
    빠진 칸에 슬롯 행이 없으면 셀러가 채울 자리가 없다(FE 는 그 모듈을 그리지 못하고 확정은 통과해 N6 최종 렌더가 규격 오류로 실패했다 — job 101).
    판정은 AI 오류 문장이 아니라 작업에 고정된 규격(`spec.requirements` — 배치 변형 · 모드 반영)과 실제 모듈 구조로 한다.
    - 대상 칸: 모듈 칸 `required` 의 글 칸(`MODULE_TEXT_FIELDS`) · 항목 칸 `items.required` 에 이름이 그대로 있는 글 칸(`ITEM_TEXT_FIELDS` —
      `a|b` 묶음은 글 칸 필수로 보지 않는다 · `empty_required_text_slots` 와 같은 규칙). 값이 None 인 칸만(빈 문자열 값은 AI 모델이 거절하므로 없다).
    - 있는 항목의 칸만 본다 — 항목 자체가 없거나 모자라면(항목 수 · `items` 필수) 다른 구조 오류다. 항목을 만들지 않는다.
    - 다른 구조 오류(템플릿 · 배치 · mode · 안 쓰는 칸 · 항목 수 · 필수 이미지 · 항목 필수 이미지 등)가 하나라도 있으면 [] — 빠진 글 칸에 자리표시
      문구를 넣은 사본으로 AI 와 같은 검사(`pipeline.aplus.content.validate_module`)를 돌려 통과할 때만 그 칸들을 돌려준다(자리표시는 저장하지 않음).
    """
    from pipeline.aplus import content
    from pipeline.types import AplusText

    if module.template not in spec.template_ids:
        return []
    try:
        req = spec.requirements(module.template, layout=module.layout, mode=module.mode)
    except (ValueError, KeyError):  # 규격에 없는 배치 · 모드 조합 — 구조 오류
        return []
    missing: list[tuple[str, int | None]] = [(n, None) for n in MODULE_TEXT_FIELDS if n in req.required and getattr(module, n) is None]
    if req.items is not None:
        for i, it in enumerate(module.items):
            missing += [(n, i) for n in ITEM_TEXT_FIELDS if n in req.items.required and getattr(it, n) is None]
    if not missing:
        return []
    probe_text = AplusText(text="x")
    items = [it.model_copy(update={n: probe_text for n, j in missing if j == i}) for i, it in enumerate(module.items)]
    probe = module.model_copy(update={**{n: probe_text for n, j in missing if j is None}, "items": items})
    return missing if not content.validate_module(probe, spec) else []


def draft_from_plan(plan: Any, spec: Any = None) -> ResultDraft:
    """`AplusPlan`(status ok) → 저장할 모듈 · 슬롯 초안. 구성 실패(status failed)는 입력 오류 — 결과 판을 만들지 않는다.

    `spec`(작업에 고정된 규격)을 주면, 다른 구조 오류 없이 필수 글 칸만 빠진 모듈은 그 칸을 빈 슬롯으로 만든다
    (`missing_required_text_fields` — 문구 · 출처는 만들지 않음 · 값이 있는 칸은 그대로). 그 빈 슬롯은 기존 빈 필수 칸 경로를 탄다:
    FE 필수 칸 공란 경고 · 저장 차단, 확정 409 A7(`empty_required_text_slots`). 모듈 `errors`(공개 `state`)는 AI 판정 그대로 둔다.
    `spec` 이 없으면 전과 같다(값이 있는 칸만 슬롯)."""
    if plan.status != "ok" or plan.slots is None:
        raise ValueError(f"구성 실패 결과로 결과 판을 만들지 않는다: {plan.status} · {plan.error}")
    modules, omitted, seen = [], [], set()
    for sp in plan.slots:
        if sp.slot in seen:
            raise ValueError(f"구성 자리 {sp.slot} 이 둘 이상이다")
        seen.add(sp.slot)
        if sp.template is None or sp.module is None:
            omitted.append(sp.slot)
            continue
        m, where = sp.module, f"slot{sp.slot}"
        fill = set(missing_required_text_fields(m, spec)) if spec is not None else set()
        texts = [_slot(n, None, getattr(m, n), where) if getattr(m, n) is not None else _empty_slot(n, None)
                 for n in MODULE_TEXT_FIELDS if getattr(m, n) is not None or (n, None) in fill]
        colors: list[tuple[int, str]] = []
        for i, it in enumerate(m.items):
            texts += [_slot(n, i, getattr(it, n), where) if getattr(it, n) is not None else _empty_slot(n, i)
                      for n in ITEM_TEXT_FIELDS if getattr(it, n) is not None or (n, i) in fill]
            if getattr(it, "color", None) is not None:  # 구성 모델 출력 그대로(AI 정규화 #RRGGBB — 여기서 다시 고르거나 고치지 않는다)
                colors.append((i, it.color))
        modules.append(ModuleDraft(position=sp.slot, template=m.template, layout=m.layout, mode=m.mode, mirror=m.mirror,
                                   errors=tuple(sp.errors), texts=texts, colors=tuple(colors)))
    return ResultDraft(modules=sorted(modules, key=lambda d: d.position), omitted_positions=sorted(omitted))


def save_result(db: Session, job_id: int, draft: ResultDraft, values: ResultValues) -> int:
    """초안을 0021 표에 넣는다(호출자 트랜잭션 안 · 커밋하지 않음). 슬롯 revision 은 0(블록 `text_block.revision` 기본값과 같음)부터.
    이 함수 자체는 멱등이 아니다 — 같은 실행의 재처리 · 중복 전달은 호출 쪽 실행 구조가 막는다(모듈 문서). 결과 판이 이미 있으면 AplusResultExists."""
    if db.execute(text("SELECT 1 FROM aplus_result WHERE job_id = :j"), {"j": job_id}).first():
        raise AplusResultExists(f"작업 {job_id} 에 결과 판이 이미 있다")
    omitted = [{"position": p, "reason": values.omitted_reason(p)} for p in draft.omitted_positions]
    rid = db.execute(text("INSERT INTO aplus_result (job_id, omitted_positions) VALUES (:j, CAST(:o AS jsonb)) RETURNING id"),
                     {"j": job_id, "o": json.dumps(omitted, ensure_ascii=False)}).scalar()
    for m in draft.modules:
        mid = db.execute(text(
            "INSERT INTO aplus_module (result_id, position, state, template, layout, mode, mirror) "
            "VALUES (:r, :p, :s, :t, :l, :mo, :mi) RETURNING id"),
            {"r": rid, "p": m.position, "s": values.module_state(m), "t": m.template, "l": m.layout, "mo": m.mode, "mi": m.mirror}).scalar()
        for s in m.texts:
            db.execute(text(
                "INSERT INTO aplus_text_slot (module_id, field, item_index, field_path, text, text_origin, source_block_ids, revision) "
                "VALUES (:m, :f, :i, :fp, :x, :o, :b, 0)"),
                {"m": mid, "f": s.field, "i": s.item_index, "fp": s.field_path, "x": s.text, "o": values.text_origin(m, s), "b": s.source_block_ids})
        for idx, color in m.colors:  # 5A 항목 색(0026 `aplus_item_color` — 형식 제약 ^#[0-9A-F]{6}$ 은 DB 가 본다)
            db.execute(text("INSERT INTO aplus_item_color (module_id, item_index, color) VALUES (:m, :i, :c)"),
                       {"m": mid, "i": idx, "c": color})
    return rid


def item_colors(db: Session, module_id: int) -> list[dict[str, Any]]:
    """모듈의 저장된 항목 색 [{item_index, color}](item_index 순). 측정 · 최종 렌더 고정 입력(지문)과 이후 FE 내부 요청이 같은 값을 쓴다.
    FE 내부 요청 필드 이름 · 모양은 FE 확정 대기(Q-③-2)라 이 함수는 내부 모양만 돌려준다."""
    return [dict(r) for r in db.execute(text(
        "SELECT item_index, color FROM aplus_item_color WHERE module_id = :m ORDER BY item_index"), {"m": module_id}).mappings().all()]


def module_items(db: Session, module_id: int) -> list[dict[str, Any]]:
    """모듈의 모든 항목 [{item_index, color | None}](item_index 순) — 5A 연결 방향(12-04 BE 제안 · FE 방향 합의 12-05): 항목이 있는 템플릿은
    색이 없는 항목까지 모든 항목, 항목이 없으면 []. 항목 존재 = 글 칸 · 이미지 칸 · 색 세 표의 item_index 합집합(구성이 빈 항목을 빼고
    0부터 다시 번호를 매겨 저장하므로 0..n-1 — 색만 있는 항목도 색 행으로 남는다 · 사진만 있는 항목은 이미지 칸 행으로 남는다).
    내부 모양 — 공개 · 요청 필드 모양은 `wire_items`."""
    return [dict(r) for r in db.execute(text(
        "SELECT i.item_index, c.color FROM ("
        "SELECT item_index FROM aplus_text_slot WHERE module_id = :m AND item_index IS NOT NULL UNION "
        "SELECT item_index FROM aplus_image_slot WHERE module_id = :m AND item_index IS NOT NULL UNION "
        "SELECT item_index FROM aplus_item_color WHERE module_id = :m) i "
        "LEFT JOIN aplus_item_color c ON c.module_id = :m AND c.item_index = i.item_index ORDER BY i.item_index"),
        {"m": module_id}).mappings().all()]


def wire_items(db: Session, module_id: int) -> list[dict[str, Any]]:
    """`items: [{itemIndex, color}]` — 공개 AplusModule.items · FE 내부 렌더 요청 · N4 측정 요청이 같은 목록을 쓴다(12-04 BE 제안
    「FE발송-A+측정연결·N6연결」 5A 최소 연결안 · FE c1e1382 `public-response.ts` · `internal-render.ts` · `measure-contract.ts` 가 같은 모양을 읽음 ·
    사용자 지시 12-05). 항목이 있는 템플릿은 모든 항목(색만 · 사진만 · 혼합 · 글만)을 itemIndex 순서로, 없으면 []. color = AI 출력 그대로
    (#RRGGBB) · 없으면 null — 서버가 색을 만들거나 고치지 않고, 셀러 색 편집은 없다(읽기 전용). 지문은 따로 넣지 않는다 — 항목 존재는
    글 칸 · 이미지 칸(이미 고정 입력에 있음), 색은 `build_manifest` `colors` 로 이미 들어간다."""
    return [{"itemIndex": r["item_index"], "color": r["color"]} for r in module_items(db, module_id)]


# ── 공개 값 목록(README 7.9 ① A9 — FE 35ca8f8 구현 · AI-38 · PM 11-27 4-1 · 11-30 합의) ─────────────────────────────────
# 이 모듈(save_result)은 값을 고르지 않는다 — 고르는 정책은 실행 연결(app.flows.aplus_flow.result_values)이고, 그 채택이 이 목록 밖 값을 거절한다.
TEXT_ORIGIN_COMPRESSED = "compressed"  # 채택된 압축 결과(outcome=compressed)로 바뀐 칸
TEXT_ORIGIN_COMPOSED = "composed"  # 그 밖의 칸(7칸 구성의 1차 번역 조합 그대로 — 압축 kept · 대상 아님 · 압축 단계 실패 포함)
TEXT_ORIGINS = (TEXT_ORIGIN_COMPOSED, TEXT_ORIGIN_COMPRESSED)
MODULE_STATE_OK = "ok"
MODULE_STATE_ERROR = "error"  # 칸 규칙 위반 모듈(PM 11-27 4-1 — 자동으로 빼지 않고 N5 에 보인다). 셀러 제외는 state 가 아니라 bucket
MODULE_STATES = (MODULE_STATE_OK, MODULE_STATE_ERROR)
OMITTED_REASON_NO_MATERIAL = "no_material"  # 채울 블록이 없어 모듈을 만들지 않은 자리(11-30 합의) — 지금 정해진 유일한 사유
OMITTED_REASONS = (OMITTED_REASON_NO_MATERIAL,)


def text_origin_from_compress(compress_result: Any) -> Callable[[ModuleDraft, SlotDraft], str]:
    """압축 결과 → 칸별 최초 문구 출처. 채택된 압축 결과만 compressed, 나머지는 composed(AI-38).
    압축 결과가 없거나 실패면(첫 호출 실패 → 7칸 구성 그대로 — aplus.md 4.7) 모든 칸이 composed."""
    adopted: set[tuple[int, str]] = set()
    if compress_result is not None and getattr(compress_result, "status", None) == "ok":
        adopted = {(f.slot, f.field) for f in compress_result.fields if f.outcome == "compressed"}
    return lambda m, s: TEXT_ORIGIN_COMPRESSED if (m.position, s.field_path) in adopted else TEXT_ORIGIN_COMPOSED


# ECMAScript String.prototype.trim 이 지우는 문자(WhiteSpace + LineTerminator) — FE 공란 판정(`.trim() === ''`)과 같게 하려고
# 파이썬 기본 strip()(\x1c~\x1f · \x85 도 지우고 \ufeff 는 남김) 대신 이 집합으로 지운다. Zs 는 FE 런타임 유니코드 판에 따라 늘 수 있다.
_JS_TRIM = "\t\n\v\f\r \xa0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000\ufeff"


def _blank(value: str) -> bool:
    return value.strip(_JS_TRIM) == ""


class RequiredSlotBasisMissing(Exception):
    """A+ 결과 판이 있는데 필수 칸 판정 근거(작업 판 고정 · 그 규격 바이트)를 쓸 수 없다 — 확정을 막는다(사용자 12-04)."""


def empty_required_text_slots(db: Session, job_id: int) -> list[int]:
    """확정 차단용(PM 11-27 A-1 · README 7.9 ③ A7) — 포함(bucket include) 모듈의 필수 글 칸 중 저장된 문구가 비었거나 공백뿐인 텍스트 슬롯 id(오름차순).

    판정은 FE `lib/aplus/review.ts`(6569d079) `isAplusRequiredTextField` · `aplusRequiredEmptyFields` 와 같게 둔다 — BE 는 저장된 값으로
    따로 검사할 뿐 FE 를 다시 만들지 않는다.
    - 결과 판이 없거나 포함 모듈이 없으면 [] — 판 고정도 읽지 않는다(원본 작업 · 모듈 0개는 기존 확정 검사가 본다).
    - 제외 모듈(bucket exclude)은 보지 않는다(FE `excludedSlots` 와 같음 · 복원하면 다시 본다).
    - 필수 칸 = 작업에 고정된 규격(`job_aplus_pin` · `aplus_pin.load_pinned_spec`)의 `requirements(template, layout, mode)`(배치 변형 · 모드 반영 —
      FE `aplusRequirements` 와 같은 규칙). 모듈 칸(item_index 없음)은 `required` 에 그 칸 이름이 있으면, 항목 칸은 `items.required` 에 그 칸
      이름이 그대로 있으면 필수다(FE 와 같이 `a|b` 묶음은 글 칸 필수로 보지 않는다 — 지금 규격의 묶음은 `color|image` 하나). 배치 변형이 항목을
      금지하면(items None) 항목 칸은 필수가 아니다. 규격에 없는 템플릿은 필수라고 추측하지 않는다(FE 와 같이 그 모듈을 보지 않음).
    - 공란 = JS `trim()` 뒤 빈 문자열(`_blank`) — 공백만 있어도 빈 칸.
    - 판정 근거가 없으면 `RequiredSlotBasisMissing` — 검사 성공으로 보지 않는다(사용자 12-04: 확정을 막는다). 판 고정(`job_aplus_pin`)이 없거나,
      보관 바이트의 해시가 고정 값과 다르거나(`PinnedSpecMismatch`), 규격 형식 검사를 통과하지 못하면(`AplusSpecError`) 이 경우다.
      이미지의 규격 등 다른 판으로 대체하지 않는다(AI-36). 결과 판이 없는(원본) 작업 · 포함 모듈 0개는 판 고정을 읽지 않으므로 해당 없다.
    - 슬롯 행이 아예 없는 필수 칸(AI 칸 규칙 위반 — 모듈 `state` error)은 가리킬 슬롯 id 가 없어 여기서 내지 않는다(FE 도 값이 있는 칸만 목록에 둔다).
      다른 구조 오류 없이 필수 글 칸만 빠진 모듈은 채택 때 그 칸을 빈 슬롯으로 저장하므로(`draft_from_plan` spec — 12-07) 여기서 빈 칸으로 잡힌다.
    """
    from app.flows import aplus_pin

    modules = db.execute(text(
        "SELECT m.id, m.template, m.layout, m.mode FROM aplus_module m JOIN aplus_result r ON r.id = m.result_id "
        "WHERE r.job_id = :j AND m.bucket = 'include' ORDER BY m.position"), {"j": job_id}).mappings().all()
    if not modules:
        return []
    from pipeline.aplus.spec import AplusSpecError

    pin = aplus_pin.job_pin(db, job_id)
    if pin is None:  # 사용자 12-04 — 근거 없음은 통과가 아니라 거절
        raise RequiredSlotBasisMissing(f"작업 {job_id} 에 A+ 판 고정이 없다")
    try:
        spec = aplus_pin.load_pinned_spec(pin["raw"], pin["spec_sha256"])
    except (aplus_pin.PinnedSpecMismatch, AplusSpecError) as e:
        raise RequiredSlotBasisMissing(f"작업 {job_id} 의 고정 규격을 쓸 수 없다 — {e}") from e
    rows = db.execute(text("SELECT id, module_id, field, item_index, text FROM aplus_text_slot WHERE module_id = ANY(:m) ORDER BY id"),
                      {"m": [m["id"] for m in modules]}).mappings().all()
    out: list[int] = []
    for m in modules:
        if m["template"] not in spec.template_ids:
            continue
        req = spec.requirements(m["template"], layout=m["layout"], mode=m["mode"])
        for r in rows:
            if r["module_id"] != m["id"] or not _blank(r["text"]):
                continue
            if r["item_index"] is None:
                required = r["field"] in MODULE_TEXT_FIELDS and r["field"] in req.required
            else:
                required = r["field"] in ITEM_TEXT_FIELDS and req.items is not None and r["field"] in req.items.required
            if required:
                out.append(r["id"])
    return sorted(out)


def slot_check_state(result: Mapping[str, Any]) -> dict[str, Any]:
    """슬롯 규칙 검사 결과(`pipeline/aplus/slot_check.check_slot`) → 검사 상태(AI-38). complete=false 는 failed 이고 범위 부족 사유를
    그대로 둔다. AI 단계 실행 실패(StageReport failed)와 섞지 않는다 — 이 함수는 검사가 끝난 결과만 받는다.
    상태 값은 기존 검사 상태(BlockCheck · settled / failed)를 쓴다. 출처 블록의 상태로 settled 를 만들지 않는다(AI-13)."""
    if result.get("complete"):
        return {"state": "settled", "reasons": []}
    return {"state": "failed", "reasons": list(result.get("incomplete_reasons") or ["incomplete"])}


def missing_required_text_rows(db: Session, job_id: int) -> list[int]:
    """확정 차단용(PM 11-27 4-1 · 12-07 사용자 결정) — 포함(bucket include) 모듈 중 필수 글 칸의 **슬롯 행 자체가 없는** 모듈 id(자리 순서).

    `empty_required_text_slots`(A7 — 행은 있고 문구가 빈 칸)가 보지 않는 나머지다. 행이 없는 칸은 셀러가 채울 수 없으므로 남는 길은 그 모듈의
    제외다(README 7.9 ① 「셀러가 채우거나 그 모듈을 제외한다」). 확정 응답은 reason 없는 409 INVALID_STATE — 가리킬 슬롯 id 가 없어 A7 의
    `textSlotIds` 를 쓰지 않는다(모듈 id 를 넣거나 없는 id 를 만들지 않는다).
    - 입력 · 근거는 A7 과 같다: 포함 모듈의 현재 저장값 + 작업에 고정된 규격(`job_aplus_pin`). 결과 판이 없거나 포함 모듈이 없으면 [] ·
      판정 근거가 없으면 `RequiredSlotBasisMissing`(A7 과 같이 확정을 막는다). 제외 모듈은 보지 않는다(복원하면 다시 본다).
    - 모듈 칸: `requirements(template, layout, mode).required` 의 글 칸(`MODULE_TEXT_FIELDS`) 중 그 모듈에 `item_index` 없는 행이 없는 칸.
    - 항목 칸: `items.required` 에 그 이름 그대로 있는 글 칸(`ITEM_TEXT_FIELDS` — `a|b` 묶음은 A7 과 같이 보지 않음) × **이미 있는 항목 번호만**.
      항목 번호 = 그 모듈의 텍스트 슬롯 · 이미지 칸(`aplus_image_slot`) · 항목 색(`aplus_item_color`) 행의 `item_index` 합집합(FE `slot-assembly`
      `declared` 와 같음). 없는 반복 항목을 만들어 보지 않는다 — 항목 수 부족은 여기서 막지 않는다.
    - 필수 칸은 A7 과 같이 배치 변형 · 모드를 반영한 `requirements` 로 정한다. 규격에 없는 템플릿은 보지 않는다(필수라고 추측하지 않음).
      이미지 칸 · 금지 배치 · 항목 수 오류 · 모듈 `state` 자체로는 막지 않는다(그 정책은 이 판정 밖).
    """
    from app.flows import aplus_pin
    from pipeline.aplus.spec import AplusSpecError

    modules = db.execute(text(
        "SELECT m.id, m.template, m.layout, m.mode FROM aplus_module m JOIN aplus_result r ON r.id = m.result_id "
        "WHERE r.job_id = :j AND m.bucket = 'include' ORDER BY m.position"), {"j": job_id}).mappings().all()
    if not modules:
        return []
    pin = aplus_pin.job_pin(db, job_id)
    if pin is None:
        raise RequiredSlotBasisMissing(f"작업 {job_id} 에 A+ 판 고정이 없다")
    try:
        spec = aplus_pin.load_pinned_spec(pin["raw"], pin["spec_sha256"])
    except (aplus_pin.PinnedSpecMismatch, AplusSpecError) as e:
        raise RequiredSlotBasisMissing(f"작업 {job_id} 의 고정 규격을 쓸 수 없다 — {e}") from e
    ids = [m["id"] for m in modules]
    texts = db.execute(text("SELECT module_id, field, item_index FROM aplus_text_slot WHERE module_id = ANY(:m)"), {"m": ids}).all()
    items = db.execute(text(
        "SELECT module_id, item_index FROM aplus_text_slot WHERE module_id = ANY(:m) AND item_index IS NOT NULL "
        "UNION SELECT module_id, item_index FROM aplus_image_slot WHERE module_id = ANY(:m) AND item_index IS NOT NULL "
        "UNION SELECT module_id, item_index FROM aplus_item_color WHERE module_id = ANY(:m)"), {"m": ids}).all()
    have = {(r.module_id, r.field, r.item_index) for r in texts}
    out: list[int] = []
    for m in modules:
        if m["template"] not in spec.template_ids:
            continue
        req = spec.requirements(m["template"], layout=m["layout"], mode=m["mode"])
        missing = any(f in req.required and (m["id"], f, None) not in have for f in MODULE_TEXT_FIELDS)
        if not missing and req.items is not None:
            indexes = sorted(i for mid, i in items if mid == m["id"])
            missing = any(f in req.items.required and (m["id"], f, i) not in have for i in indexes for f in ITEM_TEXT_FIELDS)
        if missing:
            out.append(m["id"])
    return out
