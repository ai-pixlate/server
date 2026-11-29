"""하류 대표 실행 재개 허용 — job_async_task_guard 의 「done · cancelled 상태는 바꿀 수 없다」에 좁은 예외 하나.

N6 최종 렌더 실패 → N5 복귀(PM 11-27 N-1 · N-2 · 실행계획 3차 10번 앞부분, app.flows.review_return)는 확정이 done 으로 닫은
**같은 하류 실행을 다시 연다**(running). 0008 트리거는 done · cancelled 행의 상태 변경을 모두 막으므로 그 한 전이만 허용한다.

허용(이것만): 신규 실행 체계(execution_schema_version = 1)의 **대표 실행**(parent_task_id IS NULL — 0008 K4: run_kind · run_scope 필수)
이면서 run_kind = 'downstream', 취소되지 않은(cancelled_at IS NULL, 바뀐 뒤에도 NULL) 행의 status done → running.
계속 거절: 분석 · 최종 렌더 대표 실행의 재개, 모든 시도 행(parent_task_id 있음)의 done · cancelled 변경, cancelled 행의 재개,
done → running 외의 done 변경(done → failed 등). 식별자 · 실행 범위(run_scope) · 고정 입력 불변, 대체된 시도의 현재 복원 금지,
lease_epoch 감소 금지 등 다른 규칙은 그대로다 — 0015 마이그레이션 파일이 만드는 함수 정의(`_defs(True)[2]`)를 파일에서 재구성해
그 한 조건만 바꾼다(0015 와 같은 방식). 실행 중인 DB 의 함수 본문을 읽지 않는다 — DB 가 0015 정의와 다르게 손으로 바뀌어 있으면
그 차이는 이 마이그레이션이 덮어쓴다(일회용 DB 에서 0017 → 0018 적용 뒤 `prosrc` 가 이 정의와 같음만 확인했다).
같은 작업 · 같은 실행 종류의 활성 대표 중복 금지(U1 — uq_jat_u1_active_run)는 그대로라 재개도 막는다.
작업 상태 · 소유 · 현재 분석과의 일치 · 다른 활성 하류 실행 여부는 서비스(return_to_review)가 작업 행 잠금 아래 확인한다.

downgrade: 트리거 함수를 0015 파일 정의로 되돌리기만 한다 — 업무 행을 지우거나 완료로 바꾸지 않는다.
  시험으로 확인한 것(일회용 DB): 되돌린 뒤 이미 재개돼 running 인 하류 실행은 running 그대로이고(running → done/cancelled 는 옛 규칙도
  허용), 그 뒤 다시 done 이 되면 옛 규칙에 따라 다시 열 수 없다.
  애플리케이션 롤백(옛 이미지) 호환성은 **검증하지 않았다** — 다시 열린 실행이 남은 상태에서 옛 앱 · 복구 프로세스 · 스키마 버전 점검
  (옛 이미지가 모르는 revision 0018)이 어떻게 동작하는지는 확인 전이다.

revision 번호: 0018 은 #157(feature/job-auto-cancel) 의 head 0017 뒤 — **병합 전 재확인**(develop 에 다른 0018 이 먼저 들어가면 옮긴다).

Revision ID: 0018
Revises: 0017
"""
import importlib.util
from pathlib import Path
from typing import Union

from alembic import op

revision: str = "0018"
down_revision: Union[str, None] = "0017"
branch_labels = None
depends_on = None

OLD_TERMINAL = """    IF OLD.status IN ('done', 'cancelled') AND NEW.status <> OLD.status THEN
      RAISE EXCEPTION 'job_async_task %: % 상태는 바꿀 수 없다', OLD.id, OLD.status;
    END IF;"""
NEW_TERMINAL = """    IF OLD.status IN ('done', 'cancelled') AND NEW.status <> OLD.status
       AND NOT (OLD.status = 'done' AND NEW.status = 'running' AND OLD.parent_task_id IS NULL
                AND OLD.run_kind = 'downstream' AND OLD.execution_schema_version = 1
                AND OLD.cancelled_at IS NULL AND NEW.cancelled_at IS NULL) THEN
      RAISE EXCEPTION 'job_async_task %: % 상태는 바꿀 수 없다', OLD.id, OLD.status;
    END IF;"""


def _m0015():
    path = Path(__file__).with_name("0015_text_check_stage.py")
    spec = importlib.util.spec_from_file_location("_m0015_text_check_stage", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def guard_0015() -> str:
    """0015 upgrade 가 만든 현재 함수 정의(CREATE OR REPLACE) — 0016 · 0017 은 트리거를 바꾸지 않는다."""
    return _m0015()._defs(True)[2]


def guard_0018() -> str:
    g = guard_0015()
    if g.count(OLD_TERMINAL) != 1:
        raise RuntimeError("0015 트리거 정의가 예상과 다르다 — 0018 을 적용하지 않는다")
    return g.replace(OLD_TERMINAL, NEW_TERMINAL)


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(guard_0018())


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(guard_0015())
