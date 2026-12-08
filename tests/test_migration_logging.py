"""마이그레이션 뒤에도 이미 생성된 파이프라인 로거를 유지한다(DB·API 호출 없음)."""
from pathlib import Path
import subprocess
import sys
import textwrap


def test_migration_keeps_existing_pipeline_logger_enabled():
    # fileConfig의 전역 로깅 변경을 다른 시험에 전파하지 않도록 자식 프로세스에서 확인한다.
    script = textwrap.dedent("""
        import runpy
        from contextlib import nullcontext
        from unittest.mock import patch
        from alembic import context
        from alembic.config import Config
        from pipeline import vlm

        assert not vlm.log.disabled
        with patch.object(context, 'config', Config('alembic.ini'), create=True), \
             patch.object(context, 'is_offline_mode', return_value=True), \
             patch.object(context, 'configure'), \
             patch.object(context, 'begin_transaction', return_value=nullcontext()), \
             patch.object(context, 'run_migrations'):
            runpy.run_path('migrations/env.py')
        assert not vlm.log.disabled
        vlm.log.warning('gemini-log-after-migration')
    """)
    result = subprocess.run([sys.executable, "-B", "-c", script],
                            cwd=Path(__file__).resolve().parents[1],
                            capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    assert "gemini-log-after-migration" in result.stderr
