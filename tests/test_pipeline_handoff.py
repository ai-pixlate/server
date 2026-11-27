"""운영 인계 어댑터 계약 테스트 — 합성 입력 · 가짜 모델(실제 모델 · GPU · BE 연결 아님)."""
from __future__ import annotations

import copy
import io
import json
import math
import threading
from pathlib import Path

import pytest
from PIL import Image

from pipeline import glossary as gl
from pipeline.handoff import analysis, downstream, examples as ex, judgment, translation
from pipeline.handoff.bundle import BundleError, bundle_content_sha256, check_bundle
from pipeline.handoff.canonical import CanonicalError, canonical_json, sha256_canonical
from pipeline.handoff.envelope import StageReport
from pipeline.handoff.validate import validate_report
from pipeline.vlm import LlmReply, VlmError

REPO = Path(__file__).resolve().parents[1]
COMMITTED = REPO / "pipeline" / "samples" / "handoff"


@pytest.fixture(scope="module")
def generated(tmp_path_factory):
    work = tmp_path_factory.mktemp("work")
    out = tmp_path_factory.mktemp("examples")
    results = ex.generate(out, work_root=work)
    return out, results, work


# ---------------------------------------------------------------------------
# JCS
# ---------------------------------------------------------------------------
def test_jcs_numbers_and_key_order():
    assert canonical_json({"b": [1, 0.98, 1e-7, 1e21, 123.0, -0.5, 0.000001], "a": None}) == \
        '{"a":null,"b":[1,0.98,1e-7,1e+21,123,-0.5,0.000001]}'
    assert canonical_json({"é": 1, "z": 2, "\U0001F600": 3, "｡": 4}) == '{"z":2,"é":1,"😀":3,"｡":4}'  # UTF-16 코드 단위 순
    assert canonical_json("한\n") == '"한\\n"'  # 문자열은 정규화하지 않는다


@pytest.mark.parametrize("bad", [math.nan, math.inf, {1: "x"}, {"a": object()}])
def test_jcs_rejects(bad):
    with pytest.raises(CanonicalError):
        canonical_json(bad)


# ---------------------------------------------------------------------------
# 봉투 불변식
# ---------------------------------------------------------------------------
def _base(**kw):
    m = {"stage": "label"}
    d = dict(execution_id="e", attempt_id="a", stage="label", input_manifest=m, input_manifest_sha256=sha256_canonical(m),
             outcome="completed", target_count=1, payload={})
    d.update(kw)
    return d


@pytest.mark.parametrize("kw", [
    {"outcome": "failed"},  # failure 없음
    {"outcome": "skipped", "target_count": 0},  # skip_reason 없음
    {"outcome": "skipped", "skip_reason": "x", "target_count": 2},
    {"payload": None},
    {"input_manifest_sha256": "0" * 64},
    {"outcome": "failed", "failure": {"kind": "internal", "retryable": False, "message": "m"}, "skip_reason": "x"},
])
def test_report_invariants(kw):
    with pytest.raises(ValueError):
        StageReport(**_base(**kw))


# ---------------------------------------------------------------------------
# 예제 — 생성 · 검증 · 커밋본 재현
# ---------------------------------------------------------------------------
def test_every_example_passes_be_validation(generated):
    _, results, _ = generated
    assert results and all(v == [] for v in results.values()), {k: v for k, v in results.items() if v}


def test_committed_examples_match_regeneration(generated):
    out, _, _ = generated
    got = sorted(p.name for p in out.glob("*.json"))
    want = sorted(p.name for p in COMMITTED.glob("*.json"))
    assert got == want
    for name in got:
        a = json.loads((out / name).read_text(encoding="utf-8"))
        b = json.loads((COMMITTED / name).read_text(encoding="utf-8"))
        assert a == b, name


def test_example_pngs_are_uncompressed(generated):
    """예제가 해시를 싣는 PNG는 모두 무압축 — 압축 출력은 OS마다 달라 커밋본을 재현하지 못한다(pipeline/pngio.py).
    새 저장 지점이 save_png를 거치지 않으면 여기서 걸린다."""
    _, _, work = generated
    pngs = sorted(work.rglob("*.png"))
    assert pngs
    for p in pngs:
        with Image.open(p) as im:
            ref = io.BytesIO()
            im.save(ref, format="PNG", compress_level=0)
        assert p.read_bytes() == ref.getvalue(), p.relative_to(work).as_posix()


def _doc(generated, name):
    out, _, work = generated
    return json.loads((out / f"{name}.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("name, outcome", [
    ("analyze.completed", "completed"), ("analyze.completed_split_fallback", "completed"), ("analyze.failed_input_hash", "failed"),
    ("judge.completed", "completed"), ("judge.completed_local_failed", "completed"), ("judge.failed_bundle_hash", "failed"),
    ("label.skipped_no_blocks", "skipped"), ("label.failed_model", "failed"), ("logo.skipped_all_label", "skipped"),
    ("inpaint.completed", "completed"), ("inpaint.skipped_empty_mask", "skipped"), ("inpaint.failed_model", "failed"),
    ("style.skipped_no_targets", "skipped"), ("translate.failed_partial", "failed"), ("translate.completed_retry_target_only", "completed"),
    ("translate.skipped_no_targets", "skipped"),
    ("translation_review.completed", "completed"), ("translation_review.completed_no_check_items", "completed"),
    ("translation_review.skipped_no_targets", "skipped"), ("translation_review.failed_response_invalid", "failed"),
    ("translation_review.failed_output_truncated", "failed"), ("translation_review.failed_input_too_large", "failed"),
    ("translation_review.failed_chunk_call", "failed"),
])
def test_example_outcomes(generated, name, outcome):
    assert _doc(generated, name)["report"]["outcome"] == outcome


def test_split_fallback_is_whole_image_and_recorded(generated):
    p = _doc(generated, "analyze.completed_split_fallback")["report"]["payload"]
    secs = p["analyze_result"]["sections"]
    assert len(secs) == 1 and secs[0]["top_offset"] == 0 and secs[0]["height"] == 800
    assert p["split_fallbacks"][0]["kind"] == "section_split_whole_image"
    assert p["analyze_result"]["blocks"], "대체 섹션도 OCR · 병합을 수행한다"


def test_judge_findings_one_per_item_and_regulatory_once(generated):
    s = _doc(generated, "judge.completed")["report"]["payload"]["sections"]
    for sec in s:
        types = [f["content_type"] for f in sec["content_findings"]["findings"]]
        assert len(types) == len(set(types)) and sum(t.startswith("local_") for t in types) == 8
    # 감싸기: 허용 표현이 금지 표현을 완전히 감싸면 판정 행이 없다 — 원시 근거는 보존
    sec2 = s[1]
    assert sec2["verdicts"] == [] and sec2["bucket_recommendation"] == "include"
    assert sec2["audit"]["suppressed"][0]["rule"] == "allowed_wrap" and len(sec2["audit"]["matches"]) == 2


def test_judge_local_failure_excludes_but_report_completes(generated):
    p = _doc(generated, "judge.completed_local_failed")["report"]["payload"]
    for sec in p["sections"]:
        assert sec["local_status"] == "failed" and sec["bucket_recommendation"] == "exclude"
        assert "local_judgment_failed" in sec["recommendation_basis"]
        assert not any(f["content_type"].startswith("local_") for f in sec["content_findings"]["findings"])  # uncertain · absent로 바꾸지 않음


def test_judge_local_not_checked_does_not_exclude(generated):
    p = _doc(generated, "judge.completed_local_not_checked")["report"]["payload"]
    sec2 = p["sections"][1]
    assert sec2["local_status"] == "not_checked" and sec2["bucket_recommendation"] == "include"


def test_translate_retry_returns_only_targets(generated):
    p = _doc(generated, "translate.completed_retry_target_only")["report"]["payload"]
    assert [b["block_key"] for b in p["blocks"]] == ["blk_003"]
    assert [x["block_key"] for x in p["preserved"]] == ["blk_001", "blk_002"]


def test_translate_partial_keeps_successes(generated):
    r = _doc(generated, "translate.failed_partial")["report"]
    by = {b["block_key"]: b for b in r["payload"]["blocks"]}
    assert by["blk_003"]["outcome"] == "failed" and by["blk_003"]["trans_1"] is None
    assert by["blk_001"]["outcome"] == "completed" and by["blk_001"]["trans_1"]
    assert r["failure"]["targets"] == ["blk_003"]


def test_inpaint_skip_references_original_background(generated):
    r = _doc(generated, "inpaint.skipped_empty_mask")["report"]
    assert r["source_refs"][0]["ref"] == "section_image"
    assert {a["kind"] for a in r["artifacts"]} == {"delete_mask", "protect_mask"}


def test_style_has_no_role_defaults(generated):
    p = _doc(generated, "style.completed")["report"]["payload"]
    for b in p["blocks"]:
        for k, v in b["null_reasons"].items():
            assert b[k] is None and v


# ---------------------------------------------------------------------------
# 검증기 — 변조 거절
# ---------------------------------------------------------------------------
def _rerun(generated, name, tag="r"):
    """예제 요청을 실제 경로로 다시 실행(커밋본은 경로를 바꿨으므로 생성 폴더의 사례를 다시 만든다)."""
    _, _, work = generated
    for n, req, fn in ex.cases(Path(work).resolve() / f"rerun-{tag}" / name.replace(".", "_")):
        if n == name:
            return req, fn(copy.deepcopy(req))
    raise KeyError(name)


def test_validator_rejects_tampering(generated):
    req, rep = _rerun(generated, "translate.completed")
    d = rep.model_dump(mode="json")
    d2 = copy.deepcopy(d)
    d2["payload"]["blocks"].pop()
    assert validate_report(d2, req)
    d3 = copy.deepcopy(d)
    d3["attempt_id"] = "other"
    assert validate_report(d3, req)
    req2, rep2 = _rerun(generated, "judge.completed")
    d4 = rep2.model_dump(mode="json")
    d4["payload"]["sections"][0]["audit"]["matches"][0]["matched_text"] = "변조"
    assert validate_report(d4, req2)
    d5 = rep2.model_dump(mode="json")
    d5["payload"]["sections"][0]["content_findings"]["findings"][0]["content_type"] = "before_after"
    assert validate_report(d5, req2)


def test_validator_remeasures_artifacts(generated):
    req, rep = _rerun(generated, "inpaint.completed")
    Path(rep.artifacts[0].path).write_bytes(b"not a png")
    assert any("해시" in p for p in validate_report(rep, req))


# ---------------------------------------------------------------------------
# 단계별 경계
# ---------------------------------------------------------------------------
@pytest.fixture()
def cfg():
    return ex.config()


def test_expected_manifest_mismatch_is_input_invalid(generated, cfg):
    _, _, work = generated
    req = next(r for n, r, _ in ex.cases(Path(work).resolve() / "m1") if n == "label.completed")
    req["expected_input_manifest_sha256"] = "0" * 64
    rep = downstream.run_label(req, cfg, llm=ex.FakeLabel())
    assert rep.outcome == "failed" and rep.failure.kind == "input_invalid" and "지문" in rep.failure.message


def test_judge_rejects_matched_scope(generated, cfg):
    _, _, work = generated
    req = next(r for n, r, _ in ex.cases(Path(work).resolve() / "j1") if n == "judge.completed")
    cfg["judge"]["call_scope"] = "matched"
    rep = judgment.run_judgment(req, cfg, llm=ex.FakeJudge())
    assert rep.failure.kind == "config_invalid"


def test_bundle_rejects_overrides_and_same_text_conflict():
    b = ex.bundle()
    b["rules"]["overrides"] = [{"keep": "RG-901", "drop": ["RG-902"], "basis": "x"}]
    b["bundle_sha256"] = bundle_content_sha256(b)
    with pytest.raises(BundleError, match="overrides"):
        check_bundle(b, target_country="US")
    b = ex.bundle()
    b["regulation"]["entries"][3]["variant_ko"] = ["가짜 치료"]  # allowed가 금지 항목과 정규화 결과가 같다
    b["bundle_sha256"] = bundle_content_sha256(b)
    with pytest.raises(BundleError, match="금지/허용"):
        check_bundle(b, target_country="US")
    b = ex.bundle()
    b["local"]["entries"].pop()
    b["bundle_sha256"] = bundle_content_sha256(b)
    with pytest.raises(BundleError, match="대응표"):
        check_bundle(b, target_country="US")


def test_judge_otc_uses_otc_rows(generated, cfg):
    _, _, work = generated
    req = next(r for n, r, _ in ex.cases(Path(work).resolve() / "j2") if n == "judge.completed")
    req["regulatory_class"] = "otc"
    rep = judgment.run_judgment(req, cfg, llm=ex.FakeJudge())
    ins = rep.payload["sections"][0]["audit"]["inspection"]["regulatory"]
    assert "RG-901" not in ins["entries_checked"] and "RG-906" in ins["entries_checked"]


def test_label_response_missing_block_fails_section(generated, cfg):
    class Missing(ex.FakeLabel):
        def __call__(self, prompt, payload, image):
            p = json.loads(payload)
            return LlmReply(text=json.dumps({"labels": [{"id": p["blocks"][0]["id"], "is_product_label": False}]}), usage=None)

    _, _, work = generated
    req = next(r for n, r, _ in ex.cases(Path(work).resolve() / "l1") if n == "label.completed")
    rep = downstream.run_label(req, cfg, llm=Missing())
    assert rep.outcome == "failed" and rep.failure.kind == "response_invalid"


def test_downstream_rejects_unadopted_payload(generated, cfg):
    _, _, work = generated
    req = next(r for n, r, _ in ex.cases(Path(work).resolve() / "s1") if n == "style.completed")
    req["logo_record"] = {**req["logo_record"], "status": "edited"}
    rep = downstream.run_style(req, cfg)
    assert rep.failure.kind == "input_invalid" and "logo_record" in rep.failure.message


def test_inpaint_cancel_before_model(generated, cfg):
    _, _, work = generated
    req = next(r for n, r, _ in ex.cases(Path(work).resolve() / "i1") if n == "inpaint.completed")
    ev = threading.Event()
    ev.set()
    rep = downstream.run_inpaint(req, cfg, model=ex.FakeInpaintModel(), cancel=ev)
    assert rep.outcome == "failed" and rep.failure.kind == "cancelled"


def test_inpaint_limits_recorded_as_dev_default(generated, cfg):
    rep = _rerun(generated, "inpaint.completed")[1]
    assert rep.implementation["limits"]["source"] == "dev_config" and rep.implementation["limits"]["operational"] is False


def test_translate_structure_failure_fails_all_targets(generated, cfg):
    class Dup(ex.FakeTranslate):
        def __call__(self, prompt, payload, image):
            r = super().__call__(prompt, payload, image)
            d = json.loads(r.text)
            d["blocks"].append(d["blocks"][0])
            return LlmReply(text=json.dumps(d), usage=None)

    _, _, work = generated
    req = next(r for n, r, _ in ex.cases(Path(work).resolve() / "t1") if n == "translate.completed")
    rep = translation.run_translate(req, cfg, llm=Dup())
    assert rep.outcome == "failed" and rep.failure.kind == "response_invalid"
    assert all(b["outcome"] == "failed" and b["trans_1"] is None for b in rep.payload["blocks"])


def test_translate_placeholder_leak_fails_block(generated, cfg):
    class Leak(ex.FakeTranslate):
        def __call__(self, prompt, payload, image):
            r = super().__call__(prompt, payload, image)
            d = json.loads(r.text)
            d["blocks"][0]["translation"] += " [value]"
            return LlmReply(text=json.dumps(d), usage=None)

    _, _, work = generated
    req = next(r for n, r, _ in ex.cases(Path(work).resolve() / "t2") if n == "translate.completed")
    rep = translation.run_translate(req, cfg, llm=Leak())
    first = rep.payload["blocks"][0]
    assert first["outcome"] == "failed" and "자리표시자" in first["error"]


def test_translate_rejects_overlapping_preserved(generated, cfg):
    _, _, work = generated
    req = next(r for n, r, _ in ex.cases(Path(work).resolve() / "t3") if n == "translate.completed")
    req["preserved"] = [{"block_key": "blk_001", "revision": 1, "translation_sha256": "a" * 64, "source_attempt_id": "a-0"}]
    rep = translation.run_translate(req, cfg, llm=ex.FakeTranslate())
    assert rep.failure.kind == "input_invalid" and "겹친다" in rep.failure.message


def test_text_check_alternative_term_is_unverifiable(generated):
    _, _, work = generated
    req = next(r for n, r, _ in ex.cases(Path(work).resolve() / "c1") if n == "text_check.completed_with_flags")
    req["glossary"]["terms"][0]["term_target"] = "cream; creme"
    rep = translation.run_text_check(req)
    b = rep.payload["blocks"][0]
    assert b["terms"][0]["status"] == "unverifiable" and b["complete"] is False
    assert not any(f["type"] == "mandatory_term_unapplied" for f in b["flags"])


class _EachAlone:
    """보낸 프롬프트를 남기고 블록을 하나씩 그대로 돌려주는 가짜 ③ 호출자."""

    config = {"model": "fake", "temperature": 0, "timeout_s": 1}

    def __init__(self):
        self.prompts = []

    def __call__(self, prompt, payload):
        self.prompts.append(prompt)
        ids = [b["id"] for b in json.loads(payload)["blocks"]]
        return LlmReply(json.dumps({"blocks": [{"members": [i], "role": "body"} for i in ids]}), {})


def test_analyze_manifest_merge_prompt_is_the_prompt_actually_sent(generated, cfg):
    # 5.31: 입력 지문은 실제로 소비한 프롬프트의 내용을 식별해야 한다. xycut(기본 켬)이면 보충 프롬프트가 붙는다
    from pipeline.handoff.canonical import sha256_file, sha256_text
    from pipeline.stages import merge

    _, _, work = generated
    req = next(r for n, r, _ in ex.cases(Path(work).resolve() / "m1") if n == "analyze.completed")
    req["use_llm"] = True
    llm = _EachAlone()
    assert cfg["merge"]["xycut"] is True
    rep = analysis.run_analyze(req, cfg, llm=llm, ocr_engine=ex.FakeOcr([["가짜치료 크림", "가격"], ["가짜완화"]]))
    assert rep.outcome == "completed" and llm.prompts
    sent = llm.prompts[0]
    region = (merge.REPO_ROOT / merge.REGION_PROMPT_PATH).read_text(encoding="utf-8")
    assert sent.endswith(region)
    got = rep.input_manifest["prompts"]["merge"]
    assert got == sha256_text(sent) != sha256_file(merge.REPO_ROOT / cfg["merge"]["prompt_path"])
    debug = sorted((Path(req["out_dir"]) / "merge_debug").glob("sec_*.json"))
    assert debug and {json.loads(p.read_text(encoding="utf-8"))["prompt_sha256"] for p in debug} == {got}  # 실행 기록과 같은 값


def test_analyze_manifest_merge_prompt_tracks_switch_and_region_prompt(cfg, monkeypatch, tmp_path):
    from pipeline.handoff.canonical import sha256_file
    from pipeline.stages import merge

    base = sha256_file(merge.REPO_ROOT / cfg["merge"]["prompt_path"])
    off = copy.deepcopy(cfg)
    off["merge"]["xycut"] = False
    assert analysis.merge_prompt_sha(off) == base  # 끄면 기본 프롬프트 파일 해시와 같다(이전 값과 호환)
    on = analysis.merge_prompt_sha(cfg)
    alt = tmp_path / "region.md"
    alt.write_text("보충 프롬프트를 바꾼 판\n", encoding="utf-8")
    monkeypatch.setattr(merge, "REGION_PROMPT_PATH", str(alt))
    assert analysis.merge_prompt_sha(cfg) not in (on, base)  # 보충 프롬프트만 바뀌어도 지문이 바뀐다
    bad = copy.deepcopy(cfg)
    bad["merge"]["prompt_path"] = str(tmp_path / "missing.md")
    assert analysis.merge_prompt_sha(bad) is None  # 프롬프트를 만들 수 없는 설정 — 실행은 config_invalid


def test_analyze_llm_failure_is_not_heuristic_fallback(generated, cfg, monkeypatch):
    class Boom:
        config = {"model": "fake", "temperature": 0, "timeout_s": 1}

        def __call__(self, prompt, payload):
            raise VlmError("합성 실패")

    _, _, work = generated
    req = next(r for n, r, _ in ex.cases(Path(work).resolve() / "a1") if n == "analyze.completed")
    req["use_llm"] = True
    monkeypatch.setenv("GEMINI_API_KEY", "test-not-used")
    rep = analysis.run_analyze(req, cfg, llm=Boom(), ocr_engine=ex.FakeOcr([["가짜치료 크림", "가격"], ["가짜완화"]]))
    assert rep.outcome == "failed" and rep.failure.kind == "model_call_failed"


# ---------------------------------------------------------------------------
# BE 확인 결과 반영(PR #55 코멘트) — 근거 배열 · 서비스 판정값 · 대체 표현 원문 · 섹션 단위 호출 · 경로 대체
# ---------------------------------------------------------------------------
def test_bundle_evidence_array_and_primary(generated):
    s = _doc(generated, "judge.completed")["report"]["payload"]["sections"][0]
    v = next(v for v in s["verdicts"] if v["external_id"] == "RG-901")
    assert v["basis_article"] == "합성 1조" and v["evidence_url"] == "https://example.test/1"  # 대표 근거
    snap = next(x for x in s["audit"]["dictionary_snapshots"] if x["external_id"] == "RG-901")["snapshot"]
    assert len(snap["evidence"]) == 2 and snap["evidence"][0]["document"] == "합성 문서"  # 전체 근거 보존
    b = ex.bundle()
    for e in b["regulation"]["entries"][0]["evidence"]:
        e["is_primary"] = True
    b["bundle_sha256"] = bundle_content_sha256(b)
    with pytest.raises(BundleError, match="대표 근거"):
        check_bundle(b, target_country="US")


def test_bundle_rejects_sheet_only_verdict():
    b = ex.bundle()
    b["regulation"]["entries"][1]["verdict_status"] = "rewritable"  # 서비스 판정값이 아니다(원값은 source_verdict_status)
    b["bundle_sha256"] = bundle_content_sha256(b)
    with pytest.raises(BundleError):
        check_bundle(b, target_country="US")


def test_repo_policy_rules_cover_service_verdicts():
    from pipeline.handoff.bundle import load_policy_rules

    r = load_policy_rules()
    keys = {(x["dict_type"], x["verdict_status"], x["alternative"]) for x in r["verdict_map"]}
    assert ("regulatory", "regulated", "present") in keys and ("regulatory", "regulated", "absent") in keys
    assert not any(x["verdict_status"] == "rewritable" for x in r["verdict_map"]) and r["overrides"] == []
    assert all("common" in v["applied_classes"] for v in r["regulatory_class_map"].values())


def test_unsplit_alternative_blocks_instruction_only(generated):
    assert _doc(generated, "translate.failed_unsplit_alternative")["report"]["failure"]["kind"] == "input_invalid"
    assert "#71" in _doc(generated, "translate.failed_unsplit_alternative")["report"]["failure"]["message"]
    assert _doc(generated, "translate.completed_unsplit_no_instruction")["report"]["outcome"] == "completed"
    # 원문 문자열도 정책의 "대체 표현 있음"으로 보아 regulated + 대체 표현 → include
    _, _, work = generated
    req = next(r for n, r, _ in ex.cases(Path(work).resolve() / "u1") if n == "judge.completed")
    req["bundle"] = ex.bundle(unsplit_alternatives=True)
    req["analyze_result"]["blocks"][3]["source_ko"] = req["analyze_result"]["blocks"][3]["source_lines"][0]["text"] = "가짜완화 추천"
    rep = judgment.run_judgment(req, ex.config(), llm=ex.FakeJudge())
    v = next(v for v in rep.payload["sections"][1]["verdicts"] if v["external_id"] == "RG-902")
    assert v["bucket"] == "include" and isinstance(v["alternative_expression"], str)


def test_judge_single_section_keeps_neighbor_context(generated):
    d = _doc(generated, "judge.completed_single_section")
    assert [s["section_key"] for s in d["report"]["payload"]["sections"]] == ["sec_1_02"]
    ctx = d["report"]["input_manifest"]["context"]["blocks"]
    assert set(ctx) == {"sec_1_01", "sec_1_02"}  # 앞 섹션 문맥은 전체 분석 결과에서
    _, _, work = generated
    req = next(r for n, r, _ in ex.cases(Path(work).resolve() / "j3") if n == "judge.completed_single_section")
    req["target_section_keys"] = ["sec_9_99"]
    assert judgment.run_judgment(req, ex.config(), llm=ex.FakeJudge()).failure.kind == "input_invalid"


def test_validator_local_path_substitution(generated, tmp_path):
    req, rep = _rerun(generated, "inpaint.completed", "sub")
    assert rep.outcome == "completed"
    root = tmp_path / "staging"
    root.mkdir()
    local = {}
    for a in rep.artifacts:
        q = root / f"{a.kind}.png"
        q.write_bytes(Path(a.path).read_bytes())
        local[(a.kind, a.part_key)] = q
    assert validate_report(rep, req, local_paths=local, allowed_root=root) == []
    outside = dict(local)
    k = next(iter(outside))
    outside[k] = Path(rep.artifacts[0].path)  # 허용 폴더 밖
    assert any("허용 폴더 밖" in p for p in validate_report(rep, req, local_paths=outside, allowed_root=root))
    missing = dict(local)
    missing.pop(k)
    assert any("대체 경로가 없는" in p for p in validate_report(rep, req, local_paths=missing, allowed_root=root))
    with pytest.raises(ValueError):
        validate_report(rep, req, local_paths=local)


def test_translate_prompt_uses_supplied_glossary_as_is(generated, cfg):
    """BE가 고정 공급한 용어 목록이 그대로 모델 입력에 실린다 — AI는 다시 검색·거르지 않는다(통합 D10)."""
    seen = []

    class Spy(ex.FakeTranslate):
        def __call__(self, prompt, payload, image):
            seen.append(json.loads(payload)["glossary"])
            return super().__call__(prompt, payload, image)

    _, _, work = generated
    req = next(r for n, r, _ in ex.cases(Path(work).resolve() / "g1") if n == "translate.completed")
    req["glossary"]["terms"] = [{"glossary_id": "7", "term_ko": "병풀추출물", "term_target": "Centella Asiatica Extract",
                                 "enforcement": "enforced"}]
    rep = translation.run_translate(req, cfg, llm=Spy())
    assert rep.outcome == "completed"
    assert seen == [[{"term_ko": "병풀추출물", "term_target": "Centella Asiatica Extract", "enforcement": "enforced"}]]
    assert rep.input_manifest["glossary"]["terms"][0]["glossary_id"] == "7"  # 공급 목록이 입력 지문에 들어간다


class _GlossarySpy(ex.FakeTranslate):
    """모델 입력의 `glossary`를 남기는 가짜 번역 호출자."""

    def __init__(self):
        super().__init__()
        self.seen: list = []

    def __call__(self, prompt, payload, image):
        self.seen.append(json.loads(payload)["glossary"])
        return super().__call__(prompt, payload, image)


def test_selected_supply_reaches_prompt_without_excluded_phrase(generated, cfg):
    """공통 선별 규칙(`pipeline.glossary.select`)의 결과를 공급 형식으로 넣으면 그 목록 · 순서 그대로 모델 입력에 실린다.
    인증과 같은 구간이라 빠진 문구 후보는 모델 입력 · 입력 지문 어디에도 없고, 다른 참고 용어와 대상 밖 용어 제외는 그대로다
    (계약 5.1.1, 합성 값). BE 공급 코드(`select_glossary`)를 부르지 않는다 — 선별 규칙과 번역 인계를 AI 쪽에서만 잇는다."""
    _, _, work = generated
    req = next(r for n, r, _ in ex.cases(Path(work).resolve() / "g5") if n == "translate.completed")
    by_key = {b["block_key"]: b for b in req["blocks"]}
    by_key["blk_001"]["source_ko"] = "무향 크림"
    by_key["blk_004"]["source_ko"] = "산뜻한 마무리"
    by_key["blk_003"]["source_ko"] = "병풀 함유"  # 번역 대상이 아닌 문맥 블록 — 여기에만 나오는 용어는 공급하지 않는다
    entries = [gl.Entry("C-1", "무향", "Fragrance-Free", "enforced", "certification"),
               gl.Entry("M-1", "무향", "unscented", "reference", "marketing"),
               gl.Entry("M-2", "산뜻한", "fresh", "reference", "marketing"),
               gl.Entry("I-1", "병풀", "Centella", "enforced", "ingredient")]
    targets = [(t["block_key"], by_key[t["block_key"]]["source_ko"]) for t in req["targets"]]
    assert "blk_003" not in dict(targets)
    chosen = gl.select(targets, entries)
    req["glossary"]["terms"] = [{"glossary_id": e.glossary_id, "term_ko": e.term_ko, "term_target": e.term_target,
                                 "enforcement": e.enforcement} for e in chosen]
    spy = _GlossarySpy()
    rep = translation.run_translate(req, cfg, llm=spy)
    assert rep.outcome == "completed"
    assert spy.seen == [[{"term_ko": "무향", "term_target": "Fragrance-Free", "enforcement": "enforced"},
                         {"term_ko": "산뜻한", "term_target": "fresh", "enforcement": "reference"}]]
    assert [t["glossary_id"] for t in rep.input_manifest["glossary"]["terms"]] == ["C-1", "M-2"]


@pytest.mark.parametrize("target", ["cream; creme", "AHA/BHA"])
def test_translate_prompt_keeps_alternative_separators_in_term_target(generated, cfg, target):
    """`term_target`의 '; '(대안) · '/'(표현 일부)는 적재 때 나누지 않고, 번역 인계도 나누지 않는다 — 모델 입력에 받은 문자열 그대로
    실린다. 현재 동작의 기록이며 대안 해석 규칙은 미정이다(`open-questions.md` #77). 번역 후 검사는 이런 강제 용어를 unverifiable로 남긴다."""
    _, _, work = generated
    req = next(r for n, r, _ in ex.cases(Path(work).resolve() / f"g6-{target[:3]}") if n == "translate.completed")
    req["glossary"]["terms"] = [{"glossary_id": "1", "term_ko": "크림", "term_target": target, "enforcement": "enforced"}]
    spy = _GlossarySpy()
    rep = translation.run_translate(req, cfg, llm=spy)
    assert rep.outcome == "completed"
    assert spy.seen == [[{"term_ko": "크림", "term_target": target, "enforcement": "enforced"}]]
    assert rep.input_manifest["glossary"]["terms"][0]["term_target"] == target


@pytest.mark.parametrize("stage", ["translate", "text_check"])
def test_unusable_glossary_term_is_input_invalid(generated, cfg, stage):
    _, _, work = generated
    name = "translate.completed" if stage == "translate" else "text_check.completed_with_flags"
    req = next(r for n, r, _ in ex.cases(Path(work).resolve() / f"g2-{stage}") if n == name)
    req["glossary"]["terms"] = [{"glossary_id": "1", "term_ko": " \n", "term_target": "x", "enforcement": "enforced"}]
    rep = (translation.run_translate(req, cfg, llm=ex.FakeTranslate()) if stage == "translate"
           else translation.run_text_check(req))
    assert rep.outcome == "failed" and rep.failure.kind == "input_invalid" and "용어 공급 데이터 오류" in rep.failure.message


def test_text_check_contained_enforced_term_not_flagged(generated):
    _, _, work = generated
    req = next(r for n, r, _ in ex.cases(Path(work).resolve() / "g3") if n == "text_check.completed_with_flags")
    key = req["targets"][0]["block_key"]
    blk = next(b for b in req["blocks"] if b["block_key"] == key)
    blk["source_ko"] = "병풀추출물 함유"
    req["targets"][0]["text"] = "With Centella Asiatica Extract"
    req["glossary"]["terms"] = [{"glossary_id": "1", "term_ko": "병풀", "term_target": "Gotu Kola", "enforcement": "enforced"},
                                {"glossary_id": "2", "term_ko": "병풀추출물", "term_target": "Centella Asiatica Extract",
                                 "enforcement": "enforced"}]
    rep = translation.run_text_check(req)
    b = next(x for x in rep.payload["blocks"] if x["block_key"] == key)
    assert b["terms"] == [{"glossary_id": "2", "status": "applied"}]
    assert not any(f["type"] == "mandatory_term_unapplied" for f in b["flags"])
    assert rep.implementation["glossary_select"] == "glossary-select@2026-11-08.1"


def test_text_check_normalized_conflict_fails_not_passes(generated):
    _, _, work = generated
    req = next(r for n, r, _ in ex.cases(Path(work).resolve() / "g4") if n == "text_check.completed_with_flags")
    key = req["targets"][0]["block_key"]
    next(b for b in req["blocks"] if b["block_key"] == key)["source_ko"] = "자외선 차단 크림"
    req["glossary"]["terms"] = [{"glossary_id": "1", "term_ko": "자외선차단", "term_target": "sunscreen", "enforcement": "enforced"},
                                {"glossary_id": "2", "term_ko": "자외선 차단", "term_target": "UV protection", "enforcement": "enforced"}]
    rep = translation.run_text_check(req)
    assert rep.outcome == "failed" and rep.failure.kind == "input_invalid" and "임의로 고르지 않는다" in rep.failure.message
