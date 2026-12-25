// The phone's bottom bar: Lists, Alerts, Today, Chart, Screener and More. More is a sheet with every
// other page: the Journal's and the Lab's tabs. Safe-area padding at the bottom (styles.css).
import { Fragment, useEffect, useState } from "react";
import { chartHref, useActive } from "./active";
import { ALERTS_HREF, hrefFor, PHONE_TABS, PLACES, type Place, TABS } from "../routes";
import { Icon } from "../ui/Icon";

const MORE: Place[] = PLACES.map((p) => p.id).filter((id) => !PHONE_TABS.includes(id));

export function MobileNav({ place, alerts }: { place: Place; alerts: boolean }) {
  const [more, setMore] = useState(false);
  const active = useActive();
  useEffect(() => setMore(false), [place, alerts]);
  useEffect(() => {
    if (!more) return;
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && setMore(false);
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [more]);
  return (
    <>
      <nav className="tabbar" aria-label="Places (phone)">
        {PHONE_TABS.map((id) => {
          const p = PLACES.find((x) => x.id === id)!;
          return (
            <Fragment key={id}>
              <a href={id === "chart" ? chartHref(active) : hrefFor(id)} aria-current={id === place && !alerts ? "page" : undefined}>
                <Icon name={p.icon} size={22} />
                {p.short ?? p.label}
              </a>
              {id === "watchlists" && (
                <a href={ALERTS_HREF} aria-current={alerts ? "page" : undefined}>
                  <Icon name="bell" size={22} />
                  Alerts
                </a>
              )}
            </Fragment>
          );
        })}
        <button
          className={`more-btn${MORE.includes(place) ? " current" : ""}`}
          aria-expanded={more}
          aria-haspopup="dialog"
          onClick={() => setMore((m) => !m)}
        >
          <Icon name="more" size={22} />
          More
        </button>
      </nav>
      {more && (
        <div
          className="more-back"
          onMouseDown={(e) => {
            if (e.target === e.currentTarget) setMore(false);
          }}
        >
          <div className="more-sheet" role="dialog" aria-label="More pages">
            {MORE.map((id) => {
              const p = PLACES.find((x) => x.id === id)!;
              return (
                <section key={id}>
                  <div className="section-label">
                    <a href={hrefFor(id)} onClick={() => setMore(false)}>
                      {p.label}
                    </a>
                  </div>
                  <ul>
                    {TABS[id].length === 0 && (
                      <li>
                        <a href={hrefFor(id)} onClick={() => setMore(false)}>
                          {p.question}
                        </a>
                      </li>
                    )}
                    {TABS[id].map(([tab, text]) => (
                      <li key={tab}>
                        <a href={hrefFor(id, tab)} onClick={() => setMore(false)}>
                          {text}
                        </a>
                      </li>
                    ))}
                  </ul>
                </section>
              );
            })}
          </div>
        </div>
      )}
    </>
  );
}
