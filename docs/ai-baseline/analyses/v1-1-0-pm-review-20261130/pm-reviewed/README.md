# PM 검수 반영본

**PM 지적 반영·재집계 재승인 대기. 공식 확정 아님.**

[PM 원문](https://github.com/ai-pixlate/server/pull/176#issuecomment-7278187844) · [상세 판정 및 이미지](review.md) · [집계 JSON](aggregates.json) · [Codex 최초본](../review.md)

| 항목 | Codex 최초 | PM 지적 반영 |
|---|---|---|
| H02 | A1·B3·C7 | 동일, 측정 11·no_output 1·전체 제외 2 |
| H04 machine_snapshot | 70/81, 86.42% | **69/81, 85.19%** — 실패 12·no_output 2·평가 가능률 81/83, 97.59% |
| H02 측정 원본 결함 | 20(critical 11·major 9) | **26(critical 11·major 13·minor 2)** |
| GS-02_006 진단 | Codex 관찰 major 2 | 기존 major 2 + PM 판독 실패 critical 1, 모두 H02 미집계 |

GS-02_006-REF-001의 판독만 실패로 변경했습니다. GS-02_011-REF-001·004와 GS-02_009-REF-007은 실패 유지, GS-02_007-REF-002는 보존 유지입니다.

추가 결함 6건, GS-02_008 d02의 section 18 시험 띠(y=1840~2419) 정정, GS-02_006 기존 진단 2건 표시를 반영했습니다. GS-02_008의 반복 pm_note는 반영본에서 제거하고 REF-004에만 **Codex 최초 관찰**로 연결했습니다. 원본 원장은 수정하지 않았습니다.

## 집계 근거

- [H04 원장](h04.jsonl): R1 GS-02 machine_snapshot만 별도 파생. measured 상태이며 accurate와 readable이 모두 참인 사실 수 / measured 사실 수. no_output 2개는 분모에서 제외하고 별도 표시합니다.
- [H02 결함 원장](h02-defects.jsonl): 정상 측정 원본 11장만 집계. critical이 있으면 C, 없고 major가 있으면 B, 둘 다 없으면 A. [동결 평가 명세](../evidence/session/artifacts/protocol-evaluation.md), [동결 집계 명세](../evidence/session/artifacts/protocol-aggregation.md)를 적용했습니다.
- [GS-02_006 진단](gs02-006-diagnostics.jsonl)은 H02 집계에서 제외합니다. 이 원본은 부분 미리보기뿐이며 no_output을 유지합니다.
- [재집계 코드](verify.py)는 저장 원장만 읽고 집계·원본 해시·변경 범위를 검증합니다. 모델·제품 실행이 없습니다.

## 범위 및 마감

PM은 미측정 2개 처리, N4 중단본(R1 GS-03·R2 GS-02/03)의 참고 전용 보존, R1 기준·R2 반복 구분에 동의했습니다. 반복 실측 및 3차 회차는 진행하지 않습니다. R2와 참고 결과는 새로 채점하거나 합산하지 않았습니다.

미측정 사유와 1차 비교 한계는 [기존 마감 범위](../review.md#review3)를 유지합니다. H03·최종 H04는 최종본 부재로 점수 없음, H05 범위 제외. TQ의 보류·미측정 상태를 유지하며 추가 모델 평가를 하지 않습니다. H01·OP01 관찰값 외 단순 개선율을 계산하지 않습니다. 비용은 추정·예약·점유를 실제 청구액과 구분합니다.

[PR 밖 후속 확인](follow-up.md)은 이 PR의 승인 조건과 구분합니다.
