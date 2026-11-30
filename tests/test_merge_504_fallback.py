"""③ llm_assist 최종 504 → 섹션 heuristic_v2 대체(사용자 결정 2026-11-30).

실제 SDK + 모킹 HTTP 전송(tests/test_gemini_retry.py와 같은 방식)으로 #170 재요청이 끝난 뒤의 동작을 본다.
Gemini · DB · 브로커를 호출하지 않는다.
"""
import json
import logging
from types import SimpleNamespace

import httpx
import pytest

from pipeline import analyze as an
from pipeline import config as cfgmod
from pipeline.handoff.validate import validate_report
from pipeline.stages import merge
from pipeline.types import BBox, OcrRegion, OcrResult, Section, SourceImage, SplitResult
from pipeline.vlm import GeminiMergeAssistant, LlmReply, VlmError


def R(key, x, y, w, h, text):
    return OcrRegion(region_key=key, text=text, score=0.9,
                     poly=[(x, y), (x + w, y), (x + w, y + h), (x, y + h)], bbox=BBox(x=x, y=y, w=w, h=h))


def SEC(key="sec_1_01", order=1, top=0, height=1000):
    return Section(section_key=key, source_image_id=1, section_order=order, top_offset=top, height=height,
                   width=1000, image_path="unused.png")


def CFG():
    cfg = cfgmod.load_config()
    cfg["merge"].update(xycut=False, fullwidth=False, num_o=False)
    return cfg


REGIONS = [
    R("reg_0001", 100, 0, 300, 40, "피부 진정"),
    R("reg_0002", 100, 100, 400, 20, "첫째 줄 문장이"),
    R("reg_0003", 100, 150, 400, 20, "이어지는 문장."),
    R("reg_0004", 100, 300, 200, 40, "10종 쿨링성분"),
    R("reg_0005", 330, 305, 40, 30, "으로"),
]
OCR = OcrResult(section_key="sec_1_01", regions=REGIONS)
PLAN = [(["피부 진정"], "title"), (["첫째 줄 문장이", "이어지는 문장."], "body"), (["10종 쿨링성분", "으로"], "caption")]


def plan_response(payload: str, plan=PLAN) -> str:
    by_text = {b["text"]: b["id"] for b in json.loads(payload)["blocks"]}
    return json.dumps({"blocks": [{"members": [by_text[t] for t in texts], "role": role} for texts, role in plan]},
                      ensure_ascii=False)


class PlanLlm:
    def __init__(self, plan=PLAN):
        self.plan, self.calls = plan, 0

    def __call__(self, prompt, payload):
        self.calls += 1
        return LlmReply(plan_response(payload, self.plan), {"total_token_count": 1})


def error_body(code, status):
    return {"error": {"code": code, "status": status, "message": "synthetic API failure", "details": []}}


@pytest.fixture
def wire(monkeypatch):
    """SDK 직하단 전송을 대체한다. events: 200 | HTTP 코드 | (코드, status) | 예외. 200의 응답문은 text(payload)로 만든다."""
    monkeypatch.setenv("GEMINI_API_KEY", "test-key-not-real")
    monkeypatch.setenv("GOOGLE_GENAI_USE_VERTEXAI", "false")
    state = SimpleNamespace(events=[], calls=[], sleeps=[], text=None)

    def send(_client, request, **kwargs):
        state.calls.append(request)
        if not state.events:
            raise AssertionError("예정한 횟수보다 많은 실제 SDK HTTP 전송")
        event = state.events.pop(0)
        if isinstance(event, Exception):
            raise event
        if event == 200:
            body = json.loads(request.content)
            payload = body["contents"][0]["parts"][1]["text"]
            text = state.text(payload) if callable(state.text) else state.text
            return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": text}], "role": "model"},
                                                             "finishReason": "STOP"}]}, request=request)
        code, status = event if isinstance(event, tuple) else (event, "DEADLINE_EXCEEDED" if event == 504 else "UNAVAILABLE")
        return httpx.Response(code, json=error_body(code, status), request=request)

    monkeypatch.setattr(httpx.Client, "send", send)
    from pipeline import vlm
    monkeypatch.setattr(vlm.time, "sleep", state.sleeps.append)
    return state


@pytest.fixture
def gemini():
    obj = GeminiMergeAssistant("gemini-test", 0, CFG()["merge"]["llm_timeout_s"])
    yield obj
    if obj._client is not None:
        obj._client.close()


def heuristic_only(sec=None, ocr=OCR):
    return merge.run(sec or SEC(), ocr, CFG(), use_llm=False)


# ---------------------------------------------------------------------------
# 504 → 재요청 소진 → 휴리스틱 결과로 진행
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("events", [[504, 504], [503, 504], [httpx.ReadTimeout("read"), 504]])
def test_final_504_after_retry_uses_heuristic_and_records(wire, gemini, events, caplog):
    wire.events = list(events)
    recs, fallbacks = [], []
    with caplog.at_level(logging.WARNING, logger="pipeline.stages.merge"):
        got = merge.run(SEC(), OCR, CFG(), llm=gemini, recorder=recs.append, fallbacks=fallbacks)
    assert len(wire.calls) == 2 and wire.sleeps == [1.0], "#170 재요청 횟수 · 대기는 그대로"
    assert got == heuristic_only(), "대체 결과는 해당 섹션의 heuristic_v2 결과 그대로"
    assert [r.model_dump() for r in got.blocks[0].source_lines[0].regions] == [REGIONS[0].model_dump()], "원본 OCR 텍스트 · 좌표 불변"
    [fb] = fallbacks
    assert fb["kind"] == merge.MERGE_FALLBACK_KIND == "merge_llm_heuristic_v2"
    assert (fb["source_image_id"], fb["section_key"], fb["http_code"], fb["status"], fb["attempts"]) == (
        1, "sec_1_01", 504, "DEADLINE_EXCEEDED", 2)
    assert fb["request_id"] and "504" in fb["cause"]
    rec = recs[-1]
    assert rec["status"] == "call_failed" and rec["response_text"] is None and "504" in rec["error"]
    assert rec["fallback"] == fb
    assert rec["result"]["block_map"] == {b.block_key: b.block_key for b in got.blocks}
    assert "heuristic_v2 대체" in caplog.text and "sec_1_01" in caplog.text


def test_fallback_happens_without_collector_and_still_logs(wire, gemini, caplog):
    wire.events = [504, 504]
    with caplog.at_level(logging.WARNING, logger="pipeline.stages.merge"):
        assert merge.run(SEC(), OCR, CFG(), llm=gemini) == heuristic_only()
    assert "heuristic_v2 대체" in caplog.text


def test_fallback_record_write_failure_is_not_hidden(wire, gemini):
    wire.events = [504, 504]

    def broken(rec):
        raise OSError("디스크 가득 참")

    with pytest.raises(OSError, match="디스크"):
        merge.run(SEC(), OCR, CFG(), llm=gemini, recorder=broken, fallbacks=[])


# ---------------------------------------------------------------------------
# Gemini 정상 응답 → 기존 결과와 같다
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("events", [[200], [504, 200]])
def test_success_is_unchanged(wire, gemini, events):
    wire.events = list(events)
    wire.text = plan_response
    fallbacks, recs = [], []
    got = merge.run(SEC(), OCR, CFG(), llm=gemini, recorder=recs.append, fallbacks=fallbacks)
    assert got == merge.run(SEC(), OCR, CFG(), llm=PlanLlm()), "Gemini 정상 응답이면 대체 전과 같은 결과"
    assert fallbacks == [] and recs[-1]["status"] == "ok" and "fallback" not in recs[-1]
    assert [b.role for b in got.blocks] == ["title", "body", "caption"]


# ---------------------------------------------------------------------------
# 비대상 오류 → 기존 실패 처리(VlmError 전파) 유지
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("events", [
    [503, 503], [500, 500], [502, 502], [408, 408], [504, 503],
    [httpx.ReadTimeout("read"), httpx.ReadTimeout("read")], [httpx.ConnectError("conn"), httpx.ConnectError("conn")],
    [(400, "INVALID_ARGUMENT")], [(401, "UNAUTHENTICATED")], [(403, "PERMISSION_DENIED")], [(404, "NOT_FOUND")],
    [(429, "RESOURCE_EXHAUSTED")],
])
def test_non_target_call_errors_still_propagate(wire, gemini, events):
    wire.events = list(events)
    recs, fallbacks = [], []
    with pytest.raises(VlmError):
        merge.run(SEC(), OCR, CFG(), llm=gemini, recorder=recs.append, fallbacks=fallbacks)
    assert fallbacks == [] and recs[-1]["status"] == "call_failed" and "fallback" not in recs[-1]


def test_response_validation_error_still_propagates(wire, gemini):
    wire.events = [200]
    wire.text = "not JSON"
    fallbacks = []
    with pytest.raises(merge.LlmResponseError):
        merge.run(SEC(), OCR, CFG(), llm=gemini, fallbacks=fallbacks)
    assert fallbacks == [] and len(wire.calls) == 1


def test_missing_api_key_still_propagates(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    fallbacks = []
    with pytest.raises(VlmError, match="GEMINI_API_KEY"):
        merge.run(SEC(), OCR, CFG(), llm=GeminiMergeAssistant("gemini-test", 0, 90), fallbacks=fallbacks)
    assert fallbacks == []


def test_config_error_still_raises_before_any_call():
    cfg = CFG()
    cfg["merge"]["llm_temperature"] = True
    with pytest.raises(ValueError, match="llm_temperature"):
        merge.run(SEC(), OCR, cfg, llm=PlanLlm(), fallbacks=[])


def test_504_without_exhausted_attempts_is_not_a_fallback():
    """전송 횟수 기록이 없는(또는 한도 미만인) 504는 #170 재요청 경로를 거쳤는지 알 수 없어 대체하지 않는다."""
    from google.genai.errors import ServerError

    for attempts in (None, 1):
        err = ServerError(504, error_body(504, "DEADLINE_EXCEEDED"))
        if attempts is not None:
            err.gemini_attempts = attempts

        def llm(prompt, payload, err=err):
            raise VlmError("LLM 호출 실패", err) from err

        fallbacks = []
        with pytest.raises(VlmError):
            merge.run(SEC(), OCR, CFG(), llm=llm, fallbacks=fallbacks)
        assert fallbacks == []
    assert merge.heuristic_fallback_cause(VlmError("기록된 호출 실패를 재생: 504")) is None


def test_fallback_cause_is_capped():
    """제공자 오류 본문이 길어도 대체 기록 cause는 MERGE_FALLBACK_CAUSE_MAX자까지만 남긴다."""
    from google.genai.errors import ServerError

    err = ServerError(504, error_body(504, "DEADLINE_EXCEEDED" + "x" * 5000))
    err.gemini_attempts = merge.GEMINI_MAX_ATTEMPTS
    fb = merge.heuristic_fallback_cause(VlmError("LLM 호출 실패", err))
    assert fb is not None and len(fb["cause"]) == merge.MERGE_FALLBACK_CAUSE_MAX
    assert fb["cause"].startswith("ServerError: 504") and fb["http_code"] == 504

# ---------------------------------------------------------------------------
# analyze(): 일부 섹션 실패 + 나머지 성공 → 결과 보존
# ---------------------------------------------------------------------------
def test_analyze_keeps_successful_sections_and_records_failed_one(monkeypatch, tmp_path, wire, gemini):
    secs = [SEC("sec_1_01", 1, 0, 500), SEC("sec_1_02", 2, 500, 500), SEC("sec_1_03", 3, 1000, 500)]
    split = SplitResult(source_image_id=1, source_width=1000, source_height=1500, sections=secs)
    regions = {
        "sec_1_01": [R("reg_0001", 100, 0, 400, 20, "위 제목"), R("reg_0002", 100, 300, 400, 20, "위 본문")],
        "sec_1_02": [R("reg_0001", 100, 0, 400, 20, "가운데 제목"), R("reg_0002", 100, 300, 400, 20, "가운데 본문")],
        "sec_1_03": [R("reg_0001", 100, 0, 400, 20, "아래 제목"), R("reg_0002", 100, 300, 400, 20, "아래 본문")],
    }
    monkeypatch.setattr(an.section_split, "run", lambda src, cfg, out: split)
    monkeypatch.setattr(an.ocr, "run", lambda sec, cfg, **_: OcrResult(section_key=sec.section_key, regions=regions[sec.section_key]))
    plans = {"위": [(["위 제목"], "title"), (["위 본문"], "body")], "아래": [(["아래 제목"], "title"), (["아래 본문"], "body")]}
    wire.events = [200, 504, 504, 200]  # 1번 섹션 성공 · 2번 섹션 504 두 번(재요청 소진) · 3번 섹션 성공
    wire.text = lambda payload: plan_response(payload, plans["위" if "위 제목" in payload else "아래"])
    fallbacks, merge_fallbacks = [], []
    res = an.analyze([SourceImage(source_image_id=1, upload_order=1, path="unused.png")], CFG(), tmp_path, llm=gemini,
                     fallbacks=fallbacks, merge_fallbacks=merge_fallbacks)
    assert len(wire.calls) == 4
    by_sec = {k: [b for b in res.blocks if b.section_key == k] for k in regions}
    assert [b.role for b in by_sec["sec_1_01"]] == ["title", "body"]
    assert [b.role for b in by_sec["sec_1_03"]] == ["title", "body"]
    heur = heuristic_only(secs[1], OcrResult(section_key="sec_1_02", regions=regions["sec_1_02"]))
    assert [(b.source_ko, b.role, b.bbox, b.source_lines) for b in by_sec["sec_1_02"]] == [
        (b.source_ko, b.role, b.bbox, b.source_lines) for b in heur.blocks]
    assert {r.region_key: (r.text, r.bbox) for b in res.blocks for ln in b.source_lines for r in ln.regions
            if b.section_key == "sec_1_02"} == {r.region_key: (r.text, r.bbox) for r in regions["sec_1_02"]}
    assert [b.block_key for b in res.blocks] == [f"blk_{i:03d}" for i in range(1, len(res.blocks) + 1)]
    assert fallbacks == [] and [(f["section_key"], f["attempts"]) for f in merge_fallbacks] == [("sec_1_02", 2)]
    statuses = {k: json.loads((tmp_path / "merge_debug" / f"{k}.json").read_text(encoding="utf-8"))["status"] for k in regions}
    assert statuses == {"sec_1_01": "ok", "sec_1_02": "call_failed", "sec_1_03": "ok"}
    rec = json.loads((tmp_path / "merge_debug" / "sec_1_02.json").read_text(encoding="utf-8"))
    assert rec["fallback"]["kind"] == "merge_llm_heuristic_v2"


def test_analyze_non_target_error_still_fails_whole_run(monkeypatch, tmp_path, wire, gemini):
    secs = [SEC("sec_1_01", 1, 0, 500), SEC("sec_1_02", 2, 500, 500)]
    split = SplitResult(source_image_id=1, source_width=1000, source_height=1000, sections=secs)
    monkeypatch.setattr(an.section_split, "run", lambda src, cfg, out: split)
    monkeypatch.setattr(an.ocr, "run", lambda sec, cfg, **_: OcrResult(section_key=sec.section_key, regions=REGIONS[:1]))
    wire.events = [503, 503]
    merge_fallbacks = []
    with pytest.raises(VlmError):
        an.analyze([SourceImage(source_image_id=1, upload_order=1, path="unused.png")], CFG(), tmp_path, llm=gemini,
                   merge_fallbacks=merge_fallbacks)
    assert merge_fallbacks == [] and len(wire.calls) == 2


# ---------------------------------------------------------------------------
# 인계(run_analyze) · BE 검증: Fallback 사용 이력
# ---------------------------------------------------------------------------
def test_handoff_example_records_merge_fallbacks_and_matches_no_llm_result(tmp_path):
    from pipeline.handoff import examples

    results = examples.generate(tmp_path / "out", tmp_path / "work")
    assert results["analyze.completed_merge_fallback"] == []
    doc = json.loads((tmp_path / "out" / "analyze.completed_merge_fallback.json").read_text(encoding="utf-8"))
    base = json.loads((tmp_path / "out" / "analyze.completed.json").read_text(encoding="utf-8"))
    p = doc["report"]["payload"]
    assert doc["report"]["outcome"] == "completed"
    assert p["summary"]["merge_fallbacks"] == 2 and p["split_fallbacks"] == []
    assert [(f["section_key"], f["http_code"], f["attempts"]) for f in p["merge_fallbacks"]] == [("sec_1_01", 504, 2), ("sec_1_02", 504, 2)]
    assert p["analyze_result"]["blocks"] == base["report"]["payload"]["analyze_result"]["blocks"], "LLM 없이 돌린 결과와 같다"
    assert base["report"]["payload"]["merge_fallbacks"] == []


def test_be_validation_rejects_mismatched_merge_fallback(tmp_path):
    from pipeline.handoff import examples

    case = next(c for c in examples.cases((tmp_path / "w").resolve()) if c[0] == "analyze.completed_merge_fallback")
    _, req, fn = case
    rep = fn(json.loads(json.dumps(req)))
    assert validate_report(rep, req) == []
    for bad in ({"section_key": "sec_9_01"}, {"source_image_id": 2}, {"kind": "section_split_whole_image"}):
        broken = rep.model_copy(deep=True)
        broken.payload["merge_fallbacks"][0].update(bad)
        assert any("③ 대체 기록" in x for x in validate_report(broken, req)), bad
    dup = rep.model_copy(deep=True)
    dup.payload["merge_fallbacks"][1] = dict(dup.payload["merge_fallbacks"][0])
    assert any("섹션 중복" in x for x in validate_report(dup, req))


@pytest.mark.parametrize("bad", [
    [None], ["sec_1_01"], [{"kind": "merge_llm_heuristic_v2"}],
    [{"kind": "merge_llm_heuristic_v2", "section_key": None, "source_image_id": None}],
    [{"kind": "merge_llm_heuristic_v2", "section_key": ["sec_1_01"], "source_image_id": 1}],
    None, {"section_key": "sec_1_01"}, "sec_1_01",
])
def test_be_validation_reports_malformed_merge_fallbacks_without_raising(tmp_path, bad):
    """형식이 틀린 기록은 예외가 아니라 검증 오류 목록으로 돌려준다 — 키가 빠진 항목(None == None)도 통과시키지 않는다."""
    from pipeline.handoff import examples

    _, req, fn = next(c for c in examples.cases((tmp_path / "w").resolve()) if c[0] == "analyze.completed_merge_fallback")
    rep = fn(json.loads(json.dumps(req)))
    broken = rep.model_copy(deep=True)
    broken.payload["merge_fallbacks"] = bad
    assert any("③ 대체 기록" in x for x in validate_report(broken, req)), bad


# ---------------------------------------------------------------------------
# N2 워커: 인계 payload에 merge_fallbacks를 싣는다(DB 없이 작업 계층만)
# ---------------------------------------------------------------------------
@pytest.fixture
def be_dependencies():
    for module in ("sqlalchemy", "redis", "celery", "boto3", "psycopg"):
        pytest.importorskip(module, reason="BE 환경에서 실행할 작업 계층 회귀 테스트")


def each_alone(payload: str) -> str:
    return json.dumps({"blocks": [{"members": [b["id"]], "role": "body"} for b in json.loads(payload)["blocks"]]})


def test_analyze_worker_puts_merge_fallbacks_in_payload(be_dependencies, monkeypatch, tmp_path, wire):
    from contextlib import nullcontext
    from unittest.mock import Mock

    from app import ai_adapters, execution
    from app.flows import analysis

    secs = [SEC("sec_1_01", 1, 0, 500), SEC("sec_1_02", 2, 500, 500)]
    split = SplitResult(source_image_id=1, source_width=1000, source_height=1000, sections=secs)
    monkeypatch.setattr(an.section_split, "run", lambda src, cfg, out: split)
    monkeypatch.setattr(an.ocr, "run", lambda sec, cfg, **_: OcrResult(section_key=sec.section_key, regions=REGIONS[:2]))
    wire.events = [504, 504, 200]  # 1번 섹션 최종 504 → 대체, 2번 섹션 성공
    wire.text = each_alone
    real = ai_adapters.PipelineAnalyzer(cfg=CFG(), use_llm=True)
    src = SourceImage(source_image_id=1, upload_order=1, path="unused.png")

    class Analyzer:
        impl_version = real.impl_version

        def analyze_with_fallbacks(self, sources, out_dir, *, merge_fallbacks=None):
            return real.analyze_with_fallbacks([src], out_dir, merge_fallbacks=merge_fallbacks)

    lease = SimpleNamespace(manifest={"sources": [], "target_country": "US", "regulatory_class": "cosmetic"},
                            epoch=1, fingerprint="test", attempt_id=7)
    monkeypatch.setattr(execution, "acquire", lambda *args: lease)
    monkeypatch.setattr(analysis, "build_bundle", lambda *args: {})
    monkeypatch.setattr(analysis, "get_store", lambda: None)
    monkeypatch.setattr(ai_adapters, "analyzer", lambda: Analyzer())
    monkeypatch.setattr(analysis.common, "Heartbeat", lambda *args: nullcontext(SimpleNamespace(lost=False)))
    monkeypatch.setattr(analysis.analysis_progress, "ProgressReporter", Mock(side_effect=RuntimeError("no Redis")))
    sent = []
    monkeypatch.setattr(analysis, "submit", lambda lease_, env, files=None: sent.append(env))
    monkeypatch.setattr(analysis, "report", lambda attempt_id, r: r)
    failed = Mock(return_value=[])
    monkeypatch.setattr(execution, "fail_attempt", failed)
    analysis.execute_analyze(7)
    failed.assert_not_called()
    [env] = sent
    assert env.outcome == "done" and len(wire.calls) == 3
    assert env.payload["split_fallbacks"] == []
    assert [(f["kind"], f["section_key"], f["http_code"], f["attempts"]) for f in env.payload["merge_fallbacks"]] == [
        ("merge_llm_heuristic_v2", "sec_1_01", 504, 2)]
    assert {b["section_key"] for b in env.payload["analyze_result"]["blocks"]} == {"sec_1_01", "sec_1_02"}
