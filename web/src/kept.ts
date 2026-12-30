// Answers kept in the browser for a minute (30 Dec 2026), so that a page you come back to and the
// next stock of a list open at once. Only what one screen reads again and again; anything you
// save, a pull with new data and a refresh empty it. Two parts of a page asking the same share
// one request. A kept answer is shared: callers must not change it.

export const KEEP_MS = 60_000;
const MOST = 150;

const KEPT = [
  /^\/api\/(today|today-runs|positions|chart-lists|watchlists|scan-watchlists|scan-hits|sparks|symbols)(\/|\?|$)/,
  /^\/api\/market(\/page)?(\?|$)/,
  /^\/api\/chart\/[^/?]+(\?|$)/,
  /^\/api\/chart\/[^/?]+\/(drawings|notes|earnings|quarters|facts|group|saved)(\?|$)/,
];
// POSTs that only read or compute: they change none of the answers
const READS = [
  /^\/api\/ticket$/,
  /^\/api\/trade\/size$/,
  /^\/api\/journal\/import\/preview$/,
  /^\/api\/screener\/run/,
  /^\/api\/research\//,
  /^\/api\/system\/validation$/,
  /^\/api\/sync\//, // a pull that brought something empties it itself (api.ts)
];

const kept = new Map<string, { at: number; done: boolean; answer: Promise<unknown> }>();

/** Whether `path` may be answered from memory. Not the live chart asking again (`again=true`), and
 *  not a replay (`until=`): a whole chart for every day played. */
const keeps = (path: string) => KEPT.some((r) => r.test(path)) && !/[?&](again=true|until=)/.test(path);

const fresh = (path: string) => {
  const hit = kept.get(path);
  return hit && Date.now() - hit.at < KEEP_MS ? hit : undefined;
};

/** Whether the answer to `path` is here already (not still on its way). */
export const isKept = (path: string): boolean => fresh(path)?.done ?? false;

export function forget(): void {
  kept.clear();
}

/** After a request that is not a GET. */
export function forgetAfter(path: string): void {
  if (!READS.some((r) => r.test(path))) forget();
}

export function keep<T>(path: string, ask: () => Promise<T>): Promise<T> {
  if (!keeps(path)) return ask();
  const hit = fresh(path);
  if (hit) return hit.answer as Promise<T>;
  const entry = { at: Date.now(), done: false, answer: ask() as Promise<unknown> };
  for (const [old, { at }] of kept) if (Date.now() - at >= KEEP_MS) kept.delete(old);
  kept.set(path, entry); // the newest last
  while (kept.size > MOST) kept.delete(kept.keys().next().value!);
  entry.answer.then(
    () => {
      entry.done = true;
    },
    () => {
      if (kept.get(path) === entry) kept.delete(path); // an error is asked for again
    },
  );
  return entry.answer as Promise<T>;
}

if (typeof window !== "undefined") {
  // Before the pages that listen for the same event: this one is added first
  window.addEventListener("trading-os:refresh", forget, { capture: true });
}
