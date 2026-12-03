"""Pixlate API — FastAPI 서버.

규격서(pixlate_db_docs v3.4.2)의 🟢9월 MVP 오퍼레이션을 실제 DB/S3/Celery로 구현.
Swagger UI: /docs · ReDoc: /redoc · OpenAPI JSON: /openapi.json
경로 접두어는 servers(/v1)에만 붙인다(규격서 03_API_Inventory).
에러 응답은 전부 계약 Error {"error": {"code", "message", "retryable", "details", "traceId"}} 형식으로 표준화(app.errors).
"""
import os

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.errors import install_error_handlers
from app.routers import (
    aplus,
    auth,
    auth_social,
    brands,
    cfm,
    finalize,
    jobs,
    library,
    master,
    sections,
    source_images,
)

API_PREFIX = "/v1"

tags_metadata = [
    {"name": "Auth", "description": "인증/셀러 — 로그인·토큰·동의 (AUTH-01~05)"},
    {"name": "Brands", "description": "브랜드/로고 (BRD-01~07)"},
    {"name": "Master", "description": "마스터 데이터 — 국가·언어·규제분류·카테고리·규격 (MST-01~07)"},
    {"name": "Jobs", "description": "작업 생성·조회·취소·큐·재시도·중단·분석 (JOB-02~07, ANL-01)"},
    {"name": "SourceImages", "description": "원본 이미지 업로드·목록·재정렬·삭제 (SRC-01~04)"},
    {"name": "Sections", "description": "섹션 목록·상세·제외·진행 (SEC-01~04)"},
    {"name": "Inpaint", "description": "인페인팅 결과 조회 (INP-01)"},
    {"name": "Review", "description": "검수 — 텍스트 블록·수정·프리뷰·확정 (CFM-01~04)"},
    {"name": "Finalize", "description": "최종 산출물 — 렌더·검증·묶음·다운로드·저장 (FIN-01~06)"},
    {"name": "Library", "description": "보관함 카드 목록 (LIB-01)"},
]

app = FastAPI(
    title="Pixlate API",
    version="3.4.2",
    description=(
        "AI 상세페이지 로컬라이제이션 서비스 Pixlate의 백엔드 API.\n\n"
        "규격서 v3.4.2의 🟢9월 MVP 엔드포인트를 실제 DB(PostgreSQL)·S3·Celery로 구현. "
        "인증은 Bearer JWT(간이). 에러는 `{\"error\": {\"code\", \"message\"}}` 형식."
    ),
    openapi_tags=tags_metadata,
)

install_error_handlers(app)

# 규칙 검사 공급자(A1 · M3) — PIXLATE_ACTIVE_CHECKS=rule 일 때만 등록(기본 꺼짐). 워커도 같은 함수로 같은 공급자를 등록한다
from app.text_check_supply import install_from_env as _install_check_providers  # noqa: E402

_install_check_providers()

# CORS — FE(다른 오리진)에서 호출 허용.
# 환경변수 FRONTEND_ORIGINS(콤마 구분)로 제한 가능. 기본은 전체 허용(테스트용).
_origins = os.getenv("FRONTEND_ORIGINS", "*").split(",")
_origins = [o.strip() for o in _origins if o.strip()]
_allow_credentials = _origins != ["*"]  # 쿠키(refresh) 사용 시엔 특정 오리진 지정 필요
app.add_middleware(
    CORSMiddleware,
    allow_origins=_origins,
    allow_credentials=_allow_credentials,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["Idempotent-Replayed"],  # 저장 재전송 표시(계약 blockPatch 「저장 공통」) — 교차 출처에서도 읽히게
)


@app.get("/", tags=["Health"], summary="루트 — 서버 동작 확인")
def root():
    return {"service": "pixlate-api", "status": "running", "docs": "/docs", "apiPrefix": API_PREFIX}


@app.get("/health", tags=["Health"], summary="헬스 체크")
def health():
    return {"status": "ok"}


# 도메인별 라우터 등록 (모두 /v1 접두어)
for module in (auth, auth_social, brands, master, jobs, source_images, sections, cfm, aplus, finalize, library):
    app.include_router(module.router, prefix=API_PREFIX)
