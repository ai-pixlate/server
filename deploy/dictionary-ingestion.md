# 규제사전·현지부적합 사전 적재 (expression_dictionary)

데이터팀 규제사전(`regulation_dict*.xlsx` — 전달본마다 파일명이 다르다, 4절)·현지부적합 사전(`locale_unsuitable_dict.xlsx`)을 RDS `expression_dictionary`·
`expression_dictionary_evidence`에 넣는 방법입니다. 스키마는 Alembic `0006`, 적재는 `python -m app.dictionary_ingest`가 합니다.

## 현재 적재 상태 — 2026-11-30 확인

**dev 사전은 9월 적재본에 머물러 있지 않다.** 2026-11-10 전체 교체와 11-30 읽기 조회를 기준으로 다음 상태를 확인했다. 아래 4절의 9월 기록과 6절의 최초 설치 명령은 당시 이력이며, 현재 DB에 다시 실행하는 절차가 아니다. v9 형식·전체 교체 도구는 8절을 따른다.

| 근거 시점 | 환경·결과 |
| --- | --- |
| 2026-11-10 전체 교체 | dev, RUN `dict-full-20261109-01`. 규제 26 · 현지 8 · 채널 4 = 사전 38행, 근거 30행, 용어집 21,144행, 카테고리 노드 200 · 매핑 148행 |
| 2026-11-24 계정 이전 | 운영에 dev 기준 자료 5표(`expression_dictionary`, `expression_dictionary_evidence`, `glossary`, `category_master`, `category_mapping`)를 복사하고 지문 대조. 당시 건수는 위와 같음 |
| 2026-11-30 읽기 조회 | dev 사전 26/8/4 · 근거 30 · 용어집 21,144행, RG-025 검출 표현 11개로 11-10 적재 상태와 일치. 운영은 이날 재조회하지 않았으므로 11-24 이후 상태까지 보장하지 않음 |

근거는 BE 운영 기록의 11-10 전체 교체 RUN, 11-24 계정 이전 X5-4d, 11-30 사용자 실행 읽기 조회다. 이번 문서 갱신은 새 적재나 서버 변경이 아니다. 전체 교체 도구의 고정 파일 해시·기대 건수는 `app/dictionary_full_reload.py`도 함께 대조한다.

- dev에 적재된 규제 파일: `규제사전_v12_시드_2026-10-30_최종.xlsx`, SHA-256 `472ee17586ba88007eb5be68c506aa1ed8d4bee94c407f6755c303da034c4cee`.
- `confirmed_date`는 파일 본문의 `verified_at`(근거 확인일)이며 **적재일이 아니다**. 11월 적재본에도 9월 날짜가 있다. 서비스 묶음의 버전은 `app/dictionary_bundle.py`의 DB 내용 해시(`db-sha256:…`)다. `pipeline/data/dict/synthetic/`의 9월 자료는 시험용이며 dev 적재 원본이 아니다.
- **v12 적재와 모노그래프 열쇠 연결은 별개다.** `monograph_key`는 전달 파일에 있으나 develop의 적재·DB·묶음·AI 공급에는 반영되지 않았다. [PR #103](https://github.com/ai-pixlate/server/pull/103)은 미병합이며, 당시 마이그레이션 번호 `0009`는 최신 계보에 맞춰 다시 정해야 한다. v12에 OTC 종류가 여러 개 있으므로 열쇠 기반 판정이 구현된 것으로 해석하지 않는다.
- **11-27 수정본은 미적용**: `규제사전_v12_2026-11-27.xlsx`, SHA-256 `d68110b1d0e12b76304521005296c5cbe8d90e7e923b85a27229aea6f4ee1ba3`. RG-025의 한국어 검출 표현 6개 추가와 version 3→4가 데이터 변경이며, 다른 25행·근거·대체 표현은 같다. 로컬에서 갱신 1·변경 없음 25, 재비교와 옛 파일 복구를 확인했지만 dev·운영에는 적용하지 않았다. 규제사전 수정과 문구 임베딩 적재는 서로 다른 작업이다.
- RG-021·022의 대체 표현 미해결 경고는 남아 있다. 적재 완료를 번역 표현의 사용 준비 완료로 표시하지 않는다.

## 1. 무엇이 바뀌나

| 구분 | 내용 |
| --- | --- |
| 마이그레이션 `0006` | `expression_dictionary`: `UNIQUE(external_id)` · `UNIQUE(dict_type, target_country, regulatory_class, source_expression)` · `CHECK dict_type IN ('regulatory','local','channel')` · dict_type별 `verdict_status` CHECK · `exclusion_context`·`keep_context` TEXT · `source_verdict_status` VARCHAR(20)(판정 원값) 추가 |
| | `expression_dictionary_evidence`: `external_id` VARCHAR(32)(원본 근거 ID) · `UNIQUE(dictionary_id, external_id)` · 부분 UNIQUE 인덱스 `uq_expr_evidence_primary`(사전 항목당 대표 근거 최대 1건) |
| 마이그레이션 `0020` | OTC 종류 마스터 `master_otc_monograph` · `expression_dictionary.monograph_key` — 9절 |
| 로더 | `app/dictionary_ingest.py` — `validate`(파일만) · `plan`(DB 조회·비교만, 읽기 전용 트랜잭션·명시적 쓰기 차단 잠금 없음) · `load`(잠금 후 비교를 다시 하고 사전·근거를 한 트랜잭션으로 적재) |
| API·앱 코드 | 이번 적재 로더 외에 API·워커의 사전 조회 로직 변경은 없다. 마이그레이션 DDL 잠금과 운영에서의 실제 사용 여부는 적용 전에 확인한다 |

제약의 근거: 계약 정본 v1.3 §1-1·§4-1, `CHECK_enum_허용값_v3.4.1`, `ERD_수정문_v3.4.2` E4·M6·M7(0001이 제약 없는 SQL_Preview로 만들어져 빠져 있던 것).
dict_type별 판정 허용값: `regulatory → regulated·conditional·allowed` / `local → irrelevant·needs_fix·cultural` / `channel → policy`.
`regulatory_class`에는 CHECK를 두지 않는다(국가별 확장, 9/8 합의).

## 2. 저장 매핑

로더가 읽는 탭은 규제사전 파일의 「규제사전」·「근거」, 현지부적합 파일의 「01_현지부적합사전」뿐이다(각 파일 `00_읽는법`).

### 규제사전 → `expression_dictionary` (dict_type = regulatory)

| 원본 열 | DB 열 | 비고 |
| --- | --- | --- |
| id | `external_id` | `RG-###` |
| dict_type · target_country · regulatory_class | 같은 이름 | dict_type 은 `regulatory` 만, 분류는 `cosmetic`·`otc`·`common` |
| source_expression | 같은 이름 | |
| variant_expressions.ko / .en | `variant_ko` / `forbidden_en` | `; `로 나눈 JSON 배열 |
| alternative_expression | 같은 이름 | 문자열 그대로(여러 값의 `; ` 포함). 번역에 사용할 **대체 문구 또는 값 치환용 템플릿**이다 — `SPF [value]`처럼 자리표시자가 있으면 완성된 번역문이 아니며 조건 확인과 값 치환이 필요하다. 적재 성공이 번역 사용 가능을 뜻하지 않는다 |
| verdict_status | `verdict_status` + `source_verdict_status` | 서비스 판정은 `verdict_status`: `rewritable` → `regulated` 로 바꿔 저장(9/21 PM 결정기록). 시트 원값은 `source_verdict_status`에 그대로(예: RG-008 `rewritable`). 원값은 **마지막으로 적재한 값**이며 변경 이력이 아니고, 원본에서 이미 합쳐진 분류는 복원하지 못한다 |
| reason | 같은 이름 | |
| **verified_at (본문)** | **`confirmed_date`** | 필수 |
| evidence_id · evidence_source_type · evidence_article · evidence_url | (근거 테이블) | 「근거」 탭 대표 근거 행과 같은지 검사 |
| **monograph_key** | **`monograph_key`** | OTC 종류 열쇠(0020 부터 필수 열). common 은 비움, cosmetic·otc 는 필수, 값은 국가 선택지(US 4개) 안 — 9절 |
| internal_category · confidence · source · version | 저장 안 함 | 검사는 한다 — 아래 3절 |

### 「근거」 탭 → `expression_dictionary_evidence` (규제 항목마다 대표 근거 1건)

| 원본 열 | DB 열 | 비고 |
| --- | --- | --- |
| evidence_id | `external_id` | 같은 근거가 여러 항목에 연결될 수 있다(예: MN-001 → RG-003·011·012) |
| source_type · quote · article · url | `evidence_source_type` · `evidence_quote` · `evidence_article` · `evidence_url` | |
| — | `evidence_document` | 시트에 해당 열이 없어 NULL |
| is_primary | `is_primary` | 이번 적재는 `Y` 인 대표 근거만(계약 정본 §9 "9월은 is_primary 1건만") |
| **verified_at (근거)** | **저장 안 함** | 근거 테이블에 열이 없다. 필수값 검사만 한다 |
| rg_id · company · issued_at | 저장 안 함 | rg_id 는 연결 검사에만 쓴다 |

### 현지부적합 → `expression_dictionary` (dict_type = local)

| 원본 열 | DB 열 | 비고 |
| --- | --- | --- |
| id | `external_id` | `LC-##` |
| (고정) | `target_country` = `US`, `regulatory_class` = `common` | **미국 작업의 모든 규제 분류에 공통 적용**한다는 뜻. 국가 범위를 없애는 것이 아니다 |
| 항목 · 패턴 · 판정 | `source_expression` · `variant_ko`(JSON 배열) · `verdict_status`(원값도 `source_verdict_status`) | `forbidden_en`·`alternative_expression` 은 NULL |
| 제외하는 맥락 · 제외하지 않는 맥락 | `exclusion_context` · `keep_context` | 사용설명서 §3 신규 필드 |
| 셀러 문장 | `reason` | |
| **verified_at** | **`confirmed_date`** | 필수 |
| 판단 근거 · kr_freq · kr_corpus | 저장 안 함 | 이번 DB 적재에서 제외하고 **원본 파일로 보존**한다. "내부 기록용"이 DB 저장 금지를 뜻하지는 않는다. `판단 근거`를 빼므로 DB만으로 판정의 내부 배경을 복원할 수 없다 |

현지 항목에는 근거 행을 만들지 않는다.

## 3. 검증·재적재 규칙

- 필수값이 비거나 형식이 틀리면 오류. 오류가 한 건이라도 있으면 사전·근거 모두 쓰지 않는다.
  - 규제사전 필수(●): id · dict_type · target_country · regulatory_class · source_expression · variant ko/en · verdict_status · reason · evidence_id · evidence_source_type · evidence_url · verified_at · confidence · version
  - 시트 전용 열: `confidence`는 `high`만(9월 시드), `version`은 양의 정수, `internal_category`는 9월엔 비어 있어야 한다. DB에는 저장하지 않는다.
  - 대체 표현: `allowed`는 비어야 하고, `conditional`·`rewritable`은 채워져야 한다.
  - 대표 근거: 「근거」 탭에 있고, `is_primary=Y`이며 `rg_id`에 그 항목이 있고, 그 항목을 가리키는 대표가 정확히 1건, source_type·article·url 이 규제사전 행과 같아야 한다. 근거 ID 접두어(WL·GD·MN·MP)와 source_type 이 맞아야 하고, `시장 관행`은 allowed 행에만.
  - 근거 탭의 필수값(evidence_id·source_type·quote·url·verified_at)은 **적재할 대표 근거 행**에서 검사한다. 근거 ID 형식·중복은 탭 전체에서 검사한다.
  - 현지부적합 필수: id · 항목 · 패턴 · 판정 · 두 맥락 · 셀러 문장 · verified_at.
- 재적재
  - 사전: 같은 `external_id`는 내부 PK를 유지한다. 모든 열이 같으면 변경 없음, 다르면 갱신(9/8 "ON CONFLICT DO UPDATE" 합의). 정규화 값은 같고 원값(`source_verdict_status`)만 바뀌어도 갱신이다.
    같은 ID의 `dict_type`·국가·규제 분류가 바뀌면 오류(번호 재사용 의심). 같은 내용 키에 다른 ID면 오류.
  - 대표 근거: `(사전 항목, 근거 ID)` 연결 행의 PK 를 유지한다. 대표가 다른 근거로 바뀌면 **이전 대표 연결은 삭제하지 않고 비대표(`is_primary=false`)로 보존**한다.
    **근거 내용의 변경 이력은 별도로 관리하지 않는다** — 같은 연결의 인용문·URL 이 바뀌면 그 행을 갱신한다.
  - 원본 근거 ID 가 없는 기존 대표 근거가 있으면 오류(연결 방법 결정 필요).
  - 적재 직후(커밋 전) 규제 항목마다 대표 근거가 정확히 1건이고 파일과 같은지, 현지 항목은 근거가 없는지 검사한다.
  - 파일에 없는 기존 행은 지우지 않고 "이번 파일에 없는 기존 행(유지)"로 센다.

### 제한

- **옛 파일로 최신 내용을 덮어쓰는 것을 막지 못한다.** DB에 version 을 저장하지 않기 때문이다.
  로더가 출력하는 파일 SHA-256 과 version 분포는 **파일 식별용**이며 역행 방지 장치가 아니다(특정 ID의 이전 버전 재적재를 판별하지 못한다).
  그래서 **적재한 원본 파일(S3 `seed/`)과 실행 기록(아래 E의 로그 파일)을 함께 보관**하고, 적재 전 이전 기록과 비교한다.
- `source_expression`은 NULL 허용이라 NULL 끼리는 내용 키 UNIQUE 가 막지 못한다(0006 사전 검사도 같은 기준으로 NULL 행을 뺀다). 로더는 필수로 검사한다.
- 대체 표현에 한국어가 남은 항목은 적재하되 `⚠ 미해결`로 따로 출력한다. **적재됐다고 프롬프트에 쓸 수 있는 상태가 아니다.**

## 4. 최초 전달본과 적재 기록 — 2026-09-30 당시 이력

| 전달본 | 상태 |
| --- | --- |
| `regulation_dict.xlsx` (2026-09-28) | **적재 불가.** 「근거」 탭 대표 근거 `MN-001·002·003·004·006·007·008`의 필수 `verified_at`이 비어 otc 10행(RG-003·011·012·013·014·015·016·020·021·022)이 거부된다. 로더는 날짜를 채우지 않는다 |
| `regulation_dict_20260930.xlsx` (정정본, sha256 `8994c7c16ec5f7bc6206e7264a0937cb70c5dca20127b15df5c197a9880225be`) | 데이터팀이 구글 시트 원본에서 MN 10행 `verified_at`을 `2026-09-18`로 채우고 전달본 「근거」 탭에 반영(원천 탭과 일치 확인). **로컬 validate 통과** — 규제 16(regulated 10·conditional 4·allowed 2) · 대표 근거 16(원본 13종) · 현지 8(irrelevant 5·needs_fix 3) · rewritable 원값 2(RG-008·030). **RDS 적재 완료(2026-09-30)** — 아래 적재 기록 |
| 정정본에 아직 남은 것 | ① RG-021·022 대체 표현이 여전히 `[§ M020.80 시험 결과값]`(데이터팀은 `SPF [value]` · `Broad Spectrum SPF [value]`로 바꾸기로 회신). 적재는 가능하나 **번역 사용 준비 완료가 아니다.** `[value]`로 바뀌어도 검증된 상품별 수치로 치환해야 하는 미완성 템플릿이며, 로더의 `⚠ 미해결`은 한국어만 감지하므로 경고가 사라졌다고 사용 가능한 것이 아니다 ② `WL-003·006`, `GD-001·004·007·008` `verified_at` 빈칸 — 이번 적재 항목의 대표 근거가 아니어서 영향 없음 |

### 적재 기록 — 2026-09-30 RDS

적재 기록은 실제 적재·재비교가 성공한 뒤에만 남긴다.

| 항목 | 값 |
| --- | --- |
| 적재 파일 | `regulation_dict_20260930.xlsx`(sha256 `8994c7c16ec5f7bc6206e7264a0937cb70c5dca20127b15df5c197a9880225be`) · `locale_unsuitable_dict.xlsx`(sha256 `c3e8f97449900f5090978859455242a8e5347458570196033fe75b11ddfb18ab`) — S3 `seed/dictionary/20260930/` |
| 코드·이미지 | develop `42c4204`(PR #44·#47 머지) · `pixlate-api:dict-42c4204` |
| 백업 | RDS 스냅샷 `pixlate-db-before-0006-20260930`(적용 전, 사용 가능 확인) |
| 스키마 | `0005 → 0006`. 적용 전 사전·근거 0행. 적용 후 제약 `ck_expr_dict_dict_type` · `ck_expr_dict_verdict_status` · `uq_expr_dict_content` · `uq_expr_dict_external_id` · `uq_expr_evidence_link`, 인덱스 `uq_expr_evidence_primary` 확인 |
| 적재(E-4) | 사전 삽입 24(규제 16·현지 8) · 대표 근거 삽입 16 · 갱신 0 · 대표 해제 0 |
| 재비교(F) | 사전 변경 없음 24 · 대표 근거 변경 없음 16 · PK 지문 `bc20f6a6a8fc7a87f804a4ce699c758d`(load 출력과 같음) |
| 판정 원값 | `rewritable` 2행(RG-008·030 → `verdict_status=regulated`), 원값 NULL 0행 |
| 실행 로그 | EC2 `~/dictionary-load-20260930.log`(48줄) — 적재 원본과 같은 S3 폴더에 `dictionary-load-20260930.log`로 보관 |
| 남은 것 | RG-021·022 대체 표현 미정정(`⚠ 미해결`) — 번역 사용 불가. 정정본을 받으면 새 `<날짜>` 폴더로 E·F를 다시 한다(E-1 해시·E-2 `FILES` 파일명도 새 전달본으로). 데이터팀이 두 행만 고쳤다면 RG-021·022만 갱신, 나머지 22행은 변경 없음이어야 한다 |

**DB 적재 완료와 AI 서비스 연결 완료는 다르다.** 이 문서의 완료 기준은 DB 적재까지다. 아래는 현재 코드의 연결 여부와 남은 확인을 구분한 표다(미결 목록은 `docs/ai/open-questions.md`).

| 단계 | 2026-11-30 develop 기준 | 남은 확인 |
| --- | --- | --- |
| DB 적재(이 문서) | dev 전체 교체 완료, 최신 건수는 문서 첫 절 | 11-27 RG-025 수정본은 미적용 |
| DB → AI 사전 공급 | `app/dictionary_bundle.py`의 고정 묶음·`to_ai_bundle()` 및 `HandoffJudge` 연결 | 현지 v9 값의 서비스 대응은 8절. 채널 공급과 monograph_key 기반 조회는 미연결 |
| AI 판정 결과의 DB 저장(`section_verdict.dictionary_id`) | BE가 원본 ID를 고정 묶음의 내부 PK로 연결해 저장 | 새 사전 적재가 이미 저장한 판정을 자동 갱신하지 않음 |
| RG-021·022 번역 적용 | 합의 후 | 검증된 상품별 수치와 원본 reason에 적힌 적용 조건의 확인·전달 방식, 미확인 시 처리 |
| 사전 변경 후 기존 결과 재사용 | 실행의 고정 묶음·내용 해시를 사용 | 새 파일 적재만으로 과거 작업이 재분석되지는 않음. 대상 dev 작업의 재분석은 별도 확인 |

## 5. 로컬에서 실행·테스트 (Windows PowerShell)

```powershell
python -m app.dictionary_ingest validate --regulatory "C:\경로\regulation_dict_20260930.xlsx" --local "C:\경로\locale_unsuitable_dict.xlsx"
```

| 환경변수 | 쓰는 테스트 |
| --- | --- |
| `GLOSSARY_TEST_DATABASE_URL` | `tests/test_dictionary_db.py`(용어집 DB 테스트와 같은 변수) — 테스트마다 전용 DB를 만들고 지운다. `DATABASE_URL`만 있으면 실행하지 않는다. 운영 주소인지 자동 판별하지 않으므로 운영 DB를 지정하지 않는다 |
| `DICT_XLSX_DIR` | 실제 전달본 검증 — 아래 파일을 **이 이름 그대로** 둔 폴더. 파일이 없는 테스트는 건너뛴다<br>· `규제사전_v12_시드_2026-10-30_최종.xlsx` · `규제사전_v12_2026-11-27.xlsx`: validate 통과(26행 · 대표 근거 26(원본 23) · 분류:열쇠 분포 · `⚠ 미해결` RG-021·022) — `tests/test_dictionary_ingest.py`. 열쇠 없는 v12 DB(dev 와 같은 상태)에 plan(갱신 15 / 16 · PK 지문 같음) → load → plan 변경 없음 → `VALIDATE CONSTRAINT` · 분석 묶음 행 선택 불변 — `tests/test_dictionary_db.py`(`GLOSSARY_TEST_DATABASE_URL` 필요)<br>· `regulation_dict.xlsx`(9/28) · `regulation_dict_20260930.xlsx`(9/30, 함께 `locale_unsuitable_dict.xlsx` 필요): 0020 이후 `monograph_key` 열이 없어 거부되는지만 본다 — `tests/test_dictionary_ingest.py` |

## 6. 최초 EC2 → RDS 적용 — 2026-09-30 이력 (현재 DB에 재실행 금지)

이 절의 `0005 → 0006`, 빈 사전, 24/16행, 옛 버킷·배포 스크립트는 당시 조건이다. 현재 환경에는 적용하지 않는다. 이후 전체 교체는 8절의 도구와 승인된 대상·파일·실행 기록으로 판단한다.

| 자리표시자 | 값 |
| --- | --- |
| `<SHA>` | 이 변경이 develop에 머지된 승인된 커밋 |
| `<날짜>` | 적재할 전달본 날짜. 지금은 정정본 `20260930` — S3 폴더·EC2 작업 폴더·로그 이름에 쓴다 |

이 작업은 DB 스키마·데이터만 바꾸므로 API·워커 재시작이 필요 없다. (별개로, 현재 `start-pixlate.sh`는 재시작 때 Redis 컨테이너를 볼륨 없이 새로 만들어 대기 중 작업이 사라질 수 있다 — Redis 일반 특성이 아니라 지금 배포 구성의 문제다. `deploy/README.md`)

### A. 사전 확인 — 쓰기 없음

```bash
cd ~/pixlate-api && git status --short; git branch --show-current; git log --oneline -1
sudo docker run --rm --network pixlate-net --env-file /etc/pixlate/pixlate.env pixlate-api python -c "from sqlalchemy import text; from app.db import engine; c=engine.connect(); print(c.execute(text('SELECT version_num FROM alembic_version')).all())"
sudo docker run --rm -i --network pixlate-net --env-file /etc/pixlate/pixlate.env pixlate-api python - <<'PY'
from sqlalchemy import text
from app.db import engine
Q = {
    "사전 행 수·분포": "SELECT dict_type, count(*) FROM expression_dictionary GROUP BY 1",
    "근거 행 수": "SELECT count(*) FROM expression_dictionary_evidence",
    "사전 제약": "SELECT conname FROM pg_constraint WHERE conrelid='expression_dictionary'::regclass ORDER BY 1",
}
with engine.connect() as c:
    for name, sql in Q.items():
        print(f"== {name}")
        for r in c.execute(text(sql)):
            print("  ", tuple(r))
PY
```

서비스 이미지(`pixlate-api`)는 DB보다 오래된 코드일 수 있다. 그 이미지로 `alembic current`를 실행하면 DB의 revision 파일이 이미지에 없어 `Can't locate revision`으로 실패한다(2026-09-30 실제 발생: 0005 이전 코드의 서비스 이미지, DB 0005). 그래서 버전표(`alembic_version`)를 직접 읽는다.

판단 — 하나라도 해당하면 **적용하지 않고 공유한다.**
- 버전표가 `[('0005',)]` 한 행이 아니다. 더 낮으면 `upgrade 0006`이 이전 마이그레이션까지 적용한다.
- 사전·근거 행이 0이 아니다(기존 행이 있으면 0006 사전 검사·로더 재적재 규칙을 따로 검토).

### A-2. 백업

RDS 콘솔 `pixlate-db` → 유지 관리 및 백업 → 자동 백업·최근 복원 가능 시간 확인 → **스냅샷 생성** `pixlate-db-before-0006-<날짜>` → `사용 가능`까지 대기.

### B. 이미지 준비 (develop 머지 후)

```bash
cd ~/pixlate-api && git status --short && git fetch origin && git log --oneline -3 origin/develop
git merge --ff-only <SHA> && git rev-parse --short HEAD
docker build -t pixlate-api:dict-<SHA> .
sudo docker run --rm pixlate-api:dict-<SHA> alembic heads          # 0006 (head) 한 줄
sudo docker run --rm pixlate-api:dict-<SHA> python -m app.dictionary_ingest --help | head -3
```

### C. 적용할 SQL 보기 — DB 접속 없음 (A에서 `0005` 확인한 경우만)

```bash
if sudo docker run --rm pixlate-api:dict-<SHA> alembic upgrade 0005:0006 --sql > ~/dictionary_0006.sql 2> ~/dictionary_0006.err
then cat ~/dictionary_0006.sql
else echo "STOP: SQL 생성 실패(exit $?) — D로 넘어가지 않는다"; cat ~/dictionary_0006.err
fi
```

- SQL 생성이 성공했을 때만 내용을 보여 준다. `STOP`이면 오류(`~/dictionary_0006.err`)를 공유하고 멈춘다.

사전 검사 `DO $$ … $$`(ID·내용 키 중복, 허용값 밖, 대표 근거 2건 이상)가 들어 있다. xlsx 검증은 E가 한다.

### D. 마이그레이션

```bash
sudo docker run --rm --network pixlate-net --env-file /etc/pixlate/pixlate.env pixlate-api:dict-<SHA> alembic upgrade 0006
sudo docker run --rm --network pixlate-net --env-file /etc/pixlate/pixlate.env pixlate-api:dict-<SHA> alembic current   # 단일 0006
```

### E. 파일 전달·검증·적재 — 실행 기록을 파일로 남긴다

S3 `pixlate-storage-2026/seed/dictionary/<날짜>/`(지금은 `20260930/`)에 아래 두 파일만 **받은 이름 그대로** 올린다(퍼블릭 설정 없음, 이름을 `regulation_dict.xlsx`로 바꾸지 않는다). 9/28 원본 등 다른 전달본은 이 폴더에 두지 않는다.

| 파일 | sha256 (로컬 검증에 쓴 파일) |
| --- | --- |
| `regulation_dict_20260930.xlsx` | `8994c7c16ec5f7bc6206e7264a0937cb70c5dca20127b15df5c197a9880225be` |
| `locale_unsuitable_dict.xlsx` | `c3e8f97449900f5090978859455242a8e5347458570196033fe75b11ddfb18ab` |

**E-1. 파일 받기·해시**

```bash
IN=~/dictionary-input/<날짜>
mkdir -p "$IN" && chmod 700 ~/dictionary-input "$IN"
aws s3 cp s3://pixlate-storage-2026/seed/dictionary/<날짜>/ "$IN"/ --recursive && ls -l "$IN"
(cd "$IN" && sha256sum -c - <<'SUMS'
8994c7c16ec5f7bc6206e7264a0937cb70c5dca20127b15df5c197a9880225be  regulation_dict_20260930.xlsx
c3e8f97449900f5090978859455242a8e5347458570196033fe75b11ddfb18ab  locale_unsuitable_dict.xlsx
SUMS
)
```

- 두 줄 모두 `OK`여야 한다. `FAILED`·`No such file`이면 멈춘다(파일 이름이 다르거나 다른 전달본). `ls`에 두 파일 외의 xlsx가 있으면 지우지 말고 공유한다.
- 전달본마다 작업 폴더(`~/dictionary-input/<날짜>`)를 따로 쓰므로 예전 파일이 섞여 읽히지 않는다.

**E-2. 공통 설정** — 같은 터미널에서 E-3·E-4·F를 실행한다(새 터미널이면 다시 실행).

```bash
set -o pipefail
IMG=pixlate-api:dict-<SHA>
IN=~/dictionary-input/<날짜>
FILES="--regulatory /input/regulation_dict_20260930.xlsx --local /input/locale_unsuitable_dict.xlsx"
LOG=~/dictionary-load-<날짜>.log
DB="--network pixlate-net --env-file /etc/pixlate/pixlate.env"
ingest() { sudo docker run --rm "$@" 2>&1 | tee -a "$LOG"; }
dict() { ingest $DB -v "$IN":/input:ro $IMG python -m app.dictionary_ingest "$1" $FILES; }

dict_check() {   # E-3: validate 와 plan 이 모두 성공해야 0
  local rc
  ingest -v "$IN":/input:ro $IMG python -m app.dictionary_ingest validate $FILES \
    || { rc=$?; echo "STOP: validate 실패(exit $rc) — load 하지 않는다. $LOG 확인"; return "$rc"; }
  dict plan || { rc=$?; echo "STOP: plan 실패(exit $rc) — load 하지 않는다. $LOG 확인"; return "$rc"; }
  echo "OK: validate·plan 통과 — 출력을 확인한 뒤 E-4"
}

dict_load() {    # E-4
  local rc
  dict load || { rc=$?; echo "STOP: 실행 또는 로그 기록 실패(exit $rc) — DB 반영 여부를 확인하고, 재실행 전에 plan과 로그를 점검한다"; return "$rc"; }
  echo "OK: load 완료"
}

dict_recheck() { # F
  local rc
  dict plan || { rc=$?; echo "STOP: 재비교 실패(exit $rc) — $LOG 확인"; return "$rc"; }
  echo "OK: 재비교 완료"
}
```

- `pipefail`: 로더가 실패하면 `tee`가 성공해도 `ingest`가 실패 코드를 돌려준다.
- `2>&1`: 오류 출력(트레이스백 등)도 로그 파일에 남는다.
- 세 함수는 실패하면 그 종료 코드를 `return` 한다. 바로 다음에 `echo $?`로 확인할 수 있다(성공 0).

**E-3. 파일 검증 → DB 비교** — 둘 다 성공해야 OK

```bash
dict_check
```

- `STOP`이면 멈추고 로그를 공유한다(4절 날짜 누락이면 validate 에서 막힌다). validate 가 실패하면 plan 은 실행하지 않는다.

**E-4. 적재** — E-3이 `OK`일 때만

```bash
dict_load
```

- `STOP`은 로더 실패뿐 아니라 Docker 실행 실패·로그 기록 실패에서도 나온다. 로더가 실패하면 사전·근거는 전체 롤백되지만,
  DB 커밋 후 로그 기록만 실패했을 수도 있으므로 **롤백됐다고 가정하지 않는다.** F의 `dict_recheck`(plan)로 DB 반영 여부를 먼저 확인한다.
- load 출력의 `PK 지문`을 기록한다. 로그 파일은 적재한 원본 파일(S3 `seed/`)과 함께 보관한다.

### F. 적용 후 확인

E-2 설정이 된 터미널에서:

```bash
dict_recheck
```

- `사전: 삽입 0 · 갱신 0 · 변경 없음 24`, `대표 근거: 삽입 0 · 갱신 0 · 변경 없음 16 · 대표 해제 0`
- `DB에 있는 행 24/24 · 대표 근거 16` 이고 **PK 지문이 load 출력과 같을 것**
- 판정 원값: 아래로 `rewritable` 2행(RG-008·030)과 원값 빈 행 0을 확인한다.
  ```bash
  sudo docker run --rm --network pixlate-net --env-file /etc/pixlate/pixlate.env $IMG python -c "from sqlalchemy import text; from app.db import engine; c=engine.connect(); print(c.execute(text(\"SELECT external_id, verdict_status, source_verdict_status FROM expression_dictionary WHERE source_verdict_status IS DISTINCT FROM verdict_status OR source_verdict_status IS NULL ORDER BY 1\")).all())"
  ```
  기대: `[('RG-008', 'regulated', 'rewritable'), ('RG-030', 'regulated', 'rewritable')]`
- `⚠ 미해결` 목록(RG-021·022)은 번역 사용 준비가 안 된 항목으로 모델팀·데이터팀에 전달한다.

### G. 영향과 복구

- 0006 은 사전 두 테이블에 짧은 배타 잠금을 잡는다(열 추가·제약·인덱스 생성). 운영 소요 시간은 실측하지 않았다. 잠금 대기는 `lock_timeout 5s`로 끊긴다.
- load 는 적재하는 동안 두 테이블의 다른 쓰기를 막는다(읽기는 된다). plan 은 명시적 쓰기 차단 잠금을 잡지 않는다.
- 문제가 생기면 전진 수정(새 전달본 재적재·새 마이그레이션) 또는 A-2 스냅샷을 새 인스턴스로 복원해 검토한다.
  `alembic downgrade 0005`는 추가한 열(현지 맥락·판정 원값·근거 원본 ID)과 그 값을 지운다. 적재한 행을 지우는 것은 영구 삭제이고
  `section_verdict.dictionary_id`·`compliance_flags.dictionary_id`가 PK 를 참조할 수 있으므로 기본 복구 절차가 아니다.

## 7. 최초 로더 범위와 남은 것 — 2026-11-30 구분

| 항목 | 상태 |
| --- | --- |
| 근거 N건 전부 적재(D-9 정규화) | 10월 |
| 섹션 제외 사유 `auto_local_needs_check`, 판정 명칭 변경(needs_fix→needs_check) | v9 DB 원값과 서비스 대응은 8절. 공개 API의 이름 이관은 별도 계약 |
| 채널 사전(`channel`) · 편집 콘솔 | 채널 4행 적재 완료. 분석 묶음 공급·서비스 판정 연결과 편집 콘솔은 별도 |
| 판정 엔진·프롬프트 주입 | AI 구현과 BE 호출이 존재. 적재와 서비스 연결·품질 검증은 구분 |
| 적재 기록 DB 테이블(파일 해시·실행 이력) | 후속 — 지금은 S3 원본 + 로그 파일 |
| `source_expression` NOT NULL | 후속 검토 |

## 8. 현지부적합 v9 형식 · 최종 사전 전체 교체 (2026-11-09, 마이그레이션 0014)

### v9 형식(`python -m app.dictionary_ingest … --local 현지부적합_v9.xlsx`)
- 탭 `현지부적합_국가`(→ `dict_type=local`) · `현지부적합_채널`(→ `channel`), 1행 안내문 · 2행 헤더. 형식은 탭 이름으로 고른다(v8 `01_현지부적합사전` 그대로 지원).
- `상태` 가 `적재 · 3차` 인 행만 적재한다. 적재할 채널 행은 `구역` 이 A 로 시작해야 한다(B 3행이 섞이면 오류).
- 판정은 파일 값 그대로(`must_fix` · `needs_check` · `policy`). 옛 enum 으로 바꾸지 않는다. 0014 가 CHECK 에 두 값을 더했다.
- `site_key` → `expression_dictionary.site_key`: **전달 파일 원값 보존**(채널 `amazon`, 국가 빈칸). 판매 사이트 마스터 계약 · 조회 규칙을 확정한 것이 아니다(DA-5, 3차).
- `판단 근거` → `expression_dictionary.judgment_basis`. 맥락 2열은 채널 행도 받는다.
- 채널 행의 규정 원문 · `evidence_article` · `evidence_url` → 근거 표 대표 근거 1행. **새 내부 저장 규칙:** `evidence_source_type = 'channel_policy'`,
  근거 `external_id` = 사전 항목 ID(`CH-01` 등 — 파일에 근거 ID 가 없다), `evidence_document` NULL. 국가 행에 이 세 열 값이 있으면 버리지 않고 오류.
- 저장하지 않는 열: `구역` · `상태` · `kr_freq` · `kr_corpus`(데이터 지정 검토용 · 근거용). 원본 파일을 보관한다.
- **적재 ≠ 서비스 판정.** 채널 행은 분석 묶음(`app/dictionary_bundle.py`)이 조회하지 않는다 — 채널 판정은 3차.
  - 현지 v9 판정값(`must_fix` · `needs_check`)은 분석 묶음이 의미 대응(`docs/ai/contract.md` 4.2 — `irrelevant` ↔ `must_fix`, `needs_fix` ↔ `needs_check`)으로 서비스 판정값(`irrelevant` · `needs_fix`)으로 바꿔 공급한다(`LOCAL_V9_SERVICE`, 사용자 결정 2026-11-19 — 2차 유지).
  - DB 사전 행은 v9 원값 그대로다. 판정값 이름 이관(AI 인계 형식 · DB 판정 · 공개 API enum · FE 표시)은 3차.
  - 이전(이 대응 전) 동작: v9 현지 판정값을 `skipped` 로 두어 현지 묶음이 `unavailable` 이었다 — 11-10 dev 사전 전체 교체 뒤 만든 작업은 현지 판정 없이(`not_inspected`) 분석됐다. 그 작업들은 다시 분석하지 않는 한 그대로다.

### 카테고리 v3(`app/category_load.py`)
- `02_표시카테고리` 148행 → 노드 200(대 10 · 중 54 · 소 136, 리프 148) · 매핑 148. 파일 순서 = id 순(FE 형제 순서).
- 리프에만 `category_master.code`(표시 코드, 0014) — 재적재 대조 키. FE 는 DB id 를 쓴다. `amazon_node` 는 비적재(README 03 시트).

### 전체 교체 CLI(`python -m app.dictionary_full_reload plan|apply|status|restore`)
- 다섯 표(`glossary` · `expression_dictionary` · 근거 · `category_master` · `category_mapping`)의 행을 모두 지우고 최종본만 넣는다. 파일 6개의 SHA-256 은 코드에 고정.
- plan: 명세(현재 다섯 표의 전체 행 · 작업 참조 · PK 최대값)를 저장소 `seed/dictionary-full-reload/<RUN_ID>/spec.json` 에 덮어쓰기 금지로 저장 · 되읽어 확인. DB 쓰기 없음.
  작업이 카테고리를 가리키거나(FK `ON DELETE SET NULL`) DB 가 이미 최종본이면 중단.
- apply: 명세 해시 · 코드 SHA · 대상 · 파일 대조 → 다섯 표 `ACCESS EXCLUSIVE` + `job` · `section_verdict` · `text_block` `SHARE` 잠금 → 현재 행 · 작업 참조 · PK 를 명세와
  다시 대조(다르면 쓰기 없이 중단) → `DELETE`(시퀀스 유지) → 기존 로더로 삽입 → 커밋 전 전체 저장값 · 원본 ID 집합 · 최종본 밖 행 0 · 새 PK 최소값 > 옛 PK 최대값 ·
  판정이 가리키던 옛 사전 PK 와 겹침 없음 확인 → 감사 1행 → 커밋. 어느 단계든 실패하면 전체 롤백.
- restore: DB 가 적용 결과와 같을 때만 명세의 적용 전 행을 원래 PK 그대로 되돌린다(판정이 가리키던 사전 PK 복구). 시퀀스는 되돌리지 않는다.
- 종료 코드: 0 완료 · 1 중단(변경 없음) · 2 환경 · 3 완료 불명 · 4 DB 완료 · 결과 파일 미완료.
- 롤백된 시도도 시퀀스 번호를 쓴다(PK 사이에 빈 번호가 생긴다 — 재사용이 아니다).

## 9. OTC 종류 열쇠(monograph_key) — 마이그레이션 0020

PR #103(0009) 중 열쇠 열 · 마스터 표 · 열쇠 규칙만 최신 계보(0019 다음)로 옮긴 것이다. #103 의 `--replace`(교체 적재) · `retired_at` 은 넣지 않았다 — 항목 ID 단일 UNIQUE 그대로.

| 구분 | 내용 |
| --- | --- |
| `master_otc_monograph` | (국가, 열쇠) PK · 한국어 이름 · 영문 짧은 이름 · 표시 순서. 시드 US 4개: M020 선크림 · M006 여드름 · M032 비듬·지루성 피부염·건선 · M016 피부보호제. 조회 API · 작업 필드는 없다(표와 시드만) |
| `expression_dictionary.monograph_key` | VARCHAR(16) NULL. FK `fk_expr_dict_monograph`(`(target_country, monograph_key)` → 마스터, RESTRICT) · CHECK `ck_expr_dict_monograph_key`(규제 행: common 비움 · cosmetic/otc 채움, **NOT VALID**) |
| 로더 | `monograph_key` 열 필수(없는 v12 이전 파일은 거부). common 에 값 · cosmetic/otc 에 빈칸 · 국가 선택지 밖(`M02O` 같은 오타 포함) · DB 마스터에 없는 값은 오류. 요약에 `분류:열쇠` 분포를 출력 |
| 같이 켜지는 행 검사 | 작업 열쇠(없음 · 각 열쇠)마다 common + cosmetic(열쇠 다름) + otc(열쇠 같음) 중 금지·조건부 행과 allowed 행이 같은 검출 문자열(NFKC · 대소문자 · 공백 · 하이픈 무시)을 가지면 오류. 부분 문자열은 오류 아님 |
| 분석 묶음 | **바뀌지 않는다.** `app/dictionary_bundle.py` 는 이 열을 싣지 않고 행 선택도 지금처럼 분류(`applied_classes`)만 본다 — 열쇠 기준 선택은 이 판에 없다 |

- NOT VALID: 0020 적용 시점의 열쇠 없는 기존 cosmetic · otc 행은 그대로 두지만, 그 행을 열쇠 없이 고치는 UPDATE(수동 SQL 등)는 거부된다.
  로더는 파일의 열쇠를 함께 쓰므로 통과한다. **마이그레이션과 재적재 사이에 다른 사전 수정을 끼우지 않는다.**
  재적재 뒤 `ALTER TABLE expression_dictionary VALIDATE CONSTRAINT ck_expr_dict_monograph_key` 로 전체를 검사한다.
- 재적재(같은 항목 ID · PK 유지): 열쇠 없는 v12 10-30 DB 에 10-30 파일 plan = 갱신 15(cosmetic 4 + otc 11 의 열쇠) · 변경 없음 11,
  11-27 파일 plan = 갱신 16(+ RG-025) · 변경 없음 10. 근거는 변경 없음 26. 로컬 일회용 DB 리허설 결과이며 대상 DB 에서 plan 으로 다시 확인한다.
- downgrade 0019: CHECK · FK · 열 · 마스터 표를 지운다. 사전 행 · PK 는 그대로이고 열쇠 값만 사라진다(파일에서 다시 적재).
- 11-10 전체 교체(`dictionary_full_reload`)의 restore 는 「적용 뒤 사전 값 지문」이 같을 때만 도는데, 열 추가 · 열쇠 적재가 그 지문을 바꾼다 — 0020 뒤 되돌림은 「이전 파일 다시 load」 방식만 쓴다.
