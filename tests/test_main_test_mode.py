"""Safety checks for running the canonical bot source as an isolated TEST instance."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _run_config(*, extra_env: dict[str, str] | None = None, code: str = "import sevastopolaibot as b; print(b.TEST_MODE, b.SPREADSHEET_ID, b.STATE_FILE, b.ROUTE_DB_PATH, b.ECOSYSTEM_DB_PATH, b.BACKUP_DIR, b.MINIAPP_HTTP_PORT)") -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    for key in ("TEST_MODE", "TEST_DATA_DIR", "SPREADSHEET_ID", "STATE_FILE", "ROUTE_DB_FILE",
                "ECOSYSTEM_DB_PATH", "BACKUP_DIR", "LOCAL_XLSX_PATH", "MINIAPP_URL", "MINIAPP_API_URL", "MINIAPP_HTTP_PORT"):
        env.pop(key, None)
    env["ENV_FILE"] = os.devnull
    if extra_env:
        env.update(extra_env)
    return subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env,
                          text=True, capture_output=True, check=False)


def test_test_mode_defaults_to_local_data_and_test_port(tmp_path: Path) -> None:
    result = _run_config(extra_env={"TEST_MODE": "1", "TEST_DATA_DIR": str(tmp_path)})
    assert result.returncode == 0, result.stderr
    assert "True  " in result.stdout
    assert str(tmp_path / "bot_state.json") in result.stdout
    assert str(tmp_path / "route_data.sqlite3") in result.stdout
    assert str(tmp_path / "ecosystem.sqlite3") in result.stdout
    assert str(tmp_path / "backups") in result.stdout
    assert result.stdout.strip().endswith("8788")


def test_external_workbook_defaults_beside_absolute_state_file(tmp_path: Path) -> None:
    state_file = tmp_path / "bot_state.json"
    result = _run_config(extra_env={"STATE_FILE": str(state_file)},
                         code="import sevastopolaibot as b; print(b.LOCAL_XLSX)")
    assert result.returncode == 0, result.stderr
    assert Path(result.stdout.strip()) == tmp_path / "Sevastopol AI База.xlsx"


def test_external_workbook_path_can_be_overridden(tmp_path: Path) -> None:
    external = tmp_path / "private" / "current.xlsx"
    result = _run_config(extra_env={"STATE_FILE": str(tmp_path / "bot_state.json"),
                                    "LOCAL_XLSX_PATH": str(external)},
                         code="import sevastopolaibot as b; print(b.LOCAL_XLSX)")
    assert result.returncode == 0, result.stderr
    assert Path(result.stdout.strip()) == external


def test_test_mode_refuses_live_sheet_ids() -> None:
    result = _run_config(extra_env={"TEST_MODE": "1", "SPREADSHEET_ID": "1ye3K2PuppKgmRtKdS6RHJLw3xOPKpwRv"})
    assert result.returncode != 0
    assert "TEST_MODE refuses the production Google Sheets ID" in result.stderr


def test_test_mode_refuses_production_storage_root(tmp_path: Path) -> None:
    code = "import sevastopolaibot as b"
    result = _run_config(extra_env={"TEST_MODE": "1", "TEST_DATA_DIR": "/var/lib/sevastopol-ai-bot"}, code=code)
    assert result.returncode != 0
    assert "TEST_MODE data root must be isolated" in result.stderr


def test_test_mode_refuses_state_outside_test_data_root(tmp_path: Path) -> None:
    result = _run_config(extra_env={"TEST_MODE": "1", "TEST_DATA_DIR": str(tmp_path),
                                   "STATE_FILE": str(tmp_path.parent / "shared-state.json")})
    assert result.returncode != 0
    assert "TEST_MODE requires STATE_FILE to stay under" in result.stderr


def test_normal_mode_keeps_existing_live_defaults() -> None:
    result = _run_config()
    assert result.returncode == 0, result.stderr
    assert "False 1ye3K2PuppKgmRtKdS6RHJLw3xOPKpwRv bot_state.json" in result.stdout
    assert result.stdout.strip().endswith("8787")
