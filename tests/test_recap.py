"""Where the bot's news goes, and the card recap that replaces a card's live header."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import discord
from conftest import bout, card, fighter, pickem_record

from ufcbot.embeds.recap import card_recap_embed
from ufcbot.features.cardwatch import news_channel
from ufcbot.features.recap import RECAP_WITHIN, CardRecaps
from ufcbot.records import GuildSettings, PickemRecord, PredictionRecord

NOW = datetime(2026, 12, 13, 6, 0, tzinfo=UTC)
START = NOW - timedelta(hours=6)


# -- where the news goes -------------------------------------------------------------

class Channel(discord.TextChannel):
    def __init__(self, channel_id: int, *, can_post: bool = True) -> None:
        self.id, self.name, self.can_post = channel_id, f"channel-{channel_id}", can_post
        self.sent: list[discord.Embed] = []

    def permissions_for(self, member):
        return discord.Permissions(send_messages=self.can_post, embed_links=self.can_post)

    async def send(self, **kwargs):
        self.sent.append(kwargs["embed"])


class Guild:
    def __init__(self, *channels: Channel) -> None:
        self.id, self.me = 1, object()
        self.channels = {channel.id: channel for channel in channels}

    def get_channel(self, channel_id: int):
        return self.channels.get(channel_id)


def test_news_goes_to_the_live_channel_then_the_schedule_one():
    live, schedule = Channel(2), Channel(3)
    assert news_channel(Guild(live, schedule), GuildSettings(guild_id=1, live_channel_id=2, schedule_channel_id=3)) is live
    assert news_channel(Guild(schedule), GuildSettings(guild_id=1, schedule_channel_id=3)) is schedule


def test_a_live_channel_the_bot_cannot_post_in_falls_through_rather_than_going_quiet():
    live, schedule = Channel(2, can_post=False), Channel(3)
    settings = GuildSettings(guild_id=1, live_channel_id=2, schedule_channel_id=3)
    assert news_channel(Guild(live, schedule), settings) is schedule


async def test_a_live_only_server_counts_as_having_channels(storage):
    await storage.save_settings(GuildSettings(guild_id=6, live_channel_id=43))
    assert {s.guild_id for s in await storage.guilds_with_channels()} == {6}


# -- the recap -----------------------------------------------------------------------

JONES, MIOCIC = fighter("1", "Jon Jones"), fighter("2", "Stipe Miocic")
ROSAS, ACEVES = fighter("3", "Raul Rosas Jr."), fighter("4", "Ricky Turcios")
SILVA, PEREZ = fighter("5", "Ana Silva"), fighter("6", "Maria Perez")


def night(**overrides):
    main = bout("B1", JONES, MIOCIC, match=1)
    main.winner_id, main.completed = JONES.id, True
    co = bout("B2", ROSAS, ACEVES, match=2)
    co.winner_id, co.completed = ACEVES.id, True
    prelim = replace(bout("B3", SILVA, PEREZ, match=1), segment="Prelims")
    prelim.completed, prelim.result_method = True, "draw"
    return card(main, co, prelim, start=overrides.get("start", START), event_id="EV9")


def record(bout_id: str, a, b, *, odds: tuple[int, int], prob_a: float = 0.7) -> PredictionRecord:
    return PredictionRecord(
        espn_event_id="EV9", bout_id=bout_id, event_name="UFC 333", event_start=START,
        athlete_a=a.id, name_a=a.display_name, athlete_b=b.id, name_b=b.display_name,
        prob_a=prob_a, odds_a=odds[0], odds_b=odds[1],
    )


def graded(rec: PredictionRecord, winner, *, method: str, rnd: int | None = None, time: str | None = None) -> PredictionRecord:
    return replace(
        rec, winner_athlete=winner.id, correct=winner.id == rec.favourite_athlete, graded_at=NOW,
        result_method=method, result_round=rnd, result_time=time, method_correct=method == "ko",
    )


def scored(pick: PickemRecord, result: str, points: int) -> PickemRecord:
    return replace(pick, result=result, points=points, graded_at=NOW)


def recap_inputs():
    records = [
        graded(record("B1", JONES, MIOCIC, odds=(-300, 240)), JONES, method="ko", rnd=3, time="4:29"),
        graded(record("B2", ROSAS, ACEVES, odds=(-250, 400)), ACEVES, method="dec_u"),
    ]
    locks = START
    picks = [
        replace(
            scored(pickem_record(user_id=11, bout_id="B2", athlete_id=ACEVES.id, opponent_id=ROSAS.id, locks_at=locks, event_id="EV9", odds=400), "win", 400),
            athlete_name=ACEVES.display_name,
        ),
        scored(pickem_record(user_id=11, bout_id="B1", athlete_id=JONES.id, opponent_id=MIOCIC.id, locks_at=locks, event_id="EV9", odds=-300), "win", 33),
        scored(pickem_record(user_id=12, bout_id="B1", athlete_id=MIOCIC.id, opponent_id=JONES.id, locks_at=locks, event_id="EV9", odds=240), "loss", -100),
    ]
    return records, picks


def test_the_recap_lists_every_result_main_event_first_with_how_it_ended():
    records, picks = recap_inputs()
    embed = card_recap_embed(night(), records, picks)
    lines = embed.description.splitlines()

    assert lines[0] == "__Main Card__"
    assert "**Jon Jones** def. Stipe Miocic" in lines[1].replace(" ", " ") and "R3 4:29" in lines[1].replace(" ", " ")
    assert lines[2].endswith("⚡"), "the underdog's win is marked"
    assert lines[3] == "__Prelims__" and lines[4].startswith("Draw:")
    assert lines[-2:] == ["", "⚡ won as the underdog"], "the key sits under the results"
    assert embed.footer.text is None


def test_the_recap_scores_the_model_names_the_upset_and_the_pickem_leaders():
    records, picks = recap_inputs()
    fields = {field.name: field.value.replace(" ", " ") for field in card_recap_embed(night(), records, picks).fields}

    assert fields["The model"] == "**1-1** on winners (50%) · 1 of 2 on how"
    assert fields["Biggest upset"] == "**Ricky Turcios** (+400) beat Raul Rosas Jr."
    pickem = fields["Pick'em"].splitlines()
    assert pickem[0] == "👥 2 players"
    assert pickem[1].startswith("🥇 <@11> · **+433** pts · 2-0") and pickem[2].startswith("🥈 <@12> · **-100** pts")
    assert pickem[-1].startswith("🎯 Best pick: <@11> on Turcios +400")


def test_a_card_with_no_picks_and_no_upsets_still_recaps_its_results():
    embed = card_recap_embed(night(), [], [])
    assert [field.name for field in embed.fields] == []
    assert embed.description.count(" def. ") == 2
    assert "underdog" not in embed.description, "no key without an upset"


class Espn:
    def __init__(self, event, *, finished: set[str] = frozenset()) -> None:
        self.event = event
        self.finished = finished
        """Fights whose own status says they are over."""

    async def recent_events(self, **kwargs):
        return [self.event]

    async def get_event(self, event_id, **kwargs):
        return self.event

    async def load_status(self, bout, **kwargs):
        if bout.id in self.finished:
            bout.completed, bout.state = True, "post"


async def test_a_card_is_recapped_only_once_its_model_picks_and_pickem_are_graded(storage):
    event = night()
    recaps = CardRecaps(Espn(event), storage, clock=lambda: NOW)
    rec = record("B1", JONES, MIOCIC, odds=(-300, 240))
    await storage.upsert_predictions([rec])
    pick = pickem_record(user_id=11, bout_id="B1", athlete_id=JONES.id, opponent_id=MIOCIC.id, locks_at=START, event_id="EV9")
    await storage.save_pickem_pick(pick)

    assert await recaps.settled_cards() == [], "the model's pick is not graded yet"
    await storage.grade_prediction("EV9", "B1", JONES.id, True, result_method="ko")
    assert await recaps.settled_cards() == [], "nor is pick'em"
    await storage.grade_pickem_bout("B1", JONES.id, loss_points=100)
    assert [c.id for c in await recaps.settled_cards()] == ["EV9"]


async def test_an_unfinished_or_old_card_is_not_recapped(storage):
    unfinished = night()
    unfinished.bouts[0].completed = False
    assert await CardRecaps(Espn(unfinished), storage, clock=lambda: NOW).settled_cards() == []

    old = night(start=NOW - RECAP_WITHIN - timedelta(minutes=1))
    assert await CardRecaps(Espn(old), storage, clock=lambda: NOW).settled_cards() == [], "a first deploy digs nothing up"


async def test_a_no_contest_counts_as_a_result(storage):
    """ESPN's card only marks a fight done once it names a winner. UFC 335's
    no contest held up its recap and its calendar entry for that."""
    event = night()
    no_contest = event.bouts[1]
    no_contest.winner_id, no_contest.completed = None, False

    assert await CardRecaps(Espn(event), storage, clock=lambda: NOW).settled_cards() == []
    assert await CardRecaps(Espn(event, finished={"B2"}), storage, clock=lambda: NOW).settled_cards() != [], "its status says so"

    await storage.mark_live_posted("B2", "result")
    assert await CardRecaps(Espn(event), storage, clock=lambda: NOW).settled_cards() != [], "or its result went out live"


class Header:
    def __init__(self, channel, message_id: int) -> None:
        self.channel, self.id = channel, message_id

    async def edit(self, **kwargs) -> None:
        if self.id in self.channel.deleted:
            raise discord.NotFound(type("R", (), {"status": 404, "reason": "", "headers": {}})(), "Unknown Message")
        self.channel.edits.append((self.id, kwargs["embed"]))


class LiveChannel(Channel):
    def __init__(self, channel_id: int) -> None:
        super().__init__(channel_id)
        self.edits: list[tuple[int, discord.Embed]] = []
        self.deleted: set[int] = set()

    def get_partial_message(self, message_id: int) -> Header:
        return Header(self, message_id)


async def test_the_recap_replaces_the_cards_live_header_once(storage):
    event = night()
    recaps = CardRecaps(Espn(event), storage, clock=lambda: NOW)
    live = LiveChannel(2)
    settings = GuildSettings(guild_id=1, live_channel_id=2)
    await storage.save_live_thread(1, 2, event.id, 777)

    assert await recaps.post(Guild(live), settings, event) is True
    assert await recaps.post(Guild(live), settings, event) is False
    (message_id, embed), = live.edits
    assert message_id == 777, "a thread opened from a message shares its id"
    assert embed.title == "📋 UFC 333: recap" and "thread below" not in embed.description
    assert live.sent == [], "the header is the recap; nothing new is posted"


async def test_without_a_header_the_recap_is_posted(storage):
    event = night()
    live = LiveChannel(2)
    await storage.save_live_thread(1, 2, event.id, 777)
    live.deleted.add(777)

    assert await CardRecaps(Espn(event), storage, clock=lambda: NOW).post(Guild(live), GuildSettings(guild_id=1, live_channel_id=2), event)
    assert [embed.title for embed in live.sent] == ["📋 UFC 333: recap"]
    assert "thread" not in live.sent[0].description
