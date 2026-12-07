"""누끼 전용 큐 · 태스크 라우팅과 누끼 워커 기동 전 점검(DB 없음).

Q1 큐는 ocr · cpu · gpu · adopt · cutout. cutout 으로 가는 태스크는 run_aplus_cutout 하나 — 다른 태스크 라우팅은 그대로
Q2 생산 쪽 전환 스위치(PIXLATE_APLUS_CUTOUT_QUEUE): "1" 만 켜짐. 켜도 누끼 단계만 바뀐다 · 꺼지면 기존 run_aplus_stage
Q3 run_aplus_cutout 은 Celery 에 등록된 이름 그대로
P1~P10 기동 전 점검: 가중치 없음 · 크기 · SHA-256 · 읽기 전용 · 경로 · 모델 · 설치 판 — 하나라도 어기면 실패(내려받기 없음)
P11 고정표 = 실측(⑪ C3) 값 · requirements-cutout.txt 고정값 = constraints-cutout.txt 고정값
R1~R3 rembg 가 설치된 이미지에서만(추론 없음 · 네트워크 없이): 설치 판 = 고정값 · 가중치 없음 → CutoutModelNotAvailable(내려받기 없음) ·
      이름만 맞는 다른 파일은 rembg 가 해시 없이 읽으려 한다(기존 동작 — 크롭 대체가 아닌 다른 예외) → 기동 전 점검이 막는다
"""
from __future__ import annotations

import hashlib
import importlib.util
import os
import re
from pathlib import Path

import pytest

from app import cutout_preflight as cp
from app import execution
from app.celery_app import celery_app

ROOT = Path(__file__).resolve().parent.parent

# 이 변경 전(28d5df7)의 라우팅 — 누끼 태스크 한 줄 말고는 같아야 한다
BEFORE = {
    "app.tasks.run_analyze": "ocr", "app.tasks.run_inpaint": "gpu", "app.tasks.run_judge": "cpu", "app.tasks.run_label": "cpu",
    "app.tasks.run_logo": "cpu", "app.tasks.run_style": "cpu", "app.tasks.run_translate": "cpu", "app.tasks.run_preview": "cpu",
    "app.tasks.run_text_check": "cpu", "app.tasks.run_translation_review": "cpu", "app.tasks.run_render": "cpu",
    "app.tasks.run_aplus_stage": "cpu", "app.tasks.run_aplus_render": "cpu", "app.tasks.run_aplus_slot_check": "cpu",
    "app.tasks.run_adopt": "adopt",
}


def test_q1_only_cutout_task_routes_to_cutout_queue():
    routes = {k: v["queue"] for k, v in celery_app.conf.task_routes.items()}
    assert routes == {**BEFORE, "app.tasks.run_aplus_cutout": "cutout"}
    assert [q.name for q in celery_app.conf.task_queues] == ["ocr", "cpu", "gpu", "adopt", "cutout"]
    assert celery_app.conf.task_default_queue == "cpu"
    # 보낼 수 있는 모든 태스크 이름에 라우팅이 있다(기본 큐로 새지 않음)
    names = set(execution.TASK_BY_STAGE.values()) | {execution.ADOPT_TASK, execution.APLUS_CUTOUT_TASK}
    assert names <= set(routes)
    assert [n for n in names if routes[n] == "cutout"] == ["app.tasks.run_aplus_cutout"]


@pytest.mark.parametrize("value,on", [(None, False), ("0", False), ("", False), ("true", False), ("on", False), (" 1", False), ("1", True)])
def test_q2_switch_changes_only_cutout_stage(monkeypatch, value, on):
    if value is None:
        monkeypatch.delenv(execution.CUTOUT_QUEUE_ENV, raising=False)
    else:
        monkeypatch.setenv(execution.CUTOUT_QUEUE_ENV, value)
    assert execution.cutout_queue_enabled() is on
    for stage, task in execution.TASK_BY_STAGE.items():
        want = "app.tasks.run_aplus_cutout" if (on and stage == "aplus_cutout") else task
        assert execution.task_for(stage) == want, stage
    # 기본 표는 바뀌지 않는다(되돌림 경로 · 기존 도구가 읽는 표)
    assert execution.TASK_BY_STAGE["aplus_cutout"] == "app.tasks.run_aplus_stage"


def test_q3_cutout_task_registered():
    import app.tasks as tasks

    assert tasks.run_aplus_cutout.name == "app.tasks.run_aplus_cutout"
    assert "app.tasks.run_aplus_cutout" in celery_app.tasks


# ── 기동 전 점검 ────────────────────────────────────────────────────────────────────────────────────────────────
DATA = b"weights-for-test" * 64
PIN = cp.WeightPin(file="m.onnx", size=len(DATA), sha256=hashlib.sha256(DATA).hexdigest(), source="test")
PINNED = cp.pinned_versions()


def _home(tmp_path: Path, data: bytes = DATA) -> Path:
    d = tmp_path / "rembg" / "models" / "m"
    d.mkdir(parents=True)
    (d / "m.onnx").write_bytes(data)
    return tmp_path / "rembg"


def _check(monkeypatch, home, *, env=None, ro=True, installed=None, model="m"):
    monkeypatch.setitem(cp.KNOWN_WEIGHTS, "m", PIN)
    e = {"REMBG_HOME": str(home)} if env is None else env
    return cp.check(e, model=model, readonly=lambda p: ro, installed=installed or (lambda n: PINNED.get(n)))


def test_p1_ok(tmp_path, monkeypatch):
    errors, info = _check(monkeypatch, _home(tmp_path))
    assert errors == [] and info["sha256"] == PIN.sha256 and info["readonly"] is True


def test_p2_missing_weights_fails_without_download(tmp_path, monkeypatch):
    home = tmp_path / "rembg"
    home.mkdir()
    errors, _ = _check(monkeypatch, home)
    assert len(errors) == 1 and "가중치 파일이 없다" in errors[0] and "내려받지 않는다" in errors[0]
    assert list(home.rglob("*")) == []  # 아무것도 만들지 않았다


def test_p3_size_mismatch(tmp_path, monkeypatch):
    errors, info = _check(monkeypatch, _home(tmp_path, DATA + b"x"))
    assert len(errors) == 1 and "크기" in errors[0] and "sha256" not in info


def test_p4_same_size_other_content_is_hash_mismatch(tmp_path, monkeypatch):
    other = bytes(reversed(DATA[:-1])) + b"Z"
    assert len(other) == len(DATA) and other != DATA
    errors, _ = _check(monkeypatch, _home(tmp_path, other))
    assert len(errors) == 1 and "SHA-256" in errors[0]


@pytest.mark.parametrize("ro", [False, None])
def test_p5_not_readonly(tmp_path, monkeypatch, ro):
    errors, _ = _check(monkeypatch, _home(tmp_path), ro=ro)
    assert len(errors) == 1 and "읽기 전용" in errors[0]


def test_p6_u2net_home_or_relative_home(tmp_path, monkeypatch):
    home = _home(tmp_path)
    errors, _ = _check(monkeypatch, home, env={"REMBG_HOME": str(home), "U2NET_HOME": "/elsewhere"})
    assert len(errors) == 1 and "U2NET_HOME" in errors[0]
    errors, _ = _check(monkeypatch, home, env={"REMBG_HOME": "rembg"})
    assert len(errors) == 1 and "절대 경로" in errors[0]
    errors, _ = _check(monkeypatch, home, env={})
    assert len(errors) == 1 and "절대 경로" in errors[0]


def test_p7_unknown_model(tmp_path, monkeypatch):
    errors, _ = _check(monkeypatch, _home(tmp_path), model="birefnet-general-lite")
    assert len(errors) == 1 and "고정 가중치" in errors[0]


@pytest.mark.parametrize("name", ["rembg", "onnxruntime"])
def test_p8_installed_version_mismatch(tmp_path, monkeypatch, name):
    errors, _ = _check(monkeypatch, _home(tmp_path), installed=lambda n: "0.0.0" if n == name else PINNED.get(n))
    assert len(errors) == 1 and name in errors[0]
    errors, _ = _check(monkeypatch, _home(tmp_path / "b"), installed=lambda n: None if n == name else PINNED.get(n))
    assert len(errors) == 1 and name in errors[0]


@pytest.mark.skipif(os.name == "nt", reason="심볼릭 링크 권한")
def test_p9_symlink_rejected(tmp_path, monkeypatch):
    real = tmp_path / "outside.onnx"
    real.write_bytes(DATA)
    d = tmp_path / "rembg" / "models" / "m"
    d.mkdir(parents=True)
    (d / "m.onnx").symlink_to(real)
    errors, _ = _check(monkeypatch, tmp_path / "rembg")
    assert len(errors) == 1 and "일반 파일" in errors[0]


def test_p10_main_exit_code(tmp_path, monkeypatch, capsys):
    monkeypatch.setitem(cp.KNOWN_WEIGHTS, "m", PIN)
    real = cp.check
    monkeypatch.setattr(cp, "check", lambda load=False: real(None, model="m", load=load, readonly=lambda p: True,
                                                             installed=lambda n: PINNED.get(n)))
    monkeypatch.delenv("U2NET_HOME", raising=False)
    monkeypatch.setenv("REMBG_HOME", str(tmp_path / "none"))
    assert cp.main([]) == 1 and "FAIL" in capsys.readouterr().err
    monkeypatch.setenv("REMBG_HOME", str(_home(tmp_path)))
    assert cp.main([]) == 0 and "통과" in capsys.readouterr().out


def test_p11_pins_match_measurement_and_lock_files():
    pin = cp.KNOWN_WEIGHTS["birefnet-general"]
    assert (pin.file, pin.size, pin.sha256) == ("birefnet-general.onnx", 972_666_916,
                                                "58f621f00f5d756097615970a88a791584600dcf7c45b18a0a6267535a1ebd3c")
    assert PINNED == {"rembg": "2.0.87", "onnxruntime": "1.32.0"}
    lock = {}
    for line in (ROOT / "constraints-cutout.txt").read_text(encoding="utf-8").splitlines():
        m = re.fullmatch(r"([A-Za-z0-9][A-Za-z0-9._-]*)==(\S+)", line.split("#", 1)[0].strip())
        if m:
            lock[re.sub(r"[-_.]+", "-", m.group(1)).lower()] = m.group(2)
    assert len(lock) == 21 and {k: lock[k] for k in PINNED} == PINNED
    base = {re.sub(r"[-_.]+", "-", ln.split("==")[0]).lower() for ln in (ROOT / "constraints.txt").read_text(encoding="utf-8").splitlines()
            if "==" in ln and not ln.lstrip().startswith("#")}
    assert not set(lock) & base  # 추가분만 — 기존 고정값을 바꾸지 않는다(실측: 변경 · 제거 0)
    # 이미지 정의가 두 고정 파일 · 점검 · 큐 · 동시 1 을 쓴다
    df = (ROOT / "Dockerfile.cutout").read_text(encoding="utf-8")
    assert "-c constraints.txt -c constraints-cutout.txt -r pipeline/requirements-cutout.txt" in df
    assert "python -m app.cutout_preflight && exec python -m celery" in df and "-Q cutout --pool=solo" in df
    assert df.splitlines()[4] == (ROOT / "Dockerfile").read_text(encoding="utf-8").splitlines()[2]  # 같은 베이스 digest


# ── 실제 rembg 가 설치된 이미지에서만(누끼 워커 이미지 · 실측 이미지) — 추론 없음 · 네트워크 없이 돌린다 ─────────────────────────────
needs_rembg = pytest.mark.skipif(importlib.util.find_spec("rembg") is None, reason="rembg 미설치 환경(일반 시험 이미지)")


@needs_rembg
def test_r1_installed_versions_match_pins():
    assert {n: cp._installed(n) for n in cp.PINNED_PACKAGES} == PINNED


@needs_rembg
def test_r2_missing_weights_is_not_available_and_downloads_nothing(tmp_path, monkeypatch):
    from pipeline.aplus.cutout import CutoutModelNotAvailable, RembgMatting

    monkeypatch.setenv("REMBG_HOME", str(tmp_path))
    monkeypatch.delenv("U2NET_HOME", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))  # 옛 폴더(~/.u2net)도 비어 있게
    with pytest.raises(CutoutModelNotAvailable, match="내려받지 않는다"):
        RembgMatting("birefnet-general")
    assert [p for p in tmp_path.rglob("*") if p.name.endswith((".onnx", ".part"))] == []  # 가중치를 만들거나 받지 않았다


@needs_rembg
def test_r3_rembg_reads_existing_file_without_hash_check(tmp_path, monkeypatch):
    """기존 동작 대조: 이름만 맞는 다른 파일이 있으면 rembg 는 해시를 보지 않고 읽으려 한다 — 모델 없음(크롭 대체)이 아니라 다른 예외.
    기동 전 점검이 이 파일을 막는다(P3 · P4)."""
    from pipeline.aplus.cutout import CutoutModelNotAvailable, RembgMatting

    d = tmp_path / "models" / "birefnet-general"
    d.mkdir(parents=True)
    (d / "birefnet-general.onnx").write_bytes(b"not an onnx model")
    monkeypatch.setenv("REMBG_HOME", str(tmp_path))
    monkeypatch.delenv("U2NET_HOME", raising=False)
    with pytest.raises(Exception) as ei:
        RembgMatting("birefnet-general")
    assert not isinstance(ei.value, CutoutModelNotAvailable)
    assert type(ei.value).__module__.startswith("onnxruntime"), repr(ei.value)  # 내려받기(pooch) 오류가 아니라 읽기 오류
    assert (d / "birefnet-general.onnx").read_bytes() == b"not an onnx model"  # 바꾸거나 다시 받지 않았다
    errors, _ = cp.check({"REMBG_HOME": str(tmp_path)}, model="birefnet-general", readonly=lambda p: True)
    assert len(errors) == 1 and "크기" in errors[0]
