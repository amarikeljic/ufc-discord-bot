"""Breakdowns for the bot: each matchup saved, then checked when asked for again.

A breakdown is built entirely by the code (``compose.py``), so it takes about a
second and the same data always gives the same text. Each one is still saved,
under the pair of fighters (either order), the rounds and the division, so a
matchup has one breakdown with a history rather than a new one per request.

A later request for the same fight checks the saved one against today's data
before it is posted: the breakdown is rebuilt, and every sentence compared by
key with the saved version, so the file records exactly which facts moved,
appeared or went -- and, if a new result moved the pick, that it did. It is not
checked again until either fighter has fought.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path

from . import check, compose, dossier, outline, record

log = logging.getLogger(__name__)

CACHE_DIR = "breakdowns"


@dataclass(slots=True)
class Review:
    at: str
    issues: list[str]
    """What changed since the saved version; empty when nothing did."""
    changed: bool
    remaining: list[str] = field(default_factory=list)
    """What the audit still finds in the new text (it should find nothing)."""
    rewritten: bool = False
    """The pick itself moved with new results."""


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
    """The outline it was built from, or last checked against."""
    data_through: str | None = None
    """Newest fight in the data it was built from, or last checked against."""
    issues: list[str] = field(default_factory=list)
    """What the audit found when it was first built."""
    reviews: list[Review] = field(default_factory=list)
    facts: dict[str, str] = field(default_factory=dict)
    """Every sentence by key, for the next check to compare against."""
    cached: bool = False

    @property
    def reviewed(self) -> bool:
        return bool(self.reviews)

    @property
    def last_review(self) -> Review | None:
        return self.reviews[-1] if self.reviews else None


@dataclass(slots=True)
class Plan:
    """A freshly built outline and what the audit needs alongside it."""

    text: str
    outline: outline.Outline
    names: list[str]


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


class BreakdownService:
    def __init__(self, data_dir: Path, *, stats=None) -> None:
        self.data_dir = data_dir
        self.cache_dir = data_dir / CACHE_DIR
        self.stats = stats
        self._lock = asyncio.Lock()
        """One build or check at a time, so the same matchup is never made twice at once."""

    def _newest(self) -> str | None:
        newest = self.stats._newest() if self.stats is not None else None
        return newest.isoformat() if isinstance(newest, date) else None

    def path_for(self, a: str, b: str, *, scheduled_rounds: int = 3, division: str | None = None) -> Path:
        """One file per matchup: the pair in either order, the rounds, the division."""
        first, second = sorted((record.key(a), record.key(b)))
        name = f"{_slug(first)}__{_slug(second)}__{scheduled_rounds}r"
        if division:
            name += f"__{_slug(division)}"
        return self.cache_dir / f"{name}.json"

    def _path_of(self, saved: Breakdown) -> Path:
        return self.path_for(saved.fighter_a, saved.fighter_b, scheduled_rounds=saved.rounds, division=saved.division)

    def saved(self, a: str, b: str, *, scheduled_rounds: int = 3, division: str | None = None) -> Breakdown | None:
        return self._read(self.path_for(a, b, scheduled_rounds=scheduled_rounds, division=division))

    def needs_review(self, saved: Breakdown) -> bool:
        """Never checked, or checked against data older than what is here now."""
        if not saved.reviewed:
            return True
        newest = self._newest()
        return newest is not None and saved.data_through != newest

    # -- building ------------------------------------------------------------

    async def breakdown(
        self,
        fighter_a: str,
        fighter_b: str,
        *,
        scheduled_rounds: int = 3,
        division: str | None = None,
        title_fight: bool = False,
    ) -> Breakdown:
        """The breakdown for a matchup: the saved one, checked if the data has moved, or a new one."""
        path = self.path_for(fighter_a, fighter_b, scheduled_rounds=scheduled_rounds, division=division)
        async with self._lock:
            existing = await asyncio.to_thread(self._read, path)
            if existing is not None:
                if self.needs_review(existing):
                    return await asyncio.to_thread(self._review, path, existing, title_fight)
                return existing
            result = await asyncio.to_thread(
                self._build, fighter_a, fighter_b, scheduled_rounds, division, title_fight
            )
            await asyncio.to_thread(self._save, path, result)
            return result

    async def review(self, saved: Breakdown, *, title_fight: bool = False) -> Breakdown:
        """Check a saved breakdown against today's data, if it has not been already."""
        path = self._path_of(saved)
        async with self._lock:
            current = await asyncio.to_thread(self._read, path) or saved
            if not self.needs_review(current):
                return current
            return await asyncio.to_thread(self._review, path, current, title_fight)

    def _build(self, a: str, b: str, rounds: int, division: str | None, title_fight: bool) -> Breakdown:
        started = time.monotonic()
        plan = self._plan(a, b, rounds, division, title_fight)
        composed = compose.write(plan.outline, scheduled_rounds=rounds, division=division)
        issues = check.audit(composed.text, plan.text, plan.outline, plan.names)
        if issues:
            log.warning("Breakdown of %s vs %s fails its own audit: %s", a, b, "; ".join(issues))
        return Breakdown(
            fighter_a=a,
            fighter_b=b,
            text=composed.text,
            written_at=datetime.now(UTC),
            seconds=time.monotonic() - started,
            rounds=rounds,
            division=division,
            pick=plan.outline.pick,
            outline=plan.text,
            data_through=self._newest(),
            issues=issues,
            facts=composed.facts,
        )

    def _review(self, path: Path, current: Breakdown, title_fight: bool) -> Breakdown:
        plan = self._plan(current.fighter_a, current.fighter_b, current.rounds, current.division, title_fight)
        composed = compose.refresh(current.facts, plan.outline, scheduled_rounds=current.rounds, division=current.division)
        changes = list(composed.changes)
        moved = plan.outline.pick != current.pick
        if moved:
            changes.insert(0, f"New results moved the pick from {current.pick} to {plan.outline.pick}.")
        remaining = check.audit(composed.text, plan.text, plan.outline, plan.names)
        log.info("Checked %s vs %s: %d changes", current.fighter_a, current.fighter_b, len(changes))
        current.reviews.append(
            Review(at=datetime.now(UTC).isoformat(), issues=changes, changed=bool(changes), remaining=remaining, rewritten=moved)
        )
        current.text, current.facts, current.pick = composed.text, composed.facts, plan.outline.pick
        current.outline, current.data_through = plan.text, self._newest()
        self._save(path, current)
        current.cached = True
        return current

    def _plan(self, a, b, rounds, division, title_fight) -> Plan:
        records = record.load(self.data_dir, [a, b])
        prediction = evaluation = None
        if self.stats is not None:
            prediction = self.stats.predict(a, b, title_fight=title_fight, scheduled_rounds=rounds)
            model = getattr(self.stats, "model", None)
            evaluation = getattr(model, "evaluation", None)
        matchup = dossier.build(a, b, records, scheduled_rounds=rounds, division=division, prediction=prediction)
        plan = outline.build(matchup, records, prediction, evaluation)
        names = {f.opponent for k in (matchup.a.key, matchup.b.key) for f in records.fights.get(k, [])}
        names |= {matchup.a.name, matchup.b.name}
        return Plan(outline.render(plan), plan, sorted(names))

    # -- the files -----------------------------------------------------------

    def _read(self, path: Path) -> Breakdown | None:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        try:
            reviews = [Review(**r) for r in payload.pop("reviews", [])]
            payload["written_at"] = datetime.fromisoformat(payload["written_at"])
            known = set(Breakdown.__dataclass_fields__) - {"cached", "reviews"}
            result = Breakdown(**{k: v for k, v in payload.items() if k in known}, reviews=reviews)
        except (KeyError, TypeError, ValueError):
            log.warning("Ignoring unreadable saved breakdown %s", path.name)
            return None
        result.cached = True
        return result

    def _save(self, path: Path, result: Breakdown) -> None:
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        payload = asdict(result)
        payload.pop("cached", None)
        payload["written_at"] = result.written_at.isoformat()
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(payload, indent=1), encoding="utf-8")
        temporary.replace(path)
