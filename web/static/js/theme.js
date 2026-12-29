// Chạy trước khi vẽ trang để không bị nháy sáng khi người dùng chọn giao diện tối
(() => {
  let saved = null;
  try { saved = localStorage.getItem("vietjob-theme"); } catch { /* trình duyệt chặn lưu trữ */ }
  const dark = saved ? saved === "dark" : matchMedia("(prefers-color-scheme: dark)").matches;
  document.documentElement.dataset.theme = dark ? "dark" : "light";
})();
