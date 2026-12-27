// A second chart of the same stock beside the first (Emil, 23 Dec 2026), weekly unless you pick
// another, or three of them in a square with the first (27 Dec 2026): the same lines, arrows, levels and drawings, to look at. Drawing and comments are on the first.
import { useMemo } from "react";
import type { ChartQuery } from "../../api";
import { DrawChart } from "../../components/DrawChart";
import { type Drawing, MINUTES, visibleOn } from "../../drawings/model";
import { useChartData } from "../../live/useLive";
import { Frames } from "./Frames";

export type Frame = string;

export function SecondChart({ symbol, q, frame, onFrame, version, drawings, log, label = "Second chart" }: { symbol: string; q: ChartQuery; frame: Frame; onFrame: (f: Frame) => void; version: number; drawings: Drawing[]; log: boolean; label?: string }) {
  // The replay goes by day, week or month
  const shown = q.until && frame in MINUTES ? "Daily" : frame;
  const asked = useMemo(
    // A weekly or monthly chart shows all its history; no dots or panes, which belong to the first
    () => ({ ...q, timeframe: shown, span: shown === "Weekly" || shown === "Monthly" ? "All" : q.span, formula: "", panes: [], day: undefined }),
    [q, shown],
  );
  const { data, error } = useChartData(symbol, asked, version);
  const fresh = data !== null && data.ticker === symbol;
  return (
    <div className={`ws-chart second${fresh ? "" : " stale"}`}>
      {error && <p className="error ws-note">{error}</p>}
      {data && data.candles.length > 0 && <DrawChart data={data} height="fill" markerText={false} tool="none" drawing={{ drawings: fresh ? drawings.filter((d) => visibleOn(d, data.timeframe)) : [] }} label={label} profile={q.profile} steady={q.until !== undefined || !!data.live?.poll} log={log} />}
      {data && fresh && data.candles.length === 0 && <p className="muted ws-empty">{data.live?.note ?? `No bars for ${symbol} here.`}</p>}
      <div className="second-frames">
        <Frames label={`${label} bars`} value={shown} onPick={onFrame} minutes={!q.until} />
      </div>
    </div>
  );
}
