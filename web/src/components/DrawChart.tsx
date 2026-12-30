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
import { type MutableRefObject, type ReactNode, useEffect, useMemo, useRef, useState } from "react";
import type { ChartData } from "../api";
import { type ChartHandle, DrawingLayer, type DrawingProps } from "../drawings/DrawingLayer";
import { type DrawTool, MINUTES, type Point } from "../drawings/model";
import { Icon } from "../ui/Icon";
import { LAYOUT, lineLook, T } from "./chartTheme";
import { pictureOf } from "./picture";
import { VolumeProfile } from "./volumeProfile";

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

/** An E under the bar of an earnings day. */
export interface Earned {
  time: string;
  day: string;
  lines: string[];
}

/** An N under a day that opened with a gap; `label` says how big. */
export interface NewsMark {
  time: string;
  label: string;
}

interface Props {
  data: ChartData;
  earnings?: Earned[];
  /** The N marks, and what one opens. */
  news?: { marks: NewsMark[]; body: (m: NewsMark) => ReactNode };
  /** How many shares traded at each price, at the right edge. */
  profile?: boolean;
  /** Filled in with a function that gives the chart as a PNG (base64) under a title. */
  picture?: MutableRefObject<((title: string) => Promise<string>) | null>;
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
  /** Equal steps are equal percentages. */
  log?: boolean;
  markerText?: boolean; // false: the scan-hit and trade markers as arrows only (a busy chart)
}

const PANE = 0.17; // a pane's share of the chart's height
const VOLUME = 0.15;
const PANE_COLOUR = "#7aa2f7";
const BOX_W = 280;
const BOX_H = 190;

const COMPARE = "#c084fc";
const [NORMAL, LOG] = [0, 1]; // lightweight-charts' PriceScaleMode
/** Minutes are New York's wall clock, given to the chart as if they were UTC. */
export const toTime = (t: string): Time => (t.length > 10 ? (Date.parse(`${t}:00Z`) / 1000 as Time) : (t as Time));

/** What the zoom belongs to: new bars don't change it, another stock, span or kind of bar does. */
const viewOf = (d: ChartData) =>
  [d.ticker, d.timeframe, d.replay ? "" : d.timeframe in MINUTES ? d.candles[0]?.time : d.visible?.from].join("|");

/** What a chart is built from: while this stays the same, new bars go into the lines it has. */
const buildOf = (d: ChartData) =>
  JSON.stringify([viewOf(d), d.period, d.compare?.ticker, d.lines.map((l) => l.name), d.avwaps.map((l) => l.name), (d.panes ?? []).map((p) => p.id)]);

/** The top of pane `i` of `n`, as a share of the chart's height. */
const paneTop = (i: number, n: number) => 1 - (n - i) * PANE;

const paneValue = (v: number | null | undefined) =>
  v === null || v === undefined ? "–" : Math.abs(v) >= 1000 ? v.toFixed(0) : Math.abs(v) >= 1 ? v.toFixed(2) : v.toPrecision(3);

type Named = Pick<ChartData, "candles" | "lines" | "avwaps" | "compare"> & { ticker?: string };

/** The lines drawn on the price, in their colours, with a lookup of each one's value by day. */
const namedLines = (d: Named) =>
  [...d.lines.map((l) => ({ ...l, colour: lineLook(l.name, l.colour).color })), ...d.avwaps].map((l) => ({
    name: l.name,
    colour: l.colour,
    at: new Map(l.pts.map((p) => [p.time, p.value])),
  }));

/** Which lines are on the chart, small in its corner: each one's value on bar `i` (the last bar
 * without one). */
export function LineNames({ data, bar, since = 0 }: { data: Named; bar: number | null; since?: number }) {
  const lines = useMemo(() => namedLines(data), [data]);
  const other = useMemo(() => new Map(data.compare?.pts.map((p) => [p.time, p.value])), [data]);
  if (!lines.length && !data.compare) return null;
  const base = data.candles[since];
  const change = (now: number | undefined, then: number | undefined) =>
    now === undefined || !then ? "–" : `${now >= then ? "+" : ""}${((now / then - 1) * 100).toFixed(1)}%`;
  const candle = data.candles[bar ?? -1] ?? data.candles[data.candles.length - 1];
  const time = candle?.time;
  return (
    <ul className="line-names" aria-label="Lines on the chart">
      {data.compare && (
        <li style={{ color: COMPARE }} title="Change since the first bar in view">
          {data.compare.ticker} <span className="num">{other.size ? change(other.get(time ?? ""), other.get(base?.time ?? "")) : "no bars"}</span>
          {" · "}{data.ticker} <span className="num">{change(candle?.close, base?.close)}</span>
        </li>
      )}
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
  comments = NONE, onComment, onOpenComment, box: open = null, onRemovePane, steady = false, log = false, earnings = NONE, news, profile = false, picture,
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
  const reports = useRef<HTMLDivElement>(null);
  const [report, setReport] = useState<string | null>(null); // the E that is open
  const panes = data.panes ?? [];
  const [under, setUnder] = useState<number | null>(null); // the bar under the crosshair
  const [since, setSince] = useState(0); // the first bar in view that both compared stocks have

  /** Put the comments and the open box where their bar and price are now. */
  const place = useRef(() => {});
  place.current = () => {
    const c = chart.current;
    const series = candles.current;
    if (!c || !series) return;
    redraw.current();
    if (axis.current) axis.current.style.width = `${c.priceScale("right").width()}px`;
    for (const el of reports.current?.children ?? []) {
      if (!(el instanceof HTMLElement)) continue;
      const x = c.timeScale().timeToCoordinate(toTime(el.dataset.time ?? ""));
      const { width, height: tall } = c.paneSize();
      const out = x === null || x < 0 || x > width;
      el.style.visibility = out ? "hidden" : "visible";
      if (out) continue;
      const w = el.offsetWidth;
      const left = Math.max(0, Math.min(width - w, x - w / 2));
      // An N stands on the E of the same bar
      const foot = tall * (1 - panes.length * PANE) - 4 - (el.dataset.over ? 20 : 0);
      el.style.transform = `translate(${left}px, ${foot - (el.classList.contains("earn-card") ? 26 : 0)}px) translateY(-100%)`;
    }
    if (!layer.current) return;
    const { width, height: tall } = c.paneSize();
    const taken: { x: number; w: number; y: number }[] = [];
    for (const el of layer.current.querySelectorAll<HTMLElement>("[data-time]")) {
      const { time = "", price } = el.dataset;
      const x = c.timeScale().timeToCoordinate(toTime(time));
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
    const of = viewOf(data);
    const c = createChart(box.current, {
      height: height === "fill" ? 400 : height,
      autoSize: true,
      ...LAYOUT,
      crosshair: { mode: CrosshairMode.Normal },
      timeScale: {
        borderColor: T.border,
        rightOffset: 8,
        timeVisible: data.timeframe in MINUTES,
        secondsVisible: false,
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
      s.setData(l.pts.map((p) => ({ time: toTime(p.time), value: p.value })));
    }
    // The other stock starts at this one's price on the first bar in view, so its line shows how
    // it did from there; its real prices would squeeze the candles
    const other = data.compare
      ? c.addLineSeries({ color: COMPARE, lineWidth: 2, priceLineVisible: false, lastValueVisible: false })
      : null;
    let from = -1;
    const rebase = (d: ChartData, again = false) => {
      if (!other || !d.compare) return;
      const left = Math.max(0, Math.ceil(c.timeScale().getVisibleLogicalRange()?.from ?? 0));
      const known = new Map(d.compare.pts.map((p) => [p.time, p.value]));
      const at = d.candles.findIndex((k, i) => i >= left && known.has(k.time));
      if (at < 0 || (at === from && !again)) return;
      from = at;
      const scale = d.candles[at].close / known.get(d.candles[at].time)!;
      other.setData(d.compare.pts.map((p) => ({ time: toTime(p.time), value: p.value * scale })));
      setSince(at);
    };
    const pts = (l: { pts: { time: string; value: number }[] }) => l.pts.map((p) => ({ time: toTime(p.time), value: p.value }));
    // On minute bars the VWAP starts anew each day: no line through the night from one to the next
    const byDay = (list: { time: Time; value: number }[], d: ChartData) =>
      d.timeframe in MINUTES
        ? list.map((p, i) => (list[i + 1] && Math.floor(Number(p.time) / 86400) !== Math.floor(Number(list[i + 1].time) / 86400) ? { ...p, color: "transparent" } : p))
        : list;
    let levels: IPriceLine[] = [];
    const fill = (d: ChartData) => {
      price.setData(
        d.candles.map((k) => {
          const faded = k.extended ? (k.close >= k.open ? T.upFade : T.downFade) : null;
          return { time: toTime(k.time), open: k.open, high: k.high, low: k.low, close: k.close, ...(faded ? { color: faded, wickColor: faded } : {}) };
        }),
      );
      vol.setData(
        d.candles.map((k) => ({ time: toTime(k.time), value: k.volume, color: k.close >= k.open ? T.upFade : T.downFade })),
      );
      paneSeries.forEach((s, i) =>
        s.setData(
          d.candles.map((k, j) => {
            const v = d.panes?.[i].values[j];
            return v === null || v === undefined ? { time: toTime(k.time) } : { time: toTime(k.time), value: v };
          }),
        ),
      );
      lineSeries.forEach((s, i) => s.setData(pts(d.lines[i])));
      avwapSeries.forEach((s, i) => s.setData(byDay(pts(d.avwaps[i]), d)));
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
        d.markers.map((m) => ({ ...m, time: toTime(m.time), text: markerText ? m.text : "" })) as SeriesMarker<Time>[],
      );
      rebase(d, true);
      setHandle({ chart: c, series: price, data: d });
      built.current = { data: d, fill };
    };
    fill(data);
    const kept = steady && view.current?.of === of ? view.current : null;
    if (kept) c.timeScale().setVisibleLogicalRange({ from: kept.from + data.candles.length, to: kept.to + data.candles.length });
    else if (data.visible) c.timeScale().setVisibleRange({ from: toTime(data.visible.from), to: toTime(data.visible.to) });
    else c.timeScale().fitContent();
    if (other) c.timeScale().subscribeVisibleLogicalRangeChange(() => built.current && rebase(built.current.data));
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

  useEffect(() => {
    handle?.chart.priceScale("right").applyOptions({ mode: log ? LOG : NORMAL });
  }, [log, handle?.chart]);

  // Turned on and off without building the chart again
  useEffect(() => {
    if (!profile || !handle) return;
    const { chart: c, series } = handle;
    const p = new VolumeProfile(c, series, () => built.current?.data.candles ?? NONE);
    series.attachPrimitive(p);
    series.applyOptions({}); // putting it on or taking it off does not draw the chart by itself
    return () => {
      if (chart.current !== c) return; // the chart is gone, and it with it
      series.detachPrimitive(p);
      series.applyOptions({});
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- new bars are read through `built`
  }, [profile, handle?.chart]);

  const root = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!picture) return;
    picture.current = async (title) => {
      if (!chart.current || !root.current) throw new Error("there is no chart yet");
      return pictureOf(root.current, chart.current.takeScreenshot(), title);
    };
    return () => {
      picture.current = null;
    };
  }, [picture]);

  const marks = news?.marks ?? NONE;
  useEffect(() => place.current(), [comments, open, data, earnings, report, marks]);
  useEffect(() => setReport(null), [data.ticker]);

  return (
    <div ref={root} className={height === "fill" ? "draw-fill" : undefined}>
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
      <LineNames data={data} bar={under} since={since} />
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
      {(earnings.length > 0 || marks.length > 0) && (
        <div className="earnings" ref={reports}>
          {earnings.map((e) => (
            <button
              key={e.day}
              type="button"
              className="earn"
              data-time={e.time}
              title={e.lines.join("\n")}
              aria-label={e.lines.join(". ")}
              aria-expanded={report === e.day}
              onClick={() => setReport(report === e.day ? null : e.day)}
            >
              E
            </button>
          ))}
          {earnings.filter((e) => e.day === report).map((e) => (
            <div key="card" className="earn-card" data-time={e.time} role="status">
              {e.lines.map((l) => (
                <div key={l}>{l}</div>
              ))}
            </div>
          ))}
          {marks.map((m) => (
            <button
              key={`n${m.time}`}
              type="button"
              className="earn news-mark"
              data-time={m.time}
              data-over={earnings.some((e) => e.time === m.time) || undefined}
              title={m.label}
              aria-label={m.label}
              aria-expanded={report === `n${m.time}`}
              onClick={() => setReport(report === `n${m.time}` ? null : `n${m.time}`)}
            >
              N
            </button>
          ))}
          {marks.filter((m) => `n${m.time}` === report).map((m) => (
            <div key="news" className="earn-card news-card" data-time={m.time} data-over={earnings.some((e) => e.time === m.time) || undefined} role="dialog" aria-label={`News of ${m.time}`}>
              <button type="button" className="ghost icon-btn" aria-label="Close the news" onClick={() => setReport(null)}>
                <Icon name="x" size={14} />
              </button>
              {news?.body(m)}
            </div>
          ))}
        </div>
      )}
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
