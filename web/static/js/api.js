import { isStatic } from "./dom.js";
import { getStatic } from "./static-data.js";

export function get(path, params = {}, signal) {
  if (isStatic) return getStatic(path, params, signal);
  const query = new URLSearchParams(Object.entries(params).filter(([, v]) => v !== "" && v != null && v !== false));
  return load(`api/${path}${query.size ? `?${query}` : ""}`, signal);
}

export async function load(url, signal) {
  let response;
  try {
    response = await fetch(url, { signal });
  } catch (error) {
    if (error.name === "AbortError") throw error;
    throw new Error(isStatic ? "Không tải được số liệu. Kiểm tra kết nối mạng rồi thử lại."
      : "Không kết nối được máy chủ. Kiểm tra container vietjob-web-1 còn chạy không.");
  }
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw new Error(typeof body.detail === "string" ? body.detail : `Máy chủ báo lỗi ${response.status}.`);
  }
  return response.json();
}
