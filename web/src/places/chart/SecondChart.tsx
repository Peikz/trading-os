// A second chart of the same stock beside the first (Emil, 23 Dec 2026), weekly unless you pick
// another: the same lines, arrows, levels and drawings, to look at. Drawing and comments are on the first.
import { useEffect, useState } from "react";
import { api, type ChartData, type ChartQuery } from "../../api";
import { DrawChart } from "../../components/DrawChart";
import type { Drawing } from "../../drawings/model";
import { Segmented } from "../../ui/kit";

export type Frame = "Daily" | "Weekly" | "Monthly";
const FRAMES = [["Daily", "D"], ["Weekly", "W"], ["Monthly", "M"]] as const;

export function SecondChart({ symbol, q, frame, onFrame, version, drawings }: { symbol: string; q: ChartQuery; frame: Frame; onFrame: (f: Frame) => void; version: number; drawings: Drawing[] }) {
  const [data, setData] = useState<ChartData | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    if (!symbol) return setData(null);
    let live = true;
    const timer = setTimeout(() => {
      // A weekly or monthly chart shows all its history; no dots or panes, which belong to the first
      api.chart(symbol, { ...q, timeframe: frame, span: frame === "Daily" ? q.span : "All", formula: "", panes: [] }).then(
        (d) => {
          if (!live) return;
          setData(d);
          setError(null);
        },
        (e: Error) => live && setError(e.message),
      );
    }, 120);
    return () => {
      live = false;
      clearTimeout(timer);
    };
  }, [symbol, q, frame, version]);
  const fresh = data !== null && data.ticker === symbol;
  return (
    <div className={`ws-chart second${fresh ? "" : " stale"}`}>
      {error && <p className="error ws-note">{error}</p>}
      {data && data.candles.length > 0 && <DrawChart data={data} height="fill" markerText={false} tool="none" drawing={{ drawings: fresh ? drawings : [] }} label="Second chart" steady={q.until !== undefined} />}
      <div className="second-frames">
        <Segmented label="Second chart bars" options={FRAMES} value={frame} onPick={onFrame} />
      </div>
    </div>
  );
}
