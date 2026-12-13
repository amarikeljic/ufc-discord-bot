"""What the bot says when something it depends on has stopped working.

These are the only posts that are about the bot rather than about fighting, so
they say plainly what has broken, what still works, and whether there is
anything for anyone to do. Most of the time the answer to the last one is no:
an upstream that has gone down comes back on its own.
"""

from __future__ import annotations

import math
import sys
from datetime import date

import discord

from ..util import format_duration, resident_memory_mb, truncate
from .common import UFC_RED, plural, stamp

WORKING_RED = discord.Colour.from_str("#2ECC71")


def stale_data_embed(expected: date, newest: date | None, last_error: str | None) -> discord.Embed:
    """That the fight dataset has stopped arriving, and what still works meanwhile.

    Said once per card that fails to land, in the same channel as the other
    news, because the boards go on looking authoritative while the numbers
    behind them quietly stop moving.
    """
    embed = discord.Embed(
        title="⚠️ Fight data is behind",
        colour=UFC_RED,
        description=(
            f"The results from **{expected:%b %d}** have not arrived, and the bot has been "
            "asking for them for days.\n\nRatings, picks and the model are still working, "
            "but they do not know about that card yet."
        ),
    )
    facts = [f"Newest fights held: {newest:%b %d, %Y}" if newest else "No fight data loaded"]
    if last_error:
        facts.append(f"Last attempt: {truncate(last_error, 200)}")
    facts.append("Nothing to do if upstream is simply late — it catches up on its own.")
    embed.add_field(name="Where it stands", value="\n".join(facts), inline=False)
    return stamp(embed)


def api_outage_embed(outage, *, odds_working: bool) -> discord.Embed:
    """That ESPN has stopped answering, after hours of it rather than a bad minute.

    Everything the bot shows about a card — who is fighting, when, who won —
    comes from one place, so this is the failure that stops most of it. It is
    said once per outage and only after the bot has spent hours getting nothing,
    because ESPN drops requests every day without anything being wrong.
    """
    embed = discord.Embed(
        title="🔌 Can't reach ESPN",
        colour=UFC_RED,
        description=(
            f"No answer for **{outage.hours:.0f} hours**, across {outage.failures:,} attempts "
            f"since {discord.utils.format_dt(outage.since, 'f')}.\n\n"
            "ESPN is where fight cards, fighters, results and live coverage come from, so "
            "those are frozen at whatever the bot last saw."
        ),
    )
    embed.add_field(
        name="Still working",
        value="\n".join(
            [
                "• Pick'em, points and both leaderboards",
                "• Ratings boards and fighter stats",
                "• " + ("Odds" if odds_working else "~~Odds~~"),
            ]
        ),
        inline=True,
    )
    embed.add_field(
        name="Not working",
        value="\n".join(["• Fight cards and the schedule", "• Live coverage", "• Grading results"]),
        inline=True,
    )

    # Whether the trouble is at their end or this one is the first thing worth
    # knowing, and a second host answering settles it.
    verdict = (
        "Another site is answering normally, so this is ESPN rather than the bot's connection."
        if odds_working
        else "Nothing else is answering either, so this may be the bot's own connection."
    )
    if outage.last_error:
        verdict += f"\nLast error: {truncate(outage.last_error, 180)}"
    verdict += "\n\nNothing to do — the bot keeps trying and picks up where it left off."
    embed.add_field(name="What this looks like", value=verdict, inline=False)
    return stamp(embed)


def api_restored_embed(hours: float) -> discord.Embed:
    """That ESPN is answering again, so the warning can be forgotten."""
    return stamp(
        discord.Embed(
            title="✅ ESPN is back",
            colour=WORKING_RED,
            description=(
                f"Answering again after about **{hours:.0f} hours**. Cards, results and live "
                "coverage catch up on the next pass; nothing was lost."
            ),
        )
    )


def server_embed(bot, *, answered_ms: float) -> discord.Embed:
    """``/ufc server``: connection, memory and what the data and model are doing.

    ``answered_ms`` is how long the bot took to start answering, measured by the
    command around its own reply; the gateway figure says how far away Discord is.
    """
    gateway = bot.latency
    up = (discord.utils.utcnow() - bot.started_at).total_seconds()
    memory = resident_memory_mb()

    embed = discord.Embed(
        title=bot.user.display_name if bot.user else "Bot",
        description=f"Online for **{format_duration(up)}** \u00b7 since "
        f"{discord.utils.format_dt(bot.started_at, 'f')}",
        colour=UFC_RED,
    )
    if bot.user:
        embed.set_thumbnail(url=bot.user.display_avatar.url)

    embed.add_field(
        name="Connection",
        value="\n".join(
            [
                "Gateway \u2014" if math.isnan(gateway) else f"Gateway **{gateway * 1000:.0f}ms**",
                f"Response **{answered_ms:.0f}ms**",
                f"Serving {plural(len(bot.guilds), 'server')}",
            ]
        ),
        inline=True,
    )

    # Broken down, because "129 MB" on its own says nothing about whether a
    # cache has misbehaved or the heap has simply not been handed back.
    http = bot.http_client
    health = [
        f"Memory **{memory:,.0f} MB**" if memory is not None else "Memory \u2014",
        f"Cache {http.cache_bytes / 1024 / 1024:.1f} MB \u00b7 {http.cache_documents} docs",
        f"Faces {bot.images.held_bytes / 1024 / 1024:.1f} MB \u00b7 {bot.data.fighters_cached} fighters",
    ]
    stats = bot.stats
    if bot.config.enable_predictions:
        newest = stats.careers.newest_event if stats.careers else None
        if not stats.can_predict:
            health.append("Model **not loaded**")
        elif newest:
            health.append(f"Fights to **{newest:%b %d}**")
            health.append("Ratings **up to date**" if not stats.is_behind else "Ratings **behind**")
        else:
            health.append("Model **ready**")
        # Whether the professional careers are here, because without them the
        # bot looks identical from the outside and is measurably worse: the
        # two graph features go constant and no debut can be called at all.
        # It shipped that way once and took half an hour of log-reading to
        # notice, which is what this line is for.
        if stats.careers is not None:
            fights = stats.careers.professional_fights
            health.append(
                f"Careers **{fights:,}** fights"
                if fights
                else "Careers **missing** · run python -m ufcbot.tools.careers"
            )
    embed.add_field(name="Health", value="\n".join(health), inline=True)

    if "pandas" in sys.modules:
        # Training normally runs in a subprocess that exits and gives its
        # memory back. Where spawning is unavailable it falls back to this
        # process, and what it loads there stays for the life of the bot.
        embed.add_field(
            name="\u26a0\ufe0f Heads up",
            value="Training ran in this process. A restart gives back about 150 MB.",
            inline=False,
        )
    return stamp(embed)
