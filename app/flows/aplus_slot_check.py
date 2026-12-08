"""A+ 텍스트 슬롯 규칙 검사 `aplus_slot_check` — 등록 · 실행 · 채택 · 공개 상태(README 7.9 ③ S · AI 회신 12-05 · 마이그레이션 0026).

AI 회신(12-05 — 사용자 전달)으로 정한 것:
- 검사 단위는 **칸**(textSlotId)이다. 출처 없는 칸(라벨 등)도 규제 검사 대상이다(강제 용어는 한국어 원문이 없어 의도적 비대상 — PM P3).
- 출처 1개 칸은 재검사(recheck)와 같은 핵심 검사 규칙을 쓴다. 강제 용어는 슬롯 영어 문구 전체에서 찾는다(현행 — 블록 경계를 넘는 영어 매칭 인정).
- 신호마다 출처 키를 더하지 않는다. 용어 결과의 출처 정보(`source_block_keys`)는 내부 기록에 그대로 둔다.
- LLM 검사는 넣지 않는다(AI-14 — 규칙 검사만).

기존 경로 재사용(사용자 지시 12-05 — 새 공개 필드 · 상태 없음):
- 검사 함수 = `pipeline.aplus.slot_check.check_slot`(그 안은 원본 번역문 규칙 검사 `check_block`). 결과 → 상태 = `aplus_result.slot_check_state`(AI-38).
- 공급 = 분석이 고정한 사전 묶음의 적용 규제 행(`aplus_flow._regulation_rows` — 압축 · 재검사와 같음) · 출처 블록마다 그 블록을 번역한 시도에
  고정된 용어(`aplus_flow.block_glossary` — 재검사와 같음 · AI-34). 맞출 수 없는 용어는 「받지 못함」(failed · terms_not_supplied).
- 등록 · 실행 · 채택 = 하류 실행 안 시도(`execution.create_attempt` · `downstream._guard` · `common.submit` · 같은 태스크 채택 — EC2 신뢰 워커).
  큐 실행 단위는 모듈(unit_id = 모듈 id), 검사 대상 · 결과 · 상태는 칸 — 섹션 시도 · 블록 결과인 원본 규칙 검사(`text_check`)와 같은 구조다.
- 결과 저장 = 채택된 인계의 `verify_result`(새 표 없음). 공개 상태 = 원본 블록과 같은 판정 함수(`text_check.decide` — 상태 5값 · inputKey 불투명),
  공개 신호 = 원본 블록과 같은 함수(`text_check.check_signals` — settled 일 때만 · 위치는 그 칸 문구 기준 UTF-16).
- 입력 키(inputKey)는 칸의 의미 입력으로 정한다: 칸 id · fieldPath · 문구 sha256 · 출처 블록(순서 · 원문 sha256 · 고정 용어 지문) · 고정 사전 묶음
  sha256 · 규칙 판. 배치 · 배율 · 저장 revision · 모듈 제외(bucket)는 넣지 않는다(BlockCheck.inputKey 와 같은 원칙).

검사 대상(사용자 지시 12-05 보완 ①):
- 최초(`trigger` initial — N4 결과 판 채택): 그 모듈의 모든 칸.
- 수정 뒤(`trigger` edit — N5 문구 저장): 그 모듈에서 **현재 의미 입력의 「끝난 결과」가 없는 칸만**. 끝난 결과 = 같은 inputKey 의 채택된 settled 결과
  (이전 시도의 것도 재사용 — 문구를 되돌리면 그때 결과가 다시 유효) 또는 같은 inputKey 의 최종 실패(그 칸 실패 기록 · 시도 실패 — 입력 변경 ·
  키 계산 불가는 결과가 아니다). 의미 입력이 그대로인 칸은 다시 검사하지 않는다.
- 진행 중 시도가 있으면: 같은 대상 · 같은 키면 그대로 두고, 다르면 취소(세대 +1)하고 새 대상으로 새 시도를 만든다. 새 대상은 위 규칙으로 다시 계산하므로
  취소된 시도가 맡던 칸 중 아직 결과가 없는 칸은 새 시도에 다시 들어간다(누락 없음). 대상이 비면 진행 중 시도만 취소한다.
- 늦은 결과: 취소 · 대체된 시도의 보고는 임대 세대로 거절된다. 결과는 칸별 inputKey 로 저장 · 판정되므로 이전 입력의 결과가 현재 입력을 settled 로
  만들지 않는다. 실행 · 채택 때는 그 시도의 **대상 칸 키만** 지금 값과 대조한다(다른 칸이 바뀌어도 대상 칸 결과는 유효 — 칸별 키).

재등록(사용자 지시 12-05 보완 ⑤ — 실제 동작):
- 등록은 결과 판 채택(N4)과 문구가 실제로 바뀐 저장(N5 — `text_changed`)에서만 한다. 같은 문구 저장(no-op) · 배치만 저장 · 모듈 제외 · 복원은 등록하지 않는다.
- 실패(그 칸 실패 기록 · 시도 최종 실패 · 임대 만료)는 그 의미 입력의 최종 결과로 남는다(자동 · 복구 재실행 없음 — `automatic_retry_allowed`).
  같은 칸의 의미 입력(문구 · 출처 원문 · 출처 고정 용어 · 사전 묶음 · 규칙 판)이 바뀐 뒤 등록이 일어나면 그 칸만 다시 검사한다. 같은 모듈의 다른 칸
  문구가 바뀌어도 의미 입력이 그대로인 실패 칸은 다시 검사하지 않는다.
- 제외 모듈: 제외 상태에서도 그 모듈 칸 문구를 저장하면 위 규칙대로 검사한다(bucket 은 입력 밖). 복원(include)은 등록하지 않고, 의미 입력이 그대로인
  칸은 기존 결과를 그대로 쓴다.

확정 · N5 진입과의 관계(Q-S-1 — FE c1e1382 회신 · 사용자 12-05): 포함 모듈 칸이 검사 중 · 현재 입력 결과 없음(missing · outdated)이면
확정은 원본과 같은 409 `check_not_settled`(`details.blocks` · `registeredBlockIds` 에 칸 id 를 넣지 않음 — 칸만 걸리면 빈 배열)이고,
missing · outdated 칸의 모듈은 확정 요청이 보조 등록(EDIT 와 같은 대상 규칙)한다. 검사 최종 실패는 막지 않는다. `app/flows/final.py`
`_require_checks_settled` · README 7.9 ③ S.
활성 검사에 규칙(rule)이 없는 실행이면 등록하지 않고 공개 `check` 는 null 이다(원본 블록과 같은 스위치 — `text_check.run_active_checks`).
"""
from __future__ import annotations

import logging
from typing import Any, Mapping

from sqlalchemy import text
from sqlalchemy.orm import Session

from app import db as app_db
from app import execution
from app.execution import AdoptContext, AdoptionRejected, AdoptOutcome, Envelope
from app.flows.common import json_value, report, submit
from app.manifest import fingerprint, sha256_text, stable_hash

log = logging.getLogger(__name__)

STAGE = execution.APLUS_SLOT_CHECK_STAGE
KIND = "aplus_slot_check"
INITIAL, EDIT = "initial", "edit"  # 최초(N4 결과 판) · 수정 뒤(N5 문구 저장) — 내부 고정 입력 값(공개 아님)
INPUT_CHANGED = "INPUT_CHANGED"  # 기존 코드 — 새 이름 없음
RESULT_INVALID = "CHECK_RESULT_INVALID"  # 기존 코드(원본 규칙 검사 채택 거절) — 새 이름 없음


def _rules() -> dict[str, str]:
    from pipeline import glossary as gl
    from pipeline.stages import text_check as tc

    return {"match": tc.MATCH_RULES_VERSION, "terms": tc.TERM_RULES_VERSION, "glossary_select": gl.SELECT_RULES_VERSION}


def rule_active(run: Mapping[str, Any] | None) -> bool:
    from app.flows import text_check

    return run is not None and "rule" in text_check.run_active_checks(dict(run))


def _slots(db: Session, job_id: int, module_id: int) -> list[dict[str, Any]] | None:
    """그 작업 현재 결과 판의 모듈이면 칸 목록(id 순), 아니면 None."""
    ok = db.execute(text("SELECT 1 FROM aplus_module m JOIN aplus_result r ON r.id = m.result_id WHERE m.id = :m AND r.job_id = :j"),
                    {"m": module_id, "j": job_id}).first()
    if ok is None:
        return None
    return [dict(r) for r in db.execute(text(
        "SELECT id, field_path, text, source_block_ids FROM aplus_text_slot WHERE module_id = :m ORDER BY id"), {"m": module_id}).mappings()]


def _semantic(db: Session, run: Mapping[str, Any], job_id: int, module_id: int,
              cache: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """모듈 칸들의 현재 의미 입력과 칸별 inputKey. 만들 수 없으면 None — 모듈이 현재 결과 판에 없음 · 분석 사전 묶음을 고정할 수 없음.
    cache: 한 조회 안에서 여러 모듈이 같은 실행 범위 · 사전 묶음 · 블록 용어 지문을 다시 계산하지 않게 하는 호출 범위 저장소(값은 같다)."""
    from app.flows import aplus_flow, downstream, text_check

    slots = _slots(db, job_id, module_id)
    if slots is None:
        return None
    c = cache if cache is not None else {}
    if "bundle" not in c:
        scope = downstream._run_scope(db, run["id"])
        hid = aplus_flow._bundle_handoff_id(db, scope)
        try:
            sha = text_check._bundle_of_handoff(db, hid).get("sha256") if hid is not None else None
        except AdoptionRejected:
            sha = None
        c["bundle"], c["gloss"] = (scope, hid, sha), {}
    scope, hid, bundle_sha = c["bundle"]
    if hid is None or not bundle_sha:
        return None
    rules = _rules()
    ids = sorted({b for s in slots for b in (s["source_block_ids"] or [])})
    src = {r[0]: r[1] or "" for r in db.execute(text("SELECT id, source_ko FROM text_block WHERE id = ANY(:i)"), {"i": ids}).all()} \
        if ids else {}
    for b in ids:
        if b not in c["gloss"]:
            g = aplus_flow.block_glossary(db, run["id"], b, scope) if b in src else None
            c["gloss"][b] = None if g is None else fingerprint(g)
    items, keys = {}, {}
    for s in slots:
        sources = [{"block_id": b, "source_sha256": sha256_text(src[b]) if b in src else None, "glossary_sha256": c["gloss"].get(b)}
                   for b in (s["source_block_ids"] or [])]
        item = {"text_slot_id": s["id"], "field_path": s["field_path"], "text_sha256": sha256_text(s["text"]), "sources": sources}
        items[str(s["id"])] = item
        keys[str(s["id"])] = stable_hash({**item, "bundle_sha256": bundle_sha, "rules": rules})
    return {"bundle_handoff_id": hid, "bundle_sha256": bundle_sha, "rules": rules, "items": items, "keys": keys}


def _manifest(sem: Mapping[str, Any], job_id: int, module_id: int, trigger: str, targets: list[str]) -> dict[str, Any]:
    """시도 고정 입력: 모든 칸의 고정 당시 키(`input_keys` — 기록) · 검사 대상(`targets`) · 대상 칸의 실행 재료(`slots`)."""
    return {"kind": KIND, "job_id": job_id, "module_id": module_id, "trigger": trigger,
            "bundle_handoff_id": sem["bundle_handoff_id"], "bundle_sha256": sem["bundle_sha256"], "rules": sem["rules"],
            "input_keys": dict(sem["keys"]), "targets": list(targets), "slots": [sem["items"][sid] for sid in targets]}


def _target_keys(m: Mapping[str, Any] | None) -> dict[str, str]:
    m = m or {}
    keys = m.get("input_keys") or {}
    return {sid: keys[sid] for sid in (m.get("targets") or []) if sid in keys}


def _history(db: Session, run_id: int, module_id: int) -> list[dict[str, Any]]:
    """그 모듈의 슬롯 검사 시도(새것 먼저): 상태 · 오류 · 현재 여부 · 대상 칸 키 · 채택된 칸별 기록(done 일 때만)."""
    out = []
    for r in db.execute(text(
            "SELECT a.id, a.status, a.error_code, a.is_current, a.input_manifest, h.verify_result FROM job_async_task a "
            "LEFT JOIN task_handoff h ON h.task_id = a.id AND h.state = 'adopted' AND h.outcome = 'done' "
            "WHERE a.parent_task_id = :r AND a.stage = :s AND a.unit_id = :m ORDER BY a.id DESC"),
            {"r": run_id, "s": STAGE, "m": module_id}).mappings():
        entries = ((json_value(r["verify_result"]) or {}).get("slot_check") or {}).get("slots") or {} if r["status"] == "done" else {}
        out.append({"id": r["id"], "status": r["status"], "error_code": r["error_code"], "is_current": r["is_current"],
                    "tkeys": _target_keys(json_value(r["input_manifest"])), "entries": entries if isinstance(entries, dict) else {}})
    return out


def _settled(hist: list[dict[str, Any]], sid: str) -> list[dict[str, Any]]:
    return [e for h in hist for e in (h["entries"].get(sid),) if isinstance(e, dict) and e.get("state") == "settled"]


def _final_failure(hist: list[dict[str, Any]], sid: str, key: str) -> bool:
    """그 칸 · 그 의미 입력의 최종 실패가 있는지 — 그 칸 실패 기록(done 시도) 또는 그 칸을 맡은 시도의 최종 실패(입력 변경 · 키 계산 불가 제외)."""
    from app.flows import text_check

    for h in hist:
        if h["tkeys"].get(sid) != key:
            continue
        if h["status"] == "done":
            e = h["entries"].get(sid)
            if not (isinstance(e, dict) and e.get("state") == "settled"):
                return True
        elif h["status"] == "failed" and h["error_code"] not in text_check.NOT_A_CHECK_RESULT:
            return True
    return False


def _needs_check(hist: list[dict[str, Any]], sid: str, key: str) -> bool:
    return not any(e.get("inputKey") == key for e in _settled(hist, sid)) and not _final_failure(hist, sid, key)


def _current_attempt(db: Session, run_id: int, module_id: int, *, lock: bool) -> dict[str, Any] | None:
    r = db.execute(text("SELECT * FROM job_async_task WHERE parent_task_id = :r AND stage = :s AND unit_id = :m AND is_current"
                        + (" FOR UPDATE" if lock else "")), {"r": run_id, "s": STAGE, "m": module_id}).mappings().first()
    return dict(r) if r else None


def register(db: Session, job_id: int, module_id: int, *, trigger: str) -> int | None:
    """모듈의 슬롯 검사 시도(호출자 트랜잭션 · 커밋 · 전송은 호출자). 새 시도를 만들지 않으면 None: 하류 실행 없음 · 규칙 검사 비활성 · 모듈이 현재
    결과 판에 없음 · 사전 묶음 없음 · 칸 없음 · 검사할 칸 없음(모두 끝난 결과가 있음) · 같은 대상 · 같은 키의 시도가 진행 중."""
    if trigger not in (INITIAL, EDIT):
        raise ValueError(f"trigger {trigger!r}")
    run = execution.active_run(db, job_id, "downstream")
    if not rule_active(run):
        return None
    run = execution.lock_task(db, run["id"])
    sem = _semantic(db, run, job_id, module_id)
    if sem is None or not sem["keys"]:
        return None
    keys = sem["keys"]
    if trigger == INITIAL:
        targets = sorted(keys, key=int)
    else:
        hist = _history(db, run["id"], module_id)
        targets = [sid for sid in sorted(keys, key=int) if _needs_check(hist, sid, keys[sid])]
    cur = _current_attempt(db, run["id"], module_id, lock=True)
    live = cur is not None and cur["status"] in ("pending", "running")
    if live and _target_keys(json_value(cur["input_manifest"])) == {sid: keys[sid] for sid in targets}:
        return None  # 같은 일이 이미 진행 중
    if live:  # 늦은 결과는 세대 +1 로 거절된다(측정 · rerender_section 선례). 맡던 칸 중 결과 없는 칸은 targets 에 다시 들어 있다
        db.execute(text("UPDATE job_async_task SET status = 'cancelled', finished_at = now(), lease_epoch = lease_epoch + 1, "
                        "lease_token_hash = NULL, lease_expires_at = NULL WHERE id = :t"), {"t": cur["id"]})
    if not targets:
        return None
    m = _manifest(sem, job_id, module_id, trigger, targets)
    return execution.create_attempt(db, run=run, stage=STAGE, unit_id=module_id, manifest=m, target_count=len(targets),
                                    supersedes=cur, retry_origin="user" if cur is not None else None, max_retry=0, count_retry=False)


def _targets_current(db: Session, run: Mapping[str, Any], m: Mapping[str, Any]) -> bool:
    """시도의 대상 칸 키가 지금 값과 같은지(실행 · 채택 재대조). 대상 밖 칸의 변화는 이 시도 결과의 유효성과 무관하다(칸별 키)."""
    sem = _semantic(db, run, int(m["job_id"]), int(m["module_id"]))
    if sem is None or sem["bundle_handoff_id"] != m.get("bundle_handoff_id"):
        return False
    return all(sem["keys"].get(sid) == k for sid, k in _target_keys(m).items())


# ── 워커(큐 cpu · `app.tasks.run_aplus_slot_check` — 모델 호출 없음) ──────────────────────────────────────────────────────────
def _inputs(db: Session, run_id: int, m: Mapping[str, Any]) -> tuple[list[Any], dict[str, dict[str, Any]]]:
    """고정 입력대로 실행 재료: 적용 규제 행 · 대상 칸별 (문구, 출처 [(블록 키, 원문)], 출처별 고정 용어 | None)."""
    from app.flows import aplus_flow, downstream
    from pipeline.stages import text_check as tc

    rows = aplus_flow._regulation_rows(db, run_id, m["bundle_handoff_id"])
    scope = downstream._run_scope(db, run_id)
    slots = {s["id"]: s for s in _slots(db, int(m["job_id"]), int(m["module_id"])) or []}
    out: dict[str, dict[str, Any]] = {}
    for item in m["slots"]:
        s = slots[item["text_slot_id"]]
        ids = list(s["source_block_ids"] or [])
        src = {r[0]: r[1] or "" for r in db.execute(text("SELECT id, source_ko FROM text_block WHERE id = ANY(:i)"), {"i": ids}).all()} \
            if ids else {}
        terms: dict[str, list[Any]] | None = {}
        for b in ids:
            g = aplus_flow.block_glossary(db, run_id, b, scope)
            if g is None:
                terms = None  # 출처 하나라도 고정 용어를 맞출 수 없으면 받지 못함(AI 「받지 못함」 경로 — 재검사와 같음)
                break
            terms[f"blk_{b}"] = [tc.GlossaryTerm(t["glossary_id"], t["term_ko"], t["term_target"], t["enforcement"]) for t in g["terms"]]
        out[str(s["id"])] = {"text": s["text"], "sources": [(f"blk_{b}", src.get(b, "")) for b in ids], "terms": terms}
    return rows, out


def _run(slot_key: str, x: Mapping[str, Any], rows: list[Any]) -> dict[str, Any]:
    """칸 하나 검사. 데이터 · 입력 오류는 그 칸의 실패 기록으로 남긴다(통과로 바꾸지 않는다 — check_slot 규약)."""
    from pipeline.aplus.slot_check import check_slot

    try:
        return check_slot(slot_key, x["text"], x["sources"], rows, x["terms"])
    except ValueError as e:  # MatchConflictError · PatternError · GlossaryDataError(모두 ValueError) · 출처 · 용어 입력 오류
        return {"error": {"type": e.__class__.__name__, "message": str(e)[:500]}}


def execute_slot_check(attempt_id: int) -> dict[str, Any]:
    from app.flows import downstream

    def work(lease: execution.Lease) -> dict[str, Any]:
        m = lease.manifest
        db = app_db.SessionLocal()
        try:
            run = dict(db.execute(text("SELECT * FROM job_async_task WHERE id = :r"), {"r": lease.run_id}).mappings().one())  # 읽기만
            if not _targets_current(db, run, m):
                raise AdoptionRejected("검사 대상 칸의 문구 · 출처 · 고정 공급이 고정 입력과 다르다", code=INPUT_CHANGED)
            rows, inputs = _inputs(db, lease.run_id, m)
        finally:
            db.close()
        results = {sid: _run(f"slot{sid}", x, rows) for sid, x in inputs.items()}
        env = Envelope(outcome="done", target_count=len(results), input_fingerprint=lease.fingerprint,
                       impl_version=stable_hash(m["rules"])[:16], payload={"slot_check": {"slots": results}})
        return report(attempt_id, submit(lease, env))

    return downstream._guard(attempt_id, work)


# ── 채택(작업 잠금 · 현재 시도 · 권한 세대는 execution.adopt 가 이미 봤다) ─────────────────────────────────────────────────────
def _entry(key: str, r: Any, reasons: Mapping[str, str | None]) -> dict[str, Any]:
    from app.flows import aplus_result

    if not isinstance(r, dict):
        raise AdoptionRejected("슬롯 검사 결과가 객체가 아니다(영구 거절)", code=RESULT_INVALID)
    if "error" in r:
        e = r["error"] if isinstance(r["error"], dict) else {}
        return {"inputKey": key, "state": "failed", "reasons": [f"check_error:{str(e.get('type') or '')[:80]}"],
                "message": str(e.get("message") or "")[:500]}
    if not isinstance(r.get("flags"), list) or not isinstance(r.get("complete"), bool) or not isinstance(r.get("text"), str):
        raise AdoptionRejected("슬롯 검사 결과 구조 오류(영구 거절): flags · complete · text", code=RESULT_INVALID)
    flags = []
    for f in r["flags"]:
        if not isinstance(f, dict):
            raise AdoptionRejected("슬롯 검사 flag 가 객체가 아니다(영구 거절)", code=RESULT_INVALID)
        if f.get("producer") == "translation_validation" and "external_id" in f:
            f = {**f, "reason": reasons.get(f["external_id"])}  # 고정 사전 묶음의 사유 원문(AI-10 — 원본 블록 채택과 같음)
        flags.append(f)
    st = aplus_result.slot_check_state(r)
    return {"inputKey": key, "state": st["state"], "reasons": st["reasons"], "textSha256": sha256_text(r["text"]), "flags": flags,
            "terms": r.get("terms") or [], "termsApplicable": r.get("terms_applicable"), "termsChecked": r.get("terms_checked")}


class AplusSlotCheckHandler:
    def adopt(self, db: Session, ctx: AdoptContext) -> AdoptOutcome:
        from app.flows import text_check

        h = ctx.handoff
        if h.get("outcome") == "failed":  # 워커 공통 실패 봉투(입력 변경 · 사전 묶음 오류 등) — 결과 없이 실패
            p = json_value(h.get("payload"))
            p = p if isinstance(p, dict) else {}
            if not isinstance(p.get("error_code"), str) or not p["error_code"]:
                raise AdoptionRejected("슬롯 검사 실패 보고에 error_code 가 없다(영구 거절)")
            return AdoptOutcome(status="failed", error_code=p["error_code"], error_message=p.get("message"),
                                retryable=bool(p.get("retryable")))
        job = ctx.job
        if job["status"] == "cancelled" or job.get("content_removed_reason") is not None:
            raise AdoptionRejected("작업이 취소 · 보관함 삭제 상태다 — 슬롯 검사를 채택하지 않는다")
        fixed = json_value(ctx.attempt.get("input_manifest"))
        if not _targets_current(db, ctx.run, fixed):
            raise AdoptionRejected("검사 대상 칸의 문구 · 출처 · 고정 공급이 고정 입력과 다르다", code=INPUT_CHANGED)
        p = json_value(h.get("payload"))
        got = ((p or {}).get("slot_check") or {}).get("slots") if isinstance(p, dict) else None
        keys = _target_keys(fixed)
        if not isinstance(got, dict) or set(got) != set(keys):  # 고정 대상과 정확히 같을 때만(원본 규칙 검사 M7 과 같음 — 부분 채택 없음)
            raise AdoptionRejected("슬롯 검사 결과의 칸 집합이 고정 대상과 다르다(영구 거절)", code=RESULT_INVALID)
        reasons = text_check._bundle_reasons(db, fixed)
        entries = {sid: _entry(keys[sid], got[sid], reasons) for sid in sorted(keys, key=int)}
        return AdoptOutcome(status="done", verify_result={"slot_check": {"slots": entries}})

    def after_done(self, db: Session, att: dict[str, Any]) -> list[int]:
        return []  # 후속 시도 없음(확정은 칸 상태를 읽는다 — final.py `_require_checks_settled`)

    def after_failure(self, db: Session, att: dict[str, Any], error_code: str, retryable: bool) -> list[int]:
        return []  # 실패는 그 의미 입력의 최종 결과(자동 · 복구 재실행 없음)

    def retry_block_reason(self, att: dict[str, Any]) -> str | None:
        return "A+ 슬롯 규칙 검사는 같은 입력으로 다시 실행하지 않는다(그 칸의 의미 입력이 바뀐 문구 저장이 새로 등록)"


execution.register_handler(STAGE, AplusSlotCheckHandler())


# ── 공개 상태 · 신호(조회 · 저장 응답 공통) ────────────────────────────────────────────────────────────────────────────────
def module_states(db: Session, run: Mapping[str, Any], job_id: int, module_id: int,
                  cache: dict[str, Any] | None = None) -> dict[int, dict[str, Any]]:
    """모듈 칸별 검사 상태(BlockCheck 모양 + 내부 값 `_flags` · `_textSha256` — settled 일 때만). 판정은 원본 블록과 같은 `decide`:
    - 결과: 현재 키와 같은 settled 결과가 어느 시도에든 있으면 그것(재사용), 없으면 가장 최근 settled(outdated 판정용).
    - 시도: 현재 시도가 그 칸을 현재 키로 맡고 있으면(취소 · 입력 변경 실패 제외) 그 시도 상태, 아니면 같은 키의 지난 최종 실패(failed).
      등록(`register` · `_needs_check`)과 같은 기준이다 — 미등록(missing · outdated)으로 보이는 칸은 등록이 새 시도를 만든다."""
    from app.flows import text_check

    slots = _slots(db, job_id, module_id) or []
    sem = _semantic(db, run, job_id, module_id, cache)
    if sem is None:  # 현재 입력의 키를 계산할 수 없다(사전 묶음 없음 등) — 원본 U1 과 같이 failed · inputKey null
        return {s["id"]: {"state": text_check.FAILED, "inputKey": None} for s in slots}
    hist = _history(db, run["id"], module_id)
    cur = next((h for h in hist if h["is_current"]), None)
    out: dict[int, dict[str, Any]] = {}
    for s in slots:
        sid = str(s["id"])
        key = sem["keys"][sid]
        settled = _settled(hist, sid)
        res = next((e for e in settled if e.get("inputKey") == key), settled[0] if settled else None)
        status = akey = err = None
        done_without = False
        # 현재 시도는 그 칸을 **현재 키로** 맡을 때만 본다. 다른(이전) 키로 맡은 시도는 현재 입력의 결과가 아니므로(decide 도 키가 다르면
        # 쓰지 않는다) 아래 「같은 키의 지난 최종 실패」를 본다 — 예전에 실패한 문구로 되돌린 칸이 미등록(missing · outdated)으로 보이면
        # 등록(_needs_check — 그 실패를 끝난 결과로 본다)은 새 시도를 만들지 않아 확정 check_not_settled 가 풀리지 않는다(Q-S-1 확인 12-05)
        if (cur is not None and cur["tkeys"].get(sid) == key and cur["status"] != "cancelled"
                and not (cur["status"] == "failed" and cur["error_code"] in text_check.NOT_A_CHECK_RESULT)):
            status, akey, err = cur["status"], cur["tkeys"][sid], cur["error_code"]
            if status == "done":
                e = cur["entries"].get(sid)
                if e is None:
                    done_without = True
                elif e.get("state") != "settled":
                    status = "failed"  # 그 칸 검사가 실패로 끝났다(데이터 오류 · 받지 못함 등 — AI-38)
        elif _final_failure(hist, sid, key):
            status, akey = "failed", key
        st = text_check.decide(current_key=key, result_key=res.get("inputKey") if res else None, attempt_status=status,
                               attempt_key=akey, attempt_done_without_result=done_without, attempt_error_code=err)
        if st["state"] == text_check.SETTLED and res is not None:
            st["_flags"], st["_textSha256"] = res.get("flags") or [], res.get("textSha256")
        out[s["id"]] = st
    return out


def job_slot_states(db: Session, job_id: int, module_ids: list[int] | None = None) -> dict[int, dict[str, Any]] | None:
    """작업 칸별 검사 상태. 규칙 검사가 활성인 하류 실행이 없으면 None(모든 칸 check null · signals [] — 원본 블록과 같은 스위치)."""
    run = execution.latest_run(db, job_id, "downstream")
    if not rule_active(run):
        return None
    if module_ids is None:
        module_ids = list(db.execute(text("SELECT m.id FROM aplus_module m JOIN aplus_result r ON r.id = m.result_id WHERE r.job_id = :j"),
                                     {"j": job_id}).scalars())
    out: dict[int, dict[str, Any]] = {}
    cache: dict[str, Any] = {}
    for mid in module_ids:
        out.update(module_states(db, run, job_id, mid, cache))
    return out


def public(check: dict[str, Any] | None, slot_text: str) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    """(공개 check, 공개 signals) — 원본 블록과 같은 함수(public_check · check_signals). 신호 위치는 그 칸 문구 기준."""
    from app.flows import text_check

    if check is None:
        return None, []
    return text_check.public_check(check), text_check.check_signals(check.get("_flags"), check, slot_text)
