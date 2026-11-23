#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import re

from _common import REFERENCES_DIR, read_text


def sections(text: str) -> list[dict]:
    separators = list(re.finditer(r"(?m)^_{10,}\s*$", text))
    result = []
    for index, separator in enumerate(separators):
        start = separator.end()
        end = separators[index + 1].start() if index + 1 < len(separators) else len(text)
        body = text[start:end].strip()
        if not body:
            continue
        start_line = text.count("\n", 0, start) + 1
        if start_line < 170:
            continue
        lines = [line.strip() for line in body.splitlines() if line.strip()]
        section = {
            "title": lines[0] if lines else "Без названия",
            "body": body,
            "start_line": start_line,
        }
        function_headings = list(re.finditer(
            r'(?m)^([A-Za-z][A-Za-z0-9_]{1,40})[ \t]*\n\1[ \t]*[—-]',
            body,
        ))
        if not function_headings:
            result.append(section)
            continue
        if function_headings[0].start() > 0:
            prefix = body[:function_headings[0].start()].strip()
            if prefix:
                result.append({**section, "body": prefix})
        for heading_index, heading in enumerate(function_headings):
            function_start = heading.start()
            function_end = (
                function_headings[heading_index + 1].start()
                if heading_index + 1 < len(function_headings)
                else len(body)
            )
            result.append({
                "title": heading.group(1),
                "body": body[function_start:function_end].strip(),
                "start_line": start_line + body[:function_start].count("\n"),
            })
    return result


def search(query: str, limit: int = 5, context: int = 700) -> list[dict]:
    text = read_text(REFERENCES_DIR / "mimismart-documentation.txt")
    terms = query.casefold().split()
    matches = []
    for section in sections(text):
        body_folded = section["body"].casefold()
        if not all(term in body_folded for term in terms):
            continue
        title_folded = section["title"].casefold()
        score = sum(20 * title_folded.count(term) for term in terms)
        score += sum(min(10, body_folded.count(term)) for term in terms)
        positions = [body_folded.find(term) for term in terms if body_folded.find(term) >= 0]
        position = min(positions) if positions else 0
        excerpt = section["body"][max(0, position - 120):position + context].strip()
        line = section["start_line"] + section["body"][:position].count("\n")
        matches.append({
            "title": section["title"],
            "line": line,
            "score": score,
            "excerpt": excerpt,
        })
    matches.sort(key=lambda item: (-item["score"], item["line"]))
    return matches[:limit]


def main() -> None:
    parser = argparse.ArgumentParser(description="Поиск по документации MimiSmart")
    parser.add_argument("query", help="Слова через пробел")
    parser.add_argument("--limit", type=int, default=5, help="Максимум 8 результатов")
    parser.add_argument("--context", type=int, default=700, help="Размер фрагмента, максимум 1500")
    args = parser.parse_args()
    if not args.query.strip():
        parser.error("Пустой запрос")
    results = search(
        args.query,
        max(1, min(args.limit, 8)),
        max(200, min(args.context, 1500)),
    )
    print(json.dumps({
        "count": len(results),
        "source": "references/mimismart-documentation.txt",
        "results": results,
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
