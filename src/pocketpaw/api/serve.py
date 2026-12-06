"""API server for ``pocketpaw serve``.

Changed 2026-09-05: the app is handed to ``instrument_fastapi_app`` after the
routers are mounted, so a deployed request has a span with its route, status and
duration on it. Off unless POCKETPAW_LOGFIRE_ENABLED is set.

Starts the versioned ``/api/v1/`` routers **and** a ``/ws`` WebSocket endpoint
with auth middleware and CORS — no web dashboard frontend assets.  Ideal for
external clients (Tauri desktop app, scripts) that provide their own UI.

The server initialises the full backend infrastructure (message bus, agent loop,
scheduler, etc.) so that both REST chat and WebSocket chat work identically to
the dashboard mode.
"""

import logging
from contextlib import asynccontextmanager


@asynccontextmanager
async def lifespan(app):
    from pocketpaw.dashboard_lifecycle import shutdown_event, startup_event

    # startup
    await startup_event()

    # shutdown
    await shutdown_event()


logger = logging.getLogger(__name__)


def create_api_app():
    """Build a FastAPI application with v1 API routers and WebSocket."""
    from contextlib import asynccontextmanager

    from fastapi import FastAPI, Query, WebSocket

    from pocketpaw.api.cors import install_cors
    from pocketpaw.api.v1 import mount_v1_routers
    from pocketpaw.config import get_access_token

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        from pocketpaw.dashboard_lifecycle import shutdown_event as lifecycle_shutdown
        from pocketpaw.dashboard_lifecycle import startup_event as lifecycle_startup

        await lifecycle_startup()
        yield
        await lifecycle_shutdown()

    app = FastAPI(
        lifespan=lifespan,
        title="PocketPaw API",
        description="Self-hosted AI agent — REST + WebSocket server for external clients.",
        version="1.0.0",
        docs_url="/api/v1/docs",
        redoc_url="/api/v1/redoc",
        openapi_url="/api/v1/openapi.json",
    )

    # --- Auth middleware (innermost) ------------------------------------
    # CORS is registered AFTER router mounting below so it's outermost in
    # the final stack — any rejection (CSRF 403, exception, etc.) added by
    # `mount_cloud()` still ships Access-Control-Allow-Origin on its way
    # back out.
    from pocketpaw.dashboard_auth import AuthMiddleware

    app.add_middleware(AuthMiddleware)

    # --- Body-size ceiling ----------------------------------------------
    # Registered after AuthMiddleware so it sits OUTSIDE it. That ordering is
    # load-bearing twice over: the upload limits in uploads/service.py only run
    # after Starlette has spooled the entire multipart body to disk, and
    # AuthMiddleware itself reads the body on the login paths. A ceiling inside
    # either of those cannot stop the buffering it exists to prevent.
    #
    # mount_cloud() and install_cors() add their layers after this one, so the
    # final order is [EE PreviewHostDispatch →] CORS → CSRF → RequestLog → Timing →
    # EEAuthBridge → this → Auth (the preview dispatch routes whole draft hosts away
    # before any of these run; see install_cors). None of those four cloud layers
    # touches the body, so it is still
    # unread when this runs — and CORS being outermost means a 413 keeps its
    # headers, which matters because a header-less rejection reads to the
    # browser as a CORS failure rather than as the size limit it is.
    #
    # See H5 in the backend-perf audit. Pure ASGI, so it adds no fifth
    # BaseHTTPMiddleware layer (audit M8 counts the four that already exist).
    from pocketpaw.security.body_limit import BodySizeLimitMiddleware

    app.add_middleware(BodySizeLimitMiddleware)

    # --- Mount Mission Control + Deep Work routers ----------------------
    from pocketpaw.deep_work.api import router as deep_work_router
    from pocketpaw.mission_control.api import router as mission_control_router

    app.include_router(mission_control_router, prefix="/api/mission-control")
    app.include_router(deep_work_router, prefix="/api/deep-work")

    # --- Mount enterprise route providers FIRST (priority over core) -----
    from pocketpaw._registry import first as _first_provider

    _route_provider = _first_provider("pocketpaw.routes")
    if _route_provider is not None:
        try:
            _route_provider.mount(app)
            logger.info("Enterprise route provider mounted successfully")
        except Exception:
            logger.warning("Route provider mount failed", exc_info=True)
    else:
        logger.debug("No enterprise route provider registered")

    # --- Mount all /api/v1/ routers -------------------------------------
    mount_v1_routers(app)

    # --- CORS (outermost) -----------------------------------------------
    # Registered LAST so it wraps every other middleware — including the
    # CSRFMiddleware added inside `mount_cloud()`. Without this, a CSRF
    # 403 short-circuits before CORS can attach Access-Control-Allow-
    # Origin and the browser reports a misleading CORS error.
    # `install_cors` also registers the CORS-aware unhandled-error handler: a 500
    # is minted by ServerErrorMiddleware, which sits OUTSIDE this middleware, so
    # without that handler every crash comes back header-less and the browser
    # blames CORS instead of showing the real failure. See api/cors.py.
    install_cors(app)

    # --- Access log (outermost, opt-in) ----------------------------------
    # When POCKETPAW_ACCESS_LOG_PATH is set, append one nginx-combined line per
    # request for paw-shield's CrowdSec. Added LAST so it wraps every other layer
    # and records the final status. The logged IP is the ASGI peer, which uvicorn
    # has already resolved from X-Forwarded-For for peers in FORWARDED_ALLOW_IPS;
    # see api/access_log.py. Rotates by size (access_log_max_bytes /
    # access_log_backup_count). Unset path -> no middleware at all.
    from pocketpaw.config import Settings

    try:
        _settings = Settings.load()
    except Exception:
        logger.warning("could not read access_log_path; access log disabled", exc_info=True)
        _settings = None
    if _settings is not None and _settings.access_log_path:
        from pocketpaw.api.access_log import AccessLogMiddleware

        app.add_middleware(
            AccessLogMiddleware,
            log_path=_settings.access_log_path,
            max_bytes=_settings.access_log_max_bytes,
            backup_count=_settings.access_log_backup_count,
        )

    # --- WebSocket handler helper ----------------------------------------
    async def _handle_ws(
        websocket: WebSocket,
        token: str | None,
        resume_session: str | None,
    ):
        """Shared WebSocket handler for /ws and /api/v1/ws."""
        from pocketpaw.dashboard_auth import _is_genuine_localhost
        from pocketpaw.dashboard_ws import websocket_handler

        await websocket_handler(
            websocket,
            token,
            resume_session,
            _is_genuine_localhost_fn=_is_genuine_localhost,
            _get_access_token_fn=get_access_token,
        )

    # --- WebSocket endpoints (both /ws and /api/v1/ws) -------------------
    @app.websocket("/ws")
    async def websocket_endpoint(
        websocket: WebSocket,
        token: str | None = Query(None),
        resume_session: str | None = Query(None),
    ):
        """WebSocket endpoint — delegates to dashboard_ws.websocket_handler()."""
        await _handle_ws(websocket, token, resume_session)

    @app.websocket("/api/v1/ws")
    async def websocket_v1_endpoint(
        websocket: WebSocket,
        token: str | None = Query(None),
        resume_session: str | None = Query(None),
    ):
        """WebSocket v1 endpoint — same handler, v1-prefixed path."""
        await _handle_ws(websocket, token, resume_session)

    @app.websocket("/v1/ws")
    async def websocket_v1_short_endpoint(
        websocket: WebSocket,
        token: str | None = Query(None),
        resume_session: str | None = Query(None),
    ):
        """WebSocket v1 short path — for clients using /v1/ws."""
        await _handle_ws(websocket, token, resume_session)

    # --- Request tracing (last) ------------------------------------------
    # After every router is mounted, because the instrumentor reads the route
    # table to label a span by route TEMPLATE. Instrument before mounting and
    # /api/v1/pockets/{id} becomes one span name per pocket id. No-op unless
    # POCKETPAW_LOGFIRE_ENABLED is set.
    from pocketpaw.observability import instrument_fastapi_app

    instrument_fastapi_app(app)

    return app


def run_api_server(
    host: str = "127.0.0.1",
    port: int = 8888,
    dev: bool = False,
) -> None:
    """Start the API-only server (no dashboard)."""
    import uvicorn

    print("\n" + "=" * 50)
    print("\U0001f43e POCKETPAW API SERVER")
    print("=" * 50)

    if host == "0.0.0.0":
        import socket

        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.connect(("8.8.8.8", 80))
                local_ip = s.getsockname()[0]
        except Exception:
            local_ip = "<your-server-ip>"
        print(f"\n\U0001f310 API docs: http://{local_ip}:{port}/api/v1/docs")
        print(f"   (listening on all interfaces \u2014 {host}:{port})\n")
    else:
        print(f"\n\U0001f310 API docs: http://localhost:{port}/api/v1/docs\n")

    if dev:
        import pathlib

        src_dir = str(pathlib.Path(__file__).resolve().parent.parent)
        uvicorn.run(
            "pocketpaw.api.serve:create_api_app",
            factory=True,
            host=host,
            port=port,
            reload=True,
            reload_dirs=[src_dir],
            reload_includes=["*.py"],
            log_level="debug",
            # Bound graceful shutdown — uvicorn's default is None (wait
            # forever). This server exposes WebSocket endpoints (/ws,
            # /api/v1/ws, /v1/ws); without a bound, Ctrl+C hangs waiting for
            # an open client socket to close. 5s, then force-close.
            timeout_graceful_shutdown=5,
        )
    else:
        app = create_api_app()
        uvicorn.run(app, host=host, port=port, timeout_graceful_shutdown=5)
