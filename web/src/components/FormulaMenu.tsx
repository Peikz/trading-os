// Your own formula in TC2000's notation (trading_os/formulas.py): a button with a box to write it
// in. The formula is checked while you type, in plain words; examples can be clicked in. Used by
// the Screener (filter, column) and the Chart (dots where it was true).
import { type ReactNode, useEffect, useId, useState } from "react";
import { api, type FormulaCheck, type FormulaHelp } from "../api";
import { usePopover } from "../ui/kit";

let helpOnce: Promise<FormulaHelp> | null = null;
const loadHelp = () => (helpOnce ??= api.formulaHelp().catch((e: Error) => {
  helpOnce = null;
  throw e;
}));

export interface FormulaAction {
  label: string;
  /** What it does; the popover closes after it. */
  run: (text: string, name: string) => void;
  /** Only for a yes/no formula (a filter, dots on the chart). */
  yesNo?: boolean;
}

export function FormulaMenu({
  button,
  className = "fbtn",
  title,
  dialog,
  initial = "",
  initialName = "",
  named = false,
  actions,
  suggestions = [],
  hint = "TC2000 notation. Daily bars, up to the last close.",
  numberHint = "Gives a number: add it as a column.",
  children,
}: {
  button: ReactNode;
  className?: string;
  title?: string;
  dialog: string;
  initial?: string;
  initialName?: string;
  /** Ask for a name too (a column's heading). */
  named?: boolean;
  actions: FormulaAction[];
  suggestions?: { name: string; text: string }[];
  /** The line under an empty box: which bars it reads. */
  hint?: string;
  /** What a formula that gives a number is good for here. */
  numberHint?: string;
  children?: ReactNode;
}) {
  const { open, setOpen, ref } = usePopover();
  return (
    <div className="popover-wrap" ref={ref}>
      <button type="button" className={className} title={title} aria-expanded={open} onClick={() => setOpen(!open)}>
        {button}
      </button>
      {open && (
        <div className="popover left formula-form" role="dialog" aria-label={dialog}>
          <Editor {...{ initial, initialName, named, actions, suggestions, hint, numberHint }} onDone={() => setOpen(false)} />
          {children}
        </div>
      )}
    </div>
  );
}

function Editor({
  initial,
  initialName,
  named,
  actions,
  suggestions,
  hint,
  numberHint,
  onDone,
}: {
  initial: string;
  initialName: string;
  named: boolean;
  actions: FormulaAction[];
  suggestions: { name: string; text: string }[];
  hint: string;
  numberHint: string;
  onDone: () => void;
}) {
  const id = useId();
  const [text, setText] = useState(initial);
  const [name, setName] = useState(initialName);
  const [check, setCheck] = useState<(FormulaCheck & { text: string }) | null>(null);
  const [help, setHelp] = useState<FormulaHelp | null>(null);
  const [failed, setFailed] = useState<string | null>(null);
  useEffect(() => {
    let live = true;
    loadHelp().then((h) => live && setHelp(h), () => {});
    return () => {
      live = false;
    };
  }, []);
  useEffect(() => {
    if (!text.trim()) return setCheck(null);
    let live = true;
    const timer = setTimeout(() => {
      api.checkFormula(text).then(
        (c) => {
          if (!live) return;
          setCheck({ ...c, text });
          setFailed(null);
        },
        (e: Error) => live && setFailed(e.message),
      );
    }, 250);
    return () => {
      live = false;
      clearTimeout(timer);
    };
  }, [text]);

  const current = check !== null && check.text === text;
  const ok = current && check.ok;
  const onlyYesNo = actions.every((a) => a.yesNo);
  const number = ok && !check.yes_no;
  const wrong = current && !check.ok;
  const state = failed
    ? `Couldn't check it: ${failed}`
    : wrong
      ? check.message
      : number
        ? onlyYesNo
          ? "This gives a number. Compare it with something, such as > 5."
          : numberHint
        : ok
          ? "Gives yes or no."
          : text.trim()
            ? "Checking…"
            : hint;
  const allowed = (a: FormulaAction) => ok && (!a.yesNo || check.yes_no);
  const go = (a: FormulaAction) => {
    a.run(text.trim(), name.trim());
    onDone();
  };
  const first = actions.find(allowed);
  const picks = [...suggestions, ...(help?.examples ?? []).filter((e) => !onlyYesNo || e.yes_no)];
  return (
    <>
      <label htmlFor={`${id}-text`}>Formula</label>
      <textarea
        id={`${id}-text`}
        className="mono"
        rows={3}
        autoFocus
        spellCheck={false}
        autoCapitalize="off"
        placeholder="C > AVGC50 AND V > 2 * AVGV50"
        value={text}
        aria-invalid={wrong || undefined}
        aria-describedby={`${id}-state`}
        onChange={(e) => setText(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Enter" && (e.ctrlKey || e.metaKey) && first) go(first);
        }}
      />
      <p id={`${id}-state`} className={wrong || failed ? "error" : "muted"} role="status">
        {state}
      </p>
      {named && (
        <>
          <label htmlFor={`${id}-name`}>Column name</label>
          <input id={`${id}-name`} value={name} maxLength={60} placeholder="The formula itself" onChange={(e) => setName(e.target.value)} />
        </>
      )}
      <div className="row">
        {actions.map((a) => (
          <button key={a.label} type="button" className={a === (first ?? actions[0]) ? "primary" : ""} disabled={!allowed(a)} onClick={() => go(a)}>
            {a.label}
          </button>
        ))}
      </div>
      {picks.length > 0 && (
        <details open={!initial}>
          <summary>Examples</summary>
          <ul className="formula-examples">
            {picks.map((e) => (
              <li key={e.name}>
                <button
                  type="button"
                  onClick={() => {
                    setText(e.text);
                    if (named && !name) setName(e.name);
                  }}
                >
                  <span>{e.name}</span>
                  <code>{e.text}</code>
                </button>
              </li>
            ))}
          </ul>
        </details>
      )}
      {help && (
        <details>
          <summary>What you can write</summary>
          <dl className="formula-words">
            {help.words.map(([code, meaning]) => (
              <div key={code}>
                <dt>
                  <code>{code}</code>
                </dt>
                <dd>{meaning}</dd>
              </div>
            ))}
          </dl>
        </details>
      )}
    </>
  );
}
