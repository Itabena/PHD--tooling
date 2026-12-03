#Requires -Version 5.1
<#
.SYNOPSIS
  Generate Claude Desktop + Claude Code MCP config (Obsidian vault + Zotero) for this machine.
.DESCRIPTION
  Thin wrapper: finds node and runs lib/mcp-config.mjs, which holds all the logic
  (shared with setup-mcp.sh on macOS). Default is a dry run that prints a diff.
  Idempotent: re-running with nothing changed writes nothing. Every write is preceded
  by a timestamped backup next to the config file (<file>.bak-YYYYMMDD-HHMMSS).
.EXAMPLE
  .\setup-mcp.ps1 -Init -Vault "$HOME\<path>\Notes_phd" -ZoteroPdfDir "$HOME\<OneDrive folder>\ZoteroPDFs"
  .\setup-mcp.ps1            # plan: show the diff
  .\setup-mcp.ps1 -Apply     # install pinned servers, back up, write
  .\setup-mcp.ps1 -Doctor    # plan (or -Apply -Doctor), then run mcp-doctor
#>
[CmdletBinding()]
param(
  [switch]$Apply,
  [switch]$Init,
  [string]$Vault,
  [string]$ZoteroPdfDir,
  [switch]$Doctor
)
$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path

$node = $env:NODE
if (-not $node) { $cmd = Get-Command node -ErrorAction SilentlyContinue; if ($cmd) { $node = $cmd.Source } }
if (-not $node) {
  foreach ($c in "$env:ProgramFiles\nodejs\node.exe", "$env:LOCALAPPDATA\Programs\nodejs\node.exe") { if (Test-Path $c) { $node = $c; break } }
}
if (-not $node) { Write-Host 'ERROR Node.js not found. Install Node 24 LTS (winget install OpenJS.NodeJS.LTS), then re-run.'; exit 1 }

$a = @()
if ($Init) {
  $a += '--init'
  if ($Vault) { $a += '--vault'; $a += $Vault }
  if ($ZoteroPdfDir) { $a += '--zotero-pdf-dir'; $a += $ZoteroPdfDir }
}
if ($Apply) { $a += '--apply' }

& $node (Join-Path $here 'lib\mcp-config.mjs') @a
$code = $LASTEXITCODE
if ($Doctor -and ($code -eq 0 -or $code -eq 2)) {
  & $node (Join-Path $here 'mcp-doctor.mjs')
  if ($LASTEXITCODE -ne 0) { $code = $LASTEXITCODE }
}
exit $code
