"""The breakdown's fact sheet: what it reads out of the CSVs, and what it says.

The writer can only be as right as the sheet it is handed, and a small model
repeats a wrong number with total conviction. So the sheet is checked here,
against cards written by hand: a fight counted twice, a knockout won from behind,
a man moving up a division, each is a sentence a reader would quote back.
"""

from __future__ import annotations

import csv
from datetime import date

from ufcbot.breakdown import dossier, record

STATS_HEADER = [
    "EVENT", "BOUT", "ROUND", "FIGHTER", "KD", "SIG.STR.", "SIG.STR. %", "TOTAL STR.", "TD", "TD %",
    "SUB.ATT", "REV.", "CTRL", "HEAD", "BODY", "LEG", "DISTANCE", "CLINCH", "GROUND",
]


def write(path, header, rows):
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(header)
        writer.writerows(rows)


def stat(event, bout, rnd, fighter, sig, att, *, td="0 of 0", ctrl="0:00", kd=0):
    return [
        event, bout, f"Round {rnd}", fighter, kd, f"{sig} of {att}", "", f"{sig} of {att}", td, "",
        0, 0, ctrl, f"{sig} of {att}", "0 of 0", "0 of 0", f"{sig} of {att}", "0 of 0", "0 of 0",
    ]


def card(tmp_path, *, duplicate=False):
    """Two fighters, three fights, one of them a comeback knockout."""
    write(
        tmp_path / record.EVENTS,
        ["EVENT", "URL", "DATE", "LOCATION"],
        [
            ["UFC 300", "u", "June 01, 2026", "x"],
            ["UFC 290", "u", "January 10, 2026", "x"],
            ["UFC 280", "u", "June 01, 2025", "x"],
        ],
    )
    results = [
        # Ann is losing 5-25 after a round, then knocks Cat out in the second.
        ["UFC 300", "Ann Able vs. Cat Cole", "W/L", "Featherweight Bout", "KO/TKO", "2", "1:00",
         "3 Rnd (5-5-5)", "Ref", "Punch to Head At Distance", "http://f/3"],
        ["UFC 290", "Ann Able vs. Bea Best", "L/W", "Featherweight Bout", "Decision - Unanimous", "3", "5:00",
         "3 Rnd (5-5-5)", "Ref", "", "http://f/2"],
        ["UFC 280", "Bea Best vs. Cat Cole", "W/L", "Lightweight Bout", "Submission", "1", "3:00",
         "3 Rnd (5-5-5)", "Ref", "Rear Naked Choke", "http://f/1"],
    ]
    if duplicate:
        # Upstream filing the same fight a second time under a name with no event row.
        results.append(
            ["UFC Fight Night: Renamed", "Ann Able vs. Bea Best", "L/W", "Featherweight Bout",
             "Decision - Unanimous", "3", "5:00", "3 Rnd (5-5-5)", "Ref", "", "http://f/2"]
        )
    write(
        tmp_path / record.RESULTS,
        ["EVENT", "BOUT", "OUTCOME", "WEIGHTCLASS", "METHOD", "ROUND", "TIME", "TIME FORMAT", "REFEREE", "DETAILS", "URL"],
        results,
    )
    stats = [
        stat("UFC 300", "Ann Able vs. Cat Cole", 1, "Ann Able", 5, 20),
        stat("UFC 300", "Ann Able vs. Cat Cole", 1, "Cat Cole", 25, 40),
        stat("UFC 300", "Ann Able vs. Cat Cole", 2, "Ann Able", 3, 4, kd=1),
        stat("UFC 300", "Ann Able vs. Cat Cole", 2, "Cat Cole", 2, 6),
    ]
    for rnd in (1, 2, 3):
        stats.append(stat("UFC 290", "Ann Able vs. Bea Best", rnd, "Ann Able", 10, 30))
        stats.append(stat("UFC 290", "Ann Able vs. Bea Best", rnd, "Bea Best", 12, 25, td="2 of 3", ctrl="2:30"))
    stats.append(stat("UFC 280", "Bea Best vs. Cat Cole", 1, "Bea Best", 4, 9, td="1 of 1", ctrl="2:00"))
    stats.append(stat("UFC 280", "Bea Best vs. Cat Cole", 1, "Cat Cole", 1, 3))
    if duplicate:
        for rnd in (1, 2, 3):
            stats.append(stat("UFC Fight Night: Renamed", "Ann Able vs. Bea Best", rnd, "Ann Able", 10, 30))
            stats.append(stat("UFC Fight Night: Renamed", "Ann Able vs. Bea Best", rnd, "Bea Best", 12, 25))
    write(tmp_path / record.STATS, STATS_HEADER, stats)
    write(
        tmp_path / record.TOTT,
        ["FIGHTER", "HEIGHT", "WEIGHT", "REACH", "STANCE", "DOB", "URL"],
        [
            ["Ann Able", "5' 7\"", "145 lbs.", "70\"", "Orthodox", "Jan 01, 1990", "u"],
            ["Bea Best", "5' 5\"", "155 lbs.", "66\"", "Southpaw", "Jan 01, 1996", "u"],
        ],
    )


def test_reads_both_sides_of_every_round(tmp_path):
    card(tmp_path)
    records = record.load(tmp_path, ["Ann Able", "Bea Best"])

    ann = records.fights["ann able"]
    assert [f.result for f in ann] == ["L", "W"]
    ko = ann[-1]
    assert ko.opponent == "Cat Cole"
    assert [(r.me.sig, r.them.sig) for r in ko.rounds] == [(5, 25), (3, 2)]
    # The last round ran 1:00, not five minutes, or every per-minute rate is wrong.
    assert [r.seconds for r in ko.rounds] == [300, 60]


def test_a_fight_filed_twice_upstream_counts_once(tmp_path):
    card(tmp_path, duplicate=True)
    records = record.load(tmp_path, ["Ann Able", "Bea Best"])

    assert [f.opponent for f in records.fights["ann able"]] == ["Bea Best", "Cat Cole"]
    assert records.rates["bea best"].fights == 2


def test_says_who_was_winning_before_the_finish(tmp_path):
    card(tmp_path)
    records = record.load(tmp_path, ["Ann Able", "Bea Best"])

    line = dossier.describe_fight(records.fights["ann able"][-1], "Ann Able")
    assert "Before the finishing round it was 5-25 on strikes" in line
    assert "Ann Able was being outlanded until the finish." in line


def test_a_narrow_deficit_is_not_called_being_outlanded(tmp_path):
    card(tmp_path)
    records = record.load(tmp_path, ["Ann Able", "Bea Best"])
    fight = records.fights["ann able"][-1]
    fight.rounds[0].me.sig, fight.rounds[0].them.sig = 3, 4

    assert "outlanded" not in dossier.describe_fight(fight, "Ann Able")


def test_flags_a_move_up_in_weight_and_the_physical_gaps(tmp_path):
    card(tmp_path)
    records = record.load(tmp_path, ["Ann Able", "Bea Best"])
    matchup = dossier.build(
        "Ann Able", "Bea Best", records, scheduled_rounds=5, division="lightweight", today=date(2026, 12, 1)
    )

    sheet = dossier.render(matchup)
    assert "this is Ann Able's first UFC fight at lightweight; before now: featherweight" in sheet
    assert "Reach: Ann Able has 4 inches on Bea Best." in sheet
    assert "Ann Able is 6 years older" in sheet
    assert "They have met before:" in sheet
    assert "Common opponent Cat Cole" in sheet


def test_a_debutant_gets_a_sheet_rather_than_an_error(tmp_path):
    card(tmp_path)
    records = record.load(tmp_path, ["Ann Able", "Dee Debut"])
    matchup = dossier.build("Ann Able", "Dee Debut", records, today=date(2026, 12, 1))

    assert "No UFC fights in the data" in dossier.render(matchup)


def test_division_names_do_not_swallow_each_other():
    assert dossier.division_of("Light Heavyweight Bout") == "light heavyweight"
    assert dossier.division_of("UFC Heavyweight Title Bout") == "heavyweight"
    assert dossier.division_of("Women's Flyweight Bout") == "women's flyweight"
    assert dossier.division_of("Catch Weight Bout") is None


# -- posting it ----------------------------------------------------------------

from datetime import UTC, datetime, timedelta  # noqa: E402

from ufcbot.breakdown.service import Breakdown, BreakdownService  # noqa: E402
from ufcbot.embeds.breakdown import MESSAGE, PAGE, breakdown_embeds, pages  # noqa: E402


def test_pages_break_between_paragraphs_and_lose_nothing():
    paragraphs = [f"Paragraph {i}. " + "word " * 150 for i in range(12)]
    text = "\n\n".join(paragraphs)

    split = pages(text)
    assert len(split) > 1
    assert all(len(page) <= PAGE for page in split)
    assert "\n\n".join(split) == "\n\n".join(p.strip() for p in paragraphs)


def test_one_enormous_paragraph_is_cut_at_sentences():
    text = "This is a sentence that goes on. " * 300

    split = pages(text)
    assert all(len(page) <= PAGE for page in split)
    assert all(page.endswith(".") for page in split)


def test_a_long_breakdown_spreads_over_messages_that_discord_accepts():
    result = Breakdown("Ann Able", "Bea Best", "\n\n".join("x " * 900 for _ in range(6)), datetime.now(UTC), 1.0)

    messages = breakdown_embeds(result)
    assert len(messages) > 1
    for embeds in messages:
        assert sum(len(e) for e in embeds) <= MESSAGE
        assert len(embeds) <= 10
    assert messages[0][0].title == "🧠 Ann Able vs Bea Best"
    assert messages[-1][-1].footer.text.startswith("Built ")
    assert "betting" not in messages[-1][-1].footer.text


async def test_a_breakdown_is_built_fresh_and_nothing_is_saved(tmp_path):
    card(tmp_path)
    service = BreakdownService(tmp_path)

    first = await service.breakdown("Ann Able", "Bea Best")
    again = await service.breakdown("Ann Able", "Dee Debut")
    third = await service.breakdown("Ann Able", "Dee Debut")

    assert again.text == third.text and again.fought_on is None
    assert again.data_through == "2026-06-01"
    assert first.fought_on == "2026-01-10"  # they have fought: the one from before, with the result
    assert not (tmp_path / "breakdowns").exists()


# -- the outline and the check -----------------------------------------------------

from ufcbot.breakdown import check, outline  # noqa: E402


def test_the_check_catches_a_number_the_outline_never_gave():
    source = "He absorbs 4.68 a minute, defends 74% of takedowns and had 20:49 of control. Last five: W-L-W-L-W."
    text = (
        "He takes 4.68 a minute and defends 74 percent of takedowns. He had 20 minutes and 49 seconds on top, "
        "and he is on a 7-fight winning streak with 83% defence."
    )

    assert check.unsupported(text, source) == ["7", "83%"]


def test_round_numbers_and_per_15_are_always_allowed():
    assert check.unsupported("In round 3 of 5 he averaged it per 15 minutes over 25 minutes.", "nothing") == []


def test_the_outline_defends_its_pick_and_ends_on_it(tmp_path):
    card(tmp_path)
    records = record.load(tmp_path, ["Ann Able", "Bea Best"])
    matchup = dossier.build("Ann Able", "Bea Best", records, scheduled_rounds=3, today=date(2026, 12, 1))

    plan = outline.build(matchup, records)
    text = outline.render(plan)

    assert plan.pick_side.name in ("Ann Able", "Bea Best")
    assert text.rstrip().endswith(f"FINAL LINE: Pick: {plan.pick}")
    assert "PROJECTION:" in text
    # Every argument for the pick is for the pick.
    assert all(a.side is plan.pick_side for a in plan.for_pick)
    assert all(a.side is plan.other for a in plan.for_other)


def test_a_wrestler_gets_the_grappling_argument(tmp_path):
    card(tmp_path)
    records = record.load(tmp_path, ["Ann Able", "Bea Best"])
    matchup = dossier.build("Ann Able", "Bea Best", records, today=date(2026, 12, 1))

    plan = outline.build(matchup, records)
    kinds = {a.kind: a.side.name for a in plan.for_pick + plan.for_other}
    assert kinds.get("grappling") == "Bea Best"


# -- women's fights ----------------------------------------------------------------


def test_a_womens_fight_is_written_about_as_women(tmp_path):
    import re

    card(tmp_path)
    records = record.load(tmp_path, ["Ann Able", "Bea Best"])
    matchup = dossier.build(
        "Ann Able", "Bea Best", records, scheduled_rounds=5, division="women's strawweight", today=date(2026, 12, 1)
    )
    text = outline.render(outline.build(matchup, records)) + dossier.render(matchup)

    assert not re.search(r"\b(he|his|him|himself)\b", text, re.I)


# -- the audit ---------------------------------------------------------------------


def test_a_number_beside_the_wrong_opponent_is_caught():
    evidence = [
        "Against Rodrigo Garcia (Jan 2024), Max Mann was outstruck 23 to 6 over rounds 4-5.",
        "Against Ilia Volk (Feb 2025), Max Mann landed 41 significant strikes.",
    ]
    names = ["Max Mann", "Sam Side", "Rodrigo Garcia", "Ilia Volk"]

    wrong = check.misattributed("Against Volk he was outstruck 23 to 6 late.", evidence, names, ("Max Mann", "Sam Side"))
    right = check.misattributed("Against Garcia he was outstruck 23 to 6 late.", evidence, names, ("Max Mann", "Sam Side"))

    assert wrong and "Ilia Volk" in wrong[0]
    assert right == []


def test_an_argument_the_text_leaves_out_is_a_hole():
    made = outline.Argument(None, 0.5, "Made.", ["He lands 61% at 5.43 a minute."])
    skipped = outline.Argument(None, 0.5, "Skipped.", ["He averages 3.12 takedowns with 47% accuracy."])

    holes = check.holes("He lands 61% of his strikes, 5.43 a minute.", [made, skipped])

    assert holes == [skipped]


def test_script_habits_are_flagged():
    class Plan:
        for_pick = for_other = []
        path = None
        pick = "Ann Able by decision"
        pick_side = other = type("F", (), {"name": "Ann Able"})()

    issues = check.audit("Let's get into it! Who wins?\nPick: Ann Able by decision", "", Plan, [])

    assert any("let's" in i for i in issues) and any('"!"' in i for i in issues)


def test_the_footer_says_what_data_it_was_built_from():
    from ufcbot.embeds.breakdown import status_line

    now = datetime(2026, 12, 1, tzinfo=UTC)
    assert status_line(Breakdown("A", "B", "t", now, 1.0, data_through="2026-11-29")) == "Built from data through 2026-11-29"
    after = Breakdown("A", "B", "t", now, 1.0, fought_on="2026-11-14", model_pick_kept=True)
    assert status_line(after) == "As it stood the day before the fight on Nov 14, with the result added"
    after.model_pick_kept = False
    assert "the arguments made the pick" in status_line(after)


def test_a_rematch_reports_the_first_fight_as_such(tmp_path):
    card(tmp_path)
    records = record.load(tmp_path, ["Ann Able", "Bea Best"])
    matchup = dossier.build("Ann Able", "Bea Best", records, today=date(2026, 12, 1))

    plan = outline.build(matchup, records)
    text = outline.render(plan)

    assert plan.meetings and plan.meetings[0].startswith("Bea Best beat Ann Able by decision (Jan 2026).")
    assert "Takedowns: Ann Able 0 of 0, Bea Best 6 of 9." in plan.meetings[0]
    assert "PREVIOUS MEETINGS:" in text
    # Losing to Bea is not "losing to someone with Bea's profile".
    assert "share Bea Best's profile" not in text
    assert not any("Against Bea Best" in e for a in plan.for_pick + plan.for_other for e in a.evidence)


def test_claims_carry_their_numbers_not_verdicts(tmp_path):
    card(tmp_path)
    records = record.load(tmp_path, ["Ann Able", "Bea Best"])
    matchup = dossier.build("Ann Able", "Bea Best", records, today=date(2026, 12, 1))

    claims = [a.claim for a in outline.arguments(matchup, records)]

    for verdict in ("biggest gap", "should be able", "most active", "a lot of damage", "favour"):
        assert not any(verdict in c for c in claims), verdict
    grappling = next(a for a in outline.arguments(matchup, records) if a.kind == "grappling")
    assert "takedowns per 15 minutes" in grappling.claim


# -- the text: every sentence written by the code ---------------------------------

from ufcbot.breakdown import compose  # noqa: E402


def _plan(tmp_path, **kwargs):
    card(tmp_path)
    records = record.load(tmp_path, ["Ann Able", "Bea Best"])
    matchup = dossier.build("Ann Able", "Bea Best", records, today=date(2026, 12, 1), **kwargs)
    return outline.build(matchup, records), records


def test_every_argument_says_what_it_means_and_how_often_that_wins(tmp_path):
    plan, _ = _plan(tmp_path)

    for arg in plan.for_pick + plan.for_other:
        assert arg.meaning and "Since 2023, UFC fighters with this kind of edge have won" in arg.meaning


def test_every_kind_of_argument_has_a_meaning_and_a_record():
    kinds = {fn.__name__ for fn in outline.ARGUMENTS}
    named = {"hittable": "damage absorbed", "blueprint": "precedent", "leg_kicks": "leg kicks", "late_rounds": "late rounds"}
    for kind in (named.get(k, k) for k in kinds):
        assert kind in outline.MEANINGS, kind
        assert kind in outline.KIND_RECORD, kind


def test_the_breakdown_passes_its_own_audit(tmp_path):
    plan, records = _plan(tmp_path)
    text = compose.write(plan, scheduled_rounds=3, division=None).text
    names = sorted({f.opponent for fights in records.fights.values() for f in fights} | {"Ann Able", "Bea Best"})

    assert check.audit(text, outline.render(plan), plan, names) == []
    for arg in plan.for_pick + plan.for_other:
        for line in arg.evidence[:3]:
            assert line in text
    assert text.endswith(f"Pick: {plan.pick}")


def test_the_same_data_gives_the_same_breakdown(tmp_path):
    plan, _ = _plan(tmp_path)
    again, _ = _plan(tmp_path)

    assert compose.write(plan, scheduled_rounds=3, division=None).text == compose.write(again, scheduled_rounds=3, division=None).text


def test_a_womens_breakdown_says_she_throughout(tmp_path):
    import re

    plan, _ = _plan(tmp_path, scheduled_rounds=5, division="women's strawweight")
    text = compose.write(plan, scheduled_rounds=5, division="women's strawweight").text

    assert not re.search(r"\b(he|his|him|himself)\b", text, re.I)


def test_numbers_take_the_article_they_are_read_with():
    assert outline.article("8%") == "an 8%"
    assert outline.article("80-inch") == "an 80-inch"
    assert outline.article("18%") == "an 18%"
    assert outline.article("8:55") == "an 8:55"
    assert outline.article("70-inch") == "a 70-inch"
    assert outline.article("1%") == "a 1%"


# -- after the fight ----------------------------------------------------------------

from ufcbot.breakdown import result as aftermath  # noqa: E402


def rematch(tmp_path, *, outcome="W/L", method="KO/TKO", end_round="2", details="Punch to Head At Distance"):
    """Ann and Bea meet again in September 2026, Ann landing more in both rounds."""

    def append(path, rows):
        with path.open("a", newline="", encoding="utf-8") as handle:
            csv.writer(handle).writerows(rows)

    append(tmp_path / record.EVENTS, [["UFC 310", "u", "September 05, 2026", "x"]])
    append(tmp_path / record.RESULTS, [[
        "UFC 310", "Ann Able vs. Bea Best", outcome, "Featherweight Bout", method, end_round, "3:10",
        "3 Rnd (5-5-5)", "Ref", details, "http://f/4",
    ]])
    rows = []
    for rnd in range(1, int(end_round) + 1):
        rows.append(stat("UFC 310", "Ann Able vs. Bea Best", rnd, "Ann Able", 20, 40, kd=1 if rnd == 2 else 0))
        rows.append(stat("UFC 310", "Ann Able vs. Bea Best", rnd, "Bea Best", 9, 30, td="1 of 6", ctrl="0:40"))
    append(tmp_path / record.STATS, rows)


async def test_after_they_fight_the_breakdown_is_the_one_from_before_with_the_result(tmp_path):
    card(tmp_path)
    service = BreakdownService(tmp_path)
    rematch(tmp_path)
    after = await service.breakdown("Ann Able", "Bea Best")

    assert after.fought_on == "2026-09-05" and not after.model_pick_kept
    assert after.data_through == "2026-09-04"
    head, section = after.text.split("\n\n**After the fight**\n")
    assert "Ann Able is 1-1 in the UFC" in head  # as the records stood before the rematch
    assert head.endswith(f"Pick: {after.pick}")
    assert "Bea Best beat Ann Able by decision (Jan 2026)." in head  # their first fight, as a past meeting
    assert "Ann Able beat Bea Best by KO/TKO at 3:10 of round 2 on September 5, 2026." in section
    assert "Round 1: significant strikes Able 20, Best 9; takedowns Best 1 of 6; control Best 0:40." in section
    assert "Round 2: significant strikes Able 20, Best 9; Able 1 knockdown" in section
    assert f"The pick was {after.pick}" in section
    assert "UFC records now: Ann Able 2-1 and Bea Best 2-1. It was Bea Best's first UFC loss" in section


async def test_a_booked_rematch_gets_a_fresh_breakdown(tmp_path):
    from ufcbot.records import PredictionRecord

    card(tmp_path)
    rematch(tmp_path)
    upcoming = PredictionRecord(
        espn_event_id="next", bout_id="b", event_name="UFC 999", event_start=datetime.now(UTC) + timedelta(days=20),
        athlete_a="1", name_a="Ann Able", athlete_b="2", name_b="Bea Best", prob_a=0.6,
    )
    old = PredictionRecord(
        espn_event_id="gone", bout_id="b", event_name="UFC 305", event_start=datetime(2026, 10, 1, tzinfo=UTC),
        athlete_a="1", name_a="Ann Able", athlete_b="2", name_b="Bea Best", prob_a=0.6,
    )

    class Storage:
        def __init__(self, rows):
            self.rows = rows

        async def events_with_ungraded_predictions(self):
            return {r.espn_event_id for r in self.rows}

        async def predictions_for_event(self, event_id):
            return [r for r in self.rows if r.espn_event_id == event_id]

        async def graded_predictions(self, since=None):
            return []

    booked = await BreakdownService(tmp_path, storage=Storage([upcoming])).breakdown("Ann Able", "Bea Best")
    assert booked.fought_on is None and "**After the fight**" not in booked.text
    assert "Ann Able beat Bea Best by KO/TKO in round 2 (Sep 2026)." in booked.text

    # A card that came and went without a result on record is not a booking.
    stale = await BreakdownService(tmp_path, storage=Storage([old])).breakdown("Ann Able", "Bea Best")
    assert stale.fought_on == "2026-09-05"


async def test_the_post_fight_breakdown_uses_the_pick_the_bot_stored_before_the_card(tmp_path):
    import json

    from ufcbot.records import PredictionRecord

    card(tmp_path)
    rematch(tmp_path)
    stored = PredictionRecord(
        espn_event_id="e", bout_id="b", event_name="UFC 310", event_start=datetime(2026, 9, 5, 22, tzinfo=UTC),
        athlete_a="2", name_a="Bea Best", athlete_b="1", name_b="Ann Able", prob_a=0.8,
        detail_json=json.dumps({"prob_a": 0.8, "methods_a": {"dec": 0.5, "sub": 0.3}, "methods_b": {"ko": 0.15, "dec": 0.05}}),
        graded_at=datetime(2026, 9, 6, tzinfo=UTC),
    )

    class Storage:
        async def graded_predictions(self, since=None):
            return [stored]

    service = BreakdownService(tmp_path, storage=Storage())
    after = await service.breakdown("Ann Able", "Bea Best")

    assert after.model_pick_kept
    assert after.pick == "Bea Best by decision"
    assert "The bot's prediction model gives Bea Best 80% and Ann Able 20%." in after.text
    assert "The pick was Bea Best by decision, and it was wrong: Ann Able won, and it ended by KO/TKO in round 2." in after.text
    assert "The model had given a decision a 55% chance." in after.text
    assert "It came the way the breakdown gave as Ann Able's likeliest way to win: by KO/TKO." in after.text


def test_a_stored_pick_is_turned_round_to_the_requested_corner():
    from ufcbot.breakdown.service import oriented
    from ufcbot.records import PredictionRecord

    stored = PredictionRecord(
        espn_event_id="e", bout_id="b", event_name="x", event_start=datetime(2026, 9, 5, tzinfo=UTC),
        athlete_a="1", name_a="Bea Best", athlete_b="2", name_b="Ann Able", prob_a=0.7,
        detail_json='{"methods_a": {"dec": 0.7}, "methods_b": {"ko": 0.3}}',
    )
    turned = oriented(stored, "Ann Able", "Bea Best")
    assert round(turned.prob_a, 6) == 0.3 and turned.methods_a == {"ko": 0.3} and turned.fighter_a == "Ann Able"
    assert oriented(stored, "Bea Best", "Ann Able").prob_a == 0.7
    assert oriented(stored, "Ann Able", "Cat Cole") is None


def test_the_pick_is_checked_on_winner_method_and_round(tmp_path):
    card(tmp_path)
    rematch(tmp_path)
    records = record.load(tmp_path, ["Ann Able", "Bea Best"])
    fight = aftermath.find(records, "Ann Able", "Bea Best", date(2026, 8, 1))

    def verdict(**kwargs):
        called = aftermath.Called(**kwargs)
        return aftermath.write(called, fight, records, "Ann Able", "Bea Best")

    assert "and it was right: winner, method and round." in verdict(pick="Ann Able", method="KO/TKO", round=2)
    assert "came in round 2, not round 3." in verdict(pick="Ann Able", method="KO/TKO", round=3)
    text = verdict(pick="Ann Able", method="decision", decision_chance=0.62)
    assert "the winner was right and the method was not, as it ended by KO/TKO in round 2." in text
    assert "The model had given a decision a 62% chance." in text
    text = verdict(pick="Bea Best", method="decision", path_method="KO/TKO")
    assert "it was wrong: Ann Able won" in text
    assert "It came the way the breakdown gave as Ann Able's likeliest way to win: by KO/TKO." in text


def test_each_argument_is_checked_against_the_fight(tmp_path):
    card(tmp_path)
    rematch(tmp_path)
    records = record.load(tmp_path, ["Ann Able", "Bea Best"])
    fight = aftermath.find(records, "Ann Able", "Bea Best", date(2026, 8, 1))
    called = aftermath.Called(
        pick="Bea Best", method="decision", main="grappling",
        arguments=[
            {"kind": "grappling", "side": "Bea Best"},
            {"kind": "age", "side": "Bea Best"},
            {"kind": "striking", "side": "Ann Able"},
            {"kind": "striking", "side": "Bea Best"},
            {"kind": "power", "side": "Ann Able"},
            {"kind": "late rounds", "side": "Ann Able"},
        ],
    )
    text = aftermath.write(called, fight, records, "Ann Able", "Bea Best")

    assert "Able's striking held up and Best's did not: Able out-landed Best, 40 significant strikes to 18." in text
    assert "Best's striking" not in text  # one comparison, said once rather than once per side
    assert "Able's power held up: Able scored 1 knockdown and won by KO/TKO." in text
    assert "Best's grappling did not hold up: Best landed 2 of 12 takedowns and had 1:20 of control" in text
    assert "Able's late rounds was not tested: the fight did not reach round four." in text
    assert "Best's age on the losing side" in text
    assert "The main reason for the pick, Best's grappling, did not hold up." in text
    assert "The case for Able held up on striking and power." in text


def test_the_judges_cards_say_who_each_one_favoured():
    cards = aftermath._cards_sentence
    assert cards([(47, 48)] * 3, "Yan", "Dvalishvili") == "All three judges scored it 48-47."
    assert cards([(28, 29), (29, 28), (28, 29)], "Gurule", "Hasan") == (
        "Two judges scored it 29-28 for Gurule, and one judge 29-28 for Hasan."
    )
    assert cards([(27, 30), (28, 29), (28, 29)], "A", "B") == "The judges scored it 30-27, 29-28 and 29-28."


def test_a_decision_the_strike_count_disagrees_with_is_pointed_out(tmp_path):
    card(tmp_path)
    rematch(tmp_path, outcome="L/W", method="Decision - Split", end_round="3",
            details="J One 28 - 29.J Two 29 - 28.J Three 28 - 29.")
    records = record.load(tmp_path, ["Ann Able", "Bea Best"])
    fight = aftermath.find(records, "Ann Able", "Bea Best", date(2026, 8, 1))
    text = aftermath.write(aftermath.Called(pick="Ann Able", method="decision"), fight, records, "Ann Able", "Bea Best")

    assert "Bea Best beat Ann Able by split decision on September 5, 2026." in text
    assert "Two judges scored it 29-28 for Bea Best, and one judge 29-28 for Ann Able." in text
    assert "On significant strikes, Able led rounds 1, 2 and 3." in text
    assert "By that count Able led more rounds than Best, the fighter the judges chose." in text
    assert "Best had the takedowns and the control: 3 to 0, and 2:00 to 0:00." in text


def test_the_shared_data_is_read_once_and_again_when_the_files_change(tmp_path):
    """The career totals behind every breakdown are kept between requests, and
    a refresh that rewrites the files is picked up on the next one."""
    card(tmp_path)
    first = record.load(tmp_path, ["Ann Able", "Bea Best"])
    again = record.load(tmp_path, ["Ann Able"])
    assert again.rates is first.rates, "the second request did not read the dataset again"
    fights_before = len(first.fights[record.key("Ann Able")])

    rematch(tmp_path)
    after = record.load(tmp_path, ["Ann Able", "Bea Best"])
    assert after.rates is not first.rates
    assert len(after.fights[record.key("Ann Able")]) == fights_before + 1
    full = record.load(tmp_path, [], everyone=True)
    assert {k: len(v) for k, v in full.fights.items() if k in after.fights} == {
        k: len(v) for k, v in after.fights.items()
    }, "the request reads the same fights as a full pass"
