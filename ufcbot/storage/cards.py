"""Each card's line-up as last seen, and the short-notice swaps found on it."""

from __future__ import annotations

import json
from datetime import UTC, datetime

from ..records import CardBout, ShortNotice
from .base import StoreBase


class CardStore(StoreBase):
    async def card_bouts(self, espn_event_id: str) -> dict[str, CardBout]:
        """The fights last recorded for a card, by bout id. Empty when never seen."""
        async with self.db.execute(
            "SELECT bout_id, fighters_json, weight_class FROM card_bouts WHERE espn_event_id = ?",
            (espn_event_id,),
        ) as cursor:
            rows = await cursor.fetchall()
        bouts: dict[str, CardBout] = {}
        for row in rows:
            try:
                fighters = tuple((str(a), str(n)) for a, n in json.loads(row["fighters_json"]))
            except (TypeError, ValueError):
                continue
            bouts[row["bout_id"]] = CardBout(row["bout_id"], fighters, row["weight_class"])
        return bouts

    async def save_card_bouts(self, espn_event_id: str, bouts: list[CardBout]) -> None:
        """Replace what is on record for a card with what is on it now."""
        now = datetime.now(UTC).isoformat()
        await self.db.execute("DELETE FROM card_bouts WHERE espn_event_id = ?", (espn_event_id,))
        await self.db.executemany(
            """
            INSERT INTO card_bouts (espn_event_id, bout_id, fighters_json, weight_class, seen_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            [
                (espn_event_id, bout.bout_id, json.dumps([list(f) for f in bout.fighters]), bout.weight_class, now)
                for bout in bouts
            ],
        )
        await self.db.commit()

    async def prune_card_bouts(self, before: datetime) -> int:
        """Forget cards nothing has refreshed since ``before``; they have happened."""
        cursor = await self.db.execute("DELETE FROM card_bouts WHERE seen_at < ?", (before.isoformat(),))
        await self.db.commit()
        return cursor.rowcount

    async def record_short_notice(self, rows: list[ShortNotice]) -> None:
        """Remember replacements. A fighter already recorded for a bout is left alone,
        so the first sighting is the one kept and re-reading a card changes nothing."""
        await self.db.executemany(
            """
            INSERT OR IGNORE INTO short_notice
                (espn_event_id, bout_id, arrived, departed, opponent, weight_class,
                 event_start, noticed_at, days_notice)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    row.espn_event_id, row.bout_id, row.arrived, row.departed, row.opponent,
                    row.weight_class, row.event_start.isoformat(), row.noticed_at.isoformat(),
                    row.days_notice,
                )
                for row in rows
            ],
        )
        await self.db.commit()

    async def short_notice_for(self, espn_event_id: str) -> list[ShortNotice]:
        """Replacements recorded on one card, least notice first."""
        async with self.db.execute(
            "SELECT * FROM short_notice WHERE espn_event_id = ? ORDER BY days_notice, bout_id",
            (espn_event_id,),
        ) as cursor:
            rows = await cursor.fetchall()
        return [
            ShortNotice(
                espn_event_id=row["espn_event_id"],
                bout_id=row["bout_id"],
                arrived=row["arrived"],
                departed=row["departed"],
                opponent=row["opponent"],
                weight_class=row["weight_class"],
                event_start=datetime.fromisoformat(row["event_start"]),
                noticed_at=datetime.fromisoformat(row["noticed_at"]),
                days_notice=row["days_notice"],
            )
            for row in rows
        ]
