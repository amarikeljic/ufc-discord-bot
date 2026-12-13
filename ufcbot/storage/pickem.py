"""Pick'em: members' picks, grading, voids and the standings read from them."""

from __future__ import annotations

import json
from datetime import UTC, datetime

from ..records import (
    PickemBout,
    PickemCard,
    PickemRecord,
    PickemStanding,
    PickemSummary,
    PickemVoid,
)
from .base import StoreBase
from .rows import _parse_dt, _pickem_from_row


class PickemStore(StoreBase):
    async def save_pickem_pick(self, pick: PickemRecord) -> None:
        """Create or change a member's pick. A graded pick never changes."""
        await self.db.execute(
            """
            INSERT INTO pickem_picks (
                guild_id, user_id, espn_event_id, bout_id, event_name, event_start,
                athlete_id, athlete_name, opponent_id, opponent_name, odds, points_if_right,
                locks_at, picked_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(guild_id, user_id, bout_id) DO UPDATE SET
                event_name      = excluded.event_name,
                event_start     = excluded.event_start,
                athlete_id      = excluded.athlete_id,
                athlete_name    = excluded.athlete_name,
                opponent_id     = excluded.opponent_id,
                opponent_name   = excluded.opponent_name,
                odds            = excluded.odds,
                points_if_right = excluded.points_if_right,
                locks_at        = excluded.locks_at,
                picked_at       = excluded.picked_at
            WHERE pickem_picks.graded_at IS NULL
            """,
            (
                pick.guild_id,
                pick.user_id,
                pick.espn_event_id,
                pick.bout_id,
                pick.event_name,
                pick.event_start.isoformat(),
                pick.athlete_id,
                pick.athlete_name,
                pick.opponent_id,
                pick.opponent_name,
                pick.odds,
                pick.points_if_right,
                pick.locks_at.isoformat(),
                pick.picked_at.isoformat(),
            ),
        )
        await self.db.commit()

    async def pickem_user_picks(self, guild_id: int, user_id: int, espn_event_id: str) -> list[PickemRecord]:
        async with self.db.execute(
            """
            SELECT * FROM pickem_picks
            WHERE guild_id = ? AND user_id = ? AND espn_event_id = ?
            ORDER BY locks_at DESC, rowid
            """,
            (guild_id, user_id, espn_event_id),
        ) as cursor:
            rows = await cursor.fetchall()
        return [_pickem_from_row(row) for row in rows]

    async def pickem_card_picks(self, guild_id: int, espn_event_id: str) -> list[PickemRecord]:
        """Every member's picks for one card, in the order the fights are fought."""
        async with self.db.execute(
            """
            SELECT * FROM pickem_picks
            WHERE guild_id = ? AND espn_event_id = ?
            ORDER BY locks_at DESC, bout_id, user_id
            """,
            (guild_id, espn_event_id),
        ) as cursor:
            rows = await cursor.fetchall()
        return [_pickem_from_row(row) for row in rows]

    async def pickem_counts(self, guild_id: int, espn_event_id: str) -> dict[str, dict[str, int]]:
        """Bout id -> fighter id -> number of members who picked them.

        Void picks are left out. They are picks on a fighter who was replaced, and
        counting them would show a share of the room behind someone who is not in
        the fight.
        """
        async with self.db.execute(
            """
            SELECT bout_id, athlete_id, COUNT(*) AS n FROM pickem_picks
            WHERE guild_id = ? AND espn_event_id = ? AND (result IS NULL OR result != 'void')
            GROUP BY bout_id, athlete_id
            """,
            (guild_id, espn_event_id),
        ) as cursor:
            rows = await cursor.fetchall()
        counts: dict[str, dict[str, int]] = {}
        for row in rows:
            counts.setdefault(row["bout_id"], {})[row["athlete_id"]] = row["n"]
        return counts

    async def pickem_player_count(self, guild_id: int, espn_event_id: str) -> int:
        async with self.db.execute(
            "SELECT COUNT(DISTINCT user_id) AS n FROM pickem_picks WHERE guild_id = ? AND espn_event_id = ?",
            (guild_id, espn_event_id),
        ) as cursor:
            row = await cursor.fetchone()
        return row["n"]

    async def pickem_events_awaiting_grading(self, now: datetime) -> list[str]:
        """Cards with ungraded picks on bouts that have already locked."""
        async with self.db.execute(
            "SELECT DISTINCT espn_event_id FROM pickem_picks WHERE graded_at IS NULL AND locks_at < ?",
            (now.isoformat(),),
        ) as cursor:
            rows = await cursor.fetchall()
        return [row["espn_event_id"] for row in rows]

    async def pickem_ungraded_bouts(self, espn_event_id: str) -> list[tuple[str, datetime]]:
        async with self.db.execute(
            """
            SELECT bout_id, MIN(locks_at) AS locks_at FROM pickem_picks
            WHERE espn_event_id = ? AND graded_at IS NULL
            GROUP BY bout_id
            """,
            (espn_event_id,),
        ) as cursor:
            rows = await cursor.fetchall()
        return [(row["bout_id"], _parse_dt(row["locks_at"])) for row in rows]

    async def void_pickem_picks(self, bout_id: str, *, fighters: set[str] | None = None) -> int:
        """Void ungraded picks on a bout, so they score nothing and stop pending.

        With ``fighters``, only picks on someone no longer in the bout are voided,
        which is a replacement. Without it every pick on the bout is, which is a
        fight coming off the card.
        """
        clause = ""
        params: list = [datetime.now(UTC).isoformat(), bout_id]
        if fighters:
            clause = f" AND athlete_id NOT IN ({','.join('?' * len(fighters))})"
            params += sorted(fighters)
        cursor = await self.db.execute(
            "UPDATE pickem_picks SET result = 'void', points = 0, graded_at = ? "
            f"WHERE bout_id = ? AND graded_at IS NULL{clause}",
            params,
        )
        await self.db.commit()
        return cursor.rowcount

    async def grade_pickem_bout(
        self,
        bout_id: str,
        winner_athlete: str | None,
        *,
        loss_points: int,
        fighters: set[str] | None = None,
    ) -> int:
        """Score every pick on a bout. No winner, or a winner nobody picked against, is void.

        ``fighters`` is who actually fought. A pick on someone who was replaced
        before the bell is void too: that fight never happened, so it can be
        neither right nor wrong.
        """
        graded = await self.void_pickem_picks(bout_id, fighters=fighters) if fighters else 0

        cursor = await self.db.execute(
            """
            UPDATE pickem_picks SET
                result = CASE
                    WHEN :winner IS NULL THEN 'void'
                    WHEN athlete_id = :winner THEN 'win'
                    WHEN opponent_id = :winner THEN 'loss'
                    ELSE 'void'
                END,
                points = CASE
                    WHEN :winner IS NULL THEN 0
                    WHEN athlete_id = :winner THEN points_if_right
                    WHEN opponent_id = :winner THEN :loss
                    ELSE 0
                END,
                graded_at = :now
            WHERE bout_id = :bout AND graded_at IS NULL
            """,
            {"winner": winner_athlete, "loss": loss_points, "bout": bout_id, "now": datetime.now(UTC).isoformat()},
        )
        await self.db.commit()
        return graded + cursor.rowcount

    async def pickem_leaderboard(
        self, guild_id: int, espn_event_id: str | None = None
    ) -> list[PickemStanding]:
        """Every member with a settled pick, highest points first.

        With an event, only that card counts, which is the same standings read
        over one night instead of all of them.
        """
        async with self.db.execute(
            """
            SELECT user_id,
                   COALESCE(SUM(points), 0) AS points,
                   SUM(CASE WHEN result = 'win' THEN 1 ELSE 0 END) AS wins,
                   SUM(CASE WHEN result = 'loss' THEN 1 ELSE 0 END) AS losses,
                   COUNT(DISTINCT espn_event_id) AS cards
            FROM pickem_picks
            WHERE guild_id = ? AND result IN ('win', 'loss')
              AND (? IS NULL OR espn_event_id = ?)
            GROUP BY user_id
            ORDER BY points DESC, wins DESC, losses ASC, user_id
            """,
            (guild_id, espn_event_id, espn_event_id),
        ) as cursor:
            rows = await cursor.fetchall()
        return [
            PickemStanding(
                user_id=row["user_id"], points=row["points"], wins=row["wins"], losses=row["losses"], cards=row["cards"]
            )
            for row in rows
        ]

    async def pickem_user_summary(self, guild_id: int, user_id: int) -> PickemSummary:
        async with self.db.execute(
            """
            SELECT COALESCE(SUM(points), 0) AS points,
                   COALESCE(SUM(CASE WHEN result = 'win' THEN 1 ELSE 0 END), 0) AS wins,
                   COALESCE(SUM(CASE WHEN result = 'loss' THEN 1 ELSE 0 END), 0) AS losses,
                   COALESCE(SUM(CASE WHEN result = 'void' THEN 1 ELSE 0 END), 0) AS voids,
                   COALESCE(SUM(CASE WHEN graded_at IS NULL THEN 1 ELSE 0 END), 0) AS pending,
                   COALESCE(SUM(CASE WHEN result = 'win' AND odds > 0 THEN 1 ELSE 0 END), 0) AS underdog_wins
            FROM pickem_picks WHERE guild_id = ? AND user_id = ?
            """,
            (guild_id, user_id),
        ) as cursor:
            row = await cursor.fetchone()
        summary = PickemSummary(
            user_id=user_id,
            points=row["points"],
            wins=row["wins"],
            losses=row["losses"],
            voids=row["voids"],
            pending=row["pending"],
            underdog_wins=row["underdog_wins"],
        )

        async with self.db.execute(
            """
            SELECT points, athlete_name FROM pickem_picks
            WHERE guild_id = ? AND user_id = ? AND result = 'win'
            ORDER BY points DESC LIMIT 1
            """,
            (guild_id, user_id),
        ) as cursor:
            best = await cursor.fetchone()
        if best:
            summary.best_hit, summary.best_hit_name = best["points"], best["athlete_name"]

        standings = await self.pickem_leaderboard(guild_id)
        summary.players = len(standings)
        summary.rank = next((i for i, s in enumerate(standings, 1) if s.user_id == user_id), None)
        return summary

    async def pickem_user_cards(self, guild_id: int, user_id: int, limit: int = 10) -> list[PickemCard]:
        async with self.db.execute(
            """
            SELECT espn_event_id,
                   MIN(event_name) AS event_name,
                   MIN(event_start) AS event_start,
                   COUNT(*) AS picks,
                   COALESCE(SUM(CASE WHEN result = 'win' THEN 1 ELSE 0 END), 0) AS wins,
                   COALESCE(SUM(CASE WHEN result = 'loss' THEN 1 ELSE 0 END), 0) AS losses,
                   COALESCE(SUM(CASE WHEN graded_at IS NULL THEN 1 ELSE 0 END), 0) AS pending,
                   COALESCE(SUM(points), 0) AS points
            FROM pickem_picks WHERE guild_id = ? AND user_id = ?
            GROUP BY espn_event_id
            ORDER BY event_start DESC
            LIMIT ?
            """,
            (guild_id, user_id, limit),
        ) as cursor:
            rows = await cursor.fetchall()
        return [
            PickemCard(
                espn_event_id=row["espn_event_id"],
                event_name=row["event_name"],
                event_start=_parse_dt(row["event_start"]),
                picks=row["picks"],
                wins=row["wins"],
                losses=row["losses"],
                pending=row["pending"],
                points=row["points"],
            )
            for row in rows
        ]

    async def pickem_event_names(self, guild_id: int, limit: int = 25) -> list[str]:
        """Names of cards this guild has played, most recent first, for autocomplete."""
        async with self.db.execute(
            """
            SELECT event_name, MAX(event_start) AS latest FROM pickem_picks
            WHERE guild_id = ? GROUP BY event_name ORDER BY latest DESC LIMIT ?
            """,
            (guild_id, limit),
        ) as cursor:
            rows = await cursor.fetchall()
        return [row["event_name"] for row in rows]

    async def pickem_event_name(self, guild_id: int, espn_event_id: str) -> str | None:
        """What a card was called, from the picks made on it.

        Read from the picks rather than from ESPN so a leaderboard for a card
        that has been and gone still has a name to show without a request.
        """
        async with self.db.execute(
            "SELECT event_name FROM pickem_picks WHERE guild_id = ? AND espn_event_id = ? LIMIT 1",
            (guild_id, espn_event_id),
        ) as cursor:
            row = await cursor.fetchone()
        return row["event_name"] if row else None

    async def pickem_last_scored_card(self, guild_id: int) -> tuple[str, str, datetime] | None:
        """The most recent card anyone has a settled pick on: (id, name, start).

        While a card is being fought this is that card, from the moment its first
        fight is graded. Between cards it is the one that just finished.
        """
        async with self.db.execute(
            """
            SELECT espn_event_id, event_name, MAX(event_start) AS event_start
            FROM pickem_picks
            WHERE guild_id = ? AND result IN ('win', 'loss')
            GROUP BY espn_event_id
            ORDER BY event_start DESC
            LIMIT 1
            """,
            (guild_id,),
        ) as cursor:
            row = await cursor.fetchone()
        if row is None:
            return None
        return row["espn_event_id"], row["event_name"], datetime.fromisoformat(row["event_start"])

    async def pickem_open_picks(self) -> list[PickemRecord]:
        async with self.db.execute("SELECT * FROM pickem_picks WHERE graded_at IS NULL") as cursor:
            rows = await cursor.fetchall()
        return [_pickem_from_row(row) for row in rows]

    async def set_pickem_points(self, changes: list[tuple[int, int, int, str]]) -> int:
        """Apply (points_if_right, guild id, user id, bout id) to unsettled picks."""
        if not changes:
            return 0
        await self.db.executemany(
            """
            UPDATE pickem_picks SET points_if_right = ?
            WHERE guild_id = ? AND user_id = ? AND bout_id = ? AND graded_at IS NULL
            """,
            changes,
        )
        await self.db.commit()
        return len(changes)

    async def set_pickem_loss_points(self, points: int) -> int:
        """Make every settled wrong pick score ``points``."""
        cursor = await self.db.execute(
            "UPDATE pickem_picks SET points = ? WHERE result = 'loss' AND points IS NOT ?", (points, points)
        )
        await self.db.commit()
        return cursor.rowcount

    # -- admin voids ----------------------------------------------------------------

    async def pickem_bouts(self, guild_id: int, query: str = "", *, limit: int = 25) -> list[PickemBout]:
        """Fights members picked on in this guild, most recent first.

        ``query`` matches either fighter or the card, case aside. For choosing a
        fight to void, so it reads what was picked rather than what ESPN lists:
        a fight nobody picked has no points to void."""
        like = f"%{query.strip()}%"
        async with self.db.execute(
            """
            SELECT p.bout_id,
                   MIN(p.espn_event_id) AS espn_event_id,
                   MIN(p.event_name) AS event_name,
                   MIN(p.event_start) AS event_start,
                   MIN(p.athlete_name || char(31) || p.opponent_name) AS pairing,
                   MIN(p.locks_at) AS locks_at,
                   COUNT(*) AS picks,
                   v.bout_id IS NOT NULL AS voided
            FROM pickem_picks AS p
            LEFT JOIN pickem_voids AS v ON v.guild_id = p.guild_id AND v.bout_id = p.bout_id
            WHERE p.guild_id = ?
              AND (p.athlete_name LIKE ? OR p.opponent_name LIKE ? OR p.event_name LIKE ?)
            GROUP BY p.bout_id
            ORDER BY MIN(p.locks_at) DESC
            LIMIT ?
            """,
            (guild_id, like, like, like, limit),
        ) as cursor:
            rows = await cursor.fetchall()
        bouts = []
        for row in rows:
            first, _, second = row["pairing"].partition("\x1f")
            bouts.append(
                PickemBout(
                    bout_id=row["bout_id"],
                    espn_event_id=row["espn_event_id"],
                    event_name=row["event_name"],
                    event_start=_parse_dt(row["event_start"]),
                    fighters=(first, second),
                    picks=row["picks"],
                    locks_at=_parse_dt(row["locks_at"]),
                    voided=bool(row["voided"]),
                )
            )
        return bouts

    async def void_pickem_bout(self, guild_id: int, bout_id: str, *, voided_by: int) -> PickemVoid | None:
        """Void every pick on one fight in one guild: right or wrong, it scores 0.

        What each pick scored before is kept in ``pickem_voids``, so
        ``restore_pickem_bout`` can put it back exactly. None when the fight is
        already voided or nobody picked it.

        Picks not graded yet are settled as void too, so grading never reaches
        them; the caller only allows this once the fight has locked, so nobody
        can still be changing one."""
        async with self.db.execute(
            "SELECT 1 FROM pickem_voids WHERE guild_id = ? AND bout_id = ?", (guild_id, bout_id)
        ) as cursor:
            if await cursor.fetchone() is not None:
                return None
        async with self.db.execute(
            "SELECT user_id, result, points, graded_at FROM pickem_picks WHERE guild_id = ? AND bout_id = ?",
            (guild_id, bout_id),
        ) as cursor:
            rows = [dict(row) for row in await cursor.fetchall()]
        if not rows:
            return None

        now = datetime.now(UTC).isoformat()
        await self.db.execute(
            "INSERT INTO pickem_voids (guild_id, bout_id, voided_by, voided_at, prior_json) VALUES (?, ?, ?, ?, ?)",
            (guild_id, bout_id, voided_by, now, json.dumps(rows)),
        )
        await self.db.execute(
            """
            UPDATE pickem_picks SET result = 'void', points = 0, graded_at = COALESCE(graded_at, ?)
            WHERE guild_id = ? AND bout_id = ?
            """,
            (now, guild_id, bout_id),
        )
        await self.db.commit()
        return _void_summary(rows)

    async def restore_pickem_bout(self, guild_id: int, bout_id: str) -> PickemVoid | None:
        """Undo ``void_pickem_bout``: every pick goes back to what it scored before.

        None when the fight was not voided by an admin. A pick that was not
        graded at the time goes back to waiting, and the next grading pass
        scores it."""
        async with self.db.execute(
            "SELECT prior_json FROM pickem_voids WHERE guild_id = ? AND bout_id = ?", (guild_id, bout_id)
        ) as cursor:
            row = await cursor.fetchone()
        if row is None:
            return None
        rows = json.loads(row["prior_json"])
        await self.db.executemany(
            """
            UPDATE pickem_picks SET result = ?, points = ?, graded_at = ?
            WHERE guild_id = ? AND user_id = ? AND bout_id = ?
            """,
            [(r["result"], r["points"], r["graded_at"], guild_id, r["user_id"], bout_id) for r in rows],
        )
        await self.db.execute("DELETE FROM pickem_voids WHERE guild_id = ? AND bout_id = ?", (guild_id, bout_id))
        await self.db.commit()
        return _void_summary(rows)


def _void_summary(rows: list[dict]) -> PickemVoid:
    wins = [r for r in rows if r["result"] == "win"]
    losses = [r for r in rows if r["result"] == "loss"]
    return PickemVoid(
        picks=len(rows),
        wins=len(wins),
        won_points=sum(r["points"] or 0 for r in wins),
        losses=len(losses),
        lost_points=sum(r["points"] or 0 for r in losses),
        pending=sum(1 for r in rows if r["graded_at"] is None),
    )
