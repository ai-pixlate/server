"""최초 번역근거(F-CFM-04 · `TextBlock.translationBasis` · app.translation_basis) — 실제 PostgreSQL 로 N3 → N4 → N5.

번역 모델은 가짜(AI 계약 예제 FakeTranslate · tests.exec_fakes.FakeTranslator)다. 실제 Gemini 호출 · 번역 품질 검증이 아니다.
PM 12-08 범위: 예문 없음 · A+ 칸 합산 없음(A+ 원문 카드는 출처 블록의 이 값) · 부분 근거는 확인된 항목만 · available 은 항목 1개 이상.
"""
from __future__ import annotations

import json

import pytest
from sqlalchemy import text

from app import ai_adapters, translation_basis
from tests.exec_db import requires_db
from tests.exec_fakes import FakeLabeler, FakeTranslator
from tests.test_exec_downstream import _q, _step, _to_n3, dburl, env  # noqa: F401 — 픽스처 재사용
from tests.test_exec_translate_handoff import handoff_env  # noqa: F401 — 지시 · 용어집 · 부분 실패가 있는 인계 환경

NONE = {"state": "none", "items": []}
NA = {"state": "not_applicable", "items": []}
RG777 = {"kind": "dictionary_alternative", "itemKey": "RG-777", "sourceText": "가짜완화",
         "alternatives": ["the look of calm", "calming look"], "reason": "완화 표방 금지",
         "basisArticle": "21 CFR 700.3 (시험값)", "evidenceUrl": "https://example.test/wl-777"}
CREAM = {"kind": "glossary_term", "termKo": "크림", "termTarget": "cream", "enforcement": "enforced"}
MOISTURE = {"kind": "glossary_term", "termKo": "Moisture", "termTarget": "moisture", "enforcement": "reference"}


def _sql(sql, **p):
    from app import db as app_db

    with app_db.engine.begin() as c:
        c.execute(text(sql), p)


@pytest.fixture
def basis_env(handoff_env):  # noqa: F811
    # 대표 근거에 조항 · 주소를 채운다(분석 때 고정 묶음에 들어간다) · 섹션 1 다른 블록에 걸리는 참고 용어 하나
    _sql("UPDATE expression_dictionary_evidence SET evidence_article = '21 CFR 700.3 (시험값)', "
         "evidence_url = 'https://example.test/wl-777' WHERE external_id = 'WL-777'")
    _sql("INSERT INTO glossary (term_ko, term_target, target_lang, internal_category, enforcement) "
         "VALUES ('Moisture', 'moisture', 'en', 'common', 'reference')")
    return handoff_env


def _blocks(ids):
    return ids["c"].get(f"/v1/jobs/{ids['job']}/blocks").json()


def _by_src(ids):
    return {b["sourceKo"]: b for b in _blocks(ids)}


def _contract_shape(blocks):
    """계약 불변식: available ⇒ 항목 1개 이상 · none / not_applicable ⇒ 빈 배열 · 예문 필드 없음."""
    for b in blocks:
        tb = b["translationBasis"]
        if tb is None:
            continue
        assert set(tb) == {"state", "items"}
        assert tb["state"] in ("available", "none", "not_applicable")
        assert (len(tb["items"]) >= 1) if tb["state"] == "available" else (tb["items"] == [])
        assert all("exampleSentence" not in it for it in tb["items"])


def _translate_bases(job):
    return [r["basis"] for r in _q(
        "SELECT h.payload -> 'basis' AS basis FROM task_handoff h JOIN job_async_task a ON a.id = h.task_id "
        "WHERE a.job_id = :j AND a.stage = 'translate' AND h.state = 'adopted' ORDER BY a.id", j=job)]


def _to_n5(ids, env_):
    assert ids["c"].post(f"/v1/jobs/{ids['job']}/sections/proceed").status_code == 202
    env_["q"].drain()
    assert _step(ids) == ("review", "N5")


# ── 새 번역: 공급 보존 → 응답 ─────────────────────────────────────────
def test_new_translation_records_supply_and_exposes_basis(basis_env):
    ids = _to_n3(basis_env)
    _to_n5(ids, basis_env)
    # 인계 payload basis — 모델에 넘긴 같은 공급에서 만든 블록별 용어(예문 없음)
    bases = _translate_bases(ids["job"])
    assert bases and all(b["rule"] == translation_basis.RULE and b["glossary_rules"] for b in bases)
    assert "example" not in json.dumps(bases)
    # 모델 입력은 그대로(용어 세 필드 · 예문 추가 없음)
    assert all(set(t) == {"term_ko", "term_target", "enforcement"} for _, g in basis_env["llm"].seen for t in g)
    blocks = _blocks(ids)
    _contract_shape(blocks)
    by = {b["sourceKo"]: b for b in blocks}
    # 지시(사전 순) → 강제 용어 → 참고 용어
    assert by["가짜완화 크림"]["translationBasis"] == {"state": "available", "items": [RG777, CREAM]}
    assert by["Deep Moisture Cream"]["translationBasis"] == {"state": "available", "items": [MOISTURE]}
    assert by["판독불가 문구"]["translationBasis"] == NA  # 번역 실패(모델 판독 불가)
    assert by["판독불가 문구"]["trans1"] is None
    named = {"가짜완화 크림", "Deep Moisture Cream", "판독불가 문구"}
    rest = [b for b in blocks if b["sourceKo"] not in named]
    assert rest and all(b["translationBasis"] == (NONE if b["trans1"] is not None else None) for b in rest)
    # 번역 뒤 검사 신호와 섞지 않는다 — 근거 항목은 signals 에 없다
    assert all(s.get("code") not in ("dictionary_alternative", "glossary_term") for b in blocks for s in b["signals"])


def test_basis_kept_after_edit_and_glossary_change(basis_env):
    ids = _to_n3(basis_env)
    _to_n5(ids, basis_env)
    b = _by_src(ids)["가짜완화 크림"]
    before = b["translationBasis"]
    assert before["state"] == "available"
    r = ids["c"].patch(f"/v1/jobs/{ids['job']}/blocks/{b['id']}", json={"trans1": "Seller edit", "revision": b["revision"]})
    assert r.status_code == 200 and r.json()["block"]["translationBasis"] == before  # CFM-02 응답도 같은 값
    # 번역 뒤 용어집이 바뀌어도 당시 공급(인계 basis)을 보여 준다 — 지금 용어집을 다시 읽지 않는다
    _sql("UPDATE glossary SET term_target = 'CREME' WHERE term_ko = '크림'")
    _sql("UPDATE glossary SET enforcement = 'enforced' WHERE term_ko = 'Moisture'")
    by = _by_src(ids)
    assert by["가짜완화 크림"]["translationBasis"] == before and by["가짜완화 크림"]["trans1"] == "Seller edit"
    assert by["Deep Moisture Cream"]["translationBasis"] == {"state": "available", "items": [MOISTURE]}


# ── 옛 인계(basis 없음): 고정 지문 대조 · 확인된 항목만 ───────────────────
def test_old_handoff_without_basis_returns_only_verified_items(basis_env):
    ids = _to_n3(basis_env)
    _to_n5(ids, basis_env)
    _sql("UPDATE task_handoff SET payload = payload - 'basis' WHERE task_id IN "
         "(SELECT id FROM job_async_task WHERE job_id = :j AND stage = 'translate')", j=ids["job"])
    assert all(b is None for b in _translate_bases(ids["job"]))
    # 용어집이 그대로면 선별 재계산 지문 = 고정 지문 → 그때 공급으로 확인
    by = _by_src(ids)
    _contract_shape(by.values())
    assert by["가짜완화 크림"]["translationBasis"] == {"state": "available", "items": [RG777, CREAM]}
    assert by["Deep Moisture Cream"]["translationBasis"] == {"state": "available", "items": [MOISTURE]}
    # 용어집이 바뀌면 지문이 달라 용어는 확인 불가 → 확인된 지시만(부분 표시 필드 없음) · 남는 항목이 없으면 none
    _sql("UPDATE glossary SET term_target = 'CREME' WHERE term_ko = '크림'")
    by = _by_src(ids)
    _contract_shape(by.values())
    assert by["가짜완화 크림"]["translationBasis"] == {"state": "available", "items": [RG777]}
    assert by["Deep Moisture Cream"]["translationBasis"] == NONE  # available + [] 아님
    assert by["판독불가 문구"]["translationBasis"] == NA


def test_old_handoff_blocks_fp_mismatch_does_not_link_unverified_glossary(basis_env):
    ids = _to_n3(basis_env)
    _to_n5(ids, basis_env)
    _sql("UPDATE task_handoff SET payload = payload - 'basis' WHERE task_id IN "
         "(SELECT id FROM job_async_task WHERE job_id = :j AND stage = 'translate')", j=ids["job"])
    by0 = _by_src(ids)
    assert by0["가짜완화 크림"]["translationBasis"] == {"state": "available", "items": [RG777, CREAM]}  # 지문 같음 → 재계산 확인
    # 번역 뒤 그 섹션 원본 블록 기록이 달라짐(원문 · 용어집은 그대로, 블록 지문만 다름) → 재계산 결과를 과거 공급으로 연결하지 않는다
    b = by0["가짜완화 크림"]
    _sql("UPDATE text_block SET ocr_confidence = COALESCE(ocr_confidence, 0.5) + 0.001 WHERE id = :b", b=b["id"])
    by = _by_src(ids)
    _contract_shape(by.values())
    assert by["가짜완화 크림"]["translationBasis"] == {"state": "available", "items": [RG777]}  # 지시(고정 묶음)만
    same = [s for s, v in by.items() if v["sectionId"] == b["sectionId"] and v["translationBasis"] is not None]
    assert all(CREAM not in by[s]["translationBasis"]["items"] and MOISTURE not in by[s]["translationBasis"]["items"] for s in same)
    other = [s for s, v in by.items() if v["sectionId"] != b["sectionId"]]
    assert other and all(by[s]["translationBasis"] == by0[s]["translationBasis"] for s in other)  # 다른 섹션 그대로


def test_attempt_failed_without_result_is_not_applicable(env):  # noqa: F811
    from tests.test_exec_downstream import _ConfigBrokenTranslator

    ids = _to_n3(env)
    ai_adapters.set_adapters(translator=_ConfigBrokenTranslator())
    ids["c"].post(f"/v1/jobs/{ids['job']}/sections/proceed")
    env["q"].drain()
    assert _step(ids) == ("failed", "N4")
    att = _q("SELECT a.status, a.input_manifest, h.id AS hid, h.verify_result FROM job_async_task a LEFT JOIN task_handoff h "
             "ON h.task_id = a.id AND h.state = 'adopted' WHERE a.job_id = :j AND a.stage = 'translate' AND a.is_current", j=ids["job"])
    # 전제: 시도 전체 실패 · 블록 결과 없음(채택 인계가 없거나 실패 봉투 — 채택된 블록 0 · 블록별 실패 목록 없음)
    assert att and all(a["status"] == "failed" for a in att)
    assert all(a["hid"] is None or (not (a["verify_result"] or {}).get("applied") and (a["verify_result"] or {}).get("failed") is None)
               for a in att), [(a["hid"], a["verify_result"]) for a in att]
    targets = {t["block_id"] for a in att for t in a["input_manifest"]["targets"]}
    blocks = _blocks(ids)
    _contract_shape(blocks)
    assert targets and all(b["translationBasis"] == NA for b in blocks if b["id"] in targets)  # null 아님
    assert all(b["translationBasis"] is None for b in blocks if b["id"] not in targets)  # 대상 밖은 null


def test_record_missing_is_none_and_untranslated_is_null(basis_env):
    ids = _to_n3(basis_env)
    blocks = _blocks(ids)
    assert blocks and all(b["translationBasis"] is None for b in blocks)  # 번역 전(하류 실행 없음)
    _to_n5(ids, basis_env)
    # 번역문은 있는데 식별 가능한 출처 기록이 없음(PM P6) — 완료 시도(섹션 1)의 채택 인계 기록을 지운다
    done = _q("SELECT id, unit_id FROM job_async_task WHERE job_id = :j AND stage = 'translate' AND status = 'done'", j=ids["job"])
    assert len(done) == 1
    _sql("DELETE FROM task_handoff WHERE task_id = :t", t=done[0]["id"])
    by = _by_src(ids)
    _contract_shape(by.values())
    assert by["가짜완화 크림"]["translationBasis"] == NONE  # 남은 시도 명세 · 지금 용어집으로 되살리지 않는다
    sec1 = [b for b in by.values() if b["sectionId"] == done[0]["unit_id"]]
    assert sec1 and all(b["translationBasis"] == (NONE if b["trans1"] is not None else None) for b in sec1)
    assert by["판독불가 문구"]["translationBasis"] == NA  # 다른 시도(섹션 2)는 그대로


# ── 근거 자료 오류: 블록 단위 한정 · DB 오류는 숨기지 않음 ────────────────────
def _counts(job):
    return _q("SELECT (SELECT count(*) FROM edit_signal WHERE job_id = :j) AS sig, "
              "(SELECT count(*) FROM edit_idempotency WHERE job_id = :j) AS idem, "
              "(SELECT count(*) FROM job_async_task WHERE job_id = :j) AS tasks", j=job)[0]


def test_block_data_error_limited_to_block_keeps_verified_and_patch_saves(basis_env, caplog):
    import logging

    ids = _to_n3(basis_env)
    _to_n5(ids, basis_env)
    by0 = _by_src(ids)
    bad = by0["가짜완화 크림"]
    key = f"blk_{bad['id']}"
    # 이 블록의 인계 basis 용어 항목만 해석할 수 없는 모양으로(용어 문자열 자리에 숫자)
    _sql("UPDATE task_handoff SET payload = jsonb_set(payload, ARRAY['basis','blocks',:k,'glossary'], "
         "'[{\"glossary_id\": \"1\", \"term_ko\": 1, \"term_target\": \"x\", \"enforcement\": \"enforced\"}]'::jsonb) "
         "WHERE jsonb_exists(payload #> ARRAY['basis','blocks'], :k)", k=key)
    caplog.set_level(logging.WARNING, logger="app.translation_basis")
    by = _by_src(ids)
    _contract_shape(by.values())
    assert by["가짜완화 크림"]["translationBasis"] == {"state": "available", "items": [RG777]}  # 확인된 지시는 유지
    assert all(by[s]["translationBasis"] == by0[s]["translationBasis"] for s in by if s != "가짜완화 크림")  # 다른 블록 그대로
    logs = [r.getMessage() for r in caplog.records if r.name == "app.translation_basis"]
    assert any(f"block={bad['id']}" in m and "source=glossary" in m and "kind=basis_term" in m for m in logs)
    assert not any(s in m for m in logs for s in ("가짜완화", "크림", "cream", bad["trans1"] or "\0"))  # 원문 · 번역문 없음
    # 저장은 근거 가공 오류 때문에 막히지 않는다
    before = _counts(ids["job"])
    r = ids["c"].patch(f"/v1/jobs/{ids['job']}/blocks/{bad['id']}", json={"trans1": "Seller edit", "revision": bad["revision"]},
                       headers={"Idempotency-Key": "tb-data-error-1"})
    assert r.status_code == 200
    assert r.json()["block"]["trans1"] == "Seller edit" and r.json()["block"]["revision"] == bad["revision"] + 1
    assert r.json()["block"]["translationBasis"] == {"state": "available", "items": [RG777]}
    after = _counts(ids["job"])
    assert after["sig"] == before["sig"] + 1 and after["idem"] == before["idem"] + 1


def test_db_error_is_not_hidden_and_patch_is_atomic(basis_env, monkeypatch):
    from sqlalchemy.exc import DBAPIError

    ids = _to_n3(basis_env)
    _to_n5(ids, basis_env)
    b = _by_src(ids)["가짜완화 크림"]

    def broken(db, run_id):  # 근거 조회 중 실제 DB 오류(트랜잭션 중단)
        db.execute(text("SELECT no_such_column FROM job_async_task"))

    def fails(call):
        try:
            return call().status_code >= 500
        except DBAPIError:
            return True

    url = f"/v1/jobs/{ids['job']}/blocks/{b['id']}"
    body = {"trans1": "Seller edit", "revision": b["revision"]}
    with monkeypatch.context() as mp:  # 이 구간만(픽스처의 다른 대역은 그대로 둔다)
        mp.setattr(translation_basis, "_events", broken)
        assert fails(lambda: ids["c"].get(f"/v1/jobs/{ids['job']}/blocks"))  # none 성공 응답으로 숨기지 않음
        before = _counts(ids["job"])
        assert fails(lambda: ids["c"].patch(url, json=body, headers={"Idempotency-Key": "tb-db-error-1"}))
    # 저장 전체 미반영: 번역문 · revision · 수정 기록 · 재렌더 등록 · 멱등 기록 모두 그대로
    row = _q("SELECT trans_1, revision FROM text_block WHERE id = :b", b=b["id"])[0]
    assert row["trans_1"] == b["trans1"] and row["revision"] == b["revision"]
    assert _counts(ids["job"]) == before
    r = ids["c"].patch(url, json=body, headers={"Idempotency-Key": "tb-db-error-1"})  # 같은 키 — 남은 멱등 기록이 없어 새로 저장
    assert r.status_code == 200 and r.json()["block"]["trans1"] == "Seller edit"
    assert r.json()["block"]["translationBasis"] == b["translationBasis"]


# ── 출처 추적: 부분 재시도 · N3 재진행 ──────────────────────────────────
def test_partial_retry_updates_only_retried_block(env):  # noqa: F811
    _sql("DELETE FROM glossary")
    _sql("INSERT INTO glossary (term_ko, term_target, target_lang, internal_category, enforcement) "
         "VALUES ('hydration', 'hydration', 'en', 'common', 'enforced')")
    ids = _to_n3(env)
    c = ids["c"]
    rows = _q("SELECT tb.id, tb.source_ko FROM text_block tb JOIN section s ON s.id = tb.section_id WHERE s.job_id = :j", j=ids["job"])
    target = [r for r in rows if r["source_ko"].startswith("Locks")][0]["id"]
    tr = FakeTranslator(fail_keys={f"blk_{target}"})
    ai_adapters.set_adapters(translator=tr)
    _to_n5(ids, env)
    by = {b["id"]: b for b in _blocks(ids)}
    assert by[target]["translationBasis"] == NA
    deep = next(b for b in by.values() if b["sourceKo"] == "Deep Moisture Cream")
    assert deep["translationBasis"] == NONE  # 첫 시도 공급에 걸린 용어 없음
    # 재시도 전에 용어집이 바뀐다: 재시도 시도는 새 공급으로, 보존된 블록은 첫 시도 근거 그대로
    _sql("INSERT INTO glossary (term_ko, term_target, target_lang, internal_category, enforcement) VALUES "
         "('ceramide', 'ceramide', 'en', 'common', 'reference'), ('Moisture', 'moisture', 'en', 'common', 'enforced')")
    tr.fail_keys = set()
    att = _q("SELECT id FROM job_async_task WHERE job_id = :j AND stage = 'translate' AND is_current AND status = 'failed'",
             j=ids["job"])[0]["id"]
    assert c.post(f"/v1/jobs/{ids['job']}/tasks/{att}/retry").status_code == 200
    pending = {b["id"]: b for b in _blocks(ids)}  # 재시도 채택 전: 요청만으로는 바뀌지 않음(실패 기록 → not_applicable 유지)
    assert pending[target]["translationBasis"] == NA
    assert all(pending[i]["translationBasis"] == by[i]["translationBasis"] for i in by)
    env["q"].drain()
    by2 = {b["id"]: b for b in _blocks(ids)}
    _contract_shape(by2.values())
    assert by2[target]["trans1"].startswith("EN ")
    assert by2[target]["translationBasis"] == {"state": "available", "items": [
        {"kind": "glossary_term", "termKo": "hydration", "termTarget": "hydration", "enforcement": "enforced"},
        {"kind": "glossary_term", "termKo": "ceramide", "termTarget": "ceramide", "enforcement": "reference"}]}
    assert by2[deep["id"]]["translationBasis"] == NONE  # 보존 블록 — 재시도 공급(Moisture)을 섞지 않는다
    assert all(by2[i]["translationBasis"] == by[i]["translationBasis"] for i in by if i != target)


def test_n3_reproceed_does_not_mix_previous_run(env):  # noqa: F811
    _sql("DELETE FROM glossary")
    _sql("INSERT INTO glossary (term_ko, term_target, target_lang, internal_category, enforcement) "
         "VALUES ('hydration', 'hydration', 'en', 'common', 'enforced')")
    ids = _to_n3(env)
    c = ids["c"]
    # 첫 실행: 섹션 2 라벨 실패 → N4 오류(섹션 1 은 번역까지 갔을 수 있음) → 중단 → N3
    ai_adapters.set_adapters(labeler=FakeLabeler(fail_sections={f"sec_{ids['sections'][1]}": 99}))
    c.post(f"/v1/jobs/{ids['job']}/sections/proceed")
    env["q"].drain()
    assert _step(ids) == ("failed", "N4")
    assert c.post(f"/v1/jobs/{ids['job']}/abort").json()["returnTo"] == "N3"
    ai_adapters.set_adapters(labeler=FakeLabeler())
    # 재진행 · 번역 보류: 이전 실행의 번역 · 근거를 보이지 않는다
    assert c.post(f"/v1/jobs/{ids['job']}/sections/proceed").status_code == 202
    held = [m for m in env["q"].drain(skip={"app.tasks.run_translate"}) if m[0] == "app.tasks.run_translate"]
    assert held
    assert all(b["translationBasis"] is None for b in _blocks(ids))
    env["q"].messages.extend(held)
    env["q"].drain()
    assert _step(ids) == ("review", "N5")
    locks = next(b for b in _blocks(ids) if b["sourceKo"].startswith("Locks"))
    assert locks["translationBasis"] == {"state": "available", "items": [
        {"kind": "glossary_term", "termKo": "hydration", "termTarget": "hydration", "enforcement": "enforced"}]}


# ── 계산 마지막 단계 · 응답 방어 ─────────────────────────────────────
def test_available_requires_items():
    dic = [{"kind": "dictionary_alternative", "itemKey": "RG-1", "sourceText": "a", "alternatives": ["x"], "reason": None,
            "basisArticle": None, "evidenceUrl": None}]
    assert translation_basis._state(None, None, "a", "blk_1")["state"] == "none"
    assert translation_basis._state([], [], "a", "blk_1") == {"state": "none", "items": [], "_cause": "no_items"}
    assert translation_basis._state([], None, "a", "blk_1")["state"] == "none"  # 확인된 원천이 비었고 나머지 확인 불가
    assert translation_basis._state(dic, None, "a", "blk_1")["items"] == dic  # 확인된 항목만
    dup = dic + [dict(dic[0])]
    assert translation_basis._state(dup, [], "a", "blk_1")["items"] == dic  # 완전히 같은 항목만 합친다
    other = [dict(dic[0], alternatives=["y"])]
    assert len(translation_basis._state(dic + other, [], "a", "blk_1")["items"]) == 2  # 하나라도 다르면 둘 다
    assert translation_basis.public({"state": "available", "items": [], "_cause": "x"}) == NONE
    assert translation_basis.public({"state": "not_applicable", "items": []}) == NA
    assert translation_basis.public(None) is None
