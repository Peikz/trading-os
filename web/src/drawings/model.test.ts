import { axisOf, canAdd, clicksOf, DRAW_TOOLS, finish, hitOf, movePoint, moveAll, positionNumbers, type Scale, shapesOf, type Sketch, snap, visibleOn } from "./model";

// Mon 1 June to Fri 12 June 2026, without Fri 5 June (a holiday, made up)
const DAYS = ["2026-06-01", "2026-06-02", "2026-06-03", "2026-06-04", "2026-06-08", "2026-06-09", "2026-06-10", "2026-06-11", "2026-06-12"];
const axis = axisOf(DAYS, "Daily");
// 10 pixels a bar; price 20 at the top (y 0), 10 pixels a dollar
const s: Scale = { axis, x: (i) => i * 10, y: (p) => (20 - p) * 10, width: 200, height: 200 };
const textAt = (d: Sketch, i: number, width: number) => shapesOf(d, { ...s, width }).filter((q) => q.kind === "text")[i];
const sketch = (tool: Sketch["tool"], ...points: [string, number][]): Sketch => ({
  id: "", tool, colour: "#4c8dff", extend: false, label: "", points: points.map(([time, price]) => ({ time, price })),
});
const segs = (d: Sketch) => shapesOf(d, s).flatMap((q) => (q.kind === "seg" ? [[q.a, q.b]] : []));
const texts = (d: Sketch) => shapesOf(d, s).flatMap((q) => (q.kind === "text" ? [q.text] : []));

describe("days on the bars", () => {
  it("finds a day's bar, the bar before a day without one, and counts weekdays past the end", () => {
    expect(axis.index("2026-06-03")).toBe(2);
    expect(axis.index("2026-06-05")).toBe(3); // no bar: the one before it
    expect(axis.index("2026-06-15")).toBe(9); // the Monday after the last bar
    expect(axis.time(9)).toBe("2026-06-15");
    expect(axis.time(-1)).toBe("2026-05-29"); // the Friday before the first bar
    expect(axis.index("2026-05-29")).toBe(-1);
  });
  it("puts a day in its week and its month", () => {
    const weeks = axisOf(["2026-06-01", "2026-06-08", "2026-06-15"], "Weekly");
    expect([weeks.index("2026-06-10"), weeks.index("2026-06-19"), weeks.index("2026-06-23")]).toEqual([1, 2, 3]);
    expect(weeks.time(3)).toBe("2026-06-22");
    const months = axisOf(["2026-05-01", "2026-06-01"], "Monthly");
    expect([months.index("2026-06-30"), months.index("2026-08-14"), months.index("2026-04-02")]).toEqual([1, 3, -1]);
  });
});

describe("what the tools draw", () => {
  it("has ten of them", () => {
    expect(DRAW_TOOLS).toHaveLength(10);
    expect(clicksOf("channel")).toBe(3);
  });
  it("a trend line ends at its point, or runs on to the last bar; a ray to the chart's edge", () => {
    const line = sketch("line", ["2026-06-01", 10], ["2026-06-03", 12]); // one dollar a bar
    expect(segs(line)).toEqual([[[0, 100], [20, 80]]]);
    expect(segs({ ...line, extend: true })).toEqual([[[0, 100], [80, 20]]]); // bar 8 at 18 dollars
    expect(segs({ ...line, tool: "ray" })).toEqual([[[0, 100], [200, -100]]]);
  });
  it("a horizontal line spans the chart, a horizontal ray starts at its bar", () => {
    expect(segs(sketch("hline", ["2026-06-03", 15]))).toEqual([[[0, 50], [200, 50]]]);
    expect(segs(sketch("hray", ["2026-06-03", 15]))).toEqual([[[20, 50], [200, 50]]]);
    expect(segs(sketch("vline", ["2026-06-03", 15]))).toEqual([[[20, 0], [20, 200]]]);
  });
  it("a price alert is a line across the chart with its bell and words; the price follows a drag", () => {
    const alert = { ...sketch("alert", ["2026-06-12", 15]), label: "above {} · change ≥ 5%" };
    expect(segs(alert)).toEqual([[[0, 50], [200, 50]]]);
    expect(texts(alert)).toEqual(["above 15.00 · change ≥ 5%"]);
    expect(texts(moveAll(alert, 0, 1.5, axis)!)).toEqual(["above 16.50 · change ≥ 5%"]);
    expect(hitOf(alert, s, [100, 52], 8)).toBe("line");
    expect(clicksOf("alert")).toBe(1);
  });
  it("a channel's second line runs through the third point, level with the first", () => {
    const [first, second] = segs(sketch("channel", ["2026-06-01", 10], ["2026-06-03", 12], ["2026-06-02", 14])); // 3 above 11
    expect(first).toEqual([[0, 100], [20, 80]]);
    expect(second).toEqual([[0, 70], [20, 50]]);
  });
  it("a fib retracement is 0 at the move's end and 1 at its start", () => {
    expect(texts(sketch("fib", ["2026-06-01", 10], ["2026-06-03", 20]))).toEqual([
      "0 (20.00)", "0.236 (17.64)", "0.382 (16.18)", "0.5 (15.00)", "0.618 (13.82)", "0.786 (12.14)", "1 (10.00)",
    ]);
  });
  it("measures the move in dollars, percent and bars", () => {
    expect(texts(sketch("measure", ["2026-06-01", 10], ["2026-06-04", 12.5]))).toEqual(["+2.50 (+25.00%) · 3 bars"]);
    expect(texts(sketch("measure", ["2026-06-04", 10], ["2026-06-03", 9]))).toEqual(["−1.00 (−10.00%) · -1 bar"]);
  });
});

describe("a position", () => {
  const long = { ...sketch("position"), points: finish("position", [{ time: "2026-06-01", price: 10 }, { time: "2026-06-02", price: 9 }], axis) };
  it("gets a target at 2R and room to the right", () => {
    expect(long.points.map((p) => p.price)).toEqual([10, 9, 12]);
    expect(axis.index(long.points[1].time)).toBe(15);
    expect(positionNumbers(long.points)).toMatchObject({ long: true, r: 2 });
    expect(texts(long)).toEqual(["Target 12.00 (+20.00%) · 2.0R", "Stop 9.00 (−10.00%)", "Long 10.00"]);
  });
  it("keeps its text inside the chart", () => {
    expect(textAt(long, 0, 300)).toMatchObject({ at: [105, 72] }); // its middle is at 75
    expect(textAt(long, 0, 170)).toMatchObject({ anchor: "middle" });
  });
  it("turns into a short when the stop is dragged over the entry, and keeps its R", () => {
    const short = movePoint(long, 1, { time: "2026-06-10", price: 10.5 }, axis)!;
    expect(short.points[2].price).toBe(9);
    expect(positionNumbers(short.points)).toMatchObject({ long: false, r: 2 });
  });
  it("keeps the target on the right side of the entry", () => {
    expect(movePoint(long, 2, { time: "2026-06-01", price: 9.5 }, axis)).toBeNull();
    expect(movePoint(long, 2, { time: "2026-06-04", price: 13 }, axis)!.points[2]).toEqual({ time: "2026-06-01", price: 13 });
    expect(movePoint(long, 0, { time: "2026-06-01", price: 8 }, axis)).toBeNull();
  });
});

describe("clicks and drags", () => {
  const rect = sketch("rect", ["2026-06-01", 10], ["2026-06-09", 15]); // x 0 to 50, y 50 to 100
  it("tells a rectangle's edge from its inside", () => {
    expect(hitOf(rect, s, [25, 52], 8)).toBe("line");
    expect(hitOf(rect, s, [25, 75], 8)).toBe("area");
    expect(hitOf(rect, s, [90, 75], 8)).toBeNull();
  });
  it("moves by bars and dollars, never to a price of zero", () => {
    expect(moveAll(rect, 1, 2, axis)!.points).toEqual([{ time: "2026-06-02", price: 12 }, { time: "2026-06-10", price: 17 }]);
    expect(moveAll(rect, 0, -10, axis)).toBeNull();
  });
  it("needs two different bars for a line, not for a rectangle", () => {
    const p = { time: "2026-06-01", price: 10 };
    expect(canAdd("line", [p], { ...p, price: 12 })).toBe(false);
    expect(canAdd("rect", [p], { ...p, price: 12 })).toBe(true);
  });
  it("snaps to the nearest of a bar's four prices when it is close", () => {
    const bar = { open: 12, high: 15, low: 11, close: 14 };
    expect(snap(15.8, bar, s.y)).toBe(15);
    expect(snap(18, bar, s.y)).toBe(18);
    expect(snap(18, undefined, s.y)).toBe(18);
  });
});

describe("minute bars", () => {
  // Thu 24 and Mon 28 December 2026, 5-minute bars, regular hours
  const day = (d: string) => Array.from({ length: 78 }, (_, i) => {
    const m = 570 + i * 5;
    return `${d}T${String(Math.floor(m / 60)).padStart(2, "0")}:${String(m % 60).padStart(2, "0")}`;
  });
  const times = [...day("2026-12-24"), ...day("2026-12-28").slice(0, 10)];
  const axis = axisOf(times, "5m");

  it("puts a time on its bar and a day on its open", () => {
    expect(axis.index("2026-12-24T10:32")).toBe(12);
    expect(axis.index("2026-12-28")).toBe(78);
    expect(axis.time(12)).toBe("2026-12-24T10:30");
  });

  it("counts on past both ends, over the night and the weekend, and back again", () => {
    expect(axis.time(88)).toBe("2026-12-28T10:20");
    expect(axis.time(78 * 2)).toBe("2026-12-29T09:30");
    expect(axis.time(-1)).toBe("2026-12-23T15:55");
    for (const i of [-400, -78, -1, 88, 155, 156, 500, 900]) expect(axis.index(axis.time(i))).toBe(i);
  });

  it("does the same with pre-market bars and with hours", () => {
    const hours = axisOf(["2026-12-24T03:30", "2026-12-24T09:30", "2026-12-24T19:30"], "1h");
    for (const i of [-40, -1, 3, 4, 20, 90]) expect(hours.index(hours.time(i))).toBe(i);
    expect(hours.time(3)).toBe("2026-12-25T03:30");
  });

  it("shows a minute drawing on the daily bars only when it spans days", () => {
    const line = (a: string, b: string): Sketch => ({ id: "x", tool: "line", points: [{ time: a, price: 1 }, { time: b, price: 2 }], colour: null, extend: false, label: "" });
    expect(visibleOn(line("2026-12-24T10:00", "2026-12-24T11:00"), "Daily")).toBe(false);
    expect(visibleOn(line("2026-12-24T10:00", "2026-12-24T11:00"), "5m")).toBe(true);
    expect(visibleOn(line("2026-12-24T10:00", "2026-12-28T11:00"), "Daily")).toBe(true);
    expect(axisOf(["2026-12-23", "2026-12-24", "2026-12-28"], "Daily").index("2026-12-24T10:00")).toBe(1);
  });
});
