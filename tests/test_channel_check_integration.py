"""판매 사이트 채널 판정 연결 — 소비 코드 · 내부 저장 · 별도 대응표 · 공급 스위치(기본 꺼짐).

실제 PostgreSQL + 메모리 저장소 + 판정 대역(실제 AI · 모델 호출 없음). 대역 성공은 BE 저장 · 전이 검증이다.
- 스위치가 꺼져 있으면(기본) 판매 사이트를 골라도 실행 scope · manifest · 묶음에 채널이 실리지 않는다(이전과 같음).
- 판매 사이트를 고르지 않은 묶음은 채널 키가 없고 정책 규칙 · AI 묶음 · 대응표 지문이 이전과 같다.
- 스위치를 켜면(시험에서만) 고른 사이트의 채널 행이 별도 규칙 행과 함께 실린다. 사전 조회 실패 · 대응표 밖 항목은 미검사(제외 없음).
- 채택: 채널 위반 = channel_policy 판정 행 + auto_channel · 채널 판정 실패 = 판정 행 없음 + auto_channel_failed(내부 저장 ·
  공개 계약은 FE 합의 전) · 규제가 앞서면 대표 사유는 규제이고 채널 상태는 original_verdict.channel_status 에 남는다.

  $env:PIXLATE_TEST_DATABASE_URL = "postgresql+psycopg://<user>:<pw>@localhost:<port>/postgres"   # 격리 postgres:16
"""
from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app import ai_adapters, dictionary_bundle, execution
from app.manifest import fingerprint, sha256_bytes
from app.storage import MemoryStore, set_store
from pipeline.handoff import bundle as hb
from tests.exec_db import bound_app_db, fresh_database, requires_db, seed_job
from tests.exec_fakes import FakeAnalyzer, FakeJudge, QueueDispatcher, sample_source_png, seed_dictionary

pytestmark = requires_db

CHANNEL_IDS = ["CH-01", "CH-02", "CH-04", "CH-06"]


@pytest.fixture(scope="module")
def dburl():
    with fresh_database() as u:
        with bound_app_db(u):
            yield u


@pytest.fixture
def env(dburl, monkeypatch):
    from app import db as app_db

    monkeypatch.delenv("PIXLATE_CHANNEL_SUPPLY", raising=False)
    store = MemoryStore()
    set_store(store)
    q = QueueDispatcher()
    execution.set_dispatcher(q)
    judge = ChannelJudge()
    ai_adapters.reset_adapters()
    ai_adapters.set_adapters(analyzer=FakeAnalyzer(mutate=_mutate_regulatory), judge=judge)
    with app_db.engine.begin() as c:
        c.execute(text("DELETE FROM expression_dictionary_evidence"))
        c.execute(text("DELETE FROM expression_dictionary"))
    yield {"store": store, "q": q, "judge": judge, "monkeypatch": monkeypatch}
    execution.set_dispatcher(None)
    set_store(None)
    ai_adapters.reset_adapters()


def _mutate_regulatory(raw):
    raw["blocks"][1]["source_ko"] = "피부 치료 효과와 주름 개선"  # 두 번째 섹션에 규제 금지형(치료) 매칭


class ChannelJudge(FakeJudge):
    """FakeJudge(규제 · 현지) + 채널. mode[section_key] = violation(CH-01 해당 · 제외) | fail(채널 호출 실패 · 제외 권고) | clean.
    채널 상태는 받은 묶음에서 정한다: 채널 부분 없음 → None · unavailable → not_inspected · ok → mode."""

    def __init__(self):
        super().__init__()
        self.mode: dict[str, str] = {}
        self.bundles: list[dict] = []

    def judge(self, section, bundle, *, regulatory_class, target_country):
        self.bundles.append(bundle)
        out = super().judge(section, bundle, regulatory_class=regulatory_class, target_country=target_country)
        cb = bundle.get("channel")
        if cb is None:
            return out
        if cb["status"] != "ok":
            out.channel = ai_adapters.ScopeStatus(status="not_inspected", error=cb["error"])
            return out
        mode = self.mode.get(section.section_key, "clean")
        if mode == "fail":
            out.channel = ai_adapters.ScopeStatus(status="failed", error="합성: 채널 호출 시간 초과")
            return out
        out.channel = ai_adapters.ScopeStatus(status="ok")
        if mode == "violation":
            e = next(x for x in cb["entries"] if x["external_id"] == "CH-01")
            out.findings.append(ai_adapters.FindingOut(finding_key="f_ch", content_type="channel_contact_url", status="present",
                                                       evidence_block_keys=[section.blocks[0].key], evidence_source="text",
                                                       reason="연락처 안내", dictionary_refs=[e["external_id"]]))
            out.verdicts.append(ai_adapters.VerdictOut(verdict_key="v_ch", finding_key="f_ch", dictionary_ref=e["external_id"],
                                                       verdict_status="policy", bucket="exclude", finding_status="present",
                                                       problem_text="고객센터"))
        return out


def _seed_channel(conn, ids=CHANNEL_IDS, site="amazon"):
    for ext in ids:
        conn.execute(
            text(
                "INSERT INTO expression_dictionary (external_id, source_expression, variant_ko, target_country, regulatory_class, "
                "dict_type, verdict_status, source_verdict_status, reason, exclusion_context, keep_context, site_key) "
                "VALUES (:e, :s, CAST(:v AS jsonb), 'US', 'common', 'channel', 'policy', 'policy', :r, '제외 맥락', '유지 맥락', :site)"
            ),
            {"e": ext, "s": f"채널 항목 {ext}", "v": json.dumps([f"채널패턴{ext}"], ensure_ascii=False), "r": f"셀러 안내 {ext}",
             "site": site},
        )


def _job(env, *, sales_site="amazon", channel_rows=True, sources=1):
    from app import db as app_db

    with app_db.engine.begin() as c:
        seed_dictionary(c)
        if channel_rows:
            _seed_channel(c)
        ids = seed_job(c)
        if sales_site is not None:
            c.execute(text("UPDATE job SET sales_site = :s WHERE id = :j"), {"s": sales_site, "j": ids["job"]})
        data = sample_source_png()
        for i in range(sources):
            key = f"source/{ids['job']}/src{i}.png"
            env["store"].put(key, data)
            c.execute(text("INSERT INTO source_image (job_id, upload_order, file_url, width, height, sha256) "
                           "VALUES (:j, :o, :k, 600, 1000, :h)"), {"j": ids["job"], "o": i + 1, "k": key, "h": sha256_bytes(data)})
    return ids


def _client(ids):
    from app.main import app

    c = TestClient(app)
    r = c.post("/v1/auth/login", json={"email": ids["email"], "password": "x"})
    c.headers["Authorization"] = f"Bearer {r.json()['accessToken']}"
    return c


def _q(sql, **p):
    from app import db as app_db

    with app_db.engine.begin() as c:
        res = c.execute(text(sql), p)
        return [dict(r) for r in res.mappings().all()] if res.returns_rows else None


def _run_to_n3(env, ids, mode=None):
    c = _client(ids)
    assert c.post(f"/v1/jobs/{ids['job']}/analyze").status_code == 202
    env["q"].drain(limit=1)
    # 섹션 순서: 0 = 규제 매칭(「치료」)이 없는 섹션, 1 = 있는 섹션(없으면 id 순) — 정렬 순서에 기대지 않는다
    secs = sorted((r["id"] for r in _q("SELECT id FROM section WHERE job_id = :j", j=ids["job"])),
                  key=lambda s: (bool(_q("SELECT 1 FROM text_block WHERE section_id = :s AND source_ko LIKE '%치료%'", s=s)), s))
    for i, m in (mode or {}).items():
        env["judge"].mode[f"sec_{secs[i]}"] = m
    env["q"].drain()
    assert c.get(f"/v1/jobs/{ids['job']}").json()["currentStep"] == "N3"
    return c, secs


def _section(sid):
    return _q("SELECT bucket, exclusion_reason, original_verdict FROM section WHERE id = :s", s=sid)[0]


# ── 공급 스위치(기본 꺼짐) · 미선택 불변 ───────────────────────────────────────
def test_switch_off_sales_site_is_not_supplied(env):
    ids = _job(env)
    _run_to_n3(env, ids)
    run = _q("SELECT run_scope FROM job_async_task WHERE job_id = :j AND parent_task_id IS NULL AND run_kind = 'analysis'", j=ids["job"])[0]
    man = _q("SELECT input_manifest FROM job_async_task WHERE job_id = :j AND stage = 'analyze'", j=ids["job"])[0]
    assert "sales_site" not in run["run_scope"] and "sales_site" not in man["input_manifest"]
    assert all("channel" not in b for b in env["judge"].bundles)
    for sid in sorted(r["id"] for r in _q("SELECT id FROM section WHERE job_id = :j", j=ids["job"])):
        assert "channel_status" not in _section(sid)["original_verdict"]


def test_unselected_bundle_bytes_and_fingerprints_unchanged(env):
    from app import db as app_db

    with app_db.engine.begin() as c:
        seed_dictionary(c)
        _seed_channel(c)
    b = dictionary_bundle.build_bundle("US", "cosmetic")
    assert "channel" not in b
    assert b["policy_rules"] == dictionary_bundle.load_policy_rules()  # 채널 규칙 행이 섞이지 않는다
    assert b["sha256"] == fingerprint({k: v for k, v in b.items() if k != "sha256"})
    ai = dictionary_bundle.to_ai_bundle(b)
    assert "channel" not in ai and "channel_unavailable" not in ai
    assert ai["rules"] == dictionary_bundle.load_policy_rules()
    # 본 대응표 지문 · identity 는 채널 파일과 무관(채널 대응표를 빼고 읽은 값과 같다)
    tm, main = hb.load_type_map(), hb.load_type_map(channel_path=None)
    assert (tm.version, tm.sha256) == (main.version, main.sha256)
    cb = hb.check_bundle(ai, target_country="US", types=tm)
    assert cb.identity == hb.check_bundle(ai, target_country="US", types=main).identity
    assert not any(k.startswith("channel") for k in cb.identity)


def test_judge_payload_without_channel_has_no_channel_key():
    out = ai_adapters.JudgeOutcome(section_key="sec_1", regulatory=ai_adapters.ScopeStatus(status="ok"),
                                   local=ai_adapters.ScopeStatus(status="ok"), inspection={"x": 1})
    p = ai_adapters.judge_payload(out)
    assert "channel" not in p
    old_fields = set(ai_adapters.JudgeOutcome.model_fields) - {"channel"}
    assert set(p) == old_fields  # 채널 필드를 모르는 이전 소비 코드(extra=forbid)도 같은 모양을 받는다
    out.channel = ai_adapters.ScopeStatus(status="failed", error="x")
    assert ai_adapters.judge_payload(out)["channel"]["status"] == "failed"


# ── 공급(스위치 켬 — 시험만) · 묶음 ─────────────────────────────────────────
def test_supply_bundle_ok_appends_channel_rules_and_passes_ai_check(env):
    from app import db as app_db

    with app_db.engine.begin() as c:
        seed_dictionary(c)
        _seed_channel(c)
        _seed_channel(c, ids=["CH-77"], site="other_site")  # 다른 사이트 행은 싣지 않는다
    b = dictionary_bundle.build_bundle("US", "cosmetic", sales_site="amazon")
    assert b["channel"]["status"] == "ok" and b["channel"]["site_key"] == "amazon"
    assert [e["external_id"] for e in b["channel"]["entries"]] == CHANNEL_IDS
    base = dictionary_bundle.load_policy_rules()
    assert b["policy_rules"]["verdict_map"] == base["verdict_map"] + hb.load_channel_policy_rules()
    assert b["policy_rules_sha256"] == fingerprint(b["policy_rules"]) and b["policy_rules"]["rules_version"] == base["rules_version"]
    ai = dictionary_bundle.to_ai_bundle(b)
    assert ai["channel"]["site_key"] == "amazon" and len(ai["channel"]["entries"]) == 4 and "channel_unavailable" not in ai
    cb = hb.check_bundle(ai, target_country="US")  # 운영 대응표(별도 채널 파일)로 AI 검사 통과
    assert cb.identity["channel_site_key"] == "amazon" and cb.identity["channel_type_map_sha256"] == hb.load_type_map().channel_sha256


@pytest.mark.parametrize("case", ["no_rows", "unknown_item", "missing_field"])
def test_supply_bundle_unavailable_keeps_base_rules(env, case):
    from app import db as app_db

    with app_db.engine.begin() as c:
        seed_dictionary(c)
        if case == "unknown_item":
            _seed_channel(c, ids=["CH-01", "CH-99"])
        elif case == "missing_field":
            _seed_channel(c)
            c.execute(text("UPDATE expression_dictionary SET keep_context = NULL WHERE external_id = 'CH-02'"))
    b = dictionary_bundle.build_bundle("US", "cosmetic", sales_site="amazon")
    assert b["channel"]["status"] == "unavailable" and b["channel"]["entries"] == [] and b["channel"]["error"]
    assert b["policy_rules"] == dictionary_bundle.load_policy_rules()
    ai = dictionary_bundle.to_ai_bundle(b)
    assert "channel" not in ai and ai["channel_unavailable"]["reason"] == b["channel"]["error"]
    hb.check_bundle(ai, target_country="US")


# ── 채택 · 내부 저장(스위치 켬 — 시험만) ────────────────────────────────────
def test_supply_on_pins_sales_site_and_adopts_channel_results(env):
    env["monkeypatch"].setenv("PIXLATE_CHANNEL_SUPPLY", "1")
    ids = _job(env, sources=1)
    c, secs = _run_to_n3(env, ids, mode={0: "violation", 1: "fail"})
    run = _q("SELECT run_scope FROM job_async_task WHERE job_id = :j AND parent_task_id IS NULL AND run_kind = 'analysis'", j=ids["job"])[0]
    assert run["run_scope"]["sales_site"] == "amazon"
    # 섹션 0: 채널 위반 → channel_policy 판정 행 + auto_channel
    s0 = _section(secs[0])
    assert (s0["bucket"], s0["exclusion_reason"]) == ("exclude", "auto_channel") and s0["original_verdict"]["channel_status"] == "ok"
    vt = _q("SELECT verdict_type, verdict_status FROM section_verdict WHERE section_id = :s", s=secs[0])
    assert {"verdict_type": "channel_policy", "verdict_status": "policy"} in vt
    det = c.get(f"/v1/jobs/{ids['job']}/sections/{secs[0]}").json()
    assert any(v["verdictType"] == "channel_policy" for v in det["verdicts"])
    # 섹션 1: 규제 위반 + 채널 판정 실패 → 대표 사유 규제, 채널 실패는 original_verdict 에 보존 · 채널 판정 행 없음(가짜 위반 행 없음)
    s1 = _section(secs[1])
    assert s1["exclusion_reason"] == "auto_regulatory" and s1["original_verdict"]["channel_status"] == "failed"
    assert not [r for r in _q("SELECT verdict_type FROM section_verdict WHERE section_id = :s", s=secs[1])
                if r["verdict_type"] == "channel_policy"]
    audit = _q("SELECT detail FROM audit_log WHERE action_type = 'analysis_result_adopted' AND target_id = :s", s=secs[1])[0]["detail"]
    assert audit["inspection"]["channel"]["status"] == "failed" and audit["inspection"]["channel_site_key"] == "amazon"


def test_supply_on_channel_failure_alone_is_auto_channel_failed(env):
    env["monkeypatch"].setenv("PIXLATE_CHANNEL_SUPPLY", "1")
    ai_adapters.set_adapters(analyzer=FakeAnalyzer())  # 규제 매칭 없는 원문
    ids = _job(env)
    c, secs = _run_to_n3(env, ids, mode={0: "fail"})
    s0 = _section(secs[0])
    assert (s0["bucket"], s0["exclusion_reason"]) == ("exclude", "auto_channel_failed")
    assert s0["original_verdict"]["channel_status"] == "failed"
    assert not _q("SELECT 1 FROM section_verdict WHERE section_id = :s AND verdict_type = 'channel_policy'", s=secs[0])
    # 자동 제외라 되살리기 = restored_by_user
    rev = c.get(f"/v1/jobs/{ids['job']}/sections/{secs[0]}").json()["revision"]
    r = c.patch(f"/v1/jobs/{ids['job']}/sections/{secs[0]}", json={"action": "restore", "revision": rev})
    assert r.status_code == 200, r.text
    assert r.json()["exclusionReason"] == "restored_by_user"


def test_supply_on_channel_dictionary_unavailable_does_not_exclude(env):
    env["monkeypatch"].setenv("PIXLATE_CHANNEL_SUPPLY", "1")
    ai_adapters.set_adapters(analyzer=FakeAnalyzer())
    ids = _job(env, channel_rows=False)  # 고른 사이트의 채널 행 없음 → 검사 불가
    _, secs = _run_to_n3(env, ids)
    s0 = _section(secs[0])
    assert s0["exclusion_reason"] is None and s0["bucket"] == "include"
    assert s0["original_verdict"]["channel_status"] == "not_inspected"


def test_supply_on_unselected_job_has_no_channel(env):
    env["monkeypatch"].setenv("PIXLATE_CHANNEL_SUPPLY", "1")
    ids = _job(env, sales_site=None)
    _run_to_n3(env, ids)
    assert all("channel" not in b for b in env["judge"].bundles)
    run = _q("SELECT run_scope FROM job_async_task WHERE job_id = :j AND parent_task_id IS NULL AND run_kind = 'analysis'", j=ids["job"])[0]
    assert "sales_site" not in run["run_scope"]


def test_channel_result_mismatching_bundle_is_rejected(env):
    """채널 부분이 없는 묶음에 채널 결과가 오면 채택하지 않는다(입력과 결과 일치)."""
    class Stray(ChannelJudge):
        def judge(self, section, bundle, **kw):
            out = super().judge(section, bundle, **kw)
            out.channel = ai_adapters.ScopeStatus(status="ok")
            return out

    ai_adapters.set_adapters(judge=Stray())
    ids = _job(env, sales_site=None)
    c = _client(ids)
    c.post(f"/v1/jobs/{ids['job']}/analyze")
    env["q"].drain()
    sec = _q("SELECT original_verdict FROM section WHERE job_id = :j ORDER BY id", j=ids["job"])
    assert all(s["original_verdict"] is None for s in sec)  # 저장 안 됨(채택 거절)
