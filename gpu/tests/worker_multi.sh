#!/usr/bin/env bash
# gpu/worker.sh 프로세스 여러 개(<큐>.instances) 시험 — 가짜 python(celery 흉내)으로 시작 · 상태 · 정지만 본다. GPU · Redis · DB 없음.
#   bash gpu/tests/worker_multi.sh            # 일회용 컨테이너(pgrep · git · setsid 가 있는 이미지) 안에서 실행
# 이미지는 WORKER_TEST_IMAGE(기본 mcr.microsoft.com/playwright/python:v1.65.2-noble — 이미 받아 둔 것). 네트워크를 쓰지 않는다.
set -uo pipefail
here=$(cd "$(dirname "$0")" && pwd)
if [ "${1:-}" != --inner ]; then
  src=$(dirname "$here")
  if command -v cygpath >/dev/null 2>&1; then src=$(cygpath -w "$src"); export MSYS_NO_PATHCONV=1; fi
  exec docker run --rm --network none --entrypoint bash -v "$src:/gpu:ro" "${WORKER_TEST_IMAGE:-mcr.microsoft.com/playwright/python:v1.65.2-noble}" \
    /gpu/tests/worker_multi.sh --inner
fi

# ---- 컨테이너 안 ----------------------------------------------------------------------------------------------
W=/gpu/worker.sh
T=/tmp/wt; rm -rf "$T"; mkdir -p "$T/base/bin" "$T/logs" "$T/bin"
export PIXLATE_WORKER_BASE=$T/base PIXLATE_WORKER_SRC=$T/src PIXLATE_WORKER_ENV=$T/server.env PIXLATE_WORKER_LOGDIR=$T/logs
export PIXLATE_WORKER_PY_GPU=$T/bin/fakepy PIXLATE_WORKER_PY_OCR=$T/bin/fakepy PIXLATE_WORKER_READY_WAIT=20
B=$T/base
# 가짜 python: -c(장치 확인)는 성공. 그 밖은 「래퍼 -- python -m celery … -n 이름 …」 으로 보고 ready 를 찍고 TERM 에 웜 종료한다.
# FAIL_NODE 와 노드 접두가 같으면 ready 전에 종료(시작 실패 흉내)
cat > "$T/bin/fakepy" <<'PY'
#!/usr/bin/env bash
[ "${1:-}" = -c ] && exit 0
name=; prev=
for a in "$@"; do [ "$prev" = -n ] && name=$a; prev=$a; done
name=${name/\%h/$(hostname)}
[ -n "${FAIL_NODE:-}" ] && [ "${name%%@*}" = "$FAIL_NODE" ] && { echo "boom $name"; exit 3; }
trap 'echo "$name: warm shutdown"; exit 0' TERM
sleep 1; echo "[INFO] $name ready."
while :; do sleep 1 & wait $!; done
PY
chmod +x "$T/bin/fakepy"
printf '#!/usr/bin/env bash\necho "libgomp.so.1 libGL.so.1 libglib-2.0.so.0"\n' > "$T/bin/ldconfig"; chmod +x "$T/bin/ldconfig"
export PATH=$T/bin:$PATH
touch "$B/bin/redact_run.py"
printf 'CELERY_BROKER_URL=redis://x\nCELERY_RESULT_BACKEND=redis://x\nDATABASE_URL=postgresql://x\n' > "$T/server.env"
echo 'GEMINI_API_KEY=FAKE' > "$B/worker-gemini.env"; chmod 600 "$B/worker-gemini.env"
git init -q "$T/src" && git -C "$T/src" -c user.email=t@t -c user.name=t commit -q --allow-empty -m x
git -C "$T/src" rev-parse HEAD > "$B/release.sha"

PASS=0; FAIL=0
ok() { if ( eval "$2" ); then echo "  PASS $1"; PASS=$((PASS+1)); else echo "  FAIL $1"; FAIL=$((FAIL+1)); fi; }
cnt() { pgrep -fc "celery -A app.celery_app[: ].*worker -Q $1( |\$)" || true; }   # gpu-env.sh proc_count 와 같은 식
run() { bash "$W" "$@" > "$T/out" 2>&1; echo $? > "$T/rc"; }
rc() { cat "$T/rc"; }

echo "== 1. 설정 없음 → 지금과 같은 1개"
touch "$B/gpu.enabled"
run gpu start
ok "exit 0 · 프로세스 1 · pid 파일 1 · 지금과 같은 시작 줄" '[ $(rc) = 0 ] && [ $(cnt gpu) -ge 1 ] && [ -f $B/gpu.pid ] && ! ls $B/gpu-*.pid >/dev/null 2>&1 && grep -q "^\[worker:gpu\] 시작(pid [0-9]*, 로그 $T/logs/gpu-worker.log)$" $T/out'
sleep 2; ok "ready 는 1번 로그에 gpu@" 'grep -q "gpu@[^ ]* ready\." $T/logs/gpu-worker.log'
run gpu status
ok "status 두 줄(형식 그대로)" '[ $(wc -l < $T/out) = 2 ] && head -1 $T/out | grep -q "^running pid=" && sed -n 2p $T/out | grep -q "^gate=on "'
run gpu start
ok "실행 중에 다시 start → 실패" '[ $(rc) = 1 ] && grep -q "이미 실행 중" $T/out'
run gpu stop
ok "stop → 0 · 프로세스 0 · pid 파일 없음" '[ $(rc) = 0 ] && [ $(cnt gpu) = 0 ] && [ ! -e $B/gpu.pid ] && grep -q "^\[worker:gpu\] 정지$" $T/out'

echo "== 2. ocr 3개"
echo 3 > "$B/ocr.instances"; touch "$B/ocr.enabled"
run ocr start
ok "exit 0 · 시작 줄 3 · ocr2 · ocr3 ready 확인" '[ $(rc) = 0 ] && [ $(grep -c "^\[worker:ocr\] 시작(pid" $T/out) = 3 ] && grep -q "ocr2 ready" $T/out && grep -q "ocr3 ready" $T/out && grep -q "프로세스 3개" $T/out'
ok "pid 파일 3 · 로그 3(노드 이름 ocr@ · ocr2@ · ocr3@)" '[ -f $B/ocr.pid ] && [ -f $B/ocr-2.pid ] && [ -f $B/ocr-3.pid ] && grep -q "ocr@" $T/logs/ocr-worker.log && grep -q "ocr2@" $T/logs/ocr-worker-2.log && grep -q "ocr3@" $T/logs/ocr-worker-3.log'
ok "gpu-env 식 프로세스 수 ≥ 3(0 / 1 이상 판정과 맞음)" '[ $(cnt ocr) -ge 3 ]'
run ocr status
ok "status: 첫 두 줄 형식 그대로 + instances 줄" 'head -1 $T/out | grep -q "^running pid=" && sed -n 2p $T/out | grep -q "^gate=on " && sed -n 3p $T/out | grep -qx "instances=3 ocr2=running ocr3=running"'
echo 1 > "$B/ocr.instances"
run ocr stop
ok "설정을 1로 줄인 뒤에도 stop 은 셋 다 웜 종료 · pid 파일 정리" '[ $(rc) = 0 ] && [ $(cnt ocr) = 0 ] && ! ls $B/ocr*.pid >/dev/null 2>&1 && grep -q "ocr2@[^ ]*: warm shutdown" $T/logs/ocr-worker-2.log'

echo "== 3. 잘못된 설정"
for bad in 0 5 x "2 3"; do
  printf '%s\n' "$bad" > "$B/ocr.instances"; run ocr start
  ok "instances='$bad' → 실패 · 아무것도 안 띄움" '[ $(rc) = 1 ] && grep -q "1~4" $T/out && [ $(cnt ocr) = 0 ] && ! ls $B/ocr*.pid >/dev/null 2>&1'
done

echo "== 4. 추가 프로세스 하나가 시작 실패"
echo 3 > "$B/ocr.instances"
FAIL_NODE=ocr2 run ocr start
ok "exit 1 · 원인 표시 · 나머지는 끊지 않고 그대로(1 · 3번 실행 중)" '[ $(rc) = 1 ] && grep -q "ocr2 프로세스가 떴다가 종료됨" $T/out && kill -0 $(cat $B/ocr.pid) && kill -0 $(cat $B/ocr-3.pid)'
run ocr status
ok "status 에 ocr2=stopped" 'grep -q "ocr2=stopped" $T/out && grep -q "ocr3=running" $T/out'
run ocr stop
ok "stop 이 남은 프로세스를 모두 정리" '[ $(rc) = 0 ] && [ $(cnt ocr) = 0 ] && ! ls $B/ocr*.pid >/dev/null 2>&1'

echo "== 5. 게이트 · 관리 밖 워커"
rm -f "$B/gpu.enabled"; run gpu start
ok "게이트 없음 → 실패" '[ $(rc) = 1 ] && grep -q "게이트 파일 없음" $T/out && [ $(cnt gpu) = 0 ]'
touch "$B/gpu.enabled"
( exec -a "celery -A app.celery_app:celery_app worker -Q gpu --pool=solo" sleep 30 ) & stray=$!
sleep 0.5; run gpu start
ok "관리 밖 gpu 워커가 있으면 실패" '[ $(rc) = 1 ] && grep -q "관리 밖의 gpu 워커" $T/out'
kill $stray 2>/dev/null; wait $stray 2>/dev/null

echo "RESULT pass=$PASS fail=$FAIL"
[ "$FAIL" = 0 ]
