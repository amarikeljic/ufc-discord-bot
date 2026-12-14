"""The card recap: once the night is settled, the card's live header becomes its recap.

The header is the post the card's live thread hangs off, so the recap sits in
the live channel with every walkout, round and result one tap away. A server
with no thread for the card -- no live channel, or no permission to open one --
gets the recap as a post of its own instead.

Settled means every fight on the card has a result, the model's pick on each
has been graded, and so has every pick'em pick: the recap quotes all three,
and a post that went out a fight early would have to be wrong about one of
them. The model's grading waits for ESPN to say how a fight ended, so the last
of that can trail the final result by up to an hour, until the hourly pass.

Ratings moves are not in it. They come from the fight dataset, which lands a
day or two after the card, and are announced on their own when it does.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import discord

from ..embeds.recap import card_recap_embed
from ..models import Event
from ..records import GuildSettings
from ..sources.espn import UFCData
from ..storage import Storage
from .cardwatch import news_channel
from .pickem import results_in

log = logging.getLogger(__name__)

NOTICE = "card_recap"
# A card is only recapped this soon after it starts. The bot coming back after a
# day down, or deploying for the first time, does not dig up last week's card.
RECAP_WITHIN = timedelta(hours=36)
CARD_TTL = 120


class CardRecaps:
    def __init__(self, data: UFCData, storage: Storage, *, clock: Callable[[], datetime] | None = None) -> None:
        self.data = data
        self.storage = storage
        self.clock = clock or (lambda: datetime.now(UTC))

    async def settled_cards(self) -> list[Event]:
        """Recent cards whose every result, model pick and pick'em pick is in."""
        now = self.clock()
        settled = []
        for summary in await self.data.recent_events(days=2, limit=3):
            if now - summary.start > RECAP_WITHIN:
                continue
            card = await self.data.get_event(summary.id, ttl=CARD_TTL)
            if card is None or not await results_in(self.data, self.storage, card, now):
                continue
            on_card = {bout.id for bout in card.fights}
            records = await self.storage.predictions_for_event(card.id)
            if any(r.graded_at is None for r in records if r.bout_id in on_card):
                continue
            if card.id in await self.storage.pickem_events_awaiting_grading(now):
                continue
            settled.append(card)
        return settled

    async def post(self, guild: discord.Guild, settings: GuildSettings, card: Event) -> bool:
        """Put the card's recap up in this server, once. True if it went up."""
        channel = news_channel(guild, settings)
        if channel is None:
            return False
        if not await self.storage.notice_due(NOTICE, f"{guild.id}:{card.id}"):
            return False
        records = await self.storage.predictions_for_event(card.id)
        picks = await self.storage.pickem_card_picks(guild.id, card.id)
        try:
            if await self._replace_header(guild, settings, card, records, picks):
                log.info("Turned the %s live header into its recap in guild %s", card.name, guild.id)
                return True
            await channel.send(embed=card_recap_embed(card, records, picks))
        except discord.HTTPException as exc:
            # Marked as said already; one missed recap is better than two.
            log.warning("Could not post the %s recap in guild %s: %r", card.name, guild.id, exc)
            return False
        log.info("Posted the %s recap in guild %s", card.name, guild.id)
        return True

    async def _replace_header(self, guild, settings, card, records, picks) -> bool:
        """Edit the card's live header into the recap. False if it has none.

        A thread opened from a message shares that message's id, so the
        thread's id is the header's."""
        live = guild.get_channel(settings.live_channel_id or 0)
        if not isinstance(live, discord.TextChannel):
            return False
        thread_id = await self.storage.live_thread(live.id, card.id)
        if not thread_id:
            return False
        try:
            await live.get_partial_message(thread_id).edit(embed=card_recap_embed(card, records, picks, thread=True))
        except discord.NotFound:
            return False  # someone deleted the header; the recap is posted instead
        return True
