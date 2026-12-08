"""누끼 워커(큐 cutout) 기동 전 점검 — 가중치 · 의존성이 측정한 그대로인지 보고, 아니면 워커를 띄우지 않는다.

왜 따로 두나: rembg 2.0.87 은 가중치 파일이 모델 폴더에 **있으면 해시를 보지 않고 그대로 읽는다**(`BaseSession.resolve_existing` →
`download_models` 가 그 경로를 돌려줌 — MD5 대조는 파일이 없어 내려받을 때만). 그래서 손상되거나 다른 파일이 있으면
- 읽을 수 없는 파일: 세션 생성 예외 → 누끼 단계 전체 실패(internal) — 크롭 대체가 아니라 N4 오류
- 읽히는 다른 모델: 누끼가 정상(`done`)으로 기록된다
가 된다. 이 점검은 워커가 큐를 받기 전에 크기 · SHA-256 을 대조해 그런 상태로 기동하지 않게 한다. 파일이 없을 때의 작업 중 동작
(`CutoutModelNotAvailable` → 사진마다 failed · 크롭 · `implementation.cutout_unavailable`)은 바꾸지 않는다.

내려받지 않는다: 이 모듈은 네트워크를 쓰지 않고, `--load` 의 세션 생성도 파일이 있을 때만 한다(없으면 그 전에 실패).

점검(하나라도 어기면 종료 코드 1):
1. `REMBG_HOME` = 절대 경로, `U2NET_HOME` 없음(rembg 는 U2NET_HOME 을 먼저 본다 — 측정 조건은 REMBG_HOME 만).
2. 파이프라인 설정 `aplus_cutout.model` 이 아래 고정표에 있다.
3. 가중치 = `<REMBG_HOME>/models/<모델>/<파일>` — 일반 파일 · 실제 경로가 REMBG_HOME 안 · 크기 · SHA-256 일치.
4. 그 파일이 읽기 전용 파일 시스템에 있다(컨테이너 `:ro` 마운트).
5. 설치된 rembg · onnxruntime 판이 `pipeline/requirements-cutout.txt` 고정값과 같다.
6. (`--load`) 파이프라인 어댑터(`pipeline.aplus.cutout.RembgMatting`)로 세션을 실제로 만들어 같은 파일을 읽는지 · provider 를 본다.
   측정값: 로딩 약 37초 · 상주 메모리 약 2.2GiB(⑪ C4, 2026-12-07). 기본 기동 점검에는 넣지 않는다.

  python -m app.cutout_preflight            # 워커 명령 앞에서: ... && exec python -m celery ... -Q cutout --pool=solo
  python -m app.cutout_preflight --load     # 배포 확인 단계에서 한 번
"""
from __future__ import annotations

import argparse
import hashlib
import os
import re
import sys
from dataclasses import dataclass
from importlib import metadata
from pathlib import Path
from typing import Any, Callable, Mapping


@dataclass(frozen=True)
class WeightPin:
    file: str
    size: int
    sha256: str
    source: str


# 측정에서 내려받아 크기 · SHA-256 · MD5 를 대조한 파일(⑪ C3 2026-12-07 — rembg 공개 릴리스 v0.0.0 BiRefNet-general-epoch_244.onnx,
# MD5 7a35a0141cbbc80de11d9c9a28f52697 = rembg 2.0.87 birefnet_general.py 의 내려받기 대조값). 이 표에 없는 모델은 기동하지 않는다.
KNOWN_WEIGHTS: dict[str, WeightPin] = {
    "birefnet-general": WeightPin(
        file="birefnet-general.onnx",
        size=972_666_916,
        sha256="58f621f00f5d756097615970a88a791584600dcf7c45b18a0a6267535a1ebd3c",
        source="https://github.com/danielgatis/rembg/releases/download/v0.0.0/BiRefNet-general-epoch_244.onnx",
    ),
}
PINNED_PACKAGES = ("rembg", "onnxruntime")
REQUIREMENTS = Path(__file__).resolve().parent.parent / "pipeline" / "requirements-cutout.txt"


def pinned_versions(path: Path = REQUIREMENTS) -> dict[str, str]:
    """requirements-cutout.txt 의 `이름==판` 줄(주석 · -r 줄 제외)."""
    out: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        m = re.match(r"^\s*([A-Za-z0-9_.-]+)\s*==\s*([^\s#;]+)", line)
        if m:
            out[m.group(1).lower()] = m.group(2)
    return out


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _is_readonly(path: Path) -> bool | None:
    """그 파일이 있는 파일 시스템이 읽기 전용인가. 판단할 수 없는 환경(statvfs 없음)이면 None."""
    flag = getattr(os, "ST_RDONLY", None)
    if flag is None or not hasattr(os, "statvfs"):
        return None
    return bool(os.statvfs(path).f_flag & flag)


def _model_name() -> str:
    from app.ai_adapters import _load_cfg

    return str(_load_cfg()["aplus_cutout"]["model"])


def _installed(name: str) -> str | None:
    try:
        return metadata.version(name)
    except metadata.PackageNotFoundError:
        return None


def check(env: Mapping[str, str] | None = None, *, model: str | None = None, load: bool = False,
          readonly: Callable[[Path], bool | None] = _is_readonly, installed: Callable[[str], str | None] = _installed,
          requirements: Path = REQUIREMENTS) -> tuple[list[str], dict[str, Any]]:
    """(실패 목록, 확인한 값). 실패 목록이 비어야 통과다."""
    env = os.environ if env is None else env
    errors: list[str] = []
    info: dict[str, Any] = {}
    home = env.get("REMBG_HOME", "")
    if env.get("U2NET_HOME"):
        errors.append("U2NET_HOME 이 설정돼 있다 — rembg 가 REMBG_HOME 대신 그 폴더를 본다. 비워 둔다")
    if not home or not os.path.isabs(home):
        errors.append(f"REMBG_HOME 이 절대 경로가 아니다({home!r}) — 가중치 읽기 전용 마운트 경로를 넣는다")
    try:
        model = model if model is not None else _model_name()
    except Exception as e:  # noqa: BLE001 — 설정을 못 읽으면 기동하지 않는다
        errors.append(f"파이프라인 설정 aplus_cutout.model 을 읽을 수 없다: {e.__class__.__name__}: {e}")
        model = None
    info["model"] = model
    pin = KNOWN_WEIGHTS.get(model) if model else None
    if model and pin is None:
        errors.append(f"aplus_cutout.model={model!r} 의 고정 가중치(크기 · SHA-256)가 없다 — 측정한 모델만 기동한다")
    if pin is not None and home and os.path.isabs(home):
        path = Path(home) / "models" / str(model) / pin.file
        info["weights"] = str(path)
        if not path.is_file() or path.is_symlink():
            errors.append(f"가중치 파일이 없다(또는 일반 파일이 아니다): {path} — 내려받지 않는다. 마운트를 확인한다")
        else:
            real = path.resolve()
            if not str(real).startswith(str(Path(home).resolve()) + os.sep):
                errors.append(f"가중치 실제 경로가 REMBG_HOME 밖이다: {real}")
            size = path.stat().st_size
            info["size"] = size
            if size != pin.size:
                errors.append(f"가중치 크기 {size} ≠ 고정값 {pin.size} — 다른 파일이다")
            else:
                digest = _sha256(path)
                info["sha256"] = digest
                if digest != pin.sha256:
                    errors.append(f"가중치 SHA-256 {digest} ≠ 고정값 {pin.sha256} — 다른 파일이다")
            ro = readonly(path)
            info["readonly"] = ro
            if ro is not True:
                errors.append(f"가중치가 읽기 전용 파일 시스템에 있지 않다(readonly={ro}) — 컨테이너에 :ro 로 마운트한다")
    want = pinned_versions(requirements)
    for name in PINNED_PACKAGES:
        got = installed(name)
        info[f"{name}_version"] = got
        if want.get(name) is None:
            errors.append(f"{requirements.name} 에 {name} 고정값이 없다")
        elif got != want[name]:
            errors.append(f"{name} 설치 판 {got} ≠ 고정값 {want[name]}")
    if load and not errors:
        try:
            from pipeline.aplus.cutout import RembgMatting

            m = RembgMatting(str(model))
            info["matting"] = dict(m.config)
            if Path(m.config["weights"]).resolve() != Path(info["weights"]).resolve():
                errors.append(f"rembg 가 다른 가중치를 읽었다: {m.config['weights']}")
            if "CPUExecutionProvider" not in m.config.get("providers", []):
                errors.append(f"onnxruntime provider 에 CPU 가 없다: {m.config.get('providers')}")
        except Exception as e:  # noqa: BLE001
            errors.append(f"세션을 만들 수 없다: {e.__class__.__name__}: {e}")
    return errors, info


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="누끼 워커 기동 전 점검(가중치 · 의존성). 내려받지 않는다.")
    p.add_argument("--load", action="store_true", help="세션까지 실제로 만든다(약 37초 · 약 2.2GiB)")
    args = p.parse_args(argv)
    errors, info = check(load=args.load)
    for k, v in info.items():
        print(f"[cutout-preflight] {k}={v}")
    if errors:
        for e in errors:
            print(f"[cutout-preflight] FAIL {e}", file=sys.stderr)
        print("[cutout-preflight] 결과: 실패 — 누끼 워커를 띄우지 않는다", file=sys.stderr)
        return 1
    print("[cutout-preflight] 결과: 통과")
    return 0


if __name__ == "__main__":
    sys.exit(main())
