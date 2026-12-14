"""The newest posts on a subreddit, from Reddit's public feed or its API.

Without credentials this reads the subreddit's public JSON feed, the same
listing its RSS feed comes from but with each post's flair, which the news
filter needs. Reddit limits that to a few requests a minute per address; one
every three minutes is well inside it. Reddit stopped handing out API apps to
most accounts, so this is the normal way in.

With a "script" app's client id and secret it signs in as that app instead and
reads the API, which Reddit limits far more loosely. Either way it only ever
reads: it never signs in as a user and never posts anything.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from datetime import UTC, datetime

import aiohttp

from .http import HttpError

log = logging.getLogger(__name__)

TOKEN_URL = "https://www.reddit.com/api/v1/access_token"
API = "https://oauth.reddit.com"
PUBLIC = "https://www.reddit.com"
# Asked for again this long before Reddit says it runs out.
TOKEN_MARGIN = 60


@dataclass(frozen=True, slots=True)
class RedditPost:
    id: str
    title: str
    flair: str | None
    url: str
    """Where the post points: the article or the X post, or the thread itself for a text post."""
    permalink: str
    """The Reddit thread."""
    domain: str
    created: datetime
    image: str | None = None
    is_self: bool = False

    @property
    def thread(self) -> str:
        return f"https://www.reddit.com{self.permalink}"


def parse_post(data: dict) -> RedditPost | None:
    """One listing child's ``data``, or None for what is never news: pinned,
    NSFW or removed posts, and anything missing a title."""
    if data.get("stickied") or data.get("over_18") or data.get("removed_by_category"):
        return None
    title = (data.get("title") or "").strip()
    post_id = data.get("id")
    if not title or not post_id:
        return None
    image = None
    images = (data.get("preview") or {}).get("images") or []
    if images:
        image = (images[0].get("source") or {}).get("url")
    is_self = bool(data.get("is_self"))
    permalink = data.get("permalink") or f"/comments/{post_id}"
    return RedditPost(
        id=str(post_id),
        title=title,
        flair=(data.get("link_flair_text") or "").strip() or None,
        url=(data.get("url_overridden_by_dest") or data.get("url") or "") if not is_self else "",
        permalink=permalink,
        domain=data.get("domain") or "",
        created=datetime.fromtimestamp(float(data.get("created_utc") or 0), UTC),
        image=image,
        is_self=is_self,
    )


class RedditClient:
    def __init__(self, client_id: str = "", client_secret: str = "", *, user_agent: str, timeout: int = 20) -> None:
        self._auth = aiohttp.BasicAuth(client_id, client_secret) if client_id and client_secret else None
        self._user_agent = user_agent
        self._timeout = aiohttp.ClientTimeout(total=timeout)
        self._session: aiohttp.ClientSession | None = None
        self._token: str | None = None
        self._token_until = 0.0

    async def close(self) -> None:
        if self._session is not None and not self._session.closed:
            await self._session.close()
        self._session = None

    def _session_now(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(timeout=self._timeout, headers={"User-Agent": self._user_agent})
        return self._session

    async def _bearer(self) -> str:
        if self._token and time.monotonic() < self._token_until:
            return self._token
        try:
            async with self._session_now().post(
                TOKEN_URL, auth=self._auth, data={"grant_type": "client_credentials"}
            ) as response:
                if response.status != 200:
                    raise HttpError(f"Reddit refused the app's sign-in: {response.status}", answered=True)
                payload = await response.json(content_type=None)
        except (TimeoutError, aiohttp.ClientError) as exc:
            raise HttpError(f"Could not reach Reddit to sign in: {exc!r}") from exc
        token = payload.get("access_token")
        if not token:
            raise HttpError("Reddit's sign-in answer had no token", answered=True)
        self._token = token
        self._token_until = time.monotonic() + max(60, int(payload.get("expires_in") or 3600) - TOKEN_MARGIN)
        return token

    @property
    def signed_in(self) -> bool:
        return self._auth is not None

    async def newest(self, subreddit: str, *, limit: int = 100) -> list[RedditPost]:
        """The subreddit's newest posts, oldest first."""
        if self.signed_in:
            url = f"{API}/r/{subreddit}/new"
            headers = {"Authorization": f"Bearer {await self._bearer()}"}
        else:
            url = f"{PUBLIC}/r/{subreddit}/new.json"
            headers = {}
        try:
            async with self._session_now().get(
                url, params={"limit": str(limit), "raw_json": "1"}, headers=headers
            ) as response:
                if response.status == 401:
                    self._token = None  # expired early; the next poll signs in again
                if response.status != 200:
                    raise HttpError(f"{response.status} from {url}", answered=response.status < 500)
                payload = await response.json(content_type=None)
        except (TimeoutError, aiohttp.ClientError) as exc:
            raise HttpError(f"Could not read r/{subreddit}: {exc!r}") from exc
        children = ((payload or {}).get("data") or {}).get("children") or []
        posts = [parse_post(child.get("data") or {}) for child in children]
        return sorted((post for post in posts if post is not None), key=lambda post: post.created)
