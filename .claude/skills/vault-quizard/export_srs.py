#!/usr/bin/env python3
"""Export verified questions as Obsidian spaced-repetition cards.

Governed by `a - logistics/Quiz Standards.md` -> "Reviewing in Obsidian: spaced
repetition over the same verified questions" (26/07/2026) and the Phase 0 spike
recorded in `plans/2026-07-26-spike-results.md`. Reads one or more
`*.quiz-bank.json` question banks (the durable artifact `build_quiz.py`
writes) and writes one `<Chapter>.cards.md` per bank into the same `Quizzes/`
folder, in the dual format the spike verified: each card is simultaneously an
obsidian-spaced-repetition card (front block, `?` separator, back block; or a
one-line `::` card for True/False) and a Quiz Generator question ("Multiple
Choice:" / "True or False:" / "Select All That Apply:" prefixes).

This script never generates, rephrases, or completes anything -- no question
reaches a card without having passed the existing verification pipeline,
because the bank is the only input. Quiz Generator's own LLM half stays unused.

The merge, not the write, is the real job
-----------------------------------------

The Spaced Repetition plugin stores review state *inside the exported note*, as
an HTML comment after each card (`<!--SR:!2026-07-27,1,230-->`). Regenerating
the file naively would therefore destroy every card's review history. So the
exporter parses the existing file first and preserves, per card:

  - every `<!--SR:...-->` scheduling comment. The spike observed the plugin
    writing it either *after* the qid comment (multi-line cards) or *before*
    it (inline True/False cards), so both layouts are recognized, and each
    kind is re-emitted where the plugin itself put it: multi-line cards get
    back, qid, SR; inline cards get card-line, SR, qid.
  - every `%%qz ...%%` feedback marker (the Phase 3 harvest convention:
    `%%qz accept%%`, `%%qz notice: ...%%`, `%%qz reject:<reason> ...%%`).
    Markers are preserved verbatim whether or not they parse -- validating
    them is `harvest_feedback.py`'s job, not this script's.

Cards are re-matched across regenerations by a stable question ID: qid =
sha1(source_file + "\\n" + normalize_ws(stem))[:10], written into the note as
an invisible Obsidian comment (`%%qz:<qid>%%`). Derived, not assigned -- the
same question hashes to the same qid on both machines with no counter to sync.
Keyed on the stem *only*, deliberately not the options: improving a distractor
is the feedback loop working and must not cost a card its review history,
whereas changing what is being asked genuinely is a new card. A qid present in
the existing file but absent from the new export (a rewritten stem, or a
question newly excluded by the gate) is REPORTED with whatever state it
carried, never silently dropped -- losing a schedule should be chosen, not
discovered. (A stemless question falls back to its title as the qid key --
the only text it has.)

The export gate is stricter than the quiz's
-------------------------------------------

A wrong question shown once in a quiz is a bad half-hour; a wrong question on
a spaced schedule is a wrong fact deliberately drilled in over months. So
where `build_quiz.py` ships flagged questions for adjudication at quiz time,
this exporter excludes by default any question carrying an unresolved `quote`
warning (possible fabrication -- including "no quote at all") or an `errata`
warning (drilling a known misprint is the worst possible outcome). The
`--include-flagged` escape hatch exists for questions adjudicated by hand.
`ocr-fallback` questions ARE exported: that flag means genuinely verified,
just against the tier-2 `.extract.tex`, and excluding them would punish the
fallback for working. Quality flags (length, misconception, bloom,
traceability) never block export -- they are notes to the question writer,
not doubts about the question's truth.

One structural rejection of its own: a True/False stem containing a literal
`::` cannot be exported, because the card is a one-line `::` card and the
plugin would split it at the first `::`. (The spike only cleared `::` inside
*multi-line* card blocks.) Such a question is skipped and reported --
escaping would mean silently altering verified text.

Scheduling itself is bought, never built: intervals, ease, due dates, FSRS
vs. SM-2 all belong to the Spaced Repetition plugin, and nothing here touches
them beyond preserving the plugin's own comments byte-for-byte.

Usage
-----

    python3 export_srs.py BANK.quiz-bank.json [BANK2 ...]
                          [--vault-root DIR] [--out PATH] [--deck TAG]
                          [--include-flagged] [--dry-run]

Output lands in `<book>/Quizzes/<Chapter>.cards.md` (reusing
`build_quiz.default_quiz_dir`, same folder as the bank's own `.quiz.md`);
`--out` overrides it and is only valid with a single bank. The deck tag is
derived from the source path (`#flashcards/<Book>/<Chapter>`) unless `--deck`
overrides it. `--dry-run` writes nothing and reports what would change --
recorded as a lesson from `build_quiz.py` not having one.

Exit status 0 whenever every bank exported (reports are not errors); non-zero
if a bank could not be read or its output could not be resolved.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import posixpath
import re
import sys
from dataclasses import dataclass, field
from typing import Optional

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from vaultutil import normalize_ws, resolve_vault_root  # noqa: E402
from build_quiz import default_quiz_dir  # noqa: E402  (read-only reuse, per plan)

BANK_SUFFIX = ".quiz-bank.json"
CARDS_SUFFIX = ".cards.md"

# The stable per-question ID comment: `%%qz:a1b2c3d4e5%%`. No space after
# `qz` -- feedback markers (`%%qz accept%%` etc.) have one, which is what
# keeps the two grammars from colliding on the same prefix.
QID_RE = re.compile(r"%%qz:([0-9a-f]{10})%%")
# The Spaced Repetition plugin's scheduling comment, preserved byte-for-byte.
SR_RE = re.compile(r"<!--SR:.*?-->")
# A feedback marker line (Phase 3 harvest convention). Deliberately loose:
# anything `%%qz <something>%%` is preserved even if the reason is invalid --
# the harvester validates, the exporter only refuses to lose it.
FEEDBACK_RE = re.compile(r"^\s*%%qz\s+\S.*%%\s*$")

# Warning kinds that block export by default (see the gate rationale above).
GATE_KINDS = {"quote", "errata"}

_LETTERS = "abcdefgh"
_BLOOM_LEVELS = ("recall", "apply", "analyse")


def make_qid(source_file: str, stem: str) -> str:
    """qid = sha1(source_file + "\\n" + normalize_ws(stem))[:10]."""
    key = f"{source_file}\n{normalize_ws(stem)}"
    return hashlib.sha1(key.encode("utf-8")).hexdigest()[:10]


def _sanitize_tag_part(s: str) -> str:
    """A path component usable inside an Obsidian tag: alnum runs joined by -."""
    return re.sub(r"[^A-Za-z0-9]+", "-", s).strip("-") or "untitled"


def derive_deck_tag(source_file: str, chapter_name: str) -> str:
    """`#flashcards/<Book>/<Chapter>` from the source path.

    The book folder is the parent of the Quizzes/ folder default_quiz_dir
    derives, so both outputs stay anchored to the same place by construction.
    """
    book = posixpath.basename(posixpath.dirname(default_quiz_dir(source_file)))
    return f"#flashcards/{_sanitize_tag_part(book)}/{_sanitize_tag_part(chapter_name)}"


# --------------------------------------------------------------------------- #
# Parsing the existing cards file (the preserve half of the merge)
# --------------------------------------------------------------------------- #

@dataclass
class Preserved:
    sr: list[str] = field(default_factory=list)       # scheduling comments, verbatim
    markers: list[str] = field(default_factory=list)  # feedback marker lines, verbatim


def parse_existing_cards(text: str) -> dict[str, Preserved]:
    """Extract per-qid review state from an existing `.cards.md`.

    Blocks are separated by blank lines (the shape this exporter writes). A
    block holding a qid comment owns every SR comment found anywhere in the
    block -- before or after the qid line, or trailing on a card line -- which
    is what makes both plugin orderings observed in the spike safe. A block
    with feedback markers but no qid (a marker the user typed after a stray
    blank line) attaches to the nearest preceding card.
    """
    preserved: dict[str, Preserved] = {}
    prev_qid: Optional[str] = None
    for block in re.split(r"\n\s*\n", text):
        lines = block.splitlines()
        qids = QID_RE.findall(block)
        sr = SR_RE.findall(block)
        markers = [ln.strip() for ln in lines if FEEDBACK_RE.match(ln)]
        if qids:
            # One card per block is what we write; if a hand-edit merged two,
            # everything in the block re-attaches to the first qid rather than
            # being guessed apart (the second card's text is regenerated
            # anyway, and nothing is lost -- just possibly co-located).
            entry = preserved.setdefault(qids[0], Preserved())
            entry.sr.extend(sr)
            entry.markers.extend(markers)
            prev_qid = qids[0]
        elif markers and prev_qid is not None:
            preserved[prev_qid].markers.extend(markers)
    return preserved


# --------------------------------------------------------------------------- #
# Rendering one card (the regenerate half of the merge)
# --------------------------------------------------------------------------- #

def _audit_bits(q: dict) -> list[str]:
    """location and verbatim quote -- the audit handle, same as everywhere else."""
    bits = []
    if q.get("location"):
        bits.append(q["location"])
    if q.get("quote"):
        bits.append(f'"{q["quote"]}"')
    return bits


def render_card(q: dict, qid: str, preserved: Preserved) -> list[str]:
    """One card in the dual format, with preserved state re-attached.

    Multi-line cards (mc / multi) re-emit SR comments where the spike saw the
    plugin put them: after the qid line. The inline True/False card gets them
    between the card line and the qid line, again matching the plugin's own
    observed placement, so a merge round-trip reproduces what the plugin
    would have written itself.
    """
    kind = q.get("kind")
    stem = (q.get("stem") or "").strip() or (q.get("title") or "").strip()
    options = q.get("options") or []
    correct = q.get("correct_indices") or []
    lines: list[str] = []

    if kind == "tf":
        answer = options[correct[0]] if options and correct else "True"
        lines.append(f"True or False: {normalize_ws(stem)} :: {answer}")
        lines.extend(preserved.sr)
        lines.append(f"%%qz:{qid}%%")
        bits = _audit_bits(q)
        if q.get("bloom") in _BLOOM_LEVELS:
            bits.append(f"bloom: {q['bloom']}")
        if bits:
            # An inline card has no back block to carry the audit handle, so
            # it rides in an invisible comment instead of being dropped.
            lines.append(f"%%src: {' · '.join(bits)}%%")
        lines.extend(preserved.markers)
        return lines

    prefix = "Select All That Apply:" if kind == "multi" else "Multiple Choice:"
    stem_lines = stem.splitlines() or [""]
    lines.append(f"{prefix} {stem_lines[0]}")
    lines.extend(stem_lines[1:])
    for letter, opt in zip(_LETTERS, options):
        lines.append(f"{letter}) {opt}")
    lines.append("?")
    for idx in correct:
        lines.append(f"{_LETTERS[idx]}) {options[idx]}")
    misconceptions = [m for m in (q.get("distractor_misconceptions") or []) if m]
    if misconceptions:
        # The bank does not record which permuted option each rationale
        # belongs to (that mapping lives only in the draft), so they are
        # listed unattributed -- still the "why the wrong ones are wrong"
        # payload the back exists to carry.
        lines.append(f"Distractor misconceptions: {' · '.join(misconceptions)}")
    bits = _audit_bits(q)
    if bits:
        lines.append(" · ".join(bits))
    if q.get("bloom") in _BLOOM_LEVELS:
        lines.append(f"#bloom/{q['bloom']}")
    lines.append(f"%%qz:{qid}%%")
    lines.extend(preserved.sr)
    lines.extend(preserved.markers)
    return lines


# --------------------------------------------------------------------------- #
# Exporting one bank
# --------------------------------------------------------------------------- #

@dataclass
class ExportResult:
    text: str = ""
    card_count: int = 0
    # (qnum, stem, [warning kinds]) excluded by the gate.
    excluded: list[tuple[int, str, list[str]]] = field(default_factory=list)
    # (qnum, stem, reason) structurally unexportable (:: in a TF stem, no stem).
    skipped: list[tuple[int, str, str]] = field(default_factory=list)
    # (qid, Preserved) present in the old file but not in this export.
    vanished: list[tuple[str, Preserved]] = field(default_factory=list)


def export_bank(
    bank: dict,
    chapter_name: str,
    existing_text: Optional[str] = None,
    include_flagged: bool = False,
    deck_tag: Optional[str] = None,
) -> ExportResult:
    """Build the full `.cards.md` text for one bank, merging existing state."""
    source_file = bank.get("source_file")
    if not source_file:
        raise ValueError("bank has no source_file; cannot derive qids or a deck")

    preserved = parse_existing_cards(existing_text) if existing_text else {}
    result = ExportResult()

    out: list[str] = []
    out.append("---")
    out.append(f"source_file: {source_file}")
    out.append("---")
    out.append("%%Generated by export_srs.py from the chapter's quiz bank. Card "
               "text is regenerated on every export -- edit the draft, not this "
               "file. Scheduling comments and feedback markers are preserved.%%")
    out.append("")
    out.append(deck_tag or derive_deck_tag(source_file, chapter_name))

    exported_qids: set[str] = set()
    for q in bank.get("questions", []):
        qnum = q.get("number", 0)
        stem = (q.get("stem") or "").strip() or (q.get("title") or "").strip()
        if not stem:
            result.skipped.append((qnum, "", "no stem or title -- cannot derive a stable qid"))
            continue

        gate_hits = sorted({w.get("kind") for w in q.get("warnings", [])} & GATE_KINDS)
        if gate_hits and not include_flagged:
            result.excluded.append((qnum, stem, gate_hits))
            continue

        if q.get("kind") == "tf" and "::" in stem:
            result.skipped.append((qnum, stem,
                "True/False stem contains a literal '::' -- an inline card "
                "would split there; rephrase the stem or drop the question"))
            continue

        qid = make_qid(source_file, stem)
        if qid in exported_qids:
            result.skipped.append((qnum, stem, f"duplicate qid {qid} (same stem twice in this bank)"))
            continue
        exported_qids.add(qid)

        out.append("")
        out.extend(render_card(q, qid, preserved.get(qid, Preserved())))
        result.card_count += 1

    for qid, state in preserved.items():
        if qid not in exported_qids and (state.sr or state.markers):
            result.vanished.append((qid, state))

    result.text = "\n".join(out).rstrip() + "\n"
    return result


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #

def _chapter_name(bank_path: str) -> str:
    base = os.path.basename(bank_path)
    if base.endswith(BANK_SUFFIX):
        return base[: -len(BANK_SUFFIX)]
    return os.path.splitext(base)[0]


def _default_out_path(bank_path: str, source_file: str, vault_root: Optional[str]) -> str:
    """`<book>/Quizzes/<Chapter>.cards.md` under the vault, else beside the bank."""
    name = _chapter_name(bank_path) + CARDS_SUFFIX
    if vault_root:
        return os.path.join(vault_root, default_quiz_dir(source_file), name)
    return os.path.join(os.path.dirname(os.path.abspath(bank_path)), name)


def _report(result: ExportResult, out_path: str, existing_text: Optional[str], dry_run: bool) -> None:
    verb = "would write" if dry_run else "wrote"
    if existing_text is None:
        status = "new file"
    elif existing_text == result.text:
        status = "unchanged"
    else:
        status = "updated"
    print(f"{verb} {out_path} ({result.card_count} cards, {status})", file=sys.stderr)
    for qnum, stem, kinds in result.excluded:
        print(f"  excluded Q{qnum} [{', '.join(kinds)}]: {stem[:60]} -- "
              f"unresolved flag; adjudicate it, or export with --include-flagged",
              file=sys.stderr)
    for qnum, stem, reason in result.skipped:
        print(f"  skipped Q{qnum}: {reason} ({stem[:60]})", file=sys.stderr)
    for qid, state in result.vanished:
        print(f"  VANISHED qid {qid}: had review state but no matching question "
              f"in this export (stem rewritten, or newly excluded). Its state "
              f"is dropped from the file -- shown here so it is lost loudly:",
              file=sys.stderr)
        for s in state.sr:
            print(f"    {s}", file=sys.stderr)
        for m in state.markers:
            print(f"    {m}", file=sys.stderr)


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("banks", nargs="+", help="one or more *.quiz-bank.json files")
    parser.add_argument("--vault-root", default=None,
                        help="vault root for output placement (default: discover the "
                             ".obsidian marker above the bank, or $NOTES_PHD_VAULT)")
    parser.add_argument("--out", default=None,
                        help="explicit output path (single bank only)")
    parser.add_argument("--deck", default=None,
                        help="override the derived #flashcards/... deck tag")
    parser.add_argument("--include-flagged", action="store_true",
                        help="also export questions carrying quote/errata warnings")
    parser.add_argument("--dry-run", action="store_true",
                        help="write nothing; report what would change")
    args = parser.parse_args(argv)

    if args.out and len(args.banks) > 1:
        print("error: --out only makes sense with a single bank.", file=sys.stderr)
        return 1

    rc = 0
    for bank_path in args.banks:
        try:
            with open(bank_path, encoding="utf-8") as fh:
                bank = json.load(fh)
        except (OSError, json.JSONDecodeError) as exc:
            print(f"error: could not read {bank_path}: {exc}", file=sys.stderr)
            rc = 1
            continue

        if not bank.get("source_file"):
            print(f"error: {bank_path} has no source_file -- cannot derive qids; "
                  f"skipping.", file=sys.stderr)
            rc = 1
            continue

        vault_root = resolve_vault_root(args.vault_root,
                                        os.path.dirname(os.path.abspath(bank_path)))
        out_path = args.out or _default_out_path(bank_path, bank["source_file"], vault_root)

        existing_text: Optional[str] = None
        if os.path.exists(out_path):
            with open(out_path, encoding="utf-8") as fh:
                existing_text = fh.read()

        result = export_bank(
            bank,
            chapter_name=_chapter_name(bank_path),
            existing_text=existing_text,
            include_flagged=args.include_flagged,
            deck_tag=args.deck,
        )

        _report(result, out_path, existing_text, args.dry_run)
        if not args.dry_run:
            os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
            with open(out_path, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(result.text)
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
