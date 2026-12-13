"""Breakdowns for the bot, built fresh on every request.

A breakdown is built entirely by the code (``compose.py``) in about a second,
and the same data always gives the same text, so nothing is saved: a request
gets the breakdown as today's data writes it.

Once the two have fought, a request gets the breakdown as it stood before
their latest fight instead, with a section on how it went (``result.py``) --
until a rematch is on a card the bot follows, when it is a fresh breakdown of
the fight to come again. Nothing needs keeping for that either. The data as it stood
the day before is the data with every later fight left out
(``Records.as_of``), and the one input that cannot be rebuilt, the model's
pick, the bot already keeps: every fight on every card it follows has its
prediction stored until the card starts and frozen from then on, for grading.
That frozen pick is the one the breakdown is rebuilt with, so the section
grades the breakdown the card was fought under, not one the model would write
now that it has seen the result.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from . import check, compose, dossier, outline, record
from . import result as aftermath

log = logging.getLogger(__name__)

@dataclass(slots=True)
class Breakdown:
    fighter_a: str
    fighter_b: str
    text: str
    written_at: datetime
    seconds: float
    rounds: int = 3
    division: str | None = None
    pick: str = ""
    outline: str = ""
    """The outline it was built from."""
    data_through: str | None = None
    """Newest fight in the data it was built from."""
    issues: list[str] = field(default_factory=list)
    """What the audit found (it should find nothing)."""
    fought_on: str | None = None
    """For a breakdown of a fight already fought: its date."""
    model_pick_kept: bool = False
    """Whether that breakdown was rebuilt with the model's pick as it was stored before the card."""


@dataclass(slots=True)
class Plan:
    text: str
    outline: outline.Outline
    names: list[str]
    decision_chance: float | None = None


def oriented(stored, a: str, b: str, resolve=None):
    """A stored pick (``records.PredictionRecord``) as a ``Prediction`` from ``a``'s corner,
    or None if it is not about these two."""
    from ..stats.prediction import Prediction

    def name(n: str) -> str:
        return record.key((resolve(n) if resolve else None) or n)

    corners = (name(stored.name_a), name(stored.name_b))
    if set(corners) != {record.key(a), record.key(b)}:
        return None
    detail = dict(stored.detail)
    detail.setdefault("prob_a", stored.prob_a)
    prediction = Prediction.from_dict(stored.name_a, stored.name_b, detail)
    if corners[0] == record.key(a):
        return prediction
    return Prediction(
        fighter_a=prediction.fighter_b,
        fighter_b=prediction.fighter_a,
        prob_a=1 - prediction.prob_a,
        draw=prediction.draw,
        methods_a=prediction.methods_b,
        methods_b=prediction.methods_a,
        techniques_a=prediction.techniques_b,
        techniques_b=prediction.techniques_a,
    )


class BreakdownService:
    def __init__(self, data_dir: Path, *, stats=None, storage=None) -> None:
        self.data_dir = data_dir
        self.stats = stats
        self.storage = storage

    def _newest(self) -> str | None:
        newest = self.stats._newest() if self.stats is not None else None
        return newest.isoformat() if isinstance(newest, date) else None

    async def breakdown(
        self,
        fighter_a: str,
        fighter_b: str,
        *,
        scheduled_rounds: int = 3,
        division: str | None = None,
        title_fight: bool = False,
    ) -> Breakdown:
        """Today's breakdown of the matchup, or, if they have fought and no rematch is booked,
        the one from before their latest fight with the result."""
        records = await asyncio.to_thread(record.load, self.data_dir, [fighter_a, fighter_b])
        fight = aftermath.find(records, fighter_a, fighter_b)
        if fight is not None and not await self._rematch_booked(fighter_a, fighter_b, fight.on):
            stored = await self._stored_pick(fighter_a, fighter_b, fight.on)
            return await asyncio.to_thread(self._after, fighter_a, fighter_b, division, fight, records, stored)
        return await asyncio.to_thread(
            self._build, fighter_a, fighter_b, scheduled_rounds, division, title_fight, records
        )

    # -- before the fight ----------------------------------------------------

    def _build(self, a, b, rounds, division, title_fight, records) -> Breakdown:
        started = time.monotonic()
        prediction = evaluation = None
        if self.stats is not None:
            prediction = self.stats.predict(a, b, title_fight=title_fight, scheduled_rounds=rounds)
            evaluation = getattr(getattr(self.stats, "model", None), "evaluation", None)
        plan = self._plan(a, b, rounds, division, records, prediction, evaluation)
        composed = compose.write(plan.outline, scheduled_rounds=rounds, division=division)
        newest = records.newest_event.isoformat() if records.newest_event else None
        return Breakdown(
            fighter_a=a, fighter_b=b, text=composed.text, written_at=datetime.now(UTC),
            seconds=time.monotonic() - started, rounds=rounds, division=division, pick=plan.outline.pick,
            outline=plan.text, data_through=self._newest() or newest, issues=self._audit(a, b, composed.text, plan),
        )

    # -- after it ------------------------------------------------------------

    async def _rematch_booked(self, a: str, b: str, last: date | None) -> bool:
        """Whether the two are on a card the bot follows, after their latest fight."""
        if self.storage is None or last is None:
            return False
        resolve = getattr(self.stats, "resolve", None)
        # Ungraded and still ahead: a card that came and went without a result
        # on record is not a booking.
        soon = datetime.now(UTC) - timedelta(days=1)
        try:
            for event_id in await self.storage.events_with_ungraded_predictions():
                for row in await self.storage.predictions_for_event(event_id):
                    if row.graded_at is not None or row.event_start < soon or row.event_start.date() <= last:
                        continue
                    if oriented(row, a, b, resolve) is not None:
                        return True
        except Exception:
            log.exception("Could not look for a booked rematch of %s vs %s", a, b)
        return False

    async def _stored_pick(self, a: str, b: str, on: date | None):
        """The model's pick for this fight as the bot stored it before the card, if it followed that card."""
        if self.storage is None or on is None:
            return None
        try:
            rows = await self.storage.graded_predictions(on - timedelta(days=2))
        except Exception:
            log.exception("Could not read the stored picks for %s vs %s", a, b)
            return None
        resolve = getattr(self.stats, "resolve", None)
        for row in rows:
            if abs((row.event_start.date() - on).days) > 2:
                continue
            prediction = oriented(row, a, b, resolve)
            if prediction is not None:
                return prediction
        return None

    def _after(self, a, b, division, fight: record.Fight, records: record.Records, prediction) -> Breakdown:
        started = time.monotonic()
        rounds = fight.scheduled_rounds or 3
        before = records.as_of(fight.on)
        before.newest_event = fight.on - timedelta(days=1)
        plan = self._plan(a, b, rounds, division, before, prediction, None, today=fight.on)
        composed = compose.write(plan.outline, scheduled_rounds=rounds, division=division)
        called = aftermath.Called.from_outline(plan.outline, plan.decision_chance)
        section = aftermath.write(called, fight, records, a, b)
        return Breakdown(
            fighter_a=a, fighter_b=b, text=f"{composed.text}\n\n{section}", written_at=datetime.now(UTC),
            seconds=time.monotonic() - started, rounds=rounds, division=division, pick=plan.outline.pick,
            outline=plan.text, data_through=before.newest_event.isoformat(),
            issues=self._audit(a, b, composed.text, plan),
            fought_on=fight.on.isoformat(), model_pick_kept=prediction is not None,
        )

    # -- shared --------------------------------------------------------------

    def _plan(self, a, b, rounds, division, records, prediction, evaluation, today=None) -> Plan:
        matchup = dossier.build(
            a, b, records, scheduled_rounds=rounds, division=division, prediction=prediction, today=today
        )
        plan = outline.build(matchup, records, prediction, evaluation)
        names = {f.opponent for k in (matchup.a.key, matchup.b.key) for f in records.fights.get(k, [])}
        names |= {matchup.a.name, matchup.b.name}
        chance = prediction.goes_to_judges if prediction is not None and prediction.has_methods else None
        return Plan(outline.render(plan), plan, sorted(names), chance)

    @staticmethod
    def _audit(a: str, b: str, text: str, plan: Plan) -> list[str]:
        issues = check.audit(text, plan.text, plan.outline, plan.names)
        if issues:
            log.warning("Breakdown of %s vs %s fails its own audit: %s", a, b, "; ".join(issues))
        return issues
