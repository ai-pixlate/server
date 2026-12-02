"""규제사전 v12: OTC 종류 열쇠(monograph_key) · OTC 종류 마스터.

근거: PR #103(0009 — 원래 번호, 0008 위) 중 열쇠 열 · 마스터 표 · 열쇠 규칙만 최신 계보(0019) 위로 옮긴 것.
규제사전_구축과_작동흐름_2026-10-30 §1-3 · §3-0 · §3-3, 10-29 백엔드 DA-3(OTC 종류 값은 코드가 아니라 마스터 테이블).
#103 의 교체 적재용 retired_at · 부분 UNIQUE 는 넣지 않는다 — 항목 ID 단일 UNIQUE 를 그대로 둔다
(app/flows/text_check.py 의 항목 ID → PK 조회가 항목 ID 하나에 행 하나를 전제한다).

1) master_otc_monograph — 국가별 OTC 종류 선택지. (country_code, monograph_key) 한 행.
   미국 4개를 넣는다: M020 선크림 · M006 여드름 · M032 비듬·지루성 피부염·건선 · M016 피부보호제.
   master_country 는 마이그레이션이 채우지 않으므로 외래키를 걸지 않는다.
   조회 API · 작업 필드는 이 판에 없다(표와 시드만).
2) expression_dictionary.monograph_key VARCHAR(16) NULL
   - fk_expr_dict_monograph : (target_country, monograph_key) → master_otc_monograph, RESTRICT. NULL 이면 검사하지 않는다.
   - ck_expr_dict_monograph_key (NOT VALID) : 규제 행은 common 이면 비우고 cosmetic · otc 면 채운다(현지 · 채널 행은 대상 아님).
     지금 적재본(dev = v12 10-30 최종, 11-10 전체 교체)의 cosmetic · otc 행에는 열쇠가 없다. NOT VALID 는 이 마이그레이션 시점의
     기존 행 일괄 검사만 미룬다 — 새 INSERT 와 기존 행의 모든 UPDATE 에는 적용된다.
     · 적재 도구(app.dictionary_ingest load)는 파일의 열쇠를 함께 쓰므로 통과한다.
     · 열쇠 없이 기존 cosmetic · otc 행만 고치는 다른 UPDATE(수동 SQL 등)는 거부된다 — 마이그레이션과 재적재 사이에 다른 사전 수정을 끼우지 않는다.
     재적재 뒤 `ALTER TABLE expression_dictionary VALIDATE CONSTRAINT ck_expr_dict_monograph_key` 로 전체를 검사한다.
   분석 묶음(app.dictionary_bundle)은 이 열을 읽지 않는다 — 규제 행 선택 · 묶음 내용 · 지문은 이 판에서 바뀌지 않는다.

downgrade: CHECK · FK · 열 · 마스터 표를 지운다. 사전 행은 지우지 않고 열쇠 값만 사라진다(파일에서 다시 적재할 수 있다).

Revision ID: 0020
Revises: 0019
"""
from typing import Union

import sqlalchemy as sa
from alembic import op

revision: str = "0020"
down_revision: Union[str, None] = "0019"  # 번호만 이어진다 — 0019(임베딩 표)와 내용은 독립
branch_labels = None
depends_on = None

# (국가, 열쇠, 한국어 표시 이름, 영문 짧은 이름, 표시 순서) — PR #103 0009 시드 그대로(작동흐름 §3-0 표, 10/27 PM 한국어·영문 병기)
OTC_MONOGRAPHS = [
    ("US", "M020", "선크림", "Sunscreen", 1),
    ("US", "M006", "여드름", "Acne", 2),
    ("US", "M032", "비듬·지루성 피부염·건선", "Dandruff · Seborrheic Dermatitis · Psoriasis", 3),
    ("US", "M016", "피부보호제", "Skin Protectant", 4),
]

KEY_RULE = (
    "dict_type <> 'regulatory'"
    " OR (regulatory_class = 'common' AND monograph_key IS NULL)"
    " OR (regulatory_class IN ('cosmetic', 'otc') AND monograph_key IS NOT NULL)"
)


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    table = op.create_table(
        "master_otc_monograph",
        sa.Column("country_code", sa.String(8), nullable=False),
        sa.Column("monograph_key", sa.String(16), nullable=False),
        sa.Column("name_ko", sa.String(100), nullable=False),
        sa.Column("name_en_short", sa.String(200), nullable=False),
        sa.Column("display_order", sa.SmallInteger(), nullable=False),
        sa.PrimaryKeyConstraint("country_code", "monograph_key", name="pk_master_otc_monograph"),
    )
    op.bulk_insert(table, [
        {"country_code": c, "monograph_key": k, "name_ko": ko, "name_en_short": en, "display_order": o}
        for c, k, ko, en, o in OTC_MONOGRAPHS
    ])
    op.add_column("expression_dictionary", sa.Column("monograph_key", sa.String(16), nullable=True))
    op.create_foreign_key(
        "fk_expr_dict_monograph", "expression_dictionary", "master_otc_monograph",
        ["target_country", "monograph_key"], ["country_code", "monograph_key"], ondelete="RESTRICT",
    )
    op.execute(f"ALTER TABLE expression_dictionary ADD CONSTRAINT ck_expr_dict_monograph_key CHECK ({KEY_RULE}) NOT VALID")


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.drop_constraint("ck_expr_dict_monograph_key", "expression_dictionary", type_="check")
    op.drop_constraint("fk_expr_dict_monograph", "expression_dictionary", type_="foreignkey")
    op.drop_column("expression_dictionary", "monograph_key")
    op.drop_table("master_otc_monograph")
