"""The admin void, the permission checks, and the fixes made alongside them.

Voiding is the one thing in the bot that rewrites points already awarded, so it
is held to doing exactly that: every pick on the one fight in the one server
scores zero, nothing else moves, and undoing it puts back exactly what was there.
"""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import discord
import pytest
from conftest import pickem_record
from discord import app_commands

from ufcbot import audit
from ufcbot.bot import UFCBot
from ufcbot.cogs.guards import NotAllowed, on_command_error, require
from ufcbot.features.channels import ChannelPublisher, PublishResult
from ufcbot.features.pickem import WRONG_PICK_POINTS, PickemService, bout_label
from ufcbot.sources.http import HttpClient, HttpError

LOCKED = datetime.now(UTC) - timedelta(days=80)


async def picked(storage, rows, *, bout_id="401903510", guild_id=1, locks_at=LOCKED):
    """Picks on one fight: (user, picked, opponent, odds)."""
    for user, athlete, opponent, odds in rows:
        record = pickem_record(
            user_id=user, bout_id=bout_id, athlete_id=athlete, opponent_id=opponent,
            locks_at=locks_at, odds=odds, guild_id=guild_id,
        )
        record.athlete_name = {"1": "Gable Steveson", "2": "Sean Sharaf"}.get(athlete, record.athlete_name)
        record.opponent_name = {"1": "Gable Steveson", "2": "Sean Sharaf"}.get(opponent, record.opponent_name)
        record.event_name = "UFC 331: Van vs. Pantoja 2"
        record.points_if_right = 6 if odds < 0 else odds
        await storage.save_pickem_pick(record)


async def standings(storage, guild_id=1):
    return {s.user_id: (s.points, s.wins, s.losses) for s in await storage.pickem_leaderboard(guild_id)}


async def ufc331(storage):
    """Steveson a heavy favourite, knocked out in twelve seconds."""
    await picked(storage, [(10, "1", "2", -1800), (11, "1", "2", -2400), (12, "2", "1", 1000), (13, "2", "1", 850)])
    await picked(storage, [(10, "3", "4", -150)], bout_id="other")
    await storage.grade_pickem_bout("401903510", "2", loss_points=WRONG_PICK_POINTS, fighters={"1", "2"})
    await storage.grade_pickem_bout("other", "3", loss_points=WRONG_PICK_POINTS, fighters={"3", "4"})


# -- voiding ---------------------------------------------------------------------


async def test_a_void_takes_every_point_won_and_lost_on_the_fight_back_to_zero(storage):
    await ufc331(storage)
    service = PickemService(None, storage)
    bout = (await service.find_bouts(1, "gable stevenson"))[0]

    result = await service.void_bout(1, bout, by=99)

    assert result.ok
    assert (result.outcome.wins, result.outcome.won_points) == (2, 1850)
    assert (result.outcome.losses, result.outcome.lost_points) == (2, -200)
    after = await standings(storage)
    assert after[10] == (6, 1, 0), "only the other fight's points are left"
    assert 11 not in after and 12 not in after and 13 not in after, "a void is neither a win nor a loss"
    summary = await storage.pickem_user_summary(1, 12)
    assert (summary.voids, summary.points) == (1, 0)


async def test_undoing_a_void_puts_back_exactly_what_was_there(storage):
    await ufc331(storage)
    before = await standings(storage)
    service = PickemService(None, storage)
    bout = (await service.find_bouts(1, "steveson"))[0]
    await service.void_bout(1, bout, by=99)

    bout = (await service.find_bouts(1, "steveson"))[0]
    assert bout.voided and bout_label(bout).endswith("· voided")
    again = await service.void_bout(1, bout, by=99)
    assert not again.ok and "already voided" in again.message

    restored = await service.void_bout(1, bout, by=99, undo=True)
    assert restored.ok and "Restored" in restored.message
    assert await standings(storage) == before


async def test_a_void_touches_one_server_only(storage):
    await ufc331(storage)
    await picked(storage, [(50, "2", "1", 1000)], guild_id=2)
    await storage.grade_pickem_bout("401903510", "2", loss_points=WRONG_PICK_POINTS, fighters={"1", "2"})
    service = PickemService(None, storage)
    await service.void_bout(1, (await service.find_bouts(1, "sharaf"))[0], by=99)
    assert await standings(storage, 2) == {50: (1000, 1, 0)}


async def test_a_fight_that_has_not_locked_cannot_be_voided(storage):
    await picked(storage, [(10, "1", "2", -1800)], locks_at=datetime.now(UTC) + timedelta(days=3))
    service = PickemService(None, storage)
    result = await service.void_bout(1, (await service.find_bouts(1, "steveson"))[0], by=99)
    assert not result.ok and "hasn't locked" in result.message
    assert (await storage.pickem_user_summary(1, 10)).pending == 1


async def test_a_void_before_grading_is_never_overwritten_by_grading(storage):
    await picked(storage, [(10, "1", "2", -1800)])
    service = PickemService(None, storage)
    await service.void_bout(1, (await service.find_bouts(1, "steveson"))[0], by=99)
    await storage.grade_pickem_bout("401903510", "1", loss_points=WRONG_PICK_POINTS, fighters={"1", "2"})
    assert (await storage.pickem_user_summary(1, 10)).points == 0


async def test_a_misspelled_name_still_finds_the_fight_but_an_exact_one_wins(storage):
    await ufc331(storage)
    service = PickemService(None, storage)
    assert [b.bout_id for b in await service.find_bouts(1, "gable stevenson")] == ["401903510"]
    assert [b.bout_id for b in await service.find_bouts(1, "401903510")] == ["401903510"]
    assert await service.find_bouts(1, "khabib") == []


# -- permission checks -----------------------------------------------------------


def interaction(*, guild=True, **permissions):
    return SimpleNamespace(guild=object() if guild else None, permissions=discord.Permissions(**permissions))


def check_of(decorator):
    holder = decorator(lambda: None)
    return holder.__discord_app_commands_checks__[0]


def test_a_member_without_the_permission_is_refused():
    check = check_of(require(manage_guild=True))
    with pytest.raises(NotAllowed, match="Manage Server"):
        check(interaction(send_messages=True))
    assert check(interaction(manage_guild=True))
    assert check(interaction(administrator=True)), "an administrator holds every permission"


def test_an_admin_command_is_refused_in_a_dm():
    with pytest.raises(NotAllowed, match="inside a server"):
        check_of(require(administrator=True))(interaction(guild=False))


class Reply:
    def __init__(self, done: bool):
        self.sent: list[tuple[str, bool]] = []
        self._done = done

    def is_done(self):
        return self._done

    async def send_message(self, message, *, ephemeral):
        self.sent.append((message, ephemeral))

    send = send_message


async def test_a_failed_command_is_answered_privately_and_logged(caplog):
    reply = Reply(done=True)
    fake = SimpleNamespace(
        response=reply, followup=reply, command=SimpleNamespace(name="breakdown", qualified_name="ufc breakdown"),
        user=SimpleNamespace(id=5), guild_id=1,
    )
    with caplog.at_level(logging.ERROR):
        await on_command_error(fake, app_commands.CommandInvokeError(fake.command, RuntimeError("boom")))
    assert reply.sent == [("Something went wrong with that command. It has been logged.", True)]
    assert "ufc breakdown" in caplog.text

    reply = Reply(done=False)
    fake.response = fake.followup = reply
    await on_command_error(fake, NotAllowed("You need the Administrator permission to do that."))
    assert reply.sent == [("You need the Administrator permission to do that.", True)]


# -- one publish at a time per server ----------------------------------------------


async def test_two_publishes_for_one_server_take_turns():
    publisher = ChannelPublisher(None, None, None, None, pick_provider=dict, evaluation_provider=lambda: None)
    running, most = 0, 0

    async def slow(guild, settings, force):
        nonlocal running, most
        running += 1
        most = max(most, running)
        await asyncio.sleep(0.01)
        running -= 1
        return PublishResult()

    publisher._publish_all = slow
    guild = SimpleNamespace(id=1)
    await asyncio.gather(*(publisher.publish(guild, None) for _ in range(4)))
    assert most == 1


# -- the pick'em redraw ----------------------------------------------------------


async def test_a_cancelled_redraw_does_not_forget_the_one_that_replaced_it(monkeypatch):
    monkeypatch.setattr("ufcbot.bot.PICKEM_SETTLE", 0.05)
    drawn = []
    bot = SimpleNamespace(_pickem_redraws={}, get_guild=lambda guild_id: None)
    bot._redraw_pickem = lambda guild_id: UFCBot._redraw_pickem(bot, guild_id)

    async def counting(guild_id):
        drawn.append(guild_id)
        await UFCBot._redraw_pickem(bot, guild_id)

    bot._redraw_pickem = counting
    UFCBot.touch_pickem(bot, 1)
    await asyncio.sleep(0)
    UFCBot.touch_pickem(bot, 1)
    await asyncio.sleep(0.01)  # the first has unwound by now
    assert 1 in bot._pickem_redraws, "the second redraw is still there to be cancelled"
    third = bot._pickem_redraws[1]
    UFCBot.touch_pickem(bot, 1)
    await asyncio.sleep(0.1)
    assert third.cancelled()
    assert bot._pickem_redraws == {}


# -- a request shared by two callers -----------------------------------------------


async def test_a_cancelled_request_does_not_leave_the_caller_who_joined_it_waiting():
    client = HttpClient()
    started = asyncio.Event()

    async def hang(url, attempts=3):
        started.set()
        await asyncio.sleep(60)

    client._fetch_json = hang
    first = asyncio.create_task(client.get_json("https://example.test/a"))
    await started.wait()
    second = asyncio.create_task(client.get_json("https://example.test/a"))
    await asyncio.sleep(0)
    first.cancel()
    with pytest.raises(HttpError, match="cancelled"):
        await asyncio.wait_for(second, 1)


# -- a server the bot leaves -----------------------------------------------------


async def test_a_server_the_bot_leaves_keeps_its_data_until_the_grace_runs_out(storage):
    await ufc331(storage)
    await storage.guild_left(1)
    assert await storage.guilds_left_before(datetime.now(UTC) - timedelta(days=30)) == []
    assert await storage.guilds_left_before(datetime.now(UTC) + timedelta(seconds=1)) == [1]
    assert await standings(storage), "nothing is deleted on leaving"

    assert await storage.guild_returned(1)
    assert await storage.guilds_left_before(datetime.now(UTC) + timedelta(seconds=1)) == []

    service = PickemService(None, storage)
    await service.void_bout(1, (await service.find_bouts(1, "steveson"))[0], by=99)
    await storage.delete_guild(1)
    assert await standings(storage) == {}
    async with storage.db.execute("SELECT COUNT(*) FROM pickem_voids") as cursor:
        assert (await cursor.fetchone())[0] == 0


# -- the loops ---------------------------------------------------------------------


async def test_an_error_in_the_hourly_pass_does_not_end_the_loop(caplog):
    from ufcbot.cogs.jobs import JobsCog

    cog = JobsCog(SimpleNamespace(heartbeats={}))

    async def broken():
        raise RuntimeError("database is locked")

    cog._hourly_pass = broken
    cog._live_tick = broken
    with caplog.at_level(logging.ERROR):
        await JobsCog.channels_loop.coro(cog)
        await JobsCog.live_loop.coro(cog)
    failures = [r for r in caplog.records if r.levelno == logging.ERROR and r.name == "ufcbot.cogs.jobs"]
    assert len(failures) == 2, "both were caught and logged rather than raised"


# -- the message log ---------------------------------------------------------------


def test_the_message_log_names_what_was_posted():
    plain = SimpleNamespace(payload={"content": "@everyone", "embeds": [{"title": "🥊 Fight day"}]})
    assert audit._describe(plain) == "'@everyone' '🥊 Fight day'"
    with_file = SimpleNamespace(
        payload=None, multipart=[{"name": "payload_json", "value": json.dumps({"embeds": [{"title": "Result"}]})}]
    )
    assert audit._describe(with_file) == "'Result'"


async def test_every_send_edit_and_delete_is_logged(caplog):
    calls = []

    class Http:
        async def send_message(self, channel_id, *, params):
            calls.append("send")
            return {"id": "77"}

        async def edit_message(self, channel_id, message_id, *, params):
            calls.append("edit")

        async def delete_message(self, channel_id, message_id, *, reason=None):
            calls.append("delete")

        async def delete_messages(self, channel_id, message_ids, *, reason=None):
            calls.append("bulk")

    channel = SimpleNamespace(name="pick-em", guild=SimpleNamespace(id=3))
    client = SimpleNamespace(http=Http(), get_channel=lambda channel_id: channel)
    audit.install(client)
    audit.install(client)  # a second install must not log twice
    params = SimpleNamespace(payload={"embeds": [{"title": "🎯 Pick'em: UFC 335"}]})
    with caplog.at_level(logging.INFO, logger="ufcbot.audit"):
        await client.http.send_message(9, params=params)
        await client.http.edit_message(9, 77, params=params)
        await client.http.delete_message(9, 77)
    assert calls == ["send", "edit", "delete"]
    lines = [r.getMessage() for r in caplog.records if r.name == "ufcbot.audit"]
    assert lines == [
        'Sent 77 in #pick-em (guild 3) "🎯 Pick\'em: UFC 335"',
        'Edited 77 in #pick-em (guild 3) "🎯 Pick\'em: UFC 335"',
        "Deleted 77 in #pick-em (guild 3)",
    ]


# -- registering commands ------------------------------------------------------------


async def test_unchanged_commands_are_not_registered_again(tmp_path):
    synced = []

    class Tree:
        commands = [SimpleNamespace(to_dict=lambda tree: {"name": "ufc", "options": []})]

        def get_commands(self, guild=None):
            return self.commands

        async def sync(self, guild=None):
            synced.append(guild)
            return self.commands

    bot = SimpleNamespace(config=SimpleNamespace(data_dir=str(tmp_path), dev_guild_ids=[]), tree=Tree())
    await UFCBot._register_commands(bot)
    await UFCBot._register_commands(bot)
    assert synced == [None], "the second start had nothing new to send"

    Tree.commands = [SimpleNamespace(to_dict=lambda tree: {"name": "ufc", "options": [{"name": "new"}]})]
    await UFCBot._register_commands(bot)
    assert synced == [None, None]
