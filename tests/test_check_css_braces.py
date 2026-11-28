"""Tests for scripts/check_css_braces.py.

The checker lives outside the package, so it is loaded by path. It exists to
catch a missing brace that a browser accepts silently (CSS nesting turns every
following rule into a nested rule), so the checker itself must not regress
quietly: each case below pins one behaviour CI depends on.
"""

import importlib.util
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = PROJECT_ROOT / "scripts" / "check_css_braces.py"


@pytest.fixture(scope="module")
def checker():
    """Load scripts/check_css_braces.py as a module."""
    spec = importlib.util.spec_from_file_location("check_css_braces", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def write_css(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "sheet.css"
    path.write_text(text, encoding="utf-8")
    return path


def test_unclosed_block_reports_the_line_that_opened_it(checker, tmp_path, capsys):
    path = write_css(
        tmp_path,
        ".a { color: red; }\n"
        ".b {\n"
        "  color: blue;\n"
        "}\n"
        ".c {\n"
        "  color: green;\n",
    )

    problems = checker.scan(path)

    assert len(problems) == 1
    assert problems[0].startswith(f"{path}:5: ")
    assert "never closed" in problems[0]
    assert checker.main(["check_css_braces.py", str(path)]) == 1
    assert "never closed" in capsys.readouterr().err


def test_extra_closing_brace_is_reported(checker, tmp_path):
    path = write_css(tmp_path, ".a { color: red; }\n}\n")

    problems = checker.scan(path)

    assert len(problems) == 1
    assert problems[0].startswith(f"{path}:2: ")
    assert "unmatched '}'" in problems[0]
    assert checker.main(["check_css_braces.py", str(path)]) == 1


def test_braces_inside_comments_and_strings_are_ignored(checker, tmp_path):
    path = write_css(
        tmp_path,
        "/* a comment may contain } and { freely */\n"
        ".a::after { content: \"}\"; }\n"
        ".b { background: url('x{y}.png'); }\n"
        "/* another } here */\n",
    )

    assert checker.scan(path) == []
    assert checker.main(["check_css_braces.py", str(path)]) == 0


def test_unterminated_comment_is_reported(checker, tmp_path):
    path = write_css(tmp_path, ".a { color: red; }\n/* never closed\n")

    problems = checker.scan(path)

    assert len(problems) == 1
    assert "unterminated /* comment" in problems[0]
    assert checker.main(["check_css_braces.py", str(path)]) == 1


def test_every_template_stylesheet_is_balanced(checker, capsys):
    files = sorted((PROJECT_ROOT / "templates").rglob("*.css"))

    assert files, "templates/ should contain the app stylesheets"
    assert [problem for path in files for problem in checker.scan(path)] == []
    assert checker.main(["check_css_braces.py"]) == 0
    assert "braces balanced" in capsys.readouterr().out
