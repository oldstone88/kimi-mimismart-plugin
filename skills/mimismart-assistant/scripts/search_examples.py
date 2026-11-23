#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
from pathlib import Path

from _common import EXAMPLES_DIR, read_text, safe_example_path

WARNING = "Примеры сообщества не проверены; используйте как референс, а не как гарантированно рабочий код."


def search(query: str, category: str = "", device_type: str = "", limit: int = 5) -> list[dict]:
    catalog = json.loads(read_text(EXAMPLES_DIR / "catalog.json"))
    terms = query.casefold().split()
    category_folded = category.casefold().strip()
    device_folded = device_type.casefold().strip()
    matches = []

    for entry in catalog:
        if category_folded and category_folded not in entry["category"].casefold():
            continue
        path = safe_example_path(entry["path"])
        text = read_text(path)
        haystack = f'{entry["path"]}\n{entry["description"]}\n{text}'.casefold()
        if terms and not all(term in haystack for term in terms):
            continue
        if device_folded and device_folded not in haystack:
            continue

        score = 0
        description = entry["description"].casefold()
        path_folded = entry["path"].casefold()
        text_folded = text.casefold()
        for term in terms:
            score += 20 * description.count(term)
            score += 8 * path_folded.count(term)
            score += min(8, text_folded.count(term))
        if not terms:
            score = 1

        position = -1
        for term in terms:
            position = text_folded.find(term)
            if position >= 0:
                break
        if position < 0:
            position = 0
        excerpt = text[max(0, position - 180):position + 900].strip()
        matches.append({
            "path": entry["path"],
            "category": entry["category"],
            "description": entry["description"],
            "tag": entry["tag"],
            "score": score,
            "excerpt": excerpt,
        })

    matches.sort(key=lambda item: (-item["score"], item["path"].casefold()))
    return matches[:limit]


def main() -> None:
    parser = argparse.ArgumentParser(description="Поиск по примерам MimiSmart")
    parser.add_argument("query", nargs="?", default="", help="Слова через пробел")
    parser.add_argument("--category", default="", help="Фильтр по категории")
    parser.add_argument("--device-type", default="", help="Например valve или leak-sensor")
    parser.add_argument("--limit", type=int, default=5, help="Максимум 10 результатов")
    parser.add_argument("--get", metavar="PATH", help="Вывести один пример целиком")
    args = parser.parse_args()

    if args.get:
        print(read_text(safe_example_path(args.get)), end="")
        return

    limit = max(1, min(args.limit, 10))
    results = search(args.query, args.category, args.device_type, limit)
    print(json.dumps({
        "count": len(results),
        "results": results,
        "warning": WARNING,
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
