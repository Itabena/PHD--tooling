# MCP setup: Obsidian vault + Zotero for Claude Desktop and Claude Code

One command per machine generates the MCP entries for both Claude clients from a
small **per-machine, unsynced** settings file, and one command checks that they work.

| Server name               | Package (pinned in `packages.txt`)            | Talks to |
|---------------------------|-----------------------------------------------|----------|
| `obsidian-phd`            | `@bitbonsai/mcpvault`                         | the `Notes_phd` vault on disk (Obsidian need not be running) |
| `zotero-local-mcp-bridge` | Zotero plugin endpoint (Claude Code: http) / `zotero-local-mcp-bridge-stdio-adapter` (Claude Desktop: stdio) | the running Zotero app on `127.0.0.1:23119` |

Other servers already in your configs (e.g. `zotero` web API, `headroom`) are left untouched.

Set `ZOTERO_AUDIT_SCRIPT` in `machine.env` to route `zotero-local-mcp-bridge` through
`zotero-audit.js` (logs every library change). Claude Code then uses stdio instead of http.
Once the audited entry passes `mcp-doctor`, remove any older hand-made Zotero bridge entry
(e.g. `zotero-write`) and the old filesystem-based vault entry by hand, so each client
sees one vault server and one bridge.

## Why not `@modelcontextprotocol/server-filesystem`?

That server implements MCP *roots*: when a client advertises roots, they **replace**
the directories given on the command line (its README: "Roots notified by Client to
Server, completely replace any server-side Allowed directories"). Claude sends its
session folders as roots, so the vault silently vanishes whenever a session isn't
opened in the vault folder. `mcpvault` takes the vault as a fixed argument and does not
implement roots. `mcp-doctor` advertises decoy roots on purpose to catch any regression.

## First time on a machine

Needs Node >= 22.12 (Node 24 LTS; official macOS builds target 13.5+, so Ventura is fine).

Windows (PowerShell):

```powershell
cd <phd-tooling>\mcp
.\setup-mcp.ps1 -Init -Vault "$HOME\<path>\Notes_phd" -ZoteroPdfDir "$HOME\<OneDrive folder>\ZoteroPDFs"
.\setup-mcp.ps1            # review the diff
.\setup-mcp.ps1 -Apply -Doctor
```

macOS (Terminal, zsh or bash):

```bash
cd <phd-tooling>/mcp
bash setup-mcp.sh --init --vault "$HOME/<path>/Notes_phd" --zotero-pdf-dir "$HOME/Library/CloudStorage/<OneDrive folder>/ZoteroPDFs"
bash setup-mcp.sh             # review the diff
bash setup-mcp.sh --apply --doctor
```

Then fully quit and reopen Claude Desktop, and start a new Claude Code session.

## Files

- `machine.env.example` – template; the real file is `~/.config/phd-tooling/machine.env` (override with `$PHD_MCP_ENV`). Any key can also be an environment variable.
- `packages.txt` – pinned server versions, installed into a per-user runtime dir (no global npm, no `npx @latest` at launch).
- `lib/mcp-config.mjs` – all logic; dry run by default, `--apply` to write. Only the two managed entries change; a backup `<config>.bak-<timestamp>` precedes every write; re-running with nothing to change writes nothing.
- `setup-mcp.ps1` / `setup-mcp.sh` – thin wrappers that find `node`.
- `mcp-doctor.mjs` – `node mcp-doctor.mjs [--config file] [--only a,b]`: starts each configured server as the client would, reads `DOCTOR_NOTE` from the vault and one Zotero item + its linked PDF, prints PASS/FAIL with the reason. Read-only.

Configs are written with absolute paths to the current `node` binary. If you upgrade or
switch Node (e.g. with nvm), re-run `setup-mcp --apply`; `mcp-doctor` will tell you if
you forgot.
