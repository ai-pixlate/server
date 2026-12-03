# GS-01 복구 실험 시각 검수

[실험 보고서](README.md) · **실험용 / 공식 결과 아님 / 실제 N6 성공 아님**

[최종 PNG 전체 해상도](output/GS-01-IMG-002-EXPERIMENTAL.png) · [축소본](output/GS-01-IMG-002-EXPERIMENTAL-preview.jpg)

## 원본과 복구 섹션

원본의 `a* value` 축 라벨을 근거로 실험 입력의 별표 한 글자만 바꿨다. 원본 배경·기타 글자를 수정하거나 폰트를 교체하지 않았다.

| 원본 섹션14 | 복구 렌더 |
|---|---|
| [원본 전체 크기](inputs/section14-original.png) | [복구 전체 크기](output/section14-ascii-asterisk.png) |

![원본 section14](inputs/section14-original.png)

![복구 section14 — 실험용](output/section14-ascii-asterisk.png)

## 잔존 이상

- 사용 전/직후 그래프 라벨이 서로 겹친다.
- 6.78% cooling effect가 저대비이며 축 레이블 영역으로 침범한다.
- `a* value`는 두 줄로 배치된다. 글리프 오류 해소가 정상 한 줄 조판을 의미하지 않는다.
- 상단 별표 잔상과 기존 번역 표현 등 미수정 문제가 있다.
- 측정 대상 블록162~174의13개 모두 overflow=true다. 성공/실패와 넘침 신호는 별개다.

이는 실험 관찰이며 새 공식 H 점수·결함 확정으로 승격하지 않는다.

## 앞뒤 연결부

아래는 합성 이미지의 섹션14와 앞뒤200px를 자른 검수용 사본이다. 합성 영역의 입력 픽셀 일치 검증과 함께 순서·연결부를 확인했다.

![복구 섹션 앞뒤 연결부](output/section14-with-seams.png)

## 전체24개 섹션 순서

정상23개는 재조판하지 않았다. 기존 글자 겹침·잘림을 포함해 그대로 재사용했다. 축소 순서표만으로 작은 글씨의 품질을 합격 판정하지 않는다.

![24개 섹션 순서표 — 실험용](output/section-order-contact.jpg)
