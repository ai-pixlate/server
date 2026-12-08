"""N5 · N6 이미지 경계 판정 연결(갈래 10 · feature/n6-boundary-check) — 계약안 `N5N6공통경계판정-계약안·구현범위` 2판 5절.

- 판정 함수는 AI `pipeline.handoff.typeset_boundary` 그대로(BE 는 `app.boundary` 로 부르기만 한다).
- 측정은 렌더 세션 대역(tests/html_render_fake.py)의 근사 + **측정 주입**(`measure_override`)이다 — 실제 Chromium 측정이 아니다.
  실제 측정 · FE 대조는 dev 실측(계약안 ⑪)에서 따로 본다.
- N6 실패 처리는 PM 12-02 범위(task errorCode `IMAGE_BOUNDARY_EXCEEDED` · 재시도 불가 · 공개 상세 없음 — docs/openapi.yaml FIN-01).
  `boundary.ERROR_CODE = None` 은 판정 · 내부 기록만 하는 꺼짐 상태 — 그 동작도 따로 본다.
"""
from __future__ import annotations

import io
from types import SimpleNamespace

import pytest
from PIL import Image

from app import boundary, html_render, typeset
from app.flows import downstream, final
from pipeline.handoff import typeset_boundary as tb
from tests.exec_db import requires_db
from tests.test_job_state_timers import _q, _state, _to_n5, dburl, env  # noqa: F401 — fixture 재사용
from tests.test_n6_partial_render import _arts, _confirm, _deliv, _finals, _handoff, _secs, ctl  # noqa: F401
from tests.test_n6_return import _return

TEST_CODE = "IMAGE_BOUNDARY_EXCEEDED"  # 정본 값(docs/openapi.yaml FIN-01 · JobAsyncTaskItem.errorCode)


def test_release_default_is_switched_off():
    """1.2.0(12-08) 기본값은 꺼짐 — 경계 이탈은 판정 · 내부 기록만 하고 N6 를 실패시키지 않는다."""
    assert boundary.ERROR_CODE is None and not boundary.enforced()


@pytest.fixture(autouse=True)
def _boundary_on(request, monkeypatch):
    """이 파일의 N6 사례는 다시 켤 때의 동작(켜짐 = TEST_CODE)을 지킨다. 꺼짐 동작은 사례 안에서 None 으로 따로 본다."""
    if request.node.name != "test_release_default_is_switched_off":
        monkeypatch.setattr(boundary, "ERROR_CODE", TEST_CODE)


# ---- 순수 판정(DB 없음) ----------------------------------------------------------------------------------------------
def _m(ink, box_over=False):
    return {"ok": True, "fontPx": 20.0, "lines": [{"text": "x"}], "ink": ink,
            "overflow": {"left": False, "top": False, "right": box_over, "bottom": False, "any": box_over}}


BOX = {"x": 10.0, "y": 10.0, "w": 50.0, "h": 20.0}
API = [{"blockId": 7, "box": BOX}]


def test_ink_equal_to_section_edge_is_not_clip_and_beyond_is_clip():
    """② 경계와 같으면 정상 · 허용 오차 0 — 0.01 은 사례일 뿐 임계값이 아니다(더 작은 0.0001 도 잘림)."""
    edge = boundary.judge_section(100, 40, API, {7: _m({"left": 0.0, "top": 0.0, "right": 100.0, "bottom": 40.0}, box_over=True)})
    assert edge["rule"] == tb.RULE_VERSION and edge["blocks"]["7"]["status"] == "box_overflow"
    assert boundary.clip_block_ids(edge) == []
    for d in (0.01, 0.0001):
        out = boundary.judge_section(100, 40, API, {7: _m({"left": 0.0, "top": 0.0, "right": 100.0, "bottom": 40.0 + d}, True)})
        assert out["blocks"]["7"]["status"] == "section_clip" and boundary.clip_block_ids(out) == [7]
        clip = out["blocks"]["7"]["sectionClip"]
        # inkInsideFraction 은 소수 4자리 반올림 기록값이라 아주 작은 잘림은 1.0 으로 보인다 — 판정(status)은 비율이 아니라 excess > 0
        assert clip["bottom"] is True and clip["fullyOutside"] is False and 0 < clip["inkInsideFraction"] <= 1


def test_box_overflow_only_is_not_boundary_failure():
    """① 박스만 넘침(글자는 섹션 안) = box_overflow — 경계 실패와 다른 값."""
    out = boundary.judge_section(100, 40, API, {7: _m({"left": 10.0, "top": 12.0, "right": 90.0, "bottom": 30.0}, box_over=True)})
    assert out["blocks"]["7"]["status"] == "box_overflow" and boundary.clip_block_ids(out) == []
    fit = boundary.judge_section(100, 40, API, {7: _m({"left": 10.0, "top": 12.0, "right": 50.0, "bottom": 28.0})})
    assert fit["blocks"]["7"]["status"] == "fit"


def test_judge_sources_stacks_per_source_with_real_heights_and_max_width():
    """④ 원본별 offset = 앞선 섹션 실제 높이 합 · 폭 = 최댓값 · 조립 치수와 다르면 실패(정상으로 대체하지 않음)."""
    ok = {"rule": tb.RULE_VERSION, "blocks": {"1": {"status": "fit", "ink": {"left": 0, "top": 0, "right": 10, "bottom": 10}}}}
    narrow = {"rule": tb.RULE_VERSION, "blocks": {"2": {"status": "fit", "ink": {"left": 0, "top": 0, "right": 60, "bottom": 30}}}}
    renders = {"11": {"width": 80, "height": 30, "boundary": ok}, "12": {"width": 60, "height": 30, "boundary": narrow}}
    stacks = {"5": {"sections": [11, 12], "offsets": [0, 30], "width": 80, "height": 60}}
    out = boundary.judge_sources(stacks, renders)
    assert out["5"]["image"] == {"width": 80.0, "height": 60.0} and out["5"]["offsets"] == [0.0, 30.0]
    assert out["5"]["violationBlockIds"] == []
    with pytest.raises(ValueError):
        boundary.judge_sources({"5": {**stacks["5"], "offsets": [0, 31]}}, renders)


def test_middle_section_clip_is_caught_by_section_check_even_if_final_image_has_no_violation():
    """③ (b) ⊂ (a): 두 번째 섹션 위로 나간 글자는 최종 이미지 안(offset > 0)이지만 섹션 잘림이다."""
    top_out = boundary.judge_section(100, 40, API, {7: _m({"left": 10.0, "top": -0.5, "right": 50.0, "bottom": 20.0}, True)})
    assert boundary.clip_block_ids(top_out) == [7]
    first = {"rule": tb.RULE_VERSION, "blocks": {}}
    out = boundary.judge_sources({"1": {"sections": [1, 2], "offsets": [0, 40], "width": 100, "height": 80}},
                                 {"1": {"width": 100, "height": 40, "boundary": first}, "2": {"width": 100, "height": 40, "boundary": top_out}})
    assert out["1"]["violationBlockIds"] == []


def test_html_render_keeps_measure_for_boundary(html_render_session):
    """⑪(대역) html_render.render 가 측정 원본(ink · 방향 overflow)을 버리지 않는다 — 넘침 의미(overflow.any)는 그대로."""
    buf = io.BytesIO()
    Image.new("RGB", (120, 40), "white").save(buf, format="PNG")
    style = {"fontSizePx": 20, "fontScale": 1.0, "fontWeight": 400, "lineHeightRatio": 1.2}
    b = SimpleNamespace(api={"blockId": 3, "text": "Hello", "box": {"x": 0, "y": 0, "w": 100, "h": 30}, "style": style},
                        applied={}, source={})
    res = html_render.render(buf.getvalue(), [b])
    m = res.blocks[3].measure
    assert set(m["ink"]) == {"left", "top", "right", "bottom"} and m["overflow"]["any"] is res.blocks[3].overflow


def test_retry_block_reason_renderer_mismatch_first_then_boundary(monkeypatch):
    """⑤ 재시도 차단 사유 한 곳 — 렌더러 불일치가 먼저(갈래 6 rendererId 전환과 섞일 때 · 계약안 7.1-1 G2), 다음이 경계 이탈."""
    h = final.FinalRenderHandler()
    cur = {"renderer": typeset.RENDERER_VERSION, "bundle": html_render.BUNDLE_ID}
    reason = h.retry_block_reason({"input_manifest": cur, "error_code": TEST_CODE})
    assert "경계" in reason and not any(c.isdigit() for c in reason)  # 409 message 로 나가는 문장 — 섹션 · 블록 id 없음
    monkeypatch.setattr(boundary, "ERROR_CODE", None)
    assert h.retry_block_reason({"input_manifest": cur, "error_code": TEST_CODE}) is None  # 꺼짐 상태는 막지 않음
    monkeypatch.setattr(boundary, "ERROR_CODE", TEST_CODE)
    assert h.retry_block_reason({"input_manifest": cur, "error_code": "RENDER_UNEXPECTED"}) is None
    assert "렌더러" in h.retry_block_reason({"input_manifest": {**cur, "renderer": "html-typeset/0+x"}, "error_code": TEST_CODE})


# ---- 원본 자동 높이 판정 상자(FE 12-03 회신 · 갈래 8 측정 기준) ------------------------------------------------------------
# 회귀 입력 A · B · C = FE 75d30f9 내부 렌더 실측(Chromium 151 · 개발용 Pretendard — 서버 Chromium · 고정 글꼴 아님). 글자 스타일(34px ·
# 행간 1.5) · B · C 높이 · 섹션은 FE 가 만든 합성 입력. 값 출처: BE_2026-12-03_measure.json autoHeight[0..2] · README 1절.
AH_INK = {"left": 40.763671875, "top": 161.83203125, "right": 918.0599365234375, "bottom": 340.3818359375}
AH_CASES = [  # 이름, 섹션(w, h), 저장 박스, FE overflow.bottom, 기대 판정 높이, 기대 excess.bottom(자동), 저장 박스 기준 excess.bottom
    ("A", (1000, 700), {"x": 40, "y": 150, "w": 900, "h": 120}, False, 204, 0.0, 70.3818359375),
    ("B", (1000, 260), {"x": 40, "y": 150, "w": 900, "h": 60}, True, 110, 80.3818359375, 130.3818359375),
    ("C", (1000, 700), {"x": 40, "y": 150, "w": 900, "h": 400}, False, 204, 0.0, 0.0),
]


@pytest.mark.parametrize("name,section,box,ov_bottom,want_h,want_auto,want_saved", AH_CASES, ids=[c[0] for c in AH_CASES])
def test_auto_height_judge_box_matches_fe_regression_inputs(name, section, box, ov_bottom, want_h, want_auto, want_saved):
    """effectiveHeight = min(textHeightPx, max(0, 섹션 높이 − y)) · excess.bottom = max(0, ink.bottom − (y + effectiveHeight)).
    저장 박스 · ink · FE 넘침(status) · 섹션 잘림은 바꾸지 않고, 박스 넘침 excess 만 판정 상자로 잰다."""
    w, h = section
    measure = {"ok": True, "fontPx": 34, "lines": [{"text": "x"}] * 4, "ink": AH_INK,
               "overflow": {"left": False, "right": False, "top": False, "bottom": ov_bottom, "any": ov_bottom}}
    api = [{"blockId": 9104, "box": box}]
    rec = boundary.judge_section(w, h, api, {9104: measure}, {9104: 204})
    j = rec["blocks"]["9104"]
    assert rec["judgeBoxRule"] == boundary.JUDGE_BOX_RULE and j["excessBasis"] == "judge_box"
    assert j["judgeBox"] == {"x": 40.0, "y": 150.0, "w": 900.0, "h": float(want_h)}
    assert j["autoHeight"] == {"textHeightPx": 204.0, "effectiveHeight": float(want_h)}
    assert j["boxOverflow"]["excessPx"]["bottom"] == pytest.approx(want_auto)
    assert j["box"] == {"x": 40.0, "y": 150.0, "w": 900.0, "h": float(box["h"])}  # 저장 상자 불변
    assert j["ink"] == AH_INK and j["boxOverflow"]["bottom"] is ov_bottom  # 넘침 방향은 FE 값 그대로
    # 섹션 잘림은 판정 상자와 무관 — B 만 ink 아래(340.38)가 섹션(260) 밖
    assert j["sectionClip"]["bottom"] is (AH_INK["bottom"] > h)
    assert j["status"] == ("section_clip" if AH_INK["bottom"] > h else "box_overflow" if ov_bottom else "fit")
    # 판정 상자 없이(옛 FE 번들) 재면 지금처럼 저장 박스 기준 — 값이 FE 「excess 저장」 열과 같다
    old = boundary.judge_section(w, h, api, {9104: measure})["blocks"]["9104"]
    assert old["judgeBox"] is None and old["excessBasis"] == "saved_box"
    assert old["boxOverflow"]["excessPx"]["bottom"] == pytest.approx(want_saved)


@pytest.mark.parametrize("th", [None, "204", float("nan"), -1, True])
def test_auto_height_unknown_text_height_is_not_turned_into_zero(th):
    """글 높이를 모르거나 이상한 값이면 판정 상자를 만들지 않는다 — 높이 0 · 넘침 없음으로 바꾸지 않는다."""
    measure = {"ok": True, "fontPx": 34, "lines": [{"text": "x"}], "ink": AH_INK,
               "overflow": {"left": False, "right": False, "top": False, "bottom": True, "any": True}}
    j = boundary.judge_section(1000, 700, [{"blockId": 1, "box": {"x": 40, "y": 150, "w": 900, "h": 60}}], {1: measure}, {1: th})["blocks"]["1"]
    assert j["judgeBox"] is None and j["autoHeight"] is None and j["excessBasis"] == "saved_box"
    assert j["boxOverflow"]["excessPx"]["bottom"] == pytest.approx(AH_INK["bottom"] - 210) and j["status"] == "box_overflow"


def test_auto_height_measure_failure_stays_failure():
    """측정 실패 블록은 판정 상자 · excess 를 붙이지 않고 measure_failed 그대로."""
    j = boundary.judge_section(1000, 700, [{"blockId": 1, "box": {"x": 0, "y": 0, "w": 10, "h": 10}}], {1: {"ok": False, "reason": "x"}},
                               {1: 0})["blocks"]["1"]
    assert j["status"] == "measure_failed" and "judgeBox" not in j


def test_html_render_passes_text_height_from_fe_response(html_render_session):
    """서버 HTML 렌더가 FE 응답의 textHeightPx 를 블록 결과에 남긴다(없으면 None)."""
    buf = io.BytesIO()
    Image.new("RGB", (120, 40), "white").save(buf, format="PNG")
    style = {"fontSizePx": 20, "fontScale": 1.0, "fontWeight": 400, "lineHeightRatio": 1.5}
    b = SimpleNamespace(api={"blockId": 3, "text": "Hello", "box": {"x": 0, "y": 0, "w": 100, "h": 30}, "style": style}, applied={}, source={})
    assert html_render.render(buf.getvalue(), [b]).blocks[3].text_height_px == pytest.approx(30.0)  # 1줄 × 20 × 1.5
    html_render_session.text_height_override[3] = None
    assert html_render.render(buf.getvalue(), [b]).blocks[3].text_height_px is None


# ---- 흐름(실제 PostgreSQL) -------------------------------------------------------------------------------------------
def _blocks_by_section(ids):
    out: dict[int, list[dict]] = {}
    for b in ids["c"].get(f"/v1/jobs/{ids['job']}/blocks").json():
        if b["trans1"]:
            out.setdefault(b["sectionId"], []).append(b)
    return out


def _clip_bottom(by=0.5):
    return lambda m, b, w, h: {"ink": {**m["ink"], "bottom": float(h) + by}}


def _preview_fp(ids, sid):
    return next(s for s in ids["c"].get(f"/v1/jobs/{ids['job']}/preview").json()["sections"] if s["id"] == sid)["inputFingerprint"]


def _render_item(ids):
    return [i for i in ids["c"].get(f"/v1/jobs/{ids['job']}/tasks").json()["items"] if i["taskType"] == "render"][0]


@requires_db
def test_preview_payload_records_boundary_and_n5_is_not_blocked(env, html_render_session):
    """미리보기도 같은 호출 지점에서 판정을 남긴다(내부 기록) — 잘려도 미리보기는 성공(N5 차단 없음)."""
    ids = _to_n5(env)
    rows = _q("SELECT h.payload FROM task_handoff h JOIN job_async_task t ON t.id = h.task_id "
              "WHERE t.job_id = :j AND t.stage = 'preview' AND h.state = 'adopted' AND h.outcome = 'done'", j=ids["job"])
    assert rows and all(r["payload"]["render"]["boundary"]["rule"] == tb.RULE_VERSION for r in rows)
    assert all(set(r["payload"]["render"]["boundary"]["blocks"]) == set(r["payload"]["render"]["blocks"]) for r in rows)


@requires_db
def test_clip_is_recorded_but_not_failed_when_switched_off(env, html_render_session, monkeypatch):
    """꺼짐 상태(`ERROR_CODE = None`) — N6 성공 · 판정 · 대상 키만 기록(최종 이탈도 기록)."""
    monkeypatch.setattr(boundary, "ERROR_CODE", None)
    ids = _to_n5(env)
    secs = _secs(ids["job"])
    last = _blocks_by_section(ids)[secs[-1]][0]["id"]
    html_render_session.measure_override[last] = _clip_bottom()
    _confirm(env, ids)
    att = _finals(ids["job"])[-1]
    assert att["status"] == "done" and _state(ids) == ("review", "N6", "awaiting_save")
    p = _handoff(att["id"])[0]["payload"]
    assert boundary.clip_block_ids(p["renders"][str(secs[-1])]["boundary"]) == [last]
    (src,) = p["stacks"]
    assert p["boundary"][src]["violationBlockIds"] == [last] and p["targets"][src]  # 마지막 섹션 아래 = 최종 이미지 밖
    assert _deliv(ids["job"])  # 잘린 결과도 산출물이 생긴다(1.2.0 꺼짐)
    item = _render_item(ids)
    assert (item["status"], item["errorCode"]) == ("done", None)


@requires_db
def test_switched_off_clip_with_other_render_failure_still_fails_with_that_code(env, ctl, html_render_session, monkeypatch):
    """꺼짐 상태에서도 경계 이탈이 아닌 렌더 실패는 그대로 실패 — 오류 코드 · 재시도는 그 실패의 것(경계 코드로 바뀌지 않음) · 산출물 없음."""
    monkeypatch.setattr(boundary, "ERROR_CODE", None)
    ids = _to_n5(env)
    secs = _secs(ids["job"])
    html_render_session.measure_override[_blocks_by_section(ids)[secs[0]][0]["id"]] = _clip_bottom()
    ctl["fail"] = {secs[1]}
    _confirm(env, ids)
    item = _render_item(ids)
    assert (item["status"], item["errorCode"], item["retryable"]) == ("failed", "RENDER_UNEXPECTED", True)
    assert _state(ids)[:2] == ("failed", "N6") and not _deliv(ids["job"])


@requires_db
def test_boundary_clip_fails_n6_without_retry_and_keeps_others(env, ctl, html_render_session, monkeypatch):
    """⑤ ⑨ 경계 이탈 = N6 실패 · retryable false · 자동 재시도 없음 · FIN-01 409 · 잘린 섹션 보존 안 함 · 산출물 없음."""
    ids = _to_n5(env)
    secs = _secs(ids["job"])
    bad = secs[0]
    blk = _blocks_by_section(ids)[bad][0]["id"]
    html_render_session.measure_override[blk] = _clip_bottom()
    _confirm(env, ids)
    assert ctl["calls"] == secs  # 문제 섹션 뒤 섹션도 그려 한 번에 모두 찾는다
    finals = _finals(ids["job"])
    assert len(finals) == 1 and (finals[0]["status"], finals[0]["error_code"]) == ("failed", TEST_CODE)
    (h,) = _handoff(finals[0]["id"])
    p = h["payload"]
    assert p["retryable"] is False and [f["section_id"] for f in p["failed_sections"]] == [bad]
    assert [a["part_key"] for a in _arts(h["id"])] == [f"sec_{s}" for s in secs if s != bad]  # 잘린 섹션 그림은 보존 안 함
    (bf,) = p["boundary_failures"]
    assert (bf["section_id"], bf["kind"], bf["block_ids"], bf["rule"]) == (bad, "section_clip", [blk], tb.RULE_VERSION)
    assert bf["blocks"][str(blk)]["sectionClip"]["bottom"] is True
    assert _state(ids) == ("failed", "N6", "failed") and _deliv(ids["job"]) == []
    item = _render_item(ids)
    assert (item["status"], item["errorCode"], item["retryable"]) == ("failed", TEST_CODE, False)
    assert ids["c"].post(f"/v1/jobs/{ids['job']}/render").status_code == 409
    assert ids["c"].post(f"/v1/jobs/{ids['job']}/tasks/{item['taskId']}/retry").status_code == 409
    assert len(_finals(ids["job"])) == 1  # 새 시도 · 횟수 없음


def _keys(v, out=None):
    out = set() if out is None else out
    if isinstance(v, dict):
        for k, x in v.items():
            out.add(k)
            _keys(x, out)
    elif isinstance(v, list):
        for x in v:
            _keys(x, out)
    return out


@requires_db
def test_boundary_failure_publishes_no_detail(env, html_render_session):
    """PM 12-02 범위: 공개는 errorCode · retryable 뿐 — 실패 섹션 · 블록 · 입력 식별 · 판정 필드가 공개 응답에 없다(내부 기록만).
    FIN-01 · JOB-06 409 message 에도 섹션 · 블록 id 가 없다."""
    ids = _to_n5(env)
    secs = _secs(ids["job"])
    blk = _blocks_by_section(ids)[secs[0]][0]["id"]
    html_render_session.measure_override[blk] = _clip_bottom()
    _confirm(env, ids)
    c, job = ids["c"], ids["job"]
    bodies = {p: c.get(f"/v1/jobs/{job}{p}").json() for p in ("", "/tasks", "/preview", "/blocks")}
    for path, body in bodies.items():
        leaked = {k for k in _keys(body) if "oundary" in k or k in ("errorMessage", "failedSections", "doneSections", "sectionFps")}
        assert not leaked, (path, leaked)
    item = _render_item(ids)
    assert set(item) >= {"errorCode", "retryable"} and item["errorCode"] == TEST_CODE
    for r in (c.post(f"/v1/jobs/{job}/render"), c.post(f"/v1/jobs/{job}/tasks/{item['taskId']}/retry")):
        assert r.status_code == 409 and r.json()["error"]["code"] == "RETRY_NOT_ALLOWED"
        msg = r.json()["error"]["message"]
        assert str(blk) not in msg and str(secs[0]) not in msg and not any(ch.isdigit() for ch in msg)


@requires_db
@pytest.mark.parametrize("code", [TEST_CODE, None])
def test_ordinary_render_failure_keeps_existing_retry(env, ctl, html_render_session, monkeypatch, code):
    """경계 이탈이 아닌 렌더 실패(측정 실패 RENDER_UNEXPECTED)는 기존 그대로 — 재시도 가능 · FIN-01 202 · 재시도에서 성공. 켜짐 · 꺼짐 같음."""
    monkeypatch.setattr(boundary, "ERROR_CODE", code)
    ids = _to_n5(env)
    secs = _secs(ids["job"])
    ctl["fail"] = {secs[1]}
    _confirm(env, ids)
    item = _render_item(ids)
    assert (item["status"], item["errorCode"], item["retryable"]) == ("failed", "RENDER_UNEXPECTED", True)
    ctl["fail"] = set()
    r = ids["c"].post(f"/v1/jobs/{ids['job']}/render")
    assert r.status_code == 202, r.text
    env["q"].drain()
    assert _finals(ids["job"])[-1]["status"] == "done" and _deliv(ids["job"])


@requires_db
def test_ink_on_section_edge_passes_and_box_overflow_only_passes(env, html_render_session, monkeypatch):
    """① ② 흐름: 경계와 정확히 같은 ink · 박스만 넘침은 N6 성공(넘침 기록은 그대로)."""
    ids = _to_n5(env)
    secs = _secs(ids["job"])
    bs = _blocks_by_section(ids)
    edge, over = bs[secs[0]][0]["id"], bs[secs[-1]][0]["id"]
    html_render_session.measure_override[edge] = lambda m, b, w, h: {"ink": {"left": 0.0, "top": 0.0, "right": float(w), "bottom": float(h)}}
    html_render_session.measure_override[over] = lambda m, b, w, h: {
        "ink": {"left": b["box"]["x"], "top": b["box"]["y"], "right": b["box"]["x"] + b["box"]["w"] + 1,
                "bottom": b["box"]["y"] + b["box"]["h"]},
        "overflow": {"left": False, "top": False, "right": True, "bottom": False, "any": True}}
    _confirm(env, ids)
    att = _finals(ids["job"])[-1]
    assert att["status"] == "done", att
    p = _handoff(att["id"])[0]["payload"]
    assert p["renders"][str(secs[-1])]["overflow"][str(over)] is True
    assert p["renders"][str(secs[-1])]["boundary"]["blocks"][str(over)]["status"] == "box_overflow"
    assert p["renders"][str(secs[0])]["boundary"]["blocks"][str(edge)]["status"] in ("fit", "box_overflow")
    assert _deliv(ids["job"])


@requires_db
def test_mixed_failures_report_boundary_code_and_not_retryable(env, ctl, html_render_session, monkeypatch):
    """⑩ 섞인 실패: 다른 섹션 측정 실패(RENDER_UNEXPECTED)와 경계 이탈이 함께면 경계 코드 · 재시도 불가."""
    ids = _to_n5(env)
    secs = _secs(ids["job"])
    ctl["fail"] = {secs[0]}
    html_render_session.measure_override[_blocks_by_section(ids)[secs[1]][0]["id"]] = _clip_bottom()
    _confirm(env, ids)
    att = _finals(ids["job"])[-1]
    assert att["error_code"] == TEST_CODE
    p = _handoff(att["id"])[0]["payload"]
    assert {f["code"] for f in p["failed_sections"]} == {"RENDER_UNEXPECTED", TEST_CODE} and p["retryable"] is False


@requires_db
def test_failure_record_identifies_blocks_after_return_and_differs_after_edit(env, html_render_session, monkeypatch):
    """⑥ ⑫ N6 실패 → [중단] → N5: 실패 기록의 입력 식별 = /preview 그 섹션 inputFingerprint(같은 입력) — 미리보기 판정과 별개로
    문제 블록을 식별할 수 있다. 수정 뒤에는 입력 식별이 달라져 이전 진단으로 구분된다. 수정 내용은 유지된다."""
    ids = _to_n5(env)
    secs = _secs(ids["job"])
    bad = secs[0]
    blocks = _blocks_by_section(ids)[bad]
    blk = blocks[0]["id"]
    html_render_session.measure_override[blk] = _clip_bottom()
    _confirm(env, ids)
    bf = _handoff(_finals(ids["job"])[-1]["id"])[0]["payload"]["boundary_failures"][0]
    assert bf["input_fingerprint"] == _preview_fp(ids, bad)  # 실패 화면(복귀 전)에서도 같은 입력
    assert _return(ids["job"], ids["seller"])["status"] == "review" and _state(ids)[:2] == ("review", "N5")
    assert bf["input_fingerprint"] == _preview_fp(ids, bad)  # 복귀 뒤에도 같은 입력 → 실패 기록 = 원인 표시 가능
    b = [x for x in ids["c"].get(f"/v1/jobs/{ids['job']}/blocks").json() if x["id"] == blk][0]
    r = ids["c"].patch(f"/v1/jobs/{ids['job']}/blocks/{blk}", json={"trans1": "Edited after boundary failure", "revision": b["revision"]})
    assert r.status_code == 200, r.text
    env["q"].drain()
    assert bf["input_fingerprint"] != _preview_fp(ids, bad)  # 수정 뒤 = 이전 진단(현재 입력의 판정으로 쓰지 않음)
    assert [x for x in ids["c"].get(f"/v1/jobs/{ids['job']}/blocks").json() if x["id"] == blk][0]["trans1"] == \
        "Edited after boundary failure"


@requires_db
def test_reuse_requires_current_boundary_record_and_reconfirm_rejudges(env, ctl, html_render_session, monkeypatch):
    """⑧ #177 재사용: 판정 없는 옛 기록 · 다른 규칙판은 다시 그린다 · 잘린 섹션은 보존되지 않아 재확정에서 다시 그려 다시 판정."""
    ids = _to_n5(env)
    secs = _secs(ids["job"])
    good, bad = secs[0], secs[1]
    blk = _blocks_by_section(ids)[bad][0]["id"]
    html_render_session.measure_override[blk] = _clip_bottom()
    _confirm(env, ids)
    first = _handoff(_finals(ids["job"])[-1]["id"])[0]
    assert str(good) in first["payload"]["renders"] and str(bad) not in first["payload"]["renders"]
    # 보존된 정상 섹션의 판정 기록을 옛 규칙판으로 바꾼다(인위 상태 — 배포 전 캐시 · 규칙판 변경)
    _q("UPDATE task_handoff SET payload = jsonb_set(payload, ARRAY['renders', :sid, 'boundary', 'rule'], '\"typeset-boundary/0\"') "
       "WHERE id = :h RETURNING id", sid=str(good), h=first["id"])
    assert _return(ids["job"], ids["seller"])["status"] == "review"
    del html_render_session.measure_override[blk]  # 고쳐진 상황(측정 주입 해제) — 입력은 같다
    ctl["calls"] = []
    _confirm(env, ids)
    assert ctl["calls"] == secs  # 옛 규칙판 섹션도 · 잘렸던 섹션도 다시 그렸다
    att = _finals(ids["job"])[-1]
    assert att["status"] == "done"
    p = _handoff(att["id"])[0]["payload"]
    assert all(boundary.is_current(p["renders"][str(s)]["boundary"]) for s in secs)
    # 현재 판정 기록이 있는 섹션은 다시 쓴다(기존 #177 재사용 시험 test_n5_return_reconfirm_reuses_unchanged_section_across_runs 가
    # 이 브랜치에서도 통과해야 한다 — 회귀로 확인)


@requires_db
@pytest.mark.parametrize("action", ["job06", "fin01", "abort"])
def test_existing_boundary_failure_after_switching_to_inactive_code(env, html_render_session, monkeypatch, action):
    """복구 절차 확인(사용자 검토 12-02): 활성 코드로 경계 실패 작업을 만든 뒤 비활성 코드(ERROR_CODE = None)로 바꾸면 —
    저장된 IMAGE_BOUNDARY_EXCEEDED · failed/N6 는 그대로 남고, retry_block_reason 이 더는 막지 않아 재시도 가능 여부는 나머지 조건
    (실행 진행 중 · 횟수)으로 정해진다. 재시도하면 같은 입력이 다시 그려지고, 비활성이라 잘림은 기록만 남은 채 성공 · 산출물이 생긴다.
    [중단] → N5 는 활성 · 비활성과 무관하게 된다."""
    ids = _to_n5(env)
    c, job = ids["c"], ids["job"]
    secs = _secs(job)
    blk = _blocks_by_section(ids)[secs[0]][0]["id"]
    html_render_session.measure_override[blk] = _clip_bottom()  # 같은 입력이면 같은 잘림(측정 주입은 그대로 둔다)
    _confirm(env, ids)
    assert _render_item(ids)["retryable"] is False
    monkeypatch.setattr(boundary, "ERROR_CODE", None)  # 비활성 이미지로 되돌린 상황
    item = _render_item(ids)
    assert (item["status"], item["errorCode"]) == ("failed", TEST_CODE) and _state(ids) == ("failed", "N6", "failed")
    assert item["retryable"] is True  # 차단 사유가 사라져 retry_count < max_retry · 실행 진행 중이면 재시도 가능
    if action == "abort":
        assert c.post(f"/v1/jobs/{job}/abort").status_code == 200
        env["q"].drain()
        assert _state(ids)[:2] == ("review", "N5")
        return
    r = (c.post(f"/v1/jobs/{job}/tasks/{item['taskId']}/retry") if action == "job06" else c.post(f"/v1/jobs/{job}/render"))
    assert r.status_code in (200, 202), r.text
    env["q"].drain()
    att = _finals(job)[-1]
    assert att["status"] == "done" and _state(ids) == ("review", "N6", "awaiting_save") and _deliv(job)
    p = _handoff(att["id"])[0]["payload"]
    assert boundary.clip_block_ids(p["renders"][str(secs[0])]["boundary"]) == [blk]  # 잘림은 기록만 남는다


@requires_db
def test_adopt_rejects_success_without_boundary_basis(env, html_render_session, monkeypatch):
    """대상 키 · 판정 근거가 없는 성공 인계는 채택하지 않는다(경계 검사를 건너뛴 결과)."""
    ids = _to_n5(env)
    orig = final.boundary.judge_sources
    monkeypatch.setattr(final.boundary, "judge_sources", lambda stacks, renders: {k: {**v, "rule": "x"} for k, v in orig(stacks, renders).items()})
    _confirm(env, ids)
    att = _finals(ids["job"])
    assert all(a["status"] != "done" for a in att)
    assert _deliv(ids["job"]) == []
