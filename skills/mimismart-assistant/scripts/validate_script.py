#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

from _common import flatten_vars, metadata_block, parse_form_metadata, variable_names

KNOWN_FIELD_TYPES = {
    "devices-list", "areas-list", "text", "string", "number", "hidden", "list",
    "irt", "weekday", "time", "checkbox", "comment", "time-intervals",
}
ADDRESS_RE = re.compile(r"(?<![\w:])(\d{1,4}):(\d{1,3})(?![\w:])")
VARIABLE_NAME_RE = re.compile(r"^[A-Z_][A-Z0-9_]*$")


def line_number(text: str, position: int) -> int:
    return text.count("\n", 0, position) + 1


def strip_comments_and_literals(code: str) -> tuple[str, list[dict]]:
    result = list(code)
    issues = []
    state = "code"
    quote = ""
    start = 0
    index = 0
    while index < len(code):
        char = code[index]
        next_char = code[index + 1] if index + 1 < len(code) else ""
        if state == "code":
            if char == "/" and next_char == "*":
                state = "block_comment"
                start = index
                result[index] = result[index + 1] = " "
                index += 2
                continue
            if char == "/" and next_char == "/":
                state = "line_comment"
                result[index] = result[index + 1] = " "
                index += 2
                continue
            if char in {'"', "'"}:
                state = "string"
                quote = char
                start = index
                result[index] = " "
            elif char == "#":
                # Директивы препроцессора сохраняем для отдельных проверок.
                pass
        elif state == "block_comment":
            if char == "*" and next_char == "/":
                result[index] = result[index + 1] = " "
                index += 2
                state = "code"
                continue
            if char != "\n":
                result[index] = " "
        elif state == "line_comment":
            if char == "\n":
                state = "code"
            else:
                result[index] = " "
        elif state == "string":
            if char == "\\" and next_char:
                result[index] = " "
                if next_char != "\n":
                    result[index + 1] = " "
                index += 2
                continue
            if char == quote:
                result[index] = " "
                state = "code"
            elif char == "\n":
                issues.append({
                    "severity": "error",
                    "code": "unterminated-string",
                    "message": "Строковый литерал не закрыт",
                    "line": line_number(code, start),
                })
                state = "code"
            else:
                result[index] = " "
        index += 1
    if state == "block_comment":
        issues.append({
            "severity": "error",
            "code": "unterminated-comment",
            "message": "Блочный комментарий не закрыт",
            "line": line_number(code, start),
        })
    return "".join(result), issues


def check_balance(code: str, cleaned: str) -> list[dict]:
    pairs = {")": "(", "]": "[", "}": "{"}
    stack = []
    issues = []
    for position, char in enumerate(cleaned):
        if char in "([{":
            stack.append((char, position))
        elif char in pairs:
            if not stack or stack[-1][0] != pairs[char]:
                issues.append({
                    "severity": "error",
                    "code": "unmatched-delimiter",
                    "message": f"Неожиданный символ {char!r}",
                    "line": line_number(code, position),
                })
            else:
                stack.pop()
    for char, position in stack[-10:]:
        issues.append({
            "severity": "error",
            "code": "unclosed-delimiter",
            "message": f"Символ {char!r} не закрыт",
            "line": line_number(code, position),
        })
    return issues


def check_metadata(code: str) -> tuple[list[dict], dict | None]:
    issues = []
    metadata, error = parse_form_metadata(code)
    block = metadata_block(code)
    if error:
        issues.append({"severity": "warning", "code": "metadata-json", "message": error})
        return issues, None
    if metadata is None:
        return issues, None
    if not metadata.get("desc"):
        issues.append({"severity": "warning", "code": "metadata-desc", "message": "В метаданных формы нет обязательного desc"})
    tag = metadata.get("tag")
    if tag not in {"item", "import-script"}:
        issues.append({"severity": "warning", "code": "metadata-tag", "message": "tag должен быть item или import-script"})
    if "vars" not in metadata:
        issues.append({"severity": "warning", "code": "metadata-vars", "message": "В метаданных формы нет vars"})

    entries = flatten_vars(metadata.get("vars", []))
    names = variable_names(metadata)
    duplicates = sorted({name for name in names if names.count(name) > 1})
    for name in duplicates:
        issues.append({"severity": "warning", "code": "duplicate-variable", "message": f"Переменная {name} объявлена в форме повторно"})
    for entry in entries:
        field_type = entry.get("type")
        if field_type and field_type not in KNOWN_FIELD_TYPES:
            issues.append({"severity": "warning", "code": "unknown-field-type", "message": f"Неизвестный тип поля формы: {field_type}"})
        if field_type and field_type != "comment" and not entry.get("name"):
            issues.append({"severity": "warning", "code": "variable-name-missing", "message": f"У поля {field_type} не задано name"})
    for name in names:
        if not VARIABLE_NAME_RE.fullmatch(name) and not (name.startswith("%") and name.endswith("%")):
            issues.append({"severity": "warning", "code": "variable-name-format", "message": f"Имя переменной {name!r} не соответствует рекомендуемому формату ЗАГЛАВНЫЕ_БУКВЫ_И_ЦИФРЫ"})

    declared = set(names)
    conditional_names = re.findall(r"(?m)^\s*#if(?:n?def)\s+([A-Z_][A-Z0-9_]*)", code)
    for name in sorted(set(conditional_names) - declared):
        issues.append({"severity": "warning", "code": "conditional-not-in-form", "message": f"{name} используется в #ifdef/#ifndef, но не объявлен в vars"})
    if not block:
        issues.append({"severity": "info", "code": "no-form", "message": "Блок формы MimiSetup отсутствует; это допустимо для скрипта без веб-формы"})
    return issues, metadata


def time_literal_spans(cleaned: str) -> list[tuple[int, int]]:
    """Исключает 19:00-01:00 из поиска адресов ID:SUBID."""
    spans = []
    for match in re.finditer(r"(?<!\d)(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})(?!\d)", cleaned):
        hours = (int(match.group(1)), int(match.group(3)))
        minutes = (int(match.group(2)), int(match.group(4)))
        if all(0 <= hour <= 23 for hour in hours) and all(0 <= minute <= 59 for minute in minutes):
            spans.append(match.span())
    return spans


def check_addresses(code: str, cleaned: str) -> list[dict]:
    issues = []
    time_spans = time_literal_spans(cleaned)
    for match in ADDRESS_RE.finditer(cleaned):
        if any(start <= match.start() and match.end() <= end for start, end in time_spans):
            continue
        device_id, sub_id = int(match.group(1)), int(match.group(2))
        if not (1 <= device_id <= 2048 and 1 <= sub_id <= 255):
            issues.append({
                "severity": "error",
                "code": "address-range",
                "message": f"Адрес {match.group(0)} вне диапазона 1..2048:1..255",
                "line": line_number(code, match.start()),
            })
    for match in re.finditer(r"\bsetStatus\s*\(\s*2047\s*:", cleaned):
        issues.append({
            "severity": "warning",
            "code": "broadcast-status",
            "message": "setStatus на ID 2047 является широковещательным действием; проверьте адресата",
            "line": line_number(code, match.start()),
        })
    return issues


def check_timers(code: str, cleaned: str) -> list[dict]:
    issues = []
    for match in re.finditer(r"V-ID\s*/\s*(ms|s|m)\s*:\s*(\d+)", cleaned):
        unit, value = match.group(1), int(match.group(2))
        message = ""
        if unit == "ms" and (value < 50 or value > 10000 or value % 50):
            message = "Для ms требуется 50..10000 с шагом 50"
        elif unit == "s" and not 1 <= value <= 0xFFFF:
            message = "Для s требуется диапазон 1..65535"
        elif unit == "m" and not 1 <= value <= 0x0444:
            message = "Для m требуется диапазон 1..1092"
        if message:
            issues.append({
                "severity": "error",
                "code": "timer-range",
                "message": message,
                "line": line_number(code, match.start()),
            })
    return issues


def check_status_arguments(code: str, cleaned: str) -> list[dict]:
    issues = []
    for match in re.finditer(r"\b(get|set)Status\s*\(", cleaned):
        function_name = f"{match.group(1)}Status"
        open_position = cleaned.find("(", match.start())
        parentheses = 0
        braces = 0
        brackets = 0
        arguments = 1
        for position in range(open_position, len(cleaned)):
            char = cleaned[position]
            if char == "(":
                parentheses += 1
            elif char == ")":
                parentheses -= 1
                if parentheses == 0:
                    break
            elif char == "{":
                braces += 1
            elif char == "}":
                braces = max(0, braces - 1)
            elif char == "[":
                brackets += 1
            elif char == "]":
                brackets = max(0, brackets - 1)
            elif char == "," and parentheses == 1 and braces == 0 and brackets == 0:
                arguments += 1
        if arguments > 2:
            size_argument = "arraysize" if function_name == "getStatus" else "sizeOfstatus"
            issues.append({
                "severity": "error",
                "code": f"{function_name.lower()}-third-argument",
                "message": f"{function_name} должен вызываться только с двумя аргументами; удалите третий аргумент {size_argument} с размером массива",
                "line": line_number(code, match.start()),
            })
    return issues


def check_local_variables(code: str, cleaned: str) -> list[dict]:
    issues = []
    declaration_re = re.compile(
        r"(?m)^[ \t]*(?:const[ \t]+)?(?:u8|u16|u32|i8|i16|i32|float|double|char|BYTE)"
        r"[ \t]+[A-Za-z_]\w*(?:[ \t]*\[[^\]]*\])?(?:[ \t]*=[^;]*)?;"
    )
    depths = []
    depth = 0
    for char in cleaned:
        depths.append(depth)
        if char == "{":
            depth += 1
        elif char == "}":
            depth = max(0, depth - 1)
    for match in declaration_re.finditer(cleaned):
        if depths[match.start()] > 0:
            issues.append({
                "severity": "warning",
                "code": "local-variable",
                "message": "Перенесите объявление переменной в начало скрипта, вне функций и обработчиков: возможны проблемы с очисткой памяти",
                "line": line_number(code, match.start()),
            })
    return issues


def check_logic_references(code: str, cleaned: str, logic_path: str) -> list[dict]:
    try:
        root = ET.parse(logic_path).getroot()
    except (OSError, ET.ParseError) as exc:
        return [{"severity": "warning", "code": "logic-read", "message": f"Не удалось прочитать logic.xml: {exc}"}]
    known = {element.attrib.get("addr") for element in root.iter() if element.tag.rsplit("}", 1)[-1] == "item"}
    known.discard(None)
    issues = []
    checked = set()
    time_spans = time_literal_spans(cleaned)
    for match in ADDRESS_RE.finditer(cleaned):
        if any(start <= match.start() and match.end() <= end for start, end in time_spans):
            continue
        address = match.group(0)
        if address in checked:
            continue
        checked.add(address)
        if address not in known:
            issues.append({
                "severity": "warning",
                "code": "address-not-in-logic",
                "message": f"Адрес {address} не найден среди item в logic.xml; он может быть служебным или создаваемым отдельно",
                "line": line_number(code, match.start()),
            })
    return issues


def validate(code: str, logic_path: str = "") -> dict:
    issues = []
    if not code.strip():
        issues.append({"severity": "error", "code": "empty-script", "message": "Пустой скрипт"})
        return {"ok": False, "issues": issues}
    cleaned, literal_issues = strip_comments_and_literals(code)
    issues.extend(literal_issues)
    issues.extend(check_balance(code, cleaned))
    metadata_issues, metadata = check_metadata(code)
    issues.extend(metadata_issues)
    issues.extend(check_addresses(code, cleaned))
    issues.extend(check_timers(code, cleaned))
    issues.extend(check_status_arguments(code, cleaned))
    issues.extend(check_local_variables(code, cleaned))
    if logic_path:
        issues.extend(check_logic_references(code, cleaned, logic_path))
    if re.search(r"\b(?:system|popen|fork|execve)\s*\(", cleaned):
        issues.append({"severity": "warning", "code": "os-call", "message": "Обнаружен вызов ОС; подтвердите, что он поддерживается целевой средой и безопасен"})
    if not re.search(r"V-ID\s*/", cleaned):
        issues.append({"severity": "info", "code": "no-event-handler", "message": "Обработчик V-ID не найден; для библиотеки функций это может быть нормально"})
    errors = sum(issue["severity"] == "error" for issue in issues)
    warnings = sum(issue["severity"] == "warning" for issue in issues)
    return {
        "ok": errors == 0,
        "errors": errors,
        "warnings": warnings,
        "has_form_metadata": metadata is not None,
        "issues": issues,
        "limitation": "Это статическая проверка, а не штатный компилятор MimiSmart. Перед применением требуется проверка в среде MimiSmart.",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Статическая проверка MimiScript")
    parser.add_argument("file", nargs="?", help="Файл скрипта или - для stdin")
    parser.add_argument("--code", help="Код скрипта строкой")
    parser.add_argument("--logic", default="", help="Необязательный logic.xml для сверки адресов")
    args = parser.parse_args()
    if (args.file is None) == (args.code is None):
        parser.error("Укажите либо файл, либо --code")
    try:
        code = args.code if args.code is not None else (
            sys.stdin.read() if args.file == "-" else Path(args.file).read_text(encoding="utf-8-sig")
        )
    except (OSError, UnicodeError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False, indent=2))
        raise SystemExit(1)
    result = validate(code, args.logic)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if not result["ok"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
