// Volume at price (27 Dec 2026): how many shares traded at each price over the bars in view, as
// bars from the chart's right edge. A bar's shares are spread evenly over its low to its high, so
// it is an estimate on daily bars and closer on minute bars.
import type { IChartApi, ISeriesApi, ISeriesPrimitive, ISeriesPrimitivePaneView, Time } from "lightweight-charts";
import type { Candle } from "../api";
import { T } from "./chartTheme";

type Bar = Pick<Candle, "high" | "low" | "volume">;
export interface Profile {
  low: number;
  step: number;
  rows: number[];
  /** The row most shares traded in. */
  top: number;
}

export const ROWS = 48;
const SHARE = 0.22; // of the chart's width, for the longest row

export function profileOf(bars: Bar[], count = ROWS): Profile | null {
  const low = Math.min(...bars.map((b) => b.low));
  const high = Math.max(...bars.map((b) => b.high));
  if (!bars.length || !(high > low)) return null;
  const step = (high - low) / count;
  const rows = new Array<number>(count).fill(0);
  const rowOf = (p: number) => Math.max(0, Math.min(count - 1, Math.floor((p - low) / step)));
  for (const b of bars) {
    const [from, to, size] = [rowOf(b.low), rowOf(b.high), b.high - b.low];
    if (!(size > 0)) {
      rows[from] += b.volume;
      continue;
    }
    for (let i = from; i <= to; i++) {
      const inside = Math.min(b.high, low + (i + 1) * step) - Math.max(b.low, low + i * step);
      if (inside > 0) rows[i] += (b.volume * inside) / size;
    }
  }
  const most = Math.max(...rows);
  return most > 0 ? { low, step, rows, top: rows.indexOf(most) } : null;
}

/** The bars between two places on the time scale (which go past both ends of the data). */
export const inView = <T>(bars: T[], range: { from: number; to: number } | null): T[] =>
  range ? bars.slice(Math.max(0, Math.ceil(range.from)), Math.max(0, Math.floor(range.to) + 1)) : bars;

/** Drawn inside the chart's own canvas, under the candles. */
export class VolumeProfile implements ISeriesPrimitive<Time> {
  private kept: { key: string; bars: Candle[]; profile: Profile | null } | null = null;
  private views: ISeriesPrimitivePaneView[];

  constructor(chart: IChartApi, series: ISeriesApi<"Candlestick">, candles: () => Candle[]) {
    const now = () => {
      const bars = candles();
      const range = chart.timeScale().getVisibleLogicalRange();
      const key = range ? `${Math.ceil(range.from)}|${Math.floor(range.to)}` : "";
      if (this.kept?.key !== key || this.kept.bars !== bars) this.kept = { key, bars, profile: profileOf(inView(bars, range)) };
      return this.kept.profile;
    };
    this.views = [
      {
        zOrder: () => "bottom",
        renderer: () => ({
          draw: (target) =>
            target.useMediaCoordinateSpace(({ context: c, mediaSize }) => {
              const p = now();
              if (!p) return;
              p.rows.forEach((v, i) => {
                const [y1, y2] = [p.low + (i + 1) * p.step, p.low + i * p.step].map((x) => series.priceToCoordinate(x));
                if (y1 === null || y2 === null || v <= 0) return;
                const w = (v / p.rows[p.top]) * mediaSize.width * SHARE;
                c.fillStyle = i === p.top ? "rgba(245, 165, 36, 0.5)" : "rgba(122, 162, 247, 0.24)";
                c.fillRect(mediaSize.width - w, Math.min(y1, y2), w, Math.max(1, Math.abs(y2 - y1) - 1));
              });
            }),
        }),
      },
      {
        zOrder: () => "top", // readable over the candles
        renderer: () => ({
          draw: (target) =>
            target.useMediaCoordinateSpace(({ context: c, mediaSize }) => {
              const p = now();
              if (!p) return;
              const price = p.low + (p.top + 0.5) * p.step;
              const y = series.priceToCoordinate(price);
              if (y === null) return;
              c.fillStyle = T.amber;
              c.font = '500 11px "Inter Variable", Inter, system-ui, sans-serif';
              c.textAlign = "right";
              c.textBaseline = "middle";
              c.strokeStyle = T.bg;
              c.lineWidth = 4;
              c.lineJoin = "round";
              const at = [`Most traded ${price.toFixed(2)}`, mediaSize.width * (1 - SHARE) - 6, y] as const;
              c.strokeText(...at);
              c.fillText(...at);
            }),
        }),
      },
    ];
  }

  paneViews() {
    return this.views;
  }
}
