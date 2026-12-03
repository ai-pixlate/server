"""A+ 단계 감싸개(pipeline/handoff/aplus.py) — 규격 해시 대조 · 결과 / 실패 분류(공통 봉투 값 재사용) · 대체 경로 없음.

A+ 함수 본문은 바꾸지 않으므로, 분류 경로는 함수를 대역으로 바꿔(monkeypatch) 그 함수가 실제로 내는 모양(결과 status ·
기록 status · 오류 문자열 · 예외)을 흉내 낸다. 대상 0 경로는 실제 함수(압축 · 재검사)로 본다.
"""
from __future__ import annotations

import pytest
from PIL import Image

from pipeline.aplus.spec import load_spec
from pipeline.handoff import aplus as h
from pipeline.handoff.envelope import RETRYABLE_DEFAULT
from pipeline.types import AplusCompressResult, AplusCutoutResult, AplusLabelResult, AplusPlan, AplusRecheckResult

SPEC = load_spec()
SHA = SPEC.sha256
LABEL_CFG = {"aplus_label": {}}  # 실제 설정 검사는 대역으로 넘긴다(분류만 본다)


def _cfg():
    from pipeline.config import load_config

    return load_config()


def _plan(spec_version=None):
    return AplusPlan.model_validate({
        "status": "ok", "error": None,
        "checked": {"input_fingerprint": "f" * 64, "spec_version": spec_version or SPEC.version, "llm_called": False},
        "slots": [{"slot": 1, "template": "1A", "why": "w", "errors": [], "sources": [], "dropped": [], "flags": [],
                   "module": {"template": "1A", "layout": "default", "mirror": True,
                              "headline": {"text": "Short", "origin_block_keys": ["blk_1"]}}}]
        + [{"slot": i, "template": None, "why": "w", "module": None} for i in range(2, 8)],
    })


def _label_ok(spec_version=None):
    return AplusLabelResult.model_validate({
        "status": "ok", "labels": [],
        "checked": {"input_fingerprint": "f" * 64, "spec_version": spec_version or SPEC.version, "llm_called": True,
                    "sent_section_keys": []}})


def _label_failed():
    return AplusLabelResult.model_validate({
        "status": "failed", "labels": None, "error": "boom",
        "checked": {"input_fingerprint": "f" * 64, "spec_version": SPEC.version, "llm_called": True, "sent_section_keys": []}})


@pytest.fixture
def no_label_config(monkeypatch):
    monkeypatch.setattr(h._label, "validate_config", lambda cfg, need_api_key: "prompt")


# ── 규격 해시 대조 ──────────────────────────────────────────────────────


def test_spec_sha_mismatch_fails_input_invalid_without_running(monkeypatch, no_label_config):
    called = []
    monkeypatch.setattr(h._label, "run", lambda *a, **k: called.append(1))
    out = h.run_label(["s"], SPEC, LABEL_CFG, expected_spec_sha256="0" * 64)
    assert (out.outcome, out.failure.kind, out.failure.retryable, called) == ("failed", "input_invalid", False, [])
    assert out.implementation == {"spec_version": SPEC.version, "spec_sha256": SHA}  # 쓰려던 판 기록 · 다른 판으로 대체하지 않음
    out = h.run_compress(_plan(), SPEC, _cfg(), expected_spec_sha256="")
    assert out.failure.kind == "input_invalid"


def test_result_spec_version_must_match_used_spec(monkeypatch, no_label_config):
    monkeypatch.setattr(h._label, "run", lambda *a, **k: _label_ok("aplus-spec@other"))
    out = h.run_label(["s"], SPEC, LABEL_CFG, expected_spec_sha256=SHA)
    assert (out.outcome, out.failure.kind) == ("failed", "output_invalid")


def test_plan_spec_version_mismatch_is_input_invalid_for_downstream_stages():
    out = h.run_compress(_plan("aplus-spec@other"), SPEC, _cfg(), expected_spec_sha256=SHA)
    assert (out.outcome, out.failure.kind) == ("failed", "input_invalid")
    out = h.run_cutout(_plan("aplus-spec@other"), [], {}, "unused", SPEC, _cfg(), expected_spec_sha256=SHA)
    assert out.failure.kind == "input_invalid"


# ── 결과 · 실패 분류 ───────────────────────────────────────────────────


def test_no_sections_is_skipped_without_call(monkeypatch):
    monkeypatch.setattr(h._label, "run", lambda *a, **k: pytest.fail("부르면 안 된다"))
    out = h.run_label([], SPEC, LABEL_CFG, expected_spec_sha256=SHA)
    assert (out.outcome, out.target_count, out.skip_reason, out.failure, out.payload) == ("skipped", 0, "no_targets", None, None)
    out = h.run_plan([], [], [], SPEC, {}, expected_spec_sha256=SHA)
    assert out.outcome == "skipped"


@pytest.mark.parametrize("rec_status, kind", [("call_failed", "model_call_failed"), ("validation_failed", "response_invalid"),
                                              ("뭔가_새_값", "internal")])
def test_status_failed_kind_comes_from_stage_record(monkeypatch, no_label_config, rec_status, kind):
    seen = []

    def fake(sections, spec, cfg, *, llm=None, recorder=None):
        recorder({"stage": "aplus_label", "status": rec_status, "error": "boom"})
        return _label_failed()

    monkeypatch.setattr(h._label, "run", fake)
    out = h.run_label(["s"], SPEC, LABEL_CFG, expected_spec_sha256=SHA, recorder=seen.append)
    assert (out.outcome, out.failure.kind, out.failure.retryable, out.result) == ("failed", kind, RETRYABLE_DEFAULT[kind], None)
    assert seen and seen[0]["status"] == rec_status  # 호출자 기록기는 그대로 받는다


def test_config_input_and_unexpected_errors(monkeypatch):
    out = h.run_label(["s"], SPEC, {}, expected_spec_sha256=SHA, llm=object())  # [aplus_label] 없음
    assert out.failure.kind == "config_invalid"
    monkeypatch.setattr(h._label, "validate_config", lambda cfg, need_api_key: "prompt")
    monkeypatch.setattr(h._label, "run", lambda *a, **k: (_ for _ in ()).throw(ValueError("같은 section_key")))
    assert h.run_label(["s"], SPEC, LABEL_CFG, expected_spec_sha256=SHA).failure.kind == "input_invalid"
    monkeypatch.setattr(h._label, "run", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("??")))
    out = h.run_label(["s"], SPEC, LABEL_CFG, expected_spec_sha256=SHA)
    assert (out.failure.kind, out.failure.retryable) == ("internal", False)


def test_label_ok_is_completed_with_payload_and_spec(monkeypatch, no_label_config):
    monkeypatch.setattr(h._label, "run", lambda *a, **k: _label_ok())
    out = h.run_label(["s1", "s2"], SPEC, LABEL_CFG, expected_spec_sha256=SHA)
    assert (out.outcome, out.target_count, out.failure) == ("completed", 2, None)
    assert out.payload["status"] == "ok" and out.implementation["spec_sha256"] == SHA


def test_compress_regulation_failed_is_bundle_invalid(monkeypatch):
    plan = _plan()
    monkeypatch.setattr(h._compress, "find_targets", lambda slots, spec, over_ratio: [object()])

    def fake(plan, spec, cfg, *, regulation=None, llm=None, recorder=None):
        recorder({"stage": "aplus_compress", "status": "regulation_failed"})
        return AplusCompressResult.model_validate({"status": "failed", "slots": None, "error": "규제 사전 데이터 오류: MatchConflictError: x",
                                                   "checked": {"input_fingerprint": "f" * 64, "spec_version": SPEC.version,
                                                               "llm_called": False, "calls": 0}})

    monkeypatch.setattr(h._compress, "run", fake)
    out = h.run_compress(plan, SPEC, _cfg(), expected_spec_sha256=SHA, llm=object())
    assert (out.outcome, out.failure.kind, out.target_count) == ("failed", "bundle_invalid", 1)


def test_compress_no_targets_runs_real_function_and_is_skipped_with_payload():
    out = h.run_compress(_plan(), SPEC, _cfg(), expected_spec_sha256=SHA)  # 짧은 문구 — 압축 대상 없음 · 모델 호출 없음
    assert (out.outcome, out.skip_reason, out.target_count) == ("skipped", "no_targets", 0)
    assert out.result.status == "ok" and out.payload["fields"] == []  # 받은 칸을 그대로 돌려준 결과를 버리지 않는다


@pytest.mark.parametrize("error, kind", [("MatchConflictError: 같은 구간", "bundle_invalid"), ("PatternError: 패턴", "bundle_invalid"),
                                         ("GlossaryDataError: 원문 충돌", "input_invalid"), ("Other: ?", "internal")])
def test_recheck_data_error_keeps_original_kind(monkeypatch, error, kind):
    compressed = h._compress.run(_plan(), SPEC, _cfg())
    monkeypatch.setattr(h._recheck, "find_targets", lambda result: [object()])
    monkeypatch.setattr(h._recheck, "run", lambda *a, **k: AplusRecheckResult(status="failed", terms_checked=True, rules={}, error=error))
    out = h.run_recheck(compressed, {}, [], [], SPEC, expected_spec_sha256=SHA)
    assert (out.outcome, out.failure.kind) == ("failed", kind)


def test_recheck_without_changed_fields_is_skipped():
    compressed = h._compress.run(_plan(), SPEC, _cfg())
    out = h.run_recheck(compressed, {}, [], None, SPEC, expected_spec_sha256=SHA)
    assert (out.outcome, out.skip_reason, out.result.status) == ("skipped", "no_targets", "ok")


# ── 누끼 → 크롭 대체(AI 결정 12-02) · 실제 cutout.run 으로 네 경로 ───────────────────────────────


def _cut_setup(tmp_path, *, bbox=(10, 10, 40, 40), erased=True):
    from pipeline.types import Section

    sec = tmp_path / "s1.png"
    Image.new("RGB", (100, 80), (250, 250, 250)).save(sec)
    sections = [Section(section_key="s1", source_image_id=1, section_order=1, top_offset=0, height=80, width=100, image_path=str(sec))]
    er = {}
    if erased:
        er_path = tmp_path / "s1-erased.png"
        Image.new("RGB", (100, 80), (240, 240, 240)).save(er_path)
        er["s1"] = str(er_path)
    plan = AplusPlan.model_validate({
        "status": "ok", "error": None,
        "checked": {"input_fingerprint": "f" * 64, "spec_version": SPEC.version, "llm_called": False},
        "slots": [{"slot": 1, "template": "1A", "why": "w", "errors": [], "sources": [], "dropped": [], "flags": [],
                   "module": {"template": "1A", "layout": "default", "mirror": True,
                              "headline": {"text": "Short", "origin_block_keys": ["blk_1"]},
                              "image": {"section_key": "s1", "bbox": dict(zip("xywh", bbox)), "fit": "contain", "cutout": True}}}]
        + [{"slot": i, "template": None, "why": "w", "module": None} for i in range(2, 8)],
    })
    return plan, sections, er, tmp_path / "out"


class _Matting:
    def __init__(self, fail=None):
        self.fail, self.config = fail, {"adapter": "fake"}

    def __call__(self, image):
        if self.fail:
            raise self.fail
        a = Image.new("L", image.size, 0)
        a.paste(255, (2, 2, image.size[0] - 2, image.size[1] - 2))
        return a


def test_cutout_normal(tmp_path):
    plan, sections, er, out_dir = _cut_setup(tmp_path)
    out = h.run_cutout(plan, sections, er, out_dir, SPEC, _cfg(), expected_spec_sha256=SHA, matting=_Matting())
    assert (out.outcome, out.target_count, [i.status for i in out.result.items]) == ("completed", 1, ["ok"])
    assert "cutout_unavailable" not in out.implementation


def test_cutout_per_photo_failure_keeps_error_and_goes_to_crop(tmp_path):
    plan, sections, er, out_dir = _cut_setup(tmp_path)
    out = h.run_cutout(plan, sections, er, out_dir, SPEC, _cfg(), expected_spec_sha256=SHA, matting=_Matting(RuntimeError("모델 오류")))
    item = out.result.items[0]
    assert (out.outcome, item.status, item.source) == ("completed", "failed", "erased")  # 실패 기록 보존 · 크롭 원천
    assert item.error.startswith("RuntimeError") and "cutout_unavailable" not in out.implementation


def test_cutout_runtime_missing_goes_to_crop_and_keeps_kind(tmp_path, monkeypatch):
    plan, sections, er, out_dir = _cut_setup(tmp_path, erased=False)

    class NoRuntime:
        def __init__(self, model):
            raise h._cutout.CutoutModelNotAvailable("가중치 없음")

    monkeypatch.setattr(h._cutout, "RembgMatting", NoRuntime)
    out = h.run_cutout(plan, sections, er, out_dir, SPEC, _cfg(), expected_spec_sha256=SHA)  # 누끼 재시도를 기다리지 않음
    item = out.result.items[0]
    assert (out.outcome, out.failure, item.status, item.source) == ("completed", None, "failed", "original")
    assert item.error.startswith("CutoutModelNotAvailable") and item.flags  # 원본에서 자른 대체 사실 표시
    assert out.implementation["cutout_unavailable"]["kind"] == "dependency_unavailable"  # 성공으로 바꾸지 않음


def test_cutout_crop_impossible_is_separate_failure(tmp_path):
    plan, sections, er, out_dir = _cut_setup(tmp_path, bbox=(90, 70, 40, 40))  # 섹션 밖 — 크롭도 만들 수 없음
    out = h.run_cutout(plan, sections, er, out_dir, SPEC, _cfg(), expected_spec_sha256=SHA, matting=_Matting())
    assert (out.outcome, out.failure.kind) == ("failed", "input_invalid")


def test_crop_slot_prefers_erased_then_original_with_flag(tmp_path):
    from pipeline.types import BBox

    _, sections, er, _ = _cut_setup(tmp_path)
    s = sections[0]
    c = h.crop_slot(s, er["s1"], BBox(x=10, y=10, w=30, h=20))
    assert (c.source, c.flags, c.image.size) == ("erased", (), (30, 20))
    c = h.crop_slot(s, None, BBox(x=10, y=10, w=30, h=20))
    assert c.source == "original" and c.flags and c.image.getpixel((0, 0)) == (250, 250, 250)
    with pytest.raises(ValueError):
        h.crop_slot(s, None, BBox(x=90, y=70, w=30, h=20))


# ── StageReport(단계 이름 aplus_* · AI-32) ─────────────────────────────────────


def test_stage_report_for_each_outcome(monkeypatch, no_label_config):
    ident = {"execution_id": "r1", "attempt_id": "a1", "stage": "aplus_label"}
    manifest = {"k": "v"}
    skipped = h.stage_report(h.run_label([], SPEC, LABEL_CFG, expected_spec_sha256=SHA), step="label", identity=ident, manifest=manifest)
    assert (skipped.stage, skipped.outcome, skipped.skip_reason, skipped.payload) == ("aplus_label", "skipped", "no_targets", {})
    monkeypatch.setattr(h._label, "run", lambda *a, **k: _label_ok())
    done = h.stage_report(h.run_label(["s"], SPEC, LABEL_CFG, expected_spec_sha256=SHA), step="label", identity=ident, manifest=manifest)
    assert done.outcome == "completed" and done.payload["status"] == "ok" and done.implementation["spec_sha256"] == SHA
    bad = h.stage_report(h.run_label(["s"], SPEC, LABEL_CFG, expected_spec_sha256="0" * 64), step="label", identity=ident, manifest=None)
    assert (bad.outcome, bad.failure.kind, bad.payload) == ("failed", "input_invalid", None)
    with pytest.raises(ValueError):
        h.stage_report(bad and h.run_label([], SPEC, LABEL_CFG, expected_spec_sha256=SHA), step="plan", identity=ident, manifest=manifest)


def test_cutout_no_request_is_skipped_and_items_stay_in_completed(monkeypatch):
    out = h.run_cutout(_plan(), [], {}, "unused", SPEC, _cfg(), expected_spec_sha256=SHA)  # 누끼 요청 없음 — 실제 함수
    assert (out.outcome, out.skip_reason) == ("skipped", "no_targets")
    monkeypatch.setattr(h._cutout, "targets", lambda plan: [object()])
    monkeypatch.setattr(h._cutout, "run", lambda *a, **k: AplusCutoutResult())
    out = h.run_cutout(_plan(), [], {}, "unused", SPEC, _cfg(), expected_spec_sha256=SHA)
    assert (out.outcome, out.target_count) == ("completed", 1)
