"""Divisions, ratings, the compiled scorer's arithmetic and name matching."""

from __future__ import annotations

import math
from array import array
from datetime import date, timedelta

import pytest

from ufcbot.stats.career import (
    ELO_START,
    NO_REMATCH,
    Ledger,
    Meeting,
    Rematch,
    division_name,
    division_weight,
    pair_key,
    rematch_between,
)
from ufcbot.stats.features import FEATURE_NAMES, _matchup_value, matchup_row
from ufcbot.stats.names import NameIndex
from ufcbot.stats.rankings import (
    divisions_with_fighters,
    is_fading,
    pound_for_pound_on,
    pound_for_pound_rank,
    rank_division,
    rating_on,
    standing,
)
from ufcbot.stats.scorer import Blend, Boost, Linear, Tree

TODAY = date(2026, 9, 18)


@pytest.mark.parametrize(
    ("text", "name", "weight"),
    [
        ("Lightweight Bout", "Lightweight", 155.0),
        ("Light Heavyweight Title Bout", "Light Heavyweight", 205.0),
        ("Women's Flyweight Bout", "Women's Flyweight", 125.0),
        ("Heavyweight", "Heavyweight", 265.0),
    ],
)
def test_divisions_are_read_however_they_are_worded(text, name, weight):
    assert division_name(text) == name
    assert division_weight(text) == weight


def test_light_heavyweight_is_not_read_as_heavyweight():
    assert division_name("Light Heavyweight Bout") != "Heavyweight"


@pytest.mark.parametrize("text", ["Catch Weight Bout", "Open Weight Bout", "", None])
def test_a_fight_at_no_division_has_none(text):
    assert division_name(text) is None
    assert division_weight(text) != division_weight(text), "NaN"


# -- ratings ------------------------------------------------------------------


def rated(
    name: str,
    elo: float,
    *,
    fights: int = 6,
    division: str | None = "Lightweight",
    ago: int = 30,
    strength: float | None = None,
    defences: int = 0,
    titles: int = 0,
) -> Ledger:
    ledger = Ledger(name=name)
    ledger.elo = elo
    ledger.strength = elo if strength is None else strength
    ledger.fights = fights
    ledger.wins = fights
    ledger.division = division
    ledger.last_fight = TODAY - timedelta(days=ago)
    if division:
        # A rating belongs to a division now, and so do the fight count and the
        # date the board reads for staleness. A fixture that set only the career
        # rating would be a fighter who has never fought in the division it says
        # he is in, which the boards correctly refuse to rank.
        ledger.division_elo[division] = elo
        # What the boards rank on, and what pound for pound adds up.
        ledger.division_strength[division] = elo
        ledger.division_earned[division] = elo
        ledger.fights_by_division[division] = fights
        ledger.last_fight_by_division[division] = ledger.last_fight
    if defences:
        # Defences belong to a division now, and a fixture's are of the one
        # it fought in: a count attached to no division would be invisible
        # on the board that asks for it.
        ledger.defences_by_division = ((division or "", defences),)
    ledger.title_wins = titles
    return ledger


def one_fight(result: str, *, method_class: str = "dec", against: float = 1000.0) -> Ledger:
    """A fighter with a single fight on the record, rated from level."""
    led = Ledger(name="X")
    led.record_fight(
        on=TODAY, result=result, method_class=method_class, title_fight=False,
        scheduled_rounds=3, total_seconds=900.0, own=None, opp=None,
        opponent_elo=against, opponent_finish_elo=against,
        opponent_model_elo=against, opponent_model_finish_elo=against,
    )
    return led


def test_a_no_contest_moves_neither_finishing_rating():
    """The guard lived in the caller. A second caller was added for the model's
    rating and did not have one, so a no contest moved that rating and not the
    board's -- quietly, for every fighter with one on their record, and the
    design matrix could not show it because both sides of the comparison had
    the same bug. It belongs in the step itself."""
    led = one_fight("nc")

    assert led.finish_elo == ELO_START
    assert led.model_finish_elo == ELO_START
    assert led.elo == ELO_START
    assert led.model_elo == ELO_START


def test_the_boards_rating_and_the_models_move_at_their_own_rates():
    """Two systems walked over the same fights. The boards keep the spread every
    constant quoted in rating points was set against; the model gets the K that
    rolling origin put ahead of it."""
    from ufcbot.stats.career import ELO_K, MODEL_ELO_K

    led = one_fight("win")

    assert MODEL_ELO_K != ELO_K, "two constants, or there is no point to any of this"
    assert led.elo > ELO_START and led.model_elo > ELO_START
    # From level against a level opponent the expected score is a half either
    # way, so the two moves differ by exactly the ratio of their K.
    assert (led.model_elo - ELO_START) == pytest.approx(
        (led.elo - ELO_START) * MODEL_ELO_K / ELO_K
    )


def test_a_finish_moves_the_rating_further_in_both_systems():
    """The finish bonus is a ratio, so it survives the change of K rather than
    being absorbed by it."""
    decision, finish = one_fight("win"), one_fight("win", method_class="ko")

    assert finish.elo > decision.elo
    assert finish.model_elo > decision.model_elo


def test_quality_of_opposition_is_remembered_on_both_scales():
    """The model reads its own ratings for who a fighter has faced too, not the
    boards'. Mixing the two would feed it a rating gap measured in one unit
    against opposition measured in another."""
    led = one_fight("win", against=1300.0)

    assert led.avg_opponent_elo == 1300.0
    assert led.avg_model_opponent_elo == 1300.0
    assert led.best_win == 1300.0
    assert led.model_best_win == 1300.0
    assert led.avg_model_lost_to_elo != led.avg_model_lost_to_elo, "no losses yet, so not a number"


def test_a_win_over_a_better_fighter_moves_the_rating_further():
    underdog, favourite = Ledger(name="under"), Ledger(name="fav")
    underdog.elo = 1400.0
    favourite.elo = 1700.0

    underdog.record_fight(
        on=TODAY, result="win", method_class="dec", title_fight=False, scheduled_rounds=3,
        total_seconds=900.0, own=None, opp=None, opponent_elo=1700.0,
    )
    easy = Ledger(name="easy")
    easy.elo = 1400.0
    easy.record_fight(
        on=TODAY, result="win", method_class="dec", title_fight=False, scheduled_rounds=3,
        total_seconds=900.0, own=None, opp=None, opponent_elo=1200.0,
    )

    assert underdog.elo > easy.elo


def test_a_no_contest_does_not_move_the_rating():
    ledger = Ledger(name="x")
    before = ledger.elo
    ledger.record_fight(
        on=TODAY, result="nc", method_class="other", title_fight=False, scheduled_rounds=3,
        total_seconds=300.0, own=None, opp=None, opponent_elo=1600.0,
    )
    assert ledger.elo == before


def test_the_division_follows_the_most_recent_fight_at_a_limit():
    ledger = Ledger(name="x")
    common = {
        "on": TODAY, "result": "win", "method_class": "dec", "title_fight": False,
        "scheduled_rounds": 3, "total_seconds": 900.0, "own": None, "opp": None,
    }
    ledger.record_fight(weight_class="Lightweight Bout", **common)
    ledger.record_fight(weight_class="Welterweight Bout", **common)
    assert ledger.division == "Welterweight"

    ledger.record_fight(weight_class="Catch Weight Bout", **common)
    assert ledger.division == "Welterweight", "a catchweight says nothing about where they belong"


def test_rankings_are_ordered_by_rating():
    ledgers = {"a": rated("A", 1700), "b": rated("B", 1500), "c": rated("C", 1600)}
    assert [e.name for e in rank_division(ledgers, "Lightweight", on=TODAY)] == ["A", "C", "B"]


def test_the_inactive_are_not_ranked_and_newcomers_are():
    """Two fights are enough: a newcomer is ranked on what the fit makes of a
    short record, and being away eighteen months is what takes a fighter off."""
    ledgers = {
        "a": rated("Active", 1700),
        "b": rated("Retired", 1900, ago=1200),
        "c": rated("Newcomer", 1800, fights=2),
    }
    assert [e.name for e in rank_division(ledgers, "Lightweight", on=TODAY)] == ["Newcomer", "Active"]


def test_the_womens_divisions_can_be_left_out():
    ledgers = {
        "a": rated("Man", 1600),
        "b": rated("Woman", 1900, division="Women's Flyweight"),
    }
    assert [e.name for e in rank_division(ledgers, None, on=TODAY)] == ["Woman", "Man"]
    assert [e.name for e in rank_division(ledgers, None, on=TODAY, include_women=False)] == ["Man"]
    assert divisions_with_fighters(ledgers, on=TODAY, include_women=False) == ["Lightweight"]


# -- the compiled scorer -------------------------------------------------------


def stump(threshold: float, left_value: float, right_value: float, *, feature: int = 0) -> Tree:
    """One split: left when the feature is at or below the threshold."""
    return Tree(
        feature=array("i", [feature, 0, 0]),
        threshold=array("d", [threshold, 0.0, 0.0]),
        left=array("I", [1, 0, 0]),
        right=array("I", [2, 0, 0]),
        value=array("d", [0.0, left_value, right_value]),
        leaf=bytes([0, 1, 1]),
        missing_left=bytes([1, 0, 0]),
    )


def test_a_tree_walks_to_the_leaf_the_value_belongs_to():
    tree = stump(0.5, -1.0, 1.0)
    assert tree.leaf_value([0.0]) == -1.0
    assert tree.leaf_value([0.9]) == 1.0


def test_a_missing_value_takes_the_branch_training_chose():
    tree = stump(0.5, -1.0, 1.0)
    assert tree.leaf_value([float("nan")]) == -1.0


def test_a_blend_with_no_boosted_half_is_the_linear_half():
    """At a weight of zero the boosted half is never fitted, so there is no
    boosting to carry and nothing to multiply by nothing. The winner model ships
    this way; see WINNER_BOOST_WEIGHT."""
    linear = Linear(
        medians=[0.0], means=[0.0], scales=[1.0], coefficients=[[2.0]],
        intercepts=[0.5], classes=[0, 1],
    )
    from ufcbot.stats.scorer import _sigmoid

    blend = Blend(boost_weight=0.0, boost=None, linear=linear, width=2)

    assert blend.probabilities([1.0])[1] == pytest.approx(_sigmoid(2.5), abs=1e-12)


def test_the_winner_model_fits_no_boosted_half_and_the_method_model_does():
    """The two weights are separate measurements that came out differently, so a
    change to one must not quietly follow the other. This is the guard against
    somebody reconciling them."""
    import numpy as np

    from ufcbot.stats.model import (
        METHOD_BOOST_WEIGHT,
        WINNER_BOOST_WEIGHT,
        BlendModel,
        MethodModel,
    )

    rng = np.random.default_rng(0)
    X = rng.normal(size=(400, 3))
    winner = BlendModel().fit(X, (X[:, 0] > 0).astype(int))
    method = MethodModel().fit(X, rng.integers(0, 4, size=400))

    assert WINNER_BOOST_WEIGHT == 0.0 and winner.boost_ is None
    # The method model is three binary stages now, so its boosted halves live
    # on those rather than on it.
    assert METHOD_BOOST_WEIGHT > 0.0 and method.decision_.boost_ is not None

    # And the winner model is then exactly its logistic half, not merely close.
    assert np.array_equal(
        winner.predict_proba(X)[:, 1], winner.linear_.predict_proba(X)[:, 1]
    )


def method_training(n=400, seed=0):
    """Rows whose method is decided by one column, so a fit has something to find."""
    import numpy as np

    rng = np.random.default_rng(seed)
    X = rng.normal(size=(n, 3))
    # Column 0 drives finish-versus-decision, column 1 drives which kind.
    y = np.where(
        X[:, 0] > 0,
        np.where(X[:, 1] > 0, 0, 1),   # ko, sub
        np.where(X[:, 1] > 0, 2, 3),   # dec_u, dec_s
    )
    return X, y


def test_the_distance_call_counts_both_corners():
    """Whether a fight reaches the judges is a fact about the fight, not about
    either man, so it adds up the decision routes on both sides. It is also the
    most trustworthy thing the method model says -- right 61.4% against a 49.7%
    base rate, where naming which of four methods is right 49.6%."""
    from ufcbot.stats.prediction import Prediction

    pick = Prediction(fighter_a="A", fighter_b="B", prob_a=0.6)
    pick.methods_a = {"ko": 0.20, "sub": 0.05, "dec_u": 0.30, "dec_s": 0.05}
    pick.methods_b = {"ko": 0.10, "sub": 0.05, "dec_u": 0.20, "dec_s": 0.05}

    assert pick.goes_to_judges == pytest.approx(0.30 + 0.05 + 0.20 + 0.05)
    assert pick.goes_to_judges == pytest.approx(1 - (0.20 + 0.05 + 0.10 + 0.05))


def test_a_prediction_with_no_methods_sends_nobody_to_the_judges():
    """A model trained without the method half leaves these empty, and the card
    has to render anyway."""
    from ufcbot.stats.prediction import Prediction

    assert Prediction(fighter_a="A", fighter_b="B", prob_a=0.6).goes_to_judges == 0.0


def test_the_four_methods_always_sum_to_one():
    """They are multiplied down a tree rather than produced together, so nothing
    normalises them afterwards. If the arithmetic is wrong this is where it
    shows."""
    import numpy as np

    from ufcbot.stats.model import MethodModel

    X, y = method_training()
    p = MethodModel().fit(X, y).predict_proba(X)

    assert p.shape == (len(X), 4)
    assert np.allclose(p.sum(axis=1), 1.0)
    assert (p >= 0).all()


def test_the_stages_are_asked_in_the_right_order():
    """A fight the model is sure reaches the judges must put nearly nothing on a
    knockout, whatever it thinks of submissions."""
    import numpy as np

    from ufcbot.stats.model import DEC_S, DEC_U, KO, SUB, MethodModel

    X, y = method_training()
    model = MethodModel().fit(X, y)
    p = model.predict_proba(X)
    judges = p[:, DEC_U] + p[:, DEC_S]
    finishes = p[:, KO] + p[:, SUB]

    assert np.allclose(judges + finishes, 1.0)
    # The rows the fit should be most sure about are the extreme ones.
    sure_decision = X[:, 0].argmin()
    assert judges[sure_decision] > 0.8


def test_a_branch_with_nothing_to_learn_from_does_not_fall_over():
    """An early rolling-origin window can hold no finishes at all. The stage is
    skipped, and the branch has to come back as zero rather than as a crash or
    a NaN."""
    import numpy as np

    from ufcbot.stats.model import DEC_U, MethodModel

    X, y = method_training()
    decisions_only = y >= 2

    model = MethodModel().fit(X[decisions_only], y[decisions_only])
    p = model.predict_proba(X)

    assert model.submission_ is None, "there were no finishes to ask about"
    assert np.allclose(p.sum(axis=1), 1.0)
    assert p[:, DEC_U].sum() > 0


def test_the_compiled_tree_multiplies_the_three_stages_together():
    """The compiled form has no scikit-learn in it and rebuilds the four numbers
    by hand, so the arithmetic is worth pinning down: 80% to the judges, a
    quarter of finishes being submissions, decisions split down the middle."""
    from ufcbot.stats.scorer import StagedMethod

    def says(p):
        return Blend(
            boost_weight=0.0,
            boost=None,
            linear=Linear(medians=[0.0], means=[0.0], scales=[1.0],
                          coefficients=[[0.0]], intercepts=[math.log(p / (1 - p))],
                          classes=[0, 1]),
            width=2,
        )

    staged = StagedMethod(decision=says(0.8), submission=says(0.25), split=says(0.5))
    ko, sub, dec_u, dec_s = staged.probabilities([1.0])

    assert ko == pytest.approx(0.2 * 0.75)
    assert sub == pytest.approx(0.2 * 0.25)
    assert dec_u == pytest.approx(0.8 * 0.5)
    assert dec_s == pytest.approx(0.8 * 0.5)
    assert ko + sub + dec_u + dec_s == pytest.approx(1.0)


def test_the_blend_averages_the_two_models_the_way_they_were_fitted():
    boost = Boost(baseline=[0.0], stages=[[stump(0.5, -10.0, 10.0)]], classes=[0, 1])
    linear = Linear(
        medians=[0.0], means=[0.0], scales=[1.0], coefficients=[[0.0]], intercepts=[0.0], classes=[0, 1]
    )
    blend = Blend(boost_weight=0.5, boost=boost, linear=linear, width=2)

    # Boosting is all but certain, the linear half is a coin flip, so the blend
    # sits halfway between the two.
    from ufcbot.stats.scorer import _sigmoid

    expected = 0.5 * _sigmoid(10.0) + 0.5 * 0.5
    assert blend.probabilities([1.0])[1] == pytest.approx(expected, abs=1e-9)
    assert 0.74 < blend.probabilities([1.0])[1] < 0.75
    assert sum(blend.probabilities([1.0])) == pytest.approx(1.0)


# -- matchup features ----------------------------------------------------------


def test_a_matchup_value_is_missing_when_either_side_is():
    assert _matchup_value("scaled", float("nan"), 0.5) != _matchup_value("scaled", float("nan"), 0.5)


def test_strikes_expected_falls_as_the_opponents_defence_rises():
    weak = _matchup_value("scaled", 5.0, 0.4)
    strong = _matchup_value("scaled", 5.0, 0.7)
    assert weak > strong


def test_a_row_has_one_value_per_feature_name():
    empty = Ledger(name="_")
    from ufcbot.stats.features import fighter_features

    side = fighter_features(empty, None, TODAY)
    row = matchup_row(side, side, title_fight=False, scheduled_rounds=3, weight_class="Lightweight")
    assert len(row) == len(FEATURE_NAMES)


# -- name matching -------------------------------------------------------------


def test_a_name_is_found_from_its_start_or_its_surname():
    index = NameIndex(["Alexander Volkanovski", "Jon Jones", "Alexa Grasso"])
    assert index.suggest("volk") == ["Alexander Volkanovski"]
    assert index.suggest("jones") == ["Jon Jones"]


def test_a_misspelling_still_finds_the_fighter():
    index = NameIndex(["Islam Makhachev", "Jon Jones"])
    assert index.suggest("makchacev") == ["Islam Makhachev"]


def test_nothing_is_suggested_for_nonsense():
    assert NameIndex(["Jon Jones"]).suggest("xyzq") == []


# -- where a fighter stands ----------------------------------------------------


def test_a_fighters_place_in_their_division_and_overall():
    ledgers = {
        "champ": rated("Champ", 1300),
        "second": rated("Second", 1250),
        "small": rated("Small", 1280, division="Flyweight"),
    }

    place = standing(ledgers, "second", on=TODAY)
    assert (place.rank, place.division) == (2, "Lightweight")
    # Across every division, the flyweight sits between the two lightweights.
    assert pound_for_pound_rank(ledgers, "second", on=TODAY).rank == 3
    assert pound_for_pound_rank(ledgers, "small", on=TODAY).rank == 2


def test_someone_ranked_deeper_than_a_board_prints_still_gets_a_number():
    """The boards stop at fifteen; a profile should not say nothing about the
    sixteenth-best fighter in a division."""
    ledgers = {f"f{i}": rated(f"Fighter {i}", 1400 - 20 * i) for i in range(40)}

    place = standing(ledgers, "f30", on=TODAY)
    assert (place.rank, place.division) == (31, "Lightweight")
    assert pound_for_pound_rank(ledgers, "f30", on=TODAY).rank == 31


def test_an_unranked_fighter_has_no_place():
    ledgers = {
        "retired": rated("Retired", 1400, ago=1200),
        "nodivision": rated("Catchweight Only", 1350, division=None),
    }
    for key in ledgers:
        assert standing(ledgers, key, on=TODAY) is None, key
    assert pound_for_pound_rank(ledgers, "retired", on=TODAY) is None


def test_a_one_fight_rookie_has_no_place_and_a_two_fight_one_does():
    rookie = {"rookie": rated("Rookie", 1300, fights=1)}
    assert standing(rookie, "rookie", on=TODAY) is None
    assert pound_for_pound_rank(rookie, "rookie", on=TODAY) is None
    second = {"second": rated("Second Fight", 1300, fights=2)}
    assert standing(second, "second", on=TODAY).rank == 1


def test_a_fighter_nobody_has_heard_of_has_no_place():
    assert standing({}, "who", on=TODAY) is None
    assert pound_for_pound_rank({}, "who", on=TODAY) is None


# -- a rating fades while a fighter is not defending it --------------------------


def test_a_rating_holds_through_an_ordinary_gap_between_fights():
    """Fighters go most of a year between bouts all the time; that is not a layoff."""
    for days in (30, 200, 364):
        assert rating_on(rated("X", 1300, ago=days), TODAY) == 1300


def test_a_long_layoff_fades_the_margin_the_fighter_built():
    year_out = rating_on(rated("X", 1300, ago=365 + 365), TODAY)
    half_out = rating_on(rated("X", 1300, ago=365 + 182), TODAY)

    # A year past the grace period halves what they hold over the start.
    assert year_out == 1150
    assert 1150 < half_out < 1300
    assert is_fading(rated("X", 1300, ago=400), TODAY)
    assert not is_fading(rated("X", 1300, ago=300), TODAY)


def test_fading_never_drags_a_fighter_below_where_they_started():
    """Only the margin fades, so sitting still cannot make someone worse than a debutant."""
    assert rating_on(rated("X", 900, ago=365 + 365), TODAY) == 950
    assert rating_on(rated("X", 1000, ago=365 + 365), TODAY) == 1000


def test_a_retired_fighter_stops_outranking_the_division_he_left():
    """The case this was built for: a great fighter long gone, still sitting above
    the man who actually holds the division now.

    Two rules share the work. Fading closes the gap while he is away; the cut
    takes him off once he has been away too long to count as a fighter at all.
    """
    champ = rated("Current Champ", 1170, ago=99)

    def board(ago: int) -> list[str]:
        ledgers = {"gone": rated("Retired Great", 1296, ago=ago), "champ": champ}
        return [entry.name for entry in rank_division(ledgers, "Lightweight", on=TODAY)]

    assert board(100) == ["Retired Great", "Current Champ"], "recently active: he is simply better"
    assert rating_on(rated("Retired Great", 1296, ago=500), TODAY) < 1296, "away a year and more: fading"
    assert board(600) == ["Current Champ"], "away too long to rank at all"


# -- ratings too close to separate share a rank ----------------------------------


def test_every_fighter_gets_a_place_of_their_own():
    """Fighters within a few points used to share one, on the argument that a
    gap that small is inside the noise of a single result. The board still had
    to print one of them above the other, so it was claiming an order and
    disclaiming it on the same line."""
    ledgers = {
        "a": rated("Clear", 1250),
        "b": rated("Close", 1188),
        "c": rated("Closer", 1186),
    }
    board = rank_division(ledgers, "Lightweight", on=TODAY)

    assert [entry.rank for entry in board] == [1, 2, 3]


def test_the_same_rating_goes_to_whoever_showed_it_most_recently():
    """The first version of this rule went the other way -- longest holder
    first, on the grounds that nobody had taken the number off him -- and it
    fought the fade. A board that eases absent fighters down was lifting them
    back up over men who had just fought, and did so in eight of the nine ties
    on the real boards. Sorting on the name instead would order them
    alphabetically, which is about their parents."""
    ledgers = {
        "late": rated("Zane Newcomer", 1150, ago=10),
        "early": rated("Adam Holder", 1150, ago=300),
    }
    board = rank_division(ledgers, "Lightweight", on=TODAY)

    assert [entry.name for entry in board] == ["Zane Newcomer", "Adam Holder"]
    assert [entry.rank for entry in board] == [1, 2]
    assert board[0].rating == board[1].rating, "the ratings really are equal"


def test_a_board_comes_back_the_same_way_twice():
    """The change watcher compares one board against the last, so an arbitrary
    order among equals would announce moves that never happened."""
    ledgers = {"a": rated("Zoe", 1200), "b": rated("Adam", 1200)}
    once = [entry.name for entry in rank_division(ledgers, "Lightweight", on=TODAY)]
    again = [entry.name for entry in rank_division(dict(reversed(ledgers.items())), "Lightweight", on=TODAY)]

    assert once == again == ["Adam", "Zoe"]


# -- what has passed between these two ----------------------------------------------


def test_two_strangers_have_no_history():
    assert rematch_between({}, "a", "b", TODAY) is NO_REMATCH


def test_the_record_reads_the_same_whichever_way_the_pair_is_named():
    """It is stored once per pair, under the sorted names, so the answer cannot
    depend on which corner happens to be listed first."""
    meetings = {pair_key("zoe", "adam"): Meeting(fights=3, first_wins=2, second_wins=1, last_on=date(2025, 1, 1))}

    adam = rematch_between(meetings, "adam", "zoe", TODAY)
    zoe = rematch_between(meetings, "zoe", "adam", TODAY)

    assert (adam.wins, adam.losses) == (2, 1), "adam sorts first and won two"
    assert (zoe.wins, zoe.losses) == (1, 2)
    assert adam.meetings == zoe.meetings == 3
    assert adam.days_since == zoe.days_since


def test_swapping_a_rematch_turns_it_round():
    original = Rematch(meetings=2, wins=2, losses=0, days_since=400.0)
    other = original.swapped()

    assert (other.wins, other.losses) == (0, 2)
    assert other.meetings == 2 and other.days_since == 400.0
    assert other.swapped() == original


def test_how_long_ago_they_met_is_measured_to_the_fight_being_predicted():
    meetings = {pair_key("a", "b"): Meeting(fights=1, first_wins=1, last_on=TODAY - timedelta(days=500))}

    assert rematch_between(meetings, "a", "b", TODAY).days_since == 500.0


def test_a_pair_that_drew_has_met_without_either_winning():
    meetings = {pair_key("a", "b"): Meeting(fights=1, last_on=TODAY)}
    met = rematch_between(meetings, "a", "b", TODAY)

    assert met.meetings == 1 and met.wins == 0 and met.losses == 0


def test_the_rematch_lands_in_the_row_and_mirrors_with_it():
    """A mirrored row swaps the fighters, so it has to swap their history too,
    or the model learns that the first corner tends to have beaten the second."""
    from ufcbot.stats.features import fighter_features

    side = fighter_features(Ledger(name="_"), None, TODAY)
    met = Rematch(meetings=2, wins=2, losses=0, days_since=400.0)
    ctx = {"title_fight": False, "scheduled_rounds": 3, "weight_class": "Lightweight"}

    forward = matchup_row(side, side, **ctx, rematch=met)
    mirrored = matchup_row(side, side, **ctx, rematch=met.swapped())

    assert len(forward) == len(FEATURE_NAMES)
    tail = dict(zip(FEATURE_NAMES[-4:], forward[-4:]))
    assert tail == {"prior_meetings": 2.0, "prior_wins": 2.0, "prior_losses": 0.0, "days_since_meeting": 400.0}
    assert mirrored[-3:-1] == [0.0, 2.0], "wins and losses change hands"


def test_a_first_meeting_is_zeros_rather_than_missing():
    """Most fights are first meetings, so this is the common row: a count of
    nothing, not an absent value the model has to interpret."""
    from ufcbot.stats.features import fighter_features

    side = fighter_features(Ledger(name="_"), None, TODAY)
    row = matchup_row(side, side, title_fight=False, scheduled_rounds=3, weight_class="Lightweight")

    assert row[-4:-1] == [0.0, 0.0, 0.0]
    assert row[-1] != row[-1], "never met, so there is no time since"


# -- what the service holds on to ------------------------------------------------


def a_service(tmp_path):
    from ufcbot.stats.names import NameIndex
    from ufcbot.stats.service import StatsService

    service = StatsService(tmp_path, tmp_path)
    service.names = NameIndex(["Arnold Allen", "Aaron Pico"])
    return service


def with_a_newcomer(tmp_path):
    """A service that knows one UFC fighter and one man who has never been in it."""
    from ufcbot.stats.names import NameIndex
    from ufcbot.stats.worker import CareerData

    service = a_service(tmp_path)
    service.names = NameIndex(["Arnold Allen", "Fresh Signing"])
    veteran = rated("Arnold Allen", 1180, fights=12, division="Featherweight")
    service.careers = CareerData(
        ledgers={"arnold allen": veteran},
        graph_standing={"fresh signing": (1240.0, 18)},
    )
    return service  # ready follows from careers being set


def test_a_fighter_the_ufc_has_not_seen_still_has_a_record_somewhere(tmp_path):
    """No UFC ledger means no UFC features, which the model imputes. What the
    stand-in carries is the rating earned everywhere else, which is the whole
    reason a debut can be called at all."""
    service = with_a_newcomer(tmp_path)

    stand_in = service._newcomer("Fresh Signing")

    assert stand_in is not None
    assert stand_in.ledger.graph_elo == 1240.0
    assert stand_in.ledger.graph_fights == 18
    assert stand_in.ledger.fights == 0, "the UFC really has not seen him"
    assert stand_in.info is None


def test_a_name_nobody_has_heard_of_is_still_nobody(tmp_path):
    """Without a professional record there is nothing here the model has not
    already got from the opponent."""
    service = with_a_newcomer(tmp_path)

    assert service._newcomer("Someone Entirely Invented") is None


def test_two_debutants_are_not_worth_calling(tmp_path):
    """A fight between two men the UFC has never seen comes out at exactly 50.0%
    over the fifty such fights in the holdout -- a coin flip -- and the model is
    no less confident for it, so a pick would be stated as firmly as any other
    and be wrong half the time."""
    service = with_a_newcomer(tmp_path)
    service.careers.graph_standing["other newcomer"] = (1190.0, 11)
    service.names = __import__(
        "ufcbot.stats.names", fromlist=["NameIndex"]
    ).NameIndex(["Arnold Allen", "Fresh Signing", "Other Newcomer"])
    service.model = object()  # far enough in to reach the gate

    assert service.predict("Fresh Signing", "Other Newcomer") is None


def test_the_graph_keeps_only_newcomers_worth_keeping():
    """Every fighter remembered is weight carried for the life of the process,
    and at one professional fight it is 32,050 of them. Nobody arrives in the
    UFC on a 2-0 record."""
    from ufcbot.stats.graph import Graph

    graph = Graph(fights=[])
    graph.rating.update({"veteran": 1200.0, "journeyman": 980.0, "barely": 1010.0})
    graph.seen.update({"veteran": 20, "journeyman": 8, "barely": 2})

    kept = graph.newcomers({"veteran"})

    assert set(kept) == {"journeyman"}, "the UFC fighter and the 2-fight man both left out"
    assert kept["journeyman"] == (980.0, 8)


def test_the_name_cache_cannot_be_grown_without_limit(tmp_path):
    """Every name a command is given is remembered, matched or not, and the only
    thing that emptied it was a dataset refresh. A person typing is not a reason
    for the bot to keep growing between them."""
    from ufcbot.stats.service import NAME_CACHE

    service = a_service(tmp_path)
    for i in range(NAME_CACHE * 2 + 5):
        service.resolve(f"nobody {i}")

    assert len(service._resolved) <= NAME_CACHE
    assert service.resolve("Arnold Allen") is not None, "still answering after the sweep"


async def test_one_failed_spawn_does_not_condemn_the_bot_to_training_in_process(tmp_path, monkeypatch):
    """Training in the bot's own process leaves pandas and scikit-learn resident
    for good -- about 150 MB that only a restart gives back -- so a machine
    briefly out of handles must not decide it for the life of the bot."""
    from ufcbot.stats import service as service_module
    from ufcbot.stats.service import SPAWN_ATTEMPTS

    service = a_service(tmp_path)
    attempts, in_process = [], []

    def spawning(**kwargs):
        attempts.append(1)
        raise OSError("no handles")

    monkeypatch.setattr(service_module, "ProcessPoolExecutor", spawning)
    monkeypatch.setattr(
        service_module.asyncio, "to_thread",
        lambda call, *a, **k: _done(in_process.append(1)),
    )

    for _ in range(SPAWN_ATTEMPTS):
        await service._run_refresh(force_retrain=False)

    assert len(attempts) == SPAWN_ATTEMPTS, "it kept asking for a worker"
    assert len(in_process) == SPAWN_ATTEMPTS, "and fell back each time"

    # Only once it has failed this many times in a row does it stop trying.
    await service._run_refresh(force_retrain=False)
    assert len(attempts) == SPAWN_ATTEMPTS, "stopped asking after the third failure"
    assert len(in_process) == SPAWN_ATTEMPTS + 1


async def _done(value=None):
    return value


# -- the all-time boards -----------------------------------------------------------


def test_a_retired_fighter_is_off_the_current_board_and_top_of_the_all_time_one():
    """The whole difference between the two boards. A rating is what a fighter
    earned, and retiring does not unearn it -- but a list of who is best now
    should not be topped by someone who has stopped."""
    from ufcbot.stats.rankings import all_time

    retired = rated("Georges St-Pierre", 1260, fights=22, division="Welterweight", ago=3000)
    active = rated("Kamaru Usman", 1171, fights=20, division="Welterweight", ago=60)
    ledgers = {"gsp": retired, "usman": active}

    now = [e.name for e in rank_division(ledgers, "Welterweight", on=TODAY)]
    ever = [e.name for e in all_time(ledgers, "Welterweight")]

    assert now == ["Kamaru Usman"], "nine years out, so not a current ranking"
    assert ever[0] == "Georges St-Pierre"


def test_the_all_time_board_does_not_fade_a_career_for_a_layoff():
    """The current board halves what an idle fighter holds over the starting
    rating. Doing that here would rank the dead by how long they have been dead."""
    from ufcbot.stats.rankings import all_time, career_score

    led = rated("Khabib Nurmagomedov", 1207, fights=13, division="Lightweight", ago=2500)
    entry = all_time({"khabib": led}, "Lightweight")[0]

    assert entry.rating == career_score(led), "scored as a career, not faded"
    assert rating_on(led, TODAY) < 1207, "the current board does fade it"


def test_a_career_is_not_judged_on_the_rating_it_ended_with():
    """Anderson Silva gave back 120 points going 1-6 at the end. Judging a career
    on its last day is judging it on its decline, and the fitted strength reads
    the whole record rather than where it stopped."""
    from ufcbot.stats.rankings import career_score

    declined = rated("Anderson Silva", 1096, fights=25)
    declined.strength = 1216
    steady = rated("Someone Else", 1150, fights=12)
    steady.strength = 1150

    assert career_score(declined) > career_score(steady)


def test_beating_the_same_man_for_the_belt_outranks_the_longer_career():
    """Volkanovski beat Holloway three times for the featherweight title and the
    rating still had Holloway above him, because a rating adds up every result
    and a longer career adds up more of them. What it was missing is the belt."""
    from ufcbot.stats.rankings import all_time

    volk = rated("Volkanovski", 1186, fights=18, division="Featherweight",
                 strength=1186, defences=5, titles=8)
    holloway = rated("Holloway", 1206, fights=33, division="Featherweight",
                     strength=1206, defences=3, titles=5)

    assert holloway.strength > volk.strength, "the rating alone has it the wrong way round"
    assert [e.name for e in all_time({"v": volk, "h": holloway}, "Featherweight")][0] == "Volkanovski"


def test_an_all_time_score_is_not_on_the_rating_scale():
    """The all-time number used to be in rating points, and the gap between a
    fighter's two numbers got read as a rise: Evloev showed 1160 on the current
    board and 1257 all time, and the 97 between them were not 97 points of
    anything. Two figures on their own scale cannot be read against a rating."""
    from ufcbot.stats.rankings import career_score

    best = rated("Jon Jones", 1300, fights=22, strength=1546, defences=12, titles=14)
    ordinary = rated("Journeyman", 1030, fights=12, strength=1045)
    poor = rated("Also Ran", 900, fights=12, strength=900)

    assert career_score(best) == 88
    assert career_score(ordinary) == 5
    assert career_score(poor) == 0, "floored rather than negative"


def test_nothing_caps_a_career_score():
    """It is not a mark out of a hundred -- nothing in the formula bounds it, so
    whoever eventually passes Jones goes over 100 rather than piling up against
    a ceiling the scale was never given."""
    from ufcbot.stats.rankings import career_score

    beyond = rated("Someone Better", 1400, fights=30, strength=1600, defences=16, titles=18)

    assert career_score(beyond) > 100


def test_defences_are_counted_against_the_division_they_happened_in():
    """Jones defended at light heavyweight eleven times and at heavyweight once.
    A career twelve on the light heavyweight board credits that division with a
    reign it never saw."""
    jones = Ledger(name="Jon Jones")
    jones.defences_by_division = (("Heavyweight", 1), ("Light Heavyweight", 11))

    assert jones.defences_in("Light Heavyweight") == 11
    assert jones.defences_in("Heavyweight") == 1
    assert jones.defences_in("Welterweight") == 0
    assert jones.defences_in(None) == 12, "pound for pound counts any belt"
    assert jones.title_defences == 12, "and a career is scored on all of them"


def test_an_all_time_board_lists_a_fighter_where_they_fought_most():
    """St-Pierre finished at middleweight after twenty-one welterweight fights.
    Asked what someone did over a career, the last fight is the wrong one."""
    from ufcbot.stats.rankings import all_time

    led = rated("Georges St-Pierre", 1260, fights=22, division="Middleweight", ago=3000)
    led.home_division = "Welterweight"
    # Twenty-one at welterweight and the last at middleweight, which is the
    # whole of what this is about. The board scores the division it is about,
    # so the fights have to be in the division they happened in.
    led.fights_by_division = {"Welterweight": 21, "Middleweight": 1}
    led.division_strength = {"Welterweight": 1260, "Middleweight": 1260}
    led.last_fight_by_division = {
        "Welterweight": led.last_fight - timedelta(days=400),
        "Middleweight": led.last_fight,
    }

    assert [e.name for e in all_time({"gsp": led}, "Welterweight")] == ["Georges St-Pierre"]
    assert all_time({"gsp": led}, "Middleweight") == [], "not where he belongs"
    assert all_time({"gsp": led}, None)[0].division == "Welterweight", "named by it too"


def test_the_all_time_board_asks_for_more_of_a_career_than_the_current_one():
    from ufcbot.stats.rankings import all_time

    brief = rated("Debutant", 1300, fights=2, division="Lightweight", ago=30)

    assert rank_division({"d": brief}, "Lightweight", on=TODAY), "enough for the current board"
    assert all_time({"d": brief}, "Lightweight") == [], "not enough for an all-time one"


def test_an_interim_belt_is_not_the_belt():
    """Poirier and Gaethje each won interim lightweight titles between Khabib's
    defences. Counted as title changes they put someone else in the chair, and
    handed his three defences back to him as four separate reigns."""
    from ufcbot.stats.career import is_lineal_title

    assert is_lineal_title(True, "UFC Lightweight Title Bout")
    assert not is_lineal_title(True, "UFC Interim Lightweight Title Bout")


def test_a_tournament_final_is_not_a_title_defence():
    """ufcstats flags the Ultimate Fighter finals as title fights, and they
    normalise to a real division, so they land in the middle of its lineage."""
    from ufcbot.stats.career import is_lineal_title

    assert not is_lineal_title(True, "Ultimate Fighter 27 Lightweight Tournament Title Bout")
    assert not is_lineal_title(False, "UFC Lightweight Bout"), "not a title fight at all"


def test_a_career_is_scored_on_the_fitted_strength_not_the_running_rating():
    """The running rating starts everybody in the middle and takes a career to
    leave it, so every summary of it pays for length: ten more fights were worth
    nearly twice what ten points of win rate were. The fitted strength has no
    starting point, and the all-time boards rank on that."""
    from ufcbot.stats.rankings import career_score

    short_and_good = rated("Khabib", 1193, fights=13)
    short_and_good.strength = 1276
    long_and_decent = rated("Journeyman", 1212, fights=37)
    long_and_decent.strength = 1150

    assert long_and_decent.elo > short_and_good.elo, "the running rating has it this way"
    assert career_score(short_and_good) > career_score(long_and_decent)


def test_the_belt_goes_to_the_last_title_fight_won_not_the_last_lineal_one():
    """The data only ever says someone won a title. It never says a champion
    vacated, was stripped, or was elevated from interim, so the lineal chain
    alone leaves the belt wherever it was last won outright. Aspinall vs Gane
    was a no contest and Aspinall then vacated, which left the heavyweight belt
    sitting with Jon Jones from two years earlier."""
    from ufcbot.stats.career import is_lineal_title

    # The marker follows every title fight; the defence count follows only these.
    assert is_lineal_title(True, "UFC Heavyweight Title Bout")
    assert not is_lineal_title(True, "UFC Interim Heavyweight Title Bout")


def test_a_belt_held_only_as_interim_still_counts_as_having_held_one():
    """Both of Aspinall's heavyweight titles were interim, so his lineal count
    is zero, and a fighter who held a belt held a belt."""
    from ufcbot.stats.career import Ledger

    interim_only = Ledger(name="Tom Aspinall")
    interim_only.belts_held = ("Heavyweight",)

    assert interim_only.title_wins == 0, "both of them were interim"
    assert "Heavyweight" in interim_only.belts_held


def test_a_champion_who_has_aged_off_the_board_is_a_former_champion():
    """The data says who won a title fight, never who vacated one. The case it
    can catch is the champion who has since gone: Jon Jones showed as heavyweight
    champion two years after he last held the belt."""
    from ufcbot.stats.rankings import holds_belt

    led = rated("Jon Jones", 1296, fights=24, ago=700, division="Light Heavyweight")
    led.champion_of = "Light Heavyweight"
    led.belts_held = ("Light Heavyweight",)

    assert not holds_belt(led, TODAY), "eighteen months without a fight"
    assert holds_belt(led, None), "with no date to check against, the flag stands"

    still_here = rated("Islam Makhachev", 1273, fights=19, ago=60)
    still_here.champion_of = "Lightweight"
    still_here.belts_held = ("Lightweight",)
    assert holds_belt(still_here, TODAY)


def test_the_strength_fit_puts_the_better_record_above_the_longer_one():
    """The whole point of fitting instead of walking. Both beat the same man;
    one of them did it four times and lost twice, the other twice and never."""
    from ufcbot.stats.strength import fit

    bouts = [("better", "journeyman")] * 2
    bouts += [("longer", "journeyman")] * 4 + [("journeyman", "longer")] * 2

    rated = fit(bouts)

    assert rated["better"] > rated["longer"]
    assert rated["longer"] > rated["journeyman"]


def test_an_unbeaten_record_does_not_run_away_to_infinity():
    """Nothing in a perfect record contradicts "infinitely good", so the pull
    toward the middle is what makes a short unbeaten career merely very good."""
    from ufcbot.stats.strength import CENTRE, fit

    five_oh = fit([("perfect", f"opponent{i}") for i in range(5)])
    twenty_oh = fit([("perfect", f"opponent{i}") for i in range(20)])

    assert CENTRE < five_oh["perfect"] < twenty_oh["perfect"] < CENTRE + 1000
    assert all(v < CENTRE for k, v in five_oh.items() if k != "perfect")


def test_beating_a_better_fighter_is_worth_more():
    from ufcbot.stats.strength import fit

    # One man beats the fighter everybody loses to; the other beats a nobody.
    bouts = [("strong", f"victim{i}") for i in range(6)]
    bouts += [("beat_the_strong", "strong"), ("beat_a_nobody", "victim0")]

    rated = fit(bouts)

    assert rated["beat_the_strong"] > rated["beat_a_nobody"]


def test_no_fights_is_no_ratings():
    from ufcbot.stats.strength import fit

    assert fit([]) == {}


# -- what counts as a change worth rebuilding for ----------------------------


def test_a_new_career_is_a_reason_to_rebuild(tmp_path):
    """The careers cache is an input to the build: the graph features come out
    of it, and so does graph_standing, which is the only thing that lets a debut
    be called. Left out of the digest, a crawl that found a newly signed fighter
    on the Tuesday changed nothing until the dataset moved -- and the dataset
    moves when results land, which is after the card he was signed for."""
    from ufcbot.stats.dataset import FILES
    from ufcbot.stats.graph import CAREERS_FILE
    from ufcbot.stats.worker import fingerprint

    for name in FILES:
        (tmp_path / name).write_text("a,b\n1,2\n", encoding="utf-8")
    (tmp_path / CAREERS_FILE).write_text('{"someone": null}', encoding="utf-8")
    before = fingerprint(tmp_path)

    (tmp_path / CAREERS_FILE).write_text(
        '{"someone": null, "fresh signing": {"espn_id": "1", "fights": []}}', encoding="utf-8"
    )

    assert fingerprint(tmp_path) != before, "a crawl that found somebody has to count"


def test_a_missing_careers_cache_is_not_an_error(tmp_path):
    """The file is optional, and the digest has to be stable without it."""
    from ufcbot.stats.dataset import FILES
    from ufcbot.stats.worker import fingerprint

    for name in FILES:
        (tmp_path / name).write_text("a,b\n1,2\n", encoding="utf-8")

    assert fingerprint(tmp_path) == fingerprint(tmp_path)


def test_the_dataset_still_counts(tmp_path):
    from ufcbot.stats.dataset import FILES
    from ufcbot.stats.worker import fingerprint

    for name in FILES:
        (tmp_path / name).write_text("a,b\n1,2\n", encoding="utf-8")
    before = fingerprint(tmp_path)

    (tmp_path / FILES[0]).write_text("a,b\n1,3\n", encoding="utf-8")

    assert fingerprint(tmp_path) != before


def test_a_build_with_no_careers_says_it_had_none():
    """Nought means the crawl has never run here. The graph is optional and fails
    safe -- its two features go constant and carry nothing -- so a bot without it
    looks identical from the outside while being measurably worse, and the only
    way to tell used to be grepping the logs for it."""
    from ufcbot.stats.worker import CareerData

    assert CareerData().professional_fights == 0, "nothing claimed when nothing was read"


def test_a_build_counts_the_professional_fights_it_read(tmp_path):
    """What the health line reports, so it has to come from the graph that was
    actually handed to the build rather than from whether a file exists."""
    import json

    from ufcbot.stats.graph import CAREERS_FILE, load
    from ufcbot.util import normalise

    (tmp_path / CAREERS_FILE).write_text(json.dumps({
        normalise("Ann"): {"espn_id": "1", "name": "Ann", "fights": [
            {"on": "2020-01-01", "result": "W", "opponent": "Bob", "event": "X"},
            {"on": "2021-01-01", "result": "W", "opponent": "Cal", "event": "X"},
        ]},
    }), encoding="utf-8")

    graph = load(tmp_path, normalise=normalise)

    assert graph is not None
    assert len(graph.fights) == 2, "two decided fights is what a build would report"


# -- the method model's regularisation is its own ----------------------------


def test_the_method_model_does_not_borrow_the_winner_model_s_regularisation():
    """_Pair used to call _linear() with no argument, and _linear binds
    LOGISTIC_C as a default at import, so the method model's regularisation was
    whatever the winner model's happened to be. Moving one moved the other,
    silently, on evidence that was only ever about who wins.

    They are the same value today and that is a coincidence worth keeping
    visible: the point is that each is set by its own measurement."""
    import inspect

    from ufcbot.stats.model import METHOD_LOGISTIC_C, _linear, _Pair

    assert _Pair().logistic_c == METHOD_LOGISTIC_C
    assert "logistic_c" in inspect.signature(_Pair.__init__).parameters
    assert inspect.signature(_linear).parameters["c"].default is not None


def test_a_pair_fits_at_the_regularisation_it_was_given():
    """Not at the module default, or the sweep that chose it was measuring the
    wrong thing."""
    import numpy as np

    from ufcbot.stats.model import _Pair

    x = np.array([[0.0, 1.0], [1.0, 0.0], [0.0, 2.0], [2.0, 0.0]])
    y = np.array([0, 1, 0, 1])

    fitted = _Pair(logistic_c=0.123).fit(x, y)

    assert fitted.linear_.named_steps["logisticregression"].C == 0.123


def test_the_method_model_hands_its_stages_the_same_one():
    import numpy as np

    from ufcbot.stats.model import MethodModel

    x = np.tile(np.array([[0.0, 1.0], [1.0, 0.0], [0.0, 2.0], [2.0, 0.0]]), (4, 1))
    y = np.array([0, 1, 2, 3] * 4)

    fitted = MethodModel(logistic_c=0.077).fit(x, y)

    assert fitted.decision_.logistic_c == 0.077
    assert fitted.submission_.logistic_c == 0.077
    assert fitted.split_.logistic_c == 0.077


# -- a rating per division ----------------------------------------------------


def two_division(name: str, *, here: tuple[str, float, int], there: tuple[str, float, int]):
    """A fighter with a record in two divisions, rated separately in each."""
    ledger = Ledger(name=name)
    ledger.last_fight = TODAY - timedelta(days=30)
    for division, elo, fights in (here, there):
        ledger.division_elo[division] = elo
        # What the boards rank on, and what pound for pound adds up.
        ledger.division_strength[division] = elo
        ledger.division_earned[division] = elo
        ledger.fights_by_division[division] = fights
        ledger.last_fight_by_division[division] = ledger.last_fight
        ledger.fights += fights
    ledger.elo = max(here[1], there[1])
    # Where he last made weight, and where he has fought most, which are the
    # two the board chooses between.
    ledger.division = here[0]
    ledger.home_division = max((here, there), key=lambda side: side[2])[0]
    return ledger


def test_a_fighter_who_moves_is_ranked_in_the_new_division_on_his_carried_rating():
    """Lopes beat Oliveira at lightweight in his first fight there and was not
    on the lightweight board at all. He is now, on the rating the fit carried
    over from featherweight -- not on his featherweight number, which is
    earned somewhere else."""
    visitor = two_division(
        "Visitor", here=("Welterweight", 1002, 1), there=("Featherweight", 1200, 20)
    )
    visitor.division_rating["Welterweight"] = 1120
    local = rated("Local", 1090, fights=14, division="Welterweight")

    board = rank_division({"v": visitor, "l": local}, "Welterweight", on=TODAY)

    assert [entry.name for entry in board] == ["Visitor", "Local"]
    assert board[0].rating == 1120, "the carried rating, not the featherweight one"


def test_the_same_fighter_is_ranked_where_he_did_fight():
    """The other half of it: his featherweight record is real and still ranks."""
    visitor = two_division(
        "Visitor", here=("Welterweight", 1002, 1), there=("Featherweight", 1200, 20)
    )

    board = rank_division({"v": visitor}, "Featherweight", on=TODAY)

    assert [entry.name for entry in board] == ["Visitor"]
    assert board[0].rating == 1200, "rated on what he did at featherweight"


def test_a_division_fades_from_the_last_fight_held_in_it():
    """A man can stand on two boards now, so his welterweight year does not
    read as current because he has been busy at lightweight since."""
    ledger = Ledger(name="Mover")
    ledger.elo = 1200
    ledger.fights = 20
    ledger.division = "Lightweight"
    ledger.last_fight = TODAY - timedelta(days=30)
    for division, elo, fights, ago in (
        ("Lightweight", 1200, 10, 30),
        ("Welterweight", 1200, 10, 365 * 3),
    ):
        ledger.division_elo[division] = elo
        # What the boards rank on, and what pound for pound adds up.
        ledger.division_strength[division] = elo
        ledger.division_earned[division] = elo
        ledger.fights_by_division[division] = fights
        ledger.last_fight_by_division[division] = TODAY - timedelta(days=ago)

    fresh = rating_on(ledger, TODAY, "Lightweight")
    stale = rating_on(ledger, TODAY, "Welterweight")

    assert fresh == 1200, "he fought there last month"
    assert stale < fresh, "and not there for three years"


def test_pound_for_pound_adds_up_what_was_proved_in_each_division():
    """Two divisions genuinely beat one, and a division entered but not won in
    adds nothing rather than subtracting."""
    both = two_division(
        "Two Divisions", here=("Lightweight", 1200, 12), there=("Welterweight", 1100, 6)
    )
    one = two_division(
        "One Division", here=("Lightweight", 1250, 12), there=("Welterweight", 1000, 6)
    )

    assert pound_for_pound_on(both, TODAY) == 1300, "+200 and +100"
    assert pound_for_pound_on(one, TODAY) == 1250, "+250 and nothing"
    assert pound_for_pound_on(both, TODAY) > pound_for_pound_on(one, TODAY)


def test_a_second_division_counts_by_the_fights_there():
    """One big win at a new weight is one result: a sixth of it at one fight,
    all of it at six. The best division always counts in full."""
    one_fight = two_division("Lopes", here=("Featherweight", 1400, 9), there=("Lightweight", 1240, 1))
    six_fights = two_division("Islam", here=("Lightweight", 1400, 16), there=("Welterweight", 1240, 6))

    assert pound_for_pound_on(one_fight, TODAY) == 1440, "+400 and a sixth of +240"
    assert pound_for_pound_on(six_fights, TODAY) == 1640, "+400 and all of +240"


def test_a_carried_rating_is_not_counted_again():
    """Pound for pound adds what was earned in each division, not the rating a
    mover carried in, which is mostly the old division again."""
    mover = two_division("Mover", here=("Featherweight", 1400, 9), there=("Lightweight", 1000, 6))
    mover.division_rating["Lightweight"] = 1300  # carried in

    assert pound_for_pound_on(mover, TODAY) == 1400


def test_turning_up_in_a_third_division_is_worth_nothing_by_itself():
    """Summing the ratings themselves would pay about a thousand a division for
    showing up, and rank a journeyman who moved twice over a champion."""
    stayed = two_division(
        "Stayed", here=("Lightweight", 1200, 12), there=("Lightweight", 1200, 12)
    )
    wandered = two_division(
        "Wandered", here=("Lightweight", 1100, 6), there=("Welterweight", 1000, 6)
    )
    wandered.division_elo["Middleweight"] = 1000
    wandered.fights_by_division["Middleweight"] = 4

    assert pound_for_pound_on(stayed, TODAY) > pound_for_pound_on(wandered, TODAY)


def test_a_champion_is_on_his_own_board_however_the_rating_reads():
    """Makhachev holds the welterweight belt on two fights in the division, so
    his welterweight rating puts him thirtieth. A welterweight board with no
    welterweight champion on it is the worse answer."""
    champion = two_division(
        "Champion", here=("Welterweight", 1044, 2), there=("Lightweight", 1220, 16)
    )
    champion.champion_of = "Welterweight"
    champion.belts_held = ("Welterweight",)
    others = {
        str(i): rated(f"Contender {i}", 1100 + i, fights=14, division="Welterweight")
        for i in range(20)
    }

    board = rank_division({**others, "c": champion}, "Welterweight", on=TODAY, depth=15)

    assert len(board) == 16, "the fifteen, and the champion after them"
    assert board[-1].name == "Champion"
    assert board[-1].champion
    assert board[-1].rank > 15, "at the rank his record gives him, not a courtesy one"


def test_a_board_ranks_on_what_was_done_in_its_own_division():
    """The running rating accumulates, so it pays for how many fights a man has
    had at the weight rather than who he beat there. Makhachev took the belt
    beating the sixth and tenth best welterweights in two fights and his running
    welterweight rating put him thirtieth. The fit is what the board reads."""
    from ufcbot.stats.rankings import rating_on

    ledger = Ledger(name="Two Fights")
    ledger.last_fight = TODAY - timedelta(days=30)
    ledger.division = "Welterweight"
    ledger.division_elo["Welterweight"] = 1044
    ledger.division_strength["Welterweight"] = 1376
    ledger.fights_by_division["Welterweight"] = 2
    ledger.last_fight_by_division["Welterweight"] = ledger.last_fight

    assert rating_on(ledger, TODAY, "Welterweight") == 1376, "the fit"
    assert ledger.elo_in("Welterweight") == 1044, "the running rating is still there"


def test_an_all_time_board_counts_the_fights_held_in_it():
    """McGregor was fourth all time at featherweight on seven of his fifteen
    fights, because the minimum counted a whole career and the score came from
    one too."""
    from ufcbot.stats.rankings import ALL_TIME_MIN_FIGHTS, all_time

    visitor = rated("Visitor", 1400, fights=ALL_TIME_MIN_FIGHTS + 4, division="Featherweight")
    visitor.home_division = "Featherweight"
    visitor.fights_by_division = {"Featherweight": ALL_TIME_MIN_FIGHTS - 5, "Lightweight": 9}
    visitor.division_strength = {"Featherweight": 1400, "Lightweight": 1400}

    assert all_time({"v": visitor}, "Featherweight") == [], "not enough of them were there"


def test_a_belt_counts_towards_the_division_it_was_won_in():
    """A two-division champion's first belt is not the second division's."""
    from ufcbot.stats.rankings import career_points

    champ = rated("Two Belts", 1300, fights=20, division="Middleweight", titles=2)
    champ.belts_held = ("Welterweight", "Middleweight")
    champ.division_strength = {"Welterweight": 1300, "Middleweight": 1300}

    both = career_points(champ, None)
    one = career_points(champ, "Middleweight")

    assert both > one, "the career counts two belts where the division counts one"
