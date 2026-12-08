# dev.md — AI 파이프라인 개발 기반

> 성격: **레포 구조 결정의 정본.** 세 상위 정본(개발계획 · 스키마 계약 · PoC 요약)에 없는 사항이라 출처 태그 대상이 아니며, 이 문서가 소유한다(`README.md` 3절 예외와 같은 성격).
> 결정일: 2026-09-20 — `open-questions.md` #22 해결. 바꿀 때는 이 문서와 코드를 같은 커밋에서 고친다.
> 범위: 코드·설정·프롬프트 위치 / 단계 간 Python 타입 / 단계별 실행 / 샘플·확인 / 환경·의존성. 구현 현황과 인수인계는 `status.md`.
> 값의 의미·계산 규칙은 `contract.md`, 흐름은 `pipeline.md`. 여기서는 정하지 않는다.
> 이전 원문(당시 구현 상태 · 착수일 서술 포함): `archive/dev-v1-full.md` — 기본으로 읽지 않는다.

---

## 0. 결정 요약

| 정할 것 | 결정 | 절 |
|---|---|---|
| AI 코드·설정·프롬프트 위치 | `pipeline/` 패키지. 설정 `pipeline/config/default.toml`, 프롬프트 `pipeline/prompts/` | 1 · 2 |
| 단계 사이의 Python 입출력 타입 | `pipeline/types.py`의 pydantic 모델. 단계 = `run(입력 타입, cfg) -> 출력 타입`, JSON으로 그대로 저장·전달 | 3 |
| 단계별 실행 방법 | `python -m pipeline.run <stage>` — 파일 입출력. 서버·DB·큐 없이 한 단계만 돈다 | 4 |
| 샘플 입력과 결과 확인 | `pipeline/samples/<이름>/` 레이아웃 + `inspect` 오버레이 PNG | 5 |
| 실행 환경·의존성 | 3단계 requirements: 로컬 기본 / OCR(CPU) / GPU 서버 | 6 |
| 구현 현황 | `docs/ai/status.md`. 구현 상태가 바뀔 때만 갱신(`README.md` 6.2) | `status.md` |

## 1. 폴더 구조

```text
pipeline/                    AI 파이프라인 코드 (BE 코드 app/ 와 분리)
  __init__.py
  types.py                   단계 간 입출력 타입 — 3절
  errors.py                  AnalyzeError · 오류 코드 정책 [계약 8장]
  config.py                  config 로더 · --set override
  config/default.toml        실행 파라미터 정본 — 2절
  prompts/                   프롬프트 원문 (문서에는 경로만) — 2절
  vlm.py                     VLM·LLM 호출자(google-genai) · VlmError — ① 긴 구간 경계 선택 · ③ llm_assist · ③-1 · ④ 호출 · 재생(#37 · #41 · #60 · #66)
  dictionary.py              ③-1 · ③-1' 사전 데이터 스키마 · 로더 · 두 뷰(judge_view/policy_view) — 개발용 잠정 스키마(#60)
  data/dict/                 사전 변환 도구(tools/build_dict.py) · 합성 테스트 데이터(synthetic/) · README. 실제 값은 samples/local/dict/ (git 제외)
  stages/
    section_split.py         ① 섹션 분해
    ocr.py                   ② 텍스트 추출
    ocr_tile.py              ② 임시 분할(4,000px 초과 섹션) — 타일 계획 · 좌표 복원 · 겹침 중복 정리 · 겹친 검출 재인식 연결 · 보완 OCR(`pipeline.md` 7.9절). run() 없음, ocr.run()이 부른다
    ocr_overlap.py           ② 보조 — 호출별 명백한 중복 제거 · polygon geometry · 방향 보정 crop · 재인식 판독 변화 설명(`pipeline.md` 7.9절). ocr.py · ocr_tile.py가 부른다
    merge.py                 ③ 줄·문단 병합 + 역할 분류
    judge.py                 ③-1 AI 섹션 판정 — 개발용 경로(#60). 운영은 handoff/judgment.py
    policy.py                ③-1' 정책 적용 — 개발용 경로(#60). 운영은 handoff/judgment.py
    label.py                 ④ 제품 라벨 판정(#66)
    logo.py                  ⑤ 브랜드 로고 제외(#68, 모델 호출 없음)
    inpaint.py               ⑥ 인페인팅(`pipeline.md` 7.6절, 입력 검증 · 마스크 · 모델 인터페이스 · 합성)
    inpaint_lama.py          ⑥ LaMa 어댑터(`InpaintModel` 구현, iopaint 1.6.0 재현 · GPU · FP32). torch는 함수 안에서만 import
    inpaint_proc.py          ⑥ 모델 전용 자식 프로세스(spawn) — 시간 제한 · 강제 중단(`SubprocessInpaintModel`, 기본 팩토리가 사용)
    style.py                 ⑦ 스타일 추출(`pipeline.md` 7.7절, 핵심 계산 및 원본 섹션 이미지 읽기)
    translate.py             ⑧ 로컬라이징 번역 — 섹션 1회 호출 · 블록별 결과(3.2절). 선택 입력 `BrandContext`(브랜드 · 키워드)는 값이 있을 때만 페이로드 `brand` · 보충 프롬프트를 붙인다 — 인계 연결 전(`open-questions.md` #90)
    text_check.py            번역문 검사 — 규제 표현 영어 재대조 · 강제 용어(규칙 기반, 3.2절)
    translation_review.py    번역문 LLM 규제 판정 — 번역기와 독립(D12, `pipeline.md` 7.8절) · 분할 · 응답 검증
  matching.py                통합 매칭 · 겹침 억제 규칙(5.23, `match@2026-10-08.1`) — 운영 인계가 쓴다. 개발용 ③-1a 검출은 그대로
  glossary.py                ⑧ 용어집 선별 · 강제 용어 적용 대상(통합 D10, `glossary-select@2026-10-11.1`) — BE 공급과 번역문 검사가 같이 쓴다
  data/content_types.json    content_type 대응표(현지 8 + 규제 검출 1, D9-2) — 버전 · 해시가 입력 지문에 들어간다
  data/content_types_channel.json  채널 정책 항목 대응표(#102 · 별도 파일) — 채널 부분이 실린 묶음의 identity 에만 판 · 해시가 들어간다(본 대응표 지문 불변)
  data/policy_rules_channel.json   채널 정책 규칙 행(#102 · 별도 파일) — BE 가 채널 행이 실린 묶음에만 정책 규칙 verdict_map 끝에 덧붙인다
  data/style_defaults.json   역할별 스타일 기본값 설정 자료 정본(D11) — 디자인 토큰 · 사용자 승인 매핑 · 폰트 출처/해시
  data/fonts/                Pretendard OTF · LICENSE(OFL 1.1). 배치 · 검증 도구 fonts/tools/fetch_fonts.py(`be-handoff.md` 6절)
  aplus/                     A+ 규격 변경 템플릿 모듈(개발용 v1, 운영 계약 아님 — `aplus.md`, 남은 결정은 `open-questions.md` 2.9절). `pipeline.md` 단계표에 없는 묶음이라 stages/ 밖에 둔다
                             spec.py(규격 데이터 로더 · 조회) · content.py(슬롯 내용 검사 · 템플릿 한도와 가이드 상한 초과 표시) · label.py(섹션 내용 라벨 19종 — 상품 1회 호출 · 라벨 → 7칸 후보) · plan.py(7칸 구성 — 모델이 템플릿 · 블록 ID · 사진 자리를 고르고 코드가 번역문 그대로 순서 · 한도 · 재료 규칙을 강제. 블록 역할 → 칸 표(규격 데이터 `block_roles`)를 강제하고 `label`은 블록에서 받지 않는다 — `open-questions.md` #94) · cutout.py(이미지 칸 누끼 — 7칸 구성이 누끼를 요청한 사진만, 글자 지운 섹션에서 넓혀 잘라 전경 분리 · 알파 정리 · 다시 자르기. 전경 분리 모델은 주입하며 기본 어댑터는 rembg — #98) · compress.py(압축(2차 번역) — 7칸 구성 결과에서 권장 길이(템플릿 한도) × `aplus_compress.over_ratio`를 넘은 글 칸만 모델이 줄여 쓰고 코드가 글자 수를 세어 그 길이 안의 답만 채택, 규제 행을 받으면 그 영어 표현을 모델에 주고 새 규제 매칭이 생긴 답은 채택하지 않음, 못 맞춘 칸은 1차 번역 그대로 — `aplus.md` 4.7 · #94) · recheck.py(압축 뒤 규칙 검사 — 압축이 문구를 바꾼 칸에 `stages/text_check.py`의 번역문 규칙 검사를 그대로 돌려 기록만 한다. 모델 호출 없음 — `aplus.md` 4.8 · #96) · typeset.py(넘침 조판 자동 조정 — 원본 경로 자동 조정 `handoff/typeset_adjust.py`를 모듈 한 장에 맞춰 감싼다. 사진 · 장식은 장애물, 1B는 글 상자 구역 안, 그 밖은 모듈 가장자리 여백(`aplus_typeset.*`) 안. 문구는 슬롯 내용에서 읽고 글 칸 상자 · 스타일 · 사진 자리와 측정기는 호출자가 넣는다. 결과는 dict 기록 — `aplus.md` 4.9 · #97). 렌더는 범위 밖(검수 도구는 `docs/ai-experiments/tools/aplus_review/`)
  data/aplus/spec.json       A+ 규격 데이터 정본(개발용 v1, #100) — 템플릿 14개의 치수 · 필수 칸 · 배치 변형 · 템플릿 한도와 대응 모듈 필드, 가이드 상한 표(`module_spec` — 모듈 6종, 행마다 출처 · 확인일), 라벨 19종 → 7칸, 블록 역할 → 칸(`block_roles`). 출처 커밋 · 파일 해시 포함
  handoff/                   AI ↔ BE 운영 인계 어댑터(3.2절) — 요청 → StageReport, 결과 검증기, GPU 실행기, 계약 예제 생성.
                             style_defaults.py(D11 로더 · 폰트 검증 · 적용값 계산) · style_reference.py(참고 렌더, 운영 렌더 아님)
                             typeset_geometry.py(⑨ FE 측정 결과 해석 · 좌표 · 여백 한계 · 최종 출력 위치) ·
                             typeset_boundary.py(⑨ 배치 영역 넘침 · 섹션 잘림 · 최종 이미지 이탈 판정, 단독 호출) ·
                             typeset_adjust.py(⑨ 자동 조정 — 측정기는 호출자가 넣는다)
                             review.py(D12 번역문 LLM 규제 판정 · 지문) · check_aggregate.py(규칙 · LLM 두 축 집계, 파생 전용)
  analyze.py                 analyze() = ① → ② → ③ [계약 1.2]. ① 분해 실패 시 원본 전체 한 섹션 대체(D9-1)
  jsonio.py                  단계 JSON 읽기·쓰기 — 버전 확인 · image_path 해석 · 전환 · 고정 입력본 · 원자적 쓰기(⑤) — 3·5절
  pngio.py                   PNG 저장 공통 함수 — 기본은 Pillow 기본 저장 그대로, 계약 예제 생성만 무압축(OS 간 파일 해시 재현)
  run.py                     단계별 실행 CLI — 4절
  inspect.py                 결과 오버레이 — 5절
  samples/                   샘플 입력·기대 결과 — 5절
  requirements*.txt          환경별 의존성 — 6절
tests/test_pipeline_*.py     파이프라인 테스트 (루트 pytest가 함께 돈다)

tools/baseline/              격리 BE baseline 실행·입력 확인·평가 기록 도구 (pipeline/에서 import하지 않음)
tests/test_baseline_tools.py 모델·DB 호출 없는 준비·기록 도구 검증
tests/test_baseline_audit.py  집계·근거 연결·수집 오류 격리 회귀 검증
tests/test_baseline_consistency.py 기록·정정·CLI 비교 일관성 및 프로세스 격리 검증
gpu/                         GPU 서버 컨테이너·k8s (기존, gpu/README.md)
docs/ai/                     정본 문서
```

원칙:

- `pipeline/`은 `app/`(BE)을 import하지 않는다. BE(`app/`, 연결 지점은 `app/ai_adapters.py` · `app/flows/`)가 `pipeline`을 부르는 방향만 허용한다. S3·DB·임시 식별자→DB id 변환은 워커 몫이다(`contract.md` 1.1, `db-map.md` 2절).
- 단계 파일 하나 = `pipeline.md` 단계표 한 행. 파일은 `run()` 하나를 노출하고 타입은 `types.py`만 쓴다.
- 운영 인계 계층 `handoff/`는 단계 함수를 감싸며 `app/`을 import하지 않는다.

## 2. 설정과 프롬프트

**config** — `pipeline/config/default.toml`이 값의 정본이다(`README.md` 4.1).

- TOML 표 이름 = `pipeline.md` 3절 키의 접두어(`[ocr]` `split_threshold_px` ↔ `ocr.split_threshold_px`). 두 곳의 **키**는 항상 같아야 한다. 값은 config에만 두고 `pipeline.md` 3절은 의미 · 결정 상태만 적는다(`README.md` 4.1).
- 실험 중 값 변경은 `--set 표.키=값`(반복 가능)으로만 한다. 사용자가 "확정"이라고 말할 때만 config 값과 `pipeline.md` 3절의 결정 열을 함께 고친다.
- 파일에 없는 키는 **미정**이다. override로도 만들 수 없다(`ConfigKeyError`). 미정 키를 쓰려면 먼저 `open-questions.md`를 닫는다. `[section]`의 임계값·기준값은 키는 있으나 값이 잠정이다(#26). `[judge]` · `[policy]`는 설계 v1의 **실험 기준값**이며 판정 방식 채택(#5)은 실측 후다(#60).
- `judge.dict_dir`은 실제 사전 JSON의 **로컬 위치**(git 제외, `pipeline/samples/local/dict/normalized`)를 가리킨다. 테스트는 `pipeline/data/dict/synthetic`(합성, 실제 값 아님)만 쓴다. 상대 경로는 레포 루트 기준. 개발용 경로이며 운영 사전은 BE 고정 묶음이다(3.2절).
- 통째로 바꾸려면 `--config PATH`(실험용 사본). 사본은 커밋하지 않는다.

**prompts** — `pipeline/prompts/<단계>.md`. 파일명은 config의 `*.prompt_path`와 맞춘다. 원문은 여기에만 두고 문서에는 경로만 적는다(`README.md` 4.4). 예외: `merge_assist_region.md`는 설정 키 없이 `merge.xycut`을 켰을 때 `merge.prompt_path` 뒤에 붙는 보충 프롬프트이며 경로는 `pipeline/stages/merge.py`의 `REGION_PROMPT_PATH`가 가진다(`open-questions.md` #86).

**실행 기록** — 모든 CLI 실행은 출력 디렉터리에 `run.json`(config 스냅샷 · 입력 경로 · 프롬프트 해시 · 시작/종료 시각 `started_at`/`ran_at` · 소요 시간 `duration_s` · 커밋 `git_commit` · 추적 파일 변경 여부 `git_dirty`)을 남긴다. git을 쓸 수 없으면 두 값은 `null`. 워커 연결 시 이 값이 `event_log.payload`로 간다[계약 9장].

## 3. 단계 간 타입 (`pipeline/types.py`)

단계 함수(개발용 실행 · CLI가 쓰는 경로)와 타입이다. 함수의 세부 동작은 각 모듈 docstring과 테스트가 기준이다. BE가 부르는 운영 경로는 3.2절.

| 단계 | 함수 | 입력 | 출력 |
|---|---|---|---|
| ① 섹션 분해 | `stages.section_split.run(src, cfg, out_dir, vlm=None)` | `SourceImage` | `SplitResult` (+ 섹션 PNG 파일 — 알파가 전부 불투명한 RGBA 섹션은 RGB로, 그 밖은 원본 모드로 저장. `pipeline.md` 7절). `vlm`은 호출자 주입(기본 `vlm.GeminiBoundaryPicker`). 긴 구간이 없으면 VLM을 부르지 않는다. VLM 실패는 `VlmError` |
| ② 텍스트 추출 | `stages.ocr.run(section, cfg, engine=None, diag=None)` | `Section` | `OcrResult`. 먼저 `ocr.validate_config(cfg)`(어기면 `ValueError`). `engine`은 호출자 주입(기본 `ocr.build_engine(cfg)`, 설정별 1회 생성). 높이 > `ocr.split_threshold_px`면 타일 OCR(`ocr_tile.run_tiled`, `pipeline.md` 7.9절). 실제 이미지 크기가 `Section`과 다르면 `IMAGE_OPEN_FAILED`(재시도 불가), 엔진 반환 형식 오류 · 미해결 타일 경계 충돌은 `OCR_FAILED`. 모든 섹션에 호출별 명백한 중복 제거를 적용한다. 엔진에 `recognize_crops(crops) → [(text, score)]`(인식 모델만 호출)가 있을 때만 타일 충돌의 겹친 검출 재인식을 하고, 없으면(주입 대역 등) 건너뛴다. 국소 재인식의 추론 예외 · 형식 오류도 `OCR_FAILED`(재시도 가능). `diag`는 타일 진단, 짧은 섹션은 중복 제거 기록(제거 · 판정 보류)이 있을 때만 채운다(계약 값 아님) |
| ③ 병합·역할 | `stages.merge.run(section, ocr, cfg, *, use_llm=True, llm=None, recorder=None)` | `Section` + `OcrResult` | `MergeResult`. 먼저 `validate_config(cfg)`(어기면 `ValueError`). `use_llm=False`면 `heuristic_v2`만(프롬프트 · API 키 불필요), `True`면 `validate_llm_config` 뒤 `llm_assist`(기본 `vlm.GeminiMergeAssistant`). `recorder`는 `merge.json_recorder(dir)`. 호출 · 응답 검증 실패는 `VlmError`(검증 실패는 하위 클래스 `LlmResponseError`) |
| ③-1 AI 섹션 판정(개발용) | `stages.judge.run(section, blocks, ctx, cfg, *, dicts=None, llm=None, recorder=None)` | `Section` + `TextBlock[]` + `JudgeContext` (+ 사전 핸들, 기본 `judge.load_dicts(cfg)`) | `JudgeResult`. 실패는 예외가 아니라 `status=failed` 결과. 검출만은 `judge.detect_only(...) -> DetectionResult`(판정 결과 아님 · `policy.run` 입력 불가). 운영 경로는 3.2절 `run_judgment` |
| ③-1' 정책 적용(개발용) | `stages.policy.run(judge_result, blocks, ctx, cfg, *, dicts)` | `JudgeResult` + 현재 섹션 `TextBlock[]` + `JudgeContext` + 사전 핸들 | `PolicyResult`. `JudgeResult`가 완료가 아니면 `incomplete`, `regulatory_class`가 None이면 `input_error`(둘 다 권고 · verdict 없음). `DetectionResult`는 `PolicyInputError`로 거부 |
| ④ 제품 라벨 판정 | `stages.label.run(section, blocks, cfg, *, llm=None, recorder=None)` | `Section` + 섹션의 `TextBlock[]` | `LabelResult`. 실패는 예외가 아니라 `status=failed`(`labels=None`), 입력 오류는 예외. `llm` 기본 `vlm.GeminiLabelAssistant`(재생 `vlm.ReplayLabelAssistant`), `recorder`는 `label.json_recorder(dir)` |
| ⑤ 브랜드 로고 제외 | `stages.logo.run(image_id, merged, label, brand_meta, cfg)` | 원본 이미지 식별자 + `MergeResult` + 같은 섹션의 `LabelResult` + 브랜드 자료 dict + 설정 | `(LogoResult, 기록 dict)`. 모델 호출 · 파일 입출력 없음. 먼저 `validate_inputs`(어기면 `LogoInputError`, 결과 없음). 실행 계층은 `run.execute_logo` |
| ⑥ 인페인팅 | `stages.inpaint.validate_inputs(...)` → `build_masks(plan)` → `apply(image, plan, masks, model)` | 원본 이미지 식별자 + `Section` + 실제 이미지 (W, H) + `MergeResult` + `LabelResult` · `LogoResult` · ⑤ 기록 + 설정 / 합성은 (H, W, 3) uint8 RGB 배열 + `InpaintModel` | `SectionPlan` → `SectionMasks` → `ApplyResult`. 입력 오류 `InpaintInputError`, 모델 오류 `InpaintModelError`. 기본 팩토리 `build_model`은 spawn 자식 프로세스(`inpaint_proc.SubprocessInpaintModel`)에서 `inpaint_lama.LamaModel`을 만든다 — torch · 가중치 없음은 `ModelNotAvailable`, 시간 초과 · 초기화 실패는 `InpaintProcessError`. 실행 계층 `run.execute_inpaint`(끝날 때 `close()`) |
| ⑦ 스타일 추출 | `stages.style.extract(image_id, section, image, merged, label, logo, logo_record, cfg)` / `stages.style.run(image_id, section, merged, label, logo, logo_record, cfg)` | 원본 이미지 식별자 + `Section` + 원본 섹션 이미지 RGB 배열(`run`은 `Section.image_path`를 읽음) + `MergeResult` + `LabelResult` · `LogoResult` · ⑤ 기록 + 설정 | `StyleResult`. 먼저 `validate_inputs`(어기면 `StyleInputError`, 결과 없음). 정상 입력의 색 추출 불가는 예외가 아니라 결과에 기록 |
| 초기 분석 | `analyze(sources, cfg, out_dir, *, use_llm=True, llm=None, vlm=None, fallbacks=None, ocr_engine=None, progress=None, merge_fallbacks=None)` | `list[SourceImage]` | `AnalyzeResult`, 실패는 `AnalyzeError`. ① 전에 ②③ 설정을 검증하고, ① VLM 실패는 원본 전체 한 섹션으로 대체해 `fallbacks`에 남긴다(#25). ③ 최종 504는 그 섹션의 `heuristic_v2` 결과로 진행해 `merge_fallbacks`에 남긴다(#37, `pipeline.md` 7.2절). 끝에 `block_key`를 실행 전체에서 다시 매긴다(아래 임시 식별자). `use_llm`이면 `out_dir/merge_debug/`(섹션 기록 · `block_keys.json`)를 남긴다. `analyze()` 재생은 없다 |

| 타입 | 필드 | 계약 |
|---|---|---|
| `SourceImage` | `source_image_id` `upload_order` `path`(로컬) | 1.1 · 3.1 |
| `Section` | `section_key` `source_image_id` `section_order` `top_offset` `height` `width` `image_path` | 1.1 · 3.1 |
| `SplitResult` | `source_image_id` `source_width` `source_height` `sections[]` | 1.1 |
| `OcrRegion` | `region_key` `text` `score` `poly` `bbox` | 2.5 |
| `OcrResult` | `section_key` `regions[]` — 0개면 빈 목록(오류 아님) | 2.5 · 8장 |
| `Line` | `line_key` `text` `bbox` `regions[]` | 2.5 |
| `TextBlock` | `block_key` `section_key` `block_order` `source_ko` `source_lines[]` `bbox` `role` `ocr_confidence` | 2장 · 2.1 · 2.5 |
| `MergeResult` | `section_key` `blocks[]` | 1.1 |
| `AnalyzeResult` | `sections[]` `blocks[]` `warnings[]`(`NO_TEXT_DETECTED`) | 1.1 · 8장 |
| `AnalyzeError` | `code` `retryable` `message` `source_image_id` — `IMAGE_OPEN_FAILED`(재시도 불가) · `OCR_FAILED`(가능) | 8장 |
| `ContentFinding` · `ContentFindings` | 계약 4.1의 6키(`finding_key` `content_type` `status` `evidence_block_ids` `evidence_source` `reason`) · `schema_version` + `findings[]` | 4.1 |
| `Match` · `Span` | **[개발용 잠정 · BE 합의 D13]** 규칙 매칭 근거 — `match_key` `finding_key` `dictionary_ref` `pattern` `block_key` `raw_span{start,end}`(원문 오프셋) `matched_text` | (계약 없음, #48) |
| `JudgeResult` · `JudgeChecked` | **[잠정]** `section_key` `status`(`ok`·`skipped`·`failed`) `content_findings`(failed면 `None`) `matches[]`(모두 finding에 묶여야 함) `checked`(사전 버전 · 해시 · 매칭 규칙 버전 · 검사 항목 · LLM 호출 여부 · **입력 블록 지문** `input_fingerprint`) `error` | 4.1(NULL) · #60 |
| `DetectionResult` | **[잠정]** ③-1a 검출 전용 출력 — `section_key` `status`(`detect_only`뿐) `matches[]`(`finding_key` 없음) `candidates`(항목 ID → `match_key` 목록) `checked`(`llm_called=False` 강제). `content_findings` 없음. 판정 결과가 아니며 `policy.run`이 거부한다 | #60 · `pipeline.md` 7.3절 |
| `JudgeContext` | **[잠정 · BE 합의 #47]** `regulatory_class`(None = 누락, `unknown`과 구분) `prev_section_text` `next_section_text` | #47 |
| `LabelDecision` · `LabelChecked` · `LabelResult` | **[잠정 · #66, 운영 계약 아님 #65]** 판정(`block_key` `is_product_label`(strict bool) `basis`: `vlm` · `blank_text`) · 검사 범위(`input_fingerprint` `llm_called` `sent_block_keys` `blank_block_keys`) · 결과(`section_key` `status`: `ok` · `failed` · `labels`(failed면 `None`) `checked` `error`(failed면 필수)). 분석 결과와 분리 — 원문 · 좌표 · 역할은 담지 않는다 | 2.2 · 2.4 · #66 |
| `LogoDecision` · `LogoResult` | **[잠정 · #68, 운영 계약 아님]** 판정(`block_key` `is_brand_logo`(strict bool 또는 null) `basis`: `product_label` · `empty_text` · `exact_match` · `no_match`, 값과 근거의 대응을 검증) · 결과(**전용** `schema_version` `LOGO_SCHEMA_VERSION="1"` `image_id` `section_key` `status`: `ok` · `failed` `decisions`(failed면 `None`) `error`(failed면 필수, ok면 `None`)). `is_excluded`는 없다 | 2.3 · 2.4 · #68 |
| `InpaintFiles` · `InpaintCounts` · `InpaintResult` | **[잠정 · 개발용 v1, 사용자 승인 2026-09-30, 운영 계약 아님]** 파일(`final_mask` · `protect_mask` · `background`, `--out` 기준 상대 경로 또는 None) · 개수(영역 분류별 · delete/protect/conflict/final 픽셀) · 결과(**전용** `schema_version` `INPAINT_SCHEMA_VERSION="1"` `image_id` `section_key` `mode`: `mask_only` · `inpaint` `status`: `masked` · `inpainted` · `unchanged` · `failed` `model_called`(strict bool) `files` `counts` `error`). 상태별 불변식을 검증한다(`pipeline.md` 7.6절) | 5.2 · 2.5 · #75 |
| `StyleResult` · `BlockStyle` · `RegionStyle` · `StyleCounts` · `StyleAlignDiag` · `StyleAlignSupport` · `StyleAlignScores` · `StyleLineAlignDiag` · `StyleOtsuDiag` · `StyleWeightDiag` · `StyleConfigSnapshot` · `StyleFingerprints` | **[잠정 · 개발용 v1, 사용자 승인 2026-10-06 · 정렬 v2 2026-11-05 · 굵기 v3 2026-11-26, 운영 계약 아님 #14 · #101]** 결과(**전용** `schema_version` `STYLE_SCHEMA_VERSION="3"` `image_id` `section_key` `config` `input_fingerprints`(blocks · label · logo · logo_record, 캐시 키 아님) `blocks`(③의 모든 블록, `block_order` 순)) · 블록(`block_key` `status`: `excluded` · `no_text` · `ok` · `partial` = 영역 측정 상태 · `excluded_reason` · `font_color` `bg_color` `est_font_px` `align` · `align_basis`: `section` · `align_diag`(섹션 기준: `section_width` `tolerance_px` `span_x1` `span_x2` `section_center` `support`(left · center · right 동료 `block_key`) `scores` · `lines` = 줄 진단(이전 규칙, 판정에 쓰지 않음): `align` `basis`(`estimated` · `default_single_line` · `default_tie`) `null_reason`(`no_candidate` · `no_text_lines`) `std_left` `std_center` `std_right` `tolerance_px` `candidates`) · `null_reasons`(null인 측정값 필드 → 사유, 정렬은 `no_anchor` · `align_tie` · `no_text_lines` · `excluded`) · `counts`(`regions` `measured` `color_failed` `blank_text`) · `regions`(줄 순 → 줄 안 영역 순, 제외 블록은 빈 목록)) · 영역(`region_key` `line_key` `score` `status`: `measured` · `color_failed` · `blank_text` · 측정값 · `color_error`: `single_class` · `border_tie` · `otsu`(`threshold` `dark_px` `light_px` `border_px` `border_dark` `border_light`)). 색 `"#RRGGBB"`, 크기 px 실수. 상태와 값 · 사유의 정합성, 섹션 안 지지 동료의 대칭 · 범위를 검증한다. **버전 호환**: `StyleResultV1` · `BlockStyleV1` · `StyleAlignDiagV1` · `StyleConfigSnapshotV1`은 스키마 1(2026-11-05 이전, develop `c980d13` 정의 그대로)의 고정본이다. 스키마 3(2026-11-26)은 스키마 2에 굵기를 더한 형식이다 — 블록 `font_weight`(100 · 300 · 500 · 700 · 900 또는 null, 사유 `small_glyph` · `no_weight_region` · `no_text` · `excluded`) · `weight_diag`(`min_glyph_px` `lines_used` `lines_small` `value`), 영역 `glyph_h` `stroke_ratio`, 설정 `weight_min_glyph_px` `weight_refs`. 스키마 2(굵기 없음)는 `StyleResultV2` · `BlockStyleV2` · `RegionStyleV2` · `StyleConfigSnapshotV2`이고 현재 형식은 그 하위 클래스다. `parse_style_result`가 `schema_version`(1 · 2 · 3)대로 검증한다 — 배포 전에 계산된 결과를 계산 당시 값 그대로 채택하기 위해서다. 버전 없음 · 알 수 없는 버전 · 형식 위반은 거부하며, 이전 결과를 새 형식으로 바꾸거나 새 정렬 근거 · 굵기를 채우지 않는다. BE ⑦ 채택(`StyleHandler`)은 거부를 `STYLE_RESULT_INVALID`(인계 거절 · 시도 실패 · 스타일 실패 후속)로 기록한다 | 1.3 · 2장 · #76 |
| `VerdictDraft` · `ConflictGroup` · `SuppressedMatch` · `PolicyApplied` · `PolicyResult` | **[계약 4.2 + 잠정]** verdict 후보(`verdict_status` `source_verdict_status` `finding_status` `problem_text` `alternative_expression` `basis_article` `evidence_url` `reason` `conflict_group`) · 충돌 집합 · 억제 매칭 · 적용 정보(`regulatory_class` `applied_classes` `dict_coverage` 버전 · 해시) · 결과(`status` ok가 아니면 권고 · verdict 없음). `verdict_type` · `exclusion_reason`은 BE 파생이라 없다 | 4.2 · #60 |
| `AplusModule` · `AplusItem` · `AplusText` · `AplusImage` | **[잠정 · 개발용 v1, 사용자 결정 2026-11-23, 운영 계약 아님]** A+ 모듈 한 장(970×300)의 슬롯 내용(**전용** `schema_version` `APLUS_SCHEMA_VERSION="1"` `template`(1A~7B) `layout` `mode`(`before_after`) `mirror` · 글 칸 `label` `headline` `subheadline` `body` · 이미지 칸 `image` `mark` · 반복 칸 `items`(`title` `body` `image` `color`)). 글 칸은 `text` + `origin_block_keys`(문구를 이룬 1차 번역 블록), 이미지 칸은 `section_key` + 섹션 로컬 `bbox` + `fit`(`contain` · `cover`) + `cutout`(누끼 요청). 타입은 형태만 정하고 템플릿별 규칙(필수 칸 · 항목 개수 · 변형)은 `aplus.content.validate_module`이 규격 데이터로 검사한다. 저장 · 인계 형식이 아니다 | (계약 없음, #93 · #97 · #100) |
| `AplusSectionLabel` · `AplusLabelChecked` · `AplusLabelResult` | **[잠정 · 개발용 v1, 사용자 결정 2026-11-23, 운영 계약 아님]** 섹션 내용 라벨(`section_key` `label`(규격 데이터 `labels`의 19종) `sub`(보조 0~2개) `confidence`: `high` · `low` `reason`) · 검사 범위(`input_fingerprint` `spec_version` `llm_called` `sent_section_keys`) · 결과(`status`: `ok` · `failed` · `labels`(failed면 `None`, ok면 보낸 섹션과 같은 순서 · 집합) `error`). 실패는 전체 실패다. A+ 모듈 안의 내부 계산이며 저장 필드가 아니다 | (계약 없음, #93) |
| `AplusPlan` · `AplusSlotPlan` · `AplusDropped` · `AplusPlanChecked` | **[잠정 · 개발용 v1, 사용자 결정 2026-11-23, 운영 계약 아님]** 상품 하나의 7칸 구성(`status`: `ok` · `failed` · `slots`(1~7 순서대로, failed면 `None`) `error`) · 칸(`slot` `template`(빈 칸이면 `None`) `why` `module`(`AplusModule`) `sources`(글 재료 섹션) `dropped` `flags`(코드가 바로잡았거나 확인할 점) `errors`(템플릿 규칙 위반)) · 넣지 않은 블록(`field` `block_keys` `reason`: `limit` · `not_candidate` · `already_used` · `unknown` · `role`). 호출 · 응답 구조 실패는 전체 실패, 칸 안의 규칙 위반은 그 칸의 `errors`(블록 글이 하나도 없는 위반 모듈은 만들지 않고 빈 칸 — `aplus.md` 4.1). 입력 블록은 `aplus.plan.TranslatedBlock`(쓸 수 있는 1차 번역 블록 — `block_key`는 실행 안에서 유일) | (계약 없음, #94 · #97) |
| `AplusCutout` · `AplusCutoutResult` | **[잠정 · 개발용 v1, 사용자 결정 2026-11-24, 운영 계약 아님]** 누끼를 요청한 이미지 칸 하나의 결과(`slot` `field`(`image` · `mark` · `items[i].image`) `section_key` `status`: `ok` · `failed` `source`: `erased`(글자 지운 섹션) · `original`(원본 섹션) `crop_bbox`(넓혀 자른 자리) `subject_bbox`(남은 대상의 자리, 둘 다 섹션 로컬) `image_path`(배경이 투명한 PNG) `width` `height` `flags` `error`) · 상품 하나의 결과(`items`(칸 순서 → 큰 사진 · 마크 · 항목 순, 요청이 없으면 빈 목록) `matting_config`(쓴 전경 분리 모델 설정)). 실패는 그 사진만이며 그 칸은 원본 크롭을 쓴다. 산출물 위치 · 저장 필드는 정하지 않았다 | (계약 없음, #98) |
| `AplusCompressResult` · `AplusCompressedField` · `AplusCompressChecked` | **[잠정 · 개발용 v1, 사용자 결정 2026-11-26, 운영 계약 아님]** 상품 하나의 압축 결과(`status`: `ok` · `failed` · `slots`(7칸 구성 결과에서 한도 안에 들어온 칸만 문구를 바꾼 것, failed면 `None`) `fields` `checked`(`input_fingerprint` `spec_version` `llm_called` `calls` `regulation_applied`(규제 행을 받아 반영했는지) `over_ratio`(적용한 비율)) `error`) · 대상 칸 하나의 기록(`slot` `field`(`headline` · `items[i].title` 형식) `origin_block_keys` `primary_text` `primary_chars` `max_chars`(템플릿 한도 = 권장 길이) `allowed_chars`(넘으면 안 되는 길이 — 권장 길이 × `over_ratio`, 가이드 상한 이하) `guide_max_chars`(가이드 상한) `outcome`: `compressed`(문구를 바꿈) · `kept`(1차 번역 그대로) `reason`: `fit` · `over_limit` · `declined` · `new_number` · `new_regulated`(1차 문구에 없던 규제 매칭) · `blank` · `call_failed` `answer_text` `answer_chars` `attempts`). 첫 호출 실패는 전체 실패이며 호출자는 7칸 구성 결과를 그대로 쓴다. `AplusModule` · `AplusText`의 모양은 바꾸지 않는다 — 어느 칸이 바뀌었는지는 `fields`로만 안다. 저장 · 인계 형식이 아니다 | (계약 없음, #94 · #97) |
| `AplusRecheckResult` · `AplusRecheckedField` | **[잠정 · 개발용 v1, 사용자 결정 2026-11-26, 운영 계약 아님]** 상품 하나의 압축 뒤 규칙 검사 결과(`status`: `ok` · `failed` · `fields` `terms_checked`(용어 목록을 받아 강제 용어를 검사했는지) `rules`(매칭 · 용어 규칙 버전) `error`) · 압축이 문구를 바꾼 칸 하나의 기록(`slot` `field` `block_key`(출처 블록) `text`(검사한 문구) `regulatory` · `terms` · `flags`(`stages/text_check.py`의 `check_block` 결과 그대로. `flags`에 `revision`은 없다) `complete`). 문구를 바꾸지 않는다. 사전 · 용어 데이터 오류는 전체 실패다. 저장 · 인계 형식이 아니다 | (계약 없음, #96 · #97) |

규칙:

- 좌표는 정수 픽셀, 섹션 안은 **섹션 로컬**. 원본 세로 = `top_offset + y`. `Section.image_path`는 ②·③-1·④·⑥·⑦이 그대로 읽는 잘라낸 섹션 이미지다.
- 임시 식별자: `sec_{source_image_id}_{order:02d}` · `reg_0001` · `line_001` · `blk_001`. 유일 범위(2026-09-27, `open-questions.md` #38 G): `section_key` · `block_key`는 한 실행 안에서 유일, `region_key` · `line_key`는 **섹션 안에서** 유일하며(② 구현과 고정 입력본 v1이 섹션마다 `reg_0001`부터 매긴다) 섹션 밖에서 참조할 때는 `(section_key, key)` 쌍으로 쓴다. ③ `merge.run`은 섹션 안에서 `blk_001` · `line_001`부터 매기고(CLI `merge` 1회 = 섹션 하나라 실행 안 유일), `analyze()`는 최종 순서(`upload_order` → `section_order` → `block_order`)로 `block_key`를 실행 전체에서 한 번 다시 매긴다(#38 H). `block_order`는 섹션별로 유지하며, CLI `merge` 출력과 `analyze.json`의 같은 블록은 `(section_key, block_order)`로 대응한다. 재부여 전에 `block_key`를 참조하는 결과가 생기면 같은 단계에서 대응표로 바꾼다.
- 모든 모델은 `extra="forbid"` — 계약 밖 키가 조용히 섞이지 않는다. `role`은 5종 Literal.
- 섹션 `range`는 통합 합의로 추가하지 않으며 `top_offset`·`height`에서 계산한다(#13 해결). `style` 운영 JSON은 여전히 미정(#14)이다. ⑦ 측정값은 `TextBlock`이 아닌 개발용 `StyleResult`(#76)에 둔다.
- 계약이 정한 계산만 도우미로 둔다: `ocr_confidence_of()`(영역 score 최솟값, 없으면 None) · `BBox.union()` · `BBox.from_poly()`.
- 직렬화는 `model_dump_json()`. **워커에 넘기는 형식 = `analyze()`가 반환하는 `AnalyzeResult`(파일로 쓰면 `analyze.json`)이며, 이 형식은 버전 `"1"` · 경로 변환 없이 모델 그대로다.** 단계 사이의 개발용 파일(`split.json` · `ocr/*.json` · `merge/*.json`)은 사람이 읽는 형식과 같고, 그중 `split.json`에만 아래 경로 규칙이 붙는다(2026-09-26 범위 분리 — BE 인계 형식은 바꾸지 않는다).
- **개발용 파일 읽기·쓰기는 `pipeline/jsonio.py`를 거친다**(`load_split` · `load_ocr` · `load_merge` · `write_model`). 로더는 모델 검증 전에 원본 JSON의 버전을 확인한다(버전 필드가 없으면 pydantic 기본값이 조용히 채우기 때문). `AnalyzeResult`는 이 로더의 대상이 아니다(파일 읽기 도구 없음 — PR 이전과 같음).
- **`split.json` `image_path` 기준(2026-09-23 결정, 2026-09-26 Split 한정으로 축소)**: `split.json`의 상대 `image_path`는 **그 JSON 파일이 있는 폴더 기준**이다. 절대 경로는 그대로 쓴다. 작업 디렉터리 기준으로 되돌아가 찾지 않는다(없으면 해석한 경로와 함께 실패). 쓸 때는 JSON 폴더 기준 상대 경로(`/` 구분)로 기록하고, 만들 수 없으면(다른 드라이브) 절대 경로. `load_split`이 돌려주는 `Section.image_path`는 절대 경로다. `write_model`은 상대화한 **복사본**을 쓰므로 넘겨준 `SplitResult`와 그 안의 `Section`(→ `analyze()`가 `AnalyzeResult`에 담는 같은 객체)은 바뀌지 않는다. `AnalyzeResult`·`analyze.json`에는 이 규칙을 적용하지 않는다.
- **버전 상수 두 개**(`pipeline/types.py`):
  - `SCHEMA_VERSION = "1"` — 공통 결과 버전. `AnalyzeResult` · `OcrResult` · `MergeResult`의 기본 출력. 타입을 호환 불가로 바꾸면 올리되, `AnalyzeResult`는 워커 인계 형식이므로 **BE 합의 없이 올리지 않는다.**
  - `SPLIT_SCHEMA_VERSION = "2"` — **Split 파일 버전.** `SplitResult`(① `section_split.run()`의 출력 타입이자 `split.json` 파일)에만 붙는 경로 규칙 버전이다. `SplitResult`는 `analyze()` 안에서만 쓰이고 워커에는 `sections`만 `AnalyzeResult`로 넘어가므로 인계 형식에는 들어가지 않는다. 워커가 `analyze()` 대신 단계 함수를 직접 부르는 방식은 계약에 없다(그럴 경우 이 버전 필드가 노출되므로 BE 확인 필요 #35).
  - 계약(`contract.md` 4.1 · 6.1)의 `schema_version`은 DB에 저장하는 JSON의 구조 버전이며 위 두 상수와 **다른 것**이다. 이름이 같아 생기는 혼동과 인계 형식의 경로 규칙은 `open-questions.md` #35(BE 확인 필요).

  | 타입 | 기본 출력 버전 | 로더 읽기 허용 | 경로 규칙 |
  |---|---|---|---|
  | `SplitResult`(`split.json`) | `"2"` | `"2"`만 — `"1"`(옛 상대 경로 = 작업 디렉터리·레포 루트 기준)은 거부, `convert-split`·`freeze-input`으로 전환(4절) | JSON 폴더 기준 |
  | `OcrResult` · `MergeResult` | `"1"` | `"1"` · `"2"`(2026-09-23~25 사이 생성된 파일, 구조 동일) | 없음 |
  | `AnalyzeResult`(`analyze.json`) | `"1"` | 로더 대상 아님(PR 이전과 같이 모델 그대로 쓰고, 읽기 도구 없음) | 없음 |

  버전 필드가 없거나 표에 없는 버전이면 `SchemaVersionError`. 원본 실측 출력(버전 1 `split.json`)은 전환하지 않고 보존한다.
- **② `score`**: `stages/ocr.py`는 영역 `score`에 PaddleOCR `rec_scores[i]`(인식 신뢰도)를 넣는다. 2026-10-06 통합 D3에서 공유 정의를 영역별 텍스트 인식 신뢰도(0~1)로 합의했다(`contract.md` 2.5, #34 해결). 과거의 구현값 유지 승인과 이번 계약 합의를 구분한다. ⑥의 0.5 설정은 유지하며 품질 검증을 뜻하지 않는다.

### 3.1 운영 워커 인계

- 운영 호출 경계는 `analyze()` → `AnalyzeResult` 버전 1이다. 현재 함수 시그니처·출력 모델을 변경하지 않았다. 호출자는 원본과 out_dir을 실행 환경의 절대 경로로 준비하고 반환 section.image_path를 검증한다. 개발용 split.json의 상대 경로 규칙을 AnalyzeResult에 적용하지 않는다. 호환 규칙 변경은 BE 합의 후 버전에 반영한다. [통합 D3]
- 워커가 파일 준비·결과 검증·업로드·DB 저장을 담당한다. 다른 서버에서 후속 단계를 수행하면 그 환경의 로컬 경로를 준비해야 하며 이전 절대 경로를 공유 주소로 쓰지 않는다. 임시 키의 분석 실행 범위와 줄·영역의 섹션 내 유일성은 유지한다. 모르는 키는 저장 실패다. [통합 D3]
- 운영 사전은 BE가 DB 적재본으로 만든 고정 실행 묶음이다. `pipeline/dictionary.py`와 `build_dict.py`는 개발용 파일 로더·xlsx 변환 도구이고, 운영 묶음의 AI 입력 검증은 `pipeline/handoff/bundle.py`(3.2절)가 한다. 기존 개발 묶음을 실행 중 다시 대조하거나 최신 DB를 AI가 읽지 않는다. [통합 D5]
- 필드별 공급처, DB에 없는 필수값의 처리, 정책 규칙 공급·버전·해시, 일관된 조회·대상 행, 대체 표현 변환, 묶음·스냅샷 보존과 삭제 후 참조는 구현 전 명세다. 현재 개발용 형식에 맞추려고 값을 추정·생성하지 않는다. 대체 표현은 규칙 합의 전 임의 분할하지 않고 합의 후 BE 공급 계층에서 한 번 변환한다. [통합 D5]

**개발용 동작과 운영 경로의 차이**: `content_type=사전 ID`와 개발용 Match · 예외 쌍 · `conflict_group`은 운영 계약이 아니다. 운영 경로(`handoff/judgment.py`)는 content_type 대응표(현지 8 + 규제 검출 1)로 섹션 · 항목당 finding 1건과 복수 근거를 내고, 원문 코드 포인트 `[start,end)` · 매칭 문구 · 당시 원문 · 억제 관계를 audit 재료로 인계한다(D9-2). 개발용 `stages/judge.run` · `policy.run` · CLI는 바꾸지 않았다. 재분석 실패 시 기존 저장본 보존은 BE 저장 책임이다. 상세 계약은 `contract.md` 4.4·4.5.

### 3.2 운영 인계 어댑터

D9와 5.24~5.32의 BE·AI 합의를 코드로 옮긴 경계다. 아래 표의 인계 함수는 **요청 dict → `StageReport`** 인터페이스이며, 호출자는 채택 전에 `pipeline.handoff.validate.validate_report(report, request)`로 검사한다(빈 목록 = 통과). 인계 함수는 예외를 밖으로 던지지 않고 실패도 보고로 돌려준다. BE가 이 인터페이스를 쓰는 단계와 단계 함수를 직접 부르는 단계는 다음 문단이 구분한다. 계약 예제(정상 · 생략 · 실패 · 부분 실패 29건)는 `pipeline/samples/handoff/`이며 `python -m pipeline.handoff.examples --out pipeline/samples/handoff`로 다시 만든다(테스트가 커밋본과 대조).

BE의 실제 연결 지점: ③-1 · ⑧은 이 인계 함수(`run_judgment` · `run_translate`)를 `app/ai_adapters.py`에서 부르고, ⑥은 GPU 워커(`app/flows/gpu_worker.py`)가 `GpuInpaintRunner`(내부에서 `run_inpaint`)를 부른다. ①~③ · ④ · ⑤ · ⑦은 `app/ai_adapters.py`가 `analyze()` · `stages.label` · `stages.logo` · `stages.style`을 직접 부른다 — 아래 표의 `run_analyze` · `run_label` · `run_logo` · `run_style`은 BE가 쓰지 않는 인계 함수다. 번역문 검사(`run_text_check` · `run_translation_review` · 지문 · 집계, D12)는 BE에 연결하지 않았으며, 아래 표는 현재 AI 내부 요청·보고 형식이다. 최신 BE–AI 채택 원칙은 `contract.md` 5.3, 외부 스키마·연결 상세는 `be-handoff.md` 8.12를 따른다. 고정 요청 manifest 검증을 현재 의미 입력의 check.inputKey 비교와 구분한다.

| 단계 | 함수 | BE 공급 입력(요청 키) | 보고 payload · 산출물 |
|---|---|---|---|
| 공통 | — | `contract_version`(`handoff@2026-10-08.1`) · `execution_id` · `attempt_id` · `stage` · `input_snapshot_id`(선택) · `expected_input_manifest_sha256`(선택, 주면 AI가 대조) | `outcome`(completed · skipped · failed) · `target_count` · `skip_reason` · `failure`(`kind` · `retryable` 후보 · `message` · `targets`) · `input_manifest`와 JCS SHA-256 · `implementation` · `artifacts`(절대 경로 · 바이트 · SHA-256 · 형식 · 크기) · `source_refs` |
| ①②③ | `handoff.analysis.run_analyze` | `sources[]`(`source_image_id` · `upload_order` · 절대 `path` · `sha256`) · 새 `out_dir` · `use_llm` | `analyze_result`(AnalyzeResult v1 그대로) · `split_fallbacks`(① 대체 기록) · `merge_fallbacks`(③ 최종 504 섹션 대체 기록) · `summary`, 산출물 `section_image`(부분 키 = section_key). 실패면 계약 8장 코드는 `payload.analyze_error` |
| ③-1 · ③-1′ | `handoff.judgment.run_judgment` | `target_country` · `regulatory_class`(4값, 미선택은 BE가 차단) · `analyze_result`(실행 전체 — 앞뒤 문맥용) · `target_section_keys`(선택, 섹션별 시도 · 재시도의 판정 대상, 없으면 전체) · `section_images{판정 대상 section_key: {path, sha256}}` · `bundle`(아래) | 섹션마다 `content_findings`(6필드) · `verdicts` · `bucket_recommendation` · `recommendation_basis` · `local_status`(completed · failed · not_checked) · `audit`(검사 범위 · 사전 스냅샷 · 원시 매칭 · 억제 · finding↔사전↔매칭↔판정 · 당시 원문) |
| ④ | `handoff.downstream.run_label` | `section` · `section_image` · `blocks` | `decisions` · `label_result`와 JCS SHA-256(⑤⑥⑦ 입력) |
| ⑤ | `run_logo` | `image_id` · `section_key` · `blocks` · 채택된 `label_result`+해시 · `brand`(`brand_id` · `name_ko` · `name_en` 스냅샷) | `decisions` · `logo_result` · `logo_record`와 각 해시 |
| ⑥ | `run_inpaint` | `section` · `section_image` · `blocks` · 채택된 ④⑤ payload 3개+해시 · 새 `out_dir` · `limits`(선택, BE 운영 시간 제한) | 산출물 `background` · `delete_mask` · `protect_mask`, payload 영역 분류 · 사유 · 집계. 빈 최종 마스크는 skipped + 원본 배경 `source_ref` |
| ⑦ | `run_style` | ⑥과 같은 입력(배경 결과 불필요) | 대상 블록별 `font_color` · `bg_color` · `est_font_px` · `align` · `align_basis` · `font_weight` · `null_reasons` · 제외 블록 목록 |
| ⑧ | `handoff.translation.run_translate` | `target_country` · `target_lang` · `regulatory_class` · `section_key` · `blocks`(섹션 전체 문맥) · `targets[{block_key, revision}]` · `preserved[]`(채택된 성공분 참조) · `instructions[{block_key, external_id, matched_text}]` · `glossary{status, version, terms[]}`(BE가 이번 대상 블록에서 선별한 목록, `pipeline/glossary.py` · 통합 D10) · `bundle` | 대상 블록별 `outcome` · `trans_1` · `translation_sha256` · `source_sha256` · `input_revision` · `applied_instructions` · `error` |
| 검사 | `run_text_check` | 위와 같은 묶음 · 용어 + `targets[{block_key, revision, text}]` | 블록별 compliance_flags 후보 · 용어 검사 상태 · `complete`(검사 범위 완결성) · `placeholder_leaks` |
| LLM 판정 | `handoff.review.run_translation_review` (D12) | `target_country` · `target_lang` · `regulatory_class` · `section_key` · `blocks`(섹션 전체) · `targets[{block_key, revision, text, is_product_label, is_brand_logo}]` · `context[{block_key, revision, is_product_label, is_brand_logo}]` · `bundle`. 라벨 · 로고는 BE 공급 계약 후보(누락을 false로 추정하지 않음) | `scope`(검사 · 참고 · 범위 밖 항목, 분류 근거, 쌍 수) · `supplied_items`(공급 스냅샷) · `context_sha256` · `chunks` · 블록별 `judgments` · `flags` · `counts` · `result_sha256`. 실패면 `chunks` · `non_adoptable_diagnostics` 또는 `size`(`contract.md` 5.3) |
| 지문 | `handoff.review.review_manifest` · `handoff.translation.text_check_manifest` | 각 단계 요청과 같은 형식(LLM은 `cfg`도) | 실행 없이 `(input_manifest, sha256)`. 고정 요청 · 시도 검증용(revision 포함) — BE가 등록 때 고정한다 |
| 검사 의미 키 | `handoff.translation.text_check_input_keys` · `text_check_input_key_material` | 규칙 검사 요청과 같은 형식 | 블록 키 → 의미 입력 키(64자 16진 · 불투명) · 키 재료. revision · 배치 · 참고 용어 · 다른 블록 문구 제외, 용어 공급 실패에도 계산(`contract.md` 5.3) |
| LLM 판정 의미 키 | `handoff.review.review_input_keys` · `review_input_key_material` | LLM 판정 요청과 같은 형식 + 설정 | 대상 블록 키 → 의미 입력 키(64자 16진 · 불투명) · 키 재료. 섹션 전체 문맥 포함(revision 제외) · 적용 분류 밖 행 · 현지 사전 · 시도 식별 제외, 잘못된 입력은 ValueError(`contract.md` 5.3) |
| 용어 블록별 공급 | `pipeline.glossary.select_by_block` · `select` | 대상 블록 `[(block_key, source_ko)]` · `Entry(… term_kind)` | `Selection`(블록별 최종 유효 ID · 충돌 제외 기록 · 합집합 · 합집합 충돌). `select`는 현행 단일 목록(블록 간 혼재는 공급 실패, `contract.md` 5.1.1) |
| 집계 | `handoff.check_aggregate.aggregate_block_checks` | 블록 · 검사 항목 ID(`review.check_item_ids`) · 활성 검사 `active_checks`(`("rule",)` 또는 `("rule", "llm")`, 기본값 없음) · 활성 검사별 `CheckInput`(BE 작업 상태 · 고정 지문 · 현재 지문 · 채택 결과, 시도 없음은 `none`) · 비활성 검사는 `None` | 검사별 `active` · `run_state` · `freshness` · `scope`, 항목별 rule × llm 두 축(비활성 `inactive`), allowed 참고 · 강제 용어 별도 구역, `checks_settled`(활성 검사의 처리 종료 여부만) |
| GPU | `handoff.gpu.GpuInpaintRunner` | BE 제어 인터페이스 구현(`ControlClient` Protocol: 권한 획득 · 갱신 · 업로드 URL · 인계 등록 · 상태 조회)과 권한의 `heartbeat_interval_s` · 입력 내려받기 참조 | 업로드 목록 + 보고를 인계 등록. 상태가 verified · adopted · discard일 때만 로컬 정리(rejected는 보관), 전체 취소는 `purge_job`. 추론 실패 · 시간 초과로 닫힌 모델은 버리고 다음 시도에서 새로 만든다 |

**고정 사전 묶음(`bundle`) 형식** — `bundle_id` · `bundle_sha256`(이 키를 뺀 묶음 객체의 JCS SHA-256, JCS 구현은 `pipeline.handoff.canonical` 하나로 쓴다) · `target_country` · `regulation{version, entries[]}` · `local{version, entries[]}` 또는 `local=null` + `local_unavailable{reason}`(현지 사전 조회 실패) · `rules`(저장소 운영 규칙 `pipeline/data/policy_rules.json` 그대로, `bundle.load_policy_rules()`; 적용 분류는 네 값 모두 `common` 포함). 규제 행: `external_id` · `regulatory_class` · `source_expression` · `variant_ko[]` · `variant_en[]`(DB `forbidden_en`, NULL이면 `[]`) · `alternative_expression`(BE가 #71 규칙 — `;`로 나누고 조각 앞뒤 공백 제거 — 으로 나눈 배열. AI는 나누지 않은 원문 문자열도 받지만 정책의 "대체 표현 있음"과 스냅샷에만 쓰고 ⑧ 표현 지시로는 거부) · `verdict_status`(DB 서비스 값 `allowed` · `conditional` · `regulated`; 시트의 rewritable은 `regulated` + 대체 표현 + `source_verdict_status=rewritable`) · `source_verdict_status`(없으면 null) · `reason` · `evidence[]`(`external_id` · `source_type` · `document` · `quote` · `article` · `url` · `is_primary`; 대표 근거는 최대 1개, 표시용 조문 · 링크는 대표 근거에서, 전체는 스냅샷에 보존) · `confirmed_date`. 현지 행: `external_id` · `item`(DB `source_expression`) · `patterns[]`(`variant_ko`) · `verdict_status` · `exclusion_context` · `keep_context` · `seller_message`(`reason`) · `confirmed_date`. `cultural` 행은 BE가 공급 전에 뺀다. 현지 행의 external_id 집합은 `pipeline/data/content_types.json`의 8개와 같아야 한다. DB PK는 넣지 않고 BE가 external_id→PK를 변환한다. BE 확인 결과(PR #55 코멘트)에 따른 형식이다.

**BE가 채택 전에 확인할 조건**(검증기가 실행한다): 식별(실행 · 시도 · 단계 · 스냅샷) 일치 · 고정 지문 일치 · 산출물을 다시 잰 바이트 · SHA-256 · PNG 크기 · 요청 키와 결과 키의 정확한 대응(누락 · 중복 · 모르는 키 거절) · ①②③ 섹션마다 이미지 산출물 · ③-1 현지 완료면 8항목 finding 정확히 하나씩, 실패 · 미검사면 현지 finding 없음 + 사유, 실패 섹션은 제외 권고, 규제 검출 finding은 섹션당 1건 이하, `matched_text == 당시 원문[start:end]`, 목록 밖 content_type 거절 · ④⑤ 결과 해시 · 라벨 true면 로고 null · ⑥ completed는 배경 + 두 마스크, skipped는 두 마스크 + 입력 이미지 해시와 같은 원본 배경 참조 · ⑦ NULL 값과 사유 일치 · ⑧ 대상 키 집합 일치, 성공은 비공백 번역문과 해시, 실패 블록 번역문 없음, `failure.targets` = 실패 블록 · 검사 결과의 revision · 문구 해시 일치, 매칭 구간 = 번역문[start:end], 적용 분류 항목 집합, 억제 이후 유효 매칭 = 규제 flag, 미적용 용어 = 강제 용어 flag, `complete` 일관성 · LLM 판정은 scope · 공급 스냅샷 · 문맥 지문 재계산 일치, 모든 (대상 × 검사 항목) 쌍 정확히 1건, 판단 조합 규칙, 위치 대조, 묶음 밖 근거 참조 거절, flag 파생 일치, 실패 보고에 판정 없음(부분 채택 없음) · 실패 분할 상태와 retryable(잘림은 false) 일치(D12) · 규칙 검사는 원문 기준 적용 대상 강제 용어가 빠짐없이 검사됐는지와 같은 입력으로 다시 계산한 결과 전체 대조 · LLM 판정의 `chunk_index`가 그 블록 · 항목을 포함한 검증된 분할을 가리킴, 분할 기록 형식(index 0..n-1 · 상태 · 범위) · 결과 종류별 payload 허용 필드와 블록 · 판정 · 위치 · 분할 · 진단 필드 고정(D12). 집계(`aggregate_block_checks`)는 넘겨받은 결과의 `block_key` · LLM 실패 `scope.target_keys`를 집계 대상 블록과 대조한다. `run_translation_review`는 API 키를 실제 호출 직전에만 확인한다(호출 없는 생략 · 범위 0개 · 입력 상한 초과는 키 없이 보고). 실패 보고는 성공 자료가 없다는 이유로 거절하지 않는다. 보고의 경로가 다른 서버 경로면(GPU 산출물을 EC2 스테이징에 내려받은 경우) `validate_report(..., local_paths={(kind, part_key): 경로}, allowed_root=작업 폴더)`로 측정 경로를 바꾼다 — 대체 경로는 허용 폴더 안이어야 하고 모든 산출물에 있어야 한다.

**결과 해석 규칙**: completed는 단계 계산 완료이며 화면 전이가 아니다. ③-1 보고는 현지 실패 섹션이 있어도 completed이고(D9-1: 실패 섹션 제외 후 N3), 묶음 손상 · 충돌 · 규제 검출 불가만 보고 전체 failed다. ⑧ 일부 실패는 failed + 성공분 payload(시도 failed, 성공분 보존, 5.32)이고 대상 전부 실패도 failed다 — 성공 0건 판단과 N4 재시도는 BE가 한다. ⑥ `limits`를 주지 않으면 config 개발값을 쓰고 `implementation.limits.source=dev_config`로 남긴다(운영 최댓값 아님). 실패 분류 `failure.kind`는 AI 인계용이며 오류 코드 문자열 · 재시도 한도는 BE가 매핑한다.

## 4. 단계별 실행

레포 루트에서 실행한다. 모든 하위 명령은 `--config PATH`와 `--set 표.키=값`을 받는다.

| 명령 | 하는 일 | 출력 |
|---|---|---|
| `python -m pipeline.run config [--set ...]` | 유효 config 출력 | stdout |
| `python -m pipeline.run split --source IMG --out DIR` | ① | `DIR/split.json` · `DIR/sections/<key>.png` · `DIR/split_debug.json`(경계 결정 진단: 색 전환 후보와 기각 사유 · 빈 구간 병합(`empty_merged` 색 단계 · `empty_merged_after_vlm` 보정 뒤) · VLM 창별 호출·보정·폐기) |
| `python -m pipeline.run ocr --split DIR/split.json [--section KEY] --out DIR` | ② — 실행 구조는 아래 "② 실행 구조" | `DIR/ocr/<key>.json`(성공한 섹션만) · `DIR/ocr_debug/<key>.json`(타일 섹션은 성공 · 실패 모두, 짧은 섹션은 호출별 중복 제거 기록(제거 · 판정 보류)이 있을 때만) · `DIR/run.json` |
| `python -m pipeline.run merge --split DIR/split.json --ocr DIR/ocr/<key>.json --out DIR [--no-llm \| --llm-replay DIR0/merge_debug/<key>.json]` | ③. 기본은 `heuristic_v2` → `llm_assist`(API 키 필요). `--no-llm`은 `heuristic_v2`만(개발·실측용, 2026-09-27 결정). `--llm-replay`는 이전 기록의 응답을 API 호출 없이 재생 — 모델 설정 · 프롬프트 · 페이로드 SHA-256이 기록과 같아야 하고 응답은 같은 검증을 거친다. 둘을 함께 주면 인자 오류. 잘못된 `[merge]` 설정은 `ValueError`로 traceback과 종료 코드 1, 호출 · 응답 검증 실패와 재생 불일치는 종료 코드 4 | `DIR/merge/<key>.json` · `DIR/merge_debug/<key>.json`(LLM 실행 · 재생) · `DIR/merge_post_debug/<key>.json`(후처리 스위치를 켰을 때, `--no-llm` 포함) · `DIR/run.json`(`use_llm` · `llm_replay`) |
| `python -m pipeline.run analyze --source IMG [--source IMG2] --out DIR [--no-llm]` | ①→②→③. `--no-llm`은 ③을 `heuristic_v2`만(`merge`와 같음). 없으면 `llm_assist`까지(API 키 필요, 없으면 ① 전에 `ValueError`) | `DIR/analyze.json` · `DIR/merge_debug/`(LLM 실행) · `DIR/merge_post_debug/`(후처리 스위치를 켰을 때 — 섹션별 진단과 `block_keys.json`, `--no-llm` 포함) · `DIR/ocr_debug/`(타일 섹션 · 중복 제거 기록이 있는 짧은 섹션) · `DIR/run.json`(`use_llm`) |
| `python -m pipeline.run judge --merge DIR/merge/<key>.json --split DIR/split.json --out DIR [--llm-replay DIR0/judge_debug/<key>.json]` | ③-1 전체(개발용): 검출 → 맥락 판정(LLM, API 키 필요) → 조립. `--split`은 섹션 이미지 · 이웃 섹션용(앞뒤 문맥은 `--merge`와 같은 폴더의 이웃 `merge/<key>.json`에서 읽고 없으면 없음). `--llm-replay`는 이전 기록 재생(모델 설정 · 프롬프트 · 페이로드 · 이미지 해시 일치 필요). 판정 실패는 `status=failed`로 저장하고 종료 코드 4 | `DIR/judge/<key>.json`(`JudgeResult`) · `DIR/judge_debug/<key>.json`(페이로드 · 프롬프트 · 이미지 해시 · 모델 설정 · 원응답 · 검증 · 조립 결과) · `DIR/run.json`(`mode=full` · `status` · 사전 버전 · 해시) |
| `python -m pipeline.run judge --merge DIR/merge/<key>.json --out DIR --no-llm` | ③-1a **검출만**(개발용). `--no-llm`은 "규칙만으로 최종 판정"이 아니라 "후보 검출만"이다 — 출력은 `DetectionResult`(status `detect_only`, `content_findings` 없음)이며 `policy`의 입력이 될 수 없다. 사전은 `judge.dict_dir`(레포 루트 기준, 없으면 `DictionaryError`) | `DIR/judge_detect/<key>.json` · `DIR/judge_debug/<key>.json`(원시 매칭 · 사전 버전 · 해시 · 매칭 규칙 · 정규화 규칙) · `DIR/run.json`(`mode=detect_only`) |
| `python -m pipeline.run policy --judge DIR/judge/<key>.json --merge DIR/merge/<key>.json --regulatory-class cosmetic\|otc\|combination\|unknown --out DIR` | ③-1'(개발용). `--regulatory-class`가 없으면 `input_error`(사용자가 고른 `unknown`과 구분), `judge`가 failed면 `incomplete` — 둘 다 권고 없이 저장하고 종료 코드 2. 실측용 분류는 `docs/ai-experiments/2026-09-29_03-1-judge_regulatory-class-candidates.md`(사람 확인 전 가정) | `DIR/policy/<key>.json`(`PolicyResult`: verdict 후보 · 버킷 권고 · 억제 · 충돌 · 적용 정보) · `DIR/run.json`(`regulatory_class` · `status` · 사전 · 규칙 · 구현 버전) |
| `python -m pipeline.run label --merge DIR/merge/<key>.json --split DIR/split.json --out NEW_DIR [--llm-replay DIR0/label_debug/<key>.json]` | ④. 실행마다 새 `--out`(이전 `run.json` · `label/`이 있으면 `FileExistsError`). `--llm-replay`는 기록 재생(모델 설정 · 프롬프트 · 페이로드 · 이미지 해시 · 입력 지문 일치 필요, 응답 재검증). 판정 실패는 `status=failed`로 저장하고 종료 코드 4 | `NEW_DIR/label/<key>.json`(`LabelResult`) · `NEW_DIR/label_debug/<key>.json` · `NEW_DIR/run.json`(`status` · `llm_called` · `sdk` 재시도 정보) |
| `python -m pipeline.run logo --merge M.json --label L.json --brand-meta brand_metadata.json --image-id ID --out NEW_DIR` | ⑤. 모델 호출 없음, 이미지 · `split.json` 불필요, 섹션 키는 JSON에서 읽어 대조, 상대 경로는 실행 디렉터리 기준. `--out`이 이미 있으면 거부. 종료 코드는 ⑤ 방침(#68): **0 성공 · 2 입력 · 설정 오류(판정 결과 없음, `run.json`만) · 4 실행 · 저장 오류**. 결과 · 기록 · `run.json`은 임시 파일 → 교체 | `NEW_DIR/<ID>/logo/<key>.json`(`LogoResult`) · `NEW_DIR/<ID>/logo_debug/<key>.json` · `NEW_DIR/run.json`(상태 · 건수 · 입력 SHA-256 · 설정 · Git · Python · Unicode 버전) |
| `python docs/ai-experiments/tools/logo_run_driver.py --input <logo-input-v1> --brand-meta <brand-meta-v1> --out NEW_DIR` | ⑤ 실측 드라이버. 두 자료의 파일 집합 = 해시 목록(최상위 `SHA256SUMS` 제외, 목록 밖 파일도 입력 오류) · 연결 해시 · 브랜드 원본 목록 ↔ 개발 대상 · 전체 대상 입력을 사전 검사한 뒤 `MANIFEST.images[].sections`를 순서대로 판정. 실행 · 종료 코드는 CLI `logo`와 같은 `run.execute_logo` | CLI `logo`와 같은 배치(원본별 폴더) + `run.json`에 두 자료 버전 · `SHA256SUMS` 해시 · 대상 수 |
| `python docs/ai-experiments/tools/style_run_driver.py --input <downstream-input-v1> --out NEW_DIR (--section 원본/섹션 … \| --all)` | ⑦ 개발용 실행 도구(`pipeline.md` 7.7절). MANIFEST `images[].sections` 대상만(선택 대상이 그 밖이면 입력 오류), 계산은 `style.run`만 호출(원본 섹션 이미지). 사전 검사: `--out`이 있거나 입력본 안이면 아무것도 쓰지 않고 2 · 입력본 파일 집합 = 해시 목록(⑤ 드라이버와 같은 검사) · 선택 · 식별자 · split 섹션 · 설정(실패 → `run.json`만 · 2). 섹션 실패는 `input_error` · `failed` · `save_failed`로 기록하고 계속, 전체 `ok`(0) · `partial` · `failed`(4) | `NEW_DIR/run.json`(커밋 · 작업 트리 · 설정 · 선택 · 시각 · 섹션별 입력 해시와 상태) · `NEW_DIR/<원본>/style/<KEY>.json`(`StyleResult`) |
| `python docs/ai-experiments/tools/style_review_page.py --run DIR --input <downstream-input-v1> --out NEW_DIR` | ⑦ 정적 검수 페이지. 원문 · 좌표는 입력 merge에서 원본 + 섹션 + 블록 + 영역 키로 연결(대응이 어긋나면 그 섹션 오류 카드). 원본 섹션 · 블록 · 영역 crop, 색 견본 · `#RRGGBB` · 원본 px 크기 · 정렬과 근거 · 상태 · null 사유 · 진단. 품질 점수 · 자동 판정 없음. `--out`이 있거나 입력본 안이면 2 | `NEW_DIR/index.html` · `NEW_DIR/img/` |
| `python -m pipeline.run inpaint --mode mask-only\|inpaint --split IMG/split.json --section KEY --image-id ID --merge M.json --label L.json --logo G.json --logo-debug GD.json --out NEW_DIR` | ⑥(`pipeline.md` 7.6절). `--mode`는 필수(기본값 없음): `mask-only`는 마스크 · 진단만(인페인팅 아님), `inpaint`는 처음으로 비어 있지 않은 최종 마스크에서 모델을 지연 초기화 — LaMa 어댑터(모델 전용 자식 프로세스)로 GPU 추론, **torch · 가중치가 없는 환경이면 그 섹션부터 결과 없이 종료 코드 3**(빈 마스크 섹션만이면 모델 없이 `unchanged`). 초기화 시간 초과(`inpaint.init_timeout_s`)는 결과 없이 4, 섹션 추론 시간 초과(`inpaint.infer_timeout_s`)는 그 섹션 `failed` · 나머지 `not_run` · 4 — 자식만 종료(`kill_grace_s` 뒤 강제)하고 자동 재시도 없음. 상대 경로는 실행 디렉터리 기준. `--out`이 이미 있거나 입력 파일이 속한 고정 입력본(`SHA256SUMS`가 있는 모든 상위 폴더) 안이면 거부(2, 기록 없음) — 이 보호와 `image_id` · `section_key` 경로 식별자 검사(구분자 · `:` · 제어 문자 · `.` · `..` 거부, 최종 경로가 `--out` 안인지 확인)는 실행 함수 `run.execute_inpaint`가 보장하므로 드라이버 직접 호출에도 적용된다. 종료 코드는 ⑥ 방침: **0 성공 · 2 입력 · 설정 오류(결과 없음, `run.json`만) · 3 모델 사용 불가(torch · 가중치 없음, 결과 없음) · 4 모델 초기화 · 추론 · 출력 검증 · 저장 · 내부 오류**. 결과 · 진단 · PNG는 임시 파일 → 교체, PNG는 다시 읽어 픽셀 대조 | `NEW_DIR/<ID>/inpaint_mask/<KEY>.final.png` · `.protect.png` · `NEW_DIR/<ID>/inpaint_bg/<KEY>.png`(inpaint 모드) · `NEW_DIR/<ID>/inpaint_debug/<KEY>.json` · `NEW_DIR/<ID>/inpaint/<KEY>.json`(`InpaintResult`) · `NEW_DIR/run.json`(모드 · 상태 · 섹션별 상태 · 건수 · 입력 SHA-256 · 설정 · 래스터 규칙 · `timeout_s`(config 시간 제한 3개) · `model_termination` · Git · Python · numpy · Pillow · 플랫폼 · 모델 기록) |
| `python -m pipeline.run inspect --split\|--ocr\|--merge JSON --image IMG --out PNG` | 오버레이. `--label L --merge M`은 ④ 판정(true 빨강 · false 초록 · 공백 규칙 회색 점선 · 실패 회색 테두리) | PNG |
| `python -m pipeline.run convert-split --in OLD/split.json --base DIR --out NEW/split.json [--overwrite]` | 버전 1 → 2 **일반 전환**. 옛 상대 경로를 `--base` 기준으로 해석(대상이 없으면 실패)해 새 JSON 위치 기준으로 다시 쓴다. **이미지는 옮기지 않으며 결과는 원래 이미지를 가리킨다.** `--out`이 있으면 `--overwrite` 없이는 거부. 원래 값은 stdout에 출력 | `NEW/split.json` |
| `python -m pipeline.run freeze-input --split SRC/split.json [--base DIR] --out INPUT_DIR [--meta 키=값 ...]` | **고정 입력본 생성**(5절). 섹션 PNG를 `INPUT_DIR/sections/`로 복사하고 복사본을 가리키게 한 뒤 검증. 원본은 읽기만 하고 전후 해시 비교. `INPUT_DIR`이 비어 있지 않으면 거부. 버전 1 원본은 `--base` 필요 | `INPUT_DIR/split.json` · `sections/` · `origin/`(원본 `split.json` · `split_debug.json` · `run.json` 사본) · `provenance.json` |
| `python -m pipeline.run verify-input --dir INPUT_DIR [--relocated]` | 고정 입력본 재검증. `--relocated`는 레포 밖 임시 위치로 통째 복사해 그 복사본만으로 검증 | stdout |

- 종료 코드(⑤ `logo` · ⑥ `inpaint`는 위 행의 자체 규칙): `0` 성공 · `2` `AnalyzeError`(모든 하위 명령, stderr에 JSON) · `3` 미구현 단계 · `4` VLM · LLM 호출 실패와 응답 검증 실패(`VlmError`, `AnalyzeError`로 바꾸지 않는다). `analyze`에서 ① 실패는 원본 전체 섹션으로 대체되고(#25) ③ 실패는 전파된다(#37). 입력 파일 오류(`SchemaVersionError` · `InputCheckError` · `FileExistsError`)와 잘못된 `[merge]` · `[ocr]` 분할 설정(`ValueError`, API 키 없음 포함), 기록 저장 실패(`OSError`)는 별도 코드 없이 예외로 끝난다(파이썬 기본 `1`).
- **② 실행 구조(`ocr`, 2026-09-23 결정 · 2026-10-13 타일 반영)**: 먼저 `ocr.validate_config`(잘못된 분할 설정은 `ValueError`로 traceback · 종료 코드 1). `--out`에 이전 `run.json`이나 `ocr/` · `ocr_debug/`가 있으면 거부한다(실행마다 새 폴더 — 이전 성공 JSON이 이번 실패 섹션의 결과처럼 남지 않게). 엔진을 먼저 한 번 만들고, **초기화가 실패하면 즉시 중단**해 모든 섹션을 `not_run`으로, 실행 수준 오류를 `run_error`로 기록하고 종료 코드 2. 그 뒤 섹션마다 실행하며 **섹션 오류(이미지 열기 · 추론 · 출력 형식)는 기록하고 다음 섹션으로 계속**한다. 실패를 빈 결과로 바꿔치지 않으며 실패 섹션의 `ocr/<key>.json`은 쓰지 않는다. `run.json` 추가 필드: `status`(`ok` 대상 모두 성공 · `partial` 일부 성공 + 실패·미실행 · `failed` 성공 없음) · `sections`(섹션별 `ok`+영역 수 / `failed`+`code` · `retryable` · `exception` · `message`(+`reason`) / `not_run`) · `run_error` · `engine`(버전 · 플랫폼 · 실제 적용 설정, 예: `enable_mkldnn` · `text_rec_score_thresh`). 타일 섹션의 `sections` 항목에는 `tiles` · `engine_calls`(전체 검출 OCR = 타일 + 보완) · `supplements` · `dropped`(정리로 버린 타일 검출 수) · `tile_warnings` · `ocr_debug`(진단 파일 경로)를 더하고, 2026-10-27부터 `dedup_removed`(호출별 중복 제거 수) · `overlap_rec_calls`(국소 재인식 호출 수, 전체 검출 OCR과 별도) · `overlap_rec_replaced`(교체한 묶음 수) · `overlap_rec_limit_reached`를 더한다. 짧은 섹션은 중복 제거 기록이 있을 때만 `dedup_removed` · `ocr_debug`를 더한다. 종료 코드: `AnalyzeError` 실패가 있으면 2, 없으면 0. stderr에는 첫 오류 JSON. `analyze()`는 계약 8장대로 첫 실패에서 `AnalyzeError`를 던진다. `retryable`은 `errors.ERROR_POLICY` 기본값(`IMAGE_OPEN_FAILED` False · `OCR_FAILED` True)이고, ② 타일 경계 충돌 미해결만 `OCR_FAILED` · False다(#33 타일 범위 결정 2026-10-13, 원인별 표는 `pipeline/errors.py`). 실패 섹션 항목의 `reason`은 진단용 내부 분류(`ocr_tile_conflict` · `ocr_inference` · `ocr_engine_init` · `ocr_output_invalid`)이며 인계 형식이 아니다. 나머지 세분은 #33 후속.
- VLM 없이 ①을 돌리려면 `--set section.long_section_px=999999`(긴 구간 없음 → 호출 안 함). `GEMINI_API_KEY`가 없으면 긴 구간에서 종료 코드 4.
- **VLM 응답 재생(실험용)**: `split --vlm-replay DIR0/split_debug.json`은 이전 실행의 창별 응답을 순서대로 재생하고 API를 부르지 않는다. 원본 지문(`input`) · VLM 설정(`vlm_config`) · 호출별 구간·창 좌표 · 실제 입력 이미지 픽셀 해시 · 크기 · 프롬프트 해시가 기록과 다르면 종료 코드 4로 멈추고, 기록이 다 쓰이지 않아도(호출 구성이 달라짐) 결과 파일 없이 종료 코드 4다. 보정(snap) 규칙처럼 **VLM 응답 이후** 단계만 바꾸는 비교에 쓴다. 색 경계가 바뀌어 구간·창이 달라지는 실험(`bg_row_ratio` 등)에는 쓸 수 없고, seed 효과 측정에도 쓸 수 없다(그건 실제 반복 호출).
- **재현성 실험**: `--set section.vlm_seed=N`으로 seed를 보낸다. 기본(-1)은 보내지 않는다. 같은 이미지를 조건별로 3~5회 돌려 필요한 경계의 유지와 잘못된 경계의 고착을 따로 센다.
- 출력 디렉터리 기본은 `pipeline/out/`(git 제외). 레이아웃은 5절과 같다.
- 부분 재실행: 이전 단계 JSON을 손으로 고쳐 다음 단계에 넣을 수 있다(예: OCR 결과의 오인식을 고치고 `merge`만 다시). 파라미터 비교는 `--set`으로 같은 입력을 여러 `--out`에 돌린다.

## 5. 샘플과 확인 방식

**1.0.0 baseline 적용 예외**: 기존 OCR 품질 표본 12개는 [baseline 결정](../ai-baseline/decisions.md#ocr-품질-표본의-실행-제한)에 따라 정답 동결 전에도 1.0.0 baseline 입력에 포함한다. [OCR 채점 명세 v3](../ai-experiments/2026-09-25_02-ocr_scoring-spec-v3.md)의 다른 OCR 실험에 대한 제한과 과거 실험 기록은 유지한다. 기존 초안을 검수된 정답으로 간주하지 않는다.

```text
pipeline/samples/<이름>/
  source.png                 원본 (여러 장이면 source_01.png …)
  expected/                  기대 결과 — 실행 출력 DIR도 같은 레이아웃
    split.json  sections/<key>.png  ocr/<key>.json  merge/<key>.json  [analyze.json  run.json  split_debug.json]
```

| 디렉터리 | 내용 | git |
|---|---|---|
| `samples/synthetic_01/` | 합성 원본(600×1000, 배경색 2구간, 영문) + 단계별 기대 JSON. `python -m pipeline.samples.make_synthetic`로 재생성 | 포함 |
| `samples/local/` | 실제 한국어 상세페이지 표본 | **제외** |
| `samples/local/dict/` | ③-1 · ③-1' 사전 데이터 — `source/`(전달 원본 xlsx 2개 · 설명서 md, 수정 없이 보관) · `normalized/`(실제 값이 든 정규화 JSON 3개 + `SHA256SUMS`, = `judge.dict_dir`). 절차 · 버전 · 묶음 보관 규칙은 `pipeline/data/dict/README.md`. 정규화 JSON은 고정 입력본처럼 묶음으로 별도 보관하고 옮긴 뒤 `build_dict verify`로 해시를 대조한다(2026-09-28 사용자 결정: 로컬 배치, git 포함은 미룸) | **제외** |
| `data/dict/synthetic/` | 합성 사전(실제 값 아님). 테스트 전용 | 포함 |

확인 순서: ① JSON을 읽는다(원문·역할·score) → ② `inspect`로 오버레이 PNG를 만들어 좌표를 본다 → ③ 판단. 섹션 경계가 이상하면 `split_debug.json`에서 그 y의 후보 기각 사유(`median_delta` · `bg_ratio` · `min_section`)나 VLM 폐기(`dropped`) 기록을 먼저 본다. 오버레이 색: 영역 초록 / 블록 `title` 빨강 · `body` 파랑 · `caption` 회색 · `price` 주황 · `caution` 보라 / 섹션 경계 빨간 선. 라벨은 키·숫자만 그린다(한글 폰트가 없어도 깨지지 않게).

- `color_candidates` 판독: 글자 위 경계 보정은 경계 행·바로 위 행이 균일 행이 아닌 **모든** 후보에서 발동한다(5차 실측 34장: 후보 1,207건 중 1,033건, 대부분 이동 뒤에도 기각). 기록의 `y`는 이동 후, `y_raw`는 이동 전 좌표이고 `snapped`가 이동 여부다. 실행 간 비교는 개별 기록이 아니라 `accepted` 집합으로 한다. 위쪽 여백 끝으로 옮긴 경계는 첫 글자 행에 놓이므로 `std[y]`가 항상 `blank_row_std`를 넘는다 — 균일 행 검사는 검토 대상 선별용이지 잘림 신호가 아니다.
- **고정 입력본**(다음 단계 개발에 쓰는 이전 단계 결과): 실험 출력 디렉터리를 덮어쓰거나 골라 바꾸지 않는다. 실험 출력은 보고서가 참조하므로 그대로 두고, 선택한 결과를 별도 폴더(`v1`, `v2` …)에 `freeze-input`으로 모은다(4절). 실행마다 어느 출력에서 왔는지(실행 디렉터리 · 여러 번 돌렸으면 어느 회차 · 선택 기준 · 실행 커밋)를 `--meta`로 `provenance.json`에 남긴다. `freeze-input`의 검증: 모든 `image_path`가 입력본 폴더 **내부**를 가리킴 · 이미지 SHA-256이 원본과 같음 · 이미지 크기 = `width`·`height` · 섹션 연속성(`top_offset` 순으로 첫 시작 0, 앞 끝 = 다음 시작, 마지막 끝 = `source_height`, 폭 = `source_width`) · 레포 밖으로 통째 복사한 사본에서 같은 검증(옮긴 폴더 기준으로 경로가 내부인지 다시 확인) · 원본 전후 해시 불변. 고정 입력본의 선택은 이전 단계 품질의 근거로 쓰지 않는다. 다음 단계의 출력은 입력본 폴더가 아닌 별도 위치에 쓴다.

- **고정 입력본 보관·인계**:
  - 로컬 권장 위치는 `pipeline/samples/local/<입력본 이름>/`(예: `merge-input-v1/`). 이미 Git 제외 대상이며, `pipeline/out/`의 새 실행 결과와 구분한다. 다른 PC에는 폴더 전체를 복사한다. Git 제외는 백업이 아니므로 별도 보관본도 유지한다.
  - 각 기능의 검증을 마치면 다음 기능에 필요한 결과 JSON · 참조 이미지 · 생성 당시 실행 기록을 함께 고정한다. 여러 원본은 원본별 폴더로 구분하고, OCR은 실제 사용한 섹션 분해 결과와 묶는다. 기존 입력본을 덮어쓰거나 원문을 수정하지 않고 변경 시 새 버전을 만든다.
  - `freeze-input`은 섹션 분해 JSON과 섹션 이미지의 고정 도구다. OCR 결과까지 자동으로 묶거나 검증하지 않는다. 병합용 입력본에는 대응하는 OCR JSON과 OCR 실행 기록을 별도로 보존한다.
  - 입력본 내부 `README.md`에 출처 · 생성 코드 커밋 · 설정·환경 · 포함/제외 표본 · 검수 상태·한계 · 검증 결과 · 사용법을 기록하고 전체 파일의 SHA-256 목록을 남긴다(해시 목록 파일 자체는 제외). 확인할 수 없는 정보는 미확인으로 표시한다. 실제 출력은 정답 데이터와 구분한다.
  - 새 기능 착수 시 입력본의 README와 해시 목록을 확인한다. 섹션 입력은 원본별 `verify-input --dir <폴더> --relocated`로 검증하고, OCR은 스키마 · 섹션 식별자 대응 · 포함 대상으로 명시한 섹션의 누락 여부를 별도로 확인한다. 제외 표본에는 OCR 결과를 요구하지 않는다. 참조 이미지가 입력본 내부에서 해결되는지 확인한 뒤 단계별 CLI에 JSON 경로를 전달한다(4절).
  - 다음 단계 실행 결과는 `pipeline/out/` 아래 새 폴더에 쓴다. 고정 입력으로 기능별 회귀를 확인하고, 단계 연결은 별도 전체 실행으로 확인한다.
  - 여러 원천(이전 입력본 · 보조 자료 · 단계 실행 결과)을 한 입력본으로 묶을 때: 원천 파일은 바이트 그대로 복사하고, 최상위 `README.md` · `MANIFEST.json` · `SHA256SUMS` · `tools/` 등 이름이 겹치는 자료는 `upstream_<원천 이름>/` 아래에 보존한다. 하위 `SHA256SUMS`는 새 최상위 목록에 일반 파일로 넣는다. 재실행 비교 결과는 채택 실행만 묶고 재실행은 기록 사본과 파일 해시 대조로 남긴다. 실행 기록 속 경로 · `git_commit` · `git_dirty`는 당시 값 그대로 두고, 판정 실행 커밋과 묶음 생성 커밋을 구분해 적는다(예 `downstream-input-v1`, `status.md` 2절).
  - Git에는 운영 규칙과 입력본 이름 · 확보 방법 · 확인된 상태를 남긴다. 실제 이미지·OCR 원문·실행 기록·파일별 상세 목록은 입력본 안에 둔다. 현재 사용할 입력본과 준비 상태는 `status.md` 2절에서 관리한다.

- `expected/`는 지금 **형식 예시**다. 단계가 구현되면 같은 입력의 실행 결과와 비교하는 회귀 테스트로 승격한다. `expected/ocr/`는 합성 좌표로 만든 형식 예시이며 **OCR 정답이 아니다**(합성 영문 · 고정 score 0.97). 실제 표본의 OCR 정답(줄 텍스트·bbox)과 채점 명세는 `README.md` 4.1의 실험 기록 폴더(`docs/ai-experiments/`)에 둔다. DejaVu가 없는 PC에서 `make_synthetic`으로 `expected/`를 다시 만들면 글자 bbox가 바뀌므로, 형식 변경은 `convert-split`처럼 해당 필드만 바꾼다.
- **① 섹션 정답 기준(실측 판정용, 2026-09-22)** — 정본 계약이 아니라 표본을 채점할 때 쓰는 기준이다. 입도는 소제목 단위[`pipeline.md` 단계표 ①].
  - 독립된 설명 주제(고유한 소제목과 그에 딸린 본문·그림)는 분리한다.
  - 목록은 형식이 아니라 내용의 위계로 판단한다. POINT n · 카드 · 후기·Q&A·FAQ 항목이라도 상위 주제에 딸린 설명이면 합치고, 각각이 독립 주제면 분리한다.
  - 그림·표·각주·인증서는 그 내용을 설명하는 주제에 붙인다(제목이 그림 뒤에 오는 배치도 있다).
  - 제목만 든 색 띠는 그 아래 본문과 같은 섹션이다. 현재 구현이 못 지키는 알려진 한계(#26).
  - 여백뿐인 띠는 앞 구간에 붙인다. 맨 앞의 여백은 다음 구간에 붙인다.
  - 두 색 구간 사이의 짧은 브랜드·로고 띠는 앞 주제의 꼬리로 본다. 띠 안에 다음 주제의 제목이 있으면 다음 주제의 머리다.
  - 채점: 정답 경계마다 허용 오차 안의 실행 경계를 일대일로 짝지어 정답 검출 · 누락 · 오절단 · 알려진 한계 절단을 센다. 오절단과 한계 절단은 둘 다 실제 잘못된 절단이므로 전체 품질에서는 합산해 보인다. **하나의 의미 경계에 유효한 절단 위치가 여럿이면**(예: 사진 끝의 색 경계와 그 아래 여백 중앙의 VLM 경계) 정답에 대체 위치로 기록하고 일대일로 채점한다 — 둘 중 하나를 잡으면 정답 1, 둘 다 잡아도 정답 1이며 중복 절단은 따로 평가한다. 허용 오차를 무조건 넓히지 않는다(중간의 부적절한 절단까지 정답이 된다). 채점 기준 변경은 비교하는 모든 실행에 같이 적용한다.
  - 표본별 정답 경계 목록과 판정 근거는 `README.md` 4.1의 실험 기록 폴더에 둔다.
- **OCR 정답 도구(2026-09-23)**: `docs/ai-experiments/tools/ocr_truth/` — `truth.py`(`init` · `draft` Gemini 전사 초안 · `serve` 브라우저 작성·검수 화면 · `check` 자동 검사 · `status` · `freeze`)와 `annotator.html`. 정답은 `docs/ai-experiments/ocr_truth/v1/<표본>__<섹션>.json`(이미지 SHA-256 · 줄 ID · 텍스트 · bbox · 태그 · 검수 상태 · 변경 이력). Gemini 결과는 `verified: false` 초안이고 사람이 이미지와 전수 대조해야 `reviewed`가 된다. `freeze`는 12개 모두 검수 완료 · 자동 검사 통과 · 채점 명세 v3에 미커밋 수정 없음일 때만 명세 커밋 해시와 `MANIFEST.json`을 남긴다. 앱이 사용자 환경변수를 물려받지 못하면 실행 명령 안에서만 사용자 범위 `GEMINI_API_KEY`를 읽어 넘긴다(값 출력·기록 금지).
- 실제 표본으로 한 실험의 결과·판단은 `README.md` 4.1의 실험 기록 폴더에 기록한다.

## 6. 환경·의존성

| 환경 | 설치 | 되는 것 | 안 되는 것 |
|---|---|---|---|
| 로컬 기본 | `pip install -r pipeline/requirements.txt` | 타입 · CLI · `inspect` · 테스트 · 샘플 재생성 · ① 섹션 분해(numpy · google-genai, VLM은 API 키 필요) | 로컬 모델 단계 실행 |
| 로컬 OCR (CPU) | `pip install -r pipeline/requirements-ocr.txt` | ② (+ ③ 휴리스틱) | ⑥ |
| 로컬 OCR (Windows GPU) | 아래 "Windows 로컬 GPU" | ② — 장치는 설치된 paddle 빌드가 자동 선택 | ⑥ |
| 로컬 A+ 누끼 (CPU) | `pip install -r pipeline/requirements-cutout.txt` + 가중치 준비(아래 "A+ 누끼") | A+ 이미지 칸 누끼(`pipeline/aplus/cutout.py`) | 다른 단계와 무관 — 테스트는 가짜 모델이라 이 환경이 필요 없다 |
| GPU 서버 | `gpu/` 이미지 + ⑥만이면 분리 venv에 `pydantic`(아래 ⑥ GPU 실행 환경), 전체는 `pipeline/requirements-gpu.txt` | ⑥ 실측 · 전체 | — |

- **⑥ 로컬 구현은 iopaint · torch 없이 돈다**(2026-09-30): 마스크 · 입력 검증 · 합성 · 실행 계층 · 어댑터 전처리/후처리 테스트는 numpy · Pillow만 쓰고(OpenCV · SciPy 없음) 추론 테스트는 가짜 모델을 주입한다. iopaint 패키지는 쓰지 않는다(`pipeline.md` 7.6절 LaMa 어댑터).
- **⑥ GPU 실행 환경(2026-09-30 구성 · 검증, 기존 워커와 분리)**: 학교 GPU Pod의 `/data/inpaint/` — `venv/`(Python 3.12.3, `.pth`로 이미지 `/opt/venv`의 torch 2.14.0+cu126 · numpy · Pillow를 공유하고 pydantic · pytest만 추가) · `server/`(레포 별도 clone, 워커용 `/data/server`와 다름) · `inputs/downstream-input-v1/`(전체 묶음, `SHA256SUMS` 대조) · `runs/`(새 실행 폴더) · `logs/`. 가중치 `/data/.cache/torch/hub/checkpoints/big-lama.pt`(iopaint 기본 캐시 = `$TORCH_HOME/hub`). 실측 도구 `docs/ai-experiments/tools/inpaint_lama_probe.py`(`synthetic` · `sections --all` · `timeout-check`)는 서버 레포 사본에서 `venv/bin/python`으로 돌리고 결과는 `runs/`에 둔다(도구 종료 코드 0 = 실행 성공 + 자동 검사 통과). 기존 `/opt/venv` · `/data/venv` · `/data/server` · Celery 워커는 바꾸지 않았다. 접속은 SSH 별칭(`gpu/README.md` 3절)으로 하고 키 · 포트는 레포에 적지 않는다.
- **로컬 테스트와 GPU 실측을 구분한다.** 형식·배선·휴리스틱은 로컬에서 끝내고, GPU 서버는 ⑥ 인페인팅과 전체 통과 실측에만 쓴다. GPU 서버에서는 코드와 모델 캐시를 `/data` 아래에 둔다(`gpu/README.md`).
- `requirements-ocr.txt`는 2026-09-23 검증 버전으로 고정했다: `paddlepaddle==3.3.1` · `paddleocr==3.7.0` · `paddlex==3.7.2`(Windows 11 · Python 3.12.10 · CPU). 버전을 바꾸면 ② 영역 보존(`pipeline.md` 7절)의 코드 근거를 다시 확인한다. 환경별 설치 검증 상태는 `status.md` 1절 "환경 · 의존성" 행.
- **Windows 로컬 OCR 설치**: paddle 패키지의 파일 경로가 길어 Windows 경로 길이 한도(260자)에 걸릴 수 있다(2026-09-23, 긴 임시 폴더 경로의 가상환경에서 `OSError [Errno 2]`). 짧은 가상환경 경로를 권장한다. 시스템의 Long Path 설정은 이 문서가 요구하지 않는다.
- **CPU 추론의 oneDNN 우회**: 고정 버전의 Windows CPU에서 `predict` 시 `ConvertPirAttribute2RuntimeAttribute` 오류가 났고 `enable_mkldnn=False`로 동작했다(2026-09-23). 2026-10-12 배포 담당도 develop `f8a1e67` 기반 Linux CPU 이미지(Python 3.12)에서 같은 오류와 oneDNN 비활성화 시 성공을 보고했다. 정확한 라이브러리 내부 원인은 미확정이다. ② 엔진은 OS와 관계없이 **선택 장치가 CPU이면** 생성 인자로 `enable_mkldnn=False`를 전달한다. 기존 Windows CPU 동작과 GPU 설정은 유지한다. 모델·인식 임계값·출력 계약·의존성 버전은 바꾸지 않으며 새 환경 변수도 없다. 실제 적용값은 `run.json`의 엔진 정보에 남긴다. 수정 이미지의 Linux 실측 완료 여부와 지원 범위는 `be-handoff.md` 7절을 따른다.
- **② 장치 선택(2026-09-25 결정)**: 코드에서 장치를 지정하지 않는다. PaddleX 기본 규칙대로 **GPU 빌드 paddle이 설치되고 GPU가 보이면 `gpu:0`, 아니면 `cpu`**이며, 실제 장치는 `run.json` `engine.device`(와 CUDA 버전)에 남는다. 강제로 CPU를 쓰려면 CPU 빌드 환경에서 실행한다. 장치 지정 설정(config 키·환경변수)은 두지 않았다 — 필요해지면 먼저 결정한다.
- **Windows 로컬 GPU(2026-09-25 검증: RTX 4060 Laptop 8GB · 드라이버 555.97(CUDA 12.5까지) · Python 3.12.10)**: CPU 환경과 섞지 않도록 별도 가상환경(짧은 경로)을 쓴다. 설치 순서: `pip install -r pipeline/requirements.txt paddleocr==3.7.0 paddlex==3.7.2` → `pip install paddlepaddle-gpu==3.3.1 -i https://www.paddlepaddle.org.cn/packages/stable/cu118/`(휠 약 767MB, 받다 끊기면 `curl -C -`로 이어받아 파일로 설치). CUDA 11.8 빌드를 쓴 이유: 이 드라이버는 CUDA 12.6 빌드를 보장하지 않지만 11.8은 지원한다. CUDA·cuDNN 런타임은 `nvidia-*-cu11` pip 패키지로 함께 설치되며 별도 설치는 필요 없었다(`nvidia-cudnn-cu11 8.9.4.19`는 PyPI에서 철회된 버전이라는 경고가 나오지만 paddle 의존성이 요구하는 버전이며 `paddle.utils.run_check()` 통과). 검증: 1a 프로브 4개 섹션에서 CPU(oneDNN 끔)와 비교해 영역 수·텍스트 75/75 동일, 폴리곤 73/75 동일(나머지 2개 1px), score 차 최대 0.014, 섹션당 시간(엔진 로딩 포함) CPU 11~30초 → GPU 약 6초. 이 비교 범위(4개 섹션) 밖의 동일성 보장은 아니므로 기준선은 한 환경에서 잰다.
- LLM·VLM 호출 단계(① 경계 선택 · ③ `llm_assist` · ③-1 · ④ · ⑧)는 API 키를 환경변수 **`GEMINI_API_KEY`**로 받는다(2026-09-21, ① 착수 시 결정). 이름은 BE·배포 담당에게 전달하고, 워커에 키를 주입하는 작업은 배포 담당과 맞춘다. 키는 커밋하지 않는다.
- Python 3.11 이상(`tomllib`). BE와 GPU 이미지는 3.12.
- **A+ 누끼(2026-11-24, Windows 11 · Python 3.12.10 · CPU에서 실행 확인)**: `requirements-cutout.txt`는 `rembg==2.0.87` · `onnxruntime==1.32.0`으로 고정했다(rembg가 SciPy · scikit-image 등을 함께 설치한다). 다른 환경과 섞지 않도록 별도 가상환경을 쓴다. 가중치 `birefnet-general.onnx`(약 928MiB)는 **어댑터가 내려받지 않는다** — rembg 모델 폴더(`<REMBG_HOME 또는 ~/.rembg>/models/birefnet-general/`)에 미리 두며, 없으면 `CutoutModelNotAvailable`이다. 알파 정리 코드는 numpy · Pillow만 쓴다. 워커 이미지 반영은 BE와 합의하지 않았다(`open-questions.md` #98). BE 쪽 준비(2026-12-07, 배포 전): 누끼 단계만 전용 큐 `cutout`(태스크 `run_aplus_cutout`)으로 보내는 연결 · 누끼 워커 이미지 `Dockerfile.cutout`(전이 의존성 고정 `constraints-cutout.txt` — Linux 실측 이미지 freeze) · 기동 전 점검 `app/cutout_preflight.py`(가중치 크기 · SHA-256 · 읽기 전용 마운트 대조 — rembg 2.0.87 은 파일이 있으면 해시를 보지 않는다). 위치 · 규칙은 BE 정본 `docs/README.md` 7.9 ② 「A+ BE 실행 배치」의 큐 항목.
- `pipeline/requirements*.txt`의 주석은 ASCII로 유지한다. 일부 pip 버전은 이 파일을 로케일 인코딩(한국어 Windows는 cp949)으로 읽어 한글 주석에서 `UnicodeDecodeError`가 난다. 그래도 문제가 나면 `PYTHONUTF8=1`을 켜고 설치한다.
- 테스트: `python -m pytest tests/test_pipeline_*.py` (루트 `pytest`에도 포함된다).
- 워커에서 파이프라인을 부를 때는 루트 `requirements.txt`와 `pipeline/requirements*.txt`를 함께 설치한다. 워커 이미지 구성은 BE와 합의한다.

## 7. 새 단계를 추가할 때

1. `types.py`에 입출력 타입을 추가한다. 필드마다 `contract.md` 절을 주석으로 단다. 미정 값은 넣지 않는다.
2. `stages/<이름>.py`에 `run()`을 만든다. 모듈 docstring에 `pipeline.md` 단계표 행을 요약한다.
3. `config/default.toml`에 표를 추가하고 `pipeline.md` 3절 키와 맞춘다. 프롬프트는 `prompts/`.
4. `run.py`에 하위 명령을, 필요하면 `inspect.py`에 오버레이를 추가한다.
5. `samples/*/expected/`에 기대 결과를 추가한다.
6. `tests/test_pipeline_*.py`에 계약 검증을 추가한다.
7. 구현 상태가 바뀌었으면 `status.md` 1절의 해당 행을 고친다(`README.md` 6.2).

