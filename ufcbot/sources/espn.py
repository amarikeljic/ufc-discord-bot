"""Data source backed by ESPN's public MMA endpoints.

Two hosts are used:

``sports.core.api.espn.com``
    The structured "core" feed. Events, fights, athletes and venues are
    separate documents linked by ``$ref``, so building a full card means
    following links. They are fetched concurrently and cached.

``site.web.api.espn.com``
    Only for fighter name search, which the core feed does not offer.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections import OrderedDict
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Protocol
from urllib.parse import quote

from ..models import (
    ODDS_KNOWN,
    ODDS_LAST_KNOWN,
    ODDS_NOT_POSTED,
    Bout,
    Event,
    Fighter,
    FightHistoryEntry,
    JudgeCard,
    segment_rank,
)
from ..util import https, normalise, parse_api_datetime
from .http import HttpClient, HttpError
from .polymarket import PROVIDER as POLYMARKET
from .polymarket import PolymarketOdds

log = logging.getLogger(__name__)

CORE = "https://sports.core.api.espn.com/v2/sports/mma"
LEAGUE = f"{CORE}/leagues/ufc"
SEARCH = "https://site.web.api.espn.com/apis/search/v2"
# The site's own fighter page, which the core feed has no equivalent of: the
# gym, and every fight of a career rather than every UFC fight. A debutant is
# a blank to the ratings and 13 fights deep here.
PROFILE = "https://site.web.api.espn.com/apis/common/v3/sports/mma/ufc/athletes"

# The events endpoint rejects ranges longer than about a year.
MAX_RANGE_DAYS = 364

# Athlete bios and venues barely change; cache them far longer than schedules.
STATIC_TTL = 24 * 60 * 60

# Fighters are held as fighters rather than as the documents they were read
# from. A card resolves two profiles per bout and the same names come back card
# after card, so the profiles are worth keeping -- but a parsed ESPN document
# costs about eight times the JSON it came from, where the dozen fields taken
# out of it cost almost nothing. A full schedule touches a few hundred.
ATHLETE_CACHE = 800


class OddsMemory(Protocol):
    """Somewhere to keep each fight's last price. The bot's database is one."""

    async def bout_odds(self, bout_id: str) -> tuple[dict[str, int], str | None] | None: ...

    async def save_bout_odds(self, bout_id: str, odds: dict[str, int], provider: str | None) -> None: ...


class UFCData:
    """Reads UFC schedules, fight cards and fighter profiles."""

    def __init__(
        self, http: HttpClient, *, odds: PolymarketOdds | None = None, odds_memory: OddsMemory | None = None
    ) -> None:
        self.http = http
        # ESPN has no lines for some cards, Contender Series among them.
        self.odds = odds
        # Where each fight's last price is kept, so a fetch that comes back empty
        # does not take it away. The database, in the bot.
        self.odds_memory = odds_memory
        self._athletes: OrderedDict[str, tuple[float, Fighter]] = OrderedDict()

    @property
    def fighters_cached(self) -> int:
        """Fighters held in memory from ESPN profiles."""
        return len(self._athletes)

    # -- schedules ----------------------------------------------------------

    async def _window_refs(self, start: datetime, end: datetime) -> list[str]:
        url = (
            f"{LEAGUE}/events?limit=100"
            f"&dates={start.strftime('%Y%m%d')}-{end.strftime('%Y%m%d')}"
        )
        payload = await self.http.get_json(url)
        return [https(item["$ref"]) for item in payload.get("items", []) if item.get("$ref")]

    async def _event_refs(self, start: datetime, end: datetime) -> list[str]:
        """Event links covering an arbitrary span.

        The endpoint rejects ranges longer than about a year, so longer spans are
        split into windows and queried in parallel.
        """
        if end <= start:
            return []

        windows: list[tuple[datetime, datetime]] = []
        cursor = start
        while cursor < end:
            stop = min(end, cursor + timedelta(days=MAX_RANGE_DAYS))
            windows.append((cursor, stop))
            cursor = stop + timedelta(days=1)

        results = await asyncio.gather(
            *(self._window_refs(a, b) for a, b in windows), return_exceptions=True
        )

        refs: list[str] = []
        seen: set[str] = set()
        for result in results:
            if isinstance(result, BaseException):
                log.debug("Event window failed: %r", result)
                continue
            for ref in result:
                if ref and ref not in seen:
                    seen.add(ref)
                    refs.append(ref)
        return refs

    async def upcoming_events(self, *, days: int = 90, limit: int = 10) -> list[Event]:
        """Events starting from now, soonest first. Summary only, no fight cards."""
        now = datetime.now(UTC)
        # Reach back a little so a card that started tonight is still listed.
        refs = await self._event_refs(now - timedelta(days=1), now + timedelta(days=days))
        events = await self._load_events(refs, with_bouts=False)
        cutoff = now - timedelta(hours=6)
        upcoming = [event for event in events if event.start >= cutoff]
        upcoming.sort(key=lambda e: e.start)
        return upcoming[:limit]

    async def recent_events(self, *, days: int = 90, limit: int = 10) -> list[Event]:
        """Events that have already happened, most recent first."""
        now = datetime.now(UTC)
        refs = await self._event_refs(now - timedelta(days=days), now)
        events = await self._load_events(refs, with_bouts=False)
        past = [event for event in events if event.start < now]
        past.sort(key=lambda e: e.start, reverse=True)
        return past[:limit]

    async def next_event(self) -> Event | None:
        """The next card, with its full fight card resolved."""
        # Widen the search until something turns up; the calendar can have long gaps.
        for window in (45, 120, 365):
            events = await self.upcoming_events(days=window, limit=1)
            if events:
                return await self.get_event(events[0].id)
        return None

    async def get_event(self, event_id: str, *, ttl: int | None = None) -> Event | None:
        """One event with every bout and fighter resolved.

        Pass a short ``ttl`` during a live card so winner flags are current.
        """
        try:
            payload = await self.http.get_json(f"{LEAGUE}/events/{event_id}", ttl=ttl)
        except HttpError as exc:
            log.warning("Could not load event %s: %r", event_id, exc)
            return None
        return await self._build_event(payload, with_bouts=True)

    async def find_event(self, query: str, *, days: int = 365) -> Event | None:
        """Look up an event by name, nickname or number, e.g. "UFC 325" or "Silva"."""
        wanted = normalise(query)
        if not wanted:
            return None

        now = datetime.now(UTC)
        refs = await self._event_refs(now - timedelta(days=days), now + timedelta(days=days))
        candidates = await self._load_events(refs, with_bouts=False)

        scored: list[tuple[int, tuple[int, float], Event]] = []
        for event in candidates:
            haystack = normalise(f"{event.name} {event.short_name or ''}")
            if wanted == haystack:
                score = 0
            elif haystack.startswith(wanted):
                score = 1
            elif wanted in haystack:
                score = 2
            elif all(token in haystack for token in wanted.split()):
                score = 3
            else:
                continue
            # Names repeat across years, so favour an upcoming card over a past one,
            # then the one nearest to today.
            delta = (event.start - now).total_seconds()
            proximity = (0, delta) if delta >= 0 else (1, -delta)
            scored.append((score, proximity, event))

        if not scored:
            return None
        scored.sort(key=lambda row: (row[0], row[1]))
        return await self.get_event(scored[0][2].id)

    # -- event construction -------------------------------------------------

    async def _load_events(self, refs: list[str], *, with_bouts: bool) -> list[Event]:
        if not refs:
            return []
        payloads = await asyncio.gather(
            *(self.http.get_json(ref) for ref in refs), return_exceptions=True
        )
        built = await asyncio.gather(
            *(
                self._build_event(payload, with_bouts=with_bouts)
                for payload in payloads
                if not isinstance(payload, BaseException)
            ),
            return_exceptions=True,
        )
        for payload in payloads:
            if isinstance(payload, BaseException):
                log.debug("Skipping event that failed to load: %r", payload)
        return [event for event in built if isinstance(event, Event)]

    async def _build_event(self, payload: dict, *, with_bouts: bool) -> Event | None:
        start = parse_api_datetime(payload.get("date"))
        if start is None or not payload.get("id"):
            return None

        event = Event(
            id=str(payload["id"]),
            name=payload.get("name") or payload.get("shortName") or "UFC Event",
            short_name=payload.get("shortName"),
            start=start,
            espn_url=_first_web_link(payload.get("links")),
        )

        competitions = payload.get("competitions") or []

        # Each fight carries the venue inline, so the usual case costs no extra request.
        venue = _venue_from_competitions(competitions)
        if venue is None:
            venue = await self._load_venue(payload.get("venues"))
        if venue:
            event.venue_name, event.venue_city, event.venue_country = venue

        if with_bouts:
            # Broadcaster lives behind another link, so only pay for it on detail views.
            loaded, event.broadcast = await asyncio.gather(
                self._load_bouts(competitions), self._load_broadcast(competitions)
            )
            event.bouts, event.partial = loaded

        # The event date is when the broadcast opens, so when each part of the
        # card starts has to come from the fights on it.
        event.segment_starts = segment_starts(competitions)
        event.main_card_start = event.segment_starts.get(0)

        return event

    async def _load_broadcast(self, competitions: list[dict]) -> str | None:
        """Name of the network carrying the main card, e.g. "ESPN+" or "Paramount+"."""
        main_card = min(
            competitions,
            key=lambda c: c.get("matchNumber") if isinstance(c.get("matchNumber"), int) else 999,
            default=None,
        )
        ref = https((main_card or {}).get("broadcasts", {}).get("$ref"))
        if not ref:
            return None
        try:
            payload = await self.http.get_json(ref)
        except HttpError:
            return None
        for item in payload.get("items", []):
            media = item.get("media") or {}
            name = media.get("shortName") or media.get("name") or media.get("callLetters")
            if name:
                return name
        return None

    async def _load_venue(self, venues: list | None) -> tuple[str | None, str | None, str | None] | None:
        if not venues:
            return None
        ref = https(venues[0].get("$ref"))
        if not ref:
            return None
        try:
            payload = await self.http.get_json(ref, ttl=STATIC_TTL)
        except HttpError:
            return None
        return _venue_fields(payload)

    async def _load_bouts(self, competitions: list[dict]) -> tuple[list[Bout], bool]:
        """Every fight on the card, and whether any of them could not be built.

        A caller deciding that a fight has come off the card needs to know the
        difference between a card without it and a card that did not fully load.
        """
        if not competitions:
            return [], False
        results = await asyncio.gather(
            *(self._build_bout(c) for c in competitions), return_exceptions=True
        )
        bouts = [bout for bout in results if isinstance(bout, Bout)]
        for result in results:
            if isinstance(result, BaseException):
                log.warning("Skipping a fight that failed to load: %r", result)
        return bouts, len(bouts) != len(competitions)

    async def _build_bout(self, competition: dict) -> Bout:
        competitors = sorted(
            competition.get("competitors") or [],
            key=lambda c: c.get("order") if isinstance(c.get("order"), int) else 99,
        )
        fighters = await asyncio.gather(
            *(self._fighter_from_competitor(c) for c in competitors), return_exceptions=True
        )

        winner_id = None
        for competitor in competitors:
            if competitor.get("winner"):
                winner_id = str(competitor.get("id"))
                break

        regulation = (competition.get("format") or {}).get("regulation") or {}

        stats_refs: dict[str, str] = {}
        linescore_refs: dict[str, str] = {}
        for competitor in competitors:
            athlete_id = str(competitor.get("id") or "")
            if not athlete_id:
                continue
            stats_ref = https((competitor.get("statistics") or {}).get("$ref"))
            if stats_ref:
                stats_refs[athlete_id] = stats_ref
            own_ref = https(competitor.get("$ref"))
            if own_ref:
                linescore_refs[athlete_id] = own_ref.split("?")[0] + "/linescores"

        return Bout(
            status_ref=https((competition.get("status") or {}).get("$ref")),
            plays_ref=https((competition.get("details") or {}).get("$ref")),
            stats_refs=stats_refs,
            linescore_refs=linescore_refs,
            id=str(competition.get("id") or ""),
            weight_class=(competition.get("type") or {}).get("text"),
            segment=(competition.get("cardSegment") or {}).get("description"),
            match_number=competition.get("matchNumber")
            if isinstance(competition.get("matchNumber"), int)
            else None,
            rounds=regulation.get("periods"),
            start=parse_api_datetime(competition.get("date")),
            fighters=[f for f in fighters if isinstance(f, Fighter)],
            competitors=len(competitors),
            winner_id=winner_id,
            # The detailed status sits behind another link; the inline winner flag is
            # the cheapest reliable "this fight is done" signal.
            completed=winner_id is not None,
        )

    async def _fighter_from_competitor(self, competitor: dict) -> Fighter | None:
        athlete_ref = https((competitor.get("athlete") or {}).get("$ref"))
        if not athlete_ref:
            return None
        fighter = await self._athlete(athlete_ref)
        if fighter is None:
            return None
        # The record belongs to the bout, not the fighter, so it is fetched per
        # competitor and written onto this caller's own copy.
        fighter.record = await self._load_record(https((competitor.get("record") or {}).get("$ref")))
        return fighter

    async def _athlete(self, athlete_ref: str) -> Fighter | None:
        """One fighter's profile, kept as a Fighter rather than as its document."""
        now = time.monotonic()
        cached = self._athletes.get(athlete_ref)
        if cached is not None and now - cached[0] < STATIC_TTL:
            self._athletes.move_to_end(athlete_ref)
            return replace(cached[1])

        try:
            payload = await self.http.get_json(athlete_ref, ttl=STATIC_TTL, store=False)
        except HttpError:
            return None
        fighter = _fighter_from_payload(payload)
        if fighter is None:
            return None

        self._athletes[athlete_ref] = (now, replace(fighter))
        self._athletes.move_to_end(athlete_ref)
        while len(self._athletes) > ATHLETE_CACHE:
            self._athletes.popitem(last=False)
        return fighter

    # -- per-fight detail --------------------------------------------------

    async def load_odds(self, event: Event, *, ttl: int = 600) -> None:
        """Attach current prices to every bout on the card."""
        await asyncio.gather(
            *(self.load_bout_odds(bout, ttl=ttl, around=event.start) for bout in event.bouts),
            return_exceptions=True,
        )

    async def load_bout_odds(self, bout: Bout, *, ttl: int = 600, around: datetime | None = None) -> None:
        """Attach a price to one bout, and say which kind of price it is.

        ESPN carries a sportsbook line for some fights, but only DraftKings and
        only patchily -- one of thirteen on a numbered card, none at all on
        Contender Series. The market prices every fight on every card, so it is
        the source rather than the fallback it used to be.

        A price fetched is remembered, and nothing that comes back empty can take
        it away. That used to happen to every fight on a card at once: the market
        is asked afresh on every redraw, a fight's market closes the moment the
        fight is settled and its price goes to 1 and 0, and a search that fails
        or times out under the load of a card night comes back with nothing --
        and each of those read as "odds not posted", with nothing kept to fall
        back on. Now:

        * Before the fight locks, a fresh price replaces the remembered one, and
          an empty answer shows the remembered one as the last known.
        * From the moment it locks -- when its part of the card starts, as for
          pick'em -- the remembered price is the closing line, kept for the rest
          of the event and never replaced by a price from inside the fight.
        """
        if self.odds is None:
            return
        now = datetime.now(UTC)
        locks = bout.start or around
        locked = locks is not None and now >= locks
        remembered = await self._remembered_odds(bout)

        if remembered is not None and locked:
            bout.odds, bout.odds_provider = remembered
            bout.odds_state = ODDS_KNOWN
            return

        prices = None
        if not bout.completed:  # a settled market has nothing to say about the fight before it
            try:
                prices = await self.odds.odds_for(bout, around=around or bout.start or now, ttl=ttl)
            except Exception:  # a failed fetch is an empty one, never a reason to lose the price
                log.exception("The market lookup for %s failed", bout.matchup)
        if prices:
            bout.odds, bout.odds_provider, bout.odds_state = prices, POLYMARKET, ODDS_KNOWN
            if self.odds_memory is not None and (remembered is None or remembered[0] != prices):
                await self.odds_memory.save_bout_odds(bout.id, prices, POLYMARKET)
        elif remembered is not None:
            bout.odds, bout.odds_provider = remembered
            bout.odds_state = ODDS_LAST_KNOWN
            log.info("No price for %s from the market just now; showing the last known one", bout.matchup)
        else:
            bout.odds_state = ODDS_NOT_POSTED

    async def _remembered_odds(self, bout: Bout) -> tuple[dict[str, int], str | None] | None:
        """The price kept for this bout, if it was for the two fighters in it now.

        A replacement changes the fight, and the price for the old one says
        nothing about the new one."""
        if self.odds_memory is None or not bout.has_opponents:
            return None
        stored = await self.odds_memory.bout_odds(bout.id)
        if stored is None:
            return None
        odds, provider = stored
        if set(odds) != {fighter.id for fighter in bout.fighters[:2]}:
            return None
        return odds, provider

    async def load_status(self, bout: Bout, *, ttl: int = 30) -> None:
        """Fill the bout's live state and, once over, how it ended."""
        if not bout.status_ref:
            return
        try:
            payload = await self.http.get_json(bout.status_ref, ttl=ttl)
        except HttpError:
            return
        kind = payload.get("type") or {}
        bout.state = kind.get("state")
        bout.period = payload.get("period") if isinstance(payload.get("period"), int) else None
        bout.clock = payload.get("displayClock")
        if kind.get("completed"):
            bout.completed = True
        result = payload.get("result") or {}
        if result:
            bout.result_method = result.get("name") or result.get("displayName")
            bout.result_description = result.get("description") or result.get("displayDescription")
            bout.result_target = (result.get("target") or {}).get("name")
            if result.get("displayName") and "draw" in str(result.get("displayName")).lower():
                bout.result_method = "draw"

    async def load_plays(self, bout: Bout, *, ttl: int = 20) -> list[dict]:
        """Play-by-play for a bout: round starts and ends, knockdowns, takedowns, results."""
        if not bout.plays_ref:
            return []
        separator = "&" if "?" in bout.plays_ref else "?"
        try:
            payload = await self.http.get_json(f"{bout.plays_ref}{separator}limit=300", ttl=ttl)
        except HttpError:
            return []
        plays = [
            {
                "id": str(item.get("id")),
                "sequence": int(item.get("sequenceNumber") or 0),
                "type": (item.get("type") or {}).get("text") or "",
                "period": (item.get("period") or {}).get("number") or 0,
                "clock": (item.get("clock") or {}).get("displayValue"),
                "wallclock": parse_api_datetime(item.get("wallclock")),
            }
            for item in payload.get("items") or []
        ]
        plays.sort(key=lambda play: play["sequence"])
        return plays

    async def load_fight_stats(self, bout: Bout, *, ttl: int = 20) -> dict[str, dict[str, float]]:
        """Cumulative statistics for each fighter in this bout, keyed by athlete id."""
        async def one(athlete_id: str, ref: str) -> tuple[str, dict[str, float]]:
            try:
                payload = await self.http.get_json(ref, ttl=ttl)
            except HttpError:
                return athlete_id, {}
            values: dict[str, float] = {}
            for category in (payload.get("splits") or {}).get("categories") or []:
                for stat in category.get("stats") or []:
                    name = stat.get("name")
                    if not name:
                        continue
                    value = stat.get("value")
                    display = str(stat.get("displayValue") or "")
                    if name == "timeInControl" and ":" in display:
                        minutes, _, seconds = display.partition(":")
                        try:
                            value = int(minutes) * 60 + int(seconds)
                        except ValueError:
                            value = None
                    if isinstance(value, (int, float)):
                        values[name] = float(value)
            return athlete_id, values

        results = await asyncio.gather(
            *(one(athlete_id, ref) for athlete_id, ref in bout.stats_refs.items()),
            return_exceptions=True,
        )
        return {aid: vals for aid, vals in (r for r in results if isinstance(r, tuple)) if vals}

    async def load_scorecards(self, bout: Bout, *, ttl: int = 60) -> list[JudgeCard]:
        """Each judge's scorecard, in judge order. Empty until ESPN publishes them.

        Whole-fight totals only, because that is all ESPN has: across 35 fights
        on five cards from 2024 to 2026, every scorecard it held was one row a
        judge with period 0 -- the fight -- and none had a round. The cards
        usually land a few minutes after the result, and for a finish they do
        not land at all.

        Each fighter's document scores the same three judges, so they are
        matched by the judge rather than by position. A judge only one corner
        has a score from is left out: a card with one side on it is not a card.
        """

        async def one(athlete_id: str, ref: str) -> tuple[str, dict[str, tuple[int, int, str | None]]]:
            try:
                payload = await self.http.get_json(ref, ttl=ttl)
            except HttpError:
                return athlete_id, {}
            judges: dict[str, tuple[int, int, str | None]] = {}
            for item in payload.get("items") or []:
                if item.get("period") not in (0, None):
                    continue  # a round; ESPN has never sent one, and a total is what is shown
                for judge in item.get("linescores") or []:
                    value = judge.get("value")
                    if not isinstance(value, (int, float)):
                        continue
                    official = https((judge.get("official") or {}).get("$ref"))
                    order = judge.get("order") if isinstance(judge.get("order"), int) else 99
                    key = official.split("?")[0] if official else f"order:{order}"
                    judges[key] = (order, int(value), official)
            return athlete_id, judges

        results = await asyncio.gather(
            *(one(athlete_id, ref) for athlete_id, ref in bout.linescore_refs.items()),
            return_exceptions=True,
        )
        sides = {aid: judges for aid, judges in (r for r in results if isinstance(r, tuple)) if judges}
        if len(sides) < 2:
            return []
        shared = set.intersection(*(set(judges) for judges in sides.values()))
        ordered = sorted(shared, key=lambda key: min(judges[key][0] for judges in sides.values()))
        names = await asyncio.gather(
            *(self._judge_name(next(judges[key][2] for judges in sides.values())) for key in ordered),
            return_exceptions=True,
        )
        return [
            JudgeCard(
                judge=name if isinstance(name, str) and name else f"Judge {position}",
                scores={athlete: judges[key][1] for athlete, judges in sides.items()},
            )
            for position, (key, name) in enumerate(zip(ordered, names), start=1)
        ]

    async def _judge_name(self, ref: str | None) -> str | None:
        """The judge's name, or None where ESPN has a placeholder ("Judge 1") or nothing."""
        if not ref:
            return None
        try:
            payload = await self.http.get_json(ref, ttl=STATIC_TTL)
        except HttpError:
            return None
        first = str(payload.get("firstName") or "").strip()
        last = str(payload.get("lastName") or "").strip()
        if first.lower() == "judge" and last.isdigit():
            return None
        return f"{first} {last}".strip() or None

    # -- fighters -----------------------------------------------------------

    async def _load_record(self, ref: str | None) -> str | None:
        if not ref:
            return None
        try:
            payload = await self.http.get_json(ref, ttl=STATIC_TTL)
        except HttpError:
            return None
        for item in payload.get("items", []):
            if item.get("type") == "total" or item.get("name") == "overall":
                return item.get("summary") or item.get("displayValue")
        items = payload.get("items") or []
        return (items[0].get("summary") if items else None) or None

    async def get_fighter(self, athlete_id: str) -> Fighter | None:
        """Full profile for one athlete, including their record and gym."""
        try:
            payload = await self.http.get_json(f"{CORE}/athletes/{athlete_id}", ttl=STATIC_TTL)
        except HttpError:
            return None
        fighter = _fighter_from_payload(payload)
        if fighter is None:
            return None
        fighter.record = await self._load_record(f"{CORE}/athletes/{athlete_id}/records")
        # The gym is only on the site's own page, and the call is the same one
        # the history comes from, so it is cached by the time anyone asks.
        profile = await self._profile(athlete_id)
        if profile:
            athlete = profile.get("athlete") or {}
            fighter.team = ((athlete.get("association") or {}).get("name")) or None
            fighter.record = fighter.record or _summary_record(athlete)
        return fighter

    async def _profile(self, athlete_id: str) -> dict | None:
        """The site feed's fighter page, which carries the gym and the career."""
        try:
            return await self.http.get_json(f"{PROFILE}/{athlete_id}", ttl=STATIC_TTL)
        except HttpError:
            return None

    async def fighter_history(self, athlete_id: str) -> list[FightHistoryEntry]:
        """Every fight of a career, newest first.

        ESPN counts the whole professional record where ufcstats counts the UFC
        part, so this is the only place the bot can see what a fighter did
        before they arrived."""
        payload = await self._profile(athlete_id)
        if not payload:
            return []
        entries = [_history_entry(raw) for raw in (payload.get("eventsMap") or {}).values()]
        found = [e for e in entries if e is not None]
        found.sort(key=lambda e: e.on or datetime.min.replace(tzinfo=UTC), reverse=True)
        return found

    async def search_fighters(self, query: str, *, limit: int = 5) -> list[Fighter]:
        """Search fighters by name. Returns lightweight stubs, id plus display name."""
        query = query.strip()
        if not query:
            return []
        url = f"{SEARCH}?query={quote(query, safe='')}&limit=20&sport=mma"
        try:
            payload = await self.http.get_json(url)
        except HttpError as exc:
            log.warning("Fighter search failed for %r: %r", query, exc)
            return []

        results: list[Fighter] = []
        seen: set[str] = set()
        for group in payload.get("results", []):
            if group.get("type") != "player":
                continue
            for entry in group.get("contents", []):
                if entry.get("sport") != "mma":
                    continue
                athlete_id = _athlete_id_from_uid(entry.get("uid"))
                if not athlete_id or athlete_id in seen:
                    continue
                seen.add(athlete_id)
                results.append(
                    Fighter(
                        id=athlete_id,
                        display_name=entry.get("displayName") or "Unknown",
                        profile_url=(entry.get("link") or {}).get("web"),
                    )
                )
                if len(results) >= limit:
                    return results
        return results


# -- module helpers ---------------------------------------------------------


def segment_starts(competitions: list[dict]) -> dict[int, datetime]:
    """Segment rank -> the earliest fight on that part of the card.

    ESPN dates every fight on a segment with the segment's start, so the
    earliest is the segment's. A fight on no known segment says nothing."""
    starts: dict[int, datetime] = {}
    for competition in competitions:
        rank = segment_rank((competition.get("cardSegment") or {}).get("description"))
        when = parse_api_datetime(competition.get("date"))
        if rank > 2 or when is None:
            continue
        starts[rank] = min(starts.get(rank, when), when)
    return starts


def _athlete_id_from_uid(uid: str | None) -> str | None:
    """ESPN uids look like ``s:3301~a:2335639``; the athlete id is the ``a:`` part."""
    if not uid:
        return None
    for part in uid.split("~"):
        if part.startswith("a:"):
            return part[2:]
    return None


def _summary_record(athlete: dict) -> str | None:
    """The W-L-D line from the site feed, as a fallback for the core records."""
    for stat in ((athlete.get("statsSummary") or {}).get("statistics") or []):
        if stat.get("name") == "wins-losses-draws":
            return stat.get("displayValue") or None
    return None


def _history_entry(raw: dict) -> FightHistoryEntry | None:
    """One fight from the site feed's event map."""
    if not isinstance(raw, dict):
        return None
    opponent = raw.get("opponent") or {}
    status = raw.get("status") or {}
    result = status.get("result") or {}
    period = status.get("period")
    return FightHistoryEntry(
        on=parse_api_datetime(raw.get("gameDate")),
        event=raw.get("name") or raw.get("shortName"),
        opponent=opponent.get("displayName") or opponent.get("fullName"),
        opponent_id=str(opponent.get("id")) if opponent.get("id") else None,
        result=(raw.get("gameResult") or "").strip().upper() or None,
        method=result.get("displayName") or result.get("shortDisplayName"),
        rounds=period if isinstance(period, int) else None,
        clock=status.get("displayClock"),
        title_fight=bool(raw.get("titleFight")),
    )


def _fighter_from_payload(payload: dict) -> Fighter | None:
    if not payload.get("id"):
        return None
    return Fighter(
        id=str(payload["id"]),
        display_name=payload.get("displayName") or payload.get("fullName") or "Unknown",
        nickname=payload.get("nickname") or None,
        weight_class=(payload.get("weightClass") or {}).get("text"),
        height=payload.get("displayHeight"),
        reach=payload.get("displayReach"),
        stance=(payload.get("stance") or {}).get("text"),
        age=payload.get("age") if isinstance(payload.get("age"), int) else None,
        citizenship=payload.get("citizenship"),
        headshot_url=(payload.get("headshot") or {}).get("href"),
        profile_url=_first_web_link(payload.get("links")),
    )


def _first_web_link(links: list | None) -> str | None:
    for link in links or []:
        href = link.get("href")
        if href and href.startswith("http") and "desktop" in (link.get("rel") or []):
            return href
    for link in links or []:
        href = link.get("href")
        if href and href.startswith("http"):
            return href
    return None


def _venue_fields(payload: dict) -> tuple[str | None, str | None, str | None]:
    """Split a venue document into (name, city, country), folding state into the city."""
    address = payload.get("address") or {}
    city = address.get("city")
    state = address.get("state")
    if city and state:
        city = f"{city}, {state}"
    return payload.get("fullName"), city, address.get("country")


def _venue_from_competitions(
    competitions: list[dict],
) -> tuple[str | None, str | None, str | None] | None:
    """Read the venue straight off a fight, avoiding a separate venue lookup."""
    for competition in competitions:
        venue = competition.get("venue")
        if isinstance(venue, dict) and venue.get("fullName"):
            return _venue_fields(venue)
    return None
