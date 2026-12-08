"""A+ 자동 조판 저장 · 적용값 합성(B1 ~ B4 — 연결안 `A+자동조판-최소연결안-20261204` 3절 · 사용자 결정 12-04).

- B1 `layout_adjust` system 상자(`layout_bbox`) — 내부 저장 키 · 공개 `autoAdjust`(블록)에는 내지 않음 · 형식이 깨지면 legacy(덮어쓰지 않음).
- B2 `aplus_applied` — 항목별 셀러 > system > 기본(None) · 셀러 배율은 system 배율을 바꿔 넣음(곱하지 않음 — C-1) · 줄바꿈 적용은 system 값만.
- B3 `aplus_typeset.save_systems` — AI 결과 system → 글 칸 저장 · 셀러 값 보존 · 결과에 없는 칸 불변 · 잘못된 입력은 아무것도 쓰지 않음.
- B4 AI-16 + 상자 — 문구 저장 뒤 system 상자 · 배율 유지 · line_break_applied 만 false · 공개 `layoutAdjust` 는 셀러 값만 · `autoAdjust` 는 system.
- C-1 A+ 한정(FE 12-04) — A+ 슬롯 fontScale 1.0 = 셀러 값 저장 · 원본 블록은 1.0 → null 그대로 · PATCH 생략 · null · 안쪽 null · 1.0 · 1.1 표.
흐름 연결(조판 단계 · FE 측정 호출 · 렌더 요청 적용값)은 FE 적용값 전달 구조(M4 ②) 묶음이라 여기서 보지 않는다.
"""
from __future__ import annotations

import pytest

from app import layout_adjust as layout
from tests.exec_db import requires_db
from tests.test_aplus_result_contract import _patch, _q, _slot, _store_system, slot_env  # noqa: F401 — 픽스처 재사용
from tests.test_n1_job_contract import dburl, env  # noqa: F401 — 픽스처 재사용

BOX = {"x": 40, "y": 60, "w": 320, "h": 48}
SELLER_BOX = {"x": 10, "y": 10, "w": 300, "h": 80}


# ── B1 저장 모양 ──────────────────────────────────────────────────────
def test_system_box_parses_and_roundtrips():
    raw = {"schema_version": 2, "user": None, "system": {"layout_bbox": BOX, "font_scale": 0.95, "line_break_applied": True}}
    st = layout.parse(raw)
    assert st.legacy is None and st.system == raw["system"]
    assert layout.parse(layout.dump(st)) == st
    # 공개 autoAdjust(블록 계약)는 지금처럼 배율 · 줄바꿈 적용만 — 상자는 내지 않는다
    assert layout.auto_view(st) == {"fontScale": 0.95, "lineBreakApplied": True}
    assert layout.auto_view(layout.parse({"schema_version": 2, "user": None, "system": {"layout_bbox": BOX}})) is None
    assert layout.layout_view(st) is None  # 셀러 값 아님


@pytest.mark.parametrize("bad", [{"x": 1, "y": 2, "w": 3}, {"x": 1, "y": 2, "w": 3, "h": "4"}, {"x": 1, "y": 2, "w": 3, "h": True},
                                 [1, 2, 3, 4], None])
def test_broken_system_box_is_legacy(bad):
    raw = {"schema_version": 2, "user": None, "system": {"layout_bbox": bad, "font_scale": 0.9}}
    st = layout.parse(raw)
    assert st.legacy == raw and st.system is None  # 지우거나 해석하지 않는다(기존 규칙)


# ── B2 적용값 합성 ────────────────────────────────────────────────────
def test_applied_precedence_per_item():
    system = {"layout_bbox": BOX, "font_scale": 0.92, "line_break_applied": True}
    only_sys = layout.LayoutState(system=system)
    a = layout.aplus_applied(only_sys)
    assert (a.box, a.font_scale, a.line_break_applied, a.box_source, a.scale_source) == (BOX, 0.92, True, "system", "system")

    # 셀러 상자만 → 상자는 셀러 · 배율은 system(항목별)
    a = layout.aplus_applied(layout.LayoutState(user_box=SELLER_BOX, system=system))
    assert (a.box, a.box_source, a.font_scale, a.scale_source) == (SELLER_BOX, "user", 0.92, "system")

    # 셀러 배율은 system 배율을 바꿔 넣는다(0.92 × 1.1 이 아니다)
    a = layout.aplus_applied(layout.LayoutState(user_scale=1.1, system=system))
    assert (a.font_scale, a.scale_source, a.box, a.box_source) == (1.1, "user", BOX, "system")

    # 줄바꿈 적용은 system 값만 본다 — 셀러 값이 있어도 그대로
    assert layout.aplus_applied(layout.LayoutState(user_box=SELLER_BOX, user_scale=1.2, system=system)).line_break_applied is True

    # 아무 값도 없으면 기본(None — 서버는 기본 상자 · 배율을 모른다)
    a = layout.aplus_applied(layout.EMPTY)
    assert (a.box, a.font_scale, a.line_break_applied, a.box_source, a.scale_source) == (None, None, False, None, None)

    # system 이 배율만 남겼으면 상자는 기본
    a = layout.aplus_applied(layout.LayoutState(system={"font_scale": 0.9, "line_break_applied": False}))
    assert (a.box, a.box_source, a.font_scale, a.line_break_applied) == (None, None, 0.9, False)


def test_applied_box_is_a_copy():
    st = layout.LayoutState(system={"layout_bbox": dict(BOX)})
    a = layout.aplus_applied(st)
    a.box["w"] = 1
    assert st.system["layout_bbox"]["w"] == BOX["w"]


def test_render_text_collapses_only_when_line_break_applied():
    txt = "line one\nline two \r\n three four"
    off = layout.aplus_applied(layout.LayoutState(system={"line_break_applied": False}))
    on = layout.aplus_applied(layout.LayoutState(system={"line_break_applied": True}))
    assert layout.aplus_render_text(txt, off) == txt
    assert layout.aplus_render_text(txt, on) == "line one line two three four"  # NBSP 는 그대로(AI collapse_breaks 규칙)


# ── B3 저장 함수 ──────────────────────────────────────────────────────
def test_system_value_maps_ai_keys():
    from app.flows.aplus_typeset import system_value

    assert system_value(None) is None
    got = system_value({"box": {"x": 1.0, "y": 2.0, "w": 3.0, "h": 4.0, "extra": 9}, "fontScale": 0.95, "lineBreakApplied": False})
    assert got == {"layout_bbox": {"x": 1.0, "y": 2.0, "w": 3.0, "h": 4.0}, "font_scale": 0.95, "line_break_applied": False}


def _ai_result(**fields):
    return {"fields": {p: {"status": st, "system": sy, "causes": []} for p, (st, sy) in fields.items()}}


def _module_of(e):
    return _q("SELECT module_id FROM aplus_text_slot WHERE id = :t", t=e["slot"])[0]["module_id"]


def _save(e, result):
    from app import db as app_db
    from app.flows.aplus_typeset import save_systems

    db = app_db.SessionLocal()
    try:
        out = save_systems(db, _module_of(e), result)
        db.commit()
        return out
    finally:
        db.close()


AI_SYS = {"box": {"x": 40.0, "y": 60.0, "w": 360.0, "h": 48.0}, "fontScale": 0.95, "lineBreakApplied": True}


@requires_db
def test_save_systems_writes_ai_system_keeps_seller_and_revision(slot_env):
    e = slot_env
    _store_system(e, None, {"layout_bbox": SELLER_BOX, "font_scale": None})  # 셀러 상자 보존 확인용
    out = _save(e, _ai_result(headline=("resolved", AI_SYS), label=("not_needed", None)))
    assert out["headline"].status == "resolved" and out["label"].system is None
    row = _slot(e["job"], e["slot"])
    assert row["layout_adjust"]["system"] == {"layout_bbox": {"x": 40, "y": 60, "w": 360, "h": 48}, "font_scale": 0.95,
                                              "line_break_applied": True}
    assert row["layout_adjust"]["user"]["layout_bbox"] == SELLER_BOX and row["revision"] == 1  # 셀러 값 · revision 그대로
    assert _slot(e["job"], e["label"])["layout_adjust"] is None  # 조정 없음 → 열 NULL 그대로
    st = layout.parse(row["layout_adjust"])
    assert layout.aplus_applied(st).box == SELLER_BOX and layout.aplus_applied(st).font_scale == 0.95


@requires_db
def test_save_systems_none_clears_previous_system(slot_env):
    e = slot_env
    _store_system(e, {"layout_bbox": BOX, "font_scale": 0.9, "line_break_applied": True})
    _save(e, _ai_result(headline=("measure_failed", None)))
    assert _slot(e["job"], e["slot"])["layout_adjust"] is None  # 측정 실패 = system 없음(기본 배치) — 정상으로 채우지 않는다


@requires_db
def test_save_systems_rejects_without_writing(slot_env):
    from app.flows.aplus_typeset import save_systems  # noqa: F401 — 모듈이 있는지

    e = slot_env
    with pytest.raises(ValueError, match="없다"):
        _save(e, _ai_result(headline=("resolved", AI_SYS), body=("resolved", AI_SYS)))  # 모듈에 없는 칸
    assert _slot(e["job"], e["slot"])["layout_adjust"] is None  # 먼저 검사 — headline 도 쓰지 않음
    bad = {**AI_SYS, "fontScale": 0}
    with pytest.raises(ValueError, match="저장 모양"):
        _save(e, _ai_result(headline=("resolved", AI_SYS), label=("resolved", bad)))
    assert _slot(e["job"], e["slot"])["layout_adjust"] is None
    _q("UPDATE aplus_text_slot SET layout_adjust = CAST(:a AS jsonb) WHERE id = :t", a='{"odd": 1}', t=e["slot"])
    with pytest.raises(ValueError, match="지금 형식"):
        _save(e, _ai_result(headline=("resolved", AI_SYS)))
    assert _slot(e["job"], e["slot"])["layout_adjust"] == {"odd": 1}  # legacy 를 덮어쓰지 않는다


# ── B4 AI-16 + 상자 ───────────────────────────────────────────────────
@requires_db
def test_text_edit_keeps_system_box_and_scale_releases_only_line_break(slot_env):
    e = slot_env
    _save(e, _ai_result(headline=("resolved", AI_SYS)))
    r = _patch(e, {"revision": 1, "text": "new\nwords"})
    assert r.status_code == 200, r.text
    assert r.json()["textSlot"]["layoutAdjust"] is None  # 셀러 값만 — system 상자 · 배율을 섞지 않는다
    assert r.json()["textSlot"]["autoAdjust"] == {"box": {"x": 40, "y": 60, "w": 360, "h": 48}, "fontScale": 0.95,
                                                  "lineBreakApplied": False}  # 자동 조판 결과는 따로 공개(FE 12-04)
    row = _slot(e["job"], e["slot"])
    assert row["text"] == "new\nwords" and row["revision"] == 2
    assert row["layout_adjust"]["system"] == {"layout_bbox": {"x": 40, "y": 60, "w": 360, "h": 48}, "font_scale": 0.95,
                                              "line_break_applied": False}
    a = layout.aplus_applied(layout.parse(row["layout_adjust"]))
    assert layout.aplus_render_text(row["text"], a) == "new\nwords"  # 셀러 줄바꿈 보존


@requires_db
def test_layout_only_edit_keeps_line_break_and_seller_box_wins(slot_env):
    e = slot_env
    _save(e, _ai_result(headline=("resolved", AI_SYS)))
    r = _patch(e, {"revision": 1, "layoutAdjust": {"box": SELLER_BOX}})
    assert r.status_code == 200, r.text
    assert r.json()["textSlot"]["layoutAdjust"] == {"box": SELLER_BOX, "fontScale": None}
    st = layout.parse(_slot(e["job"], e["slot"])["layout_adjust"])
    a = layout.aplus_applied(st)
    assert (a.box, a.box_source, a.font_scale, a.scale_source, a.line_break_applied) == (SELLER_BOX, "user", 0.95, "system", True)


# ── C-1 A+ 한정 · PATCH 시험 범위(FE 12-04 합의 — FE발송-A+확정차단범위·남은확인 3절 표) ─────────────
def test_aplus_auto_view_shape():
    assert layout.aplus_auto_view(layout.EMPTY) is None
    st = layout.LayoutState(system={"layout_bbox": BOX, "font_scale": 0.9, "line_break_applied": True})
    assert layout.aplus_auto_view(st) == {"box": BOX, "fontScale": 0.9, "lineBreakApplied": True}
    assert layout.aplus_auto_view(layout.LayoutState(system={"font_scale": 0.9})) == {"box": None, "fontScale": 0.9, "lineBreakApplied": False}
    assert layout.auto_view(st) == {"fontScale": 0.9, "lineBreakApplied": True}  # 블록 autoAdjust 모양은 그대로


def test_apply_patch_scale_normalization_only_for_blocks():
    assert layout.apply_patch(layout.EMPTY, {"fontScale": 1.0}, None).user_scale is None  # 원본 블록(기본값) — 1.0 → null 그대로
    assert layout.apply_patch(layout.EMPTY, {"fontScale": 1.0}, None, normalize_scale=False).user_scale == 1.0  # A+ 슬롯


@requires_db
def test_patch_table_fontscale_omit_null_one_and_replace(slot_env):
    e = slot_env
    _save(e, _ai_result(headline=("resolved", AI_SYS)))  # 자동 배율 0.95 · 상자

    def applied():
        return layout.aplus_applied(layout.parse(_slot(e["job"], e["slot"])["layout_adjust"]))

    r = _patch(e, {"revision": 1, "layoutAdjust": {"fontScale": 1.0}})  # 원래 크기 고정
    assert r.status_code == 200 and r.json()["textSlot"]["layoutAdjust"] == {"box": None, "fontScale": 1.0}
    assert r.json()["textSlot"]["revision"] == 2 and r.json()["textSlot"]["autoAdjust"]["fontScale"] == 0.95
    assert (applied().font_scale, applied().scale_source) == (1.0, "user")  # 자동 배율보다 우선

    r = _patch(e, {"revision": 2, "layoutAdjust": {"fontScale": 1.0}})  # 같은 값 = 변경 없음
    assert r.json()["textSlot"]["revision"] == 2

    r = _patch(e, {"revision": 2, "layoutAdjust": {"fontScale": 1.1}})  # 기본 크기 × 1.1 — 0.95 × 1.1 아님
    assert r.json()["textSlot"]["layoutAdjust"]["fontScale"] == 1.1 and applied().font_scale == 1.1

    r = _patch(e, {"revision": 3, "layoutAdjust": {"fontScale": 1.0}})
    r = _patch(e, {"revision": 4, "layoutAdjust": {"fontScale": None}})  # 1.0 → 해제는 다른 값(revision +1) · 적용 = 자동
    assert r.json()["textSlot"]["revision"] == 5 and r.json()["textSlot"]["layoutAdjust"] is None
    assert (applied().font_scale, applied().scale_source) == (0.95, "system")

    r = _patch(e, {"revision": 5, "layoutAdjust": {"box": SELLER_BOX}})
    r = _patch(e, {"revision": 6, "text": "다른 문구"})  # layoutAdjust 생략 = 셀러 값 그대로
    assert r.json()["textSlot"]["layoutAdjust"] == {"box": SELLER_BOX, "fontScale": None} and r.json()["textSlot"]["revision"] == 7

    r = _patch(e, {"revision": 7, "layoutAdjust": None})  # 전부 해제 → 항목별 자동
    assert r.json()["textSlot"]["layoutAdjust"] is None
    a = applied()
    assert (a.box, a.box_source, a.font_scale, a.scale_source) == ({"x": 40, "y": 60, "w": 360, "h": 48}, "system", 0.95, "system")
