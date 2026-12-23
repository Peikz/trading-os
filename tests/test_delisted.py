"""Missing delisted stocks: made-up companies and a made-up Alpaca that maps ticker + day."""

import numpy as np
import pandas as pd
import pytest
import requests

from trading_os import delisted as dl
from trading_os.alpaca import AlpacaClient

LIST_TIME = "2023-12-29T06:00:00Z"


def company(first: str, last: str, seed: int, drop: tuple[str, str] | None = None) -> pd.DataFrame:
    """Raw daily bars of one made-up company."""
    days = pd.bdate_range(first, last)
    if drop:
        days = days[(days < drop[0]) | (days > drop[1])]
    rng = np.random.default_rng(seed)
    close = np.round(20 + rng.normal(0, 0.2, len(days)).cumsum() * 0.2, 2)
    volume = rng.integers(10_000, 900_000, len(days)).astype(float)
    return pd.DataFrame({"session_date": days, "close": close, "volume": volume})


# (ticker, from, to, bars): who held a ticker when, and what that company traded.
OLD_X = company("2019-01-02", "2020-06-26", 1)
NEW_X = company("2020-07-01", "2023-12-28", 2)
RENAMED = company("2019-01-02", "2023-12-28", 3)  # OLDN until 2021-03-05, QZNEW after
HELD = company("2019-01-02", "2020-09-25", 4)
CRASH = company("2019-01-02", "2020-09-25", 5)
EARLY = company("2019-01-02", "2019-06-28", 6)
UNDATED = company("2019-01-02", "2020-10-30", 7)
HOLE = company("2019-01-02", "2020-09-25", 8, drop=("2019-08-01", "2019-12-31"))
TWICE = company("2019-01-02", "2020-09-25", 9)  # AAOLD until 2020-02-07, then ZZNEW, then gone
LIVELY = company("2019-01-02", "2023-12-28", 10)
FAR = pd.Timestamp("2099-01-01")
HOLDERS = [
    ("X", "2019-01-01", "2020-06-28", OLD_X),
    ("X", "2020-06-29", FAR, NEW_X),
    ("OLDN", "2019-01-01", "2021-03-07", RENAMED),
    ("QZNEW", "2021-03-08", FAR, RENAMED),
    ("HELD", "2019-01-01", FAR, HELD),
    ("CRASH", "2019-01-01", FAR, CRASH),
    ("EARLY", "2019-01-01", FAR, EARLY),
    ("UNDTD", "2019-01-01", FAR, UNDATED),
    ("HOLE", "2019-01-01", FAR, HOLE),
    ("AAOLD", "2019-01-01", "2020-02-09", TWICE),
    ("ZZNEW", "2020-02-10", FAR, TWICE),
    ("QZLIV", "2019-01-01", FAR, LIVELY),
]


class Alpaca:
    """Bars of the company that held the ticker on `asof`; "-" by ticker (its last holder)."""

    feed = "sip"

    def __init__(self, ignore_asof=False):
        self.calls, self.ignore_asof = [], ignore_asof

    def bars(self, symbols, timeframe, start, end, adjustment="all", asof=None):
        self.calls.append((tuple(symbols), adjustment, asof))
        frames = []
        for symbol in symbols:
            rows = [h for h in HOLDERS if h[0] == symbol]
            if asof != "-" and not self.ignore_asof:
                rows = [h for h in rows if pd.Timestamp(h[1]) <= pd.Timestamp(asof) <= h[2]]
            if not rows:
                continue
            b = rows[-1][3].copy()
            if adjustment == "all" and symbol == "CRASH":  # a split Alpaca missed
                b.loc[b.index[100:], "close"] *= 20
            b["ts"] = (b["session_date"] + pd.Timedelta(hours=5)).dt.tz_localize("UTC")
            b = b[(b["ts"] >= pd.Timestamp(start)) & (b["ts"] <= pd.Timestamp(end))]
            frames.append(b.assign(ticker=symbol))
        columns = ["ticker", "ts", "open", "high", "low", "close", "volume", "trades", "vwap"]
        if not frames:
            empty = pd.DataFrame(columns=columns)
            return empty.assign(ts=pd.to_datetime(empty["ts"], utc=True))
        out = pd.concat(frames, ignore_index=True)
        c = out["close"]
        return out.assign(open=c, high=c, low=c, vwap=c, trades=5)[columns]


HOLDERS = [(t, a, pd.Timestamp(b), c) for t, a, b, c in HOLDERS]


def massive_list() -> pd.DataFrame:
    rows = [
        # ticker, type, active, delisted_utc
        ("X", "CS", False, "2020-06-29T04:00:00Z"),
        ("OLDN", "CS", False, "2021-03-08T05:00:00Z"),
        ("QZNEW", "CS", True, None),
        ("HELD", "CS", False, "2020-09-28T04:00:00Z"),
        ("CRASH", "CS", False, "2020-09-28T04:00:00Z"),
        ("EARLY", "ADRC", False, "2020-09-28T04:00:00Z"),
        ("UNDTD", "CS", False, None),
        ("QZLIV", "CS", False, None),
        ("HOLE", "CS", False, "2020-09-28T04:00:00Z"),
        ("AAOLD", "CS", False, "2020-02-10T05:00:00Z"),
        ("ZZNEW", "CS", False, "2020-09-28T04:00:00Z"),
        ("NOBAR", "CS", False, "2020-09-28T04:00:00Z"),
        ("BRKa", "CS", False, "2020-09-28T04:00:00Z"),
        ("QZOLD", "CS", False, "2009-09-28T04:00:00Z"),
        ("QZFND", "ETF", False, "2020-09-28T04:00:00Z"),
        ("WHAT", None, False, "2020-09-28T04:00:00Z"),
    ]
    out = pd.DataFrame(rows, columns=["ticker", "type", "active", "delisted_utc"])
    return out.assign(cik="1", name="made up", last_updated_utc=LIST_TIME)


@pytest.fixture
def held(tmp_path):
    """The files we hold: HELD, QZNEW with its full history, and the new holder of X."""
    bars, raw = tmp_path / "bars", tmp_path / "raw"
    bars.mkdir()
    raw.mkdir()
    ours = {"HELD": HELD, "QZNEW": RENAMED, "X": NEW_X}
    allb = pd.concat([b.assign(ticker=t) for t, b in ours.items()])
    for year, part in allb.groupby(allb["session_date"].dt.year):
        part = part.assign(session_date=part["session_date"].dt.date)
        part.to_parquet(bars / f"{year}.parquet")
        part.rename(columns={"close": "raw_close", "volume": "raw_volume"}).astype(
            {"raw_close": "float32", "raw_volume": "float32"}
        ).to_parquet(raw / f"raw_{year}.parquet")
    return bars, raw


def read(folder, prefix):
    return pd.concat(pd.read_parquet(p) for p in sorted(folder.glob(f"{prefix}[0-9]*.parquet")))


def test_states_of_the_delisted_names(held):
    names = dl.delisted_names(massive_list())
    assert "QZFND" not in set(names["ticker"]) and "QZNEW" not in set(names["ticker"])
    state = dl.with_state(names, dl.last_bar_before(held[0], names)).set_index("ticker")["state"]
    assert state["HELD"] == "held"
    assert state["X"] == "missing"  # our bars under X start after this company was delisted
    assert state["UNDTD"] == "no_date" and state["QZOLD"] == "too_old"
    assert state["BRKa"] == "odd_shape"


def test_asof_is_the_last_weekday_before_the_delisting():
    assert dl.asof_day(pd.Timestamp("2020-06-29")) == pd.Timestamp("2020-06-26")  # a Monday
    assert dl.asof_day(pd.Timestamp("2020-07-01")) == pd.Timestamp("2020-06-30")


def test_fetch_end_to_end(held, tmp_path, capsys):
    client = Alpaca()
    counts = dl.fetch(client, massive_list(), *held, tmp_path / "out")
    names = pd.read_parquet(tmp_path / "out" / "names.parquet").set_index("ticker")
    assert names["verdict"].to_dict() == {
        "X": "new",
        "OLDN": "already_held",
        "HELD": "",
        "CRASH": "jump",
        "EARLY": "ends_early",
        "UNDTD": "new",
        "QZLIV": "still_trading",
        "HOLE": "new",
        "AAOLD": "renamed_new",
        "ZZNEW": "new",
        "NOBAR": "no_bars",
        "BRKa": "",
        "QZOLD": "",
    }
    assert counts["new"] == 4
    bars, raw = read(tmp_path / "out", "delisted_"), read(tmp_path / "out", "raw_delisted_")
    assert set(bars["ticker"]) == {"X", "UNDTD", "HOLE", "ZZNEW"} == set(raw["ticker"])
    # X is the first company only, cut at its delisting, never the later holder
    x = bars[bars["ticker"] == "X"]
    assert len(x) == len(OLD_X) and x["close"].tolist() == OLD_X["close"].tolist()
    assert set(x["series_id"]) == {"X@2020-06-29"}
    assert str(x["session_date"].max()) == "2020-06-26"
    # no date from Massive: the day after the last bar
    assert names.loc["UNDTD", "date_source"] == "last bar"
    assert names.loc["UNDTD", "delisted"] == pd.Timestamp("2020-10-31")
    # only the stretch after the hole
    assert str(bars.loc[bars["ticker"] == "HOLE", "session_date"].min()) == "2020-01-01"
    assert set(pd.read_parquet(tmp_path / "out" / "unclear.parquet")["ticker"]) == {
        "CRASH",
        "EARLY",
    }
    # adjusted bars are asked for only where the raw ones were accepted
    asked = {t for symbols, adj, _ in client.calls if adj == "all" for t in symbols}
    assert asked == {"X", "UNDTD", "HOLE", "ZZNEW", "CRASH"}
    # public log: counts only
    log = capsys.readouterr().out
    for ticker in set(names.index) - {"X", "QZOLD", "HELD"}:
        assert ticker not in log
    with pytest.raises(FileExistsError):
        dl.fetch(Alpaca(), massive_list(), *held, tmp_path / "out")


def test_other_bars_under_the_same_ticker_are_never_mixed(held, tmp_path):
    """Alpaca ignoring `asof` would hand us the later holder: the cut leaves nothing of it."""
    names = dl.delisted_names(massive_list())
    x = names[names["ticker"] == "X"]
    assert dl.fetch_names(Alpaca(ignore_asof=True), x, "raw").empty
    # and bars that differ from ours under the same ticker and days are refused
    raw = OLD_X.assign(ticker="HELD")
    held_name = names[names["ticker"] == "HELD"].assign(delisted=pd.Timestamp("2020-06-29"))
    assert dl.judge(held_name, raw, held[1])["HELD"] == "ticker_taken"


def test_a_series_partly_in_our_files_is_unclear(held):
    mixed = pd.concat([RENAMED.iloc[:60], OLD_X.iloc[60:300]]).assign(ticker="QZMIX")
    name = pd.DataFrame({"ticker": ["QZMIX"], "delisted": [mixed["session_date"].max()]})
    assert dl.judge(name, mixed, held[1])["QZMIX"] == "partly_held"  # 60 of 300 days


def test_two_equal_days_are_chance_three_are_not(held):
    for days, verdict in ((2, "new"), (3, "partly_held")):
        mixed = pd.concat([RENAMED.iloc[:days], OLD_X.iloc[days:40]]).assign(ticker="THIN")
        name = pd.DataFrame({"ticker": ["THIN"], "delisted": [mixed["session_date"].max()]})
        assert dl.judge(name, mixed, held[1])["THIN"] == verdict


def test_too_few_days_to_compare_is_unclear(held):
    short = OLD_X.iloc[:4].assign(ticker="QZSH")
    name = pd.DataFrame({"ticker": ["QZSH"], "delisted": [pd.Timestamp("2019-01-10")]})
    assert dl.judge(name, short, held[1])["QZSH"] == "too_short"


def test_adjusted_faults():
    days = pd.to_datetime(["2020-01-02", "2020-01-03", "2020-01-06"])
    raw = pd.concat(
        [pd.DataFrame({"ticker": t, "session_date": days}) for t in ("QZCR", "SPLT", "GAPS")]
    )
    # a real -85 % day stays (dropping it would flatter the data), a 12x jump does not
    closes = [10.0, 1.5, 1.4, 1.0, 12.0, 12.0, 5.0, np.nan, 5.0]
    adjusted = raw.assign(close=closes).dropna()
    assert dl.adjusted_faults(raw, adjusted).to_dict() == {"SPLT": "jump", "GAPS": "no_adjusted"}


def test_control_names_that_do_not_match_stop_the_fetch(held, tmp_path):
    for path in held[1].glob("*.parquet"):
        frame = pd.read_parquet(path)
        frame["raw_volume"] += 7
        frame.to_parquet(path)
    client = Alpaca()
    with pytest.raises(RuntimeError, match="control"):
        dl.fetch(client, massive_list(), *held, tmp_path / "out")
    assert {adj for _, adj, _ in client.calls} == {"raw"} and len(client.calls) == 1


def test_check_says_why_names_differ(held, capsys):
    raw_dir = held[1]
    days = HELD["session_date"]
    raw = pd.concat([HELD.assign(ticker="HELD"), RENAMED.assign(ticker="OLDN")])
    raw = pd.concat([raw, LIVELY.assign(ticker="QZLIV")], ignore_index=True)
    raw.loc[(raw["ticker"] == "HELD") & (raw["session_date"] == days[0]), "volume"] *= 1.005
    raw.loc[(raw["ticker"] == "HELD") & (raw["session_date"] == days[1]), "volume"] *= 3
    raw.loc[(raw["ticker"] == "HELD") & (raw["session_date"] == days[2]), "close"] += 1
    kinds = dl.day_kinds(raw, raw_dir)
    assert kinds.loc["HELD"].tolist() == [len(HELD) - 3, 0, 1, 1, 1, 0]
    assert kinds.loc["OLDN", "other_ticker"] == len(RENAMED)
    assert kinds.loc["QZLIV", "not_ours"] == len(LIVELY)

    names = pd.DataFrame(
        {
            "ticker": ["HELD", "OLDN", "AAOLD"],
            "delisted": pd.to_datetime(["2020-09-28", "2021-03-08", "2020-02-10"]),
            "state": ["held", "missing", "missing"],
            "verdict": ["", "already_held", "renamed_new"],
        }
    )
    got = dl.check(Alpaca(), names, raw_dir)
    assert got["held"]["names_that_differ"] == 0 and got["held"]["days"]["equal"] == len(HELD)
    assert got["already_held"]["names_covered_95"] == 1
    assert got["renamed_new"]["main_reason"] == {"not_ours": 1}
    log = capsys.readouterr().out
    assert not any(word in log for word in ("HELD", "OLDN", "AAOLD", "2020-", "2021-"))


def test_iex_fallback_and_server_errors():
    names, waits = [["X"], pd.Timestamp("2020-06-29"), "raw", "2020-06-26"], []
    iex = Alpaca()
    iex.feed = "iex"
    with pytest.raises(RuntimeError, match="SIP"):
        dl.fetch_bars(iex, *names)

    class Shaky(Alpaca):
        def __init__(self, code, fails):
            super().__init__()
            self.code, self.fails = code, fails

        def bars(self, *args, **kwargs):
            if self.fails:
                self.fails -= 1
                response = requests.Response()
                response.status_code = self.code
                raise requests.HTTPError("down", response=response)
            return super().bars(*args, **kwargs)

    assert len(dl.fetch_bars(Shaky(502, 2), *names, sleep=waits.append)) == len(OLD_X)
    assert waits == [30, 30]
    with pytest.raises(requests.HTTPError):
        dl.fetch_bars(Shaky(502, 3), *names, sleep=waits.append)
    with pytest.raises(requests.HTTPError):
        dl.fetch_bars(Shaky(401, 1), *names, sleep=waits.append)
    assert len(waits) == 4  # a refused key is not tried again


def test_asof_reaches_the_request_also_after_a_split_batch():
    class Http:
        calls = []

        def get(self, url, params, headers, timeout):
            self.calls.append(dict(params))
            response = requests.Response()
            bad = "QZBAD" in params["symbols"].split(",")
            response.status_code = 400 if bad else 200
            response._content = b'{"bars": {}}'
            return response

    http = Http()
    client = AlpacaClient("id", "secret", 1e9, session=http, sleep=lambda s: None)
    day = pd.Timestamp("2020-01-02").to_pydatetime()
    client.bars(["QZQA", "QZBAD", "QZQC"], "1Day", day, day, adjustment="raw", asof="2020-01-01")
    assert len(http.calls) > 1 and {c["asof"] for c in http.calls} == {"2020-01-01"}
    client.bars(["QZQA"], "1Day", day, day)
    assert "asof" not in http.calls[-1]  # the other jobs' requests stay as they were


def test_count_logs_counts_only(held, capsys):
    class Lists:
        def assets(self, which):
            if which == "active":
                return [{"symbol": "QZNEW", "exchange": "NYSE"}, {"symbol": "EARLY"}]
            return [
                {"symbol": "HELD", "exchange": "NASDAQ"},
                {"symbol": "X", "exchange": "OTC"},
                {"symbol": "CRASH", "exchange": ""},
                {"symbol": "UNDTD", "exchange": None},
                {"symbol": "QZNEW", "exchange": "OTC"},
                {"symbol": "GHOST", "exchange": "NYSE"},
                {"symbol": "12345CUSIP", "exchange": "OTC"},
            ]

    got = dl.count(Lists(), massive_list(), held[0])
    assert got["inactive"] == 7
    assert got["inactive_by_exchange"] == {"OTC": 3, "NASDAQ": 1, "(empty)": 2, "NYSE": 1}
    assert got["stock_shape_by_exchange"]["OTC"] == 2
    assert got["place_by_state"]["held"] == {"NASDAQ": 1}
    # missing: X, OLDN, CRASH, EARLY, HOLE, AAOLD, ZZNEW, NOBAR
    assert got["place_by_state"]["missing"] == {
        "not on Alpaca's lists": 5,
        "OTC": 1,
        "(empty)": 1,
        "active list only": 1,
    }
    assert got["place_by_state"]["no_date"] == {"(empty)": 1, "not on Alpaca's lists": 1}
    assert got["by_year"] == {2020: {"missing": 7, "held": 1}, 2021: {"missing": 1}}
    assert got["inactive_but_listed_today"] == 1  # QZNEW
    assert got["inactive_unknown_to_massive"] == 1  # GHOST
    assert got["untyped_since_first_day"] == 1  # WHAT
    # (4 delisting days + 2 undated names) x 2, 14,438 bars / 10,000 x 2, 100 controls
    assert got["requests"] == 114
    log = capsys.readouterr().out
    assert "QZNEW" not in log and "GHOST" not in log and "CRASH" not in log
