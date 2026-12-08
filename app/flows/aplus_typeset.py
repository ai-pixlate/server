"""A+ 자동 조판(AI `pipeline/aplus/typeset.adjust_module`)과 서버를 잇는 어댑터.

합의(T1 · T2 · T5 · T7 — AI 동의): 측정은 FE 렌더러가 한다 · 결과 판을 만들 때 한 번만 · 저장 원천은 AI 출력 `system`. FE 측정 결과의
`fieldPath` ↔ AI 내부 `blockId` 연결은 BE 몫(FE 제안 동의).

이 모듈이 하는 것(계약이 확정된 범위):
- `make_measurer` — AI 가 부르는 측정기(`typeset_geometry.SectionMeasurer` 모양: (section, blocks) → blockId → 측정 결과)를,
  글 칸 경로(`fieldPath`) 단위로 재는 함수(`measure_fields`)에 잇는다. 실제 FE 측정 호출의 요청 · 응답 형식(M1)은 미결이라
  `measure_fields` 는 호출자가 넣는다(시험은 가짜 측정기).
- 측정 결과가 없거나(None · 응답에 그 칸이 빠짐) 실패면 `{"ok": False, …}` 로 넘긴다 — 넘침 없음(정상)으로 채우지 않는다(AI-17 방향 · FE 동의 「`overflow:false` 로 채우지 않음」).
- `outcome_by_field` — AI 결과의 칸별 기록을 **AI 상태 그대로** 보존해 꺼낸다(조정 불필요 · 해소 · 넘침 남음 · 측정 실패를 호출자가 구분).
- `system_by_field` — 그 가운데 적용값(상자 · 배율 · 줄바꿈 적용)만 글 칸 경로별로 꺼낸다. None 은 「남긴 조정 없음」일 뿐이라
  조정 불필요인지 측정 실패인지는 이 값으로 알 수 없다 — 구분은 `outcome_by_field` 로 한다.

- `save_systems` — AI 결과의 칸별 `system` 을 모듈의 글 칸(`aplus_text_slot.layout_adjust.system`)에 저장한다(저장 원천 = AI 출력
  `system` — docs/ai/aplus.md 4.9). 저장 키는 `app/layout_adjust`(상자 `layout_bbox` · `font_scale` · `line_break_applied`).

하지 않는 것: AI 상태 값을 공개 값으로 내보내지 않는다(A+ 넘침 신호 이름은 미결 — README 7.9 ③ · N5 넘침 미표시). 작업 흐름 연결
(N4 조판 단계 · 조판 입력 측정 · 첫 측정 이동)은 아직 없다. 렌더 요청에 적용값을 싣는 것은 B5(`aplus_render.applied_input`)가 하고,
FE 측정 함수 요청 · 응답 변환은 `app/flows/aplus_typeset_measure.py`(FE 제안 형식 — 미확정)가 한다.
"""
from __future__ import annotations

import copy
import dataclasses
import json
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Sequence

from sqlalchemy import text
from sqlalchemy.orm import Session

from app import layout_adjust as layout

MeasureFields = Callable[[Mapping[str, Any], Sequence[Mapping[str, Any]]], Mapping[str, Mapping[str, Any] | None]]
NOT_MEASURED = "not_measured"  # 서버 내부 기록용(공개 값 아님) — 측정 결과가 오지 않은 칸

# AI `typeset_adjust.adjust_section` 의 칸 상태(origin/develop bf0a90c `pipeline/handoff/typeset_adjust.py` adjust_section 문서).
# 서버가 새 이름을 붙이지 않고 AI 값을 그대로 보존한다. 목록에 없는 값이 와도 바꾸거나 버리지 않는다(AI 판이 바뀐 신호 — 호출자가 판단).
AI_STATUSES = ("not_needed", "resolved", "unresolved", "measure_failed")
_MEASURE_FAILED_CAUSE = "measure_failed:"  # unresolved 의 원인 — 조정 시도 중 측정 실패(AI `_causes`)


def make_measurer(measure_fields: MeasureFields) -> Callable[[Mapping[str, Any], Sequence[Mapping[str, Any]]], dict[int, dict[str, Any]]]:
    """AI 측정기 모양의 함수를 만든다.

    measure_fields(section, trials) → {fieldPath: FE 측정 결과 | None}. trials = [{fieldPath, text, box, style}] — AI 가 시험하는 값
    (줄바꿈 조정 문구 · 넓힌 상자 · 줄인 배율)을 그대로 넘긴다. 반환은 AI 가 읽는 {blockId: 측정 결과}.
    """
    def measure(section: Mapping[str, Any], blocks: Sequence[Mapping[str, Any]]) -> dict[int, dict[str, Any]]:
        by_path: dict[str, int] = {}
        trials = []
        for b in blocks:
            path = b["field"]
            if path in by_path:
                raise ValueError(f"같은 글 칸이 두 번 왔다: {path}")
            by_path[path] = b["blockId"]
            trials.append({"fieldPath": path, "text": b["text"], "box": dict(b["box"]), "style": dict(b["style"])})
        got = measure_fields(section, trials)
        out: dict[int, dict[str, Any]] = {}
        for path, bid in by_path.items():
            raw = got.get(path)
            out[bid] = dict(raw) if raw is not None else {"ok": False, "reason": NOT_MEASURED}
        return out

    return measure


@dataclass(frozen=True)
class FieldOutcome:
    """글 칸 하나의 자동 조판 결과 — AI 기록을 해석 없이 보존한다(서버 내부 · 공개 값 아님).

    status: AI 상태 그대로(AI_STATUSES 밖의 값도 그대로). system: 남긴 조정(없으면 None). reason: measure_failed 의 측정 실패 사유
    (예: 측정 결과가 오지 않으면 `not_measured`). causes: unresolved 의 원인 목록. remaining_overflow: unresolved 의 남은 넘침
    (AI 가 최종 입력을 다시 쟀는데 측정이 실패하면 None). raw: AI 기록 행 사본(조정 단계 · 측정 횟수 등 — 기록 · 검수용).
    """

    status: str
    system: dict[str, Any] | None
    reason: str | None
    causes: tuple[str, ...]
    remaining_overflow: dict[str, Any] | None
    raw: dict[str, Any] = field(repr=False)

    @property
    def measure_failures(self) -> tuple[str, ...]:
        """측정이 실패한 때 — 'before'(처음 측정) · 'during'(조정 시도 중) · 'after'(남긴 입력을 다시 잰 측정).
        빈 값이면 측정 실패 없음. AI 기록의 위치만 읽는다(origin/develop typeset_adjust.adjust_section · _causes)."""
        out = []
        if self.status == "measure_failed":
            out.append("before")
        if any(c.startswith(_MEASURE_FAILED_CAUSE) for c in self.causes):
            out.append("during")
        if self.status == "unresolved" and "remainingOverflow" in self.raw and self.raw["remainingOverflow"] is None:
            out.append("after")
        return tuple(out)


def outcome_by_field(result: Mapping[str, Any]) -> dict[str, FieldOutcome]:
    """`adjust_module` 결과 → {글 칸 경로: FieldOutcome}. 칸이 없으면(글 칸 없는 모듈) 빈 dict."""
    out: dict[str, FieldOutcome] = {}
    for path, row in (result.get("fields") or {}).items():
        sys_ = row.get("system")
        out[path] = FieldOutcome(
            status=row["status"],
            system=None if sys_ is None else {"box": dict(sys_["box"]), "fontScale": sys_["fontScale"],
                                              "lineBreakApplied": sys_["lineBreakApplied"]},
            reason=row.get("reason"),
            causes=tuple(row.get("causes") or ()),
            remaining_overflow=copy.deepcopy(row.get("remainingOverflow")),
            raw=copy.deepcopy(dict(row)),
        )
    return out


def system_by_field(result: Mapping[str, Any]) -> dict[str, dict[str, Any] | None]:
    """`adjust_module` 결과 → {글 칸 경로: system(box · fontScale · lineBreakApplied) | None} — 적용값 추출용.
    None = 남긴 조정 없음(조정 불필요 · 측정 실패 · 바꾼 것 없이 넘침 남음 모두). 어느 쪽인지는 `outcome_by_field` 로 구분한다."""
    return {path: o.system for path, o in outcome_by_field(result).items()}


def system_value(system: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """AI `system`({box, fontScale, lineBreakApplied}) → 저장 키(`layout_adjust` system). None → None."""
    if system is None:
        return None
    box = system["box"]
    return {"layout_bbox": {k: box[k] for k in layout.BOX_KEYS}, "font_scale": system["fontScale"],
            "line_break_applied": system["lineBreakApplied"]}


def save_systems(db: Session, module_id: int, result: Mapping[str, Any]) -> dict[str, FieldOutcome]:
    """`adjust_module` 결과의 칸별 system 을 모듈 글 칸에 저장한다(호출자 트랜잭션 · 커밋은 호출자). 반환 = 칸별 AI 기록(내부 기록용).

    - 결과 판을 만들 때 한 번만 부르는 값이다(T5) — 칸의 system 을 AI 결과로 바꿔 쓴다. system 이 None(조정 불필요 · 측정 실패 ·
      바꾼 것 없이 넘침 남음)이면 system 을 비운다. 셀러 값(user) · legacy 는 그대로 둔다.
    - AI 결과에 있는데 모듈에 없는 칸 · 같은 경로 칸이 둘 · 저장값이 지금 형식으로 읽히지 않는 칸(legacy) · 저장 모양으로 다시 읽히지
      않는 system(상자 · 배율 형식 오류)은 ValueError — 아무것도 쓰지 않는다(저장 전에 모두 검사).
    - AI 결과에 없는 칸(값이 비어 AI 가 조판하지 않은 칸)은 건드리지 않는다.
    - revision 은 올리지 않는다 — 셀러에게 열리기 전(N4) 생성 단계의 쓰기다. 흐름 연결 때 상태 확인은 호출자가 한다."""
    outcomes = outcome_by_field(result)
    rows = db.execute(text("SELECT id, field_path, layout_adjust FROM aplus_text_slot WHERE module_id = :m ORDER BY id FOR UPDATE"),
                      {"m": module_id}).mappings().all()
    by_path: dict[str, Mapping[str, Any]] = {}
    for r in rows:
        if r["field_path"] in by_path:
            raise ValueError(f"모듈 {module_id} 에 같은 글 칸 경로가 둘이다: {r['field_path']}")
        by_path[r["field_path"]] = r
    lack = sorted(set(outcomes) - set(by_path))
    if lack:
        raise ValueError(f"자동 조판 결과의 글 칸이 모듈 {module_id} 에 없다: {lack}")
    writes: list[tuple[int, dict[str, Any] | None]] = []
    for path, o in outcomes.items():
        row = by_path[path]
        state = layout.parse(row["layout_adjust"])
        if row["layout_adjust"] is not None and state.legacy is not None:
            raise ValueError(f"글 칸 {row['id']}({path}) 저장값이 지금 형식으로 읽히지 않는다 — system 을 덮어쓰지 않는다")
        new = dataclasses.replace(state, system=system_value(o.system))
        saved = layout.dump(new)
        if (layout.parse(saved) if saved is not None else layout.EMPTY) != new:
            raise ValueError(f"글 칸 {row['id']}({path}) 의 system 이 저장 모양으로 읽히지 않는다: {o.system}")
        if new != state:
            writes.append((row["id"], saved))
    for sid, saved in writes:
        db.execute(text("UPDATE aplus_text_slot SET layout_adjust = CAST(:a AS jsonb) WHERE id = :t"),
                   {"a": None if saved is None else json.dumps(saved, ensure_ascii=False), "t": sid})
    return outcomes
