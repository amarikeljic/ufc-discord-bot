"""Who the current boards leave off as past it, and how a rating moves divisions."""

from __future__ import annotations

from collections import Counter
from datetime import date, timedelta

import pytest

import tests.test_no_hindsight as league
from ufcbot.features.ratings import LEFT, LOSING_RUN, PAST_PRIME, diff
from ufcbot.records import RankedState
from ufcbot.stats import dataset as ds
from ufcbot.stats import strength
from ufcbot.stats.career import Ledger, bmf_division, build_history, is_belt_fight
from ufcbot.stats.rankings import age_on, is_losing_run, is_off_form, is_past_prime, rank_division

TODAY = date(2026, 12, 14)
RECENT = TODAY - timedelta(days=30)

WIN, LOSS = ("win", False), ("loss", False)
TITLE_LOSS = ("loss", True)


def fighter(
    name: str,
    rating: float,
    *,
    age: int = 30,
    last_four: tuple = (WIN, WIN, WIN, WIN),
    champion: bool = False,
    division: str = "Lightweight",
) -> Ledger:
    ledger = Ledger(name=name)
    ledger.elo = rating
    ledger.fights = ledger.wins = 12
    ledger.division = division
    ledger.last_fight = RECENT
    ledger.division_elo[division] = rating
    ledger.division_strength[division] = rating
    ledger.fights_by_division[division] = 12
    ledger.last_fight_by_division[division] = RECENT
    ledger.born = TODAY.replace(year=TODAY.year - age) - timedelta(days=10)
    ledger.last_four = last_four
    if champion:
        ledger.champion_of = division
        ledger.belts_held = (division,)
    return ledger


# -- past prime -----------------------------------------------------------------


def test_an_older_fighter_losing_outside_title_fights_is_past_it():
    """Oliveira at 37: lost to Topuria for the belt, then to Lopes for the BMF belt."""
    assert is_past_prime(fighter("O", 1380, age=37, last_four=(TITLE_LOSS, WIN, WIN, LOSS)), TODAY)


def test_losing_only_for_belts_is_not_past_it():
    """Pereira, Pantoja and Merab each lost two of four, every one for a title."""
    title_runs = (TITLE_LOSS, WIN, TITLE_LOSS, WIN)
    assert not is_past_prime(fighter("P", 1380, age=39, last_four=title_runs), TODAY)


def test_one_non_title_loss_is_enough_to_count_the_run():
    """Holloway has Pereira's four results; one of his losses was not for a belt."""
    assert is_past_prime(fighter("H", 1380, age=35, last_four=(TITLE_LOSS, WIN, LOSS, WIN)), TODAY)


def test_a_young_fighter_in_a_rough_patch_is_not_past_it():
    young = fighter("T", 1280, age=27, last_four=(LOSS, WIN, WIN, LOSS))
    assert not is_past_prime(young, TODAY)
    assert not is_off_form(young, TODAY), "two of four is a rough patch under 35"


def test_three_losses_in_four_is_off_at_any_age():
    """Buckley at 32: one win, then three losses."""
    run = fighter("B", 1300, age=32, last_four=(WIN, LOSS, LOSS, LOSS))
    assert is_losing_run(run) and is_off_form(run, TODAY)
    assert not is_past_prime(run, TODAY), "the age rule is a separate one"


def test_three_title_losses_in_four_still_do_not_count():
    challenger = fighter("C", 1300, age=30, last_four=(TITLE_LOSS, TITLE_LOSS, WIN, TITLE_LOSS))
    assert not is_off_form(challenger, TODAY)


def test_one_title_loss_among_three_still_counts_the_run():
    """Sandhagen: a title loss, but two others outside one."""
    assert is_losing_run(fighter("S", 1300, age=34, last_four=(LOSS, WIN, TITLE_LOSS, LOSS)))


def test_an_older_fighter_who_keeps_winning_is_not_past_it():
    assert not is_past_prime(fighter("G", 1370, age=38, last_four=(WIN, LOSS, WIN, WIN)), TODAY)


def test_no_date_of_birth_never_takes_a_fighter_off():
    veteran = fighter("V", 1300, age=40, last_four=(LOSS, LOSS, LOSS, LOSS))
    veteran.born = None
    assert not is_past_prime(veteran, TODAY)


def test_age_turns_on_the_birthday():
    born = date(1991, 12, 14)
    assert age_on(born, date(2026, 12, 13)) == 34
    assert age_on(born, date(2026, 12, 14)) == 35


def test_the_boards_leave_a_fighter_past_it_off_but_keep_a_champion():
    past = fighter("Past It", 1400, age=37, last_four=(LOSS, WIN, WIN, LOSS))
    champion = fighter("Old Champion", 1350, age=38, last_four=(LOSS, LOSS, WIN, WIN), champion=True)
    young = fighter("Young", 1300)
    ledgers = {"p": past, "c": champion, "y": young}

    board = rank_division(ledgers, "Lightweight", on=TODAY)
    p4p = rank_division(ledgers, None, on=TODAY)

    assert [entry.name for entry in board] == ["Old Champion", "Young"]
    assert "Past It" not in [entry.name for entry in p4p]


@pytest.mark.parametrize(
    ("age", "last_four", "reason"),
    [
        (37, (LOSS, WIN, WIN, LOSS), PAST_PRIME),
        (32, (WIN, LOSS, LOSS, LOSS), LOSING_RUN),
        (38, (LOSS, LOSS, WIN, LOSS), LOSING_RUN),
    ],
)
def test_the_watcher_says_why_a_fighter_left(age, last_four, reason):
    gone = fighter("Gone", 1400, age=age, last_four=last_four)
    previous = {"p": RankedState("p", 1, 1400, RECENT, 1400)}

    change = next(c for c in diff(previous, [], {"p": gone}, on=TODAY) if c.kind == LEFT)

    assert change.reason == reason


def test_the_boards_leave_a_young_fighter_on_a_losing_run_off():
    run = fighter("Losing Run", 1400, age=31, last_four=(LOSS, LOSS, WIN, LOSS))
    young = fighter("Young", 1300)

    board = rank_division({"r": run, "y": young}, "Lightweight", on=TODAY)

    assert [entry.name for entry in board] == ["Young"]


# -- moving divisions -------------------------------------------------------------


def test_belt_fights_count_interim_and_not_the_bmf_belt():
    assert is_belt_fight(True, "UFC Lightweight Title Bout")
    assert is_belt_fight(True, "UFC Interim Heavyweight Title Bout")
    assert not is_belt_fight(True, "UFC BMF Title Bout")
    assert not is_belt_fight(True, "Ultimate Fighter 28 Heavyweight Tournament Title Bout")
    assert not is_belt_fight(False, "Lightweight Bout")


def test_a_bmf_fight_counts_at_the_heavier_division():
    assert bmf_division("Lightweight", "Featherweight") == "Lightweight"
    assert bmf_division("Welterweight", "Welterweight") == "Welterweight"
    assert bmf_division(None, "Lightweight") == "Lightweight"
    assert bmf_division(None, None) is None


def test_a_newcomer_carries_part_of_his_rating_and_the_regulars_do_not_move():
    """A featherweight champion who wins one lightweight fight is not a debutant."""
    featherweight = [("champ", f"fw{i}") for i in range(10)] + [
        (f"fw{i}", f"fw{i + 1}") for i in range(9)
    ]
    lightweight = [("champ", "lw0")] + [(f"lw{i}", f"lw{i + 1}") for i in range(9)]
    bouts = {"Featherweight": featherweight, "Lightweight": lightweight}
    fitted = {division: strength.fit(pairs) for division, pairs in bouts.items()}
    fights: dict[str, Counter[str]] = {}
    for division, pairs in bouts.items():
        for pair in pairs:
            for name in pair:
                fights.setdefault(name, Counter())[division] += 1

    carried = strength.carried_over(fitted, bouts, fights)

    assert carried["Lightweight"]["champ"] > fitted["Lightweight"]["champ"] + 50
    assert carried["Lightweight"]["champ"] < fitted["Featherweight"]["champ"]
    assert carried["Featherweight"] is fitted["Featherweight"], "nobody new there; not refitted"


def test_the_build_counts_a_bmf_fight_and_carries_the_mover(tmp_path, monkeypatch):
    """Lopes beating Oliveira for the BMF belt is a lightweight fight, and the
    rating it earns him there starts from his featherweight one."""
    cards = [
        (f"UFC {n}", f"January {n + 1:02d}, 2025", [
            ("Echo Five", opponent, "W/L", "Featherweight Bout", "KO/TKO", 1, "1:00", 3, (0, 0, 0)),
            ("Alpha One", other, "W/L", "Lightweight Bout", "KO/TKO", 1, "1:00", 3, (0, 0, 0)),
        ])
        for n, (opponent, other) in enumerate(
            [("Foxtrot Six", "Bravo Two"), ("Delta Four", "Charlie Three")] * 3, start=1
        )
    ]
    cards.append(("UFC 9", "June 01, 2025", [
        ("Echo Five", "Alpha One", "W/L", "UFC BMF Title Bout", "KO/TKO", 1, "0:58", 5, (0, 0, 0)),
    ]))
    monkeypatch.setattr(league, "CARDS", cards)
    league.write_league(tmp_path)

    history = build_history(ds.load(tmp_path), keep_snapshots=False)
    mover = history.ledgers["echo five"]

    assert mover.fights_in("Lightweight") == 1
    assert mover.last_fight_in("Lightweight") == date(2025, 6, 1)
    assert "Lightweight" in mover.division_rating, "carried over from featherweight"
    assert mover.rating_in("Lightweight") > mover.strength_in("Lightweight")
    assert history.champions.get("Lightweight") is None, "the BMF belt is not the division's"
    assert mover.born == date(1990, 1, 5)
    assert mover.last_four[-1] == ("win", False)


def test_a_finish_counts_for_more_than_a_decision():
    """Two fighters beat the same opponent; one finished him, one went the distance."""
    bouts = [("finisher", "opponent"), ("decider", "opponent"), ("opponent", "other")]
    plain = strength.fit(bouts)
    weighted = strength.fit(bouts, weights=[strength.FINISH_WEIGHT, 1.0, 1.0])

    assert plain["finisher"] == pytest.approx(plain["decider"])
    assert weighted["finisher"] > weighted["decider"]


def test_weights_are_rescaled_so_the_average_fight_counts_once():
    bouts = [("a", "b"), ("b", "c"), ("c", "a"), ("a", "c")]
    assert strength.fit(bouts, weights=[2.0] * 4) == pytest.approx(strength.fit(bouts))


def test_the_all_time_fit_counts_a_finish_for_more_too(tmp_path, monkeypatch):
    """The finish weighting is on every board, career-wide fit included."""
    cards = [
        ("UFC 1", "January 01, 2025", [
            ("Alpha One", "Charlie Three", "W/L", "Lightweight Bout", "KO/TKO", 1, "1:00", 3, (0, 0, 0)),
            ("Bravo Two", "Delta Four", "W/L", "Lightweight Bout", "Decision - Unanimous", 3, "5:00", 3, (0, 0, 0)),
        ]),
        ("UFC 2", "February 01, 2025", [
            ("Charlie Three", "Delta Four", "W/L", "Lightweight Bout", "Decision - Unanimous", 3, "5:00", 3, (0, 0, 0)),
            ("Delta Four", "Charlie Three", "W/L", "Lightweight Bout", "Decision - Unanimous", 3, "5:00", 3, (0, 0, 0)),
        ]),
    ]
    monkeypatch.setattr(league, "CARDS", cards)
    league.write_league(tmp_path)

    ledgers = build_history(ds.load(tmp_path), keep_snapshots=False).ledgers
    finisher, decider = ledgers["alpha one"], ledgers["bravo two"]

    assert finisher.strength_in("Lightweight") > decider.strength_in("Lightweight")
    assert finisher.strength > decider.strength
    assert finisher.rating_in("Lightweight") > decider.rating_in("Lightweight")


@pytest.mark.parametrize("results", [(), (WIN,), (WIN, LOSS, WIN, WIN, LOSS)])
def test_only_the_last_four_are_kept(results):
    ledger = Ledger(name="X")
    for result, _ in results:
        ledger.record_fight(
            on=RECENT, result=result, method_class="dec", title_fight=False,
            scheduled_rounds=3, total_seconds=900.0, weight_class="Lightweight Bout", opp=None,
        )
    assert ledger.last_four == tuple((r, False) for r, _ in results)[-4:]
