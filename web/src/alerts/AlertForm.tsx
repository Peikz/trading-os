// One of your price alerts, new or changed: the price, the other conditions (all must be true in
// the same minute), how often it may fire, its last day and a note. What the conditions are comes
// from the API (trading_os/alert_conditions.py). Used by the alerts page and on the Chart.
import { useState } from "react";
import type { Alert, AlertBody, AlertCondition, Alerts, ConditionKind } from "../api";
import { Icon } from "../ui/Icon";
import { TickerInput } from "../shell/stockSearch";

export const EMPTY: AlertBody = { ticker: "", level: null, direction: "above", note: "", conditions: [], repeat: "once", until: null };

export const bodyOf = (a: Alert): AlertBody => ({
  ticker: a.ticker,
  level: a.level,
  direction: a.direction,
  note: a.note,
  conditions: a.conditions ?? [],
  repeat: a.repeat ?? "once",
  until: a.until || null,
  line: a.line ?? null,
});

/** An alert in words, also from a dashboard that still runs the older program. */
export const alertText = (a: Alert) => a.text ?? `${a.direction} ${a.level}`;

function ConditionRow({ kind, value, onChange, onRemove }: {
  kind: ConditionKind;
  value: AlertCondition;
  onChange: (c: AlertCondition) => void;
  onRemove: () => void;
}) {
  const number = kind.kind !== "time";
  // Typed text is kept as it is typed ("1."), and sent as a number
  const [typed, setTyped] = useState(String(value.value ?? ""));
  const type = (text: string) => {
    setTyped(text);
    onChange({ ...value, value: number ? (text.trim() === "" ? null : Number(text)) : text });
  };
  return (
    <li className="cond">
      <span className="cond-name">{kind.name}</span>
      {kind.sides.length > 1 ? (
        <select aria-label={`${kind.name}: side`} value={value.side} onChange={(e) => onChange({ ...value, side: e.target.value })}>
          {kind.sides.map((s) => (
            <option key={s.side} value={s.side}>
              {s.text}
            </option>
          ))}
        </select>
      ) : (
        <span className="muted">{kind.sides[0].text}</span>
      )}
      {kind.choices ? (
        <select aria-label={`${kind.name}: value`} value={typed} onChange={(e) => type(e.target.value)}>
          {kind.choices.map((n) => (
            <option key={n}>{n}</option>
          ))}
        </select>
      ) : (
        kind.default !== null && (
          <input
            aria-label={`${kind.name}: value`}
            className="num"
            type={number ? "number" : "time"}
            step={number ? "any" : undefined}
            value={typed}
            onChange={(e) => type(e.target.value)}
          />
        )
      )}
      {kind.unit && <span className="muted">{kind.unit}</span>}
      <button type="button" className="ghost icon-btn" aria-label={`Remove the condition ${kind.name}`} onClick={onRemove}>
        <Icon name="x" size={16} />
      </button>
      {kind.hint && <small className="muted">{kind.hint}</small>}
    </li>
  );
}

export function AlertForm({ menu, initial = EMPTY, submit, onSubmit, onCancel, tickerFixed = false }: {
  menu: Alerts | null;
  initial?: AlertBody;
  submit: string;
  /** Resolves when it is saved; a refusal is shown here and what was typed stays. */
  onSubmit: (a: AlertBody) => Promise<unknown>;
  onCancel?: () => void;
  tickerFixed?: boolean;
}) {
  const [ticker, setTicker] = useState(initial.ticker);
  const [level, setLevel] = useState(initial.level === null ? "" : String(initial.level));
  const [side, setSide] = useState(initial.direction);
  const [note, setNote] = useState(initial.note);
  const [repeat, setRepeat] = useState(initial.repeat);
  const [until, setUntil] = useState(initial.until ?? "");
  const [conds, setConds] = useState(() => initial.conditions.map((c, i) => ({ key: i, c })));
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const kinds = menu?.conditions;
  const max = menu?.max_conditions ?? 5;

  const addKind = (id: string) => {
    const kind = kinds?.find((k) => k.kind === id);
    if (!kind) return;
    const key = Math.max(-1, ...conds.map((x) => x.key)) + 1;
    setConds([...conds, { key, c: { kind: id, side: kind.sides[0].side, value: kind.default } }]);
  };
  const save = async () => {
    setBusy(true);
    setError(null);
    try {
      await onSubmit({
        ticker: ticker.trim(),
        level: level.trim() === "" ? null : Number(level),
        direction: side,
        note,
        conditions: conds.map((x) => x.c),
        repeat,
        until: until || null,
        line: initial.line ?? null,
      });
    } catch (e) {
      setError((e as Error).message);
    }
    setBusy(false);
  };

  return (
    <form
      className="alert-form"
      aria-label={submit}
      onSubmit={(e) => {
        e.preventDefault();
        save();
      }}
    >
      <div className="row">
        {tickerFixed ? <b>{ticker}</b> : <TickerInput label="Ticker" placeholder="Ticker" value={ticker} onChange={setTicker} />}
        <select aria-label="When it trades" value={side} onChange={(e) => setSide(e.target.value)}>
          {(menu?.directions ?? ["above", "below"]).map((d) => (
            <option key={d}>{d}</option>
          ))}
        </select>
        {initial.line ? (
          <span className="num">your line, now {initial.level?.toFixed(2)}</span>
        ) : <input
          aria-label="Price"
          type="number"
          step="any"
          min="0"
          placeholder={kinds ? "Price (or leave empty)" : "Price"}
          value={level}
          onChange={(e) => setLevel(e.target.value)}
        />}
      </div>
      {kinds && (
        <>
          {conds.length > 0 && (
            <ul className="conds" aria-label="Conditions">
              {conds.map(({ key, c }) => (
                <ConditionRow
                  key={key}
                  kind={kinds.find((k) => k.kind === c.kind)!}
                  value={c}
                  onChange={(next) => setConds((all) => all.map((x) => (x.key === key ? { key, c: next } : x)))}
                  onRemove={() => setConds((all) => all.filter((x) => x.key !== key))}
                />
              ))}
            </ul>
          )}
          {conds.length < max && (
            <div className="row">
              <select aria-label="Add a condition" value="" onChange={(e) => addKind(e.target.value)}>
                <option value="">+ Add a condition</option>
                {kinds.map((k) => (
                  <option key={k.kind} value={k.kind}>
                    {k.name}
                  </option>
                ))}
              </select>
              {conds.length > 0 && <span className="muted hint">All must be true at the same time.</span>}
            </div>
          )}
          <div className="row">
            <label>
              Push
              <select aria-label="How often" value={repeat} onChange={(e) => setRepeat(e.target.value)}>
                <option value="once">once, then it ends</option>
                <option value="daily">once a day</option>
              </select>
            </label>
            <label>
              Last day
              <input type="date" aria-label="Last day" value={until} onChange={(e) => setUntil(e.target.value)} />
            </label>
          </div>
        </>
      )}
      <div className="row">
        <input className="grow" aria-label="Note (in the push)" placeholder="Note (in the push)" value={note} onChange={(e) => setNote(e.target.value)} />
        <button type="submit" className="primary" disabled={busy}>
          {submit}
        </button>
        {onCancel && (
          <button type="button" onClick={onCancel}>
            Cancel
          </button>
        )}
      </div>
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
    </form>
  );
}
