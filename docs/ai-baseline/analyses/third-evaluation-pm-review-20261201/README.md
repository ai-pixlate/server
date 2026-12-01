# 3차 공식 평가 — PM 검수 초안

**PM 검수 대기 · 공식 점수 미확정 · Draft PR · 병합 금지**

3차 공식 실측 `third-develop-gs-v1-20261201-01`의 STEP 4 AI 최초 판정을 보존한 검수 자료입니다. 기존 [1차 #155](https://github.com/ai-pixlate/server/pull/155)·[2차 #176](https://github.com/ai-pixlate/server/pull/176)처럼 PM 이견과 후속 반영본은 별도로 기록합니다. 현재 PM 승인 기록은 0건입니다.

- Server: `a356811e9a34cf2b8171055f213089fab3866937`
- Client: `6728468a45ec798a7a51d73f935521e332b92792`
- 평가셋: GS-01~03 원본34장, 동결339개. 기존 H·TQ·OP 기준 유지.
- 이 PR은 3차 자료만 포함합니다. **GS-01 별도 복구 실험·향후4차 평가를 혼합하지 않습니다.**

## PM 요청 범위

1. 아래 34장 색인에서 H02(N5)·H03(N6) 등급, critical/major 결함과 A등급 표본을 확인해 주세요. A 후보는 GS-02_012·GS-03_003·GS-03_017입니다. 선택한 표본과 실제 검수 범위를 회신해 주세요.
2. [H04 불확실13건](H04-uncertain.md) 및 각 원본의 사실별 판정·가독성·근거를 확인해 주세요.
3. [K01~K09](K01-K09.md)와 [결함 초안71개](defects.md)의 타당성·심각도(critical/major/minor)를 확인해 주세요.
4. [GS-01 미생성 / GS-03 재실행·번역 실패16건](exceptions.md) 등 예외 처리가 적절한지 확인해 주세요.

검수 제한 시간은 없습니다. 항목 ID·체크포인트·승인/수정 필요/판단 보류·변경값·근거·검수자/일자를 PR 댓글에 남겨 주세요. 최초 기록은 덮어쓰지 않습니다. [빈 응답 양식](evidence/step4/PM-response-template.json)은 참고용이며 작성 완료 기록이 아닙니다.

## 지표 초안

| 지표 | 결과 | 예외·확정 상태 |
| --- | --- | --- |
| H01 | 30/31(96.77%) | 자동 생성 여부 집계. 원본34 중 비적용3. GS-01 0/1, GS-02 12/12, GS-03 18/18. |
| H02 / H03 | 각 A3 / B13 / C14 | 각 평가 가능30 · no_output1 · 비적용3. AI 초안, PM 대기. |
| H04 N5 | 135/162(83.33%) | 적용178: 보존135·실패27·no_output3·불확실13. 비적용21. 평가 가능률162/178(91.01%). |
| H04 N6 | 115/137(83.94%) | 적용178: 보존115·실패22·no_output28·불확실13. 비적용21. 평가 가능률137/178(76.97%). |
| TQ01 | 미산출 | 105개 고정 입력 중98개 대응. 분모 축소·과거 결과 복사 없음. |
| TQ03 | 686건 대상 검증, 미실행 | 추가 평가 실행 승인 대기. 3차 점수 없음. |
| TQ02/04 | 기존 보류 유지 | TQ05/06도 미측정. |
| OP 요약 | API488회 · 예산 점유$44.14741775 | 추정$2.54741775 + 미확정40건 예약$41.60. 실제 청구 미확정. |

미생성을 품질0점/C등급으로, 불확실을 실패로 대체하지 않았습니다. H04는 정확성 AND 실제 이미지 가독성입니다. GS-03 승인 재실행 결과를 원본당1회 집계하며 최초 DNS 실패의 요청·비용·시간은 보존합니다. 최초 시도만의 H01은12/31(38.71%)입니다.

## 이미지별 검수 색인

모든 이미지·대조 자료는 이 PR의 GitHub 파일 링크로 열 수 있습니다. 로컬 경로 없이 검수할 수 있습니다. 긴 이미지는 파일 페이지의 Raw/Download에서 원본 크기로 확인하세요.

| 원본 | H02 AI | H03 AI | 검수 자료 | N6 최종 |
| --- | --- | --- | --- | --- |
| GS-01-IMG-001 | 비적용 | 비적용 | [등급·사실·원본/N5/N6](review/GS-01-IMG-001.md) | 없음 |
| GS-01-IMG-002 | 산출물 없음 | 산출물 없음 | [등급·사실·원본/N5/N6](review/GS-01-IMG-002.md) | 없음 |
| GS-02-IMG-001 | 비적용 | 비적용 | [등급·사실·원본/N5/N6](review/GS-02-IMG-001.md) | 없음 |
| GS-02-IMG-002 | 비적용 | 비적용 | [등급·사실·원본/N5/N6](review/GS-02-IMG-002.md) | 없음 |
| GS-02-IMG-003 | C | C | [등급·사실·원본/N5/N6](review/GS-02-IMG-003.md) | [최종 PNG](images/finals/GS-02-IMG-003.png) |
| GS-02-IMG-004 | B | B | [등급·사실·원본/N5/N6](review/GS-02-IMG-004.md) | [최종 PNG](images/finals/GS-02-IMG-004.png) |
| GS-02-IMG-005 | C | C | [등급·사실·원본/N5/N6](review/GS-02-IMG-005.md) | [최종 PNG](images/finals/GS-02-IMG-005.png) |
| GS-02-IMG-006 | B | B | [등급·사실·원본/N5/N6](review/GS-02-IMG-006.md) | [최종 PNG](images/finals/GS-02-IMG-006.png) |
| GS-02-IMG-007 | C | C | [등급·사실·원본/N5/N6](review/GS-02-IMG-007.md) | [최종 PNG](images/finals/GS-02-IMG-007.png) |
| GS-02-IMG-008 | C | C | [등급·사실·원본/N5/N6](review/GS-02-IMG-008.md) | [최종 PNG](images/finals/GS-02-IMG-008.png) |
| GS-02-IMG-009 | C | C | [등급·사실·원본/N5/N6](review/GS-02-IMG-009.md) | [최종 PNG](images/finals/GS-02-IMG-009.png) |
| GS-02-IMG-010 | B | B | [등급·사실·원본/N5/N6](review/GS-02-IMG-010.md) | [최종 PNG](images/finals/GS-02-IMG-010.png) |
| GS-02-IMG-011 | B | B | [등급·사실·원본/N5/N6](review/GS-02-IMG-011.md) | [최종 PNG](images/finals/GS-02-IMG-011.png) |
| GS-02-IMG-012 | A | A | [등급·사실·원본/N5/N6](review/GS-02-IMG-012.md) | [최종 PNG](images/finals/GS-02-IMG-012.png) |
| GS-02-IMG-013 | C | C | [등급·사실·원본/N5/N6](review/GS-02-IMG-013.md) | [최종 PNG](images/finals/GS-02-IMG-013.png) |
| GS-02-IMG-014 | C | C | [등급·사실·원본/N5/N6](review/GS-02-IMG-014.md) | [최종 PNG](images/finals/GS-02-IMG-014.png) |
| GS-03-IMG-001 | B | B | [등급·사실·원본/N5/N6](review/GS-03-IMG-001.md) | [최종 PNG](images/finals/GS-03-IMG-001.png) |
| GS-03-IMG-002 | C | C | [등급·사실·원본/N5/N6](review/GS-03-IMG-002.md) | [최종 PNG](images/finals/GS-03-IMG-002.png) |
| GS-03-IMG-003 | A | A | [등급·사실·원본/N5/N6](review/GS-03-IMG-003.md) | [최종 PNG](images/finals/GS-03-IMG-003.png) |
| GS-03-IMG-004 | B | B | [등급·사실·원본/N5/N6](review/GS-03-IMG-004.md) | [최종 PNG](images/finals/GS-03-IMG-004.png) |
| GS-03-IMG-005 | C | C | [등급·사실·원본/N5/N6](review/GS-03-IMG-005.md) | [최종 PNG](images/finals/GS-03-IMG-005.png) |
| GS-03-IMG-006 | C | C | [등급·사실·원본/N5/N6](review/GS-03-IMG-006.md) | [최종 PNG](images/finals/GS-03-IMG-006.png) |
| GS-03-IMG-007 | B | B | [등급·사실·원본/N5/N6](review/GS-03-IMG-007.md) | [최종 PNG](images/finals/GS-03-IMG-007.png) |
| GS-03-IMG-008 | C | C | [등급·사실·원본/N5/N6](review/GS-03-IMG-008.md) | [최종 PNG](images/finals/GS-03-IMG-008.png) |
| GS-03-IMG-009 | B | B | [등급·사실·원본/N5/N6](review/GS-03-IMG-009.md) | [최종 PNG](images/finals/GS-03-IMG-009.png) |
| GS-03-IMG-010 | C | C | [등급·사실·원본/N5/N6](review/GS-03-IMG-010.md) | [최종 PNG](images/finals/GS-03-IMG-010.png) |
| GS-03-IMG-011 | B | B | [등급·사실·원본/N5/N6](review/GS-03-IMG-011.md) | [최종 PNG](images/finals/GS-03-IMG-011.png) |
| GS-03-IMG-012 | B | B | [등급·사실·원본/N5/N6](review/GS-03-IMG-012.md) | [최종 PNG](images/finals/GS-03-IMG-012.png) |
| GS-03-IMG-013 | B | B | [등급·사실·원본/N5/N6](review/GS-03-IMG-013.md) | [최종 PNG](images/finals/GS-03-IMG-013.png) |
| GS-03-IMG-014 | C | C | [등급·사실·원본/N5/N6](review/GS-03-IMG-014.md) | [최종 PNG](images/finals/GS-03-IMG-014.png) |
| GS-03-IMG-015 | B | B | [등급·사실·원본/N5/N6](review/GS-03-IMG-015.md) | [최종 PNG](images/finals/GS-03-IMG-015.png) |
| GS-03-IMG-016 | B | B | [등급·사실·원본/N5/N6](review/GS-03-IMG-016.md) | [최종 PNG](images/finals/GS-03-IMG-016.png) |
| GS-03-IMG-017 | A | A | [등급·사실·원본/N5/N6](review/GS-03-IMG-017.md) | [최종 PNG](images/finals/GS-03-IMG-017.png) |
| GS-03-IMG-018 | C | C | [등급·사실·원본/N5/N6](review/GS-03-IMG-018.md) | [최종 PNG](images/finals/GS-03-IMG-018.png) |

## 근거·보존 범위

- [H·TQ·OP 비교 및 상태](metrics.md) · [무결성 검증](validation.json) · [파일 SHA-256](file-sha256.json)
- 원본34장·섹션 원본112개·N5 미리보기102개·N6 최종30장·대조144개. PNG/JPEG 바이트는 로컬 보존본과 동일합니다.
- [STEP 4 원본 사본](evidence/step4/) · [동결339개 기준 사본](evidence/session/reference_units.jsonl) · [실행 원장](evidence/session/execution.jsonl) · [사용량 원장](evidence/session/usage.jsonl)
- [자료 출처 및 해시](provenance.json)의 로컬 경로와 원본 JSON 내부 경로는 출처 메타데이터입니다. 검수용 문서·이미지 링크는 모두 저장소 상대 경로입니다. 전체 DB/모델/캐시를 업로드한 것이 아니며 원장 모든 중간 artifact를 복제한 아카이브도 아닙니다. 실패·N5 핵심 스냅샷은 포함했습니다.
- 기존 정답·평가 명세·실측 원본·공식 결과·제품 코드는 변경하지 않았습니다. 추가 모델 호출·재실행·PR 병합은 하지 않습니다.
