from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "skills" / "mimismart-assistant" / "scripts"
sys.path.insert(0, str(SCRIPTS))

from pnr_live_audit import live_audit  # noqa: E402


class FakeSsh:
    last_instance = None

    def __init__(
        self, target: dict, interactive: bool, timeout: int,
        control_dir: Path | None = None, identity_file: Path | None = None,
    ):
        self.target = target
        self.control_dir = control_dir
        self.identity_file = identity_file
        self.closed = False
        FakeSsh.last_instance = self

    def read(self, command: str, limit: int, timeout: int | None = None) -> bytes:
        if "cat -- /home/sh2/logic.xml" in command:
            return b'<smarthouse><area name="Corridor"><item type="lamp" addr="10:1" name="Main"/></area></smarthouse>'
        raise AssertionError(command)

    def close(self) -> bool:
        self.closed = True
        return True


class LiveAuditTests(unittest.TestCase):
    def test_live_audit_removes_temporary_project(self) -> None:
        base = Path(tempfile.mkdtemp(prefix="mimismart-live-test-")).resolve()
        try:
            output = base / "report.json"
            target = {"user": "root", "host": "192.0.2.10", "port": 12522, "destination": "root@192.0.2.10"}
            with patch("pnr_live_audit.ReadOnlySsh", FakeSsh):
                result = live_audit(target, output, "/home/sh2/logic.xml", False, 45, base)
            self.assertTrue(result["temporaryFilesRemoved"])
            self.assertFalse(result["remoteChanges"])
            report = json.loads(output.read_text(encoding="utf-8"))
            self.assertTrue(report["safety"]["temporaryFilesRemoved"])
            self.assertTrue(report["safety"]["sshConnectionClosed"])
            self.assertTrue(FakeSsh.last_instance.closed)
            self.assertEqual(FakeSsh.last_instance.control_dir.parent, base)
            self.assertEqual(report["scenarios"]["on_off_all"]["status"], "missing")
            self.assertEqual([path for path in base.iterdir() if path.name != "report.json"], [])
        finally:
            shutil.rmtree(base, ignore_errors=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
