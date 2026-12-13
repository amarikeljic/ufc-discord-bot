"""The model's prediction ledger, and the ratings boards as last published."""

from __future__ import annotations

from datetime import UTC, date, datetime

from ..records import PredictionRecord, RankedState
from .base import StoreBase
from .rows import _parse_date, _parse_dt, _prediction_from_row


class PredictionStore(StoreBase):
    async def upsert_predictions(self, records: list[PredictionRecord]) -> None:
        """Write a card's picks in one go. Never touches a row already graded.

        A card is a dozen fights and this runs for every upcoming card on every
        pass, so they go in one transaction rather than a dozen: committing each
        row separately means a dozen flushes to disk for one board refresh.
        """
        if not records:
            return
        now = datetime.now(UTC).isoformat()
        await self.db.executemany(
            """
            INSERT INTO predictions (
                espn_event_id, bout_id, event_name, event_start,
                athlete_a, name_a, athlete_b, name_b, prob_a, weight_class, position,
                odds_a, odds_b, method, technique, method_prob, detail_json, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(espn_event_id, bout_id) DO UPDATE SET
                event_name   = excluded.event_name,
                event_start  = excluded.event_start,
                athlete_a    = excluded.athlete_a,
                name_a       = excluded.name_a,
                athlete_b    = excluded.athlete_b,
                name_b       = excluded.name_b,
                prob_a       = excluded.prob_a,
                weight_class = excluded.weight_class,
                position     = excluded.position,
                -- A line that disappears for a moment keeps its last known value.
                odds_a       = COALESCE(excluded.odds_a, predictions.odds_a),
                odds_b       = COALESCE(excluded.odds_b, predictions.odds_b),
                method       = excluded.method,
                technique    = excluded.technique,
                method_prob  = excluded.method_prob,
                detail_json  = excluded.detail_json,
                updated_at   = excluded.updated_at
            WHERE predictions.graded_at IS NULL
            """,
            [
                (
                    record.espn_event_id,
                    record.bout_id,
                    record.event_name,
                    record.event_start.isoformat(),
                    record.athlete_a,
                    record.name_a,
                    record.athlete_b,
                    record.name_b,
                    record.prob_a,
                    record.weight_class,
                    record.position,
                    record.odds_a,
                    record.odds_b,
                    record.method,
                    record.technique,
                    record.method_prob,
                    record.detail_json,
                    now,
                )
                for record in records
            ],
        )
        await self.db.commit()

    async def delete_predictions(self, espn_event_id: str, bout_ids: list[str]) -> None:
        """Drop picks for bouts that are no longer the fight they described."""
        if not bout_ids:
            return
        await self.db.executemany(
            "DELETE FROM predictions WHERE espn_event_id = ? AND bout_id = ? AND graded_at IS NULL",
            [(espn_event_id, bout_id) for bout_id in bout_ids],
        )
        await self.db.commit()

    async def predictions_for_event(self, espn_event_id: str) -> list[PredictionRecord]:
        async with self.db.execute(
            "SELECT * FROM predictions WHERE espn_event_id = ? ORDER BY position, rowid",
            (espn_event_id,),
        ) as cursor:
            rows = await cursor.fetchall()
        return [_prediction_from_row(row) for row in rows]

    async def prediction_for_bout(self, bout_id: str) -> PredictionRecord | None:
        async with self.db.execute("SELECT * FROM predictions WHERE bout_id = ?", (bout_id,)) as cursor:
            row = await cursor.fetchone()
        return _prediction_from_row(row) if row else None

    async def events_awaiting_grading(self, before: datetime) -> list[tuple[str, str, datetime]]:
        """(event id, name, start) for cards that started before ``before`` and have ungraded picks."""
        async with self.db.execute(
            """
            SELECT espn_event_id, MIN(event_name) AS event_name, MIN(event_start) AS event_start
            FROM predictions
            WHERE graded_at IS NULL AND event_start < ?
            GROUP BY espn_event_id
            ORDER BY event_start
            """,
            (before.isoformat(),),
        ) as cursor:
            rows = await cursor.fetchall()
        return [(r["espn_event_id"], r["event_name"], _parse_dt(r["event_start"])) for r in rows]

    async def grade_prediction(
        self,
        espn_event_id: str,
        bout_id: str,
        winner_athlete: str | None,
        correct: bool | None,
        *,
        result_method: str | None = None,
        result_technique: str | None = None,
        result_round: int | None = None,
        result_time: str | None = None,
        method_correct: bool | None = None,
        technique_correct: bool | None = None,
    ) -> None:
        await self.db.execute(
            """
            UPDATE predictions
            SET winner_athlete = ?, correct = ?, graded_at = ?,
                result_method = ?, result_technique = ?, result_round = ?, result_time = ?,
                method_correct = ?, technique_correct = ?
            WHERE espn_event_id = ? AND bout_id = ?
            """,
            (
                winner_athlete,
                None if correct is None else int(correct),
                datetime.now(UTC).isoformat(),
                result_method,
                result_technique,
                result_round,
                result_time,
                None if method_correct is None else int(method_correct),
                None if technique_correct is None else int(technique_correct),
                espn_event_id,
                bout_id,
            ),
        )
        await self.db.commit()

    async def graded_predictions(self, since: date | None = None) -> list[PredictionRecord]:
        """Every graded pick from ``since`` onward, oldest card first."""
        query = "SELECT * FROM predictions WHERE graded_at IS NOT NULL"
        params: tuple = ()
        if since is not None:
            query += " AND event_start >= ?"
            params = (datetime(since.year, since.month, since.day, tzinfo=UTC).isoformat(),)
        query += " ORDER BY event_start, espn_event_id, position, rowid"
        async with self.db.execute(query, params) as cursor:
            rows = await cursor.fetchall()
        return [_prediction_from_row(row) for row in rows]

    async def events_with_ungraded_predictions(self) -> set[str]:
        """Cards with at least one pick still waiting for a result."""
        async with self.db.execute(
            "SELECT DISTINCT espn_event_id FROM predictions WHERE graded_at IS NULL"
        ) as cursor:
            return {row["espn_event_id"] for row in await cursor.fetchall()}

    async def ranking_state(self, division: str, version: int = 0) -> dict[str, RankedState]:
        """Who was on this board last time, by fighter key.

        Where the board was last written by a different version of the ratings,
        the places come back and the ratings do not. A rebuild moves every rating,
        so comparing them across a version is comparing two different measures --
        but who stood where is the same question whoever rated them.

        Dropping the board entirely was the first answer and it is worse: the
        first pass after a deploy would then announce nothing at all, and if that
        deploy lands on a fight weekend it swallows the card. Handing the ratings
        over as missing keeps every fighter who actually fought, and silences only
        the bystanders, whose moves are the ones that cannot be told from the
        rebuild.
        """
        async with self.db.execute(
            "SELECT fighter, rank, rating, last_fight, raw, version FROM ranking_state "
            "WHERE division = ?",
            (division,),
        ) as cursor:
            rows = await cursor.fetchall()
        return {
            row["fighter"]: RankedState(
                row["fighter"],
                row["rank"],
                row["rating"],
                _parse_date(row["last_fight"]),
                # A rating from another version is not comparable with this one,
                # so it is handed over as missing. The board itself still is:
                # who was where is the same question whatever rated them.
                row["raw"] if row["version"] == version else None,
            )
            for row in rows
        }

    async def save_ranking_state(
        self, division: str, entries: list[RankedState], version: int = 0
    ) -> None:
        await self.db.execute("DELETE FROM ranking_state WHERE division = ?", (division,))
        await self.db.executemany(
            """
            INSERT INTO ranking_state (division, fighter, rank, rating, last_fight, raw, version)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    division,
                    e.fighter,
                    e.rank,
                    e.rating,
                    e.last_fight.isoformat() if e.last_fight else None,
                    e.raw,
                    version,
                )
                for e in entries
            ],
        )
        await self.db.commit()
