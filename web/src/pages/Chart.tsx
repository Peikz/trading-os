// The Chart's lower panels (trading_os/chart_view.py): typed-in trend lines (the stock's notes are
// the Notes tab, places/chart/NotesTab.tsx)
// and anchored VWAPs with the saved marks. They sit in the Chart workspace's bottom panel
// (places/ChartWorkspace.tsx), which owns the chart itself.
import { useMemo, useState } from "react";
import { api, type ChartData } from "../api";

export function TypeIn({
  ticker,
  data,
  onSaved,
  onMessage,
}: {
  ticker: string;
  data: ChartData;
  onSaved: () => void;
  onMessage: (t: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const first = data.dates[0] ?? "";
  const [line, setLine] = useState({ d0: first, p0: "", d1: first, p1: "", label: "", extend: true });
  const [anchor, setAnchor] = useState({ day: first, label: "" });
  const fail = (e: Error) => onMessage(`Error: ${e.message}`);
  const dates = useMemo(() => data.dates, [data.dates]);
  return (
    <section>
      <button aria-expanded={open} onClick={() => setOpen((o) => !o)}>
        Type in a trend line or an anchor
      </button>
      {open && (
        <div className="form">
          <b>Trend line through two points (extended to today)</b>
          <div className="row">
            <select aria-label="First point: day" value={line.d0} onChange={(e) => setLine({ ...line, d0: e.target.value })}>
              {dates.map((d) => <option key={d}>{d}</option>)}
            </select>
            <input aria-label="First point: price" type="number" step="0.01" value={line.p0} onChange={(e) => setLine({ ...line, p0: e.target.value })} />
            <select aria-label="Second point: day" value={line.d1} onChange={(e) => setLine({ ...line, d1: e.target.value })}>
              {dates.map((d) => <option key={d}>{d}</option>)}
            </select>
            <input aria-label="Second point: price" type="number" step="0.01" value={line.p1} onChange={(e) => setLine({ ...line, p1: e.target.value })} />
          </div>
          <div className="row">
            <input aria-label="Line name (optional)" placeholder="Name (optional)" value={line.label} onChange={(e) => setLine({ ...line, label: e.target.value })} />
            <label className="check">
              <input type="checkbox" checked={line.extend} onChange={(e) => setLine({ ...line, extend: e.target.checked })} />
              Extend to today
            </label>
            <button
              onClick={() =>
                api
                  .addLine(ticker, { x0: line.d0, y0: Number(line.p0), x1: line.d1, y1: Number(line.p1), label: line.label, extend: line.extend })
                  .then(() => {
                    onMessage("Line saved.");
                    onSaved();
                  }, fail)
              }
            >
              Save line
            </button>
          </div>
          <b>Anchored VWAP from a day (an earnings gap, a base high or low)</b>
          <div className="row">
            <select aria-label="Anchor day" value={anchor.day} onChange={(e) => setAnchor({ ...anchor, day: e.target.value })}>
              {dates.map((d) => <option key={d}>{d}</option>)}
            </select>
            <input aria-label="Anchor name (optional)" placeholder="Name (optional)" value={anchor.label} onChange={(e) => setAnchor({ ...anchor, label: e.target.value })} />
            <button
              onClick={() =>
                api.addAnchor(ticker, anchor.day, anchor.label).then(() => {
                  onMessage("Anchor saved.");
                  onSaved();
                }, fail)
              }
            >
              Save anchor
            </button>
          </div>
        </div>
      )}
    </section>
  );
}
