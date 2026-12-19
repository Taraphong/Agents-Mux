#!/usr/bin/env python3
"""Fail when a stylesheet under templates/ has unbalanced braces.

A missing or extra brace is not a syntax error in the browser: modern CSS
nesting makes every rule after it a nested rule of the block above, so a whole
section of styles can stop matching with no console message and no red build.
This check turns that silent failure into a non-zero exit.

Usage:
    python3 scripts/checks/check_css_braces.py              # every templates/**/*.css
    python3 scripts/checks/check_css_braces.py file.css ...  # only these files
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_TARGET = ROOT / "templates"


def scan(path: Path) -> list[str]:
    """Return one message per brace problem found in path."""
    text = path.read_text(encoding="utf-8")
    open_lines: list[int] = []
    problems: list[str] = []
    line = 1
    index = 0
    length = len(text)

    while index < length:
        char = text[index]

        if char == "/" and text.startswith("/*", index):
            end = text.find("*/", index + 2)
            if end == -1:
                problems.append(f"{path}:{line}: unterminated /* comment")
                return problems
            line += text.count("\n", index, end)
            index = end + 2
            continue

        if char in "\"'":
            quote = char
            index += 1
            while index < length:
                if text[index] == "\\":
                    index += 2
                    continue
                if text[index] == quote:
                    index += 1
                    break
                if text[index] == "\n":
                    line += 1
                index += 1
            continue

        if char == "\n":
            line += 1
        elif char == "{":
            open_lines.append(line)
        elif char == "}":
            if open_lines:
                open_lines.pop()
            else:
                problems.append(f"{path}:{line}: unmatched '}}'")
        index += 1

    for opened in open_lines:
        problems.append(f"{path}:{opened}: this block is never closed")
    return problems


def main(argv: list[str]) -> int:
    targets = [Path(arg) for arg in argv[1:]] or [DEFAULT_TARGET]
    files: list[Path] = []
    for target in targets:
        if target.is_dir():
            files.extend(sorted(target.rglob("*.css")))
        elif target.is_file():
            files.append(target)
        else:
            print(f"error: no such file or directory: {target}", file=sys.stderr)
            return 2

    if not files:
        print(
            f"error: no CSS files found under {', '.join(map(str, targets))}",
            file=sys.stderr,
        )
        return 2

    problems: list[str] = []
    for path in files:
        try:
            problems.extend(scan(path))
        except UnicodeDecodeError as error:
            problems.append(f"{path}: not valid UTF-8 ({error})")

    if problems:
        for problem in problems:
            print(problem, file=sys.stderr)
        print(
            f"\n{len(problems)} brace problem(s); a missing brace makes every rule after it a nested rule that never matches.",
            file=sys.stderr,
        )
        return 1

    print(f"OK: {len(files)} CSS file(s), braces balanced")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
