"""A+ 이미지 칸(일반 크롭 · 누끼) — 채택 전 준비 · 채택 저장 · 파일 정리 · 0025 마이그레이션(README 7.9 ② 「이미지 슬롯」 · A 결정 12-03).

- 준비: 지운 섹션 우선 · 없으면 원본 + 대체 표시(AI-39) · 누끼 결과 붙임 · 작업 접두사 내용 주소 키.
- 오류 구분: 크롭 입력 오류(크기 불일치 · 자리 밖 · 섹션 없음 · 누끼 결과 어긋남) = APLUS_CUTOUT_INPUT_INVALID(retryable False) /
  저장소 · 실행 오류는 그대로 올라간다(기존 재시도 분류) — input_invalid 로 묶지 않는다.
- 채택: 구성과 대조(빠짐 · 남음 · 값 다름 · 다른 작업 접두사 · 크기) → 영구 거절 / 정상이면 결과 판과 같은 트랜잭션에서 행.
- 정리: 취소(키 수집이 행 삭제보다 먼저) · 채택 실패로 남은 파일 · 늦은 업로드(정리 재시도) · 카드 삭제 · 공유 파일 보호.
"""
from __future__ import annotations

import collections
import hashlib
import io

import pytest
from PIL import Image

from app import execution, recovery
from app.ai_adapters import AdapterFailed
from app.execution import Envelope
from app.flows import aplus_images, cancel, common, library_delete
from app.storage import MemoryStore
from pipeline.types import AplusCutout, AplusCutoutResult, AplusPlan, BBox, Section
from tests.exec_db import requires_db
from tests.test_aplus_stage import _plan, _report
from tests.test_aplus_stage_exec import _state, aplus_on_analyze  # noqa: F401 — 픽스처 재사용
from tests.test_exec_recovery import _q, _start, dburl, env  # noqa: F401 — 픽스처 재사용

FLAG = "[확인] 글자를 지운 섹션 이미지가 없어 원본에서 자름 — 글자가 함께 남았을 수 있음"


def _plan_img(sec="sec_5"):
    d = _plan().model_dump(mode="json")
    d["slots"][0]["module"]["image"] = {"section_key": sec, "bbox": {"x": 2, "y": 3, "w": 40, "h": 30}, "fit": "cover", "cutout": True}
    d["slots"][0]["module"]["mark"] = {"section_key": sec, "bbox": {"x": 50, "y": 10, "w": 20, "h": 20}, "fit": "contain", "cutout": False}
    return AplusPlan.model_validate(d)


def _img(path, size=(120, 100), color=(200, 10, 10), mode="RGB"):
    Image.new(mode, size, color).save(path)
    return str(path)


def _section(tmp_path, sec="sec_5", size=(120, 100)):
    return Section(section_key=sec, source_image_id=1, section_order=1, top_offset=0, width=size[0], height=size[1],
                   image_path=_img(tmp_path / f"{sec}-orig.png", size, (10, 200, 10)))


def _cutout(tmp_path, sec="sec_5", status="ok"):
    if status == "ok":
        p = _img(tmp_path / "cut.png", (44, 34), (0, 0, 0, 0), "RGBA")
        c = AplusCutout(slot=1, field="image", section_key=sec, status="ok", source="erased", crop_bbox=BBox(x=0, y=1, w=44, h=34),
                        subject_bbox=BBox(x=5, y=5, w=20, h=20), image_path=p, width=44, height=34, flags=["[확인] 대상이 자른 자리의 위 변에 닿음 — 잘렸을 수 있음"])
    else:
        c = AplusCutout(slot=1, field="image", section_key=sec, status="failed", source="erased", crop_bbox=BBox(x=0, y=1, w=44, h=34),
                        error="CutoutModelNotAvailable: no runtime")
    return AplusCutoutResult(items=[c])


# ── 준비(DB 없음) ─────────────────────────────────────────────────────────────────────────
def test_prepare_erased_first_and_cutout_attached(tmp_path):
    store = MemoryStore()
    sec = _section(tmp_path)
    erased = {"sec_5": _img(tmp_path / "erased.png")}
    out = aplus_images.prepare_images(9, _plan_img(), [sec], erased, _cutout(tmp_path), store)
    assert [(i["position"], i["field_path"]) for i in out] == [(1, "image"), (1, "mark")]
    img, mark = out
    assert img["crop"]["source"] == "erased" and (img["crop"]["width"], img["crop"]["height"]) == (40, 30)
    assert img["crop"]["key"] == f"aplus/job-9/crop/{img['crop']['sha256']}.png"
    assert hashlib.sha256(store.get(img["crop"]["key"])).hexdigest() == img["crop"]["sha256"]
    assert Image.open(io.BytesIO(store.get(img["crop"]["key"]))).getpixel((0, 0)) == (200, 10, 10)  # 지운 섹션에서 잘랐다
    assert img["cutout"]["status"] == "done" and img["cutout"]["key"].startswith("aplus/job-9/cutout/")
    assert img["flags"] == ["[확인] 대상이 자른 자리의 위 변에 닿음 — 잘렸을 수 있음"]
    assert mark["cutout"] == {"status": "none"} and mark["fit"] == "contain"
    assert all(k.startswith("aplus/job-9/") for k in store.keys())
    # 같은 내용 재실행 = 같은 키(멱등)
    again = aplus_images.prepare_images(9, _plan_img(), [sec], erased, _cutout(tmp_path), store)
    assert again[0]["crop"]["key"] == img["crop"]["key"] and len(store.keys()) == 3


def test_prepare_original_fallback_keeps_flag_and_cutout_failure_uses_crop(tmp_path):
    out = aplus_images.prepare_images(9, _plan_img(), [_section(tmp_path)], {}, _cutout(tmp_path, status="failed"), MemoryStore())
    img = out[0]
    assert img["crop"]["source"] == "original" and FLAG in img["flags"]  # AI-39 대체 사실 보존
    assert img["cutout"] == {"status": "failed", "error": "CutoutModelNotAvailable: no runtime"}  # 칸별 대체 — 크롭 사용(AI-32)


@pytest.mark.parametrize("case", ["size", "unreadable"])
def test_cutout_file_size_rechecked_mismatch_is_failed_uses_crop(tmp_path, case):
    # 공개 images[] width · height = url 파일의 실제 픽셀(③ A11 — 12-04 BE 제안 · FE 동의 12-05): 저장 때 누끼 파일 크기를 다시 대조한다
    cut = _cutout(tmp_path)
    if case == "size":
        _img(tmp_path / "cut.png", (45, 34), (0, 0, 0, 0), "RGBA")  # 보고 크기 44×34 와 다른 실제 파일
    else:
        (tmp_path / "cut.png").write_bytes(b"not an image")
    store = MemoryStore()
    out = aplus_images.prepare_images(9, _plan_img(), [_section(tmp_path)], {}, cut, store)
    img = out[0]
    assert img["cutout"]["status"] == "failed" and img["cutout"]["error"].startswith("cutout_size_mismatch: reported 44x34")
    assert set(img["cutout"]) == {"status", "error"}  # 누끼 파일을 올리지 않고 크롭을 쓴다(칸별 대체)
    assert not any("/cutout/" in k for k in store.keys())
    rows = aplus_images.parse_images(9, aplus_images.image_fields(_plan_img()), out)  # 채택 대조도 그대로 통과(failed + error)
    assert rows[0].cutout_status == "failed" and rows[0].cutout_width is None


@pytest.mark.parametrize("case", ["outside", "size", "no_section", "no_cutout", "extra_cutout"])
def test_crop_input_errors_are_input_invalid(tmp_path, case):
    plan, sec, erased, cut = _plan_img(), _section(tmp_path), {}, _cutout(tmp_path)
    if case == "outside":
        d = plan.model_dump(mode="json")
        d["slots"][0]["module"]["image"]["bbox"] = {"x": 100, "y": 90, "w": 40, "h": 30}
        plan = AplusPlan.model_validate(d)
    elif case == "size":
        erased = {"sec_5": _img(tmp_path / "small.png", (60, 50))}
    elif case == "no_section":
        sec = _section(tmp_path, sec="sec_6")
    elif case == "no_cutout":
        cut = None
    else:
        d = plan.model_dump(mode="json")
        d["slots"][0]["module"]["image"]["cutout"] = False
        plan = AplusPlan.model_validate(d)
    with pytest.raises(AdapterFailed) as ei:
        aplus_images.prepare_images(9, plan, [sec], erased, cut, MemoryStore())
    assert (ei.value.code, ei.value.retryable) == ("APLUS_CUTOUT_INPUT_INVALID", False)


def test_storage_and_execution_errors_are_not_input_invalid(tmp_path):
    class Broken(MemoryStore):
        def put_if_absent(self, key, data, content_type=None):
            raise ConnectionError("s3 down")

    with pytest.raises(ConnectionError):  # 기존 실행 오류 분류(<STAGE>_UNEXPECTED · retryable)로 간다
        aplus_images.prepare_images(9, _plan_img(), [_section(tmp_path)], {}, _cutout(tmp_path), Broken())
    sec = _section(tmp_path)
    sec = sec.model_copy(update={"image_path": str(tmp_path / "missing.png")})
    with pytest.raises(OSError):  # 섹션 파일 읽기 실패도 입력 오류가 아니다
        aplus_images.prepare_images(9, _plan_img(), [sec], {}, _cutout(tmp_path), MemoryStore())


# ── 채택 대조(DB 없음) ─────────────────────────────────────────────────────────────────────
def _prepared(tmp_path, job):
    store = MemoryStore()
    return aplus_images.prepare_images(job, _plan_img(), [_section(tmp_path)], {}, _cutout(tmp_path), store), store


@pytest.mark.parametrize("mutate", ["missing", "extra", "bbox", "fit", "other_job_key", "outside_prefix", "crop_size", "cutout_none",
                                    "bad_sha"])
def test_parse_rejects_mismatch(tmp_path, mutate):
    items, _ = _prepared(tmp_path, 9)
    fields = aplus_images.image_fields(_plan_img())
    if mutate == "missing":
        items = items[:1]
    elif mutate == "extra":
        items = items + [{**items[0], "field_path": "items[0].image"}]
    elif mutate == "bbox":
        items[0]["bbox"] = {**items[0]["bbox"], "x": 3}
    elif mutate == "fit":
        items[1]["fit"] = "cover"
    elif mutate == "other_job_key":
        items[0]["crop"]["key"] = items[0]["crop"]["key"].replace("job-9/", "job-8/")
    elif mutate == "outside_prefix":
        items[0]["crop"]["key"] = f"source/9/{items[0]['crop']['sha256']}.png"
    elif mutate == "crop_size":
        items[0]["crop"]["width"] = 41
    elif mutate == "cutout_none":
        items[0]["cutout"] = {"status": "none"}
    else:
        items[0]["crop"]["sha256"] = "Z" * 64
    with pytest.raises(ValueError):
        aplus_images.parse_images(9, fields, items)
    assert len(aplus_images.parse_images(9, fields, _prepared(tmp_path, 9)[0])) == 2  # 손대지 않은 준비 결과는 통과


# ── 채택 · 정리(DB) ────────────────────────────────────────────────────────────────────────
def _adopt(env, tmp_path, *, with_images=True, plan=None):
    ids, att = _start(env)
    job = ids["job"]
    plan = plan or _plan_img()
    images = aplus_images.prepare_images(job, plan, [_section(tmp_path)], {}, _cutout(tmp_path), env["store"]) if with_images else None
    payload = {"plan": _report("plan", "completed", plan), "compress": None}
    if images is not None:
        payload["images"] = images
    env["q"].messages.clear()
    lease = execution.acquire(att, "aplus-img-test")
    hd = execution.register_handoff(lease, Envelope(outcome="done", target_count=1, input_fingerprint=lease.fingerprint, payload=payload))
    return ids, execution.adopt(hd["id"], lease), hd["id"], images


def _slots(job):
    return _q("SELECT s.field, s.item_index, s.field_path, s.source_section_id, s.ai_fit, s.cutout_requested, s.crop_source, s.cutout_status, "
              "s.crop_key, s.cutout_key, s.flags FROM aplus_image_slot s JOIN aplus_module m ON m.id = s.module_id "
              "JOIN aplus_result r ON r.id = m.result_id WHERE r.job_id = :j ORDER BY s.id", j=job)


@requires_db
def test_adopt_saves_image_slots_with_result(env, aplus_on_analyze, tmp_path):
    ids, out, hid, images = _adopt(env, tmp_path)
    assert out.status == "done" and out.verify_result["image_slots"] == 2
    rows = _slots(ids["job"])
    assert [(r["field_path"], r["source_section_id"], r["ai_fit"], r["cutout_status"], r["crop_source"]) for r in rows] == [
        ("image", 5, "cover", "done", "original"), ("mark", 5, "contain", "none", "original")]
    assert rows[0]["crop_key"] == images[0]["crop"]["key"] and FLAG in rows[0]["flags"]


@requires_db
@pytest.mark.parametrize("case", ["no_images", "images_without_fields"])
def test_adopt_images_required_iff_plan_has_fields(env, aplus_on_analyze, tmp_path, case):
    if case == "no_images":
        ids, out, hid, _ = _adopt(env, tmp_path, with_images=False)
    else:
        ids, att = _start(env)
        items, _ = _prepared(tmp_path, ids["job"])
        payload = {"plan": _report("plan", "completed", _plan()), "compress": None, "images": items}
        lease = execution.acquire(att, "t")
        hid = execution.register_handoff(lease, Envelope(outcome="done", target_count=1, input_fingerprint=lease.fingerprint,
                                                         payload=payload))["id"]
        out = execution.adopt(hid, lease)
    assert (out.status, out.error_code) == ("failed", "ADOPTION_REJECTED") and _state(hid)["state"] == "rejected"
    assert _q("SELECT count(*) AS n FROM aplus_result WHERE job_id = :j", j=ids["job"])[0]["n"] == 0  # 결과 판도 함께 없음


def _seller(job):
    return _q("SELECT seller_id FROM job WHERE id = :j", j=job)[0]["seller_id"]


@requires_db
def test_cancel_collects_before_delete_and_purges_orphans(env, aplus_on_analyze, tmp_path):
    from app import db as app_db

    ids, out, _, images = _adopt(env, tmp_path)
    job, store = ids["job"], env["store"]
    orphan = f"aplus/job-{job}/crop/{'f' * 64}.png"  # 채택이 거절 · 실패해 남은 파일(행 없음)
    store.put(orphan, b"x")
    db = app_db.SessionLocal()
    try:
        keys = cancel.collect_file_keys(db, job)
    finally:
        db.close()
    assert images[0]["crop"]["key"] in keys and images[0]["cutout"]["key"] in keys  # 결과 판 CASCADE 전에 모은다
    db = app_db.SessionLocal()
    try:
        assert cancel.cancel_job(db, job, _seller(job)) is not None
    finally:
        db.close()
    assert store.keys(f"aplus/job-{job}/") == [] and _slots(job) == []
    # 취소 뒤 늦은 업로드(준비가 취소와 엇갈림) → 정리 재시도(접두사)가 회수한다
    store.put(f"aplus/job-{job}/cutout/{'a' * 64}.png", b"late")
    recovery._purge_archived(collections.Counter())
    assert store.keys(f"aplus/job-{job}/") == []


@requires_db
def test_auto_cancel_uses_same_cleanup(env, aplus_on_analyze, tmp_path):
    from app import db as app_db

    ids, _, _, _ = _adopt(env, tmp_path)
    job = ids["job"]
    _q("UPDATE job SET status = 'review', current_step = 'N5' WHERE id = :j", j=job)
    db = app_db.SessionLocal()
    try:
        jobrow = execution.lock_job(db, job)
        keys = cancel.cancel_locked(db, jobrow, reason=common.CANCEL_INACTIVE, actor_type=common.ACTOR_SYSTEM, actor_id=None)  # 24h 자동 취소(recovery._auto_cancel)와 같은 호출
        db.commit()
    finally:
        db.close()
    cancel.purge_storage(job, keys)
    assert env["store"].keys(f"aplus/job-{job}/") == []


def _make_card(job):
    _q("UPDATE job SET status = 'done', user_facing_status = 'done', current_step = 'N6', is_saved = true, saved_at = now() WHERE id = :j", j=job)


@requires_db
def test_library_delete_purges_and_protects_shared(env, aplus_on_analyze, tmp_path):
    from app import db as app_db

    ids, _, _, images = _adopt(env, tmp_path)
    job, store = ids["job"], env["store"]
    shared = images[1]["crop"]["key"]  # 다른 작업 행이 참조하는 파일(시험에서 직접 만든 공유 참조)
    other, _ = _start(env)
    rid = _q("INSERT INTO aplus_result (job_id) VALUES (:j) RETURNING id", j=other["job"])[0]["id"]
    mid = _q("INSERT INTO aplus_module (result_id, position, state, template, layout, mirror) VALUES (:r, 1, 't', '1A', 'default', false) "
             "RETURNING id", r=rid)[0]["id"]
    _q("INSERT INTO aplus_image_slot (module_id, field, field_path, source_section_id, crop_bbox, ai_fit, cutout_requested, crop_source, "
       "crop_key, crop_sha256, crop_width, crop_height, cutout_status) VALUES (:m, 'mark', 'mark', 1, CAST(:b AS jsonb), "
       "'contain', false, 'original', :k, :s, 20, 20, 'none')", m=mid, k=shared, s=images[1]["crop"]["sha256"],
       b='{"x": 0, "y": 0, "w": 20, "h": 20}')
    _make_card(job)
    db = app_db.SessionLocal()
    try:
        library_delete.delete_card(db, job, _seller(job))
    finally:
        db.close()
    assert store.keys(f"aplus/job-{job}/") == [shared]  # 공유 파일만 남는다
    assert _q("SELECT content_purged_at FROM job WHERE id = :j", j=job)[0]["content_purged_at"] is None  # 보호로 남김 = 미완료


# ── 0025 마이그레이션 ───────────────────────────────────────────────────────────────────────
@requires_db
def test_migration_0025_constraints_and_guarded_downgrade():
    from alembic import command
    from sqlalchemy import create_engine, text

    from tests.exec_db import alembic_config, fresh_database, seed_job

    with fresh_database() as url:
        eng = create_engine(url)
        try:
            with eng.begin() as c:
                ids = seed_job(c)
                run = c.execute(text("INSERT INTO job_async_task (job_id, task_type, unit_type, unit_id, status, run_kind, run_scope, max_retry) "
                                     "VALUES (:j, 'translate', 'job', :j, 'running', 'downstream', '{}'::jsonb, 0) RETURNING id"),
                                {"j": ids["job"]}).scalar_one()
            ins = ("INSERT INTO job_async_task (job_id, task_type, unit_type, unit_id, status, parent_task_id, stage, attempt_no, is_current, "
                   "retry_count, max_retry, input_manifest, input_fingerprint, target_count) VALUES "
                   "(:j, 'aplus', :ut, 1, 'pending', :r, 'aplus_render', 1, true, 0, 0, '{}'::jsonb, :fp, 1)")
            with pytest.raises(Exception):  # 측정 단계는 aplus_module 단위만
                with eng.begin() as c:
                    c.execute(text(ins), {"j": ids["job"], "ut": "job", "r": run, "fp": "0" * 64})
            with eng.begin() as c:
                c.execute(text(ins), {"j": ids["job"], "ut": "aplus_module", "r": run, "fp": "0" * 64})
            with pytest.raises(Exception):  # 측정 시도가 있으면 내려가지 않는다
                command.downgrade(alembic_config(), "0024")  # 0025 바로 앞 판
            with eng.begin() as c:
                c.execute(text("DELETE FROM job_async_task WHERE stage = 'aplus_render'"))
                rid = c.execute(text("INSERT INTO aplus_result (job_id) VALUES (:j) RETURNING id"), {"j": ids["job"]}).scalar_one()
                mid = c.execute(text("INSERT INTO aplus_module (result_id, position, state, template, layout, mirror) "
                                     "VALUES (:r, 1, 't', '1A', 'default', false) RETURNING id"), {"r": rid}).scalar_one()
                bad = ("INSERT INTO aplus_image_slot (module_id, field, field_path, source_section_id, crop_bbox, ai_fit, cutout_requested, "
                       "crop_source, crop_key, crop_sha256, crop_width, crop_height, cutout_status) VALUES "
                       "(:m, 'image', 'image', 1, '{}'::jsonb, 'cover', true, 'erased', 'k', :s, 1, 1, 'none')")
            with pytest.raises(Exception):  # 누끼 요청 칸은 none 일 수 없다
                with eng.begin() as c:
                    c.execute(text(bad), {"m": mid, "s": "0" * 64})
            with eng.begin() as c:
                c.execute(text(bad.replace("true, 'erased'", "false, 'erased'")), {"m": mid, "s": "0" * 64})
            with pytest.raises(Exception):  # 이미지 칸이 있으면 내려가지 않는다(지우지 않는다)
                command.downgrade(alembic_config(), "0024")
            with eng.begin() as c:
                c.execute(text("DELETE FROM aplus_image_slot"))
            command.downgrade(alembic_config(), "0024")
            with eng.begin() as c:
                assert c.execute(text("SELECT to_regclass('aplus_image_slot') IS NULL AND to_regclass('aplus_module_measure') IS NULL")).scalar()
                assert "aplus_render" not in c.execute(text("SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = 'ck_jat_stage'")).scalar()
            command.upgrade(alembic_config(), "head")
        finally:
            eng.dispose()
