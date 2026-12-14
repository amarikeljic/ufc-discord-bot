"""Environment-driven configuration."""

from __future__ import annotations

import os
from dataclasses import dataclass, field

from dotenv import load_dotenv

VALID_ANCHORS = ("main_card", "prelims")


def _int(name: str, default: int) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _bool(name: str, default: bool) -> bool:
    raw = os.getenv(name, "").strip().lower()
    if not raw:
        return default
    return raw in ("1", "true", "yes", "y", "on")


def _guild_ids(name: str) -> list[int]:
    raw = os.getenv(name, "")
    ids = []
    for chunk in raw.replace(";", ",").split(","):
        chunk = chunk.strip()
        if chunk.isdigit():
            ids.append(int(chunk))
    return ids


# Reddit asks every client to say what it is; a browser's string gets refused.
REDDIT_USER_AGENT = "linux:ufc-discord-bot:1.0 (Discord bot reading r/MMA news)"


@dataclass(slots=True)
class Config:
    token: str
    dev_guild_ids: list[int] = field(default_factory=list)
    database_path: str = "ufcbot.sqlite3"
    backup_dir: str = ""
    """Where to copy the database when a card finishes. Empty means no backups.

    Deliberately off by default: writing copies of somebody's database
    somewhere they did not ask for is not a thing to do uninvited."""
    default_days_ahead: int = 60
    default_duration_minutes: int = 240
    default_start_anchor: str = "main_card"
    enable_poster_art: bool = True
    cache_ttl_seconds: int = 900
    log_level: str = "INFO"
    enable_predictions: bool = True
    data_dir: str = "data"
    model_dir: str = "models"
    stats_refresh_hours: int = 24
    status_host: str = "127.0.0.1"
    """Where the dashboard summary listens. Loopback unless told otherwise; the
    image tells it otherwise, because in a container loopback is the container."""
    status_port: int = 8788
    """0 turns the dashboard summary off."""
    log_dir: str = ""
    """Where the rotating log file goes. Defaults to ``logs`` in the data
    directory; ``off`` logs to the console only."""
    enable_news: bool = True
    """The r/MMA news feed."""
    reddit_client_id: str = ""
    reddit_client_secret: str = ""
    """A Reddit "script" app's id and secret, if there is one. Without them the
    feed reads Reddit's public feed, which needs nothing."""
    reddit_subreddit: str = "MMA"
    reddit_flairs: tuple[str, ...] = ("news",)
    """Post flairs the news feed takes, matched ignoring case and punctuation."""
    reddit_user_agent: str = REDDIT_USER_AGENT

    @classmethod
    def load(cls) -> Config:
        load_dotenv()
        token = os.getenv("DISCORD_TOKEN", "").strip()
        if not token:
            raise RuntimeError(
                "DISCORD_TOKEN is not set. Copy .env.example to .env and add your bot token."
            )

        anchor = os.getenv("DEFAULT_START_ANCHOR", "main_card").strip().lower()
        if anchor not in VALID_ANCHORS:
            anchor = "main_card"

        return cls(
            token=token,
            dev_guild_ids=_guild_ids("DEV_GUILD_IDS"),
            database_path=os.getenv("DATABASE_PATH", "ufcbot.sqlite3").strip() or "ufcbot.sqlite3",
            backup_dir=os.getenv("BACKUP_DIR", "").strip(),
            default_days_ahead=max(1, min(365, _int("DEFAULT_DAYS_AHEAD", 60))),
            default_duration_minutes=max(30, min(1440, _int("DEFAULT_EVENT_DURATION_MINUTES", 240))),
            default_start_anchor=anchor,
            enable_poster_art=_bool("ENABLE_POSTER_ART", True),
            cache_ttl_seconds=max(60, _int("CACHE_TTL_SECONDS", 900)),
            log_level=os.getenv("LOG_LEVEL", "INFO").strip().upper() or "INFO",
            enable_predictions=_bool("ENABLE_PREDICTIONS", True),
            data_dir=os.getenv("DATA_DIR", "data").strip() or "data",
            model_dir=os.getenv("MODEL_DIR", "models").strip() or "models",
            stats_refresh_hours=max(1, _int("STATS_REFRESH_HOURS", 24)),
            status_host=os.getenv("STATUS_HOST", "127.0.0.1").strip() or "127.0.0.1",
            status_port=max(0, min(65535, _int("STATUS_PORT", 8788))),
            log_dir=_log_dir(os.getenv("LOG_DIR", ""), os.getenv("DATA_DIR", "data").strip() or "data"),
            enable_news=_bool("ENABLE_NEWS", True),
            reddit_client_id=os.getenv("REDDIT_CLIENT_ID", "").strip(),
            reddit_client_secret=os.getenv("REDDIT_CLIENT_SECRET", "").strip(),
            reddit_subreddit=os.getenv("REDDIT_SUBREDDIT", "MMA").strip().removeprefix("r/") or "MMA",
            reddit_flairs=tuple(
                flair.strip() for flair in os.getenv("REDDIT_FLAIRS", "news").split(",") if flair.strip()
            ) or ("news",),
            reddit_user_agent=os.getenv("REDDIT_USER_AGENT", "").strip() or REDDIT_USER_AGENT,
        )


def _log_dir(raw: str, data_dir: str) -> str:
    raw = raw.strip()
    if raw.lower() in ("off", "none", "0", "false"):
        return ""
    return raw or os.path.join(data_dir, "logs")
