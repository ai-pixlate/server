"""A+ 모듈 측정 `aplus_render` — 고정 입력 · 시도 생성 · 채택 재대조 · 현재 측정(README 7.9 ② 「A+ 모듈 측정」 · A 결정 12-03 · 0025).

- 등록: 하류 실행 안 단계 · 내부 task_type `aplus` · unit `aplus_module`(unit_id = 모듈 id). 공개 TaskType 이 아니다 — `/tasks` · 집계 ·
  JOB-08 분류에 넣지 않고(status.py · downstream.job_retry_plan), 슬롯 저장 응답 `rerenderTaskId` 는 null 그대로다.
  큐: `app.tasks.run_aplus_render`(큐 cpu — 원본 미리보기 · N6 렌더와 같은 서버 Chromium 워커 · FE 준비 전이면 시도를 잡지 않고 미룸 — N4 자동 조판 시도만
  예외로 미루지 않고 호출 실패로 끝낸다 · `execute_render`).
  FE 내부 렌더(`/internal/aplus-render` · `window.__pixlateAplusRender.render`)의 요청 만들기 · 응답 변환 · 측정 워커(`execute_render`)가
  이 모듈에 있다(아래 「FE 내부 렌더 연결」 · 「측정 워커」). 측정은 그림(PNG)을 저장하지 않는다 — 칸별 판정만 남긴다.
- 고정 입력(지문): 판(규격 · 디자인 판과 sha256 · 렌더러 판) · 렌더 환경(bundleId · Chromium 판 · 캔버스 970×300 · 배율 1) ·
  모듈(template · layout · mode · mirror) · 모듈 안 모든 텍스트 슬롯(id · fieldPath · revision · 문구 sha256 · 배치값 해시) ·
  모든 이미지 칸(id · fieldPath · 쓰는 파일 sha256 · 크기 · fit · 누끼 상태). `bucket` · URL · `displayOrder` 는 넣지 않는다.
- flow / vcenter 묶음: 칸 하나가 바뀌어도 모듈 전체를 새 시도로 잰다(모듈당 현재 시도 하나 · 서로 다른 시도의 칸 판정을 섞지 않음).
- 생성 = 입력 변경 재측정: 같은 입력의 실패 재시도가 아니며 재시도 한도를 쓰지 않는다(`count_retry=False` — `rerender_section` 선례).
  진행 중 시도는 취소(세대 +1) · 대체한다.
- **결정 대기**(코드에서 정하지 않음): 워커 실패 · 만료 복구 · 사용자 재시도 정책 — 정해질 때까지 자동 재시도 · 복구 재계산 · 공개 수동
  재시도가 없다(`execution.automatic_retry_allowed` False · `after_failure` [] · JOB-08 제외). 실패는 실패로 남는다.
- 측정은 N5 진입 · 결과 판 저장 · 확정에 관여하지 않는다(A 12-03 B2 — 측정은 선행 조건이 아님). 같은 단계의 N4 자동 조판 시도(아래
  「N4 자동 조판」)만 N5 진입 전에 끝나야 한다(`aplus_flow.advance`). 응답 판이 고정 값과 다르면
  「측정 결과 채택 불가」(행은 남되 adoptable 아님 · 결과 판은 그대로).
- 전제: 작업 판 고정(0025 `job_aplus_pin`)의 디자인 · 렌더러 값이 비어 있으면(배포가 `PIXLATE_APLUS_DESIGN_VERSION` ·
  `PIXLATE_APLUS_DESIGN_SHA256` · `PIXLATE_APLUS_RENDERER_VERSION` 을 주지 않았을 때 — `aplus_pin`) `pinned_render` 가 None 이고 시도를 만들지 않는다.
"""
from __future__ import annotations

import dataclasses
import json
from typing import Any, Mapping

from sqlalchemy import text
from sqlalchemy.orm import Session

from app import execution
from app import layout_adjust as layout
from app.execution import AdoptContext, AdoptionRejected, AdoptOutcome
from app.flows import aplus_measure as am
from app.flows.common import json_value
from app.manifest import fingerprint, sha256_bytes, sha256_text, stable_hash

STAGE = execution.APLUS_RENDER_STAGE
INPUT_CHANGED = "INPUT_CHANGED"  # 기존 코드(미리보기 · 최종 렌더의 고정 입력 불일치) — 새 이름 없음
_PIN_KEYS = ("spec_version", "spec_sha256", "design_version", "design_sha256", "renderer_id")


def pinned_render(db: Session, job_id: int) -> dict[str, str] | None:
    """작업에 고정된 A+ 판(spec · design 판과 sha256 · renderer — 0025 `job_aplus_pin`). 고정이 없거나 디자인 · 렌더러 판이 비어 있으면
    (판 고정 때 배포 값이 없었음 — `aplus_pin.supplied_render_pin`) None — 측정 시도를 만들지 않는다. 최신판 등으로 대체하지 않는다(AI-36)."""
    from app.flows import aplus_pin

    p = aplus_pin.job_pin(db, job_id)
    if p is None or p["design_version"] is None:
        return None
    return {"spec_version": p["spec_version"], "spec_sha256": p["spec_sha256"], "design_version": p["design_version"],
            "design_sha256": p["design_sha256"], "renderer_id": p["renderer_version"]}


def render_env() -> dict[str, Any] | None:
    """지금 렌더 환경. FE 번들 식별이 없으면 None(고정할 수 없다 — 측정 시도를 만들지 않는다)."""
    from app import html_render

    if not html_render.BUNDLE_ID:
        return None
    return {"bundle_id": html_render.BUNDLE_ID, "chromium": html_render.CHROMIUM_VERSION,
            "canvas": {"width": am.CANVAS_WIDTH, "height": am.CANVAS_HEIGHT}, "scale": am.CANVAS_SCALE}


def _module(db: Session, job_id: int, module_id: int) -> dict[str, Any] | None:
    r = db.execute(text("SELECT m.id, m.template, m.layout, m.mode, m.mirror FROM aplus_module m JOIN aplus_result r ON r.id = m.result_id "
                        "WHERE m.id = :m AND r.job_id = :j"), {"m": module_id, "j": job_id}).mappings().first()
    return dict(r) if r else None


def _texts(db: Session, module_id: int) -> list[dict[str, Any]]:
    return [dict(r) for r in db.execute(text(
        "SELECT id, field, item_index, field_path, revision, text, layout_adjust FROM aplus_text_slot WHERE module_id = :m ORDER BY id"),
        {"m": module_id}).mappings().all()]


def _images(db: Session, module_id: int) -> list[dict[str, Any]]:
    return [dict(r) for r in db.execute(text(
        "SELECT id, field, item_index, field_path, ai_fit, cutout_status, crop_key, crop_sha256, crop_width, crop_height, cutout_key, "
        "cutout_sha256, cutout_width, cutout_height FROM aplus_image_slot WHERE module_id = :m ORDER BY id"), {"m": module_id}).mappings().all()]


def _used_file(i: Mapping[str, Any]) -> tuple[str, str, str, int, int]:
    """렌더가 쓰는 파일 — 누끼가 done 이면 누끼, 아니면(없음 · 실패) 일반 크롭(AI-32). (종류, 키, sha256, 너비, 높이)."""
    if i["cutout_status"] == "done":
        return "cutout", i["cutout_key"], i["cutout_sha256"].strip(), i["cutout_width"], i["cutout_height"]
    return "crop", i["crop_key"], i["crop_sha256"].strip(), i["crop_width"], i["crop_height"]


def _layout_value(raw: Any) -> Any:
    return layout.dump(layout.parse(raw))


def build_manifest(db: Session, job_id: int, module_id: int, pinned: Mapping[str, str], env: Mapping[str, Any]) -> dict[str, Any] | None:
    """DB 현재값으로 만든 고정 입력. 모듈이 그 작업의 현재 결과 판에 없으면 None. 생성 · 채택 재대조 · 현재 측정이 같은 함수를 쓴다."""
    m = _module(db, job_id, module_id)
    if m is None:
        return None
    texts = [{"id": t["id"], "field_path": t["field_path"], "revision": t["revision"], "text_sha256": sha256_text(t["text"]),
              "layout_sha256": stable_hash(_layout_value(t["layout_adjust"]))} for t in _texts(db, module_id)]
    images = []
    for i in _images(db, module_id):
        kind, _key, sha, w, h = _used_file(i)
        images.append({"id": i["id"], "field_path": i["field_path"], "file": kind, "sha256": sha,
                       "width": w, "height": h, "fit": i["ai_fit"], "cutout_status": i["cutout_status"]})
    out = {"kind": "aplus_module_measure", "job_id": job_id, "module_id": module_id,
           "pinned": {k: pinned[k] for k in _PIN_KEYS}, "env": dict(env),
           "module": {"template": m["template"], "layout": m["layout"], "mode": m["mode"], "mirror": m["mirror"]},
           "texts": texts, "images": images}
    from app.flows.aplus_result import item_colors

    colors = item_colors(db, module_id)
    if colors:  # 5A 항목 색(AI 회신 12-05 · 0026) — 색이 있는 모듈만 열쇠를 더한다(색 없는 모듈의 기존 지문은 그대로)
        out["colors"] = colors
    return out


def _current_attempt(db: Session, run_id: int, module_id: int, *, lock: bool) -> dict[str, Any] | None:
    r = db.execute(text("SELECT * FROM job_async_task WHERE parent_task_id = :r AND stage = :s AND unit_id = :m AND is_current"
                        + (" FOR UPDATE" if lock else "")), {"r": run_id, "s": STAGE, "m": module_id}).mappings().first()
    return dict(r) if r else None


# ── N4 자동 조판(결과 판 채택 → 기본 배치 측정 → AI 자동 조판 → system 저장 → 적용 후 측정 → N5 — 사용자 순서 12-04) ─────────────
# 새 단계 · 표 · API 없이 이 측정 단계(`aplus_render` · 모듈 단위 · 큐 cpu · 같은 워커)를 쓴다. 고정 입력 종류(`kind`)만 다르다:
# - 결과 판 채택 트랜잭션(`aplus_flow.AplusCutoutResultHandler`)이 모듈마다 조판 시도를 만든다(첫 측정 시도 대신 — 판 고정 · 렌더 환경이
#   없으면 둘 다 만들지 않는다). 그 모듈에 이미 현재 시도가 있으면 만들지 않는다(결과 판을 만들 때 한 번만 — T5).
# - 워커: DB 를 닫은 뒤 서버 Chromium 으로 FE 측정 함수를 부르며 AI `adjust_module` 을 돌린다(DB 잠금 없이). 결과는 인계로 보낸다.
# - 채택(작업 잠금 아래 · 고정 입력 재대조 · 취소 · 현재 시도 · 권한 세대 — 기존 장치): 조판 성공이면 `save_systems`(저장점 — 실패면
#   함께 롤백). 조판 실패(FE 모듈 실패 · 호출 실패 · AI 거절 등)는 그 모듈을 기본 배치로 두고 사유만 인계 기록에 남긴다(합의 — 재시도 없음).
# - 끝나면(성공 · 실패 · 만료 모두) 적용 후 측정 시도(`request_measure`)를 만들고 진행 판정(`downstream.progress`)을 부른다. 진행 판정은
#   조판 시도가 남아 있는 동안 N5 로 넘기지 않는다(`aplus_flow.advance`). 적용 후 측정 결과는 기다리지 않는다(측정은 N5 선행 조건 아님 — A 12-03 B2).
TYPESET_KIND = "aplus_module_typeset"


def is_typeset(manifest: Any) -> bool:
    return isinstance(manifest, Mapping) and manifest.get("kind") == TYPESET_KIND


def is_typeset_attempt(attempt_id: int) -> bool:
    """작업 진입점(app.tasks.run_aplus_render)이 임대 전에 FE 미준비 처리를 정한다 — 조판 시도만 미루지 않는다(`execute_render`)."""
    from app import db as app_db

    db = app_db.SessionLocal()
    try:
        return db.execute(text("SELECT input_manifest ->> 'kind' FROM job_async_task WHERE id = :t"), {"t": attempt_id}).scalar() \
            == TYPESET_KIND
    finally:
        db.close()


def typeset_manifest(db: Session, job_id: int, module_id: int, pinned: Mapping[str, str], env: Mapping[str, Any],
                     refs: Mapping[str, Any]) -> dict[str, Any] | None:
    """조판 시도 고정 입력 = 측정 고정 입력 + 종류 + AI 모듈 원천(결과 판을 만든 7칸 구성 · 압축 인계 — 결과 판 채택 시도의 고정 값 그대로)."""
    m = build_manifest(db, job_id, module_id, pinned, env)
    if m is None:
        return None
    return {**m, "kind": TYPESET_KIND, "plan": refs.get("plan"), "compress": refs.get("compress")}


def _expected_manifest(db: Session, job_id: int, module_id: int, pinned: Mapping[str, str], env: Mapping[str, Any],
                       fixed: Any) -> dict[str, Any] | None:
    """그 시도의 종류대로 지금 DB 값으로 다시 만든 고정 입력(채택 · 워커 재대조)."""
    if is_typeset(fixed):
        return typeset_manifest(db, job_id, module_id, pinned, env, fixed)
    return build_manifest(db, job_id, module_id, pinned, env)


def request_typeset(db: Session, job_id: int, module_id: int, refs: Mapping[str, Any]) -> int | None:
    """결과 판 채택 때 모듈의 조판 시도(호출자 트랜잭션 · 커밋 · 전송은 호출자). 만들지 않으면 None: 판 고정의 디자인 · 렌더러 값 없음 ·
    렌더 환경 없음 · 하류 실행 없음 · 모듈이 현재 결과 판에 없음 · 그 모듈에 이미 현재 시도가 있음(한 번만)."""
    pinned, env = pinned_render(db, job_id), render_env()
    if pinned is None or env is None:
        return None
    run = execution.active_run(db, job_id, "downstream")
    if run is None:
        return None
    run = execution.lock_task(db, run["id"])
    m = typeset_manifest(db, job_id, module_id, pinned, env, refs)
    if m is None or _current_attempt(db, run["id"], module_id, lock=True) is not None:
        return None
    return execution.create_attempt(db, run=run, stage=STAGE, unit_id=module_id, manifest=m, target_count=1, max_retry=0,
                                    count_retry=False)


def module_base(db: Session, job_id: int, module_id: int, pinned: Mapping[str, str], env: Mapping[str, Any]) -> Any:
    """FE 측정 요청의 모듈 고정부(`aplus_typeset_measure.ModuleBase`) — DB 저장값. 글 칸은 저장 문구 그대로 모두 싣는다(빈 칸 포함 —
    FE 는 요청에 없는 칸을 모듈에 없는 칸으로 조립한다). 이미지 칸 경로(`image_paths` → 요청 `images[{fieldPath}]` — FE 0142ae4
    `measure-contract.ts` 입력)는 그 모듈에 저장된 이미지 칸 전부를 저장 순서(id)로 싣는다(없으면 빈 목록 — FE 에서 생략과 같다).
    FE 는 이 경로로 사진 장애물을 그리고 항목 자리(items[n].image)를 세므로, 빼면 사진만 있는 항목이 사라지거나 번호가 빈다.
    다른 모듈의 칸 · 파일 주소 · 크기는 싣지 않는다(측정은 이미지를 그리지 않는다). 이미지 칸은 고정 입력(build_manifest `images`)에
    이미 들어 있어 지문은 바뀌지 않는다. 항목 목록(`items` → 요청 `items[{itemIndex, color}]`)은 공개 조회 · 내부 렌더와 같은 목록
    (aplus_result.wire_items — 5A 최소 연결안 · FE c1e1382 `measure-contract.ts` items)이다. 모듈이 그 작업의 현재 결과 판에 없으면 None."""
    from app.flows.aplus_result import wire_items
    from app.flows.aplus_typeset_measure import ModuleBase

    r = db.execute(text("SELECT m.id, m.result_id, m.position, m.template, m.layout, m.mode, m.mirror FROM aplus_module m "
                        "JOIN aplus_result r ON r.id = m.result_id WHERE m.id = :m AND r.job_id = :j"),
                   {"m": module_id, "j": job_id}).mappings().first()
    if r is None:
        return None
    return ModuleBase(result_id=r["result_id"], module_id=r["id"], slot=r["position"], template=r["template"], layout=r["layout"],
                      mode=r["mode"], mirror=r["mirror"], pinned=dict(pinned), bundle_id=env["bundle_id"],
                      canvas=(am.CANVAS_WIDTH, am.CANVAS_HEIGHT),
                      texts=tuple({"textSlotId": t["id"], "fieldPath": t["field_path"], "text": t["text"]} for t in _texts(db, module_id)),
                      image_paths=tuple(i["field_path"] for i in _images(db, module_id)),
                      items=tuple(wire_items(db, module_id)))


def request_measure(db: Session, job_id: int, module_id: int) -> int | None:
    """입력이 바뀐 모듈의 새 측정 시도(호출자 트랜잭션 · 커밋 · 전송은 호출자). 만들지 않으면 None:
    판 고정 저장 없음 · 렌더 환경 없음 · 하류 실행 없음 · 모듈이 현재 결과 판에 없음 · 지금 시도가 같은 입력(진행 중 · 완료)."""
    pinned, env = pinned_render(db, job_id), render_env()
    if pinned is None or env is None:
        return None
    run = execution.active_run(db, job_id, "downstream")
    if run is None:
        return None
    run = execution.lock_task(db, run["id"])
    m = build_manifest(db, job_id, module_id, pinned, env)
    if m is None:
        return None
    cur = _current_attempt(db, run["id"], module_id, lock=True)
    if cur is not None and cur["input_fingerprint"] == fingerprint(m) and cur["status"] in ("pending", "running", "done"):
        return None
    if cur is not None and cur["status"] in ("pending", "running"):  # 늦은 결과는 세대 +1 로 거절된다(rerender_section 선례)
        db.execute(text("UPDATE job_async_task SET status = 'cancelled', finished_at = now(), lease_epoch = lease_epoch + 1, "
                        "lease_token_hash = NULL, lease_expires_at = NULL WHERE id = :t"), {"t": cur["id"]})
    return execution.create_attempt(db, run=run, stage=STAGE, unit_id=module_id, manifest=m, target_count=1, supersedes=cur,
                                    retry_origin="user" if cur is not None else None, max_retry=0, count_retry=False)


# ── FE 내부 렌더 연결(`/internal/aplus-render` · `window.__pixlateAplusRender.render` — FE 동의 12-03 · 내부 계약) ──────────────────
# 요청 · 응답 형식 = FE `lib/aplus/internal-render.ts`(8ba8ca70 + 1f14e6e 글자 크기 두 필드 — 최종 운영 SHA 는 배포가 고정):
#   성공 { ok: true, moduleId, specVersion · specSha256 · designVersion · designSha256 · rendererVersion · bundleId · canvas{width,height,scale},
#          overflow{textSlotId: bool — DOM 글 상자 기준 호환값 · 판정에 쓰지 않음},
#          texts[{ textSlotId, fieldPath, status measured|empty, ink, appliedBox, judgeBox, inkOverflow{left,right,top,bottom,any}|null,
#                  lineCount, domDelta, baseFontSizePx, appliedFontSizePx(빈 칸 둘 다 null) }],
#          images[{ imageSlotId, fieldPath, status drawn|omitted, box, appliedFit, reason, naturalWidth · Height }] }
#   실패 { ok: false, reason, detail, fieldPath(식별할 수 있을 때) + 판 식별 } — 모듈 단위 실패
# 이 내부 응답은 공개 AplusModule.render · images 계약을 대신하지 않는다 — 공개 값은 아래 `public_images` · `public_render`(③ A11 —
# FE 동의 12-05)이고, 그 overflow 는 이 응답의 `overflow`(DOM 호환값)가 아니라 판정 `ink_overflow` 다.
def render_request(db: Session, job_id: int, module_id: int, pinned: Mapping[str, str], url_for: Any) -> dict[str, Any] | None:
    """FE 내부 렌더 요청. `url_for(key)` = 이미지 파일을 읽을 주소(측정 워커가 정한다). 모듈이 그 작업의 현재 결과 판에 없으면 None.
    배치(layoutAdjust)는 서버 합성 적용값(`applied_input` — 항목별 셀러 → 자동 → 기본, FE 12-04 합의)을 조회 응답과 같은 모양
    `{box, fontScale}` 으로, 문구는 렌더 문구(줄바꿈 적용이면 개행을 푼 문구 — 저장 문구는 그대로)로 넘긴다.
    적용 여부는 응답에서 검증한다(measured_from_fe · 판정 기대값도 같은 적용값).
    `items[{itemIndex, color}]` = 공개 조회와 같은 항목 목록(5A 최소 연결안 — aplus_result.wire_items · FE c1e1382 `internal-render.ts` items)."""
    from app.flows.aplus_result import wire_items

    m = _module(db, job_id, module_id)
    if m is None:
        return None
    images = []
    for i in _images(db, module_id):
        _kind, key, sha, w, h = _used_file(i)
        images.append({"imageSlotId": i["id"], "field": i["field"], "itemIndex": i["item_index"], "url": url_for(key), "sha256": sha,
                       "width": w, "height": h, "appliedFit": i["ai_fit"], "cutout": i["cutout_status"]})
    return {"moduleId": module_id, "canvas": {"width": am.CANVAS_WIDTH, "height": am.CANVAS_HEIGHT},
            "specVersion": pinned["spec_version"], "specSha256": pinned["spec_sha256"], "designVersion": pinned["design_version"],
            "designSha256": pinned["design_sha256"], "rendererVersion": pinned["renderer_id"],
            "template": m["template"], "layout": m["layout"], "mode": m["mode"], "mirror": m["mirror"],
            "texts": [{"textSlotId": t["id"], "field": t["field"], "itemIndex": t["item_index"], "text": ai["text"],
                       "layoutAdjust": ai["layoutAdjust"]} for t in _texts(db, module_id) for ai in (applied_input(t),)],
            "images": images,
            "items": wire_items(db, module_id)}


def applied_input(t: Mapping[str, Any]) -> dict[str, Any]:
    """글 칸 한 개의 렌더 입력(B5) — 저장값(`layout_adjust`)에서 서버 합성 적용값(`layout_adjust.aplus_applied`)과 렌더 문구
    (`aplus_render_text`)를 만든다. 요청 `layoutAdjust` 는 상자 · 배율이 둘 다 기본이면 null, 아니면 `{box, fontScale}`(기본인 항목은 null).
    `applied` 는 판정 기대값(셀러 또는 자동 상자 · 배율)에 그대로 쓴다 — 요청과 판정이 같은 값을 본다."""
    a = layout.aplus_applied(layout.parse(t["layout_adjust"]))
    adj = None if a.box is None and a.font_scale is None else {"box": a.box, "fontScale": a.font_scale}
    return {"applied": a, "text": layout.aplus_render_text(t["text"], a), "layoutAdjust": adj}


def failure_from_fe(resp: Mapping[str, Any]) -> dict[str, Any]:
    """FE 모듈 실패 → 실패 인계 본문(측정 워커가 outcome failed 로 등록). 오류 이름은 어댑터 규칙 `APLUS_<단계>_<종류>`(종류 = FE reason)이며
    API enum 이 아니다. retryable 은 기록일 뿐 — 재시도 정책은 결정 대기(자동 · 복구 · 사용자 재시도 없음)."""
    reason = resp.get("reason")
    if not isinstance(reason, str) or not reason:
        raise ValueError("FE 실패 응답에 reason 이 없다")
    fp = resp.get("fieldPath")
    return {"error_code": "APLUS_RENDER_" + reason.upper().replace("-", "_"), "retryable": False,
            "message": f"{reason}: {str(resp.get('detail') or '')[:500]}" + (f" (fieldPath {fp})" if fp else ""),
            "field_path": fp if isinstance(fp, str) else None}


def _text_measure(x: Mapping[str, Any]) -> dict[str, Any]:
    """FE texts[] 항목(8ba8ca70 — status measured | empty · ink · judgeBox · inkOverflow + 1f14e6e — baseFontSizePx · appliedFontSizePx)
    → 판정 함수의 측정 값. 값은 받은 그대로 넘긴다(반올림 · 변환 없음). FE `overflow`(textSlotId → DOM 글 상자 기준 호환값) · domDelta ·
    lineCount 는 판정에 쓰지 않는다(진단값)."""
    status = x.get("status")
    if status not in ("measured", am.TEXT_EMPTY):
        return {"ok": False, "reason": "status_invalid"}
    out: dict[str, Any] = {"ok": True, "status": status}
    for src, dst in (("ink", "ink"), ("judgeBox", "judge_box"), ("inkOverflow", "ink_overflow"),
                     ("baseFontSizePx", "base_font_size_px"), ("appliedFontSizePx", "applied_font_size_px")):
        if src in x:  # 키 누락과 명시적 null 을 구분한다(누락은 판정 함수가 측정 실패 · 확인 불가로 본다)
            out[dst] = x[src]
    return out


def measured_from_fe(module_id: int, resp: Any, texts: list[dict[str, Any]], images: list[dict[str, Any]], scale: Any
                     ) -> tuple[am.RenderIdentity, list[am.MeasuredText], list[am.MeasuredImage], dict[str, Any]]:
    """FE 성공 응답 → 판정 입력 + 기록(judgeBox · 생략 사유 · 변환 문제). 응답 구조 오류는 ValueError(영구 거절).
    식별은 서버 id(textSlotId · imageSlotId)로 하고 fieldPath 는 보조 대조다. `scale` = 측정 워커가 촬영에 쓴 배율(FE 응답 값이 아님).
    layoutAdjust 적용 검증: 셀러 상자는 판정 함수가 appliedBox 와 비교한다(다르면 input_mismatches). 셀러 배율(fontScale)은 판정 함수가
    `baseFontSizePx` · `appliedFontSizePx` 로 확인한다(`aplus_measure.font_scale_applied` — 두 값이 없거나 null 이면 `layout_adjust_unverified`)."""
    if not isinstance(resp, dict) or resp.get("ok") is not True:
        raise ValueError("FE 성공 응답이 아니다")
    if str(resp.get("moduleId")) != str(module_id):
        raise ValueError(f"다른 모듈의 응답이다: {resp.get('moduleId')!r}")
    canvas = resp.get("canvas") if isinstance(resp.get("canvas"), dict) else {}
    got = am.RenderIdentity(spec_sha256=resp.get("specSha256"), design_sha256=resp.get("designSha256"),
                            renderer_id=resp.get("rendererVersion"), bundle_id=resp.get("bundleId"),
                            canvas_width=canvas.get("width"), canvas_height=canvas.get("height"), scale=scale)
    rt, ri = resp.get("texts"), resp.get("images")
    if not isinstance(rt, list) or not isinstance(ri, list):
        raise ValueError("texts · images 가 목록이 아니다")
    t_by_id = {str(t["id"]): t for t in texts}
    i_by_id = {str(i["id"]): i for i in images}
    record: dict[str, Any] = {"judge_boxes": {}, "omitted_reasons": {}, "problems": []}
    mt: list[am.MeasuredText] = []
    for x in rt:
        if not isinstance(x, dict):
            raise ValueError("texts 항목이 객체가 아니다")
        t = t_by_id.get(str(x.get("textSlotId")))
        if t is None:  # 모르는 칸 — 판정 함수가 기대 밖(unexpected_text)으로 남긴다
            mt.append(am.MeasuredText(field_path=str(x.get("fieldPath") or f"?{x.get('textSlotId')}"), box=x.get("appliedBox"),
                                      measure=_text_measure(x)))
            continue
        path, measure = t["field_path"], _text_measure(x)
        # 자동 조판값(system)은 B5 부터 렌더 요청에 적용값으로 실리고(render_request · applied_input) 판정 기대값도 같은 적용값이다 —
        # 예전 「system_adjust_unapplied」 막음(셀러 값만 넘기던 때)은 없앴다. FE 가 그 값을 받지 못하면(배치 조정을 받지 않는 칸 등) 모듈 실패 응답 · 상자 불일치로 남는다
        if x.get("fieldPath") is not None and x.get("fieldPath") != path:
            measure = {"ok": False, "reason": "field_path_mismatch"}
            record["problems"].append(f"field_path_mismatch:{t['id']}")
        record["judge_boxes"][path] = x.get("judgeBox")
        mt.append(am.MeasuredText(field_path=path, box=x.get("appliedBox"), measure=measure))
    mi: list[am.MeasuredImage] = []
    for x in ri:
        if not isinstance(x, dict):
            raise ValueError("images 항목이 객체가 아니다")
        sid = x.get("imageSlotId")
        if not isinstance(sid, (int, str)) or not str(sid).isdigit():
            raise ValueError(f"imageSlotId 가 서버 id 가 아니다: {sid!r}")
        fit = x.get("appliedFit")
        i = i_by_id.get(str(sid))
        if i is not None and x.get("status") == am.IMAGE_DRAWN and fit != i["ai_fit"]:
            record["problems"].append(f"applied_fit_not_input:{sid}")  # 넘긴 fit 과 다르게 그림 — 적용값으로 받지 않는다
            fit = None
        if x.get("status") == am.IMAGE_OMITTED:
            record["omitted_reasons"][str(sid)] = x.get("reason")
        mi.append(am.MeasuredImage(module_id=module_id, image_slot_id=int(sid), field_path=x.get("fieldPath"), status=x.get("status"),
                                   box=x.get("box"), applied_fit=fit))
    return got, mt, mi, record


def _judgement_json(j: am.ModuleJudgement) -> dict[str, Any]:
    raw = dataclasses.asdict(j)
    raw["images"] = {str(k): v for k, v in raw["images"].items()}
    raw["input_mismatches"] = list(j.input_mismatches)
    return json.loads(json.dumps(raw, default=str, ensure_ascii=False))  # Decimal 등은 문자열 — 내부 기록


def recheck(db: Session, job: Mapping[str, Any], att: Mapping[str, Any]) -> dict[str, Any]:
    """채택 재대조(작업 잠금 아래 — execution.adopt 가 이미 잠금 · 현재 시도 · 권한을 봤다). 어긋나면 AdoptionRejected. DB 현재 고정 입력을 돌려준다."""
    if job["status"] == "cancelled" or job.get("content_removed_reason") is not None:
        raise AdoptionRejected("작업이 취소 · 보관함 삭제 상태다 — 측정을 저장하지 않는다")
    pinned, env = pinned_render(db, int(job["id"])), render_env()
    if pinned is None or env is None:
        raise AdoptionRejected("작업 판 고정 · 렌더 환경을 읽을 수 없다", code=INPUT_CHANGED)
    m = _expected_manifest(db, int(job["id"]), int(att["unit_id"]), pinned, env, json_value(att.get("input_manifest")))
    if m is None:
        raise AdoptionRejected("모듈이 작업의 현재 결과 판에 없다", code=INPUT_CHANGED)
    if fingerprint(m) != att["input_fingerprint"]:
        raise AdoptionRejected("모듈 입력 · 판 · 렌더 환경이 고정 입력과 다르다", code=INPUT_CHANGED)
    return m


class AplusRenderHandler:
    def adopt(self, db: Session, ctx: AdoptContext) -> AdoptOutcome:
        h = ctx.handoff
        if h.get("outcome") == "failed":  # 측정 호출 실패 등 전체 실패 — 측정 행 없이 실패(정상으로 바꾸지 않는다)
            p = json_value(h.get("payload"))
            p = p if isinstance(p, dict) else {}
            if not isinstance(p.get("error_code"), str) or not p["error_code"]:  # 오류 이름을 여기서 만들지 않는다(어댑터 규칙의 값만)
                raise AdoptionRejected("측정 실패 보고에 error_code 가 없다(영구 거절)")
            return AdoptOutcome(status="failed", error_code=p["error_code"], error_message=p.get("message"),
                                retryable=bool(p.get("retryable")))
        m = recheck(db, ctx.job, ctx.attempt)
        mid = int(ctx.attempt["unit_id"])
        if is_typeset(json_value(ctx.attempt.get("input_manifest"))):
            return _adopt_typeset(db, mid, json_value(h.get("payload")))
        texts, images = _texts(db, mid), _images(db, mid)
        payload = json_value(h.get("payload"))  # BE 내부 인계 본문: {"response": FE 성공 응답, "scale": 촬영 배율}
        try:
            if not isinstance(payload, dict):
                raise ValueError("payload 가 객체가 아니다")
            got, mt, mi, record = measured_from_fe(mid, payload.get("response"), texts, images, payload.get("scale"))
        except (ValueError, TypeError, KeyError) as e:
            raise AdoptionRejected(f"측정 응답 구조 오류(영구 거절): {e.__class__.__name__}: {e}"[:2000]) from e
        pinned = am.RenderIdentity(spec_sha256=m["pinned"]["spec_sha256"], design_sha256=m["pinned"]["design_sha256"],
                                   renderer_id=m["pinned"]["renderer_id"], bundle_id=m["env"]["bundle_id"])
        exp_t = []
        for t in texts:
            ai = applied_input(t)  # 요청에 실은 것과 같은 적용값(셀러 > 자동) · 렌더 문구
            exp_t.append(am.ExpectedText(field_path=t["field_path"], seller_box=ai["applied"].box, text=ai["text"],
                                         font_scale=ai["applied"].font_scale))
        exp_i = [am.ExpectedImage(image_slot_id=i["id"], field_path=i["field_path"]) for i in images]
        j = am.judge_module(mid, pinned, got, exp_t, exp_i, mt, mi)
        result = {**_judgement_json(j), "fe": record}
        db.execute(text("INSERT INTO aplus_module_measure (task_id, module_id, input_fingerprint, result, complete, adoptable) "
                        "VALUES (:t, :m, :fp, CAST(:r AS jsonb), :c, :a)"),
                   {"t": ctx.attempt["id"], "m": mid, "fp": ctx.attempt["input_fingerprint"],
                    "r": json.dumps(result, ensure_ascii=False, default=str), "c": j.complete, "a": j.adoptable})
        return AdoptOutcome(status="done", verify_result={"complete": j.complete, "adoptable": j.adoptable})

    def after_done(self, db: Session, att: dict[str, Any]) -> list[int]:
        if is_typeset(json_value(att.get("input_manifest"))):
            return _after_typeset(db, att)
        return []  # N5 진입 · 확정과 엮지 않는다(측정은 선행 조건이 아님 — A 12-03 B2)

    def after_failure(self, db: Session, att: dict[str, Any], error_code: str, retryable: bool) -> list[int]:
        if is_typeset(json_value(att.get("input_manifest"))):
            return _after_typeset(db, att)  # 조판 실패 · 만료 — 그 모듈은 기본 배치(재시도 없음). 측정 시도 · 진행 판정은 성공과 같다
        return []  # 워커 실패 · 만료 복구 재시도 정책 = 결정 대기 — 실패는 실패로 남는다

    def retry_block_reason(self, att: dict[str, Any]) -> str | None:
        if is_typeset(json_value(att.get("input_manifest"))):
            return "A+ 자동 조판은 결과 판을 만들 때 한 번만 부른다"  # T5 — 같은 입력 재실행을 만들지 않는다
        return "A+ 모듈 측정 재시도 정책 결정 대기"  # 사용자 재시도 공개 경로 없음(JOB-08 제외) — 같은 입력 재실행을 만들지 않는다


def _adopt_typeset(db: Session, module_id: int, payload: Any) -> AdoptOutcome:
    """조판 시도 채택(작업 잠금 · 재대조 뒤 — AplusRenderHandler.adopt). 인계 본문 {"typeset": {ok, result, reason, detail, problems}}.
    ok 면 AI 결과의 칸별 system 을 저장한다(`save_systems` — 저장 못 하면 영구 거절 · 저장점 롤백 · 기본 배치). ok 가 아니면 저장 없이
    사유만 기록한다(그 모듈은 기본 배치 — 합의). 기록은 인계 verify_result(서버 내부 — 공개 값 아님)."""
    from app.flows import aplus_typeset

    t = payload.get("typeset") if isinstance(payload, dict) else None
    if not isinstance(t, dict) or not isinstance(t.get("ok"), bool):
        raise AdoptionRejected("조판 인계 구조 오류(영구 거절): typeset.ok 가 없다")
    if not t["ok"]:
        return AdoptOutcome(status="done", verify_result={"typeset": {
            "ok": False, "reason": str(t.get("reason") or "")[:200], "detail": str(t.get("detail") or "")[:500],
            "problems": t.get("problems") if isinstance(t.get("problems"), dict) else None}})
    try:
        outcomes = aplus_typeset.save_systems(db, module_id, t.get("result") or {})
    except (ValueError, TypeError, KeyError, AttributeError) as e:
        raise AdoptionRejected(f"조판 결과를 저장할 수 없다(영구 거절): {e.__class__.__name__}: {e}"[:2000]) from e
    return AdoptOutcome(status="done", verify_result={"typeset": {
        "ok": True, "fields": {p: {"status": o.status, "reason": o.reason, "system": o.system is not None} for p, o in outcomes.items()}}})


def _after_typeset(db: Session, att: Mapping[str, Any]) -> list[int]:
    """조판 시도가 끝난 뒤(성공 · 실패 · 만료): 적용 후 측정 시도 + 진행 판정(남은 조판 시도가 없으면 N5)."""
    from app.flows import downstream

    ids = [x for x in (request_measure(db, int(att["job_id"]), int(att["unit_id"])),) if x is not None]
    return ids + downstream.progress(db, att["parent_task_id"])


# ── 측정 워커(큐 cpu · `app.tasks.run_aplus_render` — 원본 미리보기 · N6 렌더와 같은 서버 Chromium 경로) ─────────────────────────
def _ready_expect(pinned: Mapping[str, str], env: Mapping[str, Any]) -> dict[str, str]:
    """FE 준비 표시(`data-aplus-*`)가 고정 값과 같아야 렌더한다(README 7.9 ② 「디자인 · 렌더러 고정 값 공급」)."""
    return {"aplusDesignVersion": pinned["design_version"], "aplusDesignSha256": pinned["design_sha256"],
            "aplusRendererVersion": pinned["renderer_id"], "aplusBundleId": env["bundle_id"]}


def request_with_files(db: Session, job_id: int, module_id: int, pinned: Mapping[str, str]) -> tuple[dict[str, Any], dict[str, bytes]]:
    """FE 내부 렌더 요청 + 서버가 `render.local` 로 줄 이미지 바이트(저장소에서 읽음). 측정 워커와 N6 A+ 최종 렌더가 같이 쓴다.
    모듈이 현재 결과 판에 없거나 쓰는 파일 바이트가 고정 입력의 sha256 과 다르면(저장소 내용이 바뀜) 그리지 않는다 — AdoptionRejected(INPUT_CHANGED)."""
    from app import html_render
    from app.storage import get_store

    files: dict[str, bytes] = {}

    def url_for(key: str) -> str:
        data = get_store().get(key)
        name = sha256_bytes(data)[:32] + ".png"
        files[name] = data
        return html_render.BG_PREFIX + name

    req = render_request(db, job_id, module_id, pinned, url_for)
    if req is None:
        raise AdoptionRejected("모듈이 작업의 현재 결과 판에 없다", code=INPUT_CHANGED)
    for img in req["images"]:  # 쓰는 파일 바이트 = 고정 입력의 sha256(저장소 내용이 바뀌었으면 그리지 않는다)
        name = img["url"][len(html_render.BG_PREFIX):]
        if sha256_bytes(files[name]) != img["sha256"]:
            raise AdoptionRejected(f"이미지 칸 {img['imageSlotId']} 파일이 고정 입력과 다르다", code=INPUT_CHANGED)
    return req, files


def execute_render(attempt_id: int, fe_not_ready: str | None = None) -> dict[str, Any]:
    """모듈 측정 하나: 고정 입력 재대조 → 이미지 파일(저장소 · sha256 대조)을 서버가 `render.local` 로 제공 → FE 준비 정보 · 디자인 바이트
    sha256 대조 → FE `window.__pixlateAplusRender.render` → 인계(성공 = {response, scale} · 모듈 실패 = `failure_from_fe`) → 같은 태스크 채택.
    FE 판이 고정 값과 다르면 렌더하지 않고 실패(`APLUS_RENDER_VERSION_MISMATCH` — FE reason `version-mismatch` 와 같은 이름 · API enum 아님).
    렌더할 수 없음(`RenderUnavailable` — 브라우저 · FE · 시간 초과)은 기존 실패 경로(`APLUS_RENDER_UNEXPECTED`)다. 자동 · 복구 재시도는
    없다(`execution.automatic_retry_allowed` — 정책 결정 대기).

    fe_not_ready(조판 시도만 — app.tasks.run_aplus_render): 임대 전 FE 내부 경로 준비 확인(기존 제한 시간)이 실패한 사유. 측정 시도와 달리
    미루지 않고, 임대 · 고정 입력 재대조(판 고정 · 렌더 환경 · 입력 변경은 그 원인 그대로 실패)를 거친 뒤 하네스를 부르지 않고 그 모듈의
    호출 실패(`call-failed` — 기존 모듈 실패 사유)로 인계한다 → 채택(작업 잠금 · 취소 · 현재 시도 재검사) → system 저장 없음 · 후속(적용 후
    측정 시도 · 진행 판정). 중복 전달은 임대에서, 늦은 결과는 인계 등록에서 걸러진다(기존 실행 규칙)."""
    from app import db as app_db
    from app import html_render
    from app.execution import Envelope
    from app.flows import downstream
    from app.flows.common import report, submit

    def work(lease: execution.Lease) -> dict[str, Any]:
        job_id, module_id = int(lease.manifest["job_id"]), int(lease.manifest["module_id"])
        typeset = is_typeset(lease.manifest)
        db = app_db.SessionLocal()
        try:
            pinned, env = pinned_render(db, job_id), render_env()
            if pinned is None or env is None:
                raise AdoptionRejected("작업 판 고정 · 렌더 환경을 읽을 수 없다", code=INPUT_CHANGED)
            cur = _expected_manifest(db, job_id, module_id, pinned, env, lease.manifest)
            if cur is None or fingerprint(cur) != lease.fingerprint:
                raise AdoptionRejected("모듈 입력 · 판 · 렌더 환경이 고정 입력과 다르다", code=INPUT_CHANGED)
            if typeset:
                base, module, spec = _typeset_inputs(db, lease.run_id, job_id, module_id, lease.manifest, pinned, env)
            else:
                req, files = request_with_files(db, job_id, module_id, pinned)
        finally:
            db.close()
        if typeset and fe_not_ready is not None:  # FE 미준비 — 조판 성공 · 측정 통과 · 넘침 없음으로 남기지 않는다(사유만 내부 기록)
            got = {"ok": False, "result": None, "reason": "call-failed",
                   "detail": f"FE 내부 경로 준비 확인 실패(조판 전): {fe_not_ready}"[:500], "problems": None}
            out = Envelope(outcome="done", target_count=1, input_fingerprint=lease.fingerprint, impl_version=pinned["renderer_id"],
                           payload={"typeset": got})
            return report(attempt_id, submit(lease, out))
        if typeset:  # DB 를 닫은 뒤 — 서버 Chromium 측정 · AI 조판 동안 잠금 없음
            got = _run_typeset(base, module, spec, _ready_expect(pinned, env), f"typeset:{attempt_id}")
            out = Envelope(outcome="done", target_count=1, input_fingerprint=lease.fingerprint, impl_version=pinned["renderer_id"],
                           payload={"typeset": got})
            return report(attempt_id, submit(lease, out))
        res = html_render.render_aplus(req, files, _ready_expect(pinned, env))
        if not res["rendered"]:
            payload = failure_from_fe({"reason": "version-mismatch", "detail": "FE 판이 고정 값과 다르다: " + ", ".join(res["mismatch"])})
            out = Envelope(outcome="failed", target_count=1, input_fingerprint=lease.fingerprint, payload=payload)
        elif not (isinstance(res["response"], dict) and res["response"].get("ok") is True):
            out = Envelope(outcome="failed", target_count=1, input_fingerprint=lease.fingerprint,
                           payload=failure_from_fe(res["response"] if isinstance(res["response"], dict) else {}))
        else:
            out = Envelope(outcome="done", target_count=1, input_fingerprint=lease.fingerprint, impl_version=pinned["renderer_id"],
                           payload={"response": res["response"], "scale": html_render.OUTPUT_SCALE})
        return report(attempt_id, submit(lease, out))

    return downstream._guard(attempt_id, work)


def _typeset_inputs(db: Session, run_id: int, job_id: int, module_id: int, fixed: Mapping[str, Any], pinned: Mapping[str, str],
                    env: Mapping[str, Any]) -> tuple[Any, Any, Any]:
    """조판 입력(워커 — DB 안): 모듈 고정부(저장값) · AI 모듈(결과 판을 만든 원천 — 압축 결과가 완료면 압축, 아니면 7칸 구성:
    `aplus_stage.AplusResultHandler._parse` 와 같은 규칙) · 작업에 고정된 규격. 원천 인계가 고정 값과 다르면 입력 변경(AdoptionRejected)."""
    from app import aplus_adapters
    from app.flows import aplus_flow, aplus_pin
    from pipeline.types import AplusCompressResult, AplusPlan

    base = module_base(db, job_id, module_id, pinned, env)
    if base is None:
        raise AdoptionRejected("모듈이 작업의 현재 결과 판에 없다", code=INPUT_CHANGED)
    plan_r = aplus_flow._report_of(db, run_id, job_id, "plan", fixed.get("plan"))
    source: Any = AplusPlan.model_validate(aplus_adapters.aplus_result_from_report(plan_r))
    if fixed.get("compress") is not None:
        comp_r = aplus_flow._report_of(db, run_id, job_id, "compress", fixed["compress"])
        if comp_r.outcome == "completed":
            source = AplusCompressResult.model_validate(aplus_adapters.aplus_result_from_report(comp_r))
    mods = [sp.module for sp in (source.slots or []) if sp.slot == base.slot and sp.module is not None]
    if len(mods) != 1:
        raise AdoptionRejected(f"결과 판 원천에 구성 자리 {base.slot} 모듈이 없다", code=INPUT_CHANGED)
    pin = aplus_pin.job_pin(db, job_id)
    return base, mods[0], aplus_pin.load_pinned_spec(pin["raw"], pin["spec_sha256"])


def _run_typeset(base: Any, module: Any, spec: Any, expect: Mapping[str, str], key_prefix: str) -> dict[str, Any]:
    """모듈 하나 조판(`aplus_typeset_measure.typeset_module`) — FE 측정 함수는 서버 Chromium(`html_render.measure_aplus`). 인계 본문 모양으로 돌려준다.
    FE 판이 고정 값과 다르면 그 모듈의 FE 모듈 실패(`version-mismatch` — 내부 렌더 · N6 와 같은 이름)로 기록한다."""
    from app import ai_adapters, html_render
    from app.flows import aplus_typeset_measure as tm

    def call(req: dict[str, Any]) -> Any:
        res = html_render.measure_aplus(req, dict(expect))
        if not res["measured"]:
            raise tm.ModuleMeasureFailed("version-mismatch", "FE 판이 고정 값과 다르다: " + ", ".join(res["mismatch"]))
        return res["response"]

    r = tm.typeset_module(base, module, call, spec, ai_adapters._load_cfg(), key_prefix=key_prefix)
    return {"ok": r.ok, "result": json.loads(json.dumps(r.result, ensure_ascii=False)) if r.result is not None else None,
            "reason": r.reason, "detail": r.detail, "problems": dict(r.problems) if r.problems else None}


def current_measure(db: Session, module_id: int) -> dict[str, Any] | None:
    """모듈의 현재 측정 — 현재 시도가 done · 그 측정이 채택 가능 · 지금 다시 만든 고정 입력 지문이 시도 지문과 같을 때만(측정 시각 순서로 고르지 않는다)."""
    row = db.execute(text(
        "SELECT t.id AS task_id, t.status, t.input_fingerprint, r.job_id, mm.result, mm.complete, mm.adoptable, mm.measured_at "
        "FROM job_async_task t LEFT JOIN aplus_module_measure mm ON mm.task_id = t.id "
        "JOIN aplus_module m ON m.id = t.unit_id JOIN aplus_result r ON r.id = m.result_id "
        "WHERE t.stage = :s AND t.unit_id = :m AND t.is_current AND r.job_id = t.job_id "
        "ORDER BY t.parent_task_id DESC LIMIT 1"),  # 최근 실행의 현재 시도 하나 — 그 시도가 done 이 아니면 현재 측정 없음
        {"s": STAGE, "m": module_id}).mappings().first()
    if row is None or row["status"] != "done" or not row["adoptable"]:
        return None
    pinned, env = pinned_render(db, row["job_id"]), render_env()
    if pinned is None or env is None:
        return None
    m = build_manifest(db, row["job_id"], module_id, pinned, env)
    if m is None or fingerprint(m) != row["input_fingerprint"]:
        return None
    return dict(row)


# ── 공개 AplusModule.images · render(README 7.9 ③ A11 — 12-04 BE 최종 제안 · FE 동의 12-05) ─────────────────────────────────────
# 제안의 필드 · 값만 낸다(새 필드 · 상태 없음). 읽기만 한다 — 조회는 호출자가 한 조회 시점으로 연다(preview_view.read_snapshot).
_RENDER_STATUSES = ("pending", "running", "done", "failed")  # 기존 RenderStatus 그대로 — 그 밖(취소 등)의 현재 시도는 내지 않는다(섹션 선례)


def public_images(db: Session, module_id: int) -> list[dict[str, Any]]:
    """모듈의 이미지 칸 전부(제외 모듈 포함 · 따로 거르지 않음). url · width · height = 실제로 쓰는 파일 하나(누끼 done 이면 누끼, 아니면 크롭 —
    측정 · 최종 렌더와 같은 `_used_file`)의 서명 URL(기존 이미지와 같은 만료)과 저장한 실제 픽셀 크기. 누끼 실패 원인은 내지 않는다."""
    from app import s3

    out = []
    for i in _images(db, module_id):
        _kind, key, _sha, w, h = _used_file(i)
        out.append({"imageSlotId": i["id"], "fieldPath": i["field_path"], "url": s3.presigned_get(key), "width": w, "height": h,
                    "aiFit": i["ai_fit"], "cutout": i["cutout_status"]})
    return out


def public_render(db: Session, job_id: int, module_id: int, pinned: Mapping[str, str] | None, env: Mapping[str, Any] | None
                  ) -> dict[str, Any]:
    """`render = {inputFingerprint, attempt, result, isCurrent}`.
    - inputFingerprint: 지금 DB 값으로 만든 측정 고정 입력의 지문(측정 시도와 같은 `build_manifest` — 이미지 URL · bucket 없음).
      판 고정 · 렌더 환경이 없거나 모듈이 현재 결과 판에 없으면 null(비교할 수 없음).
    - attempt: 최근 실행의 현재 측정 시도 {status, inputFingerprint}. 없거나 · 조판 시도(N4 — 측정 시도 아님)거나 · 상태가 RenderStatus 밖이면 null.
    - result: 채택된 측정 중 마지막 것(adoptable — 수집 완료 + 입력 불일치 없음) {inputFingerprint, overflow}. 새 시도가 진행 중 · 실패 ·
      채택 불가라는 것만으로 이 값을 버리지 않는다. overflow = textSlotId → 글자 넘침(판정 `ink_overflow` — `PreviewRenderResult.overflow`
      와 같은 규칙: isCurrent 일 때만 싣고 아니면 null). 판정할 수 없는 칸(ink_overflow None — 판정 상자 없음 · 빈 칸 등)은 false 로
      채우지 않고 키를 싣지 않는다. 내부 진단값 — N5 표시 · 이미지 경계 · 단독 확정 차단의 근거가 아니다.
    - isCurrent: inputFingerprint ≠ null ∧ result ≠ null ∧ result.inputFingerprint == inputFingerprint."""
    fp = None
    if pinned is not None and env is not None:
        m = build_manifest(db, job_id, module_id, pinned, env)
        fp = fingerprint(m) if m is not None else None
    a = db.execute(text(
        "SELECT t.status, t.input_fingerprint, t.input_manifest ->> 'kind' AS kind FROM job_async_task t "
        "WHERE t.job_id = :j AND t.stage = :s AND t.unit_id = :m AND t.is_current ORDER BY t.parent_task_id DESC LIMIT 1"),
        {"j": job_id, "s": STAGE, "m": module_id}).mappings().first()
    attempt = None
    if a is not None and a["kind"] != TYPESET_KIND and a["status"] in _RENDER_STATUSES:
        attempt = {"status": a["status"], "inputFingerprint": a["input_fingerprint"]}
    r = db.execute(text(
        "SELECT mm.input_fingerprint, mm.result FROM aplus_module_measure mm JOIN job_async_task t ON t.id = mm.task_id "
        "WHERE mm.module_id = :m AND mm.adoptable AND t.job_id = :j AND t.status = 'done' ORDER BY mm.id DESC LIMIT 1"),
        {"m": module_id, "j": job_id}).mappings().first()
    is_current = fp is not None and r is not None and r["input_fingerprint"] == fp
    result = None
    if r is not None:
        overflow = None
        if is_current:
            judged = (json_value(r["result"]) or {}).get("texts") or {}
            overflow = {}
            for t in _texts(db, module_id):
                v = (judged.get(t["field_path"]) or {}).get("ink_overflow")
                if isinstance(v, bool):
                    overflow[str(t["id"])] = v
        result = {"inputFingerprint": r["input_fingerprint"], "overflow": overflow}
    return {"inputFingerprint": fp, "attempt": attempt, "result": result, "isCurrent": is_current}


execution.register_handler(STAGE, AplusRenderHandler())
