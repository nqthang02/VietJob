import { get } from "../api.js";
import { bars, panel, salaryRuler } from "../charts.js";
import { combobox } from "../combobox.js";
import { h, hashFor, isStatic, jobsHref } from "../dom.js";
import { LEVELS, count, million, percent } from "../format.js";
import { salaryField } from "../salary-field.js";
import { fact } from "./overview.js";

export const title = "Phân tích";
const DEFAULT_ROLE = "Data Engineer";
const FEW_SAMPLES = 10;

export async function render(params, { navigate, signal }) {
  const wanted = params.get("vi-tri") || DEFAULT_ROLE;
  const [d, market] = await Promise.all([get("role", { title: wanted }, signal), get("overview", {}, signal)]);
  const show = (value) => value && navigate("phan-tich", { "vi-tri": value });
  const picker = combobox({ id: "role", field: "title", value: d.jobs ? d.title : wanted, onpick: show });
  picker.input.addEventListener("focus", () => picker.input.select());
  const band = (...content) => h("section", { class: "band" }, h("div", { class: "wrap" }, content,
    h("div", { class: "band-form" }, h("div", {}, h("label", { for: "role" }, "Xem vị trí khác"), picker.element),
      h("div", { class: "chips" }, (d.jobs ? market.roles.slice(0, 5).map((r) => r.name) : d.suggestions).map((name) =>
        h("a", { href: hashFor("phan-tich", { "vi-tri": name }) }, name))))));

  if (!d.jobs) {
    return [band(h("h1", {}, `Chưa có tin nào cho “${wanted}”`),
      h("p", {}, d.suggestions.length ? "Có phải bạn tìm một trong các vị trí dưới đây?" : "Thử một tên phổ biến hơn, ví dụ Backend Developer hoặc Tester."))];
  }

  const jobsLink = (extra) => jobsHref({ "vi-tri": d.title, ...extra });
  // Vị trí thuộc một nhóm đã biết thì làm sáng được trên phân bố lương chung
  const group = market.roles.find((r) => r.names.some((name) => d.names.includes(name)));
  const field = group && salaryField(market);
  field?.select(group.name);
  const salaryRows = [
    { name: d.title, note: `${count(d.jobs)} việc`, ...d.salary },
    { name: "Toàn thị trường", note: `${count(d.market_jobs)} việc`, compare: true, ...d.market_salary },
  ];
  return [
    band(h("h1", {}, d.title),
      h("p", {}, summary(d)),
      d.names.length > 1 && h("p", { class: "aside" }, `Gồm cả các tên gọi: ${d.names.filter((n) => n !== d.title).join(", ")}.`),
      field && field.element,
      field && h("p", { class: "aside" }, `Mỗi chấm là một việc có ghi lương (triệu đồng mỗi tháng); chấm cam là ${d.title}.`)),
    h("div", { class: "wrap body" },
    d.typed && h("p", { class: "notice" }, `Không có “${d.typed}”, đang hiển thị “${d.title}”.`),
    h("dl", { class: "facts" },
      fact("Đang tuyển", count(d.jobs), `${percent(d.jobs / d.market_jobs)} thị trường IT`),
      fact("Lương trung vị", d.salary.median ? `${million(d.salary.median)} triệu` : "Chưa đủ dữ liệu", `${d.salary.samples} tin có ghi lương`),
      fact("Nơi tuyển nhiều nhất", d.cities[0]?.name ?? "–", d.cities[0] && `${count(d.cities[0].jobs)} việc`),
      fact("Nguồn tin", d.sources.map((s) => s.jobs).join(" / "), d.sources.map((s) => s.name).join(" / "))),
    h("div", { class: "grid" },
      d.skills.length > 0 && panel({
        title: "Kỹ năng thường đi kèm", wide: true,
        note: `Tỷ lệ trong ${count(d.jobs_with_skills)} tin có ghi kỹ năng. ${isStatic ? "Trỏ vào để so với toàn thị trường." : "Bấm vào để xem tin ưu tiên theo kỹ năng đó."}`,
        chart: bars(d.skills.map((s) => ({
          name: s.name, value: s.share, label: percent(s.share), href: jobsLink({ "ky-nang": s.name }),
          tip: `${s.name}: ${count(s.jobs)} tin ${d.title}, tức ${percent(s.share)}\nToàn thị trường: ${percent(s.market_share)}`,
        })), { max: 1 }),
        data: { columns: ["Kỹ năng", "Số tin", "Tỷ lệ", "Toàn thị trường"], rows: d.skills.map((s) => [s.name, s.jobs, percent(s.share), percent(s.market_share)]) },
      }),
      panel({
        title: "Lương so với thị trường", wide: true,
        note: d.salary.samples && d.salary.samples < FEW_SAMPLES
          ? `Triệu đồng mỗi tháng. Chỉ ${d.salary.samples} tin ${d.title} ghi lương, nên xem đây là con số tham khảo.`
          : "Triệu đồng mỗi tháng, chỉ tính các tin có ghi lương.",
        chart: salaryRuler([...salaryRows, ...d.levels.filter((v) => v.median).map((v) => ({ ...v, name: LEVELS[v.name], note: `${v.jobs} việc` }))]),
        data: { columns: ["Nhóm", "Số việc", "Tin có lương", "25% thấp nhất dưới", "Trung vị", "25% cao nhất trên"],
          rows: [...salaryRows, ...d.levels.map((v) => ({ ...v, name: LEVELS[v.name] }))].map((r) => [r.name, r.jobs, r.samples, ...[r.p25, r.median, r.p75].map((x) => x && x / 1e6)]) },
      }),
      d.cities.length > 0 && panel({
        title: "Nơi làm việc",
        chart: bars(d.cities.map((c) => ({ name: c.name, value: c.jobs, href: jobsLink({ "noi-lam": c.name }) }))),
        data: { columns: ["Nơi làm việc", "Số việc"], rows: d.cities.map((c) => [c.name, c.jobs]) },
      }),
      d.companies.length > 0 && panel({
        title: "Công ty đang tuyển",
        chart: bars(d.companies.map((c) => ({ name: c.name, value: c.jobs }))),
        data: { columns: ["Công ty", "Số việc"], rows: d.companies.map((c) => [c.name, c.jobs]) },
      })),
    !isStatic && h("p", { class: "next" }, h("a", { class: "button", href: jobsLink() }, `Xem ${count(d.jobs)} việc ${d.title} đang tuyển`))),
  ];
}

function summary(d) {
  const parts = [];
  const names = d.skills.slice(0, 3).map((s) => s.name);
  if (names.length === 3) parts.push(`Nhà tuyển dụng nhắc nhiều nhất tới ${names[0]}, ${names[1]} và ${names[2]}.`);
  if (d.distinctive) {
    const times = Math.round(d.distinctive.share / d.distinctive.market_share);
    parts.push(`Điểm riêng của vị trí này là ${d.distinctive.name}: xuất hiện trong ${percent(d.distinctive.share)} số tin, ${times >= 2 ? `gấp ${times} lần` : "cao hơn hẳn"} mặt bằng chung.`);
  }
  if (d.salary.median && d.salary.samples >= FEW_SAMPLES) {
    const gap = d.salary.median / d.market_salary.median - 1;
    parts.push(Math.abs(gap) < 0.05 ? "Lương trung vị ngang mặt bằng chung." : `Lương trung vị ${gap > 0 ? "cao" : "thấp"} hơn mặt bằng chung ${percent(Math.abs(gap))}.`);
  }
  return parts.join(" ") || `Có ${count(d.jobs)} việc đang tuyển.`;
}
