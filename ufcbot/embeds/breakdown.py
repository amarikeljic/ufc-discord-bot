"""A written fight breakdown, split across as many embeds as it needs.

An embed description holds 4,096 characters and a message 6,000 across all its
embeds, and a breakdown runs 4,000-5,500. So it is cut at paragraph breaks into
pages, and the title goes on the first and the provenance on the last.
"""

from __future__ import annotations

from datetime import date

import discord

from ..breakdown.service import Breakdown
from .common import UFC_RED, stamp

PAGE = 3900
MESSAGE = 5800


def pages(text: str, limit: int = PAGE) -> list[str]:
    """Split at paragraph breaks, falling back to sentences for a giant paragraph."""
    out: list[str] = []
    current = ""
    for paragraph in [p.strip() for p in text.split("\n\n") if p.strip()]:
        pieces = [paragraph]
        if len(paragraph) > limit:
            pieces, chunk = [], ""
            for sentence in paragraph.replace(". ", ".\u0000").split("\u0000"):
                if len(chunk) + len(sentence) + 1 > limit:
                    pieces.append(chunk.strip())
                    chunk = ""
                chunk += sentence + " "
            if chunk.strip():
                pieces.append(chunk.strip())
        for piece in pieces:
            if current and len(current) + 2 + len(piece) > limit:
                out.append(current)
                current = ""
            current = f"{current}\n\n{piece}" if current else piece
    if current:
        out.append(current)
    return out


def status_line(result: Breakdown) -> str:
    """What the footer says about the data the breakdown was built from."""
    if result.fought_on:
        fought = date.fromisoformat(result.fought_on)
        text = f"As it stood the day before the fight on {fought:%b} {fought.day}, with the result added"
        if not result.model_pick_kept:
            text += " · the model's pick from before the card was not on record, so the arguments made the pick"
        return text
    return f"Built from data through {result.data_through or 'the latest card'}"


def breakdown_embeds(result: Breakdown) -> list[list[discord.Embed]]:
    """The breakdown as messages, each a list of embeds that fits one message."""
    title = f"🧠 {result.fighter_a} vs {result.fighter_b}"
    embeds = []
    for index, page in enumerate(pages(result.text)):
        embed = discord.Embed(colour=UFC_RED, description=page)
        if index == 0:
            embed.title = title
        embeds.append(embed)
    if not embeds:
        embeds.append(discord.Embed(colour=UFC_RED, title=title, description="(The breakdown came out empty.)"))
    embeds[-1].set_footer(text=status_line(result))
    stamp(embeds[-1])

    messages: list[list[discord.Embed]] = [[]]
    size = 0
    for embed in embeds:
        length = len(embed)
        if messages[-1] and size + length > MESSAGE:
            messages.append([])
            size = 0
        messages[-1].append(embed)
        size += length
    return messages
