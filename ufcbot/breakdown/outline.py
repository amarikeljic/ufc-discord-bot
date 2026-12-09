"""The argument, decided in code, for ``compose.py`` to lay out as a breakdown.

The first version handed an 8B model the whole fact sheet and asked for a
breakdown. It wrote fluent paragraphs and got the facts wrong: it invented a
five-fight winning streak for a fighter on W-L-W-L-W, had a fighter beating the
opponent who knocked him out, and passed over the strongest evidence on the
sheet. A small model reading 4,000 tokens of numbers skims, and fills what it
skimmed with what sounds right.

So the thinking happens here. Each possible argument is a function that looks
at one collision between the two careers -- takedowns against takedown
defence, power against durability, output against a pattern of fading -- and,
if the collision is real, returns a claim, the side it favours, a weight, and
the specific evidence, preferring what happened inside fights over a career
average. The pick is defended by its side's strongest arguments; the other
side's strongest become its case and its path to winning; a round-by-round
projection is laid out from where each side's edges apply. Each argument also
carries a fixed sentence on what it means and how often fighters with that
edge have won (``MEANINGS``, ``KIND_RECORD``), so every sentence of a breakdown
is written here or in ``compose.py``, and none by a language model.

Every claim says only what the numbers show. Nothing here describes footwork,
pressure, scrambles, heart or anything else ufcstats.com does not record, and
the weights are the ones checked against past fights in ``backtest.py``, not
tuned to agree with anybody's pick.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .dossier import FighterFacts, Matchup, round_profile
from .record import Fight, key

METHOD_WORDS = {"ko": "KO/TKO", "sub": "submission", "dec_u": "decision", "dec_s": "decision", "dec": "decision"}


@dataclass(slots=True)
class Argument:
    side: FighterFacts
    """Who it favours."""
    weight: float
    """Roughly 0-1: how much it should count."""
    claim: str
    evidence: list[str] = field(default_factory=list)
    when: str | None = None
    """Where in the fight it applies: "early", "middle", "late", "any" or None."""
    kind: str = ""
    meaning: str = ""
    """What it means in this fight, in a sentence true whenever the argument fires,
    and how often fighters with this edge have won (``KIND_RECORD``)."""


def _mmss(seconds: int) -> str:
    return f"{seconds // 60}:{seconds % 60:02d}"


def _pct(value: float | None) -> str:
    return "n/a" if value is None else f"{value * 100:.0f}%"


def _rank_note(rank: int | None) -> str:
    """Where a rate sits among active fighters, for a rate where more is more."""
    if rank is None:
        return ""
    if rank >= 99:
        return " (the highest of any active UFC fighter)"
    return f" (more than {rank}% of active UFC fighters)"


def _recent(f: FighterFacts, n: int = 5) -> list[Fight]:
    return f.fights[-n:]


def _method(fight: Fight) -> str:
    return METHOD_WORDS.get(fight.method_class, "decision")


def _short(fight: Fight) -> str:
    when = fight.on.strftime("%b %Y") if fight.on else "?"
    verb = {"W": "beat", "L": "lost to", "D": "drew with", "NC": "no contest with"}[fight.result]
    how = _method(fight) + (f" in round {fight.end_round}" if fight.finished else "")
    return f"{verb} {fight.opponent} by {how} ({when})"


NUMBER_WORDS = {2: "two", 3: "three", 4: "four", 5: "five"}


def article(number: str) -> str:
    """'a 32%', 'an 8%', 'an 18%', 'an 80-inch': the article as the number is read aloud."""
    digits = re.match(r"\d+", number)
    lead = digits.group(0) if digits else ""
    spoken_vowel = lead.startswith("8") or lead in ("11", "18")
    return f"{'an' if spoken_vowel else 'a'} {number}"


def a_share(rate: float) -> str:
    return article(f"{rate:.0%}")


def _plural(n: int, word: str) -> str:
    return f"{n} {word}" + ("" if n == 1 else "s")


# -- the arguments ---------------------------------------------------------------


def grappling(x: FighterFacts, y: FighterFacts, m: Matchup, records) -> Argument | None:
    rx, ry = x.rates, y.rates
    td, ctrl = rx.td15 or 0, rx.ctrl_share or 0
    if td < 1.5 and ctrl < 0.2:
        return None
    weight = min(1.0, 0.25 + td / 6 + ctrl)
    if ry.td_defence is not None:
        weight *= 1.4 - ry.td_defence
    evidence = [
        f"{x.name} averages {td:.2f} takedowns per 15 minutes{_rank_note(x.ranks.get('td15'))} "
        f"and has spent {_pct(rx.ctrl_share)} of {x.his} UFC fight time in top control{_rank_note(x.ranks.get('ctrl_share'))}."
    ]
    best = max((f for f in _recent(x, 4) if f.rounds), key=lambda f: f.totals()[0].ctrl, default=None)
    if best is not None:
        me, _ = best.totals()
        if me.ctrl >= 600:
            weight += 0.2
        if me.ctrl >= 180:
            outcome = "won" if best.result == "W" else "lost"
            how = "decision" if best.method_class == "dec" else f"{_method(best)} in round {best.end_round}"
            evidence.append(
                f"Against {best.opponent} ({best.on:%b %Y}) {x.he} landed {me.td} of {me.td_att} takedowns and had "
                f"{_mmss(me.ctrl)} of control in {article(_mmss(best.seconds))} fight, and {outcome} by {how}."
            )
    if ry.td_defence is not None:
        evidence.append(
            f"{y.name} has stopped {_pct(ry.td_defence)} of takedown attempts against {y.him}, and has spent "
            f"{_pct(ry.controlled_share)} of {y.his} UFC fight time held down by opponents."
        )
    for f in y.fights:
        opp = records.rates.get(key(f.opponent))
        if not f.rounds or opp is None or not f.on or (m.today - f.on).days > 4 * 365:
            continue
        if key(f.opponent) == x.key:
            continue  # their own meeting is reported as such, under PREVIOUS MEETINGS
        opp_td15 = (opp.me.td / (opp.seconds / 60) * 15) if opp.seconds else 0
        if opp_td15 < 2.0:
            continue
        _, them = f.totals()
        evidence.append(
            f"Against {f.opponent} ({f.on:%b %Y}), who averages {opp_td15:.1f} takedowns per 15 minutes, {y.name} "
            f"conceded {them.td} of {them.td_att} takedowns and {_mmss(them.ctrl)} of control, and "
            f"{'won' if f.result == 'W' else 'lost'}."
        )
    if ry.td_defence is None:
        claim = f"{x.name} averages {td:.2f} takedowns per 15 minutes; {y.name} has rarely had to defend one."
    else:
        claim = (
            f"{x.name} averages {td:.2f} takedowns per 15 minutes and {_pct(rx.ctrl_share)} of fight time in top "
            f"control; {y.name} stops {_pct(ry.td_defence)} of takedown attempts."
        )
    return Argument(x, min(1.0, weight), claim, evidence[:5], when="middle", kind="grappling")


def submissions(x: FighterFacts, y: FighterFacts, m: Matchup, records) -> Argument | None:
    sub15 = x.rates.sub15 or 0
    subs = [f for f in x.fights if f.result == "W" and f.method_class == "sub"]
    if sub15 < 0.8 or len(subs) < 2:
        return None
    submitted = [f for f in y.fights if f.result == "L" and f.method_class == "sub"]
    evidence = [
        f"{x.name} attempts {sub15:.2f} submissions per 15 minutes{_rank_note(x.ranks.get('sub15'))} "
        f"and has {_plural(len(subs), 'UFC win')} by submission."
    ]
    recent = [f for f in subs if f.on and (m.today - f.on).days < 3 * 365]
    if recent:
        evidence.append(
            f"{x.name}'s most recent submission wins: "
            + "; ".join(f"{f.opponent} ({(f.details or 'submission').lower()}, round {f.end_round}, {f.on:%Y})" for f in recent[-3:])
            + "."
        )
    if submitted:
        evidence.append(f"{y.name} has been submitted {_plural(len(submitted), 'time')} in the UFC.")
    else:
        evidence.append(f"{y.name} has not been submitted in the UFC.")
    weight = min(1.0, 0.2 + sub15 / 4 + 0.1 * len(recent) + 0.1 * len(submitted))
    return Argument(
        x, weight,
        f"{x.name} attempts {sub15:.2f} submissions per 15 minutes and has {_plural(len(subs), 'UFC win')} by "
        f"submission; {y.name} has been submitted {_plural(len(submitted), 'time')}.",
        evidence, when="middle", kind="submissions",
    )


def hittable(x: FighterFacts, y: FighterFacts, m: Matchup, records) -> Argument | None:
    """y gets hit a lot, and x is the one hitting."""
    rank = y.ranks.get("sapm")
    if rank is None or rank < 65:
        return None
    evidence = [
        f"{y.name} absorbs {y.rates.sapm:.2f} significant strikes a minute, more than {rank}% of active UFC "
        f"fighters, with {_pct(y.rates.defence)} strike defence."
    ]
    for f in _recent(y, 4):
        if f.result == "W" and f.finished and f.rounds:
            before = f.rounds[:-1] or f.rounds
            mine = sum(r.me.sig for r in before)
            theirs = sum(r.them.sig for r in before)
            if theirs >= mine * 1.3 and theirs - mine >= 8:
                window = "before the final round" if f.rounds[:-1] else "before the finish"
                evidence.append(
                    f"In {y.his} {_method(f)} win over {f.opponent} ({f.on:%b %Y}), {y.name} was outlanded "
                    f"{theirs} to {mine} {window}."
                )
    if x.rates.accuracy is not None:
        evidence.append(f"{x.name} lands {_pct(x.rates.accuracy)} of {x.his} significant strikes{_rank_note(x.ranks.get('accuracy'))}.")
    weight = 0.2 + (rank - 65) / 100 + (0.15 if len(evidence) > 2 else 0)
    return Argument(
        x, weight, f"{y.name} absorbs more significant strikes a minute than {rank}% of active UFC fighters.",
        evidence, when="middle", kind="damage absorbed",
    )


def power(x: FighterFacts, y: FighterFacts, m: Matchup, records) -> Argument | None:
    kos = [f for f in x.fights if f.result == "W" and f.method_class == "ko"]
    knockdowns = sum(f.totals()[0].kd for f in x.fights if f.rounds)
    if len(kos) < 2 and knockdowns < 3:
        return None
    stopped = [f for f in y.fights if f.result == "L" and f.method_class == "ko"]
    recent_stopped = [f for f in stopped if f.on and (m.today - f.on).days < 4 * 365]
    early = [f for f in kos if f.end_round == 1]
    evidence = [f"{x.name} has {_plural(len(kos), 'UFC win')} by KO/TKO ({len(early)} in round 1) and {knockdowns} knockdowns."]
    if stopped:
        listed = stopped[-3:]
        evidence.append(
            f"{y.name} has been stopped by strikes {_plural(len(stopped), 'time')} in the UFC"
            + (", most recently: " if len(stopped) > len(listed) else ": ")
            + "; ".join(_short(f) for f in listed)
            + "."
        )
    else:
        evidence.append(f"{y.name} has not been stopped by strikes in the UFC.")
    weight = min(1.0, 0.15 + 0.05 * len(kos) + 0.03 * knockdowns + 0.25 * len(recent_stopped))
    if not stopped:
        weight *= 0.5
    when = "early" if early or (recent_stopped and all(f.end_round <= 2 for f in recent_stopped)) else "any"
    claim = (
        f"{x.name} has the power to finish it, and {y.name} has been stopped by strikes before."
        if stopped
        else f"{x.name} has finishing power, though {y.name} has never been stopped by strikes in the UFC."
    )
    return Argument(x, weight, claim, evidence, when=when, kind="power")


def _fade_line(who: FighterFacts, f: Fight) -> str:
    """One fight's fade in a sentence, so no reader can mix up the rounds of two fights."""
    early, late = f.rounds[:3], f.rounds[3:]
    e_me, e_them = sum(r.me.sig for r in early), sum(r.them.sig for r in early)
    l_me, l_them = sum(r.me.sig for r in late), sum(r.them.sig for r in late)
    last = f.rounds[-1]
    return (
        f"Against {f.opponent} ({f.on:%b %Y}), {who.name} was outstruck {e_them} to {e_me} over rounds 1-3 and "
        f"{l_them} to {l_me} over rounds 4-5; round {last.number} alone went {last.them.sig} to {last.me.sig} "
        f"against {who.him}."
    )


def late_rounds(x: FighterFacts, y: FighterFacts, m: Matchup, records) -> Argument | None:
    """y fades, and there are rounds to fade in."""
    if m.scheduled_rounds < 5:
        return None
    long_y = [f for f in y.fights if f.rounds and f.rounds[-1].number >= 4]
    long_x = [f for f in x.fights if f.rounds and f.rounds[-1].number >= 4]
    evidence = []
    fade = 0.0
    faded = []
    for f in long_y:
        last = f.rounds[-1]
        late_in = sum(r.them.sig for r in f.rounds[3:]) / max(1, len(f.rounds[3:]))
        early_in = sum(r.them.sig for r in f.rounds[:2]) / 2
        if last.them.sig > max(1, last.me.sig) * 2 or late_in > early_in * 1.4:
            faded.append(f)
    # One bad fifth round is a bad night; two or more, and most of them, is a pattern.
    if len(faded) >= 2 and len(faded) * 2 >= len(long_y):
        fade += 0.2 + 0.1 * len(faded)
        evidence += [_fade_line(y, f) for f in faded[-2:]]
    prof = {p.number: p for p in round_profile(y.fights)}
    if fade and 1 in prof and 4 in prof and prof[4].absorbed_pm > prof[1].absorbed_pm * 1.4:
        fade += 0.2
        evidence.append(
            f"Across {y.his} UFC career, {y.name} absorbs {prof[1].absorbed_pm:.1f} significant strikes a minute "
            f"in round 1 and {prof[4].absorbed_pm:.1f} in round 4."
        )
    if not long_y and y.fights:
        fade += 0.2
        evidence.append(f"{y.name} has never fought past round 3 in the UFC.")
    if fade == 0:
        return None
    evidence.append(f"{x.name} has fought into round 4 {_plural(len(long_x), 'time')} in the UFC.")
    return Argument(
        x, min(1.0, 0.15 + fade), f"{y.name} has been outstruck by more in rounds 4 and 5 than earlier.",
        evidence, when="late", kind="late rounds"
    )


def division(x: FighterFacts, y: FighterFacts, m: Matchup, records) -> Argument | None:
    """y is new to this weight, x has fought here for years."""
    if not m.division or not y.fights:
        return None
    from .dossier import division_of

    at_y = [f for f in y.fights if division_of(f.weight_class) == m.division]
    at_x = [f for f in x.fights if division_of(f.weight_class) == m.division]
    if len(at_x) < 3 or len(at_y) > 1 or len(y.fights) < 4:
        return None
    named = [division_of(f.weight_class) for f in y.fights if division_of(f.weight_class)]
    home = max(set(named), key=named.count) if named else "another weight"
    if at_y:
        evidence = [
            f"{y.name} has one UFC fight at {m.division}: {_short(at_y[0])}. Most of {y.his} UFC career was at {home}.",
            f"{x.name} has {len(at_x)} UFC fights at {m.division}.",
        ]
        claim = f"{y.name} has one UFC fight at {m.division}; {x.name} has {len(at_x)}."
    else:
        evidence = [
            f"This is {y.name}'s first UFC fight at {m.division}; {y.his} {len(y.fights)} before were mostly at {home}.",
            f"{x.name} has {len(at_x)} UFC fights at {m.division}.",
        ]
        claim = f"This is {y.name}'s first UFC fight at {m.division}; {x.name} has {len(at_x)} there."
    return Argument(x, 0.25 if at_y else 0.3, claim, evidence, when=None, kind="division")


def form(x: FighterFacts, y: FighterFacts, m: Matchup, records) -> Argument | None:
    recent = _recent(x, 3)
    wins = [f for f in recent if f.result == "W"]
    if len(recent) < 2 or len(wins) < 2:
        return None
    return Argument(
        x, 0.1 + 0.08 * len(wins), f"{x.name} has won {len(wins)} of {x.his} last {len(recent)}.",
        [f"In {x.his} last {NUMBER_WORDS.get(len(recent), len(recent))} fights, {x.name} " + "; ".join(_short(f) for f in recent) + "."], when=None, kind="form",
    )


def reach(x: FighterFacts, y: FighterFacts, m: Matchup, records) -> Argument | None:
    if not (x.profile and y.profile and x.profile.reach and y.profile.reach):
        return None
    gap = x.profile.reach - y.profile.reach
    if gap < 4:
        return None
    return Argument(
        x, min(0.5, 0.1 + gap / 20), f"{x.name} has {article(f'{gap:.0f}-inch')} reach advantage.",
        [f"{x.name} has {article(f'{x.profile.reach:.0f}-inch')} reach and {y.name} {article(f'{y.profile.reach:.0f}-inch')} reach."],
        when="early", kind="reach",
    )


def age(x: FighterFacts, y: FighterFacts, m: Matchup, records) -> Argument | None:
    if x.age is None or y.age is None or y.age - x.age < 4 or y.age < 34:
        return None
    return Argument(
        x, 0.15, f"{x.name} is {y.age - x.age:.0f} years younger.",
        [f"{x.name} is {x.age:.0f} and {y.name} is {y.age:.0f}."], when=None, kind="age",
    )


def striking(x: FighterFacts, y: FighterFacts, m: Matchup, records) -> Argument | None:
    """x is the more accurate, more efficient striker."""
    rx, ry = x.rates, y.rates
    if None in (rx.slpm, rx.sapm, ry.slpm, ry.sapm, rx.accuracy, ry.accuracy):
        return None
    net_x, net_y = rx.slpm - rx.sapm, ry.slpm - ry.sapm
    acc_gap = (x.ranks.get("accuracy") or 0) - (y.ranks.get("accuracy") or 0)
    def_gap = (x.ranks.get("defence") or 0) - (y.ranks.get("defence") or 0)
    if net_x - net_y < 0.6 and acc_gap < 25:
        return None
    evidence = [
        f"{x.name} lands {_pct(rx.accuracy)} of {x.his} significant strikes{_rank_note(x.ranks.get('accuracy'))}; "
        f"{y.name} lands {_pct(ry.accuracy)}.",
        f"{x.name} avoids {_pct(rx.defence)} of the significant strikes thrown at {x.him}, and {y.name} avoids {_pct(ry.defence)}.",
        f"Per minute, {x.name} lands {rx.slpm:.2f} and absorbs {rx.sapm:.2f}; "
        f"{y.name} lands {ry.slpm:.2f} and absorbs {ry.sapm:.2f}.",
    ]
    mix = []
    for f in (x, y):
        landed = records.rates.get(f.key)
        if landed and landed.me.sig:
            t = landed.me
            mix.append(f"{f.name} lands {t.head / t.sig:.0%} to the head, {t.body / t.sig:.0%} to the body, {t.leg / t.sig:.0%} to the legs")
    if mix:
        evidence.append("; ".join(mix) + ".")
    weight = min(0.9, 0.2 + max(0.0, net_x - net_y) / 4 + max(0, acc_gap) / 150 + max(0, def_gap) / 300)
    # Say only the edges that hold: the argument can fire on either one.
    edges = []
    if net_x - net_y >= 0.6:
        edges.append(
            f"out-lands opponents by more ({net_x:+.2f} significant strikes a minute against {net_y:+.2f})"
        )
    if rx.accuracy - ry.accuracy >= 0.03:
        edges.append(f"is the more accurate striker ({_pct(rx.accuracy)} against {_pct(ry.accuracy)})")
    if not edges:
        # It fired on the accuracy ranks, which can sit far apart on close rates.
        edges.append(
            f"ranks higher for strike accuracy among active UFC fighters "
            f"(above {x.ranks.get('accuracy') or 0}% of them, against {y.ranks.get('accuracy') or 0}%)"
        )
    return Argument(x, weight, f"{x.name} {' and '.join(edges)}.", evidence, when="middle", kind="striking")


def leg_kicks(x: FighterFacts, y: FighterFacts, m: Matchup, records) -> Argument | None:
    """x attacks the legs, and y rarely does."""
    tx, ty = records.rates.get(x.key), records.rates.get(y.key)
    if not tx or not ty or not tx.me.sig or not ty.me.sig:
        return None
    x_leg = tx.me.leg / tx.me.sig
    y_leg = ty.me.leg / ty.me.sig
    if x_leg < 0.18:
        return None
    evidence = [f"{x.name} lands {x_leg:.0%} of {x.his} significant strikes to the legs."]
    if y_leg < 0.12:
        evidence.append(f"{y.name} lands {y_leg:.0%} to the legs and {ty.me.head / ty.me.sig:.0%} to the head.")
    if ty.them.sig:
        evidence.append(f"Of the significant strikes {y.name} has absorbed in the UFC, {ty.them.leg / ty.them.sig:.0%} were to the legs.")
    weight = 0.15 + x_leg / 2 + (0.15 if y_leg < 0.12 else 0)
    if y_leg < x_leg * 0.6:
        claim = f"{x.name} attacks the legs far more than {y.name} does."
    elif y_leg < x_leg:
        claim = f"{x.name} attacks the legs more than {y.name} does."
    else:
        claim = f"{x.name} lands {x_leg:.0%} of {x.his} significant strikes to the legs."
    return Argument(x, min(0.6, weight), claim, evidence, when="middle", kind="leg kicks")


def blueprint(x: FighterFacts, y: FighterFacts, m: Matchup, records) -> Argument | None:
    """y has lost recently to fighters with x's profile."""
    from .dossier import BLUEPRINT_WITHIN, RateSet, styles_of

    ignore = {"all-rounder", "knockdown power", "head hunter"}
    found = []
    for f in y.fights:
        if f.result != "L" or not f.on or (m.today - f.on) > BLUEPRINT_WITHIN:
            continue
        if key(f.opponent) == x.key:
            continue  # losing to x is not "losing to someone like x": see PREVIOUS MEETINGS
        opp = records.rates.get(key(f.opponent))
        if opp is None:
            continue
        shared = [s for s in styles_of(RateSet.of(opp), opp.me) if s in x.styles and s not in ignore]
        if not shared:
            continue
        line = f"{y.name} {_short(f)}; {f.opponent}'s numbers share {x.name}'s profile ({', '.join(shared)})."
        if f.rounds:
            me, them = f.totals()
            line += (
                f" In that fight: significant strikes {me.sig} to {them.sig}, takedowns {me.td} to {them.td}, "
                f"control {_mmss(me.ctrl)} to {_mmss(them.ctrl)}, {y.name} first."
            )
        found.append(line)
    if not found:
        return None
    return Argument(
        x, min(0.6, 0.25 + 0.15 * len(found)), f"{y.name} has lost to fighters whose numbers resemble {x.name}'s.",
        found[-3:], when=None, kind="precedent",
    )


ARGUMENTS = (grappling, submissions, hittable, power, late_rounds, striking, leg_kicks, blueprint, form, reach, age)
"""``division`` is not among them: on 89 fights from 2023 the fighter who had
always fought at the weight won 38% against one who was new to it. Whatever
moving divisions does, the side it favours is not the one the claim says."""

KIND_FACTOR: dict[str, float] = {
    # Fitted on 1,000+ UFC fights from 2023-2024 (backtest.py --fit), each with
    # both careers cut off the day before. Win rate of the side it favours:
    "age": 1.16,  # 64.8%
    "striking": 0.77,  # 58.6%
    "reach": 0.73,  # 60.4% on 144
    "damage absorbed": 0.45,  # 55.3%
    "submissions": 0.39,  # 55.0%
    "grappling": 0.26,  # 52.9%
    "precedent": 0.22,  # 52.4%
    "form": 0.12,  # 51.3%
    "power": 0.0,  # 48.9%: describes how a fight might end, not who wins it
    "leg kicks": 0.0,  # 47.1%
    "late rounds": 0.0,  # 48.1% on 77
}
"""How much each kind of argument counts towards the pick, measured rather than
chosen: fitted by ``backtest.py --fit`` on 2023-2024 fights and checked on
2025 onward, which the fit never saw. 1.0 is a kind whose side wins 60% of the
time it fires; 0 is a kind whose side wins no more than half -- still worth
describing, never a reason to pick anyone."""


# -- the outline -------------------------------------------------------------------


@dataclass(slots=True)
class Outline:
    pick_side: FighterFacts
    other: FighterFacts
    pick: str
    method: str
    finish_round: int | None
    model_line: str | None
    for_pick: list[Argument]
    for_other: list[Argument]
    rounds: list[str]
    profiles: list[str]
    weights: tuple[float, float] = (0.0, 0.0)
    """Total argument weight for the pick and for the other side."""
    path: Path | None = None
    meetings: list[str] = field(default_factory=list)
    reason: str = ""
    """The overview's sentence on why this is the pick."""


KIND_RECORD: dict[str, float] = {
    # backtest.py --since 2023-01-01 --raw, on 1,130 UFC fights: when an
    # argument of this kind fires for a fighter, how often that fighter won.
    "precedent": 0.528,
    "form": 0.525,
    "power": 0.491,
    "grappling": 0.530,
    "striking": 0.593,
    "leg kicks": 0.500,
    "damage absorbed": 0.545,
    "age": 0.661,
    "submissions": 0.531,
    "reach": 0.562,
    "late rounds": 0.487,
}

ARGUMENT_RECORD = 0.624
"""How often the side with the weightier arguments won, on 2025-onward fights
the weights were not fitted on (backtest.py --since 2025-01-01)."""


def odds_phrase(rate: float) -> str:
    """A measured win rate in words, so it reads as a record and not a forecast."""
    if rate < 0.52:
        return "about half the time"
    if rate < 0.565:
        return "a little over half the time"
    if rate < 0.635:
        return "about three times in five"
    if rate < 0.71:
        return "about two times in three"
    return "about three times in four"


def _record_sentence(kind: str) -> str:
    rate = KIND_RECORD.get(kind)
    if rate is None:
        return ""
    sentence = f"Since 2023, UFC fighters with this kind of edge have won {odds_phrase(rate)}"
    if rate < 0.52:
        return sentence + ", so it says more about how a fight may go than about who wins it."
    return sentence + "."


# What each kind of argument means, in words true whenever it fires: each says
# only what follows from the condition the argument checks.
MEANINGS = {
    "grappling": lambda x, y: f"The more of the fight {x.name} spends on top, the less of it {y.name} spends where {y.he} can score.",
    "submissions": lambda x, y: f"Time on the mat with {x.name} risks a finish, not only lost rounds.",
    "damage absorbed": lambda x, y: f"The longer {y.name} stays in striking range, the more that rate costs {y.him}.",
    "power": lambda x, y: f"With {x.name}'s knockouts and knockdowns, a single exchange can decide it before the scorecards do.",
    "striking": lambda x, y: f"On the feet, the numbers are with {x.name}.",
    "leg kicks": lambda x, y: f"Kicks to the legs are a steady part of {x.name}'s offence.",
    "precedent": lambda x, y: f"{x.name} brings a similar set of numbers into this fight.",
    "form": lambda x, y: f"{x.name} arrives having won most of {x.his} recent fights.",
    "reach": lambda x, y: "The reach gap matters most while the fight stays at range.",
    "age": lambda x, y: f"{x.name} is the younger fighter by a clear margin.",
    "late rounds": lambda x, y: f"If it goes past round three, that pattern favours {x.name}.",
}


def _meaning(arg: Argument, y: FighterFacts) -> str:
    say = MEANINGS.get(arg.kind)
    first = say(arg.side, y) if say else ""
    return " ".join(part for part in (first, _record_sentence(arg.kind)) if part)


def arguments(m: Matchup, records, factors: dict[str, float] | None = None) -> list[Argument]:
    """Every argument either side has, weighted by how much its kind is worth.

    ``factors`` defaults to the measured ones; the fit passes ``{}`` to see
    every argument at its raw weight."""
    factors = KIND_FACTOR if factors is None else factors
    found: list[Argument] = []
    for x, y in ((m.a, m.b), (m.b, m.a)):
        for fn in ARGUMENTS:
            arg = fn(x, y, m, records)
            if arg is not None:
                arg.weight *= factors.get(arg.kind, 1.0)
                arg.meaning = _meaning(arg, y)
                found.append(arg)
    found.sort(key=lambda a: -a.weight)
    return found


def build(m: Matchup, records, prediction=None, evaluation=None) -> Outline:
    everything = arguments(m, records)
    found = [a for a in everything if a.weight > 0]
    weight_a = sum(a.weight for a in found if a.side is m.a)
    weight_b = sum(a.weight for a in found if a.side is m.b)

    # The model picks when it has an opinion; when it calls a coin flip, the
    # matchup arguments decide, so the pick and its defence cannot disagree.
    prob_a = prediction.prob_a if prediction is not None else 0.5
    if abs(prob_a - 0.5) >= 0.07:
        side = m.a if prob_a > 0.5 else m.b
    else:
        side = m.a if weight_a >= weight_b else m.b
    other = m.b if side is m.a else m.a

    method, finish_round = "decision", None
    if prediction is not None:
        methods = prediction.methods_a if side is m.a else prediction.methods_b
        finishes = {k: v for k, v in methods.items() if k in ("ko", "sub")}
        decision = sum(v for k, v in methods.items() if k.startswith("dec"))
        if finishes and max(finishes.values()) > decision * 0.8:
            best = max(finishes, key=finishes.get)
            method = METHOD_WORDS[best]
            finish_round = _finish_round(side, other, best, m.scheduled_rounds)
    pick = f"{side.name} by {method}" + (f", round {finish_round}" if finish_round else "")

    model_line = None
    close = prediction is None or abs(prob_a - 0.5) < 0.07
    if prediction is not None:
        p = prob_a if side is m.a else 1 - prob_a
        model_line = (
            f"The bot's prediction model gives {side.name} {p:.0%} and {other.name} {1 - p:.0%}"
            + ("; that is close to even, so the matchup arguments decide the pick" if close else "")
            + f". It gives {a_share(prediction.goes_to_judges)} chance of a decision."
        )
        if evaluation is not None and not close:
            model_line += (
                f" In testing on {evaluation.fights} UFC fights since {evaluation.holdout_from:%B %Y}, "
                f"it named the winner {evaluation.accuracy:.0%} of the time."
            )

    for_pick = [a for a in found if a.side is side][:4]
    for_other = [a for a in found if a.side is other][:3]
    if for_pick:
        reason = f"The main reason for the pick is {side.name}'s {for_pick[0].kind}."
    else:
        reason = f"No matchup argument stands out for {side.name}; the pick rests on the prediction model."
    if close:
        reason += (
            f" Picks made from the matchup arguments named the winner {odds_phrase(ARGUMENT_RECORD)} "
            "in UFC fights since 2025."
        )
    path = _path(prediction, m, other, everything)
    rounds = _projection(m, side, other, for_pick, for_other, method, finish_round, path)
    profiles = [_profile(f) for f in (m.a, m.b)]
    weights = (weight_a, weight_b) if side is m.a else (weight_b, weight_a)
    return Outline(
        side, other, pick, method, finish_round, model_line, for_pick, for_other, rounds, profiles, weights, path,
        _meetings(m), reason,
    )


@dataclass(slots=True)
class Path:
    """How the other fighter wins: the method the model makes likeliest for them."""

    method: str
    chance: float | None
    """The model's chance of that fighter winning that way, if there is a model."""
    support: Argument | None
    """The argument that goes with that method, if one fired: power for a
    knockout, submissions or grappling for a submission. Descriptive: it is
    here because it explains the method, not because it predicts the winner."""
    meaning: str = ""
    """What that method asks of the fighter."""


_METHOD_ARGUMENTS = {"ko": ("power", "striking"), "sub": ("submissions", "grappling"), "dec": ("striking", "grappling", "damage absorbed")}


def _path(prediction, m: Matchup, other: FighterFacts, everything: list[Argument]) -> Path:
    method, chance = "dec", None
    if prediction is not None:
        methods = prediction.methods_a if other is m.a else prediction.methods_b
        grouped: dict[str, float] = {}
        for k, v in methods.items():
            grouped["dec" if k.startswith("dec") else k] = grouped.get("dec" if k.startswith("dec") else k, 0) + v
        if grouped:
            method = max(grouped, key=grouped.get)
            chance = grouped[method]
    support = next((a for a in everything if a.side is other and a.kind in _METHOD_ARGUMENTS.get(method, ())), None)
    return Path(METHOD_WORDS.get(method, "decision"), chance, support, _PATH_MEANINGS[method](other))


_PATH_MEANINGS = {
    "ko": lambda f: f"That needs one clean exchange to go {f.his} way.",
    "sub": lambda f: f"That needs the fight on the mat, in a position {f.he} can finish from.",
    "dec": lambda f: f"That means winning more rounds than {f.he} loses, over the full distance.",
}


def _finish_round(winner: FighterFacts, loser: FighterFacts, method: str, scheduled: int) -> int:
    from statistics import median

    rounds = [f.end_round for f in winner.fights if f.result == "W" and f.method_class == method][-6:]
    rounds += [f.end_round for f in loser.fights if f.result == "L" and f.method_class == method][-4:]
    if not rounds:
        return 2
    return max(1, min(scheduled, round(median(rounds))))


def _meetings(m: Matchup) -> list[str]:
    """Every time these two have fought, told from both sides.

    Reported, not weighted: the backtest has not measured whether the winner of
    a first fight wins the second, so it is reported and is no reason for the
    pick."""
    out = []
    for f in m.a.fights:
        if key(f.opponent) != m.b.key or f.result not in ("W", "L", "D"):
            continue
        winner, loser = (m.a, m.b) if f.result == "W" else (m.b, m.a)
        how = _method(f) + (f" in round {f.end_round}" if f.finished else "")
        when = f.on.strftime("%b %Y") if f.on else "?"
        if f.result == "D":
            line = f"{m.a.name} and {m.b.name} drew ({when})."
        else:
            line = f"{winner.name} beat {loser.name} by {how} ({when})."
        if f.rounds:
            a, b = f.totals()
            line += (
                f" Significant strikes: {m.a.name} {a.sig}, {m.b.name} {b.sig}. "
                f"Takedowns: {m.a.name} {a.td} of {a.td_att}, {m.b.name} {b.td} of {b.td_att}. "
                f"Control: {m.a.name} {_mmss(a.ctrl)}, {m.b.name} {_mmss(b.ctrl)}."
            )
        out.append(line)
    return out


def _profile(f: FighterFacts) -> str:
    bits = [f.name]
    if f.age is not None:
        bits.append(f"age {f.age:.0f}")
    if f.profile and f.profile.reach:
        bits.append(f"{f.profile.reach:.0f}-inch reach")
    w = sum(x.result == "W" for x in f.fights)
    l = sum(x.result == "L" for x in f.fights)
    bits.append(f"{w}-{l} in the UFC")
    if f.fights:
        bits.append("last five results, oldest first: " + "-".join(x.result for x in f.fights[-5:]))
        bits.append("most recent fight: " + _short(f.fights[-1]))
    bits.append("profile from the numbers: " + ", ".join(f.styles))
    return "; ".join(bits) + "."


def _phase(arg: Argument | None) -> str:
    return {"early": "early", "any": "at any point", "late": "late"}.get(arg.when if arg else None, "in the middle rounds")


AREA = {
    "grappling": "on the mat",
    "submissions": "on the mat",
    "striking": "on the feet",
    "damage absorbed": "on the feet",
    "power": "on the feet",
    "leg kicks": "on the feet",
    "reach": "at range",
}
"""Where in a fight each kind of edge is used. Age, form and precedent are
facts about the fighters, not a place a round is won, so they have none."""


def _area(args: list[Argument]) -> str | None:
    return next((AREA[a.kind] for a in args if a.kind in AREA), None)


def _projection(m, side, other, for_pick, for_other, method, finish_round, path=None) -> list[str]:
    """Round by round, from where each side's edges apply."""
    total = m.scheduled_rounds
    end = finish_round or total
    danger = path.support if path and path.support else next((a for a in for_other if a.kind in AREA), None)
    mine = _area(for_pick)
    theirs = AREA.get(danger.kind) if danger else None
    late = next((a for a in for_pick if a.when == "late"), None)
    out = []
    for n in range(1, end + 1):
        if n == 1:
            text = "Round 1: "
            if path and path.method != "decision" and danger:
                text += f"{other.name}'s best chance of a {path.method} comes {_phase(danger)}"
            elif theirs:
                text += f"{other.name} needs to win rounds {theirs}"
            else:
                text += f"{other.name} has no clear early edge"
            if n == end and finish_round:
                text += f"; {side.name} finishes it by {method}."
            elif mine:
                text += f"; {side.name} starts to build an edge {mine}."
            else:
                text += "."
            out.append(text)
        elif n == end and finish_round:
            out.append(f"Round {n}: {side.name} finishes it by {method}.")
        elif n >= 4 and late:
            out.append(f"Round {n}: {late.claim}")
        elif mine:
            out.append(f"Round {n}: {side.name} wins the round {mine}.")
        else:
            out.append(f"Round {n}: {side.name} wins the round on the scorecards.")
    if not finish_round:
        out.append(f"Result: {side.name} on the scorecards.")
    return out


def render(o: Outline) -> str:
    lines = ["FIGHTERS:"]
    lines += [f"- {p}" for p in o.profiles]
    if o.meetings:
        lines += ["", "PREVIOUS MEETINGS:"]
        lines += [f"- {line}" for line in o.meetings]
    lines += ["", f"PICK: {o.pick}"]
    if o.model_line:
        lines.append(f"- {o.model_line}")
    if o.reason:
        lines.append(f"- {o.reason}")
    lines += ["", f"CASE FOR {o.other.name.upper()}:"]
    if not o.for_other:
        lines.append(f"- No strong statistical edge for {o.other.name}.")
    for arg in o.for_other:
        lines.append(f"- {arg.claim}")
        lines += [f"    evidence: {e}" for e in arg.evidence]
        if arg.meaning:
            lines.append(f"    meaning: {arg.meaning}")
    lines += ["", f"CASE FOR {o.pick_side.name.upper()}:"]
    for i, arg in enumerate(o.for_pick, 1):
        lines.append(f"{i}. {arg.claim}")
        lines += [f"    evidence: {e}" for e in arg.evidence]
        if arg.meaning:
            lines.append(f"    meaning: {arg.meaning}")
    lines += ["", f"HOW {o.other.name.upper()} WINS:"]
    path = o.path
    if path is not None:
        line = f"- Most likely by {path.method}"
        if path.chance is not None:
            line += f": the model gives {o.other.name} a {path.chance:.0%} chance of winning that way"
        lines.append(line + ".")
        if path.support is not None:
            lines.append(f"- {path.support.claim}")
            lines += [f"    evidence: {e}" for e in path.support.evidence[:2]]
        if path.meaning:
            lines.append(f"- {path.meaning}")
    lines += ["", "PROJECTION:"]
    lines += [f"- {r}" for r in o.rounds]
    lines += ["", f"FINAL LINE: Pick: {o.pick}"]
    return "\n".join(lines)
