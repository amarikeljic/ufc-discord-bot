"""Guild settings and the scheduled events mirrored into each guild."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime

from ..records import GuildSettings
from .base import StoreBase
from .rows import _settings_from_row


class SettingsStore(StoreBase):
    async def get_settings(self, guild_id: int, defaults: GuildSettings | None = None) -> GuildSettings:
        """Settings for a guild, falling back to ``defaults`` when it has no row yet."""
        async with self.db.execute(
            "SELECT * FROM guild_config WHERE guild_id = ?", (guild_id,)
        ) as cursor:
            row = await cursor.fetchone()

        if row is None:
            base = defaults or GuildSettings(guild_id=guild_id)
            return replace(base, guild_id=guild_id)
        return _settings_from_row(row)

    async def save_settings(self, settings: GuildSettings) -> None:
        await self.db.execute(
            """
            INSERT INTO guild_config (
                guild_id, sync_enabled, days_ahead, duration_minutes,
                start_anchor, include_contender_series, announce_channel_id,
                predictions_channel_id, schedule_channel_id,
                tracking_since, live_channel_id, pickem_channel_id, rankings_channel_id,
                rankings_include_women, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(guild_id) DO UPDATE SET
                sync_enabled             = excluded.sync_enabled,
                days_ahead               = excluded.days_ahead,
                duration_minutes         = excluded.duration_minutes,
                start_anchor             = excluded.start_anchor,
                include_contender_series = excluded.include_contender_series,
                announce_channel_id      = excluded.announce_channel_id,
                predictions_channel_id   = excluded.predictions_channel_id,
                schedule_channel_id      = excluded.schedule_channel_id,
                tracking_since           = excluded.tracking_since,
                live_channel_id          = excluded.live_channel_id,
                pickem_channel_id        = excluded.pickem_channel_id,
                rankings_channel_id      = excluded.rankings_channel_id,
                rankings_include_women   = excluded.rankings_include_women,
                updated_at               = excluded.updated_at
            """,
            (
                settings.guild_id,
                int(settings.sync_enabled),
                settings.days_ahead,
                settings.duration_minutes,
                settings.start_anchor,
                int(settings.include_contender_series),
                settings.news_channel_id,
                settings.predictions_channel_id,
                settings.schedule_channel_id,
                settings.tracking_since.isoformat() if settings.tracking_since else None,
                settings.live_channel_id,
                settings.pickem_channel_id,
                settings.rankings_channel_id,
                int(settings.rankings_include_women),
                datetime.now(UTC).isoformat(),
            ),
        )
        await self.db.commit()

    async def _guilds_where(self, clause: str) -> list[GuildSettings]:
        async with self.db.execute(f"SELECT * FROM guild_config WHERE {clause}") as cursor:
            rows = await cursor.fetchall()
        return [_settings_from_row(row) for row in rows]

    async def guilds_with_sync_enabled(self) -> list[GuildSettings]:
        return await self._guilds_where("sync_enabled = 1")

    async def guilds_with_channels(self) -> list[GuildSettings]:
        return await self._guilds_where(
            "announce_channel_id IS NOT NULL "
            "OR predictions_channel_id IS NOT NULL OR schedule_channel_id IS NOT NULL "
            "OR live_channel_id IS NOT NULL OR pickem_channel_id IS NOT NULL "
            "OR rankings_channel_id IS NOT NULL"
        )

    async def guilds_with_live(self) -> list[GuildSettings]:
        return await self._guilds_where("live_channel_id IS NOT NULL")

    async def get_links(self, guild_id: int) -> dict[str, tuple[int, str]]:
        """Map of UFC event id -> (Discord scheduled event id, content signature)."""
        async with self.db.execute(
            "SELECT espn_event_id, discord_event_id, signature FROM synced_events WHERE guild_id = ?",
            (guild_id,),
        ) as cursor:
            rows = await cursor.fetchall()
        return {r["espn_event_id"]: (r["discord_event_id"], r["signature"]) for r in rows}

    async def save_link(
        self, guild_id: int, espn_event_id: str, discord_event_id: int, signature: str
    ) -> None:
        await self.db.execute(
            """
            INSERT INTO synced_events (
                guild_id, espn_event_id, discord_event_id, signature, updated_at
            ) VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(guild_id, espn_event_id) DO UPDATE SET
                discord_event_id = excluded.discord_event_id,
                signature        = excluded.signature,
                updated_at       = excluded.updated_at
            """,
            (
                guild_id,
                espn_event_id,
                discord_event_id,
                signature,
                datetime.now(UTC).isoformat(),
            ),
        )
        await self.db.commit()

    async def delete_link(self, guild_id: int, espn_event_id: str) -> None:
        await self.db.execute(
            "DELETE FROM synced_events WHERE guild_id = ? AND espn_event_id = ?",
            (guild_id, espn_event_id),
        )
        await self.db.commit()
