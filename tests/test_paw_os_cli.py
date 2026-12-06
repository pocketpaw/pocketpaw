# Tests for `paw os` (paw/cli.py group + paw/os_client.py): bare `paw os` still
# launches the dashboard, and login / logout / tools / call run the real MCP SDK
# (OAuthClientProvider, streamable HTTP transport, ClientSession) against an
# in-memory fake Paw OS served through httpx.MockTransport. The fake browser
# hits the real loopback socket from a thread. No network, no pocketpaw_ee.
# Mutation plan: tests/mutations/paw_os_cli.json.

from __future__ import annotations

import asyncio
import json
import logging
import stat
import sys
import threading
import time
import types
import urllib.error
import urllib.request
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx
import pytest
from click.testing import CliRunner

from pocketpaw.paw import os_client
from pocketpaw.paw.cli import main

BASE = "https://api.test"
STEP_UP = 'Bearer error="insufficient_scope", scope="growth:write"'


class FakePawOs:
    """Enough of the Paw OS public door (PRM, AS metadata, DCR, token, /mcp)."""

    def __init__(self) -> None:
        self.token_counter = 0
        self.valid_tokens: set[str] = set()
        self.issued: list[str] = []
        self.refresh_tokens: set[str] = set()
        self.codes: dict[str, str] = {}
        self.token_requests: list[dict] = []
        self.forbid: str | None = None
        self.authorization_endpoint = f"{BASE}/api/v1/oauth/authorize"
        self.tools: list[dict] = []
        self.calls: list[dict] = []
        self.call_result: dict = {"content": [{"type": "text", "text": "ok"}]}
        self.granted_scope = "sites:read"
        self.malformed_token_response = False
        self.open_door = False  # /mcp answers without a token (no 401, no flow)

    def _token(self) -> dict:
        self.token_counter += 1
        access = f"ppat_secret_access_{self.token_counter}"
        refresh = f"ppat_secret_refresh_{self.token_counter}"
        self.valid_tokens.add(access)
        self.refresh_tokens.add(refresh)
        self.issued += [access, refresh]
        return {
            "access_token": access,
            "token_type": "Bearer",
            "expires_in": 3600,
            "refresh_token": refresh,
            "scope": self.granted_scope,
        }

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/.well-known/oauth-protected-resource/mcp":
            return httpx.Response(
                200,
                json={
                    "resource": f"{BASE}/mcp",
                    "authorization_servers": [BASE],
                    "scopes_supported": ["sites:read", "growth:read", "growth:write"],
                },
            )
        if path == "/.well-known/oauth-authorization-server":
            return httpx.Response(
                200,
                json={
                    "issuer": BASE,
                    "authorization_endpoint": self.authorization_endpoint,
                    "token_endpoint": f"{BASE}/api/v1/oauth/token",
                    "registration_endpoint": f"{BASE}/api/v1/oauth/register",
                    "response_types_supported": ["code"],
                    "code_challenge_methods_supported": ["S256"],
                },
            )
        if path == "/api/v1/oauth/register":
            body = json.loads(request.content)
            return httpx.Response(
                201,
                json={**body, "client_id": "client-1", "token_endpoint_auth_method": "none"},
            )
        if path == "/api/v1/oauth/token":
            form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
            self.token_requests.append(form)
            if form.get("grant_type") == "authorization_code":
                if self.codes.pop(form.get("code", ""), None) is None:
                    return httpx.Response(400, json={"error": "invalid_grant"})
                if self.malformed_token_response:
                    self.issued.append("ppat_secret_leaked_refresh")
                    return httpx.Response(200, json={"refresh_token": "ppat_secret_leaked_refresh"})
                return httpx.Response(200, json=self._token())
            if form.get("grant_type") == "refresh_token":
                if form.get("refresh_token") not in self.refresh_tokens:
                    return httpx.Response(400, json={"error": "invalid_grant"})
                return httpx.Response(200, json=self._token())
            return httpx.Response(400, json={"error": "unsupported_grant_type"})
        if path == "/mcp" and request.method == "POST":
            return self._mcp(request)
        return httpx.Response(404)

    def _mcp(self, request: httpx.Request) -> httpx.Response:
        auth = request.headers.get("authorization", "")
        if not self.open_door and auth.removeprefix("Bearer ") not in self.valid_tokens:
            return httpx.Response(
                401,
                headers={
                    "WWW-Authenticate": (
                        f'Bearer resource_metadata="{BASE}/.well-known/'
                        f'oauth-protected-resource/mcp", scope="sites:read"'
                    )
                },
            )
        msg = json.loads(request.content)
        method = msg.get("method")
        if "id" not in msg:
            return httpx.Response(202)
        if method == "initialize":
            result = {
                "protocolVersion": msg["params"]["protocolVersion"],
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "fake-paw-os", "version": "0"},
            }
        elif method == "tools/list":
            result = {"tools": self.tools}
        elif method == "tools/call":
            if self.forbid:
                return httpx.Response(
                    403, headers={"WWW-Authenticate": self.forbid}, json={"error": "x"}
                )
            self.calls.append(msg["params"])
            result = self.call_result
        else:
            return httpx.Response(400)
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": msg["id"], "result": result})


class FakeBrowser:
    """webbrowser.open stand-in: approves (or not) by hitting the loopback."""

    def __init__(self, server: FakePawOs) -> None:
        self.server = server
        self.opened: list[str] = []
        self.mode = "approve"  # approve | deny | ignore
        self.responses: list[int] = []

    def __call__(self, url: str) -> bool:
        self.opened.append(url)
        if self.mode == "ignore":
            return True
        q = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
        if self.mode == "approve":
            code = f"code-{len(self.opened)}"
            self.server.codes[code] = q["state"]
            params = {"code": code, "state": q["state"]}
        else:
            params = {"error": "access_denied", "state": q["state"]}
        target = f"{q['redirect_uri']}?{urlencode(params)}"

        def hit() -> None:
            try:
                with urllib.request.urlopen(target, timeout=5) as r:
                    self.responses.append(r.status)
            except urllib.error.HTTPError as e:
                self.responses.append(e.code)

        threading.Thread(target=hit, daemon=True).start()
        return True


@pytest.fixture
def paw_os(tmp_path, monkeypatch):
    server = FakePawOs()
    browser = FakeBrowser(server)
    monkeypatch.setattr("pocketpaw.mcp.oauth_store.get_config_dir", lambda: tmp_path)
    monkeypatch.setattr(os_client, "_transport", httpx.MockTransport(server.handle))
    monkeypatch.setattr(os_client.webbrowser, "open", browser)
    monkeypatch.delenv("PAW_OS_URL", raising=False)
    return types.SimpleNamespace(server=server, browser=browser, dir=tmp_path / "mcp_oauth")


def run(*args: str, env: dict | None = None):
    return CliRunner().invoke(main, ["os", "--base-url", BASE, *args], env=env)


def login(paw_os, *args: str):
    result = run("login", *args)
    assert result.exit_code == 0, result.output
    return result


def token_file(paw_os):
    return paw_os.dir / "paw-os-api.test-443.json"


def assert_no_secret(paw_os, *texts: str) -> None:
    assert paw_os.server.issued
    for secret in paw_os.server.issued:
        for text in texts:
            assert secret not in text


# --- bare paw os ---------------------------------------------------------------------


def test_bare_paw_os_still_launches_the_dashboard(monkeypatch):
    calls = []
    fake = types.ModuleType("pocketpaw.dashboard")
    fake.run_dashboard = lambda **kw: calls.append(kw)
    monkeypatch.setitem(sys.modules, "pocketpaw.dashboard", fake)

    assert CliRunner().invoke(main, ["os"]).exit_code == 0
    assert CliRunner().invoke(main, ["os", "-p", "9001", "--dev"]).exit_code == 0
    assert calls == [
        {"host": "127.0.0.1", "port": 8888, "open_browser": True, "dev": False},
        {"host": "127.0.0.1", "port": 9001, "open_browser": True, "dev": True},
    ]


def test_subcommand_does_not_launch_the_dashboard(paw_os, monkeypatch):
    fake = types.ModuleType("pocketpaw.dashboard")
    fake.run_dashboard = lambda **kw: pytest.fail("dashboard launched")
    monkeypatch.setitem(sys.modules, "pocketpaw.dashboard", fake)
    assert run("logout").exit_code == 0


# --- login ---------------------------------------------------------------------------


def test_login_happy_path_pkce_resource_and_0600_file(paw_os, caplog):
    caplog.set_level(logging.DEBUG)
    result = login(paw_os)

    assert len(paw_os.browser.opened) == 1
    url = urlsplit(paw_os.browser.opened[0])
    q = {k: v[0] for k, v in parse_qs(url.query).items()}
    assert (url.scheme, url.hostname, url.path) == ("https", "api.test", "/api/v1/oauth/authorize")
    assert q["code_challenge_method"] == "S256" and q["code_challenge"]
    assert q["resource"] == f"{BASE}/mcp"
    assert "scope" not in q  # no --scope, nothing stored: the server picks
    assert urlsplit(q["redirect_uri"]).hostname == "127.0.0.1"
    exchange = paw_os.server.token_requests[0]
    assert exchange["resource"] == f"{BASE}/mcp" and exchange["code_verifier"]
    assert paw_os.browser.responses == [200]

    path = token_file(paw_os)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    stored = json.loads(path.read_text())
    assert stored["tokens"]["access_token"] == "ppat_secret_access_1"
    assert stored["oauth_metadata"]["token_endpoint"].endswith("/api/v1/oauth/token")
    assert "Signed in" in result.stdout
    assert_no_secret(paw_os, result.stdout, result.stderr, caplog.text)


def test_login_asks_for_stored_scopes_plus_requested(paw_os):
    login(paw_os, "--scope", "growth:write", "--scope", "growth:read")
    q = parse_qs(urlsplit(paw_os.browser.opened[-1]).query)
    assert q["scope"] == ["growth:write growth:read"]

    paw_os.server.granted_scope = "sites:read growth:read"
    login(paw_os)  # no --scope: ask for nothing, the server picks
    assert "scope" not in parse_qs(urlsplit(paw_os.browser.opened[-1]).query)
    login(paw_os, "--scope", "growth:write")  # step-up keeps what is held
    q = parse_qs(urlsplit(paw_os.browser.opened[-1]).query)
    assert q["scope"] == ["sites:read growth:read growth:write"]
    assert len(paw_os.browser.opened) == 3  # a valid stored token never skips the flow


def test_login_refuses_an_authorize_page_on_another_host(paw_os):
    paw_os.server.authorization_endpoint = "https://evil.test/authorize"
    result = run("login")
    assert result.exit_code == 1
    assert "Refusing to open a sign-in page on evil.test" in result.output
    assert paw_os.browser.opened == []


def test_login_timeout_exits_cleanly(paw_os, monkeypatch):
    monkeypatch.setattr(os_client, "LOGIN_TIMEOUT_S", 0.3)
    paw_os.browser.mode = "ignore"
    result = run("login")
    assert result.exit_code == 1
    assert "Timed out" in result.output and "Traceback" not in result.output
    assert not token_file(paw_os).exists() or "tokens" not in token_file(paw_os).read_text()


def test_malformed_token_response_never_echoes_its_body(paw_os, caplog):
    caplog.set_level(logging.DEBUG)
    paw_os.server.malformed_token_response = True
    result = run("login")
    assert result.exit_code == 1
    assert "Sign-in failed" in result.output and "Traceback" not in result.output
    assert_no_secret(paw_os, result.stdout, result.stderr, caplog.text)


def test_login_denied_exits_cleanly(paw_os):
    paw_os.browser.mode = "deny"
    result = run("login")
    assert result.exit_code == 1
    assert "Sign-in was not completed (access_denied)" in result.output


# --- loopback ------------------------------------------------------------------------


def test_loopback_binds_127_0_0_1_only():
    cb = os_client.LoopbackCallback()
    try:
        assert cb._sock.getsockname()[0] == "127.0.0.1"
        assert cb.redirect_uri == f"http://127.0.0.1:{cb.port}/callback"
    finally:
        cb.close()


async def test_loopback_refuses_wrong_state_then_accepts_the_right_one():
    cb = os_client.LoopbackCallback(timeout=5)
    cb.expected_state = "the-state"
    waiter = asyncio.create_task(cb.wait())
    await asyncio.sleep(0.05)
    async with httpx.AsyncClient() as client:
        url = f"http://127.0.0.1:{cb.port}"
        wrong = await client.get(f"{url}/callback", params={"code": "c", "state": "forged"})
        odd = await client.get(f"{url}/callback", params={"code": "c", "state": "\u00e9t\u00e9"})
        other = await client.get(f"{url}/favicon.ico")
        assert not waiter.done()
        right = await client.get(f"{url}/callback", params={"code": "c", "state": "the-state"})
    assert [r.status_code for r in (wrong, odd, other, right)] == [400, 400, 404, 200]
    assert await waiter == ("c", "the-state")
    cb.close()


async def test_loopback_times_out():
    cb = os_client.LoopbackCallback(timeout=0.1)
    with pytest.raises(os_client.PawOsError, match="Timed out"):
        await cb.wait()
    cb.close()


# --- tools ---------------------------------------------------------------------------


def _tool(name: str, read_only: bool | None, title: str = "", props: dict | None = None):
    tool = {"name": name, "inputSchema": {"type": "object", "properties": props or {}}}
    if title:
        tool["title"] = title
    if read_only is not None:
        tool["annotations"] = {"readOnlyHint": read_only}
    return tool


def test_tools_sorted_with_read_write_hint(paw_os, caplog):
    caplog.set_level(logging.DEBUG)
    paw_os.server.tools = [
        _tool("sites_publish", False, "Publish a site"),
        _tool("growth_get_today", True, "Today"),
        _tool("anything", None),
    ]
    login(paw_os)
    result = run("tools")
    assert result.exit_code == 0, result.output
    lines = result.stdout.splitlines()
    assert [ln.split()[0] for ln in lines] == ["anything", "growth_get_today", "sites_publish"]
    assert lines[0].split()[1] == "write"  # no hint: assume it writes
    assert lines[1].split()[1:] == ["read", "Today"]
    assert lines[2].split()[1] == "write"
    assert_no_secret(paw_os, result.stdout, result.stderr, caplog.text)

    raw = json.loads(run("tools", "--json").stdout)
    assert [t["name"] for t in raw] == ["anything", "growth_get_today", "sites_publish"]


def test_not_logged_in_says_run_login_and_opens_nothing(paw_os):
    result = run("tools")
    assert result.exit_code == 1
    assert "Not signed in to api.test. Run: paw os login" in result.output
    assert paw_os.browser.opened == []


def test_expired_access_token_is_refreshed_across_runs(paw_os):
    paw_os.server.tools = [_tool("t", True)]
    login(paw_os)
    path = token_file(paw_os)
    data = json.loads(path.read_text())
    data["tokens_saved_at"] = time.time() - 7200  # issued two hours ago, TTL one hour
    path.write_text(json.dumps(data))
    paw_os.server.valid_tokens.clear()  # the server agrees it expired

    result = run("tools")
    assert result.exit_code == 0, result.output
    assert paw_os.server.token_requests[-1]["grant_type"] == "refresh_token"
    assert paw_os.browser.opened[1:] == []


def test_rejected_session_asks_for_login_without_a_browser(paw_os):
    paw_os.server.tools = [_tool("t", True)]
    login(paw_os)
    paw_os.server.valid_tokens.clear()
    paw_os.server.refresh_tokens.clear()
    data = json.loads(token_file(paw_os).read_text())
    data["tokens_saved_at"] = 0
    token_file(paw_os).write_text(json.dumps(data))
    result = run("tools")
    assert result.exit_code == 1
    assert "Run: paw os login" in result.output
    assert len(paw_os.browser.opened) == 1


# --- call ----------------------------------------------------------------------------

SCHEMA_PROPS = {
    "site_id": {"type": "string"},
    "limit": {"type": "integer"},
    "ratio": {"anyOf": [{"type": "number"}, {"type": "null"}]},
    "draft": {"type": "boolean"},
    "tags": {"type": "array", "items": {"type": "string"}},
    "filter": {"type": "object"},
}


@pytest.fixture
def signed_in(paw_os):
    paw_os.server.tools = [_tool("growth_get_today", True, props=SCHEMA_PROPS)]
    login(paw_os)
    return paw_os


def test_call_builds_args_from_json_and_schema_flags(signed_in):
    signed_in.server.call_result = {
        "content": [{"type": "text", "text": "3 leads today"}],
        "structuredContent": {"leads": 3},
    }
    result = run(
        "call",
        "growth_get_today",
        "--json",
        '{"filter": {"stage": "new"}, "limit": 1}',
        "--site-id",
        "s1",
        "--limit=5",
        "--ratio",
        "0.5",
        "--draft",
        "--tags",
        "a",
        "--tags",
        "b",
    )
    assert result.exit_code == 0, result.output
    assert signed_in.server.calls == [
        {
            "name": "growth_get_today",
            "arguments": {
                "filter": {"stage": "new"},
                "limit": 5,
                "site_id": "s1",
                "ratio": 0.5,
                "draft": True,
                "tags": ["a", "b"],
            },
        }
    ]
    out = result.stdout
    assert out.startswith("3 leads today\n")
    assert json.loads(out.split("\n", 1)[1]) == {"leads": 3}

    only_json = run("call", "growth_get_today", "--json", "{}", "--json-output")
    assert json.loads(only_json.stdout) == {"leads": 3}


def test_call_rejects_unknown_flag_and_lists_inputs(signed_in):
    result = run("call", "growth_get_today", "--nope", "1")
    assert result.exit_code == 1
    assert "Unknown flag --nope for growth_get_today" in result.output
    assert "--site-id (string)" in result.output and "--filter (json only)" in result.output
    assert signed_in.server.calls == []


def test_call_rejects_nested_flag_and_bad_number(signed_in):
    assert "pass it with --json" in run("call", "growth_get_today", "--filter", "x").output
    assert "whole number" in run("call", "growth_get_today", "--limit", "many").output
    assert signed_in.server.calls == []


def test_call_exits_1_on_is_error(signed_in):
    signed_in.server.call_result = {
        "content": [{"type": "text", "text": "site not found"}],
        "isError": True,
    }
    result = run("call", "growth_get_today")
    assert result.exit_code == 1
    assert "site not found" in result.stdout


def test_step_up_from_403_header(signed_in):
    signed_in.server.forbid = STEP_UP
    result = run("call", "growth_get_today")
    assert result.exit_code == 1
    assert (
        "This needs the growth:write permission. Run: paw os login --scope growth:write"
        in result.output
    )
    assert len(signed_in.browser.opened) == 1  # only the login's; no surprise flow


@pytest.mark.parametrize("meta_value", [STEP_UP, ["Bearer realm=x", STEP_UP]])
def test_step_up_from_tool_result_meta(signed_in, meta_value):
    signed_in.server.call_result = {
        "content": [{"type": "text", "text": "missing permission"}],
        "isError": True,
        "_meta": {"mcp/www_authenticate": meta_value},
    }
    result = run("call", "growth_get_today")
    assert result.exit_code == 1
    assert "Run: paw os login --scope growth:write" in result.output


def test_parse_insufficient_scope_shapes():
    parse = os_client.parse_insufficient_scope
    assert parse(STEP_UP) == "growth:write"
    assert parse("Bearer scope=growth:read, error=insufficient_scope") == "growth:read"
    assert parse([None, STEP_UP]) == "growth:write"
    assert parse('Bearer error="insufficient_scope"') == ""
    assert parse('Bearer error="invalid_token", scope="sites:read"') is None
    assert parse(None) is None


# --- base URL / logout -----------------------------------------------------------------


@pytest.mark.parametrize("url", ["http://api.test", "ftp://api.test", "http://10.0.0.5:8888"])
def test_non_https_base_url_is_refused(paw_os, url):
    result = CliRunner().invoke(main, ["os", "--base-url", url, "tools"])
    assert result.exit_code == 1
    assert "must be https" in result.output
    env_result = CliRunner().invoke(main, ["os", "tools"], env={"PAW_OS_URL": url})
    assert "must be https" in env_result.output


def test_base_url_normalisation():
    norm = os_client.normalize_base_url
    assert norm(None) == "https://api.pocketpaw.xyz"
    assert norm("https://api.test/mcp/") == "https://api.test"
    assert norm("http://localhost:8888") == "http://localhost:8888"
    assert os_client.storage_name("http://localhost:8888") == "paw-os-localhost-8888"
    assert os_client.storage_name("https://API.Test") == "paw-os-api.test-443"
    assert os_client.storage_name("https://api.test:443") == "paw-os-api.test-443"
    assert os_client.storage_name("https://api-443") != os_client.storage_name("https://api")


def test_logout_deletes_the_stored_sign_in(paw_os):
    login(paw_os)
    assert token_file(paw_os).exists()
    assert "Signed out." in run("logout").output
    assert not token_file(paw_os).exists()
    assert "Was not signed in." in run("logout").output


def test_check_authorize_url():
    check = os_client.check_authorize_url
    check(f"{BASE}/api/v1/oauth/authorize?x=1", BASE, BASE)
    check(f"{BASE}:443/authorize", BASE, f"{BASE}:443")
    check("http://localhost:8888/authorize", "http://localhost:8888", "http://localhost:8888")
    with pytest.raises(os_client.PawOsError, match="not https"):
        check("http://api.test/authorize", BASE, BASE)
    with pytest.raises(os_client.PawOsError, match="evil.test"):
        check("https://evil.test/authorize", BASE, BASE)
    with pytest.raises(os_client.PawOsError, match="api.test:8443"):
        check(f"{BASE}:8443/authorize", BASE, BASE)
    with pytest.raises(os_client.PawOsError, match="credentials or backslashes"):
        check("https://evil.test\\@api.test/authorize", BASE, BASE)
    with pytest.raises(os_client.PawOsError, match="credentials or backslashes"):
        check("https://user@api.test/authorize", BASE, BASE)
    for auth_server in ("https://evil.test", "https://api.test:8443", None):
        with pytest.raises(os_client.PawOsError, match="not the base URL's own host"):
            check(f"{BASE}/authorize", BASE, auth_server)


@pytest.mark.parametrize(
    "url", ["http://local\nhost:8888", "https://api.test\t", " https://api.test"]
)
def test_base_url_with_whitespace_or_control_chars_is_refused(url):
    with pytest.raises(os_client.PawOsError, match="whitespace, control"):
        os_client.normalize_base_url(url)


def test_unknown_error_is_one_fixed_line_unless_debug(paw_os, monkeypatch):
    paw_os.server.tools = [_tool("t", True)]
    login(paw_os)

    async def boom(base_url):
        raise ExceptionGroup("g", [ZeroDivisionError("ppat_secret_in_message")])

    monkeypatch.setattr(os_client, "list_tools", boom)
    result = run("tools")
    assert result.exit_code == 1
    assert result.output == ("Error: ZeroDivisionError; run with PAW_OS_DEBUG=1 for details\n")
    debug = run("tools", env={"PAW_OS_DEBUG": "1"})
    assert debug.exit_code == 1 and isinstance(debug.exception, ExceptionGroup)


def test_login_without_a_stored_token_is_an_error(paw_os):
    paw_os.server.open_door = True
    result = run("login")
    assert result.exit_code == 1
    assert "Sign-in did not finish" in result.output and "Signed in" not in result.output
    assert paw_os.browser.opened == []


# --- token store ------------------------------------------------------------------------


def _store(paw_os):
    from pocketpaw.mcp.oauth_store import MCPTokenStorage

    return MCPTokenStorage("paw-os-api.test-443")


def test_store_parse_failure_logs_no_token_value(paw_os, caplog):
    caplog.set_level(logging.DEBUG)
    paw_os.dir.mkdir(exist_ok=True)
    token_file(paw_os).write_text(
        json.dumps(
            {
                "tokens": {"access_token": {"x": "AT-SECRET-456"}, "token_type": "Bearer"},
                "client_info": {"client_id": {"y": "CLIENT-SECRET-789"}, "redirect_uris": []},
            }
        )
    )
    result = run("tools")
    assert result.exit_code == 1 and "Not signed in" in result.output
    assert asyncio.run(_store(paw_os).get_client_info()) is None
    assert "Failed to parse MCP OAuth tokens" in caplog.text
    assert "Failed to parse MCP OAuth client info" in caplog.text
    for secret in ("AT-SECRET-456", "CLIENT-SECRET-789"):
        assert secret not in result.stderr and secret not in caplog.text


def test_store_writes_0600_into_a_0700_dir_and_fixes_a_wide_file(paw_os):
    paw_os.dir.mkdir(mode=0o755, exist_ok=True)
    paw_os.dir.chmod(0o755)
    path = token_file(paw_os)
    path.write_text("{}")
    path.chmod(0o644)
    store = _store(paw_os)
    assert stat.S_IMODE(paw_os.dir.stat().st_mode) == 0o700
    store.set_value("k", "v")
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert json.loads(path.read_text()) == {"k": "v"}
    assert [p.name for p in paw_os.dir.iterdir()] == [path.name]  # no temp file left


def test_store_replaces_a_symlink_instead_of_writing_through_it(paw_os, tmp_path):
    victim = tmp_path / "victim.txt"
    victim.write_text("keep me")
    victim.chmod(0o644)
    paw_os.dir.mkdir(exist_ok=True)
    path = token_file(paw_os)
    path.symlink_to(victim)
    _store(paw_os).set_value("k", "v")
    assert victim.read_text() == "keep me" and stat.S_IMODE(victim.stat().st_mode) == 0o644
    assert not path.is_symlink() and json.loads(path.read_text()) == {"k": "v"}
