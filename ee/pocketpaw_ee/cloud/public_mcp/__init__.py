# Public Paw Sites MCP server: the remote MCP endpoint outside AI apps call at
# ``<public api base>/mcp`` with an OAuth access token from our server.
#
# ``server.PublicMcpDispatch`` is installed as an outermost middleware by
# ``mount_cloud`` and serves two paths itself: ``/mcp`` (streamable HTTP) and the
# RFC 9728 protected-resource metadata. Every other request passes through.
