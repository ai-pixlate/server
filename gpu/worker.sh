#!/usr/bin/env bash
# 학교 GPU pod 의 큐 워커 관리: bash /data/pixlate/worker.sh <gpu|ocr> <start|stop|status>
#
# - EC2 Redis 의 gpu 큐(인페인팅)·ocr 큐(분석)를 소비한다. 프로세스 하나는 --pool=solo --concurrency=1(prefork 금지 — CUDA 는
#   fork 뒤에 쓸 수 없다).
# - 동시 처리 수 = 같은 큐의 프로세스 수: /data/pixlate/<큐>.instances (1~4 한 숫자, 파일이 없으면 1). 프로세스마다 모델을 따로
#   올리므로 GPU 메모리를 그만큼 더 쓴다(한 벌 gpu·ocr 약 4.6GiB — T4 15GiB 측정). 값은 GPU 여유를 확인하고 담당자가 정한다.
#   1번 프로세스: 노드 <큐>@%h · pid <큐>.pid · 로그 /data/<큐>-worker.log(지금까지와 같다).
#   k번(2~4): 노드 <큐>k@%h · pid <큐>-k.pid · 로그 /data/<큐>-worker-k.log.
#   1번의 ready 는 호출자(AWS gpu-env.sh)가 로그에서 확인한다. 2번부터는 이 스크립트가 시작 뒤 ready 를 기다리고, 하나라도
#   확인하지 못하면 실패로 끝낸다(이미 띄운 프로세스는 그대로 둔다 — 작업을 받았을 수 있어 끊지 않고 호출자 · 사람이 판단).
# - 두 워커 모두 GPU 로만 돈다. 시작할 때 venv 의 CUDA 사용 가능 여부를 확인하고, 안 되면 시작하지 않는다.
# - 게이트 파일(/data/pixlate/<큐>.enabled)이 없으면 시작하지 않는다. pod 재시작·재접속만으로 소비가 시작되지 않게 하고,
#   검증이 끝난 뒤 담당자가 게이트를 만들어 시작한다.
# - /data/server 코드가 /data/pixlate/release.sha 와 같을 때만 시작한다.
# - 표준 출력·오류는 로그 정제 래퍼(redact_run.py)를 거쳐서만 로그 파일에 쓴다. 연결 주소·비밀 원문은 파일에 남지 않는다.
# - stop 은 그 큐의 모든 프로세스에 TERM 으로 웜 종료(처리 중인 작업은 끝까지)를 보내고 모두 끝날 때까지 기다린다.
#   강제 종료(-9)는 하지 않는다.
# 비밀 값은 이 파일에 없다. set -x 를 쓰지 않는다.
set -euo pipefail
umask 077

Q=${1:-}; CMD=${2:-}
BASE=${PIXLATE_WORKER_BASE:-/data/pixlate}
SRC=${PIXLATE_WORKER_SRC:-/data/server}
ENV=${PIXLATE_WORKER_ENV:-/data/server.env}   # 브로커·결과 저장소·DB·S3 자격(승인된 방식) — root 600
GEMINI_ENV=$BASE/worker-gemini.env     # GEMINI_API_KEY 한 줄 — ocr 워커에만 연결 — root 600
WRAP=$BASE/bin/redact_run.py
RELEASE=$BASE/release.sha
LOGDIR=${PIXLATE_WORKER_LOGDIR:-/data}
READY_WAIT=${PIXLATE_WORKER_READY_WAIT:-120}   # 2번부터의 프로세스 ready 를 기다리는 한도(초)

case "$Q" in
  gpu) PY=${PIXLATE_WORKER_PY_GPU:-/data/venv/bin/python} ;;   # torch 는 /opt/venv 를 .pth 로 공유
  ocr) PY=${PIXLATE_WORKER_PY_OCR:-/data/venv-ocr-gpu/bin/python} ;;   # PaddleOCR GPU(paddlepaddle-gpu, CUDA 12.6) 전용 venv. gpu venv 와 섞지 않는다
  *) echo "usage: $0 <gpu|ocr> <start|stop|status>" >&2; exit 2 ;;
esac
LOG=$LOGDIR/$Q-worker.log
GATE=$BASE/$Q.enabled
PIDF=$BASE/$Q.pid
INSTF=$BASE/$Q.instances

die() { echo "[worker:$Q] 중단: $*" >&2; exit 1; }
has_key() { grep -qE "^(export )?$1=." "$2"; }
pidf() { if [ "$1" = 1 ]; then echo "$PIDF"; else echo "$BASE/$Q-$1.pid"; fi; }
logf() { if [ "$1" = 1 ]; then echo "$LOG"; else echo "$LOGDIR/$Q-worker-$1.log"; fi; }
node() { if [ "$1" = 1 ]; then echo "$Q@%h"; else echo "$Q$1@%h"; fi; }
alive_k() { local f; f=$(pidf "$1"); [ -f "$f" ] && kill -0 "$(cat "$f")" 2>/dev/null; }
# pid 파일이 있는 번호들(1 은 항상 먼저). 프로세스 수 설정을 줄인 뒤에도 남은 프로세스를 놓치지 않게 파일 기준으로 찾는다
known() {
  local f k; echo 1
  for f in "$BASE/$Q"-[0-9]*.pid; do
    [ -e "$f" ] || continue
    k=${f##*/$Q-}; k=${k%.pid}
    if [[ $k =~ ^[0-9]+$ ]]; then echo "$k"; fi
  done
  return 0
}
alive_any() { local k; for k in $(known); do alive_k "$k" && return 0; done; return 1; }
# 프로세스 수 설정. 파일이 없으면 1, 형식이 틀리면 실패(시작하지 않는다)
instances() {
  local n=1
  if [ -e "$INSTF" ]; then n=$(tr -d ' \r\n' < "$INSTF" 2>/dev/null) || return 1; fi
  [[ $n =~ ^[1-4]$ ]] || return 1
  echo "$n"
}

case "$CMD" in
  start)
    [ -f "$GATE" ] || die "게이트 파일 없음($GATE) — 소비 재개 결정 전에는 시작하지 않는다"
    N=$(instances) || die "프로세스 수 설정($INSTF)은 1~4 한 숫자여야 한다"
    alive_any && die "이미 실행 중"
    if pgrep -f "celery -A app.celery_app[: ].*worker -Q $Q( |$)" >/dev/null; then
      die "관리 밖의 $Q 워커가 떠 있다(기존 nohup 워커 등). 먼저 웜 종료한다"
    fi
    [ -r "$WRAP" ] || die "로그 래퍼 없음"
    [ -x "$PY" ] || die "venv 없음($PY)"
    # 인페인팅·OCR 은 GPU 로만 돈다(2026-10-19 결정) — GPU 를 쓸 수 없으면 CPU 로 시작하지 않는다
    if [ "$Q" = ocr ]; then
      "$PY" -c "import paddle,sys; sys.exit(0 if paddle.device.is_compiled_with_cuda() and paddle.device.cuda.device_count() > 0 else 1)" >/dev/null 2>&1 \
        || die "OCR GPU 사용 불가(paddle CUDA 빌드·GPU 확인 실패) — CPU 로 시작하지 않는다"
    else
      "$PY" -c "import torch,sys; sys.exit(0 if torch.cuda.is_available() else 1)" >/dev/null 2>&1 \
        || die "인페인팅 GPU 사용 불가(torch CUDA 확인 실패) — CPU 로 시작하지 않는다"
    fi
    want=$(tr -d ' \r\n' < "$RELEASE" 2>/dev/null || true); have=$(git -C "$SRC" rev-parse HEAD)
    [ -n "$want" ] && [ "$have" = "$want" ] || die "코드($SRC)가 배포 SHA 와 다르다"
    [ -z "$(git -C "$SRC" status --porcelain --untracked-files=no)" ] || die "코드에 커밋되지 않은 변경이 있다"
    for k in CELERY_BROKER_URL CELERY_RESULT_BACKEND DATABASE_URL; do has_key "$k" "$ENV" || die "$k 없음"; done
    if [ "$Q" = ocr ]; then
      for l in libgomp.so.1 libGL.so.1 libglib-2.0.so.0; do
        ldconfig -p | grep -q "$l" || die "OCR 런타임 라이브러리 $l 없음(이미지 재빌드 전 pod 재시작 시 사라진다)"
      done
      [ "$(stat -c '%U %a' "$GEMINI_ENV" 2>/dev/null)" = "root 600" ] || die "워커 Gemini 환경 파일 소유자·권한(root 600)"
      [ "$(grep -cE '^[A-Za-z_][A-Za-z0-9_]*=' "$GEMINI_ENV")" = 1 ] && has_key GEMINI_API_KEY "$GEMINI_ENV" \
        || die "워커 Gemini 환경 파일은 비어 있지 않은 GEMINI_API_KEY 한 줄이어야 한다"
    fi
    declare -A OFF
    for k in $(seq 1 "$N"); do
      lf=$(logf "$k")
      OFF[$k]=0; [ -e "$lf" ] && OFF[$k]=$(stat -c %s "$lf")
      (
        cd "$SRC"
        set -a; . "$ENV"; [ "$Q" = ocr ] && . "$GEMINI_ENV"; set +a
        setsid nohup "$PY" "$WRAP" -- "$PY" -m celery -A app.celery_app:celery_app worker -Q "$Q" \
          --pool=solo --concurrency=1 -n "$(node "$k")" --loglevel=info >> "$lf" 2>&1 < /dev/null &
        echo $! > "$(pidf "$k")"
      )
      echo "[worker:$Q] 시작(pid $(cat "$(pidf "$k")"), 로그 $lf)"
    done
    # 2번부터: 이번 기동의 ready(시작 직전 로그 크기 이후 "<큐>k@… ready.")를 기다린다
    for k in $(seq 2 "$N"); do
      lf=$(logf "$k"); ok=0
      for ((i = 0; i < READY_WAIT; i += 2)); do
        # grep -q 를 쓰지 않는다 — 일찍 끝나면 tail 이 SIGPIPE 로 끝나 pipefail 아래에서 찾았어도 실패가 된다
        if [ -e "$lf" ] && tail -c +$((OFF[$k] + 1)) "$lf" | grep "$Q$k@[^ ]* ready\." >/dev/null; then ok=1; break; fi
        alive_k "$k" || die "$Q$k 프로세스가 떴다가 종료됨(로그 $lf) — 나머지 프로세스는 그대로 둔다"
        sleep 2
      done
      [ "$ok" = 1 ] || die "$Q$k ready 미확인(${READY_WAIT}초) — 프로세스는 그대로 둔다"
      echo "[worker:$Q] $Q$k ready"
    done
    [ "$N" = 1 ] || echo "[worker:$Q] 프로세스 $N개"
    ;;
  stop)
    alive_any || { echo "[worker:$Q] 실행 중 아님"; for k in $(known); do rm -f "$(pidf "$k")"; done; exit 0; }
    for k in $(known); do if alive_k "$k"; then kill -TERM "$(cat "$(pidf "$k")")"; fi; done   # 래퍼 → celery 웜 종료
    for _ in $(seq 1 3600); do alive_any || break; sleep 1; done
    alive_any && die "3600초 안에 끝나지 않았다(강제 종료 여부는 담당자 판단)"
    for k in $(known); do rm -f "$(pidf "$k")"; done
    echo "[worker:$Q] 정지"
    ;;
  status)
    if alive_k 1; then echo "running pid=$(cat "$PIDF")"; else echo stopped; fi
    echo "gate=$([ -f "$GATE" ] && echo on || echo off) release=$(cat "$RELEASE" 2>/dev/null | cut -c1-12) code=$(git -C "$SRC" rev-parse --short=12 HEAD)"
    n=$(instances 2>/dev/null || echo "형식 오류")
    extra=""
    for k in $(known); do [ "$k" = 1 ] && continue; if alive_k "$k"; then extra+=" $Q$k=running"; else extra+=" $Q$k=stopped"; fi; done
    [ "$n" = 1 ] && [ -z "$extra" ] || echo "instances=$n${extra}"
    ;;
  *) echo "usage: $0 <gpu|ocr> <start|stop|status>" >&2; exit 2 ;;
esac
