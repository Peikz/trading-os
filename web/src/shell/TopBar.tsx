// The top bar: logo, the places, the market in one word, search (Ctrl+K or /), settings and a
// status dot that replaces checking System health. Facts only: the market word sums up the
// three things the push shows and nothing trades on it. On a phone the places are the bottom
// bar (MobileNav) and this bar keeps the logo, the market word, search and settings.
import { useEffect, useState } from "react";
import { api, type Market, type Status } from "../api";
import { deltaColour } from "../format";
import { homePlace, hrefFor, MAIN_PLACES, PLACES, type Place, TABS } from "../routes";
import { Icon } from "../ui/Icon";
import { PHONE, useMedia, usePopover } from "../ui/kit";
import { chartHref, useActive } from "./active";
import { useArrowKeys, useManualRuns } from "./prefs";
import { ago, type Sync } from "./useSync";

export function TopBar({
  place,
  sync,
  onSearch,
}: {
  place: Place;
  sync: Sync;
  onSearch: () => void;
}) {
  const active = useActive();
  const phone = useMedia(PHONE);
  return (
    <header className="top">
      <a className="logo" href={phone ? hrefFor(homePlace()) : chartHref(active)} aria-label={`Trading OS, ${phone ? "Watchlists" : "Chart"}`}>
        <span className="logo-mark" aria-hidden="true">
          <Icon name="market" size={15} />
        </span>
        <span className="name">Trading OS</span>
      </a>
      <nav className="places seg" aria-label="Places">
        {MAIN_PLACES.map((id) => {
          const p = PLACES.find((x) => x.id === id)!;
          return (
            <a
              key={p.id}
              href={p.id === "chart" ? chartHref(active) : hrefFor(p.id)}
              aria-current={p.id === place ? "page" : undefined}
              className={`seg-link${p.id === place ? " on" : ""}`}
            >
              {p.label}
            </a>
          );
        })}
        <MoreMenu place={place} />
      </nav>
      <MarketPill />
      <span className="grow" />
      <div className="top-actions">
        {sync.fresh && (
          <button
            className="pill fresh"
            title="A pull brought new runs: show them"
            onClick={() => {
              sync.clearFresh();
              window.dispatchEvent(new Event("trading-os:refresh"));
            }}
          >
            <Icon name="refresh" size={16} />
            <span className="label">New data</span>
          </button>
        )}
        <button className="search-btn" onClick={onSearch} aria-label="Search stocks, pages and tabs">
          <Icon name="search" size={16} />
          <span className="label">Search</span>
          <kbd>/</kbd>
        </button>
        <SettingsMenu sync={sync} />
        <StatusDot sync={sync} />
      </div>
    </header>
  );
}

/** Practice and the Lab (Research, Runs, Scans, Health, Guide) under one "More" in the top bar. */
function MoreMenu({ place }: { place: Place }) {
  const { open, setOpen, ref } = usePopover();
  const here = place === "practice" || place === "lab";
  return (
    <div className="popover-wrap" ref={ref}>
      <button
        type="button"
        className={`more-top${here ? " on" : ""}`}
        aria-expanded={open}
        aria-haspopup="menu"
        aria-current={here ? "page" : undefined}
        onClick={() => setOpen(!open)}
      >
        More
        <Icon name="down" size={14} />
      </button>
      {open && (
        <div className="popover left menu" role="menu" aria-label="More">
          <a role="menuitem" href={hrefFor("practice")} onClick={() => setOpen(false)}>
            Practice
          </a>
          <a role="menuitem" className="menu-head" href={hrefFor("lab")} onClick={() => setOpen(false)}>
            Lab
          </a>
          {TABS.lab.map(([tab, text]) => (
            <a key={tab} role="menuitem" href={hrefFor("lab", tab)} onClick={() => setOpen(false)}>
              {text}
            </a>
          ))}
        </div>
      )}
    </div>
  );
}

export function MarketPill() {
  const [market, setMarket] = useState<Market | null>(null);
  const [failed, setFailed] = useState(false);
  const { open, setOpen, ref } = usePopover();
  useEffect(() => {
    const load = () => api.market().then(setMarket, () => setFailed(true));
    load();
    window.addEventListener("trading-os:refresh", load);
    return () => window.removeEventListener("trading-os:refresh", load);
  }, []);
  const mood = market?.mood;
  const word = failed ? "Market unknown" : !market ? "Market…" : (mood?.word ?? "No market data");
  return (
    <div className="popover-wrap" ref={ref}>
      <button
        className="pill"
        aria-expanded={open}
        aria-label={`Market: ${word}. Show why`}
        onClick={() => setOpen(!open)}
      >
        <span className={`dot ${mood?.level ?? ""}`} aria-hidden="true" />
        <span className="word">{word}</span>
      </button>
      {open && (
        <div className="popover left" role="dialog" aria-label="Market">
          <h4>Why "{word.toLowerCase()}"</h4>
          {mood && mood.reasons.length > 0 ? (
            <ul className="reasons">
              {mood.reasons.map((r) => (
                <li key={r.text}>
                  <span className={`dot ${r.level}`} aria-hidden="true" />
                  <span>{r.text}</span>
                </li>
              ))}
            </ul>
          ) : (
            <p className="muted">No market row yet: it comes with the first EOD run.</p>
          )}
          {mood && mood.quotes.length > 0 && (
            <div className="quotes">
              {mood.quotes.map((q) => (
                <div className="quote" key={q.label}>
                  <span>{q.label}</span>
                  <b className="num">{q.value}</b>{" "}
                  {q.delta && (
                    <small className="num" style={{ color: deltaColour(q.label, q.delta) }}>
                      {q.delta}
                    </small>
                  )}
                </div>
              ))}
            </div>
          )}
          <p className="muted hint">
            Strong: QQQ light green and a healthy IBD uptrend. Weak: QQQ light red and an IBD
            correction. Mixed: everything else. A summary of facts, not a rule.
          </p>
          <a href={hrefFor("market", "overview")} onClick={() => setOpen(false)}>
            Open Market
          </a>
        </div>
      )}
    </div>
  );
}

function StatusDot({ sync }: { sync: Sync }) {
  const [status, setStatus] = useState<Status | null>(null);
  const { open, setOpen, ref } = usePopover();
  useEffect(() => {
    const load = () =>
      api.status().then(setStatus, (e: Error) =>
        setStatus({ level: "warn", text: `Status unknown (${e.message})`, details: [] }),
      );
    load();
    const every = setInterval(load, 5 * 60 * 1000);
    window.addEventListener("trading-os:refresh", load);
    return () => {
      clearInterval(every);
      window.removeEventListener("trading-os:refresh", load);
    };
  }, []);
  const syncFailed = (sync.pull && !sync.pull.ok) || (sync.push && !sync.push.ok);
  const level = status?.level === "error" ? "error" : syncFailed || status?.level === "warn" ? "warn" : status ? "ok" : "";
  const text = status?.text ?? "Checking…";
  return (
    <div className="popover-wrap" ref={ref}>
      <button
        className="ghost status-btn"
        aria-label={`System status: ${text}${syncFailed ? ", sync failed" : ""}`}
        aria-expanded={open}
        onClick={() => setOpen(!open)}
      >
        <span className={`dot ${level}`} aria-hidden="true" />
      </button>
      {open && (
        <div className="popover" role="dialog" aria-label="System status">
          <h4>System</h4>
          <p>
            <span className={`dot ${status?.level ?? ""}`} aria-hidden="true" /> {text}
          </p>
          {status && status.details.length > 0 && (
            <ul className="muted">
              {status.details.slice(0, 8).map((d) => (
                <li key={d}>{d}</li>
              ))}
            </ul>
          )}
          <SyncLines sync={sync} />
          <a href={hrefFor("lab", "health")} onClick={() => setOpen(false)}>
            Open Health
          </a>
        </div>
      )}
    </div>
  );
}

function SyncLines({ sync }: { sync: Sync }) {
  return (
    <div className="settings-row" style={{ display: "block" }}>
      <div className="muted">
        Pull latest:{" "}
        {sync.busy === "pull" ? "running…" : sync.pull ? `${sync.pull.ok ? "done" : "failed"} ${ago(sync.pull.at)}` : "not yet"}
      </div>
      {sync.pull && !sync.pull.ok && <div className="error pre">{sync.pull.message}</div>}
      <div className="muted">
        Save & push:{" "}
        {sync.busy === "push"
          ? "running…"
          : sync.push
            ? `${sync.push.ok ? "done" : "failed"} ${ago(sync.push.at)}`
            : sync.unsaved
              ? "changes waiting"
              : "nothing to save yet"}
      </div>
      {sync.push && !sync.push.ok && <div className="error pre">{sync.push.message}</div>}
    </div>
  );
}

function SettingsMenu({ sync }: { sync: Sync }) {
  const { open, setOpen, ref } = usePopover();
  const [arrowKeys, setArrowKeys] = useArrowKeys();
  const [manual, setManual] = useManualRuns();
  const [folder, setFolder] = useState<string | null>(null);
  useEffect(() => {
    if (open && folder === null) api.settings().then((s) => setFolder(s.data_folder), () => setFolder(""));
  }, [open, folder]);
  return (
    <div className="popover-wrap" ref={ref}>
      <button className="ghost icon-btn" aria-label="Settings" aria-expanded={open} onClick={() => setOpen(!open)}>
        <Icon name="gear" />
      </button>
      {open && (
        <div className="popover" role="dialog" aria-label="Settings">
          <h4>Sync with the data repo</h4>
          <label className="check settings-row" style={{ justifyContent: "flex-start" }}>
            <input type="checkbox" checked={sync.auto} onChange={(e) => sync.setAuto(e.target.checked)} />
            Pull and save automatically
          </label>
          <SyncLines sync={sync} />
          <div className="row">
            <button disabled={sync.busy !== null} onClick={sync.pullNow} title="Fetch the newest runs from GitHub">
              <Icon name="refresh" size={16} />
              Pull latest
            </button>
            <button
              disabled={sync.busy !== null}
              onClick={sync.pushNow}
              title="Send your grades, notes, journal, watchlists, alerts, drawings and screens to the private data repo"
            >
              <Icon name="upload" size={16} />
              Save & push
            </button>
          </div>
          <h4 style={{ marginTop: 16 }}>Data</h4>
          <label className="check settings-row" style={{ justifyContent: "flex-start" }}>
            <input
              type="checkbox"
              checked={manual}
              onChange={(e) => {
                setManual(e.target.checked);
                window.dispatchEvent(new Event("trading-os:refresh")); // every list is read again
              }}
            />
            Show manual test runs
          </label>
          <p className="muted settings-row" style={{ display: "block", wordBreak: "break-all" }}>
            Data folder: <code>{folder === null ? "…" : folder || "not available"}</code>
            <br />
            <small>Set on the server (TRADING_OS_DATA); it is shown here, not changed.</small>
          </p>
          <FooterLine />
          <h4 style={{ marginTop: 16 }}>Keys</h4>
          <label className="check settings-row" style={{ justifyContent: "flex-start" }}>
            <input type="checkbox" checked={arrowKeys} onChange={(e) => setArrowKeys(e.target.checked)} />
            Arrow keys step through the list
          </label>
          <p className="hotkeys">
            <kbd>/</kbd> or <kbd>Ctrl K</kbd> search, or just type a ticker · <kbd>↑</kbd> <kbd>↓</kbd>{" "}
            or <kbd>J</kbd> <kbd>K</kbd> step through the list · on Today and the Chart{" "}
            <kbd>F</kbd> watch, <kbd>N</kbd> note, <kbd>W</kbd> bars (day, week, month), <kbd>T</kbd> the Saxo values
            (Today) or a trade&apos;s shares and risk (Chart)
          </p>
        </div>
      )}
    </div>
  );
}

/** "12 runs · session 2026-10-30": the muted line Streamlit ends every page with. */
export function useRunsLine(): string {
  const [line, setLine] = useState("");
  useEffect(() => {
    const load = () =>
      api.health().then(
        (h) => setLine(`${h.runs} runs${h.latest ? ` · session ${h.latest.slice(0, 10)}` : ""}`),
        () => setLine(""),
      );
    load();
    window.addEventListener("trading-os:refresh", load);
    return () => window.removeEventListener("trading-os:refresh", load);
  }, []);
  return line;
}

function FooterLine() {
  const line = useRunsLine();
  return line ? <p className="muted settings-row">{line}</p> : null;
}
