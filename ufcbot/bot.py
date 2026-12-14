"""Bot wiring: shared services, extension loading and command-tree registration."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from datetime import datetime
from pathlib import Path

import discord
from discord.ext import commands

from . import audit
from .breakdown.service import BreakdownService
from .cogs.guards import on_command_error
from .cogs.jobs import GUILD_GRACE
from .config import Config
from .embeds.images import MatchupImages
from .features.cardwatch import CardWatch
from .features.channels import ChannelPublisher
from .features.live import LiveCoverage
from .features.news import NewsFeed
from .features.pickem import PickemService
from .features.ratings import RatingsWatch
from .features.recap import CardRecaps
from .features.sync import EventSyncer
from .features.tracking import PredictionTracker
from .models import Event
from .records import GuildSettings
from .sources.espn import UFCData
from .sources.http import HttpClient
from .sources.polymarket import PolymarketOdds
from .sources.posters import PosterLookup
from .sources.reddit import RedditClient
from .stats.prediction import Evaluation, Prediction
from .stats.service import StatsService
from .status import StatusServer
from .storage import Storage
from .ui.pickem import PICKEM_BUTTONS

log = logging.getLogger(__name__)

EXTENSIONS = ("ufcbot.cogs.ufc", "ufcbot.cogs.jobs")

# Fingerprints of the command list last sent to Discord, per target.
COMMAND_STAMPS = "commands.json"

# How long the picking has to stop before the board is redrawn. A member working
# down a twelve-fight card makes a dozen picks in a minute, and a board that
# redrew on each one would edit itself a dozen times to move the same
# percentages a little at a time.
PICKEM_SETTLE = 8.0


class UFCBot(commands.Bot):
    def __init__(self, config: Config) -> None:
        # Slash commands only, so no privileged intents are needed.
        intents = discord.Intents.default()

        super().__init__(
            command_prefix=commands.when_mentioned,
            intents=intents,
            help_command=None,
            allowed_mentions=discord.AllowedMentions.none(),
            # Nothing here reads message history from the cache: the pick'em sweep
            # asks Discord for it, and everything else arrives as an interaction.
            # Keeping a thousand messages per shard is memory for nobody.
            max_messages=None,
        )

        self.config = config
        self.started_at = discord.utils.utcnow()
        self.http_client = HttpClient(cache_ttl=config.cache_ttl_seconds)
        self.storage = Storage(config.database_path)
        # The database keeps each fight's last price, so a market that closes
        # or a search that fails mid-card cannot blank the pick'em board.
        self.data = UFCData(self.http_client, odds=PolymarketOdds(self.http_client), odds_memory=self.storage)
        self.posters = PosterLookup(self.http_client)
        self.stats = StatsService(
            Path(config.data_dir),
            Path(config.model_dir),
            refresh_interval_hours=config.stats_refresh_hours,
        )
        self.syncer = EventSyncer(
            self.data,
            self.posters,
            self.storage,
            enable_poster_art=config.enable_poster_art,
        )
        self.tracker = PredictionTracker(self.storage, self.data)
        self.pickem = PickemService(self.data, self.storage)
        self.cardwatch = CardWatch(self.data, self.storage, days_ahead=config.default_days_ahead)
        self.ratingswatch = RatingsWatch(self.storage)
        self.recaps = CardRecaps(self.data, self.storage)
        self.news: NewsFeed | None = None
        if config.news_enabled:
            self.news = NewsFeed(
                RedditClient(config.reddit_client_id, config.reddit_client_secret, user_agent=config.reddit_user_agent),
                self.storage,
                subreddit=config.reddit_subreddit,
                flairs=config.reddit_flairs,
                names=self.fighter_names,
            )
        self.publisher = ChannelPublisher(
            self.data,
            self.storage,
            self.tracker,
            self.pickem,
            pick_provider=self.picks_for,
            evaluation_provider=lambda: self.evaluation,
            ledger_provider=self.ledgers,
        )
        self.images = MatchupImages(self.http_client)
        self.breakdowns = BreakdownService(Path(config.data_dir), stats=self.stats, storage=self.storage)
        # Pending board redraws, one per guild, replaced as each new pick lands.
        self._pickem_redraws: dict[int, asyncio.Task] = {}
        self.live = LiveCoverage(
            self.data, self.storage, images=self.images, career_provider=self.stats.career
        )
        # For the dashboard tile: whether Discord is connected and since when,
        # and when each background loop last ran, so a stuck one shows.
        self.connected_since: datetime | None = None
        self.disconnected_since: datetime | None = None
        self.heartbeats: dict[str, datetime] = {}
        self.status_server = StatusServer(self, host=config.status_host, port=config.status_port) if config.status_port else None

    def touch_pickem(self, guild_id: int) -> None:
        """Redraw this guild's pick'em board once the picking has settled.

        Called on every pick. Each call replaces the last, so the board is drawn
        once after the picking stops rather than once per pick.
        """
        pending = self._pickem_redraws.pop(guild_id, None)
        if pending is not None:
            pending.cancel()
        self._pickem_redraws[guild_id] = asyncio.create_task(self._redraw_pickem(guild_id))

    async def _redraw_pickem(self, guild_id: int) -> None:
        try:
            await asyncio.sleep(PICKEM_SETTLE)
            guild = self.get_guild(guild_id)
            if guild is None:
                return
            settings = await self.storage.get_settings(guild_id, self.default_settings())
            await self.publisher.publish_pickem(guild, settings)
        except asyncio.CancelledError:
            raise  # another pick landed; that one will draw the board
        except Exception:
            log.exception("Redrawing the pick'em board failed in guild %s", guild_id)
        finally:
            # Only this task's own entry. A cancelled redraw exits after its
            # replacement is already in the dict, and clearing that one would
            # leave the next pick unable to cancel it: two redraws, not one.
            if self._pickem_redraws.get(guild_id) is asyncio.current_task():
                del self._pickem_redraws[guild_id]

    @property
    def predictions_available(self) -> bool:
        return self.config.enable_predictions and self.stats.can_predict

    @property
    def evaluation(self) -> Evaluation | None:
        """The model's held-out accuracy, when a model is loaded."""
        return self.stats.model.evaluation if self.stats.model else None

    def ledgers(self) -> dict:
        """Career totals for the ratings boards, empty until the stats are loaded."""
        return self.stats.careers.ledgers if self.stats.careers else {}

    def fighter_names(self) -> list[str]:
        """Every fighter in the dataset, by name, for the news feed to look for."""
        return [ledger.name for ledger in self.ledgers().values()]

    def picks_for(self, event: Event) -> dict[str, Prediction]:
        """Model picks for a card, or nothing when predictions are off or not ready."""
        return self.stats.predict_event(event) if self.predictions_available else {}

    def default_settings(self) -> GuildSettings:
        """Settings applied to a guild that has never been configured."""
        return GuildSettings(
            guild_id=0,
            days_ahead=self.config.default_days_ahead,
            duration_minutes=self.config.default_duration_minutes,
            start_anchor=self.config.default_start_anchor,
        )

    async def setup_hook(self) -> None:
        # Every channel message the bot sends, edits or deletes gets a log line.
        audit.install(self)
        await self.http_client.start()
        await self.storage.connect()
        if self.status_server is not None:
            try:
                await self.status_server.start()
            except OSError as exc:  # a port already taken costs the tile, never the bot
                log.warning("Could not start the dashboard summary on port %s: %s", self.config.status_port, exc)
                self.status_server = None
        # Stored picks follow the current scoring rules, even if they changed since.
        await self.pickem.apply_scoring()
        if self.config.enable_predictions:
            # Loads what is on disk; downloading and training happen in the
            # background loop so startup is never blocked.
            await self.stats.start()

        # Pick'em board buttons carry their card in the custom id and must keep
        # working on messages posted before this restart.
        self.add_dynamic_items(*PICKEM_BUTTONS)

        # A command that fails is answered and logged here, instead of leaving
        # the person looking at "The application did not respond".
        self.tree.error(on_command_error)

        for extension in EXTENSIONS:
            await self.load_extension(extension)
            log.info("Loaded extension %s", extension)

        await self._register_commands()

    async def _register_commands(self) -> None:
        """Send the command list to Discord, but only when it has changed.

        Discord limits how often commands can be re-registered (about 200 a day),
        and every deploy is a restart, so the list is fingerprinted and a start
        whose commands are the same as the last one's skips the upload. Delete
        ``commands.json`` in the data directory to force one."""
        stamps_path = Path(self.config.data_dir) / COMMAND_STAMPS
        try:
            stamps = json.loads(stamps_path.read_text())
        except (OSError, ValueError):
            stamps = {}

        targets: list[discord.Object | None] = []
        if self.config.dev_guild_ids:
            # Guild commands appear immediately, which makes development bearable.
            for guild_id in self.config.dev_guild_ids:
                guild = discord.Object(id=guild_id)
                self.tree.copy_global_to(guild=guild)
                targets.append(guild)
        else:
            targets.append(None)

        for guild in targets:
            key = str(guild.id) if guild else "global"
            commands_now = [command.to_dict(self.tree) for command in self.tree.get_commands(guild=guild)]
            digest = hashlib.sha1(json.dumps(commands_now, sort_keys=True, default=str).encode()).hexdigest()
            if stamps.get(key) == digest:
                log.info("Commands unchanged for %s; not re-registering", key)
                continue
            synced = await self.tree.sync(guild=guild)
            stamps[key] = digest
            if guild:
                log.info("Registered %d commands in guild %s", len(synced), guild.id)
            else:
                log.info("Registered %d global commands (may take up to an hour to appear)", len(synced))

        try:
            stamps_path.write_text(json.dumps(stamps, indent=1))
        except OSError as exc:  # costs a re-upload next start, nothing more
            log.warning("Could not save the command fingerprint: %s", exc)

    def _connected(self) -> None:
        if self.connected_since is None or self.disconnected_since is not None:
            self.connected_since = discord.utils.utcnow()
        self.disconnected_since = None

    async def on_resumed(self) -> None:
        self._connected()

    async def on_disconnect(self) -> None:
        if self.disconnected_since is None:
            self.disconnected_since = discord.utils.utcnow()

    async def on_ready(self) -> None:
        self._connected()
        log.info("Signed in as %s (%s), in %d servers", self.user, self.user.id, len(self.guilds))
        await self.change_presence(
            activity=discord.Activity(type=discord.ActivityType.watching, name="the octagon")
        )

    async def on_guild_remove(self, guild: discord.Guild) -> None:
        # Kept for a grace period rather than deleted on the spot: a kick by
        # mistake would otherwise take every pick and point in the server with
        # it. The hourly pass deletes what is still gone after GUILD_GRACE.
        await self.storage.guild_left(guild.id)
        log.info("Left guild %s; its data is kept for %d days in case the bot comes back", guild.id, GUILD_GRACE.days)

    async def on_guild_join(self, guild: discord.Guild) -> None:
        if await self.storage.guild_returned(guild.id):
            log.info("Back in guild %s; its stored data was kept", guild.id)

    async def close(self) -> None:
        if self.status_server is not None:
            await self.status_server.stop()
        await super().close()
        await self.storage.close()
        await self.http_client.close()
        if self.news is not None:
            await self.news.reddit.close()
