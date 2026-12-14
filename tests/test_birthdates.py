"""Dates of birth the boards trust, and the hand-kept corrections."""

from __future__ import annotations

import json
from datetime import date

from ufcbot.stats import birthdates
from ufcbot.stats.birthdates import BirthDate, plausible
from ufcbot.stats.career import Ledger


def test_a_real_date_is_plausible():
    assert plausible(date(1996, 12, 27), date(2024, 1, 13))


def test_a_name_clash_date_is_not():
    """The 1977 Jean Silva's date on the 1996 one's career: 46 at debut."""
    assert not plausible(date(1977, 10, 8), date(2024, 1, 13))


def test_too_young_is_not_plausible():
    assert not plausible(date(2010, 1, 1), date(2025, 6, 1))


def test_no_date_is_not_plausible_and_no_debut_does_not_judge():
    assert not plausible(None, date(2024, 1, 1))
    assert plausible(date(1990, 1, 1), None)


def test_the_file_reads_dates_and_nulls_and_skips_junk(tmp_path):
    (tmp_path / birthdates.BIRTHDATES_FILE).write_text(json.dumps([
        {"fighter": "A", "born": "1990-02-03", "source": "x"},
        {"fighter": "B", "born": None},
        {"fighter": "C", "born": "not a date"},
        {"born": "1990-01-01"},
    ]))
    assert birthdates.load(tmp_path) == [
        BirthDate("A", date(1990, 2, 3), "x"),
        BirthDate("B", None, ""),
    ]


def test_no_file_is_no_corrections(tmp_path):
    assert birthdates.load(tmp_path) == []


def test_a_broken_file_is_ignored(tmp_path):
    (tmp_path / birthdates.BIRTHDATES_FILE).write_text("{not json")
    assert birthdates.load(tmp_path) == []


def test_corrections_are_laid_over_the_ledgers():
    a, b = Ledger(name="A"), Ledger(name="B")
    a.born = b.born = date(1977, 1, 1)
    entries = [BirthDate("A", date(1996, 1, 1)), BirthDate("B", None), BirthDate("Nobody", None)]

    complaints = birthdates.apply({"a": a, "b": b}, entries, resolve=lambda n: n.lower())

    assert a.born == date(1996, 1, 1)
    assert b.born is None
    assert complaints == ["'Nobody' is not a fighter in the data; entry ignored"]
