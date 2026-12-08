"""A+ 생성 단계 실행 연결(app/flows/aplus_flow.py) — 분석 시작 판 고정 → N3 proceed → 원본 N4 → A+ 5단계 → 결과 판 · 이미지 칸 → N5.

실제 PostgreSQL · 메모리 저장소 · 큐 대역(QueueDispatcher — 실제 app.tasks 태스크를 부른다). AI 단계는 대역(`aplus_flow.adapter` 교체)이고
대역은 받은 입력을 기록한다 — 대역 성공은 실제 AI 통합 성공이 아니다. 결과 판 값은 실행 연결의 정책(`aplus_flow.RESULT_VALUES` — ③ A9)
그대로다. 측정 렌더는 브라우저 세션 대역(tests/html_render_fake.py — 흐름 시험용 근사 응답)이다.

F1 A+ 작업: 판 고정(규격 바이트) · 단계 순서 · 단계 입력(포함 섹션 · 구성 재료 블록 · 규제 행 · 재검사 출처 · 지운 섹션 이미지) ·
   섹션 라벨 → Section.category · 결과 판 + 이미지 칸 · A9 값(ok · compressed · no_material) · N5 · 판 값 배포 없음 → Job.aplus null ·
   측정 시도 없음
F2 배포 값(PIXLATE_APLUS_* 셋)으로 판 고정 → 결과 판 채택 때 모듈 조판 시도 → cpu 큐 run_aplus_render(FE 측정 대역 · 실제 AI
   adjust_module) → 채택에서 system 저장 → 적용 후 측정 시도 → 측정 저장 → N5(적용 후 측정 결과는 기다리지 않는다)
F2b 배포 값 일부만 → 디자인 판 null · 조판 · 측정 없음        F2c 조판 호출 실패 → 기본 배치 · 사유 기록 · N5
F2d 조판 시도가 끝나기 전에는 N4(조판 전 N5 진입 없음)
F2e 조판 대기 중 취소 → 실행 · 저장 · 후속 없음(FE 준비 · 미준비 둘 다)   F2f 조판 워커 유실 → 만료 · 기본 배치 · N5
F2g FE 미준비 · 처리 시간 상한 0 → 조판 시도는 호출 실패로 끝남(기본 배치 · N5) · 일반 측정은 기존대로 미룸 · 중복 전달 무변화
F2h FE 미준비 재전달(다른 워커 실행 중) · 만료 뒤 늦은 결과 → 저장 · 후속 중복 없음
F2i 모듈 둘 중 한 모듈만 FE 미준비 → 그 모듈만 기본 배치
F3 단계 실패 → N4 오류(자동 재시도 없음 · 뒤 단계 없음)      F4 결과 판 값 정책 없음 → 결과 판 없음 · N4 오류
F4b A9 목록 밖 값 → 결과 판 없음 · N4 오류(영구 거절)
F5 모듈 0(7칸 모두 빈 자리) → N4 오류(PM 4-2)              F6 원본 작업은 A+ 단계 없이 N5 · 판 고정 없음
"""
from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import text

from app import html_render
from app.flows import aplus_flow
from app.manifest import sha256_bytes
from pipeline.handoff import aplus as h
from pipeline.handoff.envelope import Failure
from pipeline.types import (AplusCompressResult, AplusCutout, AplusCutoutResult, AplusLabelResult, AplusPlan, BBox, Section,
                            TextBlock)
from tests.exec_db import requires_db, seed_job
from tests.exec_fakes import sample_source_png
from tests.test_aplus_stage import VALUES
from tests.test_exec_downstream import _q, _step, dburl, env  # noqa: F401 — 픽스처 재사용

pytestmark = requires_db

CHECKED = {"input_fingerprint": "f" * 64, "spec_version": "aplus-spec@test", "llm_called": False}
PIN_ENV = {"PIXLATE_APLUS_DESIGN_VERSION": "d/1", "PIXLATE_APLUS_DESIGN_SHA256": "d" * 64, "PIXLATE_APLUS_RENDERER_VERSION": "r/1"}
STAGES = ["aplus_label", "aplus_plan", "aplus_compress", "aplus_recheck", "aplus_cutout"]


class FakeAplus:
    def __init__(self, *, fail: str | None = None, empty: bool = False, second: bool = False):
        self.calls: list[tuple[str, dict]] = []
        self.fail, self.empty, self.second = fail, empty, second  # second: 7번 자리에 7A 모듈 하나 더(누끼 없음 — 여러 모듈 시험)

    def run_step(self, step, *, identity, manifest, spec_raw, spec_sha256, inputs, recorder=None):
        assert sha256_bytes(spec_raw) == spec_sha256 == manifest["spec_sha256"]
        self.calls.append((step, dict(inputs)))
        if step == self.fail:
            o = h.AplusStageOutcome(outcome="failed", target_count=1, failure=Failure(kind="internal", retryable=False, message="x"))
        else:
            o = getattr(self, step)(inputs)
        return h.stage_report(o, step=step, identity=identity, manifest=manifest)

    def label(self, i):
        # 실제 계약(`pipeline.aplus.label.SectionInput`) — (Section, 그 섹션 TextBlock 목록) 쌍. job 97(12-06)은 맨 Section 을 받아 실패했다
        pairs = i["sections"]
        assert pairs and all(isinstance(p, tuple) and len(p) == 2 for p in pairs), pairs
        assert all(isinstance(s, Section) and all(isinstance(b, TextBlock) and b.section_key == s.section_key for b in bs) for s, bs in pairs)
        secs = [s for s, _ in pairs]
        r = AplusLabelResult.model_validate({"status": "ok", "checked": {**CHECKED, "sent_section_keys": [s.section_key for s in secs]},
                                             "labels": [{"section_key": s.section_key, "label": "hero", "confidence": "high", "reason": "r"}
                                                        for s in secs]})
        return h.AplusStageOutcome(outcome="completed", target_count=len(secs), result=r)

    def plan(self, i):
        assert all(isinstance(s, Section) for s in i["sections"])  # 구성은 맨 Section(블록은 따로 — 구성 재료 블록)
        keys = [b.block_key for b in i["blocks"]]
        sec = i["sections"][0].section_key
        slots = [{"slot": n, "template": None, "why": "w", "module": None} for n in range(1, 8)]
        if not self.empty:
            slots[0] = {"slot": 1, "template": "1A", "why": "w", "module": {
                "template": "1A", "layout": "default", "headline": {"text": "Long original headline", "origin_block_keys": keys[:1]},
                "body": {"text": "Body", "origin_block_keys": keys[1:2] or keys[:1]},
                "image": {"section_key": sec, "bbox": {"x": 2, "y": 3, "w": 40, "h": 30}, "fit": "cover", "cutout": True}}}
        if self.second:
            slots[6] = {"slot": 7, "template": "7A", "why": "w", "module": {
                "template": "7A", "layout": "default", "headline": {"text": "A rather long brand story", "origin_block_keys": keys[:1]},
                "body": {"text": "Story", "origin_block_keys": keys[1:2] or keys[:1]},
                "image": {"section_key": sec, "bbox": {"x": 2, "y": 3, "w": 40, "h": 30}, "fit": "cover", "cutout": False}}}
        self.plan_result = AplusPlan.model_validate({"status": "ok", "checked": CHECKED, "slots": slots})
        return h.AplusStageOutcome(outcome="completed", target_count=len(i["sections"]), result=self.plan_result)

    def compress(self, i):
        d = i["plan"].model_dump(mode="json")
        if self.empty:
            r = AplusCompressResult.model_validate({"status": "ok", "slots": d["slots"], "fields": [], "checked": {**CHECKED, "calls": 0}})
            return h.AplusStageOutcome(outcome="skipped", target_count=0, skip_reason="no_targets", result=r)
        key = d["slots"][0]["module"]["headline"]["origin_block_keys"][0]
        d["slots"][0]["module"]["headline"]["text"] = "Short headline"
        r = AplusCompressResult.model_validate({
            "status": "ok", "slots": d["slots"], "checked": {**CHECKED, "calls": 1},
            "fields": [{"slot": 1, "field": "headline", "origin_block_keys": [key], "primary_text": "Long original headline",
                        "primary_chars": 22, "max_chars": 15, "outcome": "compressed", "reason": "fit", "answer_text": "Short headline",
                        "answer_chars": 14, "attempts": 1}]})
        return h.AplusStageOutcome(outcome="completed", target_count=1, result=r)

    def recheck(self, i):
        return h.AplusStageOutcome(outcome="skipped", target_count=0, skip_reason="no_targets")  # 대역 — 입력만 확인한다

    def cutout(self, i):
        if self.empty:
            return h.AplusStageOutcome(outcome="skipped", target_count=0, skip_reason="no_targets", result=AplusCutoutResult(items=[]))
        assert all(isinstance(s, Section) for s in i["sections"])  # 누끼는 맨 Section
        p = Path(i["out_dir"]) / "cut.png"
        Image.new("RGBA", (44, 34), (0, 0, 0, 0)).save(p)
        sec = i["sections"][0].section_key
        c = AplusCutout(slot=1, field="image", section_key=sec, status="ok", source="erased", crop_bbox=BBox(x=0, y=1, w=44, h=34),
                        subject_bbox=BBox(x=5, y=5, w=20, h=20), image_path=str(p), width=44, height=34)
        return h.AplusStageOutcome(outcome="completed", target_count=1, result=AplusCutoutResult(items=[c]))


@pytest.fixture
def fake(monkeypatch):
    f = FakeAplus()
    monkeypatch.setattr(aplus_flow, "adapter", lambda: f)
    for n in PIN_ENV:  # 판 값 배포 없음이 기본(꺼짐)
        monkeypatch.delenv(n, raising=False)
    return f


def _to_n3(env, *, aplus=True):
    from app import db as app_db
    from app.main import app

    with app_db.engine.begin() as c:
        ids = seed_job(c)
        data = sample_source_png()
        key = f"source/{ids['job']}/src.png"
        env["store"].put(key, data)
        c.execute(text("INSERT INTO source_image (job_id, upload_order, file_url, width, height, sha256) VALUES (:j, 1, :k, 600, 1000, :h)"),
                  {"j": ids["job"], "k": key, "h": sha256_bytes(data)})
        if aplus:  # A+ 채널은 비활성으로 심어져 있다(0021) — 시험 DB 에서만 켠다
            c.execute(text("UPDATE channel_spec SET is_active = true WHERE code = 'amazon_us_aplus'"))
            c.execute(text("UPDATE job SET spec_type = 'site', channel_spec_id = (SELECT id FROM channel_spec WHERE code = 'amazon_us_aplus') "
                           "WHERE id = :j"), {"j": ids["job"]})
    cl = TestClient(app)
    tok = cl.post("/v1/auth/login", json={"email": ids["email"], "password": "x"}).json()["accessToken"]
    cl.headers["Authorization"] = f"Bearer {tok}"
    assert cl.post(f"/v1/jobs/{ids['job']}/analyze").status_code == 202
    env["q"].drain()
    assert cl.get(f"/v1/jobs/{ids['job']}").json()["currentStep"] == "N3"
    ids["c"] = cl
    return ids


def _run(env, ids):
    assert ids["c"].post(f"/v1/jobs/{ids['job']}/sections/proceed").status_code in (200, 202)
    return env["q"].drain()


def _aplus_attempts(job):
    return _q("SELECT stage, status, error_code, retry_count FROM job_async_task WHERE job_id = :j AND task_type = 'aplus' "
              "AND stage <> 'aplus_render' ORDER BY id", j=job)


def test_f1_aplus_job_runs_stages_to_n5(env, fake):
    ids = _to_n3(env)
    job = ids["job"]
    pin = _q("SELECT p.spec_sha256, p.design_version, b.raw FROM job_aplus_pin p JOIN aplus_spec_blob b ON b.sha256 = p.spec_sha256 "
             "WHERE p.job_id = :j", j=job)
    assert len(pin) == 1 and sha256_bytes(bytes(pin[0]["raw"])) == pin[0]["spec_sha256"] and pin[0]["design_version"] is None
    sent = _run(env, ids)
    assert [s for s, _ in fake.calls] == ["label", "plan", "compress", "recheck", "cutout"]
    assert sum(1 for n, _ in sent if n == "app.tasks.run_aplus_stage") == 5  # 등록 · 큐 경로(cpu 태스크)로 실행됐다
    assert [(a["stage"], a["status"]) for a in _aplus_attempts(job)] == [(s, "done") for s in STAGES]
    assert _step(ids) == ("review", "N5")
    inc = [r["id"] for r in _q("SELECT id FROM section WHERE job_id = :j AND bucket = 'include' ORDER BY section_order, id", j=job)]
    calls = dict(fake.calls)
    assert [s.section_key for s, _ in calls["label"]["sections"]] == [f"sec_{i}" for i in inc]  # 포함 섹션만
    mats = _q("SELECT tb.id FROM text_block tb JOIN section s ON s.id = tb.section_id WHERE s.job_id = :j AND s.bucket = 'include' "
              "AND tb.is_excluded = false AND btrim(coalesce(tb.source_ko, '')) <> '' AND btrim(coalesce(tb.trans_1, '')) <> '' "
              "ORDER BY s.section_order, tb.block_order, tb.id", j=job)
    assert [b.block_key for b in calls["plan"]["blocks"]] == [f"blk_{r['id']}" for r in mats]  # 구성 재료 규칙(AI-19)
    assert isinstance(calls["compress"]["regulation"], list)  # 분석 고정 묶음의 적용 분류 규제 행
    head = fake.plan_result.slots[0].module.headline.origin_block_keys[0]
    assert set(calls["recheck"]["sources"]) == {head} and isinstance(calls["recheck"]["rows"], list)
    assert set(calls["cutout"]["erased_images"]) <= {s.section_key for s in calls["cutout"]["sections"]}
    assert {r["category"] for r in _q("SELECT category FROM section WHERE id = ANY(:i)", i=inc)} == {"hero"}  # 7.9 ② 섹션 라벨
    res = _q("SELECT r.id, count(m.id) AS n FROM aplus_result r JOIN aplus_module m ON m.result_id = r.id WHERE r.job_id = :j "
             "GROUP BY r.id", j=job)
    assert len(res) == 1 and res[0]["n"] == 1
    slots = _q("SELECT s.field_path, s.ai_fit, s.cutout_status, s.crop_key FROM aplus_image_slot s JOIN aplus_module m ON m.id = s.module_id "
               "WHERE m.result_id = :r", r=res[0]["id"])
    assert len(slots) == 1 and slots[0]["ai_fit"] == "cover" and slots[0]["cutout_status"] == "done"
    assert slots[0]["crop_key"].startswith(f"aplus/job-{job}/crop/") and env["store"].get(slots[0]["crop_key"])
    texts = _q("SELECT t.field, t.text, t.text_origin FROM aplus_text_slot t JOIN aplus_module m ON m.id = t.module_id WHERE m.result_id = :r "
               "ORDER BY t.field", r=res[0]["id"])
    assert {(t["field"], t["text"], t["text_origin"]) for t in texts} >= {("headline", "Short headline", "compressed"),
                                                                          ("body", "Body", "composed")}
    assert {t["text_origin"] for t in texts} <= {"composed", "compressed"}  # A9 textOrigin
    assert [r["state"] for r in _q("SELECT state FROM aplus_module WHERE result_id = :r", r=res[0]["id"])] == ["ok"]  # A9 state
    omitted = _q("SELECT omitted_positions FROM aplus_result WHERE id = :r", r=res[0]["id"])[0]["omitted_positions"]
    assert sorted(o["position"] for o in omitted) == [2, 3, 4, 5, 6, 7] and {o["reason"] for o in omitted} == {"no_material"}  # A9 reason
    body = ids["c"].get(f"/v1/jobs/{job}").json()
    assert "aplus" in body and body["aplus"] is None  # 디자인 · 렌더러 판 미고정 → 부분 값 없이 null
    assert _q("SELECT count(*) AS n FROM job_async_task WHERE job_id = :j AND stage = 'aplus_render'", j=job)[0]["n"] == 0


# ── N4 자동 조판 대역(FE 측정 함수 흉내 — 한 줄 · 글자 폭 = 글자 크기 × 배율 × 0.55, 렌더 문구가 있으면 그 문구로 잰다) ──────────────
# 측정 알고리즘이 아니라 흐름(조판 시도 → 채택 저장 → 적용 후 측정 → N5)이 이어지는지 보기 위한 것이다. 1A 모듈(FakeAplus.plan) 기준.
_FL_BOX = {"headline": {"x": 40, "y": 60, "w": 200, "h": 44}, "body": {"x": 40, "y": 120, "w": 400, "h": 60}}
_FL_PHOTO = {"x": 560, "y": 0, "w": 410, "h": 300}


def _fl_measure(req):
    from tests.test_aplus_typeset_measure import B_STYLE, H_STYLE, _measured, _resp

    out = []
    for t in req["texts"]:
        tr, path = t["trial"] or {}, t["fieldPath"]
        box = tr.get("box") or _FL_BOX[path]
        style = tr.get("style") or (H_STYLE if path == "headline" else B_STYLE)
        txt = tr.get("renderText", t["text"])
        right = box["x"] + len(txt) * style["fontSizePx"] * style["fontScale"] * 0.55
        over = right > box["x"] + box["w"]
        x = _measured(path, t["textSlotId"], box, style, txt, overflow={"right": over, "any": over})
        x["measure"]["ink"]["right"] = right
        out.append(x)
    return _resp(req["requestKey"], out, graphics=[{"kind": "photo", "id": "image", "box": dict(_FL_PHOTO)}])


def _typeset_rows(job):
    return _q("SELECT t.id, t.status, t.is_current, h.verify_result FROM job_async_task t LEFT JOIN task_handoff h ON h.task_id = t.id "
              "AND h.state = 'adopted' WHERE t.job_id = :j AND t.stage = 'aplus_render' AND t.input_manifest->>'kind' = 'aplus_module_typeset' "
              "ORDER BY t.id", j=job)


def _measure_rows(job):
    return _q("SELECT id, status, is_current, dispatch_count, unit_type, error_code FROM job_async_task WHERE job_id = :j "
              "AND stage = 'aplus_render' AND input_manifest->>'kind' = 'aplus_module_measure' ORDER BY id", j=job)


def test_f2_supplied_pin_typesets_then_measures_module_on_cpu(env, fake, monkeypatch, html_render_session):
    """결과 판 채택 → 조판 시도(기본 배치 측정 → AI 조판 → 채택에서 system 저장) → 적용 후 측정 시도 → N5(사용자 순서 12-04)."""
    for n, v in PIN_ENV.items():
        monkeypatch.setenv(n, v)
    monkeypatch.setattr(html_render, "BUNDLE_ID", "fe-" + "a" * 40)
    html_render_session.aplus_measure = _fl_measure
    ids = _to_n3(env)
    pin = _q("SELECT design_version, design_sha256, renderer_version FROM job_aplus_pin WHERE job_id = :j", j=ids["job"])
    assert pin == [{"design_version": "d/1", "design_sha256": "d" * 64, "renderer_version": "r/1"}]
    sent = _run(env, ids)
    assert _step(ids) == ("review", "N5")
    ts = _typeset_rows(ids["job"])
    assert len(ts) == 1 and ts[0]["status"] == "done" and not ts[0]["is_current"]  # 적용 후 측정 시도가 대체했다
    rec = ts[0]["verify_result"]["typeset"]
    assert rec["ok"] is True and set(rec["fields"]) == {"headline", "body"}, rec
    saved = {r["field_path"]: r["la"] for r in _q(
        "SELECT t.field_path, t.layout_adjust->'system' AS la FROM aplus_text_slot t JOIN aplus_module m ON m.id = t.module_id "
        "JOIN aplus_result r ON r.id = m.result_id WHERE r.job_id = :j", j=ids["job"])}
    for path, f in rec["fields"].items():  # 저장 원천 = AI system(있는 칸만) — 셀러 값은 없다(생성 단계)
        assert (saved[path] is not None) == f["system"], (path, f, saved)
    assert rec["fields"]["headline"]["status"] != "not_needed"  # 대역에서 headline 은 기본 상자에서 넘친다
    measures = [c["measure"] for c in html_render_session.calls if "measure" in c]
    assert measures and measures[0]["requestKey"].endswith(":base") and all(m["moduleId"] == measures[0]["moduleId"] for m in measures)
    # 이미지 칸 경로(12-05 — 기존 입력 누락 연결): 기본 배치 측정 · AI 반복 측정 모두 그 모듈의 저장 이미지 칸(1A `image` 하나)을 싣는다
    assert len(measures) >= 2 and all(m["images"] == [{"fieldPath": "image"}] for m in measures), [m.get("images") for m in measures]
    att = _measure_rows(ids["job"])
    assert len(att) == 1 and att[0]["status"] == "done" and att[0]["is_current"] and att[0]["unit_type"] == "aplus_module"
    assert sum(1 for n, _ in sent if n == "app.tasks.run_aplus_render") == 2  # 조판 · 적용 후 측정
    call = [c for c in html_render_session.calls if "aplus" in c][0]
    assert call["expect"] == {"aplusDesignVersion": "d/1", "aplusDesignSha256": "d" * 64, "aplusRendererVersion": "r/1",
                              "aplusBundleId": "fe-" + "a" * 40}
    img = call["aplus"]["images"][0]
    assert img["url"].startswith(html_render.BG_PREFIX) and sha256_bytes(call["images"][img["url"].rsplit("/", 1)[-1]]) == img["sha256"]
    mm = _q("SELECT complete, adoptable, result FROM aplus_module_measure WHERE task_id = :t", t=att[0]["id"])
    assert len(mm) == 1 and mm[0]["complete"] and mm[0]["adoptable"], mm
    pub = ids["c"].get(f"/v1/jobs/{ids['job']}").json()["aplus"]
    assert pub["designVersion"] == "d/1" and pub["rendererVersion"] == "r/1" and len(pub["specSha256"]) == 64


def test_f2c_typeset_call_failure_keeps_base_layout_and_enters_n5(env, fake, monkeypatch, html_render_session):
    """FE 측정 함수 없음(호출 실패) → 그 모듈은 기본 배치 · 사유만 기록 · 재시도 없음 · 적용 후 측정 · N5(합의된 실패 처리)."""
    for n, v in PIN_ENV.items():
        monkeypatch.setenv(n, v)
    monkeypatch.setattr(html_render, "BUNDLE_ID", "fe-" + "a" * 40)
    ids = _to_n3(env)
    _run(env, ids)
    assert _step(ids) == ("review", "N5")
    ts = _typeset_rows(ids["job"])
    assert len(ts) == 1 and ts[0]["status"] == "done"
    assert ts[0]["verify_result"]["typeset"]["ok"] is False and ts[0]["verify_result"]["typeset"]["reason"] == "call-failed"
    assert _q("SELECT count(*) AS n FROM aplus_text_slot t JOIN aplus_module m ON m.id = t.module_id JOIN aplus_result r ON r.id = m.result_id "
              "WHERE r.job_id = :j AND t.layout_adjust IS NOT NULL", j=ids["job"])[0]["n"] == 0
    att = _measure_rows(ids["job"])
    assert len(att) == 1 and att[0]["status"] == "done"


def test_f2d_n5_waits_for_typeset(env, fake, monkeypatch, html_render_session):
    """조판 시도가 끝나기 전에는 N5 로 넘기지 않는다(조판 전 N5 진입 없음). 끝나면 그 후속이 진행 판정을 다시 부른다."""
    for n, v in PIN_ENV.items():
        monkeypatch.setenv(n, v)
    monkeypatch.setattr(html_render, "BUNDLE_ID", "fe-" + "a" * 40)
    html_render_session.aplus_measure = _fl_measure
    ids = _to_n3(env)
    assert ids["c"].post(f"/v1/jobs/{ids['job']}/sections/proceed").status_code in (200, 202)
    env["q"].drain(skip={"app.tasks.run_aplus_render"})
    assert _step(ids) == ("processing", "N4")
    ts = _typeset_rows(ids["job"])
    assert len(ts) == 1 and ts[0]["status"] == "pending" and _measure_rows(ids["job"]) == []
    from app import tasks

    tasks.run_aplus_render(ts[0]["id"])  # 건너뛴(버린) 조판 메시지를 지금 실행 — 채택 후속이 적용 후 측정 · 진행 판정을 만든다
    env["q"].drain()
    assert _step(ids) == ("review", "N5")
    assert [r["status"] for r in _typeset_rows(ids["job"])] == ["done"] and len(_measure_rows(ids["job"])) == 1


def test_f2f_worker_lost_during_typeset_expires_to_base_layout_and_n5(env, fake, monkeypatch, html_render_session):
    """조판 시도를 잡은 워커가 결과 없이 사라짐(권한 만료 · 인계 없음) → 복구가 LEASE_EXPIRED 로 닫고 재시도 없이 후속(적용 후 측정 ·
    진행 판정)을 부른다 → 기본 배치로 N5. 처리 시간 상한 0(점검 안 함 — dev 현재 값)에서도 이 경로는 상한과 무관하다."""
    from app import execution, recovery

    for n, v in PIN_ENV.items():
        monkeypatch.setenv(n, v)
    monkeypatch.setenv("PIXLATE_PROCESSING_TIMEOUT_S", "0")
    monkeypatch.setattr(html_render, "BUNDLE_ID", "fe-" + "a" * 40)
    html_render_session.aplus_measure = _fl_measure
    ids = _to_n3(env)
    assert ids["c"].post(f"/v1/jobs/{ids['job']}/sections/proceed").status_code in (200, 202)
    env["q"].drain(skip={"app.tasks.run_aplus_render"})
    ts = _typeset_rows(ids["job"])
    assert len(ts) == 1 and ts[0]["status"] == "pending"
    assert execution.acquire(ts[0]["id"], "lost-worker") is not None  # 잡은 뒤 결과 없이 사라진 워커
    _q("UPDATE job_async_task SET lease_expires_at = now() - interval '1 second' WHERE id = :t", t=ts[0]["id"])
    recovery.sweep()
    env["q"].drain()
    row = _q("SELECT status, error_code FROM job_async_task WHERE id = :t", t=ts[0]["id"])[0]
    assert (row["status"], row["error_code"]) == ("failed", "LEASE_EXPIRED")
    assert len(_typeset_rows(ids["job"])) == 1  # 새 조판 시도 없음(한 번만)
    assert _step(ids) == ("review", "N5")
    assert [c for c in html_render_session.calls if "measure" in c and c["measure"]["requestKey"].startswith("typeset:")] == []
    assert _q("SELECT count(*) AS n FROM aplus_text_slot t JOIN aplus_module m ON m.id = t.module_id JOIN aplus_result r ON r.id = m.result_id "
              "WHERE r.job_id = :j AND t.layout_adjust IS NOT NULL", j=ids["job"])[0]["n"] == 0  # 기본 배치
    att = _measure_rows(ids["job"])
    assert len(att) == 1 and att[0]["status"] == "done"  # 적용 후 측정은 만들어지고 돈다(N5 는 그 결과를 기다리지 않음)


@pytest.mark.parametrize("fe_ready", [True, False], ids=["fe-ready", "fe-not-ready"])
def test_f2e_cancel_during_typeset_saves_nothing(env, fake, monkeypatch, html_render_session, fe_ready):
    """조판 시도 대기 중 작업 취소(JOB-04) → 늦게 도는 조판은 실행 · 저장 · 적용 후 측정 · N5 전이를 만들지 않는다.
    FE 미준비(조판 시도는 미루지 않고 실행 경로로 감)여도 취소가 먼저다 — 임대에서 걸러진다(미준비 사유로 덮지 않음)."""
    for n, v in PIN_ENV.items():
        monkeypatch.setenv(n, v)
    monkeypatch.setattr(html_render, "BUNDLE_ID", "fe-" + "a" * 40)
    html_render_session.aplus_measure = _fl_measure
    ids = _to_n3(env)
    assert ids["c"].post(f"/v1/jobs/{ids['job']}/sections/proceed").status_code in (200, 202)
    env["q"].drain(skip={"app.tasks.run_aplus_render"})
    ts = _typeset_rows(ids["job"])
    assert len(ts) == 1 and ts[0]["status"] == "pending"
    assert ids["c"].delete(f"/v1/jobs/{ids['job']}").status_code in (200, 202, 204)
    from app import tasks

    if not fe_ready:
        html_render_session.aplus_not_ready = "FE A+ 경로 응답 503(시험)"
    out = tasks.run_aplus_render(ts[0]["id"])
    assert out.get("ran") is False, out
    assert _q("SELECT count(*) AS n FROM task_handoff WHERE task_id = :t", t=ts[0]["id"])[0]["n"] == 0
    assert [c for c in html_render_session.calls if "measure" in c] == []
    assert _q("SELECT status FROM job WHERE id = :j", j=ids["job"])[0]["status"] == "cancelled"
    assert _measure_rows(ids["job"]) == [] and all(r["status"] == "cancelled" for r in _typeset_rows(ids["job"]))


_NOT_READY = "FE A+ 경로 응답 503(시험)"


def _pin_env(monkeypatch, html_render_session):
    for n, v in PIN_ENV.items():
        monkeypatch.setenv(n, v)
    monkeypatch.setenv("PIXLATE_PROCESSING_TIMEOUT_S", "0")  # 처리 시간 상한 점검 안 함 — dev 현재 값(바꾸지 않은 설정)
    monkeypatch.setattr(html_render, "BUNDLE_ID", "fe-" + "a" * 40)
    html_render_session.aplus_measure = _fl_measure


def _harness_aplus_calls(session):
    """서버 Chromium A+ 하네스 호출(조판 측정 · 모듈 렌더) — 원본 미리보기 렌더는 빼고 센다."""
    return [c for c in session.calls if "measure" in c or "aplus" in c]


def _adjusted_by_module(job):
    return {r["module_id"]: r["n"] for r in _q(
        "SELECT m.id AS module_id, count(t.id) FILTER (WHERE t.layout_adjust IS NOT NULL) AS n FROM aplus_module m "
        "JOIN aplus_result r ON r.id = m.result_id LEFT JOIN aplus_text_slot t ON t.module_id = m.id WHERE r.job_id = :j GROUP BY m.id",
        j=job)}


def _handoffs(attempt_id):
    return _q("SELECT count(*) AS n FROM task_handoff WHERE task_id = :t", t=attempt_id)[0]["n"]


def test_f2g_fe_not_ready_ends_typeset_as_call_failure_and_enters_n5(env, fake, monkeypatch, html_render_session):
    """FE 내부 경로 준비 확인 실패 · 처리 시간 상한 0 → 조판 시도는 미루지 않고 기존 실행 경로(임대 · 재대조 · 채택)로 끝난다(사용자 결정 12-04):
    호출 실패(`call-failed` · 미준비 사유는 내부 기록) · 하네스 호출 없음 · system 저장 없음(기본 배치) · 적용 후 측정 시도 · N5.
    적용 후 측정 시도는 만들어지고 기존대로 미뤄진다(실패로 바꾸지 않음 — N5 는 그 결과를 기다리지 않는다).
    복구 주기 · 조판 메시지 중복 전달은 실행 · 인계 · 후속을 더 만들지 않는다."""
    from app import recovery, tasks

    _pin_env(monkeypatch, html_render_session)
    html_render_session.aplus_not_ready = _NOT_READY
    ids = _to_n3(env)
    _run(env, ids)
    assert _step(ids) == ("review", "N5")  # 조판 시도가 끝나 N4 에 남지 않는다
    ts = _typeset_rows(ids["job"])
    assert len(ts) == 1 and ts[0]["status"] == "done"
    rec = ts[0]["verify_result"]["typeset"]
    assert rec["ok"] is False and rec["reason"] == "call-failed" and _NOT_READY in rec["detail"], rec
    assert _harness_aplus_calls(html_render_session) == []
    assert set(_adjusted_by_module(ids["job"]).values()) == {0}
    att = _measure_rows(ids["job"])  # 적용 후 측정 시도는 만들어지고 기존대로 미뤄진다(측정 미룸 자체는 test_aplus_render_measure W5)
    assert len(att) == 1 and (att[0]["status"], att[0]["error_code"]) == ("pending", None)
    _q("UPDATE job_async_task SET last_dispatched_at = now() - interval '1 hour' WHERE job_id = :j AND status = 'pending'", j=ids["job"])
    recovery.sweep()  # 상한 0 의 복구 주기 — 끝난 조판 시도는 다시 보내지 않는다
    env["q"].drain()
    assert tasks.run_aplus_render(ts[0]["id"]).get("ran") is False  # 조판 메시지 중복 전달
    assert len(_typeset_rows(ids["job"])) == 1 and len(_measure_rows(ids["job"])) == 1 and _handoffs(ts[0]["id"]) == 1
    assert _step(ids) == ("review", "N5") and _harness_aplus_calls(html_render_session) == []


def test_f2h_fe_not_ready_redelivery_and_late_result_change_nothing(env, fake, monkeypatch, html_render_session):
    """조판 시도를 먼저 잡은 워커가 도는 동안 FE 미준비 상태의 재전달 → 임대에서 걸러진다(호출 실패로 덮지 않음 · 인계 없음).
    그 워커가 사라져 만료(LEASE_EXPIRED → 기본 배치 · N5)된 뒤 늦게 낸 성공 결과는 인계 등록에서 거절된다 — system 저장 · 적용 후
    측정 시도 · 진행 판정이 다시 생기지 않는다."""
    from app import execution, recovery, tasks
    from app.execution import Envelope
    from app.flows.common import submit

    _pin_env(monkeypatch, html_render_session)
    ids = _to_n3(env)
    assert ids["c"].post(f"/v1/jobs/{ids['job']}/sections/proceed").status_code in (200, 202)
    env["q"].drain(skip={"app.tasks.run_aplus_render"})
    ts = _typeset_rows(ids["job"])
    assert len(ts) == 1 and ts[0]["status"] == "pending"
    slow = execution.acquire(ts[0]["id"], "slow-worker")
    assert slow is not None
    html_render_session.aplus_not_ready = _NOT_READY
    assert tasks.run_aplus_render(ts[0]["id"]).get("ran") is False
    assert _q("SELECT status FROM job_async_task WHERE id = :t", t=ts[0]["id"])[0]["status"] == "running" and _handoffs(ts[0]["id"]) == 0
    assert _step(ids) == ("processing", "N4")
    _q("UPDATE job_async_task SET lease_expires_at = now() - interval '1 second' WHERE id = :t", t=ts[0]["id"])
    recovery.sweep()
    env["q"].drain()
    row = _q("SELECT status, error_code FROM job_async_task WHERE id = :t", t=ts[0]["id"])[0]
    assert (row["status"], row["error_code"]) == ("failed", "LEASE_EXPIRED") and _step(ids) == ("review", "N5")
    assert len(_measure_rows(ids["job"])) == 1
    late = Envelope(outcome="done", target_count=1, input_fingerprint=slow.fingerprint, impl_version="r/1",
                    payload={"typeset": {"ok": True, "result": {}, "reason": None, "detail": None, "problems": None}})
    with pytest.raises(execution.LeaseLost):
        submit(slow, late)
    assert _handoffs(ts[0]["id"]) == 0 and set(_adjusted_by_module(ids["job"]).values()) == {0}
    assert len(_typeset_rows(ids["job"])) == 1 and len(_measure_rows(ids["job"])) == 1 and _step(ids) == ("review", "N5")


def test_f2i_fe_not_ready_for_one_module_keeps_only_that_module_on_base_layout(env, monkeypatch, html_render_session):
    """모듈 둘(1A · 7A) — 첫 조판 시도 때만 FE 준비 확인 실패 → 그 모듈만 호출 실패 · system 없음(기본 배치), 다른 모듈은 조판 · 저장.
    조판 시도는 모듈마다 하나 · 적용 후 측정 시도도 모듈마다 하나 · 두 조판이 다 끝난 뒤 N5."""
    f = FakeAplus(second=True)
    monkeypatch.setattr(aplus_flow, "adapter", lambda: f)
    _pin_env(monkeypatch, html_render_session)
    seen: list[int] = []

    def ready():
        seen.append(1)
        return _NOT_READY if len(seen) == 1 else None

    monkeypatch.setattr(html_render_session, "aplus_ready", ready)
    ids = _to_n3(env)
    _run(env, ids)
    assert _step(ids) == ("review", "N5")
    rows = _q("SELECT t.unit_id, t.status, h.verify_result FROM job_async_task t JOIN task_handoff h ON h.task_id = t.id AND h.state = 'adopted' "
              "WHERE t.job_id = :j AND t.stage = 'aplus_render' AND t.input_manifest->>'kind' = 'aplus_module_typeset' ORDER BY t.id",
              j=ids["job"])
    assert len(rows) == 2 and {r["status"] for r in rows} == {"done"}
    bad = [r for r in rows if r["verify_result"]["typeset"]["ok"] is False]
    good = [r for r in rows if r["verify_result"]["typeset"]["ok"] is True]
    assert len(bad) == 1 and len(good) == 1, rows
    assert bad[0]["verify_result"]["typeset"]["reason"] == "call-failed" and _NOT_READY in bad[0]["verify_result"]["typeset"]["detail"]
    adj = _adjusted_by_module(ids["job"])
    fields = good[0]["verify_result"]["typeset"]["fields"]
    assert adj[bad[0]["unit_id"]] == 0
    assert adj[good[0]["unit_id"]] == sum(1 for x in fields.values() if x["system"]) >= 1, (adj, fields)
    att = _measure_rows(ids["job"])
    assert len(att) == 2 and {a["status"] for a in att} == {"done"}


def test_f2b_partial_supply_pins_no_design(env, fake, monkeypatch):
    monkeypatch.setenv("PIXLATE_APLUS_DESIGN_VERSION", "d/1")
    monkeypatch.setenv("PIXLATE_APLUS_RENDERER_VERSION", "r/1")  # sha256 없음 — 셋 다 쓰지 않는다
    monkeypatch.setattr(html_render, "BUNDLE_ID", "fe-" + "a" * 40)
    ids = _to_n3(env)
    pin = _q("SELECT design_version, design_sha256, renderer_version FROM job_aplus_pin WHERE job_id = :j", j=ids["job"])
    assert pin == [{"design_version": None, "design_sha256": None, "renderer_version": None}]
    _run(env, ids)
    assert _step(ids) == ("review", "N5") and ids["c"].get(f"/v1/jobs/{ids['job']}").json()["aplus"] is None
    assert _q("SELECT count(*) AS n FROM job_async_task WHERE job_id = :j AND stage = 'aplus_render'", j=ids["job"])[0]["n"] == 0


@pytest.mark.parametrize("step", ["label", "compress", "cutout"])
def test_f3_stage_failure_is_n4_error_without_retry(env, fake, step):
    fake.fail = step
    ids = _to_n3(env)
    _run(env, ids)
    atts = _aplus_attempts(ids["job"])
    assert atts[-1]["stage"] == f"aplus_{step}" and atts[-1]["status"] == "failed" and atts[-1]["retry_count"] == 0
    assert len(atts) == STAGES.index(f"aplus_{step}") + 1  # 뒤 단계 없음 · 재시도 시도 없음
    assert _step(ids) == ("failed", "N4")
    assert _q("SELECT count(*) AS n FROM aplus_result WHERE job_id = :j", j=ids["job"])[0]["n"] == 0


def test_f4_result_values_pending_rejects_result(env, fake, monkeypatch):
    monkeypatch.setattr(aplus_flow, "RESULT_VALUES", None)
    ids = _to_n3(env)
    _run(env, ids)
    last = _aplus_attempts(ids["job"])[-1]
    assert last["stage"] == "aplus_cutout" and last["status"] == "failed" and last["error_code"] == "ADOPTION_REJECTED"
    assert _step(ids) == ("failed", "N4")
    assert _q("SELECT count(*) AS n FROM aplus_result WHERE job_id = :j", j=ids["job"])[0]["n"] == 0
    assert env["store"].keys(f"aplus/job-{ids['job']}/")  # 준비한 파일은 작업 접두사 아래 — 취소 · 삭제 정리 대상


def test_f4b_values_outside_a9_reject_result(env, fake, monkeypatch):
    monkeypatch.setattr(aplus_flow, "RESULT_VALUES", VALUES)  # 시험 값(t-state · t-reason 등) — 합의 목록 밖
    ids = _to_n3(env)
    _run(env, ids)
    last = _aplus_attempts(ids["job"])[-1]
    assert last["stage"] == "aplus_cutout" and last["status"] == "failed" and last["error_code"] == "ADOPTION_REJECTED"
    assert _step(ids) == ("failed", "N4")
    assert _q("SELECT count(*) AS n FROM aplus_result WHERE job_id = :j", j=ids["job"])[0]["n"] == 0


def test_f5_zero_modules_is_n4_error(env, fake):
    fake.empty = True
    ids = _to_n3(env)
    _run(env, ids)
    assert [a["status"] for a in _aplus_attempts(ids["job"])] == ["done"] * 5
    assert _step(ids) == ("failed", "N4")


# ── 라벨 입력(job 97 · 12-06): (Section, 그 섹션 블록 전부) 쌍 · 블록 지문 고정 · 실행 직전 대조 ───────────────────────────────────
def _label_call(fake):
    return dict(fake.calls)["label"]["sections"]


def _section_blocks(sid):
    return [f"blk_{r['id']}" for r in _q("SELECT id FROM text_block WHERE section_id = :s ORDER BY block_order, id", s=sid)]


def test_f7_label_gets_every_block_of_included_sections_only(env, fake):
    """라벨 블록 = 포함 섹션의 text_block 전부(docs/ai/aplus.md §1 ② · ③) — 제품 라벨(is_excluded true) · 판정 전(NULL)도 거르지 않는다.
    제외 섹션은 섹션째 빠진다(#158 ③). 블록 순서 = block_order → id, 블록 section_key = 그 섹션."""
    from tests.test_exec_downstream import _spatch

    ids = _to_n3(env)
    job = ids["job"]
    s1, s2 = [r["id"] for r in _q("SELECT id FROM section WHERE job_id = :j ORDER BY section_order, id", j=job)]
    assert _spatch(ids["c"], job, s2, {"action": "exclude", "revision": 0}).status_code == 200
    assert ids["c"].post(f"/v1/jobs/{job}/sections/proceed").status_code in (200, 202)
    env["q"].drain(skip={"app.tasks.run_aplus_stage"})  # 원본 N4 끝 · 라벨 시도는 만들어졌고 아직 돌지 않았다
    lab = _q("SELECT id, input_manifest FROM job_async_task WHERE job_id = :j AND stage = 'aplus_label'", j=job)
    assert len(lab) == 1 and [s["section_id"] for s in lab[0]["input_manifest"]["sections"]] == [s1]
    assert all(isinstance(s["blocks_fp"], str) for s in lab[0]["input_manifest"]["sections"])
    excl = _q("SELECT id FROM text_block WHERE section_id = :s AND is_excluded", s=s1)
    assert excl, "표본의 가격 블록($)은 제품 라벨로 제외된다 — 그래도 라벨 입력에는 들어가야 한다"
    other = _q("SELECT id FROM text_block WHERE section_id = :s AND is_excluded = false ORDER BY id LIMIT 1", s=s1)[0]["id"]
    # 판정 전 값(is_excluded 는 생성 열 — 라벨 · 로고 판정이 둘 다 NULL 이면 NULL). 지문 · 블록 모양과 무관해 입력 변경이 아니다
    _q("UPDATE text_block SET is_product_label = NULL, is_brand_logo = NULL WHERE id = :b", b=other)
    assert _q("SELECT is_excluded FROM text_block WHERE id = :b", b=other)[0]["is_excluded"] is None
    from app import tasks

    tasks.run_aplus_stage(lab[0]["id"])
    env["q"].drain()
    pairs = _label_call(fake)
    assert [s.section_key for s, _ in pairs] == [f"sec_{s1}"]
    assert [b.block_key for b in pairs[0][1]] == _section_blocks(s1)
    assert {f"blk_{r['id']}" for r in excl} | {f"blk_{other}"} <= {b.block_key for b in pairs[0][1]}
    assert _aplus_attempts(job)[0]["status"] == "done"


def test_f7b_included_section_without_blocks_stays_as_empty_list(env, fake):
    """글 없는 포함 섹션도 이미지로 라벨을 받는다 — 섹션을 빼지 않고 (section, []) 로 넘긴다(블록 없음의 지문도 고정)."""
    ids = _to_n3(env)
    job = ids["job"]
    s1, s2 = [r["id"] for r in _q("SELECT id FROM section WHERE job_id = :j ORDER BY section_order, id", j=job)]
    _q("DELETE FROM text_block WHERE section_id = :s", s=s2)  # 분석 결과에 글이 없던 섹션(N3 — 하류 시작 전)
    _run(env, ids)
    pairs = _label_call(fake)
    assert [(s.section_key, [b.block_key for b in bs]) for s, bs in pairs] == [(f"sec_{s1}", _section_blocks(s1)), (f"sec_{s2}", [])]
    m = _q("SELECT input_manifest FROM job_async_task WHERE job_id = :j AND stage = 'aplus_label'", j=job)[0]["input_manifest"]
    assert all(isinstance(s["blocks_fp"], str) for s in m["sections"])  # 빈 목록도 지문이 있다(누락과 구분)
    assert _aplus_attempts(job)[0]["status"] == "done"


def test_f7c_block_changed_after_pin_is_input_changed_without_call(env, fake):
    """라벨 시도 고정 뒤 블록 원문이 바뀌면 실행 직전 대조에서 INPUT_CHANGED — 어댑터(LLM) 호출 없음 · 재시도 없음 · N4 오류."""
    ids = _to_n3(env)
    job = ids["job"]
    assert ids["c"].post(f"/v1/jobs/{job}/sections/proceed").status_code in (200, 202)
    env["q"].drain(skip={"app.tasks.run_aplus_stage"})
    lab = _q("SELECT id FROM job_async_task WHERE job_id = :j AND stage = 'aplus_label'", j=job)[0]["id"]
    _q("UPDATE text_block SET source_ko = source_ko || ' (바뀜)' WHERE id = (SELECT tb.id FROM text_block tb JOIN section s ON s.id = tb.section_id "
       "WHERE s.job_id = :j ORDER BY tb.id LIMIT 1)", j=job)
    from app import tasks

    tasks.run_aplus_stage(lab)
    env["q"].drain()
    assert fake.calls == []
    atts = _aplus_attempts(job)
    assert [(a["stage"], a["status"], a["error_code"], a["retry_count"]) for a in atts] == [("aplus_label", "failed", "INPUT_CHANGED", 0)]
    assert _step(ids) == ("failed", "N4")


def test_f7d_old_manifest_without_block_fp_is_input_missing_without_call(env, fake, monkeypatch):
    """이 수정 전에 만든 라벨 시도(블록 지문 없음)는 지금 DB 값으로 채우지 않고 INPUT_MISSING — 어댑터(LLM) 호출 없음."""
    orig = aplus_flow._section_inputs
    monkeypatch.setattr(aplus_flow, "_section_inputs", lambda db, run_id, job_id, with_blocks=False: orig(db, run_id, job_id))
    ids = _to_n3(env)
    _run(env, ids)
    m = _q("SELECT input_manifest FROM job_async_task WHERE job_id = :j AND stage = 'aplus_label'", j=ids["job"])[0]["input_manifest"]
    assert m["sections"] and all("blocks_fp" not in s for s in m["sections"])
    assert fake.calls == []
    atts = _aplus_attempts(ids["job"])
    assert [(a["stage"], a["status"], a["error_code"], a["retry_count"]) for a in atts] == [("aplus_label", "failed", "INPUT_MISSING", 0)]
    assert _step(ids) == ("failed", "N4")


def test_f6_original_job_unchanged(env, fake):
    ids = _to_n3(env, aplus=False)
    _run(env, ids)
    assert _step(ids) == ("review", "N5") and fake.calls == [] and _aplus_attempts(ids["job"]) == []
    assert _q("SELECT count(*) AS n FROM job_aplus_pin WHERE job_id = :j", j=ids["job"])[0]["n"] == 0
    assert ids["c"].get(f"/v1/jobs/{ids['job']}").json()["aplus"] is None
