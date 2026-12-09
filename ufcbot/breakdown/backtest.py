"""Do the matchup arguments pick winners, on fights they could not have seen?

The arguments in ``outline.py`` were written while reading particular fights,
and a rule written with one fight in mind can be a rule that only fits that
fight. This asks every UFC fight since a start date, each with both careers
cut off the day before it: which side do the arguments favour, and did that
side win? It also scores each kind of argument on its own -- when it fires for
a fighter, how often does that fighter win -- which is what the weights should
answer to.

    python -m ufcbot.breakdown.backtest --since 2023-01-01
"""

from __future__ import annotations

import argparse
import math
from collections import defaultdict
from datetime import date
from pathlib import Path

from . import dossier, outline, record

MIN_PRIOR = 3
"""UFC fights with round stats each side needs, or there is nothing to argue from."""


def run(directory: Path, since: date, *, until: date | None = None, factors: dict | None = None) -> dict:
    everything = record.load(directory, [], everyone=True)
    by_date: dict[date, list[tuple[str, record.Fight]]] = defaultdict(list)
    seen: set[tuple] = set()
    for k, history in everything.fights.items():
        for f in history:
            if not f.on or f.on < since or (until and f.on > until) or f.result not in ("W", "L"):
                continue
            pair = (f.on, *sorted((k, record.key(f.opponent))))
            if pair in seen:
                continue
            seen.add(pair)
            by_date[f.on].append((k, f))

    total = correct = 0
    margins: list[tuple[float, bool]] = []
    kinds: dict[str, list[int]] = defaultdict(lambda: [0, 0])  # fired, won
    for day in sorted(by_date):
        before = everything.as_of(day)
        for k, f in by_date[day]:
            other = record.key(f.opponent)
            prior_a = [x for x in before.fights.get(k, []) if x.rounds]
            prior_b = [x for x in before.fights.get(other, []) if x.rounds]
            if len(prior_a) < MIN_PRIOR or len(prior_b) < MIN_PRIOR:
                continue
            name_a = everything.profiles[k].name if k in everything.profiles else k
            m = dossier.build(
                name_a, f.opponent, before,
                scheduled_rounds=f.scheduled_rounds,
                division=dossier.division_of(f.weight_class),
                today=day,
            )
            found = [a for a in outline.arguments(m, before, factors) if a.weight > 0]
            a_won = f.result == "W"
            for arg in found:
                fired = kinds[arg.kind]
                fired[0] += 1
                fired[1] += (arg.side is m.a) == a_won
            wa = sum(a.weight for a in found if a.side is m.a)
            wb = sum(a.weight for a in found if a.side is m.b)
            if wa == wb:
                continue
            total += 1
            hit = (wa > wb) == a_won
            correct += hit
            margins.append((abs(wa - wb), hit))
    return {"fights": total, "correct": correct, "margins": margins, "kinds": dict(kinds)}


def _interval(won: int, n: int) -> str:
    """A 95% interval, so a 60% on twenty fights is not read as an edge."""
    if not n:
        return "n/a"
    p = won / n
    half = 1.96 * math.sqrt(p * (1 - p) / n)
    return f"{p:.1%} ± {half:.1%}"


def report(result: dict) -> str:
    lines = [
        f"Fights scored: {result['fights']}",
        f"Argument weight picked the winner: {_interval(result['correct'], result['fights'])}",
        "",
        "By margin between the two sides' total weight:",
    ]
    margins = sorted(result["margins"])
    for lo, hi in ((0, 0.25), (0.25, 0.5), (0.5, 1.0), (1.0, 99)):
        bucket = [hit for m, hit in margins if lo <= m < hi]
        lines.append(f"  {lo:>4}-{hi:<4} {len(bucket):5d} fights  {_interval(sum(bucket), len(bucket))}")
    lines += ["", "Each argument kind: when it fires for a fighter, that fighter's win rate:"]
    for kind, (fired, won) in sorted(result["kinds"].items(), key=lambda kv: -kv[1][0]):
        lines.append(f"  {kind:16s} {fired:5d}  {_interval(won, fired)}")
    return "\n".join(lines)


def fit(result: dict, *, prior: int = 60) -> dict[str, float]:
    """A factor per kind from its win rate, shrunk towards a coin flip.

    ``prior`` coin-flip fights are added to every kind, so a kind that fired
    thirty times cannot claim an edge thirty fights could give by luck. The
    factor is the log-odds of the shrunk rate over the log-odds of 60%: a kind
    as good as 60% counts 1.0, one no better than half counts nothing."""
    out = {}
    ref = math.log(0.6 / 0.4)
    for kind, (fired, won) in result["kinds"].items():
        p = (won + prior * 0.5) / (fired + prior)
        out[kind] = round(max(0.0, math.log(p / (1 - p))) / ref, 2)
    return out


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", default="data")
    parser.add_argument("--since", default="2023-01-01")
    parser.add_argument("--until")
    parser.add_argument("--raw", action="store_true", help="Every kind at full weight, as before fitting")
    parser.add_argument("--fit", action="store_true", help="Print fitted factors for the period")
    args = parser.parse_args()
    result = run(
        Path(args.data),
        date.fromisoformat(args.since),
        until=date.fromisoformat(args.until) if args.until else None,
        factors={} if (args.raw or args.fit) else None,
    )
    print(report(result))
    if args.fit:
        print("\nKIND_FACTOR = " + repr(dict(sorted(fit(result).items()))))


if __name__ == "__main__":
    main()
