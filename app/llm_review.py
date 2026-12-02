"""⑧ 번역문 LLM 규제 판정(stage translation_review) — BE 연결 **골격**(운영 경로에 연결하지 않음).

근거: docs/ai/be-handoff.md 8.1~8.3 · 8.6 · 8.13(E2 · E3 · E5 · E7), contract.md 5.3 · 7.1, db-map.md compliance_flags.
AI 함수(pipeline.handoff.review)는 그대로 부른다 — 요청 지문 `review_manifest`, 의미 입력 키 `review_input_keys`(E2), 실행
`run_translation_review`, 보고 검증 `validate_report`.

이 모듈이 하는 것(갈래 11 · 12-02 사용자 승인 범위)
- 요청 구성 — 섹션 검사 대상(규칙 검사와 같은 대상: app.flows.text_check.checkable) → targets, 나머지 섹션 블록 → context.
  라벨 · 로고는 DB 값을 그대로 준다(누락을 false 로 채우지 않는다 — be-handoff 8.1).
- 등록 — 섹션 단위 시도. 고정 요청 본문은 job 별 삭제 가능한 객체(input/{job_id}/translation_review/)에 두고 불변 명세에는 참조 · 해시만.
- 실행 — 고정 요청을 그대로 재현해 AI 함수를 부른다. **모델은 주입된 것만 쓴다**(set_model). 기본값은 「연결 전」이라 유료 모델을 부를 수 없다.
- 채택 — 보고 전체만(부분 채택 없음) · 대상 블록 완결성 · 현재 의미 입력 키 대조 · 자기 producer(translation_llm_review) flag 만 교체.
  저장 flag(contract 7.1 「BE 저장 형식(LLM flag)」 — 사용자 결정 2026-12-02 B안)는 AI flag 필드 + 요청 당시 `external_id` 보존 +
  `dictionary_id` + `dictionary_verdict_status`(공급 스냅샷 값) + 같은 판정의 `reason` · `unverified_conditions`(E3).
  LLM 판정 전체(no_risk 포함) · 범위 · 공급 스냅샷 · 지문은 채택 인계 payload(task_handoff.payload)에 그대로 남는다.

AI 2차 답(12-02 · AI-11 · 12 · 12-1 · 30 · 31)과의 대조 — 지금 코드가 지키는 것
- 항목 식별: AI 가 판정한 항목 식별자는 external_id 이며 flag 에 그대로 남는다. dictionary_id 는 채택 시점 DB 조회로 붙인 내부 보조 값이다.
  같은 ID 라는 사실만으로 규칙 · LLM 결과가 결합된 것이 아니다 — 이 모듈은 결합하지 않는다(공개 신호 단계 · 미구현). 결합할 때는 두 축의
  최신성을 각각 판정하고(축별 의미 키), 두 축이 각각 현재 결과 ∧ 같은 고정 사전 묶음일 때만 한 항목으로 묶는다. 결합할 수 없다고 해서
  이미 유효한 규칙 신호를 숨기지 않는다(contract 7.1 「규칙 · LLM 결합 원칙」, 작업기록 9 · 10절).
- 의미 입력 키: review_input_keys 는 이 단계 시도의 input_manifest.input_keys 에만 둔다. 규칙 검사 키(text_check 시도)와 섞거나 비교하지
  않는다. 키 사용 합의는 공개 필드 이름(llmCheck.inputKey 등) 확정이 아니다.
- 판단 이유 · 확인할 조건: 판정의 reason 과 unverified_conditions 를 각각 그대로 복사한다. 이유 문장에 조건이 겹쳐 있어도 자르거나 다시
  추출하지 않는다. 이 값은 translation_llm_review flag 에만 있고 규칙 flag · 규칙 사전 사유를 덮어쓰지 않는다(producer 단위 교체).
  공개 응답에서의 배치는 BE–FE 계약.
- 금지/조건부 분류: 분류를 계산 · 변환하지 않는다. 채택 때 같은 보고의 공급 스냅샷(supplied_items.check) verdict_status 를 flag 의
  dictionary_verdict_status 로 복사한다(요청 당시 값 · 규칙 flag 와 같은 키 — U-5 BE 안 B). 현재 expression_dictionary 판정값은 읽지 않는다.
  금지 항목의 condition_unverifiable 을 조건부로 바꾸지 않는다(judgment · undetermined_reason 을 AI 값 그대로 저장).

이 모듈이 **하지 않는 것**(운영 경로 비활성 — 공유 파일 조정 전까지)
- 단계 핸들러 등록(execution.register_handler)을 import 때 하지 않는다. app/flows 가 이 모듈을 import 하지 않는다.
- app/tasks 진입점 · dispatch 표(execution.TASK_BY_STAGE) · 단계 표(execution.STAGE_TASK · STAGE_RUN_KIND)에 translation_review 가
  없으므로 register 는 운영에서 시도를 만들 수 없다(create_attempt 가 ExecutionError). 활성 검사 설정(PIXLATE_ACTIVE_CHECKS)도 llm 을 거절한다.
- 공개 상태(llmCheck) · 신호(ReviewSignal LLM 축) · 확정 조건 · N4→N5 대기 · 복구 · 취소 처리 — 정본 확정 · 공유 파일 조정 뒤.
- 새 감사 이벤트(audit_log) — 추가하지 않는다. 미결은 「새 감사 이벤트를 추가할 때의 action_type 값」에 한정된다. 보존 요구는 이미 있는
  시도 행 · 채택 인계 payload · flag 기록으로 충족하며, 새 감사 이벤트를 운영 연결의 필수조건으로 두지 않는다(필수라는 근거가 나오면 그때 연결).
- 서버 확인 이력 · 새 확인 식별자 · 확정 409 확장 — 만들지 않는다(PM 12-02). 채택 인계 payload · 시도 행은 실행의 기술적 처리 기록이며
  FE 확인창의 확인 이력이 아니다.

오류 코드 — 이 모듈이 task.error_code 로 남길 수 있는 값은 **골격의 제안**이다. 기존 문자열을 재사용했다고 LLM 경로의 계약이 확정된 것이
아니다(실패 처리에서 저장되면 이후 공개 응답 /tasks errorCode 에 나타날 수 있다). 운영 연결 전에 정본과 맞춘다. 새 코드는 만들지 않는다.
- AI 실패 보고(failure.kind)를 채택하면 이 모듈은 error_code 를 넘기지 않고, execution.adopt 의 기존 기본 실패 값 `FAILED` 로 기록된다
  (값이 비는 것이 아니라 「지금 기본 실패 값으로 기록되는 동작」). kind 는 error_message · 인계 payload 에 남는다.

재시도 — 두 경로를 나눈다
- 자동 재실행 · 만료 복구 재계산: 하지 않는다(E7 확정 — API 요청 단계 재요청 1회만). execution.automatic_retry_allowed 가 translation_review 를
  이미 막고 있고(유지), after_failure 도 새 시도를 만들지 않는다.
- 사용자 수동 재시도: **정하지 않았다.** execution.create_retry 는 수동 재시도에도 max_retry 한도를 적용하므로, 골격의 임시 설정
  max_retry=0 이면 수동 재시도도 막힌다. 이것은 「수동 재시도 금지」가 확정됐다는 뜻이 아니다 — 운영 연결 전에 수동 재시도 허용 여부 ·
  횟수 · 대상(검사 작업이 사용자 재시도 API 대상인지)을 정하고, 자동 복구 경로와 수동 재시도 경로를 각각 검증한다.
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
# 골격의 임시 설정(확정 아님). 자동 재실행 금지(E7)는 automatic_retry_allowed 가 따로 맡는다 — 이 값은 create_retry 의 누적 한도라
# 0 이면 사용자 수동 재시도까지 막힌다. 수동 재시도 정책은 미정(모듈 머리 「재시도」) — 운영 연결 전에 정하고 새 횟수를 임의로 넣지 않는다.
MAX_RETRY = 0


# ---------------------------------------------------------------------------------------------------------
# 주입 지점 — 모델 · 설정(시험 대역 · 이후 실제 연결)
# ---------------------------------------------------------------------------------------------------------
class ModelNotConnected(ai_adapters.AdapterUnavailable):
    """LLM 판정 모델이 주입되지 않았다(연결 전). 실제 모델을 기본값으로 부르지 않는다."""


class _PendingModel:
    config = {"model": "pending"}

    def __call__(self, prompt, payload, image):  # pragma: no cover — 실행 전에 막힌다(execute)
        raise ModelNotConnected("LLM 판정 모델 연결 전")


_model: Any = _PendingModel()
_cfg_provider: Callable[[], dict[str, Any]] | None = None


def set_model(llm: Any | None) -> None:
    """판정 모델 주입(pipeline.vlm.JudgeAssistant 모양). None 이면 「연결 전」으로 되돌린다."""
    global _model
    _model = llm if llm is not None else _PendingModel()


def model_connected() -> bool:
    return not isinstance(_model, _PendingModel)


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
    """현재 입력으로 review_input_keys 를 계산할 수 없다(요청 · 묶음 · 입력 불변식 오류). 키를 추정해 만들지 않는다."""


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
    """현재 DB 값으로 만든 요청 — 등록(고정 전)과 현재 의미 키 계산에만 쓴다."""
    _, bundle = _bundle(db, run)
    return assemble(run["id"], request_parts(run, section_id, rows, bundle), bundle, attempt_id=attempt_id)


def input_keys(request: dict[str, Any], cfg: dict[str, Any]) -> dict[str, str]:
    """블록별 의미 입력 키(E2 — AI review_input_keys 그대로). 계산할 수 없으면 KeysUnavailable."""
    from pipeline.handoff.review import review_input_keys

    try:
        return review_input_keys(request, cfg)
    except ValueError as e:
        raise KeysUnavailable(f"review_input_keys 계산 불가: {e}") from e


def current_keys(db: Session, run: dict[str, Any], section_id: int) -> dict[str, str]:
    from app.flows import downstream

    rows = downstream._block_rows(db, section_id)
    if not checkable(rows):
        return {}
    try:
        req = build_request(db, run, section_id, rows)
    except ai_adapters.AdapterUnavailable as e:
        raise KeysUnavailable(str(e)) from e
    return input_keys(req, pipeline_config())


# ---------------------------------------------------------------------------------------------------------
# 고정 요청 객체(취소 가능한 보관). 내부 참조 형식 — DB 스키마 · 공개 API 가 아니다(규칙 검사 text_check 와 같은 방식).
#   key  = input/{job_id}/translation_review/{sha256}.json  (job 접두사 — 전체 취소의 접두사 삭제 대상)
#   본문 = stable_json({format, job_id, section_id, request}) UTF-8
# ---------------------------------------------------------------------------------------------------------
REQUEST_FORMAT = "translation-review-request@1"
# 요청 객체 읽기 실패 사유 — 규칙 검사의 기존 내부 사유 코드를 같은 뜻으로 쓰자는 **제안**(새 코드를 만들지 않는다 · LLM 경로 계약은 미확정)
REQUEST_MISSING, REQUEST_HASH_MISMATCH, REQUEST_READ_FAILED = (
    "CHECK_REQUEST_MISSING", "CHECK_REQUEST_HASH_MISMATCH", "CHECK_REQUEST_READ_FAILED")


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
    except Exception as e:  # noqa: BLE001 — 저장소 장애 종류와 무관하게 등록하지 않는다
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
# 시도를 만들지 않은 결과 — 호출부 연결 조건(운영 연결 때 지킨다):
# - 「미등록」은 검사 성공 · 「검사 불필요」 · 검사 완료가 아니다. 그 섹션의 현재 입력은 LLM 판정 결과가 없는 상태로 남는다.
# - 호출부(번역 채택 · N5 저장 등)는 이 결과로 진행 · 확정 조건을 「끝남」으로 계산하지 않고, 결과를 로그 · 등록 보고에 구분해 남긴다.
# - 그 입력을 공개 상태(실패 · 진행 중 등)로 어떻게 보일지, 재시도(재등록) 계약은 합의 전까지 정하지 않는다.
# NO_TARGETS · NOT_APPLICABLE 은 다르다(대상 없음 · 활성 아님 — 시도가 필요 없음).
UNRESOLVED = frozenset({UNRESOLVED_KEYS, UNRESOLVED_REQUEST_BUILD, UNRESOLVED_REQUEST_INVALID, UNRESOLVED_REQUEST_STORE})
# 시도가 failed 로 끝났어도 그 입력의 검사 결과가 아닌 사유(규칙 검사와 같은 기준 · LLM 경로 적용은 제안) — 재사용하지 않는다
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


def register(db: Session, run: dict[str, Any], section_id: int, *, origin: str) -> Registration:
    """그 섹션의 현재 입력에 대한 LLM 판정 시도를 확보한다(호출자가 job · 실행 잠금 · 커밋 · dispatch).
    운영 경로에서는 부르지 않는다(모듈 머리 참고). 규칙 검사 register 와 같은 규칙:
    - 활성 검사에 llm 이 없거나 · 진행 중 실행이 아니거나 · 포함 섹션이 아니면 not_applicable, 대상이 없으면 no_targets.
    - 현재 시도의 고정 키가 현재 키와 같고 유효하면 reused. 다르면 새 시도가 이전 시도를 대체한다(진행 중이면 취소).
    - 키 · 요청 조립 · 지문 · 요청 객체 저장에 실패하면 시도를 만들지 않는다(unresolved_* — UNRESOLVED). 실패 기록 행은 만들지 않는다 —
      그 입력의 실패를 어떻게 보일지(errorCode 포함)는 정본에 없다. 호출부는 이것을 검사 완료로 보지 않는다(UNRESOLVED 주석의 연결 조건)."""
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
        return Registration(UNRESOLVED_REQUEST_STORE, reason=str(e))
    _supersede(db, cur)
    aid = execution.create_attempt(
        db, run=run, stage=STAGE, unit_id=section_id, manifest=m, target_count=len(targets), supersedes=cur,
        retry_origin=None if cur is None else ("auto" if origin in ("translate", "backfill") else "user"),
        max_retry=MAX_RETRY, count_retry=False,
    )
    return Registration(REGISTERED, attempt_id=aid)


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


def execute(attempt_id: int) -> dict[str, Any]:
    """시도 하나를 실행한다(워커 진입점 후보 — app/tasks 에는 연결하지 않음). 주입된 모델만 쓴다."""
    from app.flows import downstream
    from pipeline.handoff.review import run_translation_review
    from pipeline.handoff.validate import validate_report

    def work(lease):
        if not model_connected():  # 실제 모델을 기본값으로 부르지 않는다 — 연결 전 실패로 남긴다
            raise ModelNotConnected("LLM 판정 모델 연결 전 — 실행하지 않는다")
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
                           payload={"failure": f.model_dump(mode="json"), STAGE: rep.payload, "report": meta})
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
      이 reason 은 LLM 판단 이유이며 규칙 flag 의 사전 사유와 producer 로 분리된다.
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
    """translation_review 단계 핸들러. **등록하지 않는다** — 시험이 execution._handlers 에 직접 끼운다."""

    def adopt(self, db: Session, ctx: AdoptContext) -> AdoptOutcome:
        h = ctx.handoff
        p = json_value(h["payload"])
        m = ctx.attempt["input_manifest"]
        try:  # 본문 삭제 · 변조 뒤 도착한 보고는 채택하지 않는다(실패 보고 포함)
            read_request(ctx.attempt["job_id"], m["request_ref"])
        except RequestUntrusted as e:
            raise AdoptionRejected(f"채택 전 고정 요청 확인 실패: {e}", code=e.code, retryable=e.retryable) from e
        if h["outcome"] == "failed":
            f = p.get("failure") or {}
            msg = p.get("message") or f"translation_review {f.get('kind')}: {f.get('message')}"
            # AI 실패 보고: 이 모듈은 error_code 를 넘기지 않는다 → execution.adopt 가 기존 기본 실패 값 FAILED 로 기록한다(LLM 전용 값은 정본에 없음).
            # BE 쪽 실패 봉투(_guard 의 failed_envelope)는 그 봉투의 error_code(CHECK_RESULT_* · AI_ADAPTER_UNAVAILABLE 등 — 제안)를 그대로 쓴다
            return AdoptOutcome(status="failed", error_code=p.get("error_code"), error_message=str(msg)[:2000], retryable=False)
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
        return []  # N4→N5 진행 연결은 공유 파일(downstream.progress) 조정 뒤

    def after_failure(self, db, att, code, retryable):
        return []  # 자동 재실행 없음(E7). 사용자 수동 재시도는 이 경로가 아니다(미정 — 모듈 머리) · 진행 연결은 공유 파일 조정 뒤
