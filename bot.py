"""Entry point. Run with: python bot.py"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

import discord

from ufcbot.bot import UFCBot
from ufcbot.config import Config
from ufcbot.instance import AlreadyRunning, InstanceLock

# The log file is kept to LOG_FILE_BYTES a file and LOG_FILES files, so about
# 50 MB at most: weeks of an ordinary bot, and at least one whole card night.
LOG_FILE_BYTES = 10 * 1024 * 1024
LOG_FILES = 5


def configure_logging(level: str, log_dir: str = "") -> None:
    discord.utils.setup_logging(level=getattr(logging, level, logging.INFO))
    logging.getLogger("discord.http").setLevel(logging.WARNING)
    logging.getLogger("discord.gateway").setLevel(logging.WARNING)
    if not log_dir:
        return
    # Also to a file on the data volume. `docker logs` only reaches back to the
    # container's start, and every deploy starts a new container, so without
    # this a deploy is also the end of every log from before it.
    try:
        Path(log_dir).mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(
            Path(log_dir) / "bot.log", maxBytes=LOG_FILE_BYTES, backupCount=LOG_FILES, encoding="utf-8"
        )
    except OSError as exc:  # a log file is worth having, never worth not starting over
        logging.getLogger(__name__).warning("Not logging to a file in %s: %s", log_dir, exc)
        return
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)-8s %(name)s: %(message)s"))
    logging.getLogger().addHandler(handler)


async def main() -> None:
    try:
        config = Config.load()
    except RuntimeError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc

    configure_logging(config.log_level, config.log_dir)

    lock = InstanceLock(Path(config.database_path).with_suffix(".lock"))
    try:
        lock.acquire()
    except AlreadyRunning as exc:
        logging.getLogger(__name__).error("%s", exc)
        raise SystemExit(1) from None

    bot = UFCBot(config)
    try:
        await bot.start(config.token)
    except discord.LoginFailure:
        logging.getLogger(__name__).error(
            "Discord rejected the token. Check DISCORD_TOKEN in your .env file."
        )
        raise SystemExit(1) from None
    finally:
        if not bot.is_closed():
            await bot.close()


if __name__ == "__main__":
    # Ctrl+C is how this is meant to be stopped, so it exits quietly.
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(main())
