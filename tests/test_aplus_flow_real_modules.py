"""A+ 다섯 단계 실제 모듈 연결(job 97 · 12-06) — BE 워커(`execute_aplus`) → 실제 `HandoffAplus.run_step` → 실제 `pipeline.aplus` 의
label · plan · compress · recheck · cutout. `tests/test_aplus_flow.py` 는 어댑터를 통째로 대역으로 바꿔 BE ↔ AI 입력 형식 불일치(라벨이
맨 Section 을 받음)를 놓쳤다 — 여기서는 외부 경계만 바꾼다.

- 대역: 외부 LLM(Gemini — 단계별 응답을 돌려주는 호출자) · 누끼 모델(알파 마스크) · 저장소(메모리) · 큐(QueueDispatcher).
- 실제: 규격 판 고정 · 설정(`pipeline/config/default.toml`) · 단계 함수 · 응답 검증 · 인계 보고 · 채택 · 결과 판 저장.
- 유료 호출 없음(LLM 호출자를 넘기면 AI 함수는 API 키를 요구하지 않는다).

R1 라벨 → 구성 → 압축(대상 있음) → 재검사(대상 있음) → 누끼(대상 있음) → 결과 판 → N5. 어느 단계도 「대상 없음」으로 생략되지 않는다.
   라벨 요청의 섹션 글 = 그 섹션 블록 원문 전부(제품 라벨 블록 포함 · aplus.md §1).
"""
from __future__ import annotations

import json

from PIL import Image

from app import aplus_adapters
from app.flows import aplus_flow
from pipeline.vlm import LlmReply
from tests.exec_db import requires_db
from tests.test_aplus_flow import STAGES, _aplus_attempts, _to_n3
from tests.test_exec_downstream import _q, _step, dburl, env  # noqa: F401 — 픽스처 재사용

pytestmark = requires_db

LONG_HEADLINE = "Deep moisture cream that keeps skin soft and comfortable through the whole day and night"  # 88자 > 1A 헤드라인 60(40 × 1.5)
SHORT_HEADLINE = "Deep moisture cream for soft skin"


class RoutedLlm:
    """단계별 응답을 만드는 LLM 대역. 받은 요청(payload JSON)을 그대로 기록한다. 응답은 실제 함수의 검증을 통과해야 한다."""

    config = {"model": "fake-routed"}

    def __init__(self) -> None:
        self.step: str | None = None
        self.calls: list[tuple[str, dict]] = []

    def __call__(self, prompt, payload, images):
        p = json.loads(payload)
        self.calls.append((self.step, p))
        return LlmReply(text=json.dumps(getattr(self, f"_{self.step}")(p), ensure_ascii=False), usage=None, finish_reason="STOP")

    @staticmethod
    def _label(p):
        return {"sections": [{"id": s["id"], "label": "HERO", "sub": [], "confidence": "high", "reason": "r"} for s in p["sections"]]}

    @staticmethod
    def _plan(p):
        sid = p["slots"][0]["candidates"][0]
        blocks = next(s for s in p["sections"] if s["id"] == sid)["blocks"]
        head = next(b["id"] for b in blocks if b["role"] == "title")
        body = [b["id"] for b in blocks if b["role"] == "body"][:1]
        empty = {"template": None, "layout": "default", "mode": None, "label": [], "headline": [], "subheadline": [], "body": [],
                 "image": None, "mark": None, "items": []}
        slots = [{**empty, "slot": n, "why": f"why{n}"} for n in range(1, 8)]
        slots[0].update(template="1A", headline=[head], body=body,
                        image={"section": sid, "box_2d": [100, 100, 900, 900], "fit": "cover", "cutout": True})
        return {"slots": slots}

    @staticmethod
    def _compress(p):
        ids = [t["target"] for s in p["slots"] for t in s["texts"] if "target" in t]
        return {"targets": [{"id": i, "failed": False, "text": SHORT_HEADLINE} for i in ids]}


class FakeMatting:
    config = {"adapter": "fake-matting"}

    def __init__(self) -> None:
        self.calls = 0

    def __call__(self, image):
        self.calls += 1
        a = Image.new("L", image.size, 0)
        a.paste(255, (2, 2, image.size[0] - 2, image.size[1] - 2))
        return a


class RealAplus(aplus_adapters.HandoffAplus):
    """실제 어댑터 — 단계 이름만 LLM 대역에 알려 준다(실행 · 검사 · 보고는 상속 그대로)."""

    def run_step(self, step, **kw):
        self.llm.step = step
        return super().run_step(step, **kw)


def test_r1_five_stages_run_real_modules_through_be_worker(env, monkeypatch):
    llm, matting = RoutedLlm(), FakeMatting()
    real = RealAplus(llm=llm, matting=matting)  # 설정 = 실제 기본 설정(_load_cfg)
    monkeypatch.setattr(aplus_flow, "adapter", lambda: real)
    for n in ("PIXLATE_APLUS_DESIGN_VERSION", "PIXLATE_APLUS_DESIGN_SHA256", "PIXLATE_APLUS_RENDERER_VERSION"):
        monkeypatch.delenv(n, raising=False)  # 판 값 배포 없음 — 조판 · 측정은 이 시험 밖
    ids = _to_n3(env)
    job = ids["job"]
    assert ids["c"].post(f"/v1/jobs/{job}/sections/proceed").status_code in (200, 202)
    env["q"].drain(skip={"app.tasks.run_aplus_stage"})  # 원본 N4 끝 · 라벨 시도만 만들어졌다
    secs = [r["id"] for r in _q("SELECT id FROM section WHERE job_id = :j AND bucket = 'include' ORDER BY section_order, id", j=job)]
    title = _q("SELECT tb.id FROM text_block tb WHERE tb.section_id = :s AND tb.role = 'title' AND tb.is_excluded = false "
               "ORDER BY tb.block_order, tb.id LIMIT 1", s=secs[0])[0]["id"]
    # 압축 대상을 만들려고 1차 번역 하나를 길게 둔다 — 번역문은 라벨 블록 지문 밖이고(원문 · 역할만), 구성 재료 고정은 라벨 뒤에 한다
    _q("UPDATE text_block SET trans_1 = :t WHERE id = :b", t=LONG_HEADLINE, b=title)
    lab = _q("SELECT id FROM job_async_task WHERE job_id = :j AND stage = 'aplus_label'", j=job)[0]["id"]
    from app import tasks

    tasks.run_aplus_stage(lab)
    env["q"].drain()

    rows = _q("SELECT stage, status, error_code, skip_reason FROM job_async_task WHERE job_id = :j AND task_type = 'aplus' "
              "AND stage <> 'aplus_render' ORDER BY id", j=job)
    assert [(r["stage"], r["status"], r["error_code"], r["skip_reason"]) for r in rows] == [(s, "done", None, None) for s in STAGES], rows
    assert [a["retry_count"] for a in _aplus_attempts(job)] == [0] * 5
    assert [s for s, _ in llm.calls] == ["label", "plan", "compress"] and matting.calls == 1  # 재검사는 LLM 없음

    # 라벨: 섹션 글 = 그 섹션 블록 원문 전부(block_order 순 · 공백 블록 제외) — 제품 라벨(is_excluded) 블록도 들어간다
    sent = llm.calls[0][1]["sections"]
    want = []
    for sid in secs:
        src = [r["source_ko"] for r in _q("SELECT source_ko FROM text_block WHERE section_id = :s ORDER BY block_order, id", s=sid)]
        want.append("\n".join(t for t in src if t.strip()))
    assert [s["text"] for s in sent] == want
    price = _q("SELECT tb.source_ko FROM text_block tb WHERE tb.section_id = ANY(:s) AND tb.is_excluded", s=secs)
    assert price and all(any(r["source_ko"] in t for t in want) for r in price)
    assert {r["category"] for r in _q("SELECT category FROM section WHERE id = ANY(:s)", s=secs)} == {"HERO"}

    # 압축 · 재검사 · 누끼가 실제로 대상을 처리했다
    res = _q("SELECT r.id FROM aplus_result r WHERE r.job_id = :j", j=job)
    assert len(res) == 1
    texts = {t["field"]: t for t in _q("SELECT t.field, t.text, t.text_origin FROM aplus_text_slot t JOIN aplus_module m ON m.id = t.module_id "
                                        "WHERE m.result_id = :r", r=res[0]["id"])}
    assert (texts["headline"]["text"], texts["headline"]["text_origin"]) == (SHORT_HEADLINE, "compressed")
    img = _q("SELECT s.cutout_status, s.crop_key FROM aplus_image_slot s JOIN aplus_module m ON m.id = s.module_id WHERE m.result_id = :r",
             r=res[0]["id"])
    assert len(img) == 1 and img[0]["cutout_status"] == "done" and env["store"].get(img[0]["crop_key"])
    assert _step(ids) == ("review", "N5")
