const number = new Intl.NumberFormat("vi-VN");
const decimal = new Intl.NumberFormat("vi-VN", { maximumFractionDigits: 1 });

export const LEVELS = {
  Intern: "Thực tập", Fresher: "Mới ra trường", Experienced: "Có kinh nghiệm", Manager: "Quản lý", Director: "Giám đốc",
};

export const count = (n) => number.format(n);
export const percent = (share) => `${decimal.format(share * 100 < 10 ? share * 100 : Math.round(share * 100))}%`;
export const million = (vnd) => decimal.format(vnd / 1e6);

export function salaryRange(low, high) {
  if (low && high) return low === high ? `${million(low)} triệu` : `${million(low)}–${million(high)} triệu`;
  if (high) return `Đến ${million(high)} triệu`;
  return low ? `Từ ${million(low)} triệu` : null;
}

// "2026-12-27" là một ngày, không phải thời điểm: tách chuỗi để không bị lệch múi giờ
export const dayMonth = (iso) => iso.slice(5).split("-").reverse().join("/");
export const fullDate = (iso) => iso.split("-").reverse().join("/");
export const dateTime = (iso) => new Intl.DateTimeFormat("vi-VN", {
  hour: "2-digit", minute: "2-digit", day: "2-digit", month: "2-digit", year: "numeric", timeZone: "Asia/Ho_Chi_Minh",
}).format(new Date(iso));

export function daysAgo(iso) {
  const today = new Date(Date.now() + 7 * 3600e3).toISOString().slice(0, 10); // ngày hiện tại ở Việt Nam
  return Math.round((Date.parse(today) - Date.parse(iso)) / 864e5);
}

export function postedAgo(iso) {
  if (!iso) return null;
  const days = daysAgo(iso);
  if (days <= 0) return "đăng hôm nay";
  return days === 1 ? "đăng hôm qua" : `đăng ${days} ngày trước`;
}
