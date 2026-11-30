from __future__ import annotations

import sys
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "skills" / "mimismart-assistant" / "scripts"
sys.path.insert(0, str(SCRIPTS))

from pnr_snapshot import discover_logic  # noqa: E402


class FakeSsh:
    timeout = 180

    def __init__(self) -> None:
        self.received_timeout = None

    def read(self, command: str, limit: int, timeout: int | None = None) -> bytes:
        self.received_timeout = timeout
        return b"/home/sh2/logic.xml\n"


class DiscoveryTests(unittest.TestCase):
    def test_discovery_uses_configured_timeout(self) -> None:
        ssh = FakeSsh()
        self.assertEqual(str(discover_logic(ssh)), "/home/sh2/logic.xml")
        self.assertEqual(ssh.received_timeout, 180)


if __name__ == "__main__":
    unittest.main(verbosity=2)
