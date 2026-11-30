from __future__ import annotations

import sys
import unittest
from pathlib import Path, PurePosixPath

SCRIPTS = Path(__file__).resolve().parents[1] / "skills" / "mimismart-assistant" / "scripts"
sys.path.insert(0, str(SCRIPTS))

from pnr_snapshot import parse_target, validate_remote_logic  # noqa: E402


class SnapshotTests(unittest.TestCase):
    def test_target_with_port(self) -> None:
        target = parse_target("root@192.0.2.10:12522", "root", 22)
        self.assertEqual(target["destination"], "root@192.0.2.10")
        self.assertEqual(target["port"], 12522)

    def test_default_user_and_port(self) -> None:
        target = parse_target("stand.example.com", "root", 12522)
        self.assertEqual(target["destination"], "root@stand.example.com")
        self.assertEqual(target["port"], 12522)

    def test_unsafe_targets_are_rejected(self) -> None:
        for value in ("root@host:70000", "root@host;id", "root@host path", ""):
            with self.subTest(value=value), self.assertRaises(ValueError):
                parse_target(value, "root", 22)

    def test_remote_logic_must_be_safe(self) -> None:
        self.assertEqual(str(validate_remote_logic("/opt/mimi/logic.xml")), "/opt/mimi/logic.xml")
        for value in ("logic.xml", "/tmp/../logic.xml", "/tmp/other.xml"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                validate_remote_logic(value)


if __name__ == "__main__":
    unittest.main(verbosity=2)
