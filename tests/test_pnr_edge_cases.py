from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "skills" / "mimismart-assistant" / "scripts"
sys.path.insert(0, str(SCRIPTS))

from pnr_audit import Project, audit, load_template  # noqa: E402
from pnr_package import build_package  # noqa: E402


class PnrEdgeCaseTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = Path(tempfile.mkdtemp(prefix="mimismart-pnr-edge-"))
        self.logic = self.temp / "logic.xml"

    def tearDown(self) -> None:
        shutil.rmtree(self.temp, ignore_errors=True)

    def test_partial_onoff_keeps_counterpart_devices(self) -> None:
        self.logic.write_text("""<smarthouse>
          <area name="Комната">
            <item type="lamp" addr="10:1" name="Точки"/>
            <item type="lamp" addr="10:2" name="Бра"/>
          </area>
          <item type="script" addr="100:1" name="ВКЛ. Весь свет" path="3-ONOFFALL.txt" WHATDO="0" U00="10:2"/>
        </smarthouse>""", encoding="utf-8")
        (self.temp / "3-ONOFFALL.txt").write_text(load_template("on_off_all"), encoding="utf-8")
        report = audit(Project(self.logic, self.temp))
        self.assertEqual(report["scenarios"]["on_off_all"]["status"], "needs_review")
        output = self.temp / "out"
        build_package(self.logic, self.temp, output)
        root = ET.parse(output / "logic-proposed.xml").getroot()
        scripts = [item for item in root.iter("item") if item.attrib.get("path") == "3-ONOFFALL.txt"]
        self.assertEqual(len(scripts), 2)
        on = next(item for item in scripts if item.attrib["name"] == "ВКЛ. Весь свет")
        off = next(item for item in scripts if item.attrib["name"] == "ВЫКЛ. весь свет")
        self.assertEqual(on.attrib["WHATDO"], "1")
        self.assertEqual(off.attrib["WHATDO"], "0")
        self.assertEqual(off.attrib["U00"], "10:2")
        self.assertNotIn("U01", off.attrib)

    def test_base_script_outside_scenarios_needs_review(self) -> None:
        self.logic.write_text("""<smarthouse>
          <area name="Комната">
            <item type="lamp" addr="10:1" name="Точки"/>
            <item type="script" addr="100:1" name="Автоматизации" path="3-AUTOALL.txt" U00="10:1"/>
          </area>
        </smarthouse>""", encoding="utf-8")
        (self.temp / "3-AUTOALL.txt").write_text(load_template("automation"), encoding="utf-8")
        report = audit(Project(self.logic, self.temp))
        scenario = report["scenarios"]["automation"]
        self.assertEqual(scenario["status"], "needs_review")
        self.assertIn("base-scenario-area", {issue["code"] for issue in scenario["reviewIssues"]})

    def test_cross_zone_binding_becomes_question_not_proposal(self) -> None:
        self.logic.write_text("""<smarthouse>
          <area name="Кухня"><item type="leak-sensor" addr="10:1" name="Протечка"/></area>
          <area name="Ванная"><item type="valve" addr="20:1" name="Клапан" leak-sensors="10:1"/></area>
        </smarthouse>""", encoding="utf-8")
        report = audit(Project(self.logic, self.temp))
        self.assertEqual(report["bindings"]["proposals"], [])
        self.assertEqual(len(report["questions"]), 1)
        self.assertEqual(report["questions"][0]["kind"], "leak-cross-area")

    def test_floor_sensor_never_binds_to_normal_heating(self) -> None:
        self.logic.write_text("""<smarthouse>
          <area name="Кухня">
            <item type="temperature-sensor" addr="10:1" name="ТП"/>
            <item type="valve-heating" addr="20:1" name="Радиатор"/>
          </area>
        </smarthouse>""", encoding="utf-8")
        report = audit(Project(self.logic, self.temp))
        self.assertEqual(report["bindings"]["proposals"], [])
        self.assertEqual(report["bindings"]["notes"][0]["status"], "no_same_zone_target")


if __name__ == "__main__":
    unittest.main(verbosity=2)
