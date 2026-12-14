# How it works

The reasoning behind each part of the bot: when it updates, how pick'em scores, where the
odds and the model come from, how the boards and breakdowns are built, and what it costs
to run. The [README](../README.md) has setup and commands.

## Update schedule

| What | How often |
| --- | --- |
| Live channel | Every 15 seconds during a card |
| Card recap | Once, when the card's last fight is graded |
| Picks, schedule and scorecard boards | On the hour, and the moment a live post goes out |
| Changes to upcoming cards | On the hour |
| Moves on the ratings boards | On the hour |
| Pick'em board shares | Eight seconds after the last pick |
| Fight day reminder | Once, twelve hours before the main card |
| Fight dataset and model | On the hour, and acted on only when it is due |
| Odds and fight card data | Cached for 10 and 15 minutes |
| Discord scheduled events | On the midnight Central pass; ended on the card's last result |

The two loops live in `cogs/jobs.py`, apart from the slash commands, because the two
answer to different things: a command answers a person and returns, a job answers a clock
and has to survive whatever it finds. Anything that happens once a day is a step of the
hourly pass rather than a loop of its own — mirroring the calendar runs on the one pass a
day that lands at midnight Central.

Everything but live coverage happens in one pass on the hour, in the
order the steps depend on each other: check for new fight data, grade what has finished,
then announce what changed and redraw the boards. New ratings are therefore announced and
drawn by the same pass that downloaded them. The pass is on the hour rather than on a
timer from start-up, so "last updated" means the same thing whether the bot was restarted
at noon or at half past, and it also runs once immediately on start-up so a restart does
not leave stale boards up until the hour.

Checking for fight data is not the same as downloading it. `STATS_REFRESH_HOURS` (24 by
default) is how long the bot waits between real checks; while it knows a card is missing
upstream it checks every hour instead, and an unchanged check is four conditional
requests that come back "not modified".

Boards are edited in place, and only when their content changes, so an unchanged refresh
makes no Discord API calls.

A change to a card — a withdrawal, a replacement, a bout added — reaches the boards
within about an hour and a quarter: up to fifteen minutes of cached card data, then the
next pass on the hour. What the boards cannot do is get ahead of ESPN, which is often a
day or more behind on short-notice changes. When a fight's two fighters are no longer the two
the pick was made for, the pick is dropped rather than shown against a fight that is not
happening.

## Pick'em scoring

A right pick scores what a 100-point bet would win at the odds. A wrong pick costs 100
points, favourite or underdog.

| Odds when you pick | Right | Wrong |
| --- | --- | --- |
| -290 favourite | +34 | -100 |
| -110 | +91 | -100 |
| +110 underdog | +110 | -100 |
| +235 underdog | +235 | -100 |

Points are locked in with the odds at the moment you pick; changing a pick uses the
new odds. The game runs on the next UFC card only, and the board turns over to it the
moment the last one ends — usually days before anyone has priced it. A fight with no line
yet is listed and says so, and cannot be picked until it has one; the rest of the card is
playable in the meantime. Each pick locks when that part of the card starts. Draws, no
contests and
cancelled fights are void, and so is a pick on a fighter who was replaced before the
bell: that fight never happened, so the pick scores nothing either way rather than
counting as a loss. A fight coming off the card is voided as soon as the bot sees it
go, rather than sitting in your picks as pending until the card is over.
Other members' picks stay hidden until the fight locks,
though the board shows the overall split. `/ufc pickem picks <event>` lays out a whole
card fight by fight afterwards: who backed whom, at what price, and what it scored them.
The channel holds three messages. None of them is ever deleted; they are edited in place,
and they keep their order:

| Message | What it is | Buttons |
| --- | --- | --- |
| **All Time Pick'em Leaderboard** | every card the bot has scored | — |
| **This / Last Card's Pick'em Leaderboard** | the card scored most recently | My picks |
| The card's pick'em board | whichever card is open now | Make your picks, My picks |

All three keep their place in the scrollback, because a message people scroll back to
should not move. The board is the part whose contents turn over, and a card ending is an
edit rather than a delete and a repost: the announcement that it happened is the fight-day
reminder and the results, which are posts of their own, so the board does not also need to
jump to the bottom to be noticed.

The board also redraws as people vote, so the share behind each fighter is current rather
than an hour old. A redraw is scheduled eight seconds after a pick and replaced by the next
one, so a member working down a twelve-fight card produces one edit once they stop, not
twelve along the way.

The card leaderboard is always about whichever card was scored most recently, so its title
turns over on its own. It reads **This Card's** from the moment the first fight of the card
being fought is graded, and goes back to **Last Card's** once the next card's board goes up
with nothing scored on it yet.

The turn happens on the last result rather than on the clock. When live coverage posts a
result it checks whether every fight on the card now has one, and if it does, the Discord
event for that card is ended there and then — within about a minute of the last fight,
instead of running on to the end time it was given days earlier. The pick'em board moves
on to the next card in the same pass.

## Fight day

Twelve hours before the **main card** — not the first bell, which can be four hours earlier
and would put the reminder at dawn — the pick'em channel says so once, with what is still
to come and how many people are playing.

It pings `@everyone`, and it is the one message where the bot allows a mention to notify,
because reaching the room is the whole point of it. Any fight that **changed** since the
board went up is named, since a pick made last week was made against a fighter who may not
be in the bout any more.

It is taken down again the moment the first fight starts -- the early prelims, or the
prelims on a card without them. By then it is no longer a reminder, it is a message
telling people to do something they can no longer do, sitting above the board that
matters. The time it comes down is stored with it and checked on every live tick, so it
goes within about fifteen seconds of the first bell, and follows the card if its start
moves after the reminder went up.

Each leaderboard ranks the same players three ways: **by points**, **by score** and **by
win rate**. They are not the same table. Backing every favourite wins often and loses
points and backing underdogs does the reverse, so points and score disagree; score and win
rate disagree because calling nine of twelve is a better share than calling twelve of
twenty-three. A single ranking hides whichever part of the game a player is good at.

The win rate table makes a player play before it ranks them: qualifying takes half as many
settled picks as the busiest player on the board, so one settled pick at 100% sits below
the line rather than on top of it. Half of the busiest rather than a fixed number, because
the same rule then means something on a card board and on the all-time one.

Both leaderboards also carry two extra lines at the foot, under no heading: what the model
scored on the same fights, and what backing every favourite would have scored. Neither is
ranked among the players. They pick every fight where a member picks the ones they like, and neither is
playing for anything, so ranking them would be scoring two different games together. They
are there to answer the only question a leaderboard cannot: not who is top, but whether
anyone is actually beating the bot. Only fights that were graded, ended with a winner and
had both prices count towards them, which is exactly the set a member could have played.

## Where the odds come from

Odds appear in pick'em, where they are what you are playing for, and on live coverage,
where they are the closing price on a fight about to happen. The picks board carries none:
it is the model's opinion, and a price next to it only invites the two to be confused.

All of them come from [Polymarket](https://gamma-api.polymarket.com). ESPN carries a
sportsbook line too, but not in time to be useful: checked across 63 bouts on ten
*upcoming* cards it priced one fight of thirteen on a numbered card and none at all on
Contender Series, where the market priced every one. UFC's official betting partner is
bet365, which publishes no public API and does not appear anywhere in ESPN's odds feed, so
it is not an option.

**ESPN's archive of cards that already happened is a different matter,** and the sentence
above was read as covering it for longer than it should have been. Once a card is over,
ESPN carries an opening and a closing moneyline for close to every bout on it — 1,062 of
them from 2024 on. That is no use to a live board and it is the whole basis of
`tools/benchmark.py` below, which is the only thing that could ever tell us whether the model is
any good. Coverage follows who ESPN was in business with rather than anything about the
fights: ESPN BET priced 2024 and 2025 almost completely, then shut down, so there is
nothing from January to August 2026, and DraftKings picks up from that September.

A prediction market price is a probability rather than a bookmaker's line: 0.545 means a
54.5% favourite, which reads as -120. Because the two sides sum to 1 it carries no
bookmaker margin, which makes it a fairer thing to stake pick'em points on than a price
built to take a cut.

Every pick is still stored with the price that stood when it was made, which is what lets
the scorecard and the pick'em leaderboards measure the model and the members against the
fighters the market favoured.

## The prediction model

Every decided UFC fight becomes a training example, built from both fighters' records
**as they stood before that fight**, so the model never sees information from the future.
Inputs include age, height, reach and stance; record, streaks and layoff; the ufcstats.com
career rates; knockdowns, control time and finish rates; and the differences between the
two fighters.

Two models work together. Logistic regression predicts the winner. A second model, a
blend of gradient boosting and logistic regression trained on how winners won, splits that
probability into KO/TKO, submission, unanimous decision and split decision. The likeliest finishing
technique comes from the winner's finishing history, how the opponent has been finished
before, and the league-wide rate.

**The model also rates fights that did not happen in the UFC.** ufcstats publishes UFC
fights, which is 8,935 of them, so a fighter arriving from anywhere else used to start level
with everyone — and a quarter of all fights have somebody the ratings had never seen. ESPN
publishes whole careers; walked as one Elo in date order that is **71,958 decided fights**,
and a debutant arrives with a rating earned against real opponents. It propagates, too:
beating someone who beat a UFC fighter carries through the graph, which no summary of a
record can say. Patricio Pitbull reads 1006 on the UFC rating, over two UFC fights, and 1303
across 47 professional ones.

Measured on rolling origin over 446 events, against the same model without it:

| | change in log loss | 95% interval | |
| --- | --- | --- | --- |
| fights with a debutant | −0.01114 | [−0.01731, −0.00517] | better |
| between established fighters | −0.00229 | [−0.00565, +0.00119] | no measurable change |
| overall | −0.00498 | [−0.00764, −0.00250] | better |

That split was measured when the cache held 56,078 decided fights, which was as far as the
crawl had been run by hand. It has since gone to closure at 71,958, and the overall figure
re-measured there is **−0.00547, 95% [−0.00918, −0.00183]**, 99.9% of draws — the same
answer. Nearly doubling the graph changed nothing measurable, because the fighters the extra
passes reach are four and five steps out from the UFC and barely touch the rating of anybody
the model is ever asked about.

For scale, the largest other change this model has had was −0.0015. Eight earlier designs
that summarised the same careers into columns all failed the same way — every one helped
debutants and hurt everybody else by about as much, netting to nothing. The difference is
that the rating system walks the fights instead of being told about them afterwards.

**The graph is selected on its outcome, and that bias is real.** A regional fight is in the
data because one of the two later reached the UFC, and fighters reach the UFC by winning, so
arrivals are selected for luck as well as skill. On UFC debuts the graph over-predicts the
winner by 3.4 points — and worst for the *longest* records outside, not the shortest:

| pro fights behind the rating | n | predicted | actual | gap |
| --- | --- | --- | --- | --- |
| 0–5 | 396 | 0.434 | 0.399 | +0.035 |
| 5–10 | 861 | 0.478 | 0.472 | +0.006 |
| 10–20 | 795 | 0.506 | 0.467 | +0.040 |
| 20+ | 217 | 0.534 | 0.415 | +0.120 |

Elo accumulates and regional opponents sit near the starting rating, so the longer somebody
fought out there the more inflation they bring. That is why the *count* of professional
fights is a feature beside the rating: it lets the model fit the discount rather than have
one imposed.

**The all-time boards ask for five UFC fights in the division.** The strength fit's shrinkage
is set by cross-validation on held-out bouts (0.25: 0.653 against 0.664 at 1.0, a clean
interior minimum), so it holds a short record back by exactly as much as the data supports
and no more. The minimum used to be twelve, as a stated preference for long careers, and it
cost the short great ones: Cormier, Rousey, Cyborg, Du Plessis and Topuria were all missing,
women's featherweight was one name long and women's flyweight thirteen. Samples from fifteen
down to two settled on five in December 2026. It lets those careers in and fills the women's
boards; below five, four-fight records start pushing out Liddell and Miesha Tate.

**The database is backed up at the end of each card if you say where.** `BACKUP_DIR` is
empty by default and nothing is written. Pointed somewhere, the pass that grades the last
bout on a card copies the database through SQLite's own backup rather than copying the file,
keeping the last eight. That distinction matters here: the write-ahead log has been eight
times the size of the database itself, and a copy that left it behind would be missing most
of the recent rows while looking like a backup. It is the one thing in the data directory
that cannot be rebuilt from upstream, and a volume is not a backup — point it off the host.

The end of a card rather than a fixed hour, because it is the one moment the database is
settled: every bout graded, every point awarded, nothing half-written. A nightly copy can
land between a fight being scored and the leaderboard being redrawn. The trade is the week
of picks made between one card and the next, which would not survive a restore — a lost week
of picks is an annoyance where a lost season of results is the bot.

`python -m ufcbot.tools.careers` builds the cache and is incremental — a first run is a few thousand
requests, afterwards a handful per card. **It goes round until nothing new is wanted**,
seven or eight passes from cold, because one pass is not the crawl: the regional opponents
are read out of the careers already cached, so an empty cache has none to read and the
first pass fetches the UFC fighters and the booked cards alone — about 2,700 of an
eventual 9,700. Their opponents are the whole point, and they only become visible once
those fights have been fetched, which is why it takes so many passes: each sees one step
further out than the last, and the frontier runs 2,723 down to about a hundred before it
settles. Stopped after one pass it leaves a UFC-only rating that largely repeats the one
the ledger already carries. It is a separate job because the refresh runs on a
timer and this does not belong on one. **The bot runs without it**: the two features go
constant and carry nothing. And none of it reaches the boards, which say UFC fights only and
still mean it.

Most of it is a job somebody runs, but **the booked fighters are topped up nightly**, as a
step of the midnight pass. That part cannot wait for a person: a fighter signed from outside
the UFC is missing until his debut is over. It is bounded at 40 careers a night so that a
cold cache cannot turn the housekeeping into the full crawl, and against a warm one it is a
handful of requests a week and usually none.

The careers cache is part of what the build is fingerprinted on, which is what makes that
work. It was not, and the consequence was quiet: `graph_standing` is written only when the
build rebuilds, and the build rebuilds when the dataset moves. The dataset moves when
results land. So a crawl that found a new signing on the Tuesday reached the picks board
after the card he was signed for, not before it. A crawl that finds anybody now changes the
digest, so the next refresh rebuilds and he is answerable in time. It costs one rebuild and
retrain per crawl that found somebody, which is right rather than merely affordable: when
the careers change, the features the model trains on change with them.

It asks about three sets of people, because the first two cannot see a debutant: everyone
with a UFC record, the regional opponents who keep coming up, and everyone booked on a card
that has not happened yet. That last set is the point of the whole thing — a crawl built out
of fights that already happened only learns a new signing exists once his debut is over, by
which time a rating for him is no use. Of 152 fighters booked across the next few months, 23
had no career cached. **Run it in the week before a card** and the debuts on it are
answerable. Those are taken by ESPN id off the card rather than by name, because a fighter
nobody has published before is exactly the kind of name a search fails to match.

A corner the card has not filled is skipped. ESPN gives `TBA` an athlete id and a fight
history like anybody else, so fetching one is how a placeholder accumulates a result from
every card it appears on and becomes a rated fighter called TBA — who the bot would then
pick, by name, to beat somebody real. The loader drops them too, so a cache that already has
one cannot produce it.

Ratings carry strength of schedule. Every fighter starts at 1000 and each result moves
both fighters by how surprising it was, so beating a contender is worth more than beating
a debutant, and a record built against nobody reads differently from the same record built
against contenders. The model sees each fighter's rating, the average rating of everyone
they have faced, the average of those they beat and those they lost to, and their best
win. It also sees which division the fight is at: heavyweights finish each other far more
often than flyweights and their fights turn on one punch.

A second rating is fitted only on how fights ended, scoring a stoppage as a win, being
stopped as a loss and a decision as half each, so the method model can see finishing power
against the durability it met.

It also knows whether these two have met before. Every other input describes a fighter, or
the gap between two of them, and reads a rematch exactly like two strangers — but the one
who won last time wins again **63% of the time**, measured across the 204 rematches in the
dataset where one fighter led the series. The previous meetings are stored once per pair
rather than once per fighter, and read as they stood before the fight in question, so a
snapshot never sees a meeting that had not happened yet.

Rematches are only 2.7% of fights, so this was never going to move the headline, and it
did not: on the holdout it is worth −0.06 percentage points of accuracy, which is half a
fight in 796. Measured on the rematches alone it improves log loss from 0.609 to 0.593,
and on first meetings it changes the answer by 0.0000 — inert where it does not apply,
better calibrated where it does. Twenty-nine rematches is far too small to call it proven;
it earns its place by costing nothing everywhere else.

It is given the matchup as well as the two fighters. Every other input measures a fighter
alone, or the gap between them, which says who is the better wrestler but never whether
this wrestler can take this opponent down. So striking volume is set against the
opponent's striking defence, takedowns against takedown defence, knockdown rate against
how often the opponent has been stopped, and so on, in both directions.

The boosting and regularisation settings were searched over 108 combinations by
time-series cross-validation inside the training period, never touching the holdout.
Nothing beat what is here by more than rounding, so nothing was changed. That search
predates both the rolling-origin harness and the dropping of the boosted half, so it is
history rather than a current claim about the model that ships.

**The winner model used to be a blend too, and the boosted half has been dropped.** Trained
on the most recent 25, 50, 75 and 100% of history and scored on the same holdout, the two
halves pull opposite ways: the logistic half improves throughout, 0.64175 to 0.63475 in log
loss, while the boosted half gets *worse* as older fights are added, 0.64812 to 0.67697.
Blended in at the weight it had, the pair came out behind the logistic half alone — 0.63661
against 0.63475. A paired event-level bootstrap over the 117 holdout events put 77% of draws
behind removal.

Two things that nearly went wrong there are worth recording. The weight that minimises this
holdout is about 0.1, not 0 — but the holdout both picked it and scored it, so that number
is not an estimate of anything and 0 is the only point in the bowl choosable without looking
at the test set. And the boosted half degrading is about *older* data, not more of it: fresh
fights arrive at the recent end, where it was fine, so this is era-sensitivity being absorbed
as signal rather than a trend that would continue.

**The method model keeps its boosted half, at the same 0.35 the winner model used to have.**
Measured the same way and the answer came out the other way round: dropping it makes method
prediction worse, 1.1670 against 1.1633, with 87% of paired draws behind keeping it. Its own
weight sweep bottoms out around 0.25–0.30. How a half performs alone settles nothing — the
boosted half is the weaker of the two in isolation in *both* models, by 0.039 nats for the
winner and 0.024 for the method — and only one of them hurts the blend it belongs to. The two
weights are separate constants for that reason, and reconciling them without re-running both
measurements would quietly undo one of these results.

Neither interval excludes zero, so both are choices between candidates specified in advance
rather than proven results: take the option the paired evidence favours, report it as
provisional, and re-test when the evaluation can resolve differences this small.

**That re-test is `python -m ufcbot.tools.evaluate`,** and it is how everything below was decided — with
one exception, found and fixed later and worth recording. It swept `ELO_K`, the boards'
learning rate, when the model walks its own at `MODEL_ELO_K`. The two were separated by the
same change that introduced the sweep, so it was correct when written and stale by the end
of the commit that wrote it. The three design matrices it built came out byte-identical,
which made every K it reported choosing the first of three ties and its "K selected against
K held at 32" a comparison between one model and itself. It sweeps the model's constant now,
and builds with the professional graph, which it also omitted. `rolling.walk` refuses two
candidate Ks whose matrices are identical, so a sweep that sweeps nothing says so rather
than reporting a result.

A single held-out tail could not settle these questions: 117 events gives a 95% interval of about
±0.005 nats on an event-level bootstrap, and the differences worth deciding are a few
thousandths. Making the holdout longer does not help, because the training set shrinks as it
grows.

So the origin walks instead. Train on everything before a block of ten cards, predict that
block, move forward, refit, and repeat until every event since 2016 has exactly one
prediction from a model that never saw it — 446 events and 5,316 fights, against 117 and
1,452. Training sets overlap between steps, but no event is scored twice, which is the
condition the bootstrap needs. The interval comes out at about ±0.0011, slightly better than
halved.

Two rules keep it honest. Hyperparameters are chosen inside each training window, on its most
recent year, and the block being predicted never takes part in choosing anything — the
validation score is optimistic, as any score used for selection is, and it is never reported.
And after selecting, the model is refitted on the *whole* window, validation year included: a
model that has not seen the fights immediately before a card is not the model the bot
deploys, and scoring one would understate what the bot does. The recent-year slice is
deliberate rather than a random sample, because its relationship to the next block is the one
the deployed model has to the next card.

**The model walks its own Elo, at a higher K than the boards.** Ratings move by `K` per
result, and predictions depend only on `K` over the divisor — so with the divisor held at 400,
`K` is the only free parameter in the rating, and the two sweeps that came before this were
exploring one dimension twice. Over 446 events, K=128 beats the boards' K=32 by 0.00145 nats,
95% interval [−0.00285, −0.00005], 97.9% of paired draws. K=64 also beats it, by 0.00091.
Both intervals clear zero, where the old holdout could not separate them at all.

Worth recording how nearly that went the other way. Letting each window pick its own K —
which is the noisier form of the question, carrying 45 separate selections — gives only
−0.00079 and straddles zero, and a short walk over 2023 onward looked conclusive at 98.2%
before the full walk cut the effect to a third of that. Fixing the grid in advance and
walking the whole period is what made it readable.

The boards keep K=32. `K` sets how widely ratings spread, so at 128 the spread roughly
triples and the all-time title points and the career-score divisor would both have
to be re-derived — a visible change to every board for a gain of two thousandths of a nat
that nobody reading one would see. A board wants a readable, stable ranking and the model
wants log loss; those are different jobs, so the ledger walks both ratings over the same
fights and each side reads its own. Nothing on a board moved.

**Both models keep their full training window.** Every half that ships is still improving at
100% of the data it is allowed, so there is nothing to be gained by shortening either one.
The winner model's boosted half was the only thing that preferred recent fights, and it is
the half that no longer ships.

Accuracy on the most recent 18 months of fights, held out from training:

| Prediction | Model | Simple baseline |
| --- | --- | --- |
| Winner | 65.3% | 58.9% (better record wins) |
| Method, when the winner is known | 50.4% | 38.9% (always unanimous decision) |
| Winner and method together | 33.6% | |
| Technique, when the finish type is known | 74.9% | 74.4% (most common technique) |

Every fight is trained on twice, once from each corner, so which corner a fighter is in
carries no information. This matters when comparing with other UFC models: ufcstats lists
the winner's corner first and the UFC books favourites in red, so **64% of fights in the
raw data are won by the first-listed corner**. A model trained on those rows as they come
scores in the high sixties before it has looked at a single statistic, and cannot be used
to predict a fight, because you would have to know which fighter to call red.

Win probabilities are close to calibrated as they come out of the logistic fit, and are
used as they come. Isotonic and Platt calibration were both tried and both made log loss worse on
cross-validation: the model is mildly under-confident, but by an amount that moves from
one period to the next, so a correction fitted on past fights misleads on future ones.

**A split decision is a miss the pick cannot avoid, and the scorecard says so.** The
method pick is the likeliest of four, and the two decision kinds come out of one stage as
`judges x (1 - split)` and `judges x split`, so a split is named only where it is the
likelier decision. It is 838 of 8,935 fights and a fifth of all decisions, so it never is.
That makes every fight ending in a split an automatic method miss, and "4/10" read as
though 10 was available when it was 9. The scorecard now counts them and says what the most
it could have got was. They are counted rather than excused: calling a split decision
unanimous really is wrong, it just could not have been right.

A disqualification is read as its own result rather than as nothing. It is shown with the
round it happened in, like any stoppage, but it is not a finish: the model predicts a
technique for knockouts and submissions only, and nobody finishes anybody by being
disqualified.

The finishing technique barely beats the base rate, because most knockouts are punches and
most submissions are rear-naked chokes. It is never counted towards the model's record: the
scorecard keeps it in its own block, marked as decoration. Neither data source separates KO
from TKO.

If the fight data stops arriving — upstream moves, a download keeps failing — the boards
carry on drawing from whatever was last downloaded, which looks exactly like everything
working. So once the newest card has been missing for four days the bot says so once, in
the same channel as the rest of its news, and says what still works meanwhile.

## Against the market

Every other measurement here compares one version of the model with another, which cannot
say whether the thing is any good — only whether it moved. `python -m ufcbot.tools.odds` then
`python -m ufcbot.tools.benchmark` compares it with the closing price, which is thousands of people with money
at stake. On 909 fights across 85 cards from 2024, scored under the same rolling origin as
everything else:

| | log loss | accuracy | mean distance from even money |
| --- | --- | --- | --- |
| Model | 0.6244 | 65.0% | 0.125 |
| Opening line | 0.6001 | 67.8% | 0.158 |
| Closing line | **0.5934** | **69.6%** | 0.175 |

The market wins, and not marginally: **+0.0310 nats, 95% [+0.0118, +0.0501]**, with 999 of
1,000 paired draws against the model. Blending the two at any weight from 10% to 50% is
indistinguishable from the closing line alone, so the model carries nothing the price does
not already have.

The whole deficit sits in lopsided fights — **+0.0726 nats, 95% [+0.0392, +0.1040]** where
the market is past 70%, the only band that separates, measured when the professional graph
was half its present size — and the reason is in the last column. The model will not commit. Where the market says 85% it says 74%, and the market is
right to. Neither a regularisation grid extended down to 0.0002 nor Platt scaling fixed
that; both came back worse. What is missing is information, not tuning: late money,
injuries, a camp that went badly, a weight cut that did not.

**So there is no value pick, and pick'em should not offer one.** Staking wherever the model
disagrees with the price loses 5 to 7% of everything staked and is right on 38% of the 184
fights the two disagree about. It finds fights the model is wrong about, not mispriced ones.

Two things in the model's favour, neither of them an edge yet. Pick'em pays the price when
a pick was made and its board opens days before a card is sharply priced, and at the
opening price backing the model returned **+2.46%** where backing the favourite returned
-1.82% — the only positive figure anywhere here, and still inside its own interval at 95%
[-2.90%, +7.90%]. And on the 529 fights where the line moved more than three points, the
model leaned the way it went **54.3% of the time, 95% [50.2%, 58.5%]**. That one is
conclusive, if small: the model holds a little that the opening price has not absorbed.

The archive is also what makes any of this auditable. `tools/odds.py` stores the raw payload per
bout rather than parsed numbers, because the first pass read the moneyline one level too
shallow, concluded the archive was empty, and the only way to find out was to crawl the
whole thing again.

## When ESPN stops answering

Cards, fighters, results and live coverage all come from one undocumented feed, so if it
goes away most of the bot goes quiet without saying why. The client records how every host
is answering, and the hourly pass posts a warning to the live channel once ESPN
has returned **nothing for three hours across at least twenty attempts**.

Both thresholds exist to keep it quiet. ESPN drops connections and returns 500s most days,
so a bad minute is not an outage however many requests fail inside it; and a bot with no
card to look at makes almost no requests, so hours of silence prove nothing on their own.
A single answer of any kind resets both counts.

What counts as an answer matters as much. A 404 is a failed request and a working server —
retired fighters have no profile page and the bot asks for them constantly — so a 404, and
any other refusal, clears the failure run rather than adding to it. Only a connection that
never opens, or a 5xx that survives every retry, is silence.

The warning says how long, how many attempts, what still works and what does not. It also
checks a second host: if the odds API is answering while ESPN is not, the trouble is at
ESPN's end rather than with the machine the bot runs on, and the warning says which. When
ESPN comes back the bot posts an all-clear, so the warning is never left standing after the
problem has gone.

## Ratings boards

Each division gets one message, holding **Current Ratings** and, beneath it, **🐐 All Time
Ratings**. The current half ranks whoever has fought in the division in the last eighteen
months and has at least two UFC fights, and is not past their prime (below). `/ufc channels set womens_divisions:False` leaves the
women's divisions out entirely, boards and pound-for-pound alike. The women's divisions
are kept separate from the men's.

**A board ranks on a strength fit built from that division's own fights**, and a fighter
stands on every board they have fought on in the last eighteen months, each with its own
rating and its own eighteen-month clock. Lopes is a featherweight and, since beating
Oliveira at lightweight, a lightweight too.

**A fighter new to a division carries part of their rating with them.** Until they have six
fights there, the fit pulls them toward what they did elsewhere rather than toward the
middle: three quarters of their rating's distance from the middle, averaged over the
divisions they came from by how many fights they had in each, and counting for about as
much as one fight. So the fights at the new weight take over quickly. Without it Topuria
was a three-fight unknown at lightweight after a featherweight title reign, and Lopes was
not rated there at all after knocking out Oliveira. With it they are third and seventh,
and Pereira is fifth at heavyweight on two fights. At the full share Topuria went straight
to first, over the champion who had just beaten him. Nobody with six fights in a division
moves. The all-time boards keep the fit without the carry-over, because they ask what a
fighter did in that division alone.

**A finish counts 1.3 times a decision** on every board, KO and submission alike,
with the weights scaled so the average fight in a division still counts once: a finisher
gains a little and a decision fighter gives a little back. It is a matter of taste rather
than accuracy. On 7,515 held-out fights, weighting finishes outright made the ratings
slightly worse at predicting who wins, and the rescaled version came out even with
counting every win the same. Weighting early finishes more did not help either, so the
round does not matter. The all-time boards used to count every win the same; weighting
them too moved scores a point or two and reshuffled neighbours, mostly toward finishers:
Anderson Silva passed Adesanya at middleweight, Holloway passed Evloev at featherweight,
and Usman passed St-Pierre at welterweight, 63 to 62.

A BMF title fight has no weight class in its name, so it used to count in no division at
all: Oliveira's loss to Lopes left his lightweight record standing at the fight before.
It now counts at the heavier of the two fighters' divisions, the smaller man being the one
who moves up for it. It is not a title in any other sense: it gives nobody a division's belt.

One running rating across a whole career put a man on the board of whichever division he
fought in last, carrying everything he earned anywhere else. Conor McGregor made the
welterweight top fifteen on a 2-2 record there, off a featherweight run from 2013; Max
Holloway made second on a single welterweight fight, after twenty-seven at featherweight.

A rating per division fixed that and introduced the opposite fault. A running rating
accumulates, so it pays for how many fights a man has had at the weight rather than who he
beat there: Makhachev took the welterweight belt beating the sixth and tenth best
welterweights in his first two fights at the weight, and came out **thirtieth of
sixty-one**, because two fights cannot out-accumulate twelve. Raising the learning rate for
a fighter's first fights in a division does not fix it — swept at four settings it moved him
to twenty-sixth at best while floating short unbeaten runs over Edwards, Muhammad and Magny.

So the boards rank on the same fit the all-time boards use, built from one division's fights
instead of all of them. It credits the opposition and shrinks what it cannot see, which is
exactly the property Elo lacks. Makhachev comes out **eighth**. McGregor is 162nd of the 568
men who have fought at welterweight.

The minimum is two UFC fights, counted across every division. It was three and then six,
because the fit does not charge for length, so a short unbeaten record against decent names
reads as a top-ten one. Six kept about thirty-five fighters off the boards, Vallejos (5-0,
third at featherweight) and Kayla Harrison (4-0, first at women's bantamweight) among them.
With no minimum at all Muhammad Saidov went fourteenth at light heavyweight on one fight;
two keeps a single result off.

**A fighter past their prime is left off the current boards**, pound for pound included:
35 or older, with two of their last four fights lost. Losses fought for a belt, undisputed
or interim, don't count against them when every loss in the run was one, because a fighter
still fighting for titles is not past it. One non-title loss is enough to count the run, and
the BMF belt is not a title. A reigning champion is always kept, and a fighter with no date
of birth on file is never taken off by this.

Ages come from the tale of the tape, matched to a career by name, so a typo or a name clash
can hand a fighter someone else's birthday: ufcstats lists two Jean Silvas, born 1977 and
1996. A date that would make a fighter younger than 17 or older than 45 at their UFC debut
is dropped rather than believed. `birthdates.json` in the data directory corrects one by
hand, in the same spirit as `belts.json`; see `stats/birthdates.py` for the format.

**At any age, three losses in the last four is off as well**, on the same terms: not when
every loss was for a belt, and never a reigning champion. In December 2026 that took ten
more fighters, all 31 to 34, among them Sandhagen, Buckley, Spivac and Tuivasa. Heavyweight
had nobody eligible to replace three of them, so that board printed twelve.

It is both things together because each alone takes the wrong people. Age alone takes
Volkanovski, Gaethje and Gane, who are still winning; a bad run alone takes Taira at 27 and
Umar Nurmagomedov at 31. Together, in December 2026, it took Oliveira, Holloway, Usman and
Sterling, along with Adesanya (five straight losses, third at middleweight) and about twenty
veterans in the bottom half of the top fifteens, and kept Pereira, Pantoja and Merab, whose
losses were all for belts.

It is not the UFC's ranking and will not agree with it. Nobody votes, holding a belt adds
nothing to the number itself — it only guarantees a champion a place on their own division's
board, at whatever rank the number gives them — and a fighter arriving from another
promotion starts level with everyone else however good they already are. Everyone starts at 1000; the number only ever
means something next to another fighter's, so where it starts is a matter of taste. Read it
as who has done the most against the best, not as a title picture: champions often sit
below contenders here, and that is the method working, not failing.

Two things stop a raw number from reading as a ranking, and both are handled when the board
is built rather than in the number itself. `Ledger.elo` stays exactly as the fights left it,
so nothing on these boards changes what the model trains or predicts on.

**A rating fades while nobody is defending it.** A rating is what a fighter has earned, and
a fighter who is not fighting is not earning. Left alone, someone who retires keeps the
number they walked away with and outranks everyone still competing for it — the two-year
board had a retired heavyweight rated 126 points above the man who actually held the
division. So nothing happens for a year, which covers any ordinary gap between bouts,
injuries included; past that, what a fighter holds over the starting rating halves for
every further year out, and past eighteen months they are off the board altogether. Only
the margin fades, so sitting still can never drag anyone below where they began.

**Every fighter gets a place of their own,** and two on the same rating are separated by
who got there first — the one who has been holding that number longest goes above, on the
grounds that nobody has taken it off him since. Alphabetical order was the alternative, and
that is about their parents.

Fighters within five points used to share a place instead, marked `=`, on the argument that
a gap that small is inside the noise of a single result. The argument is sound and the
answer was not: the board still had to print one of the two above the other, so it claimed
an order and disclaimed it on the same line. A ranking that will not rank is just a ranking
with a footnote.

There was a percentage on each divisional line for a while — `56% vs Gaethje`, what these
ratings gave that fighter against the champion — on the theory that a tie band says two
fighters cannot be told apart without ever saying how far apart that is, and that a
percentage says it in a unit nobody needs a key for. It is gone. It answered in the wrong
register: a precise number standing on an imprecise one, and it read as a forecast of a
fight that is not booked. The scale it was computed on is the one the ratings are built
with, and the fights cannot tell 300 from 450 — chosen on fights before a date and scored
on the ones after, 350 is best on the held-out half at 0.68456 and 400 costs 0.00016 nats
against it. Four significant figures of nothing.

A board too long for one field gives something up rather than not posting. Past 1024
characters Discord refuses the whole embed and not the overflow, so the record goes — the
record because it is the one thing on the line that is also on the fighter's own card. The
real boards run to about 750, which a long name still clears.

**A belt is shown and never ranked on.** 🏆 holds this board's belt now, 🎖️ held it once.
The belt meant is the division's own and not any belt the fighter has: Makhachev is
welterweight champion and the lightweight boards are full of him, where the belt is
Gaethje's, so he reads as a former champion there and the current one next door. Pound for
pound counts any of them, being about no division in particular. A board that
reordered itself around the belt would be the UFC's ranking rather than this one's, but the
belt is the thing a reader already knows and looks for, and its absence beside the top name
was the question the boards kept getting asked. A champion can still sit below a contender.

Who holds a belt and how many belts someone won are two different questions, answered two
different ways. The marker follows the winner of a division's most recent title fight,
interim included; the defence count follows the undisputed chain only. The split is forced
by what the data does not say — it records that someone won a title, never that a champion
vacated, was stripped or was elevated. Aspinall vs Gane was a no contest and Aspinall then
vacated, so on the lineal chain alone the heavyweight belt sat with Jon Jones from two
years earlier, and Aspinall, whose two heavyweight titles were both interim, showed as
having never held one.

**The order is a best guess, not a measurement.** On the 400-point scale the ratings are
built with, 100 points is worth about 14 points of win rate, so two fighters within about
35 points of each other are inside a 55/45 edge — and most of a divisional board sits
inside that. Grouped honestly at that threshold a board is a handful of tiers rather than
fifteen ranks. The ranks are kept because the ordering is still the best available guess
and a board of three tiers is not one anybody can read, but the note on the board says
plainly that it is a guess.

The 400-point scale the ratings are built on is calibrated, within noise. Tested bucket by
bucket against what it predicts, in standard errors: 1.7, 0.1, 0.5, 0.2 and 1.4 across gaps
of 0-15, 15-30, 30-50, 50-80 and 80-120 points. One bucket of five at 1.7 is what chance
looks like. Log loss agrees from the other side — chosen on fights before a date and scored
on the ones after, 350 comes out best at 0.68456 and 400 costs 0.00016 nats against it, so
the fights cannot tell 300 from 450.

Two earlier attempts to fit a scale from results, 538 and 350, landed either side of it,
and a long argument was had about which was right. Both were reading noise. An implied scale
computed per bucket divides by tiny deviations near zero, which turns that 1.7-sigma bucket
into a scale of 122 and makes a flat picture look like a broken one.

**Every board numbers straight through.** Fighters within a few points used to share a
place, marked `=`, and the boards and the fighter card disagreed about when: one numbered
straight through while the other said "joint 3rd" off the same data.
The rule is the board and not whether a belt happens to be vacant — tying it to the odds
column, which disappears when a division has no champion, would have shown the same
one-point gap as a tie on one board and as two places on the one beside it.

It is presentation and nothing rests on it. It was briefly claimed here that it also kept
the ratings-move announcements quiet, by stopping a point of drift being reported as a
fighter moving up. That was measured and is wrong twice over.

A hard threshold does not remove flapping, it moves it to the boundary: a pair 4.9 points
apart is tied, 5.1 apart is not, and the split reads as a rank change although nobody
passed anybody. The layoff fade supplies the crossings for free, because it moves a
displayed rating every day with no fight behind it. Simulated over 180 days with no fights
at all, the counts come to 130 moves by shared rank against 132 by who actually passed
whom — but a net of two is not a wash, and the components are what matter:

| | |
| --- | --- |
| reported as a move, nobody passed anybody | 112 |
| somebody passed somebody, not reported | 114 |
| both agree a move happened | 18 |

So of 130 reported moves, 112 were invented and 18 were real. That is a fault in the
announcements rather than in the grouping, and it is [fixed where it belongs](#ratings-moves).
Across the divisional boards the median gap between neighbours is under four points, and a
single result moves a rating by up to 32, so most adjacent pairs really are inside the noise
of one fight. That is worth knowing when reading a board, and it is why the order here is a
best guess rather than a measurement — but it is not a reason for the board to refuse to
give one.

**Under every board is the same division all time,** marked 🐐 — and it is not the board
above with the filter taken off, because a rating cannot answer that question. A rating
adds up results, so it pays for a long career over a good one, and it is transitive, so it
cannot say *beat him three times*. Left to the rating alone this board had Holloway above
Volkanovski, who beat him three times for the featherweight title, and Du Plessis above
Anderson Silva. Judged on the
rating a fighter *retired* with it is worse still, because that judges a career by its
decline: Silva went 1-6 at the end and gave back 120 points, finishing below fighters he
would have beaten in his sleep.

So the all-time boards rank on a career score: how good a fighter was, plus 15 points for
every title defence and 5 for every title won — printed on **its own two-figure scale**, six
rating points to the point, where Jones is on 99 and the bottom of a divisional board is in
the twenties.

**The score is not on the rating scale, deliberately.** It used to be, and the two numbers
sat one above the other inviting a subtraction between two different measurements: Evloev
showed 1160 on the current board and 1257 all time, and the 97 points between them are not
97 points of anything — they are mostly the fit having no starting point to climb out of,
which is the whole reason it is used. Undefeated fighters had the widest gaps (+97, +76,
+68) and Oliveira, with 36 fights, had +8. Divided by six the number cannot be read that
way at all. The divisor is fixed rather than fitted to the field, so a fighter's score does
not move when somebody else fights, and the order comes off the unrounded points — ranking
on the score itself would tie everyone within six rating points.

**It is not a mark out of a hundred,** and saying so would be claiming a ceiling the formula
does not have. Nothing caps it: whoever eventually passes Jones scores over 100, which is
the scale working rather than breaking. "Out of a hundred" also reads like an exam grade,
which would make Khabib's 57 look like a fail when it is the eighth-best career in the
sport. The one real bound is the floor at zero, which exists so that a division thin enough
to put a losing record on its all-time board shows nothing rather than a negative.

**How good he was is fitted, not accumulated.** The running rating starts everybody at 1000
and moves them a little per fight, which is the right shape for "where does he stand today"
and the wrong one for "how good was he" — a fighter who wins 70% of the time settles 147
points up, and at 32 points a fight he cannot get there in five. So every summary of that
rating pays for length. Holding the win rate *and* the quality of opposition fixed, ten more
fights were worth **+25** rating points where ten points of win rate were worth **+14**:
length counted nearly twice what winning did, on the board that is supposed to be about how
good somebody was. That is inherited from the starting point rather than from taking a
maximum, so the career best, the best run of three or five, the 90th percentile and the
plain average all came out between +14 and +27.

`stats/strength.py` fits every fighter at once instead. One number each, chosen so the whole
record is as likely as possible, with a pull toward the middle that is strong where there is
little evidence and fades as it mounts — which is also what stops an unbeaten five-fight
record running away to infinity. Measured the same way it pays **+13** for ten fights against
**+33** for ten points of win rate. Winning is worth two and a half times fighting often,
which is the way round it should be.

The boards move accordingly. Oliveira goes from first at lightweight to joint fourth, behind
Makhachev, Nurmagomedov and Benson Henderson and level with Tsarukyan, who has thirteen
fights to his thirty-seven. Topuria and Evloev reach featherweight on ten fights each, and
Chimaev middleweight. No record shorter than nine fights is in the all-time top fifteen, and
the best unbeaten five-fight career sits 34th, so it has not swung the other way.

**Defences are counted against the division they happened in.** The count is printed on
each line, because it is most of what the mark is made of and it is the other half of what
stops the two boards reading as one quantity. A career total is the wrong number there:
Jones defended at light heavyweight eleven times and at heavyweight once, and a career
twelve on the light heavyweight board credits that division with a reign it never saw. He
reads 11 there and 12 pound for pound, which counts any belt, being about no division in
particular. Makhachev splits 4 and 1, Cormier 3 and 1, Nunes 6 and 2. The score itself
stays a career score on every board — it is one question about one fighter — so only the
count moves.

That number used to be a reading of the running rating — the career best, after an average
over the best few fights before that. Both are gone, because both paid for length. The one
property they had and this does not is that a current rating could never come out above the
all-time number printed beneath it; with the mark on its own scale there is no longer a
comparison for that rule to protect.

The belt is in the score because it is what the sport settles arguments with and the only
thing the fighters are competing for. Every pairing that read wrong without it reads right
with it:

| | rating alone | career score |
| --- | --- | --- |
| Featherweight | Holloway over Volkanovski, who beat him 3-0 | Volkanovski, Holloway, Aldo |
| Middleweight | Du Plessis 1st, Silva and Adesanya outside the top 12 | Silva, Adesanya, Weidman |
| Light Heavyweight | — | Jones, Cormier, Liddell, Ortiz |
| Welterweight | — | St-Pierre, Usman, Hughes |
| All time | Jones, Makhachev, St-Pierre, Oliveira | Jones, St-Pierre, Silva, Johnson |

An all-time line carries the division or the record, not both. Fifteen of them with both
runs past the 1024 characters Discord allows in one field, which it does not refuse — it
takes the overflow into a field of its own, leaving a gap through the middle of a ranking.
Pound for pound the division is the context; on a divisional board, where there is no
division to give, the record is.

Only the undisputed belt counts. ufcstats flags three different things as title fights and
two of them are not the belt — an interim title, and the final of a Ultimate Fighter
tournament — and counting either loses a champion their own defences: Poirier and Gaethje
each won interim lightweight titles between Khabib's defences, which read his three
defences back to him as four separate reigns.

On the all-time boards a fighter is listed in the division they fought in **most**, not the
one they finished in. Otherwise St-Pierre is a middleweight on the strength of one fight
against Bisping after twenty-one at welterweight, Jones a heavyweight, and Holloway a
welterweight. 215 fighters are in that position. The current boards no longer need that
rule: a fighter is rated separately in each division, so they appear on every board they
have earned a place on rather than on one chosen for them.

The all-time boards still need that rule, to decide which board a career belongs on. What
they no longer do is score it from the whole career: they read the same divisional fit, and
count only the belts and defences won in the division. McGregor was fourth all time at
featherweight on seven of his fifteen fights and Pereira third at light heavyweight on seven
of thirteen; 26 of 165 names sat on a board they had not earned twelve fights on. That is
**0 of 159** now, and the minimum counts fights in the division rather than fights in
total.

**The champion is always on their own board**, at whatever rank the rating gives them,
even when that is past the fifteen the board prints. Ratings are divisional, so a champion
who has just moved up is rated on the two or three fights he has had there rather than on
the career that got him the shot: Makhachev holds the welterweight belt and his welterweight
rating puts him thirtieth of sixty-one. A board that said otherwise would be inventing a
number for him, and a welterweight board with no welterweight champion on it is worse than
one that shows where two fights actually place him.

**Pound for pound adds up what a fighter proved in each division**: how far their rating
in each sits above the middle, on the same fit as the division boards with finishes counted
for more. Four rules shape it, each from a sample of the real board in December 2026:

- **What was earned there, not what was carried in.** A fighter new to a division carries
  part of their old rating into it on that division's board, and adding that carried
  rating counted the old division twice: Diego Lopes went first and Michael Page sixth.
  Pound for pound reads each division's fit without the carry-over.
- **A second division counts by the fights there**, in full at six, the same point where
  carry-over stops. The best division always counts in full. One win at a new weight is one
  result however big it was: Lopes's first-round KO of Oliveira, his only lightweight fight,
  was worth 253 by itself and put him above Makhachev and Volkanovski. It now counts a sixth.
- **Each division fades on its own clock**, as on its board. On one career-wide clock a
  division left years ago kept its full value while the fighter kept fighting elsewhere, and
  Kevin Holland, Michael Chiesa and Bryce Mitchell made the top fifteen on old work.
- **Added, not averaged.** Two proven divisions beat one, and a division entered but not won
  in adds nothing rather than subtracting. Adding the ratings themselves would pay about a
  thousand a division for turning up.

That puts Makhachev first and Volkanovski second, then Du Plessis, Pereira and Page.

Records on the board count UFC fights only, which is all the dataset has: a fighter with a
long road career shows fewer wins here than their MMA record.

Only the last board posted carries the explanation, so the channel says it once rather than
a dozen times.

## Ratings moves

A move is announced only when one of the two fighters who swapped had a fight behind it. A
board drifts on its own, because the displayed rating fades by the day a fighter is idle,
and over 180 days with nothing happening that drift produced 130 reported moves — 112 of
them nobody passing anybody, and none of them news. "Dustin Poirier is down to 6th after a
long layoff" is a true sentence the bot can emit on an arbitrary Tuesday because a rounding
boundary moved, and it reads exactly like a sentence about something that happened.

Asking only whether *anybody* fought is not enough, and is worse than saying nothing. The
UFC runs most weekends, so a gate at that level holds a week of drift and releases all of
it on the first pass after a card — where it reads as a consequence of that card. So the
question is asked per move: this fighter, or somebody they actually passed. That keeps the
knock-on, which is the half worth keeping — a fighter dropping because the man below them
won is news they had no part in.

**A fighter back from a layoff is reported by result and place, never by direction** —
"back, now 9th · after a loss". The fade comes off the moment a fighter fights, so a
returning fighter is handed their layoff back and pays for the result out of it: carrying
more than half of K — sixteen points, about fourteen months idle for a fighter two hundred
above the starting rating — they come back from a **loss** with a higher number than they
left with, and the board moves them up. Poirier is carrying twenty-one points of that today
and Dos Anjos thirty-eight.

Saying "up to 9th" of a man who just lost is wrong. Saying nothing is worse, and was the
first attempt here: it reports a returning fighter's wins and swallows their losses, which
flatters exactly the fighters least able to carry it, and "former champion loses on return"
is usually the bigger story. So the arrow goes and the sentence keeps the result.

The fighters they passed on the fade are not reported either, and that is decided against
the **raw** rating rather than the displayed one. Being overtaken by a layoff coming off is
not being overtaken by a result: a crossing counts only where the returning fighter was not
already above that man with nothing faded off. Without it, Dos Anjos losing and climbing
twenty-two points produces "Jose Aldo drops to 10th" as the fallout of a defeat — and a
returning fighter who *wins* leaks the same way, since Poirier coming back is twenty-one
points of fade plus sixteen of result and everyone inside the first twenty-one was passed
by the calendar. Comparing raw ratings handles a win and a loss identically, because a
defeat cannot take a raw rating up past anybody.

The raw rating is kept in `ranking_state` for exactly this and is never shown. Where it is
missing — a row written before it was stored — nothing is said about that crossing at all,
rather than falling back to the ranks the board showed, which would be reading the fade as
the answer. The column is nullable for the same reason: zero is a rating a fighter could
hold, so a sentinel of zero would read to any later code that forgot to check as somebody
below everybody, and count every crossing against them.

One rule covers the fighter who was below the published places, the one who was off the
list entirely, and the row written before the raw rating was kept: a fighter who fought and
has no usable previous position is placed at the rating he carried into that fight. The
ledger keeps that now — it holds the rating after a fight, and the delta is gone, so the
replay records it on the way past.

**The watcher reads the whole division, not the published fifteen.** Crossing the line the
boards cut at is then an ordinary crossing between the fighters either side of it, rather
than a case needing rules of its own — which is what entering and leaving used to be, with
the asymmetry that fifteenth losing and dropping off was announced while the fighter who
replaced him was not. Only moves touching the published places are reported, so a shuffle
at fortieth is seen and not mentioned.

It also means a fighter who faded off the bottom still has a position to be compared against
when he comes back. For the one who does not — gone past the eighteen-month cutoff, so on no
list at all — the rating he carried into that fight stands in, which is kept on the ledger
for exactly this.

Simulated over 180 days with no fights at all, the announcements go from 130 to 4, and all
four are fighters ageing out at eighteen months.

When a board moves, the move is posted to the live channel with its reason: a fighter's own
win or loss, a long layoff pulling their rating down, eighteen months without a fight, being
past their prime or on a losing run, or somebody else's result pushing them along. Only
the divisional boards are watched -- a server that leaves the women's divisions out has a
different pound-for-pound list from one that does not, so there is no single set of changes
to announce for that one.

## Keeping data current

Fight statistics come from [Greco1899/scrape_ufc_stats](https://github.com/Greco1899/scrape_ufc_stats),
which republishes ufcstats.com data once a day, in one go, at about 18:04 UTC. The bot
checks for changes using ETags, validates each download in a staging folder before using
it, then rebuilds career stats and retrains. While the newest card is missing it checks
every hour rather than waiting, since an unchanged check is four conditional requests
that come back "not modified"; ratings usually move within a couple of hours of upstream
publishing, and the move is announced as soon as the retrain finishes.

That whole job runs in a process of its own, started when it is needed and gone when it
finishes. It leaves two files behind, and the bot picks them up and swaps them in:

| File | What it holds |
| --- | --- |
| `data/career.pkl` | Every fighter's career totals and tale of the tape |
| `models/ufc_model.pkl` | The trained model as plain numbers: tree nodes and coefficients |

## Memory

The bot holds about 66 MB at rest, and roughly 95 MB is the ceiling:

| What | Cost |
| --- | --- |
| Python, aiohttp and discord.py | 47 MB |
| The rest of the bot's own code | 7 MB |
| Career data for every fighter | 9 MB |
| The compiled model | 3 MB |
| Response cache | up to 24 MB |
| Headshot cache | up to 6 MB, and released between cards |
| Fighter profiles | 0.5 MB |
| Breakdown data, once a breakdown has been asked for | 15 MB |

Parsing the dataset needs pandas and training needs scikit-learn, which between them cost
around 150 MB resident and another 100 MB while training runs — for a job that runs once a
day. So they stay in the refresh process, which peaks near 350 MB for a minute or two and
then exits, giving all of it back. `/ufc server` reports what the process actually holds,
and says so if training ever fell back into it, since that is the one way the bot keeps
those libraries for good.

Three things keep the caches honest, all of them measured rather than guessed.

**The response cache is capped by weight, not by count.** A fighter profile is 3 KB and a
fight card is 130 KB, so counting entries says almost nothing about what is held. It is
kept to 3 MB of responses against a working set of 0.6 MB, evicting whatever was least
recently read, and anything past its lifetime is dropped on a timer rather than waiting
for the cache to fill, since nothing can be served from it again.

**Fighters are held as fighters, not as the documents they came from.** An ESPN profile is
3 KB of JSON that fills in ten fields, and parsed it costs about 23 KB. Keeping the
`Fighter` instead costs 653 bytes, so the eight hundred profiles a busy day touches come to
half a megabyte rather than eighteen.

**Headshots are dropped between cards.** A twelve-fight card is 4.7 MB of faces and the cap
sits above that, so nothing is evicted part way through a card and fetched again for the
result post. But a card is four hours and the next one is a fortnight away, so anything
untouched for six hours goes; during a card every face is read twice, at the walkout and
at the result, so nothing in use ages out.

Two other things were tried and rejected. Interning JSON keys across cached responses
saves 8% of the cache for 70% slower parsing, which is not a trade worth making. Cutting
the headshot cap below a card's worth saves 2 MB and costs a re-download of every face
mid-event.

Scoring a fight does not need either library: training writes the fitted trees and
coefficients out as plain numbers, and `scorer.py` walks them with nothing but the
standard library. It is the same arithmetic, so the compiled model returns what the
fitted one returned — training checks that on real fights every time and refuses to save
a model that disagrees by more than a rounding error.

One consequence is that a machine that only runs the bot does not need pandas or
scikit-learn installed at all, as long as `data/` and `models/` are filled in by
`python -m ufcbot.tools.train` somewhere else.

## Live coverage

ESPN's play-by-play marks round starts and ends and results. ESPN only publishes running
stat totals, so each round's numbers are the difference between the totals at consecutive
round ends. Each update is recorded in the database, so a restart mid-card never repeats
a post.

Knockdowns and pauses are in the play-by-play too but are not posted: they arrive several
to a round, and a channel of one-line alerts buries the round stats and the result.

Fights are fought one at a time, so the poll only asks about the fight under way, the
next couple, and any that have finished without their result being posted. On a
twelve-fight card that is about three requests every fifteen seconds instead of twelve.

A card posts about sixty messages, so each card gets a thread. The first time a card has
something to post, the bot puts a header in the live channel ("UFC 335 is live") and opens
a thread from it. Walkouts, rounds and results all go in the thread, which archives itself a
day after its last post.

The header is the card's status. It names the fight on now and where it is: up next,
walking out, round 2, "R1 → R2 · between rounds", or waiting on the result. It is edited
only when that changes. Once every result is in it says the card is over, and when the
card is settled it becomes the card's recap.

Threads need the bot to have Create Public Threads and Send Messages in Threads in the
live channel. Without them the card is covered in the channel as before, and the next card
uses a thread once the permissions are granted. If Discord refuses to open the thread, the
bot remembers that and keeps the card in the channel rather than posting a header for every
fight. A thread deleted mid-card hands the rest of the card to the channel.

## News from Reddit

Every three minutes the bot reads the newest posts on r/MMA, where scoops from reporters'
X and Instagram accounts are reposted within minutes, and puts up the ones that are news:

- flaired as news (`REDDIT_FLAIRS`), with no wait for upvotes;
- with a headline that says "UFC", names a big figure who is not a fighter (Dana White,
  Hunter Campbell, Mick Maynard, Sean Shelby, Zuffa, TKO Group, Ari Emanuel, Mark Shapiro,
  Joe Rogan, Jon Anik, the Contender Series), or names a fighter. Fighters are matched by
  full name, from the fight dataset and everyone booked on an upcoming card, because a
  surname alone is too often an ordinary word ("Green", "King");
- not the same story as one put up in the last six hours: the same fighters, both sides
  of a matchup named again by surname, or a headline that reads nearly the same. One
  fighter named again is a new development and goes up.

It reads r/MMA's public JSON feed, the listing its RSS feed is made from but with each
post's flair, so it needs no Reddit account. Reddit stopped giving out API apps to most
accounts; one set in `REDDIT_CLIENT_ID` and `REDDIT_CLIENT_SECRET` is used if there is one,
for its looser rate limits. Reddit allows the public feed a few requests a minute, and the
bot makes one every three.

Pinned, NSFW and removed posts are never taken, nor anything over six hours old when
first seen. The first check of a subreddit only records what is there, so turning the
feed on does not post its last hundred stories. Each run logs the flairs it saw once, to
check `REDDIT_FLAIRS` against what the subreddit actually uses.

## Card recap

Once a card is settled, the header of the card's live thread is edited into its recap, so
the thread stays attached under it: every result
with how it ended, the model's record on the card, the biggest upset by closing odds, and the
card's top three pick'em scores and best single pick. Settled means every fight has a
result, the model's pick on each has been graded, and every pick'em pick has been scored.
The model's grade waits for ESPN to say how a fight ended, so the recap can trail the last
result by up to an hour. A server with no thread for the card, or whose header was
deleted, gets the recap as a post of its own in the live channel.

A draw or a no contest counts as a result. ESPN's card only marks a fight done once it
names a winner, so the bot also counts a fight whose result went out live, or whose own
status says it is over. UFC 335's no contest is how this was found: it held up that card's
recap and kept its calendar entry open.

A card is only recapped within thirty-six hours of its start, so a restart or a first deploy
does not post last week's. Ratings moves are not in the recap: they come from the fight
dataset, which lands a day or two after the card, and are posted on their own when it does.

## Fight breakdowns

`/ufc breakdown` builds a short analysis of a matchup: the case for each fighter with the
numbers behind it, how the underdog wins, a round-by-round projection, and a pick.

Every sentence is written by the code in `ufcbot/breakdown/`; no language model is
involved. An earlier version had a local model write the prose, and every mistake it made
was a fact restated wrongly or a reason invented ("takes fewer hits" of the fighter who
takes more, "lost by KO" of a decision). So the analysis and the words are both code:

* `record.py` reads both fighters' UFC fights round by round from the ufcstats CSVs, and
  everyone's career totals for the roster percentiles.
* `dossier.py` works out where each rate ranks among active fighters, and what happened
  inside each recent fight, such as who was ahead before a finish.
* `outline.py` looks for each collision between the two: takedowns against takedown
  defence, knockout power against a record of being stopped, output against a record
  of fading late, losses to fighters whose numbers look like this opponent's. Each one
  found is a claim with evidence and a weight, and says only what the numbers show. Each
  also carries a fixed sentence on what that kind of edge means, true whenever it is
  found, and how often fighters holding it have won since 2023. The pick is the bot's
  model's favourite, or the side with the weightier arguments when the model calls it a
  coin flip.
* `backtest.py` is where the weights and those win rates come from. It asks every UFC
  fight since a date, each with both careers cut off the day before, which side the
  arguments favour and who won, and how often each kind of argument backs the winner.
  The weights were fitted on 2023-24 and checked on 2025 onward: the arguments pick about
  62% of winners there. Kinds that backed the winner no more often than a coin flip
  (power, leg kicks, late rounds) are still described but count for nothing towards the
  pick.
* `compose.py` lays the outline out in sections, and `check.py` audits the result
  against the outline (no number it lacks, none beside the wrong fight, no argument left
  out), as a guard against a bug in the layout.

A breakdown takes about a quarter of a second, and the same data always gives the same text,
so none is saved: every request builds one from today's data, for any two fighters,
scheduled or not. What is the same for every request -- the cards, the results, everyone's
career totals -- is read once per version of the dataset and kept (about 15 MB, from the
first breakdown after a refresh); only the two fighters' rounds are read each time.

Once the two have fought, a request gets the breakdown as it stood the day before
their latest fight instead, with an **After the fight** section from `result.py`
under it -- until a rematch is on a card the bot follows, when it is a fresh
breakdown again. Nothing is kept for that either: the data as it stood is today's data with
every later fight left out, and the model's pick is the one the bot already stores for
every fight on every card it follows, frozen when the card starts. So the section
grades the pick the card was fought under, not one the model would make now that it
has seen the result. The section gives the result and the judges' cards (who each
card favoured, for a split); the pick checked on winner, method and round, with the
model's chance of a decision when the method was wrong; the fight round by round
(strikes, knockdowns, takedowns, control, submission attempts); for a decision, who
led each round on strikes and whether the cards went the other way; every argument
checked against what happened in the cage (a takedown argument against the takedowns
and control actually had, a power argument against knockdowns), with age, form and
precedent marked as on the winning or losing side; and where both fighters stand:
records, an unbeaten run ended, a first fight past round three, a title. Try one from the command line:

```bash
python -m ufcbot.breakdown "Fighter One" "Fighter Two" --rounds 5 --division lightweight
python -m ufcbot.breakdown.backtest --since 2025-01-01
```

## Card changes

Withdrawals and replacements are not in the play-by-play, which only covers a card while
it is being fought. Instead the fights on each upcoming card are remembered and compared
with the next reading, once an hour, so a change is found whenever it happens.
Changes are posted to the live channel, or the schedule channel when there is no live
channel set.

Anything that would read as a fight being cancelled is only believed when the card read
cleanly. A response missing a fight, or missing the fighters within one, is left alone
until the next pass — the same rule that decides when a pick is dropped or a pick'em pick
is voided.

**No change is believed until the card reads the same way twice.** ESPN does not only
change a card, it changes its mind: on the November 7 card it swapped Calderon in for
Brennan at five, swapped Brennan back at six, took the fight off at ten and put it back
with Calderon at eleven. Each of those was announced, and between them they described
nothing that happened. So a reading that differs from the last one is held rather than
written down, and only a reading that matches the one before it is compared against what
the channel was last told. A real change is reported an hour later than it used to be,
which is the price of not reporting the ones that change back. The reading is held in
memory rather than the database: losing it on a restart costs one pass of silence, which
is the safe direction to fail in.

The walkout preview pairs ESPN's bio (record, age, height, weight, reach, stance and
country) with the ufcstats.com career numbers for both fighters. A fighter who is not in
the dataset yet, such as a debutant, still gets the ESPN rows.

Every live post names its card above the title, where it reads as which night this is
rather than as a note about the message. Channel boards label their footer "Last updated"
instead, because the bot edits those messages in place.
