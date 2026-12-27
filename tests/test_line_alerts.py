"""Price alerts on a sloping line: where the line is each session, and the alert going with it."""

import datetime as dt
import importlib.util
from pathlib import Path

import pytest

from tests.test_api import data as base_data  # noqa: F401
from tests.test_api_pages import A, client, data  # noqa: F401
from trading_os import alerts
from trading_os.config import load_config

CFG = load_config()
S = CFG.schedule
FRI, MON, TUE = dt.date(2026, 6, 5), dt.date(2026, 6, 8), dt.date(2026, 6, 9)
ID = "00000000aa"


def line(p0, p1, log=False):
    return alerts.clean_line({"id": ID, "points": [p0, p1], "log": log}, S)


def test_the_line_climbs_per_session_not_per_day():
    up = line(("2026-06-04", 10), ("2026-06-05", 11))  # Thursday, Friday
    assert alerts.line_level(up, S, MON) == pytest.approx(12)  # the weekend takes no room
    assert alerts.line_level(up, S, TUE) == pytest.approx(13)
    assert alerts.line_level(up, S, dt.date(2026, 6, 3)) == pytest.approx(9)
    back = line(("2026-06-05", 11), ("2026-06-04", 10))  # drawn from right to left
    assert alerts.line_level(back, S, MON) == pytest.approx(12)
    log = line(("2026-06-04", 10), ("2026-06-05", 11), True)
    assert alerts.line_level(log, S, MON) == pytest.approx(12.1)  # 10 % a bar
    down = line(("2026-06-04", 2), ("2026-06-05", 1))
    assert alerts.line_level(down, S, MON) is None


@pytest.mark.parametrize(
    "points",
    [
        [("2026-06-05T10:00", 10), ("2026-06-05T11:00", 11)],
        [("2026-06-05", 10), ("2026-06-06", 11)],  # a Friday and its Saturday: one bar
        [("2026-06-04", 10), ("2026-06-05", 0)],
    ],
)
def test_no_alert_on_a_line_without_two_daily_bars(points):
    with pytest.raises(ValueError):
        alerts.clean_line({"id": ID, "points": points}, S)


def watch(tmp_path, session):
    path = Path(__file__).parents[1] / "scripts" / "alert_watch.py"
    spec = importlib.util.spec_from_file_location("alert_watch", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.watch_list(tmp_path, CFG, session)


def test_the_watcher_uses_the_sessions_own_price_and_says_it_is_your_line(tmp_path):
    up = line(("2026-06-04", 10), ("2026-06-05", 11))
    alerts.add(tmp_path, A, 11, "above", line=up)
    assert watch(tmp_path, MON)["level"].tolist() == [pytest.approx(12)]
    items = watch(tmp_path, TUE)
    assert alerts.hits(items, {A: 12.9}, set()).empty
    [hit] = alerts.hits(items, {A: 13.1}, set()).to_dict("records")
    assert alerts.message(hit, "now")[0] == f"🔔 {A} over your line at 13.00"
    # A line that has fallen to 0 never fires, whatever the price
    alerts.add(tmp_path, A, 1, "below", line=line(("2026-06-04", 2), ("2026-06-05", 1)))
    assert len(watch(tmp_path, MON)) == 1


def test_the_alert_goes_with_its_drawing(tmp_path):
    up = line(("2026-06-04", 10), ("2026-06-05", 11))
    one = alerts.add(tmp_path, A, 12, "above", "note", repeat="daily", line=up)
    alerts.add(tmp_path, A, 20, "above")  # an ordinary one is left alone
    moved = [["2026-06-04", 20.0], ["2026-06-05", 21.0]]
    assert alerts.follow(tmp_path, ID, up["points"], S, MON, 15) == 1
    assert len(alerts.events(tmp_path)) == 2  # the same place: nothing written
    alerts.follow(tmp_path, ID, moved, S, MON, 30)
    rows = {r["alert_id"]: r for r in alerts.current(tmp_path).to_dict("records")}
    assert rows[one]["level"] == 22 and rows[one]["direction"] == "below"  # now under the price
    assert (rows[one]["note"], rows[one]["repeat"]) == ("note", "daily")
    alerts.follow(tmp_path, ID, None, S, MON)
    assert one not in set(alerts.current(tmp_path)["alert_id"])
    assert len(alerts.current(tmp_path)) == 1


def test_the_api_sets_it_on_a_drawing_and_ends_it_with_the_drawing(data, client):  # noqa: F811
    at = f"/api/chart/{A}"
    points = [{"time": "2026-06-04", "price": 10}, {"time": "2026-06-05", "price": 10.01}]
    body = {"tool": "line", "points": points, "last": 5}
    assert client.put(f"{at}/drawings/{ID}", json=body).json()["alerts"] == 0
    flat = {"id": ID, "points": [[p["time"], p["price"]] for p in points]}
    out = client.post("/api/alerts", json={"ticker": A, "line": flat}).json()
    [a] = out["alerts"]
    assert a["line"]["id"] == ID and a["level"] > 10.01 and "your line, now" in a["text"]
    body["points"][1]["price"] = 10.02
    assert client.put(f"{at}/drawings/{ID}", json=body).json()["alerts"] == 1
    assert client.get("/api/alerts").json()["alerts"][0]["level"] > a["level"]
    assert client.delete(f"{at}/marks/{ID}").json()["alerts"] == 1
    assert client.get("/api/alerts").json()["alerts"] == []
