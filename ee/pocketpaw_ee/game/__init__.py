# Game worlds — the cloud-side glue that composes a described "living world"
# into a Pocket type="game" AND runs it. This package is a sibling of
# `cloud/` (not nested under it), mirroring the `sites/` package layout:
#   * service.py — the deterministic create path (v0 vibe→dials preset table,
#     shared plan gate).
#   * runtime.py — the in-process GameWorld runtime over soul-protocol's Game
#     Profile (worlds are in-memory and bounded). dto.py + router.py — the
#     /api/v1/game REST surface (start / beat / events / snapshot /
#     reputation / seed_example, and the composed world GET/POST), registered
#     in cloud/__init__.py beside the sites router.
#   * engine.py — the paw-engine CLI bridge (PAW_ENGINE_DIR); world_service.py
#     — the composed world (read, merge through the engine's check, play,
#     describe), shared by the routes and the /game agent's MCP tools.
