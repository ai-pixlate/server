"""공개 AplusModule.images[] · render(README 7.9 ③ A11 — 12-04 BE 최종 제안 · FE 동의 12-05).

images[] — 모듈의 이미지 칸 전부(제외 모듈 포함) · 칸마다 {imageSlotId, fieldPath, url, width, height, aiFit, cutout}.
  url · width · height = 실제로 쓰는 파일 하나(누끼 done → 누끼, none · failed → 크롭)의 서명 URL · 저장한 실제 픽셀. 실패 원인 비공개.
render — {inputFingerprint, attempt{status, inputFingerprint}, result{inputFingerprint, overflow}, isCurrent}.
  isCurrent = inputFingerprint ≠ null ∧ result ≠ null ∧ 지문 같음. 새 시도 진행 · 실패 · 채택 불가만으로 기존 채택 결과를 버리지 않는다.
  overflow = textSlotId → 판정 ink_overflow(isCurrent 일 때만 · 아니면 null). 판정할 수 없는 칸은 false 로 채우지 않는다(키 없음).
2초 재조회는 FE 동작이라 여기서 보지 않는다. 측정은 tests/test_aplus_render_measure.py 의 인계 대역(FE 응답 모양)을 그대로 쓴다.

PM1 images 필드 · 쓰는 파일 · 제외 모듈 포함 · 실패 원인 비공개     PM2 판 고정 없음 → 지문 null · 시도 · 결과 없음 · isCurrent false
PM3 저장 → 시도 pending(지문 = 모듈 지문) · 채택 → 결과 · isCurrent · overflow(칸 id)
PM4 다시 저장 → 새 시도 pending · 기존 결과 유지 · isCurrent false · overflow null / 새 시도 실패 → attempt failed · 결과 그대로
    (같은 문구로 되돌려도 슬롯 revision 이 지문에 들어가 지문이 다르다 — 되돌림 재사용은 슬롯 규칙 검사만의 동작)
PM5 판정 불가 칸(ink_overflow null)은 overflow 키 없음 · 채택 불가 측정은 결과가 아니다
PM6 모듈 PATCH 응답의 images · render 가 조회와 같다
"""
from __future__ import annotations

import pytest

from app.flows import aplus_render
from tests.exec_db import requires_db
from tests.test_aplus_render_measure import (PIN, _attempts, _measure_payload, _run_measure, _save,  # noqa: F401 — 픽스처 재사용
                                             mjob, pinned)
from tests.test_n1_job_contract import _q, dburl, env  # noqa: F401 — 픽스처 재사용

pytestmark = requires_db

RENDER_KEYS = {"inputFingerprint", "attempt", "result", "isCurrent"}


def _get(e):
    r = e["c"].get(f"/v1/jobs/{e['job']}/aplus")
    assert r.status_code == 200, r.text
    return {m["moduleId"]: m for m in r.json()["modules"]}


def _image_slot(module, path, *, status, job, fit="contain", cut_w=None, cut_h=None):
    cut = {"done": (f"aplus/job-{job}/cutout/{'d' * 64}.png", "d" * 64, cut_w, cut_h)}.get(status, (None, None, None, None))
    return _q("INSERT INTO aplus_image_slot (module_id, field, item_index, field_path, source_section_id, crop_bbox, ai_fit, "
              "cutout_requested, crop_source, crop_key, crop_sha256, crop_width, crop_height, cutout_status, cutout_source, cutout_key, "
              "cutout_sha256, cutout_width, cutout_height, cutout_error) VALUES (:m, 'image', :i, :p, 1, CAST(:b AS jsonb), :fit, :req, "
              "'erased', :ck, :cs, 50, 40, :st, :src, :uk, :us, :uw, :uh, :ue) RETURNING id",
              m=module, i=int(path[len("items["):path.index("]")]), p=path, b='{"x": 0, "y": 0, "w": 50, "h": 40}', fit=fit, req=status != "none",
              ck=f"aplus/job-{job}/crop/{'e' * 64}.png", cs="e" * 64, st=status, src="erased" if status == "done" else None,
              uk=cut[0], us=cut[1], uw=cut[2], uh=cut[3], ue="CutoutModelNotAvailable: secret reason" if status == "failed" else None
              )[0]["id"]


# PM1
def test_images_fields_used_file_and_excluded_module(mjob):
    e = mjob
    done = _image_slot(e["m4"], "items[0].image", status="done", job=e["job"], cut_w=48, cut_h=36)
    failed = _image_slot(e["m4"], "items[1].image", status="failed", job=e["job"], fit="cover")
    r = e["c"].patch(f"/v1/jobs/{e['job']}/aplus/modules/{e['m4']}", json={"action": "exclude", "revision": 0})
    assert r.status_code == 200, r.text
    mods = _get(e)
    assert mods[e["m1"]]["images"] == [{"imageSlotId": e["img"], "fieldPath": "image",
                                        "url": f"https://presigned.test/aplus/job-{e['job']}/crop/{'c' * 64}.png",
                                        "width": 40, "height": 30, "aiFit": "cover", "cutout": "none"}]
    m4 = mods[e["m4"]]
    assert m4["bucket"] == "exclude"  # 제외 모듈도 칸을 낸다
    assert m4["images"] == [
        {"imageSlotId": done, "fieldPath": "items[0].image", "url": f"https://presigned.test/aplus/job-{e['job']}/cutout/{'d' * 64}.png",
         "width": 48, "height": 36, "aiFit": "contain", "cutout": "done"},  # 누끼 성공 → 누끼 파일 · 누끼 크기
        {"imageSlotId": failed, "fieldPath": "items[1].image", "url": f"https://presigned.test/aplus/job-{e['job']}/crop/{'e' * 64}.png",
         "width": 50, "height": 40, "aiFit": "cover", "cutout": "failed"},  # 실패 → 크롭 · 크롭 크기
    ]
    assert "secret reason" not in r.text and "secret reason" not in e["c"].get(f"/v1/jobs/{e['job']}/aplus").text  # 실패 원인 비공개


# PM2
def test_render_without_pin_is_not_comparable(mjob):
    e = mjob
    for m in _get(e).values():
        assert m["render"] == {"inputFingerprint": None, "attempt": None, "result": None, "isCurrent": False}


def _fp(e, module):
    from app import db as app_db

    with app_db.SessionLocal() as db:
        return aplus_render.public_render(db, e["job"], module, aplus_render.pinned_render(db, e["job"]), aplus_render.render_env())


# PM3 · PM4
def test_render_attempt_result_and_is_current(mjob, pinned):
    e = mjob
    _save(e, e["h1"], "one", 1)
    r = _get(e)[e["m1"]]["render"]
    a1 = _attempts(e, e["m1"])[-1]["id"]
    fp1 = _q("SELECT input_fingerprint FROM job_async_task WHERE id = :t", t=a1)[0]["input_fingerprint"]
    assert set(r) == RENDER_KEYS
    assert r == {"inputFingerprint": fp1, "attempt": {"status": "pending", "inputFingerprint": fp1}, "result": None, "isCurrent": False}
    assert len(fp1) == 64 and fp1 == fp1.lower()
    assert _get(e)[e["m4"]]["render"] == {"inputFingerprint": _fp(e, e["m4"])["inputFingerprint"], "attempt": None, "result": None,
                                          "isCurrent": False}  # 재지 않은 모듈 — 지문은 있고 시도 · 결과는 없다
    out, _ = _run_measure(a1, _measure_payload(e))
    assert out.status == "done"
    r = _get(e)[e["m1"]]["render"]
    assert r == {"inputFingerprint": fp1, "attempt": {"status": "done", "inputFingerprint": fp1},
                 "result": {"inputFingerprint": fp1, "overflow": {str(e["h1"]): False, str(e["b1"]): False}}, "isCurrent": True}
    # PM4 — 다시 저장: 새 시도 진행 중이어도 기존 채택 결과는 남는다(지문이 달라 isCurrent false · overflow null)
    _save(e, e["h1"], "two", 2)
    a2 = _attempts(e, e["m1"])[-1]["id"]
    fp2 = _q("SELECT input_fingerprint FROM job_async_task WHERE id = :t", t=a2)[0]["input_fingerprint"]
    assert fp2 != fp1
    r = _get(e)[e["m1"]]["render"]
    assert r == {"inputFingerprint": fp2, "attempt": {"status": "pending", "inputFingerprint": fp2},
                 "result": {"inputFingerprint": fp1, "overflow": None}, "isCurrent": False}
    fail = aplus_render.failure_from_fe({"ok": False, "reason": "font-not-ready", "detail": "x"})
    out, _ = _run_measure(a2, fail, outcome="failed")
    assert out.status == "failed"
    r = _get(e)[e["m1"]]["render"]
    assert r["attempt"] == {"status": "failed", "inputFingerprint": fp2}
    assert r["result"] == {"inputFingerprint": fp1, "overflow": None} and r["isCurrent"] is False  # 실패만으로 결과를 버리지 않는다


# PM5
def test_undecidable_overflow_omitted_and_unadoptable_is_not_result(mjob, pinned):
    e = mjob
    _save(e, e["h1"], "one", 1)
    p = _measure_payload(e)
    p["response"]["texts"][0].update(judgeBox=None, inkOverflow=None)  # 쌓는 글 칸처럼 판정 상자 없음 — 판정 불가
    p["response"]["texts"][1]["inkOverflow"] = {"left": False, "right": True, "top": False, "bottom": False, "any": True}
    out, _ = _run_measure(_attempts(e, e["m1"])[-1]["id"], p)
    assert out.status == "done"
    r = _get(e)[e["m1"]]["render"]
    assert r["isCurrent"] is True and r["result"]["overflow"] == {str(e["b1"]): True}  # headline 은 false 로 채우지 않음
    # 채택 불가(셀러 상자와 다르게 그림) 측정은 결과가 아니다 — 앞의 채택 결과가 그대로 남는다(지문이 달라 isCurrent false)
    fp_before = r["result"]["inputFingerprint"]
    seller ={"x": 70, "y": 40, "w": 380, "h": 60}
    rr = e["c"].patch(f"/v1/jobs/{e['job']}/aplus/text-slots/{e['h1']}", json={"revision": 2, "layoutAdjust": {"box": seller}})
    assert rr.status_code == 200, rr.text
    out, _ = _run_measure(_attempts(e, e["m1"])[-1]["id"], _measure_payload(e))  # FE 가 셀러 상자가 아닌 기본 상자로 그림
    assert out.status == "done"
    assert _q("SELECT adoptable FROM aplus_module_measure WHERE module_id = :m ORDER BY id DESC LIMIT 1", m=e["m1"])[0]["adoptable"] is False
    r = _get(e)[e["m1"]]["render"]
    assert r["attempt"]["status"] == "done" and r["result"]["inputFingerprint"] == fp_before
    assert r["isCurrent"] is False and r["result"]["overflow"] is None


# PM6
def test_module_patch_response_matches_get(mjob, pinned):
    e = mjob
    _save(e, e["h1"], "one", 1)
    _run_measure(_attempts(e, e["m1"])[-1]["id"], _measure_payload(e))
    r = e["c"].patch(f"/v1/jobs/{e['job']}/aplus/modules/{e['m1']}", json={"action": "exclude", "revision": 0})
    assert r.status_code == 200, r.text
    body = r.json()
    g = _get(e)[e["m1"]]
    assert body["images"] == g["images"] and body["render"] == g["render"] and g["render"]["isCurrent"] is True  # bucket 은 지문 밖
