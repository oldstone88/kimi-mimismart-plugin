#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path

from _common import CACHE_DIR, EXAMPLES_DIR, SOURCE_DIR, parse_form_metadata

SOURCE_URL = "https://github.com/oldstone88/mimismart.git"
ALLOWED_SUFFIXES = {".c", ".cpp", ".txt", ".md"}
MAX_FILE_BYTES = 2_000_000


def run_git(args: list[str], timeout: int = 180) -> str:
    try:
        result = subprocess.run(
            ["git", *args],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=timeout,
            check=False,
        )
    except FileNotFoundError as exc:
        raise RuntimeError("Для синхронизации примеров нужен Git") from exc
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("Git не ответил вовремя; проверьте сеть и повторите синхронизацию") from exc
    if result.returncode != 0:
        message = result.stderr.strip() or result.stdout.strip() or "неизвестная ошибка Git"
        raise RuntimeError(message)
    return result.stdout.strip()


def normalized_repo_url(value: str) -> str:
    return value.strip().rstrip("/").removesuffix(".git").casefold()


def update_source() -> str:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    if not SOURCE_DIR.exists():
        run_git(["clone", "--depth", "1", SOURCE_URL, str(SOURCE_DIR)])
    else:
        if not (SOURCE_DIR / ".git").is_dir():
            raise RuntimeError(f"Кэш источника не является Git-репозиторием: {SOURCE_DIR}")
        remote = run_git(["-C", str(SOURCE_DIR), "remote", "get-url", "origin"])
        if normalized_repo_url(remote) != normalized_repo_url(SOURCE_URL):
            raise RuntimeError(f"Неожиданный origin в кэше: {remote}")
        run_git(["-C", str(SOURCE_DIR), "pull", "--ff-only"])
    return run_git(["-C", str(SOURCE_DIR), "rev-parse", "HEAD"])


def build_catalog_entry(relative: Path, data: bytes, text: str) -> dict:
    metadata, _ = parse_form_metadata(text)
    description = metadata.get("desc", "") if metadata else ""
    tag = metadata.get("tag", "") if metadata else ""
    return {
        "path": relative.as_posix(),
        "category": relative.parts[0] if len(relative.parts) > 1 else "Общее",
        "description": description if isinstance(description, str) else "",
        "tag": tag if isinstance(tag, str) else "",
        "size": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
    }


def create_snapshot(commit: str) -> tuple[Path, list[dict], list[str]]:
    staging = Path(tempfile.mkdtemp(prefix=".examples-staging-", dir=CACHE_DIR))
    catalog: list[dict] = []
    skipped: list[str] = []
    try:
        for source in sorted(SOURCE_DIR.rglob("*")):
            if source.is_symlink() or not source.is_file():
                continue
            relative = source.relative_to(SOURCE_DIR)
            if ".git" in relative.parts or relative.suffix.casefold() not in ALLOWED_SUFFIXES:
                continue
            if source.stat().st_size > MAX_FILE_BYTES:
                skipped.append(relative.as_posix())
                continue
            data = source.read_bytes()
            text = data.decode("utf-8", errors="replace")
            destination = staging / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(data)
            catalog.append(build_catalog_entry(relative, data, text))

        (staging / "catalog.json").write_text(
            json.dumps(catalog, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        (staging / "source-commit.txt").write_text(commit + "\n", encoding="utf-8")
        upstream_license = SOURCE_DIR / "LICENSE"
        if upstream_license.is_file():
            shutil.copy2(upstream_license, staging / "LICENSE.upstream")
        return staging, catalog, skipped
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise


def activate_snapshot(staging: Path) -> None:
    backup = CACHE_DIR / f".examples-backup-{uuid.uuid4().hex}"
    had_previous = EXAMPLES_DIR.exists()
    try:
        if had_previous:
            EXAMPLES_DIR.rename(backup)
        staging.rename(EXAMPLES_DIR)
    except Exception:
        if not EXAMPLES_DIR.exists() and backup.exists():
            backup.rename(EXAMPLES_DIR)
        raise
    if had_previous:
        shutil.rmtree(backup, ignore_errors=True)


def sync() -> dict:
    commit = update_source()
    staging, catalog, skipped = create_snapshot(commit)
    try:
        activate_snapshot(staging)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    metadata = {
        "ok": True,
        "sourceUrl": SOURCE_URL.removesuffix(".git"),
        "sourceCommit": commit,
        "examplesDir": str(EXAMPLES_DIR),
        "count": len(catalog),
        "skippedLargeFiles": skipped,
        "updatedAt": datetime.now(timezone.utc).isoformat(),
    }
    (EXAMPLES_DIR / "sync-metadata.json").write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return metadata


def status() -> dict:
    path = EXAMPLES_DIR / "sync-metadata.json"
    if not path.is_file():
        return {
            "ok": False,
            "examplesDir": str(EXAMPLES_DIR),
            "message": "Примеры ещё не синхронизированы",
        }
    return json.loads(path.read_text(encoding="utf-8"))


def main() -> None:
    parser = argparse.ArgumentParser(description="Синхронизация примеров из oldstone88/mimismart")
    parser.add_argument("--status", action="store_true", help="Показать локальный статус без обращения к GitHub")
    args = parser.parse_args()
    try:
        result = status() if args.status else sync()
    except (OSError, RuntimeError, ValueError, json.JSONDecodeError) as exc:
        parser.exit(1, f"Ошибка синхронизации: {exc}\n")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
