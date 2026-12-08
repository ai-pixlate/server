"""A+ 결과 판 조회 · 텍스트 슬롯 저장 계약(정본 docs/openapi.yaml aplusGet · aplusTextSlotPatch · docs/README.md 7.9 ① — FE 12-01 D1 ~ D6).

- 조회: 결과 판 없음 = 200 + null · 빈 배열(D4) / 모듈 displayOrder = position 차례 1부터 · 배열 순서 같음(D1) /
  슬롯 order = 기본 순서 label → headline → subheadline → body → 반복 항목(순번 · title · body)(D2) / D3 필드 집합.
- 저장: 저장 공통 순서(422 → 404 → 409 상태 → 멱등 → 404 대상 → 409 revision → 400 캔버스 → no-op → 적용) /
  문구 변경 = revision+1 · edited · 출처 블록 trans1 · revision 불변 / 배치만 · 같은 값 = 출처 블록 그대로 /
  fontScale 1.0 = 셀러 값으로 저장(C-1 A+ 한정 · FE 12-04 — 원본 블록은 1.0 → null 그대로) · 상자는 정규화 없음(D6) / 멱등 재전송 · 다른 요청 409.
- 저장 표 downgrade 가드.
미결이라 단언하지 않는 것: 모듈 state · omittedPositions reason · textOrigin 값(③ A9) — 시험 값은 임의 문자열이고 그대로 돌아오는지만 본다.
check · signals 는 규칙 검사 비활성 값(null · 빈 배열)만 본다(③ S — 칸 검사는 tests/test_aplus_slot_check_flow.py).
images · render 는 이미지 칸 · 판 고정이 없는 판의 값(빈 배열 · 비교할 수 없는 render)만 본다(③ A11 — 채운 값은 tests/test_aplus_public_media.py).
캔버스 밖 상자 400(보정 없음) · revision 만 보낸 요청 422 · 부분 layoutAdjust 는 기존 값과 합성한 최종 상자 검사 — FE 동의 12-02(README 7.9 ①).
해제 뒤 기본 상자는 서버가 모르는 값(고정 규격 · 디자인 판의 기본값)이라 검사하지 않는다 — 추정 값으로 단언하지 않는다.
원본 블록 불변(번역 실패 경고 · 확인 없는 확정 409 · 재시도 대상 · 재시도 채택)은 tests/test_aplus_source_block_regression.py 가 본다(③ A12 결함 회귀).
출처 블록의 A+ 「사용자수정」 표시는 미구현이라 단언하지 않는다.
"""
from __future__ import annotations

import json
import uuid

import pytest
import sqlalchemy.exc
from alembic import command
from sqlalchemy import create_engine, text

from tests.exec_db import alembic_config, fresh_database, requires_db, seed_job
from tests.test_n1_job_contract import _q, _seller, dburl, env  # noqa: F401 — 픽스처 재사용

pytestmark = requires_db

D3_MODULE_KEYS = {"moduleId", "position", "displayOrder", "state", "bucket", "revision", "template", "layout", "mode", "mirror", "texts", "images",
                  "items", "render"}
D3_SLOT_KEYS = {"textSlotId", "field", "itemIndex", "fieldPath", "order", "text", "textOrigin", "sourceBlockIds", "revision",
                "edited", "layoutAdjust", "autoAdjust", "check", "signals"}  # autoAdjust — 자동 조판 결과 공개(FE 12-04)


def _job(c, brand_id, *, step="N5", status="review"):
    r = c.post("/v1/jobs", json={"brandId": brand_id})
    assert r.status_code == 201, r.text
    jid = r.json()["id"]
    _q("UPDATE job SET current_step = :s, status = :st WHERE id = :j", s=step, st=status, j=jid)
    return jid


def _blocks(job_id, n=2):
    sec = _q("INSERT INTO section (job_id, source_image_id, section_order) VALUES (:j, 0, 1) RETURNING id", j=job_id)[0]["id"]
    return [_q("INSERT INTO text_block (section_id, block_order, trans_1, revision) VALUES (:s, :o, :t, 3) RETURNING id",
               s=sec, o=i + 1, t=f"block {i}")[0]["id"] for i in range(n)]


def _result(job_id, modules, omitted=()):
    """modules = [(position, [(field, item_index, field_path, text, source_ids), ...]), ...] — 넣은 순서는 일부러 섞는다."""
    rid = _q("INSERT INTO aplus_result (job_id, omitted_positions) VALUES (:j, CAST(:o AS jsonb)) RETURNING id",
             j=job_id, o=json.dumps(list(omitted)))[0]["id"]
    ids = {}
    for pos, slots in modules:
        mid = _q("INSERT INTO aplus_module (result_id, position, state, template, layout, mode, mirror) "
                 "VALUES (:r, :p, 't-state', '1A', 'default', NULL, false) RETURNING id", r=rid, p=pos)[0]["id"]
        ids[pos] = {"module": mid}
        for field, idx, path, txt, src in slots:
            ids[pos][path] = _q(
                "INSERT INTO aplus_text_slot (module_id, field, item_index, field_path, text, text_origin, source_block_ids, revision) "
                "VALUES (:m, :f, :i, :p, :t, 't-origin', :s, 1) RETURNING id", m=mid, f=field, i=idx, p=path, t=txt, s=list(src))[0]["id"]
    return rid, ids


def _slot(job_id, sid):
    return _q("SELECT text, revision, edited, layout_adjust FROM aplus_text_slot WHERE id = :t", t=sid)[0]


def _err(r):
    return r.json()["error"]


# ── 조회 ─────────────────────────────────────────────────────────────
def test_no_result_is_200_empty_and_foreign_job_404(env):
    c, brand, _ = _seller()
    jid = _job(c, brand, step="N1", status="draft")
    r = c.get(f"/v1/jobs/{jid}/aplus")
    assert r.status_code == 200 and r.json() == {"resultId": None, "omittedPositions": [], "modules": []}
    other, _, _ = _seller()
    assert other.get(f"/v1/jobs/{jid}/aplus").status_code == 404
    assert c.get("/v1/jobs/999999999/aplus").status_code == 404


def test_display_order_slot_order_and_fields(env):
    c, brand, _ = _seller()
    jid = _job(c, brand)
    b1, b2 = _blocks(jid)
    slots_scrambled = [
        ("body", 1, "items[1].body", "i1 body", []), ("title", 0, "items[0].title", "i0 title", [b2]),
        ("body", None, "body", "body", [b1, b2]), ("label", None, "label", "LABEL", []),
        ("headline", None, "headline", "head", [b1]), ("body", 0, "items[0].body", "i0 body", []),
        ("title", 1, "items[1].title", "i1 title", []), ("subheadline", None, "subheadline", "sub", []),
    ]
    rid, _ = _result(jid, [(6, [("headline", None, "headline", "m6", [])]), (1, slots_scrambled), (3, [])],
                     omitted=[{"position": 5, "reason": "t-reason"}, {"position": 2, "reason": "t-reason"}])
    body = c.get(f"/v1/jobs/{jid}/aplus").json()
    assert body["resultId"] == rid
    assert body["omittedPositions"] == [{"position": 2, "reason": "t-reason"}, {"position": 5, "reason": "t-reason"}]
    mods = body["modules"]
    assert [(m["position"], m["displayOrder"]) for m in mods] == [(1, 1), (3, 2), (6, 3)]  # D1 — 빈 자리(2 · 4 · 5)는 번호를 먹지 않음
    for m in mods:
        assert set(m) == D3_MODULE_KEYS
        assert m["images"] == [] and m["state"] == "t-state"
        assert m["render"] == {"inputFingerprint": None, "attempt": None, "result": None, "isCurrent": False}  # 판 고정 없음(③ A11)
        assert (m["bucket"], m["revision"]) == ("include", 0)  # 모듈 제외 기본값(12-03)
    # 항목 목록(5A 최소 연결안 — 모든 템플릿 같은 규칙): 항목 칸이 있는 모듈은 모든 항목(색 없음 = null) · 없으면 []
    assert [m["items"] for m in mods] == [[{"itemIndex": 0, "color": None}, {"itemIndex": 1, "color": None}], [], []]
    texts = mods[0]["texts"]
    assert [t["fieldPath"] for t in texts] == ["label", "headline", "subheadline", "body", "items[0].title", "items[0].body",
                                                "items[1].title", "items[1].body"]  # D2
    assert [t["order"] for t in texts] == list(range(1, 9))
    for t in texts:
        assert set(t) == D3_SLOT_KEYS
        assert t["check"] is None and t["signals"] == [] and t["layoutAdjust"] is None and t["edited"] is False
    assert texts[3]["sourceBlockIds"] == [b1, b2] and texts[3]["textOrigin"] == "t-origin"
    assert texts[4]["itemIndex"] == 0 and texts[4]["field"] == "title"
    assert mods[1]["texts"] == []


# ── 저장 ─────────────────────────────────────────────────────────────
@pytest.fixture
def slot_env(env):
    c, brand, seller = _seller()
    jid = _job(c, brand)
    b1, b2 = _blocks(jid)
    _, ids = _result(jid, [(1, [("headline", None, "headline", "old", [b1, b2]), ("label", None, "label", "L", [])])])
    return {"c": c, "job": jid, "slot": ids[1]["headline"], "label": ids[1]["label"], "blocks": (b1, b2), "seller": seller}


def _patch(e, body, key=None, slot=None):
    h = {"Idempotency-Key": key} if key else {}
    return e["c"].patch(f"/v1/jobs/{e['job']}/aplus/text-slots/{slot or e['slot']}", json=body, headers=h)


def _block_rows(e):
    return _q("SELECT id, block_status, trans_1, revision FROM text_block WHERE id = ANY(:b) ORDER BY id", b=list(e["blocks"]))


def test_text_change_saves_slot_keeps_source_trans1(slot_env):
    e = slot_env
    before = _block_rows(e)
    r = _patch(e, {"revision": 1, "text": "new"})
    assert r.status_code == 200, r.text
    ts = r.json()["textSlot"]
    assert r.json()["rerenderTaskId"] is None
    assert (ts["text"], ts["revision"], ts["edited"], ts["order"], ts["fieldPath"]) == ("new", 2, True, 2, "headline")
    after = _block_rows(e)
    assert after == before  # 원본 블록(block_status · trans_1 · revision) 그대로 — 번역 처리 영향은 test_aplus_source_block_regression.py
    got = e["c"].get(f"/v1/jobs/{e['job']}/aplus").json()["modules"][0]["texts"][1]
    assert got == ts


def test_same_value_is_noop(slot_env):
    e = slot_env
    r = _patch(e, {"revision": 1, "text": "old"})
    assert r.status_code == 200 and r.json()["textSlot"]["revision"] == 1 and r.json()["textSlot"]["edited"] is False
    assert [b["block_status"] for b in _block_rows(e)] == ["machine", "machine"]


def test_revision_conflict_returns_current(slot_env):
    e = slot_env
    r = _patch(e, {"revision": 7, "text": "x"})
    assert r.status_code == 409 and _err(r)["code"] == "REVISION_CONFLICT"
    assert _err(r)["details"]["current"]["textSlotId"] == e["slot"] and _err(r)["details"]["current"]["revision"] == 1
    assert _slot(e["job"], e["slot"])["text"] == "old"


def test_not_n5_is_409_job_not_editable(slot_env):
    e = slot_env
    _q("UPDATE job SET current_step = 'N6', status = 'rendering' WHERE id = :j", j=e["job"])
    r = _patch(e, {"revision": 1, "text": "x"})
    assert r.status_code == 409 and _err(r)["code"] == "INVALID_STATE" and _err(r)["details"]["reason"] == "job_not_editable"


def test_foreign_or_missing_slot_404(slot_env):
    e = slot_env
    c2, brand2, _ = _seller()
    j2 = _job(c2, brand2)
    _, ids2 = _result(j2, [(1, [("headline", None, "headline", "other", [])])])
    assert _patch(e, {"revision": 1, "text": "x"}, slot=ids2[1]["headline"]).status_code == 404  # 다른 작업의 슬롯
    assert _patch(e, {"revision": 1, "text": "x"}, slot=999999999).status_code == 404
    assert c2.patch(f"/v1/jobs/{e['job']}/aplus/text-slots/{e['slot']}", json={"revision": 1, "text": "x"}).status_code == 404  # 남의 작업
    assert _slot(j2, ids2[1]["headline"])["text"] == "other"


@pytest.mark.parametrize("body", [
    {"revision": 1, "text": "x", "fieldPath": "headline"},  # 대상 지목은 경로 id 로만
    {"revision": 1, "text": None},
    {"revision": 1, "text": 5},
    {"revision": 1},  # 바꿀 필드 없음(revision 만) — FE 동의 12-02
    {"text": "x"},
    {"revision": "1", "text": "x"},
    {"revision": 1, "layoutAdjust": {}},
    {"revision": 1, "layoutAdjust": {"box": {"x": 1, "y": 1, "w": 1}}},
    {"revision": 1, "layoutAdjust": {"fontScale": 0}},
])
def test_request_format_422_changes_nothing(slot_env, body):
    e = slot_env
    r = _patch(e, body)
    assert r.status_code == 422 and _err(r)["code"] == "VALIDATION_ERROR", r.text
    assert _slot(e["job"], e["slot"])["revision"] == 1


def test_layout_canvas_normalization_and_clear(slot_env):
    e = slot_env
    box = {"x": 0, "y": 0, "w": 970, "h": 300}  # 캔버스 경계와 같음 = 허용
    r = _patch(e, {"revision": 1, "layoutAdjust": {"box": box, "fontScale": 1.0}})
    assert r.status_code == 200, r.text
    ts = r.json()["textSlot"]
    assert ts["layoutAdjust"] == {"box": box, "fontScale": 1.0}  # C-1 A+ 한정: 1.0 = 셀러 값(원래 크기 고정) · 상자도 그대로(D6)
    assert ts["autoAdjust"] is None  # 자동 조판값 없음 — 셀러 값과 섞지 않는다
    assert ts["revision"] == 2 and ts["edited"] is False
    assert [b["block_status"] for b in _block_rows(e)] == ["machine", "machine"]  # 배치만 = 출처 블록 그대로
    r = _patch(e, {"revision": 2, "layoutAdjust": {"fontScale": 1.25}})
    assert r.json()["textSlot"]["layoutAdjust"] == {"box": box, "fontScale": 1.25}  # 안쪽 생략 = 유지
    r = _patch(e, {"revision": 3, "layoutAdjust": {"box": {"x": 40.5, "y": 0, "w": 930, "h": 300}}})  # 캔버스 밖 — FE 동의 12-02
    assert r.status_code == 400 and _err(r)["details"]["fields"][0]["loc"] == ["body", "layoutAdjust", "box"]
    assert _slot(e["job"], e["slot"])["revision"] == 3
    r = _patch(e, {"revision": 3, "layoutAdjust": None})
    assert r.json()["textSlot"]["layoutAdjust"] is None and r.json()["textSlot"]["revision"] == 4
    assert _patch(e, {"revision": 4, "layoutAdjust": None}).json()["textSlot"]["revision"] == 4  # 해제 상태에서 해제 = no-op


def _store_user_box(e, box):
    """저장 표에 셀러 상자를 직접 넣는다(app/layout_adjust 저장 모양) — 이전에 저장된 값 · 다른 경로로 들어온 값을 흉내 낸다."""
    raw = json.dumps({"schema_version": 2, "user": {"layout_bbox": box, "font_scale": None}, "system": None})
    _q("UPDATE aplus_text_slot SET layout_adjust = CAST(:a AS jsonb) WHERE id = :t", a=raw, t=e["slot"])


def test_partial_layout_checks_composed_final_box(slot_env):
    """부분 layoutAdjust(fontScale 만)는 저장된 상자와 합성한 최종 상자를 검사한다(FE 동의 12-02)."""
    e = slot_env
    _store_user_box(e, {"x": 900, "y": 250, "w": 70, "h": 50})  # 경계에 맞닿음 — 안
    r = _patch(e, {"revision": 1, "layoutAdjust": {"fontScale": 1.2}})
    assert r.status_code == 200, r.text
    assert r.json()["textSlot"]["layoutAdjust"] == {"box": {"x": 900, "y": 250, "w": 70, "h": 50}, "fontScale": 1.2}
    _store_user_box(e, {"x": 950, "y": 0, "w": 100, "h": 50})  # 캔버스 밖으로 저장돼 있던 상자
    r = _patch(e, {"revision": 2, "layoutAdjust": {"fontScale": 1.5}})
    assert r.status_code == 400 and _err(r)["details"]["fields"][0]["loc"] == ["body", "layoutAdjust", "box"]
    assert _slot(e["job"], e["slot"])["revision"] == 2  # 아무것도 바뀌지 않음
    r = _patch(e, {"revision": 2, "layoutAdjust": {"box": None}})  # 상자 해제 → 기본 상자(서버가 모르는 값) — 검사하지 않음
    assert r.status_code == 200, r.text
    assert r.json()["textSlot"]["layoutAdjust"] is None  # 직접 넣은 저장값의 배율은 null 이었다 → 둘 다 없음


def _store_system(e, system, user=None):
    raw = json.dumps({"schema_version": 2, "user": user, "system": system})
    _q("UPDATE aplus_text_slot SET layout_adjust = CAST(:a AS jsonb) WHERE id = :t", a=raw, t=e["slot"])


def test_text_edit_releases_only_past_line_break_keeps_scale_and_user_newline(slot_env):
    """AI-16(12-02): 문구 수정 뒤 자동 조정을 다시 하지 않는다 — 지난 lineBreakApplied 만 해제 · 배율 · 셀러 상자 유지 · 셀러 줄바꿈 보존."""
    e = slot_env
    user = {"layout_bbox": {"x": 10, "y": 10, "w": 300, "h": 80}, "font_scale": None}
    _store_system(e, {"font_scale": 0.92, "line_break_applied": True}, user)
    r = _patch(e, {"revision": 1, "text": "line one\nline two"})
    assert r.status_code == 200, r.text
    row = _slot(e["job"], e["slot"])
    assert row["text"] == "line one\nline two" and row["revision"] == 2  # 한 번만 올림
    assert row["layout_adjust"]["system"] == {"font_scale": 0.92, "line_break_applied": False}
    assert row["layout_adjust"]["user"]["layout_bbox"] == {"x": 10, "y": 10, "w": 300, "h": 80}


def test_layout_only_or_unchanged_text_keeps_line_break(slot_env):
    e = slot_env
    _store_system(e, {"font_scale": 0.92, "line_break_applied": True})
    r = _patch(e, {"revision": 1, "layoutAdjust": {"fontScale": 1.1}})  # 배치만 — 문구 수정 아님
    assert r.status_code == 200, r.text
    assert _slot(e["job"], e["slot"])["layout_adjust"]["system"]["line_break_applied"] is True
    r = _patch(e, {"revision": 2, "text": "old"})  # 같은 문구 — 변경 없음
    assert r.json()["textSlot"]["revision"] == 2
    assert _slot(e["job"], e["slot"])["layout_adjust"]["system"]["line_break_applied"] is True


def test_text_and_layout_one_revision(slot_env):
    e = slot_env
    r = _patch(e, {"revision": 1, "text": "both", "layoutAdjust": {"box": {"x": 10, "y": 10, "w": 100, "h": 50}}})
    ts = r.json()["textSlot"]
    assert (ts["revision"], ts["edited"], ts["text"]) == (2, True, "both")


def test_idempotent_replay_and_reuse(slot_env):
    e = slot_env
    key = uuid.uuid4().hex
    first = _patch(e, {"revision": 1, "text": "idem"}, key=key)
    again = _patch(e, {"revision": 1, "text": "idem"}, key=key)
    assert again.status_code == 200 and again.headers.get("Idempotent-Replayed") == "true" and again.json() == first.json()
    assert _slot(e["job"], e["slot"])["revision"] == 2
    other = _patch(e, {"revision": 2, "text": "different"}, key=key)
    assert other.status_code == 409 and _err(other)["code"] == "DUPLICATE" and _err(other)["details"]["reason"] == "idempotency_key_reused"
    # 블록 PATCH 와 오퍼레이션이 달라 같은 키를 써도 섞이지 않는다
    b1 = e["blocks"][0]
    rb = e["c"].patch(f"/v1/jobs/{e['job']}/blocks/{b1}", json={"revision": 3, "trans1": "block 0"}, headers={"Idempotency-Key": key})
    assert rb.status_code != 409 or _err(rb)["code"] != "DUPLICATE"


# ── 취소 뒤 콘텐츠 삭제 ───────────────────────────────────────────────
def _aplus_counts(job_id, slot_ids):
    # own_s: 이 작업에서 만든 슬롯 id 가 실제로 지워졌는지(같은 DB 를 쓰는 다른 시험의 슬롯은 세지 않는다)
    return _q("SELECT (SELECT count(*) FROM aplus_result WHERE job_id = :j) AS r, "
              "(SELECT count(*) FROM aplus_module m JOIN aplus_result r ON r.id = m.result_id WHERE r.job_id = :j) AS m, "
              "(SELECT count(*) FROM aplus_text_slot WHERE module_id IN (SELECT m.id FROM aplus_module m "
              " JOIN aplus_result r ON r.id = m.result_id WHERE r.job_id = :j)) AS s, "
              "(SELECT count(*) FROM aplus_text_slot WHERE id IN (:a, :b)) AS own_s", j=job_id, a=slot_ids[0], b=slot_ids[1])[0]


def test_cancel_deletes_aplus_result_modules_and_slots(slot_env):
    """취소(DELETE /jobs/{id}) · 24시간 자동 취소가 같이 쓰는 콘텐츠 삭제(cancel_locked)가 A+ 결과 판 · 모듈 · 텍스트 슬롯(셀러 문구)을 지운다."""
    e = slot_env
    assert _patch(e, {"revision": 1, "text": "seller text"}).status_code == 200
    own = (e["slot"], e["label"])
    before = _aplus_counts(e["job"], own)
    assert (before["r"], before["m"], before["s"], before["own_s"]) == (1, 1, 2, 2)
    r = e["c"].delete(f"/v1/jobs/{e['job']}")
    assert r.status_code == 200, r.text
    after = _aplus_counts(e["job"], own)
    assert (after["r"], after["m"], after["s"], after["own_s"]) == (0, 0, 0, 0)


# ── 저장 표 downgrade 가드 ───────────────────────────────────────────
def test_store_downgrade_guard():
    # 0021 판에서 시작한다 — head(0022 이후)에서 내리면 앞 판 downgrade 까지 한 트랜잭션으로 되돌아가 버전이 0021 이 아니다
    with fresh_database("0021") as url:
        eng = create_engine(url)
        try:
            with eng.begin() as c:
                j = seed_job(c)["job"]
                c.execute(text("INSERT INTO aplus_result (job_id) VALUES (:j)"), {"j": j})
            with pytest.raises(sqlalchemy.exc.DBAPIError, match="결과 판"):
                command.downgrade(alembic_config(), "0020")  # 0021 = 시드 + 저장 표
            with eng.begin() as c:  # 아무것도 지우지 않았다(표 · 행 · 시드 · 판 그대로)
                assert c.execute(text("SELECT version_num FROM alembic_version")).scalar() == "0021"
                assert c.execute(text("SELECT count(*) FROM aplus_result")).scalar() == 1
                assert c.execute(text("SELECT count(*) FROM channel_spec WHERE code = 'amazon_us_aplus'")).scalar() == 1
                c.execute(text("DELETE FROM aplus_result"))
            command.downgrade(alembic_config(), "0020")
            with eng.connect() as c:
                assert c.execute(text("SELECT to_regclass('aplus_text_slot') IS NULL AND to_regclass('aplus_module') IS NULL "
                                      "AND to_regclass('aplus_result') IS NULL")).scalar()
                assert c.execute(text("SELECT count(*) FROM channel_spec WHERE code = 'amazon_us_aplus'")).scalar() == 0
            command.upgrade(alembic_config(), "head")
            with eng.connect() as c:
                assert c.execute(text("SELECT to_regclass('aplus_text_slot') IS NOT NULL")).scalar()
                assert c.execute(text("SELECT count(*) FROM channel_spec WHERE code = 'amazon_us_aplus'")).scalar() == 1
        finally:
            eng.dispose()
