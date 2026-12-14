"""Pick'em buttons and the private picker.

The two buttons on the card's board are persistent: their custom ids carry the
event id, and ``PICKEM_BUTTONS`` is registered with the bot at startup, so they
keep working after a restart. The picker itself is an ephemeral message with one
winner menu per fight, four fights to a page.
"""

from __future__ import annotations

import asyncio
import logging
import math
from typing import TYPE_CHECKING

import discord

from ..embeds.pickem import pickem_card_embed, pickem_picker_embed
from ..features.pickem import NO_ODDS, OPEN, bout_status, in_card_order, points_for
from ..util import format_odds, truncate

if TYPE_CHECKING:
    from ..features.pickem import PickemService
    from ..models import Bout, Event
    from ..records import PickemRecord

log = logging.getLogger(__name__)

PAGE_SIZE = 4
PICKER_TIMEOUT = 840  # just under Discord's 15-minute interaction window


async def open_picker(interaction: discord.Interaction) -> None:
    """Show the private picker for the card pick'em is running on."""
    if interaction.guild_id is None:
        await interaction.response.send_message("Pick'em works inside a server.", ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True, thinking=True)
    service: PickemService = interaction.client.pickem

    event = await service.current_event()
    if event is None:
        await interaction.followup.send(
            "No card is open for picks right now. Picks open once odds are posted.", ephemeral=True
        )
        return

    view = PickerView(service, event, user_id=interaction.user.id, guild_id=interaction.guild_id)
    embed = await view.refresh()
    await interaction.followup.send(embed=embed, view=view, ephemeral=True)


class PickerView(discord.ui.View):
    def __init__(self, service: PickemService, event: Event, *, user_id: int, guild_id: int, page: int = 0) -> None:
        super().__init__(timeout=PICKER_TIMEOUT)
        self.service = service
        self.user_id = user_id
        self.guild_id = guild_id
        self.page = page
        self.notice: str | None = None
        # One interaction at a time. Every callback below rebuilds the view in
        # place -- clear_items() then add them back -- while awaiting a database
        # read and, on a pick, a fetch to ESPN. Two clicks landing inside that
        # window used to interleave: one coroutine emptying the components while
        # another was halfway through rebuilding them, and both then racing to
        # edit the same message. That is what picking or paging quickly broke.
        self._turn_lock = asyncio.Lock()
        self.set_event(event)

    def set_event(self, event: Event) -> None:
        self.event = event
        self.bouts = event.fights
        self.pages = max(1, math.ceil(len(self.bouts) / PAGE_SIZE))
        self.page = min(self.page, self.pages - 1)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return interaction.user.id == self.user_id

    async def refresh(self) -> discord.Embed:
        """Rebuild the menus from saved picks and return the matching embed."""
        picks = {
            pick.bout_id: pick
            for pick in await self.service.storage.pickem_user_picks(self.guild_id, self.user_id, self.event.id)
        }
        now = self.service.now()
        self.clear_items()
        for bout in self.bouts[self.page * PAGE_SIZE : (self.page + 1) * PAGE_SIZE]:
            self.add_item(BoutSelect(self, bout, picks.get(bout.id), now))

        if self.pages > 1:
            back = discord.ui.Button(
                label="◀ Back", style=discord.ButtonStyle.secondary,
                disabled=self.page == 0, row=4, custom_id="pickem:back",
            )
            back.callback = self._back
            forward = discord.ui.Button(
                label="Next ▶", style=discord.ButtonStyle.secondary,
                disabled=self.page >= self.pages - 1, row=4, custom_id="pickem:next",
            )
            forward.callback = self._forward
            self.add_item(back)
            self.add_item(forward)

        return pickem_picker_embed(self.event, picks, page=self.page, pages=self.pages, now=now, notice=self.notice)

    async def _turn(self, interaction: discord.Interaction, step: int) -> None:
        # Acknowledged before any work: rebuilding the page reads the database,
        # and Discord gives an interaction three seconds to be answered at all.
        await interaction.response.defer()
        async with self._turn_lock:
            self.page = max(0, min(self.pages - 1, self.page + step))
            self.notice = None
            embed = await self.refresh()
            await interaction.edit_original_response(embed=embed, view=self)

    async def _back(self, interaction: discord.Interaction) -> None:
        await self._turn(interaction, -1)

    async def _forward(self, interaction: discord.Interaction) -> None:
        await self._turn(interaction, 1)


class BoutSelect(discord.ui.Select):
    """A two-option winner menu for one fight."""

    def __init__(self, picker: PickerView, bout: Bout, current: PickemRecord | None, now) -> None:
        self.picker = picker
        self.bout = bout
        status = bout_status(picker.event, bout, now)

        options = []
        for fighter in bout.fighters[:2]:
            odds = bout.odds.get(fighter.id)
            description = (
                f"{format_odds(odds)} · +{points_for(odds)} pts if right" if odds is not None else "No odds yet"
            )
            options.append(
                discord.SelectOption(
                    label=truncate(fighter.display_name, 100),
                    value=fighter.id,
                    description=description,
                    default=current is not None and current.athlete_id == fighter.id,
                )
            )

        if status == OPEN:
            suffix = "pick a winner"
        elif status == NO_ODDS:
            suffix = "odds not posted"
        else:
            suffix = "locked"
        super().__init__(
            placeholder=truncate(f"{bout.matchup}: {suffix}", 150),
            options=options,
            min_values=1,
            max_values=1,
            disabled=status != OPEN,
            custom_id=f"pickem:bout:{bout.id}"[:100],
            # Named after the fight, not left to chance. Without this every menu
            # gets a fresh random id each time the view is rebuilt, and the view
            # is rebuilt after every pick and every page turn -- so a click made
            # while the last redraw was still in flight arrived carrying an id
            # the view had just thrown away, and discord.py discarded it. That
            # is picking "too fast" and nothing happening.
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        picker = self.picker
        # The pick itself is saved before queueing, so picking two fights in
        # quick succession records both even though the view redraws in turn.
        outcome = await picker.service.make_pick(
            picker.guild_id, picker.user_id, picker.event.id, self.bout.id, self.values[0]
        )
        async with picker._turn_lock:
            fresh = await picker.service.load_event(picker.event.id)
            if fresh is not None:
                picker.set_event(fresh)  # show the latest odds
            picker.notice = ("✅ " if outcome.ok else "⚠️ ") + outcome.message
            embed = await picker.refresh()
            await interaction.edit_original_response(embed=embed, view=picker)
        if outcome.ok:
            # The board shows how the room is split, so a pick has just made it
            # wrong. Redrawn once the picking settles rather than on every pick.
            interaction.client.touch_pickem(picker.guild_id)


# -- persistent buttons on the card's board ------------------------------------------------


class OpenPickerButton(discord.ui.DynamicItem[discord.ui.Button], template=r"pickem:open:(?P<event_id>[0-9]+)"):
    def __init__(self, event_id: str, *, disabled: bool = False) -> None:
        super().__init__(
            discord.ui.Button(
                label="Make your picks",
                emoji="🎯",
                style=discord.ButtonStyle.success,
                custom_id=f"pickem:open:{event_id}",
                disabled=disabled,
            )
        )
        self.event_id = event_id

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match, /):
        return cls(match["event_id"])

    async def callback(self, interaction: discord.Interaction) -> None:
        await open_picker(interaction)


class MyPicksButton(discord.ui.DynamicItem[discord.ui.Button], template=r"pickem:mine:(?P<event_id>[0-9]+)"):
    def __init__(self, event_id: str) -> None:
        super().__init__(
            discord.ui.Button(label="My picks", style=discord.ButtonStyle.secondary, custom_id=f"pickem:mine:{event_id}")
        )
        self.event_id = event_id

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match, /):
        return cls(match["event_id"])

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.guild_id is None:
            return
        await interaction.response.defer(ephemeral=True)
        storage = interaction.client.storage
        picks = await storage.pickem_user_picks(interaction.guild_id, interaction.user.id, self.event_id)
        try:
            event = await interaction.client.data.get_event(self.event_id)
        except Exception as exc:  # the picks still show, in the order they were stored
            log.debug("Could not load card %s to order picks: %r", self.event_id, exc)
            event = None
        event_name = picks[0].event_name if picks else "this card"
        await interaction.followup.send(
            embed=pickem_card_embed(interaction.user, event_name, in_card_order(picks, event)), ephemeral=True
        )


PICKEM_BUTTONS = (OpenPickerButton, MyPicksButton)


def board_view(event_id: str, *, accepting: bool) -> discord.ui.View:
    """The two buttons under the card's pick'em board."""
    view = discord.ui.View(timeout=None)
    view.add_item(OpenPickerButton(event_id, disabled=not accepting))
    view.add_item(MyPicksButton(event_id))
    return view


def my_picks_view(event_id: str) -> discord.ui.View:
    """The one button under a leaderboard: what you picked on that card.

    No picker: a leaderboard is up either before a card is open for picks or
    after it has closed, and neither is a moment anyone can pick in.
    """
    view = discord.ui.View(timeout=None)
    view.add_item(MyPicksButton(event_id))
    return view
