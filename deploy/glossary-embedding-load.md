# 용어집 문구 임베딩 적재 — 도구 규칙

용어집 문구 임베딩 파일(NPZ)을 DB 의 세트 표 · 벡터 표(마이그레이션 `0019`)에 넣는 도구 `app/glossary_embedding_load.py` 의 규칙이다.
검색 · 번역 공급 연결은 하지 않는다(적재만). 입력 파일(NPZ · 적재본 xlsx)은 읽기만 한다.

## 1. 확장 의존

- `0019` 는 대상 DB 에 `vector` 확장이 없으면 `0019 중단 - vector 확장이 이 DB 에 없다` 로 멈춘다. 확장은 설치하지 않는다.
- 한 번의 `alembic upgrade` 는 한 트랜잭션이다. 그래서 여기서 멈추면 같은 실행에서 앞서 올린 판도 함께 롤백된다.
- `0019` downgrade 는 세트가 한 행이라도 있으면 멈춘다. 세기 전에 두 표를 `ACCESS EXCLUSIVE` 로 잠근다.
  - 그래서 진행 중인 `load` · `activate` · `rollback` · `plan` 이 끝난 뒤(최대 5초 대기)의 커밋된 상태를 센다.
  - 센 뒤에는 downgrade 가 끝날 때까지 새 세트를 넣을 수 없다.
- `0019` 를 포함한 판을 배포하려면 **대상 DB 에 확장이 먼저 준비돼 있어야 한다.**
  - 확장 설치는 별도 단계다. `vector` 는 trusted 확장이 아니라 superuser(RDS 는 `rds_superuser`)가 설치한다.
- 시험 DB: `tests/exec_db.py` 의 `prepare_vector()` 가 시험 DB 를 만들 때마다 `CREATE EXTENSION IF NOT EXISTS vector` 를 한다. 시험 서버에 `vector` 가 있어야 한다.
  - 「확장 없음」 동작은 `tests/test_glossary_embedding_load.py` 가 template0 DB 로 따로 본다.

## 2. 명령

```
python -m app.glossary_embedding_load plan     --npz V.npz --expect-sha256 <64자> --xlsx P.xlsx [--set-key K]
python -m app.glossary_embedding_load load     --npz V.npz --expect-sha256 <64자> --xlsx P.xlsx [--set-key K]
python -m app.glossary_embedding_load activate --set-key K
python -m app.glossary_embedding_load rollback --set-key <지금 active> --to <retired 세트 set_key | none>
```

- 종료 코드(실제 동작):

  | 코드 | 경우 |
  |---|---|
  | 0 | 성공(무변경 재실행 포함) |
  | 1 | 검사 불일치(`--expect-sha256` 형식 오류 · SHA-256 불일치 · NPZ 읽기 불가 포함) — 쓰지 않음 |
  | 1 | 트랜잭션 안의 DB 거부(값 길이 초과 · `lock_timeout` 초과 등) — 전체 롤백 |
  | 1 | **DB 접속 실패** — 도구가 잡지 않아 traceback 이 나고 파이썬 기본 종료 코드 1 |
  | 2 | 사용법 오류(인자 · `--set-key` 길이) · `DATABASE_URL` 없음(빈 값 포함) · `vector` 확장 없음 · 0019 표 없음 · 입력 파일 없음/읽기 불가 |

  - 확인 순서는 접속 → 확장 · 표 → 파일 검사다. 그래서 확장 · 표가 없는 DB 에서는 `--expect-sha256` 형식 오류 · 없는 파일도 2 로 먼저 끝난다.
- DB 접속은 `DATABASE_URL`. 벡터 값과 `DATABASE_URL` 문자열은 출력하지 않는다.
  - 단 접속 실패 traceback 에는 SQLAlchemy/psycopg 메시지가 그대로 찍힌다. 접속 거부면 host · port 가 나온다(로컬 확인: `connection to server at "127.0.0.1", port 1 failed: Connection refused`). 인증 실패면 PostgreSQL 문구에 사용자 이름이 들어간다. 비밀번호는 나오지 않는다.
  - 로그를 남들과 나눌 때는 이 줄을 확인한다.

## 3. 세트 상태

| 상태 | 뜻 | 들어가는 명령 |
|---|---|---|
| `staged` | 적재됨 · 검사 통과 · 서비스가 참조하지 않음 | `load` |
| `active` | 활성 — DB 부분 UNIQUE 로 하나뿐 | `activate`(staged · retired) · `rollback --to X` |
| `retired` | 물러남 · 행 보존 | 다른 세트 `activate` · `rollback` |

- `activate`: 세트의 DB 행으로 대응 검사 ①~④ 와 건수를 다시 본 뒤, 지금 active 를 retired 로, 그 세트를 active 로 바꾼다. 이미 active 면 무변경.
- `rollback`: 대상을 사람이 `--to` 로 지정한다.
  - 이전 세트를 시각 · 순서로 추측하지 않는다.
  - 대상은 retired 세트(한 번 활성됐다 물러난 세트) 또는 `none`(활성 세트 없음)이다. staged 는 `activate` 로 켠다.
  - 대상으로 바꾸기 전에 `activate` 와 같은 검사를 한다. 어긋나면 바꾸지 않는다.
  - 대상이 없거나 잘못되면 되돌릴 수 있는 retired 세트 목록을 출력하고 멈춘다. 후보가 없으면 `--to none` 만 가능하다.
  - 후보가 여럿이어도 고르지 않는다.
- 반복 전환 · 재활성화: 같은 세트를 여러 번 active ↔ retired 로 바꿀 수 있다. 바뀔 때마다 `activated_at` · `retired_at` 을 새로 적는다(active 면 `retired_at` 은 NULL).
- **자동 삭제 없음**: staged · retired 세트와 벡터 행을 지우는 명령은 없다. 보존 기간 · 삭제는 별도 결정 · 승인이다.

## 4. 재현 가능한 계산 규칙

| 값 | 규칙 |
|---|---|
| `set_key`(기본) | `<manifest.artifact>@<NPZ 파일 SHA-256 16진수 앞 8자>`. 예: `glossary_phrase_v5_embedding@d54d9e48`. `--set-key` 로 바꿀 수 있다(1~64자). 같은 NPZ(같은 SHA-256)는 한 세트에만 들어간다 |
| `artifact_sha256` | NPZ 파일 바이트 전체의 SHA-256(manifest 안에는 없다 — 도구가 계산하고 `--expect-sha256` 과 대조) |
| `input_sha256` | `manifest.input.sha256`. 도구가 `--xlsx` 파일 바이트의 SHA-256 과 같은지 확인한다 |
| `text` · `text_sha256` | 행 = NPZ `row_text`, 대안 = `alt_text`. 해시는 그 문자열 UTF-8 바이트의 SHA-256 |
| `source_version` | NPZ `src_version`(문자열)을 정수로. 정수 표기가 아니면 적재하지 않는다 |
| `manifest`(세트 표) | NPZ `manifest` 문자열을 `CAST(… AS jsonb)` 로 저장한다. jsonb 는 키 순서 · 공백 · 중복 키(마지막 값만 남김) · 숫자 표기(`1e3` → `1000`) · `\u` 이스케이프를 정규화한다. **원문 바이트는 DB 에서 재현할 수 없다.** 원문 대조는 NPZ 파일과 `artifact_sha256` 으로 한다 |
| `query_prefix`(세트 표) | `manifest.model.query_prefix` 에서 정한다. 규칙(코드 그대로): `str(값 or "")` 이 `없음` 으로 시작하면 NULL, 아니면 **값을 그대로** 넣는다. 도구는 이 값을 검사하지 않는다(plan 은 통과, load 에서만 DB 가 판단) |
| `source_sha256` | `glossary.term_ko`(= NPZ `src_source_ko`, 원본 그대로 · 정규화 없음)와 `internal_category` 를 객체 `{"internal_category": …, "term_ko": …}` 로 만들어 RFC 8785(JCS) 정규 직렬화한 UTF-8 바이트의 SHA-256(`app.manifest.fingerprint`). 행과 그 행의 대안이 같은 값을 갖는다 |
| 검색용 표현 규칙 `R1-2026-11-04` | N = NFKC → 연속 공백 하나로 → 앞뒤 공백 제거. `row_text` = N(괄호 `()` · `（）` 와 그 안 내용 제거(N(source_ko))). `alt_text` = `row_text` 를 **앞뒤가 공백인 `/`** 로만 나눠 각 조각 N, 빈 조각 제외, 원문 순서대로 `alt_no` 1부터 |

`query_prefix` 경우별 결과(위 규칙 그대로 — 2026-11-30 로컬 확인, PostgreSQL 16.15 · 열 `VARCHAR(32)`):

| `model.query_prefix` | 저장 |
|---|---|
| 키 없음 · `null` | NULL |
| `없음` · `없음(BGE-M3)` 등 `없음` 으로 시작(실제 v5 는 이 경우) | NULL |
| `""`(빈 문자열) | 빈 문자열 `''`(NULL 아님) |
| ` 없음`(앞 공백) · `query: ` 등 그 밖의 문자열 | 그대로(앞뒤 공백 포함) |
| 문자열 아님 — 수 · 참거짓 · 배열 | 문자열로 바뀌어 저장(`0` → `'0'`, `true` → `'true'`, `["a"]` → `'{a}'`) |
| 문자열 아님 — 객체 | DB 드라이버가 거부 → load 종료 1 · 전체 롤백 |
| 32자 넘는 문자열 | DB 가 거부(`value too long`) → load 종료 1 · 전체 롤백 |

예(실제 v5 의 `GL-M01076` 값):

- JCS 직렬화: `{"internal_category":"G01","term_ko":"콜라겐 생성 / 콜라겐 보존"}`
- `source_sha256` = `f6a63498fd9c455df5d872e36904c0f890c3bbc3735d2281c5fcff7e1133d724`
- `row_text` = `콜라겐 생성 / 콜라겐 보존` · `text_sha256` = `eef8f548bd3bc1408341bcfef8746c9a600180502caf37f78cd50df14a786d98`
- 대안 = `콜라겐 생성` · `콜라겐 보존`

## 5. 검사(하나라도 어긋나면 쓰지 않는다)

1. **파일**: NPZ SHA-256 = `--expect-sha256`. 배열 이름 집합이 정확히 12개다. manifest 는 JSON 이고 다음이 맞아야 한다.
   - artifact `glossary_phrase_v<n>_embedding`
   - `input.sha256` = xlsx
   - 모델 이름 · 40자 revision · dim 1024 · L2 · 규칙 판 `R1-2026-11-04` · 건수
   - `allow_pickle=False` 로 읽는다.
2. **배열**:
   - shape · dtype(벡터 float32 · (N, 1024)), NaN/Inf 없음, L2 norm 1 ± 1e-3.
   - `row_id` 중복 없음 · `row_id = src_id` · ID `GL-M` + 숫자.
   - (`alt_id`, `alt_no`) 중복 없음 · 행마다 `alt_no` 1..k · 대안의 행이 있음.
   - `src_version` 정수.
   - 규칙 R1 을 `src_source_ko` 에 다시 적용한 결과 = `row_text` · `alt_text`.
3. **엑셀**: `app.glossary_ingest` 검증 그대로(문구 시트). 적재 대상 ID 집합 = NPZ 행 ID 집합. 행마다 `source_ko` · 분류 · version 이 같아야 한다.
4. **DB**(대응 검사):
   - ① 고아: NPZ 행이 `glossary` 에 없거나 활성 아님(`retired_at`)
   - ② version 불일치
   - ③ 내용 불일치(`term_ko` · `internal_category`)
   - ④ 누락: 활성 `GL-M` 행 중 세트에 없는 것
   - 모두 0 이어야 한다. `activate` · `rollback` 은 세트의 DB 행(`source_version` · `source_sha256`)으로 다시 본다.
5. **적재 뒤**(같은 트랜잭션, 커밋 전): 건수, 행마다 텍스트 · 해시, 벡터(float32 비트 그대로), DB 대응 검사.
