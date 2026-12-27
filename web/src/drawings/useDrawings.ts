// A stock's drawings: shown at once, saved behind, one write after the other. Undo puts back what
// the last changes on this stock replaced.
import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../api";
import type { Drawing } from "./model";

type Step = { id: string; before: Drawing | null };

export function useDrawings(symbol: string, onError: (e: Error) => void, last: number | null = null) {
  const price = useRef(last);
  price.current = last;
  const [state, setState] = useState<{ symbol: string; list: Drawing[] }>({ symbol: "", list: [] });
  const [steps, setSteps] = useState<Step[]>([]);
  const [version, setVersion] = useState(0); // goes up when a change is stored
  const queue = useRef<Promise<unknown>>(Promise.resolve());
  const here = useRef(symbol);
  here.current = symbol;
  const fail = useRef(onError);
  fail.current = onError;
  const list = state.symbol === symbol ? state.list : [];

  const reload = useCallback(() => {
    if (!symbol) return Promise.resolve();
    return api.drawings(symbol).then(
      (l) => {
        if (here.current === symbol) setState({ symbol, list: l });
      },
      (e: Error) => {
        if (here.current === symbol) fail.current(e);
      },
    );
  }, [symbol]);
  useEffect(() => {
    setSteps([]);
    // After what is still being saved, so the answer has it
    queue.current = queue.current.then(reload);
  }, [reload]);

  /** Put `after` in the place of drawing `id` (null: take it away). */
  const write = (id: string, after: Drawing | null) => {
    const now = price.current; // this stock's, also when another is open by the time it is sent
    setState((s) => {
      if (s.symbol !== symbol) return s;
      const known = s.list.some((d) => d.id === id);
      if (!after) return { symbol, list: s.list.filter((d) => d.id !== id) };
      return { symbol, list: known ? s.list.map((d) => (d.id === id ? after : d)) : [...s.list, after] };
    });
    queue.current = queue.current
      .then((): Promise<unknown> => (after ? api.saveDrawing(symbol, after, now) : api.removeMark(symbol, id)))
      .then(
        () => setVersion((v) => v + 1),
        (e: Error) => {
          fail.current(e);
          return reload(); // show what is stored
        },
      );
  };
  const change = (id: string, after: Drawing | null) => {
    setSteps((s) => [...s.slice(-49), { id, before: list.find((d) => d.id === id) ?? null }]);
    write(id, after);
  };
  const undo = () => {
    const step = steps[steps.length - 1];
    if (!step) return;
    setSteps(steps.slice(0, -1));
    write(step.id, step.before);
  };
  return {
    list,
    loaded: state.symbol === symbol && symbol !== "",
    version,
    reload,
    save: (d: Drawing) => change(d.id, d),
    remove: (d: Drawing) => change(d.id, null),
    undo: steps.length ? undo : null,
  };
}
