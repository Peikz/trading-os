// Rule check (trading_os/rule_check.py): did a trade follow the rules? The code fills in what it
// can check; "cannot check" never counts as ok. You confirm yes or no with a reason; your answers
// are append-only in the data repo. Open trades show what is known so far.
import { useCallback, useEffect, useState } from "react";
import { api, type RuleCheckData, type TradeRules } from "../../api";
import { About } from "../../ui/kit";

const STATUS = { ok: "OK", differs: "Differs", unknown: "Cannot check" } as const;
const PROPOSED = { yes: "yes", no: "no", unclear: "unclear" } as const;

export function useRuleCheck() {
  const [data, setData] = useState<RuleCheckData | null>(null);
  const load = useCallback(() => {
    // The journal works without it: a failed check just leaves the panel out
    api.ruleCheck().then(setData, () => setData(null));
  }, []);
  useEffect(() => {
    load();
    window.addEventListener("trading-os:journal", load);
    return () => window.removeEventListener("trading-os:journal", load);
  }, [load]);
  return [data, setData] as const;
}

/** The short mark for the trade table: your answer, or that it waits for you. */
export function ruleMark(rules: TradeRules | undefined): string {
  if (!rules) return "–";
  if (rules.answer) return rules.answer.followed ? "yes" : "no";
  return `${PROPOSED[rules.proposed]}?`;
}

function Items({ rules }: { rules: TradeRules }) {
  return (
    <ul className="rule-items">
      {rules.items.map((i) => (
        <li key={i.item}>
          <b>{i.label}:</b>{" "}
          <span className={i.status === "ok" ? "up" : i.status === "differs" ? "down" : "muted"}>{STATUS[i.status]}</span>{" "}
          <span className="muted">{i.reason}</span>
        </li>
      ))}
    </ul>
  );
}

export function RuleCheck({
  rules,
  reasons,
  onSaved,
}: {
  rules: TradeRules;
  reasons: Record<string, string>;
  onSaved: (data: RuleCheckData) => void;
}) {
  const [followed, setFollowed] = useState<boolean | null>(rules.answer?.followed ?? null);
  const [reason, setReason] = useState(rules.answer?.reason ?? "");
  const [note, setNote] = useState(rules.answer?.note ?? "");
  const [message, setMessage] = useState<string | null>(null);
  const save = () =>
    api.saveRuleAnswer({ trade_id: rules.trade_id, followed: followed!, reason, note }).then(
      (d) => {
        onSaved(d);
        setMessage("Saved.");
      },
      (e: Error) => setMessage(`Error: ${e.message}`),
    );
  return (
    <section className="card" aria-label="Rule check">
      <b>Did this trade follow the rules?</b>
      <p className="muted">
        Proposed: {PROPOSED[rules.proposed]}
        {rules.answer ? ` · your answer: ${rules.answer.followed ? "yes" : "no"}` : " · not confirmed yet"}
      </p>
      <Items rules={rules} />
      <div className="row" role="radiogroup" aria-label="Followed the rules">
        {[true, false].map((v) => (
          <label key={String(v)} className="check">
            <input type="radio" name={`rules-${rules.trade_id}`} checked={followed === v} onChange={() => setFollowed(v)} />
            {v ? "Yes" : "No"}
          </label>
        ))}
        <select aria-label="Reason" value={reason} onChange={(e) => setReason(e.target.value)}>
          <option value="">Reason</option>
          {Object.entries(reasons).map(([key, label]) => (
            <option key={key} value={key}>
              {label}
            </option>
          ))}
        </select>
      </div>
      <input aria-label="Why, in your words" placeholder="Why, in your words (optional)" value={note} onChange={(e) => setNote(e.target.value)} />
      <button onClick={save} disabled={followed === null || (!followed && !reason)}>
        Save answer
      </button>
      {message && <p className={message.startsWith("Error") ? "error" : "ok"}>{message}</p>}
    </section>
  );
}

/** Open trades: the same items as far as they are known. Confirmed once the trade is closed. */
export function OpenRuleChecks() {
  const [data] = useRuleCheck();
  const open = Object.values(data?.checks ?? {}).filter((c) => c.open);
  if (!open.length) return null;
  return (
    <About label="Rule check so far (open positions)">
      {open.map((c) => (
        <div key={c.trade_id}>
          <b className="ticker">{c.ticker}</b>
          <Items rules={c} />
        </div>
      ))}
      <p className="muted">You confirm a trade under Trades once it is closed.</p>
    </About>
  );
}
