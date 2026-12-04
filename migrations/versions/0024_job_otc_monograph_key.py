"""작업의 OTC 종류 열쇠 — job.otc_monograph_key.

근거: PM 11-30 결정(3차 통합 기록 15-12-o — 신규 OTC · 복합 작업은 OTC 종류 필수 · 선택 종류 기준 검사 · 종류 없는 기존 작업은
현행 동작 · 백필 없음) · 계약안 `OTC종류별검사-계약안·구현순서-20261130.md` 2-1(DB 줄) · 정본 openapi JobPatch.regulatoryClass
「OTC·복합 → 화장품·잘 모름으로 바꾸면 OTC 종류를 지운다」. 번호 = 12-01 A 배정(0024, down 0023).

1) job.otc_monograph_key VARCHAR(16) NULL — 값은 사전 행 expression_dictionary.monograph_key 와 같은 열쇠 코드(0020).
   기존 행은 모두 NULL 로 둔다(백필 없음 — PM 결정). 그래서 아래 FK · CHECK 는 바로 VALID 로 건다.
2) fk_job_otc_monograph : (target_country, otc_monograph_key) → master_otc_monograph(country_code, monograph_key), RESTRICT.
   MATCH SIMPLE 이라 열쇠가 NULL 이면 검사하지 않는다.
3) ck_job_otc_monograph : 열쇠가 있으면 규제 분류가 otc · combination 이고 국가가 있어야 한다
   (국가가 NULL 이면 MATCH SIMPLE FK 가 검사를 건너뛰므로 CHECK 에서 막는다. 분류 · 국가 모두 IS NOT NULL 을 명시한다).

4) job.otc_monograph_required BOOLEAN NOT NULL DEFAULT false — 「신규 OTC 작업」 내부 표시(응답 필드 아님).
   종류 필수 스위치(PIXLATE_OTC_MONOGRAPH_REQUIRED)가 켜진 서버가 작업을 만들 때만 true 로 넣는다. 기존 행 · 옛 코드가 만든 행은
   false = 「종류 없는 기존 작업 = 현행 동작」(PM 11-30). 최초 분석에서 종류를 필수로 확인하는 대상은 이 값이 true 인 OTC · 복합 작업뿐이다
   (기존 작업 제외 — FE 12-03 동의. 고를 종류가 없는 국가도 제외 — 사용자 12-03).

옛 코드는 두 열을 읽지도 쓰지도 않는다(job INSERT 는 열 이름을 지정한다 — 표시 열은 기본값 false 로 들어간다).
API · 분석 연결은 app/otc_monograph.py · app/routers/jobs.py · app/flows/analysis.py.

downgrade: 열쇠 값이 있는 작업이 한 행이라도 있으면 멈춘다(사용자가 고른 값을 지우지 않는다 — 0019 가드 선례).
  확인 전에 job 을 ACCESS EXCLUSIVE 로 잠근다(DROP COLUMN 도 같은 잠금이 필요하다) — 센 뒤에 값이 들어오는 틈이 없다.
  env.py 는 한 번의 downgrade 를 한 트랜잭션으로 돌리므로 여기서 멈추면 같은 실행의 위 판 단계도 함께 롤백된다.

Revision ID: 0024
Revises: 0023
"""
from typing import Union

from alembic import op

revision: str = "0024"
down_revision: Union[str, None] = "0023"  # 12-01 A 배정. 0021 A+ · 0022 H0 · 0023 판매 사이트 뒤 — 내용은 0020(마스터 표)에만 기댄다
branch_labels = None
depends_on = None

# IS NOT NULL 을 따로 쓴다 — CHECK 는 결과가 NULL 이면 통과시키므로 `NULL IN (...)` 만으로는 분류 미선택 작업을 막지 못한다
KEY_RULE = ("otc_monograph_key IS NULL OR (regulatory_class IS NOT NULL AND regulatory_class IN ('otc', 'combination')"
            " AND target_country IS NOT NULL)")

DOWN_PRECHECK = """
DO $$ DECLARE n int; BEGIN
  SELECT count(*) INTO n FROM job WHERE otc_monograph_key IS NOT NULL;
  IF n > 0 THEN
    RAISE EXCEPTION '0024 downgrade 중단 - OTC 종류가 저장된 작업 %행이 있다(사용자가 고른 값을 지우지 않는다)', n;
  END IF;
END $$;
"""


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("ALTER TABLE job ADD COLUMN otc_monograph_key VARCHAR(16) NULL")
    op.execute(
        "ALTER TABLE job ADD CONSTRAINT fk_job_otc_monograph FOREIGN KEY (target_country, otc_monograph_key) "
        "REFERENCES master_otc_monograph (country_code, monograph_key) ON DELETE RESTRICT"
    )
    op.execute(f"ALTER TABLE job ADD CONSTRAINT ck_job_otc_monograph CHECK ({KEY_RULE})")
    # 상수 기본값이라 PG 11+ 에서는 표를 다시 쓰지 않는다(기존 행 = false)
    op.execute("ALTER TABLE job ADD COLUMN otc_monograph_required BOOLEAN NOT NULL DEFAULT false")


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("LOCK TABLE job IN ACCESS EXCLUSIVE MODE")
    op.execute(DOWN_PRECHECK)
    # 표시 열은 사용자가 고른 값이 아니다(서버가 만든 구분) — 가드 없이 지운다. 다시 올리면 그 작업들은 기존 작업(false)으로 돌아간다
    op.execute("ALTER TABLE job DROP COLUMN otc_monograph_required")
    op.execute("ALTER TABLE job DROP CONSTRAINT ck_job_otc_monograph")
    op.execute("ALTER TABLE job DROP CONSTRAINT fk_job_otc_monograph")
    op.execute("ALTER TABLE job DROP COLUMN otc_monograph_key")
