"""Laying the outline out as a written breakdown.

Every sentence here is written by the code. A language model wrote the prose
in earlier versions, and every one of its mistakes was a fact restated wrongly
or a reason it made up: a comparison inverted, a stat handed to the other
fighter, "lost by KO" of a decision, youth that "gives speed and agility".
Confined to one interpretive sentence per argument and checked by rules, it
still got about one in ten wrong. So the sentence that says what an argument
means is a fixed one per kind of argument (``outline.MEANINGS``), true whenever
that argument fires, followed by how often fighters with that edge have won.

The text is a pure function of the outline: the same data always gives the
same breakdown. Each sentence carries a stable key (``pick.grappling.e1``), and
a breakdown is saved with them, so checking a saved one against newer data can
say exactly which facts moved, appeared or went.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .outline import NUMBER_WORDS, Argument, Outline, a_share, article


@dataclass(slots=True)
class Fact:
    key: str
    """Stable across rebuilds of the outline, such as ``pick.grappling.e1``."""
    text: str


@dataclass(slots=True)
class SectionPlan:
    name: str
    label: str
    prefix: str
    """The start of every key in the section, such as ``pick.``."""
    paragraphs: list[list[Fact]]
    lines: bool = False
    """One fact per line (the projection), rather than paragraphs."""

    @property
    def facts(self) -> list[Fact]:
        return [f for p in self.paragraphs for f in p]


@dataclass(slots=True)
class Composed:
    text: str
    facts: dict[str, str]
    """Every sentence by key, in order, for the next check to compare against."""
    changes: list[str] = field(default_factory=list)
    """For a refresh: what moved since the saved version, section by section."""


def _numbers(text: str) -> set[str]:
    return set(re.findall(r"\d+(?:[.:]\d+)?%?", text))


def _distinctive(text: str) -> set[str]:
    """Numbers that identify a fact: rates, shares, times, anything past nine."""
    return {n for n in _numbers(text) if any(c in n for c in ".:%") or len(n) > 1}


def _argument(role: str, arg: Argument, limit: int = 3, meaning: bool = True) -> list[Fact]:
    facts = []
    evidence = arg.evidence[:limit]
    covered = set().union(*(_numbers(e) for e in evidence)) if evidence else set()
    # A claim whose numbers all reappear in its evidence would say them twice
    # ("five years younger", then both ages). A claim with no numbers at all
    # is the point the evidence makes, and stays.
    distinctive = _distinctive(arg.claim)
    if not _numbers(arg.claim) or (distinctive and not distinctive <= covered):
        facts.append(Fact(f"{role}.{arg.kind}.claim", arg.claim))
    facts += [Fact(f"{role}.{arg.kind}.e{i}", e) for i, e in enumerate(evidence)]
    if meaning and arg.meaning:
        facts.append(Fact(f"{role}.{arg.kind}.meaning", arg.meaning))
    return facts


RESULT_WORDS = {"W": "a win", "L": "a loss", "D": "a draw", "NC": "a no contest"}


def _record_sentence(f) -> str:
    wins = sum(x.result == "W" for x in f.fights)
    losses = sum(x.result == "L" for x in f.fights)
    bits = [f"is {wins}-{losses} in the UFC"]
    if f.age is not None:
        bits.append(f"is {f.age:.0f} years old")
    if f.profile and f.profile.reach:
        bits.append(f"has {article(f'{f.profile.reach:.0f}-inch')} reach")
    text = f"{f.name} " + (bits[0] if len(bits) == 1 else ", ".join(bits[:-1]) + " and " + bits[-1])
    if f.fights:
        last = f.fights[-5:]
        if len(last) == 1:
            text += f"; {f.his} only UFC result is {RESULT_WORDS.get(last[0].result, last[0].result)}"
        else:
            count = NUMBER_WORDS.get(len(last), len(last))
            text += f"; {f.his} last {count} results, oldest first, are " + "-".join(x.result for x in last)
    return text + "."


def plan_sections(o: Outline, *, scheduled_rounds: int, division: str | None) -> list[SectionPlan]:
    pick, other = o.pick_side, o.other
    where = f" at {division}" if division else ""

    intro = [
        Fact("overview.bout", f"{other.name} and {pick.name} are scheduled for {scheduled_rounds} rounds{where}."),
        Fact("overview.record.pick", _record_sentence(pick)),
        Fact("overview.record.other", _record_sentence(other)),
    ]
    meetings = [Fact(f"overview.meeting.{i}", line) for i, line in enumerate(o.meetings)]
    verdict = [Fact("overview.pick", f"The pick is {o.pick}.")]
    if o.model_line:
        verdict.append(Fact("overview.model", o.model_line))
    if o.reason:
        verdict.append(Fact("overview.reason", o.reason))
    overview = [p for p in (intro, meetings, verdict) if p]

    case_other = [_argument("other", a) for a in o.for_other] or [
        [Fact("other.none", f"The numbers give {other.name} no clear statistical edge.")]
    ]
    case_pick = [_argument("pick", a) for a in o.for_pick] or [
        [Fact("pick.none", f"No single matchup number stands out for {pick.name}.")]
    ]

    path: list[Fact] = []
    if o.path is not None:
        line = f"{other.name}'s most likely way to win is by {o.path.method}"
        if o.path.chance is not None:
            line += f": the model gives {other.name} {a_share(o.path.chance)} chance of winning that way"
        path.append(Fact("path.method", line + "."))
        if o.path.support is not None and o.path.support not in o.for_other:
            path += _argument("path", o.path.support, limit=2, meaning=False)
        if o.path.meaning:
            path.append(Fact("path.meaning", o.path.meaning))
    else:
        path.append(Fact("path.none", f"{other.name} needs a finish before {pick.name}'s edges apply."))

    return [
        SectionPlan("overview", "**Overview**", "overview.", overview),
        SectionPlan("case_other", f"**Case for {other.name}**", "other.", case_other),
        SectionPlan("case_pick", f"**Case for {pick.name}**", "pick.", case_pick),
        SectionPlan("path", f"**How {other.name} wins**", "path.", [path]),
        SectionPlan("projection", "**Projection**", "projection.", [_projection_facts(o)], lines=True),
    ]


def _projection_facts(o: Outline) -> list[Fact]:
    """The round-by-round lines, with identical rounds run together."""
    tail: list[Fact] = []
    runs: list[tuple[int, int, str]] = []
    for line in o.rounds:
        match = re.match(r"Round (\d+): (.*)", line)
        if not match:
            tail.append(Fact("projection.result", line.replace("Result: ", "Projected result: ")))
            continue
        n, text = int(match.group(1)), match.group(2)
        if runs and runs[-1][2] == text and runs[-1][1] == n - 1:
            runs[-1] = (runs[-1][0], n, text)
        else:
            runs.append((n, n, text))
    lines = [
        Fact(
            f"projection.r{lo}",
            f"Round {lo}: {text}" if lo == hi else f"Rounds {lo}-{hi}: {text.replace('wins the round', 'wins each round')}",
        )
        for lo, hi, text in runs
    ]
    return lines + tail


def write(o: Outline, *, scheduled_rounds: int, division: str | None) -> Composed:
    plans = plan_sections(o, scheduled_rounds=scheduled_rounds, division=division)
    parts = []
    for plan in plans:
        if plan.lines:
            body = "\n".join(f.text for f in plan.facts)
        else:
            body = "\n\n".join(" ".join(f.text for f in p) for p in plan.paragraphs)
        parts.append(f"{plan.label}\n{body}")
    parts.append(f"Pick: {o.pick}")
    return Composed("\n\n".join(parts), {f.key: f.text for p in plans for f in p.facts})


def refresh(saved: dict[str, str], o: Outline, *, scheduled_rounds: int, division: str | None) -> Composed:
    """The breakdown as today's data writes it, and what changed from ``saved``."""
    composed = write(o, scheduled_rounds=scheduled_rounds, division=division)
    for plan in plan_sections(o, scheduled_rounds=scheduled_rounds, division=division):
        keys = [f.key for f in plan.facts]
        updated = sum(1 for k in keys if k in saved and saved[k] != composed.facts[k])
        added = sum(1 for k in keys if k not in saved)
        removed = sum(1 for k in saved if k.startswith(plan.prefix) and k not in composed.facts)
        bits = [f"{n} {word}" for n, word in ((updated, "updated"), (added, "added"), (removed, "removed")) if n]
        if bits:
            n = updated + added + removed
            composed.changes.append(
                f"{plan.label.strip('*')}: {', '.join(bits)} {'sentence' if n == 1 else 'sentences'}."
            )
    return composed
