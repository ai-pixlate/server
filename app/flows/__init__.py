"""단계 흐름 — 각 모듈이 import 될 때 execution 에 단계 핸들러를 등록한다."""
from app.flows import analysis, aplus_render, aplus_stage, downstream, final, text_check  # noqa: F401
from app.flows import aplus_flow  # noqa: F401 — aplus_stage 뒤(A+ 단계 핸들러를 진행 연결 핸들러로 덮어 등록)
from app.flows import aplus_slot_check  # noqa: F401 — A+ 슬롯 규칙 검사 핸들러 등록(aplus_slot_check)
from app import llm_review  # noqa: F401,E402 — translation_review 핸들러 등록(번역문 LLM 규제 판정)


def retry_plan(db, attempt: dict) -> dict:
    """사용자 재시도의 새 고정 입력. 단계별 규칙(⑧ 실패 대상만 등)이 있으면 그 모듈이 정한다."""
    if attempt["stage"] == "translate":
        return downstream.translate_retry_plan(db, attempt)
    return {}
