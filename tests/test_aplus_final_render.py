"""A+ 작업의 확정 → N6 최종 렌더(포함 모듈 단위) → 산출물 → 내보내기(content.csv · images).

브라우저 세션 대역(tests/html_render_fake.py — capture=True 면 성공 응답 뒤 970×300 PNG)으로 돌린다 — 실제 FE · Chromium 이 아니다.
작업 판 고정은 tests/test_aplus_render_measure.py 의 `pinned`(monkeypatch)를 쓴다. 표본 = 같은 파일의 `mjob`(모듈 2개: 1 = 글 칸 2 + 이미지 칸 1,
4 = 글 칸 1). CSV 헤더 8열 · 대표 줄 · 경로 · `;` · 파일명 규칙 = 합의(FE 12-04), 파일 단위 · 두 열 추가 = PM 확정 12-04.

F1 확정 → 포함 모듈마다 산출물 1건(모듈 순서 · 970×300 · deliverable_section 없음 · usage_type 열 기본값) → 저장 대기 → 저장
F1b FE A+ 경로 준비 전 → 최종 렌더는 기존대로 미룸(pending · 재시도 소모 없음) → 준비 뒤 같은 시도 완료
F2 제외 모듈은 그리지도 산출물에도 넣지 않는다
F3 모듈 하나 실패(FE 실패 응답) → 시도 실패(APLUS_RENDER_<reason>) · 산출물 0 · 인계 산출물 없음 · N6 오류 → FIN-01 재시도 성공
   (재시도 횟수 1 · 포함 모듈 전체 다시 그림)
F3b 부분 결과 채택 · 공개 없음(산출물 목록 빈 배열 · images 409) · 재시도 산출물 = 새 시도 인계 산출물만(앞 시도 부분 PNG 섞임 없음)
F3c 분류된 코드(FE reason · 판 불일치 · 렌더 판 고정 없음)는 시도 기록 · 공개 task errorCode 에 그대로
F3d 분류되지 않은 응답 · 예외 · 렌더 불가만 RENDER_UNEXPECTED (오류 분류 = 사용자 결정 12-04 — 새 코드 없음)
F4 FE 판 불일치(APLUS_RENDER_VERSION_MISMATCH) · 촬영 크기 불일치(RENDER_UNEXPECTED) → 모듈 실패(산출물 0)
F5 렌더 판 고정(디자인 · 렌더러)이 빈 작업 → 확정은 받고 N6 렌더 실패(INPUT_CHANGED · 산출물 0) → JOB-05 retryable=false ·
   FIN-01 409 RETRY_NOT_ALLOWED(같은 고정 입력으로는 성공할 수 없음 — retry_block_reason) → N5 복귀 가능
F5b 작업 판 고정 행 자체가 없음 → 확정 409 INVALID_STATE(reason 없음 — A7 필수 칸 판정 근거 없음) · 최종 렌더 시도 없음 · N5 그대로
   (A7 병합 뒤: 확정 시험은 `_confirm` 이 실제 판 고정(aplus_pin.pin_job)을 먼저 만든다 — `pinned` 픽스처는 렌더 판 값만 바꾼다)
F6 내보내기 csv 행 수 = 포함 모듈 텍스트 슬롯 수 · baked/ = 포함 모듈 수 · images/ = 포함 모듈 이미지 칸 파일(파일 단위 PM 확정 12-04)
F6b 최종 렌더 성공 전 · 실패 · 파일 누락이면 images 묶음 없음(409 기존 코드 · 아무것도 만들지 않음)
F7 결과 판 없는 작업 → 원본 분기(고정 입력 · content.csv 정본 열) — 원본 렌더 · 산출물 전체 회귀는 같은 실행의 기존 시험
F8 CSV 파일 열 — 헤더 8열 · 행 수 Σ max(슬롯 수, 1) · 텍스트 0개 모듈 대표 줄 · 값 빈 슬롯 = 보통 줄 · 사진 0 · 2개 · 제외 모듈 ·
   NN = displayOrder(빈 번호) · CSV 경로 집합 == ZIP baked/ · images/ 항목 집합(images.zip · export.zip) · 파일명 중복 없음 · 파일 누락 → 묶음 없음
"""
from __future__ import annotations

import csv
import io
import zipfile

import pytest
from PIL import Image

from app.flows import final, review_return
from tests.exec_db import requires_db
from tests.test_aplus_render_measure import _real_crop, mjob, pinned  # noqa: F401 — 픽스처 재사용
from tests.test_n1_job_contract import _q, dburl, env  # noqa: F401 — 픽스처 재사용

pytestmark = requires_db


def _finals(job):
    return _q("SELECT id, status, error_code, retry_count, input_manifest FROM job_async_task "
              "WHERE job_id = :j AND stage = 'final_render' ORDER BY id", j=job)


def _deliv(job):
    return _q("SELECT id, source_image_id, usage_type, image_url, render_status FROM deliverable WHERE job_id = :j ORDER BY id", j=job)


def _state(job):
    r = _q("SELECT status, current_step, user_facing_status FROM job WHERE id = :j", j=job)[0]
    return r["status"], r["current_step"], r["user_facing_status"]


def _pin_spec(job):
    """실제 작업 판 고정 행(분석 시작과 같은 함수) — A7: 없으면 확정이 필수 칸 판정 근거 없음 409. 이미 있으면 바꾸지 않는다."""
    from app import db as app_db
    from app.flows import aplus_pin

    with app_db.SessionLocal() as db:
        aplus_pin.pin_job(db, job)
        db.commit()


def _clear_render_pin(job):
    """판 고정 때 디자인 · 렌더러 배포 값이 없었던 작업(aplus_pin.supplied_render_pin None)과 같은 행 — 규격 판 고정만 있다."""
    _q("UPDATE job_aplus_pin SET design_version = NULL, design_sha256 = NULL, renderer_version = NULL WHERE job_id = :j", j=job)


def _confirm(e, env, pin=True):
    if pin:
        _pin_spec(e["job"])
    r = e["c"].post(f"/v1/jobs/{e['job']}/confirm", json={"acknowledgedWarnings": []})
    assert r.status_code == 200, r.text
    env["q"].drain()
    return r.json()


def _captures(session):
    """촬영한 모듈(성공 응답 뒤 촬영) 순서."""
    return [c["aplus"]["moduleId"] for c in session.calls if c.get("shot")]


def _rendered(session):
    """최종 렌더로 FE 에 요청한 모듈(capture=True) 순서."""
    return [c["aplus"]["moduleId"] for c in session.calls if c.get("capture")]


def _handoff_arts(att):
    return _q("SELECT a.part_key FROM task_artifact a JOIN task_handoff h ON h.id = a.handoff_id WHERE h.task_id = :t", t=att)


# F1
def test_confirm_renders_each_include_module_into_deliverable(mjob, pinned, env, html_render_session):
    e = mjob
    _real_crop(e, env)
    _confirm(e, env)
    (att,) = _finals(e["job"])
    assert att["status"] == "done"
    assert [x["module_id"] for x in att["input_manifest"]["modules"]] == [e["m1"], e["m4"]]
    assert _captures(html_render_session) == [e["m1"], e["m4"]]  # 모듈마다 FE 렌더 + 촬영(순서 = position)
    d = _deliv(e["job"])
    assert len(d) == 2 and all(r["render_status"] == "done" and r["source_image_id"] is None for r in d)
    assert {r["usage_type"] for r in d} == {"detail"}  # 열 기본값 그대로(새 값 없음)
    for r in d:
        with Image.open(io.BytesIO(env["store"].get(r["image_url"]))) as im:
            assert im.size == (970, 300)
    assert _q("SELECT count(*) AS n FROM deliverable_section ds JOIN deliverable d ON d.id = ds.deliverable_id WHERE d.job_id = :j",
              j=e["job"])[0]["n"] == 0
    assert _state(e["job"]) == ("review", "N6", "awaiting_save")
    assert e["c"].post(f"/v1/jobs/{e['job']}/save").status_code == 200


# F1b
def test_fe_not_ready_defers_aplus_final_render_unchanged(mjob, pinned, env, html_render_session):
    """FE A+ 내부 경로 준비 전이면 N6 A+ 최종 렌더는 기존대로 미룬다(pending · 실패 · 재시도 소모 · 렌더 없음) — 준비 뒤 같은 시도가 끝난다.
    N4 자동 조판 시도만 미루지 않는다(사용자 결정 12-04 — tests/test_aplus_flow.py F2g)."""
    from app import tasks

    e = mjob
    _real_crop(e, env)
    html_render_session.aplus_not_ready = "FE A+ 경로 응답 503(시험)"
    _confirm(e, env)
    (att,) = _finals(e["job"])
    assert (att["status"], att["error_code"], att["retry_count"]) == ("pending", None, 0)
    assert _rendered(html_render_session) == [] and _deliv(e["job"]) == []
    assert _q("SELECT count(*) AS n FROM task_handoff WHERE task_id = :t", t=att["id"])[0]["n"] == 0
    html_render_session.aplus_not_ready = None
    tasks.run_render(att["id"])
    env["q"].drain()
    (done,) = _finals(e["job"])
    assert (done["id"], done["status"], done["retry_count"]) == (att["id"], "done", 0)
    assert _rendered(html_render_session) == [e["m1"], e["m4"]]


# F2
def test_excluded_module_is_not_rendered_or_delivered(mjob, pinned, env, html_render_session):
    e = mjob
    _real_crop(e, env)
    assert e["c"].patch(f"/v1/jobs/{e['job']}/aplus/modules/{e['m4']}", json={"action": "exclude", "revision": 0}).status_code == 200
    _confirm(e, env)
    assert _finals(e["job"])[-1]["status"] == "done"
    assert _captures(html_render_session) == [e["m1"]]
    assert len(_deliv(e["job"])) == 1


# F3
def test_one_module_failure_fails_attempt_without_deliverable_then_retry(mjob, pinned, env, html_render_session):
    from tests.html_render_fake import aplus_echo_response

    e = mjob
    _real_crop(e, env)
    bad = e["m4"]
    html_render_session.aplus_response = lambda req, expect: (
        {"ok": False, "reason": "font-not-ready", "detail": "700 없음", "fieldPath": "body"} if req["moduleId"] == bad
        else aplus_echo_response(req, expect))
    _confirm(e, env)
    att = _finals(e["job"])[-1]
    # FE 모듈 실패는 A+ 측정과 같은 분류(aplus_render.failure_from_fe — APLUS_RENDER_<reason>) 그대로(사용자 결정 12-04 — RENDER_UNEXPECTED 로 덮지 않음)
    assert (att["status"], att["error_code"]) == ("failed", "APLUS_RENDER_FONT_NOT_READY")
    assert _rendered(html_render_session) == [e["m1"], bad]  # 모듈 실패는 다음 모듈을 막지 않는다(전체 실패 기록용)
    assert _captures(html_render_session) == [e["m1"]]  # 실패 모듈은 촬영하지 않는다(성공 응답 뒤에만)
    assert _handoff_arts(att["id"]) == [] and _deliv(e["job"]) == []  # 부분 산출물 없음
    h = _q("SELECT state, outcome, payload FROM task_handoff WHERE task_id = :t", t=att["id"])[0]
    assert (h["state"], h["outcome"]) == ("adopted", "failed")
    assert [(f["module_id"], f["code"]) for f in h["payload"]["failed_modules"]] == [(bad, "APLUS_RENDER_FONT_NOT_READY")]
    assert h["payload"]["done_modules"] == [e["m1"]]
    assert _state(e["job"]) == ("failed", "N6", "failed") and len(_finals(e["job"])) == 1  # 자동 재시도 없음(재시도 불가 기록)
    assert e["c"].post(f"/v1/jobs/{e['job']}/save").status_code == 409
    assert _public_task(e, att["id"])["retryable"] is True  # JOB-05 = FIN-01 판정(같은 사례 — FE [다시 시도] 보임 · 202)
    html_render_session.aplus_response = None
    r = e["c"].post(f"/v1/jobs/{e['job']}/render")  # FIN-01 [다시 시도] — 같은 실행 · 누적 한도
    assert r.status_code == 202, r.text
    env["q"].drain()
    att2 = _finals(e["job"])[-1]
    assert (att2["status"], att2["retry_count"]) == ("done", 1)
    assert len(_deliv(e["job"])) == 2 and _state(e["job"]) == ("review", "N6", "awaiting_save")
    # 재시도 = 포함 모듈 전체를 다시 그림(앞 시도에서 성공한 m1 도 다시 — 사용자 결정 12-04)
    assert _captures(html_render_session) == [e["m1"], e["m1"], bad]


def _art_keys(att):
    return {a["verified_key"] or (a["source_ref"] or {})["key"] for a in _q(
        "SELECT a.verified_key, a.source_ref FROM task_artifact a JOIN task_handoff h ON h.id = a.handoff_id WHERE h.task_id = :t", t=att)}


def _public_task(e, att):
    r = e["c"].get(f"/v1/jobs/{e['job']}/tasks")
    assert r.status_code == 200, r.text
    (item,) = [i for i in r.json()["items"] if i["taskId"] == att]
    return item


# F3b — 모듈 하나 실패: 부분 결과를 채택 · 공개하지 않고, 앞 시도의 부분 PNG 가 다음 시도 결과에 섞이지 않는다(사용자 결정 12-04)
def test_partial_module_results_never_adopted_published_or_mixed_into_retry(mjob, pinned, env, html_render_session):
    from tests.html_render_fake import aplus_echo_response

    e = mjob
    _real_crop(e, env)
    bad = e["m4"]
    html_render_session.aplus_response = lambda req, expect: (
        {"ok": False, "reason": "glyph-fallback", "detail": "x"} if req["moduleId"] == bad else aplus_echo_response(req, expect))
    objs_before = set(env["store"].objects)
    _confirm(e, env)
    att = _finals(e["job"])[-1]
    assert att["status"] == "failed" and _captures(html_render_session) == [e["m1"]]  # m1 은 그려졌지만
    # 채택 없음 — 산출물 0 · 인계 산출물 0 · 저장소에 새 렌더 객체 없음(성공 모듈 PNG 도 올리지 않음)
    assert _deliv(e["job"]) == [] and _art_keys(att["id"]) == set()
    assert not [k for k in set(env["store"].objects) - objs_before if "render" in k or k.endswith(".png")]
    # 공개 없음 — 산출물 목록 빈 배열 · images 내보내기 409(아무것도 만들지 않음)
    r = e["c"].get(f"/v1/jobs/{e['job']}/deliverables")
    assert r.status_code == 200 and r.json()["deliverables"] == []
    r = e["c"].post(f"/v1/jobs/{e['job']}/export", json={"components": ["images"]})
    assert r.status_code == 409 and r.json()["error"]["code"] == "INVALID_STATE"
    # 재시도 성공 — 산출물은 새 시도의 인계 산출물만(포함 모듈 수와 같음)
    html_render_session.aplus_response = None
    assert e["c"].post(f"/v1/jobs/{e['job']}/render").status_code == 202
    env["q"].drain()
    att2 = _finals(e["job"])[-1]
    assert att2["id"] != att["id"] and att2["status"] == "done"
    keys2 = _art_keys(att2["id"])
    d = _deliv(e["job"])
    assert len(keys2) == len(d) == 2 and {r["image_url"] for r in d} == keys2
    assert _art_keys(att["id"]) == set()  # 앞 시도 몫은 여전히 없음
    r = e["c"].get(f"/v1/jobs/{e['job']}/deliverables")
    assert len(r.json()["deliverables"]) == 2


# F3c — 분류된 오류 코드는 시도 기록(job_async_task.error_code)과 공개 오류(/v1/jobs/{id}/tasks errorCode)에 그대로 남는다
@pytest.mark.parametrize("case, code", [
    ("fe-reason", "APLUS_RENDER_TIMEOUT"),  # FE reason → A+ 측정과 같은 이름
    ("version-mismatch", "APLUS_RENDER_VERSION_MISMATCH"),
    ("no-render-pin", "INPUT_CHANGED"),  # 규격 판 고정은 있고(A7 통과) 디자인 · 렌더러 판이 빔
])
def test_classified_code_kept_in_attempt_and_public_task(case, code, request, mjob, env, html_render_session):
    e = mjob
    if case != "no-render-pin":
        request.getfixturevalue("pinned")
        _real_crop(e, env)
    else:
        _pin_spec(e["job"])
        _clear_render_pin(e["job"])
    if case == "fe-reason":
        html_render_session.aplus_response = lambda req, expect: {"ok": False, "reason": "timeout", "detail": "d"}
    elif case == "version-mismatch":
        html_render_session.aplus_mismatch = ["aplusRendererVersion"]
    _confirm(e, env)
    att = _finals(e["job"])[-1]
    assert (att["status"], att["error_code"]) == ("failed", code)
    item = _public_task(e, att["id"])
    assert (item["status"], item["errorCode"]) == ("failed", code)
    assert _deliv(e["job"]) == []


# F3d — 분류되지 않은 응답 · 예외만 RENDER_UNEXPECTED
@pytest.mark.parametrize("case", ["exception", "no-reason", "module-id", "render-unavailable"])
def test_only_unclassified_failures_become_render_unexpected(case, mjob, pinned, env, html_render_session):
    from app import html_render
    from tests.html_render_fake import aplus_echo_response

    e = mjob
    _real_crop(e, env)
    if case == "exception":  # 렌더 호출 중 알 수 없는 예외
        html_render_session.fail_with = RuntimeError("boom")
    elif case == "no-reason":  # FE 실패 응답인데 reason 없음
        html_render_session.aplus_response = lambda req, expect: {"ok": False}
    elif case == "module-id":  # 성공 응답의 모듈이 요청과 다름
        html_render_session.aplus_response = lambda req, expect: {**aplus_echo_response(req, expect), "moduleId": -1}
    else:  # 렌더 환경은 준비됐는데 이 모듈만 그릴 수 없음 — 원본 섹션 렌더와 같은 분류
        html_render_session.fail_with = html_render.RenderUnavailable("page crashed")
    _confirm(e, env)
    att = _finals(e["job"])[-1]
    assert (att["status"], att["error_code"]) == ("failed", "RENDER_UNEXPECTED")
    assert _public_task(e, att["id"])["errorCode"] == "RENDER_UNEXPECTED"
    assert _deliv(e["job"]) == [] and _art_keys(att["id"]) == set()


# F4
def test_fe_version_mismatch_or_wrong_capture_size_fails_module(mjob, pinned, env, html_render_session):
    e = mjob
    _real_crop(e, env)
    html_render_session.aplus_mismatch = ["aplusDesignSha256"]
    _confirm(e, env)
    att = _finals(e["job"])[-1]
    assert (att["status"], att["error_code"]) == ("failed", "APLUS_RENDER_VERSION_MISMATCH") and _deliv(e["job"]) == []  # 측정과 같은 이름
    assert _captures(html_render_session) == []
    html_render_session.aplus_mismatch = None
    html_render_session.aplus_shot_size = (970, 301)
    assert e["c"].post(f"/v1/jobs/{e['job']}/render").status_code == 202
    env["q"].drain()
    att2 = _finals(e["job"])[-1]
    assert (att2["status"], att2["error_code"]) == ("failed", "RENDER_UNEXPECTED") and _deliv(e["job"]) == []  # 원본 촬영 크기 불일치와 같은 분류


# F5 — 규격 판 고정은 있어(A7 판정 근거 있음) 확정은 받고, 디자인 · 렌더러 판이 비어 실행이 INPUT_CHANGED 로 끝난다
def test_no_render_pin_confirm_accepted_then_n6_failure_and_return(mjob, env, html_render_session):
    e = mjob
    _pin_spec(e["job"])
    _clear_render_pin(e["job"])
    _confirm(e, env)  # 렌더 판 고정 없음 — 확정에서 새 409 를 만들지 않는다
    att = _finals(e["job"])[-1]
    assert att["input_manifest"]["pinned"] is None and all(x["input"] is None for x in att["input_manifest"]["modules"])
    assert (att["status"], att["error_code"]) == ("failed", "INPUT_CHANGED")  # A+ 측정 워커의 판 고정 없음과 같은 분류
    assert _captures(html_render_session) == [] and _deliv(e["job"]) == [] and _state(e["job"]) == ("failed", "N6", "failed")
    # 같은 고정 입력(판 고정 없음)으로는 성공할 수 없다 → JOB-05 retryable=false(FE [다시 시도] 없음) · FIN-01 409 · 새 시도 · 횟수 없음
    assert _public_task(e, att["id"])["retryable"] is False
    r = e["c"].post(f"/v1/jobs/{e['job']}/render")
    assert r.status_code == 409 and r.json()["error"]["code"] == "RETRY_NOT_ALLOWED", r.text
    assert [(a["id"], a["retry_count"]) for a in _finals(e["job"])] == [(att["id"], 0)]
    from app import db as app_db

    db = app_db.SessionLocal()
    try:
        review_return.return_to_review(db, e["job"], e["seller"])
    finally:
        db.close()
    assert _state(e["job"])[:2] == ("review", "N5")


# F5b — 작업 판 고정 행 자체가 없음: A7(필수 칸 판정 근거 없음)이 확정을 먼저 막는다 — 최종 렌더 시도 없음
def test_no_job_pin_row_confirm_rejected_before_final_render(mjob, env, html_render_session):
    from tests.test_aplus_result_contract import _err

    e = mjob
    before = _state(e["job"])
    r = e["c"].post(f"/v1/jobs/{e['job']}/confirm", json={"acknowledgedWarnings": []})
    assert r.status_code == 409, r.text
    err = _err(r)
    assert err["code"] == "INVALID_STATE" and "reason" not in (err.get("details") or {})
    env["q"].drain()
    assert _finals(e["job"]) == [] and _deliv(e["job"]) == [] and _state(e["job"]) == before
    assert not [c for c in html_render_session.calls if c.get("capture")]


def _export(e, env, comps):
    r = e["c"].post(f"/v1/jobs/{e['job']}/export", json={"components": comps})
    assert r.status_code == 201, r.text
    key = _q("SELECT file_url FROM export_artifact WHERE id = :a", a=r.json()["artifactId"])[0]["file_url"]
    return r.json(), env["store"].get(key)


def _slots(e, modules):
    return sorted(r["id"] for r in _q("SELECT id FROM aplus_text_slot WHERE module_id = ANY(:m)", m=list(modules)))


# F6
@pytest.mark.parametrize("exclude_m4", [False, True])
def test_export_csv_one_row_per_include_text_slot_and_module_images(mjob, pinned, env, exclude_m4):
    e = mjob
    _real_crop(e, env)
    if exclude_m4:
        e["c"].patch(f"/v1/jobs/{e['job']}/aplus/modules/{e['m4']}", json={"action": "exclude", "revision": 0})
    _confirm(e, env)
    include = [e["m1"]] if exclude_m4 else [e["m1"], e["m4"]]
    out, data = _export(e, env, ["content.csv", "images"])
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        names = z.namelist()
        csv_name = next(n for n in names if n.endswith(".csv"))
        rows = list(csv.reader(io.StringIO(z.read(csv_name).decode("utf-8-sig"))))
        baked = [z.read(n) for n in names if n.startswith("baked/")]  # 폴더 이름 = PM A6(정해짐) · 파일 이름 규칙은 F8 에서 본다
        slot_files = [z.read(n) for n in names if n.startswith("images/")]
    body = rows[1:]
    assert out["rows"] == len(body) == len(_slots(e, include))  # 한 줄 = 포함 모듈 텍스트 슬롯 하나
    # 값으로 포함 · 순서를 본다(어느 열이든 슬롯 id · 모듈 id 가 들어 있음)
    slot_ids = set(_slots(e, include))
    assert {int(c) for r in body for c in r if c.isdigit() and int(c) in slot_ids} == slot_ids
    assert not any(str(sid) in r for r in body for sid in _slots(e, [e["m4"]]) if exclude_m4)
    # PM 확정 12-04: baked = 포함 모듈 수만큼 970×300 한 장씩 · images = 포함 모듈 이미지 칸 파일 그대로(크기 변환 없음)
    assert len(baked) == len(_deliv(e["job"])) == len(include)
    for b in baked:
        with Image.open(io.BytesIO(b)) as im:
            assert im.size == (970, 300)
    assert slot_files == [b"crop-bytes-1"]  # m1 의 이미지 칸 하나(m4 는 이미지 칸 없음) — 바이트 그대로


def test_aplus_images_bundle_not_made_unless_render_succeeded_and_files_complete(mjob, pinned, env, html_render_session):
    e = mjob
    key = _real_crop(e, env)

    def arts():
        return _q("SELECT count(*) AS n FROM export_artifact WHERE job_id = :j", j=e["job"])[0]["n"]

    r = e["c"].post(f"/v1/jobs/{e['job']}/export", json={"components": ["images"]})  # 확정 전(N5) — 최종 렌더 산출물 없음
    assert r.status_code == 409 and r.json()["error"]["code"] == "INVALID_STATE" and arts() == 0
    assert e["c"].post(f"/v1/jobs/{e['job']}/export", json={"components": ["content.csv"]}).status_code == 201  # csv 만은 그대로
    html_render_session.aplus_mismatch = ["aplusDesignSha256"]
    _confirm(e, env)  # 최종 렌더 실패 → 묶음 없음
    before = arts()
    r = e["c"].post(f"/v1/jobs/{e['job']}/export", json={"components": ["content.csv", "images"]})
    assert r.status_code == 409 and arts() == before  # csv 도 만들지 않는다(판정이 업로드 · 기록보다 먼저)
    html_render_session.aplus_mismatch = None
    assert e["c"].post(f"/v1/jobs/{e['job']}/render").status_code == 202
    env["q"].drain()
    assert e["c"].post(f"/v1/jobs/{e['job']}/export", json={"components": ["images"]}).status_code == 201
    env["store"].objects.pop(key)  # 이미지 칸 파일이 사라짐 — 불완전한 묶음을 만들지 않는다
    before = arts()
    r = e["c"].post(f"/v1/jobs/{e['job']}/export", json={"components": ["images"]})
    assert r.status_code == 409 and arts() == before


# F7 — 원본 작업의 확정 · 최종 렌더 · 산출물 전체 회귀는 기존 시험(test_n6_partial_render · test_first_download_complete ·
# test_block_layout_adjust 등)이 같은 실행에서 본다. 여기서는 결과 판이 없으면 원본 분기로 가는지만 본다.
def test_job_without_aplus_result_uses_original_paths(mjob, env, html_render_session):
    from app import db as app_db
    from app.execution import AdoptionRejected

    e = mjob
    _q("DELETE FROM aplus_result WHERE job_id = :j", j=e["job"])
    db = app_db.SessionLocal()
    try:
        assert final.is_aplus_job(db, e["job"]) is False
        try:
            m = final._final_inputs(db, e["job"])  # 원본 경로(섹션 렌더 입력)
            assert "sections" in m and "kind" not in m and "modules" not in m
        except AdoptionRejected as ex:  # 표본에 미리보기 입력이 없으면 원본 경로의 기존 거절
            assert ex.code == "INPUT_MISSING"
    finally:
        db.close()
    _, data = _export(e, env, ["content.csv"])
    rows = list(csv.reader(io.StringIO(data.decode("utf-8-sig"))))
    assert rows[0] == ["sectionId", "blockOrder", "role", "sourceKo", "trans1", "layout_x", "layout_y", "layout_w", "layout_h",
                       "font_scale"]  # 원본 정본 열(docs/openapi.yaml exportCreate) 그대로
    assert not [c for c in html_render_session.calls if "aplus" in c]


# ── CSV 파일 열(bakedFile · imageFiles — 두 열 추가 · 텍스트 없는 포함 모듈 행 = PM 확정 12-04 · 헤더 · 구분자 · 경로 · 파일명 = 합의 FE 12-04) ──
def _add_image_slot(e, env, module, field_path, item_index, data):
    from app.manifest import sha256_bytes

    sha = sha256_bytes(data)
    key = f"aplus/job-{e['job']}/crop/{sha}.png"
    env["store"].put(key, data)
    return _q("INSERT INTO aplus_image_slot (module_id, field, item_index, field_path, source_section_id, crop_bbox, ai_fit, "
              "cutout_requested, crop_source, crop_key, crop_sha256, crop_width, crop_height, cutout_status) VALUES (:m, 'image', :ix, :p, 1, "
              "CAST(:b AS jsonb), 'cover', false, 'erased', :k, :s, 40, 30, 'none') RETURNING id",
              m=module, ix=item_index, p=field_path, k=key, s=sha, b='{"x": 0, "y": 0, "w": 40, "h": 30}')[0]["id"]


def _add_module(rid, position, bucket, template="1A"):
    return _q("INSERT INTO aplus_module (result_id, position, state, template, layout, mode, mirror, bucket) "
              "VALUES (:r, :p, 't-state', :t, 'default', NULL, false, :b) RETURNING id", r=rid, p=position, b=bucket, t=template)[0]["id"]


@pytest.fixture
def files_job(mjob, pinned, env):
    """m1 = 글 칸 2 · 이미지 칸 2(image · items[0].image) / m4 = 글 칸 2(필수 headline · 선택 칸 body 빈 문구) · 이미지 0 /
    m5 = 제외(글 칸 1 · 이미지 1) / m6 = 포함 · 글 칸 0 · 이미지 1 — 모듈 필수 글 칸이 없는 2B(항목 0개라 항목 필수 칸도 없음).
    포함 모듈은 고정 규격의 필수 글 칸 행을 가져야 확정된다(B-1) — 글 칸 0개 모듈은 필수 글 칸 없는 템플릿으로 둔다."""
    e = mjob
    _real_crop(e, env)
    _add_image_slot(e, env, e["m1"], "items[0].image", 0, b"crop-bytes-2")
    rid = _q("SELECT result_id FROM aplus_module WHERE id = :m", m=e["m1"])[0]["result_id"]
    m5 = _add_module(rid, 5, "exclude")
    _q("INSERT INTO aplus_text_slot (module_id, field, item_index, field_path, text, text_origin, source_block_ids, revision) "
       "VALUES (:m, 'headline', NULL, 'headline', 'h5', 't-origin', '{}', 1)", m=m5)
    _add_image_slot(e, env, m5, "image", None, b"crop-bytes-excluded")
    m6 = _add_module(rid, 6, "include", template="2B")
    _add_image_slot(e, env, m6, "image", None, b"crop-bytes-6")
    empty_slot = _q("SELECT id FROM aplus_text_slot WHERE module_id = :m AND field = 'body'", m=e["m4"])[0]["id"]
    _q("UPDATE aplus_text_slot SET text = '' WHERE id = :t", t=empty_slot)  # 선택 칸 빈 문구(시험 표본 — 필수 여부는 보지 않는다)
    _confirm(e, env)
    assert _finals(e["job"])[-1]["status"] == "done"
    return {**e, "m5": m5, "m6": m6, "empty_slot": empty_slot}


def test_csv_file_columns_rows_and_zip_entries_both_ways(files_job, env):
    e = files_job
    _, zdata = _export(e, env, ["content.csv", "images"])  # export.zip
    _, idata = _export(e, env, ["images"])  # images.zip
    with zipfile.ZipFile(io.BytesIO(zdata)) as z:
        znames = z.namelist()
        rows = list(csv.reader(io.StringIO(z.read("content.csv").decode("utf-8-sig"))))
        zbytes = {n: z.read(n) for n in znames}
    with zipfile.ZipFile(io.BytesIO(idata)) as z:
        inames = z.namelist()
    head, body = rows[0], rows[1:]
    assert head == ["displayOrder", "moduleId", "template", "textSlotId", "fieldPath", "text", "bakedFile", "imageFiles"]  # 합의(FE 12-04)
    c = {k: head.index(k) for k in ("moduleId", "textSlotId", "fieldPath", "text", "bakedFile", "imageFiles")}
    include = [e["m1"], e["m4"], e["m6"]]
    slot_n = {m: _q("SELECT count(*) AS n FROM aplus_text_slot WHERE module_id = :m", m=m)[0]["n"] for m in include}
    assert len(body) == sum(max(n, 1) for n in slot_n.values())  # 행 수 = Σ max(슬롯 수, 1)
    by_mod: dict[str, list[list[str]]] = {}
    for r in body:
        by_mod.setdefault(r[c["moduleId"]], []).append(r)
    assert set(by_mod) == {str(m) for m in include}  # 제외 모듈(m5) 행 없음
    for rs in by_mod.values():  # 같은 모듈 줄은 같은 파일 값
        assert len({(r[c["bakedFile"]], r[c["imageFiles"]]) for r in rs}) == 1
    (rep,) = by_mod[str(e["m6"])]  # 텍스트 0개 모듈 = 대표 행 1개
    assert (rep[c["textSlotId"]], rep[c["fieldPath"]], rep[c["text"]]) == ("", "", "")
    # NN = displayOrder 그대로 — m5(displayOrder 3)가 제외라 m6 은 04(빈 번호 03)
    assert (rep[c["bakedFile"]], rep[c["imageFiles"]]) == ("baked/module_04.png", "images/module_04_image_crop.png")
    (m4,) = [r for r in by_mod[str(e["m4"])] if r[c["textSlotId"]] == str(e["empty_slot"])]  # 슬롯 있는 빈 문구 = 그 슬롯의 정상 행(대표 행과 구분)
    assert m4[c["text"]] == "" and m4[c["fieldPath"]] == "body" and len(by_mod[str(e["m4"])]) == 2  # headline 행 + 빈 body 행
    assert m4[c["imageFiles"]] == ""  # 이미지 0개 모듈 = 빈칸
    m1_images = by_mod[str(e["m1"])][0][c["imageFiles"]].split(";")
    assert len(m1_images) == 2 and m1_images[1] == "images/module_01_items-0-image_crop.png"  # 칸 id 순서 · 칸 이름 규칙(합의 FE 12-04)
    assert sorted(zbytes[p] for p in m1_images) == [b"crop-bytes-1", b"crop-bytes-2"]  # 실제 사용 파일 그대로
    # 고유 경로 집합 기준 — 같은 모듈의 여러 텍스트 행에 같은 경로가 반복되는 것은 정상
    refs = {r[c["bakedFile"]] for r in body} | {p for r in body for p in r[c["imageFiles"]].split(";") if p}
    per_module = [(rs[0][c["bakedFile"]], *[p for p in rs[0][c["imageFiles"]].split(";") if p]) for rs in by_mod.values()]
    flat = [p for paths in per_module for p in paths]
    assert len(flat) == len(set(flat))  # 서로 다른 모듈 · 칸의 파일 이름이 겹치지 않는다
    for names in (znames, inames):  # images.zip · export.zip 같은 경로
        files = {n for n in names if n.startswith(("baked/", "images/"))}
        assert refs == files  # CSV 경로 집합 == ZIP 의 baked/ · images/ 항목 집합
        assert len(names) == len(set(names))  # ZIP 항목 이름 중복 없음
    assert {n for n in znames if n.startswith(("baked/", "images/"))} == set(inames)
    assert len([n for n in inames if n.startswith("baked/")]) == len(include)  # 텍스트 없는 모듈도 baked 한 장
    assert b"crop-bytes-excluded" not in zbytes.values()  # 제외 모듈 파일 없음


def test_missing_slot_file_means_no_bundle(files_job, env):
    e = files_job
    key = _q("SELECT crop_key FROM aplus_image_slot WHERE module_id = :m", m=e["m6"])[0]["crop_key"]
    env["store"].objects.pop(key)
    n = _q("SELECT count(*) AS n FROM export_artifact WHERE job_id = :j", j=e["job"])[0]["n"]
    r = e["c"].post(f"/v1/jobs/{e['job']}/export", json={"components": ["content.csv", "images"]})
    assert r.status_code == 409 and _q("SELECT count(*) AS n FROM export_artifact WHERE job_id = :j", j=e["job"])[0]["n"] == n
