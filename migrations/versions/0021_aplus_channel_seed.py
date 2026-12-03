"""A+ — ① 채널 시드(규격 마스터에 아마존 A+ 행 하나 · 비활성) ② 결과 판 · 모듈 · 텍스트 슬롯 저장 표.

두 부분은 한 마이그레이션이다(12-01 A 채팅 결정 — 0021 은 이 갈래의 미병합 마이그레이션이라 합쳐도 사슬이 바뀌지 않는다).

## ① 채널 시드

근거: 정본 `docs/README.md` 7.9 ① · `docs/openapi.yaml` `ChannelSpec.code`(A+ 채널 `code` = `amazon_us_aplus` — A+ 규격
`pipeline/data/aplus/spec.json` 의 `site` 값), 합의 FE 11-26 · AI 11-26. FE 는 숫자 id 가 아니라 `code` 로 알아본다(id 는 환경마다 다르다).

- **비활성으로만 넣는다.** 서버 A+ 처리 경로가 준비되기 전에는 활성화하지 않는다(7.9 ④) — 비활성이면 MST-05 목록에 나오지 않고,
  작업 생성 · 수정 · 최초 분석의 채널 검증(7.9 ①)이 400 으로 거절한다. 활성화는 별도 결정 · 작업이다.
- 표시 이름(`name`)은 계약 값이 아니다(N1 채널 노출 · 화면 문구는 7.9 ③ P7 미합의) — 비활성 행의 자리 값(NOT NULL 이라 비울 수 없음 · 값은 결정 대기).
  `release` · `description` 은 정본 값이 없어 넣지 않는다(NULL).
- `channel_spec.code` 에는 유일 제약이 없다 → 이미 그 code 행이 있으면(손으로 넣은 환경) 넣지 않고, 둘 이상이면 멈춘다.
- id 는 IDENTITY 로 받는다. 기존 시드(`db/seed.sql` · 1 original · 2 coupang)는 id 를 직접 넣어 순번이 앞당겨지지 않았을 수 있다 —
  넣기 전에 순번을 지금 가장 큰 id 뒤로 맞춘다(순번만 바뀌고 기존 행은 그대로).

## ② 저장 표 — 정본 `docs/openapi.yaml` aplusGet · aplusTextSlotPatch · `docs/README.md` 7.9 ①(FE 12-01 D1 ~ D6)

- `aplus_result`: 작업마다 현재 결과 판 하나(`job_id` 유일 · 작업 삭제 때 함께 지움). `omitted_positions` = 생략 자리 배열(jsonb).
  재구성 · 이전 판 보존 규칙은 7.9 ③ A4 · P1 미결 — 이 표는 현재 판만 담는다.
- `aplus_module`: 구성 자리 `position` 1~7(판 안에서 하나). `displayOrder` 는 저장하지 않고 조회 때 position 차례로 센다(D1).
  셀러 모듈 제외(aplusModulePatch — FE 12-03 · README 7.9 ① 「모듈 제외」): `bucket` include | exclude(섹션 `bucket` 과 같은 값 · 렌더 상태 ·
  `state` 와 분리) · `revision`(실제 bucket 변경에만 +1 · 슬롯 revision 과 독립 · 0 부터).
- `aplus_text_slot`: (모듈, `field_path`) 하나. `order` 는 저장하지 않고 조회 때 기본 순서로 센다(D2 — 템플릿별 예외 미합의).
  `source_block_ids` 는 순서를 지키는 배열(외래 키 없음). `layout_adjust` 는 `text_block.layout_adjust` 와 같은 저장 모양(app/layout_adjust.py).
- 값 목록이 미결인 열(모듈 `state` · 슬롯 `text_origin` · 생략 사유 — 7.9 ③ A9)에는 CHECK 를 두지 않는다.
- 이미지 슬롯 · 모듈 판정 렌더 · 슬롯 검사 결과 표는 없다(7.9 ③ A11 · M · S 미결).
- 결과 판을 만드는 코드(N4 A+ 연결)는 아직 없다 — 운영 DB 에서 이 표들은 비어 있다.

## downgrade(가드를 모두 먼저 본 뒤 표 삭제 → 시드 삭제)

1. 저장 표에 결과 판 행이 있으면 멈춘다(셀러가 고친 문구를 지우지 않는다 — 0014 · 0017 · 0019 선례).
2. 작업이 A+ 채널을 가리키거나 모듈 · 검증 규칙 행(module_spec · validation_rule)이 붙어 있으면 멈춘다
   (외래 키가 SET NULL 이라 지우면 작업의 규격 값이 사라진다 · 이 마이그레이션은 그런 행을 넣지 않는다).
3. 저장 표 3개를 지운다 → 이 code 의 채널 행을 지운다.

번호: 0021(down 0020). 계보 0019(용어집 문구 임베딩, #173) → 0020(규제사전 OTC 종류 열쇠) → 0021 — 번호만 이어지고
내용은 둘 다와 독립이다. 처음엔 0020(down 0019)이었으나 OTC 0020 과 겹쳐 뒤로 옮겼다(12-01 A 채팅 배정).
"""
import importlib.util
from pathlib import Path
from typing import Sequence, Union

from alembic import op

revision: str = "0021"
down_revision: Union[str, None] = "0020"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

CODE = "amazon_us_aplus"

# ③ A+ 단계 실행 배치(A 결정 2026-12-02 · README 7.9 「A+ BE 실행 배치」) — 하류 실행(N4) 안의 job 단위 단계 · 내부 task_type 'aplus'.
# 단계 이름은 AI-32 Stage 이름(pipeline/handoff/envelope.py) 그대로. 제약 · 트리거만 넣고 등록 · 큐 · 활성화는 하지 않는다.
APLUS_STAGES = ("aplus_label", "aplus_plan", "aplus_compress", "aplus_recheck", "aplus_cutout")
_APLUS_IN = "(" + ", ".join(f"'{s}'" for s in APLUS_STAGES) + ")"
_APLUS_K1 = f" OR (stage IN {_APLUS_IN} AND task_type = 'aplus' AND unit_type = 'job')"
_DOWNSTREAM_0015 = "('label', 'logo', 'inpaint', 'style', 'translate', 'preview', 'text_check', 'translation_review')"


def _load(name: str):
    path = Path(__file__).with_name(name)
    spec = importlib.util.spec_from_file_location("_m_" + path.stem, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _exec_defs(with_aplus: bool) -> tuple[str, str, str]:
    """(ck_jat_stage, ck_jat_k1_attempt, job_async_task_guard) — 0015 제약 · 0018 트리거(0019 · 0020 은 이 셋을 바꾸지 않음) 위에 A+ 만 더한다."""
    m15 = _load("0015_text_check_stage.py")
    m18 = _load("0018_reopen_downstream_run.py")
    m08 = m15._m0008()
    stage, k1, _ = m15._defs(True)
    guard = m18.guard_0018()
    if not with_aplus:
        return stage, k1, guard
    verify_tail = m08.STAGE_TASK_TYPE + m15._VERIFY
    if k1.count(verify_tail) != 1 or guard.count(_DOWNSTREAM_0015) != 1:
        raise RuntimeError("0015 · 0018 정의가 예상과 다르다 — 0021 실행 제약을 적용하지 않는다")
    stage = f"stage IS NULL OR {m08._in('stage', m08.STAGES + m15.CHECK_STAGES + APLUS_STAGES)}"
    k1 = k1.replace(verify_tail, verify_tail + _APLUS_K1)
    guard = guard.replace(_DOWNSTREAM_0015, _DOWNSTREAM_0015[:-1] + ", " + _APLUS_IN[1:])
    return stage, k1, guard


def _set_exec(with_aplus: bool) -> None:
    stage, k1, guard = _exec_defs(with_aplus)
    op.execute("ALTER TABLE job_async_task DROP CONSTRAINT ck_jat_stage, DROP CONSTRAINT ck_jat_k1_attempt")
    op.execute(f"ALTER TABLE job_async_task ADD CONSTRAINT ck_jat_stage CHECK ({stage})")
    op.execute(f"ALTER TABLE job_async_task ADD CONSTRAINT ck_jat_k1_attempt CHECK ({k1})")
    op.execute(guard)


def upgrade() -> None:
    op.execute("LOCK TABLE channel_spec IN SHARE ROW EXCLUSIVE MODE")
    op.execute(f"""
DO $$
DECLARE n integer;
BEGIN
  SELECT count(*) INTO n FROM channel_spec WHERE code = '{CODE}';
  IF n > 1 THEN
    RAISE EXCEPTION '0021: channel_spec 에 code {CODE} 행이 % 개 — 하나만 있어야 한다(손으로 정리 뒤 다시)', n;
  END IF;
  IF n = 0 THEN
    -- 순번을 앞으로만 옮긴다(가장 큰 id 와 지금 순번 중 큰 값) — 뒤로 돌려 이미 쓴 번호를 다시 내주지 않는다
    PERFORM setval(pg_get_serial_sequence('channel_spec', 'id'),
                   GREATEST((SELECT max(id) FROM channel_spec),
                            coalesce(pg_sequence_last_value(pg_get_serial_sequence('channel_spec', 'id')::regclass), 0)), true)
      WHERE EXISTS (SELECT 1 FROM channel_spec);
    INSERT INTO channel_spec (code, name, spec_type, is_active)
    VALUES ('{CODE}', '아마존 A+', 'site', false);
  END IF;
END $$;
""")
    _create_store()
    op.execute("SET LOCAL lock_timeout = '5s'")
    _set_exec(True)


def _create_store() -> None:
    """② 저장 표."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("""
CREATE TABLE aplus_result (
  id                 BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
  job_id             BIGINT       NOT NULL REFERENCES job (id) ON DELETE CASCADE,
  omitted_positions  JSONB        NOT NULL DEFAULT '[]'::jsonb,
  created_at         TIMESTAMPTZ  NOT NULL DEFAULT now(),
  CONSTRAINT uq_aplus_result_job UNIQUE (job_id),
  CONSTRAINT ck_aplus_result_omitted_array CHECK (jsonb_typeof(omitted_positions) = 'array')
)""")
    op.execute("""
CREATE TABLE aplus_module (
  id         BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
  result_id  BIGINT    NOT NULL REFERENCES aplus_result (id) ON DELETE CASCADE,
  position   SMALLINT  NOT NULL,
  state      TEXT      NOT NULL,
  template   TEXT      NOT NULL,
  layout     TEXT      NOT NULL,
  mode       TEXT      NULL,
  mirror     BOOLEAN   NOT NULL,
  bucket     VARCHAR(10) NOT NULL DEFAULT 'include',  -- 셀러 모듈 제외(aplusModulePatch — FE 12-03) · 렌더 상태 · state 와 분리
  revision   INTEGER   NOT NULL DEFAULT 0,  -- 모듈 제외 · 복원 낙관적 잠금 — 실제 bucket 변경에만 +1(슬롯 revision 과 독립)
  CONSTRAINT uq_aplus_module_position UNIQUE (result_id, position),
  CONSTRAINT ck_aplus_module_position CHECK (position BETWEEN 1 AND 7),
  CONSTRAINT ck_aplus_module_bucket CHECK (bucket IN ('include', 'exclude'))
)""")
    op.execute("""
CREATE TABLE aplus_text_slot (
  id                BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
  module_id         BIGINT       NOT NULL REFERENCES aplus_module (id) ON DELETE CASCADE,
  field             TEXT         NOT NULL,
  item_index        INTEGER      NULL,
  field_path        TEXT         NOT NULL,
  text              TEXT         NOT NULL,
  text_origin       TEXT         NOT NULL,
  source_block_ids  BIGINT[]     NOT NULL DEFAULT '{}',
  revision          INTEGER      NOT NULL,
  edited            BOOLEAN      NOT NULL DEFAULT false,
  layout_adjust     JSONB        NULL,
  updated_at        TIMESTAMPTZ  NOT NULL DEFAULT now(),
  CONSTRAINT uq_aplus_text_slot_path UNIQUE (module_id, field_path),
  CONSTRAINT ck_aplus_text_slot_item_index CHECK (item_index IS NULL OR item_index >= 0)
)""")


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("LOCK TABLE channel_spec IN SHARE ROW EXCLUSIVE MODE")
    op.execute("LOCK TABLE aplus_result, aplus_module, aplus_text_slot IN ACCESS EXCLUSIVE MODE")
    # 가드를 모두 먼저 본다(1 · 2) — 하나라도 걸리면 아무것도 지우지 않는다
    op.execute(f"""
DO $$
DECLARE r bigint; j integer; m integer; t bigint;
BEGIN
  SELECT count(*) INTO r FROM aplus_result;
  IF r > 0 THEN
    RAISE EXCEPTION '0021 downgrade: A+ 결과 판 % 행이 있다 — 셀러 수정 문구를 지우지 않는다', r;
  END IF;
  SELECT count(*) INTO t FROM job_async_task WHERE stage IN {_APLUS_IN};
  IF t > 0 THEN
    RAISE EXCEPTION '0021 downgrade: A+ 단계 시도 % 행이 있다 — 실행 제약을 되돌리지 않는다', t;
  END IF;
  SELECT count(*) INTO j FROM job WHERE channel_spec_id IN (SELECT id FROM channel_spec WHERE code = '{CODE}');
  SELECT (SELECT count(*) FROM module_spec WHERE channel_spec_id IN (SELECT id FROM channel_spec WHERE code = '{CODE}'))
       + (SELECT count(*) FROM validation_rule WHERE channel_spec_id IN (SELECT id FROM channel_spec WHERE code = '{CODE}')) INTO m;
  IF j > 0 OR m > 0 THEN
    RAISE EXCEPTION '0021 downgrade: {CODE} 채널을 작업 % 개 · 모듈/검증 규칙 % 개가 가리킨다 — 지우지 않는다', j, m;
  END IF;
END $$;
""")
    _set_exec(False)  # 0015 제약 · 0018 트리거로 되돌림
    op.execute("DROP TABLE aplus_text_slot")
    op.execute("DROP TABLE aplus_module")
    op.execute("DROP TABLE aplus_result")
    op.execute(f"DELETE FROM channel_spec WHERE code = '{CODE}'")
