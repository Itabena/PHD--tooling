#!/usr/bin/env node
// mcp-doctor.mjs -- health check for the MCP servers Claude Desktop and Claude Code
// will launch on this machine. For every server in every config it:
//   1. starts it exactly as configured (command/args/env, or the http url),
//   2. completes the MCP handshake while ADVERTISING ROOTS that point somewhere else
//      (a throwaway temp dir) -- the same thing Claude does with its session folders --
//      so a server that lets client roots replace its configured directories fails here,
//   3. reads one known vault note (Obsidian servers) and one Zotero item plus its linked
//      PDF (Zotero bridge), and prints PASS/FAIL with the reason.
//
//   node mcp-doctor.mjs                    # all configs found on this machine
//   node mcp-doctor.mjs --config <file>    # only this config file (any JSON with mcpServers)
//   node mcp-doctor.mjs --only obsidian-phd,zotero-local-mcp-bridge
//   node mcp-doctor.mjs --timeout 60
// Read-only: it never writes to the vault, the Zotero library, or any config.

import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { spawn, spawnSync } from 'node:child_process';
import { pathToFileURL } from 'node:url';
import { loadSettings, desktopConfigPaths, claudeCodeConfigPath, IS_WIN, MANAGED, nodeVersionOk, MIN_NODE } from './lib/mcp-config.mjs';

const PROTOCOL = '2025-06-18';
const args = process.argv.slice(2);
const opt = { configs: [], only: null, timeout: 45 };
for (let i = 0; i < args.length; i++) {
  if (args[i] === '--config') opt.configs.push(path.resolve(args[++i]));
  else if (args[i] === '--only') opt.only = args[++i].split(',');
  else if (args[i] === '--timeout') opt.timeout = Number(args[++i]);
  else { console.error(`unknown argument: ${args[i]}`); process.exit(64); }
}
const s = loadSettings();
const decoy = fs.mkdtempSync(path.join(os.tmpdir(), 'mcp-doctor-decoy-root-'));
const decoyRoots = [{ uri: pathToFileURL(decoy).href, name: 'decoy (simulates a Claude session folder)' }];

// ------------------------------------------------------------------ clients

function quoteWin(a) { return /[\s"&|<>^()%!]/.test(a) ? `"${a.replace(/"/g, '""')}"` : a; }

class StdioClient {
  constructor(def) { this.def = def; this.next = 1; this.pending = new Map(); this.stderr = ''; }
  start() {
    const { command, args = [], env = {} } = this.def;
    const opts = { env: { ...process.env, ...env }, stdio: ['pipe', 'pipe', 'pipe'], cwd: os.tmpdir(), windowsHide: true };
    if (IS_WIN && /\.(cmd|bat)$/i.test(command)) {
      this.proc = spawn(process.env.ComSpec || 'cmd.exe', ['/d', '/s', '/c', `"${[command, ...args].map(quoteWin).join(' ')}"`], { ...opts, windowsVerbatimArguments: true });
    } else {
      this.proc = spawn(command, args, opts);
    }
    this.exited = new Promise(res => this.proc.on('exit', (code, sig) => { this.exitCode = code ?? sig; res(); }));
    this.proc.on('error', e => { this.spawnError = e; });
    this.proc.stderr.on('data', d => { this.stderr = (this.stderr + d).slice(-4000); });
    let buf = '';
    this.proc.stdout.on('data', d => {
      buf += d;
      let nl;
      while ((nl = buf.indexOf('\n')) >= 0) {
        const line = buf.slice(0, nl).trim(); buf = buf.slice(nl + 1);
        if (!line) continue;
        let msg; try { msg = JSON.parse(line); } catch { continue; }
        this.onMessage(msg);
      }
    });
  }
  onMessage(msg) {
    if (msg.method && msg.id !== undefined) {                // request from server
      let result, error;
      if (msg.method === 'roots/list') { result = { roots: decoyRoots }; this.rootsRequested = true; }
      else if (msg.method === 'ping') result = {};
      else error = { code: -32601, message: 'not supported by mcp-doctor' };
      this.send({ jsonrpc: '2.0', id: msg.id, ...(error ? { error } : { result }) });
    } else if (msg.id !== undefined && this.pending.has(msg.id)) {
      const p = this.pending.get(msg.id); this.pending.delete(msg.id);
      msg.error ? p.reject(new Error(msg.error.message || JSON.stringify(msg.error))) : p.resolve(msg.result);
    }
  }
  send(o) { try { this.proc.stdin.write(JSON.stringify(o) + '\n'); } catch {} }
  request(method, params, ms) {
    const id = this.next++;
    return new Promise((resolve, reject) => {
      const t = setTimeout(() => { this.pending.delete(id); reject(new Error(`timeout after ${ms / 1000}s waiting for ${method}`)); }, ms);
      this.pending.set(id, { resolve: v => { clearTimeout(t); resolve(v); }, reject: e => { clearTimeout(t); reject(e); } });
      this.exited.then(() => { if (this.pending.has(id)) { this.pending.delete(id); clearTimeout(t); reject(new Error(`server exited (${this.exitCode}) before answering ${method}`)); } });
      this.send({ jsonrpc: '2.0', id, method, params });
    });
  }
  notify(method, params) { this.send({ jsonrpc: '2.0', method, params }); }
  async close() {
    try { this.proc.stdin.end(); } catch {}
    await Promise.race([this.exited, new Promise(r => setTimeout(r, 800))]);
    if (this.exitCode === undefined) {
      if (IS_WIN) spawnSync('taskkill', ['/pid', String(this.proc.pid), '/T', '/F'], { stdio: 'ignore' });
      else this.proc.kill('SIGTERM');
    }
  }
}

class HttpClient {
  constructor(def) { this.url = def.url; this.headers = def.headers || {}; this.next = 1; this.stderr = ''; }
  start() {}
  async post(body, ms) {
    const h = { 'content-type': 'application/json', accept: 'application/json, text/event-stream', ...this.headers };
    if (this.session) h['mcp-session-id'] = this.session;
    if (this.initialized) h['mcp-protocol-version'] = PROTOCOL;
    const res = await fetch(this.url, { method: 'POST', headers: h, body: JSON.stringify(body), signal: AbortSignal.timeout(ms) });
    const sid = res.headers.get('mcp-session-id'); if (sid) this.session = sid;
    return res;
  }
  async request(method, params, ms) {
    const id = this.next++;
    const res = await this.post({ jsonrpc: '2.0', id, method, params }, ms);
    if (!res.ok) throw new Error(`HTTP ${res.status} from ${this.url}`);
    const text = await res.text();
    const msgs = (res.headers.get('content-type') || '').includes('event-stream')
      ? text.split(/\r?\n/).filter(l => l.startsWith('data:')).map(l => { try { return JSON.parse(l.slice(5)); } catch { return null; } }).filter(Boolean)
      : [JSON.parse(text)];
    const msg = msgs.find(m => m.id === id);
    if (!msg) throw new Error(`no response to ${method}`);
    if (msg.error) throw new Error(msg.error.message || JSON.stringify(msg.error));
    if (method === 'initialize') this.initialized = true;
    return msg.result;
  }
  notify(method, params) { return this.post({ jsonrpc: '2.0', method, params }, 5000).then(r => r.text()).catch(() => {}); }
  async close() {}
}

// ------------------------------------------------------------------ checks

const textOf = r => (r?.content || []).filter(c => c.type === 'text').map(c => c.text).join('\n');
const jsonOf = r => { if (r?.structuredContent) return r.structuredContent; try { return JSON.parse(textOf(r)); } catch { return null; } };
const sleep = ms => new Promise(r => setTimeout(r, ms));
const sameOrInside = (child, parent) => {
  const norm = p => (IS_WIN ? path.resolve(p).toLowerCase() : path.resolve(p));
  const c = norm(child), p = norm(parent);
  return c === p || c.startsWith(p.endsWith(path.sep) ? p : p + path.sep);
};

async function checkObsidian(c, tools, ms) {
  const names = tools.map(t => t.name);
  const note = s.DOCTOR_NOTE.replace(/\\/g, '/');
  let allowed = '';
  if (names.includes('list_allowed_directories')) {
    allowed = textOf(await c.request('tools/call', { name: 'list_allowed_directories', arguments: {} }, ms)).replace(/^Allowed directories:\s*/i, '').split(/\r?\n/).filter(Boolean);
  }
  let r;
  if (names.includes('read_note')) r = await c.request('tools/call', { name: 'read_note', arguments: { path: note } }, ms);
  else if (names.includes('read_text_file') || names.includes('read_file')) {
    if (!s.OBSIDIAN_VAULT) return { ok: false, why: 'OBSIDIAN_VAULT unset, cannot build note path' };
    r = await c.request('tools/call', { name: names.includes('read_text_file') ? 'read_text_file' : 'read_file', arguments: { path: path.join(s.OBSIDIAN_VAULT, note) } }, ms);
  } else return { ok: false, why: `no read tool among: ${names.join(', ')}` };
  const body = textOf(r);
  if (r?.isError || !body.trim()) {
    const extra = allowed ? ` | allowed dirs after handshake: ${allowed.join(' ; ')}` : '';
    const rootsHint = c.rootsRequested && allowed && !allowed.some(d => s.OBSIDIAN_VAULT && sameOrInside(s.OBSIDIAN_VAULT, d)) ? ' -> server REPLACED its configured dirs with the client roots' : '';
    return { ok: false, why: `cannot read ${note}: ${body.split('\n')[0].slice(0, 160)}${extra}${rootsHint}` };
  }
  return { ok: true, why: `read ${note} (${body.length} chars)${c.rootsRequested ? '; ignored decoy roots' : ''}` };
}

async function checkZoteroBridge(c, ms) {
  const sr = jsonOf(await c.request('tools/call', { name: 'zotero_item_search', arguments: { query: s.DOCTOR_ZOTERO_QUERY, limit: 5 } }, ms));
  const items = sr?.data?.items || [];
  if (!sr?.ok) return { ok: false, why: `zotero_item_search failed: ${JSON.stringify(sr).slice(0, 200)}` };
  if (!items.length) return { ok: false, why: `Zotero answered but no item matches "${s.DOCTOR_ZOTERO_QUERY}" (set DOCTOR_ZOTERO_QUERY)` };
  for (const it of items) {
    const ar = jsonOf(await c.request('tools/call', { name: 'zotero_attachment_get_for_item', arguments: { zoteroItemKey: it.zoteroItemKey } }, ms));
    const pdf = (ar?.data?.attachments || []).find(a => a.contentType === 'application/pdf' && a.filePath);
    if (!pdf) continue;
    const exists = fs.existsSync(pdf.filePath);
    const inBase = s.ZOTERO_PDF_DIR ? sameOrInside(pdf.filePath, s.ZOTERO_PDF_DIR) : null;
    const label = `item ${it.zoteroItemKey} "${(it.title || '').slice(0, 40)}" -> ${pdf.attachmentMode || 'attachment'} PDF`;
    if (!exists) return { ok: false, why: `${label} missing on disk: ${pdf.filePath} (OneDrive not synced, or Zotero's Linked Attachment Base Directory points elsewhere)` };
    if (inBase === false) return { ok: true, why: `${label} exists, but outside ZOTERO_PDF_DIR: ${pdf.filePath}` };
    return { ok: true, why: `${label} exists${inBase ? ' under ZOTERO_PDF_DIR' : ''}` };
  }
  return { ok: true, why: `found ${items.length} item(s) for "${s.DOCTOR_ZOTERO_QUERY}", none with a PDF to check` };
}

async function checkServer(name, def) {
  const ms = opt.timeout * 1000;
  const isHttp = def.type === 'http' || def.type === 'sse' || (!!def.url && !def.command);
  if (def.type === 'sse') return { starts: '?', ok: null, why: 'legacy SSE transport not checked' };
  const c = isHttp ? new HttpClient(def) : new StdioClient(def);
  const t0 = Date.now();
  try {
    if (!isHttp && !fs.existsSync(def.command) && path.isAbsolute(def.command)) return { starts: 'no', ok: false, why: `command not found: ${def.command}` };
    if (!isHttp) for (const a of def.args || []) if (/\.(m?js|cjs)$/.test(a) && path.isAbsolute(a) && !fs.existsSync(a)) return { starts: 'no', ok: false, why: `script not found: ${a} (run setup-mcp --apply)` };
    c.start();
    const init = await c.request('initialize', { protocolVersion: PROTOCOL, capabilities: { roots: { listChanged: true } }, clientInfo: { name: 'mcp-doctor', version: '1.0' } }, ms);
    await c.notify('notifications/initialized', {});
    await sleep(isHttp ? 0 : 1200);                     // give roots-aware servers time to ask for roots
    const tools = (await c.request('tools/list', {}, ms)).tools || [];
    const names = tools.map(t => t.name);
    const sv = `${init.serverInfo?.name || '?'} ${init.serverInfo?.version || ''}`.trim();
    const base = { starts: `yes (${((Date.now() - t0) / 1000).toFixed(1)}s)`, server: sv, tools: tools.length };
    let chk;
    if (/obsidian/i.test(name) || names.includes('read_note')) chk = await checkObsidian(c, tools, ms);
    else if (names.includes('zotero_item_search')) chk = await checkZoteroBridge(c, ms);
    else if (names.includes('zotero_item_fulltext')) chk = { ok: null, why: 'Zotero WEB API server: starts; not used for PDFs (linked files -> fulltext 404)' };
    else chk = { ok: null, why: 'starts; no content check defined' };
    return { ...base, ...chk };
  } catch (e) {
    const err = (c.spawnError?.message || e.message) + (c.stderr ? ` | stderr: ${c.stderr.trim().split(/\r?\n/).slice(-2).join(' / ').slice(0, 200)}` : '');
    return { starts: c.initialized || c.next > 2 ? 'yes' : 'no', ok: false, why: err };
  } finally { await c.close(); }
}

// ------------------------------------------------------------------ main

function loadTargets() {
  const files = opt.configs.length ? opt.configs.map(f => ({ file: f, label: path.basename(f) }))
    : [...desktopConfigPaths(s).map(f => ({ file: f, label: 'Claude Desktop' })), { file: claudeCodeConfigPath(s), label: 'Claude Code (user)' }];
  return files.map(t => {
    try {
      const text = fs.readFileSync(t.file, 'utf8').replace(/^﻿/, '');
      return { ...t, servers: text.trim() ? (JSON.parse(text).mcpServers || {}) : {} };
    } catch (e) { return { ...t, servers: {}, error: e.code === 'ENOENT' ? 'file not found' : e.message }; }
  });
}

(async () => {
  console.log(`mcp-doctor  ${new Date().toISOString()}  host=${os.hostname()}  ${process.platform} ${os.release()}`);
  console.log(`node        ${process.execPath} v${process.versions.node} ${nodeVersionOk() ? 'ok' : `TOO OLD (need >= ${MIN_NODE.join('.')})`}`);
  console.log(`settings    ${s.envFile}${s.envFileExists ? '' : '  (MISSING)'}`);
  console.log(`vault       ${s.OBSIDIAN_VAULT || '(unset)'}  ${s.OBSIDIAN_VAULT && fs.existsSync(path.join(s.OBSIDIAN_VAULT, '.obsidian')) ? 'ok' : 'NOT A VAULT'}`);
  console.log(`note        ${s.DOCTOR_NOTE}  ${s.OBSIDIAN_VAULT && fs.existsSync(path.join(s.OBSIDIAN_VAULT, s.DOCTOR_NOTE)) ? 'exists' : 'NOT FOUND'}`);
  console.log(`zotero pdfs ${s.ZOTERO_PDF_DIR || '(unset)'}  ${s.ZOTERO_PDF_DIR && fs.existsSync(s.ZOTERO_PDF_DIR) ? 'ok' : 'MISSING'}`);
  console.log(`decoy root  ${decoy}`);
  let fail = 0;
  const rows = [];
  for (const t of loadTargets()) {
    console.log(`\n== ${t.label}: ${t.file}${t.error ? `  [${t.error}]` : ''}`);
    for (const [name, def] of Object.entries(t.servers)) {
      if (opt.only && !opt.only.includes(name)) continue;
      const r = await checkServer(name, def);
      const verdict = r.ok === true ? 'PASS' : r.ok === false ? 'FAIL' : 'INFO';
      if (r.ok === false && (MANAGED.includes(name) || opt.only)) fail++;
      rows.push({ target: t.label, name, ...r, verdict });
      console.log(`${verdict.padEnd(4)}  ${name.padEnd(26)} starts=${r.starts}${r.server ? `  [${r.server}, ${r.tools} tools]` : ''}\n      ${r.why}`);
    }
  }
  fs.rmSync(decoy, { recursive: true, force: true });
  console.log(`\n${fail ? `${fail} managed server check(s) FAILED` : 'all managed servers PASS'}`);
  process.exit(fail ? 1 : 0);
})();
