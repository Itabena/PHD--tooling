# Obsidian review-loop spike results

*Recorded 26/07/2026 from the human-run Obsidian spike on Windows.*

## Decision

**GO with the dual-plugin format.** The same Markdown note worked as scheduled cards in Spaced
Repetition and as an interactive quiz in Quiz Generator. No format fallback is required.

## Installed plugins and scheduler

- Spaced Repetition: 1.15.4
- Quiz Generator: 2.1.2
- FSRS exposed by the installed Spaced Repetition version: yes
- Active scheduling algorithm during the spike: OSR/current default
- FSRS was not enabled because the plugin warned that switching could rewrite existing scheduling
  data. This does not affect the design: scheduling remains plugin-owned.

## Spaced Repetition results

- Three cards were detected: one multiple choice, one True/False, and one select-all.
- The hierarchical `#flashcards/Pathria/Spike` deck tag worked.
- All three cards reviewed correctly.
- Reviewing wrote `<!--SR:...-->` scheduling comments into the note.
- LaTeX rendered correctly inside the cards.
- Invisible `%%qz:...%%` identifiers did not create extra cards or break parsing.
- A literal `::` inside the multiple-choice stem did not cause it to be misparsed as an inline
  card.

The plugin did not use one fixed ordering for qid and scheduling comments. The observed layouts
included both:

```markdown
%%qz:1111111111%%
<!--SR:!2026-07-27,1,230-->
```

and, for the inline True/False card:

```markdown
<!--SR:!2026-07-27,1,230-->
%%qz:2222222222%%
```

The exporter merge must therefore recognize and preserve both orderings.

## Quiz Generator results

- The same note opened successfully after SR scheduling comments had been written.
- It detected and displayed all three question types correctly.
- The multiple-choice question graded `Yes` correctly on selection.
- The True/False question graded `True` correctly on selection.
- The select-all question accepted beta, `k_B`, and `T` and graded them correctly after Submit.
- Qid and SR comments did not appear as quiz content.

Quiz Generator 2.1.2 has no explicit finish/finalize control or final score in this workflow.
Single-answer questions grade immediately on selection; the select-all question exposes a Submit
button. This is a UI limitation, not a failure of the shared format.

## Cleanup

The temporary `_spike.cards.md` note was deleted after the test.

