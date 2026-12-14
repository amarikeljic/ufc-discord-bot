"""Live fight coverage: previews, knockdowns, stats after every round, and official results.

During a card the bot polls ESPN's play-by-play for every bout. Each update is
recorded once in the database, so a restart mid-card never repeats a post. ESPN
only publishes cumulative fight stats, so per-round numbers are the difference
between the totals captured at the end of consecutive rounds.

Order for each fight: "Up next" as they walk out, stats at the end of every
round including the last, then the result once the decision has been read out.

Each card gets a thread in the live channel, opened from a header post the
first time the card has something to say, and everything about the card goes
in it: walkouts, rounds and results. The header is kept as the card's status
-- which fight, which round, or the break between two -- and once the card is
settled it becomes the card's recap (see ``features.recap``). Where a thread
cannot be made the card is covered in the channel, as it was before there were
threads.
"""

from __future__ import annotations

import asyncio
import io
import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import discord

from ..embeds import live_open_embed, live_result_embed, live_round_embed
from ..embeds.common import join
from ..embeds.images import IMAGE_NAME, MatchupImages
from ..embeds.live import live_thread_embed, with_scorecards
from ..models import Bout, Event
from ..sources.espn import UFCData
from ..stats.service import FighterCareer
from ..stats.techniques import method_from_espn, technique_from_espn
from ..storage import Storage
from ..util import truncate

log = logging.getLogger(__name__)

LIVE_TTL = 10
# Odds stop moving once a fight is under way, so they are cached far longer.
ODDS_TTL = 600
# A card is watched from shortly before the first bell until well after it should be over.
WATCH_BEFORE = timedelta(minutes=45)
WATCH_AFTER = timedelta(hours=12)
# ESPN's stat totals trail the round-end play slightly; wait before snapshotting.
STATS_SETTLE = timedelta(seconds=20)
# ESPN logs a "Results" play when the official decision is read. If it never
# arrives, post the result anyway once this long has passed since the fight ended.
OFFICIAL_FALLBACK = timedelta(minutes=10)
# How many fights past the one under way to keep watching, so a walkout is never
# missed if ESPN is slow to mark the fight before it finished.
LOOKAHEAD = 3
# A decision's scorecards reach ESPN a few minutes after the result is read. The
# result goes out without them and the same message is edited once they land;
# this long after the result they are not coming, and the bot stops asking.
SCORECARDS_WAIT = timedelta(hours=2)
SCORECARDS_TTL = 60
RESULT = "result"
CARDS_PENDING = "cards:pending"
CARDS_DONE = "cards"
DECISIONS = ("dec_u", "dec_s", "draw")
# A card's thread archives itself after a day without a post, so it is still
# open for the scorecards edit and drops out of the thread list by Monday.
THREAD_ARCHIVE_MINUTES = 1440
# What ``live_threads`` stores for a card whose thread could not be made.
NO_THREAD = 0

STAT_SOURCES = {
    "sig_l": ("sigStrikesLanded",),
    "sig_a": ("sigStrikesAttempted",),
    "tot_l": ("totalStrikesLanded",),
    "tot_a": ("totalStrikesAttempted",),
    "kd": ("knockDowns",),
    "td_l": ("takedownsLanded",),
    "td_a": ("takedownsAttempted",),
    "sub": ("submissions",),
    "ctrl": ("timeInControl",),
    "head": ("sigDistanceHeadStrikesLanded", "sigClinchHeadStrikesLanded", "sigGroundHeadStrikesLanded"),
    "body": ("sigDistanceBodyStrikesLanded", "sigClinchBodyStrikesLanded", "sigGroundBodyStrikesLanded"),
    "leg": ("sigDistanceLegStrikesLanded", "sigClinchLegStrikesLanded", "sigGroundLegStrikesLanded"),
}


def summarise(raw: dict[str, float]) -> dict[str, float]:
    """ESPN's stat names to the handful shown in live posts."""
    return {key: float(sum(raw.get(name, 0.0) for name in names)) for key, names in STAT_SOURCES.items()}


def subtract(after: dict[str, float], before: dict[str, float] | None) -> dict[str, float]:
    before = before or {}
    return {key: max(0.0, after.get(key, 0.0) - before.get(key, 0.0)) for key in STAT_SOURCES}


def _method_from_plays(plays: list[dict]) -> str | None:
    """ESPN logs a play such as "Unofficial Winner Kotko" before it fills in the official result."""
    for play in reversed(plays):
        if play["type"].lower().startswith("unofficial winner"):
            return method_from_espn(play["type"])
    return None


def card_status(bouts: list[Bout], current: Bout | None, plays: list[dict], *, walking_out: bool) -> tuple[str, ...]:
    """What a card's header says: the fight on now and where it is, as lines.

    ``bouts`` are in the order they are fought and ``current`` is the first of
    them without a posted result, or None once every result is in. A thread is
    only opened once the card has something to post, so there is always a
    fight to name until then.
    """
    if current is None:
        return ("✅ **Card over.** The recap goes here once every pick is graded.",)
    marks = [p for p in plays if p["type"] in ("Round Start", "Round End", "Fight Over")]
    last = marks[-1] if marks else None
    if last is None:
        state = "Walking out" if walking_out else "Up next"
    elif last["type"] == "Round Start":
        state = f"Round {last['period']}"
    elif last["type"] == "Round End" and (not current.rounds or last["period"] < current.rounds):
        state = f"R{last['period']} → R{last['period'] + 1} · between rounds"
    else:
        state = "Fight over · waiting on the result"
    where = join([current.segment, f"fight {bouts.index(current) + 1} of {len(bouts)}"])
    return (f"🥊 **{current.matchup}**", f"{state} · {where}")


def stats_edge(a: dict[str, float], b: dict[str, float]) -> int:
    """1 if the numbers favour A, -1 for B, 0 if too close to call. Not a judge's score."""

    def points(s: dict[str, float]) -> float:
        return s["sig_l"] + 10 * s["kd"] + 3 * s["td_l"] + s["ctrl"] / 20 + 2 * s["sub"]

    pa, pb = points(a), points(b)
    if abs(pa - pb) < max(4.0, 0.15 * max(pa, pb)):
        return 0
    return 1 if pa > pb else -1


class LiveCoverage:
    def __init__(
        self,
        data: UFCData,
        storage: Storage,
        *,
        images: MatchupImages | None = None,
        career_provider: Callable[[str], FighterCareer | None] | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.data = data
        self.storage = storage
        self.images = images
        # Optional: looks up a fighter's ufcstats.com career for the preview's tale of the tape.
        self.career_provider = career_provider
        self.clock = clock or (lambda: datetime.now(UTC))
        # (live channel id, event id) -> the card's thread there, or None to
        # post in the channel. Only cards being covered right now are kept.
        self._threads: dict[tuple[int, str], discord.Thread | None] = {}
        # (live channel id, event id) -> the status the card's header shows, so
        # it is only edited when that changes.
        self._status: dict[tuple[int, str], tuple[str, ...]] = {}

    async def active_events(self) -> list[Event]:
        now = self.clock()
        upcoming, recent = await asyncio.gather(
            self.data.upcoming_events(days=2, limit=5), self.data.recent_events(days=2, limit=3)
        )
        candidates: dict[str, Event] = {}
        for event in upcoming + recent:
            if event.start - WATCH_BEFORE <= now <= event.start + WATCH_AFTER:
                candidates[event.id] = event
        return sorted(candidates.values(), key=lambda e: e.start)

    async def tick(self, channels: list[discord.abc.Messageable]) -> int:
        """Post whatever happened since the last tick. Returns the number of posts."""
        if not channels:
            return 0
        posted = 0
        active = await self.active_events()
        watching = {summary.id for summary in active}
        for cache in (self._threads, self._status):
            for key in [key for key in cache if key[1] not in watching]:
                del cache[key]
        for summary in active:
            event = await self.data.get_event(summary.id, ttl=LIVE_TTL)
            if event is None:
                continue
            await self.data.load_odds(event, ttl=ODDS_TTL)
            # ordered_bouts runs main event first; reversed is the order they are fought.
            bouts = [bout for bout in reversed(event.ordered_bouts()) if bout.has_opponents]
            posted_keys = await self.storage.live_posted_many([bout.id for bout in bouts])
            live = self._in_play([bout for bout in bouts if "result" not in posted_keys[bout.id]])

            # Fetch their play-by-play at once, so the posts below read from cache
            # instead of waiting on one request per fight.
            await asyncio.gather(
                *(self.data.load_plays(bout, ttl=LIVE_TTL) for bout in live), return_exceptions=True
            )
            for bout in live:
                try:
                    posted += await self._cover(event, bout, channels, posted_keys[bout.id])
                except Exception:  # one bout must not stop the card
                    log.exception("Live coverage failed for %s", bout.matchup)
            # Results already posted whose scorecards had not landed yet. An edit,
            # not a post: nothing on the boards changes when they arrive.
            for bout in bouts:
                if CARDS_PENDING in posted_keys[bout.id] and CARDS_DONE not in posted_keys[bout.id]:
                    try:
                        await self._add_scorecards(event, bout, channels)
                    except Exception:  # never worth the rest of the card
                        log.exception("Adding the scorecards failed for %s", bout.matchup)
            try:
                await self._show_status(event, bouts, channels)
            except Exception:  # the header is a nicety; the posts are what matter
                log.exception("Updating the live header for %s failed", event.name)
        return posted

    async def _show_status(self, event: Event, bouts: list[Bout], channels: list[discord.abc.Messageable]) -> None:
        """Edit each thread's header to say where the card is, when that has changed.

        ``bouts`` are in the order they are fought. Once every result is in the
        header says so, and the recap replaces it when the card is settled. A
        process that never saw the card under way leaves a finished card's
        header alone, since by then it may already be the recap."""
        done = await self.storage.live_posted_many([bout.id for bout in bouts])
        current = next((bout for bout in bouts if RESULT not in done[bout.id]), None)
        plays: list[dict] = []
        if current is not None:
            now = self.clock()
            plays = [
                p for p in await self.data.load_plays(current, ttl=LIVE_TTL)
                if p["wallclock"] is None or p["wallclock"] <= now
            ]
        status = card_status(bouts, current, plays, walking_out=current is not None and "open" in done[current.id])
        embed = live_thread_embed(event, status, over=current is None)
        for channel in channels:
            thread = await self._thread(event, channel, create=False)
            key = (getattr(channel, "id", 0), event.id)
            if thread is None or self._status.get(key) == status:
                continue
            if current is None and key not in self._status:
                continue
            try:
                await channel.get_partial_message(thread.id).edit(embed=embed)
            except discord.HTTPException as exc:
                log.debug("Could not update the live header for %s: %r", event.name, exc)
                continue
            self._status[key] = status

    @staticmethod
    def _in_play(pending: list[Bout]) -> list[Bout]:
        """The fights worth asking about, given ``pending`` is in the order they are fought.

        Fights happen one at a time, so polling the whole card every fifteen
        seconds asks ESPN about ten fights that have not begun. This keeps the
        ones already fought but not yet posted, the one under way, and the next
        couple, which is everything that can produce an update. On a twelve-fight
        card it is the difference between twelve requests a tick and about three.
        """
        started = next((i for i, bout in enumerate(pending) if not bout.completed), len(pending))
        return pending[: started + LOOKAHEAD]

    async def _cover(
        self, event: Event, bout: Bout, channels: list[discord.abc.Messageable], done: set[str]
    ) -> int:
        now = self.clock()
        plays = [
            p for p in await self.data.load_plays(bout, ttl=LIVE_TTL)
            if p["wallclock"] is None or p["wallclock"] <= now
        ]
        if not plays:
            return 0

        over = next((p for p in plays if p["type"] == "Fight Over"), None)
        announced = any(p["type"] == "Results" for p in plays)
        final_round = max((p["period"] for p in plays if p["type"] == "Round End"), default=0)

        if not done and over is not None:
            # Joined after the fight ended: skip the play-by-play and post only the result.
            for key in ["open"] + [f"round:{p['period']}" for p in plays if p["type"] == "Round End"]:
                await self.storage.mark_live_posted(bout.id, key)
            done = await self.storage.live_posted(bout.id)

        posted = 0
        record = await self.storage.prediction_for_bout(bout.id)
        if record is not None and {record.athlete_a, record.athlete_b} != {f.id for f in bout.fighters[:2]}:
            # The pick on record was made for a different pairing, so a fighter has
            # been replaced since. Its pick, method and closing line all describe a
            # fight that is not the one about to happen.
            record = None
        odds, source = self._odds(bout, record)

        if "open" not in done:
            if len(odds) < 2:
                # Lines for a fight can land minutes before the walkout, so take one
                # last look rather than posting the preview without them.
                await self.data.load_bout_odds(bout, ttl=LIVE_TTL)
                odds, source = self._odds(bout, record)
            embed = live_open_embed(
                event_name=event.name,
                bout=bout,
                record=record,
                odds=odds,
                odds_source=source,
                careers=self._careers(bout),
            )
            image = await self._matchup(bout)
            if image:
                embed.set_image(url=f"attachment://{IMAGE_NAME}")
            await self._send(await self._destinations(event, channels), embed=embed, image=image)
            await self._mark(bout, "open", done)
            posted += 1

        for play in plays:
            if play["type"] != "Round End":
                continue
            round_number = play["period"]
            key = f"round:{round_number}"
            if key in done:
                continue
            if play["wallclock"] and now - play["wallclock"] < STATS_SETTLE:
                continue
            totals = await self._totals(bout)
            if totals is None:
                continue
            previous = await self.storage.live_snapshot(bout.id, round_number - 1)
            delta = {athlete: subtract(stats, (previous or {}).get(athlete)) for athlete, stats in totals.items()}
            await self.storage.save_live_snapshot(bout.id, round_number, totals)

            a, b = bout.fighters[0], bout.fighters[1]
            edge = stats_edge(delta[a.id], delta[b.id]) if a.id in delta and b.id in delta else 0
            stopped = await self._ended_in_round(bout, round_number, final_round, over)
            embed = live_round_embed(
                event_name=event.name, bout=bout, round_number=round_number, stats=delta, edge=edge, stopped=stopped
            )
            leader = a if edge > 0 else b if edge < 0 else None
            if leader and leader.headshot_url:
                embed.set_thumbnail(url=leader.headshot_url)
            await self._send(await self._destinations(event, channels), embed=embed)
            await self._mark(bout, key, done)
            posted += 1

        if over is not None and "result" not in done:
            final_posted = final_round == 0 or f"round:{final_round}" in done
            waited = now - (over["wallclock"] or now)
            # Round stats first, then the result, unless the stats never turn up.
            if final_posted or waited >= OFFICIAL_FALLBACK:
                posted += await self._post_result(
                    event, bout, channels, record, odds, final_round, announced, waited, plays
                )

        return posted

    async def _post_result(
        self,
        event,
        bout,
        channels,
        record,
        odds,
        final_round: int,
        announced: bool,
        waited: timedelta,
        plays: list[dict],
    ) -> int:
        if not announced and waited < OFFICIAL_FALLBACK:
            return 0
        await self.data.load_status(bout, ttl=LIVE_TTL)
        method = method_from_espn(bout.result_method)
        no_contest = "contest" in (bout.result_method or "").lower()
        finished = bout.state == "post" or bout.completed
        # Wait until ESPN has named the winner, or confirmed there is none.
        if not finished or (not bout.winner_id and method != "draw" and not no_contest):
            return 0

        if method is None:
            # ESPN sets the winner flag before it fills in how the fight ended, and this
            # post only goes out once. Try again uncached, then read the play-by-play,
            # rather than posting a result that never says how it was won.
            await self.data.load_status(bout, ttl=0)
            method = method_from_espn(bout.result_method) or _method_from_plays(plays)
            no_contest = "contest" in (bout.result_method or "").lower()
            if method is None and not no_contest and waited < OFFICIAL_FALLBACK:
                return 0

        totals = await self._totals(bout) or {}
        # Asked for on a finish as well, and shown only if ESPN has them: a card
        # up to the stoppage is worth seeing, but ESPN has never published one.
        scorecards = await self.data.load_scorecards(bout) if bout.has_opponents and not no_contest else []
        winner = bout.fighter(str(bout.winner_id)) if bout.winner_id else None
        embed = live_result_embed(
            event_name=event.name,
            odds_source=self._odds(bout, record)[1],
            bout=bout,
            winner=winner,
            method=method,
            technique=technique_from_espn(method, bout.result_description, bout.result_target),
            round_number=bout.period or final_round or None,
            clock=bout.clock,
            totals=totals,
            scorecards=scorecards,
            record=record,
            odds=odds,
        )
        image = await self._matchup(bout, winner_id=winner.id if winner else None)
        if image:
            embed.set_image(url=f"attachment://{IMAGE_NAME}")
        sent = await self._send(await self._destinations(event, channels), embed=embed, image=image)
        await self.storage.mark_live_posted(bout.id, RESULT)
        if method in DECISIONS and not scorecards and sent:
            # Posted now rather than held for them; the same message is edited
            # once they land. Remembered in the database, so a restart in
            # between still makes the edit.
            for message in sent:
                await self.storage.save_live_message(
                    bout.id, RESULT, message.channel.id, message.id, embed.to_dict(), posted_at=self.clock()
                )
            await self.storage.mark_live_posted(bout.id, CARDS_PENDING)
        return 1

    async def _add_scorecards(self, event: Event, bout: Bout, channels: list[discord.abc.Messageable]) -> None:
        """Edit a decision's result post once its scorecards are published.

        The embed is the one that was posted, with the cards put in above the
        fight totals; nothing else on it is rebuilt. A failed edit is logged
        and tried again on the next tick, until SCORECARDS_WAIT is up.
        """
        waiting = await self.storage.live_messages(bout.id, RESULT)
        if not waiting:
            await self.storage.mark_live_posted(bout.id, CARDS_DONE)
            return
        if self.clock() - min(posted_at for *_rest, posted_at in waiting) > SCORECARDS_WAIT:
            log.info("No scorecards for %s after %s; the result stays as posted", bout.matchup, SCORECARDS_WAIT)
            for channel_id, *_rest in waiting:
                await self.storage.forget_live_message(bout.id, RESULT, channel_id)
            await self.storage.mark_live_posted(bout.id, CARDS_DONE)
            return

        cards = await self.data.load_scorecards(bout, ttl=SCORECARDS_TTL)
        if not cards:
            return
        winner = bout.fighter(str(bout.winner_id)) if bout.winner_id else None
        by_id = {getattr(channel, "id", None): channel for channel in channels}
        for channel in channels:
            thread = await self._thread(event, channel, create=False)
            if thread is not None:
                by_id[thread.id] = thread
        for channel_id, message_id, posted, _posted_at in waiting:
            channel = by_id.get(channel_id)
            if channel is None:
                # That server stopped taking live posts; there is nothing to edit there.
                await self.storage.forget_live_message(bout.id, RESULT, channel_id)
                continue
            embed = with_scorecards(discord.Embed.from_dict(posted), bout, winner, cards)
            try:
                await channel.get_partial_message(message_id).edit(embed=embed)
            except discord.NotFound:
                pass  # deleted; there is nothing left to add them to
            except discord.HTTPException as exc:
                log.warning(
                    "Could not add the scorecards to the %s result in %s: %r; trying again next tick",
                    bout.matchup, getattr(channel, "name", channel_id), exc,
                )
                continue
            await self.storage.forget_live_message(bout.id, RESULT, channel_id)
        if not await self.storage.live_messages(bout.id, RESULT):
            await self.storage.mark_live_posted(bout.id, CARDS_DONE)

    async def _destinations(self, event: Event, channels: list[discord.abc.Messageable]) -> list[discord.abc.Messageable]:
        """Where a post about ``event`` goes: each channel's thread for the card,
        or the channel itself where there is no thread."""
        return [await self._thread(event, channel) or channel for channel in channels]

    async def _thread(
        self, event: Event, channel: discord.abc.Messageable, *, create: bool = True
    ) -> discord.Thread | None:
        """The card's thread in this channel, opened now if it has none and ``create`` is set."""
        guild = getattr(channel, "guild", None)
        if guild is None or not isinstance(channel, discord.TextChannel):
            return None
        key = (channel.id, event.id)
        if key in self._threads:
            return self._threads[key]

        stored = await self.storage.live_thread(channel.id, event.id)
        if stored == NO_THREAD:
            self._threads[key] = None
            return None
        if stored is not None:
            thread = guild.get_thread(stored)
            if thread is None:
                try:
                    thread = await guild.fetch_channel(stored)
                except discord.NotFound:
                    # Deleted by someone; the card gets a new one below.
                    await self.storage.forget_live_thread(channel.id, event.id)
                    thread = None
                except discord.HTTPException as exc:
                    log.warning("Could not look up the live thread for %s: %r", event.name, exc)
                    return None  # this post goes in the channel; the next one asks again
            if isinstance(thread, discord.Thread):
                self._threads[key] = thread
                return thread
        return await self._open_thread(event, channel) if create else None

    async def _open_thread(self, event: Event, channel: discord.TextChannel) -> discord.Thread | None:
        """Post the card's header in the channel and open its thread from it."""
        permissions = channel.permissions_for(channel.guild.me)
        if not (permissions.create_public_threads and permissions.send_messages_in_threads):
            # Not remembered, so granting the permission mid-card starts using
            # a thread from the next post.
            return None
        try:
            header = await channel.send(embed=live_thread_embed(event))
        except discord.HTTPException as exc:
            log.warning("Could not post the live header for %s in %s: %r", event.name, channel.name, exc)
            return None
        try:
            thread = await header.create_thread(
                name=truncate(f"{event.name} · Live", 100), auto_archive_duration=THREAD_ARCHIVE_MINUTES
            )
        except discord.HTTPException as exc:
            log.warning("Could not open a live thread for %s in %s: %r", event.name, channel.name, exc)
            await self.storage.save_live_thread(channel.guild.id, channel.id, event.id, NO_THREAD)
            self._threads[(channel.id, event.id)] = None
            return None
        await self.storage.save_live_thread(channel.guild.id, channel.id, event.id, thread.id)
        self._threads[(channel.id, event.id)] = thread
        log.info("Opened the live thread for %s in %s", event.name, channel.name)
        return thread

    def _lost_thread(self, thread: discord.Thread) -> None:
        """Stop using a thread Discord no longer lets the bot post in."""
        for key, known in list(self._threads.items()):
            if known is thread:
                self._threads[key] = None

    async def _ended_in_round(self, bout: Bout, round_number: int, final_round: int, over: dict | None) -> bool:
        """Whether the fight was finished inside this round rather than going the distance.

        ESPN's round-end clock is not a reliable signal, so this uses the result:
        the last round of a fight that ended early, or that ended by KO/TKO or submission.
        """
        if over is None or round_number != final_round:
            return False
        if bout.rounds and final_round < bout.rounds:
            return True
        await self.data.load_status(bout, ttl=LIVE_TTL)
        return method_from_espn(bout.result_method) in ("ko", "sub")

    def _careers(self, bout: Bout) -> dict[str, FighterCareer]:
        """Career stats for both fighters, keyed by athlete id. Empty when the model is off."""
        if self.career_provider is None:
            return {}
        careers = {}
        for fighter in bout.fighters[:2]:
            career = self.career_provider(fighter.display_name)
            if career is not None:
                careers[fighter.id] = career
        return careers

    async def _mark(self, bout: Bout, key: str, done: set[str]) -> None:
        await self.storage.mark_live_posted(bout.id, key)
        done.add(key)

    async def _matchup(self, bout: Bout, *, winner_id: str | None = None) -> bytes | None:
        if self.images is None or not bout.has_opponents:
            return None
        try:
            return await self.images.matchup(bout.fighters[0], bout.fighters[1], winner_id=winner_id)
        except Exception as exc:  # the post still goes out without art
            log.debug("Matchup image failed for %s: %r", bout.matchup, exc)
            return None

    async def _totals(self, bout: Bout) -> dict[str, dict[str, float]] | None:
        raw = await self.data.load_fight_stats(bout, ttl=LIVE_TTL)
        if len(raw) < 2:
            return None
        return {athlete: summarise(values) for athlete, values in raw.items()}

    @staticmethod
    def _odds(bout: Bout, record) -> tuple[dict[str, int], str | None]:
        """(lines, where they came from): the locked closing line if there is one, else the current one.

        ``record`` is only ever passed here once it has been confirmed to describe
        this pairing.
        """
        if record is not None and record.odds_a is not None and record.odds_b is not None:
            # Recorded before the card; the book behind it was not stored.
            return {record.athlete_a: record.odds_a, record.athlete_b: record.odds_b}, None
        return dict(bout.odds), bout.odds_provider

    async def _send(
        self,
        channels: list[discord.abc.Messageable],
        *,
        content: str | None = None,
        embed: discord.Embed | None = None,
        image: bytes | None = None,
    ) -> list[discord.Message]:
        """Post to every destination. Returns the messages that went out.

        A thread that has been deleted or locked under the bot hands its post to
        the channel it was in, and the rest of the card goes to the channel."""
        sent: list[discord.Message] = []
        queue = list(channels)
        while queue:
            channel = queue.pop(0)
            kwargs: dict = {}
            if content:
                kwargs["content"] = content
            if embed is not None:
                kwargs["embed"] = embed
            if image:
                # A File is consumed by sending, so each channel gets its own.
                kwargs["file"] = discord.File(io.BytesIO(image), filename=IMAGE_NAME)
            try:
                sent.append(await channel.send(**kwargs))
            except (discord.NotFound, discord.Forbidden) as exc:
                if not isinstance(channel, discord.Thread):
                    log.warning("Live post failed in %s: %r", getattr(channel, "name", channel), exc)
                    continue
                log.warning("Live thread %s refused a post (%r); using its channel", channel.name, exc)
                self._lost_thread(channel)
                if channel.parent is not None and channel.parent not in channels:
                    queue.insert(0, channel.parent)
            except discord.HTTPException as exc:
                log.warning("Live post failed in %s: %r", getattr(channel, "name", channel), exc)
        return sent
