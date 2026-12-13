"""Live coverage bookkeeping: prices, posted updates, messages and round snapshots."""

from __future__ import annotations

import json
from datetime import UTC, datetime

from .base import StoreBase


class LiveStore(StoreBase):
    async def bout_odds(self, bout_id: str) -> tuple[dict[str, int], str | None] | None:
        """The last price stored for a fight, as (athlete id -> line, provider), if any."""
        async with self.db.execute(
            "SELECT athlete_a, odds_a, athlete_b, odds_b, provider FROM bout_odds WHERE bout_id = ?", (bout_id,)
        ) as cursor:
            row = await cursor.fetchone()
        if row is None:
            return None
        return {row["athlete_a"]: row["odds_a"], row["athlete_b"]: row["odds_b"]}, row["provider"]

    async def save_bout_odds(self, bout_id: str, odds: dict[str, int], provider: str | None) -> None:
        """Remember a fight's price. Only ever called with a real one."""
        (athlete_a, odds_a), (athlete_b, odds_b) = sorted(odds.items())[:2]
        await self.db.execute(
            """
            INSERT INTO bout_odds (bout_id, athlete_a, odds_a, athlete_b, odds_b, provider, fetched_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(bout_id) DO UPDATE SET
                athlete_a  = excluded.athlete_a,
                odds_a     = excluded.odds_a,
                athlete_b  = excluded.athlete_b,
                odds_b     = excluded.odds_b,
                provider   = excluded.provider,
                fetched_at = excluded.fetched_at
            """,
            (bout_id, athlete_a, odds_a, athlete_b, odds_b, provider, datetime.now(UTC).isoformat()),
        )
        await self.db.commit()

    async def live_posted_many(self, bout_ids: list[str]) -> dict[str, set[str]]:
        """Which updates have gone out for each of these bouts, in one query."""
        done: dict[str, set[str]] = {bout_id: set() for bout_id in bout_ids}
        if not bout_ids:
            return done
        placeholders = ",".join("?" * len(bout_ids))
        async with self.db.execute(
            f"SELECT bout_id, key FROM live_posts WHERE bout_id IN ({placeholders})", tuple(bout_ids)
        ) as cursor:
            for row in await cursor.fetchall():
                done[row["bout_id"]].add(row["key"])
        return done

    async def live_posted(self, bout_id: str) -> set[str]:
        async with self.db.execute("SELECT key FROM live_posts WHERE bout_id = ?", (bout_id,)) as cursor:
            return {row["key"] for row in await cursor.fetchall()}

    async def mark_live_posted(self, bout_id: str, key: str) -> None:
        await self.db.execute(
            "INSERT OR IGNORE INTO live_posts (bout_id, key, posted_at) VALUES (?, ?, ?)",
            (bout_id, key, datetime.now(UTC).isoformat()),
        )
        await self.db.commit()

    async def save_live_message(
        self,
        bout_id: str,
        key: str,
        channel_id: int,
        message_id: int,
        embed: dict,
        *,
        posted_at: datetime | None = None,
    ) -> None:
        """Remember where a live post went, and what it said, so it can be edited later."""
        posted_at = posted_at or datetime.now(UTC)
        await self.db.execute(
            """
            INSERT INTO live_messages (bout_id, key, channel_id, message_id, embed_json, posted_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(bout_id, key, channel_id) DO UPDATE SET
                message_id = excluded.message_id,
                embed_json = excluded.embed_json,
                posted_at  = excluded.posted_at
            """,
            (bout_id, key, channel_id, message_id, json.dumps(embed), posted_at.isoformat()),
        )
        await self.db.commit()

    async def live_messages(self, bout_id: str, key: str) -> list[tuple[int, int, dict, datetime]]:
        """(channel id, message id, embed as posted, when) for each post still waiting on an edit."""
        async with self.db.execute(
            "SELECT channel_id, message_id, embed_json, posted_at FROM live_messages "
            "WHERE bout_id = ? AND key = ? ORDER BY channel_id",
            (bout_id, key),
        ) as cursor:
            rows = await cursor.fetchall()
        return [
            (row["channel_id"], row["message_id"], json.loads(row["embed_json"]), datetime.fromisoformat(row["posted_at"]))
            for row in rows
        ]

    async def forget_live_message(self, bout_id: str, key: str, channel_id: int) -> None:
        await self.db.execute(
            "DELETE FROM live_messages WHERE bout_id = ? AND key = ? AND channel_id = ?",
            (bout_id, key, channel_id),
        )
        await self.db.commit()

    async def live_thread(self, channel_id: int, espn_event_id: str) -> int | None:
        """The thread a card's coverage goes into in this channel: an id, 0 for none, None if not made yet."""
        async with self.db.execute(
            "SELECT thread_id FROM live_threads WHERE channel_id = ? AND espn_event_id = ?",
            (channel_id, espn_event_id),
        ) as cursor:
            row = await cursor.fetchone()
        return None if row is None else row["thread_id"]

    async def save_live_thread(self, guild_id: int, channel_id: int, espn_event_id: str, thread_id: int) -> None:
        await self.db.execute(
            """
            INSERT INTO live_threads (guild_id, channel_id, espn_event_id, thread_id, created_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(channel_id, espn_event_id) DO UPDATE SET
                thread_id  = excluded.thread_id,
                created_at = excluded.created_at
            """,
            (guild_id, channel_id, espn_event_id, thread_id, datetime.now(UTC).isoformat()),
        )
        await self.db.commit()

    async def forget_live_thread(self, channel_id: int, espn_event_id: str) -> None:
        await self.db.execute(
            "DELETE FROM live_threads WHERE channel_id = ? AND espn_event_id = ?", (channel_id, espn_event_id)
        )
        await self.db.commit()

    async def save_live_snapshot(self, bout_id: str, round_number: int, stats: dict) -> None:
        await self.db.execute(
            """
            INSERT INTO live_snapshots (bout_id, round, stats_json) VALUES (?, ?, ?)
            ON CONFLICT(bout_id, round) DO UPDATE SET stats_json = excluded.stats_json
            """,
            (bout_id, round_number, json.dumps(stats)),
        )
        await self.db.commit()

    async def live_snapshot(self, bout_id: str, round_number: int) -> dict | None:
        async with self.db.execute(
            "SELECT stats_json FROM live_snapshots WHERE bout_id = ? AND round = ?",
            (bout_id, round_number),
        ) as cursor:
            row = await cursor.fetchone()
        return json.loads(row["stats_json"]) if row else None

    async def prune_live_data(self, before: datetime) -> int:
        """Forget live coverage bookkeeping for cards that are long over.

        Both tables exist to stop a restart mid-card repeating posts, so they are
        of no use once the card is history. Snapshots go first: they are found
        through the posts that are about to be deleted.
        """
        cutoff = before.isoformat()
        await self.db.execute(
            """
            DELETE FROM live_snapshots WHERE bout_id IN (
                SELECT bout_id FROM live_posts WHERE posted_at < ?
            )
            """,
            (cutoff,),
        )
        await self.db.execute("DELETE FROM live_messages WHERE posted_at < ?", (cutoff,))
        await self.db.execute("DELETE FROM live_threads WHERE created_at < ?", (cutoff,))
        # A price is only wanted until its card is over, and these are written
        # until the fight locks, so a fortnight on there is nothing left to show.
        await self.db.execute("DELETE FROM bout_odds WHERE fetched_at < ?", (cutoff,))
        cursor = await self.db.execute("DELETE FROM live_posts WHERE posted_at < ?", (cutoff,))
        await self.db.commit()
        return cursor.rowcount
