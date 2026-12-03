"""⑧ 번역문 LLM 규제 판정(stage translation_review) — BE 연결 · 공개 상태 · 신호(기본 꺼짐).

근거: docs/openapi.yaml `TextBlock.llmCheck` · `ReviewSignal`(LLM 축) · confirmReview 「LLM 규제 판정 연결」, docs/README.md 7.1
「LLM 규제 판정 공개 상태 · 신호」 · 「LLM 검사 실패 · 재시도」(FE 12-03 · 사용자 지시 12-03), docs/ai/be-handoff.md 8.1~8.6 · 8.11 · 8.13,
contract.md 5.3 · 7.1, db-map.md compliance_flags. AI 함수(pipeline.handoff.review)는 그대로 부른다 — 요청 지문 `review_manifest`,
의미 입력 키 `review_input_keys`(E2), 실행 `run_translation_review`, 보고 검증 `validate_report`.

켜는 조건(운영 활성화는 이 작업 범위 밖)
- 실행의 활성 검사(run_scope.active_checks)에 llm 이 있어야 등록 · 상태 · 신호가 생긴다. 새 실행은 PIXLATE_ACTIVE_CHECKS 로 정하고
  기본값(빈 값)은 꺼짐이다 — 켜지 않은 실행은 llmCheck null · LLM 축 null 이다.
- 모델: 기본은 실제 경로 — AI 함수(run_translation_review, llm=None)가 파이프라인 설정 [translation_review](모델 · 시간 제한 · 출력 상한 등
  기존 값 그대로)와 GEMINI_API_KEY 로 Gemini 를 부른다. 키는 cpu 워커에만 있고 이 작업은 cpu 큐로 간다(deploy/README.md). 키가 없으면
  호출 없이 AI 실패 보고(config_invalid → TRANSLATION_REVIEW_CONFIG_INVALID). set_model 은 시험 대역 주입에만 쓴다.

흐름
- 요청 구성 — 섹션 검사 대상(규칙 검사와 같은 대상: text_check.checkable) → targets, 나머지 섹션 블록 → context. 라벨 · 로고는 DB 값 그대로.
- 등록 — 규칙 검사와 같은 자리(번역 채택 · 블록 번역문 저장 · N5 섹션 복원 · 확정 화면 복귀)에서 섹션 단위로. 확정 요청은 등록하지 않는다.
  고정 요청 본문은 job 별 삭제 가능한 객체(input/{job_id}/translation_review/)에 두고 불변 명세에는 참조 · 해시만.
- 실행 — 고정 요청을 그대로 재현해 AI 함수를 부른다(모델은 위 「모델」 — 기본 실제 경로, 시험은 주입 대역).
- 채택 — 보고 전체만 · 대상 블록 완결성 · 현재 의미 입력 키 대조 · 자기 producer(translation_llm_review) flag 만 교체. 저장 flag 는 AI flag +
  요청 당시 external_id + dictionary_id + dictionary_verdict_status(공급 스냅샷) + 같은 판정의 reason · unverified_conditions(contract 7.1 B안).
- 상태(section_states) — 규칙 검사의 decide 를 그대로 쓴다(5값). 공개 llmCheck 는 규칙 check 와 독립이며 확정을 막지 않는다.
- 신호(block_signals) — 규칙 신호(text_check.check_signals, 바꾸지 않음)에 같은 (블록, itemKey) 의 LLM 축을 붙이거나 LLM 축만 있는 신호를 더한다.
  각 축은 그 축이 settled 일 때만, 두 축이 모두 settled 이고 같은 고정 묶음(bundle_sha256)일 때만 한 신호로 합친다. 합칠 수 없으면 규칙 축만 —
  이미 유효한 규칙 신호는 LLM 상태와 관계없이 그대로 나간다. 규칙 사유(reason)와 LLM 판단 이유(judgmentReason)는 서로 덮어쓰지 않는다.

BE 결정(사용자 지시 12-03 — docs/README.md 7.1 「LLM 검사 실패 · 재시도」)
- 재시도: 자동 재실행 · 만료 복구 재계산 없음(E7 — execution.automatic_retry_allowed), 사용자 수동 재시도도 없음(MAX_RETRY = 0 — 검사 작업
  verify 는 재시도 API 대상이 아니다). 같은 입력의 최종 실패는 그대로(register 가 재사용)이고 의미 입력이 바뀔 때만 새로 검사한다.
- 오류 코드: AI 실패 보고 = TRANSLATION_REVIEW_{KIND}(규칙 검사 TEXT_CHECK_{KIND} 와 같은 방식). 요청 객체 · 보고 무결성 · 입력 변경은 규칙 검사의
  CHECK_* · INPUT_CHANGED · CHECK_KEY_UNAVAILABLE 을 같은 뜻으로 쓴다. 실행 때 요청 조립 불가 AI_ADAPTER_UNAVAILABLE, 예상 밖 예외
  TRANSLATION_REVIEW_UNEXPECTED. 전부 내부 시도 기록(job_async_task.error_code)이며 공개 llmCheck 는 {state, inputKey} 뿐이다.
- 미등록: 진행 중(in_progress)으로 남기지 않는다. 키 계산 · 요청 조립 불가 → 시도 없이 failed(inputKey null), 요청 지문 계산 불가 → 시도 없이
  failed(현재 키), 요청 객체 저장 실패 → 실행하지 않은 시도(CHECK_REQUEST_STORE_FAILED)로 failed. 어느 것도 완료 · 검사 불필요가 아니며
  N4→N5 는 기다리지 않는다.

하지 않는 것: 서버 확인 이력 · 새 확인 식별자 · 확정 409 확장(PM 12-02), 새 감사 이벤트(사용자 결정 12-02 — 필수조건 아님),
운영 활성화(PIXLATE_ACTIVE_CHECKS 에 llm), 유료 호출 실측(승인 범위 밖 — 대역 시험만 했다).
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import Any, Callable

from sqlalchemy import text
from sqlalchemy.orm import Session

from app import ai_adapters, execution
from app import db as app_db
from app.execution import AdoptContext, AdoptionRejected, AdoptOutcome, Envelope
from app.flows.common import block_key, json_value, report, section_key, submit
from app.manifest import sha256_bytes, sha256_text, stable_json
from app.storage import ObjectMissing, get_store

log = logging.getLogger(__name__)

STAGE = "translation_review"
CHECK = "llm"  # 활성 검사 이름(be-handoff 8.1 — ("rule", "llm"))
PRODUCER = "translation_llm_review"  # 이 검사가 소유 · 교체하는 flag(contract 7.1)
# 누적 재시도 한도 0 — 자동 재실행(E7)과 사용자 수동 재시도 모두 없음(BE 결정 12-03). 다시 검사는 의미 입력이 바뀔 때 새 등록으로만
MAX_RETRY = 0
ERROR_CODE_PREFIX = "TRANSLATION_REVIEW_"  # AI 실패 보고 → TRANSLATION_REVIEW_{KIND}(BE 결정 12-03)


# ---------------------------------------------------------------------------------------------------------
# 주입 지점 — 모델 · 설정. 기본(None)은 실제 경로: AI 함수가 설정 [translation_review] 와 GEMINI_API_KEY 로
# Gemini 판정 모델을 만든다(pipeline.stages.translation_review.default_assistant — ⑧ 번역 어댑터 HandoffTranslator 와 같은 방식)
# ---------------------------------------------------------------------------------------------------------
_model: Any = None
_cfg_provider: Callable[[], dict[str, Any]] | None = None


def set_model(llm: Any | None) -> None:
    """시험 대역 주입(pipeline.vlm.JudgeAssistant 모양). None 이면 실제 경로로 되돌린다."""
    global _model
    _model = llm


def set_config(fn: Callable[[], dict[str, Any]] | None) -> None:
    """파이프라인 설정 공급자 교체(시험용). None 이면 기본(PIXLATE_PIPELINE_CONFIG 또는 pipeline/config/default.toml)."""
    global _cfg_provider
    _cfg_provider = fn


def pipeline_config() -> dict[str, Any]:
    return _cfg_provider() if _cfg_provider is not None else ai_adapters._load_cfg()


# ---------------------------------------------------------------------------------------------------------
# 요청 · 의미 입력 키
# ---------------------------------------------------------------------------------------------------------
class KeysUnavailable(Exception):
    """현재 입력으로 review_input_keys 를 계산할 수 없다(요청 조립 · 묶음 · 입력 불변식 오류). 키를 추정해 만들지 않는다."""


def checkable(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """검사 대상 — 규칙 검사와 같은 정의(be-handoff 8.1)."""
    from app.flows import text_check

    return text_check.checkable(rows)


def request_parts(run: dict[str, Any], section_id: int, rows: list[dict[str, Any]], bundle: dict[str, Any]) -> dict[str, Any]:
    """요청 중 그 시점 DB 값에서 오는 부분. 등록 때 고정한다(실행 때 DB 를 다시 읽지 않는다)."""
    from app.flows import downstream

    targets = checkable(rows)
    tids = {r["id"] for r in targets}
    return {
        "target_country": bundle["target_country"], "regulatory_class": bundle["regulatory_class"],
        "target_lang": (json_value(run["run_scope"]) or {})["target_lang"],
        "section_key": section_key(section_id),
        "blocks": [b.model_dump(mode="json") for b in downstream._text_blocks(section_id, rows)],
        "targets": [{"block_key": block_key(r["id"]), "revision": r["revision"], "text": r["trans_1"],
                     "is_product_label": r["is_product_label"], "is_brand_logo": r["is_brand_logo"]} for r in targets],
        "context": [{"block_key": block_key(r["id"]), "revision": r["revision"],
                     "is_product_label": r["is_product_label"], "is_brand_logo": r["is_brand_logo"]} for r in rows if r["id"] not in tids],
    }


def assemble(run_id: int, parts: dict[str, Any], bundle: dict[str, Any], *, attempt_id: str = "pending") -> dict[str, Any]:
    """TranslationReviewRequest(raw) — 고정 부분 · 고정 묶음으로만 만든다."""
    from app.dictionary_bundle import BundleError, to_ai_bundle
    from pipeline.handoff.envelope import CONTRACT_VERSION

    try:
        ai_bundle = to_ai_bundle(bundle)
    except BundleError as e:
        raise ai_adapters.AdapterUnavailable(f"LLM 판정을 시작할 수 없다: {e}") from e
    return {"contract_version": CONTRACT_VERSION, "execution_id": str(run_id), "attempt_id": attempt_id, "stage": STAGE,
            **parts, "bundle": ai_bundle}


def _bundle(db: Session, run: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    from app.flows import downstream

    return downstream._analysis_bundle(db, (json_value(run["run_scope"]) or {})["analysis_task_id"])


def build_request(db: Session, run: dict[str, Any], section_id: int, rows: list[dict[str, Any]], *, attempt_id: str = "pending"
                  ) -> dict[str, Any]:
    """현재 DB 값으로 만든 요청 — 등록(고정 전) · 현재 의미 키 계산 · 조회 때 요청 지문 확인에만 쓴다."""
    _, bundle = _bundle(db, run)
    return assemble(run["id"], request_parts(run, section_id, rows, bundle), bundle, attempt_id=attempt_id)


def input_keys(request: dict[str, Any], cfg: dict[str, Any]) -> dict[str, str]:
    """블록별 의미 입력 키(E2 — AI review_input_keys 그대로). 계산할 수 없으면 KeysUnavailable."""
    from pipeline.handoff.review import review_input_keys

    try:
        return review_input_keys(request, cfg)
    except ValueError as e:
        raise KeysUnavailable(f"review_input_keys 계산 불가: {e}") from e


def _current(db: Session, run: dict[str, Any], section_id: int, rows: list[dict[str, Any]]
             ) -> tuple[dict[str, Any], dict[str, str]]:
    """현재 요청과 블록별 키. 요청 조립 · 키 계산 불가는 KeysUnavailable(저장소는 부르지 않는다)."""
    try:
        req = build_request(db, run, section_id, rows)
    except ai_adapters.AdapterUnavailable as e:
        raise KeysUnavailable(str(e)) from e
    keys = input_keys(req, pipeline_config())
    if missing := sorted(block_key(r["id"]) for r in checkable(rows) if block_key(r["id"]) not in keys):
        raise KeysUnavailable(f"의미 입력 키 없음 {missing}")
    return req, keys


def current_keys(db: Session, run: dict[str, Any], section_id: int) -> dict[str, str]:
    from app.flows import downstream

    rows = downstream._block_rows(db, section_id)
    if not checkable(rows):
        return {}
    return _current(db, run, section_id, rows)[1]


def _manifest_ok(req: dict[str, Any]) -> bool:
    """현재 요청으로 고정 요청 지문을 만들 수 있는가(AI review_manifest — 순수 함수). 만들 수 없으면 등록되지 않는 입력이다."""
    from pipeline.handoff.review import review_manifest

    try:
        review_manifest(req, pipeline_config())
    except ValueError:
        return False
    return True


# ---------------------------------------------------------------------------------------------------------
# 고정 요청 객체(취소 가능한 보관). 내부 참조 형식 — DB 스키마 · 공개 API 가 아니다(규칙 검사 text_check 와 같은 방식).
#   key  = input/{job_id}/translation_review/{sha256}.json  (job 접두사 — 전체 취소의 접두사 삭제 대상)
#   본문 = stable_json({format, job_id, section_id, request}) UTF-8
# ---------------------------------------------------------------------------------------------------------
REQUEST_FORMAT = "translation-review-request@1"
# 요청 객체 읽기 실패 사유 — 규칙 검사의 기존 코드를 같은 뜻으로 쓴다(BE 결정 12-03)
REQUEST_MISSING, REQUEST_HASH_MISMATCH, REQUEST_READ_FAILED = (
    "CHECK_REQUEST_MISSING", "CHECK_REQUEST_HASH_MISMATCH", "CHECK_REQUEST_READ_FAILED")
REQUEST_STORE_FAILURE_CODE = "CHECK_REQUEST_STORE_FAILED"  # 등록 때 요청 객체 저장 실패(실행하지 않은 시도) — 규칙 검사와 같은 뜻


class RequestStoreFailed(Exception):
    pass


class RequestUntrusted(Exception):
    def __init__(self, code: str, message: str, *, retryable: bool):
        super().__init__(message)
        self.code, self.retryable = code, retryable


def request_key(job_id: int, sha: str) -> str:
    return f"input/{job_id}/{STAGE}/{sha}.json"


def store_request(job_id: int, body: dict[str, Any]) -> dict[str, Any]:
    data = stable_json(body).encode("utf-8")
    sha = sha256_bytes(data)
    key = request_key(job_id, sha)
    store = get_store()
    try:
        store.put_if_absent(key, data, "application/json")
        back = store.get(key)
    except Exception as e:  # noqa: BLE001 — 저장소 장애 종류와 무관하게 실행할 시도를 만들지 않는다
        raise RequestStoreFailed(f"고정 요청 저장 · 되읽기 실패 {key}: {e.__class__.__name__}") from e
    if sha256_bytes(back) != sha:
        raise RequestStoreFailed(f"고정 요청 되읽기 해시 불일치 {key}")
    return {"format": REQUEST_FORMAT, "key": key, "sha256": sha, "size": len(data)}


def read_request(job_id: int, ref: dict[str, Any]) -> dict[str, Any]:
    key, sha = ref.get("key"), ref.get("sha256")
    if ref.get("format") != REQUEST_FORMAT or not isinstance(key, str) or key != request_key(job_id, str(sha)):
        raise RequestUntrusted(REQUEST_HASH_MISMATCH, f"고정 요청 참조가 형식 · job 과 맞지 않는다 {key}", retryable=False)
    try:
        data = get_store().get(key)
    except ObjectMissing:
        raise RequestUntrusted(REQUEST_MISSING, f"고정 요청 객체 없음 {key}", retryable=False) from None
    except Exception as e:  # noqa: BLE001
        raise RequestUntrusted(REQUEST_READ_FAILED, f"고정 요청 읽기 실패 {key}: {e.__class__.__name__}", retryable=False) from e
    if sha256_bytes(data) != sha:
        raise RequestUntrusted(REQUEST_HASH_MISMATCH, f"고정 요청 해시 불일치 {key}", retryable=False)
    body = json.loads(data.decode("utf-8"))
    if body.get("format") != REQUEST_FORMAT or body.get("job_id") != job_id:
        raise RequestUntrusted(REQUEST_HASH_MISMATCH, f"고정 요청 본문 형식 · job 불일치 {key}", retryable=False)
    return body


# ---------------------------------------------------------------------------------------------------------
# 등록
# ---------------------------------------------------------------------------------------------------------
REGISTERED, REUSED, NO_TARGETS, NOT_APPLICABLE = "registered", "reused", "no_targets", "not_applicable"
UNRESOLVED_KEYS, UNRESOLVED_REQUEST_BUILD, UNRESOLVED_REQUEST_INVALID, UNRESOLVED_REQUEST_STORE = (
    "unresolved_keys", "unresolved_request_build", "unresolved_request_invalid", "unresolved_request_store")
# 실행할 시도를 만들지 못한 결과(BE 결정 12-03 — 미등록). 완료 · 「검사 불필요」 · 진행 중이 아니라 그 입력의 검사 실패(failed)로 보인다:
# - unresolved_keys · unresolved_request_build: 시도 없음 — 조회가 현재 입력으로 다시 판단해 failed · inputKey null
# - unresolved_request_invalid: 시도 없음 — 조회가 현재 요청 지문을 다시 계산해 failed · 현재 키
# - unresolved_request_store: 실행하지 않은 시도(CHECK_REQUEST_STORE_FAILED)를 남겨 failed · 현재 키(같은 입력은 재사용 — 저장소를 다시 부르지 않음)
# N4→N5 는 기다리지 않는다(waiting). NO_TARGETS · NOT_APPLICABLE 은 다르다(대상 없음 · 활성 아님 — 시도가 필요 없음).
UNRESOLVED = frozenset({UNRESOLVED_KEYS, UNRESOLVED_REQUEST_BUILD, UNRESOLVED_REQUEST_INVALID, UNRESOLVED_REQUEST_STORE})
# 시도가 failed 로 끝났어도 그 입력의 검사 결과가 아닌 사유(규칙 검사와 같은 기준) — 재사용하지 않고 상태 판정에서 시도 없음으로 본다
NOT_A_CHECK_RESULT = frozenset({"INPUT_CHANGED", "CHECK_KEY_UNAVAILABLE"})


@dataclass
class Registration:
    status: str
    attempt_id: int | None = None
    reason: str | None = None


def run_active(run: dict[str, Any] | None) -> bool:
    from app.flows import text_check

    return CHECK in text_check.run_active_checks(run)


def current_attempt(db: Session, run_id: int, section_id: int, *, lock: bool = False) -> dict[str, Any] | None:
    r = db.execute(
        text("SELECT * FROM job_async_task WHERE parent_task_id = :r AND stage = :st AND unit_id = :s AND is_current"
             + (" FOR UPDATE" if lock else "")),
        {"r": run_id, "st": STAGE, "s": section_id},
    ).mappings().first()
    return dict(r) if r else None


def _supersede(db: Session, cur: dict[str, Any] | None) -> None:
    if cur is not None and cur["status"] in ("pending", "running"):
        db.execute(text("UPDATE job_async_task SET status = 'cancelled', finished_at = now(), lease_epoch = lease_epoch + 1, "
                        "lease_token_hash = NULL, lease_expires_at = NULL WHERE id = :t"), {"t": cur["id"]})


def _retry_origin(cur: dict[str, Any] | None, origin: str) -> str | None:
    return None if cur is None else ("auto" if origin in ("translate", "backfill") else "user")


def register(db: Session, run: dict[str, Any], section_id: int, *, origin: str) -> Registration:
    """그 섹션의 현재 입력에 대한 LLM 판정 시도를 확보한다(호출자가 job · 실행 잠금 · 커밋 · dispatch). 규칙 검사 register 와 같은 규칙:
    - 활성 검사에 llm 이 없거나 · 진행 중 실행이 아니거나 · 포함 섹션이 아니면 not_applicable, 대상이 없으면 no_targets.
    - 현재 시도의 고정 키가 현재 키와 같고 유효하면(대기 · 실행 · 완료 · 최종 실패) reused — 같은 입력의 최종 실패는 그대로(재시도 없음).
    - 다르면 새 시도가 이전 시도를 대체한다(진행 중이면 취소). 재시도 한도는 쓰지 않는다.
    - 키 · 요청 조립 · 지문 계산에 실패하면 시도를 만들지 않고, 요청 객체 저장에 실패하면 실행하지 않은 시도를 failed 로 남긴다(UNRESOLVED 주석).
      검사 부가 처리 오류만 좁게 받는다(DB · 트랜잭션 오류는 그대로 올려 호출자의 채택 · 저장을 기존대로 롤백한다)."""
    from app.flows import downstream
    from pipeline.handoff.review import review_manifest

    if not run_active(run) or run["status"] != "running" or run["cancelled_at"] is not None:
        return Registration(NOT_APPLICABLE, reason="활성 LLM 검사 없음 또는 진행 중 실행 아님")
    sec = downstream._section_row(db, section_id)
    if sec["bucket"] != "include" or section_id not in (json_value(run["run_scope"]) or {}).get("section_ids", []):
        return Registration(NOT_APPLICABLE, reason="포함 섹션 아님")
    rows = downstream._block_rows(db, section_id)
    targets = checkable(rows)
    if not targets:
        return Registration(NO_TARGETS)
    cfg = pipeline_config()
    handoff_id, bundle = _bundle(db, run)
    parts = request_parts(run, section_id, rows, bundle)
    try:
        req = assemble(run["id"], parts, bundle)
    except ai_adapters.AdapterUnavailable as e:
        log.warning("LLM 판정 미등록 run=%s section=%s origin=%s — %s", run["id"], section_id, origin, e)
        return Registration(UNRESOLVED_REQUEST_BUILD, reason=str(e))
    try:
        keys = input_keys(req, cfg)
        if missing := sorted(block_key(r["id"]) for r in targets if block_key(r["id"]) not in keys):
            raise KeysUnavailable(f"의미 입력 키 없음 {missing}")
    except KeysUnavailable as e:
        log.warning("LLM 판정 미등록 run=%s section=%s origin=%s — %s", run["id"], section_id, origin, e)
        return Registration(UNRESOLVED_KEYS, reason=str(e))
    cur = current_attempt(db, run["id"], section_id, lock=True)
    if (cur is not None and cur["status"] in ("pending", "running", "done", "failed")
            and not (cur["status"] == "failed" and cur["error_code"] in NOT_A_CHECK_RESULT)
            and (cur["input_manifest"] or {}).get("input_keys") == keys):
        return Registration(REUSED, attempt_id=cur["id"])
    try:
        _, msha = review_manifest(req, cfg)
    except ValueError as e:
        log.warning("LLM 판정 미등록 run=%s section=%s origin=%s — 고정 요청 지문 계산 불가: %s", run["id"], section_id, origin, e)
        return Registration(UNRESOLVED_REQUEST_INVALID, reason=f"고정 요청 지문 계산 불가: {e}")
    by_key = {block_key(r["id"]): r for r in targets}
    m = {
        "stage": STAGE, "section_id": section_id, "bundle_handoff_id": handoff_id, "bundle_sha256": bundle["sha256"],
        "targets": [{"block_id": by_key[t["block_key"]]["id"], "revision": t["revision"], "text_sha256": sha256_text(t["text"]),
                     "source_sha256": sha256_text(by_key[t["block_key"]]["source_ko"] or "")} for t in parts["targets"]],
        "input_keys": keys, "request_manifest_sha256": msha,
    }
    try:
        m["request_ref"] = store_request(run["job_id"], {"format": REQUEST_FORMAT, "job_id": run["job_id"], "section_id": section_id,
                                                         "request": parts})
    except RequestStoreFailed as e:
        log.warning("LLM 판정 미등록 run=%s section=%s origin=%s — %s", run["id"], section_id, origin, e)
        return _record_store_failure(db, run, section_id, targets, m, cur, origin=origin, reason=str(e))
    _supersede(db, cur)
    aid = execution.create_attempt(
        db, run=run, stage=STAGE, unit_id=section_id, manifest=m, target_count=len(targets), supersedes=cur,
        retry_origin=_retry_origin(cur, origin), max_retry=MAX_RETRY, count_retry=False,
    )
    return Registration(REGISTERED, attempt_id=aid)


def _record_store_failure(db: Session, run: dict[str, Any], section_id: int, targets: list[dict[str, Any]], m: dict[str, Any],
                          cur: dict[str, Any] | None, *, origin: str, reason: str) -> Registration:
    """요청 객체를 저장하지 못한 입력의 실패를 현재 시도 행으로 남긴다(실행 · 전달 · 재시도 없음 — 규칙 검사 _record_store_failure 와 같다).
    고정 명세는 등록 때와 같고 request_ref 만 없다. 같은 입력의 재등록은 register 의 재사용 규칙이 저장 전에 막는다."""
    _supersede(db, cur)
    m = {**m, "registration_failure": {"stage": "request_store", "origin": origin}}
    aid = execution.create_attempt(
        db, run=run, stage=STAGE, unit_id=section_id, manifest=m, target_count=len(targets), supersedes=cur,
        retry_origin=_retry_origin(cur, origin), max_retry=MAX_RETRY, count_retry=False,
    )
    db.execute(text("UPDATE job_async_task SET status = 'failed', finished_at = now(), error_code = :c, error_message = :m "
                    "WHERE id = :t"), {"c": REQUEST_STORE_FAILURE_CODE, "m": reason[:4000], "t": aid})
    return Registration(UNRESOLVED_REQUEST_STORE, attempt_id=aid, reason=reason)


def ensure_check(db: Session, run: dict[str, Any], section_id: int, *, origin: str) -> int | None:
    """register 의 새 시도 id(실행할 새 시도를 만들지 않았으면 None — 저장 실패 기록 행은 전달하지 않는다)."""
    r = register(db, run, section_id, origin=origin)
    return r.attempt_id if r.status == REGISTERED else None


def ensure_for_job(db: Session, job_id: int, section_id: int, *, origin: str) -> int | None:
    """N5 경로(번역문 수정 · 섹션 복원 · 확정 화면 복귀)용. 진행 중인 하류 실행이 없으면 만들지 않는다."""
    run = execution.active_run(db, job_id, "downstream")
    if run is None or not run_active(run):
        return None
    return ensure_check(db, execution.lock_task(db, run["id"]), section_id, origin=origin)


def after_translate(db: Session, run_id: int, section_id: int) -> list[int]:
    """번역 채택 · 부분 실패 채택 트랜잭션에서 실제 저장된 문구로 등록한다(규칙 검사 after_translate 와 같은 자리)."""
    aid = ensure_check(db, execution.lock_task(db, run_id), section_id, origin="translate")
    return [aid] if aid else []


def waiting(db: Session, run: dict[str, Any], section_id: int, attempt: dict[str, Any] | None) -> bool:
    """N4→N5 조건(be-handoff 8.2): 활성 LLM 판정이 끝났는지(채택 또는 최종 실패). 실행할 시도가 없으면(미등록 — 키 · 요청 조립 · 지문 계산 불가)
    기다리지 않는다 — 그 입력은 failed 로 보인다(BE 결정 12-03, in_progress 로 남기지 않음). 저장 실패 기록 행은 이미 failed 다."""
    from app.flows import downstream

    if not run_active(run):
        return False
    if not checkable(downstream._block_rows(db, section_id)):
        return False
    return attempt is not None and attempt["status"] not in ("done", "failed")


# ---------------------------------------------------------------------------------------------------------
# 실행
# ---------------------------------------------------------------------------------------------------------
def _bundle_of_handoff(db: Session, handoff_id: int) -> dict[str, Any]:
    p = db.execute(text("SELECT payload FROM task_handoff WHERE id = :h AND state = 'adopted'"), {"h": handoff_id}).scalar()
    if p is None:
        raise AdoptionRejected(f"고정한 사전 묶음 인계 {handoff_id} 없음", code="INPUT_MISSING")
    return json_value(p)["bundle"]


def result_block_keys(payload: Any) -> list[str] | None:
    if not isinstance(payload, dict):
        return None
    blocks = payload.get("blocks")
    if not isinstance(blocks, list) or not all(isinstance(b, dict) for b in blocks):
        return None
    keys = [b.get("block_key") for b in blocks]
    return keys if all(isinstance(k, str) for k in keys) else None


def failure_code(kind: Any) -> str:
    """AI 실패 분류 → task errorCode(BE 결정 12-03 — TRANSLATION_REVIEW_{KIND})."""
    return ERROR_CODE_PREFIX + (str(kind).upper() if kind else "FAILED")


def execute(attempt_id: int) -> dict[str, Any]:
    """시도 하나를 실행한다(app.tasks.run_translation_review — cpu 큐). 모델은 기본 실제 경로, 시험은 주입 대역."""
    from app.flows import downstream
    from pipeline.handoff.review import run_translation_review
    from pipeline.handoff.validate import validate_report

    def work(lease):
        m = lease.manifest
        try:
            body = read_request(lease.job_id, m["request_ref"])
        except RequestUntrusted as e:
            raise ai_adapters.AdapterFailed(e.code, str(e), retryable=False) from e
        db = app_db.SessionLocal()
        try:
            bundle = _bundle_of_handoff(db, m["bundle_handoff_id"])
        finally:
            db.close()
        if bundle["sha256"] != m["bundle_sha256"]:
            raise AdoptionRejected("고정한 사전 묶음의 내용이 다르다", code="INPUT_CHANGED")
        req = assemble(lease.run_id, body["request"], bundle, attempt_id=str(attempt_id))
        req["expected_input_manifest_sha256"] = m["request_manifest_sha256"]
        # llm=None 이면 AI 함수가 실제 모델을 만든다. 키가 없으면 호출 없이 config_invalid 실패 보고(→ TRANSLATION_REVIEW_CONFIG_INVALID)
        rep = run_translation_review(req, pipeline_config(), llm=_model)
        problems = validate_report(rep, req)
        if problems:
            want = [t["block_key"] for t in req["targets"]]
            keys = result_block_keys(rep.payload) if rep.outcome == "completed" else want
            code = "CHECK_RESULT_INCOMPLETE" if keys is None or sorted(keys) != sorted(want) or len(set(keys)) != len(keys) \
                else "CHECK_RESULT_INVALID"
            raise ai_adapters.AdapterFailed(code, "AI 보고 검증 실패: " + "; ".join(problems[:10]), retryable=False)
        meta = {"input_manifest_sha256": rep.input_manifest_sha256, "implementation": rep.implementation}
        if rep.outcome == "failed":
            f = rep.failure
            # AI 실패 보고 전체(분할 기록 · non_adoptable_diagnostics 포함)를 인계 payload 에 보존한다(be-handoff 8.3 · 8.9)
            env = Envelope(outcome="failed", target_count=len(m["targets"]), input_fingerprint=lease.fingerprint,
                           payload={"error_code": failure_code(f.kind), "message": f"translation_review {f.kind}: {f.message}"[:2000],
                                    "retryable": False, "failure": f.model_dump(mode="json"), STAGE: rep.payload, "report": meta})
        elif rep.outcome == "skipped":
            env = Envelope(outcome="skipped", skip_reason="no_targets", target_count=0, input_fingerprint=lease.fingerprint,
                           payload={STAGE: rep.payload, "report": meta})
        else:
            env = Envelope(outcome="done", target_count=rep.target_count, input_fingerprint=lease.fingerprint,
                           impl_version=str(rep.implementation.get("stage") or rep.implementation)[:200],
                           payload={STAGE: rep.payload, "report": meta})
        return report(attempt_id, submit(lease, env))

    return downstream._guard(attempt_id, work)


# ---------------------------------------------------------------------------------------------------------
# 채택 · 내부 저장
# ---------------------------------------------------------------------------------------------------------
def _same_input(rows: dict[int, dict[str, Any]], m: dict[str, Any]) -> list[int]:
    bad = []
    for t in m["targets"]:
        r = rows.get(t["block_id"])
        if (r is None or r["is_excluded"] is not False or r["trans_1"] is None or sha256_text(r["trans_1"]) != t["text_sha256"]
                or sha256_text(r["source_ko"] or "") != t["source_sha256"]):
            bad.append(t["block_id"])
    return bad


def supplied_verdicts(payload: dict[str, Any]) -> dict[str, str]:
    """보고의 공급 스냅샷(supplied_items.check)에서 {external_id: verdict_status} — 요청 당시 사전 판정값. 현재 사전 행을 읽지 않는다.
    같은 external_id 가 두 번 나오거나 형식이 맞지 않으면 보고 전체를 거절한다(분류를 추정하지 않는다)."""
    out: dict[str, str] = {}
    items = ((payload or {}).get("supplied_items") or {}).get("check")
    if not isinstance(items, list):
        raise AdoptionRejected("공급 스냅샷(supplied_items.check) 없음", code="CHECK_RESULT_INVALID")
    for it in items:
        ext, v = (it or {}).get("external_id"), (it or {}).get("verdict_status")
        if not isinstance(ext, str) or not isinstance(v, str) or ext in out:
            raise AdoptionRejected(f"공급 스냅샷 항목 형식 · 중복 오류 {ext!r}", code="CHECK_RESULT_INVALID")
        out[ext] = v
    return out


def stored_flags(block: dict[str, Any], dict_ids: dict[str, int], verdicts: dict[str, str]) -> list[dict[str, Any]]:
    """AI flag 후보 → 저장 flag(contract 7.1 「BE 저장 형식(LLM flag)」, 사용자 결정 2026-12-02 — B안).
    - 요청 당시 항목 식별자 external_id 를 그대로 두고 DB id(dictionary_id)를 더한다(사전 재적재로 id 가 바뀌어도 대응 보존).
    - dictionary_verdict_status = 같은 보고 공급 스냅샷의 그 external_id verdict_status(요청 당시 값 — 현재 사전 행으로 덮어쓰지 않음).
      금지 항목의 condition_unverifiable 도 금지로 남는다(judgment · undetermined_reason 은 AI 값 그대로).
    - 같은 블록 · 같은 external_id 판정의 reason · unverified_conditions 를 각각 그대로 복사(E3 · AI-12-1 — 자르거나 재추출하지 않음).
      이 reason 은 LLM 판단 이유이며 규칙 flag 의 사전 사유와 producer 로 분리된다(공개 judgmentReason).
    판정이 정확히 하나가 아니거나 · DB id · 스냅샷 판정값이 없으면 보고 전체를 거절한다."""
    by_ext: dict[str, list[dict[str, Any]]] = {}
    for j in block.get("judgments") or []:
        by_ext.setdefault(j.get("external_id"), []).append(j)
    out = []
    for f in block.get("flags") or []:
        if f.get("producer") != PRODUCER:
            raise AdoptionRejected(f"다른 producer 의 flag {f.get('producer')!r}", code="CHECK_RESULT_INVALID")
        ext = f.get("external_id")
        js = by_ext.get(ext) or []
        if len(js) != 1:
            raise AdoptionRejected(f"{block.get('block_key')} · {ext}: 대응 판정이 {len(js)}건", code="CHECK_RESULT_INVALID")
        if ext not in dict_ids:
            raise AdoptionRejected(f"사전 항목 {ext} 의 DB id 없음", code="CHECK_RESULT_INVALID")
        if ext not in verdicts:
            raise AdoptionRejected(f"사전 항목 {ext} 의 공급 스냅샷 판정값 없음", code="CHECK_RESULT_INVALID")
        row = dict(f)  # external_id 보존
        row["dictionary_id"] = dict_ids[ext]
        row["dictionary_verdict_status"] = verdicts[ext]
        row["reason"] = js[0].get("reason")
        row["unverified_conditions"] = list(js[0].get("unverified_conditions") or [])
        out.append(row)
    return out


class LlmReviewHandler:
    """translation_review 단계 핸들러(모듈 import 때 등록 — app.flows 가 import 한다)."""

    def adopt(self, db: Session, ctx: AdoptContext) -> AdoptOutcome:
        h = ctx.handoff
        p = json_value(h["payload"])
        m = ctx.attempt["input_manifest"]
        try:  # 본문 삭제 · 변조 뒤 도착한 보고는 채택하지 않는다(실패 보고 포함)
            read_request(ctx.attempt["job_id"], m["request_ref"])
        except RequestUntrusted as e:
            raise AdoptionRejected(f"채택 전 고정 요청 확인 실패: {e}", code=e.code, retryable=e.retryable) from e
        if h["outcome"] == "failed":
            # AI 실패 보고 = TRANSLATION_REVIEW_{KIND}(execute), BE 쪽 실패 봉투(_guard)는 그 봉투의 error_code 그대로. 재시도 없음(retryable=False)
            f = p.get("failure") or {}
            msg = p.get("message") or f"translation_review {f.get('kind')}: {f.get('message')}"
            code = p.get("error_code") or (failure_code(f.get("kind")) if f else None)
            return AdoptOutcome(status="failed", error_code=code, error_message=str(msg)[:2000], retryable=False)
        if h["outcome"] == "skipped":
            if m["targets"]:
                raise AdoptionRejected("검사 대상이 있는데 정상 생략", code="CHECK_RESULT_INCOMPLETE")
            return AdoptOutcome(status="done", skip_reason="no_targets")
        payload = p.get(STAGE)
        want = {block_key(t["block_id"]): t["block_id"] for t in m["targets"]}
        keys = result_block_keys(payload)
        if keys is None or sorted(keys) != sorted(want) or len(set(keys)) != len(keys):
            raise AdoptionRejected("판정 결과의 대상 블록 누락 · 중복 · 미등록(보고 전체 거절)", code="CHECK_RESULT_INCOMPLETE")
        rows = {r["id"]: dict(r) for r in db.execute(
            text("SELECT id, is_excluded, source_ko, trans_1, compliance_flags FROM text_block WHERE id = ANY(:ids) FOR UPDATE"),
            {"ids": list(want.values())}).mappings().all()}
        if bad := _same_input(rows, m):
            raise AdoptionRejected(f"현재 입력과 다른 판정 결과 {bad}", code="INPUT_CHANGED")
        try:  # 현재 의미 입력 키 대조(job 잠금 안). 섹션 문맥을 소비하므로 다른 블록이 바뀌어도 달라진다(contract 7.2)
            now_keys = current_keys(db, ctx.run, ctx.attempt["unit_id"])
        except KeysUnavailable as e:
            raise AdoptionRejected(f"현재 의미 입력 키를 정할 수 없다 — 채택하지 않는다: {e}", code="CHECK_KEY_UNAVAILABLE") from e
        fixed = m.get("input_keys") or {}
        if changed := sorted(k for k in want if fixed.get(k) is None or now_keys.get(k) != fixed.get(k)):
            raise AdoptionRejected(f"고정 키와 현재 키가 다르다 {changed}", code="INPUT_CHANGED")
        blocks = payload["blocks"]
        ext = sorted({f["external_id"] for b in blocks for f in b.get("flags") or [] if "external_id" in f})
        dict_ids = {r[0]: r[1] for r in db.execute(
            text("SELECT external_id, id FROM expression_dictionary WHERE external_id = ANY(:e)"), {"e": ext}).all()} if ext else {}
        verdicts = supplied_verdicts(payload)  # 요청 당시 사전 판정값(공급 스냅샷) — 현재 expression_dictionary 판정값은 읽지 않는다
        new_by_block = {want[b["block_key"]]: stored_flags(b, dict_ids, verdicts) for b in blocks}  # 모두 변환된 뒤에만 쓴다
        written = {}
        for b in blocks:
            bid = want[b["block_key"]]
            keep = [f for f in (json_value(rows[bid]["compliance_flags"]) or []) if f.get("producer") != PRODUCER]
            db.execute(text("UPDATE text_block SET compliance_flags = CAST(:f AS jsonb) WHERE id = :b"),
                       {"f": stable_json(keep + new_by_block[bid]), "b": bid})
            written[str(bid)] = {"input_key": fixed.get(b["block_key"]), "flags": len(new_by_block[bid]),
                                 "judgments": dict(b.get("counts") or {})}
        return AdoptOutcome(status="done", verify_result={"blocks": written})

    def after_done(self, db, att):
        from app.flows import downstream

        return downstream.progress(db, att["parent_task_id"], att["unit_id"])

    def after_failure(self, db, att, code, retryable):
        # 자동 재실행 없음(E7) · 수동 재시도 없음(BE 결정 12-03) — 최종 실패로 남기고 진행 계산만(N4→N5 · 8.6)
        from app.flows import downstream

        return downstream.progress(db, att["parent_task_id"], att["unit_id"])


execution.register_handler(STAGE, LlmReviewHandler())


# ---------------------------------------------------------------------------------------------------------
# 블록 상태(공개 llmCheck) — 규칙 검사 decide 를 그대로 쓴다
# ---------------------------------------------------------------------------------------------------------
def _adopted_results(db: Session, run_id: int, section_id: int) -> dict[str, dict[str, Any]]:
    """그 섹션에서 정상 채택된 LLM 결과의 블록별 키 · 검사 대상 번역문 SHA · 고정 묶음 SHA(가장 최근 채택이 우선)."""
    out: dict[str, dict[str, Any]] = {}
    for r in db.execute(
        text("SELECT a.input_manifest, h.payload FROM job_async_task a JOIN task_handoff h ON h.task_id = a.id AND h.state = 'adopted' "
             "WHERE a.parent_task_id = :r AND a.stage = :st AND a.unit_id = :s AND a.status = 'done' AND h.outcome = 'done' "
             "ORDER BY h.adopted_at DESC, h.id DESC"),
        {"r": run_id, "st": STAGE, "s": section_id},
    ).all():
        m = json_value(r[0]) or {}
        keys = m.get("input_keys") or {}
        shas = {block_key(t["block_id"]): t.get("text_sha256") for t in m.get("targets") or []
                if isinstance(t, dict) and isinstance(t.get("block_id"), int)}
        for b in ((json_value(r[1]) or {}).get(STAGE) or {}).get("blocks") or []:
            k = b.get("block_key")
            if k in keys and k not in out:
                out[k] = {"inputKey": keys[k], "textSha256": shas.get(k), "bundleSha256": m.get("bundle_sha256")}
    return out


def section_states(db: Session, run: dict[str, Any], section_id: int) -> dict[int, dict[str, Any]]:
    """포함 섹션의 검사 대상 블록 LLM 상태(OpenAPI TextBlock.llmCheck). 현재 키는 조회 시점의 현재 입력으로 계산한다."""
    from app.flows import downstream, text_check

    rows = downstream._block_rows(db, section_id)
    targets = checkable(rows)
    if not targets:
        return {}
    try:
        req, current = _current(db, run, section_id, rows)
    except KeysUnavailable:
        # 현재 입력의 키를 계산할 수 없다 — 시도 없이 그 섹션 검사 대상 블록 failed · inputKey null(BE 결정 12-03, 규칙 검사 U1 과 같음)
        return {r["id"]: {"state": text_check.FAILED, "inputKey": None} for r in targets}
    unregistrable = not _manifest_ok(req)  # 고정 요청 지문을 만들 수 없는 현재 입력 — 등록되지 않으므로 failed(현재 키)
    results = _adopted_results(db, run["id"], section_id)
    cur = current_attempt(db, run["id"], section_id)
    cur_keys = (cur["input_manifest"].get("input_keys") or {}) if cur else {}
    cur_done_blocks: set[str] = set()
    if cur is not None and cur["status"] == "done":
        h = db.execute(text("SELECT payload FROM task_handoff WHERE task_id = :t AND state = 'adopted'"), {"t": cur["id"]}).scalar()
        cur_done_blocks = {b.get("block_key") for b in ((json_value(h) or {}).get(STAGE) or {}).get("blocks") or []}
    out = {}
    for r in targets:
        k = block_key(r["id"])
        res = results.get(k) or {}
        st = text_check.decide(
            current_key=current[k], result_key=res.get("inputKey"),
            attempt_status=cur["status"] if cur else None, attempt_key=cur_keys.get(k),
            # 채택 뒤 저장된 인계 기록의 훼손 · 유실 — 정상 흐름에서는 생기지 않는다(규칙 검사와 같음)
            attempt_done_without_result=(cur is not None and cur["status"] == "done" and k in cur_keys and k not in cur_done_blocks),
            attempt_error_code=cur["error_code"] if cur else None,
            current_unregistrable=unregistrable,
        )
        if st["state"] == text_check.SETTLED:
            st["_textSha256"] = res.get("textSha256")  # 내부 값(공개 아님) — 신호 위치 대조 · 축 결합 판단
            st["_bundleSha256"] = res.get("bundleSha256")
        out[r["id"]] = st
    return out


def job_block_states(db: Session, job_id: int) -> dict[int, dict[str, Any]] | None:
    """작업의 블록별 LLM 상태. 최근 하류 실행에 활성 LLM 검사가 없으면 None(모든 블록 llmCheck=null)."""
    from app.flows import common

    run = execution.latest_run(db, job_id, "downstream")
    if run is None or not run_active(run):
        return None
    out: dict[int, dict[str, Any]] = {}
    for s in common.visible_sections(db, job_id, include_only=True):
        if s["id"] not in (json_value(run["run_scope"]) or {}).get("section_ids", []):
            continue
        out.update(section_states(db, run, s["id"]))
    return out


# ---------------------------------------------------------------------------------------------------------
# 공개 신호 — 규칙 축(text_check.check_signals 그대로) + LLM 축
# ---------------------------------------------------------------------------------------------------------
LLM_AXIS_NULL = {"judgment": None, "undeterminedReason": None, "judgmentReason": None, "unverifiedConditions": None}


def _llm_flag_item(f: Any) -> str | None:
    """공개 신호로 낼 LLM flag 의 항목 키(external_id). 규칙 신호와 같은 조건 — 규제 type · 고정 사전값 regulated · conditional."""
    from app.flows import text_check

    if not isinstance(f, dict) or f.get("producer") != PRODUCER or f.get("type") != "regulatory":
        return None
    if f.get("dictionary_verdict_status") not in text_check.REGULATORY_SIGNAL_STATUSES:
        return None
    ext = f.get("external_id")
    return ext if isinstance(ext, str) and ext else None


def _same_list(values: list[Any]) -> list[str]:
    """한 항목의 LLM flag 들이 같은 판정에서 복사한 확인할 조건 — 모두 같으면 그 목록, 다르면(정상 흐름에서는 없음) 빈 목록."""
    first = values[0] if values else None
    if isinstance(first, list) and all(v == first for v in values):
        return [str(x) for x in first]
    if values:
        log.warning("LLM 신호: 한 항목의 확인할 조건이 flag 마다 다르다 — 섞지 않고 빈 목록")
    return []


def _locations(fs: list[dict[str, Any]], trans1: str | None) -> list[dict[str, Any]]:
    from app.flows import text_check

    out = []
    for f in fs:
        loc = text_check._location(f, trans1)
        if loc is not None:
            out.append(loc)
    return out


def _merge_locations(*groups: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """규칙 신호 locations 와 같은 규칙으로 합친다 — 같은 구간은 하나, 같은 좌표 없는 표현은 하나, 좌표 있는 항목에 있는 표현은 좌표 없이 다시
    내지 않는다. 순서: 좌표 있는 항목(start 순) → 좌표 없는 항목(먼저 나온 순)."""
    spans: dict[tuple[int, int], dict[str, Any]] = {}
    bare: dict[str, dict[str, Any]] = {}
    for g in groups:
        for loc in g or []:
            if loc.get("start") is None:
                bare.setdefault(loc["problemText"], loc)
            else:
                spans.setdefault((loc["start"], loc["end"]), loc)
    located = {x["problemText"] for x in spans.values()}
    return [spans[k] for k in sorted(spans)] + [v for p, v in bare.items() if p not in located]


def block_signals(flags: Any, rule_check: dict[str, Any] | None, llm_check: dict[str, Any] | None,
                  trans1: str | None = None) -> list[dict[str, Any]]:
    """한 블록의 검사 신호(규칙 + LLM 축). 조회(GET /blocks)와 블록 저장 응답이 같은 함수를 쓴다(cfm._block_dict).
    - 규칙 축: text_check.check_signals 결과를 그대로 쓴다(규칙 check settled 일 때만 — 규칙 사유 reason · regulationVerdict · 규칙 위치).
      LLM 상태(진행 · 실패 · 미등록 · 비활성)와 관계없이 그대로 나간다.
    - LLM 축: llmCheck 가 settled 일 때만. 항목(external_id)마다 judgment · undeterminedReason · judgmentReason(LLM flag reason) ·
      unverifiedConditions 를 만든다(AI 값 · 채택 때 복사한 값 그대로 — 자르거나 다시 만들지 않는다).
    - 결합: 같은 itemKey 의 규칙 신호가 있고 두 축의 고정 묶음 SHA 가 같으면 그 신호에 LLM 축 · LLM 위치를 더한다(reason · regulationVerdict 는
      규칙 축 값 그대로). 묶음이 다르거나 알 수 없으면 합치지 않고 규칙 축만 둔다(같은 (blockId, code, itemKey) 를 두 번 내지 않는다).
      규칙 신호가 없으면 LLM 축만 있는 신호를 더한다 — reason null, regulationVerdict = LLM flag 의 고정 사전값.
    - 위치: 축마다 그 축 결과의 대상 번역문 SHA 가 현재 trans1 과 같을 때만 좌표를 싣는다(text_check._location 규칙). 위치 없는 판정은 위치 항목 없음.
    - 모든 검사 신호(prohibited_expression · mandatory_term_unapplied)는 LLM 축 네 필드를 갖는다(없으면 null)."""
    from app.flows import text_check

    out = [{**s, **LLM_AXIS_NULL} for s in text_check.check_signals(flags, rule_check, trans1)]
    if not llm_check or llm_check.get("state") != text_check.SETTLED:
        return out
    groups: dict[str, list[dict[str, Any]]] = {}
    for f in json_value(flags) or []:
        item = _llm_flag_item(f)
        if item is not None:
            groups.setdefault(item, []).append(f)
    if not groups:
        return out
    same_text = trans1 is not None and llm_check.get("_textSha256") is not None and sha256_text(trans1) == llm_check["_textSha256"]
    rule_by_item = {s["itemKey"]: s for s in out if s["code"] == text_check.SIGNAL_PROHIBITED and s.get("itemKey")}
    for item, fs in groups.items():
        axis = {
            "judgment": text_check._uniform(f.get("judgment") for f in fs),
            "undeterminedReason": text_check._uniform(f.get("undetermined_reason") for f in fs),
            "judgmentReason": text_check._uniform(f.get("reason") for f in fs),
            "unverifiedConditions": _same_list([f.get("unverified_conditions") for f in fs]),
        }
        locs = _locations(fs, trans1 if same_text else None)
        rule = rule_by_item.get(item)
        if rule is not None:
            rb, lb = (rule_check or {}).get("_bundleSha256"), llm_check.get("_bundleSha256")
            if rb is None or rb != lb:
                log.warning("LLM 신호: 규칙 · LLM 결과의 고정 묶음이 다르거나 알 수 없다 — 합치지 않고 규칙 축만(항목 %s)", item)
                continue
            rule.update(axis)
            rule["locations"] = _merge_locations(rule.get("locations") or [], locs)
            continue
        out.append({"code": text_check.SIGNAL_PROHIBITED, "reason": None, "basisArticle": None, "evidenceUrl": None, "taskId": None,
                    "retryable": None, "itemKey": item,
                    "regulationVerdict": text_check._uniform(f.get("dictionary_verdict_status") for f in fs),
                    "locations": _merge_locations(locs), **axis})
    return out
