#!/usr/bin/env node
// mcp-config.mjs -- generate the Claude Desktop + Claude Code MCP entries for the
// PhD tooling (Obsidian vault + Zotero) from a per-machine settings file.
//
// Single source of truth for both setup-mcp.ps1 (Windows) and setup-mcp.sh (macOS);
// those wrappers only find a suitable `node` and forward their arguments here.
//
//   node mcp-config.mjs                 # plan: show what would change (no writes)
//   node mcp-config.mjs --apply         # install pinned packages, back up + write configs
//   node mcp-config.mjs --init --vault <dir> [--zotero-pdf-dir <dir>]
//                                       # create the per-machine settings file once
//
// Nothing machine-specific lives in the repo: paths come from
//   $PHD_MCP_ENV  (default ~/.config/phd-tooling/machine.env)
// and any of its keys may be overridden by an environment variable of the same name.
// Only the two managed servers below are touched; every other key and server in the
// target config files is preserved as-is.

import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { spawnSync } from 'node:child_process';
import { fileURLToPath, pathToFileURL } from 'node:url';

export const IS_WIN = process.platform === 'win32';
export const IS_MAC = process.platform === 'darwin';
export const HOME = os.homedir();
const HERE = path.dirname(fileURLToPath(import.meta.url));
export const MCP_DIR = path.resolve(HERE, '..');
export const MIN_NODE = [22, 12, 0];
export const MANAGED = ['obsidian-phd', 'zotero-local-mcp-bridge'];
const DEFAULT_BRIDGE_URL = 'http://127.0.0.1:23119/zotero-local-mcp-bridge/mcp';
const SETTING_KEYS = [
  'OBSIDIAN_VAULT', 'ZOTERO_PDF_DIR', 'ZOTERO_BRIDGE_URL', 'OBSIDIAN_READ_ONLY',
  'PHD_MCP_HOME', 'CLAUDE_DESKTOP_CONFIG', 'CLAUDE_CODE_CONFIG',
  'DOCTOR_NOTE', 'DOCTOR_ZOTERO_QUERY', 'ZOTERO_AUDIT_SCRIPT',
];

// ---------------------------------------------------------------- settings

export function envFilePath() {
  return process.env.PHD_MCP_ENV || path.join(HOME, '.config', 'phd-tooling', 'machine.env');
}

export function parseEnvFile(file) {
  const out = {};
  if (!fs.existsSync(file)) return out;
  const text = fs.readFileSync(file, 'utf8').replace(/^﻿/, '');
  for (const raw of text.split(/\r?\n/)) {
    const line = raw.trim();
    if (!line || line.startsWith('#')) continue;
    const m = line.match(/^(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$/);
    if (!m) continue;
    let v = m[2].trim();
    if (v.length >= 2 && ((v[0] === '"' && v.endsWith('"')) || (v[0] === "'" && v.endsWith("'")))) v = v.slice(1, -1);
    out[m[1]] = v;
  }
  return out;
}

export function expandPath(p) {
  if (!p) return '';
  let s = p.replace(/^~(?=$|[\\/])/, HOME);
  s = s.replace(/%([A-Za-z_][A-Za-z0-9_]*)%/g, (_, k) => process.env[k] ?? '');
  s = s.replace(/\$\{([A-Za-z_][A-Za-z0-9_]*)\}|\$([A-Za-z_][A-Za-z0-9_]*)/g, (_, a, b) => process.env[a || b] ?? '');
  return path.resolve(s);
}

export function defaultMcpHome() {
  if (IS_WIN) return path.join(process.env.LOCALAPPDATA || path.join(HOME, 'AppData', 'Local'), 'phd-tooling', 'mcp');
  return path.join(process.env.XDG_DATA_HOME || path.join(HOME, '.local', 'share'), 'phd-tooling', 'mcp');
}

export function loadSettings() {
  const file = envFilePath();
  const fromFile = parseEnvFile(file);
  const s = { envFile: file, envFileExists: fs.existsSync(file) };
  for (const k of SETTING_KEYS) s[k] = process.env[k] ?? fromFile[k] ?? '';
  s.OBSIDIAN_VAULT = expandPath(s.OBSIDIAN_VAULT);
  s.ZOTERO_PDF_DIR = expandPath(s.ZOTERO_PDF_DIR);
  s.ZOTERO_AUDIT_SCRIPT = expandPath(s.ZOTERO_AUDIT_SCRIPT);
  s.PHD_MCP_HOME = s.PHD_MCP_HOME ? expandPath(s.PHD_MCP_HOME) : defaultMcpHome();
  s.ZOTERO_BRIDGE_URL = s.ZOTERO_BRIDGE_URL || DEFAULT_BRIDGE_URL;
  s.OBSIDIAN_READ_ONLY = /^(1|true|yes)$/i.test(s.OBSIDIAN_READ_ONLY);
  s.DOCTOR_NOTE = s.DOCTOR_NOTE || 'Teaching/StatMech/HW1-1.1-Lattice-gas.md';
  s.DOCTOR_ZOTERO_QUERY = s.DOCTOR_ZOTERO_QUERY || 'statistical';
  return s;
}

export function readPackages() {
  const file = path.join(MCP_DIR, 'packages.txt');
  return fs.readFileSync(file, 'utf8').split(/\r?\n/).map(l => l.replace(/#.*/, '').trim()).filter(Boolean).map(spec => {
    const at = spec.lastIndexOf('@');
    return { spec, name: spec.slice(0, at), version: spec.slice(at + 1) };
  });
}

export function nodeVersionOk(v = process.versions.node) {
  const a = v.split('.').map(Number);
  for (let i = 0; i < 3; i++) { if (a[i] !== MIN_NODE[i]) return a[i] > MIN_NODE[i]; }
  return true;
}

// ---------------------------------------------------------------- config locations

function globDirs(parent, re) {
  try { return fs.readdirSync(parent, { withFileTypes: true }).filter(d => d.isDirectory() && re.test(d.name)).map(d => path.join(parent, d.name)); }
  catch { return []; }
}

// Claude Desktop has stored its config in different places across install types
// (classic installer, MSIX package, newer "Claude-Data" layout). Prefer the files the
// app actually uses (non-empty); fall back to the documented default location.
export function desktopConfigPaths(s) {
  if (s.CLAUDE_DESKTOP_CONFIG) return s.CLAUDE_DESKTOP_CONFIG.split(path.delimiter).filter(Boolean).map(expandPath);
  const name = 'claude_desktop_config.json';
  let cands = [];
  let fallback;
  if (IS_WIN) {
    const local = process.env.LOCALAPPDATA || path.join(HOME, 'AppData', 'Local');
    const roaming = process.env.APPDATA || path.join(HOME, 'AppData', 'Roaming');
    cands.push(...globDirs(path.join(local, 'Claude-Data'), /.*/).map(d => path.join(d, name)));
    cands.push(...globDirs(path.join(local, 'Packages'), /^Claude_/).map(d => path.join(d, 'LocalCache', 'Roaming', 'Claude', name)));
    fallback = path.join(roaming, 'Claude', name);
    cands.push(fallback);
  } else if (IS_MAC) {
    const support = path.join(HOME, 'Library', 'Application Support');
    cands.push(...globDirs(path.join(support, 'Claude-Data'), /.*/).map(d => path.join(d, name)));
    fallback = path.join(support, 'Claude', name);
    cands.push(fallback);
  } else {
    fallback = path.join(process.env.XDG_CONFIG_HOME || path.join(HOME, '.config'), 'Claude', name);
    cands.push(fallback);
  }
  const size = f => { try { return fs.statSync(f).size; } catch { return -1; } };
  const live = cands.filter(f => size(f) > 0);
  if (live.length) return live;
  const existing = cands.find(f => size(f) === 0);
  return [existing || fallback];
}

export function claudeCodeConfigPath(s) {
  if (s.CLAUDE_CODE_CONFIG) return expandPath(s.CLAUDE_CODE_CONFIG);
  if (process.env.CLAUDE_CONFIG_DIR) return path.join(expandPath(process.env.CLAUDE_CONFIG_DIR), '.claude.json');
  return path.join(HOME, '.claude.json');
}

// ---------------------------------------------------------------- server definitions

export function serverPaths(s) {
  const nm = path.join(s.PHD_MCP_HOME, 'node_modules');
  return {
    node: process.execPath,
    vaultServer: path.join(nm, '@bitbonsai', 'mcpvault', 'dist', 'server.js'),
    zoteroAdapter: path.join(nm, 'zotero-local-mcp-bridge-stdio-adapter', 'dist', 'index.js'),
  };
}

export function buildServers(s) {
  const p = serverPaths(s);
  // Absolute node + absolute script: no reliance on PATH, npx, or a network fetch at
  // launch (GUI apps on macOS get a minimal PATH; npx @latest can change under you).
  const vaultArgs = [p.vaultServer, s.OBSIDIAN_VAULT, ...(s.OBSIDIAN_READ_ONLY ? ['--read-only'] : [])];
  const adapterArgs = [p.zoteroAdapter, '--endpoint', s.ZOTERO_BRIDGE_URL];
  // Optional: route Zotero traffic through the zotero-audit.js logger (it logs every
  // library-changing tool call). That needs stdio, so Claude Code then uses stdio too.
  const host = os.hostname().replace(/\..*$/, '');
  // zotero-audit.js starts its child with shell:true on Windows, and cmd.exe splits
  // unquoted args at spaces ('C:\Program' is not recognized), so quote them there.
  const childArg = a => (process.platform === 'win32' && /[\s&()^|<>]/.test(a) ? `"${a}"` : a);
  const audited = client => ({
    command: p.node,
    args: [s.ZOTERO_AUDIT_SCRIPT, '--', ...[p.node, ...adapterArgs].map(childArg)],
    env: { ZOTERO_AUDIT_CLIENT: `${client} (${host})` },
  });
  const audit = Boolean(s.ZOTERO_AUDIT_SCRIPT);
  return {
    desktop: {
      'obsidian-phd': { command: p.node, args: vaultArgs },
      'zotero-local-mcp-bridge': audit ? audited('Claude Desktop') : { command: p.node, args: adapterArgs },
    },
    code: {
      'obsidian-phd': { type: 'stdio', command: p.node, args: vaultArgs, env: {} },
      'zotero-local-mcp-bridge': audit ? { type: 'stdio', ...audited('Claude Code') } : { type: 'http', url: s.ZOTERO_BRIDGE_URL },
    },
  };
}

// ---------------------------------------------------------------- json, diff, redaction

const SECRET_KEY = /key|token|secret|password|authorization|cookie/i;
export function redact(v, k = '') {
  if (Array.isArray(v)) return v.map(x => redact(x, k));
  if (v && typeof v === 'object') return Object.fromEntries(Object.entries(v).map(([kk, vv]) => [kk, redact(vv, kk)]));
  if (typeof v === 'string' && SECRET_KEY.test(k)) return '<redacted>';
  return v;
}

export function lineDiff(aText, bText, context = 3) {
  const a = aText.split('\n'), b = bText.split('\n');
  const n = a.length, m = b.length;
  const dp = Array.from({ length: n + 1 }, () => new Uint32Array(m + 1));
  for (let i = n - 1; i >= 0; i--) for (let j = m - 1; j >= 0; j--)
    dp[i][j] = a[i] === b[j] ? dp[i + 1][j + 1] + 1 : Math.max(dp[i + 1][j], dp[i][j + 1]);
  const ops = [];
  let i = 0, j = 0;
  while (i < n && j < m) {
    if (a[i] === b[j]) { ops.push([' ', a[i]]); i++; j++; }
    else if (dp[i + 1][j] >= dp[i][j + 1]) ops.push(['-', a[i++]]);
    else ops.push(['+', b[j++]]);
  }
  while (i < n) ops.push(['-', a[i++]]);
  while (j < m) ops.push(['+', b[j++]]);
  const keep = ops.map((o, idx) => o[0] !== ' ' || ops.slice(Math.max(0, idx - context), idx + context + 1).some(x => x[0] !== ' '));
  const out = [];
  ops.forEach((o, idx) => { if (keep[idx]) out.push(o[0] + ' ' + o[1]); else if (out.length && out[out.length - 1] !== '  ...') out.push('  ...'); });
  return out.join('\n');
}

function readJson(file) {
  if (!fs.existsSync(file)) return { text: null, data: {} };
  const text = fs.readFileSync(file, 'utf8');
  const body = text.replace(/^﻿/, '');
  if (!body.trim()) return { text, data: {} };
  return { text, data: JSON.parse(body) };
}

function detectIndent(text) {
  const m = text && text.match(/^[{[]\r?\n([ \t]+)\S/);
  return m ? m[1] : 2;
}

const stamp = () => new Date().toISOString().replace(/[-:]/g, '').replace(/\..*/, '').replace('T', '-');

// Plan (and optionally apply) one target file. Returns {file, changed, error}.
export function syncTarget(file, managed, { apply, label }) {
  let cur;
  try { cur = readJson(file); }
  catch (e) { return { file, label, error: `cannot parse existing JSON (${e.message}); left untouched` }; }
  const before = cur.data.mcpServers || {};
  const after = { ...before };
  for (const [k, v] of Object.entries(managed)) after[k] = v;
  const changed = JSON.stringify(before) !== JSON.stringify(after);
  const res = { file, label, changed, created: cur.text === null };
  if (!changed) return res;
  res.diff = lineDiff(JSON.stringify(redact({ mcpServers: before }), null, 2), JSON.stringify(redact({ mcpServers: after }), null, 2));
  if (!apply) return res;

  // Re-read immediately before writing; refuse if someone else changed the file.
  const again = fs.existsSync(file) ? fs.readFileSync(file, 'utf8') : null;
  if (again !== cur.text) return { ...res, error: 'file changed while planning; re-run' };
  const next = { ...cur.data, mcpServers: after };
  fs.mkdirSync(path.dirname(file), { recursive: true });
  if (cur.text !== null) {
    res.backup = `${file}.bak-${stamp()}`;
    fs.copyFileSync(file, res.backup);
  }
  const tmp = `${file}.tmp-${process.pid}`;
  const trailing = cur.text === null || /\n$/.test(cur.text) ? '\n' : '';
  fs.writeFileSync(tmp, JSON.stringify(next, null, detectIndent(cur.text)) + trailing, 'utf8');
  fs.renameSync(tmp, file);
  res.written = true;
  return res;
}

// ---------------------------------------------------------------- packages

function npmCli() {
  const dir = path.dirname(process.execPath);
  const cands = [
    path.join(dir, 'node_modules', 'npm', 'bin', 'npm-cli.js'),          // Windows installer layout
    path.join(dir, '..', 'lib', 'node_modules', 'npm', 'bin', 'npm-cli.js'), // macOS/Linux, nvm, Homebrew
  ];
  return cands.find(f => fs.existsSync(f));
}

export function packageStatus(s) {
  return readPackages().map(p => {
    let installed = null;
    try { installed = JSON.parse(fs.readFileSync(path.join(s.PHD_MCP_HOME, 'node_modules', p.name, 'package.json'), 'utf8')).version; } catch {}
    return { ...p, installed, ok: installed === p.version };
  });
}

function installPackages(s, pkgs) {
  const cli = npmCli();
  if (!cli) throw new Error(`could not locate npm next to ${process.execPath}`);
  fs.mkdirSync(s.PHD_MCP_HOME, { recursive: true });
  const pj = path.join(s.PHD_MCP_HOME, 'package.json');
  if (!fs.existsSync(pj)) fs.writeFileSync(pj, JSON.stringify({ name: 'phd-tooling-mcp-runtime', private: true }, null, 2) + '\n');
  const r = spawnSync(process.execPath, [cli, 'install', '--prefix', s.PHD_MCP_HOME, '--save-exact', '--no-audit', '--no-fund', '--ignore-scripts', ...pkgs.map(p => p.spec)], { stdio: 'inherit' });
  if (r.status !== 0) throw new Error(`npm install failed (exit ${r.status})`);
}

// ---------------------------------------------------------------- main

function parseArgs(argv) {
  const o = { apply: false, init: false };
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (a === '--apply') o.apply = true;
    else if (a === '--init') o.init = true;
    else if (a === '--vault') o.vault = argv[++i];
    else if (a === '--zotero-pdf-dir') o.pdfDir = argv[++i];
    else if (a === '--help' || a === '-h') o.help = true;
    else throw new Error(`unknown argument: ${a}`);
  }
  return o;
}

function initEnvFile(o) {
  const file = envFilePath();
  if (fs.existsSync(file)) { console.log(`settings file already exists, left as is: ${file}`); return; }
  if (!o.vault) throw new Error('--init needs --vault <path to the Notes_phd vault on this machine>');
  const tpl = fs.readFileSync(path.join(MCP_DIR, 'machine.env.example'), 'utf8')
    .replace(/^OBSIDIAN_VAULT=.*$/m, `OBSIDIAN_VAULT=${path.resolve(o.vault)}`)
    .replace(/^ZOTERO_PDF_DIR=.*$/m, `ZOTERO_PDF_DIR=${o.pdfDir ? path.resolve(o.pdfDir) : ''}`);
  fs.mkdirSync(path.dirname(file), { recursive: true });
  fs.writeFileSync(file, tpl, 'utf8');
  console.log(`wrote settings file: ${file}`);
}

function main() {
  const o = parseArgs(process.argv.slice(2));
  if (o.help) { console.log(fs.readFileSync(fileURLToPath(import.meta.url), 'utf8').split('\n').slice(1, 20).join('\n')); return 0; }
  if (o.init) initEnvFile(o);

  const s = loadSettings();
  const problems = [];
  if (!nodeVersionOk()) problems.push(`node ${process.versions.node} is too old; need >= ${MIN_NODE.join('.')}`);
  if (!s.envFileExists && !process.env.OBSIDIAN_VAULT) problems.push(`no settings file at ${s.envFile} -- run with --init --vault <path>`);
  else if (!s.OBSIDIAN_VAULT || !fs.existsSync(path.join(s.OBSIDIAN_VAULT, '.obsidian'))) problems.push(`OBSIDIAN_VAULT is not an Obsidian vault (no .obsidian folder): ${s.OBSIDIAN_VAULT || '(unset)'}`);
  const warnings = [];
  if (!s.ZOTERO_PDF_DIR) warnings.push('ZOTERO_PDF_DIR unset (only used by mcp-doctor to confirm linked PDFs resolve)');
  else if (!fs.existsSync(s.ZOTERO_PDF_DIR)) warnings.push(`ZOTERO_PDF_DIR does not exist yet: ${s.ZOTERO_PDF_DIR}`);
  if (s.ZOTERO_AUDIT_SCRIPT && !fs.existsSync(s.ZOTERO_AUDIT_SCRIPT)) problems.push(`ZOTERO_AUDIT_SCRIPT not found: ${s.ZOTERO_AUDIT_SCRIPT}`);

  console.log(`mode:          ${o.apply ? 'APPLY' : 'plan (dry run; re-run with --apply to write)'}`);
  console.log(`node:          ${process.execPath} (v${process.versions.node})`);
  console.log(`settings:      ${s.envFile}${s.envFileExists ? '' : ' (missing)'}`);
  console.log(`vault:         ${s.OBSIDIAN_VAULT || '(unset)'}${s.OBSIDIAN_READ_ONLY ? ' [read-only]' : ''}`);
  console.log(`zotero pdfs:   ${s.ZOTERO_PDF_DIR || '(unset)'}`);
  console.log(`zotero bridge: ${s.ZOTERO_BRIDGE_URL}`);
  console.log(`zotero audit:  ${s.ZOTERO_AUDIT_SCRIPT || '(off)'}`);
  console.log(`runtime dir:   ${s.PHD_MCP_HOME}`);
  for (const w of warnings) console.log(`WARN  ${w}`);
  if (problems.length) { for (const p of problems) console.error(`ERROR ${p}`); return 1; }

  const pk = packageStatus(s);
  for (const p of pk) console.log(`package:       ${p.spec}  ${p.ok ? 'installed' : `needs install (have ${p.installed ?? 'none'})`}`);
  const missing = pk.filter(p => !p.ok);
  if (o.apply && missing.length) { installPackages(s, missing); }

  const defs = buildServers(s);
  const targets = [
    ...desktopConfigPaths(s).map(f => ({ file: f, managed: defs.desktop, label: 'Claude Desktop' })),
    { file: claudeCodeConfigPath(s), managed: defs.code, label: 'Claude Code (user scope)' },
  ];
  let pending = missing.length > 0 && !o.apply, failed = false;
  for (const t of targets) {
    const r = syncTarget(t.file, t.managed, { apply: o.apply, label: t.label });
    console.log(`\n== ${t.label}: ${t.file}`);
    if (r.error) { console.log(`ERROR ${r.error}`); failed = true; continue; }
    if (!r.changed) { console.log('   up to date'); continue; }
    console.log(r.diff);
    if (r.written) console.log(`   written${r.backup ? `; backup: ${r.backup}` : ' (new file)'}`);
    else pending = true;
  }
  if (failed) return 1;
  if (pending) { console.log('\nchanges pending -- review the diff above, then re-run with --apply'); return 2; }
  console.log(o.apply ? '\ndone. Restart Claude Desktop (fully quit) and start a new Claude Code session, then run mcp-doctor.' : '\nnothing to change.');
  return 0;
}

if (import.meta.url === pathToFileURL(process.argv[1] || '').href) {
  try { process.exitCode = main(); }
  catch (e) { console.error(`ERROR ${e.message}`); process.exitCode = 1; }
}
