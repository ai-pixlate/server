"""누끼 전용 큐(cutout) 연결 — 실제 PostgreSQL · 실제 A+ 어댑터와 pipeline 단계 함수 · 메모리 저장소 · 큐 대역(QueueDispatcher).

대역: 외부 LLM(단계별 응답 — tests/test_aplus_flow_real_modules.RoutedLlm) · 누끼 모델(고정 알파 또는 예외) · 저장소 · 큐.
**실제 누끼 추론(rembg · birefnet-general)은 이 시험에 없다** — 연결(라우팅 · 실행 권한 · 입력 대조 · 채택 · 저장 · 대체 기록) 시험이다.
유료 호출 없음.

K1 스위치 켜짐: 앞 네 단계는 run_aplus_stage(cpu) · 누끼만 run_aplus_cutout(cutout) → 같은 인계 · 채택 · 결과 판 · 이미지 칸 저장 → N5.
   누끼 원천(cutout_source)과 크롭 원천(crop_source)은 같은 섹션 이미지(글자 지운 이미지가 있으면 erased)
K2 사진 누끼 실패 → 그 칸은 크롭(cutout_status failed · 누끼 파일 없음) · 시도 done · N5
K3 모델 런타임 없음(rembg 미설치 · 모델 대역 없음) → 사진마다 failed · 크롭 · 보고에 cutout_unavailable · 누끼 done 0 건
K4 중복 전달(cutout 두 번 + cpu 한 번) → 한 번만 실행 · 인계 1 · 결과 판 1
K5 누끼 대기 중 취소 → 실행 · 인계 · 결과 판 없음
K6 실행 직전 입력 변경(섹션 이미지) → INPUT_CHANGED · 모델 호출 없음 · 결과 판 없음 · N4 오류
K7 누끼 실행 중 취소(늦은 결과) → 결과 판 · 채택 없음
K8 누끼가 아닌 시도를 cutout 태스크가 받으면 실행하지 않음(시도 pending 그대로 · 제 태스크로 가면 실행)
K9 소비자 없음 + 처리 시간 상한 0 → 시도 pending 그대로 · 복구가 같은 시도를 cutout 으로 재전달만(실패 처리 없음)
K10 되돌림: 스위치를 끈 뒤 복구 재전달은 cpu(run_aplus_stage)로 → 실행 · N5, 남은 cutout 메시지는 실행 없이 끝남
"""
from __future__ import annotations

import importlib.util
import json

import pytest

from app.flows import aplus_flow
from tests.exec_db import requires_db
from tests.test_aplus_flow import _to_n3
from tests.test_aplus_flow_real_modules import FakeMatting, RealAplus, RoutedLlm
from tests.test_exec_downstream import _q, _step, dburl, env  # noqa: F401 — 픽스처 재사용

pytestmark = requires_db

STAGE = "app.tasks.run_aplus_stage"
CUTOUT = "app.tasks.run_aplus_cutout"


class RaisingMatting:
    config = {"adapter": "raising-matting"}

    def __init__(self) -> None:
        self.calls = 0

    def __call__(self, image):
        self.calls += 1
        raise RuntimeError("모델 호출 실패(시험)")


@pytest.fixture
def setup(env, monkeypatch):
    def make(matting, *, switch: str | None = "1"):
        llm = RoutedLlm()
        real = RealAplus(llm=llm, matting=matting)
        monkeypatch.setattr(aplus_flow, "adapter", lambda: real)
        for n in ("PIXLATE_APLUS_DESIGN_VERSION", "PIXLATE_APLUS_DESIGN_SHA256", "PIXLATE_APLUS_RENDERER_VERSION"):
            monkeypatch.delenv(n, raising=False)
        if switch is None:
            monkeypatch.delenv("PIXLATE_APLUS_CUTOUT_QUEUE", raising=False)
        else:
            monkeypatch.setenv("PIXLATE_APLUS_CUTOUT_QUEUE", switch)
        ids = _to_n3(env)
        assert ids["c"].post(f"/v1/jobs/{ids['job']}/sections/proceed").status_code in (200, 202)
        sent = env["q"].drain(skip={CUTOUT})  # 누끼 메시지는 보내진 채 두고(소비자 없음), 나머지는 실행
        ids["sent"] = sent
        ids["llm"] = llm
        return ids
    return make


def _cutout_attempt(job):
    rows = _q("SELECT id, status, error_code, dispatch_count, is_current FROM job_async_task WHERE job_id = :j AND stage = 'aplus_cutout' "
              "ORDER BY id", j=job)
    assert len(rows) == 1, rows
    return rows[0]


def _results(job):
    return _q("SELECT id FROM aplus_result WHERE job_id = :j", j=job)


def _image_slots(job):
    return _q("SELECT s.cutout_status, s.cutout_source, s.cutout_key, s.crop_source, s.crop_key FROM aplus_image_slot s "
              "JOIN aplus_module m ON m.id = s.module_id JOIN aplus_result r ON r.id = m.result_id WHERE r.job_id = :j", j=job)


def _handoffs(task_id):
    return _q("SELECT state, payload FROM task_handoff WHERE task_id = :t ORDER BY id", t=task_id)


def test_k1_switch_on_routes_only_cutout_to_cutout_task(env, setup):
    from app import tasks

    m = FakeMatting()
    ids = setup(m)
    job = ids["job"]
    names = [n for n, _ in ids["sent"] if n in (STAGE, CUTOUT)]
    assert names == [STAGE] * 4 + [CUTOUT]  # 앞 네 단계는 cpu 태스크, 누끼 한 건만 cutout 태스크
    att = _cutout_attempt(job)
    assert att["status"] == "pending" and m.calls == 0 and _step(ids)[1] == "N4"
    out = tasks.run_aplus_cutout(att["id"])
    assert out.get("ran") is not False, out
    env["q"].drain()
    assert _cutout_attempt(job)["status"] == "done" and m.calls == 1
    assert [h["state"] for h in _handoffs(att["id"])] == ["adopted"]
    assert len(_results(job)) == 1
    slots = _image_slots(job)
    assert len(slots) == 1 and slots[0]["cutout_status"] == "done" and slots[0]["cutout_key"].startswith(f"aplus/job-{job}/cutout/")
    assert env["store"].get(slots[0]["cutout_key"]) and env["store"].get(slots[0]["crop_key"])
    assert slots[0]["cutout_source"] == slots[0]["crop_source"] and slots[0]["cutout_source"] in ("erased", "original")
    assert _step(ids) == ("review", "N5")


def test_k2_photo_failure_falls_back_to_crop(env, setup):
    from app import tasks

    m = RaisingMatting()
    ids = setup(m)
    tasks.run_aplus_cutout(_cutout_attempt(ids["job"])["id"])
    env["q"].drain()
    assert m.calls == 1 and _cutout_attempt(ids["job"])["status"] == "done"
    slots = _image_slots(ids["job"])
    assert len(slots) == 1 and slots[0]["cutout_status"] == "failed" and slots[0]["cutout_key"] is None and slots[0]["cutout_source"] is None
    assert env["store"].get(slots[0]["crop_key"])  # 그 칸은 크롭을 쓴다
    assert _step(ids) == ("review", "N5")


@pytest.mark.skipif(importlib.util.find_spec("rembg") is not None, reason="rembg 가 설치된 환경 — 런타임 없음 경로가 아니다")
def test_k3_runtime_missing_is_recorded_as_failure_not_cutout(env, setup):
    from app import tasks

    ids = setup(None)  # 모델 대역 없음 → 실제 RembgMatting → rembg 없음 → CutoutModelNotAvailable
    att = _cutout_attempt(ids["job"])
    tasks.run_aplus_cutout(att["id"])
    env["q"].drain()
    assert _cutout_attempt(ids["job"])["status"] == "done"
    slots = _image_slots(ids["job"])
    assert slots and {s["cutout_status"] for s in slots} == {"failed"} and all(s["cutout_key"] is None for s in slots)
    payload = json.dumps(_handoffs(att["id"])[0]["payload"], ensure_ascii=False)
    assert "cutout_unavailable" in payload and "dependency_unavailable" in payload and "CutoutModelNotAvailable" in payload
    assert _step(ids) == ("review", "N5")


def test_k4_duplicate_delivery_runs_once(env, setup):
    from app import tasks

    m = FakeMatting()
    ids = setup(m)
    att = _cutout_attempt(ids["job"])["id"]
    first = tasks.run_aplus_cutout(att)
    second = tasks.run_aplus_cutout(att)
    third = tasks.run_aplus_stage(att)  # 되돌림 경로(cpu)로 같은 시도가 또 와도
    env["q"].drain()
    assert first.get("ran") is not False and second.get("ran") is False and third.get("ran") is False
    assert m.calls == 1 and len(_handoffs(att)) == 1 and len(_results(ids["job"])) == 1
    assert _step(ids) == ("review", "N5")


def test_k5_cancel_while_waiting_runs_nothing(env, setup):
    from app import tasks

    m = FakeMatting()
    ids = setup(m)
    att = _cutout_attempt(ids["job"])["id"]
    assert ids["c"].delete(f"/v1/jobs/{ids['job']}").status_code in (200, 202, 204)
    out = tasks.run_aplus_cutout(att)
    assert out.get("ran") is False and m.calls == 0
    assert _handoffs(att) == [] and _results(ids["job"]) == []
    assert _q("SELECT status FROM job WHERE id = :j", j=ids["job"])[0]["status"] == "cancelled"


def test_k6_input_changed_before_run(env, setup):
    from app import tasks

    m = FakeMatting()
    ids = setup(m)
    job = ids["job"]
    att = _cutout_attempt(job)["id"]
    _q("UPDATE section SET image_key = image_key || '.changed' WHERE id = (SELECT id FROM section WHERE job_id = :j AND bucket = 'include' "
       "ORDER BY section_order, id LIMIT 1)", j=job)
    tasks.run_aplus_cutout(att)
    env["q"].drain()
    a = _cutout_attempt(job)
    assert (a["status"], a["error_code"]) == ("failed", "INPUT_CHANGED") and m.calls == 0
    assert _results(job) == [] and _step(ids) == ("failed", "N4")


def test_k7_cancel_during_run_adopts_nothing(env, setup):
    from app import tasks

    ids = {}

    class CancelMidRun(FakeMatting):
        def __call__(self, image):
            assert ids["c"].delete(f"/v1/jobs/{ids['job']}").status_code in (200, 202, 204)
            return super().__call__(image)

    m = CancelMidRun()
    ids.update(setup(m))
    att = _cutout_attempt(ids["job"])["id"]
    tasks.run_aplus_cutout(att)
    env["q"].drain()
    assert m.calls == 1
    assert [h for h in _handoffs(att) if h["state"] == "adopted"] == []
    assert _results(ids["job"]) == [] and _image_slots(ids["job"]) == []
    assert _q("SELECT status FROM job WHERE id = :j", j=ids["job"])[0]["status"] == "cancelled"


def test_k8_cutout_task_refuses_other_stage(env, setup):
    from app import tasks

    m = FakeMatting()
    ids = setup(m)
    lab = _q("SELECT id, status FROM job_async_task WHERE job_id = :j AND stage = 'aplus_label'", j=ids["job"])[0]
    assert lab["status"] == "done"
    out = tasks.run_aplus_cutout(lab["id"])
    assert out == {"attemptId": lab["id"], "ran": False, "wrongStage": "aplus_label"}
    # 누끼 시도는 그대로 실행된다
    assert tasks.run_aplus_cutout(_cutout_attempt(ids["job"])["id"]).get("ran") is not False


def test_k9_no_consumer_with_timeout_zero_only_redispatches(env, setup, monkeypatch):
    from app import recovery

    m = FakeMatting()
    ids = setup(m)
    job = ids["job"]
    monkeypatch.setenv("PIXLATE_PROCESSING_TIMEOUT_S", "0")  # dev 마지막 확인값 — 처리 시간 상한 점검 안 함
    monkeypatch.setenv("PIXLATE_AUTO_CANCEL_H", "0")
    monkeypatch.setenv("PIXLATE_DISPATCH_STALE_S", "0")
    before = _cutout_attempt(job)["dispatch_count"]
    for _ in range(2):
        recovery.sweep()
        assert [n for n, _ in env["q"].drain(skip={CUTOUT})] == [CUTOUT]  # 같은 시도를 cutout 으로 다시 보낼 뿐
    a = _cutout_attempt(job)
    assert a["status"] == "pending" and a["error_code"] is None and a["dispatch_count"] == before + 2
    assert m.calls == 0 and _results(job) == [] and _step(ids) == ("processing", "N4")


def test_k10_revert_switch_redispatches_to_cpu_and_leftover_is_noop(env, setup, monkeypatch):
    from app import recovery, tasks

    m = FakeMatting()
    ids = setup(m)
    job = ids["job"]
    att = _cutout_attempt(job)["id"]  # 이 메시지는 cutout 큐에 남은 채(소비자 없음)
    monkeypatch.setenv("PIXLATE_APLUS_CUTOUT_QUEUE", "0")  # 되돌림
    monkeypatch.setenv("PIXLATE_PROCESSING_TIMEOUT_S", "0")
    monkeypatch.setenv("PIXLATE_AUTO_CANCEL_H", "0")
    monkeypatch.setenv("PIXLATE_DISPATCH_STALE_S", "0")
    recovery.sweep()
    sent = env["q"].drain()
    assert (STAGE, [att]) in sent and all(n != CUTOUT for n, _ in sent)
    assert _cutout_attempt(job)["status"] == "done" and m.calls == 1 and _step(ids) == ("review", "N5")
    leftover = tasks.run_aplus_cutout(att)  # 나중에 누끼 워커가 남은 메시지를 받아도
    assert leftover.get("ran") is False and m.calls == 1 and len(_handoffs(att)) == 1 and len(_results(job)) == 1
