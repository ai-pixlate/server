"""FIN — 최종 산출물 (API-FIN-01~06, 🟢9월).

FIN-01(렌더 큐)·FIN-02(산출물 목록)·FIN-03(검증)·FIN-04(묶음=content.csv 생성)·
FIN-05(다운로드 presigned)·FIN-06(저장) 실제 DB/S3.
"""
import csv
import io
import logging
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.orm import Session

from app import layout_adjust, s3
from app.db import get_db
from app.job_access import job_visible, removed
from app.schemas import ArtifactType
from app.security import get_current_seller

router = APIRouter(tags=["Finalize"])
log = logging.getLogger(__name__)


class ExportRequest(BaseModel):
    components: list[str] = ["content.csv"]


def _job_owned(db: Session, job_id: int, seller_id: int) -> bool:
    """소유 · 카드 삭제 아님(LIB-02 — 삭제한 작업은 없는 작업, app.job_access)."""
    return job_visible(db, job_id, seller_id)


def _not_found_if_removed(db: Session, job: dict) -> None:
    """작업 행 잠금 아래 다시 읽은 행이 카드 삭제됐으면(잠금 대기 중 삭제가 먼저 커밋됨) 404 — 삭제 뒤 새 파일 · 링크 · 저장을 막는다."""
    if removed(job):
        db.rollback()
        raise HTTPException(status_code=404, detail="job not found")


def _require_job_owned(db: Session, job_id: int, seller_id: int) -> None:
    if not _job_owned(db, job_id, seller_id):
        raise HTTPException(status_code=404, detail="job not found")


# ── FIN-01·02: Celery 큐 / 실제 DB ────────────────────────────────
@router.post("/jobs/{job_id}/render", status_code=202, summary="API-FIN-01 최종 이미지 렌더링 (Celery 큐)")
def render(job_id: int, response: Response, db: Session = Depends(get_db), seller_id: int = Depends(get_current_seller)):
    """N6 수동 재렌더. 진행 중이면 그 시도, 실패(시간 초과 포함)면 새 재시도 시도(누적 한도), 저장 뒤(done)면 새 최종 렌더 실행을 만든다.
    저장 대기(review · N6)는 409(PM 11-25 — 재렌더 차단).
    누적 한도를 소진해 실행이 failed 로 닫혔으면 409 RETRY_NOT_ALLOWED — 새 실행·시도를 만들지 않는다.
    renderTaskId 는 job_async_task.id(시도) — JOB-05 폴링 대상이다."""
    from app import execution
    from app.flows.final import start_final_render

    _require_job_owned(db, job_id, seller_id)
    job = execution.lock_job(db, job_id)
    _not_found_if_removed(db, job)  # 카드 삭제한 작업은 다시 렌더하지 않는다(LIB-02 — 결과물 파일을 다시 만들지 않게)
    # 최종 렌더 중(processing — 진행 중 시도 반환) · 렌더 오류(failed — 사용자 재시도) · 저장 뒤(done — 기존 동작 유지). README 7.8 ③
    # 저장 대기(review · N6)의 재렌더는 PM 11-25 요청으로 막는다(409 INVALID_STATE — 사유 값은 합의 전이라 두지 않음)
    if job["current_step"] != "N6" or job["status"] not in ("processing", "failed", "done"):
        db.rollback()
        msg = "저장 대기에서는 다시 렌더하지 않는다" if job["status"] == "review" and job["current_step"] == "N6" else "최종 렌더는 N6 에서만"
        raise HTTPException(status_code=409, detail={"code": "INVALID_STATE", "message": msg})
    try:
        task_id = start_final_render(db, job_id)
    except execution.RetryNotAllowed as e:
        db.rollback()
        raise HTTPException(status_code=409, detail={"code": "RETRY_NOT_ALLOWED", "message": str(e)}) from e
    if job["status"] == "failed":  # 렌더 오류에서 다시 그리면 최종 렌더 중. 저장한 작업(done)은 그대로
        from app.flows.common import set_job_state

        set_job_state(db, job_id, status="processing", step="N6", ufs="rendering")
    db.commit()
    execution.dispatch([task_id])
    response.status_code = 202
    return {"jobId": job_id, "accepted": True, "renderTaskId": task_id}


# 계약(DeliverableList.components[].type)의 닫힌 4종. N6 내보내기 패널은 이
# 목록으로 행을 그리므로, 아직 생성 전인 타입도 artifactId=null·status='pending'
# 으로 함께 내려준다(계약이 artifactId nullable·status pending을 허용하는 이유).
_COMPONENT_TYPES = ("images", "csv", "html", "psd")


def _components(db: Session, job_id: int) -> list[dict]:
    rows = db.execute(
        text(
            "SELECT id, artifact_type, is_generated, is_active FROM export_artifact "
            "WHERE job_id = :j ORDER BY id"
        ),
        {"j": job_id},
    ).mappings().all()
    by_type = {r["artifact_type"]: r for r in rows}

    out = []
    for t in _COMPONENT_TYPES:
        r = by_type.get(t)
        is_generated = bool(r["is_generated"]) if r else False
        out.append({
            "artifactId": r["id"] if r else None,
            "type": t,
            "status": "generated" if is_generated else "pending",
            "isGenerated": is_generated,
            # 행이 없으면 export_artifact.is_active의 스키마 기본값(true)을 따른다. 이번 릴리즈에 없는 구성요소(html·psd)는 비활성
            "isActive": (bool(r["is_active"]) if r else True) and t in _EXPORTABLE,
            "failedCount": 0,
            "retryAction": None,
        })
    return out


@router.get("/jobs/{job_id}/deliverables", summary="API-FIN-02 산출물 목록 (DB)")
def deliverables(job_id: int, db: Session = Depends(get_db), seller_id: int = Depends(get_current_seller)):
    _require_job_owned(db, job_id, seller_id)
    rows = db.execute(
        text(
            "SELECT id, source_image_id, usage_type, image_url, format, color_space, "
            "file_size, render_status, validation_result FROM deliverable "
            "WHERE job_id = :j ORDER BY id"
        ),
        {"j": job_id},
    ).mappings().all()
    return {
        "deliverables": [
            {
                "id": r["id"],
                "sourceImageId": r["source_image_id"],
                "usageType": r["usage_type"],
                "imageUrl": s3.presigned_get(r["image_url"]),
                "format": r["format"],
                "colorSpace": r["color_space"],
                "fileSize": r["file_size"],
                "renderStatus": r["render_status"],
                "validationResult": r["validation_result"],
            }
            for r in rows
        ],
        # 계약 필수 필드. 빠져 있으면 FE N6 내보내기 패널이 행 0개로 비어
        # 선택할 산출물이 없어 "선택 항목 내보내기"가 영구 비활성된다.
        "components": _components(db, job_id),
    }


# ── FIN-03·04·05·06: 실제 DB / S3 ─────────────────────────────────
@router.get("/jobs/{job_id}/validation", summary="API-FIN-03 규격 검증 상세 (DB)")
def validation(job_id: int, db: Session = Depends(get_db), seller_id: int = Depends(get_current_seller)):
    _require_job_owned(db, job_id, seller_id)
    rows = db.execute(
        text(
            "SELECT id, usage_type, validation_result FROM deliverable "
            "WHERE job_id = :j ORDER BY id"
        ),
        {"j": job_id},
    ).mappings().all()
    # 계약(FIN-03)은 ValidationDetail[] 배열이다 — {deliverables:[...]} 래퍼가 아니다.
    # validation_result(JSONB)는 렌더 엔진이 채운다(checks[]). 없으면 빈 배열.
    # scope는 계약 enum(detail·thumbnail_main·thumbnail_sub·all)이라 deliverable의
    # usage_type을 쓴다 — checks[].scope('image')는 계약 enum 값이 아니다.
    out = []
    for r in rows:
        vr = r["validation_result"] or {}
        for c in vr.get("checks", []):
            actual = c.get("actual")
            out.append({
                "itemKey": c.get("key"),
                "scope": r["usage_type"],
                "passed": c.get("passed"),
                "measuredValue": None if actual is None else str(actual),
                "severity": c.get("severity", "error"),
            })
    return out


_EXPORTABLE = ("csv", "images")  # 1.0.0 에서 만드는 구성요소. html·psd 는 생성기가 없어 이번 릴리즈 범위 밖(2026-10-14 결정)
_ALIASES = {"content.csv": "csv"}
# 계약 FIN-04 "content.csv(formula injection 방어)" — 2026-10-15 확정 규칙.
# 수식 시작 문자(반각·전각)와, 값 맨 앞에 오면 그 자체로 위험한 제어문자(OWASP CSV Injection 목록 + LF).
_CSV_FORMULA_CHARS = frozenset("=+-@＝＋－＠")
_CSV_LEADING_CONTROL = ("\t", "\r", "\n")
_CSV_LEADING_SPACE = " \t\r\n 　"  # 앞 공백(스페이스·탭·CR·LF·NBSP·전각 공백)을 건너뛰고 첫 글자를 본다


def _csv_cell(value: str | None) -> str:
    """사용자·모델 문자열 셀 하나(sourceKo·trans1). 값이 탭·CR·LF 로 시작하거나, 앞 공백을 건너뛴 첫 글자가
    = + - @ 또는 전각 ＝ ＋ － ＠ 이면 원문 앞에 ' 를 붙여 스프레드시트가 텍스트로 열게 한다.
    DB 값은 바꾸지 않고 CSV 출력에만 적용한다. 그 밖의 문자열은 그대로 둔다(따옴표·쉼표·줄바꿈은 csv 모듈이 처리).
    -5·-10% off 같은 값도 '-5 로 나가 문자열이 된다(확정 규칙에서 수용). 실제 스프레드시트에서의 수식 실행 방지는
    프로그램·열기 방식별로 따로 확인한다. 재업로드(API-FIN-07)를 만들 때는 이 접두를 되돌리는 규칙이 함께 필요하다."""
    if not value:
        return ""
    if value.startswith(_CSV_LEADING_CONTROL) or value.lstrip(_CSV_LEADING_SPACE)[:1] in _CSV_FORMULA_CHARS:
        return "'" + value
    return value
_EXT = {"zip": "zip", "images": "zip", "csv": "csv", "html": "html"}  # 다운로드 파일 확장자(images 는 zip 묶음)

# A+ 작업의 content.csv(README 7.9 ③ P6 · docs/openapi.yaml exportCreate 「A+ 작업」).
# - **PM 확정 12-04**: 한 줄 = 포함 모듈의 텍스트 슬롯 하나(PRD F-EXP-02) · 파일 열 2개(bakedFile · imageFiles) 추가 ·
#   포함 모듈은 텍스트 슬롯이 없어도 반드시 나온다 · 제외 모듈은 나오지 않는다.
# - **합의(FE 12-04)**: 헤더 8열(아래 상수) · 텍스트 슬롯 0개 포함 모듈 = 대표 줄 하나(textSlotId · fieldPath · text 빈칸 — 가짜 id 없음) ·
#   값이 빈 슬롯은 그 슬롯의 보통 줄(textSlotId · fieldPath 있음 · text 빈칸) · bakedFile = 그 줄 모듈의 baked/ 경로(같은 모듈 줄은 같은 값) ·
#   imageFiles = 그 모듈의 실제 사용 파일(images/) 경로를 이미지 칸 id 순서로 `;` 이음(없으면 빈칸) · 경로 = ZIP 맨 위 기준 상대 경로 · `/`
#   (images.zip · export.zip 같은 경로).
APLUS_CSV_COLUMNS = ("displayOrder", "moduleId", "template", "textSlotId", "fieldPath", "text",
                     "bakedFile", "imageFiles")  # 합의(FE 12-04)
APLUS_CSV_FILE_SEP = ";"  # imageFiles 구분자 — 합의(FE 12-04)


def _aplus_slot_entries(db: Session, module_id: int, display_order: int) -> list[tuple[str | None, str, str | None, str | None]]:
    """모듈 이미지 칸(id 순서)마다 (zip 안 이름 | None, 종류, 저장 키, sha256) — 렌더와 같은 파일(aplus_render._used_file).
    키가 없으면 이름 None(묶음은 만들지 않고 · csv 에는 적지 않는다). content.csv 와 묶음이 같은 함수로 이름을 정한다."""
    from app.flows import aplus_render as ar

    out = []
    for i in ar._images(db, module_id):
        try:
            kind, key, sha, _w, _h = ar._used_file(i)
        except (AttributeError, TypeError):  # 칸 파일 기록 없음(sha256 null)
            out.append((None, "", None, None))
            continue
        out.append((_aplus_slot_name(display_order, i["field_path"], kind, key) if key else None, kind, key, sha))
    return out


def _aplus_csv_rows(db: Session, job_id: int) -> list[list]:
    """A+ content.csv 행 — 포함 모듈(조회 순서)의 텍스트 슬롯(조회 order 순서) 하나당 한 줄(슬롯 0개 모듈은 대표 행 한 줄). 문자열 칸은 원본 csv 와 같은 수식 주입 방어."""
    from app.routers.aplus import result_view

    rows = []
    for mod in result_view(db, job_id)["modules"]:
        if mod["bucket"] != "include":
            continue
        baked = _aplus_baked_name(mod["displayOrder"])
        images = APLUS_CSV_FILE_SEP.join(n for n, *_ in _aplus_slot_entries(db, mod["moduleId"], mod["displayOrder"]) if n)
        for t in mod["texts"]:
            rows.append([mod["displayOrder"], mod["moduleId"], _csv_cell(mod["template"]), t["textSlotId"], _csv_cell(t["fieldPath"]),
                         _csv_cell(t["text"]), baked, images])
        if not mod["texts"]:  # 텍스트 슬롯 0개 포함 모듈 — 대표 행(슬롯 칸 3개는 빈 문자열)
            rows.append([mod["displayOrder"], mod["moduleId"], _csv_cell(mod["template"]), "", "", "", baked, images])
    return rows


# A+ 작업의 images 구성요소(images.zip · export.zip 안) — 폴더 구성 `baked/` · `images/` 는 PM 12-02(A6 · README 7.9 ③ P6)에서 정해졌다.
# 파일 단위 — **PM 확정 12-04**(baked 단위 · 사진 비율 질문 회신):
#   ① baked/ = 포함 모듈당 최종 렌더 PNG(970×300) 한 장 — 포함 모듈 수만큼, 이어 붙인 긴 한 장 없음
#   ② images/ = 이번 릴리스에서 실제로 사용한 이미지 칸 파일(렌더와 같은 파일 — 누끼 done 이면 누끼, 아니면 크롭)을 추가 크기 · 비율 변환 없이
#      그대로(칸 크기 맞춤 변환 · 자르기 · 투명 여백 없음)
# 두 폴더 안의 **파일 이름**(_aplus_baked_name · _aplus_slot_name) = 합의(FE 12-04).
# 불완전한 패키지는 만들지 않는다(README P6 「불완전한 패키지 제공을 기본 동작으로 정하지 않는다」 · N6 일부 실패 = 산출물 없음):
# 현재 최종 렌더가 성공했고 포함 모듈 수만큼 산출물이 있으며 모든 파일을 읽고 sha256 이 맞을 때만 묶는다. 아니면 None(→ 409 INVALID_STATE · 기존 코드).
APLUS_BAKED_DIR = "baked/"  # 폴더 이름 = PM A6 · 파일 단위 = PM 확정 12-04
APLUS_SLOT_DIR = "images/"  # 폴더 이름 = PM A6 · 파일 단위 = PM 확정 12-04


def _aplus_baked_name(display_order: int) -> str:
    """`baked/module_{NN}.png` — 합의(FE 12-04). NN = 그 모듈의 displayOrder 값 그대로(두 자리 0 채움). displayOrder 는 제외 모듈도
    번호를 유지하므로(README 7.9 ① 「모듈 제외」) 제외 모듈이 있으면 빈 번호가 생길 수 있다."""
    return f"{APLUS_BAKED_DIR}module_{display_order:02d}.png"


def _aplus_slot_name(display_order: int, field_path: str, kind: str, key: str) -> str:
    """`images/module_{NN}_{칸}_{kind}.{ext}` — 합의(FE 12-04). NN = displayOrder 그대로(_aplus_baked_name 과 같음) ·
    칸 = field_path 에서 연속된 영문 · 숫자 아닌 글자를 `-` 하나로(`items[0].image` → `items-0-image`) · kind = crop | cutout ·
    ext = 저장 파일 확장자."""
    import re

    ext = key.rsplit(".", 1)[-1] if "." in key.rsplit("/", 1)[-1] else "png"
    slot = re.sub(r"[^A-Za-z0-9]+", "-", field_path)
    return f"{APLUS_SLOT_DIR}module_{display_order:02d}_{slot}_{kind}.{ext}"


def _aplus_bundle_files(db: Session, job_id: int) -> list[tuple[str, bytes]] | None:
    """A+ images 구성요소 파일 목록(zip 안 이름, 바이트) — 파일 단위 PM 확정 12-04 · 파일 이름 합의(FE 12-04). 하나라도 준비되지 않으면 None(묶지 않음)."""
    from app.flows.final import can_save
    from app.manifest import sha256_bytes
    from app.routers.aplus import result_view
    from app.storage import ObjectMissing, get_store

    if not can_save(db, job_id):  # 현재 최종 렌더 시도가 성공하지 않았다(진행 중 · 실패 · 확정 전)
        return None
    mods = [m for m in result_view(db, job_id)["modules"] if m["bucket"] == "include"]
    delivs = db.execute(text("SELECT id, image_url FROM deliverable WHERE job_id = :j AND render_status = 'done' ORDER BY id"),
                        {"j": job_id}).mappings().all()
    if not mods or len(delivs) != len(mods):  # 채택이 포함 모듈 순서대로 1행씩 넣는다(app.flows.final._adopt_aplus_final)
        return None
    out: list[tuple[str, bytes]] = []
    try:
        for mod, d in zip(mods, delivs):
            out.append((_aplus_baked_name(mod["displayOrder"]), get_store().get(d["image_url"])))
        for mod in mods:
            for name, _kind, key, sha in _aplus_slot_entries(db, mod["moduleId"], mod["displayOrder"]):
                if not name:
                    return None
                data = get_store().get(key)
                if sha256_bytes(data) != sha:
                    return None
                out.append((name, data))
    except ObjectMissing:  # 파일 없음
        return None
    if len({n for n, _ in out}) != len(out):  # 이름이 겹치면 zip 항목을 덮어쓴다 — 불완전한 묶음으로 보고 만들지 않는다
        return None
    return out


def _download_info(job_id: int, artifact_type: str, key: str) -> dict:
    """계약 DownloadResponse(url·fileName·expiresAt)."""
    from datetime import datetime, timedelta, timezone

    expires = datetime.now(timezone.utc) + timedelta(seconds=s3.PRESIGN_TTL)
    file_name = f"pixlate_export_{job_id}.{_EXT.get(artifact_type, artifact_type)}"
    return {
        # 교차 출처 링크라 FE 의 <a download> 이름이 무시되므로, 저장 이름을 S3 응답 헤더로 지정한다
        "url": s3.presigned_get(key, download_name=file_name),
        "fileName": file_name,
        "expiresAt": expires.isoformat().replace("+00:00", "Z"),
    }


def _store_artifact(db: Session, job_id: int, artifact_type: str, name: str, data: bytes, content_type: str) -> int:
    key = s3.make_key(f"export/{job_id}", name)
    s3.upload_fileobj(io.BytesIO(data), key, content_type=content_type)
    return db.execute(
        text("INSERT INTO export_artifact (job_id, artifact_type, file_url, is_distributable, is_generated) "
             "VALUES (:j, :t, :k, true, true) RETURNING id"),
        {"j": job_id, "t": artifact_type, "k": key},
    ).scalar_one()


@router.post("/jobs/{job_id}/export", status_code=201, summary="API-FIN-04 산출물 묶음 생성(content.csv · images → S3)")
def export(job_id: int, body: ExportRequest, db: Session = Depends(get_db), seller_id: int = Depends(get_current_seller)):
    """선택한 구성요소(csv·images)를 만든다. 둘 이상이면 하나의 zip 으로도 묶어 그 zip 을 돌려준다(artifactType=zip).
    지원하지 않는 구성요소(html·psd 등)가 있으면 아무것도 만들지 않고 400 VALIDATION_ERROR.
    일부 이미지를 읽지 못하면 성공분만 묶고 실패를 알린다(D9-3)."""
    import zipfile

    from app.flows.common import VISIBLE, has_source
    from app.storage import ObjectMissing, get_store

    from app import execution

    _require_job_owned(db, job_id, seller_id)
    # 취소와의 경합(AC-03): 작업 행을 잠근 채 읽기 · S3 업로드 · export_artifact 기록 · 커밋까지 한다. 취소(사용자 · 24시간 자동)도
    # 같은 행을 먼저 잠그므로 — 취소가 먼저면 여기서 cancelled 를 보고 409, 내보내기가 먼저면 취소는 이 커밋 뒤에 산출물 행 · 파일까지 지운다.
    # 잠금은 이 요청 동안만이다. 사용자 취소(JOB-04)는 이 내보내기가 끝날 때까지 기다린다. 복구 점검에서 작업 행을 잠그는 단계
    # (시간 상한 · 24시간 자동 취소 · 권한 만료 · 집계 복구 · 취소 잔여 정리)는 잠긴 작업을 기다리지 않고 그 주기에서 건너뛴다
    # (execution.try_lock_job · recovery._skip_locked — 다음 주기에 다시 본다). 인계 · 대기 재전달은 작업 행을 잠그지 않는다.
    locked = execution.lock_job(db, job_id)
    _not_found_if_removed(db, locked)  # 카드 삭제(LIB-02)가 먼저면 404 — 삭제 뒤 내보내기 파일을 만들지 않는다
    if locked["status"] == "cancelled":
        # 취소된 작업에 내보내기 파일을 새로 만들지 않는다(README 7.8 ④). 409 INVALID_STATE(사유 없음)
        db.rollback()
        raise HTTPException(status_code=409, detail={"code": "INVALID_STATE", "message": "취소된 작업"})
    wanted = []
    for c in (body.components if body.components is not None else ["content.csv"]):
        c = _ALIASES.get(c, c)
        if c not in wanted:
            wanted.append(c)
    unsupported = [c for c in wanted if c not in _EXPORTABLE]
    if unsupported or not wanted:
        raise HTTPException(status_code=400, detail={
            "code": "VALIDATION_ERROR", "message": "unsupported export components" if unsupported else "no export component",
            "unsupported": unsupported, "supported": list(_EXPORTABLE)})

    parts: dict[str, tuple[str, bytes]] = {}  # 구성요소 → (zip 안 이름, 바이트)
    created: dict[str, int] = {}
    out: dict = {}
    from app.flows.final import is_aplus_job

    aplus = is_aplus_job(db, job_id)
    aplus_files: list[tuple[str, bytes]] = []
    if aplus and "images" in wanted:
        # 파일을 모두 읽을 수 있을 때만 묶는다(불완전한 패키지 없음 — README 7.9 ③ P6). 업로드 · 기록 전에 판정 — 거절이면 아무것도 만들지 않는다
        aplus_files = _aplus_bundle_files(db, job_id)
        if aplus_files is None:
            db.rollback()
            raise HTTPException(status_code=409, detail={"code": "INVALID_STATE",
                                                         "message": "A+ 최종 렌더 산출물 · 이미지 칸 파일이 모두 준비되지 않았다"})
    if "csv" in wanted and aplus:  # A+ 작업 — 포함 모듈 텍스트 슬롯 단위(PM 확정 12-04 · 열 · 경로 · 구분자 합의 FE 12-04)
        aplus_rows = _aplus_csv_rows(db, job_id)
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(APLUS_CSV_COLUMNS)
        w.writerows(aplus_rows)
        data = buf.getvalue().encode("utf-8-sig")  # 원본 csv 와 같은 인코딩 · 파일명(content.csv)
        created["csv"] = _store_artifact(db, job_id, "csv", "content.csv", data, "text/csv")
        parts["csv"] = ("content.csv", data)
        out["rows"] = len(aplus_rows)
    elif "csv" in wanted:
        blocks = db.execute(
            text(
                "SELECT tb.section_id, tb.block_order, tb.role, tb.source_ko, tb.trans_1, tb.layout_adjust "
                "FROM text_block tb JOIN section s ON s.id = tb.section_id JOIN job j ON j.id = s.job_id "
                "WHERE s.job_id = :j AND s.bucket = 'include' AND " + VISIBLE + " ORDER BY tb.section_id, tb.block_order, tb.id"
            ),
            {"j": job_id},
        ).mappings().all()
        blocks = [b for b in blocks if has_source(b["source_ko"])]  # 빈 원문 블록은 행으로 내보내지 않는다(blockList 와 같은 기준)
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["sectionId", "blockOrder", "role", "sourceKo", "trans1", "layout_x", "layout_y", "layout_w", "layout_h", "font_scale"])
        for b in blocks:
            # 배치 5열 = 셀러 조정값, 조정하지 않은 항목은 빈칸. 값은 소수 그대로, 수식 주입 방어는 모든 열에 같게
            adj = layout_adjust.csv_values(layout_adjust.parse(b["layout_adjust"]))
            w.writerow([b["section_id"], b["block_order"], b["role"], _csv_cell(b["source_ko"]), _csv_cell(b["trans_1"]),
                        *[_csv_cell(None if v is None else str(v)) for v in adj]])
        data = buf.getvalue().encode("utf-8-sig")  # 엑셀 한글 대비
        created["csv"] = _store_artifact(db, job_id, "csv", "content.csv", data, "text/csv")
        parts["csv"] = ("content.csv", data)
        out["rows"] = len(blocks)
    if "images" in wanted and aplus:  # A+ — baked/ · images/ 두 폴더(파일 단위 PM 확정 12-04 · 파일 이름 합의 FE 12-04 — _aplus_bundle_files)
        zbuf = io.BytesIO()
        with zipfile.ZipFile(zbuf, "w", zipfile.ZIP_DEFLATED) as z:
            for name, data in aplus_files:
                z.writestr(name, data)
        created["images"] = _store_artifact(db, job_id, "images", "images.zip", zbuf.getvalue(), "application/zip")
    elif "images" in wanted:
        rows = db.execute(text("SELECT id, image_url FROM deliverable WHERE job_id = :j AND render_status = 'done' ORDER BY id"),
                          {"j": job_id}).mappings().all()
        files, failed = [], []
        for r in rows:
            try:
                files.append((f"deliverable_{r['id']}.png", get_store().get(r["image_url"])))
            except ObjectMissing:
                failed.append(r["id"])
        zbuf = io.BytesIO()
        with zipfile.ZipFile(zbuf, "w", zipfile.ZIP_DEFLATED) as z:
            for name, data in files:
                z.writestr(name, data)
        created["images"] = _store_artifact(db, job_id, "images", "images.zip", zbuf.getvalue(), "application/zip")
        if failed:  # 성공분만 묶는다. 실패 수를 내려줄 계약 필드는 아직 없다(FIN-02 failedCount 저장 위치 미정)
            log.warning("export images: job=%s 읽지 못한 산출물 %s", job_id, failed)
    if len(wanted) > 1:
        zbuf = io.BytesIO()
        with zipfile.ZipFile(zbuf, "w", zipfile.ZIP_DEFLATED) as z:
            if "csv" in parts:
                z.writestr(*parts["csv"])
            if "images" in wanted and aplus:
                for name, data in aplus_files:  # 이미 폴더가 붙은 이름(baked/ · images/)
                    z.writestr(name, data)
            elif "images" in wanted:
                for name, data in files:
                    z.writestr(f"images/{name}", data)
        art_id, art_type = _store_artifact(db, job_id, "zip", "export.zip", zbuf.getvalue(), "application/zip"), "zip"
    else:
        art_type = wanted[0]
        art_id = created[art_type]
    db.commit()
    out.update({"artifactId": art_id, "artifactType": art_type, "components": wanted})
    return out


def _downloadable_artifact(db: Session, job_id: int, artifact_id: int):
    """다운로드할 수 있는 내보내기 산출물 — 그 작업 소속 · 배포 가능 · 생성됨 · 파일 키 있음. 아니면 None(→ 404)."""
    r = db.execute(
        text(
            "SELECT file_url, artifact_type FROM export_artifact "
            "WHERE id = :a AND job_id = :j AND is_distributable = true AND is_generated = true"
        ),
        {"a": artifact_id, "j": job_id},
    ).mappings().first()
    return r if r and r["file_url"] else None


@router.get("/jobs/{job_id}/exports/{artifact_id}/download", summary="API-FIN-05 산출물 다운로드(presigned) (DB+S3)")
def download(job_id: int, artifact_id: int, db: Session = Depends(get_db), seller_id: int = Depends(get_current_seller)):
    _require_job_owned(db, job_id, seller_id)
    r = _downloadable_artifact(db, job_id, artifact_id)
    if r is None:
        raise HTTPException(status_code=404, detail="artifact not found")
    return _download_info(job_id, r["artifact_type"], r["file_url"])


@router.post("/jobs/{job_id}/exports/{artifact_id}/download",
             summary="API-FIN-05 첫 다운로드 — 다운로드 링크 + 완료 기록(F-FIN-03) (DB+S3)")
def download_and_complete(job_id: int, artifact_id: int, db: Session = Depends(get_db),
                          seller_id: int = Depends(get_current_seller)):
    """N6 다운로드. 저장 대기(review · N6 · 최종 렌더 성공)면 완료로 기록하고(첫 다운로드 = 완료, F-FIN-03), 이미 완료(done · N6)면
    링크만 준다. 응답은 GET 과 같은 DownloadResponse 이고, 링크는 완료 기록이 커밋된 뒤에만 나간다(README 7.8 ⑧).

    처리 순서(저장 대기 · 완료 공통 — 산출물 검증을 건너뛰는 분기 없음): 소유 확인(404) → 작업 행 잠금(취소 · 자동 취소 · 저장과 같은 잠금)
    → 상태 판정(취소 409 · 완료할 수 없는 상태 409) → 산출물 검증(404) → 링크 서명 → (저장 대기면) 완료 기록 → 커밋 → 응답.
    완료 기록은 잠금 아래에서 본 실제 상태가 저장 대기일 때만 쓴다 — 반복 · 동시 · 응답 유실 뒤 재요청은 완료 전이를 다시 하지 않고
    saved_at 도 다시 쓰지 않는다(D3). 재렌더 전에 만든 묶음도 허용한다(D4). 오류 때 GET 으로 대신하지 않는 것은 FE 몫이다.
    커밋이 실패하면 결과가 불명확할 수 있어 로그로 남기고 기존 공통 오류 처리로 넘긴다(이 경로 전용 503 · retryable 구분은 합의 전)."""
    from app import execution
    from app.flows.common import set_job_state
    from app.flows.final import can_save

    _require_job_owned(db, job_id, seller_id)
    job = execution.lock_job(db, job_id)
    _not_found_if_removed(db, job)  # 카드 삭제(LIB-02) 뒤에는 링크를 만들지 않는다
    state = (job["status"], job["current_step"])
    if state[0] == "cancelled":
        db.rollback()  # 취소된 작업 조작 — 409 INVALID_STATE 사유 없음(README 7.8 ④)
        raise HTTPException(status_code=409, detail={"code": "INVALID_STATE", "message": "취소된 작업"})
    completing = state == ("review", "N6")
    if not (completing or state == ("done", "N6")):
        db.rollback()  # 처리 중 · 렌더 오류 · N5 이전 — 사유 값은 합의 전이라 두지 않음
        raise HTTPException(status_code=409, detail={"code": "INVALID_STATE",
                                                     "message": f"N6 저장 대기 · 완료에서만 내려받는다({state[1]}/{state[0]})"})
    if completing and not can_save(db, job_id):
        db.rollback()
        raise HTTPException(status_code=409, detail={"code": "INVALID_STATE", "message": "최종 렌더가 성공하지 않았다"})
    r = _downloadable_artifact(db, job_id, artifact_id)
    if r is None:
        db.rollback()
        raise HTTPException(status_code=404, detail="artifact not found")
    info = _download_info(job_id, r["artifact_type"], r["file_url"])
    if completing:  # FIN-06 과 같은 열(status · user_facing_status · is_saved · saved_at) — 새 열 없음
        set_job_state(db, job_id, status="done", step="N6", ufs="done")
        db.execute(text("UPDATE job SET is_saved = true, saved_at = now() WHERE id = :j AND status = 'done'"), {"j": job_id})
    try:
        db.commit()
    except Exception:
        # 커밋 중 오류 — 완료 기록이 실제로 커밋됐는지 서버가 확인하지 못했을 수 있다. 링크는 내보내지 않는다.
        # 재요청은 잠금 뒤 그때의 실제 상태로 처음부터 다시 판정한다(완료 유지 · 완료 재시도 · 상태별 거절)
        log.exception("첫 다운로드 커밋 실패(결과 불명확일 수 있음) job=%s artifact=%s completing=%s", job_id, artifact_id, completing)
        raise
    if completing:
        log.info("첫 다운로드 완료 job=%s artifact=%s", job_id, artifact_id)
    return info


@router.get("/jobs/{job_id}/export/download", summary="API-FIN-05 산출물 개별 다운로드(타입별 presigned) (DB+S3)")
def download_by_type(
    job_id: int,
    artifactType: ArtifactType = Query(default="zip"),
    db: Session = Depends(get_db),
    seller_id: int = Depends(get_current_seller),
):
    """N6 행별 개별 다운로드. 가장 최근에 만든 그 타입의 구성요소. 아직 만들지 않았거나 이번 릴리즈에 없는 타입(html)은 404."""
    _require_job_owned(db, job_id, seller_id)
    r = db.execute(
        text(
            "SELECT file_url, artifact_type FROM export_artifact "
            "WHERE job_id = :j AND artifact_type = :t "
            "AND is_distributable = true AND is_generated = true "
            "ORDER BY id DESC LIMIT 1"
        ),
        {"j": job_id, "t": artifactType},
    ).mappings().first()
    if not r or not r["file_url"]:
        raise HTTPException(status_code=404, detail="artifact not found")
    return _download_info(job_id, r["artifact_type"], r["file_url"])


@router.post("/jobs/{job_id}/save", summary="API-FIN-06 저장(보관함) (DB)")
def save(job_id: int, db: Session = Depends(get_db), seller_id: int = Depends(get_current_seller)):
    """최종 렌더 성공 후에만 저장·완료한다(D9-3). 실패·진행 중이면 409.
    전체 취소(archived)와 경쟁하지 않도록 job 행을 잠근 뒤 같은 트랜잭션에서 상태·저장 가능 여부를 판정한다(D9-4)."""
    from app import execution
    from app.flows.final import can_save

    _require_job_owned(db, job_id, seller_id)
    job = execution.lock_job(db, job_id)
    _not_found_if_removed(db, job)  # 카드 삭제(LIB-02) 뒤 다시 저장하면 카드가 되살아난다 — 404
    if job["status"] not in ("review", "done") or job["current_step"] != "N6":
        db.rollback()
        raise HTTPException(status_code=409, detail={"code": "INVALID_STATE",
                                                     "message": f"N6 에서만 저장한다({job['current_step']}/{job['status']})"})
    if not can_save(db, job_id):
        db.rollback()
        raise HTTPException(status_code=409, detail={"code": "INVALID_STATE", "message": "최종 렌더가 성공하지 않았다"})
    r = db.execute(
        text(
            "UPDATE job SET is_saved = true, saved_at = now(), status = 'done', "
            "user_facing_status = 'done', updated_at = now() "
            "WHERE id = :j AND seller_id = :s AND status <> 'cancelled' AND current_step = 'N6' "
            "AND content_removed_reason IS NULL RETURNING id, is_saved, saved_at"
        ),
        {"j": job_id, "s": seller_id},
    ).mappings().first()
    if not r:
        raise HTTPException(status_code=404, detail="job not found")
    db.commit()
    return {
        "jobId": r["id"], "status": "done", "isSaved": r["is_saved"],
        "savedAt": r["saved_at"].isoformat() if r["saved_at"] else None,
    }
