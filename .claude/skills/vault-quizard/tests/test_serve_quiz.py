#!/usr/bin/env python3
"""Tests for serve_quiz.py. Runs standalone: `python3 tests/test_serve_quiz.py`.

New file for new behavior. Covers: bank scanning, last-attempt history (facts,
not scheduling), session validation (all-or-nothing), appending to both logs
through reject.py's mechanics, and a live HTTP round trip on an ephemeral
port -- picker payload, bank fetch, auto-log POST, and the failure modes
(invalid reason -> 400 and nothing written; unknown paths -> 404).
"""
import json
import os
import sys
import tempfile
import threading
import urllib.request
import urllib.error

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import serve_quiz  # noqa: E402


SOURCE = "Statistical Mechanics/Sources/Book X/Extraction/Chapter 2.extract.txt"


def _bank_data(n=2):
    return {
        "source_file": SOURCE,
        "generated": "2026-07-26",
        "question_count": n,
        "questions": [
            {"number": i + 1, "stem": f"Stem {i + 1}", "kind": "mc",
             "options": ["a", "b"], "correct_indices": [0], "source_file": SOURCE,
             "location": "p. 1", "quote": "q", "bloom": "recall",
             "distractor_misconceptions": [None], "warnings": []}
            for i in range(n)
        ],
        "bank_warnings": [],
    }


def _make_vault(d):
    vault = os.path.join(d, "vault")
    quiz_dir = os.path.join(vault, "Sources", "Book X", "Quizzes")
    os.makedirs(os.path.join(vault, ".obsidian"))
    os.makedirs(quiz_dir)
    bank_path = os.path.join(quiz_dir, "Chapter 2.quiz-bank.json")
    with open(bank_path, "w", encoding="utf-8") as fh:
        json.dump(_bank_data(), fh)
    # A decoy inside .obsidian must not be scanned.
    with open(os.path.join(vault, ".obsidian", "x.quiz-bank.json"), "w", encoding="utf-8") as fh:
        fh.write("{}")
    return vault, bank_path


def test_scan_banks_finds_banks_and_skips_hidden_dirs():
    with tempfile.TemporaryDirectory() as d:
        vault, bank_path = _make_vault(d)
        found = serve_quiz.scan_banks(vault)
        assert len(found) == 1
        assert found[0]["name"] == "Chapter 2"
        assert found[0]["question_count"] == 2
        assert found[0]["source_file"] == SOURCE
        assert os.path.samefile(found[0]["path"], bank_path)


def test_bank_with_utf8_bom_is_still_readable():
    # A bank that passed through a Windows editor carries a BOM; plain utf-8
    # rejects it and the bank silently listed as unreadable (found 26/07/2026).
    with tempfile.TemporaryDirectory() as d:
        vault = os.path.join(d, "vault")
        quiz_dir = os.path.join(vault, "Book", "Quizzes")
        os.makedirs(os.path.join(vault, ".obsidian"))
        os.makedirs(quiz_dir)
        with open(os.path.join(quiz_dir, "Ch.quiz-bank.json"), "w",
                  encoding="utf-8-sig") as fh:
            json.dump(_bank_data(), fh)
        found = serve_quiz.scan_banks(vault)
        assert len(found) == 1
        assert "error" not in found[0]
        assert found[0]["question_count"] == 2
        assert found[0]["source_file"] == SOURCE


def test_last_attempts_reads_history_facts():
    with tempfile.TemporaryDirectory() as d:
        log = os.path.join(d, "responses.jsonl")
        entries = [
            {"timestamp": "2026-07-01T10:00:00", "source_file": SOURCE, "correct": True},
            {"timestamp": "2026-07-01T10:01:00", "source_file": SOURCE, "correct": False},
            {"timestamp": "2026-07-20T09:00:00", "source_file": SOURCE, "correct": True},
            {"timestamp": "2026-07-20T09:01:00", "source_file": SOURCE, "correct": True},
            # correct=null (a harvested accept) must not pollute the score.
            {"timestamp": "2026-07-21T09:00:00", "source_file": SOURCE, "correct": None},
            {"timestamp": "2026-07-05T08:00:00", "source_file": "other.txt", "correct": False},
        ]
        with open(log, "w", encoding="utf-8") as fh:
            for e in entries:
                fh.write(json.dumps(e) + "\n")
        hist = serve_quiz.last_attempts(log)
        # Latest graded day for SOURCE is 20/07, both correct that day.
        assert hist[SOURCE]["last_taken"] == "2026-07-20"
        assert hist[SOURCE]["last_score_pct"] == 100
        assert hist["other.txt"]["last_score_pct"] == 0
        assert serve_quiz.last_attempts(os.path.join(d, "missing.jsonl")) == {}


def test_validate_session_is_all_or_nothing_shaped():
    ok = [{"response": "accept", "stem": "s", "source_file": "f"}]
    assert serve_quiz.validate_session(ok) is None
    assert serve_quiz.validate_session([]) is not None
    assert serve_quiz.validate_session("nope") is not None
    assert "response" in serve_quiz.validate_session(
        [{"response": "maybe", "stem": "s", "source_file": "f"}])
    assert "reason" in serve_quiz.validate_session(
        [{"response": "reject", "reason": "too-hard", "stem": "s", "source_file": "f"}])


def test_append_session_writes_both_logs():
    with tempfile.TemporaryDirectory() as d:
        resp_log = os.path.join(d, "responses.jsonl")
        rej_log = os.path.join(d, "rejections.jsonl")
        entries = [
            {"response": "accept", "stem": "s1", "source_file": SOURCE,
             "note": "", "correct": True, "timestamp": "2026-07-26T12:00:00"},
            {"response": "reject", "reason": "trivia", "stem": "s2",
             "source_file": SOURCE, "note": "lookup", "correct": False,
             "timestamp": "2026-07-26T12:01:00"},
        ]
        counts = serve_quiz.append_session(entries, resp_log, rej_log)
        assert counts == {"responses_logged": 2, "rejections_logged": 1}
        with open(resp_log, encoding="utf-8") as fh:
            resp = [json.loads(l) for l in fh]
        with open(rej_log, encoding="utf-8") as fh:
            rej = [json.loads(l) for l in fh]
        assert len(resp) == 2 and len(rej) == 1
        assert resp[0]["response"] == "accept" and resp[0]["correct"] is True
        assert resp[1]["reason"] == "trivia" and resp[1]["kind"] == "quality"
        assert rej[0]["reason"] == "trivia" and rej[0]["note"] == "lookup"


class _LiveServer:
    """Context manager: serve_quiz on an ephemeral port, in a thread."""

    def __init__(self, vault, resp_log, rej_log):
        self.server = serve_quiz.make_server(vault, 0, resp_log, rej_log)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()

    def get(self, path):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{self.port}{path}") as r:
                return r.status, json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read().decode("utf-8"))

    def post(self, path, payload):
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read().decode("utf-8"))


def test_second_server_on_same_port_raises_instead_of_shadow_binding():
    # Regression for the 54-zombie-servers incident (26/07/2026): on Windows,
    # SO_REUSEADDR let every new instance bind an already-served port, so the
    # port-busy branch never ran. A second bind must raise OSError.
    with tempfile.TemporaryDirectory() as d:
        vault, _ = _make_vault(d)
        s1 = serve_quiz.make_server(vault, 0, os.path.join(d, "r.jsonl"),
                                    os.path.join(d, "j.jsonl"))
        port = s1.server_address[1]
        try:
            try:
                s2 = serve_quiz.make_server(vault, port, os.path.join(d, "r.jsonl"),
                                            os.path.join(d, "j.jsonl"))
            except OSError:
                pass
            else:
                s2.server_close()
                raise AssertionError("second bind on a live port did not raise")
        finally:
            s1.server_close()


def test_open_target_builds_the_right_launch_uri():
    # 'obsidian' must go through obsidian://web-open (the Web Viewer address
    # bar treats a bare localhost URL as a search query), fully URL-encoded.
    assert serve_quiz.open_target("none", 8765) is None
    assert serve_quiz.open_target("browser", 8765) == "http://127.0.0.1:8765/"
    assert serve_quiz.open_target("obsidian", 8765) == \
        "obsidian://web-open?url=http%3A%2F%2F127.0.0.1%3A8765%2F"


def test_advanced_uri_target_builds_the_command_uri_without_shell_hazards():
    # Regression for the cmd.exe '&'-split (26/07/2026): the URI is assembled
    # in-process from separate flags, so the shell line never carries a '&'.
    assert serve_quiz.advanced_uri_target("webviewer:open", "Notes_phd") == \
        "obsidian://advanced-uri?vault=Notes_phd&commandid=webviewer%3Aopen"
    assert serve_quiz.advanced_uri_target("webviewer:open") == \
        "obsidian://advanced-uri?commandid=webviewer%3Aopen"


class _FakeRun:
    """Records subprocess.run calls instead of launching anything."""

    def __init__(self, exc=None):
        self.calls = []
        self.exc = exc

    def __call__(self, argv, **kwargs):
        self.calls.append((argv, kwargs))
        if self.exc is not None:
            raise self.exc
        return None


def test_darwin_launch_goes_through_open_argv_not_a_browser():
    # macOS: webbrowser.open() would route a non-http scheme via the default
    # *browser* (measured 26/07/2026: it worked, but activated Firefox and
    # took focus off the vault window). `open` hands it to LaunchServices.
    fake = _FakeRun()
    real = serve_quiz.subprocess.run
    serve_quiz.subprocess.run = fake
    try:
        serve_quiz._launch_darwin(
            serve_quiz.advanced_uri_target("webviewer:open", "Notes_phd"))
    finally:
        serve_quiz.subprocess.run = real

    assert len(fake.calls) == 1
    argv, kwargs = fake.calls[0]
    assert argv[0] == "open"
    assert argv[1] == "obsidian://advanced-uri?vault=Notes_phd&commandid=webviewer%3Aopen"
    # The '&' hazard is present in the URI, and argv form means nothing splits it.
    assert "&" in argv[1]
    assert kwargs.get("shell") in (None, False)
    assert isinstance(argv, list)


def test_darwin_launch_falls_back_to_webbrowser_when_open_fails():
    # A dead `open` must not leave the button silently doing nothing.
    fake = _FakeRun(exc=OSError("boom"))
    opened = []
    import webbrowser
    real_run, real_open = serve_quiz.subprocess.run, webbrowser.open
    serve_quiz.subprocess.run = fake
    webbrowser.open = lambda url, *a, **k: opened.append(url) or True
    try:
        serve_quiz._launch_darwin("obsidian://advanced-uri?commandid=webviewer%3Aopen")
    finally:
        serve_quiz.subprocess.run = real_run
        webbrowser.open = real_open

    assert len(fake.calls) == 1
    assert opened == ["obsidian://advanced-uri?commandid=webviewer%3Aopen"]


def test_launch_dispatches_per_platform():
    routed = []
    real_darwin = serve_quiz._launch_darwin
    serve_quiz._launch_darwin = lambda t: routed.append(("darwin", t))
    real_platform, real_osname = sys.platform, os.name
    try:
        # Only the darwin branch is new; nt must still reach os.startfile and
        # everything else must still reach webbrowser.
        sys.platform = "darwin"
        os.name = "posix"
        serve_quiz._launch("obsidian://x")
        assert routed == [("darwin", "obsidian://x")]

        import webbrowser
        opened = []
        real_open = webbrowser.open
        webbrowser.open = lambda url, *a, **k: opened.append(url) or True
        try:
            sys.platform = "linux"
            serve_quiz._launch("http://127.0.0.1:8765/")
        finally:
            webbrowser.open = real_open
        assert opened == ["http://127.0.0.1:8765/"]
        assert routed == [("darwin", "obsidian://x")]  # unchanged
    finally:
        sys.platform, os.name = real_platform, real_osname
        serve_quiz._launch_darwin = real_darwin


def test_http_round_trip():
    with tempfile.TemporaryDirectory() as d:
        vault, _ = _make_vault(d)
        resp_log = os.path.join(d, "responses.jsonl")
        rej_log = os.path.join(d, "rejections.jsonl")
        with _LiveServer(vault, resp_log, rej_log) as live:
            status, data = live.get("/banks")
            assert status == 200
            assert len(data["banks"]) == 1
            bank_meta = data["banks"][0]
            assert bank_meta["name"] == "Chapter 2"
            assert bank_meta["history"] is None  # nothing logged yet

            status, bank = live.get(f"/bank?id={bank_meta['id']}")
            assert status == 200 and len(bank["questions"]) == 2

            status, counts = live.post("/log", {"responses": [
                {"response": "accept", "stem": "Stem 1", "source_file": SOURCE,
                 "note": "", "correct": True},
                {"response": "reject", "reason": "extraction-artifact",
                 "stem": "Stem 2", "source_file": SOURCE,
                 "note": "sign lost", "correct": False},
            ]})
            assert status == 200
            assert counts == {"responses_logged": 2, "rejections_logged": 1}

            # History now reflects the session just logged.
            status, data = live.get("/banks")
            hist = data["banks"][0]["history"]
            assert hist is not None and hist["last_score_pct"] == 50

            # Invalid reason: 400, and nothing appended (all-or-nothing).
            before = os.path.getsize(resp_log)
            status, err = live.post("/log", {"responses": [
                {"response": "reject", "reason": "nope", "stem": "s",
                 "source_file": SOURCE}]})
            assert status == 400 and "reason" in err["error"]
            assert os.path.getsize(resp_log) == before

            # Unknown ids and paths refuse rather than guess.
            status, _ = live.get("/bank?id=99")
            assert status == 404
            status, _ = live.get("/definitely-not-a-route")
            assert status == 404


def _run():
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    failed = 0
    for t in tests:
        try:
            t()
            print(f"PASS {t.__name__}")
        except Exception as exc:  # noqa: BLE001
            failed += 1
            print(f"FAIL {t.__name__}: {exc}")
    print(f"\n{len(tests) - failed}/{len(tests)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(_run())
