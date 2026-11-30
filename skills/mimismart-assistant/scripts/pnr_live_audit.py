#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import shlex
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

from pnr_audit import SCENARIOS, Project, audit
from pnr_snapshot import (
    MAX_LOGIC_BYTES, MAX_SCRIPT_BYTES, ReadOnlySsh, discover_logic,
    local_script_path, parse_target, validate_remote_logic,
)


def live_audit(
    target: dict, output: Path, remote_logic_value: str, interactive: bool,
    timeout: int, temp_dir: Path, identity_file: str = "",
) -> dict:
    output = output.expanduser().resolve()
    if output.exists():
        raise ValueError("Файл отчёта уже существует; выберите новый путь")
    temp_dir = temp_dir.expanduser().resolve()
    if not temp_dir.is_dir():
        raise ValueError("Временный каталог должен существовать")
    identity_path = Path(identity_file).expanduser() if identity_file else None
    if identity_path is not None and not identity_path.is_file():
        raise ValueError("Файл SSH-ключа не найден; проверьте --identity-file")
    remote_logic = validate_remote_logic(remote_logic_value) if remote_logic_value else None
    temporary_path = Path(tempfile.mkdtemp(prefix=".mimismart-live-", dir=temp_dir))
    ssh = ReadOnlySsh(target, interactive, timeout, control_dir=temporary_path, identity_file=identity_path)
    connection_closed = False
    try:
        selected_logic = remote_logic or discover_logic(ssh)
        logic_bytes = ssh.read(f"cat -- {shlex.quote(str(selected_logic))}", MAX_LOGIC_BYTES)
        ET.fromstring(logic_bytes)
        logic_path = temporary_path / "logic.xml"
        logic_path.write_bytes(logic_bytes)
        project = Project(logic_path, temporary_path)
        seen = set()
        for key in SCENARIOS:
            for script in project.matched(key):
                raw_path = script["path"]
                if raw_path in seen:
                    continue
                seen.add(raw_path)
                remote, local = local_script_path(temporary_path, selected_logic, raw_path)
                data = ssh.read(f"cat -- {shlex.quote(str(remote))}", MAX_SCRIPT_BYTES)
                local.parent.mkdir(parents=True, exist_ok=True)
                local.write_bytes(data)
        result = audit(Project(logic_path, temporary_path))
        result["target"] = {"user": target["user"], "host": target["host"], "port": target["port"]}
        result["remoteLogic"] = str(selected_logic)
        result["safety"].update({
            "readOnly": True, "remoteChanges": False, "temporaryFilesRemoved": False,
            "message": "Живой read-only аудит; XML и скрипты во временном каталоге, удаляемом автоматически",
        })
    finally:
        connection_closed = ssh.close()
        import shutil
        shutil.rmtree(temporary_path, ignore_errors=True)
    result["safety"]["temporaryFilesRemoved"] = not temporary_path.exists()
    result["safety"]["sshConnectionClosed"] = connection_closed
    if not result["safety"]["temporaryFilesRemoved"]:
        raise RuntimeError("Не удалось подтвердить удаление временного каталога")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {"ok": True, "output": str(output), "target": result["target"], "remoteLogic": result["remoteLogic"], "remoteChanges": False, "temporaryFilesRemoved": True}


def main() -> None:
    parser = argparse.ArgumentParser(description="Живой read-only аудит MimiSmart с автоматическим удалением временных файлов")
    parser.add_argument("target", help="[user@]host[:port]")
    parser.add_argument("--output", required=True, help="Новый JSON-отчёт; временные XML и скрипты в него не копируются")
    parser.add_argument("--user", default="root")
    parser.add_argument("--port", type=int, default=22)
    parser.add_argument("--remote-logic", default="", help="Абсолютный путь logic.xml, если их несколько")
    parser.add_argument("--interactive", action="store_true", help="Разрешить SSH спросить пароль в вашем Терминале")
    parser.add_argument("--identity-file", default="", help="Путь к приватному SSH-ключу; содержимое ключа не сохраняется")
    parser.add_argument("--timeout", type=int, default=45)
    parser.add_argument("--temp-dir", default=".", help="Существующий каталог для автоматически удаляемых временных файлов")
    args = parser.parse_args()
    try:
        target = parse_target(args.target, args.user, args.port)
        result = live_audit(
            target, Path(args.output), args.remote_logic, args.interactive,
            args.timeout, Path(args.temp_dir), identity_file=args.identity_file,
        )
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except (OSError, UnicodeError, ValueError, RuntimeError, ET.ParseError) as exc:
        print(json.dumps({"ok": False, "error": str(exc), "remoteChanges": False}, ensure_ascii=False, indent=2))
        raise SystemExit(1)


if __name__ == "__main__":
    main()
