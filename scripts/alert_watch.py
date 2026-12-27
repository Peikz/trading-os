"""Price-alert watcher (Emil, 22 Oct 2026): every minute of the regular session, live prices for
last close's BO-Watch and MA-surf pivots, your open positions' stops and your own dashboard
alerts with their conditions (RVOL, change, a moving average ...: `trading_os/alert_conditions.py`);
one push per event, to ntfy and Telegram (`trading_os/alerts.py`). The +2R add on open
EP/EP9M/Luk positions is switched off (`alerts.ADD_ALERT`). The Nasdaq rule of paper test H10
sends its entries and exits too, marked PAPER (`trading_os/nasdaq_paper.py`; Emil, 27 Dec 2026).
Runs on the PC for now, later on the
server: `scripts\\start_alerts.ps1`. Facts only; nothing places orders.

uv run python scripts/alert_watch.py --data-dir ../trading-os-data          # runs until stopped
uv run python scripts/alert_watch.py --data-dir ../trading-os-data --once   # one check now
uv run python scripts/alert_watch.py --data-dir data-repo --until 12:44      # GitHub Actions

On GitHub Actions (`alerts.yml`, Emil, 22 Oct 2026) the cron-job.org timer starts it twice a
session, 09:25-12:44 and 12:45-16:00 New York (a job may run at most 6 hours), with the keys
from the repo's secrets; the workflow commits what fired when the run ends.

Needs ALPACA_API_KEY_ID, ALPACA_API_SECRET_KEY and NTFY_TOPIC in the environment
(`scripts\\set_local_secrets.ps1`); TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID add Telegram.
Prints times and counts only.
"""

from __future__ import annotations

import argparse
import datetime as dt
import os
import time
from pathlib import Path

import pandas as pd

from trading_os import alert_conditions, alerts, clock, dashboard, nasdaq_paper, notify
from trading_os.alpaca import AlpacaClient
from trading_os.config import load_config
from trading_os.logsafe import status

OPEN, CLOSE = dt.time(9, 30), dt.time(16, 0)  # the regular session, New York
LATE = dt.timedelta(minutes=16)  # the free feed's consolidated bars are 15 minutes late
REFRESH_S = 300  # the watch list is rebuilt every 5 minutes (new alerts, a journal rebuild)


def last_close_candidates(data_dir: Path, cfg, session: dt.date) -> pd.DataFrame:
    last = clock.previous_session(cfg.schedule, session)
    path = Path(data_dir) / "data" / "candidates" / str(last.year) / f"{last}_eod.parquet"
    return pd.read_parquet(path) if path.exists() else pd.DataFrame()


def watch_list(data_dir: Path, cfg, session: dt.date) -> pd.DataFrame:
    positions = dashboard.latest_positions(data_dir)
    # A sloping line's price is another one each session
    own = alerts.on_session(alerts.current(data_dir, session), cfg.schedule, session)
    items = [
        alerts.pivot_items(last_close_candidates(data_dir, cfg, session), session),
        alerts.stop_items(positions, session),
        alerts.own_items(own, session),
    ]
    if alerts.ADD_ALERT:
        sessions = clock.sessions_back(cfg.schedule, session, 15)
        items.append(alerts.add_items(positions, session, sessions))
    return pd.concat(items, ignore_index=True)


def facts_of(client, session: dt.date, now: dt.datetime, prices: dict, history: dict) -> dict:
    """What the conditions ask of each ticker in `prices`. `now` is New York time. The daily bars
    are fetched once a session and kept in `history`."""
    new = sorted(t for t in prices if (session, t) not in history)
    midnight = dt.datetime.combine(session, dt.time(), dt.UTC)  # today's daily bar starts after it
    if new:
        start = midnight - dt.timedelta(days=420)
        daily = client.bars(new, "1Day", start, midnight, adjustment="split", feed="sip")
        for t in new:
            history[session, t] = daily[daily["ticker"] == t].sort_values("ts")
    opened = dt.datetime.combine(session, OPEN, now.tzinfo)
    cut = max(opened, (now - LATE).replace(second=0, microsecond=0))
    second = dt.timedelta(seconds=1)

    def minutes(start: dt.datetime, end: dt.datetime, feed: str) -> pd.DataFrame:
        span = (start.astimezone(dt.UTC), end.astimezone(dt.UTC))
        return client.bars(sorted(prices), "1Min", *span, adjustment="raw", feed=feed)

    late = minutes(opened, cut - second, "sip") if cut > opened else None
    live = minutes(cut, now, "iex") if now > cut else None
    known = [b for b in (late, live) if b is not None and len(b)]
    today = pd.concat(known, ignore_index=True) if known else history[session, min(prices)].iloc[:0]
    late = late if late is not None else today.iloc[:0]
    return {
        t: alert_conditions.facts(
            history[session, t],
            today[today["ticker"] == t].sort_values("ts"),
            late[late["ticker"] == t],
            price,
        )
        for t, price in prices.items()
    }


def with_conditions(
    client, session: dt.date, now: dt.datetime, found: pd.DataFrame, history: dict
) -> list[dict]:
    """The hits whose conditions are all true too, with what was seen (`seen`)."""
    asked = [(h, alert_conditions.load(h["conditions"])) for h in found.to_dict("records")]
    asked = [(h, cs) for h, cs in asked if alert_conditions.in_time(cs, now)]
    prices = {h["ticker"]: h["price"] for h, cs in asked if any(c["kind"] != "time" for c in cs)}
    facts = facts_of(client, session, now, prices, history) if prices else {}
    out = []
    for h, cs in asked:
        f = facts.get(h["ticker"], {})
        if all(alert_conditions.met(c, f, now) for c in cs):
            seen = [alert_conditions.seen(c, f, now) for c in cs if c["kind"] != "time"]
            out.append(h | {"seen": seen})
    return out


def check(
    data_dir: Path,
    cfg,
    client,
    session: dt.date,
    items: pd.DataFrame,
    push,
    now=None,
    history: dict | None = None,
) -> int:
    """One pass: prices, new hits, one push each. Returns how many fired. The add items wait
    until 15:45 New York (the study adds at the close). Alerts with conditions come last, so
    their bars never hold up or stop the others."""
    now = now or dt.datetime.now(dt.UTC)
    if len(items) and clock.ny_time(cfg.schedule, now).time() < alerts.ADD_FROM:
        items = items[items["kind"] != "add"]
    if items.empty:
        return 0
    prices = client.latest_prices(items["ticker"])
    found = alerts.hits(items, prices, alerts.fired_keys(data_dir, session))
    more = found["conditions"].fillna("") != "" if "conditions" in found else found["key"].isna()

    def fire(hit: dict) -> None:
        title, body = alerts.message(hit, clock.both_times(now))
        push(title, body)
        note = " · ".join([*(hit.get("seen") or []), *filter(None, [hit.get("note")])])
        level = None if pd.isna(hit["level"]) else hit["level"]
        done = hit | {"note": note, "level": level, "fired_ts": now.isoformat()}
        alerts.record(data_dir, session, done)
        if hit["kind"] == "mine" and hit.get("repeat") != "daily":
            alerts.end(data_dir, hit["key"].removeprefix("mine:"), action="fired")

    plain = found[~more].to_dict("records")
    for hit in plain:
        fire(hit)
    if not more.any():
        return len(plain)
    ny = clock.ny_time(cfg.schedule, now)
    try:
        rest = with_conditions(client, session, ny, found[more], {} if history is None else history)
    except Exception as exc:  # noqa: BLE001 - no bars this minute; try again the next one
        status(f"Alerts {ny:%H:%M} NY: conditions FAILED ({type(exc).__name__})")
        rest = []
    for hit in rest:
        fire(hit)
    return len(plain) + len(rest)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--data-dir", type=Path, default=os.environ.get("DATA_DIR"))
    parser.add_argument("--once", action="store_true", help="one check now, then stop")
    parser.add_argument("--no-push", action="store_true")
    parser.add_argument("--interval", type=float, default=60)
    parser.add_argument("--until", help="stop at this New York time, HH:MM (GitHub Actions)")
    args = parser.parse_args(argv)
    if args.data_dir is None:
        parser.error("--data-dir or DATA_DIR is required")
    keys = [os.environ.get(k, "") for k in ("ALPACA_API_KEY_ID", "ALPACA_API_SECRET_KEY")]
    topic = os.environ.get("NTFY_TOPIC", "")
    if not all(keys) or not (topic or args.no_push):
        print("Missing keys: run scripts\\set_local_secrets.ps1 first.")
        return 1
    cfg = load_config()
    client = AlpacaClient(*keys, per_minute=60)

    def push(title: str, body: str) -> None:
        if args.no_push:
            return
        message = notify.Message(f"Trading OS · {title}", body)
        # ntfy and Telegram, each on its own; nothing delivered: the alert stays unfired and
        # the next minute's check tries again.
        if not notify.push_all(cfg.notify["server"], topic, message):
            raise RuntimeError("no push channel delivered")

    until = dt.time.fromisoformat(args.until) if args.until else None
    history: dict = {}  # the daily bars behind the conditions, once a session
    nasdaq: dict = {}  # the paper rule's widths and the last half hour it looked at
    items, built = pd.DataFrame(), None  # None: build the list on the first pass
    while True:
        now = clock.ny_time(cfg.schedule, dt.datetime.now(dt.UTC))
        session = now.date()
        trading = clock.is_session(cfg.schedule, session)
        if until is not None and (now.time() >= until or not trading):
            status(f"Alerts {now:%H:%M} NY: {'no session today' if not trading else 'done'}")
            return 0
        live = trading and OPEN <= now.time() < CLOSE
        if live or args.once:
            if built is None or time.monotonic() - built > REFRESH_S:
                # Every 5 minutes: the data repo (last night's hits, alerts you added on the
                # dashboard, a journal rebuild), then the watch list from it.
                ok, _ = dashboard.pull(args.data_dir)
                if not ok:
                    status(f"Alerts {now:%H:%M} NY: data repo pull FAILED, using what is here")
                items, built = watch_list(args.data_dir, cfg, session), time.monotonic()
                kinds = items["kind"].value_counts().to_dict() if len(items) else {}
                status(f"Alerts {now:%H:%M} NY: watching {len(items)} {kinds}")
            try:
                n = check(args.data_dir, cfg, client, session, items, push, history=history)
                if n:
                    status(f"Alerts {now:%H:%M} NY: {n} sent")
            except Exception as exc:  # noqa: BLE001 - one missed minute; try the next one
                status(f"Alerts {now:%H:%M} NY: check FAILED ({type(exc).__name__})")
            if nasdaq_paper.ALERT and trading:  # after the stocks: it never holds them up
                try:
                    moment = dt.datetime.now(dt.UTC)
                    n = nasdaq_paper.check(
                        args.data_dir, cfg.schedule, client, session, moment, push, nasdaq
                    )
                    if n:
                        status(f"Alerts {now:%H:%M} NY: {n} paper sent")
                except Exception as exc:  # noqa: BLE001 - try again the next minute
                    status(f"Alerts {now:%H:%M} NY: paper rule FAILED ({type(exc).__name__})")
        if args.once:
            return 0
        time.sleep(args.interval if live else 60)


if __name__ == "__main__":
    raise SystemExit(main())
