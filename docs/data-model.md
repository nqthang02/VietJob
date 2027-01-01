# Mô hình dữ liệu

## Kiến trúc dữ liệu

Toàn bộ luồng do Airflow điều phối (DAG `vietjob_daily`, 07:00 hằng ngày). Sơ đồ thể hiện dữ liệu nằm ở đâu ở từng tầng.

```mermaid
flowchart LR
    vnw["VietnamWorks<br/>API JSON"]
    itv["ITviec<br/>HTML"]
    cv["CareerViet<br/>HTML"]
    cl["CareerLink<br/>HTML"]
    crawl["Crawler Python<br/>kiểm tra JSON Schema"]

    subgraph MINIO["MinIO — object storage"]
        landing[("landing/<br/>JSONL theo ngày")]
        quarantine[("quarantine/<br/>bản ghi lỗi + lý do")]
        subgraph LH["lakehouse/ — bảng Apache Iceberg (Parquet + metadata)"]
            bronze[("Bronze<br/>job_postings_raw")]
            silver[("Silver<br/>job_postings")]
            gold[("Gold<br/>star schema + marts")]
        end
    end

    hms["Hive Metastore<br/>danh mục bảng, lưu trong<br/>Postgres DB metastore"]
    trino["Trino<br/>SQL ad-hoc"]

    subgraph PG["PostgreSQL — DB serving"]
        blue[("serving_blue")]
        green[("serving_green")]
        analytics["analytics.*<br/>view trỏ vào slot active"]
    end

    superset["Apache Superset<br/>dashboard"]
    bot["Discord bot<br/>/jobs /skill /stats"]

    vnw & itv & cv & cl --> crawl
    crawl -- "hợp lệ" --> landing
    crawl -- "sai schema" --> quarantine
    landing -- "Spark: ingest" --> bronze
    bronze -- "Spark: làm sạch, MERGE" --> silver
    silver -- "Spark: star schema, marts" --> gold
    hms -. "metadata" .- LH
    gold -. "đọc" .-> trino
    trino --> bot
    gold -- "Spark: publish Blue/Green" --> blue & green
    blue & green --> analytics --> superset

    classDef bad fill:#fde2e2,stroke:#c53030,color:#1a202c
    classDef bronzeL fill:#f3e0cc,stroke:#9c5b1f,color:#1a202c
    classDef silverL fill:#e7eaee,stroke:#6b7280,color:#1a202c
    classDef goldL fill:#fbefc4,stroke:#b7791f,color:#1a202c
    classDef serve fill:#dbeafe,stroke:#2b6cb0,color:#1a202c
    class quarantine bad
    class bronze bronzeL
    class silver silverL
    class gold goldL
    class blue,green,analytics serve
```

| Nơi lưu | Chứa gì |
|---|---|
| MinIO `landing/`, `quarantine/` | file JSON thô theo ngày crawl |
| MinIO `lakehouse/` | dữ liệu các bảng Bronze/Silver/Gold (Parquet) và metadata Iceberg (snapshot, schema) |
| Postgres `metastore` | danh mục bảng của Hive Metastore: tên bảng → file metadata Iceberg hiện tại |
| Postgres `serving` | bản sao Gold cho dashboard và trang web (Blue/Green), kèm `quality_checks`: kết quả kiểm tra 30 ngày gần nhất |
| Postgres `airflow`, `superset` | metadata của Airflow và Superset |

| Tầng | Cách ghi | Idempotent nhờ |
|---|---|---|
| Landing / Quarantine | xóa prefix ngày rồi ghi lại | ghi đè cả partition ngày |
| Bronze | `overwritePartitions()` | partition `(source, crawl_date)` |
| Silver | `MERGE INTO` theo `(source, source_job_id)` | upsert theo khóa nghiệp vụ |
| Gold (star schema, marts) | `createOrReplace()` toàn bộ | dựng lại từ Silver |
| Serving (Postgres) | ghi vào slot không active, rồi chuyển view | Blue/Green, kiểm tra số dòng trước khi chuyển |

Chất lượng dữ liệu:
- Crawl fail nếu không lấy được bản ghi nào, hoặc hơn 20% bản ghi sai schema (dấu hiệu nguồn đổi cấu trúc). Bản ghi lỗi vẫn được lưu ở quarantine để điều tra.
- Crawl cũng fail nếu số tin tụt hơn một nửa so với lần trước: để lọt thì mọi tin vắng mặt sẽ bị hiểu nhầm là đã đóng. Lô hỏng không thay thế dữ liệu tốt đã có. Nếu nguồn thật sự giảm tin, chạy DAG với `allow_volume_drop = true`.
- Trước khi publish, `spark_jobs/quality/check_gold.py` chạy 27 kiểm tra trên Gold: khóa trùng, liên kết giữa các bảng, khoảng lương, tin bị mất so với Silver... Lỗi mức ERROR thì **không publish**, dashboard giữ bản đúng gần nhất. Kết quả từng ngày lưu ở `quality.check_results`.
- Discord bot đọc thẳng Gold nên không được cổng này che chắn; dashboard thì có.
- Silver in báo cáo chất lượng mỗi lô vào log: số tin có lương, số tin không có kỹ năng/địa điểm, số tin ẩn danh...

## Bronze: `bronze.job_postings_raw`

Lưu chuỗi JSON nguyên trạng (schema-on-read). Một bảng chung cho mọi nguồn.

| Cột | Ý nghĩa |
|---|---|
| source, crawl_date | partition |
| source_record_id | mã tin phía nguồn |
| raw_json | bản ghi thô |
| record_hash | SHA-256 của raw_json |
| source_file, ingested_at | lineage |

## Silver: `silver.job_postings`

Mỗi tin một dòng, mang trạng thái mới nhất (SCD type 1). Parser riêng cho từng nguồn đưa dữ liệu về cột chung, sau đó áp dụng chuẩn hóa chung.

| Nhóm | Cột | Quy tắc |
|---|---|---|
| Khóa | job_key | `md5(source \| source_job_id)` |
| Lương | salary_min_vnd, salary_max_vnd | quy về **VND/tháng**; USD × `USD_VND_RATE` (mặc định 26.000); lương năm ÷ 12; giá trị 0 hiểu là "không có" (ví dụ "Tới 30tr" → min = NULL) |
| | | sửa lỗi nhập liệu: USD ≥ 100.000 thực chất là VND chọn nhầm đơn vị; VND < 1.000 là ghi theo đơn vị triệu |
| | | ngoài khoảng 1 triệu–1 tỷ/tháng, hoặc min > max → NULL |
| Kỹ năng | skills | trim, tra bảng `SKILL_ALIASES` (gộp hoa/thường, gộp Việt–Anh: "Phân tích dữ liệu" = "Data Analysis"), bỏ trùng |
| Địa điểm | cities | tra bảng `CITY_ALIASES`; nơi làm việc ngoài Việt Nam gộp thành "Nước ngoài" |
| Cấp bậc | job_level | Intern / Fresher / Experienced / Manager / Director |
| Kinh nghiệm | years_experience | `-1` (không yêu cầu) → NULL |
| Văn bản | description, requirements | bỏ thẻ HTML, giải mã entity |
| Theo dõi | first_seen_date, last_seen_date | ngày đầu tiên / gần nhất tin xuất hiện khi crawl; backfill ngày cũ chỉ lùi first_seen, không ghi đè dữ liệu mới |

Bảng tham chiếu nằm ở `spark_jobs/common/reference.py`.

## Gold: star schema

### ERD

```mermaid
erDiagram
    dim_company  |o--o{ fact_job_posting    : "company_key"
    dim_date     ||--o{ fact_job_posting    : "posted_date_key"
    dim_date     |o--o{ fact_job_posting    : "expires_date_key"
    dim_date     ||--o{ fact_job_posting    : "first_seen_date_key"
    dim_date     ||--o{ fact_job_posting    : "last_seen_date_key"
    fact_job_posting ||--o{ bridge_job_skill    : "job_key"
    dim_skill        ||--|{ bridge_job_skill    : "skill_key"
    fact_job_posting ||--o{ bridge_job_location : "job_key"
    dim_location     ||--|{ bridge_job_location : "location_key"

    fact_job_posting {
        string  job_key              PK "md5 của source và source_job_id"
        string  canonical_job_key       "cùng công ty + cùng tiêu đề = cùng một tin trên nhiều trang"
        string  source                  "vietnamworks, itviec, careerviet, careerlink"
        string  source_job_id           "mã tin phía nguồn (degenerate dimension)"
        string  title
        string  company_key          FK "NULL nếu tin ẩn danh"
        string  job_function            "nhóm nghề chính"
        string  job_level               "Intern, Fresher, Experienced, Manager, Director"
        int     years_experience        "NULL = không yêu cầu"
        int     posted_date_key      FK "ngày đăng, không muộn hơn lần đầu thấy"
        int     expires_date_key     FK "ngày hết hạn"
        int     first_seen_date_key  FK "lần đầu thấy khi crawl"
        int     last_seen_date_key   FK "lần gần nhất thấy khi crawl"
        boolean is_salary_visible
        double  salary_min_vnd          "VND/tháng"
        double  salary_max_vnd          "VND/tháng"
        double  salary_mid_vnd          "trung bình min và max, hoặc giá trị có sẵn"
        int     skill_count
        boolean is_active               "có trong lần crawl thành công gần nhất của nguồn và chưa hết hạn"
        int     days_observed           "số ngày từ first_seen đến last_seen"
        string  job_url
    }

    dim_company {
        string company_key    PK "md5 của tên công ty đã bỏ từ chung (công ty, TNHH, Việt Nam, Co., Ltd...)"
        string company_name
        string company_size
        string[] sources         "danh sách nguồn có tin của công ty"
        bigint total_postings
    }

    dim_date {
        int     date_key     PK "yyyyMMdd"
        date    date
        int     year
        int     quarter
        int     month
        int     week_of_year
        int     day
        string  day_name
        boolean is_weekend
    }

    dim_skill {
        string skill_key      PK "md5 của tên kỹ năng viết thường"
        string skill_name        "cách viết phổ biến nhất"
        bigint total_postings
    }

    dim_location {
        string location_key PK "md5 của tên tỉnh/thành"
        string city
    }

    bridge_job_skill {
        string job_key   PK, FK
        string skill_key PK, FK
    }

    bridge_job_location {
        string job_key      PK, FK
        string location_key PK, FK
    }
```

Cách đọc ký hiệu quan hệ: `||` đúng một, `|o` không hoặc một, `o{` không hoặc nhiều, `|{` một hoặc nhiều.

**Các quyết định mô hình hóa:**
- **Bridge table cho quan hệ nhiều–nhiều.** Một tin cần nhiều kỹ năng và có thể tuyển ở nhiều tỉnh/thành. Tách ra `bridge_job_skill` / `bridge_job_location` để mỗi dòng fact vẫn đúng một tin (giữ nguyên grain), tránh đếm trùng khi tính tổng.
- **Role-playing dimension.** `dim_date` được nối 4 lần với fact theo 4 vai trò: ngày đăng, ngày hết hạn, ngày đầu tiên thấy, ngày gần nhất thấy. Chỉ cần một bảng ngày cho cả 4.
- **Thuộc tính ít giá trị đặt thẳng trong fact.** `source`, `job_level`, `job_function` chỉ có vài giá trị, nên giữ ngay trong fact thay vì tạo thêm dim, giúp truy vấn đơn giản hơn. `source_job_id` là degenerate dimension: mã định danh không có thuộc tính đi kèm.
- **Khóa là quan hệ logic, không có ràng buộc vật lý.** Iceberg không hỗ trợ foreign key, và các bảng ghi sang Postgres cũng không đặt FK. Tính toàn vẹn do pipeline đảm bảo: các khóa được sinh bằng cùng một hàm `md5`, và toàn bộ Gold được dựng lại đồng bộ trong một lần chạy. Đây là cách làm phổ biến trong data warehouse/lakehouse, vì kiểm tra FK khi ghi dữ liệu lớn rất tốn kém.
- **Khóa sinh từ giá trị nghiệp vụ** (md5 của tên chuẩn hóa) thay vì số tự tăng. Rebuild bao nhiêu lần, cùng một công ty hay kỹ năng vẫn nhận cùng một khóa. Cùng một công ty xuất hiện trên nhiều nguồn cũng tự gộp thành một dòng: trước khi băm, tên công ty được viết thường, bỏ dấu câu và bỏ các từ chung ("Công ty", "TNHH", "Cổ phần", "Việt Nam", "Co., Ltd", "JSC"...). Ví dụ "CÔNG TY TNHH CÔNG NGHỆ HUAWEI VIỆT NAM" và "Công ty TNHH Công nghệ Huawei Việt Nam" cho cùng một khóa.
- **Tin trùng giữa các nguồn.** Một tin có thể được đăng trên nhiều trang. Mỗi bản vẫn là một dòng fact riêng (giữ nguyên grain theo nguồn, phục vụ so sánh nguồn), còn `canonical_job_key` (công ty chuẩn hóa + tiêu đề chuẩn hóa) cho phép đếm tin không trùng: `count(DISTINCT canonical_job_key)`. Khóa này gộp cả tin bị đăng lặp trong cùng một nguồn (công ty đăng lại cùng tiêu đề).
- Bản sao trong Postgres (`serving_blue` / `serving_green`) có **đúng cấu trúc này**, trừ cột mảng `sources` được ghi thành chuỗi phân tách bằng dấu phẩy.

### Các bảng

| Bảng | Hạt (grain) | Ghi chú |
|---|---|---|
| fact_job_posting | 1 tin tuyển dụng | salary_min/max/mid_vnd, is_active, days_observed, skill_count |
| dim_company | 1 công ty | gộp theo tên chuẩn hóa → cùng công ty trên nhiều nguồn chỉ là một dòng |
| dim_skill | 1 kỹ năng | gộp theo lower-case; tên hiển thị là cách viết phổ biến nhất |
| dim_location | 1 tỉnh/thành | |
| dim_date | 1 ngày | date_key = yyyyMMdd |
| bridge_job_skill / bridge_job_location | quan hệ nhiều–nhiều | |

`is_active` = tin xuất hiện trong lần crawl của ngày `--date` và chưa hết hạn.

Ví dụ truy vấn (Trino):

```sql
-- Kỹ năng được tuyển nhiều nhất và lương trung vị
SELECT s.skill_name, count(*) AS jobs,
       approx_percentile(f.salary_mid_vnd, 0.5) AS median_salary_vnd
FROM iceberg.gold.fact_job_posting f
JOIN iceberg.gold.bridge_job_skill b USING (job_key)
JOIN iceberg.gold.dim_skill s USING (skill_key)
WHERE f.is_active
GROUP BY 1 ORDER BY jobs DESC LIMIT 20;
```

## Marts: `gold.mart_*`

Các bảng tổng hợp sẵn cho dashboard, tính trên tin đang tuyển. Lương trung vị/phân vị chỉ được tính khi có ít nhất 3 tin công khai lương; ít hơn thì để NULL, tránh đưa ra con số dựa trên 1–2 mẫu.

| Mart | Nội dung |
|---|---|
| mart_overview | 1 dòng KPI: số tin, số tin sau khi gộp tin trùng, số công ty, % tin có lương, lương trung vị |
| mart_source_overview | so sánh từng nguồn: số tin, % có lương, số tin có kỹ năng, số tin cũng đăng ở nguồn khác |
| mart_skill_demand | số tin và lương trung vị theo kỹ năng, kèm `demand_rank` |
| mart_location_demand | số tin, số tin Intern/Fresher, lương theo tỉnh/thành |
| mart_salary_by_level | P25 / trung vị / P75 lương theo cấp bậc |
| mart_job_function | số tin và lương theo nhóm nghề (chỉ nguồn có thông tin nhóm nghề) |
| mart_top_companies | số tin theo công ty, kèm `demand_rank` |
| mart_daily_postings | số tin đăng theo ngày và nguồn |

## Serving: Postgres database `serving`

| Schema | Vai trò |
|---|---|
| `serving_blue`, `serving_green` | hai bản sao toàn bộ bảng Gold; mỗi lần publish ghi vào bản đang không dùng |
| `analytics` | các view trỏ vào bản đang dùng. **Superset và mọi ứng dụng chỉ đọc schema này** |
| `serving_meta.state` | slot đang active, ngày dữ liệu, thời điểm publish, số dòng từng bảng |

Mảng (ví dụ `dim_company.sources`) được ghi thành chuỗi phân tách bằng dấu phẩy.
Rollback thủ công: tạo lại các view `analytics.*` trỏ về slot cũ (dữ liệu cũ vẫn còn nguyên ở slot đó).

## Các nguồn dữ liệu

| Nguồn | Cách lấy | Có | Không có |
|---|---|---|---|
| VietnamWorks | API JSON mà website gọi, lọc ngành CNTT | lương, kỹ năng, cấp bậc, kinh nghiệm, hạn nộp, nhóm nghề | |
| ITviec | HTML trang danh sách `/it-jobs` | kỹ năng, nhóm nghề, hình thức làm việc | lương (ẩn sau đăng nhập), cấp bậc, hạn nộp |
| CareerViet | HTML trang danh sách ngành CNTT - Phần mềm, cộng 10 từ khóa để lấy tin IT nằm ở ngành khác (chỉ nhận tiêu đề đúng nghề IT). Không dùng `/api/*` vì robots.txt cấm | lương (khoảng 1/3 số tin), hạn nộp | kỹ năng, nhóm nghề; cấp bậc chỉ có với tag "Mới tốt nghiệp / Thực tập" |
| CareerLink | HTML trang danh sách ngành CNTT - Phần mềm, chỉ nhận tiêu đề đúng nghề IT | lương (khi nhà tuyển dụng công khai), cấp bậc | kỹ năng, nhóm nghề, hạn nộp |
| TopCV | **không thu thập** | | Trang dùng Cloudflare chặn bot; lách cơ chế này là vi phạm điều khoản nên không làm |

Chỉ đọc trang danh sách, không mở trang chi tiết từng tin: tổng cộng khoảng 70 request mỗi ngày cho cả 4 nguồn.

**Chỉ giữ việc làm tại Việt Nam.** Tin có mọi địa điểm đều ở nước ngoài vẫn lưu ở Bronze và Silver nhưng không vào Gold
(`in_vietnam` trong `build_star_schema.py`). Tin có cả địa điểm trong nước và nước ngoài thì vẫn giữ.

**Các trang đã khảo sát ngày 01/01/2027 nhưng không thêm:** JobsGO và Vieclam24h chặn bot (403); Glints và 123job cấm
trong robots.txt; TopDev đã đóng; Devwork khoảng 120 tin nhưng lẫn nhiều tin thử nghiệm và tin ở Hàn Quốc, Nhật Bản;
JobOKO là trang tổng hợp lại, nhiều tin không thuộc IT; ITNavi quá ít tin.

## Hạn chế đã biết

- **Lương:** khoảng 79% tin VietnamWorks để "Thương lượng", ITviec ẩn hoàn toàn, nên các thống kê lương chỉ dựa trên một phần nhỏ số tin.
- **Thông tin không đồng đều giữa các nguồn:** thống kê kỹ năng và nhóm nghề không gồm CareerViet và CareerLink, và tên nhóm nghề của VietnamWorks và ITviec theo hai hệ phân loại khác nhau.
- **Thời gian đăng của ITviec là xấp xỉ:** trang chỉ ghi "Posted 2 days ago", được quy đổi theo thời điểm crawl.
- **CareerLink chỉ có từ 01/01/2027:** tổng số tin tăng từ ngày đó là do thêm nguồn, không phải thị trường tăng.
- **Gộp tin trùng giữa các nguồn chỉ bắt được tin có tiêu đề giống nhau** sau chuẩn hóa. Cùng một vị trí nhưng mỗi trang đặt tiêu đề khác nhau thì vẫn bị tính là hai tin.
- **Tên tỉnh/thành:** dữ liệu nguồn vẫn dùng tên tỉnh trước đợt sáp nhập 2025 (ví dụ Bình Dương, Hải Dương). Chưa quy đổi sang đơn vị hành chính mới.
- **Tên công ty:** công ty có cả tên đầy đủ và tên thương hiệu ("Ngân hàng TMCP Quân Đội" = "MB Bank") chỉ được gộp nếu có trong bảng `COMPANY_ALIASES`; hiện mới có 6 ngân hàng.
- **Top công ty:** có cả công ty headhunt (ví dụ Navigos Search) đăng tin thay cho khách hàng. Chưa tách loại công ty này ra.
- **Kỹ năng:** chỉ gộp các biến thể phổ biến. Phần đuôi dài (khoảng 1.400 kỹ năng riêng biệt) vẫn còn nhiễu.
