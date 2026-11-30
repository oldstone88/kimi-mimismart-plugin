#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import json
import re
import shlex
import shutil
import subprocess
import uuid
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

from pnr_audit import SCENARIOS, Project

TARGET_RE = re.compile(r"^(?:([^@/\s]+)@)?(\[[0-9A-Fa-f:.]+\]|[A-Za-z0-9.-]+)(?::(\d{1,5}))?$")
MAX_LOGIC_BYTES = 20_000_000
MAX_SCRIPT_BYTES = 2_000_000


def parse_target(value: str, default_user: str, default_port: int) -> dict:
    match = TARGET_RE.fullmatch(value.strip())
    if not match:
        raise ValueError("Объект должен иметь вид [user@]host[:port], например root@192.0.2.10:12522")
    port = int(match.group(3) or default_port)
    if not 1 <= port <= 65535:
        raise ValueError("Некорректный SSH-порт")
    host = match.group(2)
    return {"user": match.group(1) or default_user, "host": host, "port": port, "destination": f"{match.group(1) or default_user}@{host}"}


class ReadOnlySsh:
    def __init__(
        self, target: dict, interactive: bool, timeout: int,
        control_dir: Path | None = None, identity_file: Path | None = None,
    ):
        self.target = target
        self.timeout = timeout
        self.control_path: str | None = None
        self.cwd: str | None = None
        self.options = [
            "ssh", "-p", str(target["port"]), "-o", "ConnectTimeout=15",
            "-o", f"BatchMode={'no' if interactive else 'yes'}",
        ]
        if identity_file is not None:
            self.options.extend(["-i", str(identity_file), "-o", "IdentitiesOnly=yes"])
        if control_dir is not None:
            # UNIX-сокеты OpenSSH ограничены примерно 104 байтами. Короткий
            # относительный ControlPath работает от временного cwd и остаётся в workspace.
            self.control_path = "s-%C"
            self.cwd = str(control_dir)
            self.options.extend([
                "-o", "ControlMaster=auto", "-o", f"ControlPath={self.control_path}",
                "-o", "ControlPersist=300",
            ])

    def close(self) -> bool:
        if self.control_path is None:
            return True
        try:
            result = subprocess.run(
                [*self.options, "-O", "exit", self.target["destination"]],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=10, check=False,
                cwd=self.cwd,
            )
            return result.returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            return False

    def read(self, remote_command: str, limit: int, timeout: int | None = None) -> bytes:
        command = [*self.options, self.target["destination"], remote_command]
        try:
            result = subprocess.run(
                command, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                timeout=timeout or self.timeout, check=False, cwd=self.cwd,
            )
        except FileNotFoundError as exc:
            raise RuntimeError("Не найден ssh; установите OpenSSH-клиент") from exc
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError("SSH не ответил вовремя; соединение остановлено") from exc
        if result.returncode != 0:
            message = result.stderr.decode("utf-8", errors="replace").strip()
            raise RuntimeError(f"SSH read-only команда завершилась с ошибкой: {message or result.returncode}")
        if len(result.stdout) > limit:
            raise RuntimeError(f"Удалённый файл больше допустимых {limit} байт")
        return result.stdout


def validate_remote_logic(value: str) -> PurePosixPath:
    path = PurePosixPath(value)
    if not path.is_absolute() or ".." in path.parts or path.name != "logic.xml":
        raise ValueError("--remote-logic должен быть абсолютным путём к logic.xml без ..")
    return path


def discover_logic(ssh: ReadOnlySsh) -> PurePosixPath:
    # Только поиск и чтение. Не отключаем проверку ключа и не скрываем ошибки SSH.
    command = "find / \\( -path /proc -o -path /sys -o -path /dev -o -path /run \\) -prune -o -type f -name logic.xml -print 2>/dev/null"
    output = ssh.read(command, 1_000_000, timeout=max(60, ssh.timeout)).decode("utf-8", errors="replace")
    paths = [line.strip() for line in output.splitlines() if line.strip()]
    if not paths:
        raise RuntimeError("logic.xml не найден; укажите --remote-logic вручную")
    if len(paths) > 1:
        raise RuntimeError("Найдено несколько logic.xml; выберите --remote-logic: " + ", ".join(paths[:20]))
    return validate_remote_logic(paths[0])


def local_script_path(root: Path, remote_logic: PurePosixPath, raw_path: str) -> tuple[PurePosixPath, Path]:
    relative = PurePosixPath(raw_path.lstrip("/"))
    if not raw_path or relative.is_absolute() or ".." in relative.parts:
        raise ValueError(f"Небезопасный path скрипта: {raw_path!r}")
    remote = remote_logic.parent / relative
    local = (root / Path(*relative.parts)).resolve()
    if root.resolve() != local and root.resolve() not in local.parents:
        raise ValueError("Локальный path скрипта выходит за каталог снимка")
    return remote, local


def take_snapshot(target: dict, output: Path, remote_logic_value: str, interactive: bool, timeout: int) -> dict:
    output = output.resolve()
    if output.exists() and any(output.iterdir()):
        raise ValueError("Каталог снимка не пуст; выберите новый каталог")
    output.parent.mkdir(parents=True, exist_ok=True)
    staging = output.with_name(f".{output.name}.tmp-{uuid.uuid4().hex}")
    ssh = ReadOnlySsh(target, interactive, timeout)
    try:
        staging.mkdir(parents=True)
        remote_logic = validate_remote_logic(remote_logic_value) if remote_logic_value else discover_logic(ssh)
        logic_bytes = ssh.read(f"cat -- {shlex.quote(str(remote_logic))}", MAX_LOGIC_BYTES)
        ET.fromstring(logic_bytes)
        (staging / "logic.xml").write_bytes(logic_bytes)

        # Сначала разбираем XML, затем скачиваем только файлы распознанных базовых сценариев.
        project = Project(staging / "logic.xml", staging)
        downloaded = []
        seen = set()
        for key in SCENARIOS:
            for script in project.matched(key):
                raw_path = script["path"]
                if raw_path in seen:
                    continue
                seen.add(raw_path)
                remote, local = local_script_path(staging, remote_logic, raw_path)
                data = ssh.read(f"cat -- {shlex.quote(str(remote))}", MAX_SCRIPT_BYTES)
                local.parent.mkdir(parents=True, exist_ok=True)
                local.write_bytes(data)
                downloaded.append({"path": raw_path, "sha256": hashlib.sha256(data).hexdigest()})

        manifest = {
            "ok": True, "createdAt": datetime.now(timezone.utc).isoformat(),
            "target": {"user": target["user"], "host": target["host"], "port": target["port"]},
            "remoteLogic": str(remote_logic), "logicSha256": hashlib.sha256(logic_bytes).hexdigest(),
            "scripts": downloaded, "readOnly": True, "remoteChanges": False,
            "authentication": "SSH password was not stored" if interactive else "Existing SSH authentication; no password stored",
        }
        (staging / "snapshot-manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        if output.exists():
            output.rmdir()
        staging.rename(output)
        return {**manifest, "output": str(output)}
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise


def main() -> None:
    parser = argparse.ArgumentParser(description="Read-only SSH-снимок logic.xml и базовых скриптов MimiSmart")
    parser.add_argument("target", help="[user@]host[:port], например root@192.0.2.10:12522")
    parser.add_argument("--output", required=True, help="Новый или пустой локальный каталог снимка")
    parser.add_argument("--user", default="root", help="SSH-пользователь по умолчанию")
    parser.add_argument("--port", type=int, default=22, help="SSH-порт по умолчанию")
    parser.add_argument("--remote-logic", default="", help="Абсолютный путь logic.xml, если их несколько")
    parser.add_argument("--interactive", action="store_true", help="Разрешить SSH спросить пароль в вашем Терминале; не используйте в неинтерактивном агенте")
    parser.add_argument("--timeout", type=int, default=45, help="Таймаут чтения в секундах")
    args = parser.parse_args()
    try:
        target = parse_target(args.target, args.user, args.port)
        result = take_snapshot(target, Path(args.output).expanduser(), args.remote_logic, args.interactive, args.timeout)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except (OSError, UnicodeError, ValueError, RuntimeError, ET.ParseError) as exc:
        print(json.dumps({"ok": False, "error": str(exc), "remoteChanges": False}, ensure_ascii=False, indent=2))
        raise SystemExit(1)


if __name__ == "__main__":
    main()
