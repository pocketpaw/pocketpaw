# Tests for the nginx-combined HTTP access-log middleware (pocketpaw serve).
#
# Covers:
#   - the logged IP is the ASGI peer (scope["client"]); forwarding headers are
#     never read here, so a direct caller can't log an innocent IP. Behind a
#     proxy, uvicorn's ProxyHeadersMiddleware (FORWARDED_ALLOW_IPS) resolves the
#     peer first; the chain tests wrap the app the same way.
#   - request fields are escaped nginx-style, so a request can't forge a line.
#   - the emitted line matches nginx-combined shape (method, path, status, UA).
#   - default (access_log_path unset) -> middleware NOT added by create_api_app().
#
# The IP/format cases mount AccessLogMiddleware on a minimal FastAPI app via
# TestClient (peer host "testclient"). The wiring cases exercise
# create_api_app() with Settings.load patched, since the middleware is opt-in
# at build time.

import re

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from pocketpaw.api.access_log import AccessLogMiddleware

# nginx-combined:
#   <ip> - - [<time>] "<METHOD> <path> HTTP/<ver>" <status> <bytes> "<ref>" "<ua>"
_COMBINED_RE = re.compile(
    r"^(?P<ip>\S+) - - "
    r"\[(?P<ts>[^\]]+)\] "
    r'"(?P<method>\S+) (?P<path>\S+) HTTP/(?P<ver>[\d.]+)" '
    r"(?P<status>\d{3}) (?P<size>\d+) "
    r'"(?P<referer>[^"]*)" "(?P<ua>[^"]*)"$'
)


@pytest.fixture
def logged_app(tmp_path):
    """A minimal app wrapped in AccessLogMiddleware writing to a tmp file."""
    log_file = tmp_path / "nested" / "access.log"
    app = FastAPI()

    @app.get("/hello")
    async def hello():
        return {"ok": True}

    app.add_middleware(AccessLogMiddleware, log_path=str(log_file))
    return app, log_file


def _read_last_line(path):
    lines = path.read_text().splitlines()
    assert lines, f"no lines written to {path}"
    return lines[-1]


# ---------------------------------------------------------------------------
# Client IP: the ASGI peer, never a request header
# ---------------------------------------------------------------------------


def test_spoofed_forwarding_headers_are_ignored(logged_app):
    """A direct client can't put someone else's IP in the log.

    If CF-Connecting-IP / X-Forwarded-For were read here, any caller could
    name an innocent address and CrowdSec would ban it.
    """
    app, log_file = logged_app
    client = TestClient(app)
    resp = client.get(
        "/hello",
        headers={
            "CF-Connecting-IP": "203.0.113.9",
            "X-Forwarded-For": "198.51.100.7, 10.0.0.1",
        },
    )
    assert resp.status_code == 200
    m = _COMBINED_RE.match(_read_last_line(log_file))
    assert m is not None
    # TestClient's peer is "testclient"; neither header value may appear.
    assert m.group("ip") == "testclient"


def test_peer_ip_when_no_proxy_headers(logged_app):
    app, log_file = logged_app
    client = TestClient(app)
    resp = client.get("/hello")
    assert resp.status_code == 200
    m = _COMBINED_RE.match(_read_last_line(log_file))
    assert m is not None
    assert m.group("ip") == "testclient"


def _behind_uvicorn_proxy_headers(app, trusted):
    """Wrap ``app`` the way ``uvicorn.run`` does (proxy_headers=True and
    ``FORWARDED_ALLOW_IPS`` as the trusted list)."""
    from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

    return ProxyHeadersMiddleware(app, trusted_hosts=trusted)


def test_real_client_ip_from_trusted_proxy_chain(logged_app):
    """Behind a trusted proxy, the logged IP is the first untrusted XFF hop
    counted from the right, so a client-supplied leftmost entry is ignored."""
    app, log_file = logged_app
    client = TestClient(_behind_uvicorn_proxy_headers(app, "testclient,10.0.0.0/8"))
    resp = client.get(
        "/hello",
        # client forged "6.6.6.6"; the proxy appended the real client 198.51.100.7
        # and an internal hop 10.0.0.5.
        headers={"X-Forwarded-For": "6.6.6.6, 198.51.100.7, 10.0.0.5"},
    )
    assert resp.status_code == 200
    m = _COMBINED_RE.match(_read_last_line(log_file))
    assert m is not None
    assert m.group("ip") == "198.51.100.7"


def test_untrusted_peer_cannot_use_forwarded_for(logged_app):
    """A peer outside FORWARDED_ALLOW_IPS gets logged as itself."""
    app, log_file = logged_app
    client = TestClient(_behind_uvicorn_proxy_headers(app, "10.0.0.0/8"))
    resp = client.get("/hello", headers={"X-Forwarded-For": "198.51.100.7"})
    assert resp.status_code == 200
    m = _COMBINED_RE.match(_read_last_line(log_file))
    assert m is not None
    assert m.group("ip") == "testclient"


# ---------------------------------------------------------------------------
# Log-line forgery: request fields are escaped, one request = one line
# ---------------------------------------------------------------------------


def test_encoded_newline_in_path_cannot_forge_a_line(logged_app):
    app, log_file = logged_app
    client = TestClient(app)
    forged = "/x%0A6.6.6.6%20-%20-%20[01/Jan/2026:00:00:00%20+0000]%20%22GET%20/wp-login.php"
    client.get(forged)
    lines = log_file.read_text().splitlines()
    assert len(lines) == 1, lines
    m = _COMBINED_RE.match(lines[0])
    assert m is not None, lines[0]
    assert m.group("ip") == "testclient"


def test_quotes_and_control_chars_in_headers_are_escaped(logged_app):
    app, log_file = logged_app
    client = TestClient(app)
    client.get(
        "/hello",
        headers={
            "User-Agent": 'evil" 200 0 "-" "x',
            "Referer": "a\\b\tc",
        },
    )
    lines = log_file.read_text().splitlines()
    assert len(lines) == 1, lines
    m = _COMBINED_RE.match(lines[0])
    assert m is not None, lines[0]
    assert m.group("status") == "200"
    assert '"' not in m.group("ua")
    assert "\\x22" in m.group("ua")
    assert "\t" not in m.group("referer")


# ---------------------------------------------------------------------------
# nginx-combined shape
# ---------------------------------------------------------------------------


def test_line_matches_nginx_combined_shape(logged_app):
    app, log_file = logged_app
    client = TestClient(app)
    resp = client.get("/hello", headers={"User-Agent": "curl/8.0"})
    assert resp.status_code == 200

    line = _read_last_line(log_file)
    m = _COMBINED_RE.match(line)
    assert m is not None, f"line did not match nginx-combined: {line!r}"
    assert m.group("method") == "GET"
    assert m.group("path") == "/hello"
    assert m.group("status") == "200"
    assert m.group("ua") == "curl/8.0"
    assert m.group("ver")  # HTTP version present


def test_query_string_included_in_path(logged_app):
    app, log_file = logged_app
    client = TestClient(app)
    resp = client.get("/hello?probe=../../etc/passwd")
    assert resp.status_code == 200
    m = _COMBINED_RE.match(_read_last_line(log_file))
    assert m is not None
    assert m.group("path").startswith("/hello?")
    assert "probe=" in m.group("path")


# ---------------------------------------------------------------------------
# Robustness — a write failure must never break the request
# ---------------------------------------------------------------------------


def test_write_failure_does_not_break_request(tmp_path, caplog):
    # Point the log at a path whose "parent" is an existing FILE, so mkdir and
    # open both fail. The request must still succeed.
    blocker = tmp_path / "blocker"
    blocker.write_text("i am a file, not a dir")
    bad_path = blocker / "sub" / "access.log"

    app = FastAPI()

    @app.get("/hello")
    async def hello():
        return {"ok": True}

    app.add_middleware(AccessLogMiddleware, log_path=str(bad_path))
    client = TestClient(app)
    resp = client.get("/hello")
    assert resp.status_code == 200  # request unaffected by the logging failure


# ---------------------------------------------------------------------------
# Opt-in wiring — middleware added only when access_log_path is set
# ---------------------------------------------------------------------------


def _has_access_log_middleware(app) -> bool:
    return any(mw.cls is AccessLogMiddleware for mw in app.user_middleware)


def _force_oss_backend(monkeypatch):
    """Pin the OSS ``file`` memory backend so create_api_app() doesn't try to
    build the ee-only mongodb backend from a developer's local config.json —
    keeps these wiring tests hermetic (CI has no mongodb config; a dev box may).
    """
    monkeypatch.setenv("POCKETPAW_MEMORY_BACKEND", "file")
    monkeypatch.setenv("POCKETPAW_IGNORE_CONFIG_JSON", "true")


def _patch_access_log_path(monkeypatch, value):
    """Make Settings.load() return the given access_log_path, preserving the
    real load path for everything else."""
    from pocketpaw.config import Settings

    real_load = Settings.load.__func__

    def _load(cls):
        s = real_load(cls)
        s.access_log_path = value
        return s

    monkeypatch.setattr(Settings, "load", classmethod(_load))


def test_middleware_absent_by_default(monkeypatch):
    """access_log_path unset → create_api_app() does NOT add the middleware."""
    _force_oss_backend(monkeypatch)
    _patch_access_log_path(monkeypatch, None)

    from pocketpaw.api.serve import create_api_app

    app = create_api_app()
    assert not _has_access_log_middleware(app)


def test_middleware_present_when_path_set(monkeypatch, tmp_path):
    """access_log_path set → create_api_app() adds the middleware."""
    _force_oss_backend(monkeypatch)
    _patch_access_log_path(monkeypatch, str(tmp_path / "access.log"))

    from pocketpaw.api.serve import create_api_app

    app = create_api_app()
    assert _has_access_log_middleware(app)


def test_unhandled_exception_logs_500(tmp_path):
    """A crash before any response is still a parseable line with status 500."""
    log_file = tmp_path / "access.log"
    app = FastAPI()

    @app.get("/boom")
    async def boom():
        raise RuntimeError("boom")

    app.add_middleware(AccessLogMiddleware, log_path=str(log_file))
    client = TestClient(app, raise_server_exceptions=False)
    client.get("/boom")
    m = _COMBINED_RE.match(_read_last_line(log_file))
    assert m is not None
    assert m.group("status") == "500"


# ---------------------------------------------------------------------------
# Size-based rotation: the log can't fill the disk
# ---------------------------------------------------------------------------


def test_log_rotates_by_size_and_keeps_backup_count(tmp_path):
    log_file = tmp_path / "access.log"
    app = FastAPI()

    @app.get("/hello")
    async def hello():
        return {"ok": True}

    app.add_middleware(AccessLogMiddleware, log_path=str(log_file), max_bytes=300, backup_count=2)
    client = TestClient(app)
    for _ in range(20):  # ~100-byte lines, far past 3 x 300 bytes
        client.get("/hello")

    names = sorted(p.name for p in tmp_path.iterdir())
    assert names == ["access.log", "access.log.1", "access.log.2"]
    for p in tmp_path.iterdir():
        assert p.stat().st_size <= 300
        # Every file holds whole, parseable lines.
        for line in p.read_text().splitlines():
            assert _COMBINED_RE.match(line), line
