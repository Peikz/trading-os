// The Chart's top bar: step arrows, the ticker with its grade, last price and change, D / W / M,
// the Indicators and Lines popovers, and "Today's hits · 3 of 9". On a phone it becomes a
// header line (‹ ticker last change ›) with the details under it; D/W/M, Indicators and Lines
// move to the tools row under the chart (ToolsRow).
import { useState } from "react";
import type { ChartData, ChartListRow, ChartQuery, LiveQuotes } from "../../api";
import { GradeBadge } from "../../components/Card";
import { FormulaMenu } from "../../components/FormulaMenu";
import { type Tool } from "../../components/DrawChart";
import { LAST_FORMULA_KEY, MAX_PANES, readPref } from "../../shell/prefs";
import { DRAW_TOOLS, MINUTES } from "../../drawings/model";
import { nameOf, useNames } from "../../shell/symbols";
import { Icon } from "../../ui/Icon";
import { TickerInput } from "../../shell/stockSearch";
import { Segmented, usePopover } from "../../ui/kit";
import { WatchButton } from "../today/WatchNote";
import { Frames } from "./Frames";
import type { Setup } from "./setups";

export const LINES = ["MA10", "MA20", "MA50", "MA200", "EMA9", "EMA21"];
const SPANS = ["3M", "6M", "1Y", "2Y", "All"];
const TOOLS: [Tool, string, string][] = [
  ["none", "pan", "Pan, and select a drawing"],
  ...DRAW_TOOLS.map(([id, name]): [Tool, string, string] => [id, id, name]),
  ["alert", "bell", "Price alert (click a price)"],
  ["comment", "comment", "Write a comment (click a bar)"],
];
/** A phone fits about eight tools before the row must be swiped: the bell comes right after the pan tool. */
const PHONE_TOOLS = [TOOLS[0], ...TOOLS.filter(([id]) => id === "alert"), ...TOOLS.slice(1).filter(([id]) => id !== "alert")];

/** What can be drawn under the price (ids as in trading_os/chart_view.py). */
const PANES: [string, string][] = [
  ["rs", "RS vs QQQ"],
  ["grp", "Industry"],
  ["rsi", "RSI 14"],
  ["macd", "MACD 12-26"],
  ["stoc", "Stochastic 14-3"],
  ["atr", "ATR %"],
];

const pct = (x: number | null) => (x === null ? "" : `${x >= 0 ? "+" : ""}${x.toFixed(2)}%`);

type Now = LiveQuotes["quotes"][string];
/** Last and % change: the last trade, else the list's snapshot numbers, else the chart's last two bars. */
export function quote(row: ChartListRow | undefined, data: ChartData | null, symbol: string, now?: Now) {
  if (now && (now.chg_pct !== null || !row)) return { last: now.last, chg: now.chg_pct };
  if (row && row.last !== null) return { last: row.last, chg: row.chg_pct };
  const c = data && data.ticker === symbol ? data.candles : [];
  if (c.length === 0) return { last: null, chg: null };
  const last = c[c.length - 1].close;
  if (data!.timeframe in MINUTES) {
    const before = data!.levels.find((l) => l.name === "prior close")?.price;
    return { last, chg: before ? (last / before - 1) * 100 : null };
  }
  return { last, chg: c.length > 1 ? (last / c[c.length - 2].close - 1) * 100 : null };
}

export interface BarProps {
  symbol: string;
  row: ChartListRow | undefined;
  /** The stock's last trade while there is trading, and the state of the session. */
  now?: Now;
  live: LiveQuotes | null;
  data: ChartData | null;
  q: ChartQuery;
  setQ: (f: (q: ChartQuery) => ChartQuery) => void;
  position: string;
  canPrev: boolean;
  canNext: boolean;
  onStep: (by: 1 | -1) => void;
  watching: boolean;
  onWatch: () => void;
  sideOpen: boolean;
  onSide: () => void;
  /** The stock panel, when it is beside the chart; null when it is under it. */
  stockOpen: boolean | null;
  onStock: () => void;
  second: boolean;
  onSecond: () => void;
  four: boolean;
  onFour: () => void;
  /** Save the chart as a picture in your notes; null while there is no chart of ours. */
  onPicture: (() => void) | null;
  /** TradingView's chart is shown in the place of ours. */
  tv: boolean;
  onTv: () => void;
  /** "off" when it can be started, null when this program can't replay yet. */
  replay: "off" | "pick" | "on" | null;
  onReplay: () => void;
  setups: SetupsProps;
}

export interface SetupsProps {
  list: Setup[];
  onSave: (name: string) => void;
  onUse: (s: Setup) => void;
  onRemove: (name: string) => void;
}

/** `id` added to the panes, or taken away when it is there; never more than fit. */
export const withPane = (panes: string[], id: string): string[] =>
  panes.includes(id) ? panes.filter((p) => p !== id) : panes.length >= MAX_PANES ? panes : [...panes, id];

/** The chart's look under a name: one press puts it back. */
function Setups({ list, onSave, onUse, onRemove }: SetupsProps) {
  const [name, setName] = useState("");
  return (
    <form
      className="setups"
      onSubmit={(e) => {
        e.preventDefault();
        if (name.trim()) onSave(name.trim());
        setName("");
      }}
    >
      <h4>My setups</h4>
      {list.length > 0 && (
        <ul aria-label="My setups">
          {list.map((s) => (
            <li key={s.name}>
              <button type="button" onClick={() => onUse(s)}>
                {s.name}
              </button>
              <button type="button" className="ghost icon-btn" aria-label={`Remove the setup ${s.name}`} title="Remove" onClick={() => onRemove(s.name)}>
                <Icon name="x" size={12} />
              </button>
            </li>
          ))}
        </ul>
      )}
      <div className="row">
        <input aria-label="Name of the setup" placeholder="Name, e.g. EP" maxLength={24} value={name} onChange={(e) => setName(e.target.value)} />
        <button type="submit" disabled={!name.trim()} title="Keeps the bars, averages, panes, dots, arrows, scale and second chart">
          Save this chart
        </button>
      </div>
    </form>
  );
}

function Indicators({ q, setQ, setups }: Pick<BarProps, "q" | "setQ" | "setups">) {
  const { open, setOpen, ref } = usePopover();
  const toggle = (l: string) =>
    setQ((x) => ({ ...x, lines: x.lines.includes(l) ? x.lines.filter((y) => y !== l) : [...x.lines, l] }));
  const panes = q.panes ?? [];
  const togglePane = (id: string) => setQ((x) => ({ ...x, panes: withPane(x.panes ?? [], id) }));
  return (
    <div className="popover-wrap" ref={ref}>
      <button aria-expanded={open} onClick={() => setOpen(!open)}>
        Indicators
        <Icon name="down" size={14} />
      </button>
      {open && (
        <div className="popover left" role="dialog" aria-label="Indicators">
          <h4>Moving averages</h4>
          <div className="check-grid">
            {LINES.map((l) => (
              <label key={l} className="check">
                <input type="checkbox" checked={q.lines.includes(l)} onChange={() => toggle(l)} />
                {l}
              </label>
            ))}
          </div>
          <h4>Under the price</h4>
          <div className="check-grid">
            {[...PANES, ...panes.filter((p) => p.startsWith("f:")).map((p): [string, string] => [p, p.slice(2)])].map(([id, text]) => (
              <label key={id} className="check">
                <input type="checkbox" checked={panes.includes(id)} disabled={!panes.includes(id) && panes.length >= MAX_PANES} onChange={() => togglePane(id)} />
                <span className="pane-pick">{text}</span>
              </label>
            ))}
          </div>
          <label className="check" title="How many shares traded at each price over the bars in view">
            <input type="checkbox" checked={q.profile === true} onChange={(e) => setQ((x) => ({ ...x, profile: e.target.checked }))} />
            Volume at price
          </label>
          <p className="muted hint">Up to {MAX_PANES} under the price. Your own: write it under Formula.</p>
          <Setups {...setups} />
        </div>
      )}
    </div>
  );
}

function Lines({ data, q, setQ }: Pick<BarProps, "data" | "q" | "setQ">) {
  const { open, setOpen, ref } = usePopover();
  const anchor = (name: string) =>
    setQ((x) => ({ ...x, anchors: x.anchors.includes(name) ? x.anchors.filter((y) => y !== name) : [...x.anchors, name] }));
  return (
    <div className="popover-wrap" ref={ref}>
      <button aria-expanded={open} onClick={() => setOpen(!open)}>
        Lines
        <Icon name="down" size={14} />
      </button>
      {open && (
        <div className="popover left" role="dialog" aria-label="Lines">
          {q.timeframe in MINUTES ? (
            <>
              <label className="check">
                <input type="checkbox" checked={q.ext !== false} onChange={(e) => setQ((x) => ({ ...x, ext: e.target.checked }))} />
                Pre-market and after hours
              </label>
              <h4>Last day shown</h4>
              <div className="row">
                <input type="date" aria-label="Last day shown" value={q.day ?? ""} onChange={(e) => setQ((x) => ({ ...x, day: e.target.value || undefined }))} />
                {q.day && (
                  <button type="button" onClick={() => setQ((x) => ({ ...x, day: undefined }))}>
                    Newest
                  </button>
                )}
              </div>
            </>
          ) : (
            <>
              <h4>Show</h4>
              <Segmented label="Show" options={SPANS} value={q.span} onPick={(v) => setQ((x) => ({ ...x, span: v }))} />
              <h4>History</h4>
              <Segmented
                label="History"
                options={[["2y", "2 years"], ["10y", "10 years"]] as const}
                value={q.period as "2y" | "10y"}
                onPick={(v) => setQ((x) => ({ ...x, period: v }))}
              />
            </>
          )}
          {!(q.timeframe in MINUTES) && (
            <label className="check">
              <input type="checkbox" checked={q.earnings !== false} onChange={(e) => setQ((x) => ({ ...x, earnings: e.target.checked }))} />
              Earnings days (E)
            </label>
          )}
          {q.timeframe === "Daily" && data?.live?.keys && (
            <label className="check">
              <input type="checkbox" checked={q.news !== false} onChange={(e) => setQ((x) => ({ ...x, news: e.target.checked }))} />
              News on gap days (N)
            </label>
          )}
          <Compare q={q} setQ={setQ} />
          {data && Object.keys(data.quick_anchors).length > 0 && (
            <>
              <h4>Anchored VWAP from</h4>
              <div className="pills" role="group" aria-label="Anchored VWAP from">
                {Object.entries(data.quick_anchors).map(([name, day]) => (
                  <button key={name} title={day} className={q.anchors.includes(name) ? "on" : ""} onClick={() => anchor(name)}>
                    {name}
                  </button>
                ))}
              </div>
            </>
          )}
        </div>
      )}
    </div>
  );
}

/** Another stock on the same chart, from the same start. */
function Compare({ q, setQ }: Pick<BarProps, "q" | "setQ">) {
  const [text, setText] = useState("");
  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        const other = text.trim().toUpperCase();
        if (other) setQ((x) => ({ ...x, compare: other }));
        setText("");
      }}
    >
      <h4>Compare with</h4>
      <div className="row">
        <TickerInput label="Compare with a stock" placeholder={q.compare ?? "Ticker, e.g. QQQ"} value={text} onChange={setText} />
        <button type="submit" disabled={!text.trim()}>
          Compare
        </button>
        {q.compare && (
          <button type="button" onClick={() => setQ((x) => ({ ...x, compare: undefined }))}>
            Remove {q.compare}
          </button>
        )}
      </div>
    </form>
  );
}

const SESSION = { pre: "Pre-market", regular: "Live", post: "After hours", closed: "" };
/** A dot beside the price while it is the last trade and not the last close. */
function LiveDot({ now, live }: Pick<BarProps, "now" | "live">) {
  if (!now || !live) return null;
  const text = `${SESSION[live.state]}: the last trade at ${live.at} New York (Alpaca's IEX feed)`;
  return <i className={`live-dot ${live.state}`} role="img" aria-label={text} title={text} />;
}

/** Dots over the bars where your own formula was true. */
function Formula({ data, q, setQ }: Pick<BarProps, "data" | "q" | "setQ">) {
  const last = readPref<string>(LAST_FORMULA_KEY, "");
  const info = data?.formula;
  return (
    <FormulaMenu
      button={
        <>
          Formula
          {q.formula && info && !info.error && <span className="muted num"> · {info.true}</span>}
          <Icon name="down" size={14} />
        </>
      }
      className={q.formula ? "on" : ""}
      title={q.formula ? `Dots where: ${q.formula}` : "Mark the bars where your own formula was true"}
      dialog="Formula on the chart"
      hint="TC2000 notation, worked out on the bars you see."
      initial={q.formula ?? ""}
      suggestions={last && last !== q.formula ? [{ name: "Your last Screener formula", text: last }] : []}
      actions={[
        { label: "Show on the chart", yesNo: true, run: (formula) => setQ((x) => ({ ...x, formula })) },
        ...((q.panes ?? []).length < MAX_PANES
          ? [{ label: "Draw under the price", run: (text: string) => setQ((x) => ({ ...x, panes: withPane((x.panes ?? []).filter((p) => p !== `f:${text}`), `f:${text}`) })) }]
          : []),
      ]}
      numberHint="Gives a number: draw it under the price."
    >
      {q.formula && (
        <div className="row formula-now">
          <span className={info?.error ? "error" : "muted"}>
            {info?.error ?? (info ? `True on ${info.true} of ${info.known} bars (blue dots).` : "")}
          </span>
          <button type="button" onClick={() => setQ((x) => ({ ...x, formula: "" }))}>
            Remove the dots
          </button>
        </div>
      )}
    </FormulaMenu>
  );
}

const SHOW: ["levels" | "hits" | "fills" | "comments", string, string][] = [
  ["hits", "Scan hits", "The amber arrows where a scan found this stock"],
  ["fills", "My trades", "The green and red arrows for your buys and sells"],
  ["levels", "Pivot and stops", "The pivot, entry and stop lines"],
  ["comments", "Comments", "Your comments and notes on this stock"],
];

/** The arrows and lines on the chart, one tap each (remembered in the browser). */
export function ShowChips({ q, setQ }: Pick<BarProps, "q" | "setQ">) {
  return (
    <div className="show-chips" role="group" aria-label="On the chart">
      {SHOW.map(([k, text, title]) => (
        <button
          key={k}
          type="button"
          className="chip-toggle"
          title={title}
          aria-pressed={q[k] !== false}
          onClick={() => setQ((x) => ({ ...x, [k]: x[k] === false }))}
        >
          {text}
        </button>
      ))}
    </div>
  );
}

/** Swap our chart for TradingView's and back: only until live prices are set up here. */
function TvButton({ tv, onTv, rail = false }: Pick<BarProps, "tv" | "onTv"> & { rail?: boolean }) {
  return (
    <button
      type="button"
      className={rail ? "rail-replay" : "chip-toggle"}
      aria-label="TradingView chart"
      aria-pressed={tv}
      title={tv ? "Back to our chart, with your levels, trades and comments" : "Show TradingView's own chart here (without your levels, trades and comments)"}
      onClick={onTv}
    >
      TV
    </button>
  );
}

/** Go back to a past day and play the chart forward from there. */
function ReplayButton({ replay, onReplay, rail = false }: Pick<BarProps, "replay" | "onReplay"> & { rail?: boolean }) {
  if (replay === null) return null;
  return (
    <button type="button" className={rail ? "rail-replay" : "chip-toggle"} aria-pressed={replay !== "off"} title={replay === "off" ? "Go back to a past day and play the chart forward from there" : "Stop the replay"} onClick={onReplay}>
      {rail && <Icon name="replay" size={18} />}
      Replay
    </button>
  );
}

function PictureButton({ onPicture }: Pick<BarProps, "onPicture">) {
  return (
    <button type="button" className="ghost icon-btn" aria-label="Save a picture of the chart" title="Save a picture of the chart in your notes on this stock" disabled={!onPicture} onClick={() => onPicture?.()}>
      <Icon name="camera" />
    </button>
  );
}

/** The ticker itself: press it to search for another stock (the same search as "/"). */
function TickerSearch({ symbol }: { symbol: string }) {
  return (
    <button
      type="button"
      className="ticker"
      title="Search another stock"
      aria-label={symbol ? `${symbol}: search another stock` : "Search a stock"}
      aria-haspopup="dialog"
      onClick={() => window.dispatchEvent(new Event("trading-os:search"))}
    >
      {symbol || "–"}
      <Icon name="search" size={14} />
    </button>
  );
}

export function SymbolBar(p: BarProps) {
  const replaying = p.replay === "on"; // today's lists, their numbers and TradingView's chart are put away
  const { last, chg } = quote(p.row, p.data, p.symbol, p.now);
  useNames();
  const name = nameOf(p.symbol);
  const dir = chg === null ? "" : chg >= 0 ? "up" : "down";
  return (
    <header className="ws-bar">
      <div className="step">
        <button className="icon-btn" aria-label="Previous stock" disabled={!p.canPrev} onClick={() => p.onStep(-1)}>
          <Icon name="left" />
        </button>
        <button className="icon-btn" aria-label="Next stock" disabled={!p.canNext} onClick={() => p.onStep(1)}>
          <Icon name="right" />
        </button>
      </div>
      <TickerSearch symbol={p.symbol} />
      {name && (
        <span className="company" title={name}>
          {name}
        </span>
      )}
      {p.symbol && <WatchButton compact watching={p.watching} onToggle={p.onWatch} />}
      {p.row?.grade && <GradeBadge grade={p.row.grade} />}
      <span className="num price">{last === null ? "" : last.toFixed(2)}</span>
      <span className={`num chg ${dir}`}>{pct(chg)}</span>
        <LiveDot now={p.now} live={p.live} />
      <span className="bar-meta">
        {p.row?.setup}
        {p.row?.rvol != null && <span className="num"> · RVOL {p.row.rvol.toFixed(1)}</span>}
      </span>
      <span className="bar-controls">
        <Frames value={p.q.timeframe} onPick={(timeframe) => p.setQ((x) => ({ ...x, timeframe }))} minutes={!replaying} />
        {!p.tv && (
          <>
            <Indicators q={p.q} setQ={p.setQ} setups={p.setups} />
            <Lines data={p.data} q={p.q} setQ={p.setQ} />
            <Formula data={p.data} q={p.q} setQ={p.setQ} />
            <ShowChips q={p.q} setQ={p.setQ} />
          </>
        )}
      </span>
      <span className="grow" />
      {!replaying && (
        <span className="position muted num" aria-live="polite" title={p.position}>
          {p.position}
        </span>
      )}
      <button className={`ghost icon-btn${p.second ? " on" : ""}`} aria-label="Second chart" title="A second chart beside this one" aria-pressed={p.second} onClick={p.onSecond}>
        <Icon name="split" />
      </button>
      <button className={`ghost icon-btn${p.four ? " on" : ""}`} aria-label="Four charts" title="Four charts of this stock, each with its own bars" aria-pressed={p.four} onClick={p.onFour}>
        <Icon name="grid" />
      </button>
      <PictureButton onPicture={p.onPicture} />
      {p.stockOpen !== null && (
        <button className="ghost icon-btn" aria-label={p.stockOpen ? "Hide the stock panel" : "Show the stock panel"} title="Stock panel" aria-expanded={p.stockOpen} onClick={p.onStock}>
          <Icon name="panel" />
        </button>
      )}
      {!replaying && (
        <button className="ghost icon-btn" title="List" aria-label={p.sideOpen ? "Hide the list" : "Show the list"} aria-expanded={p.sideOpen} onClick={p.onSide}>
          <Icon name="table" />
        </button>
      )}
    </header>
  );
}

/** The phone's header: ‹ ticker last change › and a line of facts under it. */
export function PhoneHeader(p: BarProps) {
  const { last, chg } = quote(p.row, p.data, p.symbol, p.now);
  useNames();
  const name = nameOf(p.symbol);
  const dir = chg === null ? "" : chg >= 0 ? "up" : "down";
  return (
    <header className="ws-phone-head">
      <div className="line">
        <button className="icon-btn" aria-label="Previous stock" disabled={!p.canPrev} onClick={() => p.onStep(-1)}>
          <Icon name="left" size={22} />
        </button>
        <TickerSearch symbol={p.symbol} />
        <span className="num price">{last === null ? "" : last.toFixed(2)}</span>
        <span className={`num chg ${dir}`}>{pct(chg)}</span>
        <LiveDot now={p.now} live={p.live} />
        {p.symbol && <WatchButton compact watching={p.watching} onToggle={p.onWatch} />}
        <span className="grow" />
        <button className="icon-btn" aria-label="Next stock" disabled={!p.canNext} onClick={() => p.onStep(1)}>
          <Icon name="right" size={22} />
        </button>
      </div>
      {name && <div className="company-line muted">{name}</div>}
      <div className="facts muted">
        {p.row?.grade && <GradeBadge grade={p.row.grade} />}
        {p.row?.setup && <span>{p.row.setup}</span>}
        {p.row?.rvol != null && <span className="num">RVOL {p.row.rvol.toFixed(1)}</span>}
        <span className="grow" />
        {p.replay !== "on" && <span className="num">{p.position}</span>}
      </div>
    </header>
  );
}

export interface RailProps {
  tool: Tool;
  onTool: (t: Tool) => void;
  enabled: boolean;
  /** false: this program can't set them from here yet. */
  alerts: boolean;
  /** In a replay: no alerts and no comments, which are about today. */
  replaying: boolean;
  /** Minute bars: no comments, which belong to a day. */
  minutes: boolean;
  magnet: boolean;
  onMagnet: () => void;
  /** null: nothing to undo on this stock. */
  onUndo: (() => void) | null;
}

/** Drawing tools: the vertical rail on a desktop, a row under the chart on a phone. */
export function ToolRail({ replay = null, onReplay, tv = false, onTv, tool, onTool, enabled, alerts, replaying, minutes, magnet, onMagnet, onUndo, phone = false }: RailProps & { phone?: boolean; replay?: BarProps["replay"]; onReplay?: () => void; tv?: boolean; onTv?: () => void }) {
  // On a wide window the top bar is full, so Replay and TV sit here; they are there on weeks and months too
  const start = !phone && (
    <>
      {onReplay && <ReplayButton rail replay={replay} onReplay={onReplay} />}
      {onTv && <TvButton rail tv={tv} onTv={onTv} />}
    </>
  );
  if (!enabled) return <div className="ws-rail seg">{start}</div>;
  const magnetTitle = "Magnet: points snap to a bar's open, high, low or close";
  return (
    <div className="ws-rail seg" role="group" aria-label="Tools">
      {start}
      {(phone ? PHONE_TOOLS : TOOLS).filter(([id]) => (id !== "comment" || !(replaying || minutes)) && (id !== "alert" || (alerts && !replaying))).map(([id, icon, title]) => (
        <button key={id} title={title} aria-label={title} aria-pressed={tool === id} className={tool === id ? "on" : ""} onClick={() => onTool(tool === id ? "none" : id)}>
          <Icon name={icon} size={18} />
        </button>
      ))}
      <hr />
      <button title={magnetTitle} aria-label={magnetTitle} aria-pressed={magnet} className={magnet ? "on" : ""} onClick={onMagnet}>
        <Icon name="magnet" size={18} />
      </button>
      <button title="Undo the last change (Ctrl+Z)" aria-label="Undo the last change" disabled={!onUndo} onClick={() => onUndo?.()}>
        <Icon name="undo" size={18} />
      </button>
    </div>
  );
}

export function ToolsRow(p: Pick<BarProps, "q" | "setQ" | "data" | "tv" | "onTv" | "replay" | "onReplay" | "setups" | "onPicture"> & { rail: RailProps }) {
  return (
    <div className="ws-tools-row">
      {p.rail.enabled && <ToolRail {...p.rail} phone />}
      <Frames value={p.q.timeframe} onPick={(timeframe) => p.setQ((x) => ({ ...x, timeframe }))} minutes={p.replay !== "on"} />
      {!p.tv && <ReplayButton replay={p.replay} onReplay={p.onReplay} />}
      {!p.tv && (
        <>
          <Indicators q={p.q} setQ={p.setQ} setups={p.setups} />
          <Lines data={p.data} q={p.q} setQ={p.setQ} />
          <Formula data={p.data} q={p.q} setQ={p.setQ} />
          <ShowChips q={p.q} setQ={p.setQ} />
          <PictureButton onPicture={p.onPicture} />
        </>
      )}
      {p.replay !== "on" && (p.tv || !p.data?.live?.keys) && <TvButton tv={p.tv} onTv={p.onTv} />}
    </div>
  );
}
