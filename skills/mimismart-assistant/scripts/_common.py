from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path
from typing import Any

SKILL_DIR = Path(__file__).resolve().parent.parent
REFERENCES_DIR = SKILL_DIR / "references"


def default_cache_dir() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Caches"
    else:
        base = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache"))
    return base / "kimi-mimismart-assistant"


CACHE_DIR = Path(os.environ["MIMISMART_CACHE_DIR"]).expanduser() if os.environ.get("MIMISMART_CACHE_DIR") else default_cache_dir()
SOURCE_DIR = CACHE_DIR / "source"
EXAMPLES_DIR = CACHE_DIR / "examples"


def read_text(path: Path, max_bytes: int = 2_000_000) -> str:
    if path.stat().st_size > max_bytes:
        raise ValueError(f"Файл больше {max_bytes} байт: {path}")
    return path.read_text(encoding="utf-8", errors="replace")


def safe_example_path(relative: str) -> Path:
    candidate = (EXAMPLES_DIR / relative).resolve()
    root = EXAMPLES_DIR.resolve()
    if candidate != root and root not in candidate.parents:
        raise ValueError("Путь примера выходит за пределы справочной базы")
    if not candidate.is_file():
        raise FileNotFoundError(relative)
    return candidate


def metadata_block(code: str) -> str:
    stripped = code.lstrip()
    if not stripped.startswith("/*"):
        return ""
    end = stripped.find("*/", 2)
    if end < 0:
        return ""
    return stripped[2:end].strip()


def parse_form_metadata(code: str) -> tuple[dict[str, Any] | None, str]:
    block = metadata_block(code)
    if not block or "{" not in block:
        return None, ""
    normalized = block.replace("“", '"').replace("”", '"').replace("’", "'")
    normalized = re.sub(
        r'([{,]\s*)([A-Za-z_][A-Za-z0-9_-]*)(\s*:)',
        r'\1"\2"\3',
        normalized,
    )
    normalized = re.sub(r",\s*([}\]])", r"\1", normalized)
    try:
        value = json.loads(normalized)
    except json.JSONDecodeError as exc:
        return None, f"Метаданные похожи на JSON, но не разобраны: {exc.msg} (строка {exc.lineno})"
    if not isinstance(value, dict):
        return None, "Корень метаданных должен быть объектом"
    return value, ""


def flatten_vars(value: Any) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    if isinstance(value, list):
        for entry in value:
            result.extend(flatten_vars(entry))
    elif isinstance(value, dict):
        result.append(value)
    return result


def variable_names(metadata: dict[str, Any]) -> list[str]:
    names: list[str] = []
    for entry in flatten_vars(metadata.get("vars", [])):
        value = entry.get("name")
        if isinstance(value, str):
            names.append(value)
        elif isinstance(value, list):
            names.extend(item for item in value if isinstance(item, str))
    return names
