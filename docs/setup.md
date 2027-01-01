# Hướng dẫn chạy môi trường local

## Yêu cầu

- Docker Desktop (WSL2 backend), Docker Compose v2
- RAM: cấp cho Docker tối thiểu ~6 GB (khuyến nghị 8–9 GB khi bật thêm Airflow/Superset)

### Giới hạn RAM cho WSL2

Tạo/sửa file `%UserProfile%\.wslconfig`:

```ini
[wsl2]
memory=8GB
swap=4GB
```

Sau đó chạy `wsl --shutdown` và mở lại Docker Desktop.

## Khởi động

```bash
cp .env.example .env          # rồi đổi các mật khẩu change-me-*
docker compose --profile compute build

# Lõi: MinIO + Postgres + Hive Metastore
docker compose up -d

# Thêm Spark + Trino
docker compose --profile compute up -d

# Thêm Airflow (cần profile compute để DAG gọi được Spark)
docker compose --profile compute --profile orchestration up -d

# Thêm Superset
docker compose --profile compute --profile orchestration --profile serving up -d
```

**Lần đầu tiên:** sau khi pipeline publish dữ liệu thành công (xem mục "Chạy pipeline"), tạo dashboard:

```bash
docker compose exec superset python /app/vietjob/bootstrap_dashboard.py          # --force để tạo lại
```

| Service | URL | Ghi chú |
|---|---|---|
| MinIO Console | http://localhost:9001 | đăng nhập bằng `MINIO_ROOT_USER` / `MINIO_ROOT_PASSWORD` |
| MinIO S3 API | http://localhost:9000 | |
| Trino UI | http://localhost:8080 | user bất kỳ |
| Airflow UI | http://localhost:8081 | `AIRFLOW_ADMIN_USER` / `AIRFLOW_ADMIN_PASSWORD` |
| Superset | http://localhost:8088/superset/dashboard/vietjob-market/ | `SUPERSET_ADMIN_USER` / `SUPERSET_ADMIN_PASSWORD` |
| Spark UI | http://localhost:4040 | chỉ có khi job đang chạy |
| Postgres | localhost:5432 | DB: `metastore`, `airflow`, `superset`, `serving` |
| Hive Metastore | thrift://localhost:9083 | |

## Kiểm tra (smoke test)

```bash
# Spark tạo bảng Iceberg smoke.hello và ghi 3 dòng (MERGE INTO -> chạy lại không trùng)
docker compose exec spark spark-submit spark_jobs/smoke_test.py

# Trino đọc cùng bảng đó qua Hive Metastore
docker compose exec trino trino --execute "SELECT * FROM iceberg.smoke.hello ORDER BY id"
```

Kết quả mong đợi: cả hai đều thấy 3 dòng; file Parquet nằm trong `lakehouse/warehouse/smoke.db/hello/` trên MinIO Console.

## Chạy pipeline

**Qua Airflow (khuyến nghị):** mở http://localhost:8081, bật DAG `vietjob_daily` (mặc định chạy 7h sáng),
hoặc bấm **Trigger** để chạy ngay. Cần **Clear** một task để chạy lại: mọi bước đều idempotent theo ngày.
Xử lý lại một ngày cũ: Trigger với param `process_date = YYYY-MM-DD`.

**Chạy tay từng bước** (để debug):

```bash
# 1. Crawl -> landing/quarantine (chạy trên host)
python -m venv .venv && .venv/Scripts/pip install -r requirements-dev.txt
set -a; . ./.env; set +a
export AWS_ACCESS_KEY_ID=$MINIO_ROOT_USER AWS_SECRET_ACCESS_KEY=$MINIO_ROOT_PASSWORD
.venv/Scripts/python -m crawlers --source vietnamworks --date 2026-11-30

# 2-4. Bronze -> Silver -> Gold
docker compose exec spark spark-submit spark_jobs/bronze/ingest_landing.py --source vietnamworks --date 2026-11-30
docker compose exec spark spark-submit spark_jobs/silver/job_postings.py  --source vietnamworks --date 2026-11-30
docker compose exec spark spark-submit spark_jobs/gold/build_star_schema.py --date 2026-11-30
docker compose exec spark spark-submit spark_jobs/gold/build_marts.py      --date 2026-11-30
docker compose exec spark spark-submit spark_jobs/serving/publish_postgres.py --date 2026-11-30
```

Thay `vietnamworks` bằng `itviec`, `careerviet` hoặc `careerlink` cho các nguồn khác.

## Test

```bash
.venv/Scripts/python -m pytest                       # crawler, kho crawl, bot, web, cảnh báo (vài giây)
.venv/Scripts/python -m ruff check .                 # lint
docker compose --profile test run --rm spark-test    # Spark + Iceberg (1-3 phút)
```

`spark-test` dùng đúng image Spark của pipeline nhưng **không có mạng** và ghi vào kho tạm, nên không thể chạm vào
dữ liệu thật. GitHub Actions chạy cả ba, cộng thêm test cấu trúc DAG, ở mỗi lần push (`.github/workflows/ci.yml`).

## Kho crawl cho những ngày máy tắt

GitHub Actions crawl lúc khoảng 06:17 hằng ngày (`.github/workflows/daily-crawl.yml`), mã hóa rồi lưu vào Release
`crawl-YYYY-MM`. Khi máy bật, DAG tự tải và nạp các ngày còn thiếu trong 90 ngày gần nhất.

1. Tạo khóa: `python -m crawlers.archive new-key`, điền vào `CRAWL_ARCHIVE_KEY` trong `.env`, và điền
   `CRAWL_ARCHIVE_REPO=<chủ-repo>/<tên-repo>`.
2. Trên GitHub: **Settings → Secrets and variables → Actions → New repository secret**, tên `CRAWL_ARCHIVE_KEY`,
   giá trị **giống hệt** trong `.env`. Mất khóa là không mở lại được dữ liệu cũ trong kho.
3. Thử ngay: tab **Actions → Crawl hằng ngày → Run workflow**.

**ITviec không có trong kho** vì trang này từ chối máy chủ của GitHub (HTTP 403), nên chỉ được crawl khi máy bật.

GitHub tự tắt lịch chạy nếu repo không có hoạt động nào trong 60 ngày; khi đó vào tab Actions bật lại.
Ngày bị loại vì thiếu tin được báo qua Discord một lần; muốn thử lại thì xóa `_rejected.json` của ngày đó
trong bucket `quarantine`.

## Trang web

```bash
docker compose --profile web up -d --build      # http://localhost:8090
```

| Trang | Nội dung |
|---|---|
| Tổng quan | phân bố lương từng việc theo vị trí được chọn, số việc đang tuyển, lương theo cấp bậc, vị trí và kỹ năng được cần nhiều, tin theo ngày |
| Phân tích | chọn một vị trí: kỹ năng đi kèm, lương so với thị trường, nơi làm việc, công ty |
| Tìm việc | lọc theo vị trí, kỹ năng, nơi làm, cấp bậc, ngày đăng, nguồn; địa chỉ trang giữ nguyên bộ lọc |
| Hệ thống | lần cập nhật, trạng thái từng nguồn, kết quả kiểm tra chất lượng 30 ngày |

- Chỉ cần Postgres. Kết nối ở chế độ chỉ đọc, và cổng chỉ mở trên máy này. Đổi cổng bằng `WEB_HOST_PORT` trong `.env`.
- Dữ liệu được giữ trong bộ nhớ; tối đa 30 giây sau khi pipeline publish, trang dùng bản mới.
- Cách hiểu từ khóa và cách tìm giống bot (`bot/roles.py`, `bot/search.py`), nên hai nơi cho cùng kết quả.
- Đổi màu, phông chữ, khoảng cách: sửa `web/static/css/tokens.css`. Sửa file trong `web/` xong thì chạy lại lệnh trên.

### Trang công khai trên GitHub Pages

Địa chỉ: https://nqthang02.github.io/VietJob/. Đây là bản tĩnh: ba mục Tổng quan, Phân tích, Hệ thống, chỉ gồm số liệu tổng hợp.
Mục Tìm việc chỉ có trên máy, vì tiêu đề và link tin là nội dung của các trang tuyển dụng.

```bash
SITE_REPO=chủ-repo/tên-repo python -m ops.site      # cập nhật bằng tay, cần container web đang chạy
```

Lệnh này dùng tài khoản Git đã đăng nhập trên máy và ghi đè nhánh `gh-pages`. Để pipeline tự cập nhật mỗi ngày (task `publish_site`):

1. GitHub → Settings → Developer settings → Fine-grained tokens → Generate new token.
2. Repository access: chỉ chọn repo này. Permissions: chỉ `Contents: Read and write`.
3. Điền `SITE_DEPLOY_TOKEN` và `SITE_REPO` vào `.env`, rồi `docker compose --profile orchestration up -d`.

Chưa đặt token thì task `publish_site` được bỏ qua, pipeline vẫn chạy bình thường. Khi token hết hạn, task báo lỗi qua Discord.
Muốn gỡ trang: xóa nhánh `gh-pages`, hoặc tắt Pages trong Settings của repo.

## Discord bot

1. Tạo bot tại https://discord.com/developers/applications → **Bot** → **Reset Token** → copy token.
2. **OAuth2 → URL Generator:** scope chỉ tick `bot` + `applications.commands`; quyền: View Channels, Send Messages,
   Embed Links, Use Slash Commands; Integration Type: Guild Install. Mở URL được tạo để mời bot vào server của bạn.
3. Điền vào `.env` (không chia sẻ token cho ai):
   ```
   DISCORD_BOT_TOKEN=<token>
   DISCORD_GUILD_ID=<ID server: bật Developer Mode, chuột phải tên server -> Copy Server ID>
   ```
   Có `DISCORD_GUILD_ID` thì slash command hiện ngay; không có thì đồng bộ toàn cục, mất tới 1 giờ.
4. Chạy (bot cần Trino và dữ liệu Gold đã có):
   ```bash
   docker compose --profile compute --profile bot up -d
   docker compose --profile bot run --rm discord-bot python -m bot --check   # thử truy vấn, không cần token
   docker compose logs -f discord-bot                                          # xem bot đã đăng nhập chưa
   ```

| Lệnh | Tác dụng |
|---|---|
| `/jobs title:Data Engineer skill:Python, SQL city:hcm level:Fresher posted:7 ngày qua` | tìm việc; ô nào cũng bỏ trống được, điền ít nhất một ô. `skill` nhận tối đa 5 kỹ năng cách nhau bằng dấu phẩy, tin khớp nhiều nhất xếp trước; có `title` thì kỹ năng chỉ dùng để xếp hạng. Có gợi ý khi gõ, tự sửa lỗi chính tả, tự tìm tên gọi tương đương (`bot/roles.py`), 10 tin/trang, cảnh báo khi dữ liệu cũ |
| `/skill skill:SQL` | số tin, thứ hạng, lương trung vị của một kỹ năng |
| `/top-skills n:10` | các kỹ năng được tuyển nhiều nhất |
| `/salary` | P25 / trung vị / P75 lương theo cấp bậc |
| `/stats` | tổng quan thị trường và từng nguồn |

### Báo việc mới

| Lệnh | Tác dụng |
|---|---|
| `/alert add title:Data Engineer city:hcm` | báo vào kênh đang gõ mỗi khi có việc mới khớp; cần chức danh hoặc kỹ năng, tối đa 5 điều kiện mỗi người |
| `/alert list` | xem các điều kiện và lần kiểm tra gần nhất |
| `/alert remove` | tắt một điều kiện |

Bot kiểm tra 5 phút một lần xem pipeline đã publish bản mới chưa, rồi chỉ gửi những việc chưa từng báo. Pipeline chạy
lúc 7h sáng; máy bật trễ thì báo trễ, không mất tin. Không có việc mới thì bot im lặng.
Điều kiện lưu trong Postgres `serving` (schema `bot`), nên nằm trong bản sao lưu hằng tuần.

## Thông báo pipeline qua Discord

Tạo webhook ở một kênh riêng (Edit Channel → Integrations → Webhooks), điền `DISCORD_ALERT_WEBHOOK_URL` trong `.env`,
rồi chạy lại `docker compose --profile compute --profile orchestration up -d`. Không cần bot đang chạy.

| Tin nhắn | Nghĩa là |
|---|---|
| ✅ Đã lấy xong dữ liệu ngày ... | web đã có số liệu mới, kèm số tin từng nguồn |
| ⚠️ Dữ liệu ... đã lên, nhưng có bước bị lỗi | dùng được, nhưng một nguồn hoặc một bước phụ hỏng |
| ❌ Chưa lấy được dữ liệu ... | web giữ số liệu cũ |
| ❌ (tên task) bị lỗi | lý do cụ thể, gửi khi task đã hết lượt thử lại |

Cuối mỗi tin kết thúc lượt chạy có dòng **Tắt VietJob được rồi** hoặc **Chưa nên tắt** (ví dụ đang sao lưu ngày Chủ nhật).

### Chỉ bật VietJob khi cần, để dành RAM

1. Mở Docker Desktop, bấm Start ở nhóm `vietjob` (nếu lần trước thoát hẳn Docker thì nhóm này tự bật).
2. Pipeline tự chạy nếu ngày hôm đó chưa lấy. Ngày dữ liệu tính từ 7h sáng đến 7h sáng hôm sau.
3. Khi có tin **Tắt VietJob được rồi**, bấm Stop ở nhóm `vietjob`, hoặc thoát Docker Desktop để trả lại toàn bộ RAM.

Lỡ tắt giữa chừng cũng không hỏng dữ liệu: mở lại trong 24 giờ thì chạy tiếp phần còn dở.

## Sao lưu và khôi phục

DAG `vietjob_maintenance` chạy Chủ nhật 9h: sao lưu Postgres + MinIO ra `BACKUP_DIR`, đọc lại để kiểm tra, giữ 4 bản mới
nhất, rồi mới dọn snapshot Iceberg quá 14 ngày và file thừa.

- Đặt `BACKUP_DIR` trong `.env` ra **ổ khác** hoặc thư mục đồng bộ đám mây riêng tư. Để mặc định `./backup` thì bản sao lưu
  nằm cùng ổ cứng với dữ liệu gốc, hỏng ổ là mất cả hai.
- Giữ riêng một bản `.env`: bản sao lưu không chứa mật khẩu và khóa, nhưng khôi phục cần chúng.
- Bản sao lưu chứa mật khẩu đã băm của Airflow/Superset, không đưa lên nơi công khai.

```bash
docker compose exec airflow-scheduler python -m ops.backup create /backup          # sao lưu ngay
docker compose exec airflow-scheduler python -m ops.backup verify /backup/<tên>    # kiểm tra một bản
```

Khôi phục vào máy mới (hoặc sau `down -v`), với đúng file `.env` cũ:

```bash
docker compose up -d minio postgres minio-init          # chỉ bật kho trống, CHƯA bật phần còn lại
docker compose --profile orchestration run --rm --no-deps --entrypoint python airflow-scheduler \
  -m ops.backup restore /backup/<tên>
docker compose --profile compute --profile orchestration --profile serving --profile bot up -d
```

Lệnh khôi phục từ chối ghi đè nếu kho đang có dữ liệu.

## Dừng / reset

```bash
P="--profile compute --profile orchestration --profile serving --profile bot"
docker compose $P stop     # dừng, giữ dữ liệu
docker compose $P down     # xóa container, giữ volume
docker compose $P down -v  # XÓA toàn bộ dữ liệu (MinIO, Postgres, log Airflow) -> init lại từ đầu
```

## Lỗi thường gặp

- **Superset báo `ports are not available ... 8088`**: cổng đã bị chương trình khác dùng. Đặt `SUPERSET_HOST_PORT=8089` trong `.env` rồi `up -d` lại.
- **Job Gold báo `columns have types incompatible with the existing columns`**: Hive Metastore chặn đổi cấu trúc bảng.
  Đã xử lý bằng `hive.metastore.disallow.incompatible.col.type.changes=false` trong `hive-site.xml`; nếu còn gặp, build lại image hive-metastore.
- **Git Bash báo `C:/Program Files/Git/opt/...: no such file`**: Git Bash tự đổi đường dẫn bắt đầu bằng `/`.
  Thêm `MSYS_NO_PATHCONV=1` trước lệnh, hoặc dùng PowerShell.
- **Đổi mật khẩu trong `.env` nhưng Postgres không nhận**: script tạo user/database chỉ chạy khi volume còn trống.
  Dùng `down -v` (mất dữ liệu) hoặc tự `ALTER USER` trong Postgres.
- **Sửa file `.sh` trên Windows rồi container báo `bad interpreter`**: file bị đổi sang CRLF.
  `.gitattributes` đã ép LF; nếu vẫn lỗi, đổi line ending về LF trong editor.

## Các quyết định kỹ thuật

- **MinIO image `pgsty/minio`**: MinIO Inc. ngừng phát hành image cộng đồng trên Docker Hub (2025);
  `pgsty/minio` là bản fork tiếp tục build từ mã nguồn AGPL, giữ nguyên S3 API và Console.
- **Hive Metastore 3.1.3, không phải 4.x**: Spark 3.5 dùng client Hive 2.3.9 để nói chuyện với metastore;
  HMS 4.x đã bỏ một số Thrift API cũ mà client này gọi, còn HMS 3.x tương thích ổn định.
- **Image Hive tự build**: thay driver Postgres cũ (không hỗ trợ scram-sha-256), đưa `hadoop-aws` vào classpath,
  và thay entrypoint gốc (vốn `initSchema` mỗi lần start nên lỗi khi restart).
- **Spark local mode**: một JVM đóng cả driver lẫn executor — đủ cho khối lượng tin tuyển dụng, tiết kiệm 2–3 GB RAM so với cluster.
- **Airflow 3.3 + LocalExecutor**: không cần Celery/Redis; task chạy trong scheduler. Không bật triggerer vì chưa dùng deferrable operator.
- **Pool `spark_local` (1 slot)**: các nguồn crawl song song, nhưng job Spark chạy lần lượt vì container Spark chỉ có 2 GB RAM. Pool được `airflow-init` tạo tự động.
- **Không tự `pip install` thêm vào image Airflow**: image chính thức đã có `beautifulsoup4`, `lxml`; cài lại phiên bản khác sẽ phá ràng buộc của các provider đi kèm.
- **Bot truy vấn Trino, không truy vấn Postgres**: bot cần dữ liệu chi tiết từng tin (fact + bridge), còn Postgres serving phục vụ dashboard. Mọi giá trị người dùng nhập được truyền bằng tham số `?` (prepared statement) để chống SQL injection.
- **Airflow gọi Spark bằng `docker exec`**: không phải cài Java/Spark vào image Airflow, code job được mount sẵn vào container spark.
  Đánh đổi là phải mount `docker.sock` (Airflow có quyền điều khiển Docker), chỉ chấp nhận được ở môi trường dev local.
  Production sẽ dùng SparkKubernetesOperator / EMR / Spark Connect.
- **Trang công khai là file tĩnh trên GitHub Pages, không phải máy chủ**: số liệu chỉ đổi mỗi ngày một lần nên không cần API chạy thường trực. Miễn phí, không ngủ như các gói máy chủ miễn phí, và không phải mở dịch vụ nào ra Internet.
- **Superset 6.1 tự build**: image chính thức không kèm driver Postgres từ bản 4.x, nên phải cài thêm `psycopg2-binary`.
  Dashboard được tạo bằng script gọi REST API ([superset/bootstrap_dashboard.py](../superset/bootstrap_dashboard.py)), có version trong git.
- **Run thủ công trong Airflow 3 không có `logical_date`**: DAG lấy ngày xử lý từ `dag_run.run_after` (giờ VN) thay vì `{{ ds }}`.
- **Iceberg dùng `S3FileIO`** (AWS SDK v2) cho bảng lakehouse; **S3A** (Hadoop) chỉ dùng để đọc file JSON thô ở bucket `landing`.
