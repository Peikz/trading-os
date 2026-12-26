// The Chart workspace, the page the dashboard opens on (23 Dec 2026): on a wide window the list is
// left, the chart in the middle and the stock panel right; "." hides both sides. First built in
// UX round 1 (18 Nov 2026), after TradingView and Finviz: one active stock
// (`#/chart?s=TICKER&list=ID`), the chart dominant, a list beside it to step through, and a
// bottom panel with the stock's plan, notes, position and journal. Up/Down (or J/K) move to the
// next stock on the list and the chart changes without a page load. On a phone the list is a
// bottom sheet and the header has the step arrows. The drawing tools are
// in ../drawings; the data is the existing chart API plus `/api/chart-lists`.
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { AlertForm, bodyOf } from "../alerts/AlertForm";
import { useAlerts } from "../alerts/useAlerts";
import { api, type ChartQuery } from "../api";
import { DrawChart, type Point, type Tool } from "../components/DrawChart";
import { type Drawing, MINUTES, visibleOn } from "../drawings/model";
import { useDrawings } from "../drawings/useDrawings";
import { useChartData, useQuotes } from "../live/useLive";
import { setActive, syncFromRoute, useActive } from "../shell/active";
import { CHART_FORMULA_KEY, CHART_LOG_KEY, CHART_PANES_KEY, CHART_SECOND_KEY, CHART_SHOW_KEY, CHART_SIDES_KEY, DRAW_MAGNET_KEY, readChartShow, readPref, useArrowKeys, usePref, writePref } from "../shell/prefs";
import { nameOf, useNames } from "../shell/symbols";
import { ALL, chartListOf, useRunPick, useTodayRuns } from "../shell/todayRun";
import { PHONE, typing, useMedia } from "../ui/kit";
import { BottomPanel } from "./chart/BottomPanel";
import { CommentBox, type OpenComment, useComments } from "./chart/Comments";
import { type SortKey, sortRows, useChartList, useChartLists, useListView } from "./chart/lists";
import { ReplayBar, useReplay } from "./chart/Replay";
import { type Frame, SecondChart } from "./chart/SecondChart";
import { PhoneHeader, quote, SymbolBar, ToolRail, ToolsRow } from "./chart/SymbolBar";
import { TradingViewChart, tvSymbol } from "./chart/TradingViewChart";
import { ColumnsMenu, ListFilter, ListPicker, PhoneList, Sheet, WatchTable } from "./chart/WatchPanel";
import { endOfBar } from "../replay/trade";
import { GREEN } from "./today/WatchNote";

const FIRST_QUERY: ChartQuery = {
  period: "2y",
  timeframe: "Daily",
  span: "1Y",
  lines: ["MA10", "MA20", "MA50"],
  hits: false,
  fills: false,
  levels: true,
  anchors: [],
};

/** Wide enough for the list, the chart and the stock panel side by side. */
const WIDE = "(min-width: 1200px)";

function useWatching(symbol: string) {
  const [on, setOn] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const load = useCallback(
    () =>
      symbol
        ? api.watchlist(GREEN).then(
            (l) => setOn(l.rows.some((r) => String(r.ticker) === symbol)),
            () => setOn(false),
          )
        : Promise.resolve(),
    [symbol],
  );
  useEffect(() => {
    load();
  }, [load]);
  const toggle = () =>
    (on ? api.removeFromWatchlist(GREEN, [symbol]) : api.flag(symbol, GREEN)).then(
      () => {
        setMessage(on ? `${symbol} is off your watchlist` : `${symbol} is on your watchlist`);
        load();
      },
      (e: Error) => setMessage(`Error: ${e.message}`),
    );
  return { on, toggle, message };
}

export function ChartWorkspace({ params }: { params: URLSearchParams }) {
  const phone = useMedia(PHONE);
  const wide = useMedia(WIDE);
  const active = useActive();
  useEffect(() => syncFromRoute(params), [params]);

  // "Today's hits" follows the run picked on Today (All today, or one scan run)
  const [runPick, setRunPick] = useRunPick();
  useTodayRuns();
  const requested = active.list || "hits";
  const isToday = requested === "hits" || requested.startsWith("run:");
  const listId = isToday ? chartListOf(runPick) : requested;
  const urlList = isToday ? "hits" : listId; // the address keeps "hits"; the pick says which run
  const catalog = useChartLists();
  const { list, error: listError } = useChartList(listId);
  const { view, setSort, toggleColumn } = useListView(listId);
  const sort = view.sort;
  const [filter, setFilter] = useState("");
  useEffect(() => setFilter(""), [listId]);
  useNames();
  // The list's prices are the last close's, and the last trades while there is trading
  const symbol = active.symbol;
  const replaying = useRef(false);
  const tickers = useMemo(() => (list?.rows ?? []).map((r) => r.ticker), [list]);
  const live = useQuotes(symbol, tickers);
  const priced = useMemo(
    () =>
      (list?.rows ?? []).map((r) => {
        const now = live?.quotes[r.ticker];
        return now ? { ...r, last: now.last, chg_pct: now.chg_pct ?? r.chg_pct } : r;
      }),
    [list, live],
  );
  const sorted = useMemo(() => sortRows(priced, sort), [priced, sort]);
  const rows = useMemo(() => {
    const q = filter.trim().toLowerCase();
    if (!q) return sorted;
    return sorted.filter((r) => r.ticker.toLowerCase().includes(q) || r.setup.toLowerCase().includes(q) || nameOf(r.ticker).toLowerCase().includes(q));
  }, [sorted, filter]);
  const [arrowKeys] = useArrowKeys();
  const at = rows.findIndex((r) => r.ticker === symbol);
  const row = at >= 0 ? rows[at] : undefined;

  // With no stock in the address, take the one you were on (Today's) or else the list's first
  const inAddress = params.has("s") || params.has("t");
  useEffect(() => {
    if (symbol && !inAddress) setActive(symbol);
    else if (!symbol && rows.length) setActive(rows[0].ticker, urlList);
  }, [symbol, inAddress, rows, urlList]);

  const step = useCallback(
    (by: 1 | -1) => {
      if (!rows.length || replaying.current) return; // the next stock would end the replay
      const next = at < 0 ? (by > 0 ? 0 : rows.length - 1) : at + by;
      if (next < 0 || next >= rows.length) return;
      setActive(rows[next].ticker, urlList);
    },
    [rows, at, urlList],
  );
  useEffect(() => {
    if (!arrowKeys) return;
    const onKey = (e: KeyboardEvent) => {
      if (typing(e) || e.ctrlKey || e.metaKey || e.altKey) return;
      const k = e.key.toLowerCase();
      if (k === "arrowdown" || k === "j") step(1);
      else if (k === "arrowup" || k === "k") step(-1);
      else return;
      e.preventDefault();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [step, arrowKeys]);

  const pick = (t: string) => setActive(t, urlList);
  // A first click sorts best first (numbers high to low, words A to Z), a second flips, a third clears
  const onSort = (key: SortKey) =>
    setSort((s) => {
      const words = key === "ticker" || key === "setup" || key === "grade";
      if (!s || s.key !== key) return { key, down: !words };
      return s.down === !words ? { key, down: words } : null;
    });
  const loadingList = list === null && !listError;
  const listLabel = list?.label ?? catalog?.find((l) => l.id === listId)?.label ?? (loadingList ? "Loading…" : "List");
  const position = rows.length ? (at >= 0 ? `${listLabel} · ${at + 1} of ${rows.length}` : `${listLabel} · ${rows.length}`) : listLabel;
  const picker = (
    <ListPicker
      lists={catalog}
      value={listId}
      fallback={listLabel}
      onPick={(id) => {
        // Today's lists share the pick with the Today page
        if (id === "hits") setRunPick(ALL);
        else if (id.startsWith("run:")) setRunPick(id.slice(4));
        setActive(symbol, id === "hits" || id.startsWith("run:") ? "hits" : id);
      }}
    />
  );

  // The chart
  const [q, setQ] = useState<ChartQuery>(() => ({ ...FIRST_QUERY, ...readChartShow(), formula: readPref(CHART_FORMULA_KEY, ""), panes: readPref<string[]>(CHART_PANES_KEY, []) }));
  useEffect(() => writePref(CHART_PANES_KEY, q.panes ?? []), [q.panes]);
  useEffect(() => writePref(CHART_FORMULA_KEY, q.formula ?? ""), [q.formula]);
  useEffect(() => writePref(CHART_SHOW_KEY, { hits: q.hits, fills: q.fills, levels: q.levels, comments: q.comments !== false }), [q.hits, q.fills, q.levels, q.comments]);
  const [version, setVersion] = useState(0);
  const [past, setPast] = useState<string | null>(null); // the replay's day: what is later stays hidden
  const asked = useMemo(() => (past ? { ...q, until: past } : q), [q, past]);
  const { data, error } = useChartData(symbol, asked, version);
  const minutes = q.timeframe in MINUTES;
  // Another stock, or back to days: the newest bars again
  useEffect(() => setQ((x) => (x.day ? { ...x, day: undefined } : x)), [symbol, minutes]);
  const [log, setLog] = usePref<boolean>(CHART_LOG_KEY, false);
  const [tool, setTool] = useState<Tool>("none");
  const [tv, setTv] = useState(false); // TradingView's chart instead of ours; ours again on the next visit
  const replay = useReplay(symbol, data, past, setPast);
  const inReplay = replay.mode === "on";
  replaying.current = inReplay;
  const [flash, setFlash] = useState<string | null>(null);
  const [sides, setSides] = usePref(CHART_SIDES_KEY, { list: true, stock: true });
  const { list: sideOpen, stock: bottomOpen } = sides;
  const [second, setSecond] = usePref<{ on: boolean; frame: Frame }>(CHART_SECOND_KEY, { on: false, frame: "Weekly" });
  // "." gives the chart the whole width and brings the panels back
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "." || typing(e) || e.ctrlKey || e.metaKey || e.altKey) return;
      const all = !sideOpen && !bottomOpen;
      setSides({ list: all, stock: all });
      e.preventDefault();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [sideOpen, bottomOpen, setSides]);
  const watching = useWatching(symbol);

  useEffect(() => {
    if (!flash) return;
    const gone = setTimeout(() => setFlash(null), 6000);
    return () => clearTimeout(gone);
  }, [flash]);
  useEffect(() => {
    if (watching.message) setFlash(watching.message);
  }, [watching.message]);

  // Comments: the box that is open belongs to the stock it was opened on
  const { comments, dayOf, reload: reloadNotes } = useComments(symbol, data?.ticker === symbol ? data.candles : undefined);
  const [writing, setWriting] = useState<OpenComment | null>(null);
  const [notesVersion, setNotesVersion] = useState(0); // the Notes tab reads again after a comment
  useEffect(() => setWriting(null), [symbol]);
  const closeComment = () => {
    setWriting(null);
    setNotesVersion((v) => v + 1);
  };
  const startComment = (at: Point) => {
    setWriting({ key: `${at.time}|${at.price}|${Date.now()}`, id: null, day: at.time, at, text: "" });
    setTool("none");
  };
  const openComment = (id: string) => {
    const c = comments.find((x) => x.id === id);
    if (!c) return;
    const high = data?.candles.find((k) => k.time === c.time)?.high ?? 0;
    setWriting({ key: id, id, day: dayOf(id) ?? c.time, at: { time: c.time, price: c.price ?? high }, text: c.text });
  };

  const reload = useCallback(() => setVersion((v) => v + 1), []);
  const fail = (e: Error) => setFlash(`Error: ${e.message}`);
  const fresh = data !== null && data.ticker === symbol;
  const toolsOn = (q.timeframe === "Daily" || minutes) && fresh && data.timeframe === q.timeframe && !tv;
  const drawings = useDrawings(symbol, fail);
  const now = inReplay ? undefined : live?.quotes[symbol];
  const alerts = useAlerts(symbol, quote(row, data, symbol, now).last, setFlash);
  const [editing, setEditing] = useState<string | null>(null); // the alert whose form is open
  useEffect(() => setEditing(null), [symbol, tv]);
  useEffect(() => {
    if (!editing) return;
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && setEditing(null);
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [editing]);
  const edited = editing ? alerts.find(editing) : null;
  const [magnet, setMagnet] = usePref<boolean>(DRAW_MAGNET_KEY, false);
  const undo = useRef<(() => void) | null>(null);
  undo.current = toolsOn ? drawings.undo : null;
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key.toLowerCase() !== "z" || !(e.ctrlKey || e.metaKey) || e.shiftKey || typing(e) || !undo.current) return;
      undo.current();
      e.preventDefault();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);
  // Drawings with a point after the replay's day would show where the price went; the ones made
  // in this replay stay
  const [made, setMade] = useState<string[]>([]);
  const shown = drawings.list.filter((d) => visibleOn(d, q.timeframe));
  const lines = past ? shown.filter((d) => made.includes(d.id) || d.points.every((p) => p.time <= past)) : shown;
  const startReplay = (day: string) => {
    setMade([]);
    replay.start(day);
  };
  const onReplay = () => {
    if (replay.mode !== "off") return replay.stop();
    setTool("none");
    setWriting(null);
    setEditing(null);
    replay.pick();
  };
  const rail = { tool, onTool: setTool, enabled: toolsOn && replay.mode !== "pick", alerts: alerts.ready, replaying: inReplay, minutes, magnet, onMagnet: () => setMagnet(!magnet), onUndo: drawings.undo };

  const bar = {
    symbol,
    row: inReplay ? undefined : row,
    now,
    live: inReplay ? null : live,
    data,
    q,
    setQ,
    position,
    canPrev: !inReplay && rows.length > 0 && at !== 0,
    canNext: !inReplay && rows.length > 0 && at < rows.length - 1,
    onStep: step,
    watching: watching.on,
    onWatch: watching.toggle,
    sideOpen,
    onSide: () => setSides({ list: !sideOpen, stock: bottomOpen }),
    stockOpen: wide && !inReplay ? bottomOpen : null,
    onStock: () => setSides({ list: sideOpen, stock: !bottomOpen }),
    second: second.on,
    onSecond: () => setSecond({ ...second, on: !second.on }),
    tv,
    replay: data?.replay === undefined || minutes ? null : replay.mode,
    onReplay,
    onTv: () => {
      replay.stop();
      setTv(!tv);
      setTool("none");
      setWriting(null);
    },
  };

  const saveDrawing = (d: Drawing) => {
    if (d.tool === "alert") return alerts.save(d);
    if (inReplay) setMade((ids) => [...ids, d.id]);
    return drawings.save(d);
  };
  const replayBar = <ReplayBar r={replay} candles={fresh ? data.candles : []} daily={q.timeframe === "Daily"} />;
  const chart = (
    <div className={`ws-chart${fresh ? "" : " stale"}`}>
      {tv && symbol && (fresh || error) && <TradingViewChart symbol={tvSymbol(fresh ? data.tradingview : undefined, symbol)} q={q} />}
      {error && !tv && <p className="error ws-note">{error}</p>}
      {listError && <p className="error ws-note">{listError}</p>}
      {!symbol && !error && <p className="muted ws-empty">{loadingList ? "Loading the list…" : "Pick a stock from the list, or press / to search."}</p>}
      {!tv && data && data.candles.length > 0 && (
        <DrawChart
          data={replay.shown ?? data}
          height="fill"
          markerText={false}
          steady={inReplay ? !!data.replay : !!data.live?.poll}
          log={log}
          tool={replay.mode === "pick" ? "replay" : toolsOn ? tool : "none"}
          drawing={{
            drawings: !fresh ? [] : inReplay ? lines : [...lines, ...alerts.lines(data.candles[data.candles.length - 1].time)],
            onSave: toolsOn && drawings.loaded ? saveDrawing : undefined,
            onDelete: (d) => (d.tool === "alert" ? alerts.remove(d) : drawings.remove(d)),
            onBell: alerts.ready && !inReplay ? (d) => (d.tool === "alert" ? setEditing(d.id) : alerts.at(d.points[0].price)) : undefined,
            onToolDone: () => setTool("none"),
            magnet,
          }}
          onRemovePane={(id) => setQ((x) => ({ ...x, panes: (x.panes ?? []).filter((p) => p !== id) }))}
          comments={q.comments === false ? undefined : past ? comments.filter((c) => (dayOf(c.id) ?? c.time) <= past) : comments}
          onComment={
            replay.mode === "pick"
              ? (at) => startReplay(endOfBar(data.candles, data.candles.findIndex((k) => k.time === at.time), q.timeframe === "Daily"))
              : inReplay ? undefined : startComment
          }
          onOpenComment={openComment}
          box={
            writing && fresh
              ? {
                  at: writing.at,
                  body: (
                    <CommentBox
                      key={writing.key}
                      symbol={symbol}
                      open={writing}
                      onSaved={reloadNotes}
                      onClose={closeComment}
                      onRemoved={() => {
                        reloadNotes();
                        closeComment();
                      }}
                    />
                  ),
                }
              : null
          }
        />
      )}
      {!tv && data && fresh && data.candles.length === 0 && <p className="muted ws-empty">{data.timeframe in MINUTES ? (data.live?.keys ? `No minute bars for ${symbol} here.` : data.live?.note) : `No daily bars for ${symbol} in the data repo yet.`}</p>}
      {!tv && fresh && data.live?.note && data.candles.length > 0 && <p className="muted live-note" role="status">{data.live.note}</p>}
      {!tv && data && data.candles.length > 0 && (
        <button type="button" className={`ghost log-btn${log ? " on" : ""}`} aria-pressed={log} title="Log scale: equal steps are equal percentages" onClick={() => setLog(!log)}>
          Log
        </button>
      )}
      {edited && (
        <div className="alert-box" role="dialog" aria-label="Edit alert">
          <AlertForm
            key={edited.alert_id}
            menu={alerts.menu}
            initial={bodyOf(edited)}
            tickerFixed
            submit="Save alert"
            onSubmit={(body) => alerts.submit(edited.alert_id, body).then(() => setEditing(null))}
            onCancel={() => setEditing(null)}
          />
        </div>
      )}
      {flash && (
        <p className="flash" role="status">
          {flash}
        </p>
      )}
    </div>
  );
  const bottom = (
    <BottomPanel
      symbol={symbol}
      data={data}
      row={row}
      side={wide && !phone}
      notesVersion={notesVersion}
      open={bottomOpen}
      onToggle={() => setSides({ list: sideOpen, stock: !bottomOpen })}
      onMessage={setFlash}
      drawingsVersion={drawings.version}
      onSaved={() => {
        reload();
        drawings.reload();
      }}
    />
  );

  if (phone) {
    return (
      <div className="ws phone">
        <h1 className="sr-only">Chart</h1>
        <PhoneHeader {...bar} />
        {chart}
        {replayBar}
        <ToolsRow q={q} setQ={setQ} data={data} rail={rail} tv={tv} onTv={bar.onTv} replay={bar.replay} onReplay={onReplay} />
        {!inReplay && bottom}
        {!inReplay && <Sheet title={position}>
          <div className="sheet-picker">
            {picker}
            <ListFilter value={filter} onChange={setFilter} />
          </div>
          <PhoneList rows={rows} symbol={symbol} onPick={pick} filtered={filter.trim() !== ""} loading={loadingList} />
        </Sheet>}
      </div>
    );
  }
  return (
    <div className="ws">
      <h1 className="sr-only">Chart</h1>
      <SymbolBar {...bar} />
      {replayBar}
      <div className={`ws-main${sideOpen && !inReplay ? "" : " no-side"}${wide ? " wide" : ""}`}>
        {sideOpen && !inReplay && (
          <aside className="ws-side" aria-label="List panel">
            <div className="ws-side-head">
              <div className="side-pick">
                {picker}
                <ColumnsMenu hidden={view.hidden} onToggle={toggleColumn} />
              </div>
              <ListFilter value={filter} onChange={setFilter} />
            </div>
            <WatchTable
              rows={rows}
              symbol={symbol}
              onPick={pick}
              sort={sort}
              onSort={onSort}
              label={listLabel}
              hidden={view.hidden}
              filtered={filter.trim() !== ""}
              loading={loadingList}
            />
          </aside>
        )}
        <ToolRail {...rail} replay={tv ? null : bar.replay} onReplay={onReplay} tv={tv} onTv={!inReplay && (tv || !data?.live?.keys) ? bar.onTv : undefined} />
        <div className="ws-charts">
          {chart}
          {second.on && <SecondChart symbol={symbol} q={asked} log={log} drawings={past ? lines : drawings.list} frame={second.frame} onFrame={(frame) => setSecond({ on: true, frame })} version={version} />}
        </div>
        {wide && bottomOpen && !inReplay && bottom}
      </div>
      {!wide && !inReplay && bottom}
    </div>
  );
}
