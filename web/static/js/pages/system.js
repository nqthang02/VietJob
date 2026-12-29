import { get } from "../api.js";
import { panel, table } from "../charts.js";
import { h } from "../dom.js";
import { count, dateTime, fullDate, percent } from "../format.js";

export const title = "Hệ thống";

const status = (kind, text) => h("span", { class: `status ${kind}` }, h("span", { "aria-hidden": "true" }, { good: "✓", warning: "!", critical: "✕" }[kind]), text);

export async function render(_params, { signal }) {
  const d = await get("system", {}, signal);
  const passed = d.checks.filter((c) => c.passed).length;
  const broken = d.checks.some((c) => !c.passed && c.severity === "ERROR");
  const stale = d.sources.some((s) => s.stale);
  const healthy = d.checks.length > 0 && passed === d.checks.length && !stale;
  const rows = d.row_counts;

  return [
    h("section", { class: "band" }, h("div", { class: "wrap" },
      h("h1", {}, healthy ? "Dữ liệu mới và đạt mọi kiểm tra" : stale ? "Có nguồn lâu chưa cập nhật" : d.checks.length ? "Có kiểm tra chưa đạt" : "Chưa có kết quả kiểm tra"),
      h("p", {}, `Dữ liệu ngày ${fullDate(d.as_of)}, đưa lên lúc ${dateTime(d.published_at)}. Pipeline chạy lúc 7 giờ sáng hằng ngày.`))),
    h("div", { class: "wrap body" }, h("div", { class: "grid" },
      panel({
        title: "Đường đi của dữ liệu", wide: true,
        note: "Dữ liệu chỉ được đưa lên khi không có kiểm tra bắt buộc nào thất bại. Nếu có, trang này giữ bản đúng gần nhất.",
        chart: h("ol", { class: "flow" }, [
          ["Thu thập", `${d.sources.length} nguồn tuyển dụng`], ["MinIO", "file JSON gốc"], ["Bronze", "dữ liệu thô"],
          ["Silver", "làm sạch, chuẩn hóa"], ["Gold", `${count(rows.fact_job_posting)} tin, ${count(rows.dim_company)} công ty`],
          ["Kiểm tra", d.checks.length ? `${passed}/${d.checks.length} đạt` : "chưa có"], ["Postgres", d.active_slot.replace("serving_", "bản ")], ["Trang này", "chỉ đọc"],
        ].map(([name, note]) => h("li", {}, h("strong", {}, name), h("span", {}, note)))),
      }),
      panel({
        title: "Nguồn dữ liệu", wide: !d.history.length,
        chart: table(["Nguồn", "Trạng thái", "Cập nhật gần nhất", "Tin đang tuyển"], d.sources.map((s) => [
          s.name, s.stale ? status("warning", `Chậm ${s.days_old} ngày`) : status("good", "Bình thường"), fullDate(s.latest), s.jobs])),
      }),
      d.history.length > 0 && panel({
        title: "Lịch sử kiểm tra", note: "30 ngày gần nhất.",
        chart: table(["Ngày", "Kết quả", "Đạt", "Tổng"], [...d.history].reverse().map((x) => [
          fullDate(x.date), x.errors ? status("critical", "Có lỗi, không đưa lên") : x.passed < x.total ? status("warning", "Có cảnh báo") : status("good", "Đạt hết"), x.passed, x.total])),
      }),
      d.checks.length > 0 && panel({
        title: `Kiểm tra chất lượng: ${passed}/${d.checks.length} đạt`, wide: true,
        note: `Kết quả ngày ${fullDate(d.quality_date)}. ${broken ? "Lỗi bắt buộc sẽ chặn việc đưa dữ liệu lên." : "Mục cảnh báo cho phép một tỷ lệ nhỏ dòng chưa đạt."}`,
        chart: table(["Kiểm tra", "Kết quả", "Loại", "Dòng chưa đạt", "Cho phép"], d.checks.map((c) => [
          c.name, c.passed ? status("good", "Đạt") : c.severity === "ERROR" ? status("critical", "Lỗi") : status("warning", "Cảnh báo"),
          c.severity === "ERROR" ? "Bắt buộc" : "Cảnh báo", c.bad_rows, c.max_ratio ? percent(c.max_ratio) : 0])),
      }))),
  ];
}
