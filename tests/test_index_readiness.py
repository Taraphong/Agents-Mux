"""The Index module readiness check used after server updates and restarts."""

import pytest

from core.index_readiness import (
    INDEX_ENTRY_PATH,
    IndexReadinessError,
    check_index_modules,
    relative_imports,
    resolve_module_path,
)


def test_relative_imports_find_static_side_effect_and_dynamic_specs():
    source = """import { a } from "./a.js?v=1";
import "./side.js";
export { b } from "../b.js";
const later = import("./later.js");"""
    assert relative_imports(source) == [
        "./a.js?v=1",
        "./side.js",
        "../b.js",
        "./later.js",
    ]


def test_resolve_module_path_keeps_the_import_path_without_its_query():
    assert (
        resolve_module_path(INDEX_ENTRY_PATH, "./modules/bootstrap-page.js?v=1")
        == "/templates/index/modules/bootstrap-page.js"
    )


def test_check_index_modules_follows_imports_once():
    modules = {
        INDEX_ENTRY_PATH: 'import { bootPage } from "./modules/bootstrap-page.js?v=1";',
        "/templates/index/modules/bootstrap-page.js": 'import { a } from "./a.js";',
        "/templates/index/modules/a.js": 'import { b } from "./b.js";',
        "/templates/index/modules/b.js": 'import { a } from "./a.js";',
    }
    fetched = []

    def fake_fetch(path):
        fetched.append(path)
        if path not in modules:
            raise IndexReadinessError(f"{path}: HTTP 404")
        return modules[path]

    assert check_index_modules(fake_fetch) == list(modules)
    assert fetched == list(modules)


def test_check_index_modules_reports_a_missing_import():
    def fake_fetch(path):
        if path == INDEX_ENTRY_PATH:
            return 'import { bootPage } from "./modules/bootstrap-page.js?v=1";'
        raise IndexReadinessError(f"{path}: HTTP 404")

    with pytest.raises(IndexReadinessError, match="bootstrap-page"):
        check_index_modules(fake_fetch)


def test_check_index_modules_rejects_an_empty_entry():
    with pytest.raises(IndexReadinessError, match="empty response"):
        check_index_modules(lambda _path: "")
