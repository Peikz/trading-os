// What a bar on the chart is: a menu of minutes, then a day, a week or a month.
import { MINUTES } from "../../drawings/model";
import { Icon } from "../../ui/Icon";
import { Segmented, usePopover } from "../../ui/kit";

const FRAMES = [["Daily", "D"], ["Weekly", "W"], ["Monthly", "M"]] as const;
const NAMES: Record<string, string> = { "1m": "1 minute", "5m": "5 minutes", "15m": "15 minutes", "30m": "30 minutes", "1h": "1 hour" };

export function Frames({ value, onPick, label = "Bars", minutes = true }: { value: string; onPick: (v: string) => void; label?: string; minutes?: boolean }) {
  const { open, setOpen, ref } = usePopover();
  const on = value in MINUTES;
  return (
    <div className="frames">
      {minutes && (
        <div className="popover-wrap" ref={ref}>
          <button type="button" className={on ? "on" : ""} aria-label={`${label}: minutes${on ? `, now ${NAMES[value]}` : ""}`} aria-expanded={open} title="Minute bars" onClick={() => setOpen(!open)}>
            {on ? value : "Min"}
            <Icon name="down" size={14} />
          </button>
          {open && (
            <div className="popover left frame-menu" role="menu" aria-label="Minute bars">
              {Object.keys(MINUTES).map((m) => (
                <button
                  key={m}
                  type="button"
                  role="menuitemradio"
                  aria-checked={value === m}
                  className={`ghost${value === m ? " on" : ""}`}
                  onClick={() => {
                    onPick(m);
                    setOpen(false);
                  }}
                >
                  {NAMES[m]}
                </button>
              ))}
            </div>
          )}
        </div>
      )}
      <Segmented label={label} options={FRAMES} value={value as "Daily"} onPick={onPick} />
    </div>
  );
}
