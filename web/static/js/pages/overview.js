import { get } from "../api.js";
import { bars, dailyColumns, panel, salaryRuler, table } from "../charts.js";
import { combobox } from "../combobox.js";
import { h, hashFor, isStatic, jobsHref } from "../dom.js";
import { LEVELS, count, dayMonth, fullDate, million, percent } from "../format.js";
import { salaryField } from "../salary-field.js";

export const title = "Tổng quan";
const FIRST_ROLE = "Data Engineer";
const TOP_ROLES = 12;

export async function render(_params, { navigate, signal }) {
  const d = await get("overview", {}, signal);
  return [
    hero(d, navigate),
    h("div", { class: "wrap body" },
      staleNotice(d.sources),
      h("dl", { class: "facts" },
        fact("Tin mới trong 7 ngày", count(d.recent)),
        fact("Công ty đang tuyển", count(d.companies)),
        fact("Lương trung vị", `${million(d.salary.median)} triệu`, "mỗi tháng"),
        fact("Tin có ghi mức lương", percent(d.with_salary / d.postings), `${count(d.with_salary)} trên ${count(d.postings)} tin đăng`)),
      h("div", { class: "grid" }, sections(d))),
  ];
}

function hero(d, navigate) {
  const field = salaryField(d);
  const readout = h("p", { "aria-live": "polite" });
  const link = h("a", { class: "button" });
  const analyse = (name) => hashFor("phan-tich", { "vi-tri": name });
  const chips = d.roles.slice(0, 6).map((r) => h("button", { type: "button", onclick: () => choose(r.name) }, r.name));

  function choose(text) {
    if (!text) return;
    const role = d.roles.find((r) => r.names.some((name) => name.toLowerCase() === text.toLowerCase()));
    if (!role) { navigate("phan-tich", { "vi-tri": text }); return; } // vị trí ít gặp: trang Phân tích tìm theo tiêu đề
    const { salaried, median } = field.select(role.name);
    picker.input.value = role.name;
    readout.textContent = `${count(role.jobs)} việc ${role.name} đang tuyển, ${count(salaried)} việc có ghi lương`
      + (median ? `, trung vị ${million(median)} triệu.` : ", chưa đủ để tính trung vị.");
    link.textContent = `Phân tích ${role.name}`;
    link.href = analyse(role.name);
    for (const chip of chips) chip.setAttribute("aria-pressed", String(chip.textContent === role.name));
  }

  const picker = combobox({ id: "hero-role", field: "title", placeholder: "Ví dụ: Data Engineer", onpick: choose });
  picker.input.addEventListener("focus", () => picker.input.select());
  choose((d.roles.find((r) => r.name === FIRST_ROLE) ?? d.roles[0])?.name);
  return h("section", { class: "band" }, h("div", { class: "wrap" },
    h("h1", {}, `${count(d.jobs)} việc IT đang tuyển tại Việt Nam`),
    h("p", {}, "Mỗi chấm dưới đây là một việc có ghi lương, xếp theo triệu đồng mỗi tháng. Chọn một vị trí để thấy các việc đó nằm ở đâu."),
    h("div", { class: "band-form" },
      h("div", {}, h("label", { for: "hero-role" }, "Vị trí"), picker.element),
      h("div", { class: "chips", role: "group", "aria-label": "Vị trí tuyển nhiều" }, chips)),
    field.element,
    h("div", { class: "field-readout" }, readout, link)));
}

function sections(d) {
  const top = d.roles.slice(0, TOP_ROLES);
  const toJobs = isStatic ? "" : " Bấm vào để xem các tin.";
  return [
    panel({
      title: "Vị trí tuyển nhiều nhất", note: "Đã gộp các tên gọi khác nhau của cùng một vị trí. Bấm vào để xem phân tích.",
      chart: bars(top.map((r) => ({ name: r.name, value: r.jobs, href: hashFor("phan-tich", { "vi-tri": r.name }) }))),
      data: { columns: ["Vị trí", "Số việc"], rows: d.roles.map((r) => [r.name, r.jobs]) },
    }),
    panel({
      title: "Kỹ năng được nhắc nhiều nhất", note: `Từ VietnamWorks và ITviec, vì CareerViet và CareerLink không ghi kỹ năng.${toJobs}`,
      chart: bars(d.skills.map((s) => ({
        name: s.name, value: s.jobs, href: jobsHref({ "ky-nang": s.name }),
        tip: s.median_salary ? `${s.name}: ${count(s.jobs)} tin\nLương trung vị ${million(s.median_salary)} triệu (${s.samples} tin có lương)` : `${s.name}: ${count(s.jobs)} tin`,
      }))),
      data: { columns: ["Kỹ năng", "Số tin", "Tin có lương", "Lương trung vị (triệu)"],
        rows: d.skills.map((s) => [s.name, s.jobs, s.samples, s.median_salary && s.median_salary / 1e6]) },
    }),
    panel({
      title: "Lương theo cấp bậc", wide: true,
      note: "Triệu đồng mỗi tháng. Tính từ tin của VietnamWorks và CareerLink, vì hai nguồn còn lại hiếm khi ghi cấp bậc.",
      chart: salaryRuler(d.levels.map((v) => ({ ...v, name: LEVELS[v.name] ?? v.name, note: `${count(v.jobs)} tin` }))),
      data: { columns: ["Cấp bậc", "Số tin", "Tin có lương", "25% thấp nhất dưới", "Trung vị", "25% cao nhất trên"],
        rows: d.levels.map((v) => [LEVELS[v.name] ?? v.name, v.jobs, v.samples, ...[v.p25, v.median, v.p75].map((x) => x && x / 1e6)]) },
    }),
    panel({
      title: "Tin đăng theo ngày", note: "14 ngày gần nhất, tính theo ngày nhà tuyển dụng đăng. CareerLink chỉ có từ 01/01/2027.",
      chart: dailyColumns(d.daily, d.sources),
      data: { columns: ["Ngày", ...d.sources.map((s) => s.name)], rows: d.daily.map((x) => [dayMonth(x.date), ...d.sources.map((s) => x.counts[s.id] ?? 0)]) },
    }),
    panel({
      title: "Nơi làm việc", note: "Một tin tuyển ở nhiều nơi được tính cho từng nơi.",
      chart: bars(d.cities.map((c) => ({ name: c.name, value: c.jobs, href: jobsHref({ "noi-lam": c.name }) }))),
      data: { columns: ["Nơi làm việc", "Số tin", "Thực tập và mới ra trường"], rows: d.cities.map((c) => [c.name, c.jobs, c.entry_level]) },
    }),
    panel({
      title: "Mỗi nguồn cho biết những gì", wide: true,
      note: `Dữ liệu ngày ${fullDate(d.as_of)}. Các trang ghi thông tin khác nhau, nên mỗi con số ở trên chỉ dựa trên những nguồn có dữ liệu đó.`,
      chart: table(["Nguồn", "Tin đang tuyển", "Có ghi lương", "Có ghi kỹ năng", "Cũng đăng ở nguồn khác", "Lương trung vị (triệu)"],
        d.sources.map((s) => [s.name, s.jobs, s.with_salary, s.with_skills, s.also_elsewhere, s.median_salary && s.median_salary / 1e6])),
    }),
  ];
}

export function staleNotice(sources) {
  const stale = sources.filter((s) => s.stale);
  return stale.length > 0 && h("p", { class: "notice" },
    `${stale.map((s) => `${s.name} cập nhật lần cuối ${fullDate(s.latest)}`).join(", ")}. Một số tin có thể đã đóng.`);
}

export const fact = (label, value, note) => h("div", {}, h("dt", {}, label), h("dd", {}, value, note && h("small", {}, note)));
