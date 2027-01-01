# VietJob: Data Lakehouse phân tích thị trường tuyển dụng IT Việt Nam

[![CI](https://github.com/nqthang02/VietJob/actions/workflows/ci.yml/badge.svg)](https://github.com/nqthang02/VietJob/actions/workflows/ci.yml)

Pipeline tự động: mỗi sáng thu thập tin tuyển dụng IT tại Việt Nam từ VietnamWorks, ITviec, CareerViet và CareerLink, xử lý qua kiến trúc Medallion trên lakehouse (Spark + Apache Iceberg), rồi phục vụ một trang web gồm số liệu thị trường, phân tích theo vị trí và tìm việc, cùng dashboard Superset và Discord bot.

**Xem thử: https://nqthang02.github.io/VietJob/** (bản công khai, chỉ gồm số liệu tổng hợp)

[![Trang tổng quan: phân bố lương của các việc IT đang tuyển](docs/images/web-overview.png)](https://nqthang02.github.io/VietJob/)

## Kiến trúc

```
VietnamWorks (API) ┐
ITviec (HTML)      ├─► Crawler (Python) ─► JSON Schema ─┬─► MinIO landing/      (hợp lệ)
CareerViet (HTML)  │   [Airflow 07:00]                  └─► MinIO quarantine/   (lỗi + lý do)
CareerLink (HTML)  ┘
                                                               │
                         ┌───────────── Spark + Apache Iceberg (Hive Metastore) ─────────────┐
                         │  Bronze ──────────► Silver ──────────► Gold                       │
                         │  JSON thô,          làm sạch, chuẩn hóa,  star schema + marts     │
                         │  schema-on-read     MERGE (SCD1)                                  │
                         └───────────────────────────────────────────┬───────────────────────┘
                                         │                           │
                                       Trino            Postgres (Blue/Green) ─┬─► Trang web (FastAPI)
                                         │                                   └─► Superset
                                    Discord bot
```

| Thành phần | Công nghệ |
|---|---|
| Thu thập | Python (requests, BeautifulSoup), JSON Schema |
| Lưu trữ | MinIO (S3-compatible) |
| Table format / catalog | Apache Iceberg 1.8, Hive Metastore 3.1 |
| Xử lý | Apache Spark 3.5 |
| Truy vấn | Trino |
| Điều phối | Apache Airflow 3.3 |
| Serving / BI | PostgreSQL 16, FastAPI + JavaScript thuần, Apache Superset 6.1, Discord bot (discord.py) |
| Hạ tầng | Docker Compose (chạy trong khoảng 6 GB RAM) |

## Các điểm kỹ thuật chính

- **Idempotent ở mọi tầng.** Có thể chạy lại bất kỳ ngày nào mà không sinh dữ liệu trùng:
  - Landing: ghi đè partition của ngày.
  - Bronze: `overwritePartitions`.
  - Silver: `MERGE INTO` theo khóa nghiệp vụ.
  - Gold: dựng lại toàn bộ từ Silver.
- **Kiểm tra dữ liệu ngay từ đầu vào.** Bản ghi sai schema được tách sang quarantine kèm lý do lỗi. Pipeline dừng nếu hơn 20% bản ghi lỗi, vì đó là dấu hiệu nguồn đổi cấu trúc dữ liệu.
- **Bronze lưu nguyên JSON thô.** Khi nguồn đổi cấu trúc, chỉ cần sửa parser ở Silver, không phải crawl lại.
- **Chuẩn hóa dựa trên dữ liệu thật:**
  - Lương được quy về VND/tháng, kể cả lương ghi bằng USD hoặc theo năm.
  - Tự sửa lỗi nhập liệu: số tiền VND nhưng chọn đơn vị USD, hoặc ghi theo đơn vị triệu.
  - Gộp kỹ năng trùng nghĩa giữa tiếng Việt và tiếng Anh ("Phân tích dữ liệu" = "Data Analysis").
  - Theo dõi `first_seen` / `last_seen` để biết tin nào còn đang tuyển.
- **Nhiều nguồn, một mô hình chung.** Mỗi nguồn có crawler, JSON Schema và parser riêng, nhưng cùng đổ về một bảng Silver và một star schema. Công ty và tin đăng trùng giữa các nguồn được nhận diện sau khi chuẩn hóa tên.
- **Một nguồn lỗi không làm hỏng cả pipeline.** Các nguồn khác vẫn được cập nhật, nhưng lần chạy vẫn báo lỗi để không bị bỏ sót. Pool Airflow giới hạn mỗi lúc chỉ một job Spark, vừa với RAM máy local.
- **Crawl có trách nhiệm.** Tuân thủ robots.txt, có giới hạn tốc độ, chỉ đọc trang danh sách (khoảng 70 request/ngày cho cả 4 nguồn). Không thu thập TopCV vì trang dùng Cloudflare chặn bot.
- **Cổng chất lượng dữ liệu.** 27 kiểm tra chạy trước khi publish. Có lỗi thì dashboard giữ bản đúng gần nhất, và lý do được gửi về Discord.
- **Máy tắt vẫn có dữ liệu.** GitHub Actions crawl hộ VietnamWorks và CareerViet mỗi sáng, lưu bản mã hóa; pipeline tự nạp bù các ngày thiếu. ITviec từ chối máy chủ GitHub nên chỉ crawl khi máy bật.
- **Sao lưu đã được khôi phục thử.** Mỗi tuần sao lưu, tự đọc lại để kiểm tra, rồi mới dọn snapshot Iceberg cũ. Đã khôi phục vào một hệ thống trống và đối chiếu giống hệt bản gốc.
- **Blue/Green serving.** Dữ liệu mới được ghi vào schema đang không dùng, kiểm tra số dòng khớp, rồi mới chuyển view trong một transaction. Dashboard không bao giờ thấy dữ liệu đang ghi dở, và có thể rollback tức thì.
- **Trang web nhẹ, chỉ đọc.** Nạp dữ liệu serving vào bộ nhớ trong một transaction, tự nạp lại khi có bản publish mới. Chỉ cần Postgres và khoảng 65 MB RAM, nên xem được cả khi Spark, Trino, Airflow đang tắt.
- **Công khai mà không mở cổng nào.** Trang công khai là bản tĩnh do pipeline xuất ra và đẩy lên GitHub Pages. Airflow, MinIO, Postgres không nhận kết nối nào từ Internet, và bản này không chứa nội dung tin của các trang tuyển dụng.
- **Dashboard-as-code.** Dashboard Superset được tạo bằng script gọi REST API, có version trong git.

## Chạy thử

```bash
cp .env.example .env    # đổi các mật khẩu change-me-*
docker compose --profile compute --profile orchestration --profile serving --profile web up -d
```

1. Mở Airflow tại http://localhost:8081 → bật và trigger DAG `vietjob_daily`.
2. Tạo dashboard: `docker compose exec superset python /app/vietjob/bootstrap_dashboard.py`
3. Mở dashboard tại http://localhost:8088/superset/dashboard/vietjob-market/
4. Mở trang web tại http://localhost:8090: Tổng quan, Phân tích, Tìm việc, Hệ thống.
5. (Tùy chọn) Discord bot: điền `DISCORD_BOT_TOKEN` trong `.env`, rồi `docker compose --profile compute --profile bot up -d`.
   Lệnh trên Discord: `/jobs title:Data Engineer skill:Python, SQL city:hcm`, `/skill`, `/top-skills`, `/salary`, `/stats`.

Dashboard Superset:

![Dashboard Superset](docs/images/dashboard.png)

Chi tiết: [docs/setup.md](docs/setup.md). Sơ đồ kiến trúc dữ liệu, ERD star schema và quy tắc chuẩn hóa: [docs/data-model.md](docs/data-model.md).

## Cấu trúc thư mục

```
crawlers/      crawler theo nguồn, kiểm tra schema, ghi MinIO
schemas/       JSON Schema hợp đồng dữ liệu đầu vào
spark_jobs/    bronze/ silver/ gold/ serving/ + common/ (bảng chuẩn hóa)
dags/          Airflow DAG
superset/      dashboard-as-code
bot/           Discord bot (truy vấn Gold qua Trino)
web/           trang web chỉ đọc: API FastAPI và giao diện trong static/
ops/           sao lưu, khôi phục, xuất bản trang lên GitHub Pages
docker/        Dockerfile và cấu hình từng service
tests/         pytest: crawler, bot, web, Spark + Iceberg, cấu trúc DAG
docs/          hướng dẫn và mô hình dữ liệu
```

## Lộ trình

- [x] MVP: VietnamWorks → lakehouse → dashboard, chạy tự động hằng ngày
- [x] Thêm nguồn ITviec, CareerViet (TopCV: không thu thập vì Cloudflare chặn bot)
- [x] Thêm nguồn CareerLink, chỉ giữ việc làm tại Việt Nam
- [x] Discord bot tra cứu tin tuyển dụng (truy vấn qua Trino)
- [x] Test cho Spark, cổng chất lượng dữ liệu, CI, báo lỗi qua Discord
- [x] Crawl hằng ngày trên GitHub Actions, tự bù những ngày máy local tắt
- [x] Sao lưu, khôi phục và bảo trì bảng Iceberg hằng tuần
- [x] Trang web: tổng quan, phân tích vị trí, tìm việc, trạng thái hệ thống
- [x] Báo việc mới qua Discord, trang công khai trên GitHub Pages
- [ ] Biểu đồ xu hướng kỹ năng theo thời gian (cần tích lũy dữ liệu)
