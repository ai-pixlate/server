# Pixlate Server

AI 상세페이지 로컬라이제이션 서비스 **Pixlate**의 백엔드(BE)와 AI 파이프라인을 함께 관리하는 레포지터리입니다.
한국어 상세페이지 이미지를 분석하고, 섹션 확인과 라벨·로고 판정 뒤 인페인팅·스타일 추출·번역을 거쳐 타겟 국가용 이미지를 만듭니다. BE 통합의 목표 흐름이며, 현재 워커의 스텁·미연결 상태는 아래 표와 구분합니다.

- API 문서 사이트: https://ai-pixlate.github.io/server/
- 기여 규칙(브랜치·커밋·PR): [AGENTS.md](AGENTS.md)
- 사전·용어집의 최신 적재 기록: [규제·현지·채널 사전](deploy/dictionary-ingestion.md), [용어집·문구 임베딩 상태](deploy/glossary-ingestion.md). 코드 병합, 실제 적재, 서버 배포는 구분합니다.

## 아키텍처

```mermaid
flowchart LR
    FE[Frontend] -->|REST /v1| API[FastAPI<br/>app/]
    API --> DB[(PostgreSQL)]
    API --> S3[(S3)]
    API -->|.delay| R[(Redis<br/>Celery broker)]
    R --> W_OCR[워커 · ocr 큐<br/>분석/OCR]
    R --> W_CPU[워커 · cpu 큐<br/>번역 · FE 렌더 호출]
    R --> W_GPU[워커 · gpu 큐<br/>인페인팅]
    R --> W_ADOPT[워커 · adopt 큐<br/>원격 인계 채택]
    W_OCR & W_CPU & W_GPU & W_ADOPT --> DB
    W_CPU & W_GPU --> S3
```

### 작업(Job) 흐름

| 단계 | 내용 | 처리 위치 | 큐 | 상태 |
| --- | --- | --- | --- | --- |
| N2 | ①②③ 분석 + 고정 사전 묶음 | `run_analyze` | `ocr` | ✅ 실제 `analyze()` 호출·검증·저장 |
| N2 | ③-1·③-1′ 판정·정책 (섹션별) | `run_judge` | `cpu` | ✅ HandoffJudge 인계 어댑터 연결(실행 설정·배포 확인은 별도) |
| N3 | 섹션 확인 (사용자) | API `SEC-01~04` | - | ✅ D9-1 전이 연결 |
| N4 | ④ 라벨 · ⑤ 로고 · ⑦ 스타일 | `run_label` · `run_logo` · `run_style` | `cpu` | ✅ 파이프라인 코드 연결(④ Gemini) |
| N4 | ⑥ 인페인팅 | `run_inpaint` | `gpu` | 🔌 GPU 제어 서비스 경유(HTTP 바인딩 전) |
| N4 | ⑧ 번역 | `run_translate` | `cpu` | ✅ HandoffTranslator 인계 어댑터 연결(실행 설정·배포 확인은 별도) |
| N4 | ⑨ 초기 미리보기 | `run_preview` | `cpu` | ✅ FE 공통 HTML/CSS 렌더 호출·결과 채택 |
| N5 | 번역 검수 (사용자) | API `CFM-01~04` | - | ✅ 경고 확인 후 확정 |
| N6 | 최종 렌더 · 규격 검증 · 저장 | `run_render` | `cpu` | ✅ FE 렌더 호출·결과 채택 후 성공한 결과만 저장 |
| - | 원격 인계 채택 · DB 기준 복구 | `run_adopt` · `python -m app.recovery` | `adopt`(EC2 전용 워커 `pixlate-worker-adopt`, 모델·렌더 없음 — cpu 큐 뒤에서 기다리지 않게 분리) · 별도 프로세스 | ✅ |

렌더 역할: FE는 공통 HTML/CSS 조판·측정·폰트 적용, BE는 렌더 입력 구성·FE 렌더 호출·결과 채택·저장·API, AI는 ⑥⑦⑧ 산출물·측정 규칙별 기대 사례와 FE 측정 결과를 사용하는 자동 조정·이미지 경계 판정 함수를 담당합니다. 자동 조정·경계 판정 함수는 로컬 측정 단계이며 BE 운영 연결은 아직 전입니다(`docs/ai/status.md` ⑨). BE 워커는 Chromium으로 FE 내부 렌더 경로를 열어 FE 함수를 호출하고 그 결과 화면을 캡처합니다. 이 경로에서 별도 텍스트 조판·줄바꿈·넘침 측정 알고리즘을 실행하지 않습니다. `app/typeset.py`의 Pillow 조판 함수는 호출하지 않지만 공통 로더·결과 타입은 사용하며, N6의 섹션 이미지 합성은 BE에서 Pillow로 처리합니다. 렌더 연결 표시는 코드 확인 기준이며 실제 운영 설정·FE 버전 검증을 뜻하지 않습니다.

### BE ↔ AI 경계

- **BE 담당**: API, Job 상태 전이(`job.status`, `current_step`), DB 스키마, S3 업로드, 큐 라우팅
- **AI 담당**: 초기 분석(①②③), 섹션 판정·정책 적용, 라벨·로고, 인페인팅·스타일·번역의 단계 로직. 기존 단독 구현과 BE 워커 연결은 별개입니다.
- **약속**
  - 태스크 이름과 큐 라우팅은 [`app/celery_app.py`](app/celery_app.py)를 기준으로 합니다. 바꿀 때는 BE와 먼저 합의합니다.
  - 태스크는 결과를 DB 행(`section`, `text_block`, `job_async_task`)과 S3 오브젝트 키로 남깁니다. DB에는 URL이 아니라 **S3 키만** 저장합니다.
  - 스키마 변경은 Alembic 마이그레이션(`migrations/versions/`)으로만 합니다.

### BE 통합 합의 — 2026-10-06~07, 원칙·충돌 검토 상태

출처는 [통합 결정 기록](docs/ai/integration-decisions.md) D1~D9입니다. BE·AI 기술 합의와 2026-10-08 PM 제품 결정을 확정된 구현 기준으로 적용합니다. 코드·마이그레이션·OpenAPI 구현 완료와는 구분합니다.

- **N3 준비**: 기초 분석·규제 검사가 준비돼야 합니다. 분해 실패는 원본 전체 대체 섹션으로 진행합니다. 현지 AI 판정 실패는 제외·판정 실패 표시, 현지 사전 조회 실패는 제외 없이 검사 불가 안내 후 N3를 엽니다. 규제 사전/공통 묶음 실패는 N2 재시도·오류입니다. 되살린 실패 섹션은 재판정하지 않습니다. [통합 D9](docs/ai/integration-decisions.md)
- **N4 진입**: 사용자 경계는 기존 proceed 한 번입니다. 포함 섹션이 없으면 거절하며, 해당 job 행 잠금 아래 중복 확인·대표 행/최초 작업 생성·N4 전환을 원자적으로 처리합니다. 새 화면 단계·엔드포인트를 추가하기로 합의한 것은 아닙니다.
- **N4 실행**: ④→⑤ 완료 후 유효한 대상에 ⑥⑦⑧을 함께 생성합니다. proceed 전 인페인트는 금지입니다. 분석과 하류 실행은 `app/flows/analysis.py`·`app/flows/downstream.py`로 분리돼 있습니다.
- **N5 진입**: 인페인트 실패는 원본 배경을 FE 렌더 입력으로 사용, 스타일 실패는 역할 기본값, 미리보기 실패는 원본 표시로 진행합니다. 번역 일부 실패는 성공분 보존·실패 칸 비움·직접 입력이며 복합 실패도 같은 대체 규칙을 적용합니다. 번역 대상이 있는데 성공 0건이면 N4 재시도·오류·중단입니다. 실패를 성공/정상 생략으로 기록하지 않습니다. [통합 D9](docs/ai/integration-decisions.md)
- **BE 인계 책임**: 절대 로컬 경로 준비, 결과 검증·S3 업로드·DB 저장, 임시 키→DB ID, DB 적재본의 고정 사전 묶음 공급과 원본 사전 ID→DB PK 연결을 맡습니다. 로컬 경로는 다른 실행 환경의 공유 주소가 아니며 DB 이미지 참조에는 S3 키를 남깁니다.
- **실행 유효성**: 대표 실행·현재 시도로 취소와 오래된 결과를 차단하고 재시도는 새 개별 행으로 기록합니다. revision은 번역문·배치용으로 유지합니다. 실행·채택·복구는 `app/execution.py`·`app/recovery.py`, DB 정본은 `migrations/versions/`를 따릅니다.
- **확정·후속**: N5 확정 조건은 OpenAPI `confirmReview`를 따르며 N6는 최종 렌더 성공 후 저장 또는 첫 다운로드 POST로 완료합니다. 오류 중단은 N2→N1/N4→N3/N6 최종 렌더 실패→N5·입력 유지, 전체 취소는 콘텐츠 삭제입니다. N6 복귀는 #169로 develop에 반영됐으며 실제 서버 배포·FE 연결 확인은 별도입니다. [현재 API 계약](docs/openapi.yaml) · [AI 후속 목록](docs/ai/open-questions.md)

## 디렉터리

| 경로 | 담당 | 내용 |
| --- | --- | --- |
| [`app/`](app/) | BE | FastAPI 서버, 라우터, Celery 태스크, FE 렌더 호출·결과 채택, S3 유틸 |
| [`migrations/`](migrations/) | BE | Alembic 마이그레이션 (스키마의 정본) |
| [`db/`](db/) | BE | 스키마 참고 스냅샷(`schema.sql`), 마스터 시드(`seed.sql`) |
| [`docs/`](docs/) | BE | OpenAPI 명세, Swagger UI — [docs/README.md](docs/README.md) |
| [`docs/ai/`](docs/ai/) | AI | AI 파이프라인 정본 문서 — [docs/ai/README.md](docs/ai/README.md) |
| [`gpu/`](gpu/) | AI | 학교 GPU 서버(KubeSphere · V100) 컨테이너, k8s 매니페스트 — [gpu/README.md](gpu/README.md) |
| [`pipeline/`](pipeline/) | AI | AI 파이프라인 코드 — 단계 간 타입, 단계별 실행 CLI, 샘플. 구조·실행법은 [docs/ai/dev.md](docs/ai/dev.md), 현황은 [docs/ai/status.md](docs/ai/status.md) |

## 빠른 시작 (BE 로컬)

Python 3.12, PostgreSQL, Redis가 필요합니다.

```bash
pip install -r requirements.txt

# 환경변수 (아래 표 참고)
export DATABASE_URL=postgresql+psycopg://pixlate:pixlate_dev_pw@localhost:5432/pixlate
export CELERY_BROKER_URL=redis://localhost:6379/0
export CELERY_RESULT_BACKEND=redis://localhost:6379/1

# DB 스키마 + 시드
alembic upgrade head
psql "postgresql://pixlate:pixlate_dev_pw@localhost:5432/pixlate" -f db/seed.sql

# API 서버 → http://localhost:8000/docs
uvicorn app.main:app --reload

# 워커 (큐별로 따로 실행)
celery -A app.celery_app worker -Q ocr -n ocr@%h
celery -A app.celery_app worker -Q cpu -n cpu@%h
celery -A app.celery_app worker -Q gpu -n gpu@%h

# DB 기준 작업 복구(큐 유실·권한 만료·채택 유실) — 하나만 일한다(advisory lock)
python -m app.recovery --interval 60

# 실행·통합 시험(격리 DB를 만들고 지운다. 운영 DB 금지)
PIXLATE_TEST_DATABASE_URL=postgresql+psycopg://<user>:<pw>@localhost:5432/postgres python -m pytest tests/test_exec_*.py
```

### 환경변수

| 이름 | 기본값 | 설명 |
| --- | --- | --- |
| `DATABASE_URL` | `postgresql+psycopg://pixlate:...@pixlate-db:5432/pixlate` | PostgreSQL 접속 정보 |
| `CELERY_BROKER_URL` | `redis://pixlate-redis:6379/0` | Celery 브로커 |
| `CELERY_RESULT_BACKEND` | `redis://pixlate-redis:6379/1` | Celery 결과 저장소 |
| `S3_BUCKET` | `pixlate-storage-2026` | 이미지·산출물 버킷 |
| `AWS_REGION` | `ap-northeast-2` | S3 리전 |
| `S3_PRESIGN_TTL` | `300` | presigned URL 유효 시간(초) |
| `FRONTEND_ORIGINS` | `*` | CORS 허용 오리진 (콤마 구분) |

> S3 인증은 EC2 IAM 역할을 사용합니다. 로컬에서는 AWS 자격 증명이 따로 필요합니다. `.env`와 키는 커밋하지 않습니다.

## 빠른 시작 (AI)

```bash
pip install -r pipeline/requirements.txt
python -m pytest tests/test_pipeline_*.py
python -m pipeline.run --help
```

단계별 실행·샘플·환경 구분은 [docs/ai/dev.md](docs/ai/dev.md), GPU 컨테이너 빌드·배포·SSH 접속은 [gpu/README.md](gpu/README.md)를 참고하세요.

## 현재 상태

- [x] API 46개 (9월 MVP) — 대부분 실제 DB 연결 완료
- [x] Redis + Celery 비동기 뼈대, 큐 3분할(`ocr` / `cpu` / `gpu`)
- [x] S3 업로드 (원본 이미지 · 브랜드 로고 · 렌더 결과)
- [x] 미리보기·N6 공통 FE 렌더 호출 연결 (`app/html_render.py` · `app/render_input.py`, #151 반영 코드 기준)
- [x] 실행·시도·인계·채택·재시도·복구 기반(migrations 0008, `app/execution.py`, `app/recovery.py`)
- [x] ①②③ `analyze()` 워커 연결(ocr 워커 이미지에 PaddleOCR 설치 필요)
- [ ] ③-1·③-1′ A안 운영 어댑터(AI) · ⑧ 번역(AI)
- [ ] GPU 제어 API HTTP 바인딩 후 학교 GPU 배포(지금은 GPU 워커가 DB에 직접 접속해야 동작)
- [x] 승인된 역할별 스타일 기본값으로 렌더 입력 구성 (`resolve_block` 연결, 코드 확인 기준)

## 참고 문서

- 요구사항정의서 · API 설계 Inventory v3.4.2 · ERD — TODO: 노션 링크
