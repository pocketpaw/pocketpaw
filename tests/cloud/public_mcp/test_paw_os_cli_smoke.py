# In-process smoke of the `paw os` CLI (pocketpaw/paw/os_client.py) against the real
# public MCP door (PublicMcpDispatch over ASGI) with a token minted straight into the
# OAuth server by the `oauth` fixture of test_public_mcp. Covers what the OSS tests'
# fake server cannot: the real tool list, a real tool call, and the real 403
# insufficient-scope challenge turning into the step-up message.

from __future__ import annotations

import asyncio
import json

import pytest
from click.testing import CliRunner
from httpx import ASGITransport
from mcp.shared.auth import OAuthToken as SdkToken
from pocketpaw_ee.cloud.public_mcp.server import PublicMcpDispatch

from pocketpaw.mcp.oauth_store import MCPTokenStorage
from pocketpaw.paw import os_client
from pocketpaw.paw.cli import main
from tests.cloud.public_mcp.test_public_mcp import BASE, _inner, oauth  # noqa: F401


@pytest.fixture
def signed_in(oauth, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr("pocketpaw.mcp.oauth_store.get_config_dir", lambda: tmp_path)
    monkeypatch.setattr(os_client, "_transport", ASGITransport(app=PublicMcpDispatch(_inner)))
    token = oauth(scopes=("sites:read",))
    storage = MCPTokenStorage(os_client.storage_name(BASE))
    asyncio.run(
        storage.set_tokens(SdkToken(access_token=token, token_type="Bearer", expires_in=3600))
    )
    return token


def run(*args: str):
    return CliRunner().invoke(main, ["os", "--base-url", BASE, *args])


def test_tools_and_call_against_the_real_door(signed_in):
    tools = run("tools")
    assert tools.exit_code == 0, tools.output
    names = [line.split()[0] for line in tools.stdout.splitlines()]
    assert names == sorted(names) and "list_sites" in names and "growth_get_today" in names
    assert signed_in not in tools.output

    call = run("call", "list_sites", "--json-output")
    assert call.exit_code == 0, call.output
    assert [s["id"] for s in json.loads(call.stdout)["sites"]] == ["s2", "s1"]


def test_missing_scope_becomes_the_step_up_message(signed_in):
    result = run("call", "growth_get_today")
    assert result.exit_code == 1
    assert "Run: paw os login --scope growth:read" in result.output
