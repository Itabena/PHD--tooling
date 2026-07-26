#!/usr/bin/env python3
"""Tests for harvest_feedback.py. Runs standalone: `python3 tests/test_harvest_feedback.py`.

New file for new behavior, per the plan's PROTECTED rules. Covers the Phase 3
test list: each marker kind lands in the right log with the right schema, an
invalid reason is rejected, re-running twice logs nothing the second time, an
orphan marker warns rather than crashes, and markers resolve to the correct
card when several sit close together. The fixtures are real export_srs.py
output, so the two scripts are tested against each other's actual format
rather than a hand-idealized one.
"""
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import export_srs  # noqa: E402
import harvest_feedback  # noqa: E402


SOURCE = "Statistical Mechanics/Sources/Book X/Extraction/Chapter 2.extract.txt"


def _q(number, stem, kind="mc", options=None, correct=None):
    if options is None:
        options = ["wrong one", "right answer", "wrong two"]
    if correct is None:
        correct = [1]
    return {
        "number": number, "title": "", "stem": stem, "kind": kind,
        "options": options, "correct_indices": correct,
        "source_file": SOURCE, "location": "p. 12", "quote": "a span",
        "bloom": "recall", "distractor_misconceptions": [None, None],
        "warnings": [],
    }


def _cards_text(*questions, markers=None):
    """Real exporter output, with markers optionally injected under given qids."""
    bank = {"source_file": SOURCE, "generated": "2026-07-26",
            "question_count": len(questions), "questions": list(questions),
            "bank_warnings": []}
    text = export_srs.export_bank(bank, chapter_name="Chapter 2").text
    for stem, marker in (markers or []):
        qid = export_srs.make_qid(SOURCE, stem)
        text = text.replace(f"%%qz:{qid}%%", f"%%qz:{qid}%%\n{marker}")
    return text


def _harvest(text):
    with tempfile.TemporaryDirectory() as d:
        rej = os.path.join(d, "rejections.jsonl")
        resp = os.path.join(d, "responses.jsonl")
        stats = harvest_feedback.harvest_file(text, rej, resp)
        rejections = _read_jsonl(rej)
        responses = _read_jsonl(resp)
    return stats, rejections, responses


def _read_jsonl(path):
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as fh:
        return [json.loads(ln) for ln in fh if ln.strip()]


# --------------------------------------------------------------------------- #
# Marker kinds land in the right log with the right schema
# --------------------------------------------------------------------------- #

def test_reject_marker_lands_in_rejections_log_with_reject_py_schema():
    text = _cards_text(
        _q(1, "The exponent question."),
        markers=[("The exponent question.",
                  "%%qz reject:extraction-artifact the exponent lost its minus sign%%")],
    )
    stats, rejections, responses = _harvest(text)
    assert stats.logged_rejections == 1 and stats.logged_responses == 0
    (entry,) = rejections
    assert entry["reason"] == "extraction-artifact"
    assert entry["kind"] == "extraction"  # reject.py's own mapping, reused not copied
    assert entry["source_file"] == SOURCE
    assert entry["stem"] == "The exponent question."
    assert entry["note"] == "the exponent lost its minus sign"
    assert not responses


def test_accept_and_notice_land_in_responses_log():
    text = _cards_text(
        _q(1, "Accepted card."), _q(2, "Noticed card."),
        markers=[("Accepted card.", "%%qz accept%%"),
                 ("Noticed card.", "%%qz notice: awkward phrasing but works%%")],
    )
    stats, rejections, responses = _harvest(text)
    assert stats.logged_responses == 2 and not rejections
    by_stem = {e["stem"]: e for e in responses}
    accept = by_stem["Accepted card."]
    assert accept["response"] == "accept" and accept["note"] == ""
    notice = by_stem["Noticed card."]
    assert notice["response"] == "notice"
    assert notice["note"] == "awkward phrasing but works"
    # Schema matches what the HTML quiz builder writes.
    for e in responses:
        assert set(e) == {"timestamp", "response", "reason", "kind",
                          "source_file", "stem", "note", "correct"}
        assert e["reason"] is None and e["kind"] is None and e["correct"] is None


def test_tf_card_marker_resolves_the_inline_stem():
    text = _cards_text(
        _q(1, "Entropy is extensive.", kind="tf", options=["True", "False"], correct=[0]),
        markers=[("Entropy is extensive.", "%%qz reject:trivia lookup fact%%")],
    )
    _, rejections, _ = _harvest(text)
    assert rejections[0]["stem"] == "Entropy is extensive."


# --------------------------------------------------------------------------- #
# Invalid input is skipped, never guessed at
# --------------------------------------------------------------------------- #

def test_invalid_reason_is_rejected_not_guessed():
    text = _cards_text(
        _q(1, "A card."),
        markers=[("A card.", "%%qz reject:too-hard this is not a real reason%%")],
    )
    stats, rejections, responses = _harvest(text)
    assert not rejections and not responses
    assert stats.skipped and "unknown reason" in stats.skipped[0]


def test_unknown_verb_is_skipped_with_report():
    text = _cards_text(_q(1, "A card."), markers=[("A card.", "%%qz maybe fine?%%")])
    stats, rejections, responses = _harvest(text)
    assert not rejections and not responses
    assert stats.skipped and "unknown marker verb" in stats.skipped[0]


def test_orphan_marker_warns_rather_than_crashes():
    text = "%%qz accept%%\n\n" + _cards_text(_q(1, "A card."))
    stats, rejections, responses = _harvest(text)
    assert not rejections and not responses
    assert stats.skipped and "no preceding card" in stats.skipped[0]


def test_qid_identifier_comment_is_not_mistaken_for_a_marker():
    # `%%qz:<qid>%%` (no space) is the card ID, not feedback.
    text = _cards_text(_q(1, "A card."))
    stats, rejections, responses = _harvest(text)
    assert not rejections and not responses and not stats.skipped


# --------------------------------------------------------------------------- #
# Idempotence
# --------------------------------------------------------------------------- #

def test_rerunning_twice_logs_nothing_the_second_time():
    text = _cards_text(
        _q(1, "Card one."), _q(2, "Card two."),
        markers=[("Card one.", "%%qz reject:trivia just a number%%"),
                 ("Card two.", "%%qz accept%%")],
    )
    with tempfile.TemporaryDirectory() as d:
        rej = os.path.join(d, "rejections.jsonl")
        resp = os.path.join(d, "responses.jsonl")
        first = harvest_feedback.harvest_file(text, rej, resp)
        assert first.logged_rejections == 1 and first.logged_responses == 1
        second = harvest_feedback.harvest_file(text, rej, resp)
        assert second.logged_rejections == 0 and second.logged_responses == 0
        assert second.duplicates == 2
        assert len(_read_jsonl(rej)) == 1 and len(_read_jsonl(resp)) == 1


def test_edited_note_is_new_feedback():
    base = [("Card one.", "%%qz notice: first impression%%")]
    edited = [("Card one.", "%%qz notice: second, different impression%%")]
    with tempfile.TemporaryDirectory() as d:
        rej = os.path.join(d, "rejections.jsonl")
        resp = os.path.join(d, "responses.jsonl")
        harvest_feedback.harvest_file(_cards_text(_q(1, "Card one."), markers=base), rej, resp)
        harvest_feedback.harvest_file(_cards_text(_q(1, "Card one."), markers=edited), rej, resp)
        assert len(_read_jsonl(resp)) == 2


# --------------------------------------------------------------------------- #
# Attribution when several cards sit close together
# --------------------------------------------------------------------------- #

def test_markers_resolve_to_the_correct_adjacent_card():
    text = _cards_text(
        _q(1, "First stem."), _q(2, "Second stem."), _q(3, "Third stem."),
        markers=[("First stem.", "%%qz reject:trivia about the first%%"),
                 ("Second stem.", "%%qz reject:quote-unsupported about the second%%"),
                 ("Third stem.", "%%qz notice: about the third%%")],
    )
    stats, rejections, responses = _harvest(text)
    assert stats.logged_rejections == 2 and stats.logged_responses == 1
    by_note = {e["note"]: e["stem"] for e in rejections}
    assert by_note["about the first"] == "First stem."
    assert by_note["about the second"] == "Second stem."
    assert responses[0]["stem"] == "Third stem."


def test_marker_between_card_text_and_qid_line_attributes_to_that_card():
    # In edit mode the user may type the marker directly under the card's back,
    # ABOVE the invisible qid line -- it still belongs to that card, not the
    # previous one.
    text = _cards_text(_q(1, "First stem."), _q(2, "Second stem."))
    qid2 = export_srs.make_qid(SOURCE, "Second stem.")
    text = text.replace(f"%%qz:{qid2}%%",
                        f"%%qz notice: typed above the qid%%\n%%qz:{qid2}%%")
    _, _, responses = _harvest(text)
    assert responses and responses[0]["stem"] == "Second stem."


def test_marker_survives_sr_comment_between_card_and_marker():
    # A reviewed card has <!--SR:--> lines in the block; attribution is unaffected.
    text = _cards_text(
        _q(1, "Reviewed stem."),
        markers=[("Reviewed stem.", "%%qz accept%%")],
    )
    qid = export_srs.make_qid(SOURCE, "Reviewed stem.")
    text = text.replace(f"%%qz:{qid}%%", f"%%qz:{qid}%%\n<!--SR:!2026-08-01,3,250-->")
    _, _, responses = _harvest(text)
    assert responses and responses[0]["stem"] == "Reviewed stem."


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #

def test_cli_scans_files_and_writes_logs():
    with tempfile.TemporaryDirectory() as d:
        cards_path = os.path.join(d, "Chapter 2.cards.md")
        with open(cards_path, "w", encoding="utf-8") as fh:
            fh.write(_cards_text(
                _q(1, "CLI card."),
                markers=[("CLI card.", "%%qz reject:fabricated-quote no such passage%%")],
            ))
        rej = os.path.join(d, "rej.jsonl")
        resp = os.path.join(d, "resp.jsonl")
        rc = harvest_feedback.main([cards_path, "--rejections-log", rej,
                                    "--responses-log", resp])
        assert rc == 0
        entries = _read_jsonl(rej)
        assert entries and entries[0]["reason"] == "fabricated-quote"
        assert entries[0]["kind"] == "integrity"


def test_cli_missing_file_is_an_error():
    with tempfile.TemporaryDirectory() as d:
        rc = harvest_feedback.main([os.path.join(d, "nope.cards.md"),
                                    "--rejections-log", os.path.join(d, "a.jsonl"),
                                    "--responses-log", os.path.join(d, "b.jsonl")])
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
