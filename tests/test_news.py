"""The r/MMA news feed: which posts go up, which are the same story, and how they look."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from ufcbot.embeds.news import news_embed
from ufcbot.features.news import FighterNames, NewsFeed, flair_matches, mentions_big_name, same_story
from ufcbot.sources.reddit import RedditPost, parse_post

NOW = datetime(2026, 12, 14, 18, 0, tzinfo=UTC)
FIGHTERS = ["Jon Jones", "Tom Aspinall", "Alex Pereira", "Benoit Saint Denis", "King Green"]


def post(post_id: str, title: str, *, flair: str | None = "News", minutes_ago: int = 5, url: str = "https://x.com/arielhelwani/status/1") -> RedditPost:
    return RedditPost(
        id=post_id, title=title, flair=flair, url=url, permalink=f"/r/MMA/comments/{post_id}/x/",
        domain="x.com", created=NOW - timedelta(minutes=minutes_ago),
    )


class Reddit:
    def __init__(self, posts: list[RedditPost]) -> None:
        self.posts = posts

    async def newest(self, subreddit: str, **kwargs) -> list[RedditPost]:
        return list(self.posts)


def feed(storage, posts: list[RedditPost]) -> NewsFeed:
    return NewsFeed(Reddit(posts), storage, names=lambda: FIGHTERS, clock=lambda: NOW)


# -- the rules ------------------------------------------------------------------------

def test_fighters_are_found_by_full_name_only():
    names = FighterNames(FIGHTERS)
    assert names.find("Jon Jones vs. Tom Aspinall is finally booked") == {"Jon Jones", "Tom Aspinall"}
    assert names.find("Benoît Saint-Denis out of UFC 340") == {"Benoit Saint Denis"}, "accents and hyphens"
    assert names.find("Green light for the King of the cage") == set(), "surnames alone are ordinary words"


def test_ufc_and_the_big_names_count_without_a_fighter():
    assert mentions_big_name("UFC 340 moves to Abu Dhabi")
    assert mentions_big_name("Dana White on the Paramount deal")
    assert mentions_big_name("Hunter Campbell confirms the Contender Series dates")
    assert not mentions_big_name("Bellator champion signs with PFL")
    assert not mentions_big_name("Ufcfightpass?"), "a whole word, not part of one"


def test_flairs_match_ignoring_case_and_decoration():
    assert flair_matches("News", ["news"])
    assert flair_matches("📰 NEWS", ["news"])
    assert not flair_matches("Highlights", ["news"])
    assert not flair_matches(None, ["news"])


def test_the_same_story_is_the_same_fighters_or_nearly_the_same_headline():
    recent = [("Jon Jones vs. Tom Aspinall booked for UFC 340", frozenset({"Jon Jones", "Tom Aspinall"}))]
    assert same_story("Aspinall and Jones agree to fight at UFC 340", frozenset({"Jon Jones", "Tom Aspinall"}), recent)
    assert same_story("Aspinall and Jones agree terms", frozenset(), recent), "both named again by surname"
    assert not same_story("Jon Jones injured", frozenset({"Jon Jones"}), recent), "a new development is news"
    assert not same_story("Jones out, Pereira in", frozenset({"Alex Pereira"}), recent)
    assert same_story("UFC 340 moves to Abu Dhabi", frozenset(), [("UFC 340 moves to Abu Dhabi!", frozenset())])


# -- polling --------------------------------------------------------------------------

async def test_the_first_look_records_whats_there_and_posts_nothing(storage):
    first = feed(storage, [post("a", "UFC 340 moves to Abu Dhabi")])
    assert await first.poll() == []

    later = feed(storage, [post("a", "UFC 340 moves to Abu Dhabi"), post("b", "Alex Pereira vacates the title")])
    assert [p.id for p in await later.poll()] == ["b"]


async def test_only_new_flaired_ufc_news_goes_up_once(storage):
    await feed(storage, [post("seed", "seed")]).poll()
    posts = [
        post("news", "Jon Jones vs. Tom Aspinall booked for UFC 340"),
        post("again", "Aspinall and Jones agree terms for UFC 340"),
        post("meme", "UFC 340 poster is wild", flair="Fluff"),
        post("pfl", "PFL signs a Bellator champion"),
        post("stale", "Dana White announces a press conference", minutes_ago=60 * 7),
        post("dana", "Dana White: no rematch clause"),
    ]
    news = feed(storage, posts)

    assert [p.id for p in await news.poll()] == ["news", "dana"]
    assert await news.poll() == [], "nothing twice"


async def test_a_debutant_booked_on_a_card_counts_as_a_fighter(storage):
    from ufcbot.records import CardBout

    await storage.save_card_bouts("EV1", [CardBout("B1", (("1", "Newcomer Kid"), ("2", "Other Guy")), "Lightweight")])
    await feed(storage, [post("seed", "seed")]).poll()
    assert [p.id for p in await feed(storage, [post("n", "Newcomer Kid steps in on short notice")]).poll()] == ["n"]


# -- reading Reddit, and the post -------------------------------------------------------

def test_a_listing_entry_becomes_a_post_and_pinned_or_nsfw_ones_are_dropped():
    entry = {
        "id": "1abc", "title": "Pereira vacates", "link_flair_text": "News", "url": "https://x.com/a/status/1",
        "permalink": "/r/MMA/comments/1abc/pereira/", "domain": "x.com", "created_utc": NOW.timestamp(),
        "preview": {"images": [{"source": {"url": "https://preview.redd.it/x.jpg?a=1&b=2"}}]},
    }
    parsed = parse_post(entry)
    assert parsed.title == "Pereira vacates" and parsed.image.endswith("a=1&b=2") and parsed.created == NOW
    assert parse_post({**entry, "stickied": True}) is None
    assert parse_post({**entry, "over_18": True}) is None
    assert parse_post({**entry, "removed_by_category": "moderator"}) is None


def test_the_post_links_the_source_and_the_thread():
    embed = news_embed(post("a", "Alex Pereira vacates the title"), "MMA")
    assert embed.url == "https://x.com/arielhelwani/status/1"
    assert embed.description == (
        "[Source · x.com](https://x.com/arielhelwani/status/1) · "
        "[r/MMA thread](https://www.reddit.com/r/MMA/comments/a/x/)"
    )
    assert embed.footer.text == "📰 r/MMA · News"


def test_a_text_post_links_only_its_thread():
    text = RedditPost(id="t", title="UFC statement", flair="News", url="", permalink="/r/MMA/comments/t/x/",
                      domain="self.MMA", created=NOW, is_self=True)
    embed = news_embed(text, "MMA")
    assert embed.url == text.thread and embed.description == f"[r/MMA thread]({text.thread})"


class FakeResponse:
    status = 200

    def __init__(self, payload: dict) -> None:
        self.payload = payload

    async def json(self, **kwargs):
        return self.payload

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class FakeSession:
    def __init__(self, payload: dict) -> None:
        self.payload, self.asked = payload, []

    def get(self, url, **kwargs):
        self.asked.append((url, kwargs))
        return FakeResponse(self.payload)


async def test_without_an_app_the_public_feed_is_read_with_no_sign_in():
    from ufcbot.sources.reddit import RedditClient

    listing = {"data": {"children": [
        {"data": {"id": "b", "title": "Second", "created_utc": NOW.timestamp(), "permalink": "/r/MMA/comments/b/"}},
        {"data": {"id": "a", "title": "First", "created_utc": NOW.timestamp() - 60, "permalink": "/r/MMA/comments/a/"}},
    ]}}
    client = RedditClient(user_agent="test")
    session = FakeSession(listing)
    client._session_now = lambda: session

    posts = await client.newest("MMA")

    assert not client.signed_in
    ((url, kwargs),) = session.asked
    assert url == "https://www.reddit.com/r/MMA/new.json" and "Authorization" not in kwargs["headers"]
    assert [p.id for p in posts] == ["a", "b"], "oldest first"
