"""How good a fighter was, fitted from every fight at once.

The rating the boards show is a running one: everybody starts at 1000 and each
result moves them a little. That is the right shape for "where does he stand
today", and the wrong shape for "how good was he", because a rating that begins
at the middle takes a career to leave it. A fighter who wins 70% of the time
settles 147 points up, and at 32 points a fight he cannot get there in five.

So the all-time boards pay for length. Holding the win rate and the quality of
opposition fixed, ten more fights were worth +25 rating points where ten points
of win rate were worth +14 -- length counted nearly twice what winning did, on
the board that is supposed to be about how good somebody was. Every summary of
the running rating has that in it, because they all inherit the starting point:
the career maximum, the best run of three or five, the 90th percentile and the
plain average all came out between +14 and +27.

This has no starting point. Every fighter gets one number, chosen so that the
whole record is as likely as possible: fighter A beating fighter B is evidence
that A's number is higher, and the fit settles all of them together. A fighter
with five fights is not halfway to his number, he is at it, with a wide error
bar that the regularisation stands in for -- the pull toward the middle is what
stops an unbeaten five-fight record running away to infinity, and it fades as
the evidence mounts.

Measured the same way, this pays +13 for ten fights against +33 for ten points
of win rate. Winning is worth two and a half times fighting often, which is the
way round it should be.
"""

from __future__ import annotations

import logging
import math
from collections import Counter

log = logging.getLogger(__name__)

# How hard to pull a fighter's number toward the middle.
#
# Without it an unbeaten record has no finite answer -- nothing in the results
# contradicts "infinitely good" -- so this is what makes a short perfect career
# merely very good.
#
# Chosen by cross-validation rather than by eye: held-out bouts drawn at random,
# five folds, scored on how likely each held-out result was. 0.25 is a clean
# interior minimum -- 0.653, against 0.655 at 0.5, 0.664 at 1.0 and 0.687 at
# 0.0625. Random bouts rather than a date split, because this rating is a
# retrospective one: a 2019 fight is legitimate evidence about a 2015 one, and
# splitting by date would answer a forecasting question the all-time board never
# asks.
#
# It shipped at 1.0 on the grounds that the resulting list looked right, which is
# a preference about how much a short career should count wearing a statistical
# parameter's clothes. The preference is real and it is kept -- as
# ALL_TIME_MIN_FIGHTS, where it is one number anybody can read and argue with.
# This one now only does the job it is named for.
SHRINKAGE = 0.25

# The rating scale the boards are drawn on, so this can be read beside them: a
# tenfold change in the odds of winning is 400 points, as in the running rating.
POINTS_PER_DECADE = 400.0
CENTRE = 1000.0

# A fighter new to a division arrives with what they did in the others.
#
# Each division is fitted from its own fights, so a man who moves keeps none of
# his record: Topuria won the lightweight belt off a featherweight title reign
# and rated as a three-fight unknown, Lopes knocked out the fourth-best
# lightweight in the world and was not rated at lightweight at all. So until a
# fighter has ESTABLISHED fights in a division, the fit pulls him toward his
# rating elsewhere rather than toward the middle.
#
# Not all of it. CARRY_SHARE of the margin over the middle comes with him,
# because moving costs something and the record was set against other men. And
# the pull counts for about as much as one fight (CARRY_WEIGHT, against the
# usual SHRINKAGE), so what he does at the new weight takes over quickly: one
# loss there reads as one, rather than being shrugged off by twenty fights in a
# different division.
#
# Tried on the boards as they stood in December 2026: Topuria third at
# lightweight and Lopes seventh, Pereira fifth at heavyweight on two fights.
# At the full share Topuria went straight to first over the champion who had
# just beaten him; at twice the weight a loss in the new division barely moved
# anyone. Nobody with six fights in a division moved at all, which is the point.
ESTABLISHED = 6
CARRY_SHARE = 0.75
CARRY_WEIGHT = 1.0

# How much more a win by finish counts than a win on the cards, on the current
# boards. KO and submission alike; the round does not matter.
#
# Taste rather than accuracy, and chosen as such. Cross-validated on 7,515
# held-out fights, finishes weighted outright made the fit slightly worse at
# predicting who wins (log loss 0.6679 at 1.3 against 0.6667 unweighted),
# because counting some fights for more is claiming more evidence than there
# is. Rescaled so the average fight in a division still counts once, it was a
# wash -- 0.6666 -- and so that is the form used: a finisher gains a little and
# a decision fighter gives a little back, and the board is no less right.
# Weighting early finishes more did not help either and is not done.
#
# Every board: the current ones, pound for pound, and the all-time ones, where
# it reshuffled neighbours and moved scores a point or two (December 2026: Usman
# passed St-Pierre at welterweight, 63 to 62, and Anderson Silva Adesanya).
FINISH_WEIGHT = 1.3

# The fit is iterative; these are where it stops.
MAX_ROUNDS = 400
SETTLED = 1e-7


def fit(
    bouts: list[tuple[str, str]],
    *,
    shrinkage: float = SHRINKAGE,
    prior: dict[str, float] | None = None,
    weights: list[float] | None = None,
) -> dict[str, float]:
    """One number per fighter, from ``(winner, loser)`` pairs.

    Returns ratings on the board's scale. Gradient descent on the penalised log
    likelihood, which is convex, so where it stops is the answer rather than an
    answer. scikit-learn would do this as a logistic regression with one column
    per fighter, and is a heavier dependency than the loop is long.

    ``prior`` names fighters to pull toward a rating of their own, on the
    board's scale and with CARRY_WEIGHT, instead of toward the middle with
    ``shrinkage``. See :func:`carried_over`.

    ``weights`` counts each bout for more or less, in the order given, rescaled
    so that they average one. See FINISH_WEIGHT.
    """
    if not bouts:
        return {}

    index: dict[str, int] = {}
    pairs: list[tuple[int, int]] = []
    for winner, loser in bouts:
        for name in (winner, loser):
            if name not in index:
                index[name] = len(index)
        pairs.append((index[winner], index[loser]))
    if weights is None:
        weight = [1.0] * len(pairs)
    else:
        mean = sum(weights) / len(weights)
        weight = [w / mean for w in weights]

    scale = POINTS_PER_DECADE / math.log(10)
    centre = [0.0] * len(index)
    pull = [shrinkage] * len(index)
    for name, rating in (prior or {}).items():
        if name in index:
            centre[index[name]] = (rating - CENTRE) / scale
            pull[index[name]] = CARRY_WEIGHT

    strength = list(centre)
    # Each fighter's gradient is bounded by how many fights they had, so a step
    # that is safe for the busiest is safe for everybody.
    busiest = max(_appearances(pairs, len(index), weight))
    step = 1.0 / (busiest / 4.0 + 2.0 * max(pull))

    for _ in range(MAX_ROUNDS):
        gradient = [2.0 * p * (s - c) for s, c, p in zip(strength, centre, pull)]
        for (won, lost), w in zip(pairs, weight):
            # Chance the fit currently gives to the result that happened.
            expected = 1.0 / (1.0 + math.exp(-(strength[won] - strength[lost])))
            gradient[won] -= w * (1.0 - expected)
            gradient[lost] += w * (1.0 - expected)
        biggest = 0.0
        for i, g in enumerate(gradient):
            strength[i] -= step * g
            biggest = max(biggest, abs(g))
        if biggest < SETTLED:
            break
    else:
        log.info("Strength fit stopped at the round limit; it is close but not settled.")

    return {name: CENTRE + strength[i] * scale for name, i in index.items()}


def carried_over(
    fitted: dict[str, dict[str, float]],
    bouts: dict[str, list[tuple[str, str]]],
    fights: dict[str, Counter[str]],
    weights: dict[str, list[float]] | None = None,
) -> dict[str, dict[str, float]]:
    """Each division refitted with its newcomers carrying their rating from elsewhere.

    ``fitted`` is each division fitted on its own fights alone, ``bouts`` the
    decided fights it was fitted from, ``weights`` what each of those counts
    for (``fitted`` must have used the same), and ``fights`` how many fights
    each fighter had in each division. A fighter with ESTABLISHED fights in the
    division, or none anywhere else, is fitted exactly as before; a division
    with nobody new is handed back unchanged rather than fitted again.

    What a newcomer carries is the average of his ratings in the divisions he
    came from, weighted by how many fights he had in each, and CARRY_SHARE of
    its distance from the middle.
    """
    result: dict[str, dict[str, float]] = {}
    for division, decided in bouts.items():
        prior: dict[str, float] = {}
        for name in {fighter for pair in decided for fighter in pair}:
            counts = fights.get(name)
            if not counts or counts.get(division, 0) >= ESTABLISHED:
                continue
            elsewhere = [
                (fitted[other][name], count)
                for other, count in counts.items()
                if other != division and name in fitted.get(other, {})
            ]
            total = sum(count for _, count in elsewhere)
            if not total:
                continue
            average = sum(rating * count for rating, count in elsewhere) / total
            prior[name] = CENTRE + CARRY_SHARE * (average - CENTRE)
        counted = (weights or {}).get(division)
        result[division] = fit(decided, prior=prior, weights=counted) if prior else fitted[division]
    return result


def _appearances(pairs: list[tuple[int, int]], count: int, weight: list[float]) -> list[float]:
    seen = [0.0] * count
    for (a, b), w in zip(pairs, weight):
        seen[a] += w
        seen[b] += w
    return seen or [1.0]
