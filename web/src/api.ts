// The API's shapes (api/main.py) and a small fetch helper. Every number is computed by the
// Python package; the browser only shows it.
import type { Drawing } from "./drawings/model";
import { forget, forgetAfter, keep } from "./kept";
import { manualRunsOn } from "./shell/prefs";

export type Value = string | number | boolean | null;

export interface Tile {
  label: string;
  value: string;
  delta: string | null;
}

export type MoodLevel = "green" | "amber" | "red";

/** One word for the market (QQQ light + heat + IBD) with each reason (board_data.market_mood) */
export interface Mood {
  level: MoodLevel | null;
  word: string;
  reasons: { level: MoodLevel | "none"; text: string }[];
  quotes: Tile[];
}

export interface Market {
  tiles: Tile[];
  details: string[];
  session?: string | null;
  mood?: Mood;
}

/** The plan card's first line (board_data.decision) */
export interface Decision {
  text: string;
  local: string | null;
  session: string | null;
  day: string | null;
}

/** The "Why" card (board_data.why) */
export interface Why {
  summary: string | null;
  points: { ok: boolean; text: string }[];
  lines: string[];
}

export interface Stat {
  label: string;
  value: string;
}

export interface BoardRow {
  ticker: string;
  scan: string;
  scan_label: string;
  grade: string;
  run_label: string;
  run_slot: string;
  exchange?: string | null;
  chg_pct?: number | null;
  avwap_anchor?: string | null;
  run_session?: string | null;
  facts: string[];
  stats: Stat[];
  levels: Record<string, number>;
  decision?: Decision | null;
  why?: Why;
  /** The slots of today's runs this stock was found in (with a run picked on Today). */
  runs?: string[];
  [key: string]: unknown;
}

export type Scope = "graded" | "pushed" | "all" | "watchlists";
export type Timeframe = "1D" | "1W" | "1M";

export interface NextScan {
  slot: string;
  name: string;
  when: string;
  at: string;
}

export interface Today {
  scope: Scope | "screen";
  rows: BoardRow[];
  hidden_c: number;
  total: number;
  next_scan?: NextScan | null;
}

/** One scan run of today: its time in New York and Copenhagen and the stocks to act on it found. */
export interface TodayRun {
  id: string;
  slot: string;
  name: string;
  ny: string | null;
  cph: string | null;
  count: number;
}

export interface TodayRuns {
  session: string | null;
  all: { id: "all"; label: string; count: number };
  runs: TodayRun[];
}

/** One scan hit of a run (a stock and a scan), as the Screener's "Scan hits" table shows it. */
export interface ScanHit {
  ticker: string;
  scan: string;
  scan_label: string;
  grade: string;
  runs: string[];
  levels: Record<string, number>;
  [key: string]: unknown;
}

export interface ScanHits {
  run: string;
  label: string;
  count: number;
  scans: { id: string; label: string; count: number }[];
  rows: ScanHit[];
}

/** `[ticker, company name]`, name empty when the data repo has none. */
export interface SymbolList {
  asof: string | null;
  symbols: [string, string][];
}

export interface Candle {
  time: string;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
  /** A minute bar outside 09:30-16:00. */
  extended?: boolean;
}

export interface Line {
  name: string;
  colour: string;
  scale: "right" | "rs";
  pts: { time: string; value: number }[];
}

export interface Bars {
  ticker: string;
  tf: Timeframe;
  candles: Candle[];
  lines: Line[];
}

export interface RunInfo {
  id: string;
  label: string;
  session: string;
  slot: string;
  kind: string;
  has_universe: boolean;
  has_breadth: boolean;
}

export interface RunScans {
  run: string;
  label: string;
  scans: Record<string, { label: string; pushed: boolean; count: number; hits: unknown[] }>;
}

export type FieldKind = "num" | "pct" | "money" | "bool" | "text";

export interface Filter {
  field: string;
  op: string;
  value: Value | Value[];
}

export interface ScreenSpec {
  filters: Filter[];
  sort: string | null;
  descending: boolean;
  /** Your own yes/no formula, on top of the filters. */
  formula?: string | null;
  /** Your own formula columns. */
  columns?: FormulaColumn[];
}

export interface FormulaColumn {
  name: string;
  formula: string;
}

export interface FormulaCheck {
  ok: boolean;
  yes_no: boolean;
  message: string | null;
  at: number | null;
}

export interface FormulaHelp {
  examples: { name: string; text: string; yes_no: boolean }[];
  words: [string, string][];
}

export interface ScreenerMeta {
  fields: Record<string, { label: string; kind: FieldKind; group: string }>;
  ops: Record<FieldKind, string[]>;
  shown: string[];
  examples: Record<string, ScreenSpec>;
  saved: Record<string, ScreenSpec>;
  labels: Record<string, string>;
}

export interface ScreenRequest extends ScreenSpec {
  source: "all" | "hits" | "list";
  watchlist?: string | null;
  data: "close" | "live";
  run?: string | null;
  scan?: string | null;
  tiers?: string[];
  /** More columns to bring back (screener fields), beside the usual ones. */
  more?: string[];
}

export interface ScreenResult {
  count: number;
  when: string;
  summary: string;
  columns: string[];
  rows: Record<string, Value>[];
  tickers: string[];
  tv_list: string;
  /** Each stock's TradingView chart address (`board_data.tradingview_url`). */
  tv?: Record<string, string>;
  formula_columns?: { key: string; name: string; yes_no: boolean }[];
  /** What a formula could not see (too little history, missing days), in words. */
  formula_note?: string | null;
  signal_ids: Record<string, string>;
}

export type Row = Record<string, Value>;

export interface TicketLine {
  label: string;
  value: string;
}

export interface TicketView {
  kinds: Record<string, string>;
  default: string;
  kind: string;
  price_label: string;
  plan_price: number | null;
  note: string | null;
  error: string | null;
  ticket: {
    order_type: string;
    shares: number;
    est_entry: number;
    stop: number;
    risk_usd: number;
    position_usd: number;
    capped: boolean;
    when: string;
    lines: TicketLine[];
    caption: string;
    summary?: string;
  } | null;
}

export interface StockNote {
  note_id: string;
  note_date: string;
  text: string;
}

export interface Alert {
  alert_id: string;
  ticker: string;
  level: number | null; // null: its conditions decide
  direction: string;
  note: string;
  /** In words ("above 12.50 · RVOL ≥ 2"). This and the rest are missing on an older program. */
  text?: string;
  conditions?: AlertCondition[];
  repeat?: string;
  until?: string;
  /** It sits on a sloping line: `level` is where that is today. */
  line?: AlertLine | null;
}

export interface AlertLine {
  id: string; // the drawing's
  points: [string, number][];
  log: boolean;
}

export interface AlertCondition {
  kind: string;
  side: string;
  value: number | string | null;
}
/** A condition the form offers (trading_os/alert_conditions.py). */
export interface ConditionKind {
  kind: string;
  name: string;
  sides: { side: string; text: string }[];
  default: number | string | null;
  unit: string;
  choices: number[] | null;
  hint: string;
}
export interface AlertBody {
  ticker: string;
  level: number | null;
  direction: string;
  note: string;
  conditions: AlertCondition[];
  repeat: string; // once | daily
  until: string | null;
  line?: AlertLine | null;
  last?: number | null;
}

export interface Alerts {
  directions: string[];
  alerts: Alert[];
  fired: Row[];
  message?: string;
  alert_id?: string; // the one just saved
  conditions?: ConditionKind[];
  max_conditions?: number;
}

export interface GradeNote {
  kind: "signal" | "trade";
  ref_id: string;
  grades: string[];
  grade: string;
  notes: string;
  tags: string;
  /** How sure you were: 1 small, 2 normal, 3 high; null when not set */
  conviction: number | null;
  convictions: number[];
  attachments: string[];
  message?: string;
}

export interface Totals {
  positions: number;
  open_pnl: number;
  at_risk_usd: number;
  at_risk_pct: number | null;
}

export interface PositionCard {
  ticker: string;
  setup: string;
  direction: string;
  shares: number;
  entry_date: string;
  entry: number;
  price: number | null;
  move_pct: number | null;
  open_r: number | null;
  pnl: number | null;
  to_stop_pct: number | null;
  stop: number | null;
  facts: string[];
}

export interface Positions {
  source: string | null;
  totals: Totals;
  cards: PositionCard[];
  caption?: string;
}

export interface JournalOpen {
  totals: Totals;
  rows: Row[];
  plan: Row[];
  plan_day: string | null;
  plan_caption?: string;
}

export interface PlanHit {
  ticker: string;
  scan: string;
  plan_entry: number;
  plan_stop: number;
  label: string;
}

export interface JournalPlans {
  today: string;
  plans: Row[];
  hits: PlanHit[];
  setups: string[];
  message?: string;
}

export interface Suggestion {
  suggestion: { shares: number; position_usd: number; risk_usd: number; capped: boolean } | null;
  text: string | null;
}

export interface RuleItem {
  item: string;
  label: string;
  status: "ok" | "differs" | "unknown";
  reason: string;
}

export interface TradeRules {
  trade_id: string;
  ticker: string;
  open: boolean;
  items: RuleItem[];
  proposed: "yes" | "no" | "unclear";
  answer: { followed: boolean; reason: string; note: string } | null;
}

export interface RuleCheckData {
  checks: Record<string, TradeRules>;
  summary: string;
  reasons: Record<string, string>;
}

export interface ClosedStats {
  trades: number;
  win_rate: number | null;
  avg_r: number | null;
  pnl: number;
}

export interface JournalClosed {
  stats: ClosedStats;
  /** Closed trades by conviction: count, win %, mean R, total R */
  by_conviction: Row[];
  curve: { time: string; value: number }[];
  trades: Row[];
  caption: string;
}

export interface Table {
  columns: string[];
  rows: Row[];
  caption?: string;
}

export interface WatchList {
  name: string;
  label: string | null;
  columns: string[];
  rows: Row[];
  tv_list: string;
  tv?: Record<string, string>;
}

export interface WatchAdded {
  kind: "success" | "warning" | "error";
  added: string[];
  already: string[];
  unknown: string[];
  lines: string[];
}

export type ScanWatchlists = Record<string, { label: string; rows: Row[] }>;

export interface TrendLine {
  id: string;
  label: string;
  colour: string;
  x0: string;
  y0: number;
  x1: string;
  y1: number;
  extend: boolean;
  pts: { time: string; value: number }[];
}

export interface Level {
  name: string;
  price: number;
  colour: string;
}

export interface ChartMarker {
  time: string;
  position: "aboveBar" | "belowBar";
  shape: "arrowUp" | "arrowDown";
  color: string;
  text: string;
}

export interface ChartData {
  ticker: string;
  period: string;
  timeframe: string;
  candles: Candle[];
  lines: Line[];
  avwaps: { name: string; colour: string; pts: { time: string; value: number }[] }[];
  trend: TrendLine[];
  markers: ChartMarker[];
  levels: Level[];
  visible: { from: string; to: string } | null;
  /** Your formula's dots: on how many of the bars it could be worked out on, or what is wrong. */
  formula?: { true: number; known: number; error: string | null } | null;
  /** What is drawn under the price; `values` has one entry per candle. */
  panes?: ChartPane[];
  /** Live prices; left out: a program from before them. */
  live?: LiveState;
  /** Another stock's closes on the same bars. */
  compare?: { ticker: string; pts: { time: string; value: number }[] };
  /** null: not in a replay; left out: a program that can't replay yet. */
  replay?: ReplayAt | null;
  quick_anchors: Record<string, string>;
  marks: Row[];
  dates: string[];
  tradingview: string;
  note: string;
  /** A name for each bar's time when the real dates are hidden (the Practice page's "day -3") */
  labels?: Record<string, string> | null;
}

export interface LiveState {
  /** The Alpaca keys are set where the dashboard runs. */
  keys: boolean;
  state: "pre" | "regular" | "post" | "closed" | null;
  /** New York's time of the answer. */
  at: string | null;
  /** Ask again after so many seconds; null: don't. */
  poll: number | null;
  note: string | null;
}

/** The last trades of the stocks asked for. */
export interface LiveQuotes {
  on: boolean;
  state: "pre" | "regular" | "post" | "closed";
  at: string | null;
  poll: number | null;
  quotes: Record<string, { last: number; chg_pct: number | null }>;
}

/** A day the stock reacted to its results (`stock_facts.earnings`). */
export interface EarningsDay {
  day: string;
  timing: string | null;
  gap_pct: number | null;
  move_pct: number | null;
  quarter: string | null;
  eps_growth: number | null;
  sales_growth: number | null;
  filed: string | null;
}

/** The middle stock's moves in a group of stocks. */
export interface GroupMoves {
  stocks: number;
  chg_pct: number | null;
  ret_22: number | null;
  ret_63: number | null;
}

/** A stock in its industry, at the last close. */
export interface StockGroup {
  ticker: string;
  industry: string | null;
  sector: string | null;
  session: string | null;
  rank: number | null;
  rank_of: number | null;
  place: number | null;
  place_of: number | null;
  industry_moves: GroupMoves | null;
  sector_moves: GroupMoves | null;
  rows: { ticker: string; place: number; rs_pct: number | null; chg_pct: number | null; ret_22: number | null; ret_63: number | null }[];
}

export interface Headline {
  time: string; // New York
  headline: string;
  source: string;
  url: string | null;
  stocks: number; // how many stocks the article names
}

/** A position drawn on the Chart, asked for its size and risk. */
export interface TradeAsk {
  ticker: string;
  direction: "long" | "short";
  entry: number;
  stop: number;
  target?: number;
  last?: number;
  shares?: number;
  risk_pct?: number;
  margin: boolean;
  need_pct?: number;
  rate_pct?: number;
  kind?: string;
}

/** `trade_size.work_out`, in USD; with no room for a share only the first ones are there. */
export interface TradeSize {
  shares: number;
  suggested: number;
  capped: boolean;
  usual_risk_pct: number;
  currency: string;
  usd_rate: number;
  kind: string;
  kinds: Record<string, string>;
  order: string | null;
  warnings: string[];
  position_usd?: number;
  position_pct?: number;
  risk_usd?: number;
  risk_pct?: number;
  exposure_usd?: number;
  leverage?: number;
  borrowed_usd?: number;
  interest_day_usd?: number;
  call_price?: number | null;
  gaps?: { pct: number; loss_usd: number; loss_pct: number }[];
}

/** Where a replay stands: the last day shown and the days to ask for to step one bar. */
export interface ReplayAt {
  day: string;
  prev: string | null;
  next: string | null;
  left: number;
  /** The daily bars, when the chart shows weeks or months. */
  days: Omit<Candle, "volume">[] | null;
}

export interface ChartPane {
  id: string;
  name: string;
  values: (number | null)[];
  guides: number[];
  error: string | null;
  /** Its bars are being fetched: ask again in a while. */
  waiting?: boolean;
}

/** The stock panel's facts: in groups, a value we don't have is null. */
export interface StockFacts {
  ticker: string;
  known: boolean;
  session: string | null;
  groups: { title: string; rows: { label: string; value: number | string | null; kind: string; note: string | null }[] }[];
}

/** EPS and sales as filed with SEC, newest quarter first; growth in % against a year earlier. */
export interface StockQuarters {
  ticker: string;
  filed_to: string | null;
  rows: {
    quarter: string;
    period_end: string;
    eps: number | null;
    eps_growth: number | null;
    sales: number | null;
    sales_growth: number | null;
  }[];
}

export interface ChartNotes {
  notes: { note_id: string; note_date: string; text: string; written: string | null; edited: string | null; price?: number | null }[];
  daily: { note_date: string; text: string; also: string[] }[];
}

/** What a broker export holds before anything is written (fills_import.preview) */
export interface ImportPreview {
  ok: boolean;
  error: string | null;
  lines: string[];
  rows: number;
  new: number;
  existing: number;
  first_date: string | null;
  last_date: string | null;
}

export interface TodayNote {
  day: string;
  text: string;
  note_id: string | null;
}

export interface PracticeTotals {
  answered: number;
  picks_r: number;
  equal_r: number;
  picks_r_per_signal: number | null;
  equal_r_per_signal: number | null;
}

export interface PracticeStats {
  pool: string;
  answered: number;
  by_choice: Record<string, { count: number; mean_r: number | null }>;
  by_shown: { blind: PracticeTotals; shown: PracticeTotals };
  picks_r: number;
  equal_r: number;
  picks_r_per_signal: number | null;
  equal_r_per_signal: number | null;
  big: { total: number; taken: number; skipped: number };
  losers: { total: number; taken: number; skipped: number };
  remaining: number;
  pool_size: number;
}

export interface PracticeState {
  available: boolean;
  /** Your setups (long) and, when exported, the big-gain shorts: each with its own numbers */
  books?: { id: string; label: string }[];
  pools: { id: string; label: string }[];
  choices?: string[];
  multiplier?: Record<string, number>;
  stats: Record<string, PracticeStats>;
  lines: string[];
}

export interface PracticeResult {
  choice: string;
  pool: string;
  net_r: number;
  pick_r: number;
  hold_days: number;
  entry_date: string;
  ticker: string;
  setup: string;
  answered_at: string | null;
  shown: boolean;
  note: string;
}

export interface PracticeSignal {
  signal_id: string;
  pool: string;
  answered: boolean;
  shown: boolean;
  ticker: string | null;
  facts: { label: string; value: string }[];
  chart: ChartData;
  result: PracticeResult | null;
}

export interface PracticeAnswered {
  signal_id: string;
  pool: string;
  ticker: string;
  setup_name: string;
  choice: string;
  net_r: number;
  entry_date: string;
  hold_days: number;
  answered: string;
  shown: boolean;
  note: string;
}

/** A table from the API: column names and JSON rows; `total` counts rows before any limit. */
export interface ApiTable {
  columns: string[];
  rows: Row[];
  total: number;
}

export interface StrategyRules {
  labels: string[];
  label: string;
  heading: string;
  rules: string;
  settings: Row[];
  heat: Row[];
  heat_note: string | null;
}

export interface HowTested {
  setups: { setup: string; grades: string; points: string[]; buy: string; stop: string; exit: string }[];
  caption: string;
  write_up: string | null;
}

export interface StudyGrades {
  period: string | null;
  source: string | null;
  sizes: Row[];
  ungraded: string;
  strategies: {
    title: string;
    entry: string;
    stop: string;
    exit: string;
    bands: string;
    base: string;
    history: Row[];
    features: Row[];
  }[];
  costs: string[];
  report: string | null;
}

export interface HistoryQuery {
  period: "2y" | "10y";
  strategies: string[] | null;
  years: number[] | null;
  states: string[];
  ep: { gap_min: number; rvol_min: number; months_min: number; earnings: string; must: string[] } | null;
  split: string;
  one: string | null;
}

export interface HistoryView {
  empty: boolean;
  graded: { summary: ApiTable; by_grade: ApiTable; caption: string };
  caption?: string;
  strategies?: string[];
  years?: number[];
  picked?: string[];
  chosen_years?: number[];
  ep_flags?: string[];
  splits?: string[];
  split?: string;
  count?: number;
  summary?: ApiTable;
  summary_caption?: string;
  compared?: ApiTable;
  one?: string;
  events?: ApiTable;
}

export interface Entries {
  published: boolean;
  caption?: string;
  best?: ApiTable | null;
  exits?: string[];
  exit?: string;
  strategies?: string[];
  strategy?: string;
  by_year?: ApiTable;
  splits?: string[];
  split?: string;
  picked?: string[];
  shown?: string[];
  table?: ApiTable;
}

export interface Regime {
  published: boolean;
  caption?: string;
  mix?: ApiTable;
  strategies?: string[];
  strategy?: string;
  exits?: string[];
  exit?: string;
  entries?: string[];
  entry?: string | null;
  stops?: string[];
  stop?: string | null;
  filters?: ApiTable;
  by_year?: ApiTable;
}

export interface LiveGrades {
  compare: ApiTable | null;
  gaps: ApiTable | null;
  signals: ApiTable | null;
  monthly: string | null;
  caption: string;
}

export interface Jobs {
  grid: ApiTable;
  freshness: ApiTable;
  failures: ApiTable;
  cache: { used_gb: number; limit_gb: number };
}

export interface Status {
  level: "ok" | "warn" | "error";
  text: string;
  details: string[];
}

export type Spark = { time: string; open: number; high: number; low: number; close: number }[];

export interface ScansPage {
  caption: string;
  rows: Row[];
  names: { key: string; label: string }[];
  writable: boolean;
  checkout: boolean;
  note: string | null;
}

export interface RunsPage {
  caption: string;
  rows: Row[];
  names: { key: string; label: string }[];
  started: boolean;
  writable: boolean;
  checkout: boolean;
  note: string | null;
}

export interface RunForm {
  enabled: boolean;
  first: string;
  second: string | null;
  clock: string;
  window: [string, string] | null;
}

export interface ScanForm {
  name: string;
  label: string;
  enabled: boolean;
  action: string;
  push: string | null;
  numbers: { key: string; value: number; kind: "int" | "float" }[];
  flags: { key: string; value: boolean }[];
  push_label: string;
  note: string;
  push_slots: string[];
}

export interface MarketPage {
  empty: boolean;
  tiles?: Tile[];
  ibd?: ApiTable;
  ibd_caption?: string;
  heat?: {
    bands: { band: string; label: string }[];
    now: string;
    count: number;
    band: string;
    table: ApiTable;
    caption: string;
  } | null;
  periods?: string[];
  period?: string;
  groups?: string[];
  picked?: string[];
  sectors?: ApiTable | null;
  sector_caption?: string;
  rotation?: { ticker: string; name: string | null; group: string; x: number; y: number }[];
  back?: string;
  industries?: { top: ApiTable; climbing: ApiTable; caption: string } | null;
  breadth?: ApiTable;
  ratios?: { time: string; ratio_5d: number | null; ratio_10d: number | null }[];
}

export interface DailyNote {
  note_id: string;
  note_date: string;
  text: string;
  tags: string[];
}

export interface DailyNotes {
  notes: DailyNote[];
  tags: string[];
  days: number[];
  caption: string;
  kept: string;
}

// The Journal notebook (`/api/notebook`): every note the sidebar lists, with its text.
export interface NbDaily {
  id: string;
  date: string;
  text: string;
  /** Stocks the note is about ($TICKER in the text, or typed) */
  stocks: string[];
  tags: string[];
}

export interface NbTrade {
  /** A closed trade's id, or `open-TICKER-DATE` while it is still open */
  id: string;
  status: "open" | "closed";
  ticker: string;
  direction: string;
  entry_date: string | null;
  exit_date: string | null;
  setup: string;
  r: number | null;
  pnl: number | null;
  entry: number | null;
  exit: number | null;
  stop: number | null;
  grade: string;
  conviction: number | null;
  text: string;
  tags: string[];
  typed_tags: string[];
}

export interface NbStockNote {
  note_id: string;
  date: string;
  text: string;
  tags: string[];
}

export interface NbStock {
  ticker: string;
  notes: NbStockNote[];
  tags: string[];
}

export interface NbPage {
  slug: string;
  title: string;
  created: string;
  updated: string;
  text: string;
  /** Front-matter tags and the #tags in the text */
  tags: string[];
  typed_tags: string[];
}

export interface NbIndex {
  today: string;
  daily: NbDaily[];
  trades: NbTrade[];
  stocks: NbStock[];
  pages: NbPage[];
  tags: { tag: string; count: number }[];
  tickers: string[];
}

export interface NbCard {
  last: number | null;
  chg_pct: number | null;
  grade: string;
}

/** One list in the Chart's picker (`/api/chart-lists`). */
export interface ChartListInfo {
  id: string;
  label: string;
  group: string;
  count: number;
}

/** One row of a Chart list (`/api/chart-lists/{id}`): numbers from the newest EOD snapshot. */
export interface ChartListRow {
  ticker: string;
  grade: string;
  setup: string;
  last: number | null;
  chg_pct: number | null;
  rvol: number | null;
  signal_id: string | null;
  /** Today's runs it was a hit in (slots). */
  runs?: string[];
}

export interface ChartList {
  id: string;
  label: string;
  rows: ChartListRow[];
}

/** A ticker everywhere (`/api/search/ticker`): its scan hits, where it sits, its notes. */
export interface SearchTicker {
  ticker: string;
  runs_searched: number;
  hits: { run: string; scan: string; tier: string | null; grade: string | null; why: string | null; points: string | null }[];
  places: string[];
  notes: { date: string; kind: string; text: string }[];
}

/** Words in the notes and the guide (`/api/search/words`). */
export interface SearchWords {
  q: string;
  stock: { ticker: string; date: string; text: string }[];
  daily: { date: string; text: string }[];
  journal: { kind: string; ref_id: string; text: string }[];
  guide: { section: string; line: string }[];
}

/** One pushed scan's table of one run (`/api/scan-tables`): the scan's own columns, the A+/A/B
 * blocks as the push shows them, the facts behind the names and the stocks with a saved chart. */
export interface ScanTable {
  scan: string;
  label: string;
  shown: number;
  total: number;
  columns: { header: string; key: string; fmt: string }[];
  rows: Record<string, Value>[];
  blocks: { ticker: string; title: string; lines: string[] }[];
  facts: string[];
  charts: string[];
}

export interface ScanTables {
  run: string;
  label: string;
  scans: ScanTable[];
}

export interface SavedMark {
  mark_id: string;
  kind: string;
  text: string;
}

export interface ChartQuery {
  period: string;
  timeframe: string;
  span: string;
  lines: string[];
  hits: boolean;
  fills: boolean;
  levels: boolean;
  anchors: string[];
  /** Dots on the bars where this yes/no formula was true. */
  formula?: string;
  /** Under the price: ids of `chart_view.PANES`, or "f:" and your own formula. */
  panes?: string[];
  /** Your comments on the chart (drawn by the page, not asked from the API). */
  comments?: boolean;
  /** The E under each earnings day (drawn by the page too). */
  earnings?: boolean;
  /** The N under each day that opened with a gap, and the volume at each price (drawn by the page). */
  news?: boolean;
  profile?: boolean;
  /** The replay: the chart as it was at this day's close. */
  until?: string;
  /** Another stock drawn over this one, both in %. */
  compare?: string;
  /** Minute bars: without pre-market and after hours when false, and the last day shown. */
  ext?: boolean;
  day?: string;
}

export const INDICATORS = [
  "MA 10",
  "MA 20",
  "MA 50",
  "MA 200",
  "EMA 9",
  "EMA 21",
  "AVWAP (signal day)",
  "RS vs QQQ",
] as const;
export const DEFAULT_INDICATORS = ["MA 10", "MA 20", "MA 50"];

// Writes to the data repo, for the automatic Save & push (design review 4 Nov 2026). These POSTs
// only read or compute, or write outside the data repo, so they don't count.
const NOT_WRITES = [
  /^\/api\/ticket$/,
  /^\/api\/trade\/size$/,
  /^\/api\/journal\/import\/preview$/,
  /^\/api\/screener\/run/,
  /^\/api\/research\//,
  /^\/api\/system\/validation$/,
  /^\/api\/system\/cache/,
  /^\/api\/sync\//,
  /^\/api\/scans\//,
  /^\/api\/timed-runs\//,
];
type WriteListener = (path: string) => void;
const writeListeners = new Set<WriteListener>();

/** Called after each successful write to the data repo; returns the unsubscribe. */
export function onWrite(listener: WriteListener): () => void {
  writeListeners.add(listener);
  return () => writeListeners.delete(listener);
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  if ((init?.method ?? "GET").toUpperCase() === "GET") return keep(path, () => send<T>(path, init));
  try {
    return await send<T>(path, init);
  } finally {
    forgetAfter(path); // also after an error: it may have been stored
  }
}

async function send<T>(path: string, init?: RequestInit): Promise<T> {
  const method = (init?.method ?? "GET").toUpperCase();
  const res = await fetch(path, {
    ...init,
    // The Settings toggle "Show manual test runs" (per browser): every route lists runs by it
    headers: {
      "Content-Type": "application/json",
      "X-Manual-Runs": manualRunsOn() ? "1" : "0",
      ...(init?.headers ?? {}),
    },
  });
  if (!res.ok) {
    let detail = res.statusText;
    try {
      detail = (await res.json()).detail ?? detail;
    } catch {
      /* not JSON */
    }
    throw new Error(String(detail));
  }
  const out = (await res.json()) as T;
  if (method !== "GET") forgetAfter(path); // before anyone who listens asks again
  if (method !== "GET" && !NOT_WRITES.some((r) => r.test(path))) {
    writeListeners.forEach((l) => l(path));
  }
  return out;
}

const post = <T>(path: string, body: unknown, method = "POST") =>
  request<T>(path, { method, body: JSON.stringify(body) });
const enc = encodeURIComponent;

/** `again`: a repeat while the page is open, which the server answers from memory. */
export function chartPath(ticker: string, q: ChartQuery, again = false): string {
  const p = new URLSearchParams({
    period: q.period,
    timeframe: q.timeframe,
    span: q.span,
    lines: q.lines.join(","),
    hits: String(q.hits),
    fills: String(q.fills),
    levels: String(q.levels),
    anchors: q.anchors.join(","),
    ...(q.formula ? { formula: q.formula } : {}),
    ...(q.until ? { until: q.until } : { live_bar: "true" }),
    ...(again ? { again: "true" } : {}),
    ...(q.compare ? { compare: q.compare } : {}),
    ...(q.ext === false ? { ext: "false" } : {}),
    ...(q.day ? { day: q.day } : {}),
  });
  for (const x of q.panes ?? []) p.append("pane", x);
  return `/api/chart/${enc(ticker)}?${p}`;
}

export const api = {
  today: (scope: Scope, tickers?: string[], screen?: string | null, wl?: string | null, run?: string | null) => {
    const q = new URLSearchParams({ scope });
    if (wl) q.set("wl", wl);
    if (run) q.set("run", run);
    if (tickers?.length) q.set("t", tickers.join(","));
    if (screen) q.set("screen", screen);
    return request<Today>(`/api/today?${q}`);
  },
  ticket: (row: BoardRow, kind?: string | null, price?: number | null) =>
    post<TicketView>("/api/ticket", { row, kind, price }),
  placeTicket: (row: BoardRow, kind?: string | null, price?: number | null) =>
    post<{ plan_id: string; message: string }>("/api/ticket/place", { row, kind, price }),
  flag: (ticker: string, name: string) => post<{ message: string }>("/api/flags", { ticker, name }),
  stockNotes: (ticker: string) => request<StockNote[]>(`/api/stock-notes/${enc(ticker)}`),
  addStockNote: (ticker: string, text: string) =>
    post<StockNote[]>(`/api/stock-notes/${enc(ticker)}`, { text }),
  alerts: () => request<Alerts>("/api/alerts"),
  addAlert: (a: Partial<AlertBody> & { ticker: string }) => post<Alerts>("/api/alerts", a),
  saveAlert: (id: string, a: AlertBody) => post<Alerts>(`/api/alerts/${enc(id)}`, a, "PUT"),
  removeAlert: (id: string) => request<Alerts>(`/api/alerts/${enc(id)}`, { method: "DELETE" }),
  grade: (kind: "signal" | "trade", ref: string) =>
    request<GradeNote>(`/api/grades/${kind}/${enc(ref)}`),
  saveGrade: (
    kind: "signal" | "trade",
    ref: string,
    body: {
      grade: string;
      notes: string;
      tags: string;
      conviction: number | null;
      screenshots: { name: string; data: string }[];
    },
  ) => post<GradeNote>(`/api/grades/${kind}/${enc(ref)}`, body, "PUT"),
  positions: () => request<Positions>("/api/positions"),
  journalOpen: () => request<JournalOpen>("/api/journal/open"),
  journalSetups: () => request<string[]>("/api/journal/setups"),
  logFill: (body: Record<string, unknown>) => post<{ message: string }>("/api/journal/fills", body),
  journalPlans: () => request<JournalPlans>("/api/journal/plans"),
  suggest: (entry: number, stop: number) =>
    request<Suggestion>(`/api/journal/plans/suggest?entry=${entry}&stop=${stop}`),
  createPlan: (body: Record<string, unknown>) => post<JournalPlans>("/api/journal/plans", body),
  cancelPlan: (id: string) => post<JournalPlans>(`/api/journal/plans/${enc(id)}/cancel`, {}),
  journalClosed: () => request<JournalClosed>("/api/journal/closed"),
  ruleCheck: () => request<RuleCheckData>("/api/journal/rule-check"),
  saveRuleAnswer: (body: { trade_id: string; followed: boolean; reason: string; note: string }) =>
    post<RuleCheckData>("/api/journal/rule-check", body),
  realVsStudy: () => request<Table>("/api/journal/real-vs-study"),
  watchlists: () => request<{ lists: string[]; flags: string[] }>("/api/watchlists"),
  watchlist: (name: string) => request<WatchList>(`/api/watchlists/${enc(name)}`),
  addToWatchlist: (name: string, text: string, exportText: string, note: string) =>
    post<WatchAdded>(`/api/watchlists/${enc(name)}/add`, {
      text,
      export_text: exportText,
      note,
    }),
  removeFromWatchlist: (name: string, tickers: string[]) =>
    post<WatchList>(`/api/watchlists/${enc(name)}/remove`, { tickers }),
  todayRuns: () => request<TodayRuns>("/api/today-runs"),
  scanHits: (run: string) => request<ScanHits>(`/api/scan-hits?run=${enc(run)}`),
  symbols: () => request<SymbolList>("/api/symbols"),
  chartPicks: () => request<{ ticker: string; where: string }[]>("/api/chart/picks"),
  chartLists: () => request<{ lists: ChartListInfo[] }>("/api/chart-lists"),
  chartList: (id: string, tickers?: string[]) =>
    request<ChartList>(`/api/chart-lists/${enc(id)}${tickers ? `?t=${tickers.map(enc).join(",")}` : ""}`),
  settings: () => request<{ data_folder: string }>("/api/settings"),
  health: () => request<{ ok: boolean; runs: number; latest: string | null }>("/api/health"),
  known: (ticker: string) => request<{ ticker: string; known: boolean }>(`/api/known/${enc(ticker)}`),
  searchTicker: (ticker: string) => request<SearchTicker>(`/api/search/ticker/${enc(ticker)}`),
  searchWords: (q: string) => request<SearchWords>(`/api/search/words?q=${enc(q)}`),
  scanTables: (run: string, scan?: string) =>
    request<ScanTables>(`/api/scan-tables?run=${enc(run)}${scan ? `&scan=${enc(scan)}` : ""}`),
  runChartUrl: (run: string, scan: string, ticker: string) =>
    `/api/run-chart/${enc(run)}/${enc(scan)}/${enc(ticker)}`,
  addLevel: (ticker: string, price: number) =>
    post<{ mark_id: string }>(`/api/chart/${enc(ticker)}/levels`, { price }),
  savedMarks: (ticker: string) => request<SavedMark[]>(`/api/chart/${enc(ticker)}/saved`),
  live: (tickers: string[]) => request<LiveQuotes>(`/api/live?t=${enc(tickers.join(","))}`),
  chart: (ticker: string, q: ChartQuery, again = false) => request<ChartData>(chartPath(ticker, q, again)),
  addLine: (ticker: string, body: { x0: string; y0: number; x1: string; y1: number; label?: string; extend: boolean }) =>
    post<{ mark_id: string }>(`/api/chart/${enc(ticker)}/lines`, body),
  drawings: (ticker: string) => request<Drawing[]>(`/api/chart/${enc(ticker)}/drawings`),
  /** `last`: the last price, for an alert on the line (it may now wait on the other side). */
  saveDrawing: (ticker: string, { id, ...body }: Drawing, last: number | null = null) =>
    post<{ mark_id: string }>(`/api/chart/${enc(ticker)}/drawings/${enc(id)}`, { ...body, bell: undefined, last: last ?? undefined }, "PUT"),
  earnings: (ticker: string, period: string) => request<EarningsDay[]>(`/api/chart/${enc(ticker)}/earnings?period=${period}`),
  tradeSize: (t: TradeAsk) => post<TradeSize>("/api/trade/size", t),
  tradePlan: (t: TradeAsk) => post<{ plan_id: string; message: string }>("/api/trade/plan", t),
  addAnchor: (ticker: string, day: string, label: string) =>
    post<{ mark_id: string }>(`/api/chart/${enc(ticker)}/anchors`, { day, label }),
  removeMark: (ticker: string, id: string) =>
    request<{ removed: string }>(`/api/chart/${enc(ticker)}/marks/${enc(id)}`, { method: "DELETE" }),
  chartNotes: (ticker: string) => request<ChartNotes>(`/api/chart/${enc(ticker)}/notes`),
  addChartNote: (ticker: string, text: string, day: string, price?: number) =>
    post<ChartNotes & { note_id: string }>(`/api/chart/${enc(ticker)}/notes`, price === undefined ? { text, day } : { text, day, price }),
  stockFacts: (ticker: string) => request<StockFacts>(`/api/chart/${enc(ticker)}/facts`),
  stockGroup: (ticker: string) => request<StockGroup>(`/api/chart/${enc(ticker)}/group`),
  /** The newest headlines, or the ones behind one day's move; `until`: a replay's day. */
  news: (ticker: string, day?: string, until?: string) =>
    request<{ on: boolean; rows: Headline[] }>(`/api/chart/${enc(ticker)}/news?${new URLSearchParams({ ...(day ? { day } : {}), ...(until ? { until } : {}) })}`),
  stockQuarters: (ticker: string) => request<StockQuarters>(`/api/chart/${enc(ticker)}/quarters`),
  editChartNote: (ticker: string, id: string, text: string, day: string) =>
    post<ChartNotes>(`/api/chart/${enc(ticker)}/notes/${enc(id)}`, { text, day }, "PUT"),
  removeChartNote: (ticker: string, id: string) =>
    request<ChartNotes>(`/api/chart/${enc(ticker)}/notes/${enc(id)}`, { method: "DELETE" }),
  strategyRules: (label?: string) =>
    request<StrategyRules>(`/api/research/strategy-rules${label ? `?label=${enc(label)}` : ""}`),
  howTested: () => request<HowTested>("/api/research/how-tested"),
  studyGrades: () => request<StudyGrades>("/api/research/grades"),
  studyNotes: (name?: string) =>
    request<{ names: string[]; name: string | null; text: string | null }>(
      `/api/research/notes${name ? `?name=${enc(name)}` : ""}`,
    ),
  history: (q: HistoryQuery) => post<HistoryView>("/api/research/history", q),
  historyEvent: (p: Record<string, string>) =>
    request<ChartData>(`/api/research/history/event?${new URLSearchParams(p)}`),
  entries: (p: Record<string, string>) =>
    request<Entries>(`/api/research/entries?${new URLSearchParams(p)}`),
  entryTrades: (strategy: string) => request<ApiTable>(`/api/research/entries/trades/${enc(strategy)}`),
  regime: (p: Record<string, string>) => request<Regime>(`/api/research/regime?${new URLSearchParams(p)}`),
  liveGrades: () => request<LiveGrades>("/api/live/grades"),
  liveStats: (minimum?: number) =>
    request<{ minimum: number; total: number; table: ApiTable }>(
      `/api/live/stats${minimum ? `?minimum=${minimum}` : ""}`,
    ),
  liveGraded: () => request<ApiTable>("/api/live/graded"),
  jobs: () => request<Jobs>("/api/system/jobs"),
  clearCache: () => post<{ message: string }>("/api/system/cache/clear", {}),
  github: () => request<{ answered: boolean; timer?: ApiTable; runs?: ApiTable }>("/api/system/github"),
  validationRuns: () =>
    request<{ runs: { id: string; label: string }[]; scans: { id: string; label: string }[] }>(
      "/api/system/validation/runs",
    ),
  validate: (body: { run: string; scan: string; csv_text: string }) =>
    post<ApiTable>("/api/system/validation", body),
  appendValidation: (body: { run: string; scan: string; csv_text: string }) =>
    post<{ message: string }>("/api/system/validation/append", body),
  timedRuns: (started = false) => request<RunsPage>(`/api/timed-runs${started ? "?started=true" : ""}`),
  runForm: (key: string) => request<RunForm>(`/api/timed-runs/${enc(key)}/form`),
  saveRun: (key: string, values: Record<string, unknown>) =>
    post<{ saved: boolean; message: string; diff: string }>(`/api/timed-runs/${enc(key)}`, { values }),
  commitRun: (key: string) => post<{ ok: boolean; message: string }>(`/api/timed-runs/${enc(key)}/commit`, {}),
  scans: () => request<ScansPage>("/api/scans"),
  scanForm: (name: string) => request<ScanForm>(`/api/scans/${enc(name)}/form`),
  saveScan: (name: string, values: Record<string, unknown>) =>
    post<{ saved: boolean; message: string; diff: string }>(`/api/scans/${enc(name)}`, { values }),
  commitScan: (name: string) => post<{ ok: boolean; message: string }>(`/api/scans/${enc(name)}/commit`, {}),
  pull: () =>
    post<{ ok: boolean; message: string }>("/api/sync/pull", {}).then((r) => {
      if (!/up to date/i.test(r.message)) forget(); // new data may be here
      return r;
    }),
  push: () => post<{ ok: boolean; message: string }>("/api/sync/push", {}),
  marketPage: (p: Record<string, string>) =>
    request<MarketPage>(`/api/market/page?${new URLSearchParams(p)}`),
  guide: () => request<{ text: string | null }>("/api/guide"),
  importPreview: (name: string, data: string) =>
    post<ImportPreview>("/api/journal/import/preview", { name, data }),
  importFills: (name: string, data: string) =>
    post<{ message: string }>("/api/journal/import", { name, data }),
  todayNote: () => request<TodayNote>("/api/journal/daily-notes/today"),
  saveTodayNote: (text: string) => post<TodayNote>("/api/journal/daily-notes/today", { text }, "PUT"),
  practice: (book = "long") => request<PracticeState>(`/api/practice?book=${enc(book)}`),
  practiceNext: (pool: string, book = "long") =>
    request<{ signal_id: string | null }>(`/api/practice/next?pool=${enc(pool)}&book=${enc(book)}`),
  practiceSignal: (id: string, shown: boolean, lines: string[]) =>
    request<PracticeSignal>(
      `/api/practice/signal/${enc(id)}?${new URLSearchParams({ shown: String(shown), lines: lines.join(",") })}`,
    ),
  practiceAnswer: (body: { signal_id: string; pool: string; choice: string; note: string; shown: boolean }) =>
    post<{ result: PracticeResult }>("/api/practice/answer", body),
  practiceNote: (signal_id: string, note: string) =>
    post<{ saved: boolean }>("/api/practice/note", { signal_id, note }, "PUT"),
  practiceAnswers: (book = "long") => request<PracticeAnswered[]>(`/api/practice/answers?book=${enc(book)}`),
  dailyNotes: (tag: string, days: number) =>
    request<DailyNotes>(`/api/journal/daily-notes?${new URLSearchParams({ ...(tag ? { tag } : {}), days: String(days) })}`),
  addDailyNote: (body: { text: string; day: string; tags: string }) =>
    post<{ note_id: string }>("/api/journal/daily-notes", body),
  editDailyNote: (id: string, body: { text: string; day: string; tags: string }) =>
    post<{ note_id: string }>(`/api/journal/daily-notes/${enc(id)}`, body, "PUT"),
  removeDailyNote: (id: string) =>
    request<{ removed: string }>(`/api/journal/daily-notes/${enc(id)}`, { method: "DELETE" }),
  notebook: () => request<NbIndex>("/api/notebook"),
  createPage: (body: { title?: string; text?: string; tags?: string[] }) =>
    post<NbPage>("/api/notebook/pages", body),
  savePage: (slug: string, body: { title?: string; text?: string; tags?: string[] }) =>
    post<NbPage>(`/api/notebook/pages/${enc(slug)}`, body, "PUT"),
  deletePage: (slug: string) =>
    request<{ removed: string }>(`/api/notebook/pages/${enc(slug)}`, { method: "DELETE" }),
  noteImage: (ref: string, name: string, data: string) =>
    post<{ path: string; url: string }>("/api/notebook/images", { ref, name, data }),
  noteCards: (tickers: string[]) =>
    request<Record<string, NbCard>>(`/api/notebook/cards?t=${tickers.map(enc).join(",")}`),
  scanWatchlists: (all: boolean) =>
    request<ScanWatchlists>(`/api/scan-watchlists?include_ended=${all}`),
  market: () => request<Market>("/api/market"),
  status: () => request<Status>("/api/system/status"),
  sparks: (tickers: string[], n = 60) =>
    request<Record<string, Spark>>(`/api/sparks?t=${tickers.map(enc).join(",")}&n=${n}`),
  bars: (ticker: string, tf: Timeframe, indicators: string[], anchor?: string | null) => {
    const q = new URLSearchParams({ tf, indicators: indicators.join(",") });
    if (anchor) q.set("anchor", anchor);
    return request<Bars>(`/api/bars/${encodeURIComponent(ticker)}?${q}`);
  },
  runs: () => request<RunInfo[]>("/api/runs"),
  runScans: (id: string) => request<RunScans>(`/api/runs/${encodeURIComponent(id)}/scans`),
  formulaHelp: () => request<FormulaHelp>("/api/formula/help"),
  checkFormula: (text: string) => request<FormulaCheck>(`/api/formula/check?text=${enc(text)}`),
  screenerMeta: () => request<ScreenerMeta>("/api/screener/meta"),
  options: (field: string) =>
    request<string[]>(`/api/screener/options/${encodeURIComponent(field)}`),
  runScreen: (body: ScreenRequest) =>
    request<ScreenResult>("/api/screener/run", { method: "POST", body: JSON.stringify(body) }),
  saveScreen: (name: string, spec: ScreenSpec) =>
    request<Record<string, ScreenSpec>>(`/api/screens/${encodeURIComponent(name)}`, {
      method: "PUT",
      body: JSON.stringify(spec),
    }),
  deleteScreen: (name: string) =>
    request<Record<string, ScreenSpec>>(`/api/screens/${encodeURIComponent(name)}`, {
      method: "DELETE",
    }),
};
