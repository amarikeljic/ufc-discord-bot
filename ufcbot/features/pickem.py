"""Pick'em: members pick fight winners and score points from the odds.

The game runs on one card at a time, the next UFC card. A correct pick scores
what a 100-point bet would win at the moneyline when the pick was made, so
underdogs pay more than favourites. A wrong pick costs 100 points, favourite or
not. Draws, no contests and cancelled bouts are void. Picks open once a
sportsbook posts odds for both fighters and can be changed until that part of
the card (prelims or main card) starts.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from difflib import SequenceMatcher

from ..models import Bout, Event
from ..records import PickemBout, PickemRecord, PickemVoid, PredictionRecord
from ..sources.espn import UFCData
from ..storage import Storage
from ..util import format_odds, normalise
from .tracking import VOID_AFTER

# The key live coverage records once a fight's result has posted. Spelled out
# rather than imported: the live module pulls in the embeds and the images.
LIVE_RESULT = "result"

log = logging.getLogger(__name__)

STAKE = 100
WRONG_PICK_POINTS = -STAKE
# A card counts as over this long after it starts, even if a result never posts.
CARD_LENGTH = timedelta(hours=12)

OPEN = "open"
LOCKED = "locked"
NO_ODDS = "no_odds"


@dataclass(slots=True)
class Benchmark:
    """What someone who is not playing would have scored on the same fights."""

    name: str
    wins: int
    losses: int
    points: int

    @property
    def settled(self) -> int:
        return self.wins + self.losses

    @property
    def win_rate(self) -> float:
        return self.wins / self.settled if self.settled else 0.0


def benchmarks(records: list[PredictionRecord]) -> list[Benchmark]:
    """The model's picks and the market's, scored under pick'em rules.

    Only fights that were graded, ended with a winner and had both prices are
    counted: those are exactly the fights a member could have played, which is
    what makes the three numbers comparable.

    They are never ranked among the members. Both pick every fight on the card
    where a member picks the ones they like, and neither is playing for anything,
    so putting them in the standings would be comparing two different games.
    """
    model = Benchmark("\U0001f916 The bot", 0, 0, 0)
    market = Benchmark("\U0001f4b0 The favourites", 0, 0, 0)

    for record in records:
        if record.winner_athlete is None or record.odds_a is None or record.odds_b is None:
            continue
        odds = {record.athlete_a: record.odds_a, record.athlete_b: record.odds_b}
        for side, picked in ((model, record.favourite_athlete), (market, record.market_favourite_athlete)):
            if picked is None:
                continue
            if picked == record.winner_athlete:
                side.wins += 1
                side.points += points_for(odds[picked])
            else:
                side.losses += 1
                side.points += WRONG_PICK_POINTS

    return [side for side in (model, market) if side.settled]


def points_for(odds: int) -> int:
    """What a 100-point bet wins at an American moneyline: +235 -> 235, -290 -> 34."""
    if odds > 0:
        return round(STAKE * odds / 100)
    if odds < 0:
        return max(1, round(STAKE * 100 / -odds))
    # No sportsbook prices a fight at zero, but a bad feed can say so, and this
    # runs while a board is being drawn and again for every stored pick at startup.
    return STAKE


def card_over(event: Event, now: datetime) -> bool:
    """Every fight has a winner, or the card started long enough ago that it must be done."""
    if now - event.start > CARD_LENGTH:
        return True
    fights = event.fights
    return event.start <= now and bool(fights) and all(bout.completed for bout in fights)


async def results_in(data: UFCData, storage: Storage, event: Event, now: datetime) -> bool:
    """Every fight on the card has a result, rather than enough time having passed.

    ``card_over`` gives up after twelve hours so a card whose last result never
    lands still closes. This is the stricter reading, for the things that should
    only happen once the night is genuinely finished.

    ESPN's card only marks a fight done once it names a winner, so a draw or a
    no contest never looks finished from the card alone. UFC 335's Hooper vs.
    Padilla no contest held up its calendar entry and its recap that way. So a
    fight also counts once live coverage has posted its result, and failing
    that its own status is asked, main event first: on a card still under way
    that is one request, for a main event that has not happened yet.
    """
    fights = event.fights
    if not fights or event.start > now:
        return False
    waiting = [bout for bout in fights if not bout.completed]
    if not waiting:
        return True
    posted = await storage.live_posted_many([bout.id for bout in waiting])
    for bout in waiting:
        if LIVE_RESULT in posted[bout.id]:
            continue
        await data.load_status(bout, ttl=60)
        if not (bout.completed or bout.state == "post"):
            return False
    return True


def lock_time(event: Event, bout: Bout) -> datetime:
    """Picks for a bout lock when its part of the card starts."""
    return bout.start or event.start


def bout_status(event: Event, bout: Bout, now: datetime) -> str:
    if bout.completed or now >= lock_time(event, bout):
        return LOCKED
    if not bout.has_opponents or any(f.id not in bout.odds for f in bout.fighters[:2]):
        return NO_ODDS
    return OPEN


def in_card_order(picks: list[PickemRecord], event: Event | None) -> list[PickemRecord]:
    """Picks in the order the card lists its fights, main event first, as the board does.

    Stored picks only know when their fight locked, so a part of the card that
    locks at once came out in the order they were made. A pick on a fight no
    longer on the card goes last; without the card, the stored order stands.
    """
    if event is None:
        return list(picks)
    position = {bout.id: index for index, bout in enumerate(event.ordered_bouts())}
    last = len(position)
    # sorted() is stable, so picks on the same fight keep their stored order.
    return sorted(picks, key=lambda pick: position.get(pick.bout_id, last))


def segment_locks(event: Event) -> list[tuple[str, datetime]]:
    """(segment, lock time) for each part of the card, earliest first."""
    locks: dict[str, datetime] = {}
    for bout in event.fights:
        name = bout.segment or "Card"
        when = lock_time(event, bout)
        locks[name] = min(locks.get(name, when), when)
    return sorted(locks.items(), key=lambda kv: kv[1])


@dataclass(slots=True)
class PickOutcome:
    ok: bool
    message: str
    pick: PickemRecord | None = None


class PickemService:
    def __init__(self, data: UFCData, storage: Storage, *, clock: Callable[[], datetime] | None = None) -> None:
        self.data = data
        self.storage = storage
        self.clock = clock or (lambda: datetime.now(UTC))

    def now(self) -> datetime:
        return self.clock()

    async def load_event(self, event_id: str) -> Event | None:
        """A card with fighters and current odds, fresh enough to take picks against."""
        event = await self.data.get_event(event_id, ttl=60)
        if event is not None:
            await self.data.load_odds(event, ttl=300)
        return event

    async def current_event(self) -> Event | None:
        """The one card pick'em runs on: the soonest UFC card that isn't over.

        Contender Series cards are skipped. Once a card is over, the next card
        takes its place.
        """
        now = self.now()
        recent, upcoming = await asyncio.gather(
            self.data.recent_events(days=2, limit=3), self.data.upcoming_events(days=60, limit=6)
        )
        seen: set[str] = set()
        for summary in sorted(recent + upcoming, key=lambda event: event.start):
            if summary.id in seen or "contender series" in normalise(summary.name):
                continue
            seen.add(summary.id)
            if now - summary.start > CARD_LENGTH:
                continue
            event = await self.load_event(summary.id)
            if event is not None and not card_over(event, now):
                return event
        return None

    async def latest_event(self) -> Event | None:
        """The card to show when nobody named one: the live one, or the last one.

        Not ``current_event``, which is the card pick'em is taking picks for.
        That turns over to the next card the moment the last one ends, so
        between cards it points at one nobody has picked yet -- the right answer
        for a board that is asking for picks, and the wrong one for a command
        that is showing what people picked.

        So: whatever is under way, and otherwise whatever happened most
        recently. Contender Series is skipped the same way it is everywhere
        else in pick'em, because no pick was ever taken on one."""
        now = self.now()
        current = await self.current_event()
        if current is not None and current.start <= now:
            return current

        recent = await self.data.recent_events(days=45, limit=10)
        for summary in sorted(recent, key=lambda event: event.start, reverse=True):
            if summary.start > now or "contender series" in normalise(summary.name):
                continue
            event = await self.load_event(summary.id)
            if event is not None:
                return event
        # Nothing has happened lately, so the card being picked is the best
        # answer there is, even with nothing on it yet.
        return current


    async def make_pick(self, guild_id: int, user_id: int, event_id: str, bout_id: str, athlete_id: str) -> PickOutcome:
        """Save or change a pick, checked against fresh odds and lock times."""
        event = await self.current_event()
        if event is None or event.id != event_id:
            where = f"only open for {event.name}" if event else "not open for any card right now"
            return PickOutcome(False, f"Pick'em is {where}.")
        bout = next((b for b in event.fights if b.id == bout_id), None)
        if bout is None:
            return PickOutcome(False, "That fight is no longer on the card.")

        status = bout_status(event, bout, self.now())
        if status == LOCKED:
            return PickOutcome(False, f"{bout.matchup} is locked.")
        if status == NO_ODDS:
            return PickOutcome(False, f"Odds aren't posted for {bout.matchup} yet.")

        picked = bout.fighter(athlete_id)
        opponent = bout.opponent(athlete_id)
        if picked is None or opponent is None:
            return PickOutcome(False, "That fighter isn't in this bout any more.")

        odds = bout.odds[picked.id]
        record = PickemRecord(
            guild_id=guild_id,
            user_id=user_id,
            espn_event_id=event.id,
            bout_id=bout.id,
            event_name=event.name,
            event_start=event.start,
            athlete_id=picked.id,
            athlete_name=picked.display_name,
            opponent_id=opponent.id,
            opponent_name=opponent.display_name,
            odds=odds,
            points_if_right=points_for(odds),
            locks_at=lock_time(event, bout),
            picked_at=self.now(),
        )
        await self.storage.save_pickem_pick(record)
        return PickOutcome(
            True,
            f"Saved: {picked.display_name} ({format_odds(odds)}) · +{record.points_if_right} pts if right",
            record,
        )

    async def retire_missing(self, event: Event) -> int:
        """Void picks on fights that have left the card, before the card is graded.

        A fight scratched days out would otherwise sit in everyone's picks as
        pending, and in the points they are playing for, until three days after
        the card had come and gone: grading only looks at bouts that have locked,
        and never hears about one that is simply no longer there.
        """
        if not event.bouts or event.partial:
            # Voiding cannot be taken back, so it waits for a card that read cleanly.
            return 0

        voided = 0
        for bout_id, _locks_at in await self.storage.pickem_ungraded_bouts(event.id):
            bout = next((b for b in event.bouts if b.id == bout_id), None)
            if bout is not None and bout.awaiting_names:
                continue  # still on the card; this bot just has not named it yet
            fighters = {f.id for f in bout.fighters[:2]} if bout is not None else None
            voided += await self.storage.void_pickem_picks(bout_id, fighters=fighters)
        if voided:
            log.info("Voided %d pick(s) on fights no longer on %s", voided, event.name)
        return voided

    async def grade_due(self) -> int:
        """Score every pick whose bout has a result. Returns the number of picks graded."""
        now = self.now()
        graded = 0

        # Fights come off a card all week, not just once it is over.
        current = await self.current_event()
        if current is not None:
            graded += await self.retire_missing(current)

        for event_id in await self.storage.pickem_events_awaiting_grading(now):
            event = await self.data.get_event(event_id, ttl=120)
            if event is None:
                continue
            bouts = {bout.id: bout for bout in event.bouts}

            for bout_id, locks_at in await self.storage.pickem_ungraded_bouts(event_id):
                expired = now - locks_at > VOID_AFTER
                bout = bouts.get(bout_id)
                winner = None
                if bout is not None and bout.completed and bout.winner_id:
                    winner = str(bout.winner_id)
                elif bout is not None and not expired:
                    await self.data.load_status(bout, ttl=120)
                    result = (bout.result_method or "").lower()
                    if not (bout.state == "post" and ("draw" in result or "contest" in result)):
                        continue  # no result yet
                elif not expired:
                    continue  # bout missing from the card; wait before voiding it
                graded += await self.storage.grade_pickem_bout(
                    bout_id,
                    winner,
                    loss_points=WRONG_PICK_POINTS,
                    # Whoever was in there at the bell. A member who picked a
                    # fighter who then withdrew is voided, not marked wrong.
                    fighters={f.id for f in bout.fighters[:2]} if bout is not None else None,
                )

        if graded:
            log.info("Graded %d pick'em picks", graded)
        return graded

    async def apply_scoring(self) -> int:
        """Bring stored picks in line with the current scoring rules. Returns rows changed."""
        changes = [
            (points_for(pick.odds), pick.guild_id, pick.user_id, pick.bout_id)
            for pick in await self.storage.pickem_open_picks()
            if pick.points_if_right != points_for(pick.odds)
        ]
        changed = await self.storage.set_pickem_points(changes)
        changed += await self.storage.set_pickem_loss_points(WRONG_PICK_POINTS)
        if changed:
            log.info("Rescored %d pick'em picks", changed)
        return changed

    # -- admin voids ----------------------------------------------------------------

    async def find_bouts(self, guild_id: int, query: str, *, limit: int = 25) -> list[PickemBout]:
        """Fights picked on in this guild that match ``query``, most recent first.

        Forgiving, because it is typed by a person: every word has to match a
        word of either fighter's name or the card, but a word that is nearly
        right counts ("stevenson" finds Gable Steveson). An exact bout id, which
        is what autocomplete hands back, matches only that fight."""
        bouts = await self.storage.pickem_bouts(guild_id, limit=VOID_SEARCH)
        exact = [bout for bout in bouts if bout.bout_id == query.strip()]
        if exact:
            return exact
        words = normalise(query).split()
        # Exact matches first, then the near misses, each most recent first, so
        # a name typed right is never beaten by a newer fight it only resembles.
        exact = [bout for bout in bouts if _matches(words, bout, fuzzy=False)]
        close = [bout for bout in bouts if bout not in exact and _matches(words, bout, fuzzy=True)]
        return (exact + close)[:limit]

    async def void_bout(self, guild_id: int, bout: PickemBout, *, by: int, undo: bool = False) -> VoidResult:
        """Void one fight's picks in a guild, or put them back.

        Only once the fight has locked: before then members can still change
        their picks, and a fight that comes off a card is voided on its own."""
        if undo:
            if not bout.voided:
                return VoidResult(False, f"{bout.matchup} isn't voided, so there is nothing to put back.")
            outcome = await self.storage.restore_pickem_bout(guild_id, bout.bout_id)
        else:
            if bout.voided:
                return VoidResult(False, f"{bout.matchup} is already voided. Run it with `undo: True` to put the points back.")
            if bout.locks_at > self.now():
                return VoidResult(
                    False,
                    f"{bout.matchup} hasn't locked yet, so picks on it can still change. "
                    "If it comes off the card, pick'em voids it on its own.",
                )
            outcome = await self.storage.void_pickem_bout(guild_id, bout.bout_id, voided_by=by)
        if outcome is None:  # changed between the lookup and now
            return VoidResult(False, f"Nothing changed on {bout.matchup}.")
        log.info(
            "%s %s (%s) in guild %s for user %s: %d picks, %+d won, %+d lost",
            "Restored" if undo else "Voided", bout.matchup, bout.bout_id, guild_id, by,
            outcome.picks, outcome.won_points, outcome.lost_points,
        )
        return VoidResult(True, void_message(bout, outcome, undo=undo), outcome)


# How many of a guild's most recent picked fights a void search looks through.
# Far more than anyone scrolls back, and one query against an indexed table.
VOID_SEARCH = 500


@dataclass(slots=True)
class VoidResult:
    ok: bool
    message: str
    outcome: PickemVoid | None = None


def _matches(words: list[str], bout: PickemBout, *, fuzzy: bool) -> bool:
    haystack = normalise(f"{bout.fighters[0]} {bout.fighters[1]} {bout.event_name}").split()

    def hit(word: str, hay: str) -> bool:
        if word in hay:
            return True
        return fuzzy and len(word) >= 5 and SequenceMatcher(None, word, hay).ratio() >= 0.88

    return all(any(hit(word, hay) for hay in haystack) for word in words)


def bout_label(bout: PickemBout) -> str:
    """How a fight reads in the void command's autocomplete."""
    card = bout.event_name.split(":")[0]
    label = f"{bout.matchup} · {card} · {bout.event_start:%b %d, %Y} · {bout.picks} pick{'s' * (bout.picks != 1)}"
    return label + " · voided" if bout.voided else label


def void_message(bout: PickemBout, outcome: PickemVoid, *, undo: bool) -> str:
    where = f"**{bout.matchup}** ({bout.event_name}, {bout.event_start:%b %d, %Y})"
    parts = []
    if outcome.wins:
        parts.append(
            f"{outcome.wins} right pick{'s' * (outcome.wins != 1)} "
            f"{'get back' if undo else 'lose'} {outcome.won_points:,} points"
        )
    if outcome.losses:
        parts.append(
            f"{outcome.losses} wrong pick{'s' * (outcome.losses != 1)} "
            + (f"lose {-outcome.lost_points:,} points again" if undo else f"get back {-outcome.lost_points:,} points")
        )
    if outcome.pending:
        parts.append(
            f"{outcome.pending} ungraded pick{'s' * (outcome.pending != 1)} "
            f"{'go back to waiting for a result' if undo else 'will never be scored'}"
        )
    detail = "; ".join(parts) if parts else "none of them had scored anything"
    if undo:
        return f"Restored {where}. {outcome.picks} picks score what they did before: {detail}."
    return (
        f"Voided {where}. {outcome.picks} picks now score 0: {detail}. "
        "Run it again with `undo: True` to put the points back."
    )
