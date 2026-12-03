# tests/ee/sites/test_site_notifications.py — the site lifecycle bell rows: an async
# publish that fails or goes live, a custom domain that settles, and a site plan that
# cannot renew or lapses. Every row goes through the real notifications service with
# ``source = {type: "site", id: <site_id>}`` to the site owner plus workspace admins,
# once per event, and a broken notify path never breaks the job that triggered it.

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from pocketpaw_ee.cloud.models.site import Site, SiteDomain
from pocketpaw_ee.cloud.notifications import service as notifications_service
from pocketpaw_ee.cloud.workspace import service as workspace_service
from pocketpaw_ee.sites import build_job as bj
from pocketpaw_ee.sites import service as sites_service
from pocketpaw_ee.sites.domain import HostnameStatus
from pocketpaw_ee.sites.renewal_sweeper import sweep_site_renewals

from tests.ee.sites.faults import FaultyDaytonaClient, clean_artifact

pytestmark = pytest.mark.asyncio

OWNER = "u-owner"
ADMIN = "u-admin"


@pytest.fixture
def admins(monkeypatch: pytest.MonkeyPatch):
    async def _list_admin_ids(workspace_id: str) -> list[str]:
        # The owner is usually an admin too; they must still get ONE row.
        return [ADMIN, OWNER]

    monkeypatch.setattr(workspace_service, "list_admin_ids", _list_admin_ids)


async def _rows(user: str, kind: str) -> list[Any]:
    return [n for n in await notifications_service.list_for_user(user) if n.kind == kind]


async def _assert_one_each(site: Site, kind: str) -> list[Any]:
    out = []
    for user in (OWNER, ADMIN):
        rows = await _rows(user, kind)
        assert len(rows) == 1, (user, kind, rows)
        row = rows[0]
        assert row.source is not None
        assert (row.source.type, row.source.id) == ("site", str(site.id))
        assert "My Site" in row.body
        out.append(row)
    return out


async def _site(**over: Any) -> Site:
    fields: dict[str, Any] = {
        "workspace": "ws1",
        "pocket_id": "pk1",
        "owner": OWNER,
        "name": "My Site",
        "build_status": "queued",
        "build_job_id": "job-1",
    }
    fields.update(over)
    doc = Site(**fields)
    await doc.insert()
    return doc


# --------------------------------------------------------------------------- build


class _Runner:
    async def generate(self, input_json: dict[str, Any], out_dir: str) -> dict[str, Any]:
        from pathlib import Path

        project = Path(out_dir, "project")
        (project / "src").mkdir(parents=True, exist_ok=True)
        (project / "package.json").write_bytes(b"{}")
        (project / "src" / "App.tsx").write_bytes(b"x")
        return {"projectDir": str(project)}


def _inputs(site_id: str) -> dict[str, Any]:
    return {
        "workspace_id": "ws1",
        "user_id": OWNER,
        "pocket_id": "pk1",
        "site_id": site_id,
        "signed_key": "k",
        "site_name": "My Site",
        "engine": "react",
        "pattern": None,
        "builder_origin": None,
    }


async def _build(site: Site, deployer: Any) -> None:
    await bj.run_site_build(
        {},
        "ws1",
        str(site.id),
        {"engine": "react", "siteConfig": {}},
        "react",
        600,
        deploy_inputs=_inputs(str(site.id)),
        _runner=_Runner(),
        _client=FaultyDaytonaClient(artifact=clean_artifact()),
        _deployer=deployer,
    )


async def _ok_deploy(*, project_dir: str, deploy_inputs: dict[str, Any]) -> Any:
    return None


async def _bad_deploy(*, project_dir: str, deploy_inputs: dict[str, Any]) -> Any:
    raise RuntimeError("secret-token-xyz stack detail")


async def test_a_failed_async_publish_notifies_owner_and_admins(beanie_test_db, admins):
    site = await _site()
    with pytest.raises(RuntimeError):
        await _build(site, _bad_deploy)

    rows = await _assert_one_each(site, "site_publish_failed")
    assert "secret-token-xyz" not in rows[0].body
    assert "deploy_" not in rows[0].body, "the raw rung leaked into the body"


async def test_a_clean_async_publish_notifies_published(beanie_test_db, admins):
    site = await _site()
    await _build(site, _ok_deploy)

    await _assert_one_each(site, "site_published")
    assert await _rows(OWNER, "site_publish_failed") == []


async def test_a_rerun_of_the_same_build_job_notifies_once(beanie_test_db, admins):
    site = await _site()
    for _ in range(2):
        with pytest.raises(RuntimeError):
            await _build(site, _bad_deploy)

    await _assert_one_each(site, "site_publish_failed")


# --------------------------------------------------------------------------- domain


class _CF:
    def __init__(self, status: HostnameStatus) -> None:
        self.status = status

    async def get_hostname_status(self, hostname_id: str) -> HostnameStatus:
        return self.status


@pytest.fixture
def quiet_domain_side_effects(monkeypatch: pytest.MonkeyPatch):
    async def _noop(*_a: Any, **_k: Any) -> None:
        return None

    monkeypatch.setattr(sites_service, "_refresh_do_origins", _noop)
    monkeypatch.setattr(sites_service, "_turnstile_resync", _noop)


async def _domain_site() -> Site:
    return await _site(
        build_status="built",
        domains=[SiteDomain(hostname="www.example.com", cf_hostname_id="ch_1", status="verifying")],
    )


async def _poll(site: Site, status: HostnameStatus) -> None:
    await sites_service.domain_status(
        workspace_id="ws1",
        site_id=str(site.id),
        hostname="www.example.com",
        _cloudflare=_CF(status),
    )


async def test_a_domain_going_live_notifies_once_across_polls(
    beanie_test_db, admins, quiet_domain_side_effects
):
    site = await _domain_site()
    await _poll(site, HostnameStatus.VERIFYING)
    assert await _rows(OWNER, "site_domain_verified") == []

    for _ in range(3):
        await _poll(site, HostnameStatus.LIVE)

    rows = await _assert_one_each(site, "site_domain_verified")
    assert "www.example.com" in rows[0].body


async def test_a_domain_in_error_notifies_failed(beanie_test_db, admins, quiet_domain_side_effects):
    site = await _domain_site()
    await _poll(site, HostnameStatus.ERROR)
    await _poll(site, HostnameStatus.ERROR)

    await _assert_one_each(site, "site_domain_failed")


# --------------------------------------------------------------------------- renewal


async def _due_site(**over: Any) -> Site:
    fields = {
        "build_status": "built",
        "deployed": True,
        "url": "http://local/site/",
        "plan_tier": "site",
        "subscription_status": "active",
        "billing_rail": "credits",
        "renewal_date": datetime.now(UTC) - timedelta(days=1),
        "workspace": "ws-renew",
    }
    fields.update(over)
    return await _site(**fields)


async def test_a_short_wallet_notifies_renewal_failed_only(beanie_test_db, admins):
    site = await _due_site()  # the wallet is empty

    counts = await sweep_site_renewals()

    assert counts["lapsed"] == 1
    await _assert_one_each(site, "site_plan_renewal_failed")
    assert await _rows(OWNER, "site_plan_lapsed") == [], "one event, one row"


async def test_a_client_paid_year_ending_notifies_lapsed(beanie_test_db, admins):
    site = await _due_site(billing_rail="client")

    await sweep_site_renewals()
    await sweep_site_renewals()

    await _assert_one_each(site, "site_plan_lapsed")
    fresh = await Site.get(site.id)
    assert fresh is not None and fresh.subscription_status == "none"


async def test_a_broken_notify_path_never_breaks_the_lapse(
    beanie_test_db, monkeypatch: pytest.MonkeyPatch
):
    async def _boom(workspace_id: str) -> list[str]:
        raise RuntimeError("membership read failed")

    monkeypatch.setattr(workspace_service, "list_admin_ids", _boom)
    site = await _due_site()

    counts = await sweep_site_renewals()

    assert counts["lapsed"] == 1
    fresh = await Site.get(site.id)
    assert fresh is not None
    assert fresh.subscription_status == "cancelled"
    assert fresh.renewal_date is None
