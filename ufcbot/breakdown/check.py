"""Checking a breakdown against the outline it came from.

Every sentence of a breakdown is built from the outline, so the text should
contain no number the outline lacks, no number beside the wrong fight, and
every argument the outline makes. This checks that mechanically, as a guard
against a bug in the layout. (It was first written to catch a language model
inventing "a five-fight winning streak", back when one wrote the prose.)
"""

from __future__ import annotations

import re

_NUMBER = re.compile(
    r"\d+:\d{2}"  # control time 20:49
    r"|\d+(?:\.\d+)?%"  # 47%
    r"|\d+(?:\.\d+)?"  # 4.68, 2026, 13
)

_WORDS = {
    "zero": "0", "one": "1", "two": "2", "three": "3", "four": "4", "five": "5", "six": "6",
    "seven": "7", "eight": "8", "nine": "9", "ten": "10", "eleven": "11", "twelve": "12",
}

ALWAYS = {str(n) for n in range(0, 6)} | {"15", "25"}
"""Round numbers, round counts, "per 15 minutes" and "25 minutes": every
breakdown says these and none of them can be wrong in an interesting way."""


def numbers(text: str) -> list[str]:
    return [m.group(0) for m in _NUMBER.finditer(text)]


def _forms(token: str) -> set[str]:
    bare = token.rstrip("%")
    forms = {token, bare}
    if "." in bare:
        forms.add(bare.rstrip("0").rstrip("."))
    return forms


def unsupported(text: str, source: str) -> list[str]:
    """Numbers in ``text`` that ``source`` never states, in order, without repeats."""
    allowed: set[str] = set(ALWAYS)
    for token in numbers(source):
        allowed |= _forms(token)
    # "20:49" in the source also licenses "20 minutes and 49 seconds".
    for token in numbers(source):
        if ":" in token:
            minutes, seconds = token.split(":")
            allowed |= {str(int(minutes)), str(int(seconds))}
    for word, digit in _WORDS.items():
        if re.search(rf"\b{word}\b", source, re.I):
            allowed.add(digit)

    out: list[str] = []
    for token in numbers(text):
        if not (_forms(token) & allowed) and token not in out:
            out.append(token)
    return out


# -- the full audit, run when a saved breakdown is asked for again -----------------

_SENTENCE = re.compile(r"(?<![\s(]vs)(?<![\s(]Mr)(?<=[.!?])\s+")
_YEAR = re.compile(r"^(19|20)\d\d$")
_STREAK = re.compile(r"\b(\d+|one|two|three|four|five|six|seven|eight|nine|ten)[- ]fight (winning|losing|win|unbeaten) streak", re.I)
SCRIPT_PHRASES = (
    "let's", "let us", "you guys", "folks", "subscribe", "comments below", "in my opinion",
    "here's the thing", "make no mistake", "buckle up", "!", "?",
)
"""Spoken-video habits. A written analysis has no use for any of them."""

LABELS = ("**Overview**", "**Case for", "**How", "**Projection**")


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENTENCE.split(text.replace("\n", " ")) if s.strip()]


def misattributed(text: str, evidence: list[str], names: list[str], fighters: tuple[str, str]) -> list[str]:
    """Numbers set beside an opponent they do not belong to.

    "Against Volkanovski he was outlanded 6-23" passes the number check -- 6 and
    23 are both in the outline -- and is still wrong, because the outline puts
    6-23 in the Garcia fight. So: in a sentence naming an opponent, every number
    the outline knows must appear in some outline line that names that opponent.
    """
    out = []
    # Opponents are usually called by surname alone after the first mention.
    def aliases(name: str) -> set[str]:
        last = name.split()[-1].lower() if name.split() else ""
        return {name.lower()} | ({last} if len(last) >= 4 else set())

    fighter_aliases = set().union(*(aliases(f) for f in fighters))
    others = [n for n in names if n not in fighters and not (aliases(n) & fighter_aliases)]
    for sentence in _sentences(text):
        lowered = sentence.lower()
        named = [n for n in others if any(re.search(rf"\b{re.escape(a)}\b", lowered) for a in aliases(n))]
        if not named:
            continue
        for token in numbers(sentence):
            if token in ALWAYS or len(token.rstrip("%")) < 2:
                continue
            homes = [line for line in evidence if _forms(token) & {f for t in numbers(line) for f in _forms(t)}]
            # Only a number that belongs to some other named fight is misplaced;
            # an age or a career rate belongs to no fight and can sit anywhere.
            fights = [line for line in homes if any(a in line.lower() for n in others for a in aliases(n))]
            if fights and len(fights) == len(homes) and not any(
                a in line.lower() for line in fights for n in named for a in aliases(n)
            ):
                out.append(f'"{token}" is set beside {", ".join(named)}, but that number belongs to a different fight: {sentence[:160]}')
    return out


def holes(text: str, arguments: list) -> list:
    """Arguments the outline makes that the text barely uses.

    An argument counts as made when at least a third of the distinctive
    numbers in its evidence appear in the text. Years are not distinctive, and
    an argument with nothing distinctive cannot be checked this way."""
    found = set()
    for token in numbers(text):
        found |= _forms(token)
    missing = []
    for arg in arguments:
        wanted = {
            t for e in arg.evidence for t in numbers(e)
            if t not in ALWAYS and len(t.rstrip("%")) >= 2 and not _YEAR.match(t)
        }
        if not wanted:
            continue
        used = sum(1 for t in wanted if _forms(t) & found)
        if used * 3 < len(wanted):
            missing.append(arg)
    return missing


def audit(text: str, outline_text: str, plan, names: list[str]) -> list[str]:
    """Everything wrong with a breakdown that can be found without reading it like a person."""
    issues = []
    for token in unsupported(text, outline_text):
        where = next((s for s in _sentences(text) if token in numbers(s)), "")
        issues.append(f'"{token}" is not in the outline. Remove or correct it in: {where[:200]}')
    evidence = [e for a in plan.for_pick + plan.for_other for e in a.evidence]
    if plan.path and plan.path.support:
        evidence += plan.path.support.evidence
    issues += misattributed(text, evidence, names, (plan.pick_side.name, plan.other.name))
    for match in _STREAK.finditer(text):
        if match.group(0).lower() not in outline_text.lower():
            issues.append(f'"{match.group(0)}" is a streak the outline never states. Remove it.')
    if f"Pick: {plan.pick}" not in text:
        issues.append(f'The text must end with the line "Pick: {plan.pick}".')
    for arg in holes(text, plan.for_pick):
        issues.append(f'Hole: the case for {plan.pick_side.name} leaves out or barely uses "{arg.claim}". Make it, with its evidence.')
    for arg in holes(text, plan.for_other[:2]):
        issues.append(f'Hole: the case for {plan.other.name} leaves out "{arg.claim}". State it fairly.')
    lowered = text.lower()
    for phrase in SCRIPT_PHRASES:
        if phrase in lowered:
            issues.append(f'Reads like a script ("{phrase}"). Rewrite as measured written analysis.')
    for label in LABELS:
        if label not in text:
            issues.append(f"Missing the {label.strip('*')} section.")
    return issues
