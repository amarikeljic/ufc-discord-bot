# Development

Where things are, and how they are tested. The [README](../README.md) has setup and
commands; [How it works](how-it-works.md) has the reasoning behind each part.

## Project structure

```
bot.py                  Start the bot, and set up logging to the console and a file
constraints.txt         The exact version of every package the bot is built with
ufcbot/
  bot.py                Bot setup and shared services
  config.py             Settings from .env
  instance.py           Prevents two copies running at once
  audit.py              Logs every message the bot sends, edits or deletes
  models.py             Event, Bout and Fighter
  records.py            The shapes stored and passed around: settings, picks, results
  util.py               Small helpers
  storage/              The SQLite database, one file per area
    __init__.py         Storage: every area below on one connection
    schema.py           Every table, index and added column
    base.py             Connecting, migrating, backups, guilds the bot has left
    settings.py         Guild settings and synced scheduled events
    predictions.py      The model's prediction ledger and the ratings boards
    cards.py            Each card's line-up as last seen, and short-notice swaps
    posts.py            The bot's own board messages and once-only notices
    live.py             Live coverage bookkeeping
    news.py             Reddit posts the news feed has looked at
    pickem.py           Picks, grading, voids and standings
    rows.py             Rows back into records
  tools/                Jobs run by hand: python -m ufcbot.tools.<name>
    train.py            Download fight data and train the model
    careers.py          Fetch professional careers from ESPN for the model
    evaluate.py         Score the model by rolling origin, and pick its Elo K
    odds.py             Fetch the sportsbook archive ESPN keeps for past cards
    benchmark.py        Score the model against the closing line
  cogs/
    ufc.py              Slash commands
    jobs.py             The two background loops
    guards.py           Permission checks, and what a person sees when a command fails
  sources/
    http.py             HTTP client with caching and retries
    espn.py             ESPN schedules, cards, fighters, odds and live data
    reddit.py           The newest posts on a subreddit, for the news feed
    posters.py          Poster art from TheSportsDB
  features/
    sync.py             Discord scheduled events
    tracking.py         Records picks before a card and grades them after
    channels.py         Every auto-updating board, and what it takes to move one
    live.py             Live fight coverage, a thread per card
    recap.py            The card recap, which replaces the live thread's header
    cardwatch.py        Spots and announces changes to upcoming cards
    news.py             r/MMA news: which posts go up, and which are repeats
    ratings.py          Spots and announces moves on the ratings boards
    pickem.py           Pick'em rules: scoring, locks, saving and grading picks
  ui/
    pickem.py           Pick'em buttons and the private picker
    fighter.py          The buttons under a fighter card
  embeds/
    common.py           Colours, limits and text helpers
    cards.py            Fight cards, the schedule and card changes
    fighters.py         The fighter card: overview, stats and fight history
    picks.py            Picks, prediction and scorecard embeds
    ratings.py          Ratings boards and their moves
    health.py           /ufc server, and what the bot says when something it depends on breaks
    events.py           Text for Discord scheduled events
    live.py             Live coverage embeds
    recap.py            The card recap
    news.py             A news story from Reddit
    pickem.py           Pick'em board, picker, leaderboard and stats
    images.py           Headshot matchup graphics
  stats/
    service.py          Stats and predictions, and running the refresh job
    worker.py           The refresh job: download, validate, rebuild, retrain
    dataset.py          Download and parse the ufcstats.com dataset
    career.py           Career totals and the ufcstats.com formulas
    techniques.py       Finish methods and techniques
    names.py            Match fighter names across sources
    features.py         Model inputs
    model.py            Training the winner and method models
    scorer.py           The trained model, compiled to run without scikit-learn
    strength.py         How good a fighter was, fitted from every fight at once
    graph.py            Every professional fight, not just the UFC ones
    rolling.py          Rolling-origin evaluation: every event scored once
    rankings.py         Division and pound-for-pound ratings boards
    prediction.py       A prediction and how it is put together
```

`dataset.py` and `model.py` are the only modules that use pandas and
scikit-learn, and only `worker.py` imports them. See
[Memory](how-it-works.md#memory) for why that matters.

`records.py` holds the dataclasses and `storage/` the database that reads and
writes them, so the embeds and the buttons can name a shape without importing a
SQLite driver and the schema behind it. `storage/schema.py` is the declaration on
its own -- what is stored, and the columns added since the first release --
because that is read to add a column, not to follow a query. The rest of
`storage/` is one class split by area into mixins that share one connection, so
the bot still imports a single `Storage`.

## Tests

```bash
pip install -r requirements-dev.txt
pytest
ruff check .
```

The deploy runs both and stops at the first failure, so neither a red test nor a lint
error reaches the server.

About 580 tests, a few seconds, no network and no Discord. One file per module it covers: they run against a real SQLite
database in a temporary directory and fight cards built by hand. Most of them are about
what happens when a card changes underneath the bot, because that is where the awkward
cases live -- a fighter replaced, a fight cancelled, a card that only half-loaded -- and
where a mistake either shows a pick for a fight nobody is having or throws away a card's
picks over one bad response.

| File | What it covers |
| --- | --- |
| `test_tracking.py` | When a stored pick still describes a real fight, and when it does not |
| `test_pickem.py` | Scoring, and voiding picks on fights that come off the card |
| `test_cardwatch.py` | Telling a real card change from a card that did not load |
| `test_stats.py` | Divisions, ratings, rankings, the compiled scorer's arithmetic, name matching |
| `test_live.py` | Which fights live coverage polls while a card is on, and the thread per card |
| `test_recap.py` | Where news goes, and the card recap |
| `test_news.py` | The r/MMA news feed: its filters, repeats and posts |
| `test_embeds.py` | Every board builds, stays inside Discord's limits and says the right thing |
| `test_channels.py` | What the publisher edits, re-sends and deletes; the leaderboards' lifecycle |
| `test_ratings.py` | How a ratings board is read as having moved |
| `test_espn.py` | Reading ESPN's feed, and the shapes where a field is missing |
| `test_storage.py` | The bookkeeping the rest of the bot trusts without checking; upgrades and pruning |
| `test_polymarket.py` | Reading a price, and the many markets that are not one |
| `test_cogs.py` | That the cogs only reach for helpers that exist |
| `test_http.py` | What the response cache keeps, and telling an outage from a bad afternoon |
| `test_images.py` | The headshot cache, the only thing the bot holds in megabytes |
| `test_util.py` | The small shared helpers |
| `test_admin.py` | The admin void and its undo, permission checks, the message log, and the guards on the loops, the publisher and shared requests |

The model is not retrained here -- that takes a minute and needs the dataset. Training
checks itself instead: it scores real fights through both the fitted model and the
compiled one and refuses to save a model whose compiled form disagrees.
