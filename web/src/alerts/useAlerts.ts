// Your alerts on the stock in the Chart, as lines the drawing layer can show, move and delete.
// Shown at once, saved behind, one write after the other. An alert drawn here keeps the id it was
// drawn with on screen; `ids` knows which stored alert that is.
import { useCallback, useEffect, useRef, useState } from "react";
import { api, type Alert, type AlertBody, type Alerts } from "../api";
import { type Drawing, newId } from "../drawings/model";
import { bodyOf, EMPTY } from "./AlertForm";

const AMBER = "#f5a524";

/** Which way it is waiting for: up to a price over the last one, down to one under it. */
export const sideFor = (level: number, last: number | null, now = "above") => (last === null ? now : level >= last ? "above" : "below");

export function useAlerts(symbol: string, last: number | null, onMessage: (text: string) => void) {
  const [menu, setMenu] = useState<Alerts | null>(null);
  const ids = useRef(new Map<string, string>()); // on screen -> stored
  const queue = useRef<Promise<unknown>>(Promise.resolve());
  const say = useRef(onMessage);
  say.current = onMessage;

  const show = useCallback((a: Alerts) => {
    const back = new Map([...ids.current].map(([here, stored]) => [stored, here]));
    setMenu({ ...a, alerts: a.alerts.map((x) => ({ ...x, alert_id: back.get(x.alert_id) ?? x.alert_id })) });
  }, []);
  const reload = useCallback(() => api.alerts().then(show, () => {}), [show]);
  useEffect(() => {
    queue.current = queue.current.then(reload);
  }, [reload, symbol]);

  const mine = (menu?.alerts ?? []).filter((a) => a.ticker === symbol);
  const patch = (f: (all: Alert[]) => Alert[]) => setMenu((m) => m && { ...m, alerts: f(m.alerts) });
  /** After the writes before it. A refusal says why and shows what is stored. */
  const write = (run: () => Promise<Alerts>) => {
    const done = queue.current.then(run).then((a) => {
      show(a);
      if (a.message) say.current(a.message);
    });
    queue.current = done.catch(() => reload());
    return done;
  };
  const stored = (id: string) => ids.current.get(id) ?? id;
  const failed = (e: Error) => say.current(`Error: ${e.message}`);

  /** Set or change the alert `id`, from the form (which shows a refusal itself). */
  const submit = (id: string, body: AlertBody) => write(() => api.saveAlert(stored(id), body));

  const save = (d: Drawing) => {
    const level = d.points[0].price;
    const old = mine.find((a) => a.alert_id === d.id);
    if (!old) {
      const body = { ...EMPTY, ticker: symbol, level, direction: sideFor(level, last) };
      patch((all) => [...all, { ...body, until: "", alert_id: d.id }]);
      write(() =>
        api.addAlert(body).then((a) => {
          if (a.alert_id) ids.current.set(d.id, a.alert_id);
          return a;
        }),
      ).catch(failed);
      return;
    }
    // Moved past the price it waits the other way; with conditions the side is what you chose
    const direction = old.conditions?.length ? old.direction : sideFor(level, last, old.direction);
    patch((all) => all.map((a) => (a === old ? { ...a, level, direction } : a)));
    submit(d.id, { ...bodyOf(old), level, direction }).catch(failed);
  };
  const remove = (d: Drawing) => {
    patch((all) => all.filter((a) => a.alert_id !== d.id));
    write(() => api.removeAlert(stored(d.id))).catch(failed);
  };

  /** `{}` in a line's label is its price, which follows a drag. */
  const lines = (day: string | undefined): Drawing[] =>
    mine.flatMap((a) => {
      if (a.line || a.level === null || !day || !menu?.conditions) return []; // an older program can't move them
      const rest = a.conditions?.length && a.text ? a.text.split(" · ").slice(1) : [];
      return [{ id: a.alert_id, tool: "alert" as const, points: [{ time: day, price: a.level }], colour: AMBER, extend: false, label: [`${a.direction} {}`, ...rest].join(" · ") }];
    });

  return {
    /** false: the dashboard still runs the program from before the conditions. */
    ready: menu?.conditions !== undefined,
    menu,
    lines,
    find: (id: string) => mine.find((a) => a.alert_id === id) ?? null,
    /** The alert on a sloping line, and a new one there; `log`: drawn on a log scale. */
    onLine: (id: string) => mine.find((a) => a.line?.id === id) ?? null,
    addOnLine: (d: Drawing, log: boolean) =>
      void write(() =>
        api.addAlert({ ticker: symbol, line: { id: d.id, points: d.points.map((p) => [p.time, p.price]), log }, last }),
      ).catch(failed),
    /** Ask again: a line was moved or deleted, and its alert went with it. */
    reload: () => {
      queue.current = queue.current.then(reload);
    },
    at: (level: number) => save({ id: newId(), tool: "alert", points: [{ time: "", price: level }], colour: AMBER, extend: false, label: "" }),
    save,
    remove,
    submit,
  };
}
