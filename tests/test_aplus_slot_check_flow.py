"""A+ 슬롯 규칙 검사 연결(app/flows/aplus_slot_check — README 7.9 ③ S · AI 회신 12-05 · 마이그레이션 0026) + 5A 항목 색 저장 · 지문 준비.

**합성 시험 자료다 — 실제 AI 출력 · 실제 사전 묶음이 아니다.** 사전 묶음 · 규제 행 · 출처 블록 고정 용어 공급은 시험이 대역으로 바꾼다
(`aplus_flow._bundle_handoff_id` · `text_check._bundle_of_handoff` · `text_check._bundle_reasons` · `aplus_flow._regulation_rows` ·
`aplus_flow.block_glossary`). 검사 함수(`pipeline.aplus.slot_check.check_slot`)와 등록 · 임대 · 인계 · 채택 · 공개 판정 경로는 실제 코드다.
실제 S3 · Gemini 호출 없음(모델 호출 자체가 없는 단계).

S1 규칙 검사 비활성 실행 → 시도 없음 · check null          S2 문구 저장 → 모듈 시도(내부 · cpu 큐) · 저장 응답 in_progress
S3 워커 → 채택 settled · 금지 표현 · 강제 용어 신호(출처 1개 = 재검사와 같은 규칙) · 출처 없는 칸(라벨)도 규제 검사
S4 배치만 저장 → 시도 없음 · settled 유지                    S5 문구 재저장 → 진행 시도 취소(세대 +1) · 늦은 결과 거절 · 새 결과 채택
S6 실행 전 문구 변경 → INPUT_CHANGED(검사 결과 아님 — 이전 상태 판정)   S7 중복 전달 → 재실행 · 재채택 없음
S8 용어 받지 못함 → 그 칸 failed · 신호 없음                   S9 취소 작업 → 채택 거절
S10 자동 · 복구 재시도 없음 · JOB-08 밖 · 진행 중 칸 검사는 「진행 중인 번역 재시도」 거절이 아니라 check_not_settled(Q-S-1)
Q1 검사 중 칸 → 409 check_not_settled · blocks/registeredBlockIds 빈 배열 · 새 등록 없음 · N5 유지
Q2 결과 없는(missing) 칸 → 확정이 그 모듈을 보조 등록(EDIT 대상) · 409 빈 배열 · 다시 확정해도 중복 등록 없음 · 검사 끝나면 통과
Q3 settled · failed(검사 실패) 칸만 → 통과(측정 결과 없음도 무관) · 규칙 검사 비활성 실행 → 통과
Q4 검사 완료 직후 문구 변경: 저장 경로 → in_progress 로 거절 · 등록 없이 바뀐 문구(outdated) → 옛 결과로 통과하지 않고 보조 등록 · 거절
Q5 제외 모듈 칸은 보지 않는다 · 복원하면 다시 본다          Q6 원본 블록과 함께 걸리면 details 에는 원본 블록만
Q7 포함 모듈 여러 개 missing → 모듈마다 필요한 칸 모두 등록    Q8 검사 실패 칸은 등록 · 차단 대상 아님(같은 모듈 outdated 칸만 등록)
Q9 등록할 수 없으면(진행 중 실행 없음) 다시 판정해도 outdated 로 통과하지 않음
Q10 예전에 실패한 문구로 되돌림 → failed(미등록 아님) · 확정 통과(현재 시도가 그 칸을 다른 입력으로 맡고 있어도)
R1 최초(N4) = 모든 칸 · 수정 뒤(N5) = 결과 없는 칸만          R2 한 칸 수정 → 그 칸만 재검사 · 다른 칸 결과 재사용
R3 진행 중 검사 + 연속 편집 → 취소 · 두 칸 모두 새 대상 · 늦은 결과 거절   R4 문구 되돌림 → 이전 결과 재사용(등록 없음)
R5 실패 칸: 같은 문구 저장 · 다른 칸 수정으로 재등록 없음 · 그 칸 의미 입력 변경 때만 재검사
R6 제외 모듈 문구 저장 → 검사 · 복원 → 등록 없음 · 결과 그대로
C1 5A 항목 색: 구성 출력 그대로 저장 · items 순서 · 지문(색 있는 모듈만 열쇠 추가) · DB 형식 제약 · 항목 번호 복원(세 표 합집합)
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest
import sqlalchemy

from app import execution
from app.flows import aplus_flow, aplus_slot_check, text_check
from pipeline.stages import text_check as tc
from tests.exec_db import requires_db
from tests.test_aplus_result_contract import _blocks, _job, _result
from tests.test_n1_job_contract import _q, _seller, dburl, env  # noqa: F401 — 픽스처 재사용

pytestmark = requires_db

BUNDLE_SHA = "b" * 64
ROWS = [tc.RegRow("RG-1", "regulated", ("cure",))]
MOIST = {"glossary_id": "G-1", "term_ko": "보습", "term_target": "moisturizing", "enforcement": "enforced"}
REASON = "합성 사유 — 치료 효능 표방"


@pytest.fixture
def supply(monkeypatch):
    """합성 공급(실제 사전 묶음 아님). gloss[블록 id] = 그 블록 고정 용어 공급(None = 받지 못함)."""
    s = {"gloss": {}}
    monkeypatch.setattr(aplus_flow, "_bundle_handoff_id", lambda db, scope: 777)
    monkeypatch.setattr(text_check, "_bundle_of_handoff", lambda db, hid: {"sha256": BUNDLE_SHA})
    monkeypatch.setattr(text_check, "_bundle_reasons", lambda db, m: {"RG-1": REASON})
    monkeypatch.setattr(aplus_flow, "_regulation_rows", lambda db, run_id, hid: list(ROWS))
    monkeypatch.setattr(aplus_flow, "block_glossary", lambda db, run_id, b, scope: s["gloss"].get(b))
    return s


def _setup(supply, *, active=("rule",)):
    c, brand, seller = _seller()
    jid = _job(c, brand)
    b1, b2 = _blocks(jid)
    _q("UPDATE text_block SET source_ko = '보습 크림' WHERE id = :b", b=b1)
    _q("UPDATE text_block SET source_ko = '가벼운 제형' WHERE id = :b", b=b2)
    supply["gloss"].update({b1: {"status": "ok", "terms": [MOIST]}, b2: {"status": "ok", "terms": []}})
    rid, ids = _result(jid, [(1, [("headline", None, "headline", "A moisturizing cream", [b1]), ("body", None, "body", "light", [b2])]),
                             (4, [("headline", None, "headline", "Daily care", []), ("label", None, "label", "Cure all", [])])])  # 1A 필수 headline 행(확정 B-1)
    sc = '{"section_ids": [], "active_checks": [%s]}' % ", ".join(f'"{a}"' for a in active)
    run = _q("INSERT INTO job_async_task (job_id, task_type, unit_type, unit_id, status, run_kind, run_scope, max_retry) "
             "VALUES (:j, 'translate', 'job', :j, 'running', 'downstream', CAST(:sc AS jsonb), 0) RETURNING id", j=jid, sc=sc)[0]["id"]
    return {"c": c, "job": jid, "run": run, "b1": b1, "b2": b2, "m1": ids[1]["module"], "m4": ids[4]["module"],
            "h1": ids[1]["headline"], "body1": ids[1]["body"], "h4": ids[4]["headline"], "label4": ids[4]["label"]}


def _patch(e, slot, rev, **body):
    r = e["c"].patch(f"/v1/jobs/{e['job']}/aplus/text-slots/{slot}", json={"revision": rev, **body})
    assert r.status_code == 200, r.text
    return r.json()


def _checks(e, module):
    return _q("SELECT id, status, is_current, task_type, unit_type, unit_id, error_code, retry_origin, retry_count, max_retry, "
              "supersedes_task_id, lease_epoch, dispatch_count, target_count FROM job_async_task "
              "WHERE parent_task_id = :r AND stage = 'aplus_slot_check' AND unit_id = :m ORDER BY id", r=e["run"], m=module)


def _slots(e):
    r = e["c"].get(f"/v1/jobs/{e['job']}/aplus")
    assert r.status_code == 200, r.text
    return {t["textSlotId"]: t for m in r.json()["modules"] for t in m["texts"]}


def _register(e, module, trigger=aplus_slot_check.EDIT):
    from app import db as app_db

    with app_db.SessionLocal() as db:
        out = aplus_slot_check.register(db, e["job"], module, trigger=trigger)
        db.commit()
    return out


def _initial(e, module):
    """최초 검사(N4 결과 판 채택과 같은 등록) 실행 · 채택까지."""
    att = _register(e, module, aplus_slot_check.INITIAL)
    assert att is not None and aplus_slot_check.execute_slot_check(att)["status"] == "done"
    return att


def _targets(att):
    m = _q("SELECT input_manifest FROM job_async_task WHERE id = :t", t=att)[0]["input_manifest"]
    return [int(x) for x in m["targets"]]


# S1
def test_inactive_rule_creates_no_attempt_and_check_null(env, supply):
    e = _setup(supply, active=())
    r = _patch(e, e["h1"], 1, text="This will cure dryness")
    assert r["textSlot"]["check"] is None and r["textSlot"]["signals"] == []
    assert _checks(e, e["m1"]) == [] and env["q"].messages == []
    assert all(t["check"] is None and t["signals"] == [] for t in _slots(e).values())  # 원본 블록과 같은 스위치(active_checks)


# S2
def test_text_save_registers_module_attempt_and_response_is_in_progress(env, supply):
    e = _setup(supply)
    before = _slots(e)
    assert before[e["h1"]]["check"] == {"state": "missing", "inputKey": None}  # 등록 전 — 결과 없음
    r = _patch(e, e["h1"], 1, text="This will cure dryness")
    assert r["rerenderTaskId"] is None  # 공개 TaskType 아님(내부 시도)
    a = _checks(e, e["m1"])
    assert len(a) == 1 and (a[0]["status"], a[0]["task_type"], a[0]["unit_type"], a[0]["unit_id"]) == ("pending", "aplus", "aplus_module", e["m1"])
    assert (a[0]["max_retry"], a[0]["target_count"]) == (0, 2)  # 바뀐 헤드라인 + 아직 결과 없는 본문(이 판은 최초 검사 없이 만들었다)
    assert env["q"].messages == [("app.tasks.run_aplus_slot_check", [a[0]["id"]])]  # cpu 큐 · 측정은 판 고정 전이라 없음
    assert r["textSlot"]["check"] == {"state": "in_progress", "inputKey": None} and r["textSlot"]["signals"] == []
    assert _slots(e)[e["body1"]]["check"]["state"] == "in_progress"  # 같은 모듈 다른 칸도 같은 시도
    assert _checks(e, e["m4"]) == []  # 다른 모듈은 다시 검사하지 않는다


# S3
def test_worker_adopts_settled_with_rule_signals_and_label_is_checked(env, supply):
    e = _setup(supply)
    _patch(e, e["h1"], 1, text="This will cure dryness")
    att = _checks(e, e["m1"])[0]["id"]
    out = aplus_slot_check.execute_slot_check(att)
    assert out["ran"] is True and out["status"] == "done", out
    s = _slots(e)
    h = s[e["h1"]]
    assert h["check"]["state"] == "settled" and isinstance(h["check"]["inputKey"], str)
    sig = {x["code"]: x for x in h["signals"]}
    assert set(sig) == {"prohibited_expression", "mandatory_term_unapplied"}
    p = sig["prohibited_expression"]
    assert (p["itemKey"], p["reason"], p["regulationVerdict"]) == ("RG-1", REASON, "regulated")
    assert p["locations"] == [{"problemText": "cure", "start": 10, "end": 14}]  # 그 칸 문구 기준 UTF-16
    assert (sig["mandatory_term_unapplied"]["itemKey"], sig["mandatory_term_unapplied"]["locations"]) == (None, None)
    assert s[e["body1"]]["check"]["state"] == "settled" and s[e["body1"]]["signals"] == []
    # 출처 없는 칸(라벨)도 규제 검사 대상 — 강제 용어는 의도적 비대상(실패 아님)
    assert _register(e, e["m4"], aplus_slot_check.INITIAL) is not None
    assert aplus_slot_check.execute_slot_check(_checks(e, e["m4"])[0]["id"])["status"] == "done"
    lab = _slots(e)[e["label4"]]
    assert lab["check"]["state"] == "settled" and [x["code"] for x in lab["signals"]] == ["prohibited_expression"]
    assert lab["signals"][0]["locations"] == [{"problemText": "Cure", "start": 0, "end": 4}]
    vr = _q("SELECT h.verify_result FROM task_handoff h WHERE h.task_id = :t AND h.state = 'adopted'", t=att)[0]["verify_result"]
    entry = vr["slot_check"]["slots"][str(e["h1"])]
    assert entry["termsApplicable"] is True and entry["termsChecked"] is True
    assert [t["source_block_keys"] for t in entry["terms"]] == [[f"blk_{e['b1']}"]]  # 용어 결과의 출처 정보는 내부 기록에 유지


# S4
def test_layout_only_save_keeps_settled_without_new_attempt(env, supply):
    e = _setup(supply)
    _patch(e, e["h1"], 1, text="This will cure dryness")
    aplus_slot_check.execute_slot_check(_checks(e, e["m1"])[0]["id"])
    key = _slots(e)[e["h1"]]["check"]["inputKey"]
    r = _patch(e, e["h1"], 2, layoutAdjust={"box": {"x": 10, "y": 10, "w": 200, "h": 40}})
    assert r["textSlot"]["check"] == {"state": "settled", "inputKey": key}  # inputKey 에 배치 · revision 없음
    assert len(_checks(e, e["m1"])) == 1


# S5
def test_resave_supersedes_and_late_result_is_rejected(env, supply):
    e = _setup(supply)
    _patch(e, e["h1"], 1, text="This will cure dryness")
    first = _checks(e, e["m1"])[0]["id"]
    lease = execution.acquire(first, "slot-check-test")
    assert lease is not None
    r = _patch(e, e["h1"], 2, text="A moisturizing cream")
    a = _checks(e, e["m1"])
    assert [x["status"] for x in a] == ["cancelled", "pending"] and [x["is_current"] for x in a] == [False, True]
    assert a[0]["lease_epoch"] == lease.epoch + 1  # 늦은 결과 거절(세대 +1)
    assert (a[1]["supersedes_task_id"], a[1]["retry_origin"], a[1]["retry_count"]) == (first, "user", 0)  # 입력 변경 — 한도 안 씀
    assert r["textSlot"]["check"]["state"] == "in_progress"
    late = execution.Envelope(outcome="done", target_count=2, input_fingerprint=lease.fingerprint,
                              payload={"slot_check": {"slots": {}}})
    with pytest.raises(execution.LeaseLost):
        execution.register_handoff(lease, late)
    assert aplus_slot_check.execute_slot_check(first)["ran"] is False  # 취소된 시도는 실행하지 않는다
    assert aplus_slot_check.execute_slot_check(a[1]["id"])["status"] == "done"
    h = _slots(e)[e["h1"]]
    assert h["check"]["state"] == "settled" and h["signals"] == []  # 최신 입력의 결과만 채택(용어 적용 · 금지 표현 없음)


# S6
def test_input_change_before_run_is_not_a_check_result(env, supply):
    e = _setup(supply)
    _patch(e, e["h1"], 1, text="This will cure dryness")
    att = _checks(e, e["m1"])[0]["id"]
    _q("UPDATE aplus_text_slot SET text = 'changed outside' WHERE id = :t", t=e["h1"])  # 등록 없이 바뀐 입력(경합 대역)
    out = aplus_slot_check.execute_slot_check(att)
    assert out["status"] == "failed"
    assert _checks(e, e["m1"])[0]["error_code"] == "INPUT_CHANGED"
    assert _slots(e)[e["h1"]]["check"] == {"state": "missing", "inputKey": None}  # 입력 변경 실패는 검사 결과가 아니다(decide)


# S7
def test_redelivery_does_not_rerun_or_readopt(env, supply):
    e = _setup(supply)
    _patch(e, e["h1"], 1, text="This will cure dryness")
    att = _checks(e, e["m1"])[0]["id"]
    assert aplus_slot_check.execute_slot_check(att)["status"] == "done"
    assert aplus_slot_check.execute_slot_check(att)["ran"] is False
    assert _q("SELECT count(*) AS n FROM task_handoff WHERE task_id = :t", t=att)[0]["n"] == 1
    assert _register(e, e["m1"]) is None  # 모든 칸에 현재 입력의 결과가 있으면 다시 만들지 않는다


# S8
def test_terms_not_supplied_fails_that_slot_without_signals(env, supply):
    e = _setup(supply)
    supply["gloss"][e["b1"]] = None  # 출처 블록 고정 용어를 맞출 수 없음(받지 못함)
    _patch(e, e["h1"], 1, text="This will cure dryness")
    att = _checks(e, e["m1"])[0]["id"]
    assert aplus_slot_check.execute_slot_check(att)["status"] == "done"
    s = _slots(e)
    assert s[e["h1"]]["check"]["state"] == "failed" and s[e["h1"]]["signals"] == []  # 통과로 바꾸지 않는다 · 신호 없음
    assert s[e["body1"]]["check"]["state"] == "settled"  # 같은 모듈의 다른 칸은 그대로 검사됨
    vr = _q("SELECT verify_result FROM task_handoff WHERE task_id = :t AND state = 'adopted'", t=att)[0]["verify_result"]
    assert vr["slot_check"]["slots"][str(e["h1"])]["state"] == "failed"


# S9
def test_deleted_job_result_is_not_adopted(env, supply):
    """인계 등록 뒤 · 채택 전 보관함 삭제(측정 T7 과 같은 엇갈림) — 채택 거절 · 결과 없음."""
    e = _setup(supply)
    _patch(e, e["h1"], 1, text="This will cure dryness")
    att = _checks(e, e["m1"])[0]["id"]
    lease = execution.acquire(att, "slot-check-test")
    payload = {"slot_check": {"slots": {str(e["h1"]): {"text": "x", "flags": [], "complete": True},
                                        str(e["body1"]): {"text": "light", "flags": [], "complete": True}}}}
    hd = execution.register_handoff(lease, execution.Envelope(outcome="done", target_count=2, input_fingerprint=lease.fingerprint,
                                                              payload=payload))
    _q("UPDATE job SET content_removed_reason = 'deleted', content_removed_at = now() WHERE id = :j", j=e["job"])
    out = execution.adopt(hd["id"], lease)
    assert out.status == "failed" and out.error_code == "ADOPTION_REJECTED"
    assert _q("SELECT count(*) AS n FROM task_handoff WHERE task_id = :t AND state = 'adopted' AND outcome = 'done'", t=att)[0]["n"] == 0


def test_result_slot_set_must_match_fixed_targets(env, supply):
    """보고의 칸 집합이 고정 대상과 다르면 부분 채택 없이 영구 거절(원본 규칙 검사 M7 과 같음)."""
    e = _setup(supply)
    _patch(e, e["h1"], 1, text="This will cure dryness")
    att = _checks(e, e["m1"])[0]["id"]
    lease = execution.acquire(att, "slot-check-test")
    payload = {"slot_check": {"slots": {str(e["h1"]): {"text": "x", "flags": [], "complete": True}}}}  # 본문 칸 누락
    hd = execution.register_handoff(lease, execution.Envelope(outcome="done", target_count=1, input_fingerprint=lease.fingerprint,
                                                              payload=payload))
    out = execution.adopt(hd["id"], lease)
    assert out.status == "failed" and out.error_code == "CHECK_RESULT_INVALID"
    assert _slots(e)[e["h1"]]["check"]["state"] == "failed"  # 현재 입력의 시도가 최종 실패(검사 결과 없음 — 통과 아님)


# S10
def test_no_auto_retry_not_in_job08_and_pending_check_is_check_not_settled(env, supply):
    from app import db as app_db
    from app.flows import aplus_pin, downstream

    assert execution.automatic_retry_allowed({"stage": "aplus_slot_check"}, "auto") is False
    assert execution.automatic_retry_allowed({"stage": "aplus_slot_check"}, "recovery") is False
    e = _setup(supply)
    _patch(e, e["h1"], 1, text="This will cure dryness")
    att = _checks(e, e["m1"])[0]["id"]
    _q("UPDATE job_async_task SET status = 'failed', finished_at = now(), error_code = 'X' WHERE id = :t", t=att)
    _q("UPDATE job SET status = 'failed', current_step = 'N4' WHERE id = :j", j=e["job"])
    with app_db.SessionLocal() as db:
        plan = downstream.job_retry_plan(db, e["job"])
    _q("UPDATE job SET status = 'review', current_step = 'N5' WHERE id = :j", j=e["job"])
    assert all(i["stage"] != "aplus_slot_check" for k in ("retry", "fallback", "blocking", "unsupported") for i in plan.get(k, []))
    _patch(e, e["h1"], 2, text="This will cure it")  # 진행 중(pending) 슬롯 검사를 둔 채 확정
    assert _checks(e, e["m1"])[-1]["status"] == "pending"
    with app_db.SessionLocal() as db:
        assert aplus_pin.pin_job(db, e["job"])
        db.commit()
    r = e["c"].post(f"/v1/jobs/{e['job']}/confirm", json={"acknowledgedWarnings": []})
    assert "진행 중인 번역 재시도" not in r.text, r.text  # 진행 중 시도 거절 목록 밖(원본 text_check 와 같음)
    assert r.status_code == 409 and r.json()["error"]["details"]["reason"] == "check_not_settled", r.text  # 칸 상태로 거절(Q-S-1)


# ── Q-S-1 확정 차단(FE c1e1382 회신 · 사용자 12-05) ────────────────────────────────────────────────────────────────────
class _ReachedRender(Exception):
    """확정 검사를 모두 통과해 최종 렌더 시작에 도달했다(이 하네스는 렌더 시작 대신 이 예외로 멈춘다 — 커밋 없음)."""


@pytest.fixture
def reach(monkeypatch):
    from app.flows import final

    def stop(db, job_id):
        raise _ReachedRender(job_id)

    monkeypatch.setattr(final, "start_confirmed_render", stop)


def _pin(e):
    from app import db as app_db
    from app.flows import aplus_pin

    with app_db.SessionLocal() as db:
        assert aplus_pin.pin_job(db, e["job"])
        db.commit()


def _confirm(e):
    return e["c"].post(f"/v1/jobs/{e['job']}/confirm", json={"acknowledgedWarnings": []})


def _not_settled(r, blocks=()):
    """기존 409 계약 그대로 — 새 필드 없음. 칸 id 는 blocks · registeredBlockIds 에 넣지 않는다(칸만 걸리면 빈 배열)."""
    assert r.status_code == 409, r.text
    err = r.json()["error"]
    assert err["code"] == "INVALID_STATE"
    assert err["details"] == {"reason": "check_not_settled", "blocks": list(blocks), "registeredBlockIds": []}, err


def _step(e):
    return _q("SELECT current_step, status FROM job WHERE id = :j", j=e["job"])[0]


def _passes(e):
    with pytest.raises(_ReachedRender):
        _confirm(e)
    assert dict(_step(e)) == {"current_step": "N5", "status": "review"}


def _settle_all(e):
    for m in (e["m1"], e["m4"]):
        _initial(e, m)


# Q1
def test_in_progress_slot_blocks_confirm_with_empty_arrays(env, supply, reach):
    e = _setup(supply)
    _settle_all(e)
    _patch(e, e["h1"], 1, text="This will cure dryness")  # 저장 → 그 칸 in_progress
    _pin(e)
    before = _checks(e, e["m1"])
    env["q"].messages.clear()
    _not_settled(_confirm(e))
    assert _checks(e, e["m1"]) == before and env["q"].messages == []  # 진행 중 시도와 같은 대상 — 새 등록 · 전송 없음
    assert dict(_step(e)) == {"current_step": "N5", "status": "review"}
    assert _slots(e)[e["h1"]]["check"]["state"] == "in_progress"  # FE 재조회로 칸 상태를 본다


# Q2
def test_missing_slot_confirm_registers_module_once_then_passes_after_check(env, supply, reach):
    e = _setup(supply)
    _initial(e, e["m4"])
    _pin(e)
    assert _slots(e)[e["h1"]]["check"]["state"] == "missing"  # 최초 검사 없이 만든 판(정상 흐름 밖 — 보조 복구 경로)
    env["q"].messages.clear()
    _not_settled(_confirm(e))  # 칸만 걸림 — registeredBlockIds 도 빈 배열(칸 id 를 넣지 않음)
    a = _checks(e, e["m1"])
    assert len(a) == 1 and a[0]["status"] == "pending" and a[0]["target_count"] == 2
    m = _q("SELECT input_manifest FROM job_async_task WHERE id = :t", t=a[0]["id"])[0]["input_manifest"]
    assert m["trigger"] == "edit" and sorted(int(x) for x in m["targets"]) == [e["h1"], e["body1"]]
    assert env["q"].messages == [("app.tasks.run_aplus_slot_check", [a[0]["id"]])]  # 등록은 커밋 · 전송됐다(확정만 거절)
    assert {_slots(e)[s]["check"]["state"] for s in (e["h1"], e["body1"])} == {"in_progress"}
    _not_settled(_confirm(e))  # 다시 확정 — 진행 중 시도와 같은 대상이라 중복 등록 없음
    assert len(_checks(e, e["m1"])) == 1
    assert aplus_slot_check.execute_slot_check(a[0]["id"])["status"] == "done"
    _passes(e)


# Q3
def test_settled_and_failed_slots_pass_and_inactive_rule_passes(env, supply, reach):
    e = _setup(supply)
    supply["gloss"][e["b1"]] = None  # 헤드라인 칸은 검사 실패(용어 받지 못함)
    _settle_all(e)
    s = _slots(e)
    assert (s[e["h1"]]["check"]["state"], s[e["body1"]]["check"]["state"], s[e["label4"]]["check"]["state"]) == ("failed", "settled", "settled")
    _pin(e)  # 이 하네스에는 모듈 측정 결과가 없다(측정 결과 없음) — 확정 판정은 측정 상태를 읽지 않는다
    _passes(e)  # 검사 실패 자체로는 막지 않는다(PM 11-10 · 원본과 같음) · 측정 결과 없음도 무관
    off = _setup(supply, active=())
    _pin(off)
    assert all(t["check"] is None for t in _slots(off).values())
    _passes(off)  # 규칙 검사 비활성 실행 — 칸 상태가 없으므로 막지 않는다(원본 블록과 같은 스위치)


# Q4
def test_text_change_right_after_check_never_confirms_on_old_result(env, supply, reach):
    e = _setup(supply)
    _settle_all(e)
    _pin(e)
    rev = _slots(e)[e["h1"]]["revision"]
    _patch(e, e["h1"], rev, text="Now it will cure everything")  # 검사 완료 직후 저장(같은 작업 잠금 아래 문구 · 등록 함께 커밋)
    _not_settled(_confirm(e))
    assert _slots(e)[e["h1"]]["check"]["state"] == "in_progress"
    aplus_slot_check.execute_slot_check(_checks(e, e["m1"])[-1]["id"])
    _passes(e)
    _q("UPDATE aplus_text_slot SET text = 'changed without save path' WHERE id = :t", t=e["body1"])  # 등록 없이 바뀐 문구(경합 대역)
    assert _slots(e)[e["body1"]]["check"]["state"] == "outdated"  # 이전 입력 결과만 있음 — 통과로 쓰지 않는다
    n = len(_checks(e, e["m1"]))
    _not_settled(_confirm(e))
    a = _checks(e, e["m1"])
    assert len(a) == n + 1 and _targets(a[-1]["id"]) == [e["body1"]]  # 보조 등록 — 바뀐 칸만(다른 칸 결과 재사용)


# Q5
def test_excluded_module_slots_are_not_read_and_restore_counts_again(env, supply, reach):
    e = _setup(supply)
    _initial(e, e["m1"])  # 모듈 4(라벨)는 결과 없음(missing)
    _pin(e)
    _q("UPDATE aplus_module SET bucket = 'exclude' WHERE id = :m", m=e["m4"])
    _passes(e)
    assert _checks(e, e["m4"]) == []  # 제외 모듈은 보조 등록도 하지 않는다
    _q("UPDATE aplus_module SET bucket = 'include' WHERE id = :m", m=e["m4"])
    _not_settled(_confirm(e))
    assert len(_checks(e, e["m4"])) == 1


# Q6
def test_with_original_blocks_details_list_only_blocks(env, supply, reach, monkeypatch):
    e = _setup(supply)
    _patch(e, e["h1"], 1, text="This will cure dryness")
    _pin(e)
    monkeypatch.setattr(text_check, "job_block_states", lambda db, job_id: {e["b2"]: {"state": "in_progress", "inputKey": None}})
    _not_settled(_confirm(e), blocks=[{"blockId": e["b2"], "state": "in_progress"}])  # 원본 블록만 · 칸 id 없음


# Q7
def test_missing_in_several_included_modules_registers_every_needed_cell(env, supply, reach):
    e = _setup(supply)
    _pin(e)
    env["q"].messages.clear()
    _not_settled(_confirm(e))  # 두 포함 모듈 모두 결과 없음(missing)
    a1, a4 = _checks(e, e["m1"]), _checks(e, e["m4"])
    assert len(a1) == 1 and len(a4) == 1  # 모듈마다 시도 하나
    assert _targets(a1[0]["id"]) == [e["h1"], e["body1"]] and _targets(a4[0]["id"]) == [e["h4"], e["label4"]]  # 필요한 칸 빠짐없이
    assert sorted(m[1][0] for m in env["q"].messages) == sorted([a1[0]["id"], a4[0]["id"]])
    assert {t["check"]["state"] for t in _slots(e).values()} == {"in_progress"}
    for a in (a1[0], a4[0]):
        assert aplus_slot_check.execute_slot_check(a["id"])["status"] == "done"
    _passes(e)


# Q8
def test_failed_cell_is_not_registered_or_blocking_next_to_outdated_cell(env, supply, reach):
    e = _setup(supply)
    supply["gloss"][e["b1"]] = None  # 헤드라인 칸 검사 최종 실패
    _settle_all(e)
    _pin(e)
    _passes(e)  # failed 만 있으면 통과 — 등록도 없음
    assert len(_checks(e, e["m1"])) == 1
    _q("UPDATE aplus_text_slot SET text = 'light changed' WHERE id = :t", t=e["body1"])  # 등록 없이 바뀐 문구 → outdated
    s = _slots(e)
    assert (s[e["h1"]]["check"]["state"], s[e["body1"]]["check"]["state"]) == ("failed", "outdated")
    _not_settled(_confirm(e))
    a = _checks(e, e["m1"])
    assert len(a) == 2 and _targets(a[-1]["id"]) == [e["body1"]]  # 실패 칸은 다시 등록하지 않는다(그 입력의 최종 결과)


# Q9
def test_no_new_attempt_possible_still_rejects_and_never_passes_on_old_result(env, supply, reach):
    """보조 등록이 시도를 하나도 만들지 못하는 경우(진행 중 하류 실행 없음 — 등록은 active_run 만 본다) — 다시 판정해도 이전 입력
    결과(outdated)는 통과하지 않는다(409 · 빈 배열 · 시도 없음)."""
    e = _setup(supply)
    _settle_all(e)
    _pin(e)
    _q("UPDATE aplus_text_slot SET text = 'light changed' WHERE id = :t", t=e["body1"])
    _q("UPDATE job_async_task SET status = 'done', finished_at = now() WHERE id = :r", r=e["run"])
    assert _slots(e)[e["body1"]]["check"]["state"] == "outdated"
    n = len(_checks(e, e["m1"]))
    _not_settled(_confirm(e))
    assert len(_checks(e, e["m1"])) == n


# Q10
def test_revert_to_text_whose_check_failed_is_failed_not_missing(env, supply, reach):
    """문구를 예전에 검사가 최종 실패한 문구로 되돌리면 그 실패가 다시 현재 결과다(failed) — 현재 시도가 그 칸을 다른 입력으로 맡고 있어도
    미등록(missing · outdated)으로 보지 않는다. 등록(register)도 그 입력을 끝난 결과로 보므로, 미등록으로 보이면 확정이 영영 풀리지 않는다."""
    e = _setup(supply)
    supply["gloss"][e["b1"]] = None  # 헤드라인 칸은 어떤 문구든 검사 실패(용어 받지 못함)
    _settle_all(e)
    _pin(e)
    assert _slots(e)[e["h1"]]["check"]["state"] == "failed"
    _patch(e, e["h1"], 1, text="Another headline")
    a = _checks(e, e["m1"])[-1]
    assert _targets(a["id"]) == [e["h1"]] and aplus_slot_check.execute_slot_check(a["id"])["status"] == "done"
    _patch(e, e["h1"], 2, text="A moisturizing cream")  # 처음 문구로 되돌림 — 그 입력의 최종 실패가 있다
    assert len(_checks(e, e["m1"])) == 2  # 재등록 없음(끝난 결과)
    assert _slots(e)[e["h1"]]["check"]["state"] == "failed"
    _passes(e)


# R1
def test_initial_checks_all_cells_edit_checks_only_cells_without_result(env, supply):
    e = _setup(supply)
    att = _register(e, e["m1"], aplus_slot_check.INITIAL)
    assert _targets(att) == [e["h1"], e["body1"]] and _checks(e, e["m1"])[0]["target_count"] == 2
    m = _q("SELECT input_manifest FROM job_async_task WHERE id = :t", t=att)[0]["input_manifest"]
    assert m["trigger"] == "initial" and set(m["input_keys"]) == {str(e["h1"]), str(e["body1"])}
    assert aplus_slot_check.execute_slot_check(att)["status"] == "done"
    assert _register(e, e["m1"]) is None  # 수정 뒤 등록: 결과 없는 칸이 없다


# R2
def test_single_cell_edit_rechecks_only_that_cell_and_reuses_other(env, supply):
    e = _setup(supply)
    first = _initial(e, e["m1"])
    body_key = _slots(e)[e["body1"]]["check"]["inputKey"]
    r = _patch(e, e["h1"], 1, text="This will cure dryness")
    a = _checks(e, e["m1"])
    assert len(a) == 2 and a[1]["target_count"] == 1 and _targets(a[1]["id"]) == [e["h1"]]
    assert a[1]["supersedes_task_id"] == first
    assert r["textSlot"]["check"]["state"] == "in_progress"
    assert _slots(e)[e["body1"]]["check"] == {"state": "settled", "inputKey": body_key}  # 의미 입력 그대로 — 기존 결과 재사용
    assert aplus_slot_check.execute_slot_check(a[1]["id"])["status"] == "done"
    s = _slots(e)
    assert s[e["h1"]]["check"]["state"] == "settled" and {x["code"] for x in s[e["h1"]]["signals"]} == {"prohibited_expression",
                                                                                                         "mandatory_term_unapplied"}
    assert s[e["body1"]]["check"] == {"state": "settled", "inputKey": body_key}  # 첫 시도 결과(재검사 안 함)
    vr = _q("SELECT verify_result FROM task_handoff WHERE task_id = :t AND state = 'adopted'", t=a[1]["id"])[0]["verify_result"]
    assert set(vr["slot_check"]["slots"]) == {str(e["h1"])}


# R3
def test_overlapping_edits_while_running_keep_all_needed_cells(env, supply):
    e = _setup(supply)
    _initial(e, e["m1"])
    _patch(e, e["h1"], 1, text="This will cure dryness")
    a = _checks(e, e["m1"])[-1]["id"]
    lease = execution.acquire(a, "slot-check-test")  # 헤드라인 검사 실행 중
    assert lease is not None
    _patch(e, e["body1"], 1, text="light gel")  # 실행 중 다른 칸 연속 편집
    rows = _checks(e, e["m1"])
    assert [x["status"] for x in rows[-2:]] == ["cancelled", "pending"] and rows[-2]["id"] == a
    b = rows[-1]["id"]
    assert _targets(b) == [e["h1"], e["body1"]]  # 취소된 시도가 맡던 칸(헤드라인)도 다시 대상 — 누락 없음
    late = execution.Envelope(outcome="done", target_count=1, input_fingerprint=lease.fingerprint,
                              payload={"slot_check": {"slots": {str(e["h1"]): {"text": "x", "flags": [], "complete": True}}}})
    with pytest.raises(execution.LeaseLost):  # 늦은 결과는 최신을 덮지 않는다
        execution.register_handoff(lease, late)
    assert aplus_slot_check.execute_slot_check(b)["status"] == "done"
    s = _slots(e)
    assert s[e["h1"]]["check"]["state"] == "settled" and s[e["body1"]]["check"]["state"] == "settled"
    assert {x["code"] for x in s[e["h1"]]["signals"]} == {"prohibited_expression", "mandatory_term_unapplied"}


# R4
def test_revert_to_earlier_text_reuses_earlier_result(env, supply):
    e = _setup(supply)
    _initial(e, e["m1"])
    key0 = _slots(e)[e["h1"]]["check"]["inputKey"]
    _patch(e, e["h1"], 1, text="This will cure dryness")
    aplus_slot_check.execute_slot_check(_checks(e, e["m1"])[-1]["id"])
    n = len(_checks(e, e["m1"]))
    r = _patch(e, e["h1"], 2, text="A moisturizing cream")  # 최초 문구로 되돌림
    assert len(_checks(e, e["m1"])) == n  # 등록 없음
    assert r["textSlot"]["check"] == {"state": "settled", "inputKey": key0} and r["textSlot"]["signals"] == []


# R5
def test_failed_cell_is_rechecked_only_when_its_semantic_input_changes(env, supply):
    e = _setup(supply)
    supply["gloss"][e["b1"]] = None  # 헤드라인 출처 용어 받지 못함 → 그 칸 failed
    _initial(e, e["m1"])
    assert _slots(e)[e["h1"]]["check"]["state"] == "failed"
    n = len(_checks(e, e["m1"]))
    _patch(e, e["h1"], 1, text="A moisturizing cream")  # 같은 문구 저장(no-op) — 등록 없음
    assert len(_checks(e, e["m1"])) == n
    _patch(e, e["body1"], 1, text="light gel")  # 같은 모듈 다른 칸 수정 — 실패 칸은 대상 아님
    a = _checks(e, e["m1"])[-1]
    assert len(_checks(e, e["m1"])) == n + 1 and _targets(a["id"]) == [e["body1"]]
    assert aplus_slot_check.execute_slot_check(a["id"])["status"] == "done"
    s = _slots(e)
    assert s[e["h1"]]["check"]["state"] == "failed" and s[e["body1"]]["check"]["state"] == "settled"  # 실패는 그 입력의 최종 결과
    supply["gloss"][e["b1"]] = {"status": "ok", "terms": [MOIST]}
    _patch(e, e["h1"], 1, text="A moisturizing cream!")  # 그 칸 의미 입력이 바뀌었다 → 그 칸만 재검사(앞의 같은 문구 저장은 revision 그대로)
    a = _checks(e, e["m1"])[-1]
    assert _targets(a["id"]) == [e["h1"]]
    assert aplus_slot_check.execute_slot_check(a["id"])["status"] == "done"
    assert _slots(e)[e["h1"]]["check"]["state"] == "settled"


# R6
def test_excluded_module_edit_is_checked_and_restore_reuses_results(env, supply):
    e = _setup(supply)
    _initial(e, e["m1"])
    r = e["c"].patch(f"/v1/jobs/{e['job']}/aplus/modules/{e['m1']}", json={"action": "exclude", "revision": 0})
    assert r.status_code == 200, r.text
    n = len(_checks(e, e["m1"]))
    assert n == 1  # 제외 자체는 등록하지 않는다
    _patch(e, e["h1"], 1, text="This will cure dryness")  # 제외 상태에서 문구 저장 → 검사(bucket 은 입력 밖)
    a = _checks(e, e["m1"])[-1]
    assert len(_checks(e, e["m1"])) == 2 and _targets(a["id"]) == [e["h1"]]
    assert aplus_slot_check.execute_slot_check(a["id"])["status"] == "done"
    before = {k: v["check"] for k, v in _slots(e).items()}
    r = e["c"].patch(f"/v1/jobs/{e['job']}/aplus/modules/{e['m1']}", json={"action": "restore", "revision": 1})
    assert r.status_code == 200, r.text
    assert len(_checks(e, e["m1"])) == 2  # 복원은 등록하지 않는다
    assert {k: v["check"] for k, v in _slots(e).items()} == before  # 결과 그대로 재사용


# C1
def _text(v, keys=()):
    return SimpleNamespace(text=v, origin_block_keys=list(keys))


def test_5a_item_colors_saved_in_items_order_and_fingerprinted(env, monkeypatch):
    """합성 구성 출력(실제 AI 출력 아님) — 5A 스와치 2항목(색 있음 · 없음) + 색 없는 1A 모듈."""
    from app import db as app_db
    from app.flows import aplus_render, aplus_result
    from app.manifest import fingerprint

    c, brand, _ = _seller()
    jid = _job(c, brand)
    m5 = SimpleNamespace(template="5A", layout="default", mode=None, mirror=False, label=None, headline=_text("Shades"),
                         subheadline=None, body=None,
                         items=[SimpleNamespace(title=_text("Rose"), body=None, color="#A1B2C3"),
                                SimpleNamespace(title=_text("Plain"), body=None, color=None),
                                SimpleNamespace(title=_text("Sky"), body=None, color="#0F0F0F"),
                                SimpleNamespace(title=None, body=None, color="#123456")])  # 마지막 = 색만 있는 항목(글 칸 행 없음)
    m1 = SimpleNamespace(template="1A", layout="default", mode=None, mirror=False, label=None, headline=_text("Hi"),
                         subheadline=None, body=None, items=[])
    plan = SimpleNamespace(status="ok", error=None, slots=[SimpleNamespace(slot=5, template="5A", module=m5, errors=[]),
                                                          SimpleNamespace(slot=1, template="1A", module=m1, errors=[])])
    draft = aplus_result.draft_from_plan(plan)
    assert [d.colors for d in draft.modules] == [(), ((0, "#A1B2C3"), (2, "#0F0F0F"), (3, "#123456"))]  # 출력 그대로 · items 배열 순서
    values = aplus_result.ResultValues(module_state=lambda m: "ok", text_origin=lambda m, s: "composed",
                                       omitted_reason=lambda p: "no_material")
    with app_db.SessionLocal() as db:
        aplus_result.save_result(db, jid, draft, values)
        db.commit()
    mods = {r["template"]: r["id"] for r in _q("SELECT m.id, m.template FROM aplus_module m JOIN aplus_result r ON r.id = m.result_id "
                                               "WHERE r.job_id = :j", j=jid)}
    monkeypatch.setattr(aplus_render, "_PIN_KEYS", ())
    with app_db.SessionLocal() as db:
        assert aplus_result.item_colors(db, mods["5A"]) == [{"item_index": 0, "color": "#A1B2C3"}, {"item_index": 2, "color": "#0F0F0F"},
                                                            {"item_index": 3, "color": "#123456"}]
        assert aplus_result.item_colors(db, mods["1A"]) == []
        man5 = aplus_render.build_manifest(db, jid, mods["5A"], {}, {"bundle_id": "x"})
        man1 = aplus_render.build_manifest(db, jid, mods["1A"], {}, {"bundle_id": "x"})
    assert man5["colors"] == [{"item_index": 0, "color": "#A1B2C3"}, {"item_index": 2, "color": "#0F0F0F"},
                              {"item_index": 3, "color": "#123456"}]
    # 항목 번호 복원(사용자 지시 12-05 ③): 글 칸 · 이미지 칸 · 색 세 표의 item_index 합집합 = 0..n-1(빈 · 오류 항목은 구성에서 빠져 자리가 없다 —
    # tests/test_pipeline_aplus_plan.py 5A). 글만(1 — 5A 오류 항목) · 색만(3) · 글+색(0 · 2). 사진만 항목은 이미지 칸 행이 반드시 있다(parse_images)
    idx = _q("SELECT item_index FROM aplus_text_slot WHERE module_id = :m AND item_index IS NOT NULL UNION "
             "SELECT item_index FROM aplus_image_slot WHERE module_id = :m AND item_index IS NOT NULL UNION "
             "SELECT item_index FROM aplus_item_color WHERE module_id = :m ORDER BY 1", m=mods["5A"])
    assert [r["item_index"] for r in idx] == [0, 1, 2, 3]  # 전체 항목 수 = 4 = 최댓값 + 1
    with app_db.SessionLocal() as db:  # 모든 항목 · 색 없는 항목은 null(5A 연결 방향 — 내부 모양 · 공개 · 요청 필드는 FE 조립 확인 뒤)
        assert aplus_result.module_items(db, mods["5A"]) == [{"item_index": 0, "color": "#A1B2C3"}, {"item_index": 1, "color": None},
                                                             {"item_index": 2, "color": "#0F0F0F"}, {"item_index": 3, "color": "#123456"}]
        assert aplus_result.module_items(db, mods["1A"]) == []  # 항목 없는 템플릿
    assert "colors" not in man1  # 색 없는 모듈의 고정 입력 · 지문은 이전과 같다
    _q("UPDATE aplus_item_color SET color = '#FFFFFF' WHERE module_id = :m AND item_index = 2", m=mods["5A"])
    with app_db.SessionLocal() as db:
        assert fingerprint(aplus_render.build_manifest(db, jid, mods["5A"], {}, {"bundle_id": "x"})) != fingerprint(man5)
    with pytest.raises(sqlalchemy.exc.IntegrityError):  # 형식 제약(AI 정규화와 같음 — 소문자 · 길이 다름 거절)
        _q("INSERT INTO aplus_item_color (module_id, item_index, color) VALUES (:m, 1, '#abcdef')", m=mods["5A"])


def test_5a_items_same_list_in_public_internal_render_and_measure(env, monkeypatch):
    """5A 최소 연결안(12-04 BE 제안 · FE c1e1382 · 사용자 지시 12-05): 공개 `items` · 내부 렌더 요청 `items` · N4 측정 요청 `items` 가
    같은 목록 [{itemIndex, color}] 이다. 색만(3) · 사진만(4) · 글+색(0) · 글+사진(1) · 글+색+사진(2) 항목의 순서 · 개수 보존 · 색 없음 = null ·
    색을 만들거나 고치지 않음. 항목 없는 1A 는 []. 합성 구성 출력(실제 AI 출력 아님) · 이미지 칸 행은 시험이 직접 넣는다."""
    from app import db as app_db
    from app.flows import aplus_render, aplus_result
    from app.flows import aplus_typeset_measure as tm

    c, brand, _ = _seller()
    jid = _job(c, brand)
    m5 = SimpleNamespace(template="5A", layout="default", mode=None, mirror=False, label=None, headline=_text("Shades"),
                         subheadline=None, body=None,
                         items=[SimpleNamespace(title=_text("Rose"), body=None, color="#A1B2C3"),
                                SimpleNamespace(title=_text("Plain"), body=None, color=None),
                                SimpleNamespace(title=_text("Sky"), body=None, color="#0F0F0F"),
                                SimpleNamespace(title=None, body=None, color="#123456"),
                                SimpleNamespace(title=None, body=None, color=None)])  # 4 = 사진만(이미지 칸 행은 아래에서 넣음)
    m1 = SimpleNamespace(template="1A", layout="default", mode=None, mirror=False, label=None, headline=_text("Hi"),
                         subheadline=None, body=None, items=[])
    plan = SimpleNamespace(status="ok", error=None, slots=[SimpleNamespace(slot=5, template="5A", module=m5, errors=[]),
                                                          SimpleNamespace(slot=1, template="1A", module=m1, errors=[])])
    values = aplus_result.ResultValues(module_state=lambda m: "ok", text_origin=lambda m, s: "composed",
                                       omitted_reason=lambda p: "no_material")
    with app_db.SessionLocal() as db:
        aplus_result.save_result(db, jid, aplus_result.draft_from_plan(plan), values)
        db.commit()
    mods = {r["template"]: r["id"] for r in _q("SELECT m.id, m.template FROM aplus_module m JOIN aplus_result r ON r.id = m.result_id "
                                               "WHERE r.job_id = :j", j=jid)}
    for idx in (1, 2, 4):
        sha = f"{idx}".ljust(64, "a")
        _q("INSERT INTO aplus_image_slot (module_id, field, item_index, field_path, source_section_id, crop_bbox, ai_fit, cutout_requested, "
           "crop_source, crop_key, crop_sha256, crop_width, crop_height, cutout_status) VALUES (:m, 'image', :i, :p, 1, "
           "CAST('{\"x\": 0, \"y\": 0, \"w\": 40, \"h\": 30}' AS jsonb), 'cover', false, 'erased', :k, :s, 40, 30, 'none')",
           m=mods["5A"], i=idx, p=f"items[{idx}].image", k=f"aplus/job-{jid}/crop/{sha}.png", s=sha)
    want = [{"itemIndex": 0, "color": "#A1B2C3"}, {"itemIndex": 1, "color": None}, {"itemIndex": 2, "color": "#0F0F0F"},
            {"itemIndex": 3, "color": "#123456"}, {"itemIndex": 4, "color": None}]
    pub = {m["template"]: m for m in c.get(f"/v1/jobs/{jid}/aplus").json()["modules"]}
    assert pub["5A"]["items"] == want and pub["1A"]["items"] == []
    pin = {"spec_version": "s/1", "spec_sha256": "s" * 64, "design_version": "d/1", "design_sha256": "d" * 64, "renderer_id": "r/1"}
    with app_db.SessionLocal() as db:
        req5 = aplus_render.render_request(db, jid, mods["5A"], pin, lambda k: k)
        req1 = aplus_render.render_request(db, jid, mods["1A"], pin, lambda k: k)
        base5 = aplus_render.module_base(db, jid, mods["5A"], pin, {"bundle_id": None})
        base1 = aplus_render.module_base(db, jid, mods["1A"], pin, {"bundle_id": None})
    assert req5["items"] == want and req1["items"] == []
    assert tm.measure_request(base5, [], "k")["items"] == want and tm.measure_request(base1, [], "k")["items"] == []
    assert tm.measure_request(base5, [], "k")["images"] == [{"fieldPath": f"items[{i}].image"} for i in (1, 2, 4)]
    assert [(i["itemIndex"], i["field"]) for i in req5["images"]] == [(1, "image"), (2, "image"), (4, "image")]
    assert _q("SELECT item_index, color FROM aplus_item_color WHERE module_id = :m ORDER BY 1", m=mods["5A"]) == [
        {"item_index": 0, "color": "#A1B2C3"}, {"item_index": 2, "color": "#0F0F0F"}, {"item_index": 3, "color": "#123456"}]  # 저장값 그대로
