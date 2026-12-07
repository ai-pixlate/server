"""A+ 모듈 측정 `aplus_render` — 생성 · 채택 재대조 · 현재 측정 · 결정 대기 동작(README 7.9 ② 「A+ 모듈 측정」 · A 결정 12-03 · 0025).

작업 판 고정(`job_aplus_pin`)의 디자인 · 렌더러 값은 시험에서 `aplus_render.pinned_render` 를 고정 값으로 바꾼다(monkeypatch — 배포 값
공급 · 고정 행 저장 · 공개 `Job.aplus` 는 tests/test_aplus_flow.py). T1~T11 은 측정 워커가 FE 응답(8ba8ca70 + 1f14e6e 내부 렌더 모양)을
넘겼다고 보고 BE 내부 인계 본문을 시험이 만든다. W1~W5 는 측정 워커(`run_aplus_render` → `execute_render`)를 브라우저 세션 대역
(tests/html_render_fake.py)으로 돌린다 — 실제 FE · Chromium 이 아니다.

T1 슬롯 저장 → 모듈 측정 시도(내부 · cpu 큐 전송 · rerenderTaskId null)      T2 판 고정 없음 → 시도 없음
T3 진행 중 재저장 → 취소 · 대체(입력 변경 — 한도 안 씀)                         T4 정상 채택 → 측정 행 · 현재 측정
T5 채택 전 입력 변경 → INPUT_CHANGED · 행 없음                                    T6 렌더 환경 변경 → 채택 거절 · 현재 측정 무효
T7 보관함 삭제 상태 → 거절                                                         T8 모듈이 결과 판에 없음 → 거절
T9 셀러 상자 불일치 · 판 식별 불일치 → 행은 남되 채택 불가 · 현재 측정 없음        T10 실패 · 만료 → 자동 · 복구 재시도 없음 · JOB-08 · 확정 제외
T11 셀러 fontScale — 새 필드 일치 → 채택 가능 · 다름 → seller_scale 불일치 · 옛 응답 → 확인 불가
W1 워커 성공 → 측정 저장(요청 이미지 바이트 = 고정 sha256 · 준비 기대값 = 고정 판)   W2 FE 판 불일치 → APLUS_RENDER_VERSION_MISMATCH
W3 FE 모듈 실패 → APLUS_RENDER_<reason>     W4 저장소 바이트가 고정 sha256 과 다름 → INPUT_CHANGED    W5 FE 준비 전 → 미룸(pending 그대로)
+ 모듈 제외 · 복원은 시도를 만들지 않고 현재 측정을 바꾸지 않는다(bucket 은 지문 밖)
"""
from __future__ import annotations

import json

import pytest

from app import execution, html_render, recovery
from app import layout_adjust as layout
from app.execution import Envelope
from app.flows import aplus_render
from tests.exec_db import requires_db
from tests.test_aplus_result_contract import _blocks, _job, _result
from tests.test_n1_job_contract import _q, _seller, dburl, env  # noqa: F401 — 픽스처 재사용

pytestmark = requires_db

BUNDLE = "fe-" + "a" * 40
PIN = {"spec_version": "aplus-spec/1", "spec_sha256": "s" * 64, "design_version": "aplus-design/1", "design_sha256": "d" * 64,
       "renderer_id": "html-typeset/1+chromium-159.0.8154.6"}
GOOD_INK = {"left": 60, "top": 50, "right": 200, "bottom": 80}
NO_OVER = {"left": False, "right": False, "top": False, "bottom": False, "any": False}
BOX = {"x": 56, "y": 40, "w": 380, "h": 60}


def _text(slot, path, box, ink=GOOD_INK):
    """FE 8ba8ca70 texts[] 항목 — 판정은 ink · judgeBox · inkOverflow 로만(overflow · domDelta · lineCount 는 진단값)."""
    return {"textSlotId": slot, "fieldPath": path, "status": "measured", "ink": dict(ink), "appliedBox": box, "judgeBox": box,
            "inkOverflow": dict(NO_OVER), "lineCount": 1, "domDelta": {"left": 0, "right": 0, "top": 0, "bottom": 0}}


@pytest.fixture
def pinned(monkeypatch):
    monkeypatch.setattr(aplus_render, "pinned_render", lambda db, job_id: dict(PIN))
    monkeypatch.setattr(html_render, "BUNDLE_ID", BUNDLE)


@pytest.fixture
def mjob(env):
    c, brand, seller = _seller()
    jid = _job(c, brand)
    b1, b2 = _blocks(jid)
    rid, ids = _result(jid, [(1, [("headline", None, "headline", "h1", [b1]), ("body", None, "body", "b1", [b2])]),
                             (4, [("headline", None, "headline", "h4", [b1]), ("body", None, "body", "b4", [b2])])])  # 1A 필수 headline 행(확정 B-1)
    run = _q("INSERT INTO job_async_task (job_id, task_type, unit_type, unit_id, status, run_kind, run_scope, max_retry) "
             "VALUES (:j, 'translate', 'job', :j, 'running', 'downstream', CAST(:sc AS jsonb), 0) RETURNING id", j=jid,
             sc='{"section_ids": []}')[0]["id"]  # 실제 하류 실행과 같은 범위 모양(섹션 없음)
    m1 = ids[1]["module"]
    img = _q("INSERT INTO aplus_image_slot (module_id, field, field_path, source_section_id, crop_bbox, ai_fit, cutout_requested, "
             "crop_source, crop_key, crop_sha256, crop_width, crop_height, cutout_status) VALUES (:m, 'image', 'image', 1, "
             "CAST(:b AS jsonb), 'cover', false, 'erased', :k, :s, 40, 30, 'none') RETURNING id",
             m=m1, k=f"aplus/job-{jid}/crop/{'c' * 64}.png", s="c" * 64, b='{"x": 0, "y": 0, "w": 40, "h": 30}')[0]["id"]
    return {"c": c, "seller": seller, "job": jid, "run": run, "m1": m1, "m4": ids[4]["module"], "h1": ids[1]["headline"],
            "b1": ids[1]["body"], "img": img}


def _save(e, slot, text, rev):
    r = e["c"].patch(f"/v1/jobs/{e['job']}/aplus/text-slots/{slot}", json={"revision": rev, "text": text})
    assert r.status_code == 200, r.text
    return r.json()


def _attempts(e, module):
    return _q("SELECT id, status, is_current, task_type, unit_type, unit_id, retry_origin, retry_count, max_retry, supersedes_task_id, "
              "lease_epoch, dispatch_count FROM job_async_task WHERE parent_task_id = :r AND stage = 'aplus_render' AND unit_id = :m "
              "ORDER BY id", r=e["run"], m=module)


def _measure_payload(e, *, box=BOX, ident=None, image=True):
    """측정 워커 인계 본문 = FE 내부 렌더 성공 응답(8ba8ca70 `lib/aplus/internal-render.ts` 모양) + 촬영 배율."""
    i = {"specVersion": PIN["spec_version"], "specSha256": PIN["spec_sha256"], "designVersion": PIN["design_version"],
         "designSha256": PIN["design_sha256"], "rendererVersion": PIN["renderer_id"], "bundleId": BUNDLE,
         "canvas": {"width": 970, "height": 300, "scale": 1}}
    i.update(ident or {})
    body_box = {"x": 56, "y": 120, "w": 380, "h": 100}
    texts = [_text(e["h1"], "headline", box), _text(e["b1"], "body", body_box)]
    images = [{"imageSlotId": e["img"], "fieldPath": "image", "status": "drawn", "box": {"x": 500, "y": 0, "w": 470, "h": 300},
               "appliedFit": "cover", "reason": None, "naturalWidth": 40, "naturalHeight": 30}] if image else []
    overflow = {str(t["textSlotId"]): False for t in texts}  # DOM 호환값 — 판정에 쓰지 않는다
    return {"response": {"ok": True, "moduleId": e["m1"], **i, "overflow": overflow, "texts": texts, "images": images}, "scale": 1}


def _run_measure(att, payload, outcome="done"):
    lease = execution.acquire(att, "aplus-render-test")
    assert lease is not None
    hd = execution.register_handoff(lease, Envelope(outcome=outcome, target_count=1, input_fingerprint=lease.fingerprint, payload=payload))
    return execution.adopt(hd["id"], lease), hd["id"]


def _current(module):
    from app import db as app_db

    db = app_db.SessionLocal()
    try:
        return aplus_render.current_measure(db, module)
    finally:
        db.close()


def _measures(module):
    return _q("SELECT task_id, complete, adoptable, result FROM aplus_module_measure WHERE module_id = :m ORDER BY id", m=module)


# T1
def test_slot_save_creates_internal_module_attempt_and_sends(mjob, pinned, env):
    e = mjob
    r = _save(e, e["h1"], "new headline", 1)
    assert r["rerenderTaskId"] is None  # 공개 TaskType 아님
    a = _attempts(e, e["m1"])
    assert len(a) == 1 and (a[0]["status"], a[0]["task_type"], a[0]["unit_type"], a[0]["unit_id"]) == ("pending", "aplus", "aplus_module", e["m1"])
    assert a[0]["dispatch_count"] == 1 and env["q"].messages == [("app.tasks.run_aplus_render", [a[0]["id"]])]  # cpu 큐(측정 워커)
    m = _q("SELECT input_manifest FROM job_async_task WHERE id = :t", t=a[0]["id"])[0]["input_manifest"]
    assert m["pinned"] == PIN and m["env"]["bundle_id"] == BUNDLE and m["env"]["canvas"] == {"width": 970, "height": 300}
    assert [t["field_path"] for t in m["texts"]] == ["headline", "body"]  # 모듈 안 모든 텍스트 슬롯(flow 묶음 — 모듈 전체)
    assert [(i["id"], i["file"], i["fit"]) for i in m["images"]] == [(e["img"], "crop", "cover")]
    assert "bucket" not in json.dumps(m) and "url" not in json.dumps(m)
    assert _attempts(e, e["m4"]) == []  # 다른 모듈은 재지 않는다


# T2
def test_no_pinned_versions_no_attempt(mjob):
    e = mjob
    assert _save(e, e["h1"], "x", 1)["rerenderTaskId"] is None
    assert _attempts(e, e["m1"]) == []  # 작업 판 고정 저장 전 — 시도를 만들지 않는다


# T3
def test_resave_cancels_and_supersedes_without_retry_budget(mjob, pinned):
    e = mjob
    _save(e, e["h1"], "one", 1)
    _save(e, e["h1"], "two", 2)
    a = _attempts(e, e["m1"])
    assert [x["status"] for x in a] == ["cancelled", "pending"] and [x["is_current"] for x in a] == [False, True]
    assert a[0]["lease_epoch"] == 1  # 늦은 결과 거절(세대 +1)
    assert (a[1]["supersedes_task_id"], a[1]["retry_origin"], a[1]["retry_count"]) == (a[0]["id"], "user", 0)  # 입력 변경 — 한도 안 씀
    # 다른 칸 저장도 같은 모듈 전체를 새로 잰다
    _save(e, e["b1"], "body2", 1)
    assert len(_attempts(e, e["m1"])) == 3


# T4
def test_adopt_stores_measure_and_current(mjob, pinned):
    e = mjob
    _save(e, e["h1"], "one", 1)
    att = _attempts(e, e["m1"])[-1]["id"]
    out, _ = _run_measure(att, _measure_payload(e))
    assert out.status == "done"
    ms = _measures(e["m1"])
    assert len(ms) == 1 and ms[0]["task_id"] == att and ms[0]["complete"] and ms[0]["adoptable"]
    assert ms[0]["result"]["texts"]["headline"]["box_source"] == "system"
    assert ms[0]["result"]["images"][str(e["img"])]["status"] == "drawn"
    cur = _current(e["m1"])
    assert cur is not None and cur["task_id"] == att


# T5
def test_input_change_before_adoption_rejected(mjob, pinned):
    e = mjob
    _save(e, e["h1"], "one", 1)
    att = _attempts(e, e["m1"])[-1]["id"]
    _q("UPDATE aplus_text_slot SET text = 'changed', revision = revision + 1 WHERE id = :t", t=e["b1"])  # 지문에 든 값
    out, hid = _run_measure(att, _measure_payload(e))
    assert (out.status, out.error_code) == ("failed", "INPUT_CHANGED")
    assert _measures(e["m1"]) == []
    assert _q("SELECT state FROM task_handoff WHERE id = :h", h=hid)[0]["state"] == "rejected"
    # 이미지 칸 파일이 바뀌어도 같다
    _save(e, e["h1"], "two", 2)
    att2 = _attempts(e, e["m1"])[-1]["id"]
    _q("UPDATE aplus_image_slot SET crop_sha256 = :s WHERE id = :i", s="e" * 64, i=e["img"])
    out2, _ = _run_measure(att2, _measure_payload(e))
    assert (out2.status, out2.error_code) == ("failed", "INPUT_CHANGED")


# T6
def test_render_env_change_rejects_and_invalidates_current(mjob, pinned, monkeypatch):
    e = mjob
    _save(e, e["h1"], "one", 1)
    att = _attempts(e, e["m1"])[-1]["id"]
    assert _run_measure(att, _measure_payload(e))[0].status == "done" and _current(e["m1"]) is not None
    monkeypatch.setattr(html_render, "BUNDLE_ID", "fe-" + "b" * 40)
    assert _current(e["m1"]) is None  # 읽을 때 다시 만든 지문이 다르면 현재 측정이 아니다
    monkeypatch.setattr(html_render, "BUNDLE_ID", BUNDLE)
    _save(e, e["h1"], "two", 2)
    att2 = _attempts(e, e["m1"])[-1]["id"]
    monkeypatch.setattr(html_render, "CHROMIUM_VERSION", "160.0.0.0")
    out, _ = _run_measure(att2, _measure_payload(e))
    assert (out.status, out.error_code) == ("failed", "INPUT_CHANGED")


# T7
def test_deleted_card_state_rejected(mjob, pinned):
    e = mjob
    _save(e, e["h1"], "one", 1)
    att = _attempts(e, e["m1"])[-1]["id"]
    lease = execution.acquire(att, "t")
    hd = execution.register_handoff(lease, Envelope(outcome="done", target_count=1, input_fingerprint=lease.fingerprint,
                                                    payload=_measure_payload(e)))
    _q("UPDATE job SET content_removed_reason = 'deleted', content_removed_at = now() WHERE id = :j", j=e["job"])  # 실행 중단 전 엇갈림
    out = execution.adopt(hd["id"], lease)
    assert out.status == "failed" and out.error_code == "ADOPTION_REJECTED" and _measures(e["m1"]) == []


# T8
def test_module_not_in_current_result_rejected(mjob, pinned):
    e = mjob
    _save(e, e["h1"], "one", 1)
    att = _attempts(e, e["m1"])[-1]["id"]
    lease = execution.acquire(att, "t")
    hd = execution.register_handoff(lease, Envelope(outcome="done", target_count=1, input_fingerprint=lease.fingerprint,
                                                    payload=_measure_payload(e, image=False)))
    _q("DELETE FROM aplus_result WHERE job_id = :j", j=e["job"])  # 결과 판이 사라짐(모듈 CASCADE) — 시도 행은 남는다
    out = execution.adopt(hd["id"], lease)
    assert (out.status, out.error_code) == ("failed", "INPUT_CHANGED") and _measures(e["m1"]) == []


# T9
def test_seller_box_or_identity_mismatch_kept_but_not_adoptable(mjob, pinned):
    e = mjob
    seller = {"x": 10, "y": 10, "w": 300, "h": 50}
    _q("UPDATE aplus_text_slot SET layout_adjust = CAST(:a AS jsonb) WHERE id = :t",
       a=json.dumps(layout.dump(layout.LayoutState(user_box=seller))), t=e["h1"])
    _save(e, e["h1"], "one", 1)
    att = _attempts(e, e["m1"])[-1]["id"]
    out, _ = _run_measure(att, _measure_payload(e, box=BOX))  # 저장한 셀러 상자와 다르게 그림
    assert out.status == "done"
    ms = _measures(e["m1"])[-1]
    assert ms["complete"] and not ms["adoptable"] and ms["result"]["input_mismatches"] == ["seller_box:headline"]
    assert _current(e["m1"]) is None
    _save(e, e["h1"], "two", 2)
    att2 = _attempts(e, e["m1"])[-1]["id"]
    out2, _ = _run_measure(att2, _measure_payload(e, box=seller, ident={"specSha256": "x" * 64}))
    ms2 = _measures(e["m1"])[-1]
    assert out2.status == "done" and not ms2["complete"] and not ms2["adoptable"]
    assert "mismatch:spec_sha256" in ms2["result"]["identity_problems"] and _current(e["m1"]) is None
    # 측정 실패 칸(알 수 없는 status · inkOverflow 누락)은 정상으로 채우지 않는다 — DOM overflow 가 false 여도 넘침 없음으로 보지 않는다
    _save(e, e["h1"], "three", 3)
    att3 = _attempts(e, e["m1"])[-1]["id"]
    p = _measure_payload(e, box=seller)
    p["response"]["texts"][1]["status"] = "error"
    _run_measure(att3, p)
    ms3 = _measures(e["m1"])[-1]
    assert not ms3["complete"] and ms3["result"]["texts"]["body"]["reason"] == "measure_failed:status_invalid"
    assert ms3["result"]["texts"]["body"]["ink_overflow"] is None
    _save(e, e["h1"], "four", 4)
    p = _measure_payload(e, box=seller)
    del p["response"]["texts"][1]["inkOverflow"]
    _run_measure(_attempts(e, e["m1"])[-1]["id"], p)
    ms4 = _measures(e["m1"])[-1]
    assert not ms4["complete"] and ms4["result"]["texts"]["body"]["reason"] == "ink_overflow_missing" and _current(e["m1"]) is None


def test_empty_optional_text_and_flow_undecidable_are_adopted_without_fake_values(mjob, pinned):
    # 선택 칸 빈 문구(status empty · ink · 상자 null)는 정상 생략 · 쌓는 글 칸 judgeBox null 은 판정 불가(inkOverflow null — false 아님)
    e = mjob
    _q("UPDATE aplus_text_slot SET text = '' WHERE id = :t", t=e["b1"])
    _save(e, e["h1"], "one", 1)
    p = _measure_payload(e)
    p["response"]["texts"][1] = {"textSlotId": e["b1"], "fieldPath": "body", "status": "empty", "ink": None, "appliedBox": None,
                                 "judgeBox": None, "inkOverflow": None, "lineCount": 0, "domDelta": None}
    p["response"]["texts"][0].update(judgeBox=None, inkOverflow=None)
    out, _ = _run_measure(_attempts(e, e["m1"])[-1]["id"], p)
    ms = _measures(e["m1"])[-1]
    t = ms["result"]["texts"]
    assert out.status == "done" and ms["complete"] and ms["adoptable"]
    assert (t["body"]["reason"], t["body"]["applied_box"], t["body"]["judge_box"], t["body"]["ink_overflow"]) == ("empty", None, None, None)
    assert t["headline"]["measured"] and t["headline"]["ink_overflow"] is None and t["headline"]["ink_in_canvas"] is True


# T10
def test_failure_and_expiry_have_no_retry_and_are_hidden(mjob, pinned):
    from app.flows import downstream

    e = mjob
    _save(e, e["h1"], "one", 1)
    att = _attempts(e, e["m1"])[-1]["id"]
    fail = aplus_render.failure_from_fe({"ok": False, "reason": "font-not-ready", "detail": "700 없음", "fieldPath": "body"})
    out, _ = _run_measure(att, fail, outcome="failed")
    assert (out.status, out.error_code) == ("failed", "APLUS_RENDER_FONT_NOT_READY")
    err = _q("SELECT error_message FROM job_async_task WHERE id = :t", t=att)[0]["error_message"]
    assert "fieldPath body" in err  # 식별할 수 있는 칸을 남긴다
    a = _attempts(e, e["m1"])
    assert [x["status"] for x in a] == ["failed"] and _measures(e["m1"]) == []  # 자동 재시도 없음(결정 대기) · 행 없음
    # 만료 복구도 재계산하지 않는다
    _save(e, e["h1"], "two", 2)
    att2 = _attempts(e, e["m1"])[-1]["id"]
    assert execution.acquire(att2, "t") is not None
    _q("UPDATE job_async_task SET lease_expires_at = now() - interval '1 second' WHERE id = :t", t=att2)
    recovery.sweep()
    a = _attempts(e, e["m1"])
    assert a[-1]["id"] == att2 and a[-1]["status"] == "failed"  # LEASE_EXPIRED → 실패로 남음 · 새 시도 없음
    # JOB-08 분류에서 빠진다(판정은 failed · N4 작업에서만 — 시험에서 잠시 그 상태로)
    from app import db as app_db

    _q("UPDATE job SET status = 'failed', current_step = 'N4' WHERE id = :j", j=e["job"])
    db = app_db.SessionLocal()
    try:
        plan = downstream.job_retry_plan(db, e["job"])
    finally:
        db.close()
    _q("UPDATE job SET status = 'review', current_step = 'N5' WHERE id = :j", j=e["job"])
    assert plan["state"] == "ok"
    assert all(i["stage"] != "aplus_render" for k in ("retry", "fallback", "blocking", "unsupported") for i in plan[k])
    # 실패 보고에 오류 이름이 없으면 이름을 만들지 않는다(영구 거절 — 기본 코드)
    _save(e, e["h1"], "three", 3)
    out3, _ = _run_measure(_attempts(e, e["m1"])[-1]["id"], {"message": "x"}, outcome="failed")
    assert out3.error_code == "ADOPTION_REJECTED"
    # 확정의 진행 중 검사에 들지 않는다(③ P9 — 새 409 없음)
    _save(e, e["h1"], "four", 4)
    assert _attempts(e, e["m1"])[-1]["status"] == "pending"
    # 실제 작업 판 고정(분석 시작과 같은 함수) — 없으면 A+ 필수 칸 판정 근거 없음 409(A7 · 사용자 12-04)가 먼저 나와
    # 아래 진행 중 검사까지 가지 못한다(`pinned` 픽스처는 렌더 판 값만 바꾸고 job_aplus_pin 행은 만들지 않는다)
    from app.flows import aplus_pin

    with app_db.SessionLocal() as db:
        assert aplus_pin.pin_job(db, e["job"])
        db.commit()
    r = e["c"].post(f"/v1/jobs/{e['job']}/confirm", json={"acknowledgedWarnings": []})
    assert "판정 근거" not in r.text, r.text  # 판정 근거 409 에 막힌 것이 아니라 진행 중 검사 뒤까지 갔다
    assert "진행 중인 번역 재시도" not in r.text, r.text


def test_fe_request_shape_from_db(mjob, pinned):
    """FE AplusInternalRenderRequest(f4760ab) 모양 — 판 · 모듈 · 모든 글 칸(셀러 배치 포함) · 이미지 칸(쓰는 파일)."""
    from app import db as app_db

    e = mjob
    _q("UPDATE aplus_text_slot SET layout_adjust = CAST(:a AS jsonb) WHERE id = :t",
       a=json.dumps(layout.dump(layout.LayoutState(user_box={"x": 10, "y": 10, "w": 300, "h": 50}, user_scale=0.9))), t=e["h1"])
    db = app_db.SessionLocal()
    try:
        req = aplus_render.render_request(db, e["job"], e["m1"], PIN, lambda k: "https://img.test/" + k)
    finally:
        db.close()
    assert (req["moduleId"], req["canvas"], req["specSha256"], req["designVersion"], req["rendererVersion"]) == (
        e["m1"], {"width": 970, "height": 300}, PIN["spec_sha256"], PIN["design_version"], PIN["renderer_id"])
    assert (req["template"], req["layout"], req["mode"], req["mirror"]) == ("1A", "default", None, False)
    head = next(t for t in req["texts"] if t["textSlotId"] == e["h1"])
    assert (head["field"], head["itemIndex"], head["text"]) == ("headline", None, "h1")
    assert head["layoutAdjust"] == layout.layout_view(layout.parse(_q("SELECT layout_adjust FROM aplus_text_slot WHERE id = :t",
                                                                      t=e["h1"])[0]["layout_adjust"]))
    assert head["layoutAdjust"] is not None  # 셀러 배치를 넘긴다(null 고정 아님)
    img = req["images"][0]
    assert (img["imageSlotId"], img["field"], img["itemIndex"], img["sha256"], img["width"], img["height"], img["appliedFit"], img["cutout"]) == (
        e["img"], "image", None, "c" * 64, 40, 30, "cover", "none")
    assert img["url"] == f"https://img.test/aplus/job-{e['job']}/crop/{'c' * 64}.png"


def _img_slot(e, module, field, idx, path):
    sha = f"{module % 10}{(idx or 0) % 10}".ljust(64, "e")
    return _q("INSERT INTO aplus_image_slot (module_id, field, item_index, field_path, source_section_id, crop_bbox, ai_fit, cutout_requested, "
              "crop_source, crop_key, crop_sha256, crop_width, crop_height, cutout_status) VALUES (:m, :f, :i, :p, 1, CAST(:b AS jsonb), "
              "'contain', false, 'erased', :k, :s, 40, 30, 'none') RETURNING id", m=module, f=field, i=idx, p=path,
              k=f"aplus/job-{e['job']}/crop/{sha}.png", s=sha, b='{"x": 0, "y": 0, "w": 40, "h": 30}')[0]["id"]


def test_typeset_request_carries_own_module_image_paths(mjob, pinned):
    """N4 자동 조판 측정 요청 `images[{fieldPath}]`(12-05 사용자 지시 — 기존 입력 누락 연결 · 새 필드 없음):
    그 모듈에 저장된 이미지 칸 경로 전부 · 저장 순서(id) · 경로만(주소 · 크기 · 맞춤 없음) · 다른 모듈 칸은 섞이지 않는다 · 없으면 빈 목록.
    사진만 있는 항목(가운데 · 마지막)의 경로도 빠지지 않는다. N5 · N6 내부 렌더 요청(이미 이미지 칸을 보냄)과 같은 칸 목록이다.
    고정 입력(build_manifest)은 이미 이미지 칸을 담고 있어 이번 변경으로 지문 규칙은 그대로다(다른 모듈 칸이 생겨도 이 모듈 지문은 같다).
    BE 는 템플릿을 보지 않는다 — 항목 자리 조립은 FE 몫이다(FE 0142ae4 소스 하네스로 따로 대조)."""
    from app import db as app_db
    from app.flows import aplus_typeset_measure as tm

    e = mjob
    env = aplus_render.render_env()

    def read(m):
        db = app_db.SessionLocal()
        try:
            base = aplus_render.module_base(db, e["job"], m, PIN, env)
            render = aplus_render.render_request(db, e["job"], m, PIN, lambda k: "https://img.test/" + k)
            fp = aplus_render.fingerprint(aplus_render.build_manifest(db, e["job"], m, PIN, env))
            return base, render, fp
        finally:
            db.close()

    def render_paths(r):
        return tuple(i["field"] if i["itemIndex"] is None else f"items[{i['itemIndex']}].{i['field']}" for i in r["images"])

    b4, r4, _fp = read(e["m4"])  # 이미지 칸 없음
    assert b4.image_paths == () and tm.measure_request(b4, [], "k")["images"] == [] and r4["images"] == []
    b1, r1, fp1 = read(e["m1"])  # 이미지 칸 하나
    assert b1.image_paths == ("image",) == render_paths(r1)
    assert tm.measure_request(b1, [], "k")["images"] == [{"fieldPath": "image"}]

    # 여러 칸 · 사진만 있는 항목: items[0] 글 + 사진 · items[1] 사진만(가운데) · items[2] 글 + 사진 · items[3] 사진만(마지막)
    for i in (0, 2):
        _q("INSERT INTO aplus_text_slot (module_id, field, item_index, field_path, text, text_origin, revision) "
           "VALUES (:m, 'title', :i, :p, :t, 't-origin', 1)", m=e["m4"], i=i, p=f"items[{i}].title", t=f"T{i}")
    sids = [_img_slot(e, e["m4"], "image", i, f"items[{i}].image") for i in (0, 1, 2, 3)]
    b4, r4, _fp = read(e["m4"])
    want = ("items[0].image", "items[1].image", "items[2].image", "items[3].image")
    assert b4.image_paths == want == render_paths(r4) and [i["imageSlotId"] for i in r4["images"]] == sids
    assert tm.measure_request(b4, [], "k")["images"] == [{"fieldPath": p} for p in want]
    assert [t["fieldPath"] for t in tm.measure_request(b4, [], "k")["texts"]] == ["headline", "body", "items[0].title", "items[2].title"]
    b1b, _r, fp1b = read(e["m1"])
    assert b1b.image_paths == ("image",) and fp1b == fp1  # 다른 모듈 칸이 섞이지 않고 이 모듈 지문도 그대로다


def test_fe_response_checks_layout_adjust_fit_and_records(mjob, pinned):
    e = mjob
    _q("UPDATE aplus_text_slot SET layout_adjust = CAST(:a AS jsonb) WHERE id = :t",
       a=json.dumps(layout.dump(layout.LayoutState(user_scale=0.9))), t=e["b1"])
    _save(e, e["h1"], "one", 1)
    att = _attempts(e, e["m1"])[-1]["id"]
    p = _measure_payload(e)
    p["response"]["images"][0]["appliedFit"] = "contain"  # 넘긴 fit(cover)과 다르게 그림
    p["response"]["texts"][0]["judgeBox"] = {"x": 56, "y": 40, "w": 380, "h": 30}
    out, _ = _run_measure(att, p)
    ms = _measures(e["m1"])[-1]
    assert out.status == "done" and not ms["complete"]
    r = ms["result"]
    assert r["texts"]["body"]["reason"] == "measure_failed:layout_adjust_unverified"  # fontScale 적용을 확인할 값 없음 — 적용됐다고 보지 않음
    assert "applied_fit_invalid" in r["images"][str(e["img"])]["problems"] and f"applied_fit_not_input:{e['img']}" in r["fe"]["problems"]
    assert r["fe"]["judge_boxes"]["headline"] == {"x": 56, "y": 40, "w": 380, "h": 30}
    # fieldPath 가 서버 id 의 칸과 다르면 측정으로 받지 않는다 · 생략 사유는 기록
    _save(e, e["h1"], "two", 2)
    p = _measure_payload(e)
    p["response"]["texts"][0]["fieldPath"] = "body"
    p["response"]["images"][0] = {"imageSlotId": e["img"], "fieldPath": "image", "status": "omitted", "reason": "timeline_step",
                                 "box": None, "appliedFit": None, "naturalWidth": None, "naturalHeight": None}
    _run_measure(_attempts(e, e["m1"])[-1]["id"], p)
    r = _measures(e["m1"])[-1]["result"]
    assert r["texts"]["headline"]["reason"] == "measure_failed:field_path_mismatch"
    assert r["images"][str(e["img"])]["status"] == "omitted" and r["fe"]["omitted_reasons"][str(e["img"])] == "timeline_step"
    # 다른 모듈의 응답 → 구조 오류(영구 거절)
    _save(e, e["h1"], "three", 3)
    p = _measure_payload(e)
    p["response"]["moduleId"] = e["m4"]
    out, _ = _run_measure(_attempts(e, e["m1"])[-1]["id"], p)
    assert (out.status, out.error_code) == ("failed", "ADOPTION_REJECTED")


def test_exclude_restore_creates_no_attempt_and_keeps_current(mjob, pinned):
    e = mjob
    _save(e, e["h1"], "one", 1)
    att = _attempts(e, e["m1"])[-1]["id"]
    _run_measure(att, _measure_payload(e))
    assert e["c"].patch(f"/v1/jobs/{e['job']}/aplus/modules/{e['m1']}", json={"action": "exclude", "revision": 0}).status_code == 200
    assert e["c"].patch(f"/v1/jobs/{e['job']}/aplus/modules/{e['m1']}", json={"action": "restore", "revision": 1}).status_code == 200
    assert len(_attempts(e, e["m1"])) == 1  # 제외 · 복원은 시도를 만들지 않는다
    assert _current(e["m1"])["task_id"] == att  # bucket 은 지문 밖 — 복원 뒤 그대로 현재 측정
    # 제외 모듈의 슬롯 저장은 시도를 만든다
    e["c"].patch(f"/v1/jobs/{e['job']}/aplus/modules/{e['m1']}", json={"action": "exclude", "revision": 2})
    _save(e, e["h1"], "two", 2)
    assert len(_attempts(e, e["m1"])) == 2


# T11
def test_seller_scale_checked_with_fe_font_fields(mjob, pinned):
    """셀러 fontScale 칸은 FE baseFontSizePx · appliedFontSizePx 로 확인한다(FE 12-04 동의로 확정된 측정 비교 계약 — 현재 검증 판
    Chromium 159.0.8154.6 · FE 1f14e6e 한정, 렌더러 · Chromium 판이 바뀌면 재측정 필요). 응답 원값은 기록에 그대로 남는다."""
    e = mjob
    _q("UPDATE aplus_text_slot SET layout_adjust = CAST(:a AS jsonb) WHERE id = :t",
       a=json.dumps(layout.dump(layout.LayoutState(user_scale=0.9))), t=e["b1"])
    _save(e, e["h1"], "one", 1)
    p = _measure_payload(e)
    p["response"]["texts"][1].update(baseFontSizePx=16, appliedFontSizePx=14.4)
    out, _ = _run_measure(_attempts(e, e["m1"])[-1]["id"], p)
    ms = _measures(e["m1"])[-1]
    body = ms["result"]["texts"]["body"]
    assert out.status == "done" and ms["complete"] and ms["adoptable"] and _current(e["m1"]) is not None
    assert (body["seller_scale_matches"], body["base_font_size_px"], body["applied_font_size_px"]) == (True, 16, 14.4)
    assert ms["result"]["texts"]["headline"]["seller_scale_matches"] is None  # 배율 없는 칸은 확인 대상이 아니다
    # 배율이 적용되지 않은 응답 — 측정은 모였어도 입력 불일치(채택 불가)
    _save(e, e["h1"], "two", 2)
    p = _measure_payload(e)
    p["response"]["texts"][1].update(baseFontSizePx=16, appliedFontSizePx=16)
    _run_measure(_attempts(e, e["m1"])[-1]["id"], p)
    ms = _measures(e["m1"])[-1]
    assert ms["complete"] and not ms["adoptable"] and ms["result"]["input_mismatches"] == ["seller_scale:body"]
    assert _current(e["m1"]) is None
    # 옛 응답 모양(명시적 null) — 확인 불가 · 측정 실패
    _save(e, e["h1"], "three", 3)
    p = _measure_payload(e)
    p["response"]["texts"][1].update(baseFontSizePx=None, appliedFontSizePx=None)
    _run_measure(_attempts(e, e["m1"])[-1]["id"], p)
    ms = _measures(e["m1"])[-1]
    assert not ms["complete"] and ms["result"]["texts"]["body"]["reason"] == "measure_failed:layout_adjust_unverified"


# ── 측정 워커(run_aplus_render → execute_render) — 브라우저 세션 대역 ───────────────────────────────────────────────
def _real_crop(e, env, data=b"crop-bytes-1"):
    """모듈 이미지 칸이 쓰는 파일을 메모리 저장소에 두고 고정 sha256 을 그 바이트로 맞춘다(시도 생성 전에)."""
    from app.manifest import sha256_bytes

    key = _q("SELECT crop_key FROM aplus_image_slot WHERE id = :i", i=e["img"])[0]["crop_key"]
    env["store"].put(key, data)
    _q("UPDATE aplus_image_slot SET crop_sha256 = :s WHERE id = :i", s=sha256_bytes(data), i=e["img"])
    return key


def _task(att):
    return _q("SELECT status, error_code, error_message, dispatch_count, lease_epoch FROM job_async_task WHERE id = :t", t=att)[0]


# W1
def test_worker_measures_module_with_pinned_identity(mjob, pinned, env, html_render_session):
    from app.manifest import sha256_bytes

    e = mjob
    _real_crop(e, env)
    _save(e, e["h1"], "one", 1)
    att = _attempts(e, e["m1"])[-1]["id"]
    assert env["q"].drain()[0] == ("app.tasks.run_aplus_render", [att])
    assert _task(att)["status"] == "done"
    call = [c for c in html_render_session.calls if "aplus" in c][-1]
    assert call["expect"] == {"aplusDesignVersion": PIN["design_version"], "aplusDesignSha256": PIN["design_sha256"],
                              "aplusRendererVersion": PIN["renderer_id"], "aplusBundleId": BUNDLE}
    img = call["aplus"]["images"][0]
    assert img["url"].startswith(html_render.BG_PREFIX) and "aplus/" not in img["url"]  # 저장소 키 · 외부 주소를 넘기지 않는다
    assert sha256_bytes(call["images"][img["url"][len(html_render.BG_PREFIX):]]) == img["sha256"]
    ms = _measures(e["m1"])
    assert len(ms) == 1 and ms[0]["task_id"] == att and ms[0]["complete"] and ms[0]["adoptable"]
    assert _current(e["m1"])["task_id"] == att


# W2
def test_worker_fe_version_mismatch_fails_without_render(mjob, pinned, env, html_render_session):
    e = mjob
    _real_crop(e, env)
    html_render_session.aplus_mismatch = ["aplusDesignSha256", "designBytes"]
    _save(e, e["h1"], "one", 1)
    att = _attempts(e, e["m1"])[-1]["id"]
    env["q"].drain()
    t = _task(att)
    assert (t["status"], t["error_code"]) == ("failed", "APLUS_RENDER_VERSION_MISMATCH") and "aplusDesignSha256" in t["error_message"]
    assert _measures(e["m1"]) == [] and [x["status"] for x in _attempts(e, e["m1"])] == ["failed"]  # 자동 재시도 없음


# W3
def test_worker_fe_module_failure(mjob, pinned, env, html_render_session):
    e = mjob
    _real_crop(e, env)
    html_render_session.aplus_response = lambda req, expect: {"ok": False, "reason": "font-not-ready", "detail": "700 없음",
                                                              "fieldPath": "body"}
    _save(e, e["h1"], "one", 1)
    att = _attempts(e, e["m1"])[-1]["id"]
    env["q"].drain()
    t = _task(att)
    assert (t["status"], t["error_code"]) == ("failed", "APLUS_RENDER_FONT_NOT_READY") and "fieldPath body" in t["error_message"]
    assert _measures(e["m1"]) == []


# W4
def test_worker_rejects_changed_image_bytes(mjob, pinned, env, html_render_session):
    e = mjob
    key = _real_crop(e, env)
    _save(e, e["h1"], "one", 1)
    att = _attempts(e, e["m1"])[-1]["id"]
    env["store"].put(key, b"other-bytes")  # 같은 키의 내용이 바뀜 — 고정 sha256 과 다르다
    env["q"].drain()
    t = _task(att)
    assert (t["status"], t["error_code"]) == ("failed", "INPUT_CHANGED")
    assert not [c for c in html_render_session.calls if "aplus" in c] and _measures(e["m1"]) == []  # 그리지 않는다


# W5
def test_worker_defers_when_fe_not_ready(mjob, pinned, env, html_render_session):
    e = mjob
    _real_crop(e, env)
    html_render_session.aplus_not_ready = "FE A+ 내부 렌더 준비 안 됨"
    _save(e, e["h1"], "one", 1)
    att = _attempts(e, e["m1"])[-1]["id"]
    env["q"].drain()
    t = _task(att)
    assert (t["status"], t["error_code"], t["dispatch_count"], t["lease_epoch"]) == ("pending", None, 1, 0)  # 임대 · 실패 기록 없음
    assert not [c for c in html_render_session.calls if "aplus" in c] and _measures(e["m1"]) == []
