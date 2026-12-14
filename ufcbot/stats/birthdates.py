"""Dates of birth the boards can trust, and corrections to the ones they cannot.

The boards' past-prime rule turns on age, and the age comes from ufcstats'
tale of the tape. Two things can make it wrong. A typo upstream, and a name
clash: ufcstats lists two Jean Silvas, one born in 1977 and one in 1996, and the
tape is matched to a career by name. The dataset keeps the entry with the most
detail, which happened to be the right one, but nothing guarantees that.

So a date that would make a fighter implausibly old or young at their UFC debut
is dropped rather than believed, and a fighter with no date is never taken off
a board for age. Nobody active in December 2026 tripped it: the oldest active
debut is Max Gimenis at 42, which is real.

And ``birthdates.json`` in the data directory corrects one by hand::

    [
      {"fighter": "Jean Silva", "born": "1996-12-27", "source": "https://..."},
      {"fighter": "Someone Else", "born": null, "source": "date upstream is wrong"}
    ]

``born`` of null says the date is wrong and there is no better one, which leaves
the fighter with none. ``source`` is where the correction came from, so a later
reader can check it.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import date
from pathlib import Path

log = logging.getLogger(__name__)

BIRTHDATES_FILE = "birthdates.json"

# Ages at a UFC debut outside which a date of birth is a mistake. The youngest
# on record is 18 (Raul Rosas Jr., Dan Lauzon). Since 1995 nobody has debuted
# past 43 (Renzo Gracie); the 1977 Jean Silva's date on the 1996 one's career
# would read 46. Ron van Clief, 51 at UFC 4 in 1994, is the one real debut past
# this, retired thirty years and on no board.
YOUNGEST_DEBUT = 17
OLDEST_DEBUT = 45


def age_on(born: date, on: date) -> int:
    """Whole years old on a date."""
    return on.year - born.year - ((on.month, on.day) < (born.month, born.day))


def plausible(born: date | None, first_fight: date | None) -> bool:
    """Whether a date of birth could be right for someone who debuted when this one did."""
    if born is None:
        return False
    if first_fight is None:
        return True
    return YOUNGEST_DEBUT <= age_on(born, first_fight) <= OLDEST_DEBUT


@dataclass(frozen=True, slots=True)
class BirthDate:
    """One hand-kept correction."""

    fighter: str
    born: date | None
    source: str = ""


def load(data_dir: Path) -> list[BirthDate]:
    """Read the corrections, or an empty list where there are none.

    A malformed file or entry is logged and skipped rather than raised: a typo
    in a file of exceptions should cost that correction, not the bot.
    """
    path = Path(data_dir) / BIRTHDATES_FILE
    if not path.exists():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        log.warning("Could not read %s (%r); the dates upstream stand", path.name, exc)
        return []
    entries = []
    for entry in raw if isinstance(raw, list) else []:
        try:
            born = entry["born"]
            entries.append(
                BirthDate(
                    fighter=str(entry["fighter"]),
                    born=None if born is None else date.fromisoformat(str(born)),
                    source=str(entry.get("source", "")),
                )
            )
        except (KeyError, TypeError, ValueError) as exc:
            log.warning("Skipping a birth date entry in %s (%r)", path.name, exc)
    return entries


def apply(ledgers: dict, entries: list[BirthDate], *, resolve) -> list[str]:
    """Lay the corrections over the ledgers. Returns complaints worth logging.

    ``resolve`` turns a written name into a dataset key, so the file can be
    written in English."""
    complaints = []
    for entry in entries:
        key = resolve(entry.fighter)
        ledger = ledgers.get(key) if key else None
        if ledger is None:
            complaints.append(f"{entry.fighter!r} is not a fighter in the data; entry ignored")
            continue
        ledger.born = entry.born
    return complaints
