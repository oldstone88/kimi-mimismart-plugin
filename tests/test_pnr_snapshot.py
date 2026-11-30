from __future__ import annotations

import sys
import unittest
from pathlib import Path, PurePosixPath

SCRIPTS = Path(__file__).resolve().parents[1] / "skills" / "mimismart-assistant" / "scripts"
sys.path.insert(0, str(SCRIPTS))

from pnr_snapshot import ReadOnlySsh, parse_target, validate_remote_logic  # noqa: E402


class SnapshotTests(unittest.TestCase):
    def test_control_path_is_short_and_relative_to_temporary_directory(self) -> None:
        target = parse_target("root@192.0.2.10:12522", "root", 22)
        control_dir = Path("/workspace/.live-audit/.mimismart-live-example")
        ssh = ReadOnlySsh(target, True, 45, control_dir=control_dir)
        self.assertEqual(ssh.cwd, str(control_dir))
        self.assertIn("ControlPath=s-%C", ssh.options)
        self.assertNotIn(str(control_dir), " ".join(ssh.options))
        self.assertLess(len("s-" + "0" * 64), 104)

    def test_identity_file_is_selected_exclusively(self) -> None:
        target = parse_target("root@192.0.2.10:12522", "root", 22)
        key = Path("/Users/test/.ssh/object_key")
        ssh = ReadOnlySsh(target, False, 45, identity_file=key)
        self.assertIn("-i", ssh.options)
        self.assertIn(str(key), ssh.options)
        self.assertIn("IdentitiesOnly=yes", ssh.options)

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
