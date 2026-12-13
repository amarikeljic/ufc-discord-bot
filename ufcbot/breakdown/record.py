"""Every UFC fight two people have had, round by round, read straight off the CSVs.

The ledgers the model trains on hold career totals, which is the right shape for
a model and the wrong one for a breakdown. A breakdown's best material is inside
single fights: who was ahead on the scorecards before the knockout, how much a
man's output drops in the fourth round, how many of eleven takedowns a wrestler
actually landed on him. Those live in the per-round rows of
``ufc_fight_stats.csv`` and nowhere else.

Read with the standard library rather than pandas. The bot keeps pandas out of
its own process (it costs ~150 MB to import and the refresh runs it in a
worker), and one pass over the files takes well under a second. Only the two
fighters' bouts are kept in full; everybody else is reduced to the handful of
career totals the roster percentiles need, which is what keeps a call small.
"""

from __future__ import annotations

import csv
import json
import re
import threading
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

from ..util import normalise

EVENTS = "ufc_event_details.csv"
RESULTS = "ufc_fight_results.csv"
STATS = "ufc_fight_stats.csv"
TOTT = "ufc_fighter_tott.csv"
ESPN_CAREERS = "espn_careers.json"

_BOUT_SPLIT = re.compile(r"\s+vs\.?\s+")
_OF = re.compile(r"^\s*(\d+)\s+of\s+(\d+)\s*$")
_ROUND_LENGTHS = re.compile(r"\(([\d\-]+)\)")
_ROUND_NO = re.compile(r"(\d+)")

# Kept in step with ``stats.dataset.ALIASES``, which cannot be imported here
# without importing pandas with it.
ALIASES = {
    "patricio freire": "Patricio Pitbull",
    "kai kamaka": "Kai Kamaka III",
}


def key(name: str) -> str:
    """The key a fighter is filed under: aliases folded, accents and case gone."""
    folded = normalise(name)
    return normalise(ALIASES.get(folded, name))


def _of(text: str) -> tuple[int, int]:
    match = _OF.match(text or "")
    return (int(match.group(1)), int(match.group(2))) if match else (0, 0)


def _seconds(text: str) -> int:
    text = (text or "").strip()
    if ":" not in text:
        return 0
    minutes, seconds = text.split(":", 1)
    try:
        return int(minutes) * 60 + int(seconds)
    except ValueError:
        return 0


def _int(text: str) -> int:
    try:
        return int(float(text))
    except (TypeError, ValueError):
        return 0


def _round_minutes(time_format: str) -> list[int]:
    match = _ROUND_LENGTHS.search(time_format or "")
    if not match:
        return [5, 5, 5]
    return [int(part) for part in match.group(1).split("-") if part]


def _inches(text: str) -> float | None:
    text = (text or "").strip()
    feet = re.match(r"^(\d+)'\s*(\d+)?\"?$", text)
    if feet:
        return int(feet.group(1)) * 12 + int(feet.group(2) or 0)
    plain = re.match(r"^(\d+)\"$", text)
    return float(plain.group(1)) if plain else None


def _date(text: str, fmt: str) -> date | None:
    try:
        return datetime.strptime((text or "").strip(), fmt).date()
    except ValueError:
        return None


def method_class(method: str) -> str:
    text = (method or "").lower()
    if "decision" in text:
        return "dec"
    if "submission" in text:
        return "sub"
    if "ko" in text:
        return "ko"
    return "other"


# -- one round, one fight ----------------------------------------------------


@dataclass(slots=True)
class Side:
    """One fighter's numbers for one round (or, summed, for a fight)."""

    kd: int = 0
    sig: int = 0
    sig_att: int = 0
    total: int = 0
    td: int = 0
    td_att: int = 0
    sub_att: int = 0
    ctrl: int = 0
    head: int = 0
    body: int = 0
    leg: int = 0
    distance: int = 0
    clinch: int = 0
    ground: int = 0

    def add(self, other: Side) -> None:
        for name in self.__slots__:
            setattr(self, name, getattr(self, name) + getattr(other, name))

    @classmethod
    def from_row(cls, row: dict[str, str]) -> Side:
        sig, sig_att = _of(row.get("SIG.STR.", ""))
        total, _ = _of(row.get("TOTAL STR.", ""))
        td, td_att = _of(row.get("TD", ""))
        return cls(
            kd=_int(row.get("KD", "")),
            sig=sig,
            sig_att=sig_att,
            total=total,
            td=td,
            td_att=td_att,
            sub_att=_int(row.get("SUB.ATT", "")),
            ctrl=_seconds(row.get("CTRL", "")),
            head=_of(row.get("HEAD", ""))[0],
            body=_of(row.get("BODY", ""))[0],
            leg=_of(row.get("LEG", ""))[0],
            distance=_of(row.get("DISTANCE", ""))[0],
            clinch=_of(row.get("CLINCH", ""))[0],
            ground=_of(row.get("GROUND", ""))[0],
        )


@dataclass(slots=True)
class Round:
    number: int
    seconds: int
    """How long the round actually ran: the full length unless the fight ended in it."""
    me: Side
    them: Side


@dataclass(slots=True)
class Fight:
    """One fight from one fighter's side."""

    on: date | None
    event: str
    opponent: str
    result: str
    """W, L, D or NC."""
    method: str
    method_class: str
    end_round: int
    end_time: str
    scheduled_rounds: int
    weight_class: str
    details: str
    rounds: list[Round] = field(default_factory=list)

    @property
    def title_fight(self) -> bool:
        return "title" in self.weight_class.lower()

    @property
    def finished(self) -> bool:
        return self.method_class in ("ko", "sub")

    @property
    def seconds(self) -> int:
        return sum(r.seconds for r in self.rounds)

    def totals(self) -> tuple[Side, Side]:
        me, them = Side(), Side()
        for r in self.rounds:
            me.add(r.me)
            them.add(r.them)
        return me, them


@dataclass(slots=True)
class Profile:
    name: str
    height: float | None = None
    reach: float | None = None
    stance: str | None = None
    dob: date | None = None
    weight: str | None = None


@dataclass(slots=True)
class Rates:
    """Career totals for one fighter, the input to the roster percentiles."""

    seconds: int = 0
    fights: int = 0
    last: date | None = None
    me: Side = field(default_factory=Side)
    them: Side = field(default_factory=Side)


@dataclass(slots=True)
class Records:
    """The two fighters' full histories, plus everyone's career totals."""

    fights: dict[str, list[Fight]]
    """Keyed by fighter key, oldest first."""
    profiles: dict[str, Profile]
    rates: dict[str, Rates]
    """Every fighter in the data, for percentiles and opponent styles."""
    newest_event: date | None
    pro: dict[str, list[dict]] = field(default_factory=dict)
    """Every professional fight ESPN lists, newest first: result, opponent, event, date.

    No round stats, but the whole career rather than the UFC part, and it runs
    past the end of the ufcstats data when that falls behind."""


    def as_of(self, cutoff: date) -> Records:
        """Everything as it stood the day before ``cutoff``: no fight on or after it.

        What the backtest asks each past fight with, so that nothing the
        arguments use could have known the result."""
        fights = {k: [f for f in fs if f.on and f.on < cutoff] for k, fs in self.fights.items()}
        rates: dict[str, Rates] = {}
        for k, history in fights.items():
            rate = Rates()
            for f in history:
                if not f.rounds:
                    continue
                rate.fights += 1
                rate.seconds += f.seconds
                rate.last = f.on if rate.last is None or f.on > rate.last else rate.last
                for r in f.rounds:
                    rate.me.add(r.me)
                    rate.them.add(r.them)
            if rate.fights:
                rates[k] = rate
        return Records(fights=fights, profiles=self.profiles, rates=rates, newest_event=cutoff, pro={})


def _espn(directory: Path, wanted: set[str]) -> dict[str, list[dict]]:
    path = directory / ESPN_CAREERS
    if not path.exists():
        return {}
    with path.open(encoding="utf-8") as handle:
        careers = json.load(handle)
    out = {}
    for name, career in careers.items():
        if career and key(name) in wanted:
            fights = [f for f in career.get("fights") or [] if f and f.get("result") in ("W", "L", "D")]
            fights.sort(key=lambda f: f.get("on") or "", reverse=True)
            out[key(name)] = fights
    return out


# -- reading -----------------------------------------------------------------


def _read(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8") as handle:
        return [{k.strip(): (v or "").strip() for k, v in row.items() if k} for row in csv.DictReader(handle)]


def load(directory: Path, names: list[str], *, everyone: bool = False) -> Records:
    """Read the fights of ``names`` in full, and career totals for everyone.

    ``everyone`` keeps every fighter's fights in full, for the backtest; the bot
    never asks for it.

    Everything that does not depend on who was asked about -- the cards, the
    results, every fighter's career totals and profile -- is read once per
    version of the files and kept (a few megabytes). A request then reads only
    the two fighters' rows from the round-by-round file, skipping the rest of it
    without parsing, which is most of what a request used to spend its second
    on. Holding every fight in full instead would cost about 75 MB for good."""
    wanted = {key(n) for n in names}
    if everyone:
        base = _read_base(directory)
        by_bout = _read_rounds(directory, None)
        fights, _ = _build(base.bouts, by_bout, wanted, everyone=True)
        profiles = base.profiles
    else:
        base = _cached_base(directory)
        mine = {
            bout_key: info
            for bout_key, info in base.bouts.items()
            if key(info["a"]) in wanted or key(info["b"]) in wanted
        }
        fights, _ = _build(mine, _read_rounds(directory, set(mine)), wanted, everyone=False)
        profiles = {k: v for k, v in base.profiles.items() if k in wanted}
    return Records(
        fights=fights, profiles=profiles, rates=base.rates, newest_event=base.newest, pro=_espn(directory, wanted)
    )


@dataclass(slots=True)
class _Base:
    """What a breakdown needs that is the same whoever it is about."""

    bouts: dict[tuple[str, str], dict]
    rates: dict[str, Rates]
    profiles: dict[str, Profile]
    newest: date | None


_BASE_LOCK = threading.Lock()
_BASE: tuple[tuple, _Base] | None = None


def _signature(directory: Path) -> tuple:
    """Which version of the files is on disk: each one's size and modified time."""
    parts = []
    for name in (EVENTS, RESULTS, STATS, TOTT):
        stat = (directory / name).stat()
        parts.append((name, stat.st_size, stat.st_mtime_ns))
    return (str(directory.resolve()), *parts)


def _cached_base(directory: Path) -> _Base:
    """The shared part, read again only when the files have changed.

    Behind a lock because breakdowns run on worker threads, and two at once
    after a refresh would otherwise both read the whole dataset."""
    global _BASE
    with _BASE_LOCK:
        signature = _signature(directory)
        if _BASE is None or _BASE[0] != signature:
            _BASE = (signature, _read_base(directory))
        return _BASE[1]


def _read_base(directory: Path) -> _Base:
    dates: dict[str, date | None] = {}
    for row in _read(directory / EVENTS):
        dates[row["EVENT"]] = _date(row.get("DATE", ""), "%B %d, %Y")
    bouts = _read_bouts(directory, dates)
    _, rates = _build(bouts, _read_rounds(directory, None), set(), everyone=False)
    return _Base(
        bouts=bouts,
        rates=rates,
        profiles=_read_profiles(directory, None),
        newest=max((d for d in dates.values() if d), default=None),
    )


def _read_bouts(directory: Path, dates: dict[str, date | None]) -> dict[tuple[str, str], dict]:
    """(event, bout) -> fight facts from the results file, from fighter A's side.

    Deduplicated on the fight's own URL. Upstream has listed a whole card twice
    under two event names -- Noche UFC: Lopes vs. Silva in September 2025 is
    also filed as "UFC Fight Night: Lopes vs. Silva", a name with no event row
    -- and (event, bout) cannot see that. A breakdown that counts a fight
    twice says a man has "won twice" against someone he met once."""
    bouts: dict[tuple[str, str], dict] = {}
    seen: dict[str, tuple[str, str]] = {}
    previous_date: date | None = None
    for row in _read(directory / RESULTS):
        event, bout = row["EVENT"], row["BOUT"]
        sides = _BOUT_SPLIT.split(bout, maxsplit=1)
        if len(sides) != 2:
            continue
        on = dates.get(event) or previous_date
        previous_date = on
        url = row.get("URL", "")
        if url and url in seen:
            # Keep whichever copy is filed under a real event.
            if event in dates and seen[url][0] not in dates:
                bouts.pop(seen[url], None)
            else:
                continue
        if url:
            seen[url] = (event, bout)
        lengths = _round_minutes(row.get("TIME FORMAT", ""))
        end_round = max(1, _int(row.get("ROUND", "1")))
        bouts[(event, bout)] = {
            "on": on,
            "event": event,
            "a": sides[0].strip(),
            "b": sides[1].strip(),
            "outcome": row.get("OUTCOME", ""),
            "method": row.get("METHOD", ""),
            "end_round": end_round,
            "end_time": row.get("TIME", ""),
            "end_seconds": _seconds(row.get("TIME", "")),
            "lengths": lengths,
            "weight_class": row.get("WEIGHTCLASS", ""),
            "details": row.get("DETAILS", ""),
        }

    # Per-round rows, both corners of a round side by side.
    return bouts


def _read_rounds(
    directory: Path, only: set[tuple[str, str]] | None
) -> dict[tuple[str, str], dict[int, dict[str, Side]]]:
    """Round-by-round rows, by bout and round and fighter. ``only`` limits it to those bouts.

    A row outside ``only`` is passed over before it is turned into a dict,
    which is where the time goes: the file is tens of thousands of rows."""
    by_bout: dict[tuple[str, str], dict[int, dict[str, Side]]] = defaultdict(lambda: defaultdict(dict))
    with (directory / STATS).open(newline="", encoding="utf-8") as handle:
        reader = csv.reader(handle)
        header = [column.strip() for column in next(reader, [])]
        event_at, bout_at = header.index("EVENT"), header.index("BOUT")
        wanted = {(event.strip(), bout.strip()) for event, bout in only} if only is not None else None
        for values in reader:
            if wanted is not None and (
                len(values) <= max(event_at, bout_at)
                or (values[event_at].strip(), values[bout_at].strip()) not in wanted
            ):
                continue
            row = {k: (v or "").strip() for k, v in zip(header, values, strict=False) if k}
            match = _ROUND_NO.search(row.get("ROUND", ""))
            if not match:
                continue
            by_bout[(row["EVENT"], row["BOUT"])][int(match.group(1))][key(row["FIGHTER"])] = Side.from_row(row)
    return by_bout


def _build(
    bouts: dict[tuple[str, str], dict],
    by_bout: dict[tuple[str, str], dict[int, dict[str, Side]]],
    wanted: set[str],
    *,
    everyone: bool,
) -> tuple[dict[str, list[Fight]], dict[str, Rates]]:
    """Fights in full for ``wanted`` (or everyone), and career totals for whoever has rounds."""
    fights: dict[str, list[Fight]] = defaultdict(list) if everyone else {k: [] for k in wanted}
    rates: dict[str, Rates] = defaultdict(Rates)

    for (event, bout), info in bouts.items():
        ka, kb = key(info["a"]), key(info["b"])
        rounds = by_bout.get((event, bout), {})
        outcome = info["outcome"]
        result_a = {"W/L": "W", "L/W": "L", "D/D": "D"}.get(outcome, "NC")
        result_b = {"W": "L", "L": "W"}.get(result_a, result_a)

        built_a, built_b = [], []
        for number in sorted(rounds):
            corners = rounds[number]
            a, b = corners.get(ka), corners.get(kb)
            if a is None or b is None:
                continue
            length = info["lengths"][number - 1] * 60 if number <= len(info["lengths"]) else 300
            secs = info["end_seconds"] if number == info["end_round"] and info["end_seconds"] else length
            built_a.append(Round(number, secs, a, b))
            built_b.append(Round(number, secs, b, a))

        for me, them, result, built in ((ka, kb, result_a, built_a), (kb, ka, result_b, built_b)):
            if built:
                rate = rates[me]
                rate.fights += 1
                rate.seconds += sum(r.seconds for r in built)
                if info["on"] and (rate.last is None or info["on"] > rate.last):
                    rate.last = info["on"]
                for r in built:
                    rate.me.add(r.me)
                    rate.them.add(r.them)
            if everyone or me in wanted:
                fights[me].append(
                    Fight(
                        on=info["on"],
                        event=event,
                        opponent=info["b"] if me == ka else info["a"],
                        result=result,
                        method=info["method"],
                        method_class=method_class(info["method"]),
                        end_round=info["end_round"],
                        end_time=info["end_time"],
                        scheduled_rounds=len(info["lengths"]),
                        weight_class=info["weight_class"],
                        details=info["details"],
                        rounds=built,
                    )
                )

    for history in fights.values():
        history.sort(key=lambda f: f.on or date.min)
    return dict(fights), dict(rates)


def _read_profiles(directory: Path, wanted: set[str] | None) -> dict[str, Profile]:
    profiles: dict[str, Profile] = {}
    for row in _read(directory / TOTT):
        k = key(row.get("FIGHTER", ""))
        if wanted is not None and k not in wanted:
            continue
        candidate = Profile(
            name=row["FIGHTER"],
            height=_inches(row.get("HEIGHT", "")),
            reach=_inches(row.get("REACH", "")),
            stance=row.get("STANCE") or None,
            dob=_date(row.get("DOB", ""), "%b %d, %Y"),
            weight=row.get("WEIGHT") or None,
        )
        # Two pages under one name happen (a namesake from the 90s); keep the
        # one with more filled in.
        held = profiles.get(k)
        filled = sum(x is not None for x in (candidate.height, candidate.reach, candidate.stance, candidate.dob))
        if held is None or filled > sum(x is not None for x in (held.height, held.reach, held.stance, held.dob)):
            profiles[k] = candidate

    return profiles
