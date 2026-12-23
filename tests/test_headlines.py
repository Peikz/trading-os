"""Headlines job: a made-up news service behind the real client; nothing touches the network."""

import datetime as dt
from pathlib import Path

import pandas as pd
import pytest
import requests

from trading_os import headlines as hl
from trading_os.alpaca import AlpacaClient

SECRETS = ("Made-up headline", "QZTST", "http", "secret-body", "page_token", "2024-0")


def item(number: int, created: str, updated: str | None = None, symbols=("QZTST",)) -> dict:
    return {
        "id": number,
        "created_at": created,
        "updated_at": updated or created,
        "headline": f"Made-up headline {number}",
        "source": "benzinga",
        "symbols": list(symbols),
        "content": "secret-body",
        "summary": "secret-body",
        "author": "secret-body",
        "images": [],
    }


class Answer:
    def __init__(self, code: int, body=None):
        self.status_code, self.ok, self._body, self.text = code, code < 400, body, "secret-body"

    def json(self):
        return self._body


class Service:
    """Serves items whose update time is in the window, `size` a page. `faults` maps the number
    of a call (from 1) to an HTTP code or an exception."""

    def __init__(self, items=(), size=2, faults=None):
        self.items, self.size, self.faults, self.calls = list(items), size, faults or {}, []

    def get(self, url, params, headers, timeout):
        self.calls.append(dict(params))
        fault = self.faults.get(len(self.calls))
        if isinstance(fault, Exception):
            raise fault
        if fault:
            return Answer(fault)
        start, end = pd.Timestamp(params["start"]), pd.Timestamp(params["end"])
        found = [i for i in self.items if start <= pd.Timestamp(i["updated_at"]) <= end]
        at = int(params.get("page_token", 0))
        more = str(at + self.size) if at + self.size < len(found) else None
        return Answer(200, {"news": found[at : at + self.size], "next_page_token": more})


def client_of(service, naps=None) -> AlpacaClient:
    sleep = naps.append if naps is not None else lambda _: None
    return AlpacaClient("key", "secret", 1e9, session=service, sleep=sleep)


def run_fetch(service, todo, tmp_path, **kwargs):
    """fetch() with an upload that keeps the tables: (return code, name -> table)."""
    files: dict[str, pd.DataFrame] = {}

    def upload(path: Path) -> None:
        files[path.name] = pd.read_parquet(path)

    naps = kwargs.pop("naps", [])
    code = hl.fetch(
        client_of(service, naps), todo, tmp_path, upload, 300, sleep=naps.append, **kwargs
    )
    return code, files


JAN_FEB = hl.months("2024-01", "2024-02", dt.date(2024, 3, 9))


def test_months_are_cut_at_yesterday_and_the_open_one_is_marked():
    got = hl.months("2023-12", "", dt.date(2024, 2, 10))
    assert got == [
        ("headlines_2023-12.parquet", dt.date(2023, 12, 1), dt.date(2023, 12, 31)),
        ("headlines_2024-01.parquet", dt.date(2024, 1, 1), dt.date(2024, 1, 31)),
        ("headlines_2024-02_part.parquet", dt.date(2024, 2, 1), dt.date(2024, 2, 10)),
    ]
    whole = hl.months("2024-02", "2024-05", dt.date(2024, 2, 29))
    assert [name for name, *_ in whole] == ["headlines_2024-02.parquet"]


def test_yesterday_is_a_finished_utc_day():
    new_york = dt.timezone(dt.timedelta(hours=-5))
    # 19:30 in New York is already 00:30 UTC the next day, but too fresh for that day to count.
    assert hl.yesterday(dt.datetime(2024, 1, 9, 19, 30, tzinfo=new_york)) == dt.date(2024, 1, 8)
    assert hl.yesterday(dt.datetime(2024, 1, 9, 20, 30, tzinfo=new_york)) == dt.date(2024, 1, 9)


def test_all_pages_all_tickers_and_only_the_kept_fields():
    service = Service([item(n, f"2024-01-0{n}T12:00:00Z") for n in range(1, 6)])
    items, twice, calls = hl.window(client_of(service), dt.date(2024, 1, 1), dt.date(2024, 1, 31))
    assert (len(items), twice, calls) == (5, 0, 3)
    assert list(items) == hl.COLUMNS
    assert [c.get("page_token") for c in service.calls] == [None, "2", "4"]
    assert all("symbols" not in c and c["include_content"] == "false" for c in service.calls)


def test_a_duplicate_across_pages_is_kept_once_with_the_last_version():
    first, again = item(1, "2024-01-02T12:00:00Z"), item(1, "2024-01-02T12:00:00Z")
    again["headline"] = "changed"
    service = Service([first, item(2, "2024-01-03T12:00:00Z"), again])
    items, twice, _ = hl.window(client_of(service), dt.date(2024, 1, 1), dt.date(2024, 1, 31))
    assert twice == 1 and sorted(items["id"]) == [1, 2]
    assert items.set_index("id").loc[1, "headline"] == "changed"


def test_month_edges_follow_utc(tmp_path):
    service = Service(
        [
            item(1, "2024-01-31T23:59:59Z"),
            item(2, "2024-02-01T00:00:00Z"),
            item(3, "2024-01-31T19:30:00-05:00"),  # = 1 Feb 00:30 UTC
        ]
    )
    code, files = run_fetch(service, JAN_FEB, tmp_path)
    assert code == 0
    assert list(files["headlines_2024-01.parquet"]["id"]) == [1]
    february = files["headlines_2024-02.parquet"]
    assert list(february["id"]) == [2, 3]
    assert february["created_at"].iloc[1] == pd.Timestamp("2024-02-01T00:30Z")
    assert list(tmp_path.iterdir()) == []  # nothing is left on the runner


def test_a_month_that_breaks_off_is_not_uploaded_and_the_log_stays_clean(tmp_path, capsys):
    items = [item(n, f"2024-01-0{n}T12:00:00Z") for n in range(1, 4)]
    items += [item(n, f"2024-02-0{n}T12:00:00Z") for n in range(4, 8)]
    service = Service(items, faults={4: 403})  # January takes 2 calls, February breaks on page 2
    code, files = run_fetch(service, JAN_FEB, tmp_path)
    assert code == 1 and list(files) == ["headlines_2024-01.parquet"]
    log = capsys.readouterr()
    assert "stopped at 2 of 2 (HTTPError, HTTP 403)" in log.out
    assert not any(word in log.out + log.err for word in SECRETS)


def test_rate_limit_waits_then_goes_on_or_gives_up(tmp_path):
    items, naps = [item(1, "2024-01-02T12:00:00Z")], []
    code, files = run_fetch(Service(items, faults={1: 429}), JAN_FEB[:1], tmp_path, naps=naps)
    assert code == 0 and len(files) == 1 and 30 in naps
    service = Service(items, faults=dict.fromkeys(range(1, 99), 429))
    code, files = run_fetch(service, JAN_FEB, tmp_path)
    assert code == 1 and files == {} and len(service.calls) == 3


def test_server_and_connection_errors_are_retried_a_few_times(tmp_path, capsys):
    broken = requests.ConnectionError("http://x/?page_token=secret-body")
    items = [item(1, "2024-01-02T12:00:00Z")]
    code, files = run_fetch(Service(items, faults={1: 500, 2: broken}), JAN_FEB[:1], tmp_path)
    assert code == 0 and len(files) == 1
    service = Service(items, faults=dict.fromkeys(range(1, 99), broken))
    code, files = run_fetch(service, JAN_FEB, tmp_path)
    assert code == 1 and files == {} and len(service.calls) == hl.TRIES
    log = capsys.readouterr()
    assert not any(word in log.out + log.err for word in SECRETS)


@pytest.mark.parametrize("body", [{}, [], {"news": None}])
def test_an_answer_without_a_news_list_is_an_error(body):
    service = Service()
    service.get = lambda *args, **kwargs: Answer(200, body)
    with pytest.raises(ValueError):
        hl.window(client_of(service), dt.date(2024, 1, 1), dt.date(2024, 1, 2))


def test_a_repeating_page_token_is_an_error():
    service = Service()
    service.get = lambda *a, **k: Answer(200, {"news": [], "next_page_token": "same"})
    with pytest.raises(ValueError):
        hl.window(client_of(service), dt.date(2024, 1, 1), dt.date(2024, 1, 2))


def test_empty_month_is_not_saved_and_holes_are_counted(tmp_path, capsys):
    # January 2024 has 23 weekdays; two have an item, and the Saturday does not count.
    days = ("2024-01-02", "2024-01-03", "2024-01-06")
    service = Service([item(n, f"{day}T12:00:00Z") for n, day in enumerate(days)])
    code, files = run_fetch(service, JAN_FEB, tmp_path)
    log = capsys.readouterr().out
    assert code == 1 and list(files) == ["headlines_2024-01.parquet"]
    assert "21 weekdays without items" in log and "2 of 2: no items, not saved" in log


def test_out_of_time_stops_before_the_next_month(tmp_path, capsys):
    service = Service([item(1, "2024-01-02T12:00:00Z"), item(2, "2024-02-02T12:00:00Z")])
    ticks = iter([0, 10, 301 * 60])
    code, files = run_fetch(service, JAN_FEB, tmp_path, clock=lambda: next(ticks))
    assert code == 0 and list(files) == ["headlines_2024-01.parquet"]
    assert "1 months left" in capsys.readouterr().out


def test_count_logs_totals_only_and_estimates_the_fetch(capsys):
    # Sample days: 1 Dec 2015 and 257 days later, 14 Aug 2016; the period has 258 days.
    service = Service(
        [
            item(1, "2015-12-01T14:00:00Z", "2015-12-01T14:05:00Z"),  # 09:00 New York
            item(2, "2015-12-01T14:30:00Z", symbols=list("ABCDEF")),
            item(3, "2016-08-14T14:00:00Z", symbols=list("ABCDE")),  # 10:00 (summer time)
            item(4, "2016-08-14T15:00:00Z", "2016-08-14T15:00:01Z"),
        ]
    )
    got = hl.count(client_of(service), dt.date(2016, 8, 14), clock=lambda: 0.0)
    # 2 items a day x 258 days / 50 a page = 11 pages, plus 9 months.
    assert got == {"items": 4, "calls": 2, "estimate": 20, "minutes": 1}
    log = capsys.readouterr().out
    assert "update time differs 50.0%" in log and "over 1 minute later 25.0%" in log
    assert "more than 5 tickers 25.0%" in log and "by update 4, by creation 4" in log
    assert "09h 2, 10h 1, 11h 1" in log
    assert not any(word in log for word in (*SECRETS, "2015-", "2016-"))


def test_probe_changes_one_thing_at_a_time_and_an_empty_one_stops_the_check(capsys):
    service = Service()
    assert hl.check(client_of(service), ["QZTST"], ("2024-01-10",)) == 1
    first, *others = service.calls
    assert len(others) == 4  # no day was asked for after the empty probe
    for call in others:
        assert sum(first.get(k) != call.get(k) for k in first) == 1
    log = capsys.readouterr().out
    assert "stopped" in log and hl.PROBE[0] not in log


def test_check_finds_items_the_plain_request_leaves_out(capsys, monkeypatch):
    class Partial(Service):
        """Leaves item 2 out unless it is asked for by ticker."""

        def get(self, url, params, headers, timeout):
            wanted = params.get("symbols")
            keep = self.items
            self.items = [
                i
                for i in keep
                if (set(i["symbols"]) & set(wanted.split(",")) if wanted else i["id"] != 2)
            ]
            try:
                return super().get(url, params, headers, timeout)
            finally:
                self.items = keep

    items = [item(1, "2024-01-10T14:00:00Z"), item(2, "2024-01-10T15:00:00Z")]
    day = ("2024-01-10",)
    monkeypatch.setattr(hl, "PROBE", ("QZTST", "2024-01-07", "2024-01-10"))
    assert hl.check(client_of(Partial(items)), ["OTHER", "QZTST"], day) == 1
    log = capsys.readouterr().out
    assert "plain 1 (1 pages, 0 without a ticker), newest first 1, by ticker 2" in log
    assert "not in plain 1" in log and not any(word in log for word in SECRETS)
    assert hl.check(client_of(Service(items)), ["QZTST"], day) == 0


def test_main_skips_finished_months_and_refetches_the_open_one(tmp_path, monkeypatch):
    asked = []
    monkeypatch.setenv("ALPACA_API_KEY_ID", "key")
    monkeypatch.setenv("ALPACA_API_SECRET_KEY", "secret")
    monkeypatch.setattr(hl, "yesterday", lambda now: dt.date(2024, 3, 9))
    monkeypatch.setattr(hl, "fetch", lambda client, todo, *rest: asked.extend(todo) or 0)
    existing = tmp_path / "existing.txt"
    existing.write_text("headlines_2024-01.parquet\nheadlines_2024-03_part.parquet\n")
    args = ["fetch", "--first", "2024-01", "--last", "", "--existing", str(existing)]
    assert hl.main([*args, "--repo", "owner/data"]) == 0
    names = [name for name, *_ in asked]
    assert names == ["headlines_2024-02.parquet", "headlines_2024-03_part.parquet"]


def test_upload_failure_shows_no_output(monkeypatch, capfd):
    class Failed:
        returncode, stderr = 1, b"secret-body"

    calls = []
    monkeypatch.setattr(hl.subprocess, "run", lambda *a, **k: calls.append(k) or Failed())
    with pytest.raises(RuntimeError):
        hl.gh_upload("owner/data", "headlines", sleep=lambda _: None)(Path("x.parquet"))
    assert len(calls) == 3 and all(k["capture_output"] for k in calls)
    assert "secret-body" not in "".join(capfd.readouterr())
