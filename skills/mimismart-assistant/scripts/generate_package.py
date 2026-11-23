#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path

ADDRESS_RE = re.compile(r"^(\d+):(\d+)$")
PARAM_RE = re.compile(r"^[A-Z_][A-Z0-9_]*$")


def valid_address(value: str) -> bool:
    match = ADDRESS_RE.fullmatch(value)
    return bool(match and 1 <= int(match.group(1)) <= 2048 and 1 <= int(match.group(2)) <= 255)


def main() -> None:
    parser = argparse.ArgumentParser(description="Создание отдельного пакета MimiScript без изменения logic.xml")
    parser.add_argument("code_file", help="Готовый файл со скриптом")
    parser.add_argument("--output", required=True, help="Новый или пустой каталог результата")
    parser.add_argument("--kind", choices=["import-script", "script"], default="import-script")
    parser.add_argument("--id", type=int, help="ID устройства для import-script")
    parser.add_argument("--addr", help="Адрес ID:SUBID для item type=script")
    parser.add_argument("--name", default="", help="Название элемента")
    parser.add_argument("--filename", default="script.txt", help="Имя .txt внутри пакета")
    parser.add_argument("--param", action="append", default=[], help="Параметр NAME=VALUE; можно повторять")
    args = parser.parse_args()

    try:
        if Path(args.filename).name != args.filename or not args.filename.endswith(".txt"):
            raise ValueError("--filename должен быть простым именем файла с расширением .txt")
        if args.kind == "import-script" and not (args.id is not None and 1 <= args.id <= 2048):
            raise ValueError("Для import-script укажите --id от 1 до 2048")
        if args.kind == "script" and (not args.addr or not valid_address(args.addr)):
            raise ValueError("Для script укажите --addr в диапазоне 1..2048:1..255")
        if args.kind == "script" and not args.name:
            raise ValueError("Для script укажите --name")

        parameters = {}
        for item in args.param:
            if "=" not in item:
                raise ValueError(f"Параметр должен иметь вид NAME=VALUE: {item!r}")
            key, value = item.split("=", 1)
            if not PARAM_RE.fullmatch(key):
                raise ValueError(f"Некорректное имя параметра: {key!r}")
            if key in parameters:
                raise ValueError(f"Параметр повторяется: {key}")
            parameters[key] = value

        source = Path(args.code_file)
        code = source.read_text(encoding="utf-8-sig")
        if not code.strip():
            raise ValueError("Файл скрипта пуст")
        output = Path(args.output)
        if output.exists() and any(output.iterdir()):
            raise ValueError("Каталог результата не пуст; выберите новый каталог, файлы не перезаписываются")
        output.mkdir(parents=True, exist_ok=True)

        script_path = output / args.filename
        script_path.write_text(code, encoding="utf-8")
        attributes = {"name": args.name} if args.name else {}
        if args.kind == "import-script":
            tag = "import-script"
            attributes.update({"id": str(args.id), "path": args.filename})
        else:
            tag = "item"
            attributes.update({"type": "script", "addr": args.addr, "path": args.filename})
        attributes.update(parameters)
        element = ET.Element(tag, attributes)
        xml_text = ET.tostring(element, encoding="unicode", short_empty_elements=True) + "\n"
        xml_path = output / "script.xml"
        xml_path.write_text(xml_text, encoding="utf-8")

        print(json.dumps({
            "ok": True,
            "script": str(script_path.resolve()),
            "xml": str(xml_path.resolve()),
            "xml_snippet": xml_text.strip(),
            "safety": "Исходный logic.xml не изменён. Перед ручным добавлением создайте резервную копию и проверьте скрипт в MimiSmart.",
        }, ensure_ascii=False, indent=2))
    except (OSError, UnicodeError, ValueError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False, indent=2))
        raise SystemExit(1)


if __name__ == "__main__":
    main()
