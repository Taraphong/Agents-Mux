"""TLS mode selection, certificate setup and the HTTPS server in core.tls."""

import ssl
import stat
import subprocess

import pytest

from core import tls


@pytest.fixture()
def tls_paths(tmp_path, monkeypatch):
    """Point TLS state at temporary files and clear the TLS environment."""
    cert_dir = tmp_path / "certs"
    monkeypatch.setattr(tls, "CERT_DIR", cert_dir)
    monkeypatch.setattr(tls, "ADHOC_CERT_FILE", cert_dir / "adhoc-cert.pem")
    monkeypatch.setattr(tls, "ADHOC_KEY_FILE", cert_dir / "adhoc-key.pem")
    monkeypatch.setattr(tls, "ENV_FILE", tmp_path / ".env")
    for name in tls.TLS_ENV_KEYS:
        monkeypatch.delenv(name, raising=False)
    return tmp_path


def write_pair(folder, cert_name="cert.pem", key_name="key.pem"):
    folder.mkdir(parents=True, exist_ok=True)
    cert = folder / cert_name
    key = folder / key_name
    cert.write_text("cert", encoding="utf-8")
    key.write_text("key", encoding="utf-8")
    return str(cert), str(key)


def test_configured_certificate_pair_prefers_the_default_pair(tls_paths):
    default_cert, default_key = write_pair(tls.CERT_DIR)
    env_cert, env_key = write_pair(tls_paths / "envcerts", "e-cert.pem", "e-key.pem")
    tls.os.environ["AI_WEB_TLS_CERT"] = env_cert
    tls.os.environ["AI_WEB_TLS_KEY"] = env_key

    assert tls.configured_certificate_pair() == (default_cert, default_key)


def test_configured_certificate_pair_uses_the_env_pair_when_present(tls_paths):
    cert, key = write_pair(tls_paths / "envcerts", "e-cert.pem", "e-key.pem")
    tls.os.environ["AI_WEB_TLS_CERT"] = cert
    tls.os.environ["AI_WEB_TLS_KEY"] = key

    assert tls.configured_certificate_pair() == (cert, key)


def test_configured_certificate_pair_rejects_missing_files(tls_paths):
    tls.os.environ["AI_WEB_TLS_CERT"] = str(tls_paths / "missing.pem")
    tls.os.environ["AI_WEB_TLS_KEY"] = str(tls_paths / "missing.key")
    assert tls.configured_certificate_pair() is None
    assert tls.configured_certificate_pair() is None


def test_server_tls_state_reports_plain_http(tls_paths):
    state = tls.server_tls_state()
    assert state == {
        "mode": "http",
        "kind": "none",
        "cert_exists": False,
        "key_exists": False,
        "pair_available": False,
        "adhoc": False,
    }


def test_server_tls_state_reports_a_certificate_pair(tls_paths):
    cert, key = write_pair(tls_paths / "certs-env", "c.pem", "k.pem")
    tls.os.environ["AI_WEB_TLS_CERT"] = cert
    tls.os.environ["AI_WEB_TLS_KEY"] = key

    state = tls.server_tls_state()
    assert state["mode"] == "https"
    assert state["kind"] == "cert"
    assert state["cert_exists"] is True
    assert state["key_exists"] is True
    assert state["pair_available"] is True
    assert state["adhoc"] is False


def test_server_tls_state_lets_adhoc_win_over_a_pair(tls_paths):
    cert, key = write_pair(tls_paths / "certs-env", "c.pem", "k.pem")
    tls.os.environ["AI_WEB_TLS_CERT"] = cert
    tls.os.environ["AI_WEB_TLS_KEY"] = key
    tls.os.environ["AI_WEB_TLS_ADHOC"] = "YES"

    state = tls.server_tls_state()
    assert state["kind"] == "adhoc"
    assert state["mode"] == "https"
    assert state["adhoc"] is True
    assert state["pair_available"] is True


def test_server_tls_state_reports_missing_files(tls_paths):
    tls.os.environ["AI_WEB_TLS_CERT"] = str(tls_paths / "gone.pem")
    tls.os.environ["AI_WEB_TLS_KEY"] = str(tls_paths / "gone.key")

    state = tls.server_tls_state()
    assert state["kind"] == "cert"
    assert state["cert_exists"] is False
    assert state["key_exists"] is False


def test_apply_tls_environment_sets_and_removes_values(tls_paths):
    tls.apply_tls_environment(
        {
            "AI_WEB_TLS_CERT": "/tmp/cert.pem",
            "AI_WEB_TLS_KEY": "",
            "AI_WEB_TLS_ADHOC": "1",
        }
    )
    assert tls.os.environ["AI_WEB_TLS_CERT"] == "/tmp/cert.pem"
    assert "AI_WEB_TLS_KEY" not in tls.os.environ
    assert tls.os.environ["AI_WEB_TLS_ADHOC"] == "1"

    tls.apply_tls_environment({"AI_WEB_TLS_CERT": "", "AI_WEB_TLS_ADHOC": ""})
    assert "AI_WEB_TLS_CERT" not in tls.os.environ
    assert "AI_WEB_TLS_ADHOC" not in tls.os.environ


def test_update_env_file_rewrites_managed_keys_and_keeps_other_lines(tls_paths):
    tls.ENV_FILE.write_text(
        "# comment\n"
        "OPENAI_API_KEY=sk-keep-me\n"
        "AI_WEB_TLS_CERT=/old/cert.pem\n"
        "AI_WEB_TLS_CERT=/duplicate/cert.pem\n"
        "export AI_WEB_TLS_ADHOC=1\n"
        "OTHER=value\n",
        encoding="utf-8",
    )

    tls.update_env_file(
        {
            "AI_WEB_TLS_CERT": "/new/cert.pem",
            "AI_WEB_TLS_KEY": "",
            "AI_WEB_TLS_ADHOC": "",
        }
    )

    text = tls.ENV_FILE.read_text(encoding="utf-8")
    assert text == (
        "# comment\n"
        "OPENAI_API_KEY=sk-keep-me\n"
        "AI_WEB_TLS_CERT=/new/cert.pem\n"
        "OTHER=value\n"
    )
    assert stat.S_IMODE(tls.ENV_FILE.stat().st_mode) == 0o600
    assert sorted(path.name for path in tls.ENV_FILE.parent.iterdir()) == [".env"]


def test_update_env_file_creates_a_missing_file(tls_paths):
    target = tls_paths / "nested" / ".env"
    tls.ENV_FILE = target

    tls.update_env_file({"AI_WEB_TLS_KEY": "/tmp/key.pem"})

    assert target.read_text(encoding="utf-8") == "AI_WEB_TLS_KEY=/tmp/key.pem\n"


def test_update_env_file_reports_read_failures(tls_paths):
    tls.ENV_FILE = tls_paths
    with pytest.raises(OSError, match="Could not read the .env file"):
        tls.update_env_file({"AI_WEB_TLS_CERT": "/x"})


def test_update_env_file_cleans_up_when_replace_fails(tls_paths, monkeypatch):
    tls.ENV_FILE.write_text("KEEP=1\n", encoding="utf-8")
    temp_files = []

    def explode(_src, _dst):
        temp_files.extend(tls.ENV_FILE.parent.glob("..env.*.tmp"))
        raise OSError("disk full")

    monkeypatch.setattr(tls.os, "replace", explode)
    with pytest.raises(OSError):
        tls.update_env_file({"AI_WEB_TLS_CERT": "/x"})

    assert len(temp_files) == 1
    assert sorted(path.name for path in tls.ENV_FILE.parent.iterdir()) == [".env"]
    assert tls.ENV_FILE.read_text(encoding="utf-8") == "KEEP=1\n"


def test_tls_configuration_modes(tls_paths):
    assert tls.tls_configuration() is None

    tls.os.environ["AI_WEB_TLS_ADHOC"] = "on"
    assert tls.tls_configuration() == "adhoc"
    tls.os.environ.pop("AI_WEB_TLS_ADHOC")

    tls.os.environ["AI_WEB_TLS_CERT"] = "/tmp/cert.pem"
    with pytest.raises(SystemExit, match="together"):
        tls.tls_configuration()
    tls.os.environ["AI_WEB_TLS_KEY"] = "/tmp/key.pem"
    with pytest.raises(SystemExit, match="not found"):
        tls.tls_configuration()

    cert, key = write_pair(tls_paths / "pair", "cert.pem", "key.pem")
    tls.os.environ["AI_WEB_TLS_CERT"] = cert
    tls.os.environ["AI_WEB_TLS_KEY"] = key
    assert tls.tls_configuration() == (cert, key)


def test_is_ip_address_recognizes_ipv4_and_ipv6():
    assert tls._is_ip_address("127.0.0.1") is True
    assert tls._is_ip_address("::1") is True
    assert tls._is_ip_address("localhost") is False
    assert tls._is_ip_address("") is False


def test_adhoc_certificate_reuses_existing_files(tls_paths):
    cert, key = write_pair(tls.CERT_DIR, "adhoc-cert.pem", "adhoc-key.pem")
    assert tls.adhoc_certificate() == (cert, key)


def test_adhoc_certificate_requires_openssl(tls_paths, monkeypatch):
    monkeypatch.setattr(tls.shutil, "which", lambda _name: None)
    with pytest.raises(RuntimeError, match="openssl was not found"):
        tls.adhoc_certificate()


def _fake_openssl(calls):
    def fake_run(cmd, **_kwargs):
        calls.append(cmd)
        keyout = cmd[cmd.index("-keyout") + 1]
        out = cmd[cmd.index("-out") + 1]
        with open(keyout, "w", encoding="utf-8") as handle:
            handle.write("key")
        with open(out, "w", encoding="utf-8") as handle:
            handle.write("cert")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    return fake_run


def test_adhoc_certificate_generates_with_openssl(tls_paths, monkeypatch):
    calls = []
    monkeypatch.setattr(tls.shutil, "which", lambda _name: "/usr/bin/openssl")
    monkeypatch.setattr(tls.socket, "gethostname", lambda: "phone")
    monkeypatch.setattr(
        tls.socket,
        "socket",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(OSError("no net")),
    )
    monkeypatch.setattr(tls.subprocess, "run", _fake_openssl(calls))

    cert, key = tls.adhoc_certificate()

    assert cert == str(tls.ADHOC_CERT_FILE)
    assert key == str(tls.ADHOC_KEY_FILE)
    assert tls.ADHOC_CERT_FILE.read_text(encoding="utf-8") == "cert"
    assert tls.ADHOC_KEY_FILE.read_text(encoding="utf-8") == "key"
    assert stat.S_IMODE(tls.ADHOC_KEY_FILE.stat().st_mode) == 0o600
    command = calls[0]
    san = command[command.index("-addext") + 1]
    assert san == "subjectAltName=DNS:localhost,IP:127.0.0.1,DNS:phone"
    assert not list(tls.CERT_DIR.glob(".*.tmp"))


def test_adhoc_certificate_includes_the_detected_address(tls_paths, monkeypatch):
    calls = []
    monkeypatch.setattr(tls.shutil, "which", lambda _name: "/usr/bin/openssl")
    monkeypatch.setattr(tls.socket, "gethostname", lambda: "localhost")

    class Probe:
        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return False

        def connect(self, _target):
            return None

        def getsockname(self):
            return ("192.168.1.50", 12345)

    monkeypatch.setattr(tls.socket, "socket", lambda *_args, **_kwargs: Probe())
    monkeypatch.setattr(tls.subprocess, "run", _fake_openssl(calls))

    tls.adhoc_certificate()

    san = calls[0][calls[0].index("-addext") + 1]
    assert "IP:192.168.1.50" in san
    assert "DNS:localhost" in san


def test_adhoc_certificate_tolerates_a_hostname_failure(tls_paths, monkeypatch):
    calls = []
    monkeypatch.setattr(tls.shutil, "which", lambda _name: "/usr/bin/openssl")
    monkeypatch.setattr(
        tls.socket, "gethostname", lambda: (_ for _ in ()).throw(OSError("no name"))
    )

    class Probe:
        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return False

        def connect(self, _target):
            raise OSError("no net")

    monkeypatch.setattr(tls.socket, "socket", lambda *_args, **_kwargs: Probe())
    monkeypatch.setattr(tls.subprocess, "run", _fake_openssl(calls))

    tls.adhoc_certificate()

    san = calls[0][calls[0].index("-addext") + 1]
    assert san == "subjectAltName=DNS:localhost,IP:127.0.0.1"


def test_adhoc_certificate_reports_openssl_failures(tls_paths, monkeypatch):
    def fail_run(cmd, **_kwargs):
        return subprocess.CompletedProcess(cmd, 1, "", "openssl error detail")

    monkeypatch.setattr(tls.shutil, "which", lambda _name: "/usr/bin/openssl")
    monkeypatch.setattr(tls.socket, "gethostname", lambda: "phone")
    monkeypatch.setattr(
        tls.socket, "socket", lambda *_args, **_kwargs: (_ for _ in ()).throw(OSError())
    )
    monkeypatch.setattr(tls.subprocess, "run", fail_run)

    with pytest.raises(RuntimeError, match="openssl error detail"):
        tls.adhoc_certificate()
    assert not tls.ADHOC_CERT_FILE.exists()
    assert not list(tls.CERT_DIR.glob(".*.tmp"))


def test_build_tls_context_uses_the_pair_and_adhoc_modes(monkeypatch):
    seen = []

    def fake_load(cert, key):
        seen.append((cert, key))
        return f"ctx:{cert}"

    monkeypatch.setattr(tls, "load_ssl_context", fake_load)
    assert tls.build_tls_context(("cert.pem", "key.pem")) == "ctx:cert.pem"
    monkeypatch.setattr(tls, "adhoc_certificate", lambda: ("adhoc.pem", "ahkey.pem"))
    assert tls.build_tls_context("adhoc") == "ctx:adhoc.pem"
    assert seen == [("cert.pem", "key.pem"), ("adhoc.pem", "ahkey.pem")]


def test_build_tls_context_turns_adhoc_failures_into_system_exit(monkeypatch):
    monkeypatch.setattr(
        tls,
        "adhoc_certificate",
        lambda: (_ for _ in ()).throw(RuntimeError("no openssl")),
    )
    with pytest.raises(
        SystemExit, match="Could not create the ad-hoc HTTPS certificate"
    ):
        tls.build_tls_context("adhoc")


def test_tls_server_initializes_with_the_context(monkeypatch):
    captured = {}

    def fake_init(self, host, port, app, handler=None, ssl_context=None):
        captured.update(
            {
                "host": host,
                "port": port,
                "app": app,
                "handler": handler,
                "ssl": ssl_context,
            }
        )

    monkeypatch.setattr(tls.ThreadedWSGIServer, "__init__", fake_init)
    server = tls.TLSServer("127.0.0.1", 0, "wsgi-app", "ctx-object")

    assert captured == {
        "host": "127.0.0.1",
        "port": 0,
        "app": "wsgi-app",
        "handler": tls.DrainingRequestHandler,
        "ssl": None,
    }
    assert server.tls_context == "ctx-object"
    assert server.ssl_context == "ctx-object"


def test_tls_server_handshakes_before_handling(monkeypatch):
    handled = []
    monkeypatch.setattr(
        tls.ThreadedWSGIServer,
        "process_request_thread",
        lambda self, request, address: handled.append((request, address)),
    )

    class FakeContext:
        def wrap_socket(self, request, server_side=False):
            assert server_side is True
            request.wrapped = True
            return request

    class FakeRequest:
        def __init__(self):
            self.timeouts = []
            self.wrapped = False

        def settimeout(self, value):
            self.timeouts.append(value)

        def close(self):
            self.closed = True

    server = object.__new__(tls.TLSServer)
    server.tls_context = FakeContext()
    request = FakeRequest()

    server.process_request_thread(request, ("1.2.3.4", 1234))

    assert request.timeouts == [tls.TLS_HANDSHAKE_TIMEOUT_SECONDS, None]
    assert request.wrapped is True
    assert handled == [(request, ("1.2.3.4", 1234))]


def test_tls_server_reports_a_failed_handshake_and_closes(monkeypatch):
    handled = []
    monkeypatch.setattr(
        tls.ThreadedWSGIServer,
        "process_request_thread",
        lambda self, request, address: handled.append((request, address)),
    )

    class FakeContext:
        def wrap_socket(self, request, server_side=False):
            raise ssl.SSLError("bad handshake")

    class FakeRequest:
        def __init__(self):
            self.closed = False

        def settimeout(self, _value):
            return None

        def close(self):
            self.closed = True

    logged = []
    server = object.__new__(tls.TLSServer)
    server.tls_context = FakeContext()
    server.log = lambda level, message: logged.append((level, message))
    request = FakeRequest()

    server.process_request_thread(request, ("1.2.3.4", 1234))

    assert handled == []
    assert request.closed is True
    assert logged and logged[0][0] == "info"
    assert "TLS handshake failed" in logged[0][1]


def test_tls_server_ignores_a_close_failure(monkeypatch):
    class FakeContext:
        def wrap_socket(self, request, server_side=False):
            raise OSError("connection reset")

    class FakeRequest:
        def settimeout(self, _value):
            return None

        def close(self):
            raise OSError("already closed")

    server = object.__new__(tls.TLSServer)
    server.tls_context = FakeContext()
    server.log = lambda *_args: None
    server.process_request_thread(FakeRequest(), ("1.2.3.4", 1234))


def test_draining_request_handler_sets_socket_linger(monkeypatch):
    monkeypatch.setattr(tls.WSGIRequestHandler, "setup", lambda self: None)
    recorded = []

    class Connection:
        def setsockopt(self, level, option, value):
            recorded.append((level, option, value))

    handler = object.__new__(tls.DrainingRequestHandler)
    handler.connection = Connection()
    handler.setup()
    assert recorded == [
        (
            tls.socket.SOL_SOCKET,
            tls.socket.SO_LINGER,
            tls.struct.pack("ii", 1, tls.RESPONSE_LINGER_SECONDS),
        )
    ]


def test_draining_request_handler_ignores_linger_errors(monkeypatch):
    monkeypatch.setattr(tls.WSGIRequestHandler, "setup", lambda self: None)

    class Connection:
        def setsockopt(self, *_args):
            raise OSError("not supported")

    handler = object.__new__(tls.DrainingRequestHandler)
    handler.connection = Connection()
    handler.setup()
