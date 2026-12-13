"""The analysis behind a breakdown: every fact worth saying about one matchup.

Everything a breakdown leans on is worked out here, in code, with the numbers
attached:

* where each fighter's rates sit against the active roster, because "absorbs 4.65 a
  minute" means nothing until it is "more than 83% of the division";
* what happened *inside* recent fights, round by round, because the result line
  hides the story -- a knockout win can come from a fighter who was losing every
  exchange until it landed;
* how and when each fighter has been beaten, and by what kind of fighter, which is
  the blueprint the other corner will be asked about;
* what happens to their output late, and whether they have ever been there;
* the specific collisions between the two: one fighter's takedowns against the
  other's defence, one fighter's output against the other's habit of absorbing it,
  the fighters both have met.

Each fact is a sentence a reader can check against ufcstats.com. Nothing here
knows about camps, injuries, quotes or line movement, so no breakdown mentions them.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from statistics import median

from .record import Fight, Profile, Rates, Records, Side, key

ACTIVE_WITHIN = timedelta(days=3 * 365)
MIN_ROSTER_SECONDS = 30 * 60
"""Half an hour in the cage before a fighter's rates count towards the roster.
Below that one bad night is most of the sample."""

RECENT = 6
BLUEPRINT_WITHIN = timedelta(days=6 * 365)
"""How far back a loss still says something about the fighter as they are now."""

WRESTLER_TD15 = 2.0
GRAPPLER_SUB15 = 0.9
VOLUME_SLPM = 5.0

DIVISION_LIMITS = (
    ("strawweight", 115),
    ("flyweight", 125),
    ("bantamweight", 135),
    ("featherweight", 145),
    ("lightweight", 155),
    ("welterweight", 170),
    ("middleweight", 185),
    ("light heavyweight", 205),
    ("heavyweight", 265),
)


def division_of(weight_class: str) -> str | None:
    text = weight_class.lower()
    prefix = "women's " if "women" in text else ""
    # Longest names first, so "light heavyweight" is not read as "heavyweight".
    for name, _ in sorted(DIVISION_LIMITS, key=lambda d: -len(d[0])):
        if name in text:
            return prefix + name
    return None


def _pct(part: float, whole: float) -> float | None:
    return part / whole if whole else None


def _per(count: float, seconds: float, minutes: float = 1.0) -> float | None:
    return count / (seconds / 60) * minutes if seconds else None


def _mmss(seconds: int) -> str:
    return f"{seconds // 60}:{seconds % 60:02d}"


def _fmt(value: float | None, spec: str = ".2f") -> str:
    return "n/a" if value is None else format(value, spec)


# -- rates and where they sit -------------------------------------------------


@dataclass(slots=True)
class RateSet:
    slpm: float | None
    sapm: float | None
    accuracy: float | None
    defence: float | None
    td15: float | None
    td_accuracy: float | None
    td_defence: float | None
    td_faced15: float | None
    sub15: float | None
    ctrl_share: float | None
    controlled_share: float | None
    kd15: float | None
    kd_absorbed15: float | None

    @classmethod
    def of(cls, rates: Rates) -> RateSet:
        me, them, secs = rates.me, rates.them, rates.seconds
        return cls(
            slpm=_per(me.sig, secs),
            sapm=_per(them.sig, secs),
            accuracy=_pct(me.sig, me.sig_att),
            defence=None if not them.sig_att else 1 - them.sig / them.sig_att,
            td15=_per(me.td, secs, 15),
            td_accuracy=_pct(me.td, me.td_att),
            td_defence=None if not them.td_att else 1 - them.td / them.td_att,
            td_faced15=_per(them.td_att, secs, 15),
            sub15=_per(me.sub_att, secs, 15),
            ctrl_share=_pct(me.ctrl, secs),
            controlled_share=_pct(them.ctrl, secs),
            kd15=_per(me.kd, secs, 15),
            kd_absorbed15=_per(them.kd, secs, 15),
        )


PERCENTILE_FIELDS = (
    "slpm", "sapm", "accuracy", "defence", "td15", "td_accuracy",
    "td_defence", "sub15", "ctrl_share", "controlled_share",
)


class Roster:
    """The active roster's rates, to say where one fighter's numbers rank."""

    def __init__(self, rates: dict[str, Rates], today: date) -> None:
        cutoff = today - ACTIVE_WITHIN
        self.columns: dict[str, list[float]] = {f: [] for f in PERCENTILE_FIELDS}
        self.size = 0
        for rate in rates.values():
            if rate.seconds < MIN_ROSTER_SECONDS or rate.last is None or rate.last < cutoff:
                continue
            self.size += 1
            row = RateSet.of(rate)
            for name in PERCENTILE_FIELDS:
                value = getattr(row, name)
                if value is not None:
                    self.columns[name].append(value)
        for column in self.columns.values():
            column.sort()

    def rank(self, name: str, value: float | None) -> int | None:
        """Share of active fighters with a lower value, 0-100."""
        column = self.columns.get(name) or []
        if value is None or not column:
            return None
        below = sum(1 for v in column if v < value)
        return round(100 * below / len(column))


# -- one fighter ---------------------------------------------------------------


@dataclass(slots=True)
class RoundProfile:
    number: int
    fights: int
    landed_pm: float
    absorbed_pm: float


@dataclass(slots=True)
class FighterFacts:
    key: str
    name: str
    profile: Profile | None
    fights: list[Fight]
    rates: RateSet
    ranks: dict[str, int | None]
    styles: list[str]
    age: float | None
    lines: list[str] = field(default_factory=list)
    """Everything said about this fighter alone, one fact per line."""
    woman: bool = False

    @property
    def he(self) -> str:
        return "she" if self.woman else "he"

    @property
    def his(self) -> str:
        return "her" if self.woman else "his"

    @property
    def him(self) -> str:
        return "her" if self.woman else "him"


def _record(fights: list[Fight]) -> str:
    w = sum(f.result == "W" for f in fights)
    l = sum(f.result == "L" for f in fights)
    d = sum(f.result == "D" for f in fights)
    nc = sum(f.result == "NC" for f in fights)
    text = f"{w}-{l}" + (f"-{d}" if d else "")
    return text + (f" ({nc} NC)" if nc else "")


def styles_of(rates: RateSet, landed: Side) -> list[str]:
    """Plain labels for how someone fights, from what they actually do."""
    tags = []
    total = landed.sig or 0
    if rates.td15 is not None and rates.td15 >= WRESTLER_TD15:
        tags.append("wrestler")
    if rates.sub15 is not None and rates.sub15 >= GRAPPLER_SUB15:
        tags.append("submission threat")
    if rates.ctrl_share is not None and rates.ctrl_share >= 0.25:
        tags.append("top-control grappler")
    if total:
        if landed.distance / total >= 0.75 and (rates.td15 or 0) < 1.0:
            tags.append("distance striker")
        if landed.clinch / total >= 0.2:
            tags.append("clinch fighter")
        if landed.ground / total >= 0.25:
            tags.append("ground-and-pound")
        if landed.leg / total >= 0.2:
            tags.append("leg kicker")
        if landed.body / total >= 0.2:
            tags.append("body attacker")
        if landed.head / total >= 0.75:
            tags.append("head hunter")
    if rates.slpm is not None and rates.slpm >= VOLUME_SLPM:
        tags.append("high-volume")
    if rates.kd15 is not None and rates.kd15 >= 0.6:
        tags.append("knockdown power")
    return tags or ["all-rounder"]


def round_profile(fights: list[Fight]) -> list[RoundProfile]:
    """Output and intake per minute by round number, over every round fought."""
    buckets: dict[int, list] = {}
    for fight in fights:
        for r in fight.rounds:
            bucket = buckets.setdefault(r.number, [0, 0, 0, 0])
            bucket[0] += 1
            bucket[1] += r.seconds
            bucket[2] += r.me.sig
            bucket[3] += r.them.sig
    return [
        RoundProfile(n, b[0], b[2] / (b[1] / 60), b[3] / (b[1] / 60))
        for n, b in sorted(buckets.items())
        if b[1]
    ]


def describe_fight(fight: Fight, name: str) -> str:
    """One fight, with what the result line leaves out."""
    me, them = fight.totals()
    when = fight.on.strftime("%b %Y") if fight.on else "?"
    outcome = {"W": "beat", "L": "lost to", "D": "drew with", "NC": "no contest with"}[fight.result]
    how = fight.method.replace("Decision - ", "").strip() or "?"
    if fight.finished or fight.method_class == "other":
        how += f", R{fight.end_round} {fight.end_time}"
        if fight.details:
            how += f" ({fight.details.lower()})"
    rounds = f"{fight.scheduled_rounds}-round"
    tags = []
    if fight.title_fight:
        tags.append("title fight")
    division = division_of(fight.weight_class)
    if division:
        tags.append(division)
    head = f"{when}: {name} {outcome} {fight.opponent} — {how}. {rounds}{', ' + ', '.join(tags) if tags else ''}."
    if not fight.rounds:
        return head + " (No round stats.)"
    parts = [
        f"Sig. strikes {me.sig}-{them.sig}",
        f"takedowns {me.td}/{me.td_att} vs {them.td}/{them.td_att}",
        f"control {_mmss(me.ctrl)} vs {_mmss(them.ctrl)}",
    ]
    if me.kd or them.kd:
        parts.append(f"knockdowns {me.kd}-{them.kd}")
    if me.sub_att or them.sub_att:
        parts.append(f"sub attempts {me.sub_att}-{them.sub_att}")
    by_round = ", ".join(f"R{r.number} {r.me.sig}-{r.them.sig}" for r in fight.rounds)
    text = f"{head} {'; '.join(parts)}. Strikes by round: {by_round}."

    # The story the result hides: who was winning before it ended.
    if fight.finished and len(fight.rounds) >= 1:
        before = fight.rounds[:-1]
        last = fight.rounds[-1]
        if before:
            mine = sum(r.me.sig for r in before)
            theirs = sum(r.them.sig for r in before)
            ctrl_m = sum(r.me.ctrl for r in before)
            ctrl_t = sum(r.them.ctrl for r in before)
            text += (
                f" Before the finishing round it was {mine}-{theirs} on strikes"
                f" and {_mmss(ctrl_m)}-{_mmss(ctrl_t)} on control."
            )
        else:
            text += f" Inside that one round it was {last.me.sig}-{last.them.sig} on strikes."
        mine_before = sum(r.me.sig for r in before) if before else last.me.sig
        theirs_before = sum(r.them.sig for r in before) if before else last.them.sig
        # A real margin, not 4-3: both a ratio and a count.
        if fight.result == "W" and theirs_before >= mine_before * 1.3 and theirs_before - mine_before >= 8:
            text += f" {name} was being outlanded until the finish."
        if fight.result == "L" and mine_before > theirs_before and mine_before - theirs_before >= 5:
            text += f" {name} was ahead on strikes when it ended."
    if fight.result != "W" and not fight.finished and fight.rounds:
        late = fight.rounds[-2:] if len(fight.rounds) >= 4 else []
        if late:
            text += " Last two rounds: " + ", ".join(f"R{r.number} {r.me.sig}-{r.them.sig}" for r in late) + "."
    return text


def build_fighter(name: str, records: Records, roster: Roster, today: date) -> FighterFacts:
    k = key(name)
    fights = records.fights.get(k, [])
    profile = records.profiles.get(k)
    totals = records.rates.get(k) or Rates()
    rates = RateSet.of(totals)
    ranks = {f: roster.rank(f, getattr(rates, f)) for f in PERCENTILE_FIELDS}
    styles = styles_of(rates, totals.me)
    age = (today - profile.dob).days / 365.25 if profile and profile.dob else None
    display = profile.name if profile else name
    facts = FighterFacts(k, display, profile, fights, rates, ranks, styles, age)
    facts.woman = any("women" in f.weight_class.lower() for f in fights)
    lines = facts.lines

    # Who they are.
    bits = []
    if age is not None:
        bits.append(f"age {age:.0f}")
    if profile and profile.height:
        bits.append(f"{int(profile.height) // 12}'{int(profile.height) % 12}\"")
    if profile and profile.reach:
        bits.append(f"{profile.reach:.0f}\" reach")
    if profile and profile.stance:
        bits.append(profile.stance.lower())
    lines.append(f"Physical: {', '.join(bits) or 'unknown'}.")
    pro = records.pro.get(k) or []
    if pro:
        w = sum(f["result"] == "W" for f in pro)
        l = sum(f["result"] == "L" for f in pro)
        d = sum(f["result"] == "D" for f in pro)
        lines.append(f"Professional record (every promotion): {w}-{l}" + (f"-{d}" if d else "") + ".")
        if records.newest_event:
            later = [f for f in pro if (f.get("on") or "") > records.newest_event.isoformat()]
            if later:
                lines.append(
                    "Fought since the round-by-round stats end (result only, no stats): "
                    + "; ".join(f"{f['on']} {f['result']} vs {f['opponent']} ({f['event']})" for f in later)
                    + "."
                )
    if not fights:
        lines.append("No UFC fights in the data: a UFC debut, so there are no UFC stats.")
        if pro:
            lines.append(
                "Last five pro fights, newest first: "
                + "; ".join(f"{f['result']} vs {f['opponent']} ({f['event']}, {f['on'][:4]})" for f in pro[:5])
                + "."
            )
        return facts

    wins = [f for f in fights if f.result == "W"]
    losses = [f for f in fights if f.result == "L"]
    split = lambda fs: ", ".join(  # noqa: E731
        f"{sum(f.method_class == c for f in fs)} {label}"
        for c, label in (("ko", "KO/TKO"), ("sub", "submission"), ("dec", "decision"))
    )
    lines.append(f"UFC record {_record(fights)} in {len(fights)} fights. Wins: {split(wins)}. Losses: {split(losses)}.")
    recent = fights[-5:]
    lines.append("Last five, oldest first: " + " ".join(f.result for f in recent) + ".")
    streak_kind, streak = fights[-1].result, 0
    for f in reversed(fights):
        if f.result != streak_kind:
            break
        streak += 1
    if streak >= 2 and streak_kind in "WL":
        lines.append(f"On a {streak}-fight {'winning' if streak_kind == 'W' else 'losing'} streak.")
    if fights[-1].on:
        layoff = (today - fights[-1].on).days
        lines.append(f"Last fought {fights[-1].on:%b %d, %Y} ({layoff // 30} months ago).")
    early = [f for f in wins if f.finished and f.end_round == 1]
    if wins:
        finish_rate = sum(f.finished for f in wins) / len(wins)
        lines.append(f"Finishes {finish_rate:.0%} of UFC wins; {len(early)} in the first round.")
    finished_losses = [f for f in losses if f.finished]
    if finished_losses:
        lines.append(
            f"Stopped {len(finished_losses)} times in the UFC"
            + (", the last six: " if len(finished_losses) > 6 else ": ")
            + "; ".join(
                f"{f.opponent} ({'KO/TKO' if f.method_class == 'ko' else 'submission'}, R{f.end_round} {f.end_time}, {f.on:%Y})"
                for f in finished_losses[-6:]
                if f.on
            )
            + "."
        )
    else:
        lines.append("Never stopped in the UFC.")

    # Rates, each against the roster.
    def ranked(label: str, field_name: str, spec: str, *, more: str = "higher than") -> str:
        value = getattr(rates, field_name)
        if value is None:
            # Never attempted one: a rate of nothing, not a 0%.
            return f"{label} n/a"
        rank = ranks.get(field_name)
        percent = spec.endswith("%")
        shown = format(value * 100 if percent else value, spec.rstrip("%")) + ("%" if percent else "")
        if rank is None:
            return f"{label} {shown}"
        if rank >= 99:
            return f"{label} {shown} (the highest of any active UFC fighter)"
        if rank <= 1:
            return f"{label} {shown} (the lowest of any active UFC fighter)"
        return f"{label} {shown} ({more} {rank}% of active UFC fighters)"

    lines.append(
        "Striking: "
        + "; ".join(
            [
                ranked("lands", "slpm", ".2f") + " sig. strikes a minute",
                ranked("absorbs", "sapm", ".2f") + " a minute",
                ranked("accuracy", "accuracy", ".0f%"),
                ranked("strike defence", "defence", ".0f%"),
            ]
        )
        + "."
    )
    grappling = [
        ranked("takedowns per 15 min", "td15", ".2f"),
        ranked("takedown accuracy", "td_accuracy", ".0f%"),
        ranked("takedown defence", "td_defence", ".0f%"),
        ranked("submission attempts per 15", "sub15", ".2f"),
        ranked("time in top control", "ctrl_share", ".0f%"),
        ranked("time controlled by opponents", "controlled_share", ".0f%"),
    ]
    lines.append("Grappling: " + "; ".join(grappling) + ".")
    landed = totals.me
    if landed.sig:
        lines.append(
            "Where the landed strikes go: "
            f"head {landed.head / landed.sig:.0%}, body {landed.body / landed.sig:.0%}, legs {landed.leg / landed.sig:.0%}; "
            f"at distance {landed.distance / landed.sig:.0%}, clinch {landed.clinch / landed.sig:.0%}, ground {landed.ground / landed.sig:.0%}."
        )
    if rates.kd15 is not None:
        lines.append(
            f"Knockdowns scored {totals.me.kd}, knockdowns suffered {totals.them.kd} in UFC fights."
        )
    lines.append("Style read from the numbers: " + ", ".join(styles) + ".")

    # Late rounds.
    profile_rounds = round_profile(fights)
    if profile_rounds:
        lines.append(
            "Output by round across the career (sig. strikes landed-absorbed per minute, fights that reached it): "
            + "; ".join(f"R{p.number} {p.landed_pm:.1f}-{p.absorbed_pm:.1f} ({p.fights})" for p in profile_rounds)
            + "."
        )
    five = [f for f in fights if f.scheduled_rounds >= 5]
    reached4 = [f for f in fights if f.rounds and f.rounds[-1].number >= 4]
    full25 = [f for f in fights if f.method_class == "dec" and f.scheduled_rounds >= 5]
    longest = max(fights, key=lambda f: f.seconds)
    lines.append(
        f"Championship rounds: {len(five)} five-round fights, {len(reached4)} reached round 4, "
        f"{len(full25)} went the full 25 minutes. Longest fight {_mmss(longest.seconds)} (vs {longest.opponent})."
    )

    # Divisions.
    divisions: dict[str, int] = {}
    for f in fights:
        d = division_of(f.weight_class) or "catchweight/other"
        divisions[d] = divisions.get(d, 0) + 1
    lines.append(
        "UFC fights by division: " + ", ".join(f"{d} {n}" for d, n in sorted(divisions.items(), key=lambda x: -x[1])) + "."
    )
    return facts


# -- the two of them --------------------------------------------------------------


@dataclass(slots=True)
class Matchup:
    a: FighterFacts
    b: FighterFacts
    scheduled_rounds: int
    division: str | None
    today: date
    lines: list[str] = field(default_factory=list)
    """What the two careers say about each other."""
    recent_a: list[str] = field(default_factory=list)
    recent_b: list[str] = field(default_factory=list)
    model_lines: list[str] = field(default_factory=list)
    pick: str | None = None
    roster_size: int = 0


def _style_overlap(styles: list[str], other: list[str]) -> list[str]:
    return [s for s in styles if s in other and s != "all-rounder"]


def _blueprints(victim: FighterFacts, attacker: FighterFacts, records: Records, today: date) -> list[str]:
    """The victim's losses to fighters who fight the way the attacker does."""
    out = []
    since = today - BLUEPRINT_WITHIN
    for f in victim.fights:
        if f.result != "L" or f.on is None or f.on < since:
            continue
        opp = records.rates.get(key(f.opponent))
        if opp is None:
            continue
        opp_styles = styles_of(RateSet.of(opp), opp.me)
        shared = _style_overlap(opp_styles, attacker.styles)
        if shared:
            out.append(
                f"{victim.name} lost to {f.opponent} ({', '.join(opp_styles)}), who shares "
                f"{attacker.name}'s {', '.join(shared)} profile: {describe_fight(f, victim.name)}"
            )
    return out[-3:]


def _takedown_history(defender: FighterFacts, records: Records) -> str | None:
    """How the defender's takedown defence held up against real wrestlers."""
    rows = []
    for f in defender.fights:
        opp = records.rates.get(key(f.opponent))
        if opp is None or not f.rounds:
            continue
        opp_rates = RateSet.of(opp)
        if (opp_rates.td15 or 0) < WRESTLER_TD15:
            continue
        me, them = f.totals()
        rows.append(f"{f.opponent} went {them.td}/{them.td_att} with {_mmss(them.ctrl)} control ({f.result})")
    if not rows:
        return None
    return f"{defender.name} against wrestlers (2+ takedowns per 15 for their career): " + "; ".join(rows[-5:]) + "."


def build(
    name_a: str,
    name_b: str,
    records: Records,
    *,
    scheduled_rounds: int = 3,
    division: str | None = None,
    today: date | None = None,
    prediction=None,
    odds: tuple[int, int] | None = None,
) -> Matchup:
    today = today or date.today()
    roster = Roster(records.rates, today)
    a = build_fighter(name_a, records, roster, today)
    b = build_fighter(name_b, records, roster, today)
    m = Matchup(a, b, scheduled_rounds, division, today, roster_size=roster.size)
    # A debutant has no fights to say so; the division, or the opponent, does.
    if (division and "women" in division) or a.woman or b.woman:
        a.woman = b.woman = True
    lines = m.lines

    lines.append(f"This fight: {scheduled_rounds} rounds" + (f", {division}" if division else "") + ".")

    # Physical gaps.
    pa, pb = a.profile, b.profile
    if pa and pb and pa.reach and pb.reach and pa.reach != pb.reach:
        longer, shorter = (a, b) if pa.reach > pb.reach else (b, a)
        lines.append(f"Reach: {longer.name} has {abs(pa.reach - pb.reach):.0f} inches on {shorter.name}.")
    if pa and pb and pa.height and pb.height and abs(pa.height - pb.height) >= 2:
        taller = a if pa.height > pb.height else b
        lines.append(f"Height: {taller.name} is {abs(pa.height - pb.height):.0f} inches taller.")
    if a.age is not None and b.age is not None and abs(a.age - b.age) >= 3:
        older = a if a.age > b.age else b
        lines.append(f"Age: {older.name} is {abs(a.age - b.age):.0f} years older ({a.age:.0f} vs {b.age:.0f}).")

    # Division change.
    if division:
        for f in (a, b):
            at_weight = [x for x in f.fights if division_of(x.weight_class) == division]
            if f.fights and not at_weight:
                others = sorted({division_of(x.weight_class) or "catchweight" for x in f.fights})
                lines.append(f"Division change: this is {f.name}'s first UFC fight at {division}; before now: {', '.join(others)}.")
            elif f.fights and len(at_weight) < len(f.fights) / 2:
                lines.append(f"{f.name} has only {len(at_weight)} of {len(f.fights)} UFC fights at {division}.")

    # The exchanges.
    for x, y in ((a, b), (b, a)):
        rx, ry = x.rates, y.rates
        if rx.slpm is not None and ry.sapm is not None:
            lines.append(
                f"{x.name} lands {rx.slpm:.2f} a minute; {y.name} absorbs {ry.sapm:.2f} "
                f"(strike defence {_fmt(ry.defence and ry.defence * 100, '.0f')}%)."
            )
    da = (a.rates.slpm or 0) - (a.rates.sapm or 0)
    db = (b.rates.slpm or 0) - (b.rates.sapm or 0)
    lines.append(f"Career striking differential per minute: {a.name} {da:+.2f}, {b.name} {db:+.2f}.")

    # The takedown battle.
    for x, y in ((a, b), (b, a)):
        rx, ry = x.rates, y.rates
        if (rx.td15 or 0) >= 1.0:
            lines.append(
                f"Takedown battle: {x.name} averages {rx.td15:.2f} per 15 at {_fmt(rx.td_accuracy and rx.td_accuracy * 100, '.0f')}%; "
                f"{y.name} defends {_fmt(ry.td_defence and ry.td_defence * 100, '.0f')}% and spends "
                f"{_fmt(ry.controlled_share and ry.controlled_share * 100, '.0f')}% of fight time controlled."
            )
            history = _takedown_history(y, records)
            if history:
                lines.append(history)
        if (rx.sub15 or 0) >= 0.5:
            subbed = [f for f in y.fights if f.result == "L" and f.method_class == "sub"]
            lines.append(
                f"Submission threat: {x.name} attempts {rx.sub15:.2f} per 15; "
                f"{y.name} has been submitted {len(subbed)} times in the UFC."
            )

    # Late rounds, if this fight has any.
    if scheduled_rounds >= 5:
        for f in (a, b):
            reached = [x for x in f.fights if x.rounds and x.rounds[-1].number >= 4]
            prof = {p.number: p for p in round_profile(f.fights)}
            line = f"{f.name} has reached round 4 in {len(reached)} UFC fights."
            if 1 in prof and 4 in prof:
                line += (
                    f" Landed per minute R1 {prof[1].landed_pm:.1f} vs R4 {prof[4].landed_pm:.1f}"
                    + (f" vs R5 {prof[5].landed_pm:.1f}" if 5 in prof else "")
                    + f"; absorbed R1 {prof[1].absorbed_pm:.1f} vs R4 {prof[4].absorbed_pm:.1f}"
                    + (f" vs R5 {prof[5].absorbed_pm:.1f}" if 5 in prof else "")
                    + "."
                )
            lines.append(line)

    # Common opponents.
    opp_a = {key(f.opponent): f for f in a.fights}
    opp_b = {key(f.opponent): f for f in b.fights}
    for k in sorted(set(opp_a) & set(opp_b), key=lambda k: opp_a[k].on or date.min):
        fa, fb = opp_a[k], opp_b[k]
        lines.append(
            f"Common opponent {fa.opponent}: {describe_fight(fa, a.name)} || {describe_fight(fb, b.name)}"
        )

    # Previous meetings.
    met = [f for f in a.fights if key(f.opponent) == b.key]
    for f in met:
        lines.append(f"They have met before: {describe_fight(f, a.name)}")

    # Blueprints.
    lines.extend(_blueprints(b, a, records, today))
    lines.extend(_blueprints(a, b, records, today))

    m.recent_a = [describe_fight(f, a.name) for f in a.fights[-RECENT:]]
    m.recent_b = [describe_fight(f, b.name) for f in b.fights[-RECENT:]]

    if odds:
        oa, ob = odds
        lines.append(f"Betting line: {a.name} {oa:+d}, {b.name} {ob:+d}.")

    if prediction is not None:
        m.model_lines, m.pick = _model_lines(prediction, a, b, scheduled_rounds)
    return m


METHOD_WORDS = {"ko": "KO/TKO", "sub": "submission", "dec_u": "unanimous decision", "dec_s": "split decision"}


def _finish_round(winner: FighterFacts, loser: FighterFacts, method: str, scheduled: int) -> int:
    """Where a finish of this kind usually lands for these two."""
    rounds = [f.end_round for f in winner.fights if f.result == "W" and f.method_class == method]
    rounds += [f.end_round for f in loser.fights if f.result == "L" and f.method_class == method]
    if not rounds:
        return 2
    return max(1, min(scheduled, round(median(rounds))))


def _model_lines(prediction, a: FighterFacts, b: FighterFacts, scheduled: int) -> tuple[list[str], str]:
    pa = prediction.prob_a
    fav, dog = (a, b) if pa >= 0.5 else (b, a)
    fav_prob = max(pa, 1 - pa)
    fav_methods = prediction.methods_a if fav is a else prediction.methods_b
    dog_methods = prediction.methods_b if fav is a else prediction.methods_a
    lines = [
        f"The bot's model (trained on every UFC fight; 64.7% accurate on recent fights): "
        f"{fav.name} {fav_prob:.0%}, {dog.name} {1 - fav_prob:.0%}.",
        "How each wins, by the model: "
        + "; ".join(
            f"{who.name} by {METHOD_WORDS.get(m, m)} {p:.0%}"
            for who, methods in ((fav, fav_methods), (dog, dog_methods))
            for m, p in sorted(methods.items(), key=lambda x: -x[1])
            if p >= 0.03
        )
        + ".",
        f"Chance it goes to the judges: {prediction.goes_to_judges:.0%}.",
    ]
    finish = {m: p for m, p in fav_methods.items() if m in ("ko", "sub")}
    decision = sum(p for m, p in fav_methods.items() if m.startswith("dec"))
    if finish and max(finish.values()) > decision:
        method = max(finish, key=finish.get)
        rnd = _finish_round(fav, dog, method, scheduled)
        pick = f"{fav.name} by {METHOD_WORDS[method]}, round {rnd}"
    else:
        pick = f"{fav.name} by decision"
    if fav_prob < 0.57:
        pick += " (close fight: the model has it near a coin flip)"
    return lines, pick


def render(m: Matchup) -> str:
    """The full fact sheet, for reading from the command line (``--facts-only``)."""
    out = [f"MATCHUP: {m.a.name} vs {m.b.name}", ""]
    for f, recent in ((m.a, m.recent_a), (m.b, m.recent_b)):
        out.append(f"== {f.name} ==")
        out.extend(f"- {line}" for line in f.lines)
        if recent:
            out.append("Recent UFC fights, oldest first:")
            out.extend(f"  * {line}" for line in recent)
        out.append("")
    out.append("== How they match up ==")
    out.extend(f"- {line}" for line in m.lines)
    if m.model_lines:
        out.append("")
        out.append("== The bot's prediction model ==")
        out.extend(f"- {line}" for line in m.model_lines)
    if m.pick:
        out.append("")
        out.append(f"PICK TO DEFEND: {m.pick}")
    out.append("")
    out.append(
        f"(Roster percentiles are against {m.roster_size} fighters active in the UFC in the last three years. "
        "All numbers are UFC fights only.)"
    )
    return "\n".join(out)
