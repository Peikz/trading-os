// Trading OS: seven places with tabs inside where they have them. Today ("What do I do today?"),
// Chart (one stock with its list beside it), Screener, Market, Journal, Practice and Lab; every one of the
// twelve earlier pages lives in one of them. The top bar has the places, the market in one word,
// search (Ctrl+K, "/", or just type a ticker), settings and a status dot; on a phone the places
// move to a bottom tab bar (Lists, Today, Chart, Screener, More). Pull latest and Save & push
// run by themselves (useSync), with the buttons kept in Settings.
import { useEffect, useState } from "react";
import { Journal } from "./pages/Journal";
import { Guide } from "./pages/Guide";
import { Market } from "./pages/Market";
import { Research } from "./pages/Research";
import { Runs } from "./pages/Runs";
import { Scans } from "./pages/Scans";
import { SystemHealth } from "./pages/SystemHealth";
import { ChartWorkspace } from "./places/ChartWorkspace";
import { Practice } from "./places/Practice";
import { Screener } from "./places/Screener";
import { Watchlists } from "./places/Watchlists";
import { Today } from "./places/Today";
import { hrefFor, parseHash, PLACES, type Place, type Route, TABS } from "./routes";
import { CommandPalette } from "./shell/CommandPalette";
import { MobileNav } from "./shell/MobileNav";
import { TopBar, useRunsLine } from "./shell/TopBar";
import { useSync } from "./shell/useSync";
import { typing } from "./ui/kit";

// Letters a place uses itself, so typing them does not open the search
const OWN_KEYS: Partial<Record<Place, string>> = { today: "wfnt", chart: "jkwfnt" };

function PlaceView({ route }: { route: Route }) {
  const { place, tab, params } = route;
  if (place === "today") return <Today />;
  if (place === "chart") return <ChartWorkspace params={params} />;
  if (place === "watchlists") return <Watchlists params={params} />;
  if (place === "practice") return <Practice />;
  const meta = PLACES.find((p) => p.id === place)!;
  return (
    <div>
      <h1 className="sr-only">{meta.label}</h1>
      <div className="tabs place-tabs" role="tablist" aria-label={`${meta.label} tabs`}>
        {TABS[place].map(([id, text]) => (
          <a
            key={id}
            role="tab"
            aria-selected={id === tab}
            href={hrefFor(place, id)}
            className={`tab-link${id === tab ? " on" : ""}`}
          >
            {text}
          </a>
        ))}
      </div>
      {place === "screener" && <Screener tab={tab} params={params} />}
      {place === "market" && <Market tab={tab} />}
      {place === "journal" && <Journal tab={tab} params={params} />}
      {place === "lab" && tab === "research" && <Research />}
      {place === "lab" && tab === "runs" && <Runs />}
      {place === "lab" && tab === "scans" && <Scans />}
      {place === "lab" && tab === "health" && <SystemHealth />}
      {place === "lab" && tab === "guide" && <Guide />}
    </div>
  );
}

/** The one muted line at the bottom of a page: how many runs, and the session's date. */
function Footer() {
  const line = useRunsLine();
  return line ? <footer className="page-foot muted">{line}</footer> : null;
}

/** Where a search from the keyboard opens: at the ticker on the Chart, else at the Search button. */
const searchSpot = () => document.querySelector("button.ticker") ?? document.querySelector(".search-btn");

export function App() {
  const [route, setRoute] = useState<Route>(() => parseHash(window.location.hash));
  const [palette, setPalette] = useState<{ text: string; anchor: Element | null } | null>(null); // null: closed
  const [version, setVersion] = useState(0);
  const sync = useSync();

  useEffect(() => {
    const on = () => setRoute(parseHash(window.location.hash));
    window.addEventListener("hashchange", on);
    return () => window.removeEventListener("hashchange", on);
  }, []);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setPalette((p) => (p === null ? { text: "", anchor: searchSpot() } : null));
        return;
      }
      if (typing(e) || e.ctrlKey || e.metaKey || e.altKey || e.defaultPrevented) return;
      if (document.querySelector(".palette-back")) return;
      const own = OWN_KEYS[parseHash(window.location.hash).place] ?? "";
      if (e.key === "/") {
        e.preventDefault();
        setPalette({ text: "", anchor: searchSpot() });
      } else if (/^[a-z]$/i.test(e.key) && !own.includes(e.key.toLowerCase())) {
        e.preventDefault();
        setPalette({ text: e.key.toUpperCase(), anchor: searchSpot() });
      }
    };
    const refresh = () => setVersion((v) => v + 1);
    const search = () => setPalette({ text: "", anchor: searchSpot() });
    window.addEventListener("keydown", onKey);
    window.addEventListener("trading-os:refresh", refresh);
    window.addEventListener("trading-os:search", search);
    return () => {
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("trading-os:refresh", refresh);
      window.removeEventListener("trading-os:search", search);
    };
  }, []);
  useEffect(() => {
    const label = PLACES.find((p) => p.id === route.place)?.label ?? "Chart";
    document.title = `${label} · Trading OS`;
  }, [route.place]);

  return (
    <div className="shell">
      <TopBar place={route.place} sync={sync} onSearch={() => setPalette({ text: "", anchor: document.querySelector(".search-btn") })} />
      <main
        className={`place${["chart", "screener", "watchlists"].includes(route.place) ? " wide" : ""}${route.place === "journal" && route.tab === "notes" ? " notebook" : ""}`}
        key={version}
      >
        <PlaceView route={route} />
      </main>
      {!["chart", "screener", "watchlists"].includes(route.place) && <Footer />}
      <MobileNav place={route.place} />
      {palette !== null && (
        <CommandPalette
          initial={palette.text}
          anchor={palette.anchor}
          onClose={() => setPalette(null)}
          onPull={sync.pullNow}
          onPush={sync.pushNow}
        />
      )}
    </div>
  );
}
