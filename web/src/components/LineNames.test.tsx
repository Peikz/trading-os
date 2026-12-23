import { render, screen } from "@testing-library/react";
import { LineNames } from "./DrawChart";

const candle = (time: string) => ({ time, open: 1, high: 1, low: 1, close: 1, volume: 1 });
const data: Parameters<typeof LineNames>[0]["data"] = {
  candles: ["2026-06-01", "2026-06-02", "2026-06-03"].map(candle),
  lines: [{ name: "MA 10", colour: "#ff0000", scale: "right", pts: [{ time: "2026-06-02", value: 2 }, { time: "2026-06-03", value: 3.456 }] }],
  avwaps: [{ name: "AVWAP base", colour: "#00ff00", pts: [{ time: "2026-06-03", value: 9 }] }],
};
const names = () => screen.getAllByRole("listitem").map((x) => x.textContent);

describe("LineNames", () => {
  it("names each line with its value on the bar under the crosshair, else on the last bar", () => {
    const { rerender } = render(<LineNames data={data} bar={null} />);
    expect(names()).toEqual(["MA 10 3.46", "AVWAP base 9.00"]);
    rerender(<LineNames data={data} bar={1} />);
    expect(names()).toEqual(["MA 10 2.00", "AVWAP base –"]);
    rerender(<LineNames data={data} bar={7} />); // past the last bar
    expect(names()).toEqual(["MA 10 3.46", "AVWAP base 9.00"]);
  });

  it("shows nothing when no line is on", () => {
    render(<LineNames data={{ ...data, lines: [], avwaps: [] }} bar={null} />);
    expect(screen.queryByRole("list")).not.toBeInTheDocument();
  });
});
