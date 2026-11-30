#!/usr/bin/env python3
from __future__ import annotations

import argparse
import difflib
import hashlib
import json
import re
import shutil
import uuid
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

from pnr_audit import (
    LIGHT_TYPES, Project, SCENARIOS, adapt_code, area_text, audit, canonical_code,
    is_scenario_area, is_system_area, load_template, local_tag, normalize,
    public_device, source_commit,
)
from validate_script import validate


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def address_sort(device: dict) -> tuple[int, int, str]:
    try:
        device_id, sub_id = device["addr"].split(":", 1)
        return int(device_id), int(sub_id), device["name"]
    except (ValueError, AttributeError):
        return 9999, 999, device.get("name", "")


def new_script_address(used: set[str]) -> str:
    for device_id in range(2000, 0, -1):
        for sub_id in range(250, 0, -1):
            address = f"{device_id}:{sub_id}"
            if address not in used:
                used.add(address)
                return address
    raise ValueError("Не удалось найти свободный адрес скрипта")


def new_import_id(used: set[str]) -> str:
    for device_id in range(2000, 0, -1):
        if str(device_id) not in used:
            used.add(str(device_id))
            return str(device_id)
    raise ValueError("Не удалось найти свободный ID import-script")


def parameters_for_missing(project: Project, report: dict, key: str) -> list[dict] | None:
    def numbered(devices: list[dict], prefix: str, digits: int = 2) -> dict:
        return {f"{prefix}{index:0{digits}d}": device["addr"] for index, device in enumerate(devices)}

    if key == "automation":
        base_scripts = {script["addr"] for key_name in SCENARIOS for script in project.matched(key_name) if script["addr"]}
        devices = [
            d for d in project.devices
            if d["addr"] and d["addr"] not in base_scripts
            and d["type"] in LIGHT_TYPES | {"script", "virtual"}
            and not is_system_area(d["area_path"])
        ]
        devices.sort(key=address_sort)
        if not devices or len(devices) > 100:
            return None
        return [{"name": "Автоматизации", "parameters": numbered(devices, "U")}]
    if key == "on_off_all":
        devices = [d for d in project.devices if d["type"] in LIGHT_TYPES and d["addr"] and not is_system_area(d["area_path"])]
        devices.sort(key=address_sort)
        if not devices or len(devices) > 100:
            return None
        units = numbered(devices, "U")
        return [
            {"name": "ВКЛ. Весь свет", "parameters": {**units, "WHATDO": "1"}},
            {"name": "ВЫКЛ. весь свет", "parameters": {**units, "WHATDO": "0"}},
        ]
    if key == "master_jalousie":
        devices = [
            d for d in project.devices
            if d["addr"] and not is_system_area(d["area_path"])
            and (d["type"] == "jalousie" or (d["type"] == "virtual" and "jalousie" in normalize(d["sub_type"])))
        ]
        devices.sort(key=address_sort)
        if not devices or len(devices) > 9:
            return None
        parameters = {f"SLAVE{index:02d}": device["addr"] for index, device in enumerate(devices, 1)}
        parameters.update({"NAME": "Мастер штора", "JALOUSIE": "%TARGET%:%SUBID%"})
        return [{"name": "Мастер штора", "parameters": parameters, "kind": "import-script"}]
    if key == "cleaning":
        leaks = sorted(project.active("leak-sensor"), key=address_sort)
        valves = sorted(project.active("valve"), key=address_sort)
        if not leaks or len(leaks) > 25 or len(valves) > 4:
            return None
        parameters = {"TIME": "10800"}
        parameters.update(numbered(leaks, "LEAK"))
        parameters.update(numbered(valves, "K"))
        return [{"name": "Уборка", "parameters": parameters}]
    if key == "presence":
        lights = report["scenarios"]["presence"].get("selectedLights", [])
        if not lights or len(lights) > 10:
            return None
        parameters = {f"L{index}": device["addr"] for index, device in enumerate(lights)}
        return [{"name": "Имитация присутствия", "parameters": parameters}]
    return None


def markdown_report(report: dict) -> str:
    labels = {
        "present": "есть", "partial": "неполный", "missing": "отсутствует",
        "not_applicable": "неприменимо", "needs_review": "нужна проверка",
    }
    lines = [
        "# Отчёт базовой ПНР MimiSmart", "",
        "Это пакет предложений, а не подтверждение применения на контроллере.", "",
        f"- Исходный SHA-256: `{report['source']['sha256']}`",
        f"- Резервная копия: `{report['backup']['file']}`",
        f"- SHA-256 копии: `{report['backup']['sha256']}`",
        f"- Копия перечитана и проверена: **{'да' if report['backup']['verified'] else 'нет'}**",
        f"- Commit эталонов: `{report['examplesCommit'] or 'неизвестен'}`", "",
        "## Сценарии", "", "| Сценарий | Статус |", "|---|---|",
    ]
    for scenario in report["scenarios"].values():
        lines.append(f"| {scenario['title']} | {labels.get(scenario['status'], scenario['status'])} |")
    lines.extend(["", "## Предлагаемые действия", ""])
    if report["actions"]:
        for action in report["actions"]:
            lines.append(f"- **{action['scenario']}**: {action['description']}")
            if action.get("validation"):
                validation = action["validation"]
                lines.append(f"  - Статическая проверка: ошибок {validation['errors']}, предупреждений {validation['warnings']}.")
    else:
        lines.append("Автоматических изменений не предложено.")
    lines.extend(["", "## Привязки датчиков", ""])
    if report["bindings"]["proposals"]:
        for binding in report["bindings"]["proposals"]:
            lines.append(
                f"- `{binding['sensor']['addr']}` → `{binding['valve']['addr']}` "
                f"через `{binding['attribute']}`; зона: {binding['sensor']['area'] or 'корень'}."
            )
    else:
        lines.append("Новых однозначных привязок нет.")
    lines.extend(["", "## Пропущено и требует внимания", ""])
    if report["skipped"]:
        for item in report["skipped"]:
            lines.append(f"- {item}")
    else:
        lines.append("Нет.")
    if report["questions"]:
        lines.extend(["", "## Вопросы перед применением", ""])
        for question in report["questions"]:
            lines.append(f"- {question['message']}")
            for zone in question.get("zones", []):
                lines.append(f"  - {zone['area']}: {zone['question']}")
    lines.extend([
        "", "## Ограничения", "",
        "- Исходный `logic.xml` не изменён; удалённое применение не выполнялось.",
        "- Статическая проверка не заменяет штатную компиляцию MimiSmart.",
        "- Перед применением нужны новый удалённый backup, повторная сверка SHA-256 и явное подтверждение плана.",
        "- После применения потребуется безопасная проверка ручного управления и аварийных состояний.",
        "",
    ])
    return "\n".join(lines)


def build_package(logic: Path, scripts_dir: Path, output: Path) -> dict:
    output = output.resolve()
    if output.exists() and any(output.iterdir()):
        raise ValueError("Каталог результата не пуст; выберите новый каталог")
    output.parent.mkdir(parents=True, exist_ok=True)
    staging = output.with_name(f".{output.name}.tmp-{uuid.uuid4().hex}")
    project = Project(logic, scripts_dir)
    report = audit(project)
    report["actions"] = []
    report["skipped"] = []
    source_hash = sha256(project.original_bytes)
    used_addresses = {d["addr"] for d in project.devices if d["addr"]}
    used_ids = {script["id"] for script in project.scripts if script["id"]}
    used_ids.update(address.split(":", 1)[0] for address in used_addresses if ":" in address)
    scenario_areas = [
        element for element in project.root.iter()
        if local_tag(element) == "area" and is_scenario_area((element.attrib.get("name", ""),))
    ]
    insert_parent: ET.Element | None = None

    def scenario_insert_parent() -> ET.Element:
        nonlocal insert_parent
        if insert_parent is not None:
            return insert_parent
        if len(scenario_areas) > 1:
            raise ValueError("Найдено несколько областей «Сценарии»; выберите нужную вручную")
        if scenario_areas:
            insert_parent = scenario_areas[0]
        else:
            insert_parent = ET.Element("area", {"name": "Сценарии"})
            project.root.append(insert_parent)
        return insert_parent

    generated_paths: dict[str, Path] = {}
    auto_address = next((s["addr"] for s in project.matched("automation") if s["addr"]), "")

    try:
        staging.mkdir(parents=True)
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        backup = staging / "backup" / f"logic-{timestamp}.xml"
        backup.parent.mkdir(parents=True)
        backup.write_bytes(project.original_bytes)
        backup_hash = sha256(backup.read_bytes())
        verified = backup_hash == source_hash
        if not verified:
            raise ValueError("SHA-256 резервной копии не совпал с исходником")
        (backup.parent / f"logic-{timestamp}.sha256").write_text(f"{backup_hash}  {backup.name}\n", encoding="utf-8")
        report["backup"] = {
            "file": str(backup.relative_to(staging)), "sha256": backup_hash, "verified": True,
        }

        for key, definition in SCENARIOS.items():
            scenario = report["scenarios"][key]
            scripts = project.matched(key)
            code = ""
            fixes: list[str] = []
            if scripts:
                exact_templates = []
                for script in scripts:
                    existing_code, error = project.code(script)
                    exact_templates.append(bool(existing_code) and existing_code == load_template(key))
                if not all(exact_templates):
                    if scenario["status"] in {"needs_review", "partial"}:
                        report["skipped"].append(
                            f"{definition['title']}: существующий файл отличается от эталона или неполон; пользовательские изменения не заменялись"
                        )
                    continue
                code, fixes = canonical_code(key)
                for index, script in enumerate(scripts):
                    old_code, _ = project.code(script)
                    new_code, _ = adapt_code(key, old_code)
                    if new_code != old_code:
                        original_path = project.resolve_script(script)
                        backup_script = staging / "backup" / "scripts" / script["path"].lstrip("/")
                        backup_script.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(original_path, backup_script)
                        proposed_path = staging / "proposed-scripts" / script["path"].lstrip("/")
                        write_text(proposed_path, new_code)
                        diff = "\n".join(difflib.unified_diff(
                            old_code.splitlines(), new_code.splitlines(),
                            fromfile=f"original/{script['path']}", tofile=f"proposed/{script['path']}", lineterm="",
                        )) + "\n"
                        write_text(staging / "changes" / f"{key}-{index}.diff", diff)
                        validation = validate(new_code, str(project.logic_path))
                        report["actions"].append({
                            "scenario": definition["title"], "kind": "fix-script",
                            "description": f"Исправить {script['path']}: " + "; ".join(fixes),
                            "file": str(proposed_path.relative_to(staging)), "validation": validation,
                        })
                if key == "automation" and scenario["status"] == "partial":
                    parameters = parameters_for_missing(project, report, key)
                    if parameters:
                        scripts[0]["element"].attrib.update(parameters[0]["parameters"])
                        report["actions"].append({
                            "scenario": definition["title"], "kind": "update-parameters",
                            "description": "Заполнить U00…U99 однозначно выбранными устройствами",
                        })
                if key == "on_off_all":
                    on = [s for s in scripts if normalize(s["name"]).startswith("вкл")]
                    off = [s for s in scripts if normalize(s["name"]).startswith("выкл")]
                    for group, expected in ((on, "1"), (off, "0")):
                        for script in group:
                            if script["element"].attrib.get("WHATDO") != expected:
                                script["element"].attrib["WHATDO"] = expected
                                report["actions"].append({
                                    "scenario": definition["title"], "kind": "update-parameters",
                                    "description": f"У {script['name']} установить WHATDO={expected}",
                                })
                    if not on or not off:
                        units = parameters_for_missing(project, report, key)
                        if units:
                            missing_group = units[0] if not on else units[1]
                            counterpart = off[0] if not on else on[0]
                            existing_units = {
                                name: value for name, value in counterpart["attributes"].items()
                                if re.fullmatch(r"U\d{2}", name)
                            }
                            if existing_units:
                                missing_group["parameters"] = {
                                    **existing_units, "WHATDO": missing_group["parameters"]["WHATDO"],
                                }
                            if auto_address:
                                missing_group["parameters"]["AUTO"] = auto_address
                            address = new_script_address(used_addresses)
                            attributes = {
                                "type": "script", "addr": address, "name": missing_group["name"],
                                "path": definition["file"], **missing_group["parameters"],
                            }
                            element = ET.Element("item", attributes)
                            scenario_insert_parent().append(element)
                            generated_paths[key] = staging / definition["file"]
                            write_text(generated_paths[key], code)
                            report["actions"].append({
                                "scenario": definition["title"], "kind": "add-script",
                                "description": f"Добавить {missing_group['name']} ({address})",
                                "file": definition["file"],
                            })
                continue

            if scenario["status"] != "missing":
                if scenario["status"] == "needs_review":
                    report["skipped"].append(f"{definition['title']}: {scenario['notes'] or ['нужна ручная проверка']}")
                continue
            if key == "security":
                report["skipped"].append("Охрана: автоматическое создание запрещено до подтверждения AC3, IP и URL сирены")
                continue
            variants = parameters_for_missing(project, report, key)
            if not variants:
                report["skipped"].append(f"{definition['title']}: недостаточно однозначных устройств или превышен лимит параметров")
                continue
            canonical_path = (project.scripts_dir / definition["file"]).resolve()
            if canonical_path.exists():
                report["skipped"].append(f"{definition['title']}: файл {definition['file']} уже существует вне найденного XML-элемента")
                continue
            code, fixes = canonical_code(key)
            generated_paths[key] = staging / definition["file"]
            write_text(generated_paths[key], code)
            for variant in variants:
                parameters = dict(variant["parameters"])
                if key == "on_off_all" and auto_address:
                    parameters["AUTO"] = auto_address
                kind = variant.get("kind", "script")
                if kind == "import-script":
                    attributes = {
                        "id": new_import_id(used_ids), "name": variant["name"],
                        "path": definition["file"], **parameters,
                    }
                    element = ET.Element("import-script", attributes)
                    address = attributes["id"]
                else:
                    address = new_script_address(used_addresses)
                    attributes = {
                        "type": "script", "addr": address, "name": variant["name"],
                        "path": definition["file"], **parameters,
                    }
                    element = ET.Element("item", attributes)
                    if key == "automation":
                        auto_address = address
                scenario_insert_parent().append(element)
                report["actions"].append({
                    "scenario": definition["title"], "kind": f"add-{kind}",
                    "description": f"Создать {variant['name']} ({address}), файл {definition['file']}",
                    "file": definition["file"], "fixesFromTemplate": fixes,
                })

        for binding in report["bindings"]["proposals"]:
            valve = project.by_addr.get(binding["valve"]["addr"])
            if not valve:
                continue
            attribute = binding["attribute"]
            existing = valve["element"].attrib.get(attribute, "")
            values = [value for value in existing.split(";") if value]
            if binding["value"] not in values:
                values.append(binding["value"])
                valve["element"].attrib[attribute] = ";".join(values)

        proposed_bytes = ET.tostring(project.root, encoding="utf-8", xml_declaration=True, short_empty_elements=True)
        proposed_path = staging / "logic-proposed.xml"
        proposed_path.write_bytes(proposed_bytes)
        original_text = project.original_bytes.decode("utf-8-sig", errors="replace")
        proposed_text = proposed_bytes.decode("utf-8")
        diff = "\n".join(difflib.unified_diff(
            original_text.splitlines(), proposed_text.splitlines(),
            fromfile="logic.xml (исходник)", tofile="logic-proposed.xml (предложение)", lineterm="",
        ))
        write_text(staging / "logic.diff", diff + ("\n" if diff else ""))

        for key, path in generated_paths.items():
            validation = validate(path.read_text(encoding="utf-8"), str(proposed_path))
            if validation["errors"]:
                raise ValueError(f"Статическая проверка {definition['file'] if False else path.name}: {validation['errors']} ошибок")
            for action in report["actions"]:
                if action.get("file") == path.name and action["scenario"] == SCENARIOS[key]["title"]:
                    action["validation"] = validation

        report["safety"] = {
            "sourceModified": False, "controllerConnected": False, "applied": False,
            "sourceSha256VerifiedAfterBuild": sha256(project.logic_path.read_bytes()) == source_hash,
        }
        if not report["safety"]["sourceSha256VerifiedAfterBuild"]:
            raise ValueError("Исходный logic.xml изменился во время генерации")
        report["package"] = {
            "logicProposed": "logic-proposed.xml", "diff": "logic.diff",
            "scripts": [path.name for path in generated_paths.values()],
        }
        write_text(staging / "report.json", json.dumps(report, ensure_ascii=False, indent=2) + "\n")
        write_text(staging / "report.md", markdown_report(report))
        if output.exists():
            output.rmdir()
        staging.rename(output)
        return {"ok": True, "output": str(output), "sourceSha256": source_hash, "backupVerified": True, "actions": len(report["actions"]), "questions": len(report["questions"]), "applied": False}
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise


def main() -> None:
    parser = argparse.ArgumentParser(description="Генерация безопасного пакета базовой ПНР без применения")
    parser.add_argument("logic", help="Путь к снимку logic.xml")
    parser.add_argument("--scripts-dir", default="", help="Каталог файлов скриптов; по умолчанию каталог logic.xml")
    parser.add_argument("--output", required=True, help="Новый или пустой каталог результата")
    args = parser.parse_args()
    try:
        logic = Path(args.logic).expanduser()
        result = build_package(logic, Path(args.scripts_dir).expanduser() if args.scripts_dir else logic.parent, Path(args.output).expanduser())
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except (OSError, UnicodeError, ValueError, ET.ParseError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False, indent=2))
        raise SystemExit(1)


if __name__ == "__main__":
    main()
