"""Build one breakdown from the command line, without saving it.

    python -m ufcbot.breakdown "Fighter One" "Fighter Two" --rounds 5 \\
        --division lightweight [--facts-only | --outline-only]
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
from pathlib import Path

from . import compose, dossier, outline, record


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("fighter_a")
    parser.add_argument("fighter_b")
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--division")
    parser.add_argument("--title", action="store_true")
    parser.add_argument("--odds", help="American odds for A,B, e.g. -150,+120")
    parser.add_argument("--data", default=os.getenv("DATA_DIR", "data"))
    parser.add_argument("--models", default=os.getenv("MODEL_DIR", "data/models"))
    parser.add_argument("--facts-only", action="store_true")
    parser.add_argument("--outline-only", action="store_true")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s")

    prediction = evaluation = None
    try:
        from ..stats.service import StatsService

        stats = StatsService(Path(args.data), Path(args.models))
        await stats.start()
        prediction = stats.predict(
            args.fighter_a, args.fighter_b, title_fight=args.title, scheduled_rounds=args.rounds
        )
        evaluation = stats.model.evaluation if stats.model else None
    except Exception as exc:  # the facts stand without the model
        logging.warning("No model prediction: %r", exc)

    odds = tuple(int(x) for x in args.odds.split(",")) if args.odds else None
    records = record.load(Path(args.data), [args.fighter_a, args.fighter_b])
    matchup = dossier.build(
        args.fighter_a,
        args.fighter_b,
        records,
        scheduled_rounds=args.rounds,
        division=args.division,
        prediction=prediction,
        odds=odds,
    )
    if args.facts_only:
        print(dossier.render(matchup))
        return
    plan = outline.build(matchup, records, prediction, evaluation)
    if args.outline_only:
        print(outline.render(plan))
        return
    print(compose.write(plan, scheduled_rounds=args.rounds, division=args.division).text)


if __name__ == "__main__":
    asyncio.run(main())
