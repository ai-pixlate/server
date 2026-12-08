"""N5 · N6 이미지 경계 판정 연결(⑨ · `docs/ai/contract.md` 6.6) — AI 판정 함수(`pipeline.handoff.typeset_boundary`)를
BE 렌더 결과에 그대로 부르는 접착부. 측정을 새로 하지 않고(FE 측정 `blocks[].measure` 그대로 — contract 6.7), 판정 기준도
여기서 만들지 않는다(같으면 정상 · 허용 오차 0 · 섹션 로컬 좌표 = 이미지 px 는 AI 함수의 규칙).

- (a) 섹션 잘림: 섹션 렌더마다(`downstream._render_section` — 미리보기 · N6 최종 렌더가 같은 호출 지점) `judge_section`.
- (b) 최종 합성 경계: N6 이 원본(source_image_id)별로 섹션을 쌓은 뒤 `judge_sources`(원본별로 나눠 `judge_final`).
- 박스 넘침(`box_overflow`)과 경계 이탈(`section_clip` · 최종 이탈)은 다른 값이다. 박스 넘침만으로는 아무것도 막지 않는다.
- 블록 간 겹침은 다루지 않는다(12월 N5 겹침 = FE 담당, PM 12-01).

공개로 나가는 것은 task errorCode 값(`ERROR_CODE`)과 기존 retryable 판단뿐이다. 판정 상세는 내부 인계 기록에만 남는다
(`/preview` 판정 · 실패 상세 공개는 후속 — PM 12-02).
"""
from __future__ import annotations

import math
from typing import Any, Mapping, Sequence

from pipeline.handoff import typeset_boundary as tb
from pipeline.handoff import typeset_geometry as geo

RULE_VERSION = tb.RULE_VERSION  # 판정 규칙판 — 판정 기록의 유효 키(재사용 · 최신 판정). 렌더 입력 지문과 섞지 않는다

# 원본 자동 높이 「판정 상자」 규칙판(FE 12-03 회신 · 갈래 8 측정 기준과 같은 의미) — 박스 넘침 excess 를 잴 상자:
#   좌 · 우 · 위 = 저장 박스, 아래 = y + effectiveHeight, effectiveHeight = min(textHeightPx, max(0, 섹션 높이 − y)).
# 판정 기록의 boxOverflow.excessPx 의미가 바뀌면 올린다. 재사용 · 최신성(RULE_VERSION · section_clip)과는 무관한 기록값이라
# 이 판이 바뀌어도 캐시 재사용 조건은 바뀌지 않는다. 섹션 잘림(sectionClip)은 이 상자가 아니라 섹션 상자로 잰다.
JUDGE_BOX_RULE = "fe-auto-height/1"


def auto_height_box(box: Mapping[str, Any], text_height_px: Any, section_height: float) -> dict[str, float] | None:
    """판정 상자 — 저장 박스의 x · y · w 그대로, 높이만 effectiveHeight. 글 높이를 모르면(옛 FE 번들 · 값 없음 · 숫자 아님 ·
    음수) None — 높이 0 · 넘침 없음으로 바꾸지 않는다. 저장 bbox · layout_h 는 바꾸지 않는다(새 dict)."""
    if isinstance(text_height_px, bool) or not isinstance(text_height_px, (int, float)):
        return None
    th = float(text_height_px)
    if not math.isfinite(th) or th < 0:
        return None
    y = float(box["y"])
    return {"x": float(box["x"]), "y": y, "w": float(box["w"]), "h": min(th, max(0.0, float(section_height) - y))}

# N6 경계 이탈 실패의 task errorCode(PM 12-01 · 12-02 · FE 12-02 — docs/openapi.yaml FIN-01 · JobAsyncTaskItem.errorCode).
# 이 한 곳이 N6 실패 · retryable false · 재시도 409(execution.retry_blocked) · 자동 재시도 없음을 함께 켠다. None 이면 판정 · 내부 기록만
# 하고 N6 를 실패시키지 않는다. 실제 활성화(배포)는 FE 경계 오류 화면과 같은 배포로 한다.
# 실패 상세(섹션 · 블록 · 입력 식별)는 내부 기록(실패 인계 payload)에만 남기고 공개 응답에 싣지 않는다(후속 — PM 12-02).
# 1.2.0(12-08 · client #65 N5 경계 이탈 오탐): 원인 수정 전까지 경계 이탈 실패 처리를 끈다 — 판정 · 내부 기록은 그대로 남고,
# 글자가 잘린 결과도 산출물로 채택된다. 다시 켤 때는 이 값을 "IMAGE_BOUNDARY_EXCEEDED" 로 되돌리고 FE N5_IMAGE_BOUNDARY_RELEASED 와 함께 켠다.
ERROR_CODE: str | None = None


def enforced() -> bool:
    """경계 이탈을 N6 실패로 처리하는가 — 오류 코드 값이 정해졌을 때만."""
    return ERROR_CODE is not None


def judge_section(width: int, height: int, api_blocks: Sequence[Mapping[str, Any]],
                  measures: Mapping[int, Mapping[str, Any] | None],
                  text_heights: Mapping[int, Any] | None = None) -> dict[str, Any]:
    """섹션 하나의 (a) 판정 기록 — {"rule", "judgeBoxRule", "blocks": {"<blockId>": judge_block 결과}}. 폭 · 높이 = 촬영 PNG 크기
    (`RenderResult.width/height` — 합성에 실제로 쓰는 값). api_blocks = 그 렌더에 넣은 renderInput 블록(`box` 포함).
    text_heights = blockId → FE 내부 렌더의 `textHeightPx`(원본 자동 높이). 있으면 블록마다 판정 상자(`judgeBox`)를 두고
    `boxOverflow.excessPx` 만 그 상자로 다시 잰다 — status · 넘침 방향(FE `overflow` 그대로) · `box`(저장 상자) · `ink` ·
    `sectionClip`(섹션 상자 기준 경계 이탈)은 바꾸지 않는다. 글 높이를 모르면 `judgeBox = None` 이고 excess 는 저장 상자 기준 그대로다."""
    raw = {int(b["blockId"]): dict(measures.get(int(b["blockId"])) or {}) for b in api_blocks}
    judged = tb.judge_render({"width": width, "height": height}, list(api_blocks), raw)
    heights = text_heights or {}
    blocks: dict[str, Any] = {}
    for k in sorted(judged):
        j = dict(judged[k])
        if j.get("status") != "measure_failed":
            jb = auto_height_box(j["box"], heights.get(k), height)
            j["judgeBox"] = jb
            j["autoHeight"] = None if jb is None else {"textHeightPx": float(heights[k]), "effectiveHeight": jb["h"]}
            if jb is not None and j.get("boxOverflow") is not None:
                j["boxOverflow"] = {**j["boxOverflow"], "excessPx": geo.excess(j.get("ink"), jb)}
            j["excessBasis"] = "judge_box" if jb is not None else "saved_box"
        blocks[str(k)] = j
    return {"rule": RULE_VERSION, "judgeBoxRule": JUDGE_BOX_RULE, "blocks": blocks}


def is_current(record: Any) -> bool:
    """지금 규칙판으로 만든 판정 기록인가(없거나 다른 규칙판이면 「판정 없음」과 같게 본다)."""
    return isinstance(record, Mapping) and record.get("rule") == RULE_VERSION and isinstance(record.get("blocks"), Mapping)


def clip_block_ids(record: Mapping[str, Any]) -> list[int]:
    """섹션 잘림(section_clip) 블록 id(오름차순)."""
    return sorted(int(k) for k, j in (record.get("blocks") or {}).items() if (j or {}).get("status") == "section_clip")


def clip_detail(record: Mapping[str, Any], block_ids: Sequence[int]) -> dict[str, Any]:
    """문제 블록의 판정(방향 · 넘은 양 · 안에 남은 비율) — 실패 기록용."""
    blocks = record.get("blocks") or {}
    return {str(b): {"status": blocks[str(b)]["status"], "sectionClip": blocks[str(b)].get("sectionClip"),
                     "ink": blocks[str(b)].get("ink"), "box": blocks[str(b)].get("box")} for b in block_ids}


def judge_sources(stacks: Mapping[str, Mapping[str, Any]], renders: Mapping[str, Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    """(b) 원본별 최종 합성 판정. stacks[src] = {sections(쌓은 순서), offsets, width, height}(final 의 조립 결과),
    renders[sid]["boundary"] = (a) 판정 기록(재사용 섹션은 보존된 기록). 포함 섹션만 쌓인다(최종 입력 = 포함 섹션).
    offset = 앞선 섹션의 실제 PNG 높이 합 · 폭 = 캔버스 폭(포함 섹션 최댓값) — 조립과 판정의 치수가 다르면 ValueError."""
    out: dict[str, dict[str, Any]] = {}
    for src, st in stacks.items():
        secs = []
        for order, sid in enumerate(st["sections"], start=1):
            meta = renders[str(sid)]
            secs.append({"id": int(sid), "order": order, "height": float(meta["height"]), "width": float(meta["width"]),
                         "include": True, "blocks": dict(meta["boundary"]["blocks"])})
        res = tb.judge_final(secs, width=float(st["width"]))
        offsets = [s["offsetY"] for s in res["sections"]]
        if [float(o) for o in offsets] != [float(o) for o in st["offsets"]] or float(res["image"]["height"]) != float(st["height"]):
            raise ValueError(f"원본 {src} 합성 치수와 경계 판정 치수가 다르다: offsets {st['offsets']} ≠ {offsets}")
        violations = sorted(int(b) for s in res["sections"] for b, j in s["blocks"].items() if (j.get("finalImage") or {}).get("any"))
        out[str(src)] = {"rule": res["rule"], "image": res["image"], "offsets": offsets, "violationBlockIds": violations,
                         "summary": res["summary"]}
    return out
