"""The Index module readiness check used after server updates and restarts."""

import urllib.error
import urllib.request

import pytest

from core import index_readiness
from core.index_readiness import (
    INDEX_ENTRY_PATH,
    IndexReadinessError,
    check_index_modules,
    http_fetcher,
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


def test_check_index_modules_wraps_os_errors():
    def broken_fetch(_path):
        raise OSError("network down")

    with pytest.raises(IndexReadinessError, match="network down"):
        check_index_modules(broken_fetch)


def test_check_index_modules_passes_through_a_readiness_error():
    def broken_fetch(_path):
        raise IndexReadinessError("already wrapped")

    with pytest.raises(IndexReadinessError, match="already wrapped"):
        check_index_modules(broken_fetch)


def test_check_index_modules_enforces_the_module_cap():
    def fetch(path):
        return f'import "./m{path.count("m") + 1}.js";'

    with pytest.raises(IndexReadinessError, match="more than 2 modules"):
        check_index_modules(fetch, max_modules=2)


def test_check_index_modules_skips_whitespace_only_source_check():
    with pytest.raises(IndexReadinessError, match="empty response"):
        check_index_modules(lambda _path: "   \n  ")


class FakeHTTPResponse:
    def __init__(self, body: bytes, status: int | None = 200):
        self.body = body
        if status is not None:
            self.status = status
        self.closed = False

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.closed = True
        return False

    def read(self, _limit):
        return self.body


class FakeOpener:
    def __init__(self, response=None, error=None):
        self.response = response
        self.error = error
        self.calls = []

    def open(self, url, timeout=None):
        self.calls.append((url, timeout))
        if self.error is not None:
            raise self.error
        return self.response


def patch_opener(monkeypatch, opener):
    captured = {}

    def build(*handlers):
        captured["handlers"] = handlers
        return opener

    monkeypatch.setattr(urllib.request, "build_opener", build)
    return captured


def test_http_fetcher_returns_decoded_text_and_strips_the_slash(monkeypatch):
    opener = FakeOpener(FakeHTTPResponse("hello café".encode(), 200))
    patch_opener(monkeypatch, opener)

    fetch = http_fetcher("http://127.0.0.1:5000/", 7.5)
    assert fetch("/templates/index/index.js") == "hello café"
    assert opener.calls == [("http://127.0.0.1:5000/templates/index/index.js", 7.5)]


def test_http_fetcher_accepts_responses_without_a_status(monkeypatch):
    opener = FakeOpener(FakeHTTPResponse(b"body", status=None))
    patch_opener(monkeypatch, opener)

    assert http_fetcher("http://localhost", 1)("/x.js") == "body"


def test_http_fetcher_reports_non_200_status(monkeypatch):
    opener = FakeOpener(FakeHTTPResponse(b"missing", 404))
    patch_opener(monkeypatch, opener)

    with pytest.raises(IndexReadinessError, match="/missing.js: HTTP 404"):
        http_fetcher("http://localhost", 1)("/missing.js")


def test_http_fetcher_wraps_network_errors(monkeypatch):
    opener = FakeOpener(error=urllib.error.URLError("connection refused"))
    patch_opener(monkeypatch, opener)

    with pytest.raises(IndexReadinessError, match="connection refused"):
        http_fetcher("http://localhost", 1)("/x.js")


def test_http_fetcher_wraps_timeouts(monkeypatch):
    opener = FakeOpener(error=TimeoutError("timed out"))
    patch_opener(monkeypatch, opener)

    with pytest.raises(IndexReadinessError, match="timed out"):
        http_fetcher("http://localhost", 1)("/x.js")


def test_http_fetcher_passes_through_a_readiness_error(monkeypatch):
    opener = FakeOpener(error=IndexReadinessError("bad status"))
    patch_opener(monkeypatch, opener)

    with pytest.raises(IndexReadinessError, match="bad status"):
        http_fetcher("http://localhost", 1)("/x.js")


def test_main_reports_success_with_a_count(monkeypatch, capsys):
    captured = {}

    def fake_fetcher(base_url, timeout):
        captured["base"] = base_url
        captured["timeout"] = timeout
        return lambda _path: ""

    monkeypatch.setattr(
        index_readiness, "check_index_modules", lambda _fetch: ["/a.js", "/b.js"]
    )
    monkeypatch.setattr(index_readiness, "http_fetcher", fake_fetcher)

    assert (
        index_readiness.main(["--url", "https://127.0.0.1:8443/", "--timeout", "2.5"])
        == 0
    )
    assert captured == {"base": "https://127.0.0.1:8443/", "timeout": 2.5}
    out = capsys.readouterr().out
    assert "Index modules ready (2 files)" in out


def test_main_builds_the_default_base_url(monkeypatch, capsys):
    captured = {}

    def fake_fetcher(base_url, timeout):
        captured["base"] = base_url
        return lambda _path: ""

    monkeypatch.setattr(
        index_readiness, "check_index_modules", lambda _fetch: ["/a.js"]
    )
    monkeypatch.setattr(index_readiness, "http_fetcher", fake_fetcher)

    assert index_readiness.main(["--scheme", "https", "--port", "8443", "--quiet"]) == 0
    assert captured["base"] == "https://127.0.0.1:8443"
    assert capsys.readouterr().out == ""


def test_main_defaults_to_http_port_5000(monkeypatch):
    captured = {}

    def fake_fetcher(base_url, timeout):
        captured["base"] = base_url
        return lambda _path: ""

    monkeypatch.setattr(
        index_readiness, "check_index_modules", lambda _fetch: ["/a.js"]
    )
    monkeypatch.setattr(index_readiness, "http_fetcher", fake_fetcher)

    assert index_readiness.main([]) == 0
    assert captured["base"] == "http://127.0.0.1:5000"


def test_main_returns_one_and_prints_the_error(monkeypatch, capsys):
    def fail(_fetch):
        raise IndexReadinessError("entry missing")

    monkeypatch.setattr(index_readiness, "check_index_modules", fail)
    monkeypatch.setattr(
        index_readiness, "http_fetcher", lambda _base, _timeout: lambda _path: ""
    )

    assert index_readiness.main(["--quiet"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "entry missing" in captured.err
