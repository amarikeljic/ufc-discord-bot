"""That every embed builds, stays inside Discord's limits, and says the right thing.

Discord rejects an embed over 6000 characters or with more than 25 fields, and a
board that fails to build stops updating without saying so.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

from conftest import bout, card, fighter, pickem_record, prediction

from ufcbot.embeds import (
    card_changes_embed,
    live_open_embed,
    live_result_embed,
    live_round_embed,
    pickem_board_embed,
    pickem_picker_embed,
    pickem_picks_embed,
    picks_board_embed,
    predictions_embed,
    rankings_embed,
    scheduled_event_description,
    scheduled_event_location,
)
from ufcbot.embeds.common import EMBED_BUDGET, FIELD_LIMIT, ZERO_WIDTH
from ufcbot.features.cardwatch import CardChange
from ufcbot.records import PickemRecord, PredictionRecord
from ufcbot.stats.rankings import Ranked

ALLEN = fighter("1", "Arnold Allen")
PICO = fighter("2", "Aaron Pico")
VOLK = fighter("3", "Alexander Volkanovski")
EVLOEV = fighter("4", "Movsar Evloev")
START = datetime.now(UTC) + timedelta(days=5)


def record(bout_id: str, a, b) -> PredictionRecord:
    """A pick with a line attached, which the board is expected not to show."""
    return PredictionRecord(
        espn_event_id="EV", bout_id=bout_id, event_name="UFC 333", event_start=START,
        athlete_a=a.id, name_a=a.display_name, athlete_b=b.id, name_b=b.display_name,
        prob_a=0.62, weight_class="Featherweight", position=0, odds_a=-160, odds_b=135,
        method="dec_u", method_prob=0.34,
        detail_json=json.dumps(prediction().to_dict()),
    )


def within_limits(embed) -> bool:
    """Every limit Discord enforces, including the per-field one.

    A field over 1024 characters is rejected outright rather than truncated, and
    it is the easy one to miss: the whole embed can be well inside its budget
    while one block of prose inside it is not."""
    return (
        len(embed) <= EMBED_BUDGET
        and len(embed.fields) <= 25
        and all(len(field.value or "") <= FIELD_LIMIT for field in embed.fields)
    )


def test_the_picks_board_carries_no_betting_line():
    """The picks channel is the model's opinion. Odds belong in pick'em, where
    they are what you are playing for."""
    embed = picks_board_embed("UFC 333", START, [record("B1", ALLEN, PICO)], locked=False)

    value = embed.fields[0].value.replace(" ", " ")
    assert "Odds" not in embed.description
    assert "-160" not in value and "Polymarket" not in value
    assert "Arnold Allen" in value, "the pick itself is still there"


def test_a_single_pick_is_not_called_picks():
    embed = picks_board_embed("UFC 333", START, [record("B1", ALLEN, PICO)], locked=False)
    assert "1 pick" in embed.description and "1 picks" not in embed.description


def test_a_full_card_of_picks_fits_in_an_embed():
    records = [record(f"B{i}", ALLEN, PICO) for i in range(13)]
    assert within_limits(picks_board_embed("UFC 333", START, records, locked=False))


def test_the_predictions_command_carries_no_betting_line():
    fight = bout("B1", ALLEN, PICO)
    fight.odds, fight.odds_provider = {"1": -160, "2": 135}, "Polymarket"
    embed = predictions_embed(card(fight, start=START), {"B1": prediction()})

    assert "Odds" not in embed.description
    assert "-160" not in embed.fields[0].value


def test_the_pickem_board_shows_the_lines_without_naming_the_source():
    """Every price comes from the same place, so saying so on every board is a
    line of text that never varies."""
    fight = bout("B1", ALLEN, PICO)
    fight.odds, fight.odds_provider = {"1": -160, "2": 135}, "Polymarket"

    embed = pickem_board_embed(card(fight, start=START), {}, 4, now=datetime.now(UTC))

    assert "Polymarket" not in embed.description
    assert "Odds from" not in embed.description
    assert "-160" in embed.fields[0].value, "the price itself is still shown"
    assert within_limits(embed)


def test_the_picker_counts_only_fights_still_on_the_card():
    """A pick on a fight that has come off is not a pick out of twelve, and its
    points are not there to be won."""
    event = card(bout("B1", ALLEN, PICO), bout("B2", VOLK, EVLOEV, match=2), start=START)
    picks = {
        bout_id: PickemRecord(
            guild_id=1, user_id=1, espn_event_id="EV", bout_id=bout_id, event_name="UFC 333",
            event_start=START, athlete_id="1", athlete_name="x", opponent_id="2", opponent_name="y",
            odds=-200, points_if_right=50, locks_at=START, picked_at=datetime.now(UTC),
            result="void" if bout_id == "GONE" else None,
            graded_at=datetime.now(UTC) if bout_id == "GONE" else None,
        )
        for bout_id in ("B1", "B2", "GONE")
    }

    embed = pickem_picker_embed(event, picks, page=0, pages=1, now=datetime.now(UTC))

    assert "Picked **2** of 2" in embed.description
    assert "100" in embed.description, "only the two live picks are worth points"


def test_the_predictions_embed_builds_for_a_full_card():
    bouts = [bout(f"B{i}", ALLEN, PICO, match=i) for i in range(1, 14)]
    event = card(*bouts, start=START)
    picks = {b.id: prediction() for b in bouts}
    assert within_limits(predictions_embed(event, picks))


def test_a_scheduled_event_description_is_only_the_card():
    event = card(bout("B1", ALLEN, PICO), start=START)
    event.broadcast = "Paramount+"
    event.main_card_start = START + timedelta(hours=3)

    text = scheduled_event_description(event)

    assert "Live on" not in text and "Prelims first" not in text
    assert "Arnold Allen vs. Aaron Pico" in text


def test_a_calendar_entry_carries_no_prediction():
    """It used to print the model's pick beside each bout. A calendar entry is
    read weeks out and never written again, so what it showed was the pick from
    whenever the event happened to be created -- a stale opinion somewhere
    nobody went looking for one."""
    event = card(bout("B1", ALLEN, PICO), start=START)

    text = scheduled_event_description(event)

    assert "pick" not in text.casefold()
    assert "%" not in text


def test_card_changes_read_as_what_happened():
    event = card(bout("B1", ALLEN, PICO), start=START)
    changes = [
        CardChange("replaced", "Allen vs Ige", "Featherweight", left="Aaron Pico", arrived="Dan Ige", opponent="Arnold Allen"),
        CardChange("removed", "Renato Moicano vs. Brian Ortega", "Lightweight"),
    ]
    # Embeds hold names together with non-breaking spaces so a narrow screen
    # wraps between facts, never inside one.
    value = card_changes_embed(event, changes).fields[0].value.replace(" ", " ")
    assert "Dan Ige** replaces Aaron Pico" in value
    assert "Off the card — Renato Moicano vs. Brian Ortega" in value


def test_a_ratings_board_builds():
    entries = [
        Ranked(rank=i, name=f"Fighter {i}", rating=1700 - i, record="12-2-0", division="Lightweight")
        for i in range(1, 16)
    ]
    embed = rankings_embed("Lightweight", entries)
    assert within_limits(embed) and "1699" in embed.fields[0].value


def test_every_live_post_names_the_card():
    fight = bout("B1", ALLEN, PICO)
    stats = {i: dict.fromkeys(("sig_l", "sig_a", "tot_l", "tot_a", "kd", "td_l", "td_a", "sub", "ctrl", "head", "body", "leg"), 10.0) for i in ("1", "2")}
    name = "UFC 331: Van vs. Pantoja 2"

    for embed in (
        live_open_embed(event_name=name, bout=fight, record=None, odds={}, careers={}),
        live_round_embed(event_name=name, bout=fight, round_number=2, stats=stats, edge=1),
        live_result_embed(event_name=name, bout=fight, winner=ALLEN, method="ko", technique="punches",
                          round_number=2, clock="3:41", totals=stats, scorecards=[], record=None, odds={}),
    ):
        assert embed.author.name == name, "the card is named in the post, not in the footer"
        assert embed.footer.text is None
        assert embed.timestamp is not None


def test_a_scheduled_event_is_located_by_city_not_arena():
    event = card(bout("B1", ALLEN, PICO), start=START)
    event.venue_name, event.venue_city, event.venue_country = "T-Mobile Arena", "Las Vegas", "USA"

    assert scheduled_event_location(event) == "Las Vegas, USA"


def test_the_fighter_card_shows_the_rating_and_where_it_places():
    from ufcbot.embeds import fighter_embed
    from ufcbot.stats.career import Ledger
    from ufcbot.stats.service import FighterCareer

    ledger = Ledger(name="Islam Makhachev")
    ledger.fights, ledger.wins, ledger.elo = 18, 17, 1273.4

    place = Ranked(rank=1, name=ledger.name, rating=1273, record="17-1-0", division="Welterweight")
    fields = {f.name: f.value for f in fighter_embed(None, FighterCareer(ledger, None), standing=place).fields}

    assert "1273" in fields["Bot Rating"]
    assert "1st at Welterweight" in fields["Bot Rating"].replace("\xa0", " ")


def test_the_fighter_card_gives_a_place_of_its_own():
    """It used to read "joint 1st" off a shared rank. Nothing is shared now, so
    a place is a place."""
    from ufcbot.embeds import fighter_embed
    from ufcbot.stats.career import Ledger
    from ufcbot.stats.service import FighterCareer

    ledger = Ledger(name="Kamaru Usman")
    ledger.fights, ledger.wins, ledger.elo = 20, 16, 1171.0
    place = Ranked(rank=2, name=ledger.name, rating=1171, record="16-4-0", division="Middleweight")

    fields = {f.name: f.value for f in fighter_embed(None, FighterCareer(ledger, None), standing=place).fields}

    assert "2nd at Middleweight" in fields["Bot Rating"].replace("\xa0", " ")
    assert "joint" not in fields["Bot Rating"]


def test_the_picks_board_leads_with_the_distance_call():
    """Naming one of four methods is right half the time and never once says
    "split decision". Whether it goes the distance is right 61.4% and is
    calibrated, and it was shown nowhere."""
    from ufcbot.embeds.picks import pick_value
    from ufcbot.stats.prediction import Prediction

    pick = Prediction(fighter_a="A", fighter_b="B", prob_a=0.6)
    pick.methods_a = {"ko": 0.10, "dec_u": 0.45, "dec_s": 0.05}
    pick.methods_b = {"ko": 0.05, "dec_u": 0.30, "dec_s": 0.05}

    body = pick_value(favourite="A", confidence=0.6, prediction=pick,
                      extra_lines=[], compact=False)

    assert "Distance **85%**" in body
    assert "U-Dec" in body, "the specific call still follows it"


def test_a_fight_the_model_expects_to_end_early_says_so():
    """Rather than "Distance 40%", which is the same number worn backwards and
    reads as a prediction of the thing it is saying will not happen."""
    from ufcbot.embeds.picks import pick_value
    from ufcbot.stats.prediction import Prediction

    pick = Prediction(fighter_a="A", fighter_b="B", prob_a=0.6)
    pick.methods_a = {"ko": 0.45, "sub": 0.10, "dec_u": 0.05}
    pick.methods_b = {"ko": 0.25, "dec_u": 0.15}

    body = pick_value(favourite="A", confidence=0.6, prediction=pick,
                      extra_lines=[], compact=False)

    assert "Finish **80%**" in body
    assert "Distance" not in body


def badges_of(embed) -> list[str]:
    return [line[: line.index("`", 1) + 1] for line in embed.fields[0].value.split("\n")]


def test_every_name_on_a_ratings_board_starts_in_the_same_column():
    """Three characters whatever the number, so the names line up down the
    board rather than stepping in at ten."""
    entries = [
        Ranked(rank=1, name="A", rating=1200, record="10-0-0", division="Lightweight"),
        Ranked(rank=2, name="B", rating=1171, record="9-1-0", division="Lightweight"),
        Ranked(rank=3, name="C", rating=1171, record="9-1-0", division="Lightweight"),
        Ranked(rank=15, name="D", rating=1100, record="8-2-0", division="Lightweight"),
    ]
    divisional = badges_of(rankings_embed("Lightweight", entries))
    p4p = badges_of(rankings_embed("Pound for pound", entries, pound_for_pound=True))

    assert {len(b) for b in divisional + p4p} == {5}, f"badges differ in width: {divisional}"
    assert divisional == p4p == ["`  1`", "`  2`", "`  3`", "` 15`"]


def test_two_fighters_on_the_same_number_are_still_given_their_own_places():
    """Which of them is above is settled before the board is drawn, by who got
    to the number first. Here it is only shown."""
    entries = [
        Ranked(rank=1, name="Dricus Du Plessis", rating=1171, record="23-2-0",
               division="Middleweight", key="ddp", champion=True),
        Ranked(rank=2, name="Kamaru Usman", rating=1171, record="20-4-0",
               division="Middleweight", key="usman"),
    ]
    badges = badges_of(rankings_embed("Middleweight", entries))

    assert badges == ["`  1`", "`  2`"]
    assert "=" not in "".join(badges)


def graded(record, result: str, points: int):
    record.result, record.points = result, points
    record.graded_at = datetime.now(UTC)
    return record


def test_a_cards_picks_are_grouped_by_fight_with_who_backed_whom(soon):
    picks = [
        pickem_record(user_id=11, bout_id="B1", athlete_id="A", opponent_id="B", locks_at=soon),
        pickem_record(user_id=22, bout_id="B1", athlete_id="A", opponent_id="B", locks_at=soon),
        pickem_record(user_id=33, bout_id="B1", athlete_id="B", opponent_id="A", locks_at=soon),
    ]
    embed = pickem_picks_embed("UFC 331", picks)

    assert "3 players" in embed.description and "3 picks" in embed.description
    assert len(embed.fields) == 1, "one fight, one field"
    value = embed.fields[0].value
    assert "<@11>" in value and "<@22>" in value and "<@33>" in value
    # Both corners are listed, and the heading reads the same way either way.
    assert embed.fields[0].name == "Fighter A vs. Fighter B"


def test_picks_are_shown_before_their_fights_lock():
    """They used to be held back until each fight locked. The board beside this
    one already shows how the room is split as people vote, so the delay only
    hid who was on which side."""
    unlocked = datetime.now(UTC) + timedelta(days=5)
    early = PickemRecord(
        guild_id=1, user_id=11, espn_event_id="EV", bout_id="B1", event_name="UFC 331",
        event_start=unlocked, athlete_id="1", athlete_name="Fighter A",
        opponent_id="2", opponent_name="Fighter B",
        odds=-150, points_if_right=67, locks_at=unlocked, picked_at=datetime.now(UTC),
    )
    embed = pickem_picks_embed("UFC 331", [early])

    assert embed.fields, "a fight that has not locked is still listed"
    assert "<@11>" in embed.fields[0].value
    assert "lock" not in embed.description


def test_a_card_nobody_played_says_so():
    assert "Nobody picked" in pickem_picks_embed("UFC 331", []).description


def test_the_card_scores_only_appear_once_something_has_been_graded(soon):
    pending = [pickem_record(user_id=11, bout_id="B1", athlete_id="A", opponent_id="B", locks_at=soon)]
    assert not any(field.name == "Card scores" for field in pickem_picks_embed("UFC 331", pending).fields)

    settled = [
        graded(pickem_record(user_id=11, bout_id="B1", athlete_id="A", opponent_id="B", locks_at=soon), "win", 44),
        graded(pickem_record(user_id=22, bout_id="B1", athlete_id="B", opponent_id="A", locks_at=soon), "loss", -100),
    ]
    scores = next(field for field in pickem_picks_embed("UFC 331", settled).fields if field.name == "Card scores")
    # The winner leads, and both totals carry their sign.
    assert scores.value.index("<@11>") < scores.value.index("<@22>")
    assert "+44" in scores.value and "-100" in scores.value


def test_the_picks_board_names_the_fights_it_cannot_call():
    """Two men with no record anywhere leave the model nothing but the base rate,
    and it is no less confident for it, so it says nothing at all. Dropping the
    fight silently would leave a board missing a bout with no hint it was ever on
    the card."""
    embed = picks_board_embed(
        "UFC 333", START, [record("B1", ALLEN, PICO)], locked=False,
        unpicked=[(1, "Mehemmedeli Osmanli vs. Ilimbek Akylbek Uulu")],
    )
    text = embed.description + " ".join(f"{f.name} {f.value}" for f in embed.fields)

    assert "Picks for 1 of 2 fights" in text
    assert "Mehemmedeli Osmanli vs. Ilimbek Akylbek Uulu" in text
    assert "No pick" in text and "record to go on" in text
    names = [f.name for f in embed.fields]
    assert names.index("Mehemmedeli Osmanli vs. Ilimbek Akylbek Uulu") == 1, "in its place on the card"


def test_a_fully_picked_card_says_nothing_about_missing_fights():
    embed = picks_board_embed("UFC 333", START, [record("B1", ALLEN, PICO)], locked=False)
    text = embed.description + " ".join(f.value for f in embed.fields)

    assert "No pick" not in text and "of 1 fights" not in text


# -- have these two met before? -----------------------------------------------------


def test_a_first_meeting_says_nothing_about_a_series():
    """Most fights are first meetings, and a line saying so on every one of them
    is a line that never varies."""
    from ufcbot.embeds.picks import series_line
    from ufcbot.stats.career import NO_REMATCH

    assert series_line("A", "B", NO_REMATCH) is None


def test_the_series_names_whoever_is_ahead():
    from ufcbot.embeds.picks import series_line
    from ufcbot.stats.career import Rematch

    ahead = series_line("Alexander Volkanovski", "Max Holloway", Rematch(meetings=2, wins=2, losses=0))
    behind = series_line("Alexander Volkanovski", "Max Holloway", Rematch(meetings=3, wins=1, losses=2))

    assert "Volkanovski leads 2-0" in ahead.replace("\xa0", " ")
    assert "Holloway leads 2-1" in behind.replace("\xa0", " "), "named from the other corner"


def test_a_split_series_is_called_square_rather_than_led():
    from ufcbot.embeds.picks import series_line
    from ufcbot.stats.career import Rematch

    assert "all square" in series_line("A", "B", Rematch(meetings=2, wins=1, losses=1))
    assert "neither has won" in series_line("A", "B", Rematch(meetings=1, wins=0, losses=0))


def test_how_long_ago_is_only_said_when_it_is_known():
    from ufcbot.embeds.picks import series_line
    from ufcbot.stats.career import Rematch

    assert "last met" not in series_line("A", "B", Rematch(meetings=1, wins=1))
    assert "3y ago" in series_line("A", "B", Rematch(meetings=1, wins=1, days_since=1200.0))


def test_the_ratings_note_is_split_rather_than_rejected():
    """It explains two boards now and is past what Discord allows in one field."""
    from ufcbot.embeds import rankings_embed
    from ufcbot.stats.rankings import Ranked

    def entry(rank, name):
        return Ranked(rank=rank, name=name, rating=1200 - rank, record="10-2-0",
                      division="Lightweight", key=name)

    top = [entry(i, f"Fighter {i}") for i in range(1, 16)]
    embed = rankings_embed("Pound for pound", top, pound_for_pound=True, note=True, all_time=top)

    note = " ".join(f.value for f in embed.fields if "rating" in (f.name or "").lower() or f.name == ZERO_WIDTH)
    assert "All Time" in note and "every title he won and defended" in note
    assert "three of their last four" in note, "says who is left off"
    assert within_limits(embed)


def test_a_board_carries_the_all_time_list_under_the_current_one():
    from ufcbot.embeds import rankings_embed
    from ufcbot.stats.rankings import Ranked

    now = [Ranked(rank=1, name="Active Fighter", rating=1100, record="9-1-0",
                  division="Welterweight", key="a")]
    ever = [Ranked(rank=1, name="Retired Great", rating=1260, record="20-2-0",
                   division="Welterweight", key="b")]
    embed = rankings_embed("Welterweight", now, all_time=ever)

    names = [f.name for f in embed.fields]
    plain = [f.value.replace(" ", " ") for f in embed.fields]

    assert names[0] == "Current Ratings" and "All Time" in names[1], "current first, all-time beneath"
    assert "Retired Great" not in plain[0]
    assert "Retired Great" in plain[1]
    assert within_limits(embed)


def test_a_board_says_who_holds_a_belt_and_who_held_one():
    """The question the board kept getting asked was why a champion sits below
    someone who is not one, so it has to say which is which."""
    from ufcbot.embeds import rankings_embed
    from ufcbot.stats.rankings import Ranked

    def entry(rank, name, **kw):
        return Ranked(rank=rank, name=name, rating=1200 - rank, record="10-2-0",
                      division="Lightweight", key=name, **kw)

    rows = [
        entry(1, "Contender"),
        entry(2, "Champion", champion=True),
        entry(3, "Ex Champion", former_champion=True),
    ]
    lines = rankings_embed("Lightweight", rows).fields[0].value.splitlines()

    assert "🏆" not in lines[0] and "🎖️" not in lines[0], "never held one"
    assert "🏆" in lines[1]
    assert "🎖️" in lines[2] and "🏆" not in lines[2]


def test_a_champion_is_not_also_marked_as_a_former_one():
    from ufcbot.stats.career import Ledger
    from ufcbot.stats.rankings import holds_belt

    champ = Ledger(name="Champ")
    champ.belts_held, champ.champion_of = ("Lightweight",), "Lightweight"
    lost_it = Ledger(name="Lost it")
    lost_it.belts_held = ("Lightweight",)
    moved_up = Ledger(name="Moved up")
    moved_up.belts_held, moved_up.champion_of = ("Lightweight",), "Welterweight"
    never = Ledger(name="Never")

    assert holds_belt(champ, None, "Lightweight")
    assert not holds_belt(lost_it, None, "Lightweight"), "held it, does not now"
    # Makhachev is welterweight champion and the lightweight boards are full of
    # him, where the belt is Gaethje's.
    assert not holds_belt(moved_up, None, "Lightweight"), "his belt is another division's"
    assert holds_belt(moved_up, None, "Welterweight")
    assert holds_belt(moved_up, None), "and pound for pound, a champion is a champion"
    assert not holds_belt(never, None)


def test_a_full_ranking_is_never_split_across_two_fields():
    """Past 1024 characters Discord does not refuse a field, it takes the second
    half into a field of its own -- which puts a gap through the middle of a
    ranking. A fifteen-deep board has to fit in one.

    Both shapes, because they are the two longest for different reasons: pound
    for pound carries a division on every line, and a divisional board carries
    the odds against the champion. The real boards run to about 920 and 970 of
    the 1024.
    """
    from ufcbot.embeds import rankings_embed
    from ufcbot.embeds.common import FIELD_LIMIT
    from ufcbot.stats.rankings import Ranked

    p4p = [
        ("Jon Jones", "Light Heavyweight"), ("Georges St-Pierre", "Welterweight"),
        ("Anderson Silva", "Middleweight"), ("Demetrious Johnson", "Flyweight"),
        ("Islam Makhachev", "Lightweight"), ("Amanda Nunes", "Women's Bantamweight"),
        ("Valentina Shevchenko", "Women's Flyweight"), ("Kamaru Usman", "Welterweight"),
        ("Alexander Volkanovski", "Featherweight"), ("Matt Hughes", "Welterweight"),
        ("Israel Adesanya", "Middleweight"), ("Max Holloway", "Featherweight"),
        ("Stipe Miocic", "Heavyweight"), ("Daniel Cormier", "Light Heavyweight"),
        ("Chuck Liddell", "Light Heavyweight"),
    ]
    divisional = [
        "Charles Oliveira", "Arman Tsarukyan", "Justin Gaethje", "Ilia Topuria",
        "Dustin Poirier", "Grant Dawson", "Paddy Pimblett", "Quillan Salkilld",
        "Beneil Dariush", "Renato Moicano", "Benoit Saint Denis", "Jim Miller",
        "King Green", "Mateusz Gamrot", "Nasrat Haqparast",
    ]

    def row(i, name, division, champion):
        # A long record rather than the longest: one in six carries a no contest,
        # and fifteen of them in a row is not a board the sport produces.
        record = "22-11-0 (1 NC)" if i % 6 == 0 else "22-11-0"
        return Ranked(rank=i, name=name, rating=1250 - i * 5, record=record,
                      division=division, raw=1250 - i * 5, key=name, defences=12,
                      champion=champion, former_champion=not champion)

    boards = [
        ("Pound for pound", [row(i, n, d, False) for i, (n, d) in enumerate(p4p, 1)], True),
        ("Lightweight", [row(i, n, "Lightweight", i == 3) for i, n in enumerate(divisional, 1)], False),
    ]
    for title, rows, is_p4p in boards:
        embed = rankings_embed(title, rows, pound_for_pound=is_p4p, all_time=rows)
        for field in embed.fields:
            assert len(field.value) <= FIELD_LIMIT, f"{title}/{field.name} splits at {len(field.value)}"
        assert len(embed.fields) == 2, f"{title}: one field each for current and all time"


def board_row(i, name, rating, *, champion=False, key=None):
    from ufcbot.stats.rankings import Ranked

    return Ranked(rank=i, name=name, rating=rating, record="11-2-0", division="Lightweight",
                  raw=rating, key=key or name, champion=champion)


def test_no_board_puts_a_win_probability_on_a_line():
    """A percentage against the champion reads as a forecast of a fight that is
    not booked, and for most of a board the gap it comes out of is inside the
    noise -- so it was a precise number standing on an imprecise one."""
    rows = [
        board_row(1, "Charles Oliveira", 1212),
        board_row(2, "Justin Gaethje", 1155, champion=True),
        board_row(3, "Paddy Pimblett", 1120),
    ]
    for title, p4p in (("Lightweight", False), ("Pound for pound", True)):
        value = rankings_embed(title, rows, pound_for_pound=p4p).fields[0].value
        assert "%" not in value and " vs " not in value, title


def test_an_oversized_board_gives_something_up_rather_than_not_posting():
    """Past 1024 characters in a field Discord refuses the whole embed, not the
    overflow, so a board that cannot be trimmed is a board that does not appear.
    The real ones run to about 750, which a long enough name still clears."""
    from ufcbot.embeds import rankings_embed
    from ufcbot.embeds.common import FIELD_LIMIT
    from ufcbot.stats.rankings import DEPTH, Ranked

    rows = [
        Ranked(rank=i, name="Valentina Shevchenko" * 2, rating=1300 - i, record="22-11-0 (1 NC)",
               division="Women's Bantamweight", raw=1300 - i, key=f"f{i}", champion=i == 1)
        for i in range(1, DEPTH + 1)
    ]
    embed = rankings_embed("Lightweight", rows)
    field = embed.fields[0].value

    assert len(field) <= FIELD_LIMIT, "trimmed to fit"
    assert len(embed.fields) == 1, "and still one field, not a ranking cut in half"
    assert "22-11-0" not in field, "the record is the first thing given up"
    assert all(f"`{i:>3}`" in field for i in (1, DEPTH)), "every place is still there"


def test_a_champion_of_another_division_is_not_this_division_s_champion():
    """Makhachev is welterweight champion and the lightweight boards are full of
    him, where the belt is Gaethje's."""
    from ufcbot.embeds import rankings_embed
    from ufcbot.stats.rankings import Ranked

    def row(i, name, *, champion=False, former=False):
        return Ranked(rank=i, name=name, rating=1200 - i, record="18-1-0",
                      division="Lightweight", key=name, champion=champion,
                      former_champion=former)

    # The board has already been told which of them holds its belt.
    lines = rankings_embed("Lightweight", [
        row(1, "Islam Makhachev", former=True),
        row(2, "Justin Gaethje", champion=True),
    ]).fields[0].value.splitlines()

    assert "🎖️" in lines[0] and "🏆" not in lines[0], "his belt is another division's"
    assert "🏆" in lines[1]


def test_the_legend_names_both_markers():
    from ufcbot.embeds import rankings_embed
    from ufcbot.stats.rankings import Ranked

    rows = [Ranked(rank=1, name="A", rating=1200, record="9-1-0", division="Lightweight", key="a")]
    note = " ".join(f.value for f in rankings_embed("Pound for pound", rows,
                                                    pound_for_pound=True, note=True).fields)

    assert "🏆 current champion · 🎖️ former champion" in note


# -- the method pick's blind spot ---------------------------------------------


def a_scorecard(**kwargs):
    from datetime import date

    from ufcbot.features.tracking import Scorecard

    fields = {"since": date(2026, 1, 1), "correct": 7, "total": 10, "confidence_sum": 6.5}
    return Scorecard(**{**fields, **kwargs})


def test_the_scorecard_says_what_the_method_pick_could_not_have_got():
    """A split decision is never the likeliest of the four methods -- the two
    decisions come out of one stage and a split is a fifth of them -- so a fight
    that ended in one is a miss no pick could have avoided. Four out of ten with
    nothing said reads as though ten was available."""
    from ufcbot.embeds.picks import _scorecard_summary

    text = _scorecard_summary(a_scorecard(method_hits=4, method_total=10, method_unnameable=2))

    assert "Winner + method: **4/10**" in text
    assert "2 split decisions" in text
    assert "8 was the most it could get" in text


def test_a_card_with_no_split_decisions_says_nothing_extra():
    """The note is about a thing that happened, not a disclaimer."""
    from ufcbot.embeds.picks import _scorecard_summary

    text = _scorecard_summary(a_scorecard(method_hits=4, method_total=10))

    assert "Winner + method: **4/10**" in text
    assert "split decision" not in text


def test_one_split_decision_is_singular():
    from ufcbot.embeds.picks import _scorecard_summary

    text = _scorecard_summary(a_scorecard(method_hits=6, method_total=9, method_unnameable=1))

    assert "1 split decision in there" in text, "singular, not '1 split decisions'"
    assert "8 was the most it could get" in text
