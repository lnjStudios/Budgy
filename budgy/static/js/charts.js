// Small SVG charts drawn by hand: columns, a line, a sparkline, a split bar and bar lists.
// Every chart has a hover readout and a text alternative nearby (a list or a legend).

import { el, svg, short, money, pct } from "./core.js";
import { showTip, hideTip } from "./ui.js";

function niceScale(max) {
  if (max <= 0) return { top: 100, step: 50 };
  const rough = max / 3;
  const pow = Math.pow(10, Math.floor(Math.log10(rough)));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * pow).find((s) => s >= rough);
  return { top: Math.ceil(max / step) * step, step };
}

function axis(root, { top, step, y, x0, x1, tick = short }) {
  for (let v = 0; v <= top + 1e-9; v += step) {
    root.append(svg("line", { class: v === 0 ? "base-line" : "grid-line", x1: x0, x2: x1, y1: y(v), y2: y(v) }));
    const t = svg("text", { class: "tick", x: x0 - 8, y: y(v) + 4, "text-anchor": "end" });
    t.textContent = tick(v * 100);
    root.append(t);
  }
}

// A bar with rounded top corners, from yb (bottom) up to yt.
function barPath(x0, x1, yb, yt, r) {
  return `M${x0},${yb} V${yt + r} Q${x0},${yt} ${x0 + r},${yt} H${x1 - r} Q${x1},${yt} ${x1},${yt + r} V${yb} Z`;
}

// Redraw a chart when its box changes width (it is drawn in real pixels).
function responsive(host, draw) {
  let width = 0;
  new ResizeObserver(() => {
    const w = Math.round(host.clientWidth);
    if (w && w !== width) { width = w; draw(w); }
  }).observe(host);
}

/* Columns, one per item.
   items: [{ label, paise, dot?: "on" | "off" | "future", mark?: true, target?: paise, cls?, parts?: [{ paise, color }] }]
   mark draws a small diamond in place of the dot (a fixed cost was paid that day).
   parts stacks the column from coloured pieces, bottom first; they add up to paise.
   item.picked marks its label with a pill. limit (paise) draws a dashed line across, labelled limitLabel.
   tip(item) -> nodes for the tooltip. tick formats the axis (it gets paise). */
export function columns(host, { items, tip, onPick, ariaLabel, height = 230, labelEvery, maxBar = 24, tick = short, limit = 0, limitLabel = "" }) {
  responsive(host, (W) => {
    const hasDots = items.some((d) => d.dot);
    const hasMarks = items.some((d) => d.mark);
    const m = { top: 10, right: 4, bottom: hasDots || hasMarks ? 42 : 26, left: 50 };
    const innerW = W - m.left - m.right;
    const innerH = height - m.top - m.bottom;
    const band = innerW / items.length;
    const barW = Math.max(3, Math.min(maxBar, band - 4));
    const max = Math.max(limit * 1.15, ...items.map((d) => Math.max(d.paise, d.target || 0))) / 100;
    const { top, step } = niceScale(max);
    const y = (r) => m.top + innerH - (r / top) * innerH;
    const every = labelEvery ?? (band < 22 ? 5 : band < 30 ? 2 : 1);

    const root = svg("svg", { viewBox: `0 0 ${W} ${height}`, role: "img", "aria-label": ariaLabel });
    axis(root, { top, step, y, x0: m.left, x1: W - m.right, tick });

    items.forEach((d, i) => {
      const cx = m.left + band * i + band / 2;
      const hit = svg("rect", { class: "hit", x: cx - band / 2, y: m.top, width: band, height: height - m.top, rx: 6 });
      const on = (e) => { hit.classList.add("active"); showTip(tip(d), e.clientX, e.clientY); };
      hit.addEventListener("pointerenter", on);
      hit.addEventListener("pointermove", on);
      hit.addEventListener("pointerleave", () => { hit.classList.remove("active"); hideTip(); });
      if (onPick) {
        hit.style.cursor = "pointer";
        hit.addEventListener("click", () => { hideTip(); onPick(d); });
      }
      root.append(hit);

      if (d.paise > 0) {
        const h = Math.max(2, (d.paise / 100 / top) * innerH);
        const x0 = cx - barW / 2, x1 = cx + barW / 2, yb = m.top + innerH;
        if (d.parts) {
          // Each piece sits on the one below; only the top piece gets the rounded corners.
          const shown = d.parts.filter((p) => p.paise > 0);
          let base = yb;
          shown.forEach((p, k) => {
            const ph = (p.paise / d.paise) * h;
            const piece = k === shown.length - 1
              ? svg("path", { class: "col", "pointer-events": "none", d: barPath(x0, x1, base, base - ph, Math.min(4, barW / 2, ph)) })
              : svg("rect", { class: "col", "pointer-events": "none", x: x0, y: base - ph, width: barW, height: ph });
            piece.style.fill = p.color;
            root.append(piece);
            base -= ph;
          });
        } else {
          root.append(svg("path", { class: `col ${d.cls || ""}`, "pointer-events": "none", d: barPath(x0, x1, yb, yb - h, Math.min(4, barW / 2, h)) }));
        }
      }
      if (d.target > 0) {
        const ty = y(d.target / 100);
        root.append(svg("line", { class: "target", "pointer-events": "none", x1: cx - barW / 2 - 5, x2: cx + barW / 2 + 5, y1: ty, y2: ty }));
      }
      if (d.dot && !d.mark) {
        root.append(svg("circle", {
          class: `dot-${d.dot}`, cx, cy: m.top + innerH + 13, r: d.dot === "future" ? 2 : 3.2, "pointer-events": "none",
        }));
      }
      if (d.mark) {
        const my = m.top + innerH + 13;
        root.append(svg("rect", { class: "mark", x: cx - 3, y: my - 3, width: 6, height: 6, rx: 1,
          transform: `rotate(45 ${cx} ${my})`, "pointer-events": "none" }));
      }
      // The picked column's label always shows, on a pill, so the pick is marked without covering the bars.
      if (d.picked) {
        const w = Math.max(20, d.label.length * 7 + 12);
        root.append(svg("rect", { class: "pick-pill", x: cx - w / 2, y: height - 19, width: w, height: 18, rx: 9, "pointer-events": "none" }));
      }
      if (d.picked || i === 0 || (i + 1) % every === 0) {
        const t = svg("text", { class: `tick ${d.picked ? "picked" : ""}`, x: cx, y: height - 6, "text-anchor": "middle", "pointer-events": "none" });
        t.textContent = d.label;
        root.append(t);
      }
    });
    if (limit > 0) {
      const ly = y(limit / 100);
      root.append(svg("line", { class: "limit", "pointer-events": "none", x1: m.left, x2: W - m.right, y1: ly, y2: ly }));
      if (limitLabel) {
        const t = svg("text", { class: "limit-label", x: W - m.right - 4, y: ly - 7, "text-anchor": "end", "pointer-events": "none" });
        t.textContent = limitLabel;
        root.append(t);
      }
    }
    host.replaceChildren(root);
  });
}

/* A line with a soft area under it, a crosshair and a readout.
   points: [{ label, paise, guide? }]   tip(point, previous) -> nodes
   paise may be null for points that have not happened yet. guide is an optional
   second value per point, drawn as a dotted line (a plan to compare against). faint
   points (the first ones only) draw their stretch of the line dimmed. */
export function line(host, { points, tip, ariaLabel, height = 220, bare = false }) {
  responsive(host, (W) => {
    const m = bare ? { top: 6, right: 6, bottom: 6, left: 6 } : { top: 12, right: 14, bottom: 26, left: 54 };
    const innerW = W - m.left - m.right;
    const innerH = height - m.top - m.bottom;
    const actual = points.map((p) => (p.paise == null ? null : p.paise / 100));
    const guide = points.map((p) => (p.guide == null ? null : p.guide / 100));
    const all = [...actual, ...guide].filter((v) => v != null);
    const hi = Math.max(...all), lo = Math.min(...all);
    // A line may start above zero: it shows change, not size. Pad so it never touches the edges.
    const pad = (hi - lo || Math.abs(hi) || 1) * 0.18;
    const { step } = niceScale((hi - lo + 2 * pad));
    const floor = bare ? lo - pad : Math.max(0, Math.floor((lo - pad) / step) * step);
    const top = bare ? hi + pad : Math.ceil((hi + pad) / step) * step;
    const n = points.length - 1;
    const x = (i) => m.left + (n === 0 ? innerW / 2 : (i / n) * innerW);
    const y = (r) => m.top + innerH - ((r - floor) / (top - floor)) * innerH;
    const pathOf = (values) => values
      .map((v, i) => (v == null ? null : [x(i), y(v)]))
      .filter(Boolean)
      .map(([px, py], i) => `${i ? "L" : "M"}${px.toFixed(1)},${py.toFixed(1)}`).join(" ");

    const root = svg("svg", { viewBox: `0 0 ${W} ${height}`, role: "img", "aria-label": ariaLabel });
    if (!bare) {
      for (let v = floor; v <= top + 1e-9; v += step) {
        root.append(svg("line", { class: "grid-line", x1: m.left, x2: W - m.right, y1: y(v), y2: y(v) }));
        const t = svg("text", { class: "tick", x: m.left - 8, y: y(v) + 4, "text-anchor": "end" });
        t.textContent = short(v * 100);
        root.append(t);
      }
      const every = Math.ceil(points.length / Math.max(2, Math.floor(innerW / 56)));
      points.forEach((p, i) => {
        if ((n - i) % every) return;
        const t = svg("text", { class: "tick", x: x(i), y: height - 6, "text-anchor": "middle" });
        t.textContent = p.label;
        root.append(t);
      });
    }

    const last = actual.reduce((found, v, i) => (v == null ? found : i), 0);
    const base = m.top + innerH;
    const first = actual.findIndex((v) => v != null);
    if (first >= 0) {
      root.append(svg("path", { class: "area", d: `${pathOf(actual)} L${x(last)},${base} L${x(first)},${base} Z` }));
    }
    if (guide.some((v) => v != null)) root.append(svg("path", { class: "guide", d: pathOf(guide) }));
    if (first >= 0) {
      const faintTo = points.reduce((found, p, i) => (p.faint && actual[i] != null ? i : found), -1);
      if (faintTo >= 0) root.append(svg("path", { class: "line faint", d: pathOf(actual.map((v, i) => (i <= faintTo + 1 ? v : null))) }));
      root.append(svg("path", { class: "line", d: pathOf(actual.map((v, i) => (i > faintTo ? v : null))) }));
      root.append(svg("circle", { class: "point", cx: x(last), cy: y(actual[last]), r: 4.5 }));
    }

    if (tip) {
      const cross = svg("line", { class: "cross", y1: m.top, y2: base, visibility: "hidden" });
      const dot = svg("circle", { class: "point", r: 4.5, visibility: "hidden" });
      const hit = svg("rect", { class: "hit", x: 0, y: 0, width: W, height });
      const move = (e) => {
        const box = root.getBoundingClientRect();
        const px = ((e.clientX - box.left) / box.width) * W;
        const i = Math.max(0, Math.min(n, Math.round(((px - m.left) / innerW) * n)));
        const at = actual[i] ?? guide[i];
        cross.setAttribute("x1", x(i)); cross.setAttribute("x2", x(i));
        dot.setAttribute("cx", x(i)); dot.setAttribute("cy", y(at));
        cross.setAttribute("visibility", "visible"); dot.setAttribute("visibility", "visible");
        showTip(tip(points[i], points[i - 1]), e.clientX, e.clientY);
      };
      hit.addEventListener("pointermove", move);
      hit.addEventListener("pointerdown", move);
      hit.addEventListener("pointerleave", () => {
        cross.setAttribute("visibility", "hidden"); dot.setAttribute("visibility", "hidden"); hideTip();
      });
      root.append(cross, dot, hit);
    }
    host.replaceChildren(root);
  });
}

/* One whole split into a few parts, with a legend that carries the numbers.
   parts: [{ label, paise, color }] (color is a CSS colour or variable) */
export function splitBar(parts, total) {
  const shown = parts.filter((p) => p.paise > 0);
  return el("div", { class: "split-wrap" },
    el("div", { class: "split", role: "img", "aria-label": shown.map((p) => `${p.label} ${pct(p.paise, total)}%`).join(", ") },
      shown.map((p) => {
        const seg = el("span", { title: `${p.label}: ${money(p.paise)}` });
        seg.style.flex = `${p.paise} 1 0`;
        seg.style.background = p.color;
        return seg;
      })),
    el("div", { class: "legend" }, parts.map((p) => {
      const sw = el("span", { class: "swatch" });
      sw.style.background = p.color;
      return el("div", { class: "legend-item" }, sw,
        el("span", { text: `${p.label} · ${pct(p.paise, total)}%` }),
        el("b", { text: money(p.paise) }));
    })));
}

/* A pie with a hole: one whole split into a few parts, the total in the middle.
   parts: [{ label, paise, color }] */
export function pie(parts, total, centre) {
  const R = 80, hole = 48, C = 90;
  const root = svg("svg", { viewBox: "0 0 180 180", role: "img",
    "aria-label": parts.map((p) => `${p.label} ${pct(p.paise, total)}%`).join(", ") });
  let angle = -Math.PI / 2;
  const at = (a, r) => `${(C + r * Math.cos(a)).toFixed(2)},${(C + r * Math.sin(a)).toFixed(2)}`;
  for (const p of parts.filter((x) => x.paise > 0)) {
    // A full circle cannot be drawn as one arc, so stop a hair short.
    const sweep = Math.min((p.paise / total) * 2 * Math.PI, 2 * Math.PI - 0.001);
    const end = angle + sweep, large = sweep > Math.PI ? 1 : 0;
    const slice = svg("path", { class: "slice", d:
      `M${at(angle, R)} A${R},${R} 0 ${large} 1 ${at(end, R)} L${at(end, hole)} A${hole},${hole} 0 ${large} 0 ${at(angle, hole)} Z` });
    slice.style.fill = p.color;
    const on = (e) => showTip([el("div", { class: "tt-title", text: p.label }),
      el("div", { class: "tt-total", text: `${money(p.paise)} · ${pct(p.paise, total)}%` })], e.clientX, e.clientY);
    slice.addEventListener("pointerenter", on);
    slice.addEventListener("pointermove", on);
    slice.addEventListener("pointerleave", hideTip);
    root.append(slice);
    angle = end;
  }
  const label = svg("text", { class: "pie-total", x: C, y: C + 6, "text-anchor": "middle" });
  label.textContent = centre;
  root.append(label);
  return el("div", { class: "pie" }, el("div", { class: "pie-plot" }, root),
    el("div", { class: "pie-legend" }, parts.map((p) => {
      const sw = el("span", { class: "swatch" });
      sw.style.background = p.color;
      return el("div", { class: "pie-row" }, sw, el("span", { class: "pie-name", text: p.label }),
        el("span", { class: "pie-num", text: short(p.paise) }), el("span", { class: "muted", text: `${pct(p.paise, total)}%` }));
    })));
}

/* Ranked horizontal bars. rows: [{ name, paise, count?, color? }] */
export function barList(rows, { total = 0, empty, share = true } = {}) {
  if (!rows.length) return el("p", { class: "empty", text: empty });
  const max = Math.max(...rows.map((r) => r.paise));
  return el("div", { class: "bar-list" }, rows.map((r) => {
    const fill = el("div", { class: "bar-fill" });
    fill.style.width = (r.paise / max) * 100 + "%";
    if (r.color) fill.style.background = r.color;
    const sw = r.color && el("span", { class: "swatch" });
    if (sw) sw.style.background = r.color;
    return el("div", { class: "bar-row", title: r.count ? `${r.count} ${r.count === 1 ? "entry" : "entries"}` : null },
      el("div", { class: "bar-name" }, sw, el("span", { text: r.name })),
      el("div", { class: "bar-track" }, fill),
      el("div", { class: "bar-value", text: money(r.paise) },
        share && total ? el("span", { class: "bar-share", text: pct(r.paise, total) + "%" }) : null));
  }));
}

/* How much of a limit is used. mark (0..1) draws a "you should be here" tick. */
export function meter(used, limit, mark) {
  const ratio = limit > 0 ? used / limit : used > 0 ? 1 : 0;
  const fill = el("div", { class: `meter-fill ${ratio > 1 ? "over" : ""}` });
  fill.style.width = `calc(${Math.min(1, ratio) * 100}% - 6px)`;
  const node = el("div", {
    class: "meter", role: "meter", "aria-valuemin": 0, "aria-valuemax": 100,
    "aria-valuenow": Math.round(Math.min(1, ratio) * 100), "aria-label": `${Math.round(ratio * 100)}% used`,
  }, fill);
  if (mark != null && mark > 0 && mark < 1) {
    const tick = el("div", { class: "meter-mark", title: "Even pace for today" });
    tick.style.left = `${mark * 100}%`;
    node.append(tick);
  }
  return node;
}
