#!/usr/bin/env python3
from __future__ import annotations

import argparse
from collections import Counter
import json
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

SAFE_ATTRIBUTES = (
    "addr", "name", "type", "sub-type", "system", "image", "length", "dim",
)
ADDRESS_RE = re.compile(r"^(\d+):(\d+)$")


def valid_address(value: str) -> bool:
    match = ADDRESS_RE.fullmatch(value)
    return bool(match and 1 <= int(match.group(1)) <= 2048 and 1 <= int(match.group(2)) <= 255)


def parse(xml_text: str) -> dict:
    root = ET.fromstring(xml_text)
    devices = []
    scripts = []
    areas = []

    def walk(element: ET.Element, current_area: str = "") -> None:
        tag = element.tag.rsplit("}", 1)[-1]
        if tag == "area":
            current_area = element.attrib.get("name", current_area)
            if current_area and current_area not in areas:
                areas.append(current_area)
        if tag == "item":
            attributes = {key: element.attrib[key] for key in SAFE_ATTRIBUTES if key in element.attrib}
            attributes["area"] = current_area
            attributes["linked"] = [
                child.attrib.get("id", "") + ":" + child.attrib.get("sub-id", "")
                for child in element
                if child.tag.rsplit("}", 1)[-1] == "linked"
            ]
            devices.append(attributes)
            if element.attrib.get("type") == "script":
                scripts.append({
                    "kind": "script",
                    "name": element.attrib.get("name", ""),
                    "addr": element.attrib.get("addr", ""),
                    "path": element.attrib.get("path", ""),
                    "area": current_area,
                    "parameter_names": sorted(
                        key for key in element.attrib if key.isupper() and key not in {"ID", "SID"}
                    ),
                })
        elif tag == "import-script":
            scripts.append({
                "kind": "import-script",
                "name": element.attrib.get("name", ""),
                "id": element.attrib.get("id", ""),
                "path": element.attrib.get("path", ""),
                "area": current_area,
                "parameter_names": sorted(
                    key for key in element.attrib if key.isupper() and key not in {"ID", "SID"}
                ),
            })
        for child in element:
            walk(child, current_area)

    walk(root)
    counts = Counter(device.get("type", "<без типа>") for device in devices)
    addresses = Counter(device.get("addr", "") for device in devices if device.get("addr"))
    warnings = []
    for address, count in addresses.items():
        if count > 1:
            warnings.append(f"Адрес {address} встречается {count} раза")
    for device in devices:
        address = device.get("addr", "")
        if address and not valid_address(address):
            warnings.append(f"Некорректный адрес {address!r} у элемента {device.get('name', '')!r}")
    return {
        "summary": {
            "devices": len(devices),
            "scripts": len(scripts),
            "areas": areas,
            "types": dict(sorted(counts.items())),
        },
        "devices": devices,
        "scripts": scripts,
        "warnings": warnings,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Чтение устройств и скриптов из logic.xml")
    parser.add_argument("file", help="Путь к logic.xml или - для stdin")
    parser.add_argument("--type", dest="device_type", default="", help="Фильтр по типу устройства")
    parser.add_argument("--area", default="", help="Фильтр по названию области")
    parser.add_argument("--query", default="", help="Поиск по имени и адресу")
    parser.add_argument("--addr", default="", help="Точный адрес ID:SUBID")
    parser.add_argument("--limit", type=int, default=100, help="Максимум устройств в ответе, до 300")
    args = parser.parse_args()

    try:
        xml_text = sys.stdin.read() if args.file == "-" else Path(args.file).read_text(encoding="utf-8-sig")
        result = parse(xml_text)
    except (OSError, UnicodeError, ET.ParseError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False, indent=2))
        raise SystemExit(1)

    query = args.query.casefold().strip()
    area = args.area.casefold().strip()
    filtered = []
    for device in result["devices"]:
        if args.device_type and device.get("type") != args.device_type:
            continue
        if area and area not in device.get("area", "").casefold():
            continue
        if args.addr and device.get("addr") != args.addr:
            continue
        if query and query not in f'{device.get("name", "")} {device.get("addr", "")}'.casefold():
            continue
        filtered.append(device)

    limit = max(1, min(args.limit, 300))
    output = {
        "ok": True,
        "summary": result["summary"],
        "matched": len(filtered),
        "devices": filtered[:limit],
        "scripts": result["scripts"][:50],
        "warnings": result["warnings"][:50],
        "privacy": "Значения параметров скриптов и URL устройств намеренно не выводятся.",
    }
    print(json.dumps(output, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
