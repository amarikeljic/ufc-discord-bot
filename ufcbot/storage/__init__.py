"""SQLite persistence: guild settings, event links, the prediction ledger, channel posts and live state.

One connection, one class, split by area so each part can be read on its own.
``Storage`` is all of them together and is the only name the bot imports.
"""

from __future__ import annotations

from .cards import CardStore
from .live import LiveStore
from .pickem import PickemStore
from .posts import PostStore
from .predictions import PredictionStore
from .settings import SettingsStore

__all__ = ["Storage"]


class Storage(SettingsStore, PredictionStore, CardStore, PostStore, LiveStore, PickemStore):
    """The bot's database."""
