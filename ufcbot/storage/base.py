"""The connection every part of the store shares: opening it, migrating it, backing it up, closing it."""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from pathlib import Path

import aiosqlite

from .schema import MIGRATIONS, SCHEMA

log = logging.getLogger(__name__)


# How many dated copies to keep. One is taken at the end of each card, so this
# is about two months of them -- far enough back to cover a problem nobody
# noticed at the time, at roughly half a megabyte each.
BACKUPS_KEPT = 8


class StoreBase:
    def __init__(self, path: str) -> None:
        self._path = path
        self._db: aiosqlite.Connection | None = None

    async def connect(self) -> None:
        self._db = await aiosqlite.connect(self._path)
        self._db.row_factory = aiosqlite.Row
        await self._db.execute("PRAGMA journal_mode=WAL")
        await self._db.execute("PRAGMA foreign_keys=ON")
        await self._db.executescript(SCHEMA)
        await self._migrate()
        await self._db.commit()
        log.info("Database ready at %s", self._path)

    async def _migrate(self) -> None:
        for table, columns in MIGRATIONS.items():
            async with self.db.execute(f"PRAGMA table_info({table})") as cursor:
                existing = {row["name"] for row in await cursor.fetchall()}
            for column, kind in columns:
                if column not in existing:
                    await self.db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")
                    log.info("Added %s.%s", table, column)

    async def back_up_to(self, directory: str, *, keep: int = BACKUPS_KEPT) -> Path | None:
        """Copy the database to ``directory``, oldest copies dropped.

        Through SQLite's own backup, not a file copy: the bot writes while this
        runs, and the write-ahead log holds whatever has not been folded back
        into the main file yet -- on this database that has been eight times
        the size of the database. Copying the one file and leaving the log
        behind gets a backup missing most of the recent rows, which is worse
        than none for being mistaken for one.

        A volume is not a backup. Pointing this at a mount is what makes it
        one; pointing it at the same disk only survives a mistake, not the
        disk."""
        if self._db is None:
            return None
        target = Path(directory)
        try:
            target.mkdir(parents=True, exist_ok=True)
            stamped = target / f"ufcbot-{datetime.now(UTC):%Y%m%d-%H%M}.sqlite3"
            async with aiosqlite.connect(stamped) as copy:
                await self._db.backup(copy)
            for old in sorted(target.glob("ufcbot-*.sqlite3"))[:-keep]:
                old.unlink(missing_ok=True)
        except (OSError, aiosqlite.Error):
            # Never the reason the bot stops: a full disk or a mount that went
            # away is worth saying loudly and carrying on from.
            log.exception("Could not back the database up to %s", directory)
            return None
        log.info("Database backed up to %s", stamped)
        return stamped

    async def close(self) -> None:
        if self._db is not None:
            await self._db.close()
            self._db = None

    @property
    def db(self) -> aiosqlite.Connection:
        if self._db is None:
            raise RuntimeError("Storage.connect() has not been called")
        return self._db

    # -- guilds the bot has left ---------------------------------------------------

    async def guild_left(self, guild_id: int) -> None:
        """Note that the bot was removed from a guild. Nothing is deleted yet."""
        await self.db.execute(
            "INSERT INTO guild_departures (guild_id, left_at) VALUES (?, ?) "
            "ON CONFLICT(guild_id) DO NOTHING",
            (guild_id, datetime.now(UTC).isoformat()),
        )
        await self.db.commit()

    async def guild_returned(self, guild_id: int) -> bool:
        """The bot is back in a guild: keep its data. True if it had been marked as gone."""
        cursor = await self.db.execute("DELETE FROM guild_departures WHERE guild_id = ?", (guild_id,))
        await self.db.commit()
        return cursor.rowcount > 0

    async def guilds_left_before(self, before: datetime) -> list[int]:
        """Guilds the bot left before ``before`` and has not come back to."""
        async with self.db.execute(
            "SELECT guild_id FROM guild_departures WHERE left_at < ?", (before.isoformat(),)
        ) as cursor:
            return [row["guild_id"] for row in await cursor.fetchall()]

    async def delete_guild(self, guild_id: int) -> None:
        for table in (
            "synced_events",
            "channel_posts",
            "board_slots",
            "pickem_picks",
            "pickem_voids",
            "live_threads",
            "guild_config",
            "guild_departures",
        ):
            await self.db.execute(f"DELETE FROM {table} WHERE guild_id = ?", (guild_id,))
        await self.db.commit()
