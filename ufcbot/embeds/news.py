"""A news story from Reddit: the headline, where it came from, and the thread."""

from __future__ import annotations

import discord

from ..sources.reddit import RedditPost
from ..util import truncate

REDDIT_ORANGE = discord.Colour.from_str("#FF4500")


def news_embed(post: RedditPost, subreddit: str) -> discord.Embed:
    """The headline links to the source -- the article, the X or Instagram post --
    and the thread is linked underneath. A text post has only the thread."""
    source = post.url if post.url and not post.is_self else post.thread
    embed = discord.Embed(title=truncate(post.title, 256), url=source, colour=REDDIT_ORANGE)
    links = []
    if source != post.thread:
        links.append(f"[Source · {post.domain or 'link'}]({source})")
    links.append(f"[r/{subreddit} thread]({post.thread})")
    embed.description = " · ".join(links)
    if post.image:
        embed.set_image(url=post.image)
    embed.set_footer(text=f"📰 r/{subreddit}" + (f" · {post.flair}" if post.flair else ""))
    embed.timestamp = post.created
    return embed
