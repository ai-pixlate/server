"""A+ 생성 단계 실행 연결 — 하류 실행(N4) 안의 job 단위 단계(README 7.9 ② 「A+ BE 실행 배치」 · A 결정 2026-12-02 · 12-03 ①).

흐름(A+ 작업만 — `is_aplus_job`):
1. 분석 시작(최초 분석)에서 판 고정(`aplus_pin.pin_job` — 규격 원본 바이트).
2. 원본 경로 N4 단계가 모두 끝나 진행 판정(`downstream.progress`)이 N5 로 넘어갈 자리에서, A+ 작업이면 N5 대신 `advance` 가
   다음 A+ 단계 시도를 만든다: `aplus_label` → `aplus_plan` → `aplus_compress` → `aplus_recheck` → `aplus_cutout`(+ 결과 판 채택).
   누끼는 7칸 구성 뒤이고 압축과 순서가 무관하다(정본) — 결과 판 채택을 한 태스크에 두려고 마지막에 둔다.
3. 각 단계는 EC2 신뢰 워커(`execute_aplus` — 제출 → 같은 태스크 채택)로 돈다. 큐 `cpu`. 누끼만 전환 스위치(`execution.task_for` ·
   `PIXLATE_APLUS_CUTOUT_QUEUE=1`)가 켜지면 큐 `cutout`(`execute_aplus_cutout` → 같은 `execute_aplus`)이다.
4. 마지막 `aplus_cutout` 태스크: 누끼 → 이미지 칸 준비(크롭 · 누끼 파일 업로드 — `aplus_images.prepare_images`) → 같은 인계 채택에서
   누끼 보고 채택 + 결과 판 채택(`AplusResultHandler` — 텍스트 · 이미지 칸 한 트랜잭션) + 모듈별 자동 조판 시도 생성(`aplus_render.request_typeset`).
5. 모든 단계가 끝나면 `advance` 판정: 결과 판의 모듈이 1개 이상이고 끝나지 않은 조판 시도가 없으면 N5, 모듈이 없으면(섹션 없음 · 결과 판
   없음 · 모듈 0) N4 오류(PM 11-27 4-2). 조판 시도가 끝나면(채택 · 실패 · 만료) 그 후속이 진행 판정을 다시 부른다.
   단계 실패는 N4 오류다(자동 · 복구 재계산 없음 — `execution.automatic_retry_allowed`).

대체 경로는 그 단계의 결과로 처리한다(실패 뒤 재시도가 아님): 누끼 실패 · 런타임 부재 → 크롭, 압축 호출 실패 → 1차 번역(재검사는
바뀐 칸이 없으니 `no_targets`), 용어 공급을 맞출 수 없음 → 재검사에 `terms=None`(AI 「받지 못함」 경로 — 강제 용어 미검사로 남는다).

결과 판 값(README 7.9 ① A9 — FE 35ca8f8 구현): 모듈 `state` = 칸 규칙 위반(PM 11-27 4-1)이면 `error`, 아니면 `ok` · 생략 `reason` =
`no_material` · 슬롯 `textOrigin` = 채택된 압축 결과만 `compressed`, 나머지 `composed`(AI-38 — `aplus_stage.AplusResultHandler` 가 정한다).
결과 판 채택은 저장한 값이 이 목록 안인지 다시 보고, 밖이면 영구 거절한다(저장점 롤백 — 결과 판 없음 · N4 오류). `RESULT_VALUES` 가 None 이면
(시험에서만) 결과 판 채택을 거절한다. A+ 채널은 비활성으로 심어져 있어(0021) 운영에서 A+ 작업이 만들어지지 않는다.

자동 조판 · 측정과 N5 진입(사용자 순서 12-04 — 결과 판 채택 → 기본 배치 측정 → AI 자동 조판 → system 저장 → 적용 후 측정 → N5):
조판 시도(`aplus_render` 단계 · 고정 입력 종류 `aplus_module_typeset`)는 결과 판 채택 때 만들어 큐(cpu · `app.tasks.run_aplus_render`)로
보낸다. 조판이 끝나야 N5 로 넘긴다(조판 실패는 그 모듈 기본 배치 — 막지 않음). FE 내부 경로 준비 확인이 실패해도 조판 시도는
미루지 않고 호출 실패로 끝난다(그 모듈 기본 배치 — 사용자 결정 12-04 · 측정 시도는 기존대로 미룸). 적용 후 측정 시도는 조판 채택 · 실패 후속이 만들고, 그 결과는
기다리지 않는다(측정은 N5 선행 조건이 아님 — A 12-03 B2). 판 고정의 디자인 · 렌더러 값 · 렌더 환경이 없으면 조판 · 측정 시도 없이 N5.
"""
from __future__ import annotations

import dataclasses
import logging
import tempfile
from pathlib import Path
from typing import Any, Callable

from sqlalchemy import text
from sqlalchemy.orm import Session

from app import execution
from app import db as app_db
from app.ai_adapters import AdapterFailed
from app.execution import AdoptContext, AdoptionRejected, AdoptOutcome, Envelope
from app.flows import aplus_stage, common  # aplus_stage 먼저 — 그 등록(AplusReportHandler)을 아래 _register 가 덮는다
from app.flows.common import json_value, report, section_key, submit
from app.manifest import fingerprint, sha256_bytes, stable_hash
from app.storage import get_store

log = logging.getLogger(__name__)

APLUS_CHANNEL_CODE = "amazon_us_aplus"  # README 7.9 ① 채널 식별
ORDER = ("label", "plan", "compress", "recheck", "cutout")
TASK_NAME = "app.tasks.run_aplus_stage"

def result_values(source: Any) -> Any:
    """결과 판 값 정책(A9) — `source`(7칸 구성 · 압축 결과)와 무관한 규칙이다. `text_origin` 은 `AplusResultHandler` 가 AI-38(압축 결과)로
    덮으므로 여기 값(모두 composed)은 쓰이지 않는다."""
    from app.flows import aplus_result as ar

    return ar.ResultValues(module_state=lambda m: ar.MODULE_STATE_ERROR if m.errors else ar.MODULE_STATE_OK,
                           text_origin=ar.text_origin_from_compress(None),
                           omitted_reason=lambda p: ar.OMITTED_REASON_NO_MATERIAL)


# 결과 판 값 정책 — `source → ResultValues(module_state, text_origin, omitted_reason)`. None 이면 결과 판을 채택하지 않는다(시험용 자리).
RESULT_VALUES: Callable[[Any], Any] | None = result_values


def _stage(step: str) -> str:
    from pipeline.handoff.aplus import STAGES

    return STAGES[step]


def _step(stage: str) -> str:
    from pipeline.handoff.aplus import STAGES

    return {v: k for k, v in STAGES.items()}[stage]


def is_aplus_job(db: Session, job_id: int) -> bool:
    """A+ 작업 = `spec_type` site + 채널 `code` amazon_us_aplus(FE 는 숫자 id 가 아니라 code 로 알아본다 — 7.9 ①)."""
    return db.execute(text("SELECT 1 FROM job j JOIN channel_spec c ON c.id = j.channel_spec_id "
                           "WHERE j.id = :j AND j.spec_type = 'site' AND c.code = :c"), {"j": job_id, "c": APLUS_CHANNEL_CODE}).first() is not None


# ---------------------------------------------------------------------------------------------------------
# 진행 판정(downstream.progress 가 원본 경로 N4 완료 자리에서 부른다 — 같은 트랜잭션 · 잠금 아래)
# ---------------------------------------------------------------------------------------------------------
def advance(db: Session, run: dict[str, Any], job_id: int) -> tuple[list[int], str | None]:
    """(새 시도 id, 전이) — 전이 None = 진행 중, "N5" = 결과 판에 모듈이 있음, "failed" = N4 오류."""
    by = {a["stage"]: a for a in execution.current_attempts(db, run["id"]) if a["stage"] in execution.APLUS_STAGES}
    for step in ORDER:
        stage = _stage(step)
        a = by.get(stage)
        if a is None:
            m = _manifest(db, run, job_id, step)
            return [execution.create_attempt(db, run=run, stage=stage, unit_id=job_id, manifest=m,
                                             target_count=len(m.get("sections") or []))], None
        if a["status"] == "failed":
            return [], "failed"
        if a["status"] != "done":
            return [], None
        if step in ("label", "plan") and a["skip_reason"] is not None:  # 섹션 없음 — 만들 모듈이 없다(PM 4-2)
            return [], "failed"
    n = db.execute(text("SELECT count(*) FROM aplus_module m JOIN aplus_result r ON r.id = m.result_id WHERE r.job_id = :j"),
                   {"j": job_id}).scalar_one()
    if n > 0 and db.execute(text(
            "SELECT 1 FROM job_async_task WHERE parent_task_id = :r AND stage = :s AND is_current AND status IN ('pending', 'running') "
            "AND input_manifest->>'kind' = :k LIMIT 1"),
            {"r": run["id"], "s": execution.APLUS_RENDER_STAGE, "k": "aplus_module_typeset"}).first():
        return [], None  # 자동 조판이 끝나지 않은 모듈이 있다 — 조판 전에 N5 로 넘기지 않는다(끝나면 그 채택 · 실패 후속이 다시 판정)
    return [], ("N5" if n > 0 else "failed")


def _ref(db: Session, run_id: int, job_id: int, step: str) -> dict[str, Any] | None:
    from app.flows import downstream

    got = downstream._adopted_payload(db, run_id, _stage(step), job_id)
    return None if got is None else {"handoff_id": got[0], "payload_sha256": stable_hash(got[1])}


def _art_sha(db: Session, key: str | None) -> str | None:
    if key is None:
        return None
    return db.execute(text("SELECT sha256 FROM task_artifact WHERE verified_key = :k OR source_ref->>'key' = :k LIMIT 1"),
                      {"k": key}).scalar()


def _section_inputs(db: Session, run_id: int, job_id: int, *, with_blocks: bool = False) -> list[dict[str, Any]]:
    """구성에 쓰는 섹션(포함 섹션만 — #158 ③). 이미지 sha 는 검증 기록에서(없으면 None — 워커가 입력 누락으로 끝낸다).
    `with_blocks`(라벨 단계): 섹션 블록 지문(`blocks_fp`)도 고정한다 — 라벨은 섹션 글로 그 섹션 블록 원문 · 역할을 받는다(docs/ai/aplus.md §1
    ② · ③). 블록은 섹션의 text_block 전부다(제품 라벨 · 로고 · 판정 전도 거르지 않음 — 그 제외는 ⑥ · ⑧ 규칙). 블록 없는 섹션도 빈 목록의 지문을 둔다."""
    from app.flows import downstream

    out = []
    for s in common.visible_sections(db, job_id, include_only=True):
        inp = db.execute(text("SELECT status FROM job_async_task WHERE parent_task_id = :r AND stage = 'inpaint' AND unit_id = :s "
                              "AND is_current"), {"r": run_id, "s": s["id"]}).scalar()
        erased = s["inpaint_image_url"] if inp == "done" and s["inpaint_image_url"] else None
        item = {"section_id": s["id"], "image_key": s["image_key"], "image_sha256": _art_sha(db, s["image_key"]),
                "erased": None if erased is None else {"key": erased, "sha256": _art_sha(db, erased)}}
        if with_blocks:
            item["blocks_fp"] = downstream._blocks_fp(downstream._block_rows(db, s["id"]))
        out.append(item)
    return out


def _compose_fp(db: Session, job_id: int) -> str:
    from app.flows.aplus_input import compose_blocks

    return stable_hash([dataclasses.asdict(b) for b in compose_blocks(db, job_id)])  # TranslatedBlock 은 dataclass


def _manifest(db: Session, run: dict[str, Any], job_id: int, step: str) -> dict[str, Any]:
    from app.flows import aplus_pin

    pin = aplus_pin.job_pin(db, job_id)
    scope = json_value(run["run_scope"])
    m: dict[str, Any] = {"stage": _stage(step), "job_id": job_id, "spec_version": pin and pin["spec_version"],
                         "spec_sha256": pin and pin["spec_sha256"]}
    if step in ("label", "plan", "cutout"):
        m["sections"] = _section_inputs(db, run["id"], job_id, with_blocks=step == "label")
    if step == "plan":
        m["label"] = _ref(db, run["id"], job_id, "label")
        m["blocks_fp"] = _compose_fp(db, job_id)
    if step in ("compress", "recheck"):
        m["plan"] = _ref(db, run["id"], job_id, "plan")
        m["bundle_handoff_id"] = _bundle_handoff_id(db, scope)
    if step == "recheck":
        m["compress"] = _ref(db, run["id"], job_id, "compress")
    if step == "cutout":
        m["plan"] = _ref(db, run["id"], job_id, "plan")
        m["compress"] = _ref(db, run["id"], job_id, "compress")
    return m


def _bundle_handoff_id(db: Session, scope: dict[str, Any]) -> int | None:
    from app.flows import downstream

    try:
        return downstream._analysis_bundle(db, scope["analysis_task_id"])[0]
    except AdoptionRejected:
        return None  # 워커가 입력 누락으로 끝낸다(진행 판정 트랜잭션에서 예외를 내지 않는다)


# ---------------------------------------------------------------------------------------------------------
# 워커
# ---------------------------------------------------------------------------------------------------------
def _missing(what: str) -> AdoptionRejected:
    return AdoptionRejected(f"A+ 단계 입력 없음: {what}", code="INPUT_MISSING")


def _changed(what: str) -> AdoptionRejected:
    return AdoptionRejected(f"A+ 단계 입력이 고정 입력과 다르다: {what}", code="INPUT_CHANGED")


def _report_of(db: Session, run_id: int, job_id: int, step: str, ref: dict[str, Any] | None) -> Any:
    """고정한 앞 단계 인계의 보고(StageReport). 인계 id · 내용 해시가 다르면 입력 변경."""
    from app.flows import downstream
    from pipeline.handoff.envelope import StageReport

    got = downstream._adopted_payload(db, run_id, _stage(step), job_id)
    if ref is None or got is None:
        raise _missing(f"{_stage(step)} 채택 인계")
    if got[0] != ref["handoff_id"] or stable_hash(got[1]) != ref["payload_sha256"]:
        raise _changed(f"{_stage(step)} 인계")
    return StageReport.model_validate(got[1]["report"])


def _result_of(report: Any, model: Any) -> Any:
    from app import aplus_adapters

    return model.model_validate(aplus_adapters.aplus_result_from_report(report))


def _download(key: str, expect: str | None, path: Path) -> Path:
    if expect is None:
        raise _missing(f"이미지 {key} 의 검증 기록")
    data = get_store().get(key)
    if sha256_bytes(data) != expect:
        raise _changed(f"이미지 {key}")
    path.write_bytes(data)
    return path


def _sections(db: Session, m: dict[str, Any], tmp: Path) -> tuple[list[Any], dict[str, str]]:
    """고정한 섹션 → AI `Section`(로컬 파일) · section_key → 글자 지운 섹션 이미지 경로."""
    from app.flows import downstream

    secs, erased = [], {}
    for s in m["sections"]:
        row = downstream._section_row(db, s["section_id"])
        if row["image_key"] != s["image_key"]:
            raise _changed(f"섹션 {s['section_id']} 이미지")
        p = _download(s["image_key"], s["image_sha256"], tmp / f"{section_key(row['id'])}.png")
        secs.append(downstream._pipeline_section(row, str(p)))
        if s["erased"] is not None:
            erased[section_key(row["id"])] = str(_download(s["erased"]["key"], s["erased"]["sha256"],
                                                           tmp / f"{section_key(row['id'])}-erased.png"))
    return secs, erased


def _label_sections(db: Session, m: dict[str, Any], secs: list[Any]) -> list[tuple[Any, list[Any]]]:
    """라벨 입력 — (AI `Section`, 그 섹션 `TextBlock` 목록) 쌍(`pipeline.aplus.label.SectionInput`). plan · cutout 은 맨 `Section` 을 받는다.
    고정한 블록 지문과 대조한 그 행으로 블록을 만든다(대조 뒤 다시 읽지 않음). 지문이 없는 명세(이 수정 전에 만든 시도)는 지금 DB 값으로
    채우지 않고 입력 누락으로 끝낸다. 보장 범위는 실행 직전 대조까지다(채택 때 다시 대조하지 않는다)."""
    from app.flows import downstream

    out = []
    for s, sec in zip(m["sections"], secs, strict=True):
        if s.get("blocks_fp") is None:
            raise _missing(f"섹션 {s['section_id']} 블록 고정")
        rows = downstream._block_rows(db, s["section_id"])
        if downstream._blocks_fp(rows) != s["blocks_fp"]:
            raise _changed(f"섹션 {s['section_id']} 블록")
        out.append((sec, downstream._text_blocks(s["section_id"], rows)))
    return out


def _regulation_rows(db: Session, run_id: int, handoff_id: int | None) -> list[Any]:
    """적용 규제 분류의 규제 행(I2 — 채널 행 미사용). 분석이 고정한 사전 묶음에서만 고른다(실행 중 새 묶음 없음)."""
    from app.dictionary_bundle import BundleError, to_ai_bundle
    from app.flows import downstream
    from pipeline.stages import text_check as tc

    scope = downstream._run_scope(db, run_id)
    hid, bundle = downstream._analysis_bundle(db, scope["analysis_task_id"])
    if handoff_id is None or hid != handoff_id:
        raise _changed("분석 사전 묶음")
    try:
        ai = to_ai_bundle(bundle)
    except BundleError as e:
        raise AdapterFailed("APLUS_COMPRESS_BUNDLE_INVALID", f"사전 묶음을 쓸 수 없다: {e}", retryable=False) from e
    applied = set(ai["rules"]["regulatory_class_map"][bundle["regulatory_class"]]["applied_classes"])
    return [tc.RegRow(e["external_id"], e["verdict_status"], tuple(e.get("variant_en", [])))
            for e in ai["regulation"]["entries"] if e["regulatory_class"] in applied]


def block_glossary(db: Session, run_id: int, block_id: int, scope: dict[str, Any]) -> dict[str, Any] | None:
    """출처 블록 하나를 번역한 시도에 고정된 용어 공급(그 시도 명세의 선별 · 지문과 지금 다시 만든 공급이 같을 때만). 맞출 수 없으면 None
    (받지 못함). 재검사(`_recheck_terms`)와 슬롯 규칙 검사(`aplus_slot_check`)가 같은 기준을 쓴다(I3 · AI-34)."""
    from app.flows import downstream

    sid = db.execute(text("SELECT section_id FROM text_block WHERE id = :b"), {"b": block_id}).scalar()
    if sid is None:
        return None
    rows = db.execute(text("SELECT input_manifest FROM job_async_task WHERE parent_task_id = :r AND stage = 'translate' "
                           "AND unit_id = :s AND status = 'done' ORDER BY id DESC"), {"r": run_id, "s": sid}).scalars().all()
    man = next((json_value(x) for x in rows if any(t["block_id"] == block_id for t in json_value(x).get("targets") or [])), None)
    if man is None or man.get("supply") is None:
        return None
    ids = {t["block_id"] for t in man["targets"]}
    targets = [r for r in downstream._block_rows(db, sid) if r["id"] in ids]
    glossary, selection = downstream._glossary_supply(db, scope["target_lang"], sid, targets)
    if (glossary["status"] != "ok" or selection != man["supply"]["glossary_selection"]
            or fingerprint(glossary) != man["supply"]["glossary_sha256"]):
        return None
    return glossary


def _recheck_terms(db: Session, run_id: int, block_ids: list[int]) -> list[Any] | None:
    """I3: 바뀐 칸의 출처 블록별로 그 블록을 번역한 시도에 고정된 용어만. 고정 공급을 지금 다시 맞출 수 없으면 None(받지 못함 —
    AI 가 강제 용어를 검사하지 않았다고 남긴다). 같은 용어 id 의 내용이 다르면 입력 오류."""
    from app.flows import downstream
    from pipeline.stages import text_check as tc

    scope = downstream._run_scope(db, run_id)
    by_id: dict[str, dict[str, Any]] = {}
    for bid in block_ids:
        glossary = block_glossary(db, run_id, bid, scope)
        if glossary is None:
            return None
        for t in glossary["terms"]:
            if t["glossary_id"] in by_id and by_id[t["glossary_id"]] != t:
                raise AdapterFailed("APLUS_RECHECK_INPUT_INVALID", f"용어 {t['glossary_id']} 의 내용이 출처 블록마다 다르다", retryable=False)
            by_id[t["glossary_id"]] = t
    return [tc.GlossaryTerm(t["glossary_id"], t["term_ko"], t["term_target"], t["enforcement"]) for t in by_id.values()]


def _skipped_report(step: str, identity: dict[str, Any], m: dict[str, Any]) -> Any:
    from pipeline.handoff import aplus as h

    o = h.AplusStageOutcome(outcome="skipped", target_count=0, skip_reason=h.NO_TARGETS,
                            implementation={"spec_version": m["spec_version"], "spec_sha256": m["spec_sha256"]})
    return h.stage_report(o, step=step, identity=identity, manifest=m)


def adapter() -> Any:
    from app import aplus_adapters

    return aplus_adapters.HandoffAplus()


def _envelope(lease: execution.Lease, rep: Any, payload: dict[str, Any]) -> Envelope:
    if rep.outcome == "skipped":
        return Envelope(outcome="skipped", skip_reason=rep.skip_reason, target_count=0, input_fingerprint=lease.fingerprint,
                        payload=payload)
    return Envelope(outcome="failed" if rep.outcome == "failed" else "done", target_count=rep.target_count,
                    input_fingerprint=lease.fingerprint, payload=payload)


def execute_aplus_cutout(attempt_id: int) -> dict[str, Any]:
    """누끼 전용 태스크(`run_aplus_cutout` · 큐 cutout)의 입구. 누끼 시도만 받는다 — 다른 단계 시도면 실행 권한을 잡지 않고 돌려준다
    (시도는 pending 그대로 · 복구 프로세스가 제 태스크로 다시 보낸다). 누끼 시도는 `execute_aplus` 와 같은 실행 권한 · 입력 대조 · 채택 경로다."""
    db = app_db.SessionLocal()
    try:
        stage = db.execute(text("SELECT stage FROM job_async_task WHERE id = :t"), {"t": attempt_id}).scalar()
    finally:
        db.close()
    if stage != execution.APLUS_CUTOUT_STAGE:
        log.warning("누끼 태스크가 누끼가 아닌 시도를 받음 attempt=%s stage=%s — 실행하지 않음", attempt_id, stage)
        return {"attemptId": attempt_id, "ran": False, "wrongStage": stage}
    return execute_aplus(attempt_id)


def execute_aplus(attempt_id: int) -> dict[str, Any]:
    """A+ 단계 하나(라벨 · 7칸 구성 · 압축 · 재검사 · 누끼+결과 판). 입력은 고정 명세와 대조하고, 실행은 `HandoffAplus.run_step`."""
    from app.flows import aplus_images, aplus_pin, downstream
    from app.flows.aplus_input import compose_blocks
    from pipeline.types import AplusCompressResult, AplusCutoutResult, AplusLabelResult, AplusPlan

    def work(lease: execution.Lease) -> dict[str, Any]:
        m, run_id = lease.manifest, lease.run_id
        step = _step(lease.stage)
        identity = {"execution_id": str(run_id), "attempt_id": str(attempt_id), "stage": lease.stage}
        with tempfile.TemporaryDirectory(prefix=f"px-aplus-{attempt_id}-") as tmpd:
            tmp = Path(tmpd).resolve()
            db = app_db.SessionLocal()
            try:
                pin = aplus_pin.job_pin(db, m["job_id"])
                if pin is None or m["spec_sha256"] is None:
                    raise _missing("작업 판 고정")
                if pin["spec_sha256"] != m["spec_sha256"]:
                    raise _changed("작업 판 고정")
                inputs: dict[str, Any] = {}
                extra: dict[str, Any] = {}
                skip = False
                if step in ("label", "plan", "cutout"):
                    inputs["sections"], erased = _sections(db, m, tmp)
                if step == "label":
                    inputs["sections"] = _label_sections(db, m, inputs["sections"])
                if step == "plan":
                    labels = _result_of(_report_of(db, run_id, m["job_id"], "label", m["label"]), AplusLabelResult)
                    if _compose_fp(db, m["job_id"]) != m["blocks_fp"]:
                        raise _changed("구성 입력 블록")
                    inputs.update(labels=labels.labels or [], blocks=compose_blocks(db, m["job_id"]))
                if step in ("compress", "recheck", "cutout"):
                    plan_r = _report_of(db, run_id, m["job_id"], "plan", m["plan"])
                    inputs["plan"] = _result_of(plan_r, AplusPlan)
                if step in ("compress", "recheck"):
                    inputs["regulation"] = _regulation_rows(db, run_id, m["bundle_handoff_id"])
                if step == "recheck":
                    comp_r = _report_of(db, run_id, m["job_id"], "compress", m["compress"])
                    if comp_r.outcome == "failed" or not comp_r.payload:  # 압축 호출 실패 → 1차 번역 사용 · 바뀐 칸 없음
                        skip = True
                    else:
                        result = AplusCompressResult.model_validate(comp_r.payload)
                        from pipeline.aplus import recheck as _rc

                        try:
                            keys = [k for f in _rc.find_targets(result) for k in f.origin_block_keys]
                        except ValueError:
                            keys = []  # 형식 오류는 AI 재검사가 input_invalid 로 보고한다
                        ids = [int(k.removeprefix("blk_")) for k in keys if k.startswith("blk_") and k[4:].isdigit()]
                        srcs = {f"blk_{r[0]}": r[1] or "" for r in db.execute(
                            text("SELECT id, source_ko FROM text_block WHERE id = ANY(:i)"), {"i": ids}).all()}
                        inputs.update(result=result, sources=srcs, rows=inputs.pop("regulation"),
                                      terms=_recheck_terms(db, run_id, ids))
                if step == "cutout":
                    extra["plan"] = plan_r.model_dump(mode="json")
                    comp_r = _report_of(db, run_id, m["job_id"], "compress", m["compress"])
                    extra["compress"] = comp_r.model_dump(mode="json")
                    inputs.update(erased_images=erased, out_dir=str(tmp / "cutout"))
                    (tmp / "cutout").mkdir()
            finally:
                db.close()
            with common.Heartbeat(lease) as hb:
                if skip:
                    rep = _skipped_report(step, identity, m)
                else:
                    rep = adapter().run_step(step, identity=identity, manifest=m, spec_raw=pin["raw"], spec_sha256=m["spec_sha256"],
                                             inputs=inputs)
                payload: dict[str, Any] = {"report": rep.model_dump(mode="json")}
                if step == "cutout" and rep.outcome != "failed":
                    cut = AplusCutoutResult.model_validate(rep.payload) if rep.payload else None
                    # 이미지 칸 준비 — 결과 판 채택 트랜잭션 전에 파일을 작업 접두사 아래 둔다(7.9 ② 「식별 · 생성」)
                    payload.update(extra, images=aplus_images.prepare_images(m["job_id"], inputs["plan"], inputs["sections"],
                                                                             inputs["erased_images"], cut, get_store()))
            if hb.lost:
                return {"attemptId": attempt_id, "ran": True, "leaseLost": True}
        return report(attempt_id, submit(lease, _envelope(lease, rep, payload)))

    return downstream._guard(attempt_id, work)


# ---------------------------------------------------------------------------------------------------------
# 채택 핸들러 — 단계 보고 채택(aplus_stage) 위에 진행 판정 · 라벨 저장 · 결과 판 채택을 붙인다
# ---------------------------------------------------------------------------------------------------------
def _failed_envelope_outcome(ctx: AdoptContext) -> AdoptOutcome | None:
    """워커 공통 실패 봉투(`failed_envelope` — 입력 누락 · 변경 · 어댑터 실패): 보고 없이 error_code 만 있다."""
    p = json_value(ctx.handoff.get("payload"))
    if ctx.handoff.get("outcome") == "failed" and isinstance(p, dict) and "report" not in p and p.get("error_code"):
        return AdoptOutcome(status="failed", error_code=str(p["error_code"]), error_message=p.get("message"),
                            retryable=bool(p.get("retryable")))
    return None


class AplusStepHandler:
    """단계 보고 채택(`AplusReportHandler`) + 끝나면 진행 판정. 라벨 단계는 섹션 라벨을 `Section.category` 에 싣는다(7.9 ② 「섹션 라벨」)."""

    def __init__(self, step: str) -> None:
        self.step = step
        self.inner = aplus_stage.AplusReportHandler(step)

    def adopt(self, db: Session, ctx: AdoptContext) -> AdoptOutcome:
        early = _failed_envelope_outcome(ctx)
        if early is not None:
            return early
        out = self.inner.adopt(db, ctx)
        if out.status == "done" and self.step == "label" and out.skip_reason is None:
            self._save_labels(db, ctx)
        return out

    def _save_labels(self, db: Session, ctx: AdoptContext) -> None:
        from pipeline.types import AplusLabelResult

        rep = json_value(ctx.handoff["payload"])["report"]
        res = AplusLabelResult.model_validate(rep["payload"])
        allowed = {section_key(s["section_id"]): s["section_id"] for s in ctx.attempt["input_manifest"]["sections"]}
        for lab in res.labels or []:
            sid = allowed.get(lab.section_key)
            if sid is None:
                raise AdoptionRejected(f"라벨 결과의 섹션 {lab.section_key} 이 입력에 없다")
            db.execute(text("UPDATE section SET category = :c, updated_at = now() WHERE id = :s"), {"c": lab.label, "s": sid})

    def after_done(self, db: Session, att: dict[str, Any]) -> list[int]:
        from app.flows import downstream

        return downstream.progress(db, att["parent_task_id"])

    def after_failure(self, db: Session, att: dict[str, Any], error_code: str, retryable: bool) -> list[int]:
        from app.flows import downstream

        return downstream.progress(db, att["parent_task_id"])  # 자동 재시도 없음 — 진행 판정이 N4 오류로 바꾼다


def _values(source: Any) -> Any:
    if RESULT_VALUES is None:
        raise AdoptionRejected("A+ 결과 판 값 정책(모듈 state · 생략 reason — README 7.9 ① A9)이 없다 — 결과 판을 만들지 않는다")
    return RESULT_VALUES(source)


def check_result_values(db: Session, result_id: int) -> None:
    """저장한 결과 판의 공개 값이 A9 목록 안인가(같은 트랜잭션 — 밖이면 AdoptionRejected → 저장점 롤백으로 결과 판도 사라진다)."""
    from app.flows import aplus_result as ar

    bad: list[str] = []
    for r in db.execute(text("SELECT id, state FROM aplus_module WHERE result_id = :r AND NOT (state = ANY(:ok))"),
                        {"r": result_id, "ok": list(ar.MODULE_STATES)}).mappings():
        bad.append(f"module {r['id']} state {r['state']!r}")
    for r in db.execute(text("SELECT t.id, t.text_origin FROM aplus_text_slot t JOIN aplus_module m ON m.id = t.module_id "
                             "WHERE m.result_id = :r AND NOT (t.text_origin = ANY(:ok))"),
                        {"r": result_id, "ok": list(ar.TEXT_ORIGINS)}).mappings():
        bad.append(f"text slot {r['id']} textOrigin {r['text_origin']!r}")
    omitted = json_value(db.execute(text("SELECT omitted_positions FROM aplus_result WHERE id = :r"), {"r": result_id}).scalar_one())
    bad += [f"omitted position {o.get('position')} reason {o.get('reason')!r}" for o in omitted
            if not isinstance(o, dict) or o.get("reason") not in ar.OMITTED_REASONS]
    if bad:
        raise AdoptionRejected("A+ 결과 판 값이 합의 값 목록(README 7.9 ① A9) 밖이다 — 결과 판을 만들지 않는다: " + "; ".join(bad[:10]))


class AplusCutoutResultHandler(AplusStepHandler):
    """누끼 보고 채택 → 결과 판 채택(텍스트 · 이미지 칸) → 모듈 첫 측정 시도. 하나라도 실패면 시도 실패(저장점 롤백)."""

    def __init__(self) -> None:
        super().__init__("cutout")

    def adopt(self, db: Session, ctx: AdoptContext) -> AdoptOutcome:
        from app.flows import aplus_render

        out = super().adopt(db, ctx)
        if out.status != "done":
            return out
        res = aplus_stage.AplusResultHandler(_values).adopt(db, ctx)
        if res.status != "done":
            return res
        if res.verify_result is None:  # 7칸 구성 skipped — 결과 판 없음(진행 판정이 모듈 0 으로 N4 오류)
            return AdoptOutcome(status="done", verify_result={"cutout": out.verify_result, "aplus_result_id": None})
        job_id = int(ctx.job["id"])
        check_result_values(db, res.verify_result["aplus_result_id"])  # A9 값 목록 밖이면 영구 거절(결과 판 롤백)
        mods = db.execute(text("SELECT id FROM aplus_module WHERE result_id = :r ORDER BY position"),
                          {"r": res.verify_result["aplus_result_id"]}).scalars().all()
        # N4 자동 조판(사용자 순서 12-04): 모듈마다 조판 시도(기본 배치 측정 → AI 조판 → 채택에서 system 저장 → 적용 후 측정 시도).
        # 판 고정의 디자인 · 렌더러 값 · 렌더 환경이 없으면 만들지 않는다 — 그때는 조판도 측정도 없이 N5(기존과 같다)
        fixed = json_value(ctx.attempt["input_manifest"])
        refs = {"plan": fixed.get("plan"), "compress": fixed.get("compress")}
        typesets = [x for x in (aplus_render.request_typeset(db, job_id, mid, refs) for mid in mods) if x is not None]
        # 슬롯 규칙 검사(AI 회신 12-05 — 칸 단위 · 출처 없는 칸 포함): 최초 검사 — 모듈마다 모든 칸 등록(규칙 검사 비활성 실행이면 만들지 않는다).
        # N5 진입은 검사를 기다리지 않는다(원본 규칙 검사와 같음 — final.py 확정 주석)
        from app.flows import aplus_slot_check

        checks = [x for x in (aplus_slot_check.register(db, job_id, mid, trigger=aplus_slot_check.INITIAL) for mid in mods)
                  if x is not None]
        return AdoptOutcome(status="done", verify_result={"cutout": out.verify_result, **res.verify_result, "typesets": len(typesets),
                                                          "slotChecks": len(checks)},
                            dispatch=typesets + checks)


def _register() -> None:
    for step in ORDER:
        execution.register_handler(_stage(step), AplusCutoutResultHandler() if step == "cutout" else AplusStepHandler(step))


_register()
