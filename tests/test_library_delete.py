"""LIB-02 보관함 카드 삭제(DELETE /v1/library/{jobId}) — 실제 PostgreSQL + 메모리 저장소.

PM 12-02 · A 결정 12-02: 대상 = 보관함 완료 카드. 결과물 파일과 그 참조만 정리(K1) · 작업 행 · done 유지 · 사유 'deleted' 기록 ·
복원 없음 · 삭제한 작업은 /jobs/{id} 아래 모두 404 · 본인 기삭제 카드 재요청 204 · 대상 아님 404 ·
H0 · 브랜드 집계에서 제외 · 저장소 정리 실패분은 복구 점검이 감시 기간 안에 다시 지움 · 다른 작업 · 브랜드 로고 참조 키는 보호.
흐름 도우미(분석 · 번역 · 렌더 대역)는 test_job_state_timers 를 그대로 쓴다.
"""
from __future__ import annotations

import threading

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from tests.exec_db import requires_db, seed_job
from tests.test_job_state_timers import _new_job, _q, _state, _to_n5, dburl, env  # noqa: F401

pytestmark = requires_db


@pytest.fixture
def up(env, monkeypatch):
    """내보내기 업로드를 메모리 저장소로(실제 S3 차단 — test_first_download_complete 와 같은 대역)."""
    from app import s3

    monkeypatch.setattr(s3, "upload_fileobj", lambda f, key, content_type=None: env["store"].put(key, f.read()) or key)


def _card(env):
    """보관함 완료 카드 1장: N5 → 확정 → 최종 렌더 → 저장 → 내보내기(csv + images). 파일이 저장소에 있다."""
    ids = _to_n5(env)
    c, job = ids["c"], ids["job"]
    assert c.post(f"/v1/jobs/{job}/confirm", json={"acknowledgedWarnings": []}).status_code == 200
    env["q"].drain()
    assert _state(ids) == ("review", "N6", "awaiting_save")
    assert c.post(f"/v1/jobs/{job}/save").status_code == 200
    r = c.post(f"/v1/jobs/{job}/export", json={"components": ["content.csv", "images"]})
    assert r.status_code == 201, r.text
    ids["artifact"] = r.json()["artifactId"]
    assert _state(ids)[:2] == ("done", "N6")
    return ids


def _keys(env, job):
    from app.flows.cancel import job_prefixes

    return [k for k in env["store"].objects if any(k.startswith(p) for p in job_prefixes(job))]


def _row(job):
    return _q("SELECT status, current_step, is_saved, saved_at, product_name, content_removed_reason, content_removed_at, "
              "content_purge_keys, content_purged_at, last_changed_at, last_activity_at FROM job WHERE id = :j", j=job)[0]


def _count(table, job):
    return _q(f"SELECT count(*) AS n FROM {table} WHERE job_id = :j", j=job)[0]["n"]


def _client(email):
    from app.main import app

    cl = TestClient(app)
    tok = cl.post("/v1/auth/login", json={"email": email, "password": "x"}).json()["accessToken"]
    cl.headers["Authorization"] = f"Bearer {tok}"
    return cl


# ── V1 본인 카드 삭제 · 행 · done · 사유 보존 · K1 ──────────────────────────────────────────────
def test_delete_own_card_keeps_row_and_done(env, up):
    ids = _card(env)
    c, job = ids["c"], ids["job"]
    before = _row(job)
    assert _keys(env, job)  # 원본 · 결과물 · 내보내기 파일이 있다
    assert any(x["jobId"] == job for x in c.get("/v1/library").json())
    blocks_before = _q("SELECT count(*) AS n FROM text_block tb JOIN section s ON s.id = tb.section_id WHERE s.job_id = :j", j=job)[0]["n"]

    r = c.delete(f"/v1/library/{job}")
    assert r.status_code == 204 and r.content == b""

    after = _row(job)
    assert (after["status"], after["current_step"], after["is_saved"], after["saved_at"]) == ("done", "N6", True, before["saved_at"])
    assert after["product_name"] == before["product_name"] and after["product_name"]
    assert after["content_removed_reason"] == "deleted" and after["content_removed_at"] is not None
    assert after["content_purged_at"] is not None and after["content_purge_keys"] is None  # 정리 완료 기록
    assert (after["last_changed_at"], after["last_activity_at"]) == (before["last_changed_at"], before["last_activity_at"])
    assert not any(x["jobId"] == job for x in c.get("/v1/library").json())
    # 파일 · 참조 정리(K1) — 텍스트(섹션 · 블록)는 남고 섹션 이미지 키는 비었다
    assert _keys(env, job) == []
    for t in ("source_image", "deliverable", "export_artifact", "task_handoff", "task_artifact"):
        assert _count(t, job) == 0, t
    assert _count("section", job) > 0
    assert _q("SELECT count(*) AS n FROM section WHERE job_id = :j AND (image_key IS NOT NULL OR inpaint_image_url IS NOT NULL "
              "OR mask_image_url IS NOT NULL OR render_image_key IS NOT NULL)", j=job)[0]["n"] == 0
    assert _q("SELECT count(*) AS n FROM text_block tb JOIN section s ON s.id = tb.section_id WHERE s.job_id = :j", j=job)[0]["n"] == blocks_before
    ev = _q("SELECT payload FROM event_log WHERE job_id = :j AND event_type = 'library_card_deleted'", j=job)
    au = _q("SELECT actor_type, actor_id, detail FROM audit_log WHERE action_type = 'job_content_deleted' AND target_id = :j", j=job)
    assert [e["payload"] for e in ev] == [{"reason": "deleted"}]
    assert [(a["actor_type"], a["detail"]) for a in au] == [("seller", {"reason": "deleted"})]


# ── V2 거절 ─────────────────────────────────────────────────────────────────────────────────────
def test_reject_not_a_card(env, up):
    a = _card(env)
    b = _new_job(env)  # 다른 셀러 · 저장 안 한 N1 작업
    assert b["c"].delete(f"/v1/library/{a['job']}").status_code == 404  # 남의 카드
    assert a["c"].delete("/v1/library/999999999").status_code == 404  # 없는 작업
    assert b["c"].delete(f"/v1/library/{b['job']}").status_code == 404  # 본인 작업이지만 보관함 카드 아님(저장 안 함)
    _q("UPDATE job SET is_saved = true, saved_at = now() WHERE id = :j", j=b["job"])  # 저장 표시만 있고 완료 아님
    assert b["c"].delete(f"/v1/library/{b['job']}").status_code == 404
    _q("UPDATE job SET status = 'cancelled' WHERE id = :j", j=a["job"])  # 저장 뒤 취소된 작업 — 카드 아님
    assert a["c"].delete(f"/v1/library/{a['job']}").status_code == 404
    assert not any(x["jobId"] == a["job"] for x in a["c"].get("/v1/library").json())  # 보관함에도 안 보인다(공통 카드 조건)
    assert a["c"].delete("/v1/library/abc").status_code == 422
    from app.main import app

    assert TestClient(app).delete(f"/v1/library/{a['job']}").status_code == 401
    for j in (a["job"], b["job"]):
        assert _row(j)["content_removed_reason"] is None


# ── V3 중복 · 동시 · 응답 유실 뒤 재요청 ──────────────────────────────────────────────────────────
def test_repeat_and_concurrent_delete(env, up):
    ids = _card(env)
    job = ids["job"]
    email = _q("SELECT s.email FROM seller s JOIN job j ON j.seller_id = s.id WHERE j.id = :j", j=job)[0]["email"]
    clients = [_client(email), _client(email)]
    codes: list[int] = []
    barrier = threading.Barrier(2)

    def go(cl):
        barrier.wait()
        codes.append(cl.delete(f"/v1/library/{job}").status_code)

    ts = [threading.Thread(target=go, args=(cl,)) for cl in clients]
    for t in ts:
        t.start()
    for t in ts:
        t.join(30)
    assert sorted(codes) == [204, 204]
    first_at = _row(job)["content_removed_at"]
    assert ids["c"].delete(f"/v1/library/{job}").status_code == 204  # 응답 유실 뒤 재요청 — 이미 삭제된 본인 카드
    assert _row(job)["content_removed_at"] == first_at  # 사유 · 시각 그대로
    assert len(_q("SELECT 1 FROM event_log WHERE job_id = :j AND event_type = 'library_card_deleted'", j=job)) == 1
    assert len(_q("SELECT 1 FROM audit_log WHERE action_type = 'job_content_deleted' AND target_id = :j", j=job)) == 1
    other = _new_job(env)
    assert other["c"].delete(f"/v1/library/{job}").status_code == 404  # 남의 기삭제 카드는 204 예외가 아니다


# ── V6 삭제 뒤 차단 — /jobs/{id} 아래 모두 404(없는 작업) ─────────────────────────────────────────
def test_paths_blocked_after_delete(env, up):
    ids = _card(env)
    c, job, art = ids["c"], ids["job"], ids["artifact"]
    assert c.delete(f"/v1/library/{job}").status_code == 204
    calls = [
        ("get", f"/v1/jobs/{job}", None), ("get", f"/v1/jobs/{job}/tasks", None), ("get", f"/v1/jobs/{job}/blocks", None),
        ("get", f"/v1/jobs/{job}/preview", None), ("get", f"/v1/jobs/{job}/sections", None),
        ("get", f"/v1/jobs/{job}/source-images", None), ("get", f"/v1/jobs/{job}/deliverables", None),
        ("get", f"/v1/jobs/{job}/validation", None), ("get", f"/v1/jobs/{job}/exports/{art}/download", None),
        ("post", f"/v1/jobs/{job}/exports/{art}/download", None), ("get", f"/v1/jobs/{job}/export/download?artifactType=zip", None),
        ("post", f"/v1/jobs/{job}/export", {"components": ["content.csv"]}), ("post", f"/v1/jobs/{job}/render", None),
        ("post", f"/v1/jobs/{job}/save", None), ("post", f"/v1/jobs/{job}/abort", None), ("post", f"/v1/jobs/{job}/analyze", None),
        ("post", f"/v1/jobs/{job}/resume", None), ("patch", f"/v1/jobs/{job}", {"productName": "x"}),
        ("patch", f"/v1/jobs/{job}/source-images/reorder", {"order": []}), ("delete", f"/v1/jobs/{job}", None),
    ]
    for method, url, body in calls:
        r = getattr(c, method)(url, json=body) if body is not None else getattr(c, method)(url)
        assert r.status_code == 404, (method, url, r.status_code, r.text)
    r = c.post(f"/v1/jobs/{job}/source-images", files={"files": ("a.png", b"\x89PNG", "image/png")})
    assert r.status_code == 404, r.text
    row = _row(job)
    assert (row["status"], row["is_saved"], row["content_removed_reason"]) == ("done", True, "deleted")  # 취소 · 재저장이 상태를 바꾸지 않음
    assert _keys(env, job) == [] and _count("export_artifact", job) == 0  # 새 파일 · 산출물 없음
    assert not any(x["jobId"] == job for x in c.get("/v1/library").json())  # 재저장으로 카드가 되살아나지 않음


# ── V5 저장소 정리 실패 → 복구 점검 재개(접두사 밖 옛 키 포함) · 감시 기간 ──────────────────────────────
def test_purge_failure_resumed_by_recovery(env, up, monkeypatch):
    from app import recovery

    ids = _card(env)
    job = ids["job"]
    store = env["store"]
    store.put("legacy/old-a.png", b"x")  # 접두사 밖 옛 키 — 이 작업 참조 행에만 있음
    _q("INSERT INTO source_image (job_id, upload_order, file_url, width, height) VALUES (:j, 97, 'legacy/old-a.png', 1, 1)", j=job)
    real_prefix, real_delete = store.delete_prefix, store.delete
    monkeypatch.setattr(store, "delete_prefix",
                        lambda p, keep=frozenset(): (_ for _ in ()).throw(RuntimeError("down")) if p.startswith("export/") else real_prefix(p, keep))
    monkeypatch.setattr(store, "delete", lambda k: (_ for _ in ()).throw(RuntimeError("down")) if k.startswith("legacy/") else real_delete(k))
    assert ids["c"].delete(f"/v1/library/{job}").status_code == 204  # 정리 실패해도 삭제 상태는 기록됐다
    row = _row(job)
    assert row["content_removed_reason"] == "deleted" and row["content_purged_at"] is None  # 미완료로 남음
    assert row["content_purge_keys"] == ["legacy/old-a.png"]  # 참조 행은 지워졌지만 재개 근거로 남았다
    assert _count("source_image", job) == 0
    left = _keys(env, job)
    assert left and all(k.startswith(f"export/{job}/") for k in left) and "legacy/old-a.png" in store.objects
    monkeypatch.setattr(store, "delete_prefix", real_prefix)
    monkeypatch.setattr(store, "delete", real_delete)
    stats = {"purged_jobs": 0, "purge_failed_jobs": 0}
    recovery._purge_archived(stats)
    assert _keys(env, job) == [] and "legacy/old-a.png" not in store.objects and stats["purged_jobs"] >= 1
    row = _row(job)
    assert row["content_purged_at"] is not None and row["content_purge_keys"] is None
    # 완료 뒤에는 다시 보지 않는다 · 감시 기간 밖이면 다시 지우지 않는다
    store.put(f"export/{job}/late.bin", b"x")
    recovery._purge_archived({"purged_jobs": 0, "purge_failed_jobs": 0})
    assert _keys(env, job) == [f"export/{job}/late.bin"]
    _q("UPDATE job SET content_purged_at = NULL, content_removed_at = now() - interval '72 hours' WHERE id = :j", j=job)
    monkeypatch.setenv("PIXLATE_PURGE_WINDOW_H", "24")
    recovery._purge_archived({"purged_jobs": 0, "purge_failed_jobs": 0})
    assert _keys(env, job) == [f"export/{job}/late.bin"]


def test_crash_after_commit_resumed_by_recovery(env, up, monkeypatch):
    """DB 커밋 뒤 저장소 정리 전에 프로세스가 멈춘 경우 — 기록만으로 복구 점검이 접두사 밖 옛 키까지 정리한다."""
    from app import recovery
    from app.flows import library_delete

    ids = _card(env)
    job = ids["job"]
    store = env["store"]
    store.put("legacy/old-b.png", b"x")
    _q("INSERT INTO source_image (job_id, upload_order, file_url, width, height) VALUES (:j, 97, 'legacy/old-b.png', 1, 1)", j=job)
    monkeypatch.setattr(library_delete, "resume_purge", lambda db, j: None)  # 커밋 뒤 정리를 하지 못하고 멈춤
    assert ids["c"].delete(f"/v1/library/{job}").status_code == 204
    assert _keys(env, job) and "legacy/old-b.png" in store.objects  # 아무것도 지워지지 않았다
    row = _row(job)
    assert row["content_purged_at"] is None and row["content_purge_keys"] == ["legacy/old-b.png"]
    monkeypatch.undo()
    recovery._purge_archived({"purged_jobs": 0, "purge_failed_jobs": 0})
    assert _keys(env, job) == [] and "legacy/old-b.png" not in store.objects
    assert _row(job)["content_purged_at"] is not None


# ── 키 범위 — 접두사 밖 소유 키는 지우고, 다른 작업 · 브랜드 로고가 참조하는 그 파일만 남긴다(같은 접두사 나머지는 지움) ───
def test_key_scope_owned_outside_prefix_and_protected(env, up):
    a = _card(env)
    b = _new_job(env)  # 다른 작업
    store = env["store"]
    job = a["job"]
    # 접두사 밖이지만 이 작업 참조 행에만 있는 레거시 키 → 지운다
    store.put("legacy/own.png", b"x")
    _q("INSERT INTO source_image (job_id, upload_order, file_url, width, height) VALUES (:j, 99, 'legacy/own.png', 1, 1)", j=job)
    # 접두사 밖 키를 다른 작업도 참조 → 남긴다
    store.put("legacy/shared.png", b"x")
    _q("INSERT INTO source_image (job_id, upload_order, file_url, width, height) VALUES (:j, 98, 'legacy/shared.png', 1, 1)", j=job)
    _q("INSERT INTO source_image (job_id, upload_order, file_url, width, height) VALUES (:j, 98, 'legacy/shared.png', 1, 1)", j=b["job"])
    # 이 작업 내보내기 접두사 아래 키 하나를 브랜드 로고가 참조 → 그 파일만 남고 같은 접두사의 나머지는 지운다
    exports = [k for k in store.objects if k.startswith(f"export/{job}/")]
    assert len(exports) >= 2
    exp = exports[0]
    _q("INSERT INTO brand_logo (brand_id, logo_key, format, order_no) VALUES ((SELECT brand_id FROM job WHERE id = :j), :k, 'png', 1)",
       j=job, k=exp)
    other_files = [k for k in store.objects if k.startswith(f"source/{b['job']}/")]
    assert other_files

    assert a["c"].delete(f"/v1/library/{job}").status_code == 204
    assert "legacy/own.png" not in store.objects
    assert "legacy/shared.png" in store.objects
    assert _keys(env, job) == [exp]  # 공유 파일 하나만 남고 같은 접두사의 비공유 파일 · 다른 접두사는 지워졌다
    assert all(k not in store.objects for k in exports[1:])
    assert all(k in store.objects for k in other_files)  # 다른 작업 파일은 그대로
    detail = _q("SELECT detail FROM audit_log WHERE action_type = 'job_content_deleted' AND target_id = :j", j=job)[0]["detail"]
    assert detail == {"reason": "deleted", "protected_keys": 2}  # 개수만(키 값 없음)
    row = _row(job)
    assert row["content_purged_at"] is None  # 보호로 남긴 파일이 있으면 정리 완료로 세지 않는다
    assert row["content_purge_keys"] == ["legacy/shared.png"]


# ── 내보내기가 잠금을 잡은 동안 삭제 요청 → 최종적으로 파일 · 카드가 되살아나지 않는다 ─────────────────────
def test_delete_waits_for_export_holding_lock(env, up, monkeypatch):
    import time

    from app import s3

    ids = _card(env)
    job = ids["job"]
    email = _q("SELECT s.email FROM seller s JOIN job j ON j.seller_id = s.id WHERE j.id = :j", j=job)[0]["email"]
    started, release = threading.Event(), threading.Event()
    store = env["store"]

    def slow_upload(f, key, content_type=None):  # 내보내기가 작업 행을 잠근 채 업로드 중
        started.set()
        release.wait(30)
        store.put(key, f.read())
        return key

    monkeypatch.setattr(s3, "upload_fileobj", slow_upload)
    out: dict[str, int] = {}

    def do_export():
        out["export"] = _client(email).post(f"/v1/jobs/{job}/export", json={"components": ["content.csv"]}).status_code

    def do_delete():
        out["delete"] = _client(email).delete(f"/v1/library/{job}").status_code

    t1 = threading.Thread(target=do_export)
    t1.start()
    assert started.wait(30)
    t2 = threading.Thread(target=do_delete)
    t2.start()
    time.sleep(1.0)
    assert "delete" not in out  # 삭제는 내보내기가 잡은 작업 행 잠금을 기다린다
    release.set()
    t1.join(60)
    t2.join(60)
    assert out == {"export": 201, "delete": 204}
    assert _count("export_artifact", job) == 0  # 내보내기가 먼저 커밋한 새 산출물 행도 삭제가 정리했다
    assert _keys(env, job) == []  # 새로 올린 내보내기 파일까지 남지 않음
    assert _row(job)["content_purged_at"] is not None
    c = ids["c"]
    assert not any(x["jobId"] == job for x in c.get("/v1/library").json())
    assert c.post(f"/v1/jobs/{job}/export", json={"components": ["content.csv"]}).status_code == 404  # 이후 다시 만들지 못함
    assert c.post(f"/v1/jobs/{job}/save").status_code == 404
    assert _keys(env, job) == [] and not any(x["jobId"] == job for x in c.get("/v1/library").json())


# ── V7 진행 중 재렌더 + 삭제 → 실행 중단 · 늦은 결과 거절 ──────────────────────────────────────────
def test_delete_during_rerender_rejects_late_result(env, up):
    from app import recovery

    ids = _card(env)
    c, job = ids["c"], ids["job"]
    assert c.post(f"/v1/jobs/{job}/render").status_code == 202  # 완료 카드 재렌더(done 허용) — 대기열에 있음
    assert c.delete(f"/v1/library/{job}").status_code == 204
    env["q"].drain()  # 늦게 도는 렌더
    assert _count("deliverable", job) == 0  # 늦은 결과가 결과물 행을 되살리지 않음
    assert _row(job)["status"] == "done" and _row(job)["content_removed_reason"] == "deleted"
    recovery._purge_archived({"purged_jobs": 0, "purge_failed_jobs": 0})
    assert _keys(env, job) == []  # 늦게 올라온 파일이 있어도 감시 기간 안에 다시 지운다


# ── V8 H0 · 브랜드 집계 ─────────────────────────────────────────────────────────────────────────
def test_h0_and_brand_order_exclude_deleted(env, up):
    a = _card(env)
    c, job = a["c"], a["job"]
    brand = _q("SELECT brand_id FROM job WHERE id = :j", j=job)[0]["brand_id"]
    seller = _q("SELECT seller_id FROM job WHERE id = :j", j=job)[0]["seller_id"]
    # 같은 브랜드의 옛 작업(저장 안 함) · 다른 브랜드 두 개(작업 있음 · 없음)
    other_b = _q("INSERT INTO brand (seller_id, name_ko, name_en) VALUES (:s, '비', 'Beta') RETURNING id", s=seller)[0]["id"]
    empty_b = _q("INSERT INTO brand (seller_id, name_ko, name_en) VALUES (:s, '씨', 'Gamma') RETURNING id", s=seller)[0]["id"]
    old = _q("INSERT INTO job (seller_id, brand_id, product_name, status, created_at, last_changed_at) VALUES "
             "(:s, :b, '옛', 'draft', '2026-10-01T00:00:00Z', NULL) RETURNING id", s=seller, b=brand)[0]["id"]
    ob = _q("INSERT INTO job (seller_id, brand_id, product_name, status, last_changed_at) VALUES "
            "(:s, :b, '비', 'draft', '2026-11-15T00:00:00Z') RETURNING id", s=seller, b=other_b)[0]["id"]
    assert job in [i["jobId"] for i in c.get("/v1/jobs").json()["items"]]
    assert [b["id"] for b in c.get("/v1/brands").json()][0] == brand  # 카드 작업이 가장 최근

    assert c.delete(f"/v1/library/{job}").status_code == 204
    items = [i["jobId"] for i in c.get("/v1/jobs").json()["items"]]
    assert job not in items and old in items and ob in items  # 삭제만 빠지고 저장 안 한 작업은 남는다
    brands = {b["id"]: b for b in c.get("/v1/brands").json()}
    assert brands[brand]["lastJobChangedAt"].startswith("2026-10-01T00:00:00")  # 남은 옛 작업(생성 시각)으로 다시 계산
    assert [b["id"] for b in c.get("/v1/brands").json()] == [other_b, brand, empty_b]  # 삭제가 브랜드를 올리지 않음
    _q("DELETE FROM job WHERE id = :j", j=old)
    order = c.get("/v1/brands").json()
    assert {b["id"]: b["lastJobChangedAt"] for b in order}[brand] is None  # 삭제 작업만 남음 = 작업 없는 브랜드
    assert [b["id"] for b in order] == [other_b] + sorted([brand, empty_b])  # 맨 뒤 등록순


# ── V10 여러 카드 · 일부 실패 ─────────────────────────────────────────────────────────────────────
def test_multi_card_partial_failure(env, up):
    a1 = _card(env)
    email = _q("SELECT s.email FROM seller s JOIN job j ON j.seller_id = s.id WHERE j.id = :j", j=a1["job"])[0]["email"]
    other = _card(env)  # 다른 셀러의 카드(FE 목록이 낡아 섞인 경우를 흉내)
    c = _client(email)
    results = {j: c.delete(f"/v1/library/{j}").status_code for j in (a1["job"], other["job"])}
    assert results == {a1["job"]: 204, other["job"]: 404}
    assert _row(other["job"])["content_removed_reason"] is None  # 실패한 쪽은 그대로
    assert c.delete(f"/v1/library/{a1['job']}").status_code == 204  # 다시 시도해도 안전


# ── V5 A+ 결과 판 삭제(최종 0021 통합 · A 결정 12-02 · 사용자 확정 12-02) ───────────────────────────────
def _aplus(job_id, text_value):
    """A+ 결과 판 1개 · 모듈 2개(하나는 제외 bucket) · 텍스트 슬롯 3개(셀러 문구)."""
    rid = _q("INSERT INTO aplus_result (job_id) VALUES (:j) RETURNING id", j=job_id)[0]["id"]
    slots = []
    for pos, bucket in ((1, "include"), (2, "exclude")):
        mid = _q("INSERT INTO aplus_module (result_id, position, state, template, layout, mode, mirror, bucket, revision) "
                 "VALUES (:r, :p, 't-state', '1A', 'default', NULL, false, :b, 1) RETURNING id", r=rid, p=pos, b=bucket)[0]["id"]
        for i in range(1 if pos == 2 else 2):
            slots.append(_q("INSERT INTO aplus_text_slot (module_id, field, item_index, field_path, text, text_origin, revision, edited) "
                            "VALUES (:m, 'headline', :i, :p, :t, 't-origin', 2, true) RETURNING id",
                            m=mid, i=i, p=f"headline[{i}]", t=text_value)[0]["id"])
    return rid, slots


def _aplus_rows(job_id):
    return _q("SELECT (SELECT count(*) FROM aplus_result WHERE job_id = :j) AS r, "
              "(SELECT count(*) FROM aplus_module m JOIN aplus_result r ON r.id = m.result_id WHERE r.job_id = :j) AS m, "
              "(SELECT count(*) FROM aplus_text_slot t JOIN aplus_module m ON m.id = t.module_id "
              " JOIN aplus_result r ON r.id = m.result_id WHERE r.job_id = :j) AS s", j=job_id)[0]


def test_delete_removes_aplus_result_only_for_that_job(env, up):
    """(a) 그 작업의 A+ 결과 판 · 모듈 · 텍스트 슬롯 0건 (b) 작업 행 · done 유지 (c) 다른 작업의 A+ 는 그대로
    (d) A+ 표에 파일 키 열이 없다(0021) — 파일 키 수집 대상이 생기면 이 시험이 먼저 깨져 참조 행 삭제 전 수집을 넣게 한다."""
    mine, other = _card(env), _card(env)
    _, my_slots = _aplus(mine["job"], "my seller text")
    other_rid, other_slots = _aplus(other["job"], "other seller text")
    assert (_aplus_rows(mine["job"])["r"], _aplus_rows(mine["job"])["m"], _aplus_rows(mine["job"])["s"]) == (1, 2, 3)
    other_before = _q("SELECT t.id, t.text, t.revision, m.bucket, m.revision AS mrev FROM aplus_text_slot t "
                      "JOIN aplus_module m ON m.id = t.module_id WHERE m.result_id = :r ORDER BY t.id", r=other_rid)
    assert mine["c"].get(f"/v1/jobs/{mine['job']}/aplus").status_code != 404  # 삭제 전에는 A+ 경로가 있다

    assert mine["c"].delete(f"/v1/library/{mine['job']}").status_code == 204

    # (a)
    assert _aplus_rows(mine["job"]) == {"r": 0, "m": 0, "s": 0}
    assert _q("SELECT count(*) AS n FROM aplus_text_slot WHERE id = ANY(:ids)", ids=my_slots)[0]["n"] == 0
    # (b)
    row = _row(mine["job"])
    assert (row["status"], row["current_step"], row["is_saved"]) == ("done", "N6", True)
    assert row["content_removed_reason"] == "deleted" and row["content_purged_at"] is not None
    assert row["content_purge_keys"] is None
    # (c)
    assert _aplus_rows(other["job"]) == {"r": 1, "m": 2, "s": 3}
    assert _q("SELECT t.id, t.text, t.revision, m.bucket, m.revision AS mrev FROM aplus_text_slot t "
              "JOIN aplus_module m ON m.id = t.module_id WHERE m.result_id = :r ORDER BY t.id", r=other_rid) == other_before
    assert _row(other["job"])["content_removed_reason"] is None
    # 삭제한 작업의 A+ 경로는 없는 작업(404) — 다른 접근 경로 404 계약
    assert mine["c"].get(f"/v1/jobs/{mine['job']}/aplus").status_code == 404
    assert mine["c"].patch(f"/v1/jobs/{mine['job']}/aplus/text-slots/{my_slots[0]}",
                           json={"revision": 2, "text": "x"}).status_code == 404
    # (d)
    cols = _q("SELECT table_name, column_name FROM information_schema.columns "
              "WHERE table_name IN ('aplus_result', 'aplus_module', 'aplus_text_slot') "
              "AND (column_name LIKE '%\\_key' OR column_name LIKE '%\\_url' OR column_name LIKE '%\\_keys')")
    assert cols == []


# ── V4 0022 downgrade 가드 ───────────────────────────────────────────────────────────────────────
def test_migration_downgrade_guard():
    import importlib.util

    from alembic import command
    from sqlalchemy import create_engine

    from tests.exec_db import ROOT, alembic_config, fresh_database

    spec = importlib.util.spec_from_file_location("m0022", ROOT / "migrations" / "versions" / "0022_job_last_changed_at.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    with fresh_database("0022") as url:
        eng = create_engine(url, future=True)
        try:
            with eng.begin() as c:
                ids = seed_job(c, category=False)
                with pytest.raises(Exception):  # 사유만 있고 시각 없음 — CHECK(쌍)
                    with c.begin_nested():
                        c.execute(text("UPDATE job SET content_removed_reason = 'deleted' WHERE id = :j"), {"j": ids["job"]})
                with pytest.raises(Exception):  # 허용하지 않는 사유 — CHECK
                    with c.begin_nested():
                        c.execute(text("UPDATE job SET content_removed_reason = 'gone', content_removed_at = now() WHERE id = :j"),
                                  {"j": ids["job"]})
                c.execute(text("UPDATE job SET content_removed_reason = 'deleted', content_removed_at = now() WHERE id = :j"),
                          {"j": ids["job"]})
            with pytest.raises(RuntimeError, match="0022 를 내리지 않는다"):
                command.downgrade(alembic_config(), mod.down_revision)
            with eng.begin() as c:
                assert c.execute(text("SELECT content_removed_reason FROM job WHERE id = :j"), {"j": ids["job"]}).scalar() == "deleted"
                c.execute(text("UPDATE job SET content_removed_reason = NULL, content_removed_at = NULL"))
            command.downgrade(alembic_config(), mod.down_revision)
            with eng.begin() as c:
                cols = {r[0] for r in c.execute(text("SELECT column_name FROM information_schema.columns WHERE table_name = 'job'"))}
                assert not cols & {"content_removed_reason", "content_removed_at", "last_changed_at"}
        finally:
            eng.dispose()
