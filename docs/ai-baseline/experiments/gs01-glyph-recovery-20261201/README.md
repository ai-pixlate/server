# GS-01 글리프 렌더링 복구 실험

**오프라인 복구 실험 · 실제 N6 작업 성공 아님 · 3차 공식 평가 결과와 별개**

실험일: 2026-12-01. 이 문서는 완료된 실험의 보존 기록이며 새 실행이나 제품 수정이 아니다. 기존 1~3차 공식 기록과 [3차 PM 검수 PR #180](https://github.com/ai-pixlate/server/pull/180)은 변경하지 않는다. 공식 GS-01 최종 이미지 수는 **0장**으로 유지한다. 이 실험 이미지·입력 변경·관찰을 H01~H04나 TQ·OP 집계에 합산하지 않는다.

## 결과

실험 입력의 block174 텍스트 한 글자를 `a∗ value`에서 `a* value`로 바꾼 뒤 **섹션14의 기존 BE/FE 렌더 함수가 성공**했다. 보존된 정상 N6 렌더 섹션23개와 복구 섹션1개를 원본별로 세로 합성해 **1000×37665px PNG 1장**을 생성했다.

- [실험용 최종 PNG — 전체 해상도](output/GS-01-IMG-002-EXPERIMENTAL.png)
- [검수 화면·잔존 문제](review.md) / [24개 섹션 순서표](output/section-order-contact.jpg)
- [실험 결과 원본 JSON](result.json) / [실험 당시 검증 JSON](validation.json) / [게시용 검증](publication-validation.json)

| 확인 항목 | 관찰 결과 |
|---|---|
| 원본 입력 재현 | block174 `glyph-fallback` 동일 오류 재현 |
| 실험 입력 변경 | text 한 필드의 U+2217 한 글자 → U+002A |
| 복구 섹션 | section14, 1000×1147px 렌더 성공 |
| 최종 산출물 | GS-01-IMG-002 실험용 PNG 1장, 1000×37665px |
| 재사용 | 기존 정상 섹션23개 바이트 동일, 재렌더 없음 |
| 합성 | 24개 섹션 고유 ID·순서1~24·offset 일치, 각 합성 영역 픽셀 동일 |
| 제외 원본 | GS-01-IMG-001은 동결 기준상 전체 제외, 생성하지 않음 |
| 품질 한계 | 섹션14의13개 블록 모두 overflow=true; 겹침·저대비·줄바꿈 등 잔존 |
| 실제 N6 | 작업 실행·DB 채택·저장·다운로드 API 검증 안 함 |

## 원인과 증거 연결

1. [원본 섹션14](inputs/section14-original.png)의 그래프 축 라벨은 `a* value`다. OCR의 `reg_0018`이 `a∗ value`로 읽었고, `source_lines`·`source_ko`·`trans_1`에 유지됐다. [단계별 원문 추적](evidence/asterisk-stage-trace.json), [블록174 포함 입력](inputs/section14-blocks.json)을 연결한다. 번역 단계에서 새로 유입된 문자라고 단정하지 않는다.
2. `∗`는 **U+2217 ASTERISK OPERATOR**, `*`는 **U+002A ASTERISK**다. Unicode NFKC도 U+2217을 그대로 둔다. 이번 처리는 일반 정규화가 아니라 **원본 축 라벨에 근거한 문맥 한정 대체**다. 수식의 연산자 등을 전역 치환하자는 결론이 아니다.
3. 고정 Pretendard-Regular WOFF2 바이트를 별도 FontFace로 직접 로드한 [지원 여부 진단](evidence/pinned-font-audit.json)에서 U+2217은 **Cambria Math 대체**, U+002A는 **Pretendard-Regular 웹폰트**로 표시됐다. WOFF2 SHA-256은 `fad853f7f47c6c8b103171e7193fa095708cdcd70850a71d93aa5379e8a61d63`이다. 이 진단용 대체 폰트를 결과 이미지에 허용한 것이 아니다.
4. FE `isFallbackGlyph`는 100px·동일 weight에서 언어와 generic font를 달리한 Canvas 글리프 측정 서명을 비교한다. 서명이 여러 개면 fallback으로 보고 `ok=false, reason=glyph-fallback`을 반환한다. BE는 `RenderUnavailable`로 처리한다. 지정 폰트 바깥의 글꼴로 임의 촬영하지 않는 기존 거절 조건이다.
5. 공식 실패 코드는 N5 `PREVIEW_UNEXPECTED`(task161), N6 `RENDER_UNEXPECTED`(task174)다. 내부 상세는 `measurer-failed blockId 174 glyph-fallback: "Pretendard" 400 에 없는 글자 1개: ∗`다. [실패 원장 사본](evidence/official-failures.json)에 원래 입력 manifest·오류·시도 정보를 보존한다.

코드 근거는 변경하지 않은 고정 버전에서 참조한다.

- [BE html_render.py — 폰트 고정·거절 처리](https://github.com/ai-pixlate/server/blob/a356811e9a34cf2b8171055f213089fab3866937/app/html_render.py)
- [BE final.py — 원본별 섹션 정렬·세로 합성](https://github.com/ai-pixlate/server/blob/a356811e9a34cf2b8171055f213089fab3866937/app/flows/final.py)
- FE `6728468a45ec798a7a51d73f935521e332b92792`, `lib/n5/typeset-measurement.ts`: `isFallbackGlyph`(258행), `glyph-fallback` 반환(358행). 파일 위치와 SHA는 재현 기준이며 이 PR에서 FE 코드를 수정하지 않았다.

## 실험 조건과 최소 변경

| 항목 | 조건 |
|---|---|
| Server / Client | `a356811e9a34cf2b8171055f213089fab3866937` / `6728468a45ec798a7a51d73f935521e332b92792` |
| rendererId | `html-typeset/1+chromium-159.0.8154.6` |
| bundleId | `fe-6728468a45ec798a7a51d73f935521e332b92792` |
| 독립 실행 | FE 빌드 사본·전용 로컬 포트33124·별도 토큰·별도 출력 경로. 공식 DB 연결 없음 |
| 입력 대조 | 공식 manifest의 블록 revision·style hash·번역 hash, 배경 hash·style defaults 일치 검증 |
| 수정 | 실험용 RenderBlockInput의 block174.text 한 글자만 변경. 공식 source_ko/trans_1/DB/manifest 무변경 |
| 유지 | 폰트·글자 크기·배율·좌표·배경·나머지 번역·FE 측정 및 거절 조건 |
| 조립 | N6의 source_image_id·section_order 정렬 및 세로 배치 방식을 참고한 DB 밖 오프라인 합성 |
| 종료 | 실험 Chromium 종료 및 전용 FE 프로세스 종료. 모델 키 제거·추가 유료 호출0 |

[원래 렌더 입력](inputs/original-render-blocks.json)과 [실험 입력](inputs/experimental-render-blocks.json)을 직접 비교할 수 있다. 차이는 block174.text 한 글자뿐이다. [고정 최종 manifest 사본](inputs/official-final-manifest.json)은 변경하지 않았다.

렌더 때의 브라우저 관찰에서는 시스템의 Pretendard가 선택됐다([실제 플랫폼 폰트 진단](evidence/font-platform-probe.json)). 고정 WOFF2 파일의 지원 여부를 별도 직접 로딩으로 교차 확인했다. 파일 해시만으로 모든 환경에서 같은 시스템 폰트 선택을 보장하는 것은 아니다.

## 검증과 해석 한계

- 24개 포함 섹션은 ID 중복·누락 없이 `section_order=1..24`로 정렬된다. 합성 y는 공식 포함 섹션의 top_offset과 일치한다. [배치 원장](output/section-layout.json).
- 정상23개 입력은 [adopted 산출물 목록](evidence/preserved-section-index.json)의 SHA-256과 동일하다. 합성 이미지의24개 영역은 각각 입력 이미지의 RGB 픽셀과 동일하다. 새 리사이즈나 재조판을 하지 않았다.
- 실험 당시 공식·PM 자료5019개 파일의 해시 변경0, 고정 BE/FE tracked 변경0을 확인했다. `validation.json`의 `commits_created=0` 등은 **실험 당시 상태**다. 이 보존 문서 PR의 커밋 유무를 뜻하지 않는다.
- **이미지 생성은 품질 정상화가 아니다.** section14의13개 블록(162~174)에 넘침 신호가 있고, 그래프 라벨 중첩·6.78% 저대비·축 영역 침범·`a* value` 두 줄 배치·상단 별표 잔상이 남는다. 정상23개에도 기존 결함이 유지된다. [시각 검수](review.md).
- N6 워커의 lease·재시도·입력 지문 재계산·adopted 결과 채택·DB 저장·파일 다운로드 성공을 검증하지 않았다. 공식 결과를 회복 성공으로 덮어쓰지 않는다.
- OCR/번역 전체 재실행, 모델 추가 호출, 공식 품질 채점, PM 검수 의견 변경은 없었다.

## 향후 정식 수정·회귀 검증

아래는 제안이며 제품 적용·계약 확정·회귀 완료가 아니다.

1. 현재 논의하는 후속 개선 방향은 **미지원 개별 글리프에 한해 폰트 폴백을 허용**하는 것이다. **glyph-fallback 검사 전체 해제와 구분**하며, 지원되는 글리프는 기존 폰트를 유지한다. 폴백 대상·허용 폰트·측정과 렌더의 일치 기준은 정식 수정 전에 구체화하고 검증한다. 이번 실험의 U+2217 → U+002A 대체는 축 라벨 문맥에 한정된 복구 근거이며, 폰트 폴백 허용의 구현·검증 결과가 아니다. 실제 수식의 U+2217을 포함해 원문 의미를 보존하고 임의 전역 치환을 피한다.
2. 정식 입력 변경 시 revision·trans hash·section fingerprint를 정상 경로로 갱신하여 과거 manifest와 새 입력을 혼합하지 않는지 확인한다. 정상23개 섹션의 지문이 같을 때만 재사용되는지 검증한다.
3. 원본 U+2217 실패, 문맥 승인된 U+002A 성공, 수식 연산자·다른 미지원 문자·폰트400/600·고정 WOFF2/시스템 폰트 차이를 포함한 회귀 사례를 준비한다.
4. N6 단일 섹션 실패 후 정상 섹션 보존, 실패 섹션만 재처리, 원본별24개 합성, 채택·DB 저장·다운로드까지 독립 DB에서 검증한다. 이 실험 결과를 통합 성공의 대체 증거로 사용하지 않는다.
5. 겹침·저대비·줄바꿈·overflow 및 기존 번역·인페인팅 결함을 별도 품질 문제로 검수한다. 생성 가능 여부와 H 등급을 구분한다.
6. 추후 승인된 정식 수정 버전은 별도 회차로 평가한다. 현재 3차 PM 검수·공식 비용 원장·평가 지표에 소급 반영하지 않는다.

## 보존 범위와 이미지 용량

이미지는 기존 바이트 그대로7개를 포함한다. 최종 PNG는18,700,118 bytes(약17.8MiB)로 파일당100MiB보다 작아 전체 해상도를 보존했다. 23개 정상 섹션의 중복 이미지·FE 빌드·node_modules·폰트 자산·가상환경·토큰 파일은 포함하지 않는다. 전체 PNG의 각 영역과 재사용 목록의 해시/배치 기록으로 검수할 수 있으며, 완전한 독립 실행 환경 백업을 제공하는 것은 아니다.

원본 JSON 내부의 로컬 경로는 과거 출처 메타데이터로 보존했다. 이 보고서와 검수 화면의 자료 링크는 저장소 상대 경로다. [보존 출처·바이트 해시](provenance.json)와 [파일 목록](files.md)을 참고한다.
