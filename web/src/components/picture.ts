// The chart as a picture (27 Dec 2026): the library's own canvas, with what lies over it (drawings,
// comments, the lines' names, the E and N marks) drawn on at the same places, under a title.
import { T } from "./chartTheme";

const OVER = ".pane-axis, .line-names li, .pane-name > span, .pane-name > b, .earn, .comment:not(.small)";
const HEAD = 32;
const TEXT_STYLE = ["font-size", "font-weight", "paint-order", "stroke", "stroke-width", "stroke-linejoin", "font-variant-numeric"];

async function drawingsOf(root: HTMLElement): Promise<HTMLImageElement | null> {
  const svg = root.querySelector<SVGSVGElement>("svg.drawings");
  if (!svg || !svg.querySelector("g")) return null;
  const copy = svg.cloneNode(true) as SVGSVGElement;
  copy.setAttribute("xmlns", "http://www.w3.org/2000/svg");
  const from = svg.querySelectorAll("text");
  copy.querySelectorAll("text").forEach((el, i) => {
    const look = getComputedStyle(from[i]);
    el.setAttribute("style", `font-family: system-ui, sans-serif; ${TEXT_STYLE.map((k) => `${k}: ${look.getPropertyValue(k)}`).join("; ")}`);
  });
  copy.querySelectorAll(".handle").forEach((el) => el.remove());
  const img = new Image();
  img.src = `data:image/svg+xml;charset=utf-8,${encodeURIComponent(new XMLSerializer().serializeToString(copy))}`;
  await img.decode();
  return img;
}

/** One piece of the page over the chart: its background, its frame and its text. */
function piece(c: CanvasRenderingContext2D, el: HTMLElement, x0: number, y0: number) {
  const look = getComputedStyle(el);
  const r = el.getBoundingClientRect();
  if (look.visibility === "hidden" || !r.width) return;
  const [x, y] = [r.left - x0, r.top - y0];
  const text = (el.textContent ?? "").trim();
  if (el.matches(".earn, .comment, .pane-axis")) {
    c.beginPath();
    c.roundRect(x, y, r.width, r.height, Math.min(parseFloat(look.borderTopLeftRadius) || 0, r.height / 2));
    c.fillStyle = look.backgroundColor;
    c.fill();
    if (parseFloat(look.borderTopWidth) > 0) {
      c.strokeStyle = look.borderTopColor;
      c.lineWidth = 1;
      c.stroke();
    }
  }
  if (!text) return;
  c.save();
  c.beginPath();
  c.rect(x, y, r.width, r.height);
  c.clip();
  c.fillStyle = look.color;
  c.font = `${look.fontWeight} ${look.fontSize} ${look.fontFamily}`;
  c.textBaseline = "middle";
  const middle = el.matches(".earn");
  c.textAlign = middle ? "center" : "left";
  c.fillText(text, middle ? x + r.width / 2 : x + (el.matches(".comment") ? 6 : 0), y + r.height / 2);
  c.restore();
}

/** A PNG, without the "data:" in front. `root` has the chart and everything over it. */
export async function pictureOf(root: HTMLElement, chart: HTMLCanvasElement, title: string): Promise<string> {
  const box = root.getBoundingClientRect();
  const drawings = await drawingsOf(root);
  const scale = chart.width / box.width || 1;
  const out = document.createElement("canvas");
  out.width = chart.width;
  out.height = chart.height + Math.round(HEAD * scale);
  const c = out.getContext("2d");
  if (!c) throw new Error("this browser can't draw the picture");
  c.scale(scale, scale);
  c.fillStyle = T.bg;
  c.fillRect(0, 0, out.width, out.height);
  c.fillStyle = "#e6eaf0";
  c.font = '600 14px "Inter Variable", Inter, system-ui, sans-serif';
  c.textBaseline = "middle";
  c.fillText(title, 8, HEAD / 2);
  c.translate(0, HEAD);
  c.drawImage(chart, 0, 0, chart.width / scale, chart.height / scale);
  if (drawings) c.drawImage(drawings, 0, 0);
  for (const el of root.querySelectorAll<HTMLElement>(OVER)) piece(c, el, box.left, box.top);
  return out.toDataURL("image/png").split(",")[1];
}
