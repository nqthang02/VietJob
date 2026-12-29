import { hideTooltip } from "./charts.js";
import { h, hashFor, isStatic } from "./dom.js";
import * as analysis from "./pages/analysis.js";
import * as jobs from "./pages/jobs.js";
import * as overview from "./pages/overview.js";
import * as system from "./pages/system.js";

const PAGES = { "tong-quan": overview, "phan-tich": analysis, "tim-viec": jobs, "he-thong": system };
if (isStatic) {
  delete PAGES["tim-viec"];
  document.querySelector('.topbar nav a[href="#/tim-viec"]').remove();
}
const main = document.querySelector("main");
let current = { name: null, update: null };
let request;

function navigate(page, params) {
  const target = hashFor(page, params);
  if (location.hash !== target) location.hash = target;
}

async function show() {
  const [path, query = ""] = location.hash.replace(/^#\/?/, "").split("?");
  if (location.hash === "#main") return; // link bỏ qua thanh điều hướng
  const name = PAGES[path] ? path : "tong-quan";
  const params = new URLSearchParams(query);
  const samePage = current.name === name;
  request?.abort();
  request = new AbortController();
  const { signal } = request;
  hideTooltip();
  document.title = `${PAGES[name].title} | VietJob`;
  for (const link of document.querySelectorAll(".topbar nav a")) {
    if (link.hash === `#/${name}`) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  try {
    if (samePage && current.update) {
      await current.update(params, signal);
      return;
    }
    main.classList.add("loading");
    const result = await PAGES[name].render(params, { navigate, signal });
    if (signal.aborted) return;
    const { nodes, update = null } = Array.isArray(result) ? { nodes: result } : result;
    main.replaceChildren(...nodes.filter(Boolean));
    if (current.name) main.focus({ preventScroll: true });
    scrollTo({ top: 0 });
    current = { name, update };
  } catch (error) {
    if (error.name === "AbortError") return;
    current = { name: null, update: null };
    main.replaceChildren(h("div", { class: "wrap empty" }, h("h1", {}, "Chưa tải được dữ liệu"), h("p", { class: "soft" }, error.message),
      h("button", { class: "button", type: "button", onclick: show }, "Thử lại")));
  } finally {
    if (!signal.aborted) main.classList.remove("loading");
  }
}

const toggle = document.querySelector(".theme-toggle");
function labelToggle() { toggle.textContent = document.documentElement.dataset.theme === "dark" ? "Giao diện sáng" : "Giao diện tối"; }
toggle.addEventListener("click", () => {
  const theme = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
  document.documentElement.dataset.theme = theme;
  try { localStorage.setItem("vietjob-theme", theme); } catch { /* không lưu được thì chỉ đổi cho lần này */ }
  labelToggle();
});
labelToggle();
addEventListener("hashchange", show);
show();
