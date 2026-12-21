// The run menu: "Run  All today (4)". One line per scan run of today (its name, its time in New York
// and Copenhagen, how many stocks to act on it found), "All today", and the runs of earlier days.
// Today, All scans and the Screener's Scan hits page share it.
import type { TodayRuns } from "../api";
import { ALL, runTimes } from "../shell/todayRun";
import { usePopover } from "./kit";
import { Icon } from "./Icon";

export function RunMenu({
  runs,
  value,
  onPick,
  earlier = [],
  noAll,
}: {
  runs: TodayRuns | null;
  value: string;
  onPick: (id: string) => void;
  earlier?: { id: string; label: string }[];
  /** Leave out "All today" (a table is one run's) */
  noAll?: boolean;
}) {
  const { open, setOpen, ref } = usePopover();
  const current =
    value === ALL
      ? runs
        ? `${runs.all.label} (${runs.all.count})`
        : "All today"
      : (() => {
          const r = runs?.runs.find((x) => x.id === value);
          if (r) return `${r.name} (${r.count})`;
          return earlier.find((x) => x.id === value)?.label ?? value;
        })();
  const choose = (id: string) => {
    onPick(id);
    setOpen(false);
  };
  return (
    <div className="popover-wrap" ref={ref}>
      <button className="fbtn" aria-expanded={open} aria-haspopup="listbox" onClick={() => setOpen(!open)}>
        <span className="flabel">Run</span>
        {current}
        <Icon name="down" size={14} />
      </button>
      {open && (
        <div className="popover left menu" role="listbox" aria-label="Run">
          {!noAll && (
            <button role="option" aria-selected={value === ALL} onClick={() => choose(ALL)}>
              <span>{runs?.all.label ?? "All today"}</span>
              <span className="muted num">{runs?.all.count ?? ""}</span>
            </button>
          )}
          {(runs?.runs ?? []).map((r) => (
            <button key={r.id} role="option" aria-selected={value === r.id} onClick={() => choose(r.id)}>
              <span>
                {r.name}
                <small className="muted"> {runTimes(r)}</small>
              </span>
              <span className="muted num">{r.count}</span>
            </button>
          ))}
          {earlier.length > 0 && <div className="menu-label">Earlier runs</div>}
          {earlier.map((r) => (
            <button key={r.id} role="option" aria-selected={value === r.id} onClick={() => choose(r.id)}>
              <span>{r.label}</span>
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
