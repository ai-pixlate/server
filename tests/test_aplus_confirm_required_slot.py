"""빈 필수 A+ 텍스트 슬롯이 있으면 확정 거절(PM 11-27 A-1 — docs/README.md 7.9 ① 「편집 · 저장」 · ③ A7).

- 슬롯 문구를 비운 채 저장은 허용(기존 저장 계약), 그 상태의 확정은 409 `INVALID_STATE` + details
  `{"reason": "aplus_required_slots_empty", "textSlotIds": [...]}`(합의(FE 12-04) — 정수 · 오름차순 · 중복 없음). 대상 슬롯은 내부 검사 함수
  (`aplus_result.empty_required_text_slots`)의 결과와 응답 details 둘 다로 본다.
- 판정은 FE `lib/aplus/review.ts`(6569d079) `isAplusRequiredTextField` · `aplusRequiredEmptyFields` 와 같다: 필수 칸 = 고정 규격의
  템플릿 · 배치 변형 규칙(모듈 `required` · 항목 `items.required` 의 칸 이름) · 공란 = JS trim 뒤 빈 문자열 · 제외 모듈은 보지 않음 ·
  규격에 없는 템플릿은 필수로 추측하지 않음.
- 원본 작업(A+ 결과 판 없음)의 확정은 그대로 — 판 고정을 읽지도 않는다.
"""
from __future__ import annotations

import pytest

from tests.exec_db import requires_db
from tests.test_aplus_result_contract import _blocks, _err, _job, _result
from tests.test_n1_job_contract import _q, _seller, dburl, env  # noqa: F401 — 픽스처 재사용

pytestmark = requires_db


def _pin(job_id):
    """작업 판 고정 — 분석 시작과 같은 함수(`aplus_pin.pin_job`)로 지금 이미지의 spec.json 을 고정한다."""
    from app import db as app_db
    from app.flows import aplus_pin

    with app_db.SessionLocal() as db:
        assert aplus_pin.pin_job(db, job_id)
        db.commit()


def _empty(job_id):
    from app import db as app_db
    from app.flows.aplus_result import empty_required_text_slots

    with app_db.SessionLocal() as db:
        return empty_required_text_slots(db, job_id)


def _template(module_id, template, layout="default"):
    _q("UPDATE aplus_module SET template = :t, layout = :l WHERE id = :m", t=template, l=layout, m=module_id)


def _set(slot_id, txt):
    _q("UPDATE aplus_text_slot SET text = :x WHERE id = :t", x=txt, t=slot_id)


def _confirm(e):
    return e["c"].post(f"/v1/jobs/{e['job']}/confirm", json={"acknowledgedWarnings": []})


class _ReachedRender(Exception):
    """확정 검사를 모두 통과해 최종 렌더 시작에 도달했다(이 하네스에는 하류 실행이 없어 실제 렌더 시작은 INPUT_MISSING 으로 멈춘다)."""


@pytest.fixture
def reach(monkeypatch):
    from app.flows import final

    def stop(db, job_id):
        raise _ReachedRender(job_id)

    monkeypatch.setattr(final, "start_confirmed_render", stop)


def _confirm_passes(e):
    with pytest.raises(_ReachedRender):
        _confirm(e)
    assert _step(e["job"]) == {"current_step": "N5", "status": "review"}  # 렌더 시작 전 예외 — 커밋 없음


def _assert_rejected(r, slot_ids):
    """409 INVALID_STATE + details 전체(합의(FE 12-04)) — 상수를 쓰지 않고 합의 문자열을 그대로 단언한다."""
    assert r.status_code == 409, r.text
    err = _err(r)
    assert err["code"] == "INVALID_STATE"
    assert err["details"] == {"reason": "aplus_required_slots_empty", "textSlotIds": sorted(set(slot_ids))}
    assert all(type(i) is int for i in err["details"]["textSlotIds"])


def _step(job_id):
    return _q("SELECT current_step, status FROM job WHERE id = :j", j=job_id)[0]


@pytest.fixture
def aenv(env):
    """N5 작업 + 판 고정 + 결과 판: 1번 모듈 1A(필수 headline · 선택 label · body) / 4번 모듈 6A(필수 headline · 항목 title, 항목 body 선택)."""
    c, brand, _ = _seller()
    jid = _job(c, brand)
    b1, b2 = _blocks(jid)
    _, ids = _result(jid, [
        (1, [("headline", None, "headline", "h1", [b1]), ("label", None, "label", "", [b1]), ("body", None, "body", " ", [b1])]),
        (4, [("headline", None, "headline", "h4", [b2]),
             ("title", 0, "items[0].title", "t0", [b2]), ("body", 0, "items[0].body", "", [b2]),
             ("title", 1, "items[1].title", "t1", [b2]), ("body", 1, "items[1].body", "d1", [b2])]),
    ])
    _template(ids[4]["module"], "6A")
    _pin(jid)
    return {"c": c, "job": jid, "ids": ids}


def test_filled_required_slots_confirm_passes_optional_empty_ignored(aenv, reach):
    e = aenv  # 선택 칸(1A label · body, 6A 항목 body)이 비어 있어도 확정을 막지 않는다
    assert _empty(e["job"]) == []
    _confirm_passes(e)


def test_empty_required_slots_rejected(aenv):
    e = aenv
    ids = e["ids"]
    # 저장 API 로 비운다 — 비운 채 저장은 허용(A-1)
    r = e["c"].patch(f"/v1/jobs/{e['job']}/aplus/text-slots/{ids[1]['headline']}", json={"revision": 1, "text": ""})
    assert r.status_code == 200, r.text
    _set(ids[4]["items[1].title"], "")  # 항목 칸(item_index 1) — items.required 의 title
    want = sorted([ids[1]["headline"], ids[4]["items[1].title"]])
    assert _empty(e["job"]) == want  # 선택 칸 공란은 들지 않는다
    _assert_rejected(_confirm(e), want)
    assert _step(e["job"]) == {"current_step": "N5", "status": "review"}


@pytest.mark.parametrize("blank", [" ", "  \t\n ", "\u3000", "\xa0", "\ufeff", "\u2028"])
def test_whitespace_only_required_slot_rejected(aenv, blank):
    """JS trim 이 지우는 문자만이면 빈 칸(FE `.trim() === ''`)."""
    e = aenv
    _set(e["ids"][4]["headline"], blank)
    assert _empty(e["job"]) == [e["ids"][4]["headline"]]
    _assert_rejected(_confirm(e), [e["ids"][4]["headline"]])


@pytest.mark.parametrize("kept", ["\x1c", "\x85", "\u200b"])
def test_chars_js_trim_keeps_are_not_blank(aenv, kept):
    """JS trim 이 남기는 문자(파이썬 strip 은 \\x1c · \\x85 를 지움 · 폭 없는 공백 U+200B 는 둘 다 남김)는 빈 칸이 아니다 — FE 와 같게."""
    e = aenv
    _set(e["ids"][4]["headline"], kept)
    assert _empty(e["job"]) == []


def test_refill_then_confirm_passes(aenv, reach):
    e = aenv
    sid = e["ids"][1]["headline"]
    _set(sid, "")
    _assert_rejected(_confirm(e), [sid])
    _set(sid, "filled")
    assert _empty(e["job"]) == []
    _confirm_passes(e)


def test_excluded_module_empty_slot_ignored_and_restore_counts_again(aenv, reach):
    e = aenv
    m4 = e["ids"][4]["module"]
    _set(e["ids"][4]["headline"], "")
    _set(e["ids"][4]["items[0].title"], " ")
    assert _empty(e["job"]) == sorted([e["ids"][4]["headline"], e["ids"][4]["items[0].title"]])
    r = e["c"].patch(f"/v1/jobs/{e['job']}/aplus/modules/{m4}", json={"action": "exclude", "revision": 0})
    assert r.status_code == 200, r.text
    assert _empty(e["job"]) == []
    r = e["c"].patch(f"/v1/jobs/{e['job']}/aplus/modules/{m4}", json={"action": "restore", "revision": 1})
    assert r.status_code == 200, r.text
    assert _empty(e["job"]) == sorted([e["ids"][4]["headline"], e["ids"][4]["items[0].title"]])  # 복원하면 다시 본다
    r = e["c"].patch(f"/v1/jobs/{e['job']}/aplus/modules/{m4}", json={"action": "exclude", "revision": 2})
    assert r.status_code == 200, r.text
    _confirm_passes(e)


def test_layout_variant_required_fields_from_pinned_spec(aenv):
    """배치 변형: 6B 기본 = 항목 title 필수 / 6B prose = headline · image · body 필수 · 항목 금지 → 모듈 body 공란은 필수, 항목 title 공란은 필수 아님."""
    e = aenv
    m4 = e["ids"][4]["module"]
    _template(m4, "6B")
    _set(e["ids"][4]["items[0].title"], "")
    assert _empty(e["job"]) == [e["ids"][4]["items[0].title"]]  # 기본 배치 — 항목 title 필수
    _template(m4, "6B", "prose")
    body = _q("INSERT INTO aplus_text_slot (module_id, field, item_index, field_path, text, text_origin, source_block_ids, revision) "
              "VALUES (:m, 'body', NULL, 'body', '', 't-origin', '{}', 1) RETURNING id", m=m4)[0]["id"]
    _set(e["ids"][4]["items[0].title"], "")
    assert _empty(e["job"]) == [body]
    _assert_rejected(_confirm(e), [body])


def test_item_body_required_only_when_spec_says(aenv):
    """항목 칸 필수 = items.required 의 칸 이름 그대로 — 6A 항목 body 는 선택, 5B 항목 required [title, image] 의 title 만 필수."""
    e = aenv
    m4 = e["ids"][4]["module"]
    _set(e["ids"][4]["items[1].body"], "")
    assert _empty(e["job"]) == []
    _template(m4, "5B")
    _set(e["ids"][4]["items[0].title"], "")
    assert _empty(e["job"]) == [e["ids"][4]["items[0].title"]]


def test_unknown_template_not_guessed(aenv):
    """규격에 없는 템플릿은 필수라고 추측하지 않는다(FE isAplusRequiredTextField 와 같음)."""
    e = aenv
    _template(e["ids"][1]["module"], "ZZ")
    _set(e["ids"][1]["headline"], "")
    assert _empty(e["job"]) == []


def test_original_job_without_aplus_result_unchanged(env, monkeypatch, reach):
    """원본 작업: A+ 결과 판이 없으면 새 검사를 지나 렌더 시작까지 그대로 간다 — 판 고정 조회도 하지 않는다."""
    from app.flows import aplus_pin

    c, brand, _ = _seller()
    jid = _job(c, brand)
    _blocks(jid)

    def boom(*a, **k):
        raise AssertionError("원본 작업에서 판 고정을 읽었다")

    monkeypatch.setattr(aplus_pin, "job_pin", boom)
    _confirm_passes({"c": c, "job": jid})


def _basis_job(text_="filled"):
    """판정 근거 시험용 A+ 작업 — 필수 headline 은 채워 둔다(공란 검사가 아니라 근거 검사에서 걸리는지 보려고)."""
    c, brand, _ = _seller()
    jid = _job(c, brand)
    b1, _ = _blocks(jid)
    _result(jid, [(1, [("headline", None, "headline", text_, [b1])])])
    return {"c": c, "job": jid}


def _assert_basis_rejected(e):
    """사용자 12-04: 근거 없음 → reason 없는 409 INVALID_STATE(기존 계약 「FE 일반 상태 오류」) · 500 아님 · 작업 그대로."""
    from app.flows.aplus_result import RequiredSlotBasisMissing

    with pytest.raises(RequiredSlotBasisMissing):
        _empty(e["job"])
    r = _confirm(e)
    assert r.status_code == 409, r.text
    err = _err(r)
    assert err["code"] == "INVALID_STATE"
    assert "reason" not in (err.get("details") or {})
    assert _step(e["job"]) == {"current_step": "N5", "status": "review"}


def _fake_pin(job_id, raw, sha):
    _q("INSERT INTO aplus_spec_blob (sha256, version, raw) VALUES (:s, 't-version', :r) ON CONFLICT (sha256) DO NOTHING", s=sha, r=raw)
    _q("INSERT INTO job_aplus_pin (job_id, spec_version, spec_sha256) VALUES (:j, 't-version', :s)", j=job_id, s=sha)


def test_no_pin_rejects_without_reason(env):
    """판 고정이 없는 결과 판 — 이미지의 규격 등 다른 판으로 대체하지 않고(AI-36) 확정을 막는다(사용자 12-04)."""
    _assert_basis_rejected(_basis_job())


def test_pinned_bytes_hash_mismatch_rejects_without_reason(env):
    """보관 바이트의 sha256 이 고정 값과 다르다(PinnedSpecMismatch) — 확정을 막는다."""
    e = _basis_job()
    _fake_pin(e["job"], b"tampered-spec-bytes", "f" * 64)
    _assert_basis_rejected(e)


def test_pinned_bytes_not_a_spec_rejects_without_reason(env):
    """해시는 맞지만 규격으로 읽을 수 없는 바이트(AplusSpecError) — 확정을 막는다."""
    import hashlib

    e = _basis_job()
    raw = b"not a json spec " + e["job"].to_bytes(8, "big")
    _fake_pin(e["job"], raw, hashlib.sha256(raw).hexdigest())
    _assert_basis_rejected(e)


def test_basis_missing_does_not_apply_to_original_job(env, reach):
    """원본 규격 작업(결과 판 없음)은 판 고정이 없어도 근거 검사에 걸리지 않는다."""
    c, brand, _ = _seller()
    jid = _job(c, brand)
    _blocks(jid)
    assert _q("SELECT count(*) AS n FROM job_aplus_pin WHERE job_id = :j", j=jid)[0]["n"] == 0
    assert _empty(jid) == []
    _confirm_passes({"c": c, "job": jid})
