#!/usr/bin/env python3
"""Harvest in-Obsidian question feedback into the existing quizard logs.

Governed by `a - logistics/Quiz Standards.md` -> "Reviewing in Obsidian: spaced
repetition over the same verified questions" (26/07/2026) and "The feedback
loop". Neither review plugin captures criticism -- no reject button, no
free-text box -- and the feedback loop is the primary safeguard of the whole
pipeline, so criticism is typed directly into the exported `*.cards.md` while
reviewing, as inline Obsidian comments, and this script carries it into the
same logs the HTML quiz builder already writes. No new taxonomy, no second
log: `distill_rejections.py` and `rejection-patterns.md` keep working
untouched.

Marker syntax (typed under the card being criticized; no qid needed -- the
harvester resolves it from the card the marker sits under):

    %%qz reject:extraction-artifact the exponent lost its minus sign%%
    %%qz notice: awkward phrasing but the question still works%%
    %%qz accept%%

  - `reject:<reason>` -> `logs/rejections.jsonl`, the reason validated against
    `reject.py`'s four kinds by calling its own `make_entry` (reusing the
    validation rather than duplicating the list).
  - `accept` / `notice` -> `logs/responses.jsonl`, in the shape the HTML quiz
    builder writes (`correct` is null -- SR grading is self-graded and the
    plugin does not expose it; the response and note are the payload here).
  - An unknown verb, an invalid reason, or a marker with no resolvable
    preceding card is reported to stderr and skipped, never guessed at.

Idempotence is by content, not by mutating the vault. This script NEVER
rewrites a cards file to mark feedback as consumed -- too easy to clobber a
file open in Obsidian, and it would fight the auto-commit plugin. Markers stay
in the note permanently (past criticism visibly beside the card it criticized,
which is a feature), and re-running the harvester dedupes against what is
already in the log: an entry with the same response/reason, source file, stem,
and note as an existing one is skipped. Editing a marker's note is new
feedback and logs a new entry, which is the correct reading of an edit.

Usage
-----

    python3 harvest_feedback.py CARDS.cards.md [CARDS2 ...]
                                [--rejections-log PATH] [--responses-log PATH]

Exit status 0 when every file was scanned (skipped markers are reports, not
errors); non-zero if a cards file could not be read at all.
"""
from __future__ import annotations

import argparse
import datetime as _dt
import json
import os
import re
import sys
from dataclasses import dataclass
from typing import Optional

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from vaultutil import normalize_ws  # noqa: E402
import reject  # noqa: E402  (read-only reuse: make_entry validates the reason)

RESPONSES_LOG = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                             "logs", "responses.jsonl")

QID_RE = re.compile(r"%%qz:([0-9a-f]{10})%%")
MARKER_RE = re.compile(r"^\s*%%qz\s+(.+?)%%\s*$")
# The three card front shapes export_srs.py writes. A True/False front carries
# its stem and answer on the same line; the multi-line fronts run until the
# first lettered option.
_TF_FRONT_RE = re.compile(r"^True or False:\s*(.*?)\s*::")
_BLOCK_FRONT_RE = re.compile(r"^(Multiple Choice|Select All That Apply):\s*(.*)$")
_OPTION_LINE_RE = re.compile(r"^[a-h]\)\s")


@dataclass
class Card:
    stem: str
    qid: Optional[str] = None
    markers: list[str] = None  # raw marker bodies, in file order

    def __post_init__(self):
        if self.markers is None:
            self.markers = []


def parse_cards_file(text: str) -> tuple[Optional[str], list[Card], list[str]]:
    """Split a cards file into cards, each with its stem, qid, and markers.

    Returns (source_file, cards, orphan_marker_bodies). A card runs from its
    front line to the next front line, so a marker is attributed to the card
    it physically sits under -- even one typed between the card text and the
    qid comment. Markers before the first card have no card to belong to and
    come back as orphans for the caller to report.
    """
    source_file: Optional[str] = None
    cards: list[Card] = []
    orphans: list[str] = []
    stem_lines: Optional[list[str]] = None  # collecting a multi-line front

    for line in text.splitlines():
        if source_file is None and line.startswith("source_file:"):
            source_file = line.split(":", 1)[1].strip()
            continue

        tf = _TF_FRONT_RE.match(line)
        if tf:
            cards.append(Card(stem=tf.group(1).strip()))
            stem_lines = None
            continue

        block = _BLOCK_FRONT_RE.match(line)
        if block:
            cards.append(Card(stem=""))
            stem_lines = [block.group(2).strip()]
            continue

        if stem_lines is not None:
            # Inside a multi-line front: the stem continues until options start.
            if _OPTION_LINE_RE.match(line) or line.strip() == "?":
                cards[-1].stem = "\n".join(stem_lines).strip()
                stem_lines = None
            else:
                stem_lines.append(line)
                continue

        qid_m = QID_RE.search(line)
        if qid_m and cards:
            cards[-1].qid = qid_m.group(1)
            continue

        marker_m = MARKER_RE.match(line)
        if marker_m:
            body = marker_m.group(1).strip()
            if cards:
                cards[-1].markers.append(body)
            else:
                orphans.append(body)

    # A malformed file could end mid-front; close it so the stem isn't lost.
    if stem_lines is not None and cards:
        cards[-1].stem = "\n".join(stem_lines).strip()

    return source_file, cards, orphans


@dataclass
class ParsedMarker:
    verb: str                     # "accept" | "notice" | "reject"
    reason: Optional[str] = None  # reject only
    note: str = ""


def parse_marker(body: str) -> ParsedMarker:
    """Parse one marker body; raises ValueError on anything it cannot read.

    "Skipped, not guessed at": an unknown verb or a missing reject reason is
    an error for the caller to report, never coerced into the nearest valid
    marker.
    """
    m = re.match(r"^(accept|notice|reject)\b(.*)$", body, re.IGNORECASE)
    if not m:
        raise ValueError(f"unknown marker verb in %%qz {body}%%")
    verb, rest = m.group(1).lower(), m.group(2).strip()

    if verb == "reject":
        rm = re.match(r"^:\s*(\S+)\s*(.*)$", rest)
        if not rm:
            raise ValueError(
                f"reject marker needs a reason: %%qz reject:<reason> note%% (got %%qz {body}%%)")
        return ParsedMarker(verb="reject", reason=rm.group(1), note=rm.group(2).strip())

    # accept / notice: optional note after an optional colon.
    note = rest[1:].strip() if rest.startswith(":") else rest
    return ParsedMarker(verb=verb, note=note)


# --------------------------------------------------------------------------- #
# Dedupe: identity is content, the vault note is never rewritten
# --------------------------------------------------------------------------- #

def _rejection_identity(entry: dict) -> tuple:
    return ("reject", entry.get("reason"), entry.get("source_file"),
            normalize_ws(entry.get("stem", "")), normalize_ws(entry.get("note", "")))


def _response_identity(entry: dict) -> tuple:
    return ("response", entry.get("response"), entry.get("source_file"),
            normalize_ws(entry.get("stem", "")), normalize_ws(entry.get("note", "")))


def _load_identities(log_path: str, identity_fn) -> set[tuple]:
    seen: set[tuple] = set()
    if not os.path.exists(log_path):
        return seen
    with open(log_path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                seen.add(identity_fn(json.loads(line)))
            except json.JSONDecodeError:
                continue  # a malformed old line can't collide with new entries
    return seen


def make_response_entry(response: str, source_file: str, stem: str, note: str,
                        timestamp: Optional[str] = None) -> dict:
    """An accept/notice entry in the shape the HTML quiz builder writes."""
    return {
        "timestamp": timestamp or _dt.datetime.now().isoformat(timespec="seconds"),
        "response": response,
        "reason": None,
        "kind": None,
        "source_file": source_file,
        "stem": stem,
        "note": note,
        "correct": None,  # self-graded SR review; correctness is not observable here
    }


# --------------------------------------------------------------------------- #
# Harvesting one file
# --------------------------------------------------------------------------- #

@dataclass
class HarvestStats:
    logged_rejections: int = 0
    logged_responses: int = 0
    duplicates: int = 0
    skipped: list[str] = None  # human-readable skip reports

    def __post_init__(self):
        if self.skipped is None:
            self.skipped = []


def harvest_file(text: str, rejections_log: str, responses_log: str) -> HarvestStats:
    stats = HarvestStats()
    source_file, cards, orphans = parse_cards_file(text)

    for body in orphans:
        stats.skipped.append(f"marker %%qz {body}%% has no preceding card -- skipped")

    if source_file is None and any(c.markers for c in cards):
        stats.skipped.append("cards file has no source_file frontmatter -- "
                             "cannot attribute feedback; nothing logged")
        return stats

    seen_rej = _load_identities(rejections_log, _rejection_identity)
    seen_resp = _load_identities(responses_log, _response_identity)

    for card in cards:
        for body in card.markers:
            try:
                parsed = parse_marker(body)
            except ValueError as exc:
                stats.skipped.append(str(exc))
                continue

            if not card.stem:
                stats.skipped.append(
                    f"marker %%qz {body}%% sits under a card with no readable stem -- skipped")
                continue

            if parsed.verb == "reject":
                try:
                    entry = reject.make_entry(parsed.reason, source_file, card.stem,
                                              note=parsed.note)
                except ValueError as exc:
                    stats.skipped.append(f"%%qz {body}%%: {exc}")
                    continue
                identity = _rejection_identity(entry)
                if identity in seen_rej:
                    stats.duplicates += 1
                    continue
                reject.append_entry(entry, rejections_log)
                seen_rej.add(identity)
                stats.logged_rejections += 1
            else:
                entry = make_response_entry(parsed.verb, source_file, card.stem, parsed.note)
                identity = _response_identity(entry)
                if identity in seen_resp:
                    stats.duplicates += 1
                    continue
                reject.append_entry(entry, responses_log)  # same append-JSONL mechanics
                seen_resp.add(identity)
                stats.logged_responses += 1

    return stats


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #

def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("cards", nargs="+", help="one or more exported *.cards.md files")
    parser.add_argument("--rejections-log", default=None,
                        help="override the rejections log (default: reject.py's)")
    parser.add_argument("--responses-log", default=None,
                        help="override the responses log (default: logs/responses.jsonl)")
    args = parser.parse_args(argv)

    rejections_log = args.rejections_log or reject.DEFAULT_LOG
    responses_log = args.responses_log or RESPONSES_LOG

    rc = 0
    for path in args.cards:
        try:
            with open(path, encoding="utf-8") as fh:
                text = fh.read()
        except OSError as exc:
            print(f"error: could not read {path}: {exc}", file=sys.stderr)
            rc = 1
            continue
        stats = harvest_file(text, rejections_log, responses_log)
        print(f"{path}: {stats.logged_rejections} rejection(s), "
              f"{stats.logged_responses} response(s) logged, "
              f"{stats.duplicates} already-known skipped", file=sys.stderr)
        for msg in stats.skipped:
            print(f"  {msg}", file=sys.stderr)
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
