import { h } from "./dom.js";
import { count, dayMonth, million } from "./format.js";

const tooltip = document.querySelector(".tooltip");

export function hint(el, text) {
  const show = (x, y) => {
    tooltip.textContent = typeof text === "function" ? text() : text;
    tooltip.hidden = false;
    const box = tooltip.getBoundingClientRect();
    tooltip.style.left = `${Math.max(8, Math.min(x + 14, innerWidth - box.width - 8))}px`;
    tooltip.style.top = `${y - box.height - 12 > 8 ? y - box.height - 12 : y + 18}px`;
  };
  el.addEventListener("pointermove", (e) => show(e.clientX, e.clientY));
  el.addEventListener("pointerleave", hideTooltip);
  el.addEventListener("focus", () => {
    if (!el.matches(":focus-visible")) return;
    const box = el.getBoundingClientRect();
    show(box.left + box.width / 2, box.top);
  });
  el.addEventListener("blur", hideTooltip);
  return el;
}

export function hideTooltip() { tooltip.hidden = true; }
addEventListener("scroll", hideTooltip, { passive: true });

export function table(columns, rows) {
  const isNumber = (value) => value == null || typeof value === "number" || /^[\d.,]+%$/.test(value);
  const numeric = columns.map((_, i) => rows.length > 0 && rows.every((r) => isNumber(r[i])));
  const cell = (value) => (value == null ? "–" : typeof value === "number" ? new Intl.NumberFormat("vi-VN").format(value) : value);
  return h("div", { class: "scroll-x", tabindex: 0, role: "group", "aria-label": `Bảng: ${columns.join(", ")}` }, h("table", {},
    h("thead", {}, h("tr", {}, columns.map((c, i) => h("th", { scope: "col", class: numeric[i] && "number" }, c)))),
    h("tbody", {}, rows.map((row) => h("tr", {}, row.map((v, i) => h("td", { class: numeric[i] && "number" }, cell(v))))))));
}

// Khung biểu đồ. Có data thì thêm nút chuyển sang bảng số liệu (đọc được bằng trình đọc màn hình)
export function panel({ title, note, chart, data, wide }) {
  let button = null;
  if (data) {
    const view = h("div", { hidden: true }, table(data.columns, data.rows));
    const chartBox = h("div", {}, chart);
    button = h("button", {
      class: "plain-button", type: "button", "aria-label": `Xem bảng: ${title}`,
      onclick: () => {
        view.hidden = !view.hidden;
        chartBox.hidden = !view.hidden;
        button.textContent = view.hidden ? "Xem bảng" : "Xem biểu đồ";
        button.setAttribute("aria-label", `${button.textContent}: ${title}`);
      },
    }, "Xem bảng");
    chart = [chartBox, view];
  }
  return h("section", { class: `panel${wide ? " wide" : ""}` },
    h("div", { class: "panel-head" }, h("div", {}, h("h2", {}, title), note && h("p", {}, note)), button), chart);
}

// items: [{name, value, label?, href?, tip?}]
export function bars(items, { max = Math.max(...items.map((i) => i.value)) } = {}) {
  return h("div", { class: "bars" }, items.map((item) => {
    const row = h(item.href ? "a" : "div", { class: "bar-row", href: item.href },
      h("span", { class: "bar-name" }, item.name),
      h("span", { class: "bar-track" }, h("div", { class: "bar-fill", style: { width: `${(item.value / max) * 100}%` } })),
      h("span", { class: "bar-value" }, item.label ?? count(item.value)));
    return item.tip ? hint(row, item.tip) : row;
  }));
}

const TICK = 10; // triệu

// Thước lương: mọi hàng chung một trục, nên so sánh được bằng mắt. rows: [{name, note, p25, median, p75, samples, compare?}]
export function salaryRuler(rows) {
  const top = Math.max(...rows.map((r) => (r.p75 ?? 0) / 1e6), 40);
  const max = Math.ceil((top + 2) / TICK) * TICK;
  const step = max > 60 ? TICK * 2 : TICK;
  const end = Math.ceil(max / step) * step;
  const at = (vnd) => `${(vnd / 1e6 / end) * 100}%`;
  const ticks = Array.from({ length: end / step + 1 }, (_, i) => i * step);

  const lines = rows.map((r) => {
    const known = r.median != null;
    const track = h("div", { class: "ruler-track", style: { "--tick": `${(step / end) * 100}%` } }, known
      ? [h("div", { class: "ruler-band", style: { left: at(r.p25), width: at(r.p75 - r.p25) } }),
        h("div", { class: "ruler-median", style: { left: at(r.median) } })]
      : h("span", { class: "ruler-missing" }, r.samples ? `Mới có ${r.samples} tin ghi lương, chưa đủ để tính` : "Không có tin nào ghi lương"));
    const row = h("div", { class: `ruler-row${r.compare ? " compare" : ""}` },
      h("div", { class: "ruler-name" }, h("strong", {}, r.name), h("span", {}, r.note)),
      track,
      h("div", { class: "ruler-value" }, known && h("strong", {}, `${million(r.median)} triệu`),
        known && h("span", {}, `${count(r.samples)} tin có lương`)));
    return known ? hint(row, `${r.name}\nMột nửa số tin trả từ ${million(r.p25)} đến ${million(r.p75)} triệu\nTrung vị ${million(r.median)} triệu, từ ${count(r.samples)} tin có ghi lương`) : row;
  });
  return h("div", {},
    h("div", { class: "ruler" }, lines,
      h("div", { class: "ruler-row axis" }, h("div", { class: "ruler-name" }),
        h("div", { class: "ruler-axis", "aria-hidden": "true" }, ticks.map((t) => h("span", { style: { left: `${(t / end) * 100}%` } }, t))),
        h("div", { class: "ruler-value" }))),
    h("div", { class: "ruler-key" },
      h("span", {}, h("i", { class: "key-band" }), "Khoảng lương của một nửa số tin ở giữa"),
      h("span", {}, h("i", { class: "key-dot" }), "Trung vị: nửa số tin trả cao hơn, nửa trả thấp hơn")));
}

function niceMax(value) {
  const unit = 10 ** Math.floor(Math.log10(Math.max(value, 1)));
  return [1, 1.2, 1.6, 2, 3, 4, 5, 6, 8, 10].map((m) => m * unit).find((v) => v >= value);
}

// Số tin theo ngày, chồng theo nguồn. days: [{date, counts: {nguồn: số tin}}], sources: [{id, name}]
export function dailyColumns(days, sources) {
  const total = (day) => sources.reduce((sum, s) => sum + (day.counts[s.id] ?? 0), 0);
  const max = niceMax(Math.max(...days.map(total)));
  const plot = h("div", { class: "columns-plot" },
    [0.5, 1].map((p) => h("div", { class: "columns-line", style: { bottom: `${p * 100}%` } })),
    days.map((day) => {
      const parts = sources.filter((s) => day.counts[s.id]);
      const text = [`${dayMonth(day.date)}: ${count(total(day))} tin`, ...parts.map((s) => `${s.name}: ${day.counts[s.id]}`)].join("\n");
      return hint(h("div", { class: "column", tabindex: 0, role: "img", "aria-label": text.replaceAll("\n", ", ") },
        parts.map((s) => h("i", { class: `source-${s.id}`, style: { height: `calc(${(day.counts[s.id] / max) * 100}% - 2px)` } }))), text);
    }));
  return h("div", {},
    h("div", { class: "legend" }, sources.map((s) => h("span", {}, h("i", { class: `swatch source-${s.id}` }), s.name))),
    h("div", { class: "columns" },
      h("div", { class: "columns-scale", "aria-hidden": "true" }, [0, 0.5, 1].map((p) => h("span", { style: { bottom: `${p * 100}%` } }, count(max * p)))),
      plot,
      h("div", { class: "columns-days", "aria-hidden": "true" }, days.map((d) => h("span", {}, dayMonth(d.date))))));
}
