// The Chart page's chart: candles with volume, MA/EMA lines, anchored VWAPs, saved trend lines,
// scan-hit and fill markers and the price levels (all from /api/chart), drawn with TradingView's
// Lightweight Charts. The drawings, and the mouse and touch on them, are a layer over the canvas
// (../drawings/DrawingLayer.tsx); the page saves each change at once through the API.
import {
  CrosshairMode,
  LineStyle,
  createChart,
  type IChartApi,
  type IPriceLine,
  type ISeriesApi,
  type SeriesMarker,
  type Time,
} from "lightweight-charts";
import { type ReactNode, useEffect, useMemo, useRef, useState } from "react";
import type { ChartData } from "../api";
import { type ChartHandle, DrawingLayer, type DrawingProps } from "../drawings/DrawingLayer";
import type { DrawTool, Point } from "../drawings/model";
import { Icon } from "../ui/Icon";
import { LAYOUT, lineLook, T } from "./chartTheme";

const NONE: never[] = [];

export type { Point };
export type Tool = "none" | "comment" | "replay" | DrawTool;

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
  /** The stock's drawings and what to do with a change; left out, `data`'s trend lines show. */
  drawing?: DrawingProps;
  label?: string; // the chart's name for a screen reader ("Chart")
  comments?: ChartComment[];
  onComment?: (at: Point) => void; // the comment and replay tools: a click on the chart
  onOpenComment?: (id: string) => void;
  /** The box a comment is written in, kept beside its place on the chart. */
  box?: { at: Point; body: ReactNode } | null;
  onRemovePane?: (id: string) => void;
  /** The replay: a new day's bars go into the same chart, which keeps its zoom and doesn't blink. */
  steady?: boolean;
  markerText?: boolean; // false: the scan-hit and trade markers as arrows only (a busy chart)
}

const PANE = 0.17; // a pane's share of the chart's height
const VOLUME = 0.15;
const PANE_COLOUR = "#7aa2f7";
const BOX_W = 280;
const BOX_H = 190;

/** What a chart is built from: while this stays the same, new bars go into the lines it has. */
const buildOf = (d: ChartData) =>
  JSON.stringify([d.ticker, d.timeframe, d.period, d.lines.map((l) => l.name), d.avwaps.map((l) => l.name), (d.panes ?? []).map((p) => p.id)]);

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

export function DrawChart({
  data, height = 560, tool, drawing, markerText = true, label = "Chart",
  comments = NONE, onComment, onOpenComment, box: open = null, onRemovePane, steady = false,
}: Props) {
  const box = useRef<HTMLDivElement>(null);
  const chart = useRef<IChartApi | null>(null);
  const candles = useRef<ISeriesApi<"Candlestick"> | null>(null);
  const ownLines = drawing === undefined; // no drawing layer: the lines the chart came with
  const [el, setEl] = useState<HTMLDivElement | null>(null);
  const [handle, setHandle] = useState<ChartHandle | null>(null);
  const redraw = useRef(() => {});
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
    redraw.current();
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

  // Build the chart once per data set; a replay only fills in the next day
  const build = steady ? buildOf(data) : data;
  const built = useRef<{ data: ChartData; fill: (d: ChartData) => void } | null>(null);
  const view = useRef<{ of: string; from: number; to: number } | null>(null); // from the last bar
  useEffect(() => {
    if (!box.current) return;
    const of = `${data.ticker}|${data.timeframe}`;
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
    const vol = c.addHistogramSeries({ priceScaleId: "vol", priceFormat: { type: "volume" } });
    const drawnPanes = data.panes ?? [];
    const n = drawnPanes.length;
    if (n) {
      const foot = n * PANE;
      c.priceScale("right").applyOptions({ scaleMargins: { top: 0.06, bottom: foot + VOLUME + 0.02 } });
      c.priceScale("vol").applyOptions({ scaleMargins: { top: 1 - foot - VOLUME, bottom: foot + 0.01 } });
    } else c.priceScale("vol").applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } });
    const paneSeries = drawnPanes.map((p, i) => {
      const s = c.addLineSeries({
        color: PANE_COLOUR, lineWidth: 1, priceScaleId: `pane${i}`, priceLineVisible: false, lastValueVisible: false,
      });
      const top = paneTop(i, n);
      c.priceScale(`pane${i}`).applyOptions({ scaleMargins: { top: top + 0.045, bottom: 1 - top - PANE + 0.01 } });
      for (const g of p.guides) {
        s.createPriceLine({ price: g, color: T.neutral, lineWidth: 1, lineStyle: LineStyle.Dotted, axisLabelVisible: false, title: "" });
      }
      return s;
    });
    c.subscribeCrosshairMove((e) => setUnder(e.logical === undefined ? null : Math.round(e.logical)));
    const lineSeries = data.lines.map((l) =>
      c.addLineSeries({ ...lineLook(l.name, l.colour), lineWidth: 1, priceLineVisible: false, lastValueVisible: false }),
    );
    const avwapSeries = data.avwaps.map((l) =>
      c.addLineSeries({
        color: l.colour,
        lineWidth: 2,
        lineStyle: LineStyle.Dotted,
        priceLineVisible: false,
        lastValueVisible: false,
        title: l.name,
      }),
    );
    for (const l of ownLines ? data.trend : NONE) {
      const s = c.addLineSeries({
        color: l.colour,
        lineWidth: 2,
        priceLineVisible: false,
        lastValueVisible: false,
        crosshairMarkerVisible: false,
        title: l.label,
      });
      s.setData(l.pts.map((p) => ({ time: p.time as Time, value: p.value })));
    }
    const pts = (l: { pts: { time: string; value: number }[] }) => l.pts.map((p) => ({ time: p.time as Time, value: p.value }));
    let levels: IPriceLine[] = [];
    const fill = (d: ChartData) => {
      price.setData(d.candles.map((k) => ({ time: k.time as Time, open: k.open, high: k.high, low: k.low, close: k.close })));
      vol.setData(
        d.candles.map((k) => ({ time: k.time as Time, value: k.volume, color: k.close >= k.open ? T.upFade : T.downFade })),
      );
      paneSeries.forEach((s, i) =>
        s.setData(
          d.candles.map((k, j) => {
            const v = d.panes?.[i].values[j];
            return v === null || v === undefined ? { time: k.time as Time } : { time: k.time as Time, value: v };
          }),
        ),
      );
      lineSeries.forEach((s, i) => s.setData(pts(d.lines[i])));
      avwapSeries.forEach((s, i) => s.setData(pts(d.avwaps[i])));
      for (const l of levels) price.removePriceLine(l);
      levels = d.levels.map((lv) =>
        price.createPriceLine({
          price: lv.price,
          color: lv.colour,
          lineWidth: 1,
          lineStyle: LineStyle.Dashed,
          axisLabelVisible: true,
          title: lv.name,
        }),
      );
      price.setMarkers(
        d.markers.map((m) => ({ ...m, time: m.time as Time, text: markerText ? m.text : "" })) as SeriesMarker<Time>[],
      );
      setHandle({ chart: c, series: price, data: d });
      built.current = { data: d, fill };
    };
    fill(data);
    const kept = steady && view.current?.of === of ? view.current : null;
    if (kept) c.timeScale().setVisibleLogicalRange({ from: kept.from + data.candles.length, to: kept.to + data.candles.length });
    else if (data.visible) c.timeScale().setVisibleRange({ from: data.visible.from as Time, to: data.visible.to as Time });
    else c.timeScale().fitContent();
    setEl(box.current);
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
      const range = c.timeScale().getVisibleLogicalRange();
      const n = built.current?.data.candles.length ?? 0;
      view.current = steady && range ? { of, from: range.from - n, to: range.to - n } : null;
      c.remove();
      chart.current = null;
      built.current = null;
    };
    // `data` itself is left out: in a replay the effect below fills it in
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [build, height, markerText, ownLines, steady]);
  useEffect(() => {
    if (built.current && built.current.data !== data) built.current.fill(data);
  }, [data]);

  useEffect(() => place.current(), [comments, open, data]);

  return (
    <div className={height === "fill" ? "draw-fill" : undefined}>
      <div
        ref={box}
        className={`chart tool-${tool}`}
        style={{ height: height === "fill" ? "100%" : height }}
        aria-label={label}
      />
      <DrawingLayer
        {...(drawing ?? { drawings: NONE })}
        handle={handle?.data === data || steady ? handle : null}
        box={el}
        tool={tool}
        share={1 - panes.length * PANE}
        redraw={redraw}
        onComment={onComment}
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
    </div>
  );
}
