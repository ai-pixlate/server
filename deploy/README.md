# EC2 배포 (백엔드)

> **운영 대상 주의 — 2026-11-30 기록 기준**
> 학교 GPU 환경은 폐기됐고 현재 GPU 호스트는 AWS에서 dev·운영이 공유한다. 아래 학교 GPU 주소 체계·`/data` 경로·보안 그룹·기동 명령은 과거 환경 설명이며 현재 서버에 그대로 적용하지 않는다.
> develop의 adopt 큐 분리(#167), 상태·타이머(#157), 첫 다운로드 POST(#160), N6 복귀(#169)는 병합됐지만 1.2.0 서버 적용은 아직 보류 중이다. 현재 후보는 DB 0017→0018과 앱·GPU 코드의 일치가 필요하며, 두 타이머는 배포 전에 명시적으로 0으로 설정해야 한다.
> 새 유입 차단과 배출(drain), 실제 호스트 경로, GPU 기동 여유, 앱·DB·GPU 복귀 조합을 확인한 실행안이 필요하다. 아래 롤백 절을 현재 서버용 검증 완료 절차로 사용하지 않는다. 이 주의문은 운영 서버 변경을 승인하지 않는다.

AWS에 올라가 있는 백엔드 구성과 배포·점검 방법입니다. 2026-10-12 기준입니다.

주소·계정 ID·비밀번호·버킷 이름은 이 레포에 두지 않습니다. 팀 공유 문서에서 확인합니다.

## 구성

```
사용자 ─ ALB(pixlate-alb, HTTP:80) ─ 대상 그룹 Pixlate-tg(HTTP:8000, /health)
                                        │
                                   EC2 pixate-server (t3.micro, 탄력적 IP)
                                   ├ pixlate-api          (8000)
                                   ├ pixlate-redis        (6379, 비밀번호)
                                   ├ pixlate-worker-cpu   (cpu 큐)
                                   ├ pixlate-worker-adopt (adopt 큐 — 원격 인계 검증·채택 run_adopt 만)
                                   └ pixlate-recovery     (DB 기준 작업 복구)
                                        │
                     RDS pixlate-db (PostgreSQL 16) · S3 · ECR pixlate-api

학교 GPU pod(KubeSphere) ─ gpu 워커(gpu 큐, LaMa) · ocr 워커(ocr 큐, 분석)
                          ─→ EC2 Redis 6379 · RDS 5432 · S3   (gpu/README.md 4장)
```

- `ocr` 큐(분석: 섹션 분해·OCR·병합)는 학교 GPU pod가 소비합니다. PaddleOCR은 섹션 하나에 수 GiB~18GiB를 써서
  t3.micro(총 909MiB)에서 돌릴 수 없습니다(측정값은 `gpu/README.md` 4장).
- EC2에는 gpu·ocr 워커를 두지 않습니다. 예전 `pixlate-worker-ocr` 컨테이너가 남아 있으면 `start-pixlate.sh`가 멈춰 둡니다(삭제하지 않음).
- `adopt` 큐(GPU 결과 채택 `run_adopt`)는 EC2 의 전용 워커(`-Q adopt --pool=solo -n adopt@%h`)가 소비합니다. 채택이 cpu 큐의
  라벨·번역·미리보기·렌더 뒤에서 기다리지 않게 하려는 분리입니다. 발행자는 학교 GPU 워커(인계 등록 뒤)와 복구 프로세스이고,
  라우팅은 각 발행자 코드 판의 `task_routes`로 정해지므로 **adopt 워커를 먼저 띄운 뒤 발행자를 바꿉니다**(소비자가 없으면 채택이 멈춤).

| 큐 | 소비자 | 태스크 |
| --- | --- | --- |
| `ocr` | 학교 GPU ocr 워커 | `run_analyze` |
| `gpu` | 학교 GPU gpu 워커 | `run_inpaint`(LaMa) |
| `cpu` | EC2 `pixlate-worker-cpu` | `run_judge`·`run_label`·`run_logo`·`run_style`·`run_translate`·`run_text_check`·`run_preview`·`run_render` |
| `adopt` | EC2 `pixlate-worker-adopt` | `run_adopt`(원격 인계 검증·채택, 모델·렌더 없음) |

태스크별 큐의 정본은 `app/celery_app.py` `task_routes`와 `app/tasks.py` 머리 표입니다.

**cpu 워커 동시 처리** — `release.conf` 의 `CPU_CONCURRENCY`(없으면 1).
- `1`: `--pool=solo` — cpu 큐 일을 한 번에 하나씩 처리합니다(여러 사용자의 판정 · 라벨 · 번역 · 미리보기 · 렌더가 한 줄로 섬).
- `2`~`8`: `--pool=prefork --concurrency N` — 자식 프로세스 N개가 동시에 처리합니다. 노드 이름(`cpu@%h`) · 큐 · 컨테이너는 같습니다.
  - 자식마다 Chromium(HTML 렌더)과 파이썬을 따로 띄워 하나에 약 0.45GiB 를 더 씁니다(dev 실측 cpu 워커 437MiB, 2026-11-30).
    **인스턴스 메모리를 먼저 키운 뒤 값을 올립니다**(t3.small 2GiB 에서는 2 도 여유가 거의 없음).
  - 자식은 시작할 때 부모의 DB 연결 풀을 버리고 새로 연결합니다(`app/celery_app.py` `_fresh_db_pool`). 이 처리가 없으면
    자식들이 같은 DB 연결을 나눠 써서 연결이 깨집니다(로컬 실측: 3bb23ed 그대로 prefork 4 → DB 오류 40건, 처리 뒤 0건 · 최대 4개 동시).
  - Gemini 동시 호출 수가 N 만큼 늘어납니다(모델 할당량 확인 뒤 올림).
  - 값을 바꾸면 다음 `start-pixlate.sh`(live) 실행 때 cpu 워커만 정지 확인 뒤 다시 만듭니다. 1 은 이전 명령과 같아서 아무것도 바꾸지 않습니다.
  - 값이 형식(1~8)이 아니면 live 기동을 하지 않고 전부 멈춥니다.

| 자원 | 이름 | 비고 |
| --- | --- | --- |
| EC2 | `pixate-server` | Ubuntu 24.04, t3.micro, 탄력적 IP. BE 레포는 `~/pixlate-api` |
| 이미지 | ECR `pixlate-api:<SHA 태그>` | 배포는 **digest로 고정**한다. `latest`는 쓰지 않는다 |
| DB | RDS `pixlate-db` | PostgreSQL 16, 기본 VPC, 퍼블릭 액세스 예(학교 GPU 접속용) |
| 스토리지 | S3 | 버킷 이름은 `S3_BUCKET`. DB에는 키만 저장하고 조회 때 presigned URL |
| 로드 밸런서 | ALB `pixlate-alb` → `Pixlate-tg` | HTTP만. HTTPS는 도메인·인증서 준비 후 |
| AMI | `pixlate-be-ami-v2` | 2026-09-28 구성(옛 시작 스크립트). 새 스크립트 반영 후 다시 굽는다 |
| IAM 역할 | `pixate-ec2-s3-role` | S3 + ECR(push 가능 확인). 키 없이 인증 |

### 보안 그룹

| 보안 그룹 | 인바운드 | 소스 |
| --- | --- | --- |
| `pixlate-alb-sg` (ALB) | 80 | 0.0.0.0/0 |
| `launch-wizard-1` (EC2) | 6379 (Redis) | 학교 GPU 출구 IP /32 |
| `pixlate-rds-sg` (RDS) | 5432 | EC2 보안 그룹, 학교 GPU 출구 IP /32 |

- EC2의 8000(ALB → API)·22(인스턴스 연결) 규칙은 콘솔 설정을 기준으로 합니다.
- 6379·5432는 `0.0.0.0/0`으로 열지 않습니다.
- 학교 GPU 출구 IP는 클러스터 공용이라, Redis·RDS 비밀번호가 실제 방어선입니다.

## 서버 파일

| 레포 파일 | EC2 위치 | 역할 |
| --- | --- | --- |
| `deploy/start-pixlate.sh` | `/opt/pixlate/start-pixlate.sh` | 배포 모드에 따라 컨테이너를 멈추거나 digest 고정 이미지로 띄운다 |
| `deploy/pixlate.service` | `/etc/systemd/system/pixlate.service` | 부팅 때 위 스크립트 실행 |
| `deploy/bin/pixlate-mode` | `/opt/pixlate/bin/pixlate-mode` | 모드 기록과 적용을 한 번에 |
| `deploy/bin/redact_run.py` | `/opt/pixlate/bin/redact_run.py` | 로그 정제 래퍼(아래) |
| `deploy/bin/gemini_check.py` | `/opt/pixlate/bin/gemini_check.py` | Gemini 키 주입 확인 / 실제 요청 1회 |
| `deploy/bin/ocr_measure.py` | (학교 GPU `/data/pixlate/bin/`) | OCR 1섹션 메모리·시간 실측 |
| `deploy/bin/state_check.py` | `/opt/pixlate/bin/state_check.py` | 큐·unacked·DB 진행 중 시도 개수 재조회(읽기 전용) |
| `deploy/bin/pixlate-stop-adopt` | `/opt/pixlate/bin/pixlate-stop-adopt` | adopt 워커만 정지(롤백용 — 아래 「5. 롤백」). 옛 판으로 되돌릴 때도 지우지 않고 둔다 |
| `deploy/pixlate.env.example` | `/etc/pixlate/pixlate.env` (root 600) | API·cpu 워커·adopt 워커·복구 공용 환경변수. 실제 값은 서버에만 |
| — | `/etc/pixlate/worker-gemini.env` (root:root 600) | `GEMINI_API_KEY` 한 줄. **cpu 워커에만** 연결(API·adopt 워커·복구에는 없음) |
| — | `/etc/pixlate/release.conf` | `RELEASE_SHA=<40자리>`, `API_DIGEST=sha256:<64자리>`, 선택 `CPU_CONCURRENCY=<1~8>`(cpu 워커 동시 처리 수 — 아래 「cpu 워커 동시 처리」) (비밀 아님) |
| — | `/etc/pixlate/deploy.mode` | `maintenance` · `validate` · `live` 한 단어 |
| `deploy/fe/compose.yaml` | `/opt/pixlate/fe/compose.yaml` | FE 컨테이너(`pixlate-fe`) 하나만 선언(아래 FE 절) |
| `deploy/fe/pixlate-fe.sh` | `/opt/pixlate/fe/pixlate-fe.sh` | BE 가 live 로 적용됐을 때만 FE 기동·종료 감시·TERM 정지 |
| `deploy/fe/pixlate-fe.service` | `/etc/systemd/system/pixlate-fe.service` | BE 다음에 위 스크립트 실행. FE 재시작 주체 |
| `deploy/fe/fe.env.example` | `/etc/pixlate/fe.env` | FE 이미지 digest·포트·메모리 상한(비밀 아님) |

### 배포 모드

| 모드 | API | cpu·adopt 워커·복구 | 재부팅 시 |
| --- | --- | --- | --- |
| `maintenance` | 정지 | 정지 | 아무것도 자동 시작하지 않는다(Redis만) |
| `validate` | `127.0.0.1:8000`에만(ALB·외부 유입 없음) | 정지 | 자동 시작 안 함(서비스가 다시 띄움) |
| `live` | `:8000` 외부 공개 | 실행(API → cpu → adopt → 복구 순) | Docker restart 정책 + 서비스 재실행 |

- 모드 파일이 없거나 값이 잘못되면 `maintenance`로 동작합니다. `live`로 시작하는 일은 없습니다.
- **정지 방식**: 대상(API·복구·adopt·cpu)의 자동 재시작을 먼저 모두 끄고, API(신규 유입 차단) → 복구 → adopt → cpu 순으로 **TERM만** 보낸 뒤
  따로 기다립니다(`STOP_WAIT_S`, 기본 600초). 하나가 늦거나 Docker 명령이 실패해도 나머지에는 계속 요청하고, 실패는 모아서 보고합니다.
  기다려도 끝나지 않으면 **SIGKILL·삭제·재생성을 하지 않고** 적용 상태를 `<모드>-incomplete`로 남긴 채 실패로 끝냅니다
  (남은 작업이 끝난 뒤 같은 명령을 다시 실행). `validate`·`live` 전환도 교체할 컨테이너의 정지가 확인돼야 다시 만듭니다.
- 컨테이너 상태는 Docker가 "그 컨테이너가 없다"(`No such container/object`)고 답할 때만 부재로 봅니다. 데몬·소켓 연결 오류는
  조회 실패로 처리해 정지 완료를 기록하지 않습니다.
- 적용 상태(`/etc/pixlate/deploy.mode.applied`)는 시작할 때 `<모드>-in-progress`로 바꾸고, 끝날 때 임시 파일 → 원자적 교체 →
  다시 읽기로 기록합니다. 기록에 실패하면 성공을 돌려주지 않고 완료 로그도 남기지 않습니다(이전 완료 값이 최신처럼 남지 않음).
- `pixlate-mode`는 요청한 모드(`requested`)와 실제 적용 결과(`applied`)를 나눠 보여 주고, 대상 컨테이너 상태와
  큐·unacked·DB 진행 중 시도 재조회(`deploy/bin/state_check.py`) 결과를 함께 출력합니다. 둘이 다르면 완료가 아닙니다.
  정지 중인 요청·작업이 후속 메시지를 만들 수 있으므로, 정지 뒤 재조회 값이 0이 아니면 그대로 확인합니다.
- 모드는 `sudo /opt/pixlate/bin/pixlate-mode <모드>`로만 바꿉니다. 파일만 고치고 적용하지 않은 채 재부팅하면, Docker가 이전 모드의 컨테이너를 먼저 켤 수 있습니다.
- **Redis**: 기존 `pixlate-redis` 컨테이너·볼륨을 지우거나 다시 만들지 않습니다. 멈춰 있으면 같은 컨테이너를 시작하고, 없으면 빈 Redis를 만들지 않고 앱 컨테이너를 멈춘 뒤 실패합니다.
- 이미지 digest·env 파일 내용·래퍼·포트·명령이 바뀐 컨테이너만 다시 만듭니다. 같은 사양이면 재사용합니다.
- `live`는 `worker-gemini.env`가 root:root 600·`GEMINI_API_KEY` 한 줄일 때만 진행하고, 공유 env 파일에 Gemini 키가 있으면 거부합니다.

### 시험

`bash deploy/tests/run.sh` — `docker:27-dind`(privileged) 컨테이너 안에 실제 Docker 엔진을 띄워 가짜 이미지·가짜 값으로
모드 전환·Redis 보존·digest/env 교체(`modes.sh`)와 정지·기동 실패 경로(`stop.sh`: 늦은 종료, 조회 실패·paused,
Docker 명령 실패, 옛 워커 정지 실패 시 live 차단, 모드 파일 저장 실패 시 재시작 금지)를 시험한다. 운영 서버에는 연결하지 않는다.

`bash deploy/tests/worker_import.sh <앱 이미지>` — 가짜 이미지가 아닌 **실제 앱 이미지**로 cpu 워커 실행 방식을 시험한다.
외부로 나가지 않는 내부 네트워크와 임시 Redis만 쓰고(운영 DB·Redis·모델 호출 없음), 시험 워커에서만 등록한
탐침 태스크(`tests/probe/`, 기존 배포 이미지는 변경하지 않음)가 작업 실행 시점에 `pipeline`을 지연 import 한다.
`celery` 실행 파일 방식은 실패(앱 로딩 때만 `/app`이 import 경로에 들어감), `python -m celery` 방식은 성공,
유휴 워커의 TERM 전달·웜 종료 0, `start-pixlate.sh`가 후자를 쓰는지까지 확인한다.
실행 중 작업을 마친 뒤의 종료는 가짜 워커 지연 종료 시험(`stop.sh`)이 본다.

`bash deploy/tests/run.sh fe` — 같은 dind 안에서 `pixlate-fe.sh`·`compose.yaml` 을 가짜 FE(`tests/fake-fe`)·가짜 API로 시험한다
(BE 적용 결과에 따른 기동 여부, digest·네트워크·API 연결 확인, 실행 중 종료 감지, TERM 정지·대기 초과, 조회 실패·paused, 데몬 재시작).
`FE_TESTS="gate stop"` 처럼 묶음만 고를 수 있다. 시험용 대기값은 짧게 주입한다(정지 대기 3초, run 상한 30초 — 운영 값은 그대로).
실패 줄에는 사유를 붙이고, 사유가 시간 초과뿐인 실패와 환경 준비 실패를 따로 센다(`RESULT pass= fail= timeout= env=`).

`bash deploy/tests/fe_mutation.sh` — `fe/` 사본에 결함을 하나씩 넣고(요청 모드만 확인, Docker 재시작 정책, docker stop, 조회 실패를 없음으로,
정지 요청 표시 무시, API 연결 확인 생략) 그 결함을 잡아야 하는 묶음만 돌려, 기대한 시험이 **결함 사유로** 실패하는지 판정한다.
정상 코드는 먼저 전체 묶음을 한 번 돌린다. dind 하나에서 레지스트리·가짜 이미지를 한 번만 만들고 재사용한다. 시간 초과·환경 오류는 검출로 세지 않는다.

`bash deploy/tests/fe_systemd.sh` — 격리 컨테이너(Ubuntu 24.04 + systemd + Docker) 안에서 레포의 `pixlate.service`·`pixlate-fe.service` 를
**실제 systemd** 로 돌린다(BE 는 가짜 `tests/systemd/fake-start-pixlate.sh`). BE 시작·모드 전환·BE 적용 실패·FE 비정상 종료·
`systemctl stop`·Docker 데몬 재시작·정지 대기 초과·재부팅(컨테이너 재시작) 뒤 동작을 본다.

시험 실행기(`run.sh`·`fe_mutation.sh`·`fe_systemd.sh`)는 `tests/lib.sh` 를 쓴다 — 자원 이름에 실행 ID 를 붙이고(이전 시험이 남아 있어도
서로 지우지 않음), 같은 PC 에서 한 번에 하나만 돈다(잠금, 다른 실행 중이면 종료 코드 2). 중단(TERM·INT)하면 이 실행의 하위 프로세스와
이 실행이 만든 컨테이너·볼륨·이미지 태그·임시 파일만 지운다. 이름이 이미 있으면 지우지 않고 중단한다.

### 로그 정제

모든 앱 컨테이너는 `docker run --init … python /opt/pixlate/bin/redact_run.py -- <명령>`으로 실행합니다.
래퍼가 표준 출력·오류를 한 줄씩 받아 연결 URL·AWS 호스트·서명·키 형태·`password=` 류·IPv4와
환경변수에 실제로 들어 있는 비밀 값(DB·Redis URL, 비밀번호, JWT, Gemini 키, 버킷 이름)을 가린 뒤에만 내보냅니다.
원문은 Docker 로그·journald·파일에 도달하지 않습니다. 정제에 실패한 줄과 64KiB를 넘는 줄은 버립니다.
시그널(TERM·INT 등)은 그대로 자식에게 전달하고, 자식의 종료 코드(시그널 종료는 128+번호)를 그대로 돌려줍니다.

### FE 컨테이너 (Compose)

FE(`ai-pixlate/client` 이미지, `next start`)는 같은 EC2 에서 `deploy/fe/compose.yaml` 로 **FE 하나만** 관리합니다.
API·cpu 워커·복구·Redis 는 계속 `start-pixlate.sh` 가 관리하고, 두 쪽이 같은 컨테이너를 다루지 않습니다.
FE 이미지는 로컬·CI 에서 빌드해 ECR 에 올리고 EC2 는 digest 로 받아 실행만 합니다(EC2 에서 빌드하지 않음).

- **요청 경로**: 브라우저 → ALB → FE(`:3000`) → Next rewrite → `pixlate-api:8000`(`pixlate-net`). FE 는 `/jobs/…`·`/auth/…` 같은
  상대 경로만 부르고 `/v1/*` 를 직접 부르지 않으므로, ALB 의 `/v1/*` → API 규칙은 FE 흐름에 쓰이지 않습니다(직접 호출용).
- **재시작 주체는 systemd 하나**: 컨테이너는 `restart: "no"`. `pixlate-fe.sh run` 이 기동 뒤 `docker wait` 로 종료를 감시하고,
  실행 중 끝나면 서비스가 실패로 끝나 `Restart=on-failure` 가 아래 조건부터 다시 확인합니다. Docker 데몬 재시작·재부팅 때 Docker 가 FE 를 먼저 켜지 않습니다.
- **기동 조건**: `deploy.mode`=live, `deploy.mode.applied`=live, `pixlate.service` active/success 가 모두 맞을 때만 띄웁니다.
  `live-incomplete`·`-in-progress`·BE 실패면 네트워크·API 가 남아 있어도 띄우지 않고(떠 있으면 TERM 으로 정지) 재시도하지 않습니다.
  띄운 뒤 healthy(페이지 응답)와 FE 컨테이너에서 `pixlate-api:8000` 연결을 확인합니다.
- **BE 와 연동**: `After=`·`PartOf=pixlate.service`, `WantedBy=pixlate.service`. `pixlate-mode` 가 BE 를 재시작하면 FE 도 조건을 다시 확인합니다
  (`pixlate-mode` 는 바꾸지 않았다). maintenance·validate 에서는 FE 가 꺼집니다.
- **정지**: TERM 만 보내고 `STOP_WAIT_S`(기본 120초)까지 확인합니다. 끝나지 않으면 미완료로 보고하고 실패로 끝냅니다 —
  `docker stop`·SIGKILL·삭제를 하지 않습니다. Docker 조회 실패는 '없음'으로 보지 않고 정지 미확인으로 보고합니다.
  (Docker 데몬이 스스로 멈출 때는 `stop_grace_period` 120초 뒤 Docker 가 SIGKILL 할 수 있습니다. 재부팅 때는 systemd 가 FE 를 먼저 멈춥니다.)
- **로그**: FE 는 `redact_run.py` 를 거치지 않습니다(FE 환경에 비밀 값이 없음). Docker 로그는 10MiB × 3 개로 제한합니다.
- 설치(서버 반영 단계): 파일 배치 → `/etc/pixlate/fe.env` → `systemctl daemon-reload` → `systemctl enable pixlate-fe.service`.
  ECR `pixlate-fe` 저장소, ALB 대상 그룹·리스너 규칙, 보안 그룹(3000) 은 별도 AWS 변경입니다.

## 배포

### 1. 이미지 (배포 SHA 하나로)

운영 호스트(t3.micro)에서는 빌드하지 않습니다. 개발 PC에서 **배포 SHA의 추적 파일만**으로 빌드합니다.

빌드·목록 추출·의존성 대조·`pip check`는 한 서브셸에서 실행해, 어느 줄이든 실패하면 그 자리에서 멈추게 합니다.
서브셸은 독립된 명령으로 실행합니다. `( … ) && …`, `( … ) || …`, `if ( … )`처럼 성공 여부를 조건으로 검사하는 형태로
감싸지 않습니다(그러면 서브셸 안의 `set -e`가 꺼집니다). **블록 종료 코드가 0이고 "빌드·대조 통과"가 출력됐을 때만**
아래 전달·게시로 넘어갑니다. 마지막 `echo`는 서브셸의 종료 코드를 화면에 보여 줄 뿐 실패 코드를 이어 전달하지 않습니다 —
사람이 출력을 보고 판단하는 절차용이며, 자동화로 옮길 때는 실패 코드를 따로 전달해야 합니다.

```bash
(
  set -euo pipefail
  git archive <배포 SHA> | tar -x -C <빈 폴더>
  docker build --no-cache --pull -t pixlate-api:<짧은 SHA> <빈 폴더>
  # 의존성 대조 — constraints.txt 와 다르면(추가·누락·버전 차이) 배포하지 않는다
  docker run --rm pixlate-api:<짧은 SHA> pip freeze --all > freeze.txt
  python <빈 폴더>/.github/scripts/assert_freeze.py <빈 폴더>/constraints.txt freeze.txt
  docker run --rm pixlate-api:<짧은 SHA> pip check
  echo "빌드·대조 통과"
)
echo "블록 종료 코드: $?"   # 0 이 아니면 전달·게시하지 않는다
```

개발 PC 계정에 ECR 권한이 없으면 `docker save` → EC2 `docker load` → EC2 역할로 push 합니다.

```bash
docker save pixlate-api:<짧은 SHA> -o images.tar          # 개발 PC. sha256sum 을 함께 기록
# EC2: 체크섬 확인 → sudo docker load -i images.tar → ECR 로그인 → 새 태그로 push (latest 이동 금지)
```

push 후 ECR digest가 빌드한 이미지 ID와 같은지 확인하고, 그 digest를 `/etc/pixlate/release.conf`의 `API_DIGEST`에 적습니다.

### CI (develop) — dev 이미지

`.github/workflows/ci-develop.yml`이 develop 대상 PR·push에서 시험하고, **develop push 때만** 이미지를 ECR에 올립니다.
운영 이미지는 위 1번 절차 그대로이며 CI가 만들지 않습니다.

| job | 실행 | 하는 일 |
| --- | --- | --- |
| `test` | PR·push | 별도 가상환경(Python 3.12.15·pip 25.0.1)에 `constraints.txt`로 설치 → 의존성 대조·`pip check` → 전체 시험. 필수 시험(`test_celery_broker_options`·`test_exec_recovery`)은 건너뜀 0으로 따로 판정 |
| `image` | PR·push | `linux/amd64` 빌드 → 그 이미지 안에서 의존성 대조·`pip check` → 필수 시험 → 설치 패키지 목록(`pip freeze --all`)·이미지 ID 기록(아티팩트 `image-record`, 90일) |
| `publish` | develop push | `image`가 시험한 이미지를 넘겨받아 ID 대조 → `pixlate-api:dev-<커밋 SHA>` push → 커밋·태그·digest를 실행 요약에 기록 |

- **배포는 하지 않습니다.** 샌드박스·운영 반영은 사람이 digest를 골라 `release.conf`에 적는 기존 절차를 따릅니다.
- AWS 자격은 `publish`에만 있습니다(GitHub OIDC → IAM 역할, develop 브랜치만 신뢰, `pixlate-api` push 권한만). 역할 ARN은 저장소 **Secret** `AWS_ROLE_DEV_ARN`입니다.
- 저장소가 public이라 Actions 로그도 공개됩니다. 계정 번호·레지스트리 주소를 출력하는 단계를 추가하지 않습니다.
- `dev-` 이미지는 자동으로 지워지지 않습니다(수명 주기 정책 없음). 운영 태그·`release.conf`의 digest가 붙은 이미지는 남기고 정리합니다.
- 의존성 버전은 저장소 루트 `constraints.txt`(운영 이미지 `bfa3b70`의 `pip freeze --all`)로 고정합니다. `requirements.txt`·`pipeline/requirements.txt`에는 버전을 적지 않습니다.
  - CI는 러너·이미지 각각 설치 결과를 `constraints.txt`와 대조합니다(`.github/scripts/assert_freeze.py`). 목록에 없는 패키지·버전 차이·누락 중 하나라도 있으면 실패하고, 시험·게시가 막힙니다.
  - 버전을 올리거나 패키지를 추가할 때는 `constraints.txt`를 고치는 **별도 PR**로 합니다. 새 패키지는 `requirements`와 `constraints.txt`에 함께 넣어야 대조를 통과합니다.
  - 렌더 고정 입력에는 `rendererId`(`app/html_render.py` `RENDERER_VERSION` = `html-typeset/<규칙판>+chromium-<playwright가 고정하는 Chromium 버전>`)와 `bundleId`(`fe-<PIXLATE_FE_RENDER_REVISION 전체 SHA 40자>`)가 함께 들어갑니다. Chromium 버전 · 규칙판(글꼴 고정본 · 힌팅 · 입출력 형식 · 넘침 · 줄 수 · 글자 크기 대조 · 출력 배율) · FE revision 중 하나를 바꾸면 전환 전에 만들어진 미리보기·최종 렌더 고정 입력이 전환 뒤 실행·재시도에서 `INPUT_CHANGED`가 됩니다(열린 미리보기는 복구 sweep 이 다시 렌더). 처리 방법을 먼저 정합니다. `pillow`는 Pillow 조판(운영 경로에서 쓰지 않음)의 `PILLOW_RENDERER_VERSION`에만 들어갑니다.
  - FE 내부 렌더 경로가 준비되기 전(FE 미기동 · 재시작 중 · revision 불일치 · 토큰 env 누락)에는 worker-cpu가 미리보기 · 최종 렌더 시도를 **잡지 않고 미룹니다**(`app/tasks.py` `_defer_render`). 시도는 `pending` 그대로이고 실패 기록 · 재시도 소모가 없으며, 복구 sweep이 마지막 전달 뒤 `PIXLATE_DISPATCH_STALE_S`(기본 300초)마다 다시 보냅니다. 그래서 BE live 직후 FE가 늦게 떠도 렌더가 실패하지 않습니다.
  - 미룸은 워커 로그에 `렌더 미룸(FE 내부 렌더 준비 안 됨) … 연속 N회 사유=…`로 남습니다(토큰 값은 남기지 않음). live 공개 확인 때 이 줄이 계속 늘지 않는지 봅니다. 설정 오류(revision 불일치 · 토큰 누락)는 실패가 아니라 미룸으로 보이므로, 계속되면 maintenance로 바꾸고 원인을 확인합니다.

### 전환 도구(준비 중 — 아직 기동 스크립트·배포 절차에 연결되지 않음)

자동 배포(CI 2단계)를 위한 도구입니다. 신규 도구 `pixlate-transition`·`pixlate-postcheck`는 **아직 기동·배포 절차에 연결되지 않았고**,
위·아래의 수동 절차가 그대로 기준입니다. 기존 `state_check.py`는 `pixlate-mode status`가 이미 호출하며, 인자 없는 호출의 출력·종료 코드는 그대로입니다.
`start-pixlate.sh` 연결(전환 기록이 미완료면 단계 요청 없이는 공개하지 않음)과 배포 실행기는 다음 변경에서 붙입니다.

| 도구 | 하는 일 |
| --- | --- |
| `bin/pixlate-transition` | 전환 기록(`/var/lib/pixlate/transition.json`, 영속)·단계 요청(1회용, 부팅 ID·만료 포함)·abort·recover·`--from-live` 진입·resolve. 기록을 만들기 전에 이전 `release.conf`를 보관하고 관리 컨테이너 재시작 정책을 모두 `no`로 바꿔 확인합니다. 종료 코드 0 성공 · 10 거부 · 11 실패(원상태 확인) · 12 상태 미확인 · 13 단계 실패 |
| `bin/state_check.py` | 인자 없이 부르면 `pixlate-mode status` 용 출력(큐 목록에 `adopt` 가 더해진 것 외에 형식은 이전과 같음). `--gate` 유휴 관문(0 유휴·2 작업 있음·1 조회 실패), `--db-revision` `alembic_version` 직접 조회, `--snapshot [--with-s3]` 무실행 확인용 상태 지문, `--compare A B` 지문 비교 |
| `bin/pixlate-postcheck` | 공개 후 동작 확인: `release.conf`·모드·네 컨테이너(api·cpu·adopt·복구) digest·`/health`·celery ping(`cpu@`·`adopt@`)·확인 구간 동안 재시작 없음. 새 작업·큐가 있어도 실패가 아닙니다 |

- 상태 지문이 같다는 것은 **DB·큐(와 S3 목록) 무변화**만 뜻합니다. 이미 지워진 S3 접두사를 다시 지우는 호출이나 외부 호출은 보이지 않습니다.
- 기록 잠금(`/run/lock/pixlate-transition.lock`)은 기록을 읽고 쓰는 동안만 잡습니다. 잡은 채로 `pixlate-mode`·`systemctl`을 부르지 않습니다.

### 2. 전환

```bash
sudo /opt/pixlate/bin/pixlate-mode maintenance     # 유입·소비·복구 정지, Redis 유지
# 학교 GPU 워커도 웜 종료 (gpu/README.md 4장: worker.sh <gpu|ocr> stop)
# 큐(대기·unacked)와 DB 실행·시도 상태 확인 → 실행 중이면 진행하지 않는다
# 백업(아래) → 마이그레이션(아래)
sudo /opt/pixlate/bin/pixlate-mode validate        # API 를 내부에서만 확인
sudo /opt/pixlate/bin/pixlate-mode live            # 정상 유입·소비 재개(별도 결정 후)
```

### 3. 백업

RDS 서버와 같은 버전의 `pg_dump`를 digest로 고정한 `postgres:16.x` 이미지에서 실행합니다. DB URL은 컨테이너 안에서
`PG*` 환경변수로 풀어 쓰고 명령 인자에 넣지 않습니다. 덤프는 `/var/lib/pixlate-backup/<시각>/`(디렉터리 700, 파일 600)에 두며 사용자 데이터가 들어 있습니다.

- 확인: `pg_dump` 종료 코드 0, 크기·SHA-256 기록.
- 복원 시험: 네트워크 없는 임시 `postgres` 컨테이너에 `pg_restore --exit-on-error` 후 테이블별 행 수를 원본과 비교하고 컨테이너를 지웁니다. 운영 DB·로컬 사용 DB에 시험 복원하지 않습니다.
- RDS 스냅샷(선택, RDS 권한자): 콘솔 RDS → 데이터베이스 `pixlate-db` → 작업 → 스냅샷 생성(`pixlate-db-pre-<revision>-<날짜>`),
  상태가 `사용 가능`이 될 때까지 기다립니다. 스냅샷 복원은 **새 DB 인스턴스**를 만들므로(기존 인스턴스를 덮어쓰지 않음),
  복원 뒤 보안 그룹·퍼블릭 액세스를 원본과 같게 맞추고 아래처럼 `DATABASE_URL`을 바꿉니다.
- 실제 복구: 같은 RDS의 새 DB(DB 역할에 createdb 권한 있음) 또는 스냅샷 복원 인스턴스에 복원한 뒤, `pixlate.env`와 학교 GPU `/data/server.env`의 `DATABASE_URL`을 바꾸고 컨테이너·워커를 다시 띄웁니다. Redis 메시지가 복원 시점과 맞는지 먼저 확인합니다.

### 4. 마이그레이션

```bash
sudo docker run --rm --init --env-file /etc/pixlate/pixlate.env \
  -v /opt/pixlate/bin/redact_run.py:/opt/pixlate/bin/redact_run.py:ro \
  <레지스트리>/pixlate-api@<API_DIGEST> python /opt/pixlate/bin/redact_run.py -- alembic upgrade head
```

- 배포 SHA의 Alembic head가 하나인지 먼저 확인합니다. 실패하면 maintenance를 유지하고 실제 revision을 확인합니다.
- 스키마가 올라간 뒤에는 옛 API·워커를 다시 켜지 않습니다.

### 5. 롤백 — adopt 워커가 있는 판 → 없는 판

옛 판 `start-pixlate.sh`·`pixlate-mode`는 `pixlate-worker-adopt`를 모릅니다. 옛 판으로 maintenance 를 적용해도 이 컨테이너는
정지 대상이 아니어서 `unless-stopped`로 남고, 재부팅 때 다시 뜹니다. 그래서 **새 판 파일이 설치된 채로 먼저 멈추고 확인한 뒤**에
옛 판을 설치합니다. 확인은 아래 세 가지를 **따로** 합니다. `pixlate-mode`의 상태 출력만으로 롤백 진행 조건이 충족됐다고 판정하지 않습니다.

순서는 위 「2. 전환」과 같은 원칙입니다: **새 유입 차단 → 발행자 정지 → 진행·대기 작업 없음 확인 → 옛 판 설치 → 발행자 라우팅을 옛 판으로 맞춘 뒤 재가동**.
작업이 남아 있으면(③ 종료 2) 진행하지 않습니다. 유입을 막은 채 남은 작업만 처리하는 방법은 지금 도구에 없습니다(아래 「작업이 남아 있을 때」).

**`run_adopt` 발행자** — 라우팅(`app/celery_app.py` `task_routes`)은 메시지를 보내는 프로세스의 코드 판이 정합니다. 롤백 뒤에는 아래 둘이 모두 `run_adopt → cpu` 판이어야 합니다.

| 발행자 | 언제 보내나 | 라우팅을 정하는 것 | 되돌린 상태 | 확인 방법 |
| --- | --- | --- | --- | --- |
| EC2 `pixlate-recovery` | 권한 만료·멈춘 인계 재전달(`app/recovery.py` `_expired`·`_stuck_handoffs`) | 컨테이너 이미지(`release.conf` `API_DIGEST`) | 옛 판 digest | `sudo docker inspect -f '{{.Config.Image}}' pixlate-recovery` 가 `@<옛 판 API_DIGEST>` 로 끝남 |
| 학교 GPU gpu 워커 | 인페인트 인계 등록 직후(`execution.register_handoff` → `dispatch_adoption`, 원격 제어는 같은 프로세스 호출 `InProcessControlClient`) | 학교 서버 `/data/server` 체크아웃 SHA(`/data/pixlate/release.sha` 와 같아야 워커가 시작됨) | 롤백 대상 판의 SHA | `bash /data/pixlate/worker.sh gpu status` 의 `release=`·`code=` 가 그 SHA, `git -C /data/server grep -n 'app.tasks.run_adopt' HEAD -- app/celery_app.py` 가 `"queue": "cpu"` |

- 학교 서버 코드 교체는 `gpu/README.md` 4장 「설치」(`git checkout <배포 SHA>` · `release.sha` 기록)와 「점검·시작·정지」 절차를 따릅니다. ocr 워커도 같은 `/data/server` 코드를 씁니다(`run_adopt` 는 보내지 않음).
- API·cpu 워커는 지금 코드에서 `run_adopt` 를 보내지 않습니다(원격 인계 등록만 채택 메시지를 보냄 — `app/execution.py` `register_handoff` 의 `remote_worker_id` 분기). 원격 GPU 제어가 HTTP 로 바인딩되어 API 가 인계 등록을 받게 되면 API 도 발행자가 되므로 이 표를 다시 봅니다.
- 학교 GPU 를 되돌릴 판이 EC2 옛 판과 같이 돌 수 있는지(DB revision·취소 상태 해석 등)는 롤백 대상 판의 배포 기록으로 판단합니다. 이 문서에서는 확인하지 않습니다(미확인).

| 확인 | 명령 | 통과 조건 | 아니면 |
| --- | --- | --- | --- |
| ① 모드 전환 | `sudo /opt/pixlate/bin/pixlate-mode maintenance` | 종료 0, `requested=maintenance applied=maintenance` | 멈춘다. 남은 작업이 끝난 뒤 같은 명령을 다시 실행(정지 방식 절) |
| ② 컨테이너 정지 | `sudo /opt/pixlate/bin/pixlate-stop-adopt` 와 `sudo docker inspect -f '{{.State.Status}} {{.HostConfig.RestartPolicy.Name}}' pixlate-worker-adopt` | 마지막 줄 `STOP-ADOPT ok`(종료 0), inspect 가 `exited no`(또는 컨테이너 없음) | 멈춘다. 웜 종료가 끝난 뒤 다시 실행 |
| ③ 큐·인계 비어 있음 | 새 판 `state_check.py --gate`(아래 명령) | 종료 0, `gate=idle` — 큐(ocr·cpu·gpu·adopt·celery)·unacked·unacked_index·진행 중 시도·열린 인계(`received`·`verifying`·`verified`) 모두 0 | 종료 2(작업 있음) → 아래 「작업이 남아 있을 때」(롤백 중단). 종료 1(조회 실패) → 멈추고 원인 확인 후 다시 조회 |

```bash
# 0. 새 판 파일이 설치된 상태에서 시작한다(옛 판 파일을 먼저 덮어쓰지 않는다)
# 1. 새 유입 차단 · EC2 소비·복구 정지(새 판: API → 복구 → adopt → cpu 순 TERM·웜 종료). FE 도 꺼진다
sudo /opt/pixlate/bin/pixlate-mode maintenance   # ①
# 2. 학교 GPU 워커 웜 종료 — 발행자(gpu 워커)를 멈춘다(gpu/README.md 4장). 롤백이 끝날 때까지 다시 켜지지 않게 게이트 파일을 뺀다
#    (학교 서버) bash /data/pixlate/worker.sh gpu stop; bash /data/pixlate/worker.sh ocr stop
#    (학교 서버) rm -f /data/pixlate/gpu.enabled /data/pixlate/ocr.enabled; bash /data/pixlate/worker.sh gpu status; bash /data/pixlate/worker.sh ocr status
sudo /opt/pixlate/bin/pixlate-stop-adopt         # ②
sudo docker inspect -f '{{.State.Status}} {{.HostConfig.RestartPolicy.Name}}' pixlate-worker-adopt   # ② exited no
sudo docker run --rm --network pixlate-net --env-file /etc/pixlate/pixlate.env -v /opt/pixlate/bin:/opt/pixlate/bin:ro \
  <레지스트리>/pixlate-api@<API_DIGEST> python /opt/pixlate/bin/state_check.py --gate                   # ③ 새 판 state_check(adopt 큐 포함)
# 3. ①②③ 이 모두 통과했을 때만: 옛 판 start-pixlate.sh · bin · release.conf 설치(pixlate-stop-adopt 는 지우지 않고 둔다)
sudo /opt/pixlate/bin/pixlate-stop-adopt         # 설치 뒤 한 번 더(그사이 다시 떴는지) — 이미 멈췄으면 TERM 없이 ok. 아니면 재기동하지 않는다
sudo /opt/pixlate/bin/pixlate-mode live          # 옛 판: API → cpu → 복구. adopt 는 멈춘 채 남는다(지우지 않음)
sudo docker inspect -f '{{.State.Status}} {{.HostConfig.RestartPolicy.Name}}' pixlate-worker-adopt   # exited no 그대로인지
sudo docker inspect -f '{{.Config.Image}}' pixlate-recovery                                           # 발행자 ① 옛 판 digest
# 4. 학교 서버 코드를 롤백 대상 SHA 로 바꾸고(gpu/README.md 4장) 아래 「GPU 워커 재가동 조건」을 모두 확인한 뒤에만
#    (학교 서버) touch /data/pixlate/gpu.enabled /data/pixlate/ocr.enabled; bash /data/pixlate/worker.sh gpu start; bash /data/pixlate/worker.sh ocr start
```

**GPU 워커 재가동 조건(하나라도 확인되지 않으면 켜지 않는다)**
- EC2 옛 판 `live` 완료: `pixlate-mode status` 가 `requested=live applied=live`, api·cpu·복구가 옛 판 digest 로 running, adopt 는 `exited no`(또는 없음)
- EC2 cpu 워커가 응답: `sudo docker exec pixlate-worker-cpu celery -A app.celery_app inspect ping` 에 `cpu@` 응답(옛 판 채택 소비자)
- 발행자 표의 두 줄 모두 되돌린 상태: 복구 이미지가 옛 판 digest, 학교 `/data/server` 가 `run_adopt → cpu` 인 롤백 대상 SHA(`worker.sh gpu status` 의 `release=`·`code=` 일치)
- 켜지 못하면 인페인트·분석 단계가 멈춘 상태로 남는다. 이 상태는 롤백 완료가 아니다(새 판 GPU 코드로 켜면 채택 메시지가 소비자 없는 `adopt` 큐로 간다).

**옛 판 설치 · 재기동 전에 갖춰야 할 결과(하나라도 없으면 설치하지 않는다)**
- ① `pixlate-mode maintenance` 종료 0, `applied=maintenance`(`-incomplete`·`-in-progress` 아님)
- 학교 GPU: `worker.sh gpu status`·`worker.sh ocr status` 가 둘 다 `stopped` · `gate=off`
- ② `STOP-ADOPT ok`, `docker inspect` 결과 `exited no`(또는 컨테이너 없음)
- ③ `state_check.py --gate` 종료 0 · `gate=idle`. 조회 실패(종료 1)는 0 으로 보지 않는다
- ③ 은 **옛 판 파일을 설치하기 전에** 새 판 `/opt/pixlate/bin/state_check.py`로 본다(옛 판 큐 목록에는 `adopt`가 없다)

**작업이 남아 있을 때(③ 이 종료 2) — 지원하지 않는 상황: 롤백을 중단한다(옛 판으로 진행하지 않는다)**
- 지금 도구에는 「새 유입은 막고 EC2 소비자(adopt·cpu)·복구만 켜 둔」 상태가 없습니다. `maintenance` 는 소비자·복구도 멈추고,
  `validate` 는 워커·복구를 멈춘 채 API 만 `127.0.0.1` 에 열고, `live` 는 API 를 외부(:8000, ALB)에 엽니다(배포 모드 표).
  그래서 유입을 막은 채 남은 작업을 처리해 ③ 을 통과시키는 절차는 **이 문서가 제공하지 않습니다.**
- 새 판 `live` 로 되돌리면 남은 작업은 처리되지만 API 가 다시 열려 새 작업이 들어옵니다. **배출이 아니라 롤백 취소**이며, 그 뒤 ③ 이 0 이 된다는 보장은 없습니다.
  학교 GPU 워커를 멈춘 채 두면 `gpu`·`ocr` 큐와 GPU 단계 시도가 처리되지 않아 ③ 은 0 이 되지 않습니다.
- 할 수 있는 것은 둘 중 하나입니다.
  1. **롤백 취소 · 서비스 복귀**: 옛 판 파일을 설치하지 않은 채 새 판 그대로 `sudo /opt/pixlate/bin/pixlate-mode live`를 실행합니다(adopt 워커가 복구보다 먼저 뜸).
     학교 서버는 새 판 코드 그대로 게이트 파일을 되돌리고 `worker.sh gpu|ocr start` 합니다. 롤백은 다시 결정해 처음(①)부터 합니다.
  2. **maintenance 유지 · 원인 확인**: `--gate` 출력(큐별 개수·unacked·진행 중 시도·열린 인계)으로 무엇이 남았는지 보고, 처리 방법은 따로 결정합니다.
- 롤백을 시작하기 전에 `--gate` 를 한 번 보는 것은 시작 시점을 고르는 참고일 뿐입니다. ① 이전이라 그 뒤의 유입을 막지 못하므로 통과 판정은 ① 뒤의 ③ 으로만 합니다.
- **큐 삭제(`DEL`·`FLUSH` 등) · 인계 강제 거절 · 시도 강제 취소로 해결하지 않는다.** 관리 스크립트 밖에서 컨테이너를 손으로 `docker start` 해 소비자만 켜는 것도 이 절차가 아니다
  (재시작 정책·모드 기록과 실제 상태가 어긋난다).
- 「옛 판 복구 프로세스가 남은 인계를 다시 보낸다」는 **검증되지 않은 동작이다 — 롤백 진행의 근거로 쓰지 않고, ③ 을 건너뛰는 이유로도 쓰지 않는다.**

- `pixlate-stop-adopt` 동작은 `start-pixlate.sh` 정지와 같습니다: 자동 재시작을 먼저 끄고(`docker update --restart=no` 뒤 정책 확인),
  running 이면 TERM 만 보낸 뒤 `STOP_WAIT_S`(기본 600초)까지 기다립니다(웜 종료 — 실행 중 채택을 끝내고 멈춤).
  시간 안에 안 끝남 · paused · 상태 조회 실패 · 재시작 끄기 실패는 **종료 1·`STOP-ADOPT fail`** 이고, SIGKILL·삭제·재생성·unpause 는 하지 않습니다.
  컨테이너가 없으면 성공(`컨테이너 없음`)입니다. 큐·처리 중 채택은 이 도구가 보지 않습니다(③ 으로 따로 확인).
- 옛 판 `pixlate-mode status`에는 adopt 워커가 나오지 않으므로 `docker inspect`로 봅니다.

## 점검

```bash
# 컨테이너: live 이면 api·redis·worker-cpu·worker-adopt·recovery Up, worker-ocr 은 Exited(옛 컨테이너)
sudo docker ps -a --format "table {{.Names}}\t{{.Status}}"
sudo /opt/pixlate/bin/pixlate-mode status

# 워커: cpu·adopt(EC2)·ocr·gpu(학교 GPU) 4 nodes online
sudo docker exec pixlate-worker-cpu celery -A app.celery_app inspect ping

# 큐 대기 개수(값을 출력하지 않는 방법으로 비밀번호 전달)
RP=$(sudo grep '^REDIS_PASSWORD=' /etc/pixlate/pixlate.env | cut -d= -f2-); sudo docker exec -e REDISCLI_AUTH="$RP" pixlate-redis redis-cli -n 0 LLEN ocr; unset RP
```

컨테이너가 안 뜨면 `sudo journalctl -u pixlate -n 50 --no-pager`로 스크립트 로그를 봅니다.

- `docker inspect`의 Redis `Cmd`·`docker ps --no-trunc`에는 Redis 비밀번호가 평문으로 보입니다. 출력하거나 공유하지 않습니다.

## 용어집 적재

용어집의 현재 적재 상태(11-10 dev 전체 교체, 11-30 조회 21,144행), 일반 로더·교체 도구의 차이와 문구 임베딩 로컬 구현 상태는
[glossary-ingestion.md](glossary-ingestion.md)에 있습니다. 최초 `0005` 설치 절차는 과거 이력이며 현재 DB에 다시 실행하지 않습니다.

규제·현지·채널 사전은 [dictionary-ingestion.md](dictionary-ingestion.md)를 봅니다. dev 규제 26·현지 8·채널 4행 적재와 11-24 운영 이전 기록, 아직 적용하지 않은 11-27 RG-025 수정본을 구분했습니다. `0006` 최초 설치와 `0014` 전체 교체, 별도 미병합 `monograph_key` 작업을 혼동하지 않습니다.

용어집 문구 임베딩(NPZ) 적재 · 활성 전환 · 되돌리기 규칙은 [glossary-embedding-load.md](glossary-embedding-load.md)를 봅니다(마이그레이션 `0019` — 대상 DB 에 `vector` 확장이 먼저 있어야 하고, 마이그레이션은 확장을 설치하지 않습니다).

## AMI로 새 인스턴스 띄우기

아래 세 가지는 AMI에 들어가지 않으므로 시작할 때 직접 지정합니다.

1. IAM 역할 `pixate-ec2-s3-role`
2. 보안 그룹 `launch-wizard-1` (RDS 접근)
3. 인스턴스 메타데이터 **홉 제한 2** — 1이면 컨테이너가 IAM 역할을 못 써서 S3가 실패합니다

부팅하면 `pixlate.service`가 모드 파일대로 동작합니다(모드 파일이 없으면 maintenance).

**서버를 2대 이상 동시에 띄우지 않습니다.** 인스턴스마다 Redis가 따로 떠서, 학교 GPU 워커가 붙지 않은 쪽의 ocr·gpu 작업은 처리되지 않습니다. 여러 대로 늘리려면 Redis를 공용(ElastiCache 등)으로 먼저 옮깁니다.

## 알아둘 점

- `/etc/pixlate/*.env`는 root 600이므로 `docker run --env-file`에는 `sudo`가 필요합니다.
- `less` 화면에서 나올 때는 영문 입력으로 `q`를 누릅니다. 페이지 없이 보려면 `export AWS_PAGER=""`.
- AMI 설명에는 ASCII만 넣을 수 있습니다(한글이 있으면 생성 실패).
- Redis db1(Celery 결과 저장소)에는 `POST /jobs` Idempotency-Key 응답 재전송 기록도 들어 있습니다(`pixlate:idem:*`, 24시간 만료,
  값 = 처리 상태와 최초 응답 본문). 전용 저장소를 쓰려면 API 컨테이너에 `PIXLATE_IDEMPOTENCY_REDIS_URL` 을 줍니다.
  Redis 를 비우거나 바꾸면 24시간 안의 같은 키 재요청이 새 작업을 만들 수 있습니다. 상태별 처리는 `app/idempotency.py` 머리말.

## 남은 작업

- Redis: 익명 볼륨·AOF 꺼짐(RDB만). 명명 볼륨·AOF 전환과 비밀번호 교체(명령 인자 평문 제거)를 함께 별도 작업으로
- 비밀번호 교체 후 Secrets Manager로 이전 (지금은 서버 env 파일)
- 학교 GPU 워커의 S3 자격 제공 방식 결정
- HTTPS (도메인·ACM 인증서)
- CI/CD: develop 시험·dev 이미지 게시는 위 "CI (develop)". 샌드박스 자동 배포·운영 배포 워크플로는 남음
