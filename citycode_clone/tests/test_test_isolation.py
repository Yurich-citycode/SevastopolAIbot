"""Config guard tests; import-only, never starts a bot or reaches Telegram/Sheets."""
from __future__ import annotations

import os
import subprocess
import sys
import unittest
from pathlib import Path

BOT_DIR = Path(__file__).resolve().parents[1]


class TestIsolationConfigTests(unittest.TestCase):
    def run_config(self, overrides: dict[str, str]) -> subprocess.CompletedProcess[str]:
        env = os.environ.copy()
        for key in (
            "TG_TOKEN", "BOT_TOKEN", "SPREADSHEET_ID", "TEST_MODE", "STATE_FILE",
            "BACKUP_DIR", "PAYMENTS_ENABLED", "CHANNEL_PUBLISH_ENABLED", "ADMIN_ID",
        ):
            env.pop(key, None)
        env.update({
            "TEST_MODE": "1",
            "STATE_FILE": "state_test.json",
            "BACKUP_DIR": "backups_test",
            "PAYMENTS_ENABLED": "0",
            "CHANNEL_PUBLISH_ENABLED": "0",
        })
        env.update(overrides)
        code = (
            "import sevastopolaibot as b; "
            "print('SHEET=' + b.SPREADSHEET_ID); "
            "print('SAFE=' + str(b.citycode_isolation_ok()))"
        )
        return subprocess.run(
            [sys.executable, "-c", code], cwd=BOT_DIR, env=env,
            text=True, capture_output=True, check=False, timeout=30,
        )

    def test_test_mode_defaults_to_local_snapshot(self):
        result = self.run_config({})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("SHEET=\n", result.stdout)
        self.assertIn("SAFE=True", result.stdout)

    def test_known_live_sheet_ids_are_refused(self):
        for sheet_id in (
            "1ye3K2PuppKgmRtKdS6RHJLw3xOPKpwRv",
            "1Pg6js5B9VvZ00c-VPW_QNK9cvY12hRgM",
            "1bVwYo6LzUhQlbxHPV2SMxdyVLFEPXySh",
        ):
            with self.subTest(sheet_id=sheet_id):
                result = self.run_config({"SPREADSHEET_ID": sheet_id})
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("SHEET=\n", result.stdout)
                self.assertIn("SAFE=True", result.stdout)

    def test_side_effects_fail_closed(self):
        for key in ("PAYMENTS_ENABLED", "CHANNEL_PUBLISH_ENABLED"):
            with self.subTest(setting=key):
                result = self.run_config({key: "1"})
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("SAFE=False", result.stdout)

    def test_separate_test_sheet_is_allowed(self):
        result = self.run_config({"SPREADSHEET_ID": "dedicated-test-sheet-id"})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("SHEET=dedicated-test-sheet-id", result.stdout)
        self.assertIn("SAFE=True", result.stdout)

    def test_default_paths_fail_closed(self):
        for overrides in ({"STATE_FILE": "bot_state.json"}, {"BACKUP_DIR": "backups"}):
            with self.subTest(overrides=overrides):
                result = self.run_config(overrides)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("SAFE=False", result.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
