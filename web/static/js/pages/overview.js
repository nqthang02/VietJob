import { get } from "../api.js";
import { bars, dailyColumns, panel, salaryRuler, table } from "../charts.js";
import { combobox } from "../combobox.js";
import { h, hashFor } from "../dom.js";
import { LEVELS, count, dayMonth, fullDate, million, percent } from "../format.js";

export const title = "Tổng quan";

export async function render(_params, { navigate, signal }) {
  const d = await get("overview", {}, signal);
  const names = d.sources.map((s) => s.name);
  const stale = d.sources.filter((s) => s.stale);
  const analyse = (value) => value && navigate("phan-tich", { "vi-tri": value });
  const role = combobox({ id: "ask-role", field: "title", placeholder: "Ví dụ: Data Engineer", onpick: analyse });

  return [
    stale.length > 0 && h("p", { class: "notice" },
      `${stale.map((s) => `${s.name} cập nhật lần cuối ${fullDate(s.latest)}`).join(", ")}. Một số tin có thể đã đóng.`),
    h("section", { class: "hero" },
      h("div", {},
        h("h1", {}, h("span", { class: "hero-number" }, count(d.jobs)), "việc IT đang tuyển"),
        h("p", {}, `Gom từ ${names.slice(0, -1).join(", ")} và ${names.at(-1)}, đã bỏ tin trùng. Dữ liệu ngày ${fullDate(d.as_of)}.`)),
      h("div", { class: "ask" },
        h("label", { for: "ask-role" }, "Bạn quan tâm vị trí nào?"),
        h("div", { class: "ask-row" }, role.element,
          h("button", { class: "button", type: "button", onclick: () => analyse(role.input.value.trim()) }, "Phân tích")),
        h("div", { class: "chips" }, d.roles.slice(0, 5).map((r) => h("a", { href: hashFor("phan-tich", { "vi-tri": r.name }) }, r.name))))),
    h("dl", { class: "facts" },
      fact("Tin mới trong 7 ngày", count(d.recent)),
      fact("Công ty đang tuyển", count(d.companies)),
      fact("Lương trung vị", `${million(d.median_salary)} triệu`, "mỗi tháng"),
      fact("Tin có ghi mức lương", percent(d.with_salary / d.postings), `${count(d.with_salary)} trên ${count(d.postings)} tin đăng`)),
    h("div", { class: "grid" },
      panel({
        title: "Lương theo cấp bậc", wide: true,
        note: "Triệu đồng mỗi tháng. Phần lớn là tin từ VietnamWorks, vì hai nguồn còn lại hiếm khi ghi cấp bậc.",
        chart: salaryRuler(d.levels.map((v) => ({ ...v, name: LEVELS[v.name] ?? v.name, note: `${count(v.jobs)} tin` }))),
        data: { columns: ["Cấp bậc", "Số tin", "Tin có lương", "25% thấp nhất dưới", "Trung vị", "25% cao nhất trên"],
          rows: d.levels.map((v) => [LEVELS[v.name] ?? v.name, v.jobs, v.samples, ...[v.p25, v.median, v.p75].map((x) => x && x / 1e6)]) },
      }),
      panel({
        title: "Vị trí tuyển nhiều nhất", note: "Đã gộp các tên gọi khác nhau của cùng một vị trí. Bấm vào để xem phân tích.",
        chart: bars(d.roles.map((r) => ({ name: r.name, value: r.jobs, href: hashFor("phan-tich", { "vi-tri": r.name }) }))),
        data: { columns: ["Vị trí", "Số việc"], rows: d.roles.map((r) => [r.name, r.jobs]) },
      }),
      panel({
        title: "Kỹ năng được nhắc nhiều nhất", note: "Từ VietnamWorks và ITviec; CareerViet không ghi kỹ năng. Bấm vào để xem các tin.",
        chart: bars(d.skills.map((s) => ({
          name: s.name, value: s.jobs, href: hashFor("tim-viec", { "ky-nang": s.name }),
          tip: s.median_salary ? `${s.name}: ${count(s.jobs)} tin\nLương trung vị ${million(s.median_salary)} triệu (${s.samples} tin có lương)` : `${s.name}: ${count(s.jobs)} tin`,
        }))),
        data: { columns: ["Kỹ năng", "Số tin", "Tin có lương", "Lương trung vị (triệu)"],
          rows: d.skills.map((s) => [s.name, s.jobs, s.samples, s.median_salary && s.median_salary / 1e6]) },
      }),
      panel({
        title: "Tin đăng theo ngày", note: "14 ngày gần nhất, tính theo ngày nhà tuyển dụng đăng.",
        chart: dailyColumns(d.daily, d.sources),
        data: { columns: ["Ngày", ...names], rows: d.daily.map((x) => [dayMonth(x.date), ...d.sources.map((s) => x.counts[s.id] ?? 0)]) },
      }),
      panel({
        title: "Nơi làm việc", note: "Một tin tuyển ở nhiều nơi được tính cho từng nơi.",
        chart: bars(d.cities.map((c) => ({ name: c.name, value: c.jobs, href: hashFor("tim-viec", { "noi-lam": c.name }) }))),
        data: { columns: ["Nơi làm việc", "Số tin", "Thực tập và mới ra trường"], rows: d.cities.map((c) => [c.name, c.jobs, c.entry_level]) },
      }),
      panel({
        title: "Mỗi nguồn cho biết những gì", wide: true,
        note: "Các trang ghi thông tin khác nhau, nên mỗi con số ở trên chỉ dựa trên những nguồn có dữ liệu đó.",
        chart: table(["Nguồn", "Tin đang tuyển", "Có ghi lương", "Có ghi kỹ năng", "Cũng đăng ở nguồn khác", "Lương trung vị (triệu)"],
          d.sources.map((s) => [s.name, s.jobs, s.with_salary, s.with_skills, s.also_elsewhere, s.median_salary && s.median_salary / 1e6])),
      })),
  ];
}

export const fact = (label, value, note) => h("div", {}, h("dt", {}, label), h("dd", {}, value, note && h("small", {}, note)));
