# Plan: in-Obsidian spaced review for quizard questions

*Written 26/07/2026. A brief to hand to an implementing agent (Claude Code / Codex) running
from the `PHD--tooling` repo. Read the whole thing before starting; Parts A–C are the
reasoning, Part D is the phased work.*

---

## Implementation status — updated 26/07/2026

**Phase 0 is complete: GO with the dual-plugin format.** The human spike was run in Obsidian on
Windows and is recorded in `plans/2026-07-26-spike-results.md`. Spaced Repetition 1.15.4 and Quiz
Generator 2.1.2 both parsed the same note correctly. The spike covered one multiple-choice card,
one True/False card, and one select-all card; all three graded correctly. The hierarchical deck
tag, LaTeX rendering, invisible `%%qz:...%%` identifiers, SR scheduling comments, and a literal
`::` inside a multiline-card stem all worked. The temporary `_spike.cards.md` note was deleted.

The spike exposed two implementation details rather than blockers:

- Quiz Generator has no explicit finish/final-score control. Single-answer questions grade on
  selection, while the select-all question uses a Submit button. This is a UI limitation only.
- Spaced Repetition may write `<!--SR:...-->` either before or after the qid comment depending on
  card type. The exporter merge must accept both layouts.

**Remaining work (updated 26/07/2026, later the same day):**

- [ ] Immediate operational check: confirm the Obsidian Git plugin's auto-commit feature is back
  on after the spike. **Still pending — human GUI action.**
- [x] Phase 1 — dated `Quiz Standards.md` section drafted, approved by the human, and (with
  explicit authorization) written into the vault note. Vault commit `docs: in-Obsidian spaced
  review design`.
- [x] Phase 2 — `export_srs.py` implemented; 23 new tests in `tests/test_export_srs.py`.
- [x] Phase 3 — `harvest_feedback.py` implemented; 14 new tests in `tests/test_harvest_feedback.py`.
- [x] Phase 4 — `SKILL.md` "Reviewing in Obsidian" section; vault notes `Using the Vault Tools.md`
  (the day-to-day loop) and `Windows and cross-machine setup.md` (plugins-by-pull, updated test
  count 129/129, don't-review-on-both-machines rule) updated with explicit authorization.
- [x] Phase 5 — **done 26/07/2026**, retargeted by the pivot: the character and styling landed
  in the quiz page (`quiz-builder/index.html`) rather than the SR review modal, since the SR
  modal is no longer the review surface. Three hand-authored SVG poses (stirring a cauldron on
  the picker, pointing at the stem on the question screen, beaker aloft on results), inlined
  rather than shipped as a separate asset so the page stays one self-contained document that
  also works opened straight off disk. Obsidian-matched light/dark palette with a manual
  toggle; correct/wrong stay green/red and now also carry ✓/✗ glyphs so the verdict never
  depends on color alone. Verified end-to-end in Obsidian against a 2-question fixture: both
  screens, the reason gate, the results screen, and auto-logging into the two logs.
  A real bug fell out of that fixture run — a bank carrying a UTF-8 BOM read as unreadable;
  bank reads now use `utf-8-sig`, with a regression test.

**Test count after the Windows Phase-5 work rebased onto the Mac bring-up: 141/141** across the
seven suites (build_quiz 59, reject 8, distill 9, export_srs 23, harvest_feedback 14,
serve_quiz 12, apply_glyph_map 16).

All 92 pre-existing tests pass unmodified; zero diff against every PROTECTED path was verified
against the branch point. Both repos are pushed: the tooling branch
`feat/obsidian-review-loop` (Windows and Mac work now on one history) and the vault's `main`.

**Same-day pivot (26/07/2026, after Phases 1–4 landed):** on the user's direction, the daily
review surface became the HTML quiz builder served locally (`serve_quiz.py`, stdlib only) and
opened from an Obsidian Shell Commands button in a Web Viewer tab — chapter picker with
last-attempt history, per-question feedback, final score, sessions auto-appended to the two
logs through `reject.py`'s validation. The SR/Quiz Generator plugin loop (Phases 1–4 above) is
**dormant, not removed**: code, tests, and cards format stay green and unchanged; the plugins
are the user's to uninstall. Recorded in `Quiz Standards.md` -> "Pivot, same day". Phase 5's
character/CSS idea now naturally targets the quiz page, not the SR modal. Test count: 137/137
across seven suites (the `--open obsidian` launch flag added one more after the first real
button press showed the Web Viewer address bar treating localhost URLs as search queries; the
exclusive-port-bind and `--open-command` fixes added two more, which an earlier draft of this
line and of `Windows and cross-machine setup.md` both missed — they said 135).

**Mac brought up on the branch (26/07/2026, later still): 140/140.** The Windows-built branch was
checked out on the Mac and verified there. Findings, none of which required touching a PROTECTED
path:

- `obsidian://web-open` is **unrecognized on the macOS build too**, exactly as on Windows, so
  `--open obsidian` is dead on both platforms and the Web-viewer-homepage + Advanced URI route is
  the only way in. The `--open-command` / `--open-vault` pair works on macOS.
- `webbrowser.open()` *does* dispatch `obsidian://` on macOS, but only by looking up the default
  **browser** and asking it to `open location` a non-http scheme — measured with Firefox as
  default, it fired correctly yet activated Firefox and took focus off the vault window, and it
  relies on the browser choosing to forward an unknown scheme. Replaced on darwin by
  `subprocess.run(["open", ...])` (LaunchServices, argv form so no shell ever sees the `&`), with
  a webbrowser fallback if `open` fails. Three new tests in `tests/test_serve_quiz.py`; the
  Windows and Linux branches of `_launch` are untouched. Verified after the change: Obsidian ends
  up frontmost, not Firefox.
- The Web viewer tab opened but landed on `about:blank`: the git-tracked
  `.obsidian/webviewer.json` homepage was `" http://127.0.0.1:8765/"` with a **leading space**.
  Obsidian's own check is `.homepage||"about:blank"`, so the space makes the value truthy and it
  is passed to navigation rather than defaulting — the tab fails silently. Fixed in the GUI.
  Committed from Windows, so it was latent on both machines.
- The `pdftools` micromamba env **did not exist on the Mac**. All seven suites are stdlib-only, so
  they run under a bare `python3`, but the documented `micromamba run -n pdftools` invocation
  cannot be used until the env is installed; extraction genuinely needs it.
- Per-OS command text belongs in the existing Shell Commands command's **Environments** variant,
  not a second command: Commander's ribbon pin is git-synced and keyed to a command id, so a
  duplicate would leave one machine's button pointing at the wrong entry.

---

## Handoff: who does what

**Phase 0 is done by the human, before this plan is handed to an agent.** It requires installing
plugins and visually confirming rendering inside Obsidian — not something a headless agent can
do, and an agent that "reports" it without doing it would poison every later phase. By the time
you are reading this as an implementing agent, `plans/2026-07-26-spike-results.md` should already
exist: **read it first and treat it as fact**, including any fallback it records. If that file is
missing or its findings are inconclusive, **stop and ask** rather than assuming Phase 0 passed.

| Phase | Owner | Notes |
|---|---|---|
| 0 — spike | **Human** | **Complete — GO.** Results in `plans/2026-07-26-spike-results.md`. |
| 1 — design note | Agent **drafts**, human approves | **Next.** Vault prose in the user's voice; AI Use Policy applies. Hand the text over rather than committing it to the vault unreviewed. |
| 2 — `export_srs.py` | **Agent** | Pending. Well-specified, test-gated. The main build. |
| 3 — `harvest_feedback.py` | **Agent** | Pending. Well-specified, test-gated. |
| 4 — docs | Agent **drafts**, human approves | Pending. Same vault-prose caveat as Phase 1. |
| 5 — character | Agent, optional | Optional. Cosmetic only, strictly last. |

**Working constraints for the agent:** work on a **branch in `PHD--tooling`**, not `main`, and
do **not** commit to the vault repo — it auto-commits and auto-pushes every couple of minutes, so
a mistake there reaches GitHub before anyone can review it. Deliver Phase 1 and 4 vault text as
proposed content for the human to paste.

## PROTECTED — the existing pipeline is not yours to change

This work is **strictly additive**. The generation, verification, and extraction pipeline was
built over many sessions against a deliberately frozen toolchain, and it is the thing that makes
every question trustworthy. Breaking it silently is the worst possible outcome of this plan —
far worse than not shipping the review loop at all.

**Do not modify, refactor, reformat, "clean up", or regenerate any of these:**

- `.claude/skills/vault-quizard/build_quiz.py` — generation, quote verification, tier-2 OCR
  fallback, misconception/Bloom/errata checks
- `.claude/skills/vault-quizard/reject.py`, `distill_rejections.py`, `vaultutil.py`
- `extraction/apply_glyph_map.py`, `extraction/resolve_math_glyphs.py`, `extraction/glyph-map.tsv`
- **Every existing test file and fixture**, including
  `tests/fixtures/itfns-regression.quiz.golden.md` — the golden must not be regenerated
- **Every frozen vault artifact**: any `*.extract.txt`, `*.raw.txt`, `*.extract.tex`. These are
  frozen by standard; re-extraction is a new dated file and is not part of this plan.

**You may** import from those modules and call them read-only (`from build_quiz import
default_quiz_dir`, reusing `reject.py`'s reason list and `vaultutil.normalize_ws`). That is the
intended reuse. **You may not** change their signatures, move code between them, or restructure
them to make importing more convenient. If importing is awkward, write the small adapter in
*your* new file.

**New code goes in new files**: `export_srs.py`, `harvest_feedback.py`, and their own new test
files `tests/test_export_srs.py`, `tests/test_harvest_feedback.py`. Do not append tests to the
existing suites.

**The gate, stated so it is checkable:** after your work, `git diff` against the branch point
must show **zero changes** to any path listed above. The existing 92 tests must pass **unmodified**
— "green" achieved by editing a test to match new behavior is a failure, not a pass, and will be
treated as such in review.

**If any of this appears to genuinely require changing a protected file, stop and ask the human.**
Do not decide it yourself. A blocked phase reported honestly is a good outcome; a quietly
refactored verification pipeline is not.

## The ask, in one line

Review the questions the quizard already generates **inside Obsidian**, on a spaced-repetition
schedule, without losing the ability to criticize a question and have that criticism reach the
quizard's existing feedback loop — working identically on macOS and Windows, synced through git.

## Ground rules (same as every other change to this project)

Two repos, both plain git with GitHub remotes:
- Vault: `Notes_phd` (`git@github.com:Itabena/Notes_phd.git`)
- Tooling: `PHD--tooling` (`git@github.com:Itabena/PHD--tooling.git`) — this repo

Read these vault notes before coding and obey them:
- `a - logistics/ab- Vault Log (agent).md` → AI Use Policy ("can I defend this without the
  note?") and the frozen-toolchain rule.
- `a - logistics/Writing Style and Voice.md` → voice for anything written into a vault note.
- `a - logistics/Quiz Standards.md`, `a - logistics/Source Note Types.md` → the standards being
  extended here.
- `a - logistics/Windows and cross-machine setup.md` → the `pdftools` micromamba env.

**Frozen-toolchain discipline is mandatory.** Every code phase below is preceded by its note
addition: finding → dated note → code, with tests. Nothing speculative beyond what's specified.

**Env / tests.** Everything runs inside the env (`micromamba run -n pdftools ...`), never bare
system python. Current green baseline is **92/92** across four suites:

```bash
micromamba run -n pdftools python .claude/skills/vault-quizard/tests/test_build_quiz.py         # 59
micromamba run -n pdftools python .claude/skills/vault-quizard/tests/test_reject.py             # 8
micromamba run -n pdftools python .claude/skills/vault-quizard/tests/test_distill_rejections.py # 9
micromamba run -n pdftools python extraction/tests/test_apply_glyph_map.py                      # 16
```

That must stay green, plus new tests for new behavior. Commit each phase separately; push both
repos; report exactly what landed where.

---

## Part A — What the research actually found

**Two community plugins matter, and neither needs forking.**

- **`st3v3nmw/obsidian-spaced-repetition`** — the review engine. Supports **FSRS** as well as
  SM-2, so the "never implement SM-2 yourself" rule from the original Stage-5 brief is satisfied
  by using it rather than building anything. Cards are plain Markdown; decks come from tags.
- **`ECuiDev/obsidian-quiz-generator`** — **MIT licensed** (Edward Cui, 2024). It is primarily an
  LLM question *generator*, and **we will not use that half at all**. What we want is its
  interactive quiz UI and its parser, both of which work on manually authored questions: the docs
  explicitly support writing your own questions, and it opens a quiz from any note via command
  palette or the file menu.

**The key structural discovery: one file can feed both.** Quiz Generator's "spaced repetition
format" for multiple choice is

```
Multiple Choice: {question}
a) {Choice 1}
b) {Choice 2}
?
a) {Choice 1}
```

which is *already* a valid obsidian-spaced-repetition multi-line card (front block, `?`
separator, back block). So a single exported `.cards.md` per chapter can serve **two review
modes over the same verified questions**:

- SR plugin → spaced, scheduled, self-graded (see stem + options, think, reveal).
- Quiz Generator UI → interactive click-to-answer run over a whole chapter, on demand.

This dissolves the recognition-vs-recall tradeoff we were stuck on: the distractors stay visible
at review time, so the misconception work from Step 4 keeps paying off, and scheduling still
happens. **This dual-format claim is the single biggest assumption in this plan and Phase 0
exists solely to verify it before any code is written.**

**Where review state lives — the constraint that shapes everything.** The SR plugin writes
scheduling data back into the note as an inline HTML comment, `<!--SR:!2024-12-03,1,140-->`,
directly after each card. Two consequences:

1. *Good:* review state is vault content, so it syncs across machines through git like everything
   else. Nothing extra to build for cross-machine sync.
2. *Dangerous:* **regenerating an exported note naively would destroy every card's review
   history.** The exporter must therefore be a **merge**, not a write — parse the existing file,
   preserve each card's `<!--SR:-->` block, re-attach it to the same question after regeneration.
   This is the main piece of real engineering in the plan and needs a stable per-question ID.

**Neither plugin captures criticism.** No accept/notice/reject, no free-text note, no logging
hook. This gap is real and it is the one thing `Quiz Standards.md` calls "the primary safeguard
for exactly the failure the whole pipeline was built to prevent." It gets closed in Phase 3 with
an inline comment convention plus a Python harvester — **not** by writing an Obsidian plugin.
Writing a plugin would mean a second toolchain (npm/esbuild/TS) against a deliberately frozen
Python one, for a job a 150-line script does.

**The vault is already well set up for this.** `.obsidian/plugins/` is git-tracked (64 files), so
**installing a plugin on one machine propagates it to the other by pull** — the cross-machine
requirement is mostly already satisfied by existing infrastructure. `dataview`, `customjs`,
`obsidian-latex-suite` and `mathlinks` are already installed, which matters: LaTeX in cards will
render, and Dataview is available for a review dashboard if wanted later. Neither review plugin
was installed when this plan was written. Phase 0 installed Spaced
Repetition 1.15.4 and Quiz Generator 2.1.2 and verified the shared format.

---

## Part B — Design decisions, with reasons

**1. The export is stricter than the quiz.** A wrong question shown once in a quiz is a bad
half-hour; a wrong question on a spaced schedule is a wrong fact deliberately drilled into memory
over months. Spaced repetition is *designed* to make things stick, which raises the cost of
exporting an unverified item. **Default: exclude any question carrying an unresolved integrity
warning** (`quote` misses) from the export, with an explicit `--include-flagged` escape hatch.
`ocr-fallback` questions **are** exported (they are genuinely verified, just against the tier-2
`.extract.tex`), and `errata`-flagged ones are **excluded by default** for the same reason —
drilling a known misprint is the worst possible outcome.

**2. Stable question IDs, derived not assigned.** `qid = sha1(source_file + "\n" +
normalize_ws(stem))[:10]`, reusing `vaultutil.normalize_ws`. Deterministic, identical on both
machines, no counter to keep in sync. Deliberately keyed on **stem only, not options**: improving
a distractor should preserve that card's review history, whereas changing what's being asked
genuinely is a new card. The qid is written into the note as an invisible Obsidian comment
(`%%qz:a1b2c3d4%%`) so both the merge and the feedback harvester can find it.

**3. Scheduling is bought, never built.** The SR plugin owns intervals, ease, due dates, FSRS
parameters, and the review UI. Nothing in this plan reimplements, wraps, or second-guesses any of
that. If scheduling behaviour is wrong, that is a plugin setting, not our code.

**4. Feedback rides the existing loop, not a new one.** Harvested criticism is appended to the
existing `logs/rejections.jsonl` / `logs/responses.jsonl` with the existing schema and the
existing four reason kinds (`fabricated-quote`, `quote-unsupported`, `trivia`,
`extraction-artifact`), so `distill_rejections.py` and `rejection-patterns.md` keep working
untouched. No new taxonomy, no second log.

**5. Idempotence by content-hash, not by mutating the vault.** The harvester must never rewrite
the user's notes to mark feedback as consumed — too easy to clobber a file open in Obsidian, and
it would fight the auto-commit plugin. Instead it dedupes against what is already in the log
(hash of qid + kind + note text) and simply skips known entries. Feedback markers stay in the
note permanently, which is a feature: past criticism stays visible next to the card.

**6. One file per chapter, in the existing `Quizzes/` folder.** `<Chapter>.cards.md` beside the
`.quiz.md` and `.quiz-bank.json` already written there by `build_quiz.py`'s `default_quiz_dir`.
Reuse that function; do not invent a second output convention.

---

## Part C — Risks to check, not assume

Phase 0 exists because these are assumptions, not established facts. Each has a stated fallback.

| # | Assumption | If false |
|---|---|---|
| 1 | One file parses as valid cards in **both** plugins | Drop Quiz Generator; export SR-only format. Everything else in the plan is unaffected. |
| 2 | `%%qz:...%%` comments are invisible in reading view and don't break either parser | Move the qid onto the same line as the `<!--SR:-->` comment, or into a trailing HTML comment. |
| 3 | Hierarchical deck tags (`#flashcards/Pathria/Ch2`) work as expected | Use one flat `#flashcards` tag plus per-note organisation. |
| 4 | The installed SR version exposes FSRS | Still fine — SM-2 is the plugin's default and is not ours to fix. Note it and move on. |
| 5 | A stem containing `::` doesn't get mis-parsed as an inline card | Exporter escapes or rejects `::` in stems; add a validation test. |
| 6 | LaTeX (`$...$`) renders inside cards | Likely fine given latex-suite/mathlinks; if not, note it as a known limitation, do not fight it. |

**One operational warning worth putting in the setup note:** the vault has both `obsidian-git`
and `github-gitless-sync` present, and auto-commits land every couple of minutes. Review state
changes on *every* card review, so **do not review simultaneously on both machines** — that is a
guaranteed merge conflict on scheduling comments. Pull before reviewing, push after.

---

## Part D — The work, in order

Each phase is one commit. Note additions come before their code. Tests stay green throughout.

### Phase 0 — COMPLETE: Spike result is GO

Completed by the human on 26/07/2026. The authoritative findings are in
`plans/2026-07-26-spike-results.md`; the temporary spike note was deleted after testing. No
fallback was required. Quiz Generator's lack of a finish/final-score control is a documented UI
limitation, not a parser failure.

Install `obsidian-spaced-repetition` and `obsidian-quiz-generator` from the community store.
Hand-write **one** file, `Statistical Mechanics/Sources/.../Quizzes/_spike.cards.md`, containing
three questions (one MC, one True/False, one multi-select) in the candidate dual format, with a
fake `%%qz:...%%` comment and a `#flashcards/...` tag. Then verify, by actually opening Obsidian:

1. SR plugin sees them as cards in the right deck; reviewing one writes `<!--SR:-->` into the file.
2. Quiz Generator opens the same note in its quiz UI and shows the options correctly.
3. `%%qz:...%%` is invisible in reading view and broke neither parser.
4. LaTeX in a stem renders.

Record every result — including whatever was wrong — in
`plans/2026-07-26-spike-results.md` in this repo. **If assumption 1 fails, adopt the fallback in
the table above and say so in the results file before continuing.** Delete `_spike.cards.md`
afterwards. Commit: `docs: obsidian review-loop spike results`.

### Phase 1 — Record the design (vault note only)

Add a dated section to `a - logistics/Quiz Standards.md` covering Part B: the export target and
where it lives, the qid scheme and why it keys on the stem, merge-preserving regeneration and why
naive rewriting is destructive, the stricter export gate (and the argument that SR raises the
cost of a wrong item), the feedback convention, and the explicit statement that scheduling is
bought not built. Write it in the vault's voice — prose, derive rather than assert, hedge where
genuinely uncertain, and fold in whatever Phase 0 actually found rather than what it hoped to.
Flag anything the user would need to defend. Commit to `Notes_phd`:
`docs: in-Obsidian spaced review design`.

### Phase 2 — `export_srs.py`

New script in `.claude/skills/vault-quizard/`. Reads one or more `*.quiz-bank.json`, writes
`<Chapter>.cards.md` into the same `Quizzes/` folder (reuse `default_quiz_dir`).

- Card front: `Multiple Choice: <stem>` + lettered options (or the True/False and
  Select-All-That-Apply prefixes as appropriate).
- Card back: the correct answer, then each distractor's `{misconception: ...}` rationale, then
  `location` and the verbatim `quote` as the audit handle. Bloom level as a trailing tag.
- `%%qz:<qid>%%` on every card.
- Deck tag per chapter, derived from the source path.
- **Merge on regeneration:** parse the existing file first, keep every `<!--SR:-->` block and
  every feedback marker, re-attach by qid. A question whose qid vanished (stem rewritten) is
  reported, not silently dropped.
- Export gate per Part B decision 1, with `--include-flagged`.
- `--dry-run` that writes nothing and reports what would change. (Note the existing `SKILL.md`
  gap: `build_quiz.py` has no dry-run and it is a recorded annoyance — do not repeat it here.)

Tests: qid stability and stem-vs-options sensitivity; SR comments survive a regenerate;
flagged-question exclusion and the escape hatch; `::`-in-stem validation; a vanished-qid report;
dry-run writes nothing. Commit: `feat(quizard): export verified questions as Obsidian SR cards`.

### Phase 3 — `harvest_feedback.py`

Scans exported `*.cards.md` for feedback markers and appends to the existing logs.

Marker syntax (low friction — the user types it while reviewing, no qid needed; the harvester
resolves it from the nearest preceding card):

```
%%qz reject:extraction-artifact the exponent lost its minus sign%%
%%qz notice: awkward phrasing but the question still works%%
%%qz accept%%
```

- `reject:<reason>` → `logs/rejections.jsonl`, reason validated against the existing four kinds
  (reuse `reject.py`'s validation rather than duplicating the list).
- `accept` / `notice` → `logs/responses.jsonl`.
- Dedupe by content hash against what is already logged; **never rewrite the vault note.**
- Unknown reason, or a marker with no resolvable preceding card → reported to stderr and skipped,
  not guessed at.

Tests: each marker kind lands in the right log with the right schema; invalid reason rejected;
re-running twice logs nothing the second time; orphan marker warns rather than crashes; markers
resolve to the correct qid when several cards sit close together.
Commit: `feat(quizard): harvest in-Obsidian question feedback into the rejection log`.

### Phase 4 — Documentation and cross-machine setup

- `.claude/skills/vault-quizard/SKILL.md`: new "Reviewing in Obsidian" section — the two scripts,
  the marker syntax, and the rule that `distill_rejections.py` still runs at the start of every
  generation session.
- `a - logistics/Using the Vault Tools.md`: the day-to-day loop (export → review in Obsidian →
  criticize inline → harvest → distill).
- `a - logistics/Windows and cross-machine setup.md`: that `.obsidian/plugins/` is tracked so
  plugins arrive by pull; the updated test count; and the **do not review on both machines at
  once** warning from Part C.
Commit across both repos: `docs: in-Obsidian review workflow`.

### Phase 5 — OPTIONAL, LAST: the quizard character

Only after Phases 0–4 are done, green, and pushed. Keep it strictly cosmetic — nothing here may
touch scheduling, export, or logging.

- An **SVG** wizard character (hand-authored vector, committed as a text file in
  `z-Assets/quizard/`), *not* a generated raster — it stays diffable, tiny, scales on any display,
  and needs no binary asset in git.
- A CSS snippet in `.obsidian/snippets/quizard.css` that puts the character in the corner of the
  SR review modal and styles the answer callout. Snippets are per-vault and git-tracked, so it
  syncs to both machines like everything else.
- Optionally a small streak/due-count readout via the already-installed **Dataview** plugin.

Commit: `feat: quizard character and review-modal styling`.

---

## Acceptance criteria

- **Zero diff against every path in the PROTECTED section above.** Check this explicitly before
  declaring done, and report the check.
- Every phase is a separate commit; the 92 existing tests pass **unmodified**, plus new tests in
  new files for new behavior.
- Every code change preceded by its dated note addition (`Quiz Standards.md`).
- Phase 0's findings are recorded honestly, including anything that failed, and the fallbacks are
  taken rather than worked around.
- **No question reaches a card without having passed the existing verification pipeline** — the
  exporter reads `*.quiz-bank.json` only, and never calls a model to generate, rephrase, or
  complete anything. Quiz Generator's own LLM generation stays unused.
- Scheduling is never reimplemented.
- Both repos committed and pushed; report exactly what landed where.
- Anything written into a vault note that the user would need to defend is flagged for review, per
  the AI Use Policy.

## Sources behind this plan

- `st3v3nmw/obsidian-spaced-repetition` — FSRS/SM-2, card syntax, `<!--SR:-->` scheduling comments
- `ECuiDev/obsidian-quiz-generator` — MIT, manual question authoring, callout vs SR formats, quiz UI
- `open-spaced-repetition/obsidian-spaced-repetition-recall` — considered and **not** chosen:
  stores state in a separate JSON (attractive) but needs manual install, which cuts against the
  "arrives by pull on both machines" property the tracked `.obsidian/plugins/` gives us
