"""Turning database rows and stored text back into the bot's records."""

from __future__ import annotations

from datetime import UTC, date, datetime

import aiosqlite

from ..records import (
    GuildSettings,
    PickemRecord,
    PredictionRecord,
)


def _parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    parsed = datetime.fromisoformat(value)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _parse_date(value: str | None) -> date | None:
    return date.fromisoformat(value) if value else None


def _bool_or_none(value) -> bool | None:
    return None if value is None else bool(value)


def _settings_from_row(row: aiosqlite.Row) -> GuildSettings:
    return GuildSettings(
        guild_id=row["guild_id"],
        sync_enabled=bool(row["sync_enabled"]),
        days_ahead=row["days_ahead"],
        duration_minutes=row["duration_minutes"],
        start_anchor=row["start_anchor"],
        include_contender_series=bool(row["include_contender_series"]),
        news_channel_id=row["announce_channel_id"],
        predictions_channel_id=row["predictions_channel_id"],
        schedule_channel_id=row["schedule_channel_id"],
        tracking_since=_parse_date(row["tracking_since"]),
        live_channel_id=row["live_channel_id"],
        pickem_channel_id=row["pickem_channel_id"],
        rankings_channel_id=row["rankings_channel_id"],
        rankings_include_women=bool(row["rankings_include_women"]),
    )


def _pickem_from_row(row: aiosqlite.Row) -> PickemRecord:
    return PickemRecord(
        guild_id=row["guild_id"],
        user_id=row["user_id"],
        espn_event_id=row["espn_event_id"],
        bout_id=row["bout_id"],
        event_name=row["event_name"],
        event_start=_parse_dt(row["event_start"]),
        athlete_id=row["athlete_id"],
        athlete_name=row["athlete_name"],
        opponent_id=row["opponent_id"],
        opponent_name=row["opponent_name"],
        odds=row["odds"],
        points_if_right=row["points_if_right"],
        locks_at=_parse_dt(row["locks_at"]),
        picked_at=_parse_dt(row["picked_at"]),
        result=row["result"],
        points=row["points"],
        graded_at=_parse_dt(row["graded_at"]),
    )


def _prediction_from_row(row: aiosqlite.Row) -> PredictionRecord:
    return PredictionRecord(
        espn_event_id=row["espn_event_id"],
        bout_id=row["bout_id"],
        event_name=row["event_name"],
        event_start=_parse_dt(row["event_start"]),
        athlete_a=row["athlete_a"],
        name_a=row["name_a"],
        athlete_b=row["athlete_b"],
        name_b=row["name_b"],
        prob_a=row["prob_a"],
        weight_class=row["weight_class"],
        position=row["position"],
        odds_a=row["odds_a"],
        odds_b=row["odds_b"],
        method=row["method"],
        technique=row["technique"],
        method_prob=row["method_prob"],
        detail_json=row["detail_json"],
        winner_athlete=row["winner_athlete"],
        correct=_bool_or_none(row["correct"]),
        graded_at=_parse_dt(row["graded_at"]),
        result_method=row["result_method"],
        result_technique=row["result_technique"],
        result_round=row["result_round"],
        result_time=row["result_time"],
        method_correct=_bool_or_none(row["method_correct"]),
        technique_correct=_bool_or_none(row["technique_correct"]),
    )
