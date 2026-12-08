"""A+ 이미지 칸(일반 크롭 · 누끼) — 채택 전 파일 준비와 채택 트랜잭션 안 행 저장(README 7.9 ② 「이미지 슬롯」 · 0025 `aplus_image_slot`).

두 부분으로 나눈다(A 결정 12-03 — 크롭은 채택 트랜잭션 전에 준비하고 DB 채택은 짧게 끝낸다).

1) `prepare_images` — 워커 쪽(채택 전). 7칸 구성의 이미지 칸마다 일반 크롭을 만들고(AI-39 `crop_slot` — 지운 섹션 우선 · 없으면 원본 + 대체 표시),
   누끼를 요청한 칸은 누끼 결과(AI `AplusCutoutResult`)를 붙인다. 파일은 작업 접두사 `aplus/job-{jobId}/` 아래 내용 주소 키
   (`crop/{sha256}.png` · `cutout/{sha256}.png`)로 `put_if_absent` 한다 — 같은 내용의 재실행 · 재전달은 같은 키가 된다.
   결과는 채택 인계 본문의 `images` 목록(BE 내부 · 공개 아님)이다.
   - **크롭 입력 오류**(섹션 크기 불일치 · 자리가 섹션 밖 · 섹션 없음 · 누끼 결과가 구성과 안 맞음)는 다시 해도 같으므로
     `AdapterFailed("APLUS_CUTOUT_INPUT_INVALID", retryable=False)` — 어댑터 이름 규칙(`APLUS_<단계>_<종류>`)과 envelope 기본값 그대로다(새 이름 없음).
   - **저장소 · 실행 오류**(파일 읽기 · 업로드 등)는 잡지 않는다 — 워커의 기존 분류(`_guard` 의 `<STAGE>_UNEXPECTED` · retryable)로 간다.
     입력 오류(input_invalid)로 묶지 않는다.
   - 누끼 실패 · 런타임 부재는 크롭으로 진행한다(AI-32 — 칸별 대체). 그 칸은 `cutout.status = failed` 와 원래 오류를 남긴다.
     누끼 파일의 실제 픽셀 크기가 누끼 결과의 width · height 와 다르면(읽을 수 없음 포함) 같은 칸별 대체로 failed 다
     (공개 images[] 크기 보장 — ③ A11 · 12-04 BE 제안 · FE 동의 12-05).
   - 채택이 실패하거나 삭제와 엇갈려 남은 파일은 작업 접두사 안에 있으므로 취소 · 카드 삭제 · 정리 재시도(접두사 단위)가 회수한다.

2) `parse_images` · `save_image_slots` — 채택 트랜잭션 안(`AplusResultHandler.adopt`). 본문을 구성과 대조하고(자리 · 칸 경로 · 섹션 ·
   자리 · fit · 누끼 요청이 모두 같아야 한다), 키는 그 작업의 접두사 · 내용 주소 형식만 받는다. 어긋나면 ValueError → 핸들러가 영구 거절로 바꾼다.
   저장소 조회는 하지 않는다(채택을 짧게 — 파일 준비는 1)의 몫).

**운영 흐름에 연결하지 않았다**: A+ 단계 진행 · 결과 판 채택을 부르는 워커가 아직 없다(활성화 단계). 이 모듈은 경계와 시험만 둔다.
"""
from __future__ import annotations

import hashlib
import io
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Sequence

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.ai_adapters import AdapterFailed
from app.flows.cancel import aplus_image_prefix
from app.flows.common import parse_key

INPUT_INVALID = "APLUS_CUTOUT_INPUT_INVALID"  # 어댑터 규칙 APLUS_<단계>_<종류> — aplus_cutout 단계의 input_invalid
_PATH = re.compile(r"^(image|mark|items\[(\d+)\]\.image)$")
_SHA = re.compile(r"^[0-9a-f]{64}$")
_FITS = ("contain", "cover")


@dataclass(frozen=True)
class ImageField:
    """7칸 구성의 이미지 칸 하나. field = image · mark · image(항목), field_path = image · mark · items[i].image(누끼 결과의 field 와 같다)."""
    position: int
    field: str
    item_index: int | None
    field_path: str
    section_key: str
    bbox: dict[str, int]
    fit: str
    cutout: bool


def image_fields(plan: Any) -> list[ImageField]:
    """`AplusPlan`(status ok) → 이미지 칸 목록(칸 순서 → 큰 사진 · 마크 · 항목 순 — AI `cutout.targets` 와 같은 순서)."""
    if plan.status != "ok" or plan.slots is None:
        raise ValueError(f"구성 실패 결과에는 이미지 칸이 없다: {plan.status}")
    out: list[ImageField] = []
    for sp in plan.slots:
        m = sp.module
        if sp.template is None or m is None:
            continue
        cands = [("image", None, "image", m.image), ("mark", None, "mark", m.mark)]
        cands += [("image", i, f"items[{i}].image", it.image) for i, it in enumerate(m.items)]
        out += [ImageField(position=sp.slot, field=f, item_index=i, field_path=p, section_key=img.section_key,
                           bbox={"x": img.bbox.x, "y": img.bbox.y, "w": img.bbox.w, "h": img.bbox.h}, fit=img.fit, cutout=bool(img.cutout))
                for f, i, p, img in cands if img is not None]
    return out


# ── 1) 채택 전 준비(워커) ─────────────────────────────────────────────────────────────────────────────────
def _invalid(message: str) -> AdapterFailed:
    from pipeline.handoff.envelope import RETRYABLE_DEFAULT

    return AdapterFailed(INPUT_INVALID, message, retryable=RETRYABLE_DEFAULT["input_invalid"])


def _upload(store: Any, job_id: int, kind: str, png: bytes) -> dict[str, Any]:
    sha = hashlib.sha256(png).hexdigest()
    key = f"{aplus_image_prefix(job_id)}{kind}/{sha}.png"
    store.put_if_absent(key, png, "image/png")  # 저장소 오류는 올린다(실행 오류 — 기존 재시도 분류)
    return {"key": key, "sha256": sha}


def _png(image: Any) -> bytes:
    buf = io.BytesIO()
    image.save(buf, format="PNG")
    return buf.getvalue()


def _file_size(data: bytes) -> tuple[int, int] | None:
    """이미지 파일의 실제 픽셀 크기(머리만 읽는다). 이미지로 읽을 수 없으면 None(크기를 확인할 수 없음)."""
    from PIL import Image, UnidentifiedImageError

    try:
        with Image.open(io.BytesIO(data)) as im:
            return im.size
    except (UnidentifiedImageError, OSError, ValueError):
        return None


def prepare_images(job_id: int, plan: Any, sections: Sequence[Any], erased_images: Mapping[str, Any],
                   cutout: Any | None, store: Any) -> list[dict[str, Any]]:
    """채택 인계 본문의 `images`. `sections` = 구성에 쓴 섹션(AI `Section`), `erased_images` = section_key → 글자 지운 섹션 이미지 경로,
    `cutout` = 누끼 결과(`AplusCutoutResult` · 요청이 없으면 None 가능). 오류 구분은 모듈 문서 1)."""
    from pipeline.handoff.aplus import crop_slot
    from pipeline.types import BBox

    fields = image_fields(plan)
    by_key = {s.section_key: s for s in sections}
    cut = {(c.slot, c.field): c for c in (cutout.items if cutout is not None else [])}
    wanted = {(f.position, f.field_path) for f in fields if f.cutout}
    extra = sorted(set(cut) - wanted)
    if extra:
        raise _invalid(f"누끼를 요청하지 않은 칸의 누끼 결과가 있다: {extra}")
    out: list[dict[str, Any]] = []
    for f in fields:
        sec = by_key.get(f.section_key)
        if sec is None:
            raise _invalid(f"칸 {f.position} {f.field_path}: 섹션 {f.section_key} 이 입력에 없다")
        try:
            crop = crop_slot(sec, erased_images.get(f.section_key), BBox(**f.bbox))
        except ValueError as e:  # 크기 불일치 · 자리가 섹션 밖 — 크롭을 만들 수 없는 별도 실패(AI-32 · AI-39)
            raise _invalid(f"칸 {f.position} {f.field_path}: {e}") from e
        flags = list(crop.flags)
        item: dict[str, Any] = {
            "position": f.position, "field_path": f.field_path, "section_key": f.section_key, "bbox": dict(f.bbox),
            "fit": f.fit, "cutout_requested": f.cutout,
            "crop": {"source": crop.source, **_upload(store, job_id, "crop", _png(crop.image)),
                     "width": crop.image.width, "height": crop.image.height},
        }
        if not f.cutout:
            item["cutout"] = {"status": "none"}
        else:
            c = cut.get((f.position, f.field_path))
            if c is None or c.section_key != f.section_key:
                raise _invalid(f"칸 {f.position} {f.field_path}: 누끼 요청에 맞는 누끼 결과가 없다")
            flags += [x for x in c.flags if x not in flags]
            if c.status == "ok":
                png = Path(c.image_path).read_bytes()  # 읽기 실패는 실행 오류(올린다)
                real = _file_size(png)
                if real != (c.width, c.height):
                    # 공개 images[] width · height = url 파일의 실제 픽셀(③ A11 — 12-04 BE 제안 · FE 동의 12-05): 저장할 때 파일 크기와
                    # 다시 대조하고, 다르면(읽을 수 없음 포함) 그 칸은 누끼 실패 — 크롭을 쓴다(칸별 대체 AI-32 와 같다). 원인은 내부 기록만(공개 안 함)
                    item["cutout"] = {"status": "failed",
                                      "error": f"cutout_size_mismatch: reported {c.width}x{c.height}, file {real}"}
                else:
                    item["cutout"] = {"status": "done", "source": c.source, **_upload(store, job_id, "cutout", png),
                                      "width": c.width, "height": c.height}
            else:
                item["cutout"] = {"status": "failed", "error": c.error}  # 칸별 대체 — 크롭을 쓴다(AI-32)
        item["flags"] = flags
        out.append(item)
    return out


# ── 2) 채택 트랜잭션 안 ───────────────────────────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class ImageRow:
    position: int
    field: str
    item_index: int | None
    field_path: str
    source_section_id: int
    crop_bbox: dict[str, int]
    ai_fit: str
    cutout_requested: bool
    crop_source: str
    crop_key: str
    crop_sha256: str
    crop_width: int
    crop_height: int
    cutout_status: str
    cutout_source: str | None
    cutout_key: str | None
    cutout_sha256: str | None
    cutout_width: int | None
    cutout_height: int | None
    cutout_error: str | None
    flags: list[str]


def _file(job_id: int, kind: str, raw: Mapping[str, Any], where: str) -> tuple[str, str, int, int]:
    key, sha, w, h = raw.get("key"), raw.get("sha256"), raw.get("width"), raw.get("height")
    if not isinstance(sha, str) or not _SHA.match(sha):
        raise ValueError(f"{where}: {kind} sha256 형식이 아니다")
    if key != f"{aplus_image_prefix(job_id)}{kind}/{sha}.png":
        raise ValueError(f"{where}: {kind} 키가 이 작업의 접두사 · 내용 주소 형식이 아니다: {key!r}")
    if not (isinstance(w, int) and isinstance(h, int) and w > 0 and h > 0) or isinstance(w, bool) or isinstance(h, bool):
        raise ValueError(f"{where}: {kind} 크기가 양의 정수가 아니다")
    return key, sha, w, h


def parse_images(job_id: int, fields: Sequence[ImageField], raw: Any) -> list[ImageRow]:
    """채택 본문 `images` → 저장 행. 구성의 이미지 칸과 하나씩 맞아야 한다(빠짐 · 남음 · 값 다름 = ValueError — DB 접근 없음)."""
    if not isinstance(raw, list):
        raise ValueError("images 가 목록이 아니다")
    want = {(f.position, f.field_path): f for f in fields}
    rows: list[ImageRow] = []
    seen: set[tuple[int, str]] = set()
    for it in raw:
        if not isinstance(it, dict):
            raise ValueError("images 항목이 객체가 아니다")
        k = (it.get("position"), it.get("field_path"))
        f = want.get(k)  # type: ignore[arg-type]
        if f is None or k in seen:
            raise ValueError(f"구성에 없거나 겹친 이미지 칸: {k}")
        seen.add(k)  # type: ignore[arg-type]
        where = f"칸 {f.position} {f.field_path}"
        if (it.get("section_key"), it.get("bbox"), it.get("fit"), it.get("cutout_requested")) != (f.section_key, f.bbox, f.fit, f.cutout):
            raise ValueError(f"{where}: 섹션 · 자리 · fit · 누끼 요청이 구성과 다르다")
        sid = parse_key(f.section_key, "sec")
        if sid is None:
            raise ValueError(f"{where}: 서버 섹션 키가 아닌 출처 {f.section_key!r}")
        crop = it.get("crop") or {}
        if crop.get("source") not in ("erased", "original"):
            raise ValueError(f"{where}: 크롭 원천 값이 아니다")
        ck, cs, cw, chh = _file(job_id, "crop", crop, where)
        if (cw, chh) != (f.bbox["w"], f.bbox["h"]):
            raise ValueError(f"{where}: 크롭 크기 {(cw, chh)} 가 자리 크기와 다르다")
        cut = it.get("cutout") or {}
        st = cut.get("status")
        u_src = u_key = u_sha = u_err = None
        u_w = u_h = None
        if st == "none":
            if f.cutout:
                raise ValueError(f"{where}: 누끼 요청 칸에 누끼 결과가 없다")
        elif st in ("done", "failed"):
            if not f.cutout:
                raise ValueError(f"{where}: 누끼 요청 없는 칸에 누끼 결과가 있다")
            if st == "done":
                if cut.get("source") not in ("erased", "original"):
                    raise ValueError(f"{where}: 누끼 원천 값이 아니다")
                u_src = cut["source"]
                u_key, u_sha, u_w, u_h = _file(job_id, "cutout", cut, where)
            else:
                u_err = cut.get("error")
                if not isinstance(u_err, str) or not u_err:
                    raise ValueError(f"{where}: 누끼 실패에 오류가 없다")
        else:
            raise ValueError(f"{where}: 누끼 상태 값이 아니다")
        flags = it.get("flags")
        if not isinstance(flags, list) or not all(isinstance(x, str) for x in flags):
            raise ValueError(f"{where}: flags 가 문자열 목록이 아니다")
        rows.append(ImageRow(position=f.position, field=f.field, item_index=f.item_index, field_path=f.field_path, source_section_id=sid,
                             crop_bbox=dict(f.bbox), ai_fit=f.fit, cutout_requested=f.cutout, crop_source=crop["source"], crop_key=ck,
                             crop_sha256=cs, crop_width=cw, crop_height=chh, cutout_status=st, cutout_source=u_src, cutout_key=u_key,
                             cutout_sha256=u_sha, cutout_width=u_w, cutout_height=u_h, cutout_error=u_err, flags=list(flags)))
    missing = sorted(set(want) - seen)
    if missing:
        raise ValueError(f"이미지 칸 준비 결과가 빠졌다: {missing}")
    return rows


def save_image_slots(db: Session, result_id: int, rows: Sequence[ImageRow]) -> list[int]:
    """결과 판의 모듈에 이미지 칸 행을 넣는다(호출자 트랜잭션 · 커밋하지 않음). imageSlotId = 행 id(A 결정 12-03)."""
    import json

    mods = {r[0]: r[1] for r in db.execute(text("SELECT position, id FROM aplus_module WHERE result_id = :r"), {"r": result_id}).all()}
    ids: list[int] = []
    for r in rows:
        mid = mods.get(r.position)
        if mid is None:
            raise ValueError(f"결과 판에 자리 {r.position} 모듈이 없다")
        ids.append(db.execute(text(
            "INSERT INTO aplus_image_slot (module_id, field, item_index, field_path, source_section_id, crop_bbox, ai_fit, cutout_requested, "
            "crop_source, crop_key, crop_sha256, crop_width, crop_height, cutout_status, cutout_source, cutout_key, cutout_sha256, "
            "cutout_width, cutout_height, cutout_error, flags) VALUES (:m, :f, :i, :fp, :s, CAST(:b AS jsonb), :fit, :cr, :cs, :ck, :csha, "
            ":cw, :ch, :us, :usrc, :uk, :usha, :uw, :uh, :ue, CAST(:fl AS jsonb)) RETURNING id"),
            {"m": mid, "f": r.field, "i": r.item_index, "fp": r.field_path, "s": r.source_section_id, "b": json.dumps(r.crop_bbox),
             "fit": r.ai_fit, "cr": r.cutout_requested, "cs": r.crop_source, "ck": r.crop_key, "csha": r.crop_sha256, "cw": r.crop_width,
             "ch": r.crop_height, "us": r.cutout_status, "usrc": r.cutout_source, "uk": r.cutout_key, "usha": r.cutout_sha256,
             "uw": r.cutout_width, "uh": r.cutout_height, "ue": r.cutout_error, "fl": json.dumps(r.flags, ensure_ascii=False)}).scalar())
    return ids
