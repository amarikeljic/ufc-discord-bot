"""MMA news from Reddit: the posts r/MMA flairs as news, put up in each server's live channel.

r/MMA is where scoops from X and Instagram turn up within minutes, reposted by
its readers, and its news flair already sorts them from the highlights, memes
and discussion threads. On top of that a post is only put up when:

* its flair is one of the configured ones (news, by default);
* its title says "UFC", names one of the sport's big non-fighter names, or
  names a fighter -- anyone in the fight dataset or booked on an upcoming card,
  by full name, since surnames alone are too often ordinary words;
* it is not the same story as one put up in the last few hours: the same
  fighters named, or a headline that reads nearly the same.

Nothing waits on upvotes, so a story goes up as soon as it is flaired.

The first look at a subreddit only records what is already there. Otherwise a
fresh database, or the first deploy, would post the last hundred stories at once.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Iterable
from datetime import UTC, datetime, timedelta
from difflib import SequenceMatcher

import discord

from ..embeds.news import news_embed
from ..sources.reddit import RedditClient, RedditPost
from ..storage import Storage
from ..util import normalise
from .cardwatch import news_channel

log = logging.getLogger(__name__)

# Said in the title, a post is about the UFC even with no fighter in it.
BIG_NAMES = (
    "ufc",
    "dana white",
    "hunter campbell",
    "mick maynard",
    "sean shelby",
    "zuffa",
    "tko group",
    "ari emanuel",
    "mark shapiro",
    "joe rogan",
    "jon anik",
    "contender series",
)
# The same fighters named again inside this long is the same story.
DUPLICATE_WINDOW = timedelta(hours=6)
# Headlines this alike are the same story, fighters or not.
SAME_HEADLINE = 0.75
# Older than this when first seen -- the bot was down -- and it is not news now.
FRESH_FOR = timedelta(hours=6)
SEEN_KEPT = timedelta(days=7)


class FighterNames:
    """Full fighter names found in a headline."""

    def __init__(self, names: Iterable[str]) -> None:
        self._names: dict[str, str] = {}
        for name in names:
            key = normalise(name)
            if len(key.split()) >= 2:
                self._names.setdefault(key, name)
        self._longest = max((len(key.split()) for key in self._names), default=0)

    def __len__(self) -> int:
        return len(self._names)

    def find(self, text: str) -> set[str]:
        """Each fighter named in ``text``, as the dataset spells them."""
        words = normalise(text).split()
        found: set[str] = set()
        for size in range(2, self._longest + 1):
            for start in range(len(words) - size + 1):
                key = " ".join(words[start : start + size])
                if key in self._names:
                    found.add(self._names[key])
        return found


def mentions_big_name(title: str) -> bool:
    padded = f" {normalise(title)} "
    return any(f" {name} " in padded for name in BIG_NAMES)


def flair_matches(flair: str | None, wanted: Iterable[str]) -> bool:
    """Whether a post's flair is one of ``wanted``, ignoring case, emoji and punctuation."""
    words = set(re.findall(r"[a-z]+", (flair or "").lower()))
    return any(set(want.lower().split()) <= words for want in wanted if want.strip())


def same_story(title: str, fighters: frozenset[str], recent: list[tuple[str, frozenset[str]]]) -> bool:
    """Whether ``title`` repeats a story already put up: the same fighters named,
    both sides of a matchup named again by surname ("Aspinall and Jones agree
    terms" after "Jon Jones vs. Tom Aspinall booked"), or nearly the same words.

    One fighter named again is not enough: "Jones injured" after "Jones booked"
    is the next piece of news, not the same one."""
    headline = normalise(title)
    words = set(headline.split())
    for other_title, other_fighters in recent:
        if fighters and fighters == other_fighters:
            return True
        if len(other_fighters) >= 2 and all(normalise(name).split()[-1] in words for name in other_fighters):
            return True
        if SequenceMatcher(None, headline, normalise(other_title)).ratio() >= SAME_HEADLINE:
            return True
    return False


class NewsFeed:
    def __init__(
        self,
        reddit: RedditClient,
        storage: Storage,
        *,
        subreddit: str = "MMA",
        flairs: Iterable[str] = ("news",),
        names: Callable[[], Iterable[str]] = lambda: (),
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.reddit = reddit
        self.storage = storage
        self.subreddit = subreddit
        self.flairs = tuple(flairs)
        self.names = names
        self.clock = clock or (lambda: datetime.now(UTC))
        self._flairs_logged = False

    async def poll(self) -> list[RedditPost]:
        """Read the subreddit and return the posts to put up, recording every one looked at."""
        posts = await self.reddit.newest(self.subreddit)
        if not self._flairs_logged:
            # Said once a run, so the flair setting can be checked against what
            # the subreddit actually uses.
            seen = sorted({post.flair for post in posts if post.flair})
            log.info("r/%s flairs in its newest posts: %s", self.subreddit, ", ".join(seen) or "none")
            self._flairs_logged = True
        if not await self.storage.news_any_seen():
            for post in posts:
                await self.storage.save_news_post(post.id, post.title, [], posted=False)
            log.info("News feed started on r/%s; %d existing posts recorded, none posted", self.subreddit, len(posts))
            return []

        seen = await self.storage.news_seen([post.id for post in posts])
        now = self.clock()
        fighters = FighterNames([*self.names(), *await self.storage.card_fighter_names()])
        recent = await self.storage.news_posted_since(now - DUPLICATE_WINDOW)
        chosen: list[RedditPost] = []
        for post in posts:
            if post.id in seen:
                continue
            named = frozenset(fighters.find(post.title))
            wanted = (
                now - post.created <= FRESH_FOR
                and flair_matches(post.flair, self.flairs)
                and (bool(named) or mentions_big_name(post.title))
                and not same_story(post.title, named, recent)
            )
            await self.storage.save_news_post(post.id, post.title, list(named), posted=wanted)
            if wanted:
                chosen.append(post)
                recent.append((post.title, named))
        await self.storage.prune_news(now - SEEN_KEPT)
        return chosen

    async def publish(self, guild: discord.Guild, settings, posts: list[RedditPost]) -> int:
        """Put the posts up in this server's live channel. Returns how many went up."""
        channel = news_channel(guild, settings)
        if channel is None:
            return 0
        sent = 0
        for post in posts:
            try:
                await channel.send(embed=news_embed(post, self.subreddit))
                sent += 1
            except discord.HTTPException as exc:
                log.warning("Could not post news in guild %s: %r", guild.id, exc)
        return sent
