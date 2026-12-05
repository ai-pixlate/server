"""A+ 결과 판 조회 · 텍스트 슬롯 저장 — 정본 docs/openapi.yaml aplusGet · aplusTextSlotPatch, docs/README.md 7.9 ①(FE 12-01 D1 ~ D6).

- 조회: 작업의 현재 결과 판(aplus_result 한 행). 없으면 200 + resultId null · 빈 배열(D4). 모듈은 displayOrder(만든 모듈만 position 차례 1부터 — D1),
  슬롯은 order(기본 순서 — D2) 오름차순. 모듈 images[] · render = ③ A11(12-04 BE 최종 제안 · FE 동의 12-05 — app/flows/aplus_render
  `public_images` · `public_render`). pending · running 동안 다시 조회하는 것(2초)은 FE 동작이다 — 서버는 조회 때 값을 계산할 뿐 밀어 주지 않는다.
  모듈 items[{itemIndex, color}] = 5A 최소 연결안(12-04 BE 제안 · FE c1e1382 — app/flows/aplus_result.wire_items · 읽기 전용).
  슬롯 check · signals = 슬롯 규칙 검사(app/flows/aplus_slot_check — ③ S · AI 회신 12-05). 규칙 검사 비활성 실행이면 null · [](원본 블록과 같은 스위치).
- 저장: 블록 PATCH 「저장 공통」 처리 순서 그대로(형식 422 → 소유 404 → 작업 잠금 503 → N5 아니면 409 → 멱등 → 대상 슬롯 404 → revision 409
  → 업무 검증 400 → 같은 값 → 적용). 원본 블록은 바꾸지 않는다 — 출처 블록의 A+ 「사용자수정」 표시는 위치 · 수단 미정이라 미구현(README 7.9 ③ A12).
  문구가 바뀌면 그 모듈의 슬롯 규칙 검사를 다시 등록한다(내부 시도 — 공개 TaskType 아님). 모듈 재판정 렌더는 미결 · 미연결(rerenderTaskId 는 늘 null).
- 배치는 블록과 같은 저장 모양 · 같은 생략/null 의미(app/layout_adjust). C-1 은 A+ 슬롯에 한정해 적용한다(FE 12-04 합의 — 원본 블록 계약은
  그대로): `fontScale` 1.0 은 null 로 바꾸지 않고 셀러 값으로 저장한다(「원래 크기 고정」 — 자동 배율보다 우선). 서버는 템플릿 기본 글 영역을
  모르므로 상자도 null 로 바꾸지 않는다(D6). null · 안쪽 null = 셀러 값 해제 → 적용값은 자동 조판값(`autoAdjust`)이 있으면 그 값, 없으면 기본.
- 공개 `autoAdjust` = 자동 조판 결과(system — box · fontScale · lineBreakApplied). `layoutAdjust` 는 셀러 값만.
"""
from __future__ import annotations

import dataclasses
import json
import re
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, ConfigDict, StrictStr, field_validator, model_validator
from sqlalchemy import text
from sqlalchemy.orm import Session

from app import edit_idempotency as idem
from app import layout_adjust as layout
from app.db import get_db
from app.routers.cfm import LayoutAdjustBody, _require_job_owned
from app.security import get_current_seller

router = APIRouter(tags=["Review"])

CANVAS_WIDTH, CANVAS_HEIGHT = 970, 300  # 모듈 캔버스(좌표계 합의 FE 12-01)
_OP_SLOT_PATCH = "aplusTextSlotPatch"

# D2 기본 순서: label → headline → subheadline → body → 반복 항목(순번 차례로 title · body). 템플릿별 예외는 미합의.
_MODULE_FIELD_RANK = {"label": 0, "headline": 1, "subheadline": 2, "body": 3}
_ITEM_FIELD_RANK = {"title": 0, "body": 1}
_ITEM_PATH = re.compile(r"^items\[\d+\]\.")


def _slot_rank(r) -> tuple:
    """기본 순서 열쇠. 모듈 수준 칸 → 반복 항목(순번 · title · body). 알 수 없는 칸은 맨 뒤(fieldPath 차례) — AI 규격 칸 밖이라 생기지 않아야 한다."""
    if r["item_index"] is None and r["field"] in _MODULE_FIELD_RANK and not _ITEM_PATH.match(r["field_path"]):
        return (0, _MODULE_FIELD_RANK[r["field"]], 0, "", r["id"])
    if r["item_index"] is not None and r["field"] in _ITEM_FIELD_RANK:
        return (1, r["item_index"], _ITEM_FIELD_RANK[r["field"]], "", r["id"])
    return (2, 0, 0, r["field_path"], r["id"])


def _slot_dict(r, order: int, checks: dict | None = None) -> dict:
    """`checks` = 칸별 슬롯 규칙 검사 상태(app.flows.aplus_slot_check.job_slot_states). None = 규칙 검사 비활성(원본 블록과 같은 스위치) — check null."""
    from app.flows import aplus_slot_check

    check, signals = aplus_slot_check.public(None if checks is None else checks.get(r["id"]), r["text"])
    return {
        "textSlotId": r["id"],
        "field": r["field"],
        "itemIndex": r["item_index"],
        "fieldPath": r["field_path"],
        "order": order,
        "text": r["text"],
        "textOrigin": r["text_origin"],
        "sourceBlockIds": list(r["source_block_ids"] or []),
        "revision": r["revision"],
        "edited": r["edited"],
        "layoutAdjust": layout.layout_view(layout.parse(r["layout_adjust"])),
        "autoAdjust": layout.aplus_auto_view(layout.parse(r["layout_adjust"])),  # 자동 조판 결과(system) — 셀러 값과 구분(FE 12-04)
        # 슬롯 규칙 검사(README 7.9 ③ S — AI 회신 12-05): 칸 자체의 검사 상태 · 유효 신호. 출처 블록 검사로 채우지 않는다(AI-13)
        "check": check,
        "signals": signals,
    }


_SLOT_COLS = ("ts.id, ts.module_id, ts.field, ts.item_index, ts.field_path, ts.text, ts.text_origin, ts.source_block_ids, "
              "ts.revision, ts.edited, ts.layout_adjust")


def _ordered_slots(rows, checks: dict | None = None) -> list[dict]:
    """한 모듈의 슬롯 행 → 계약 AplusTextSlot 목록(order 1부터 · 배열 순서 = order)."""
    return [_slot_dict(r, i, checks) for i, r in enumerate(sorted(rows, key=_slot_rank), start=1)]


def _checks(db: Session, job_id: int, module_ids: list[int] | None = None) -> dict | None:
    from app.flows import aplus_slot_check

    return aplus_slot_check.job_slot_states(db, job_id, module_ids)


def _slot_view(db: Session, slot_id: int, job_id: int) -> dict:
    """슬롯 하나를 조회 응답과 같은 모양 · 같은 order 로(같은 모듈 슬롯 전체로 순서를 센다)."""
    rows = db.execute(text(
        f"SELECT {_SLOT_COLS} FROM aplus_text_slot ts "
        "WHERE ts.module_id = (SELECT module_id FROM aplus_text_slot WHERE id = :t)"), {"t": slot_id}).mappings().all()
    checks = _checks(db, job_id, [rows[0]["module_id"]]) if rows else None
    return next(s for s in _ordered_slots(rows, checks) if s["textSlotId"] == slot_id)


def result_view(db: Session, job_id: int) -> dict:
    """계약 AplusResult. 결과 판이 없으면 D4 응답."""
    res = db.execute(text("SELECT id, omitted_positions FROM aplus_result WHERE job_id = :j"), {"j": job_id}).mappings().first()
    if res is None:
        return {"resultId": None, "omittedPositions": [], "modules": []}
    mods = db.execute(text(f"SELECT {_MODULE_COLS} FROM aplus_module WHERE result_id = :r ORDER BY position, id"),
                      {"r": res["id"]}).mappings().all()
    slots: dict[int, list] = {}
    for r in db.execute(text(
            f"SELECT {_SLOT_COLS} FROM aplus_text_slot ts JOIN aplus_module m ON m.id = ts.module_id WHERE m.result_id = :r"),
            {"r": res["id"]}).mappings().all():
        slots.setdefault(r["module_id"], []).append(r)
    omitted = res["omitted_positions"]
    if isinstance(omitted, str):
        omitted = json.loads(omitted)
    checks = _checks(db, job_id, [m["id"] for m in mods])
    pin_env = _pin_env(db, job_id)
    return {
        "resultId": res["id"],
        "omittedPositions": sorted(omitted, key=lambda o: o["position"]),
        "modules": [_module_dict(m, n, slots.get(m["id"], []), checks, _media(db, job_id, m["id"], pin_env))
                    for n, m in enumerate(mods, start=1)],
    }


_MODULE_COLS = "id, result_id, position, state, template, layout, mode, mirror, bucket, revision"


def _module_dict(m, display_order: int, slot_rows, checks: dict | None, media: dict) -> dict:
    return {
        "moduleId": m["id"],
        "position": m["position"],
        "displayOrder": display_order,  # D1: 만든 모듈만 position 차례로 1부터(제외 모듈도 번호 유지 — 제외는 bucket 일 뿐 행이 남는다)
        "state": m["state"],
        "bucket": m["bucket"],  # 셀러 모듈 제외(FE 12-03) — state · 렌더 상태와 분리
        "revision": m["revision"],  # 모듈 제외 · 복원 전용(슬롯 revision 과 독립)
        "template": m["template"],
        "layout": m["layout"],
        "mode": m["mode"],
        "mirror": m["mirror"],
        "texts": _ordered_slots(slot_rows, checks),
        **media,
    }


def _media(db: Session, job_id: int, module_id: int, pin_env: tuple) -> dict:
    """공개 images[] · items[] · render(③ A11 — 12-04 BE 최종 제안 · FE 동의 12-05 — app/flows/aplus_render.public_images · public_render ·
    5A 최소 연결안 items[{itemIndex, color}] — app/flows/aplus_result.wire_items · FE c1e1382 · 사용자 지시 12-05)."""
    from app.flows import aplus_render, aplus_result

    return {"images": aplus_render.public_images(db, module_id),
            "items": aplus_result.wire_items(db, module_id),
            "render": aplus_render.public_render(db, job_id, module_id, *pin_env)}


def _pin_env(db: Session, job_id: int) -> tuple:
    from app.flows import aplus_render

    return aplus_render.pinned_render(db, job_id), aplus_render.render_env()


def _module_view(db: Session, module_id: int, job_id: int) -> dict:
    """모듈 하나를 조회 응답(aplusGet modules[])과 같은 모양 · 같은 displayOrder 로."""
    m = db.execute(text(f"SELECT {_MODULE_COLS} FROM aplus_module WHERE id = :m"), {"m": module_id}).mappings().one()
    n = db.execute(text("SELECT count(*) FROM aplus_module WHERE result_id = :r AND (position, id) <= (:p, :m)"),
                   {"r": m["result_id"], "p": m["position"], "m": module_id}).scalar()
    rows = db.execute(text(f"SELECT {_SLOT_COLS} FROM aplus_text_slot ts WHERE ts.module_id = :m"), {"m": module_id}).mappings().all()
    return _module_dict(m, n, rows, _checks(db, job_id, [module_id]), _media(db, job_id, module_id, _pin_env(db, job_id)))


@router.get("/jobs/{job_id}/aplus", summary="A+ 결과 판 조회(모듈 · 텍스트 슬롯)")
def get_aplus(job_id: int, db: Session = Depends(get_db), seller_id: int = Depends(get_current_seller)):
    from app.flows import preview_view

    preview_view.read_snapshot(db)  # 판 · 모듈 · 슬롯을 한 조회 시점으로
    _require_job_owned(db, job_id, seller_id)
    return result_view(db, job_id)


class SlotUpdate(BaseModel):
    """요청 형식(계약 AplusTextSlotPatch): revision 필수(정수 값), text · layoutAdjust 는 바꾼 것만, 정의되지 않은 키 422.
    text 는 문자열만(null · 숫자 422). text · layoutAdjust 둘 다 없으면(revision 만) 422(README 7.9 ① — FE 동의 12-02)."""
    model_config = ConfigDict(extra="forbid")

    text: Optional[StrictStr] = None
    revision: int
    layoutAdjust: Optional[LayoutAdjustBody] = None  # 생략 = 그대로, null = 셀러 조정 전부 해제(model_fields_set 으로 구분)

    @field_validator("revision", mode="before")
    @classmethod
    def _integer_value(cls, v):
        return idem.integer_value(v)

    @field_validator("text", mode="before")
    @classmethod
    def _text_not_null(cls, v):
        if v is None:
            raise ValueError("text must be a string")
        return v

    @model_validator(mode="after")
    def _has_change(self):
        if not ({"text", "layoutAdjust"} & self.model_fields_set):
            raise ValueError("at least one of text, layoutAdjust is required")
        return self


def _check_canvas(db: Session, state: layout.LayoutState) -> None:
    """업무 검증(저장 공통 7단계 자리 — README 7.9 ① 「슬롯 배치」 · FE 동의 12-02): 요청을 기존 값과 합성한 **최종 적용 셀러 상자**가
    모듈 캔버스 안이어야 한다(허용 오차 없음 · 보정하지 않음 · 400). 셀러 상자가 없으면(해제 · 처음부터 없음) 적용 상자는 템플릿 기본 글 영역이고,
    서버는 그 값을 모르므로(작업에 고정된 규격 · 디자인 판의 기본값 — 계산 경로 없음) 검사하지 않는다. 글자 ink 넘침은 이 검사와 별개다."""
    box = state.user_box
    if box is None:
        return
    errs = layout.box_range_errors(box, CANVAS_WIDTH, CANVAS_HEIGHT)
    if errs:
        db.rollback()
        raise HTTPException(status_code=400, detail={
            "code": "VALIDATION_ERROR", "message": "layoutAdjust.box must be inside the module canvas",
            "fields": [{"loc": ["body", "layoutAdjust", "box"], "msg": m.replace("section", "canvas")} for m in errs]})


@router.patch("/jobs/{job_id}/aplus/text-slots/{text_slot_id}", summary="A+ 텍스트 슬롯 수정(문구 · 배치 · 멱등)")
def update_text_slot(
    job_id: int,
    text_slot_id: int,
    body: SlotUpdate,
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key", min_length=1, max_length=128,
                                            pattern=idem.KEY_PATTERN),
    db: Session = Depends(get_db),
    seller_id: int = Depends(get_current_seller),
):
    from app import execution

    _require_job_owned(db, job_id, seller_id)
    sha = idem.request_sha256(_OP_SLOT_PATCH, {"jobId": job_id, "textSlotId": text_slot_id},
                              layout.canonical_number(body.model_dump(exclude_unset=True)))
    with idem.lock_window(db):  # 잠금 대기 한도 초과 → 503
        job = execution.lock_job(db, job_id)
        if job["current_step"] != "N5" or job["status"] != "review":
            raise HTTPException(status_code=409, detail={"code": "INVALID_STATE", "message": "A+ 슬롯은 N5 검수 중에만 수정한다",
                                                         "reason": "job_not_editable"})
        cur = db.execute(text(
            "SELECT ts.id, ts.module_id, ts.text, ts.revision, ts.layout_adjust FROM aplus_text_slot ts "
            "JOIN aplus_module m ON m.id = ts.module_id JOIN aplus_result r ON r.id = m.result_id "
            "WHERE ts.id = :t AND r.job_id = :j FOR UPDATE OF ts"), {"t": text_slot_id, "j": job_id}).mappings().first()
    replayed = idem.replay_or_reject(db, seller_id=seller_id, job_id=job_id, operation=_OP_SLOT_PATCH, key=idempotency_key, sha=sha)
    if replayed is not None:
        return replayed
    if not cur:
        db.rollback()
        raise HTTPException(status_code=404, detail="text slot not found")
    if cur["revision"] != body.revision:
        latest = _slot_view(db, text_slot_id, job_id)
        db.rollback()
        raise HTTPException(status_code=409, detail={"code": "REVISION_CONFLICT", "message": "text slot was changed", "current": latest})

    state = layout.parse(cur["layout_adjust"])
    new_state = state
    if "layoutAdjust" in body.model_fields_set:
        patch = None if body.layoutAdjust is None else body.layoutAdjust.model_dump(exclude_unset=True)
        # 기본 상자를 모른다 → 상자 정규화 없음(D6) · C-1 A+ 한정 — fontScale 1.0 도 셀러 값으로 저장(FE 12-04)
        new_state = layout.apply_patch(state, patch, None, normalize_scale=False)
        _check_canvas(db, new_state)  # 부분 layoutAdjust(예: fontScale 만)도 기존 상자와 합성한 최종 상자를 본다
    text_changed = "text" in body.model_fields_set and body.text != cur["text"]
    if text_changed and new_state.system is not None and new_state.system.get("line_break_applied"):
        # AI-16(12-02): 셀러가 문구를 고치면 자동 조정을 다시 부르지 않는다. 지난 자동 줄바꿈 적용만 해제하고 배율 등 나머지 system 값은
        # 그대로 둔다. 셀러가 넣은 줄바꿈은 문구 그대로 저장된다(이 서버는 문구를 바꾸지 않는다).
        new_state = dataclasses.replace(new_state, system={**new_state.system, "line_break_applied": False})
    layout_changed = new_state != state
    if text_changed:
        db.execute(text("UPDATE aplus_text_slot SET text = :x, edited = true WHERE id = :t"), {"x": body.text, "t": text_slot_id})
        # 원본 블록(text_block)은 읽지도 쓰지도 않는다 — A+ 슬롯 저장은 원본 번역 처리(blockStatus · 경고 · 재시도 · 확정 확인)를 바꾸지 않는다
        # (README 7.9 ③ A12 · tests/test_aplus_source_block_regression.py). 출처 블록의 A+ 「사용자수정」 표시는 위치 · 수단 미정 — 미구현.
    if layout_changed:
        saved = layout.dump(new_state)
        db.execute(text("UPDATE aplus_text_slot SET layout_adjust = CAST(:a AS jsonb) WHERE id = :t"),
                   {"a": None if saved is None else json.dumps(saved, ensure_ascii=False), "t": text_slot_id})
    measure_id = None
    if text_changed or layout_changed:  # 둘 다 바뀌어도 revision 은 한 번
        db.execute(text("UPDATE aplus_text_slot SET revision = revision + 1, updated_at = now() WHERE id = :t"), {"t": text_slot_id})
        # 모듈 측정(README 7.9 ② 「A+ 모듈 측정」 — 입력 변경 재측정 · 내부). 작업 판 고정 저장 전에는 만들지 않는다(None)
        from app.flows import aplus_render

        measure_id = aplus_render.request_measure(db, job_id, cur["module_id"])
    check_id = None
    if text_changed:  # 슬롯 규칙 검사(③ S — AI 회신 12-05): 수정 뒤 재검사 — 그 모듈에서 현재 의미 입력의 끝난 결과가 없는 칸만 등록
        # (같은 문구 저장 · 배치만 저장은 여기 오지 않는다 — 등록 없음)
        from app.flows import aplus_slot_check

        check_id = aplus_slot_check.register(db, job_id, cur["module_id"], trigger=aplus_slot_check.EDIT)
    # rerenderTaskId 는 null 그대로 — 모듈 측정 · 슬롯 검사는 공개 TaskType 이 아니다(③ O4 · A 결정 12-03)
    resp: dict[str, Any] = {"textSlot": _slot_view(db, text_slot_id, job_id), "rerenderTaskId": None}
    if idempotency_key is not None:
        idem.record(db, seller_id=seller_id, job_id=job_id, operation=_OP_SLOT_PATCH, key=idempotency_key, sha=sha,
                    status_code=200, response=resp)
    db.commit()
    queued = [x for x in (measure_id, check_id) if x is not None]
    if queued:
        execution.dispatch(queued)  # 측정 app.tasks.run_aplus_render(FE 준비 전이면 워커가 미룬다) · 검사 app.tasks.run_aplus_slot_check
    return resp


# ── 모듈 제외 · 복원(aplusModulePatch — FE 12-03 동의 구조 · README 7.9 ① 「모듈 제외」) ─────────────────────────────
_OP_MODULE_PATCH = "aplusModulePatch"


class ModuleAction(BaseModel):
    """요청 형식(계약 AplusModulePatch): action · revision 필수(revision 은 정수 값 — 블록 · 슬롯과 같은 판단), 정의되지 않은 키 422."""
    model_config = ConfigDict(extra="forbid")

    action: Literal["exclude", "restore"]
    revision: int

    @field_validator("revision", mode="before")
    @classmethod
    def _integer_value(cls, v):
        return idem.integer_value(v)


@router.patch("/jobs/{job_id}/aplus/modules/{module_id}", summary="A+ 모듈 제외 · 복원(멱등)")
def update_module(
    job_id: int,
    module_id: int,
    body: ModuleAction,
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key", min_length=1, max_length=128,
                                            pattern=idem.KEY_PATTERN),
    db: Session = Depends(get_db),
    seller_id: int = Depends(get_current_seller),
):
    """처리 순서는 sectionPatch 1~7 그대로: 형식 422 → 소유 404 → 작업 잠금 503 → N5 아니면 409 → 멱등 → 대상 모듈 404 →
    revision 409(같은 상태 요청이어도 먼저) → 같은 상태 200 변경 없음 → 적용(bucket · revision+1, 멱등 기록과 한 트랜잭션).
    제외 · 복원은 bucket 과 모듈 revision 만 바꾼다 — 모듈 id · 순서 · state · 문구 · 편집값 · 배치 · 슬롯 revision · 생략 자리 · 원본 섹션 · 블록은
    그대로이고 검사 · 렌더를 등록하지 않는다. 마지막 포함 모듈의 제외도 허용한다(포함 0개는 확정에서 막는다)."""
    from app import execution

    _require_job_owned(db, job_id, seller_id)
    sha = idem.request_sha256(_OP_MODULE_PATCH, {"jobId": job_id, "moduleId": module_id}, body.model_dump())
    with idem.lock_window(db):  # 잠금 대기 한도 초과 → 503
        job = execution.lock_job(db, job_id)
        if job["current_step"] != "N5" or job["status"] != "review":
            raise HTTPException(status_code=409, detail={"code": "INVALID_STATE", "message": "A+ 모듈은 N5 검수 중에만 제외 · 복원한다",
                                                         "reason": "job_not_editable"})
        cur = db.execute(text(
            "SELECT m.id, m.bucket, m.revision FROM aplus_module m JOIN aplus_result r ON r.id = m.result_id "
            "WHERE m.id = :m AND r.job_id = :j FOR UPDATE OF m"), {"m": module_id, "j": job_id}).mappings().first()
    replayed = idem.replay_or_reject(db, seller_id=seller_id, job_id=job_id, operation=_OP_MODULE_PATCH, key=idempotency_key, sha=sha)
    if replayed is not None:
        return replayed
    if not cur:
        db.rollback()
        raise HTTPException(status_code=404, detail="module not found")
    if cur["revision"] != body.revision:
        latest = _module_view(db, module_id, job_id)
        db.rollback()
        raise HTTPException(status_code=409, detail={"code": "REVISION_CONFLICT", "message": "module was changed", "current": latest})
    want = "exclude" if body.action == "exclude" else "include"
    if cur["bucket"] != want:  # 실제 bucket 변경에만 revision +1 — 같은 상태는 200 변경 없음(멱등 기록 대상)
        db.execute(text("UPDATE aplus_module SET bucket = :b, revision = revision + 1 WHERE id = :m"), {"b": want, "m": module_id})
    resp = _module_view(db, module_id, job_id)
    if idempotency_key is not None:
        idem.record(db, seller_id=seller_id, job_id=job_id, operation=_OP_MODULE_PATCH, key=idempotency_key, sha=sha,
                    status_code=200, response=resp)
    db.commit()
    return resp
