#!/usr/bin/env bash
# Generate Claude Desktop + Claude Code MCP config (Obsidian vault + Zotero) for this
# machine. macOS (incl. Ventura 13.x, stock bash 3.2 or zsh calling `bash setup-mcp.sh`).
#
# Thin wrapper: finds node and runs lib/mcp-config.mjs, which holds all the logic
# (shared with setup-mcp.ps1 on Windows). Default is a dry run that prints a diff.
# Idempotent; every write is preceded by a timestamped backup (<file>.bak-YYYYMMDD-HHMMSS).
#
#   ./setup-mcp.sh --init --vault "$HOME/<path>/Notes_phd" \
#                  --zotero-pdf-dir "$HOME/Library/CloudStorage/OneDrive-<org>/ZoteroPDFs"
#   ./setup-mcp.sh            # plan: show the diff
#   ./setup-mcp.sh --apply    # install pinned servers, back up, write
#   ./setup-mcp.sh --doctor   # plan (or --apply --doctor), then run mcp-doctor
set -eu
here="$(cd "$(dirname "$0")" && pwd)"

node_bin="${NODE:-}"
[ -n "$node_bin" ] || node_bin="$(command -v node 2>/dev/null || true)"
if [ -z "$node_bin" ]; then
  for c in /usr/local/bin/node /opt/homebrew/bin/node "$HOME/.volta/bin/node"; do
    if [ -x "$c" ]; then node_bin="$c"; break; fi
  done
fi
if [ -z "$node_bin" ] && [ -s "$HOME/.nvm/nvm.sh" ]; then
  set +u; . "$HOME/.nvm/nvm.sh"; set -u
  node_bin="$(command -v node 2>/dev/null || true)"
fi
if [ -z "$node_bin" ]; then
  echo "ERROR Node.js not found. Install Node 24 LTS (macOS installer from nodejs.org works on Ventura 13.5+), then re-run." >&2
  exit 1
fi

doctor=0
args=()
while [ $# -gt 0 ]; do
  case "$1" in
    --doctor) doctor=1 ;;
    *) args+=("$1") ;;
  esac
  shift
done

set +e
"$node_bin" "$here/lib/mcp-config.mjs" ${args[@]+"${args[@]}"}
code=$?
if [ "$doctor" -eq 1 ] && { [ "$code" -eq 0 ] || [ "$code" -eq 2 ]; }; then
  "$node_bin" "$here/mcp-doctor.mjs"
  dc=$?
  [ "$dc" -eq 0 ] || code=$dc
fi
exit "$code"
