"""The React dashboard's API (`api/main.py`) over a synthetic data repo. Synthetic data only:
the tickers are built from letters so no real symbol appears here."""

import datetime as dt

import pandas as pd
import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from api.main import create_app  # noqa: E402
from trading_os import remote_data, screens  # noqa: E402

A, B, C, D = ("".join([x, "Z", "Q", x]) for x in "WXYV")
SESSION = dt.date(2026, 10, 30)


def candidates() -> pd.DataFrame:
    base = {
        "tier": "alert",
        "plan_entry": 10.0,
        "plan_stop": 9.0,
        "plan_shares": 100,
        "plan_position_usd": 1000.0,
        "plan_risk_usd": 100.0,
        "plan_stop_basis": "day low",
    }
    rows = [
        {**base, "scan": "ep_ah", "ticker": A, "grade": "A", "grade_score": 0.4},
        {**base, "scan": "ep_ah", "ticker": B, "grade": "A+", "grade_score": 0.6},
        {**base, "scan": "ep_ah", "ticker": C, "grade": "C", "grade_score": -0.1},
        {**base, "scan": "ep_day", "ticker": D, "grade": "B", "tier": "log"},  # not pushed
    ]
    return pd.DataFrame(rows)


def universe() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "ticker": [A, B, C, D],
            "exchange": ["NASDAQ", "NYSE", "NASDAQ", "NYSE"],
            "sector": ["Tech", "Finance", "Tech", "Materials"],
            "industry": ["Software", "Banks", "Software", "Mining"],
            "float_shares": [5e7, 1e8, 2e7, 3e7],
            "earnings_date_next": pd.to_datetime(["2026-11-20"] * 4),
            "close": [10.0, 20.0, 30.0, 40.0],
            "adr20_pct": [5.0, 3.0, 8.0, 6.0],
            "rs_pct": [90, 50, 70, 99],
            "market_cap": [2e9, 5e8, 1e9, 3e9],
        }
    )


@pytest.fixture
def data(tmp_path, monkeypatch):
    year = tmp_path / "data" / "candidates" / "2026"
    year.mkdir(parents=True)
    candidates().to_parquet(year / f"{SESSION}_eod.parquet")
    (tmp_path / "data" / "universe" / "2026").mkdir(parents=True)
    universe().to_parquet(tmp_path / "data" / "universe" / "2026" / f"{SESSION}_eod.parquet")
    (tmp_path / "data" / "breadth" / "2026").mkdir(parents=True)
    breadth = {"session_date": SESSION, "qqq_light": "GREEN", "spy_close": 500.0,
               "spy_chg_pct": 0.5, "vix_close": 15.0, "vix_chg_pct": -2.0}  # fmt: skip
    pd.DataFrame([breadth]).to_parquet(
        tmp_path / "data" / "breadth" / "2026" / f"{SESSION}_eod.parquet"
    )
    # Daily bars: the compact bars-2y file in the cache, no GitHub call
    cache = tmp_path / "cache"
    (cache / "bars-2y").mkdir(parents=True)
    days = pd.bdate_range("2026-06-01", periods=80)
    bars = pd.DataFrame(
        {
            "ticker": A,
            "session_date": days.date,
            "open": [10 + i * 0.1 for i in range(80)],
            "high": [10.5 + i * 0.1 for i in range(80)],
            "low": [9.5 + i * 0.1 for i in range(80)],
            "close": [10.2 + i * 0.1 for i in range(80)],
            "volume": [1000 + i for i in range(80)],
        }
    )
    first = A[0]
    bars.to_parquet(cache / "bars-2y" / f"bars_2y_{SESSION}_{first}.parquet")
    monkeypatch.setattr(remote_data, "CACHE", cache)
    monkeypatch.setattr(remote_data, "fetch", lambda *a, **k: [])
    return tmp_path


@pytest.fixture
def client(data):
    return TestClient(create_app(data))


def test_runs_are_listed_newest_first_with_stable_ids(client):
    runs = client.get("/api/runs").json()
    assert [r["id"] for r in runs] == [f"{SESSION}_eod"]
    assert runs[0]["has_universe"] and runs[0]["has_breadth"]


def test_a_runs_scans_carry_their_grades_best_first(client):
    out = client.get(f"/api/runs/{SESSION}_eod/scans").json()["scans"]
    assert out["ep_ah"]["pushed"] and not out["ep_day"]["pushed"]
    assert [h["ticker"] for h in out["ep_ah"]["hits"]] == [B, A, C]
    assert [h["grade"] for h in out["ep_ah"]["hits"]] == ["A+", "A", "C"]
    assert client.get("/api/runs/1999-01-01_eod/scans").status_code == 404


def test_today_shows_the_graded_queue_and_hides_c(client):
    out = client.get("/api/today").json()
    assert [r["ticker"] for r in out["rows"]] == [B, A]
    assert out["hidden_c"] == 1
    row = out["rows"][0]
    assert row["exchange"] == "NYSE" and row["industry"] == "Banks"
    assert row["levels"] == {"entry": 10.0, "stop": 9.0}
    assert any("100 sh" in f for f in row["facts"])  # the plan: shares and risk
    assert {"label": "Industry", "value": "Banks"} in row["stats"]
    pushed = client.get("/api/today?scope=pushed").json()
    assert [r["ticker"] for r in pushed["rows"]] == [B, A, C]
    every = client.get("/api/today?scope=all").json()
    assert D in [r["ticker"] for r in every["rows"]]
    push = client.get(f"/api/today?t={C},{A}").json()  # a push link: its stocks, its order
    assert [r["ticker"] for r in push["rows"]] == [C, A]


def test_a_row_missing_plan_fields_still_shows(data):
    path = data / "data" / "candidates" / "2026" / f"{SESSION}_eod.parquet"
    odd = candidates().assign(grade_stat_trades=10.0, grade_stat_mean_r=0.1)  # no median, win %
    odd.to_parquet(path)
    out = TestClient(create_app(data)).get("/api/today").json()
    assert [r["ticker"] for r in out["rows"]] == [B, A]
    assert out["rows"][0]["facts"] == []


def test_market_tiles(client):
    tiles = {t["label"]: t for t in client.get("/api/market").json()["tiles"]}
    assert tiles["QQQ light"]["value"] == "🟢 GREEN"
    assert tiles["SPY"] == {"label": "SPY", "value": "500.00", "delta": "+0.5%"}
    assert tiles["IBD market"]["value"] == "n/a"  # no SPY history in this repo


def test_bars_with_moving_averages_and_weekly(client):
    out = client.get(f"/api/bars/{A}").json()
    assert len(out["candles"]) == 80
    assert out["candles"][0]["volume"] == 1000.0
    ma10 = next(line for line in out["lines"] if line["name"] == "MA 10")
    # MA 10 starts at the 10th bar: the mean of closes 10.2 .. 11.1
    assert ma10["pts"][0]["value"] == pytest.approx(10.65)
    assert len(ma10["pts"]) == 71
    weekly = client.get(f"/api/bars/{A}?tf=1W&indicators=MA%2010").json()
    assert len(weekly["candles"]) == 16
    assert client.get(f"/api/bars/{B}").json()["candles"] == []


def test_screener_all_stocks_and_scan_hits(client):
    meta = client.get("/api/screener/meta").json()
    assert set(meta["examples"]) == set(screens.EXAMPLES)
    assert meta["fields"]["adr20_pct"]["kind"] == "pct"
    body = {"filters": [{"field": "adr20_pct", "op": ">=", "value": 5}], "sort": "rs_pct"}
    out = client.post("/api/screener/run", json=body).json()
    assert [r["ticker"] for r in out["rows"]] == [D, A, C]  # by RS, highest first
    assert out["count"] == 3 and "ADR % (20d) >= 5" in out["summary"]
    hits = client.post(
        "/api/screener/run",
        json={**body, "source": "hits", "run": f"{SESSION}_eod", "scan": "ep_ah"},
    ).json()
    assert [r["ticker"] for r in hits["rows"]] == [A, C]  # best study grade first
    assert hits["rows"][0]["grade"] == "A"
    bad = client.post("/api/screener/run", json={"filters": [{"field": "nope", "op": ">="}]})
    assert bad.status_code == 400
    assert client.get("/api/screener/options/industry").json() == ["Banks", "Mining", "Software"]


def test_screens_save_and_delete_in_the_data_repo(client, data):
    spec = {"filters": [{"field": "close", "op": ">=", "value": 5}], "sort": "close"}
    assert "Mine" in client.put("/api/screens/Mine", json=spec).json()
    assert screens.load(data)["Mine"]["sort"] == "close"
    assert client.delete("/api/screens/Mine").json() == {}
    assert client.put("/api/screens/%20", json=spec).status_code == 400


def test_no_data_folder_is_a_clear_error(tmp_path):
    out = TestClient(create_app(tmp_path / "missing")).get("/api/runs")
    assert out.status_code == 503


def test_today_rows_carry_the_decision_and_why_and_the_next_scan(client):
    out = client.get("/api/today").json()
    row = out["rows"][0]  # an A+ without an entry rule: the study's plan, no time
    assert row["decision"]["text"] == "Buy by the study's plan"
    assert row["decision"]["session"] > str(SESSION)  # an EOD find trades the next session
    assert row["why"] == {"summary": None, "points": [], "lines": []}
    assert out["next_scan"] is None or out["next_scan"]["when"].count("New York") == 1


def test_market_carries_one_word_with_its_reasons(client):
    mood = client.get("/api/market").json()["mood"]
    assert mood["level"] == "amber" and mood["word"] == "Mixed market"  # green light, no IBD state
    assert mood["reasons"] == [{"level": "green", "text": "QQQ light is green."}]
    assert [q["label"] for q in mood["quotes"]] == ["SPY", "VIX"]


def test_sparks_give_many_stocks_last_candles(client):
    out = client.get(f"/api/sparks?t={A},{B}&n=20").json()
    assert len(out[A]) == 20 and set(out[A][0]) == {"time", "open", "high", "low", "close"}
    assert out[B] == []  # no bars for this one


def test_sparks_look_each_bars_file_up_once_and_keep_the_request_order(client, monkeypatch):
    from trading_os import board_data

    looked = []
    real = board_data.bars_file

    def counting(data_dir, ticker):
        looked.append(ticker[:1])
        return real(data_dir, ticker)

    monkeypatch.setattr(board_data, "bars_file", counting)
    url = f"/api/sparks?t={B},{A},{A.lower()},{C}&n=5"
    out = client.get(url).json()
    assert list(out) == [B, A, C]  # the request's order, no repeats
    assert len(out[A]) == 5
    assert sorted(looked) == sorted({B[:1], A[:1], C[:1]})  # one lookup per first letter
    client.get(url)
    assert len(looked) == 3  # remembered: the next call asks GitHub about nothing


def test_tickers_bars_reads_several_stocks_in_one_go(tmp_path):
    from trading_os import board_data

    days = [dt.date(2026, 10, d) for d in (26, 27, 28)]
    rows = [
        {"ticker": t, "session_date": d, "open": 1.0, "high": 2.0, "low": 0.5,
         "close": base + k, "volume": 10.0}
        for t, base in (("AAA", 1), ("BBB", 5))
        for k, d in enumerate(days)
    ]  # fmt: skip
    path = tmp_path / "bars.parquet"
    pd.DataFrame(rows).to_parquet(path)
    out = board_data.tickers_bars(path, ["BBB", "AAA", "CCC"])
    assert list(out["AAA"]["close"]) == [1, 2, 3] and list(out["BBB"]["close"]) == [5, 6, 7]
    assert out["CCC"].empty
    assert board_data.tickers_bars(None, ["AAA"])["AAA"].empty


def test_a_screen_over_one_of_your_lists(data, client):
    from trading_os import my_watchlists

    my_watchlists.add(data, "Leaders", [A, C])
    out = client.post(
        "/api/screener/run",
        json={"source": "list", "watchlist": "Leaders", "filters": [
            {"field": "adr20_pct", "op": ">=", "value": 6}]},
    ).json()  # fmt: skip
    assert out["tickers"] == [C] and out["count"] == 1
    every = client.post("/api/screener/run", json={"source": "list", "watchlist": "Leaders"}).json()
    assert sorted(every["tickers"]) == sorted([A, C])
    missing = client.post("/api/screener/run", json={"source": "list", "watchlist": "Nope"})
    assert missing.status_code == 200 and missing.json()["count"] == 0


def test_status_dot(client):
    out = client.get("/api/system/status").json()
    assert out["level"] in ("ok", "warn", "error") and out["text"]


# --- formulas (Dec 2026): A's close rises 0.1 a bar to 18.1, volume 1000..1079; B, C and D have
# no bars at all


def test_a_formula_filters_the_screener_and_adds_columns(client):
    body = {
        "filters": [],
        "formula": "C > AVGC20 AND V > V1",
        "columns": [
            {"name": "5 days", "formula": "C - C5"},
            {"name": "", "formula": "C > O"},
        ],
    }
    out = client.post("/api/screener/run", json=body).json()
    assert out["tickers"] == [A]
    assert out["rows"][0]["formula_0"] == pytest.approx(0.5, abs=1e-4)
    assert out["rows"][0]["formula_1"] is True
    assert out["formula_columns"] == [
        {"key": "formula_0", "name": "5 days", "yes_no": False},
        {"key": "formula_1", "name": "C > O", "yes_no": True},
    ]
    assert out["formula_note"].startswith("3 stocks have too little price history")
    # It narrows with the ordinary filters, and a column can be the sort
    body["filters"] = [{"field": "adr20_pct", "op": ">=", "value": 6}]
    assert client.post("/api/screener/run", json=body).json()["count"] == 0
    only = {"filters": [], "columns": body["columns"], "sort": "formula_0"}
    every = client.post("/api/screener/run", json=only).json()
    assert every["count"] == 4 and every["tickers"][0] == A
    assert every["rows"][1]["formula_0"] is None and every["rows"][1]["formula_1"] is None


def test_a_wrong_formula_says_why(client):
    for formula, words in (("C >", "too early"), ("C - O", "gives a number")):
        bad = client.post("/api/screener/run", json={"formula": formula})
        assert bad.status_code == 400 and words in bad.json()["detail"]
        assert client.put("/api/screens/x", json={"formula": formula}).status_code == 400
    check = client.get("/api/formula/check", params={"text": "C > O && V > 1"}).json()
    assert check == {"ok": False, "yes_no": False, "at": 6, "message": "Write AND instead of &&."}
    assert client.get("/api/formula/check", params={"text": "C - O"}).json()["ok"]
    assert all(e["text"] for e in client.get("/api/formula/help").json()["examples"])


def test_a_screen_keeps_its_formula_and_columns(client):
    spec = {"filters": [], "formula": " C > O ", "columns": [{"name": "Up", "formula": "C / C1"}]}
    saved = client.put("/api/screens/Mine", json=spec).json()["Mine"]
    assert saved["formula"] == "C > O"
    assert saved["columns"] == [{"name": "Up", "formula": "C / C1"}]
    plain = client.put("/api/screens/Plain", json={"filters": []}).json()["Plain"]
    assert set(plain) == {"filters", "sort", "descending"}  # as before


def test_the_chart_marks_the_bars_where_a_formula_was_true(client):
    url = f"/api/chart/{A}"
    out = client.get(url, params={"formula": "C >= 18", "hits": False, "fills": False}).json()
    dots = [m for m in out["markers"] if m["shape"] == "circle"]
    assert [m["time"] for m in dots] == [c["time"] for c in out["candles"][-2:]]
    assert out["formula"] == {"true": 2, "known": 80, "error": None}
    wrong = client.get(url, params={"formula": "C >"}).json()
    assert "too early" in wrong["formula"]["error"] and len(wrong["candles"]) == 80
    assert client.get(url).json()["formula"] is None
