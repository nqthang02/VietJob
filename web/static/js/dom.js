// Tạo phần tử DOM. Dữ liệu luôn đi qua textContent (chuỗi con), không bao giờ qua innerHTML,
// nên tiêu đề tin chứa mã HTML cũng chỉ hiện ra như chữ thường.
export function h(tag, props = {}, ...children) {
  const el = document.createElement(tag);
  for (const [key, value] of Object.entries(props ?? {})) {
    if (value == null || value === false) continue;
    if (key === "class") el.className = value;
    else if (key === "style") for (const [name, v] of Object.entries(value)) el.style.setProperty(name, v);
    else if (key.startsWith("on")) el.addEventListener(key.slice(2), value);
    else el.setAttribute(key, value === true ? "" : value);
  }
  el.append(...children.flat().filter((c) => c != null && c !== false));
  return el;
}

// Link tới tin gốc: chỉ chấp nhận http(s), tránh link dạng javascript:
export function safeUrl(url) {
  try { return ["http:", "https:"].includes(new URL(url).protocol) ? url : null; } catch { return null; }
}

// Bản công khai trên GitHub Pages: chỉ có file tĩnh, không có API và không có mục Tìm việc
export const isStatic = document.documentElement.dataset.mode === "static";
export const jobsHref = (params) => (isStatic ? null : hashFor("tim-viec", params));

export function hashFor(page, params = {}) {
  const query = new URLSearchParams(Object.entries(params).filter(([, v]) => v !== "" && v != null && v !== false));
  return `#/${page}${query.size ? `?${query}` : ""}`;
}
