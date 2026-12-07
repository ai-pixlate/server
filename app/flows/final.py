"""N5 확정 → N6 최종 렌더 → 저장. (5.27·D9-3)

- 확정(CFM-04): 필수 확인 경고(포함 섹션의 translation_failed) 집합과, acknowledgedWarnings 중 그 범위에 드는 것이 같아야 한다.
  그 밖의 신호(width_overflow 등)·제외 섹션 블록의 확인은 무시한다(표시만). 빈 번역을 완료로 바꾸지 않는다.
  확정하면 하류 실행을 닫고(진행 중 재렌더 취소) 최종 렌더 실행(run_kind=final_render)과 job 단위 시도를 만든다.
- 최종 렌더는 미리보기를 재사용하지 않고 현재 번역문·배치·스타일·배경으로 다시 그린다. 원본(소스 이미지)별로 포함 섹션을
  세로로 쌓아 deliverable 1건, deliverable_section 에 위치(stack_offset)·순서(order_no)를 남긴다(contract 3.3).
  모든 섹션이 제외된 원본은 산출물에서 뺀다.
- 저장(FIN-06)은 현재 최종 렌더 시도가 성공했을 때만(D9-3). 실패면 409 와 재시도(JOB-06·FIN-01).
"""
from __future__ import annotations

import io
import json
import logging
from typing import Any

from PIL import Image
from sqlalchemy import text
from sqlalchemy.orm import Session

from app import artifacts, boundary, execution, html_render, typeset
from app import db as app_db
from app.execution import AdoptContext, AdoptionRejected, AdoptOutcome, ArtifactSpec, Envelope
from app.flows import common
from app.flows.common import json_value, report, set_job_state, submit
from app.manifest import fingerprint, sha256_text, stable_hash

log = logging.getLogger(__name__)
FINAL_MAX_RETRY = 2  # 개발 기본값
# 빈 필수 A+ 텍스트 슬롯 확정 거절(PM 11-27 A-1) — 409 INVALID_STATE + details(합의(FE 12-04) — README ③ A7 · openapi 「409 구분」).
APLUS_REQUIRED_SLOTS_EMPTY = "aplus_required_slots_empty"  # 합의(FE 12-04)


def _aplus_required_slots_empty_details(text_slot_ids: list[int]) -> dict[str, Any]:
    """빈 필수 슬롯 확정 거절의 details — 합의(FE 12-04): reason + textSlotIds(int64 정수 목록 · 오름차순 · 중복 없음)."""
    return {"reason": APLUS_REQUIRED_SLOTS_EMPTY, "textSlotIds": text_slot_ids}


class ConfirmRejected(Exception):
    def __init__(self, status: int, code: str, message: str, details: dict | None = None):
        super().__init__(message)
        self.status, self.code, self.message, self.details = status, code, message, details or {}


# ---------------------------------------------------------------------------------------------------------
# 경고(signals) — 현재 입력에 유효한 원천에서 파생(5.15). 이름 치환만으로 정할 수 없는 코드는 만들지 않는다
# ---------------------------------------------------------------------------------------------------------
def block_signals(db: Session, job_id: int) -> dict[int, list[dict[str, Any]]]:
    """블록별 신호: translation_failed(현재 ⑧ 시도의 실패 대상, taskId·retryable 동봉), width_overflow(최신 렌더 초과)."""
    from app.flows.status import retryable

    out: dict[int, list[dict[str, Any]]] = {}
    run = execution.latest_run(db, job_id, "downstream")
    if run is None:
        return out
    rows = db.execute(
        text(
            "SELECT a.*, h.verify_result FROM job_async_task a LEFT JOIN task_handoff h ON h.task_id = a.id AND h.state = 'adopted' "
            "WHERE a.parent_task_id = :r AND a.stage = 'translate' AND a.is_current"
        ),
        {"r": run["id"]},
    ).mappings().all()
    for a in rows:
        if a["status"] != "failed":
            continue
        vr = json_value(a["verify_result"]) or {}
        failed = vr.get("failed")
        if failed is None:  # 구조 실패·호출 실패 — 대상 전체가 번역되지 않았다
            failed = [t["block_id"] for t in json_value(a["input_manifest"])["targets"]]
        current = {r[0] for r in db.execute(
            text("SELECT id FROM text_block WHERE id = ANY(:ids) AND trans_1 IS NULL AND block_status = 'machine'"), {"ids": failed}
        ).all()}
        for b in current:
            out.setdefault(b, []).append({"code": "translation_failed", "reason": a["error_code"], "basisArticle": None,
                                          "evidenceUrl": None, "taskId": a["id"], "retryable": retryable(dict(a), dict(run))})
    for r in db.execute(
        text(
            "SELECT tb.id FROM text_block tb JOIN section s ON s.id = tb.section_id JOIN job j ON j.id = s.job_id "
            "WHERE s.job_id = :j AND tb.overflow AND " + common.VISIBLE
        ),
        {"j": job_id},
    ).all():
        out.setdefault(r[0], []).append({"code": "width_overflow", "reason": None, "basisArticle": None, "evidenceUrl": None,
                                         "taskId": None, "retryable": None})
    return out


# 확정 전에 반드시 확인받는 경고 코드(D9-3 빈 번역). 그 밖의 신호(width_overflow 등)는 화면에 표시하되 확정을 막지 않는다
REQUIRED_ACK_CODES = frozenset({"translation_failed"})


def _include_block_ids(db: Session, job_id: int) -> set[int]:
    return {r[0] for r in db.execute(
        text("SELECT tb.id FROM text_block tb JOIN section s ON s.id = tb.section_id JOIN job j ON j.id = s.job_id "
             "WHERE s.job_id = :j AND s.bucket = 'include' AND " + common.VISIBLE), {"j": job_id}).all()}


def unresolved_warnings(db: Session, job_id: int) -> list[dict[str, Any]]:
    """확정 전에 확인받아야 하는 블록 경고: 포함 섹션 블록의 필수 확인 코드(REQUIRED_ACK_CODES)."""
    sig = block_signals(db, job_id)
    inc = _include_block_ids(db, job_id)
    return sorted(({"blockId": b, "code": s["code"]} for b, ss in sig.items() if b in inc for s in ss
                   if s["code"] in REQUIRED_ACK_CODES), key=lambda x: (x["blockId"], x["code"]))


def required_acks(db: Session, job_id: int, acknowledged: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """받은 확인 목록에서 대조 대상만 남긴다: 필수 확인 코드이면서 포함 섹션 블록인 것(중복 제거).
    FE 는 화면 신호 전부를 보내도 된다 — 그 밖의 코드·제외 섹션 블록은 무시한다(계약 ConfirmRequest)."""
    inc = _include_block_ids(db, job_id)
    keep = {(int(a["blockId"]), a["code"]) for a in acknowledged if a["code"] in REQUIRED_ACK_CODES and int(a["blockId"]) in inc}
    return [{"blockId": b, "code": c} for b, c in sorted(keep)]


def outdated_acks(db: Session, job_id: int, acknowledged: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """확인 기준 taskId 가 지금 그 경고를 만든 현재 시도와 다른 확인 항목(계약 ConfirmRequest 「확인 기준 taskId」).
    - 대조 대상은 required_acks 와 같다(필수 확인 코드·포함 섹션 블록). 그 밖의 항목의 taskId 는 보지 않는다.
    - taskId 를 생략한 항목은 지금처럼 {blockId, code}로만 판정한다 — 여기서 보지 않는다(명시적 null 은 요청 검증에서 422).
    - 기준은 경고 신호의 taskId(translation_failed = 그 블록을 실패시킨 현재 번역 시도)다. 블록 revision 은 보지 않는다 —
      배치만 저장해 revision 이 올라도 같은 실패 시도에 대한 확인은 유효하다.
    - 같은 블록·코드를 여러 번 보냈으면 하나라도 다르면 outdated(낡은 화면의 확인을 성공으로 쓰지 않는다).
    호출 전에 확인 집합(unresolved_warnings == required_acks)이 같은지 먼저 본다."""
    inc = _include_block_ids(db, job_id)
    current = {(b, s["code"]): s["taskId"] for b, ss in block_signals(db, job_id).items() if b in inc for s in ss
               if s["code"] in REQUIRED_ACK_CODES}
    stale = set()
    for a in acknowledged:
        key = (int(a["blockId"]), a["code"])
        if a.get("taskId") is None or a["code"] not in REQUIRED_ACK_CODES or key[0] not in inc:
            continue
        if key not in current or current[key] != a["taskId"]:
            stale.add(key)
    return [{"blockId": b, "code": c} for b, c in sorted(stale)]


class ChecksNotSettled(ConfirmRejected):
    """409 check_not_settled. 이 요청이 등록한 검사는 이미 커밋됐다(확정만 거절)."""


def _aplus_unsettled_slots(db: Session, job_id: int) -> dict[int, list[tuple[int, str]]]:
    """A+ 포함 모듈 칸 중 슬롯 규칙 검사 상태가 settled · failed 가 아닌 칸 {모듈 id: [(칸 id, 상태)]}(README 7.9 ③ S · Q-S-1 FE 회신
    c1e1382 · 사용자 12-05). 조회와 같은 판정 함수(`aplus_slot_check.job_slot_states`)를 쓴다 — 칸 문구 · 출처 · 고정 공급이 지금 값인
    결과만 settled 이므로, 검사가 끝난 뒤 문구가 바뀐 칸은 옛 결과로 통과하지 않는다(문구 저장도 같은 작업 잠금 아래에서 바뀐다).
    제외 모듈 칸은 보지 않는다(원본의 제외 섹션 · FE 「판정 중」이 포함 모듈만 세는 것과 같음). 규칙 검사 비활성 실행이면 빈 값."""
    from app.flows import aplus_slot_check, text_check

    mods = list(db.execute(text("SELECT m.id FROM aplus_module m JOIN aplus_result r ON r.id = m.result_id "
                                "WHERE r.job_id = :j AND m.bucket = 'include' ORDER BY m.id"), {"j": job_id}).scalars())
    states = aplus_slot_check.job_slot_states(db, job_id, mods) if mods else None
    if not states:
        return {}
    mod_of = {r[0]: r[1] for r in db.execute(text("SELECT id, module_id FROM aplus_text_slot WHERE module_id = ANY(:m)"), {"m": mods}).all()}
    out: dict[int, list[tuple[int, str]]] = {}
    for sid, v in sorted(states.items()):
        if v["state"] not in text_check.PASSING:
            out.setdefault(mod_of[sid], []).append((sid, v["state"]))
    return out


def _require_checks_settled(db: Session, job_id: int) -> None:
    """OpenAPI confirmReview 「규칙 검사 연결」 확정 조건. 포함 섹션 검사 대상 블록과 A+ 포함 모듈 칸이 모두 settled · failed 면 통과.
    그 밖이면 missing · outdated 블록의 섹션 · 칸의 모듈에 검사를 등록(보조 복구 경로)해 커밋하고 409 로 거절한다.
    조회와 같은 판정 함수(text_check.job_block_states · aplus_slot_check.job_slot_states)를 쓴다. 검사 오류(공급 · 입력 · 데이터 오류 ·
    보고/요청 무결성 포함)는 failed 로 통과한다(PM 11-10) — 확인 집합 · taskId 등 다른 확정 조건은 아래에서 그대로 본다.
    A+ 칸(Q-S-1 — FE c1e1382 회신 · 사용자 12-05): 같은 409 `check_not_settled` 를 쓰고 새 오류 필드 · 상태를 만들지 않는다.
    `details.blocks` · `registeredBlockIds` 는 원본 블록 id 자리라 칸 id 를 넣지 않는다 — 칸만 걸리면 두 값은 빈 배열이고, FE 는 A+ 결과를
    다시 조회해 칸 `check.state` 로 본다. 측정 결과 없음 · 측정 실패는 이 조건과 무관하다(P9 · B2 — 측정 상태를 읽지 않는다)."""
    from app.flows import aplus_slot_check, text_check

    states = text_check.job_block_states(db, job_id) or {}
    blocked = sorted((b, v["state"]) for b, v in states.items() if v["state"] not in text_check.PASSING)
    slots = _aplus_unsettled_slots(db, job_id)
    if not blocked and not slots:
        return
    need = {b for b, st in blocked if st in (text_check.MISSING, text_check.OUTDATED)}
    sec_of = {r[0]: r[1] for r in db.execute(text("SELECT id, section_id FROM text_block WHERE id = ANY(:ids)"),
                                               {"ids": sorted(need)}).all()} if need else {}
    ids, registered = [], []
    for sid in sorted(set(sec_of.values())):
        aid = text_check.ensure_for_job(db, job_id, sid, origin="confirm")
        if aid:
            ids.append(aid)
            targets = {t["block_id"] for t in json_value(db.execute(
                text("SELECT input_manifest FROM job_async_task WHERE id = :t"), {"t": aid}).scalar())["targets"]}
            registered += sorted(b for b, s_ in sec_of.items() if s_ == sid and b in targets)
    for mid in sorted(m for m, ss in slots.items() if any(st in (text_check.MISSING, text_check.OUTDATED) for _, st in ss)):
        # 칸의 보조 등록 — 문구 저장 뒤 재검사와 같은 대상 규칙(그 모듈에서 현재 입력의 끝난 결과가 없는 칸만 · 진행 중 시도와 같으면 그대로)
        aid = aplus_slot_check.register(db, job_id, mid, trigger=aplus_slot_check.EDIT)
        if aid:
            ids.append(aid)
    if not ids:
        # 보조 등록이 실행할 시도를 하나도 만들지 않았다(예: 요청 객체 저장 실패를 그 입력의 실패로 기록) — 같은 잠금 · 트랜잭션에서 다시
        # 판정해 모두 settled · failed 면 확정을 이어 간다(PM 11-10 — 검사 오류로 확정을 막지 않는다). 커밋은 확정 끝에서 한 번
        again = text_check.job_block_states(db, job_id) or {}
        if all(v["state"] in text_check.PASSING for v in again.values()) and not _aplus_unsettled_slots(db, job_id):
            return
    db.commit()
    execution.dispatch(ids)
    raise ChecksNotSettled(409, "INVALID_STATE", "검사가 끝나지 않은 블록이 있다", {
        "reason": "check_not_settled", "blocks": [{"blockId": b, "state": st} for b, st in blocked],
        "registeredBlockIds": sorted(registered)})


# ---------------------------------------------------------------------------------------------------------
# 확정
# ---------------------------------------------------------------------------------------------------------
def confirm(db: Session, job_id: int, seller_id: int, acknowledged: list[dict[str, Any]]) -> dict[str, Any]:
    if not db.execute(text("SELECT 1 FROM job WHERE id = :j AND seller_id = :s AND content_removed_reason IS NULL"), {"j": job_id, "s": seller_id}).first():
        raise ConfirmRejected(404, "JOB_NOT_FOUND", "job not found")
    job = execution.lock_job(db, job_id)
    if job["current_step"] != "N5" or job["status"] != "review":
        raise ConfirmRejected(409, "INVALID_STATE", f"확정은 N5 에서만({job['current_step']}/{job['status']})")
    if not common.visible_sections(db, job_id, include_only=True):
        raise ConfirmRejected(409, "ALL_SECTIONS_EXCLUDED", "all sections are excluded")
    if db.execute(text(  # A+ 결과 판의 포함 모듈 0개 — 같은 코드 재사용(README 7.9 ① 「모듈 제외」 · A+ 화면엔 섹션 제외가 없다 PM P2)
            "SELECT EXISTS (SELECT 1 FROM aplus_result WHERE job_id = :j) AND NOT EXISTS (SELECT 1 FROM aplus_module m "
            "JOIN aplus_result r ON r.id = m.result_id WHERE r.job_id = :j AND m.bucket = 'include')"), {"j": job_id}).scalar():
        raise ConfirmRejected(409, "ALL_SECTIONS_EXCLUDED", "all A+ modules are excluded")
    from app.flows.aplus_result import RequiredSlotBasisMissing, empty_required_text_slots, missing_required_text_rows

    try:
        empty = empty_required_text_slots(db, job_id)  # 결과 판 없는 원본 작업은 [](판 고정도 읽지 않음)
        missing_rows = [] if empty else missing_required_text_rows(db, job_id)  # A7 이 먼저 — 행 있는 빈 칸의 응답은 그대로
    except RequiredSlotBasisMissing as e:
        # 사용자 12-04: A+ 필수 칸 판정 근거(작업 판 고정)를 확인할 수 없으면 통과가 아니라 거절. 새 reason 없이 기존 계약
        # 「reason 없는 INVALID_STATE = FE 일반 상태 오류」(openapi 409 구분)로 낸다
        log.warning("A+ 필수 칸 판정 근거 없음 — 확정 거절(job %s): %s", job_id, e)
        raise ConfirmRejected(409, "INVALID_STATE", "A+ 필수 칸 판정 근거(작업 판 고정)를 확인할 수 없다") from e
    if empty:  # 비운 채 저장은 허용 · 그 상태의 확정은 거절(PM 11-27 A-1) — details 합의(FE 12-04 · ③ A7)
        raise ConfirmRejected(409, "INVALID_STATE", "필수 A+ 텍스트 슬롯이 비어 있다", _aplus_required_slots_empty_details(empty))
    if missing_rows:
        # 사용자 12-07(FE 요청 · PM 11-27 4-1 「채우거나 제외」): 포함 모듈의 필수 글 칸에 슬롯 행 자체가 없으면 채울 칸이 없어 N6 이 같은 규격 오류로
        # 실패한다 — 확정을 막고 셀러가 그 모듈을 제외하게 한다. 새 reason · 필드 없이 reason 없는 INVALID_STATE(FE 는 재조회 후 C안 안내).
        # 가리킬 슬롯 id 가 없으므로 details 를 두지 않는다(A7 textSlotIds 에 모듈 id 를 넣지 않음)
        log.warning("A+ 필수 글 칸 슬롯 행 없음 — 확정 거절(job %s · 포함 모듈 %s)", job_id, missing_rows)
        raise ConfirmRejected(409, "INVALID_STATE", "A+ 포함 모듈에 필수 글 칸 슬롯이 없다 — 그 모듈을 제외해야 한다")
    run = execution.active_run(db, job_id, "downstream")
    if run is not None:
        busy = db.execute(
            text("SELECT count(*) FROM job_async_task WHERE parent_task_id = :r AND is_current AND status IN ('pending', 'running') "
                 "AND stage NOT IN ('preview', 'text_check', 'translation_review', 'aplus_render', 'aplus_slot_check')"), {"r": run["id"]}
            # LLM 판정 중이어도 확정(FE 12-03) · A+ 측정 중이어도 확정 — ③ P9 새 409 없음(12-03). A+ 슬롯 규칙 검사(README 7.9 ③ S)는
            # 원본 규칙 검사(text_check)와 같이 이 목록에서 빼고 아래 `_require_checks_settled` 가 칸 상태로 본다(Q-S-1 — FE c1e1382 회신 ·
            # 사용자 12-05): 포함 모듈 칸이 검사 중(in_progress) · 결과 없음(missing) · 이전 입력 결과(outdated)면 409 check_not_settled.
            # 검사 최종 실패는 원본과 같이 막지 않는다(PM 11-10 · ③ P4). N5 진입은 검사를 기다리지 않는다(원본과 같음)
        ).scalar()
        if busy:
            raise ConfirmRejected(409, "INVALID_STATE", "진행 중인 번역 재시도가 있다")
    _require_checks_settled(db, job_id)  # 규칙 검사 연결 — 검사 중 · 미종료면 거절, missing · outdated 는 등록을 커밋하고 거절
    want = unresolved_warnings(db, job_id)
    got = required_acks(db, job_id, acknowledged)
    if want != got:  # 필수 경고가 빠졌거나, 이미 해소된 필수 경고를 확인한 경우(낡은 화면) — 거절
        raise ConfirmRejected(409, "INVALID_STATE", "확인한 경고가 현재 미해결 경고와 다르다",
                              {"reason": "acknowledgement_mismatch", "warnings": want})
    if outdated_acks(db, job_id, acknowledged):  # 집합은 같지만 확인 기준(taskId)이 지금 실패 시도와 다르다 — 재조회 후 다시 확인
        raise ConfirmRejected(409, "INVALID_STATE", "확인 기준이 현재 실패 시도와 다르다",
                              {"reason": "acknowledgement_outdated", "warnings": want})
    if run is not None:
        # 하류 실행 종료: 진행 중 재렌더는 취소, 실행은 done(N5 결과 확정)
        db.execute(
            text("UPDATE job_async_task SET status = 'cancelled', finished_at = now(), lease_epoch = lease_epoch + 1, "
                 "lease_token_hash = NULL, lease_expires_at = NULL WHERE parent_task_id = :r AND status IN ('pending', 'running')"),
            {"r": run["id"]},
        )
        execution.finish_run(db, run["id"], "done")
    attempt_id = start_confirmed_render(db, job_id)
    # 최종 렌더 중 = processing · N6 · rendering(PRD 05 · README 7.8 ③). 렌더가 끝나면 저장 대기(review · awaiting_save)
    set_job_state(db, job_id, status="processing", step="N6", ufs="rendering")
    db.commit()
    execution.dispatch([attempt_id])
    return {"jobId": job_id, "status": "processing", "currentStep": "N6", "renderTaskId": attempt_id}


def _render_settled(db: Session, job_id: int, *, ok: bool) -> None:
    """최종 렌더가 끝났을 때 작업 상태(호출자가 같은 트랜잭션). 최종 렌더 중(processing · N6)일 때만 바꾼다 —
    저장한 작업(done)의 재렌더는 상태를 바꾸지 않는다. 성공 → 저장 대기, 자동 재시도 없이 실패 → 오류(N6)."""
    job = db.execute(text("SELECT status, current_step FROM job WHERE id = :j FOR UPDATE"), {"j": job_id}).mappings().one()
    if job["status"] != "processing" or job["current_step"] != "N6":
        return
    if ok:
        set_job_state(db, job_id, status="review", step="N6", ufs="awaiting_save")
    else:
        set_job_state(db, job_id, status="failed", step="N6", ufs="failed")


# ---------------------------------------------------------------------------------------------------------
# 최종 렌더
# ---------------------------------------------------------------------------------------------------------
def _final_inputs(db: Session, job_id: int) -> dict[str, Any]:
    from app.flows.downstream import _render_inputs

    if is_aplus_job(db, job_id):  # A+ 작업 — 포함 모듈 단위(아래 「A+ 최종 렌더」). 원본 작업은 아래 그대로
        return _aplus_final_inputs(db, job_id)
    run = execution.latest_run(db, job_id, "downstream")
    secs = common.visible_sections(db, job_id, include_only=True)
    sections = []
    for s in secs:
        m = _render_inputs(db, run["id"], s["id"]) if run else None
        if m is None:
            raise AdoptionRejected("하류 실행 없음", code="INPUT_MISSING")
        sections.append({"section_id": s["id"], "source_image_id": s["source_image_id"], "section_order": s["section_order"],
                         "height": s["height"], "background": m["background"], "blocks": m["blocks"], "style_stage": m["style_stage"]})
    # 미리보기와 같은 로더·같은 지문(6.6 ⑥) — 최종 렌더가 다른 설정을 읽을 수 없게 한다
    return {"stage": "final_render", "job_id": job_id, "sections": sections, "renderer": typeset.RENDERER_VERSION,
            "bundle": html_render.BUNDLE_ID,
            "style_defaults": typeset.style_inputs()}


def start_final_render(db: Session, job_id: int) -> int:
    """최종 렌더 실행·시도 생성(호출자가 job 잠금·커밋·dispatch). 진행 중이면 그 시도를 돌려준다.
    최신 실행이 failed 로 닫혔으면(누적 한도 소진) 새 실행을 만들지 않는다 — 새 실행으로 한도를 우회하지 못하게."""
    active = execution.active_run(db, job_id, "final_render")
    if active is not None:
        cur = db.execute(text("SELECT * FROM job_async_task WHERE parent_task_id = :r AND is_current"), {"r": active["id"]}).mappings().one()
        if cur["status"] == "failed":
            return execution.create_retry(db, cur["id"], "user")
        return cur["id"]
    last = execution.latest_run(db, job_id, "final_render")
    if last is not None and last["status"] == "failed":
        raise execution.RetryNotAllowed("최종 렌더 실행이 누적 재시도 한도 소진으로 종료됐다")
    return _create_final_run(db, job_id, _final_inputs(db, job_id))


def start_confirmed_render(db: Session, job_id: int) -> int:
    """확정(CFM-04)의 최종 렌더: 언제나 새 최종 렌더 실행과 그 첫 시도를 만든다(호출자가 job 잠금 · 커밋 · dispatch).
    확정은 N5 에서만 받고, N5 작업에는 열린 최종 렌더 실행이 없다 — 첫 확정 전이거나, N6 실패 → N5 복귀
    (app.flows.review_return)가 열린 실행을 같은 잠금 아래 닫았다(cancel_run).
    PM 11-27 N-1: 복귀 뒤 재확정은 새 실행 기준으로 최종 렌더 재시도 횟수를 처음부터 센다. 그래서 옛 실행의 상태(누적 한도 소진으로
    failed · 복귀로 cancelled)는 재확정을 막지 않는다(start_final_render 의 「최신 실행 failed → RetryNotAllowed」는 FIN-01 에만 남는다).
    옛 실행의 시도 · 권한 · 횟수는 되살리거나 0 으로 되돌리지 않는다 — 새 실행 · 새 시도다."""
    if execution.active_run(db, job_id, "final_render") is not None:  # 방어 — N5 에 열린 최종 렌더 실행이 남아 있으면 확정하지 않는다
        raise ConfirmRejected(409, "INVALID_STATE", "진행 중인 최종 렌더 실행이 있다")
    return _create_final_run(db, job_id, _final_inputs(db, job_id))


def _create_final_run(db: Session, job_id: int, m: dict[str, Any]) -> int:
    if m.get("kind") == APLUS_FINAL_KIND:
        run_id = execution.create_run(db, job_id, "final_render", {"job_id": job_id, "module_ids": [x["module_id"] for x in m["modules"]]})
        run = execution.lock_task(db, run_id)
        return execution.create_attempt(db, run=run, stage="final_render", unit_id=job_id, manifest=m,
                                        target_count=len(m["modules"]), max_retry=FINAL_MAX_RETRY)
    run_id = execution.create_run(db, job_id, "final_render", {"job_id": job_id, "section_ids": [s["section_id"] for s in m["sections"]]})
    run = execution.lock_task(db, run_id)
    return execution.create_attempt(db, run=run, stage="final_render", unit_id=job_id, manifest=m,
                                    target_count=len(m["sections"]), max_retry=FINAL_MAX_RETRY)


SECTION_FP_VERSION = 1  # 섹션 렌더 지문 규칙판 — 지문에 넣는 값이 바뀌면 올린다(옛 지문의 결과는 다시 쓰지 않게 된다)
# 원본별 합성 규칙판(세로 쌓기 · 왼쪽 정렬 · 흰 바탕 · 폭 = 섹션 PNG 폭 최댓값 · offset = 앞선 섹션 PNG 높이 합) — 바꾸면 올린다.
# 최종 경계 판정 대상 키(contract 6.6 430)에 들어간다
COMPOSE_VERSION = 1


def _preview_fp(m: dict[str, Any], s: dict[str, Any]) -> str:
    """N6 섹션 고정 입력으로 다시 계산한 미리보기 방식 지문 — /preview `sections[].inputFingerprint` 와 같은 계산
    (`downstream._render_inputs` 와 같은 키 → `fingerprint`). N6 경계 실패 기록의 입력 식별(계약안 3.6)."""
    return fingerprint({"stage": "preview", "section_id": s["section_id"], "background": s["background"], "blocks": s["blocks"],
                        "style_stage": s["style_stage"], "renderer": m.get("renderer"), "bundle": m.get("bundle"),
                        "style_defaults": m.get("style_defaults")})


def _target_key(m: dict[str, Any], src: str, st: dict[str, Any], fps: dict[str, str]) -> str:
    """원본 하나의 최종 경계 판정 대상 키(contract 6.6 430) — 포함 순서 · 섹션 렌더 입력 지문 · 최종 offset · 크기 ·
    렌더러 · FE 번들 · 합성 규칙판 · 경계 판정 규칙판. 성공 인계에 싣고 채택 때 다시 계산해 대조한다."""
    return stable_hash({"source": int(src), "sections": list(st["sections"]),
                        "section_fps": [fps.get(str(sid)) for sid in st["sections"]],
                        "offsets": list(st["offsets"]), "width": st["width"], "height": st["height"],
                        "renderer": m.get("renderer"), "bundle": m.get("bundle"),
                        "compose": COMPOSE_VERSION, "boundary_rule": boundary.RULE_VERSION})


def _boundary_failure(m: dict[str, Any], s: dict[str, Any], kind: str, block_ids: list[int],
                      record: dict[str, Any]) -> dict[str, Any]:
    """N6 경계 실패 기록 하나(내부 · 실패 인계 payload) — 실패 당시 섹션 · 문제 블록 · 입력 식별(계약안 3.6).
    현재 입력의 미리보기 판정과 다른 값이다(N5 최신 판정으로 옮겨 적지 않는다). 공개는 후속(PM 12-02)."""
    return {"section_id": s["section_id"], "kind": kind, "input_fingerprint": _preview_fp(m, s), "rule": boundary.RULE_VERSION,
            "block_ids": block_ids, "blocks": boundary.clip_detail(record, block_ids)}


def _section_fp(m: dict[str, Any], s: dict[str, Any], rows: dict[int, dict[str, Any]]) -> str:
    """섹션 하나의 렌더 결과를 정하는 입력 전체의 지문 — 같으면 같은 그림이다(재사용 조건).
    섹션 고정 입력(배경 키 · sha256 · 블록 revision · 번역문 · 스타일 해시 · 적용 상자 · 셀러 배율 · 스타일 단계) + 원문 해시
    (빈 원문 조판 규칙이 원문을 본다) + 스타일 기본값 자료(설정 · 글꼴 SHA · 규칙 버전) + 고정 렌더러(rendererId) + FE 번들(bundleId)."""
    return stable_hash({
        "v": SECTION_FP_VERSION,
        "section": {k: s.get(k) for k in ("section_id", "background", "blocks", "style_stage")},
        "sources": {str(b["block_id"]): sha256_text((rows.get(b["block_id"]) or {}).get("source_ko") or "") for b in s["blocks"]},
        "style_defaults": m.get("style_defaults"), "renderer": m.get("renderer"), "bundle": m.get("bundle"),
    })


def _reusable(job_id: int, sid: int, fp: str) -> tuple[bytes, dict[str, Any]] | None:
    """이 작업 · 이 섹션 · 같은 지문으로 이미 채택된 최종 렌더 섹션 결과(성공 또는 일부 실패 시도가 보존한 것) — 바이트 · 렌더 기록.
    채택된 인계 · 산출물만 본다(늦은 결과 · 시간 초과 · 취소 · 대체된 시도의 인계는 거절이라 산출물이 unadopted). 저장소 바이트의
    sha256 이 채택 기록과 다르면 쓰지 않는다(다시 그린다)."""
    from app.storage import ObjectMissing, get_store

    db = app_db.SessionLocal()
    try:
        r = db.execute(text(
            "SELECT a.verified_key, a.source_ref, a.sha256, h.payload FROM task_artifact a JOIN task_handoff h ON h.id = a.handoff_id "
            "JOIN job_async_task t ON t.id = h.task_id WHERE a.job_id = :j AND a.kind = 'render_image' AND a.part_key = :pk "
            "AND a.state = 'adopted' AND h.state = 'adopted' AND t.stage = 'final_render' AND t.job_id = :j "
            "AND h.payload -> 'section_fps' ->> :sid = :fp ORDER BY a.id DESC LIMIT 1"),
            {"j": job_id, "pk": f"sec_{sid}", "sid": str(sid), "fp": fp}).mappings().first()
    finally:
        db.close()
    if r is None:
        return None
    meta = ((json_value(r["payload"]) or {}).get("renders") or {}).get(str(sid))
    if not meta:
        return None
    # 경계 검증된 섹션만 다시 쓴다(contract 6.6 429) — 지금 규칙판의 판정 기록이 있고 섹션 잘림이 없어야 한다.
    # 판정 기록이 없는 옛 결과 · 다른 규칙판 · 잘린 섹션은 다시 그린다(검사를 건너뛰는 재사용 경로를 두지 않는다)
    rec = meta.get("boundary")
    if not boundary.is_current(rec) or boundary.clip_block_ids(rec):
        return None
    try:
        data = get_store().get(artifacts.adopted_key(dict(r)))
    except ObjectMissing:
        return None
    from app.manifest import sha256_bytes

    if sha256_bytes(data) != r["sha256"]:
        log.warning("최종 렌더 섹션 재사용 안 함 — 저장 바이트 sha256 불일치 job=%s section=%s", job_id, sid)
        return None
    return data, meta


class _Stop(Exception):
    """시도 전체를 멈추는 실패(입력 변경 · 설정 · 렌더 환경 · 예상 밖 오류) — 그때까지 그린 섹션은 보존한다."""

    def __init__(self, code: str, message: str, retryable: bool):
        super().__init__(message)
        self.code, self.message, self.retryable = code, message, retryable


def execute_final_render(attempt_id: int) -> dict[str, Any]:
    """최종 렌더 시도. 섹션마다 (1) 같은 지문의 채택 결과가 있으면 다시 쓰고 (2) 없으면 그린다.
    - 섹션 단위 실패(그 섹션 입력으로 그릴 수 없는 스타일 · 렌더 환경은 정상인데 그 섹션 렌더가 실패)는 기록하고 다음 섹션을 계속한다.
    - 시도 전체 실패(입력이 확정 당시와 다름 · 렌더러 불일치 · 스타일 기본값 자료 · 렌더 환경 자체 · 예상 밖 오류)는 그 자리에서 멈춘다.
    - 실패가 하나라도 있으면 시도는 실패다(완료 · 저장 대기로 가지 않는다). 그때까지 성공한 섹션은 실패 인계의 산출물로 실어 보존하고
      (채택된 인계의 산출물 = 다음 시도 · 재확정의 재사용 후보), 산출물(deliverable)은 만들거나 지우지 않는다.
    - 모든 섹션이 준비되면 기존과 같이 원본별로 조립해 성공 인계를 낸다(재사용 섹션도 같은 산출물로 다시 싣는다)."""
    from app.flows.downstream import _block_rows, _render_section, check_render_env

    lease = execution.acquire(attempt_id, execution.worker_identity())
    if lease is None:
        return {"attemptId": attempt_id, "ran": False}
    m = lease.manifest
    if m.get("kind") == APLUS_FINAL_KIND:
        return _execute_aplus_final(attempt_id, lease, m)
    files: dict[tuple[str, str], bytes] = {}
    renders: dict[str, Any] = {}
    fps: dict[str, str] = {}
    failed: list[dict[str, Any]] = []
    bfails: list[dict[str, Any]] = []  # 경계 실패 기록(계약안 3.6) — 실패 인계에만 싣는다

    def section_failed(s, code, message, retryable):
        failed.append({"section_id": s["section_id"], "code": code, "message": message[:500], "retryable": retryable})

    try:
        db = app_db.SessionLocal()
        try:
            rows = {}
            for s in m["sections"]:
                rows.update({r["id"]: r for r in _block_rows(db, s["section_id"])})
        finally:
            db.close()
        # 고정 입력의 renderer · bundle 을 그대로 넘긴다(키가 없던 옛 고정 입력은 없는 채로 → 불일치, common.renderer_mismatch)
        pinned = {k: m[k] for k in ("renderer", "bundle") if k in m}
        # 재사용 · 새로 그리기 모두 지금 렌더 환경(렌더러 · FE 번들 · 스타일 기본값 자료)이 고정 입력과 같아야 한다.
        # 섹션 지문은 고정 입력 안의 값이라, 옛 설정으로 등록된 시도를 새 배포 뒤 실행하면 지문만으로는 막지 못한다
        # (모두 재사용되면 옛 설정 결과로 성공) — 섹션을 보기 전에 한 번 대조한다. 다르면 시도 전체 멈춤(그린 섹션 없음).
        check_render_env({"style_defaults": m["style_defaults"], **pinned})
        for s in m["sections"]:
            sid = s["section_id"]
            texts, styles, sources = {}, {}, {}
            for b in s["blocks"]:
                r = rows.get(b["block_id"])
                if (r is None or r["revision"] != b["revision"] or r["trans_1"] is None or sha256_text(r["trans_1"]) != b["trans_sha256"]
                        or stable_hash(json_value(r["style"])) != b["style_sha256"]):
                    raise _Stop("INPUT_CHANGED", "최종 렌더 입력이 확정 당시와 다르다", False)
                texts[b["block_id"]], styles[b["block_id"]], sources[b["block_id"]] = (
                    r["trans_1"], json_value(r["style"]), r["source_ko"])
            fp = _section_fp(m, s, rows)
            hit = _reusable(m["job_id"], sid, fp)
            if hit is not None:
                files[("render_image", f"sec_{sid}")], renders[str(sid)] = hit
                fps[str(sid)] = fp
                continue
            try:
                res = _render_section({**s, "style_defaults": m["style_defaults"], **pinned}, texts, styles, sources)
            except typeset.StyleInputInvalid as e:  # 이 섹션 입력으로 그릴 수 없다 — 다른 섹션은 계속
                section_failed(s, e.code, str(e), False)
                continue
            except html_render.RenderUnavailable as e:
                # 렌더 환경 자체(브라우저 · FE · 토큰 · 버전)가 안 되면 멈추고, 환경은 정상이면 이 섹션만 실패로 본다
                reason = html_render.ensure_ready()
                if reason is not None:
                    raise _Stop("RENDER_UNEXPECTED", f"RenderUnavailable: {e} — 렌더 환경: {reason}", False) from e
                section_failed(s, "RENDER_UNEXPECTED", f"RenderUnavailable: {e}", False)
                continue
            rec = res.boundary or {}
            clip = boundary.clip_block_ids(rec)
            if clip and boundary.enforced():
                # 글자가 섹션 촬영 영역 밖으로 잘렸다 — 이 섹션은 실패(같은 입력으로 다시 그려도 같다 → 재시도 불가). 잘린 그림은
                # 보존하지 않는다(contract 6.6 429). 다른 섹션은 계속 그려 문제 섹션을 한 번에 모두 찾고 정상 섹션은 보존한다
                section_failed(s, boundary.ERROR_CODE, f"섹션 경계 밖으로 글자 잘림 — 블록 {clip}", False)
                bfails.append(_boundary_failure(m, s, "section_clip", clip, rec))
                continue
            files[("render_image", f"sec_{sid}")] = res.png
            fps[str(sid)] = fp
            renders[str(sid)] = {"width": res.width, "height": res.height,
                                 "overflow": {str(k): v.overflow for k, v in res.blocks.items()},
                                 "ink_visible": {str(k): v.ink_visible for k, v in res.blocks.items()},
                                 "applied": {str(k): {"values": v.applied, "source": v.source} for k, v in res.blocks.items()},
                                 "boundary": rec}
        if failed:
            return _submit_partial(attempt_id, lease, m, files, renders, fps, failed, None, bfails)
        # 원본별로 포함 섹션을 세로로 쌓은 산출물 이미지(contract 3.3). 파일 처리는 채택 트랜잭션 밖(워커)에서 한다
        stacks: dict[str, Any] = {}
        by_src: dict[int, list[dict[str, Any]]] = {}
        for s in sorted(m["sections"], key=lambda s: (s["source_image_id"], s["section_order"])):
            by_src.setdefault(s["source_image_id"], []).append(s)
        for src, secs in by_src.items():
            imgs = [Image.open(io.BytesIO(files[("render_image", f"sec_{s['section_id']}")])).convert("RGB") for s in secs]
            canvas = Image.new("RGB", (max(i.width for i in imgs), sum(i.height for i in imgs)), "white")
            y, offsets = 0, []
            for i in imgs:
                canvas.paste(i, (0, y))
                offsets.append(y)
                y += i.height
            buf = io.BytesIO()
            canvas.save(buf, format="PNG")
            files[("render_image", f"src_{src}")] = buf.getvalue()
            stacks[str(src)] = {"sections": [s["section_id"] for s in secs], "offsets": offsets,
                                "width": canvas.width, "height": canvas.height}
        # (b) 원본별 최종 합성 경계 판정 — 섹션 판정 기록의 ink 에 이번 합성의 실제 offset 을 더해 매번 다시 판정한다(캐시하지 않음:
        # 제외 · 순서 변경으로 offset 이 바뀌면 자동으로 재판정). 섹션마다 따로 촬영하므로 (a) 통과 뒤에는 위반이 없어야 한다(방어)
        checks = boundary.judge_sources(stacks, renders)
        bad = {src: c for src, c in checks.items() if c["violationBlockIds"]}
        if bad and boundary.enforced():
            by_sid = {s["section_id"]: s for s in m["sections"]}
            for src, c in bad.items():
                for sid in stacks[src]["sections"]:
                    rec = renders[str(sid)]["boundary"]
                    ids = sorted(set(c["violationBlockIds"]) & {int(b) for b in rec["blocks"]})
                    if ids:
                        bfails.append(_boundary_failure(m, by_sid[sid], "final_image", ids, rec))
            raise _Stop(boundary.ERROR_CODE, f"최종 합성 이미지 경계 이탈 — 원본 {sorted(bad, key=int)}", False)
        targets = {src: _target_key(m, src, st, fps) for src, st in stacks.items()}
        env = Envelope(outcome="done", target_count=len(m["sections"]), input_fingerprint=lease.fingerprint,
                       impl_version=typeset.RENDERER_VERSION,
                       payload={"renders": renders, "stacks": stacks, "section_fps": fps, "boundary": checks, "targets": targets},
                       artifacts=[ArtifactSpec(kind=k, part_key=p, data=d) for (k, p), d in files.items()])
        return report(attempt_id, submit(lease, env, files))
    except _Stop as e:
        return _submit_partial(attempt_id, lease, m, files, renders, fps, failed, e, bfails)
    except typeset.StyleDefaultsUnavailable as e:  # 설정 자료 — 섹션과 무관하게 전체를 멈춘다(기존과 같은 비재시도 실패)
        return _submit_partial(attempt_id, lease, m, files, renders, fps, failed, _Stop(e.code, str(e), False), bfails)
    except AdoptionRejected as e:  # 배경이 고정 입력과 다름 · 렌더러 불일치(INPUT_CHANGED) — 섹션 하나의 문제가 아니라 입력 전체
        return _submit_partial(attempt_id, lease, m, files, renders, fps, failed, _Stop(e.code, str(e), e.retryable), bfails)
    except execution.LeaseLost:
        return {"attemptId": attempt_id, "ran": True, "leaseLost": True}
    except Exception as e:  # noqa: BLE001 — 예상 밖 오류: 계속 그리지 않고 멈춘다(그때까지 그린 섹션만 보존)
        log.exception("final render 실패 attempt=%s", attempt_id)
        return _submit_partial(attempt_id, lease, m, files, renders, fps, failed,
                               _Stop("RENDER_UNEXPECTED", f"{e.__class__.__name__}: {e}", False), bfails)


def _submit_partial(attempt_id: int, lease, m: dict[str, Any], files: dict[tuple[str, str], bytes], renders: dict[str, Any],
                    fps: dict[str, str], failed: list[dict[str, Any]], stop: _Stop | None,
                    bfails: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """실패 인계 — 시도는 실패(기존 오류 코드 · 재시도 여부 그대로)이고, 그때까지 성공한 섹션 렌더를 산출물로 함께 싣는다.
    실패 인계도 채택되면 산출물이 채택 기록으로 남아 다음 시도 · 재확정이 같은 지문일 때 다시 쓴다. 산출물(deliverable)은 건드리지 않는다.
    오류 코드 · 재시도 여부: 시도 전체를 멈춘 실패가 있으면 그것, 아니면 섹션 실패 중 경계 이탈이 있으면 경계 이탈(사용자가 문구 · 배치를
    고쳐야 하는 실패를 먼저 알린다), 그 밖에는 첫 실패 섹션의 것. 재시도는 모든 섹션 실패가 재시도 가능할 때만 가능(경계 이탈은 불가).
    경계 실패 기록(bfails — 실패 당시 섹션 · 블록 · 입력 식별)은 내부 기록으로 함께 싣는다(공개는 후속 — PM 12-02). message 는 DB · 인계 내부 기록이며 공개 응답(JOB-05 · /preview · 409)에 나가지 않는다."""
    if stop is not None:
        code, message, retryable = stop.code, stop.message, stop.retryable
    else:
        bcode = boundary.ERROR_CODE if boundary.enforced() and any(f["code"] == boundary.ERROR_CODE for f in failed) else None
        code, retryable = bcode or failed[0]["code"], all(f["retryable"] for f in failed)
        message = f"섹션 {len(failed)}개 렌더 실패 — " + "; ".join(f"{f['section_id']}: {f['message']}" for f in failed)
    files = {k: d for k, d in files.items() if k[1].startswith("sec_") and k[1][4:] in renders}  # 섹션 결과만(조립 중 실패한 원본 이미지 제외)
    done = sorted(int(k) for k in renders)
    payload = {"error_code": code, "message": message[:2000], "retryable": retryable,
               "renders": renders, "section_fps": fps, "failed_sections": failed, "done_sections": done,
               "boundary_failures": list(bfails or [])}
    env = Envelope(outcome="failed", target_count=len(m["sections"]), input_fingerprint=lease.fingerprint,
                   impl_version=typeset.RENDERER_VERSION, payload=payload,
                   artifacts=[ArtifactSpec(kind=k, part_key=p, data=d) for (k, p), d in files.items()])
    try:
        return report(attempt_id, submit(lease, env, files))
    except execution.LeaseLost:
        return {"attemptId": attempt_id, "ran": True, "leaseLost": True}


def _spec(db: Session, job_id: int) -> dict[str, Any]:
    row = db.execute(
        text("SELECT ms.char_limit FROM job j LEFT JOIN module_spec ms ON ms.channel_spec_id = j.channel_spec_id "
             "WHERE j.id = :j ORDER BY ms.id LIMIT 1"),
        {"j": job_id},
    ).mappings().first()
    return {"charLimit": row["char_limit"] if row else None}


class FinalRenderHandler:
    def adopt(self, db: Session, ctx: AdoptContext) -> AdoptOutcome:
        from app import render as legacy_render

        h = ctx.handoff
        p = json_value(h["payload"])
        m = ctx.attempt["input_manifest"]
        job_id = ctx.job["id"]
        if h["outcome"] == "failed":
            return AdoptOutcome(status="failed", error_code=p.get("error_code", "RENDER_FAILED"), error_message=p.get("message"),
                                retryable=bool(p.get("retryable")))
        if m.get("kind") == APLUS_FINAL_KIND:
            return _adopt_aplus_final(db, ctx, m, p)
        arts = {a["part_key"]: a for a in ctx.artifacts if a["kind"] == "render_image" and a["state"] == "verified"}
        missing = [s["section_id"] for s in m["sections"] if f"sec_{s['section_id']}" not in arts]
        if missing:
            raise AdoptionRejected(f"섹션 렌더 누락 {missing}", code="RENDER_RESULT_INVALID")
        for s in m["sections"]:
            for b in s["blocks"]:
                if db.execute(text("SELECT revision FROM text_block WHERE id = :b"), {"b": b["block_id"]}).scalar() != b["revision"]:
                    raise AdoptionRejected("확정 이후 블록이 바뀌었다", code="RENDER_STALE")
        stacks = p.get("stacks") or {}
        want_src = {str(s["source_image_id"]) for s in m["sections"]}
        if set(stacks) != want_src or any(f"src_{k}" not in arts for k in stacks):
            raise AdoptionRejected("원본별 산출물 이미지 누락", code="RENDER_RESULT_INVALID")
        # 경계 판정 근거 확인(contract 6.6 432) — 원본마다 지금 규칙판의 판정 기록 · 고정 입력의 포함 순서 · 대상 키가 맞아야 한다.
        # 경계 이탈을 실패로 처리하는 동안(boundary.enforced)에는 섹션 잘림 · 최종 이탈이 남은 결과를 채택하지 않는다
        checks, targets, fps = p.get("boundary") or {}, p.get("targets") or {}, p.get("section_fps") or {}
        for src, st in stacks.items():
            order = [s["section_id"] for s in sorted(m["sections"], key=lambda s: s["section_order"]) if str(s["source_image_id"]) == src]
            c = checks.get(src)
            if (not isinstance(c, dict) or c.get("rule") != boundary.RULE_VERSION or list(st["sections"]) != order
                    or targets.get(src) != _target_key(m, src, st, fps)):
                raise AdoptionRejected(f"원본 {src} 경계 판정 근거 없음 · 대상 키 불일치", code="RENDER_RESULT_INVALID")
            if boundary.enforced() and (c.get("violationBlockIds") or any(
                    not boundary.is_current(p["renders"][str(sid)].get("boundary"))
                    or boundary.clip_block_ids(p["renders"][str(sid)]["boundary"]) for sid in st["sections"])):
                raise AdoptionRejected(f"원본 {src} 경계 이탈 결과", code="RENDER_RESULT_INVALID")
        old = [r[0] for r in db.execute(text("SELECT id FROM deliverable WHERE job_id = :j"), {"j": job_id}).all()]
        if old:
            db.execute(text("DELETE FROM deliverable WHERE id = ANY(:ids)"), {"ids": old})
        spec = _spec(db, job_id)
        made = []
        for src, st in sorted(stacks.items(), key=lambda kv: int(kv[0])):
            art = arts[f"src_{src}"]
            if (art["width"], art["height"]) != (st["width"], st["height"]):
                raise AdoptionRejected(f"원본 {src} 산출물 크기 불일치", code="RENDER_RESULT_INVALID")
            blocks = [dict(r) for r in db.execute(
                text("SELECT id, role, trans_1, is_excluded, char_limit FROM text_block WHERE section_id = ANY(:s)"),
                {"s": st["sections"]}).mappings().all()]
            vr = legacy_render.validate_deliverable(blocks, st["width"], st["height"], {"maxWidth": st["width"], "charLimit": spec["charLimit"]})
            vr["overflow"] = {str(sid): p["renders"][str(sid)]["overflow"] for sid in st["sections"]}
            did = db.execute(
                text("INSERT INTO deliverable (job_id, source_image_id, usage_type, image_url, format, color_space, file_size, "
                     "render_status, validation_result) VALUES (:j, :src, 'detail', :k, 'png', 'sRGB', :n, 'done', CAST(:vr AS jsonb)) "
                     "RETURNING id"),
                {"j": job_id, "src": int(src), "k": artifacts.adopted_key(art), "n": art["byte_size"], "vr": json.dumps(vr)},
            ).scalar_one()
            for order, (sid, off) in enumerate(zip(st["sections"], st["offsets"]), start=1):
                db.execute(text("INSERT INTO deliverable_section (deliverable_id, section_id, stack_offset, order_no) "
                                "VALUES (:d, :s, :o, :n)"), {"d": did, "s": sid, "o": off, "n": order})
                db.execute(text("UPDATE section SET render_image_key = :k, updated_at = now() WHERE id = :s"),
                           {"k": artifacts.adopted_key(arts[f"sec_{sid}"]), "s": sid})
                for bid, ov in p["renders"][str(sid)]["overflow"].items():
                    db.execute(text("UPDATE text_block SET overflow = :o WHERE id = :b"), {"o": bool(ov), "b": int(bid)})
            made.append(did)
        return AdoptOutcome(status="done", verify_result={"deliverables": made})

    def after_done(self, db, att):
        execution.finish_run(db, att["parent_task_id"], "done")
        _render_settled(db, att["job_id"], ok=True)
        return []

    def after_failure(self, db, att, code, retryable):
        if retryable and att["retry_count"] < min(1, att["max_retry"]) and not execution.retry_blocked(att):
            return [execution.create_retry(db, att["id"], "auto")]
        if att["retry_count"] >= att["max_retry"]:
            # 누적 한도 소진: 실행을 failed 로 닫는다. 이후 JOB-06·FIN-01 은 409 — FIN-01 은 새 실행으로 한도를 우회하지 못한다.
            # 단 N6 → N5 복귀 뒤 재확정은 PM 11-27 N-1 에 따라 새 실행을 만들어 횟수를 다시 센다(start_confirmed_render)
            execution.finish_run(db, att["parent_task_id"], "failed", att["error_code"], att["error_message"])
        # 자동 재시도가 없으면 작업은 오류(failed · N6) — PRD 05 오류 진입(재시도 후 오류 전환 · F-FIN-01 I). 한도가 남으면 실행을
        # running 으로 두어 JOB-06·FIN-01 [다시 시도]가 가능하다(→ 다시 최종 렌더 중). 저장은 막힌다. [중단](→ N5)은 G17 10번 —
        # JOB-07 의 N6 확장(app.flows.review_return.return_to_review — FE 11-29 합의)
        _render_settled(db, att["job_id"], ok=False)
        return []

    def retry_block_reason(self, att):
        """같은 고정 입력으로 다시 해도 성공할 수 없는 사유 — JOB-05 retryable=false · JOB-06 · FIN-01 409 · 자동 재시도 없음이
        모두 이 한 곳을 본다(execution.retry_blocked). 렌더러 불일치가 먼저, 다음이 경계 이탈(같은 입력은 같은 그림)."""
        if mismatch := common.renderer_mismatch(att["input_manifest"]):
            return mismatch
        m = json_value(att["input_manifest"])
        if isinstance(m, dict) and m.get("kind") == APLUS_FINAL_KIND and (m.get("pinned") is None or m.get("env") is None):
            # A+: 고정 입력에 판 고정(디자인 · 렌더러) · 렌더 환경이 없으면 실행은 언제나 INPUT_CHANGED 다(_execute_aplus_final) — 재시도는
            # 같은 고정 입력을 다시 쓰므로 성공할 수 없다. JOB-05 retryable · FIN-01 · JOB-06 이 같은 판정을 보게 여기에 둔다.
            return "A+ 판 고정(디자인 · 렌더러) 또는 렌더 환경이 고정 입력에 없다 — 같은 입력으로 다시 그려도 같은 결과다"
        if boundary.enforced() and att.get("error_code") == boundary.ERROR_CODE:
            return "이미지 경계 이탈 — 같은 입력으로 다시 그려도 같은 결과다(문구 · 배치 수정 필요)"
        return None


# ---------------------------------------------------------------------------------------------------------
# A+ 최종 렌더 — A+ 작업(결과 판 aplus_result 가 있는 작업)은 원본 섹션 대신 포함(bucket='include') 모듈을 단위로 그린다.
# 같은 실행 틀(확정 · FIN-01 재시도 · 누적 한도 · 자동 재시도 규칙 · N6 실패 → N5 복귀 · 채택 · 저장)을 쓰고 단위만 다르다.
# - 모듈마다 FE A+ 내부 렌더(aplus_render.request_with_files · render_aplus) → 성공 응답 뒤 `[data-render-module]` 촬영(970×300 · 배율 1).
# - 판 고정(디자인 · 렌더러 — job_aplus_pin)이 없거나 FE 준비 표시 · 디자인 바이트가 고정 값과 다르거나 FE 가 모듈 실패를 돌려주면 그 모듈은 실패다.
#   모듈이 하나라도 실패하면 시도 실패 · 산출물 없음(N6 일부 실패 = 산출물 없음 — 사용자 결정 12-01 · 부분 패키지 허용 규정 없음).
#   오류 코드는 이미 있는 분류를 그대로 쓴다(사용자 결정 12-04 — 새 코드 없음): 판 고정 없음 · 입력 변경 = INPUT_CHANGED(A+ 측정과 같음) ·
#   FE 판 불일치 = APLUS_RENDER_VERSION_MISMATCH · FE 모듈 실패 = APLUS_RENDER_<reason>(aplus_render.failure_from_fe) · 렌더 불가 ·
#   촬영 크기 불일치 = RENDER_UNEXPECTED(원본 섹션 렌더와 같음) · 분류되지 않은 응답 · 예외만 RENDER_UNEXPECTED. 여러 모듈이 실패하면
#   첫 실패 모듈의 코드(_submit_partial 과 같은 규칙). 원본 섹션의 이미지 경계 판정(#188 — develop 7b009f2 병합)은 섹션 렌더
#   (downstream._render_section) · 원본별 합성에만 걸리고 A+ 모듈 렌더에는 걸리지 않는다 — A+ 경계 규칙은 만들지 않았다.
#   재시도는 포함 모듈 전체를 다시 그린다(사용자 결정 12-04 — 성공 모듈 보존 · 재사용 없음).
# - 채택: 포함 모듈마다 deliverable 1행(usage_type 은 열 기본값 · source_image_id 없음 · deliverable_section 없음), 모듈 순서(position)대로.
# ---------------------------------------------------------------------------------------------------------
APLUS_FINAL_KIND = "aplus_final"  # 최종 렌더 고정 입력의 A+ 구분 값(내부 — 공개 계약 아님)
APLUS_PART_PREFIX = "mod_"  # 인계 산출물 part_key(내부) — 원본 섹션 `sec_` · 원본 조립 `src_` 와 겹치지 않는다


def is_aplus_job(db: Session, job_id: int) -> bool:
    return bool(db.execute(text("SELECT EXISTS (SELECT 1 FROM aplus_result WHERE job_id = :j)"), {"j": job_id}).scalar())


def _include_modules(db: Session, job_id: int) -> list[dict[str, Any]]:
    return [dict(r) for r in db.execute(text(
        "SELECT m.id, m.position FROM aplus_module m JOIN aplus_result r ON r.id = m.result_id "
        "WHERE r.job_id = :j AND m.bucket = 'include' ORDER BY m.position, m.id"), {"j": job_id}).mappings().all()]


def _aplus_final_inputs(db: Session, job_id: int) -> dict[str, Any]:
    """포함 모듈별 고정 입력 = 측정과 같은 함수(aplus_render.build_manifest — 판 · 렌더 환경 · 모듈 · 글 칸 · 이미지 칸 파일).
    렌더 판 고정(디자인 · 렌더러 — 판 고정 때 배포 값이 없었음) · 렌더 환경이 없으면 모듈 입력 없이 등록한다 — 여기서 새 409 를 만들지 않고,
    실행이 INPUT_CHANGED 로 끝낸다. 작업 판 고정 행 자체가 없거나 고정 규격을 쓸 수 없으면 확정이 먼저 막는다(A7 — 필수 칸 판정 근거 없음 409)."""
    from app.flows import aplus_render as ar

    pinned, env = ar.pinned_render(db, job_id), ar.render_env()
    modules = []
    for r in _include_modules(db, job_id):
        mm = ar.build_manifest(db, job_id, r["id"], pinned, env) if pinned is not None and env is not None else None
        modules.append({"module_id": r["id"], "position": r["position"], "input": mm})
    # renderer · bundle: 재시도 생성 전 검사(common.renderer_mismatch — retry_block_reason)가 원본과 같게 보도록 둔다
    return {"stage": "final_render", "kind": APLUS_FINAL_KIND, "job_id": job_id, "modules": modules, "pinned": pinned, "env": env,
            "renderer": typeset.RENDERER_VERSION, "bundle": html_render.BUNDLE_ID}


def _execute_aplus_final(attempt_id: int, lease, m: dict[str, Any]) -> dict[str, Any]:
    from app.flows import aplus_measure as am
    from app.flows import aplus_render as ar
    from app.manifest import fingerprint

    job_id = int(m["job_id"])
    files: dict[tuple[str, str], bytes] = {}
    renders: dict[str, Any] = {}
    failed: list[dict[str, Any]] = []

    def module_failed(mid: int, message: str, code: str = "RENDER_UNEXPECTED", retryable: bool = False) -> None:
        failed.append({"module_id": mid, "code": code, "message": message[:500], "retryable": retryable})

    def fe_failed(mid: int, resp: dict[str, Any]) -> None:
        """FE 모듈 실패 · 판 불일치 — A+ 측정과 같은 분류(aplus_render.failure_from_fe: `APLUS_RENDER_<reason>` · 재시도 불가 기록).
        reason 이 없어 분류할 수 없는 응답만 RENDER_UNEXPECTED."""
        try:
            f = ar.failure_from_fe(resp)
        except ValueError:
            module_failed(mid, f"FE 실패 응답(분류 불가): {str(resp)[:300]}")
            return
        module_failed(mid, f["message"], f["error_code"], bool(f["retryable"]))

    try:
        pinned, env = m.get("pinned"), m.get("env")
        if pinned is None or env is None:  # A+ 측정 워커와 같은 분류(INPUT_CHANGED — aplus_render.execute_render)
            raise _Stop(ar.INPUT_CHANGED, "작업 판 고정 · 렌더 환경을 읽을 수 없다(A+ 판 고정 디자인 · 렌더러 또는 FE 번들 식별 없음)", False)
        if mismatch := common.renderer_mismatch(m):
            raise _Stop("INPUT_CHANGED", mismatch, False)
        db = app_db.SessionLocal()
        try:
            if ar.pinned_render(db, job_id) != pinned or ar.render_env() != env:
                raise _Stop("INPUT_CHANGED", "A+ 판 고정 · 렌더 환경이 확정 당시와 다르다", False)
        finally:
            db.close()
        expect = ar._ready_expect(pinned, env)
        want = (am.CANVAS_WIDTH * html_render.OUTPUT_SCALE, am.CANVAS_HEIGHT * html_render.OUTPUT_SCALE)
        for mod in m["modules"]:
            mid = int(mod["module_id"])
            db = app_db.SessionLocal()
            try:
                cur = ar.build_manifest(db, job_id, mid, pinned, env)
                if cur is None or mod.get("input") is None or fingerprint(cur) != fingerprint(mod["input"]):
                    raise _Stop("INPUT_CHANGED", f"A+ 모듈 {mid} 입력이 확정 당시와 다르다", False)
                req, imgs = ar.request_with_files(db, job_id, mid, pinned)
            finally:
                db.close()
            try:
                res = html_render.render_aplus(req, imgs, expect, capture=True)
            except html_render.RenderUnavailable as e:
                # 렌더 환경 자체(브라우저 · FE · 토큰 · 버전)가 안 되면 멈추고, 환경은 정상이면 이 모듈만 실패로 본다(섹션과 같은 규칙)
                reason = html_render.ensure_aplus_ready()
                if reason is not None:
                    raise _Stop("RENDER_UNEXPECTED", f"RenderUnavailable: {e} — 렌더 환경: {reason}", False) from e
                module_failed(mid, f"RenderUnavailable: {e}")  # 원본 섹션 렌더와 같은 분류(RENDER_UNEXPECTED)
                continue
            if not res["rendered"]:  # A+ 측정과 같은 이름(APLUS_RENDER_VERSION_MISMATCH — execute_render)
                fe_failed(mid, {"reason": "version-mismatch", "detail": "FE 판이 고정 값과 다르다: " + ", ".join(res["mismatch"])})
                continue
            resp = res["response"] if isinstance(res["response"], dict) else {}
            if resp.get("ok") is not True:
                fe_failed(mid, resp)
                continue
            png = res.get("png")
            if str(resp.get("moduleId")) != str(mid) or not png:  # 분류 없음
                module_failed(mid, "FE 응답 모듈 · 촬영 결과가 요청과 다르다")
                continue
            with Image.open(io.BytesIO(png)) as shot:
                size = shot.size
            if size != want:  # 원본 섹션 렌더의 촬영 크기 불일치(html_render.render → RenderUnavailable)와 같은 분류
                module_failed(mid, f"촬영 크기 불일치: {size} ≠ {want}")
                continue
            files[("render_image", f"{APLUS_PART_PREFIX}{mid}")] = png
            renders[str(mid)] = {"width": size[0], "height": size[1], "position": mod["position"]}
        if failed:
            return _submit_aplus_failed(attempt_id, lease, m, renders, failed, None)
        out = Envelope(outcome="done", target_count=len(m["modules"]), input_fingerprint=lease.fingerprint,
                       impl_version=pinned["renderer_id"], payload={"renders": renders},
                       artifacts=[ArtifactSpec(kind=k, part_key=p, data=d) for (k, p), d in files.items()])
        return report(attempt_id, submit(lease, out, files))
    except _Stop as e:
        return _submit_aplus_failed(attempt_id, lease, m, renders, failed, e)
    except AdoptionRejected as e:  # 이미지 칸 파일 바이트가 고정 sha256 과 다름 · 모듈이 결과 판에 없음(INPUT_CHANGED)
        return _submit_aplus_failed(attempt_id, lease, m, renders, failed, _Stop(e.code, str(e), e.retryable))
    except execution.LeaseLost:
        return {"attemptId": attempt_id, "ran": True, "leaseLost": True}
    except Exception as e:  # noqa: BLE001
        log.exception("A+ final render 실패 attempt=%s", attempt_id)
        return _submit_aplus_failed(attempt_id, lease, m, renders, failed, _Stop("RENDER_UNEXPECTED", f"{e.__class__.__name__}: {e}", False))


def _submit_aplus_failed(attempt_id: int, lease, m: dict[str, Any], renders: dict[str, Any], failed: list[dict[str, Any]],
                         stop: _Stop | None) -> dict[str, Any]:
    """A+ 실패 인계 — 산출물을 싣지 않는다(부분 산출물 없음). 오류 코드 · 재시도 여부 고르는 규칙은 _submit_partial 과 같다."""
    if stop is not None:
        code, message, retryable = stop.code, stop.message, stop.retryable
    else:
        code, retryable = failed[0]["code"], all(f["retryable"] for f in failed)
        message = f"A+ 모듈 {len(failed)}개 렌더 실패 — " + "; ".join(f"{f['module_id']}: {f['message']}" for f in failed)
    payload = {"error_code": code, "message": message[:2000], "retryable": retryable, "failed_modules": failed,
               "done_modules": sorted(int(k) for k in renders)}
    env = Envelope(outcome="failed", target_count=len(m["modules"]), input_fingerprint=lease.fingerprint,
                   impl_version=typeset.RENDERER_VERSION, payload=payload)
    try:
        return report(attempt_id, submit(lease, env))
    except execution.LeaseLost:
        return {"attemptId": attempt_id, "ran": True, "leaseLost": True}


def _adopt_aplus_final(db: Session, ctx: AdoptContext, m: dict[str, Any], p: dict[str, Any]) -> AdoptOutcome:
    """채택(작업 잠금 아래): 모듈 결과 누락 → RENDER_RESULT_INVALID, 확정 뒤 포함 구성 · 모듈 입력이 바뀜 → RENDER_STALE(원본의 블록 revision
    대조와 같은 자리). 기존 산출물을 지우고 포함 모듈마다 deliverable 1행을 모듈 순서대로 넣는다."""
    from app import render as legacy_render
    from app.flows import aplus_measure as am
    from app.flows import aplus_render as ar
    from app.manifest import fingerprint

    job_id = ctx.job["id"]
    arts = {a["part_key"]: a for a in ctx.artifacts if a["kind"] == "render_image" and a["state"] == "verified"}
    missing = [x["module_id"] for x in m["modules"] if f"{APLUS_PART_PREFIX}{x['module_id']}" not in arts]
    if missing:
        raise AdoptionRejected(f"A+ 모듈 렌더 누락 {missing}", code="RENDER_RESULT_INVALID")
    if [r["id"] for r in _include_modules(db, job_id)] != [x["module_id"] for x in m["modules"]]:
        raise AdoptionRejected("확정 이후 A+ 포함 모듈이 바뀌었다", code="RENDER_STALE")
    for x in m["modules"]:
        cur = ar.build_manifest(db, job_id, x["module_id"], m["pinned"], m["env"])
        if cur is None or fingerprint(cur) != fingerprint(x["input"]):
            raise AdoptionRejected("확정 이후 A+ 모듈 입력이 바뀌었다", code="RENDER_STALE")
    old = [r[0] for r in db.execute(text("SELECT id FROM deliverable WHERE job_id = :j"), {"j": job_id}).all()]
    if old:
        db.execute(text("DELETE FROM deliverable WHERE id = ANY(:ids)"), {"ids": old})
    made = []
    for x in m["modules"]:
        art = arts[f"{APLUS_PART_PREFIX}{x['module_id']}"]
        r = (p.get("renders") or {}).get(str(x["module_id"])) or {}
        if (art["width"], art["height"]) != (r.get("width"), r.get("height")):
            raise AdoptionRejected(f"A+ 모듈 {x['module_id']} 산출물 크기 불일치", code="RENDER_RESULT_INVALID")
        vr = legacy_render.validate_deliverable([], art["width"], art["height"],
                                                {"maxWidth": am.CANVAS_WIDTH * html_render.OUTPUT_SCALE, "charLimit": None})
        made.append(db.execute(
            text("INSERT INTO deliverable (job_id, image_url, format, color_space, file_size, render_status, validation_result) "
                 "VALUES (:j, :k, 'png', 'sRGB', :n, 'done', CAST(:vr AS jsonb)) RETURNING id"),
            {"j": job_id, "k": artifacts.adopted_key(art), "n": art["byte_size"], "vr": json.dumps(vr)}).scalar_one())
    return AdoptOutcome(status="done", verify_result={"deliverables": made})


def is_aplus_attempt(attempt_id: int) -> bool:
    """작업 진입점(app.tasks.run_render)이 임대 전에 어느 FE 내부 경로 준비를 볼지 정한다 — A+ 최종 렌더면 A+ 경로."""
    db = app_db.SessionLocal()
    try:
        return db.execute(text("SELECT input_manifest ->> 'kind' FROM job_async_task WHERE id = :t"), {"t": attempt_id}).scalar() \
            == APLUS_FINAL_KIND
    finally:
        db.close()


def can_save(db: Session, job_id: int) -> bool:
    run = execution.latest_run(db, job_id, "final_render")
    if run is None:
        return False
    cur = db.execute(text("SELECT status FROM job_async_task WHERE parent_task_id = :r AND is_current"), {"r": run["id"]}).scalar()
    return cur == "done"


execution.register_handler("final_render", FinalRenderHandler())
