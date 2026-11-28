"""측정 전용 프로세스 진입점. 승인 옵션 없이는 제품 코드를 로드하지 않는다."""
import argparse
from pathlib import Path
import sys
import json


def main():
    parser = argparse.ArgumentParser(description="격리 baseline 작업 프로세스")
    parser.add_argument("run", type=Path)
    mode=parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--execute-models", action="store_true")
    mode.add_argument("--check-paths", action="store_true")
    mode.add_argument('--verify-transition',action='store_true')
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from tools.baseline.path_preflight import check_paths
    report=check_paths(args.run)
    if args.check_paths:
        if args.report:
            with args.report.open("x",encoding="utf-8") as f:json.dump(report,f,ensure_ascii=False,indent=2)
        print(json.dumps({k:v for k,v in report.items() if k!="files"},ensure_ascii=True))
        return
    from tools.baseline.be import _run_prepared
    if args.verify_transition:
        from unittest.mock import patch
        from google.genai.models import Models
        with patch.object(Models,'generate_content',side_effect=AssertionError('비과금 진입점: 모델 호출 금지')) as model:
            _run_prepared(args.run,True,verify_transition=True)
            model.assert_not_called()
    else:
        _run_prepared(args.run, args.execute_models)


if __name__ == "__main__":
    main()
