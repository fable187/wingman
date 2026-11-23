# MemForge for Wingman

Wingman's long-term memory lives in [MemForge](https://github.com/salishforge/memforge), a
self-hosted memory server by SalishForge (MIT licensed). Upstream MemForge doesn't install as shipped,
so this folder sets up a working copy in Docker with one command.

## Setup

You need [Git](https://git-scm.com/download/win) and [Docker Desktop](https://www.docker.com/products/docker-desktop/) (started).
From the Wingman folder:

```powershell
powershell -ExecutionPolicy Bypass -File memforge\setup-memforge.ps1
```

The script:

1. Clones MemForge into `memforge\server\` at a pinned version (v3.7.0, commit `16e2f15`), with Linux line endings.
2. Applies the fixes in `patches\memforge-fixes.patch` and copies in `docker-compose.override.yml`.
3. Generates random secrets into `memforge\server\.env`. Keep that file private; it's never committed.
4. Builds and starts MemForge, Postgres and Redis. The first build takes a few minutes.
5. Waits for MemForge to come up and checks that Wingman's token works.
6. Adds `WINGMAN_MEMFORGE_ENV` to Wingman's `local.bat`, so Wingman uses it from the next start.

It's safe to run again: it skips what's already done. MemForge then starts with Docker Desktop.

Options: `-Port 3334` to use another port, `-Dir C:\somewhere` to keep MemForge elsewhere,
`-Project name` for a different Docker project name, `-NoLocalBat` to leave `local.bat` alone.

Useful commands:

```powershell
docker compose -p wingman-memforge stop        # stop it
docker compose -p wingman-memforge start       # start it again
docker compose -p wingman-memforge logs memforge
```

Your notes live in the `wingman-memforge_pgdata` Docker volume. `docker compose ... down` keeps them;
`down -v` **deletes them**.

## What the fixes are

| Problem in upstream v3.7.0 | Fix |
|---|---|
| `.dockerignore` excludes `tsconfig.json`, which the Dockerfile copies, so the build fails with `"/tsconfig.json": not found`. | `patches/memforge-fixes.patch`: stop ignoring it. |
| `docker-compose.yml` uses `postgres:16-alpine`, which has no pgvector. `CREATE EXTENSION vector` fails, the schema initialises half-way, and the health check still passes. | `docker-compose.override.yml`: use `pgvector/pgvector:pg16`. |
| `schema.sql` creates an index on `warm_tier` before creating that table: `relation "warm_tier" does not exist`. | Patch: move the index below the table. |
| The MCP server uses LSP-style `Content-Length` framing instead of MCP's newline-delimited JSON, so MCP clients never connect. Wingman uses HTTP and doesn't need this, but it matters if you also use MemForge from Claude Code. | Patch: accept both framings. |
| The compose file publishes Postgres and Redis on the host, and doesn't pass the auth settings through. | Override: internal network only, MemForge on `127.0.0.1` only (it serves plain HTTP), secrets passed through. |

It runs without an embedding or LLM provider, so search is keyword-based (Postgres full-text and
trigram). Wingman writes its notes with concrete names and terms so they're easy to find that way.

## Using MemForge from Claude Code too (optional)

The same server can serve Claude Code over MCP. Build the MCP client on the host:

```powershell
cd memforge\server; npm ci; npm run build
claude mcp add memforge --scope user -e "MEMFORGE_URL=http://127.0.0.1:3333" -e "MEMFORGE_TOKEN=<MEMFORGE_TOKEN from memforge\server\.env>" -- node "$PWD\dist\mcp.js"
```
