// Comments on the chart (Emil, 23 Dec 2026): click a bar with the comment tool and type; it is
// saved by itself as a note on the stock, so it is in the Notes tab and the Journal too. The
// chart draws them (DrawChart); this file loads them and has the box they are written in.
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, type Candle, type ChartNotes } from "../../api";
import type { ChartComment, Point } from "../../components/DrawChart";
import { SaveLabel, useAutosave } from "../../notebook/autosave";
import { Icon } from "../../ui/Icon";

/** The bar a day belongs to: the last one that starts on or before it (a weekend, a weekly bar). */
export function barOf(candles: Pick<Candle, "time">[], day: string): string | null {
  let found: string | null = null;
  const until = (candles[0]?.time.length ?? 0) > 10 ? `${day.slice(0, 10)}T09:30` : day; // minute bars: the day's open
  for (const c of candles) {
    if (c.time > until) break;
    found = c.time;
  }
  return found;
}

export function useComments(symbol: string, candles: Candle[] | undefined) {
  const [state, setState] = useState<{ symbol: string; notes: ChartNotes["notes"] }>({ symbol: "", notes: [] });
  const [version, setVersion] = useState(0);
  const reload = useCallback(() => setVersion((v) => v + 1), []);
  useEffect(() => {
    if (!symbol) return;
    let live = true;
    api.chartNotes(symbol).then(
      (n) => live && setState({ symbol, notes: n.notes }),
      () => live && setState({ symbol, notes: [] }),
    );
    return () => {
      live = false;
    };
  }, [symbol, version]);
  const comments = useMemo(() => {
    if (state.symbol !== symbol || !candles) return [];
    const out: ChartComment[] = [];
    for (const n of state.notes) {
      const time = barOf(candles, n.note_date);
      if (time) out.push({ id: n.note_id, time, price: n.price ?? null, text: n.text });
    }
    return out;
  }, [state, symbol, candles]);
  const dayOf = useCallback((id: string) => state.notes.find((n) => n.note_id === id)?.note_date, [state]);
  return { comments, dayOf, reload };
}

export interface OpenComment {
  key: string; // a new box for each comment opened
  id: string | null; // null: not saved yet
  day: string;
  at: Point;
  text: string;
}

/** The box: what you type is saved after a short pause, and at once when the box closes. */
export function CommentBox({
  symbol,
  open,
  onSaved,
  onClose,
  onRemoved,
}: {
  symbol: string;
  open: OpenComment;
  onSaved: (id: string) => void;
  onClose: () => void;
  onRemoved: () => void;
}) {
  const id = useRef(open.id);
  const [text, setText] = useState(open.text);
  const [saved, setSaved] = useState(open.id !== null);
  const [failed, setFailed] = useState<string | null>(null);
  const auto = useAutosave<string>(async (t) => {
    if (!t.trim()) return;
    if (id.current) await api.editChartNote(symbol, id.current, t, open.day);
    else {
      id.current = (await api.addChartNote(symbol, t, open.day, open.at.price)).note_id;
      setSaved(true);
    }
    onSaved(id.current);
  });
  const remove = async () => {
    if (!window.confirm("Delete this comment? It goes from your notes too.")) return;
    try {
      await api.removeChartNote(symbol, id.current!);
      onRemoved();
    } catch (e) {
      setFailed((e as Error).message);
    }
  };
  return (
    <div
      role="dialog"
      aria-label={`Comment on ${symbol}, ${open.day}`}
      onKeyDown={(e) => {
        if (e.key !== "Escape") return;
        e.stopPropagation();
        onClose();
      }}
    >
      <div className="comment-head">
        <span className="muted num">{open.day}</span>
        <SaveLabel status={auto.status} error={auto.error} />
        <span className="grow" />
        {saved && (
          <button type="button" className="ghost icon-btn" aria-label="Delete this comment" title="Delete" onClick={remove}>
            <Icon name="erase" size={14} />
          </button>
        )}
        <button type="button" className="ghost icon-btn" aria-label="Close the comment" title="Close" onClick={onClose}>
          <Icon name="x" size={14} />
        </button>
      </div>
      <textarea
        aria-label="Comment"
        autoFocus
        rows={4}
        placeholder="Write a comment. It is saved to your notes."
        value={text}
        onChange={(e) => {
          setText(e.target.value);
          auto.push(e.target.value);
        }}
      />
      {failed && <p className="error">Not deleted: {failed}</p>}
    </div>
  );
}
