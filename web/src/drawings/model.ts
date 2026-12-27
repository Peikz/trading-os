// The Chart's drawing tools (Emil, 24 Dec 2026): the ones people use most on TradingView, in our
// chart. This file is the plain part: what each tool is, where its points sit on the bars, what
// it looks like in pixels, and what a click hits. DrawingLayer.tsx draws and handles the mouse.

export interface Point {
  time: string; // YYYY-MM-DD, also a day after the last bar; on minute bars YYYY-MM-DDTHH:MM, New York
  price: number;
}
export type SavedTool = "line" | "ray" | "hline" | "hray" | "vline" | "channel" | "rect" | "fib" | "position" | "alert";
export type DrawTool = SavedTool | "measure";
export interface Drawing {
  id: string;
  tool: SavedTool;
  points: Point[];
  colour: string | null;
  extend: boolean; // a trend line that runs on to the last bar
  label: string;
  /** The alert that sits on this sloping line, in words; the page puts it here, it is not saved. */
  bell?: string;
}
/** A drawing on its way: also the measuring tool, which is never saved. */
export type Sketch = Omit<Drawing, "tool"> & { tool: DrawTool };

/** Tool, its name, and what each click asks for. */
export const DRAW_TOOLS: [DrawTool, string, string[]][] = [
  ["line", "Trend line", ["Click the first point.", "Click the second point."]],
  ["ray", "Ray", ["Click where the ray starts.", "Click a second point it runs through."]],
  ["hline", "Horizontal line", ["Click a price."]],
  ["hray", "Horizontal ray", ["Click where the ray starts."]],
  ["vline", "Vertical line", ["Click a bar."]],
  ["channel", "Parallel channel", ["Click the first point.", "Click the second point.", "Click how wide the channel is."]],
  ["rect", "Rectangle", ["Click one corner.", "Click the opposite corner."]],
  ["fib", "Fib retracement", ["Click where the move starts.", "Click where the move ends."]],
  ["position", "Long or short position", ["Click the entry.", "Click the stop: below for a long, above for a short."]],
  ["measure", "Measure", ["Click where to measure from.", "Click where to measure to."]],
];
/** A price alert is a line like the others, but it is kept with your alerts (../alerts). */
export const ALL_TOOLS: typeof DRAW_TOOLS = [...DRAW_TOOLS, ["alert", "Price alert", ["Click the price of the alert."]]];
export const isDrawTool = (t: string): t is DrawTool => ALL_TOOLS.some(([id]) => id === t);
export const clicksOf = (t: DrawTool) => ALL_TOOLS.find(([id]) => id === t)![2].length;
export const nameOfTool = (t: DrawTool) => ALL_TOOLS.find(([id]) => id === t)![1];
const TWO_DAYS: DrawTool[] = ["line", "ray", "channel", "fib"];

export const COLOURS: [string, string][] = [
  ["#4c8dff", "Blue"],
  ["#f5a524", "Amber"],
  ["#26a69a", "Green"],
  ["#ef5350", "Red"],
  ["#b388ff", "Purple"],
  ["#e6e9ef", "White"],
];
const OLD_LINE = "#e53935"; // lines from before the colours, as they were
const UP = "#26a69a";
const DOWN = "#ef5350";
const FIB = [0, 0.236, 0.382, 0.5, 0.618, 0.786, 1];
const LABEL = 105; // half the width of a position's longest text
export const TARGET_R = 2; // a new position's target, until it is dragged

export const newId = () => Array.from(crypto.getRandomValues(new Uint8Array(5)), (b) => b.toString(16).padStart(2, "0")).join("");
export const roundPrice = (p: number) => (Math.abs(p) >= 1 ? Math.round(p * 100) / 100 : Math.round(p * 1e4) / 1e4);

// --- days and bars

const DAY = 86_400_000;
const ms = (t: string) => Date.parse(`${t}T00:00:00Z`);
const iso = (x: number) => new Date(x).toISOString().slice(0, 10);
/** Weekdays after `a`, up to and including `b`. */
function weekdays(a: number, b: number): number {
  let n = 0;
  for (let d = a + DAY; d <= b; d += DAY) if (![0, 6].includes(new Date(d).getUTCDay())) n += 1;
  return n;
}
const months = (x: number) => new Date(x).getUTCFullYear() * 12 + new Date(x).getUTCMonth();

export interface Axis {
  /** The bar a day is on; past the last bar (or before the first) it counts on in weekdays. */
  index: (time: string) => number;
  time: (index: number) => string;
  last: number;
}
export const MINUTES: Record<string, number> = { "1m": 1, "5m": 5, "15m": 15, "30m": 30, "1h": 60 };
const OPEN = 570; // 09:30
const timed = (t: string) => t.length > 10;
/** A drawing made on minute bars within one day has no width on the daily ones: not shown there. */
export const visibleOn = (d: Sketch, timeframe: string) =>
  timeframe in MINUTES || d.points.length < 2 || !d.points.some((p) => timed(p.time)) || new Set(d.points.map((p) => p.time.slice(0, 10))).size > 1;

/** Weekdays since a Monday long ago, and back. */
const weekdayNo = (day: number) => Math.floor((day + 3) / 7) * 5 + Math.min((((day + 3) % 7) + 7) % 7, 5);
const dayOfNo = (n: number) => Math.floor(n / 5) * 7 + (n - Math.floor(n / 5) * 5) - 3;

/** Minute bars: past the last bar (or before the first) it counts on in whole trading days. */
function minuteAxis(times: string[], step: number): Axis {
  const last = times.length - 1;
  const outside = times.some((t) => t.slice(11) < "09:30" || t.slice(11) >= "16:00");
  const lo = outside ? Math.floor((240 - OPEN) / step) : 0;
  const perDay = Math.ceil(((outside ? 1200 : 960) - OPEN) / step) - lo;
  const slot = (t: string) => {
    const at = Math.floor((Number(t.slice(11, 13)) * 60 + Number(t.slice(14, 16)) - OPEN) / step) - lo;
    return weekdayNo(ms(t.slice(0, 10)) / DAY) * perDay + Math.max(0, Math.min(perDay - 1, at));
  };
  const timeOf = (n: number) => {
    const no = Math.floor(n / perDay);
    const minute = Math.max(0, OPEN + (lo + n - no * perDay) * step);
    return new Date(dayOfNo(no) * DAY + minute * 60_000).toISOString().slice(0, 16);
  };
  const [s0, s1] = [slot(times[0]), slot(times[last])];
  return {
    last,
    index: (time) => {
      const t = timed(time) ? time : `${time}T09:30`; // a day from the daily bars: its open
      if (t > times[last]) return last + Math.max(0, slot(t) - s1);
      if (t < times[0]) return Math.min(0, slot(t) - s0);
      return onOrBefore(times, t);
    },
    time: (i) => (i > last ? timeOf(s1 + i - last) : i < 0 ? timeOf(s0 + i) : times[i]),
  };
}

/** The last of `times` that is not after `t`. */
function onOrBefore(times: string[], t: string): number {
  let lo = 0;
  let hi = times.length - 1;
  while (lo < hi) {
    const mid = (lo + hi + 1) >> 1;
    if (times[mid] <= t) lo = mid;
    else hi = mid - 1;
  }
  return lo;
}

export function axisOf(times: string[], timeframe: string): Axis {
  if (timeframe in MINUTES) return minuteAxis(times, MINUTES[timeframe]);
  const last = times.length - 1;
  const [t0, t1] = [ms(times[0]), ms(times[last])];
  const between = (a: number, b: number) =>
    timeframe === "Weekly" ? Math.floor((b - a) / (7 * DAY)) : timeframe === "Monthly" ? months(b) - months(a) : weekdays(a, b);
  const step = (from: number, n: number) => {
    if (timeframe === "Weekly") return from + n * 7 * DAY;
    if (timeframe === "Monthly") {
      const d = new Date(from);
      return Date.UTC(d.getUTCFullYear(), d.getUTCMonth() + n, 1);
    }
    let at = from;
    for (let left = Math.abs(n); left > 0; ) {
      at += Math.sign(n) * DAY;
      if (![0, 6].includes(new Date(at).getUTCDay())) left -= 1;
    }
    return at;
  };
  return {
    last,
    index: (time) => {
      const day = time.slice(0, 10); // a point drawn on minute bars is on its day
      const t = ms(day);
      if (t > t1) return last + between(t1, t);
      if (t < t0) return -between(t, t0);
      return onOrBefore(times, day);
    },
    time: (i) => (i > last ? iso(step(t1, i - last)) : i < 0 ? iso(step(t0, i)) : times[i]),
  };
}

// --- what a drawing looks like, in pixels

export interface Scale {
  axis: Axis;
  x: (index: number) => number;
  y: (price: number) => number;
  width: number;
  height: number;
}
export type XY = [number, number];
export type Shape =
  | { kind: "seg"; a: XY; b: XY; colour: string; dash?: boolean; thin?: boolean }
  | { kind: "area"; pts: XY[]; colour: string; faint?: boolean }
  | { kind: "bell"; at: XY; colour: string }
  | { kind: "text"; at: XY; text: string; colour: string; anchor: "start" | "middle" | "end"; boxed?: boolean };

/** Where a line from a through b leaves the chart on b's side. */
function runOn(a: XY, b: XY, width: number): XY {
  const dx = b[0] - a[0];
  if (Math.abs(dx) < 1e-6) return b;
  const edge = dx > 0 ? Math.max(width, b[0]) : Math.min(0, b[0]);
  return [edge, a[1] + ((b[1] - a[1]) * (edge - a[0])) / dx];
}
const area = (a: XY, b: XY): XY[] => [a, [b[0], a[1]], b, [a[0], b[1]]];
const signed = (x: number, digits = 2) => `${x >= 0 ? "+" : "−"}${Math.abs(x).toFixed(digits)}`;

/** How far a channel's second line lies above its first (its third point's distance). */
function channelGap(d: Sketch, axis: Axis): number {
  const [a, b, c] = d.points;
  const [i, j, k] = [a, b, c].map((p) => axis.index(p.time));
  return c.price - (i === j ? a.price : a.price + ((b.price - a.price) * (k - i)) / (j - i));
}

/** The numbers of a position: its reward in R and the two distances in %. */
export function positionNumbers([entry, stop, target]: Point[]) {
  const risk = Math.abs(entry.price - stop.price);
  return {
    long: stop.price <= entry.price,
    r: risk ? Math.abs(target.price - entry.price) / risk : 0,
    stop: (stop.price / entry.price - 1) * 100,
    target: (target.price / entry.price - 1) * 100,
  };
}

export function shapesOf(d: Sketch, s: Scale): Shape[] {
  const colour = d.colour ?? OLD_LINE;
  const at = (p: Point): XY => [s.x(s.axis.index(p.time)), s.y(p.price)];
  const p = d.points.map(at);
  const seg = (a: XY, b: XY, more: object = {}): Shape => ({ kind: "seg", a, b, colour, ...more });
  const price = (y: number, value: number): Shape => ({ kind: "text", at: [s.width - 4, y - 5], text: value.toFixed(value >= 1 ? 2 : 4), colour, anchor: "end" });
  /** The bell and its words over the middle of a line with an alert. */
  const belled = (): Shape[] => {
    if (!d.bell) return [];
    const [x, y] = [(p[0][0] + p[1][0]) / 2, (p[0][1] + p[1][1]) / 2];
    return [
      { kind: "bell", at: [x, y - 32], colour },
      { kind: "text", at: [x + 17, y - 20], text: d.bell, colour, anchor: "start" },
    ];
  };
  switch (d.tool) {
    case "line": {
      const [a, b] = p[0][0] <= p[1][0] ? p : [p[1], p[0]];
      const end = s.x(s.axis.last);
      const out = [seg(a, d.extend && end > b[0] ? runOn(a, b, end) : b)];
      if (d.label) out.push({ kind: "text", at: [b[0] + 6, b[1] - 5], text: d.label, colour, anchor: "start" });
      return [...out, ...belled()];
    }
    case "ray":
      return [seg(p[0], runOn(p[0], p[1], s.width)), ...belled()];
    case "hline":
      return [seg([0, p[0][1]], [s.width, p[0][1]]), price(p[0][1], d.points[0].price)];
    case "alert": {
      const y = p[0][1];
      const words = d.label.replace("{}", d.points[0].price.toFixed(d.points[0].price >= 1 ? 2 : 4));
      return [
        seg([0, y], [s.width, y], { dash: true, thin: true }),
        { kind: "bell", at: [6, y - 17], colour },
        ...(words ? [{ kind: "text", at: [23, y - 5], text: words, colour, anchor: "start" } as Shape] : []),
      ];
    }
    case "hray":
      return [seg(p[0], [Math.max(s.width, p[0][0]), p[0][1]]), price(p[0][1], d.points[0].price)];
    case "vline":
      return [
        seg([p[0][0], 0], [p[0][0], s.height]),
        { kind: "text", at: [p[0][0] + 5, s.height - 8], text: d.points[0].time.replace("T", " "), colour, anchor: "start" },
      ];
    case "channel": {
      const gap = channelGap(d, s.axis);
      const over = d.points.slice(0, 2).map((q) => at({ ...q, price: q.price + gap }));
      const mid = d.points.slice(0, 2).map((q) => at({ ...q, price: q.price + gap / 2 }));
      return [
        { kind: "area", pts: [p[0], p[1], over[1], over[0]], colour, faint: true },
        seg(p[0], p[1]),
        seg(over[0], over[1]),
        seg(mid[0], mid[1], { dash: true, thin: true }),
      ];
    }
    case "rect": {
      const pts = area(p[0], p[1]);
      return [{ kind: "area", pts, colour }, ...pts.map((q, i) => seg(q, pts[(i + 1) % 4], { thin: true }))];
    }
    case "fib": {
      const [from, to] = d.points;
      const [x0, x1] = [Math.min(p[0][0], p[1][0]), Math.max(p[0][0], p[1][0])];
      return [
        seg(p[0], p[1], { dash: true, thin: true }),
        ...FIB.flatMap((l): Shape[] => {
          const value = to.price + (from.price - to.price) * l;
          const y = s.y(value);
          return [
            seg([x0, y], [x1, y], { thin: l !== 0 && l !== 1 && l !== 0.5 }),
            { kind: "text", at: [x0 - 6, y + 4], text: `${l} (${value.toFixed(2)})`, colour, anchor: "end" },
          ];
        }),
      ];
    }
    case "position": {
      const n = positionNumbers(d.points);
      const [x0, x1] = [Math.min(p[0][0], p[1][0]), Math.max(p[0][0], p[1][0])];
      const mid = x1 < 0 || x0 > s.width ? (x0 + x1) / 2 : Math.max(LABEL, Math.min(s.width - LABEL, (x0 + x1) / 2)); // the text stays in view
      const [ye, ys, yt] = [p[0][1], p[1][1], p[2][1]];
      const out = (y: number): XY => [mid, y < ye ? y - 8 : y + 16]; // outside its box
      const [entry, stop, target] = d.points.map((q) => q.price);
      return [
        { kind: "area", pts: area([x0, ye], [x1, yt]), colour: UP },
        { kind: "area", pts: area([x0, ye], [x1, ys]), colour: DOWN },
        { kind: "seg", a: [x0, ye], b: [x1, ye], colour: "#9aa4b5" },
        { kind: "text", at: out(yt), text: `Target ${target.toFixed(2)} (${signed(n.target)}%) · ${n.r.toFixed(1)}R`, colour: UP, anchor: "middle", boxed: true },
        { kind: "text", at: out(ys), text: `Stop ${stop.toFixed(2)} (${signed(n.stop)}%)`, colour: DOWN, anchor: "middle", boxed: true },
        { kind: "text", at: [x0 + 4, ye - 4], text: `${n.long ? "Long" : "Short"} ${entry.toFixed(2)}`, colour: "#e6e9ef", anchor: "start" },
      ];
    }
    case "measure": {
      const [a, b] = d.points;
      const up = b.price >= a.price;
      const tint = up ? "#4c8dff" : DOWN;
      const bars = s.axis.index(b.time) - s.axis.index(a.time);
      const mid = (p[0][0] + p[1][0]) / 2;
      return [
        { kind: "area", pts: area(p[0], p[1]), colour: tint },
        { kind: "seg", a: [mid, p[0][1]], b: [mid, p[1][1]], colour: tint },
        { kind: "seg", a: [p[0][0], (p[0][1] + p[1][1]) / 2], b: [p[1][0], (p[0][1] + p[1][1]) / 2], colour: tint, dash: true, thin: true },
        {
          kind: "text", at: [mid, up ? p[1][1] - 8 : p[1][1] + 16], colour: tint, anchor: "middle", boxed: true,
          text: `${signed(b.price - a.price)} (${signed((b.price / a.price - 1) * 100)}%) · ${bars} bar${Math.abs(bars) === 1 ? "" : "s"}`,
        },
      ];
    }
  }
}

/** The handles you drag to change a drawing, one per point. */
export function handlesOf(d: Sketch, s: Scale): XY[] {
  const at = (p: Point): XY => [s.x(s.axis.index(p.time)), s.y(p.price)];
  if (d.tool === "hline" || d.tool === "alert") return [[s.width / 2, s.y(d.points[0].price)]];
  if (d.tool === "vline") return [[at(d.points[0])[0], s.height / 2]];
  return d.points.map(at);
}

// --- what a click hits

/** Distance in pixels from p to the segment a-b. */
export function toSegment(p: XY, a: XY, b: XY): number {
  const [px, py] = p;
  const [ax, ay] = a;
  const [bx, by] = b;
  const dx = bx - ax;
  const dy = by - ay;
  const len = dx * dx + dy * dy;
  const k = len ? Math.max(0, Math.min(1, ((px - ax) * dx + (py - ay) * dy) / len)) : 0;
  return Math.hypot(px - (ax + k * dx), py - (ay + k * dy));
}
function inside(p: XY, pts: XY[]): boolean {
  let hit = false;
  for (let i = 0, j = pts.length - 1; i < pts.length; j = i++) {
    const [[xi, yi], [xj, yj]] = [pts[i], pts[j]];
    if (yi > p[1] !== yj > p[1] && p[0] < ((xj - xi) * (p[1] - yi)) / (yj - yi) + xi) hit = !hit;
  }
  return hit;
}
/** On one of its lines, in its coloured area, or neither. */
export function hitOf(d: Sketch, s: Scale, p: XY, near: number): "line" | "area" | null {
  const shapes = shapesOf(d, s);
  if (shapes.some((q) => q.kind === "seg" && toSegment(p, q.a, q.b) <= near)) return "line";
  return shapes.some((q) => q.kind === "area" && inside(p, q.pts)) ? "area" : null;
}

// --- making and changing one

/** Can `p` be the next point? A line needs its first two points on different bars. */
export const canAdd = (tool: DrawTool, points: Point[], p: Point) => !(points.length === 1 && TWO_DAYS.includes(tool) && points[0].time === p.time);

/** The points a finished set of clicks makes: a position gets its target and a width. */
export function finish(tool: DrawTool, points: Point[], axis: Axis): Point[] {
  if (tool !== "position") return points;
  const [entry, stop] = points;
  const from = axis.index(entry.time);
  const to = axis.index(stop.time);
  const right = axis.time(to >= from + 5 ? to : from + 15);
  const target = Math.max(0.01, roundPrice(entry.price + TARGET_R * (entry.price - stop.price)));
  return [entry, { time: right, price: stop.price }, { time: entry.time, price: target }];
}

/** `d` with point `i` dragged to `p`; null when that is not a drawing any more. */
export function movePoint(d: Sketch, i: number, p: Point, axis: Axis): Sketch | null {
  if (!(p.price > 0)) return null;
  const points = d.points.map((q, j) => (j === i ? p : q));
  if (d.tool === "position") {
    const [entry, stop, target] = d.points;
    if (i === 1) {
      if (p.price === entry.price || axis.index(p.time) <= axis.index(entry.time)) return null;
      // Over the entry it turns from a long into a short, with the same reward in R
      if (p.price > entry.price !== stop.price > entry.price) {
        const price = roundPrice(entry.price + positionNumbers(d.points).r * (entry.price - p.price));
        if (!(price > 0)) return null;
        points[2] = { ...target, price };
      }
    } else {
      const [e, t] = i === 0 ? [p, target] : [entry, p];
      if ((e.price - stop.price) * (t.price - e.price) <= 0) return null; // the wrong side of the entry
      if (i === 0) {
        if (axis.index(p.time) >= axis.index(stop.time)) return null;
        points[2] = { ...target, time: p.time };
      } else points[2] = { ...p, time: entry.time };
    }
  } else if (TWO_DAYS.includes(d.tool) && points[0].time === points[1].time) return null;
  return { ...d, points };
}

/** `d` moved by whole bars and a price step. */
export function moveAll(d: Sketch, bars: number, step: number, axis: Axis): Sketch | null {
  const points = d.points.map((p) => ({ time: axis.time(axis.index(p.time) + bars), price: roundPrice(p.price + step) }));
  return points.every((p) => p.price > 0) ? { ...d, points } : null;
}

/** The price of the bar's open, high, low or close when the pointer is near one (the magnet). */
export function snap(price: number, bar: { open: number; high: number; low: number; close: number } | undefined, y: (p: number) => number, near = 14): number {
  if (!bar) return price;
  const best = [bar.high, bar.low, bar.open, bar.close].reduce((a, b) => (Math.abs(y(b) - y(price)) < Math.abs(y(a) - y(price)) ? b : a));
  return Math.abs(y(best) - y(price)) <= near ? best : price;
}
