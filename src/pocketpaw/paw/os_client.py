# paw os client: a thin MCP client of the Paw OS public door (`<base>/mcp`).
#
# The CLI wiring lives in paw/cli.py (`paw os login|logout|tools|call`); this
# module owns everything that talks to the server. There is no code per tool:
# `tools` lists what the server offers and `call` builds a tool's arguments from
# `--json` plus flags derived from its input schema at run time.
#
# Auth is the MCP SDK's OAuthClientProvider (RFC 9728 discovery, DCR, PKCE S256,
# RFC 8707 `resource`, refresh) with tokens in MCPTokenStorage, one file per base
# host at ~/.pocketpaw/mcp_oauth/paw-os-<host>.json (0600). Invariants:
#   * Only `login` may open a browser. Every other command fails with "Run: paw
#     os login" instead of letting the SDK start an authorization flow, and a 403
#     `insufficient_scope` (HTTP header, or a tool result's
#     `_meta["mcp/www_authenticate"]`) becomes a step-up message, never a flow.
#   * The loopback callback binds 127.0.0.1 only, answers only `/callback`, and
#     only accepts the `state` of the authorize URL it is waiting for (the SDK
#     checks state again). Loopback redirects may change port (RFC 8252 §7.3,
#     see api/oauth2/models.py `matches_redirect_uri`), so the port is ephemeral.
#   * The browser is opened only on an https (http on localhost for dev) URL on
#     the base URL's host, whose discovered authorization server is that host too.
#   * Token values are never printed or logged.
# `login` owns the requested scope (the SDK would replace it with the 401
# challenge's): none without `--scope` (the server's default), else the stored
# token's scopes plus the requested ones, so a step-up never drops a permission.

from __future__ import annotations

import asyncio
import hmac
import json
import re
import socket
import webbrowser
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any
from urllib.parse import parse_qs, parse_qsl, urlencode, urlsplit, urlunsplit

import click
import httpx

from pocketpaw.mcp.oauth_store import MCPTokenStorage

DEFAULT_BASE_URL = "https://api.pocketpaw.xyz"
CALLBACK_PATH = "/callback"
LOGIN_TIMEOUT_S = 300.0
WWW_AUTH_META_KEY = "mcp/www_authenticate"
_LOOPBACK_HOST = "127.0.0.1"
_LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


class PawOsError(Exception):
    """A failure whose message is fit to show in the terminal as is."""


class NotLoggedIn(PawOsError):
    pass


class InsufficientScope(PawOsError):
    def __init__(self, scope: str) -> None:
        self.scope = scope
        super().__init__(step_up_message(scope))


def step_up_message(scope: str) -> str:
    scopes = scope.split()
    if not scopes:
        return "This needs more permissions. Run: paw os login --scope <scope>"
    flags = " ".join(f"--scope {s}" for s in scopes)
    return f"This needs the {' '.join(scopes)} permission. Run: paw os login {flags}"


# --- base URL ----------------------------------------------------------------


def normalize_base_url(raw: str | None) -> str:
    """The origin to talk to. https only, except plain http on localhost for dev."""
    url = (raw or DEFAULT_BASE_URL).rstrip("/").removesuffix("/mcp").rstrip("/")
    if any(c.isspace() or ord(c) < 0x20 or ord(c) == 0x7F or c == "\\" for c in url):
        raise PawOsError("Refusing base URL: it contains whitespace, control characters or \\.")
    parts = urlsplit(url)
    if parts.query or parts.fragment or parts.username or parts.password:
        raise PawOsError(f"Refusing base URL {url!r}: no query, fragment or credentials.")
    if parts.scheme == "https" and parts.hostname:
        return url
    if parts.scheme == "http" and parts.hostname in _LOCAL_HOSTS:
        return url
    raise PawOsError(f"Refusing base URL {url!r}: it must be https (http only for localhost).")


def _host_port(url: str) -> tuple[str | None, int | None]:
    """(lowercased host, explicit port: the scheme default when none is given)."""
    parts = urlsplit(url)
    return parts.hostname, parts.port or {"https": 443, "http": 80}.get(parts.scheme)


def storage_name(base_url: str) -> str:
    """One token file per host and port, so dev and prod sign-ins never collide."""
    host, port = _host_port(base_url)
    return "paw-os-" + re.sub(r"[^a-z0-9.-]", "-", f"{host}-{port}")


# --- insufficient scope --------------------------------------------------------


def _auth_param(header: str, name: str) -> str | None:
    match = re.search(rf'(?:^|[\s,]){name}=(?:"([^"]*)"|([^\s,]+))', header)
    return None if match is None else (match.group(1) or match.group(2) or "")


def parse_insufficient_scope(header: str | list[str] | None) -> str | None:
    """The scope a `Bearer error="insufficient_scope"` challenge names.

    None when the challenge is not an insufficient-scope one; "" when it is but
    names no scope. Accepts one header value or a list of them (the `_meta` shape)."""
    if isinstance(header, list):
        for value in header:
            found = parse_insufficient_scope(value)
            if found is not None:
                return found
        return None
    if not isinstance(header, str) or _auth_param(header, "error") != "insufficient_scope":
        return None
    return _auth_param(header, "scope") or ""


def scope_from_result(result: Any) -> str | None:
    """Step-up scope carried by a tool error's `_meta["mcp/www_authenticate"]`."""
    meta = getattr(result, "meta", None) or {}
    return parse_insufficient_scope(meta.get(WWW_AUTH_META_KEY))


async def _raise_on_insufficient_scope(response: httpx.Response) -> None:
    """httpx response hook: stop on a 403 step-up before the SDK opens a browser."""
    if response.status_code == 403:
        scope = parse_insufficient_scope(response.headers.get("WWW-Authenticate"))
        if scope is not None:
            raise InsufficientScope(scope)


# --- loopback callback -----------------------------------------------------------


class LoopbackCallback:
    """One-shot `http://127.0.0.1:<port>/callback` receiver for the authorization code."""

    def __init__(self, port: int = 0, timeout: float = LOGIN_TIMEOUT_S) -> None:
        self.timeout = timeout
        self.expected_state: str | None = None
        self._future: asyncio.Future[tuple[str, str]] | None = None
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            self._sock.bind((_LOOPBACK_HOST, port))
        except OSError as e:
            self._sock.close()
            raise PawOsError(f"Could not listen on {_LOOPBACK_HOST}:{port} for sign-in: {e}")
        self._sock.listen(8)
        self._sock.setblocking(False)
        self.host, self.port = self._sock.getsockname()[:2]

    @property
    def redirect_uri(self) -> str:
        return f"http://{self.host}:{self.port}{CALLBACK_PATH}"

    def close(self) -> None:
        self._sock.close()

    def _consider(self, path: str, query: dict[str, list[str]]) -> tuple[str, str]:
        """(HTTP status line, body) for one request; resolves the future when done."""
        if path != CALLBACK_PATH:
            return "404 Not Found", "Not found."
        state = (query.get("state") or [""])[0]
        expected = self.expected_state
        if not (expected and state and hmac.compare_digest(state.encode(), expected.encode())):
            return "400 Bad Request", "This sign-in response is not the one paw os is waiting for."
        future = self._future
        if future is None or future.done():
            return "200 OK", "Already handled. You can close this tab."
        error = (query.get("error") or [""])[0]
        if error:
            reason = re.sub(r"[^a-z_]", "", error.lower())[:40] or "error"
            future.set_exception(PawOsError(f"Sign-in was not completed ({reason})."))
            return "200 OK", "Sign-in was not completed. You can close this tab."
        code = (query.get("code") or [""])[0]
        if not code:
            return "400 Bad Request", "Missing code."
        future.set_result((code, state))
        return "200 OK", "Signed in to Paw OS. You can close this tab."

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            line = (await asyncio.wait_for(reader.readline(), 10)).decode("latin-1")
            for _ in range(100):  # drain headers so closing never resets the browser
                header = await asyncio.wait_for(reader.readline(), 10)
                if header in (b"\r\n", b"\n", b""):
                    break
            target = line.split(" ")[1] if line.count(" ") >= 2 else ""
            parts = urlsplit(target)
            status, body = self._consider(parts.path, parse_qs(parts.query))
            data = body.encode()
            writer.write(
                f"HTTP/1.1 {status}\r\nContent-Type: text/plain; charset=utf-8\r\n"
                f"Content-Length: {len(data)}\r\nConnection: close\r\n\r\n".encode()
                + data
            )
            await writer.drain()
        except (OSError, TimeoutError, UnicodeError):
            pass
        finally:
            writer.close()

    async def wait(self) -> tuple[str, str]:
        """The SDK's callback_handler: (code, state) once the browser comes back."""
        self._future = asyncio.get_running_loop().create_future()
        server = await asyncio.start_server(self._handle, sock=self._sock)
        try:
            return await asyncio.wait_for(self._future, self.timeout)
        except TimeoutError:
            raise PawOsError(
                f"Timed out after {int(self.timeout)}s waiting for the browser sign-in. "
                "Run paw os login again."
            ) from None
        finally:
            server.close()


# --- OAuth provider ---------------------------------------------------------------


class _FreshLogin:
    """TokenStorage with the stored tokens hidden, so `login` always runs the flow."""

    def __init__(self, store: MCPTokenStorage) -> None:
        self._store = store

    async def get_tokens(self):
        return None

    async def set_tokens(self, tokens) -> None:
        await self._store.set_tokens(tokens)

    async def get_client_info(self):
        return await self._store.get_client_info()

    async def set_client_info(self, client_info) -> None:
        await self._store.set_client_info(client_info)


def _client_metadata(redirect_uri: str):
    from mcp.shared.auth import OAuthClientMetadata

    return OAuthClientMetadata(
        client_name="Paw OS CLI",
        redirect_uris=[redirect_uri],
        grant_types=["authorization_code", "refresh_token"],
        response_types=["code"],
        token_endpoint_auth_method="none",
    )


def _with_scope(url: str, scopes: list[str]) -> str:
    parts = urlsplit(url)
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k != "scope"]
    if scopes:
        query.append(("scope", " ".join(scopes)))
    return urlunsplit(parts._replace(query=urlencode(query)))


def check_authorize_url(url: str, base_url: str, auth_server_url: str | None) -> None:
    """Refuse to open a browser anywhere but the base host's own authorize page."""
    base = urlsplit(base_url)
    target = urlsplit(url)
    local = base.scheme == "http" and base.hostname in _LOCAL_HOSTS
    if not (target.scheme == "https" or (local and target.scheme == "http")):
        raise PawOsError("Refusing to open a sign-in page that is not https.")
    if "\\" in url or "@" in target.netloc:
        raise PawOsError("Refusing a sign-in page URL with credentials or backslashes.")
    if _host_port(url) != _host_port(base_url):
        raise PawOsError(f"Refusing to open a sign-in page on {target.netloc}.")
    if not auth_server_url or _host_port(auth_server_url) != _host_port(base_url):
        raise PawOsError("Refusing a sign-in server that is not the base URL's own host.")


def _restore_discovery(provider: Any, storage: MCPTokenStorage) -> None:
    """Reload what login discovered, so a later run can refresh the access token."""
    from mcp.shared.auth import OAuthMetadata, ProtectedResourceMetadata

    for key, model, attr in (
        ("oauth_metadata", OAuthMetadata, "oauth_metadata"),
        ("protected_resource_metadata", ProtectedResourceMetadata, "protected_resource_metadata"),
    ):
        value = storage.get_value(key)
        if value:
            try:
                setattr(provider.context, attr, model.model_validate(value))
            except Exception:
                pass


def _remember_discovery(provider: Any, storage: MCPTokenStorage) -> None:
    ctx = provider.context
    if ctx.oauth_metadata is not None:
        storage.set_value("oauth_metadata", ctx.oauth_metadata.model_dump(mode="json"))
    if ctx.protected_resource_metadata is not None:
        storage.set_value(
            "protected_resource_metadata",
            ctx.protected_resource_metadata.model_dump(mode="json"),
        )


async def _stored_provider(base_url: str):
    """A provider over the stored sign-in that never starts a browser flow."""
    from mcp.client.auth import OAuthClientProvider

    storage = MCPTokenStorage(storage_name(base_url))
    host = urlsplit(base_url).netloc
    if await storage.get_tokens() is None:
        raise NotLoggedIn(f"Not signed in to {host}. Run: paw os login")

    async def needs_login(*_: Any) -> Any:
        raise NotLoggedIn(f"Your sign-in to {host} has expired. Run: paw os login")

    provider = OAuthClientProvider(
        server_url=f"{base_url}/mcp",
        client_metadata=_client_metadata(f"http://{_LOOPBACK_HOST}{CALLBACK_PATH}"),
        storage=storage,
        redirect_handler=needs_login,
        callback_handler=needs_login,
    )
    await provider._initialize()
    provider.context.token_expiry_time = storage.token_expiry_time()
    _restore_discovery(provider, storage)
    return provider


# --- session ---------------------------------------------------------------------------


#: Test seam: an httpx transport to use instead of the network.
_transport: httpx.AsyncBaseTransport | None = None


def _http_client(auth: httpx.Auth) -> httpx.AsyncClient:
    """The HTTP client for the MCP transport. No redirects: a bearer token stays put."""
    return httpx.AsyncClient(
        auth=auth,
        transport=_transport,
        timeout=httpx.Timeout(30.0, read=300.0),
        event_hooks={"response": [_raise_on_insufficient_scope]},
    )


@asynccontextmanager
async def _session(base_url: str, auth: httpx.Auth) -> AsyncIterator[Any]:
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    async with _http_client(auth) as client:
        async with streamable_http_client(f"{base_url}/mcp", http_client=client) as streams:
            async with ClientSession(streams[0], streams[1]) as session:
                await session.initialize()
                yield session


def _leaves(exc: BaseException) -> list[BaseException]:
    if isinstance(exc, BaseExceptionGroup):
        return [leaf for inner in exc.exceptions for leaf in _leaves(inner)]
    return [exc]


def first_cause(exc: BaseException) -> BaseException:
    """The first real error inside a (nested) exception group."""
    leaves = [e for e in _leaves(exc) if not isinstance(e, asyncio.CancelledError)]
    return leaves[0] if leaves else exc


def explain(exc: BaseException, base_url: str) -> PawOsError | None:
    """The terminal-ready error inside whatever the transport raised, if any."""
    from mcp.client.auth.exceptions import OAuthFlowError
    from mcp.shared.exceptions import McpError

    leaves = _leaves(exc)
    for leaf in leaves:
        if isinstance(leaf, PawOsError):
            return leaf
    for leaf in leaves:
        if isinstance(leaf, httpx.HTTPStatusError):
            status = leaf.response.status_code
            return PawOsError(f"Paw OS answered HTTP {status} at {leaf.request.url}.")
        if isinstance(leaf, httpx.TransportError):
            return PawOsError(f"Could not reach {base_url}: {type(leaf).__name__}.")
        if isinstance(leaf, McpError):
            return PawOsError(f"Paw OS refused the request: {leaf.error.message}")
        if isinstance(leaf, OAuthFlowError):
            # Fixed text: SDK messages can quote a token response body.
            return PawOsError(f"Sign-in failed ({type(leaf).__name__}). Run paw os login again.")
    return None


async def _guarded(base_url: str, coro):
    try:
        return await coro
    except BaseException as exc:  # noqa: BLE001 - re-raised unless we can explain it
        explained = explain(exc, base_url)
        if explained is None or explained is exc:
            raise
        raise explained from None


# --- commands ------------------------------------------------------------------------------


async def login(
    base_url: str,
    scopes: list[str],
    *,
    timeout: float | None = None,
    on_url=None,
) -> list[str]:
    """Run the browser sign-in and store the tokens. Returns the granted scopes."""
    from mcp.client.auth import OAuthClientProvider

    storage = MCPTokenStorage(storage_name(base_url))
    wanted: list[str] = []
    if scopes:  # stepping up keeps what the stored sign-in already holds
        previous = await storage.get_tokens()
        held = ((previous and previous.scope) or "").split()
        wanted = list(dict.fromkeys(held + list(scopes)))
    timeout = LOGIN_TIMEOUT_S if timeout is None else timeout
    loopback = LoopbackCallback(timeout=timeout)
    provider: Any = None

    async def open_browser(auth_url: str) -> None:
        check_authorize_url(auth_url, base_url, provider.context.auth_server_url)
        url = _with_scope(auth_url, wanted)
        loopback.expected_state = (parse_qs(urlsplit(url).query).get("state") or [None])[0]
        (on_url or (lambda u: click.echo(f"Opening your browser to sign in:\n  {u}", err=True)))(
            url
        )
        webbrowser.open(url)

    provider = OAuthClientProvider(
        server_url=f"{base_url}/mcp",
        client_metadata=_client_metadata(loopback.redirect_uri),
        storage=_FreshLogin(storage),
        redirect_handler=open_browser,
        callback_handler=loopback.wait,
        timeout=timeout,
    )

    async def run() -> None:
        async with _session(base_url, provider):
            pass

    try:
        await _guarded(base_url, run())
    finally:
        loopback.close()
        if provider.context.current_tokens is not None:
            _remember_discovery(provider, storage)
    stored = await storage.get_tokens()
    if stored is None or provider.context.current_tokens is None:
        raise PawOsError(
            "Sign-in did not finish: the server never asked for it and no token was stored."
        )
    return (stored.scope or "").split()


def logout(base_url: str) -> bool:
    return MCPTokenStorage(storage_name(base_url)).clear()


async def list_tools(base_url: str) -> list[Any]:
    async def run() -> list[Any]:
        async with _session(base_url, await _stored_provider(base_url)) as session:
            return list((await session.list_tools()).tools)

    tools = await _guarded(base_url, run())
    return sorted(tools, key=lambda t: t.name)


async def call_tool(base_url: str, name: str, json_args: dict[str, Any], flags: list[str]) -> Any:
    """Call one tool. Raises InsufficientScope when the result asks for a step-up."""

    async def run() -> Any:
        async with _session(base_url, await _stored_provider(base_url)) as session:
            tools = {t.name: t for t in (await session.list_tools()).tools}
            tool = tools.get(name)
            if tool is None:
                raise PawOsError(f"No tool named {name!r}. Run: paw os tools")
            arguments = build_arguments(name, tool.inputSchema or {}, json_args, flags)
            return await session.call_tool(name, arguments)

    result = await _guarded(base_url, run())
    if result.isError:
        scope = scope_from_result(result)
        if scope is not None:
            raise InsufficientScope(scope)
    return result


# --- arguments from the input schema ---------------------------------------------------------

_TRUE = {"true", "1", "yes", "on"}
_FALSE = {"false", "0", "no", "off"}


def _kind(prop: dict[str, Any]) -> str | None:
    """'string' | 'integer' | 'number' | 'boolean' | 'array' (of strings) | None."""
    types = prop.get("type")
    if types is None and isinstance(prop.get("anyOf"), list):
        types = [p.get("type") for p in prop["anyOf"] if isinstance(p, dict)]
    if isinstance(types, str):
        types = [types]
    for t in types or []:
        if t in ("string", "integer", "number", "boolean"):
            return t
        if t == "array":
            items = prop.get("items")
            if items is None and isinstance(prop.get("anyOf"), list):
                items = next((p.get("items") for p in prop["anyOf"] if p.get("items")), None)
            return "array" if (items or {}).get("type") == "string" else None
    return None


def _convert(raw: str, kind: str, flag: str) -> Any:
    if kind == "integer":
        try:
            return int(raw)
        except ValueError:
            raise PawOsError(f"--{flag} needs a whole number, got {raw!r}.") from None
    if kind == "number":
        try:
            return float(raw)
        except ValueError:
            raise PawOsError(f"--{flag} needs a number, got {raw!r}.") from None
    if kind == "boolean":
        if raw.lower() in _TRUE:
            return True
        if raw.lower() in _FALSE:
            return False
        raise PawOsError(f"--{flag} needs true or false, got {raw!r}.")
    return raw


def describe_inputs(schema: dict[str, Any]) -> str:
    props = schema.get("properties") or {}
    required = set(schema.get("required") or [])
    if not props:
        return "(none)"
    return ", ".join(
        f"--{n.replace('_', '-')} ({_kind(p) or 'json only'}"
        f"{', required' if n in required else ''})"
        for n, p in sorted(props.items())
    )


def build_arguments(
    tool: str, schema: dict[str, Any], json_args: dict[str, Any], flags: list[str]
) -> dict[str, Any]:
    """`--json` first, then `--<prop> value` flags on top (array props repeat)."""
    props: dict[str, Any] = schema.get("properties") or {}
    by_flag = {n: n for n in props} | {n.replace("_", "-"): n for n in props}
    args = dict(json_args)
    fresh_arrays: set[str] = set()
    i = 0
    while i < len(flags):
        token = flags[i]
        if not token.startswith("--") or token == "--":
            raise PawOsError(
                f"Unexpected argument {token!r}. Pass inputs as --name value or --json '{{...}}'."
            )
        key, has_inline, inline = token[2:].partition("=")
        name = by_flag.get(key)
        if name is None:
            raise PawOsError(
                f"Unknown flag --{key} for {tool}. Its inputs: {describe_inputs(schema)}"
            )
        kind = _kind(props[name])
        if kind is None:
            raise PawOsError(f"--{key} takes a nested value; pass it with --json.")
        if has_inline:
            value, i = _convert(inline, kind, key), i + 1
        elif kind == "boolean":
            following = flags[i + 1].lower() if i + 1 < len(flags) else ""
            if following in _TRUE | _FALSE:
                value, i = following in _TRUE, i + 2
            else:
                value, i = True, i + 1
        elif i + 1 < len(flags):
            value, i = _convert(flags[i + 1], kind, key), i + 2
        else:
            raise PawOsError(f"--{key} needs a value.")
        if kind == "array":
            if name not in fresh_arrays:
                args[name] = []
                fresh_arrays.add(name)
            args[name].append(value)
        else:
            args[name] = value
    return args


def parse_json_object(raw: str | None) -> dict[str, Any]:
    if raw is None:
        return {}
    try:
        value = json.loads(raw)
    except json.JSONDecodeError as e:
        raise PawOsError(f"--json is not valid JSON: {e.msg}.") from None
    if not isinstance(value, dict):
        raise PawOsError("--json must be a JSON object, like '{\"limit\": 5}'.")
    return value
