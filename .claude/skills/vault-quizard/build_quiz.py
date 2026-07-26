#!/usr/bin/env python3
"""Build a takeable quiz from a markdown draft.

Governed by `a - logistics/Quiz Standards.md` in the vault (the "Item quality"
section). This script does the two mechanical jobs that section assigns to the
build step, and nothing else:

  1. Position clustering. It does NOT randomize option order. It permutes each
     question's options onto a *balanced* answer key, so the correct answers
     land as close to equally across A/B/C/D as the arithmetic allows over the
     whole quiz. Randomization clumps often enough that a run of three B's
     teaches you to guess B; a balanced key cannot be gamed that way because no
     position is over-represented.

  2. Longest-answer bias. The real fix for that tell is a *generation* rule
     (every distractor a specific claim a half-understanding reader would
     believe), enforced when the questions are written, not here. This script
     only runs the cheap backstop the standard describes: flag any question
     whose correct option is much longer than the mean of the other options, so
     you can go rewrite the distractors. A flag is a warning, never a build
     failure -- consistent with the standard's rule that a check you disable is
     worth nothing.

A draft is scoped to one chapter (`a - logistics/Quiz Standards.md` ->
"Scope: one chapter at a time" -- a quiz is assembled from chapters, never
generated per book). `source_file` should point at that chapter's frozen
`<name>.extract.txt` wherever one exists -- questions come from sources, not
from personal reading notes, because the trust is different: a `#needs-review`
note might be wrong in a way a mechanically frozen extract cannot be. A
markdown note remains an architecturally valid `source_file` (the verbatim
check works identically against either), but only one that is not itself
`#needs-review` -- generating off an unchecked draft tests the reading against
the draft, not against the book.

The build runs the standard's core check: a literal substring match of each
`source_quote` against the contents of its `source_file`, raising a per-question
warning on a miss (never a build failure -- the question still ships, flagged,
carrying its location so it can be adjudicated by hand at quiz time). The match
is literal up to whitespace, so a quote that wraps across a line in the source
still matches. Per the standard, a mismatch increasingly often means "check the
extraction" rather than "the model lied," since poppler's glyph-repair fallback
byte is not one-to-one (see `a - logistics/Source Note Types.md`) -- read a
quote-match warning as an extraction-artifact candidate first, fabrication
second. On a chapter whose collision rate crossed the tier-2 OCR fallback
threshold (`a - logistics/Quiz Standards.md`, "Tier-2 OCR fallback for
high-collision chapters"), a primary miss also gets checked against a sibling
`<chapter>.extract.tex` before being called a miss; a hit there ships with a
separate, non-integrity `ocr-fallback` flag rather than a `quote` warning.

Two durable outputs come out of a build: a human-readable `*.quiz.md` for
at-a-glance review, and a `*.quiz-bank.json` question bank -- the artifact the
standard says is durable across a book, since "any individual quiz is just a
view over it." An HTML quiz builder (or a future multi-chapter assembler) reads
the bank, never the draft; combining chapters is concatenating their banks, no
chapter's source ever reloaded.

One rule that binds the *generating* step, not this build script, but belongs on
record here: **never generate a question from compressed text.** A
`source_quote` lifted from a compressed rendering of the chapter is a quote of
the compression, not of the source -- pull the exact span from the uncompressed
extract at the moment of writing the quote, every time.

Draft format (`*.quiz-draft.md`)
--------------------------------

    ---
    source_file: Information Theory/Derivations/Kraft's inequality.md
    ---

    ## Q1  (optional title after the number)
    Stem text, which may span
    several lines until the first option.

    - [x] The correct option (exactly one per question).
    - [ ] A specific claim a half-understanding reader would believe. {misconception: sign error}
    - [ ] Another believable misconception. {misconception: dropped factor of 2}
    - [ ] A third. {misconception: theorem-vs-analogy confusion}

    quote: a verbatim span copied from source_file
    location: p. 12, ch. 3
    bloom: apply

    ## Q2 ...

`- [x]` marks the correct option; `- [ ]` marks a distractor (Obsidian's
checkbox syntax, so a draft still renders sanely in the vault). Everything after
the number on the `##` line is an optional human title. `quote:` and `location:`
are per the standard's traceability requirement; a missing one warns rather than
fails, so the build always runs. A trailing `{misconception: ...}` tag on an
mc/multi distractor names the specific wrong turn it represents (True/False has
no distractors, so it's exempt); `bloom:` tags the question recall/apply/analyse.
Both are per Quiz Standards.md, "Tightening item quality" (24/07/2026) -- missing
either warns, same as a missing quote or location, never fails the build.

Three question kinds, inferred from the options (no marker needed, though a
`*(True/False)*` / `*(select one or more)*` marker in the stem is tolerated and
stripped):

  - single-correct MC: one `[x]`, two or more options -- options are permuted
    onto the balanced key and the length backstop applies.
  - True/False: exactly two options, literally `True` and `False`, one `[x]`.
    Truth is fixed by the statement, so the options are never permuted or
    balanced and the length backstop is skipped; they render without letters.
  - multi-select: two or more `[x]` plus at least one distractor. Options are
    permuted (not balanced -- there is no single correct position) and the key
    lists every correct letter.

Usage
-----

    python3 build_quiz.py DRAFT.quiz-draft.md [-o OUT.quiz.md] [--vault-root DIR]
                          [--seed N] [--length-factor 1.5] [--length-min-gap 12]

The vault root (for resolving `source_file` during quote verification) is found
from `--vault-root`, else `$NOTES_PHD_VAULT`, else the `.obsidian` marker above
the draft. If none is found, quote verification is skipped with a note.

Exit status is 0 whenever a quiz was produced, even with length flags: flags are
review notes, not errors. A non-zero exit means the draft could not be parsed
into a quiz at all (e.g. a question with no correct option).
"""
from __future__ import annotations

import argparse
import datetime as _dt
import json
import os
import posixpath
import random
import re
import sys
from dataclasses import dataclass, field
from typing import Optional

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from vaultutil import normalize_ws, resolve_vault_root  # noqa: E402

# Position labels. Five is already more options than any sane multiple-choice
# item; the balanced key generalises to any arity, this just names them.
LABELS = ["A", "B", "C", "D", "E", "F"]

# Question kinds. `mc` is single-correct multiple choice; `tf` is a True/False
# item (options are literally True and False); `multi` is select-one-or-more.
KIND_MC = "mc"
KIND_TF = "tf"
KIND_MULTI = "multi"

_OPTION_RE = re.compile(r"^\s*[-*]\s*\[( |x|X)\]\s?(.*)$")
_HEADING_RE = re.compile(r"^##\s+(.*)$")
_META_RE = re.compile(r"^(quote|location|bloom)\s*:\s*(.*)$", re.IGNORECASE)
# Cosmetic markers carried over from the ITFNS bank; stripped from the stem since
# the kind is inferred from the options, not the marker.
_TF_MARKER_RE = re.compile(r"\s*\*?\(?\s*true\s*/\s*false\s*\)?\*?", re.I)
_MULTI_MARKER_RE = re.compile(r"\s*\*?\(?\s*select (?:one or more|all that apply)\s*\)?\*?", re.I)
# Trailing tag on a distractor line naming the misconception it represents --
# see Quiz Standards.md, "Tightening item quality" (24/07/2026). Stripped from
# the option text and carried separately, same move as the TF/multi markers.
_MISCONCEPTION_RE = re.compile(r"\s*\{\s*misconception\s*:\s*(.*?)\s*\}\s*$", re.I)
BLOOM_LEVELS = ("recall", "apply", "analyse")
# Page references inside a book errors.md errata list, or inside a question's
# own `location:` field -- "p. 91", "p.203" etc. Deliberately simple (no
# range/section parsing): a false negative here just means the errata check
# stays silent, which is the same "flag, don't guess" bias as its neighbors.
_PAGE_RE = re.compile(r"\bp\.\s*(\d+)", re.I)


@dataclass
class Question:
    title: str
    stem: str
    correct: list[str]  # one entry for mc/tf, two or more for multi-select
    distractors: list[str]
    kind: str = KIND_MC
    quote: Optional[str] = None
    location: Optional[str] = None
    bloom: Optional[str] = None
    # Parallel to `distractors`: the {misconception: ...} tag for each one, or
    # None where the tag is missing. Always the same length as `distractors`.
    distractor_misconceptions: list[Optional[str]] = field(default_factory=list)
    # Filled in by build(): the fully ordered option list, and the 0-based
    # positions of the correct option(s) within it.
    correct_indices: list[int] = field(default_factory=list)
    options: list[str] = field(default_factory=list)

    @property
    def n_options(self) -> int:
        return len(self.correct) + len(self.distractors)


@dataclass
class Draft:
    source_file: Optional[str]
    questions: list[Question]


@dataclass
class Warning:
    qnum: int
    kind: str  # "length" | "quote" | "traceability" | "ocr-fallback"
    message: str

    def __str__(self) -> str:
        return f"Q{self.qnum}: {self.message}"


# --------------------------------------------------------------------------- #
# Parsing
# --------------------------------------------------------------------------- #

def _parse_frontmatter(text: str) -> tuple[dict[str, str], str]:
    """Split a leading `--- ... ---` block off the top of the draft.

    Minimal on purpose: values here are plain strings (a vault path), so pulling
    in a YAML dependency would be more machinery than the job needs.
    """
    if not text.startswith("---"):
        return {}, text
    lines = text.splitlines()
    # lines[0] is the opening '---'; find the closing one.
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            meta: dict[str, str] = {}
            for raw in lines[1:i]:
                if ":" in raw:
                    key, val = raw.split(":", 1)
                    meta[key.strip()] = val.strip()
            return meta, "\n".join(lines[i + 1:])
    return {}, text


def parse_draft(text: str) -> Draft:
    meta, body = _parse_frontmatter(text)
    source_file = meta.get("source_file")

    questions: list[Question] = []
    # Each question runs from one `## ` heading to the next.
    blocks: list[list[str]] = []
    current: Optional[list[str]] = None
    for line in body.splitlines():
        if _HEADING_RE.match(line):
            if current is not None:
                blocks.append(current)
            current = [line]
        elif current is not None:
            current.append(line)
    if current is not None:
        blocks.append(current)

    for block in blocks:
        questions.append(_parse_block(block))
    return Draft(source_file=source_file, questions=questions)


def _strip_qnumber(title_line: str) -> str:
    # "Q1: foo" / "Q1 foo" / "1. foo" -> "foo"; a bare "Q1" -> "".
    return re.sub(r"^Q?\d+[\.:)]?\s*", "", title_line).strip()


def _strip_markers(text: str) -> str:
    text = _TF_MARKER_RE.sub("", text)
    text = _MULTI_MARKER_RE.sub("", text)
    return text.strip()


def _parse_block(block: list[str]) -> Question:
    heading = _HEADING_RE.match(block[0]).group(1).strip()
    title = _strip_markers(_strip_qnumber(heading))

    stem_lines: list[str] = []
    correct: list[str] = []
    distractors: list[str] = []
    distractor_misconceptions: list[Optional[str]] = []
    quote: Optional[str] = None
    location: Optional[str] = None
    bloom: Optional[str] = None
    seen_option = False

    for line in block[1:]:
        opt = _OPTION_RE.match(line)
        if opt:
            seen_option = True
            marker, body_text = opt.group(1), opt.group(2).strip()
            mis = _MISCONCEPTION_RE.search(body_text)
            misconception = mis.group(1).strip() or None if mis else None
            if mis:
                body_text = _MISCONCEPTION_RE.sub("", body_text).strip()
            if marker in ("x", "X"):
                correct.append(body_text)
            else:
                distractors.append(body_text)
                distractor_misconceptions.append(misconception)
            continue

        m = _META_RE.match(line.strip())
        if m:
            key, val = m.group(1).lower(), m.group(2).strip().strip('"“”')
            if key == "quote":
                quote = val or None
            elif key == "location":
                location = val or None
            else:  # bloom
                bloom = val.lower() or None
            continue

        # Prose before the first option is the stem; blank lines and stray text
        # after options are ignored.
        if not seen_option:
            stem_lines.append(line)

    stem = _strip_markers("\n".join(stem_lines).strip())

    if not correct:
        raise ValueError(f"Question {heading!r} has no [x] correct option.")

    all_options = correct + distractors
    is_true_false = (
        len(all_options) == 2
        and {opt.strip().lower() for opt in all_options} == {"true", "false"}
    )

    if is_true_false:
        if len(correct) != 1:
            raise ValueError(f"Question {heading!r} is True/False but marks both correct.")
        kind = KIND_TF
    elif len(correct) >= 2:
        if not distractors:
            raise ValueError(
                f"Question {heading!r} is multi-select but has no wrong option."
            )
        kind = KIND_MULTI
    else:
        if not distractors:
            raise ValueError(f"Question {heading!r} has no distractors.")
        kind = KIND_MC

    return Question(
        title=title,
        stem=stem,
        correct=correct,
        distractors=distractors,
        kind=kind,
        quote=quote,
        location=location,
        bloom=bloom,
        distractor_misconceptions=distractor_misconceptions,
    )


# --------------------------------------------------------------------------- #
# Balanced answer key
# --------------------------------------------------------------------------- #

def balanced_positions(count: int, arity: int, rng: random.Random) -> list[int]:
    """Return `count` correct-answer positions in [0, arity), balanced by count.

    Each position appears floor(count/arity) or ceil(count/arity) times -- the
    most even split possible -- and the *order* is then shuffled so the sequence
    itself carries no A,B,C,D,... pattern. Balanced counts are what stop the
    "always guess B" tell; the shuffle just keeps the key from being predictable
    question to question.
    """
    base = [i % arity for i in range(count)]
    rng.shuffle(base)
    return base


def build(
    draft: Draft,
    seed: Optional[int] = None,
    length_factor: float = 1.5,
    length_min_gap: int = 12,
    vault_root: Optional[str] = None,
) -> list[Warning]:
    """Place every question's options onto a balanced key and collect warnings.

    Questions are grouped by option count so a 3-option item and a 4-option item
    are each balanced within their own group (mixing arities would bias the key).
    The questions are mutated in place with `correct_index` and `options` set.

    Warnings come in these kinds -- `length` (longest-answer backstop), `quote`
    (the source_quote check -- only run when `vault_root` is given, since it must
    read the source file), `ocr-fallback` (quote verified against a tier-2
    fallback instead of the primary extract), `traceability` (missing
    location), `misconception` (an mc/multi distractor with no
    `{misconception: ...}` tag), `bloom` (missing or invalid `bloom:` level),
    `bloom-balance` (a whole-bank check, `qnum` 0, when every tagged question
    shares one Bloom level), and `errata` (location matches a page in the
    book's own `book errors.md`, only checked when one exists). None of them
    fail the build -- see Quiz Standards.md, "Tightening item quality"
    (24/07/2026), for why this stays a warning like everything else here.
    """
    rng = random.Random(seed)

    # Single-correct MC: group by arity and balance the correct position within
    # each group. Handled first and exactly as before, so a quiz with no tf/multi
    # items consumes the RNG identically to the single-kind builder.
    mc_by_arity: dict[int, list[int]] = {}
    for idx, q in enumerate(draft.questions):
        if q.kind == KIND_MC:
            mc_by_arity.setdefault(q.n_options, []).append(idx)

    for arity, idxs in mc_by_arity.items():
        positions = balanced_positions(len(idxs), arity, rng)
        for idx, pos in zip(idxs, positions):
            q = draft.questions[idx]
            distractors = list(q.distractors)
            rng.shuffle(distractors)
            options = list(distractors)
            options.insert(pos, q.correct[0])
            q.correct_indices = [pos]
            q.options = options

    for q in draft.questions:
        if q.kind == KIND_TF:
            # Truth is fixed by the statement, so there is nothing to permute or
            # balance: render True then False and record which is correct.
            q.options = ["True", "False"]
            q.correct_indices = [0 if q.correct[0].strip().lower() == "true" else 1]
        elif q.kind == KIND_MULTI:
            # No single correct position to balance; just permute all options so
            # the correct set is not always in the same slots.
            options = list(q.correct) + list(q.distractors)
            rng.shuffle(options)
            q.options = options
            q.correct_indices = sorted(options.index(c) for c in q.correct)

    errata_pages: set[int] = set()
    if vault_root is not None and draft.source_file:
        errata_pages = _load_errata_pages(vault_root, draft.source_file)

    warnings: list[Warning] = []
    for i, q in enumerate(draft.questions, start=1):
        # The longest-answer backstop only makes sense for a single correct
        # option compared against distractors -- skip tf (no distractors) and
        # multi (no single correct), matching the old builder.
        if q.kind == KIND_MC:
            flag = _length_flag(q, length_factor, length_min_gap)
            if flag is not None:
                warnings.append(Warning(i, "length", flag))

        if vault_root is not None:
            quote_miss, via_tier2 = _verify_quote(q, vault_root, draft.source_file)
            if quote_miss is not None:
                warnings.append(Warning(i, "quote", quote_miss))
            elif via_tier2:
                warnings.append(Warning(i, "ocr-fallback",
                    "source_quote verified against the tier-2 OCR fallback "
                    "(*.extract.tex), not the primary text layer -- the quote "
                    "is real, just audited against a second source; see Quiz "
                    "Standards.md, \"Tier-2 OCR fallback for high-collision "
                    "chapters.\""))

        if not q.location:
            warnings.append(Warning(i, "traceability", "no location — cannot trace back to the page."))

        if q.kind in (KIND_MC, KIND_MULTI):
            missing = sum(1 for m in q.distractor_misconceptions if not m)
            if missing:
                warnings.append(Warning(i, "misconception",
                    f"{missing} distractor(s) have no {{misconception: ...}} tag -- "
                    f"name the specific wrong turn each one represents (sign error, "
                    f"dropped factor, theorem-vs-analogy confusion, flipped limit/"
                    f"inequality direction)."))

        if not q.bloom:
            warnings.append(Warning(i, "bloom",
                "no bloom: level -- tag recall/apply/analyse so the bank doesn't "
                "drift to all-recall."))
        elif q.bloom not in BLOOM_LEVELS:
            warnings.append(Warning(i, "bloom",
                f"bloom: {q.bloom!r} is not one of {', '.join(BLOOM_LEVELS)}."))

        if errata_pages and q.location:
            hit = {p for p in _PAGE_RE.findall(q.location) if int(p) in errata_pages}
            if hit:
                warnings.append(Warning(i, "errata",
                    f"location matches a known erratum in book errors.md "
                    f"(p.{sorted(hit, key=int)[0]}) -- verify the question isn't "
                    f"testing the misprint, not the book."))

    tagged_levels = {q.bloom for q in draft.questions if q.bloom in BLOOM_LEVELS}
    if len(draft.questions) >= 2 and len(tagged_levels) == 1:
        (level,) = tagged_levels
        warnings.append(Warning(0, "bloom-balance",
            f"every tagged question in this bank is '{level}' -- balance the mix "
            f"(recall/apply/analyse) rather than defaulting to one level."))

    return warnings


def _tier2_fallback_path(source_file: str) -> Optional[str]:
    """Sibling tier-2 OCR fallback path for a frozen extract, or None.

    Per Quiz Standards.md, "Tier-2 OCR fallback for high-collision chapters"
    (24/07/2026): only `<chapter>.extract.txt` has a `<chapter>.extract.tex`
    sibling -- a markdown source_file (a reading note, not a frozen extract)
    has no such fallback, by design, since the fallback exists specifically
    for the frozen-artifact residue tier-1 repair can't reach.
    """
    if source_file.endswith(".extract.txt"):
        return source_file[: -len(".txt")] + ".tex"
    return None


def _read_tier2_fallback(path: str) -> Optional[str]:
    """Concatenate the RECOVERED_TEXT column of a `.extract.tex` fallback file.

    Format: `LINE_RANGE<TAB>PAGE<TAB>RECOVERED_TEXT` per entry, `#` comments
    and blank lines skipped -- see the frozen `Chapter 2.extract.tex` for a
    real example. Returns None if the file doesn't exist or can't be read; a
    missing fallback is not an error, most chapters don't have one.
    """
    try:
        with open(path, encoding="utf-8") as fh:
            lines = fh.readlines()
    except OSError:
        return None
    recovered: list[str] = []
    for raw in lines:
        line = raw.rstrip("\n")
        if not line or line.startswith("#"):
            continue
        parts = line.split("\t", 2)
        if len(parts) == 3:
            recovered.append(parts[2])
    return "\n".join(recovered)


def _verify_quote(
    q: Question, vault_root: str, source_file: Optional[str]
) -> tuple[Optional[str], bool]:
    """The standard's core check: does source_quote appear in source_file?

    Literal substring match, tolerant only of whitespace (line wrapping). A miss
    is returned as a warning message, never raised -- the question still ships,
    flagged, so it can be adjudicated by hand against the source at quiz time. A
    question that cannot be verified (no quote, unreadable source) is flagged
    too, rather than given the benefit of the doubt.

    Returns (warning_message, matched_via_tier2). On a primary miss, and only
    when source_file is a frozen extract with a sibling `.extract.tex`, the
    quote is also tried against that fallback (Quiz Standards.md, "Tier-2 OCR
    fallback for high-collision chapters") before being called a miss. A hit
    there still returns `(None, True)` -- not a failure, but worth surfacing
    as a distinct signal (build() turns it into an "ocr-fallback" warning)
    since the quote is verified against a second source, not the first.
    """
    if not q.quote:
        return "no source_quote — the question cannot be verified against the source.", False
    if not source_file:
        return "no source_file — cannot locate the source to verify the quote.", False
    path = os.path.join(vault_root, source_file)
    try:
        with open(path, encoding="utf-8") as fh:
            contents = fh.read()
    except OSError:
        return f'could not read source_file "{source_file}" to verify the quote.', False
    if normalize_ws(q.quote) in normalize_ws(contents):
        return None, False

    tier2_rel = _tier2_fallback_path(source_file)
    if tier2_rel:
        tier2_contents = _read_tier2_fallback(os.path.join(vault_root, tier2_rel))
        if tier2_contents and normalize_ws(q.quote) in normalize_ws(tier2_contents):
            return None, True

    return (
        f'source_quote not found in "{source_file}" — treat as possible '
        f"fabrication and verify by hand before trusting this question."
    ), False


def _length_flag(
    q: Question, factor: float, min_gap: int
) -> Optional[str]:
    """Backstop for longest-answer bias.

    Flags when the correct option is both `factor`x longer than the mean of the
    distractors AND longer by at least `min_gap` characters. The absolute gap
    keeps short options (where a 1.5x ratio is a handful of characters and means
    nothing) from tripping the flag.
    """
    correct_len = len(q.correct[0].strip())
    others = [len(d.strip()) for d in q.distractors]
    mean_others = sum(others) / len(others)
    if mean_others <= 0:
        return None
    if correct_len >= factor * mean_others and (correct_len - mean_others) >= min_gap:
        ratio = correct_len / mean_others
        return (
            f"correct option is {ratio:.1f}x the mean distractor length "
            f"({correct_len} vs {mean_others:.0f} chars) -- rewrite the "
            f"distractors as fuller, specific claims rather than padding this one."
        )
    return None


# --------------------------------------------------------------------------- #
# Rendering
# --------------------------------------------------------------------------- #

def _answer_label(q: Question) -> str:
    """The answer-key label(s): True/False text, one letter, or 'A and C'."""
    if q.kind == KIND_TF:
        return q.options[q.correct_indices[0]]
    labels = [LABELS[i] for i in q.correct_indices]
    return " and ".join(labels)


def render_markdown(draft: Draft, warnings: list["Warning"]) -> str:
    today = _dt.date.today().isoformat()
    out: list[str] = []

    out.append("---")
    if draft.source_file:
        out.append(f"source_file: {draft.source_file}")
    out.append(f"generated: {today}")
    out.append("---")
    out.append("")

    heading_src = draft.source_file or "source"
    out.append(f"# Quiz — {heading_src}")
    out.append("")

    for i, q in enumerate(draft.questions, start=1):
        title = f" {q.title}" if q.title else ""
        out.append(f"## Q{i}{title}")
        if q.stem:
            out.append(q.stem)
        if q.kind == KIND_MULTI:
            out.append("*(select all that apply)*")
        out.append("")
        if q.kind == KIND_TF:
            # No letter labels: the two options are their own labels.
            for opt in q.options:
                out.append(f"- {opt}")
        else:
            for label, opt in zip(LABELS, q.options):
                out.append(f"- {label}. {opt}")
        out.append("")

    # Answer key: collapsed callout so it is present for grading but hidden while
    # taking the quiz. Each line carries the source pointer so a flagged answer
    # can be adjudicated against the note without leaving the file.
    out.append("---")
    out.append("> [!answer]- Answer key")
    for i, q in enumerate(draft.questions, start=1):
        label = _answer_label(q)
        pointer_bits = []
        if q.location:
            pointer_bits.append(q.location)
        if q.quote:
            pointer_bits.append(f'"{q.quote}"')
        pointer = f" — {' · '.join(pointer_bits)}" if pointer_bits else ""
        out.append(f"> {i}. **{label}**{pointer}")
    out.append("")

    quote_w = [w for w in warnings if w.kind == "quote"]
    length_w = [w for w in warnings if w.kind == "length"]
    trace_w = [w for w in warnings if w.kind == "traceability"]
    ocr_w = [w for w in warnings if w.kind == "ocr-fallback"]
    misconception_w = [w for w in warnings if w.kind == "misconception"]
    bloom_w = [w for w in warnings if w.kind == "bloom"]
    bloom_balance_w = [w for w in warnings if w.kind == "bloom-balance"]
    errata_w = [w for w in warnings if w.kind == "errata"]

    def _loc(qnum: int) -> str:
        loc = draft.questions[qnum - 1].location
        return f" (location: {loc})" if loc else ""

    # Quote misses are the integrity signal, so this callout is expanded (no `-`)
    # and uses [!danger] to stay conspicuous, per the standard.
    if quote_w:
        out.append(f"> [!danger] Quote-match review ({len(quote_w)})")
        out.append(
            "> The source_quote could not be verified against the source file. "
            "Adjudicate against the page before trusting the question; if the "
            "quote is invented, reject it as `fabricated-quote`."
        )
        for w in quote_w:
            out.append(f"> - Q{w.qnum}: {w.message}{_loc(w.qnum)}")
        out.append("")

    # Not an integrity signal like a quote miss -- the quote is genuinely
    # verified, just against the tier-2 fallback instead of the primary text
    # layer. Still surfaced conspicuously (span-level attribution: which file
    # backs this question), collapsed rather than expanded since it isn't
    # something to adjudicate, just something to know.
    if ocr_w:
        out.append(f"> [!info]- Tier-2 OCR-sourced ({len(ocr_w)})")
        out.append(
            "> Verified against the tier-2 OCR fallback extract "
            "(`*.extract.tex`), not the primary `*.extract.txt`."
        )
        for w in ocr_w:
            out.append(f"> - Q{w.qnum}: {w.message}{_loc(w.qnum)}")
        out.append("")

    if length_w:
        out.append(f"> [!warning]- Length-flag review ({len(length_w)})")
        out.append(
            "> Backstop only — the fix is better distractors, not a shorter "
            "correct option."
        )
        for w in length_w:
            out.append(f"> - Q{w.qnum}: {w.message}")
        out.append("")

    if trace_w:
        out.append(f"> [!missing]- Missing location ({len(trace_w)})")
        for w in trace_w:
            out.append(f"> - Q{w.qnum}: {w.message}")
        out.append("")

    # Item-quality checks added 24/07/2026 (Quiz Standards.md, "Tightening
    # item quality") -- quality/process flags like length and traceability
    # above, not integrity flags like a quote miss.
    if misconception_w:
        out.append(f"> [!warning]- Distractors missing a misconception tag ({len(misconception_w)})")
        for w in misconception_w:
            out.append(f"> - Q{w.qnum}: {w.message}")
        out.append("")

    if bloom_w:
        out.append(f"> [!missing]- Missing or invalid Bloom level ({len(bloom_w)})")
        for w in bloom_w:
            out.append(f"> - Q{w.qnum}: {w.message}")
        out.append("")

    if bloom_balance_w:
        out.append(f"> [!warning]- Bloom-level balance ({len(bloom_balance_w)})")
        for w in bloom_balance_w:
            out.append(f"> - {w.message}")
        out.append("")

    # Errata gets its own callout rather than folding into the quote-match
    # review above: it is not an integrity signal (the quote is genuinely
    # faithful to the book) and conflating it with a quote miss would send
    # the wrong instruction, per Quiz Standards.md's "extraction-artifact"
    # reasoning applied to book errors instead of extraction ones.
    if errata_w:
        out.append(f"> [!warning]- Known-erratum locations ({len(errata_w)})")
        out.append(
            "> The book itself may be wrong here (see `book errors.md`) -- "
            "the question could be faithfully testing a misprint."
        )
        for w in errata_w:
            out.append(f"> - Q{w.qnum}: {w.message}{_loc(w.qnum)}")
        out.append("")

    return "\n".join(out).rstrip() + "\n"


# --------------------------------------------------------------------------- #
# Question bank (JSON) -- the durable artifact
# --------------------------------------------------------------------------- #

def generate_bank(draft: Draft, warnings: list["Warning"], generated_date: Optional[str] = None) -> dict:
    """Serialize the built draft to the question-bank JSON structure.

    Per `a - logistics/Quiz Standards.md` -> "Scope: one chapter at a time," a
    quiz is assembled from chapters, not generated per book: each chapter is
    generated and verified against its own extract, and "the question bank
    becomes the durable artifact... any individual quiz is just a view over it."
    This is that artifact. The Markdown output (`render_markdown`) is a
    convenient human-readable rendering of the same data for at-a-glance review;
    this JSON is what an assembler (the HTML quiz builder, or a future
    multi-chapter combiner) actually reads. Assembling several chapters is then
    just concatenating their `questions` arrays -- no chapter's source is ever
    re-loaded to build a combined quiz.

    Each question carries its own warnings (a subset of `warnings` filtered to
    that question's number) so a downstream consumer can render the same
    conspicuousness the Markdown callouts give the quote-match failure, without
    re-deriving it. Bank-level warnings (`qnum` 0, currently just
    `bloom-balance`) don't belong to any one question, so they surface
    separately at the top level rather than getting silently dropped by the
    per-question filter.
    """
    by_qnum: dict[int, list[dict]] = {}
    for w in warnings:
        by_qnum.setdefault(w.qnum, []).append({"kind": w.kind, "message": w.message})

    questions_json = []
    for i, q in enumerate(draft.questions, start=1):
        questions_json.append({
            "number": i,
            "title": q.title,
            "stem": q.stem,
            "kind": q.kind,
            "options": q.options,
            "correct_indices": q.correct_indices,
            "source_file": draft.source_file,
            "location": q.location,
            "quote": q.quote,
            "bloom": q.bloom,
            "distractor_misconceptions": q.distractor_misconceptions,
            "warnings": by_qnum.get(i, []),
        })

    return {
        "source_file": draft.source_file,
        "generated": generated_date or _dt.date.today().isoformat(),
        "question_count": len(questions_json),
        "questions": questions_json,
        "bank_warnings": by_qnum.get(0, []),
    }


# --------------------------------------------------------------------------- #
# Default output location: <book/course folder>/Quizzes/
# --------------------------------------------------------------------------- #

# Recognized "container" subfolder names whose sibling, not themselves, is the
# book/course folder a Quizzes/ output should nest under. E.g. a source_file of
# ".../Pathria/Extraction/Chapter 1.extract.txt" belongs to the book at
# ".../Pathria/", not to "Extraction/" itself; ".../ITFNS/Lecture notes/Chapter
# 1 (ITFNS).md" belongs to the course at ".../ITFNS/". Matches the existing
# ITFNS Quizzes/ folder exactly, which is the precedent this generalizes.
_CONTAINER_SUBFOLDER_NAMES = {"extraction", "lecture notes"}


def _book_dir(source_file: str) -> str:
    """The book/course folder a source_file belongs to (vault-relative).

    Shared by default_quiz_dir (below) and the errata check in build() --
    both need "the folder this chapter's book lives in," just for different
    files inside it (Quizzes/ vs. book errors.md). posixpath throughout, per
    default_quiz_dir's own note: vault-relative paths are always
    forward-slash regardless of host OS.
    """
    parent = posixpath.dirname(source_file)
    if posixpath.basename(parent).lower() in _CONTAINER_SUBFOLDER_NAMES:
        parent = posixpath.dirname(parent)
    return parent


def default_quiz_dir(source_file: str) -> str:
    """The book/course folder's Quizzes/ subfolder for a given source_file.

    A heuristic, not a guarantee -- pass --out/--bank-out explicitly whenever
    this guesses wrong (e.g. a paper with no natural per-paper folder of its
    own).
    """
    return posixpath.join(_book_dir(source_file), "Quizzes")


def _load_errata_pages(vault_root: str, source_file: str) -> set[int]:
    """Page numbers listed in the book's own `book errors.md`, or an empty set.

    Per Quiz Standards.md, "Tightening item quality" (24/07/2026): a narrow,
    additive check against work already curated by hand -- most books have no
    such file, and this deliberately does not try to verify anything itself,
    only look up what's already been found. Page numbers are matched loosely
    (`_PAGE_RE`, "p.NN" anywhere in the file) rather than parsed against the
    errata note's own prose structure, which stays free-form by design (see
    the note itself) -- a missed reference here just means the check stays
    silent, the same "flag, don't guess" bias as everything else in this file.
    """
    path = os.path.join(vault_root, _book_dir(source_file), "book errors.md")
    try:
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
    except OSError:
        return set()
    return {int(p) for p in _PAGE_RE.findall(text)}


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #

def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("draft", help="path to a *.quiz-draft.md file")
    parser.add_argument(
        "-o", "--out",
        help="output path (default: DRAFT with .quiz-draft.md -> .quiz.md)",
    )
    parser.add_argument("--seed", type=int, default=None, help="RNG seed for a reproducible key")
    parser.add_argument("--length-factor", type=float, default=1.5,
                        help="flag when correct >= factor x mean distractor length")
    parser.add_argument("--length-min-gap", type=int, default=12,
                        help="also require this many extra characters before flagging")
    parser.add_argument("--vault-root", default=None,
                        help="vault root for resolving source_file (default: discover "
                             "the .obsidian marker above the draft, or $NOTES_PHD_VAULT)")
    parser.add_argument("--bank-out",
                        help="question-bank JSON output path (default: DRAFT with "
                             ".quiz-draft.md -> .quiz-bank.json) -- the durable, "
                             "assemblable artifact; always written alongside the "
                             "Markdown quiz, not optional")
    args = parser.parse_args(argv)

    with open(args.draft, encoding="utf-8") as fh:
        text = fh.read()

    try:
        draft = parse_draft(text)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    if not draft.questions:
        print("error: no questions found in draft.", file=sys.stderr)
        return 1

    vault_root = resolve_vault_root(args.vault_root, os.path.dirname(os.path.abspath(args.draft)))
    if vault_root is None:
        print("note: no vault root found (.obsidian / $NOTES_PHD_VAULT / --vault-root); "
              "skipping quote verification.", file=sys.stderr)

    warnings = build(draft, seed=args.seed,
                     length_factor=args.length_factor,
                     length_min_gap=args.length_min_gap,
                     vault_root=vault_root)
    rendered = render_markdown(draft, warnings)

    def _default_basename() -> str:
        base = os.path.basename(args.draft)
        if base.endswith(".quiz-draft.md"):
            return base[: -len(".quiz-draft.md")]
        return os.path.splitext(base)[0]

    # Default output nests under <book/course folder>/Quizzes/, derived from
    # source_file, whenever both a vault root and a source_file are known --
    # this is the durable, findable home (matches the existing ITFNS Quizzes/
    # folder). Falls back to sitting next to the draft otherwise (e.g. no
    # vault context, or the draft has no source_file yet).
    base_name = _default_basename()
    default_dir = None
    if vault_root and draft.source_file:
        default_dir = os.path.join(vault_root, default_quiz_dir(draft.source_file))

    out_path = args.out
    if out_path is None:
        if default_dir:
            out_path = os.path.join(default_dir, base_name + ".quiz.md")
        elif args.draft.endswith(".quiz-draft.md"):
            out_path = args.draft[: -len(".quiz-draft.md")] + ".quiz.md"
        else:
            out_path = args.draft.rsplit(".", 1)[0] + ".quiz.md"

    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as fh:
        fh.write(rendered)

    bank_path = args.bank_out
    if bank_path is None:
        if default_dir:
            bank_path = os.path.join(default_dir, base_name + ".quiz-bank.json")
        elif args.draft.endswith(".quiz-draft.md"):
            bank_path = args.draft[: -len(".quiz-draft.md")] + ".quiz-bank.json"
        else:
            bank_path = args.draft.rsplit(".", 1)[0] + ".quiz-bank.json"
    bank = generate_bank(draft, warnings)
    os.makedirs(os.path.dirname(os.path.abspath(bank_path)), exist_ok=True)
    with open(bank_path, "w", encoding="utf-8") as fh:
        json.dump(bank, fh, ensure_ascii=False, indent=2)
        fh.write("\n")

    print(f"wrote {out_path} ({len(draft.questions)} questions)", file=sys.stderr)
    print(f"wrote {bank_path} (question bank)", file=sys.stderr)
    for w in warnings:
        print(f"  [{w.kind}] {w}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
