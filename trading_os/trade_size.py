"""Size and risk of a trade drawn on the Chart, also when it is bought with borrowed money
(Emil, 27 Dec 2026). Arithmetic only: nothing is ordered, and nothing here says to use margin.

The account is the size in the data repo's settings/account.yaml, not Saxo's live balance. What
your open positions are worth counts too, at the last close.

- Shares: your risk per trade / the distance to the stop, at most `max_position_pct` of the
  account. With `margin` the limit is what can be held at the margin asked (`need_pct`).
- Borrowed: what all longs cost over the account. A short borrows shares, not money.
- Margin call: the price where the account's value falls to `need_pct` of everything held, if the
  other positions stay where they are. Brokers set the share per stock and can raise it.
- Gaps: a stop is no protection overnight; the loss when the stock opens 10, 20 or 30 % against
  the trade, past the stop.
"""

from __future__ import annotations

from typing import Any

from trading_os import plans

GAPS = (10, 20, 30)
NEED_PCT = 50.0  # the start value: check the stock's own in Saxo's order ticket
RATE_PCT = 8.0  # yearly, as in the portfolio study (portfolio_sim.margin_rate_pct)
ORDER_KINDS = {"market": "Market", "limit": "Limit", "stop": "Stop"}


def call_price(
    long: bool, entry: float, shares: int, account: float, others: float, need: float
) -> float | None:
    """The price where equity = `need` (a share, 0.5 = 50 %) of everything held. None when no
    price above 0 gets there."""
    if long:
        if need >= 1:
            return None
        price = (need * others + shares * entry - account) / (shares * (1 - need))
    else:
        price = (account + shares * entry - need * others) / (shares * (1 + need))
    return price if price > 0 else None


def work_out(
    account_usd: float,
    risk_pct: float,
    max_position_pct: float,
    direction: str,
    entry: float,
    stop: float,
    *,
    shares: int | None = None,
    margin: bool = False,
    need_pct: float = NEED_PCT,
    rate_pct: float = RATE_PCT,
    held_long: float = 0.0,
    held_short: float = 0.0,
) -> dict[str, Any]:
    """Every number of the trade, in USD. `shares`: your own count, else the suggested one.
    ValueError when there is no such trade."""
    long = direction == "long"
    if direction not in ("long", "short"):
        raise ValueError("The trade is long or short.")
    if not (entry > 0 and stop > 0) or (entry - stop) * (1 if long else -1) <= 0:
        raise ValueError("The stop must be on the losing side of the entry.")
    if not (account_usd > 0 and risk_pct > 0 and 0 < need_pct <= 100 and rate_pct >= 0):
        raise ValueError("The account, the risk and the margin must be above 0.")
    need, others = need_pct / 100, held_long + held_short
    room = max(0.0, account_usd / need - others)  # what more can be held at that margin
    cap_pct = room / account_usd * 100 if margin else max_position_pct
    sized = plans.shares_for(entry, stop, account_usd * risk_pct / 100, account_usd, cap_pct)
    suggested = sized["shares"] if sized else 0
    n = suggested if shares is None else int(shares)
    out: dict[str, Any] = {
        "direction": direction,
        "entry": entry,
        "stop": stop,
        "suggested": suggested,
        "capped": bool(sized and sized["capped"]) or not sized,
        "shares": n,
        "account_usd": account_usd,
        "others_usd": others,
    }
    if n <= 0:
        return out | {"warnings": ["No room for even one share at this risk."]}
    position = n * entry
    risk = n * abs(entry - stop)
    gross = others + position
    # Only what this and the other longs cost over the account is borrowed
    borrowed = max(0.0, held_long + (position if long else 0.0) - account_usd)
    call = call_price(long, entry, n, account_usd, others, need)
    stop_pct = abs(entry - stop) / entry * 100
    needed = need * gross
    warnings = []
    if needed > account_usd:
        warnings.append(
            f"Too big at {need_pct:g}% margin: this and your open positions need "
            f"${needed:,.0f}, the account is ${account_usd:,.0f}."
        )
    elif call is not None and (call >= stop if long else call <= stop):
        warnings.append(
            f"A margin call would come at {call:,.2f}, before your stop at {stop:,.2f}."
        )
    if shares is not None and risk > account_usd * risk_pct / 100 * 1.005:
        warnings.append(
            f"The stop loses {risk / account_usd * 100:.2f}% of the account, over your "
            f"{risk_pct:g}% a trade."
        )
    return out | {
        "position_usd": position,
        "position_pct": position / account_usd * 100,
        "risk_usd": risk,
        "risk_pct": risk / account_usd * 100,
        "stop_pct": stop_pct,
        "exposure_usd": gross,
        "leverage": gross / account_usd,
        "borrowed_usd": borrowed,
        "interest_day_usd": borrowed * rate_pct / 100 / 365,
        "margin_needed_usd": needed,
        "margin_free_usd": account_usd - needed,
        "call_price": None if needed > account_usd else call,
        "gaps": [
            {
                "pct": g,
                "loss_usd": position * g / 100,
                "loss_pct": position * g / account_usd,
                "wiped_out": position * g / 100 >= account_usd,
            }
            for g in GAPS
            if g > stop_pct
        ],
        "warnings": warnings,
    }


def order_kind(direction: str, entry: float, last: float | None) -> str:
    """How an entry at `entry` is ordered from where the price is: better than now waits as a
    limit, through the price as a stop order."""
    if last is None or entry == last:
        return "limit"
    return "stop" if (entry > last) == (direction == "long") else "limit"


def order_text(ticker: str, direction: str, shares: int, kind: str, entry: float, stop: float):
    """The order on one line, to type or paste into Saxo."""

    def price(x: float) -> str:
        return f"{x:.2f}" if x >= 1 else f"{x:.4f}"

    side = "Buy" if direction == "long" else "Sell short"
    at = "" if kind == "market" else f" {price(entry)}"
    return (
        f"{ticker}: {side} {shares} · {ORDER_KINDS[kind]}{at} · Day · stop loss {price(stop)} GTC"
    )
