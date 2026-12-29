import { hint } from "./charts.js";
import { h } from "./dom.js";
import { count, million } from "./format.js";

const BIN = 5;    // triệu: mỗi cột gom các việc có lương trong khoảng 5 triệu
const TOP = 100;  // từ mức này trở lên gom vào cột cuối
const BINS = TOP / BIN + 1;
const LABELS = 44; // chỗ cho hai dòng tên đường trung vị

const NS = "http://www.w3.org/2000/svg";
function s(tag, attributes, text) {
  const el = document.createElementNS(NS, tag);
  for (const [key, value] of Object.entries(attributes)) el.setAttribute(key, value);
  if (text != null) el.textContent = text;
  return el;
}

const binOf = (vnd) => Math.min(Math.floor(vnd / 1e6 / BIN), BINS - 1);
const range = (bin) => (bin === BINS - 1 ? `Từ ${TOP} triệu trở lên` : `${bin * BIN}–${(bin + 1) * BIN} triệu`);

// Giống cách tính ở máy chủ: lấy một giá trị có thật, cần ít nhất 3 tin
function median(dots) {
  return dots.length < 3 ? null : dots.map((d) => d.salary).sort((a, b) => a - b)[Math.ceil(dots.length / 2) - 1];
}

// Mỗi chấm là một việc có ghi lương, xếp chồng theo mức lương. select(tên vị trí) làm sáng các việc của vị trí đó
export function salaryField({ dots, roles }) {
  const svg = s("svg", { role: "img" });
  const box = h("div", { class: "field" }, svg);
  const bins = Array.from({ length: BINS }, () => []);
  for (const dot of dots) {
    dot.el = s("circle", { class: "field-dot" });
    bins[binOf(dot.salary)].push(dot);
  }
  const layerBack = s("g", {}), layerDots = s("g", {}), layerFront = s("g", {});
  layerDots.append(...dots.map((d) => d.el));
  svg.append(layerBack, layerDots, layerFront);
  let selected = -1, width = 0, settled = false;

  const isLit = (dot) => dot.roles.includes(selected);

  function draw() {
    if (!width) return;
    const small = width < 640;
    const binWidth = width / BINS;
    const pitch = small ? 6.7 : 11;
    const columns = Math.max(1, Math.floor((binWidth - 3) / pitch));
    const rows = Math.max(...bins.map((b) => Math.ceil(b.length / columns)));
    const base = LABELS + rows * pitch + 4;
    const x = (vnd) => Math.min(vnd / 1e6 / BIN, BINS - 0.5) * binWidth;
    svg.setAttribute("viewBox", `0 0 ${width} ${base + 24}`);
    svg.style.height = `${base + 24}px`;

    bins.forEach((bin, i) => {
      const left = i * binWidth + (binWidth - columns * pitch) / 2;
      // Việc của vị trí đang chọn nằm dưới đáy cột, để so chiều cao giữa các mức lương được
      [...bin].sort((a, b) => isLit(b) - isLit(a)).forEach((dot, n) => {
        const place = `translate(${left + (n % columns + 0.5) * pitch}px, ${base - 4 - (Math.floor(n / columns) + 0.5) * pitch}px)`;
        dot.el.setAttribute("r", pitch * 0.4);
        dot.el.classList.toggle("lit", isLit(dot));
        if (!settled) dot.el.style.transform = `translate(${left + (n % columns + 0.5) * pitch}px, ${base - 4}px)`;
        dot.place = place;
      });
    });
    // Lần đầu: các chấm dâng lên từ trục. Những lần sau: chỉ dời chỗ khi đổi vị trí
    if (!settled) svg.getBoundingClientRect();
    for (const dot of dots) dot.el.style.transform = dot.place;
    settled = true;

    layerBack.replaceChildren(s("line", { class: "field-axis", x1: 0, x2: width, y1: base, y2: base }));
    const step = small ? 25 : 10;
    for (let tick = 0; tick <= TOP; tick += step) {
      const label = s("text", { class: "field-tick", x: (tick / BIN) * binWidth, y: base + 18 }, tick === TOP ? `${TOP}+` : tick);
      if (tick === 0) label.style.textAnchor = "start";
      layerBack.append(label);
    }

    const lit = dots.filter(isLit);
    const lines = [{ value: median(dots), text: "Trung vị chung", y: 14, lit: false }];
    if (selected >= 0) lines.push({ value: median(lit), text: roles[selected].name, y: 33, lit: true });
    const shown = lines.filter((l) => l.value != null).map((l) => ({ ...l, at: x(l.value), css: l.lit ? " lit" : "" }));
    // Vẽ hết đường kẻ rồi mới tới chữ: chữ có viền màu nền nên không bị đường của mức kia cắt ngang
    layerFront.replaceChildren(...shown.map((l) => s("line", { class: `field-median${l.css}`, x1: l.at, x2: l.at, y1: l.y - 11, y2: base })), ...shown.map((l) => {
      const flip = l.at > width * 0.6;
      const label = s("text", { class: `field-label${l.css}`, x: l.at + (flip ? -8 : 8), y: l.y }, `${l.text} ${million(l.value)} triệu`);
      if (flip) label.style.textAnchor = "end";
      return label;
    }), ...bins.map((bin, i) => hint(s("rect", { class: "field-bin", x: i * binWidth, y: LABELS, width: binWidth, height: base - LABELS }), () => {
      const mine = bin.filter(isLit).length;
      return `${range(i)}\n${count(bin.length)} việc${selected >= 0 ? `, trong đó ${count(mine)} ${roles[selected].name}` : ""}`;
    })));
    svg.setAttribute("aria-label", `Phân bố lương của ${count(dots.length)} việc có ghi lương, trung vị ${million(median(dots))} triệu.`
      + (selected >= 0 ? ` ${count(lit.length)} việc là ${roles[selected].name}.` : ""));
  }

  new ResizeObserver(([entry]) => {
    if (Math.abs(entry.contentRect.width - width) < 1) return;
    width = entry.contentRect.width;
    draw();
  }).observe(box);

  return {
    element: box,
    select(name) {
      selected = roles.findIndex((r) => r.name === name);
      draw();
      const lit = dots.filter(isLit);
      return { salaried: lit.length, median: median(lit) };
    },
  };
}
