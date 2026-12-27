// The drawings over the chart's canvas, and the mouse and touch on them: pick a tool and click its
// points (or press and drag), click a drawing to select it, drag it or one of its handles, Delete
// removes it. Everything is worked out again at each redraw of the chart, so it follows the bars.
import type { IChartApi, ISeriesApi } from "lightweight-charts";
import { type MutableRefObject, useEffect, useMemo, useRef, useState } from "react";
import type { ChartData } from "../api";
import { DRAW_COLOUR_KEY, usePref } from "../shell/prefs";
import { Icon } from "../ui/Icon";
import { typing } from "../ui/kit";
import {
  ALL_TOOLS, axisOf, canAdd, clicksOf, COLOURS, type Drawing, finish, handlesOf, hitOf, isDrawTool, moveAll, movePoint,
  nameOfTool, newId, type Point, roundPrice, type Scale, type Shape, shapesOf, type Sketch, snap, type XY,
} from "./model";

export interface ChartHandle {
  chart: IChartApi;
  series: ISeriesApi<"Candlestick">;
  data: ChartData;
}

export interface DrawingProps {
  drawings: Drawing[];
  /** Left out: the drawings are only shown. */
  onSave?: (d: Drawing) => void;
  onDelete?: (d: Drawing) => void;
  onToolDone?: () => void;
  magnet?: boolean;
  /** The bell of a selected line: edit an alert, or set one at a level line's price. */
  onBell?: (d: Drawing) => void;
  /** Can an alert sit on this sloping line? */
  canBell?: (d: Drawing) => boolean;
  /** A selected position: its shares and risk. */
  onTrade?: (d: Drawing) => void;
}

interface Props extends DrawingProps {
  handle: ChartHandle | null;
  box: HTMLDivElement | null;
  tool: string;
  /** The price's part of the chart's height, over the panes under it. */
  share: number;
  redraw: MutableRefObject<() => void>;
  onComment?: (at: Point) => void;
}

type Drag = { from: XY; at: Point; start: Drawing; now: Drawing; point: number | null };

function Mark({ s }: { s: Shape }) {
  if (s.kind === "seg")
    return <line x1={s.a[0]} y1={s.a[1]} x2={s.b[0]} y2={s.b[1]} stroke={s.colour} strokeWidth={s.thin ? 1 : 2} strokeDasharray={s.dash ? "5 4" : undefined} />;
  if (s.kind === "area") return <polygon points={s.pts.map((p) => p.join(",")).join(" ")} fill={s.colour} fillOpacity={s.faint ? 0.08 : 0.15} />;
  if (s.kind === "bell")
    return (
      <g transform={`translate(${s.at[0]} ${s.at[1]}) scale(0.58)`} fill="none" stroke={s.colour} strokeWidth={2.4} strokeLinejoin="round" strokeLinecap="round">
        <path d="M6 16v-5a6 6 0 0 1 12 0v5l1.5 2h-15zM10 20.5a2 2 0 0 0 4 0" />
      </g>
    );
  return (
    <text x={s.at[0]} y={s.at[1]} fill={s.colour} textAnchor={s.anchor} className={s.boxed ? "boxed" : undefined}>
      {s.text}
    </text>
  );
}

export function DrawingLayer(props: Props) {
  const { handle, box, tool, share, redraw, drawings, onSave, onDelete, onComment, onBell, canBell, onTrade } = props;
  const [, tick] = useState(0);
  redraw.current = () => tick((n) => n + 1);
  const [draft, setDraft] = useState<{ points: Point[]; to: Point } | null>(null);
  const [measured, setMeasured] = useState<Sketch | null>(null);
  const [picked, setPicked] = useState<string | null>(null);
  const [drag, setDrag] = useState<Drag | null>(null);
  const [colour, setColour] = usePref<string>(DRAW_COLOUR_KEY, COLOURS[0][0]);

  const axis = useMemo(() => {
    const times = handle?.data.candles.map((c) => c.time) ?? [];
    return times.length ? axisOf(times, handle!.data.timeframe) : null;
  }, [handle]);
  const scale = (): Scale | null => {
    if (!handle || !axis) return null;
    const { width, height } = handle.chart.paneSize();
    const time = handle.chart.timeScale();
    if (!width || handle.series.priceToCoordinate(1) === null) return null;
    return {
      axis,
      width,
      height: height * share,
      x: (i) => time.logicalToCoordinate(i as never) ?? 0,
      y: (p) => handle.series.priceToCoordinate(p) ?? 0,
    };
  };
  const sketch = (points: Point[]): Sketch => ({ id: "", tool: tool as Sketch["tool"], points, colour, extend: false, label: "" });
  const selected = drawings.find((d) => d.id === picked) ?? null;

  // The listeners are put on once; what they read is always the newest
  const now = useRef({ props, scale, sketch, draft, drag, selected });
  now.current = { props, scale, sketch, draft, drag, selected };

  useEffect(() => {
    setDraft(null);
    if (tool !== "none") {
      setPicked(null);
      setMeasured(null);
    }
  }, [tool]);
  useEffect(() => {
    setDraft(null);
    setDrag(null);
    setMeasured(null);
  }, [handle?.chart]); // not at every new price: a half-made drawing stays while the bars move

  useEffect(() => {
    if (!box) return;
    let pressed: { p: XY; began: boolean } | null = null;
    let lastTouch = 0;
    const cur = () => now.current;
    const set = {
      draft: (d: typeof draft) => {
        now.current.draft = d;
        setDraft(d);
      },
      drag: (d: Drag | null) => {
        now.current.drag = d;
        setDrag(d);
      },
    };
    /** The bar and price at a pixel; Shift keeps it level with `level`. */
    const pointAt = (p: XY, level?: Point | false): Point | null => {
      const { props: q, scale: s } = cur();
      const sc = s();
      const raw = q.handle?.series.coordinateToPrice(p[1]);
      const logical = q.handle?.chart.timeScale().coordinateToLogical(p[0]);
      if (!sc || raw === null || raw === undefined || logical === null || logical === undefined) return null;
      const i = Math.round(logical);
      const price = level ? level.price : roundPrice(q.magnet ? snap(raw, q.handle?.data.candles[i], sc.y) : raw);
      return price > 0 ? { time: sc.axis.time(i), price } : null;
    };
    const xy = (e: { clientX: number; clientY: number }): XY => {
      const r = box.getBoundingClientRect();
      return [e.clientX - r.left, e.clientY - r.top];
    };
    const near = () => (Date.now() - lastTouch < 800 ? 18 : 8);
    /** The drawing under a pixel, the newest first; the selected one's handles before all. */
    const under = (p: XY): { d: Drawing; point: number | null; how: "line" | "area" } | null => {
      const { props: q, scale: s, selected: sel } = cur();
      const sc = s();
      if (!sc || p[0] > sc.width || p[1] > sc.height) return null;
      if (sel) {
        const i = handlesOf(sel, sc).findIndex((h) => Math.hypot(h[0] - p[0], h[1] - p[1]) <= near() + 3);
        if (i >= 0) return { d: sel, point: i, how: "line" };
      }
      let filled: Drawing | null = null;
      for (const d of [...q.drawings].reverse()) {
        const how = hitOf(d, sc, p, near());
        if (how === "line") return { d, point: null, how };
        if (how === "area") filled ??= d;
      }
      return filled && { d: filled, point: null, how: "area" };
    };

    const add = (p: Point) => {
      const { props: q, draft: d, scale: s, sketch: make } = cur();
      const t = q.tool;
      const sc = s();
      if (!isDrawTool(t) || !sc) return;
      const before = d?.points ?? [];
      if (!canAdd(t, before, p)) return;
      // A position's stop at its entry is no position
      if (t === "position" && before.length === 1 && before[0].price === p.price) return;
      const points = [...before, p];
      if (points.length < clicksOf(t)) return set.draft({ points, to: p });
      const done = make(finish(t, points, sc.axis));
      set.draft(null);
      if (t === "measure") setMeasured(done);
      else {
        const made = { ...done, tool: t, id: newId() };
        q.onSave?.(made);
        setPicked(made.id);
      }
      q.onToolDone?.();
    };

    const press = (p: XY, stop: () => void) => {
      pressed = null;
      const { props: q, scale: s, selected: sel, draft: d } = cur();
      const sc = s();
      if (!sc || p[0] > sc.width || p[1] > sc.height) return;
      pressed = { p, began: false };
      if (!q.onSave) return;
      if (isDrawTool(q.tool)) {
        stop();
        if (!d) {
          const at = pointAt(p);
          pressed.began = true;
          if (at && clicksOf(q.tool) > 1) add(at);
        }
        return;
      }
      if (q.tool !== "none") return;
      const hit = under(p);
      const at = pointAt(p);
      // Inside a coloured area the chart still pans, until the drawing is selected
      if (!hit || !at || (hit.how === "area" && hit.d.id !== sel?.id)) return;
      stop();
      set.drag({ from: p, at, start: hit.d, now: hit.d, point: hit.point });
    };
    const drift = (p: XY, shift: boolean) => {
      const { props: q, draft: d, drag: g, scale: s } = cur();
      const sc = s();
      if (!sc || !q.onSave) return;
      if (g) {
        const other = g.point !== null && g.start.tool !== "position" && g.start.points.length > 1 && g.start.points[g.point === 0 ? 1 : 0];
        const at = pointAt(p, shift && other);
        if (!at) return;
        const moved =
          g.point === null
            ? moveAll(g.start, sc.axis.index(at.time) - sc.axis.index(g.at.time), at.price - g.at.price, sc.axis)
            : movePoint(g.start, g.point, at, sc.axis);
        if (moved) set.drag({ ...g, now: moved as Drawing });
      } else if (d) {
        const at = pointAt(p, shift && d.points.length === 1 && d.points[0]);
        if (at) set.draft({ ...d, to: at });
      } else if (q.tool === "none") {
        const inBox = p[0] >= 0 && p[1] >= 0 && p[0] <= box.clientWidth && p[1] <= box.clientHeight;
        box.style.cursor = inBox && under(p)?.how === "line" ? "pointer" : "";
      }
    };
    const release = (p: XY, shift: boolean) => {
      const { props: q, draft: d, drag: g } = cur();
      const start = pressed;
      pressed = null;
      if (g) {
        set.drag(null);
        setPicked(g.start.id);
        setMeasured(null);
        if (g.now !== g.start && Math.hypot(p[0] - g.from[0], p[1] - g.from[1]) >= 3) q.onSave?.(g.now);
        return;
      }
      if (!start) return;
      const still = Math.hypot(p[0] - start.p[0], p[1] - start.p[1]) < 5;
      if (isDrawTool(q.tool) && q.onSave) {
        // One point: where it is let go. More: a click each, or a press, a drag and a release
        if (start.began && still && d) return;
        const at = pointAt(p, shift && d?.points.length === 1 && d.points[0]);
        if (at) add(at);
        return;
      }
      if (!still) return;
      if (q.tool === "comment" || q.tool === "replay") {
        const at = pointAt(p);
        if (at) q.onComment?.({ ...at, time: q.handle!.data.candles[Math.max(0, Math.min(q.handle!.data.candles.length - 1, cur().scale()!.axis.index(at.time)))].time });
      } else {
        setMeasured(null);
        if (q.onSave) setPicked(under(p)?.d.id ?? null);
      }
    };

    // Mouse and touch share these. After a touch the browser may also send mouse events for it,
    // so mouse events right after a touch are ignored. What a drawing takes, the chart never sees.
    const fromTouch = () => Date.now() - lastTouch < 800;
    const keep = (e: Event) => () => {
      e.stopPropagation();
      if (e.cancelable) e.preventDefault();
    };
    const down = (e: MouseEvent) => {
      if (fromTouch() || e.button !== 0) return;
      const active = document.activeElement;
      if (active instanceof HTMLElement && active !== document.body) active.blur(); // so Delete and Esc reach the drawing
      press(xy(e), keep(e));
    };
    const move = (e: MouseEvent) => !fromTouch() && drift(xy(e), e.shiftKey);
    const up = (e: MouseEvent) => !fromTouch() && release(xy(e), e.shiftKey);
    const tStart = (e: TouchEvent) => {
      lastTouch = Date.now();
      if (e.touches.length === 1) press(xy(e.touches[0]), keep(e));
      else {
        pressed = null; // a pinch is a zoom, not a tap
        set.drag(null);
      }
    };
    const tMove = (e: TouchEvent) => {
      lastTouch = Date.now();
      if (e.touches.length !== 1 || !(cur().drag || (cur().draft && pressed))) return;
      keep(e)(); // keep the page from scrolling while a drawing moves
      drift(xy(e.touches[0]), false);
    };
    const tEnd = (e: TouchEvent) => {
      lastTouch = Date.now();
      if (e.changedTouches.length) release(xy(e.changedTouches[0]), false);
    };
    box.addEventListener("mousedown", down, true);
    window.addEventListener("mousemove", move);
    window.addEventListener("mouseup", up);
    box.addEventListener("touchstart", tStart, { capture: true, passive: false });
    box.addEventListener("touchmove", tMove, { capture: true, passive: false });
    box.addEventListener("touchend", tEnd, true);
    return () => {
      box.removeEventListener("mousedown", down, true);
      window.removeEventListener("mousemove", move);
      window.removeEventListener("mouseup", up);
      box.removeEventListener("touchstart", tStart, true);
      box.removeEventListener("touchmove", tMove, true);
      box.removeEventListener("touchend", tEnd, true);
    };
  }, [box]);

  // Delete removes the selected drawing; Esc drops a half-made one, then the tool, then the selection
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const { props: q, draft: d, selected: sel } = now.current;
      if (!q.onSave || typing(e) || e.ctrlKey || e.metaKey || e.altKey) return;
      if ((e.key === "Delete" || e.key === "Backspace") && sel) {
        q.onDelete?.(sel);
        e.preventDefault();
      } else if (e.key === "Escape") {
        setDrag(null);
        if (d) setDraft(null);
        else if (q.tool !== "none") q.onToolDone?.();
        else {
          setPicked(null);
          setMeasured(null);
        }
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const s = scale();
  if (!s) return null;
  const shown: Sketch[] = drawings.map((d) => (drag && drag.start.id === d.id ? drag.now : d));
  if (measured) shown.push(measured);
  if (draft && isDrawTool(tool)) {
    const points = [...draft.points, draft.to];
    const whole = points.length >= clicksOf(tool) && canAdd(tool, draft.points, draft.to);
    // Until the last click a channel shows as its first line
    if (whole) shown.push(sketch(finish(tool, points, s.axis)));
    else if (points.length === 2) shown.push({ ...sketch(points), tool: "line" });
  }
  const active = selected && (shown.find((d) => d.id === selected.id) ?? selected);
  const steps = isDrawTool(tool) && onSave ? ALL_TOOLS.find(([id]) => id === tool)![2] : null;
  const hint = tool === "comment" && onComment ? "Click where the comment goes." : tool === "replay" ? "Click the bar to start from." : steps?.[draft?.points.length ?? 0];
  return (
    <>
      <svg className="drawings" width={s.width} height={s.height} role="group" aria-label="Drawings">
        {shown.map((d, i) => (
          <g key={d.id || `new-${i}`} data-tool={d.tool} data-id={d.id}>
            {shapesOf(d, s).map((q, j) => (
              <Mark key={j} s={q} />
            ))}
          </g>
        ))}
        {[...(active ? handlesOf(active, s) : []), ...(draft ? handlesOf({ ...sketch(draft.points), tool: "line" }, s) : [])].map((h, i) => (
          <circle key={i} className="handle" cx={h[0]} cy={h[1]} r={5} />
        ))}
      </svg>
      {selected && onSave && !drag && (
        <div className="draw-bar" role="toolbar" aria-label={`${nameOfTool(selected.tool)} selected`}>
          {selected.tool !== "position" && selected.tool !== "alert" &&
            COLOURS.map(([c, name]) => (
              <button
                key={c}
                type="button"
                className="swatch"
                aria-label={name}
                title={name}
                aria-pressed={selected.colour === c}
                onClick={() => {
                  setColour(c);
                  onSave({ ...selected, colour: c });
                }}
              >
                <i style={{ background: c }} />
              </button>
            ))}
          {selected.tool === "line" && (
            <button type="button" className="chip-toggle" aria-pressed={selected.extend} title="Run on to the newest bar each day" onClick={() => onSave({ ...selected, extend: !selected.extend })}>
              Extend
            </button>
          )}
          {onTrade && selected.tool === "position" && (
            <button type="button" className="chip-toggle" title="How many shares, what the stop costs, and the risk on margin" onClick={() => onTrade(selected)}>
              Shares &amp; risk
            </button>
          )}
          {onBell && (["hline", "hray", "alert"].includes(selected.tool) || canBell?.(selected)) && (
            <button
              type="button"
              className="chip-toggle"
              title={selected.tool === "alert" || selected.bell ? "Its conditions, how often, its last day and note" : "Set a price alert at this line"}
              onClick={() => onBell(selected)}
            >
              <Icon name={selected.tool === "alert" || selected.bell ? "note" : "bell"} size={14} /> {selected.tool === "alert" || selected.bell ? "Edit alert" : "Set alert"}
            </button>
          )}
          <button type="button" className="ghost icon-btn" aria-label={selected.tool === "alert" ? "Delete this alert" : "Delete this drawing"} title="Delete (Del)" onClick={() => onDelete?.(selected)}>
            <Icon name="trash" size={16} />
          </button>
        </div>
      )}
      {hint && <p className="muted hint chart-hint">{hint}</p>}
    </>
  );
}
