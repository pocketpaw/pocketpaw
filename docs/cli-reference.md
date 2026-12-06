# CLI reference

The `paw` console script ships with the `pocketpaw` package. This page covers
`paw os`. Run `paw --help` or `paw <command> --help` for the rest.

## paw os

With no subcommand, `paw os` launches the local PocketPaw dashboard. Nothing
about that changed:

```bash
paw os                 # dashboard on http://127.0.0.1:8888, opens a browser
paw os --port 9000     # another port (-p works too)
paw os --dev           # auto-reload
```

The subcommands talk to the Paw OS public MCP server (`<base>/mcp`). The CLI has
no code for individual tools. It asks the server which tools you can use and
calls them by name. When the server adds a tool, the CLI can call it right away.

```bash
paw os login
paw os tools
paw os call growth_get_today --json '{}'
```

### Choosing the server

| Source | Example |
|---|---|
| `--base-url` on `paw os` | `paw os --base-url https://staging.example.com tools` |
| `PAW_OS_URL` env | `PAW_OS_URL=http://localhost:8888 paw os tools` |
| default | `https://api.pocketpaw.xyz` |

The base URL has to be `https`. Plain `http` is accepted only for `localhost`,
`127.0.0.1` and `::1` (local development). A trailing `/mcp` is ignored.

### paw os login

```bash
paw os login                        # ask for the server's default permissions
paw os login --scope growth:write   # ask for a permission by name (repeatable)
```

Opens your browser at the Paw OS sign-in page and waits up to 5 minutes for you
to approve. Under the hood it is standard MCP authorization: protected-resource
discovery (RFC 9728), dynamic client registration as "Paw OS CLI", PKCE with
S256, and a token bound to `<base>/mcp` (RFC 8707). The browser returns to a
one-shot listener on `127.0.0.1` at a random port. That listener accepts only the
response to the sign-in it started. The CLI also refuses to open a sign-in page
that is not https, that is on a different host or port than the base URL, or
whose URL carries credentials or a backslash. The discovered authorization
server must be the base URL's own host and port too. If the server never asks
for sign-in, or no token ends up stored, `login` says so and exits 1.

Running `login` again always signs in again. Without `--scope` it leaves the
choice to the server. With `--scope` it asks for the permissions you already
hold plus the ones you add, so stepping up never drops what you had.

Permissions the server knows today: `sites:read`, `sites:write`,
`sites:publish`, `growth:read`, `growth:write`, `growth:propose`. A login with
no `--scope` gets the read permissions. Any one permission opens the server,
and each tool still checks its own, so a token holding only `growth:write`
can write but is refused on a read. Ask for the read permission too if you
want both.

### paw os logout

```bash
paw os logout
```

Deletes the stored sign-in (tokens and client registration) for the current
base URL. Other servers' sign-ins are kept.

### paw os tools

```bash
paw os tools          # name, read/write, title; sorted by name
paw os tools --json   # the raw MCP tool list, input schemas included
```

`read` means the server marks the tool read-only (`annotations.readOnlyHint`).
Anything else shows as `write`.

### paw os call

```bash
paw os call NAME [--json '{...}'] [--<input> value ...] [--json-output]
```

Arguments come from `--json` (a JSON object) and from flags built from the
tool's input schema at call time. Flags win over the same key in `--json`.

| Input type in the schema | Flag form |
|---|---|
| string | `--site-id abc` or `--site-id=abc` |
| integer / number | `--limit 5`, `--ratio 0.5` |
| boolean | `--draft` (true), `--draft false` |
| array of strings | `--tag a --tag b` |
| anything nested (objects, other arrays) | only through `--json` |

Underscores in input names can be written as dashes (`site_id` → `--site-id`).
An unknown flag is an error that lists the tool's inputs.

Output is the tool's text, then its structured result as pretty JSON.
`--json-output` prints only the JSON (the structured result, or the whole MCP
result when the tool returns none). The command exits 1 when the tool reports an
error.

### Missing permissions (step-up)

When a call needs a permission you have not granted, the server answers with an
`insufficient_scope` challenge, either as an HTTP 403 `WWW-Authenticate` header
or as `_meta["mcp/www_authenticate"]` on the tool's error result. The CLI never
starts a sign-in on its own here. It prints what to run and exits 1:

```
Error: This needs the growth:write permission. Run: paw os login --scope growth:write
```

When you are not signed in, or the sign-in can no longer be refreshed, commands
print `Run: paw os login` and exit 1.

### Where the sign-in lives

`~/.pocketpaw/mcp_oauth/paw-os-<host>-<port>.json`, for example
`paw-os-api.pocketpaw.xyz-443.json` or `paw-os-localhost-8888.json`. That gives
one file per server, so dev and prod sign-ins never mix. The folder is 0700 and
the file 0600 (owner only). Every save writes a new file and swaps it in, so a
crash never leaves a half-written file. It holds the access and refresh tokens, the client
registration, and the discovered OAuth metadata. Access tokens are refreshed
automatically when they expire. The CLI never prints a token or writes one to a
log.

If sign-in keeps failing after a server reset, run `paw os logout` and sign in
again so the CLI registers a fresh client.

### Unexpected errors

An error the CLI does not recognise prints one line, for example
`Error: ConnectTimeout; run with PAW_OS_DEBUG=1 for details`, and exits 1. Set
`PAW_OS_DEBUG=1` to see the full traceback.

The base URL may not contain whitespace, control characters or a backslash.
