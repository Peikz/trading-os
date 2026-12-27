// A position drawn on the Chart as a trade (27 Dec 2026): how many shares, what the stop and a bad
// gap would cost, and with borrowed money what is borrowed and where a margin call would come. All
// numbers are from trading_os/trade_size.py; nothing is sent to Saxo.
import { useEffect, useState } from "react";
import { api, type TradeAsk, type TradeSize } from "../../api";
import type { Drawing } from "../../drawings/model";
import { positionNumbers } from "../../drawings/model";
import { copy } from "../../format";
import { CHART_MARGIN_KEY, usePref } from "../../shell/prefs";
import { Icon } from "../../ui/Icon";

const MARGIN = { on: false, need: "50", rate: "8" };
const money = (x: number) => `$${x.toLocaleString("en-US", { maximumFractionDigits: Math.abs(x) < 10 ? 2 : 0 })}`;
const price = (x: number) => x.toFixed(x >= 1 ? 2 : 4);
/** A typed number above 0; anything else counts as left empty. */
const typed = (s: string) => (Number(s) > 0 ? Number(s) : undefined);

/** What to ask the API for a position with these choices. */
export function askFor(symbol: string, d: Drawing, last: number | null, risk: string, shares: string, kind: string, margin: typeof MARGIN): TradeAsk {
  const [entry, stop, target] = d.points.map((p) => p.price);
  return {
    ticker: symbol,
    direction: positionNumbers(d.points).long ? "long" : "short",
    entry,
    stop,
    target,
    last: last ?? undefined,
    risk_pct: typed(risk),
    shares: typed(shares) && Math.floor(Number(shares)) >= 1 ? Math.floor(Number(shares)) : undefined,
    kind: kind || undefined,
    margin: margin.on,
    need_pct: typed(margin.need),
    rate_pct: margin.rate.trim() !== "" && Number(margin.rate) >= 0 ? Number(margin.rate) : undefined,
  };
}

function Fact({ label, value, note, bad }: { label: string; value: string; note?: string; bad?: boolean }) {
  return (
    <div>
      <span>{label}</span>
      <b className={`num${bad ? " down" : ""}`}>{value}</b>
      {note && <small className="muted num">{note}</small>}
    </div>
  );
}

export function TradeBox({ symbol, drawing, last, onClose, onSaved }: { symbol: string; drawing: Drawing; last: number | null; onClose: () => void; onSaved: () => void }) {
  const [risk, setRisk] = useState("");
  const [shares, setShares] = useState("");
  const [kind, setKind] = useState("");
  const [margin, setMargin] = usePref(CHART_MARGIN_KEY, MARGIN);
  const [size, setSize] = useState<TradeSize | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const [busy, setBusy] = useState(false);
  // The live price moves every few seconds, and only picks between limit and stop
  const [seen] = useState(last);
  const ask = askFor(symbol, drawing, seen, risk, shares, kind, margin);
  const key = JSON.stringify(ask);
  useEffect(() => {
    let live = true;
    setDone(null);
    setCopied(false);
    const timer = setTimeout(
      () =>
        api.tradeSize(JSON.parse(key) as TradeAsk).then(
          (s) => {
            if (!live) return;
            setSize(s);
            setError(null);
          },
          (e: Error) => {
            if (!live) return;
            setSize(null); // the old numbers are another trade's
            setError(e.message);
          },
        ),
      150,
    );
    return () => {
      live = false;
      clearTimeout(timer);
    };
  }, [key]);

  const n = positionNumbers(drawing.points);
  const [entry, stop, target] = drawing.points.map((p) => p.price);
  const s = size;
  const ok = s !== null && s.shares > 0;
  const save = () => {
    setBusy(true);
    api
      .tradePlan(ask)
      .then(
        (r) => {
          setDone(r.message);
          onSaved();
        },
        (e: Error) => setError(e.message),
      )
      .finally(() => setBusy(false));
  };
  return (
    <div className="alert-box trade-box" role="dialog" aria-label="Shares and risk">
      <div className="trade-title">
        <b>
          {n.long ? "Long" : "Short"} {symbol}
        </b>
        <span className="num muted">
          {price(entry)} · stop {price(stop)} · target {price(target)} ({n.r.toFixed(1)}R)
        </span>
        <button type="button" className="ghost icon-btn" aria-label="Close" onClick={onClose}>
          <Icon name="x" size={14} />
        </button>
      </div>
      <div className="row">
        <label>
          Risk, % of acct
          <input type="number" min="0" step="0.05" inputMode="decimal" placeholder={s ? String(s.usual_risk_pct) : ""} value={risk} onChange={(e) => setRisk(e.target.value)} />
        </label>
        <label>
          Shares
          <input type="number" min="1" step="1" inputMode="numeric" placeholder={s ? String(s.suggested) : ""} value={shares} onChange={(e) => setShares(e.target.value)} />
        </label>
        <label>
          Order
          <select value={kind || (s?.kind ?? "")} onChange={(e) => setKind(e.target.value)}>
            {Object.entries(s?.kinds ?? {}).map(([k, text]) => (
              <option key={k} value={k}>
                {text}
              </option>
            ))}
          </select>
        </label>
      </div>
      <div className="row">
        <label className="check">
          <input type="checkbox" checked={margin.on} onChange={(e) => setMargin({ ...margin, on: e.target.checked })} />
          Use margin
        </label>
        {margin.on && (
          <>
            <label title="The share of the position you must have yourself. It differs per stock: see Saxo's order ticket.">
              Margin, %
              <input type="number" min="1" max="100" step="1" inputMode="decimal" value={margin.need} onChange={(e) => setMargin({ ...margin, need: e.target.value })} />
            </label>
            <label>
              Interest, %/yr
              <input type="number" min="0" step="0.1" inputMode="decimal" value={margin.rate} onChange={(e) => setMargin({ ...margin, rate: e.target.value })} />
            </label>
          </>
        )}
      </div>
      {error && <p className="error hint">{error}</p>}
      {s?.warnings.map((w) => (
        <p key={w} className="warn hint" role="alert">
          {w}
        </p>
      ))}
      {ok && (
        <>
          <div className="trade-facts" aria-label="The trade's numbers">
            <Fact label="Shares" value={s.shares.toLocaleString("en-US")} note={shares === "" && s.capped ? "held down by the limit" : undefined} />
            <Fact label="Position" value={money(s.position_usd!)} note={`${s.position_pct!.toFixed(0)}% of account`} />
            <Fact label="Loss at the stop" value={money(s.risk_usd!)} note={`${s.risk_pct!.toFixed(2)}%${s.currency === "USD" ? "" : ` · ${Math.round(s.risk_usd! * s.usd_rate).toLocaleString("en-US")} ${s.currency}`}`} bad />
            {(margin.on || s.borrowed_usd! > 0) && (
              <>
                <Fact label="Borrowed" value={money(s.borrowed_usd!)} note={s.borrowed_usd! > 0 ? `about ${money(s.interest_day_usd!)} interest a day` : undefined} />
                <Fact label="All you hold" value={`${s.leverage!.toFixed(2)}x`} note={`${money(s.exposure_usd!)}, with open positions`} />
                <Fact label="Margin call at" value={s.call_price == null ? "–" : price(s.call_price)} note={s.call_price == null ? undefined : `${((s.call_price / entry - 1) * 100).toFixed(0)}% from the entry`} />
              </>
            )}
          </div>
          {s.gaps!.length > 0 && (
            <p className="hint">
              If it opens past your stop:{" "}
              {s.gaps!.map((g, i) => (
                <span key={g.pct} className="num">
                  {i > 0 && " · "}
                  {n.long ? "−" : "+"}
                  {g.pct}% costs <b className="down">{g.loss_pct.toFixed(1)}%</b>
                </span>
              ))}{" "}
              of the account.
            </p>
          )}
          <div className="row trade-order">
            <code>{s.order}</code>
            <button type="button" onClick={() => copy(s.order!).then(() => setCopied(true), () => setError("The browser blocked copying: select the line instead."))}>
              <Icon name={copied ? "check" : "copy"} size={16} /> {copied ? "Copied" : "Copy for Saxo"}
            </button>
            <button type="button" className="primary" disabled={busy || done !== null} onClick={save}>
              Save as plan
            </button>
          </div>
        </>
      )}
      {done && (
        <p className="ok hint" role="status">
          {done}
        </p>
      )}
      <p className="muted hint">The account size is from your settings, not Saxo&apos;s balance. Nothing is sent to Saxo.</p>
    </div>
  );
}
