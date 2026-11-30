# pipeline.md — AI 파이프라인 실행 순서·채택 기술·제약

> 근거: 개발계획 v3.6 · 스키마 계약 문서 v3.5 · PoC 검증 결과 요약 2026-09-17 (별도 PoC 레포, 이 레포 밖)
> 범위: MVP — 원본 규격 유지 · 미국 · 영어. 12월 범위(규격 변경 경로·썸네일·정밀 누끼)는 이 문서에 없다. 규격 변경 경로 가운데 착수한 A+ 템플릿 모듈은 `aplus.md`에 있다.
> 우선순위: 서비스 흐름은 이 문서 → 산출 값·함수 경계는 `contract.md` → 컬럼 타입·제약은 BE 정본 ERD.
> 표기: `확정` 그대로 구현 / `미정` `open-questions.md` 참조 / `BE 확인 필요` BE와 합의 후 구현. 구현 상태(어디까지 구현 · 연결됐는지)는 이 문서에 적지 않는다 — `status.md`.
> 통합 추가 합의: `[통합 Dn]`은 `integration-decisions.md`의 2026-10-06~07 승인 기록.
> 파라미터 값의 정본은 `pipeline/config/default.toml`이고, 이 문서 3절은 키의 의미 · 결정 상태 · 출처만 적는다. 실험 중 값 변경은 문서에 반영하지 않는다. config 파일 경로·프롬프트 디렉터리(`pipeline/prompts/`)는 세 정본에 없는 레포 구조 결정이며 `dev.md` 2절이 소유한다.
> 세부 원문: 단계별 알고리즘 · 검증 · 기록 세부와 단독 개발 당시 이력은 `archive/pipeline-v1-detail.md`에 있다(기본으로 읽지 않음). 구현 세부는 코드와 테스트에서 확인한다.

---

## 1. 실행 순서

```text
① 섹션 분해
→ ② 텍스트 추출
→ ③ 줄·문단 병합 및 역할 분류
→ ③-1 AI 섹션 판정 → 정책 적용
→ [섹션 확인 — 사용자 개입 1]
→ ④ 제품 라벨 판정
→ ⑤ 브랜드 로고 제외
→ ⑥ 인페인팅 / ⑦ 스타일 추출 / ⑧ 로컬라이징 번역 (병렬 가능)
→ ⑨ 조판·렌더
→ [검수 및 레이아웃 조정 — 사용자 개입 2]
→ 저장
```
[계약 1.1] [개발계획 4.3]

- ①~③은 `analyze()` 한 함수가 수행한다. 스타일 추출·섹션 판정·정책 적용·라벨·로고는 별도 단계다. [계약 1.2]
- ④ 이후는 **포함으로 확정된 섹션**에만 수행한다. 제외 섹션에는 ④부터 하류 작업을 생성하지 않는다. [계약 1.1, 1.4]
- ⑥⑦⑧은 두 제외 판정(④⑤)이 끝난 뒤 남은 대상에 대해서만, 입력이 준비되면 병렬 실행할 수 있다. [개발계획 2.1] [계약 1.1]
- 앞 단계 산출물이 다음 단계 입력이다. [PoC 0장]

### 1.1 BE 통합 서비스 전이

PM 최종 회신과 BE·AI 기술 합의를 적용한다. 단독 단계 성공과 화면 진행 가능은 다르다. [통합 D9]

| 서비스 경계 | 통합 규칙 | 출처 |
|---|---|---|
| 초기 분석 → N3 | 분해 실패는 원본 전체 대체 섹션. 현지 AI 실패는 제외/판정 실패, 현지 조회 실패는 제외 없음/미검사 안내 후 진행. 규제/공통 묶음 실패 및 기초 산출물 생성 불가는 N2 재시도·오류 | [통합 D9] |
| N3 → N4 | 포함 섹션 없으면 거절. 대표·최초 작업만 생성. 되살린 판정 실패 섹션은 재판정 없이 진행 | [통합 D1] [통합 D9] |
| ④→⑤→⑥⑦⑧ | 유효한 라벨·로고 판정 뒤 include/is_excluded false만 하류 병렬 생성. `is_excluded`는 3값 OR 생성식(#63)을 따른다 | [통합 D1] |
| N4 → N5 | 인페인트 실패 원본 배경, 스타일 실패 역할 기본값, 미리보기 실패 원본 표시를 적용. 번역 일부 실패는 빈 칸·직접 입력. 복합 실패도 같은 규칙으로 진행 | [통합 D9] |
| 번역 전체 실패 | 대상이 있는데 성공 0건이면 N4 자동 재시도·오류·재시도/중단. 대상 없음의 정상 생략과 구분 | [통합 D9] |
| 번역 직후 검사 | 자동 번역 채택 뒤 번역문 검사는 N4에서 끝난 뒤 N5로 넘어간다. 재시도 후에도 최종 실패면 N4 오류로 막지 않고 「⚠ 검사하지 못했습니다」와 함께 N5로 진행. 문구 2차 첫 활성화의 규칙 검사 연결·검증은 필수다(`contract.md` 5.1.1, [BE–AI §3.5]). LLM 판정의 BE 연결은 12월 최종 통합에서 한다(`contract.md` 5.3) | [통합 D12] [사용자 결정 2026-10-22] [BE 회신 2026-11-30 PR #168 issuecomment-7270936024] |
| N5 수정 후 검사 | N5에서 실행. 검사 중에는 확정 버튼 비활성 · 서버 확정 거절. 2차 규칙 검사 최종 실패는 안내 후 별도 확인 없이 진행(서버 연결 대기); 번역 실패 경고 확인과 구분 | [통합 D12] |
| N5 → N6 | 2차 확인 대상은 포함 섹션의 번역 실패 경고. 규칙 검사 상태와 응답은 `be-handoff.md` 8.10. 최종 렌더 성공 후 저장·완료, 내보내기 일부 실패는 성공분 제공 | [통합 D9] |
| 오류 화면 중단 | N2→N1, N4→N3. 입력·버킷 유지. 전체 취소의 콘텐츠 삭제와 구분 | [통합 D9] |

모든 섹션·현지 8항목을 판정하며 패턴은 참고 정보다. 판단은 섹션·항목당 1건, 복수 근거 허용이다. N3 규제 표현 검출, N4/N5 영어 금지 표현 재대조·강제 용어·넘침이 이번 범위다. 문맥별 분리·cultural·규제 의미 추론은 제외한다. [통합 D9]

proceed 전 인페인트는 생성하지 않는다. 빈 문자열 블록은 보존하되 번역·텍스트 조판에서 제외한다. ④⑤의 생략/완료 조합과 현재 실행 유효성은 contract.md 2.4·11장을 따른다. [통합 D1] [통합 D3]

N2 기초 분석 오류의 자동 재시도는 2회다. 하류 횟수/시간으로 일반화하지 않는다. 실패 단계는 실패로 남기고 승인된 대체 입력으로 후속 처리를 연결한다. [통합 D9] 스타일 역할 기본값은 D11 사용자 승인값(`pipeline/data/style_defaults.json`)이며 NULL 항목과 ⑦ 실패에만 쓴다. 적용 규칙은 `contract.md` 11.1. [통합 D11]

## 2. 단계표

코드 경로는 `pipeline/` 기준이다. 전체 구조는 `dev.md` 1절, BE가 부르는 운영 인계 계층(`pipeline/handoff/`)은 `dev.md` 3.2절에 있다. 구현 상태는 이 표에 적지 않는다(`status.md`).

| # | 단계 | 채택 기술 · 조건 | 입력 | 출력 | 결정 | 코드 | 출처 |
|---|---|---|---|---|---|---|---|
| ① | 섹션 분해 | `color_snap_vlm2` — 배경색 전환으로 자르고, 색이 안 바뀌는 긴 구간만 VLM이 경계 선택. 입도 **소제목 단위**. 원본 1장 단위로 실행 | 상세페이지 원본(업로드 순서 = 원본 순서) | 섹션 이미지 + `top_offset` · `height` (`range`는 외부 필드로 추가하지 않음) | 확정 | `stages/section_split.py` | [개발계획 2.1, 6장] [PoC 0장] [통합 D3] |
| ② | 텍스트 추출 | PaddleOCR `PP-OCRv5_server_det` + `korean_PP-OCRv5_mobile_rec` · 전처리 없음. **4,000px 초과 섹션은 OCR 전 임시 분할**(여백 우선 · 없으면 2,000px 띠 300px 겹침). 타일 좌표는 섹션 로컬로 복원, 겹침 중복 정리(7.9절) | ① 섹션 이미지 | 영역 `poly` · `bbox` · `text` · `score` (섹션 로컬) | 확정 | `stages/ocr.py` · `stages/ocr_tile.py` | [개발계획 2.1, 6장] [계약 3.2] |
| ③ | 줄·문단 병합 + 역할 분류 | `heuristic_v2` → `llm_assist`(`gemini-3.8-flash` · `temperature=0`). LLM은 **추가 병합·역할 재판정만**, 분할 금지. 블록 1건 = 문단 1개 | ② 영역 | 블록 + `role` 5종(`title` `body` `caption` `price` `caution`) + `source_lines` + `ocr_confidence` | 확정 | `stages/merge.py` (①~③ 묶음 `analyze.py`) | [개발계획 2.1, 6장] [계약 1.2, 2.1] |
| ③-1 | AI 섹션 판정 | 섹션 이미지 + 블록(+ 필요 시 앞뒤 섹션 텍스트)으로 VLM이 **콘텐츠 항목별 해당 · 애매 · 근거 블록만** 기록. 텍스트 없는 섹션도 이미지 판정 대상. PoC 최선 후보 `sec_adj`(`gemini-3.8-flash` · 앞뒤 섹션 텍스트 동봉). 검사 범위는 모든 섹션 · 현지부적합 8항목 + 규제 표현 검출 1유형(7.3절) | ① 섹션 이미지 + ③ 블록 | `content_findings` | 검사 범위 확정 · 판정 방식 최종 채택 **미정**(`open-questions.md` #5) · 규제 분류 전달 형식 미정(#47) | `stages/judge.py`(개발용) · `handoff/judgment.py` · `matching.py` | [개발계획 2.1, 4.1, 6장] [계약 1.3, 4.1] [설명서 §3 · §4] [통합 D9] |
| ③-1' | 정책 적용 | AI 판정 결과 × 정책 데이터 → 섹션별 유지 · 제외 · 확인 필요를 **로컬 로직**이 계산. 정책 변경만으로 AI 재호출 없음 | ③-1 findings + 정책 데이터 | `section_verdict` | 구조 확정 · **구현 소유자 AI 서버**(사용자 결정 2026-09-28, `open-questions.md` 5절 #6) · 정책 데이터 계약 채택 전(#3 · #7) · 사이트별 게시 정책 가운데 채널 정책 맥락 판정은 AI 단계 착수(`contract.md` 4.7 · #102), 그 밖은 MVP 이후(4절) | `stages/policy.py`(개발용) · `handoff/judgment.py` · `data/policy_rules.json` | [개발계획 2.1, 3장] [계약 1.3, 4.2] [`open-questions.md` 5절 #6] [사용자 결정 2026-11-27] |
| — | 섹션 확인 | 사용자 개입 1. 제외/포함 버킷 제시 · 되살리기/제외하기 · 무조작 통과 시 권고대로. AI 처리 없음 | ③-1' 결과 | `section.bucket` | — | BE | [개발계획 2.1] |
| ④ | 제품 라벨 판정 | `vlm_relation` — `gemini-3.8-flash` + **섹션 이미지 동봉**(긴 변 1024px). "애매하면 라벨" 편향 | ③ 블록 + ① 섹션 이미지 | 블록별 `is_product_label` | 확정 | `stages/label.py` | [개발계획 2.1, 6장] [계약 2.2] [`open-questions.md` #66] |
| ⑤ | 브랜드 로고 제외 | `block_exact` — 블록 전체 텍스트 == 브랜드명(영·한). 정규화 NFKC → 소문자 → 공백·문장부호 제거. 브랜드명은 **상품 메타에서 받음**, 로고 파일 사용 안 함. ④ 라벨 블록은 비교도 건너뜀 | ③ 블록 + ④ 라벨 + `brand.name_ko/name_en` | 블록별 `is_brand_logo` | 확정 | `stages/logo.py` | [개발계획 2.1, 4.2] [계약 2.3] [`open-questions.md` #68] |
| ⑥ | 인페인팅 | LaMa(iopaint) + `erase_s50` — **신뢰도 0.5 이상 · 텍스트 있는 원시 영역**만 마스크. 마스크 = poly 채움 + 글자 높이 15% 팽창. ④⑤ 보호 영역은 마스크에서 제외하고 팽창이 침범하지 않게 구성. 확대 재시도 없음 | ① 섹션 이미지 + ② 영역 `score` + ④⑤ 제외 | 글자 지운 배경 | 확정 | `stages/inpaint.py` · `inpaint_lama.py` · `inpaint_proc.py` · `handoff/gpu.py` | [개발계획 2.1, 6장] [계약 5.2] [`open-questions.md` 2.3절] |
| ⑦ | 스타일 추출 | `otsu_border` — 테두리에 많이 닿는 쪽을 배경으로. 크기 = bbox 높이 × `style.em_ratio`(잠정 적용 · 최종값 미정, #85). 정렬 = 섹션 안 블록 위치로 판정(동료 블록 · 섹션 중앙과 끝 · 중심 일치), 판정 불가는 NULL → 렌더에서 역할별 기본 정렬(2026-11-05, 개발계획 6장 수정 필요 — `open-questions.md` 3절 G). **원본 섹션 이미지** 사용(⑥ 출력 아님). 폰트 패밀리는 추출하지 않고 역할 기반 매핑. 굵기 = 획 두께 ÷ 글자 높이를 재서 견본 굵기 다섯 단계(100 · 300 · 500 · 700 · 900) 중 가장 가까운 것, 잴 수 없으면 NULL → 렌더에서 역할별 기본 굵기(2026-11-26, 개발계획 수정 필요 — `open-questions.md` 3절 H) | ② 영역 + ③ 블록 + ① 섹션 이미지 | 영역별 `font_color` · `bg_color` · `est_font_px`, 블록별 대표값 · `align` · `font_weight`(저장 · 전달은 #101). 측정 style 4키 보존·별도 align_basis 방향 채택, 2차 미리보기 스타일은 계약 6.7, 다른 경로는 #14·#78 [BE–AI §4.1] | 채택 기술 확정 · 환산 비율 잠정(#85) · 정렬 허용 오차 확정(2026-11-05) · 굵기 측정 값 잠정(#101) | `stages/style.py` · 역할 기본값 `handoff/style_defaults.py` | [개발계획 2.1, 4.1, 6장] [`open-questions.md` #76 · #14] [사용자 결정 2026-10-06] [통합 D11] [`open-questions.md` #85] [사용자 결정 2026-10-15] [사용자 결정 2026-11-05] [`open-questions.md` #101] [사용자 결정 2026-11-26] |
| ⑧ | 로컬라이징 번역 | `gemini-3.8-flash` + **RAG 용어집** — 용어는 BE가 이번 대상 블록 원문에서 선별해 공급한다(AI가 검색하지 않음). 원본 세로 순서·블록 문맥 유지. 강제/참고 용어 구분. 번역 후 규제 표현·강제 용어 적용 여부는 번역과 분리된 검사(규칙 검사 + 독립 LLM 규제 판정, 7.8절)가 확인한다. [통합 D12] **자동 축약 없음**. 프롬프트는 RAG 구축 후 기술검증 | ③ 블록 − ④ 라벨 − ⑤ 로고 + 용어집 | `trans_1`(번역) + `compliance_flags`(번역 후 검사) | 모델 확정 · 프롬프트 · 규제 표 미정 | `stages/translate.py` · `stages/text_check.py` · `handoff/translation.py` · `glossary.py` | [개발계획 2.1, 6장] [계약 5.1] [통합 D10] |
| ⑨ | 조판·렌더 | FE 공통 HTML/CSS 조판·측정·폰트 적용. BE는 입력 구성·Chromium으로 FE 렌더 호출·결과 채택·저장·API. AI는 ⑥⑦⑧ 산출물·측정 규칙별 기대 사례 및 FE 측정 결과 기반 자동 조정·이미지 경계 판정 함수 제공(연결 상태는 `status.md` ⑨) | ⑥ 배경 + ⑦ 스타일 + ⑧ 번역문 | 번역된 섹션 + `overflow` | FE·BE·AI 역할 분담 | FE 공통 렌더 · BE `app/html_render.py` / `app/render_input.py` · AI `handoff/typeset_adjust.py` / `typeset_boundary.py` / `typeset_geometry.py` | [개발계획 2.2, 4.2] [`contract.md` 6.4·6.7] |

**곁가지 없음** — 제품컷 누끼는 본 파이프라인 단계가 아니며 MVP 제외. [개발계획 4.1] [PoC 0장]

## 3. 실행 파라미터

값의 정본은 코드가 아닌 `pipeline/config/default.toml`이다 [`dev.md` 2절]. 이 표는 키의 **의미 · 결정 상태 · 출처만** 적고 값은 적지 않는다 — 값은 config에서 확인한다. 키는 그 파일의 `표.키`와 같다(`ocr.tile_px` ↔ `[ocr] tile_px`). 사용자가 값을 "확정"하면 config 값과 이 표의 결정 열을 함께 고친다(`README.md` 4.1). 표에 `미정`·`확인 필요`인 키는 config에도 없다. 값이 들어 있던 이전 표와 키별 실측 근거는 `archive/pipeline-v1-detail.md` 3절.

| 단계 | 키 | 의미 · 제약 | 결정 | 출처 |
|---|---|---|---|---|
| ① | `section.granularity` | 의미 섹션 입도(소제목 단위) | — | [PoC 0장] |
| ① | `section.vlm_model` / `section.vlm_temperature` | 긴 구간 경계 선택 모델 · 온도 | 확정(2026-09-21) | [PoC 9장] [`open-questions.md` 5절 #21] |
| ① | `section.vlm_seed` | 실험용. 음수면 보내지 않는다. 재현성 실험(`dev.md` 4절)에서만 `--set` | 실험용 | [`open-questions.md` #26] |
| ① | `section.color_window_px` / `section.color_delta` | 행 배경색 평활 창 · 배경색 전환으로 볼 RGB 거리. 글자 위에 놓인 경계는 여백으로 옮기고 여백이 없으면 기각한다 | `color_delta` 확정 · `color_window_px` 잠정 | [`open-questions.md` 5절 #26] [`open-questions.md` #26] |
| ① | `section.blank_row_std` / `section.bg_row_ratio` | 균일 행(여백) 판정 표준편차 · 전환 후보 양쪽 구간에 필요한 균일 행 비율(사진·표 띠 경계 기각) | `bg_row_ratio` 확정 · `blank_row_std` 잠정 | [`open-questions.md` 5절 #26] [`open-questions.md` #26] |
| ① | `section.min_section_px` | 최소 섹션 높이. 더 짧은 구간을 만드는 경계 중 강도가 약한 쪽을 버린다 | 잠정 | [`open-questions.md` #26] |
| ① | `section.long_section_px` | 색 전환만으로 자른 구간이 이보다 길면 VLM 경계 선택 | 잠정 | [`open-questions.md` #26] |
| ① | `section.snap_radius_px` | VLM 경계에서 여백을 찾는 반경(목적지는 그 여백 구간의 중앙). 반경 안에 없으면 폐기 | 확정 | [`open-questions.md` 5절 #26] |
| ① | `section.vlm_width_px` / `section.vlm_window_px` / `section.vlm_window_overlap_px` | VLM 입력은 폭 기준으로 줄이고 y 눈금 띠를 붙인다. 긴 구간은 겹침 창으로 나눠 호출한다 | 잠정 | [`open-questions.md` #26] |
| ① | `section.prompt_path` | 경계 선택 프롬프트 위치 | 초안 | [`open-questions.md` #26] |
| ② | `ocr.det_model` / `ocr.rec_model` | 검출 · 인식 모델. 한국어 인식은 mobile만 존재 | — | [PoC 1장] |
| ② | `ocr.preprocess` | 전처리 적용 안 함 | — | [PoC 1장] |
| ② | `ocr.split_threshold_px` / `ocr.tile_px` / `ocr.tile_overlap_px` | 임시 분할 기준 높이 · 타일 높이 · 겹침. 여백 우선 · 여백에서 잘라도 겹침 유지(7.9절) | — | [개발계획 2.1] [계약 3.2] [사용자 결정 2026-10-13] |
| ② | `ocr.tile_blank_row_std` / `tile_match_min_v_overlap` / `tile_equiv_min_x_iou` / `tile_edge_touch_px` / `tile_box_jitter_px` / `tile_supplement_margin_px` | 임시 분할 세부 기준 — 균일 행 · 위치 대응 세로 겹침 · 동등 판정 가로 덮음 IoU · 절단선 접촉 거리 · 박스 흔들림 허용 · 보완 crop 여유(7.9절) | 잠정(운영 기준값 미확정) | [`open-questions.md` #31 · #32] [사용자 결정 2026-10-13] |
| ② | `ocr.dedup_min_poly_iou` / `ocr.dedup_max_angle_diff_deg` | OCR 호출 하나 안의 명백한 중복 판정 — 실제 polygon IoU 하한 · 윗변 방향 차 상한(7.9절 "호출별 명백한 중복 제거") | 잠정 구현값(실측 전 · 운영 기본값 미확정) | [`open-questions.md` #40] [사용자 결정 2026-10-27] |
| ② | `ocr.overlap_rec_max_calls` / `overlap_rec_max_group` / `overlap_rec_max_x_overlap` / `overlap_rec_max_angle_deg` / `overlap_rec_max_foreign` / `overlap_rec_max_fragment_digits` | 겹친 검출 재인식 — 섹션별 국소 재인식 호출 상한 · 한쪽 묶음 검출 수 상한 · 부분 겹침 가로 비율 상한 · crop 기울기 상한 · crop 안 묶음 밖 검출 면적 비율 상한 · 접촉 부분 한쪽 끝에서 조각으로 볼 숫자 수 상한(7.9절 "겹친 검출 재인식") | 잠정 구현값(실측 전 · 운영 기본값 미확정) | [`open-questions.md` #32] [사용자 결정 2026-10-27] |
| ③ | `merge.line_gap` / `para_gap` / `h_ratio` / `overlap` / `gutter` | `heuristic_v2` 줄 가로 간격 상한 · 블록 세로 간격 상한 · 높이비 상한 · 블록 가로 겹침 하한 · 줄 병합의 gutter 사용 | — | [PoC 5장] [PoC 5장 · heuristic_v2 코드] |
| ③ | `merge.line_v_overlap` / `line_gap_min` / `para_gap_min` / `left_align_tol` | 줄 세로 겹침 하한 · 줄 가로 간격 하한 · 블록 세로 간격 하한 · 좌정렬 허용 오차. `overlap`과 별개 키 | 잠정 | [PoC 5장 · heuristic_v2 코드] [`open-questions.md` #38] |
| ③ | `merge.gutter_min_px` / `gutter_width_div` | gutter 최소 폭 = max(`gutter_min_px`, 섹션 폭 // `gutter_width_div`) | 잠정 | [PoC 5장 · heuristic_v2 코드] [`open-questions.md` #38] |
| ③ | `merge.title_pct` / `caption_pct` / `title_max_lines` / `caption_max_chars` / `price_max_chars` | 휴리스틱 역할 판정의 높이 백분위와 줄 수·글자 수 상한 | 잠정 | [PoC 5장 · heuristic_v2 코드] [`open-questions.md` #38] |
| ③ | `merge.llm_model` / `merge.llm_temperature` / `merge.llm_split` | `llm_assist` 모델 · 온도. `llm_split`은 분할 금지 고정(false만 허용) | — | [개발계획 6장] |
| ③ | `merge.prompt_path` | `llm_assist` 프롬프트 위치. 상대 경로는 레포 루트 기준 | 초안 v1 | [`dev.md` 2절] [`open-questions.md` #41] |
| ③ | `merge.llm_timeout_s` | `llm_assist` 호출 시간 제한(초). 운영 값은 #37 | 개발용 잠정 | [`open-questions.md` #37, #41] |
| ③ | `merge.xycut` / `merge.fullwidth` / `merge.num_o` | OCR 후처리 스위치(bool). `xycut` = 여백 분리 + 세로 중심 가로줄 정렬, `fullwidth` = 전각 변환, `num_o` = 숫자 속 o/O 교정. 서로 독립이며 모두 끄면 기존 규칙만 돈다(7.1절) | 기능 채택 확정 · 기본값 `xycut` · `num_o` 켬, `fullwidth` 끔(2026-10-26 결정). 운영 적용은 후속 조건(`open-questions.md` #86) | [사용자 결정 2026-10-21] [사용자 결정 2026-10-22] [사용자 결정 2026-10-26] [`open-questions.md` #86] |
| ③ | `merge.xycut_gap_ratio` | 최소 여백 = 이 비율 × 섹션 전체 텍스트 영역 높이 중앙값 | 잠정 | [사용자 결정 2026-10-22] [`open-questions.md` #86] |
| ③ | `merge.line_center_tol` / `merge.line_center_tol_min_px` | 같은 가로줄 허용치 = max(`line_center_tol_min_px`, `line_center_tol` × 후보 영역 텍스트 높이 중앙값) | 잠정 | [사용자 결정 2026-10-22] [`open-questions.md` #86] |
| ③-1 | `judge.llm_model` / `judge.llm_temperature` / `judge.llm_timeout_s` / `judge.prompt_path` | ③-1 판정 모델 · 온도 · 시간 제한 · 프롬프트 위치. 판정 방식 채택(#5)은 미정 | 실험 기준 | [개발계획 6장] [PoC 10-1장] [`open-questions.md` #60] |
| ③-1 | `judge.call_scope` | LLM 호출 섹션 범위 — `all` 전 섹션 / `matched` 매칭 섹션만. 운영 인계는 모든 섹션 판정(`all`)만 허용한다 | 운영 `all` | [`open-questions.md` #60] [계약 1.3] [통합 D9] |
| ③-1 | `judge.image_width_px` | 섹션 이미지를 폭 기준으로 축소해 동봉 | 잠정 | [`open-questions.md` #60] |
| ③-1 | `judge.context_sections` | 같은 원본 안 앞뒤 섹션 텍스트 수(참고 문맥, 근거 지정 불가). 0이면 없음 | 잠정 | [`open-questions.md` #60] [PoC 13장] |
| ③-1 | `judge.match_mode` | 개발용 검출(`stages/judge.py`)의 사전 패턴 매칭 방식. 운영 매칭은 `contract.md` 4.6 | 실험 기준 | [`open-questions.md` #42 · #60] [설명서 §2 · 잠정] |
| ③-1 | `judge.dict_dir` | 개발용 정규화 사전 JSON 위치(실제 값은 git 제외 · 로컬 배치). 운영 사전은 BE 고정 묶음 | 개발용 | [`open-questions.md` #3 · #60] [`dev.md` 5절] [통합 D5] |
| ③-1' | `policy.problem_text_max_chars` | 현지부적합 `problem_text`(근거 블록 텍스트) 길이 상한 | 잠정 | [`open-questions.md` #60] |
| ④ | `label.model` / `label.long_side_px` / `label.bias` | 라벨 판정 모델 · 이미지 긴 변. `bias`는 정의된 값 `label`(애매하면 라벨)만 허용 | — | [개발계획 6장] |
| ④ | `label.temperature` / `label.timeout_s` / `label.prompt_path` | 온도 · 시간 제한 · 프롬프트 위치. 애플리케이션 재시도 없음. 운영값은 #65 | 개발용 기준 | [`open-questions.md` #66] |
| ⑤ | `logo.normalize` | 정규화 단계 목록(계약 2.3 순서). 정규화 결과 빈 문자열은 비교 제외, 이 목록 외 값은 거부(7.5절) | — | [계약 2.3] [`open-questions.md` #68] |
| ⑥ | `inpaint.model` | 인페인팅 모델. `lama`(iopaint)만 허용 | — | [PoC 2장] |
| ⑥ | `inpaint.score_min` / `inpaint.require_text` | **파라미터화 필수.** `erase_all`↔`erase_s50` 차이는 이 필터 한 줄 | — | [개발계획 6장] [PoC 0장] |
| ⑥ | `inpaint.dilate_ratio` / `inpaint.dilate_retry` | 글자 높이 대비 팽창. 확대 재시도 금지(false만 허용) | — | [개발계획 6장] |
| ⑥ | `inpaint.init_timeout_s` / `inpaint.infer_timeout_s` / `inpaint.kill_grace_s` | 모델 전용 자식 프로세스의 초기화 · 섹션 추론 시간 제한과 강제 종료 유예(초). 운영값은 #75 | 실측용 잠정 | [`open-questions.md` #75] [사용자 결정 2026-09-30] |
| ⑦ | `style.method` / `style.em_ratio` / `style.align_section_tolerance` / `style.align_tolerance` | 스타일 추출 방식 · bbox 높이 → em 환산 비율 · 정렬 판정 허용 오차(섹션 폭 비율) · 줄 진단 허용 오차(블록 폭 비율, 이전 규칙 — 판정에 쓰지 않음) | 환산 비율 잠정 적용 · 최종값 미정(#85). 섹션 허용 오차 확정(2026-11-05, 실측 `docs/ai-experiments/2026-11-05_07-style_section-align.md`) | [개발계획 6장] [`open-questions.md` #85] [사용자 결정 2026-10-15] [사용자 결정 2026-11-05] |
| ⑦ | `style.weight_min_glyph_px` / `style.weight_refs` | 굵기 측정 — 글자 높이가 이 값(px) 미만인 줄은 재지 않는다 · 견본 굵기(100 · 300 · 500 · 700 · 900)를 ⑦과 같은 방식으로 잰 값(블록 값에 가장 가까운 굵기를 고른다) | 잠정(2026-11-26, 실측 `docs/ai-experiments/2026-11-26_07-style_weight-measure.md`) | [`open-questions.md` #101] [사용자 결정 2026-11-26] |
| ⑧ | `translate.model` / `translate.glossary` / `translate.prompt_path` | 번역 모델 · 용어 공급 방식(BE가 선별해 공급, `contract.md` 5.1) · 프롬프트 위치. 프롬프트 확정은 #11 기술검증 후 | 모델 확정 · 프롬프트 초안 v1 | [개발계획 6장] [계약 5.1] [통합 D10] [`open-questions.md` #11] |
| ⑧ | `translate.temperature` / `translate.timeout_s` | 섹션 1회 호출 설정. 운영 시간 제한 · 재시도 상한은 BE 실행 정책에서 정하며 이 값을 운영 최댓값으로 쓰지 않는다 | 개발용 잠정 | [통합 D9] [`open-questions.md` #11] |
| ⑧ 검사 | `translation_review.model` / `translation_review.prompt_path` | 번역문 LLM 규제 판정 모델 · 프롬프트 위치 — 번역기와 독립된 호출. 모델은 설정으로 고르며 번역 모델과 같을 필요 없다 | 개발용 잠정 · 프롬프트 초안 v1 | [통합 D12] |
| ⑧ 검사 | `translation_review.temperature` / `translation_review.timeout_s` | 분할 1회 호출 설정. 운영 시간 제한 · 재시도 한도는 BE 실행 정책 | 개발용 잠정 | [통합 D12] |
| ⑧ 검사 | `translation_review.max_input_chars` / `translation_review.max_pairs_per_call` / `translation_review.max_output_tokens` | 분할 상한(입력 코드 포인트 · 쌍 수)과 출력 상한. 문자 수는 토큰 한도를 보장하지 않는다. 출력 상한으로 잘린 응답은 같은 설정 재시도 불가 | `max_pairs_per_call` 확정(사용자 2026-11-19, 큰 섹션 시간 초과로 하향) · 나머지 개발용 잠정 | [통합 D12] [사용자 결정 2026-11-19] |
| ⑧ 검사 | `translation_review.thinking_level` | 모델 사고 단계(default · minimal · low · medium · high). 사고 토큰도 출력 상한에 들어가 답이 잘리는 원인이 된다(실측 2026-11-19). default = 설정 안 함(모델 기본). 사고 토큰 수 상한은 이 모델이 지키지 않아 쓰지 않는다. 설정하면 요청 지문 · 의미 입력 키가 바뀐다 | 확정(사용자 2026-11-19) — 실측 표본에서 low도 사고 0토큰이었다(`docs/ai-experiments/2026-11-19_08-review_explanation-probe.md` 4.8) | [사용자 결정 2026-11-19] |
| A+ 템플릿 | `aplus_label.model` / `aplus_label.long_side_px` / `aplus_label.temperature` / `aplus_label.timeout_s` / `aplus_label.prompt_path` | A+ 템플릿 모듈의 섹션 내용 라벨 호출 설정 — 모델 · 섹션 이미지 긴 변 · 온도 · 상품 1회 호출 시간 제한 · 프롬프트 위치. 이 모듈은 단계표 밖의 개발용 구현이다(`open-questions.md` 2.9절) | 개발용 잠정 | [사용자 결정 2026-11-23] |
| A+ 템플릿 | `aplus_plan.model` / `aplus_plan.long_side_px` / `aplus_plan.temperature` / `aplus_plan.timeout_s` / `aplus_plan.prompt_path` | A+ 템플릿 모듈의 7칸 구성 호출 설정 — 칸별 템플릿 · 블록 · 사진 자리 선택. 키의 뜻은 `aplus_label`과 같다(`open-questions.md` 2.9절 · #94) | 개발용 잠정 | [사용자 결정 2026-11-23] |
| A+ 템플릿 | `aplus_compress.model` / `aplus_compress.temperature` / `aplus_compress.timeout_s` / `aplus_compress.max_retries` / `aplus_compress.over_ratio` / `aplus_compress.prompt_path` | A+ 템플릿 모듈의 압축(2차 번역) 호출 설정 — 모델 · 온도 · 1회 호출 시간 제한 · 채택되지 않은 칸만 다시 묻는 횟수(상품당 호출은 최대 1 + 이 값) · 권장 길이(템플릿 한도)의 몇 배까지 그대로 두는지(그보다 긴 칸만 압축하고 답도 그 길이 이하면 채택) · 프롬프트 위치. 글만 보내므로 이미지 크기 키가 없다(`aplus.md` 4.7 · `open-questions.md` #94) | 개발용 잠정 | [사용자 결정 2026-11-26] |
| A+ 템플릿 | `aplus_cutout.model` / `aplus_cutout.margin_ratio` / `aplus_cutout.alpha_threshold` / `aplus_cutout.edge_shrink_px` / `aplus_cutout.min_fragment_ratio` / `aplus_cutout.pad_ratio` / `aplus_cutout.edge_touch_ratio` | A+ 템플릿 모듈의 이미지 칸 누끼 설정 — 전경 분리 모델 · 자를 자리를 넓히는 비율(가로 · 세로 각각, 양쪽) · 대상으로 보는 알파 하한 · 가장자리를 안쪽으로 줄이는 픽셀 수 · 지울 작은 조각의 넓이 비율(넓혀 자른 조각 대비) · 다시 자른 뒤 두르는 투명 여백 비율(긴 변 대비) · 대상이 자른 자리 가장자리에 닿았다고 표시하는 비율(그 변 길이 대비)(`open-questions.md` #98) | 개발용 잠정 | [사용자 결정 2026-11-24] |
| 공통 | 모델 · 프롬프트 · 용어집 · 정책 버전 | 실행마다 `event_log.payload`에 기록 | — | [계약 9장] |

## 4. 순서를 바꾸면 안 되는 지점

| 제약 | 이유 | 출처 |
|---|---|---|
| ① → ② | 원본을 통째로 OCR에 넣으면 검출기가 긴 변을 4,000px로 줄여 글자가 사라짐(최대 1000×37,665px) | [PoC 0장] |
| ③ → ⑤ | 로고 제외가 블록 텍스트 완전 일치라 병합 결과에 종속. **병합 조건을 바꾸면 로고 대조를 다시 돌린다** | [PoC 0장] [개발계획 6장] |
| ④ → ⑤ | 라벨로 제외된 블록은 로고 비교도 건너뜀 | [개발계획 2.1] |
| ④⑤ → ⑥ | 라벨·로고를 마스크에서 빼지 않으면 제품 패키지 인쇄 글자까지 지워짐 | [PoC 0장] |
| ② → ⑥ | 신뢰도 하한 없이 모든 OCR 박스를 지우면 얼굴·아이콘이 지워짐 | [PoC 0장] |
| ⑦ → ⑨ | 색·크기·정렬이 없으면 번역문을 원본처럼 얹을 수 없음 | [PoC 0장] |
| ③ → ③-1 | 줄 조각이 아닌 문단 단위라야 후기 인용인지 브랜드 설명인지 가름 | [PoC 0장] |
| ③-1 → 섹션 확인 → ④~⑧ | 게시하지 않을 섹션까지 라벨·지우기·번역을 돌리면 비용만 듦 | [PoC 0장] [계약 1.4] |
| ① 섹션 이미지 → ⑦ | 스타일은 ⑥ 출력이 아니라 **원본** 섹션 이미지에서 추출 | [개발계획 2.1] |

## 5. 하류 처리 제외 규칙

- **라벨·로고 제외**: `is_product_label` 또는 `is_brand_logo`가 `true`인 블록/영역은 판정 이후 **번역·인페인팅·스타일 추출·번역 규제 검증·텍스트 레이어 생성을 모두 수행하지 않는다.** 이미 수행한 OCR·병합·섹션 판정 결과와 제외 사유는 보존하고, 최종 이미지에는 원본 영역이 그대로 남는다. 공통 번역도 만들지 않는다. [개발계획 2.1]
- **하류 작업 생성 조건 3개**: 섹션 확인 완료 ∧ `section.bucket = 'include'` ∧ `is_excluded IS FALSE`. `bucket` 기본값만으로 확인 완료를 판단하지 않는다. [계약 2.4]
- **섹션 제외**: 확인 단계에서 상태로만 기록하고 실제 제거·재배치는 렌더에서 수행. 원본 좌표는 바꾸지 않는다. [개발계획 3장] [계약 3.3]
- **되살린 섹션**: 유효한 결과는 재사용, 미실행 하류 단계는 최초 실행. 최초 판정은 `original_verdict`에 보존. [계약 4.2, 9장]
- **로고 처리 범위**: `block_exact`만. 로고 파일 입력·이미지 매칭·매칭 실패 신호·심볼형 로고는 MVP 이후. 불일치를 실패 경고로 다루지 않는다. [개발계획 2.1] [계약 2.3]
- **제품명**: 별도 `role`을 두지 않는다. 제품명/효능 주장 구분은 **미정**. [개발계획 2.1] [계약 2.1]
- **부분 부적합**: MVP는 제외로 판정된 섹션을 통째로 제외하고 부분 가림은 하지 않는다(사용자 결정 2026-09-28). 제외 판정에만 적용하며 모든 규제 검출을 제외로 바꾸지 않는다. [`open-questions.md` 5절 #8]

## 6. 코드에 닿는 설계 원칙

- **좌표는 섹션 로컬**로 관리하고 원본 위치는 `top_offset + y`로 복원. 편집 후 레이아웃 좌표는 원본 `bbox`와 구분한다. 편집 후 영역의 저장(`layout_adjust`, 구 `auto_adjust`)과 적용 박스 해석은 `contract.md` 6.1, 3차 자동 조정은 `open-questions.md` #87을 따른다. 최종 출력 좌표는 원본 위치와 구분하며 제외 반영 output offset을 사용한다(`contract.md` 6.6). [개발계획 3장] [계약 3.1, 6.1] [`contract.md` 6.1·6.6 조판 D-09·P-02]
- **의미 단위 ≠ 처리 단위**: OCR용 임시 분할은 의미 섹션으로 저장하지 않고, 중복 정리 후 원래 섹션 좌표로 통합. 임시 분할선은 출력 절단선이 아니다. [개발계획 3장, 3.1] [계약 3.2]
- **AI 판정과 정책 적용 분리**: AI는 항목 해당 여부·근거만, 정책 적용은 별도 로직. 판정 항목이 같으면 정책 변경으로 AI를 다시 부르지 않는다. [개발계획 3장] [계약 1.3]
- **보존 대상은 가공 전에 제외**: 지운 뒤 원복이 아니라 처음부터 마스크에서 보호. [개발계획 3장]
- **무거운 처리는 캐시**: 단계별 입력·실행 설정을 캐시 키로. 입력·모델·프롬프트·용어집·판정 항목 정의가 바뀌면 관련 단계 캐시 유효성 재판단. 라벨·로고 판정이 바뀌면 처리 대상을 재계산하고 영향받는 ⑥⑦⑧⑨ 결과 갱신. [개발계획 3장] [계약 9장]
- **블록 넘침과 이미지 경계 이탈 구분**: 블록 넘침은 경고만 표시하고, 실제 이미지 경계 위반은 N5 차단 대상이다. Q-07은 3차 범위이며 실패·미등록 시 일부 N6 진행 허용과 N6 최종 검증·오류 후 수정 유지 복귀는 `contract.md` 6.6을 따른다. 진행 허용은 현재 안전 판정이 아니다. 자동 축약·재번역 없이 사용자가 번역문 수정·박스 조정·섹션 제외로 해결하며 N5에서 박스·배율만 바꾼 편집은 렌더만 갱신한다. 일반적인 규제 재검사 유효성은 검사별 의미 키로 판단하고, 새 검사 등록 조건은 별도로 적용한다(`contract.md` 5.3). [개발계획 2.2, 3장] [계약 5.1, 6.2] [BE–AI §4.4]
- **사용자 조정의 통합 범위**: F-CFM-15 박스 이동·크기 변경·`[+][−]`·저장·BE의 FE 재렌더 호출·FE 측정 결과 채택은 2026-11-06 2차 통합 범위다(10/27 PM 결정, 10/29 전달 반영, 11/2 PM 댓글에서 결정일 확인). 시스템 자동 폰트 축소·영역 확장·줄바꿈 위치 재탐색의 운영 연결은 후속 범위이며, AI 함수의 구현·연결 상태는 `status.md` ⑨를 따른다. 범위 확정은 세부 계약 확정이나 구현 완료를 뜻하지 않는다. [`contract.md` 6장 조판 D-08·6.5] [조판 협의 1절]
- **확장은 데이터 추가로**: 국가·규제 분류·판정 항목은 코드 수정 없이 데이터로 늘어나는 구조. 규제 사전 조회 키는 (타겟 국가, 규제 분류). [개발계획 2.1, 3장]

## 7. 구현 시 유의

단계마다 정본 규칙 · 결정과 코드 위치만 적는다. 알고리즘 · 검증 · 기록 · CLI의 세부와 단독 개발 당시의 실측 · 검수 이력은 `archive/pipeline-v1-detail.md` 7절(같은 절 번호)에 원문 그대로 있고, 구현 세부는 코드와 테스트에서 확인한다. 코드 주석 · 테스트가 `pipeline.md` 7.x절의 표나 세부 정의(예: 7.1절 "역할 판정" 표 · "설정 값 검증", 7.6절 개발용 v1 형식)를 가리키면 archive의 같은 절을 뜻한다.

- 인페인팅 **마스크를 넓혀 다시 지우지 말 것** — 팽창 50%에서 얼룩이 늘고 좋은 섹션이 가장 크게 나빠짐. 잔존율 측정·재시도는 MVP 이후. [PoC 0장] [개발계획 4.1]
- **빈 텍스트·저신뢰 영역을 "글자 아님"으로 읽지 말 것** — 빈 텍스트 40개 중 28개가 실제 글자였음. `score_min`에서 제외된 영역은 원문을 보존한다. **제외된 저신뢰 글자를 번역·렌더에서 어떻게 다룰지는 미정**(#12) — 정합성 확인이 필요하다는 방향만 정본에 있음. [PoC 1장] [개발계획 6장] [`open-questions.md` #12]
- **② OCR은 빈 텍스트·낮은 인식 신뢰도만을 이유로 영역을 제거하지 않는다**(2026-09-23 확정, 조건 충족은 **paddlex 3.7.2 · 인식 신뢰도 임계값 0** 한정) — 임계값은 기본값에 기대지 않고 0으로 명시하고 실제 값을 `run.json`에 남긴다. 타일 겹침 중복 정리(7.9절)도 빈 텍스트 · 신뢰도로 고르지 않는다. 크기 0인 잘라낸 이미지는 라이브러리가 인식 전에 제외하며, 인식 결과 없이 검출만 된 박스는 추가 복원하지 않는다. 호출별 명백한 중복 제거 · 겹친 검출 재인식(7.9절)도 빈 텍스트 · 신뢰도만으로 제거하거나 교체하지 않는다. [PoC 1장] [`open-questions.md` #32, #34, #40] [사용자 결정 2026-10-27]
- **③ 텍스트 결합**(2026-09-26 사용자 결정): 한 줄 안의 영역은 공백 1개로 이어 `Line.text`를 만들고, 블록 `source_ko`는 줄 사이를 줄바꿈(`\n`)으로 보존해 잇는다. 한국어는 어절 중간에서 줄이 바뀌기도 하므로 줄 사이를 공백으로 잇지 않는다. ⑤ 로고 비교의 공백 제거는 줄바꿈도 지워야 한다. BE·FE에 `source_ko`에 줄바꿈이 들어간다는 점을 공유한다. [`open-questions.md` 5절 #24] [계약 2장, 2.3]
- **③ 빈 텍스트 영역과 LLM 실패**: 빈 텍스트 영역은 단독 블록으로 보존하고, 빈 문자열 블록은 번역·텍스트 조판에서 제외한다. [통합 D3] [`open-questions.md` #36] `llm_assist` 호출 실패는 휴리스틱 결과로 대체하지 않고 전파한다 — 대체 허용 여부 · 오류 코드 · 재시도는 미정이다. [`open-questions.md` #37]
- 인페인팅 대상 판정은 블록 `ocr_confidence`가 아니라 **원시 영역별 `score`**. [계약 2.5]
- **섹션 판정은 텍스트만으로 안 됨** — 비포·애프터 절반이 라벨 없는 사진 짝·그래프. 섹션 이미지를 항상 동봉. [PoC 0장, 11장] 전달 자료의 텍스트 중심 입력 예시만으로 이 규칙을 지우지 않는다. [`open-questions.md` #5]
- **③-1 전달 자료의 한계 — 임의 보완 금지**(`open-questions.md` 2.7절): 규제사전은 화장품 일부 주제 + 선크림 OTC 중심이며 전체 규제 검토가 아니다(#52) · 여드름 OTC 행이 없고 미검출은 허용 판단이 아니다(#53) · PA 등급 · 수치 주장은 행이 없거나 미검토라 코드에서 규칙을 만들지 않는다(#54) · cosmetic 행의 한국어 변형은 OCR 대조 전 초안이라 검출 성능을 별도 검증한다(#55) · RG-021 · 022 템플릿은 이번에 쓰지 않고 원문 수치 유지·조건부 경고를 적용한다(#56, [통합 D9]) · `kr_freq`는 신호 발생 상품 수이지 성능 지표가 아니다(#58) · `blocks-input-v1`은 정답이 아니므로 OCR · 병합 오류와 판정 오류를 평가에서 구분한다(#57). [설명서 §10] [현지부적합 00_읽는법]
- **③-1 매칭 · 집계** — 운영 매칭의 겹침 규칙(완전 포함은 긴 매칭 유지 · allowed 억제 · 동일 구간 조합)과 섹션 집계(제외형 하나라도 있으면 제외)는 `contract.md` 4.6이 소유한다. [통합 D8] [통합 D9] 한국어 매칭 경계(#42)는 미정이다. 설명서의 리터럴 매칭 규칙(어절 시작 일치 · 조사/어미 허용 · 2어절 이상 공백 제거 · regex 아님)은 자료 서술이며 채택 전이다. [설명서 §2] [`open-questions.md` #42]
- VLM은 **항목별 해당·애매·근거만** 낸다. 정책 데이터를 항목 on/off로 구조화하는 것은 PoC 실험 방식이며 **미정**. [계약 1.3] [PoC 0장]
- 심볼형 로고는 텍스트 대조로 못 잡음 — 미검증, MVP 이후. [PoC 0장]
- 주의문구 미탐 위험 — 시험 조건 각주는 캡션으로, 경고 문장은 본문으로 가는 경향. 범위는 **미정**. [PoC 5장] [개발계획 4.1]
- 가격 `role`은 표본 부족으로 사실상 미검증. [PoC 5장]
- 실패 처리: `AnalyzeError(code, retryable, message, source_image_id)`. `IMAGE_OPEN_FAILED` 재시도 불가, `OCR_FAILED` 허용 횟수 내 재시도, 텍스트 0개는 오류 아님(빈 `text_blocks`). [계약 8장] 예외: ② 타일 경계 충돌 미해결은 `OCR_FAILED` · `retryable=false`(7.9절). [사용자 결정 2026-10-13] [`open-questions.md` #33] ① 분해 실패(VLM 실패)는 원본 전체를 한 섹션으로 대체해 후속 OCR·병합을 진행한다. [통합 D9] [`open-questions.md` #25] ③ `llm_assist` 실패는 위 ③ 항목대로 전파한다(#37). ③-1 판정 실패는 7.3절.

**⑧ RG-021/022 현재 처리**: 원문 수치를 그대로 번역하며 N5에 사전 사유의 조건부 경고를 표시한다. 빈칸 템플릿 치환·상품 시험값 입력/검증은 이번 제외다. 영어 표현 검출은 수치 적합성 검증이 아니며 자리표시자를 임의 정규식/와일드카드로 바꾸지 않는다. [통합 D9]

### 7.1 ③ `heuristic_v2` 정의

PoC에서 확인한 접근법을 참고한 우리 잠정 설계이며, 값·규칙 확정은 사용자 "확정" 시에만 한다. [`open-questions.md` #38]

- 판단에는 bbox만 쓰고 poly · 기울기 보정은 쓰지 않는다. 줄 병합 → 블록 병합 → 역할 판정 순이며, 병합은 가장 잘 맞는 곳이 아니라 **처음 맞는** 줄 · 그룹에 붙인다. [PoC 5장 · heuristic_v2 코드]
- 원시 영역은 모두 정확히 한 블록의 `source_lines`에 한 번 들어가고 키 · 텍스트 · score · poly · bbox를 바꾸지 않는다. [계약 2.5] 빈 텍스트 · 크기 0 영역은 병합에 참여하지 않고 단독 블록이 된다. [`open-questions.md` #36, #38]
- `ocr_confidence` = 구성 영역 score의 최솟값. [계약 2장] 텍스트 결합은 7절 머리의 ③ 텍스트 결합을 따른다.
- 역할은 `price` → `caution` → `title` → `caption` → `body` 순으로 처음 맞는 규칙 하나를 적용한다. 가격 · 주의 탐지 패턴은 PoC 패턴을 좁힌 우리 개선안이며 주의문구의 의미 범위는 #9에서 정한다. [PoC 5장 · heuristic_v2 코드] [`open-questions.md` #9, #38]
- 설정 값은 병합 모듈의 검증 함수가 `merge.run`과 `analyze()` 시작 시 검사하고, 어기면 `ValueError`다. [`open-questions.md` #38]
- 코드 `pipeline/stages/merge.py`, 손 계산 테스트 `tests/test_pipeline_merge.py`. 높이 정의 · 병합 조건식 · gutter · 정렬과 동률 · 역할 패턴 표 · 설정 검증 표 · 알려진 위험의 원문은 archive 7.1절.

**OCR 후처리** — 여백 분리 · 세로 중심 줄 정렬 · 전각 변환 · 숫자 속 o/O 교정은 기능 채택 확정이고, 아래 상세 규칙과 값은 잠정이다. 기본값은 `merge.xycut` · `merge.num_o` 켬, `merge.fullwidth` 끔이다(2026-10-26 기본 활성화 결정 — `fullwidth`는 현재 인식 모델에서 효과가 없어 끄고, 인식 모델을 바꿀 때 다시 평가한다). 세 스위치를 모두 끄면 위 규칙만 돈다. 겹친 앞 글자 제거 · 맨 앞 따옴표 제거는 5단계 실험에서 고정 입력본에 대상 오류가 없어 보류했다. [사용자 결정 2026-10-21] [사용자 결정 2026-10-22] [사용자 결정 2026-10-26] [`open-questions.md` #86]

- 위치는 ③ 휴리스틱 안이다. ② OCR · 타일 정리(7.9절)는 바꾸지 않고, 원시 영역의 키 · 텍스트 · score · poly · bbox도 바꾸지 않는다. [계약 2.5] [`open-questions.md` #86]
- 여백 분리(`xycut`): 텍스트 영역(빈 텍스트 · 크기 0 제외)에서 x 방향 빈 여백(칸 사이)과 y 방향 빈 여백(줄 사이) 중 더 넓은 쪽(같으면 x 방향)이 최소 여백 이상이면 그 가운데에서 자르기를 반복해 **문단 후보 영역**을 만든다. 영역은 좌상단 좌표가 절단값보다 작으면 왼쪽 · 위, 같거나 크면 오른쪽 · 아래로 간다. 절단은 부모 · 자식 관계의 분할 트리로 보존하고, 후보 영역 순서는 왼쪽 · 위 자식을 먼저 도는 깊이 우선 순서다. 휴리스틱 블록은 후보 영역을 넘지 않는다. [사용자 결정 2026-10-22] [`open-questions.md` #86] LLM 병합의 상한은 **칸 묶음**이다 — 후보 영역 순서에서 이웃한 두 후보 영역 사이 분할 트리 경로(공통 조상 포함)의 절단이 모두 y(위아래 여백)면 같은 칸 묶음으로 잇는다. 칸 묶음은 읽기 순서에서 연달아 있는 후보 영역들이며, 경로가 모두 y여도 사이에 다른 칸 묶음이 끼면(예: 위 제목과 아래 문단 사이의 다단 영역) 잇지 않는다. 나란한 칸을 가르는 x 절단은 계속 경계다. 번호는 그 순서로 1부터 매긴다(7.2절). [사용자 결정 2026-10-26] [`open-questions.md` #86]
- 줄 정렬(`xycut`): 후보 영역마다 영역을 (세로 중심, x, `region_key`) 순으로 보며, 가로줄을 시작한 상자의 세로 중심(기준 y)과의 차이가 허용치 이하면 같은 가로줄로 묶는다. 기준 y는 다시 계산하지 않는다. 가로줄 안은 x순이고, 이웃 영역 사이에 gutter가 있을 때만 `Line`을 나눈다. 높이비 · 가로 간격 · 세로 겹침 조건은 쓰지 않는다 — 높이비는 4단계 1차 사람 검수(위첨자 · 각주 기호와 작은 조각이 대응 줄에서 떨어짐) 뒤 해제했고, 가로 간격 조건은 1차 비교에서 같은 줄 조각을 다시 가르는 쪽으로 나왔다(에이전트 관찰). 나뉜 `Line`도 가로줄 순번을 보존한다. 블록 병합은 영역 안에서 기존 조건(`h_ratio` 포함)으로 한다. [사용자 결정 2026-10-22] [사용자 결정 2026-10-23] [`open-questions.md` #86]
- 블록 순서(`xycut`): 후보 영역 → 블록 시작 가로줄 순번 → 첫 영역 x → `region_key`. `(y, x)`로 되돌리지 않는다. 빈 텍스트 · 크기 0 단독 블록은 분할 트리를 좌상단으로 따라가 후보 영역을 찾고, 기준 y ≤ 단독 영역 세로 중심인 가로줄 수 k 뒤(같은 k끼리는 위쪽 y · x · `region_key` 순)에 놓는다. 블록 시작 가로줄 기준 배치라 여러 줄 문단 안으로 끼어들지 않는다. 텍스트 영역이 없는 섹션은 기존 순서와 같다. [사용자 결정 2026-10-22] [`open-questions.md` #86]
- 전각 변환(`fullwidth`): `Line.text` · `source_ko`에서 U+FF01~FF5E와 U+3000만 반각으로 바꾼다(NFKC 아님 — ①·™·한글 자모는 그대로). 원시 `regions[].text`는 그대로다. 코드 포인트 1:1 치환이라 같은 조립 문자열이면 길이 · 코드 포인트 span이 유지되지만, 줄 · 문단 구성, 읽기 순서, 공백 · 줄바꿈이 바뀐 결과의 `source_ko` · span · 입력 지문은 이전 분석과 다르므로 다시 산출한다. [사용자 결정 2026-10-22] [`open-questions.md` #86]
- 숫자 속 o/O 교정(`num_o`): `Line.text` · `source_ko`에서 숫자로 시작하고 숫자 · o · O · 쉼표 · 점만 있는 덩어리(뒤가 `%` 또는 낱말 경계) 안의 영문 o/O만 숫자 0으로 바꾼다(예: `SPF 5O+` → `SPF 50+`, `300O` → `3000`, `13.O` → `13.0`). 덩어리가 영문자 · 숫자 · 점 · 쉼표 바로 뒤에서 시작하면 바꾸지 않는다 — 모델명 · 제품 코드 · 버전 번호(`SPF50O` · `B60O1` · `v1.2O`)를 지키기 위해서다. 전각 변환 뒤에 적용한다. 원시 `regions[].text`는 그대로다. 1:1 치환이라 같은 조립 문자열이면 길이가 유지된다. 영문에 붙은 숫자열(`SPF5O`) · 한글이 붙은 숫자(`3o개`)는 바꾸지 않는다. 규칙은 참고 구현(seed-builder PR #1 `fc72ecd`)에서 시작 조건만 좁혔다 — 참고 구현은 영문자만 막아 영문에 붙은 숫자열의 다음 숫자부터 다시 바꿨다(`SPF50O` → `SPF500`). [사용자 결정 2026-10-26] [`open-questions.md` #86]
- 진단: 스위치 중 하나라도 켜면 LLM 사용 여부와 관계없이 휴리스틱 직후 섹션마다 후처리 진단(분할 트리 · 후보 영역별 가로줄 기준 y · 후보 영역과 블록의 칸 묶음 번호 · 블록의 영역 · 가로줄 범위 · 단독 블록 자리 · 같은 영역의 교차 블록 쌍 · 전각 변환된 줄 · 숫자 o/O 교정된 줄)을 `merge_post_debug/<section_key>.json`에 남긴다. LLM 호출 전에 쓰므로 LLM이 실패해도 남는다. 블록 키는 LLM 전 휴리스틱 키이며, `analyze()`는 같은 폴더에 실행 최종 블록 키 대응(`block_keys.json`)도 남긴다. 개발 확인용이며 계약 값 · 인계 산출물이 아니다. 세 스위치가 모두 꺼지면 쓰지 않는다. [사용자 결정 2026-10-23] [`open-questions.md` #86]
- 테스트 `tests/test_pipeline_merge_post.py`.

### 7.2 ③ `llm_assist` 정의

`heuristic_v2` 블록을 LLM이 **추가 병합하고 역할을 다시 판정**한다. 분할은 하지 않는다. [`pipeline.md` 단계표 ③] [개발계획 6장] 휴리스틱 과병합은 이 단계에서 복구되지 않는다. [PoC 5장] 입력 · 출력 형식 · 프롬프트는 우리 잠정 설계(v1)다. [`open-questions.md` #41]

- 섹션마다 1회, 보낼 블록이 0개면 호출하지 않는다. 텍스트가 있고 크기가 0이 아닌 블록만 보내며 섹션 이미지와 휴리스틱 역할은 보내지 않는다(비교 실험 후보). 애플리케이션은 재시도하지 않는다. [`open-questions.md` #36, #37, #41]
- LLM은 휴리스틱 블록을 통째로만 묶고 원문을 쓰지 않는다. 같은 줄 조각의 줄 복구는 하지 않는다(v2에서 판단). [`open-questions.md` #41]
- 호출 실패 · 응답 검증 실패는 휴리스틱 결과로 대체하지 않고 `VlmError`로 전파한다. 운영 처리는 미정이다. [`open-questions.md` #37, #41]
- 프롬프트 원문 `pipeline/prompts/merge_assist.md`. 그 caution 정의는 #9(주의문구 범위)의 확정이 아니다. [`open-questions.md` #9, #41]
- `merge.xycut`을 켜면(7.1절 OCR 후처리) 블록마다 `region`을 보내고 보충 프롬프트 `pipeline/prompts/merge_assist_region.md`를 뒤에 붙인다. `region` 값은 칸 묶음 번호(7.1절)다 — y 절단으로만 나뉜 후보 영역끼리는 합칠 수 있다. 칸 묶음을 넘는 묶음은 실패가 아니라 칸 묶음별로 나누고, 그 조각에는 LLM 역할 대신 휴리스틱 역할 판정을 다시 적용한다(분리 기록의 키 이름은 `region` 그대로, 값은 칸 묶음 번호). 다른 응답 오류는 위 실패 규칙 그대로다. 묶음 안의 모든 줄과 묶음의 위치는 같은 읽기 순서 키(후보 영역, 가로줄 순번, x, `region_key`)를 따른다 — 가로줄 순번은 후보 영역마다 1부터 다시 시작하므로 영역을 맨 앞에 둔다. 줄은 이 키로 다시 정렬하고(블록 단위로 잇지 않음), 묶음은 이 순서로 가장 앞선 멤버 위치에 둔다. 같은 후보 영역 안의 gutter 두 칸을 합치면 줄이 번갈아 섞일 수 있어, 같은 후보 영역에서 멤버들의 가로줄 범위가 교차하는 묶음을 분리 기록과 함께 `merge_debug`에 남긴다(계약 값 아님). 끄면 입력 · 프롬프트 · 기록 형식이 바뀌지 않는다. [사용자 결정 2026-10-22] [사용자 결정 2026-10-26] [`open-questions.md` #86]
- 코드 `pipeline/stages/merge.py`(`llm_assist`) · 호출 `pipeline/vlm.py`, 테스트 `tests/test_pipeline_merge_llm.py`. 입출력 형식 · 응답 검증 · 로컬 조립 · 불변식 · 기록 · 재생 · 실행 모드별 설정 검증의 원문은 archive 7.2절.

### 7.3 ③-1 · ③-1' 섹션 판정 · 정책 적용

코드 경로는 둘이다. 개발용 `pipeline/stages/judge.py` · `policy.py`(CLI `judge` · `policy`)는 2026-09-28 잠정 승인한 설계 v1(#60)이고, BE가 부르는 운영 인계 `pipeline/handoff/judgment.py`는 판정과 정책 적용을 한 번에 수행한다(`dev.md` 3.2). 운영 규칙은 `contract.md` 4.3~4.6과 아래 통합 합의를 따른다. [`open-questions.md` #60] [통합 D8] [통합 D9]

- **검사 범위**: 모든 섹션 · 현지부적합 8항목을 판정하며 패턴은 참고 신호다. 판단은 섹션 · 항목당 1건이고 복수 근거를 허용한다. 규제는 표현 검출 1유형이며 규칙 매칭만 쓰고 LLM에 보내지 않는다. 문맥별 분리 · cultural · 규제 의미 추론은 이번 제외다. [통합 D9]
- **LLM 입력**: 현지부적합 항목(이름 · 맥락 2열 · 후보 블록 · 매칭 패턴)과 현재 섹션 블록 · 섹션 이미지(폭 기준 축소)를 보낸다. 앞뒤 섹션 텍스트는 해석 참고용이며 근거 블록으로 지정하지 못한다. 판정값 · 안내문 · `kr_freq`는 보내지 않는다. [`open-questions.md` #60 D4 · D5] [계약 1.3]
- **응답**: 항목별 `present` · `absent` · `uncertain`과 실제 근거. 호출 · 응답 실패를 `uncertain` · `absent`로 바꾸지 않는다. [`open-questions.md` #60 D7] [계약 4.1]
- **정책 적용**: 규제 분류에 따라 적용 행을 고르고(`combination` → OTC 기준, `unknown` → 화장품 기준, 미선택은 차단) 원래 분류 · 적용 분류 · 검사 범위를 기록에 남긴다. [통합 D8] [설명서 §4 · 잠정] [`open-questions.md` #47] 판정값 매핑은 `allowed` → 판정 행 없음, `regulated` + 대체 표현 없음 → 제외, 현지부적합 `irrelevant` · `needs_fix` → 제외 등이다. [`contract.md` 4.2] [`open-questions.md` #7 · #60 D10 · D11] `uncertain`은 제외 버킷이고 `reason`은 사전 사유의 스냅샷만 쓴다. [통합 D8] [`open-questions.md` #45 · #60 D12] `verdict_type` · `exclusion_reason`은 BE가 파생한다. [`contract.md` 4.2] 부분 부적합은 섹션 전체 제외(5절).
- **실패**: 현지 AI 판정 실패는 제외 · 판정 실패, 현지 사전 조회 실패는 제외 없음 · 미검사 안내로 N3를 연다. 규제 사전 · 공통 묶음 실패는 N2 재시도 · 오류다(1.1절). [통합 D9]
- **사전 데이터**: 운영 입력은 BE가 DB 적재본으로 만든 고정 실행 묶음이다. [통합 D5] 정책 규칙은 `pipeline/data/policy_rules.json`(`dev.md` 3.2), 콘텐츠 유형 대응표는 `pipeline/data/content_types.json`(데이터 · BE 대조 전에는 운영 enum이 아님)이다. [통합 D9] 개발용 로더는 `pipeline/dictionary.py`, 로컬 정규화 JSON 위치는 `dev.md` 5절. [`open-questions.md` #3 · #60 D8]
- **미결**: 판정 방식 최종 채택(#5) · 한국어 매칭 경계(#42) · 규제 분류 전달 형식(#47) · 근거 대응 저장(#48) · 전달 자료의 불일치 · 한계(#50~#59)는 `open-questions.md`.
- 단독 개발 설계 v1의 책임 분리 · 검출 규칙(`match@2026-09-29.1`) · 출력 · 실패 · 정책 적용 세부, 실측 1회(2026-09-29) 결과, 당시 미확정 경계의 원문은 archive 7.3절.

### 7.4 ④ 제품 라벨 판정

정본의 방식(`vlm_relation` · 섹션 이미지 긴 변 1024px · 애매하면 라벨)과 판정 정의(용기 · 패키지에 인쇄된 텍스트, 판정 후에도 분석 결과 보존)를 따른다. [개발계획 2.1, 6장] [계약 2.2] 호출 단위 · 입출력 · 응답 검증 · 실패는 사용자가 승인한 방침(K1~K9)이다. [`open-questions.md` #66]

- 섹션마다 VLM 1회. 공백만 있는 블록은 보내지 않고 false로 기록하며, 텍스트가 있는 블록은 OCR 신뢰도와 관계없이 보낸다. [`open-questions.md` #66 K1 · K8]
- 블록마다 임시 ID · `source_ko` · 정규화 좌표(`box_2d`)만 보내고 역할 · 신뢰도는 보내지 않는다. [`open-questions.md` #66]
- 호출 실패 · 시간 초과 · 응답 검증 실패는 **섹션 전체 실패**다. 일부 판정만 내보내거나 false · 빈 성공으로 바꾸지 않는다. [`open-questions.md` #66 K4 · K6]
- 경계 사례: 라벨과 일반 문구가 한 블록에 과병합됐으면 블록 전체 true(분할 없음) · 패키지 밖 제품명 · 브랜드명은 이름이라는 이유로 true가 아니다 · 문서 · 화면 캡처 글자는 문서라는 이유로 true가 아니다(#39) · 애매하면 true, 단 패키지가 보이지 않는 블록을 추측으로 true로 하지 않는다. [`open-questions.md` #66 K8, #39]
- 알려진 한계: 반사상 1블록 · 기프트카드 2블록 미탐은 수정 보류(#67). [사용자 결정 2026-09-29] 운영 시간 제한 · 재시도 · 오류 코드는 #65에서 정한다. [`open-questions.md` #65]
- 코드 `pipeline/stages/label.py`, 프롬프트 `pipeline/prompts/label.md`, 테스트 `tests/test_pipeline_label.py`. 응답 검증 항목 · 결과 형식 · 기록 · 재생의 원문과 2026-09-29 실측 · 검수 이력은 archive 7.4절.

### 7.5 ⑤ 브랜드 로고 제외

**정본 규칙** — `block_exact`: 블록 `source_ko` 전체와 `brand.name_ko` · `brand.name_en`을 ① NFKC → ② 소문자 → ③ 공백 · 문장부호 제거로 정규화해 완전 일치 비교하고, 정규화 결과가 빈 문자열인 값은 비교하지 않는다. 부분 일치는 쓰지 않고 불일치는 경고가 아니다. 브랜드명은 상품 메타에서 받고 로고 파일 · 이미지 매칭은 MVP 이후다. [계약 2.3] [개발계획 2.1] ④ 라벨 블록은 로고 비교도 건너뛴다. [개발계획 2.1] 판정 플래그는 `NULL` · `false` · `true` 3상태이고 `is_excluded`는 DB 자동계산이다. [계약 2.4] 나머지는 사용자가 승인한 방침(M1~M9)이다. [`open-questions.md` #68]

- 정규화 구현: NFKC → `str.lower()` → `str.isspace()`인 문자(줄바꿈 포함)와 Unicode 범주 P*(문장부호) 제거. S*(기호)는 남긴다. casefold · 별칭 · 번역 · 음역 · 오타 보정은 하지 않는다. `[logo] normalize`가 승인 목록과 다르면 설정 오류로 거부한다. [`open-questions.md` #68 M2 · M8]

| 조건(순서대로) | `is_brand_logo` | `basis` |
|---|---|---|
| ④ `is_product_label=true` | `null`(비교 생략) | `product_label` |
| ④ false, 정규화 텍스트가 빈 문자열 | false | `empty_text` |
| ④ false, 정규화 텍스트 = 정규화 한글명 또는 영문명 | true | `exact_match` |
| 그 외(정상 불일치, 경고 아님) | false | `no_match` |

[`open-questions.md` #68 M3]

- 입력 검증에 어긋나면 `LogoInputError`이며 결과를 만들지 않는다. ④ 실패 · 누락 · NULL과 브랜드 값 `absent` · `unconfirmed`를 false로 대체하지 않는다. 브랜드 부재 · 미확인의 운영 정책은 미정이다. [`open-questions.md` #68 M4] ④⑤의 생략 · 완료 조합은 `contract.md` 2.4. [통합 D1]
- 코드 `pipeline/stages/logo.py`, 테스트 `tests/test_pipeline_logo.py` · `test_pipeline_logo_run.py`. 입력 검증 항목 · 결과 형식 · CLI · 드라이버 · 기록 · 구현 세부 결정 5건의 원문은 archive 7.5절.

### 7.6 ⑥ 인페인팅

**정본 규칙** — 마스크는 처리 허용 블록에 속한 **원시 OCR 영역**에서 만들고 영역별 `score`와 비어 있지 않은 텍스트 조건을 적용한다. 라벨 · 로고 블록은 마스크 생성 대상에서 빼고 보호 영역을 침범하지 않게 구성한다. [계약 5.2] 판정은 블록 `ocr_confidence`가 아니라 원시 영역 `score`다. [계약 2.5] 기준은 `erase_s50`(신뢰도 0.5 이상 · 텍스트 있음) · 마스크 = poly 채움 + 글자 높이 15% 팽창 · 확대 재시도 없음. [개발계획 2.1, 6장] 저신뢰 · 빈 텍스트 영역은 원문을 보존한다. [개발계획 6장] 나머지는 사용자가 승인한 계획(2026-09-30)이다. [`open-questions.md` 2.3절 · #74 · #75 · #72]

- 삭제 후보 블록 = ④ `is_product_label=false` 그리고 ⑤ `is_brand_logo=false`. 후보 블록의 원시 영역마다 `score >= inpaint.score_min`과(`inpaint.require_text`이면) `text.strip() != ""`를 판단한다. 블록 신뢰도 · 역할 · 블록 원문으로 대체하지 않는다. [`open-questions.md` 2.3절 · #74]
- 영역별로 poly를 채우고 `bbox.h`를 글자 높이로 반경 `ceil(bbox.h × inpaint.dilate_ratio)` 픽셀의 원형 커널로 **영역마다 따로** 팽창한 뒤 합집합한다. 합친 마스크를 다시 팽창하지 않는다. [`open-questions.md` 2.3절 · #74]
- 보호 = 라벨 · 로고 블록 `bbox` 전체 + 후보 블록의 저신뢰 · 빈 텍스트 원시 poly. 삭제 합집합에서 보호를 **마지막에** 뺀다(보호 우선). 원시 영역을 지우거나 다시 묶지 않고 ④⑤ 판정을 보정하지 않는다. [`open-questions.md` 2.3절 · #74]
- 모델은 LaMa(iopaint 1.6.0 LaMa 경로 재현, `big-lama.pt`)를 모델 전용 자식 프로세스에서 실행하고 시간 제한은 `[inpaint]` 키다(운영값은 #75). 원본을 돌려주는 대체 모델은 두지 않고 재시도 · 자동 축소 · CPU 대체는 없다. 빈 최종 마스크는 모델을 부르지 않으며, 최종 마스크 안 픽셀만 모델 결과로 합성한다. [`open-questions.md` #72 · #75] [사용자 결정 2026-09-30]
- 인페인트 실패 시 하류는 원본 배경을 쓴다(1.1절). [통합 D9] 저신뢰 글자의 번역 · 렌더 처리는 미정(#12). 품질 결함 D1~D9의 고도화는 수정 보류(#73). [사용자 결정 2026-09-30]
- 코드 `pipeline/stages/inpaint.py` · `inpaint_lama.py` · `inpaint_proc.py`, 운영 인계 `pipeline/handoff/downstream.py` · `gpu.py`, 테스트 `tests/test_pipeline_inpaint*.py`. 좌표 해석 · 입력 검증 · 어댑터 사양 · 자식 프로세스 · 개발용 형식 · 실측 · 검수 이력의 원문은 archive 7.6절.

### 7.7 ⑦ 스타일 추출

**정본 규칙** — `otsu_border`(테두리에 많이 닿는 쪽을 배경으로) · 크기 = bbox 높이 × `style.em_ratio`(잠정 적용 · 최종값 미정 [`open-questions.md` #85] [사용자 결정 2026-10-15]) · **원본 섹션 이미지** 사용(⑥ 출력 아님) · 폰트 패밀리는 추출하지 않는다. [개발계획 2.1, 6장] 굵기는 잰다 — 개발계획의 "굵기는 추출하지 않는다"를 대체하며 상위 문서 수정은 `open-questions.md` 3절 H다. [사용자 결정 2026-11-26] 정렬은 같은 섹션 안 블록 위치로 판정하고, 판정하지 못하면 NULL로 두어 렌더에서 역할별 기본 정렬을 쓴다(요구사항정의서 F-STY-03 E69 · I69). 개발계획 6장의 "블록 안 줄 분산 · 허용 오차 블록 폭 12%"를 대체하며 상위 문서 수정은 `open-questions.md` 3절 G다. [사용자 결정 2026-11-05] 라벨 · 로고로 판정된 블록은 스타일 추출에서 제외한다. [계약 1.3] 나머지는 사용자가 승인한 명세 v1(2026-10-06)이다. [`open-questions.md` #76] [사용자 결정 2026-10-06]

- 처리 대상 = ④ `is_product_label=false` 그리고 ⑤ `is_brand_logo=false`. 공백만 있는 영역은 추출하지 않는다. 저신뢰지만 텍스트가 있는 영역은 추출한다 — ⑥ `inpaint.score_min`을 적용하지 않는다. [`open-questions.md` #76]
- 색: 영역 bbox crop의 명도 Otsu로 두 집단을 나누고 외곽에 더 많이 닿는 집단이 배경이다. 나눌 수 없거나 외곽 접촉이 같으면 그 영역의 색만 null이다. 크기: `est_font_px` = bbox.h × `style.em_ratio`. 블록 값은 유효 영역 값의 중앙값(색은 그 중앙값에 가장 가까운 실제 영역 색)이다. [`open-questions.md` #76]
- 정렬(섹션 기준): 블록 span = 공백이 아닌 영역 bbox 합집합의 가로 범위, 중심 = span 가운데. 비교 대상(동료) = 같은 섹션의 처리 대상 블록 중 span이 있는 다른 블록(라벨 · 로고 · 비공백 영역 없는 블록 제외). 허용 오차 = 섹션 폭 × `style.align_section_tolerance`(값은 config, 2026-11-05 실측으로 확정). 지지 수: left = 왼쪽 끝이 맞는 동료 수, right = 오른쪽 끝이 맞는 동료 수, center = 중심이 맞는 동료 수 + 섹션 중앙(폭/2)과 맞으면 1. 최댓값이 하나이고 1 이상이면 그 정렬(`align_basis` `section`), 모두 0이면 NULL(`no_anchor`), 최댓값 동률이면 NULL(`align_tie`). 한 줄 블록도 같은 규칙이며 left로 정하지 않는다. [사용자 결정 2026-11-05]
- 줄 진단: 이전 규칙(줄마다 좌 · 중앙 · 우 좌표 분산, 허용 오차 블록 폭 × `style.align_tolerance`, 한 줄이면 left 기본값)의 결과를 `align_diag.lines`에 비교용으로만 남긴다. 판정에 쓰지 않는다. [사용자 결정 2026-11-05]
- 굵기: 색을 뽑은 영역마다 같은 글자 · 배경 분리에서 글자 높이(글자 픽셀이 있는 행 범위)와 획 두께(글자 픽셀마다 가로 · 세로 연속 길이 중 작은 쪽)를 구해 `획 두께 평균 ÷ 글자 높이`를 낸다. 줄 값 = 그 줄 영역 값의 중앙값이고, 글자 높이가 `style.weight_min_glyph_px` 미만인 줄은 뺀다(작은 글자는 값이 굵은 쪽으로 밀린다). 블록 값 = 남은 줄 값의 중앙값이다. `font_weight` = `style.weight_refs`(견본 굵기를 같은 방식으로 잰 값) 가운데 블록 값과의 비율이 가장 작은 굵기(100 · 300 · 500 · 700 · 900, 동률이면 가는 쪽)다. 잴 수 있는 영역이 없거나 남은 줄이 없으면 NULL이고 렌더에서 역할별 기본 굵기를 쓴다. 굵기는 블록당 하나라 한 블록 안의 줄 · 단어별 굵기 차이는 드러나지 않는다. 값은 config, 실측은 `docs/ai-experiments/2026-11-26_07-style_weight-measure.md`. [사용자 결정 2026-11-26] [`open-questions.md` #101]
- 추출할 수 없는 값은 null과 사유로 남기고 검정 · 흰색 같은 기본값으로 덮지 않는다. [`open-questions.md` #76] 렌더에서 NULL 항목과 ⑦ 실패에는 역할별 기본값(`pipeline/data/style_defaults.json`)을 쓴다(`contract.md` 11.1). [통합 D11] 기본 정렬도 역할별 값이며 값은 설정 자료에 둔다(caption은 실측 뒤 재검토 — `docs/ai-experiments/2026-11-05_07-style_section-align.md`). [사용자 결정 2026-11-05] 측정 style 4키 보존·별도 align_basis 방향 채택, 2차 미리보기 스타일은 계약 6.7, 다른 경로는 #14·#78 [BE–AI §4.1].
- 코드 `pipeline/stages/style.py` · 역할 기본값 `pipeline/handoff/style_defaults.py`, 테스트 `tests/test_pipeline_style.py` · `test_pipeline_style_defaults.py`. 함수 경계 · Otsu 계산식 · 집계 · 정렬 결정 표 · 입력 오류 · 개발용 결과 형식 · 확인 이력의 원문은 archive 7.7절.

### 7.8 ⑧ 번역문 LLM 규제 판정 — 초안 v1

계약은 `contract.md` 5.3이다. 아래는 구현 규칙이다. 코드 `pipeline/stages/translation_review.py`(판정 · 분할 · 응답 검증) · `pipeline/handoff/review.py`(운영 인계 `run_translation_review` · 지문 `review_manifest`) · `pipeline/handoff/check_aggregate.py`(두 축 집계), 프롬프트 `pipeline/prompts/translation_review.md`(초안 v1). [통합 D12]

- **번역과 분리**: 번역기와 다른 호출 · 프롬프트 · 설정(`[translation_review]`)을 쓰며 규칙 검사 결과를 입력으로 받지 않는다. 입력 문구 · 근거 문서 안의 지시문은 검사 대상 데이터로 다룬다. [통합 D12]
- **모델 입력**: 섹션 블록 전체(순서 · 역할 · 원문 · 대상 번역문 · 라벨/로고/공백 원문 사실), 대상 ID(`t1` …), 검사 항목(`r1` …: 판정값 · 원판정값 · 국문 표현 · 영어 예시 · 사전 사유 · 근거 행 `r1.e1` …), 참고 항목(`a1` …), 분류 근거(선택 · 적용 분류 · `dict_coverage`), 이번 분할의 필수 쌍. 근거 URL은 모델에 보내지 않고 스냅샷에만 보존한다. [통합 D12]
- **분할**: 모든 분할에 같은 섹션 문맥 전체와 참고 항목 전체를 넣는다(문맥 분할 없음). ① 대상을 블록 순서로 묶되 묶음 × 어느 검사 항목 1개도 상한 안이어야 한다 ② 묶음마다 검사 항목을 묶음 순서로 채운다. 결정적이며 분할 상한이 입력 지문에 들어간다. 상한은 `max_input_chars`(프롬프트 원문 + 모델에 보내는 직렬화 페이로드 문자열의 Unicode 코드 포인트 수, 토큰 한도를 보장하지 않음)와 `max_pairs_per_call`. 최소 단위가 넘으면 호출하지 않는다. [통합 D12]
- **호출**: 분할을 순서대로 부르고 하나라도 실패하면 이후 분할을 부르지 않는다. 애플리케이션 · SDK 재시도는 없다(재시도는 BE 시도 단위). 공급자 종료 사유가 `MAX_TOKENS`이면 파싱 가능해도 잘림으로 거절한다. 종료 사유를 주지 않는 호출자에서는 잘림을 알 수 없어 파싱 검증에만 의존한다. [통합 D12]
- **보조 검사**: 판단 이유 · 미확인 조건의 URL과, 공급 근거 · 사전 사유에 없는 조문 표기(CFR · U.S.C. · § · Section · FD&C 등 정규식)를 거절한다. 휴리스틱이며 판단 내용의 정확성을 보장하지 않는다. [통합 D12]
- **통합 시점**: stage 허용과 실제 활성화는 분리한다. 2차 stage 허용 검토·3차(11/27) LLM 연결 제안은 공동 일정 확인 대상이다. 활성 검사·의미 입력 키·채택 보호는 `contract.md` 5.3, BE 연결 상세는 `be-handoff.md` 8절·#83을 따른다. [BE–AI §2·3]

### 7.9 ② OCR 임시 분할 — 긴 섹션 타일 OCR

**정본 규칙** — 4,000px 초과 섹션은 OCR 실행을 위해 임시 분할할 수 있다. 임시 분할은 OCR 처리 단위이며 의미 섹션으로 저장하지 않는다. 타일 좌표는 원래 섹션 로컬 좌표로 복원하고 중첩 영역의 중복 검출을 정리한 뒤 반환한다. [계약 3.2] 여백 우선 · 없으면 2,000px 띠 300px 겹침. [개발계획 2.1] 아래는 사용자가 승인한 설계(2026-10-13: 여백 우선 · 여백 절단에도 겹침 유지 · 전체 좌표 복원 후 정리 · 위치로 후보 · 텍스트와 실제 가로 덮음 위치로 자동 제거 판단 · 한 영역 대 여러 영역 · 한쪽 타일 묶음 전체를 대표로 · 절단선 비접촉 → 절단선에서 먼 쪽 · 한쪽만 검출은 보존 · 잘림 의심 · 판독 충돌은 경계를 옮긴 보완 OCR · 같은 경계 보완 최대 1회 · 단순 추가 금지 · 미해결 명백한 충돌은 실패)와 사용자가 위임한 세부 기준이다. 세부 기준값은 운영 기준값으로 확정하지 않은 잠정값이다. [사용자 결정 2026-10-13] [`open-questions.md` #31 · #32] 코드는 `pipeline/stages/ocr_tile.py`(`ocr.run()`이 부른다).

- **적용 범위** — 높이 > `ocr.split_threshold_px`(4000은 한 번에, 4001부터 분할). ① 분해 실패로 원본 전체를 한 섹션으로 쓰는 경우도 같다. 이하 섹션에는 타일 처리 · 겹친 검출 재인식을 적용하지 않으며, 아래 "호출별 명백한 중복 제거"만 적용한다. 출력은 기존 `OcrResult` 그대로(필드 추가 없음)다. [계약 3.2] [통합 D9] [사용자 결정 2026-10-13] [사용자 결정 2026-10-27]
- **처리 순서(2026-10-27)** — 타일 OCR → 호출별 명백한 중복 제거 → 위치 대응 · 충돌 후보 탐지 → 충돌 성분의 겹친 검출만 방향 보정 재인식 → 채택 조건을 통과한 묶음만 교체 → 위치 대응 · 분류 재계산 → 남은 의심 · 충돌에 기존 보완 OCR(경계별 최대 1회) → 보완 결과에도 중복 제거 · 같은 채택 조건의 겹친 검출 처리 → 최종 충돌 판정. [사용자 결정 2026-10-27]
- **호출별 명백한 중복 제거(#40)** — 엔진 호출 하나(짧은 섹션 · 타일 하나 · 보완 OCR 하나)가 반환한 검출 목록 안에서만 한다. 서로 다른 타일 사이의 중복은 아래 대응 · 대표 선택이 맡는다. 텍스트가 문자 그대로 같고(숫자 · 기호 · 내부 공백을 지우거나 정규화하지 않는다) 두 실제 polygon의 IoU가 `ocr.dedup_min_poly_iou` 이상이며 윗변 방향 차가 `ocr.dedup_max_angle_diff_deg` 이하일 때만 제거한다 — bbox 겹침만으로 판정하지 않는다. 빈 문자열 · 텍스트가 다른 검출 · 일부 문구 포함 관계 · 다른 위치의 같은 문구는 제거하지 않는다. 제거 후보가 대표 여럿과 겹치거나 같은 자리에 텍스트가 다른 검출이 얽혀 있거나 polygon이 볼록 다각형이 아니면 제거하지 않는다. 대표는 엔진 출력 순서상 앞선 기존 검출 하나이며 text · score · poly를 그대로 둔다(평균 · 합성 없음). 신뢰도는 쓰지 않는다. 각 제거 대상은 대표와 직접 비교한다(연쇄 겹침으로 제거하지 않는다). 원시 검출 · 제거 사유 · 대표 연결은 개발 진단(`ocr_debug`)에 남긴다. [`open-questions.md` #40] [사용자 결정 2026-10-27]
- **겹친 검출 재인식(crop 구성 문제의 제한적 교체)** — 이웃 글자 조각이 인식 crop에 섞여 생긴 가짜 숫자를 줄이기 위한 절차다. 범위 · 조건은 다음과 같다. [`open-questions.md` #32] [사용자 결정 2026-10-27]
  - 대상: 긴 섹션에서 위치 대응으로 분류가 충돌(`conflict`)인 성분과, 보완 OCR이 판정하는 군집뿐이다. 정상 줄 · 짧은 섹션은 재인식하지 않는다. 성분 · 군집의 검출을 줄(세로 겹침)로 나누고, 같은 줄 안에서 OCR 호출(위 타일 · 아래 타일 · 보완)별로 한쪽 묶음을 만든다. 타일 단계에서는 같은 호출이 만든 같은 줄의 인접 검출 중 부분 겹침(가로 교집합 > 0 · 좁은 쪽 폭 대비 `ocr.overlap_rec_max_x_overlap` 이하 · 실제 polygon 교집합 > 0)인 것을 묶음에 더하되 `ocr.overlap_rec_max_group`을 넘으면 그 묶음을 뺀다. 보완 단계는 군집 밖 검출로 묶음을 넓히지 않는다. 묶음이 여러 줄이거나 · 절단선에 닿은(잘린) 검출이 있거나 · 포함에 가까운 겹침 · 볼록하지 않은 polygon이 있거나 · crop 기울기가 `ocr.overlap_rec_max_angle_deg`를 넘거나 · 묶음 밖 같은 호출 검출이 crop에 `ocr.overlap_rec_max_foreign`보다 많이 들어오면 후보에서 뺀다. 특정 글자로 묶지 않는다. 재인식으로 만든 검출은 다시 재인식하지 않는다(판독 근거로만 쓴다).
  - crop: 원본 섹션 이미지에서 묶음 polygon 전체를 감싸는 최소 회전 사각형의 주변 ROI만 잘라 방향 보정(원근 변환)한다. 긴 섹션 전체를 변환하지 않으며 고정 픽셀을 잘라내지 않는다. 기존 OCR 인식 모델만 호출하고(검출기 재호출 없음) 같은 crop의 판독은 섹션 실행 안에서 재사용한다. 섹션별 국소 재인식 호출은 `ocr.overlap_rec_max_calls`까지이며, 넘으면 추가 복구를 멈추고 기존 처리로 진행한다. 인식 전용 접근을 제공하지 않는 엔진(주입 대역 등)이면 이 절차를 건너뛴다.
  - 채택: 서로 다른 OCR 호출의 묶음에서 만든 서로 다른 crop이 2개 이상이고 그 판독이 모두 같아야 한다(같은 crop은 근거 하나로 센다 · 다수결 없음 · 하나라도 다르면 교체 없음). 판독 비교는 공백을 지운 텍스트와, 검출별 원문에서 공백을 살려 뽑은 숫자 값 토큰의 **순서 있는 목록**을 함께 본다(`50 100` ≠ `50100`, `50 50` ≠ `50`). 판독이 원래 묶음과 다르면, 그 변화가 **실제 polygon이 겹친 이웃 경계의 한쪽 끝에서 숫자 `ocr.overlap_rec_max_fragment_digits`개 이하를 지운 것**(경계마다 한쪽 끝만 — 같은 경계의 양쪽을 함께 지우지 않는다)만으로 설명될 때만 교체한다 — 새 숫자 · 기호 생김, 기호 · 단위 · 부호 사라짐, 숫자 붙음, 검출 하나가 통째로 사라짐, 그 밖의 글자 변경은 거절한다. 문자 위치 근거가 없는 모델에서 문자별 좌표를 만들지 않으며, 변화 위치는 묶음 안 검출 원문의 경계(이웃 접촉 부분)로만 대응시킨다. 판독이 같으면 바꾸지 않는다.
  - 교체: 조건을 통과한 한쪽 묶음 전체를 재인식 검출 하나로 바꾼다(옆에 추가하지 않는다). text · score는 그 crop의 실제 재인식 결과, poly는 crop에 쓴 회전 사각형의 섹션 로컬 정수 좌표(섹션 범위로 자름)이고 bbox는 그 poly에서 만든다. 교체 뒤 타일 단계는 위치 대응 · 분류를 처음부터 다시 계산하고, 보완 단계는 그 군집의 판정을 교체된 검출로 한다. 원래 판독 · 좌표 · 점수 · 교체 · 거절 사유 · crop 범위 · 좌표 변환 · 호출 수(국소 재인식과 전체 검출 OCR을 구분) · 상한 도달 여부는 개발 진단에만 남긴다. 조건이 부족하면 원래 검출을 그대로 둔다.
- **대응 · 대표 선택** — 이웃 타일의 겹침 띠에 걸친 검출만 위치로 대응시키고 텍스트는 대응에 쓰지 않는다. 텍스트와 가로 덮음 위치가 모두 같을 때만 동등하며, 대표는 한쪽 타일의 검출 묶음 전체다. OCR 신뢰도 · 빈 텍스트 여부로 고르지 않는다. 다른 타일에 대응이 없는 검출은 보존한다. [사용자 결정 2026-10-13] [`open-questions.md` #32]
- **실패** — 보완 OCR 뒤에도 잘림 없는 판독끼리 판독 · 숫자 값이 충돌하면 섹션 전체를 `OCR_FAILED` · **`retryable=false`**로 실패시킨다(#33). 엔진 초기화 · 추론 예외는 `retryable=true` 그대로다. 실패를 빈 결과나 일부 결과로 바꾸지 않는다. 충돌 없이 확인되지 않은 잘림 의심 · 한쪽만 검출은 보존하고 경고로 남긴다. [계약 8장] [사용자 결정 2026-10-13] 겹친 검출 재인식은 이 실패 규칙을 바꾸지 않는다 — 채택 조건을 통과해 교체된 묶음은 교체된 판독으로, 나머지는 원래 판독으로 위 판정(`numbers_conflict` · `readings_conflict` 검사 포함, 기준 완화 없음)을 받는다. 교체되지 않은 잘림 없는 판독끼리 남은 모순은 그대로 실패다. 재인식 상한 도달 · 근거 부족은 실패 사유가 아니며 기존 처리로 진행한다. [사용자 결정 2026-10-27]
- **정렬 · 식별자** — 최종 영역을 PaddleX `SortQuadBoxes`와 같은 규칙으로 정렬하고 `reg_0001`부터 다시 매긴다. 영역의 text · score · poly는 고른 검출 그대로다(재인식으로 교체된 영역은 위 "교체"의 값). 짧은 섹션은 호출별 중복 제거 뒤 엔진 순서를 유지한 채 `reg_0001`부터 다시 매긴다. [`dev.md` 3절] [사용자 결정 2026-10-13] [사용자 결정 2026-10-27]
- 코드: 호출별 중복 제거 · polygon geometry · crop 구성 · 판독 변화 설명은 `pipeline/stages/ocr_overlap.py`, 흐름 연결은 `ocr_tile.py`, 인식 전용 호출은 `ocr.PaddleOcrEngine.recognize_crops`(PaddleX OCR 파이프라인의 `text_rec_model`을 그대로 쓴다, 라이브러리 수정 없음). 구현 · 검증 상태는 `status.md` ② 행.
- 테스트 `tests/test_pipeline_ocr_tile.py`(중복 제거 · 겹친 검출 재인식의 타일 흐름 연결 포함) · `tests/test_pipeline_ocr_overlap.py`(중복 제거 · geometry · 판독 변화 설명 · 후보 제외). 타일 계획 · 설정 검증 · 좌표 복원 · 동등 판정 · 보완 OCR · 해결 판정 · 숫자 값 확인 · 진단 · 검증 현황 · 알려진 한계의 원문은 archive 7.9절.

## 8. AI가 넘기는 값 · 받는 값 (하류 경계)

| 하류 단계 | AI가 넘기는 것 | AI가 받는 것 | 담당 | 출처 |
|---|---|---|---|---|
| ⑨ 조판·렌더 | ⑥ 배경, ⑦ `style`, ⑧ `trans_1`, 원본 `bbox` | — | FE 조판·측정 / BE 입력 구성·호출·채택·저장 / AI 산출물·기대 사례·FE 측정 결과 기반 자동 조정/경계 판정 함수 | [개발계획 2.2, 4.2] [`contract.md` 6.4·6.7] |
| 검수 | 확인 필요 신호의 근거(`compliance_flags` · 라벨 · 섹션 판정 · 인식 경고) | 번역문 수정 → AI 규제·용어 재검증(규칙 검사 + LLM 규제 판정 — BE 연결 시점 미정, [통합 D12]) **+ 렌더 갱신** / N5 박스·배율만 변경 → AI 재검증 없음 **+ 렌더 갱신**. 상태·revision 규칙은 `contract.md` | FE·BE·AI | [개발계획 2.2] [계약 9장] |
| 출력 분할 | 절단 가능 지점(섹션 경계·블록 여백 좌표) | — | 절단·장수 결정·파일 분할은 BE | [개발계획 3.1] |
| 저장 | — | — | BE (`stack_offset` · `order_no`) | [계약 3.3] |

- 검수 신호(`SignalCode`)는 API 소유. AI는 근거만 저장한다. [계약 7장]
- 로고 매칭 실패 신호·인페인팅 잔존율 신호는 MVP 이후. [개발계획 2.2]

## 9. 미결 항목

미결의 정본은 `open-questions.md`다. 이 문서의 `미정` · `BE 확인 필요` 표기는 그 번호를 가리킨다. 이전 미결 목록 원문은 `archive/pipeline-v1-detail.md` 9절.

## 10. PM 최종 범위와 운영 인계

- RG-021/022는 원문 수치를 그대로 옮기고 조건부 사전 경고로 확인받는다. 빈칸 템플릿·시험값 입력/검증을 이번 번역 선행조건으로 두지 않는다. [통합 D9]
- N1 기존 동의에 외부 AI 전송 고지를 추가하고 유료 등급 키만 사용한다. 실제 등급은 확인 작업이며 제공자·모델·항목 변경 시 고지를 갱신한다. [통합 D9]
- 자동 만료 없이 작업이 있는 동안 보존한다. 전체 취소는 콘텐츠 포함 감사/인계/중간 자료까지 삭제한다. GPU 정리는 기존 채택/원격 복구 확인과 취소 삭제를 구분해 적용한다. [통합 D9]
- 번역문 LLM 규제 판정은 AI 구현 대상이며(7.8절) D9-2의 1차 통합 제외는 유지한다. 규칙 검사 · LLM 판정의 BE 계약 검토와 연결은 BE 연동 작업 때 일괄 진행하고 시점 · 순서는 정하지 않았다(D12 보완 2). [통합 D12] [사용자 결정 2026-10-22]
