import { get } from "../api.js";
import { combobox } from "../combobox.js";
import { h, hashFor, safeUrl } from "../dom.js";
import { LEVELS, count, postedAgo, salaryRange } from "../format.js";

export const title = "Tìm việc";
// Tên trên thanh địa chỉ -> tên tham số API. Địa chỉ giữ đủ bộ lọc, nên lưu lại hoặc bấm Back đều được
const FIELDS = { "vi-tri": "title", "ky-nang": "skill", "noi-lam": "city", "cap-bac": "level", "ngay-dang": "days", nguon: "source", "co-luong": "salary", trang: "page" };
const PERIODS = [["", "Mọi lúc"], ["1", "Hôm nay"], ["3", "3 ngày qua"], ["7", "7 ngày qua"], ["30", "30 ngày qua"], ["90", "3 tháng qua"]];

export async function render(params, { navigate, signal }) {
  const options = await get("options", {}, signal);
  const change = (name, value) => navigate("tim-viec", { ...Object.fromEntries(state), [name]: value, trang: "" });
  let state = params;

  const role = combobox({ id: "f-title", field: "title", placeholder: "Data Engineer", onpick: (v) => change("vi-tri", v) });
  const skill = combobox({ id: "f-skill", field: "skill", placeholder: "Python, SQL", onpick: (v) => change("ky-nang", v) });
  role.input.addEventListener("change", () => change("vi-tri", role.input.value.trim()));
  skill.input.addEventListener("change", () => change("ky-nang", skill.input.value.trim()));
  const select = (name, id, choices) => {
    const el = h("select", { id, onchange: () => change(name, el.value) }, choices.map(([value, text]) => h("option", { value }, text)));
    return el;
  };
  const city = select("noi-lam", "f-city", [["", "Tất cả"], ...options.cities.map((c) => [c.name, `${c.name} (${count(c.jobs)})`])]);
  const level = select("cap-bac", "f-level", [["", "Tất cả"], ...options.levels.map((l) => [l, LEVELS[l]])]);
  const days = select("ngay-dang", "f-days", PERIODS);
  const source = select("nguon", "f-source", [["", "Tất cả"], ...options.sources.map((s) => [s.id, s.name])]);
  const salary = h("input", { type: "checkbox", onchange: () => change("co-luong", salary.checked ? "1" : "") });

  const field = (label, id, control, note) => h("div", {}, h("label", { for: id }, label), control, note && h("p", { class: "hint" }, note));
  const results = h("div", { class: "results", "aria-live": "polite" });
  const band = h("section", { class: "band" }, h("div", { class: "wrap" },
    h("h1", {}, "Tìm việc"),
    h("div", { class: "search-main", role: "search" },
      field("Vị trí", "f-title", role.element, "Gõ sai hay không dấu vẫn hiểu."),
      field("Kỹ năng", "f-skill", skill.element, "Cách nhau bằng dấu phẩy. Khớp nhiều xếp trước."),
      field("Nơi làm việc", "f-city", city))));
  const body = h("div", { class: "wrap body" },
    h("div", { class: "filters", role: "group", "aria-label": "Lọc thêm" },
      field("Cấp bậc", "f-level", level),
      field("Ngày đăng", "f-days", days),
      field("Nguồn", "f-source", source),
      h("label", { class: "check" }, salary, "Chỉ tin có ghi lương"),
      h("button", { class: "plain-button", type: "button", onclick: () => navigate("tim-viec") }, "Xóa bộ lọc")),
    results);

  // Đổi bộ lọc chỉ vẽ lại danh sách, không vẽ lại ô nhập -> không mất con trỏ đang gõ
  async function update(next, updateSignal) {
    state = next;
    role.input.value = next.get("vi-tri") ?? "";
    skill.input.value = next.get("ky-nang") ?? "";
    for (const [name, el] of [["noi-lam", city], ["cap-bac", level], ["ngay-dang", days], ["nguon", source]]) el.value = next.get(name) ?? "";
    salary.checked = Boolean(next.get("co-luong"));
    results.classList.add("loading");
    try {
      const query = Object.fromEntries([...next].filter(([k]) => FIELDS[k]).map(([k, v]) => [FIELDS[k], v]));
      results.replaceChildren(...list(await get("jobs", query, updateSignal), next, navigate));
    } finally {
      if (!updateSignal?.aborted) results.classList.remove("loading");
    }
  }
  await update(params, signal);
  return { nodes: [band, body], update };
}

function list(d, params, navigate) {
  const replace = (name, value) => hashFor("tim-viec", { ...Object.fromEntries(params), [name]: value, trang: "" });
  const notes = d.notes.map((n) => h("div", { class: "notice" },
    n.used ? `Không có “${n.typed}”, đang tìm “${n.used}”.` : `Không có tin nào với “${n.typed}”. `,
    !n.used && n.suggestions.length > 0 && h("div", { class: "chips" }, "Có phải bạn tìm:", n.suggestions.map((s) => {
      const name = [...params].find(([, v]) => v.includes(n.typed))?.[0] ?? "vi-tri";
      return h("a", { href: replace(name, params.get(name)?.replace(n.typed, s) ?? s) }, s);
    }))));
  if (!d.total) {
    return [...notes, h("div", { class: "empty" }, h("h2", {}, "Không có tin phù hợp"),
      h("p", { class: "soft" }, "Thử bỏ bớt một điều kiện, hoặc chọn khoảng ngày đăng rộng hơn."))];
  }
  const go = (page) => { navigate("tim-viec", { ...Object.fromEntries(params), trang: page > 1 ? page : "" }); scrollTo({ top: 0 }); };
  return [
    ...notes,
    h("div", { class: "results-head" },
      h("h2", {}, `${count(d.total)} việc${d.title ? ` ${d.title}` : ""} đang tuyển`),
      d.title ? h("a", { href: hashFor("phan-tich", { "vi-tri": d.title }) }, `Phân tích vị trí ${d.title}`) : h("span", { class: "soft small" }, "Tin mới đăng xếp trước")),
    ...d.jobs.map(card),
    d.pages > 1 && h("div", { class: "pager" },
      h("button", { class: "plain-button", type: "button", disabled: d.page === 1, onclick: () => go(d.page - 1) }, "Trang trước"),
      h("span", {}, `Trang ${d.page} trên ${d.pages}`),
      h("button", { class: "plain-button", type: "button", disabled: d.page === d.pages, onclick: () => go(d.page + 1) }, "Trang sau")),
  ].filter(Boolean);
}

function card(job) {
  const salary = salaryRange(job.salary_min, job.salary_max);
  const matched = new Set(job.matched_skills.map((s) => s.toLowerCase()));
  const skills = [...job.skills].sort((a, b) => matched.has(b.toLowerCase()) - matched.has(a.toLowerCase()));
  const url = safeUrl(job.url);
  return h("article", { class: "job" },
    h("h3", {}, url ? h("a", { href: url, target: "_blank", rel: "noopener noreferrer" }, job.title) : job.title),
    h("div", { class: "job-side" }, h("p", { class: salary && "job-salary" }, salary ?? "Không ghi lương"), h("p", {}, postedAgo(job.posted))),
    h("p", { class: "job-company" }, job.company ?? "Không ghi tên công ty"),
    h("ul", { class: "job-meta" }, [job.cities.join(", "), LEVELS[job.level], job.source].filter(Boolean).map((text) => h("li", {}, text))),
    skills.length > 0 && h("ul", { class: "job-skills", "aria-label": "Kỹ năng" }, skills.map((s) => h("li", { class: matched.has(s.toLowerCase()) && "matched" }, s))));
}
