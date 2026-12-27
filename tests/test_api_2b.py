"""Phase 2b of the React dashboard's API (`api/chart.py`, `api/research.py`): the Chart page,
Research, Live results, System health, the Scans editor and Pull / Save & push, over a
synthetic data repo. Synthetic data only: the tickers are built from letters so no real
symbol appears here."""

import datetime as dt
import shutil

import pandas as pd
import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from api.main import create_app  # noqa: E402
from tests.test_api import SESSION, A, B, C  # noqa: E402
from tests.test_api import data as base_data  # noqa: E402, F401
from tests.test_api_pages import account, data  # noqa: E402, F401
from trading_os import chart_marks, health, plans, remote_data, stock_notes, timer  # noqa: E402
from trading_os.config import DEFAULT_PATH  # noqa: E402

DAYS = pd.bdate_range("2026-06-01", periods=80)


@pytest.fixture
def config(tmp_path):
    """A copy of the config, so the Scans editor never touches the real one."""
    path = tmp_path / "cfg" / "config" / "scans.yaml"
    path.parent.mkdir(parents=True)
    shutil.copy(DEFAULT_PATH, path)
    shutil.copy(timer.RUNS_PATH, path.parent / "runs.yaml")
    return path


@pytest.fixture
def client(data, config):  # noqa: F811
    return TestClient(create_app(data, config))


def test_the_chart_has_bars_lines_levels_and_fills(client):
    fill = {"date": "2026-06-10", "ticker": A, "side": "buy", "shares": 10, "price": 11.0}
    client.post("/api/journal/fills", json=fill)
    out = client.get(f"/api/chart/{A}?span=3M&lines=MA10,EMA21").json()
    assert len(out["candles"]) == 80 and out["candles"][0]["time"] == "2026-06-01"
    assert [x["name"] for x in out["lines"]] == ["MA 10", "EMA 21"]
    assert out["visible"] == {"from": out["candles"][-63]["time"], "to": out["candles"][-1]["time"]}
    [marker] = out["markers"]
    assert marker == {"time": "2026-06-10", "position": "belowBar", "shape": "arrowUp",
                      "color": "#3fb950", "text": "buy 11.00"}  # fmt: skip
    assert set(out["quick_anchors"]) == {"highest high", "lowest low", "year start"}
    assert out["tradingview"].endswith(f"NASDAQ%3A{A}")
    assert out["dates"][0] == out["candles"][-1]["time"]  # newest first, for the forms
    weekly = client.get(f"/api/chart/{A}?timeframe=Weekly").json()
    assert len(weekly["candles"]) == 16 and weekly["trend"] == []
    assert client.get("/api/chart/1x").status_code == 400


def test_the_chart_has_monthly_bars_like_streamlit(client):
    """Monthly on the Chart page (Emil, 4 Nov 2026): the API refused it with a 422."""
    fill = {"date": "2026-06-10", "ticker": A, "side": "buy", "shares": 10, "price": 11.0}
    client.post("/api/journal/fills", json=fill)
    out = client.get(f"/api/chart/{A}?timeframe=Monthly&anchors=year%20start")
    assert out.status_code == 200
    month = out.json()
    # 80 sessions from 1 June 2026: June, July, August and part of September
    assert [c["time"] for c in month["candles"]] == [
        "2026-06-01", "2026-07-01", "2026-08-03", "2026-09-01",
    ]  # fmt: skip
    june = month["candles"][0]  # opens 10.0, 22 sessions (closes 10.2 + 0.1 i)
    assert june["open"] == 10.0 and june["close"] == pytest.approx(10.2 + 0.1 * 21)
    assert june["volume"] == sum(1000 + i for i in range(22))
    [marker] = month["markers"]  # the June fill, on June's bar
    assert marker["time"] == "2026-06-01" and marker["text"] == "buy 11.00"
    assert month["avwaps"] == [] and month["trend"] == []  # daily bars only


def test_trend_lines_draw_move_and_erase(data, client):  # noqa: F811
    line = {"x0": "2026-06-01", "y0": 10.0, "x1": "2026-06-11", "y1": 11.0, "extend": True}
    mark_id = client.post(f"/api/chart/{A}/lines", json=line).json()["mark_id"]
    [trend] = client.get(f"/api/chart/{A}").json()["trend"]
    assert trend["id"] == mark_id and trend["pts"][0] == {"time": "2026-06-01", "value": 10.0}
    # Extended to the last bar: 1 over 8 sessions, so 79 sessions on it is 10 + 79 / 8
    assert trend["pts"][1]["time"] == "2026-09-18"
    assert trend["pts"][1]["value"] == pytest.approx(19.875)
    moved = {**line, "y1": 12.0, "label": "ignored"}
    new_id = client.put(f"/api/chart/{A}/lines/{mark_id}", json=moved).json()["mark_id"]
    [after] = client.get(f"/api/chart/{A}").json()["trend"]
    assert after["id"] == new_id != mark_id and after["y1"] == 12.0
    assert client.delete(f"/api/chart/{A}/marks/{new_id}").json()["removed"] == new_id
    assert client.get(f"/api/chart/{A}").json()["trend"] == []
    assert client.delete(f"/api/chart/{A}/marks/{new_id}").status_code == 404
    same_day = {**line, "x1": "2026-06-01"}
    assert client.post(f"/api/chart/{A}/lines", json=same_day).status_code == 400
    assert chart_marks.current(data, A).empty


def test_anchored_vwaps_quick_and_saved(client):
    quick = client.get(f"/api/chart/{A}?anchors=lowest%20low").json()
    assert [v["name"] for v in quick["avwaps"]] == ["AVWAP lowest low"]
    client.post(f"/api/chart/{A}/anchors", json={"day": "2026-07-01", "label": "base"})
    saved = client.get(f"/api/chart/{A}").json()
    [avwap] = saved["avwaps"]
    assert avwap["name"] == "AVWAP base" and avwap["pts"][0]["time"] == "2026-07-01"
    assert saved["marks"][0]["kind"] == "anchor"


def test_chart_notes_add_edit_delete_and_daily_notes(data, client):  # noqa: F811
    out = client.post(f"/api/chart/{A}/notes", json={"text": "first", "day": "2026-10-01"}).json()
    [note] = out["notes"]
    assert note["note_date"] == "2026-10-01" and note["edited"] is None
    body = {"text": "changed", "day": "2026-10-02"}
    edited = client.put(f"/api/chart/{A}/notes/{note['note_id']}", json=body).json()
    assert edited["notes"][0]["text"] == "changed"
    assert client.delete(f"/api/chart/{A}/notes/{note['note_id']}").json()["notes"] == []
    assert client.put(f"/api/chart/{A}/notes/nope", json=body).status_code == 404
    from trading_os import daily_notes

    daily_notes.add(data, f"watching ${A} and ${B}", dt.date(2026, 10, 3))
    [tagged] = client.get(f"/api/chart/{A}/notes").json()["daily"]
    assert tagged["also"] == [B]
    assert len(stock_notes.events(data)) == 3  # add, edit, remove: kept for good


def test_chart_picks_list_todays_hits_then_watchlists(client):
    client.post("/api/flags", json={"ticker": C})
    picks = client.get("/api/chart/picks").json()
    assert {p["ticker"] for p in picks} >= {A, B, C}
    assert picks[0]["where"].startswith("EP-AH")


# --- Research and Live results


def test_strategy_rules_how_tested_grades_and_notes(data, client):  # noqa: F811
    rules = client.get("/api/research/strategy-rules").json()
    assert rules["label"] == rules["labels"][0] and rules["rules"] and rules["settings"]
    other = client.get("/api/research/strategy-rules", params={"label": rules["labels"][-1]})
    assert other.json()["heading"].startswith(("Live scan", "Tested in the study only"))
    tested = client.get("/api/research/how-tested").json()
    assert tested["setups"] and "Size per grade" in tested["caption"]
    assert tested["write_up"] is None
    grades = client.get("/api/research/grades").json()
    assert [r["Grade"] for r in grades["sizes"]][:4] == ["A+++", "A++", "A+", "A"]
    assert grades["strategies"] and len(grades["costs"]) == 3
    (data / "docs" / "research").mkdir(parents=True)
    (data / "docs" / "research" / "2026-10-20-study.md").write_text("# A study\n")
    (data / "docs" / "research" / "how-we-test.md").write_text("# How\n")
    found = client.get("/api/research/notes").json()
    assert found["names"] == ["2026-10-20-study", "how-we-test"]
    assert found["text"] == "# A study\n"
    assert client.get("/api/research/how-tested").json()["write_up"] == "# How\n"


def history_rows() -> pd.DataFrame:
    rows = []
    for i, day in enumerate(DAYS[:20]):
        rows.append({
            "strategy": "mb_up" if i % 2 else "qm_gainers", "side": "long",
            "session_date": day.date(), "ticker": [A, B, C][i % 3], "entry": 10.0, "stop": 9.0,
            "stop_adr": 1.0, "close": 10.0 + i, "chg_pct": 1.0, "mkt_breadth_state": "strong",
            "mkt_qqq_trend": "up", "above_ma200": True, "pnl_1d": 1.0 - i % 3, "pnl_5d": 2.0,
            "pnl_21d": 3.0, "pnl_63d": 4.0, "r_5d": 0.5, "r_21d": 1.0 - i % 2, "r_63d": 1.5,
            "stop_hit_5d": False, "r_trail_ma20": 0.8, "r_trail_ema9": 0.4,
        })  # fmt: skip
    return pd.DataFrame(rows)


def test_history_filters_splits_and_events(data, client):  # noqa: F811
    build = data / "data" / "strategy_history" / "2026-10-30"
    build.mkdir(parents=True)
    history_rows().to_parquet(build / "all.parquet")
    body = {"period": "2y", "split": "year", "one": "mb_up"}
    out = client.post("/api/research/history", json=body).json()
    assert out["strategies"] == ["mb_up", "qm_gainers"] and out["count"] == 20
    assert out["split"] == "year" and "year" in out["summary"]["columns"]
    assert out["events"]["total"] == 10
    assert out["events"]["rows"][0]["session_date"] == str(DAYS[19].date())
    narrow = client.post("/api/research/history", json={"period": "2y", "strategies": ["mb_up"]})
    assert narrow.json()["count"] == 10
    event = client.get(
        "/api/research/history/event",
        params={"ticker": A, "day": "2026-07-01", "strategy": "mb_up", "period": "2y", "stop": 9},
    ).json()
    assert event["markers"][0]["text"] == "mb_up" and event["levels"][0]["name"] == "stop"
    assert len(event["candles"]) == 80  # 23 up to the day, 57 after (fewer than 63)


def test_unpublished_studies_say_so(client, monkeypatch):
    monkeypatch.setattr(remote_data, "fetch", lambda *a, **k: [])
    assert client.get("/api/research/entries").json() == {"published": False}
    assert client.get("/api/research/entries?period=2y").json() == {"published": False}
    assert client.get("/api/research/regime").json() == {"published": False}
    empty = client.post("/api/research/history", json={"period": "10y"}).json()
    assert empty["empty"] is True and empty["graded"]["summary"]["rows"] == []


def test_entries_two_years_published(client):
    folder = remote_data.CACHE / "intraday-2y"
    folder.mkdir(parents=True)
    summary = pd.DataFrame({
        "strategy": ["ep", "ep", "breakout"], "entry": ["open", "t_1030", "open"],
        "stop_rule": ["lod", "adr", "lod"], "trades": [120, 80, 60],
        "stopped_same_day%": [10.0, 5.0, 8.0], "R_hold_5d": [0.3, 0.5, 0.1],
        "win_hold_5d%": [50.0, 55.0, 40.0], "R_hold_21d": [0.4, 0.2, 0.0],
        "win_hold_21d%": [45.0, 50.0, 30.0],
    })  # fmt: skip
    summary.to_parquet(folder / "summary_none.parquet")
    out = client.get("/api/research/entries?period=2y&min_trades=70").json()
    assert out["splits"] == ["none"] and out["shown"] == ["hold_5d", "hold_21d"]
    assert out["table"]["total"] == 2  # the 60-trade group is under the minimum
    assert out["best"]["rows"]


def test_live_results(client):
    grades = client.get("/api/live/grades").json()  # the run's A+ / A / B, by their plan
    assert {r["grade"] for r in grades["compare"]["rows"]} == {"A+", "A", "B"}
    assert "too few trades yet" in grades["caption"] and grades["gaps"]["rows"] == []
    stats = client.get("/api/live/stats").json()
    assert stats["total"] == 0 and stats["table"]["rows"] == []
    assert client.get("/api/live/graded").json()["rows"] == []
    client.put("/api/grades/signal/sig-1", json={"grade": "A", "notes": "n"})
    [graded] = client.get("/api/live/graded").json()["rows"]
    assert graded["ref_id"] == "sig-1" and graded["ticker"] == B


# --- System health, Scans, Pull / Save & push


def test_system_health(client, monkeypatch):
    monkeypatch.setattr(health, "run_list", lambda *a, **k: pd.DataFrame())
    jobs = client.get("/api/system/jobs").json()
    assert jobs["grid"]["rows"] and "used_gb" in jobs["cache"]
    assert client.get("/api/system/github").json() == {"answered": False}
    assert client.post("/api/system/cache/clear").json()["message"].startswith("Emptied")


def test_validation_against_a_tradingview_export(data, client):  # noqa: F811
    runs = client.get("/api/system/validation/runs").json()
    assert runs["runs"][0]["id"] == f"{SESSION}_eod"
    body = {"run": f"{SESSION}_eod", "scan": "ep_day", "csv_text": f"Symbol\nNASDAQ:{A}\n"}
    out = client.post("/api/system/validation", json=body).json()
    assert out["total"] >= 1 and A in [r["ticker"] for r in out["rows"]]
    assert client.post("/api/system/validation", json={**body, "scan": "x"}).status_code == 400
    client.post("/api/system/validation/append", json=body)
    assert (data / "docs" / "validation.md").read_text().strip()


def test_runs_overview_form_and_a_checked_save(client, config, monkeypatch):
    runs = config.parent / "runs.yaml"
    real = timer.RUNS_PATH.read_text(encoding="utf-8")
    out = client.get("/api/timed-runs").json()
    assert {"pm", "eod", "weekly"} <= {n["key"] for n in out["names"]}
    assert out["started"] is False and out["note"].startswith("Saved here, but Commit & push")
    form = client.get("/api/timed-runs/pm/form").json()
    assert form["first"] == "07:17" and form["window"]
    same = client.post("/api/timed-runs/pm", json={"values": {"first": form["first"]}}).json()
    assert same == {"saved": False, "message": "Nothing changed.", "diff": ""}
    saved = client.post("/api/timed-runs/pm", json={"values": {"first": "07:20"}}).json()
    line = '+  - {key: pm, workflow: premarket.yml, name: Pre-market, at: "07:20"'
    assert saved["saved"] and line in saved["diff"]
    assert 'at: "07:20"' in runs.read_text() and timer.RUNS_PATH.read_text(encoding="utf-8") == real
    bad = client.post("/api/timed-runs/pm", json={"values": {"first": "09:30"}})
    assert bad.status_code == 400 and "outside its window" in bad.json()["detail"]
    assert client.get("/api/timed-runs/nope/form").status_code == 404
    assert client.post("/api/timed-runs/pm/commit").json()["ok"] is False
    monkeypatch.setattr(health, "run_list", lambda *a, **k: pd.DataFrame())
    assert client.get("/api/timed-runs?started=true").json()["started"] is False


def test_scans_table_form_and_a_checked_save(client, config):
    out = client.get("/api/scans").json()
    assert out["rows"] and out["writable"] is True and out["checkout"] is False
    assert out["note"].startswith("Saved here, but Commit & push")
    name = next(
        n["key"]
        for n in out["names"]
        if client.get(f"/api/scans/{n['key']}/form").json()["numbers"]
    )
    form = client.get(f"/api/scans/{name}/form").json()
    field = form["numbers"][0]
    same = client.post(f"/api/scans/{name}", json={"values": {field["key"]: field["value"]}})
    assert same.json() == {"saved": False, "message": "Nothing changed.", "diff": ""}
    before = config.read_text()
    bumped = field["value"] + 1
    saved = client.post(f"/api/scans/{name}", json={"values": {field["key"]: bumped}}).json()
    assert saved["saved"] and f"{field['key']}" in saved["diff"]
    assert config.read_text() != before  # the copy, never the real config
    committed = client.post(f"/api/scans/{name}/commit").json()
    assert committed["ok"] is False and "git checkout" in committed["message"]
    config.chmod(0o444)
    try:
        refused = client.post(f"/api/scans/{name}", json={"values": {field["key"]: bumped + 1}})
        assert refused.status_code == 409 or refused.json().get("saved") is not None
    finally:
        config.chmod(0o644)


def test_pull_and_save_push_report_git_errors(client):
    pulled = client.post("/api/sync/pull").json()
    assert pulled["ok"] is False and pulled["message"]
    pushed = client.post("/api/sync/push").json()
    assert set(pushed) == {"ok", "message"}


def test_strategy_rules_serialize_numpy_numbers():
    import numpy as np

    from api.serialize import scalar

    found = {"rows": [{"trades": np.int64(3), "mean_r": np.float64(0.5)}], "n": np.int32(2)}
    assert scalar(found) == {"rows": [{"trades": 3, "mean_r": 0.5}], "n": 2}


def test_a_comment_keeps_its_price_until_it_moves_to_another_day(client):  # noqa: F811
    body = {"text": "held here", "day": "2026-06-10", "price": 12.5}
    [note] = client.post(f"/api/chart/{A}/notes", json=body).json()["notes"]
    assert note["price"] == 12.5
    url = f"/api/chart/{A}/notes/{note['note_id']}"
    [same] = client.put(url, json={"text": "held twice", "day": "2026-06-10"}).json()["notes"]
    assert (same["text"], same["price"]) == ("held twice", 12.5)
    [moved] = client.put(url, json={"text": "held twice", "day": "2026-06-11"}).json()["notes"]
    assert moved["price"] is None
    assert client.post(f"/api/chart/{A}/notes", json=body | {"price": 0}).status_code == 422


def test_notes_from_before_comments_have_no_price(tmp_path):
    folder = stock_notes.folder(tmp_path) / "2026"
    folder.mkdir(parents=True)
    old = {"note_id": "n1", "action": "add", "ticker": A, "note_date": dt.date(2026, 6, 1),
           "text": "old", "saved_ts": pd.Timestamp("2026-06-01", tz="UTC")}  # fmt: skip
    pd.DataFrame([old]).to_parquet(folder / "a.parquet")
    assert stock_notes.current(tmp_path, A)["price"].isna().all()


def test_panes_under_the_price(client):  # noqa: F811
    query = "pane=rsi&pane=atr&pane=f:C%20%3E%20C1"
    out = client.get(f"/api/chart/{A}?{query}").json()
    rsi, atr, own = out["panes"]
    n = len(out["candles"])
    assert [len(p["values"]) for p in out["panes"]] == [n, n, n]
    assert rsi["guides"] == [30, 70] and rsi["values"][5] is None
    assert own["name"] == "C > C1" and set(own["values"]) <= {None, 0.0, 1.0}
    # ATR %, by hand: the average true range of the last 14 bars over the close
    c = out["candles"]
    true = [
        max(b["high"], a["close"]) - min(b["low"], a["close"])
        for a, b in zip(c[-15:-1], c[-14:], strict=True)
    ]
    want = 100 * sum(true) / 14 / c[-1]["close"]
    assert atr["values"][-1] == pytest.approx(want, rel=1e-4)
    wrong = client.get(f"/api/chart/{A}?pane=f:C%20%3E").json()["panes"][0]
    assert wrong["error"] and wrong["values"] == []
    assert client.get(f"/api/chart/{A}?pane=rs&pane=rsi&pane=atr&pane=macd").status_code == 422


def test_facts_for_a_stock_and_for_one_we_do_not_have(tmp_path):
    from trading_os import stock_facts

    folder = tmp_path / "data" / "short_interest"
    folder.mkdir(parents=True)
    si = {"ticker": [A], "si_date": ["2026-11-30"], "dtc": [3.5]}
    pd.DataFrame(si).to_parquet(folder / "2026-11-30.parquet")
    universe = pd.DataFrame(
        {"ticker": [A], "session_date": [dt.date(2026, 12, 22)], "rs_pct": [91.0],
         "fund_own": [0.62], "industry_rank": [4], "industry_of": [112],
         "earnings_date_next": [pd.Timestamp("2027-01-14")], "eps_growth_q": [float("nan")]}
    )  # fmt: skip
    out = stock_facts.facts(tmp_path, universe, A)
    got = {r["label"]: (r["value"], r["note"]) for g in out["groups"] for r in g["rows"]}
    assert out["known"] and out["session"] == "2026-12-22"
    assert got["RS (1-99)"] == (91.0, None)
    assert got["Held by funds"] == (62.0, None)
    assert got["Industry rank"] == (4.0, "of 112")
    assert got["Days to cover (shorts)"] == (3.5, "2026-11-30")
    assert got["Next report"] == ("2027-01-14", None)
    assert got["EPS, last quarter vs a year ago"] == (None, None)
    other = stock_facts.facts(tmp_path, universe, B)
    assert not other["known"] and other["session"] is None


def test_quarters_newest_first_with_the_growth_on_a_year(tmp_path, monkeypatch):
    from trading_os import stock_facts

    release = tmp_path / "sec-10y"
    release.mkdir()
    monkeypatch.setattr(stock_facts.chart_view, "release", lambda d, tag, p: tmp_path / tag)
    ends = [dt.date(2026, 3, 31), dt.date(2026, 6, 30)]
    pd.DataFrame(
        {"cik": 7, "fiscal_year": 2026, "fiscal_quarter": [1, 2], "period_end": ends,
         "filed": [dt.date(2026, 5, 1), dt.date(2026, 8, 1)], "eps": [0.2, 0.3],
         "eps_prior": [-0.1, 0.2], "revenue": [100.0, 150.0], "revenue_prior": [80.0, 100.0]}
    ).to_parquet(release / "quarterly.parquet")  # fmt: skip
    # The ticker was another company's until 2020: only today's owner counts
    pd.DataFrame(
        {"ticker": [A, A], "cik": pd.array([5, 7], dtype="Int64"),
         "valid_from": [None, dt.date(2021, 1, 1)], "valid_to": [dt.date(2020, 1, 1), None]}
    ).to_parquet(release / "ticker_cik.parquet")  # fmt: skip
    out = stock_facts.quarters(tmp_path, A)
    assert out["filed_to"] == "2026-08-01"
    assert [r["period_end"] for r in out["rows"]] == ["2026-06-30", "2026-03-31"]
    assert (out["rows"][0]["eps_growth"], out["rows"][0]["sales_growth"]) == (50.0, 50.0)
    assert out["rows"][1]["eps_growth"] is None  # a loss a year before: no percentage
    assert out["rows"][1]["sales_growth"] == 25.0
    assert stock_facts.quarters(tmp_path, B)["rows"] == []


def test_earnings_days_with_the_gap_the_move_and_the_quarter(tmp_path, monkeypatch):
    from trading_os import stock_facts

    release = tmp_path / "sec-10y"
    release.mkdir()
    monkeypatch.setattr(stock_facts.chart_view, "release", lambda d, tag, p: tmp_path / tag)
    pd.DataFrame(
        {"cik": 7, "fiscal_year": 2026, "fiscal_quarter": [2], "period_end": [dt.date(2026, 6, 30)],
         "filed": [dt.date(2026, 8, 5)], "eps": [0.3], "eps_prior": [0.2],
         "revenue": [150.0], "revenue_prior": [100.0]}
    ).to_parquet(release / "quarterly.parquet")  # fmt: skip
    pd.DataFrame(
        {"ticker": [A], "cik": pd.array([7], dtype="Int64"), "valid_from": None, "valid_to": None}
    ).to_parquet(release / "ticker_cik.parquet")
    days = [dt.date(2026, 8, 3), dt.date(2026, 8, 4), dt.date(2026, 8, 5), dt.date(2026, 11, 3)]
    pd.DataFrame(
        {"cik": [7, 7, 8], "reaction_session": [days[0], days[1], days[2]],
         "timing": "after-close"}
    ).to_parquet(release / "earnings_events.parquet")  # fmt: skip
    daily = pd.DataFrame(
        {"session_date": days, "open": [10, 11, 12, 12], "close": [10, 12, 12, 12.0]}
    )
    uni = pd.DataFrame({"ticker": [A], "earnings_date_last": [pd.Timestamp("2026-11-03")]})
    got = stock_facts.earnings(tmp_path, A, daily, uni)
    # The first bar has no close before it; another company's report isn't there
    assert [x["day"] for x in got] == ["2026-08-04", "2026-11-03"]
    assert (got[0]["gap_pct"], got[0]["move_pct"]) == (10.0, 20.0)
    assert (got[0]["quarter"], got[0]["eps_growth"], got[0]["sales_growth"]) == (
        "Q2 2026", 50.0, 50.0,
    )  # fmt: skip
    assert got[0]["filed"] == "2026-08-05"
    assert got[1]["move_pct"] is None  # TradingView's date: before or after the session, unknown
    assert stock_facts.earnings(tmp_path, B, daily, uni) == []


def test_drawings_are_saved_changed_and_deleted(data, client):  # noqa: F811
    at = f"/api/chart/{A}/drawings"
    body = {"tool": "hray", "points": [{"time": "2026-06-01", "price": 10.5}], "colour": "#4c8dff"}
    assert client.put(f"{at}/00000000aa", json=body).json()["mark_id"] == "00000000aa"
    [d] = client.get(at).json()
    assert d == {"id": "00000000aa", "extend": False, "label": "", **body}
    chart = client.get(f"/api/chart/{A}").json()
    assert chart["marks"] == [] and chart["trend"] == []  # a shape is not a line
    assert client.get(f"/api/chart/{A}/saved").json()[0]["text"] == (
        "Horizontal ray 2026-06-01 10.50"
    )
    assert client.put(f"{at}/00000000aa", json={**body, "points": []}).status_code == 400
    assert client.delete(f"/api/chart/{A}/marks/00000000aa").status_code == 200
    assert client.get(at).json() == []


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


def test_the_api_sets_it_on_a_drawing_and_ends_it_with_the_drawing(data, client):  # noqa: F811
    at = f"/api/chart/{A}"
    points = [{"time": "2026-06-04", "price": 10}, {"time": "2026-06-05", "price": 10.01}]
    body = {"tool": "line", "points": points, "last": 5}
    assert client.put(f"{at}/drawings/00000000aa", json=body).json()["alerts"] == 0
    flat = {"id": "00000000aa", "points": [[p["time"], p["price"]] for p in points]}
    out = client.post("/api/alerts", json={"ticker": A, "line": flat}).json()
    [a] = out["alerts"]
    assert a["line"]["id"] == "00000000aa" and a["level"] > 10.01 and "your line, now" in a["text"]
    body["points"][1]["price"] = 10.02
    assert client.put(f"{at}/drawings/00000000aa", json=body).json()["alerts"] == 1
    assert client.get("/api/alerts").json()["alerts"][0]["level"] > a["level"]
    assert client.delete(f"{at}/marks/00000000aa").json()["alerts"] == 1
    assert client.get("/api/alerts").json()["alerts"] == []
