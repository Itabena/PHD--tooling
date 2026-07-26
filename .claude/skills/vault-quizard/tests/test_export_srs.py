#!/usr/bin/env python3
"""Tests for export_srs.py. Runs standalone: `python3 tests/test_export_srs.py`.

New file for new behavior, per the plan's PROTECTED rules -- nothing here
touches the existing suites. Covers the Phase 2 test list: qid stability and
stem-vs-options sensitivity, SR comments surviving a regenerate (both
orderings the spike observed), flagged-question exclusion and the
--include-flagged escape hatch, ::-in-stem validation, the vanished-qid
report, and dry-run writing nothing.
"""
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import export_srs  # noqa: E402


SOURCE = "Statistical Mechanics/Sources/Book X/Extraction/Chapter 2.extract.txt"


def _q(number, stem, kind="mc", options=None, correct=None, warnings=None,
       quote="a verbatim span", location="p. 12", bloom="recall",
       misconceptions=None, title=""):
    if options is None:
        options = ["wrong one", "right answer", "wrong two", "wrong three"]
    if correct is None:
        correct = [1]
    return {
        "number": number,
        "title": title,
        "stem": stem,
        "kind": kind,
        "options": options,
        "correct_indices": correct,
        "source_file": SOURCE,
        "location": location,
        "quote": quote,
        "bloom": bloom,
        "distractor_misconceptions": misconceptions or ["sign error", None, "dropped factor"],
        "warnings": warnings or [],
    }


def _bank(*questions):
    return {
        "source_file": SOURCE,
        "generated": "2026-07-26",
        "question_count": len(questions),
        "questions": list(questions),
        "bank_warnings": [],
    }


def _export(bank, existing=None, include_flagged=False):
    return export_srs.export_bank(bank, chapter_name="Chapter 2",
                                  existing_text=existing,
                                  include_flagged=include_flagged)


# --------------------------------------------------------------------------- #
# qid
# --------------------------------------------------------------------------- #

def test_qid_is_stable_and_deterministic():
    a = export_srs.make_qid(SOURCE, "What is Liouville's theorem about?")
    b = export_srs.make_qid(SOURCE, "What is Liouville's theorem about?")
    assert a == b
    assert len(a) == 10
    # Whitespace normalization: a wrapped stem is the same stem.
    c = export_srs.make_qid(SOURCE, "What is  Liouville's\ntheorem about?")
    assert c == a


def test_qid_keys_on_stem_not_options():
    q1 = _q(1, "Same stem", options=["a", "b", "c"], correct=[0],
            misconceptions=[None, None])
    q2 = _q(1, "Same stem", options=["x", "y", "z"], correct=[2],
            misconceptions=[None, None])
    t1 = _export(_bank(q1)).text
    t2 = _export(_bank(q2)).text
    qid = export_srs.make_qid(SOURCE, "Same stem")
    assert f"%%qz:{qid}%%" in t1
    assert f"%%qz:{qid}%%" in t2


def test_qid_changes_when_stem_changes():
    assert export_srs.make_qid(SOURCE, "stem one") != export_srs.make_qid(SOURCE, "stem two")
    # ...and when the source changes: same stem in another chapter is a new card.
    assert export_srs.make_qid(SOURCE, "stem one") != export_srs.make_qid("other.txt", "stem one")


# --------------------------------------------------------------------------- #
# Rendering: the dual format
# --------------------------------------------------------------------------- #

def test_mc_card_shape():
    res = _export(_bank(_q(1, "Pick the right one.")))
    text = res.text
    assert res.card_count == 1
    assert "Multiple Choice: Pick the right one." in text
    assert "a) wrong one" in text and "b) right answer" in text
    assert "\n?\n" in text
    assert "b) right answer" in text.split("?", 1)[1]
    assert "Distractor misconceptions: sign error · dropped factor" in text
    assert 'p. 12 · "a verbatim span"' in text
    assert "#bloom/recall" in text


def test_tf_card_is_inline_with_invisible_audit():
    q = _q(2, "Entropy is extensive.", kind="tf", options=["True", "False"],
           correct=[0], misconceptions=[])
    text = _export(_bank(q)).text
    assert "True or False: Entropy is extensive. :: True" in text
    # No back block exists on an inline card, so the audit handle rides a comment.
    assert '%%src: p. 12 · "a verbatim span" · bloom: recall%%' in text


def test_multi_card_lists_every_correct_option():
    q = _q(3, "Select the constants.", kind="multi",
           options=["beta", "volume", "k_B", "T"], correct=[0, 2, 3],
           misconceptions=["not a constant"])
    text = _export(_bank(q)).text
    assert "Select All That Apply: Select the constants." in text
    back = text.split("?", 1)[1]
    assert "a) beta" in back and "c) k_B" in back and "d) T" in back


def test_deck_tag_derived_from_source_path():
    text = _export(_bank(_q(1, "s"))).text
    assert "#flashcards/Book-X/Chapter-2" in text


# --------------------------------------------------------------------------- #
# Merge: review state survives a regenerate
# --------------------------------------------------------------------------- #

def test_sr_comment_survives_regenerate_qid_first_ordering():
    bank = _bank(_q(1, "A multiline card stem."))
    first = _export(bank).text
    qid = export_srs.make_qid(SOURCE, "A multiline card stem.")
    # The plugin wrote its comment AFTER the qid line (multi-line card layout).
    reviewed = first.replace(f"%%qz:{qid}%%",
                             f"%%qz:{qid}%%\n<!--SR:!2026-08-01,3,250-->")
    second = _export(bank, existing=reviewed).text
    assert "<!--SR:!2026-08-01,3,250-->" in second
    # And it re-attaches after the qid line, where the plugin put it.
    assert f"%%qz:{qid}%%\n<!--SR:!2026-08-01,3,250-->" in second


def test_sr_comment_survives_regenerate_sr_first_ordering():
    q = _q(1, "Entropy is extensive.", kind="tf", options=["True", "False"],
           correct=[0], misconceptions=[])
    bank = _bank(q)
    first = _export(bank).text
    qid = export_srs.make_qid(SOURCE, "Entropy is extensive.")
    # The plugin wrote its comment BEFORE the qid line (inline card layout).
    reviewed = first.replace(f"%%qz:{qid}%%",
                             f"<!--SR:!2026-08-02,1,230-->\n%%qz:{qid}%%")
    second = _export(bank, existing=reviewed).text
    assert "<!--SR:!2026-08-02,1,230-->" in second
    # Inline cards re-emit the comment between the card line and the qid line.
    assert f"<!--SR:!2026-08-02,1,230-->\n%%qz:{qid}%%" in second


def test_sr_survives_when_distractors_change_but_stem_does_not():
    bank1 = _bank(_q(1, "Stable stem.", options=["a", "b", "c"], correct=[0],
                     misconceptions=[None, None]))
    first = _export(bank1).text
    qid = export_srs.make_qid(SOURCE, "Stable stem.")
    reviewed = first.replace(f"%%qz:{qid}%%",
                             f"%%qz:{qid}%%\n<!--SR:!2026-09-01,21,270-->")
    bank2 = _bank(_q(1, "Stable stem.", options=["improved a", "improved b", "c"],
                     correct=[2], misconceptions=[None, None]))
    second = _export(bank2, existing=reviewed).text
    assert "<!--SR:!2026-09-01,21,270-->" in second
    assert "improved a" in second


def test_feedback_markers_survive_regenerate():
    bank = _bank(_q(1, "A criticized card."))
    first = _export(bank).text
    qid = export_srs.make_qid(SOURCE, "A criticized card.")
    marker = "%%qz reject:extraction-artifact the exponent lost its minus sign%%"
    reviewed = first.replace(f"%%qz:{qid}%%", f"%%qz:{qid}%%\n{marker}")
    second = _export(bank, existing=reviewed).text
    assert marker in second


def test_marker_after_stray_blank_line_attaches_to_preceding_card():
    bank = _bank(_q(1, "First card."), _q(2, "Second card."))
    first = _export(bank).text
    qid1 = export_srs.make_qid(SOURCE, "First card.")
    marker = "%%qz notice: awkward phrasing but works%%"
    # User typed the marker under card 1 but left a blank line before it.
    reviewed = first.replace(f"%%qz:{qid1}%%", f"%%qz:{qid1}%%\n\n{marker}")
    second = _export(bank, existing=reviewed).text
    assert marker in second
    # It must land with card 1, i.e. before card 2's front line.
    assert second.index(marker) < second.index("Second card.")


# --------------------------------------------------------------------------- #
# The export gate
# --------------------------------------------------------------------------- #

def test_quote_flagged_question_excluded_by_default():
    flagged = _q(1, "Flagged stem", warnings=[{"kind": "quote", "message": "not found"}])
    clean = _q(2, "Clean stem")
    res = _export(_bank(flagged, clean))
    assert res.card_count == 1
    assert "Flagged stem" not in res.text
    assert "Clean stem" in res.text
    assert res.excluded and res.excluded[0][0] == 1 and res.excluded[0][2] == ["quote"]


def test_errata_flagged_question_excluded_by_default():
    flagged = _q(1, "Misprint stem", warnings=[{"kind": "errata", "message": "p.91"}])
    res = _export(_bank(flagged))
    assert res.card_count == 0
    assert res.excluded[0][2] == ["errata"]


def test_ocr_fallback_and_quality_flags_are_exported():
    q = _q(1, "Tier-2 stem", warnings=[
        {"kind": "ocr-fallback", "message": "verified against .extract.tex"},
        {"kind": "length", "message": "long"},
        {"kind": "bloom", "message": "missing"},
    ])
    res = _export(_bank(q))
    assert res.card_count == 1
    assert not res.excluded


def test_include_flagged_escape_hatch():
    flagged = _q(1, "Flagged stem", warnings=[{"kind": "quote", "message": "miss"}])
    res = _export(_bank(flagged), include_flagged=True)
    assert res.card_count == 1
    assert "Flagged stem" in res.text
    assert not res.excluded


# --------------------------------------------------------------------------- #
# Structural validation
# --------------------------------------------------------------------------- #

def test_tf_stem_with_double_colon_is_skipped_and_reported():
    q = _q(1, "The map T :: X -> X preserves measure.", kind="tf",
           options=["True", "False"], correct=[0], misconceptions=[])
    res = _export(_bank(q))
    assert res.card_count == 0
    assert res.skipped and "::" in res.skipped[0][2]


def test_mc_stem_with_double_colon_is_fine():
    # The spike cleared :: inside multi-line card blocks; only inline TF is unsafe.
    q = _q(1, "The map T :: X -> X preserves measure.")
    res = _export(_bank(q))
    assert res.card_count == 1
    assert not res.skipped


# --------------------------------------------------------------------------- #
# Vanished qids
# --------------------------------------------------------------------------- #

def test_vanished_qid_with_review_state_is_reported():
    bank1 = _bank(_q(1, "Original stem."))
    first = _export(bank1).text
    qid = export_srs.make_qid(SOURCE, "Original stem.")
    reviewed = first.replace(f"%%qz:{qid}%%",
                             f"%%qz:{qid}%%\n<!--SR:!2026-08-01,3,250-->")
    bank2 = _bank(_q(1, "Rewritten stem."))
    res = _export(bank2, existing=reviewed)
    assert res.vanished
    gone_qid, state = res.vanished[0]
    assert gone_qid == qid
    assert state.sr == ["<!--SR:!2026-08-01,3,250-->"]


def test_unreviewed_vanished_qid_is_not_noise():
    # A card that was never reviewed and carries no markers has no state to
    # lose, so it does not appear in the vanished report.
    bank1 = _bank(_q(1, "Original stem."))
    first = _export(bank1).text
    bank2 = _bank(_q(1, "Rewritten stem."))
    res = _export(bank2, existing=first)
    assert not res.vanished


# --------------------------------------------------------------------------- #
# CLI: output placement and dry-run
# --------------------------------------------------------------------------- #

def test_cli_writes_into_quizzes_folder_and_dry_run_does_not():
    with tempfile.TemporaryDirectory() as d:
        vault = os.path.join(d, "vault")
        os.makedirs(os.path.join(vault, ".obsidian"))
        book_dir = os.path.join(vault, "Statistical Mechanics", "Sources", "Book X")
        quiz_dir = os.path.join(book_dir, "Quizzes")
        os.makedirs(quiz_dir)
        bank_path = os.path.join(quiz_dir, "Chapter 2.quiz-bank.json")
        with open(bank_path, "w", encoding="utf-8") as fh:
            json.dump(_bank(_q(1, "A stem.")), fh)

        expected_out = os.path.join(quiz_dir, "Chapter 2.cards.md")

        # Dry run first: reports, writes nothing.
        rc = export_srs.main([bank_path, "--vault-root", vault, "--dry-run"])
        assert rc == 0
        assert not os.path.exists(expected_out)

        # Real run: lands in the same Quizzes/ folder as the bank.
        rc = export_srs.main([bank_path, "--vault-root", vault])
        assert rc == 0
        assert os.path.exists(expected_out)
        with open(expected_out, encoding="utf-8") as fh:
            text = fh.read()
        assert "Multiple Choice: A stem." in text
        assert "source_file: " + SOURCE in text

        # Regenerating over a reviewed file via the CLI keeps the SR comment.
        qid = export_srs.make_qid(SOURCE, "A stem.")
        with open(expected_out, "w", encoding="utf-8") as fh:
            fh.write(text.replace(f"%%qz:{qid}%%",
                                  f"%%qz:{qid}%%\n<!--SR:!2026-08-05,4,260-->"))
        rc = export_srs.main([bank_path, "--vault-root", vault])
        assert rc == 0
        with open(expected_out, encoding="utf-8") as fh:
            assert "<!--SR:!2026-08-05,4,260-->" in fh.read()


def test_dry_run_reports_would_be_changes_without_touching_existing_file():
    with tempfile.TemporaryDirectory() as d:
        bank_path = os.path.join(d, "Chapter 2.quiz-bank.json")
        with open(bank_path, "w", encoding="utf-8") as fh:
            json.dump(_bank(_q(1, "A stem.")), fh)
        out = os.path.join(d, "Chapter 2.cards.md")
        with open(out, "w", encoding="utf-8") as fh:
            fh.write("old content\n")
        rc = export_srs.main([bank_path, "--out", out, "--dry-run"])
        assert rc == 0
        with open(out, encoding="utf-8") as fh:
            assert fh.read() == "old content\n"


def test_bank_without_source_file_errors():
    with tempfile.TemporaryDirectory() as d:
        bank_path = os.path.join(d, "bad.quiz-bank.json")
        with open(bank_path, "w", encoding="utf-8") as fh:
            json.dump({"questions": []}, fh)
        rc = export_srs.main([bank_path, "--out", os.path.join(d, "x.md")])
        assert rc == 1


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
