// The Chart page's chart: candles with volume, MA/EMA lines, anchored VWAPs, saved trend lines,
// scan-hit and fill markers and the price levels (all from /api/chart), drawn with TradingView's
// Lightweight Charts. On the daily bars three tools edit trend lines: ✏️ draw (two clicks; a
// click past the last bar makes it extend each day), ✋ move (drag a line's end) and 🧽 erase
// (click a line). The page saves each change at once through the API.
import {
  CrosshairMode,
  LineStyle,
  createChart,
  type IChartApi,
  type ISeriesApi,
  type SeriesMarker,
  type Time,
} from "lightweight-charts";
import { type ReactNode, useEffect, useMemo, useRef, useState } from "react";
import type { ChartData, TrendLine } from "../api";
import { Icon } from "../ui/Icon";
import { LAYOUT, lineLook, T } from "./chartTheme";

const NONE: never[] = [];

export type Tool = "none" | "draw" | "move" | "erase" | "comment";
export interface Point {
  time: string;
  price: number;
}

/** A comment on the chart: at its price, or (a note written elsewhere) an icon above its bar. */
export interface ChartComment {
  id: string;
  time: string;
  price: number | null;
  text: string;
}

interface Props {
  data: ChartData;
  height?: number | "fill"; // "fill": the parent's whole height (the Chart workspace)
  tool: Tool;
  onDraw?: (a: Point, b: Point, extend: boolean) => void;
  onMove?: (line: TrendLine, a: Point, b: Point) => void;
  onErase?: (line: TrendLine) => void;
  label?: string; // the chart's name for a screen reader ("Chart")
  comments?: ChartComment[];
  onComment?: (at: Point) => void; // the comment tool: a click on the chart
  onOpenComment?: (id: string) => void;
  /** The box a comment is written in, kept beside its place on the chart. */
  box?: { at: Point; body: ReactNode } | null;
  onRemovePane?: (id: string) => void;
  markerText?: boolean; // false: the scan-hit and trade markers as arrows only (a busy chart)
}

const NEAR_PX = 9;
const PANE = 0.17; // a pane's share of the chart's height
const VOLUME = 0.15;
const PANE_COLOUR = "#7aa2f7";
const BOX_W = 280;
const BOX_H = 190;

/** The top of pane `i` of `n`, as a share of the chart's height. */
const paneTop = (i: number, n: number) => 1 - (n - i) * PANE;

const paneValue = (v: number | null | undefined) =>
  v === null || v === undefined ? "–" : Math.abs(v) >= 1000 ? v.toFixed(0) : Math.abs(v) >= 1 ? v.toFixed(2) : v.toPrecision(3);

type Named = Pick<ChartData, "candles" | "lines" | "avwaps">;

/** The lines drawn on the price, in their colours, with a lookup of each one's value by day. */
const namedLines = (d: Named) =>
  [...d.lines.map((l) => ({ ...l, colour: lineLook(l.name, l.colour).color })), ...d.avwaps].map((l) => ({
    name: l.name,
    colour: l.colour,
    at: new Map(l.pts.map((p) => [p.time, p.value])),
  }));

/** Which lines are on the chart, small in its corner: each one's value on bar `i` (the last bar
 * without one). */
export function LineNames({ data, bar }: { data: Named; bar: number | null }) {
  const lines = useMemo(() => namedLines(data), [data]);
  if (!lines.length) return null;
  const time = (data.candles[bar ?? -1] ?? data.candles[data.candles.length - 1])?.time;
  return (
    <ul className="line-names" aria-label="Lines on the chart">
      {lines.map((l) => (
        <li key={l.name} style={{ color: l.colour }}>
          {l.name} <span className="num">{l.at.get(time ?? "")?.toFixed(2) ?? "–"}</span>
        </li>
      ))}
    </ul>
  );
}

/** A Time from the chart as YYYY-MM-DD (strings come back as BusinessDay objects). */
export function dayOf(t: Time | undefined): string | null {
  if (t === undefined) return null;
  if (typeof t === "string") return t;
  if (typeof t === "number") return new Date(t * 1000).toISOString().slice(0, 10);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${t.year}-${pad(t.month)}-${pad(t.day)}`;
}

/** Distance in pixels from p to the segment a-b. */
export function toSegment(p: [number, number], a: [number, number], b: [number, number]): number {
  const [px, py] = p;
  const [ax, ay] = a;
  const [bx, by] = b;
  const dx = bx - ax;
  const dy = by - ay;
  const len = dx * dx + dy * dy;
  const k = len ? Math.max(0, Math.min(1, ((px - ax) * dx + (py - ay) * dy) / len)) : 0;
  return Math.hypot(px - (ax + k * dx), py - (ay + k * dy));
}

export function DrawChart({
  data, height = 560, tool, onDraw, onMove, onErase, markerText = true, label = "Chart",
  comments = NONE, onComment, onOpenComment, box: open = null, onRemovePane,
}: Props) {
  const box = useRef<HTMLDivElement>(null);
  const chart = useRef<IChartApi | null>(null);
  const candles = useRef<ISeriesApi<"Candlestick"> | null>(null);
  const trend = useRef<Map<string, ISeriesApi<"Line">>>(new Map());
  const first = useRef<Point | null>(null);
  const drag = useRef<{ line: TrendLine; end: 0 | 1; a: Point; b: Point } | null>(null);
  const [hint, setHint] = useState<string | null>(null);
  const props = useRef({ data, tool, onDraw, onMove, onErase, onComment });
  props.current = { data, tool, onDraw, onMove, onErase, onComment };
  const layer = useRef<HTMLDivElement>(null);
  const axis = useRef<HTMLDivElement>(null);
  const panes = data.panes ?? [];
  const [under, setUnder] = useState<number | null>(null); // the bar under the crosshair

  /** Put the comments and the open box where their bar and price are now. */
  const place = useRef(() => {});
  place.current = () => {
    const c = chart.current;
    const series = candles.current;
    if (!c || !series) return;
    if (axis.current) axis.current.style.width = `${c.priceScale("right").width()}px`;
    if (!layer.current) return;
    const { width, height: tall } = c.paneSize();
    const taken: { x: number; w: number; y: number }[] = [];
    for (const el of layer.current.querySelectorAll<HTMLElement>("[data-time]")) {
      const { time = "", price } = el.dataset;
      const x = c.timeScale().timeToCoordinate(time as Time);
      const y = series.priceToCoordinate(Number(price));
      const isBox = el.classList.contains("comment-box");
      if (x === null || y === null || (!isBox && (x < 0 || x > width || y < 0 || y > tall))) {
        if (!isBox) el.style.visibility = "hidden";
        continue;
      }
      el.style.visibility = "visible";
      if (isBox) {
        const left = Math.max(8, Math.min(width - BOX_W - 8, x + 12));
        const top = Math.max(8, Math.min(tall - BOX_H - 8, y + 12));
        el.style.transform = `translate(${left}px, ${top}px)`;
        continue;
      }
      const w = el.offsetWidth;
      const right = x + w > width; // near the right edge the text goes to the left
      const left = right ? x - w : x;
      const step = el.offsetHeight + 2;
      let bottom: number = y;
      // Never on top of another comment: above it
      while (taken.some((o) => left < o.x + o.w && o.x < left + w && Math.abs(o.y - bottom) < step)) bottom -= step;
      taken.push({ x: left, w, y: bottom });
      el.classList.toggle("flip", right);
      el.style.transform = `translate(${left}px, ${bottom}px) translateY(-100%)`;
    }
  };

  // Build the chart once per data set
  useEffect(() => {
    if (!box.current) return;
    const c = createChart(box.current, {
      height: height === "fill" ? 400 : height,
      autoSize: true,
      ...LAYOUT,
      crosshair: { mode: CrosshairMode.Normal },
      timeScale: {
        borderColor: T.border,
        rightOffset: 8,
        // Hidden dates (Practice): the bars are named "day -3", not by their made-up dates
        ...(data.labels ? { tickMarkFormatter: (t: Time) => data.labels?.[dayOf(t) ?? ""] ?? "" } : {}),
      },
      ...(data.labels ? { localization: { timeFormatter: (t: Time) => data.labels?.[dayOf(t) ?? ""] ?? "" } } : {}),
    });
    chart.current = c;
    const price = c.addCandlestickSeries({
      upColor: T.up,
      downColor: T.down,
      borderVisible: false,
      wickUpColor: T.up,
      wickDownColor: T.down,
    });
    candles.current = price;
    price.setData(
      data.candles.map((k) => ({ time: k.time as Time, open: k.open, high: k.high, low: k.low, close: k.close })),
    );
    const vol = c.addHistogramSeries({ priceScaleId: "vol", priceFormat: { type: "volume" } });
    const drawnPanes = data.panes ?? [];
    const n = drawnPanes.length;
    if (n) {
      const foot = n * PANE;
      c.priceScale("right").applyOptions({ scaleMargins: { top: 0.06, bottom: foot + VOLUME + 0.02 } });
      c.priceScale("vol").applyOptions({ scaleMargins: { top: 1 - foot - VOLUME, bottom: foot + 0.01 } });
    } else c.priceScale("vol").applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } });
    drawnPanes.forEach((p, i) => {
      const s = c.addLineSeries({
        color: PANE_COLOUR, lineWidth: 1, priceScaleId: `pane${i}`, priceLineVisible: false, lastValueVisible: false,
      });
      const top = paneTop(i, n);
      c.priceScale(`pane${i}`).applyOptions({ scaleMargins: { top: top + 0.045, bottom: 1 - top - PANE + 0.01 } });
      s.setData(
        data.candles.map((k, j) => {
          const v = p.values[j];
          return v === null || v === undefined ? { time: k.time as Time } : { time: k.time as Time, value: v };
        }),
      );
      for (const g of p.guides) {
        s.createPriceLine({ price: g, color: T.neutral, lineWidth: 1, lineStyle: LineStyle.Dotted, axisLabelVisible: false, title: "" });
      }
    });
    c.subscribeCrosshairMove((e) => setUnder(e.logical === undefined ? null : Math.round(e.logical)));
    vol.setData(
      data.candles.map((k) => ({
        time: k.time as Time,
        value: k.volume,
        color: k.close >= k.open ? T.upFade : T.downFade,
      })),
    );
    for (const l of data.lines) {
      const s = c.addLineSeries({ ...lineLook(l.name, l.colour), lineWidth: 1, priceLineVisible: false, lastValueVisible: false });
      s.setData(l.pts.map((p) => ({ time: p.time as Time, value: p.value })));
    }
    for (const l of data.avwaps) {
      const s = c.addLineSeries({
        color: l.colour,
        lineWidth: 2,
        lineStyle: LineStyle.Dotted,
        priceLineVisible: false,
        lastValueVisible: false,
        title: l.name,
      });
      s.setData(l.pts.map((p) => ({ time: p.time as Time, value: p.value })));
    }
    trend.current = new Map();
    for (const l of data.trend) {
      const s = c.addLineSeries({
        color: l.colour,
        lineWidth: 2,
        priceLineVisible: false,
        lastValueVisible: false,
        crosshairMarkerVisible: false,
        title: l.label,
      });
      s.setData(l.pts.map((p) => ({ time: p.time as Time, value: p.value })));
      trend.current.set(l.id, s);
    }
    for (const lv of data.levels) {
      price.createPriceLine({
        price: lv.price,
        color: lv.colour,
        lineWidth: 1,
        lineStyle: LineStyle.Dashed,
        axisLabelVisible: true,
        title: lv.name,
      });
    }
    price.setMarkers(
      data.markers.map((m) => ({ ...m, time: m.time as Time, text: markerText ? m.text : "" })) as SeriesMarker<Time>[],
    );
    if (data.visible) c.timeScale().setVisibleRange({ from: data.visible.from as Time, to: data.visible.to as Time });
    else c.timeScale().fitContent();
    // Told at every redraw (a scroll, a zoom, a new size), so the comments follow the bars
    let frame = 0;
    price.attachPrimitive({
      updateAllViews: () => {
        cancelAnimationFrame(frame);
        frame = requestAnimationFrame(() => place.current());
      },
    });
    return () => {
      cancelAnimationFrame(frame);
      c.remove();
      chart.current = null;
    };
  }, [data, height, markerText]);

  useEffect(() => place.current(), [comments, open, data]);

  // The tools
  useEffect(() => {
    const c = chart.current;
    const el = box.current;
    if (!c || !el) return;
    first.current = null;
    setHint(
      tool === "draw" ? "Click the line's first point." : tool === "move" ? "Drag a line's end." : tool === "erase" ? "Click the line to delete." : tool === "comment" ? "Click where the comment goes." : null,
    );
    const locked = tool === "move";
    c.applyOptions({ handleScroll: !locked, handleScale: !locked });

    const at = (x: number, y: number): { point: Point; past: boolean } | null => {
      const series = candles.current;
      const bars = props.current.data.candles;
      if (!series || !bars.length) return null;
      const logical = c.timeScale().coordinateToLogical(x);
      const price = series.coordinateToPrice(y);
      if (logical === null || price === null) return null;
      const i = Math.round(logical);
      const k = Math.max(0, Math.min(bars.length - 1, i));
      return { point: { time: bars[k].time, price: Math.round(price * 100) / 100 }, past: i >= bars.length - 1 };
    };
    const pixel = (p: Point): [number, number] | null => {
      const x = c.timeScale().timeToCoordinate(p.time as Time);
      const y = candles.current?.priceToCoordinate(p.price);
      return x === null || y === null || y === undefined ? null : [x, y];
    };

    // A press and release within a few pixels is a click. The chart's own click event waits
    // out its double-click window and drops a second click inside it, which lost the line's
    // second point when you clicked quickly.
    const onClick = (x: number, y: number) => {
      const { tool: now, onDraw: draw, onErase: erase, data: d } = props.current;
      if (now === "draw") {
        const hit = at(x, y);
        if (!hit) return;
        if (!first.current) {
          first.current = hit.point;
          setHint(`First point ${hit.point.time} ${hit.point.price.toFixed(2)}: click the second.`);
        } else {
          const a = first.current;
          first.current = null;
          setHint("Click the line's first point.");
          if (a.time !== hit.point.time) draw?.(a, hit.point, hit.past);
        }
      } else if (now === "comment") {
        const hit = at(x, y);
        if (hit) props.current.onComment?.(hit.point);
      } else if (now === "erase") {
        const p: [number, number] = [x, y];
        let best: { line: TrendLine; dist: number } | null = null;
        for (const l of d.trend) {
          const ends = [l.pts[0], l.pts[l.pts.length - 1]].map((x) => ({ time: x.time, price: x.value }));
          const a = pixel(ends[0]);
          const b = pixel(ends[1]);
          if (!a || !b) continue;
          const dist = toSegment(p, a, b);
          if (dist <= NEAR_PX && (!best || dist < best.dist)) best = { line: l, dist };
        }
        if (best) erase?.(best.line);
      }
    };

    const xy = (e: { clientX: number; clientY: number }): [number, number] => {
      const r = el.getBoundingClientRect();
      return [e.clientX - r.left, e.clientY - r.top];
    };
    // Mouse and touch share these: a press, a drag (✋ moves a line's end) and a release (a
    // tap or click when it hardly moved). After a touch the browser may also send mouse
    // events for it, so mouse events right after a touch are ignored.
    let pressed: [number, number] | null = null;
    let lastTouch = 0;
    const press = (p: [number, number], prevent: () => void) => {
      pressed = p;
      if (props.current.tool !== "move") return;
      for (const l of props.current.data.trend) {
        const ends: Point[] = [
          { time: l.x0, price: l.y0 },
          { time: l.x1, price: l.y1 },
        ];
        for (const end of [0, 1] as const) {
          const q = pixel(ends[end]);
          if (q && Math.hypot(q[0] - p[0], q[1] - p[1]) <= NEAR_PX + 6) {
            drag.current = { line: l, end, a: ends[0], b: ends[1] };
            prevent();
            return;
          }
        }
      }
    };
    const drift = (p: [number, number]) => {
      const d = drag.current;
      if (!d) return;
      const hit = at(...p);
      if (!hit) return;
      if (d.end === 0) d.a = hit.point;
      else d.b = hit.point;
      trend.current.get(d.line.id)?.setData(
        [d.a, d.b]
          .sort((x, y) => (x.time < y.time ? -1 : 1))
          .map((q) => ({ time: q.time as Time, value: q.price })),
      );
    };
    const release = (p: [number, number]) => {
      const d = drag.current;
      drag.current = null;
      if (d) {
        if (d.a.time !== d.b.time) props.current.onMove?.(d.line, d.a, d.b);
        return;
      }
      const start = pressed;
      pressed = null;
      if (start && Math.hypot(p[0] - start[0], p[1] - start[1]) < 5) onClick(p[0], p[1]);
    };
    const fromTouch = () => Date.now() - lastTouch < 800;
    const down = (e: MouseEvent) => !fromTouch() && press(xy(e), () => e.preventDefault());
    const move = (e: MouseEvent) => !fromTouch() && drift(xy(e));
    const up = (e: MouseEvent) => !fromTouch() && release(xy(e));
    const tStart = (e: TouchEvent) => {
      lastTouch = Date.now();
      if (e.touches.length === 1) press(xy(e.touches[0]), () => e.preventDefault());
      else pressed = null; // a pinch is a zoom, not a tap
    };
    const tMove = (e: TouchEvent) => {
      lastTouch = Date.now();
      if (!drag.current) return;
      e.preventDefault(); // keep the page from scrolling while a line's end moves
      drift(xy(e.touches[0]));
    };
    const tEnd = (e: TouchEvent) => {
      lastTouch = Date.now();
      if (e.changedTouches.length) release(xy(e.changedTouches[0]));
    };
    el.addEventListener("mousedown", down, true);
    window.addEventListener("mousemove", move);
    window.addEventListener("mouseup", up);
    el.addEventListener("touchstart", tStart, { capture: true, passive: false });
    el.addEventListener("touchmove", tMove, { capture: true, passive: false });
    el.addEventListener("touchend", tEnd, true);
    return () => {
      el.removeEventListener("mousedown", down, true);
      window.removeEventListener("mousemove", move);
      window.removeEventListener("mouseup", up);
      el.removeEventListener("touchstart", tStart, true);
      el.removeEventListener("touchmove", tMove, true);
      el.removeEventListener("touchend", tEnd, true);
    };
  }, [tool, data]);

  return (
    <div className={height === "fill" ? "draw-fill" : undefined}>
      <div
        ref={box}
        className={`chart tool-${tool}`}
        style={{ height: height === "fill" ? "100%" : height }}
        aria-label={label}
      />
      <LineNames data={data} bar={under} />
      {panes.length > 0 && (
        // The price scale runs on beside the panes, where its numbers mean nothing: covered
        <div ref={axis} className="pane-axis" aria-hidden="true" style={{ height: `calc((100% - 28px) * ${panes.length * PANE})` }} />
      )}
      {panes.map((p, i) => {
        const known = p.values.filter((v) => v !== null);
        const v = under !== null && under >= 0 && under < p.values.length ? p.values[under] : known[known.length - 1];
        return (
          <div key={p.id} className="pane-name" style={{ top: `calc((100% - 28px) * ${paneTop(i, panes.length)})` }}>
            <span>{p.name}</span>
            {p.error ? <span className="error">{p.error}</span> : <b className="num">{paneValue(v)}</b>}
            {onRemovePane && (
              <button type="button" className="ghost icon-btn" aria-label={`Remove ${p.name}`} onClick={() => onRemovePane(p.id)}>
                <Icon name="x" size={12} />
              </button>
            )}
          </div>
        );
      })}
      {(comments.length > 0 || open) && (
        <div className="comments" ref={layer}>
          {comments.map((m) => {
            const bar = m.price === null ? data.candles.find((k) => k.time === m.time) : null;
            return (
              <button
                key={m.id}
                type="button"
                className={`comment${m.price === null ? " small" : ""}`}
                data-time={m.time}
                data-price={m.price ?? bar?.high ?? 0}
                title={m.text}
                aria-label={`Comment ${m.time}: ${m.text}`}
                onClick={() => onOpenComment?.(m.id)}
              >
                <Icon name="comment" size={13} />
                {m.price !== null && <span>{m.text.split("\n")[0]}</span>}
              </button>
            );
          })}
          {open && (
            <div className="comment-box" data-time={open.at.time} data-price={open.at.price}>
              {open.body}
            </div>
          )}
        </div>
      )}
      {hint && <p className={`muted hint${height === "fill" ? " chart-hint" : ""}`}>{hint}</p>}
    </div>
  );
}
