"""Train and evaluate the fight-outcome models, then compile them for the bot.

Two models work together. The winner model gives each fighter's probability of
winning. The method model, trained only on how winners won, splits that into
KO/TKO, submission, unanimous decision and split decision. A finishing technique
is then estimated from the winner's own finishes, the loser's history of being
finished, and the league-wide base rate.

Training happens in the refresh job's own process, so scikit-learn and pandas
stay out of the bot. What comes back is a :class:`~ufcbot.stats.scorer.CompiledModel`:
the same trees and coefficients written as plain numbers, checked here against
the fitted estimators before it is saved.
"""

from __future__ import annotations

import logging
from array import array
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime

import numpy as np
import pandas as pd
from sklearn.base import BaseEstimator, ClassifierMixin
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, log_loss
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from ..util import normalise
from .career import FighterInfo, FightSnapshot, History
from .features import FEATURE_NAMES, fighter_features, matchup_row
from .prediction import (
    DEFAULT_DRAW_RATES,
    IGNORED_TECHNIQUES,
    Evaluation,
    technique_distribution,
)
from .scorer import Blend, Boost, CompiledModel, Linear, StagedMethod, Tree
from .techniques import FINISHES, METHODS, same_technique

log = logging.getLogger(__name__)

# Fights before unified rules finished very differently; leave them out of the method model.
#
# Everything from there on is kept, and so is the whole history for the winner
# model. Both were checked: trained on the most recent 25, 50, 75 and 100% of
# what they are allowed, every half that ships is still improving at 100%.
# Only the winner model's boosted half got worse as older fights were added,
# which is an argument about that half and not about the window -- and it is
# the half that no longer ships. Shortening either window would cut data from
# a model that is still learning from it.
METHOD_TRAINING_START = date(2001, 1, 1)
# Technique base rates come from the modern era only.
PRIOR_START = date(2015, 1, 1)
# How much of the winner model's probability comes from the boosted half.
#
# None of it. On a 2024-onward holdout of 1,452 fights over 117 events the
# boosted half scored 0.674 against the logistic half's 0.635, and blending it
# in at the 0.35 this used to be made the pair worse than the logistic half
# alone -- 0.637 against 0.635, with 77% of paired event-level bootstrap draws
# favouring removal. It also degraded as older fights were added, 0.648 to
# 0.674, where the logistic half improved throughout.
#
# The interval straddles zero, so this is a choice between two candidates and
# not a measured result. Switching costs nothing -- both halves are fitted on
# the same features, so this removes a model and not a dependency -- so it goes
# where the evidence points, and goes back if a rolling-origin harness scoring
# every event once says otherwise on more than 117 of them.
WINNER_BOOST_WEIGHT = 0.0

# And how much of the method model's. Not the same number, and the difference is
# measured rather than left over: on that same holdout, dropping the boosted
# half here made method prediction *worse*, 1.1670 against 1.1633, with 87% of
# paired draws favouring keeping it. Its own sweep bottoms out around 0.25-0.30,
# so this sits just inside the flat part of the curve.
#
# How a half scores alone says nothing about what it adds in combination. The
# boosted half is the weaker of the two in isolation in both models -- by 0.039
# nats for the winner, 0.024 for the method -- and only one of them hurts the
# blend it is part of. Which is why these are two constants. Do not reconcile
# them without re-running both measurements.
METHOD_BOOST_WEIGHT = 0.35

# How hard the logistic half is held back. Named rather than inline so the
# rolling-origin walk can select over it without a second copy of the pipeline
# drifting away from this one.
#
# 0.02 came out of a cross-validated search over 108 combinations inside the
# training period. Rolling origin prefers 0.005, and says so from three
# directions: with K held at the shipped 128 it scores 0.64445 against 0.64530
# over 446 events, -0.00085 nats with 94.8% of paired draws behind it; the full
# K sweep picked it in 32 of 45 windows; and the walk behind tools/benchmark.py picked
# it in all twelve blocks of its own.
#
# The interval is [-0.00188, +0.00016] and so straddles zero. This is therefore
# a choice between candidates named in advance rather than a result -- take what
# the paired evidence favours, hold it as provisional, re-test as events
# accumulate. The direction is the part worth trusting: every measurement that
# varies it wants the model held back less than this was holding it.
LOGISTIC_C = 0.005

# And the method model's, which is a different question on a different training
# set and had been borrowing the number above.
#
# _Pair called _linear() with no argument, and _linear binds LOGISTIC_C as a
# default at import, so the method model's regularisation was whatever the
# winner model's happened to be. When the winner model moved to 0.005 this moved
# with it, silently, on evidence about who wins rather than how.
#
# It happens to be right: measured on its own rolling origin over the same 446
# events, scoring the four-way outcome, 0.005 beats 0.02 by 0.00287 nats, 95%
# [-0.00449, -0.00117], every draw favouring it, and 46.4% against 45.8%. That
# is luck rather than design, so the two are separate constants now and moving
# one cannot quietly move the other.
#
# Swept downwards from there on the same walk and it stops paying: 0.002 scores
# 1.20173 against 0.005's 1.20244 and 0.0005's 1.20507, which is -0.00071 nats
# for 0.002, 95% [-0.00191, +0.00049], 87% of draws -- straddling zero, with
# accuracy moving the other way, 46.3% against 46.4%. Seven ten-thousandths of a
# nat on a baseline of 1.2 is not worth a retrain, and the incumbent has the
# stronger measurement behind it. The question is closed unless something else
# about the model changes.
METHOD_LOGISTIC_C = 0.005

# A compiled model must agree with the estimator it came from this closely.
PARITY_TOLERANCE = 1e-9
# How many held-out rows the parity check scores through both paths.
PARITY_ROWS = 400
# Isotonic and Platt calibration were both tried against the blend and both made
# log loss worse on cross-validation. The blend is already close, and the gap
# between what it says and what happens moves from period to period by more than
# the bias itself, so a map fitted on past fights misleads on future ones.


def _boost(seed: int, *, iterations: int = 500, min_leaf: int = 100) -> HistGradientBoostingClassifier:
    return HistGradientBoostingClassifier(
        learning_rate=0.05,
        max_iter=iterations,
        max_leaf_nodes=6,
        min_samples_leaf=min_leaf,
        l2_regularization=3.0,
        early_stopping=False,
        random_state=seed,
    )


def _linear(c: float = LOGISTIC_C):
    return make_pipeline(
        SimpleImputer(strategy="median"),
        StandardScaler(),
        LogisticRegression(C=c, max_iter=3000),
    )


class BlendModel(ClassifierMixin, BaseEstimator):
    """Who wins: gradient boosting blended with logistic regression.

    Blending the two beat both halves when it was first measured. It no longer
    does for this model: see ``WINNER_BOOST_WEIGHT``, which is zero, so what
    ships is the logistic half and the boosted one is never fitted. The blend
    stays because the weight is the thing under test, not the structure.
    """

    def __init__(self, boost_weight: float = WINNER_BOOST_WEIGHT, seed: int = 7) -> None:
        self.boost_weight = boost_weight
        self.seed = seed

    def fit(self, X, y):
        self.classes_ = np.array([0, 1])
        # Not fitted at all at a weight of zero: 500 boosting iterations over
        # 17,556 rows, and every tree of them compiled into the saved model, to
        # be multiplied by nothing.
        self.boost_ = _boost(self.seed).fit(X, y) if self.boost_weight else None
        self.linear_ = _linear().fit(X, y)
        return self

    def predict_proba(self, X):
        linear = self.linear_.predict_proba(X)[:, 1]
        if self.boost_ is None:
            positive = linear
        else:
            boosted = self.boost_.predict_proba(X)[:, 1]
            positive = self.boost_weight * boosted + (1 - self.boost_weight) * linear
        return np.column_stack([1 - positive, positive])

    def predict(self, X):
        return (self.predict_proba(X)[:, 1] >= 0.5).astype(int)


# Where each outcome sits in METHODS, so the tree below reads as what it is.
KO, SUB, DEC_U, DEC_S = (METHODS.index(m) for m in ("ko", "sub", "dec_u", "dec_s"))


class _Pair(ClassifierMixin, BaseEstimator):
    """One yes-or-no question, answered by the same blend the rest of the model uses."""

    def __init__(
        self,
        boost_weight: float = METHOD_BOOST_WEIGHT,
        seed: int = 7,
        logistic_c: float = METHOD_LOGISTIC_C,
    ) -> None:
        self.boost_weight = boost_weight
        self.seed = seed
        self.logistic_c = logistic_c

    def fit(self, X, y):
        self.classes_ = np.array([0, 1])
        y = np.asarray(y)
        # A slice where every fight went the same way has nothing to separate,
        # and scikit-learn refuses a single-class target outright. The answer
        # is that answer, and no fit is needed to say so.
        self.always_ = float(y[0]) if len(y) and len(np.unique(y)) < 2 else None
        if self.always_ is not None:
            self.boost_ = self.linear_ = None
            return self
        boost = _boost(self.seed, iterations=300, min_leaf=80)
        self.boost_ = boost.fit(X, y) if self.boost_weight else None
        self.linear_ = _linear(self.logistic_c).fit(X, y)
        return self

    @staticmethod
    def _yes(model, X) -> np.ndarray:
        """P(yes), even where the training slice only ever saw one answer."""
        classes = list(np.asarray(model.classes_, dtype=int))
        probs = model.predict_proba(X)
        if 1 not in classes:
            return np.zeros(len(X))
        return probs[:, classes.index(1)]

    def predict_proba(self, X):
        if self.always_ is not None:
            yes = np.full(len(X), self.always_)
        else:
            yes = self._yes(self.linear_, X)
            if self.boost_ is not None:
                yes = self.boost_weight * self._yes(self.boost_, X) + (1 - self.boost_weight) * yes
        return np.column_stack([1.0 - yes, yes])

    def predict(self, X):
        return (self.predict_proba(X)[:, 1] >= 0.5).astype(int)


class MethodModel(ClassifierMixin, BaseEstimator):
    """How the winner wins, given the matchup row ordered winner first.

    Classes follow ``METHODS``: KO/TKO, submission, unanimous and split decision.
    They are not predicted in one go. A four-way fit spends its capacity
    separating outcomes that need no separating -- a knockout and a split
    decision are not close, and contrasting them teaches nothing -- so the three
    questions a fight actually poses are asked instead, each binary and each
    seeing every fight that bears on it:

        does it reach the judges?      every fight
          if not, KO or submission?    the finishes
          if so, unanimous or split?   the decisions

    Worth 0.00438 nats over the four-way fit across 446 events on rolling
    origin, 95% interval [-0.00728, -0.00135], every draw favouring it.
    Knockouts, submissions and split decisions all improved; unanimous
    decisions did not move, which figures: the hard part of a decision is
    calling the split, and no amount of structure says what judges did.
    """

    def __init__(
        self,
        boost_weight: float = METHOD_BOOST_WEIGHT,
        seed: int = 7,
        logistic_c: float = METHOD_LOGISTIC_C,
    ) -> None:
        self.boost_weight = boost_weight
        self.seed = seed
        self.logistic_c = logistic_c

    def fit(self, X, y):
        self.classes_ = np.arange(len(METHODS))
        y = np.asarray(y)
        finish = np.isin(y, (KO, SUB))

        def pair(rows, target):
            return _Pair(self.boost_weight, self.seed, self.logistic_c).fit(
                X[rows], target[rows].astype(int)
            )

        everything = np.ones(len(y), dtype=bool)
        self.decision_ = pair(everything, ~finish)
        # A window with no finishes, or none that went to the judges, cannot
        # answer its branch; the stage is skipped and that branch falls to the
        # base rate of the one outcome it did see.
        self.submission_ = pair(finish, y == SUB) if finish.any() else None
        self.split_ = pair(~finish, y == DEC_S) if (~finish).any() else None
        return self

    def predict_proba(self, X):
        judges = self.decision_.predict_proba(X)[:, 1]
        submission = (
            self.submission_.predict_proba(X)[:, 1]
            if self.submission_ is not None
            else np.zeros(len(X))
        )
        split = (
            self.split_.predict_proba(X)[:, 1] if self.split_ is not None else np.zeros(len(X))
        )
        finishes = 1.0 - judges
        out = np.zeros((len(X), len(METHODS)))
        out[:, KO] = finishes * (1.0 - submission)
        out[:, SUB] = finishes * submission
        out[:, DEC_U] = judges * (1.0 - split)
        out[:, DEC_S] = judges * split
        return out

    def predict(self, X):
        return self.predict_proba(X).argmax(axis=1)


# -- compiling a fitted model ---------------------------------------------------


class CompileError(RuntimeError):
    """A fitted model could not be turned into a compiled one."""


def _tree_from_nodes(nodes) -> Tree:
    if nodes["is_categorical"].any():
        raise CompileError("categorical splits are not supported by the compiled model")
    return Tree(
        feature=array("i", (int(v) for v in nodes["feature_idx"])),
        threshold=array("d", (float(v) for v in nodes["num_threshold"])),
        left=array("I", (int(v) for v in nodes["left"])),
        right=array("I", (int(v) for v in nodes["right"])),
        value=array("d", (float(v) for v in nodes["value"])),
        leaf=bytes(int(v) for v in nodes["is_leaf"]),
        missing_left=bytes(int(v) for v in nodes["missing_go_to_left"]),
    )


def _compile_boost(estimator: HistGradientBoostingClassifier) -> Boost:
    baseline = [float(value) for value in np.asarray(estimator._baseline_prediction).ravel()]
    stages = [[_tree_from_nodes(tree.nodes) for tree in stage] for stage in estimator._predictors]
    classes = [int(c) for c in estimator.classes_]
    # Binary boosting keeps one score for two classes; everything else is one per class.
    if len(baseline) != (1 if len(classes) == 2 else len(classes)):
        raise CompileError("unexpected boosting shape")
    return Boost(baseline=baseline, stages=stages, classes=classes)


def _compile_linear(pipeline) -> Linear:
    imputer, scaler, logistic = (step for _, step in pipeline.steps)
    width = len(FEATURE_NAMES)
    if len(imputer.statistics_) != width or len(scaler.mean_) != width or logistic.coef_.shape[1] != width:
        # SimpleImputer drops a feature that was missing in every training row.
        raise CompileError("the fitted pipeline does not cover every feature")
    return Linear(
        medians=[float(v) for v in imputer.statistics_],
        means=[float(v) for v in scaler.mean_],
        scales=[float(v) for v in scaler.scale_],
        coefficients=[[float(c) for c in row] for row in logistic.coef_],
        intercepts=[float(v) for v in logistic.intercept_],
        classes=[int(c) for c in logistic.classes_],
    )


def _compile_blend(model, width: int) -> Blend:
    return Blend(
        boost_weight=float(model.boost_weight),
        boost=None if model.boost_ is None else _compile_boost(model.boost_),
        linear=_compile_linear(model.linear_),
        width=width,
    )


def _compile_method(model: MethodModel) -> StagedMethod:
    """The three questions, each compiled as the yes-or-no blend it is.

    A branch the training window could not answer -- no finishes at all, say --
    is compiled as a blend that always says no, which is what the fitted model
    does with it too."""
    def stage(pair):
        if pair is None:
            return Blend(boost_weight=0.0, boost=None, linear=_always(0.0), width=2)
        if pair.always_ is not None:
            return Blend(boost_weight=0.0, boost=None, linear=_always(pair.always_), width=2)
        return _compile_blend(pair, width=2)

    return StagedMethod(
        decision=stage(model.decision_),
        submission=stage(model.submission_),
        split=stage(model.split_),
    )


def _always(answer: float) -> Linear:
    """A compiled logistic that gives the same answer whatever the row.

    For a branch the training window could not ask -- no finishes on it, or
    every fight going the same way. An intercept this large saturates the
    sigmoid well inside the parity tolerance, so the compiled model still
    matches the fitted one exactly enough."""
    width = len(FEATURE_NAMES)
    return Linear(
        medians=[0.0] * width,
        means=[0.0] * width,
        scales=[1.0] * width,
        coefficients=[[0.0] * width],
        intercepts=[50.0 if answer >= 0.5 else -50.0],
        classes=[0, 1],
    )


def _check_parity(name: str, model, blend: Blend | StagedMethod, X: np.ndarray) -> None:
    """Score the same rows both ways and refuse a compiled model that disagrees."""
    if not len(X):
        return
    sample = X[:: max(1, len(X) // PARITY_ROWS)][:PARITY_ROWS]
    reference = model.predict_proba(sample)
    worst = 0.0
    for row, expected in zip(sample.tolist(), reference):
        got = blend.probabilities(row)
        worst = max(worst, max(abs(a - b) for a, b in zip(got, expected)))
    if worst > PARITY_TOLERANCE:
        raise CompileError(f"compiled {name} model differs from the fitted one by {worst:.2e}")
    log.info("Compiled %s model matches the fitted one (worst difference %.2e)", name, worst)


# -- training -------------------------------------------------------------------


def _design_matrix(
    history: History, fighters: dict[str, FighterInfo]
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Rows for every decided fight, mirrored so the model sees both corners.

    Returns X, y, fight dates and a baseline pick (1 if A had the better win rate).
    """
    rows: list[list[float]] = []
    labels: list[int] = []
    dates: list[date] = []
    baseline: list[float] = []

    for snap in history.snapshots:
        info_a = fighters.get(normalise(snap.fighter_a))
        info_b = fighters.get(normalise(snap.fighter_b))
        fa = fighter_features(snap.before_a, info_a, snap.on)
        fb = fighter_features(snap.before_b, info_b, snap.on)
        y = 1 if snap.winner == "a" else 0
        ctx = {
            "title_fight": snap.title_fight,
            "scheduled_rounds": snap.scheduled_rounds,
            "weight_class": snap.weight_class,
        }

        rows.append(matchup_row(fa, fb, **ctx, rematch=snap.rematch))
        labels.append(y)
        rows.append(matchup_row(fb, fa, **ctx, rematch=snap.rematch.swapped()))
        labels.append(1 - y)
        dates.extend([snap.on, snap.on])

        wa, wb = snap.before_a.win_rate, snap.before_b.win_rate
        if np.isnan(wa) or np.isnan(wb) or wa == wb:
            pick = 0.5
        else:
            pick = 1.0 if wa > wb else 0.0
        baseline.extend([pick, 1 - pick])

    return (
        np.array(rows, dtype=float),
        np.array(labels, dtype=int),
        np.array(dates),
        np.array(baseline, dtype=float),
    )


@dataclass(slots=True)
class _MethodRows:
    winner_first: np.ndarray
    a_first: np.ndarray
    b_first: np.ndarray
    labels: np.ndarray
    dates: np.ndarray
    winner_side: np.ndarray
    snapshots: list[FightSnapshot]


def _method_rows(history: History, fighters: dict[str, FighterInfo]) -> _MethodRows:
    """One row per decided fight with a known method, ordered winner first."""
    winner_first, a_first, b_first, labels, dates, sides, snaps = [], [], [], [], [], [], []
    index = {m: i for i, m in enumerate(METHODS)}

    for snap in history.snapshots:
        if snap.method_detail not in index:
            continue
        fa = fighter_features(snap.before_a, fighters.get(normalise(snap.fighter_a)), snap.on)
        fb = fighter_features(snap.before_b, fighters.get(normalise(snap.fighter_b)), snap.on)
        ctx = {
            "title_fight": snap.title_fight,
            "scheduled_rounds": snap.scheduled_rounds,
            "weight_class": snap.weight_class,
        }
        row_ab = matchup_row(fa, fb, **ctx, rematch=snap.rematch)
        row_ba = matchup_row(fb, fa, **ctx, rematch=snap.rematch.swapped())
        winner_first.append(row_ab if snap.winner == "a" else row_ba)
        a_first.append(row_ab)
        b_first.append(row_ba)
        labels.append(index[snap.method_detail])
        dates.append(snap.on)
        sides.append(snap.winner)
        snaps.append(snap)

    return _MethodRows(
        winner_first=np.array(winner_first, dtype=float),
        a_first=np.array(a_first, dtype=float),
        b_first=np.array(b_first, dtype=float),
        labels=np.array(labels, dtype=int),
        dates=np.array(dates),
        winner_side=np.array(sides),
        snapshots=snaps,
    )


def _technique_priors(snapshots: list[FightSnapshot], *, before: date | None) -> dict[str, dict[str, float]]:
    counts: dict[str, Counter] = {method: Counter() for method in FINISHES}
    for snap in snapshots:
        if snap.on < PRIOR_START or (before is not None and snap.on >= before):
            continue
        if snap.method_detail in counts and snap.technique and snap.technique not in IGNORED_TECHNIQUES:
            counts[snap.method_detail][snap.technique] += 1
    priors = {}
    for method, counter in counts.items():
        total = sum(counter.values())
        if total:
            priors[method] = {tech: n / total for tech, n in counter.items()}
    return priors


def _draw_rates(fights: pd.DataFrame | None) -> dict[int, float]:
    if fights is None or fights.empty:
        return dict(DEFAULT_DRAW_RATES)
    recent = fights[fights["date"] >= pd.Timestamp(2010, 1, 1)]
    rates = {}
    for rounds in (3, 5):
        subset = recent[recent["scheduled_rounds"] == rounds]
        rates[rounds] = float((subset["outcome"] == "draw").mean()) if len(subset) else DEFAULT_DRAW_RATES[rounds]
    return rates


def train(
    history: History,
    fighters: dict[str, FighterInfo],
    *,
    dataset_newest: date | None,
    holdout_from: date | None = None,
    compute_importances: bool = True,
    fights: pd.DataFrame | None = None,
) -> CompiledModel:
    """Fit both models on every decided fight and compile them for the bot.

    When ``holdout_from`` is given, fights from that date on are first held out to
    measure accuracy honestly, then the final models are refit on everything.
    """
    X, y, dates, baseline = _design_matrix(history, fighters)
    method_rows = _method_rows(history, fighters)
    log.info("Training matrix: %d rows x %d features", X.shape[0], X.shape[1])

    evaluation = None
    importances: list[tuple[str, float]] = []

    if holdout_from is not None:
        test = dates >= holdout_from
        train_mask = ~test
        if test.sum() >= 50 and train_mask.sum() >= 500:
            model = BlendModel().fit(X[train_mask], y[train_mask])
            probs = model.predict_proba(X[test])[:, 1]
            # Each fight appears twice; the mirrored rows simply double-count,
            # which leaves every metric unchanged.
            evaluation = Evaluation(
                holdout_from=holdout_from,
                fights=int(test.sum() // 2),
                accuracy=float(accuracy_score(y[test], probs >= 0.5)),
                log_loss=float(log_loss(y[test], probs)),
                baseline_accuracy=float(np.mean((baseline[test] >= 0.5) == (y[test] == 1))),
            )
            log.info("Holdout: %s", evaluation.summary())

            _evaluate_methods(evaluation, model, method_rows, holdout_from)
            if evaluation.method_accuracy is not None:
                log.info("Holdout: %s", evaluation.method_summary())

            if compute_importances:
                importances = _permutation_importance(model, X[test], y[test])

    final = BlendModel().fit(X, y)
    eligible = method_rows.dates >= METHOD_TRAINING_START
    method_model = MethodModel().fit(method_rows.winner_first[eligible], method_rows.labels[eligible])

    winner_blend = _compile_blend(final, width=2)
    method_blend = _compile_method(method_model)
    _check_parity("winner", final, winner_blend, X)
    _check_parity("method", method_model, method_blend, method_rows.winner_first)

    return CompiledModel(
        winner=winner_blend,
        method=method_blend,
        feature_names=list(FEATURE_NAMES),
        trained_at=datetime.now(),
        training_fights=int(len(y) // 2),
        dataset_newest=dataset_newest,
        evaluation=evaluation,
        importances=importances,
        technique_priors=_technique_priors(history.snapshots, before=None),
        draw_rates=_draw_rates(fights),
    )


def _evaluate_methods(
    evaluation: Evaluation, winner_model: BlendModel, rows: _MethodRows, holdout_from: date
) -> None:
    train_mask = (rows.dates < holdout_from) & (rows.dates >= METHOD_TRAINING_START)
    test_mask = rows.dates >= holdout_from
    if test_mask.sum() < 50 or train_mask.sum() < 500:
        return

    method_model = MethodModel().fit(rows.winner_first[train_mask], rows.labels[train_mask])
    labels = rows.labels[test_mask]
    a_wins = rows.winner_side[test_mask] == "a"

    # Method, told who won.
    given_winner = method_model.predict_proba(rows.winner_first[test_mask])
    evaluation.method_accuracy = float(np.mean(given_winner.argmax(axis=1) == labels))
    most_common = Counter(rows.labels[train_mask]).most_common(1)[0][0]
    evaluation.method_baseline = float(np.mean(labels == most_common))

    # Winner and method together, the way picks are actually made.
    a_rows, b_rows = rows.a_first[test_mask], rows.b_first[test_mask]
    pa = (winner_model.predict_proba(a_rows)[:, 1] + 1 - winner_model.predict_proba(b_rows)[:, 1]) / 2
    joint = np.hstack(
        [pa[:, None] * method_model.predict_proba(a_rows), (1 - pa)[:, None] * method_model.predict_proba(b_rows)]
    )
    truth = labels + np.where(a_wins, 0, len(METHODS))
    evaluation.exact_accuracy = float(np.mean(joint.argmax(axis=1) == truth))

    # Technique, told the winner and that it was that kind of finish.
    priors = _technique_priors(rows.snapshots, before=holdout_from)
    hits = base_hits = scored = 0
    test_snaps = [s for s, keep in zip(rows.snapshots, test_mask) if keep]
    for snap in test_snaps:
        if snap.method_detail not in FINISHES or not snap.technique or snap.technique in IGNORED_TECHNIQUES:
            continue
        winner, loser = (snap.before_a, snap.before_b) if snap.winner == "a" else (snap.before_b, snap.before_a)
        distribution = technique_distribution(snap.method_detail, winner, loser, priors)
        base = sorted((priors.get(snap.method_detail) or {}).items(), key=lambda kv: kv[1], reverse=True)
        if not distribution or not base:
            continue
        scored += 1
        hits += bool(same_technique(distribution[0][0], snap.technique))
        base_hits += bool(same_technique(base[0][0], snap.technique))
    if scored:
        evaluation.technique_accuracy = hits / scored
        evaluation.technique_baseline = base_hits / scored


def _permutation_importance(
    model: BlendModel, X: np.ndarray, y: np.ndarray, top: int = 15
) -> list[tuple[str, float]]:
    """Which difference features move the log loss most when scrambled."""
    from sklearn.inspection import permutation_importance

    diff_columns = [i for i, name in enumerate(FEATURE_NAMES) if name.startswith("d_")]
    result = permutation_importance(
        model, X, y, scoring="neg_log_loss", n_repeats=3, random_state=7, n_jobs=1
    )
    scored = [(FEATURE_NAMES[i], float(result.importances_mean[i])) for i in diff_columns]
    scored.sort(key=lambda kv: kv[1], reverse=True)
    return scored[:top]


__all__ = ["BlendModel", "CompileError", "CompiledModel", "MethodModel", "train"]
