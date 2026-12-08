"""cpu 워커 prefork(동시 처리) — 자식 프로세스가 부모의 DB 연결 풀을 물려받아 쓰지 않는지.

실제 prefork 워커 · DB 로 동시 4개 실행 · 자식별 연결을 본 시험은 로컬 탐침(작업 기록)으로 했다. 여기서는 자식 시작 훅의 순서와 인자만 고정한다.
"""
from celery.signals import worker_process_init

import app.celery_app  # noqa: F401 — 훅 등록
from app import db, text_check_supply


def test_child_start_drops_inherited_db_pool_before_other_hooks(monkeypatch):
    calls: list[str] = []
    monkeypatch.setattr(db.engine, "dispose", lambda close=True: calls.append(f"dispose(close={close})"))
    monkeypatch.setattr(text_check_supply, "install_from_env", lambda: calls.append("install_from_env"))

    worker_process_init.send(sender=None)

    # 부모 쪽 연결은 닫지 않고(close=False) 자식 풀만 비운 뒤, DB 를 쓸 수 있는 다른 훅이 돈다
    assert calls == ["dispose(close=False)", "install_from_env"]
