# 용어집 적재 (glossary)

데이터팀 용어집 3종(성분·인증·문구 xlsx)을 RDS `glossary` 테이블에 넣는 방법입니다.
스키마는 Alembic `0005`, 적재는 `python -m app.glossary_ingest`가 합니다.

## 현재 적재 상태 — 2026-11-30 확인

- **텍스트 용어집**: 2026-11-10 dev 전체 교체(RUN `dict-full-20261109-01`)로 `glossary` 21,144행을 적재했고, 11-30 사용자 실행 읽기 조회에서도 같은 건수를 확인했다. 11-24 운영 계정 이전에서는 dev 기준 자료를 복사·지문 대조했으나, 운영은 11-30에 재조회하지 않았다. [사전 전체 교체·조회 기록](dictionary-ingestion.md#현재-적재-상태--2026-11-30-확인)을 함께 본다.
- **최초 적재와 최신 적재를 구분**: 아래 3절의 20,653행·`0004 → 0005`·옛 배포 파일은 최초 적재 이력이다. 현재 DB의 기대값이나 재실행 지침이 아니다. 최신 전체 교체는 `app.dictionary_full_reload`와 [사전 안내 8절](dictionary-ingestion.md#8-현지부적합-v9-형식--최종-사전-전체-교체-2026-11-09-마이그레이션-0014)을 따른다.
- **AI 공급**: develop의 번역 경로는 DB 용어집을 선별해 `HandoffTranslator`에 공급한다. 따라서 아래 최초 설치 기록의 “API·워커가 용어집을 쓰지 않는다”는 당시 설명을 현재 운영 판단에 쓰지 않는다. 텍스트 공급과 임베딩 검색 연결은 서로 다르다.

### 문구 임베딩 — 로컬 구현, 미커밋·미배포

2026-11-30 BE 구현·시험 기록 기준이다. 이 절은 별도 작업 폴더 `feature/glossary-embedding-load`의 상태를 설명하며, 아래 도구가 develop이나 서버에 이미 있다는 뜻이 아니다.

- `0019` 후보와 `app/glossary_embedding_load.py` 후보를 로컬 구현했다. 세트·벡터 두 표, 활성 세트 최대 하나, `plan / load / activate / rollback`을 검증했다. 번호·표 정의·확장 의존은 최종 반영 전에 확인한다.
- 실제 문구 v5 NPZ의 원문 552행·대안 832건을 대조했다. 파일·배열·manifest·문구 규칙·엑셀 대응·DB 대응을 검사하며, 텍스트 용어집 21,144행을 벡터로 전부 적재하는 작업이 아니다. [PR #52](https://github.com/ai-pixlate/server/pull/52)의 문구 65행·Qdrant 평가 기록은 과거 실험이다.
- `rollback --to <retired 세트|none>`을 명시한다. 시각으로 이전 세트를 추정하지 않으며, `none`은 비활성화이지 세트 삭제가 아니다. `0019 downgrade`는 두 표를 잠근 뒤 세트가 하나라도 있으면 멈춘다. 적재한 DB를 `0019` 아래로 내리는 복구안은 준비되지 않았다.
- 로컬 전체 회귀: 3,863 통과·44 건너뜀·기준 트리에서도 재현된 실패 2건. 잠금·문구 보완 뒤 영향 시험은 148 통과·3 건너뜀, 나머지 downgrade 관련 32 통과다. 전체 회귀를 다시 실행한 결과나 원격 CI 통과로 합치지 않는다.
- 시험 기준은 PostgreSQL 16.15 + pgvector 0.8.7(`postgresql-16-pgvector 0.8.7-1.pgdg13+1`). CI 설치 단계는 로컬 변경이며 원격 CI는 미실행이다. dev 조회에서 확인한 설치 가능 판 0.8.2와 같지 않고, 0.8.2 대상 검증은 남아 있다.
- dev에는 vector 확장이 설치되지 않았고 현재 앱 계정은 확장 생성 권한이 없다. 후보 마이그레이션은 확장을 자동 설치하지 않고, 없으면 중단한다. 권한 있는 계정의 확장 준비·적재·복구 검증과 검색·번역 공급 연결은 완료로 표시하지 않는다.

## 1. 무엇이 바뀌나

| 구분 | 내용 |
| --- | --- |
| 마이그레이션 `0005` | `term_ko`·`term_target` VARCHAR(200) → TEXT. 원본 열 13개 추가(모두 NULL 허용). `UNIQUE(external_id)` · `UNIQUE(target_lang, internal_category, term_ko)` · `CHECK(enforcement IN ('enforced','reference'))` |
| 로더 | `app/glossary_ingest.py` — `validate`(파일만) · `plan`(DB 조회·비교만, 읽기 전용 트랜잭션·명시적 쓰기 차단 잠금 없음) · `load`(잠금 후 비교를 다시 하고 적재) |
| 의존성 | `openpyxl` (xlsx 읽기) |
| API·앱 코드 | 이번 적재 로더 외에 API·워커의 glossary 조회 로직 변경은 없다. 마이그레이션 DDL 잠금과 운영에서의 실제 사용 여부(수동 조회·다른 서비스)는 적용 전에 확인한다 |

### 저장 열 (데이터팀 9/28 확정)

| 원본 열 | DB 열 | 타입 |
| --- | --- | --- |
| id | `external_id` | VARCHAR(32) |
| source_ko · target_text | `term_ko` · `term_target` | TEXT |
| target_lang · internal_category · enforcement · example_sentence | 같은 이름 | 기존 |
| 구역 | `zone` | VARCHAR(10) |
| term_kind | `term_kind` | VARCHAR(20) |
| frequency · corpus_size | 같은 이름 | INTEGER |
| corpus_version | 같은 이름 | VARCHAR(20) |
| verified_at | 같은 이름 | DATE |
| source · note | 같은 이름 | TEXT |
| version | 같은 이름 | INTEGER |
| 적재여부 (문구) | `load_flag` | VARCHAR(4) |
| 라벨 · 대표여부 (문구, 두 열이 있을 때만) | `label` · `representative` | VARCHAR(100) · VARCHAR(10), NULL 허용 |

문구 파일의 저장 열은 17열이다(데이터 담당·PM 전달 2026-10-30, 라벨·대표여부는 검토용). 입력 헤더는 아래처럼 판정한다.

| 문구 파일 헤더 | 처리 |
| --- | --- |
| 라벨·대표여부 모두 없음 | 두 값을 NULL 로 저장. 다른 값으로 추정해 채우지 않음 |
| 라벨·대표여부 모두 있음 | 기존 검증(라벨 필수, 대표여부 = 대표/대안) 뒤 파일 값 저장 |
| 한 열만 있음 | 필수 열 없음 오류 |

G별 파일로 우회 적재하지 않는다. 로더는 G별 파일을 구분하지 못하므로 이 규칙은 절차로 지킨다.

### 적재 규칙

- 대상: 인증·성분 `구역=A`, 문구 `구역=A` 그리고 `적재여부=Y`. 그 외는 적재하지 않고 사유별 건수만 보고한다.
- 구역은 파일별 안내 시트에 적힌 값만 허용한다 — 인증 `A·B·C`, 성분 `A·C`, 문구 `A·C·보류·이관`.
  그 밖의 값(`A `처럼 공백이 붙은 값, 오타, 빈칸)은 제외가 아니라 **오류**다.
- 원본 ID 형식(`GL-C`/`GL-I`/`GL-M` + 숫자)과 중복은 **제외 행까지 모든 데이터 행**에서, 세 파일을 가로질러 검사한다.
  번역어·버전 등 나머지 값 검사는 적재 대상 행에만 한다(제외 행은 대응 미정으로 비어 있을 수 있다).
- 값은 원본 그대로. 바꾸는 것은 `강제→enforced`·`참고→reference`, `Sunscreens & Tanning→Sunscreens & Tanning Products` 둘뿐.
- `target_text`의 `; `(대안)·`/`(표현 일부)는 나누지 않는다. 빈 숫자 칸은 0이 아니라 NULL.
- 오류가 한 건이라도 있으면 아무것도 쓰지 않는다. 오류에는 파일·엑셀 행 번호·원본 ID·열이 나온다.
- 재적재: 같은 원본 ID는 내부 PK(`glossary.id`, `compliance_flags.glossary_id`가 참조)를 유지한다.
  모든 열이 같으면 변경 없음, version이 올라갔으면 갱신. 아래는 **오류로 중단**한다.
  - version이 낮아짐 · 같은 version인데 내용이 다름
  - 같은 원본 ID인데 자연키(언어·카테고리·한국어)가 바뀜 — 번호 재사용 의심
  - 같은 자연키에 다른 원본 ID · 원본 ID 없는 기존 행과 자연키가 겹침
  - 이미 적재된 원본 ID가 새 파일에서 적재 제외(C·보류 등)로 바뀜
- 새 파일에 없는 기존 행은 지우지 않고 "이번 파일에 없는 기존 행(유지)"로 센다.
- **제한 — 같은 원본 ID의 한국어·언어·카테고리 정정**: 번호 재사용을 막기 위해 정상적인 오타 수정도 로더가 막는다.
  이런 정정은 로더로 반영되지 않으며, 별도로 검토·승인된 수동 정정 절차가 필요하다.
- **제한 — 문구 라벨·대표여부의 NULL↔값 전환(B1 제한, 2026-11-06 승인)**: 문구에서 version이 올라 갱신할 때 두 열 중 하나라도
  값→NULL(삭제) 또는 NULL→값(채우기) 전환이 필요하면 자동 변환하지 않고 오류로 중단한다. 값→다른 값은 기존 version 규칙대로 갱신한다.
  이것은 이번 구현의 제한이지 데이터·PM 계약에 원래 있던 규칙이 아니다. 판정은 입력 값과 현재 저장 값만 보며 입력 형식 이력은 저장하지 않는다.
  전환이 필요한 행의 처리는 별도 결정이 필요하다. 인증·성분에는 적용하지 않는다.
- **추가 적재와 교체의 구분**: 로더는 새 행을 추가하고 파일에 없는 기존 행을 그대로 둔다. 이것은 기존 문구를 빼는 교체가 아니며,
  `plan`·`load` 통과는 두 행 집합의 공존이나 번역 공급을 검증했다는 뜻이 아니다. 기존 문구 제외·참조 보존·복구는 별도 설계 대상이다.
- **제한 — `term_ko` 길이**: 로더는 길이를 제한하지 않는다. 자연키 UNIQUE 인덱스(`target_lang, internal_category, term_ko`)에
  항목 크기 한도가 있다. 테스트한 PostgreSQL 16 환경에서 B-tree 인덱스 항목 크기 한도는 2,704바이트로 관찰됐다
  (압축되지 않는 한국어 `term_ko` 2,400바이트 통과 · 2,700바이트 거부, 반복 문자열 15,000바이트 통과).
  이것은 `term_ko` 단독의 고정 입력 한도가 아니며, 압축과 복합 키 구성에 따라 적재 가능 여부가 달라진다.
  초과하면 `load`의 INSERT에서 DB 오류로 **전체 롤백**되고, `plan`으로는 미리 알 수 없다. 이번 전달본 `term_ko` 최대는 754바이트다.

## 2. 로컬에서 실행·테스트 (Windows PowerShell)

```powershell
python -m app.glossary_ingest validate `
  --certification "C:\경로\glossary_certification.xlsx" `
  --ingredient    "C:\경로\glossary_ingredient.xlsx" `
  --phrase        "C:\경로\glossary_phrase.xlsx"
```

DB 테스트는 `GLOSSARY_TEST_DATABASE_URL`이 있을 때만 실행하며, 테스트마다 전용 DB를 만들고 지운다. `DATABASE_URL`만 설정된 경우에는 실행하지 않는다.
로더가 운영 주소인지 자동으로 판별하지는 않으므로, 테스트용 접속 주소에 운영 DB 환경을 지정하지 않는다. 두 환경변수가 없으면 해당 테스트는 건너뛴다.

| 환경변수 | 쓰는 테스트 |
| --- | --- |
| `GLOSSARY_TEST_DATABASE_URL` | `tests/test_glossary_db.py` — CREATE DATABASE 권한이 있는 접속(예: 로컬 postgres:16의 `postgres` DB). 테스트마다 새 DB를 만들고 지운다 |
| `GLOSSARY_XLSX_DIR` | 실제 전달본 검증 — `glossary_certification*.xlsx` 등 3개가 있는 폴더 |
| `GLOSSARY_V3_PHRASE_XLSX` | 문구 v3 555행 파일 검증 — 파일 경로. 해시·건수·헤더 처리와 격리 DB 추가 적재 호환성을 본다 |

```powershell
$env:GLOSSARY_TEST_DATABASE_URL = "postgresql+psycopg://<user>:<pw>@localhost:5432/postgres"
$env:GLOSSARY_XLSX_DIR = "C:\Users\<사용자>\Downloads"
python -m pytest tests/test_glossary_ingest.py tests/test_glossary_db.py -q
```

## 3. 최초 EC2 → RDS 적용 이력 (현재 DB에 재실행 금지)

이 절은 최초 20,653행 적재 당시의 명령·기대값을 보존한다. 현재 DB와 배포 파일에는 그대로 실행하지 않는다. 현재 적재 상태와 전체 교체 경로는 문서 첫 절을 따른다.

아래 자리표시자는 실행 전에 실제 값으로 바꾼다.

| 자리표시자 | 값 |
| --- | --- |
| `<SHA>` | 이 변경이 develop에 머지된 **승인된 커밋**(짧은 해시) |
| `<버킷>` | S3 버킷 이름 (`/etc/pixlate/pixlate.env`의 `S3_BUCKET`) |

이 최초 절차는 **DB 마이그레이션과 적재만** 다뤘다. 당시 API·워커의 미사용 설명과 옛 `start-pixlate.sh`의 Redis 재생성 주의사항은 당시 환경에 한정한다. 현재 번역 경로는 용어집을 공급하므로, 교체 영향과 유입 차단은 대상 코드·배포 구성으로 확인한다.

### A. 사전 확인 — 쓰기 없음

```bash
cd ~/pixlate-api
git status --short                 # 출력이 없어야 한다(수정 파일이 있으면 멈추고 확인)
git branch --show-current          # develop
git log --oneline -1               # 지금 서버 코드
sudo docker run --rm pixlate-api ls migrations/versions   # 지금 이미지에 든 마이그레이션(0004까지일 것)
```

현재 DB revision (접속 정보는 출력되지 않는다):

```bash
sudo docker run --rm --network pixlate-net --env-file /etc/pixlate/pixlate.env pixlate-api python -c "from sqlalchemy import text; from app.db import engine; c=engine.connect(); print(c.execute(text('SELECT version_num FROM alembic_version')).all())"
```

서비스 이미지(`pixlate-api`)는 DB보다 오래된 코드일 수 있다. 그 이미지로 `alembic current`를 실행하면 DB의 revision 파일이 이미지에 없어 `Can't locate revision`으로 실패한다(2026-09-30 실제 발생: 0005 이전 코드의 서비스 이미지, DB 0005). 그래서 버전표(`alembic_version`)를 직접 읽는다.

glossary 현재 상태:

```bash
sudo docker run --rm -i --network pixlate-net --env-file /etc/pixlate/pixlate.env pixlate-api python - <<'PY'
from sqlalchemy import text
from app.db import engine
Q = {
    "열(이름·타입·길이·NULL·기본값)": "SELECT column_name, data_type, character_maximum_length, is_nullable, column_default, is_identity FROM information_schema.columns WHERE table_name='glossary' ORDER BY ordinal_position",
    "제약": "SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint WHERE conrelid='glossary'::regclass",
    "행 수": "SELECT count(*) FROM glossary",
    "자연키 중복 조합": "SELECT count(*) FROM (SELECT 1 FROM glossary GROUP BY target_lang, internal_category, term_ko HAVING count(*)>1) d",
    "enforcement 분포": "SELECT enforcement, count(*) FROM glossary GROUP BY 1",
    "카테고리 분포": "SELECT internal_category, count(*) FROM glossary GROUP BY 1",
}
with engine.connect() as c:
    for name, sql in Q.items():
        print(f"== {name}")
        for r in c.execute(text(sql)):
            print("  ", tuple(r))
PY
```

판단 — 아래 중 하나라도 해당하면 **적용하지 않고 결과를 공유한다.**
- DB의 현재 revision(버전표)이 `[('0004',)]` 한 행이 아니다.
  - 더 낮은 revision(예: `0003`)이면 `upgrade 0005`가 이번 용어집 변경 외의 **이전 마이그레이션까지 함께 적용**한다.
  - 여러 행, 빈 결과, 모르는 revision도 같다. 이미지의 `alembic heads`(B)와 DB의 버전표는 서로 다른 확인이다.
- glossary 열이 0004 기준(`id`·`term_ko` VARCHAR(200)·`term_target` VARCHAR(200)·`target_lang`·`internal_category`·`enforcement`·`example_sentence` 7개)과 다르다.
- 행 수가 0이 아니다. 원본 ID가 없는 예전 행이라, 새 데이터와 자연키가 겹치면 로더가 멈춘다(연결 방법을 따로 정한다).
- 자연키 중복이 있거나 enforcement가 `enforced`/`reference` 외 값이다(`0005`가 멈춘다).

### A-2. 백업 확인 — 쓰기 전에

1. AWS 콘솔 → RDS → `pixlate-db` → **유지 관리 및 백업** 탭 — 자동 백업 "활성", 보존 기간, **최근 복원 가능 시간**이 방금 전인지 확인.
2. 같은 화면 **작업 → 스냅샷 생성** — 이름 `pixlate-db-before-0005-<날짜>`. 상태가 "사용 가능"이 될 때까지 기다린다.
   (EC2 역할에는 RDS 권한이 없어 콘솔에서 한다.)

### B. 배포 이미지 준비 — 승인된 커밋 고정

develop에 머지된 뒤에 한다. 다른 브랜치를 섞지 않는다.

```bash
cd ~/pixlate-api
git status --short                 # 비어 있어야 한다
git branch --show-current          # develop
git fetch origin
git log --oneline -5 origin/develop   # <SHA> 가 있는지 확인
git merge --ff-only <SHA>
git rev-parse --short HEAD         # <SHA> 와 같아야 한다
docker build -t pixlate-api:glossary-<SHA> .
```

이미지에 새 코드가 들어갔는지:

```bash
sudo docker run --rm pixlate-api:glossary-<SHA> ls migrations/versions        # 0005_glossary_ingestion.py
sudo docker run --rm pixlate-api:glossary-<SHA> alembic heads                  # 0005 (head) 한 줄
sudo docker run --rm pixlate-api:glossary-<SHA> python -m app.glossary_ingest --help
```

`alembic heads`가 두 줄 이상이거나 0005가 아니면 멈춘다.

### C. 적용할 SQL 검토 — DB 접속 없음

A에서 DB 버전표가 `0004`로 확인된 경우에만, `0004`부터 `0005`까지만:

```bash
sudo docker run --rm pixlate-api:glossary-<SHA> alembic upgrade 0004:0005 --sql > ~/glossary_0005.sql
less ~/glossary_0005.sql           # 나올 때는 영문 입력으로 q
```

- 이 SQL은 **증분 변경분**이다. 빈 DB 전체 생성 SQL(`alembic upgrade head --sql`, 0001~0005)과 다르며 RDS에 쓰지 않는다.
- 기존 데이터 점검(`DO $$ … $$` — 자연키 중복·enforcement 값)은 이 SQL 안에 들어 있어 실행 시점에 다시 검사한다.
  xlsx 내용 검증은 SQL에 없고 E의 `validate`·`plan`이 한다.

### D. 마이그레이션 실행

A의 판단 조건을 모두 통과하고(DB가 `0004`), C의 SQL을 검토한 뒤에만 실행한다.

```bash
sudo docker run --rm --network pixlate-net --env-file /etc/pixlate/pixlate.env pixlate-api:glossary-<SHA> alembic upgrade 0005
sudo docker run --rm --network pixlate-net --env-file /etc/pixlate/pixlate.env pixlate-api:glossary-<SHA> alembic current   # 단일 0005
```

`head`가 아니라 `0005`를 지정한다. 이미지에 0005 이후 마이그레이션이 더 있어도 이번 변경까지만 적용된다.
(반대로 DB가 0004보다 낮으면 그 사이 마이그레이션도 적용되므로 A에서 멈춰야 한다.)
`0005 중단 - …`이 나오면 아무것도 바뀌지 않은 상태(트랜잭션 취소)다. 메시지를 공유한다.
잠금을 5초 넘게 기다리면 `lock timeout`으로 실패한다 — 잠시 뒤 다시 실행한다.

### E. 파일 전달·검증·적재

**E-1. 파일 전달** — S3 경유(EC2 역할로 받는다). 먼저 로컬 PC에서 해시를 적어 둔다.

```powershell
# 로컬 Windows PowerShell
Get-FileHash "C:\경로\glossary_*.xlsx" -Algorithm SHA256
```

AWS 콘솔 → S3 → `<버킷>` → 폴더 `seed/glossary/2026-09-28/` → 3개 파일을 아래 이름으로 업로드
(`glossary_certification.xlsx` · `glossary_ingredient.xlsx` · `glossary_phrase.xlsx`, 퍼블릭 설정 없음).

```bash
mkdir -p ~/glossary-input && chmod 700 ~/glossary-input
aws s3 cp s3://<버킷>/seed/glossary/2026-09-28/ ~/glossary-input/ --recursive
ls -l ~/glossary-input && sha256sum ~/glossary-input/*.xlsx   # 로컬 해시와 같아야 한다
```

**E-2. 파일만 검증** (DB 접속 없음, 입력 폴더는 읽기 전용 마운트):

```bash
IMG=pixlate-api:glossary-<SHA>
FILES="--certification /input/glossary_certification.xlsx --ingredient /input/glossary_ingredient.xlsx --phrase /input/glossary_phrase.xlsx"
sudo docker run --rm -v ~/glossary-input:/input:ro $IMG python -m app.glossary_ingest validate $FILES
```

이번 전달본 기대값: 인증 22 · 성분 20566 · 문구 65(제외 27) · 합계 20653 · 200자 초과 41 · `결과: 파일 검증 통과`.

**E-3. DB와 비교만** (읽기 전용 트랜잭션, 명시적 쓰기 차단 잠금 없음 — 다른 쓰기 트랜잭션을 기다리지 않는다):

```bash
sudo docker run --rm --network pixlate-net --env-file /etc/pixlate/pixlate.env -v ~/glossary-input:/input:ro $IMG python -m app.glossary_ingest plan $FILES
```

빈 테이블이면 `삽입 20653 · 갱신 0 · 변경 없음 0`. 오류가 있으면 적재하지 않고 공유한다.
plan 이후 DB가 바뀔 수 있으므로 load는 잠금을 잡은 뒤 비교를 처음부터 다시 한다.
`term_ko` 인덱스 크기 한도 초과(1절 제한)는 plan에서 보이지 않는다.

**E-4. 적재**:

```bash
sudo docker run --rm --network pixlate-net --env-file /etc/pixlate/pixlate.env -v ~/glossary-input:/input:ro $IMG python -m app.glossary_ingest load $FILES
```

`결과: 적재 완료 — 삽입 20653 …`. 한 트랜잭션이라 중간에 실패하면 아무것도 들어가지 않는다.
적재 중에는 `LOCK TABLE glossary IN SHARE ROW EXCLUSIVE MODE`로 다른 쓰기만 막는다(읽기는 된다).
출력의 `이번 파일 원본 ID 중 DB에 있는 행 20653/20653 · PK 지문 <md5>`를 **기록해 둔다**(F에서 비교).

### F. 적용 후 확인

새 터미널이면 `IMG=pixlate-api:glossary-<SHA>`와 `FILES=…`(E-2)를 다시 정의한다.

**F-1. 이번 파일 기준 검증 — 합격 판정은 이것으로 한다.** 이번 파일의 원본 ID 집합만 비교하므로 다른 전달본 행이 섞이지 않는다.

```bash
sudo docker run --rm --network pixlate-net --env-file /etc/pixlate/pixlate.env $IMG alembic current   # 단일 0005 (`(head)` 표시 여부는 판정에 쓰지 않는다)
sudo docker run --rm --network pixlate-net --env-file /etc/pixlate/pixlate.env -v ~/glossary-input:/input:ro $IMG python -m app.glossary_ingest plan $FILES
```

- `삽입 0 · 갱신 0 · 변경 없음 20653` — 파일의 모든 적재 행이 DB에 한 칸씩 같은 값으로 있다(200자 초과 41행의 내용 보존 포함).
- `이번 파일 원본 ID 중 DB에 있는 행 20653/20653 · PK 지문 <md5>` — E-4에서 기록한 지문과 같으면 이번 파일 행들의 내부 PK가 그대로다.
- 제외 행(C·보류·이관·적재여부=N)은 적재 대상 목록에 없으므로 위 비교에 들어가지 않는다. 들어가 있지 않은지는 F-2에서 본다.

**F-2. 스키마와 전체 통계 — 참고용.** 전체 glossary를 대상으로 하므로 다른 전달본이 있으면 이번 기대값과 다를 수 있다.

```bash

sudo docker run --rm -i --network pixlate-net --env-file /etc/pixlate/pixlate.env $IMG python - <<'PY'
from sqlalchemy import text
from app.db import engine
Q = {
    "제약": "SELECT conname FROM pg_constraint WHERE conrelid='glossary'::regclass ORDER BY 1",
    "term_ko/term_target 타입": "SELECT column_name, data_type FROM information_schema.columns WHERE table_name='glossary' AND column_name IN ('term_ko','term_target')",
    "원본 ID 대역별 건수(전체 통계)": "SELECT left(external_id,4), count(*) FROM glossary WHERE external_id LIKE 'GL-%' GROUP BY 1 ORDER BY 1",
    "200자 초과(길이)": "SELECT external_id, length(term_ko), length(term_target) FROM glossary WHERE length(term_ko)>200 OR length(term_target)>200 ORDER BY 1",
    "카테고리(전체 통계)": "SELECT internal_category, count(*) FROM glossary WHERE external_id LIKE 'GL-%' GROUP BY 1",
    "이번 전달본 제외 ID가 들어갔는지(0이어야 함)": "SELECT count(*) FROM glossary WHERE external_id IN ('GL-M004','GL-M050')",
    "구분자 보존": "SELECT external_id, term_target FROM glossary WHERE external_id IN ('GL-M038','GL-M039','GL-M043','GL-M056') ORDER BY 1",
}
with engine.connect() as c:
    for name, sql in Q.items():
        print(f"== {name}")
        for r in c.execute(text(sql)):
            print("  ", tuple(r))
PY
```

참고 기대값(빈 테이블에 처음 적재한 경우에만): 대역별 `GL-C 22 · GL-I 20566 · GL-M 65`, 200자 초과 41행,
카테고리 `common 20645 · Sunscreens & Tanning Products 8`. 다르면 F-1 결과를 기준으로 판단한다.

### G. 서비스 영향과 복구

**영향**
- 마이그레이션은 glossary에 배타 잠금을 잡는다. `ALTER COLUMN … TYPE TEXT`(VARCHAR→TEXT, 테이블 재작성 없음)와 열 추가(NULL 허용·기본값 없음)는 메타데이터 변경이고,
  UNIQUE 인덱스 생성은 표 전체를 읽는다. 운영 RDS에서의 소요 시간은 실측하지 않았다. 잠금 대기는 `lock_timeout 5s`로 끊긴다.
- 이 저장소에는 glossary를 읽는 코드가 없고 이번에 바꾼 소비 코드도 없어 API·워커 재시작은 필요 없다.
  다만 운영에서 glossary를 쓰는 다른 곳(수동 조회·다른 서비스)이 있는지는 적용 전에 확인한다.
- `plan`은 명시적 쓰기 차단 잠금을 잡지 않는다(일반 조회가 쓰는 읽기 잠금만). `load`는 적재하는 동안 다른 쓰기를 막는다(읽기는 된다).

**문제가 생겼을 때 — 먼저 검토할 것**
1. **전진 수정**: 잘못된 부분을 새 마이그레이션이나 새 전달본(version을 올린 재적재)으로 고친다. 기존 행과 PK가 유지된다.
2. **검증된 복구 절차**: A-2의 RDS 스냅샷을 **새 인스턴스로 복원**해 확인한 뒤 전환을 결정한다(기존 인스턴스를 덮어쓰지 않음). 스냅샷 이후의 다른 쓰기는 포함되지 않는다.

**downgrade의 한계**
- `alembic downgrade 0004`는 200자를 넘는 값이 있으면 **스스로 멈춘다**. 긴 원본을 자르지 않기 위한 차단이며, 이번 데이터를 적재한 뒤에는 41행 때문에 차단된다.
  이 차단을 풀려고 행을 지우는 것은 기본 복구 절차가 아니다(영구 삭제이고, `compliance_flags.glossary_id`가 PK를 참조할 수 있으며 재적재하면 PK가 바뀐다).
- downgrade가 진행되면 추가한 13개 열과 그 값이 사라진다.

## 3-1. 인증·성분 교체 (`python -m app.glossary_replace`)

일반 적재로는 들어가지 않는 최종본을 교체한다. **문구는 대상이 아니다.** 실제 실행은 대상 DB 별로 승인받는다.

| 대상 | 처리 |
| --- | --- |
| 같은 ID 변경 | 같은 PK 갱신. version 은 파일 값 그대로 |
| 빠진 행 | 지우지 않고 `retired_at` 표시, 공급 제외 |
| 신규 행 | 삽입 |

**보존 수준:** 교체 직전 전체 열과 이번 변경 내역을 보존한다. 모든 과거 번역의 공급 내용을 재현하지는 않는다(공급 내용은 시도에 저장되지 않는다).

**순서:**
1. 마이그레이션과 공급 필터가 든 코드를 먼저 배포한다. 필터 없는 프로세스가 남아 있으면 시작하지 않는다.
2. 유입 차단·유휴 확인·스냅샷은 교체 설계 문서의 실행 조건을 따른다.
3. `plan --run-id <실행 ID> --code-sha <SHA> --certification <파일> --ingredient <파일>`: 명세를 저장소 `seed/glossary-replace/<실행 ID>/spec.json` 에 저장하고 되읽어 대조한다. DB 쓰기 없음. 출력의 명세 SHA-256 을 승인받는다.
4. `apply --run-id <실행 ID> --code-sha <SHA> --spec-sha <해시> --certification <파일> --ingredient <파일>`: 잠금 뒤 재대조, DB 변경과 감사 기록을 한 트랜잭션으로 처리, 커밋 뒤 `result.json` 저장.
5. 확인: `status --run-id <실행 ID> --spec-sha <해시>` 는 `not_applied`·`applied`·`restored`·`unknown` 을 출력한다.

**종료 코드:**
| 코드 | 뜻 | 할 일 |
| --- | --- | --- |
| 0 | 완료(이미 적용 포함) | 없음 |
| 1 | 중단. 이번 실행으로 DB 변경 없음 | 출력 사유 확인 |
| 2 | 환경 오류 | 환경변수 확인 |
| 3 | 완료 불명. 추정하지 않음 | `status` 확인 또는 같은 명령 재실행. 잠금 뒤 감사 기록과 행 값으로 판정하며, `unknown` 이면 사람이 판단 |
| 4 | DB 적용 완료 · 결과 파일 저장 미완료 | 같은 명령 재실행. DB 는 바꾸지 않고 저장만 이어 한다 |

**대상 고정:** 명세는 실행 환경의 `DATABASE_URL`(host·port·DB 이름)과 `S3_BUCKET` 에 묶인다. 접속 위치는 해시로만 남기고 사용자·비밀번호는 넣지 않는다. `apply`·`restore`·`status` 는 값이 다르면 중단한다. `S3_BUCKET` 이 명시되지 않으면 실행하지 않는다. 호스트 표기가 달라도 다른 대상으로 보므로 같은 설정 파일로 실행한다.

**교체 규칙:** 종류별 적재 대상이 0행인 입력, version 감소, `verified_at` 외 차이가 있는 같은 version, 같은 ID 의 원문·대상 언어 변경, 승인되지 않은 분류 변경, 다른 ID 와 자연키 충돌, 빠진 ID 재등장, 원본 ID 없는 행이 있으면 전체 중단한다.

**예외는 코드에 고정한 두 가지뿐이다:** 성분 v3.1(`bd7aae6a…`)의 `verified_at` 만 다른 행, 인증 v5(`1d4c6812…`)의 `GL-C010`·`GL-C013` 이 `common` 으로 바뀌는 경우. 다른 파일은 코드 변경과 승인 없이는 허용되지 않는다. 일반 `load` 의 검사는 그대로다.

**감사 기록:** `audit_log` 에 실행 단위 1행(`glossary_replace_applied`)과 값·version·분류가 바뀐 행, 빠진 행, 신규 행의 행 단위 기록(`glossary_row_replaced`)을 남긴다. `verified_at` 만 바뀐 행은 실행 기록의 건수와 명세로 남긴다.

**복구:** `restore --run-id <실행 ID> --spec-sha <해시>`. 적용 결과와 DB 전체 열이 같고 flag 참조 항목(블록·revision·내용)이 교체 때와 같을 때만 되돌린다. `glossary_id`는 숫자형과 문자열을 같은 PK로 식별하고, 비교는 DB에서 읽은 JSON 값의 정규 직렬화로 한다. 삽입 행은 지우지 않고 `retired_at` 을 표시한다. 조건이 맞지 않으면 쓰지 않고 차이를 출력한다. 복구한 실행은 같은 ID 로 다시 적용하지 않는다. 재교체는 이 CLI 로 하지 않으며 별도 승인 절차가 필요하다.

## 4. 일반 로더의 한계와 별도 작업

| 항목 | 상태 |
| --- | --- |
| 문구 C 16행(쓰지 말 표현) 저장·전달 | 데이터팀 "10월 결정". 같은 테이블에 넣게 되면 조회 쪽이 `zone='A'`로 걸러야 한다 |
| 예문모음 114행 · 말투규칙 | 저장·검색 계약 없음 |
| 적재된 행이 새 파일에서 제외로 바뀔 때 처리(비활성화 등) | 일반 `glossary_ingest`는 멈춘다. 인증·성분 교체 도구의 `retired_at` 처리와 전체 교체 도구는 위 절의 별도 실행 조건을 따름 |
| 원본 ID 없는 예전 행과 연결 | RDS에 예전 행이 있을 때 결정 |
| 같은 원본 ID의 한국어·카테고리 정정(오타 수정) | 로더가 막는다. 수동 정정 절차 필요 |
| 자연키 인덱스 항목 크기 한도(테스트 환경 관찰값 2,704바이트, `term_ko` 단독 한도 아님) | 로더 사전 제한 없음 — 넘으면 load에서 전체 롤백. 사전 제한·해시 인덱스 등 대응은 결정 필요 |
| `external_id` NOT NULL | 예전 행이 없음을 확인한 뒤 별도 마이그레이션 |
| 카테고리 CHECK 추가 | 이번 범위에서 제외. 허용 목록과 적용 여부 별도 확정 |
| 임베딩·pgvector | 일반 로더와 별도. 문서 첫 절의 로컬 구현 상태 참고; 서버 적재·검색 연결 미완료 |
| 규제사전·현지부적합 적재 | 별도 도구로 적재 완료. 최신 기록은 `dictionary-ingestion.md` 참고 |
| 성분 원천 데이터 이용허락(공공데이터) | 사용설명서 §6 "미확인" — PM 확인 |
