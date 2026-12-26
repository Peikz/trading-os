// The replay on the Chart (Emil, 26 Dec 2026), after TradingView's Bar Replay: go back to a past
// day and step or play forward without seeing what comes. The server cuts the bars at the day, so
// the later ones are not even in the browser. Buy or sell at a day's close to practise; that is
// kept in the page only.
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { Candle, ChartData, ReplayAt } from "../../api";
import { endOfBar, outcome, randomBar, type ReplayTrade, type Side, signedR, wrongStop } from "../../replay/trade";
import { Icon } from "../../ui/Icon";
import { Segmented, typing } from "../../ui/kit";
import { barOf } from "./Comments";

const SPEEDS = [["1", "1×"], ["2", "2×"], ["5", "5×"]] as const;
type Speed = (typeof SPEEDS)[number][0];
const LONG = "#3fb950";
const SHORT = "#f85149";

/** `day` is kept by the page: the chart it asks for depends on it. */
export function useReplay(symbol: string, data: ChartData | null, day: string | null, setDay: (d: string | null) => void) {
  const [mode, setMode] = useState<"off" | "pick" | "on">("off");
  const [playing, setPlaying] = useState(false);
  const [speed, setSpeed] = useState<Speed>("1");
  const [trades, setTrades] = useState<ReplayTrade[]>([]);
  const stop = useCallback(() => {
    setMode("off");
    setDay(null);
    setPlaying(false);
    setTrades([]);
  }, [setDay]);
  useEffect(() => stop, [symbol, stop]); // another stock ends it
  const start = (d: string) => {
    setMode("on");
    setDay(d);
    setPlaying(false);
    setTrades([]);
  };

  const now: ReplayAt | null = mode === "on" && data?.ticker === symbol ? (data.replay ?? null) : null;
  const go = useCallback((to: string | null | undefined) => {
    if (to) setDay(to);
  }, [setDay]);
  // Playing waits for each day's answer before the next one's clock starts
  useEffect(() => {
    if (!playing || !now) return;
    if (!now.next) return setPlaying(false);
    const timer = setTimeout(() => go(now.next), 1000 / Number(speed));
    return () => clearTimeout(timer);
  }, [playing, now, speed, go]);

  const keys = useRef({ now, go, mode });
  keys.current = { now, go, mode };
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const k = keys.current;
      if (k.mode === "off" || typing(e) || e.ctrlKey || e.metaKey || e.altKey) return;
      if (k.mode === "pick") {
        if (e.key === "Escape") stop();
        return;
      }
      if (e.key === "ArrowRight" || e.key === "ArrowLeft") {
        setPlaying(false);
        k.go(e.key === "ArrowRight" ? k.now?.next : k.now?.prev);
      } else if (e.key === " " && !(e.target instanceof HTMLButtonElement)) setPlaying((p) => !p);
      else return;
      e.preventDefault();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [stop]);

  const days: Candle[] | undefined = now ? ((now.days as Candle[] | null) ?? data?.candles) : undefined;
  const seen = useMemo(
    () => (days ? trades.map((trade) => ({ trade, out: outcome(trade, days) })).filter((x) => x.out !== null) : []) as { trade: ReplayTrade; out: NonNullable<ReturnType<typeof outcome>> }[],
    [trades, days],
  );
  const last = days?.[days.length - 1];
  const enter = (side: Side, stopAt: number) =>
    last &&
    // Trades from a day you have stepped back over make way for this one
    setTrades((all) => [...all.filter((t) => t.day <= last.time), { id: Date.now(), side, day: last.time, entry: last.close, stop: stopAt, exit: null }]);
  const close = (id: number) => last && setTrades((all) => all.map((t) => (t.id === id ? { ...t, exit: { day: last.time, price: last.close } } : t)));

  /** The chart with the open trade's lines and every trade's arrows. */
  const shown = useMemo(() => {
    if (!data || !seen.length) return data;
    const levels = seen.filter((x) => x.out.state === "open").flatMap(({ trade }) => [
      { name: "entry", price: trade.entry, colour: "#2f81f7" },
      { name: "stop", price: trade.stop, colour: "#ef5350" },
    ]);
    const mark = (time: string, buy: boolean, text: string) => ({
      time: barOf(data.candles, time) ?? time, position: buy ? "belowBar" : "aboveBar", shape: buy ? "arrowUp" : "arrowDown", color: buy ? LONG : SHORT, text,
    });
    const markers = seen.flatMap(({ trade, out }) => [
      mark(trade.day, trade.side === "long", "in"),
      ...(out.state === "open" ? [] : [mark(out.day, trade.side === "short", "out")]),
    ]);
    return { ...data, levels: [...data.levels, ...levels], markers: [...data.markers, ...markers].sort((a, b) => (a.time < b.time ? -1 : a.time > b.time ? 1 : 0)) } as ChartData;
  }, [data, seen]);

  return {
    mode, day, now, playing, setPlaying, speed, setSpeed, go, start, stop, seen, last, enter, close, shown,
    pick: () => setMode("pick"),
  };
}
export type Replay = ReturnType<typeof useReplay>;

const longDay = (d: string) =>
  new Date(`${d}T00:00:00Z`).toLocaleDateString("en-GB", { weekday: "short", day: "numeric", month: "short", year: "numeric", timeZone: "UTC" });

/** Above the chart on a wide window, under it on a phone. */
export function ReplayBar({ r, candles, daily }: { r: Replay; candles: Candle[]; daily: boolean }) {
  if (r.mode === "off") return null;
  return (
    <section className="replay-bar" aria-label="Replay">
      {r.mode === "pick" ? <PickDay r={r} candles={candles} daily={daily} /> : <Playing r={r} />}
      <button type="button" className="replay-stop" onClick={r.stop}>
        {r.mode === "pick" ? "Cancel" : "Stop replay"}
      </button>
    </section>
  );
}

function PickDay({ r, candles, daily }: { r: Replay; candles: Candle[]; daily: boolean }) {
  const [day, setDay] = useState("");
  const first = candles[0]?.time;
  const last = candles[candles.length - 1]?.time;
  return (
    <>
      <span>Click the bar to start from, or</span>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          if (day) r.start(day);
        }}
      >
        <input type="date" aria-label="Start day" value={day} min={first} max={last} onChange={(e) => setDay(e.target.value)} />
        <button type="submit" disabled={!day}>Start</button>
      </form>
      <button type="button" disabled={candles.length < 3} onClick={() => r.start(endOfBar(candles, randomBar(candles.length), daily))}>
        Random day
      </button>
      <span className="grow" />
    </>
  );
}

function Playing({ r }: { r: Replay }) {
  const { now } = r;
  const step = (to: string | null | undefined) => {
    r.setPlaying(false);
    r.go(to);
  };
  return (
    <>
      <div className="replay-steps">
        <button type="button" className="icon-btn" aria-label="Step back" title="One bar back (←)" disabled={!now?.prev} onClick={() => step(now?.prev)}>
          <Icon name="left" />
        </button>
        <button type="button" className="icon-btn primary" aria-label={r.playing ? "Pause" : "Play"} title="Play and pause (space)" disabled={!now?.next} onClick={() => r.setPlaying(!r.playing)}>
          <Icon name={r.playing ? "pause" : "play"} />
        </button>
        <button type="button" className="icon-btn" aria-label="Step forward" title="One bar forward (→)" disabled={!now?.next} onClick={() => step(now?.next)}>
          <Icon name="right" />
        </button>
      </div>
      <Segmented label="Replay speed" options={SPEEDS} value={r.speed} onPick={r.setSpeed} />
      <b className="num replay-day" role="status">{now ? longDay(now.day) : "Loading…"}</b>
      {now && !now.next && <span className="muted">The newest day</span>}
      <span className="grow" />
      {now && <Trade r={r} />}
    </>
  );
}

function Trade({ r }: { r: Replay }) {
  const [draft, setDraft] = useState<{ side: Side; stop: string } | null>(null);
  const { seen, last } = r;
  if (!last) return null;
  const open = seen.find((x) => x.out.state === "open");
  const done = seen.filter((x) => x.out.state !== "open");
  const latest = done[done.length - 1];
  const begin = (side: Side) => {
    r.setPlaying(false);
    setDraft({ side, stop: (side === "long" ? last.low : last.high).toFixed(2) });
  };
  if (open) {
    const { trade, out } = open;
    return (
      <div className="replay-trade" role="group" aria-label="Practice trade">
        <span className="num">
          {trade.side === "long" ? "Bought" : "Sold"} {trade.entry.toFixed(2)}, stop {trade.stop.toFixed(2)}
        </span>
        <b className={`num ${out.r >= 0 ? "up" : "down"}`}>{signedR(out.r)}</b>
        <button type="button" onClick={() => r.close(trade.id)}>Close trade</button>
      </div>
    );
  }
  if (draft) {
    const wrong = wrongStop(draft.side, last.close, Number(draft.stop));
    return (
      <form
        className="replay-trade"
        aria-label="Practice trade"
        onSubmit={(e) => {
          e.preventDefault();
          if (wrong) return;
          r.enter(draft.side, Number(draft.stop));
          setDraft(null);
        }}
      >
        <span className="num">
          {draft.side === "long" ? "Buy" : "Sell"} at {last.close.toFixed(2)}
        </span>
        <label>
          Stop <input type="number" step="0.01" min="0" value={draft.stop} onChange={(e) => setDraft({ ...draft, stop: e.target.value })} />
        </label>
        <button type="submit" className="primary" disabled={!!wrong}>Start trade</button>
        <button type="button" className="ghost icon-btn" aria-label="No trade" onClick={() => setDraft(null)}>
          <Icon name="x" size={14} />
        </button>
        {wrong && <small className="error">{wrong}</small>}
      </form>
    );
  }
  return (
    <div className="replay-trade" role="group" aria-label="Practice trade">
      {latest && (
        <span className="num" title="In risks (R), without costs. Practice only: not in your journal.">
          {latest.out.state === "stopped" ? "Stopped out" : "Closed"} <b className={latest.out.r >= 0 ? "up" : "down"}>{signedR(latest.out.r)}</b>
          {done.length > 1 && ` · ${done.length} trades ${signedR(done.reduce((sum, x) => sum + x.out.r, 0))}`}
        </span>
      )}
      <button type="button" title="Practise a buy at this close" onClick={() => begin("long")}>Buy</button>
      <button type="button" title="Practise a short sale at this close" onClick={() => begin("short")}>Sell</button>
    </div>
  );
}
