"""The card recap: one post in the news channel once a card's last result is in."""

from __future__ import annotations

import discord

from ..models import Bout, Event
from ..records import PickemRecord, PredictionRecord
from ..stats.techniques import STOPPAGES, method_from_espn
from ..util import truncate
from .common import (
    EMBED_BUDGET,
    MEDALS,
    UFC_RED,
    add_chunked_fields,
    fmt_odds,
    keep,
    outcome_label,
    plural,
    stamp,
    surname,
)
from .live import THREAD_NOTE

# How many pick'em players the recap names; the full table is on the board.
TOP_PLAYERS = 3


def _closing_odds(bout: Bout, record: PredictionRecord | None) -> dict[str, int]:
    """The line each fighter closed at: the one locked with the model's pick, else ESPN's last."""
    if record is not None and record.odds_a is not None and record.odds_b is not None:
        return {record.athlete_a: record.odds_a, record.athlete_b: record.odds_b}
    return dict(bout.odds)


def _how(bout: Bout, record: PredictionRecord | None) -> str | None:
    """"KO/TKO (punches) R2 3:41", "U-Dec", or None when nothing says how it ended."""
    if record is not None and record.result_method:
        text = outcome_label(record.result_method, record.result_technique)
        if record.result_method in STOPPAGES and record.result_round:
            text += f" R{record.result_round} {record.result_time or ''}".rstrip()
        return text
    method = method_from_espn(bout.result_method)
    return outcome_label(method) if method else None


def _is_upset(winner_id: str, loser_id: str, odds: dict[str, int]) -> bool:
    return winner_id in odds and loser_id in odds and odds[winner_id] > odds[loser_id]


def _result_line(bout: Bout, record: PredictionRecord | None) -> str:
    a, b = bout.fighters[0], bout.fighters[1]
    winner = bout.fighter(bout.winner_id) if bout.winner_id else None
    if winner is None:
        method = (record.result_method if record else None) or method_from_espn(bout.result_method)
        label = "Draw" if method == "draw" else "No contest"
        return f"{label}: {keep(a.display_name)} vs. {keep(b.display_name)}"
    loser = bout.opponent(winner.id)
    line = f"**{keep(winner.display_name)}** def. {keep(loser.display_name) if loser else 'TBA'}"
    how = _how(bout, record)
    if how:
        line += f" · {keep(how)}"
    if loser and _is_upset(winner.id, loser.id, _closing_odds(bout, record)):
        line += " ⚡"
    return line


def _model_line(records: list[PredictionRecord]) -> str | None:
    scored = [r for r in records if r.correct is not None]
    if not scored:
        return None
    right = sum(1 for r in scored if r.correct)
    line = f"**{right}-{len(scored) - right}** on winners ({right / len(scored):.0%})"
    methods = [r for r in scored if r.method_correct is not None]
    if methods:
        line += f" · {sum(1 for r in methods if r.method_correct)} of {len(methods)} on how"
    return line


def _upset_line(card: Event, records: dict[str, PredictionRecord]) -> str | None:
    """The winner who was the longest price, if any winner was the underdog."""
    best: tuple[int, str] | None = None
    for bout in card.fights:
        winner = bout.fighter(bout.winner_id) if bout.winner_id else None
        loser = bout.opponent(winner.id) if winner else None
        if winner is None or loser is None:
            continue
        odds = _closing_odds(bout, records.get(bout.id))
        if not _is_upset(winner.id, loser.id, odds):
            continue
        if best is None or odds[winner.id] > best[0]:
            best = (odds[winner.id], f"**{keep(winner.display_name)}** ({fmt_odds(odds[winner.id])}) beat {keep(loser.display_name)}")
    return best[1] if best else None


def _pickem_lines(picks: list[PickemRecord]) -> list[str]:
    """The card's top scorers and its best single pick."""
    scored = [p for p in picks if p.result in ("win", "loss")]
    if not scored:
        return []
    totals: dict[int, list[int]] = {}
    for pick in scored:
        entry = totals.setdefault(pick.user_id, [0, 0, 0])
        entry[0] += pick.points or 0
        entry[1 if pick.result == "win" else 2] += 1
    ranked = sorted(totals.items(), key=lambda kv: (-kv[1][0], kv[0]))
    lines = [f"👥 {plural(len(totals), 'player')}"]
    lines += [
        f"{MEDALS[rank]} <@{user_id}> · **{points:+,}** pts · {wins}-{losses}"
        for rank, (user_id, (points, wins, losses)) in enumerate(ranked[:TOP_PLAYERS], 1)
    ]
    best = max((p for p in scored if p.result == "win"), key=lambda p: (p.points or 0, -p.user_id), default=None)
    if best is not None:
        lines.append(f"🎯 Best pick: <@{best.user_id}> on {keep(surname(best.athlete_name))} {fmt_odds(best.odds)} · **{best.points:+,}**")
    return lines


def card_recap_embed(
    card: Event, records: list[PredictionRecord], picks: list[PickemRecord], *, thread: bool = False
) -> discord.Embed:
    """The night in one post: every result, how the model did, pick'em's best and the biggest upset.

    ``thread`` is the recap replacing the header of the card's live thread,
    which keeps the pointer to the thread under it."""
    by_bout = {record.bout_id: record for record in records}
    embed = discord.Embed(title=truncate(f"📋 {card.name}: recap", 256), colour=UFC_RED)

    lines: list[str] = []
    segment = None
    for bout in card.fights:
        if bout.segment != segment and bout.segment:
            segment = bout.segment
            lines.append(f"__{segment}__")
        lines.append(_result_line(bout, by_bout.get(bout.id)))
    if thread:
        lines += ["", THREAD_NOTE]
    embed.description = truncate("\n".join(lines), 4000) or "No results."

    model = _model_line([r for r in records if r.bout_id in {b.id for b in card.fights}])
    if model:
        embed.add_field(name="The model", value=model, inline=False)
    upset = _upset_line(card, by_bout)
    if upset:
        embed.add_field(name="Biggest upset", value=upset, inline=False)
    pickem = _pickem_lines(picks)
    if pickem and len(embed) + sum(len(line) + 1 for line in pickem) < EMBED_BUDGET:
        add_chunked_fields(embed, "Pick'em", pickem)
    if "⚡" in embed.description:
        embed.set_footer(text="⚡ won as the underdog")
    return stamp(embed)
