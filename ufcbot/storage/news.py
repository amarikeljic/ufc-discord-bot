"""Reddit posts the news feed has already looked at, and what it did with them."""

from __future__ import annotations

import json
from datetime import UTC, datetime

from .base import StoreBase


class NewsStore(StoreBase):
    async def news_seen(self, post_ids: list[str]) -> set[str]:
        """Which of these posts have been looked at before."""
        if not post_ids:
            return set()
        placeholders = ",".join("?" * len(post_ids))
        async with self.db.execute(
            f"SELECT post_id FROM news_posts WHERE post_id IN ({placeholders})", tuple(post_ids)
        ) as cursor:
            return {row["post_id"] for row in await cursor.fetchall()}

    async def news_any_seen(self) -> bool:
        async with self.db.execute("SELECT 1 FROM news_posts LIMIT 1") as cursor:
            return await cursor.fetchone() is not None

    async def save_news_post(self, post_id: str, title: str, fighters: list[str], *, posted: bool) -> None:
        await self.db.execute(
            "INSERT OR IGNORE INTO news_posts (post_id, title, fighters_json, posted, seen_at) VALUES (?, ?, ?, ?, ?)",
            (post_id, title, json.dumps(sorted(fighters)), int(posted), datetime.now(UTC).isoformat()),
        )
        await self.db.commit()

    async def news_posted_since(self, since: datetime) -> list[tuple[str, frozenset[str]]]:
        """(title, fighters) for each post the feed put up since ``since``."""
        async with self.db.execute(
            "SELECT title, fighters_json FROM news_posts WHERE posted = 1 AND seen_at >= ?", (since.isoformat(),)
        ) as cursor:
            rows = await cursor.fetchall()
        return [(row["title"], frozenset(json.loads(row["fighters_json"]))) for row in rows]

    async def prune_news(self, before: datetime) -> int:
        cursor = await self.db.execute("DELETE FROM news_posts WHERE seen_at < ?", (before.isoformat(),))
        await self.db.commit()
        return cursor.rowcount

    async def card_fighter_names(self) -> list[str]:
        """Everyone booked on the upcoming cards the bot is watching."""
        async with self.db.execute("SELECT fighters_json FROM card_bouts") as cursor:
            rows = await cursor.fetchall()
        names: list[str] = []
        for row in rows:
            try:
                names.extend(str(name) for _athlete, name in json.loads(row["fighters_json"]))
            except (TypeError, ValueError):
                continue
        return names
