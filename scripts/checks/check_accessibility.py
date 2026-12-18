#!/usr/bin/env python3
"""Check basic names, dialog labels, keyboard focus and theme text contrast."""

from __future__ import annotations

import re
import sys
from html.parser import HTMLParser
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
VOID_ELEMENTS = {
    "area",
    "base",
    "br",
    "col",
    "embed",
    "hr",
    "img",
    "input",
    "link",
    "meta",
    "param",
    "source",
    "track",
    "wbr",
}
CONTROL_TAGS = {"input", "select", "textarea"}


class MarkupAudit(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.stack: list[tuple[str, dict[str, str | None]]] = []
        self.ids: set[str] = set()
        self.labels_for: set[str] = set()
        self.controls: list[tuple[str, dict[str, str | None], bool]] = []
        self.dialogs: list[dict[str, str | None]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        if values.get("id"):
            self.ids.add(str(values["id"]))
        if tag == "label" and values.get("for"):
            self.labels_for.add(str(values["for"]))
        if tag in CONTROL_TAGS:
            self.controls.append(
                (tag, values, any(parent == "label" for parent, _ in self.stack))
            )
        if values.get("role") in {"dialog", "alertdialog"}:
            self.dialogs.append(values)
        if tag not in VOID_ELEMENTS:
            self.stack.append((tag, values))

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        for index in range(len(self.stack) - 1, -1, -1):
            if self.stack[index][0] == tag:
                del self.stack[index:]
                return


def contrast_ratio(foreground: str, background: str) -> float:
    def luminance(color: str) -> float:
        if not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
            raise ValueError(f"unsupported color {color!r}")
        channels = [int(color[index : index + 2], 16) / 255 for index in (1, 3, 5)]
        linear = [
            value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4
            for value in channels
        ]
        return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]

    first, second = luminance(foreground), luminance(background)
    lighter, darker = max(first, second), min(first, second)
    return (lighter + 0.05) / (darker + 0.05)


def declarations(css: str, selector: str) -> dict[str, str]:
    blocks = re.findall(rf"{re.escape(selector)}\s*\{{([^}}]*)\}}", css)
    if not blocks:
        raise ValueError(f"missing {selector} palette")
    return dict(re.findall(r"(--[\w-]+)\s*:\s*([^;]+);", blocks[-1]))


def page_markup(page: str) -> str:
    """Read the page shell together with its Jinja partials."""
    page_root = ROOT / "templates" / page
    markup = [(page_root / f"{page}.html").read_text(encoding="utf-8")]
    partials = page_root / "partials"
    if partials.is_dir():
        markup.extend(
            path.read_text(encoding="utf-8") for path in sorted(partials.glob("*.html"))
        )
    return "\n".join(markup)


def main() -> int:
    failures: list[str] = []
    index_html = page_markup("index")
    pair_html = (ROOT / "templates/pair/pair.html").read_text(encoding="utf-8")
    css = (ROOT / "templates/index/index.css").read_text(encoding="utf-8")
    audits: list[tuple[str, MarkupAudit]] = []
    for page, markup in (("index", index_html), ("pair", pair_html)):
        audit = MarkupAudit()
        audit.feed(markup)
        audits.append((page, audit))
        for tag, attrs, wrapped in audit.controls:
            if (
                "hidden" in attrs
                or attrs.get("type") == "hidden"
                or attrs.get("aria-hidden") == "true"
                or attrs.get("tabindex") == "-1"
            ):
                continue
            control_id = str(attrs.get("id") or "")
            named = bool(
                wrapped
                or attrs.get("aria-label")
                or attrs.get("data-i18n-aria-label")
                or attrs.get("aria-labelledby")
                or (control_id and control_id in audit.labels_for)
            )
            if not named:
                failures.append(
                    f"{page}: unnamed {tag} control {control_id or '<no id>'}"
                )
        for dialog in audit.dialogs:
            labelled_by = dialog.get("aria-labelledby")
            if not labelled_by or str(labelled_by) not in audit.ids:
                failures.append(f"{page}: dialog has no valid aria-labelledby target")

    if not re.search(
        r":focus-visible[^{}]*\{[^}]*\b(outline|box-shadow)\s*:", css, re.S
    ):
        failures.append("index: keyboard focus styles need an outline or box shadow")

    palettes = [
        ("dark", declarations(css, ":root")),
        ("light", declarations(css, "body.light-theme")),
    ]
    for theme, palette in palettes:
        background = palette.get("--surface") or palette.get("--void")
        if not background:
            failures.append(f"{theme}: text contrast palette has no surface color")
            continue
        for token in ("--text", "--muted"):
            foreground = palette.get(token)
            if not foreground:
                failures.append(f"{theme}: text contrast palette has no {token}")
                continue
            try:
                ratio = contrast_ratio(foreground.strip(), background.strip())
            except ValueError as error:
                failures.append(f"{theme}: {error}")
                continue
            if ratio < 4.5:
                failures.append(
                    f"{theme}: {token} contrast is {ratio:.2f}:1 (needs 4.5:1)"
                )

    if failures:
        print("\n".join(f"- {failure}" for failure in failures), file=sys.stderr)
        return 1
    counts = ", ".join(
        f"{page}: {len(audit.controls)} controls" for page, audit in audits
    )
    print(
        f"Accessibility basics passed ({counts}; focus styles and theme text contrast checked)."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
