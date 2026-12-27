"""Hand-computed examples of a trade's size and its risk on margin."""

import datetime as dt

import pytest
from fastapi.testclient import TestClient

from api.main import create_app
from tests.test_api import data as base_data  # noqa: F401
from tests.test_api_pages import A, account, client, data  # noqa: F401
from trading_os import plans, trade_size

ACCOUNT = (10_000, 1.0, 100.0)  # $10,000, 1 % a trade, at most the whole account in one stock


def size(*args, **kw):
    return trade_size.work_out(*ACCOUNT, *args, **kw)


def test_without_margin_the_position_stops_at_the_account():
    out = size("long", 50, 49)  # $100 risk / $1 = 100 shares = $5,000
    assert (out["shares"], out["position_usd"], out["risk_usd"]) == (100, 5000, 100)
    assert (out["borrowed_usd"], out["leverage"], out["capped"]) == (0, 0.5, False)
    assert out["warnings"] == []
    tight = size("long", 50, 49.75)  # 400 shares would be $20,000
    assert tight["shares"] == 200 and tight["capped"] and tight["risk_usd"] == 50


def test_on_margin_what_is_borrowed_the_interest_and_the_margin_call():
    out = size("long", 50, 49.75, margin=True, need_pct=40, rate_pct=7.3)
    assert out["shares"] == 400 and out["position_usd"] == 20_000 and not out["capped"]
    assert out["borrowed_usd"] == 10_000 and out["leverage"] == 2
    assert out["interest_day_usd"] == pytest.approx(2)  # 10,000 x 7.3 % / 365
    assert out["margin_needed_usd"] == 8000 and out["margin_free_usd"] == 2000
    # 400 x p - 10,000 borrowed = 40 % of 400 x p  ->  p = 10,000 / 240
    assert out["call_price"] == pytest.approx(41.6667, abs=1e-3)
    # A 30 % gap on twice the account is 60 % of it
    assert [g["pct"] for g in out["gaps"]] == [10, 20, 30]
    assert out["gaps"][2]["loss_usd"] == 6000 and out["gaps"][2]["loss_pct"] == 60


def test_open_positions_take_from_the_room_and_a_call_before_the_stop_is_said():
    # 10,000 / 50 % = 20,000 may be held, 12,000 is: 8,000 / 50 = 160 shares, not 400
    out = size("long", 50, 49.75, margin=True, need_pct=50, held_long=12_000)
    assert out["shares"] == 160 and out["capped"] and out["borrowed_usd"] == 10_000
    # At exactly the most, the call is at the entry itself: before the stop
    assert out["call_price"] == pytest.approx(50) and "before your stop" in out["warnings"][0]
    own = size("long", 50, 45, shares=500, need_pct=50)
    assert "Too big at 50% margin" in own["warnings"][0] and own["call_price"] is None
    assert "over your 1% a trade" in own["warnings"][1]
    full = size("long", 50, 49.75, margin=True, need_pct=50, held_long=20_000)
    assert full["shares"] == 0 and full["warnings"]


def test_a_short_borrows_shares_not_money():
    out = size("short", 50, 52, shares=300, need_pct=50)
    assert out["borrowed_usd"] == 0 and out["position_usd"] == 15_000 and out["risk_usd"] == 600
    # 10,000 - 300 (p - 50) = 50 % of 300 p  ->  p = 25,000 / 450
    assert out["call_price"] == pytest.approx(55.5556, abs=1e-3)
    assert trade_size.call_price(True, 50, 100, 10_000, 0, 0.5) is None  # nothing borrowed


@pytest.mark.parametrize("args", [("long", 50, 51), ("short", 50, 49), ("up", 50, 49)])
def test_a_stop_on_the_wrong_side_is_no_trade(args):
    with pytest.raises(ValueError):
        size(*args)


def test_the_order_kind_follows_the_price_and_the_line_reads_as_typed():
    kinds = [trade_size.order_kind(d, 50, x) for d in ("long", "short") for x in (49, 51)]
    assert kinds == ["stop", "limit", "limit", "stop"]
    assert trade_size.order_kind("long", 50, None) == "limit"
    line = trade_size.order_text("XX", "short", 10, "stop", 50, 0.5)
    assert line == "XX: Sell short 10 · Stop 50.00 · Day · stop loss 0.5000 GTC"


def test_the_routes_size_the_trade_and_save_the_plan(account, client):  # noqa: F811
    body = {"ticker": A, "direction": "long", "entry": 50, "stop": 49, "last": 48, "target": 52}
    out = client.post("/api/trade/size", json=body).json()
    assert out["usual_risk_pct"] == 0.5 and out["kind"] == "stop"
    assert out["shares"] <= 500 and f"{A}: Buy {out['shares']} · Stop 50.00" in out["order"]
    assert plans.load(account).empty  # looking saves nothing
    saved = client.post("/api/trade/plan", json=body | {"shares": 120}).json()
    row = plans.load(account).iloc[0]
    assert row["plan_id"] == saved["plan_id"] and row["shares"] == 120
    assert row["note"].startswith("chart: Stop, target 52.00")
    assert row["session_date"] >= dt.date.today() - dt.timedelta(days=1)
    assert client.post("/api/trade/size", json=body | {"stop": 51}).status_code == 400
    (account / "settings" / "account.yaml").unlink()
    none = TestClient(create_app(account)).post("/api/trade/size", json=body)
    assert none.status_code == 400 and "account.yaml" in none.json()["detail"]
