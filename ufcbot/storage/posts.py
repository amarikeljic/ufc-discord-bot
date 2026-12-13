"""The bot's own messages: board posts, picks-board slots and once-only notices."""

from __future__ import annotations

from datetime import UTC, datetime

from ..records import BoardSlot, Post
from .base import StoreBase
from .rows import _parse_dt


class PostStore(StoreBase):
    async def get_post(self, guild_id: int, kind: str, key: str) -> Post | None:
        async with self.db.execute(
            "SELECT channel_id, message_id, signature FROM channel_posts WHERE guild_id = ? AND kind = ? AND key = ?",
            (guild_id, kind, key),
        ) as cursor:
            row = await cursor.fetchone()
        return Post(row["channel_id"], row["message_id"], row["signature"]) if row else None

    async def save_post(
        self,
        guild_id: int,
        kind: str,
        key: str,
        channel_id: int,
        message_id: int,
        signature: str | None = None,
    ) -> None:
        await self.db.execute(
            """
            INSERT INTO channel_posts (guild_id, kind, key, channel_id, message_id, signature, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(guild_id, kind, key) DO UPDATE SET
                channel_id = excluded.channel_id,
                message_id = excluded.message_id,
                signature  = excluded.signature,
                updated_at = excluded.updated_at
            """,
            (guild_id, kind, key, channel_id, message_id, signature, datetime.now(UTC).isoformat()),
        )
        await self.db.commit()

    async def delete_post(self, guild_id: int, kind: str, key: str) -> None:
        await self.db.execute(
            "DELETE FROM channel_posts WHERE guild_id = ? AND kind = ? AND key = ?",
            (guild_id, kind, key),
        )
        await self.db.commit()

    async def posts_of_kind(self, guild_id: int, kind: str) -> dict[str, Post]:
        async with self.db.execute(
            "SELECT key, channel_id, message_id, signature FROM channel_posts WHERE guild_id = ? AND kind = ?",
            (guild_id, kind),
        ) as cursor:
            rows = await cursor.fetchall()
        return {r["key"]: Post(r["channel_id"], r["message_id"], r["signature"]) for r in rows}

    async def board_slots(self, guild_id: int, channel_id: int) -> list[BoardSlot]:
        """The messages kept in order in this channel, top of the channel first.

        Message ids are snowflakes, so ordering by them is ordering by when each
        was posted, which is where Discord shows it."""
        async with self.db.execute(
            "SELECT message_id, kind, key, starts_at, signature FROM board_slots "
            "WHERE guild_id = ? AND channel_id = ? ORDER BY message_id",
            (guild_id, channel_id),
        ) as cursor:
            rows = await cursor.fetchall()
        return [
            BoardSlot(r["message_id"], r["kind"], r["key"], _parse_dt(r["starts_at"]), r["signature"]) for r in rows
        ]

    async def save_board_slot(
        self,
        guild_id: int,
        channel_id: int,
        message_id: int,
        kind: str,
        key: str,
        starts_at: datetime | None,
        signature: str | None,
    ) -> None:
        """Write down what a message shows now."""
        await self.db.execute(
            """
            INSERT INTO board_slots (guild_id, channel_id, message_id, kind, key, starts_at, signature, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(guild_id, message_id) DO UPDATE SET
                channel_id = excluded.channel_id,
                kind       = excluded.kind,
                key        = excluded.key,
                starts_at  = excluded.starts_at,
                signature  = excluded.signature,
                updated_at = excluded.updated_at
            """,
            (
                guild_id, channel_id, message_id, kind, key,
                starts_at.isoformat() if starts_at else None, signature, datetime.now(UTC).isoformat(),
            ),
        )
        await self.db.commit()

    async def delete_board_slot(self, guild_id: int, message_id: int) -> None:
        """Stop keeping a message in order. The message itself is left alone."""
        await self.db.execute(
            "DELETE FROM board_slots WHERE guild_id = ? AND message_id = ?", (guild_id, message_id)
        )
        await self.db.commit()

    async def forget_board_slots_outside(self, guild_id: int, channel_id: int) -> int:
        """Drop the slots this guild kept in any other channel, after it moved its board."""
        cursor = await self.db.execute(
            "DELETE FROM board_slots WHERE guild_id = ? AND channel_id != ?", (guild_id, channel_id)
        )
        await self.db.commit()
        return cursor.rowcount

    async def notice_due(self, kind: str, subject: str) -> bool:
        """Whether this is the first time the bot has had to say this.

        Records it as said, so a warning that repeats every pass is posted once.
        """
        async with self.db.execute(
            "SELECT 1 FROM notices_sent WHERE kind = ? AND subject = ?", (kind, subject)
        ) as cursor:
            if await cursor.fetchone() is not None:
                return False
        await self.db.execute(
            "INSERT INTO notices_sent (kind, subject, sent_at) VALUES (?, ?, ?)",
            (kind, subject, datetime.now(UTC).isoformat()),
        )
        await self.db.commit()
        return True
