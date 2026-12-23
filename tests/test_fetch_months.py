"""Several days of one delisted stock in one request: the same bars as one request per stock-day.
The real client runs on a made-up Alpaca that heeds `asof`, `start`, `end`, `limit` and pages."""

import datetime as dt

import numpy as np
import pandas as pd
import pytest

from trading_os import intraday_study as study
from trading_os.alpaca import AlpacaClient
from trading_os.keyed_bars import KeyedClient, fetch_months, month_requests, most_bars, plan_months

D = dt.date
NY = "America/New_York"
DAYS = [d.date() for d in pd.bdate_range("2020-02-03", "2020-04-30")]  # over the clock change
GONE = D(2020, 4, 16)
KEYS = {"QZOLD@2020-04-16": GONE, "THIN": D(2020, 4, 27)}
# (ticker, from, until, level, share of minutes that traded): QZOLD changed hands on 16 April
HOLDERS = [
    ("QZOLD", D(2016, 1, 1), GONE, 5.0, 1.0),
    ("QZOLD", GONE, D(2099, 1, 1), 90.0, 1.0),
    ("THIN", D(2016, 1, 1), D(2020, 4, 27), 7.0, 0.05),
]


def company(a, b, level, share, step):
    """Every bar the company ever had, 04:00-20:00 New York, with a price of its own per bar."""
    days = [d for d in DAYS if a <= d < b]
    minutes = pd.timedelta_range("4h", "19h59min", freq=f"{step}min")
    ts = pd.DatetimeIndex([pd.Timestamp(d) + m for d in days for m in minutes])
    ts = ts.tz_localize(NY).tz_convert("UTC")
    traded = np.random.default_rng(7).random(len(ts)) < share
    price = level + np.arange(len(ts)) / 1e5
    return ts[traded], price[traded]


BARS = {
    (n, s): company(a, b, x, share, s)
    for n, (_, a, b, x, share) in enumerate(HOLDERS)
    for s in (1, 5)
}


class Answer:
    ok, status_code = True, 200

    def __init__(self, body):
        self._body = body

    def json(self):
        return self._body


class Http:
    def __init__(self):
        self.calls = []

    def get(self, url, params, headers, timeout):
        self.calls.append(dict(params))
        (ticker,) = params["symbols"].split(",")
        day = D.fromisoformat(params["asof"]) if "asof" in params else D(2098, 1, 1)
        (n,) = [k for k, h in enumerate(HOLDERS) if h[0] == ticker and h[1] <= day < h[2]] or [None]
        if n is None:
            return Answer({"bars": {}})
        ts, price = BARS[n, int(params["timeframe"].removesuffix("Min"))]
        inside = (ts >= pd.Timestamp(params["start"])) & (ts <= pd.Timestamp(params["end"]))
        ts, price = ts[inside], price[inside]
        k, size = int(params.get("page_token", 0)), params["limit"]
        rows = [
            {"t": t.isoformat(), "o": p, "h": p, "l": p, "c": p, "v": 10, "n": 1, "vw": p}
            for t, p in zip(ts[k : k + size], price[k : k + size], strict=True)
        ]
        more = {"next_page_token": str(k + size)} if k + size < len(ts) else {}
        return Answer({"bars": {ticker: rows}, **more})


def client():
    http = Http()
    return AlpacaClient("k", "s", session=http, sleep=lambda _: None), http


def windows(seed):
    rng = np.random.default_rng(seed)
    rows = [
        {"session_date": d, "ticker": key, "group": group}
        for key in KEYS
        for d in DAYS[1:]
        for group in ("gap", "ep9m", "next_day")
        if rng.random() < (0.5 if seed else 1.0)
    ]
    return study.fetch_windows(pd.DataFrame(rows), DAYS)


def saved(folder):
    bars = pd.concat(pd.read_parquet(f) for f in folder.glob("*.parquet") if "asked" not in f.name)
    order = ["ticker", "session_date", "kind", "ts"]
    assert not bars.duplicated(order).any()
    return bars.sort_values(order).reset_index(drop=True)


@pytest.mark.parametrize("seed", [0, 1, 2])
def test_same_bars_as_one_request_per_stock_day(tmp_path, seed, capsys):
    asks = windows(seed)
    (per_day, a), (per_month, b) = client(), client()
    study.fetch(KeyedClient(per_day, KEYS), asks, tmp_path / "day")
    fetch_months(per_month, asks, KEYS, tmp_path / "month")
    pd.testing.assert_frame_equal(saved(tmp_path / "day"), saved(tmp_path / "month"))
    assert study.asked(tmp_path / "day") == study.asked(tmp_path / "month")
    assert len(b.calls) * 5 < len(a.calls)  # and pages are calls here
    assert any("page_token" in c for c in b.calls)
    assert "QZOLD" not in capsys.readouterr().out


def test_one_company_a_request_never_from_the_delisting_day_on(tmp_path):
    c, http = client()
    fetch_months(c, windows(0), KEYS, tmp_path)
    first = {"QZOLD": "2020-04-15", "THIN": "2020-04-24"}
    gone = {"QZOLD": GONE, "THIN": D(2020, 4, 27)}
    for call in http.calls:
        assert call["asof"] == first[call["symbols"]]
        assert pd.Timestamp(call["end"]) < pd.Timestamp(gone[call["symbols"]], tz=NY)
    bars = saved(tmp_path)
    old = bars[bars.ticker == "QZOLD@2020-04-16"]
    assert old.close.max() < 10 and old.ts.max() < pd.Timestamp(GONE, tz=NY)


def test_a_second_run_asks_nothing_again(tmp_path):
    c, http = client()
    fetch_months(c, windows(1), KEYS, tmp_path)
    n = len(http.calls)
    assert fetch_months(c, windows(1), KEYS, tmp_path) == {} and len(http.calls) == n


def test_most_bars_by_hand():
    def at(text):
        return pd.Timestamp(text, tz=NY)

    assert most_bars(at("2020-03-02 04:00"), at("2020-03-02 16:00"), 1) == 721
    assert most_bars(at("2020-03-02 04:00"), at("2020-03-02 16:00"), 5) == 145
    # Friday 16:00 to Monday 16:00: 240 + 721, nothing at the weekend
    assert most_bars(at("2020-03-06 16:00"), at("2020-03-09 16:00"), 1) == 961


def ask(day):
    at = [pd.Timestamp(f"{day} {t}", tz=NY).to_pydatetime() for t in ("04:00", "16:00")]
    return {"session_date": day, "kind": "day", "timeframe": "1Min", "start": at[0], "end": at[1]}


def test_far_days_get_requests_of_their_own():
    """2 and 31 March lie 22 sessions apart, up to 20,881 bars or 3 pages: two requests are less.
    2 and 13 March: up to 9 x 960 + 721 = 9,361 bars, one page."""
    far = pd.DataFrame([ask(D(2020, 3, 2)), ask(D(2020, 3, 31))])
    near = pd.DataFrame([ask(D(2020, 3, 2)), ask(D(2020, 3, 13))])
    assert [len(r["days"]) for r in month_requests(far, D(2021, 1, 1))] == [1, 1]
    assert [len(r["days"]) for r in month_requests(near, D(2021, 1, 1))] == [2]


def test_a_stock_without_a_key_stops():
    with pytest.raises(ValueError):
        list(plan_months(windows(0), {"THIN": D(2020, 4, 27)}, set()))
