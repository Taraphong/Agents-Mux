"""Gzip and ETag handling for text responses in core.http_cache."""

import gzip

import pytest
from flask import Flask, Response

from core import http_cache


@pytest.fixture(autouse=True)
def clean_gzip_cache(monkeypatch):
    monkeypatch.setattr(http_cache, "ASSET_GZIP_CACHE", {})


def make_response(body: bytes, mimetype: str = "text/html", etag: str | None = None):
    response = Response(body, mimetype=mimetype)
    if etag is not None:
        response.set_etag(etag)
    return response


def test_accepts_gzip_reads_the_request_header():
    app = Flask(__name__)
    with app.test_request_context("/"):
        assert http_cache.accepts_gzip() is False
    with app.test_request_context("/", headers={"Accept-Encoding": "gzip, deflate"}):
        assert http_cache.accepts_gzip() is True
    with app.test_request_context("/", headers={"Accept-Encoding": "GZIP"}):
        assert http_cache.accepts_gzip() is True
    with app.test_request_context("/", headers={"Accept-Encoding": "identity"}):
        assert http_cache.accepts_gzip() is False


def test_gzip_body_round_trips_and_caches_by_key():
    data = b"<html>" + b"x" * 4096 + b"</html>"
    first = http_cache.gzip_body(data, ("asset", 1, 2))
    second = http_cache.gzip_body(data, ("asset", 1, 2))

    assert gzip.decompress(first) == data
    assert second is first
    assert http_cache.ASSET_GZIP_CACHE[("asset", 1, 2)] is first


def test_gzip_body_without_a_cache_key_does_not_touch_the_cache():
    data = b"hello" * 500
    compressed = http_cache.gzip_body(data)
    assert gzip.decompress(compressed) == data
    assert http_cache.ASSET_GZIP_CACHE == {}


def test_gzip_body_clears_the_cache_when_full():
    data = b"payload" * 300
    for index in range(http_cache.ASSET_GZIP_CACHE_LIMIT):
        http_cache.ASSET_GZIP_CACHE[("old", index, 0)] = b"stale"
    http_cache.gzip_body(data, ("new", 1, 2))
    assert set(http_cache.ASSET_GZIP_CACHE) == {("new", 1, 2)}


@pytest.mark.parametrize(
    ("base", "gzipped", "expected"),
    [
        ('"abc"', False, '"abc"'),
        ('"abc"', True, '"abc-gzip"'),
        ('W/"abc"', True, '"abc-gzip"'),
        ("abc", False, '"abc"'),
        (' W/ "abc" ', True, '"abc-gzip"'),
    ],
)
def test_representation_etag_distinguishes_gzip_from_identity(base, gzipped, expected):
    assert http_cache.representation_etag(base, gzipped) == expected


def test_compress_response_gzips_html_for_gzip_clients():
    app = Flask(__name__)
    body = ("<p>" + "hello world " * 300 + "</p>").encode()
    with app.test_request_context("/", headers={"Accept-Encoding": "gzip"}):
        response = make_response(body, etag="base-etag")
        result = http_cache.compress_response(response)

    assert result.headers["Content-Encoding"] == "gzip"
    assert result.headers["ETag"] == '"base-etag-gzip"'
    assert "Accept-Encoding" in result.headers["Vary"]
    assert gzip.decompress(result.get_data()) == body


def test_compress_response_keeps_identity_for_other_clients():
    app = Flask(__name__)
    body = ("<p>" + "hello world " * 300 + "</p>").encode()
    with app.test_request_context("/", headers={"Accept-Encoding": "identity"}):
        response = make_response(body, mimetype="text/css")
        result = http_cache.compress_response(response)

    assert "Content-Encoding" not in result.headers
    assert (
        result.headers["ETag"]
        == '"' + __import__("hashlib").sha1(body).hexdigest() + '"'
    )
    assert result.get_data() == body
    assert "Accept-Encoding" in result.headers["Vary"]


def test_compress_response_uses_a_content_hash_when_no_etag_is_set():
    app = Flask(__name__)
    body = b"a" * 2048
    with app.test_request_context("/", headers={}):
        response = make_response(body, mimetype="application/javascript")
        result = http_cache.compress_response(response)

    assert result.headers["ETag"].startswith('"')
    assert result.headers["ETag"].endswith('"')
    assert result.get_data() == body


def test_compress_response_skips_small_bodies():
    app = Flask(__name__)
    with app.test_request_context("/", headers={"Accept-Encoding": "gzip"}):
        response = make_response(b"tiny", etag="small")
        result = http_cache.compress_response(response)

    assert "Content-Encoding" not in result.headers
    assert result.headers["ETag"] == '"small"'
    assert result.get_data() == b"tiny"


def test_compress_response_skips_other_statuses_and_encodings():
    app = Flask(__name__)
    body = b"x" * 4096
    with app.test_request_context("/", headers={"Accept-Encoding": "gzip"}):
        missing = make_response(body)
        missing.status_code = 404
        assert http_cache.compress_response(missing).status_code == 404
        assert "Content-Encoding" not in missing.headers

        encoded = make_response(body)
        encoded.headers["Content-Encoding"] = "br"
        result = http_cache.compress_response(encoded)
        assert result.headers["Content-Encoding"] == "br"
        assert result.get_data() == body


def test_compress_response_skips_non_text_mimetypes():
    app = Flask(__name__)
    body = b"\x00" * 4096
    with app.test_request_context("/", headers={"Accept-Encoding": "gzip"}):
        response = make_response(body, mimetype="application/octet-stream")
        result = http_cache.compress_response(response)
    assert "Content-Encoding" not in result.headers
    assert result.get_data() == body


def test_compress_response_uses_a_cache_key():
    app = Flask(__name__)
    body = b"<p>" + b"reused " * 500 + b"</p>"
    key = ("index", 1, 2)
    with app.test_request_context("/", headers={"Accept-Encoding": "gzip"}):
        first = http_cache.compress_response(make_response(body), cache_key=key)
        compressed = first.get_data()
        second = http_cache.compress_response(make_response(body), cache_key=key)

    assert second.get_data() == compressed
    assert http_cache.ASSET_GZIP_CACHE[key] == compressed


def test_compress_response_answers_a_matching_conditional_request_with_304():
    app = Flask(__name__)
    body = b"<p>" + b"cache me " * 400 + b"</p>"
    with app.test_request_context(
        "/",
        headers={
            "Accept-Encoding": "gzip",
            "If-None-Match": '"base-gzip"',
        },
    ):
        response = http_cache.compress_response(make_response(body, etag="base"))

    assert response.status_code == 304


def test_compress_response_rejects_a_mismatched_conditional_request():
    app = Flask(__name__)
    body = b"<p>" + b"cache me " * 400 + b"</p>"
    with app.test_request_context(
        "/",
        headers={
            "Accept-Encoding": "identity",
            "If-None-Match": '"base-gzip"',
        },
    ):
        response = http_cache.compress_response(make_response(body, etag="base"))

    assert response.status_code == 200
    assert response.get_data() == body


def test_compress_response_supports_byte_ranges_when_enabled():
    app = Flask(__name__)
    body = b"0123456789" * 400
    with app.test_request_context(
        "/",
        headers={"Range": "bytes=0-3", "Accept-Encoding": "identity"},
    ):
        response = http_cache.compress_response(
            make_response(body, etag="ranged"), accept_ranges=True
        )

    assert response.status_code == 206
    assert response.get_data() == b"0123"
    assert response.headers["Content-Range"].startswith("bytes 0-3/")


def test_compress_response_uses_declared_length_for_an_empty_body():
    app = Flask(__name__)
    with app.test_request_context("/", headers={"Accept-Encoding": "gzip"}):
        response = Response(b"", mimetype="text/html")
        response.headers["Content-Length"] = "4096"
        result = http_cache.compress_response(response)

    assert result.headers["ETag"].endswith('-gzip"')
    assert "Content-Encoding" not in result.headers


def test_compress_response_tolerates_a_bad_content_length():
    app = Flask(__name__)
    with app.test_request_context("/", headers={"Accept-Encoding": "gzip"}):
        response = Response(b"", mimetype="text/html")
        response.headers["Content-Length"] = "not-a-number"
        result = http_cache.compress_response(response)

    assert result.headers["ETag"].endswith('"')
    assert not result.headers["ETag"].endswith('-gzip"')
