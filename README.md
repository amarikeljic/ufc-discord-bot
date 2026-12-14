# UFC Discord Bot

A Discord bot for UFC fans. It follows the UFC calendar, shows fight cards and exact
ufcstats.com fighter stats, predicts every fight with a machine learning model, posts
live round-by-round coverage during cards, and keeps a public record of how its picks
have done.

## Features

- **Fight cards and schedule.** Upcoming cards, full fight cards, results and venues.
- **Fighter cards.** Three pages behind one command. The first is the page ESPN itself
  leads with — both records, division, bio, gym, headshot — plus the bot's rating and
  where it places them. Behind buttons: the career numbers ufcstats.com publishes, and
  the full fight history, which is the only page that knows about the fights before the
  UFC. Patricio Pitbull reads 38-9 professionally and 2-2 in the UFC, and the ratings
  have only ever seen the second number.
- **Predictions.** Win probability for any matchup, plus how the fight is likely to end:
  KO/TKO, submission, unanimous or split decision, with the likeliest finishing technique.
- **Picks board.** One auto-updating message per upcoming card with every pick and the
  method it is likely to come by. The few it cannot call — both men new, with no record
  anywhere — are named rather than dropped, so the card reads as complete. Picks
  lock when the card starts and are graded afterwards. No betting lines: those belong in
  pick'em.
- **Scorecard.** A running record of the model's accuracy, split by confidence, with the
  betting favourites' record over the same fights as a benchmark. It sits at the foot of
  the picks channel, because "should I believe any of this" is a question asked while
  reading the picks.
- **Live coverage.** During a card: a preview as fighters walk out, with both fighters'
  tale of the tape and career stats, then stats after every round, and the official
  result with judges' scores. Previews and results include a side-by-side headshot
  graphic. Each card gets its own thread in the live channel with all of it. The post
  the thread hangs off shows which fight is on and which round, or the break between two.
  A result redraws the picks and pick'em boards at once, so nothing on screen disagrees
  with the live channel.
- **Card recap.** Once a card's last fight is graded, the post the card's thread hangs off
  becomes its recap: every result with how it ended, the model's record on the card, the
  biggest upset by the closing odds, and pick'em's top three and best pick on the card.
- **News.** Posts r/MMA flairs as news, as they are flaired, in the live channel: where
  the scoops from X and Instagram turn up within minutes. Only headlines that say "UFC",
  name a big UFC figure such as Dana White, or name a fighter go up, and a story posted
  again is skipped. Each links its source and the Reddit thread. Needs no Reddit account.
- **Card changes.** A fight coming off the card, a short-notice replacement or a bout
  added late is announced once upstream has said it twice — about an hour after it shows
  up, days before the card if that is when it happens. ESPN flips a bout between two
  readings and back again often enough that reporting the first sighting meant announcing
  changes that never happened. Replacements are also written down with how much warning the fighter had:
  nothing reads that yet, but no public dataset records it and the bot is already
  watching, so it is a model input next season that cannot be bought today.
- **Ratings moves.** When a division's board changes, the move is announced with the
  reason: in, out, up or down, after a win, a loss, a long layoff, or results around them.
- **Pick'em.** Members pick winners for the next UFC card from a private menu. A right
  pick scores what a 100-point bet would win at those odds, so
  underdogs pay more; a wrong pick costs 100 points. The channel keeps an all-time
  leaderboard and one for the card being fought, and both show what the model and the
  favourites scored on the same fights, so you can see whether you beat them.
- **Ratings.** A board per division and a pound-for-pound board. Everyone starts level and
  a win moves it by how good the fighter beaten was. A rating fades once a fighter has
  been out over a year, every fighter gets a place of their own, and two on the same
  number go to whoever showed it most recently. A fighter who changes division is on
  both boards and carries part of their rating into the new one, and anyone 35 or older
  who lost two of their last four, not all of them for a belt, is left off as past
  their prime. At any age, three losses in the last four is off as well. A win by finish
  counts 1.3 times a decision. Pound for pound adds what a fighter earned in each
  division, a second division counting by the fights there, full at six. The model walks its own copy of this
  rating at a different learning rate; the boards are not what it trains on.
- **Discord scheduled events.** Every upcoming card mirrored into your server's events,
  and ended as soon as the card's last result is in rather than hours later. A card with
  nobody named yet is left off until a fighter is announced.

## Commands

| Command | What it does |
| --- | --- |
| `/ufc results [event]` | Results from the latest or a named card |
| `/ufc fighter <name>` | Fighter profile, career stats and fight history |
| `/ufc predict <a> <b> [rounds] [title]` | Head-to-head prediction |
| `/ufc predictions [event]` | Picks for every fight on a card |
| `/ufc breakdown <a> <b> [rounds] [division]` | A written breakdown: styles, the numbers that matter, how it goes |
| `/ufc pickem stats [member]` | Points, rank, win rate and card history |
| `/ufc pickem picks <event>` | Everyone's picks for one card, fight by fight |
| `/ufc server` | Latency, uptime, memory and how current the data is |
| `/ufc channels set` | Choose channels for picks, schedule, live coverage, pick'em and ratings |
| `/ufc channels refresh` / `clear` | Update every board now, or stop maintaining them |
| `/ufc sync enable` / `disable` / `now` / `status` / `settings` | Discord scheduled events |
| `/ufc model refresh` | Download new data and retrain (bot owner only) |
| `/ufc void <fight> [undo]` | Void one fight in pick'em: every point won or lost on it goes back to 0 (Administrator only) |

The `channels` commands need **Manage Server**, the `sync` commands need **Manage Events**
and `/ufc void` needs **Administrator**. The bot checks these itself on every use: Discord
only enforces command permissions on a top-level command, and these all sit under `/ufc`,
so everyone can see them in the command list but only members with the permission can
run them.

**Voiding a fight.** `/ufc void` is for a fight whose result should not count, such
as one stopped by a mistake or overturned later. Start typing either fighter or the card
and pick the fight from the list; misspellings are forgiven. Every pick on it, right or
wrong, then scores 0 in this server, and the leaderboards are redrawn. What each pick
scored before is kept, so running it again with `undo: True` puts back exactly what was
there. Only a fight that has locked can be voided: before that, picks on it can still
change, and a fight that comes off the card is voided automatically.

Upcoming cards, the schedule and the pick'em board and leaderboard are not commands: they
are the auto-updating boards in the channels set by `/ufc channels set`. Picks are made
with the buttons on the pick'em board.

## Setup

Requires Python 3.13. `pip install -r requirements.txt` installs the exact versions in
`constraints.txt`, which are the ones the bot is built and tested with.

**1. Create a Discord application.** At <https://discord.com/developers/applications>,
create an application, open the **Bot** tab and copy the token. No privileged intents
are needed.

**2. Invite the bot** with the `bot` and `applications.commands` scopes and the
permissions Manage Events, View Channel, Send Messages, Embed Links, Attach Files, Create
Public Threads and Send Messages in Threads (the last two are for the live thread per card):

```
https://discord.com/api/oauth2/authorize?client_id=YOUR_APP_ID&permissions=317827632128&scope=bot%20applications.commands
```

**3. Install.**

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate    macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

Put your token in `.env`. While testing, set `DEV_GUILD_IDS` to your server's ID so
commands appear immediately instead of within an hour.

**4. Train the model (optional).**

```bash
python -m ufcbot.tools.train
```

This downloads the fight dataset (about 10 MB) and trains the model in a minute or two.
If you skip it, the bot does the same shortly after starting, in a process of its own.

**5. Run.**

```bash
python bot.py
```

**6. Set up channels** in your server, for example:

```
/ufc channels set predictions:#fight-picks schedule:#fight-calendar live:#fight-night pickem:#pickem rankings:#bot-rankings
/ufc sync enable
```

### Deploying

Pushing to `main` is the deploy, on a self-hosted runner; see
`.github/workflows/deploy.yml`. It lints and runs the tests, builds the image on a freshly
pulled base, and swaps the container. The new container has 90 seconds to answer
`/healthz`; if it does not, its last log lines go into the job's output and the image that
was running before (kept as `ufc-discord-bot:previous`) is started again.

The container runs as uid 1000, the owner of the data directory on the host, and with
`no-new-privileges`. It keeps nothing of its own, so two settings in the server's `.env`
have to point inside the mounted volume or a deploy throws them away with the old
container:

```
DATABASE_PATH=/app/data/ufcbot.sqlite3
MODEL_DIR=/app/data/models
```

The database is the only thing here that cannot be rebuilt — every member's picks, points
and leaderboard history — and it defaults to a path that is *not* on the volume.

Logs go to `docker logs` and to `data/logs/bot.log` (10 MB a file, five kept), which
survives a redeploy. Every message the bot sends, edits or deletes in a channel gets a
line there from `ufcbot.audit`, naming the channel, the message and its title.

The hand-run jobs are in `ufcbot/tools` and run inside the container:

```bash
docker exec ufc-discord-bot python -m ufcbot.tools.careers
```

## Configuration

All settings live in `.env`; see `.env.example` for descriptions.

| Variable | Default | Meaning |
| --- | --- | --- |
| `DISCORD_TOKEN` | required | Bot token |
| `DEV_GUILD_IDS` | empty | Servers where commands register instantly |
| `DATABASE_PATH` | `ufcbot.sqlite3` | SQLite database file |
| `DEFAULT_DAYS_AHEAD` | `60` | How far ahead to track cards |
| `DEFAULT_EVENT_DURATION_MINUTES` | `240` | Length of each scheduled event |
| `DEFAULT_START_ANCHOR` | `main_card` | Scheduled events start at `main_card` or `prelims` |
| `ENABLE_POSTER_ART` | `true` | Attach poster art to scheduled events |
| `CACHE_TTL_SECONDS` | `900` | How long API responses are cached |
| `ENABLE_PREDICTIONS` | `true` | Stats, predictions and picks |
| `DATA_DIR` / `MODEL_DIR` | `data` / `models` | Dataset and trained model locations |
| `STATS_REFRESH_HOURS` | `24` | How often to check for new fight data |
| `LOG_LEVEL` | `INFO` | Logging verbosity |
| `LOG_DIR` | `logs` in `DATA_DIR` | Where the rotating log file goes; `off` for the console only |
| `BACKUP_DIR` | empty | Where to copy the database after each card; empty for no copies |
| `ENABLE_NEWS` | `true` | The r/MMA news feed, read from Reddit's public feed |
| `REDDIT_CLIENT_ID` / `REDDIT_CLIENT_SECRET` | empty | Optional Reddit "script" app, for looser rate limits |
| `REDDIT_SUBREDDIT` / `REDDIT_FLAIRS` | `MMA` / `news` | Where news comes from, and which post flairs count |

The news feed's first check only records what is already on the subreddit, so turning
it on posts nothing old.

## Data sources

- **ESPN's public MMA API:** calendar, fight cards, fighter profiles, results,
  play-by-play, fight stats and judges' scores.
- **[Polymarket](https://gamma-api.polymarket.com):** odds for every fight. No account or
  API key is needed.
- **[Greco1899/scrape_ufc_stats](https://github.com/Greco1899/scrape_ufc_stats):**
  round-by-round fight statistics and fighter measurements from ufcstats.com.
- **TheSportsDB:** optional event poster art.
- **Reddit:** news from r/MMA, through its public feed. No account is needed.

These are unofficial sources whose formats can change. Failures are logged and the bot
keeps running without the affected feature.


## More

- [How it works](docs/how-it-works.md): update schedule, pick'em scoring, the odds, the
  prediction model and how it is tested, the ratings boards, live coverage, breakdowns,
  card changes, and memory.
- [Development](docs/development.md): project structure and the tests.

## Troubleshooting

**Commands don't appear.** Global commands can take up to an hour. Set `DEV_GUILD_IDS`
for instant registration, and check the bot was invited with `applications.commands`.

**"Another copy of the bot is already running."** Only one copy can use a database at a
time. Stop the other one first.

**"The model is still downloading data and training."** First start takes a minute or
two. Run `python -m ufcbot.tools.train` beforehand to skip the wait.

**A fighter has no pick or stats.** A debutant used to leave the model nothing to work
from, because every input came from a UFC record. The professional graph changed that: a
fighter with no UFC history still carries a rating earned everywhere else, so one newcomer
is answerable. On the 2024-onward holdout a fight with a debutant on one side comes out at
62.5% accuracy, against 65.0% between two established men.

Both men new is a different matter. Those land at exactly 50.0% over the fifty such fights,
and the model is no less confident for it, so a pick would be stated as firmly as any other
and wrong half the time. Those still appear on the board in their place on the card,
reading "nobody here has a record to go on" instead of a pick — as does any fight where
neither name is recognised at all.

**A card still shows a fight that was changed.** Fight cards come from ESPN, which can be
a day or more behind on withdrawals and replacements. The boards follow within about an
hour of ESPN updating; `/ufc channels refresh` only helps once it has.

**Something happened in a channel and you want to know what.** Every message the bot sends,
edits or deletes is logged with its channel and title. On the server:

```bash
grep ufcbot.audit data/logs/bot.log | tail -50
```

**A command says something went wrong.** The error and its traceback are in the log
under the command's name.
