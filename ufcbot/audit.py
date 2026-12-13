"""One log line for every message the bot sends, edits or deletes in a channel.

Wrapped around discord.py's own HTTP calls rather than written at each place
that posts, because there are a dozen of those and the point is to see all of
them -- including the ones nobody remembers adding. A board that flashes, a
reminder that appears and vanishes, a notice posted twice: each leaves a line
saying which channel, which message, and what it was titled.

Interaction replies go back through the interaction's own webhook and are not
seen here, which is right: they answer a person who asked, and are logged as the
command that ran.
"""

from __future__ import annotations

import functools
import json
import logging
from typing import Any

log = logging.getLogger("ufcbot.audit")


def _describe(params: Any) -> str:
    """The title of the first embed, or the start of the text, from a send or edit."""
    payload = getattr(params, "payload", None)
    if payload is None:
        for part in getattr(params, "multipart", None) or ():
            if part.get("name") == "payload_json":
                try:
                    payload = json.loads(part.get("value") or "{}")
                except (TypeError, ValueError):
                    payload = None
                break
    if not isinstance(payload, dict):
        return ""
    embeds = payload.get("embeds") or []
    title = embeds[0].get("title") if embeds and isinstance(embeds[0], dict) else None
    content = payload.get("content")
    bits = []
    if content:
        bits.append(repr(content[:40]))
    if title:
        bits.append(repr(title[:60]))
    return " ".join(bits)


def install(client) -> None:
    """Wrap ``client.http`` so every channel message write is logged. Once only."""
    http = client.http
    if getattr(http, "_ufcbot_audited", False):
        return

    def where(channel_id) -> str:
        channel = client.get_channel(int(channel_id))
        name = getattr(channel, "name", None)
        guild = getattr(channel, "guild", None)
        place = f"#{name}" if name else f"channel {channel_id}"
        return f"{place} (guild {guild.id})" if guild is not None else place

    send, edit, delete, bulk = http.send_message, http.edit_message, http.delete_message, http.delete_messages

    @functools.wraps(send)
    async def send_message(channel_id, *, params, **kwargs):
        message = await send(channel_id, params=params, **kwargs)
        log.info("Sent %s in %s %s", message.get("id") if isinstance(message, dict) else "?", where(channel_id), _describe(params))
        return message

    @functools.wraps(edit)
    async def edit_message(channel_id, message_id, *, params, **kwargs):
        result = await edit(channel_id, message_id, params=params, **kwargs)
        log.info("Edited %s in %s %s", message_id, where(channel_id), _describe(params))
        return result

    @functools.wraps(delete)
    async def delete_message(channel_id, message_id, *, reason=None, **kwargs):
        result = await delete(channel_id, message_id, reason=reason, **kwargs)
        log.info("Deleted %s in %s", message_id, where(channel_id))
        return result

    @functools.wraps(bulk)
    async def delete_messages(channel_id, message_ids, *, reason=None, **kwargs):
        result = await bulk(channel_id, message_ids, reason=reason, **kwargs)
        log.info("Deleted %d messages in %s: %s", len(message_ids), where(channel_id), ", ".join(map(str, message_ids)))
        return result

    http.send_message = send_message
    http.edit_message = edit_message
    http.delete_message = delete_message
    http.delete_messages = delete_messages
    http._ufcbot_audited = True
