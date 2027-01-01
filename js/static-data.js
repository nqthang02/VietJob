// Trả lời thay cho API bằng các file JSON xuất sẵn (web/export.py)
import { load } from "./api.js";
import { daysAgo } from "./format.js";

const STALE_AFTER_DAYS = 2; // giống STALE_AFTER_DAYS trong bot/text.py

export const plain = (text) => text.replace(/đ/gi, "d").normalize("NFD").replace(/\p{M}/gu, "").toLowerCase().trim().replace(/\s+/g, " ");

let roles;
const loadRoles = () => (roles ??= load("data/roles.json").catch((error) => { roles = undefined; throw error; }));

export async function getStatic(path, params, signal) {
  if (path === "role") return role(params.title, signal);
  if (path === "suggest") return suggest(params.q ?? "");
  const data = await load(`data/${path}.json`, signal);
  // File xuất từ trước: tuổi của dữ liệu phải tính theo ngày người xem mở trang
  for (const source of data.sources ?? []) {
    source.days_old = daysAgo(source.latest);
    source.stale = source.days_old >= STALE_AFTER_DAYS;
  }
  return data;
}

async function role(title, signal) {
  const all = await loadRoles();
  const query = plain(title);
  const found = all.find((r) => r.names.some((name) => plain(name) === query));
  if (!found) return { title, jobs: 0, suggestions: (await suggest(title)).slice(0, 5) };
  return load(`data/roles/${found.slug}.json`, signal);
}

async function suggest(text) {
  const query = plain(text);
  const matches = (r) => r.names.some((name) => plain(name).includes(query));
  return (await loadRoles()).filter(matches).map((r) => r.name).slice(0, 8);
}
