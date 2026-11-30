# PM 검수 반영·재집계 (2026-11-30)

[PM 원문](https://github.com/ai-pixlate/server/pull/161#issuecomment-7258842251)의 변경을 두 체크포인트에 동일하게 적용했습니다. **재집계 결과의 PM 재확인 대기이며 formal_complete=false**입니다. 공식 Baseline에 합산하지 않습니다.

| 항목 | 반영 후 |
|---|---|
| H02·H03 각각 | A 3·B 7·C 7, 측정 17장·미생성 1장 |
| H04 각각 | 51/67 (76.12%), 실패 16·적용 제외 11 |
| 품질 결함 | 26개: critical 8·major 16·minor 2 |

**A 3장 중 003·007은 글자가 없는 이미지이며, 번역이 포함된 A는 017 한 장입니다.** 007 국소 복원 결함은 minor 유지입니다.

- 002-REF-001 제품명: 보존으로 변경하고 layout 연결 해제
- 014-REF-002 저자극 테스트: 의미 오류로 실패, hypoallergenic 결함과 양방향 연결
- 002-REF-013: 실패 유지, accuracy=false 및 신규 수치 OCR 결함 연결. 기존 겹침 연결 유지
- 신규 결함: 002의 9.9→9.99 OCR critical, 005·014의 b.clinix 브랜드 번역 major 각 1개. 등급 변화 없음
- 016 원인: OCR(원본 경계에서 잘린 글자). 017 block232가 같은 글자의 아래쪽 절반임을 기록. 수동 제외·미생성과 15블록 경고 유지

[H02·H03](h02-h03-review-table.md) · [H04 항목별 표](h04-review-table.md) · [결함 목록](defects.md) · [집계](summary.json) · [검수 이력](review-history.json) · [실행 이슈](execution-issues-reviewed.json) · [검증](validation.json)

기존 evaluation 폴더와 최초 표는 변경하지 않았습니다. JSONL·CSV는 이 폴더의 reviewed 파일로 별도 제공합니다. `python apply_review.py`는 보존된 최초 자료에 명시적 PM 변경만 적용하는 비과금 재집계이며, 모델 호출·추가 시각 채점은 없습니다.

## 평가 밖 후속 확인

- 현재 적재 용어집에 「루틴 → Rutin, 강제」가 있는지 콩·쌀 부분 매칭 건과 함께 별도 확인 요청. 018 text_block259는 최종에서 가려 보이지 않아 이번 결함에 추가하지 않음.
- 상품 브랜드 영문 표기가 번역 입력에 고정 공급되는지 제품 경로 별도 확인 요청. 이번에는 조사·설정 수정하지 않음.

PM께서는 두 H04 판정 교환, 002 수치 오류의 추가 연결, 신규 결함 3개 및 위 재집계를 재확인해 주세요. 최초 판정은 보존했으며 최종 확정·병합은 하지 않았습니다.
