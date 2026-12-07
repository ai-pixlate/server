# Pixate Backend API — OpenAPI 3.1 + Swagger UI

Pixate 백엔드 API 명세(`openapi.yaml`)와 이를 로컬에서 바로 여는 Swagger UI(`index.html`)입니다.

- **정본 근거**: `API설계_Inventory_데이터흐름_v3.4.2`(엔드포인트·요청/응답의 최우선 기준) · `오케스트레이션 v0.3`(비동기·상태·에러·신호) · `CHECK_enum_허용값_v3.4.1`(enum) · `ERD_PIX_ateV5.sql`·`FK감사_V5대조_v3.4.2`(스키마 대조) · `PRD v3.4.2`(경계) · `DB워크북 v342`(대조).
- **문서에 없는 엔드포인트·필드는 추가하지 않음.** 12월·조건부의 미확정 계약은 최소 스키마 + `TODO` 주석으로 둠.

---

## 1. 실행법 (로컬)

`openapi.yaml`을 `index.html`이 `./openapi.yaml`로 로드하므로 **정적 서버**로 이 `docs/` 폴더를 띄우면 됩니다. (`file://`로 직접 열면 CORS로 스펙 로드가 막힙니다 — 반드시 HTTP 서버 사용.)

```bash
# 방법 A — Node
npx http-server docs -p 8080 -o

# 방법 B — Python
python -m http.server 8080 --directory docs
```

브라우저에서 **http://localhost:8080/** (또는 `/index.html`) 접속 → Swagger UI 렌더.
Swagger UI 자산은 `swagger-ui-dist@5.17.14` CDN(jsDelivr)에서 로드합니다(인터넷 필요).

---

## 2. 문서 작업 흐름

API 명세(`docs/openapi.yaml`)는 서버 코드와 같은 저장소에서 관리하며, 변경은 **`develop`으로 PR**을 올려 반영합니다(서버 구현 PR이 그 계약 문구를 함께 고치거나, 문서만 담은 PR).
`develop`에 머지돼도 문서 사이트(https://ai-pixlate.github.io/server/)는 자동으로 바뀌지 않습니다 — 아래 수동 배포로 갱신합니다.

### 자동화 (GitHub Actions)

| 워크플로 | 트리거 | 하는 일 |
| --- | --- | --- |
| [`api-docs-validate.yml`](../.github/workflows/api-docs-validate.yml) | `develop`·`api-tracking` 대상 PR / push (`docs/**`) | YAML 파싱 · Redocly lint · PR 에 변경 엔드포인트 요약 코멘트 |
| [`deploy-api-docs.yml`](../.github/workflows/deploy-api-docs.yml) | `develop` 수동 실행(workflow_dispatch) · `api-tracking` push (`docs/**`) | lint 뒤 Swagger UI 를 GitHub Pages 로 배포 |

배포 경로는 이 둘뿐입니다. 그 밖의 브랜치(`release/*` 포함)에서 수동 실행하면 배포 job을 건너뜁니다.
`develop`에서 배포: Actions → Deploy API Docs → Run workflow → Branch `develop`. 원격에 `api-tracking` 브랜치는 아직 없습니다.

### 설정 (관리자)

1. **Settings → Pages → Source** = `GitHub Actions`
2. **Settings → Environments → github-pages → Deployment branches** = `develop`·`api-tracking`만(워크플로 배포 조건과 같게)
3. (권장) **Settings → Branches** 로 `develop` 보호 — PR 필수 + `OpenAPI 검증` 체크 통과 필수

### 추적 규약

각 오퍼레이션에 아래 확장 필드를 붙여 릴리스와 근거를 추적합니다.

- `x-feature-id` — 요구사항정의서 기능ID (예: `F-SRC-10`)
- `x-release` — `9월` / `9월 should` / `12월` / `이후`
- `x-priority` — `P0`~`P3`
- `x-mvp` — MVP 포함 여부
- `x-stub` — 향후 활성 예정(미구현) 스텁 여부

`x-feature-id` 또는 `x-release` 가 빠지면 PR 검증에서 경고가 표시됩니다.

---

## 3. 스펙 개요

- **OpenAPI**: 3.1.0 · 단일 파일 `openapi.yaml`
- **Base-path**: 경로는 접두어 없는 상대경로. 호스트·버전은 `servers`에서만: `https://api.pixate.example.com/v1`
- **인증**: `bearerAuth`(JWT access) 전역. refresh는 httpOnly 쿠키(`/auth/refresh`·`/auth/logout`, + CSRF 헤더 `X-Requested-With`). `/admin/**`은 역할 권한(403). 남의 리소스는 404.
- **Error**: 전 엔드포인트 공용 `Error` 래퍼 `{ error: { code, message, retryable, details?, traceId } }`.
  - `code`는 근거 문서 확인분 **6종**(VALIDATION_ERROR·NOT_FOUND·INVALID_STATE·REVISION_CONFLICT·RETRY_NOT_ALLOWED·ALL_SECTIONS_EXCLUDED)만 명시. 전체 15종은 근거(회신문 종합 1-C-5)가 이번 배치에서 제외되어 `type: string`으로 열어두고 `TODO`로 표시(불완전 enum을 박으면 정상 응답이 스키마 위반이 되므로).
- **presigned URL**: 이미지·파일 URL은 응답 시 발급(만료 5분), DB엔 S3 키만. 대상: BRD-05/06 · SRC-01/02 · SEC(preview)·INP-01 · CFM-03 · FIN-02/05 · LIB-01.
- **멱등·동시성**: `POST /jobs`는 `Idempotency-Key` 헤더 · `PATCH /jobs/{jobId}/blocks/{blockId}`는 `revision` 낙관적 잠금(409 REVISION_CONFLICT).
- **비동기 202 + taskId**: `/analyze`·`/sections/proceed`·`/render`·`/export/reupload-csv`·`PATCH /blocks`는 taskId 반환, 진행은 `GET /jobs/{jobId}/tasks` 폴링(2초). `/resume`(JOB-08)은 202 이지만 taskId 하나가 아니라 `JobResumeAccepted`(`retriedTaskIds` · `fallbackSectionIds` — 7.8 ⑤)를 돌려준다.
- **userFacingStatus**: 영문 enum 8종(`draft·analyzing·section_review·translating·reviewing·done·failed·archived`). 한글은 FE 표시용이며 API 값 아님.
- **파생 필드**(응답 전용·미저장): `verdictType`(배지 6종 파생)·`displayTop`·`scale`·`previewHeight`·`maxOriginalWidth`·`signals[]`·`uiStatus`·`stages[]`.

### 릴리스 스코프
| 마커 | 의미 | 스펙 반영 |
|---|---|---|
| 🟢 9월 | MVP must | 요청/응답 전체 |
| 🟡 9월(should) | FIN-07 CSV 재업로드 | 전체 |
| 🔵 12월 | 로드맵 | 경로·요약 포함, 상세는 최소 스키마 + `TODO` |
| 📌 조건부 | JOB-08 resume (PM 확정 대기) | 포함, 최소 스키마 + `TODO` → 11-28 계약 확정(7.8 ⑤ — 개수 미합산 규칙만 그대로) |

---

## 4. 오퍼레이션 개수 대조 (인벤토리 ↔ 스펙)

인벤토리 표기 = **59 오퍼레이션**(v3.4.0 57 + BRD-05 재설계 +2) · 🟢9월 46 · 🟡should 1 · 🔵12월 12 · 📌조건부 1(resume · **개수 미합산**).

| 도메인 | 인벤토리(API-*) | 스펙 | 일치 |
|---|---|---|---|
| AUTH | 6 | 6 | ✅ |
| BRD | 7 | 7 | ✅ |
| MST | 7 | 7 | ✅ |
| JOB | 8 (JOB-01~08) | 8 | ✅ |
| SRC | 4 | 4 | ✅ |
| ANL | 1 | 1 | ✅ |
| SEC | 4 | 4 | ✅ |
| INP | 2 | 2 | ✅ |
| CFM | 4 | 4 | ✅ |
| FIN | 7 | 7 | ✅ |
| LIB | 3 | 3 | ✅ |
| ADM | 7 | 7 | ✅ |
| **소계 (API-* 행)** | **60** | **60** | ✅ |
| 조건부 추가 `PATCH /jobs` | (인벤토리 §14) | 1 | 태스크 지침대로 포함 |
| **스펙 총 operations** | — | **61** | — |

- **59 = 60(API-* 행) − JOB-08 resume(📌·개수 미합산)**. 인벤토리 합계 규칙과 동일.
- **스펙 총 61 = 60 + `PATCH /jobs`**(태스크 지침: "조건부(JOB-08 resume, PATCH /jobs)를 스펙에 포함"). resume·PATCH /jobs 둘 다 📌 최소 스키마 + `TODO`. (현재: 둘 다 계약 확정 — PATCH /jobs 는 jobPatch, resume 은 11-28 7.8 ⑤. 이 개수 집계만 그대로 둔다.)
- 2차 소셜 로그인(`fix/auth-social-contract`): AUTH-06이 start(`authSocialStart`)·완료(`authSocial`) 두 오퍼레이션이 됐다. 이 표는 3.4.x 집계 그대로이고, 현재 스펙 오퍼레이션은 63개다.
- 릴리스 마커 집계(스펙): 🟢46 · 🟡1 · 🔵12 · 📌2(resume + PATCH /jobs). 이후 `PATCH /jobs/{jobId}`(jobPatch)는 draft-first 로 확정돼 🟢9월로 바뀌었다(2026-10-14 BE 구현).

---

## 5. 검증 결과 (redocly lint)

```
Woohoo! Your API description is valid. 🎉  — 0 errors
```

남은 **경고 1건(의도적)**:
| 경고 | 사유 |
|---|---|
| `no-server-example.com` (servers.url이 example.com) | 정본 규칙이 `https://api.pixate.example.com/v1`를 명시. 실제 호스트 확정 시 `servers`만 교체. **의도된 placeholder라 유지.** |

> `info-license`·`operation-4xx-response`·`no-unused-components` 경고는 license(Proprietary) 추가·모든 오퍼레이션 4xx 응답 보강·미사용 `ArtifactType` 제거로 해소함.

로컬 재검증:
```bash
npx @redocly/cli@1 lint docs/openapi.yaml
```

---

## 6. 미확정(TODO) 요약
스펙 내 `TODO` 주석으로 표시된 미확정 항목:
- **Error code 전체 15종** — 근거(회신문 종합 1-C-5) 확정 시 `Error.code`를 enum으로 고정.
- **🔵12월 스텁**: INP-02 · LIB-03 · ADM-01~07 — 상세 Request/Response 12월 확정. (AUTH-06 소셜 로그인은 2차에 계약 확정 — 7.1)
  JOB-01(`GET /jobs`)은 H0 최근 작업으로 계약 기록(PM 11-30 · 12-02 · FE 12-02 확인 — openapi `jobList` · `RecentJob`). 마지막으로 바뀐 때 = `COALESCE(job.last_changed_at, job.created_at)`(0022 열 — 단계 이동 · 블록 수정, 기록 없는 옛 작업은 조회 때 생성 시각 · 일괄 갱신 없음 — PM 12-02) — 7.8 ④ 의 `last_activity_at`(자동 취소 기산점)과 다른 값이다. 브랜드 목록(BRD-01) 순서도 이 값으로 서버가 정한다(M0 · M2 · H0). H0 · 브랜드 집계는 취소 · 카드 삭제 작업을 뺀다.
  LIB-02(`DELETE /library/{jobId}` — 보관함 카드 삭제)는 계약 기록(PM 12-02 · A 결정 12-02 · FE 동의 12-03 · 로컬 구현 · 미배포 — openapi `libraryDelete`). FE 동의 범위: 삭제 성공 · 이미 삭제한 본인 카드 재요청 = 204, 삭제 작업의 다른 접근 경로 = 404, 여러 장은 카드별 순차 요청(동시 1개), 204 만 성공 집계 · 404 는 목록 재조회로 정합 · 네트워크 · 5xx 실패는 미완료 카드만 재시도, 끝나면 보관함 · 최근 작업 · 브랜드 목록 재조회, 이미 받은 서명 링크의 남은 유효시간은 수용 · 새 다운로드는 404 로 차단. 이 동의는 복수 다운로드 · 부분 ZIP 계약까지 확정한 것이 아니다. 결과물 파일과 그 참조만 지우고(예외: A+ 결과 판 `aplus_result` — 모듈 · 텍스트 슬롯 CASCADE · 셀러 문구 · 번역문이 있어 함께 지운다, A 결정 12-02) 작업 행 · `status=done` 은 남기며, 소실 사유를 `job.content_removed_reason='deleted'` · `content_removed_at`(0022)에 기록한다(취소의 정본은 지금처럼 `status='cancelled'` — 이 칸에 쓰지 않음). 삭제한 작업은 셀러에게 없는 작업이라 `/jobs/{jobId}` 아래 모든 경로가 404 다. 204 = 삭제 상태 · 정리 재개 근거 기록까지이고, 저장소 파일 정리는 응답 뒤에도 이어질 수 있다. 정리 재개 근거는 같은 0022 의 `job.content_purge_keys`(참조 행을 지운 뒤에도 다시 지울 작업 접두사 밖 옛 키 목록 — 접두사 아래는 작업 id 로 다시 찾음)와 `job.content_purged_at`(정리 완료 확인 시각 · NULL = 미완료)이다. 복구 점검이 미완료인 삭제 작업을 7.8 ④ 의 취소 작업과 같은 감시 기간(`PIXLATE_PURGE_WINDOW_H`, 삭제 시각 기준)으로 다시 정리한다 — 커밋 뒤 프로세스가 멈춰도 같다. 다른 작업 · 공유 대상(브랜드 로고)이 참조하는 **그 파일만** 남기고(같은 접두사의 나머지는 지운다) 감사 detail 에 개수만 남기며, 남긴 파일이 있으면 정리 완료로 세지 않는다.
- **📌조건부**: JOB-08 `resume` — PM 확정 후 계약 채움. (`PATCH /jobs/{jobId}` 는 jobPatch 로 확정·구현됨) → 11-27: PM 정책 확정 · FE 계약 동의로 N4 작업 단위 재시도 계약을 채웠다(7.8 ⑤ 「N4 [다시 시도]」) → 11-28: 응답 세부 FE 합의로 **미확정(TODO) 항목에서 빠졌다**(스펙의 `TODO` 제거). 공개 경로 · JOB-05 연결은 로컬 구현(feature/job-auto-cancel · #157 미병합) · 미배포. 개수 집계(📌 · 미합산)만 그대로 둔다.
- **verify 노드 분리**(N2 판정 vs N4 규제검증) — 오케스트레이션 §15-1 미결(스펙엔 영향 없음).

## 7. 2차 통합(PRD v3.5.10 · 11/6) 확정 명세 공개 현황

`openapi.yaml`(명세 3.5.10 — PRD v3.5.10 기준 · 2차 통합 API 계약)은 2차 확정 계약 공개본이다 — FE·AI가 타입·Mock·화면 개발에 쓴다. 표기 규칙은 `openapi.yaml` 머리말 「2차 통합 반영 표기」를 따른다. 이 표의 구현 상태는 develop 기준이며 서버 배포 완료를 뜻하지 않는다.
운영 서버는 1.0.0 릴리즈 계약(명세 3.4.2) 기준이고, 2차 항목은 어느 서버(운영·dev 샌드박스)에도 아직 배포되지 않았다. 남은 계약 항목·3차 항목은 명세에 싣지 않는다(7.3·7.4). 전체 서버 구현 완료는 공개의 선행 조건이 아니다.
/preview 행은 그 구현 PR(#108) 머지를 전제로 적었다.

서버 상태 표기: `계약 확정·서버 구현 대기`(계약 확정, develop 서버 코드 없음) · `구현 완료·서버 배포 대기`(develop에 구현됨, 어느 서버에도 배포 안 됨) · `서버 배포·연동 확인 완료`(실제 서버 배포와 FE 연동까지 확인 — 지금 2차 항목 중 해당 없음) · `현행`(지금 운영 서버 동작, 3.4.2 계약) · `화면`(FE 동작). 구현 PR 안에서 남은 경로(`서버 미완료`·`미착수`)는 7.2에서 추적한다.

### 7.1 2차 공개 항목

| 항목 | 계약 근거 | 명세 위치 | 서버 상태 | 구현 PR |
|---|---|---|---|---|
| 번역문 같은 값 저장(no-op) | FE 합의 | blockPatch 「같은 값 저장」·예시 `sameValue`·`sameValueWhileRendering` | 구현 완료·서버 배포 대기 | #104 |
| 저장 공통(처리 순서·멱등 키·422/409/503·`Idempotent-Replayed`·CORS 노출) | FE 11-03·11-04 | blockPatch 「저장 공통」·`EditIdempotencyKey` | 구현 완료·서버 배포 대기 | #105(블록)·#107(섹션) |
| 저장 공통의 배치 항목(업무 검증 400·배치 요청 422·409 `not_render_target`) | FE 11-03 | blockPatch 「저장 공통」 7단계·오류 분류 | 구현 완료·서버 배포 대기 | `feature/block-layout-adjust` |
| 409 구분(`error.code` + `details.reason`) | FE 11-04 | `Error.details` | reason별 — 구현 완료·서버 배포 대기: `idempotency_key_reused`·`job_not_editable`·`n3_excluded_section`·`restore_basis_missing`·`not_render_target` / 구현 완료·서버 배포 대기(`feature/confirm-ack-task-id`): `acknowledgement_mismatch`·`acknowledgement_outdated` / 구현 완료·서버 배포 대기(기본 꺼짐): `check_not_settled` | #105·#107 / `feature/translate-check-connect` |
| 섹션 제외·복원(revision·같은 상태 변경 없음·복원 의미·전체 Section 응답·근거 없는 복원 409) | FE 11-03·PM | sectionPatch·`Section.revision`·`SectionPatch`·예시 `n3ExcludedInN5` | 구현 완료·서버 배포 대기 | #107 |
| N5 복원 때 미리보기 시도 확보 | FE 11-03·PM | sectionPatch | 구현 완료·서버 배포 대기(하류 실행 없는 섹션은 서버 미완료) | #108 |
| N5 복원 때 검사 시도 확보 | PM 11-04 | sectionPatch·confirmReview 「규칙 검사 연결」 ④ | 구현 완료·서버 배포 대기(기본 꺼짐) | `feature/translate-check-connect` |
| N5 섹션 Undo/Redo | FE 11-03 | sectionPatch | 화면 | — |
| 실행 취소·재실행 — 전용 API 없음, 현재 revision으로 다시 저장 | PRD F-CFM-03 | blockPatch·예시 `changed` | 현행 | — |
| 블록 배치 저장(`layoutAdjust`·생략/null·2차 정규화·범위 400·`not_render_target`·원자성) | FE 11-03 · 정규화 FE 수용·AI 동의 11-04 | blockPatch 「블록 배치」·`BlockPatch.layoutAdjust`·`LayoutAdjustPatch`·`LayoutBox`·`LayoutAdjust`·`TextBlock.layoutAdjust`·요청 예시 7개·응답 `layoutOnly`·오류 예시 3개 | 구현 완료·서버 배포 대기 | `feature/block-layout-adjust` |
| 배치 화면 조작([+][−] 0.05·박스 중심·경계 안쪽 이동·스냅·Undo 50단계·계산식) | PM F-CFM-15·FE 계산식 동의 | blockPatch 「블록 배치」 | 화면 | — |
| 배치만 바꾼 저장은 「사용자수정」이 아님 | PM | `TextBlock.blockStatus` | 구현 완료·서버 배포 대기 | `feature/block-layout-adjust` |
| content.csv 배치 5열 | PM(F-CFM-15 H109) | exportCreate | 구현 완료·서버 배포 대기 | `feature/block-layout-adjust` |
| 기존 배치 박스(출처 불명) — 보존·그 박스로 렌더, 해제 = 원본 bbox(`layoutAdjust` null → null이어도 revision+1·재렌더), Undo = 이전 적용 박스를 셀러 조정으로 저장, 해제 재전송 3경우 | FE 11-09 | blockPatch 「블록 배치」 | 구현 완료·서버 배포 대기(FE 구현·dev 연동 검증 전) | `feature/block-layout-adjust` |
| 글자 픽셀이 섹션 안에 없는 렌더도 넘침으로 채택(2차 기존 규칙 유지, 서버 내부 관측 기록만), 렌더러 예외는 기존 실패 경로. **N6 최종 렌더는 PM 12-01 · 12-02 로 바뀜** — 섹션 밖 잘림 = 경계 이탈 실패 `IMAGE_BOUNDARY_EXCEEDED`(7.8). N5 미리보기는 이 행 그대로 | PM 11-09 · 12-02 | `LayoutAdjustPatch.fontScale` | 구현 완료·서버 배포 대기(PM 전제인 N5 미리보기 갱신·넘침 표시의 FE 연동 확인 전) | `feature/block-layout-adjust` |
| 규칙 검사 연결(활성 검사 = 규칙 검사, 등록 단위, 등록 보장 ①~④, 보조 복구, 박스·배율·제외·복원만으로는 재검사 안 함) | PM 11-04·AI 회신 | confirmReview 「규칙 검사 연결」 | 구현 완료·서버 배포 대기(기본 꺼짐). 등록 보장 ⑤(배포 때 기존 N5 일괄 등록)는 대상 정책 미정 | `feature/translate-check-connect` |
| 검사 상태 5값·FE 처리, `check.inputKey`(불투명 문자열, 같은지만 비교) | FE 11-03·AI 11-04 | `BlockCheck`·`TextBlock.check` | 구현 완료·서버 배포 대기(기본 꺼짐)(FE 연동 전) | `feature/translate-check-connect` |
| 검사 중 확정 거절(409 `check_not_settled`·`details.blocks`·`registeredBlockIds`)·버튼 비활성 | PM 10-29·FE 11-04 | confirmReview·예시 `checkNotSettled` | 구현 완료·서버 배포 대기(기본 꺼짐). `registeredBlockIds` 문구·FE 처리 확인 대기 | `feature/translate-check-connect` |
| 검사 최종 실패는 서버가 추가 확인을 요구하지 않고 확정 통과(서버 확인 이력 · 새 확인 API · 확정 409 없음, 필수 확인은 `translation_failed`만). 12월 규칙 검사 실패 · 미해결 규제 경고의 확정 확인은 FE 화면 정책(서버 계약 아님) | PM 11-04 · PM 12-02 | confirmReview 「검사가 최종 실패한 블록」·`BlockCheck.state` | 구현 완료·서버 배포 대기(기본 꺼짐) · FE 화면 확인은 화면 | `feature/translate-check-connect` · 문구 `feature/preview-last-overflow-signals` |
| 검사 신호 연결 — 강제 용어 미적용 → `mandatory_term_unapplied`, 원판정 regulated·conditional → `prohibited_expression`(allowed·그 밖 값·원판정 없는 이전 저장분은 신호 없음), 원판정 값 저장 보존 | 기존 계약(API 6-11 확인) | confirmReview 「규칙 검사 연결」·`SignalCode` | 구현 완료·서버 배포 대기(기본 꺼짐) | `fix/check-signals` |
| 검사 신호는 settled일 때만 | API 권고(6-11) · FE 12-01(최신성 = `check.state` · `inputKey`, revision 아님) | `BlockCheck.inputKey`·confirmReview | 구현 완료·서버 배포 대기(기본 꺼짐) | `fix/check-signals` |
| 규칙 규제 신호 = 블록 × 검사 항목 — `itemKey`(블록 안 사전 `external_id` · 채택 때 flag에 보존) · `locations[{problemText, start, end}]`(문제 표현은 늘 보존 · 좌표는 현재 `trans1` 기준 UTF-16 반개구간, 서버 내부 SHA-256 대조 · 구간 문자열이 맞을 때만, 아니면 `start` · `end` 둘 다 null — 좌표 = 강조 가능 여부, 최신성은 `check.state` · `inputKey`) · 목록 키 (blockId, code, itemKey) — 한 응답 안에서만 · SHA 비공개 · 이전 저장분은 `itemKey` null 한 신호에 여러 표현(추정 · 숨김 · 자동 재검사 없음) · 강제 용어는 블록 × 코드 1개 유지 · 규칙 사유 `reason` = 검사 요청 때 고정한 사전 묶음의 사유 원문(없으면 null, 채택 때 저장) · 금지/조건부 구분 `regulationVerdict`(regulated · conditional = 사전 원판정값, 칩은 이 사전값 기준 · 이전 저장분에 섞이면 null = 공통 경고) | FE 11-27 · 11-30 · 12-01 · 12-01 후속(F-1~F-4) · AI-10 · AI-30 · AI-31(12-01) · PM 12-02(규칙 사유 이번 출시 제공) | `ReviewSignal.itemKey`·`ReviewSignal.locations`·`ReviewSignal.reason`·`ReviewSignal.regulationVerdict`·confirmReview 「신호 단위 · 항목 · 위치」 | 구현 완료·서버 배포 대기(기본 꺼짐). LLM 축(판단 이유 · `unverifiedConditions` · `condition_unverifiable` 칩)은 LLM 연결 때 | `feature/preview-last-overflow-signals` |
| 셀러가 고칠 수 없는 검사 오류(용어 공급 실패·강제 용어 충돌·`input_invalid`·`bundle_invalid`·사전 묶음 변환 실패·검사 보고/요청 무결성)도 failed — 확정 통과(등록 불가 섹션도 N4에서 멈추지 않음), 다른 섹션 조회·편집 유지. 범위: 실행된 시도는 서버가 고정한 대상 블록, 섹션 공통 공급 실패는 섹션, 블록 하나의 충돌(강제 용어끼리 · 금지/허용 같은 구간)은 그 블록만 — 나머지 블록은 실제 검사(7.2 ⑨) | PM 11-10 | `BlockCheck.state`·confirmReview | 구현 완료·서버 배포 대기(기본 꺼짐) | `feature/translate-check-connect` |
| 미리보기 재렌더 중 확정 허용·넘침 경고 비차단 | PM | confirmReview | 현행 | — |
| 미저장 번역문 확인창 | PM | confirmReview | 화면 | — |
| 필수 확인 = `translation_failed`, `mandatory_term_unapplied` 제외, 블록·코드 단위 한 번 확인 | PRD F-CFM-09·PM 재확인 11-04 | ConfirmRequest | 현행 | — |
| `translation_failed` 확인 기준 `taskId`(선택 필드) | FE 11-04 | `ConfirmRequest.acknowledgedWarnings[].taskId`·`ReviewSignal.taskId`·예시 `acknowledgeTranslationFailed` | 구현 완료·서버 배포 대기(생략 = 기존 판정, 명시적 null = 422) | `feature/confirm-ack-task-id` |
| LLM 규제 판정 공개 상태 · 신호 — 블록 `llmCheck`(규칙 `check`와 같은 모양 · 다섯 값 · 독립, 확정을 막지 않음), 같은 `prohibited_expression` 신호(블록 × `itemKey`)의 LLM 축 `judgment` · `undeterminedReason` · `judgmentReason`(LLM 판단 이유) · `unverifiedConditions`(따로 표시). `reason` = 규칙 사전 사유(덮어쓰지 않음) · `regulationVerdict` = 판정 당시 고정 사전값 · 축마다 최신(settled)일 때만 · 두 축 모두 최신이고 같은 고정 묶음일 때만 한 신호로 결합 · 최신 규칙 신호는 LLM 진행 · 실패와 관계없이 유지 · 실패 표시는 서버가 지정한 검사 대상 블록에만 · 근거 · 문맥 부족은 「검사하지 못했습니다」(진행 중과 구분, 확정 영구 차단 없음). 진행 중 버튼 비활성은 FE 화면 정책(서버 확정 409 · 확인 이력 없음) | FE 12-03 · PM 12-02 · AI-11 · 12 · 12-1 · 30 · 31 · 사용자 결정 12-02 | `TextBlock.llmCheck` · `ReviewSignal` LLM 축 · confirmReview 「LLM 규제 판정 연결」 | 구현 완료·서버 배포 대기(기본 꺼짐 — 실제 모델 연결 · 운영 활성화 전에는 `llmCheck: null`) | 미커밋(브랜치 미정) |
| LLM 검사 실패 · 재시도 · 오류 코드 · 미등록(BE 결정 12-03 · 사용자 지시) — **재시도**: 자동 재실행 · 만료 복구 재계산 없음(E7), 사용자 수동 재시도도 없음(검사 작업 `verify`는 재시도 API 대상이 아니다 — 기존 `task_type ∈ {translate, render}` 그대로, `maxRetry: 0` · `retryable: false`). 같은 입력의 최종 실패는 그대로이고 의미 입력이 바뀔 때(번역문 수정 · 섹션 복원 · 확정 화면 복귀) 새로 검사한다. failed는 확정을 막지 않으므로 재시도 경로를 두지 않는다. **오류 코드**(`/tasks` `errorCode`, 새 공개 필드 없음): AI 실패 보고 = `TRANSLATION_REVIEW_{KIND}`(AI 실패 분류 `failure.kind` 대문자 — 예: `MODEL_CALL_FAILED` · `RESPONSE_INVALID` · `INPUT_INVALID` · `BUNDLE_INVALID`, 규칙 검사 `TEXT_CHECK_{KIND}`와 같은 방식), 실행 때 요청 조립 불가 = `AI_ADAPTER_UNAVAILABLE`, 워커에 API 키 없음 = `TRANSLATION_REVIEW_CONFIG_INVALID`(AI `config_invalid` — 호출 없음), 요청 객체 저장 실패 = `CHECK_REQUEST_STORE_FAILED`, 요청 객체 유실 · 훼손 · 읽기 실패 = `CHECK_REQUEST_MISSING` · `CHECK_REQUEST_HASH_MISMATCH` · `CHECK_REQUEST_READ_FAILED`, 보고 무결성 = `CHECK_RESULT_INCOMPLETE` · `CHECK_RESULT_INVALID`, 채택 거절(그 입력의 결과 아님 — 상태 판정에서 시도 없음으로 봄) = `INPUT_CHANGED` · `CHECK_KEY_UNAVAILABLE`, 고정 묶음 인계 없음 = `INPUT_MISSING`, 예상 밖 예외 = `TRANSLATION_REVIEW_UNEXPECTED`(기존 `{STAGE}_UNEXPECTED` 규칙) — 규칙 검사 `CHECK_*`는 같은 뜻으로 쓴다. 모두 「⚠ 검사하지 못했습니다」(failed)이고 FE는 코드로 화면을 나누지 않는다. **미등록**: in_progress 로 남기지 않는다 — 키 계산 불가 · 요청 조립 실패는 시도 없이 failed(`inputKey` null), 요청 지문 계산 불가는 시도 없이 failed(현재 키), 요청 객체 저장 실패는 실행하지 않은 시도(`CHECK_REQUEST_STORE_FAILED`)로 failed. 어느 것도 완료 · 검사 불필요로 세지 않고 신호를 내지 않으며, N4→N5 는 기다리지 않는다 | 사용자 지시 12-03(7.1 수동 재시도 · 7.2 오류 코드 · 7.3 미등록 닫기) · E7 · PM 11-10 | `TextBlock.llmCheck` · `/tasks` | 구현 완료·서버 배포 대기(기본 꺼짐) | 미커밋(브랜치 미정) |
| 최초 번역근거 `translationBasis` — 번역 당시 서버가 모델에 제공한 규제 대체 표현 지시 · 용어집(용어 예문 제외), `state` 3값(`available`은 항목 1개 이상일 때만), A+ 원문 카드는 출처 블록 근거를 블록별로 표시(칸 단위 합산 없음). 일부 원천만 확인된 옛 작업은 확인된 항목만(PM K1 12-08). 규제 검사 사유(`signals[]`)와 별개. 서버 흐름은 아래 「최초 번역근거(translationBasis)」 | 사용자 결정 12-08 · PM P2~P6 · PM 12-08(범위 축소 · K1) · FE C2~C5 동의 12-08 | `TextBlock.translationBasis` · `TranslationBasis` · `TranslationBasisDictionaryAlternative` · `TranslationBasisGlossaryTerm` | 구현(미병합) | `feature/translation-basis` |
| 확인 기록 감사 로그 — 대상은 확정 요청의 필수 확인(`translation_failed`)뿐. 12월 규칙 · LLM 경고와 검사 실패 확인은 FE 화면에서만 하며 서버 기록 대상이 아니다(PM 12-02) | PM C3 · PM 12-02 | ConfirmRequest | 계약 확정·서버 구현 대기(대상·action 이름·revision 의미 미정) | 미정 |
| 섹션 실행 실패 출력 — 인페인팅 실패 = 원본 위 번역문, 이전 성공 이미지가 있는 N5 재렌더 실패 = N6에서 확정 번역문으로 다시 렌더 | PM 11-04 | confirmReview 「섹션 실행 실패의 출력」 | 현행 | — |
| 표시 결과 없이 렌더 시도가 실패한 섹션의 N5 원본 표시(화면 표시 조건 — N4 렌더 실패 판별이 아니다. N4 판별·N6 출력은 P14·P15) | PM 11-04·FE(client PR #44) | confirmReview 「섹션 실행 실패의 출력」·reviewPreview 「표시 결과가 없을 때」 | 화면 | — |
| category leaf만 허용 — 값이 실려 올 때 생성·수정에서 확인(생략·null = draft 미선택 허용), 없는 id·상위 분류 = 400 `VALIDATION_ERROR` `details.fields`(loc `body.categoryId`, reason 없음), 매핑 없는 leaf는 통과(common), 저장된 상위 분류는 보정·재검사하지 않음. 최초 분석(N1 — [중단]으로 돌아온 작업 포함)은 저장된 categoryId 필수·지금 leaf(같은 400 형식, 기존 분석 게이트 뒤·실행 생성 전), N2 실패 재시도는 기존 작업 재시도 호환을 위한 예외로 확인하지 않음 | PRD F-SRC-04 J41①② · 검증 시점·형식·최초 분석 조건 2026-11-12 결정(사용자) | `JobCreate.categoryId`·`JobPatch.categoryId` | 구현 완료·서버 배포 대기 | `fix/job-category-leaf` |
| `/master/categories` 응답을 명세의 `Category` 평면 배열(`parentId`로 연결)로 정정 — 이전 서버는 중첩 트리(`children`)라 화면이 대분류를 leaf로 볼 수 있었다 | OpenAPI masterCategories(정본) | masterCategories·`Category` | 구현 완료·서버 배포 대기 | `fix/job-category-leaf` |
| N3 포함 섹션 판정(목록도 판정 전부) | PRD F-SEC-02·F-SEC-04 | `Section.verdicts`·`SectionList`·sectionList | 계약 확정·서버 구현 대기 | 미정 |
| N3 원래 순서(`sectionOrder` 정렬)·섹션 카드 버튼 | PRD F-SEC-02·F-SEC-03 | `Section.sectionOrder`·`SectionPatch` | 현행(정렬·버튼은 화면) | — |
| OTC 종류 규칙 — 신규 OTC·복합 작업 종류 필수, 고른 종류 기준 검사(공통 전부 + 다른 종류 화장품 행 + 같은 종류 OTC 행), 종류 없는 기존 작업 현행 유지, 임시 M020·이력·재평가·백필 없음(11-04 임시 M020·2차 M020 적용 규칙 ①~⑥ 대체), 고를 종류가 없는 국가는 필수 확인 제외(종류 없이 현행 검사 — 미국 종류를 다른 국가에 쓰지 않음), 국가와 종류를 한 요청에 바꾸면 바뀐 국가 기준으로 확인 · 맞지 않으면 요청 전체 미반영 | PM 11-04(분류 변경 규칙)·PM 11-30(나머지)·FE 12-03(필드·오류·초기화·기존 작업 제외·켜는 순서)·사용자 12-03(선택지 없는 국가 · 동시 변경) | `JobPatch.regulatoryClass`·`otcMonograph`(JobCreate·JobPatch·Job)·masterOtcMonographs·`OtcMonograph`·analyzeStart 「OTC 종류 조건」 | 서버 구현 · 서버 배포 전 — 사전 열쇠(0020, develop 병합·dev 적재)·작업 열과 신규 작업 표시(0024)·종류 선택 저장·자동 해제·분석 고정 입력·종류 기준 묶음 연결. 규제 행 전달 형식은 AI 정적 검토 확인(2026-12-02). **FE 12-03 동의:** 필드 이름·형(`otcMonograph` string·null), 오류 형식(400 `VALIDATION_ERROR` · `loc [body, otcMonograph]`), 필수 대상(종류 필수 스위치 `PIXLATE_OTC_MONOGRAPH_REQUIRED`를 켠 뒤 만든 OTC·복합 작업 — 기존 작업 제외), 국가 변경·화장품/잘 모름 전환 시 해제(OTC↔복합 유지), 켜는 순서(서버 배포 → FE 배포 → dev 저장·복원 확인 → 필수 검사 켬 — 지금 꺼짐). 선택지는 FE 기존 화면 4개 — 목록 API(masterOtcMonographs)는 FE 가 쓰지 않음(서버 내부 기준과 같은 출처) | `feature/otc-monograph-save` |
| 작업 생성 시점·책임 동의, `consentId` 미사용 | PRD F-ACC-04 | jobCreate·consentCreate | 현행(동의 체크는 화면) | — |
| `Seller.email` null 허용(소셜 계정 대비 — 계정은 제공자 + 회원번호로 구분, 이메일은 식별에 쓰지 않음), 이메일 간이 로그인(개발용)은 local 계정만 찾고 만듦 | PRD F-ACC-05 · FE 회신 11-09(타입 수용) · PM 11-09(이메일 수집·용도) | `Seller.email`·authLogin·authMe | BE 병합·dev 배포 완료(release/1.1.0)(소셜 로그인 API는 아래 「소셜 로그인」 행) | `feature/auth-account-identity`(#123) |
| 로그인 세션(S안) — **정본 「refresh 서버 상태 없음」 변경**: 로그인마다 서버 세션(Redis), access는 세션에 묶여 요청마다 확인, refresh 쿠키 회전(동시 요청 하나만 성공·30초 유예·재사용 시 그 세션 폐기·거절은 Set-Cookie 없음), 비활성 7일·최대 30일, **활동 = 로그인·refresh 성공만**(시연용 허용 — 실제 조작 기준 정책과 다름), 로그아웃 = 자격이 가리키는 살아 있는 세션만 폐기(쿠키는 서명이 맞으면 세대와 관계없이 식별), 유효한 refresh 쿠키만으로도 로그아웃(계약 — FE 요청), 이미 종료된 세션의 재로그아웃 204(FE 11-10), 검증할 수 없는 자격은 401 `invalid_token`·무변경, 같은 브라우저 재로그인은 이전 세션 폐기, 세션 없는 이전 access 401, 저장소 장애 503(사유 없음) | PM 11-09(7일·30일·서버 무효화)·11-10(다중 탭·로그아웃·refresh 활동 허용) · 2026-11-10 구현 방향 결정(BE·사용자 — PM 회신만으로 확정 아님) · FE 회신 11-10(화면 흐름 수용) | 공통 규칙 「로그인 세션」·authLogin·authRefresh·authLogout | 구현·시험 완료(#124) · BE 병합·dev 배포 완료(release/1.1.0) · production FE 세션 연결은 로컬 가짜 제공자 검증 완료(P1) · 실제 제공자·배포 HTTPS 미검증. Origin 허용 목록 검사(`PIXLATE_AUTH_ORIGINS`, 비면 거절). access 수명은 `JWT_TTL` 우선(기본 15분). 재사용 탐지 = 세대 + 서명(더 오래된 발급 refresh도 `refresh_reused`로 그 세션 폐기, 서명이 틀린 값은 아무것도 바꾸지 않음). **한계:** 같은 쿠키 동시 재로그인은 새 세션 둘(개발용 — 한 브라우저 한 계정 완전 보장 아님). **FE 11-10 합의:** refresh 뒤 `/auth/me` 확인 순서, 경합 복구 수치(대기 2초·갱신 2회·원 요청 1회·잠금 10초), `origin_not_allowed` 401, 저장소 장애 503 사유 없음, 로그아웃 결과별 처리. refresh 실패별 처리(503 = 세션 종료로 보지 않음·자동 반복 없음 — 서버 상태는 회전 전/후 실패에 따라 다름, `reused`·`invalid` = G1, `rotated` 한도 초과 = G1이지만 서버 세션 유지). 로그아웃 네 항목(같은 계정 두 세션·만료 access·유효 Bearer + 검증 불가 쿠키·자격 없음 204) 사용자 11-10 확정. 검증 불가 쿠키만 있는 로그아웃 = 401 `refresh_invalid` + 쿠키 삭제, 그 값으로는 세션 폐기 없음, FE는 대기 해제·G1·정상 로그아웃과 구분(FE 11-10 최종 합의 · 구현 완료 · 연동 검증 대기). 함께 온 소셜 결속을 서버에서 확인하면 그 결속의 진행 중 로그인·결속 세션은 정리(11-11 결함 수정 — C, 응답 동일, 결속 처리 중 저장소 장애는 503). 로그아웃 세부 중 PM 확정은 정상·다른 계정 두 세션, 나머지 네 항목은 사용자 11-10 확정, 검증 불가 쿠키만은 FE 11-10 최종 합의 | `feature/auth-session`(A #123 위) |
| 브랜드 생성 시점 스냅샷 | PM 11-04 | jobCreate | 계약 확정·서버 구현 대기 | 미정 |
| `/blocks`의 `overflow`는 유지하되 넘침 판정에 쓰지 않음 | FE | `TextBlock.overflow` | 현행 | — |
| `/preview` 공통 렌더 입력·현재 시도/표시 결과·입력 지문, `/blocks` 섹션 입력 지문·지문 A·B·C 비교 | FE 11-04·11-05 | reviewPreview 「렌더 입력과 시도·결과」·응답 예시 6개·`PreviewRender*`·`TextBlock.sectionInputFingerprint`·blockList | 구현 완료·서버 배포 대기(#108 머지 전제). 서버 미완료 1건: ① 하류 실행 없는 N5 섹션의 미리보기 확보. ② 적용 박스를 읽을 수 없는 섹션의 렌더 실패 기록은 구현(#157 · 미병합 · 서버 배포 전 — 7.2 ②) | #108 |
| `/preview` 키 제공 규칙 — `required` 키 항상, 상태별 null(외곽 8키·섹션 16키) | #100 계약안·FE 11-05 | `ReviewPreview` 「키 제공 규칙」 | 구현 완료·서버 배포 대기 | #108 |
| 배치 요청의 `trans1` 필수(현재 공개안) — 생략 허용은 후속 협의(7.3) | FE 11-03 | `BlockPatch`·blockPatch 「블록 배치」·예시 `missingTrans1` | 현행(현행 서버도 `trans1` 필수) | — |
| 서버 렌더러의 FE 공통 렌더 일치(HTML/Playwright·번들) | 실행계획 BE 8번·R-18 | `PreviewRenderer` — 현행 Pillow·`bundleId = null`·자간 미적용 | 미착수(7.2 ③) | 미정 |
| 소셜 로그인(카카오·Google) — start·완료, 자동 가입, 제공자+회원번호 식별, FE 콜백 `/login/callback/{provider}`, PKCE·state·nonce 서버 관리, 한 브라우저 한 세션 교체, 완료 응답 = `LoginResponse`(신규·기존 같은 모양), 오류 `error.code` + `details.reason` (`UNAUTHORIZED`: `state_invalid`·`provider_auth_failed`·`origin_not_allowed` / `DUPLICATE`: `login_in_progress` / `SERVICE_UNAVAILABLE`: `provider_unavailable` 또는 사유 없음), 완료 요청은 같은 코드로 재전송하지 않음, 의도적 비활성 404 · 켰지만 필수 설정 오류 503(공개 오류에 비밀·설정값 없음). **FE 보장과 서버 내부 값 구분:** 시도 수명(C 초기 기본값 10분)·점유 상한(C 초기 기본값 60초)은 서버 설정이며 공개 계약이 아니다 — 명세에는 「수명이 지나면 `state_invalid`」「409는 끝없이 이어지지 않음」「상한 뒤 늦은 제공자 응답은 세션을 만들지 않음」만 싣는다. FE 대기 종료는 FE 요청 timeout | PRD F-ACC-05 · PM 11-09·11-10 · FE F-A 회신 · FE 기술 확인 회신 11-10(F6·start·F7) · 사용자 11-10(U6, 10분·60초 초기 기본값 채택) | 공통 규칙 「소셜 로그인」·authSocialStart·authSocial·`Error.details`·`SocialStartResponse`·`SocialLoginRequest`·`LoginResponse` | 계약 확정·구현·대역 시험 완료(C #128) · BE 병합·dev 배포 완료(release/1.1.0) · production FE 세션 연결은 로컬 가짜 제공자 검증 완료(P1) · 실제 제공자·배포 HTTPS 미검증. 공개 계약(요청·응답·오류·FE 보장)과 서버 보장(브라우저 세션 교체·로그아웃 뒤 늦은 완료 차단·점유 만료·늦은 제공자 응답)을 구분 — 서버 보장은 C에서 구현해 제공자 대역·실제 Redis 경합 시험으로 확인, 브라우저 연동은 로컬 가짜 제공자로만 확인(P1)·실제 제공자 연동 검증 전. 10분·60초는 실제 제공자 코드 유효 시간·외부 호출 timeout과 대조해 C에서 검증 | `fix/auth-social-contract`(#126 명세) · `feature/auth-social`(#128 구현) |
| 간이 로그인 환경별 차단(U7) — 서버 설정 `PIXLATE_AUTH_LOCAL_LOGIN` = `enabled`·`disabled`(미설정 = `enabled`, 빈 문자열 포함 그 밖의 값 = API 기동 실패, 오류 메시지에 입력값 없음). `disabled`면 authLogin 404 `NOT_FOUND` — 새 간이 로그인 발급(판매자·세션·refresh 쿠키)만 막고 본문 필드 검증보다 먼저 판정(빈 본문·필드 누락도 404, JSON 문법 오류는 기존 422). 이미 발급된 세션(local 포함)·refresh·로그아웃·소셜 로그인은 바꾸지 않는다 | 사용자 11-13(U7 결정) | 공통 규칙 「소셜 로그인」 끝 · authLogin | 구현(이 변경)·dev 환경 미적용 — 팀원용 session 환경은 `disabled` 명시 + 외부 공개 전 FE 프록시 경유·BE 직접 모두 차단 확인. 기존 local 세션 정리는 별도 운영 작업 | `fix/auth-local-login-gate` |
| 로그인 허용 목록(시험 기간 운영 설정, 12/7 최종 발표까지 · PRD 밖) — 스위치 `PIXLATE_AUTH_ALLOWLIST` = `enabled`·`disabled`(미설정 = `disabled`, 그 밖의 값 = API 기동 실패)와 허용 이메일 목록 `PIXLATE_AUTH_ALLOWED_EMAILS`를 따로 둠. 켜짐 + 빈 목록 = 아무도 안 됨. 매 로그인(authSocial·authLogin)과 갱신(authRefresh)에서 검사, 목록 밖 = 401 `UNAUTHORIZED` + `account_not_allowed`(소셜·간이 로그인은 계정·세션을 만들지 않음, 갱신은 그 세션 폐기·Set-Cookie 없음). 목록에서 빼기만 하면 이미 발급된 access는 수명까지 유효(갱신 거절로 세션이 폐기되면 그 세션의 access도 다음 요청부터 401). 판정은 제공자 구분 없이 이메일만 비교. 서버 로그(API 계약 아님): **허용 목록 활성화 시 이메일 기록** — 스위치가 켜져 있으면 로그인·계정 생성·거절 로그에 판정·처리에 쓴 이메일을 `%r`로(한 줄 유지) 남기고, 꺼져 있으면 이메일 필드를 생략(판매자 id·제공자는 유지, 계정 생성 전 거절은 판매자 id 없음). 환경 구분 규칙이 아니라 스위치 규칙이며, 스위치를 꺼도 이미 남은 로그는 지워지지 않음 | PM 11-18(Google 테스트 중이라도 기본 범위만이면 목록 밖 계정 로그인 — 제공자 쪽으로 막을 수 없음) · FE 11-18(응답 형태 수용 — 로그인은 G1에 남아 안내, refresh 는 자동 갱신 중단·인증 초기화 뒤 G1 안내) · 사용자 11-19(이메일 로그는 허용 목록 켜짐일 때만) | 공통 규칙 「로그인 허용 목록」 · authSocial · authLogin · authRefresh | 계약 확정·구현·dev 배포(6b96562, 스위치 꺼짐) — FE 안내 분기는 FE release/1.1.0 반영 예정(반영 전에는 일반 401 처리) · 이메일 로그는 `fix/auth-login-log-email`(release 미병합) | `fix/auth-allowlist` · `fix/auth-login-log-email` |
| HTTP `error.code` 15종 정리 — 서버 코드 11개를 공통 코드와 `details.reason`·`details.fields`로 변환(7.7) | FE 11-06 | `Error.details` | 구현 완료·서버 배포 대기 | `fix/int2-error-cancel-contract` |
| 작업 취소 200 `{jobId, status}`·반복 취소 200·없는 작업/남의 작업 404 | FE 11-06 | jobCancel | 현행(서버 변경 없음, 명세·시험 보완) | `fix/int2-error-cancel-contract` |
| `isExcluded` true·false·null 구분, null만으로 새 편집 차단 정책을 만들지 않음 | FE 11-06 | `TextBlock.isExcluded` | 현행 | — |

#### 최초 번역근거(translationBasis) — F-CFM-04

[F-CFM-04 · 사용자 결정 12-08 · PM P2~P6 · FE C2~C5 동의 12-08 · 구현(미병합)] 응답 계약(필드 · `state` · 정렬 · 중복)의 정본은 `openapi.yaml` `TextBlock.translationBasis` · `TranslationBasis`다. 이 절은 서버가 그 값을 만드는 흐름과 내부 기록만 적는다. 서버 반영 전 응답에는 키가 없다(FE 「—」).

**두 기능은 별개다**
- 규제 검사 사유 — 번역 **뒤** 검사가 만든 사유(`signals[]` · `judgmentReason` · `unverifiedConditions` · `llmCheck`). 최초 번역근거에 넣지 않는다.
- 최초 번역근거 — 번역 **당시** 서버가 모델에 **제공한** 규제 대체 표현 지시 · 용어집 정보. AI가 만든 근거 문장이 아니다(성공한 번역의 AI 출력은 번역문뿐, 번역 출력 `reason`은 실패 사유). 반영 확인이 아니므로 「지시」 · 「제공」으로 설명한다(PM P3). AI 보고 `applied_instructions`는 넘긴 지시 ID 그대로라 계산에 쓰지 않는다.

**원천(1.2.0 — PM P2)** — 현지 부적합 판정 사유 · AI 작성 근거 문장은 넣지 않는다.
| 원천 | 읽는 곳 |
|---|---|
| 규제 대체 표현 지시(블록 · 사전 ID · 매칭 문자열) | 번역 시도 명세 `input_manifest.supply.instructions`(수정 불가 — 0008) |
| 대체 표현 · 사유 · 조문 · 출처 주소 | 그 시도가 쓴 고정 사전 묶음(`supply.bundle_handoff_id` · `bundle_sha256` 대조) — 현재 사전이 아니다 |
| 용어(강제 · 참고 — 예문 제외) | 번역 인계 `task_handoff.payload`의 내부 키 `basis`(아래) |

**내부 키 `basis`(응답 계약 아님)**
- 형식: `{rule: "translation-basis@2026-12-08.1", glossary_rules: <SELECT_RULES_VERSION>, blocks: {<block_key>: {glossary: [{glossary_id, term_ko, term_target, enforcement}]}}}`. 필수 = `rule` · `glossary_rules` · `blocks`. `blocks`에는 그 시도의 번역 대상 블록이 모두 있다(용어 0개면 빈 배열 — 「없음」과 「기록 없음」 구분).
- `rule` = 이 형식과 블록별 선별 방식의 판. 형식 · 선별 방식이 바뀔 때만 올린다. 읽는 쪽은 아는 `rule`만 쓰고, **모르는 `rule`은 `basis` 없음과 같이** 다룬다.
- 대체 표현 지시는 `basis`에 다시 넣지 않는다(시도 명세를 그대로 쓴다). 마이그레이션 · 새 테이블 · 열은 없고 JSONB 안 내부 키 1개 추가다. 모델 입력 · 명세 대조 · AI 계약은 바뀌지 않는다.
- 보존 조건: ① 실행 때 고정 해시 대조를 통과해 **모델 호출에 넘긴 바로 그 공급**에서 만든다 ② 모델 호출 뒤 용어집을 다시 조회해 붙이지 않는다 ③ 조회 때는 **채택된 블록의 출처 인계**(`applied[].source_handoff`)의 `basis`만 쓴다(채택되지 않은 인계 · 다른 시도의 것은 보지 않음). `basis`가 없는 인계(배포 전 · 실패 인계)는 오류가 아니라 아래 옛 작업 경로다.
- 이유: 조회 때 계산만으로는 용어집 재적재(행 `version` 증가 · 은퇴) 뒤 근거가 사라진다.

**블록별 출처 찾기(「최초」 — PM P4)**
- 실행 = `latest_run(job, 'downstream')`(가장 최근 하류 실행). N3 재진행은 새 실행이라 이전 실행 인계를 보지 않는다.
- 그 실행 · 섹션의 `translate` 시도 중 채택 인계의 `verify_result.applied`를 인계 id 순으로 훑어 블록별 **마지막** 항목을 쓴다. `status=done`만 보지 않는다 — 부분 실패(TRANSLATE_PARTIAL) 인계도 채택이고 `applied`가 있다.
- 부분 재번역에서 보존된 블록은 재시도 인계의 `preserved`에만 있어 원래 시도 항목이 남는다. 채택 전 재번역은 근거를 바꾸지 않는다. 현재 번역문 해시 · revision은 비교하지 않는다(셀러 편집 · 저장 · 재검사 뒤에도 유지).
- 출처 인계 행이 없으면 근거를 만들지 않는다. 전체 취소 · 보관함 삭제는 `task_handoff`를 작업 단위로 지우므로 `basis`도 함께 지워지고, **남은 시도 명세(`supply.instructions`)만으로 복원하지 않는다.**

**옛 작업(서버 반영 전 번역 — PM P6, 소급 저장 없음)**
- 대체 표현: 시도 명세 `supply`가 있고 고정 묶음 대조가 맞으면 확인. 지시 규칙(`instructions_rule`) 이전 시도는 지시를 주지 않았으므로 「확인 · 0건」이다(확인 불가 아님).
- 용어: 시도 명세의 선별 조건으로 재계산한 결과가 `glossary_sha256`과 같을 때만 확인. 선별 규칙 판 · 해시가 다르면 확인 불가 — 지금 용어집을 그때 공급으로 쓰지 않는다.
- 원천 일부만 확인되면 **확인된 항목만** 낸다(PM K1 12-08). 확인하지 못한 원천의 항목은 만들지 않고, 별도 부분 표시 상태 · 필드 · 배지는 없다.

**`state` 판정(블록)** — 위에서부터 처음 맞는 줄. 원인 코드는 시험용이며 응답에 나가지 않는다.
| # | 경우 | `state` | 원인 코드 |
|---|---|---|---|
| 1 | 번역 대상 아님(라벨 · 로고 · 빈 원문 · 제외 판정 전) | null | `not_target` |
| 2 | 채택 출처 있음 · 원천 모두 확인 · 항목 1개 이상 | `available` | `translated` |
| 3 | 채택 출처 있음 · 원천 모두 확인 · 항목 0개 | `none` | `no_items` |
| 4 | 채택 출처 있음 · 원천 일부 확인 불가 — 확인된 항목만(PM K1 12-08) | 확인된 항목 1개 이상 `available` · 0개 `none` | `partially_verified` |
| 5 | 채택 출처 있음 · 원천 모두 확인 불가 | `none` | `record_unverified` |
| 6 | 현재 실행에서 끝난 번역 시도가 이 블록을 실패로 남기고 이후 채택 없음(구조 · 호출 실패면 그 시도 대상 전체) — 셀러가 직접 입력해도 같음 | `not_applicable` | `translation_failed` |
| 7 | 채택 출처 없음 · 실패 기록 없음 · 번역문 있음(옛 실행 · 출처 인계 형식 이전 · 기록 유실) | `none` | `record_missing` |
| 8 | 채택 출처 없음 · 실패 기록 없음 · 번역문 없음(번역 전 · 진행 중 · 재시도 대기 · N3 재진행 직후) | null | `not_started` |
- 4번은 응답에 부분 표시를 더하지 않는다 — 원인 코드 `partially_verified`는 내부(시험)용이다.
- `available`은 항목이 1개 이상일 때만이다. 대조 · 중복 제거 뒤 0개면 `none` + `items: []`. null(1 · 8번)과 `not_applicable`(6번)은 항목이 비었다는 이유로 `none`으로 바꾸지 않는다.
- 인식 실패: 서버에 블록 단위 인식 실패 상태는 없다. 번역 모델이 OCR 판독 불가로 번역을 실패하는 형태라 6번이다. 섹션 OCR 실패는 N2 실패라 N5 블록이 없다.
- **근거 자료 확인 실패**(기록 없음 · 지원하지 않는 옛 형식 · 지문 불일치 · 저장 자료 모양을 해석하지 못함)는 그 블록 · 그 원천(지시 · 용어집)의 「확인 불가」로만 다룬다 — 4 · 5번. 확인된 항목은 남기고, 남는 항목이 없으면 `none`. 다른 블록 값은 그대로다(같은 고정 사전 묶음을 쓰는 블록들은 그 묶음의 지시만 함께 확인 불가). 모양을 해석하지 못한 경우 서버 로그에 종류 · 식별자(작업 · 블록 · 시도 · 인계 id)만 남기고 원문 · 번역문 · 자료 값은 남기지 않는다.
- **근거를 읽지 못한 오류는 `none`이 아니다.** DB 오류 · 권한 오류 · 예상하지 못한 프로그램 오류는 성공 응답으로 숨기지 않는다: CFM-01 은 오류 응답. CFM-02 는 응답 `block`이 번역문 저장 · 수정 기록 · 재렌더 등록 · 멱등 기록과 한 트랜잭션이라 **저장 전체가 반영되지 않은 오류 응답**이다(저장만 되고 오류가 나가는 경우 없음 · 실패한 트랜잭션에서 계속하지 않음). 저장 검증(형식 422 · 404 · 상태 · revision · 배치 400/409)은 근거 계산 전에 정해져 근거 처리와 무관하다. 단 409 `REVISION_CONFLICT`의 `details.current`도 같은 블록 응답이라, 이때 근거를 읽지 못하면 오류 응답이 된다.

**정렬 · 중복 · A+**
- 블록: 대체 표현(원문에서 `sourceText` 처음 위치 → `itemKey`) → 용어 강제 → 용어 참고(매칭 시작 위치 → 용어 ID). 용어는 공급 전체가 아니라 그 블록 원문에 매칭된 것(`select_by_block` · 강제 용어 포함 억제 반영).
- 중복 제거는 표시 필드가 **모두 같은 항목만** 합친다(대체 표현 `itemKey` · `sourceText` · `alternatives` · `reason` · `basisArticle` · `evidenceUrl`, 용어 `termKo` · `termTarget` · `enforcement`). 하나라도 다르면 둘 다 남긴다.
- A+: 원문 카드는 출처 블록(`sourceBlockIds`)의 `/blocks` `TextBlock.translationBasis`를 블록별로 표시한다(칸 단위 합산 없음 — PM 12-08).

**응답 연결 · 보존 기간**
- 연결: blockList(CFM-01) · blockPatch(CFM-02) 응답과 충돌 `details.current`. 작업 단위로 한 번 계산한다(블록별 조회 없음).
- 보존 기간: 정상 작업의 인계 행을 지우는 경로는 취소 · 보관함 삭제 · 자동 취소(꺼짐)뿐이다. 보존 기간 정책 문서는 확인하지 못했다 — 무기한 보존을 보장한다고 쓰지 않는다.

### 7.2 서버 미완료·의존 작업 추적

응답 표현은 확정됐고 서버 처리만 남은 경로다. 공개 명세는 이 상태를 그대로 표시한다(reviewPreview 「구현 상태」·각 오퍼레이션 「2차 상태」).

| # | 항목 | 지금 동작 | 영향 | 명세 위치 | 상태 |
|---|---|---|---|---|---|
| ① | 진행 중인 하류 실행이 없는 N5 섹션의 미리보기 확보 | 시도를 만들지 않아 `render.attempt = null`로 남는다 | 화면은 원본 + 미리보기 없음 | reviewPreview 「구현 상태」·sectionPatch | 서버 미완료(#108 범위) |
| ② | 적용 박스를 읽을 수 없는 섹션의 렌더 실패 기록 | 이전: 그 섹션의 블록 저장 · 자동 진행 · N4 작업 단위 재시도가 실패 시도를 남기지 못하고 500(롤백)으로 끝났다. 이제: 미리보기 시도를 만들 자리(자동 진행 · N4 작업 단위 재시도 · 블록 저장 뒤 재렌더 · N5 복원)에서 실패 시도(`errorCode: RENDER_INPUT_INVALID` · 재시도 불가)를 남기고 대기열로 보내지 않는다. 상태 전이는 다른 미리보기 실패와 같고(D9-3), 같은 오류 상태로 반복해도 새 시도 · 재시도 횟수 소모가 없으며, 입력을 고치면 정상 미리보기로 돌아온다. 블록 저장 응답 `rerenderTaskId`는 null. /preview 의 그 시도 `attempt.inputFingerprint` · `pendingBlockIds` 는 null(시도 자체가 입력 오류 기록 — 다른 시도 · 이전 결과의 값은 그대로) | 그런 데이터가 실제로 있는지는 DB를 조회하지 않아 모른다. **남은 것**: 이제 그 섹션이 있어도 N5 로 가지만, 확정(최종 렌더 입력)에서는 같은 오류가 그대로 500 이다(확정 전 필수 확인에도 없음) — 처리안은 계약이 필요해 따로 정한다. 섹션 크기를 읽을 수 없는 경우 · 박스 범위 오류(/preview 는 RENDER_INPUT_INVALID)는 이 기록 범위 밖 | reviewPreview 「구현 상태」·blockPatch | 구현(#157 · 미병합 · 서버 배포 전) |
| ③ | 서버 HTML/Playwright 공통 렌더 연결 | 현행 Pillow 조판(`bundleId = null`, 자간 미적용) | FE 로컬 렌더와 서버 이미지가 다를 수 있다 — 넘침·최신 판정은 서버 값만 쓴다 | `PreviewRenderer` | 미착수 — 번들 반입(R-FE-6)·렌더러 전환 이전 작업 처리(PM-R0)에 의존 |
| ④ | 훼손된 저장값이 `/blocks`에 그대로 나가는 문제 | `bbox` 저장값이 형식에 맞지 않으면(문자열·불리언 좌표) `/blocks`가 검사 없이 200으로 돌려줘 `TextBlock` 스키마에 어긋난다. /preview는 같은 데이터를 `inputError`로 알린다. 형식이 맞지 않는 조정값은 블록 배치 구현 이후 `layoutAdjust`·`autoAdjust`를 null로 내고 원본을 저장소에 보존한다 | 그런 데이터가 실제로 있는지는 DB를 조회하지 않아 모른다. 이를 허용하도록 스키마를 넓히지 않는다 | `TextBlock` | 미해결 — 처리 방침 미정 |
| ⑤ | 카테고리 매핑 충돌 500의 `retryable` | `retryable: true`로 나가지만 데이터를 고칠 때까지 결과가 같다 | 명세에는 현재 값을 적었다. 서버 값 변경은 하지 않았다 | jobCreate 500 | 미해결 — 서버 변경 여부 미정 |
| ⑥ | 매핑 대상 밖 400의 `details.fields` | `productName` 누락(`/analyze`)·원본 순서 변경 3종·JSON 객체가 아닌 본문(`PATCH /jobs`)에는 `details.fields`가 없고, 내보내기 구성 오류는 `details.unsupported`다 | `error.code`는 맞다. `productName`은 요청 본문의 값이 아니라 `loc`을 정할 근거가 없어 임의로 만들지 않았다 | `Error.details` | 미해결 — 형식 미정 |
| ⑦ | 정의되지 않은 메서드의 405 | 서버 프레임워크가 내는 405의 `error.code`가 `ERROR`로 15종 밖이다. HTTP 405도 명세에 없다 | 확정 매핑에 없어 바꾸지 않았다. FE가 부르는 경로에서는 나오지 않을 것으로 보지만 확인하지 않았다 | `Error.code` | 미해결 — 처리 미정 |
| ⑧ | 요청 형식 422의 문서화 범위 | 서버는 요청 형식 오류에 422 `VALIDATION_ERROR`를 내지만 응답에 422를 적은 오퍼레이션은 63개 중 6개다(sectionPatch·blockPatch·confirmReview — confirmReview는 `taskId` 형식 오류와 함께 추가 · authLogout(로그인 세션) · authSocialStart·authSocial(소셜 로그인)). 빠진 예: brandCreate | 응답 형식은 `Error`로 맞다. 오퍼레이션별 표기만 빠져 있다 | 각 오퍼레이션 | 미해결 — 처리 미정 |
| ⑨ | 확정된 검사 오류 정책(PM 11-10)의 남은 연결(검사 활성화 전 해결 — PM 추가 승인 대상 아님) | (a) 블록 범위: 블록 하나의 충돌(강제 용어끼리 · 금지/허용 같은 구간)은 그 블록만 failed 로 두고 실행 요청 대상에서 뺀다 — 같은 섹션의 나머지 블록은 실제로 검사(AI 11-11 회신: 규칙 검사에 한한 요청 대상 예외). 섹션 공통 공급 실패(후보 형식 · ID 불일치)만 섹션 단위. (b) 현재 inputKey 를 계산할 수 없으면 failed · `inputKey: null`(API 6-10 — 블록 저장 200, 확정 통과). 대상 언어가 없어 공급 기준을 정할 수 없으면 여전히 500. (c) 고정 요청 객체 저장 실패는 그 입력의 실패로 기록해 failed · 확정 통과(실행 없음 · `CHECK_REQUEST_STORE_FAILED`, API 6-10) | (a)(b)(c) 해결(로컬 구현 · 격리 검증 — 커밋 전) | `BlockCheck`·blockPatch·confirmReview | (a)(b)(c) 구현 완료·서버 배포 대기(기본 꺼짐) |

### 7.3 남은 계약 항목 (명세에 싣지 않음)

후속 협의
- 배치 요청의 `trans1` 생략 허용 — 현재 공개안은 `trans1` 필수(배치만 바꿀 때도 현재 값을 보낸다. 빠지면 422).
- `translation_failed` `taskId` 필수화 시점 — 2차 공개안은 선택 필드.

필드 미확정
- ~~조건부 규제 판정 구분 필드~~ — 정해짐(12-01): 규칙 신호 `ReviewSignal.regulationVerdict`(`regulated` · `conditional`, FE 11-27 동의 이름 · AI-30) — 7.1 「규칙 규제 신호」 행. LLM 축도 같은 필드(판정 당시 고정 사전값)를 쓴다 — 7.1 「LLM 규제 판정 공개 상태 · 신호」(FE 12-03).
- `displayTop`과 제외를 반영한 출력 위치의 분리(필드 추가 또는 의미 변경).
- N3 단일 배열 응답.
- `consentId` 필드와 `POST /consents`의 제거 여부.

정책·처리 판단
- P14 — N4 렌더 실패 섹션의 N6 원본 사용과 그 적용 차수.
- P15 — 성공 이력이 없지만 N4 렌더 실패로 단정하지 않는 섹션의 확인·N6 출력(`render_failed` 판별 기준 포함). /preview의 「표시 결과 없음 + 시도 실패」는 화면 표시 조건이며 이 판별을 대신하지 않는다.
- PM-R8 이후 처리 — 최초 판정 기록이 없는 직접 제외 섹션(지금은 409 `restore_basis_missing`).
- PM-R0 — 렌더러 전환 이전 작업 처리(테스트 작업 정리 또는 차단)와 작업 단위 표시 필드.
- A13 — 중간 섹션 이미지 글자 잘림의 오류 표현과 출력 정책 연결.
- 업로드 실패로 남은 draft의 재개·취소 정책.
- 출처 불명 기존 배치 박스의 실제 존재 여부(DB 미조회)와 데이터 정리 방침 — 처리 의미는 7.1(FE 11-09 확정). 0012로 되돌리면 legacy 위에 배율만 저장한 행은 이전 서버 코드가 legacy 박스 대신 원본 bbox로 그리고, 다시 올려도 그 박스는 돌아오지 않는다(되돌리기 한계, `migrations/versions/0013_layout_adjust.py`).
- 렌더러 예외로 그리지 못하는 배율로 확정한 작업 — 최종 렌더가 실패하고 산출물을 만들지 않는다. 재시도해도 같은 입력이고, 2차에서는 전체 취소 외에 고칠 경로가 없다. 미리보기 실패의 `retryable: true`도 같은 입력이면 결과가 같다.
- 블록 배치 배포 전 의존 작업 — `docs/ai-experiments/tools/typeset_overflow_probe.py`·`style_section_align_review_page.py`의 `auto_adjust` 읽기: **도구·문서 대응 완료**(#121, develop `e5908b4`). 두 도구가 `layout_adjust`와 이전 보존본의 `auto_adjust`를 모두 읽는다(`typeset_overflow_probe.applied_layout`, 운영 렌더 입력과 같은 해석). DB 적용·서버 배포·FE 연동 완료를 뜻하지 않는다.

FE 확인
- F24 — N5 미리보기 갱신 실패 때 새 번역문의 로컬 렌더 표시.

FE 구현 (계약은 11-06 확정, 구현은 미완료)
- 생성 타입·수동 타입·Mock 갱신과 오류 처리 회귀 시험.
- 작업 취소 Mock을 200으로 맞추고 반복 취소도 200으로 처리.
- N5 어댑터의 `dto.isExcluded ?? false` 제거와 null 보존.
- `POST /jobs` 생성 결과 불명 처리 — 동일 키·동일 본문 유지, 지속되는 409에서 새 키 자동 발급 금지, 키 없는 불명 요청 자동 재전송 금지, 모든 500 일괄 자동 재시도 금지.

통합 검증
- N5에서 `isExcluded = null`이 나오는 경로와 실제 저장 허용 조건.

미확인
- 저장소 밖 스크립트·모니터링이 이전 오류 코드 값에 기대는지.

서버 내부 계산·직렬화 (외부 계약에 영향 없음)
- 소셜 로그인 시도 수명(C 초기 기본값 10분)·점유 상한(C 초기 기본값 60초) — 실제 제공자 인가 코드 유효 시간·외부 호출 timeout과 대조해 C에서 검증한다. 값이 바뀌어도 공개 계약(FE 보장)은 바뀌지 않는다.
- 소셜 로그인의 발급 직전 원자 처리(점유 재확인·결속의 마지막 시도·로그아웃 시각·브라우저 현재 세션 교체) — C(`feature/auth-social`, #128 — release/1.1.0 병합·dev 배포)에서 구현했고 제공자 대역 + 실제 Redis 시험으로 점유 만료·로그아웃·다른 로그인 시작·늦은 제공자 응답·같은 시도 동시 요청을 확인했다(`tests/test_auth_social.py`). 브라우저(FE 프록시·SameSite) 연동은 로컬 가짜 제공자로 production FE 세션 빌드에서 확인했다(P1, 11-13). 실제 제공자·배포 HTTPS 연동 검증 전이다. 검증 불가 refresh 쿠키만의 로그아웃(401 `refresh_invalid`)이 결속 처리를 건너뛰어 진행 중 로그인이 뒤늦게 세션을 만들던 결함은 11-11 C에서 고쳤다(서버 기록이 있는 결속만 근거, 완료·로그아웃 순서 양쪽 시험). 간이 로그인(authLogin)의 동시 재로그인 한계(새 세션 둘)는 결속이 없어 C에서도 그대로다(이전 계획의 「C에서 함께 해결」은 정정) — 간이 로그인을 환경별로 끄는 설정(`PIXLATE_AUTH_LOCAL_LOGIN=disabled`, 7.1 U7 행)으로 그 환경에서 새 발급을 막아 해소한다.
- 규칙 검사 `inputKey`의 서버 내부 계산 — 의미 입력(고정 사전·용어집 선별 결과·규칙 버전 등)의 세부 표현과 직렬화·해시 방식, 기존 요청 검증 지문(`input_manifest_sha256`)과의 관계. 외부 계약(불투명 문자열·같은지만 비교·null 조건·배치·배율·revision 제외)은 확정이다(`BlockCheck`).
- 공통 렌더 번들 반입·버전 고정 방식(R-FE-6) — 7.2 ③의 선행 조건.

### 7.4 3차(11/27)로 미룬 것

- 이미지 경계 이탈(Q-07) 판정 — 최종 결합 좌표계·`boundaryCheck`·확정 제한 ①~④·409 `image_boundary_exceeded`. **(PM 12-01 · 12-02)** N6 최종 렌더의 경계 이탈 **실패 처리**는 앞당겨 반영한다(7.8 「N6 이미지 경계 이탈」). 남는 것: N5 판정 응답(`boundaryCheck` · `result.boundary`) · 실패 상세(실패 섹션 · 블록 · 입력 식별) 공개와 복귀 뒤 서버 실패 블록 표시(후속 — PM 12-02). 확정 제한의 새 서버 409(`image_boundary_exceeded` 는 예약 이름)는 추가하지 않는다(PM 12-01).
- 글자 픽셀 손실(전부·일부) 판정 — 2차는 넘침으로 채택한다(7.1, PM 11-09). 지금은 섹션별 이미지 안에 글자를 그린 뒤 N6에서 세로로 합치므로 섹션 경계를 벗어난 픽셀은 잘리고 옆 섹션으로 이어지지 않는다. 3차에 중간 섹션 이미지의 글자 손실 검출·방지와 최종 합성 이미지 경계 판정을 구현·검증한다. 서버의 내부 관측 기록(글자 픽셀 보임 여부)은 3차 판정 구현이나 안전성 검증 완료가 아니다. **(PM 12-01 · 12-02)** N6 는 섹션 촬영 영역 잘림 · 원본별 최종 합성 이탈을 판정해 실패 처리한다(7.8). N5 미리보기는 2차 규칙 그대로(차단 없음).
- N6 최종 경계 판정 검증 인수조건(a~e)·관련 N6 오류 화면. (서버 Chromium 실렌더 · 글꼴 조합 검증은 대역 시험과 별도로 남음.) (N6 [중단]→N5 복귀는 3차에 JOB-07 N6 확장으로 반영 — 합의(FE 11-29)·구현 완료·서버 배포 대기, 7.8)
- ~~검사 최종 실패·미해결 규제 경고의 확정 때 필수 확인(`check_failed` 신호·`inputKey` 확인 기준)~~ — 당시 계획(이력). 현재(PM 12-02): 규칙 · LLM 경고와 검사 실패의 12월 확인은 FE 화면에서만 한다 — 새 신호 코드(`check_failed`) · 서버 확인 이력 · 확정 409 확장은 없고, `translation_failed` 필수 확인 계약과 서버 실행 · 채택 기록은 그대로다.
- 실행 실패 섹션 확인(`acknowledgedSections`).
- 번역문 LLM 규제 판정(F-TRN-03) — 공개 상태 · 신호 계약은 명세에 올렸다(FE 12-03 · 7.1 「LLM 규제 판정 공개 상태 · 신호」). BE 연결은 실제 모델 경로(Gemini · 기존 설정값)까지 했다(대역 시험만 — 유료 호출 실측 전). 유료 호출 실측 · 운영 활성화는 남았다.
- 시스템 자동 조정(F-TRN-04)·`systemAdjust`·시스템 조정이 있을 때 셀러가 명시한 기본값 보존.
- OTC 종류 필수 선택(신규 OTC·복합 작업 · PM 11-30 — 임시 M020 없음, 종류 없는 기존 작업은 현행 유지).

### 7.5 문서 사이트

- 배포 경로는 `.github/workflows/deploy-api-docs.yml`대로 둘뿐이다 — `develop`에서 수동 실행(workflow_dispatch), `api-tracking` 브랜치의 문서 변경 push(`docs/**`·워크플로 파일). 그 밖의 브랜치에서 수동 실행하면 배포 job을 건너뛴다. 배포 전 Redocly lint에서 명세 오류가 나면 멈춘다(경고는 통과).
- 원격에 `api-tracking` 브랜치는 아직 없다. 그래서 이 명세가 `develop`에 머지돼도 사이트(https://ai-pixlate.github.io/server/)는 자동으로 바뀌지 않고, `develop`에서 수동 실행해야 갱신된다.
- 「Try it out」: `servers`의 `https://api.pixate.example.com/v1`은 예시 주소라 Swagger 「Try it out」은 실제 서버를 호출하지 않는다. 실제 서버 주소는 아직 정하지 않았다.

### 7.6 3.5.10 보정 이력

버전은 3.5.10을 유지한다. 서버의 지금 동작을 그대로 설명하도록 명세의 오기와 누락을 고친 문서 보정이다. 서버 코드·DB는 바꾸지 않았고, 새 구현이나 서버 배포를 뜻하지 않는다. 서버 쪽 문제를 해결한 것도 아니다 — 남은 항목은 7.2 ④⑤와 7.3에서 추적한다. 오류 코드·작업 취소는 FE 회신 뒤 서버와 명세를 고쳤다(7.7).

| 날짜 | 대상 | 변경 | 이유 |
|---|---|---|---|
| 2026-11-06 | deliverableList `components[].retryAction` | enum의 문자열 `'null'` → 실제 null | 서버의 정상 응답 null을 명세가 거절했다 |
| 2026-11-06 | `TextBlock.isExcluded` | `boolean` → `boolean \| null`, 세 값의 의미 명시 | 판정 전 null은 마이그레이션 0007의 의도된 동작이다 |
| 2026-11-06 | `TextBlock.bbox` | 신규 `BlockBbox`(`number`) 사용. 섹션 `bbox`는 `Bbox`(정수) 유지 | 서버가 블록 좌표를 저장값 그대로 주므로 소수가 올 수 있다. /preview `box`·`LayoutBox`도 이미 `number`다 |
| 2026-11-06 | jobCreate 500·503 | 기존 `Error` 스키마로 문서화, 예시 추가 | 서버가 이미 내는 응답이다 |

FE 타입 재생성이 필요한 것은 `isExcluded`·`retryAction`·`TextBlock.bbox`다.

**응답 대조 기록** — 로컬 시험(develop d517ed3)이 받은 응답을 보정한 명세의 응답 스키마로 검사한 결과다. 응답 1,126건 중 적합 1,117건, 남은 불일치 9건이다.

| 남은 불일치 | 건수 | 상태 |
|---|---|---|
| 스키마 불일치 — 15종 밖 오류 코드(`JOB_NOT_FOUND` 2, `ARTIFACT_NOT_FOUND` 1) | 3 | 7.7 재대조에서 0건 |
| 미문서화 HTTP 상태 — 작업 취소 200 | 3 | 7.7 재대조에서 0건 |
| 스키마 불일치 — 시험이 일부러 훼손한 데이터(`bbox` 2, `autoAdjust` 1) | 3 | 미해결(7.2 ④) |

블록 배치 브랜치만으로 같은 시험을 다시 대조한 결과(develop 2489762 기준, 7.7 반영 전)는 응답 1,126건 중 적합 1,118건, 불일치 8건이었다. 7.7과 합친 통합 상태의 결과는 7.7 끝의 「통합 대조 기록」이다.

이 대조는 호출한 응답의 스키마 적합성만 본다. /preview 59건 통과도 전체 계약·화면 검증 완료를 뜻하지 않는다. 명세 오퍼레이션 62개 중 시험이 부른 것은 27개이고, 실제 서버와 FE 연동은 이 대조에 포함되지 않는다.

### 7.7 3.5.10 오류 코드·작업 취소 보완

버전은 3.5.10을 유지한다. FE 회신(11-06)으로 확정한 매핑을 명세에 싣고 서버를 같은 계약으로 고쳤다. 이 PR이 머지돼도 공개 명세 갱신과 실제 서버 배포는 별개이며, 실제 서버에 배포될 때까지 운영 응답은 이전 코드다.

| 이전 서버 코드 | HTTP | `error.code` | `details` |
|---|---|---|---|
| `JOB_NOT_FOUND` | 404 | `NOT_FOUND` | `reason: job_not_found` |
| `BRAND_NOT_FOUND` | 404 | `NOT_FOUND` | `reason: brand_not_found` |
| `SECTION_NOT_FOUND` | 404 | `NOT_FOUND` | `reason: section_not_found` |
| `BLOCK_NOT_FOUND` | 404 | `NOT_FOUND` | `reason: block_not_found` |
| `LOGO_NOT_FOUND` | 404 | `NOT_FOUND` | `reason: logo_not_found` |
| `SOURCE_IMAGE_NOT_FOUND` | 404 | `NOT_FOUND` | `reason: source_image_not_found` |
| `ARTIFACT_NOT_FOUND` | 404 | `NOT_FOUND` | `reason: artifact_not_found` |
| `SELLER_NOT_FOUND` | 404 | `NOT_FOUND` | `reason: seller_not_found` |
| `INVALID_INPUT` | 400 | `VALIDATION_ERROR` | `fields: [{loc, msg}]` |
| `INVALID_TOKEN` | 401 | `UNAUTHORIZED` | `reason: invalid_token` |
| `RETRY_LIMIT_EXCEEDED` | 409 | `RETRY_NOT_ALLOWED` | `reason: retry_limit_exceeded` |

- HTTP 상태·`message`·`retryable`·`traceId`와 기존 `details`는 유지한다.
- 이미 `NOT_FOUND`로 나가던 경로(작업 생성의 브랜드, `PATCH /jobs/{jobId}`, 원본 순서 변경)에도 같은 `reason`을 붙였다. 없는 task는 합의된 사유가 없어 `reason` 없이 둔다.
- 없는 리소스와 남의 리소스의 응답은 `traceId`를 빼고 같다. `reason`은 리소스 종류만 나타낸다.
- `authMe`·`authRefresh`에 404(`seller_not_found`)를 문서화했다. 서버가 이미 내던 응답이다.
- 현행 실행의 재시도 한도 초과는 전에도 `RETRY_NOT_ALLOWED`였고 `reason`을 더하지 않았다. `retry_limit_exceeded`는 0008 이전 실행 행에서만 나온다.

**응답 대조 기록** — 7.6과 같은 8개 시험 파일을 이 브랜치(develop 2489762 기준)에서 다시 실행한 결과다. 응답 1,126건 중 적합 1,123건, 불일치 3건이다.

| 항목 | 7.6 | 재대조 | 상태 |
|---|---|---|---|
| 15종 밖 오류 코드 | 3 | 0 | 서버·명세 변경 후 측정값. 서버 배포 전 |
| 미문서화 작업 취소 200 | 3 | 0 | 명세 변경 후 측정값 |
| 훼손 데이터(`bbox` 2, `autoAdjust` 1) | 3 | 3 | 미해결(7.2 ④) |

이 대조는 시험이 호출한 응답의 스키마 적합성만 본다. 오류 정합성 전체가 해결됐다는 뜻이 아니다 — 7.2 ④⑤⑥⑦⑧이 남아 있고, FE 구현과 실제 서버·FE 연동은 이 대조에 포함되지 않는다.

**통합 대조 기록 (11-08)** — 7.7이 반영된 develop `ddc8043`에 블록 배치 브랜치를 병합한 커밋 `cedb608`과, 추가 시험 `tests/test_layout_adjust_upgrade_path.py`를 포함한 작업 트리에서 로컬 전체 시험을 한 번 실행하고 받은 응답을 명세 스키마로 검사했다. 그 뒤 병합한 develop `1b1edf1`(#110)은 `docs/ai/`만 바꿔 로컬 시험을 다시 돌리지 않았다. 최종 커밋은 CI로 확인한다.

| 범위 | 응답 | 적합 | 불일치 | 내용 |
|---|---|---|---|---|
| 7.6과 같은 8개 시험 파일 | 1,126 | 1,124 | 2 | 훼손 `bbox` 2(7.2 ④) |
| 전체 시험 | 2,110 | 2,106 | 4 | 훼손 `bbox` 2(7.2 ④), 미문서화 `brandCreate` 422 1(7.2 ⑧), 없는 경로 시험 호출 1 |

- 15종 밖 오류 코드·미문서화 작업 취소 200·훼손 `autoAdjust`는 0건이다.
- 전체 시험은 2,279건 통과, 10건 실패, 49건 건너뜀이다(용어집 시험 DB 지정). 실패 10건은 블록 배치가 없는 트리에서도 같다: `google` 모듈 없음 4, `test_sample_generator_is_reproducible` 1(원인 미확인), 용어집 다른 DB 위치 시험 4, `test_dictionary_db`의 head 고정값(`"0006"`) 1.
- 마이그레이션 head는 `0013` 하나다. 기존 데이터가 있는 0012에서 올리고, API로 legacy 보존·명시적 해제·셀러 조정을 거쳐 되돌린 뒤 다시 올리는 경로는 `tests/test_layout_adjust_upgrade_path.py`가 일회용 시험 DB에서 확인한다.
- 실제 DB 적용, 서버 배포, FE 연동은 이 기록에 포함되지 않는다.

### 7.8 작업 상태 10종 · 24시간 자동 취소 · 처리 시간 상한 (PRD v3.6.4 · 3차)

[PRD v3.6.4 · PM 확정(11-24 · 11-25) · 계약안 — 11/26 FE 공유 · 로컬 구현 · 미배포] 실행계획 G17 15번(archived → cancelled) · 24번(24시간 자동 취소) · 25번(처리 시간 상한) · 10번 중 「상태 구분」 — 번호는 PM 후속 번호다(실행계획 v3.6.4 G17 목록은 23번까지). 10번의 「N6 렌더 실패 → [다시 시도] · [중단](→ N5)」은 이 절에 넣지 않는다(기존 10번 일정).
이 절이 develop에 머지돼도 실제 서버 응답은 서버 배포 때 바뀐다. 계약 공유 · Mock 통과는 실제 연동 완료가 아니다.

| 구분 | 내용 | 상태(11-25) |
|---|---|---|
| PM 확정 | 상태 10종 · `cancelled` · 대상 5상태 · 24시간 · 30분 · `PROCESSING_TIMEOUT` · 삭제 범위 · 늦은 결과 미채택 · 일정 · **N6 렌더 실패 → 자동 재시도가 없거나 끝나면 바로 `failed · N6`(PM 11-25 — PRD 개정 불필요)** | 다시 묻지 않음 |
| 계약안(확정 전) | 이 절의 응답 · 전이 · 409 표 · 「마지막 움직임」으로 세는 요청 목록(④) | 11/26 확정 · FE 공유 |
| PM 확인 대기 | 작업 이벤트 나머지 목록(⑦) | 일정안은 작업 계획 |
| 로컬 구현 | `feature/job-auto-cancel` — 독립 검토 AC-01~03 수정 포함 · 경합 결함 독립 재검토 완료 | develop 병합은 11/26 FE 계약 공유 뒤 |
| 검증 | 로컬 일회용 PostgreSQL 시험만 — 실제 서버 · FE 연동 · 실제 24시간/30분 대기 없음 | 11/28 dev 공동 확인 예정 |
| 배포 | dev · 운영 모두 미배포(0017 은 서버 코드와 함께만) | 별도 승인 |

#### ① 상태 필드 3개 — 서로 다른 필드다

| API 필드 | DB | 값 | 뜻 |
|---|---|---|---|
| `status`(Job) · `jobStatus`(JOB-05) | `job.status` | 6종 `draft · processing · review · done · failed · cancelled` | 처리가 도는 중은 `processing`, 셀러 차례는 `review`(PRD 05 A32) |
| `currentStep` | `job.current_step` | `N1`~`N6` | 화면 단계. 오류는 실패 지점, 취소는 중단 지점을 유지 |
| `userFacingStatus` | `job.user_facing_status` | 10종(아래 ②) | 사용자용 상태(PRD 05 · F-JOB-04) |

`processing`은 `status` 값이고 `rendering`은 `userFacingStatus` 값이다. 새 `status` 값은 `cancelled` 하나뿐이다(`archived`의 이름 바꾸기).

#### ② 상태 대응표 (PRD 05 상태표 그대로)

| 화면 상태 | `userFacingStatus` | `status` | `currentStep` | 이번 변경 |
|---|---|---|---|---|
| 생성됨 | `draft` | `draft` | N1 | — |
| 분석중 | `analyzing` | `processing` | N2 | — |
| 섹션확인 | `section_review` | `review` | N3 | — |
| 번역중 | `translating` | `processing` | N4 | — |
| 검수 | `reviewing` | `review` | N5 | — |
| 최종 렌더 중 | `rendering` | `processing` | N6 | **새 값.** 지금은 `review · N6 · reviewing` |
| 저장 대기 | `awaiting_save` | `review` | N6 | **새 값.** 지금은 `review · N6 · reviewing`(렌더 중과 구분 안 됨) |
| 완료 | `done` | `done` | N6 | — |
| 오류 | `failed` | `failed` | 실패 지점(N2 · N4 · N6) | N6 오류는 새 경로(③) |
| 취소 | `cancelled` | `cancelled` | 중단 지점 | **이름 바꾸기.** 지금은 `archived` |

- 기존 작업의 저장 값도 바꾼다: `archived` → `cancelled`(두 필드), 렌더가 성공한 `review · N6 · reviewing` → `awaiting_save`, 렌더가 돌고 있는 것 → `processing · N6 · rendering`, 최신 최종 렌더의 현재 시도가 실패했거나 실행이 실패로 닫힌 것(한도가 남은 것 포함) → `failed · N6 · failed`(③). 최종 렌더 실행이 없는 옛 N6 행은 그대로. 마이그레이션 한 번으로 바꾼다(0017).

#### ③ 바뀌는 전이

| 계기 | 지금 | 변경 뒤 |
|---|---|---|
| CFM-04 확정(N5 → N6) | `review · N6 · reviewing`, 응답 `status: review` | `processing · N6 · rendering`, 응답 `status: processing` |
| 최종 렌더 성공 | 바뀌지 않음(`review · N6 · reviewing`) | `review · N6 · awaiting_save` |
| 최종 렌더 실패 — 재시도 가능한 첫 실패 | 자동 재시도 1회(기존 기능) | 같음 — 상태는 `processing · N6 · rendering` 그대로 |
| 최종 렌더 실패 — 자동 재시도가 없을 때(재시도 불가 실패, 또는 자동 재시도 1회 뒤 실패), 한도 남음 | 상태 그대로(`review · N6 · reviewing`). JOB-06 · FIN-01 [다시 시도] 가능(기존 기능) · 저장 409 | **`failed · N6 · failed`**(PM 확정 11-25). [다시 시도]는 JOB-05 `retryable` 에 따름(JOB-06 · FIN-01, 기존 재시도 경로) → `processing · N6 · rendering`. 저장 409 |
| 최종 렌더 실패 — 누적 한도 소진 | 실행 failed, JOB-06 · FIN-01 · 저장 409, 상태 그대로 — 나갈 길은 취소뿐(기존) | `failed · N6 · failed`, 재시도 409. [중단] → N5 = JOB-07 N6 확장(G17 10번 · 합의(FE 11-29) · 구현 완료·서버 배포 대기 — 재확정은 새 실행으로 한도를 새로 셈) — 셀러 차례라 24시간 자동 취소 대상(④) |
| 저장 대기에서 FIN-01 수동 재렌더 | 바뀌지 않음(새 최종 렌더 실행) | **409 `INVALID_STATE`**(PM 11-25 — 저장 대기 재렌더 차단, 새 실행 · 시도 없음, 사유 값은 합의 전이라 두지 않음). 렌더 오류(`failed · N6`)의 [다시 시도] · 처리 중 중복 요청(진행 중 시도 반환) · 저장 뒤(`done`) 재렌더는 그대로 |
| FIN-06 저장 | `done · N6 · done` | 같음 — 저장 대기에서 `done · N6 · done` 으로 전이. 이미 완료(`done · N6`)에서도 받으며 상태는 그대로이고 `saved_at` 은 다시 쓴다(매 [저장]이 최근 저장 시각 — D3) |
| 첫 다운로드(FIN-05 POST — ⑧) | 없음 — 다운로드(GET)는 상태를 바꾸지 않아 내려받기만 한 작업이 저장 대기로 남음 | 저장 대기에서 `done · N6 · done` · `isSaved`(PM 11-25 D1~D4 — 첫 다운로드 = 완료, F-FIN-03). 이미 완료면 그대로 |
| 처리 시간 초과(⑤) | 없음(처리 중에 계속 남음) | `failed · (그 단계) · failed` |
| 취소(JOB-04 · 자동 취소) | `archived`, 단계 유지 | `cancelled`, 단계 유지 |

#### ④ 24시간 자동 취소 (G17 24번)

- **대상 5개 상태**(PM 11-24 「사용자 차례」): 생성됨(작업이 있는 N1 — `draft · N1`) · 섹션확인(`review · N3`) · 검수(`review · N5`) · 저장 대기(`review · N6`) · 오류(`failed`). 작업이 아직 없는 N1은 대상이 없다(작업 행이 없음).
- **대상 아님:** 처리 중(`processing` — 분석중 · 번역중 · 최종 렌더 중)은 끝까지 처리하거나 ⑤로 오류가 된 때부터 센다. 완료(`done`) · 취소(`cancelled`). 시연 예외 없음.
- **기산점 = 마지막 움직임.** 아래 중 가장 늦은 때.
  - 작업 생성 시각.
  - 상태 · 단계가 바뀐 때(서버 처리가 끝나 단계가 넘어간 때 포함).
  - 그 작업을 바꾸는 요청이 성공한 때 — `/jobs/{jobId}` 아래 `POST` · `PATCH` · `DELETE` 중 아래 목록. 변경과 **같은 트랜잭션에서** 시각을 쓴다(변경이 커밋되면 시각도 커밋, 롤백되면 둘 다 없음). `PUT` 엔드포인트는 없다.

    | 센다(변경이 커밋된 때) | 세지 않는다 |
    |---|---|
    | JOB-01 `PATCH /jobs/{jobId}` · ANL-01 `POST …/analyze` · SEC-03 `PATCH …/sections/{sectionId}` · SEC-04 `POST …/sections/proceed` · CFM-02 `PATCH …/blocks/{blockId}` · CFM-04 `POST …/confirm` · JOB-06 `POST …/tasks/{taskId}/retry` · JOB-07 `POST …/abort` · FIN-01 `POST …/render` · FIN-04 `POST …/export` · FIN-05 `POST …/exports/{artifactId}/download`(⑧) · FIN-06 `POST …/save` · SRC-02 `POST …/source-images` · SRC-03 `PATCH …/source-images/reorder` · SRC-04 `DELETE …/source-images/{imageId}` | 모든 `GET`(JOB-05 폴링 포함) · JOB-04 `DELETE /jobs/{jobId}`(취소 자체) · 커밋 전에 끝난 실패 응답(4xx — 상태 · revision 충돌 등) · 멱등 재전송(최초 응답 재사용, 새 커밋 없음) |

    값이 같아 바뀐 것이 없는 저장(CFM-02 no-op 등)도 요청이 성공해 커밋하면 센다. 커밋하려는 순간 그 작업이 이미 취소돼 있으면(자동 취소가 먼저 작업 행을 잠금) 변경을 커밋하지 않고 409 `INVALID_STATE`를 돌려준다 — 취소된 작업에 성공 응답을 내지 않는다.
- **판정:** 서버 점검이 마지막 움직임에서 24시간이 지난 대상 작업을 취소한다. 점검은 앞 주기가 끝난 뒤 1분 쉬고 다시 돈다 — 실제 취소 시각은 「24시간이 지난 뒤 처음 도는 점검」이며, 점검 자체에 걸린 시간 · 건너뛴 주기(아래) · 복구 프로세스가 멈춰 있던 시간만큼 늦어질 수 있다. **늦어짐의 상한은 보장하지 않는다**(보통은 1분 남짓). 그 순간 다른 요청(내보내기 · 편집 등)이 작업 행을 잡고 있으면 점검은 기다리지 않고 그 작업을 이번 주기에서 건너뛴다(다음 주기에 다시 본다 — 그 요청이 성공해 커밋하면 마지막 움직임이 새로 찍힌다). 처리 시간 상한(⑤) 점검도 같다.
- **처리 = JOB-04 취소와 같다.** `cancelled`, 단계 유지, 진행 중 처리 없음(대상이 셀러 차례뿐이라). 지우는 것과 남는 것:

| 지운다 | 남긴다 |
|---|---|
| 원본 · 섹션 · 블록(문구) · 판정 · 산출물 · 내보내기 · 수정 신호 · 키워드 · 처리 인계와 그 파일, S3 `source/` · `verified/` · `staging/` · `deliverable/` · `export/` · `inpaint/` · `input/` 접두사 | 작업 행(상태 · 멈춘 단계 · 국가 · 언어 · 규제분류 · 브랜드 · 카테고리 · 시각 — 상품명 · 상품코드는 지움) · 처리 시도 기록(오류 메시지는 지움) · 작업 이벤트 · 사용량 · 감사 로그의 행위(내용은 지움) |

  - 변경: 지금 취소는 작업 이벤트(`event_log`)도 지운다. PRD F-JOB-07 H(남는 것 = 작업 이벤트)에 맞춰 **지우지 않는다**. 이벤트에는 문구를 담지 않는다.
- **사유 기록:** 사용자 취소 / 자동 취소는 작업 이벤트에 사유로 남긴다(PM 11-24). API 응답에는 없다(아래 FE 협의 ⓐ).
- **자동 취소된 작업에 조작했을 때:** 사용자가 취소한 작업과 같다.
  - `GET /jobs/{jobId}` · JOB-05 → 200, `status`·`userFacingStatus` = `cancelled`.
  - JOB-01 PATCH · ANL-01 · SEC-03 · SEC-04 · CFM-02 · CFM-04 · FIN-01 · FIN-05 POST(⑧) · FIN-06 · JOB-07 → 409 `INVALID_STATE`(블록 · 섹션 PATCH는 `details.reason: job_not_editable`), JOB-06 → 409 `RETRY_NOT_ALLOWED`. 지금과 같다.
  - **변경:** SRC-02 업로드 · SRC-03 순서 · SRC-04 삭제 · FIN-04 내보내기는 지금 상태 검사가 없어 취소된 작업에도 새 데이터가 생긴다 → 409 `INVALID_STATE`(사유 없음)로 막는다. 이 검사는 작업 행 잠금 아래서 한다.
  - **FIN-04 내보내기와 취소가 겹칠 때:** 내보내기는 작업 행을 잠근 채 읽기 · 파일 업로드 · 산출물 기록 · 커밋까지 한다. 취소가 먼저 잠그면 내보내기는 409, 내보내기가 먼저면 취소는 그 커밋 뒤에 진행해 방금 만든 산출물 행 · 파일까지 지운다(어느 순서든 취소 뒤 산출물이 남지 않는다). 그동안 같은 작업의 사용자 취소(JOB-04)는 내보내기 시간만큼 기다린다. 24시간 자동 취소 점검은 기다리지 않고 그 작업을 이번 주기에서 건너뛰며, 내보내기가 성공하면 마지막 움직임이 새로 찍혀 취소되지 않는다. 복구 점검에서 작업 행을 잠그는 다른 단계(권한 만료 · 집계 복구 · 취소 잔여 정리)도 처리 중 작업에 한정되지 않으므로(예: N5 검수 · N4 오류 작업의 하류 실행도 집계 복구 대상) 같은 방식으로 잠긴 작업을 그 주기에서 건너뛴다 — 기능은 그대로이고 다음 주기에 다시 본다. 인계 · 대기 재전달은 작업 행을 잠그지 않는다. (FIN-04 는 상태 제한이 없다 — FE 가 어느 상태에서 내보내는지는 확인하지 않음.)
  - JOB-04 다시 취소 → 200(반복 취소 허용, 지금과 같음).

#### ⑤ 처리 시간 상한 30분 (G17 25번)

- **대상:** 분석중(`processing · N2`) · 번역중(`processing · N4`) · 최종 렌더 중(`processing · N6`). 원인과 상관없다 — GPU가 꺼진 경우 포함.
- **기산점:** 그 상태에 들어간 때(`status` 또는 `currentStep`이 바뀐 시각). 대기 포함. [다시 시도]로 다시 `processing`이 되면 처음부터 다시 센다.
- **판정:** 서버 점검(앞 주기가 끝난 뒤 1분 쉬고 다시 돎 — 늦어짐 상한은 ④와 같이 보장하지 않음)이 30분이 지난 작업을 `failed · (그 단계) · failed`로 보낸다. 재시도 한도 · 렌더 실패 같은 원인별 규칙이 먼저이고, 이것은 그걸로 끝나지 않은 작업을 거두는 안전망이다.
- **실패 사유:** 그 단계에서 끝나지 않은 처리 시도(대기 · 실행 중)를 `failed`로 닫고 `errorCode: PROCESSING_TIMEOUT`(task `errorCode` — 자유 텍스트 값 공간, HTTP `error.code` 아님)을 단다. JOB-05 `items[]`에 그대로 보인다. N4도 섹션 실행 실패가 아니라 작업 오류다.
  - 닫은 시도에 등록됐지만 아직 채택 전인 인계는 같은 자리에서 거절로 닫는다(`reject_reason: processing_timeout`, 산출물 미채택) — 채택 메시지 처리를 기다리지 않는다(배포 점검 gate 는 열린 인계를 busy 로 센다).
  - N4 인페인트 시도를 닫으면 인페인트 실패와 같은 대체 기록을 남긴다(원본 배경 · `inpaintStatus: failed` · `warningBadge: processing_failed`). 이때 자동 재시도 · 미리보기 · 다음 단계 전이는 만들지 않는다(오류 상태 · 수동 재시도). 번역 [다시 시도]로 N5 에 가면 그 섹션은 원본 배경에 경고가 보이고, [중단] → N3 → 다시 진행해 인페인트가 성공하면 경고는 지워진다.
- **오류 뒤(PM 11-25 변경 — 시간 초과 뒤에도 사용자 재시도 가능, 재시도로 다시 처리 중이 되면 30분을 새로 센다):**
  - N2: ANL-01로 다시 분석(새 분석 실행 · 실행별 한도 — 기존과 같음) · JOB-07 [중단] → N1.
  - N4: 오류 화면 [다시 시도]는 JOB-08 `/resume`(작업 단위 — 아래 「N4 [다시 시도]」) · JOB-07 [중단] → N3. JOB-06(시도 단위)은 N5 개별 미리보기 재시도 등 기존 화면에서 그대로이고, N4 오류 화면에서는 JOB-06 을 함께 부르지 않는다(FE 11-27).
  - N6: 시간 초과는 시도만 실패로 닫고 최종 렌더 실행은 남긴다 → JOB-06 · FIN-01 [다시 시도]가 같은 실행 안에 새 시도를 만든다. 누적 한도 소진 · 고정 입력의 렌더러/FE 번들 불일치 · 기록 누락이면 그대로 재시도 불가(JOB-05 `retryable: false` · 409). JOB-07 [중단] → N5(N6 확장 — 합의(FE 11-29) · 구현 완료·서버 배포 대기, 처리 중 `render_in_progress` · 저장 대기/뒤 `render_completed` 409).
  - 한도(PM 11-27 「가」): 시간 초과라는 이유로 같은 실행에 재시도 횟수를 더하지 않는다 — 기존 누적 한도대로. 한도를 다 쓴 처리는 N4 에서는 아래 실패 규칙으로 대체 진행하고, N6 은 지금처럼 재시도 불가다.
  - 중복 재시도 요청: 새 시도는 **최대 1개**. FIN-01 은 재시도가 이미 진행 중이면 그 시도를 돌려주고(202), JOB-06 은 이미 대체된 옛 시도 id 로 다시 오면 409 `RETRY_NOT_ALLOWED`(현재 실패 시도만 재시도).
  - 모두 셀러 차례라 ④ 대상(24시간 뒤 자동 취소).
- **결과 채택과 시간 초과의 순서:** 둘 다 같은 작업 행 잠금 아래서 일어나고, 먼저 끝난 쪽이 정한다(점검은 잠근 뒤 상태를 다시 본다).
  - 30분이 지났더라도 **점검보다 정상 결과 채택이 먼저 끝나면** 그 결과를 쓴다(단계가 넘어가 처리 중이 아니므로 점검은 아무것도 하지 않는다).
  - **시간 초과가 먼저 확정되면** 그 뒤 도착한 결과는 아래처럼 거절한다.
  - 점검은 앞 주기가 끝난 뒤 60초 쉬고 다시 돌므로(`python -m app.recovery --interval 60`), 30분을 넘긴 뒤 실제 판정까지 그만큼 늦을 수 있다.
- **늦게 끝난 결과는 채택하지 않는다.** 시간 초과로 닫은 시도는 실행 권한 세대(lease epoch)를 올린다. 그 뒤 워커가 결과를 보고해도 — 서버 안 워커는 권한 없음으로, 원격 워커는 늦은 인계 거절 기록만 남기고 — 결과를 DB에 반영하지 않으며, 작업 상태 · 단계를 바꾸지 않고, 다음 단계 처리도 시작하지 않는다(오류 유지).
  - 영구 제외: 시간 초과로 닫은 시도(`failed` + `PROCESSING_TIMEOUT`)는 그 뒤 다른 시도의 [다시 시도]로 작업이 다시 `processing`이 돼도 인계 등록 · 채택 권한 인수 · 최종 채택에서 모두 거절한다(인계 `reject_reason: processing_timeout`, 산출물 미채택). 권한 만료(`LEASE_EXPIRED` 등)로 실패한 현재 시도의 늦은 인계를 처리 중에 저장 복구로 채택하는 기존 규칙과는 다르다 — 그 규칙은 그대로다.
  - 다시 시도한 다른 시도(예: 번역)가 끝나면 그 결과는 정상으로 쓰고, 그 뒤 만드는 미리보기도 기존 규칙을 따른다. 시간 초과로 닫은 인페인트의 늦은 결과는 섹션 배경 · 미리보기 입력에 들어가지 않는다.

##### N4 [다시 시도] — 작업 단위 재시도 (JOB-08 `/resume` · JOB-05 `jobRetry`)

상태: 정책 = PM 확정(11-27 1차 · 2차). 계약 = FE 동의(11-27 회신) · 응답 세부 FE 합의(11-28 회신, 아래 「응답 세부」). 구현 = 로컬 구현(feature/job-auto-cancel · #157 미병합 — 판정 · 공개 경로 JOB-08 · JOB-05 `jobRetry`) · **미배포.** 이 절은 develop · 운영 · dev 반영을 뜻하지 않는다.

- **요청:** `POST /jobs/{jobId}/resume`, 본문 없음. 받는 상태는 `failed · N4`(진행 중인 하류 실행이 있을 때)만 — 그 밖(이미 처리 중인 중복 요청 · 취소 등)은 409 `INVALID_STATE`. 남의 작업 · 없는 작업은 404.
- **판정(시도마다 셋 중 하나):**
  - **다시 실행** — 시간 초과로 닫혔고 단계별 누적 한도가 남은 처리(인페인트 · 스타일 · 라벨 · 로고 · 번역 · 미리보기), 재시도할 수 있는 일반 실패(번역 · 렌더 — JOB-06 과 같은 한도 · 차단 규칙).
  - **대체 진행(차단 아님)** — 한도를 다 쓴 처리, 그리고 시간 초과가 아닌 인페인트 · 스타일 일반 실패(한도가 남아도 다시 실행하지 않는다), 한도가 남지 않은 미리보기 실패(소진이면 원본 표시, 렌더러 · 번들 불일치 · 기록 누락처럼 소진이 아니면 진행 단계가 새 입력으로 다시 그린다), 번역 대상 0 번역을 실패 규칙으로 마무리: 인페인트 = 원본 배경 + 실행 실패 표시, 스타일 = 역할 기본값, 미리보기 = 원본 표시, 번역 = 성공분 보존 · 실패 칸 빈 칸(다시 할 수 없는 번역은 성공분 없는 섹션도 빈 칸으로 N5). 규칙 검사는 지금처럼 검사 실패 유지로 진행(PM 11-10).
  - **차단** — ① 작업 전체 번역 성공 0: 번역 대상이 있는 섹션의 번역이 모두 끝났는데 성공 블록이 0 이고 다시 실행할 번역 · 라벨 · 로고가 없을 때(셀러 제외 섹션 · 번역 대상 0 섹션은 계산에서 뺀다. 이번 재시도 대상이 0 인 섹션이라도 섹션 번역 대상이 있으면 그 섹션의 유효 성공분을 센다). ② 라벨 · 로고의 한도 소진 · 다시 할 수 없는 실패 — **임시 동작**: 확정 정책(일부 섹션 실패 = 원본 그대로 + 실행 실패 배지로 N5, 작업 전체 처리 대상 블록이 모두 실패했을 때만 N4)의 구현은 후순위(PM: 3차 11번 → 10번 → 13번 뒤)라 그 전까지 막힘으로 둔다. 출구는 [중단] → N3 → 해당 섹션 제외(FE 11-28: 이 경로 FE 연결 구현 · Mock 검증, 실제 dev 미검증). N3 복귀 뒤 실패 섹션 · 처리 종류를 알려 주는 응답 값은 아직 없다(`blocking`은 N4 응답 시점의 판정이며 N3 에서 다시 조회되지 않는다 — 미해결).
- **원자성:** 작업 행을 잠근 뒤 전부 판정한다. 차단이 하나라도 있으면 새 시도 0 · 상태 그대로로 409 `RETRY_NOT_ALLOWED` + `details.blocking`. 일부만 다시 실행하지 않는다. 같은 작업의 동시 · 중복 요청은 잠금 아래에서 한 벌만 만들고, 나머지는 `INVALID_STATE`.
- **성공 202:** `jobId` · `status` · `currentStep` · `retriedTaskIds` · `fallbackSectionIds`(`JobResumeAccepted`, 아래 「응답 세부」). 다시 처리 중이 되면 30분을 새로 센다. 다시 실행할 것이 없으면 같은 요청에서 바로 `review · N5`가 될 수 있다. FE 는 202 뒤 JOB-05 재조회 — `processing · N4`면 진행 화면, `review · N5`면 진행 화면 없이 N5.
- **늦은 결과:** 시간 초과로 닫힌 옛 시도의 결과는 재시도 뒤에도 채택하지 않는다(위 「늦게 끝난 결과」).
- **JOB-05 `jobRetry`:** `{available, blocking}` — `failed · N4`이고 진행 중인 하류 실행이 있을 때만 싣고, 그 밖(`failed · N4`가 아닌 상태 · `failed · N4`인데 진행 중인 하류 실행이 없음 — JOB-08 은 INVALID_STATE)은 속성 생략(null 아님). 속성이 없다는 것은 재시도 가능 · 불가를 정한 값이 아니다. JOB-08 과 같은 판정 함수. 조회 뒤 상태가 바뀔 수 있어 JOB-08 이 잠근 뒤 다시 판정하므로 `available: true`가 요청 성공을 보장하지 않는다. `items[].retryable`(시도 하나의 JOB-06 가능 여부) · HTTP `error.retryable`과 다른 값이며, 이 속성이 없는 서버 응답에서 FE 는 `items[].retryable`로 작업 전체 가능 여부를 추정하지 않는다.
- **응답 세부(FE 11-28 합의 · 로컬 구현 · 미배포 — 배포된 서버는 아직 이 값들을 내지 않는다):**
  1. 202 목록 — `retriedTaskIds`(이번 요청이 새로 만든 재시도 시도만, 후속 처리 미포함) · `fallbackSectionIds`(대체 진행 처리가 있는 섹션, 중복 제거 · 오름차순, 그 섹션 처리 완료를 뜻하지 않음). 둘 다 항상 싣고, 없으면 빈 배열. 진행 · 완료 판단은 JOB-05.
  2. `blocking[].stage` — 차단 전용 값 `label` · `logo` · `translate`(JOB-05 `TaskType`은 그대로 — TaskType 으로는 라벨 · 로고 · 스타일이 `section` 하나로 합쳐진다).
  3. `blocking[].reason` — 대응표: 누적 한도 소진 → `retry_limit_exceeded`, 한도는 남았지만 다시 할 수 없음(라벨 · 로고 일반 실패) → `not_retryable`, 작업 전체 번역 성공 0 → `job_translation_zero`. 지금 정책에서 생기지 않는 내부 사유(정책 표 변경 · 등록 밖 단계)는 공개 값을 두지 않고, 생기면 다른 값으로 바꾸지 않는다(서버 오류로 드러낸다).
  4. 작업 전체 차단 — `{sectionId: null, stage: translate, reason: job_translation_zero}` 항목 하나. `sectionId` 가 있으면 그 섹션의 그 처리, `null` 이면 작업 전체 판정.
  (참고) 적용 박스를 읽을 수 없는 섹션이 대체 진행 뒤 미리보기 입력이 되면 `/resume` 이 반복해서 500 이던 문제는 7.2 ② 실패 기록(#157 `2e33c33`)으로 풀렸다 — 202, 그 섹션은 미리보기 실패 시도로 남고 다른 미리보기 실패와 같이 N5 로 간다. 새 오류 계약은 쓰지 않았다.

#### ⑥ FE 협의 항목 (11/26 공유 · 11/28 확인)

- ⓐ **자동 취소 안내 문구**(PM 초안 「24시간 동안 움직임이 없어 작업이 취소되었습니다.」 → 확인 → 보관함): 지금 응답에는 사용자 취소와 자동 취소를 가르는 값이 없다. 응답에 구분 값을 둘지(새 `details.reason` 또는 필드 — 계약에 없는 값이라 PM · FE 합의 뒤에만) 「취소된 작업」 공통 안내로 둘지 정해야 한다.
- ⓑ **새 값 처리:** `cancelled` · `rendering` · `awaiting_save`. 지금 FE는 `currentStep`으로 화면을 고르고 `jobStatus`는 `failed`만 본다 → N6 `failed`(③ 자동 재시도 없는 렌더 실패 — 한도가 남으면 [다시 시도] 가능 · ⑤ 시간 초과)를 N6 화면에서 어떻게 보일지.
- ⓒ **409 처리:** 취소된 작업에 조작하면 409를 받는다. FE 11-25 회신: 현재 FE 공통 호출(`ApiRequestError`)은 HTTP status와 응답 body를 보존한다(앞서 적은 「상태 코드를 버린다」는 과거 조사 시점 서술 — 정정). 합의한 처리(FE 11-25 계약 동의 — FE 구현 · 검증 완료 아님): 409를 받으면 작업을 다시 조회해 실제 `cancelled` 또는 `archived`(전환 기간 — ⓓ)일 때만 취소 안내 · 보관함 이동, 그 밖의 409는 기존 오류 처리.
- ⓓ **호환(적용 순서):** 서버가 먼저 바뀌어도 FE는 `currentStep` 기준이라 화면 선택은 같다. `archived`와 `cancelled`를 둘 다 취소로 다루면 순서와 상관없다. FE가 먼저 바뀌면 옛 서버의 `archived` · N6 `reviewing`을 그대로 받는다.

#### ⑦ 남은 것

- (확정 11-25) N6 렌더 실패 → `failed · N6` 전이(③): **자동 재시도가 없거나 끝난 실패면 바로 `failed · N6`**, 사용자 [다시 시도]는 JOB-05 `retryable` 에 따른다. PM 결정 — PRD 개정 불필요. `retryable: false` 대표 사례: 재시도 한도 소진 · 고정 입력의 렌더러 · FE 번들 불일치 또는 기록 누락 · 최종 렌더 이미지 경계 이탈(`IMAGE_BOUNDARY_EXCEEDED`, 아래). (PM 11-25 변경: 시간 초과 자체는 더 이상 재시도 불가 사유가 아니다 — ⑤. 한도를 소진한 시간 초과는 PM 11-27 결정 「가」 — 횟수를 더하지 않는다, ⑤.) [중단](→ N5)은 JOB-07 N6 확장(G17 10번 — 합의(FE 11-29)·구현 완료·서버 배포 대기, 재확정은 새 실행으로 한도를 새로 셈).
- **(확정 12-02) N6 이미지 경계 이탈** — PM 12-01 · 12-02 · FE 12-02. 서버 상태: 계약 확정 · 서버 구현 대기(로컬 구현 `feature/n6-boundary-check` · 미병합 · 실제 활성화는 FE 경계 오류 화면과 같은 배포).
  - **(12-08 · 1.2.0 임시 꺼짐 — N5 경계 이탈 오탐, client #65)** 원인 수정 전까지 FE N5 경계 이탈 안내 · 차단(`N5_IMAGE_BOUNDARY_RELEASED=false`)과 서버 N6 경계 실패 처리(`app/boundary.py` `ERROR_CODE = None` — 새 스위치 · 환경 변수 없음)를 함께 끈다. 아래 규칙 가운데 **실패 처리만** 멈춘다.
    - 그대로: 섹션 · 최종 합성 판정과 내부 기록(채택 인계 `renders[].boundary` · `boundary`), 입력 revision · 렌더러 판 · 산출물 정합성 검사, 경계 이탈이 아닌 렌더 실패와 그 재시도, 규제 검사 · 필수 칸 등 확정 조건, A+ 별도 렌더 경로(원래 경계 판정 없음).
    - 바뀜(계약 변경): 글자가 잘린 결과도 N6 성공 · 산출물로 채택되어 잘린 채 다운로드된다. 새 시도는 `IMAGE_BOUNDARY_EXCEEDED` 로 실패하지 않는다. 잘린 섹션은 재사용하지 않고 매번 다시 그린다(기존 재사용 조건 그대로).
    - 기존 실패: 꺼지기 전에 저장된 `IMAGE_BOUNDARY_EXCEEDED` · `failed · N6` 는 남고, 재시도를 더는 막지 않는다(횟수가 남고 실행 진행 중이면 JOB-05 `retryable: true` · FIN-01 · JOB-06 새 시도 → 같은 입력이면 잘린 결과로 성공). 아래 「되돌림 원칙」의 「정책을 철회하고 재개하는 것은 별도 결정」에 해당하는 결정이다.
    - 다시 켤 때는 FE `N5_IMAGE_BOUNDARY_RELEASED` 와 서버 `ERROR_CODE` 를 함께 켠다.
  - 최종 렌더는 섹션마다 글자 ink 가 섹션 촬영 영역 밖으로 잘리는지, 원본별로 포함 섹션을 쌓은 최종 이미지 밖으로 나가는지 판정한다(같으면 정상 · 허용 오차 0 · 서버가 새로 재지 않고 FE 내부 렌더 측정을 쓴다).
  - 잘림이 있으면: task errorCode `IMAGE_BOUNDARY_EXCEEDED` · JOB-05 `retryable: false` · 자동 재시도 없음 · [다시 시도](FIN-01 · JOB-06) 409 `RETRY_NOT_ALLOWED`(기존 경로 · 새 시도·횟수 없음) · `failed · N6 · failed` · 산출물 없음(부분 산출물 없음) · [중단] → N5(수정 유지).
  - FE 는 경계 오류 화면에서 [다시 시도]를 숨기고 [중단]만 둔다(errorCode 로 화면 선택, 버튼은 `retryable`).
  - 실패가 아닌 것: 일반 박스 넘침(글자가 배치 박스만 넘고 섹션 안) · 판정 없음 상태의 확정(허용 유지). 확정(CFM-04)에 새 409 없음.
  - 경계 이탈이 아닌 렌더 실패(일시 실패 · 측정 실패 · 렌더 환경)의 재시도 · 자동 재시도는 바뀌지 않는다. 한 시도에 경계 이탈과 다른 섹션 실패가 함께 있으면 errorCode 는 `IMAGE_BOUNDARY_EXCEEDED`(재시도 불가), 시도 전체를 멈춘 실패가 있으면 그 실패의 코드.
  - **후속(PM 12-02)**: 실패 섹션 · 블록 · 실패 당시 입력 식별의 공개와 N5 복귀 뒤 서버 실패 블록 표시(`/preview` `finalRenderBoundaryFailure` 안 — FE 동의 기록은 보존) · N5 `result.boundary` · 공개 상세의 rule · 중복 종류 표현. 이번에는 공개 응답에 상세가 없다(내부 기록만). PM 은 환경별 측정 차이(대체 글꼴 등)로 인한 복귀 표시 한계를 수용했다.
  - 이전 결정 이력: 12-01 에는 「N6 경계 실패 뒤 N5 복귀 때 실패 블록 식별 = 이번 범위(요구 확정)」였으나 12-02 로 이번 출시에서 빠졌다 — **이번 출시에는 N5 복귀 뒤 서버 값으로 실패 블록을 표시하지 않는다.** 실패 상세는 서버 내부 기록에만 남는다.
  - **되돌림 원칙(확정 12-02)**: 경계 실패 전환이 켜진 서버를 꺼진 판(`IMAGE_BOUNDARY_EXCEEDED` 연결 전 판)으로 되돌리면 이후 렌더의 경계 실패 전환이 꺼진다. 이미 저장된 `IMAGE_BOUNDARY_EXCEEDED` · `failed · N6` 는 남지만, 꺼진 판에서는 그 실패의 재시도가 허용되고(횟수가 남으면 JOB-05 `retryable: true` · 재시도하면 글자가 잘린 그림 그대로 성공해 산출물이 생긴다) 새 N6 도 경계 이탈을 막지 못한다.
    - **경계 정책을 유지할 수 없는 판으로 되돌린 경우, 사용자 안내만으로 정상 서비스를 재개하지 않는다. 기존 유지보수 절차를 이용해 제한하고, 경계 정책을 유지하는 수정 이미지로 재개한다. 정책을 철회하고 재개하는 것은 별도 결정이다.**
    - 셀러에게 [다시 시도] 대신 [중단] → N5 수정을 안내하는 것과, 되돌림 시점과 그 전 `IMAGE_BOUNDARY_EXCEEDED` 작업 목록을 기록 · 확인하는 것은 보조 조치다 — 안전한 정상 서비스 복구가 아니다.
    - 저장된 실패 코드를 지우거나 새 스위치 · 환경 변수 · 복구 장치를 두지 않는다.
- 작업 이벤트(G17 3번)의 전체 목록 — PRD에 이벤트 이름 · 시점 · 값 목록이 없다(NFR-29 종류만). 이번에는 취소(사유) · 시간 초과 오류만 남긴다.
- 적용 순서: 0017 은 이전 서버 코드와 같이 쓰면 안 된다(옛 코드는 취소를 `archived` 로만 검사하고 시각 열을 모른다). 0017 downgrade 는 열 · 값만 되돌리며 자동 취소로 지운 콘텐츠는 되살리지 않는다.
  - **DB 에 직접 붙어 app 코드를 실행하는 프로세스는 모두 같은 판으로 함께 바꾼다**: API · CPU 워커 · 복구 프로세스, 그리고 원격 GPU 호스트의 OCR 워커(N2 분석)와 GPU 워커(인페인트). 저장소 코드 기준 GPU 제어 경로는 같은 프로세스 호출(InProcess — `gpu/worker.sh` 가 `DATABASE_URL` 을 요구)이고, 옛 코드는 작업 상태 `cancelled` 를 취소로 보지 않는다. 로컬 혼합 판 검증(11-25): 옛 GPU 코드가 **취소 전에 얻은 권한**으로 취소 뒤 결과를 등록하면 rejected 인계 · 산출물 메타데이터 행이 남는다. 취소 뒤 **새 권한 획득은 막힌다**. 그 인계의 실제 채택 · S3 파일 잔존 · 옛 OCR 워커 조합은 검증하지 않았다. 「옛 GPU 워커 유지 가능」은 **성립하지 않는다**(이전 판 설명 철회).
  - 새 코드를 0017 전 DB 에 붙이면 상태 전이 호출에서 실패한다(로컬 확인). 기동 시 판 불일치를 자동으로 알아채는지는 검증하지 않았다 — 적용 뒤 `alembic_version` 을 따로 확인한다.
  - 실제 dev GPU 호스트의 제어 경로 · 실행 판은 아직 확인하지 않았다 — 확인 블록 · 혼합 판 결과는 작업 계획 문서.
- 이 삭제형 자동 취소는 「작업 보존 · 계정별 재개」 요구의 구현이 아니다(재진입은 이후).

#### ⑧ 첫 다운로드 = 완료 (F-FIN-03 · PM 11-25 D1~D4)

[PM 11-25 확정 · FE D1 동의(11-25) · 로컬 구현 `feature/first-download-complete` · 미배포] 정본(F-FIN-03 · 05 상태 정책 · 용어집 「완료」)은 **[저장]과 첫 다운로드 중 먼저 일어난 것이 완료**다. 지금까지는 FIN-06 저장만 완료를 만들어, 내려받기만 한 작업이 저장 대기로 남고 24시간 자동 취소(④) 대상이 됐다.

- **D1 — `POST /jobs/{jobId}/exports/{artifactId}/download`**(요청 본문 없음, 응답은 GET 과 같은 `DownloadResponse`). N6 의 두 다운로드 동선(선택 항목 내보내기 · 행별 개별 다운로드)이 부른다. 두 동선 모두 먼저 `POST /jobs/{jobId}/export`(FIN-04 — 묶음은 고른 구성요소, 행별은 `{components:[그 타입]}`)로 산출물을 만들고 응답 `ExportResponse.artifactId` 로 이 경로를 부른다(FE 현행도 두 동선이 같은 artifactId 다운로드 함수를 쓰고 타입별 GET `…/export/download?artifactType=` 은 부르지 않는다). 그래서 타입별 GET 에는 POST 짝을 두지 않는다.
- **처리 순서**(저장 대기 · 완료 공통 — 산출물 검증을 건너뛰는 분기 없음): 소유 확인(404) → 작업 행 잠금(취소 · 자동 취소 · 저장과 같은 잠금) → 상태 판정 → 산출물 검증(그 작업 소속 · 배포 가능 · 생성됨 · 파일 키 — 아니면 404, 상태 변화 없음) → 링크 서명 → (저장 대기면) 완료 기록 → 커밋 → **커밋이 성공한 뒤에만 링크 응답**.

| 작업 상태 | 응답 | 기록 |
|---|---|---|
| 저장 대기(`review · N6 · awaiting_save`, 최종 렌더 성공) | 200 링크 | `done · N6 · done` · `is_saved = true` · `saved_at = now()`(FIN-06 과 같은 열 — 새 열 없음) |
| 완료(`done · N6`) | 200 링크 | 쓰지 않음 — **`saved_at` 그대로**(D3) |
| 취소(`cancelled`) | 409 `INVALID_STATE` · 사유 없음(④) | 없음 |
| 처리 중 · 렌더 오류 · N5 이전 | 409 `INVALID_STATE` · 사유 값 없음(합의 전) | 없음 |

- **D3 — 최근 저장 시각 정책 유지.** 완료 전이(첫 다운로드)와 매 [저장](FIN-06 현행)이 `saved_at` 을 쓴다. 반복 다운로드 · 응답 유실 뒤 재요청은 쓰지 않는다.
- **D4 — 오래된 묶음 허용.** 재렌더 전에 만든 묶음으로도 완료된다(묶음과 렌더 결과를 잇는 기록이 없다 — 판정하지 않음). 저장 대기의 최종 재렌더는 막는다(③ — FIN-01 409).
- **반복 · 동시 · 재요청:** 완료 기록은 잠금 아래에서 본 실제 상태가 저장 대기일 때만 쓴다 → 묶음 · 행별 동시 2건, 응답 유실 뒤 재요청, 커밋 결과가 불명확했던 요청의 재요청 모두 **완료 전이 최대 1번 · 보관함 카드 1개**(카드 = 작업 행 투영). 「이미 완료됐을 것」으로 가정하지 않고 매번 실제 상태로 다시 판정한다(완료 유지 · 완료 재시도 · 취소면 409). 멱등 키는 두지 않는다.
- **오류:** 오류 때 링크는 나가지 않는다. 이 경로 전용 오류 구분(일시 장애 · 커밋 결과 불명확 · 예상 못 한 오류별 HTTP 상태 · `retryable`)은 **합의 전** — 지금은 기존 공통 오류 처리를 따르고, 커밋 실패는 서버 로그에 남긴다. FE 는 POST 오류 때 다운로드를 시작하지 않고 **GET 으로 대신하지 않는다**.
- **자동 취소와의 관계:** 완료(`done`)는 ④ 대상이 아니다. 이 POST 는 `/jobs/{jobId}` 아래 POST 라 마지막 움직임으로 센다(④ 목록). 과거 다운로드 · 기존 묶음만으로 옛 작업을 완료로 바꾸지 않는다(소급 없음).
- **D2 — 기존 GET 두 경로**(`GET …/exports/{artifactId}/download` · `GET …/export/download`)**는 아직 그대로**(상태를 바꾸지 않고 저장 대기에서도 링크를 준다). 순서: 서버 POST 추가 → FE 전환 → 연동 확인 → GET 을 완료(`done · N6`) 작업에서만 허용 — **GET 제한은 후속 PR · 두 번째 배포 이미지**이고 그 오류 값은 합의 전이다. GET 우회가 남는 동안(또는 합의된 대책 전) 24시간 자동 취소는 켜지 않는다(`0`).
- **구버전 탭:** GET 제한 뒤 이미 열린 옛 화면은 저장 대기 다운로드에서 실패 문구를 보인다 — 팀 사용자에게 새로고침 뒤 다시 내려받도록 안내한다(PM 11-25).
- 작업 이벤트(완료 · 계기 첫 다운로드)는 이벤트 목록(⑦) 확정 뒤 — 이 절과 분리.

### 7.9 A+ 템플릿(규격 변경 · 아마존 A+) — 합의된 원칙 · 미정 목록

[A+ · 합의(AI 11-26 · 11-27 · FE 11-26 · PM 11-27 · FE 12-01 D1~D6) · 채널 · 업로드 안내 = 계약 확정·서버 구현 대기 · 결과 조회 · 텍스트 슬롯 저장 = 명세 반영(12-01)·구현 완료·서버 배포 대기]
AI 단계 코드(`pipeline/aplus/` — 라벨 · 7칸 구성 · 누끼 · 압축 · 압축 뒤 규칙 검사)는 develop에 들어 있지만 「개발용 v1 — 운영 계약 아님」(`docs/ai/aplus.md`)이고, 서버 연결 · FE 화면은 없다.
이 절은 AI · FE · PM과 **합의된 것만** 원칙으로 적고, 경로 · 필드 이름 · 오류 사유처럼 합의되지 않은 것은 ③ 미정 목록에 둔다. 명세(`openapi.yaml`)에는 ①만 실었다.
FE는 「세부 필드 · 오류 코드는 OpenAPI 확정 뒤 반영」(FE 11-26)이므로 ③의 `BE 제안 — FE 확인 요청`은 확정이 아니다. 「미합의」 항목은 코드에서 정하지 않는다.

#### ① 명세에 실은 것 — 계약 확정·서버 구현 대기

| 항목 | 내용 | 명세 위치 | 근거 |
|---|---|---|---|
| 채널 식별 | A+ 채널 `code` = `amazon_us_aplus`(`spec.json`의 `site` 값). FE는 숫자 id가 아니라 `code`로 알아본다. `site`라고 모두 A+가 아니다 | `SpecType` · `ChannelSpec.code` · masterChannelSpecs | AI 11-26(이 값 밖의 채널 코드 없음 · BE 안에 맞춤) · FE 11-26 A6 |
| 선택 요청 | `specType: site` + `channelSpecId`(POST · PATCH /jobs). 지원하지 않는 규격은 화면에서 고를 수 없다 | JobCreate · JobPatch | FE 11-26 A6 |
| 채널 검증 | 생성 · 수정(보냈을 때): 채널 있음 · 활성 · `specType` 일치. 최초 분석: `site`면 채널 있음 · 활성 · `site`. 거절 = 400 `VALIDATION_ERROR` · `details.fields` `loc: [body, channelSpecId]` · 새 `error.code` · `details.reason` 없음 · FE는 `loc`으로 처리(`msg`로 분기하지 않음). A+ 작업의 채널 오류를 원본 경로 · 다른 규격으로 바꿔 진행하지 않는다 | `channelSpecId` · analyzeStart | AI 11-26 · FE 11-26 A6 |
| 업로드 안내 | A+ 채널 응답의 빈 모듈 목록 = 「안내 없음」(「제한 없음」 아님). FE는 기준이 정해지기 전까지 임의의 제한값을 표시하지 않는다. 없는 `channelSpecId` = 404 | masterUploadGuide | FE 11-26 A7 |
| 규격 데이터 위치 | 가이드 상한 · 템플릿 14개 정의는 `spec.json` 단독, DB 미적재 | masterUploadGuide | AI 확정(BE 동의) |
| 결과 조회 | `GET /jobs/{jobId}/aplus` — 최상위 `resultId` · `omittedPositions` · `modules[]` / 모듈 `moduleId` · `position` · `displayOrder` · `state` · `bucket` · `revision` · `template` · `layout` · `mode` · `mirror` · `texts[]` · `images[]` · `render` / 텍스트 슬롯 `textSlotId` · `field` · `itemIndex` · `fieldPath` · `order` · `text` · `textOrigin` · `sourceBlockIds` · `revision` · `edited` · `layoutAdjust` · `check` · `signals[]`. 유형명 필드 없음(FE가 `spec.json` `slots[position].name_ko`) | aplusGet · `AplusResult` · `AplusModule` · `AplusTextSlot` | FE 12-01 D3 · 확정 12-01(유형명) |
| 표시 순서 | 모듈: `displayOrder` = 만든 모듈만 `position` 오름차순 1부터(Module 번호) · 제외한 모듈도 응답에 남고 번호 그대로 · 생략 자리는 `omittedPositions`. 슬롯: `order` 1부터 · 기본 순서 `label` → `headline` → `subheadline` → `body` → 반복 항목 `title` · `body`. 두 경우 모두 배열 순서도 같다 | `AplusModule.displayOrder` · `AplusTextSlot.order` | FE 12-01 D1 · D2 |
| 결과 판 없음 | 200 + `resultId: null` · `modules: []` · `omittedPositions: []`(원본 규격 · 구성 채택 전 · 구성 실패) | aplusGet | FE 12-01 D4 |
| 슬롯 저장 | `PATCH /jobs/{jobId}/aplus/text-slots/{textSlotId}` — 요청 `{ text, revision, layoutAdjust }`(바꾼 필드만) · 응답 `{ textSlot, rerenderTaskId }` · 대상은 `textSlotId`로만(본문의 `fieldPath` 등 → 422). `revision`만 보낸 요청(바꿀 필드 없음) → 422. 처리 순서 · 멱등 · 409 는 블록 PATCH 「저장 공통」 그대로 | aplusTextSlotPatch · `AplusTextSlotPatch` | FE 12-01 D5 · FE 11-26 v3 · 422 = FE 동의 12-02 |
| 모듈 제외 | `PATCH /jobs/{jobId}/aplus/modules/{moduleId}` — 요청 `{ action: exclude \| restore, revision }`(둘 다 필수 · 정의되지 않은 키 422) · 선택 `Idempotency-Key` · 응답 = 갱신된 모듈 전체(aplusGet `modules[]` 한 항목과 같은 모양). `moduleId` = 정수(int64 — 서버 발급 `aplus_module.id`). 모듈에 `bucket`(`include` \| `exclude`) · `revision`을 더한다. **처리 순서 = sectionPatch 1~7 그대로**: 형식 422 → 작업 소유 404 → 작업 잠금(대기 한도 초과 503) → N5 검수 중이 아니면 409 `INVALID_STATE` `job_not_editable` → 멱등(같은 키 · 같은 요청 = 최초 응답 · `Idempotent-Replayed: true`, 다른 요청 409 `DUPLICATE` `idempotency_key_reused`) → 현재 결과 판의 모듈이 아니면 404 → revision이 다르면 409 `REVISION_CONFLICT` · `details.current` = 최신 모듈 전체(**같은 상태 요청이어도 revision 검사가 먼저**) → 이미 같은 상태(제외인데 제외 · 포함인데 복원)면 200 변경 없음(revision 그대로 · 멱등 기록 대상) → 적용(bucket 변경 · revision +1 한 번 · 멱등 기록과 한 트랜잭션). 같은 요청 = 작업 · `moduleId` · `action` · `revision`. **revision**: 모듈 revision과 슬롯 revision은 독립이다 — 슬롯 저장은 모듈 revision을, 모듈 제외 · 복원은 슬롯 revision을 바꾸지 않는다. 모듈 revision은 실제 bucket 변경에만 +1(0부터). **보존**: 제외 · 복원은 bucket과 모듈 revision만 바꾼다 — id · `position` · `displayOrder`(제외 모듈도 번호 유지) · `state` · 문구 · `edited` · `layoutAdjust` · 이미지 · 배치값은 그대로, 제외 모듈도 조회 목록에 남는다. bucket은 렌더 상태 · `state`와 분리되고, 만들지 않은 자리(`omittedPositions`)와 다르다. 원본 섹션 · 블록 상태에 영향이 없고 검사 · 렌더를 등록하지 않는다. 제외 모듈의 슬롯 저장은 막지 않는다. 마지막 포함 모듈의 제외도 200이다. **확정**: 결과 판이 있고 포함 모듈이 0개면 confirmReview 409 `ALL_SECTIONS_EXCLUDED`(기존 코드 재사용 — 전 섹션 제외 판정 바로 뒤 · A+ 화면에는 섹션 제외가 없다 ③ P2). **지문**: 모듈 렌더 지문(모듈 `render`의 입력 지문 — 미연결)에는 bucket을 넣지 않는다 — 제외 · 복원만으로 바뀌지 않는다. 최종 포함 구성 지문 = 포함 모듈의 `displayOrder` 차례 `moduleId`와 각 모듈 렌더 지문 — 최종 렌더 · 산출물 최신성에 쓰는 별개 값이다(미연결). 복원한 모듈의 렌더 재사용은 입력 · 고정 판 · 글꼴 등 기존 최신성 조건을 통과할 때만이다 | aplusModulePatch · `AplusModulePatch` · `AplusModule.bucket` · `AplusModule.revision` | FE 12-03(구조 동의 — FE 75d30f9) · 세부 BE 확정 12-03 |
| 슬롯 배치 | 블록 배치와 같은 의미(생략 · null · 안쪽 null) · 좌표 = 모듈 캔버스 970×300 px(왼쪽 위 0,0). 서버는 템플릿 기본 글 영역을 모르므로 기본 영역과 같은 상자를 null로 바꾸지 않는다. **범위 검사**: 요청을 기존 값과 합성한 최종 셀러 상자(부분 `layoutAdjust` — 예 `fontScale`만 — 포함)가 캔버스 밖이면 보정 없이 400 `VALIDATION_ERROR`(`loc: [body, layoutAdjust, box]`). `box`는 좌표 넷을 모두 보낸다(일부만 → 422 — 부분 `layoutAdjust`와 다르다). 셀러 상자가 없으면(해제 · 처음부터 없음) 적용 상자는 작업에 고정된 규격 · 디자인 판의 기본 글 영역이고 서버는 그 값을 모르므로 검사하지 않는다. 상자 범위 검사와 글자 ink 넘침 판정은 별개다 | `AplusLayoutAdjustPatch` · `AplusLayoutBox` | FE 12-01 D6 · 좌표계 FE 12-01 · 범위 400 · 합성 상자 = FE 동의 12-02 |
| 사용자수정 표시 | FE는 슬롯 `edited`로 표시하고 `sourceBlockIds`로 원문 블록을 잇는다. A+ 슬롯 저장은 원본 블록의 `blockStatus` · `trans1` · revision을 바꾸지 않는다. 지금 `edited`는 문구가 실제로 바뀐 저장에서 `true`가 되고 배치만 바뀐 저장에서는 바뀌지 않는다 — `edited`는 실제 문구 수정 이력이라 한 번 `true`가 되면 원래 문구로 되돌리거나 배치를 해제해도 `true`다(③ A12) | `AplusTextSlot.edited` · `sourceBlockIds` | FE 12-02 · 12-03 |
| 판 고정 | 작업 응답 `aplus: { specVersion, specSha256, designVersion, designSha256, rendererVersion } \| null` — A+ 작업의 최초 분석 시작 때 고정 · 이후 불변 · 분석 전 · 원본 규격은 null. 호환 디자인 판이 없으면 다른 판으로 대체하지 않는다. **서버(12-03 · 12-04)**: 최초 분석 시작 때 규격 판 · sha256 · 원본 바이트를 고정한다(0025 `aplus_spec_blob` · `job_aplus_pin`). 디자인 · 렌더러 판은 배포 값(② 「디자인 · 렌더러 고정 값 공급」 — `PIXLATE_APLUS_DESIGN_VERSION` · `PIXLATE_APLUS_DESIGN_SHA256` · `PIXLATE_APLUS_RENDERER_VERSION`)이 셋 다 있고 형식이 맞을 때만 함께 고정하고, 없으면 비워 둔다. 다섯 값이 모두 있을 때만 응답에 싣는다(부분 값 없음 — 그 전까지 null). 옛 판 보관 방식은 ③ V | `Job.aplus` · `AplusPinnedVersions` | FE 12-02(구조 · 분석 시작 고정) · 공급 = ② BE 계획 구현(12-04) |
| 결과 판 값 목록(A9) | 모듈 `state` = `ok` \| `error`(칸 규칙 위반 모듈 — PM 11-27 4-1: 자동으로 빼지 않고 N5 에 보인다) · 셀러 제외는 `state`가 아니라 `bucket` · `omittedPositions[].reason` = `no_material`(채울 블록이 없어 모듈을 만들지 않은 자리 — 지금 정해진 유일한 사유) · 슬롯 `textOrigin` = `compressed` \| `composed`(채택된 압축 결과로 바뀐 칸만 `compressed`, 나머지 — 압축 대상 아님 · kept · 압축 실패 포함 — `composed`, AI-38). 서버는 결과 판 채택 때 이 목록 밖 값을 저장하지 않는다(영구 거절 · 결과 판 없음 → N4 오류). DB CHECK 는 두지 않는다(채택 검증 한 곳 — ④) | `AplusModule.state` · `AplusOmittedPosition.reason` · `AplusTextSlot.textOrigin` | FE 35ca8f8(구현) · AI-38 · PM 11-27 4-1 · 11-30 합의(`no_material`) · `bucket` = FE 12-03 |
| C-1 배치 해제 의미 — **A+ 슬롯 한정 적용** | A+ 슬롯: 생략 = 유지 · `null` / 안쪽 null = 해제 → 항목별 자동 조판값(`autoAdjust`)이 있으면 그 값, 없으면 기본값 · `fontScale` 1.0 명시 = 셀러 값으로 보존(정규화 없음 — 자동 배율보다 우선) · 1.0이 아닌 셀러 배율은 자동 배율을 대신(곱하지 않음) · 1.0과 null은 다른 값 · 기존 데이터 일괄 보정 없음. **원본 블록은 바꾸지 않는다** — 블록 전환 시점은 FE · BE가 함께 정한다(그 전까지 블록은 `fontScale` 1.0 → null · `LayoutAdjust` · blockPatch 「블록 배치」 문구 그대로). 그동안 같은 1.0이 블록 = null · A+ = 1.0으로 저장된다. 공개 `autoAdjust`(자동 조판 결과)와 `layoutAdjust`(셀러 값)를 구분한다 | aplusTextSlotPatch 「배치」 · `AplusLayoutAdjustPatch` · `AplusAutoAdjust` | 의미 FE · AI · BE 동의 12-01 · A+ 한정 적용 · `autoAdjust` 구분 FE 동의 12-04 · 구현(미병합) |
| A+ 최종 렌더 · 내보내기 | **최종 렌더**: 결과 판이 있는 작업의 확정(CFM-04) 뒤 N6 최종 렌더는 원본 섹션 대신 **포함 모듈 단위** — 모듈마다 FE A+ 내부 렌더 · 촬영 → 산출물(`Deliverable`) 모듈당 1건(970×300 PNG · 모듈 순서 · `usageType` 기본값 · `sourceImageId` null). 제외 모듈은 그리지 않는다. 모듈이 하나라도 실패하면 최종 렌더 실패 · 산출물 없음(일부 모듈 결과도 채택 · 공개하지 않음) — 원본과 같은 N6 화면 · [다시 시도](FIN-01) · N5 복귀. 다시 시도는 포함 모듈 전체를 다시 그린다(성공 모듈 재사용 없음 — 사용자 결정 12-04). task `errorCode`(자유 텍스트)는 이미 있는 분류를 그대로 쓴다(사용자 결정 12-04 — 새 코드 없음): 렌더 판 고정(디자인 · 렌더러) 없음 · 입력 변경 `INPUT_CHANGED`(A+ 측정과 같음 — 작업 판 고정 행 자체가 없거나 고정 규격을 쓸 수 없으면 그 전에 확정이 reason 없는 409 `INVALID_STATE`, A7) · FE 판 불일치 `APLUS_RENDER_VERSION_MISMATCH` · FE 모듈 실패 `APLUS_RENDER_<FE reason>`(측정과 같은 내부 이름) · 렌더할 수 없음 · 촬영 크기 불일치 · 분류되지 않은 예외 `RENDER_UNEXPECTED`(원본 최종 렌더와 같음) · 여러 모듈이 실패하면 첫 실패 모듈의 코드. 원본 섹션의 이미지 경계 판정은 A+ 모듈 렌더에 걸지 않는다(A+ 경계 규칙 없음). **content.csv**: 헤더 8열 `displayOrder,moduleId,template,textSlotId,fieldPath,text,bakedFile,imageFiles`. 줄 = 포함 모듈의 텍스트 슬롯 하나(모듈 `displayOrder` · 슬롯 `order` 순서) · 텍스트 슬롯이 0개인 포함 모듈은 대표 줄 1개(`textSlotId` · `fieldPath` · `text` 빈칸 — 가짜 id 없음) · 값이 빈 슬롯은 그 슬롯의 보통 줄(`textSlotId` 있음 · `text` 빈칸) · 제외 모듈 줄 없음. `bakedFile` = 그 모듈의 `baked/` 경로(같은 모듈 줄은 같은 값) · `imageFiles` = 그 모듈의 `images/` 경로를 이미지 칸 id 순서로 `;` 로 이음(없으면 빈칸). 경로 = ZIP 맨 위 기준 상대 경로 · `/`(images.zip · export.zip 같은 경로). 파일명 = `baked/module_{NN}.png` · `images/module_{NN}_{칸}_{crop\|cutout}.{확장자}` — NN = 모듈 `displayOrder` 두 자리(제외 모듈도 번호를 유지하므로 빈 번호가 생길 수 있다) · 칸 = `fieldPath` 에서 연속된 영문 · 숫자 아닌 글자를 `-` 하나로(`items[0].image` → `items-0-image`). 수식 주입 방어 · 인코딩 · 파일 이름 `content.csv` 는 원본과 같다. **images 구성요소**: `baked/` = 포함 모듈당 970×300 PNG 한 장(이어 붙인 긴 한 장 없음) · `images/` = 렌더에 실제로 쓴 칸 파일(누끼 완료면 누끼, 아니면 크롭)을 크기 · 비율 변환 없이. 현재 최종 렌더가 성공하지 않았거나 파일이 하나라도 없으면 아무것도 만들지 않고 409 `INVALID_STATE`(사유 없음 — 불완전한 묶음 없음). csv 만 고르면 원본처럼 상태 제한 없이 만든다 | exportCreate 「A+ 작업」 | PM 12-02(A6 폴더 구성) · **PM 12-04**(baked 단위 · images 무변환 · 두 열 추가 · 텍스트 없는 포함 모듈 줄) · **합의(FE 12-04)**(헤더 · 대표 줄 · 경로 · `;` · 파일명) · 구현 완료·서버 배포 대기 |

#### ② 합의된 원칙 — 명세 스키마에는 아직 없다

이름이 적힌 것은 합의 문서에 그 이름으로 나온 것뿐이다(FE 11-26 회신의 `resultId` · `moduleId` · `textSlotId` · `imageSlotId` · `position` · `fieldPath` · `sourceBlockIds` · `trans1` · `inputKey` · `inputFingerprint` · `specVersion` · `specSha256` · `modules` · `texts` · `images`). 그 밖의 필드 이름 · 형식은 ③.

- **구조**
  - 모듈 ⊃ 슬롯 — 슬롯은 모듈 안의 이미지 한 장 또는 텍스트 한 필드(PRD 용어집). A+ 결과는 모듈 배열(`modules`), 모듈마다 텍스트 슬롯(`texts`) · 이미지 슬롯(`images`) 배열이다. 기존 섹션 · 블록 응답은 바꾸지 않고 A+ 전용으로 더한다(FE A4).
  - 1~7 모듈 구성 자리(`position`)와 텍스트 슬롯 경로(`fieldPath` — 예 `headline` · `items[2].title`)는 표시 · 매핑용이며 식별자가 아니다(FE 11-26 v3). 템플릿 식별자(`1A`~`7B`)는 AI 규격 그대로 쓴다(FE A4).
  - `resultId`(결과 판) · `moduleId` · `textSlotId` · `imageSlotId`는 서버가 발급한다(FE v3). 반복 항목의 순서가 바뀌어도 잘못된 슬롯을 고치지 않도록 이 id로 지목한다(FE A5).
  - 재구성(새 AI 실행 결과 채택) 뒤 이전 식별자로 온 수정 요청은 거절한다(FE v3) — 상태 코드 · 사유는 ③ A4.
  - 좌우 반전이 바뀌어도 같은 슬롯의 식별자와 원문 대응은 유지한다(FE v3 요구 · BE 초안과 같음).
  - 텍스트 슬롯 표시 순서 기본안: `label` → `headline` → `subheadline` → `body` → 반복 항목의 `title` · `body`. 실제 템플릿 구조에 따라 템플릿별로 정할 수 있게 둔다(FE v3) — 템플릿별 예외 목록은 미합의.
  - 채울 블록이 없는 모듈은 만들지 않는다 — 모듈 수는 가변이다(PRD F-CH-10).
- **편집 · 저장**
  - 편집 · 저장 · 재검사 · 배치 조정의 단위 = 텍스트 슬롯(FE v3 · A5 · PRD F-CFM-01 · 02 · 15). 모듈의 여러 텍스트 필드를 한 입력으로 합치지 않는다(FE A5).
  - 한 텍스트 슬롯에 원문 블록이 여럿 들어갈 수 있고 `sourceBlockIds`(원문 블록 id)로 잇는다(FE A4 · v3).
  - 슬롯마다 revision을 두고 충돌을 처리한다(FE v3) — 요청 · 응답 모양은 ③ A2.
  - 텍스트 슬롯 수정은 원문 블록의 1차 번역(`trans1`)을 바꾸지 않는다. 수정한 슬롯에 든 원문 블록은 모두 사용자수정으로 표시한다(FE v3 · A5 · PRD F-CFM-02a) — 표시 위치 · 의미 · 필요한 정보는 ③ A12(합의 — FE 12-02 · 12-03), 원본 블록의 번역 처리 상태는 바꾸지 않는다.
  - 슬롯 문구를 비운 채 저장하는 것은 허용하고, 그 상태의 확정은 막는다(PM 11-27 A-1) — 거절 응답은 ③ A7.
  - 필수 슬롯이 빠진 모듈은 자동으로 빼지 않고 N5에 보인다 — 셀러가 채우거나 그 모듈을 제외한다(PM 11-27 4-1) — 제외 API는 ① 「모듈 제외」. 포함 모듈의 필수 글 칸에 슬롯 행 자체가 없으면(채울 칸 없음) 확정은 reason 없는 409 `INVALID_STATE` — 셀러는 그 모듈을 제외한다(새 응답 필드 없음 · 확정 거절 조건 추가 · 사용자 12-07 · FE 요청 · 구현 완료 · 서버 배포 대기 · confirmReview).
  - 결과 모듈이 0개면 N5로 보내지 않고 안내 · [다시 시도] · [중단]이 있는 오류 화면을 보인다 — 완료할 수 없다(PM 11-27 4-2).
- **검사 · 렌더**
  - 검사 `inputKey`와 렌더 `inputFingerprint`는 다른 값이다. 이미지 URL은 렌더 지문에 넣지 않는다(FE v3).
  - N5 브라우저와 서버 Chromium이 같은 A+ 렌더러를 쓰고, 넘침 · 겹침 · 이미지 경계 판정의 정본은 서버다(FE A2 · v3).
  - A+의 「이미지 경계」 = 모듈 캔버스(970×300), 확정 차단은 원본 규격과 같은 정책(PM 11-27 A-2) — 판정 필드 이름은 ③ A8.
- **이미지 슬롯**: 서버가 일반 크롭 또는 누끼 이미지를 만들어 URL로 주고, FE는 템플릿 사진 칸에 `contain` · `cover`로 맞춘다. 누끼가 실패하면 일반 크롭을 쓰며 차단 오류가 아니다(FE A3 · PRD F-CH-11).
  - **일반 크롭 원천 [AI-39 2026-12-02]**: 글자를 지운 섹션 이미지에서 자르고, 그 이미지가 없을 때만 원본 섹션에서 자르며 대체했다는 사실을 보존한다. 누끼를 하지 않거나 실패한 칸(누끼 런타임 부재 포함 — AI-32)도 이 기준의 크롭이다. 크롭을 만들 수 없는 입력(섹션 크기 불일치 · 자리가 섹션 밖)은 크롭 대체가 아니라 별도 실패(`input_invalid` — AI-32)이고, 저장소 · 실행 오류는 기존 재시도 가능 실패 분류를 쓴다(둘을 한 분류로 묶지 않는다).
  - **식별 · 생성 [A 결정 12-03]**: `imageSlotId` = 결과 판 채택 때 텍스트 슬롯과 같은 트랜잭션에서 만드는 이미지 칸 행 id(`aplus_image_slot`). 크롭 · 누끼 파일은 채택 트랜잭션 전에 준비해 두고 채택은 행만 넣는다. 구성 자리(`position`)는 AI 누끼 결과를 칸에 맞출 때만 쓰고 식별자로 쓰지 않는다. 재구성 없음(③ P1).
  - **fit [A 결정 12-03]**: 렌더 fit = 유효한 7칸 구성 결과의 fit(`contain` | `cover`) 그대로 — 서버 기본값을 넣지 않고, 값이 없거나 두 값 밖이면 채택하지 않는다. 다운로드 이미지 변환은 별개(③ P6 — PM 질문 중).
  - **파일 정리**: A+ 이미지 파일은 작업 접두사 `aplus/job-{jobId}/` 아래에만 둔다(밖이면 채택 거절). 취소(사용자 · 24시간 자동) · 보관함 카드 삭제(LIB-02)의 파일 참조 수집에 이미지 칸 키가 들어가고 참조 행 삭제(`aplus_result` CASCADE)보다 먼저 모은다. 정리 실패는 기존 복구 재정리(접두사 단위 · LIB-02 는 접두사 밖 키 기록까지)가 다시 지우고, 다른 작업이 참조하는 키는 LIB-02 공유 보호 조회에 들어간다. 채택이 실패하거나 삭제와 겹쳐 파일만 남아도 같은 접두사라 취소 · 삭제 정리가 회수한다.
  - 공개 응답 `images[]` = ③ A11 합의(FE 12-05) — 칸마다 실제로 쓰는 파일 하나의 서명 URL · 실제 픽셀 크기 · `aiFit` · `cutout`. 누끼 파일 크기는 저장(채택 전 준비)할 때 다시 대조하고, 다르면 그 칸은 누끼 실패 · 크롭이다(칸별 대체). 크롭 대체 표시(`flags`)는 공개하지 않는다.
- **규격 버전**: `spec.json` 원본 바이트를 FE 번들에 넣고(정렬 · 공백 변경 없음) 작업의 `specVersion` · `specSha256`과 대조한다. 맞지 않으면 다른 버전으로 대체하지 않고 안내한다. 진행 중 작업의 규격 버전은 바꾸지 않는다(FE A1 · v3). 지금 `spec.json`은 「개발용 v1」이다 — 운영 판은 ③ I5.
- **섹션 라벨**: A+ 섹션 내용 주 라벨은 기존 `Section.category`에 싣는다(열 추가 없음 — AI 11-26이 BE 안 수용). 상품 카테고리(`categoryId` · `internalCategory`)와 다른 값이다. FE는 화면에 표시할 계획이 없고 내부 템플릿 선택 데이터로만 쓴다(FE A6). 설명 문안 · `null` 구분은 ③ O8.
- **AI 단계 확정(#158 협의 — AI · BE, ②는 PM 2026-11-24 결정)**: ① 규격 = `spec.json` 단독 · DB 미적재 ② 압축 실패(한도 미달) 때 1차 번역 사용 ③ 제외 섹션은 문구 · 사진 · 라벨 어디에도 쓰지 않는다 ④ 1A 영문 브랜드명이 없으면 `label`을 비우고 만들어 내지 않는다 ⑤ `errors` · `flags` · 모델 · 구조 실패 구분 유지 ⑥ 2차 번역(`trans_2`)은 블록과 일대일이 아니다
  ⑦ 7칸 구성 입력(문구 재료)에서 **번역 실패 · 공백 · 제품 라벨 · 로고 블록은 서버가 넣지 않는다**(AI-19 — AI 확인 2026-12-01) — 기준은 ⑨ 렌더 대상과 같다(라벨 · 로고 · 판정 전 · 빈 원문 · 번역 없음 · 공백 번역 제외, 포함 섹션만)
  ⑧ 압축 대상 기준 `over_ratio` = 1.5 확정(AI-37 — AI 확인 2026-12-01 · 잠정값 아님 — FE 통합 검증만 남음).
- **압축 · 압축 뒤 규칙 검사의 공급 · 저장 · 인계 방향(AI 11-27 — 이견 없음)**: 서버가 번역 · 번역문 검사와 같은 고정 사전 묶음에서 작업의 적용 규제 분류로 고른 규제 행을 공급한다(재검사는 바뀐 칸의 출처 원문 · 규제 행 · 적용 용어도).
  공급 실패는 서버가 기록하고 그 단계를 부르지 않는다 — 빈 목록 공급(0건)과 섞지 않는다. 단계 상태와 칸 상태를 나눠 저장하고, 운영 id 연결은 서버 저장 쪽에서만 한다(AI 입력 내용은 바꾸지 않는다).
  재검사에는 출처 원문이 모두 있어야 하고 압축 결과를 그대로 넘긴다. 출처 블록이 1개가 아닌 바뀐 칸은 입력 오류로 거절하며 부분 검사는 하지 않는다. `Stage` 이름 · 실패 대응은 이 합의에 들지 않는다(③ I1).
- **A+ BE 실행 배치 [A 결정 2026-12-02]**(정본 `docs/ai/aplus.md` 실행 순서 · ③ I1 · P5 · be-handoff E7 과 실행 코드를 대조해 정함 — **큐 보내기 연결(12-03 ①) · 채널 활성화 전**):
  - 등록 위치: 새 실행 종류를 만들지 않고 **하류 실행(N4) 안의 job 단위 단계**로 둔다. 단계 이름은 AI-32 `Stage`(`aplus_label` · `aplus_plan` · `aplus_compress` · `aplus_recheck` · `aplus_cutout`) 그대로다. 내부 `task_type` 은 `aplus` 하나이고, 공개 `TaskType` 이 아니므로 작업 상태(`/tasks` · 집계)와 JOB-08 분류에 넣지 않는다. A+ 작업에서만 원본 경로 N4 마지막 단계가 끝난 뒤 진행 판정이 `aplus_label` 을 만든다 — **연결(12-03 ① · `app/flows/aplus_flow.py`)**: A+ 작업 = `specType` site + 채널 `code` `amazon_us_aplus`. 원본 경로가 N5 로 넘어갈 자리에서 A+ 작업은 A+ 단계를 차례로 만들고, 결과 판에 모듈이 1개 이상이면 N5, 섹션 없음 · 결과 판 없음 · 모듈 0 이면 N4 오류(PM 4-2), 단계 실패도 N4 오류다. 운영 노출은 채널 활성화(0021 은 비활성 시드) 뒤 — A9 값은 ① 「결과 판 값 목록」으로 확정(12-04).
  - 순서(정본): `aplus_label` → `aplus_plan` → `aplus_compress` → `aplus_recheck`. `aplus_cutout` 은 `aplus_plan` 뒤이고 압축과 순서가 무관하다. 마지막에 결과 판을 채택한다(작업당 하나). 구현은 누끼를 재검사 뒤에 두고, 누끼 태스크가 이미지 칸 파일을 준비한 뒤 같은 인계 채택에서 누끼 보고 · 결과 판(텍스트 · 이미지 칸)을 채택한다. 라벨 단계 결과는 `Section.category` 에 싣는다(② 「섹션 라벨」). 재검사 용어는 바뀐 칸의 출처 블록을 번역한 시도의 고정 공급을 지금 다시 맞춰 쓰고(I3), 맞출 수 없으면 「받지 못함」(`terms=None` — AI 가 강제 용어 미검사로 남김)이다.
  - 대체 경로는 「실패 뒤 재시도」가 아니라 그 단계의 결과로 처리한다: 누끼 실패 · 런타임 부재 → 크롭으로 진행, 압축 호출 실패 → 1차 번역 사용, 공급 실패 → 단계를 부르지 않고 기록.
  - 큐: 라벨 · 7칸 구성 · 압축 · 재검사는 `cpu`(태스크 `run_aplus_stage`). **누끼(`aplus_cutout`)는 전용 큐 `cutout`**(태스크 `run_aplus_cutout` · 누끼 워커 동시 1 — 사용자 결정 12-07 「누끼 워커 상시 가동」 · Linux 실측 최대 메모리 약 14GiB(⑪ C4) 때문에 cpu 워커와 나눈다). 단계 이름 · 시도 · 실행 권한 · 입력 대조 · 인계 · 채택 · 결과 판 · 이미지 칸 저장 · 크롭 대체 · 실패 기록과 공개 API · 응답은 바뀌지 않는다(같은 `execute_aplus` — 누끼 태스크는 누끼 시도만 받는다). **전환은 생산 쪽 스위치** `PIXLATE_APLUS_CUTOUT_QUEUE=1`(API · 워커 · 복구 프로세스 — 시도를 큐에 보내는 쪽)로 하며, 없거나 다른 값이면 누끼도 `cpu` 의 `run_aplus_stage` 가 실행한다(되돌림 경로). 누끼 워커 이미지는 `Dockerfile.cutout`(기본 의존성 + `pipeline/requirements-cutout.txt` + `constraints-cutout.txt` · 가중치 미포함)이고, 가중치는 `REMBG_HOME` 아래 읽기 전용 마운트로 붙이며 기동 전 점검(`app/cutout_preflight.py` — 경로 · 크기 · SHA-256 · 읽기 전용 · 설치 판)을 통과해야 워커를 띄운다(내려받기 없음). 실행 위치 · 자원(③ I4)과 dev 배포는 별도 승인이다.
    - **크롭 대체가 일어나는 경우는 누끼 태스크가 실행된 뒤뿐이다**: 사진 누끼 실패(시험 K2) · 실행 중 런타임 · 모델 없음(K3 — `cutout_unavailable` 기록). **기동 전 점검이 실패하면 워커가 뜨지 않을 뿐 크롭으로 대체되지 않는다** — 스위치가 켜져 있으면 누끼 시도는 `cutout` 큐에서 pending 으로 기다리고, 복구는 같은 시도를 `cutout` 으로 재전달만 한다(처리 시간 상한 0 이면 실패로 닫히지 않음 · 작업은 N4 처리 중에 머문다 — K9). 그래서 켜기 전에 누끼 워커 기동 · 점검 통과를 먼저 확인한다.
    - **생산 쪽 값 일치**: 누끼 시도를 큐에 보내는 프로세스(API · cpu · adopt · 누끼 워커 · 복구)가 같은 값을 써야 한다. 섞이면 같은 시도가 두 큐로 갈 수 있다 — 실행 권한이 한 번만 실행하게 막지만(K4 — cutout 두 번 + cpu 한 번 전달 → 실행 · 인계 · 결과 판 1) 누끼가 cpu 워커에서 돌 수 있다(메모리 — ⑪ C4). 값은 env 파일 한 곳에 두고, 바꾼 뒤 그 파일을 쓰는 컨테이너를 모두 다시 만든다. 컨테이너별 실효 값 대조는 누끼 배포 묶음의 사후 확인 항목이다(지금 블록에는 없음).
    - **되돌림 · 남은 메시지**: 스위치를 비우고 같은 컨테이너들을 다시 만들면, pending 누끼 시도는 복구가 같은 id 로 `cpu`(`run_aplus_stage`)에 다시 보내 실행된다. `cutout` 큐에 남은 메시지는 **누끼 워커가 소비할 때** 실행 권한이 막아 아무것도 하지 않고 끝난다(K10 — `ran: false` · 인계 · 결과 판 1). 누끼 워커를 먼저 내리면 그 메시지는 큐에 그대로 남고 유휴 관문(`deploy/bin/state_check.py` — `cutout` 포함)이 작업 남음으로 본다 → 되돌림 순서는 스위치 끔 · 재생성 → 복구 재전달 · 실행 확인 → 누끼 워커가 남은 메시지를 비움(`cutout` 0) → 누끼 워커 정지.
    - **실행 중 워커 장애**: 공통 경로를 따른다 — 메시지는 `task_acks_late` · `task_reject_on_worker_lost` 로 큐에 돌아와 다시 전달되고, 이미 잡힌 실행 권한은 만료 뒤 복구가 처리한다(인계가 있으면 채택 복구, 없으면 `LEASE_EXPIRED` — A+ 단계는 자동 · 복구 재계산 대상이 아니다). 누끼 전용 장애 시험(워커 강제 종료)은 하지 않았다.
  - 채택 경로: EC2 신뢰 워커 경로(제출 → 바이트 고정 → 같은 태스크 안에서 채택)만 쓴다. 원격 채택(`run_adopt` — 인페인트 전용 검증 전제)은 쓰지 않는다.
  - 재시도: `aplus_*` 는 자동 재시도 허용에서 빠진다 — **자동 · 복구 재계산 금지**(번역 선례 · E7). 재시도 한도는 0 으로 두지 않고 기본값을 유지한다. 수동 재시도는 구조상 가능하나 공개 경로(JOB-06 · JOB-08 · P5 [다시 시도])는 `TaskType` · O4 · A9 · P5 계약 뒤 연결한다(지금 없음).
  - DB(0021): 단계 값 · 단계 ↔ `task_type` 대응(`aplus` · job 단위) · 하류 실행 허용 단계 트리거를 0015 방식으로 바꾼다. 0021 은 FE 모듈 제외 회신 뒤 `revision` 열과 함께 한 번에 고정한다.
  - 활성화 전 확인: 하류 처리 시간 상한은 실행의 모든 시도를 닫으므로 A+ 시간이 들어간다(코드 확인 12-03) · JOB-08 은 A+ 시도를 분류에서 뺀다(`unknown_stage` 로 새지 않음 — 그래서 A+ 단계 실패의 [다시 시도]는 다시 돌릴 것이 없다 — 사용자 재시도는 결정 대기) · 공개 값(A9)은 ① 「결과 판 값 목록」으로 확정 — 결과 판 채택은 그 목록 밖 값을 영구 거절한다(채택 거절 → N4 오류) · `APLUS_*` 오류 노출은 정본 확정 뒤.
- **A+ 모듈 측정 `aplus_render` [A 결정 12-03 — 일부 결정 대기]**: 같은 FE 렌더 번들을 서버 Chromium 에서 실행한 모듈 측정(서버가 디자인 계산을 복제하지 않는다).
  - 등록: 하류 실행 안 단계 · 내부 `task_type` `aplus` · `unit_type` `aplus_module`(unit_id = 모듈 id). 공개 `TaskType` 이 아니므로 `/tasks` · 집계 · JOB-08 분류에 넣지 않고, 슬롯 저장 응답 `rerenderTaskId` 는 null 그대로다. 모듈당 현재 시도 하나.
  - 고정 입력 지문: 판(규격 · 디자인 판과 sha256 · 렌더러 판) · 렌더 환경(bundleId · Chromium 판 · 캔버스 970×300 · 배율 1) · 모듈(template · layout · mode · mirror) · 모듈 안 **모든** 텍스트 슬롯(id · fieldPath · revision · 문구 sha256 · 저장 배치값) · **모든** 이미지 칸(id · fieldPath · 쓰는 파일 sha256 · 크기 · fit · 누끼 상태). 넣지 않음: `bucket` · URL · `displayOrder`.
  - flow / vcenter 묶음: 한 칸의 상자가 같은 모듈 다른 칸에 따라 움직이므로 모듈 전체를 한 번에 잰다 — 칸 하나만 바뀌어도 모듈 전체를 새 시도로 재고, 서로 다른 시도의 칸 판정을 섞지 않는다.
  - 생성: 텍스트 슬롯 저장(문구 · 배치가 실제로 바뀐 저장)마다 그 모듈의 새 시도(입력 변경 재측정 — 같은 입력의 실패 재시도가 아니며 재시도 한도를 쓰지 않는다, 진행 중 시도는 취소 · 대체). 제외 모듈도 같다(bucket 은 지문 밖). 모듈 제외 · 복원은 시도를 만들지 않는다(① 「모듈 제외」 그대로 — 복원 뒤 재사용은 아래 현재 측정 조건).
  - 채택 재대조(작업 잠금 아래): 작업이 취소 · 보관함 삭제 상태가 아님 → 현재 시도 · 권한(기존) → 모듈이 그 작업의 현재 결과 판에 있음 → DB 현재값으로 다시 만든 지문 = 시도 지문 · 렌더 환경 현재값 일치. 어긋나면 측정을 저장하지 않는다. 측정 결과는 판정 함수(`app/flows/aplus_measure.py`)로 칸별 판정해 `aplus_module_measure` 에 둔다(내부 · 공개 아님). 측정 실패 · 값 누락은 정상 · 넘침 없음으로 채우지 않는다(AI-17).
  - **판 불일치 = 「측정 결과 채택 불가」[A 12-03 B2]**: 측정 응답의 디자인 · 렌더러 판(규격 · 번들 · 캔버스 · 배율 포함)이 요청에 고정한 값과 다르면 그 측정은 현재 결과로 채택 · 재사용하지 않고, 정상 · 넘침 없음 · 확정 근거로 쓰지 않는다(행은 남되 `adoptable` 아님). 이 사유로 A+ 결과 판을 지우지 않고, 새 측정 성공을 결과 판 저장의 선행 조건으로 두지 않는다. 생성 단계의 입력 · 규격 해시 검증은 그대로다.
  - **FE 응답 변환 [A 12-03 — FE 서버 검증 후보 8ba8ca70]**: 칸 판정은 `texts[]` 의 `status` · `ink` · `appliedBox` · `judgeBox` · `inkOverflow` 로만 한다. `overflow`(DOM 글 상자 기준 호환값) · `domDelta` · `lineCount` 는 진단값이라 판정에 쓰지 않는다. `status` `empty`(선택 칸 빈 문구 — 그리지 않음)는 정상 생략이고 `ink` · `appliedBox` · `judgeBox` 가 null 이어도 상자 누락이 아니며 가짜 상자를 만들지 않는다. 글자가 있는 칸의 `empty` · 측정 누락 · 측정 실패는 정상 생략이 아니다. `judgeBox` null(쌓는 글 칸 1A · 3A)이면 `inkOverflow` 는 판정 불가(null — false 로 채우지 않음)이고, ink 의 캔버스 경계 검사는 따로 한다. 서버가 보존한 시스템 자동 조정값이 있는 칸은 렌더 입력에 실리지 않으므로 그 칸 측정을 채택하지 않는다(정상 적용 아님).
  - **셀러 배율 적용 확인 [FE 1f14e6e 응답 필드 · 측정 비교 계약 FE 12-04 동의 확정 — 현재 검증 판 한정]**: FE `texts[]` 의 `baseFontSizePx`(레이아웃이 고른 배율 적용 전 기본 크기) · `appliedFontSizePx`(DOM computed fontSize) — 빈 칸은 둘 다 null. 셀러 `fontScale` 이 있는 칸만 확인한다: 기대값 = `base × fontScale` 을 **유효 숫자 6자리**(`'%.6g'`)로 맞춘 값, 통과 = `|applied − 기대값| ≤ 기대값 × 1e-7 + 1e-6 px`(원본 렌더 글자 크기 대조와 같은 허용 차). 반올림은 비교용 기대값에만 하고 입력 배율 · 저장값 · 응답 값은 바꾸지 않는다. 이 6자리 비교는 FE 12-04 동의로 확정된 측정 비교 계약이며, 현재 검증된 판(서버 Chromium 159.0.8154.6 · 렌더러 판 `aplus-renderer@fe-2026-11-30.1` · FE 번들 1f14e6e `fe-1f14e6eb…` — 실측 155칸, computed style 문자열 = `'%.6g'`)에만 적용한다 — 렌더러 · Chromium 판이 바뀌면 재측정해야 하고, 그 밖의 판에서 성립한다는 보장이 아니다. 측정 번들은 `bundleId` 로 구분하고 `rendererVersion` 은 그대로 둔다(새 버전 값 · enum 없음). 다르면 입력 불일치(`seller_scale` — 행은 남되 채택 불가), 두 필드가 없거나 null 이면(옛 FE 응답) 그 칸 측정 실패 `layout_adjust_unverified`(모듈 측정 채택 불가 — 결과 판 전체 거절 · N5 차단으로 넓히지 않는다). 판 구분은 기존대로 `bundleId`(고정 입력 지문). 배율 미지원 칸은 FE 가 실제 미지원 조정 요청 때만 모듈 실패로 돌려준다.
  - 현재 측정: 모듈의 현재 시도가 done 이고, 그 측정이 채택 가능(수집 완료 · 입력 불일치 없음 · 판 식별 일치)이며, 읽을 때 다시 만든 지문 · 렌더 환경이 같을 때만. 측정 시각 순서로 고르지 않는다.
  - 확정: 진행 중 측정은 확정의 「진행 중 재시도」 검사에 넣지 않는다(③ P9 — 새 서버 409 없음) · 확정 때 진행 중 시도 취소는 기존 그대로.
  - **결정 대기**: 워커 실패 · 만료 복구 · 사용자 재시도 정책(정해질 때까지 자동 재시도 · 복구 재계산 · 공개 수동 재시도 없음 — 실패는 실패로 남는다). 모듈 `render` · `images[]` 공개 응답은 ③ A11 합의(FE 12-05)대로 조회 때 계산한다(`aplus_render.public_render` · `public_images`) — 크롭 대체 표시는 공개하지 않는다.
  - 첫 측정 · N5 진입 [A 12-03 B2]: 결과 판 채택 트랜잭션에서 모듈마다 측정 시도를 만든다. 측정은 결과 판 저장 · N5 진입의 선행 조건이 아니다 — N5 는 측정을 기다리지 않고, 측정이 없어도 확정은 ③ P9 대로 허용된다(측정 판정의 경고 · 확정 차단 연결은 하지 않았다 · 원본 경로의 N5 진입 조건은 바꾸지 않는다).
  - 전제: 작업 판 고정(0025 `job_aplus_pin`)의 디자인 · 렌더러 판이 비어 있으면 측정 시도를 만들지 않는다 — 그 작업은 측정 없이 N5 로 가고 확정은 ③ P9 대로 허용된다. 값 공급 경로는 아래.
  - **측정 호출 [연결 12-04]**: 측정 시도는 큐 `cpu` 태스크 `app.tasks.run_aplus_render` 로 보낸다(결과 판 채택 · 슬롯 저장 뒤). 원본 미리보기 · N6 렌더와 같은 서버 Chromium 세션(`app/html_render.py` — 글꼴 고정본 · 요청 허용 목록 · 토큰은 `/internal/*` 에만 · 리다이렉트를 따르지 않음)으로 FE `/internal/aplus-render` 를 열고 `window.__pixlateAplusRender.render` 를 부른다. 시도를 잡기 전에 그 경로의 준비를 보고, 준비 전이면 잡지 않고 미룬다(pending 그대로 · 복구 sweep 이 다시 보냄 — 원본 렌더와 같은 규칙). 같은 단계의 N4 자동 조판 시도(`aplus_module_typeset`)만 예외다 — 준비 확인(기존 제한 시간)이 실패하면 미루지 않고 임대 · 고정 입력 재대조 · 채택을 거쳐 그 모듈의 호출 실패로 끝낸다(system 저장 없음 · 기본 배치 · 자동 재시도 없음 · 사유는 내부 기록 · 적용 후 측정 시도와 N5 진행은 조판 실패 후속과 같다 — 사용자 결정 12-04). 워커는 고정 입력 지문을 다시 대조하고, 이미지 파일은 저장소에서 읽어 sha256 을 대조한 뒤 서버가 `render.local` 로 준다. 그림(PNG)은 찍지 않고 응답을 그대로 인계 · 채택(같은 태스크 — EC2 신뢰 워커 경로)해 `aplus_module_measure` 에 둔다. FE 모듈 실패는 `APLUS_RENDER_<FE reason>`(내부 이름 · API enum 아님), 렌더할 수 없음(브라우저 · FE · 시간 초과)은 `APLUS_RENDER_UNEXPECTED` 실패다 — 자동 · 복구 재시도 없음(위 결정 대기).
  - **디자인 · 렌더러 고정 값 공급 — BE 계획(12-03) · 구현 12-04**: 값의 출처 = 서버 렌더에 고정한 FE 빌드(`PIXLATE_FE_RENDER_REVISION` 의 SHA)의 소스 상수 — 디자인 판 `lib/aplus/design-source.ts` `APLUS_DESIGN_VERSION` · 그 파일의 sha256(`design-files.generated.ts` — 바이트 그대로) · 렌더러 판 `APLUS_RENDERER_VERSION`. 주입 = 배포 단계가 그 FE SHA 에서 세 값을 읽어 BE 런타임 환경 변수 `PIXLATE_APLUS_DESIGN_VERSION` · `PIXLATE_APLUS_DESIGN_SHA256` · `PIXLATE_APLUS_RENDERER_VERSION` 로 `PIXLATE_FE_RENDER_REVISION` 과 같은 배포 묶음에 넣는다(비밀 아님). 작업 판 고정(최초 분석 시작)은 이 세 값이 모두 있고 형식이 맞을 때만 디자인 · 렌더러 열을 채운다(하나라도 없으면 셋 다 null — 위 전제). 측정 워커는 렌더 전에 FE 준비 정보(`data-aplus-design-version` · `-design-sha256` · `-renderer-version` · `-bundle-id`)와 `/internal/aplus-design/{designVersion}.json` 바이트 sha256 이 고정 값과 같은지 보고, 다르면 렌더하지 않는다(시도 실패 `APLUS_RENDER_VERSION_MISMATCH` — FE reason `version-mismatch` 와 같은 내부 이름). 응답 판이 다르면 「측정 결과 채택 불가」로 남긴다. 배포 중 FE 판이 바뀌어 고정 값과 달라진 작업도 같다(결과 판은 그대로). **구현(12-04)**: `app/flows/aplus_pin.supplied_render_pin`(형식 = sha256 소문자 16진수 64자 · 판 문자열은 비어 있지 않고 공백 없음 — 판 이름 규칙은 FE 가 정하므로 그 밖은 보지 않는다) · `deploy/pixlate.env.example`(주석 — 값 없음 = 꺼짐). 배포 스크립트가 FE 소스에서 세 값을 읽는 단계는 아직 없다(배포 때 손으로 넣거나 이후 배포 묶음에 더한다).

#### ③ 미정 목록

상태: `미합의`(결정 · 자료 대기) · `BE 제안 — FE 확인 요청`(BE 안을 냈고 FE 확인 전). 둘 다 확정이 아니며 코드에서 정하지 않는다.

| # | 항목 | 상태 | 상대 |
|---|---|---|---|
| A1 | ~~A+ 결과 조회 응답의 필드 · 형식~~ → **합의(FE 12-01 D1 ~ D4) · ①로 옮김**. 남은 것은 A11(A9 는 12-04 해소) | 해소(12-01) | — |
| A2 | ~~저장 요청 · 응답의 경로 · 필드~~ → **합의(FE 12-01 D5) · ①로 옮김**. 남은 것은 A4 · A10 | 해소(12-01) | — |
| A3 | ~~캔버스 범위 400~~ → **합의(FE 12-02)**: 보정 없이 400 · 부분 `layoutAdjust`는 합성한 최종 상자로 검사 · ①로 옮김. 최종 셀러 상자 검증은 구현. 남은 것: 해제 뒤 템플릿 기본 상자 검증 — **미구현**(고정 판의 기본값을 해석하는 경로가 서버에 없음 — 추정하지 않는다). 해결 경로 = 같은 FE 번들을 서버 Chromium 에서 실행한 모듈 측정의 시스템 상자 판정(② 「A+ 모듈 측정」 — 측정 호출 · 공개 · 차단 연결 전). 판 적재 때의 정적 검사만으로 해소로 보지 않는다 | 400 · 422 해소(12-02) · 기본 상자 검증 미구현 | BE · FE |
| A4 | 이전 결과 판 식별자로 온 수정의 거절 — 409 `INVALID_STATE` + 새 사유(가칭) · FE는 A+ 결과를 다시 조회 / 없는 · 남의 슬롯 404 `NOT_FOUND` + 새 사유(가칭 — 리소스 종류) | BE 제안 — FE 확인 요청 | FE |
| A5 | ~~결과 판이 없는 작업의 조회 응답~~ → **합의(FE 12-01 D4): 200 + `resultId: null` · `modules: []` · `omittedPositions: []`** · ①로 옮김 | 해소(12-01) | — |
| A6 | ~~셀러의 모듈 제외 · 되돌리기 API 모양(4-1 후속)~~ → **FE 12-03 구조 동의 · 세부 BE 확정 · ①「모듈 제외」로 옮김** | 해소(12-03) | — |
| A7 | ~~빈 필수 슬롯 확정 거절의 응답(A-1 후속)~~ → **합의(FE 12-04)**: 확정 409 `INVALID_STATE` + `details.reason: aplus_required_slots_empty` + `details.textSlotIds`(int64 정수 · 오름차순 · 중복 없음) · 포함 모듈만(제외 모듈 제외) · 필수 = 작업 고정 규격의 모듈 칸 `required` + 항목 칸 `items.required`(배치 변형 · 모드 반영) · 공란 = JS `trim()` 뒤 빈 문자열 · FE는 받으면 A+ 결과 재조회 후 경고 재표시 · ①로 옮김(openapi 「409 구분」 · confirmReview) · 구현 완료 · 서버 배포 대기 | 해소(12-04) | — |
| A8 | A+ 이미지 경계 · 겹침 · 넘침 판정 필드 이름 · 판정 상태 | 미합의 — 원본 규격 판정 필드 이름이 정해진 뒤 같은 이름으로 | BE · FE · AI |
| A9 | ~~값 목록: 모듈 `state` · `omittedPositions[].reason` · 슬롯 `textOrigin`~~ → **확정 · ①로 옮김**: `state` = `ok` \| `error`(PM 11-27 4-1 오류 모듈 · 셀러 제외는 `bucket`) · `reason` = `no_material` · `textOrigin` = `compressed` \| `composed`(AI-38) | 해소(FE 35ca8f8 구현) | — |
| A10 | ~~`revision`만 보낸 요청~~ → **합의(FE 12-02): 422** · ①로 옮김 | 해소(12-02) | — |
| A12 | 출처 블록의 A+ 「사용자수정」 표시(② — FE v3 · PRD F-CFM-02a)의 위치 · 의미 · 필요한 정보. 원본 블록 `blockStatus`는 표시가 아니라 **번역 처리 상태**다(자동 번역 채택이 덮지 않음 · 번역 실패 재시도 대상 · `translation_failed` 신호 · 확정 확인 집합에 쓰임). 그래서 A+ 슬롯 저장은 원본 블록을 바꾸지 않는다 — 이전 작업 트리 구현이 `edited`로 바꿔 번역 실패 경고 소멸 · 확인 없는 확정 통과(409 → 200) · 재시도 대상 누락을 일으킨 결함은 고쳤다(12-01 · `tests/test_aplus_source_block_regression.py`) | **표시 수단 합의(FE 12-02 — 슬롯 `edited` + `sourceBlockIds` · ①)** · **`edited` 의미 합의(FE 12-03)**: 실제 문구 수정 이력 · 원본 블록 무변경(지금 동작 그대로: 한 번 `true`가 되면 되돌려도 `true` · 배치 저장은 바꾸지 않음) | FE |
| A11 | ~~모듈 `images[]` 항목 필드 · 모듈 `render` 구조~~ → **합의(12-04 BE 최종 제안 · FE 동의 12-05)** — 정본 openapi `AplusModule.images` · `render`. **images[]** = 모듈의 저장된 이미지 칸 전부(제외 모듈 포함 · 서버는 따로 거르지 않음 · FE 디자인이 그리지 않는 칸은 FE 가 무시) · 칸마다 `imageSlotId` · `fieldPath` · `url`(실제로 쓰는 파일 하나 — 누끼 `done` 이면 누끼, 아니면 크롭 · 서명 URL 5분) · `width` · `height`(그 파일의 실제 픽셀) · `aiFit`(`contain` \| `cover` · `appliedFit` 없음) · `cutout`(`none` \| `done` \| `failed` · 실패 원인 비공개). 크기 보장: 누끼 파일 크기를 저장할 때 다시 대조하고 다르면(읽을 수 없음 포함) 그 칸은 `failed` · 크롭(칸별 대체). **render** = `{inputFingerprint, attempt{status, inputFingerprint}, result{inputFingerprint, overflow}, isCurrent}` — 지문은 측정 고정 입력과 같은 계산(이미지 URL · `bucket` 제외 · null = 비교 불가) · `attempt` = 최근 실행의 현재 측정 시도(기존 `RenderStatus` 네 값 · 취소 · N4 조판 시도는 null) · `result` = 채택된(adoptable) 측정 중 마지막 것 · `isCurrent` = 지문 ≠ null ∧ result ≠ null ∧ 같은 지문. 새 시도 진행 · 실패 · 채택 불가만으로 기존 결과를 버리지 않는다. `overflow` = textSlotId → 판정 `ink_overflow`(`PreviewRenderResult.overflow` 와 같은 규칙 — isCurrent 일 때만 · 아니면 null) · 내부 진단값(N5 미표시 · 이미지 경계 아님 · 단독 확정 차단 아님). 판정할 수 없는 칸은 false 로 채우지 않고 키를 싣지 않는다(BE 해석 — 모양은 boolean 그대로). 겹침 판정 필드 없음(A8). pending · running 동안 2초 재조회 · 끝나면 중단 = FE 동작(서버는 조회 때 계산만). | 합의(FE 12-05) · BE 구현(미병합 · 미배포) · 실제 FE 연결 검증 없음 | — |
| M | A+ 조판 측정 · 자동 조정(FE 12-01 계약안 `7679bd9` — D1~D6 동의에 들지 않음): ① 측정 호출 · 응답 형식(M1 — 측정 불가 칸 상태 `excluded`/`unsupported`(BE 제안 `unsupported`) · 빈 문구 `empty` · ID 처리(서버 발급 id 무변환)) ② 판정 상자(M3 · vcenter-group · flow 의 판정 상자 ≠ AI `box`) ③ 적용값 구조 `base` · `system` · `layoutAdjust` · `applied` · `renderText` · `userText`(M4 — 추가 제안) ④ 개별 글자 대체 글꼴 고정 · 기록 방식 ⑤ 측정 호출 경로 · `bundleId` 대조. **AI 답(12-02)**: 측정 실패(`measure_failed`)는 보존하고 정상 · 넘침 없음 · 조정 성공으로 취급하지 않는다(AI-17). 알약(pill)도 지금 자동 조정 규칙을 적용하고, 사진 · 장식은 장애물로 둔다 — 알약 전용 예외 · 임의 제외 없음(AI-18). **AI-16 답(12-02)**: 셀러가 문구를 고친 뒤 자동 조정을 다시 실행하지 않는다. 상자 위치 · 크기 · 배율은 유지하고 지난 `lineBreakApplied` 적용만 해제한다. 셀러가 넣은 줄바꿈은 보존한다(슬롯 저장에 반영). 판정 상자 · flow 묶음 재측정(AI-15 · 실측 예시 반영 변경안)은 AI 검토 중. **AI 회신(12-05 · 사용자 전달)**: flow 칸은 자동 조판 없이 기본 배치를 유지한다(실제 문제가 반복되면 그 칸만 고친다). 템플릿 기본 상자가 없는 칸은 임의 상자 · 일부 layout 으로 조판을 부르지 않고 기본 배치로 진행한다(AI 추가 전달 기록 없음). 알약(pill)에서 개행만 바뀐 `system.box` 는 입력 layout 과 같은 수치다(실수형 변환만 — 별도 반올림 · 보정 없음 · AI 는 최소안 동의). 4B: 기본 상자와 정확히 같은 값 · 배율 1 을 「조정 없음」으로 받는 최소안에 AI 동의 — **FE 동의(12-05)**: 라벨 `layoutAdjust` 가 기본 상자 · 배율(`fontScale` null 또는 1)과 정확히 같으면 허용하고 실제 미지원 조정만 거절한다(기존 거절 오류 그대로). 허용 오차 없음 — M6 좌표 허용 오차는 이 비교에 쓰지 않는다. BE 변경 없음: 저장한 AI system 값을 반올림 · 정수화 · 기본값 맞추기 · 1 → null 없이 그대로 싣는다(정확 통과 회귀 시험 `tests/test_aplus_applied_render.py` AR5). 남은 것은 FE 내부 렌더 구현(완료 SHA 대기). 공란 판정은 현행 기준 유지. M6 는 이 회신으로 해소되지 않았다 | 미합의 — FE 회신 전(①) · AI 검토(② — 판정 상자 · flow 재측정) · AI-16 해소 · BE 결정(④ ⑤) · AI-17 · 18 답 · AI 12-05 회신(flow · 기본 상자 없음 · pill · 4B 최소안) · 4B FE 동의(12-05) — FE 내부 렌더 완료 SHA 대기 · M6 판정 차이 미해결(FE 실행 방식 · 글꼴 해시 확인 중) | FE · AI · BE |
| S | A+ 슬롯 검사 기준 — 결합 · 공백 정리 뒤 출처 블록 검사를 슬롯 검사로 인정하는지(S2) · ~~A+ 에 LLM 판정을 돌리는지~~ → **AI 답(12-02 · AI-14)**: A+ 는 지금처럼 규칙 검사만 쓴다(LLM 판정 없음) · 검사 단위(S3). 「규칙 검사만」은 슬롯 검사를 생략하는 근거가 아니다 — 수정 슬롯의 출처 0개 · 1개 · 복수별 규칙 검사 경로(I8) · 검사 유효성(AI-13)은 미답이고, PM 이 정한 라벨 검사(P3)와 원본 블록 상태 보존(A12)은 그대로다. 신호 모양 · 이름은 원본과 같다(FE 동의 12-01 — `ReviewSignal` 공유). **AI 회신(12-05 · 사용자 전달)**: 검사 단위는 칸이다(S3). 출처 없는 칸도 규제 검사 대상(강제 용어는 P3 대로 비대상). 출처 1개 칸은 재검사(recheck)와 같은 핵심 검사 규칙을 쓰고(I8), 강제 용어는 슬롯 영어 문구 전체에서 찾는 현행 방식을 인정한다(출처 간 경계 매칭 포함). 신호마다 출처 키를 더하지 않으며 용어 결과의 출처 정보는 내부 기록에 유지한다. **연결(사용자 지시 12-05 — 새 공개 필드 · 상태 없음)**: 기존 `check_slot` · 검사 상태 판정(`BlockCheck` 5값) · `ReviewSignal` 생성 함수를 그대로 쓰고, 큐 실행은 모듈 단위 내부 시도(`aplus_slot_check` — 공개 TaskType 아님), 대상 · 결과 · 상태는 칸이다. **검사 대상(사용자 지시 12-05)**: 결과 판 채택(N4)의 최초 검사는 모든 칸, 문구 저장(N5) 뒤 재검사는 그 모듈에서 현재 의미 입력(inputKey — 문구 · 출처 원문 · 출처 고정 용어 · 사전 묶음 · 규칙 판)의 끝난 결과(settled · 최종 failed)가 없는 칸만 — 다른 칸의 결과는 재사용하고, 문구를 되돌리면 그때 결과가 다시 유효하다. 진행 중 시도와 대상이 다르면 취소(세대 +1 — 늦은 결과 거절)하고 결과 없는 칸을 모두 다시 담는다(누락 없음). 같은 문구 저장 · 배치만 저장 · 모듈 제외 · 복원은 등록하지 않는다(제외 모듈도 문구를 저장하면 검사 · 복원은 기존 결과 그대로). 실패는 그 의미 입력의 최종 결과다(자동 · 복구 재실행 없음 — 그 칸 의미 입력이 바뀐 저장에서만 다시 검사). 규칙 검사가 비활성인 실행(`active_checks` 에 rule 없음)이면 원본 블록과 같이 `check` = null · `signals` = []. 실행 제약은 마이그레이션 0026(사용자 승인 12-05 · 로컬 커밋 · 미병합 · 미배포). **확정 · N5 진입 — 미결(사용자 12-05: 방향은 원본 규칙 검사와 맞춘다)**: N5 진입은 검사를 기다리지 않는다(원본과 같음). 검사 최종 실패만으로 확정을 막지 않는다(PM 11-10 · P4 — 원본과 같음). 측정 실패 · 측정 결과 없음(P9 · B2)은 이 검사와 별개다. 검사 중(in_progress) · 현재 입력 결과 없음(missing · outdated) 칸은 원본 `check_not_settled` 정책과 대조해 정한다. **FE 회신(12-05)**: 칸 `check: null` 은 규제 검사 통과가 아니다(FE 가 통과로 그리지 않음). **Q-S-1 — FE 회신(c1e1382) · 사용자 12-05 합의 · 구현(로컬 커밋 · 미병합 · dev 미검증)**: 포함 모듈 칸이 in_progress · missing · outdated 면 확정은 원본과 같은 409 INVALID_STATE `details.reason: check_not_settled`(새 필드 · 상태 없음). `details.blocks` · `registeredBlockIds` 는 원본 블록 id 자리라 칸 id 를 넣지 않는다 — 칸만 걸리면 둘 다 빈 배열이고 FE 는 A+ 결과를 재조회해 칸 `check.state` 로 본다. missing · outdated 칸의 모듈은 그 확정 요청이 보조 등록한다(문구 저장 뒤 재검사와 같은 대상 — 원본 보조 복구 경로와 같음). 판정은 조회와 같은 `aplus_slot_check.job_slot_states`(칸 문구 · 출처 · 고정 공급이 지금 값인 결과만 settled)이고 문구 저장과 확정은 같은 작업 잠금 아래라, 검사 완료 직후 바뀐 문구는 옛 결과로 확정되지 않는다. 검사 최종 실패 · 측정 결과 없음 · 측정 실패는 막지 않는다. 제외 모듈 칸은 보지 않는다(FE 「판정 중」도 포함 모듈만 — c1e1382 `aplus-live-review.tsx`). FE 쪽 남은 확인: 빈 배열 409 뒤 재조회 코드는 있으나(c1e1382 이전부터) A+ 전용 시험 사례는 없고, A+ 결과 자동 재조회는 렌더 시도 진행 중일 때만 돌아 칸 검사 진행 중에는 돌지 않는다 | 해소(AI 12-05 — 기준) · 연결 구현(로컬 커밋 · 미병합 · 0026) · 확정 정책 구현(Q-S-1 — 로컬 커밋 · 미병합 · dev 미검증) | AI · PM · BE · FE |
| P1 | 재진행으로 구성이 바뀔 때 사용자 수정 텍스트 슬롯 보존 — **PM 12-02(A3)**: N5 수정 뒤 A+ 전체를 다시 구성하는 경로가 있는지 코드로 확인하고 없으면 새로 만들지 않는다. 확인 결과(12-02): 서버에 A+ 결과 판을 만드는 코드 자체가 없다(`aplus_result`를 쓰는 곳 = 시험뿐) → 재구성 경로 없음 · 만들지 않음. 12-03 연결 뒤에도 결과 판은 하류 실행의 마지막 A+ 단계가 작업당 한 번만 만들고 다시 구성하지 않는다 | 해소(이번 범위 재구성 없음) | — |
| P2 | N5 섹션 제외 · 되돌리기의 A+ 영향 — **PM 12-02(A4)**: A+ 화면에는 모듈 제외만 둔다. 섹션 제외 · 단계 되돌리기는 A+ 화면에 더하지 않는다 | 해소 · 모듈 제외 API 는 ① 「모듈 제외」 | FE |
| P3 | 블록 출처 없는 `label` 슬롯 — **PM 12-02(A5)**: 라벨도 수정할 수 있고 영어 규제 검사 대상이다. 한국어 원문이 없는 라벨의 강제 용어 검사는 의도적인 비대상(검사 실패가 아니다). 1A 브랜드명은 그 작업 브랜드의 영문명에서 가져온다(원본 입력 제외 규칙의 원본 라벨 · 로고 블록과 다른 것) | 해소 · 검사 계약은 ③ S | AI · BE |
| P4 | 압축 뒤 규칙 검사의 실패 · 부분 검사 · 근거/문맥 부족 표시 — **PM 12-02(A1)**: 원본 규격과 같은 정책. 확정 때 확인은 FE에서만(새 서버 확정 차단 없음) | 해소 | FE |
| P5 | 진행 보류 · 구성 실패 화면 — **PM 12-02(A2)**: [다시 시도] 버튼은 재시도 가능(`retryable`)한 실패에만 | 해소 · 실패 값 · 상태는 생성 단계 인계(AI-32) 뒤 | BE · FE |
| P6 | A+ 산출물 형태 — **PM 12-02(A6)**: `images/` · `baked/` · `content.csv` · 원본과 같은 다운로드 · 보관함 흐름 · HTML 제외. ~~`baked` 출력 단위, CSV 「모듈 칸 하나」 매핑, 파일명 · 열 이름~~ → **PM 12-04 · 합의(FE 12-04) · ①「A+ 최종 렌더 · 내보내기」로 옮김**(`baked/` = 모듈당 970×300 한 장 · `images/` = 사용 파일 무변환 — 다운로드 칸 치수 변환 없음). 남은 것: 템플릿별 이미지 슬롯 치수 · 개수(다운로드 변환에는 쓰지 않는다). **AI 답(12-02 · AI-36⑤)**: 다운로드 변환에 쓸 이미지 슬롯 치수는 AI 규격 파일을 기다리지 않고 **BE–FE 렌더 정보 계약 과제**로 바꾼다(FE 확인 초안 · 미발송). 반복 영역(M3 · M4)의 작은 표시 영역을 다운로드 목표 치수로 해석하지 않는다. 6A 대응 의미 · 2B · 3B · 5A 산출 규격은 이 답으로 해소되지 않았다(AI 의미 확인이 먼저) — 불완전한 패키지 제공을 기본 동작으로 정하지 않는다 | 산출 형태 · CSV · 파일명 확정(12-04) · 6A 등 AI 의미 확인 남음 | BE · FE · AI |
| P8 | A+ 작업의 섹션 이미지 — **PM 12-02(A7)**: N5 번역 전 화면과 이미지 칸 재료로 유지 | 해소 | — |
| P9 | 모듈 판정 없음 · 재렌더 중 확정 — **PM 12-02(A8)**: 재렌더 중 확정 버튼 비활성 · 재렌더 실패로 판정 없음이면 확정 허용 — FE 동작. 새 서버 409 를 만들지 않는다 | 해소 | FE |
| V | 판 고정의 재현 — 작업에 고정한 이전 규격(`spec.json`) · 디자인 JSON · A+ 렌더러를 실제로 다시 쓰는 보관 · 선택 경로(다섯 문자열 저장만으로는 재현되지 않는다). BE 제안(FE 확인 전): 규격 바이트는 고정 때 서버가 판 · 해시 열쇠로 보관, 디자인 · 렌더러는 FE 번들이 옛 판을 유지하고 서버는 sha256 · identity 대조만 — FE 번들 유지는 FE 책임으로 확정되지 않았다. 대체 판으로 그리지 않음은 FE 동의 12-02. **역할(AI 답 12-02 · AI-40)**: AI = 규격 변경 내용 · 판 · 해시 공유 / FE = 디자인 호환 확인 · 호환 목록 / BE = 활성화 순서 관리. 남은 것: 옛 디자인 보관 방식 · 활성 판 조회 방법 · 실제 호환 검증 | 역할 해소 · 보관 · 조회 · 검증 미결 | BE · FE · AI |
| A13 | ~~모듈 `render.attempt` 상태값 · 이미지 URL 만료 뒤 재조회 방식~~ → **합의(FE 12-05 — A11 과 함께)**: 상태값 = 기존 `RenderStatus`(`pending` · `running` · `done` · `failed`) · 갱신 계기 = FE 가 `attempt.status` pending · running 동안 aplusGet 을 2초마다 다시 부르고 끝나면 멈춘다 · 이미지 URL 은 서명 URL(5분 — 만료되면 이 조회를 다시 부른다) | 합의(FE 12-05) · BE 쪽은 응답 계산 · 문서만 | — |
| P7 | N1 채널 노출 범위 · 화면 문구 | 미합의 | PM |
| I1 | 라벨 · 7칸 구성 · 누끼 · 압축 · 재검사 단계의 `Stage` 이름 · 어댑터 판 · `StageReport` 대응 · 대상 0의 `outcome` — **AI 답(12-02 · AI-32)**: 단계 이름 `aplus_label` · `aplus_plan` · `aplus_compress` · `aplus_recheck` · `aplus_cutout` · 기존 StageReport · 실패 분류 재사용 · 대상 0 = skipped `no_targets`. 누끼는 사진별 실패와 런타임 · 가중치 부재 모두 누끼 재시도를 기다리지 않고 크롭으로 진행한다(실패 종류 · 대체 사실 보존 · 크롭도 못 만들면 별도 실패 · 실환경 검증은 면제 아님). 세부 실패 매핑은 AI 검토 중 | 이름 · 방향 해소 · 세부 매핑 검토 | AI |
| I2 | 고정 묶음의 채널 정책 행(`channel`) · `channel_unavailable`의 A+ 처리 — **AI 답(12-02 · AI-33)**: A+ 압축 · 재검사는 규제 행만 쓰고 채널 정책 행은 추가하지 않는다. 이 답은 N1 채널 선택 검증 범위(O6)를 승인한 답이 아니다 | 해소(채널 행 미사용) | AI |
| I3 | 재검사 용어 목록의 범위(AI-34) — **AI 답(12-02)**: 바뀐 칸의 출처 블록별로 그 블록의 채택 번역 시도에 고정된 용어만 공급한다. 같은 용어 ID 의 내용이 충돌하면 입력 오류다 | 해소 | AI |
| I4 | 누끼 운영 실행 위치 · 의존성(`rembg` · `onnxruntime` · 가중치) 반영 — **AI 답(12-02 · AI-35)**: 기존 자료는 개발 PC CPU 측정뿐이다. 「AI 운영 결과 대기」를 내리고 **BE 가 Linux 측정 계획을 준비**한다(첫 측정 = 실제 후보 환경 단일 실행의 자원 · 결과 확인 · CUDA · 동시 실행은 쓸 계획이 있을 때 추가). AI 는 측정 조건 · 결과 해석에 협조한다. 개발 PC 수치를 운영 용량 보장으로 쓰지 않고, 이 답만으로 증설 · 새 워커 · CUDA 전환 · 유료 자원을 정하지 않는다 | Linux 단일 실행 실측 1회(12-07 · 임시 EC2 4 vCPU · CPU · 동시 1 — 로딩 약 37초 · 사진당 약 19~21초 · 최대 메모리 약 14GiB) · 전용 큐 `cutout` 연결 · 워커 이미지 · 기동 전 점검 준비(② 큐 항목 — 미배포) · 실행 위치 · 자원 미정 | BE · AI |
| I5 | 운영 규격(`spec.json` 운영 판) · 결과에 규격 해시 싣기 · 모듈 표시명 · `layout` 목록(AI-36 ①~④) — **AI 답(12-02)**: 지금 쓰는 템플릿 · 한도 · `layout` · 표시명을 담은 판을 정확한 판 · 해시로 고정하고 요청 해시를 대조한다. 출처 URL · baked 업로드 가능 여부는 이번 운영 판 연결의 선행조건이 아니다(기존 메타데이터 작업은 지우거나 되돌리지 않음). **운영 사용 판 고정**과 **아마존 공식 검증 완료**는 따로 기록한다 — 이 답은 앞의 것만이다 | 운영 판 고정 방향 해소 · 아마존 공식 검증 별도 | AI |
| I6 | ~~운영 `over_ratio`~~ → **1.5 확정**(AI-37 — AI 확인 2026-12-01 · ② ⑧). 남은 것: FE 통합 검증(실제 렌더에서 압축 대상 · 결과 확인) | AI 확정 · FE 통합 검증 남음 | FE |
| I7 | 최초 문구 출처(1차 조합 / 압축) · 재검사 칸 상태를 공개 슬롯 필드에 옮기는 방식 — **AI 답(12-02 · AI-38)**: 채택된 압축 결과만 `compressed`, 나머지는 `composed`. `complete=false` 는 검사 상태 failed 로 두고 범위 부족 사유를 보존한다(AI 단계 실행 실패와 섞지 않음). 내부 처리는 이 값으로 한다 — 공개 `textOrigin` 값 목록은 A9 로 확정(① 「결과 판 값 목록」 · 12-04). 재검사 칸 상태의 공개 필드(슬롯 `check`)는 I8 | 출처 해소(A9) · 검사 상태 공개는 I8 | AI · FE |
| I8 | 셀러가 슬롯 문구를 고친 뒤의 검사 경로(출처 0개 · 1개 · 복수) — **AI 답(12-02 · AI-13)**: 출처 블록 검사는 참고 신호이며 슬롯 자체를 settled 로 만들지 않는다. 바뀌지 않은 모든 칸을 재검사하는 범위는 추가하지 않는다. 다중 출처의 원문별 용어 선택 · 슬롯 영어 문구 대조 방식은 AI 검토 중(원문을 이어 붙이지 않음) | 방향 해소 · 다중 출처 대조 검토 | AI · FE |
| O1 | 스와치 색(5A) · 이미지 정렬 · 초점. **AI 회신(12-05 · 사용자 전달)**: 색은 구성 모델 출력(`items[i].color` — AI 정규화 `#RRGGBB`) 그대로 쓴다 — 색상 추출 · 검증 기능을 더하지 않는다. `itemIndex` = 그 결과 판 `items` 배열 순서(압축 · 재검사는 순서를 바꾸지 않음). BE 준비: 결과 판 채택 때 저장(표는 0026 `aplus_item_color` — 사용자 승인 12-05 · 로컬 커밋 · 미병합) · 측정 · 최종 렌더 고정 입력(지문)에 포함(색 있는 모듈만). 공개 `AplusModule.items[{itemIndex, color}]` · FE 내부 렌더 요청 `items` · N4 측정 요청 `items` = 같은 목록(`app/flows/aplus_result.wire_items` — 항목이 있는 템플릿은 색만 · 사진만 · 혼합 항목까지 모든 항목을 itemIndex 순서로 · 없으면 [] · 색 없음 null · 읽기 전용 · 셀러 색 편집 없음). FE 12-05 회신(c1e1382 — `public-response.ts` · `internal-render.ts` · `measure-contract.ts` · `slot-assembly.ts` 가 같은 모양을 읽음 · 5A 차단은 items 가 없을 때만)으로 구현(BE 브랜치 · 미병합). 지문은 바꾸지 않음(항목 존재 = 글 · 이미지 칸 · 색 = `colors` — 이미 고정 입력). 이미지 정렬 · 초점은 그대로 미합의 | 색 출처 · 순서 해소(AI 12-05) · 공개 · 요청 필드 FE 12-05 c1e1382 구현 · BE 구현(미병합 · dev 미검증) · 5A 실제 렌더 · 측정 검증 미완 · 정렬 · 초점 미합의 | AI → FE |
| O2 | 규격 버전 동시 지원 수 · 종료 정책 | 미합의 | FE · BE |
| O3 | ~~텍스트 슬롯 `fontScale` 1.0 → `null` 정규화~~ → ~~합의(FE 12-01 D6): 블록과 같은 규칙~~ → **FE 12-04: A+ 슬롯만 C-1 먼저 적용(정규화 없음)** · 원본 블록은 현행 1.0 → null 유지 · ①로 옮김. 남은 것은 블록 쪽 C-1 전환 시점(FE · BE) | 해소(12-04) · 블록 전환 시점 미정 | FE · BE |
| O4 | `/tasks` `unitType`의 모듈 값 · 모듈 재판정 시도 종류 | 미합의 | BE |
| O5 | N2 오류 [다시 시도]에 채널 조건을 적용하는지(지금은 최초 분석만 — 채널이 비활성인 동안 막히는 구현 없음). `msg`는 계약 값이 아니고(FE는 `loc`으로 처리) · 거절 때 멱등 키는 `categoryId` 거절의 기존 규칙(키 해제)을 따른다 · 여러 조건이 함께 틀릴 때는 카테고리 조건 뒤(FE는 `loc`으로 처리) | 미합의(N2 재시도 적용만) | BE · FE |
| O6 | A+가 아닌 `site` 채널(`coupang`)의 분석 시작 처리 · 검증 도입 전에 저장된 작업 영향 · FE 규격 목록에 `coupang` 노출 여부. **정정(12-01)**: ①의 채널 검증(생성 · 수정 400 · 최초 분석 400)은 명세 문구가 채널을 가리지 않아 서버 코드가 `coupang` 등 모든 채널에 적용한다 — 활성 · `site` 일치면 지금처럼 통과, 없는 · 비활성 · 규격 불일치 채널과 채널 없는 `site` 작업의 최초 분석은 새로 400. 이 범위(모든 채널 적용)는 FE 동의(12-03)로 확정했다 — 기존 비활성 규격 작업의 N1 최초 분석 · 중단 뒤 재시작은 기존 400(`body.channelSpecId`) · 조회 · 저장값 보존 · N2 재시도 · N4 resume 유지 | FE 동의(12-03) — 남은 것: 기존 저장 작업에서 400 필드 표시 운영 검증(BE — dev · 운영 데이터 미조회) | BE · FE · AI |
| O7 | `UploadGuide` 스키마와 현행 서버 응답 키(`modules` · `recommendedCount` · `format` · `maxSizeMb` 등) 불일치 | 미합의 | BE · FE |
| O8 | `Section.category` 설명 문안 · 원본 규격 · 미판정 · 무효화의 `null` 구분 방법 | 미합의 | BE · FE |

#### ④ 서버 상태 (`feature/aplus-channel-contract` — 구현 완료·서버 배포 대기)

- **채널 검증 · 분석 시작 조건 · 업로드 안내 404**(①): 구현 완료. 생성 · 수정 검증은 `categoryId` 거절과 같은 경로(같은 요청의 다른 필드 · 멱등 키 처리 포함)다.
  분석 시작 조건은 최초 분석(N1)에만, 카테고리 조건 뒤에 둔다 — 미합의 ③ O5(N2 [다시 시도] 적용)가 정해지면 맞춘다.
  `specType`만 바꿀 때는 ①(채널 검증은 `channelSpecId`를 보냈을 때)대로 저장된 `channelSpecId`를 다시 확인하지 않는다 — `site` 조합은 최초 분석에서 다시 확인한다.
  `coupang`(A+ 아닌 `site`)은 활성이면 지금처럼 시작한다(③ O6 — FE 동의 12-03).
- **A+ 채널 시드**: 마이그레이션 `0021`이 `amazon_us_aplus`(`site`)를 **비활성**으로 넣는다(이미 같은 code 행이 있으면 넣지 않음 · 둘 이상이면 멈춤 ·
  IDENTITY 순번을 가장 큰 id 뒤로 맞춤 · 작업이 가리키면 downgrade 멈춤). 같은 `0021`이 A+ 저장 표도 만든다(결과 판 행이 있으면 downgrade 멈춤). 표시 이름은 계약 값이 아니다(③ P7). 비활성 시드의 내부 `name` 값 `아마존 A+`는 A 채택(12-02)이다. 활성화 때 보여 줄 표시 이름은 미결이며 따로 관리한다(판매 사이트 이름과도 별개).
  활성화는 서버 A+ 처리 경로가 준비된 뒤 별도로 한다.
- **결과 조회 · 텍스트 슬롯 저장(①, FE 12-01 D1 ~ D6)**: 라우터(`app/routers/aplus.py`) · 저장 표(마이그레이션 `0021` ② — 결과 판 · 모듈 · 텍스트 슬롯,
  `displayOrder` · `order` 는 저장하지 않고 조회 때 계산) · 계약 시험이 있다 — 구현 완료·서버 배포 대기. 결과 판을 만드는 경로(N4 A+ 구성 · 압축 · 재검사)가 없어
  운영 데이터로는 늘 「결과 판 없음」 응답이다. 문구가 바뀐 슬롯 저장은 슬롯 규칙 검사(내부 시도 — 결과 없는 칸만)를 등록한다(③ S — 미병합 · 0026). 모듈 측정은 내부 시도(② 「A+ 모듈 측정」)만 만들고 공개 `rerenderTaskId` 는 null 이다(③ O4 · A11).
  캔버스 밖 최종 상자 400 · `revision`만 보낸 요청 422 는 FE 동의(12-02)대로 동작한다. **해제 뒤 템플릿 기본 상자 검증은 미구현**이다(③ A3 — 고정 판의 기본값을
  해석하는 경로가 서버에 없다). 이것은 아래 「결과 판 생성 경로 미연결」과 별개다. 판 고정(`Job.aplus`)은 명세만 있고 서버 구현 전이다.
  슬롯 저장은 원본 블록을 바꾸지 않는다(번역 실패 경고 · 확인 없는 확정 409 · 재시도 대상 · 재시도 채택 회귀 시험). 출처 블록의 A+ 「사용자수정」 표시는 미구현(③ A12).
- **A+ 구성 입력 고르기**(② ⑦ — AI-19): `app/flows/aplus_input.py` 의 함수와 시험만 있다 — 작업 흐름(N4 A+ 단계)에는 연결하지 않았다(A+ 단계 인계 AI-32 답 전).
- **A+ 생성 준비 함수**(작업 흐름 미연결 · 시험만): 결과 판 저장 변환(`app/flows/aplus_result.py` — 값 이름 미정 필드 `state` · `textOrigin` · 생략 `reason`은 호출자가 넘김) ·
  규격 판 고정 준비(`app/flows/aplus_pin.py` — 판 · sha256 · 원본 바이트 · 저장 자리 없음) · 자동 조판 측정 어댑터(`app/flows/aplus_typeset.py` — `system` 저장 함수 `save_systems` 는 채택 안에서만 부른다 · 실제 측정 호출 · N4 연결 없음 —
  측정 호출 · 응답 형식 M1 미정). 렌더 입력(측정 · N6 A+ 최종 렌더 공통 — `app/flows/aplus_render.applied_input`)은 저장값 대신 서버 합성 적용값
  (항목별 셀러 → 자동 → 기본 · 렌더 문구만 개행 풀기 — FE 12-04 합의)을 싣고, 측정 판정 기대값도 같은 적용값이다. 요청 모양은 셀러 값과 같은
  `{box, fontScale}` 이라 FE 는 출처를 구분하지 않는다 — 지원 칸에서 실제로 그려지는지 · 배치 조정을 받지 않는 칸(미지원 칸 입력 방식 미정)의 처리는
  FE 통합 판에서 확인한다.
  결과 판은 작업당 하나(이미 있으면 저장 함수가 멈춤 — 저장 불변식이며, 같은 실행의 재처리 · 중복 전달은 실행 구조[인계 등록 멱등 · 채택 상태 · 채택 한 트랜잭션]가 막는다).
  조판 어댑터는 AI 칸 상태(조정 불필요 · 해소 · 넘침 남음 · 측정 실패)와 실패 정보를 그대로 보존한다(서버 내부 · 공개 값 아님) — 실제 `adjust_module`(develop) 연결은 가짜 측정기 시험으로만 확인.
- **A+ 단계 인계 · 슬롯 검사(12-02 AI 답 반영 · 작업 트리 · 운영 흐름 미연결)**: `pipeline/handoff/aplus.py` — 단계 `aplus_*` 의 StageReport
  (규격 해시 대조 · 기존 실패 분류 · 대상 0 skipped · 누끼 실패와 런타임 부재 → 크롭 진행 · 일반 크롭은 글자 지운 섹션 우선). `pipeline/aplus/slot_check.py` —
  슬롯 영어 문구 전체 규칙 검사(출처 원문 블록별 · 출처별 고정 용어만 · 라벨 강제 용어 비대상). 결과 판 칸 출처 `compressed`/`composed` · 검사 상태
  매핑(AI-38)은 `app/flows/aplus_result.py` 내부 값이다. 슬롯 문구 수정 시 지난 자동 줄바꿈 해제(AI-16)는 슬롯 저장에 들어갔다. 슬롯 검사 등록 · 워커 · 채택은 `app/flows/aplus_slot_check.py`(③ S — 미병합 · 0026 · 결과는 채택된 인계에 저장, 새 표 없음).
- **이미지 칸 · 모듈 측정(채널 비활성이라 운영에서는 아직 돌지 않음)**: 마이그레이션 `0025`(`aplus_image_slot` · `aplus_module_measure` · `aplus_render` 실행 제약 · 판 고정 `aplus_spec_blob` · `job_aplus_pin`) · `app/flows/aplus_images.py`(크롭 · 누끼 파일 준비 → 채택 때 행 — `aplus_cutout` 태스크가 부른다) · `app/flows/aplus_render.py`(고정 입력 · 시도 생성 · 채택 재대조 · 현재 측정 · FE 내부 렌더 요청 만들기 · 응답 변환) · 판정 함수 `app/flows/aplus_measure.py`. 판 고정 저장은 최초 분석 시작 때 하고, 디자인 · 렌더러 판은 배포 값(`PIXLATE_APLUS_DESIGN_VERSION` · `_DESIGN_SHA256` · `_RENDERER_VERSION`)이 셋 다 있을 때만 함께 고정한다(없으면 측정 시도 없음 — 값 없음 = 꺼짐). 측정 시도는 큐 `cpu` `app.tasks.run_aplus_render`(측정 워커 `aplus_render.execute_render` — 서버 Chromium · FE A+ 내부 렌더)로 보낸다(12-04). 결과 판 값(A9)은 채택 때 `aplus_flow.check_result_values` 로 대조한다 — 값 목록이 0021 에서 미결이라 CHECK 를 두지 않은 열(모듈 `state` · 슬롯 `text_origin` · 생략 사유)에는 지금도 DB CHECK 를 두지 않는다(쓰는 곳이 채택 한 곳 · 생략 사유는 jsonb 배열 안 · 값 목록이 늘 때 마이그레이션 없이 고침).
- **A+ 최종 렌더 · 산출물 · 내보내기(①「A+ 최종 렌더 · 내보내기」) — 구현 완료·서버 배포 대기**: `app/flows/final.py` A+ 분기(포함 모듈 단위 — 고정 입력 = 측정과 같은 `aplus_render.build_manifest` · 요청 · 이미지 바이트 = `aplus_render.request_with_files` · 촬영 = `html_render.render_aplus(capture=True)` · 채택 = 모듈당 `deliverable` 1행) · `app/routers/finalize.py`(content.csv · `baked/` · `images/`). 채널 비활성이고, 판 고정 배포 값이 없으면 확정 뒤 N6 렌더 실패로 끝난다. 시험은 브라우저 세션 대역(`tests/test_aplus_final_render.py`) — 실제 FE · Chromium 확인 전.
- **미구현**: AI 단계 결과 인계(결과 판 생성) · 서버 A+ 렌더(FE 내부 A+ 렌더 경로 연결 · A+ 글꼴) · 측정 결과의 경고 · 확정 차단 · 진행 판정 · 빈 필수 슬롯 확정 차단(③ A4 · A7 ~ A10 · M · S · P · I 결정 대기). 측정 결과의 공개(모듈 `render` · `images[]`)는 ③ A11 합의(FE 12-05)대로 구현(미병합 · 미배포).
  AI 넘침 조판 자동 조정(`pipeline/aplus/typeset.py` · `aplus-typeset/2` — PR #172)도 연결하지 않았다: FE 렌더러의 측정 결과(칸 상자 하나 · 줄 정보 없음)와
  배치 조정 입력(`layoutAdjust`는 `null`만)이 그 함수의 측정 · 시도 형식과 다르고, 조정값을 렌더에 적용하는지가 정해지지 않았다(`docs/ai/open-questions.md` #97).

### 7.10 판매 사이트 저장 · 채널 검사 상태 (PRD v3.6.4 F-CH-12 · F-LOC-03 · F-SEC-06 · PL-18 · 3차) — **저장 계약 확정(FE 12-01) · 검사 상태 계약 확정(FE 12-03) · 서버 구현(로컬) · 미배포**

> BE 안(11-30)에 FE 가 5문항 모두 동의했다(12-01). FE 는 기존 서버의 `salesSite` 속성 **부재**(미지원)와 지원 서버의 `null`(미선택)을 구분하고, 미지원 서버에는 이 필드를 보내지 않는다 — 실제 사용 시점은 BE 배포와 맞춘다. 목록은 조회 실패 · 빈 목록 · 정상 목록을 FE 가 다른 상태로 처리한다.

- **PM 결정(FE 전달 · 11-30):** 판매 사이트는 `channelSpecId`(규격)와 따로 저장한다 · 원본 규격에서도 고를 수 있다 · **12월 판매 사이트는 아마존만** · 미선택 확인 모달과 「다음부터 보지 않기」는 FE 처리(서버 필드 없음) · 규격 사이트와 판매 사이트 불일치 모달은 PM 결정으로 보류(서버 거절 · 경고 필드 없음).
- **목록:** `GET /master/sales-sites`(`masterSalesSites`) → `[{ code, name }]`. 로그인 필요(없으면 401 — 다른 마스터 경로의 현행 무인증과 다르다). 활성이고 채널 규칙 행이 있는 사이트만. 아마존 = `amazon`(표현 사전 `site_key` 와 같은 값 — 변환 없음). 규격 code(`amazon_us_aplus` 등)는 재사용하지 않는다.
- **작업 필드:** `salesSite: string | null` — `JobCreate`(생략 · null = 미선택) · `JobPatch`(생략 = 유지 · null = 해제 · 값 = 확인 뒤 설정) · `Job`(항상 내보냄 · `AbortResponse.job` 포함). 없는 · 비활성 code 는 400 `VALIDATION_ERROR` · `loc: [body, salesSite]`(categoryId 와 같은 경로). `specType` · `channelSpecId` 와의 불일치는 서버가 거절하지 않는다.
- **채널 규칙 검사 상태 · 표시(계약 확정 — FE 12-03 동의 · 서버 구현(로컬) · 미배포):** 아래 계약은 확정이다. 서버는 채널 결과 수신 · 내부 저장과 공개 필드(`salesSiteCheck` · `channelCheck`) 변환을 로컬 구현했다. 공급 스위치 `PIXLATE_CHANNEL_SUPPLY` 는 기본 꺼짐(`deploy/pixlate.env.example`)이라 켜기 전에 시작한 실행의 결과에서는 두 필드가 `null` 이다.
  - 근거(BE): 두 필드는 **현재 분석 실행의 명시 기록**으로만 만든다 — 실행 scope 의 검사 연결 표시 · 고정 판매 사이트, 분석 채택 기록의 채널 사전 상태, 섹션 판정 기록의 채널 상태. 지금 DB 의 사전 행 · 판정 행 유무로 추정하지 않고, 기록이 없거나 맞지 않으면 `null`.
  - 결과 기준(FE 동의(12-03)): 두 필드는 **현재 공개된 분석 결과**에 속한 검사 상태다(섹션 목록과 같은 기준). 최초 분석이 끝나기 전에는 공개된 결과가 없어 `null` · 재분석 중에는 직전 완료 결과의 상태를 유지 · 새 분석이 완료돼 공개 결과가 교체되면 두 필드도 새 실행 기준으로 바뀐다(공급을 끈 새 실행이 완료되면 이전 `checked` 는 남지 않고 `null`). 새 분석의 진행 여부는 JOB-05 로 판단한다. 「공급 꺼짐 = `null`」은 현재 환경변수 값이 아니라 그 결과를 만든 실행의 기록 기준이다.
  - 의미(AI 확인 — `docs/ai/contract.md` 4.7): 채널 호출 · 응답 실패 = 제외 권고 · 사전 조회 실패 = 검사 불가(그것만으로 제외하지 않음) · 검사 실패 ≠ 정책 위반(실패 섹션에 `channel_policy` 판정 행 없음).
  - 상태 네 가지: 미선택 / 미검사(사전 조회 실패) / 검사함(위반이면 `channel_policy` 판정 행) / 검사 실패.
  - 작업 단위 `Job.salesSiteCheck`(`SalesSiteCheck { status: not_selected | unavailable | checked, salesSite, failedSectionCount }` 또는 `null`) · 섹션 단위 `Section.channelCheck`(`completed | failed | not_checked | null` — 대표 제외 사유와 독립 · 섹션 수정으로 바뀌지 않음).
  - 제외 사유 `auto_channel_failed` 추가 · 대표 사유 우선순위 규제 > 채널 위반 > 채널 검사 실패 > 현지 검사 실패 > 현지. 되살리면 `restored_by_user`.
  - 표시(FE 12-03): 작업 `unavailable` = N3 검사 기준 영역에 「사이트 규칙 검사를 하지 못했습니다」 · 섹션 `failed` = N3 카드와 선택 섹션 상세에 「채널 판정 실패(자동)」 · 대표 사유가 규제여도 채널 검사 실패는 따로 표시 · 진행 중은 기존 작업 진행 상태(JOB-05).
  - 출처 구분: 위 필드 구조 · 표시 · 우선순위는 **FE 동의(12-03)**. 「검사 연결 전에는 판매 사이트 선택만으로 `checked` · `completed` 를 표시하지 않는다」는 FE 요청(12-03). 위 결과 기준과 아래 `null` 표현 · 속성 생략 처리는 BE 가 구체화한 호환 규칙을 **FE 가 동의(12-03)** 한 것이다(속성 없음 = 서버 미지원 · `null` = 현재 공개 검사 결과 없음 · `not_selected` · `unavailable` · `checked` 구분 · 재분석 중 직전 완료 결과 유지와 진행은 JOB-05 · 고정 판매 사이트가 현재 선택값과 다르면 이전 사이트 결과로 표시 · 섹션 제외 · 복원으로 검사 상태와 실패 수가 바뀌지 않음). 아래 근거 · 구현 제약은 BE 내부 기준이다.
  - **채우지 않는 규칙(FE 요청 · 동의(12-03)):** 판매 사이트를 골랐다는 이유만으로 `checked` · `completed` 를 만들지 않는다. 검사 미연결(공급 스위치가 꺼진 채 시작한 실행 — 실행 기록 기준) · 최초 분석 완료 전 · 이 계약 이전 실행은 `salesSiteCheck = null` · `channelCheck = null`(성공으로 채우지 않음). 판정 행이 없다는 사실만으로 상태를 추정하지 않는다.
  - **호환(FE 동의(12-03)):** 두 필드를 모르는 이전 서버 응답에는 속성이 없다 — 속성 없음 = 서버 미지원으로 보고 채널 검사 상태를 표시하지 않는 것을 권고한다(`salesSite` 의 부재/null 구분과 같은 방식). 지원 서버는 두 속성을 항상 싣고 미적용이면 `null` 이다.
  - **구현 제약(BE):** `not_selected` 를 내기 위한 「검사 연결 + 미선택」 실행 표시는 판매 사이트 미선택 실행의 묶음 · 직렬화 · 지문을 바꾸지 않는 곳에 둔다 — 실행 scope 에만 두고 해시 대상 manifest 에는 넣지 않는다.
  - 남은 것(이번 확정과 별개): AI 확인 3개(채널 `content_type` 이름 · identity 키 · 규칙 판 표기 — `docs/ai/open-questions.md` #102) · 실제 사슬 통합 검증 · 배포. 공급 스위치는 배포 뒤에 켠다.
- **서버(로컬 · 미배포):** 마이그레이션 0023(`sales_site(code PK, name, is_active)` 표 · `amazon` / `Amazon` 1행 — FE 동의는 code 와 응답 모양까지이고 표시 이름 `Amazon` 은 **미확정**(PM) · `job.sales_site` → `sales_site(code)`, 기존 작업 NULL). 목록과 작업 값 검증은 같은 기준(`app/sales_site.py`)이다 — 목록에 안 보이는 code 는 저장하지 않는다. 아마존은 표현 사전에 `site_key = amazon` 채널 행이 있을 때만 보인다.
- 오퍼레이션 수: 현재 스펙(7.9 A+ 반영 뒤) 67 → 68(`masterSalesSites`, 인벤토리 밖 추가 — 4절 표는 3.4.x 집계 그대로).
