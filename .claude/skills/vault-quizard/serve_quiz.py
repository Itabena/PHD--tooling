#!/usr/bin/env python3
"""Local helper server behind the in-Obsidian quizard button.

Governed by `a - logistics/Quiz Standards.md` -> "Pivot, same day (26/07/2026,
later): one interface, launched from Obsidian, instead of the plugin pair."
The HTML quiz builder is the one review surface; this server is the small
missing piece that lets it behave like an app while staying a static page:

  GET  /        the quiz builder page itself (quiz-builder/index.html)
  GET  /banks   every *.quiz-bank.json under the vault root, with last-attempt
                history (when it was last taken and the score) read from
                logs/responses.jsonl -- displayed facts, NOT a scheduler;
                deciding what is due stays a human judgment, per the standard
  GET  /bank?id=N   the full JSON of one scanned bank
  POST /log     a finished session's entries -> appended to the two existing
                logs. Rejections are built through reject.make_entry, so the
                reason validation and schema are reject.py's own, not a copy.
                All entries are validated BEFORE anything is written: one bad
                entry rejects the batch (400), and the page falls back to its
                copy-paste blocks -- a half-written session is worse than none.

Standard library only -- no new dependency enters the frozen `pdftools` env,
and no npm/TypeScript second toolchain enters the repo (that rule survived
the pivot). Binds 127.0.0.1 only: this is a local bridge between a local page
and two local files, not a network service.

If the port is already taken, it assumes another instance is serving and
exits 0 quietly -- so the Obsidian button can naively run "start server, open
page" every time without error spam.

Usage
-----

    python3 serve_quiz.py [--vault-root DIR] [--port 8765]
                          [--responses-log PATH] [--rejections-log PATH]
"""
from __future__ import annotations

import argparse
import datetime as _dt
import json
import os
import socket
import subprocess
import sys
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Optional

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from vaultutil import resolve_vault_root  # noqa: E402
import reject  # noqa: E402  (read-only reuse: validation + append mechanics)
from harvest_feedback import RESPONSES_LOG, make_response_entry  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
INDEX_PATH = os.path.join(HERE, "quiz-builder", "index.html")
BANK_SUFFIX = ".quiz-bank.json"
DEFAULT_PORT = 8765

_SKIP_DIRS = {".obsidian", ".git", "node_modules", "__pycache__"}


def scan_banks(vault_root: str) -> list[dict]:
    """Every *.quiz-bank.json under the vault, sorted by path for stable ids."""
    found: list[dict] = []
    for dirpath, dirnames, filenames in os.walk(vault_root):
        dirnames[:] = [d for d in dirnames if d not in _SKIP_DIRS and not d.startswith(".")]
        for name in filenames:
            if not name.endswith(BANK_SUFFIX):
                continue
            path = os.path.join(dirpath, name)
            entry = {
                "name": name[: -len(BANK_SUFFIX)],
                "path": path,
                "rel_path": os.path.relpath(path, vault_root).replace(os.sep, "/"),
                "source_file": None,
                "question_count": None,
            }
            try:
                # utf-8-sig, not utf-8: a bank that ever passed through a
                # Windows editor (or PowerShell's Set-Content) carries a BOM,
                # which plain utf-8 rejects -- the bank then silently listed
                # itself as unreadable. Found while fixture-testing 26/07/2026.
                with open(path, encoding="utf-8-sig") as fh:
                    data = json.load(fh)
                entry["source_file"] = data.get("source_file")
                entry["question_count"] = data.get("question_count",
                                                   len(data.get("questions", [])))
            except (OSError, json.JSONDecodeError):
                entry["error"] = "unreadable"
            found.append(entry)
    found.sort(key=lambda e: e["rel_path"])
    return found


def last_attempts(responses_log: str) -> dict[str, dict]:
    """Per source_file: when it was last taken and the score that day.

    History display, not scheduling: the last attempt's date and the fraction
    correct among that same day's entries for that source. Malformed lines
    and entries without a graded `correct` field are skipped -- harvested
    accept/notice markers carry correct=null and say nothing about score.
    """
    by_source: dict[str, list[tuple[str, bool]]] = {}
    if not os.path.exists(responses_log):
        return {}
    with open(responses_log, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                e = json.loads(line)
            except json.JSONDecodeError:
                continue
            src, ts, correct = e.get("source_file"), e.get("timestamp"), e.get("correct")
            if not src or not ts or not isinstance(correct, bool):
                continue
            by_source.setdefault(src, []).append((ts, correct))

    result: dict[str, dict] = {}
    for src, hits in by_source.items():
        hits.sort()
        last_day = hits[-1][0][:10]  # ISO timestamps: lexicographic sort is fine
        day_hits = [ok for ts, ok in hits if ts[:10] == last_day]
        result[src] = {
            "last_taken": last_day,
            "last_score_pct": round(100 * sum(day_hits) / len(day_hits)),
            "attempted": len(day_hits),
        }
    return result


def validate_session(entries: list) -> Optional[str]:
    """Return an error message if any entry is unusable, else None.

    Checked before anything is appended: the batch is all-or-nothing.
    """
    if not isinstance(entries, list) or not entries:
        return "body must be {\"responses\": [entry, ...]} with at least one entry"
    for i, e in enumerate(entries):
        if not isinstance(e, dict):
            return f"entry {i} is not an object"
        if e.get("response") not in ("accept", "notice", "reject"):
            return f"entry {i}: response must be accept/notice/reject"
        if not e.get("stem"):
            return f"entry {i}: missing stem"
        if not e.get("source_file"):
            return f"entry {i}: missing source_file"
        if e["response"] == "reject" and e.get("reason") not in reject.REASONS:
            return (f"entry {i}: reject reason {e.get('reason')!r} is not one of "
                    f"{', '.join(sorted(reject.REASONS))}")
    return None


def append_session(entries: list[dict], responses_log: str, rejections_log: str) -> dict:
    """Append a validated session: every entry to responses, rejects also to rejections."""
    n_resp = n_rej = 0
    for e in entries:
        ts = e.get("timestamp") or _dt.datetime.now().isoformat(timespec="seconds")
        full = make_response_entry(e["response"], e["source_file"], e["stem"],
                                   e.get("note") or "", timestamp=ts)
        full["correct"] = e.get("correct") if isinstance(e.get("correct"), bool) else None
        if e["response"] == "reject":
            full["reason"] = e["reason"]
            full["kind"] = reject.REASONS[e["reason"]]
            rej_entry = reject.make_entry(e["reason"], e["source_file"], e["stem"],
                                          note=e.get("note") or "", timestamp=ts)
            reject.append_entry(rej_entry, rejections_log)
            n_rej += 1
        reject.append_entry(full, responses_log)  # same append-JSONL mechanics
        n_resp += 1
    return {"responses_logged": n_resp, "rejections_logged": n_rej}


class QuizHandler(BaseHTTPRequestHandler):
    # Injected by serve(): vault_root, banks cache, log paths.
    vault_root: str = ""
    responses_log: str = ""
    rejections_log: str = ""
    banks_cache: list[dict] = []

    def _send_json(self, obj, status: int = 200) -> None:
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):  # noqa: N802 (http.server API)
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path in ("/", "/index.html"):
            try:
                with open(INDEX_PATH, "rb") as fh:
                    body = fh.read()
            except OSError:
                self._send_json({"error": "quiz-builder/index.html not found"}, 500)
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif parsed.path == "/banks":
            type(self).banks_cache = scan_banks(self.vault_root)
            history = last_attempts(self.responses_log)
            payload = []
            for i, b in enumerate(self.banks_cache):
                item = {k: b[k] for k in ("name", "rel_path", "source_file", "question_count")}
                item["id"] = i
                item["history"] = history.get(b.get("source_file") or "", None)
                payload.append(item)
            self._send_json({"banks": payload})
        elif parsed.path == "/bank":
            # Only banks from the last scan are servable -- an id into that
            # list, never a caller-supplied path, so nothing outside the scan
            # can be read through this endpoint.
            query = urllib.parse.parse_qs(parsed.query)
            try:
                idx = int(query.get("id", ["-1"])[0])
                bank = self.banks_cache[idx] if idx >= 0 else None
            except (ValueError, IndexError):
                bank = None
            if bank is None:
                self._send_json({"error": "unknown bank id; reload /banks"}, 404)
                return
            try:
                with open(bank["path"], encoding="utf-8-sig") as fh:
                    self._send_json(json.load(fh))
            except (OSError, json.JSONDecodeError) as exc:
                self._send_json({"error": f"could not read bank: {exc}"}, 500)
        else:
            self._send_json({"error": "not found"}, 404)

    def do_POST(self):  # noqa: N802
        if urllib.parse.urlparse(self.path).path != "/log":
            self._send_json({"error": "not found"}, 404)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
        except (ValueError, json.JSONDecodeError):
            self._send_json({"error": "invalid JSON body"}, 400)
            return
        entries = payload.get("responses")
        problem = validate_session(entries)
        if problem:
            self._send_json({"error": problem}, 400)
            return
        counts = append_session(entries, self.responses_log, self.rejections_log)
        self._send_json(counts)

    def log_message(self, fmt, *args):  # keep the terminal quiet
        pass


class _ExclusiveThreadingHTTPServer(ThreadingHTTPServer):
    # On Windows, the http.server default of SO_REUSEADDR lets ANY number of
    # processes "successfully" bind the same port -- the port-busy detection
    # in main() never fires, and every button press silently leaks another
    # forever-running server (observed in the wild on 26/07/2026: 54 of them
    # listening on 8765 at once). Windows therefore gets an exclusive bind;
    # POSIX keeps the default, where SO_REUSEADDR only relaxes TIME_WAIT and
    # a second live listener still fails, which is exactly the behavior the
    # busy branch relies on.
    allow_reuse_address = os.name != "nt"


def make_server(vault_root: str, port: int, responses_log: str,
                rejections_log: str) -> ThreadingHTTPServer:
    handler = type("BoundQuizHandler", (QuizHandler,), {
        "vault_root": vault_root,
        "responses_log": responses_log,
        "rejections_log": rejections_log,
        "banks_cache": [],
    })
    return _ExclusiveThreadingHTTPServer(("127.0.0.1", port), handler)


def advanced_uri_target(command_id: str, vault: Optional[str] = None) -> str:
    """Build an obsidian://advanced-uri that runs one Obsidian command.

    Exists so the Shell Commands line never contains a literal '&': cmd.exe
    treats '&' as a command separator even inside a quoted argument as Shell
    Commands passes it (observed 26/07/2026 -- everything after the '&' became
    a second command, ''commandid' is not recognized...', and the URI fired
    with no commandid at all). Passing the pieces as separate flags and
    assembling the URI here sidesteps shell quoting entirely.
    """
    params = {}
    if vault:
        params["vault"] = vault
    params["commandid"] = command_id
    return "obsidian://advanced-uri?" + urllib.parse.urlencode(params)


def open_target(mode: str, port: int) -> Optional[str]:
    """The URL/URI --open should launch, or None for mode 'none'.

    'obsidian' uses the Web Viewer's obsidian://web-open URI rather than the
    viewer's address bar, because the address bar treats a bare localhost URL
    as a search query (observed 26/07/2026: typing the URL landed on
    DuckDuckGo) -- the URI route bypasses the bar entirely.
    """
    page = f"http://127.0.0.1:{port}/"
    if mode == "browser":
        return page
    if mode == "obsidian":
        return "obsidian://web-open?url=" + urllib.parse.quote(page, safe="")
    return None


def _launch_darwin(target: str) -> None:
    """Hand the target to LaunchServices via `open`, not to a browser.

    webbrowser.open() does reach Obsidian on macOS, so this is a robustness
    fix rather than a repair of something broken. The reason to bypass it:
    for any scheme that is not http/https, webbrowser looks up the default
    *browser* and runs `tell application "<Browser>" ... open location
    "<uri>"`. Measured on this machine 26/07/2026 (default browser Firefox):
    the obsidian://advanced-uri did fire and the Web Viewer tab did open --
    but Firefox was activated on the way, so focus leaves the vault window,
    which is most of the point of a button that keeps the loop inside
    Obsidian. It also assumes the default browser chooses to forward an
    unknown scheme rather than refuse or prompt, which no browser promises.

    `open` goes straight to LaunchServices, which is what actually owns the
    obsidian:// registration. The argv-list form means no shell ever parses
    the URI, so the cmd.exe '&'-split that advanced_uri_target() exists to
    avoid cannot reappear on this path either.
    """
    try:
        subprocess.run(["open", target], check=True,
                       capture_output=True, text=True)
    except (OSError, subprocess.CalledProcessError) as exc:
        # Never leave the button silently dead: fall back to the old path.
        print(f"`open` failed for {target} ({exc}) -- falling back to webbrowser",
              file=sys.stderr)
        import webbrowser
        webbrowser.open(target)


def _launch(target: str) -> None:
    if os.name == "nt":
        os.startfile(target)  # handles obsidian:// and http:// alike on Windows
    elif sys.platform == "darwin":
        _launch_darwin(target)
    else:
        import webbrowser
        webbrowser.open(target)


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--vault-root", default=None,
                        help="vault root to scan for banks (default: $NOTES_PHD_VAULT "
                             "or the .obsidian marker above the CWD)")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--responses-log", default=None)
    parser.add_argument("--rejections-log", default=None)
    parser.add_argument("--open", choices=("none", "obsidian", "browser"), default="none",
                        help="after the server is up (or found already running), open the "
                             "quiz page: 'obsidian' = Web Viewer tab via obsidian://web-open, "
                             "'browser' = default browser")
    parser.add_argument("--open-uri", default=None,
                        help="launch this exact URI instead of --open's built-ins once the "
                             "server is up. CAUTION: cmd.exe splits on '&' even inside "
                             "quotes as Shell Commands passes them -- for Advanced URI "
                             "prefer --open-command, which needs no '&' on the line")
    parser.add_argument("--open-command", default=None,
                        help="run this Obsidian command id via obsidian://advanced-uri once "
                             "the server is up, e.g. \"webviewer:open\" -- the URI is built "
                             "here so the shell never sees an '&'")
    parser.add_argument("--open-vault", default=None,
                        help="vault name for --open-command's Advanced URI (optional; "
                             "omitted = Advanced URI's default vault)")
    args = parser.parse_args(argv)

    vault_root = resolve_vault_root(args.vault_root, os.getcwd())
    if vault_root is None:
        print("error: no vault root (--vault-root / $NOTES_PHD_VAULT / .obsidian marker).",
              file=sys.stderr)
        return 1

    responses_log = args.responses_log or RESPONSES_LOG
    rejections_log = args.rejections_log or reject.DEFAULT_LOG

    if args.open_uri:
        target = args.open_uri
    elif args.open_command:
        target = advanced_uri_target(args.open_command, args.open_vault)
    else:
        target = open_target(args.open, args.port)

    try:
        server = make_server(vault_root, args.port, responses_log, rejections_log)
    except OSError:
        # Port taken: assume a previous button press left a server running --
        # still open the page, so the button always lands you on the quiz.
        print(f"port {args.port} already in use -- assuming quizard is already "
              f"serving; open http://127.0.0.1:{args.port}/", file=sys.stderr)
        if target:
            _launch(target)
        return 0

    print(f"quizard serving http://127.0.0.1:{args.port}/ (vault: {vault_root})",
          file=sys.stderr)
    if target:
        _launch(target)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
