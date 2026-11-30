# GS-03 task457-600 PM 검수

> **2026-11-30 PM 검수 반영:** [별도 검수본·재집계](pm-review/README.md)를 확인해 주세요. [PM 최종 승인](https://github.com/ai-pixlate/server/pull/161#pullrequestreview-6105855279)에 따라 보완 실험 평가가 확정됐습니다 (`formal_complete=true`). 아래 표와 링크는 Codex 최초 기록입니다. A 3장 중 003·007은 글자가 없고, 번역이 포함된 A는 017 한 장입니다.

**아래는 보존된 Codex 최초 판정입니다. 현재 확정 결과는 [PM 검수본](pm-review/summary.json)을 따르며 공식 Baseline에는 합산하지 않습니다.**

| 지표 | 최초 결과 |
|---|---|
| H02 / H03 각각 | 측정 17장: A 3·B 7·C 7 / 미생성 1장 |
| H04 각 체크포인트 | 51/67 (76.12%), 실패 16건·적용 제외 11건 |
| 주요 결함 | critical 7·major 14·minor 2 (원인별 중복 제거) |

## 검수 자료

- [H02·H03 판정표](h02-h03-review-table.md): A/B/C 경계와 A등급 표본 **GS-03_017** 우선 확인
- [H04 항목별 비교표](h04-review-table.md): 실패 16건과 경계 통과 항목의 정확성·판독 가능 여부 확인
- [결함 목록·위치·근거](defects.md): 심각도, 최초 원인 미확정 여부, 중복 처리 확인
- [원본·최초 미리보기·최종 이미지](images.md): 18개 원본, 37개 미리보기 섹션, 17개 최종본 및 확대 비교 타일
- [기존 PM 검수 대상](evaluation/pm-review-required.json), [최초 집계 원본](evaluation/summary.json)
- [15블록 번역 실패 경고](conditions/translation-warning-blocks.json), [수동 제외 기록](records/exclusion-and-failures.json)

K07 제품·수상 영역(GS-03_002), K08 루틴·효과 영역(GS-03_018), K09 기존 상품정보 고시 정책 제외를 확인해 주세요. GS-03_016의 실험상 수동 제외와 K09 정상 정책 제외는 다릅니다.

PM 의견은 PR 댓글에 **원본/기준/결함 ID · 체크포인트(또는 둘 다) · 동의/수정 필요/판단 보류 · 근거**로 남겨 주세요. N5 무수정 진행 승인은 품질 검수 승인이 아닙니다.

## 실행 조건·기록

- 제품 v1.0.1 (`bfa3b700`), N2 병합 120초·이번 N4 번역 요청 600초. 기존 N2·성공 N4 결과를 승계해 실패 23블록만 JOB-06으로 재시도했습니다. 전체를 600초로 다시 실행하지 않았습니다.
- GS-03_016은 이전 모델 명시 실패 이후 수동 제외·미생성입니다. 이번 600초 요청에는 포함되지 않았습니다.
- [PM 질문 답변](pm-answers.md), [실행 코드 보존본](execution-snapshot/README.md)
- [번역 결과·시간](records/stages.jsonl), [작업 시간](records/dispatch.jsonl), [SDK 600초 확인](records/sdk-timeout-verification.json), [실행 종료](records/process-exit.json)
- [누적 호출 원장](records/usage.jsonl): 241회, 점유 $24.029732. 토큰 추정 $1.149732 + 미확정 22요청 예약 $22.88. 실제 청구액 미확정. 이번 요청 추정 $0.08466675, N6 추가 API 0회.
- [실행 승인](records/user-execution-approval.json), [N5 직접 확인](records/n5-user-response.json), [환경·코드 해시](records/runtime.json), [원시 실행 결과](records/GS-03.json)

이전 별도 계열의 비용은 summary.json의 distinct_other_series에 분리되어 있습니다. 서비스 설정·기존 Baseline·중단 회차·최초 채점은 변경하지 않았습니다. ZIP·HTML은 로컬 보조 자료로 보존합니다. 이 폴더의 표와 이미지로 바로 검수할 수 있습니다.

[원본 복사 해시](source-copy-hashes.json) · [공유 자료 검증](share-validation.json). GitHub 저장소 읽기 권한이 있으면 링크를 열 수 있습니다. PM 계정의 실제 열람 여부는 PM 확인이 필요합니다.
