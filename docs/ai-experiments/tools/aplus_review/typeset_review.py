"""A+ 넘침 조판 자동 조정 검수 화면 — 개발용 검수 도구(운영 렌더 아님, docs/ai/aplus.md 4.9).

압축 결과(`AplusCompressResult`)의 모듈마다 참고 렌더러(이 폴더의 `renderer/` · `templates/`)로 그리고, 브라우저에서 글 칸의 상자 ·
스타일과 사진 · 장식 자리를 읽어 `pipeline.aplus.typeset.adjust_module`에 넣는다. 측정기는 이 도구가 브라우저에서 만든다 — 글 칸과 같은
글꼴 설정의 보이지 않는 상자에 문구를 단어 단위로 놓고 단어 상자의 합을 글자 경계로 본다. 조정 전 · 후를 찍어 나란히 놓는다.

주의 — **FE 렌더가 아니다.** 참고 렌더러의 템플릿 HTML이고, 글자 자동 축소(최소 80%)는 끄고 그린다. 글자 경계는 가로는 단어 상자, 세로는 줄 상자(글자 크기 × 행간)로
근사하며 FE 측정 엔진의 글리프 경계가 아니다. 이 화면은 자동 조정 규칙이 의도대로 움직이는지(어디까지 넓히고 무엇에서 멈추는지, 얼마나 줄이는지)를
보기 위한 것이고 FE 렌더에서의 최종 효과의 근거가 아니다. 1A · 3A(위에서부터 쌓는 글 칸)는 칸 높이를 「최대 줄 수 × 글자 크기 × 행간」으로 본다.

    python docs/ai-experiments/tools/aplus_review/typeset_review.py --out 새폴더 \
        --product GS-01=<aplus_compress.json>=<section_images.json>[=<aplus_cutout.json>] [--product ...]
"""
from __future__ import annotations

import argparse
import base64
import html
import json
import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[3]
for p in (str(REPO_ROOT), str(HERE)):
    if p not in sys.path:
        sys.path.insert(0, p)

import gallery  # noqa: E402
from pipeline import config as cfgmod  # noqa: E402
from pipeline.aplus import content as aplus_content  # noqa: E402
from pipeline.aplus import typeset  # noqa: E402
from pipeline.aplus.spec import load_spec  # noqa: E402
from pipeline.types import AplusCompressResult, AplusCutoutResult  # noqa: E402

NO_SHRINK_FROM = "var min = Math.ceil(base * 0.8 - 1e-9);"
NO_SHRINK_TO = "var min = base;"  # 검수 렌더러의 자동 축소를 끈다 — 조판 계약처럼 문구 · 글자를 줄이지 않고 그린다
MARK_CSS = ".tw-over{outline:2px dashed #e5484d;outline-offset:0}"

COLLECT_JS = r"""() => {
  const R = el => { const r = el.getBoundingClientRect(); return {x: r.left, y: r.top, w: r.width, h: r.height}; };
  const texts = [];
  document.querySelectorAll('.fit[data-name]').forEach(el => {
    const t = el.querySelector('.t'); if (!t || !t.textContent.trim()) return;
    const cs = getComputedStyle(t), size = +el.dataset.size, lh = +el.dataset.lh, lines = +el.dataset.lines;
    const box = R(el), flow = !!el.closest('.flow');
    if (flow) { const s = el.parentElement; const mh = parseFloat(s.style.minHeight || s.style.height) || 0; box.h = Math.max(mh, lines * size * lh); }
    const al = cs.textAlign === 'center' ? 'center' : (cs.textAlign === 'right' || cs.textAlign === 'end') ? 'right' : 'left';
    texts.push({name: el.dataset.name, flow, text: t.textContent, box,
      style: {fontFamily: cs.fontFamily, fontWeight: +cs.fontWeight, fontSizePx: size, fontScale: 1, fontColor: cs.color, align: al,
              letterSpacingEm: (parseFloat(cs.letterSpacing) || 0) / size, lineHeightRatio: lh, textTransform: cs.textTransform}});
  });
  const graphics = [];
  const add = (kind, name, r) => { if (r.w > 0 && r.h > 0) graphics.push({kind, name, box: r}); };
  document.querySelectorAll('.img, .zone, .swatch, .ph, .backdrop').forEach(el => add('photo', el.dataset.name || el.className, R(el)));
  document.querySelectorAll('.dot, .arrow, .glyph, .tline, .markring').forEach(el => add('decoration', el.dataset.name || el.className, R(el)));
  document.querySelectorAll('svg.conn').forEach(el => { const p = el.querySelector('path'); if (p) add('decoration', el.dataset.name || 'conn', R(p)); });
  const panel = document.querySelector('.panel');
  return {texts, graphics, panel: panel ? R(panel) : null};
}"""

MEASURE_JS = r"""(blocks) => {
  const out = {}, EPS = 0.01;
  for (const b of blocks) {
    const s = b.style, fs = s.fontSizePx * s.fontScale;
    const d = document.createElement('div');
    Object.assign(d.style, {position: 'absolute', left: b.box.x + 'px', top: b.box.y + 'px', width: b.box.w + 'px', height: b.box.h + 'px',
      fontFamily: s.fontFamily, fontWeight: String(s.fontWeight), fontSize: fs + 'px', lineHeight: String(s.lineHeightRatio),
      letterSpacing: (s.letterSpacingEm * fs) + 'px', textAlign: s.align, textTransform: s.textTransform || 'none',
      whiteSpace: 'pre-line', overflowWrap: 'normal', wordBreak: 'normal', fontKerning: 'normal', visibility: 'hidden'});
    const spans = [];
    for (const p of b.text.split(/(\s+)/)) {
      if (!p) continue;
      if (/^\s+$/.test(p)) { d.appendChild(document.createTextNode(p)); continue; }
      const sp = document.createElement('span'); sp.textContent = p; d.appendChild(sp); spans.push(sp);
    }
    document.body.appendChild(d);
    const lines = []; let cur = null;
    // 가로 = 단어 상자, 세로 = 줄 상자(상자 위 + 줄 번호 × 글자 크기 × 행간). 단어 상자의 세로(글꼴 내용 영역)는 줄 상자와 달라 쓰지 않는다
    const L = fs * s.lineHeightRatio;
    for (const sp of spans) for (const r of sp.getClientRects()) {
      if (!r.width) continue;
      const mid = (r.top + r.bottom) / 2;
      if (!cur || Math.abs(mid - cur.mid) > L / 2) {
        const top = b.box.y + lines.length * L;
        cur = {mid, words: [], ink: {left: r.left, top, right: r.right, bottom: top + L}}; lines.push(cur);
      }
      cur.words.push(sp.textContent);
      cur.ink.left = Math.min(cur.ink.left, r.left); cur.ink.right = Math.max(cur.ink.right, r.right);
    }
    d.remove();
    if (!lines.length) { out[b.blockId] = {ok: false, reason: 'empty'}; continue; }
    const ink = {left: Math.min(...lines.map(l => l.ink.left)), right: Math.max(...lines.map(l => l.ink.right)),
                 top: Math.min(...lines.map(l => l.ink.top)), bottom: Math.max(...lines.map(l => l.ink.bottom))};
    const ov = {left: ink.left < b.box.x - EPS, right: ink.right > b.box.x + b.box.w + EPS,
                top: ink.top < b.box.y - EPS, bottom: ink.bottom > b.box.y + b.box.h + EPS};
    ov.any = ov.left || ov.right || ov.top || ov.bottom;
    out[b.blockId] = {ok: true, ink, overflow: ov, fontPx: fs, lines: lines.map(l => ({text: l.words.join(' '), ink: l.ink}))};
  }
  return out;
}"""

APPLY_JS = r"""(items) => {
  for (const it of items) {
    const el = document.querySelector('.fit[data-name="' + CSS.escape(it.field) + '"]'); if (!el) continue;
    el.style.fontSize = (+el.dataset.size * it.style.fontScale) + 'px';
    const fl = el.closest('.flow');
    if (fl) { const c = fl.getBoundingClientRect(); el.style.width = it.box.w + 'px'; el.style.marginLeft = (it.box.x - c.left) + 'px'; }
    else Object.assign(el.style, {left: it.box.x + 'px', top: it.box.y + 'px', width: it.box.w + 'px', height: it.box.h + 'px'});
  }
}"""

MARK_JS = r"""(names) => {
  document.querySelectorAll('.tw-over').forEach(el => el.classList.remove('tw-over'));
  for (const n of names) { const el = document.querySelector('.fit[data-name="' + CSS.escape(n) + '"]'); if (el) el.classList.add('tw-over'); }
}"""

STATUS_KO = {"not_needed": "넘침 없음", "resolved": "해소", "unresolved": "넘침 남음", "measure_failed": "측정 실패"}
CAUSE_KO = {"space_blocked": "넓힐 자리 부족", "shrink_floor": "−10% 축소로도 부족", "vertical_overflow": "세로 넘침", "long_word": "긴 단어",
            "space_taken_by_neighbor": "이웃이 먼저 차지", "new_overlap": "이웃과 새로 겹침", "no_applicable_means": "쓸 수단 없음",
            "not_reproducible": "다시 재면 넘침"}


def _data_uri(path: Path) -> str:
    return "data:image/png;base64," + base64.b64encode(path.read_bytes()).decode("ascii")


def _over_names(raws: dict[str, dict[str, Any]]) -> list[str]:
    return [n for n, r in raws.items() if not r.get("ok") or (r.get("overflow") or {}).get("any")]


def _excess(raw: dict[str, Any], box: dict[str, float]) -> float:
    if not raw.get("ok"):
        return float("nan")
    ink = raw["ink"]
    return max(0.0, box["x"] - ink["left"], ink["right"] - (box["x"] + box["w"]), box["y"] - ink["top"], ink["bottom"] - (box["y"] + box["h"]))


def review_module(page: Any, r: Any, entry: Any, slot: int, images: dict[str, str], pdir: Path, spec: Any, cfg: dict[str, Any]) -> dict[str, Any]:
    m = entry.module
    name = f"{slot:02d}_{m.template}"
    raw = gallery.to_renderer_content(m, images, pdir / "images", name, entry.cutouts)
    html_text, _, _ = r.build_html(raw, base_dir=str(pdir))
    html_text = html_text.replace("</style>", MARK_CSS + "</style>", 1)
    hp = pdir / "html" / f"{name}.html"
    hp.parent.mkdir(parents=True, exist_ok=True)
    hp.write_text(html_text, encoding="utf-8")
    page.goto(hp.resolve().as_uri())
    page.wait_for_function("window.__aplusReport !== undefined", timeout=20000)
    info = page.evaluate(COLLECT_JS)

    fields = [n for n, _ in typeset.text_fields(m)]
    dom = {t["name"]: t for t in info["texts"]}
    missing = [f for f in fields if f not in dom]
    rec: dict[str, Any] = {"slot": slot, "template": m.template, "layout": m.layout, "mode": m.mode, "mirror": m.mirror, "name": name}
    shots = pdir / "shots"
    shots.mkdir(parents=True, exist_ok=True)
    if missing:
        page.screenshot(path=str(shots / f"{name}_before.png"))
        rec.update(error=f"검수 렌더러가 그리지 않은 글 칸: {missing}", before=str(shots / f"{name}_before.png"))
        return rec
    layout = {f: {"box": dom[f]["box"], "style": dom[f]["style"]} for f in fields}
    graphics = list(info["graphics"])
    if m.template in typeset.FULL_PHOTO_TEMPLATES:
        area = info["panel"] or next(({"x": z["x"], "y": z["y"], "w": z["w"], "h": z["h"]}
                                      for z in spec.template(m.template)["regions"] if z["kind"] == "zone"), None)
        graphics.append({"kind": "text_area", "name": "글 상자", "box": area})

    def measure(section, blocks):
        got = page.evaluate(MEASURE_JS, [{"blockId": b["blockId"], "text": b["text"], "box": b["box"], "style": b["style"]} for b in blocks])
        return {int(k): v for k, v in got.items()}

    res = typeset.adjust_module(m, layout, graphics, measure, spec, cfg, slot=slot)
    page.evaluate(MARK_JS, _over_names(res["before"]))
    page.screenshot(path=str(shots / f"{name}_before.png"))
    page.evaluate(APPLY_JS, res["render_texts"])
    page.evaluate(MARK_JS, _over_names(res["after"]))
    page.screenshot(path=str(shots / f"{name}_after.png"))

    limits = {c.field: c for c in aplus_content.limit_checks(m, spec)}
    rows = []
    final = {t["field"]: t for t in res["render_texts"]}
    for f in fields:
        row = res["fields"][f]
        sysadj = row.get("system") or {}
        widen = next((s for s in row.get("steps", []) if s["op"] == "widen"), None)
        stopped = sorted({res["ids"].get(str(v), str(v)) for v in (widen or {}).get("limitedBy", {}).values() if v is not None})
        rows.append({"field": f, "text": final[f]["text"], "chars": limits[f].chars, "recommended": limits[f].max_chars,
                     "status": row["status"], "causes": row.get("causes", []),
                     "width": [layout[f]["box"]["w"], final[f]["box"]["w"]], "scale": sysadj.get("fontScale", 1.0),
                     "excess_before": _excess(res["before"][f], layout[f]["box"]), "excess_after": _excess(res["after"][f], final[f]["box"]),
                     "stopped_by": stopped, "lines_before": len(res["before"][f].get("lines") or []),
                     "lines_after": len(res["after"][f].get("lines") or []), "steps": row.get("steps", []), "remaining": row.get("remainingOverflow"), "box_before": layout[f]["box"], "box_after": final[f]["box"]})
    rec.update(before=str(shots / f"{name}_before.png"), after=str(shots / f"{name}_after.png"), rows=rows,
               graphics=graphics, bounds=res["bounds"], rule=res["rule"], base_rule=res["base_rule"])
    return rec


def _fmt(v: float) -> str:
    return "—" if v != v else ("0" if v == 0 else f"{v:.1f}")


def write_page(out: Path, products: list[dict[str, Any]], spec: Any) -> Path:
    e = html.escape
    parts = []
    total = {"before": 0, "after": 0, "fields": 0}
    for p in products:
        cards = []
        for rec in p["modules"]:
            head = (f"<h3>칸 {rec['slot']} · {e(rec['template'])} <small>layout={e(rec['layout'])} · mode={e(str(rec['mode']))}"
                    f"{' · 반전' if rec['mirror'] else ''}</small></h3>")
            if rec.get("error"):
                cards.append(f"<section class='card'>{head}<p class='err'>{e(rec['error'])}</p>"
                             f"<img src='{_data_uri(Path(rec['before']))}' width='970'></section>")
                continue
            trs = []
            for x in rec["rows"]:
                total["fields"] += 1
                total["before"] += x["excess_before"] > 0
                total["after"] += x["status"] in ("unresolved", "measure_failed")
                over_rec = x["recommended"] is not None and x["chars"] > x["recommended"]
                w0, w1 = x["width"]
                cls = {"resolved": "ok", "unresolved": "bad", "measure_failed": "bad"}.get(x["status"], "")
                trs.append(
                    f"<tr class='{cls}'><td><code>{e(x['field'])}</code></td><td class='txt'>{e(x['text'])}</td>"
                    f"<td class='n{' red' if over_rec else ''}'>{x['chars']} / {x['recommended'] if x['recommended'] is not None else '미정'}</td>"
                    f"<td>{STATUS_KO[x['status']]}</td><td class='n'>{_fmt(x['excess_before'])} → {_fmt(x['excess_after'])}</td>"
                    f"<td class='n'>{x['lines_before']} → {x['lines_after']}</td>"
                    f"<td class='n'>{w0:.0f}{f' → {w1:.0f}' if abs(w1 - w0) > 0.05 else ''}</td>"
                    f"<td class='n'>{'' if x['scale'] == 1.0 else f'{x['scale']:.3f}'}</td>"
                    f"<td>{e(', '.join(CAUSE_KO.get(c, c) for c in x['causes']))}</td><td>{e(', '.join(x['stopped_by']))}</td></tr>")
            cards.append(
                f"<section class='card'>{head}<div class='pair'><figure><figcaption>조정 전</figcaption>"
                f"<img src='{_data_uri(Path(rec['before']))}' width='970'></figure><figure><figcaption>조정 후</figcaption>"
                f"<img src='{_data_uri(Path(rec['after']))}' width='970'></figure></div>"
                "<table><tr><th>글 칸</th><th>문구</th><th>글자 수 / 권장</th><th>결과</th><th>넘친 양 px (전 → 후)</th><th>줄 수</th>"
                "<th>상자 폭 px</th><th>글자 배율</th><th>남은 원인</th><th>넓히다 멈춘 곳</th></tr>"
                f"{''.join(trs)}</table></section>")
        parts.append(f"<h2>{e(p['name'])}</h2>{''.join(cards)}")
    notice = ("검수 렌더러(참고 렌더러, 글자 자동 축소 끔)로 그리고 잰 결과입니다. <b>FE 렌더가 아니며</b>, 글자 경계는 근사(가로 = 단어 상자, 세로 = 줄 상자)입니다. "
              "자동 조정 규칙이 의도대로 움직이는지(어디까지 넓히고 무엇에서 멈추는지, 얼마나 줄이는지)를 보는 화면이고 최종 효과의 근거가 아닙니다. "
              "빨간 점선 = 넘친 글 칸의 상자. 규칙: 줄바꿈 → 정렬 방향 폭 확장(사진 · 장식 · 모듈 여백에서 멈춤, 1B는 글 상자 안) → 최대 −10% 축소.")
    css = ("body{font-family:Pretendard,system-ui,sans-serif;margin:24px;color:#222;background:#f6f7f9}h2{margin-top:32px}"
           ".notice{background:#fff8e1;border:1px solid #f0d68a;padding:10px 14px;border-radius:8px;font-size:14px}"
           ".sum{font-size:15px;margin:12px 0}.card{background:#fff;border:1px solid #e3e5e8;border-radius:10px;padding:14px 16px;margin:16px 0}"
           ".card h3{margin:0 0 8px}.card small{color:#777;font-weight:400}.pair{display:flex;flex-direction:column;gap:6px}"
           "figure{margin:0}figcaption{font-size:12px;color:#666;margin:2px 0}img{border:1px solid #ddd;max-width:100%;height:auto}"
           "table{border-collapse:collapse;font-size:13px;margin-top:10px;width:100%}th,td{border:1px solid #e3e5e8;padding:4px 6px;vertical-align:top}"
           "th{background:#f1f3f5;text-align:left}td.n{text-align:right;white-space:nowrap}td.txt{max-width:360px}.red{color:#d93025;font-weight:600}"
           "tr.ok td:nth-child(4){color:#1a7f37;font-weight:600}tr.bad td:nth-child(4){color:#d93025;font-weight:600}.err{color:#d93025}")
    summary = (f"<p class='sum'>글 칸 {total['fields']}개 · 조정 전 넘침 {total['before']}칸 → 조정 후 넘침 {total['after']}칸 "
               f"· 규격 데이터 {html.escape(spec.version)}</p>")
    page = (f"<!doctype html><html lang='ko'><head><meta charset='utf-8'><title>A+ 조판 자동 조정 검수</title><style>{css}</style></head>"
            f"<body><h1>A+ 넘침 조판 자동 조정 검수</h1><div class='notice'>{notice}</div>{summary}{''.join(parts)}</body></html>")
    path = out / "index.html"
    path.write_text(page, encoding="utf-8", newline="\n")
    return path


def main() -> None:
    from renderer.core import Renderer  # noqa: PLC0415 — playwright · jinja2가 필요하다(파이프라인 의존성 아님)

    ap = argparse.ArgumentParser(description="A+ 압축 결과에 넘침 조판 자동 조정을 돌려 조정 전 · 후 검수 화면을 만든다")
    ap.add_argument("--out", required=True, help="새 출력 폴더")
    ap.add_argument("--product", action="append", required=True,
                    help="이름=<aplus_compress.json>=<section_images.json>[=<aplus_cutout.json>]")
    a = ap.parse_args()
    out = Path(a.out)
    if out.exists() and any(out.iterdir()):
        raise SystemExit(f"출력 폴더가 비어 있지 않다: {out}")
    out.mkdir(parents=True, exist_ok=True)
    spec, cfg = load_spec(), cfgmod.load_config()
    renderer_spec = gallery.export_renderer_spec(spec, out / "_renderer_spec" / "templates_spec.json")
    products = []
    with Renderer(scale=1, spec_path=renderer_spec) as r:
        if NO_SHRINK_FROM not in r.fit_js:
            raise SystemExit("fit.js의 자동 축소 줄을 찾지 못했다 — 렌더러 사본이 바뀌었다")
        r.fit_js = r.fit_js.replace(NO_SHRINK_FROM, NO_SHRINK_TO)
        for item in a.product:
            name, comp_path, img_path, *rest = item.split("=")
            comp = AplusCompressResult.model_validate_json(Path(comp_path).read_text(encoding="utf-8"))
            if comp.status != "ok":
                raise SystemExit(f"{name}: 압축 결과가 실패 상태다: {comp.error}")
            cut = AplusCutoutResult.model_validate_json(Path(rest[0]).read_text(encoding="utf-8")) if rest else None
            images = json.loads(Path(img_path).read_text(encoding="utf-8"))
            entries = gallery.entries_from_plan(comp, spec, cut)
            pdir = out / name
            mods = [review_module(r._page, r, en, s.slot, images, pdir, spec, cfg)
                    for en, s in zip(entries, comp.slots) if en.module is not None]
            products.append({"name": name, "compress": comp_path, "modules": mods})
    page = write_page(out, products, spec)
    (out / "report.json").write_text(json.dumps({"spec_version": spec.version, "spec_sha256": spec.sha256, "products": products},
                                                ensure_ascii=False, indent=2), encoding="utf-8", newline="\n")
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    for p in products:
        for rec in p["modules"]:
            if rec.get("error"):
                print(f"{p['name']} 칸 {rec['slot']} {rec['template']}: {rec['error']}")
                continue
            for x in rec["rows"]:
                if x["status"] != "not_needed":
                    print(f"{p['name']} 칸 {rec['slot']} {rec['template']} {x['field']}: {STATUS_KO[x['status']]} "
                          f"넘친 양 {_fmt(x['excess_before'])} → {_fmt(x['excess_after'])} · 폭 {x['width'][0]:.0f} → {x['width'][1]:.0f} · "
                          f"배율 {x['scale']:.3f} · {', '.join(x['causes'])}")
    print(page)


if __name__ == "__main__":
    main()
