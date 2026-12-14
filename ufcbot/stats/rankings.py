"""Rankings from the model's own ratings.

The rating is the one the model trains on: every fighter starts level, and a
result moves it by how surprising it was, so beating a contender is worth more
than beating a debutant. That makes it a measure of who has done the most
against the best, which is close to what a ranking is for.

It is not the UFC's ranking and will not agree with it. Nobody votes, a title
counts for nothing by itself, and a fighter who arrives from another promotion
starts level with everyone else however good they already are.

Three things stop a raw rating from reading as a ranking, and all of them are
handled here rather than in the rating itself:

* A rating is what a fighter has earned, and a fighter who is not fighting is
  not earning. Left alone, someone who retires keeps the number they walked
  away with and outranks everyone still competing for it. So a rating fades
  once a fighter has been out longer than any ordinary gap between bouts.
* Ratings that land on the same number are separated by who got there first,
  so the board is an order all the way down rather than a set of ties.
* A rating is everything a fighter ever earned in the division, so a former
  champion who now loses more than he wins keeps the number his title reign
  left him. Usman was tenth at welterweight at 39 on four losses in five. A
  fighter past his prime, or on a losing run at any age, is left off: see
  :func:`is_off_form`.

All of it is presentation. ``Ledger.elo`` is left exactly as the fights left it, so
what the model trains and predicts on does not change.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

from .birthdates import age_on
from .career import ELO_START, Ledger
from .strength import CENTRE, ESTABLISHED

# Divisions in the order they are usually listed, lightest first.
DIVISION_ORDER = (
    "Strawweight",
    "Flyweight",
    "Bantamweight",
    "Featherweight",
    "Lightweight",
    "Welterweight",
    "Middleweight",
    "Light Heavyweight",
    "Heavyweight",
    "Women's Strawweight",
    "Women's Flyweight",
    "Women's Bantamweight",
    "Women's Featherweight",
)

POUND_FOR_POUND = "Pound for pound"


def is_womens(division: str | None) -> bool:
    return bool(division and division.startswith("Women's"))

# A year covers any ordinary gap between fights, injuries included, so nothing
# happens inside it. Past that, what a fighter holds over the starting rating
# halves for every further year out.
DECAY_GRACE = timedelta(days=365)
DECAY_HALF_LIFE = timedelta(days=365)

# A fighter who has not been seen in this long is not ranked: retired, released,
# or fighting somewhere else. Eighteen months is long enough that a comeback
# from injury is still on the board and short enough that a retirement is not.
ACTIVE_WITHIN = timedelta(days=548)

# UFC fights before a current board will rank you, counted across every
# division, plus a fight in the division in the last eighteen months.
#
# It was three and then six, because the divisional fit credits the opposition
# and does not charge for length, so an unbeaten short record against decent
# names reads as a top-ten one. Six kept Vallejos (5-0, third at featherweight)
# and Kayla Harrison (4-0, first at women's bantamweight) off the boards, with
# about thirty-five others. None was then tried, and put Muhammad Saidov
# fourteenth at light heavyweight on one fight. Two, by request, keeps a
# single result off the board. The fit's shrinkage is what holds a short record
# back past that, and a fighter new to a division still carries part of his
# rating from the others (see strength.carried_over), which is why the count is
# a whole UFC career rather than this division's.
MIN_FIGHTS = 2
# All-time asks what someone did over a career, so it asks for a career.
#
# This is where the longevity preference lives, now that the strength fit's
# shrinkage is set by cross-validation instead. At the honest shrinkage the fit
# is confident about short records, and five fights let Du Plessis at 10-1,
# Evloev at 10-0 and Topuria at 9-1 into the top twelve all time, over Anderson
# Silva. Twelve keeps the names the old setting produced -- the top ten is the
# same ten fighters either way, in a different order -- while saying in one
# number what a regularisation constant used to imply. Khabib, at thirteen, is
# the shortest career it admits.
#
# Five, by request in December 2026, after samples from fifteen down to two.
# Twelve cost the short great careers -- Cormier, Rousey, Cyborg, Du Plessis,
# Topuria -- and left women's featherweight one name long and women's flyweight
# at thirteen. Five lets them in and fills the women's boards; below it,
# four-fight records start pushing out Liddell and Miesha Tate, which an
# all-time list should not do. The length preference that remains is the fit's
# own shrinkage, which holds a short record back.
ALL_TIME_MIN_FIGHTS = 5
# What a belt is worth on an all-time board, in rating points.
#
# A rating cannot say "beat him three times", because it is transitive: it adds
# up every result and a long career outscores a better one. Left to the rating
# alone the board had Holloway above Volkanovski, who beat him three times for
# the belt, and Du Plessis above Anderson Silva. What those boards were missing
# is the thing the sport actually settles arguments with, and the only one the
# fighters are competing for.
#
# Weighed against the gap it has to close: a divisional board spans about 150
# points, so a defence moves a fighter past roughly a tenth of it. Every pairing
# that reads wrong without this reads right with it, and none that read right
# were broken by it.
TITLE_DEFENCE_POINTS = 15
TITLE_WIN_POINTS = 5
# How many to list per division.
DEPTH = 15

# Past his prime: this old, with this many of his last four fights lost.
#
# Asked for by name: Oliveira, Holloway, Usman and Sterling were all on the
# boards in December 2026, each on a record built years earlier. Age alone
# would take Volkanovski, Gaethje and Gane, who are all still winning; a bad
# run alone takes Taira at 27 and Umar Nurmagomedov at 31, who are young
# fighters in a rough patch rather than old ones on the way out. It is the two
# together.
#
# Losses fought for a belt do not count against him, undisputed or interim,
# when every loss in the run was one: Pereira, Pantoja and Merab each lost two
# of four, every one of them for a title. A fighter still fighting for belts is
# not past it. One non-title loss is enough to count the run -- the BMF belt is
# not a title -- which is the line between Pereira and Holloway, who have the
# same four results.
#
# A reigning champion is always kept, and a fighter with no date of birth on
# file is never taken off by this.
PAST_PRIME_AGE = 35
PAST_PRIME_LOSSES = 2
# At any age, three of the last four lost is off the board too, on the same
# terms: not when every loss was for a belt, and never a reigning champion.
# Asked for as the younger half of the same rule. In December 2026 it took ten
# fighters aged 31 to 34, Sandhagen, Buckley, Spivac and Tuivasa among them, and
# no champion.
LOSING_RUN_LOSSES = 3


@dataclass(slots=True)
class Ranked:
    rank: int
    name: str
    rating: int
    """What the board shows: the rating with the layoff fade applied."""
    record: str
    division: str | None
    raw: int = 0
    """The same rating with nothing faded off it. Never shown -- it is how the
    watcher tells a crossing caused by a result from one caused by a layoff
    ending, and it is zero on a board built before this was kept."""
    key: str = ""
    """The dataset key, which is what a board is remembered by between passes."""
    champion: bool = False
    """Whether they hold *this board's* belt. Shown, never ranked on: the rating
    is the rating, and a board that reordered itself around the belt would be the
    UFC's ranking rather than this one's."""
    defences: int = 0
    """Title defences of this board's belt -- of any belt, pound for pound.
    Shown on the all-time boards, where they are most of what the score is made
    of."""
    former_champion: bool = False
    """Held this board's belt once and does not now. On a current board it is
    most of the answer to why someone is up there; on an all-time board the
    absence of it is the interesting half, since it marks out the careers that
    never got a belt."""
    last_fight: date | None = None
    last_result: str | None = None


def rating_on(ledger: Ledger, on: date, division: str | None = None) -> int:
    """What the rating is worth today, faded for however long the fighter has been out.

    Only the margin over the starting rating fades, so a fighter who never got
    above it has nothing to lose, and nobody is ever dragged below where they
    began by sitting still.

    With a division, it is that division's fitted strength fading from the last
    fight held there -- what he did at this weight, against whom, going stale
    while he is away from it.

    Fitted rather than the running rating because a board is a question about a
    division and the running rating cannot answer it in few fights: it
    accumulates, so it pays for how many fights a man has had at the weight
    rather than who he beat. Makhachev took the welterweight belt beating the
    sixth and tenth best in the division and his running welterweight rating
    put him thirtieth, because two fights cannot out-accumulate twelve. The fit
    has him ninth. Both sit on the same scale, centred on ELO_START with a
    tenfold change in the odds every 400 points, so the fade is the same
    arithmetic either way.

    Pound for pound reads the same fit, without the carry-over; see
    pound_for_pound_on.
    """
    rating = ledger.rating_in(division) if division is not None else ledger.elo
    return round(_faded(rating, ledger.last_fight_in(division), on))


def _faded(rating: float, last: date | None, on: date) -> float:
    """A rating's margin over the start, halved for each half-life out past the grace."""
    if last is None:
        return rating
    idle = (on - last) - DECAY_GRACE
    if idle <= timedelta(0):
        return rating
    return ELO_START + (rating - ELO_START) * 0.5 ** (idle / DECAY_HALF_LIFE)


def pound_for_pound_on(ledger: Ledger, on: date) -> int:
    """What a fighter is worth across every division, today.

    Each division counts by how far the fighter's rating there sits above the
    middle, faded for how long he has been away from it.
    The rating is the current boards' own -- finishes counted for more -- as he
    earned it in that division alone (Ledger.division_strength), without the
    carry-over a newcomer gets. With it a man who moved was counted twice, his
    carried rating in the new division being mostly his old one again: Lopes
    went first and Michael Page sixth.

    His best division counts in full. Every other one counts by how many fights
    he has had there, in full at strength.ESTABLISHED: one fight at a new
    weight is one result, however big. Without that Lopes, on one lightweight
    win over Oliveira, sat above Makhachev and Volkanovski.

    Each division fades on its own clock, from the last fight there, as it does
    on that division's board. On one career-wide clock a division left years ago
    kept its full value while he kept fighting elsewhere, and Holland, Chiesa
    and Bryce Mitchell made the top fifteen on old work.

    Added rather than averaged, so two divisions genuinely beat one and a
    division entered but not won in adds nothing rather than subtracting.
    Adding the ratings themselves would instead pay about ELO_START a division
    for turning up, and a journeyman who had moved twice would outscore a
    champion who never needed to.

    Printed on the same scale as a rating by sitting the total back on top of
    ELO_START, so +300 in one division and +100 in another shows 1400 -- a
    number no single divisional board can reach, which is the point.
    """
    margins = sorted(
        (
            (max(0.0, _faded(rating, ledger.last_fight_in(division), on) - ELO_START), division)
            for division, rating in ledger.division_strength.items()
        ),
        reverse=True,
    )
    gained = sum(
        margin * (1.0 if i == 0 else min(1.0, ledger.fights_in(division) / ESTABLISHED))
        for i, (margin, division) in enumerate(margins)
    )
    return round(ELO_START + gained)


def is_fading(ledger: Ledger, on: date, division: str | None = None) -> bool:
    """Whether this fighter's rating is being held down by a layoff.

    Asked of the division the board is about, because that is the clock the
    board's number fades on: a man who fought at lightweight last month is not
    fading there and may well be fading at welterweight, where he has not been
    for three years.
    """
    last = ledger.last_fight_in(division)
    return last is not None and (on - last) > DECAY_GRACE


def _losses_counted(ledger: Ledger) -> int:
    """Losses in the last four, or none when every one of them was for a belt."""
    losses = [belt for result, belt in ledger.last_four if result == "loss"]
    return 0 if all(losses) else len(losses)


def is_past_prime(ledger: Ledger, on: date) -> bool:
    """Too old, and losing too often outside title fights. See PAST_PRIME_AGE.

    Says nothing about belts held: the boards keep a reigning champion
    whatever this says."""
    if ledger.born is None or age_on(ledger.born, on) < PAST_PRIME_AGE:
        return False
    return _losses_counted(ledger) >= PAST_PRIME_LOSSES


def is_losing_run(ledger: Ledger) -> bool:
    """Three of the last four lost, at any age. See LOSING_RUN_LOSSES."""
    return _losses_counted(ledger) >= LOSING_RUN_LOSSES


def is_off_form(ledger: Ledger, on: date) -> bool:
    """Left off the current boards for recent results: past prime or a losing run."""
    return is_past_prime(ledger, on) or is_losing_run(ledger)


def _past_prime_off(ledger: Ledger, on: date, division: str | None) -> bool:
    """Left off this board for recent results, and not its champion."""
    return is_off_form(ledger, on) and not holds_belt(ledger, on, division)


def is_eligible(ledger: Ledger, on: date) -> bool:
    """Ranked at all: enough UFC fights, and seen recently enough to still be active."""
    return _eligible(ledger, on)


def _eligible(ledger: Ledger, on: date, division: str | None = None) -> bool:
    """Ranked on this board: MIN_FIGHTS in the UFC, and seen in the division lately.

    A fighter stands on every division he has fought in within ACTIVE_WITHIN,
    each on its own rating and its own clock: Lopes is a featherweight and,
    since beating Oliveira, a lightweight too.

    A reigning champion is kept whatever the count says.
    """
    last = ledger.last_fight_in(division)
    if last is None or on - last > ACTIVE_WITHIN:
        return False
    # The champion exemption is for a division's own champion, so it is only
    # asked about a division: asking it of the pound-for-pound list would send
    # holds_belt back here for the same fighter, and round again. The order of
    # the test is what stops that.
    return ledger.fights >= MIN_FIGHTS or (
        division is not None and holds_belt(ledger, on, division)
    )


def _ordered(
    ledgers: dict[str, Ledger],
    division: str | None,
    *,
    on: date,
    include_women: bool,
) -> list[Ranked]:
    """Everyone eligible, best first, with ranks shared between fighters too close to separate."""
    # Pound for pound is not a division, so it is not scored like one.
    score = (
        (lambda ledger: rating_on(ledger, on, division))
        if division is not None
        else (lambda ledger: pound_for_pound_on(ledger, on))
    )
    entries = [
        (score(ledger), key, ledger)
        for key, ledger in ledgers.items()
        if _eligible(ledger, on, division)
        and (include_women or not is_womens(division or ledger.division))
        and not _past_prime_off(ledger, on, division)
    ]
    # Equal ratings go to whoever showed it most recently. The first rule here
    # was the opposite -- longest holder first, on the grounds that nobody had
    # taken the number off him -- and it fought the fade: a board that eases
    # absent fighters down was then lifting them back up over the men who had
    # just fought. It put Gutierrez, last seen in October 2025, above Martinez,
    # who had fought a fortnight earlier, on the same 1086. Eight of the nine
    # ties on the boards went that way.
    #
    # Name breaks what is left, so the same board comes back the same way twice
    # running, which is what the change watcher compares against.
    entries.sort(
        key=lambda entry: (-entry[0], -(entry[2].last_fight or date.min).toordinal(), entry[2].name)
    )
    return _ranked(entries, on=on, division=division)


def holds_belt(ledger: Ledger, on: date | None, division: str | None = None) -> bool:
    """Whether to show this fighter as champion of ``division``.

    ``division`` of None asks whether they hold any belt at all, which is what
    pound for pound wants: that board is not about one division, so a champion
    is a champion there.

    The data records that someone won a title fight. It never records a champion
    vacating, being stripped, or being elevated from interim, so the belt is left
    with whoever last won one however long ago that was. The one case that can be
    caught from the data is the champion who has since gone: past the eighteen
    months that take a fighter off the board, they are a former champion whatever
    the last title fight said. That is what had Jon Jones showing as heavyweight
    champion two years after he last held it.
    """
    if ledger.champion_of is None:
        return False
    if division is not None and ledger.champion_of != division:
        return False
    return on is None or _eligible(ledger, on)


def _ranked(
    entries: list[tuple[int, str, Ledger]],
    *,
    home: bool = False,
    on: date | None = None,
    division: str | None = None,
) -> list[Ranked]:
    """Rated entries, best first, one place each.

    ``home`` names each fighter by the division they fought in most rather than
    the one they finished in, which is what an all-time board is asking about.

    Places run straight through. Fighters used to share one when their ratings
    were within a few points, on the argument that a gap that small is inside
    the noise of a single result -- but the board still had to print one of
    them above the other, so it was claiming an order and disclaiming it on the
    same line. The order given is the one the sort made.
    """
    ranked: list[Ranked] = []
    for place, (rating, key, ledger) in enumerate(entries, 1):
        ranked.append(
            Ranked(
                rank=place,
                name=ledger.name,
                rating=rating,
                raw=round(ledger.elo),
                record=ledger.record,
                division=(ledger.home_division or ledger.division) if home else ledger.division,
                key=key,
                champion=holds_belt(ledger, on, division),
                former_champion=(
                    bool(ledger.belts_held)
                    if division is None
                    else division in ledger.belts_held
                )
                and not holds_belt(ledger, on, division),
                defences=ledger.defences_in(division),
                last_fight=ledger.last_fight,
                last_result=ledger.last_result,
            )
        )
    return ranked


def rank_division(
    ledgers: dict[str, Ledger],
    division: str | None,
    *,
    on: date,
    depth: int = DEPTH,
    include_women: bool = True,
) -> list[Ranked]:
    """The best-rated active fighters, in one division or across all of them.

    ``division`` of None ranks everyone, which is the pound-for-pound list, and
    is where ``include_women`` matters: a server that leaves the women's
    divisions out should not find them on that board either.

    A reigning champion is always on it, at whatever rank the rating gives
    them. Ratings are divisional now, so a champion who has just moved up is
    rated on the two or three fights he has had in the division rather than on
    the career that got him there: Makhachev holds the welterweight belt and
    his welterweight rating puts him thirtieth of sixty-one. The board already
    says a champion can sit below a contender, and it is a better answer than
    a welterweight board with no welterweight champion on it.
    """
    board = _ordered(ledgers, division, on=on, include_women=include_women)
    cut = board[:depth]
    if division is not None and not any(entry.champion for entry in cut):
        champion = next((entry for entry in board if entry.champion), None)
        if champion is not None:
            cut = [*cut, champion]
    return cut


def career_points(ledger: Ledger, division: str | None = None) -> float:
    """What a fighter did, on the scale the strength fit works in.

    The fitted strength rather than the rating they ended on, because a career
    judged on its last day is judged on its decline -- Anderson Silva gave back
    120 points going 1-6 at the end and finished below fighters he would have
    beaten in his sleep. And rather than any reading of the running rating,
    because that one starts everybody in the middle and takes a career to leave,
    so every summary of it pays for length. See :mod:`ufcbot.stats.strength`.

    Unrounded, and in rating points rather than the score the boards print: a
    score is six points wide, so ordering on it would tie fighters the record
    separates.

    With a division, it is what they did in that division: the fit from its own
    fights, and the belts and defences that happened in it. One career-wide
    number on a divisional board credits a man there for work done elsewhere --
    McGregor was fourth all time at featherweight on seven of his fifteen
    fights, Pereira third at light heavyweight on seven of thirteen.
    """
    return (
        ledger.strength_in(division)
        + TITLE_DEFENCE_POINTS * ledger.defences_in(division)
        + TITLE_WIN_POINTS * (ledger.title_wins if division is None else _titles_in(ledger, division))
    )


def _titles_in(ledger: Ledger, division: str) -> int:
    """Belts won in one division, which is what its own board should pay for."""
    return sum(1 for won in ledger.belts_held if won == division)


# How many rating points go into one point of career score. The all-time number
# used to be on the rating scale and got read against the current board, which
# is a comparison between two different measurements: Evloev shows 1160 now and
# 1257 all time, and the 97 points between them are not 97 points of anything.
# At nine to one, Jones is on 96 and the bottom of a divisional all-time board is
# in the twenties, so nothing on either board reads as a rating. It was six while
# the fit shrank harder; the fit now spreads more than twice as wide, and the
# divisor follows it to keep the printed number the same size.
#
# Nothing caps it, and it is not out of a hundred: whoever passes Jones scores
# over 100, which is the scale working rather than breaking. Fixed rather than
# fitted to the field, so a fighter's score does not move when somebody else
# fights.
RATING_POINTS_PER_SCORE = 9.0


def career_score(ledger: Ledger, division: str | None = None) -> int:
    """What a fighter did, as a score on its own scale. Higher is better.

    Two figures rather than four so that it is visibly not the rating printed
    above it, and open at the top: there is no best possible career to be a
    fraction of, and whoever passes Jones goes over 100.

    It is floored at zero, which is the one bound that is real. A board is cut
    to fifteen long after this is computed, and in a division thin enough that
    a losing record reaches the board, a negative reads as a broken number
    rather than as a bad career.
    """
    return max(0, round((career_points(ledger, division) - CENTRE) / RATING_POINTS_PER_SCORE))


def all_ranked(
    ledgers: dict[str, Ledger], division: str | None, *, on: date, include_women: bool = True
) -> list[Ranked]:
    """Everyone eligible in a division, in order, with no cut.

    The boards print the top of this. The ratings watcher reads all of it, so
    that crossing the line the boards cut at is an ordinary crossing between the
    fighters either side of it.
    """
    return _ordered(ledgers, division, on=on, include_women=include_women)


def all_time(
    ledgers: dict[str, Ledger],
    division: str | None,
    *,
    depth: int = DEPTH,
    include_women: bool = True,
    on: date | None = None,
) -> list[Ranked]:
    """The greatest careers, in one division or across all of them.

    Not the board above with the filter taken off. That board answers who is
    best now and answers it with a rating; this one answers who was ever best,
    and the running rating cannot. It is transitive, so it had Holloway above
    Volkanovski, who beat him three times for the belt; and it accumulates from a
    standing start, so it paid nearly twice as much for another ten fights as for
    another ten points of win rate. So this ranks on :func:`career_score`: how
    good a fighter was, fitted from every fight at once, plus what he won.

    Nothing is faded and nobody is dropped for not having fought lately. A
    fighter is listed in the division they fought in most rather than the one
    they finished in, or St-Pierre is a middleweight and Jones a heavyweight.
    """
    entries = [
        (career_score(ledger, division), key, ledger)
        for key, ledger in ledgers.items()
        if ledger.fights_in(division) >= ALL_TIME_MIN_FIGHTS
        and (division is None or (ledger.home_division or ledger.division) == division)
        and (include_women or not is_womens(ledger.home_division or ledger.division))
    ]
    # Sorted on the unrounded points and printed as the score: two careers that
    # print the same number are almost never equal underneath, and the points
    # say which way round they go.
    entries.sort(key=lambda entry: (-career_points(entry[2], division), entry[2].name))
    return _ranked(entries, home=True, on=on, division=division)[:depth]


def standing(ledgers: dict[str, Ledger], key: str, *, on: date) -> Ranked | None:
    """Where one fighter sits in their own division, or None when they are not ranked.

    Unbounded depth: a fighter 30th in their division is still worth telling,
    where the boards only print the top of each.
    """
    ledger = ledgers.get(key)
    if ledger is None or ledger.division is None:
        return None
    # Their current division, which is the one they last made weight for.
    # Not ranked in it -- a visitor with one fight there -- is no standing.
    if not _eligible(ledger, on, ledger.division):
        return None
    return _find(_ordered(ledgers, ledger.division, on=on, include_women=True), key)


def pound_for_pound_rank(ledgers: dict[str, Ledger], key: str, *, on: date) -> Ranked | None:
    """Where a fighter sits across every division, or None when they are not ranked."""
    ledger = ledgers.get(key)
    if ledger is None or not _eligible(ledger, on):
        return None
    return _find(_ordered(ledgers, None, on=on, include_women=True), key)


def _find(ranked: list[Ranked], key: str) -> Ranked | None:
    return next((entry for entry in ranked if entry.key == key), None)


def divisions_with_fighters(
    ledgers: dict[str, Ledger], *, on: date, include_women: bool = True
) -> list[str]:
    """Divisions that have anyone to rank, in the usual order.

    Asked of each division rather than read off each fighter, because a fighter
    is no longer in exactly one. A man with twelve welterweight fights and five
    at middleweight stands on both boards, and the middleweight board exists
    whether or not it is where he fought last.
    """
    present = {
        division
        for division in DIVISION_ORDER
        if any(_eligible(ledger, on, division) for ledger in ledgers.values())
    }
    return [
        division
        for division in DIVISION_ORDER
        if division in present and (include_women or not is_womens(division))
    ]
