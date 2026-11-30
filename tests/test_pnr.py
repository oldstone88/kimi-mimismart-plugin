from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "skills" / "mimismart-assistant" / "scripts"
sys.path.insert(0, str(SCRIPTS))

from pnr_audit import Project, audit, canonical_code, load_template  # noqa: E402
from pnr_package import build_package  # noqa: E402


FIXTURE_XML = """<smarthouse>
  <area name="setup">
    <item type="leak-sensor" addr="1:1" name="Протечка системная"/>
    <item type="valve" addr="2:1" name="Клапан системный"/>
  </area>
  <area name="Коридор">
    <item type="lamp" addr="10:1" name="Точки"/>
    <item type="dimer-lamp" addr="10:2" name="Бра"/>
  </area>
  <area name="Гостиная">
    <item type="door-sensor" addr="11:1" name="Окно"/>
    <item type="lamp" addr="11:2" name="Трековый свет"/>
    <item type="lamp" addr="11:3" name="Бра"/>
  </area>
  <area name="Ванная">
    <item type="leak-sensor" addr="20:1" name="Протечка"/>
    <item type="valve" addr="30:1" name="Вода"/>
    <item type="lamp" addr="21:1" name="Точки"/>
  </area>
  <area name="Кухня">
    <item type="leak-sensor" addr="20:2" name="Протечка"/>
    <item type="valve" addr="30:2" name="Вода"/>
    <item type="temperature-sensor" addr="40:1" name="Температура"/>
    <item type="valve-heating" addr="50:1" name="Радиатор"/>
    <item type="temperature-sensor" addr="40:2" name="ТП"/>
    <item type="valve-heating" addr="50:2" name="Тёплый пол"/>
  </area>
  <area name="Спальня">
    <item type="temperature-sensor" addr="40:3" name="Температура"/>
    <item type="valve-heating" addr="50:3" name="Радиатор 1"/>
    <item type="valve-heating" addr="50:4" name="Радиатор 2"/>
  </area>
  <area name="Зал">
    <item type="jalousie" addr="60:1" name="Штора 1"/>
    <item type="jalousie" addr="60:2" name="Штора 2"/>
    <item type="motion-sensor" addr="70:1" name="Движение"/>
    <item type="lamp" addr="61:1" name="Точки"/>
  </area>
</smarthouse>
"""


class PnrTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = Path(tempfile.mkdtemp(prefix="mimismart-pnr-test-"))
        self.project_dir = self.temp / "project"
        self.project_dir.mkdir()
        self.logic = self.project_dir / "logic.xml"
        self.logic.write_text(FIXTURE_XML, encoding="utf-8")

    def tearDown(self) -> None:
        shutil.rmtree(self.temp, ignore_errors=True)

    def test_missing_audit_and_package(self) -> None:
        original_hash = hashlib.sha256(self.logic.read_bytes()).hexdigest()
        project = Project(self.logic, self.project_dir)
        report = audit(project)
        self.assertEqual(report["scenarios"]["automation"]["status"], "missing")
        self.assertEqual(report["scenarios"]["on_off_all"]["status"], "missing")
        self.assertEqual(report["scenarios"]["master_jalousie"]["status"], "missing")
        self.assertEqual(report["scenarios"]["cleaning"]["status"], "missing")
        self.assertEqual(report["scenarios"]["security"]["status"], "needs_review")
        self.assertEqual(report["scenarios"]["presence"]["status"], "missing")
        self.assertEqual(len(report["scenarios"]["presence"]["selectedLights"]), 2)
        self.assertEqual(len(report["bindings"]["proposals"]), 4)
        self.assertNotIn("1:1", json.dumps(report["bindings"], ensure_ascii=False))
        self.assertTrue(any(q["kind"] == "temperature-ambiguous" for q in report["questions"]))
        self.assertTrue(any(q["kind"] == "presence-window-zones" for q in report["questions"]))

        output = self.temp / "package"
        result = build_package(self.logic, self.project_dir, output)
        self.assertTrue(result["backupVerified"])
        self.assertFalse(result["applied"])
        self.assertEqual(result["actions"], 6)
        self.assertEqual(hashlib.sha256(self.logic.read_bytes()).hexdigest(), original_hash)
        package_report = json.loads((output / "report.json").read_text(encoding="utf-8"))
        self.assertTrue(package_report["backup"]["verified"])
        self.assertTrue(package_report["safety"]["sourceSha256VerifiedAfterBuild"])
        self.assertTrue((output / "logic.diff").is_file())
        self.assertTrue((output / "logic-proposed.xml").is_file())
        for filename in ("3-AUTOALL.txt", "3-ONOFFALL.txt", "3-masterJal.txt", "3-cleaning.txt", "3-prisutstvie.txt"):
            self.assertTrue((output / filename).is_file(), filename)
        self.assertFalse((output / "3-security.txt").exists())
        proposed = ET.parse(output / "logic-proposed.xml").getroot()
        valves = {item.attrib.get("addr"): item for item in proposed.iter("item")}
        self.assertEqual(valves["30:1"].attrib.get("leak-sensors"), "20:1")
        self.assertEqual(valves["50:1"].attrib.get("temperature-sensors"), "40:1")
        self.assertEqual(valves["50:2"].attrib.get("temperature-sensors"), "40:2")
        self.assertNotIn("leak-sensors", valves["2:1"].attrib)
        base_paths = {"3-AUTOALL.txt", "3-ONOFFALL.txt", "3-masterJal.txt", "3-cleaning.txt", "3-prisutstvie.txt"}
        base_elements = [element for element in proposed.iter() if element.attrib.get("path") in base_paths]
        parents = {child: parent for parent in proposed.iter() for child in parent}
        self.assertEqual(len(base_elements), 6)
        for element in base_elements:
            self.assertEqual(parents[element].tag, "area")
            self.assertEqual(parents[element].attrib.get("name"), "Сценарии")
        for action in package_report["actions"]:
            if action.get("validation"):
                self.assertEqual(action["validation"]["errors"], 0, action["description"])

    def test_exact_cleaning_is_fixed_but_original_is_untouched(self) -> None:
        code = load_template("cleaning")
        (self.project_dir / "3-cleaning.txt").write_text(code, encoding="utf-8")
        root = ET.parse(self.logic).getroot()
        ET.SubElement(root, "item", {
            "type": "script", "addr": "100:1", "name": "Уборка",
            "path": "3-cleaning.txt", "TIME": "10800", "LEAK00": "20:1",
            "K00": "30:1", "K01": "30:2",
        })
        self.logic.write_bytes(ET.tostring(root, encoding="utf-8"))
        original_code = (self.project_dir / "3-cleaning.txt").read_bytes()
        report = audit(Project(self.logic, self.project_dir))
        self.assertEqual(report["scenarios"]["cleaning"]["status"], "needs_review")
        output = self.temp / "cleaning-package"
        build_package(self.logic, self.project_dir, output)
        fixed = (output / "proposed-scripts" / "3-cleaning.txt").read_text(encoding="utf-8")
        self.assertIn("#ifdef K01 if(([K01.0]&1)==1)", fixed)
        self.assertIn("#ifdef LEAK00 setStatus(LEAK00", fixed)
        self.assertIn('desc:"Задержка, с"', fixed)
        self.assertEqual((self.project_dir / "3-cleaning.txt").read_bytes(), original_code)
        self.assertTrue((output / "backup" / "scripts" / "3-cleaning.txt").is_file())

    def test_custom_cleaning_is_not_replaced(self) -> None:
        (self.project_dir / "3-cleaning.txt").write_text(load_template("cleaning") + "\n// Пользовательская правка\n", encoding="utf-8")
        root = ET.parse(self.logic).getroot()
        ET.SubElement(root, "item", {
            "type": "script", "addr": "100:1", "name": "Уборка",
            "path": "3-cleaning.txt", "TIME": "10800", "LEAK00": "20:1", "K00": "30:1",
        })
        self.logic.write_bytes(ET.tostring(root, encoding="utf-8"))
        output = self.temp / "custom-package"
        build_package(self.logic, self.project_dir, output)
        self.assertFalse((output / "proposed-scripts" / "3-cleaning.txt").exists())
        report = json.loads((output / "report.json").read_text(encoding="utf-8"))
        self.assertTrue(any("отличается от эталона" in item for item in report["skipped"]))

    def test_adapted_templates_follow_global_variable_rules(self) -> None:
        presence, _ = canonical_code("presence")
        self.assertNotIn("u8 res =", presence)
        self.assertNotIn("for(u8 i=", presence)
        self.assertIn("#ifdef L9 setStatus(L9, k[9]); #endif", presence)
        master, _ = canonical_code("master_jalousie")
        self.assertNotIn("count=9", master)
        self.assertNotIn("srvError", master)
        self.assertIn("if(count>=maxCurtains)", master)

    def test_empty_project_is_not_applicable(self) -> None:
        self.logic.write_text("<smarthouse/>", encoding="utf-8")
        report = audit(Project(self.logic, self.project_dir))
        self.assertTrue(all(s["status"] == "not_applicable" for s in report["scenarios"].values()))
        result = build_package(self.logic, self.project_dir, self.temp / "empty-package")
        self.assertEqual(result["actions"], 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
