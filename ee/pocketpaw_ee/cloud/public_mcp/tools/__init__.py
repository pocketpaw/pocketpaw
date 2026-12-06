# The public MCP's hand-written sites tools, one module each. Every module exposes
# ``register(mcp, call)``; ``call`` is the server's audited runner that resolves the
# caller's context. ``sites_view`` holds the site fields and links the tools share.
# Catalog commands (``cloud.catalog``) are not here: ``server.py`` registers them.
