"""Who may run a command, and what a person sees when one fails.

Discord only reads ``default_permissions`` and ``guild_only`` on a top-level
command. On a subcommand group such as ``/ufc channels`` they are dropped before
they reach Discord, so they hide nothing and restrict nobody: until these checks
every member could repoint the boards or run a sync. The checks here run in the
bot itself, on every call, which is the only place a subcommand can be held to
a permission.

``on_command_error`` is the tree's error handler. Without one, a command that
fails after it has started "thinking" leaves the person looking at "The
application did not respond", and the error only reaches the log as discord.py's
own traceback.
"""

from __future__ import annotations

import logging
from collections.abc import Callable

import discord
from discord import app_commands

log = logging.getLogger(__name__)


class NotAllowed(app_commands.CheckFailure):
    """A check that failed, with the sentence to show the person."""


# What Discord's own settings call them, where that differs from the API name.
_SHOWN_AS = {"manage_guild": "Manage Server"}


def _names(permissions: dict[str, bool]) -> str:
    return " and ".join(_SHOWN_AS.get(name, name.replace("_", " ").title()) for name in permissions)


def in_guild() -> Callable:
    """Only inside a server. For commands about a server's own boards and points."""

    def predicate(interaction: discord.Interaction) -> bool:
        if interaction.guild is None:
            raise NotAllowed("That command only works inside a server.")
        return True

    return app_commands.check(predicate)


def require(**permissions: bool) -> Callable:
    """Inside a server, and only for members who hold every one of ``permissions``.

    Read from the member's permissions in the channel the command was run in.
    Administrator passes any of them, as it does everywhere in Discord."""
    wanted = discord.Permissions(**permissions)

    def predicate(interaction: discord.Interaction) -> bool:
        if interaction.guild is None:
            raise NotAllowed("That command only works inside a server.")
        held = interaction.permissions
        if not (held.administrator or held >= wanted):
            raise NotAllowed(f"You need the {_names(permissions)} permission to do that.")
        return True

    return app_commands.check(predicate)


async def on_command_error(interaction: discord.Interaction, error: app_commands.AppCommandError) -> None:
    """Tell the person, in a message only they can see, and log anything unexpected."""
    if isinstance(error, app_commands.CheckFailure):
        message = str(error) or "You can't use that command here."
    elif isinstance(error, app_commands.CommandOnCooldown):
        message = f"Try again in {error.retry_after:.0f}s."
    else:
        original = getattr(error, "original", error)
        name = interaction.command.qualified_name if interaction.command else "?"
        log.error("/%s failed for user %s in guild %s", name, interaction.user.id, interaction.guild_id, exc_info=original)
        message = "Something went wrong with that command. It has been logged."
    try:
        if interaction.response.is_done():
            await interaction.followup.send(message, ephemeral=True)
        else:
            await interaction.response.send_message(message, ephemeral=True)
    except discord.HTTPException:
        pass  # the interaction expired; the log has it
