"""After the fight: how a saved breakdown's pick and arguments held up.

Written once, when the result of a fight that has a saved breakdown reaches the
data, and added under the breakdown. Like the breakdown, every sentence is the
code's, from ufcstats' own numbers for the fight:

* the result and the judges' cards;
* the pick checked against it: winner, method, round, and what the model gave
  the way it actually ended;
* the fight round by round: strikes, knockdowns, takedowns, control;
* for a decision, who led each round on strikes, and whether the cards went the
  other way;
* each argument of the breakdown checked against what happened in the cage;
* where both fighters stand after it: records, an unbeaten run ended, a first
  fight past round three, a title won.

ufcstats writes every judge's card with the winner's score second ("47 - 48"
for a 48-47 win), so a card written the other way round is one that had the
loser ahead. Draws carry no winner to read it by, so their cards are given as
they stand.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date

from .outline import METHOD_WORDS, NUMBER_WORDS, Outline, _mmss, article
from .record import Fight, Records, Side, key

_CARD = re.compile(r"([^.\d]+?)\s+(\d+)\s*-\s*(\d+)\.?")
_SUFFIXES = {"jr", "jr.", "sr", "sr.", "ii", "iii", "iv"}

#: Arguments about who the fighters are rather than what they do in a fight:
#: one fight cannot show them right or wrong.
NOT_IN_THE_CAGE = ("age", "form", "precedent")


@dataclass(slots=True)
class Called:
    """What the breakdown said before the fight, as the check needs it."""

    pick: str
    """The fighter picked."""
    method: str
    """"decision", "KO/TKO" or "submission"."""
    round: int | None = None
    decision_chance: float | None = None
    """The model's chance of the fight going to the judges, if there was a model."""
    path_method: str | None = None
    """The breakdown's likeliest way for the other fighter to win."""
    arguments: list[dict] = field(default_factory=list)
    """Each argument shown, as {"kind", "side"}, the pick's own first."""
    main: str | None = None
    """The kind of argument the overview gave as the main reason for the pick."""

    @classmethod
    def from_outline(cls, o: Outline, decision_chance: float | None = None) -> Called:
        return cls(
            pick=o.pick_side.name,
            method=o.method,
            round=o.finish_round,
            decision_chance=decision_chance,
            path_method=o.path.method if o.path else None,
            arguments=[{"kind": a.kind, "side": a.side.name} for a in o.for_pick + o.for_other],
            main=o.for_pick[0].kind if o.for_pick else None,
        )


def find(records: Records, a: str, b: str, after: date | None = None) -> Fight | None:
    """Their newest meeting with round stats (after ``after``, if given), from ``a``'s side."""
    for fight in reversed(records.fights.get(key(a), [])):
        if key(fight.opponent) == key(b) and fight.on and fight.rounds:
            return fight if after is None or fight.on > after else None
    return None


# -- the pieces ---------------------------------------------------------------


def _short_name(name: str, other: str) -> str:
    """The surname, unless both fighters share it."""

    def last(n: str) -> str:
        words = [w for w in n.split() if w.lower() not in _SUFFIXES]
        return words[-1] if words else n

    return name if last(name) == last(other) else last(name)


def _plural(n: int, word: str) -> str:
    return f"{n} {word}" + ("" if n == 1 else "s")


def _list(items: list[str]) -> str:
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + " and " + items[-1]


def _rounds_list(numbers: list[int]) -> str:
    return ("round " if len(numbers) == 1 else "rounds ") + _list([str(n) for n in numbers])


def _method_class(fight: Fight) -> str:
    return "dec" if fight.method_class == "dec" else fight.method_class


def _cards(fight: Fight) -> list[tuple[int, int]]:
    """Each judge's card as (loser's score, winner's score), as ufcstats writes it."""
    return [(int(lo), int(hi)) for _, lo, hi in _CARD.findall(fight.details or "")]


def _cards_sentence(cards: list[tuple[int, int]], winner: str, loser: str) -> str:
    """'All three judges scored it 48-47', or who each card favoured when they differ."""
    count = lambda n, word="judge": f"{NUMBER_WORDS.get(n, n) if n > 1 else 'one'} {word}{'s' if n > 1 else ''}"
    scores = lambda group: _list(sorted({f"{max(c)}-{min(c)}" for c in group}, reverse=True))
    ahead = [c for c in cards if c[1] > c[0]]
    behind = [c for c in cards if c[0] > c[1]]
    level = [c for c in cards if c[0] == c[1]]
    if len(ahead) == len(cards):
        if len(set(cards)) == 1:
            return f"All {NUMBER_WORDS.get(len(cards), len(cards))} judges scored it {scores(cards)}."
        return f"The judges scored it {_list([f'{max(c)}-{min(c)}' for c in cards])}."
    parts = [f"{count(len(ahead))} scored it {scores(ahead)} for {winner}"]
    if behind:
        parts.append(f"{count(len(behind))} {scores(behind)} for {loser}")
    if level:
        parts.append(f"{count(len(level))} {scores(level)}, a draw")
    text = parts[0] + "".join(f", and {p}" if i == len(parts) - 1 else f", {p}" for i, p in enumerate(parts[1:], 1))
    return text[0].upper() + text[1:] + "."


def _result_sentence(fight: Fight, a: str, b: str) -> str:
    winner, loser = (a, b) if fight.result == "W" else (b, a)
    when = f" on {fight.on:%B} {fight.on.day}, {fight.on.year}" if fight.on else ""
    kind = fight.method.replace("Decision - ", "").strip().lower()
    if fight.result in ("D", "NC"):
        what = "a draw" if fight.result == "D" else "a no contest"
        if fight.method_class == "dec" and kind:
            what = f"{article(kind)} draw" if fight.result == "D" else what
        text = f"{a} and {b} fought to {what}{when}."
        cards = _cards(fight)
        if cards and fight.result == "D":
            text += " The cards read " + _list([f"{max(c)}-{min(c)}" for c in cards]) + "."
        return text
    cls = _method_class(fight)
    if cls == "dec":
        text = f"{winner} beat {loser} by {kind + ' ' if kind else ''}decision{when}."
        cards = _cards(fight)
        if cards:
            text += " " + _cards_sentence(cards, winner, loser)
        return text
    how = METHOD_WORDS.get(cls, fight.method.strip() or "stoppage")
    if cls == "sub" and fight.details:
        how += f" ({fight.details.strip().lower()})"
    return f"{winner} beat {loser} by {how} at {fight.end_time} of round {fight.end_round}{when}."


def _ending(fight: Fight) -> str:
    if _method_class(fight) == "dec":
        return "it went the distance"
    how = METHOD_WORDS.get(_method_class(fight), "a stoppage")
    return f"it ended by {how} in round {fight.end_round}"


def _pick_sentences(called: Called, fight: Fight, a: str, b: str) -> list[str]:
    pick = f"{called.pick} by {called.method}" + (f", round {called.round}" if called.round else "")
    if fight.result in ("D", "NC"):
        return [f"The pick was {pick}; {'a draw' if fight.result == 'D' else 'a no contest'} makes it neither right nor wrong."]
    winner = a if fight.result == "W" else b
    actual = METHOD_WORDS.get(_method_class(fight), "")
    out = []
    if key(called.pick) != key(winner):
        out.append(f"The pick was {pick}, and it was wrong: {winner} won, and {_ending(fight)}.")
    elif called.method != actual:
        out.append(f"The pick was {pick}: the winner was right and the method was not, as {_ending(fight)}.")
    elif called.round and called.round != fight.end_round:
        out.append(
            f"The pick was {pick}: the winner and the method were right, and it came in round {fight.end_round}, "
            f"not round {called.round}."
        )
    else:
        what = "winner and method" if actual == "decision" else "winner, method and round"
        out.append(f"The pick was {pick}, and it was right: {what}.")
    if called.decision_chance is not None and called.method != actual:
        out.append(f"The model had given a decision {article(f'{called.decision_chance:.0%}')} chance.")
    if key(called.pick) != key(winner) and called.path_method and not (called.path_method == actual == called.method):
        if called.path_method == actual:
            out.append(f"It came the way the breakdown gave as {winner}'s likeliest way to win: by {actual}.")
        else:
            out.append(f"The breakdown's likeliest way for {winner} to win was by {called.path_method}; it came by {actual}.")
    return out


def _round_line(r, a: str, b: str, last: bool, fight: Fight) -> str:
    sa, sb = _short_name(a, b), _short_name(b, a)
    parts = [f"significant strikes {sa} {r.me.sig}, {sb} {r.them.sig}"]
    for name, side in ((sa, r.me), (sb, r.them)):
        if side.kd:
            parts.append(f"{name} {_plural(side.kd, 'knockdown')}")
    tds = [f"{name} {side.td} of {side.td_att}" for name, side in ((sa, r.me), (sb, r.them)) if side.td_att]
    if tds:
        parts.append("takedowns " + ", ".join(tds))
    ctrl = [f"{name} {_mmss(side.ctrl)}" for name, side in ((sa, r.me), (sb, r.them)) if side.ctrl >= 30]
    if ctrl:
        parts.append("control " + ", ".join(ctrl))
    subs = [f"{name} {side.sub_att}" for name, side in ((sa, r.me), (sb, r.them)) if side.sub_att]
    if subs:
        parts.append("submission attempts " + ", ".join(subs))
    line = f"Round {r.number}: " + "; ".join(parts) + "."
    if last and _method_class(fight) in ("ko", "sub"):
        line += f" Over at {fight.end_time}."
    return line


def _strike_count(fight: Fight, a: str, b: str) -> list[str]:
    """Who led each round on significant strikes, and the closest round, for a fight that went long."""
    if len(fight.rounds) < 2:
        return []
    sa, sb = _short_name(a, b), _short_name(b, a)
    led_a = [r.number for r in fight.rounds if r.me.sig > r.them.sig]
    led_b = [r.number for r in fight.rounds if r.them.sig > r.me.sig]
    level = [r.number for r in fight.rounds if r.me.sig == r.them.sig]
    bits = []
    if led_a:
        bits.append(f"{sa} led {_rounds_list(led_a)}")
    if led_b:
        bits.append(f"{sb} led {_rounds_list(led_b)}")
    if level:
        bits.append(f"{_rounds_list(level)} {'was' if len(level) == 1 else 'were'} level")
    out = [f"On significant strikes, {_list(bits)}."]
    if _method_class(fight) == "dec":
        closest = min(fight.rounds, key=lambda r: (abs(r.me.sig - r.them.sig), r.number))
        if abs(closest.me.sig - closest.them.sig) <= 3:
            hi, lo = max(closest.me.sig, closest.them.sig), min(closest.me.sig, closest.them.sig)
            out.append(f"The closest was round {closest.number}, {hi}-{lo}.")
        if fight.result in ("W", "L"):
            winner_led, loser_led = (led_a, led_b) if fight.result == "W" else (led_b, led_a)
            winner, loser = (sa, sb) if fight.result == "W" else (sb, sa)
            if len(loser_led) > len(winner_led):
                out.append(f"By that count {loser} led more rounds than {winner}, the fighter the judges chose.")
                me, them = fight.totals()
                w_ctrl, l_ctrl = (me.ctrl, them.ctrl) if fight.result == "W" else (them.ctrl, me.ctrl)
                w_td, l_td = (me.td, them.td) if fight.result == "W" else (them.td, me.td)
                if w_ctrl - l_ctrl >= 60 or w_td > l_td:
                    out.append(
                        f"{winner} had the takedowns and the control: {w_td} to {l_td}, and "
                        f"{_mmss(w_ctrl)} to {_mmss(l_ctrl)}."
                    )
    return out


def _late(fight: Fight, me_is_a: bool) -> tuple[Side, Side] | None:
    late = [r for r in fight.rounds if r.number >= 4]
    if not late:
        return None
    me, them = Side(), Side()
    for r in late:
        me.add(r.me if me_is_a else r.them)
        them.add(r.them if me_is_a else r.me)
    return me, them


def _check(kind: str, side: str, opp: str, me: Side, them: Side, fight: Fight, me_is_a: bool, won: bool) -> tuple[str, str] | None:
    """(held up, did not hold up or not tested; what the fight showed), for one argument."""
    secs = fight.seconds
    s, o = _short_name(side, opp), _short_name(opp, side)
    cls = _method_class(fight)
    if kind == "grappling":
        if not me.td_att and me.ctrl < 30:
            return "no", f"{s} did not attempt a takedown"
        held = me.ctrl >= max(60, 0.2 * secs)
        return ("yes" if held else "no"), (
            f"{s} landed {me.td} of {_plural(me.td_att, 'takedown')} and had {_mmss(me.ctrl)} of control "
            f"in {article(_mmss(secs))} fight"
        )
    if kind == "submissions":
        finished = won and cls == "sub"
        text = f"{s} attempted {_plural(me.sub_att, 'submission')}" + (" and won by submission" if finished else "")
        return ("yes" if finished or me.sub_att >= 2 else "no"), text
    if kind == "striking":
        held = me.sig > them.sig
        return ("yes" if held else "no"), (
            f"{s} {'out-landed' if held else 'was out-landed by'} {o}, {_plural(me.sig, 'significant strike')} to {them.sig}"
        )
    if kind == "damage absorbed":
        held = me.sig > them.sig
        return ("yes" if held else "no"), f"{o} absorbed {_plural(me.sig, 'significant strike')} from {s} and landed {them.sig}"
    if kind == "reach":
        held = me.distance > them.distance
        return ("yes" if held else "no"), f"at distance, {s} landed {_plural(me.distance, 'significant strike')} to {o}'s {them.distance}"
    if kind == "power":
        ko = won and cls == "ko"
        if not me.kd and not ko:
            return "no", f"{s} scored no knockdown and no knockout"
        text = f"{s} scored {_plural(me.kd, 'knockdown')}" + (" and won by KO/TKO" if ko else "")
        return "yes", text
    if kind == "leg kicks":
        held = me.leg > them.leg and me.leg >= 5
        return ("yes" if held else "no"), f"{s} landed {_plural(me.leg, 'leg strike')} to {o}'s {them.leg}"
    if kind == "late rounds":
        late = _late(fight, me_is_a)
        if late is None:
            return "untested", "the fight did not reach round four"
        lm, lt = late
        held = lm.sig > lt.sig
        return ("yes" if held else "no"), f"after round three, {s} landed {_plural(lm.sig, 'significant strike')} to {o}'s {lt.sig}"
    return None


def _arguments(called: Called, fight: Fight, a: str, b: str) -> list[str]:
    winner = a if fight.result == "W" else b if fight.result == "L" else None
    totals = fight.totals()
    held, failed, untested, personal = [], [], [], []
    main_verdict = None
    # A comparison both fighters were given (each one's striking) is one fact:
    # said once, from the side it held up for.
    shared = {"striking", "damage absorbed", "reach", "leg kicks"}
    sides_of = {}
    for arg in called.arguments:
        sides_of.setdefault(arg.get("kind"), set()).add(key(arg.get("side", "")))
    said: set[str] = set()
    for arg in called.arguments:
        kind, side = arg.get("kind", ""), arg.get("side", "")
        if key(side) not in (key(a), key(b)):
            continue
        me_is_a = key(side) == key(a)
        opp = b if me_is_a else a
        me, them = totals if me_is_a else totals[::-1]
        possessive = f"{_short_name(side, opp)}'s {kind}"
        if kind in NOT_IN_THE_CAGE:
            personal.append((possessive, winner is not None and key(side) == key(winner)))
            continue
        checked = _check(kind, side, opp, me, them, fight, me_is_a, winner is not None and key(side) == key(winner))
        if checked is None:
            continue
        verdict, shown = checked
        if key(side) == key(called.pick) and kind == called.main:
            main_verdict = verdict
        if kind in shared and len(sides_of.get(kind, ())) == 2:
            if kind in said:
                continue
            if verdict != "yes":
                theirs = _check(kind, opp, side, them, me, fight, not me_is_a, False)
                if theirs and theirs[0] == "yes":
                    continue  # the side it held up for says it
            said.add(kind)
            if verdict == "yes":
                held.append(f"{possessive} held up and {_short_name(opp, side)}'s did not: {shown}.")
            else:
                failed.append(f"neither fighter's {kind} held up: {shown}.")
            continue
        if verdict == "yes":
            held.append(f"{possessive} held up: {shown}.")
        elif verdict == "no":
            failed.append(f"{possessive} did not hold up: {shown}.")
        else:
            untested.append(f"{possessive} was not tested: {shown}.")
    out = [s[0].upper() + s[1:] for s in held + failed + untested]
    if personal:
        on_win = [p for p, w in personal if w]
        on_loss = [p for p, w in personal if not w]
        bits = []
        if on_win and winner:
            bits.append(f"{_list(on_win)} {'was' if len(on_win) == 1 else 'were'} on the winning side")
        if on_loss and winner:
            bits.append(f"{_list(on_loss)} on the losing side")
        if bits:
            out.append(
                "Age, form and precedent are about who the fighters are, which one fight cannot show right or "
                f"wrong: {'; '.join(bits)}."
            )
    if called.main and main_verdict in ("yes", "no"):
        main = f"{_short_name(called.pick, b if key(called.pick) == key(a) else a)}'s {called.main}"
        out.append(f"The main reason for the pick, {main}, {'held up' if main_verdict == 'yes' else 'did not hold up'}.")
    if winner and key(called.pick) != key(winner):
        kinds = [
            arg["kind"] for arg in called.arguments
            if key(arg.get("side", "")) == key(winner) and arg.get("kind") not in NOT_IN_THE_CAGE
            and any(h.lower().startswith(f"{_short_name(winner, a if winner == b else b)}'s {arg['kind']} held up".lower()) for h in held)
        ]
        if kinds:
            out.append(f"The case for {_short_name(winner, a if winner == b else b)} held up on {_list(kinds)}.")
    return out


def _standing(records: Records, fight: Fight, a: str, b: str) -> list[str]:
    out = []
    lines = []
    for name in (a, b):
        history = [f for f in records.fights.get(key(name), []) if f.on and fight.on and f.on <= fight.on]
        wins = sum(f.result == "W" for f in history)
        losses = sum(f.result == "L" for f in history)
        lines.append(f"{name} {wins}-{losses}")
    out.append("UFC records now: " + " and ".join(lines) + ".")
    for name in (a, b):
        history = [f for f in records.fights.get(key(name), []) if f.on and fight.on and f.on <= fight.on]
        before, this = history[:-1], history[-1] if history else None
        if this is None:
            continue
        if this.result == "L" and before and not any(f.result == "L" for f in before):
            out.append(f"It was {name}'s first UFC loss, after {_plural(len(before), 'UFC fight')} without one.")
        if this.result == "W":
            streak = 0
            for f in reversed(history):
                if f.result != "W":
                    break
                streak += 1
            if streak >= 3:
                out.append(f"{name} has won {NUMBER_WORDS.get(streak, streak)} UFC fights in a row.")
        if fight.end_round >= 4 and before and not any(f.end_round >= 4 for f in before):
            out.append(f"It was the first time {name} had fought past round three in the UFC.")
    if fight.title_fight and fight.result in ("W", "L"):
        out.append(f"It was a title fight, and {a if fight.result == 'W' else b} leaves with the belt.")
    return out


# -- the section --------------------------------------------------------------


def write(called: Called, fight: Fight, records: Records, a: str, b: str) -> str:
    """The section added under a breakdown once its fight is in the data. ``fight`` is from ``a``'s side."""
    first = [_result_sentence(fight, a, b)] + _pick_sentences(called, fight, a, b)
    rounds = [_round_line(r, a, b, i == len(fight.rounds) - 1, fight) for i, r in enumerate(fight.rounds)]
    paragraphs = [" ".join(first), "\n".join(rounds)]
    count = _strike_count(fight, a, b)
    if count:
        paragraphs.append(" ".join(count))
    checked = _arguments(called, fight, a, b)
    if checked:
        paragraphs.append(" ".join(checked))
    paragraphs.append(" ".join(_standing(records, fight, a, b)))
    return "**After the fight**\n" + "\n\n".join(paragraphs)
