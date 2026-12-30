"""Load and validate config/scans.yaml.

Every threshold lives in that file (SPEC §1.5). The loader checks the exact key set of every
section, so a typo fails loudly instead of silently dropping a filter.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any

import yaml

from trading_os.memo import Memo, version

DEFAULT_PATH = Path(__file__).resolve().parent.parent / "config" / "scans.yaml"

SLOTS = frozenset({"pm", "am", "mid", "close", "eod", "ah", "weekly"})
# During the session: 10:15 and 12:00 New York (Emil, 19 Oct 2026).
INTRADAY_SLOTS = ("am", "mid", "close", "ah")  # close: 15:45 (20 Oct), ah: 16:50 (21 Oct 2026)
ACTIONS = frozenset({"push", "log", "watchlist"})
TIERS = frozenset({"alert", "log"})
# Pre-market "gap": TradingView field -> canonical column (docs/fields.md).
PM_GAP_COLUMNS = {"premarket_change": "pm_change_pct", "premarket_gap": "pm_gap_pct"}

TOP_LEVEL_KEYS = {
    "version",
    "universe",
    "proxies",
    "schedule",
    "scans",
    "market_light",
    "watchlists",
    "cats",
    "breakout",
    "epstudy",
    "journal",
    "history",
    "outcomes",
    "charts",
    "sizing",
    "context",
    "ep_history",
    "exits",
    "intraday_study",
    "luk",
    "minervini",
    "sec",
    "report",
    "stats",
    "notify",
    "qm_surf",
    "htf",
    "pocket_pivot",
    "sec_bulk",
    "grading",
}
WATCHLIST_KEYS = {"ep_watch_sources", "ep_watch_max_sessions", "bo_watch_stale_sessions"}
CATS_KEYS = {
    "apply_to",
    "growth_bucket_points",
    "recent_signal_points",
    "recent_signal_sessions",
    "recent_signal_scans",
    "volume_trend_points",
    "volume_trend_fields",
    "extension_free_adr",
    "extension_penalty_per_adr",
}
BREAKOUT_KEYS = {
    "prior_move_min_pct",
    "prior_move_max_days",
    "base_min_days",
    "base_max_days",
    "contraction_ratio_max",
    "min_contractions",
    "swing_adr_mult",
    "base_volume_ratio_max",
    "right_side_days",
    "right_side_range_adr_max",
    "trigger_range_adr_min",
    "trigger_rvol_min",
    "stop_adr_mult",
}
EPSTUDY_KEYS = {"enabled", "sheet_id", "worksheet", "scans", "columns"}
JOURNAL_KEYS = {
    "csv_columns",
    "date_format",
    "buy_values",
    "sell_values",
    "signal_lookback_sessions",
    "signal_scans",
    "plan_valid_sessions",
}
HISTORY_KEYS = {
    "massive_base_url",
    "calls_per_minute",
    "adjusted",
    "backfill_sessions",
    "max_history_days",
    "daily_catchup_calls",
}
OUTCOME_KEYS = {"horizons"}
CHART_KEYS = {"sessions"}
REPORT_KEYS = {"max_rows_per_scan"}
SIZING_KEYS = {"ep_stop_max_adr", "pm_stop_adr", "min_stop_adr", "fx_symbol"}
SEC_KEYS = {"user_agent", "requests_per_second"}
EXIT_KEYS = {
    "partial_days",
    "partial_fraction",
    "trail_mas",
    "time_days",
    "target_pct",
    "target_days",
    "max_days",
}
MINERVINI_KEYS = {
    "ma200_rising_days",
    "above_52w_low_pct",
    "within_52w_high_pct",
    "rs_min",
    "base_min_days",
    "base_max_days",
    "swing_bars",
    "swing_adr_mult",
    "first_contraction_max_pct",
    "last_contraction_max_pct",
    "dryup_ratio_max",
    "stop_max_pct",
}
LUK_KEYS = {
    "leader_return_min_pct",
    "adr_min_pct",
    "emas",
    "touch_adr",
    "flush_adr",
    "avwap_lookback",
    "base_min_days",
}
INTRADAY_STUDY_KEYS = {
    "gap_superset_pct",
    "ep9m_volume_superset",
    "wide_stop_adr",
    "min_stop_pct",
    "pace_fraction",
    "exit_sessions",
    "mrev_mas",
    "r_targets",
    "r_target_days",
}
EP_HISTORY_KEYS = {
    "neglect_band_pct",
    "match_days",
    "c1_gap_min_pct",
    "c2_rvol_min",
    "c3_growth_min_pct",
    "c4_neglect_min_months",
    "c5_stop_adr_max",
}
CONTEXT_KEYS = {
    "max_per_scan",
    "news_max_tickers",
    "news_max_age_hours",
    "earnings_soon_sessions",
    "industry_min_members",
    "industry_top_n",
    "spy_symbol",
    "vix_symbol",
}
STATS_KEYS = {"min_signals"}
UNIVERSE_KEYS = {
    "market",
    "include_types",
    "exclude_exchanges",
    "exclude_typespecs",
    "logged",
    "alert",
}
LOGGED_TIER_KEYS = {"price_min", "market_cap_min", "avg_dollar_volume_20d_min"}
ALERT_TIER_KEYS = {
    "price_min",
    "market_cap_min",
    "avg_volume_20d_min",
    "signal_dollar_volume_min",
}
PROXY_KEYS = {
    "rvol_avg_volume",
    "rvol_avg_days",
    "avg_volume_20d",
    "avg_dollar_volume_20d",
    "returns",
    "adr",
}
SCHEDULE_KEYS = {"timezone", "calendar", "windows_et", "weekly_day"}
WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
MARKET_LIGHT_KEYS = {
    "qqq": {"symbol", "sma_windows", "slope_lookback"},
    "breadth": {"strong_ratio10_min", "weak_ratio10_below", "thrust_ratio5_gt", "quarter_move_pct"},
    "scan_count": {
        "country",
        "price_gt",
        "avg_volume_gt",
        "avg_volume_field",
        "perf_3m_min_pct",
        "above_sma",
    },
    "thresholds": {"stop_count_below", "red_count_below", "green_count_min"},
}
NOTIFY_KEYS = {"server", "max_tickers_per_scan", "report_url"}
QM_SURF_KEYS = {
    "adr_min_pct",
    "prior_move_min_pct",
    "prior_move_max_days",
    "base_min_days",
    "base_max_days",
    "surf_mas",
    "surf_min_days",
    "surf_tol_adr",
    "near_ma_adr_max",
    "right_side_days",
    "right_range_adr_max",
    "right_volume_ratio_max",
    "trigger_within_adr",
    "stop_adr_max",
    "trail_fast_adr_min_pct",
}
HTF_KEYS = {
    "pole_min_pct",
    "pole_max_days",
    "flag_min_days",
    "flag_max_days",
    "flag_depth_max_pct",
    "flag_volume_ratio_max",
    "right_side_days",
    "stop_max_pct",
}
POCKET_PIVOT_KEYS = {
    "down_volume_days",
    "mas",
    "touch_adr",
    "close_ext_adr_max",
    "ma50_slope_days",
}
SEC_BULK_KEYS = {
    "events_since",
    "facts_since",
    "quarter_sessions",
    "requests_per_second",
    "header_minutes",
}

GRADING_KEYS = {
    "enabled",
    "heavily_shorted_dtc",
    "stats_file",
    "risk_mult",
    "push",
    "ungraded",
    "quality_enabled",
    "conditions",
    "quality",
    "costs",
    "strategies",
    "press",
    "second_signal",
}
GRADING_PRESS_KEYS = {"enabled", "window", "mean_r_above", "mult", "grades"}
GRADING_SECOND_KEYS = {"enabled", "mult", "grades"}
GRADING_QUALITY_KEYS = {"parts", "grades", "live_scans", "entries", "stop_adr", "hold_sessions"}
# A setup on its own plan (MA-surf, Emil 23 Oct 2026): the scan's order stop, a trailing exit.
# pace_b {below: shares, entry: plan, no_earlier: grade}: A+ under it -> B, and `no_earlier` when
# the stock had no EP-Day / EP9M in the w10_earlier days before
GRADING_QUALITY_OPTIONAL_KEYS = {"pace_b"}
# under_w40 {grade, label, mult}: that grade under its 40-week MA -> label, risk x mult
# (Luk flush, 9 Nov 2026)
# w10_earlier {entry, days, grades, study}: A+ at that plan by its 10-week MA (under / over) and
# an EP-Day/EP9M in the `days` before (`_earlier`) -> that grade, same size; study [trades,
# win %, R] per side (EP / EP9M, Emil 10 Nov 2026)
W10_SIDES = ("under_earlier", "under", "over_earlier", "over")
# gainers_off: the grade of a graded stock not on the 1-month gainers list (MA-surf, 30 Dec 2026)
GRADING_QUALITY_OPTIONAL_KEYS = GRADING_QUALITY_OPTIONAL_KEYS | {
    "under_w40",
    "w10_earlier",
    "gainers_off",
}
GRADING_QUALITY_OWN_PLAN_KEYS = {"parts", "grades", "live_scans", "entries", "stop", "exit"}
QUALITY_OWN_PLAN = {"stop": {"order", "signal_low"}, "exit": {"trail_ma20", "hold_21"}}
CONDITION_TESTS = {"equals", "min", "max", "above", "below"}
GRADING_COST_KEYS = {
    "commission_pct",
    "slip_by_dvol",
    "min_tick_usd",
    "open_mult",
    "offhours_mult",
    "stop_slip_adr",
}
GRADING_STRATEGY_KEYS = {
    "live_scans",
    "entry",
    "stop_adr",
    "hold_sessions",
    "base",
    "bands",
    "features",
}

SCAN_COMMON_KEYS = {"enabled", "phase", "slot", "action"}
# Optional on every scan (Emil, 22 Oct 2026; set on the dashboard's Scans page): the name
# shown in the push, and a note shown under its section.
SCAN_TEXT_KEYS = {"label", "note"}
# Scan-specific keys. Adding a scan here requires it to be in SPEC.md first (CLAUDE.md).
SCAN_PARAM_KEYS: dict[str, set[str]] = {
    "ep_pm": {
        "push_tier",
        "push_ungraded",
        "pm_change_min_pct",
        "price_min",
        "pm_volume_min",
        "market_cap_min",
    },
    "ep9m_early": {"push_tier", "pm_volume_min", "pm_gap_min_pct", "pm_gap_basis"},
    "watchlist_gappers": {"lists", "pm_gap_min_pct", "pm_gap_basis"},
    "ep_day": {
        "push_tier",
        "gap_min_pct",
        "rvol_min",
        "volume_min",
        "price_min",
        "market_cap_min",
    },
    "ep_close": {
        "push_tier",
        "gap_min_pct",
        "rvol_min",
        "volume_min",
        "price_min",
        "market_cap_min",
    },
    "ep_ah": {
        "push_tier",
        "push_ungraded",
        "push_slot",
        "ah_change_min_pct",
        "price_min",
        "market_cap_min",
        "ah_volume_min",
        "earnings_only",
    },
    "ep_am": {"push_tier", "push_ungraded", "gap_min_pct", "price_min", "market_cap_min"},
    "ep9m": {"push_tier", "volume_min", "chg_min_pct"},
    "ep9m_pace": {"push_tier", "volume_min", "chg_min_pct"},
    "pivot_watch": {"push_tier", "near_pivot_pct"},
    "mb_up": {
        "chg_min_pct",
        "volume_min",
        "volume_gt_prior",
        "close_loc_min",
        "push_tier",
        "push_slot",
        "push_ungraded",
    },
    "luk_pullback": {"push_tier", "push_slot", "push_ungraded"},
    "vcp": {"push_tier", "push_slot", "push_ungraded"},
    "minervini_tt": {"push_tier"},
    "mb_down": {"chg_max_pct", "volume_min", "volume_gt_prior"},
    "parabolic_short": {
        "lookback_days_max",
        "large_cap_min",
        "gain_min_pct_large_cap",
        "gain_min_pct_small_cap",
        "consec_up_min",
        "push_tier",
        "push_slot",
        "push_ungraded",
    },
    "exhaustion_gap": {
        "price_min",
        "avg_dollar_volume_20d_min",
        "runup_long_pct",
        "runup_long_days",
        "runup_short_pct",
        "runup_short_days",
        "peak_window",
        "peak_over_sma_pct",
        "sma_days",
        "gap_min_pct",
        "vol_mult_min",
        "vol_avg_days",
        "cover_sessions",
    },
    "parabolic_long": {
        "lookback_days_max",
        "drop_min_pct",
        "consec_down_min",
        "push_tier",
        "push_slot",
        "push_ungraded",
    },
    "breadth": {
        "universe_price_min",
        "universe_volume_min",
        "ratio_windows",
        "quarter_move_pct",
        "month_move_pct",
        "month_big_move_pct",
        "mid_move_pct",
        "ma_windows",
        "up_count_rule",
    },
    "breakout_watch": {"push_tier", "push_slot", "push_ungraded"},
    "luk_flush": {"push_tier", "push_slot"},
    "ep9m_avwap": {"push_tier", "push_slot"},
    "ma_surf": {"push_tier", "push_ungraded", "push_slot"},
    "breakout_trigger": {"push_tier", "push_if_all", "partial_top_n"},
    "universe_snapshot": set(),
    "qm_gainers": {
        "top_pct",
        "return_windows",
        "adr_min_pct",
        "avg_dollar_volume_20d_min",
        "price_gt",
    },
    "growth_bucket_1": {
        "price_gt",
        "avg_volume_gt",
        "rev_growth_q_min_pct",
        "quarters_to_check",
        "annual_revenue_gt",
    },
    "growth_bucket_2": {
        "price_gt",
        "avg_volume_gt",
        "eps_growth_q_min_pct",
        "rev_growth_q_min_pct",
        "quarters_to_check",
    },
    "tight_bases": {
        "high_52w_within_pct",
        "adr_min_pct",
        "above_ma",
        "range_days",
        "range_adr_mult_below",
        "volume_short_days",
        "volume_long_days",
    },
}

# Keys with these suffixes are thresholds and must be plain numbers.
_NUMERIC_SUFFIXES = ("_min", "_max", "_gt", "_below", "_pct", "_lookback")


class ConfigError(ValueError):
    """Raised when scans.yaml does not match the expected schema."""


@dataclass(frozen=True)
class ScanConfig:
    name: str
    enabled: bool
    phase: int
    slot: str
    action: str
    params: Mapping[str, Any]
    slots: tuple[str, ...] = ()  # every slot it runs in (`slot` is the first)

    def runs_in(self, slot: str) -> bool:
        return slot in (self.slots or (self.slot,))

    def __getitem__(self, key: str) -> Any:
        return self.params[key]


@dataclass(frozen=True)
class Schedule:
    timezone: str
    calendar: str
    windows_et: Mapping[str, tuple[dt.time, dt.time]]
    weekly_weekday: int  # Monday = 0


@dataclass(frozen=True)
class Config:
    version: int
    universe: Mapping[str, Any]
    proxies: Mapping[str, str]
    schedule: Schedule
    scans: Mapping[str, ScanConfig]
    market_light: Mapping[str, Any]
    watchlists: Mapping[str, Any]
    cats: Mapping[str, Any]
    breakout: Mapping[str, Any]
    epstudy: Mapping[str, Any]
    journal: Mapping[str, Any]
    history: Mapping[str, Any]
    outcomes: Mapping[str, Any]
    charts: Mapping[str, Any]
    sizing: Mapping[str, Any]
    context: Mapping[str, Any]
    ep_history: Mapping[str, Any]
    sec: Mapping[str, Any]
    exits: Mapping[str, Any]
    intraday_study: Mapping[str, Any]
    luk: Mapping[str, Any]
    minervini: Mapping[str, Any]
    report: Mapping[str, Any]
    stats: Mapping[str, Any]
    notify: Mapping[str, Any]
    qm_surf: Mapping[str, Any]
    htf: Mapping[str, Any]
    pocket_pivot: Mapping[str, Any]
    sec_bulk: Mapping[str, Any]
    grading: Mapping[str, Any]


_kept = Memo(keep=4)


def load_config(path: Path | str = DEFAULT_PATH) -> Config:
    with open(path, encoding="utf-8") as fh:
        raw = yaml.safe_load(fh)
    return parse_config(raw)


def current(path: Path | str = DEFAULT_PATH) -> Config:
    """`load_config`, kept until the file changes: reading it takes 0.3 s and the dashboard asks
    for it per stock."""
    return _kept.get((str(path), version(path)), lambda: load_config(path))


def parse_config(raw: Any) -> Config:
    _check_keys("top level", raw, TOP_LEVEL_KEYS)

    universe = raw["universe"]
    _check_keys("universe", universe, UNIVERSE_KEYS)
    _check_keys("universe.logged", universe["logged"], LOGGED_TIER_KEYS)
    _check_keys("universe.alert", universe["alert"], ALERT_TIER_KEYS)
    _check_numbers("universe.logged", universe["logged"])
    _check_numbers("universe.alert", universe["alert"])

    _check_keys("proxies", raw["proxies"], PROXY_KEYS)
    windows = {str(w) for w in raw["scans"].get("qm_gainers", {}).get("return_windows", [])}
    if not windows <= set(raw["proxies"]["returns"]):
        raise ConfigError(
            f"proxies.returns: missing windows {sorted(windows - set(raw['proxies']['returns']))}"
        )

    market_light = raw["market_light"]
    _check_keys("market_light", market_light, set(MARKET_LIGHT_KEYS))
    for section, keys in MARKET_LIGHT_KEYS.items():
        _check_keys(f"market_light.{section}", market_light[section], keys)
        _check_numbers(f"market_light.{section}", market_light[section])

    _check_keys("watchlists", raw["watchlists"], WATCHLIST_KEYS)
    unknown = set(raw["watchlists"]["ep_watch_sources"]) - SCAN_PARAM_KEYS.keys()
    if unknown:
        raise ConfigError(f"watchlists.ep_watch_sources: unknown scans {sorted(unknown)}")
    _check_keys("cats", raw["cats"], CATS_KEYS)
    _check_keys("breakout", raw["breakout"], BREAKOUT_KEYS)
    _check_numbers("breakout", raw["breakout"])
    _check_keys("epstudy", raw["epstudy"], EPSTUDY_KEYS)
    if "signal_id" not in raw["epstudy"]["columns"]:
        raise ConfigError("epstudy.columns: must include signal_id (used to skip duplicates)")
    _check_keys("journal", raw["journal"], JOURNAL_KEYS)
    _check_keys("history", raw["history"], HISTORY_KEYS)
    _check_keys("outcomes", raw["outcomes"], OUTCOME_KEYS)
    _check_keys("charts", raw["charts"], CHART_KEYS)
    _check_keys("sizing", raw["sizing"], SIZING_KEYS)
    _check_numbers("sizing", raw["sizing"])
    _check_keys("context", raw["context"], CONTEXT_KEYS)
    _check_keys("ep_history", raw["ep_history"], EP_HISTORY_KEYS)
    _check_keys("sec", raw["sec"], SEC_KEYS)
    _check_keys("exits", raw["exits"], EXIT_KEYS)
    _check_keys("intraday_study", raw["intraday_study"], INTRADAY_STUDY_KEYS)
    _check_keys("luk", raw["luk"], LUK_KEYS)
    _check_keys("minervini", raw["minervini"], MINERVINI_KEYS)
    _check_keys("report", raw["report"], REPORT_KEYS)
    _check_keys("stats", raw["stats"], STATS_KEYS)
    _check_keys("notify", raw["notify"], NOTIFY_KEYS)
    for section, keys in (
        ("qm_surf", QM_SURF_KEYS),
        ("htf", HTF_KEYS),
        ("pocket_pivot", POCKET_PIVOT_KEYS),
    ):
        _check_keys(section, raw[section], keys)
        _check_numbers(section, raw[section])
    _check_keys("sec_bulk", raw["sec_bulk"], SEC_BULK_KEYS)
    _check_grading(raw["grading"])

    return Config(
        version=raw["version"],
        universe=_freeze(universe),
        proxies=_freeze(raw["proxies"]),
        schedule=_parse_schedule(raw["schedule"]),
        scans=MappingProxyType(_parse_scans(raw["scans"])),
        market_light=_freeze(market_light),
        watchlists=_freeze(raw["watchlists"]),
        cats=_freeze(raw["cats"]),
        breakout=_freeze(raw["breakout"]),
        epstudy=_freeze(raw["epstudy"]),
        journal=_freeze(raw["journal"]),
        history=_freeze(raw["history"]),
        outcomes=_freeze(raw["outcomes"]),
        charts=_freeze(raw["charts"]),
        sizing=_freeze(raw["sizing"]),
        context=_freeze(raw["context"]),
        ep_history=_freeze(raw["ep_history"]),
        sec=_freeze(raw["sec"]),
        exits=_freeze(raw["exits"]),
        intraday_study=_freeze(raw["intraday_study"]),
        luk=_freeze(raw["luk"]),
        minervini=_freeze(raw["minervini"]),
        report=_freeze(raw["report"]),
        stats=_freeze(raw["stats"]),
        notify=_freeze(raw["notify"]),
        qm_surf=_freeze(raw["qm_surf"]),
        htf=_freeze(raw["htf"]),
        pocket_pivot=_freeze(raw["pocket_pivot"]),
        sec_bulk=_freeze(raw["sec_bulk"]),
        grading=_freeze(raw["grading"]),
    )


def _check_grading(raw: Any) -> None:
    """Study grades (Emil, 20 Oct 2026): the section's keys, every strategy's keys, and
    feature points that match their bucket edges (one more point than edges)."""
    _check_keys("grading", raw, GRADING_KEYS)
    _check_keys("grading.costs", raw["costs"], GRADING_COST_KEYS)
    _check_keys("grading.press", raw["press"], GRADING_PRESS_KEYS)
    _check_keys("grading.second_signal", raw["second_signal"], GRADING_SECOND_KEYS)
    for name, spec in raw["conditions"].items():
        if "feature" not in spec or not set(spec) - {"feature"} <= CONDITION_TESTS:
            raise ConfigError(f"grading.conditions.{name}: a feature and {sorted(CONDITION_TESTS)}")
    enabled = raw["quality_enabled"]
    if not isinstance(enabled, bool) and not (
        isinstance(enabled, list) and set(enabled) <= set(raw["quality"])
    ):
        raise ConfigError("grading.quality_enabled: true, false or a list of quality strategies")
    for name, rule in raw["quality"].items():
        own = isinstance(rule, dict) and "exit" in rule
        expected = GRADING_QUALITY_OWN_PLAN_KEYS if own else GRADING_QUALITY_KEYS
        core = {k: v for k, v in rule.items() if k not in GRADING_QUALITY_OPTIONAL_KEYS}
        _check_keys(f"grading.quality.{name}", core, expected)
        pace = rule.get("pace_b")
        if pace is not None:
            _check_keys(f"grading.quality.{name}.pace_b", pace, {"below", "entry", "no_earlier"})
            if not float(pace["below"]) > 0 or pace["entry"] not in rule["entries"].values():
                raise ConfigError(f"grading.quality.{name}.pace_b: a positive below, a plan entry")
            if pace["no_earlier"] not in raw["risk_mult"] or "w10_earlier" not in rule:
                raise ConfigError(
                    f"grading.quality.{name}.pace_b.no_earlier: a known grade, with w10_earlier"
                )
        up = rule.get("under_w40")
        if up is not None:
            _check_keys(f"grading.quality.{name}.under_w40", up, {"grade", "label", "mult"})
            if up["grade"] not in {g for _, g in rule["grades"]} or not float(up["mult"]) > 0:
                raise ConfigError(f"grading.quality.{name}.under_w40: one of its grades, mult > 0")
        off = rule.get("gainers_off")
        if off is not None and off not in raw["risk_mult"]:
            raise ConfigError(f"grading.quality.{name}.gainers_off: a known grade")
        w10 = rule.get("w10_earlier")
        if w10 is not None:
            where = f"grading.quality.{name}.w10_earlier"
            _check_keys(where, w10, {"entry", "days", "grades", "study"})
            _check_keys(f"{where}.grades", w10["grades"], set(W10_SIDES))
            _check_keys(f"{where}.study", w10["study"], set(W10_SIDES))
            ok = (
                w10["entry"] in rule["entries"].values()
                and int(w10["days"]) > 0
                and set(w10["grades"].values()) <= set(raw["risk_mult"])
                and all(isinstance(v, list) and len(v) == 3 for v in w10["study"].values())
            )
            if not ok:
                raise ConfigError(
                    f"{where}: one of its plans, days > 0, known grades, [trades, win %, R]"
                )
        for key, allowed in QUALITY_OWN_PLAN.items() if own else ():
            if rule[key] not in allowed:
                raise ConfigError(f"grading.quality.{name}.{key}: one of {sorted(allowed)}")
        unknown = set(rule["parts"]) - set(raw["conditions"])
        if unknown:
            raise ConfigError(f"grading.quality.{name}: unknown conditions {sorted(unknown)}")
    for name, rule in raw["strategies"].items():
        _check_keys(f"grading.strategies.{name}", rule, GRADING_STRATEGY_KEYS)
        for feature, spec in rule["features"].items():
            points = spec["points"]
            edges = spec.get("edges")
            if edges is not None and len(points) != len(edges) + 1:
                raise ConfigError(
                    f"grading.strategies.{name}.features.{feature}: "
                    f"{len(edges)} edges need {len(edges) + 1} points"
                )


def _parse_schedule(raw: Any) -> Schedule:
    _check_keys("schedule", raw, SCHEDULE_KEYS)
    windows = {}
    for slot, pair in raw["windows_et"].items():
        if slot not in SLOTS:
            raise ConfigError(f"schedule.windows_et: unknown slot {slot!r}")
        if not isinstance(pair, list) or len(pair) != 2:
            raise ConfigError(f"schedule.windows_et.{slot}: expected [start, end]")
        start, end = (dt.time.fromisoformat(t) for t in pair)
        if start >= end:
            raise ConfigError(f"schedule.windows_et.{slot}: start must be before end")
        windows[slot] = (start, end)
    if raw["weekly_day"] not in WEEKDAYS:
        raise ConfigError(f"schedule.weekly_day: {raw['weekly_day']!r} not in {WEEKDAYS}")
    return Schedule(
        timezone=raw["timezone"],
        calendar=raw["calendar"],
        windows_et=MappingProxyType(windows),
        weekly_weekday=WEEKDAYS.index(raw["weekly_day"]),
    )


def _parse_scans(raw: Any) -> dict[str, ScanConfig]:
    if not isinstance(raw, dict):
        raise ConfigError("scans: expected a mapping")
    unknown = raw.keys() - SCAN_PARAM_KEYS.keys()
    if unknown:
        raise ConfigError(f"scans: not in SPEC.md: {sorted(unknown)}")
    scans = {}
    for name, body in raw.items():
        if isinstance(body, dict):
            for key in SCAN_TEXT_KEYS & body.keys():
                if not isinstance(body[key], str):
                    raise ConfigError(f"scans.{name}.{key}: expected text")
            core = {k: v for k, v in body.items() if k not in SCAN_TEXT_KEYS}
        else:
            core = body
        _check_keys(f"scans.{name}", core, SCAN_COMMON_KEYS | SCAN_PARAM_KEYS[name])
        if not isinstance(body["enabled"], bool):
            raise ConfigError(f"scans.{name}.enabled: expected true/false")
        slots = tuple(body["slot"]) if isinstance(body["slot"], list) else (body["slot"],)
        for slot in slots:
            if slot not in SLOTS:
                raise ConfigError(f"scans.{name}.slot: {slot!r} not in {sorted(SLOTS)}")
        if body["action"] not in ACTIONS:
            raise ConfigError(f"scans.{name}.action: {body['action']!r} not in {sorted(ACTIONS)}")
        if "pm_gap_basis" in body and body["pm_gap_basis"] not in PM_GAP_COLUMNS:
            allowed = sorted(PM_GAP_COLUMNS)
            raise ConfigError(
                f"scans.{name}.pm_gap_basis: {body['pm_gap_basis']!r} not in {allowed}"
            )
        if body.get("up_count_rule", "stockbee_4pct") not in ("stockbee_4pct", "mb_up"):
            raise ConfigError(f"scans.{name}.up_count_rule: {body['up_count_rule']!r}")
        if "push_tier" in body and body["push_tier"] not in TIERS:
            raise ConfigError(f"scans.{name}.push_tier: {body['push_tier']!r} not in {TIERS}")
        params = {k: v for k, v in body.items() if k not in SCAN_COMMON_KEYS}
        _check_numbers(f"scans.{name}", params)
        scans[name] = ScanConfig(
            name=name,
            enabled=body["enabled"],
            phase=body["phase"],
            slot=slots[0],
            action=body["action"],
            params=_freeze(params),
            slots=slots,
        )
    return scans


def _check_keys(where: str, mapping: Any, expected: set[str]) -> None:
    if not isinstance(mapping, dict):
        raise ConfigError(f"{where}: expected a mapping")
    missing = expected - mapping.keys()
    unknown = mapping.keys() - expected
    if missing or unknown:
        raise ConfigError(
            f"{where}: missing keys {sorted(missing)}, unknown keys {sorted(unknown)}"
        )


def _check_numbers(where: str, mapping: Mapping[str, Any]) -> None:
    for key, value in mapping.items():
        if key.endswith(_NUMERIC_SUFFIXES) and (
            isinstance(value, bool) or not isinstance(value, int | float)
        ):
            raise ConfigError(f"{where}.{key}: expected a number, got {value!r}")


def _freeze(value: Any) -> Any:
    if isinstance(value, dict):
        return MappingProxyType({k: _freeze(v) for k, v in value.items()})
    if isinstance(value, list):
        return tuple(_freeze(v) for v in value)
    return value
