"""판매 사이트 저장 — sales_site 목록 표 + job.sales_site (PRD v3.6.4 F-CH-12 · PL-18 · 3차).

판매 사이트는 규격(channel_spec · job.channel_spec_id)과 따로 저장한다(PM 결정 — 원본 규격에서도 고를 수 있음).
- sales_site(code PK, name, is_active): 판매 사이트 목록의 정본. 식별값은 숫자 id 가 아닌 문자열 code 이고,
  표현 사전(expression_dictionary.site_key)의 채널 행 값과 같다(아마존 = 'amazon' — 변환 없음).
  12월은 아마존만이다(PM 결정). 표시 이름 'Amazon' 은 PM 확정 전 값이다.
- job.sales_site VARCHAR(40) NULL → sales_site(code): NULL = 미선택(채널 규칙 검사를 하지 않는 작업).
  기존 작업은 모두 NULL(미선택)로 남는다 — 백필 없음.

목록에 보이는 조건(활성 + 채널 규칙 행이 있는 사이트)과 작업 값 검증은 app.sales_site 가 정한다. 이 마이그레이션은 분석 · 판정을
바꾸지 않는다(채널 규칙 검사 연결은 AI #102 합의 뒤 다음 단계).

downgrade: job · sales_site 를 ACCESS EXCLUSIVE 로 잠근 뒤 판매 사이트를 고른 작업이 하나라도 있으면 지우지 않고 멈춘다
(0014 와 같은 방식). 없으면 열 · 표를 지운다. 잠금은 확인부터 삭제까지 같은 트랜잭션에서 유지된다.

revision 번호: 0023 은 A 채팅 배정(사슬 0019 #173 → 0020 OTC → 0021 A+ → 0022 갈래 2 → 0023 갈래 3). 병합 순서가 바뀌면 옮긴다.

Revision ID: 0023
Revises: 0022
"""
from typing import Sequence, Union

from alembic import op

revision: str = "0023"
down_revision: Union[str, None] = "0022"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(
        "CREATE TABLE sales_site ("
        " code VARCHAR(40) NOT NULL PRIMARY KEY,"
        " name VARCHAR(100) NOT NULL,"
        " is_active BOOLEAN NOT NULL DEFAULT true,"
        " created_at TIMESTAMPTZ NOT NULL DEFAULT now())"
    )
    op.execute("INSERT INTO sales_site (code, name, is_active) VALUES ('amazon', 'Amazon', true)")
    op.execute("ALTER TABLE job ADD COLUMN sales_site VARCHAR(40) NULL")
    op.execute("ALTER TABLE job ADD CONSTRAINT fk_job_sales_site FOREIGN KEY (sales_site) REFERENCES sales_site (code)")


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    # 건수 확인 전에 두 표를 잠그고 삭제까지 같은 트랜잭션(alembic 실행 하나)에서 유지한다 — 확인과 삭제 사이에 다른 요청이
    # sales_site 를 저장하지 못한다. 먼저 쓰던 트랜잭션이 있으면 그 커밋을 기다린 뒤 세므로 그 값도 세어 멈춘다
    # (5초 안에 잠금을 못 얻으면 lock_timeout 으로 아무것도 바꾸지 않고 실패).
    op.execute("LOCK TABLE job, sales_site IN ACCESS EXCLUSIVE MODE")
    op.execute(
        """
DO $$
DECLARE n bigint;
BEGIN
  SELECT count(*) INTO n FROM job WHERE sales_site IS NOT NULL;
  IF n > 0 THEN
    RAISE EXCEPTION '0023 downgrade 중단 - 판매 사이트를 고른 작업 %개. 지우지 않음', n;
  END IF;
END $$;
"""
    )
    op.execute("ALTER TABLE job DROP CONSTRAINT fk_job_sales_site")
    op.execute("ALTER TABLE job DROP COLUMN sales_site")
    op.execute("DROP TABLE sales_site")
