// The practice trade of a replay: bought or sold at a day's close with a stop. What became of it is
// worked out from the bars shown so far, so a step back takes a stop-out back too. Nothing is
// saved: not in the journal, not on the server.
import type { Candle } from "../api";

export type Side = "long" | "short";

export interface ReplayTrade {
  id: number;
  side: Side;
  day: string; // entered at this day's close
  entry: number;
  stop: number;
  exit: { day: string; price: number } | null; // closed by you
}

export interface Outcome {
  state: "open" | "stopped" | "closed";
  day: string; // the last day counted
  price: number;
  r: number;
  held: number; // sessions after the entry
}

type Bar = Pick<Candle, "time" | "open" | "low" | "high" | "close">;

/** null: a trade like this can't be; else why not. */
export function wrongStop(side: Side, entry: number, stop: number): string | null {
  if (!(stop > 0)) return "Give a stop.";
  if (side === "long" && stop >= entry) return "The stop must be under the entry.";
  if (side === "short" && stop <= entry) return "The stop must be over the entry.";
  return null;
}

/** How the trade stands on daily `bars` (oldest first, up to the replay's day); null before its
 * day. The stop fills at its price, or at the open when the day opened past it. No costs. */
export function outcome(t: ReplayTrade, bars: Bar[]): Outcome | null {
  const last = bars[bars.length - 1];
  if (!last || last.time < t.day) return null;
  const at = (state: Outcome["state"], day: string, price: number, held: number): Outcome => ({
    state, day, price, held, r: (price - t.entry) / (t.entry - t.stop),
  });
  let held = 0;
  let price = t.entry;
  for (const b of bars) {
    if (b.time <= t.day) continue;
    held += 1;
    if (t.side === "long" ? b.low <= t.stop : b.high >= t.stop) {
      const fill = t.side === "long" ? Math.min(b.open, t.stop) : Math.max(b.open, t.stop);
      return at("stopped", b.time, fill, held);
    }
    price = b.close;
    if (t.exit && b.time >= t.exit.day) break;
  }
  if (t.exit && last.time >= t.exit.day) return at("closed", t.exit.day, t.exit.price, held);
  return at("open", last.time, price, held);
}

export const signedR = (r: number) => `${r >= 0 ? "+" : "−"}${Math.abs(r).toFixed(1)}R`;

/** The day to ask the replay for when bar `i` is clicked: the bar's last day, so a clicked week
 * or month is whole. */
export function endOfBar(candles: Pick<Candle, "time">[], i: number, daily: boolean): string {
  const next = candles[i + 1];
  if (daily) return candles[i].time;
  const d = next ? new Date(`${next.time}T00:00:00Z`) : new Date();
  if (next) d.setUTCDate(d.getUTCDate() - 1);
  return d.toISOString().slice(0, 10);
}

/** A bar to start from: some history before it, and some days after it to play. */
export function randomBar(n: number, random: () => number = Math.random): number {
  const from = Math.min(60, Math.floor(n * 0.3));
  const to = Math.max(from + 1, n - Math.max(2, Math.min(40, Math.floor(n * 0.2))));
  return Math.min(n - 1, from + Math.floor(random() * (to - from)));
}
