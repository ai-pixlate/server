"""Celery 앱 설정.

broker·backend는 Redis. 환경변수로 주입하며 기본값은 docker 네트워크상의
pixlate-redis 컨테이너. 태스크는 app.tasks 에서 자동 로드(include).

워커 큐 3분할(목표 아키텍처): 자원 종류별로 큐를 나눠 워커를 따로 띄운다.
  - ocr : N2 ①②③ 분석(PaddleOCR·VLM)          → run_analyze
  - gpu : N4 ⑥ 인페인팅(LaMa, 학교 GPU)         → run_inpaint
  - cpu : ③-1·④⑤⑦⑧·미리보기·N6 렌더·원격 인계 채택 → run_judge, run_label, run_logo, run_style, run_translate,
          run_preview, run_text_check, run_translation_review, run_render, run_aplus_stage, run_aplus_render,
          run_aplus_slot_check, run_adopt
  - cutout : A+ 이미지 칸 누끼(rembg · birefnet-general, 누끼 워커 동시 1) → run_aplus_cutout
             생산 쪽 전환 스위치(PIXLATE_APLUS_CUTOUT_QUEUE=1 — app.execution.task_for)가 켜졌을 때만 이 큐로 보낸다.
             꺼져 있으면 누끼도 cpu 의 run_aplus_stage 가 실행한다(되돌림 경로).
메시지는 시도 id만 담는다(app.execution.dispatch). 라우팅은 task_routes 로 처리한다.

gpu 큐는 EC2가 아니라 학교 GPU 워커가 EC2 Redis로 접속해 소비한다. 학교 서버는
점검·재시작을 우리가 통제할 수 없으므로, 워커가 처리 도중 죽어도 작업이 큐로
돌아오게 acks_late 로 둔다(gpu/worker-test T3 결과). 같은 작업이 두 번 실행될 수
있으므로 실행 여부는 DB 실행 권한(lease)으로 정한다 — 같은 시도는 한 소유자만 실행한다(app.execution.acquire).

broker/backend 주소·비밀번호는 코드에 두지 않고 CELERY_BROKER_URL /
CELERY_RESULT_BACKEND 로만 받는다. 기본값은 EC2 docker 네트워크 내부 개발용이며,
학교 GPU에서는 해석되지 않으므로 반드시 환경변수로 EC2 도달 주소를 넣는다.
"""
import os

from celery import Celery
from kombu import Queue

BROKER_URL = os.getenv("CELERY_BROKER_URL", "redis://pixlate-redis:6379/0")
RESULT_BACKEND = os.getenv("CELERY_RESULT_BACKEND", "redis://pixlate-redis:6379/1")

# 완료 신호(ack) 없이 이 시간이 지나면 Redis가 작업을 다른 워커에게 다시 준다.
# 모든 큐에 공통 적용되므로 **가장 긴 태스크보다 길어야** 한다. 짧으면 아직 처리 중인
# 메시지가 재전달된다. 중복 실행은 DB 실행 권한(lease)이 막지만 불필요한 재전달을 줄이려면 충분히 길게 둔다.
# 실제 OCR은 긴 원본을 타일로 나눠 처리해 수 분이 걸릴 수 있어 Celery 기본값 3600초.
#
# 대가: 워커 전체가 처리 도중 죽으면 그 작업은 이 시간이 지나야 다시 전달된다.
# 로컬 실측(celery 5.6.3, kill 후 새 워커 기동): 10·45초 → 93초, 150초 → 192초.
# 약 90초 이하는 바닥 시간이 있고, 그보다 크면 대략 이 값 + 40초가 걸린다.
# 멈춘 작업 감지·유실 복구는 재전달이 아니라 DB 기준 복구 프로세스가 맡는다(app.recovery).
# 값을 바꿀 때는 API·EC2 워커·GPU 워커가 같은 값을 쓰게 한다.
VISIBILITY_TIMEOUT = int(os.getenv("CELERY_VISIBILITY_TIMEOUT", "3600"))

# 브로커(kombu redis) 소켓 읽기 시간 제한(초). kombu 기본값은 제한 없음(None)이라, 연결이 응답 없이 끊기면
# 재연결 정리 단계(Channel.close → BRPOP 응답 읽기)에서 워커가 무기한 멈출 수 있다(2026-10-22 학교 워커 정지,
# 격리 재현으로 확인). 제한이 있으면 그 읽기가 예외로 끝나 기존 재연결·재시도 경로로 넘어간다.
# BRPOP 은 1초마다 응답하므로 평소 대기에는 걸리지 않게 충분히 길게 둔다. 전체 복구 시간을 보장하는 값은 아니다.
# 연결 제한·keepalive·결과 저장소 설정은 바꾸지 않는다. 값을 바꿀 때는 API·EC2 워커·GPU 워커가 같은 값을 쓰게 한다.
BROKER_SOCKET_TIMEOUT = float(os.getenv("CELERY_BROKER_SOCKET_TIMEOUT", "30"))

from celery.signals import worker_init, worker_process_init  # noqa: E402


@worker_process_init.connect
def _fresh_db_pool(**_kw):
    """prefork 자식은 부모의 DB 연결 풀을 복제해 받는다. 같은 소켓을 두 프로세스가 쓰지 않게 자식은 빈 풀로 시작한다
    (close=False — 부모 쪽 연결은 닫지 않는다). 아래 공급자 설치보다 먼저 연결한다(자식에서 DB 를 쓰기 전에).
    solo 워커에서는 불리지 않는다."""
    from app import db

    db.engine.dispose(close=False)


@worker_init.connect
@worker_process_init.connect
def _install_check_providers(**_kw):
    """규칙 검사 공급자(A1 · M3) — API 와 같은 함수 · 같은 공급자. PIXLATE_ACTIVE_CHECKS=rule 일 때만(기본 꺼짐)."""
    from app.text_check_supply import install_from_env

    install_from_env()


celery_app = Celery(
    "pixlate",
    broker=BROKER_URL,
    backend=RESULT_BACKEND,
    include=["app.tasks"],
)

celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    timezone="UTC",
    task_track_started=True,
    # 큐 5분할 + 태스크→큐 라우팅. adopt = 원격 인계 검증·채택만(병렬화 B — cpu 큐 대기 뒤에 서지 않게).
    # cutout = A+ 누끼 전용(모델 메모리가 커서 cpu 워커와 따로 · 동시 1 — README 7.9 ② 「A+ BE 실행 배치」)
    task_default_queue="cpu",
    task_queues=(
        Queue("ocr"),
        Queue("cpu"),
        Queue("gpu"),
        Queue("adopt"),
        Queue("cutout"),
    ),
    task_routes={
        "app.tasks.run_analyze": {"queue": "ocr"},
        "app.tasks.run_inpaint": {"queue": "gpu"},
        "app.tasks.run_judge": {"queue": "cpu"},
        "app.tasks.run_label": {"queue": "cpu"},
        "app.tasks.run_logo": {"queue": "cpu"},
        "app.tasks.run_style": {"queue": "cpu"},
        "app.tasks.run_translate": {"queue": "cpu"},
        "app.tasks.run_preview": {"queue": "cpu"},
        "app.tasks.run_text_check": {"queue": "cpu"},
        "app.tasks.run_translation_review": {"queue": "cpu"},
        "app.tasks.run_render": {"queue": "cpu"},
        "app.tasks.run_aplus_stage": {"queue": "cpu"},  # A+ 생성 단계(README 7.9 ② 「A+ BE 실행 배치」) — 누끼는 스위치가 꺼졌을 때만
        "app.tasks.run_aplus_cutout": {"queue": "cutout"},  # A+ 누끼+결과 판 — 누끼 워커(rembg 이미지 · 가중치 읽기 전용 · 동시 1)
        # A+ 모듈 측정 — 원본 미리보기 · N6 렌더(run_preview · run_render)와 같은 큐: 서버 Chromium · 글꼴 고정본이 있는 worker-cpu(--pool=solo)
        "app.tasks.run_aplus_render": {"queue": "cpu"},
        "app.tasks.run_aplus_slot_check": {"queue": "cpu"},  # A+ 슬롯 규칙 검사 — 원본 규칙 검사(run_text_check)와 같은 큐 · 모델 호출 없음
        "app.tasks.run_adopt": {"queue": "adopt"},
    },
    # 워커가 처리 도중 죽어도 작업이 사라지지 않게: 끝난 뒤에 ack, 워커 유실 시 재큐잉
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    # acks_late 에서 미리 여러 건을 가져가 두면 워커가 죽을 때 그만큼 재처리가 늦어진다
    worker_prefetch_multiplier=1,
    broker_transport_options={"visibility_timeout": VISIBILITY_TIMEOUT, "socket_timeout": BROKER_SOCKET_TIMEOUT},
)
