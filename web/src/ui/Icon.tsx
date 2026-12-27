// Inline stroke icons (no emoji as icons, no icon font): 24-unit paths drawn with the current
// text colour, so an icon takes the colour of the text next to it.
import type { ReactNode } from "react";

const PATHS: Record<string, ReactNode> = {
  search: (
    <>
      <circle cx="11" cy="11" r="7" />
      <path d="M20 20l-3.6-3.6" />
    </>
  ),
  gear: (
    <>
      <circle cx="12" cy="12" r="3" />
      <path d="M12 2.5v3M12 18.5v3M2.5 12h3M18.5 12h3M5.3 5.3l2.1 2.1M16.6 16.6l2.1 2.1M5.3 18.7l2.1-2.1M16.6 7.4l2.1-2.1" />
      <circle cx="12" cy="12" r="6.5" />
    </>
  ),
  star: <path d="M12 3.5l2.6 5.4 5.9.8-4.3 4.1 1 5.8L12 16.8l-5.2 2.8 1-5.8-4.3-4.1 5.9-.8z" />,
  note: (
    <>
      <path d="M4 20h4L19 9l-4-4L4 16z" />
      <path d="M13.5 6.5l4 4" />
    </>
  ),
  copy: (
    <>
      <rect x="9" y="9" width="11" height="11" rx="2" />
      <path d="M5 15V6a2 2 0 0 1 2-2h8" />
    </>
  ),
  left: <path d="M15 18l-6-6 6-6" />,
  right: <path d="M9 18l6-6-6-6" />,
  down: <path d="M6 9l6 6 6-6" />,
  replay: <path d="M11 6l-6 6 6 6zM19 6l-6 6 6 6z" />,
  play: <path d="M8 5l11 7-11 7z" />,
  pause: <path d="M8 5v14M16 5v14" />,
  back: <path d="M19 12H5M11 6l-6 6 6 6" />,
  x: <path d="M6 6l12 12M18 6L6 18" />,
  plus: <path d="M12 5v14M5 12h14" />,
  check: <path d="M5 12.5l4.5 4.5L19 7.5" />,
  grid: (
    <>
      <rect x="4" y="4" width="7" height="7" rx="1.5" />
      <rect x="13" y="4" width="7" height="7" rx="1.5" />
      <rect x="4" y="13" width="7" height="7" rx="1.5" />
      <rect x="13" y="13" width="7" height="7" rx="1.5" />
    </>
  ),
  table: <path d="M4 6h16M4 12h16M4 18h16" />,
  bell: (
    <>
      <path d="M6 16v-5a6 6 0 0 1 12 0v5l1.5 2h-15z" />
      <path d="M10 20.5a2 2 0 0 0 4 0" />
    </>
  ),
  external: (
    <>
      <path d="M14 4h6v6M20 4l-9 9" />
      <path d="M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5" />
    </>
  ),
  alert: (
    <>
      <path d="M12 4l9 16H3z" />
      <path d="M12 10v4M12 17.2v.3" />
    </>
  ),
  sliders: (
    <>
      <path d="M4 7h9M17 7h3M4 17h3M11 17h9" />
      <circle cx="15" cy="7" r="2" />
      <circle cx="9" cy="17" r="2" />
    </>
  ),
  camera: (
    <>
      <path d="M4 8h3.5L9 5.5h6L16.5 8H20v11H4z" />
      <circle cx="12" cy="13" r="3.3" />
    </>
  ),
  refresh: (
    <>
      <path d="M20 11a8 8 0 0 0-14.3-4.9L4 8" />
      <path d="M4 4v4h4" />
      <path d="M4 13a8 8 0 0 0 14.3 4.9L20 16" />
      <path d="M20 20v-4h-4" />
    </>
  ),
  upload: <path d="M12 16V4M7 9l5-5 5 5M5 20h14" />,
  today: (
    <>
      <rect x="4" y="5" width="16" height="15" rx="2" />
      <path d="M4 10h16M9 3v4M15 3v4" />
    </>
  ),
  stocks: (
    <>
      <rect x="5" y="8" width="4" height="8" rx="1" />
      <path d="M7 4v4M7 16v4" />
      <rect x="15" y="6" width="4" height="9" rx="1" />
      <path d="M17 3v3M17 15v5" />
    </>
  ),
  market: <path d="M3 12h4l3-7 4 14 3-7h4" />,
  journal: (
    <>
      <path d="M5 4h11a3 3 0 0 1 3 3v13H8a3 3 0 0 1-3-3z" />
      <path d="M5 17a3 3 0 0 1 3-3h11" />
    </>
  ),
  lab: (
    <>
      <path d="M9 3h6M10 3v6l-5.4 9.6A1 1 0 0 0 5.5 20h13a1 1 0 0 0 .9-1.4L14 9V3" />
      <path d="M7.5 15h9" />
    </>
  ),
  chart: (
    <>
      <path d="M7 4v16M17 6v13" />
      <rect x="5" y="8" width="4" height="7" rx="0.5" />
      <rect x="15" y="10" width="4" height="6" rx="0.5" />
    </>
  ),
  pan: <path d="M12 3v18M3 12h18M12 3l-3 3M12 3l3 3M12 21l-3-3M12 21l3-3M3 12l3-3M3 12l3 3M21 12l-3-3M21 12l-3 3" />,
  line: (
    <>
      <path d="M6.2 16.9L17.8 7.1" />
      <circle cx="5" cy="18" r="1.6" />
      <circle cx="19" cy="6" r="1.6" />
    </>
  ),
  ray: (
    <>
      <path d="M6.2 17L21 5" />
      <circle cx="5" cy="18" r="1.6" />
      <circle cx="13" cy="11.5" r="1.6" />
    </>
  ),
  hline: (
    <>
      <path d="M2.5 12h7.4M14.1 12h7.4" />
      <circle cx="12" cy="12" r="2" />
    </>
  ),
  hray: (
    <>
      <path d="M7 12h14.5" />
      <circle cx="5" cy="12" r="2" />
    </>
  ),
  vline: (
    <>
      <path d="M12 2.5v7.4M12 14.1v7.4" />
      <circle cx="12" cy="12" r="2" />
    </>
  ),
  channel: <path d="M3 14L17 4M7 20L21 10M5 17l1.6-1.1M9.5 13.8l2-1.4M14.5 10.2l2-1.4" />,
  rect: (
    <>
      <path d="M6.6 6H19v10.4M17.4 18H5V7.6" />
      <circle cx="5" cy="6" r="1.6" />
      <circle cx="19" cy="18" r="1.6" />
    </>
  ),
  fib: <path d="M3 5h18M3 10h18M3 14h18M3 19h18M6 19L18 5" />,
  position: (
    <>
      <path d="M4 4h16v9H4zM4 13h16v6H4z" />
      <path d="M9 10l3-3 3 3" />
    </>
  ),
  measure: (
    <>
      <path d="M3 16L16 3l5 5L8 21z" />
      <path d="M7 12l2 2M10 9l3 3M13 6l2 2" />
    </>
  ),
  magnet: (
    <>
      <path d="M6 4v8a6 6 0 0 0 12 0V4h-4v8a2 2 0 0 1-4 0V4z" />
      <path d="M6 8h4M14 8h4" />
    </>
  ),
  undo: <path d="M8 5L4 9l4 4M4 9h10a6 6 0 0 1 0 12h-3" />,
  trash: <path d="M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13M10 11v5M14 11v5" />,
  more: (
    <>
      <circle cx="5" cy="12" r="1.4" />
      <circle cx="12" cy="12" r="1.4" />
      <circle cx="19" cy="12" r="1.4" />
    </>
  ),
  up: <path d="M6 15l6-6 6 6" />,
  comment: <path d="M4 5h16v11H11l-5 4v-4H4z" />,
  split: <path d="M3 5h18v14H3zM12 5v14" />,
  panel: <path d="M3 5h18v14H3zM15 5v14" />,
  moon: <path d="M20 14.5A8 8 0 0 1 9.5 4a8 8 0 1 0 10.5 10.5z" />,
};

export type IconName = keyof typeof PATHS;

export function Icon({
  name,
  size = 18,
  filled = false,
  label,
}: {
  name: string;
  size?: number;
  filled?: boolean;
  label?: string;
}) {
  return (
    <svg
      className="icon"
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill={filled ? "currentColor" : "none"}
      stroke="currentColor"
      strokeWidth={1.75}
      strokeLinecap="round"
      strokeLinejoin="round"
      role={label ? "img" : undefined}
      aria-label={label}
      aria-hidden={label ? undefined : true}
    >
      {PATHS[name] ?? null}
    </svg>
  );
}
