#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import json
import re
import unicodedata
import xml.etree.ElementTree as ET
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from _common import EXAMPLES_DIR
from validate_script import validate

SOURCE_DIR = "Для запуска"
SCENARIOS = {
    "automation": {
        "title": "Автоматизации", "file": "3-AUTOALL.txt", "source": "Автоматизации.cpp",
        "names": {"автоматизации", "автоматизация"},
    },
    "on_off_all": {
        "title": "ВКЛ./ВЫКЛ. весь свет", "file": "3-ONOFFALL.txt", "source": "ВКЛ-ВЫКЛ_ВСЁ.cpp",
        "names": set(),
    },
    "master_jalousie": {
        "title": "Мастер штора", "file": "3-masterJal.txt", "source": "Мастер Штора IOX.cpp",
        "names": {"мастер штора", "групповое управление шторами"},
    },
    "cleaning": {
        "title": "Уборка", "file": "3-cleaning.txt", "source": "Уборка.cpp",
        "names": {"уборка"},
    },
    "security": {
        "title": "Охрана", "file": "3-security.txt", "source": "Охрана AC3.cpp",
        "names": {"охрана"},
    },
    "presence": {
        "title": "Имитация присутствия", "file": "3-prisutstvie.txt", "source": "Эмитания присутствия.cpp",
        "names": {"имитация присутствия", "присутствие", "эмитация присутствия"},
    },
}
LIGHT_TYPES = {"lamp", "dimer-lamp", "dimmer-lamp", "rgb-lamp"}
DIMMER_TYPES = {"dimer-lamp", "dimmer-lamp"}
AUTO_TYPES = LIGHT_TYPES | {"script", "virtual"}
JALOUSIE_TYPES = {"jalousie"}
SYSTEM_AREAS = {
    "setup", "system", "service", "settings", "система", "системные",
    "служебные", "настройки", "технические",
}
EXCLUDED_PRESENCE = ("ванн", "сануз", "кладов", "постироч", "гардероб", "техническ")
FALLBACK_LIGHT = ("бра", "светильник")
PRIMARY_LIGHT = ("точ", "спот", "трек", "основ", "общ", "потол", "люстр")
WINDOW_WORDS = ("окн", "балкон")
ADDRESS_RE = re.compile(r"^\d+:\d+$")
REVIEW_WARNINGS = {
    "local-variable", "metadata-json", "unknown-field-type", "duplicate-variable",
    "conditional-not-in-form", "os-call",
}


def local_tag(element: ET.Element) -> str:
    return element.tag.rsplit("}", 1)[-1]


def normalize(value: str) -> str:
    value = unicodedata.normalize("NFKC", value or "").casefold().replace("ё", "е")
    return " ".join(re.findall(r"[\w]+", value, flags=re.UNICODE))


def area_text(path: tuple[str, ...] | list[str]) -> str:
    return " / ".join(path)


def is_system_area(path: tuple[str, ...]) -> bool:
    return any(normalize(part) in SYSTEM_AREAS for part in path)


def is_scenario_area(path: tuple[str, ...]) -> bool:
    return bool(path) and normalize(path[-1]) == "сценарии"


def public_device(device: dict) -> dict:
    return {
        "addr": device["addr"], "name": device["name"], "type": device["type"],
        "area": area_text(device["area_path"]),
    }


def split_addresses(value: str) -> list[str]:
    result = []
    for item in re.split(r"[;,\s]+", value or ""):
        item = item.strip()
        if item and ADDRESS_RE.fullmatch(item) and item not in result:
            result.append(item)
    return result


def template_path(key: str) -> Path:
    relative = Path(SOURCE_DIR) / SCENARIOS[key]["source"]
    candidate = (EXAMPLES_DIR / relative).resolve()
    root = EXAMPLES_DIR.resolve()
    if root not in candidate.parents or not candidate.is_file():
        raise FileNotFoundError(
            f"Нет эталона {relative.as_posix()}. Выполните scripts/sync_examples.py"
        )
    return candidate


def load_template(key: str) -> str:
    return template_path(key).read_text(encoding="utf-8-sig")


def source_commit() -> str:
    path = EXAMPLES_DIR / "source-commit.txt"
    return path.read_text(encoding="utf-8").strip() if path.is_file() else ""


def replace_once(code: str, old: str, new: str, fixes: list[str], label: str) -> str:
    if old in code:
        fixes.append(label)
        return code.replace(old, new, 1)
    return code


def master_jalousie_code() -> str:
    variables = []
    for index in range(1, 10):
        variables.append(
            f'        {{name:"SLAVE{index:02d}",type:"devices-list",required:'
            f'{"true" if index == 1 else "false"}, filter:["jalousie", "virtual"],desc:"Штора {index}"}},'
        )
    metadata = """/*
{
    desc:"Групповое управление шторами",
    tag:"import-script",
    selectArea:true,
    addItems:[
        {tag:"item", id:"%TARGET%", name:"NAME", "sub-id":"%SUBID%", type:"virtual", "sub-type":"jalousie120", "length":"1"},
    ],
    vars:[
        {type:"comment",text:"Введите название для устройства:"},
        {name:"NAME",type:"string",required:true,min:3,max:40},
        {name:"JALOUSIE",type:"hidden",value:"%TARGET%:%SUBID%"},
""" + "\n".join(variables) + """
    ]
}
*/

const u16 ID[] = {
    ADDR2ID(SLAVE01)
"""
    metadata += "\n".join(
        f"    #ifdef SLAVE{i:02d}, ADDR2ID(SLAVE{i:02d}) #endif" for i in range(2, 10)
    )
    metadata += "\n};\nconst u8 SID[] = {\n    ADDR2SID(SLAVE01)\n"
    metadata += "\n".join(
        f"    #ifdef SLAVE{i:02d}, ADDR2SID(SLAVE{i:02d}) #endif" for i in range(2, 10)
    )
    metadata += """
};
u8 maxCurtains=1;
u8 count=0;
u8 statusOfJalousie=4;

void updateMaster()
{
    setStatus(JALOUSIE, statusOfJalousie);
}

void openNext()
{
    if(count>=maxCurtains){count=0; return;}
    setStatus(@ID[count]:@SID[count], 1);
    ++count;
    if(count<maxCurtains) delayedCall(openNext,1); else count=0;
}

void closeNext()
{
    if(count>=maxCurtains){count=0; return;}
    setStatus(@ID[count]:@SID[count], 0);
    ++count;
    if(count<maxCurtains) delayedCall(closeNext,1); else count=0;
}

void stopMaster()
{
    statusOfJalousie=4;
    updateMaster();
}

void onInit()
{
"""
    metadata += "\n".join(
        f"    #ifdef SLAVE{i:02d} ++maxCurtains; #endif" for i in range(2, 10)
    )
    metadata += """
    if(([JALOUSIE.0]&7)==1) statusOfJalousie=1;
    else if(([JALOUSIE.0]&7)==0) statusOfJalousie=0;
}

V-ID/JALOUSIE
{
    if(opt(0)==1)
    {
        if(statusOfJalousie==0 || statusOfJalousie==4)
        {
            statusOfJalousie=3;
            updateMaster();
            delayedCall(stopMaster,3);
            cancelDelayedCall(closeNext);
            count=0;
            openNext();
        }
        else if(statusOfJalousie==2 || statusOfJalousie==3)
        {
            cancelDelayedCall(stopMaster);
            cancelDelayedCall(openNext);
            stopMaster();
        }
    }
    else if(opt(0)==0)
    {
        if(statusOfJalousie==1 || statusOfJalousie==4)
        {
            statusOfJalousie=2;
            updateMaster();
            delayedCall(stopMaster,3);
            cancelDelayedCall(openNext);
            count=0;
            closeNext();
        }
        else if(statusOfJalousie==2 || statusOfJalousie==3)
        {
            cancelDelayedCall(stopMaster);
            cancelDelayedCall(closeNext);
            stopMaster();
        }
    }
    else if(opt(0)==0xFF)
    {
        cancelDelayedCall(openNext);
        cancelDelayedCall(closeNext);
        cancelDelayedCall(stopMaster);
        stopMaster();
    }
}

V-ID/s:5
{
    if(([SLAVE01.0]&7)==0
"""
    metadata += "\n".join(
        f"    #ifdef SLAVE{i:02d} && ([SLAVE{i:02d}.0]&7)==0 #endif" for i in range(2, 10)
    )
    metadata += """
    ){statusOfJalousie=0; updateMaster();}
    else if(([SLAVE01.0]&7)==1
"""
    metadata += "\n".join(
        f"    #ifdef SLAVE{i:02d} && ([SLAVE{i:02d}.0]&7)==1 #endif" for i in range(2, 10)
    )
    metadata += """
    ){statusOfJalousie=1; updateMaster();}
    else stopMaster();
}
"""
    return metadata


def adapt_code(key: str, code: str) -> tuple[str, list[str]]:
    fixes: list[str] = []
    if key == "cleaning":
        for index in range(1, 4):
            old = f"#ifdef K{index:02d} if(([K00.0]&1)==1) setStatus(K{index:02d}, 0); #endif"
            new = f"#ifdef K{index:02d} if(([K{index:02d}.0]&1)==1) setStatus(K{index:02d}, 0); #endif"
            code = replace_once(code, old, new, fixes, f"Исправлена проверка состояния K{index:02d}")
        code = replace_once(
            code, "  setStatus(LEAK00,{TIME & 0xFF, TIME >> 8});",
            "  #ifdef LEAK00 setStatus(LEAK00,{TIME & 0xFF, TIME >> 8}); #endif",
            fixes, "LEAK00 защищён #ifdef",
        )
        code = replace_once(code, 'desc:"Задержка, мин"', 'desc:"Задержка, с"', fixes, "Единица TIME исправлена на секунды")
    elif key == "presence":
        code = replace_once(code, 'desc:"Присутствие"', 'desc:"Имитация присутствия"', fixes, "Обновлено описание")
        code = replace_once(code, 'name:"Присутствие"', 'name:"Имитация присутствия"', fixes, "Обновлено название")
        for index in range(5, 10):
            old = f"#ifdef L{index} setStatus(L{index}, k[{index - 5}]); #endif"
            new = f"#ifdef L{index} setStatus(L{index}, k[{index}]); #endif"
            code = replace_once(code, old, new, fixes, f"Исправлен индекс k[{index}] для L{index}")
        if re.search(r"\bu8\s+res\s*=", code):
            code = re.sub(r"\bu8\s+res\s*=", "res=", code, count=1)
            code = replace_once(code, "u8 count=0;", "u8 count=0;\nu8 res=0;", fixes, "res объявлена глобально")
            fixes.append("res объявлена глобально")
        if re.search(r"for\s*\(\s*u8\s+i\s*=", code):
            code = re.sub(r"for\s*\(\s*u8\s+i\s*=", "for(i=", code, count=1)
            code = replace_once(code, "u8 count=0;", "u8 count=0;\nu8 i=0;", fixes, "i объявлена глобально")
            fixes.append("i объявлена глобально")
    elif key == "master_jalousie" and code == load_template(key):
        return master_jalousie_code(), [
            "Команды выполняются только для заданных штор, без обращения к адресу 0:0",
            "Состояние SLAVE01 проверяется внутри обязательного параметра",
            "Удалён отладочный srvError",
        ]
    return code, fixes


def canonical_code(key: str) -> tuple[str, list[str]]:
    return adapt_code(key, load_template(key))


class Project:
    def __init__(self, logic_path: Path, scripts_dir: Path):
        self.logic_path = logic_path.resolve()
        self.scripts_dir = scripts_dir.resolve()
        self.original_bytes = self.logic_path.read_bytes()
        self.tree = ET.parse(self.logic_path)
        self.root = self.tree.getroot()
        self.devices: list[dict] = []
        self.scripts: list[dict] = []
        self.areas: list[tuple[str, ...]] = []
        self._code_cache: dict[int, tuple[str, str]] = {}
        self._walk(self.root, ())
        self.by_addr = {device["addr"]: device for device in self.devices if device["addr"]}

    def _walk(self, element: ET.Element, current_area: tuple[str, ...]) -> None:
        tag = local_tag(element)
        if tag == "area":
            name = element.attrib.get("name", "")
            current_area = (*current_area, name) if name else current_area
            if current_area and current_area not in self.areas:
                self.areas.append(current_area)
        if tag == "item":
            device = {
                "addr": element.attrib.get("addr", ""),
                "name": element.attrib.get("name", ""),
                "type": element.attrib.get("type", ""),
                "sub_type": element.attrib.get("sub-type", ""),
                "area_path": current_area,
                "element": element,
            }
            self.devices.append(device)
            if device["type"] == "script":
                self.scripts.append(self._script(element, current_area, "script"))
        elif tag == "import-script":
            self.scripts.append(self._script(element, current_area, "import-script"))
        for child in element:
            self._walk(child, current_area)

    def _script(self, element: ET.Element, area: tuple[str, ...], kind: str) -> dict:
        return {
            "kind": kind, "name": element.attrib.get("name", ""),
            "addr": element.attrib.get("addr", ""), "id": element.attrib.get("id", ""),
            "path": element.attrib.get("path", ""), "area_path": area,
            "element": element, "attributes": dict(element.attrib),
        }

    def resolve_script(self, script: dict) -> Path:
        raw = script.get("path", "")
        if not raw:
            raise ValueError("У элемента не указан path")
        relative = Path(raw.lstrip("/"))
        if relative.is_absolute() or ".." in relative.parts:
            raise ValueError("Небезопасный path скрипта")
        candidate = (self.scripts_dir / relative).resolve()
        if self.scripts_dir != candidate and self.scripts_dir not in candidate.parents:
            raise ValueError("path скрипта выходит за каталог снимка")
        return candidate

    def code(self, script: dict) -> tuple[str, str]:
        key = id(script)
        if key not in self._code_cache:
            try:
                path = self.resolve_script(script)
                if path.stat().st_size > 2_000_000:
                    raise ValueError("Файл скрипта больше 2 МБ")
                self._code_cache[key] = (path.read_text(encoding="utf-8-sig"), "")
            except (OSError, UnicodeError, ValueError) as exc:
                self._code_cache[key] = ("", str(exc))
        return self._code_cache[key]

    def active(self, device_type: str) -> list[dict]:
        return [
            device for device in self.devices
            if device["type"] == device_type and not is_system_area(device["area_path"])
        ]

    def matched(self, key: str) -> list[dict]:
        definition = SCENARIOS[key]
        result = []
        for script in self.scripts:
            name = normalize(script["name"])
            filename = Path(script["path"]).name.casefold()
            match = filename == definition["file"].casefold() or name in definition["names"]
            if key == "on_off_all":
                match = filename == definition["file"].casefold() or (
                    ("весь свет" in name or "весь cвет" in name)
                    and (name.startswith("вкл") or name.startswith("выкл"))
                )
            if match:
                result.append(script)
        return result


def script_entry(project: Project, script: dict) -> dict:
    code, error = project.code(script)
    entry = {
        "kind": script["kind"], "name": script["name"],
        "addr": script["addr"] or script["id"], "path": script["path"],
        "area": area_text(script["area_path"]), "codeAvailable": bool(code),
        "codeError": error, "parameters": {},
    }
    if "WHATDO" in script["attributes"]:
        entry["parameters"]["WHATDO"] = script["attributes"]["WHATDO"]
    if code:
        entry["validation"] = validate(code, str(project.logic_path))
    return entry


def entry_review_issues(entry: dict) -> list[dict]:
    result = []
    if entry.get("codeError"):
        result.append({"severity": "error", "code": "script-read", "message": entry["codeError"]})
    for issue in entry.get("validation", {}).get("issues", []):
        if issue["severity"] == "error" or issue.get("code") in REVIEW_WARNINGS:
            result.append(issue)
    return result


def specific_defects(key: str, code: str) -> list[dict]:
    defects = []

    def add(code_name: str, message: str) -> None:
        defects.append({"severity": "warning", "code": code_name, "message": message})

    if key == "cleaning":
        for index in range(1, 4):
            if re.search(rf"#ifdef\s+K{index:02d}\s+if\s*\(\s*\(\s*\[K00\.0\]", code):
                add("cleaning-wrong-valve-state", f"K{index:02d} проверяет состояние K00 вместо собственного")
        if re.search(r"(?m)^\s*setStatus\s*\(\s*LEAK00\s*,", code):
            add("cleaning-unguarded-leak00", "LEAK00 используется без #ifdef, хотя параметр необязателен")
        if 'desc:"Задержка, мин"' in code:
            add("cleaning-time-unit", "TIME передан в delayedCall: подпись «мин» противоречит секундам")
        if "2047:32" in code:
            add("broadcast-message", "Скрипт отправляет широковещательные сообщения через 2047:32")
    elif key == "presence":
        for index in range(5, 10):
            if re.search(rf"#ifdef\s+L{index}\s+setStatus\s*\(\s*L{index}\s*,\s*k\[{index - 5}\]", code):
                add("presence-wrong-index", f"L{index} использует k[{index - 5}] вместо k[{index}]")
    elif key == "master_jalousie":
        if re.search(r"count\s*=\s*9", code):
            add("master-fixed-array-length", "Последовательность рассчитана на девять позиций и может обратиться к пустому адресу")
        if re.search(r"(?m)^\s*if\s*\(\s*\(\s*\[SLAVE01\.0\]", code) and "#ifdef SLAVE01" not in code:
            add("master-unguarded-slave01", "SLAVE01 используется без #ifdef")
    elif key == "security":
        if "1000:95" in code:
            add("security-hardcoded-ac3", "Адрес AC3 жёстко записан в скрипте")
        if "SIRENA.mp3" in code or re.search(r"https?://", code):
            add("security-hardcoded-url", "Сетевой URL сирены жёстко записан в скрипте; значение намеренно не выводится")
        if re.search(r"\bu8\s+alarm\s*=", code) and re.search(r"\bvoid\s+alarm\s*\(", code):
            add("security-alarm-name-collision", "Переменная и функция имеют одинаковое имя alarm")
        if "delayedCallR" in code:
            add("security-recursive-timer", "Есть delayedCallR; проверьте замену постоянных повторов на V-ID/s:time")
    return defects


def is_warm_floor(name: str) -> bool:
    normalized = normalize(name)
    return bool(re.search(r"(?:^|\s)тп(?:$|\s)", normalized) or "теплый пол" in normalized)


def area_has_window(project: Project, area: tuple[str, ...]) -> bool:
    if any(word in normalize(area[-1]) for word in WINDOW_WORDS):
        return True
    for device in project.devices:
        if device["area_path"] == area and any(word in normalize(device["name"]) for word in WINDOW_WORDS):
            return True
    return False


def is_corridor(area: tuple[str, ...]) -> bool:
    return "коридор" in normalize(area[-1])


def excluded_presence_area(area: tuple[str, ...]) -> bool:
    name = normalize(area[-1])
    return name in {"су", "с у"} or any(word in name for word in EXCLUDED_PRESENCE)


def choose_presence(project: Project) -> tuple[list[dict], list[dict], list[str]]:
    grouped: dict[tuple[str, ...], list[dict]] = {}
    for device in project.devices:
        if device["type"] not in LIGHT_TYPES or is_system_area(device["area_path"]):
            continue
        if not device["area_path"] or not device["addr"]:
            continue
        grouped.setdefault(device["area_path"], []).append(device)
    selected: list[dict] = []
    ambiguous: list[dict] = []
    notes: list[str] = []
    for area, devices in sorted(grouped.items(), key=lambda item: area_text(item[0])):
        if excluded_presence_area(area):
            continue
        eligible = is_corridor(area) or area_has_window(project, area)
        if not eligible:
            ambiguous.append({"area": area_text(area), "question": "Есть ли в зоне окна и нужно ли включать её в имитацию присутствия?"})
            continue
        ranked = []
        for device in devices:
            name = normalize(device["name"])
            if any(word in name for word in PRIMARY_LIGHT):
                rank = 0
            elif any(word in name for word in FALLBACK_LIGHT):
                rank = 2
            else:
                rank = 1
            if device["type"] in DIMMER_TYPES:
                rank += 10
            ranked.append((rank, device))
        best = min(rank for rank, _ in ranked)
        chosen = [device for rank, device in ranked if rank == best]
        chosen.sort(key=lambda device: device["addr"])
        if best >= 10:
            notes.append(f"{area_text(area)}: обычных lamp нет, предложены диммеры")
        if best % 10 == 2:
            notes.append(f"{area_text(area)}: других групп нет, предложены бра/светильники")
        selected.extend(chosen)
    return selected, ambiguous, notes


def binding_audit(project: Project) -> dict:
    proposals: list[dict] = []
    questions: list[dict] = []
    notes: list[dict] = []
    excluded = Counter()
    configurations = [
        ("leak", "leak-sensor", "valve", "leak-sensors"),
        ("temperature", "temperature-sensor", "valve-heating", "temperature-sensors"),
    ]
    for kind, sensor_type, valve_type, attribute in configurations:
        valves = project.active(valve_type)
        for sensor in project.active(sensor_type):
            linked_to = []
            for valve in valves:
                if sensor["addr"] in split_addresses(valve["element"].attrib.get(attribute, "")):
                    linked_to.append(valve)
            if linked_to:
                same_zone = [valve for valve in linked_to if valve["area_path"] == sensor["area_path"]]
                if same_zone:
                    notes.append({"kind": kind, "status": "already_linked", "sensor": public_device(sensor), "valves": [public_device(v) for v in same_zone]})
                    continue
                questions.append({
                    "kind": f"{kind}-cross-area", "sensor": public_device(sensor),
                    "message": "Датчик уже привязан к клапану другой зоны; автоматическая перепривязка запрещена",
                    "currentValves": [public_device(v) for v in linked_to],
                })
                continue
            candidates = [valve for valve in valves if valve["area_path"] == sensor["area_path"]]
            if kind == "temperature":
                warm = is_warm_floor(sensor["name"])
                candidates = [valve for valve in candidates if is_warm_floor(valve["name"]) == warm]
            if len(candidates) == 1:
                valve = candidates[0]
                proposals.append({
                    "kind": kind, "sensor": public_device(sensor), "valve": public_device(valve),
                    "attribute": attribute, "value": sensor["addr"],
                })
            elif not candidates:
                notes.append({
                    "kind": kind, "status": "no_same_zone_target", "sensor": public_device(sensor),
                    "message": "В той же зоне нет подходящего клапана; соседние зоны не используются",
                })
            else:
                questions.append({
                    "kind": f"{kind}-ambiguous", "sensor": public_device(sensor),
                    "message": "В зоне несколько подходящих клапанов; выберите нужный вручную",
                    "candidates": [public_device(v) for v in candidates],
                })
        for sensor in project.devices:
            if sensor["type"] == sensor_type and is_system_area(sensor["area_path"]):
                excluded[area_text(sensor["area_path"])] += 1
    return {
        "proposals": proposals, "questions": questions, "notes": notes,
        "excludedSystemAreas": dict(sorted(excluded.items())),
    }


def audit(project: Project) -> dict:
    generated_at = datetime.now(timezone.utc).isoformat()
    report: dict = {
        "ok": True, "generatedAt": generated_at,
        "source": {"sha256": hashlib.sha256(project.original_bytes).hexdigest()},
        "summary": {
            "devices": len(project.devices), "scripts": len(project.scripts),
            "areas": [area_text(area) for area in project.areas],
            "types": dict(sorted(Counter(device["type"] for device in project.devices).items())),
        },
        "examplesCommit": source_commit(), "scenarios": {}, "questions": [],
        "limitations": [
            "Аудит и статическая проверка не являются штатной компиляцией MimiSmart",
            "Наличие окон и назначение групп по названию требуют подтверждения при сомнениях",
            "Автоматический аудит не выполняет команды устройств и не изменяет проект",
        ],
    }
    active_lights = [d for d in project.devices if d["type"] in LIGHT_TYPES and not is_system_area(d["area_path"])]
    auto_targets = [
        d for d in project.devices
        if d["type"] in AUTO_TYPES and not is_system_area(d["area_path"])
    ]
    jalousie = [
        d for d in project.devices
        if (d["type"] in JALOUSIE_TYPES or (d["type"] == "virtual" and "jalousie" in normalize(d["sub_type"])))
        and not is_system_area(d["area_path"])
    ]
    applicable = {
        "automation": bool(auto_targets), "on_off_all": bool(active_lights),
        "master_jalousie": bool(jalousie), "cleaning": bool(project.active("leak-sensor") or project.active("valve")),
        "security": bool(project.active("motion-sensor")), "presence": bool(active_lights),
    }
    selected_presence, ambiguous_presence, presence_notes = choose_presence(project)
    for key, definition in SCENARIOS.items():
        scripts = project.matched(key)
        entries = [script_entry(project, script) for script in scripts]
        notes: list[str] = []
        review: list[dict] = []
        for entry, script in zip(entries, scripts):
            if not is_scenario_area(script["area_path"]):
                review.append({
                    "severity": "error", "code": "base-scenario-area",
                    "message": f"Базовый сценарий «{entry['name']}» должен находиться в области «Сценарии»; сейчас: {entry['area'] or 'корень'}",
                })
            review.extend(entry_review_issues(entry))
            code, _ = project.code(script)
            if code:
                review.extend(specific_defects(key, code))
        if not applicable[key]:
            status = "not_applicable"
            notes.append("В проекте не найдены устройства, которым нужен этот сценарий")
        elif not scripts:
            status = "missing"
        else:
            status = "present"
        if key == "on_off_all" and scripts:
            on_entries = [e for e in entries if normalize(e["name"]).startswith("вкл")]
            off_entries = [e for e in entries if normalize(e["name"]).startswith("выкл")]
            if not on_entries or not off_entries:
                status = "partial"
                notes.append("Нужны оба элемента: ВКЛ. Весь свет и ВЫКЛ. весь свет")
            for label, group, expected in (("ВКЛ", on_entries, "1"), ("ВЫКЛ", off_entries, "0")):
                for entry in group:
                    if entry["parameters"].get("WHATDO") != expected:
                        review.append({"severity": "error", "code": "onoff-whatdo", "message": f"Для {label} параметр WHATDO должен быть {expected}"})
        elif key == "automation" and scripts:
            for script in scripts:
                if not any(f"U{i:02d}" in script["attributes"] for i in range(100)):
                    status = "partial"
                    notes.append("Не заданы параметры U00…U99")
        elif key == "security":
            if status == "missing":
                status = "needs_review"
                notes.append("До создания нужны подтверждённые motion-sensor, AC3, IP и URL сирены")
            elif status == "present":
                notes.append("Охранная функция требует отдельного подтверждения и безопасных испытаний")
        elif key == "presence":
            notes.extend(presence_notes)
            if not scripts and applicable[key] and not selected_presence:
                status = "needs_review"
                notes.append("Не удалось автоматически выбрать подходящие группы света")
            if len(selected_presence) > 10:
                status = "needs_review"
                notes.append("Выбрано больше десяти групп; сократите список вручную")
        if review:
            status = "needs_review"
        report["scenarios"][key] = {
            "title": definition["title"], "canonicalFile": definition["file"],
            "status": status, "items": entries, "notes": notes,
            "reviewIssues": review,
        }
        if key == "presence":
            report["scenarios"][key]["selectedLights"] = [public_device(d) for d in selected_presence]
    if ambiguous_presence:
        report["questions"].append({
            "kind": "presence-window-zones",
            "message": "Подтвердите окна и необходимость имитации присутствия в перечисленных зонах",
            "zones": ambiguous_presence,
        })
    bindings = binding_audit(project)
    report["bindings"] = bindings
    report["questions"].extend(bindings["questions"])
    report["safety"] = {
        "sourceModified": False, "controllerConnected": False,
        "backupCreated": False,
        "message": "Это только аудит. Backup и пакет предложений создаются отдельной командой pnr_package.py",
    }
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description="Read-only аудит базовой пусконаладки MimiSmart")
    parser.add_argument("logic", help="Путь к снимку logic.xml")
    parser.add_argument("--scripts-dir", default="", help="Каталог файлов скриптов; по умолчанию каталог logic.xml")
    parser.add_argument("--output", default="", help="Новый JSON-файл отчёта")
    args = parser.parse_args()
    try:
        logic = Path(args.logic).expanduser()
        project = Project(logic, Path(args.scripts_dir).expanduser() if args.scripts_dir else logic.parent)
        result = audit(project)
        rendered = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
        if args.output:
            output = Path(args.output).expanduser()
            if output.exists():
                raise ValueError("Файл отчёта уже существует; выберите новый путь")
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_text(rendered, encoding="utf-8")
        print(rendered, end="")
    except (OSError, UnicodeError, ValueError, ET.ParseError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False, indent=2))
        raise SystemExit(1)


if __name__ == "__main__":
    main()
