"""Card note for EP signals with strong sales growth, tracked as holdout "H7". A note only:
it changes no grade, score, size, threshold or filter.

P1: revenue growth year over year at or above `MIN_YOY` in each of the last two quarters.
Quarter 0 is the quarter just reported (the one behind the EP), quarter 1 the one before.

The live values come from TradingView's quarterly history (`ctx_rev_growth_q` and
`ctx_rev_growth_q_prev`), so the card tag is a TradingView approximation. TradingView may not
have added the newest quarter yet at signal time (possible for the after-hours check); what
it has is stored as is. The holdout itself is judged later offline on SEC values.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any

import pandas as pd

MIN_YOY = 39.0
SCANS = ("ep_am", "ep_ah", "ep9m_pace")  # EP 10:30, EP-AH, EP9M
TAG = "📈 Sales +39 %+ y/y two quarters (H7, tracked, not a grade)"


def _num(v: Any) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return math.nan


def p1(q0: Any, q1: Any) -> bool:
    """Both quarters' y/y growth at or above the minimum; a missing quarter is False."""
    a, b = _num(q0), _num(q1)
    return bool(a >= MIN_YOY and b >= MIN_YOY)


def attach(results: Mapping[str, pd.DataFrame]) -> dict[str, pd.DataFrame]:
    """`rev_yoy_q0`, `rev_yoy_q1`, `magna_p1` on the EP hit frames that carry the quarterly
    growth; other frames go out unchanged."""
    out = {}
    for name, hits in results.items():
        if name not in SCANS or hits.empty or "ctx_rev_growth_q" not in hits:
            out[name] = hits
            continue
        q0 = pd.to_numeric(hits["ctx_rev_growth_q"], errors="coerce")
        prev = hits.get("ctx_rev_growth_q_prev")
        q1 = pd.to_numeric(
            prev if prev is not None else pd.Series(math.nan, index=hits.index), errors="coerce"
        )
        out[name] = hits.assign(
            rev_yoy_q0=q0,
            rev_yoy_q1=q1,
            magna_p1=[p1(a, b) for a, b in zip(q0, q1, strict=True)],
        )
    return out


def card_tag(row: Mapping[str, Any]) -> str | None:
    """The card line for a signal that passes P1 (setup names in `SCANS` only)."""
    scan = row.get("scan")
    if isinstance(scan, str) and scan not in SCANS:
        return None
    if row.get("magna_p1") is True or row.get("magna_p1") == 1:
        return TAG
    return None
